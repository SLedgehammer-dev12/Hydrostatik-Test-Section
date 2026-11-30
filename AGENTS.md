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
Tüm beceriler tek kaynaktan `skills/<beceri-adi>/SKILL.md` yapısında tutulur ve `.agents/skills` (Google Antigravity) ile `.opencode/skills` (OpenCode) sembolik linkleri üzerinden her iki ortamda da otomatik keşfedilir.

### Proje Becerileri
- **`hydrotest-development`** (`skills/hydrotest-development/SKILL.md`): NGTL 5007 / test bölümü hesaplama, parser ve paket geliştirme disiplini.
- **`hydrotest-spec-audit`** (`skills/hydrotest-spec-audit/SKILL.md`): NGTL 5007 formül, limit ve kabul kriteri denetimi.
- **`hydrotest-ui-review`** (`skills/hydrotest-ui-review/SKILL.md`): Operatör iş akışı, birim/işaret uyumu ve arayüz incelemesi.
- **`stageshow`** (`skills/stageshow/SKILL.md`, OpenCode komutu `/stageshow`): Ürün arayüzü illüstrasyonları ve walkthrough kitleri.

### Kurulan Harici Beceri Paketleri (Toplam 59 Beceri)
- **`Graphify-Labs/graphify` (`1` beceri):** `graphify` (kod tabanı, doküman ve şema bilgi grafiği, mimari sorgu, god-node ve topluluk analizi; `references/` dahil).
- **`blader/humanizer` (`1` beceri):** `humanizer` (yapay zekâ yazım kalıplarını temizleyerek metinleri doğal insan üslubuna dönüştürme).
- **`nextlevelbuilder/ui-ux-pro-max-skill` (`7` beceri):** `ui-ux-pro-max`, `design`, `design-system`, `ui-styling`, `brand`, `banner-design`, `slides` (arama script'leri `scripts/` ve tasarım veri setleri `data/` dahil).
- **`obra/superpowers` (`15` beceri):** `brainstorming`, `diagnosing-superpowers`, `dispatching-parallel-agents`, `executing-plans`, `finishing-a-development-branch`, `receiving-code-review`, `requesting-code-review`, `subagent-driven-development`, `systematic-debugging`, `test-driven-development`, `using-git-worktrees`, `using-superpowers`, `verification-before-completion`, `writing-plans`, `writing-skills`.
- **`mattpocock/skills` (`31` beceri):**
  - *Mühendislik (`20`):* `ask-matt`, `code-review`, `codebase-design`, `diagnosing-bugs`, `domain-modeling`, `grill-with-docs`, `implement`, `implement-spec`, `improve-codebase-architecture`, `pr`, `prototype`, `research`, `retro`, `setup-matt-pocock-skills`, `tdd`, `to-spec`, `to-tickets`, `triage`, `wayfinder`, `wizard`.
  - *Üretkenlik (`7`):* `grill-me`, `grilling`, `handoff`, `teach`, `to-questionnaire`, `wait-what`, `writing-for-agents`.
  - *Çeşitli (`4`):* `git-guardrails-claude-code`, `migrate-to-shoehorn`, `scaffold-exercises`, `setup-pre-commit`.
