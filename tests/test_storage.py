from __future__ import annotations

from pathlib import Path

import pytest

from section_engine.domain import ElevationPoint, PipelineProfile, SectioningPolicy, optimize_sections
from section_engine.storage import ProjectStore


def _sample_payload(name: str = "Test Hattı", wt_mm: float = 10.0) -> dict:
    profile = PipelineProfile(
        project_name=name,
        od_mm=406.4,
        default_wall_thickness_mm=wt_mm,
        smys_mpa=415.0,
        design_pressure_bar=75.0,
        points=[
            ElevationPoint(kp_m=0.0, ground_elev_m=100.0),
            ElevationPoint(kp_m=2500.0, ground_elev_m=140.0),
            ElevationPoint(kp_m=5000.0, ground_elev_m=110.0),
        ],
    )
    policy = SectioningPolicy()
    plan = optimize_sections(profile, policy)
    return {
        "projectName": name,
        "profile": profile.model_dump(),
        "policy": policy.model_dump(),
        "plan": plan.model_dump(),
        "sheets": [],
        "lockedSplits": [],
    }


def test_project_store_crud_revisions_and_persistence(tmp_path: Path):
    db_file = tmp_path / "projects.db"
    store = ProjectStore(db_file)

    # Save rev 1
    rev1 = store.save_project("Hizan Hattı", _sample_payload("Hizan Hattı", wt_mm=10.0), note="İlk kayıt")
    pid = rev1["id"]
    assert rev1["revision_no"] == 1
    assert rev1["current_revision_no"] == 1
    assert rev1["point_count"] == 3
    assert rev1["section_count"] == 1
    assert rev1["feasible_all"] is True

    # Save rev 2 on same project
    rev2 = store.save_project("Hizan Hattı v2", _sample_payload("Hizan Hattı v2", wt_mm=12.7), project_id=pid, note="WT arttı")
    assert rev2["id"] == pid
    assert rev2["revision_no"] == 2
    assert rev2["current_revision_no"] == 2
    assert len(rev2["revisions"]) == 2

    # Re-open a fresh ProjectStore instance to verify disk persistence
    reopened = ProjectStore(db_file)
    listed = reopened.list_projects()
    assert len(listed) == 1
    assert listed[0]["id"] == pid
    assert listed[0]["current_revision_no"] == 2

    loaded_rev1 = reopened.get_project(pid, revision_no=1)
    assert loaded_rev1["revision_no"] == 1
    assert loaded_rev1["payload"]["profile"]["default_wall_thickness_mm"] == 10.0

    # Export and import bundle
    bundle = reopened.export_bundle(pid, revision_no=1)
    assert bundle["schema"] == "hydrosection_project_v1"
    imported = reopened.import_bundle(bundle)
    assert imported["id"] != pid
    assert imported["revision_no"] == 1
    assert imported["payload"]["profile"]["default_wall_thickness_mm"] == 10.0

    # Delete original
    assert reopened.delete_project(pid) is True
    assert reopened.delete_project(pid) is False
    with pytest.raises(KeyError):
        reopened.get_project(pid)


def test_project_store_validation_and_autosave(tmp_path: Path):
    store = ProjectStore(tmp_path / "projects.db")

    with pytest.raises(ValueError, match="profile"):
        store.save_project("Eksik", {"profile": None})

    with pytest.raises(ValueError, match="şeması"):
        store.import_bundle({"schema": "wrong_v0", "payload": {}})

    assert store.get_autosave() is None
    saved_auto = store.save_autosave("Taslak 1", _sample_payload("Taslak 1"))
    assert saved_auto["project_name"] == "Taslak 1"

    fetched = store.get_autosave()
    assert fetched is not None
    assert fetched["payload"]["profile"]["project_name"] == "Taslak 1"

    store.clear_autosave()
    assert store.get_autosave() is None


def test_project_store_concurrent_saves_and_audit_none_kp(tmp_path: Path):
    from concurrent.futures import ThreadPoolExecutor

    store = ProjectStore(tmp_path / "concurrent.db")
    created = store.save_project("Concurrent", _sample_payload("Concurrent"), note="v1")
    pid = created["id"]

    def _save_rev(i: int) -> int:
        rec = store.save_project("Concurrent", _sample_payload("Concurrent"), project_id=pid, note=f"rev-{i}")
        return rec["revision_no"]

    with ThreadPoolExecutor(max_workers=6) as pool:
        revs = sorted(pool.map(_save_rev, range(10)))
    assert revs == list(range(2, 12))

    # Audit autosave with None/empty KP must not raise TypeError
    audit_payload = {
        "workspaceMode": "audit",
        "auditSections": [{"start_kp_m": None, "end_kp_m": 1000.0}, {"start_kp_m": "", "end_kp_m": None}],
    }
    saved = store.save_autosave("Audit Draft", audit_payload)
    assert saved["project_name"] == "Audit Draft"
