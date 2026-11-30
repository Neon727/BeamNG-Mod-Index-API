import os
import sqlite3
from bs4 import BeautifulSoup
from datetime import date
import time
from playwright.sync_api import sync_playwright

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
    
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        page = browser.new_page()
        
        for category_name, base_url in CATEGORIES.items():
            print(f"Scraping category: {category_name}")
            page.goto(base_url, wait_until="domcontentloaded")
            
            # Give the page a moment to execute scripts/render items
            time.sleep(3)
            
            html = page.content()
            soup = BeautifulSoup(html, "html.parser")
            
            # XenForo resource items use .structItem
            resource_items = soup.select(".structItem")
            print(f"Found {len(resource_items)} items in {category_name}.")
            
            category_added = 0
            for item in resource_items:
                title_tag = item.select_one(".structItem-title a")
                author_tag = item.select_one(".username")
                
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
                    category_added += 1
                    
            conn.commit()
            total_added += category_added
            print(f"Added {category_added} new mods from {category_name}.\n")
            
        browser.close()
        
    conn.close()
    print(f"Scraper finished completely. Added {total_added} total new mods.")

if __name__ == "__main__":
    run_scraper()
