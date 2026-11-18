# Claude dashboard

The dashboard of the autonomous trading desk, all in this folder:

- `web.py` + `index.html`, `app.js`, `styles.css`: the page and its chart data (`/api/bars`)
- `server.py`: the API (state, permission, session, review, cancel, emergency stop; token on every action)
- `engine.py`: market data, the account, the stop watchdog, and the watcher that wakes Claude

Run it from the repository root:

```bash
autotrader/.venv/bin/python -m autotrader.dashboard
```

It opens on `http://127.0.0.1:8766`. Use `--port` to choose another local
port and `--no-browser` to prevent opening a browser automatically.

Only one copy can run: the instance lock refuses a second one. Stop it with Ctrl+C
(that cancels resting limit orders; a killed process cannot).

The UI has seven client-side routes: command, markets, positions, brain,
research, performance, and system. Data refreshes from the existing
`/api/state` endpoint every five seconds. All state-changing calls continue
to require the server-generated `X-Token` value.

The main trading chart requests Binance bars from `/api/bars` (the closed bars plus
the candle still forming, refreshed every 15 seconds) and renders them on an HTML Canvas. It supports 15-minute, one-hour,
four-hour and daily bars; wheel zoom; drag pan; crosshair OHLC/volume values;
EMA 20/50/200; volume; and entry, stop, target and liquidation overlays. It
does not depend on a plotting framework or a chart CDN.

Safety: switching to the LIVE account needs `LIVE` typed exactly, and the server
refuses until the live path is built.
No fonts or scripts are loaded from the internet.
