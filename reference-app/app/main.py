import os, sqlite3, time
from pathlib import Path
from contextlib import asynccontextmanager, contextmanager
from typing import Optional
from fastapi import FastAPI, Header, HTTPException, Request
from pydantic import BaseModel, Field
from dotenv import load_dotenv

load_dotenv()
APP_DIR = Path(__file__).resolve().parent.parent
DB_PATH = Path(os.getenv("REFERENCE_DATABASE_PATH", str(APP_DIR / "data" / "reference-commerce.db")))
ADMIN_KEY = os.getenv("SCENARIO_ADMIN_KEY", "local-dev-only-change-me")

SCENARIOS = {
 "inventory_oversell": {"name":"Inventory oversell race", "description":"Simulates a failed stock reservation invariant", "category":"concurrency"},
 "payment_timeout": {"name":"Payment provider timeout", "description":"Simulates an unavailable payment provider", "category":"external_dependency"},
 "database_exhaustion": {"name":"Database connection exhaustion", "description":"Simulates database capacity exhaustion", "category":"availability"},
 "notification_queue_lag": {"name":"Notification queue lag", "description":"Order succeeds but notification remains pending", "category":"messaging"},
 "duplicate_retry": {"name":"Duplicate retry processing", "description":"Simulates duplicate downstream processing after a retry", "category":"idempotency"},
 "latency_regression": {"name":"Checkout latency regression", "description":"Adds bounded delay to checkout for controlled latency tests", "category":"performance"},
 "auth_config_error": {"name":"Authentication configuration error", "description":"Simulates invalid signing configuration", "category":"security_configuration"},
 "breaking_api_change": {"name":"Breaking API contract change", "description":"Changes a request or response contract incompatibly", "category":"api_contract"},
 "database_schema_change": {"name":"Database schema migration", "description":"Simulates an incompatible database migration", "category":"database_migration"},
 "dependency_upgrade": {"name":"Dependency upgrade", "description":"Simulates a major third-party dependency incompatibility", "category":"dependency_upgrade"},
 "isolated_change": {"name":"Isolated change", "description":"A documentation or local logic change with no cross-service blast radius", "category":"isolated"},
 "two_service_change": {"name":"Two-service change", "description":"A change affecting an API provider and one consumer", "category":"cross_service"},
 "three_service_change": {"name":"Three-service change", "description":"A change spanning Cart, Order and Payment behavior", "category":"cross_service"},
}


@contextmanager
def connect():
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    con=sqlite3.connect(DB_PATH, timeout=5)
    con.row_factory=sqlite3.Row
    try:
        yield con
        con.commit()
    except Exception:
        con.rollback()
        raise
    finally:
        con.close()

