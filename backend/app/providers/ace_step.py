from __future__ import annotations

import time
from pathlib import Path
from typing import Any, Dict, Optional

import httpx
from sqlalchemy.orm import Session

from app.config import detect_hardware, get_settings
from app.logging_utils import log_execution
from app.security import sanitize_filename, validate_safe_url
from app.services.cost_guard import CostGuardService
from app.services.settings_service import get_setting


class ACEStepUnavailableError(RuntimeError):
    """Raised when local ACE-Step 1.5 API is unreachable or hardware cannot execute it."""


class ACEStepProvider:
    """
    Client for the official open-source ACE-Step 1.5 REST API server.
    Official repo: https://github.com/ACE-Step/ACE-Step-1.5
    License: MIT (commercial use permitted).

    Endpoints per official API docs:
    - GET  /health (or /docs fallback)
    - POST /release_task -> returns task_id
    - POST /query_result -> polls status (1 = succeeded, 2 = failed) and audio path
    """

    def __init__(self, cost_guard: Optional[CostGuardService] = None) -> None:
        self.settings = get_settings()
        self.cost_guard = cost_guard or CostGuardService()

    def base_url(self, db: Session) -> str:
        raw = get_setting(db, "ACE_STEP_API_URL", self.settings.ace_step_api_url).rstrip("/")
        return validate_safe_url(raw, allow_localhost=True)

    def check_health(self, db: Session) -> Dict[str, Any]:
        hw = detect_hardware()
        url = self.base_url(db)
        reachable = False
        detail = ""
        try:
            with httpx.Client(timeout=3.0) as client:
                for probe in ("/health", "/docs", "/"):
                    try:
                        resp = client.get(f"{url}{probe}")
                        if resp.status_code < 500:
                            reachable = True
                            detail = f"HTTP {resp.status_code} on {probe}"
                            break
                    except Exception:
                        continue
        except Exception as exc:
            detail = str(exc)
        return {
            "url": url,
            "reachable": reachable,
            "detail": detail or ("Ready" if reachable else "Server unreachable"),
            "hardware_tier": hw["ace_step_tier"],
            "local_viable": hw["ace_step_local_viable"],
            "license": "MIT",
        }

    def generate(
        self,
        db: Session,
        *,
        song_title: str,
        prompt: str,
        lyrics: str = "",
        duration_seconds: int = 180,
        bpm: int = 95,
        seed: Optional[int] = None,
        output_format: str = "wav",
        workflow_run_id: Optional[int] = None,
        poll_interval_seconds: float = 3.0,
        max_wait_seconds: float = 600.0,
    ) -> Dict[str, Any]:
        check = self.cost_guard.check(db, "ace_step", model_name="ACE-Step-1.5", workflow_run_id=workflow_run_id)
        if not check.allowed:
            raise ACEStepUnavailableError(check.reason)

        url = self.base_url(db)
        payload: Dict[str, Any] = {
            "prompt": prompt,
            "lyrics": lyrics or "[instrumental]",
            "duration": int(duration_seconds),
            "bpm": int(bpm),
            "audio_format": output_format,
        }
        if seed is not None:
            payload["seed"] = int(seed)

        try:
            with httpx.Client(timeout=30.0) as client:
                submit_resp = client.post(f"{url}/release_task", json=payload)
                submit_resp.raise_for_status()
                submit_data = submit_resp.json()
        except Exception as exc:
            hw = detect_hardware()
            hint = ""
            if not hw["ace_step_local_viable"]:
                hint = (
                    f" Hardware check: {hw['gpu_name']} / {hw['ram_total_gb']} GB RAM is below "
                    "recommended ACE-Step 1.5 minimums (4+ GB VRAM or 16+ GB RAM CPU)."
                )
            raise ACEStepUnavailableError(f"ACE-Step 1.5 API unavailable at {url}: {exc}.{hint}") from exc

        data_node = submit_data.get("data", submit_data)
        task_id = data_node.get("task_id") or submit_data.get("task_id")
        if not task_id:
            raise ACEStepUnavailableError(f"ACE-Step did not return a task_id: {submit_data}")

        log_execution(
            db,
            "ace_step",
            f"Submitted ACE-Step 1.5 task {task_id} for '{song_title}' ({duration_seconds}s, {bpm} BPM).",
            workflow_run_id=workflow_run_id,
        )

        deadline = time.monotonic() + max_wait_seconds
        audio_url_or_path = ""
        while time.monotonic() < deadline:
            time.sleep(poll_interval_seconds)
            with httpx.Client(timeout=30.0) as client:
                poll_resp = client.post(f"{url}/query_result", json={"task_id_list": [task_id]})
                poll_resp.raise_for_status()
                poll_json = poll_resp.json()

            items = poll_json.get("data", [])
            if isinstance(items, list) and items:
                item = items[0]
                status = item.get("status")
                if status == 1:
                    result_obj = item.get("result") or {}
                    if isinstance(result_obj, list) and result_obj:
                        audio_url_or_path = result_obj[0].get("file") or result_obj[0].get("url") or ""
                    elif isinstance(result_obj, dict):
                        audio_url_or_path = result_obj.get("file") or result_obj.get("url") or result_obj.get("audio_path") or ""
                    break
                if status == 2:
                    raise ACEStepUnavailableError(f"ACE-Step task {task_id} failed: {item}")

        if not audio_url_or_path:
            raise ACEStepUnavailableError(f"ACE-Step task {task_id} timed out or returned no audio file.")

        target_name = f"{sanitize_filename(song_title)}_{task_id[:8]}.{output_format}"
        dest = self.settings.music_dir / target_name
        self._download_audio(url, audio_url_or_path, dest)

        self.cost_guard.record_usage(
            db,
            "ace_step",
            "generate_music",
            model_name="ACE-Step-1.5",
            requests_count=1,
            quota_units=1,
            estimated_cost_usd=0.0,
            notes=f"Local MIT-licensed generation task {task_id}",
        )
        return {
            "provider": "ace_step",
            "provider_song_id": str(task_id),
            "audio_path": str(dest),
            "audio_format": output_format,
            "export_authorized": True,
            "commercial_use_allowed": True,
            "license_reference": "https://github.com/ACE-Step/ACE-Step-1.5 (MIT)",
            "generation_status": "COMPLETED",
        }

    def _download_audio(self, base_url: str, remote_ref: str, dest: Path) -> Path:
        if remote_ref.startswith(("http://", "https://")):
            dl_url = validate_safe_url(remote_ref, allow_localhost=True)
        else:
            dl_url = f"{base_url}/v1/audio?path={remote_ref}"
        dest.parent.mkdir(parents=True, exist_ok=True)
        with httpx.Client(timeout=120.0) as client:
            with client.stream("GET", dl_url) as resp:
                resp.raise_for_status()
                with open(dest, "wb") as fh:
                    for chunk in resp.iter_bytes(chunk_size=65536):
                        fh.write(chunk)
        return dest
