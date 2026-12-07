from __future__ import annotations

import json
import re
import shutil
import sys
import tempfile
import threading
from pathlib import Path
from typing import Any

from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from section_engine import progress
from section_engine.domain import (
    ElevationPoint,
    ExistingSectionInput,
    HorizontalCurve,
    KmzCrsConfig,
    LocationClassZone,
    PipelineProfile,
    SectioningPlanResult,
    SectioningPolicy,
    SpecialFeature,
    WallThicknessSegment,
    WaterSourcePoint,
    evaluate_custom_splits,
    evaluate_existing_sections,
    load_turkey_locations,
    optimize_sections,
    populate_3d_alignment,
)
from section_engine.exporters import (
    ReportMetadata,
    export_detailed_report_pdf_bytes,
    export_dxf_bytes,
    export_excel_bytes,
    export_geojson_bytes,
    export_hydro_sessions_json_bytes,
    export_kmz_bytes,
    export_pdf_bytes,
    preview_kmz_coordinates,
)
from section_engine.parsers import SheetSummary, parse_and_merge_files, parse_existing_section_files
from section_engine.parsers.dwg_dxf_parser import find_dwg2dxf_binary
from section_engine.storage import ProjectStore
from section_engine.updater import (
    check_for_updates,
    download_and_verify_update,
    open_downloaded_update,
)
from section_engine.version import APP_NAME, APP_VERSION

ROOT_DIR = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent))
FRONTEND_DIST = ROOT_DIR / "frontend" / "dist"

MAX_UPLOAD_FILES = 500
MAX_SINGLE_FILE_BYTES = 512 * 1024 * 1024
MAX_TOTAL_UPLOAD_BYTES = 2048 * 1024 * 1024
_UPLOAD_CHUNK_BYTES = 1024 * 1024

