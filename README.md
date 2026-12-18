# Market Snapshot Pipeline (Datos Exactos)

Script en Python **sin librerías externas** (solo librería estándar) que descarga datos reales y verificables para alimentar tus reportes diarios sin alucinaciones.

## Qué captura
- **Cripto (`BTC`, `ETH`, `SOL`, `XRP`):**
  - Spot: precio, variación 24h, máximo/mínimo y volumen USD.
  - Futuros perpetuos: **Open Interest** (contratos y USD), **Funding Rate** (actual y anualizado) y mark price (Binance con fallback automático a Bybit).
  - Indicadores técnicos calculados desde velas reales **D1 y 4H**: `EMA 10`, `EMA 55`, `RSI (14)`, `ATR (14)`, máximo/mínimo de 20 velas, posición en rango y sesgo (`BULLISH` / `BEARISH` / `NEUTRAL`).
- **Sentimiento:** *Crypto Fear & Greed Index* (Alternative.me).
- **TradFi y commodities:** S&P 500, Nasdaq Composite, Dow Jones, VIX, DXY, Oro (futuros), Plata (futuros), WTI, Brent y US 10Y (Yahoo Finance Chart API).
- **Regla estricta anti-alucinación:** Si una fuente falla, el campo queda en `null` junto con el error exacto (nunca inventa cifras).

## Probar en tu PC
```powershell
cd C:\Users\luimo\Projects\reportes\snapshot_pipeline
python fetch_market_snapshot.py
```
Generará:
- `data/market_snapshot_latest.json`
- `data/history/market_snapshot_YYYY-MM-DD.json`

## Automatizar en la nube (GitHub Actions)
1. Sube esta carpeta a un repositorio de GitHub (puedes crear uno nuevo o integrarlo a tu repo `MarketBrief`).
2. El workflow `.github/workflows/daily_snapshot.yml` corre todos los días a las **12:00 UTC** (~09:00 AM Chile / 07:00 AM NY) y actualiza `data/market_snapshot_latest.json`.
3. Si el repo es público (o usas un enlace raw), puedes compartir esa URL o copiar el JSON a tu carpeta `Reportes Mercados Financieros` en Drive para que tus tareas programadas de Gemini lean **números exactos** cada mañana.
