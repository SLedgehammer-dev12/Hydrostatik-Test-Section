---
name: hydrotest-ui-review
description: Review or improve the operator workflow of this hydrostatic test sectioning web app with attention to units, validation checkpoints, multi-WT prompts, interactive drag/lock bounds, and field ergonomics. Use when redesigning steps, reducing operator error, or adding UI guidance.
---

# Hydrotest UI Review

Use this skill for operator-facing workflow improvements in `../../frontend/`.

## First reads

1. Read `../../docs/spec/ngtl_5007_hydrostatic_analysis.md` for workflow and sectioning rules.
2. Read `../../frontend/src/` components to understand the current 4-step wizard.

## Review heuristics

- Prefer guided 4-step sequence (Upload -> Validate & Rules -> Optimize & Interactive Profile -> Export).
- Keep units (`m`, `mm`, `bar`, `m³`, `MPa`, `%SMYS`) visible near every input and table column.
- Require explicit operator decision when multiple wall thicknesses (`WT`) are detected (split vs. conservative combined calculation).
- Never silently accept low-confidence OCR/CAD values; highlight warnings and editable fields.
- Keep drag/lock section handles synchronized with live pressure envelope checks.

## Validation

- Run `cd frontend && npm run build`.
- Verify API + UI flow against `../../backend/`.
