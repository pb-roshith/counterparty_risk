# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Overview

Connected counterparty risk platform (proof of concept, synthetic data). A FastAPI backend (`backend/`) and a React/Vite SPA (`frontend/`). Methodology is derived from `Counterparty_Risk_Platform_Formulas_Website_Names.docx` and `Relationships_Details.xlsx` in the repo root. Category formulas are illustrative, **not approved bank methodology**.

## Commands

Windows-first. `start.bat` launches Neo4j (Neo4j Desktop install), the backend (after `wait-for-neo4j.bat` and `setup-senzing.bat`) and the frontend in Windows Terminal tabs; `stop.bat` stops them. See `run.md` for the manual steps.

Backend (from `backend/`, venv at `backend/.venv`):
```powershell
python -m pip install -r requirements.txt
python -m uvicorn app.main:app --reload --host 127.0.0.1 --port 8000   # docs at /docs
python -m unittest discover -s tests -v                                 # all tests
python -m unittest tests.test_backend.<TestClass>.<test_name> -v       # single test
python tools/generate_reference.py "<methodology.docx>" "<relationships.xlsx>"  # regenerate methodology_v1.json / taxonomy_v0_1.json
```

Frontend (from `frontend/`, dev server on port 8080):
```powershell
npm install
npm run dev
npm run build      # output in dist/
npm run lint
npm run format
```
There is no frontend test runner.

## Configuration

Backend settings come from the git-ignored `backend/.env` (see `.env.example`): `DATABASE_URL` (SQLite default, PostgreSQL required for Manufacture Data), `NEO4J_URI/USER/PASSWORD`, `API_WRITE_KEY` (sent as `X-API-Key` for write/scoring endpoints), `MISTRAL_API_KEY`, `SENZING_PROVIDER=senzing` + `SENZING_ENGINE_CONFIGURATION_JSON`. The frontend reads `VITE_API_BASE_URL` (default `http://127.0.0.1:8000`). `backend/data/` is git-ignored generated state (SQLite, formula overrides/history, Mistral agent IDs, user variables).

## Architecture

**Three data stores, joined by the API.** PostgreSQL holds business tables (`counterparty_details`, `exposure`, `risk_assessments`, `relationship_source_facts`, `relationship_discovery`, ...). Neo4j holds graph nodes/edges, UI graph data and contagion paths (loaded into a bounded in-process read cache at startup). SQLite is the zero-service fallback for demo mode. The Manufacture Data endpoints require local requests, PostgreSQL and Neo4j.

**Manufacture Data pipeline** (`backend/app/manufacture_data/`): generates 1–1000 synthetic counterparties. `synthetic_model.calculate_all_scores` is the single entry point that turns input measures into all 15 category scores, overall risk (45/35/10/10 standalone/network/concentration/event), recovery and net exposure. Formulas are documented in `backend/CATEGORY_FORMULAS.md`.

**Relationship discovery** (`backend/app/relationship_discovery/`, `entity_resolution/`): the generator emits neutral source facts with *no* relationship type. Entities are loaded into Senzing with shared attributes; Senzing's links (`RESOLVED` / `POSSIBLY_SAME` / `POSSIBLY_RELATED` + match key) decide *whether* a pair is related, and `rules.py` decides *what type* from the stored evidence. Facts Senzing did not link never become edges. See `SENZING_USAGE.md` and `backend/README.md`. Senzing evaluation license caps at 500 records (~100–120 per counterparty). Tests use `tests/fake_senzing.py`.

**Scoring and GoRules.** `app/configuration/` holds the methodology (25 L1/L2 relationship definitions) and taxonomy (45 entries) JSON plus `models/` JDM decision files executed via `zen-engine` (category scores, bands, contagion, exposure, recovery, early warning). User formula edits are persisted in `backend/data/formula_overrides.json` / `formula_history.json`; JDM source changes deploy with the backend. The frontend Formulas page edits parameters; the Rules Management page (`routes/gorules.tsx`) embeds `@gorules/jdm-editor`.

**AI.** Mistral agents (`mistral_agents.py`; agent IDs cached in `data/mistral_agents.json`) power section PDF reports (`reports.py`, `POST /api/reports/{section}/pdf`) and the Risk Copilot (`/api/risk-copilot/ask`, read-only function tools over PostgreSQL sections and Neo4j with citations). `gemini_agents.py` / `ai_provider.py` provide an alternate provider. Prompts pass through field redaction and ungrounded numbers are rejected.

**Frontend** (`frontend/src`): React 19 + React Router (SPA; routes declared in `App.tsx`, pages in `routes/`, lazy-loaded) + Tailwind 4 + shadcn/Radix (`components/ui`). Global portfolio state lives in `state/app-state.tsx`; API access in `lib/api.ts`. With an empty portfolio every page except `/manufacture-data` shows an empty state, so generate data first. Path alias `@/` maps to `src/`. Some screens still use the labeled `DEMO` dataset in `data/demo.ts`.
