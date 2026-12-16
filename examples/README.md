# Examples

Ready-to-run scripts showing how to use `beamng-mod-api-wrapper` against the BeamNG Mod Index API (`https://beamng-api.neondoesstuff.com`).

## Prerequisites

Install the SDK in editable mode from its package directory:

```bash
python -m pip install -e sdk/python
```

Or download it directly from PyPI:

```bash
pip install beamng-mod-api-wrapper
```

Optionally set your API key as an environment variable for higher rate limits (120 req/min with a key vs. 15 req/min anonymous):

```bash
export BEAMNG_API_KEY="your_api_key_here"
```

## Included Scripts

* **`basic_search.py`** — Basic search and querying examples using the SDK.
* **`sync_mods.py`** — Checks local mods against current versions to find updates.
* **`advanced_mod_manager.py`** — More full-featured mod management workflows built on the client.
* **`bulk_download_mods.py`** — Downloads multiple mods in bulk with progress tracking.
* **`async_concurrent_downloader.py`** — Concurrent async workflows using `AsyncBeamNGClient`.
* **`data_analytics.py`** — Stats, category breakdowns, and data/export examples.
* **`discord_bot.py`** — Example Discord bot integration powered by the SDK.

## Running an Example

```bash
python examples/basic_search.py
```

## Notes & Tips

* **User-Agents:** Requests automatically send `User-Agent: BeamNG-Python-SDK/*`.
* **Filtering out automation:** `automation` makes up the bulk of indexed mods; use category filters or `exclude_category="automation"` when browsing non-automation mods.
* **Rate limits:** Keep test loops small without an API key or when running concurrent/bulk scripts so you don't hit `429` responses.