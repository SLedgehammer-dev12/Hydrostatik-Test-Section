from __future__ import annotations

import json

from fastapi.testclient import TestClient

from backend.main import MAX_UPLOAD_FILES, app
from section_engine.version import APP_VERSION

client = TestClient(app)


def test_health_and_demo_optimize_evaluate_and_exports():
    h = client.get("/api/health")
    assert h.status_code == 200
    assert h.json()["status"] == "ok"
    assert h.json()["offline"] is True
    assert h.json()["version"] == APP_VERSION

    demo = client.post("/api/demo-profile")
    assert demo.status_code == 200
    data = demo.json()
    assert data["has_multiple_wall_thicknesses"] is True
    profile = data["profile"]

    opt = client.post("/api/optimize", json={"profile": profile, "policy": {"smys_limit_pct": 98.0}})
    assert opt.status_code == 200
    plan = opt.json()
    assert plan["section_count"] >= 2
    assert plan["feasible_all"] is True

    ev = client.post(
        "/api/evaluate",
        json={"profile": profile, "split_kps": [12000.0], "policy": {"smys_limit_pct": 98.0}},
    )
    assert ev.status_code == 200
    assert ev.json()["section_count"] == 2

    for endpoint, needle in [
        ("/api/export/excel", b"PK"),
        ("/api/export/pdf", b"%PDF"),
        ("/api/export/detailed-report", b"%PDF"),
        ("/api/export/dxf", b"SECTION"),
    ]:
        resp = client.post(endpoint, json={"profile": profile, "plan": plan})
        assert resp.status_code == 200
        assert needle in resp.content[:64]

    jresp = client.post("/api/export/hydro-json", json={"profile": profile, "plan": plan})
    assert jresp.status_code == 200
    jdata = json.loads(jresp.content.decode("utf-8"))
    assert jdata["schema"] == "hydro_test_sessions_v1"
    assert len(jdata["sessions"]) == plan["section_count"]


def test_parse_csv_upload():
    csv_bytes = b"KP;Kot;WT\n0+000;100.0;14.3\n2+500;120.0;14.3\n5+000;95.0;17.5\n"
    resp = client.post(
        "/api/parse",
        files=[("files", ("test_profil.csv", csv_bytes, "text/csv"))],
        data={"project_name": "Upload Test"},
    )
    assert resp.status_code == 200
    payload = resp.json()
    assert payload["profile"]["project_name"] == "Upload Test"
    assert payload["has_multiple_wall_thicknesses"] is True
    assert len(payload["profile"]["points"]) == 3


def test_api_error_paths_and_policy_variants(monkeypatch):
    # Unsupported extension -> 400
    resp_bad = client.post(
        "/api/parse",
        files=[("files", ("not_supported.bin", b"hello", "application/octet-stream"))],
        data={"project_name": "Bad"},
    )
    assert resp_bad.status_code == 400

    # RuntimeError (e.g. missing dwg2dxf) -> 422
    monkeypatch.setattr("section_engine.parsers.dwg_dxf_parser.find_dwg2dxf_binary", lambda: None)
    resp_dwg = client.post(
        "/api/parse",
        files=[("files", ("sheet.dwg", b"AC1018", "application/octet-stream"))],
        data={"project_name": "DWG Err"},
    )
    assert resp_dwg.status_code == 422

    # Demo profile + split_on_wt_change + isolate_crossings_as_pretest
    demo = client.post("/api/demo-profile").json()
    opt = client.post(
        "/api/optimize",
        json={
            "profile": demo["profile"],
            "policy": {
                "split_on_wt_change": True,
                "isolate_crossings_as_pretest": True,
                "smys_limit_pct": 95.0,
            },
        },
    )
    assert opt.status_code == 200
    assert opt.json()["section_count"] >= 4

    # Root SPA serving when frontend/dist exists
    spa = client.get("/")
    assert spa.status_code == 200
    assert "HydroSection" in spa.text


def test_turkey_crs_and_kmz_routes():
    loc_resp = client.get("/api/crs/turkey-locations")
    assert loc_resp.status_code == 200
    loc_data = loc_resp.json()
    assert len(loc_data["provinces"]) == 81

    demo = client.post("/api/demo-profile").json()
    profile = demo["profile"]
    plan = client.post("/api/optimize", json={"profile": profile}).json()

    prev = client.post(
        "/api/export/kmz-preview",
        json={
            "profile": profile,
            "crs_config": {"crs_type": "ITRF96_TM3", "central_meridian": 33, "utm_zone": 36},
        },
    )
    assert prev.status_code == 200
    prev_json = prev.json()
    assert prev_json["has_utm_coords"] is True
    assert prev_json["start_lat"] is not None

    kmz_resp = client.post(
        "/api/export/kmz",
        json={
            "profile": profile,
            "plan": plan,
            "crs_config": {"crs_type": "ITRF96_TM3", "central_meridian": 33, "utm_zone": 36},
        },
    )
    assert kmz_resp.status_code == 200
    assert kmz_resp.content.startswith(b"PK")

    gj_resp = client.post(
        "/api/export/geojson",
        json={
            "profile": profile,
            "plan": plan,
            "crs_config": {"crs_type": "ITRF96_TM3", "central_meridian": 33, "utm_zone": 36},
        },
    )
    assert gj_resp.status_code == 200
    assert gj_resp.json()["type"] == "FeatureCollection"


