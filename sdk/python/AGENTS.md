# AGENTS.md

## Project Overview
This repository contains the Python SDK for the BeamNG Mod Index API under `sdk/python/beamng_api`. It provides synchronous (`BeamNGClient`) and asynchronous (`AsyncBeamNGClient`) clients built on `httpx`, Pydantic models in `.models`, custom exceptions in `.exceptions`, and a CLI in `cli.py`.

**Scope:** Unless explicitly asked, only edit files under `sdk/python/beamng_api` (plus its tests and `pyproject.toml` when versioning). Do not modify API server routes, scraper, database files, or GitHub Actions.

## Commands
- Compile check: `python -m py_compile sdk/python/beamng_api/*.py`
- Tests: `pytest -q`
- Local editable install: `pip install -e .`

## Architecture & Conventions
- **Transport:** `httpx` only. Both clients accept `api_key` and `base_url`; `base_url` is origin-only with any trailing `/` stripped.
- **API key secrecy:** `X-API-Key` may only go to `self.base_url` via the session client. Never send it to external download or screenshot hosts — use `_DOWNLOAD_HEADERS` with a dedicated `httpx.Client` / `AsyncClient`.
- **Sync & Async Parity:** Keep public method names, signatures, return types, and behavior consistent across both clients when adding or updating features. Async iterators are `AsyncGenerator`.
- **Shared Helpers:** Pure transport-independent logic lives at module level: `_sanitize_filename`, `_filter_and_sort_mods`, `_is_outdated`, `_write_mods_csv`, `_write_bytes`, plus `_DOWNLOAD_HEADERS` and `_DOWNLOAD_TIMEOUT`. Extend these instead of duplicating logic in both clients.
- **Error Contract:** Wrap transport/HTTP/download failures in `BeamNGError`, `BeamNGNotFoundError`, or `BeamNGRateLimitError`. Do not leak raw `httpx.HTTPStatusError` or `httpx.RequestError` from public client methods.
- **Categories:** `Categories.ALL` and `CategoryLiteral` in `models.py` must match the live `GET /categories` response. Validate category inputs via `Categories.require()`; do not duplicate category lists elsewhere.
- **Rate limits:** Anonymous 15/min, API key 120/min. Honor `Retry-After` on 429 (sleep capped at 60s), keep bounded retries/backoff for `RequestError` and 5xx. Do not remove `delay`/`max_concurrency` pacing in `sync_mods`.
- **Downloads:** Dedicated `httpx` client with browser-like UA, follow redirects, explicit `_DOWNLOAD_TIMEOUT`. Stream with `iter_raw`/`aiter_raw`, reject `text/html` responses (challenge/login pages), and never attach `X-API-Key`.
- **Caching:** `BeamNGClient._cache` is guarded by `self._cache_lock`; never hold the lock during network calls. `AsyncBeamNGClient._cache` is event-loop-bound and unguarded (do not share across loops).

## What To Do
- **Atomic downloads:** Stream to a temp `.part` file in `save_directory`, `flush` + `os.fsync`, then `os.replace()` only on success. Remove the temp file on any failure. Keep this pattern in both clients.
- **Respect rate limits and retries:** Honor `Retry-After` headers on `429` and keep bounded retries/backoff for transient `RequestError` and `5xx` errors. Cap `Retry-After` sleeps at 60s.
- **Offload blocking I/O in async methods:** Use `loop.run_in_executor` for file writes (CSV export, screenshot saves). If touching `AsyncBeamNGClient.download_mod`, consider batching/offloading chunk writes and `fsync` so the event loop is not blocked on large zips.
- **Use a dedicated client for screenshot fetches:** Both `download_screenshots` methods should fetch via a dedicated download `httpx` client with `_DOWNLOAD_HEADERS` (not `self.client`), so `X-API-Key` is never sent to external hosts.
- **Bound loops and recursion:** Pagination, `get_random_mod`, and retry loops must have explicit upper bounds and a `BeamNGError` on exhaustion.
- **Test behavior and edge cases:** Add/update tests for `base_url` overrides, `404`/`429`/`5xx`, cache hits/bypasses, partial-download cleanup, category typo validation, and `find_mods` filtering/sorting.

## What Not To Do
- **Do NOT add new HTTP or heavy third-party dependencies** without explicit approval (`httpx`, `pydantic`, `tqdm` are existing).
- **Do NOT leave partial or corrupt output files** on disk when a download times out, errors, or is interrupted.
- **Do NOT expose internal helpers or raw HTTP response objects** as public SDK surface.
- **Do NOT introduce speculative abstractions, base classes, or wrapper layers** for single-use logic.
- **Do NOT leave dead code, unused imports, or commented-out blocks** behind.
- **Do NOT break existing public method signatures or return types** without a deliberate versioning decision.
- **Do NOT edit API server, scraper, CI, or database code** unless explicitly asked.
- **Do NOT send `X-API-Key` to non-API hosts.**

## Release / Versioning
- Bump the version in `pyproject.toml` and the `User-Agent` strings in **both** clients (`BeamNG-Python-SDK/<version>` and `Async-BeamNG-Python-SDK/<version>`).
- Tag `vX.Y.Z` triggers auto-publish to PyPI. Never reuse a PyPI version — bump instead.
- Release notes follow `vX.Y.Z — <short summary>` with sections: What's new / Fixes / Files changed / Upgrade.

## CLI (`cli.py`)
- Commands: `search`, `get`, `download`. Keep flags and output backwards-compatible.
- `download` passes a `progress_callback` printing MiB / percent and does not rely on tqdm rendering (tqdm can display `0.00iB` in Codespaces).

## Known Follow-ups
- `download_screenshots` (sync + async) still uses `self.client` — switch to a dedicated download client with `_DOWNLOAD_HEADERS` to avoid sending `X-API-Key` to screenshot hosts.
- `AsyncBeamNGClient.download_mod` performs per-chunk `write()` and `fsync()` on the event loop — batch/offload when convenient.
- Sync and async `User-Agent` strings differ (`BeamNG-Python-SDK/` vs `Async-BeamNG-Python-SDK/`) — align if unintended.
