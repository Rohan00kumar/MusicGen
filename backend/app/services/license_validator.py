from __future__ import annotations

from typing import Any, Dict, List, Optional

from sqlalchemy.orm import Session

from app.logging_utils import log_execution
from app.models.entities import LicenseRecord, MusicTrack, PosterAsset

PROVIDER_LICENSE_DEFAULTS: Dict[str, Dict[str, Any]] = {
    "ace_step": {
        "license_name": "ACE-Step 1.5 Open Source (MIT)",
        "license_reference": "https://github.com/ACE-Step/ACE-Step-1.5",
        "commercial_use_allowed": True,
        "attribution_required": False,
        "ai_disclosure_required": True,
    },
    "suno_free": {
        "license_name": "Suno Free Tier (Non-Commercial Only)",
        "license_reference": "https://suno.com/terms",
        "commercial_use_allowed": False,
        "attribution_required": True,
        "ai_disclosure_required": True,
    },
    "suno_paid_unlocked": {
        "license_name": "Suno Paid Subscription Export",
        "license_reference": "https://suno.com/terms",
        "commercial_use_allowed": True,
        "attribution_required": False,
        "ai_disclosure_required": True,
    },
    "comfyui_flux": {
        "license_name": "FLUX.1-schnell (Apache 2.0)",
        "license_reference": "https://huggingface.co/black-forest-labs/FLUX.1-schnell",
        "commercial_use_allowed": True,
        "attribution_required": False,
        "ai_disclosure_required": True,
    },
    "comfyui_sd": {
        "license_name": "Stable Diffusion (CreativeML Open RAIL++-M)",
        "license_reference": "https://huggingface.co/stabilityai/stable-diffusion-xl-base-1.0",
        "commercial_use_allowed": True,
        "attribution_required": False,
        "ai_disclosure_required": True,
    },
    "local_fixture": {
        "license_name": "Local Dry-Run Test Fixture (Not for Publishing)",
        "license_reference": "internal://dry-run-fixture",
        "commercial_use_allowed": False,
        "attribution_required": False,
        "ai_disclosure_required": True,
    },
}


class LicenseValidatorService:
    """Tracks and enforces commercial-use, export authorization, and policy checks."""

    def record_track_license(
        self,
        db: Session,
        track: MusicTrack,
        *,
        notes: str = "",
    ) -> LicenseRecord:
        key = track.provider.lower()
        if key == "suno":
            key = "suno_paid_unlocked" if track.commercial_use_allowed else "suno_free"
        defaults = PROVIDER_LICENSE_DEFAULTS.get(
            key,
            {
                "license_name": f"User-supplied ({track.provider})",
                "license_reference": track.license_reference,
                "commercial_use_allowed": track.commercial_use_allowed,
                "attribution_required": False,
                "ai_disclosure_required": True,
            },
        )
        rec = LicenseRecord(
            workflow_run_id=track.workflow_run_id,
            asset_type="music_track",
            asset_id=track.id,
            provider=track.provider,
            license_name=defaults["license_name"],
            license_reference=track.license_reference or defaults["license_reference"],
            export_authorized=bool(track.export_authorized),
            commercial_use_allowed=bool(track.commercial_use_allowed),
            attribution_required=bool(defaults["attribution_required"]),
            ai_disclosure_required=True,
            notes=notes,
        )
        db.add(rec)
        db.flush()
        return rec

    def record_poster_license(self, db: Session, poster: PosterAsset, *, notes: str = "") -> LicenseRecord:
        defaults = PROVIDER_LICENSE_DEFAULTS.get(
            poster.provider.lower(),
            {
                "license_name": f"Local artwork ({poster.provider})",
                "license_reference": poster.license_reference,
                "commercial_use_allowed": poster.commercial_use_allowed,
                "attribution_required": False,
                "ai_disclosure_required": True,
            },
        )
        rec = LicenseRecord(
            workflow_run_id=poster.workflow_run_id,
            asset_type="poster_asset",
            asset_id=poster.id,
            provider=poster.provider,
            license_name=defaults["license_name"],
            license_reference=poster.license_reference or defaults["license_reference"],
            export_authorized=True,
            commercial_use_allowed=bool(poster.commercial_use_allowed),
            attribution_required=bool(defaults["attribution_required"]),
            ai_disclosure_required=True,
            notes=notes,
        )
        db.add(rec)
        db.flush()
        return rec

    def validate_for_publishing(
        self,
        db: Session,
        track: Optional[MusicTrack],
        poster: Optional[PosterAsset],
        *,
        require_commercial_rights: bool = True,
        allow_dry_run_fixture: bool = False,
    ) -> Dict[str, Any]:
        issues: List[str] = []

        if track is None:
            issues.append("Missing music track asset.")
        else:
            if track.is_dry_run_fixture and not allow_dry_run_fixture:
                issues.append("Track is a dry-run test fixture and cannot be published to YouTube.")
            if not track.export_authorized:
                issues.append(f"Track '{track.title}' does not have an authorized audio export.")
            if require_commercial_rights and not track.commercial_use_allowed:
                issues.append(
                    f"Track '{track.title}' (provider={track.provider}) does not permit commercial/monetized publishing."
                )
            if not track.license_reference:
                issues.append(f"Track '{track.title}' is missing a license reference.")

        if poster is None:
            issues.append("Missing poster asset.")
        else:
            if poster.is_dry_run_fixture and not allow_dry_run_fixture:
                issues.append("Poster is a dry-run test fixture and cannot be published to YouTube.")
            if require_commercial_rights and not poster.commercial_use_allowed:
                issues.append(
                    f"Poster (model={poster.model_name}) does not permit commercial publishing."
                )
            if not poster.validation_passed:
                issues.append("Poster did not pass image quality/watermark validation.")

        passed = len(issues) == 0
        if not passed:
            log_execution(
                db,
                "license_validator",
                f"Rights & policy check failed: {'; '.join(issues)}",
                level="WARNING",
                workflow_run_id=track.workflow_run_id if track else None,
            )
        return {
            "passed": passed,
            "issues": issues,
            "commercial_use_allowed": bool(
                track and poster and track.commercial_use_allowed and poster.commercial_use_allowed
            ),
            "ai_disclosure_required": True,
        }
