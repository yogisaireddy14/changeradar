# Phase 5–6 update: PR/MR analysis connectivity

This package includes the Phase 5 Digital Twin and Phase 6 Change Intelligence implementation, the PR/MR listing update, the 60-second PR/MR refresh UI, and improved GitHub request diagnostics.

## Important: make sure the updated backend is the one running

On Windows PowerShell, identify the process listening on port 8000:

```powershell
Get-NetTCPConnection -LocalPort 8000 -State Listen |
  Select-Object LocalAddress, LocalPort, OwningProcess
```

Inspect it:

```powershell
Get-Process -Id <PID>
```

If it is an old ChangeRadar backend process, stop that process:

```powershell
Stop-Process -Id <PID> -Force
```

Then start exactly one backend from this package's `ChangeRadar\backend` folder:

```powershell
python -m uvicorn app.main:app --reload --port 8000
```

Do not start a second Uvicorn instance on port 8000 while the first one is listening. `WinError 10048` means the port is already occupied.

## GitHub base URL

For public GitHub, the integration's API base URL must be:

```text
https://api.github.com
```

It must not be `https://github.com`. For GitHub Enterprise, use the instance's REST API base URL (commonly ending in `/api/v3`).

The GitHub adapter now includes the failed request URL in connection-error details. If analysis fails again, copy the complete HTTP response detail from the browser Network panel or the backend terminal. The failed host and path will distinguish a GitHub API connection failure from a different service.

## TLS

The adapter honors `SOURCE_CONTROL_CA_BUNDLE` when configured; otherwise it honors `SOURCE_CONTROL_VERIFY_TLS`. Keep TLS verification enabled in normal use. If your organization uses TLS inspection, configure the corporate root CA bundle rather than leaving verification disabled.

## PR/MR listing behavior

- The Change Intelligence page fetches the existing open PRs/MRs when a repository is selected.
- It refreshes the list every 60 seconds while the page remains open.
- Webhooks continue to provide event-driven updates.
- The periodic refresh is a frontend reconciliation fetch; it does not create a durable backend PR inventory or background scheduler.
- Running AI analysis fetches the selected PR/MR metadata and changed-file patches from the source-control provider, maps changed paths to discovered components, and invokes the configured LangChain coding model.
- The model does not execute the source code or run the recommended tests.

## Local startup

Backend:

```powershell
cd ChangeRadar\backend
python -m pip install -r requirements.txt
python -m uvicorn app.main:app --reload --port 8000
```

Frontend (in a second terminal):

```powershell
cd ChangeRadar\frontend
npm.cmd install
npm.cmd run dev
```

Reference application (optional; in another terminal):

```powershell
cd ChangeRadar\reference-app
python -m pip install -r requirements.txt
python -m uvicorn app.main:app --reload --port 8100
```

Preserve your existing `backend\.env` and `frontend\.env.local`. The archive intentionally contains example environment files only and does not overwrite local secrets.
