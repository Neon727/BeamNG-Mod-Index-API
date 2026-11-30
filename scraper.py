import os
import sqlite3
import httpx
from bs4 import BeautifulSoup
from datetime import date

REPO_DB_PATH = "databases/mods.db"

# All official BeamNG mod categories from your list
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
    conn = sqlite3.connect(REPO_DB_PATH)
    cursor = conn.cursor()
    
    total_added = 0
    
    for category_name, url in CATEGORIES.items():
        response = httpx.get(url, headers=headers)
        if response.status_code != 200:
            print(f"Failed to fetch {category_name}: {response.status_code}")
            continue

        soup = BeautifulSoup(response.text, "html.parser")
        resource_items = soup.select(".structItem")
        
        category_added = 0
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
                category_added += 1
                
        conn.commit()
        print(f"Scraped {category_name}: Added {category_added} new mods.")
        total_added += category_added
        
    conn.close()
    print(f"Scraper finished completely. Added {total_added} total new mods.")

if __name__ == "__main__":
    run_scraper()
