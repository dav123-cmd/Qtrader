# QUANTUMTRADER X

A private, single-user trading research and paper-trading system for forex, crypto, stocks, commodities and indices.

**Paper money only. Live trading is not implemented. Nothing here is financial advice.** No strategy or model in this project has been shown to have a trading edge. The system exists to test ideas honestly and to say so when they fail.

## What it does

1. Collects market candles and quotes from public providers.
2. Analyses them with technical indicators and market structure.
3. Combines the evidence into a decision (BUY, SELL, HOLD or NO TRADE) with a trade plan.
4. Scans markets on a schedule, tracks every signal's outcome, and keeps score.
5. Lets you approve (or automate) paper trades, filled by a conservative simulator.
6. Enforces risk limits and a kill switch over everything.
7. Can send small orders to an Alpaca paper account, behind several locks.
8. Keeps a journal, backtests ideas, and reports what has and has not worked.

## Stack

Python, Django and Django REST Framework (function-based views), PostgreSQL, Celery with Redis, vanilla JavaScript, Chart.js, TradingView Lightweight Charts (live candles), Font Awesome icons, PySide6 (desktop client), Docker Compose with Caddy for deployment. Developed on Windows with PowerShell.

## How the pieces fit together

```
 Providers (Kraken, Yahoo)            Browser / Desktop app
        |                                      |
   market_data  ----> candles, quotes     dashboard (pages + JSON APIs)
        |
 technical_analysis ----> indicators, structure, multi-timeframe
        |
 prediction_engine, trading_strategies ----> validated models and strategies (optional evidence)
        |
 central_intelligence ----> Decision + trade plan + report
        |                         |
 market_scanner (hourly) ---------+---> signals tracker, notifications
        |
 risk_management (final authority: limits, sizing, kill switch)
        |
 paper_trading ----> proposals, approval, simulated fills, closes
        |                         |
 trading_bots (automation rules,  trading_journal (results)
   decision log, optional mirror)
        |
 trade_execution ----> Alpaca paper broker (long stock bracket orders only)
```

### From signal to paper order

1. **Scheduled scan** (Celery beat, hourly at minute 5): screens every active instrument cheaply, then fully analyses the top candidates.
2. **Decision**: the Central AI gathers evidence across timeframes, applies hard gates (sample data, stale data, no clear bias, market closed or blocked) and builds a trade plan with a stop and a target.
3. **Post-scan processing**: signals are registered for tracking, alerts are raised, and strong BUY or SELL results are proposed as paper positions.
4. **Risk engine**: every proposal is re-checked against your limits (daily loss, drawdown, open positions, correlation, loss streak, leverage). It can reduce the size or reject the trade.
5. **Approval**: with automation OFF, the proposal waits for your approval. With automation ON, an approved proposal becomes a working order automatically (subject to the bot rules).
6. **Fill**: the simulator fills at the next candle's open plus a spread, applies stops and targets candle by candle (stop wins if both are hit in one candle), and closes after at most 24 candles.
7. **Journal**: closed positions are recorded with the reasons the AI gave at entry.
8. **Optional Alpaca mirror**: for stocks only, while the US market is open, a scaled-down matching order can be sent to your Alpaca paper account.

## Main apps

| App | Purpose |
|---|---|
| `accounts` | Private login, TOTP two-factor, sessions, encrypted vault, audit log, throttles, security headers |
| `dashboard` | Pages, overview data, AI Performance, Integrations, system status, health endpoints |
| `market_data` | Provider abstraction (Kraken, Yahoo, sample), stored candles, validation, market sessions and holidays |
| `technical_analysis` | Indicators, market structure, volume and volatility, multi-timeframe votes |
| `central_intelligence` | Evidence gathering, decisions, reports, market modules |
| `forex_intelligence`, `crypto_intelligence`, `stocks_intelligence`, `commodities_intelligence`, `indices_intelligence` | Market-specific rules plugged into the Central AI |
| `prediction_engine` | Features, labels, walk-forward evaluation, model registry with checksums, monitoring |
| `trading_strategies` | Rule-based strategy families, variants and the validation scorecard |
| `market_scanner` | Hourly scan, ranking, signal outcome tracking |
| `risk_management` | Risk profiles, position sizing, exposure, kill switch |
| `paper_trading` | Proposals, approvals, simulated fills, automation switch |
| `trading_bots` | Automation rules, decision log, pipeline view, Alpaca mirror |
| `trade_execution` | Alpaca paper client, safety gates, order log, reconciliation |
| `trading_journal` | Journal entries and summaries |
| `backtesting` | Portfolio replay and walk-forward backtests (own Celery queue) |
| `ai_chatbot`, `ai_memory` | Rule-based chat with an optional Claude responder, notes and conversation memory |
| `notifications` | In-app alerts and optional email |
| `desktop_app` | JSON sign-in API used by the desktop client |
| `desktop/` (not a Django app) | PySide6 client |

## Running it locally (Windows, PowerShell)

Prerequisites: Python (match the version in `Dockerfile`), PostgreSQL, Docker Desktop (for Redis), Git.

