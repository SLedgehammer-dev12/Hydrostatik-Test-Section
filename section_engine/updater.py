from __future__ import annotations

import hashlib
import json
import os
import platform
import posixpath
import re
import ssl
import subprocess
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from section_engine.version import APP_NAME, APP_VERSION, GITHUB_REPO

_ALLOWED_INITIAL_PREFIXES = (
    f"https://github.com/{GITHUB_REPO}/releases/download/",
)
_ALLOWED_REDIRECT_PREFIXES = _ALLOWED_INITIAL_PREFIXES + (
    "https://objects.githubusercontent.com/",
    "https://release-assets.githubusercontent.com/",
)
_ALLOWED_INSTALLER_EXTS = {".dmg", ".exe"}
MAX_UPDATE_BYTES = 500 * 1024 * 1024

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
    machine: str | None = None,
) -> tuple[dict | None, dict | None]:
    """Select the primary installer (.dmg or .exe) and matching .sha256.txt asset for the OS and CPU architecture."""
    os_name = (system or platform.system()).lower()
    arch = (machine or platform.machine()).lower()
    if os_name == "darwin":
        ext = ".dmg"
    elif os_name == "windows":
        ext = ".exe"
    else:
        return (None, None)

    main_candidates = [
        asset for asset in assets if str(asset.get("name", "")).lower().endswith(ext)
    ]
    sha_candidates = [
        asset
        for asset in assets
        if str(asset.get("name", "")).lower().endswith(f"{ext}.sha256.txt")
    ]
    if not main_candidates:
        return (None, None)

    main_asset: dict | None = None
    if os_name == "darwin":
        arm_tags = ("arm64", "aarch64", "apple-silicon")
        x64_tags = ("x86_64", "amd64", "x64", "intel")
        if arch in ("arm64", "aarch64"):
            main_asset = next(
                (a for a in main_candidates if any(t in str(a.get("name", "")).lower() for t in arm_tags)),
                None,
            ) or next(
                (a for a in main_candidates if not any(t in str(a.get("name", "")).lower() for t in x64_tags)),
                None,
            )
        elif arch in ("x86_64", "amd64", "x64"):
            main_asset = next(
                (a for a in main_candidates if any(t in str(a.get("name", "")).lower() for t in x64_tags)),
                None,
            ) or next(
                (a for a in main_candidates if not any(t in str(a.get("name", "")).lower() for t in arm_tags)),
                None,
            )
        else:
            main_asset = main_candidates[0]
    else:
        win_x64_tags = ("x64", "amd64", "x86_64", "win64")
        if arch in ("amd64", "x86_64", "x64", ""):
            main_asset = (
                next(
                    (
                        a
                        for a in main_candidates
                        if "setup" in str(a.get("name", "")).lower()
                        and any(t in str(a.get("name", "")).lower() for t in win_x64_tags)
                    ),
                    None,
                )
                or next(
                    (a for a in main_candidates if "setup" in str(a.get("name", "")).lower()),
                    None,
                )
                or next(
                    (a for a in main_candidates if any(t in str(a.get("name", "")).lower() for t in win_x64_tags)),
                    main_candidates[0],
                )
            )
        else:
            main_asset = next(
                (a for a in main_candidates if "setup" in str(a.get("name", "")).lower()),
                main_candidates[0],
            )

    if main_asset is None:
        return (None, None)

    expected_sha_name = f"{str(main_asset.get('name', '')).lower()}.sha256.txt"
    sha_asset = next(
        (a for a in sha_candidates if str(a.get("name", "")).lower() == expected_sha_name),
        sha_candidates[0] if len(sha_candidates) == 1 else None,
    )
    return (main_asset, sha_asset)


_ALLOWED_REDIRECT_HOSTS = {
    "objects.githubusercontent.com",
    "release-assets.githubusercontent.com",
}
_STDLIB_URLOPEN = urllib.request.urlopen


def _is_allowed_url(url: str, *, allow_redirect_hosts: bool = False) -> bool:
    if not url or not url.startswith("https://"):
        return False
    try:
        parts = urllib.parse.urlsplit(url)
    except ValueError:
        return False
    if parts.scheme != "https":
        return False
    if parts.username is not None or parts.password is not None or parts.port is not None:
        return False
    host = (parts.hostname or "").lower()
    raw_path = parts.path or ""
    decoded_path = urllib.parse.unquote(raw_path)
    if "\\" in raw_path or "\\" in decoded_path:
        return False
    if ".." in raw_path.split("/") or ".." in decoded_path.split("/"):
        return False
    norm_path = posixpath.normpath(decoded_path)
    expected_prefix = f"/{GITHUB_REPO}/releases/download/"
    if host == "github.com" and norm_path.startswith(expected_prefix):
        return True
    if allow_redirect_hosts and host in _ALLOWED_REDIRECT_HOSTS:
        return True
    return False


class _SafeRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not _is_allowed_url(newurl, allow_redirect_hosts=True):
            raise urllib.error.URLError(
                f"Yönlendirilen adres güvenilir değil: {newurl}"
            )
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _urlopen(req: urllib.request.Request, timeout: float, *, validate_redirects: bool = False):
    try:
        import certifi

        ctx = ssl.create_default_context(cafile=certifi.where())
    except Exception:
        ctx = None
    # Preserve monkeypatched urllib.request.urlopen in tests
    if urllib.request.urlopen is not _STDLIB_URLOPEN:
        if ctx is not None:
            try:
                return urllib.request.urlopen(req, timeout=timeout, context=ctx)
            except TypeError:
                pass
        return urllib.request.urlopen(req, timeout=timeout)

    handlers: list[urllib.request.BaseHandler] = []
    if ctx is not None:
        handlers.append(urllib.request.HTTPSHandler(context=ctx))
    if validate_redirects:
        handlers.append(_SafeRedirectHandler())
    opener = urllib.request.build_opener(*handlers)
    return opener.open(req, timeout=timeout)


