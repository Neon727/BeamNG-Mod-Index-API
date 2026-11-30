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
    
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS mods (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            title TEXT NOT NULL,
            author TEXT NOT NULL,
            category TEXT NOT NULL,
            image_url TEXT,
            downloads INTEGER DEFAULT 0,
            created_at TEXT NOT NULL
        )
    """)
    conn.commit()

    total_added = 0
    
    for category_name, base_url in CATEGORIES.items():
        category_added = 0
        page = 1
        max_pages = 3  # Scrapes top 3 pages (~60 mods) per category per run
        
        while page <= max_pages:
            # Correct pagination format for XenForo
            target_url = base_url if page == 1 else f"{base_url}?page={page}"
            
            response = httpx.get(target_url, headers=headers, follow_redirects=True)
            if response.status_code != 200:
                print(f"[{category_name}] Page {page} skipped (Status {response.status_code})")
                break

            soup = BeautifulSoup(response.text, "html.parser")
            
            # XenForo 1.x Resource Manager uses .resourceListItem
            items = soup.select(".resourceListItem")
            print(f"[{category_name}] Page {page}: Found {len(items)} items.")
            
            if not items:
                break
                
            page_new = 0
            for item in items:
                # --- 1. TITLE & URL ---
                title_links = item.select("h3.title a")
                if not title_links:
                    continue
                title = title_links[-1].text.strip()
                mod_link = title_links[-1].get("href", "")

                # --- 2. AUTHOR ---
                author_tag = item.select_one(".resourceDetails .username") or item.select_one(".resourceDetails a")
                author = author_tag.text.strip() if author_tag else "Unknown"

                # --- 3. DOWNLOADS (Bulletproof Logic) ---
                downloads = 0
                stats_block = item.select_one(".resourceStats")
                if stats_block:
                    # Loop through all <dt> tags to find the one that says "Downloads"
                    for dt in stats_block.select("dt"):
                        if "download" in dt.text.lower():
                            # Grab the <dd> tag immediately following the "Downloads" <dt>
                            dd = dt.find_next_sibling("dd")
                            if dd:
                                digits = re.sub(r"[^\d]", "", dd.text)
                                if digits:
                                    downloads = int(digits)
                            break

                # --- 4. IMAGE (With fallback logic) ---
                image_url = ""
                img_tag = item.select_one(".resourceIcon img")
                if img_tag:
                    img_src = img_tag.get("data-src") or img_tag.get("src", "")
                    if img_src and "resource_icon.png" not in img_src:
                        image_url = f"https://www.beamng.com/{img_src.lstrip('/')}" if not img_src.startswith("http") else img_src

                # If no image was found (or it was the default icon), construct it manually
                if not image_url:
                    id_match = re.search(r"\.(\d+)", mod_link)
                    if id_match:
                        resource_id = id_match.group(1)
                        folder = str(int(resource_id) // 1000)
                        image_url = f"https://www.beamng.com/data/resource_icons/{folder}/{resource_id}.jpg"

                # --- 5. INSERT INTO DATABASE ---
                cursor.execute("SELECT id FROM mods WHERE title = ?", (title,))
                if cursor.fetchone() is None:
                    created_at = str(date.today())
                    cursor.execute(
                        "INSERT INTO mods (title, author, category, image_url, downloads, created_at) VALUES (?, ?, ?, ?, ?, ?)",
                        (title, author, category_name, image_url, downloads, created_at)
                    )
                    page_new += 1
                    category_added += 1
                    
            conn.commit()
            print(f"  -> Added {page_new} new mods.")
            
            page += 1
            time.sleep(1)
            
        total_added += category_added
        print(f"Finished '{category_name}': {category_added} total new added.\n")
        
    conn.close()
    print(f"Scraper finished completely. Added {total_added} total new mods.")

if __name__ == "__main__":
    run_scraper()
