# ChangeRadar Phase 3 + Phase 4 Integrated Package

This package combines the Phase 3 integration framework with the Phase 4
Golden Dataset and Reference Application additions.

## Important
- This is the merged project root. Extract the `ChangeRadar` folder and use it
  as your working project.
- Your personal `backend/.env` is intentionally not included. Copy it from
  your existing Phase 3 project into this package's `backend` folder if you
  want to preserve your local settings and secrets.
- Phase 4's updated backend files and frontend files have been overlaid on
  the Phase 3 foundation. The Phase 3 frontend package manifest and Next.js
  configuration are retained.
- Do not replace your `.env` with `.env.example`.

## Backend
```powershell
cd .\backend
python -m pip install -r requirements.txt
python -m uvicorn app.main:app --reload --port 8000
```

## Frontend
Open another PowerShell window:
```powershell
cd .\frontend
npm.cmd install
npm.cmd run dev
```

## Separate reference application
Open another PowerShell window:
```powershell
cd .\reference-app
python -m pip install -r requirements.txt
Copy-Item .env.example .env
python -m uvicorn app.main:app --reload --port 8100
```

Swagger:
- ChangeRadar API: http://localhost:8000/docs
- Reference application: http://localhost:8100/docs
- Frontend: http://localhost:3000

If you already have a working `.env`, preserve it. The reference app has its
own `.env.example` and runs separately from the main ChangeRadar backend.


## Phase 05 + Phase 06 update

This integrated package also includes the Application Digital Twin and AI Change Analysis workspaces. See `PHASE_05_06_IMPLEMENTATION.md` for the new APIs, setup and testing steps. Preserve your existing `.env`; the coding model role inherits the configured default LLM unless `CODING_LLM_*` values override it.
