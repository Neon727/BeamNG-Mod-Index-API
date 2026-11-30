import os
import sqlite3
import httpx
from bs4 import BeautifulSoup
from datetime import date
import time
import re

REPO_DB_PATH = "databases/mods.db"

# Corrected official BeamNG mod categories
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
    headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}
    
    # Auto-create databases folder and db if missing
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
        max_pages = 2  # Test with 2 pages first
        
        while page <= max_pages:
            target_url = base_url if page == 1 else f"{base_url}page-{page}"
            
            response = httpx.get(target_url, headers=headers, follow_redirects=True)
            # Print the raw HTML slice to the GitHub Actions console
            print("--- HTML SNIPPET START ---")
            print(response.text[:3000])
            print("--- HTML SNIPPET END ---")
            if response.status_code != 200:
                print(f"Skipping {category_name} page {page}: Status {response.status_code}")
                break

            soup = BeautifulSoup(response.text, "html.parser")
            
            # Find all resource links using regex pattern matching XenForo resource URLs
            resource_links = soup.find_all("a", href=re.compile(r"/resources/[^/]+\.\d+/?"))
            print(f"[{category_name}] Page {page}: Found {len(resource_links)} potential resource links.")
            
            if not resource_links:
                break
                
            page_new_mods = 0
            seen_titles = set()
            
            for link in resource_links:
                title = link.text.strip()
                # Filter out invalid or navigation text
                if not title or len(title) < 3 or "Page" in title or "Go" in title:
                    continue
                if title in seen_titles:
                    continue
                seen_titles.add(title)
                
                # Attempt to extract author from parent container if available
                author = "Unknown"
                parent = link.find_parent("div", class_=["structItem", "resourceItem", "contentRow", "listBlock"])
                if parent:
                    author_tag = parent.select_one(".username, .muted a, .structItem-minor a")
                    if author_tag:
                        author = author_tag.text.strip()
                
                # Check if mod already exists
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
