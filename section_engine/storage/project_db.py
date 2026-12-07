from __future__ import annotations

import json
import os
import platform
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator
from uuid import uuid4

from pydantic import ValidationError

from section_engine.domain.models import PipelineProfile, SectioningPlanResult
from section_engine.version import APP_VERSION

PROJECT_BUNDLE_SCHEMA = "hydrosection_project_v1"


def default_db_path() -> Path:
    """Return the persistent per-user SQLite database path for HydroSection projects."""
    override = os.environ.get("HYDROSECTION_DB_PATH")
    if override:
        return Path(override).expanduser()

    sys_name = platform.system().lower()
    if sys_name == "darwin":
        base = Path.home() / "Library" / "Application Support" / "HydroSection"
    elif sys_name == "windows":
        appdata = os.environ.get("APPDATA")
        base = (Path(appdata) if appdata else Path.home() / "AppData" / "Roaming") / "HydroSection"
    else:
        base = Path.home() / ".local" / "share" / "HydroSection"
    return base / "projects.db"


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _validate_and_summarize(payload: dict[str, Any]) -> tuple[int, int, float, int]:
    if not isinstance(payload, dict):
        raise ValueError("Proje verisi geçerli bir JSON nesnesi içermelidir.")

    is_audit = payload.get("workspaceMode") == "audit" and isinstance(payload.get("auditSections"), list)
    if not payload.get("profile") and not is_audit:
        raise ValueError("Proje verisi geçerli bir 'profile' nesnesi içermelidir.")

    point_count = 0
    total_length_m = 0.0
    section_count = 0
    feasible_all = 0

    if payload.get("profile"):
        try:
            prof = PipelineProfile.model_validate(payload["profile"])
        except ValidationError as exc:
            raise ValueError(f"Profil verisi doğrulanamadı: {exc}") from exc
        point_count = len(prof.points)
        total_length_m = round(max(prof.max_kp_m - prof.min_kp_m, 0.0), 2) if prof.points else 0.0
    elif is_audit:
        secs = payload.get("auditSections") or []
        section_count = len(secs)

        def _safe_float(val: Any) -> float:
            if val is None or val == "":
                return 0.0
            try:
                return float(val)
            except (TypeError, ValueError):
                return 0.0

        total_length_m = round(
            sum(
                max(_safe_float(s.get("end_kp_m")) - _safe_float(s.get("start_kp_m")), 0.0)
                for s in secs
                if isinstance(s, dict)
            ),
            2,
        )

    if payload.get("plan") is not None:
        try:
            plan = SectioningPlanResult.model_validate(payload["plan"])
        except ValidationError as exc:
            raise ValueError(f"Bölüm planı doğrulanamadı: {exc}") from exc
        section_count = plan.section_count
        total_length_m = round(plan.total_length_m, 2)
        feasible_all = 1 if plan.feasible_all else 0

    return point_count, section_count, total_length_m, feasible_all


