from __future__ import annotations

import hashlib
import ipaddress
import os
import re
import socket
from pathlib import Path
from typing import Iterable, Optional
from urllib.parse import urlparse

from cryptography.fernet import Fernet, InvalidToken

from app.config import PROJECT_ROOT, get_settings

SECRET_PATTERN = re.compile(
    r"(AIza[0-9A-Za-z\-_]{20,}|ya29\.[0-9A-Za-z\-_\.]+|GOCSPX-[0-9A-Za-z\-_]+|\d{8,12}:[A-Za-z0-9_\-]{30,}|Bearer\s+[A-Za-z0-9\-_\.=]+)",
    re.IGNORECASE,
)

SENSITIVE_KEY_NAMES = (
    "api_key",
    "secret",
    "token",
    "password",
    "cookie",
    "credential",
    "oauth",
)


def is_sensitive_key(key: str) -> bool:
    lk = key.lower()
    return any(term in lk for term in SENSITIVE_KEY_NAMES)


def redact_secrets(text: str, extra_secrets: Optional[Iterable[str]] = None) -> str:
    if not text:
        return text
    cleaned = SECRET_PATTERN.sub("[REDACTED]", str(text))
    if extra_secrets:
        for secret in extra_secrets:
            if secret and len(secret) >= 6:
                cleaned = cleaned.replace(secret, "[REDACTED]")
    return cleaned


def _get_or_create_fernet() -> Fernet:
    settings = get_settings()
    raw_key = settings.credentials_encryption_key.strip()
    if raw_key:
        try:
            return Fernet(raw_key.encode("utf-8"))
        except Exception:
            # Derive a valid Fernet key deterministically from arbitrary passphrase
            digest = hashlib.sha256(raw_key.encode("utf-8")).digest()
            import base64

            return Fernet(base64.urlsafe_b64encode(digest))

    key_file = PROJECT_ROOT / "database" / ".secret_key"
    key_file.parent.mkdir(parents=True, exist_ok=True)
    if key_file.exists():
        stored = key_file.read_bytes().strip()
        if stored:
            return Fernet(stored)

    new_key = Fernet.generate_key()
    key_file.write_bytes(new_key)
    try:
        os.chmod(key_file, 0o600)
    except OSError:
        pass
    return Fernet(new_key)


def encrypt_value(plaintext: str) -> str:
    if not plaintext:
        return ""
    return _get_or_create_fernet().encrypt(plaintext.encode("utf-8")).decode("utf-8")


def decrypt_value(ciphertext: str) -> str:
    if not ciphertext:
        return ""
    try:
        return _get_or_create_fernet().decrypt(ciphertext.encode("utf-8")).decode("utf-8")
    except (InvalidToken, ValueError):
        return ""


def sanitize_filename(name: str, max_length: int = 80) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9\-_ ]+", "", name).strip().replace(" ", "_")
    cleaned = re.sub(r"_+", "_", cleaned).strip("_")
    if not cleaned:
        cleaned = "asset"
    return cleaned[:max_length]


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def ensure_within_directory(target: Path, allowed_root: Path) -> Path:
    resolved_target = target.resolve()
    resolved_root = allowed_root.resolve()
    if resolved_target == resolved_root or resolved_root in resolved_target.parents:
        return resolved_target
    raise ValueError(f"Path '{resolved_target}' escapes allowed directory '{resolved_root}'.")


def validate_safe_url(
    url: str,
    *,
    allow_localhost: bool = False,
    allowed_hosts: Optional[Iterable[str]] = None,
) -> str:
    """Validate URLs to prevent SSRF and disallow non-HTTP(S) schemes."""
    parsed = urlparse(url.strip())
    if parsed.scheme not in ("http", "https"):
        raise ValueError(f"Unsupported URL scheme: {parsed.scheme!r}")
    if not parsed.hostname:
        raise ValueError("URL must include a hostname.")

    host = parsed.hostname.lower()
    if allowed_hosts:
        allowed_set = {h.lower() for h in allowed_hosts}
        if host not in allowed_set:
            raise ValueError(f"URL host '{host}' is not in the permitted host list.")

    if allow_localhost and host in ("localhost", "127.0.0.1", "::1"):
        return url.strip()

    try:
        ip_obj = ipaddress.ip_address(host)
        if ip_obj.is_private or ip_obj.is_loopback or ip_obj.is_link_local or ip_obj.is_multicast:
            raise ValueError(f"Disallowed private/internal IP address: {host}")
    except ValueError as exc:
        if "Disallowed" in str(exc):
            raise
        # Hostname, try resolving when strict
        try:
            infos = socket.getaddrinfo(host, None)
            for info in infos:
                addr = info[4][0]
                ip_obj = ipaddress.ip_address(addr)
                if ip_obj.is_private or ip_obj.is_loopback or ip_obj.is_link_local:
                    if not allow_localhost:
                        raise ValueError(f"Hostname '{host}' resolves to internal address '{addr}'.")
        except socket.gaierror:
            # Offline/sandbox environments may fail DNS resolution; let caller handle HTTP errors.
            pass

    return url.strip()
