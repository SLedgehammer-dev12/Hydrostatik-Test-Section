# Stageshow Host Adaptation: HYDRO (Hidrostatik Test Değerlendirme)

This document adapts the portable `stageshow` skill (from `benjitaylor/skills`) for **HYDRO (Hidrostatik Test Değerlendirme)** so both **Antigravity** and **OpenCode** discover, run, and verify it identically using repo-relative paths.

## Host Web Stack & Entrypoints

- **Stack:** React + TypeScript + Vite + `lucide-react` + Framer Motion frontend (`webapp/frontend/`) + FastAPI backend (`webapp/backend/`)
- **Key Web UI Paths:**
- `webapp/frontend/package.json`
- `webapp/frontend/vite.config.ts`
- `webapp/frontend/index.html`
- `webapp/frontend/src/App.tsx`
- `webapp/frontend/src/components/`
- `webapp/frontend/src/pages/`
- `webapp/backend/`
- `webapp/run_web.py`

## Dual-Harness Discovery & Invocation

- **Antigravity:** Automatically discovers `skills/stageshow/SKILL.md` via `.agents/skills/stageshow/` (progressive disclosure) and reads `AGENTS.md`. Ask naturally (e.g., *"Use stageshow to build a product demo card for..."*).
- **OpenCode:** Discovers `stageshow` via OpenCode's native `skill` tool AND via the `/stageshow` slash command defined in `.opencode/command/stageshow.md`. Invoke `/stageshow <brief>` or mention `stageshow` in your prompt.

## Integration Mode (React / Vite Frontend)

This repository includes a React web frontend. You can integrate Stageshow in two ways:

1. **Direct Kit Integration (Recommended for live feature cards, heroes, and walkthroughs):**
   - Copy `skills/stageshow/kit/` into `webapp/frontend/src/stageshow/kit` (`cp -R skills/stageshow/kit webapp/frontend/src/stageshow/kit`).
   - Ensure `lucide-react`, `react` (>= 18), and `react-dom` (>= 18) are available in the frontend's `package.json`.
   - Import directly: `import { Stage, Window, type Act } from './stageshow/kit'` (adjusted for relative path).
   - Map this application's CSS variables and visual tokens into the kit's looks (`references/looks.md`).
2. **Standalone Playground Rehearsal:**
   - Prototype and iterate inside `skills/stageshow/examples/<scene>/` using the bundled Vite playground before copying the passing scene into `webapp/frontend/src/stageshow/kit`'s parent UI tree.

## Setup & Verification Commands (Run from Repository Root)

```bash
# 1. Install Stageshow playground & verification dependencies (first time only)
npm --prefix skills/stageshow install

# 2. Launch standalone previewer (optional during authoring)
npm --prefix skills/stageshow run dev

# 3. Typecheck and CSS collision checks
npm --prefix skills/stageshow run typecheck
npm --prefix skills/stageshow run check:css

# 4. Film & gate verification (replace URL and selector for your scene)
node skills/stageshow/scripts/film.mjs '<preview_or_app_url>' --select '#example' --gate
node skills/stageshow/scripts/film.mjs '<preview_or_app_url>' --select '#example' --width 390 --gate
node skills/stageshow/scripts/film.mjs '<preview_or_app_url>' --select '#example' --states --gate
```
