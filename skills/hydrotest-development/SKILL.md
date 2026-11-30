---
name: hydrotest-development
description: Maintain or extend this hydrostatic test sectioning app with spec-first calculation discipline, awareness of the repo package structure, and mandatory regression validation. Use when changing formulas, optimizer logic, parsers, exporters, web API, or React UI in this repository.
---

# Hydrotest Development

Use this skill for general development work in this repo.

## First reads

1. Read `../../tasks/todo.md`.
2. Read `../../tasks/lessons.md`.
3. Read `../../docs/spec/ngtl_5007_hydrostatic_analysis.md` before changing formulas, sectioning limits, or acceptance logic.

## Working rules

- Keep domain, parsers, and exporters under `../../section_engine/`.
- Keep FastAPI endpoints under `../../backend/`.
- Keep React JS UI under `../../frontend/`.
- Keep tests under `../../tests/`.
- Keep spec notes under `../../docs/spec/`.
- Treat formula, density, gravity, SMYS, or limit constant changes as safety-relevant.
- Keep offline/local execution guarantees (`127.0.0.1`, no cloud OCR or external API calls).
- If a formula or parser rule changes, update tests in the same change.

## Validation

- Run `python3 -m pytest -v`.
- Run `cd frontend && npm run build`.
