# -*- mode: python ; coding: utf-8 -*-
from __future__ import annotations

import pathlib
import re
import sys

from PyInstaller.utils.hooks import collect_all, collect_data_files, collect_submodules

ROOT = pathlib.Path(SPECPATH).resolve()
ver_text = (ROOT / "section_engine" / "version.py").read_text(encoding="utf-8")
m_ver = re.search(r'^APP_VERSION\s*=\s*"([^"]+)"', ver_text, re.M)
APP_VERSION = m_ver.group(1) if m_ver else "1.0.0"

frontend_dist = ROOT / "frontend" / "dist"
if not (frontend_dist / "index.html").is_file():
    raise SystemExit("frontend/dist/index.html bulunamadi; once 'cd frontend && npm run build' calistirin.")

binaries = []
datas = [
    (str(frontend_dist), "frontend/dist"),
    (str(ROOT / "section_engine" / "data" / "turkey_locations.json"), "section_engine/data"),
]
for pkg in ("ezdxf", "reportlab", "certifi"):
    try:
        datas += collect_data_files(pkg)
    except Exception:
        pass

hiddenimports = (
    collect_submodules("section_engine")
    + collect_submodules("backend")
    + collect_submodules("uvicorn")
    + [
        "fastapi",
        "starlette",
        "pydantic",
        "multipart",
        "python_multipart",
        "ezdxf",
        "fitz",
        "pymupdf",
        "pypdf",
        "openpyxl",
        "xlrd",
        "reportlab",
        "numpy",
        "CoolProp",
        "PIL",
        "pytesseract",
    ]
)

for pkg in ("pymupdf", "fitz", "CoolProp"):
    try:
        pkg_datas, pkg_bins, pkg_hidden = collect_all(pkg)
        datas += pkg_datas
        binaries += pkg_bins
        hiddenimports += pkg_hidden
    except Exception:
        pass

for font_name in ("DejaVuSans.ttf", "DejaVuSans-Bold.ttf"):
    font_candidates = [
        ROOT / "assets" / "fonts" / font_name,
        ROOT / "section_engine" / "data" / "fonts" / font_name,
        pathlib.Path("/usr/share/fonts/truetype/dejavu") / font_name,
        pathlib.Path("/Library/Fonts") / font_name,
    ]
    for fp in font_candidates:
        if fp.is_file():
            datas.append((str(fp), "assets/fonts"))
            break

if sys.platform == "darwin":
    try:
        pkg_datas, pkg_bins, pkg_hidden = collect_all("ocrmac")
        datas += pkg_datas
        binaries += pkg_bins
        hiddenimports += pkg_hidden
    except Exception:
        pass
    hiddenimports += ["ocrmac", "objc", "Foundation", "Vision", "Quartz", "Cocoa"]
elif sys.platform == "win32":
    for pkg in ("rapidocr_onnxruntime", "onnxruntime"):
        try:
            pkg_datas, pkg_bins, pkg_hidden = collect_all(pkg)
            datas += pkg_datas
            binaries += pkg_bins
            hiddenimports += pkg_hidden
        except Exception:
            pass

bundled_bin_dir = ROOT / "bundled_bin"
if bundled_bin_dir.is_dir():
    for item in bundled_bin_dir.iterdir():
        if item.is_file():
            if sys.platform == "win32":
                # Keep dwg2dxf.exe and companion DLLs together in _internal/bin without root duplication
                datas.append((str(item), "bin"))
            else:
                binaries.append((str(item), "bin"))

a = Analysis(
    [str(ROOT / "run_app.py")],
    pathex=[str(ROOT)],
    binaries=binaries,
    datas=datas,
    hiddenimports=list(dict.fromkeys(hiddenimports)),
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["tkinter", "matplotlib", "scipy", "pandas"],
    noarchive=False,
)
pyz = PYZ(a.pure)

if sys.platform == "win32":
    exe = EXE(
        pyz,
        a.scripts,
        [],
        exclude_binaries=True,
        name="HydroSection",
        debug=False,
        bootloader_ignore_signals=False,
        strip=False,
        upx=False,
        console=False,
        icon=str(ROOT / "assets" / "icons" / "HydroSection.ico"),
    )
    coll = COLLECT(
        exe,
        a.binaries,
        a.zipfiles,
        a.datas,
        strip=False,
        upx=False,
        name="HydroSection",
    )
elif sys.platform == "darwin":
    exe = EXE(
        pyz,
        a.scripts,
        [],
        exclude_binaries=True,
        name=f"HydroSection-v{APP_VERSION}",
        debug=False,
        bootloader_ignore_signals=False,
        strip=False,
        upx=False,
        console=False,
        icon=str(ROOT / "assets" / "icons" / "HydroSection.icns"),
    )
    coll = COLLECT(
        exe,
        a.binaries,
        a.zipfiles,
        a.datas,
        strip=False,
        upx=False,
        name=f"HydroSection-v{APP_VERSION}-macOS",
    )
    app = BUNDLE(
        coll,
        name=f"HydroSection v{APP_VERSION}.app",
        icon=str(ROOT / "assets" / "icons" / "HydroSection.icns"),
        bundle_identifier="com.sledgehammer.hydrosection",
        info_plist={
            "CFBundleName": "HydroSection",
            "CFBundleDisplayName": f"HydroSection v{APP_VERSION}",
            "CFBundleShortVersionString": APP_VERSION,
            "CFBundleVersion": APP_VERSION,
            "LSMinimumSystemVersion": "12.0",
            "NSHighResolutionCapable": True,
            "NSAppTransportSecurity": {"NSAllowsLocalNetworking": True},
        },
    )
else:
    exe = EXE(
        pyz,
        a.scripts,
        a.binaries,
        a.zipfiles,
        a.datas,
        [],
        name=f"HydroSection-v{APP_VERSION}-Linux-x64",
        debug=False,
        bootloader_ignore_signals=False,
        strip=False,
        upx=False,
        console=True,
    )
