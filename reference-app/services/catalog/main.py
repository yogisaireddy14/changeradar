from fastapi import FastAPI, HTTPException

from services.common.runtime import FAULTS, install

SERVICE = "catalog-service"
app = FastAPI(title=SERVICE)
install(app, SERVICE)
PRODUCTS = {"sku-100": {"id": "sku-100", "name": "Wireless Headphones", "price": 79.99},
            "sku-200": {"id": "sku-200", "name": "Mechanical Keyboard", "price": 119.00},
            "sku-300": {"id": "sku-300", "name": "USB-C Dock", "price": 149.50}}


@app.get("/api/catalog/products/{product_id}")
def get_product(product_id: str):
    if FAULTS.get("catalog_unavailable"):
        raise HTTPException(503, "catalog unavailable (controlled fault)")
    if product_id not in PRODUCTS:
        raise HTTPException(404, "Product not found")
    return PRODUCTS[product_id]
