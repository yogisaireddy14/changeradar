"""Read one application's Cosmos change feed into existing telemetry analysis."""
import asyncio
import hashlib
import logging
from dataclasses import dataclass

from app.core.config import settings
from app.core.tenancy import org_context, system_context
from app.db.session import SessionLocal
from app.models.application import Application
from app.models.cosmos_telemetry import CosmosTelemetryCheckpoint, CosmosTelemetryProcessed

logger = logging.getLogger("changeradar.cosmos_telemetry")


@dataclass
class _Request:
    payload: dict
    cosmos_item_id: str

    async def json(self):
        return self.payload


def _checkpoint_id():
    key = "|".join((settings.cosmos_endpoint, settings.cosmos_database,
                    settings.cosmos_container, settings.cosmos_application_id))
    return hashlib.sha256(key.encode()).hexdigest()


def _read_checkpoint():
    with SessionLocal() as db:
        row = db.get(CosmosTelemetryCheckpoint, _checkpoint_id())
        return row.continuation if row else None


def _save_checkpoint(token):
    if not token:
        return
    with SessionLocal.begin() as db:
        row = db.get(CosmosTelemetryCheckpoint, _checkpoint_id())
        if row:
            row.continuation = token
        else:
            db.add(CosmosTelemetryCheckpoint(id=_checkpoint_id(), continuation=token))


def _read_page(container, token):
    iterator = container.query_items_change_feed(
        partition_key=settings.cosmos_application_id, start_time="Beginning", max_item_count=10
    ).by_page(continuation_token=token)
    try:
        page = list(next(iterator))
    except StopIteration:
        page = []
    return page, iterator.continuation_token


async def process_item(item):
    from app.api.routes.operations import ingest_otlp_logs, ingest_otlp_metrics, ingest_otlp_traces, _otlp_attributes

    app_id = settings.cosmos_application_id
    kind = item.get("kind")
    routes = {"traces": (ingest_otlp_traces, "resourceSpans"),
              "logs": (ingest_otlp_logs, "resourceLogs"),
              "metrics": (ingest_otlp_metrics, "resourceMetrics")}
    item_id = item.get("id")
    payload = item.get("payload")
    if (item.get("schemaVersion") != 1 or item.get("applicationId") != app_id
            or item.get("partitionKey") != app_id or kind not in routes
            or not isinstance(item_id, str) or len(item_id) > 160 or not isinstance(payload, dict)):
        raise ValueError("Invalid Cosmos telemetry item")
    handler, resource_key = routes[kind]
    for resource in payload.get(resource_key, []):
        attrs = _otlp_attributes((resource.get("resource") or {}).get("attributes", []))
        if attrs.get("changeradar.application_id", app_id) != app_id:
            raise ValueError("Telemetry application attribute does not match its partition")
    marker = f"{app_id}:{item_id}"
    with SessionLocal() as db:
        if db.get(CosmosTelemetryProcessed, marker):
            return
        with system_context():
            app = db.get(Application, app_id)
        if not app:
            raise ValueError("Cosmos telemetry application is not registered in ChangeRadar")
        with org_context(app.organization_id):
            await handler(_Request(payload, marker), application_id=app_id, db=db)


async def run():
    from azure.cosmos import CosmosClient
    from azure.identity import ManagedIdentityCredential

    if not settings.cosmos_endpoint.startswith("https://") or not settings.cosmos_application_id:
        raise ValueError("Cosmos telemetry requires an HTTPS endpoint and application ID")
    while True:
        credential = None
        client = None
        try:
            credential = ManagedIdentityCredential(client_id=settings.cosmos_managed_identity_client_id or None)
            client = await asyncio.to_thread(CosmosClient, settings.cosmos_endpoint, credential=credential)
            container = client.get_database_client(settings.cosmos_database).get_container_client(settings.cosmos_container)
            while True:
                token = await asyncio.to_thread(_read_checkpoint)
                page, next_token = await asyncio.to_thread(_read_page, container, token)
                for item in page:
                    await process_item(item)
                await asyncio.to_thread(_save_checkpoint, next_token)
                delay = settings.cosmos_busy_poll_seconds if page else settings.cosmos_poll_seconds
                await asyncio.sleep(max(0.1, delay))
        except Exception as exc:
            # Do not log telemetry, endpoint responses or credentials. Keep the checkpoint on failure.
            logger.warning("Cosmos telemetry read failed (%s); will retry", type(exc).__name__)
        finally:
            if client:
                client.close()
            if credential:
                credential.close()
        await asyncio.sleep(max(1, settings.cosmos_poll_seconds))
