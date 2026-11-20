"""Deterministic source data generator for the `subscriptions` topology (SaaS billing).

Invoices are issued on each subscription's 30-day anniversary, so every day in
the window has invoices, and subscriptions that start on a day are invoiced
that same day. The same seed always produces byte-identical files.
"""

from __future__ import annotations

import csv
import random
from datetime import date, datetime, timedelta
from pathlib import Path

DEFAULT_RUN_DATE = date(2026, 11, 1)
COUNTRIES = ["US", "CA", "GB", "DE", "IN", "BR"]
PLANS = [("starter", 19.0), ("team", 49.0), ("business", 99.0), ("growth", 199.0), ("scale", 499.0), ("enterprise", 999.0)]
FEATURES = ["api_calls", "seats", "storage_gb", "exports"]


def _write(path: Path, header: list[str], rows: list[list]) -> None:
    with path.open("w", newline="") as f:
        w = csv.writer(f)
        w.writerow(header)
        w.writerows(rows)


def generate(
    out_dir: Path,
    seed: int = 0,
    run_date: date = DEFAULT_RUN_DATE,
    days: int = 30,
    n_accounts: int = 250,
    n_old_subscriptions: int = 300,
    n_new_subscriptions: int = 100,
    n_usage: int = 1800,
) -> dict[str, Path]:
    rng = random.Random(seed)
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    start = run_date - timedelta(days=days - 1)

    accounts = []
    for aid in range(1, n_accounts + 1):
        created = datetime.combine(start, datetime.min.time()) - timedelta(days=rng.randint(30, 700))
        accounts.append([aid, f"account_{aid}", f"Billing{aid}@Example.com", rng.choice(COUNTRIES), created.isoformat()])

    plans = [[i, name, price, "monthly"] for i, (name, price) in enumerate(PLANS, 1)]
    price = {p[0]: p[2] for p in plans}

    subs = []
    for sid in range(1, n_old_subscriptions + n_new_subscriptions + 1):
        if sid <= n_old_subscriptions:
            started = start - timedelta(days=rng.randint(1, 365))
        else:  # new subscriptions spread evenly over the window, so every day has some
            started = start + timedelta(days=(sid - n_old_subscriptions - 1) % days)
        status = rng.choices(["active", "past_due"], [0.85, 0.15])[0]
        subs.append([sid, rng.randint(1, n_accounts), rng.randint(1, len(plans)), status, started.isoformat()])

    invoices = []
    for d in range(days):
        day = start + timedelta(days=d)
        for s in subs:
            started = date.fromisoformat(s[4])
            if started <= day and (day - started).days % 30 == 0:
                invoices.append([s[0], day, price[s[2]], rng.choices(["paid", "open"], [0.8, 0.2])[0]])
    invoices = [[i, sid, day.isoformat(), amt, st] for i, (sid, day, amt, st) in enumerate(invoices, 1)]

    usage = []
    for eid in range(1, n_usage + 1):
        day = start + timedelta(days=(eid - 1) % days)
        usage.append([eid, rng.randint(1, n_accounts), day.isoformat(), rng.choice(FEATURES), rng.randint(1, 100)])

    files = {
        "accounts": (["account_id", "name", "email", "country", "created_at"], accounts),
        "plans": (["plan_id", "plan_name", "monthly_price", "billing_period"], plans),
        "subscriptions": (["subscription_id", "account_id", "plan_id", "status", "started_at"], subs),
        "invoices": (["invoice_id", "subscription_id", "invoice_date", "amount", "status"], invoices),
        "usage_events": (["event_id", "account_id", "event_date", "feature", "quantity"], usage),
    }
    paths = {}
    for name, (header, rows) in files.items():
        paths[name] = out_dir / f"{name}.csv"
        _write(paths[name], header, rows)
    return paths


def previous_day(data_dir: Path, out_dir: Path, run_date: date) -> None:
    """The landed data one run earlier: everything dated before run_date. Accounts and plans unchanged."""
    data_dir, out_dir = Path(data_dir), Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    date_col = {"subscriptions": "started_at", "invoices": "invoice_date", "usage_events": "event_date"}
    for name in ("accounts", "plans", "subscriptions", "invoices", "usage_events"):
        with (data_dir / f"{name}.csv").open(newline="") as f:
            rows = list(csv.reader(f))
        header, body = rows[0], rows[1:]
        if name in date_col:
            i = header.index(date_col[name])
            body = [r for r in body if date.fromisoformat(r[i][:10]) < run_date]
        _write(out_dir / f"{name}.csv", header, body)
