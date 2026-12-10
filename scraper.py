import os
import sqlite3
import time
from datetime import date

import httpx

REPO_DB_PATH = "databases/mods.db"

CATEGORIES = {
    "vehicles": "https://www.beamng.com/resources/categories/vehicles.2/",
    "scenarios": "https://www.beamng.com/resources/categories/scenarios.8/",
    "maps": "https://www.beamng.com/resources/categories/terrains-levels-maps.9/",
    "ui_apps": "https://www.beamng.com/resources/categories/user-interface-apps.10/",
    "license_plates": "https://www.beamng.com/resources/categories/license-plates.15/",
    "sounds": "https://www.beamng.com/resources/categories/sounds.13/",
    "track_builder": "https://www.beamng.com/resources/categories/track-builder.17/",
    "mods_of_mods": "https://www.beamng.com/resources/categories/mods-of-mods.7/",
    "skins": "https://www.beamng.com/resources/categories/skins.12/",
    "automation": "https://www.beamng.com/resources/categories/automation.16/",
}

def save_last_page(cursor, conn, category_name, page):
    cursor.execute(
        """
        INSERT INTO scraper_state (category, last_page)
        VALUES (?, ?)
        ON CONFLICT(category) DO UPDATE SET last_page = excluded.last_page
        """,
        (category_name, page),
    )
    conn.commit()

def run_scraper():
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
        "Accept": "application/json", # Tell the server we want JSON
    }

    os.makedirs(os.path.dirname(REPO_DB_PATH), exist_ok=True)
    conn = sqlite3.connect(REPO_DB_PATH)
    cursor = conn.cursor()

    cursor.execute(
        """
        CREATE TABLE IF NOT EXISTS mods (
            id INTEGER PRIMARY KEY,
            title TEXT NOT NULL,
            author TEXT NOT NULL,
            category TEXT NOT NULL,
            mod_url TEXT,
            image_url TEXT,
            downloads INTEGER DEFAULT 0,
            indexed_at TEXT NOT NULL
        )
        """
    )
    cursor.execute(
        """
        CREATE TABLE IF NOT EXISTS scraper_state (
            category TEXT PRIMARY KEY,
            last_page INTEGER DEFAULT 1
        )
        """
    )
    conn.commit()

    total_added = 0
    total_updated = 0

    with httpx.Client(headers=headers, follow_redirects=True, timeout=30.0) as client:
        for category_name, base_url in CATEGORIES.items():
            category_added = 0
            category_updated = 0

            cursor.execute("SELECT last_page FROM scraper_state WHERE category = ?", (category_name,))
            row = cursor.fetchone()
            current_page = row[0] if row else 1

            pages_to_scrape = 3
            pages_scraped = 0

            while pages_scraped < pages_to_scrape:
                # TODO: Update the target URL once we know the new API endpoint.
                # It might be an API route like: https://www.beamng.com/api/resources?category=vehicles&page=1
                target_url = f"{base_url}?page={current_page}"
                
                try:
                    response = client.get(target_url)
                    response.raise_for_status()
                except httpx.HTTPError as exc:
                    print(f"[{category_name}] Request failed for {target_url}: {exc}")
                    break

                # --- NEW JSON PARSING LOGIC ---
                try:
                    data = response.json()
                except ValueError:
                    print(f"[{category_name}] Received non-JSON response. UI might still be HTML.")
                    break
                
                # TODO: Adjust these keys based on the actual JSON payload from the new UI
                # (e.g., it might be 'resources', 'items', or 'mods')
                items = data.get("data", []) 

                print(f"[{category_name}] Page {current_page}: Found {len(items)} items.")

                if not items:
                    print(f"[{category_name}] No items found. Resetting to page 1.")
                    save_last_page(cursor, conn, category_name, 1)
                    break

                page_new = 0
                page_updated = 0

                for item in items:
                    # TODO: Map the new JSON keys to your database columns
                    resource_id = int(item.get("id", 0))
                    title = item.get("title", "")
                    author = item.get("author", {}).get("username", "Unknown")
                    
                    # Handle download counts (e.g., the new UI shows "3.7M")
                    downloads = item.get("downloads", 0)
                    
                    # Construct URLs
                    slug = item.get("slug", "")
                    mod_url = f"https://www.beamng.com/resources/{slug}.{resource_id}/"
                    image_url = item.get("image_url", "")
                    
                    if not resource_id:
                        continue

                    cursor.execute("SELECT id FROM mods WHERE id = ?", (resource_id,))
                    exists = cursor.fetchone()

                    cursor.execute(
                        """
                        INSERT INTO mods (
                            id, title, author, category, mod_url,
                            image_url, downloads, indexed_at
                        )
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                        ON CONFLICT(id) DO UPDATE SET
                            title = excluded.title,
                            author = excluded.author,
                            downloads = excluded.downloads,
                            image_url = excluded.image_url,
                            mod_url = excluded.mod_url
                        """,
                        (
                            resource_id,
                            title,
                            author,
                            category_name,
                            mod_url,
                            image_url,
                            downloads,
                            str(date.today()),
                        ),
                    )

                    if exists:
                        page_updated += 1
                        category_updated += 1
                    else:
                        page_new += 1
                        category_added += 1

                conn.commit()
                print(f"  -> Added {page_new} new | Updated {page_updated} stats.")

                current_page += 1
                pages_scraped += 1
                save_last_page(cursor, conn, category_name, current_page)

                time.sleep(1) # Keep this delay to be polite to the API

            total_added += category_added
            total_updated += category_updated
            print(f"Finished '{category_name}': {category_added} new, {category_updated} updated.\n")

    conn.close()
    print(f"Scraper finished! Added {total_added} new mods, updated stats for {total_updated} mods.")

if __name__ == "__main__":
    run_scraper()
