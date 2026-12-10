import json
import os
import sqlite3
import time
from datetime import datetime, timezone
import httpx

REPO_DB_PATH = "databases/mods.db"

# How many mod pages to enrich per GitHub Actions run.
DETAIL_LIMIT = int(os.getenv("DETAIL_LIMIT", "50"))

# Re-verify existing detail rows after this many days.
DETAIL_REFRESH_DAYS = int(os.getenv("DETAIL_REFRESH_DAYS", "30"))

# Delay between requests in seconds. Keep this polite.
REQUEST_DELAY_SECONDS = float(os.getenv("REQUEST_DELAY_SECONDS", "2.0"))

# Set RESCRAPE_ALL=1 (workflow_dispatch input or env) to force a full
# rebuild of every detail row with the current extraction logic.
RESCRAPE_ALL = os.getenv("RESCRAPE_ALL", "").strip().lower() in {"1", "true", "yes"}

# Sentinel timestamp meaning "definitely stale" for the pending query.
STALE_SENTINEL = "1970-01-01T00:00:00+00:00"

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
    "Accept": "application/json", # We want JSON now!
}


def init_detail_table(conn):
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS scraper_meta (
            key TEXT PRIMARY KEY,
            value TEXT
        )
        """
    )

    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS mod_details (
            id INTEGER PRIMARY KEY,
            unique_id TEXT,
            featured INTEGER DEFAULT 0,
            subscriptions INTEGER DEFAULT 0,
            first_release_date TEXT,
            last_update_date TEXT,
            rating_average REAL,
            rating_count INTEGER,
            current_version_name TEXT,
            current_version_released_at TEXT,
            current_version_downloads INTEGER,
            current_version_rating_average REAL,
            current_version_rating_count INTEGER,
            screenshots_json TEXT,
            videos_json TEXT,
            tags_json TEXT,
            download_url TEXT,
            scraped_at TEXT
        )
        """
    )
    conn.commit()

    # Safe schema migration for existing DBs: add download_url if missing
    cursor = conn.cursor()
    cursor.execute("PRAGMA table_info(mod_details)")
    columns = [info[1] for info in cursor.fetchall()]
    
    if "download_url" not in columns:
        print("Migrating mod_details schema: adding download_url column...")
        conn.execute("ALTER TABLE mod_details ADD COLUMN download_url TEXT")
        conn.commit()

    # Migrate legacy schema: older versions created scraped_at NOT NULL,
    # which breaks staleness resets. SQLite can't ALTER a column, so we
    # rebuild the table once if needed.
    schema = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type='table' AND name='mod_details'"
    ).fetchone()

    if schema and "NOT NULL" in schema[0].split("scraped_at")[-1]:
        print("Migrating mod_details schema (dropping NOT NULL on scraped_at)...")
        conn.executescript(
            """
            PRAGMA foreign_keys=OFF;
            BEGIN;
            CREATE TABLE mod_details_new (
                id INTEGER PRIMARY KEY,
                unique_id TEXT,
                featured INTEGER DEFAULT 0,
                subscriptions INTEGER DEFAULT 0,
                first_release_date TEXT,
                last_update_date TEXT,
                rating_average REAL,
                rating_count INTEGER,
                current_version_name TEXT,
                current_version_released_at TEXT,
                current_version_downloads INTEGER,
                current_version_rating_average REAL,
                current_version_rating_count INTEGER,
                screenshots_json TEXT,
                videos_json TEXT,
                tags_json TEXT,
                download_url TEXT,
                scraped_at TEXT
            );
            INSERT INTO mod_details_new SELECT * FROM mod_details;
            DROP TABLE mod_details;
            ALTER TABLE mod_details_new RENAME TO mod_details;
            COMMIT;
            PRAGMA foreign_keys=ON;
            """
        )
        conn.commit()
        print("Schema migrated.")


