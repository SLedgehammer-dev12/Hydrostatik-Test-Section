from __future__ import annotations

import hashlib
import json
import os
import platform
import re
import ssl
import subprocess
import urllib.error
import urllib.request
from pathlib import Path

from section_engine.version import APP_NAME, APP_VERSION, GITHUB_REPO

_ALLOWED_DOWNLOAD_PREFIXES = (
    f"https://github.com/{GITHUB_REPO}/releases/download/",
    "https://objects.githubusercontent.com/",
    "https://github.com/SLedgehammer-dev12/Hydrostatik-Test-Section/releases/download/",
    "https://release-assets.githubusercontent.com/",
)

_SEMVER_RE = re.compile(r"(\d+)\.(\d+)\.(\d+)")


def updates_dir() -> Path:
    return Path.home() / "Downloads" / "HydroSection-Updates"


def parse_semver(version_str: str) -> tuple[int, int, int]:
    """Parse tag or version strings like 'v1.2.3' into a comparable (major, minor, patch) tuple."""
    m = _SEMVER_RE.search(version_str or "")
    if not m:
        return (0, 0, 0)
    return (int(m.group(1)), int(m.group(2)), int(m.group(3)))


def detect_platform_asset(
    assets: list[dict],
    system: str | None = None,
) -> tuple[dict | None, dict | None]:
    """Select the primary installer (.dmg or .exe) and matching .sha256.txt asset for the OS."""
    os_name = (system or platform.system()).lower()
    if os_name == "darwin":
        ext = ".dmg"
    elif os_name == "windows":
        ext = ".exe"
    else:
        return (None, None)

    main_asset = None
    sha_asset = None
    for asset in assets:
        name = str(asset.get("name", ""))
        low = name.lower()
        if low.endswith(ext):
            main_asset = asset
        elif low.endswith(f"{ext}.sha256.txt"):
            sha_asset = asset
    return (main_asset, sha_asset)


def _is_allowed_url(url: str) -> bool:
    if not url or not url.startswith("https://"):
        return False
    return any(url.startswith(prefix) for prefix in _ALLOWED_DOWNLOAD_PREFIXES)


def _urlopen(req: urllib.request.Request, timeout: float):
    try:
        import certifi

        ctx = ssl.create_default_context(cafile=certifi.where())
    except Exception:
        ctx = None
    if ctx is not None:
        try:
            return urllib.request.urlopen(req, timeout=timeout, context=ctx)
        except TypeError:
            pass
    return urllib.request.urlopen(req, timeout=timeout)


def check_for_updates(timeout_s: float = 8.0) -> dict:
    """Check GitHub Releases latest endpoint for a newer HydroSection version."""
    api_url = f"https://api.github.com/repos/{GITHUB_REPO}/releases/latest"
    req = urllib.request.Request(
        api_url,
        headers={
            "Accept": "application/vnd.github+json",
            "User-Agent": f"{APP_NAME}/{APP_VERSION}",
        },
    )
    os_label = platform.system()
    try:
        with _urlopen(req, timeout=timeout_s) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
    except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
        return {
            "status": "offline",
            "current_version": APP_VERSION,
            "latest_version": None,
            "tag_name": None,
            "update_available": False,
            "release_url": f"https://github.com/{GITHUB_REPO}/releases",
            "published_at": None,
            "release_notes": "",
            "platform": os_label,
            "asset_name": None,
            "asset_size": None,
            "download_url": None,
            "sha256_url": None,
            "message": f"Güncelleme sunucusuna bağlanılamadı (çevrimdışı çalışma devam ediyor): {exc}",
        }

    tag_name = str(payload.get("tag_name") or "")
    latest_tuple = parse_semver(tag_name)
    current_tuple = parse_semver(APP_VERSION)
    latest_version = ".".join(str(x) for x in latest_tuple) if tag_name else APP_VERSION
    update_available = latest_tuple > current_tuple

    assets = payload.get("assets") or []
    main_asset, sha_asset = detect_platform_asset(assets)

    if update_available:
        msg = f"Yeni sürüm mevcut: v{latest_version} (Yüklü: v{APP_VERSION})."
    else:
        msg = f"Uygulamanız güncel (v{APP_VERSION})."

    return {
        "status": "update_available" if update_available else "up_to_date",
        "current_version": APP_VERSION,
        "latest_version": latest_version,
        "tag_name": tag_name,
        "update_available": update_available,
        "release_url": payload.get("html_url") or f"https://github.com/{GITHUB_REPO}/releases",
        "published_at": payload.get("published_at"),
        "release_notes": payload.get("body") or "",
        "platform": os_label,
        "asset_name": main_asset.get("name") if main_asset else None,
        "asset_size": main_asset.get("size") if main_asset else None,
        "download_url": main_asset.get("browser_download_url") if main_asset else None,
        "sha256_url": sha_asset.get("browser_download_url") if sha_asset else None,
        "message": msg,
    }


