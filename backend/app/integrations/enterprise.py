"""Enterprise connectors (Phase 12): SAP (OData) and Pega (DX API v2 + Deployment Manager).

Read-only. Credentials come from environment variables, never from the request body:
  SAP : SAP_USERNAME / SAP_PASSWORD (basic auth), optional SAP_CLIENT (sap-client query parameter)
  Pega: PEGA_CLIENT_ID / PEGA_CLIENT_SECRET (OAuth 2.0 client credentials at {base}/PRRestService/oauth2/v1/token)

What ChangeRadar imports:
  SAP : OData services from the Gateway catalog (/sap/opu/odata/IWFND/CATALOGSERVICE;v=2/ServiceCollection) become
        Digital Twin components; each service's $metadata entity sets become its API surface; transport requests
        from a configurable OData entity set (default ZCR_TRANSPORTS_SRV/Transports) are returned as changes.
  Pega: case types (DX API /api/application/v2/casetypes) become components; Deployment Manager pipeline deployments
        (/PRRestService/DeploymentManager/v1/pipelines/{id}/deployments) become ChangeRadar deployment records.

Validation status: exercised against the local simulators in scripts/enterprise_simulators.py, which implement the
documented response shapes. They have NOT been validated against a real SAP or Pega system.
"""
from __future__ import annotations

import os
import re
import xml.etree.ElementTree as ET

import httpx

from app.core.config import settings


class ConnectorError(RuntimeError):
    pass


def _client(**kw) -> httpx.Client:
    return httpx.Client(timeout=settings.observability_http_timeout_seconds, verify=settings.source_control_verify_tls, **kw)


class SapODataConnector:
    provider = "sap_odata"

    def __init__(self, base_url: str, transports_path: str = "/sap/opu/odata/sap/ZCR_TRANSPORTS_SRV/Transports"):
        self.base = base_url.rstrip("/")
        self.transports_path = transports_path
        user, pwd = os.getenv("SAP_USERNAME"), os.getenv("SAP_PASSWORD")
        self.auth = (user, pwd) if user and pwd else None
        self.params = {"sap-client": os.getenv("SAP_CLIENT")} if os.getenv("SAP_CLIENT") else {}

    def _get(self, path: str, json_format: bool = True):
        params = dict(self.params)
        if json_format:
            params["$format"] = "json"
        with _client(auth=self.auth) as c:
            r = c.get(self.base + path, params=params)
        if r.status_code == 401:
            raise ConnectorError("SAP rejected the credentials (set SAP_USERNAME/SAP_PASSWORD).")
        r.raise_for_status()
        return r.json() if json_format else r.text

    def test(self) -> dict:
        services = self.services()
        return {"connected": True, "services": len(services)}

    def services(self) -> list[dict]:
        data = self._get("/sap/opu/odata/IWFND/CATALOGSERVICE;v=2/ServiceCollection")
        rows = data.get("d", {}).get("results", [])
        return [{"id": r.get("ID"), "name": r.get("TechnicalServiceName") or r.get("Title"), "title": r.get("Title"),
                 "version": r.get("TechnicalServiceVersion"), "url": r.get("ServiceUrl")} for r in rows]

    def entity_sets(self, service_url: str) -> list[str]:
        path = re.sub(r"^https?://[^/]+", "", service_url).rstrip("/") + "/$metadata"
        xml = self._get(path, json_format=False)
        root = ET.fromstring(xml)
        return sorted({el.get("Name") for el in root.iter() if el.tag.endswith("EntitySet") and el.get("Name")})

    def transports(self, top: int = 50) -> list[dict]:
        data = self._get(f"{self.transports_path}?$top={top}&$orderby=ChangedOn desc")
        return [{"id": r.get("TransportId"), "description": r.get("Description"), "owner": r.get("Owner"), "status": r.get("Status"),
                 "objects": r.get("ObjectCount"), "changed_on": r.get("ChangedOn")} for r in data.get("d", {}).get("results", [])]

    def inventory(self) -> dict:
        services = self.services()
        for s in services:
            try:
                s["entity_sets"] = self.entity_sets(s["url"]) if s.get("url") else []
            except Exception as exc:
                s["entity_sets"], s["error"] = [], type(exc).__name__
        try:
            transports = self.transports()
        except Exception as exc:
            transports = [{"error": f"Transport entity set not available: {type(exc).__name__}"}]
        return {"components": [{"external_key": f"sap:{s['name']}", "name": s["name"], "component_type": "sap_odata_service",
                                "technology": "SAP Gateway OData", "metadata": s} for s in services],
                "changes": transports, "deployments": []}


class PegaConnector:
    provider = "pega_dx"

    def __init__(self, base_url: str, application: str | None = None):
        self.base = base_url.rstrip("/")
        self.application = application
        self._token = None

    def _headers(self) -> dict:
        if self._token is None:
            cid, secret = os.getenv("PEGA_CLIENT_ID"), os.getenv("PEGA_CLIENT_SECRET")
            if not cid or not secret:
                raise ConnectorError("Set PEGA_CLIENT_ID and PEGA_CLIENT_SECRET for Pega OAuth 2.0 client credentials.")
            with _client() as c:
                r = c.post(self.base + "/PRRestService/oauth2/v1/token", data={"grant_type": "client_credentials"}, auth=(cid, secret))
            if r.status_code in (400, 401):
                raise ConnectorError("Pega rejected the OAuth client credentials.")
            r.raise_for_status()
            self._token = r.json()["access_token"]
        return {"Authorization": f"Bearer {self._token}"}

    def _get(self, path: str) -> dict:
        with _client() as c:
            r = c.get(self.base + path, headers=self._headers())
        r.raise_for_status()
        return r.json()

    def test(self) -> dict:
        return {"connected": True, "case_types": len(self.case_types())}

    def case_types(self) -> list[dict]:
        data = self._get("/api/application/v2/casetypes")
        return [{"id": c.get("ID"), "name": c.get("name"), "application": data.get("application", {}).get("name") if isinstance(data.get("application"), dict) else None}
                for c in data.get("caseTypes", [])]

    def deployments(self) -> list[dict]:
        out = []
        for p in self._get("/PRRestService/DeploymentManager/v1/pipelines").get("pipelines", []):
            if self.application and p.get("applicationName") != self.application:
                continue
            for d in self._get(f"/PRRestService/DeploymentManager/v1/pipelines/{p['pipelineID']}/deployments").get("deployments", []):
                out.append({"id": d.get("deploymentID"), "pipeline": p.get("pipelineName"), "application": p.get("applicationName"),
                            "version": d.get("applicationVersion") or d.get("deploymentID"), "status": d.get("status"),
                            "environment": d.get("currentStage") or d.get("stage") or "unknown", "started_at": d.get("startTime"),
                            "finished_at": d.get("endTime"), "by": d.get("triggeredBy")})
        return out

    def inventory(self) -> dict:
        types = self.case_types()
        return {"components": [{"external_key": f"pega:{t['id']}", "name": t["name"], "component_type": "pega_case_type",
                                "technology": "Pega Platform", "metadata": t} for t in types],
                "changes": [], "deployments": self.deployments()}


def connector_for(kind: str, base_url: str, options: dict | None = None):
    options = options or {}
    if kind == "sap_odata":
        return SapODataConnector(base_url, options.get("transports_path") or "/sap/opu/odata/sap/ZCR_TRANSPORTS_SRV/Transports")
    if kind == "pega_dx":
        return PegaConnector(base_url, options.get("application"))
    raise ValueError("Unsupported enterprise connector. Use sap_odata or pega_dx.")
