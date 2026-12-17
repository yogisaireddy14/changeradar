import itertools

from fastapi import FastAPI
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from services.common.runtime import call, install

SERVICE = "order-service"
app = FastAPI(title=SERVICE)
install(app, SERVICE)
_ids = itertools.count(1001)


class OrderRequest(BaseModel):
    user_id: str
    product_id: str
    quantity: int = Field(ge=1)
    currency: str = "INR"


def _fail(service: str, status: int, body: dict):
    return JSONResponse(status_code=502 if status >= 500 else status,
                        content={"failed_service": service, "upstream_status": status, "detail": body.get("detail") or body.get("error") or body})


@app.post("/api/orders", status_code=201)
def create_order(req: OrderRequest):
    status, product = call(SERVICE, "catalog-service", "GET", f"/api/catalog/products/{req.product_id}")
    if status != 200:
        return _fail("catalog-service", status, product)
    status, reservation = call(SERVICE, "inventory-service", "POST", "/api/inventory/reserve", {"product_id": req.product_id, "quantity": req.quantity})
    if status != 200:
        return _fail("inventory-service", status, reservation)
    amount = round(product["price"] * req.quantity, 2)
    status, payment = call(SERVICE, "payment-service", "POST", "/api/payments/charge", {"user_id": req.user_id, "amount": amount})
    if status != 200:
        call(SERVICE, "inventory-service", "POST", "/api/inventory/release", {"product_id": req.product_id, "quantity": req.quantity})
        return _fail("payment-service", status, payment)
    order_id = next(_ids)
    n_status, notification = call(SERVICE, "notification-service", "POST", "/api/notifications",
                                  {"order_id": order_id, "user_id": req.user_id, "amount": amount})
    return {"order_id": order_id, "status": "CONFIRMED", "amount": amount, "payment_id": payment.get("payment_id"),
            "notification": notification.get("status") if n_status == 200 else "FAILED"}
