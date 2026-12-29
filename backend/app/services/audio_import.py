from __future__ import annotations

import shutil
from pathlib import Path
from typing import Optional

import httpx
from sqlalchemy.orm import Session

from app.config import get_settings
from app.logging_utils import log_execution
from app.models.entities import MusicTrack
from app.security import sanitize_filename, sha256_file, validate_safe_url
from app.services.license_validator import LicenseValidatorService

ALLOWED_AUDIO_EXTENSIONS = {".wav", ".mp3", ".flac", ".ogg", ".m4a"}
MAX_AUDIO_SIZE_BYTES = 120 * 1024 * 1024  # 120 MB


class AudioImportService:
    """Safely imports authorized local files or permitted direct audio URLs."""

    def __init__(self, license_validator: Optional[LicenseValidatorService] = None) -> None:
        self.settings = get_settings()
        self.license_validator = license_validator or LicenseValidatorService()

    def import_local_file(
        self,
        db: Session,
        source_path: Path,
        *,
        title: str,
        genre: str = "Epic Cinematic",
        provider: str = "user_import",
        share_url: str = "",
        license_reference: str = "user-supplied-authorized",
        export_authorized: bool = True,
        commercial_use_allowed: bool = False,
        workflow_run_id: Optional[int] = None,
        existing_track_id: Optional[int] = None,
    ) -> MusicTrack:
        if not source_path.is_file():
            raise FileNotFoundError(f"Audio file not found: {source_path}")
        ext = source_path.suffix.lower()
        if ext not in ALLOWED_AUDIO_EXTENSIONS:
            raise ValueError(f"Unsupported audio format '{ext}'. Allowed: {sorted(ALLOWED_AUDIO_EXTENSIONS)}")
        size = source_path.stat().st_size
        if size == 0:
            raise ValueError("Audio file is empty (0 bytes).")
        if size > MAX_AUDIO_SIZE_BYTES:
            raise ValueError(f"Audio file exceeds max size limit ({MAX_AUDIO_SIZE_BYTES // (1024*1024)} MB).")

        self.settings.ensure_directories()
        file_hash = sha256_file(source_path)
        dest_name = f"{sanitize_filename(title)}_{file_hash[:8]}{ext}"
        dest = self.settings.music_dir / dest_name
        if source_path.resolve() != dest.resolve():
            shutil.copy2(source_path, dest)

        track = db.get(MusicTrack, existing_track_id) if existing_track_id else None
        if track is None:
            track = MusicTrack(
                workflow_run_id=workflow_run_id,
                title=title,
                genre=genre,
                provider=provider,
                share_url=share_url or None,
            )
            db.add(track)

        track.audio_path = str(dest)
        track.audio_format = ext.lstrip(".")
        track.file_size_bytes = dest.stat().st_size
        track.content_hash = file_hash
        track.export_authorized = export_authorized
        track.commercial_use_allowed = commercial_use_allowed
        track.license_reference = license_reference
        track.generation_status = "COMPLETED"
        track.is_dry_run_fixture = False
        db.flush()

        self.license_validator.record_track_license(db, track, notes="Imported via authorized AudioImport module.")
        log_execution(
            db,
            "audio_import",
            f"Imported authorized audio '{dest.name}' ({track.file_size_bytes} bytes, sha256={file_hash[:12]}).",
            workflow_run_id=workflow_run_id,
        )
        return track

    def import_from_url(
        self,
        db: Session,
        url: str,
        *,
        title: str,
        genre: str = "Epic Cinematic",
        provider: str = "authorized_url",
        share_url: str = "",
        license_reference: str = "",
        export_authorized: bool = True,
        commercial_use_allowed: bool = False,
        workflow_run_id: Optional[int] = None,
        existing_track_id: Optional[int] = None,
    ) -> MusicTrack:
        safe_url = validate_safe_url(url, allow_localhost=False)
        lower_path = safe_url.split("?", 1)[0].lower()
        ext = ".mp3"
        for candidate in ALLOWED_AUDIO_EXTENSIONS:
            if lower_path.endswith(candidate):
                ext = candidate
                break

        self.settings.ensure_directories()
        temp_dest = self.settings.music_dir / f"import_{sanitize_filename(title)}{ext}"
        total = 0
        with httpx.Client(timeout=60.0, follow_redirects=True) as client:
            with client.stream("GET", safe_url) as resp:
                resp.raise_for_status()
                ctype = (resp.headers.get("content-type") or "").lower()
                if ctype and not any(t in ctype for t in ("audio", "octet-stream", "mpeg", "wav", "ogg", "mp4")):
                    raise ValueError(f"URL returned unexpected Content-Type '{ctype}'.")
                with open(temp_dest, "wb") as fh:
                    for chunk in resp.iter_bytes(chunk_size=65536):
                        total += len(chunk)
                        if total > MAX_AUDIO_SIZE_BYTES:
                            fh.close()
                            temp_dest.unlink(missing_ok=True)
                            raise ValueError("Remote audio file exceeds max allowed size.")
                        fh.write(chunk)

        try:
            track = self.import_local_file(
                db,
                temp_dest,
                title=title,
                genre=genre,
                provider=provider,
                share_url=share_url,
                license_reference=license_reference or safe_url,
                export_authorized=export_authorized,
                commercial_use_allowed=commercial_use_allowed,
                workflow_run_id=workflow_run_id,
                existing_track_id=existing_track_id,
            )
            return track
        finally:
            if temp_dest.exists() and (not existing_track_id or str(temp_dest) != str(db.get(MusicTrack, existing_track_id).audio_path if db.get(MusicTrack, existing_track_id) else "")):
                pass
