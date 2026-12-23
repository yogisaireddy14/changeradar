// Shared runtime for Node reference services (Node standard library only).
// W3C traceparent continuation, OTLP/HTTP JSON span export (CHANGERADAR_OTLP_URL), fault switches.
"use strict";
const http = require("http");
const crypto = require("crypto");
const fs = require("fs");
const path = require("path");

const TOPOLOGY = JSON.parse(fs.readFileSync(path.join(__dirname, "..", "topology.json"), "utf8")).services;
const ADMIN_KEY = process.env.SCENARIO_ADMIN_KEY || "local-dev-only-change-me";
const faults = {};

function exportSpan(service, name, traceId, spanId, parentId, start, end, attrs, error) {
  const collectorBase = (process.env.OTEL_EXPORTER_OTLP_ENDPOINT || "").replace(/\/$/, "");
  const url = process.env.OTEL_EXPORTER_OTLP_TRACES_ENDPOINT || (collectorBase ? `${collectorBase}/v1/traces` : process.env.CHANGERADAR_OTLP_URL);
  if (!url) return;
  const resource = [{ key: "service.name", value: { stringValue: service } }];
  for (const [key, value] of [["service.namespace", process.env.TELEMETRY_NAMESPACE], ["deployment.environment.name", process.env.DEPLOYMENT_ENVIRONMENT]]) {
    if (value) resource.push({ key, value: { stringValue: value } });
  }
  if (process.env.CHANGERADAR_APPLICATION_ID) {
    resource.push({ key: "changeradar.application_id", value: { stringValue: process.env.CHANGERADAR_APPLICATION_ID } });
  }
  const span = {
    traceId, spanId, name, kind: 2, startTimeUnixNano: String(start), endTimeUnixNano: String(end),
    attributes: Object.entries(attrs).map(([key, v]) => ({ key, value: { stringValue: String(v) } })),
    status: { code: error ? 2 : 1 },
  };
  if (parentId) span.parentSpanId = parentId;
  const body = JSON.stringify({ resourceSpans: [{ resource: { attributes: resource }, scopeSpans: [{ spans: [span] }] }] });
  try {
    const headers = { "Content-Type": "application/json", "Content-Length": Buffer.byteLength(body) };
    if (!collectorBase && !process.env.OTEL_EXPORTER_OTLP_TRACES_ENDPOINT && process.env.CHANGERADAR_TOKEN) headers.Authorization = `Bearer ${process.env.CHANGERADAR_TOKEN}`;
    const req = http.request(url, { method: "POST", headers, timeout: 3000 });
    req.on("error", () => {});
    req.end(body);
  } catch (_) { /* telemetry never breaks the flow */ }
}

function nowNs() { return BigInt(Date.now()) * 1000000n; }

function readJson(req) {
  return new Promise((resolve) => {
    let raw = "";
    req.on("data", (c) => { raw += c; });
    req.on("end", () => { try { resolve(raw ? JSON.parse(raw) : {}); } catch (_) { resolve(null); } });
  });
}

function send(res, status, body) {
  const text = JSON.stringify(body);
  res.writeHead(status, { "Content-Type": "application/json" });
  res.end(text);
}

const METRICS = new Map();
const BUCKETS = [0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10];

function recordRequest(method, route, status, seconds) {
  const key = `${method}|${route}|${status}`;
  const row = METRICS.get(key) || { count: 0, sum: 0, buckets: BUCKETS.map(() => 0) };
  row.count += 1; row.sum += seconds;
  BUCKETS.forEach((b, i) => { if (seconds <= b) row.buckets[i] += 1; });
  METRICS.set(key, row);
}

function prometheusText(service) {
  const lines = ["# TYPE http_requests_total counter", "# TYPE http_request_duration_seconds histogram"];
  for (const [key, row] of METRICS) {
    const [method, route, status] = key.split("|");
    const labels = `service="${service}",method="${method}",route="${route}",status="${status}"`;
    lines.push(`http_requests_total{${labels}} ${row.count}`);
    BUCKETS.forEach((b, i) => lines.push(`http_request_duration_seconds_bucket{${labels},le="${b}"} ${row.buckets[i]}`));
    lines.push(`http_request_duration_seconds_bucket{${labels},le="+Inf"} ${row.count}`);
    lines.push(`http_request_duration_seconds_sum{${labels}} ${row.sum.toFixed(6)}`);
    lines.push(`http_request_duration_seconds_count{${labels}} ${row.count}`);
  }
  return lines.join("\n") + "\n";
}

function createService(service, routes) {
  const port = Number(process.env.PORT || TOPOLOGY[service].port);
  const server = http.createServer(async (req, res) => {
    const url = new URL(req.url, "http://localhost");
    if (req.method === "GET" && url.pathname === "/metrics") {
      res.writeHead(200, { "Content-Type": "text/plain; version=0.0.4" });
      return res.end(prometheusText(service));
    }
    if (req.method === "GET" && url.pathname === "/health") {
      return send(res, 200, { service, status: "UP", language: "javascript", pid: process.pid, faults });
    }
    if (req.method === "POST" && url.pathname.startsWith("/admin/faults/")) {
      if (req.headers["x-scenario-key"] !== ADMIN_KEY) return send(res, 401, { detail: "Invalid scenario key" });
      const name = url.pathname.split("/").pop();
      faults[name] = url.searchParams.get("enabled") !== "false";
      return send(res, 200, { service, fault: name, enabled: faults[name] });
    }
    const handler = routes[`${req.method} ${url.pathname}`];
    const tp = (req.headers.traceparent || "").split("-");
    const traceId = tp.length === 4 ? tp[1] : crypto.randomBytes(16).toString("hex");
    const parent = tp.length === 4 ? tp[2] : null;
    const spanId = crypto.randomBytes(8).toString("hex");
    const start = nowNs();
    let status = 404;
    if (!handler) {
      send(res, 404, { detail: "Not found" });
    } else {
      const body = await readJson(req);
      if (body === null) {
        status = 400;
        send(res, 400, { detail: "Invalid JSON" });
      } else {
        try {
          const [st, out] = await handler(body, faults);
          status = st;
          send(res, st, out);
        } catch (err) {
          status = 500;
          send(res, 500, { detail: String(err && err.message) });
        }
      }
    }
    recordRequest(req.method, url.pathname, status, Number(nowNs() - start) / 1e9);
    exportSpan(service, `${req.method} ${url.pathname}`, traceId, spanId, parent, start, nowNs(),
      { "http.method": req.method, "http.route": url.pathname, "http.status_code": status }, status >= 500);
  });
  server.listen(port, "127.0.0.1", () => console.log(`${service} listening on ${port}`));
  return server;
}

module.exports = { createService };
