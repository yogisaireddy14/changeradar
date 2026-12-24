"""Read-only Grafana Cloud credentials check. Never prints tokens or response bodies."""
import sys
import argparse
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import httpx
from app.services.grafana_cloud import CloudReader


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--namespace")
    args = parser.parse_args()
    failed = False
    with httpx.Client(timeout=20, follow_redirects=False) as client:
        reader = CloudReader(client)
        for name, path, params in [
            ("prometheus", "/api/v1/query", {"query": "vector(1)"}),
            ("loki", "/loki/api/v1/labels", {}),
            ("tempo", "/api/search", {"q": '{ resource.service.name != "" }', "limit": 1}),
        ]:
            try:
                reader.get(name, path, params)
                print(f"{name}: authenticated query succeeded")
            except httpx.HTTPStatusError as exc:
                failed = True
                print(f"{name}: HTTP {exc.response.status_code}")
            except Exception as exc:
                failed = True
                print(f"{name}: {type(exc).__name__}")
        if args.namespace:
            end = datetime.now(timezone.utc).replace(second=0, microsecond=0)
            result = reader.get("prometheus", "/api/v1/query_range", {"query": f'{{service_namespace={json.dumps(args.namespace)},deployment_environment_name="local"}}',
                                "start": (end - timedelta(hours=1)).timestamp(), "end": end.timestamp(), "step": 60})
            print("Metric response schema:", list(result.keys()), list(result.get("data", {}).keys()))
            for series in result.get("data", {}).get("result", []):
                print("Metric series:", series.get("metric", {}).get("__name__"), "fields:", list(series.keys()))
            try:
                traces = reader.traces({"namespace": args.namespace, "environment": "local"}, end - timedelta(hours=1), end)
                print("Normalized trace spans:", len(traces))
            except Exception as exc:
                print("Trace normalization:", type(exc).__name__, str(exc) if isinstance(exc, ValueError) else "query failed")
    return int(failed)


if __name__ == "__main__":
    raise SystemExit(main())