def test_phase1_security_and_error_guards():
    # SPA path traversal must never leak workspace files
    for trav_path in ("/%2e%2e/pyproject.toml", "/..%2F..%2Fpyproject.toml", "/%2e%2e/README.md"):
        resp = client.get(trav_path)
        assert resp.status_code in (200, 404)
        assert "hydrostatik-test-section" not in resp.text
        assert "[project]" not in resp.text

    # Upload file count cap -> 400
    too_many = [("files", (f"f{i}.csv", b"KP;Kot\n0;10\n", "text/csv")) for i in range(MAX_UPLOAD_FILES + 1)]
    resp_cap = client.post("/api/parse", files=too_many, data={"project_name": "Cap"})
    assert resp_cap.status_code == 400

    # Exporting KMZ without UTM coordinates returns structured 400, not 500
    demo = client.post("/api/demo-profile").json()
    no_utm_profile = dict(demo["profile"])
    no_utm_profile["horizontal_curves"] = []
    no_utm_profile["points"] = [
        {"kp_m": p["kp_m"], "ground_elev_m": p["ground_elev_m"]} for p in demo["profile"]["points"]
    ]
    plan = client.post("/api/optimize", json={"profile": no_utm_profile}).json()
    kmz_err = client.post(
        "/api/export/kmz",
        json={"profile": no_utm_profile, "plan": plan, "crs_config": {"crs_type": "ITRF96_TM3"}},
    )
    assert kmz_err.status_code == 400


def test_project_crud_revisions_bundle_and_autosave_api(monkeypatch, tmp_path):
    from section_engine.storage import ProjectStore

    isolated_store = ProjectStore(tmp_path / "api_projects.db")
    monkeypatch.setattr("backend.main.get_project_store", lambda: isolated_store)

    demo = client.post("/api/demo-profile").json()
    profile = demo["profile"]
    plan = client.post("/api/optimize", json={"profile": profile}).json()
    payload = {
        "projectName": "API Kayıt Projesi",
        "profile": profile,
        "sheets": demo["sheets"],
        "policy": plan["policy"],
        "plan": plan,
        "lockedSplits": [],
    }

    # Autosave PUT -> GET -> DELETE
    put_auto = client.put(
        "/api/autosave",
        json={"project_name": "API Taslak", "payload": payload},
    )
    assert put_auto.status_code == 200
    get_auto = client.get("/api/autosave")
    assert get_auto.status_code == 200
    assert get_auto.json()["autosave"]["project_name"] == "API Taslak"
    assert client.delete("/api/autosave").status_code == 200
    assert client.get("/api/autosave").json()["autosave"] is None

    # Save Rev 1 & Rev 2
    r1 = client.post("/api/projects", json={"name": "API Projesi", "note": "Rev 1", "payload": payload})
    assert r1.status_code == 200
    pid = r1.json()["id"]
    assert r1.json()["revision_no"] == 1

    r2 = client.post(
        "/api/projects",
        json={"project_id": pid, "name": "API Projesi", "note": "Rev 2", "payload": payload},
    )
    assert r2.status_code == 200
    assert r2.json()["revision_no"] == 2

    listed = client.get("/api/projects")
    assert listed.status_code == 200
    assert len(listed.json()["projects"]) == 1

    rev1_get = client.get(f"/api/projects/{pid}/revisions/1")
    assert rev1_get.status_code == 200
    assert rev1_get.json()["revision_no"] == 1

    # Export & import .hydroproj.json
    exp = client.get(f"/api/projects/{pid}/export")
    assert exp.status_code == 200
    assert ".hydroproj.json" in exp.headers["content-disposition"]
    bundle = json.loads(exp.content.decode("utf-8"))

    imp = client.post("/api/projects/import", json={"bundle": bundle})
    assert imp.status_code == 200
    assert imp.json()["id"] != pid

    # Delete & 404 check
    assert client.delete(f"/api/projects/{pid}").status_code == 200
    assert client.get(f"/api/projects/{pid}").status_code == 404




