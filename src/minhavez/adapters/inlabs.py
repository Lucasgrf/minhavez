"""DOU / INLABS XML bundle parser and authenticated HTTP collector adapter."""

from __future__ import annotations

import io
import time
import zipfile
import zlib
from collections.abc import Callable
from datetime import date
from pathlib import PurePosixPath
from urllib.parse import quote, urlsplit
from xml.etree.ElementTree import ParseError

import defusedxml.ElementTree as DefusedET
import httpx
from defusedxml.common import DefusedXmlException

from minhavez.domain.errors import (
    SourceAuthError,
    SourceFormatError,
    SourceUnavailableError,
)
from minhavez.domain.models import GazetteSection, RawEditionArtifact, RawGazetteArticle
from minhavez.domain.segmentation import compute_sha256

INLABS_BASE_URL = "https://inlabs.in.gov.br"
MAX_MEMBER_UNCOMPRESSED_BYTES = 15 * 1024 * 1024
MAX_TOTAL_UNCOMPRESSED_BYTES = 150 * 1024 * 1024
MAX_ZIP_ENTRIES = 5_000
MAX_DOWNLOAD_BYTES = 100 * 1024 * 1024
_READ_CHUNK_BYTES = 65_536


def _sanitize_official_url(raw_url: str) -> str:
    candidate = raw_url.strip()
    if not candidate:
        return ""
    parsed = urlsplit(candidate)
    if parsed.scheme.lower() in {"http", "https"} and parsed.netloc:
        return candidate
    return ""


class InlabsXmlParser:
    """Safely parses INLABS daily ZIP bundles containing XML <article> documents."""

    def __init__(
        self,
        *,
        max_member_bytes: int = MAX_MEMBER_UNCOMPRESSED_BYTES,
        max_total_bytes: int = MAX_TOTAL_UNCOMPRESSED_BYTES,
        max_entries: int = MAX_ZIP_ENTRIES,
    ) -> None:
        self._max_member_bytes = max_member_bytes
        self._max_total_bytes = max_total_bytes
        self._max_entries = max_entries

    def parse_zip_bytes(
        self,
        zip_bytes: bytes,
        section: GazetteSection,
        publication_date: date,
    ) -> list[RawGazetteArticle]:
        """Extract RawGazetteArticle records from a ZIP payload with XXE and zip-bomb guards."""
        try:
            zf_ctx = zipfile.ZipFile(io.BytesIO(zip_bytes), mode="r")
        except zipfile.BadZipFile as exc:
            raise SourceFormatError("Invalid ZIP payload received from INLABS.") from exc

        articles: list[RawGazetteArticle] = []
        total_uncompressed = 0

        with zf_ctx as zf:
            infos = zf.infolist()
            if len(infos) > self._max_entries:
                raise SourceFormatError(
                    f"ZIP archive exceeds maximum allowed entry count ({self._max_entries})."
                )
            for info in infos:
                if info.is_dir():
                    continue
                self._validate_member_path(info)
                if not info.filename.lower().endswith(".xml"):
                    continue
                xml_bytes = self._read_member_bounded(zf, info, total_uncompressed)
                total_uncompressed += len(xml_bytes)
                member_stem = PurePosixPath(info.filename).stem or "member"
                articles.extend(
                    self._parse_xml_document(xml_bytes, section, publication_date, member_stem)
                )

        return articles

    def _validate_member_path(self, info: zipfile.ZipInfo) -> None:
        member_path = PurePosixPath(info.filename)
        if member_path.is_absolute() or ".." in member_path.parts or "\\" in info.filename:
            raise SourceFormatError(f"Unsafe ZIP entry path rejected: {info.filename!r}")
        if info.file_size > self._max_member_bytes:
            raise SourceFormatError(
                f"ZIP member {info.filename!r} exceeds maximum allowed uncompressed size."
            )

    def _read_member_bounded(
        self,
        zf: zipfile.ZipFile,
        info: zipfile.ZipInfo,
        current_total: int,
    ) -> bytes:
        chunks: list[bytes] = []
        member_total = 0
        try:
            with zf.open(info, mode="r") as stream:
                while True:
                    chunk = stream.read(_READ_CHUNK_BYTES)
                    if not chunk:
                        break
                    member_total += len(chunk)
                    if member_total > self._max_member_bytes:
                        raise SourceFormatError(
                            f"ZIP member {info.filename!r} exceeds maximum decompressed size."
                        )
                    if current_total + member_total > self._max_total_bytes:
                        raise SourceFormatError(
                            "ZIP archive exceeds maximum allowed total decompressed size."
                        )
                    chunks.append(chunk)
        except (zipfile.BadZipFile, zlib.error, EOFError, RuntimeError) as exc:
            raise SourceFormatError(f"Corrupted or invalid ZIP member {info.filename!r}.") from exc
        return b"".join(chunks)

    def _parse_xml_document(
        self,
        xml_bytes: bytes,
        section: GazetteSection,
        publication_date: date,
        member_stem: str,
    ) -> list[RawGazetteArticle]:
        try:
            root = DefusedET.fromstring(xml_bytes, forbid_dtd=True)
        except (DefusedXmlException, ParseError) as exc:
            raise SourceFormatError(f"Unsafe XML payload rejected: {exc}") from exc

        nodes = [root] if root.tag == "article" else root.findall(".//article")
        parsed: list[RawGazetteArticle] = []
        for idx, node in enumerate(nodes, start=1):
            article_id = (node.attrib.get("id") or f"{member_stem}-article-{idx}").strip()
            identifica = (node.findtext(".//Identifica") or "").strip()
            texto_html = (node.findtext(".//Texto") or "").strip()
            parsed.append(
                RawGazetteArticle(
                    article_id=article_id,
                    section=section,
                    publication_date=publication_date,
                    edition_number=(node.attrib.get("editionNumber") or "").strip(),
                    number_page=(node.attrib.get("numberPage") or "").strip(),
                    art_type=(node.attrib.get("artType") or "").strip(),
                    art_category=(node.attrib.get("artCategory") or "").strip(),
                    identifica=identifica,
                    texto_html=texto_html,
                    official_url=_sanitize_official_url(node.attrib.get("pdfPage") or ""),
                )
            )
        return parsed


