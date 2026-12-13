#!/usr/bin/env python3
"""Fetch OKX rubik public stats for the top-40 USDT perpetual swaps.

OKX rubik endpoints do not send CORS headers, so the browser cannot call
them directly. This script runs server-side (locally or in GitHub Actions)
and writes data/stats.json for the static page to read.

Standard library only. No API keys. Public data only.
"""
import json
import time
import urllib.request
import urllib.error
from datetime import datetime, timezone
from pathlib import Path

BASE = "https://www.okx.com"
TOP_N = 40
SLEEP_S = 0.15
OUT_PATH = Path(__file__).resolve().parent.parent / "data" / "stats.json"


def fetch_json(url, retries=1):
    """GET JSON with one retry. Returns parsed dict or raises."""
    last_err = None
    for attempt in range(retries + 1):
        try:
            req = urllib.request.Request(
                url,
                headers={"User-Agent": "oi-dashboard-fetch/1.0", "Accept": "application/json"},
            )
            with urllib.request.urlopen(req, timeout=20) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except Exception as err:  # noqa: BLE001 - tolerate and retry once
            last_err = err
            if attempt < retries:
                time.sleep(0.6)
    raise last_err


def okx_data(url):
    payload = fetch_json(url)
    if str(payload.get("code")) != "0":
        raise RuntimeError(f"OKX error code={payload.get('code')} msg={payload.get('msg')}")
    return payload.get("data") or []


def top_coins():
    tickers = okx_data(f"{BASE}/api/v5/market/tickers?instType=SWAP")
    rows = []
    for t in tickers:
        inst_id = t.get("instId", "")
        if not inst_id.endswith("-USDT-SWAP"):
            continue
        try:
            quote_vol = float(t.get("volCcy24h") or 0) * float(t.get("last") or 0)
        except (TypeError, ValueError):
            quote_vol = 0.0
        rows.append((quote_vol, inst_id.split("-")[0]))
    rows.sort(reverse=True)
    seen = []
    for _, ccy in rows:
        if ccy not in seen:
            seen.append(ccy)
        if len(seen) >= TOP_N:
            break
    return seen


def fetch_coin(ccy):
    """Return stats dict for one coin; fields may be empty/None on failure."""
    result = {
        "oi_hist": [],
        "ls_ratio": None,
        "taker_buy": None,
        "taker_sell": None,
        "taker_ratio": None,
    }
    errors = []

    # OI history: [[ts, oiUsd, volUsd], ...] newest first -> oldest->newest, <=48
    try:
        data = okx_data(
            f"{BASE}/api/v5/rubik/stat/contracts/open-interest-volume?ccy={ccy}&period=1H"
        )
        points = []
        for row in data:
            try:
                points.append([int(row[0]), float(row[1])])
            except (TypeError, ValueError, IndexError):
                continue
        points.sort(key=lambda p: p[0])
        result["oi_hist"] = points[-48:]
    except Exception as err:  # noqa: BLE001
        errors.append(f"oi: {err}")
    time.sleep(SLEEP_S)

    # Long/short account ratio: [[ts, ratio], ...] newest first
    try:
        data = okx_data(
            f"{BASE}/api/v5/rubik/stat/contracts/long-short-account-ratio?ccy={ccy}&period=1H"
        )
        if data:
            result["ls_ratio"] = float(data[0][1])
    except Exception as err:  # noqa: BLE001
        errors.append(f"ls: {err}")
    time.sleep(SLEEP_S)

    # Taker volume: [[ts, sellVol, buyVol], ...] newest first.
    # Sum the latest 4 hourly points.
    try:
        data = okx_data(
            f"{BASE}/api/v5/rubik/stat/taker-volume?ccy={ccy}&instType=CONTRACTS&period=1H"
        )
        sell = 0.0
        buy = 0.0
        used = 0
        for row in data[:4]:
            try:
                sell += float(row[1])
                buy += float(row[2])
                used += 1
            except (TypeError, ValueError, IndexError):
                continue
        if used:
            result["taker_sell"] = sell
            result["taker_buy"] = buy
            result["taker_ratio"] = (buy / sell) if sell > 0 else None
    except Exception as err:  # noqa: BLE001
        errors.append(f"taker: {err}")
    time.sleep(SLEEP_S)

    return result, errors


def main():
    coins_list = top_coins()
    print(f"Top {len(coins_list)} coins: {', '.join(coins_list)}")
    coins = {}
    failures = []
    for ccy in coins_list:
        stats, errors = fetch_coin(ccy)
        coins[ccy] = stats
        status = f"oi_pts={len(stats['oi_hist'])} ls={stats['ls_ratio']} taker_ratio={stats['taker_ratio']}"
        if errors:
            failures.append((ccy, errors))
            print(f"  {ccy}: PARTIAL {status} errors={errors}")
        else:
            print(f"  {ccy}: OK {status}")

    output = {
        "fetched_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        "source": "OKX rubik public stats",
        "coins": coins,
    }
    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    OUT_PATH.write_text(json.dumps(output, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(f"Wrote {OUT_PATH}: {len(coins)} coins, {len(failures)} with partial failures")
    for ccy, errors in failures:
        print(f"  failure {ccy}: {errors}")


if __name__ == "__main__":
    main()
