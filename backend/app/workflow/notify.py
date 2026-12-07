"""Outbound notification channels (email, SMS, ...).

In-app notifications are rows in ``notifications`` (created by the engine). Other
channels go through a :class:`Notifier`. This version ships only a logging
implementation; an email/SMS gateway plugs in by appending to :data:`NOTIFIERS`.
Notifiers are called after the in-app row is written and must never raise into the
workflow (failures are logged and ignored).
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass
from typing import Protocol

log = logging.getLogger("scp.workflow.notify")


@dataclass(frozen=True)
class Message:
    user_id: uuid.UUID
    kind: str
    title_en: str
    title_gu: str | None
    link: str | None


class Notifier(Protocol):
    channel: str

    def send(self, message: Message) -> None: ...


class LoggingNotifier:
    channel = "log"

    def send(self, message: Message) -> None:
        log.info("notify user=%s kind=%s title=%s", message.user_id, message.kind, message.title_en)


NOTIFIERS: list[Notifier] = [LoggingNotifier()]


def dispatch(message: Message) -> None:
    for n in NOTIFIERS:
        try:
            n.send(message)
        except Exception:  # noqa: BLE001 - a broken channel must not break the workflow
            log.exception("notifier %s failed", getattr(n, "channel", n))
