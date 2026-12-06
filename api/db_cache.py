import os
import time
import httpx

DB_URL = "https://raw.githubusercontent.com/Neon727/BeamNG-Mod-Index-API/main/databases/mods.db"
CACHE_PATH = "/tmp/mods.db"
CACHE_TTL_SECONDS = 3600  # Refresh every 1 hour

def get_db_path() -> str:
    """Return path to cached SQLite DB in /tmp, refreshing if missing or stale."""
    now = time.time()

    if os.path.exists(CACHE_PATH):
        age = now - os.path.getmtime(CACHE_PATH)
        if age < CACHE_TTL_SECONDS:
            return CACHE_PATH

    # Download to a unique temp file first, then atomically replace CACHE_PATH
    tmp_download = f"{CACHE_PATH}.{os.getpid()}.tmp"
    try:
        with httpx.Client(follow_redirects=True, timeout=20) as client:
            res = client.get(DB_URL)
            res.raise_for_status()
            with open(tmp_download, "wb") as f:
                f.write(res.content)
        
        os.replace(tmp_download, CACHE_PATH)
    except Exception:
        if os.path.exists(tmp_download):
            os.remove(tmp_download)
        # Fall back to stale cache if network fails instead of crashing
        if os.path.exists(CACHE_PATH):
            return CACHE_PATH
        raise

    return CACHE_PATH
