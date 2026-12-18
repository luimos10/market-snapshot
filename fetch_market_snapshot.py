#!/usr/bin/env python3
"""
Market Intelligence Snapshot Pipeline (Zero-API-Key, Pure Stdlib)
Fetches exact, verifiable data from public endpoints:
- Crypto Spot, Futures (Open Interest, Funding Rate) & D1/4H klines: Binance (fallback: Bybit)
- Crypto Fear & Greed Index: Alternative.me
- TradFi Indices, Metals, Oil, DXY & Yields: Yahoo Finance public chart API

Strict anti-hallucination rule: if any endpoint fails, value is null and error is recorded.
"""

from __future__ import annotations

import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

HEADERS = {
    "User-Agent": "Mozilla/5.0 (compatible; MarketIntelligenceSnapshot/1.0)"
}

CRYPTO_SYMBOLS = ["BTCUSDT", "ETHUSDT", "SOLUSDT", "XRPUSDT"]

TRADFI_TICKERS = {
    "SP500": "^GSPC",
    "NASDAQ": "^IXIC",
    "DOW": "^DJI",
    "VIX": "^VIX",
    "DXY": "DX-Y.NYB",
    "GOLD_FUT": "GC=F",
    "SILVER_FUT": "SI=F",
    "WTI_FUT": "CL=F",
    "BRENT_FUT": "BZ=F",
    "US10Y": "^TNX",
}


def http_get_json(url: str, timeout: int = 12) -> Any:
    req = urllib.request.Request(url, headers=HEADERS)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def ema(values: List[float], period: int) -> Optional[float]:
    if len(values) < period:
        return None
    k = 2.0 / (period + 1)
    result = sum(values[:period]) / period
    for v in values[period:]:
        result = v * k + result * (1.0 - k)
    return round(result, 6)


def rsi_wilder(closes: List[float], period: int = 14) -> Optional[float]:
    if len(closes) < period + 1:
        return None
    gains, losses = [], []
    for i in range(1, len(closes)):
        diff = closes[i] - closes[i - 1]
        gains.append(max(diff, 0.0))
        losses.append(max(-diff, 0.0))
    avg_gain = sum(gains[:period]) / period
    avg_loss = sum(losses[:period]) / period
    for i in range(period, len(gains)):
        avg_gain = (avg_gain * (period - 1) + gains[i]) / period
        avg_loss = (avg_loss * (period - 1) + losses[i]) / period
    if avg_loss == 0:
        return 100.0
    rs = avg_gain / avg_loss
    return round(100.0 - (100.0 / (1.0 + rs)), 2)


def atr_wilder(highs: List[float], lows: List[float], closes: List[float], period: int = 14) -> Optional[float]:
    if len(closes) < period + 1:
        return None
    trs = []
    for i in range(1, len(closes)):
        tr = max(
            highs[i] - lows[i],
            abs(highs[i] - closes[i - 1]),
            abs(lows[i] - closes[i - 1]),
        )
        trs.append(tr)
    val = sum(trs[:period]) / period
    for tr in trs[period:]:
        val = (val * (period - 1) + tr) / period
    return round(val, 6)


def calc_technicals(klines: List[List[Any]]) -> Dict[str, Any]:
    # Binance format: [open_time, open, high, low, close, volume, ...]
    highs = [float(k[2]) for k in klines]
    lows = [float(k[3]) for k in klines]
    closes = [float(k[4]) for k in klines]
    last_close = closes[-1]
    e10 = ema(closes, 10)
    e55 = ema(closes, 55)
    r14 = rsi_wilder(closes, 14)
    a14 = atr_wilder(highs, lows, closes, 14)

    window = min(20, len(highs))
    hi20 = max(highs[-window:])
    lo20 = min(lows[-window:])
    pos20 = round(((last_close - lo20) / (hi20 - lo20)) * 100, 1) if hi20 > lo20 else None

    bias = "NEUTRAL"
    if e10 is not None and e55 is not None:
        if last_close > e10 > e55:
            bias = "BULLISH"
        elif last_close < e10 < e55:
            bias = "BEARISH"

    return {
        "last_close": round(last_close, 4),
        "ema_10": round(e10, 4) if e10 is not None else None,
        "ema_55": round(e55, 4) if e55 is not None else None,
        "rsi_14": r14,
        "atr_14": round(a14, 4) if a14 is not None else None,
        "high_20": round(hi20, 4),
        "low_20": round(lo20, 4),
        "range_pos_pct": pos20,
        "trend_bias": bias,
    }


def fetch_binance_crypto(symbol: str) -> Dict[str, Any]:
    out: Dict[str, Any] = {
        "symbol": symbol,
        "source": "Binance Public API",
        "spot": None,
        "futures": None,
        "technicals_d1": None,
        "technicals_4h": None,
        "errors": [],
    }
    try:
        t = http_get_json(f"https://api.binance.com/api/v3/ticker/24hr?symbol={symbol}")
        out["spot"] = {
            "price": float(t["lastPrice"]),
            "change_24h_pct": round(float(t["priceChangePercent"]), 2),
            "high_24h": float(t["highPrice"]),
            "low_24h": float(t["lowPrice"]),
            "quote_volume_24h_usd": round(float(t["quoteVolume"]), 0),
        }
    except Exception as exc:
        out["errors"].append(f"spot: {exc}")

    try:
        prem = http_get_json(f"https://fapi.binance.com/fapi/v1/premiumIndex?symbol={symbol}")
        oi = http_get_json(f"https://fapi.binance.com/fapi/v1/openInterest?symbol={symbol}")
        mark = float(prem["markPrice"])
        oi_contracts = float(oi["openInterest"])
        fr = float(prem["lastFundingRate"])
        out["futures"] = {
            "mark_price": round(mark, 4),
            "funding_rate_pct": round(fr * 100, 5),
            "funding_annualized_pct": round(fr * 3 * 365 * 100, 2),
            "open_interest_contracts": round(oi_contracts, 4),
            "open_interest_usd": round(oi_contracts * mark, 0),
        }
    except Exception as exc:
        out["errors"].append(f"futures: {exc}")

    for interval, key in (("1d", "technicals_d1"), ("4h", "technicals_4h")):
        try:
            kl = http_get_json(
                f"https://api.binance.com/api/v3/klines?symbol={symbol}&interval={interval}&limit=120"
            )
            out[key] = calc_technicals(kl)
        except Exception as exc:
            out["errors"].append(f"{key}: {exc}")

    return out


