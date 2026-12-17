from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field

from services.common.runtime import call, install

SERVICE = "gateway-service"
app = FastAPI(title=SERVICE)
install(app, SERVICE)


class CheckoutRequest(BaseModel):
    user_id: str = Field(min_length=2)
    product_id: str
    quantity: int = Field(ge=1, le=10)
    currency: str = "INR"


@app.get("/api/products/{product_id}")
def product(product_id: str):
    status, body = call(SERVICE, "catalog-service", "GET", f"/api/catalog/products/{product_id}")
    if status != 200:
        raise HTTPException(status if status < 599 else 502, body.get("detail") or body.get("error") or "catalog unavailable")
    return body


@app.post("/api/checkout")
def checkout(req: CheckoutRequest):
    status, body = call(SERVICE, "order-service", "POST", "/api/orders", req.model_dump())
    if status != 201:
        raise HTTPException(502 if status >= 500 else status, {"failed_service": body.get("failed_service", "order-service"), "detail": body.get("detail", body)})
    return body
