"""Concurrent load test of the main read paths (Phase 12 performance check).

    python scripts/load_test.py --api http://127.0.0.1:8000/api/v1 --token crk_... --application <id> --concurrency 16 --seconds 30
Prints throughput and p50/p95/p99 latency per endpoint and the error count. Uses an API token (scope api).
"""
import argparse
import statistics
import threading
import time

import httpx


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--api", required=True)
    p.add_argument("--token", required=True)
    p.add_argument("--application", required=True)
    p.add_argument("--concurrency", type=int, default=16)
    p.add_argument("--seconds", type=int, default=30)
    a = p.parse_args()
    paths = [f"/overview?application_id={a.application}", f"/observability/applications/{a.application}/overview?window_minutes=60",
             f"/incidents?application_id={a.application}", f"/operations/deployments?application_id={a.application}", "/applications",
             f"/discovery/applications/{a.application}/digital-twin"]
    results: dict[str, list[float]] = {x: [] for x in paths}
    errors: dict[str, int] = {x: 0 for x in paths}
    lock = threading.Lock()
    stop = time.time() + a.seconds


    def worker(i: int) -> None:
        with httpx.Client(base_url=a.api, headers={"Authorization": f"Bearer {a.token}"}, timeout=30) as c:
            n = i
            while time.time() < stop:
                path = paths[n % len(paths)]
                n += 1
                t = time.perf_counter()
                try:
                    ok = c.get(path).status_code == 200
                except Exception:
                    ok = False
                ms = (time.perf_counter() - t) * 1000
                with lock:
                    (results[path].append(ms) if ok else None)
                    errors[path] += 0 if ok else 1


    threads = [threading.Thread(target=worker, args=(i,)) for i in range(a.concurrency)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    total = sum(len(v) for v in results.values())
    print(f"concurrency={a.concurrency} duration={a.seconds}s requests={total} throughput={total / a.seconds:.1f} req/s errors={sum(errors.values())}")
    for path, vals in results.items():
        if vals:
            q = statistics.quantiles(vals, n=100)
            print(f"{path.split('?')[0]:58} n={len(vals):5} p50={q[49]:7.1f}ms p95={q[94]:7.1f}ms p99={q[98]:7.1f}ms errors={errors[path]}")


if __name__ == "__main__":
    main()