def _proxy_hint() -> str:
    """Uygulama süreci HTTP(S)_PROXY ortam değişkeniyle başlatıldıysa, ulaşılamayan proxy'yi belirtir."""
    for key in ("HTTPS_PROXY", "https_proxy", "HTTP_PROXY", "http_proxy"):
        val = os.environ.get(key)
        if val:
            return (
                f" — Uygulama '{key}={val}' proxy ayarıyla başlatılmış; proxy erişilemiyorsa "
                "uygulamayı bu değişken olmadan (kendi Terminal'inizden) yeniden başlatın."
            )
    return ""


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
    arch_label = platform.machine()
    base_fallback = {
        "current_version": APP_VERSION,
        "latest_version": None,
        "tag_name": None,
        "update_available": False,
        "release_url": f"https://github.com/{GITHUB_REPO}/releases",
        "published_at": None,
        "release_notes": "",
        "platform": os_label,
        "arch": arch_label,
        "asset_name": None,
        "asset_size": None,
        "download_url": None,
        "sha256_url": None,
    }
    try:
        with _urlopen(req, timeout=timeout_s) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        if exc.code in (403, 429):
            return {
                **base_fallback,
                "status": "rate_limited",
                "message": (
                    f"GitHub API istek sınırına ulaşıldı (HTTP {exc.code}); "
                    "çevrimdışı çalışma kesintisiz devam ediyor."
                ),
            }
        if exc.code == 404:
            return {
                **base_fallback,
                "status": "no_release",
                "message": "Henüz yayınlanmış bir sürüm bulunamadı (HTTP 404).",
            }
        return {
            **base_fallback,
            "status": "offline",
            "message": f"Güncelleme sunucusuna bağlanılamadı (HTTP {exc.code}): {exc}",
        }
    except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
        return {
            **base_fallback,
            "status": "offline",
            "message": (
                f"Güncelleme sunucusuna bağlanılamadı (çevrimdışı çalışma devam ediyor): {exc}"
                f"{_proxy_hint()}"
            ),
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
        "arch": arch_label,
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
    if not _is_allowed_url(download_url, allow_redirect_hosts=False):
        raise ValueError("İzin verilmeyen indirme adresi; yalnızca resmi GitHub Releases URL'leri desteklenir.")
    if not sha256_url:
        raise ValueError("SHA256 doğrulama adresi zorunludur; doğrulanmamış güncelleme indirilemez.")
    if not _is_allowed_url(sha256_url, allow_redirect_hosts=False):
        raise ValueError("İzin verilmeyen SHA256 doğrulama adresi.")

    safe_name = Path(asset_name).name
    if not safe_name or safe_name in (".", "..") or Path(safe_name).suffix.lower() not in _ALLOWED_INSTALLER_EXTS:
        raise ValueError("Geçersiz güncelleme dosya adı; yalnızca .dmg veya .exe desteklenir.")

    target_dir = (dest_dir or updates_dir()).resolve()
    target_dir.mkdir(parents=True, exist_ok=True)
    target_path = (target_dir / safe_name).resolve()
    if target_path.parent != target_dir:
        raise ValueError("Geçersiz hedef dosya yolu.")

    sha_req = urllib.request.Request(
        sha256_url,
        headers={"User-Agent": f"{APP_NAME}/{APP_VERSION}"},
    )
    with _urlopen(sha_req, timeout=20.0, validate_redirects=True) as sresp:
        if not _is_allowed_url(sresp.geturl(), allow_redirect_hosts=True):
            raise ValueError("Yönlendirilen SHA256 adresi güvenilir değil.")
        raw_sha = sresp.read(8192).decode("utf-8", errors="replace").strip()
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
    tmp_path = target_dir / f".{safe_name}.{os.getpid()}.part"
    try:
        with _urlopen(req, timeout=timeout_s, validate_redirects=True) as resp:
            if not _is_allowed_url(resp.geturl(), allow_redirect_hosts=True):
                raise ValueError("Yönlendirilen indirme adresi güvenilir değil.")
            with tmp_path.open("wb") as out_f:
                while True:
                    chunk = resp.read(262144)
                    if not chunk:
                        break
                    bytes_written += len(chunk)
                    if bytes_written > MAX_UPDATE_BYTES:
                        raise ValueError("Güncelleme paketi maksimum boyut sınırını (500 MB) aşıyor.")
                    out_f.write(chunk)
                    hasher.update(chunk)

        actual_sha256 = hasher.hexdigest().lower()
        if actual_sha256 != expected_sha256:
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
        "verified": True,
    }


def open_downloaded_update(file_path: str) -> dict:
    """Open a verified downloaded installer located strictly inside ~/Downloads/HydroSection-Updates."""
    base_dir = updates_dir().resolve()
    candidate = Path(file_path).resolve()
    if not candidate.is_file() or candidate.parent != base_dir:
        raise ValueError("Güncelleme dosyası bulunamadı veya güvenli klasör dışında.")
    if candidate.suffix.lower() not in _ALLOWED_INSTALLER_EXTS:
        raise ValueError("İzin verilmeyen kurulum dosya uzantısı; yalnızca .dmg veya .exe açılabilir.")

    sys_name = platform.system().lower()
    if sys_name == "darwin":
        subprocess.Popen(["open", str(candidate)])
    elif sys_name == "windows":
        os.startfile(str(candidate))  # type: ignore[attr-defined]
    else:
        subprocess.Popen(["xdg-open", str(candidate)])

    return {"status": "opened", "file_path": str(candidate)}
