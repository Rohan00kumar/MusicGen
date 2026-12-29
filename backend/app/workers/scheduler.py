from __future__ import annotations

import threading
import time
from datetime import datetime, timedelta
from typing import Any, Dict, Optional
from zoneinfo import ZoneInfo

from app.database import db_session
from app.logging_utils import get_logger, log_execution
from app.services.analytics_service import AnalyticsService
from app.services.settings_service import get_bool_setting, get_setting
from app.workflows.pipeline import PipelineOrchestrator

logger = get_logger("autotune.scheduler")


class DailyScheduler:
    """
    Timezone-aware (default Asia/Kolkata) daily scheduler.
    Runs safely in-process using a lightweight daemon thread so it works with zero
    extra broker/Redis dependencies and prevents duplicate executions per day via
    persistent SQLite schedule_key constraints.
    """

    def __init__(self) -> None:
        self._stop_event = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._last_analytics_date: Optional[str] = None
        self.orchestrator = PipelineOrchestrator()
        self.analytics = AnalyticsService()

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._loop, daemon=True, name="autotune-daily-scheduler")
        self._thread.start()
        logger.info("DailyScheduler started (Asia/Kolkata IST check loop).")

    def stop(self) -> None:
        self._stop_event.set()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=3.0)

    def get_status(self) -> Dict[str, Any]:
        with db_session() as db:
            enabled = get_bool_setting(db, "SCHEDULER_ENABLED", True)
            tz_name = get_setting(db, "TIMEZONE", "Asia/Kolkata")
            run_time = get_setting(db, "DAILY_RUN_TIME", "07:00")
            publish_time = get_setting(db, "DAILY_PUBLISH_TIME", "18:00")
            analytics_time = get_setting(db, "DAILY_ANALYTICS_TIME", "22:00")
        next_run = self._next_occurrence_iso(tz_name, run_time)
        return {
            "enabled": enabled,
            "running": bool(self._thread and self._thread.is_alive()),
            "timezone": tz_name,
            "daily_run_time": run_time,
            "daily_publish_time": publish_time,
            "daily_analytics_time": analytics_time,
            "next_run_at": next_run,
        }

    def _next_occurrence_iso(self, tz_name: str, hh_mm: str) -> str:
        try:
            tz = ZoneInfo(tz_name)
        except Exception:
            tz = ZoneInfo("Asia/Kolkata")
        try:
            hour, minute = [int(p) for p in hh_mm.split(":")]
        except Exception:
            hour, minute = 7, 0
        now = datetime.now(tz)
        candidate = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
        if candidate <= now:
            candidate += timedelta(days=1)
        return candidate.isoformat()

    def _loop(self) -> None:
        while not self._stop_event.is_set():
            try:
                self._tick()
            except Exception as exc:
                logger.warning(f"Scheduler tick error: {exc}")
            self._stop_event.wait(timeout=30.0)

    def _tick(self) -> None:
        with db_session() as db:
            if not get_bool_setting(db, "SCHEDULER_ENABLED", True):
                return
            tz_name = get_setting(db, "TIMEZONE", "Asia/Kolkata")
            try:
                tz = ZoneInfo(tz_name)
            except Exception:
                tz = ZoneInfo("Asia/Kolkata")
            now_local = datetime.now(tz)
            today_str = now_local.strftime("%Y-%m-%d")
            now_hhmm = now_local.strftime("%H:%M")

            run_time = get_setting(db, "DAILY_RUN_TIME", "07:00")
            analytics_time = get_setting(db, "DAILY_ANALYTICS_TIME", "22:00")

            if now_hhmm == run_time:
                schedule_key = f"daily_{today_str}_{run_time}"
                run = self.orchestrator.create_run(
                    db,
                    trigger_type="scheduled",
                    schedule_key=schedule_key,
                )
                if run.state == "PENDING":
                    log_execution(db, "scheduler", f"Triggering daily run {run.run_uid} ({schedule_key}).", workflow_run_id=run.id)
                    run_id = run.id
                else:
                    run_id = None
            else:
                run_id = None

            should_collect_analytics = now_hhmm == analytics_time and self._last_analytics_date != today_str
            if should_collect_analytics:
                self._last_analytics_date = today_str
                self.analytics.collect_latest(db)

        if run_id is not None:
            with db_session() as exec_db:
                self.orchestrator.execute_run(exec_db, run_id)