def apply_rescrape_flag(conn):
    if not RESCRAPE_ALL:
        return

    row = conn.execute(
        "SELECT value FROM scraper_meta WHERE key = 'last_full_rescrape'"
    ).fetchone()

    already_done = row and row[0] == "applied"
    if already_done:
        print("Full re-scrape already applied previously; skipping.")
        return

    conn.execute(
        "UPDATE mod_details SET scraped_at = ?", (STALE_SENTINEL,)
    )
    conn.commit()

    conn.execute("DELETE FROM scraper_meta WHERE key = 'last_full_rescrape'")
    conn.commit()

    print("Applied full re-scrape flag (all rows marked stale).")


def scrape_detail_page(client, mod_id, mod_url):
    """
    TODO: REWRITE THIS FOR THE NEW API.
    
    When the new UI drops, you will likely hit an endpoint like:
    `https://www.beamng.com/api/resources/{mod_id}`
    
    And get back a beautiful JSON object. No more BeautifulSoup!
    """
    
    # --- OLD LOGIC (Will break) ---
    # response = client.get(mod_url)
    # response.raise_for_status()
    # soup = BeautifulSoup(response.text, "html.parser")
    # ... 50 lines of regex ...
    
    # --- NEW LOGIC (Draft) ---
    # For now, this is a placeholder to show what it will look like:
    
    # api_url = f"https://www.beamng.com/api/resources/{mod_id}"
    # response = client.get(api_url)
    # response.raise_for_status()
    # data = response.json()
    
    # Mocking the JSON response structure for the draft:
    data = {
        "unique_id": "XYZ123",
        "featured": 0,
        "subscriptions": 0,
        "first_release_date": None,
        "last_update_date": None,
        "rating_average": None,
        "rating_count": 0,
        "current_version": {
            "name": "1.0",
            "released_at": None,
            "downloads": 0,
            "rating_average": None,
            "rating_count": 0,
        },
        "screenshots": [],
        "videos": [],
        "tags": [],
        "download_url": None
    }

    return {
        "unique_id": data.get("unique_id"),
        "featured": data.get("featured", 0),
        "subscriptions": data.get("subscriptions", 0),
        "first_release_date": data.get("first_release_date"),
        "last_update_date": data.get("last_update_date"),
        "rating_average": data.get("rating_average"),
        "rating_count": data.get("rating_count", 0),
        "current_version_name": data.get("current_version", {}).get("name"),
        "current_version_released_at": data.get("current_version", {}).get("released_at"),
        "current_version_downloads": data.get("current_version", {}).get("downloads"),
        "current_version_rating_average": data.get("current_version", {}).get("rating_average"),
        "current_version_rating_count": data.get("current_version", {}).get("rating_count"),
        "screenshots_json": json.dumps(data.get("screenshots", [])),
        "videos_json": json.dumps(data.get("videos", [])),
        "tags_json": json.dumps(data.get("tags", [])),
        "download_url": data.get("download_url"),
        "scraped_at": datetime.now(timezone.utc).isoformat(),
    }


def get_pending_mod_ids(conn, limit):
    """Tiers 0-3 logic remains exactly the same."""
    cursor = conn.cursor()
    cursor.execute(
        """
        SELECT m.id, m.mod_url
        FROM mods AS m
        LEFT JOIN mod_details AS d ON d.id = m.id
        WHERE
            m.mod_url IS NOT NULL
            AND m.mod_url != ''
            AND (
                m.mod_url LIKE 'https://www.beamng.com/resources/%'
                OR m.mod_url LIKE 'https://beamng.com/resources/%'
            )
            AND (
                d.scraped_at IS NULL
                OR d.scraped_at = ?
                OR julianday('now') - julianday(d.scraped_at) >= ?
                OR d.first_release_date IS NULL
                OR d.last_update_date IS NULL
                OR d.rating_average IS NULL
                OR d.subscriptions = 0
                OR d.tags_json IS NULL
                OR d.tags_json IN ('[]', 'null')
                OR d.current_version_name IS NULL
                OR d.download_url IS NULL 
            )
        ORDER BY
            CASE
                WHEN d.scraped_at IS NULL OR d.scraped_at = ? THEN 0 ELSE 1
            END,
            CASE
                WHEN d.first_release_date IS NULL
                  OR d.last_update_date IS NULL
                  OR d.rating_average IS NULL
                  OR d.subscriptions = 0
                  OR d.tags_json IS NULL
                  OR d.tags_json IN ('[]', 'null')
                  OR d.current_version_name IS NULL
                  OR d.download_url IS NULL
                THEN 0 ELSE 1
            END,
            d.scraped_at ASC,
            m.downloads DESC
        LIMIT ?
        """,
        (STALE_SENTINEL, float(DETAIL_REFRESH_DAYS), STALE_SENTINEL, limit),
    )
    return cursor.fetchall()


