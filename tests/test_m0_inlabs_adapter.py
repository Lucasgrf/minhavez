"""Unit tests for INLABS XML/ZIP parser, httpx collector, and local SHA-256 storage."""

from __future__ import annotations

import io
import zipfile
from datetime import date
from pathlib import Path

import httpx
import pytest

from minhavez.adapters.inlabs import InlabsDouCollector, InlabsXmlParser
from minhavez.adapters.local_storage import LocalObjectStorage
from minhavez.domain.errors import (
    SourceAuthError,
    SourceFormatError,
    SourceUnavailableError,
    StorageIntegrityError,
)
from minhavez.domain.models import EditionMetadata, GazetteSection
from minhavez.domain.segmentation import compute_sha256


def _build_synthetic_zip(entries: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, mode="w", compression=zipfile.ZIP_DEFLATED) as zf:
        for name, content in entries.items():
            zf.writestr(name, content)
    return buf.getvalue()


SAMPLE_XML = """<?xml version="1.0" encoding="utf-8"?>
<xml>
  <article id="9001" pubName="DO2" artType="Portaria" pubDate="11/12/2026"
           artCategory="Ministério Fictício" editionNumber="238" numberPage="14"
           pdfPage="https://www.in.gov.br/web/dou/-/portaria-sintetica-9001">
    <body>
      <Identifica>PORTARIA SINTÉTICA Nº 9001, DE 10 DE DEZEMBRO DE 2026</Identifica>
      <Texto><![CDATA[
        <p>Resolve nomear, em virtude de habilitação em concurso público (Edital nº 01/2026),
        CANDIDATO SINTETICO UM, classificação 1º, ampla concorrência.</p>
      ]]></Texto>
    </body>
  </article>
</xml>
""".encode()


def test_inlabs_xml_parser_extracts_articles_from_zip() -> None:
    zip_bytes = _build_synthetic_zip({"2026_12_11_DO2_9001.xml": SAMPLE_XML})
    parser = InlabsXmlParser()
    articles = parser.parse_zip_bytes(zip_bytes, GazetteSection.DO2, date(2026, 12, 11))

    assert len(articles) == 1
    art = articles[0]
    assert art.article_id == "9001"
    assert art.edition_number == "238"
    assert art.number_page == "14"
    assert "PORTARIA SINTÉTICA Nº 9001" in art.identifica
    assert "CANDIDATO SINTETICO UM" in art.texto_html


def test_inlabs_xml_parser_blocks_xxe_and_zip_slip() -> None:
    xxe_xml = b"""<?xml version="1.0"?>
<!DOCTYPE foo [<!ENTITY xxe SYSTEM "file:///etc/passwd">]>
<xml><article id="1"><body><Identifica>&xxe;</Identifica><Texto>x</Texto></body></article></xml>
"""
    parser = InlabsXmlParser()
    with pytest.raises(SourceFormatError, match="Unsafe XML"):
        parser.parse_zip_bytes(
            _build_synthetic_zip({"bad.xml": xxe_xml}),
            GazetteSection.DO2,
            date(2026, 12, 11),
        )

    with pytest.raises(SourceFormatError, match="Unsafe ZIP entry path"):
        parser.parse_zip_bytes(
            _build_synthetic_zip({"../../evil.xml": SAMPLE_XML}),
            GazetteSection.DO2,
            date(2026, 12, 11),
        )


def test_inlabs_collector_authenticates_and_downloads_zip() -> None:
    zip_bytes = _build_synthetic_zip({"doc.xml": SAMPLE_XML})

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/logar.php":
            assert b"email=bot%40example.com" in request.content
            return httpx.Response(
                302,
                headers={"Location": "index.php", "Set-Cookie": "PHPSESSID=test123; Path=/"},
            )
        if request.url.path == "/index.php":
            assert request.url.params.get("p") == "2026-12-11"
            if "dl" not in request.url.params:
                return httpx.Response(
                    200,
                    text='<a href="?p=2026-12-11&amp;dl=2026-12-11-DO2.zip">DO2</a>',
                )
            assert request.url.params.get("dl") == "2026-12-11-DO2.zip"
            return httpx.Response(
                200,
                content=zip_bytes,
                headers={"Content-Type": "application/zip"},
            )
        raise AssertionError(f"Unexpected URL {request.url}")

    collector = InlabsDouCollector(
        email="bot@example.com",
        password="secret-not-logged",
        transport=httpx.MockTransport(handler),
        sleep_fn=lambda _: None,
    )
    artifact = collector.fetch_edition(date(2026, 12, 11), GazetteSection.DO2)
    assert artifact is not None
    assert artifact.content_hash == compute_sha256(zip_bytes)
    assert artifact.filename == "2026-12-11-DO2.zip"