class InlabsDouCollector:
    """Authenticated INLABS collector implementing GazetteSourcePort."""

    adapter_key = "dou_inlabs"

    def __init__(
        self,
        *,
        email: str,
        password: str,
        base_url: str = INLABS_BASE_URL,
        timeout_seconds: float = 30.0,
        max_retries: int = 2,
        max_download_bytes: int = MAX_DOWNLOAD_BYTES,
        transport: httpx.BaseTransport | None = None,
        sleep_fn: Callable[[float], None] = time.sleep,
    ) -> None:
        if not email.strip() or not password:
            raise SourceAuthError("INLABS email and password must be non-empty.")
        normalized_base = base_url.rstrip("/")
        if transport is None and not normalized_base.startswith("https://"):
            raise SourceAuthError("INLABS base_url must use https:// when connecting over network.")
        self._email = email.strip()
        self._password = password
        self._base_url = normalized_base
        self._timeout = timeout_seconds
        self._max_retries = max_retries
        self._max_download_bytes = max_download_bytes
        self._transport = transport
        self._sleep = sleep_fn

    def fetch_edition(
        self,
        publication_date: date,
        section: GazetteSection = GazetteSection.DO2,
    ) -> RawEditionArtifact | None:
        """Authenticate with INLABS, check day index, and download the ZIP bundle for `section`."""
        date_str = publication_date.isoformat()
        filename = f"{date_str}-{section.value}.zip"
        day_index_path = f"/index.php?p={quote(date_str)}"
        download_path = f"/index.php?p={quote(date_str)}&dl={quote(filename)}"
        official_url = f"{self._base_url}{download_path}"

        with httpx.Client(
            base_url=self._base_url,
            timeout=self._timeout,
            follow_redirects=False,
            transport=self._transport,
            headers={"User-Agent": "MinhaVez-DOU-Collector/0.1"},
        ) as client:
            self._login(client)
            if not self._edition_is_listed(client, day_index_path, filename):
                return None
            response = self._get_with_retries(client, download_path)

        if response.status_code == 404:
            return None
        if response.status_code in {401, 403}:
            raise SourceAuthError("INLABS session unauthorized while downloading edition.")

        location = response.headers.get("location", "").lower()
        if response.status_code in {301, 302, 303, 307, 308}:
            if "acessar.php" in location:
                raise SourceAuthError("INLABS session was rejected while downloading edition.")
            if location.endswith("index.php?p=") or "index.php?p=&" in location:
                return None

        content = response.content
        if len(content) > self._max_download_bytes:
            raise SourceFormatError("INLABS download exceeded maximum allowed byte limit.")

        if not content.startswith((b"PK\x03\x04", b"PK\x05\x06")):
            body_low = response.text.lower()
            if "não encontrado" in body_low or "nao encontrado" in body_low:
                return None
            if "acessar.php" in body_low or "logar.php" in body_low:
                raise SourceAuthError("INLABS download returned login page instead of ZIP.")
            if "request rejected" in body_low:
                raise SourceUnavailableError("INLABS WAF rejected request.")
            raise SourceFormatError(
                f"Unexpected non-ZIP payload from INLABS (status={response.status_code})."
            )

        return RawEditionArtifact(
            source_key=self.adapter_key,
            section=section,
            publication_date=publication_date,
            official_url=official_url,
            filename=filename,
            content_type="application/zip",
            content_hash=compute_sha256(content),
            raw_bytes=content,
        )

    def _edition_is_listed(
        self,
        client: httpx.Client,
        day_index_path: str,
        filename: str,
    ) -> bool:
        index_resp = self._get_with_retries(client, day_index_path)
        if index_resp.status_code == 404:
            return False
        if index_resp.status_code in {401, 403}:
            raise SourceAuthError("INLABS session unauthorized while reading edition index.")

        location = index_resp.headers.get("location", "").lower()
        if index_resp.status_code in {301, 302, 303, 307, 308}:
            if "acessar.php" in location:
                raise SourceAuthError("INLABS session rejected while reading edition index.")
            if location.endswith("index.php?p=") or "index.php?p=&" in location:
                return False
            raise SourceFormatError(
                f"Unexpected redirect on INLABS day index (status={index_resp.status_code})."
            )

        body = index_resp.text
        body_low = body.lower()
        if "acessar.php" in body_low or "logar.php" in body_low:
            raise SourceAuthError("INLABS index returned login page instead of edition list.")
        if "request rejected" in body_low:
            raise SourceUnavailableError("INLABS WAF rejected day index request.")
        return filename in body or quote(filename) in body

    def _login(self, client: httpx.Client) -> None:
        try:
            resp = client.post(
                "/logar.php",
                data={"email": self._email, "password": self._password},
            )
        except httpx.HTTPError as exc:
            # Break exception chain so credential-bearing httpx.Request stays out of tracebacks.
            raise SourceUnavailableError(
                f"INLABS login request failed ({type(exc).__name__})."
            ) from None

        if resp.status_code >= 500:
            raise SourceUnavailableError(
                f"INLABS login returned transient HTTP {resp.status_code}."
            )
        if resp.status_code in {401, 403}:
            raise SourceAuthError("INLABS authentication rejected with HTTP 401/403.")
        location = resp.headers.get("location", "").lower()
        if "acessar.php" in location or "erro" in location:
            raise SourceAuthError("INLABS authentication rejected; verify credentials.")
        if resp.status_code == 200 and "senha incorreta" in resp.text.lower():
            raise SourceAuthError("INLABS authentication rejected by portal.")

    def _get_with_retries(self, client: httpx.Client, path: str) -> httpx.Response:
        last_exc_name = "HTTPError"
        for attempt in range(self._max_retries + 1):
            try:
                resp = client.get(path)
            except httpx.HTTPError as exc:
                last_exc_name = type(exc).__name__
                if attempt < self._max_retries:
                    self._sleep(float(attempt + 1))
                    continue
                raise SourceUnavailableError(
                    f"INLABS download failed after retries ({last_exc_name})."
                ) from None

            if resp.status_code >= 500:
                if attempt < self._max_retries:
                    self._sleep(float(attempt + 1))
                    continue
                raise SourceUnavailableError(
                    f"INLABS download failed with HTTP {resp.status_code}."
                )
            content_length = resp.headers.get("content-length")
            if (
                content_length
                and content_length.isdigit()
                and int(content_length) > self._max_download_bytes
            ):
                raise SourceFormatError("INLABS response Content-Length exceeds download limit.")
            return resp

        raise SourceUnavailableError(f"INLABS download exhausted retries ({last_exc_name}).")
