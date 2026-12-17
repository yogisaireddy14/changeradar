from app.services.anomaly_detection import robust_anomaly
from app.services.code_structure import extract_structure


def test_robust_anomaly_detects_spike_after_constant_baseline():
    result = robust_anomaly([100.0] * 10, 180.0, threshold=3.5, min_samples=8)
    assert result["anomalous"] is True
    assert result["method"] == "constant_baseline_deviation"


def test_robust_anomaly_does_not_flag_value_near_median():
    result = robust_anomaly([98, 99, 100, 100, 101, 101, 102, 100], 101, min_samples=8)
    assert result["anomalous"] is False


def test_java_structure_extracts_symbols_imports_and_call_candidates():
    source = """import java.util.List;
public class OrderService {
    public void createOrder() { paymentClient.charge(); }
}
"""
    result = extract_structure("services/orders/OrderService.java", source)
    assert any(item["name"] == "OrderService" for item in result["symbols"])
    assert any("java.util.List" in item for item in result["imports"])
    assert any(item["name"] == "charge" for item in result["calls"])
    assert result["resolution_status"] == "unresolved_candidates"


def test_python_structure_records_call_sites():
    result = extract_structure("src/orders.py", "def create():\n    payment.charge()\n")
    assert any(item["name"] == "charge" for item in result["calls"])
    assert result["analysis_kind"] == "python_ast"
