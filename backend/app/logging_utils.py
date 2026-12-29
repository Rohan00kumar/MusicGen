from __future__ import annotations

import logging
from logging.handlers import RotatingFileHandler
from typing import Any, Dict, Optional

from sqlalchemy.orm import Session

from app.config import get_settings
from app.security import redact_secrets

_logger_initialized = False


def get_logger(name: str = "autotune") -> logging.Logger:
    global _logger_initialized
    logger = logging.getLogger(name)
    if not _logger_initialized:
        settings = get_settings()
        settings.ensure_directories()
        root = logging.getLogger("autotune")
        root.setLevel(logging.INFO)
        fmt = logging.Formatter("%(asctime)s [%(levelname)s] %(name)s: %(message)s")

        stream_handler = logging.StreamHandler()
        stream_handler.setFormatter(fmt)
        root.addHandler(stream_handler)

        file_handler = RotatingFileHandler(
            settings.logs_path / "autotune.log",
            maxBytes=5 * 1024 * 1024,
            backupCount=3,
            encoding="utf-8",
        )
        file_handler.setFormatter(fmt)
        root.addHandler(file_handler)
        _logger_initialized = True
    return logger


def log_execution(
    db: Session,
    module: str,
    message: str,
    *,
    level: str = "INFO",
    workflow_run_id: Optional[int] = None,
    stage_name: Optional[str] = None,
    details: Optional[Dict[str, Any]] = None,
) -> None:
    from app.models.entities import ExecutionLog

    safe_msg = redact_secrets(message)
    safe_details: Dict[str, Any] = {}
    if details:
        for k, v in details.items():
            safe_details[k] = redact_secrets(str(v)) if isinstance(v, str) else v

    entry = ExecutionLog(
        workflow_run_id=workflow_run_id,
        stage_name=stage_name,
        level=level.upper(),
        module=module,
        message=safe_msg,
        details_json=safe_details,
    )
    db.add(entry)
    db.flush()

    logger = get_logger(f"autotune.{module}")
    log_fn = getattr(logger, level.lower(), logger.info)
    log_fn(safe_msg)
