import sys
import types

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.db.base import Base
from app.models.application import Application
from app.models.digital_twin import Component, DiscoveredAPI, DiscoveredDataAsset, DiscoveryRun
from app.services import discovery_service


def make_session():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine)()


def test_extracts_fastapi_routes_and_database_tables():
    routes = discovery_service._extract_apis(
        "app.py", '@router.get("/orders")\ndef list_orders(): pass\n@app.post("/orders")\ndef create_order(): pass'
    )
    assets = discovery_service._extract_assets("models.py", '__tablename__ = "orders"\nCREATE TABLE payments (id INT);')
    assert ("GET", "/orders", "FastAPI") in routes
    assert ("POST", "/orders", "FastAPI") in routes
    assert ("table", "orders") in assets
    assert ("table", "payments") in assets
    assert ("database_or_cache_engine", "PostgreSQL") in discovery_service._extract_assets("settings.py", "DATABASE_URL=postgresql://user:pass@localhost/db")


def test_discovers_repository_components_apis_data_and_syncs_networkx(monkeypatch):
    db = make_session()
    app = Application(name="Commerce", slug="commerce", technology="Unknown", environment="Test", criticality="High", owner="Platform")
    db.add(app); db.commit(); db.refresh(app)
    paths = [
        "services/order-service/app.py",
        "services/payment-service/app.py",
        "services/order-service/models.py",
        ".github/workflows/ci.yml",
        "requirements.txt",
    ]
    contents = {
        "services/order-service/app.py": 'from fastapi import APIRouter\nrouter = APIRouter()\n@router.post("/orders")\ndef create_order():\n    call_payment_service()\n',
        "services/payment-service/app.py": 'from fastapi import APIRouter\n@router.post("/payments")\ndef pay(): pass',
        "services/order-service/models.py": '__tablename__ = "orders"',
        ".github/workflows/ci.yml": "name: CI\non: push",
        "requirements.txt": "fastapi==0.115.0",
    }
    graph_state = {"nodes": [], "edges": []}
    fake_graph = types.ModuleType("app.services.dependency_graph")

    def sync_application_graph(application_id, repository, nodes, edges):
        graph_state["nodes"] = [
            {"id": n["component_id"], "name": n["name"], "type": n["component_type"],
             "technology": n["technology"], "path": n["path"], "confidence": n["confidence"],
             "discovery_method": n["discovery_method"]}
            for n in nodes
        ]
        graph_state["edges"] = [
            {"id": f'{e["source_component_id"]}:{e["target_component_id"]}',
             "source": e["source_component_id"], "target": e["target_component_id"],
             "label": e["relationship_type"], "evidence": e["evidence"],
             "confidence": e["confidence"], "discovery_method": e["discovery_method"]}
            for e in edges
        ]
        return {"nodes": len(nodes), "edges": len(edges)}

    fake_graph.sync_application_graph = sync_application_graph
    fake_graph.get_application_graph = lambda application_id: graph_state
    monkeypatch.setitem(sys.modules, "app.services.dependency_graph", fake_graph)
    monkeypatch.setattr(discovery_service, "_get_repository_snapshot", lambda *args, **kwargs: ("main", paths, contents, []))

    run = discovery_service.discover_repository(db, application_id=app.id, provider="github", repository="acme/commerce", base_url="https://api.github.com")
    assert run.files_scanned == len(contents)
    assert run.components_discovered >= 3
    assert run.apis_discovered >= 2
    assert run.data_assets_discovered >= 2
    twin = discovery_service.build_digital_twin(db, app.id)
    assert any(node["name"] == "Order Service" for node in twin["nodes"])
    assert any(api["path"] == "/orders" for api in twin["apis"])
    assert any(asset["asset_type"] == "workflow" for asset in twin["data_assets"])
    assert graph_state["nodes"]
    db.close()