class ProjectStore:
    """Local SQLite-backed store for HydroSection projects, revisions, and autosaves."""

    def __init__(self, db_path: Path | None = None) -> None:
        self.db_path = Path(db_path) if db_path is not None else default_db_path()
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    @contextmanager
    def _connect(self, *, write: bool = False) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(
            str(self.db_path),
            timeout=15.0,
            isolation_level=None if write else "",
        )
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("PRAGMA foreign_keys=ON;")
            if write:
                conn.execute("BEGIN IMMEDIATE;")
            yield conn
            if write:
                conn.execute("COMMIT;")
            else:
                conn.commit()
        except Exception:
            if write:
                if conn.in_transaction:
                    conn.execute("ROLLBACK;")
            else:
                conn.rollback()
            raise
        finally:
            conn.close()

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.execute("PRAGMA journal_mode=WAL;")
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS projects (
                    id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    current_revision_no INTEGER NOT NULL DEFAULT 1,
                    point_count INTEGER NOT NULL DEFAULT 0,
                    section_count INTEGER NOT NULL DEFAULT 0,
                    total_length_m REAL NOT NULL DEFAULT 0.0,
                    feasible_all INTEGER NOT NULL DEFAULT 0
                );

                CREATE TABLE IF NOT EXISTS revisions (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
                    revision_no INTEGER NOT NULL,
                    note TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    UNIQUE(project_id, revision_no)
                );

                CREATE TABLE IF NOT EXISTS autosaves (
                    slot TEXT PRIMARY KEY,
                    project_id TEXT,
                    project_name TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    payload_json TEXT NOT NULL
                );
                """
            )

    def list_projects(self) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT id, name, created_at, updated_at, current_revision_no,
                       point_count, section_count, total_length_m, feasible_all
                FROM projects
                ORDER BY updated_at DESC
                """
            ).fetchall()
        return [
            {
                "id": r["id"],
                "name": r["name"],
                "created_at": r["created_at"],
                "updated_at": r["updated_at"],
                "current_revision_no": int(r["current_revision_no"]),
                "point_count": int(r["point_count"]),
                "section_count": int(r["section_count"]),
                "total_length_m": float(r["total_length_m"]),
                "feasible_all": bool(r["feasible_all"]),
            }
            for r in rows
        ]

    def save_project(
        self,
        name: str,
        payload: dict[str, Any],
        *,
        project_id: str | None = None,
        note: str = "",
    ) -> dict[str, Any]:
        clean_name = (name or "").strip() or "İsimsiz Proje"
        clean_note = (note or "").strip()
        point_count, section_count, total_length_m, feasible_all = _validate_and_summarize(payload)
        payload_json = json.dumps(payload, ensure_ascii=False)
        now = _utc_now_iso()

        with self._connect(write=True) as conn:
            if project_id:
                existing = conn.execute(
                    "SELECT current_revision_no FROM projects WHERE id = ?",
                    (project_id,),
                ).fetchone()
                if existing is None:
                    raise KeyError(f"Proje bulunamadı: {project_id}")
                rev_no = int(existing["current_revision_no"]) + 1
                conn.execute(
                    """
                    UPDATE projects
                    SET name = ?, updated_at = ?, current_revision_no = ?,
                        point_count = ?, section_count = ?, total_length_m = ?, feasible_all = ?
                    WHERE id = ?
                    """,
                    (
                        clean_name,
                        now,
                        rev_no,
                        point_count,
                        section_count,
                        total_length_m,
                        feasible_all,
                        project_id,
                    ),
                )
            else:
                project_id = uuid4().hex
                rev_no = 1
                conn.execute(
                    """
                    INSERT INTO projects (
                        id, name, created_at, updated_at, current_revision_no,
                        point_count, section_count, total_length_m, feasible_all
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        project_id,
                        clean_name,
                        now,
                        now,
                        rev_no,
                        point_count,
                        section_count,
                        total_length_m,
                        feasible_all,
                    ),
                )

            conn.execute(
                """
                INSERT INTO revisions (project_id, revision_no, note, created_at, payload_json)
                VALUES (?, ?, ?, ?, ?)
                """,
                (project_id, rev_no, clean_note, now, payload_json),
            )

        return self.get_project(project_id, revision_no=rev_no)

    def get_project(
        self, project_id: str, revision_no: int | None = None
    ) -> dict[str, Any]:
        with self._connect() as conn:
            proj = conn.execute(
                """
                SELECT id, name, created_at, updated_at, current_revision_no,
                       point_count, section_count, total_length_m, feasible_all
                FROM projects
                WHERE id = ?
                """,
                (project_id,),
            ).fetchone()
            if proj is None:
                raise KeyError(f"Proje bulunamadı: {project_id}")

            target_rev = int(revision_no) if revision_no is not None else int(proj["current_revision_no"])
            rev_row = conn.execute(
                """
                SELECT revision_no, note, created_at, payload_json
                FROM revisions
                WHERE project_id = ? AND revision_no = ?
                """,
                (project_id, target_rev),
            ).fetchone()
            if rev_row is None:
                raise KeyError(f"Revizyon bulunamadı: {project_id} rev {target_rev}")

            rev_rows = conn.execute(
                """
                SELECT revision_no, note, created_at
                FROM revisions
                WHERE project_id = ?
                ORDER BY revision_no DESC
                """,
                (project_id,),
            ).fetchall()

        return {
            "id": proj["id"],
            "name": proj["name"],
            "created_at": proj["created_at"],
            "updated_at": proj["updated_at"],
            "current_revision_no": int(proj["current_revision_no"]),
            "revision_no": int(rev_row["revision_no"]),
            "note": rev_row["note"],
            "point_count": int(proj["point_count"]),
            "section_count": int(proj["section_count"]),
            "total_length_m": float(proj["total_length_m"]),
            "feasible_all": bool(proj["feasible_all"]),
            "revisions": [
                {
                    "revision_no": int(r["revision_no"]),
                    "note": r["note"],
                    "created_at": r["created_at"],
                }
                for r in rev_rows
            ],
            "payload": json.loads(rev_row["payload_json"]),
        }

    def delete_project(self, project_id: str) -> bool:
        with self._connect(write=True) as conn:
            cur = conn.execute("DELETE FROM projects WHERE id = ?", (project_id,))
            return cur.rowcount > 0

    def export_bundle(
        self, project_id: str, revision_no: int | None = None
    ) -> dict[str, Any]:
        record = self.get_project(project_id, revision_no=revision_no)
        return {
            "schema": PROJECT_BUNDLE_SCHEMA,
            "app_version": APP_VERSION,
            "exported_at": _utc_now_iso(),
            "project_name": record["name"],
            "revision_no": record["revision_no"],
            "note": record["note"],
            "payload": record["payload"],
        }

    def import_bundle(self, bundle: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(bundle, dict) or bundle.get("schema") != PROJECT_BUNDLE_SCHEMA:
            raise ValueError(
                f"Geçersiz proje paketi şeması; '{PROJECT_BUNDLE_SCHEMA}' bekleniyor."
            )
        payload = bundle.get("payload")
        if not isinstance(payload, dict):
            raise ValueError("Proje paketinde geçerli 'payload' alanı yok.")
        proj_name = str(bundle.get("project_name") or "").strip() or "İçe Aktarılan Proje"
        orig_rev = bundle.get("revision_no")
        orig_note = str(bundle.get("note") or "").strip()
        import_note = f"İçe aktarıldı (Rev {orig_rev})" if orig_rev else "İçe aktarıldı"
        if orig_note:
            import_note = f"{import_note} — {orig_note}"
        return self.save_project(proj_name, payload, note=import_note)

    def save_autosave(
        self,
        project_name: str,
        payload: dict[str, Any],
        *,
        project_id: str | None = None,
        slot: str = "default",
    ) -> dict[str, Any]:
        _validate_and_summarize(payload)
        clean_name = (project_name or "").strip() or "İsimsiz Taslak"
        now = _utc_now_iso()
        payload_json = json.dumps(payload, ensure_ascii=False)
        with self._connect(write=True) as conn:
            conn.execute(
                """
                INSERT INTO autosaves (slot, project_id, project_name, updated_at, payload_json)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(slot) DO UPDATE SET
                    project_id = excluded.project_id,
                    project_name = excluded.project_name,
                    updated_at = excluded.updated_at,
                    payload_json = excluded.payload_json
                """,
                (slot, project_id, clean_name, now, payload_json),
            )
        return {
            "slot": slot,
            "project_id": project_id,
            "project_name": clean_name,
            "updated_at": now,
            "payload": payload,
        }

    def get_autosave(self, slot: str = "default") -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute(
                """
                SELECT slot, project_id, project_name, updated_at, payload_json
                FROM autosaves
                WHERE slot = ?
                """,
                (slot,),
            ).fetchone()
        if row is None:
            return None
        return {
            "slot": row["slot"],
            "project_id": row["project_id"],
            "project_name": row["project_name"],
            "updated_at": row["updated_at"],
            "payload": json.loads(row["payload_json"]),
        }

    def clear_autosave(self, slot: str = "default") -> None:
        with self._connect(write=True) as conn:
            conn.execute("DELETE FROM autosaves WHERE slot = ?", (slot,))
