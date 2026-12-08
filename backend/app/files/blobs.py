"""Content-addressed file blobs: the storage key of a SHA-256 within a tenant.

The same key is used on the cloud server and on desktop nodes (the tenant id is the
same on both), so a node can tell from a pulled ``stored_file`` row whether it holds
the bytes already."""

from __future__ import annotations

import re

SHA256_RE = re.compile(r"^[0-9a-f]{64}$")


def blob_key(tenant_id, sha256: str) -> str:
    if not SHA256_RE.match(sha256 or ""):
        raise ValueError("invalid sha256")
    return f"{tenant_id}/blobs/{sha256[:2]}/{sha256}"


def check_stored_file(svc, spec, obj, values: dict) -> None:
    """Write check: a stored_file row (from the API or a sync push) must point at its own
    tenant's content-addressed key, never at another tenant's blob or an arbitrary path."""
    if spec.name != "stored_file":
        return
    from app.sync.service import ServiceError

    sha = values.get("sha256", getattr(obj, "sha256", None))
    key = values.get("storage_key", getattr(obj, "storage_key", None))
    tenant = svc.s.info.get("tenant_id")
    try:
        expected = blob_key(tenant, sha)
    except ValueError as exc:
        raise ServiceError("sha256 must be 64 lower-case hex characters", code="invalid_value") from exc
    if key != expected:
        raise ServiceError("storage_key must be the content address of sha256", code="invalid_value")


def register() -> None:
    from app.sync.service import WRITE_CHECKS

    if check_stored_file not in WRITE_CHECKS:
        WRITE_CHECKS.append(check_stored_file)


register()