def test_shared_config_file_links_to_services_that_reference_it(tmp_path, monkeypatch):
    from app.services.dependency_graph import get_application_graph, get_blast_radius
    from app.services.ownership import owner
    from app.core.config import settings

    db = make_session()
    app = Application(name="Commerce", slug="commerce", technology="Unknown", environment="Test", criticality="High", owner="Platform")
    db.add(app); db.commit(); db.refresh(app)
    paths = [
        "services/notification-service/server.js",
        "services/order-service/server.js",
        "shared/config/customer-contact.properties",
    ]
    contents = {
        "services/notification-service/server.js": (
            "const fs = require('fs');\n"
            "fs.readFileSync(__dirname + '/../../shared/config/customer-contact.properties', 'utf8');\n"
            "contact['customer.contact.email'];\n"
        ),
        "services/order-service/server.js": "module.exports = {};\n",
        "shared/config/customer-contact.properties": "customer.contact.email=email\n",
    }
    monkeypatch.setattr(settings, "graph_database_path", str(tmp_path / "graph.sqlite3"))
    monkeypatch.setattr(discovery_service, "_get_repository_snapshot", lambda *a, **k: ("main", paths, contents, []))

    run = discovery_service.discover_repository(
        db, application_id=app.id, provider="github", repository="acme/commerce", base_url="https://api.github.com"
    )
    components = list(db.query(Component).filter_by(application_id=app.id).all())
    shared = next(component for component in components if component.path == "shared")
    notification = next(component for component in components if component.path == "services/notification-service")
    order = next(component for component in components if component.path == "services/order-service")
    graph = get_application_graph(app.id)
    blast = get_blast_radius(app.id, [shared.id])

    assert owner("shared/config/customer-contact.properties", components).id == shared.id
    assert run.dependencies_discovered == 1
    assert any(edge["source"] == notification.id and edge["target"] == shared.id
               and edge["discovery_method"] == "shared_file_reference" for edge in graph["edges"])
    assert {component["component_id"] for component in blast["components"]} == {notification.id}
    assert order.id not in {component["component_id"] for component in blast["components"]}
    db.close()


def test_file_selection_is_bounded_and_prefers_manifests(monkeypatch):
    from app.core.config import settings
    monkeypatch.setattr(settings, "discovery_max_files", 50)
    paths = [f"src/file_{i}.py" for i in range(100)] + ["package.json", "README.md", "services/a/service.json", "contracts/events/catalog.json"]
    selected = discovery_service._select_files(paths)
    assert len(selected) == 50
    assert {"package.json", "services/a/service.json", "contracts/events/catalog.json"} <= set(selected)


def test_discovers_root_level_maven_services_and_documented_architecture_edges():
    from types import SimpleNamespace

    module_names = [
        "api-gateway", "identity-service", "customer-service", "catalog-service",
        "pricing-service", "cart-service", "order-service", "inventory-service",
        "payment-service", "shipping-service", "notification-service",
        "promotion-service", "review-service", "recommendation-service",
        "search-service", "returns-service",
    ]
    module_xml = "<project><modules>" + "".join(
        f"<module>{name}</module>" for name in module_names
    ) + "</modules></project>"
    paths = ["pom.xml", "README.md"]
    contents = {"pom.xml": module_xml, "README.md": """
API Gateway -> Identity, Customer, Catalog, Cart, Order, Search
Identity -> Customer
Customer -> Order, Cart, Review, Returns, Notification
Cart -> Customer, Catalog, Pricing, Promotion, Inventory
Order -> Customer, Cart, Pricing, Promotion, Inventory, Payment, Shipping, Notification
Pricing -> Catalog, Promotion
Inventory -> Catalog, Order, Returns
Payment -> Order, Customer, Returns
Shipping -> Order, Customer, Notification
Notification -> Customer
Promotion -> Pricing, Customer
Review -> Customer, Catalog
Recommendation -> Customer, Catalog, Review
Search -> Catalog, Pricing, Review
Returns -> Order, Payment, Inventory, Notification
"""}
    for name in module_names:
        paths.extend([f"{name}/pom.xml", f"{name}/src/main/java/App.java"])
        contents[f"{name}/pom.xml"] = "<project/>"
        contents[f"{name}/src/main/java/App.java"] = "@SpringBootApplication class App {}"

    specs = discovery_service._component_specs(paths, contents, "Java / Spring Boot")
    services = [spec for spec in specs if spec["type"] == "service"]
    assert len(services) == 16
    assert {spec["path"] for spec in services} == set(module_names)

    components = [
        SimpleNamespace(
            id=spec["key"],
            name=spec["name"],
            component_type=spec["type"],
            path=spec["path"],
        )
        for spec in specs
    ]
    edges = discovery_service._extract_documented_dependencies(contents, components)
    assert len(edges) == 51
    assert all(edge["discovery_method"] == "documented_architecture" for edge in edges)
    assert any(
        edge["source_component_id"] == "order-service"
        and edge["target_component_id"] == "payment-service"
        for edge in edges
    )
