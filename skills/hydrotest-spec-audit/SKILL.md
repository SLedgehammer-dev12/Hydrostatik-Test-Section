---
name: hydrotest-spec-audit
description: Audit formulas, section limits, elevation/head calculations, and probe placement in this repo against NGTL 5007 hydrostatic test requirements. Use when validating pressure windows, SMYS limits, length/volume limits, or unit conversions.
---

# Hydrotest Spec Audit

Use this skill when the task is about whether the code matches the hydrostatic-test specification (`4-NGTL 0-GN-P-002-5007 R4`).

## First reads

1. Read `../../docs/spec/ngtl_5007_hydrostatic_analysis.md`.
2. Read `../../docs/spec/ngtl_5007_raw_extract.txt` for exact section wording (especially Sections 2, 4, 5, and 10.4.3).

## Audit workflow

1. Identify the exact spec section and variable definitions (`4.1` 20 km / 12,500 m³, `4.2` 1.25x / 1.50x & 100% SMYS, `4.3` water source/discharge, `5.1-5.6` hydraulic head `ρ·Δh·g/100000`, `10.4.3` temperature probes).
2. Compare code behavior in `../../section_engine/domain/` and `../../backend/`.
3. Verify conservative multi-WT handling (lowest elevation × thinnest wall thickness) when sections are not split on WT change.
4. Call out whether each requirement is `implemented`, `partial`, or `missing`.

## Output expectations

- Cite the section number or PDF page when possible.
- Separate formula correctness from parser/UI completeness.
- Note any unit assumptions (`bar`, `MPa`, `mm`, `m`, `m³`, `15 °C` water density).