def test_inlabs_collector_returns_none_on_non_publication_day() -> None:
    def handler_redirect(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/logar.php":
            return httpx.Response(200, text="Bem-vindo ao INLABS")
        if "dl" in request.url.params:
            raise AssertionError("Should not request dl= when day index redirects to empty p=")
        return httpx.Response(302, headers={"Location": "https://inlabs.in.gov.br/index.php?p="})

    collector_sat = InlabsDouCollector(
        email="bot@example.com",
        password="pw",
        transport=httpx.MockTransport(handler_redirect),
        sleep_fn=lambda _: None,
    )
    assert collector_sat.fetch_edition(date(2026, 12, 12), GazetteSection.DO2) is None

    def handler_missing_section(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/logar.php":
            return httpx.Response(200, text="Bem-vindo ao INLABS")
        if "dl" in request.url.params:
            raise AssertionError("Should not request dl= when section ZIP is not listed")
        return httpx.Response(
            200, text='<a href="?p=2026-12-13&amp;dl=2026-12-13-DO1E.zip">DO1E</a>'
        )

    collector_sun = InlabsDouCollector(
        email="bot@example.com",
        password="pw",
        transport=httpx.MockTransport(handler_missing_section),
        sleep_fn=lambda _: None,
    )
    assert collector_sun.fetch_edition(date(2026, 12, 13), GazetteSection.DO2) is None


def test_inlabs_collector_raises_auth_error_without_leaking_password() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(302, headers={"Location": "acessar.php?erro=1"})

    collector = InlabsDouCollector(
        email="bot@example.com",
        password="super-secret-value",
        transport=httpx.MockTransport(handler),
        sleep_fn=lambda _: None,
    )
    with pytest.raises(SourceAuthError) as exc_info:
        collector.fetch_edition(date(2026, 12, 11), GazetteSection.DO2)
    assert "super-secret-value" not in str(exc_info.value)


def test_inlabs_collector_retries_5xx_and_raises_unavailable() -> None:
    attempts = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        if request.url.path == "/logar.php":
            return httpx.Response(200, text="Bem-vindo")
        attempts += 1
        return httpx.Response(503, text="Service Unavailable")

    collector = InlabsDouCollector(
        email="bot@example.com",
        password="pw",
        max_retries=2,
        transport=httpx.MockTransport(handler),
        sleep_fn=lambda _: None,
    )
    with pytest.raises(SourceUnavailableError):
        collector.fetch_edition(date(2026, 12, 11), GazetteSection.DO2)
    assert attempts == 3


def test_local_object_storage_is_idempotent_and_checks_integrity(tmp_path: Path) -> None:
    storage = LocalObjectStorage(tmp_path)
    payload = b"sample-zip-bytes"
    digest = compute_sha256(payload)
    key = LocalObjectStorage.build_object_key(
        "dou_inlabs", GazetteSection.DO2, date(2026, 12, 11), digest, "2026-12-11-DO2.zip"
    )
    meta = EditionMetadata(
        source_key="dou_inlabs",
        section=GazetteSection.DO2,
        publication_date=date(2026, 12, 11),
        official_url="https://inlabs.in.gov.br/index.php?p=2026-12-11&dl=2026-12-11-DO2.zip",
        object_key=key,
        content_hash=digest,
        size_bytes=len(payload),
    )

    assert storage.put_if_absent(key, payload, meta) is True
    assert storage.exists(key) is True
    assert storage.get_bytes(key) == payload
    assert storage.put_if_absent(key, payload, meta) is False

    bad_meta = meta.model_copy(update={"content_hash": "0" * 64})
    with pytest.raises(StorageIntegrityError):
        storage.put_if_absent(key, b"corrupted", bad_meta)

    with pytest.raises(StorageIntegrityError):
        storage.put_if_absent("../escape/evil.zip", payload, meta)


def test_inlabs_parser_blocks_spoofed_zip_bomb_dtd_and_bad_urls() -> None:
    # Build a valid ZIP then tamper central-directory file_size so header claims 10 bytes
    big_xml = (
        b'<xml><article id="" pdfPage="javascript:alert(1)">'
        b"<body><Identifica>A</Identifica><Texto>" + (b"x" * 2048) + b"</Texto></article></xml>"
    )
    zip_bytes = bytearray(_build_synthetic_zip({"part1.xml": big_xml}))
    # Corrupt / test streaming enforcement with tight max_member_bytes=100 even if header < 100
    parser_strict = InlabsXmlParser(max_member_bytes=100, max_total_bytes=200)
    # Tamper both local & central header uncompressed size to 10 (little-endian uint32)
    raw = bytes(zip_bytes).replace(len(big_xml).to_bytes(4, "little"), (10).to_bytes(4, "little"))
    with pytest.raises(SourceFormatError, match=r"decompressed size|Corrupted"):
        parser_strict.parse_zip_bytes(raw, GazetteSection.DO2, date(2026, 12, 11))

    # Reject DTD even without ENTITY
    dtd_xml = b'<?xml version="1.0"?><!DOCTYPE foo><xml><article id="1"/></xml>'
    parser = InlabsXmlParser()
    with pytest.raises(SourceFormatError, match="Unsafe XML"):
        parser.parse_zip_bytes(
            _build_synthetic_zip({"dtd.xml": dtd_xml}),
            GazetteSection.DO2,
            date(2026, 12, 11),
        )

    # Reject backslash zip-slip & BadZipFile
    with pytest.raises(SourceFormatError, match="Unsafe ZIP entry path"):
        parser.parse_zip_bytes(
            _build_synthetic_zip({"..\\evil.xml": SAMPLE_XML}),
            GazetteSection.DO2,
            date(2026, 12, 11),
        )
    with pytest.raises(SourceFormatError, match="Invalid ZIP"):
        parser.parse_zip_bytes(b"not-a-zip", GazetteSection.DO2, date(2026, 12, 11))

    # Sanitize non-http(s) pdfPage and ensure unique fallback article_id across XML members
    no_id_xml = (
        b'<xml><article pdfPage="javascript:alert(1)"><body><Identifica>A</Identifica>'
        b"<Texto>B</Texto></body></article></xml>"
    )
    multi = parser.parse_zip_bytes(
        _build_synthetic_zip({"first.xml": no_id_xml, "second.xml": no_id_xml}),
        GazetteSection.DO2,
        date(2026, 12, 11),
    )
    assert len(multi) == 2
    assert multi[0].official_url == ""
    assert multi[0].article_id != multi[1].article_id


def test_inlabs_collector_rejects_disguised_html_and_breaks_login_cause_chain() -> None:
    def html_with_zip_ct(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/logar.php":
            return httpx.Response(200, text="ok")
        if "dl" not in request.url.params:
            return httpx.Response(
                200, text='<a href="?p=2026-12-11&amp;dl=2026-12-11-DO2.zip">DO2</a>'
            )
        return httpx.Response(
            200,
            content=b"<html>502 Bad Gateway</html>",
            headers={"Content-Type": "application/zip"},
        )

    collector = InlabsDouCollector(
        email="bot@example.com",
        password="secret-password-xyz",
        transport=httpx.MockTransport(html_with_zip_ct),
        sleep_fn=lambda _: None,
    )
    with pytest.raises(SourceFormatError, match="non-ZIP"):
        collector.fetch_edition(date(2026, 12, 11), GazetteSection.DO2)

    def unauthorized_download(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/logar.php":
            return httpx.Response(200, text="ok")
        if "dl" not in request.url.params:
            return httpx.Response(
                200, text='<a href="?p=2026-12-11&amp;dl=2026-12-11-DO2.zip">DO2</a>'
            )
        return httpx.Response(403, text="Forbidden")

    collector_403 = InlabsDouCollector(
        email="bot@example.com",
        password="pw",
        transport=httpx.MockTransport(unauthorized_download),
        sleep_fn=lambda _: None,
    )
    with pytest.raises(SourceAuthError):
        collector_403.fetch_edition(date(2026, 12, 11), GazetteSection.DO2)

    def connect_fail(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("boom", request=request)

    collector_conn = InlabsDouCollector(
        email="bot@example.com",
        password="secret-password-xyz",
        transport=httpx.MockTransport(connect_fail),
        sleep_fn=lambda _: None,
    )
    with pytest.raises(SourceUnavailableError) as exc_info:
        collector_conn.fetch_edition(date(2026, 12, 11), GazetteSection.DO2)
    assert exc_info.value.__cause__ is None
    assert "secret-password-xyz" not in repr(exc_info.value)

    with pytest.raises(SourceAuthError, match="https://"):
        InlabsDouCollector(
            email="bot@example.com", password="pw", base_url="http://inlabs.in.gov.br"
        )
