import threading

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field

from services.common.runtime import FAULTS, install

SERVICE = "inventory-service"
app = FastAPI(title=SERVICE)
install(app, SERVICE)
STOCK = {"sku-100": 30, "sku-200": 18, "sku-300": 2}
_lock = threading.Lock()


class Reservation(BaseModel):
    product_id: str
    quantity: int = Field(ge=1)


@app.post("/api/inventory/reserve")
def reserve(req: Reservation):
    with _lock:
        available = STOCK.get(req.product_id)
        if available is None:
            raise HTTPException(404, "Unknown product")
        if available < req.quantity and not FAULTS.get("inventory_oversell"):
            raise HTTPException(409, "Insufficient inventory")
        STOCK[req.product_id] = available - req.quantity
        return {"product_id": req.product_id, "reserved": req.quantity, "remaining": STOCK[req.product_id]}


class Restock(BaseModel):
    product_id: str
    quantity: int = Field(ge=1, le=100000)


@app.post("/api/inventory/restock")
def restock(req: Restock):
    """Warehouse goods receipt (see runbook-inventory-restock). Used by load generators to keep stock available."""
    with _lock:
        if req.product_id not in STOCK:
            raise HTTPException(404, "Unknown product")
        STOCK[req.product_id] += req.quantity
        return {"product_id": req.product_id, "restocked": req.quantity, "remaining": STOCK[req.product_id]}


@app.post("/api/inventory/release")
def release(req: Reservation):
    with _lock:
        STOCK[req.product_id] = STOCK.get(req.product_id, 0) + req.quantity
        return {"product_id": req.product_id, "released": req.quantity, "remaining": STOCK[req.product_id]}
