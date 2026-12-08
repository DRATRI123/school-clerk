"""Which database schema an export was made with: the Alembic head revision(s) and a
fingerprint of the synchronised tables (names, columns, types), so a restore can refuse
an export from an older or newer version of the application."""

from __future__ import annotations

import hashlib
from functools import lru_cache
from pathlib import Path

ALEMBIC_DIR = Path(__file__).resolve().parents[2] / "alembic"


@lru_cache
def schema_revision() -> str:
    """Alembic head(s) of the code that is running ("unknown" when the migration scripts
    are not shipped, e.g. in a trimmed desktop bundle: the fingerprint still applies)."""
    try:
        from alembic.script import ScriptDirectory

        heads = ScriptDirectory(str(ALEMBIC_DIR)).get_heads()
    except Exception:  # pragma: no cover - depends on the install
        return "unknown"
    return "+".join(sorted(heads)) or "unknown"


@lru_cache
def schema_fingerprint() -> str:
    from app.sync.registry import ENTITIES

    parts = []
    for name in sorted(ENTITIES):
        table = ENTITIES[name].model.__table__
        for col in sorted(table.columns, key=lambda c: c.name):
            parts.append(f"{name}.{col.name}:{col.type.__class__.__name__}:{int(bool(col.nullable))}")
    return hashlib.sha256("\n".join(parts).encode()).hexdigest()