```powershell
python -m venv venv
.\venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

Create `.env` in the project root. Check the exact names against `config/settings.py`.

| Variable | Meaning |
|---|---|
| `SECRET_KEY`, `DEBUG`, `ALLOWED_HOSTS` | Standard Django settings |
| `DB_NAME`, `DB_USER`, `DB_PASSWORD`, `DB_HOST`, `DB_PORT` | PostgreSQL connection |
| `REDIS_URL` | Celery broker (default `redis://localhost:6379/0`) |
| `CACHE_BACKEND` | Set to `redis` whenever you run Celery, so the web app can see the worker's heartbeat |
| `FIELD_ENCRYPTION_KEY` | Encrypts vault secrets and 2FA secrets. Create with `python manage.py generate_encryption_key` and back it up separately from database backups |
| `REQUIRE_2FA` | Defaults to true |
| `ANTHROPIC_API_KEY`, `CHATBOT_RESPONDER`, `CLAUDE_MODEL` | Optional Claude responder for the chatbot |
| `BROKER_ORDERS_ENABLED` | Defaults to false. Must be true before any broker order can be sent |
| `BROKER_TIME_IN_FORCE` | `gtc` (default) or `day` for Alpaca bracket orders |
| `CSP_ENFORCE`, `HTTPS_ENABLED`, `BEHIND_PROXY`, `CSRF_TRUSTED_ORIGINS`, `BACKUP_DIR`, `LOG_LEVEL` | Production options (see Deployment) |

First run:

```powershell
python manage.py migrate
python manage.py createsuperuser
python manage.py seed_instruments
python manage.py collect_history      # real candles for analysis and models
python manage.py runserver
```

Open http://127.0.0.1:8000, sign in, and set up two-factor authentication on the Settings page. Save the recovery codes.

### Background jobs (three more terminals)

```powershell
docker compose up -d                                   # Redis
celery -A config worker -l info --pool=solo            # runs tasks (Windows needs --pool=solo)
celery -A config beat -l info                          # schedules tasks
```

Restart the worker and beat after any code change. Then check `python manage.py scheduler_check`.

Scheduled jobs: hourly scan (minute 5), signal outcome tracking (minute 20), paper position processing (minute 10), broker sync (every 5 minutes), heartbeat (every minute).

## Useful commands

`seed_instruments`, `collect_history`, `build_dataset`, `evaluate_baselines`, `train_model`, `monitor_models`, `evaluate_strategies`, `run_backtest`, `run_scan`, `rebuild_memory`, `sync_brokers`, `broker_check`, `scheduler_check`, `preflight`, `generate_encryption_key`, `rotate_encryption_key`, `reset_2fa`. Run `python manage.py help` for the full list.

## Safety model

- **Paper only.** The broker client refuses any URL except Alpaca's paper endpoint.
- **Two-factor required** for the whole site, including `/admin/`.
- **Typed phrase plus a fresh authenticator code** to turn on: broker paper orders, bot automation, and the Alpaca mirror. Each is off by default.
- **Risk engine and kill switch** override everything, including bots.
- **Hard caps** on every Alpaca order: shares, order value, risk at the stop, and orders per day. Long stock orders only.
- **Secrets** are encrypted at rest and never shown again after saving.
- **The live chart is display only.** Analysis, scans and models use closed candles only.

## Deployment

`docker-compose.prod.yml` runs PostgreSQL, Redis, the web app (gunicorn and WhiteNoise), two Celery workers, beat, a nightly verified database backup, and Caddy. Use `deploy\qtx.ps1` (`init`, `up`, `preflight`, `backup-now`, `restore`). Production settings refuse to start with a weak secret key, a wildcard host list, or no encryption key. Back up `.env.prod` and the encryption key separately from database backups, and keep a copy of the backups off the machine.

## Testing

```powershell
python manage.py test                      # server, from the project root
cd desktop; python -m unittest discover -s tests -v    # desktop client, in its own venv
```

## Troubleshooting

| Symptom | Likely cause and fix |
|---|---|
| Central AI shows Standby, not Online | The web app cannot see the worker heartbeat. Set `CACHE_BACKEND=redis`, make sure beat has a `heartbeat` entry, restart everything, and run `python manage.py scheduler_check` |
| Run scan now returns 503 | Redis or the Celery worker is not running |
| No orders from the bot | Check Trading Bots, "Last scan: what the bot decided". Most scans legitimately produce none |
| Prices look old on stocks, forex, indices | Yahoo is unofficial and often delayed. Crypto is real time |
| Locked out of 2FA | `python manage.py reset_2fa <username>`, then set it up again |
| Page content missing | Press F12 and read the first red console error. A CSP message names the blocked host |

## Honest limits

- Forward testing is the only evidence that matters. About 100 paper trades is the minimum before judging anything.
- Spread and slippage are approximations. The Alpaca mirror records real paper slippage so you can compare.
- yfinance is an unofficial data source for personal and research use.
- Claude API requests send data to Anthropic. Check its terms before enabling the responder.
- Risk defaults and paper cost assumptions are reasoned choices, not validated findings.
