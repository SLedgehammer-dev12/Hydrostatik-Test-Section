# Hydrostatik Test Section — Agent Guide

Bu dosya hem **Google Antigravity** hem de **OpenCode** ajanları için proje rehberidir. Beceriler tek kaynaktan `skills/` altında tutulur ve `.agents/skills` ile `.opencode/skills` sembolik linkleri üzerinden her iki harness tarafından okunur.

## 1. Proje Mimarisi
- **Çekirdek Motor (`section_engine/`):**
  - `section_engine/domain/`: Veri modelleri, NGTL 5007 fizik hesapları, sıcaklık prob yerleşimi ve Dinamik Programlama (DP) test bölümü optimizasyonu.
  - `section_engine/parsers/`: `.DWG` (`dwg2dxf` + `ezdxf`), `.DXF`, vektörel/taranmış `.PDF`, görsel OCR (`ocrmac` / `pytesseract`), `.xlsx`/`.xls`/`.csv` okuyucuları ve KP sırasına göre pafta birleştirici.
  - `section_engine/exporters/`: Excel (`.xlsx`), PDF test profili paftası (`.pdf`), CAD çizimi (`.dxf`) ve `HYDRO` uyumlu `TestSession` JSON dışa aktarımları.
- **Web Backend:** FastAPI (`backend/main.py`, başlatıcı `run_app.py`, yalnızca `127.0.0.1` loopback offline).
- **Web Frontend:** React + JavaScript + Vite (`frontend/src/`).
- **Testler:** `tests/` (`pytest`).

## 2. Mevcut Beceriler (Antigravity & OpenCode)
- **`graphify`** (`skills/graphify/SKILL.md`): Deterministik AST kod tabanı bilgi grafiği ve etki analizi.
- **`hydrotest-development`** (`skills/hydrotest-development/SKILL.md`): NGTL 5007 / test bölümü hesaplama, parser ve paket geliştirme disiplini.
- **`hydrotest-spec-audit`** (`skills/hydrotest-spec-audit/SKILL.md`): NGTL 5007 formül, limit ve kabul kriteri denetimi.
- **`hydrotest-ui-review`** (`skills/hydrotest-ui-review/SKILL.md`): Operatör iş akışı, birim/işaret uyumu ve arayüz incelemesi.
- **`stageshow`** (`skills/stageshow/SKILL.md`, OpenCode komutu `/stageshow`): Ürün arayüzü illüstrasyonları ve walkthrough kitleri.