def main():
    if not os.path.exists(REPO_DB_PATH):
        print(f"Database not found at {REPO_DB_PATH}. Run the listing scraper first.")
        return

    conn = sqlite3.connect(REPO_DB_PATH)
    conn.execute("PRAGMA busy_timeout = 30000")
    init_detail_table(conn)
    apply_rescrape_flag(conn)

    pending = get_pending_mod_ids(conn, DETAIL_LIMIT)
    print(f"Found {len(pending)} mods to enrich or re-verify.")

    success = 0
    failed = 0

    with httpx.Client(headers=HEADERS, follow_redirects=True, timeout=30.0) as client:
        for resource_id, mod_url in pending:
            try:
                print(f"Enriching #{resource_id}: {mod_url}")
                details = scrape_detail_page(client, resource_id, mod_url)

                conn.execute(
                    """
                    INSERT INTO mod_details (
                        id, unique_id, featured, subscriptions,
                        first_release_date, last_update_date,
                        rating_average, rating_count,
                        current_version_name, current_version_released_at,
                        current_version_downloads, current_version_rating_average,
                        current_version_rating_count,
                        screenshots_json, videos_json, tags_json, download_url, scraped_at
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(id) DO UPDATE SET
                        unique_id = excluded.unique_id,
                        featured = excluded.featured,
                        subscriptions = excluded.subscriptions,
                        first_release_date = excluded.first_release_date,
                        last_update_date = excluded.last_update_date,
                        rating_average = excluded.rating_average,
                        rating_count = excluded.rating_count,
                        current_version_name = excluded.current_version_name,
                        current_version_released_at = excluded.current_version_released_at,
                        current_version_downloads = excluded.current_version_downloads,
                        current_version_rating_average = excluded.current_version_rating_average,
                        current_version_rating_count = excluded.current_version_rating_count,
                        screenshots_json = excluded.screenshots_json,
                        videos_json = excluded.videos_json,
                        tags_json = excluded.tags_json,
                        download_url = excluded.download_url,
                        scraped_at = excluded.scraped_at
                    """,
                    (
                        resource_id,
                        details["unique_id"],
                        details["featured"],
                        details["subscriptions"],
                        details["first_release_date"],
                        details["last_update_date"],
                        details["rating_average"],
                        details["rating_count"],
                        details["current_version_name"],
                        details["current_version_released_at"],
                        details["current_version_downloads"],
                        details["current_version_rating_average"],
                        details["current_version_rating_count"],
                        details["screenshots_json"],
                        details["videos_json"],
                        details["tags_json"],
                        details["download_url"],
                        details["scraped_at"],
                    ),
                )
                conn.commit()
                success += 1
            except Exception as exc:
                failed += 1
                print(f"Failed to enrich {resource_id}: {exc}")

            time.sleep(REQUEST_DELAY_SECONDS)

    # Optional: Run VACUUM once at the very end of the script
    conn.execute("VACUUM")
    conn.close()
    print(f"Detail scraper finished. Success={success}, Failed={failed}")


if __name__ == "__main__":
    main()
