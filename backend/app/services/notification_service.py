from __future__ import annotations

from typing import Optional

import httpx
from sqlalchemy.orm import Session

from app.logging_utils import log_execution
from app.models.entities import Notification
from app.services.settings_service import get_setting


class NotificationService:
    """Stores dashboard notifications and optionally dispatches free Telegram Bot alerts."""

    def notify(
        self,
        db: Session,
        title: str,
        message: str,
        *,
        severity: str = "INFO",
        workflow_run_id: Optional[int] = None,
        send_telegram: bool = True,
    ) -> Notification:
        # Always persist for dashboard inbox
        record = Notification(
            workflow_run_id=workflow_run_id,
            channel="dashboard",
            severity=severity.upper(),
            title=title[:200],
            message=message,
            delivered=True,
        )
        db.add(record)
        db.flush()

        if send_telegram:
            token = get_setting(db, "TELEGRAM_BOT_TOKEN", "").strip()
            chat_id = get_setting(db, "TELEGRAM_CHAT_ID", "").strip()
            if token and chat_id:
                ok = self._send_telegram_message(db, token, chat_id, f"*{title}*\n\n{message}", workflow_run_id)
                tg_rec = Notification(
                    workflow_run_id=workflow_run_id,
                    channel="telegram",
                    severity=severity.upper(),
                    title=title[:200],
                    message=message,
                    delivered=ok,
                )
                db.add(tg_rec)
                db.flush()
        return record

    def _send_telegram_message(
        self,
        db: Session,
        bot_token: str,
        chat_id: str,
        text: str,
        workflow_run_id: Optional[int],
    ) -> bool:
        url = f"https://api.telegram.org/bot{bot_token}/sendMessage"
        try:
            with httpx.Client(timeout=10.0) as client:
                resp = client.post(
                    url,
                    json={
                        "chat_id": chat_id,
                        "text": text[:4000],
                        "parse_mode": "Markdown",
                        "disable_web_page_preview": True,
                    },
                )
                if resp.status_code == 200:
                    return True
                log_execution(
                    db,
                    "telegram",
                    f"Telegram delivery failed with HTTP {resp.status_code}.",
                    level="WARNING",
                    workflow_run_id=workflow_run_id,
                )
                return False
        except Exception as exc:
            log_execution(
                db,
                "telegram",
                f"Telegram notification error: {exc}",
                level="WARNING",
                workflow_run_id=workflow_run_id,
            )
            return False