def fetch_bybit_fallback(symbol: str) -> Dict[str, Any]:
    out: Dict[str, Any] = {
        "symbol": symbol,
        "source": "Bybit Public API (fallback)",
        "spot": None,
        "futures": None,
        "technicals_d1": None,
        "technicals_4h": None,
        "errors": [],
    }
    try:
        d = http_get_json(
            f"https://api.bybit.com/v5/market/tickers?category=linear&symbol={symbol}"
        )
        item = d["result"]["list"][0]
        last_p = float(item["lastPrice"])
        oi_val = float(item["openInterestValue"])
        fr = float(item["fundingRate"])
        out["futures"] = {
            "mark_price": float(item["markPrice"]),
            "funding_rate_pct": round(fr * 100, 5),
            "funding_annualized_pct": round(fr * 3 * 365 * 100, 2),
            "open_interest_contracts": float(item["openInterest"]),
            "open_interest_usd": round(oi_val, 0),
        }
        out["spot"] = {
            "price": last_p,
            "change_24h_pct": round(float(item["price24hPcnt"]) * 100, 2),
            "high_24h": float(item["highPrice24h"]),
            "low_24h": float(item["lowPrice24h"]),
            "quote_volume_24h_usd": round(float(item["turnover24h"]), 0),
        }
    except Exception as exc:
        out["errors"].append(f"bybit_ticker: {exc}")
    return out


def fetch_fear_and_greed() -> Dict[str, Any]:
    try:
        d = http_get_json("https://api.alternative.me/fng/?limit=2")
        cur = d["data"][0]
        prev = d["data"][1] if len(d["data"]) > 1 else None
        return {
            "status": "ok",
            "source": "Alternative.me",
            "value": int(cur["value"]),
            "classification": cur["value_classification"],
            "previous_value": int(prev["value"]) if prev else None,
            "timestamp_unix": cur["timestamp"],
        }
    except Exception as exc:
        return {"status": "error", "source": "Alternative.me", "value": None, "error": str(exc)}


def fetch_yahoo_ticker(name: str, ticker: str) -> Dict[str, Any]:
    encoded = urllib.parse.quote(ticker)
    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{encoded}?interval=1d&range=5d"
    try:
        data = http_get_json(url)
        meta = data["chart"]["result"][0]["meta"]
        price = meta.get("regularMarketPrice")
        prev = meta.get("chartPreviousClose") or meta.get("previousClose")
        chg_pct = round(((price - prev) / prev) * 100, 2) if (price is not None and prev) else None
        return {
            "name": name,
            "ticker": ticker,
            "source": "Yahoo Finance Chart API",
            "status": "ok",
            "price": round(float(price), 4) if price is not None else None,
            "prev_close": round(float(prev), 4) if prev is not None else None,
            "change_pct": chg_pct,
            "day_high": meta.get("regularMarketDayHigh"),
            "day_low": meta.get("regularMarketDayLow"),
            "currency": meta.get("currency"),
            "market_time_unix": meta.get("regularMarketTime"),
        }
    except Exception as exc:
        return {
            "name": name,
            "ticker": ticker,
            "source": "Yahoo Finance Chart API",
            "status": "error",
            "price": None,
            "error": str(exc),
        }


def build_snapshot() -> Dict[str, Any]:
    now_utc = datetime.now(timezone.utc)
    crypto: Dict[str, Any] = {}
    for sym in CRYPTO_SYMBOLS:
        res = fetch_binance_crypto(sym)
        if res["spot"] is None and res["futures"] is None:
            fb = fetch_bybit_fallback(sym)
            fb["errors"].extend(res["errors"])
            crypto[sym] = fb
        else:
            crypto[sym] = res

    tradfi = {name: fetch_yahoo_ticker(name, tk) for name, tk in TRADFI_TICKERS.items()}

    return {
        "schema_version": "1.0",
        "generated_at_utc": now_utc.isoformat(),
        "date_utc": now_utc.strftime("%Y-%m-%d"),
        "fear_and_greed": fetch_fear_and_greed(),
        "crypto": crypto,
        "tradfi": tradfi,
        "notes": "Null values mean endpoint unavailable; never fabricate missing metrics.",
    }


def main() -> int:
    out_dir = Path(os.environ.get("SNAPSHOT_OUT_DIR", "data"))
    hist_dir = out_dir / "history"
    hist_dir.mkdir(parents=True, exist_ok=True)

    snapshot = build_snapshot()
    dated_path = hist_dir / f"market_snapshot_{snapshot['date_utc']}.json"
    latest_path = out_dir / "market_snapshot_latest.json"

    payload = json.dumps(snapshot, indent=2, ensure_ascii=False)
    dated_path.write_text(payload, encoding="utf-8")
    latest_path.write_text(payload, encoding="utf-8")

    print(f"Saved: {latest_path}")
    print(f"Saved: {dated_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
