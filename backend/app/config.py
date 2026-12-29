from __future__ import annotations

import ctypes
import os
import platform
import shutil
import subprocess
from functools import lru_cache
from pathlib import Path
from typing import Any, Dict, List

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parents[2]


def _default_db_url() -> str:
    db_path = (PROJECT_ROOT / "database" / "app.db").resolve()
    return f"sqlite:///{db_path.as_posix()}"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=str(PROJECT_ROOT / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    app_name: str = "AutoTune AI Studio"
    app_env: str = "development"
    timezone: str = "Asia/Kolkata"
    api_host: str = "127.0.0.1"
    api_port: int = 8000
    cors_origins: str = "http://localhost:5173,http://127.0.0.1:5173,http://localhost:3000"

    # Zero-cost enforcement
    zero_cost_mode: bool = True
    allow_paid_apis: bool = False

    # Gemini
    gemini_api_key: str = ""
    gemini_model: str = "gemini-2.5-flash"
    gemini_fallback_models: str = "gemini-2.0-flash,gemini-2.0-flash-lite"
    gemini_daily_max_requests: int = 200

    # YouTube Data API v3 & OAuth
    youtube_client_id: str = ""
    youtube_client_secret: str = ""
    youtube_redirect_uri: str = "http://127.0.0.1:8000/api/youtube/oauth/callback"
    youtube_api_key: str = ""
    youtube_daily_quota_limit: int = 10000
    youtube_default_category_id: str = "10"
    youtube_default_privacy: str = "private"

    # Music Providers
    primary_music_provider: str = "suno"
    fallback_music_provider: str = "ace_step"
    suno_daily_max_attempts: int = 5
    suno_share_url: str = ""
    suno_allow_commercial_free_tier: bool = False

    # Local Open-Source AI Services
    ace_step_api_url: str = "http://127.0.0.1:8001"
    comfyui_api_url: str = "http://127.0.0.1:8188"
    comfyui_default_workflow: str = "flux1_schnell"
    comfyui_fallback_workflow: str = "sd_xl_base"

    # Paths & Database
    database_url: str = Field(default_factory=_default_db_url)
    outputs_dir: str = str(PROJECT_ROOT / "outputs")
    assets_dir: str = str(PROJECT_ROOT / "assets")
    prompts_dir: str = str(PROJECT_ROOT / "prompts")
    logs_dir: str = str(PROJECT_ROOT / "logs")
    credentials_encryption_key: str = ""

    # Scheduler
    scheduler_enabled: bool = True
    daily_run_time: str = "07:00"
    daily_publish_time: str = "18:00"
    daily_analytics_time: str = "22:00"
    daily_generation_limit: int = 5
    daily_upload_limit: int = 1
    primary_niche: str = "Epic cinematic music"

    # Audio & Video
    audio_target_lufs: float = -14.0
    video_width: int = 1920
    video_height: int = 1080
    video_fps: int = 30
    video_template: str = "cinematic"
    video_crf: int = 20
    video_preset: str = "fast"
    video_audio_bitrate: str = "192k"
    ffmpeg_path: str = ""
    ffprobe_path: str = ""

    # Publishing Safety Gates
    auto_publish: bool = False
    require_rights_validation: bool = True
    require_quality_validation: bool = True
    channel_name: str = "AutoTune AI Studio"
    channel_watermark_text: str = "AutoTune AI Studio"

    # Telegram
    telegram_bot_token: str = ""
    telegram_chat_id: str = ""

    # Dry-run
    dry_run: bool = False

    def resolve_path(self, raw_path: str) -> Path:
        p = Path(raw_path)
        if not p.is_absolute():
            p = (PROJECT_ROOT / p).resolve()
        return p

    @property
    def outputs_path(self) -> Path:
        return self.resolve_path(self.outputs_dir)

    @property
    def music_dir(self) -> Path:
        return self.outputs_path / "music"

    @property
    def posters_dir(self) -> Path:
        return self.outputs_path / "posters"

    @property
    def videos_dir(self) -> Path:
        return self.outputs_path / "videos"

    @property
    def thumbnails_dir(self) -> Path:
        return self.outputs_path / "thumbnails"

    @property
    def assets_path(self) -> Path:
        return self.resolve_path(self.assets_dir)

    @property
    def prompts_path(self) -> Path:
        return self.resolve_path(self.prompts_dir)

    @property
    def logs_path(self) -> Path:
        return self.resolve_path(self.logs_dir)

    @property
    def database_dir(self) -> Path:
        return PROJECT_ROOT / "database"

    @property
    def cors_origin_list(self) -> List[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]

    @property
    def gemini_model_candidates(self) -> List[str]:
        models = [self.gemini_model.strip()] if self.gemini_model.strip() else []
        for m in self.gemini_fallback_models.split(","):
            ms = m.strip()
            if ms and ms not in models:
                models.append(ms)
        return models or ["gemini-2.5-flash", "gemini-2.0-flash"]

    def ensure_directories(self) -> None:
        for d in (
            self.database_dir,
            self.music_dir,
            self.posters_dir,
            self.videos_dir,
            self.thumbnails_dir,
            self.assets_path / "fonts",
            self.assets_path / "templates",
            self.logs_path,
        ):
            d.mkdir(parents=True, exist_ok=True)


def find_ffmpeg_binary(configured: str = "") -> str | None:
    if configured and Path(configured).is_file():
        return configured
    found = shutil.which("ffmpeg")
    if found:
        return found
    try:
        import imageio_ffmpeg  # type: ignore

        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        return None


def find_ffprobe_binary(configured: str = "") -> str | None:
    if configured and Path(configured).is_file():
        return configured
    return shutil.which("ffprobe")


def detect_hardware() -> Dict[str, Any]:
    """Inspect CPU, RAM, disk, FFmpeg, and NVIDIA GPU availability safely."""
    cpu_count = os.cpu_count() or 1
    ram_total_gb = 0.0
    ram_available_gb = 0.0

    if platform.system() == "Windows":
        try:
            class _MemoryStatusEx(ctypes.Structure):
                _fields_ = [
                    ("dwLength", ctypes.c_ulong),
                    ("dwMemoryLoad", ctypes.c_ulong),
                    ("ullTotalPhys", ctypes.c_ulonglong),
                    ("ullAvailPhys", ctypes.c_ulonglong),
                    ("ullTotalPageFile", ctypes.c_ulonglong),
                    ("ullAvailPageFile", ctypes.c_ulonglong),
                    ("ullTotalVirtual", ctypes.c_ulonglong),
                    ("ullAvailVirtual", ctypes.c_ulonglong),
                    ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
                ]

            stat = _MemoryStatusEx()
            stat.dwLength = ctypes.sizeof(stat)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(stat)):
                ram_total_gb = round(stat.ullTotalPhys / (1024**3), 2)
                ram_available_gb = round(stat.ullAvailPhys / (1024**3), 2)
        except Exception:
            pass
    else:
        try:
            with open("/proc/meminfo", "r", encoding="utf-8") as fh:
                meminfo = fh.read()
            for line in meminfo.splitlines():
                if line.startswith("MemTotal:"):
                    ram_total_gb = round(int(line.split()[1]) / (1024**2), 2)
                elif line.startswith("MemAvailable:"):
                    ram_available_gb = round(int(line.split()[1]) / (1024**2), 2)
        except Exception:
            pass

    disk_free_gb = 0.0
    disk_total_gb = 0.0
    try:
        usage = shutil.disk_usage(PROJECT_ROOT)
        disk_free_gb = round(usage.free / (1024**3), 2)
        disk_total_gb = round(usage.total / (1024**3), 2)
    except Exception:
        pass

    gpu_name = None
    vram_gb = 0.0
    cuda_available = False
    nvidia_smi = shutil.which("nvidia-smi")
    if nvidia_smi:
        try:
            proc = subprocess.run(
                [nvidia_smi, "--query-gpu=name,memory.total", "--format=csv,noheader,nounits"],
                capture_output=True,
                text=True,
                timeout=5,
                check=False,
            )
            if proc.returncode == 0 and proc.stdout.strip():
                first = proc.stdout.strip().splitlines()[0]
                parts = [p.strip() for p in first.split(",")]
                gpu_name = parts[0]
                if len(parts) > 1:
                    vram_gb = round(float(parts[1]) / 1024.0, 2)
                cuda_available = True
        except Exception:
            pass

    if not cuda_available:
        try:
            import torch  # type: ignore

            if torch.cuda.is_available():
                cuda_available = True
                gpu_name = torch.cuda.get_device_name(0)
                props = torch.cuda.get_device_properties(0)
                vram_gb = round(props.total_memory / (1024**3), 2)
        except Exception:
            pass

    ace_step_tier = "cpu_limited"
    if vram_gb >= 20:
        ace_step_tier = "xl_recommended"
    elif vram_gb >= 12:
        ace_step_tier = "xl_offload"
    elif vram_gb >= 8:
        ace_step_tier = "standard_recommended"
    elif vram_gb >= 4:
        ace_step_tier = "low_vram_offload"
    elif ram_total_gb >= 16:
        ace_step_tier = "cpu_slow"

    flux_capable = vram_gb >= 8 or (vram_gb >= 6 and ram_total_gb >= 16)
    sd_capable = vram_gb >= 4 or ram_total_gb >= 12

    warnings: List[str] = []
    if not cuda_available:
        warnings.append(
            "No NVIDIA CUDA GPU detected. Running ACE-Step 1.5 or FLUX.1 Schnell locally will be very slow or exceed memory; connect a remote self-hosted LAN GPU or use authorized audio import."
        )
    if ram_total_gb and ram_total_gb < 12:
        warnings.append(
            f"System RAM is {ram_total_gb:.2f} GB (<12 GB recommended for local diffusion/music models)."
        )
    if disk_free_gb and disk_free_gb < 25:
        warnings.append(
            f"Free disk space is {disk_free_gb:.2f} GB (<25 GB recommended before downloading AI model weights)."
        )

    ffmpeg_bin = find_ffmpeg_binary()
    if not ffmpeg_bin:
        warnings.append(
            "FFmpeg is not installed on PATH. Install FFmpeg (winget install Gyan.FFmpeg) or pip install imageio-ffmpeg."
        )

    return {
        "os": platform.platform(),
        "cpu_cores": cpu_count,
        "ram_total_gb": ram_total_gb,
        "ram_available_gb": ram_available_gb,
        "disk_total_gb": disk_total_gb,
        "disk_free_gb": disk_free_gb,
        "cuda_available": cuda_available,
        "gpu_name": gpu_name or "CPU / Integrated Graphics",
        "vram_gb": vram_gb,
        "ace_step_tier": ace_step_tier,
        "ace_step_local_viable": vram_gb >= 4 or ram_total_gb >= 16,
        "flux_schnell_viable": flux_capable,
        "sd_fallback_viable": sd_capable,
        "ffmpeg_available": bool(ffmpeg_bin),
        "ffmpeg_path": ffmpeg_bin,
        "ffprobe_available": bool(find_ffprobe_binary()),
        "warnings": warnings,
    }


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    settings = Settings()
    settings.ensure_directories()
    return settings
