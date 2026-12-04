from fastapi.testclient import TestClient

from backend.main import app
from section_engine import progress


def test_progress_is_noop_without_job_and_tracks_scoped_job():
    progress.report_pages(3, 10)  # etkisiz: aktif iş yok
    progress.begin_job("job_unit_01", ["a.pdf", "b.pdf"])
    with progress.job_scope("job_unit_01"):
        progress.report_file(1, "b.pdf")
        progress.report_pages(4, 12)
        progress.report_engine("macos_vision")
        progress.report_orientation(450)
    snap = progress.snapshot("job_unit_01")
    assert snap["file_index"] == 1 and snap["file_name"] == "b.pdf" and snap["file_total"] == 2
    assert (snap["pages_done"], snap["pages_total"]) == (4, 12)
    assert snap["engine"] == "macos_vision" and snap["orientation_deg"] == 90
    assert snap["done"] is False
    progress.finish_job("job_unit_01")
    done = progress.snapshot("job_unit_01")
    assert done["done"] is True and done["pages_done"] == 12


def test_progress_endpoint_rejects_unknown_and_invalid_ids():
    client = TestClient(app)
    assert client.get("/api/progress/does_not_exist_123").status_code == 404
    assert client.get("/api/progress/bad!id").status_code == 404
    progress.begin_job("job_api_0001", ["x.dxf"])
    r = client.get("/api/progress/job_api_0001")
    assert r.status_code == 200 and r.json()["file_name"] == "x.dxf"


def test_parse_with_job_id_completes_and_marks_done(tmp_path):
    import ezdxf

    doc = ezdxf.new()
    msp = doc.modelspace()
    for i in range(6):
        x = 200.0 + i * 100.0
        msp.add_text(f"0+{i * 100:03d}.00", dxfattribs={"layer": "PR_ENK_KM", "insert": (x, -300.0)})
        msp.add_text(f"{800.0 + i * 5:.2f}", dxfattribs={"layer": "PR_ENK_Z", "insert": (x, -220.0)})
    path = tmp_path / "p.dxf"
    doc.saveas(str(path))
    client = TestClient(app)
    r = client.post(
        "/api/parse",
        files=[("files", ("p.dxf", path.read_bytes(), "application/octet-stream"))],
        data={"job_id": "job_parse_0001"},
    )
    assert r.status_code == 200
    snap = client.get("/api/progress/job_parse_0001").json()
    assert snap["done"] is True and snap["file_name"] == "p.dxf"


def test_update_offline_message_mentions_proxy_env(monkeypatch):
    from section_engine import updater

    monkeypatch.setenv("HTTPS_PROXY", "http://127.0.0.1:9")
    assert "HTTPS_PROXY=http://127.0.0.1:9" in updater._proxy_hint()
    for key in ("HTTPS_PROXY", "https_proxy", "HTTP_PROXY", "http_proxy"):
        monkeypatch.delenv(key, raising=False)
    assert updater._proxy_hint() == ""
