import asyncio
import json
import os
import re
import zipfile
from pathlib import Path
from beamng_api import AsyncBeamNGClient

MODS_DIR = Path("./downloaded_mods")
MANIFEST_PATH = MODS_DIR / "manifest.json"
MODS_DIR.mkdir(parents=True, exist_ok=True)


# ---------------------------------------------------------------------------
# 1. Auto-Generate manifest.json from Existing .zip Files
# ---------------------------------------------------------------------------
async def build_manifest_from_zips(client: AsyncBeamNGClient, mods_dir: Path) -> dict[int, str]:
    """
    Scans .zip files for BeamNG repository metadata (mod_info.json / info.json)
    or numeric IDs in filenames, then queries the API for their current versions.
    """
    detected_ids: set[int] = set()

    for zip_path in mods_dir.glob("*.zip"):
        # Check inside the zip for BeamNG repo metadata files
        try:
            with zipfile.ZipFile(zip_path, "r") as zf:
                for member in zf.namelist():
                    if member.endswith(("mod_info.json", "info.json")):
                        data = json.loads(zf.read(member).decode("utf-8", errors="ignore"))
                        raw_id = data.get("resource_id") or data.get("mod_id") or data.get("id")
                        if raw_id and str(raw_id).isdigit():
                            detected_ids.add(int(raw_id))
        except zipfile.BadZipFile:
            print(f"Skipping corrupted zip: {zip_path.name}")

        # Fallback: extract trailing numeric resource ID from filename (e.g. mod_name_12345.zip)
        match = re.search(r"[_-](\d{4,7})\.zip$", zip_path.name)
        if match:
            detected_ids.add(int(match.group(1)))

    manifest: dict[int, str] = {}
    for mod_id in detected_ids:
        try:
            mod = await client.get_mod(mod_id)
            version = (
                mod.details.current_version_name
                if mod.details and mod.details.current_version_name
                else "0.0.0"
            )
            manifest[mod_id] = version
            print(f"Indexed [{mod_id}] {mod.title} (v{version})")
        except Exception as exc:
            print(f"Could not look up mod ID {mod_id}: {exc}")

    return manifest


def load_manifest() -> dict[int, str]:
    if not MANIFEST_PATH.exists():
        return {}
    raw = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    return {int(mod_id): version for mod_id, version in raw.items()}


def save_manifest(manifest: dict[int, str]) -> None:
    MANIFEST_PATH.write_text(json.dumps(manifest, indent=2), encoding="utf-8")


# ---------------------------------------------------------------------------
# 2. Download with Retries & Isolated Error Handling
# ---------------------------------------------------------------------------
async def download_with_retry(
    client: AsyncBeamNGClient,
    mod,
    save_dir: Path,
    semaphore: asyncio.Semaphore,
    retries: int = 3,
    base_delay: float = 2.0,
) -> tuple[int, str | None]:
    """
    Downloads a single mod with exponential backoff retries.
    Returns (mod_id, new_version) on success, or raises after all attempts fail.
    """
    async with semaphore:
        for attempt in range(1, retries + 1):
            try:
                print(f"Downloading [{mod.id}] {mod.title} (attempt {attempt}/{retries})...")
                await client.download_mod(mod.id, str(save_dir))
                new_ver = mod.details.current_version_name if mod.details else None
                return mod.id, new_ver
            except Exception as exc:
                if attempt == retries:
                    raise RuntimeError(f"Failed [{mod.id}] {mod.title} after {retries} attempts: {exc}") from exc
                wait_time = base_delay * (2 ** (attempt - 1))
                print(f"Retry [{mod.id}] in {wait_time:.1f}s due to error: {exc}")
                await asyncio.sleep(wait_time)


# ---------------------------------------------------------------------------
# 3. Main Updater Workflow (with API Key Authentication)
# ---------------------------------------------------------------------------
async def main() -> None:
    # Pass your API key (from /keys) to unlock 120 requests/minute instead of 15/min.
    # If your SDK version uses a different parameter name (e.g. token=... or headers=...),
    # check `help(AsyncBeamNGClient.__init__)`.
    api_key = os.getenv("BEAMNG_API_KEY", "your_api_key_here")

    async with AsyncBeamNGClient(api_key=api_key) as client:
        local_mods = load_manifest()

        # Auto-generate manifest.json if it doesn't exist yet
        if not local_mods:
            print("No manifest.json found. Scanning existing .zip files...")
            local_mods = await build_manifest_from_zips(client, MODS_DIR)
            if not local_mods:
                print("No BeamNG repository mods detected in folder.")
                return
            save_manifest(local_mods)
            print(f"Generated manifest.json with {len(local_mods)} mod(s).")

        # Check for available updates
        print(f"\nChecking {len(local_mods)} mod(s) for updates...")
        outdated_mods = await client.sync_mods(local_mods)

        if not outdated_mods:
            print("All mods are up to date!")
            return

        print(f"Found {len(outdated_mods)} update(s). Starting concurrent downloads...")
        semaphore = asyncio.Semaphore(5)  # Safe concurrency with 120 req/min API key

        tasks = [
            download_with_retry(client, mod, MODS_DIR, semaphore, retries=3)
            for mod in outdated_mods
        ]

        # return_exceptions=True prevents one failed download from crashing the batch
        results = await asyncio.gather(*tasks, return_exceptions=True)

        succeeded = 0
        failed = 0
        for result in results:
            if isinstance(result, Exception):
                failed += 1
                print(f"[ERROR] {result}")
            else:
                mod_id, new_ver = result
                succeeded += 1
                if new_ver:
                    local_mods[mod_id] = new_ver

        # Save only the successfully updated versions back to manifest.json
        save_manifest(local_mods)
        print(f"\nFinished: {succeeded} updated, {failed} failed. manifest.json saved.")


if __name__ == "__main__":
    asyncio.run(main())
