# Development Guide

This repository has three main parts:

- `api/main.py`: FastAPI service used by the hosted API.
- `scraper.py` and `detail_scraper.py`: listing and detail scrapers.
- `sdk/python`, `sdk/node`, and `sdk/go`: language clients.

## API

Install the API dependencies from the repository root:

```bash
python -m pip install -r api/requirements.txt
```

Create a local environment file or export these variables:

```bash
export GITHUB_REPO="Neon727/BeamNG-Mod-Index-API"
export DATABASE_URL="postgresql://..."
```

`GITHUB_REPO` identifies the repository and orphan `database` branch from which `api/main.py` downloads `mods.db`. `DATABASE_URL` is required at startup because the API initializes PostgreSQL tables for API keys and rate limits. Optional variables are `ADMIN_SECRET`, `TURNSTILE_SITE_KEY`, and `TURNSTILE_SECRET_KEY`.

Run the API:

```bash
python -m uvicorn api.main:app --reload
```

The API opens at `http://127.0.0.1:8000`. Swagger is at `/docs`.

## Scrapers

The scrapers use `databases/mods.db` and share the same `httpx` and `BeautifulSoup` dependencies installed for the API:

```bash
python -m pip install -r api/requirements.txt
python scraper.py
python detail_scraper.py
```

The listing scraper updates mod listings for the categories in `scraper.py`. The detail scraper reads pending or stale rows from the same SQLite database. Useful local overrides include:

```bash
DETAIL_LIMIT=50 \
DETAIL_REFRESH_DAYS=30 \
REQUEST_DELAY_SECONDS=2.0 \
python detail_scraper.py
```

Set `RESCRAPE_ALL=true` to mark existing detail rows stale and rebuild them. The GitHub Actions workflow is in `.github/workflows/scraper.yml`; it supplies `DETAIL_LIMIT=2000`, `REQUEST_DELAY_SECONDS=2.0`, and the rescrape flag by default.

Do not commit a generated `databases/mods.db` unless an intentional database update is part of the change. The scheduled workflow publishes the database to the orphan `database` branch and does not store it on the default branch.

## Python SDK

Install the SDK locally:

```bash
python -m pip install -e sdk/python
```

Compile-check the SDK and run tests from the repository root:

```bash
python -m py_compile sdk/python/beamng_api/*.py
pytest -q sdk/python
```

The CLI is registered as `beamng` and supports `search`, `get`, and `download`.

## Other SDKs

Node:

```bash
cd sdk/node
npm install
npm run build
```

Go:

```bash
cd sdk/go/beamng_api
go test ./...
```
