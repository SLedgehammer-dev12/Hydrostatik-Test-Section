from __future__ import annotations

import shutil
import sys
import tempfile
from pathlib import Path
from typing import Any

from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from section_engine.domain import (
    ElevationPoint,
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
from section_engine.parsers import SheetSummary, parse_and_merge_files
from section_engine.parsers.dwg_dxf_parser import find_dwg2dxf_binary
from section_engine.updater import (
    check_for_updates,
    download_and_verify_update,
    open_downloaded_update,
)
from section_engine.version import APP_NAME, APP_VERSION

ROOT_DIR = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent))
FRONTEND_DIST = ROOT_DIR / "frontend" / "dist"

app = FastAPI(
    title="Hydrostatik Test Section API",
    version="0.1.0",
    description="Offline plan-profile reader and NGTL 5007 hydrostatic test sectioning engine",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://127.0.0.1:5173", "http://localhost:5173", "http://127.0.0.1:8090", "http://localhost:8090"],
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


@app.post("/api/parse", response_model=ParseResponse)
async def parse_uploaded_files(
    files: list[UploadFile] = File(...),
    project_name: str = Form("Boru Hattı Projesi"),
) -> ParseResponse:
    if not files:
        raise HTTPException(status_code=400, detail="En az bir pafta veya profil dosyası yükleyin.")

    tmp_paths: list[tuple[Path, str]] = []
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmpdir:
        for idx, up in enumerate(files):
            orig_name = up.filename or f"dosya_{idx}"
            safe_name = Path(orig_name).name
            dest = Path(tmpdir) / f"{idx:03d}_{safe_name}"
            dest.write_bytes(await up.read())
            tmp_paths.append((dest, orig_name))

        try:
            profile, summaries = parse_and_merge_files(tmp_paths, project_name=project_name)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except RuntimeError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    return ParseResponse(
        profile=profile,
        sheets=summaries,
        has_multiple_wall_thicknesses=profile.has_multiple_wall_thicknesses,
        distinct_wall_thicknesses=profile.distinct_wall_thicknesses,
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


@app.post("/api/optimize", response_model=SectioningPlanResult)
def optimize(req: OptimizeRequest) -> SectioningPlanResult:
    return optimize_sections(req.profile, req.policy)


@app.post("/api/evaluate", response_model=SectioningPlanResult)
def evaluate(req: EvaluateRequest) -> SectioningPlanResult:
    return evaluate_custom_splits(req.profile, req.split_kps, req.policy)


@app.post("/api/export/excel")
def export_excel(req: ExportRequest) -> Response:
    content = export_excel_bytes(req.profile, req.plan)
    return Response(
        content=content,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": 'attachment; filename="hidrostatik_test_bolumleri.xlsx"'},
    )


@app.post("/api/export/pdf")
def export_pdf(req: ExportRequest) -> Response:
    content = export_pdf_bytes(req.profile, req.plan)
    return Response(
        content=content,
        media_type="application/pdf",
        headers={"Content-Disposition": 'attachment; filename="hidrostatik_test_profil_paftasi.pdf"'},
    )


@app.post("/api/export/detailed-report")
def export_detailed_report(req: ExportRequest) -> Response:
    content = export_detailed_report_pdf_bytes(req.profile, req.plan, metadata=req.report_meta)
    return Response(
        content=content,
        media_type="application/pdf",
        headers={
            "Content-Disposition": 'attachment; filename="hidrostatik_test_detayli_hesap_raporu.pdf"'
        },
    )


@app.post("/api/export/dxf")
def export_dxf(req: ExportRequest) -> Response:
    content = export_dxf_bytes(req.profile, req.plan)
    return Response(
        content=content,
        media_type="application/dxf",
        headers={"Content-Disposition": 'attachment; filename="hidrostatik_test_bolumleri.dxf"'},
    )


@app.post("/api/export/hydro-json")
def export_hydro_json(req: ExportRequest) -> Response:
    content = export_hydro_sessions_json_bytes(req.profile, req.plan)
    return Response(
        content=content,
        media_type="application/json",
        headers={"Content-Disposition": 'attachment; filename="hydro_test_sessions.json"'},
    )


@app.get("/api/crs/turkey-locations")
def get_turkey_locations() -> dict[str, Any]:
    return load_turkey_locations()


@app.post("/api/export/kmz-preview")
def export_kmz_preview(req: KmzPreviewRequest) -> dict[str, Any]:
    return preview_kmz_coordinates(req.profile, req.crs_config)


@app.post("/api/export/kmz")
def export_kmz(req: ExportRequest) -> Response:
    try:
        content = export_kmz_bytes(req.profile, req.plan, req.crs_config)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return Response(
        content=content,
        media_type="application/vnd.google-earth.kmz",
        headers={"Content-Disposition": 'attachment; filename="hidrostatik_test_guzergah.kmz"'},
    )


@app.post("/api/export/geojson")
def export_geojson(req: ExportRequest) -> Response:
    try:
        content = export_geojson_bytes(req.profile, req.plan, req.crs_config)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return Response(
        content=content,
        media_type="application/geo+json",
        headers={"Content-Disposition": 'attachment; filename="hidrostatik_test_guzergah.geojson"'},
    )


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
    assets_dir = FRONTEND_DIST / "assets"
    if assets_dir.exists():
        app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="assets")

    @app.get("/{full_path:path}")
    def serve_spa(full_path: str):
        candidate = FRONTEND_DIST / full_path
        if full_path and candidate.is_file():
            return FileResponse(candidate)
        return FileResponse(FRONTEND_DIST / "index.html")
