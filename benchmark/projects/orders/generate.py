"""Deterministic source data generator for the `orders` topology.

Writes five CSV files (customers, products, orders, order_items, payments)
that play the role of raw extracts landed by an ingestion job. The same seed
always produces byte-identical files.
"""

from __future__ import annotations

import csv
import random
from datetime import date, datetime, timedelta
from pathlib import Path

DEFAULT_RUN_DATE = date(2026, 11, 1)

COUNTRIES = ["US", "CA", "GB", "DE", "IN", "BR"]
CATEGORIES = ["electronics", "books", "home", "toys", "apparel"]
STATUSES = ["placed", "shipped", "completed", "returned"]
STATUS_WEIGHTS = [0.15, 0.25, 0.5, 0.1]
PAYMENT_METHODS = ["card", "paypal", "bank_transfer", "gift_card"]


def _write(path: Path, header: list[str], rows: list[list]) -> None:
    with path.open("w", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(header)
        writer.writerows(rows)


def generate(
    out_dir: Path,
    seed: int = 0,
    run_date: date = DEFAULT_RUN_DATE,
    days: int = 30,
    n_customers: int = 200,
    n_products: int = 30,
    n_orders: int = 1000,
) -> dict[str, Path]:
    """Generate the raw CSVs into `out_dir`. Returns {table_name: path}."""
    rng = random.Random(seed)
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    start = run_date - timedelta(days=days - 1)

    customers = []
    for cid in range(1, n_customers + 1):
        created = datetime.combine(start, datetime.min.time()) - timedelta(days=rng.randint(1, 365))
        customers.append([cid, f"customer_{cid}", f"Customer{cid}@Example.com", rng.choice(COUNTRIES), created.isoformat()])

    products = []
    for pid in range(1, n_products + 1):
        products.append([pid, f"product_{pid}", rng.choice(CATEGORIES), round(rng.uniform(5, 300), 2)])
    price = {p[0]: p[3] for p in products}

    orders, items, payments = [], [], []
    item_id = 0
    for oid in range(1, n_orders + 1):
        # Every day in the window gets orders, so the run_date partition is always present.
        order_day = start + timedelta(days=(oid - 1) % days)
        loaded_at = datetime.combine(order_day, datetime.min.time()) + timedelta(hours=23, minutes=rng.randint(0, 50))
        status = rng.choices(STATUSES, STATUS_WEIGHTS)[0]
        orders.append([oid, rng.randint(1, n_customers), order_day.isoformat(), status, loaded_at.isoformat()])

        total = 0.0
        for _ in range(rng.randint(1, 4)):
            item_id += 1
            pid = rng.randint(1, n_products)
            qty = rng.randint(1, 3)
            items.append([item_id, oid, pid, qty])
            total += qty * price[pid]

        paid_at = loaded_at - timedelta(minutes=rng.randint(5, 600))
        payments.append([oid, oid, rng.choice(PAYMENT_METHODS), round(total, 2), paid_at.isoformat()])

    files = {
        "customers": (["customer_id", "name", "email", "country", "created_at"], customers),
        "products": (["product_id", "name", "category", "unit_price"], products),
        "orders": (["order_id", "customer_id", "order_date", "status", "_loaded_at"], orders),
        "order_items": (["order_item_id", "order_id", "product_id", "quantity"], items),
        "payments": (["payment_id", "order_id", "method", "amount", "paid_at"], payments),
    }
    paths = {}
    for name, (header, rows) in files.items():
        path = out_dir / f"{name}.csv"
        _write(path, header, rows)
        paths[name] = path
    return paths


def previous_day(data_dir: Path, out_dir: Path, run_date: date) -> None:
    """The landed data as it looked one run earlier: orders before run_date, plus their items and payments.

    Customers and products are dimension snapshots and are copied unchanged.
    """
    data_dir, out_dir = Path(data_dir), Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    def rows(name):
        with (data_dir / f"{name}.csv").open(newline="") as f:
            r = list(csv.reader(f))
        return r[0], r[1:]

    oh, orders = rows("orders")
    kept = [o for o in orders if date.fromisoformat(o[oh.index("order_date")]) < run_date]
    keep_ids = {o[0] for o in kept}
    _write(out_dir / "orders.csv", oh, kept)
    for name in ("order_items", "payments"):
        h, rs = rows(name)
        _write(out_dir / f"{name}.csv", h, [r for r in rs if r[h.index("order_id")] in keep_ids])
    for name in ("customers", "products"):
        h, rs = rows(name)
        _write(out_dir / f"{name}.csv", h, rs)
