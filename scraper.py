import os
import sqlite3
import httpx
from bs4 import BeautifulSoup
from datetime import date
import time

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
            # FIX: Use the correct ?page= query string for pagination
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
                # Title (unchanged)
                title_links = item.select("h3.title a")
                if not title_links:
                    continue
                title = title_links[-1].text.strip()
                
                # FIX: More specific selector for author inside .resourceDetails
                author_tag = item.select_one(".resourceDetails .username") or item.select_one(".resourceDetails a")
                author = author_tag.text.strip() if author_tag else "Unknown"
                
                # FIX: Extract download count from the .resourceStats block
                downloads_tag = item.select_one(".resourceStats dl dd")
                if downloads_tag:
                    downloads_text = downloads_tag.text.strip().replace(",", "")
                    downloads = int(downloads_text) if downloads_text.isdigit() else 0
                else:
                    downloads = 0
                
                # Image (unchanged)
                img_tag = item.select_one(".resourceIcon img")
                image_url = img_tag["src"] if img_tag and img_tag.has_attr("src") else ""
                if image_url and not image_url.startswith("http"):
                    image_url = f"https://www.beamng.com/{image_url}"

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
