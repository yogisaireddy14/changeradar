import re


def calculate_change_risk(
    title: str,
    description: str,
    change_type: str,
    criticality: str,
    changed_files: list[dict] | None = None,
) -> tuple[int, str]:
    """Return a transparent risk index, not a production-failure probability."""
    text = f"{title} {description} {change_type}".lower()
    score = 18

    indicators = {
        "database": 12, "migration": 12, "schema": 8, "authentication": 18,
        "authorization": 18, "payment": 18, "production": 10, "security": 18,
        "breaking": 20, "dependency": 8, "infrastructure": 12, "config": 8,
        "cache": 7, "queue": 7, "api": 8, "business logic": 8,
        "validation": 6, "rollback": -4,
        "unit test": -5, "feature flag": -4,
    }
    for keyword, weight in indicators.items():
        if keyword in text:
            score += weight

    files = changed_files or []
    critical_path = False
    if files:
        paths = [str(item.get("path") or item.get("filename") or "").lower() for item in files]
        critical_path = any(
            any(marker in path for marker in ("payment", "auth", "security", "permission"))
            for path in paths
        )
        source_text = " ".join(
            f"{path} {item.get('patch') or ''} {item.get('head_source_excerpt') or ''}"
            for item, path in zip(files, paths)
        ).lower()
        total_changed_lines = sum(
            max(0, int(item.get("additions", 0))) + max(0, int(item.get("deletions", 0)))
            for item in files
        )
        if total_changed_lines >= 300:
            score += 10
        elif total_changed_lines >= 100:
            score += 6
        elif total_changed_lines >= 30:
            score += 3

        if any(any(marker in path for marker in ("controller", "/api/", "/routes/", "openapi", "graphql")) for path in paths):
            score += 8
        if any(any(marker in path for marker in ("migration", "schema", "entity", "model")) for path in paths):
            score += 12
        if critical_path:
            score += 12
        if re.search(r"\b(restclient|webclient|feignclient|httpx|axios|grpc)\b|\brequests\.(get|post)|\bfetch\s*\(", source_text):
            score += 10

        non_test_paths = [
            path for path in paths
            if not any(marker in path for marker in ("/test/", "/tests/", ".test.", ".spec.", ".md"))
        ]
        if not non_test_paths:
            score -= 8

    criticality_weights = {"low": 0, "medium": 7, "high": 14, "critical": 20}
    score += criticality_weights.get(criticality.lower(), 7)
    score = max(0, min(100, score))

    if score < 30:
        level = "Low"
    elif score < 50:
        level = "Moderate"
    elif score < 75 or not (critical_path or criticality.lower() == "critical"):
        level = "High"
    else:
        level = "Critical"
    return score, level


def explain_change_risk(
    title: str,
    description: str,
    change_type: str,
    criticality: str,
    changed_files: list[dict] | None = None,
) -> list[str]:
    """Describe observed heuristic inputs so the index is reviewable."""
    text = f"{title} {description} {change_type}".lower()
    factors = ["Baseline index is 18; this is not a probability of production failure."]
    terms = [
        "database", "migration", "schema", "authentication", "authorization",
        "payment", "production", "security", "breaking", "dependency",
        "infrastructure", "config", "cache", "queue", "api", "business logic",
        "validation",
    ]
    matches = [term for term in terms if term in text]
    if matches:
        factors.append("Change text indicators: " + ", ".join(matches) + ".")

    files = changed_files or []
    if files:
        paths = [str(item.get("path") or item.get("filename") or "").lower() for item in files]
        total_lines = sum(
            max(0, int(item.get("additions", 0))) + max(0, int(item.get("deletions", 0)))
            for item in files
        )
        factors.append(f"Provider-reported diff scope: {len(files)} files and {total_lines} changed lines.")
        if any(any(term in path for term in ("controller", "/api/", "/routes/", "openapi", "graphql")) for path in paths):
            factors.append("A changed path identifies an API/controller surface.")
        if any(any(term in path for term in ("migration", "schema", "entity", "model")) for path in paths):
            factors.append("A changed path identifies persisted data or schema code.")
        if any(any(term in path for term in ("payment", "auth", "security", "permission")) for path in paths):
            factors.append("A changed path identifies payment or security-sensitive code.")
        source_text = " ".join(
            f"{item.get('patch') or ''} {item.get('head_source_excerpt') or ''}"
            for item in files
        ).lower()
        if re.search(r"\b(restclient|webclient|feignclient|httpx|axios|grpc)\b|\brequests\.(get|post)|\bfetch\s*\(", source_text):
            factors.append("The supplied patch/source contains an inter-service or outbound HTTP client marker.")
        if all(any(term in path for term in ("/test/", "/tests/", ".test.", ".spec.", ".md")) for path in paths):
            factors.append("All changed paths are tests or documentation.")
    factors.append(f"Application criticality input: {criticality}.")
    return factors
