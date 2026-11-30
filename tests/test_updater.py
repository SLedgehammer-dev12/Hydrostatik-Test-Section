from __future__ import annotations

import hashlib
import io
import json
import urllib.error
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.main import app
from section_engine.updater import (
    check_for_updates,
    detect_platform_asset,
    download_and_verify_update,
    parse_semver,
)
from section_engine.version import APP_VERSION


class _MockResp(io.BytesIO):
    def __init__(self, payload: bytes, url: str):
        super().__init__(payload)
        self._url = url

    def geturl(self) -> str:
        return self._url

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


def test_parse_semver_and_platform_assets():
    assert parse_semver("v1.0.0") == (1, 0, 0)
    assert parse_semver("v2.14.3-rc1") == (2, 14, 3)
    assert parse_semver("invalid") == (0, 0, 0)

    assets = [
        {
            "name": "HydroSection-v1.1.0-macOS-arm64.dmg",
            "size": 118000000,
            "browser_download_url": "https://github.com/SLedgehammer-dev12/Hydrostatik-Test-Section/releases/download/v1.1.0/HydroSection-v1.1.0-macOS-arm64.dmg",
        },
        {
            "name": "HydroSection-v1.1.0-macOS-arm64.dmg.sha256.txt",
            "size": 102,
            "browser_download_url": "https://github.com/SLedgehammer-dev12/Hydrostatik-Test-Section/releases/download/v1.1.0/HydroSection-v1.1.0-macOS-arm64.dmg.sha256.txt",
        },
        {
            "name": "HydroSection-v1.1.0-Windows-x64.exe",
            "size": 115000000,
            "browser_download_url": "https://github.com/SLedgehammer-dev12/Hydrostatik-Test-Section/releases/download/v1.1.0/HydroSection-v1.1.0-Windows-x64.exe",
        },
        {
            "name": "HydroSection-v1.1.0-Windows-x64.exe.sha256.txt",
            "size": 102,
            "browser_download_url": "https://github.com/SLedgehammer-dev12/Hydrostatik-Test-Section/releases/download/v1.1.0/HydroSection-v1.1.0-Windows-x64.exe.sha256.txt",
        },
    ]

    mac_main, mac_sha = detect_platform_asset(assets, system="Darwin")
    assert mac_main["name"].endswith(".dmg")
    assert mac_sha["name"].endswith(".dmg.sha256.txt")

    win_main, win_sha = detect_platform_asset(assets, system="Windows")
    assert win_main["name"].endswith(".exe")
    assert win_sha["name"].endswith(".exe.sha256.txt")


def test_check_for_updates_states(monkeypatch):
    # 1. Newer version available
    def mock_newer(req, timeout=8.0):
        body = json.dumps(
            {
                "tag_name": "v99.1.0",
                "html_url": "https://github.com/SLedgehammer-dev12/Hydrostatik-Test-Section/releases/tag/v99.1.0",
                "body": "Test release notes",
                "published_at": "2026-12-01T10:00:00Z",
                "assets": [
                    {
                        "name": "HydroSection-v99.1.0-macOS-arm64.dmg",
                        "size": 120000000,
                        "browser_download_url": "https://github.com/SLedgehammer-dev12/Hydrostatik-Test-Section/releases/download/v99.1.0/HydroSection-v99.1.0-macOS-arm64.dmg",
                    },
                    {
                        "name": "HydroSection-v99.1.0-Windows-x64.exe",
                        "size": 115000000,
                        "browser_download_url": "https://github.com/SLedgehammer-dev12/Hydrostatik-Test-Section/releases/download/v99.1.0/HydroSection-v99.1.0-Windows-x64.exe",
                    },
                ],
            }
        ).encode("utf-8")
        return _MockResp(body, req.full_url)

    monkeypatch.setattr("urllib.request.urlopen", mock_newer)
    res = check_for_updates()
    assert res["status"] == "update_available"
    assert res["update_available"] is True
    assert res["latest_version"] == "99.1.0"

    # 2. Up-to-date
    def mock_same(req, timeout=8.0):
        body = json.dumps({"tag_name": f"v{APP_VERSION}", "assets": []}).encode("utf-8")
        return _MockResp(body, req.full_url)

    monkeypatch.setattr("urllib.request.urlopen", mock_same)
    res2 = check_for_updates()
    assert res2["status"] == "up_to_date"
    assert res2["update_available"] is False

    # 3. Offline fallback
    def mock_offline(req, timeout=8.0):
        raise urllib.error.URLError("offline")

    monkeypatch.setattr("urllib.request.urlopen", mock_offline)
    res3 = check_for_updates()
    assert res3["status"] == "offline"
    assert res3["update_available"] is False


def test_download_and_verify_update_fail_closed(monkeypatch, tmp_path: Path):
    base = "https://github.com/SLedgehammer-dev12/Hydrostatik-Test-Section/releases/download/v1.0.1/"
    payload = b"dummy-installer-binary-content"
    good_sha = hashlib.sha256(payload).hexdigest()

    # Disallowed URL rejected
    with pytest.raises(ValueError, match="İzin verilmeyen"):
        download_and_verify_update("https://evil.example.com/app.exe", "app.exe", dest_dir=tmp_path)

    # Valid download + matching SHA256 passes
    def mock_valid(req, timeout=120.0):
        url = req.full_url
        if url.endswith(".sha256.txt"):
            return _MockResp(f"{good_sha}  app.dmg\n".encode("utf-8"), url)
        return _MockResp(payload, url)

    monkeypatch.setattr("urllib.request.urlopen", mock_valid)
    out = download_and_verify_update(base + "app.dmg", "app.dmg", sha256_url=base + "app.dmg.sha256.txt", dest_dir=tmp_path)
    assert out["verified"] is True
    assert Path(out["file_path"]).is_file()

    # Corrupted binary fails closed and removes file
    def mock_corrupt(req, timeout=120.0):
        url = req.full_url
        if url.endswith(".sha256.txt"):
            return _MockResp(("0" * 64 + "  bad.dmg\n").encode("utf-8"), url)
        return _MockResp(payload, url)

    monkeypatch.setattr("urllib.request.urlopen", mock_corrupt)
    with pytest.raises(ValueError, match="SHA256"):
        download_and_verify_update(base + "bad.dmg", "bad.dmg", sha256_url=base + "bad.dmg.sha256.txt", dest_dir=tmp_path)
    assert not (tmp_path / "bad.dmg").exists()


def test_update_api_endpoints(monkeypatch):
    client = TestClient(app)
    h = client.get("/api/health")
    assert h.status_code == 200
    assert h.json()["version"] == APP_VERSION

    monkeypatch.setattr(
        "backend.main.check_for_updates",
        lambda: {"status": "up_to_date", "current_version": APP_VERSION, "update_available": False, "message": "Güncel"},
    )
    chk = client.get("/api/updates/check")
    assert chk.status_code == 200
    assert chk.json()["current_version"] == APP_VERSION
