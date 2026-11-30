from __future__ import annotations

import math
import os
import re
import shutil
import stat
import subprocess
from pathlib import Path

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parent.parent
ASSETS_DIR = ROOT / "assets" / "icons"
PUBLIC_DIR = ROOT / "frontend" / "public"
APP_BUNDLE = ROOT / "HydroSection.app"

_VER_TEXT = (ROOT / "section_engine" / "version.py").read_text(encoding="utf-8")
_VER_MATCH = re.search(r'^APP_VERSION\s*=\s*"([^"]+)"', _VER_TEXT, re.M)
APP_VERSION = _VER_MATCH.group(1) if _VER_MATCH else "1.2.0"

SVG_CONTENT = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 512 512">
  <defs>
    <linearGradient id="bgGrad" x1="0" y1="0" x2="1" y2="1">
      <stop offset="0%" stop-color="#0f172a"/>
      <stop offset="55%" stop-color="#1e3a5f"/>
      <stop offset="100%" stop-color="#0d4f6b"/>
    </linearGradient>
    <linearGradient id="pipeGrad" x1="0" y1="0" x2="1" y2="0">
      <stop offset="0%" stop-color="#38bdf8"/>
      <stop offset="50%" stop-color="#60a5fa"/>
      <stop offset="100%" stop-color="#2dd4bf"/>
    </linearGradient>
    <linearGradient id="waterFill" x1="0" y1="0" x2="0" y2="1">
      <stop offset="0%" stop-color="#0ea5e9" stop-opacity="0.38"/>
      <stop offset="100%" stop-color="#0284c7" stop-opacity="0.06"/>
    </linearGradient>
  </defs>

  <rect x="24" y="24" width="464" height="464" rx="108" fill="url(#bgGrad)" stroke="#38bdf8" stroke-opacity="0.28" stroke-width="6"/>

  <!-- Subtle blueprint grid -->
  <g stroke="#94a3b8" stroke-opacity="0.14" stroke-width="2">
    <line x1="76" y1="140" x2="436" y2="140"/>
    <line x1="76" y1="220" x2="436" y2="220"/>
    <line x1="76" y1="300" x2="436" y2="300"/>
    <line x1="76" y1="380" x2="436" y2="380"/>
    <line x1="168" y1="100" x2="168" y2="412"/>
    <line x1="256" y1="100" x2="256" y2="412"/>
    <line x1="344" y1="100" x2="344" y2="412"/>
  </g>

  <!-- Section boundary split gates -->
  <g stroke="#f59e0b" stroke-width="6" stroke-dasharray="12 10" stroke-linecap="round">
    <line x1="194" y1="118" x2="194" y2="394"/>
    <line x1="336" y1="118" x2="336" y2="394"/>
  </g>

  <!-- Hydrostatic elevation fill -->
  <path d="M 74 328 L 136 270 L 194 282 L 266 196 L 336 254 L 398 208 L 438 228 L 438 394 L 74 394 Z" fill="url(#waterFill)"/>

  <!-- 3D-styled pipeline elevation path -->
  <path d="M 74 328 L 136 270 L 194 282 L 266 196 L 336 254 L 398 208 L 438 228"
        fill="none" stroke="#0f172a" stroke-width="34" stroke-linecap="round" stroke-linejoin="round"/>
  <path d="M 74 328 L 136 270 L 194 282 L 266 196 L 336 254 L 398 208 L 438 228"
        fill="none" stroke="url(#pipeGrad)" stroke-width="22" stroke-linecap="round" stroke-linejoin="round"/>
  <path d="M 74 324 L 136 266 L 194 278 L 266 192 L 336 250 L 398 204 L 438 224"
        fill="none" stroke="#e0f2fe" stroke-opacity="0.72" stroke-width="5" stroke-linecap="round" stroke-linejoin="round"/>

  <!-- Section header rings -->
  <circle cx="194" cy="282" r="17" fill="#f59e0b" stroke="#ffffff" stroke-width="5"/>
  <circle cx="336" cy="254" r="17" fill="#a855f7" stroke="#ffffff" stroke-width="5"/>

  <!-- Endpoint flanges -->
  <circle cx="74" cy="328" r="13" fill="#38bdf8" stroke="#ffffff" stroke-width="4"/>
  <circle cx="438" cy="228" r="13" fill="#2dd4bf" stroke="#ffffff" stroke-width="4"/>

  <!-- Water drop badge at top right -->
  <path d="M 398 92 C 398 92 426 125 426 144 C 426 160 413 172 398 172 C 383 172 370 160 370 144 C 370 125 398 92 398 92 Z"
        fill="#38bdf8" stroke="#ffffff" stroke-width="5"/>