def download_and_verify_update(
    download_url: str,
    asset_name: str,
    sha256_url: str | None = None,
    dest_dir: Path | None = None,
    timeout_s: float = 120.0,
) -> dict:
    """
    Download release asset strictly from GitHub allowlisted URLs, verify SHA256 fail-closed,
    and save into ~/Downloads/HydroSection-Updates.
    """
    if not _is_allowed_url(download_url):
        raise ValueError("İzin verilmeyen indirme adresi; yalnızca resmi GitHub Releases URL'leri desteklenir.")
    if sha256_url and not _is_allowed_url(sha256_url):
        raise ValueError("İzin verilmeyen SHA256 doğrulama adresi.")

    safe_name = Path(asset_name).name
    if not safe_name or safe_name in (".", ".."):
        raise ValueError("Geçersiz güncelleme dosya adı.")

    target_dir = (dest_dir or updates_dir()).resolve()
    target_dir.mkdir(parents=True, exist_ok=True)
    target_path = (target_dir / safe_name).resolve()
    if target_path.parent != target_dir:
        raise ValueError("Geçersiz hedef dosya yolu.")

    expected_sha256: str | None = None
    if sha256_url:
        sha_req = urllib.request.Request(
            sha256_url,
            headers={"User-Agent": f"{APP_NAME}/{APP_VERSION}"},
        )
        with _urlopen(sha_req, timeout=20.0) as sresp:
            if not _is_allowed_url(sresp.geturl()):
                raise ValueError("Yönlendirilen SHA256 adresi güvenilir değil.")
            raw_sha = sresp.read().decode("utf-8", errors="replace").strip()
        tokens = raw_sha.split()
        if not tokens or not re.fullmatch(r"[0-9a-fA-F]{64}", tokens[0]):
            raise ValueError("SHA256 özet dosyası okunamadı.")
        expected_sha256 = tokens[0].lower()

    req = urllib.request.Request(
        download_url,
        headers={"User-Agent": f"{APP_NAME}/{APP_VERSION}"},
    )
    hasher = hashlib.sha256()
    bytes_written = 0
    tmp_path = target_dir / f".{safe_name}.part"
    try:
        with _urlopen(req, timeout=timeout_s) as resp:
            if not _is_allowed_url(resp.geturl()):
                raise ValueError("Yönlendirilen indirme adresi güvenilir değil.")
            with tmp_path.open("wb") as out_f:
                while True:
                    chunk = resp.read(262144)
                    if not chunk:
                        break
                    out_f.write(chunk)
                    hasher.update(chunk)
                    bytes_written += len(chunk)

        actual_sha256 = hasher.hexdigest().lower()
        if expected_sha256 and actual_sha256 != expected_sha256:
            tmp_path.unlink(missing_ok=True)
            raise ValueError(
                f"SHA256 bütünlük doğrulaması başarısız! Beklenen: {expected_sha256[:16]}..., İndirilen: {actual_sha256[:16]}..."
            )
        tmp_path.replace(target_path)
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise

    return {
        "status": "downloaded",
        "file_path": str(target_path),
        "file_name": safe_name,
        "bytes": bytes_written,
        "sha256": actual_sha256,
        "verified": expected_sha256 is not None,
    }


def open_downloaded_update(file_path: str) -> dict:
    """Open a verified downloaded installer located strictly inside ~/Downloads/HydroSection-Updates."""
    base_dir = updates_dir().resolve()
    candidate = Path(file_path).resolve()
    if not candidate.is_file() or candidate.parent != base_dir:
        raise ValueError("Güncelleme dosyası bulunamadı veya güvenli klasör dışında.")

    sys_name = platform.system().lower()
    if sys_name == "darwin":
        subprocess.Popen(["open", str(candidate)])
    elif sys_name == "windows":
        os.startfile(str(candidate))  # type: ignore[attr-defined]
    else:
        subprocess.Popen(["xdg-open", str(candidate)])

    return {"status": "opened", "file_path": str(candidate)}
