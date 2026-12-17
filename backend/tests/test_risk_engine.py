from app.services.risk_engine import calculate_change_risk, explain_change_risk


def test_documentation_change_is_low_risk():
    score, level = calculate_change_risk(
        "Documentation update", "Update README links", "Pull Request", "Medium",
        [{"path": "README.md", "additions": 10, "deletions": 2}],
    )
    assert score < 30
    assert level == "Low"


def test_business_logic_change_is_moderate_risk():
    score, level = calculate_change_risk(
        "Update checkout business logic", "Change checkout business logic validation",
        "Pull Request", "Medium",
        [{"path": "src/CheckoutService.java", "additions": 40, "deletions": 10}],
    )
    assert 30 <= score < 50
    assert level == "Moderate"


def test_database_schema_migration_is_high_risk():
    score, level = calculate_change_risk(
        "Database schema migration", "Add account table migration schema",
        "Pull Request", "High",
        [{"path": "db/migration/V2.sql", "additions": 180, "deletions": 5}],
    )
    assert 50 <= score < 90
    assert level == "High"


def test_breaking_api_change_is_high_risk():
    score, level = calculate_change_risk(
        "Breaking API contract", "Breaking API response contract",
        "Pull Request", "High",
        [{"path": "src/api/OrdersController.java", "additions": 60, "deletions": 25}],
    )
    assert 50 <= score < 90
    assert level == "High"


def test_critical_payment_change_is_critical_and_explained():
    changed_files = [{
        "path": "payment-service/PaymentsController.java",
        "additions": 140,
        "deletions": 50,
        "head_source_excerpt": "RestClient authorize",
    }]
    score, level = calculate_change_risk(
        "Critical payment flow change", "Update payment authorization",
        "Pull Request", "Critical", changed_files,
    )
    reasons = explain_change_risk(
        "Critical payment flow change", "Update payment authorization",
        "Pull Request", "Critical", changed_files,
    )
    assert score >= 90
    assert level == "Critical"
    assert any("payment or security-sensitive" in reason for reason in reasons)
    assert any("outbound HTTP" in reason for reason in reasons)