def init_db():
    with connect() as con:
        con.executescript("""
        CREATE TABLE IF NOT EXISTS products(id TEXT PRIMARY KEY, name TEXT NOT NULL, price REAL NOT NULL, stock INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS orders(id INTEGER PRIMARY KEY AUTOINCREMENT, user_id TEXT NOT NULL, product_id TEXT NOT NULL, quantity INTEGER NOT NULL, status TEXT NOT NULL, idempotency_key TEXT UNIQUE, created_at TEXT DEFAULT CURRENT_TIMESTAMP);
        CREATE TABLE IF NOT EXISTS scenarios(id TEXT PRIMARY KEY, enabled INTEGER NOT NULL DEFAULT 0);
        CREATE TABLE IF NOT EXISTS notifications(id INTEGER PRIMARY KEY AUTOINCREMENT, order_id INTEGER NOT NULL, status TEXT NOT NULL, created_at TEXT DEFAULT CURRENT_TIMESTAMP);
        CREATE TABLE IF NOT EXISTS releases(id TEXT PRIMARY KEY, version TEXT, deployed_at TEXT, outcome TEXT, change_summary TEXT);
        CREATE TABLE IF NOT EXISTS incidents(id TEXT PRIMARY KEY, title TEXT, severity TEXT, root_cause TEXT, related_release TEXT, status TEXT);
        """)
        count=con.execute("SELECT COUNT(*) FROM products").fetchone()[0]
        if count == 0:
            con.executemany("INSERT INTO products VALUES(?,?,?,?)", [("sku-100","Wireless Headphones",79.99,30),("sku-200","Mechanical Keyboard",119.00,18),("sku-300","USB-C Dock",149.50,12)])
        for sid in SCENARIOS:
            con.execute("INSERT OR IGNORE INTO scenarios(id, enabled) VALUES(?,0)",(sid,))
        if con.execute("SELECT COUNT(*) FROM releases").fetchone()[0] == 0:
            con.executemany("INSERT INTO releases VALUES(?,?,?,?,?)", [
             ("rel-001","1.0.0","2026-10-01T10:00:00Z","success","Initial commerce platform release"),
             ("rel-002","1.1.0","2026-10-18T12:00:00Z","success","Checkout retry and notification changes"),
             ("rel-003","1.2.0","2026-11-05T09:30:00Z","rolled_back","Inventory reservation optimization"),
             ("rel-004","1.2.1","2026-11-06T14:00:00Z","success","Inventory reservation hotfix")])
        if con.execute("SELECT COUNT(*) FROM incidents").fetchone()[0] == 0:
            con.executemany("INSERT INTO incidents VALUES(?,?,?,?,?,?)", [
             ("inc-001","Checkout elevated latency","SEV-2","Synchronous inventory call exceeded latency budget","rel-002","resolved"),
             ("inc-002","Oversold limited-stock item","SEV-1","Non-atomic inventory reservation under concurrency","rel-003","resolved"),
             ("inc-003","Delayed order confirmation","SEV-3","Notification consumer lag after retry burst","rel-002","resolved")])

@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db(); yield

app=FastAPI(title=os.getenv("REFERENCE_APP_NAME","ChangeRadar Reference Commerce"), version="1.0.0", lifespan=lifespan)

class OrderRequest(BaseModel):
    user_id: str = Field(min_length=2, max_length=80)
    product_id: str
    quantity: int = Field(ge=1, le=10)
    idempotency_key: str = Field(min_length=8, max_length=120)

class ScenarioToggle(BaseModel):
    enabled: bool = True

def active(con, sid):
    row=con.execute("SELECT enabled FROM scenarios WHERE id=?",(sid,)).fetchone()
    return bool(row and row[0])

def require_admin(key: Optional[str]):
    if not key or key != ADMIN_KEY:
        raise HTTPException(status_code=403, detail="Invalid scenario administration key")

@app.get("/")
def root(): return {"name":app.title,"version":app.version,"docs":"/docs"}

@app.get("/health")
def health():
    with connect() as con: con.execute("SELECT 1")
    return {"status":"ok","database":"sqlite","mode":"local-reference"}

@app.get("/api/v1/products")
def products():
    with connect() as con: return [dict(r) for r in con.execute("SELECT * FROM products ORDER BY id")]

@app.post("/api/v1/orders")
def create_order(payload: OrderRequest):
    with connect() as con:
        if active(con,"latency_regression"): time.sleep(1.2)
        if active(con,"database_exhaustion"): raise HTTPException(status_code=503, detail="Simulated database capacity exhaustion")
        if active(con,"payment_timeout"): raise HTTPException(status_code=504, detail="Simulated payment provider timeout")
        if active(con,"inventory_oversell"): raise HTTPException(status_code=409, detail="Inventory reservation invariant failed (controlled scenario)")
        if active(con,"auth_config_error"): raise HTTPException(status_code=401, detail="Authentication signing configuration unavailable")
        existing=con.execute("SELECT * FROM orders WHERE idempotency_key=?",(payload.idempotency_key,)).fetchone()
        if existing: return {"order":dict(existing),"replayed":True}
        product=con.execute("SELECT * FROM products WHERE id=?",(payload.product_id,)).fetchone()
        if not product: raise HTTPException(status_code=404, detail="Product not found")
        if product["stock"] < payload.quantity: raise HTTPException(status_code=409, detail="Insufficient inventory")
        cur=con.execute("INSERT INTO orders(user_id,product_id,quantity,status,idempotency_key) VALUES(?,?,?,?,?)",(payload.user_id,payload.product_id,payload.quantity,"confirmed",payload.idempotency_key))
        order_id=cur.lastrowid
        con.execute("UPDATE products SET stock=stock-? WHERE id=?",(payload.quantity,payload.product_id))
        notification_status="pending" if active(con,"notification_queue_lag") else "sent"
        con.execute("INSERT INTO notifications(order_id,status) VALUES(?,?)",(order_id,notification_status))
        if active(con,"duplicate_retry"):
            con.execute("INSERT INTO notifications(order_id,status) VALUES(?,?)",(order_id,"duplicate-simulated"))
        order=con.execute("SELECT * FROM orders WHERE id=?",(order_id,)).fetchone()
        return {"order":dict(order),"notification_status":notification_status,"replayed":False}

