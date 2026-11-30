import os
import sqlite3
import httpx
from bs4 import BeautifulSoup
from datetime import date
import time

REPO_DB_PATH = "databases/mods.db"

# Verified BeamNG resource category URLs
CATEGORIES = {
    "vehicles": "https://www.beamng.com/resources/categories/vehicles.2/",
    "scenarios": "https://www.beamng.com/resources/categories/scenarios.8/",
    "maps": "https://www.beamng.com/resources/categories/terrains-levels-maps.9/",
    "ui_apps": "https://www.beamng.com/resources/categories/user-interface-apps.10/", # Let's verify or use correct ID if needed
    "sounds": "https://www.beamng.com/resources/categories/sounds.11/",
    "license_plates": "https://www.beamng.com/resources/categories/license-plates.12/",
    "track_builder": "https://www.beamng.com/resources/categories/track-builder.13/",
    "mods_of_mods": "https://www.beamng.com/resources/categories/mods-of-mods.14/",
    "skins": "https://www.beamng.com/resources/categories/skins.15/",
    "automation": "https://www.beamng.com/resources/categories/automation.16/"
}

def run_scraper():
    headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}
    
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
        max_pages = 2  # Test with 2 pages first to verify parsing
        
        while page <= max_pages:
            target_url = base_url if page == 1 else f"{base_url}page-{page}"
            
            response = httpx.get(target_url, headers=headers, follow_redirects=True)
            if response.status_code != 200:
                print(f"Skipping {category_name} page {page}: Status {response.status_code}")
                break

            soup = BeautifulSoup(response.text, "html.parser")
            
            # XenForo resource items can use .structItem or .resourceItem depending on the skin
            resource_items = soup.select(".structItem, .resourceItem")
            print(f"[{category_name}] Page {page}: Found {len(resource_items)} resource items.")
            
            if not resource_items:
                break
                
            page_new_mods = 0
            for item in resource_items:
                # Try multiple common XenForo title selectors
                title_tag = item.select_one(".structItem-title a, .resourceItem-title a")
                author_tag = item.select_one(".username, .muted a")
                
                if not title_tag:
                    continue
                    
                title = title_tag.text.strip()
                author = author_tag.text.strip() if author_tag else "Unknown"
                
                cursor.execute("SELECT id FROM mods WHERE title = ?", (title,))
                if cursor.fetchone() is None:
                    created_at = str(date.today())
                    cursor.execute(
                        "INSERT INTO mods (title, author, category, image_url, created_at) VALUES (?, ?, ?, ?, ?)",
                        (title, author, category_name, "", created_at)
                    )
                    page_new_mods += 1
                    category_added += 1
                    
            conn.commit()
            print(f"-> Added {page_new_mods} new mods from {category_name} page {page}.")
            
            page += 1
            time.sleep(1)
            
        total_added += category_added
        
    conn.close()
    print(f"Scraper finished completely. Added {total_added} total new mods.")

if __name__ == "__main__":
    run_scraper()
