"""Simple JSON-backed digital store for PisethBot (products, wallets, orders)."""

from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path
from typing import Any

STORE_PATH = Path(
    os.getenv("STORE_FILE", str(Path(__file__).with_name("data") / "store.json"))
)

DEFAULT_PRODUCTS: list[dict[str, Any]] = [
    {
        "id": "capcut-1m",
        "name": "CapCut Pro 1M (Private)",
        "price": 7.45,
        "stock": 5,
        "description": "គណនី CapCut Pro 1 ខែ — ប្រើបានលឿន និងមានការធានា",
        "url": "",
    },
    {
        "id": "canva-1y",
        "name": "Canva Pro 1 Year",
        "price": 13.94,
        "stock": 49,
        "description": "Canva Pro ពេញ 1 ឆ្នាំ — រចនារូបភាព និងវីដេអូគ្មានដែនកំណត់",
        "url": "",
    },
    {
        "id": "chatgpt-1m",
        "name": "ChatGPT Plus 1M",
        "price": 19.00,
        "stock": 12,
        "description": "គណនី ChatGPT Plus 1 ខែ — លឿន និងឆ្លាតវៃ",
        "url": "",
    },
]

_LOCK = threading.Lock()


def _default_data() -> dict[str, Any]:
    return {
        "products": [dict(p) for p in DEFAULT_PRODUCTS],
        "users": {},
        "orders": [],
        "next_order_id": 1001,
    }


def load_store() -> dict[str, Any]:
    with _LOCK:
        if not STORE_PATH.exists():
            return _default_data()
        try:
            data = json.loads(STORE_PATH.read_text(encoding="utf-8"))
            if isinstance(data, dict) and "products" in data:
                data.setdefault("users", {})
                data.setdefault("orders", [])
                data.setdefault("next_order_id", 1001)
                return data
        except (OSError, json.JSONDecodeError):
            pass
        return _default_data()


def save_store(data: dict[str, Any]) -> None:
    with _LOCK:
        STORE_PATH.parent.mkdir(parents=True, exist_ok=True)
        temp = STORE_PATH.with_suffix(STORE_PATH.suffix + ".tmp")
        temp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        temp.replace(STORE_PATH)


def get_user(data: dict[str, Any], user_id: int, name: str = "") -> dict[str, Any]:
    key = str(user_id)
    user = data["users"].setdefault(key, {"balance": 0.0, "name": name})
    if name:
        user["name"] = name
    user.setdefault("balance", 0.0)
    return user


def get_product(data: dict[str, Any], product_id: str) -> dict[str, Any] | None:
    for product in data["products"]:
        if product.get("id") == product_id:
            return product
    return None


def search_products(data: dict[str, Any], query: str) -> list[dict[str, Any]]:
    needle = query.strip().lower()
    if not needle:
        return list(data["products"])
    return [
        p
        for p in data["products"]
        if needle in str(p.get("name", "")).lower()
        or needle in str(p.get("description", "")).lower()
        or needle in str(p.get("id", "")).lower()
    ]


def add_product(
    data: dict[str, Any],
    name: str,
    price: float,
    stock: int,
    description: str = "",
    url: str = "",
) -> dict[str, Any]:
    slug_base = "".join(ch.lower() if ch.isalnum() else "-" for ch in name).strip("-") or "item"
    slug = slug_base[:20]
    existing_ids = {p["id"] for p in data["products"]}
    product_id = slug
    counter = 2
    while product_id in existing_ids:
        product_id = f"{slug}-{counter}"
        counter += 1

    product = {
        "id": product_id,
        "name": name.strip(),
        "price": round(float(price), 2),
        "stock": max(0, int(stock)),
        "description": description.strip(),
        "url": url.strip(),
    }
    data["products"].append(product)
    return product


def create_order(
    data: dict[str, Any],
    user_id: int,
    user_name: str,
    product_id: str,
    pay_with_balance: bool = True,
) -> tuple[bool, str, dict[str, Any] | None]:
    product = get_product(data, product_id)
    if not product:
        return False, "រកមិនឃើញទំនិញនេះទេ។", None
    if int(product.get("stock", 0)) <= 0:
        return False, "ទំនិញនេះដាច់ស្តុកហើយ! សូមរង់ចាំស្តុកថ្មី។", None

    user = get_user(data, user_id, user_name)
    price = round(float(product["price"]), 2)
    order_id = int(data.get("next_order_id", 1001))
    data["next_order_id"] = order_id + 1

    if pay_with_balance and float(user["balance"]) >= price:
        user["balance"] = round(float(user["balance"]) - price, 2)
        product["stock"] = int(product["stock"]) - 1
        status = "completed"
    else:
        status = "pending"

    order = {
        "id": order_id,
        "user_id": user_id,
        "user_name": user_name,
        "product_id": product["id"],
        "product_name": product["name"],
        "amount": price,
        "status": status,
        "created_at": int(time.time()),
    }
    data["orders"].append(order)
    return True, status, order


def add_balance(data: dict[str, Any], user_id: int, amount: float, name: str = "") -> float:
    user = get_user(data, user_id, name)
    user["balance"] = round(float(user["balance"]) + float(amount), 2)
    return float(user["balance"])


def get_user_orders(data: dict[str, Any], user_id: int, limit: int = 10) -> list[dict[str, Any]]:
    matched = [o for o in data["orders"] if int(o.get("user_id", 0)) == user_id]
    return list(reversed(matched[-limit:]))


def format_stock_badge(stock: int) -> str:
    if stock <= 0:
        return "🔴 ដាច់ស្តុក"
    if stock <= 5:
        return f"⚠️ ស្តុកនៅសល់តិច! ({stock})"
    return f"🟢 ចំនួនក្នុងស្តុក: {stock}"
