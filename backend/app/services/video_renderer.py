from __future__ import annotations

import shutil
import subprocess
from pathlib import Path
from typing import Any, Dict, List, Optional

from sqlalchemy.orm import Session

from app.config import find_ffmpeg_binary, find_ffprobe_binary, get_settings
from app.logging_utils import log_execution
from app.models.entities import AudioAnalysis, MusicTrack, PosterAsset, VideoAsset
from app.security import sanitize_filename, sha256_file
from app.services.settings_service import get_setting

SUPPORTED_TEMPLATES = ("cinematic", "visualizer", "lofi", "dark_fantasy", "lyrics")


def _escape_drawtext(text: str) -> str:
    return (
        text.replace("\\", "\\\\")
        .replace(":", "\\:")
        .replace("'", "\\'")
        .replace("%", "\\%")
    )


class VideoRendererService:
    """
    Safe FFmpeg video rendering engine (no shell=True).
    Supports 5 templates: cinematic, visualizer, lofi, dark_fantasy, lyrics,
    plus a reliable basic fallback filtergraph and hardware acceleration probe.
    """

    def __init__(self) -> None:
        self.settings = get_settings()

    def _detect_video_codec(self, ffmpeg_bin: str) -> str:
        # Use NVIDIA NVENC only when actually supported by FFmpeg + GPU driver
        if not shutil.which("nvidia-smi"):
            return "libx264"
        try:
            proc = subprocess.run([ffmpeg_bin, "-hide_banner", "-encoders"], capture_output=True, text=True, timeout=5, check=False)
            if "h264_nvenc" in (proc.stdout or ""):
                return "h264_nvenc"
        except Exception:
            pass
        return "libx264"

    def render(
        self,
        db: Session,
        *,
        track: MusicTrack,
        poster: PosterAsset,
        template: str = "cinematic",
        width: int = 1920,
        height: int = 1080,
        fps: int = 30,
        thumbnail_path: Optional[Path] = None,
        include_watermark: bool = True,
        lyrics: str = "",
        analysis: Optional[AudioAnalysis] = None,
        workflow_run_id: Optional[int] = None,
        dry_run: bool = False,
    ) -> VideoAsset:
        tmpl = template.lower().strip()
        if tmpl not in SUPPORTED_TEMPLATES:
            tmpl = "cinematic"

        audio_src = Path(track.normalized_audio_path or track.audio_path or "")
        poster_src = Path(poster.image_path or "")
        if not audio_src.is_file():
            raise FileNotFoundError(f"Audio source missing: {audio_src}")
        if not poster_src.is_file():
            raise FileNotFoundError(f"Poster source missing: {poster_src}")

        self.settings.ensure_directories()
        prefix = "DRYRUN_" if dry_run else ""
        dest = self.settings.videos_dir / f"{prefix}{sanitize_filename(track.title)}_{tmpl}.mp4"
        channel_text = get_setting(db, "CHANNEL_WATERMARK_TEXT", self.settings.channel_name)

        video_asset = VideoAsset(
            workflow_run_id=workflow_run_id,
            track_id=track.id,
            poster_id=poster.id,
            title=track.title,
            template=tmpl,
            video_path=str(dest),
            thumbnail_path=str(thumbnail_path) if thumbnail_path else None,
            width=width,
            height=height,
            fps=fps,
            duration_seconds=track.duration_seconds,
            render_status="RENDERING",
            render_progress=10.0,
            is_dry_run_fixture=bool(dry_run or track.is_dry_run_fixture or poster.is_dry_run_fixture),
        )
        db.add(video_asset)
        db.flush()

        ffmpeg_bin = find_ffmpeg_binary(self.settings.ffmpeg_path)
        if not ffmpeg_bin:
            video_asset.render_status = "FAILED"
            video_asset.render_error = (
                "FFmpeg binary not found on PATH. Install with `winget install Gyan.FFmpeg` "
                "or `pip install imageio-ffmpeg`, or set FFMPEG_PATH in .env."
            )
            db.flush()
            log_execution(db, "video_renderer", video_asset.render_error, level="ERROR", workflow_run_id=workflow_run_id)
            raise RuntimeError(video_asset.render_error)

        codec = self._detect_video_codec(ffmpeg_bin)
        duration = max(3.0, float(track.duration_seconds or 12.0))
        audio_bitrate = self.settings.video_audio_bitrate
        crf = str(self.settings.video_crf)
        preset = self.settings.video_preset

        cmd = self._build_template_command(
            ffmpeg_bin=ffmpeg_bin,
            poster_src=poster_src,
            audio_src=audio_src,
            dest=dest,
            template=tmpl,
            title=track.title,
            channel_text=channel_text if include_watermark else "",
            lyrics=lyrics,
            width=width,
            height=height,
            fps=fps,
            duration=duration,
            codec=codec,
            preset=preset,
            crf=crf,
            audio_bitrate=audio_bitrate,
        )

        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=900, check=False)
        used_fallback = False
        if proc.returncode != 0:
            log_execution(
                db,
                "video_renderer",
                f"Template '{tmpl}' FFmpeg command failed; retrying with reliable basic fallback.",
                level="WARNING",
                workflow_run_id=workflow_run_id,
                details={"stderr_tail": (proc.stderr or "")[-600:]},
            )
            fallback_cmd = self._build_basic_fallback_command(
                ffmpeg_bin, poster_src, audio_src, dest, width, height, fps, audio_bitrate, preset, crf
            )
            proc = subprocess.run(fallback_cmd, capture_output=True, text=True, timeout=900, check=False)
            used_fallback = True
            codec = "libx264"

        if proc.returncode != 0 or not dest.is_file() or dest.stat().st_size == 0:
            video_asset.render_status = "FAILED"
            video_asset.render_error = (proc.stderr or "FFmpeg returned non-zero status")[-800:]
            db.flush()
            raise RuntimeError(f"FFmpeg rendering failed: {video_asset.render_error}")

        probe_info = self._probe_video(dest, duration)
        video_asset.file_size_bytes = dest.stat().st_size
        video_asset.content_hash = sha256_file(dest)
        video_asset.duration_seconds = probe_info.get("duration_seconds", duration)
        video_asset.codec_info_json = {
            "video_codec": codec,
            "audio_codec": "aac",
            "audio_bitrate": audio_bitrate,
            "pixel_format": "yuv420p",
            "container": "mp4",
            "template_fallback_used": used_fallback,
        }
        video_asset.render_status = "COMPLETED"
        video_asset.render_progress = 100.0
        video_asset.validation_passed = video_asset.file_size_bytes > 10_000
        db.flush()

        log_execution(
            db,
            "video_renderer",
            f"Rendered '{dest.name}' ({width}x{height}@{fps}fps, {video_asset.duration_seconds:.1f}s, {video_asset.file_size_bytes // 1024} KB, template={tmpl}).",
            workflow_run_id=workflow_run_id,
        )
        return video_asset

    def _build_template_command(
        self,
        *,
        ffmpeg_bin: str,
        poster_src: Path,
        audio_src: Path,
        dest: Path,
        template: str,
        title: str,
        channel_text: str,
        lyrics: str,
        width: int,
        height: int,
        fps: int,
        duration: float,
        codec: str,
        preset: str,
        crf: str,
        audio_bitrate: str,
    ) -> List[str]:
        total_frames = max(fps, int(duration * fps))
        fade_out_start = max(0.5, duration - 2.0)

        safe_title = _escape_drawtext(title[:48])
        safe_channel = _escape_drawtext(channel_text[:36]) if channel_text else ""

        base_scale = f"scale={width}:{height}:force_original_aspect_ratio=increase,crop={width}:{height}"
        fade_filter = f"fade=t=in:st=0:d=1.5,fade=t=out:st={fade_out_start:.2f}:d=2.0"

        title_overlay = ""
        if safe_title:
            title_overlay += (
                f",drawtext=text='{safe_title}':fontcolor=white@0.92:fontsize={int(height*0.055)}:"
                f"x=(w-text_w)/2:y=h*0.14:shadowcolor=black@0.65:shadowx=3:shadowy=3"
            )
        if safe_channel:
            title_overlay += (
                f",drawtext=text='{safe_channel}':fontcolor=white@0.62:fontsize={int(height*0.022)}:"
                f"x=w-text_w-48:y=h-text_h-36:shadowcolor=black@0.6:shadowx=2:shadowy=2"
            )

        if template == "visualizer":
            filter_complex = (
                f"[0:v]{base_scale},eq=brightness=-0.06:contrast=1.08,{fade_filter}[bg];"
                f"[1:a]showwaves=s={width}x240:mode=cline:colors=#00E5FF|#D9A441:rate={fps}[wave];"
                f"[bg][wave]overlay=0:H-290:format=auto{title_overlay}[vout]"
            )
            return [
                ffmpeg_bin, "-y",
                "-loop", "1", "-framerate", str(fps), "-i", str(poster_src),
                "-i", str(audio_src),
                "-filter_complex", filter_complex,
                "-map", "[vout]", "-map", "1:a",
                *self._encoding_args(codec, preset, crf, audio_bitrate, fps),
                "-shortest", str(dest),
            ]

        if template == "dark_fantasy":
            vf = (
                f"{base_scale},"
                f"zoompan=z='min(zoom+0.00035,1.12)':d={total_frames}:x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':s={width}x{height}:fps={fps},"
                f"colorbalance=rs=-0.04:gs=-0.02:bs=0.05,vignette=angle=PI/4,{fade_filter}{title_overlay}"
            )
        elif template == "lofi":
            vf = (
                f"{base_scale},"
                f"zoompan=z='min(zoom+0.0002,1.06)':d={total_frames}:x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':s={width}x{height}:fps={fps},"
                f"eq=saturation=1.06:contrast=1.04,noise=alls=8:allf=t+u,vignette=angle=PI/5,{fade_filter}{title_overlay}"
            )
        elif template == "lyrics" and lyrics.strip():
            first_line = _escape_drawtext(lyrics.strip().splitlines()[0][:64])
            vf = (
                f"{base_scale},eq=brightness=-0.12,{fade_filter}{title_overlay},"
                f"drawtext=text='{first_line}':fontcolor=white@0.95:fontsize={int(height*0.04)}:"
                f"x=(w-text_w)/2:y=h*0.78:shadowcolor=black@0.8:shadowx=2:shadowy=2"
            )
        else:
            # Template A: Cinematic slow zoom & fade
            vf = (
                f"{base_scale},"
                f"zoompan=z='min(zoom+0.0003,1.10)':d={total_frames}:x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':s={width}x{height}:fps={fps},"
                f"{fade_filter}{title_overlay}"
            )

        return [
            ffmpeg_bin, "-y",
            "-loop", "1", "-framerate", str(fps), "-i", str(poster_src),
            "-i", str(audio_src),
            "-vf", vf,
            *self._encoding_args(codec, preset, crf, audio_bitrate, fps),
            "-shortest", str(dest),
        ]

    def _build_basic_fallback_command(
        self,
        ffmpeg_bin: str,
        poster_src: Path,
        audio_src: Path,
        dest: Path,
        width: int,
        height: int,
        fps: int,
        audio_bitrate: str,
        preset: str,
        crf: str,
    ) -> List[str]:
        return [
            ffmpeg_bin, "-y",
            "-loop", "1", "-i", str(poster_src),
            "-i", str(audio_src),
            "-vf", f"scale={width}:{height}:force_original_aspect_ratio=increase,crop={width}:{height}",
            *self._encoding_args("libx264", preset, crf, audio_bitrate, fps),
            "-shortest", str(dest),
        ]

    def _encoding_args(self, codec: str, preset: str, crf: str, audio_bitrate: str, fps: int) -> List[str]:
        if codec == "h264_nvenc":
            return [
                "-c:v", "h264_nvenc",
                "-preset", "p4",
                "-cq", crf,
                "-c:a", "aac",
                "-b:a", audio_bitrate,
                "-r", str(fps),
                "-pix_fmt", "yuv420p",
                "-movflags", "+faststart",
            ]
        return [
            "-c:v", "libx264",
            "-preset", preset,
            "-crf", crf,
            "-c:a", "aac",
            "-b:a", audio_bitrate,
            "-r", str(fps),
            "-pix_fmt", "yuv420p",
            "-movflags", "+faststart",
        ]

    def _probe_video(self, video_path: Path, default_duration: float) -> Dict[str, Any]:
        ffprobe_bin = find_ffprobe_binary(self.settings.ffprobe_path)
        if not ffprobe_bin:
            return {"duration_seconds": default_duration}
        try:
            proc = subprocess.run(
                [
                    ffprobe_bin, "-v", "error",
                    "-show_entries", "format=duration",
                    "-of", "default=noprint_wrappers=1:nokey=1",
                    str(video_path),
                ],
                capture_output=True,
                text=True,
                timeout=10,
                check=False,
            )
            if proc.returncode == 0 and proc.stdout.strip():
                return {"duration_seconds": round(float(proc.stdout.strip()), 2)}
        except Exception:
            pass
        return {"duration_seconds": default_duration}
