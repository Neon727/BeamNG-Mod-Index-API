import os
import sqlite3
import httpx
from bs4 import BeautifulSoup
from datetime import date
import time

REPO_DB_PATH = "databases/mods.db"

# All official BeamNG mod categories
CATEGORIES = {
    "vehicles": "https://www.beamng.com/resources/categories/vehicles.2/",
    "scenarios": "https://www.beamng.com/resources/categories/scenarios.8/",
    "maps": "https://www.beamng.com/resources/categories/terrains-levels-maps.9/",
    "ui_apps": "https://www.beamng.com/resources/categories/user-interface-apps.10/",
    "sounds": "https://www.beamng.com/resources/categories/sounds.11/",
    "license_plates": "https://www.beamng.com/resources/categories/license-plates.12/",
    "track_builder": "https://www.beamng.com/resources/categories/track-builder.13/",
    "mods_of_mods": "https://www.beamng.com/resources/categories/mods-of-mods.14/",
    "skins": "https://www.beamng.com/resources/categories/skins.15/",
    "automation": "https://www.beamng.com/resources/categories/automation.16/"
}

def run_scraper():
    headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"}
    
    # 1. Automatically create the 'databases' folder if it doesn't exist yet
    os.makedirs(os.path.dirname(REPO_DB_PATH), exist_ok=True)
    
    # 2. sqlite3.connect() will automatically create mods.db if it doesn't exist
    conn = sqlite3.connect(REPO_DB_PATH)
    cursor = conn.cursor()
    
    # 3. Create the mods table if it's a brand-new database file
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
        max_pages = 10 #Adjust higher if you want to scrape deeper per run
        
        while page <= max_pages:
            if page == 1:
                target_url = base_url
            else:
                target_url = f"{base_url}page-{page}"
                
            response = httpx.get(target_url, headers=headers, follow_redirects=True)
            print(f"Status: {response.status_code}, Length: {len(response.text)}")
            
            if response.status_code != 200:
                print(f"Blocked or error! Response: {response.text[:300]}")
                break


            soup = BeautifulSoup(response.text, "html.parser")
            resource_items = soup.select(".structItem")
            
            if not resource_items:
                break
                
            page_new_mods = 0
            for item in resource_items:
                title_tag = item.select_one(".structItem-title a")
                author_tag = item.select_one(".username")
                
                if not title_tag:
                    continue
                    
                title = title_tag.text.strip()
                author = author_tag.text.strip() if author_tag else "Unknown"
                
                # Check if mod already exists in DB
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
            print(f"Scraped {category_name} (Page {page}): Added {page_new_mods} new mods.")
            
            page += 1
            time.sleep(1) # Polite delay
            
        total_added += category_added
        print(f"Finished category '{category_name}': Total new added = {category_added}")
        
    conn.close()
    print(f"Scraper finished completely. Added {total_added} total new mods.")

if __name__ == "__main__":
    run_scraper()
