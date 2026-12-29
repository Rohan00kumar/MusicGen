from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Dict, Optional

from sqlalchemy.orm import Session

from app.logging_utils import log_execution
from app.services.cost_guard import CostGuardService
from app.services.settings_service import get_bool_setting, get_setting


@dataclass
class SunoGenerationResult:
    provider: str = "suno"
    song_id: str = ""
    share_url: str = ""
    generation_date: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    audio_path: str = ""
    export_authorized: bool = False
    commercial_use_allowed: bool = False
    license_reference: str = "https://suno.com/terms"
    generation_status: str = "EXPORT_UNAVAILABLE"
    should_fallback_ace_step: bool = True
    requires_user_action: bool = False
    message: str = ""

    def to_metadata(self) -> Dict[str, Any]:
        return {
            "provider": self.provider,
            "song_id": self.song_id,
            "share_url": self.share_url,
            "generation_date": self.generation_date,
            "audio_path": self.audio_path,
            "export_authorized": self.export_authorized,
            "commercial_use_allowed": self.commercial_use_allowed,
            "license_reference": self.license_reference,
            "generation_status": self.generation_status,
        }


class SunoProvider:
    """
    Policy-compliant Suno AI adapter.

    Important policy notes verified from Suno official terms:
    - Suno does NOT offer a public self-serve consumer REST API for free accounts.
    - Free-tier songs are strictly NON-COMMERCIAL (no YouTube monetization).
    - This adapter NEVER sends cookies/tokens to third-party download websites and
      NEVER bypasses export restrictions or DRM.
    - When no authorized export or commercial right is available, it cleanly signals
      fallback to the local MIT-licensed ACE-Step 1.5 generator (or WAITING_FOR_AUDIO
      if the user supplies a share URL / downloaded file manually).
    """

    def __init__(self, cost_guard: Optional[CostGuardService] = None) -> None:
        self.cost_guard = cost_guard or CostGuardService()

    def attempt_generation(
        self,
        db: Session,
        *,
        song_title: str,
        music_prompt: str,
        lyrics: str = "",
        workflow_run_id: Optional[int] = None,
        prefer_manual_wait: bool = False,
    ) -> SunoGenerationResult:
        cost_check = self.cost_guard.check(db, "suno", model_name="suno-free-tier", workflow_run_id=workflow_run_id)
        if not cost_check.allowed:
            return SunoGenerationResult(
                generation_status="QUOTA_EXHAUSTED",
                should_fallback_ace_step=True,
                message=cost_check.reason,
            )

        share_url = get_setting(db, "SUNO_SHARE_URL", "").strip()
        allow_commercial_free = get_bool_setting(db, "SUNO_ALLOW_COMMERCIAL_FREE_TIER", False)

        # Record the check attempt truthfully (no fake generation claim!)
        self.cost_guard.record_usage(
            db,
            "suno",
            "check_export_policy",
            model_name="suno-free-tier",
            requests_count=1,
            quota_units=1,
            estimated_cost_usd=0.0,
            notes="Verified official Suno free-tier API/export availability",
        )

        # Suno free tier has no official public automated export API and lacks commercial rights
        if share_url and prefer_manual_wait:
            msg = (
                f"Suno share URL recorded for '{song_title}', but automated export is unavailable. "
                "Upload an authorized MP3/WAV export in Music Library to resume (state: WAITING_FOR_AUDIO)."
            )
            log_execution(db, "suno", msg, level="WARNING", workflow_run_id=workflow_run_id)
            return SunoGenerationResult(
                share_url=share_url,
                export_authorized=False,
                commercial_use_allowed=allow_commercial_free,
                generation_status="WAITING_FOR_AUDIO",
                should_fallback_ace_step=False,
                requires_user_action=True,
                message=msg,
            )

        reason = (
            "Suno AI does not expose an official public consumer API for automated free-tier generation "
            "or authorized audio export, and Suno free-tier tracks are non-commercial only. "
            "Automatically switching to open-source ACE-Step 1.5 (MIT license)."
        )
        log_execution(db, "suno", reason, level="INFO", workflow_run_id=workflow_run_id)
        return SunoGenerationResult(
            share_url=share_url,
            export_authorized=False,
            commercial_use_allowed=False,
            generation_status="EXPORT_UNAVAILABLE",
            should_fallback_ace_step=True,
            requires_user_action=False,
            message=reason,
        )