</svg>
"""


def _render_master_png(out_path: Path, size: int = 1024) -> Image.Image:
    """Render crisp supersampled 1024x1024 PNG icon using Pillow."""
    scale = 2
    s = size * scale
    img = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    pad = int(s * 0.047)
    rad = int(s * 0.21)

    # Background gradient rounded rect
    bg = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    bg_draw = ImageDraw.Draw(bg)
    for y in range(s):
        t = y / max(s - 1, 1)
        r = int(15 + (13 - 15) * t)
        g = int(23 + (79 - 23) * t)
        b = int(42 + (107 - 42) * t)
        bg_draw.line([(0, y), (s, y)], fill=(r, g, b, 255))

    mask = Image.new("L", (s, s), 0)
    mask_draw = ImageDraw.Draw(mask)
    mask_draw.rounded_rectangle([pad, pad, s - pad, s - pad], radius=rad, fill=255)
    img.paste(bg, (0, 0), mask)

    # Outer rim highlight
    draw.rounded_rectangle(
        [pad, pad, s - pad, s - pad],
        radius=rad,
        outline=(56, 189, 248, 85),
        width=int(s * 0.012),
    )

    # Blueprint grid lines
    gx0, gx1 = int(s * 0.15), int(s * 0.85)
    gy0, gy1 = int(s * 0.20), int(s * 0.80)
    for frac in (0.12, 0.35, 0.58, 0.81):
        y = int(gy0 + frac * (gy1 - gy0))
        draw.line([(gx0, y), (gx1, y)], fill=(148, 163, 184, 40), width=max(2, int(s * 0.004)))
    for frac in (0.25, 0.5, 0.75):
        x = int(gx0 + frac * (gx1 - gx0))
        draw.line([(x, gy0), (x, gy1)], fill=(148, 163, 184, 40), width=max(2, int(s * 0.004)))

    # Pipeline nodes (normalized 512 coordinates -> s)
    def pt(nx: float, ny: float) -> tuple[int, int]:
        return (int(nx / 512.0 * s), int(ny / 512.0 * s))

    nodes = [
        pt(74, 328),
        pt(136, 270),
        pt(194, 282),
        pt(266, 196),
        pt(336, 254),
        pt(398, 208),
        pt(438, 228),
    ]

    # Translucent water fill polygon under profile
    poly = nodes + [pt(438, 394), pt(74, 394)]
    overlay = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    ov_draw = ImageDraw.Draw(overlay)
    ov_draw.polygon(poly, fill=(14, 165, 233, 72))
    img = Image.alpha_composite(img, overlay)
    draw = ImageDraw.Draw(img)

    # Dashed section boundary split lines
    for bx in (194, 336):
        x_px = int(bx / 512.0 * s)
        y_start = int(118 / 512.0 * s)
        y_end = int(394 / 512.0 * s)
        step = int(s * 0.042)
        dash = int(s * 0.024)
        for y in range(y_start, y_end, step):
            draw.line([(x_px, y), (x_px, min(y + dash, y_end))], fill=(245, 158, 11, 225), width=int(s * 0.012))

    # Pipe casing + core + specular highlight
    draw.line(nodes, fill=(15, 23, 42, 255), width=int(s * 0.068), joint="curve")
    draw.line(nodes, fill=(56, 189, 248, 255), width=int(s * 0.044), joint="curve")
    hi_nodes = [(x, y - int(s * 0.008)) for (x, y) in nodes]
    draw.line(hi_nodes, fill=(224, 242, 254, 190), width=int(s * 0.011), joint="curve")

    # Ring helper
    def draw_node(center: tuple[int, int], r_px: int, fill_rgba: tuple[int, int, int, int], ring_w: int) -> None:
        cx, cy = center
        draw.ellipse([cx - r_px, cy - r_px, cx + r_px, cy + r_px], fill=fill_rgba, outline=(255, 255, 255, 255), width=ring_w)

    draw_node(nodes[0], int(s * 0.026), (56, 189, 248, 255), int(s * 0.008))
    draw_node(nodes[-1], int(s * 0.026), (45, 212, 191, 255), int(s * 0.008))
    draw_node(nodes[2], int(s * 0.034), (245, 158, 11, 255), int(s * 0.010))
    draw_node(nodes[4], int(s * 0.034), (168, 85, 247, 255), int(s * 0.010))

    # Top-right water droplet badge
    dx, dy = pt(398, 138)
    drop_r = int(s * 0.052)
    drop_pts = [pt(398, 90)]
    for deg in range(-30, 211, 10):
        rad_a = math.radians(deg)
        drop_pts.append((int(dx + drop_r * math.cos(rad_a)), int(dy + drop_r * math.sin(rad_a))))
    draw.polygon(drop_pts, fill=(56, 189, 248, 255), outline=(255, 255, 255, 255), width=int(s * 0.008))

    final = img.resize((size, size), Image.Resampling.LANCZOS)
    final.save(out_path, format="PNG")
    return final


def _build_icns(master_png: Image.Image, icns_path: Path) -> None:
    iconset_dir = ASSETS_DIR / "HydroSection.iconset"
    if iconset_dir.exists():
        shutil.rmtree(iconset_dir)
    iconset_dir.mkdir(parents=True, exist_ok=True)

    specs = [
        ("icon_16x16.png", 16),
        ("icon_16x16@2x.png", 32),
        ("icon_32x32.png", 32),
        ("icon_32x32@2x.png", 64),
        ("icon_128x128.png", 128),
        ("icon_128x128@2x.png", 256),
        ("icon_256x256.png", 256),
        ("icon_256x256@2x.png", 512),
        ("icon_512x512.png", 512),
        ("icon_512x512@2x.png", 1024),
    ]
    for fname, px in specs:
        resized = master_png.resize((px, px), Image.Resampling.LANCZOS)
        resized.save(iconset_dir / fname, format="PNG")

    subprocess.run(
        ["iconutil", "-c", "icns", str(iconset_dir), "-o", str(icns_path)],
        check=True,
    )
    shutil.rmtree(iconset_dir, ignore_errors=True)


def _build_macos_app_bundle(icns_path: Path) -> None:
    if APP_BUNDLE.exists():
        shutil.rmtree(APP_BUNDLE)
    macos_dir = APP_BUNDLE / "Contents" / "MacOS"
    res_dir = APP_BUNDLE / "Contents" / "Resources"
    macos_dir.mkdir(parents=True, exist_ok=True)
    res_dir.mkdir(parents=True, exist_ok=True)

    shutil.copy2(icns_path, res_dir / "HydroSection.icns")

    info_plist = f"""<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>CFBundleName</key>
  <string>HydroSection</string>
  <key>CFBundleDisplayName</key>
  <string>HydroSection v{APP_VERSION}</string>
  <key>CFBundleIdentifier</key>
  <string>com.sledgehammer.hydrosection</string>
  <key>CFBundleVersion</key>
  <string>{APP_VERSION}</string>
  <key>CFBundleShortVersionString</key>
  <string>{APP_VERSION}</string>
  <key>CFBundleExecutable</key>
  <string>HydroSection</string>
  <key>CFBundleIconFile</key>
  <string>HydroSection</string>
  <key>CFBundlePackageType</key>
  <string>APPL</string>
  <key>LSMinimumSystemVersion</key>
  <string>12.0</string>
  <key>NSHighResolutionCapable</key>
  <true/>
