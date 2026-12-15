# AGENTS.md

## Project Overview
This repository provides a Python SDK for the BeamNG API with both synchronous (`BeamNGClient`) and asynchronous (`AsyncBeamNGClient`) clients built on `httpx`, Pydantic/data models in `.models`, and custom exceptions in `.exceptions`.

## Architecture & Conventions
- **Transport:** Use `httpx` only for HTTP requests. Support configurable `base_url` (with trailing `/` normalized) and `api_key` on both sync and async clients.
- **Sync & Async Parity:** Keep public method names, signatures, return types, and behavior consistent across `BeamNGClient` and `AsyncBeamNGClient` whenever adding or updating features.
- **Shared Helpers:** Extract pure, transport-independent logic (filename sanitization, filtering/sorting, version comparison, CSV serialization) into module-level helpers rather than duplicating logic inside client methods.
- **Error Contract:** Wrap transport/HTTP/download failures in `BeamNGError`, `BeamNGNotFoundError`, or `BeamNGRateLimitError`. Do not leak raw `httpx.HTTPStatusError` or `httpx.RequestError` from public client methods.

## What To Do
- **Lock `BeamNGClient` cache access:** Always guard reads and writes to `BeamNGClient._cache` with `self._cache_lock` without holding the lock during network calls.
- **Use atomic temp-file writes for downloads:** Write streamed downloads (`download_mod`) to a temporary `.part` file in `save_directory`, flush/fsync, and atomically rename with `os.replace()` only after completion. Clean up `.part` files on failure.
- **Respect rate limits and retries:** Honor `Retry-After` headers on `429` responses and keep bounded retries/backoff for transient `RequestError` and `5xx` errors.
- **Offload blocking I/O in async methods:** Use `loop.run_in_executor` for file writes (such as CSV export or screenshot files) inside `AsyncBeamNGClient`.
- **Bound loops and recursion:** Ensure pagination, random sampling (`get_random_mod`), and retry loops have explicit upper bounds and termination conditions.
- **Test behavior and edge cases:** Add or update tests covering `base_url` overrides, `404`/`429`/`5xx` handling, cache hits/bypasses, and partial-download cleanup.

## What Not To Do
- **Do NOT add new HTTP or heavy third-party dependencies** without explicit approval.
- **Do NOT leave partial or corrupt output files** on disk when a download times out, errors, or is interrupted.
- **Do NOT expose internal helpers or raw HTTP response objects** as part of the public SDK surface.
- **Do NOT introduce speculative abstractions, base classes, or wrapper layers** for single-use logic.
- **Do NOT leave dead code, unused imports, or commented-out blocks** behind after refactoring.
- **Do NOT break existing public method signatures or return types** without a deliberate versioning decision.