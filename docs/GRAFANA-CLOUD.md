# Grafana Cloud telemetry

Application SDKs/sidecars → OpenTelemetry Collector → Grafana Cloud Metrics/Loki/Tempo → ChangeRadar.

Configure read-only credentials using `backend/grafana-cloud.env.example`. Put real values in the service
environment or gitignored `backend/.env.grafana`; preserve existing backend settings and database files.
No new backend dependency or schema migration is required for this connector.

Restart the backend, then run `python backend/scripts/check_grafana_cloud.py` from the repository root.
The check makes authenticated read requests without printing credentials or response bodies.
In Integrations → Observability, add a Grafana Cloud source to the intended application using the exact
resource `service.namespace` and `deployment.environment.name` (legacy `deployment.environment` also works
for traces/logs). For example, namespace `omnicommerce` and environment `production`. Local and Azure
application IDs are independent: locate the existing Azure application before configuring its source.
Changing source filters must not overwrite, migrate or delete historical application data.

Every service keeps its own `service.name`. Copy namespace, environment and service name into metric
data-point attributes in the collector, or configure the equivalent Grafana Cloud resource-label promotion.
The companion OmniCommerce collector config performs this transformation. All URLs are ordinary HTTPS
URLs without escaped colons/trailing backslashes. Credentials are backend-only and never stored in source config.

Background pulls use `GRAFANA_SYNC_SECONDS` (60 by default; 0 disables). Manual Pull now also imports evidence.
Overlapping pulls deduplicate spans/logs/evaluated metric samples. The existing health, trace, deployment
and incident views consume the imported evidence. PromQL scalar metrics and native-histogram count/sum
are supported; the original histogram is retained in attributes. Existing metric display caps remain.

Use one backend import worker: the current serialization is process-local. Loki/Tempo caps fail the affected
product's import instead of presenting a capped sample as a complete window. For busy sources, use a smaller
manual window. Distributed/high-volume imports need a shared lock, database uniqueness and adaptive paging.
Trace-derived request counts require unsampled traces; sampled traces are not full request-volume evidence.

## Azure rollout and rollback

1. Record current Git SHA, service commands, environment-file paths and application/source IDs. Back up the
   production database with its native backup mechanism, and preserve runtime data, environment and build artifacts.
2. Prepare the release in a separate checkout/build directory. Run backend tests, frontend lint/types/build
   and Grafana read checks before modifying the active deployment. Preserve existing source-control/quality fixes.
3. Deploy ChangeRadar's reader first. Configure the production source with the exact Azure namespace/environment;
   use the intended existing application, not a separate local-test application. Verify HTTPS health and login.
4. Validate the OmniCommerce collector and credentials before replacing the existing bridge. Preserve business
   processes and deployment-agent settings. Refresh sidecars gradually with upstream and proxy health checks.
5. Generate finite real requests. Verify all expected services, recent span timestamps, metrics and successful
   source status in that same Azure application's authenticated overview. Allow time for cloud indexing.
6. If health or readback fails, restore the prior release/environment/telemetry processes using the recorded
   revision and backups. Do not overwrite production databases with local databases or leave both direct OTLP
   and Grafana feeds enabled for one application; that would count the same traffic twice.

An SSH connection and passing local tests alone do not establish Azure deployment success. Record deployed
SHAs and actual health/telemetry checks before marking a rollout complete. A brief proxy restart may interrupt
requests; schedule a cutover appropriately. This procedure reduces risk but does not guarantee zero failures.
