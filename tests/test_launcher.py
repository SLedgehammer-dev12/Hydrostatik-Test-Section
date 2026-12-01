from __future__ import annotations

import io
import json
import re
import socket
import urllib.error
from pathlib import Path

import run_app
from section_engine.version import APP_VERSION


class _HealthResp(io.BytesIO):
    def __init__(self, payload: bytes, status: int = 200):
        super().__init__(payload)
        self.status = status

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


def test_version_parity_across_manifests():
    root = Path(__file__).resolve().parents[1]
    pyproj = (root / "pyproject.toml").read_text(encoding="utf-8")
    m = re.search(r'^version\s*=\s*"([^"]+)"', pyproj, re.M)
    assert m is not None
    pkg = json.loads((root / "frontend" / "package.json").read_text(encoding="utf-8"))
    assert APP_VERSION == m.group(1) == pkg["version"]


def test_pick_free_port_skips_bound_port():
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        busy_port = sock.getsockname()[1]
        chosen = run_app._pick_free_port("127.0.0.1", busy_port)
        assert chosen != busy_port
        assert chosen >= busy_port + 1


def test_is_hydrosection_running_and_wait_for_health(monkeypatch):
    def mock_ok(url, timeout=0.5):
        assert url == "http://127.0.0.1:8090/api/health"
        return _HealthResp(json.dumps({"status": "ok"}).encode("utf-8"), status=200)

    monkeypatch.setattr("urllib.request.urlopen", mock_ok)
    assert run_app._is_hydrosection_running("127.0.0.1", 8090) is True
    assert run_app._wait_for_health("127.0.0.1", 8090, timeout_s=0.3, interval_s=0.05) is True

    calls = {"n": 0}

    def mock_flaky(url, timeout=0.5):
        calls["n"] += 1
        if calls["n"] < 2:
            raise urllib.error.URLError("starting")
        return _HealthResp(json.dumps({"status": "ok"}).encode("utf-8"), status=200)

    monkeypatch.setattr("urllib.request.urlopen", mock_flaky)
    assert run_app._wait_for_health("127.0.0.1", 8090, timeout_s=1.0, interval_s=0.02) is True
    assert calls["n"] >= 2

    def mock_fail(url, timeout=0.5):
        raise urllib.error.URLError("down")

    monkeypatch.setattr("urllib.request.urlopen", mock_fail)
    assert run_app._is_hydrosection_running("127.0.0.1", 8090) is False


def test_can_reuse_running_instance_checks_version_and_dwg(monkeypatch):
    def mock_old_version(url, timeout=0.5):
        return _HealthResp(
            json.dumps({"status": "ok", "version": "1.0.0", "dwg2dxf": False}).encode("utf-8"),
            status=200,
        )

    monkeypatch.setattr("urllib.request.urlopen", mock_old_version)
    assert run_app._can_reuse_running_instance("127.0.0.1", 8090) is False

    def mock_same_ver_no_dwg(url, timeout=0.5):
        return _HealthResp(
            json.dumps({"status": "ok", "version": APP_VERSION, "dwg2dxf": False}).encode("utf-8"),
            status=200,
        )

    monkeypatch.setattr("urllib.request.urlopen", mock_same_ver_no_dwg)
    monkeypatch.setattr("run_app.find_dwg2dxf_binary", lambda: "/tmp/dwg2dxf")
    assert run_app._can_reuse_running_instance("127.0.0.1", 8090) is False

    def mock_same_ver_with_dwg(url, timeout=0.5):
        return _HealthResp(
            json.dumps({"status": "ok", "version": APP_VERSION, "dwg2dxf": True}).encode("utf-8"),
            status=200,
        )

    monkeypatch.setattr("urllib.request.urlopen", mock_same_ver_with_dwg)
    assert run_app._can_reuse_running_instance("127.0.0.1", 8090) is True