</dict>
</plist>
"""
    (APP_BUNDLE / "Contents" / "Info.plist").write_text(info_plist, encoding="utf-8")

    launcher = macos_dir / "HydroSection"
    launcher_script = f"""#!/bin/zsh
set -euo pipefail
PROJECT_DIR="{ROOT}"
cd "$PROJECT_DIR"
export PATH="$HOME/.local/bin:/opt/homebrew/bin:/usr/local/bin:$PATH"

if curl -sf "http://127.0.0.1:8090/api/health" >/dev/null 2>&1; then
  open "http://127.0.0.1:8090"
  exit 0
fi

LOG_FILE="${{TMPDIR:-/tmp}}/hydrosection.log"
PYTHON_BIN="$(command -v python3 || echo /usr/bin/python3)"
nohup "$PYTHON_BIN" "$PROJECT_DIR/run_app.py" --no-browser --port 8090 > "$LOG_FILE" 2>&1 &

for _ in {{1..30}}; do
  if curl -sf "http://127.0.0.1:8090/api/health" >/dev/null 2>&1; then
    open "http://127.0.0.1:8090"
    exit 0
  fi
  sleep 0.3
done
open "http://127.0.0.1:8090"
"""
    launcher.write_text(launcher_script, encoding="utf-8")
    os.chmod(launcher, os.stat(launcher).st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)


def main() -> None:
    ASSETS_DIR.mkdir(parents=True, exist_ok=True)
    PUBLIC_DIR.mkdir(parents=True, exist_ok=True)

    svg_path = ASSETS_DIR / "hydrosection.svg"
    svg_path.write_text(SVG_CONTENT, encoding="utf-8")
    (PUBLIC_DIR / "favicon.svg").write_text(SVG_CONTENT, encoding="utf-8")

    png_path = ASSETS_DIR / "HydroSection.png"
    master = _render_master_png(png_path, size=1024)
    master.resize((512, 512), Image.Resampling.LANCZOS).save(PUBLIC_DIR / "icon-512.png", format="PNG")

    ico_path = ASSETS_DIR / "HydroSection.ico"
    master.save(
        ico_path,
        format="ICO",
        sizes=[(16, 16), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)],
    )

    icns_path = ASSETS_DIR / "HydroSection.icns"
    _build_icns(master, icns_path)
    _build_macos_app_bundle(icns_path)
    print("Generated HydroSection branding, icons, and HydroSection.app successfully.")


if __name__ == "__main__":
    main()
