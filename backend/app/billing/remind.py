"""CLI: send due renewal reminders. Run daily from cron / a systemd timer:
``python -m app.billing.remind`` (uses the SCP_* settings, like the server)."""

from __future__ import annotations

import sys

from app.core.config import get_settings
from app.core.db import make_engine, make_sessionmaker

from .reminders import send_renewal_reminders


def main() -> int:
    settings = get_settings()
    engine = make_engine(settings.database_url)
    try:
        created = send_renewal_reminders(make_sessionmaker(engine), mode=settings.deployment_mode)
    finally:
        engine.dispose()
    print(f"renewal reminders sent: {created}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