app = FastAPI(
    title="Hydrostatik Test Section API",
    version=APP_VERSION,
    description="Offline plan-profile reader and NGTL 5007 hydrostatic test sectioning engine",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://127.0.0.1:5173", "http://localhost:5173", "http://127.0.0.1:8090", "http://localhost:8090"],
    allow_origin_regex=r"^https?://(127\.0\.0\.1|localhost)(:\d+)?$",
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


class ParseResponse(BaseModel):
    profile: PipelineProfile
    sheets: list[SheetSummary]
    has_multiple_wall_thicknesses: bool
    distinct_wall_thicknesses: list[float]


class OptimizeRequest(BaseModel):
    profile: PipelineProfile
    policy: SectioningPolicy = Field(default_factory=SectioningPolicy)


class EvaluateRequest(BaseModel):
    profile: PipelineProfile
    split_kps: list[float]
    policy: SectioningPolicy = Field(default_factory=SectioningPolicy)


class ExportRequest(BaseModel):
    profile: PipelineProfile
    plan: SectioningPlanResult
    report_meta: ReportMetadata | None = None
    crs_config: KmzCrsConfig | None = None


class KmzPreviewRequest(BaseModel):
    profile: PipelineProfile
    crs_config: KmzCrsConfig | None = None


class AuditParseResponse(BaseModel):
    sections: list[ExistingSectionInput]
    detected_metadata: dict[str, Any] = Field(default_factory=dict)
    warnings: list[str] = Field(default_factory=list)


class AuditEvaluateRequest(BaseModel):
    project_name: str = "Mevcut Bölüm Kontrolü"
    od_mm: float = Field(406.4, gt=0)
    default_wall_thickness_mm: float = Field(6.4, gt=0)
    smys_mpa: float = Field(415.0, gt=0)
    material_grade: str = "API 5L X60"
    design_pressure_bar: float = Field(75.0, gt=0)
    default_location_class: int = Field(1, ge=1, le=4)
    sections: list[ExistingSectionInput]
    policy: SectioningPolicy = Field(default_factory=SectioningPolicy)


class AuditEvaluateResponse(BaseModel):
    profile: PipelineProfile
    plan: SectioningPlanResult


def _build_demo_profile() -> PipelineProfile:
    """Create a realistic multi-WT pipeline profile with crossings, stations, and water sources."""
    pts: list[ElevationPoint] = []
    # 0 to 26 km realistic undulating terrain
    elev_nodes = [
        (0.0, 628.0),
        (2000.0, 513.0),
        (4500.0, 445.0),
        (7000.0, 495.0),
        (9500.0, 585.0),
        (12000.0, 520.0),
        (14500.0, 460.0),
        (17000.0, 410.0),
        (19500.0, 470.0),
        (22000.0, 535.0),
        (24500.0, 490.0),
        (26000.0, 515.0),
    ]
    for idx in range(len(elev_nodes) - 1):
        k0, e0 = elev_nodes[idx]
        k1, e1 = elev_nodes[idx + 1]
        steps = int((k1 - k0) // 250)
        for s in range(steps):
            frac = s / steps
            kp = k0 + frac * (k1 - k0)
            g_el = e0 + frac * (e1 - e0)
            pts.append(
                ElevationPoint(
                    kp_m=round(kp, 2),
                    ground_elev_m=round(g_el, 2),
                    pipe_elev_m=round(g_el - 1.5, 2),
                    source_file="ornek_hat_profili.dwg",
                )
            )
    pts.append(
        ElevationPoint(
            kp_m=26000.0,
            ground_elev_m=515.0,
            pipe_elev_m=513.5,
            source_file="ornek_hat_profili.dwg",
        )
    )

    demo_curves = [
        HorizontalCurve(
            some_no="S.1",
            kp_m=0.0,
            easting_m=650000.0,
            northing_m=4580000.0,
            source_file="ornek_hat_profili.dwg",
        ),
        HorizontalCurve(
            some_no="S.2",
            kp_m=5382.0,
            to_kp_m=5300.0,
            tf_kp_m=5464.0,
            radius_m=250.0,
            tangent_m=85.1,
            arc_length_m=164.0,
            angle_grad=41.8,
            easting_m=655200.0,
            northing_m=4581400.0,
            source_file="ornek_hat_profili.dwg",
        ),
        HorizontalCurve(
            some_no="S.3",
            kp_m=11090.0,
            to_kp_m=11000.0,
            tf_kp_m=11180.0,
            radius_m=250.0,
            tangent_m=94.0,
            arc_length_m=180.0,
            angle_grad=45.8,
            easting_m=660500.0,
            northing_m=4579200.0,
            source_file="ornek_hat_profili.dwg",
        ),
        HorizontalCurve(
            some_no="S.4",
            kp_m=18495.0,
            to_kp_m=18400.0,
            tf_kp_m=18590.0,
            radius_m=250.0,
            tangent_m=99.0,
            arc_length_m=190.0,
            angle_grad=48.4,
            easting_m=667200.0,
            northing_m=4582600.0,
            source_file="ornek_hat_profili.dwg",
        ),
        HorizontalCurve(
            some_no="S.5",
            kp_m=26000.0,
            easting_m=674500.0,
            northing_m=4580400.0,
            source_file="ornek_hat_profili.dwg",
        ),
    ]
    pts = populate_3d_alignment(pts, demo_curves)

    return PipelineProfile(
        project_name="Örnek 16\" DGBH Test Planlaması",
        od_mm=406.4,
        default_wall_thickness_mm=6.4,
        smys_mpa=415.0,
        material_grade="API 5L PSL2 X60",
        design_pressure_bar=75.0,
        default_location_class=1,
        points=pts,
        horizontal_curves=demo_curves,
        wt_segments=[
            WallThicknessSegment(start_kp_m=0.0, end_kp_m=9000.0, wall_thickness_mm=6.4),
            WallThicknessSegment(start_kp_m=9000.0, end_kp_m=15000.0, wall_thickness_mm=8.0),
            WallThicknessSegment(start_kp_m=15000.0, end_kp_m=26000.0, wall_thickness_mm=6.4),
        ],
        class_zones=[
            LocationClassZone(start_kp_m=0.0, end_kp_m=11500.0, location_class=1),
            LocationClassZone(start_kp_m=11500.0, end_kp_m=13200.0, location_class=3),
            LocationClassZone(start_kp_m=13200.0, end_kp_m=26000.0, location_class=1),
        ],
        features=[
            SpecialFeature(
                kp_start_m=4450.0,
                kp_end_m=4550.0,
                feature_type="wet_stream",
                name="Sulu Dere Geçişi",
                forbid_header=True,
            ),
            SpecialFeature(
                kp_start_m=12000.0,
                kp_end_m=12000.0,
                feature_type="valve_station",
                name="MLV-01 Hat Vanası",
                force_split=True,
                forbid_header=False,
            ),
            SpecialFeature(
                kp_start_m=18950.0,
                kp_end_m=19100.0,
                feature_type="highway",
                name="Devlet Karayolu HDD Geçişi",
                forbid_header=True,
            ),
        ],
        water_sources=[
            WaterSourcePoint(kp_m=4300.0, name="Dere Su Alma Noktası (Yol Erişimli)", has_road_access=True),
            WaterSourcePoint(kp_m=16800.0, name="Vadi Gölet Su Kaynağı", has_road_access=True),
        ],
        source_files=["ornek_hat_profili.dwg"],
        confidence=0.96,
    )


@app.get("/api/health")
def health() -> dict[str, Any]:
    ocr_engine = "none"
    try:
        import ocrmac  # noqa: F401

        ocr_engine = "macos_vision"
    except Exception:
        try:
            import rapidocr_onnxruntime  # noqa: F401

            ocr_engine = "rapidocr"
        except Exception:
            if shutil.which("tesseract"):
                ocr_engine = "tesseract"

    coolprop_ok = False
    try:
        import CoolProp  # noqa: F401

        coolprop_ok = True
    except Exception:
        pass

    return {
        "status": "ok",
        "app_name": APP_NAME,
        "version": APP_VERSION,
        "offline": True,
        "dwg2dxf": find_dwg2dxf_binary() is not None,
        "ocr_engine": ocr_engine,
        "coolprop": coolprop_ok,
    }


def _sanitize_upload_filename(orig_name: str, idx: int) -> str:
    raw = Path(orig_name.replace("\\", "/")).name
    cleaned = re.sub(r"[\x00-\x1f\x7f]", "", raw).strip()
    if not cleaned or cleaned in (".", ".."):
        return f"dosya_{idx}"
    return cleaned


_JOB_ID_RE = re.compile(r"^[A-Za-z0-9_-]{6,64}$")


def _sanitize_job_id(job_id: str | None) -> str | None:
    return job_id if job_id and _JOB_ID_RE.match(job_id) else None


async def _run_on_uploaded_files(
    files: list[UploadFile], worker, *args, job_id: str | None = None, **kwargs
):
    """Stream uploaded files into an isolated temporary directory and invoke `worker` on them."""
    if not files:
        raise HTTPException(status_code=400, detail="En az bir pafta veya profil dosyası yükleyin.")
    if len(files) > MAX_UPLOAD_FILES:
        raise HTTPException(
            status_code=400,
            detail=f"Tek seferde en fazla {MAX_UPLOAD_FILES} dosya yüklenebilir.",
        )

    tmp_paths: list[tuple[Path, str]] = []
    total_bytes = 0
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmpdir:
        for idx, up in enumerate(files):
            orig_name = up.filename or f"dosya_{idx}"
            safe_name = _sanitize_upload_filename(orig_name, idx)
            dest = Path(tmpdir) / f"{idx:04d}_{safe_name}"
            file_bytes = 0
            try:
                with dest.open("wb") as out_f:
                    while True:
                        chunk = await up.read(_UPLOAD_CHUNK_BYTES)
                        if not chunk:
                            break
                        file_bytes += len(chunk)
                        total_bytes += len(chunk)
                        if file_bytes > MAX_SINGLE_FILE_BYTES:
                            single_mb = MAX_SINGLE_FILE_BYTES // (1024 * 1024)
                            raise HTTPException(
                                status_code=413,
                                detail=f"'{safe_name}' dosyası tekil {single_mb} MB sınırını aşıyor.",
                            )
                        if total_bytes > MAX_TOTAL_UPLOAD_BYTES:
                            total_mb = MAX_TOTAL_UPLOAD_BYTES // (1024 * 1024)
                            raise HTTPException(
                                status_code=413,
                                detail=f"Toplam yükleme boyutu {total_mb} MB sınırını aşıyor.",
                            )
                        out_f.write(chunk)
            finally:
                await up.close()
            tmp_paths.append((dest, orig_name))

        job_key = _sanitize_job_id(job_id)
        if job_key:
            progress.begin_job(job_key, [name for _, name in tmp_paths])
        try:
            with progress.job_scope(job_key):
                return await run_in_threadpool(worker, tmp_paths, *args, **kwargs)
        except HTTPException:
            raise
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except RuntimeError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        except Exception as exc:
            raise HTTPException(status_code=422, detail=f"Dosya okunamadı: {exc}") from exc
        finally:
            progress.finish_job(job_key)


@app.post("/api/parse", response_model=ParseResponse)
async def parse_uploaded_files(
    files: list[UploadFile] = File(...),
    project_name: str = Form("Boru Hattı Projesi"),
    job_id: str | None = Form(None),
) -> ParseResponse:
    profile, summaries = await _run_on_uploaded_files(
        files, parse_and_merge_files, project_name=project_name, job_id=job_id
    )
    return ParseResponse(
        profile=profile,
        sheets=summaries,
        has_multiple_wall_thicknesses=profile.has_multiple_wall_thicknesses,
        distinct_wall_thicknesses=profile.distinct_wall_thicknesses,
    )


@app.get("/api/progress/{job_id}")
def read_progress(job_id: str) -> dict:
    key = _sanitize_job_id(job_id)
    snap = progress.snapshot(key) if key else None
    if snap is None:
        raise HTTPException(status_code=404, detail="İlerleme kaydı bulunamadı.")
    return snap


@app.post("/api/audit/parse-sections", response_model=AuditParseResponse)
async def audit_parse_sections(
    files: list[UploadFile] = File(...),
    job_id: str | None = Form(None),
) -> AuditParseResponse:
    sections, detected_meta, warnings = await _run_on_uploaded_files(
        files, parse_existing_section_files, job_id=job_id
    )
    return AuditParseResponse(
        sections=sections,
        detected_metadata=detected_meta,
        warnings=warnings,
    )


@app.post("/api/demo-profile", response_model=ParseResponse)
def load_demo_profile() -> ParseResponse:
    profile = _build_demo_profile()
    summary = SheetSummary(
        filename="ornek_hat_profili.dwg",
        file_type="cad",
        min_kp_m=profile.min_kp_m,
        max_kp_m=profile.max_kp_m,
        point_count=len(profile.points),
        wt_segment_count=len(profile.wt_segments),
        feature_count=len(profile.features),
        confidence=profile.confidence,
        parser_mode="demo_profile",
    )
    return ParseResponse(
        profile=profile,
        sheets=[summary],
        has_multiple_wall_thicknesses=profile.has_multiple_wall_thicknesses,
        distinct_wall_thicknesses=profile.distinct_wall_thicknesses,
    )


def _run_or_http_error(fn, *args, **kwargs):
    try:
        return fn(*args, **kwargs)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@app.post("/api/optimize", response_model=SectioningPlanResult)
def optimize(req: OptimizeRequest) -> SectioningPlanResult:
    return _run_or_http_error(optimize_sections, req.profile, req.policy)


@app.post("/api/evaluate", response_model=SectioningPlanResult)
def evaluate(req: EvaluateRequest) -> SectioningPlanResult:
    return _run_or_http_error(evaluate_custom_splits, req.profile, req.split_kps, req.policy)


@app.post("/api/audit/evaluate", response_model=AuditEvaluateResponse)
def audit_evaluate(req: AuditEvaluateRequest) -> AuditEvaluateResponse:
    pipe_spec = {
        "project_name": req.project_name,
        "od_mm": req.od_mm,
        "default_wall_thickness_mm": req.default_wall_thickness_mm,
        "smys_mpa": req.smys_mpa,
        "material_grade": req.material_grade,
        "design_pressure_bar": req.design_pressure_bar,
        "default_location_class": req.default_location_class,
    }
    profile, plan = _run_or_http_error(evaluate_existing_sections, pipe_spec, req.sections, req.policy)
    return AuditEvaluateResponse(profile=profile, plan=plan)


@app.post("/api/export/excel")
def export_excel(req: ExportRequest) -> Response:
    content = _run_or_http_error(export_excel_bytes, req.profile, req.plan)
    slug = _safe_filename_slug(req.plan.project_name, "hidrostatik_test")
    return Response(
        content=content,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{slug}_bolumler.xlsx"'},
    )


@app.post("/api/export/pdf")
def export_pdf(req: ExportRequest) -> Response:
    content = _run_or_http_error(export_pdf_bytes, req.profile, req.plan)
    slug = _safe_filename_slug(req.plan.project_name, "hidrostatik_test")
    return Response(
        content=content,
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{slug}_profil_paftasi.pdf"'},
    )


@app.post("/api/export/detailed-report")
def export_detailed_report(req: ExportRequest) -> Response:
    content = _run_or_http_error(
        export_detailed_report_pdf_bytes, req.profile, req.plan, metadata=req.report_meta
    )
    slug = _safe_filename_slug(req.plan.project_name, "hidrostatik_test")
    return Response(
        content=content,
        media_type="application/pdf",
        headers={
            "Content-Disposition": f'attachment; filename="{slug}_detayli_hesap_raporu.pdf"'
        },
    )


@app.post("/api/export/dxf")
def export_dxf(req: ExportRequest) -> Response:
    content = _run_or_http_error(export_dxf_bytes, req.profile, req.plan)
    slug = _safe_filename_slug(req.plan.project_name, "hidrostatik_test")
    return Response(
        content=content,
        media_type="application/dxf",
        headers={"Content-Disposition": f'attachment; filename="{slug}_bolumler.dxf"'},
    )


@app.post("/api/export/hydro-json")
def export_hydro_json(req: ExportRequest) -> Response:
    content = _run_or_http_error(export_hydro_sessions_json_bytes, req.profile, req.plan)
    slug = _safe_filename_slug(req.plan.project_name, "hidrostatik_test")
    return Response(
        content=content,
        media_type="application/json",
        headers={"Content-Disposition": f'attachment; filename="{slug}_hydro_sessions.json"'},
    )


@app.get("/api/crs/turkey-locations")
def get_turkey_locations() -> dict[str, Any]:
    return load_turkey_locations()


@app.post("/api/export/kmz-preview")
def export_kmz_preview(req: KmzPreviewRequest) -> dict[str, Any]:
    return _run_or_http_error(preview_kmz_coordinates, req.profile, req.crs_config)


@app.post("/api/export/kmz")
def export_kmz(req: ExportRequest) -> Response:
    content = _run_or_http_error(export_kmz_bytes, req.profile, req.plan, req.crs_config)
    slug = _safe_filename_slug(req.plan.project_name, "hidrostatik_test")
    return Response(
        content=content,
        media_type="application/vnd.google-earth.kmz",
        headers={"Content-Disposition": f'attachment; filename="{slug}_guzergah.kmz"'},
    )


@app.post("/api/export/geojson")
def export_geojson(req: ExportRequest) -> Response:
    content = _run_or_http_error(export_geojson_bytes, req.profile, req.plan, req.crs_config)
    slug = _safe_filename_slug(req.plan.project_name, "hidrostatik_test")
    return Response(
        content=content,
        media_type="application/geo+json",
        headers={"Content-Disposition": f'attachment; filename="{slug}_guzergah.geojson"'},
    )


_project_store: ProjectStore | None = None
_project_store_lock = threading.Lock()


def get_project_store() -> ProjectStore:
    global _project_store
    if _project_store is None:
        with _project_store_lock:
            if _project_store is None:
                _project_store = ProjectStore()
    return _project_store


def _safe_filename_slug(name: str, fallback: str = "proje") -> str:
    tr_map = str.maketrans("çğıöşüÇĞİÖŞÜ", "cgiosuCGIOSU")
    ascii_name = name.translate(tr_map)
    slug = re.sub(r"[^a-zA-Z0-9._-]+", "_", ascii_name).strip("_.")
    return slug[:80] or fallback


class ProjectSaveRequest(BaseModel):
    project_id: str | None = None
    name: str
    note: str = ""
    payload: dict[str, Any]


class AutosaveRequest(BaseModel):
    project_id: str | None = None
    project_name: str
    payload: dict[str, Any]


class ProjectImportRequest(BaseModel):
    bundle: dict[str, Any]


@app.get("/api/projects")
def api_list_projects() -> dict[str, Any]:
    return {"projects": get_project_store().list_projects()}


@app.post("/api/projects")
def api_save_project(req: ProjectSaveRequest) -> dict[str, Any]:
    store = get_project_store()
    try:
        return store.save_project(
            req.name,
            req.payload,
            project_id=req.project_id,
            note=req.note,
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/projects/import")
def api_import_project(req: ProjectImportRequest) -> dict[str, Any]:
    try:
        return get_project_store().import_bundle(req.bundle)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/projects/{project_id}")
def api_get_project(project_id: str) -> dict[str, Any]:
    try:
        return get_project_store().get_project(project_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@app.get("/api/projects/{project_id}/revisions/{revision_no}")
def api_get_project_revision(project_id: str, revision_no: int) -> dict[str, Any]:
    try:
        return get_project_store().get_project(project_id, revision_no=revision_no)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@app.delete("/api/projects/{project_id}")
def api_delete_project(project_id: str) -> dict[str, Any]:
    deleted = get_project_store().delete_project(project_id)
    if not deleted:
        raise HTTPException(status_code=404, detail=f"Proje bulunamadı: {project_id}")
    return {"deleted": True, "id": project_id}


@app.get("/api/projects/{project_id}/export")
def api_export_project_bundle(project_id: str, revision_no: int | None = None) -> Response:
    try:
        bundle = get_project_store().export_bundle(project_id, revision_no=revision_no)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    slug = _safe_filename_slug(str(bundle.get("project_name") or "proje"))
    raw_bytes = json.dumps(bundle, ensure_ascii=False, indent=2).encode("utf-8")
    return Response(
        content=raw_bytes,
        media_type="application/json",
        headers={"Content-Disposition": f'attachment; filename="{slug}.hydroproj.json"'},
    )


@app.get("/api/autosave")
def api_get_autosave() -> dict[str, Any]:
    return {"autosave": get_project_store().get_autosave()}


@app.put("/api/autosave")
def api_save_autosave(req: AutosaveRequest) -> dict[str, Any]:
    try:
        return get_project_store().save_autosave(
            req.project_name,
            req.payload,
            project_id=req.project_id,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.delete("/api/autosave")
def api_clear_autosave() -> dict[str, Any]:
    get_project_store().clear_autosave()
    return {"cleared": True}


class UpdateDownloadRequest(BaseModel):
    download_url: str
    asset_name: str
    sha256_url: str | None = None


class UpdateOpenRequest(BaseModel):
    file_path: str


@app.get("/api/updates/check")
def api_check_updates() -> dict[str, Any]:
    return check_for_updates()


@app.post("/api/updates/download")
def api_download_update(req: UpdateDownloadRequest) -> dict[str, Any]:
    try:
        return download_and_verify_update(req.download_url, req.asset_name, req.sha256_url)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Güncelleme indirilemedi: {exc}") from exc


@app.post("/api/updates/open")
def api_open_update(req: UpdateOpenRequest) -> dict[str, Any]:
    try:
        return open_downloaded_update(req.file_path)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


if FRONTEND_DIST.exists():
    _FRONTEND_DIST_ROOT = FRONTEND_DIST.resolve()
    assets_dir = _FRONTEND_DIST_ROOT / "assets"
    if assets_dir.exists():
        app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="assets")

    @app.get("/{full_path:path}")
    def serve_spa(full_path: str):
        if full_path:
            candidate = (_FRONTEND_DIST_ROOT / full_path).resolve()
            if candidate.is_relative_to(_FRONTEND_DIST_ROOT) and candidate.is_file():
                return FileResponse(candidate)
        return FileResponse(_FRONTEND_DIST_ROOT / "index.html")
