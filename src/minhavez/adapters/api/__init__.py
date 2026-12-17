"""FastAPI `/api/v1` package with zero-PII public DTOs, Magic Link auth, and RBAC review API."""

from minhavez.adapters.api.app import create_app, create_app_from_env

__all__ = ["create_app", "create_app_from_env"]