@app.get("/api/v1/orders")
def orders():
    with connect() as con: return [dict(r) for r in con.execute("SELECT * FROM orders ORDER BY id DESC LIMIT 100")]

@app.get("/api/v1/inventory/{product_id}")
def inventory(product_id: str):
    with connect() as con:
        row=con.execute("SELECT id,name,stock FROM products WHERE id=?",(product_id,)).fetchone()
        if not row: raise HTTPException(status_code=404,detail="Product not found")
        return dict(row)

@app.get("/api/v1/notifications")
def notifications():
    with connect() as con: return [dict(r) for r in con.execute("SELECT * FROM notifications ORDER BY id DESC LIMIT 100")]

@app.get("/history/releases")
def release_history():
    with connect() as con: return [dict(r) for r in con.execute("SELECT * FROM releases ORDER BY deployed_at")]

@app.get("/history/incidents")
def incident_history():
    with connect() as con: return [dict(r) for r in con.execute("SELECT * FROM incidents ORDER BY id")]

@app.get("/architecture")
def architecture():
    return {
        "label": "controlled-simulation",
        "runtime": "single FastAPI process",
        "services": [
            {"name": "api-gateway", "runtime_type": "simulation", "depends_on": ["cart-service", "order-service"]},
            {"name": "cart-service", "runtime_type": "simulation", "depends_on": ["inventory-service"]},
            {"name": "order-service", "runtime_type": "simulation", "depends_on": ["cart-service", "payment-service", "inventory-service"]},
            {"name": "payment-service", "runtime_type": "simulation", "depends_on": []},
            {"name": "inventory-service", "runtime_type": "simulation", "depends_on": []},
            {"name": "notification-service", "runtime_type": "simulation", "depends_on": ["order-service"]},
        ],
        "note": "This architecture is ground-truth metadata for ChangeRadar evaluation; it does not run as separate processes.",
    }

@app.get("/admin/scenarios")
def list_scenarios(x_scenario_key: Optional[str] = Header(default=None)):
    require_admin(x_scenario_key)
    with connect() as con:
        return [{**SCENARIOS[sid],"id":sid,"enabled":active(con,sid)} for sid in SCENARIOS]

@app.post("/admin/scenarios/{scenario_id}")
def toggle_scenario(scenario_id: str, payload: ScenarioToggle, x_scenario_key: Optional[str] = Header(default=None)):
    require_admin(x_scenario_key)
    if scenario_id not in SCENARIOS: raise HTTPException(status_code=404,detail="Unknown scenario")
    with connect() as con: con.execute("UPDATE scenarios SET enabled=? WHERE id=?",(int(payload.enabled),scenario_id))
    return {"id":scenario_id,"enabled":payload.enabled,"scenario":SCENARIOS[scenario_id]}

@app.post("/admin/scenarios/reset")
def reset_scenarios(x_scenario_key: Optional[str] = Header(default=None)):
    require_admin(x_scenario_key)
    with connect() as con: con.execute("UPDATE scenarios SET enabled=0")
    return {"status":"reset","enabled_scenarios":[]}
