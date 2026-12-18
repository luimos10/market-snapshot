#!/usr/bin/env python3
"""
Market Intelligence Snapshot Pipeline (Zero-API-Key, Pure Stdlib)
Works both locally (Chile / LATAM) AND on GitHub Actions US runners (handles HTTP 451/403 geo-blocks).

Sources:
- Crypto Spot + Klines (D1 & 4H):
  1) Binance Public API (when not geo-blocked)
  2) Kraken Public API (US-friendly fallback, full OHLC)
  3) Coinbase Exchange Public API (US-friendly fallback, spot + 24h stats + candles)
- Crypto Futures (Open Interest & Funding Rate):
  1) Binance Futures Public API (when not geo-blocked)
  2) Kraken Futures Public API (US-friendly fallback: PF_XBTUSD, PF_ETHUSD, PF_SOLUSD, PF_XRPUSD)
  3) Deribit Public API (fallback for BTC/ETH perpetuals)
- Crypto Fear & Greed Index: Alternative.me
- TradFi Indices, Metals, Oil, DXY & Yields: Yahoo Finance Chart API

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
    "User-Agent": "Mozilla/5.0 (compatible; MarketIntelligenceSnapshot/1.1)"
}

CRYPTO_SYMBOLS = [
    {
        "key": "BTCUSDT",
        "binance": "BTCUSDT",
        "coinbase": "BTC-USD",
        "kraken_spot": "XXBTZUSD",
        "kraken_ohlc": "XBTUSD",
        "kraken_fut": "PF_XBTUSD",
        "deribit": "BTC-PERPETUAL",
    },
    {
        "key": "ETHUSDT",
        "binance": "ETHUSDT",
        "coinbase": "ETH-USD",
        "kraken_spot": "XETHZUSD",
        "kraken_ohlc": "ETHUSD",
        "kraken_fut": "PF_ETHUSD",
        "deribit": "ETH-PERPETUAL",
    },
    {
        "key": "SOLUSDT",
        "binance": "SOLUSDT",
        "coinbase": "SOL-USD",
        "kraken_spot": "SOLUSD",
        "kraken_ohlc": "SOLUSD",
        "kraken_fut": "PF_SOLUSD",
        "deribit": None,
    },
    {
        "key": "XRPUSDT",
        "binance": "XRPUSDT",
        "coinbase": "XRP-USD",
        "kraken_spot": "XXRPZUSD",
        "kraken_ohlc": "XRPUSD",
        "kraken_fut": "PF_XRPUSD",
        "deribit": None,
    },
]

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


def calc_technicals_ohlc(highs: List[float], lows: List[float], closes: List[float]) -> Dict[str, Any]:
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


def fetch_kraken_futures_map() -> Dict[str, Any]:
    try:
        data = http_get_json("https://futures.kraken.com/derivatives/api/v3/tickers")
        tickers = data.get("tickers", [])
        return {t.get("symbol"): t for t in tickers if t.get("symbol")}
    except Exception:
        return {}


def fetch_crypto_asset(cfg: Dict[str, Optional[str]], kraken_fut_map: Dict[str, Any]) -> Dict[str, Any]:
    symbol = cfg["key"] or ""
    out: Dict[str, Any] = {
        "symbol": symbol,
        "spot_source": None,
        "futures_source": None,
        "spot": None,
        "futures": None,
        "technicals_d1": None,
        "technicals_4h": None,
        "errors": [],
    }

    # --- 1) SPOT ---
    try:
        t = http_get_json(f"https://api.binance.com/api/v3/ticker/24hr?symbol={cfg['binance']}")
        out["spot"] = {
            "price": float(t["lastPrice"]),
            "change_24h_pct": round(float(t["priceChangePercent"]), 2),
            "high_24h": float(t["highPrice"]),
            "low_24h": float(t["lowPrice"]),
            "quote_volume_24h_usd": round(float(t["quoteVolume"]), 0),
        }
        out["spot_source"] = "Binance Public API"
    except Exception as exc:
        out["errors"].append(f"binance_spot: {exc}")

    if out["spot"] is None and cfg["coinbase"]:
        try:
            st = http_get_json(f"https://api.exchange.coinbase.com/products/{cfg['coinbase']}/stats")
            last_p = float(st["last"])
            open_p = float(st["open"])
            vol = float(st["volume"])
            chg = round(((last_p - open_p) / open_p) * 100, 2) if open_p > 0 else None
            out["spot"] = {
                "price": last_p,
                "change_24h_pct": chg,
                "high_24h": float(st["high"]),
                "low_24h": float(st["low"]),
                "quote_volume_24h_usd": round(vol * last_p, 0),
            }
            out["spot_source"] = "Coinbase Exchange API"
        except Exception as exc:
            out["errors"].append(f"coinbase_spot: {exc}")

    if out["spot"] is None and cfg["kraken_spot"]:
        try:
            kr = http_get_json(f"https://api.kraken.com/0/public/Ticker?pair={cfg['kraken_spot']}")
            pair_data = next(iter(kr["result"].values()))
            last_p = float(pair_data["c"][0])
            open_p = float(pair_data["o"])
            vol_24h = float(pair_data["v"][1])
            chg = round(((last_p - open_p) / open_p) * 100, 2) if open_p > 0 else None
            out["spot"] = {
                "price": last_p,
                "change_24h_pct": chg,
                "high_24h": float(pair_data["h"][1]),
                "low_24h": float(pair_data["l"][1]),
                "quote_volume_24h_usd": round(vol_24h * last_p, 0),
            }
            out["spot_source"] = "Kraken Public API"
        except Exception as exc:
            out["errors"].append(f"kraken_spot: {exc}")

    # --- 2) FUTURES (Open Interest & Funding Rate) ---
    try:
        prem = http_get_json(f"https://fapi.binance.com/fapi/v1/premiumIndex?symbol={cfg['binance']}")
        oi = http_get_json(f"https://fapi.binance.com/fapi/v1/openInterest?symbol={cfg['binance']}")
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
        out["futures_source"] = "Binance Futures API"
    except Exception as exc:
        out["errors"].append(f"binance_futures: {exc}")

    if out["futures"] is None and cfg["kraken_fut"] in kraken_fut_map:
        try:
            kt = kraken_fut_map[cfg["kraken_fut"]]
            mark = float(kt["markPrice"])
            oi_contracts = float(kt["openInterest"])
            # Kraken Futures: use relativeFundingRate (1h decimal rate); fallback to fundingRate/markPrice
            if kt.get("relativeFundingRate") is not None:
                fr_rel = float(kt["relativeFundingRate"])
            elif mark > 0 and kt.get("fundingRate") is not None:
                fr_rel = float(kt["fundingRate"]) / mark
            else:
                fr_rel = 0.0
            fr_8h_pct = fr_rel * 8.0 * 100.0
            out["futures"] = {
                "mark_price": round(mark, 4),
                "funding_rate_pct": round(fr_8h_pct, 5),
                "funding_annualized_pct": round(fr_rel * 24.0 * 365.0 * 100.0, 2),
                "open_interest_contracts": round(oi_contracts, 4),
                "open_interest_usd": round(oi_contracts * mark, 0),
                "funding_basis": "8h normalized from Kraken 1h rate",
            }
            out["futures_source"] = "Kraken Futures API"
        except Exception as exc:
            out["errors"].append(f"kraken_futures: {exc}")

    if out["futures"] is None and cfg["deribit"]:
        try:
            dr = http_get_json(
                f"https://www.deribit.com/api/v2/public/ticker?instrument_name={cfg['deribit']}"
            )["result"]
            mark = float(dr["mark_price"])
            oi_usd = float(dr["open_interest"])
            fr_8h = float(dr.get("funding_8h", 0.0))
            out["futures"] = {
                "mark_price": round(mark, 4),
                "funding_rate_pct": round(fr_8h * 100.0, 5),
                "funding_annualized_pct": round(fr_8h * 3 * 365 * 100.0, 2),
                "open_interest_contracts": None,
                "open_interest_usd": round(oi_usd, 0),
            }
            out["futures_source"] = "Deribit Public API"
        except Exception as exc:
            out["errors"].append(f"deribit_futures: {exc}")

    # --- 3) TECHNICALS (D1 & 4H) ---
    for interval_b, interval_k, key in (("1d", 1440, "technicals_d1"), ("4h", 240, "technicals_4h")):
        try:
            kl = http_get_json(
                f"https://api.binance.com/api/v3/klines?symbol={cfg['binance']}&interval={interval_b}&limit=120"
            )
            highs = [float(k[2]) for k in kl]
            lows = [float(k[3]) for k in kl]
            closes = [float(k[4]) for k in kl]
            tech = calc_technicals_ohlc(highs, lows, closes)
            tech["source"] = "Binance Klines"
            out[key] = tech
        except Exception as exc:
            out["errors"].append(f"binance_{key}: {exc}")

        if out[key] is None and cfg["kraken_ohlc"]:
            try:
                kr_kl = http_get_json(
                    f"https://api.kraken.com/0/public/OHLC?pair={cfg['kraken_ohlc']}&interval={interval_k}"
                )
                rows = next(v for k, v in kr_kl["result"].items() if k != "last")
                rows = rows[-120:]
                # Kraken format: [time, open, high, low, close, vwap, volume, count]
                highs = [float(r[2]) for r in rows]
                lows = [float(r[3]) for r in rows]
                closes = [float(r[4]) for r in rows]
                tech = calc_technicals_ohlc(highs, lows, closes)
                tech["source"] = "Kraken OHLC"
                out[key] = tech
            except Exception as exc:
                out["errors"].append(f"kraken_{key}: {exc}")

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
    kraken_fut_map = fetch_kraken_futures_map()
    crypto: Dict[str, Any] = {}
    for cfg in CRYPTO_SYMBOLS:
        crypto[cfg["key"]] = fetch_crypto_asset(cfg, kraken_fut_map)

    tradfi = {name: fetch_yahoo_ticker(name, tk) for name, tk in TRADFI_TICKERS.items()}

    return {
        "schema_version": "1.1",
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
