import base64
import os
import shutil
import sqlite3
from datetime import date
from typing import Optional
import httpx
from fastapi import FastAPI, File, Form, HTTPException, Query, UploadFile
from dotenv import load_dotenv

load_dotenv()
app = FastAPI(title="BeamNG Mod API")

TMP_DB_PATH = "/tmp/mods.db"

GITHUB_TOKEN = os.getenv("GITHUB_TOKEN")
GITHUB_REPO = os.getenv("GITHUB_REPO")
GITHUB_BRANCH = os.getenv("GITHUB_BRANCH", "main")


def get_db():
    if not os.path.exists(TMP_DB_PATH):
        if not GITHUB_REPO:
            raise HTTPException(status_code=500, detail="GITHUB_REPO env var is missing")
            
        raw_db_url = f"https://raw.githubusercontent.com/{GITHUB_REPO}/{GITHUB_BRANCH}/databases/mods.db"
        
        with httpx.Client(follow_redirects=True) as client:
            res = client.get(raw_db_url)
            if res.status_code == 200:
                with open(TMP_DB_PATH, "wb") as f:
                    f.write(res.content)
            else:
                conn = sqlite3.connect(TMP_DB_PATH)
                cursor = conn.cursor()
                # Updated fallback table creation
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
                conn.commit()
                conn.close()
                
    conn = sqlite3.connect(TMP_DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn

@app.on_event("startup")
def startup_db():
    conn = get_db()
    conn.close()


@app.get("/", summary="API Root & Health Check")
def read_root():
    return {
        "message": "Welcome to the BeamNG Mod Index API!",
        "status": "online",
        "documentation": "Visit /docs for interactive Swagger UI",
        "available_endpoints": {
            "get_mods": "/mods?page=1&limit=10&category=vehicles",
            "get_single_mod": "/mods/{mod_id}",
            "search_mods": "/mods/search?q=tow",
            "get_categories": "/categories",
            "get_stats": "/stats"
        }
    }


async def commit_file_to_github(repo_path: str, file_bytes: bytes, commit_msg: str):
    if not GITHUB_TOKEN or not GITHUB_REPO:
        raise HTTPException(status_code=500, detail="GitHub credentials not configured")

    url = f"https://api.github.com/repos/{GITHUB_REPO}/contents/{repo_path}"
    headers = {
        "Authorization": f"Bearer {GITHUB_TOKEN}",
        "Accept": "application/vnd.github+json",
    }

    async with httpx.AsyncClient() as client:
        sha = None
        get_res = await client.get(url, headers=headers, params={"ref": GITHUB_BRANCH})
        if get_res.status_code == 200:
            sha = get_res.json().get("sha")

        payload = {
            "message": commit_msg,
            "content": base64.b64encode(file_bytes).decode("utf-8"),
            "branch": GITHUB_BRANCH,
        }
        if sha:
            payload["sha"] = sha

        put_res = await client.put(url, headers=headers, json=payload)
        if put_res.status_code not in (200, 201):
            raise HTTPException(
                status_code=502,
                detail=f"GitHub commit failed: {put_res.text}",
            )


@app.get("/mods/{mod_id}", summary="Get a single mod by ID")
def get_mod(mod_id: int):
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM mods WHERE id = ?", (mod_id,))
    row = cursor.fetchone()
    conn.close()
    
    if not row:
        raise HTTPException(status_code=404, detail="Mod not found")
    
    return dict(row)


@app.get("/categories", summary="Get all categories and their mod counts")
def get_categories():
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("SELECT category, COUNT(*) as count FROM mods GROUP BY category ORDER BY count DESC")
    results = [dict(row) for row in cursor.fetchall()]
    conn.close()
    return {"categories": results}


@app.get("/stats", summary="Get global database statistics")
def get_stats():
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("SELECT COUNT(*) as total_mods, SUM(downloads) as total_downloads FROM mods")
    row = cursor.fetchone()
    conn.close()
    
    return {
        "total_mods": row["total_mods"] if row["total_mods"] else 0,
        "total_downloads": row["total_downloads"] if row["total_downloads"] else 0
    }


@app.post("/mods", summary="Upload a new mod with an image and commit to GitHub")
async def create_mod(
    title: str = Form(...),
    author: str = Form(...),
    category: str = Form(...),
    mod_url: Optional[str] = Form(None), # Added mod_url as an optional form field
    image: UploadFile = File(...),
):
    image_bytes = await image.read()
    repo_image_path = f"images/{image.filename}"
    await commit_file_to_github(
        repo_path=repo_image_path,
        file_bytes=image_bytes,
        commit_msg=f"Add mod image: {image.filename}",
    )

    raw_image_url = f"https://raw.githubusercontent.com/{GITHUB_REPO}/{GITHUB_BRANCH}/{repo_image_path}"

    conn = get_db()
    cursor = conn.cursor()
    created_at = str(date.today())
    cursor.execute(
        "INSERT INTO mods (title, author, category, mod_url, image_url, created_at) VALUES (?, ?, ?, ?, ?, ?)",
        (title, author, category, mod_url, raw_image_url, created_at),
    )
    new_id = cursor.lastrowid
    conn.commit()
    conn.close()

    with open(TMP_DB_PATH, "rb") as db_file:
        db_bytes = db_file.read()

    await commit_file_to_github(
        repo_path="databases/mods.db",
        file_bytes=db_bytes,
        commit_msg=f"Update mods.db: added '{title}'",
    )

    return {
        "id": new_id,
        "title": title,
        "author": author,
        "category": category,
        "mod_url": mod_url,
        "image_url": raw_image_url,
        "created_at": created_at,
    }


@app.get("/mods", summary="Get paginated list of mods")
def get_mods(
    page: int = Query(1, ge=1),
    limit: int = Query(10, ge=1, le=50),
    category: Optional[str] = Query(None),
):
    conn = get_db()
    cursor = conn.cursor()
    offset = (page - 1) * limit

    if category:
        cursor.execute("SELECT * FROM mods WHERE category = ? LIMIT ? OFFSET ?", (category, limit, offset))
        mods = [dict(row) for row in cursor.fetchall()]
        cursor.execute("SELECT COUNT(*) FROM mods WHERE category = ?", (category,))
    else:
        cursor.execute("SELECT * FROM mods LIMIT ? OFFSET ?", (limit, offset))
        mods = [dict(row) for row in cursor.fetchall()]
        cursor.execute("SELECT COUNT(*) FROM mods")

    total_count = cursor.fetchone()[0]
    conn.close()
    return {"page": page, "limit": limit, "total": total_count, "data": mods}


@app.get("/mods/search", summary="Search mods by title")
def search_mods(q: str = Query(..., min_length=1)):
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM mods WHERE title LIKE ?", (f"%{q}%",))
    mods = [dict(row) for row in cursor.fetchall()]
    conn.close()
    return {"query": q, "results_count": len(mods), "data": mods}
