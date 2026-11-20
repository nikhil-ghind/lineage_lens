"""Deterministic source data generator for the `ad_events` topology (ad attribution).

Impressions are spread evenly over the window, about 12 percent get a click on
the same day, and about 25 percent of clicks convert. The same seed always
produces byte-identical files.
"""

from __future__ import annotations

import csv
import random
from datetime import date, datetime, timedelta
from pathlib import Path

DEFAULT_RUN_DATE = date(2026, 11, 1)
COUNTRIES = ["US", "CA", "GB", "DE", "IN", "BR"]
CHANNELS = ["search", "social", "display", "video"]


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
    n_advertisers: int = 15,
    n_campaigns: int = 40,
    n_impressions: int = 6000,
) -> dict[str, Path]:
    rng = random.Random(seed)
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    start = run_date - timedelta(days=days - 1)

    advertisers = [[a, f"advertiser_{a}", rng.choice(COUNTRIES)] for a in range(1, n_advertisers + 1)]
    campaigns = []
    for c in range(1, n_campaigns + 1):
        started = start - timedelta(days=rng.randint(1, 120))
        campaigns.append([c, rng.randint(1, n_advertisers), rng.choice(CHANNELS), rng.choice([50, 100, 200, 500]), started.isoformat()])

    impressions, clicks, conversions = [], [], []
    for iid in range(1, n_impressions + 1):
        day = start + timedelta(days=(iid - 1) % days)
        ts = datetime.combine(day, datetime.min.time()) + timedelta(seconds=rng.randint(0, 86399 - 900))
        impressions.append([iid, rng.randint(1, n_campaigns), ts.isoformat(), round(rng.uniform(0.01, 0.5), 4)])
        if rng.random() < 0.12:
            cts = ts + timedelta(seconds=rng.randint(1, 600))
            cid = len(clicks) + 1
            clicks.append([cid, iid, cts.isoformat()])
            if rng.random() < 0.25:
                vts = cts + timedelta(seconds=rng.randint(1, 280))
                conversions.append([len(conversions) + 1, cid, vts.isoformat(), round(rng.uniform(5, 150), 2)])

    files = {
        "advertisers": (["advertiser_id", "name", "country"], advertisers),
        "campaigns": (["campaign_id", "advertiser_id", "channel", "daily_budget", "start_date"], campaigns),
        "impressions": (["impression_id", "campaign_id", "event_ts", "cost"], impressions),
        "clicks": (["click_id", "impression_id", "event_ts"], clicks),
        "conversions": (["conversion_id", "click_id", "event_ts", "revenue"], conversions),
    }
    paths = {}
    for name, (header, rows) in files.items():
        paths[name] = out_dir / f"{name}.csv"
        _write(paths[name], header, rows)
    return paths


def previous_day(data_dir: Path, out_dir: Path, run_date: date) -> None:
    """The landed data one run earlier: events before run_date. Advertisers and campaigns unchanged."""
    data_dir, out_dir = Path(data_dir), Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    for name in ("advertisers", "campaigns", "impressions", "clicks", "conversions"):
        with (data_dir / f"{name}.csv").open(newline="") as f:
            rows = list(csv.reader(f))
        header, body = rows[0], rows[1:]
        if "event_ts" in header:
            i = header.index("event_ts")
            body = [r for r in body if date.fromisoformat(r[i][:10]) < run_date]
        _write(out_dir / f"{name}.csv", header, body)
