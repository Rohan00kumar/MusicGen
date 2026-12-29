from __future__ import annotations

import random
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


class ComfyUIUnavailableError(RuntimeError):
    """Raised when local ComfyUI API is unreachable or fails to render."""


class ComfyUIProvider:
    """
    Local ComfyUI REST API adapter supporting:
    - FLUX.1 Schnell (Apache 2.0, commercial use allowed)
    - Stable Diffusion XL Base fallback (CreativeML Open RAIL++-M)
    """

    def __init__(self, cost_guard: Optional[CostGuardService] = None) -> None:
        self.settings = get_settings()
        self.cost_guard = cost_guard or CostGuardService()

    def base_url(self, db: Session) -> str:
        raw = get_setting(db, "COMFYUI_API_URL", self.settings.comfyui_api_url).rstrip("/")
        return validate_safe_url(raw, allow_localhost=True)

    def check_health(self, db: Session) -> Dict[str, Any]:
        hw = detect_hardware()
        url = self.base_url(db)
        reachable = False
        detail = ""
        try:
            with httpx.Client(timeout=3.0) as client:
                resp = client.get(f"{url}/system_stats")
                if resp.status_code == 200:
                    reachable = True
                    detail = "ComfyUI /system_stats online"
                else:
                    detail = f"HTTP {resp.status_code}"
        except Exception as exc:
            detail = str(exc)
        return {
            "url": url,
            "reachable": reachable,
            "detail": detail,
            "flux_schnell_viable": hw["flux_schnell_viable"],
            "sd_fallback_viable": hw["sd_fallback_viable"],
            "license": "Apache-2.0 (FLUX.1-schnell)",
        }

    def build_flux_schnell_workflow(
        self,
        prompt: str,
        *,
        width: int = 1344,
        height: int = 768,
        seed: Optional[int] = None,
        steps: int = 4,
    ) -> Dict[str, Any]:
        used_seed = seed if seed is not None else random.randint(1, 2**31 - 1)
        return {
            "1": {"class_type": "UNETLoader", "inputs": {"unet_name": "flux1-schnell-fp8.safetensors", "weight_dtype": "fp8_e4m3fn"}},
            "2": {"class_type": "DualCLIPLoader", "inputs": {"clip_name1": "clip_l.safetensors", "clip_name2": "t5xxl_fp8_e4m3fn.safetensors", "type": "flux"}},
            "3": {"class_type": "VAELoader", "inputs": {"vae_name": "ae.safetensors"}},
            "4": {"class_type": "CLIPTextEncode", "inputs": {"text": prompt, "clip": ["2", 0]}},
            "5": {"class_type": "EmptySD3LatentImage", "inputs": {"width": width, "height": height, "batch_size": 1}},
            "6": {
                "class_type": "KSampler",
                "inputs": {
                    "seed": used_seed,
                    "steps": steps,
                    "cfg": 1.0,
                    "sampler_name": "euler",
                    "scheduler": "simple",
                    "denoise": 1.0,
                    "model": ["1", 0],
                    "positive": ["4", 0],
                    "negative": ["4", 0],
                    "latent_image": ["5", 0],
                },
            },
            "7": {"class_type": "VAEDecode", "inputs": {"samples": ["6", 0], "vae": ["3", 0]}},
            "8": {"class_type": "SaveImage", "inputs": {"filename_prefix": "autotune_flux", "images": ["7", 0]}},
        }

    def build_sd_workflow(
        self,
        prompt: str,
        negative_prompt: str,
        *,
        width: int = 1280,
        height: int = 720,
        seed: Optional[int] = None,
        steps: int = 24,
    ) -> Dict[str, Any]:
        used_seed = seed if seed is not None else random.randint(1, 2**31 - 1)
        return {
            "1": {"class_type": "CheckpointLoaderSimple", "inputs": {"ckpt_name": "sd_xl_base_1.0.safetensors"}},
            "2": {"class_type": "CLIPTextEncode", "inputs": {"text": prompt, "clip": ["1", 1]}},
            "3": {"class_type": "CLIPTextEncode", "inputs": {"text": negative_prompt, "clip": ["1", 1]}},
            "4": {"class_type": "EmptyLatentImage", "inputs": {"width": width, "height": height, "batch_size": 1}},
            "5": {
                "class_type": "KSampler",
                "inputs": {
                    "seed": used_seed,
                    "steps": steps,
                    "cfg": 7.0,
                    "sampler_name": "dpmpp_2m",
                    "scheduler": "karras",
                    "denoise": 1.0,
                    "model": ["1", 0],
                    "positive": ["2", 0],
                    "negative": ["3", 0],
                    "latent_image": ["4", 0],
                },
            },
            "6": {"class_type": "VAEDecode", "inputs": {"samples": ["5", 0], "vae": ["1", 2]}},
            "7": {"class_type": "SaveImage", "inputs": {"filename_prefix": "autotune_sd", "images": ["6", 0]}},
        }

    def generate(
        self,
        db: Session,
        *,
        song_title: str,
        prompt: str,
        negative_prompt: str,
        workflow_type: str = "flux1_schnell",
        seed: Optional[int] = None,
        workflow_run_id: Optional[int] = None,
        max_wait_seconds: float = 300.0,
    ) -> Dict[str, Any]:
        provider_key = "comfyui_flux" if "flux" in workflow_type.lower() else "comfyui_sd"
        model_label = "FLUX.1-schnell" if provider_key == "comfyui_flux" else "SDXL-Base-1.0"
        license_ref = (
            "https://huggingface.co/black-forest-labs/FLUX.1-schnell (Apache-2.0)"
            if provider_key == "comfyui_flux"
            else "https://huggingface.co/stabilityai/stable-diffusion-xl-base-1.0 (Open RAIL++-M)"
        )

        url = self.base_url(db)
        workflow = (
            self.build_flux_schnell_workflow(prompt, seed=seed)
            if provider_key == "comfyui_flux"
            else self.build_sd_workflow(prompt, negative_prompt, seed=seed)
        )

        try:
            with httpx.Client(timeout=20.0) as client:
                resp = client.post(f"{url}/prompt", json={"prompt": workflow})
                resp.raise_for_status()
                prompt_id = resp.json().get("prompt_id")
                if not prompt_id:
                    raise ComfyUIUnavailableError(f"ComfyUI did not return prompt_id: {resp.text}")
        except Exception as exc:
            raise ComfyUIUnavailableError(f"ComfyUI unavailable at {url}: {exc}") from exc

        log_execution(
            db,
            "comfyui",
            f"Queued {model_label} render ({prompt_id}) for '{song_title}'.",
            workflow_run_id=workflow_run_id,
        )

        deadline = time.monotonic() + max_wait_seconds
        image_info: Optional[Dict[str, Any]] = None
        while time.monotonic() < deadline:
            time.sleep(2.5)
            with httpx.Client(timeout=20.0) as client:
                h_resp = client.get(f"{url}/history/{prompt_id}")
                if h_resp.status_code != 200:
                    continue
                history = h_resp.json()
                entry = history.get(prompt_id)
                if not entry:
                    continue
                outputs = entry.get("outputs", {})
                for node_out in outputs.values():
                    images = node_out.get("images") or []
                    if images:
                        image_info = images[0]
                        break
                if image_info:
                    break

        if not image_info:
            raise ComfyUIUnavailableError(f"ComfyUI render {prompt_id} timed out.")

        filename = image_info["filename"]
        subfolder = image_info.get("subfolder", "")
        img_type = image_info.get("type", "output")
        params = {"filename": filename, "subfolder": subfolder, "type": img_type}

        dest = self.settings.posters_dir / f"{sanitize_filename(song_title)}_{prompt_id[:8]}.png"
        dest.parent.mkdir(parents=True, exist_ok=True)
        with httpx.Client(timeout=60.0) as client:
            v_resp = client.get(f"{url}/view", params=params)
            v_resp.raise_for_status()
            dest.write_bytes(v_resp.content)

        self.cost_guard.record_usage(
            db,
            provider_key,
            "generate_poster",
            model_name=model_label,
            requests_count=1,
            quota_units=1,
            estimated_cost_usd=0.0,
            notes=f"Local ComfyUI prompt_id={prompt_id}",
        )
        return {
            "provider": provider_key,
            "model_name": model_label,
            "image_path": str(dest),
            "license_reference": license_ref,
            "commercial_use_allowed": True,
        }
