# ChangeRadar Phase 3 — Universal Integration Framework

## Implemented in this increment

### Backend
- Provider-neutral `SourceControlAdapter` interface.
- GitHub REST adapter:
  - Authenticated connection test.
  - Repository discovery.
  - Pull request metadata and changed-file diff retrieval.
- GitLab REST adapter:
  - Authenticated connection test.
  - Project discovery.
  - Merge request metadata and changes retrieval.
- Integration registry stored in SQLite.
- Provider credentials read only from backend environment variables.
- Repository synchronization creates application inventory entries.
- Provider-neutral PR/MR normalization schema.
- GitHub webhook signature verification (`X-Hub-Signature-256`).
- GitLab webhook secret-token verification (`X-Gitlab-Token`).
- Webhook delivery deduplication and event audit records.
- PR/MR events create ChangeRadar change records and auto-discover applications.

### Frontend
- Integrations workspace in the sidebar.
- Provider credential readiness.
- Register GitHub/GitLab connection profiles.
- Test connections.
- Discover repositories and synchronize them into the application inventory.
- Display webhook endpoint configuration.

## Configuration

Add these variables to `backend/.env` (never commit this file):

```dotenv
GITHUB_TOKEN=your_github_token
GITHUB_API_URL=https://api.github.com
GITHUB_WEBHOOK_SECRET=your_random_webhook_secret

GITLAB_TOKEN=your_gitlab_token
GITLAB_BASE_URL=https://gitlab.com
GITLAB_WEBHOOK_SECRET=your_random_webhook_secret
```

For GitHub, use a fine-grained token with repository metadata read access. To retrieve PRs and diffs, grant pull requests read access and access to the selected repositories.

For GitLab, use a token with `read_api` scope and access to the target projects.

Restart the backend after editing `.env`.

## Install / run

From PowerShell:

```powershell
cd ChangeRadar\backend
python -m pip install -r requirements.txt
python -m uvicorn app.main:app --reload
```

In another PowerShell window:

```powershell
cd ChangeRadar\frontend
npm.cmd install
npm.cmd run dev
```

Open `http://localhost:3000` and select **Integrations**.

## Connect GitHub

1. Set `GITHUB_TOKEN` and `GITHUB_WEBHOOK_SECRET` in `backend/.env`.
2. Restart the backend.
3. In ChangeRadar → Integrations, register a GitHub connection.
4. Click **Test**.
5. Click **Discover repositories**. Newly discovered repositories are added to Applications.
6. Configure a GitHub repository webhook:
   - Payload URL: `https://YOUR_PUBLIC_BACKEND/api/v1/webhooks/github`
   - Content type: `application/json`
   - Secret: same value as `GITHUB_WEBHOOK_SECRET`
   - Event: Pull requests
7. Subscribe to opened, reopened, synchronized and ready-for-review events (GitHub sends the pull_request event; ChangeRadar filters supported actions).

## Connect GitLab

1. Set `GITLAB_TOKEN` and `GITLAB_WEBHOOK_SECRET` in `backend/.env`.
2. Restart the backend.
3. Register a GitLab connection and test it.
4. Discover repositories/projects.
5. Configure a project webhook:
   - URL: `https://YOUR_PUBLIC_BACKEND/api/v1/webhooks/gitlab`
   - Secret token: same value as `GITLAB_WEBHOOK_SECRET`
   - Trigger: Merge request events

## Webhook reachability during local development

A source-control provider cannot call `localhost` on your computer. For end-to-end webhook testing, expose the backend with a trusted HTTPS tunnel (for example, Cloudflare Tunnel) or deploy the backend to a reachable HTTPS environment. Keep webhook signature/token validation enabled.

## API endpoints

All endpoints are under `/api/v1`.

| Method | Endpoint | Purpose |
|---|---|---|
| GET | `/integrations/providers` | Supported providers and credential readiness |
| GET | `/integrations` | Registered integration profiles |
| POST | `/integrations` | Register a profile (no token in request) |
| POST | `/integrations/{id}/test` | Verify provider credentials |
| GET | `/integrations/{id}/repositories` | Discover provider repositories |
| POST | `/integrations/{id}/sync` | Add discovered repositories to application inventory |
| GET | `/integrations/{id}/pull-requests/{number}?repository=owner/repo` | Retrieve normalized PR/MR and diff |
| POST | `/webhooks/github` | Receive verified GitHub PR events |
| POST | `/webhooks/gitlab` | Receive verified GitLab MR events |

## Current limitations / next increments

- GitHub repository discovery currently lists repositories accessible to the authenticated user. Organization installation-level enumeration can be added as a dedicated adapter operation.
- Diff retrieval is exposed as a normalized API. This increment does not yet run the coding/reasoning agent workflow on every webhook.
- Webhook event payloads are persisted for audit and deduplicated. A durable background queue, retry policy and dead-letter handling are future work.
- Tokens are environment-based rather than encrypted per-connection secrets. This avoids storing secrets in SQLite during this local-development stage.
- Only GitHub and GitLab adapters are implemented in this increment. The adapter interface is designed for Bitbucket, Azure DevOps, Jenkins and other platforms.
- Imported change risk uses the existing deterministic scoring service. Full diff-aware AI analysis is a subsequent Change Intelligence phase.
