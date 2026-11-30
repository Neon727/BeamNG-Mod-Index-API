import os
import sqlite3
import httpx
from bs4 import BeautifulSoup
from datetime import date
import time
import re

REPO_DB_PATH = "databases/mods.db"

CATEGORIES = {
    "vehicles": "https://www.beamng.com/resources/categories/vehicles.2/",
    "scenarios": "https://www.beamng.com/resources/categories/scenarios.8/",
    "maps": "https://www.beamng.com/resources/categories/terrains-levels-maps.9/",
    "ui_apps": "https://www.beamng.com/resources/categories/user-interface-apps.10/",
    "license_plates": "https://www.beamng.com/resources/categories/license-plates.12/",
    "track_builder": "https://www.beamng.com/resources/categories/track-builder.13/",
    "mods_of_mods": "https://www.beamng.com/resources/categories/mods-of-mods.14/",
    "skins": "https://www.beamng.com/resources/categories/skins.15/",
    "automation": "https://www.beamng.com/resources/categories/automation.16/"
}

def run_scraper():
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
    }
    
    os.makedirs(os.path.dirname(REPO_DB_PATH), exist_ok=True)
    conn = sqlite3.connect(REPO_DB_PATH)
    cursor = conn.cursor()
    
    # 1. Create the Mods table (Added mod_url)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS mods (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            title TEXT NOT NULL,
            author TEXT NOT NULL,
            category TEXT NOT NULL,
            mod_url TEXT,
            image_url TEXT,
            downloads INTEGER DEFAULT 0,
            created_at TEXT NOT NULL
        )
    """)
    
    # 2. Create the State table
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS scraper_state (
            category TEXT PRIMARY KEY,
            last_page INTEGER DEFAULT 1
        )
    """)
    conn.commit()

    total_added = 0
    total_updated = 0
    
    for category_name, base_url in CATEGORIES.items():
        category_added = 0
        category_updated = 0
        
        cursor.execute("SELECT last_page FROM scraper_state WHERE category = ?", (category_name,))
        row = cursor.fetchone()
        start_page = row[0] if row else 1
        
        pages_to_scrape = 10
        pages_scraped = 0
        current_page = start_page
        
        while pages_scraped < pages_to_scrape:
            target_url = base_url if current_page == 1 else f"{base_url}?page={current_page}"
            
            response = httpx.get(target_url, headers=headers, follow_redirects=True)
            
            if response.status_code == 404:
                print(f"[{category_name}] Reached end at page {current_page}. Resetting to page 1.")
                cursor.execute("UPDATE scraper_state SET last_page = 1 WHERE category = ?", (category_name,))
                conn.commit()
                break

            soup = BeautifulSoup(response.text, "html.parser")
            items = soup.select(".resourceListItem")
            print(f"[{category_name}] Page {current_page}: Found {len(items)} items.")
            
            if not items:
                print(f"[{category_name}] No items found. Resetting to page 1.")
                cursor.execute("UPDATE scraper_state SET last_page = 1 WHERE category = ?", (category_name,))
                conn.commit()
                break
                
            page_new = 0
            page_updated = 0
            
            for item in items:
                title_links = item.select("h3.title a")
                if not title_links:
                    continue
                title = title_links[-1].text.strip()
                mod_link = title_links[-1].get("href", "")
                
                # --- Construct Full Mod URL ---
                mod_url = f"https://www.beamng.com{mod_link}" if mod_link.startswith("/") else mod_link

                author_tag = item.select_one(".resourceDetails .username") or item.select_one(".resourceDetails a")
                author = author_tag.text.strip() if author_tag else "Unknown"

                # --- Downloads ---
                downloads = 0
                stats_block = item.select_one(".resourceStats")
                if stats_block:
                    for dt in stats_block.select("dt"):
                        if "download" in dt.text.lower():
                            dd = dt.find_next_sibling("dd")
                            if dd:
                                digits = re.sub(r"[^\d]", "", dd.text)
                                if digits:
                                    downloads = int(digits)
                            break

                # --- Image ---
                image_url = ""
                img_tag = item.select_one(".resourceIcon img")
                if img_tag:
                    img_src = img_tag.get("data-src") or img_tag.get("src", "")
                    if img_src and "resource_icon.png" not in img_src:
                        image_url = f"https://www.beamng.com/{img_src.lstrip('/')}" if not img_src.startswith("http") else img_src

                if not image_url:
                    id_match = re.search(r"\.(\d+)", mod_link)
                    if id_match:
                        resource_id = id_match.group(1)
                        folder = str(int(resource_id) // 1000)
                        image_url = f"https://www.beamng.com/data/resource_icons/{folder}/{resource_id}.jpg"

                # --- Database Logic ---
                cursor.execute("SELECT id, downloads, image_url, mod_url FROM mods WHERE title = ?", (title,))
                existing = cursor.fetchone()

                if existing is None:
                    created_at = str(date.today())
                    cursor.execute(
                        "INSERT INTO mods (title, author, category, mod_url, image_url, downloads, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                        (title, author, category_name, mod_url, image_url, downloads, created_at)
                    )
                    page_new += 1
                    category_added += 1
                else:
                    existing_id, existing_downloads, existing_image, existing_url = existing
                    
                    if downloads != existing_downloads or image_url != existing_image or mod_url != existing_url:
                        cursor.execute(
                            "UPDATE mods SET downloads = ?, image_url = ?, mod_url = ? WHERE id = ?",
                            (downloads, image_url, mod_url, existing_id)
                        )
                        page_updated += 1
                        category_updated += 1
                    
            conn.commit()
            print(f"  -> Added {page_new} new | Updated {page_updated} stats.")
            
            current_page += 1
            pages_scraped += 1
            
            cursor.execute("""INSERT INTO scraper_state (category, last_page) VALUES (?, ?) ON CONFLICT(category) DO UPDATE SET last_page = excluded.last_page""", (category_name, current_page))
            conn.commit()
            
            time.sleep(1)
            
        total_added += category_added
        total_updated += category_updated
        print(f"Finished '{category_name}': {category_added} new, {category_updated} updated.\n")
        
    conn.close()
    print(f"Scraper finished! Added {total_added} new mods, updated stats for {total_updated} mods.")

if __name__ == "__main__":
    run_scraper()
