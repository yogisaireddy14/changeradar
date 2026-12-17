"""Local SAP Gateway OData and Pega (DX API v2 + Deployment Manager) simulators for connector validation.

    python scripts/enterprise_simulators.py --sap-port 8790 --pega-port 8791
Credentials expected: SAP basic auth sapuser / sappass, Pega client cr-client / cr-secret.
They reproduce the documented response shapes only; passing against them is not proof of real SAP/Pega support.
"""
from __future__ import annotations

import argparse
import base64
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse

SAP_SERVICES = [
    {"ID": "ZSD_SALESORDER_SRV_0001", "TechnicalServiceName": "ZSD_SALESORDER_SRV", "Title": "Sales orders", "TechnicalServiceVersion": 1,
     "ServiceUrl": "/sap/opu/odata/sap/ZSD_SALESORDER_SRV"},
    {"ID": "ZMM_STOCK_SRV_0001", "TechnicalServiceName": "ZMM_STOCK_SRV", "Title": "Material stock", "TechnicalServiceVersion": 1,
     "ServiceUrl": "/sap/opu/odata/sap/ZMM_STOCK_SRV"},
]
METADATA = {"ZSD_SALESORDER_SRV": ["SalesOrderSet", "SalesOrderItemSet"], "ZMM_STOCK_SRV": ["StockSet", "PlantSet"]}
TRANSPORTS = [{"TransportId": "DEVK900123", "Description": "Add currency to sales order pricing", "Owner": "DEVELOPER1", "Status": "Released",
               "ObjectCount": 7, "ChangedOn": "2026-12-01T10:00:00"}]
PEGA_CASES = {"application": {"name": "CustomerService"}, "caseTypes": [{"ID": "CS-Work-Complaint", "name": "Complaint"},
                                                                        {"ID": "CS-Work-Refund", "name": "Refund request"}]}
PIPELINES = {"pipelines": [{"pipelineID": "P-1", "pipelineName": "CustomerService pipeline", "applicationName": "CustomerService"}]}
DEPLOYMENTS = {"deployments": [{"deploymentID": "D-41", "applicationVersion": "01.01.07", "status": "Resolved-Completed",
                                "currentStage": "Production", "startTime": "2026-12-02T09:00:00Z", "endTime": "2026-12-02T09:12:00Z",
                                "triggeredBy": "release.manager"}]}


def make_handler(kind):
    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _send(self, code, body, ctype="application/json"):
            data = body if isinstance(body, bytes) else json.dumps(body).encode()
            self.send_response(code); self.send_header("Content-Type", ctype); self.end_headers(); self.wfile.write(data)

        def _basic(self, expected):
            return self.headers.get("Authorization") == "Basic " + base64.b64encode(expected.encode()).decode()

        def do_GET(self):
            path = urlparse(self.path).path
            if kind == "sap":
                if not self._basic("sapuser:sappass"):
                    return self._send(401, {"error": "unauthorized"})
                if path.endswith("/ServiceCollection"):
                    return self._send(200, {"d": {"results": SAP_SERVICES}})
                if path.endswith("/$metadata"):
                    name = path.split("/")[-2]
                    sets = "".join(f'<EntitySet Name="{s}" EntityType="{name}.{s[:-3]}"/>' for s in METADATA.get(name, []))
                    xml = f'<?xml version="1.0"?><edmx:Edmx xmlns:edmx="http://schemas.microsoft.com/ado/2007/06/edmx"><edmx:DataServices><Schema><EntityContainer>{sets}</EntityContainer></Schema></edmx:DataServices></edmx:Edmx>'
                    return self._send(200, xml.encode(), "application/xml")
                if path.endswith("/Transports"):
                    return self._send(200, {"d": {"results": TRANSPORTS}})
                return self._send(404, {"error": "not found"})
            if self.headers.get("Authorization") != "Bearer pega-token":
                return self._send(401, {"error": "unauthorized"})
            if path == "/api/application/v2/casetypes":
                return self._send(200, PEGA_CASES)
            if path == "/PRRestService/DeploymentManager/v1/pipelines":
                return self._send(200, PIPELINES)
            if path.endswith("/deployments"):
                return self._send(200, DEPLOYMENTS)
            return self._send(404, {"error": "not found"})

        def do_POST(self):
            if kind == "pega" and urlparse(self.path).path == "/PRRestService/oauth2/v1/token":
                if not self._basic("cr-client:cr-secret"):
                    return self._send(401, {"error": "invalid_client"})
                return self._send(200, {"access_token": "pega-token", "token_type": "bearer", "expires_in": 3600})
            return self._send(404, {"error": "not found"})
    return H


def serve(sap_port: int, pega_port: int, host: str = "127.0.0.1"):
    servers = [ThreadingHTTPServer((host, sap_port), make_handler("sap")), ThreadingHTTPServer((host, pega_port), make_handler("pega"))]
    for s in servers:
        threading.Thread(target=s.serve_forever, daemon=True).start()
    return servers


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--sap-port", type=int, default=8790)
    ap.add_argument("--pega-port", type=int, default=8791)
    a = ap.parse_args()
    serve(a.sap_port, a.pega_port)
    print(f"SAP simulator http://127.0.0.1:{a.sap_port}  Pega simulator http://127.0.0.1:{a.pega_port}")
    threading.Event().wait()
