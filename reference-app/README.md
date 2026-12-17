# ChangeRadar Reference Commerce Application

A separate, local-only enterprise-style reference system used to generate reproducible engineering changes, operational history and controlled fault scenarios for ChangeRadar. It is intentionally independent of the ChangeRadar product backend.

## Runtime constraints

- Windows / PowerShell friendly
- Python 3.12+ recommended
- No Docker, PostgreSQL, Redis or Kafka required
- SQLite is used for local persistence
- No external service or paid API required

## Start

```powershell
cd reference-app
python -m pip install -r requirements.txt
Copy-Item .env.example .env
python -m uvicorn app.main:app --reload --port 8100
```

Open `http://localhost:8100/docs`.

## Main APIs

- `GET /health`
- `GET /api/v1/products`
- `POST /api/v1/orders`
- `GET /api/v1/orders`
- `GET /api/v1/inventory/{product_id}`
- `GET /api/v1/notifications`
- `GET /history/releases`
- `GET /history/incidents`
- `GET /admin/scenarios` (requires `X-Scenario-Key`)
- `POST /admin/scenarios/{scenario_id}` (requires `X-Scenario-Key`)
- `POST /admin/scenarios/reset` (requires `X-Scenario-Key`)

## Controlled fault scenarios

Scenario toggles are explicitly gated by `X-Scenario-Key`. Set `SCENARIO_ADMIN_KEY` in `.env`. Never expose this local admin endpoint to an untrusted network.

Supported scenarios: `inventory_oversell`, `payment_timeout`, `database_exhaustion`, `notification_queue_lag`, `duplicate_retry`, `latency_regression`, `auth_config_error`.

Example:

```powershell
$headers = @{ "X-Scenario-Key" = "local-dev-only-change-me" }
$body = @{ enabled = $true } | ConvertTo-Json
Invoke-RestMethod -Method Post -Uri http://localhost:8100/admin/scenarios/payment_timeout -Headers $headers -ContentType "application/json" -Body $body
```

Reset all scenarios after a test:

```powershell
Invoke-RestMethod -Method Post -Uri http://localhost:8100/admin/scenarios/reset -Headers $headers
```

The failure behaviours are bounded simulations for testing only; they are not intended to reproduce every production infrastructure failure.

## Multi-process, multi-language system

`services/` contains the same commerce flow split into six separately running processes (no Docker, no Java):

| Service | Language | Port | Calls |
|---|---|---|---|
| gateway-service | Python (FastAPI) | 8200 | order, catalog |
| catalog-service | Python (FastAPI) | 8201 | – |
| inventory-service | Python (FastAPI) | 8202 | – |
| order-service | Python (FastAPI) | 8203 | catalog, inventory, payment, notification |
| payment-service | JavaScript (Node.js stdlib) | 8204 | – |
| notification-service | JavaScript (Node.js stdlib) | 8205 | – |

Every hop propagates W3C `traceparent` and, when `CHANGERADAR_OTLP_URL` is set (for example
`http://127.0.0.1:8000/api/v1/operations/otlp/v1/traces`), exports server and client spans with `peer.service`
so ChangeRadar can verify the Digital Twin topology at runtime.

```powershell
python run_services.py start      # needs Python and Node.js on PATH
python run_services.py status
Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8200/api/checkout -ContentType "application/json" -Body '{"user_id":"u-1","product_id":"sku-100","quantity":1}'
python run_services.py stop
```

### Real multi-language PR scenario

```powershell
python scripts/create_pr_scenario.py C:\work     # creates C:\work\changeradar-reference\reference-commerce
```

The git repository has `main` plus two PR branches that ChangeRadar's `local_git` provider reads as pull requests:

- `pr/101-payment-currency`: payment-service (JS) requires `currency`, order-service (Python) sends it, notification-service (JS) shows it — consistent cross-language change; checkout returns 200.
- `pr/102-payment-currency-provider-only`: only payment-service changes — order-service still omits `currency`; ChangeRadar reports a `caller_contract_gap` for `services/order/main.py`, and running the branch returns HTTP 400 `currency is required` from payment-service.

Push the repository to GitHub/GitLab and open the branches as PRs to repeat the validation through the hosted providers.

## Tests

```powershell
python -m pip install pytest
python -m pytest -q
```

`tests/test_multiprocess_system.py` starts the six processes from `main`, `pr/101…` and `pr/102…`, checks checkout results and the exported spans (skipped when Node.js is not installed).
