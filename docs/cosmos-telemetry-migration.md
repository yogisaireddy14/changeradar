# Cosmos telemetry integration: implementation notes

The direct OmniCommerce OTLP bridge sends traces, logs, and metrics to ChangeRadar. The opt-in Cosmos bridge and consumer in this branch target the existing `changeradar-telemetry/telemetry` NoSQL container, partitioned by `/partitionKey` with a seven-day default TTL. They require an end-to-end Azure validation before production deployment.

## Reader configuration

After installing the updated backend dependencies, set the following on the ChangeRadar VM. The application ID must match the OmniCommerce writer's `CHANGERADAR_APP_ID` and an existing ChangeRadar application. Use the actual Cosmos endpoint for your account.

```dotenv
COSMOS_TELEMETRY_ENABLED=true
COSMOS_ENDPOINT=https://<account>.documents.azure.com/
COSMOS_DATABASE=changeradar-telemetry
COSMOS_CONTAINER=telemetry
COSMOS_APPLICATION_ID=<application-id>
COSMOS_POLL_SECONDS=10
COSMOS_BUSY_POLL_SECONDS=1
# Only for a user-assigned managed identity:
# COSMOS_MANAGED_IDENTITY_CLIENT_ID=<client-id>
```

The VM managed identity requires Cosmos data-plane access to read container metadata and the change feed. The consumer reads one logical application partition, with one backend process; multiple readers sharing this checkpoint are not supported. It stores continuation tokens and processed-item markers in ChangeRadar's application database. Back up that database along with the application data. The raw Cosmos TTL does not delete the derived telemetry stored in SQLite.

This implementation paces pages but still writes every supported derived signal to SQLite. It has not been load-tested against the previous locking incident. For OTLP histograms it derives count and sum metrics; bucket details remain only in the raw Cosmos payload. The source bridge has no durable local queue, so delivery through long outages is not guaranteed. Do not resume production telemetry until these limitations, access, recovery, and throughput have been tested.

## Remaining production validation

* Test the managed identities, firewall, retry behavior, continuation tokens, and RBAC against the actual Azure resources. No Azure end-to-end test has been performed yet.
* Exercise restarts and outages after partial writes and during processing, verify trace IDs and item counts, and check that seven-day expiration and consumer lag are monitored.
* Measure Cosmos request units and SQLite write contention with representative traffic. Cosmos does not remove SQLite writes: dashboard queries, anomaly detection, and incident correlation currently use SQLite. Production may require a transactional database or moving those analyses to another store.
* Assess throughput distribution for the single application partition and introduce a durable source queue if telemetry must survive extended connectivity failures. Avoid storing secrets or unnecessary sensitive attributes in telemetry.

## Deployment constraints

ChangeRadar's existing GitHub workflow runs CI; it does not deploy the VM. The OmniCommerce release workflow does not automatically restart its telemetry collector for collector-only changes. Both VM processes therefore need an explicit rollout after code is reviewed, merged, and tested. Keep the current telemetry pause until the replacement path is ready.

Azure documentation: [Cosmos DB limits](https://learn.microsoft.com/en-us/azure/cosmos-db/concepts-limits), [change feed pull model](https://learn.microsoft.com/en-us/azure/cosmos-db/change-feed-pull-model), and [time to live](https://learn.microsoft.com/en-us/azure/cosmos-db/time-to-live).
