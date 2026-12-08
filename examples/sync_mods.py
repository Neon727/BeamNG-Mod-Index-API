import json
import re
import zipfile
from pathlib import Path
from typing import Optional, Tuple

# need beamng-mod-api-wrapper for this
from beamng_api import BeamNGClient

# Update this path to your BeamNG.drive mods folder
MODS_DIR = Path("./mods")

# Regex patterns to extract a mod ID and optional version from .zip filenames.
ID_PATTERNS = [
    re.compile(r"(?:^|[_-])(\d{3,8})(?:[_-]|\.zip$)", re.IGNORECASE),
    re.compile(r"(\d{3,8})"),
]
VERSION_PATTERN = re.compile(r"[vV]?(\d+(?:\.\d+){1,3})")

def extract_mod_metadata(zip_path: Path) -> Tuple[Optional[int], Optional[str]]:
    """Extract (mod_id, version) from a .zip filename or optional info.json inside it."""
    stem = zip_path.stem
    mod_id = None
    version = None

    for pattern in ID_PATTERNS:
        match = pattern.search(stem)
        if match:
            mod_id = int(match.group(1))
            break

    version_match = VERSION_PATTERN.search(stem)
    if version_match:
        version = version_match.group(1)

    # Optional fallback: inspect info.json inside the archive if present
    try:
        with zipfile.ZipFile(zip_path, "r") as zf:
            info_candidates = [
                name for name in zf.namelist() if name.lower().endswith("info.json")
            ]
            if info_candidates:
                raw_data = json.loads(zf.read(info_candidates[0]).decode("utf-8", errors="ignore"))
                if isinstance(raw_data, dict):
                    if not version and raw_data.get("version"):
                        version = str(raw_data["version"])
                    if mod_id is None:
                        for key in ("mod_id", "repo_id", "resource_id", "id"):
                            if str(raw_data.get(key, "")).isdigit():
                                mod_id = int(raw_data[key])
                                break
    except (zipfile.BadZipFile, OSError, json.JSONDecodeError):
        pass

    return mod_id, version


def scan_and_check_mods(mods_dir: Path, auto_download: bool = False):
    if not mods_dir.exists() or not mods_dir.is_dir():
        print(f"Mods directory not found: {mods_dir}")
        return

    zip_files = sorted(mods_dir.glob("*.zip"))
    if not zip_files:
        print(f"No .zip files found in {mods_dir}")
        return

    client = BeamNGClient()
    outdated_mods = []

    print(f"Scanning {len(zip_files)} .zip file(s) in {mods_dir}...\n")

    for zip_path in zip_files:
        mod_id, local_version = extract_mod_metadata(zip_path)

        if mod_id is None:
            print(f"[SKIPPED] {zip_path.name} — could not detect a mod ID")
            continue

        if not local_version:
            print(f"[NO VERSION] {zip_path.name} (ID: {mod_id}) — no version detected to compare")
            continue

        try:
            if client.is_mod_outdated(mod_id=mod_id, local_version=local_version):
                # Note: SDK returns a Pydantic model now, so we can use dot notation
                mod_info = client.get_mod(mod_id)
                title = mod_info.title
                
                print(f"[OUTDATED] {title} (ID: {mod_id}) — local v{local_version} ({zip_path.name})")
                outdated_mods.append((mod_id, title, zip_path.name))

                if auto_download:
                    print(f" Downloading update for {title} to {mods_dir}...")
                    client.download_mod(mod_id, save_directory=str(mods_dir))
            else:
                print(f"[UP TO DATE] {zip_path.name} (ID: {mod_id}) — v{local_version}")

        except Exception as exc:
            print(f"[ERROR] {zip_path.name} (ID: {mod_id}): {exc}")

    print(f"\nScan complete. {len(outdated_mods)} outdated mod(s) found.")
    return outdated_mods


if __name__ == "__main__":
    scan_and_check_mods(MODS_DIR, auto_download=False)
