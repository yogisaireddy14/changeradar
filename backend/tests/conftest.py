"""Most tests exercise features in single-user mode; tests/test_phase12_security.py enables authentication itself."""
import os

os.environ.setdefault("AUTH_ENABLED", "false")
os.environ.setdefault("DASHBOARD_CACHE_SECONDS", "0")  # tests read fresh data after every write
os.environ.setdefault("AI_GUARDRAIL_MODEL_ENABLED", "false")  # tests opt in with mocked classifier
