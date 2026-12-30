import hashlib
import json
import os
import secrets
import sqlite3
import time
from typing import Optional

import httpx
import psycopg
from fastapi import Depends, FastAPI, Form, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.openapi.docs import get_redoc_html, get_swagger_ui_html
from fastapi.responses import HTMLResponse, PlainTextResponse, RedirectResponse, Response, JSONResponse
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from psycopg.rows import dict_row
from dotenv import load_dotenv
import logging, time

load_dotenv()

app = FastAPI(
    title="BeamNG Mod Index API",
    description="""
Welcome to the **BeamNG Mod Index API** — a free, community-run REST API
for the official BeamNG mod repository. 32,000+ mods, synced every 6 hours.

## Getting started

1. Grab a free API key at `/keys` (only needed for `/mods/all`)
2. Try any endpoint below anonymously (15 req/min) or curl it with the X-API-Key header for 120 req/min.
3. Using Python? Grab the official SDK (beamng-mod-api-wrapper) on GitHub or PyPI.

## [Wiki here](https://github.com/Neon727/BeamNG-Mod-Index-API/wiki)

## Rate limits

| Tier | Limit |
|---|---|
| Anonymous | 15 req/min per IP |
| API key | 120 req/min per key |
""",
    version="1.5.0", # Bumped version
)

logger = logging.getLogger("uvicorn.access")

def pretty_json_response(content, headers=None):
    return Response(
        content=json.dumps(content, indent=2, ensure_ascii=False),
        media_type="application/json",
        headers=headers,
    )

@app.middleware("http")
async def log_requests(request, call_next):
    response = await call_next(request)
    logger.info(f"{request.client.host} {request.method} {request.url.path} {response.status_code}")
    return response

# Enable CORS for public access
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

def serve_troll_page():
    shitty_html = """
    <!DOCTYPE html>
    <html>
    <head>
        <title>ERROR 418: I'M A TEAPOT</title>
        <!-- 
            Hey, whoever is reading this source code: 
            You are burning your own compute to scrape a 32MB file.
            Just download the DB directly: https://raw.githubusercontent.com/Neon727/BeamNG-Mod-Index-API/database/mods.db 
            You're welcome.
        -->
        <style>
            body {
                background-color: #ff00ff;
                background-image: url("https://web.archive.org/web/20090830000000im_/http://www.geocities.com/Area51/Zone/1111/stars.gif");
                font-family: "Comic Sans MS", cursive, sans-serif;
                color: #00ff00;
                text-align: center;
                cursor: crosshair;
            }
            .blink { animation: blinker 1s linear infinite; }
            @keyframes blinker { 50% { opacity: 0; } }
            h1 { font-size: 3rem; text-shadow: 3px 3px 0 #ff0000; }
            .box { border: 5px dashed #ffff00; background: #000; padding: 20px; display: inline-block; margin-top: 50px; }
            a { color: #00ffff; font-weight: bold; font-size: 1.5rem; }
        </style>
    </head>
    <body>
        <marquee behavior="alternate" scrollamount="20"><h1>🚨 BOT DETECTED 🚨</h1></marquee>
        
        <div class="box">
            <h2 class="blink" style="color: #ff0000;">WARNING: YOU ARE USING A LAZY USER AGENT!</h2>
            <p>Did you really think this would work?</p>
            <p>Please upgrade your scraping skills (or just use the official SDKs).</p>
            <hr>
            <p>Since you're too lazy to write a real UA, you can just download the entire DB here:</p>
            <a href="https://raw.githubusercontent.com/Neon727/BeamNG-Mod-Index-API/database/mods.db">
                💾 DOWNLOAD THE 32MB DATABASE HERE 💾
            </a>
            <p style="color: #888; font-size: 0.8rem; margin-top: 20px;">(Yes, it's that easy. Stop hitting my API.)</p>
        </div>

        <br><br>
        <img src="https://web.archive.org/web/20090830000000im_/http://www.geocities.com/Area51/Zone/1111/under-construction.gif">
        <p style="color: yellow;">Site best viewed in Netscape Navigator 4.0 at 800x600 resolution</p>
    </body>
    </html>
    """
    return HTMLResponse(content=shitty_html, status_code=418)

@app.middleware("http")
async def troll_lazy_bots(request: Request, call_next):
    user_agent = request.headers.get("user-agent", "").strip().lower()
    
    # 1. Catch missing UAs completely
    if not user_agent:
        return serve_troll_page()

    # 2. Catch exact generic "Mozilla/5.0" (the lazy spoof)
    if user_agent == "mozilla/5.0":
        return serve_troll_page()

    # 3. Catch extremely short UAs (e.g., someone just typed "Bot" or "Test")
    if len(user_agent) < 5:
        return serve_troll_page()

    # Let everyone else through
    return await call_next(request)


GITHUB_TOKEN = os.getenv("GITHUB_TOKEN")
GITHUB_REPO = os.getenv("GITHUB_REPO")
GITHUB_BRANCH = os.getenv("GITHUB_BRANCH", "main")

DATABASE_URL = os.getenv("DATABASE_URL")
TURNSTILE_SITE_KEY = os.getenv("TURNSTILE_SITE_KEY")
TURNSTILE_SECRET_KEY = os.getenv("TURNSTILE_SECRET_KEY")

# Admin secret for the dev dashboard
ADMIN_SECRET = os.getenv("ADMIN_SECRET", "supersecretpassword")
TMP_DB_PATH = "/tmp/mods.db"
SDK_STATS_DB_PATH = "/tmp/sdk_runtime_stats.db"
CACHE_TTL_SECONDS = 3600  # Refresh every 1 hour

ANON_LIMIT = 15
ANON_WINDOW_SECONDS = 60
BULK_LIMIT = 1
BULK_WINDOW_SECONDS = 60 * 60

# ----------------------------
# Database Caching & GitHub Fetch Helper
# ----------------------------


def get_db_path() -> str:
    """Handles checking TTL cache, downloading from GitHub raw, and falling back safely."""
    now = time.time()

    if os.path.exists(TMP_DB_PATH):
        age = now - os.path.getmtime(TMP_DB_PATH)
        if age < CACHE_TTL_SECONDS:
            return TMP_DB_PATH

    if not GITHUB_REPO:
        if os.path.exists(TMP_DB_PATH):
            return TMP_DB_PATH
        raise HTTPException(status_code=500, detail="GITHUB_REPO env var is missing")

    # THIS IS CORRECTLY POINTING TO THE ORPHAN BRANCH
    raw_db_url = (
        f"https://raw.githubusercontent.com/{GITHUB_REPO}/"
        f"database/mods.db"
    )

    tmp_download = f"{TMP_DB_PATH}.{os.getpid()}.tmp"
    try:
        with httpx.Client(follow_redirects=True, timeout=20) as client:
            res = client.get(raw_db_url)
    except httpx.HTTPError as exc:
        if os.path.exists(TMP_DB_PATH):
            return TMP_DB_PATH  # Fallback to stale cache if network fails
        raise HTTPException(status_code=502, detail=f"Could not fetch mod database: {exc}")

    if res.status_code == 200:
        with open(tmp_download, "wb") as f:
            f.write(res.content)
        os.replace(tmp_download, TMP_DB_PATH)
    else:
        if not os.path.exists(TMP_DB_PATH):
            conn = sqlite3.connect(TMP_DB_PATH)
            conn.execute("""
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
            """)
            conn.commit()
            conn.close()

    return TMP_DB_PATH


def get_db():
    db_path = get_db_path()

    # Safety net: ensure the table exists
    conn = sqlite3.connect(db_path)
    conn.execute("""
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
    """)
    conn.commit()
    conn.close()

    # Open SQLite in read-only mode to prevent lock contention
    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    return conn


# ----------------------------
# Runtime SDK vs. Non-SDK SQLite Stats
# ----------------------------


def init_sdk_stats_db():
    conn = sqlite3.connect(SDK_STATS_DB_PATH, check_same_thread=False)
    try:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS runtime_sdk_stats (
                id INTEGER PRIMARY KEY CHECK (id = 1),
                sdk_requests INTEGER NOT NULL DEFAULT 0,
                non_sdk_requests INTEGER NOT NULL DEFAULT 0,
                started_at INTEGER NOT NULL
            )
        """)
        conn.execute(
            """
            INSERT INTO runtime_sdk_stats (id, sdk_requests, non_sdk_requests, started_at)
            VALUES (1, 0, 0, ?)
            ON CONFLICT(id) DO NOTHING
            """,
            (int(time.time()),),
        )
        conn.commit()
    finally:
        conn.close()


def record_runtime_sdk_usage(request: Request) -> None:
    user_agent = request.headers.get("user-agent", "")
    is_sdk = "BeamNG-Python-SDK" in user_agent

    init_sdk_stats_db()
    conn = sqlite3.connect(SDK_STATS_DB_PATH, check_same_thread=False)
    try:
        if is_sdk:
            conn.execute(
                "UPDATE runtime_sdk_stats SET sdk_requests = sdk_requests + 1 WHERE id = 1"
            )
        else:
            conn.execute(
                "UPDATE runtime_sdk_stats SET non_sdk_requests = non_sdk_requests + 1 WHERE id = 1"
            )
        conn.commit()
    finally:
        conn.close()


def get_runtime_sdk_stats() -> dict:
    init_sdk_stats_db()
    conn = sqlite3.connect(SDK_STATS_DB_PATH, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    try:
        row = conn.execute(
            """
            SELECT sdk_requests, non_sdk_requests, started_at
            FROM runtime_sdk_stats
            WHERE id = 1
            """
        ).fetchone()
    finally:
        conn.close()

    sdk_count = int(row["sdk_requests"]) if row else 0
    non_sdk_count = int(row["non_sdk_requests"]) if row else 0
    started_at = int(row["started_at"]) if row else int(time.time())
    total = sdk_count + non_sdk_count

    if total > 0:
        sdk_pct = round((sdk_count / total) * 100, 1)
        non_sdk_pct = round(100.0 - sdk_pct, 1)
    else:
        sdk_pct = 0.0
        non_sdk_pct = 0.0

    since_label = time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime(started_at))
    return {
        "since_label": since_label,
        "sdk_requests": sdk_count,
        "non_sdk_requests": non_sdk_count,
        "total": total,
        "sdk_pct": sdk_pct,
        "non_sdk_pct": non_sdk_pct,
    }


# ----------------------------
# Neon API-key and rate-limit DB
# ----------------------------


def get_pg_connection():
    if not DATABASE_URL:
        raise HTTPException(status_code=500, detail="DATABASE_URL is not configured")
    try:
        return psycopg.connect(DATABASE_URL, row_factory=dict_row)
    except Exception:
        raise HTTPException(status_code=503, detail="Could not connect to API-key database")


def init_api_tables():
    with get_pg_connection() as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS api_keys (
                key_hash TEXT PRIMARY KEY,
                label TEXT NOT NULL DEFAULT 'API key',
                created_at BIGINT NOT NULL,
                revoked BOOLEAN NOT NULL DEFAULT FALSE
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS rate_limits (
                bucket_key TEXT PRIMARY KEY,
                window_start BIGINT NOT NULL,
                request_count INTEGER NOT NULL
            )
        """)


@app.on_event("startup")
def startup():
    init_sdk_stats_db()
    init_api_tables()
    conn = get_db()
    conn.close()


def hash_api_key(api_key: str) -> str:
    return hashlib.sha256(api_key.encode("utf-8")).hexdigest()


def get_valid_api_key(request: Request) -> Optional[str]:
    value = request.headers.get("X-API-Key")
    if not value:
        auth = request.headers.get("Authorization", "")
        if auth.lower().startswith("bearer "):
            value = auth[7:].strip()

    if not value:
        return None

    key_hash = hash_api_key(value)
    with get_pg_connection() as conn:
        row = conn.execute(
            "SELECT key_hash FROM api_keys WHERE key_hash = %s AND revoked = FALSE",
            (key_hash,),
        ).fetchone()

    return key_hash if row else None


def client_ip(request: Request) -> str:
    return request.headers.get("x-vercel-forwarded-for") or (
        request.client.host if request.client else "unknown"
    )


def consume_limit(bucket_key: str, limit: int, window_seconds: int) -> tuple[bool, int]:
    now = int(time.time())
    window_start = (now // window_seconds) * window_seconds
    reset_at = window_start + window_seconds

    with get_pg_connection() as conn:
        row = conn.execute(
            "SELECT window_start, request_count FROM rate_limits WHERE bucket_key = %s FOR UPDATE",
            (bucket_key,),
        ).fetchone()

        if row is None:
            conn.execute(
                """
                INSERT INTO rate_limits (bucket_key, window_start, request_count)
                VALUES (%s, %s, 1)
                ON CONFLICT (bucket_key) DO NOTHING
                """,
                (bucket_key, window_start),
            )
            row = conn.execute(
                "SELECT window_start, request_count FROM rate_limits WHERE bucket_key = %s FOR UPDATE",
                (bucket_key,),
            ).fetchone()

        if row["window_start"] != window_start:
            conn.execute(
                "UPDATE rate_limits SET window_start = %s, request_count = 1 WHERE bucket_key = %s",
                (window_start, bucket_key),
            )
            count = 1
        else:
            count = row["request_count"] + 1
            conn.execute(
                "UPDATE rate_limits SET request_count = %s WHERE bucket_key = %s",
                (count, bucket_key),
            )

    return count <= limit, reset_at


def rate_limit_headers(limit: int, reset_at: int) -> dict:
    return {
        "X-RateLimit-Limit": str(limit),
        "X-RateLimit-Reset": str(reset_at),
    }


async def enforce_read_limit(request: Request):
    record_runtime_sdk_usage(request)
    key_hash = get_valid_api_key(request)

    if key_hash:
        allowed, reset_at = consume_limit(f"read:key:{key_hash}", 120, 60)
        limit = 120
    else:
        ip_hash = hashlib.sha256(client_ip(request).encode()).hexdigest()
        allowed, reset_at = consume_limit(f"read:ip:{ip_hash}", ANON_LIMIT, ANON_WINDOW_SECONDS)
        limit = ANON_LIMIT

    if not allowed:
        raise HTTPException(
    status_code=429,
    detail={
        "error": "Rate limit exceeded",
        "hint": (
            "Please dont try scraping my entire API. The full SQLite DB with all details is open source: "
            "https://raw.githubusercontent.com/Neon727/BeamNG-Mod-Index-API/database/mods.db"
        ),
    },
    headers=rate_limit_headers(limit, reset_at),
)

    request.state.api_key_hash = key_hash
    request.state.limit = limit
    request.state.reset_at = reset_at


async def enforce_bulk_limit(request: Request):
    record_runtime_sdk_usage(request)
    key_hash = get_valid_api_key(request)
    if not key_hash:
        raise HTTPException(
            status_code=401,
            detail="A valid API key is required. Send it in the X-API-Key header.",
        )

    allowed, reset_at = consume_limit(
        f"bulk:key:{key_hash}",
        BULK_LIMIT,
        BULK_WINDOW_SECONDS,
    )
    if not allowed:
        raise HTTPException(
            status_code=429,
            detail="Bulk endpoint limited to one request per hour per API key",
            headers=rate_limit_headers(BULK_LIMIT, reset_at),
        )

    request.state.api_key_hash = key_hash
    request.state.limit = BULK_LIMIT
    request.state.reset_at = reset_at


# ----------------------------
# Secure Developer Dashboard (HTTP Basic Auth)
# ----------------------------

security = HTTPBasic()


def verify_admin(credentials: HTTPBasicCredentials = Depends(security)):
    correct_password = secrets.compare_digest(credentials.password, ADMIN_SECRET)
    if not correct_password:
        raise HTTPException(
            status_code=401,
            detail="Incorrect password",
            headers={"WWW-Authenticate": "Basic"},
        )
    return credentials.username


@app.get("/dev", response_class=HTMLResponse, include_in_schema=False)
def dev_dashboard(username: str = Depends(verify_admin)):
    # 1. Fetch API Keys & Rate Limits from Neon
    with get_pg_connection() as pg_conn:
        keys = pg_conn.execute("SELECT * FROM api_keys ORDER BY created_at DESC").fetchall()
        limits = pg_conn.execute("SELECT * FROM rate_limits").fetchall()

    limit_map = {row["bucket_key"]: row["request_count"] for row in limits}

    # 2. Fetch Database Stats from SQLite
    db_conn = get_db()
    try:
        cursor = db_conn.cursor()

        cursor.execute("SELECT COUNT(*) FROM mods")
        total_mods = cursor.fetchone()[0]

        cursor.execute("SELECT COUNT(*) FROM mod_details")
        total_enriched = cursor.fetchone()[0]

        cursor.execute("""
            SELECT COUNT(*) FROM mods m
            LEFT JOIN mod_details d ON m.id = d.id
            WHERE d.id IS NULL
        """)
        backlog = cursor.fetchone()[0]

        percent_enriched = (total_enriched / total_mods * 100) if total_mods > 0 else 0
    finally:
        db_conn.close()

    # 3. Fetch Runtime SDK vs. Non-SDK Stats from local SQLite
    sdk_stats = get_runtime_sdk_stats()
    non_sdk_pct = sdk_stats["non_sdk_pct"]
    sdk_pct = sdk_stats["sdk_pct"]
    non_sdk_requests = sdk_stats["non_sdk_requests"]
    sdk_requests = sdk_stats["sdk_requests"]
    since_label = sdk_stats["since_label"]

    non_sdk_label = f"{non_sdk_pct:.1f}%" if non_sdk_pct >= 12 else ""
    sdk_label = f"{sdk_pct:.1f}%" if sdk_pct >= 12 else ""

    # 4. Generate HTML
    html = f"""
    <html><head><title>API Dashboard</title>
    <style>
        body {{ font-family: system-ui, -apple-system, sans-serif; background: #121212; color: #e0e0e0; padding: 2rem; }}

        /* Stats Section */
        .stats-container {{ display: flex; gap: 20px; margin-bottom: 30px; }}
        .stat-card {{ background: #1e1e1e; padding: 20px; border-radius: 8px; flex: 1; border: 1px solid #333; }}
        .stat-title {{ color: #a0a0a0; font-size: 0.9rem; margin-bottom: 5px; }}
        .stat-value {{ font-size: 1.8rem; font-weight: bold; color: #fff; }}
        .progress-container {{ background: #1e1e1e; padding: 20px; border-radius: 8px; margin-bottom: 30px; border: 1px solid #333; }}
        .progress-bar-bg {{ background: #333; height: 20px; border-radius: 10px; overflow: hidden; margin-top: 10px; }}
        .progress-bar-fill {{ background: #4caf50; height: 100%; width: {percent_enriched}%; transition: width 0.5s ease; }}

        .split-bar {{ display: flex; width: 100%; height: 24px; border-radius: 10px; overflow: hidden; background: #2a2a2a; margin-top: 10px; }}
        .split-left {{ width: {non_sdk_pct}%; background: #555; color: #eee; font-size: 0.8rem; display: flex; align-items: center; justify-content: flex-start; padding: 0 8px; white-space: nowrap; transition: width 0.4s ease; }}
        .split-right {{ width: {sdk_pct}%; background: #4caf50; color: #0b140c; font-weight: 700; font-size: 0.8rem; display: flex; align-items: center; justify-content: flex-end; padding: 0 8px; white-space: nowrap; transition: width 0.4s ease; }}

        /* API Keys Table */
        table {{ width: 100%; border-collapse: collapse; margin-top: 20px; background: #1e1e1e; border-radius: 8px; overflow: hidden; }}
        th, td {{ padding: 12px 16px; text-align: left; border-bottom: 1px solid #333; }}
        th {{ background: #252525; font-weight: 600; color: #a0a0a0; }}
        tr:hover {{ background: #2a2a2a; }}
        .active {{ color: #4caf50; font-weight: bold; }}
        .revoked {{ color: #f44336; font-weight: bold; text-decoration: line-through; }}
        .btn {{ background: #d32f2f; color: white; border: none; padding: 6px 12px; cursor: pointer; border-radius: 4px; font-weight: bold; }}
        .btn:hover {{ background: #b71c1c; }}
        .btn-disabled {{ background: #333; color: #666; cursor: not-allowed; }}
    </style></head><body>

    <h1>🛠️ Developer Dashboard</h1>

    <h2>📊 Database Progress</h2>
    <div class="stats-container">
        <div class="stat-card">
            <div class="stat-title">Total Mods Indexed</div>
            <div class="stat-value">{total_mods:,}</div>
        </div>
        <div class="stat-card">
            <div class="stat-title">Mods Enriched (Details)</div>
            <div class="stat-value" style="color: #4caf50;">{total_enriched:,}</div>
        </div>
        <div class="stat-card">
            <div class="stat-title">Tier 0 Backlog (Needs Details)</div>
            <div class="stat-value" style="color: #f44336;">{backlog:,}</div>
        </div>
    </div>

    <div class="progress-container">
        <div style="display: flex; justify-content: space-between;">
            <span>Enrichment Progress</span>
            <span>{percent_enriched:.1f}%</span>
        </div>
        <div class="progress-bar-bg">
            <div class="progress-bar-fill"></div>
        </div>
    </div>

    <h2>📦 Runtime SDK Traffic (since {since_label})</h2>
    <div class="progress-container">
        <div style="display: flex; justify-content: space-between; font-size: 0.95rem;">
            <span>Non-SDK: <strong>{non_sdk_requests:,}</strong> ({non_sdk_pct:.1f}%)</span>
            <span>BeamNG-Python-SDK: <strong style="color: #4caf50;">{sdk_requests:,}</strong> ({sdk_pct:.1f}%)</span>
        </div>
        <div class="split-bar">
            <div class="split-left">{non_sdk_label}</div>
            <div class="split-right">{sdk_label}</div>
        </div>
    </div>

    <h2>🔑 API Keys</h2>
    <p>Live database view. API keys are securely hashed.</p>
    <table>
        <tr><th>Label</th><th>Key Hash (Short)</th><th>Created</th><th>Current Limit Usage</th><th>Status</th><th>Action</th></tr>
    """

    if not keys:
        html += "<tr><td colspan='6'>No API keys created yet.</td></tr>"

    for k in keys:
        key_hash = k["key_hash"]
        short_hash = key_hash[:8] + "..." + key_hash[-4:]
        created_str = time.strftime("%Y-%m-%d %H:%M", time.localtime(k["created_at"]))

        is_revoked = k["revoked"]
        status = "<span class='revoked'>Revoked</span>" if is_revoked else "<span class='active'>Active</span>"

        read_usage = limit_map.get(f"read:key:{key_hash}", 0)
        bulk_usage = limit_map.get(f"bulk:key:{key_hash}", 0)

        usage_str = f"Read: {read_usage}/120<br>Bulk: {bulk_usage}/1" if not is_revoked else "-"

        if is_revoked:
            action = "<button class='btn btn-disabled' disabled>Revoked</button>"
        else:
            action = f"""
            <form action="/dev/revoke" method="post" style="margin:0;">
                <input type="hidden" name="key_hash" value="{key_hash}">
                <button type="submit" class="btn">Revoke</button>
            </form>
            """

        html += f"<tr><td>{k['label']}</td><td><code>{short_hash}</code></td><td>{created_str}</td><td>{usage_str}</td><td>{status}</td><td>{action}</td></tr>"

    html += """</table>
    <script>
      window.va = window.va || function () { (window.vaq = window.vaq || []).push(arguments); };
    </script>
    <script defer src="/_vercel/insights/script.js"></script>
    </body></html>"""
    return html


@app.post("/dev/revoke", include_in_schema=False)
def revoke_key(key_hash: str = Form(...), username: str = Depends(verify_admin)):
    with get_pg_connection() as conn:
        conn.execute("UPDATE api_keys SET revoked = TRUE WHERE key_hash = %s", (key_hash,))

    return RedirectResponse(url="/dev", status_code=303)


# ----------------------------
# Turnstile and API-key signup
# ----------------------------


@app.get("/keys", response_class=HTMLResponse, include_in_schema=False)
def key_signup_page():
    if not TURNSTILE_SITE_KEY:
        raise HTTPException(status_code=503, detail="Turnstile is not configured")

    return f"""
    <!doctype html>
    <html>
      <head>
        <meta charset="utf-8">
        <meta name="viewport" content="width=device-width, initial-scale=1">
        <title>Get a BeamNG API key</title>
        <script src="https://challenges.cloudflare.com/turnstile/v0/api.js" async defer></script>
      </head>
      <body style="font-family: sans-serif; max-width: 600px; margin: 3rem auto; padding: 0 1rem">
        <h1>Get an API key</h1>
        <form method="post" action="/keys">
          <label>
            Key label (optional):
            <input name="label" maxlength="80" placeholder="My scraper">
          </label>
          <p>
            <div class="cf-turnstile" data-sitekey="{TURNSTILE_SITE_KEY}"></div>
          </p>
          <button type="submit">Create API key</button>
        </form>
        <script>
          window.va = window.va || function () {{ (window.vaq = window.vaq || []).push(arguments); }};
        </script>
        <script defer src="/_vercel/insights/script.js"></script>
      </body>
    </html>
    """


@app.post("/keys", response_class=HTMLResponse, include_in_schema=False)
async def create_api_key(
    request: Request,
    label: str = Form("API key"),
    cf_turnstile_response: str = Form(..., alias="cf-turnstile-response"),
):
    if not TURNSTILE_SECRET_KEY:
        raise HTTPException(status_code=503, detail="Turnstile is not configured")

    ip = client_ip(request)
    try:
        async with httpx.AsyncClient(timeout=10) as client:
            response = await client.post(
                "https://challenges.cloudflare.com/turnstile/v0/siteverify",
                data={
                    "secret": TURNSTILE_SECRET_KEY,
                    "response": cf_turnstile_response,
                    "remoteip": ip,
                },
            )
            result = response.json()
    except (httpx.HTTPError, ValueError):
        raise HTTPException(status_code=502, detail="Turnstile verification failed")

    if not result.get("success"):
        raise HTTPException(status_code=400, detail="CAPTCHA verification failed")

    api_key = "bng_" + secrets.token_urlsafe(32)
    key_hash = hash_api_key(api_key)
    clean_label = (label.strip() or "API key")[:80]

    with get_pg_connection() as conn:
        conn.execute(
            """
            INSERT INTO api_keys (key_hash, label, created_at, revoked)
            VALUES (%s, %s, %s, FALSE)
            """,
            (key_hash, clean_label, int(time.time())),
        )

    return HTMLResponse(
        f"""<!doctype html>
        <html><head><meta charset="utf-8"><title>Your API key</title></head>
        <body style="font-family:sans-serif;max-width:700px;margin:3rem auto;padding:0 1rem">
          <h1>Your API key</h1>
          <p>Copy it now. It will not be shown again.</p>
          <pre style="white-space:pre-wrap;word-break:break-all;background:#f4f4f4;padding:1rem;">{api_key}</pre>
          <p>Send it with requests using the <code>X-API-Key</code> header.</p>
          <script>
            window.va = window.va || function () {{ (window.vaq = window.vaq || []).push(arguments); }};
          </script>
          <script defer src="/_vercel/insights/script.js"></script>
        </body></html>"""
    )


# ----------------------------
# Custom Documentation Endpoints with Vercel Analytics
# ----------------------------


@app.get("/docs", include_in_schema=False)
async def custom_swagger_ui_html():
    """Custom Swagger UI with Vercel Analytics integration."""
    html = get_swagger_ui_html(
        openapi_url=app.openapi_url,
        title=app.title + " - Swagger UI",
        oauth2_redirect_url=app.swagger_ui_oauth2_redirect_url,
        swagger_js_url="https://cdn.jsdelivr.net/npm/swagger-ui-dist@5/swagger-ui-bundle.js",
        swagger_css_url="https://cdn.jsdelivr.net/npm/swagger-ui-dist@5/swagger-ui.css",
    ).body.decode("utf-8")

    analytics_script = """
    <script>
      window.va = window.va || function () { (window.vaq = window.vaq || []).push(arguments); };
    </script>
    <script defer src="/_vercel/insights/script.js"></script>
"""
    html = html.replace("</body>", f"{analytics_script}</body>")
    return HTMLResponse(content=html)


@app.get("/redoc", include_in_schema=False)
async def custom_redoc_html():
    """Custom ReDoc with Vercel Analytics integration."""
    html = get_redoc_html(
        openapi_url=app.openapi_url,
        title=app.title + " - ReDoc",
        redoc_js_url="https://cdn.jsdelivr.net/npm/redoc@next/bundles/redoc.standalone.js",
    ).body.decode("utf-8")

    analytics_script = """
    <script>
      window.va = window.va || function () { (window.vaq = window.vaq || []).push(arguments); };
    </script>
    <script defer src="/_vercel/insights/script.js"></script>
"""
    html = html.replace("</body>", f"{analytics_script}</body>")
    return HTMLResponse(content=html)


# ----------------------------
# API routes
# ----------------------------


@app.get("/llms.txt", response_class=PlainTextResponse, include_in_schema=False)
def llms_txt():
    return """# BeamNG Mod Index API & Python SDK

Base URL: https://beamng-api.neondoesstuff.com
Python SDK Package: pip install beamng-mod-api-wrapper
User-Agent Header: BeamNG-Python-SDK/1.4.0

## Rate Limits & Auth
- Anonymous read limit: 15 requests/minute per IP
- Authenticated read limit: 120 requests/minute per API key (X-API-Key or Bearer token)
- Bulk endpoint (/mods/all): requires valid API key, 1 request/hour

## Synchronous Client: BeamNGClient
from beamng_api import BeamNGClient

with BeamNGClient(api_key="bng_...") as client:
    stats = client.get_stats()
    mods = client.get_mods(page=1, limit=10, category="vehicles,maps", sort="downloads")
    mod = client.get_mod(12345)
    matches = client.search("truck")
    outdated = client.sync_mods({12345: "1.0"})
    client.export_to_csv(mods.data, "mods.csv")

## Asynchronous Client: AsyncBeamNGClient
import asyncio
from beamng_api import AsyncBeamNGClient

async def main():
    async with AsyncBeamNGClient(api_key="bng_...") as client:
        stats = await client.get_stats()
        mods = await client.get_mods(page=1, limit=10, sort="newest")
        batch = await client.get_multiple_mods([12345, 67890])

asyncio.run(main())

## Key API Endpoints
- GET /stats — total mods and downloads
- GET /categories — category counts
- GET /mods — paginated list with category, exclude_category, author, sort
- GET /mods/search?q=... — search by title
- GET /mods/{mod_id} — single mod + details
- GET /mods/all — full mod dump (API key required; 1 req/hr)
- GET /keys — sign up for an API key
"""

@app.get("/robots.txt", response_class=PlainTextResponse, include_in_schema=False)
def robots_txt():
    return """User-agent: *
Allow: /
Allow: /docs
Disallow: /mods/
Disallow: /mods/all
Disallow: /dev
"""


_BANNER_URL = "https://raw.githubusercontent.com/Neon727/BeamNG-Mod-Index-API/main/banner.json"
_banner_cache = {"ts": 0.0, "data": None}


def _get_banner():
    now = time.time()
    if now - _banner_cache["ts"] < 300:  # 5 min cache
        return _banner_cache["data"]
    try:
        r = httpx.get(_BANNER_URL, timeout=2.0)
        data = r.json() if r.ok else None
    except Exception:
        data = _banner_cache["data"]
    _banner_cache["ts"] = now
    _banner_cache["data"] = data
    return data


@app.get("/", summary="API Root & Health Check")
def read_root(request: Request):
    # 1. Fetch the total mod count safely
    total_mods = 0
    try:
        conn = get_db()
        cursor = conn.cursor()
        cursor.execute("SELECT COUNT(*) FROM mods")
        total_mods = cursor.fetchone()[0]
        conn.close()
    except Exception:
        pass

    banner = _get_banner()

    # 2. Check if the client wants HTML
    accept_header = request.headers.get("accept", "")

    if "text/html" in accept_header:
        return HTMLResponse(f"""
        <!DOCTYPE html>
        <html>
            <head>
                <title>BeamNG Mod Index API - {total_mods:,} Mods</title>
                <meta name="description" content="A free, community-built REST API for the BeamNG.drive mod repository. Search {total_mods:,} mods, get metadata, and direct download links.">
                <meta property="og:title" content="BeamNG Mod Index API">
                <meta property="og:description" content="Indexing {total_mods:,} mods with direct download links.">
                <style>
                    body {{ font-family: system-ui, -apple-system, sans-serif; background: #0f1115; color: white; padding: 40px 20px; display: flex; flex-direction: column; align-items: center; }}
                    h1 {{ color: #F0C040; font-size: 3rem; margin-bottom: 10px; text-align: center; }}
                    p.subtitle {{ color: #a0a0a0; font-size: 1.2rem; max-width: 600px; margin: 0 auto 20px auto; text-align: center; }}

                    /* Badges */
                    .badges {{ display: flex; justify-content: center; gap: 10px; margin-bottom: 30px; }}
                    .badge {{ background: #1a202a; border: 1px solid #333; padding: 6px 12px; border-radius: 20px; font-size: 0.85rem; font-weight: bold; color: #4caf50; }}
                    .badge.blue {{ color: #3b82f6; }}

                    a {{ color: #4caf50; font-weight: bold; text-decoration: none; font-size: 1.1rem; }}
                    a:hover {{ text-decoration: underline; }}
                    .box {{ background: #1a202a; padding: 20px; border-radius: 8px; display: inline-block; margin-bottom: 30px; border: 1px solid #333; }}
                    pre {{ margin: 0; font-family: monospace; color: #4caf50; font-size: 1.1rem; }}

                    /* Search Interface */
                    .search-container {{ width: 100%; max-width: 900px; background: #1a202a; border: 1px solid #333; border-radius: 12px; overflow: hidden; display: flex; flex-direction: column; box-shadow: 0 10px 30px rgba(0,0,0,0.5); }}
                    .search-header {{ padding: 15px; background: #151a22; border-bottom: 1px solid #333; display: flex; gap: 10px; }}
                    .search-input {{ flex-grow: 1; background: #0f1115; border: 1px solid #333; color: white; padding: 12px 15px; border-radius: 6px; font-size: 1rem; outline: none; }}
                    .search-input:focus {{ border-color: #F0C040; }}
                    .search-btn {{ background: #F0C040; color: #000; font-weight: bold; border: none; padding: 0 20px; border-radius: 6px; cursor: pointer; transition: 0.2s; }}
                    .search-btn:hover {{ background: #e3b53b; }}

                    .search-body {{ display: flex; height: 400px; }}
                    .results-list {{ width: 40%; border-right: 1px solid #333; overflow-y: auto; background: #1a202a; }}
                    .result-item {{ padding: 15px; border-bottom: 1px solid #2a2a2a; cursor: pointer; transition: 0.2s; display: flex; align-items: center; gap: 15px; }}
                    .result-item:hover {{ background: #252e3b; }}
                    .result-img {{ width: 40px; height: 40px; border-radius: 6px; object-fit: cover; background: #333; }}
                    .result-title {{ font-weight: bold; font-size: 0.95rem; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }}
                    .result-author {{ font-size: 0.8rem; color: #a0a0a0; }}

                    .details-pane {{ width: 60%; padding: 25px; overflow-y: auto; background: #181d26; }}
                    .details-placeholder {{ color: #666; text-align: center; margin-top: 100px; font-style: italic; }}
                    .detail-title {{ font-size: 1.5rem; color: #F0C040; margin: 0 0 5px 0; }}
                    .detail-author {{ color: #a0a0a0; margin-bottom: 15px; }}
                    .detail-stats {{ display: flex; gap: 15px; margin-bottom: 15px; font-size: 0.9rem; }}
                    .stat-pill {{ background: #252e3b; padding: 4px 10px; border-radius: 20px; font-weight: bold; color: #4caf50; }}
                    .detail-link {{ display: inline-block; background: #4caf50; color: #000; padding: 10px 15px; border-radius: 6px; text-decoration: none; font-weight: bold; margin-top: 10px; }}
                    .detail-link:hover {{ background: #5cd661; }}

                    /* Homepage banner */
                    .banner {{
                        width: 100%; max-width: 900px; margin: 0 auto 20px auto;
                        padding: 12px 18px; border-radius: 8px;
                        display: flex; align-items: center; justify-content: space-between;
                        gap: 12px; font-size: 0.95rem; font-weight: 600;
                        box-sizing: border-box;
                    }}
                    .banner-info    {{ background: #1e3a5f; color: #93c5fd; border: 1px solid #3b82f6; }}
                    .banner-warning {{ background: #4a3a12; color: #fcd34d; border: 1px solid #f59e0b; }}
                    .banner-success {{ background: #163d2b; color: #86efac; border: 1px solid #22c55e; }}
                    .banner-danger  {{ background: #4c1d1d; color: #fca5a5; border: 1px solid #ef4444; }}
                    .banner-close {{
                        background: transparent; border: none; color: inherit;
                        font-size: 1.3rem; line-height: 1; cursor: pointer; opacity: 0.7;
                    }}
                    .banner-close:hover {{ opacity: 1; }}

                    /* Disclaimer footer */
                    .disclaimer {{ margin-top: 40px; max-width: 680px; text-align: center; font-size: 0.8rem; line-height: 1.6; color: #777; }}
                    .disclaimer a {{ font-size: inherit; color: #999; text-decoration: underline; font-weight: normal; }}

                    /* Scrollbar */
                    ::-webkit-scrollbar {{ width: 8px; }}
                    ::-webkit-scrollbar-track {{ background: #0f1115; }}
                    ::-webkit-scrollbar-thumb {{ background: #333; border-radius: 4px; }}
                    ::-webkit-scrollbar-thumb:hover {{ background: #555; }}
                </style>
            </head>
            <body>
                <h1>BeamNG Mod Index API</h1>
                <p class="subtitle">The unofficial, community-built API indexing {total_mods:,}+ mods from the official BeamNG repository.</p>

                <div class="badges">
                    <span class="badge">📦 {total_mods:,} Mods Indexed</span>
                    <span class="badge blue">🌐 CORS Enabled</span>
                </div>

                <a href="/docs">View Interactive Documentation &rarr;</a>

                <br>
                <div class="box">
                    <pre>pip install beamng-mod-api-wrapper</pre>
                </div>

                <!-- SEARCH INTERFACE -->
                <div class="search-container">
                    <div class="search-header">
                        <input type="text" id="searchInput" class="search-input" placeholder="Search for mods (e.g., 'civetta', 'honda')...">
                        <button id="searchBtn" class="search-btn">Search</button>
                    </div>
                    <div class="search-body">
                        <div class="results-list" id="resultsList">
                            <div class="details-placeholder">Search to see results</div>
                        </div>
                        <div class="details-pane" id="detailsPane">
                            <div class="details-placeholder">Click a mod to view details</div>
                        </div>
                    </div>
                </div>

                <p class="disclaimer">
                    Unofficial community project. Not affiliated with or endorsed by BeamNG GmbH.<br>
                    All links (downloads, mod pages, images, screenshots) point directly to BeamNG.com — no files or media are hosted or proxied here.
                </p>

                <script>
                    // --- Homepage banner ---
                    (function () {{
                        const URL = 'https://raw.githubusercontent.com/Neon727/BeamNG-Mod-Index-API/main/banner.json';
                        fetch(URL, {{ cache: 'no-cache' }})
                            .then(r => r.ok ? r.json() : null)
                            .then(b => {{
                                if (!b || !b.active || !b.message) return;

                                const KEY = 'banner_dismissed';
                                if (b.dismissible && sessionStorage.getItem(KEY) === b.message) return;

                                const el = document.createElement('div');
                                el.className = 'banner banner-' + (b.level || 'info');

                                const span = document.createElement('span');
                                span.textContent = b.message;
                                el.appendChild(span);

                                if (b.dismissible) {{
                                    const btn = document.createElement('button');
                                    btn.className = 'banner-close';
                                    btn.setAttribute('aria-label', 'Dismiss');
                                    btn.textContent = '×';
                                    btn.onclick = () => {{
                                        el.remove();
                                        sessionStorage.setItem(KEY, b.message);
                                    }};
                                    el.appendChild(btn);
                                }}

                                document.body.prepend(el);
                            }})
                            .catch(() => {{}});
                    }})();

                    // --- Search interface ---
                    const searchInput = document.getElementById('searchInput');
                    const searchBtn = document.getElementById('searchBtn');
                    const resultsList = document.getElementById('resultsList');
                    const detailsPane = document.getElementById('detailsPane');

                    // Trigger search on Enter key
                    searchInput.addEventListener('keypress', (e) => {{
                        if (e.key === 'Enter') searchBtn.click();
                    }});

                    searchBtn.addEventListener('click', async () => {{
                        const query = searchInput.value.trim();
                        if (!query) return;

                        resultsList.innerHTML = '<div class="details-placeholder">Searching...</div>';
                        detailsPane.innerHTML = '<div class="details-placeholder">Click a mod to view details</div>';

                        try {{
                            const res = await fetch(`/mods/search?q=${{encodeURIComponent(query)}}`);
                            const data = await res.json();

                            if (!data.data || data.data.length === 0) {{
                                resultsList.innerHTML = '<div class="details-placeholder">No mods found</div>';
                                return;
                            }}

                            resultsList.innerHTML = '';
                            data.data.forEach(mod => {{
                                const el = document.createElement('div');
                                el.className = 'result-item';
                                el.innerHTML = `
                                    <img class="result-img" src="${{mod.image_url}}" onerror="this.src='https://www.beamng.com/styles/uix/xenresource/resource_icon.png'">
                                    <div style="overflow: hidden;">
                                        <div class="result-title">${{mod.title}}</div>
                                        <div class="result-author">by ${{mod.author}}</div>
                                    </div>
                                `;
                                el.onclick = () => loadDetails(mod.id);
                                resultsList.appendChild(el);
                            }});
                        }} catch (e) {{
                            resultsList.innerHTML = '<div class="details-placeholder">API Error</div>';
                        }}
                    }});

                    async function loadDetails(id) {{
                        detailsPane.innerHTML = '<div class="details-placeholder">Loading details...</div>';
                        try {{
                            const res = await fetch(`/mods/${{id}}`);
                            const mod = await res.json();

                            const version = mod.details && mod.details.current_version_name ? mod.details.current_version_name : 'Unknown';
                            const rating = mod.details && mod.details.rating_average ? `⭐ ${{mod.details.rating_average}}` : '⭐ Unrated';
                            const downloadUrl = mod.details && mod.details.download_url ? mod.details.download_url : mod.mod_url;

                            detailsPane.innerHTML = `
                                <h2 class="detail-title">${{mod.title}}</h2>
                                <div class="detail-author">by ${{mod.author}}</div>
                                <div class="detail-stats">
                                    <span class="stat-pill">${{mod.category.toUpperCase()}}</span>
                                    <span class="stat-pill">${{mod.downloads.toLocaleString()}} Downloads</span>
                                    <span class="stat-pill">${{rating}}</span>
                                    <span class="stat-pill">v${{version}}</span>
                                </div>
                                <a href="${{downloadUrl}}" target="_blank" class="detail-link">Download Mod</a>
                            `;
                        }} catch (e) {{
                            detailsPane.innerHTML = '<div class="details-placeholder">Error loading details</div>';
                        }}
                    }}
                </script>
            </body>
        </html>
        """)

    # 3. If it's an API client, return the JSON dictionary
    response = pretty_json_response({
        "message": "Welcome to the BeamNG Mod Index API!",
        "status": "online",
        "total_mods_indexed": total_mods,
        "cors": "enabled",
        "announcement": banner if banner and banner.get("active") else None,
        "disclaimer": "Unofficial community project. Not affiliated with or endorsed by BeamNG GmbH. All links (downloads, mod pages, images, screenshots) point directly to BeamNG.com — no files or media are hosted or proxied here.",
        "documentation": "Visit /docs for interactive Swagger UI",
        "repo": "https://github.com/Neon727/BeamNG-Mod-Index-API",
        "wiki": "https://github.com/Neon727/BeamNG-Mod-Index-API/wiki",
        "by": "Neon (https://neondoesstuff.com)",
        "Python SDK": "pip install beamng-mod-api-wrapper",
        "available_endpoints": {
            "get_mods": "/mods?page=1&limit=10&category=vehicles,maps&exclude_category=automation&sort=downloads",
            "get_all_mods": "/mods/all (API key; 1 request/hour)",
            "search_mods": "/mods/search?q=tow",
            "get_categories": "/categories",
            "get_stats": "/stats",
            "get_api_key": "/keys",
        },
        "anonymous_rate_limit": "15 requests per minute per IP",
        "authenticated_read_limit": "120 requests per minute per key",
    })
    response.headers["Cache-Control"] = "no-store"
    return response
    
@app.get("/categories", summary="Get all categories and their mod counts")
async def get_categories(request: Request):
    await enforce_read_limit(request)
    conn = get_db()
    try:
        cursor = conn.cursor()
        cursor.execute(
            "SELECT category, COUNT(*) as count FROM mods GROUP BY category ORDER BY count DESC"
        )
        results = [dict(row) for row in cursor.fetchall()]
    finally:
        conn.close()
    return pretty_json_response(
        {"categories": results},
        headers=rate_limit_headers(request.state.limit, request.state.reset_at),
    )


@app.get("/stats", summary="Get global database statistics")
async def get_stats(request: Request):
    await enforce_read_limit(request)
    conn = get_db()
    try:
        cursor = conn.cursor()
        cursor.execute("SELECT COUNT(*) as total_mods, SUM(downloads) as total_downloads FROM mods")
        row = cursor.fetchone()
        result = {
            "total_mods": row["total_mods"] or 0,
            "total_downloads": row["total_downloads"] or 0,
        }
    finally:
        conn.close()
    return pretty_json_response(
        result,
        headers=rate_limit_headers(request.state.limit, request.state.reset_at),
    )


@app.get("/mods/all", summary="Get all mods (API key required; one request/hour)")
async def get_all_mods(request: Request):
    await enforce_bulk_limit(request)
    conn = get_db()
    try:
        cursor = conn.cursor()
        cursor.execute("SELECT * FROM mods ORDER BY id DESC")
        mods = [dict(row) for row in cursor.fetchall()]
    finally:
        conn.close()

    return pretty_json_response(
        {"total": len(mods), "data": mods},
        headers={
            "Cache-Control": "private, max-age=21600",
            **rate_limit_headers(request.state.limit, request.state.reset_at),
        },
    )


@app.get("/mods", summary="Get paginated list of mods")
async def get_mods(
    request: Request,
    page: int = Query(1, ge=1),
    limit: int = Query(10, ge=1, le=50),
    category: Optional[str] = Query(None, description="Comma-separated list of categories to INCLUDE (e.g., vehicles,maps)"),
    exclude_category: Optional[str] = Query(None, description="Comma-separated list of categories to EXCLUDE (e.g., automation)"),
    author: Optional[str] = Query(None, description="Filter by author name (partial match)"),
    featured: Optional[bool] = Query(None, description="If true, only featured mods; if false, only non-featured"),
    sort: str = Query("newest", description="Sort by: newest, oldest, downloads, title, author"),
):
    await enforce_read_limit(request)

    sort_options = {
        "newest": "id DESC",
        "oldest": "id ASC",
        "downloads": "downloads DESC",
        "title": "title ASC",
        "author": "author ASC",
    }
    order_by = sort_options.get(sort, "id DESC")

    conn = get_db()
    try:
        cursor = conn.cursor()
        offset = (page - 1) * limit

        conditions = []
        params = []

        if featured is not None:
            conditions.append(
                "COALESCE((SELECT md.featured FROM mod_details md WHERE md.id = mods.id LIMIT 1), 0) = ?"
            )
            params.append(1 if featured else 0)

        if category:
            include_list = [c.strip() for c in category.split(",") if c.strip()]
            if include_list:
                placeholders = ",".join(["?"] * len(include_list))
                conditions.append(f"category IN ({placeholders})")
                params.extend(include_list)

        if exclude_category:
            exclude_list = [c.strip() for c in exclude_category.split(",") if c.strip()]
            if exclude_list:
                placeholders = ",".join(["?"] * len(exclude_list))
                conditions.append(f"category NOT IN ({placeholders})")
                params.extend(exclude_list)

        if author:
            conditions.append("author LIKE ?")
            params.append(f"%{author}%")

        where_clause = ""
        if conditions:
            where_clause = " WHERE " + " AND ".join(conditions)

        count_query = f"SELECT COUNT(*) FROM mods{where_clause}"
        cursor.execute(count_query, params)
        total_count = cursor.fetchone()[0]

        data_query = f"SELECT * FROM mods{where_clause} ORDER BY {order_by} LIMIT ? OFFSET ?"
        cursor.execute(data_query, params + [limit, offset])
        mods = [dict(row) for row in cursor.fetchall()]

    finally:
        conn.close()

    return pretty_json_response(
        {"page": page, "limit": limit, "total": total_count, "data": mods},
        headers=rate_limit_headers(request.state.limit, request.state.reset_at),
    )

@app.get("/mods/search", summary="Search mods by title")
async def search_mods(request: Request, q: str = Query(..., min_length=1)):
    await enforce_read_limit(request)
    conn = get_db()
    try:
        cursor = conn.cursor()
        cursor.execute("SELECT * FROM mods WHERE title LIKE ?", (f"%{q}%",))
        mods = [dict(row) for row in cursor.fetchall()]
    finally:
        conn.close()

    return pretty_json_response(
        {"query": q, "results_count": len(mods), "data": mods},
        headers=rate_limit_headers(request.state.limit, request.state.reset_at),
    )


@app.get("/carousel", response_class=HTMLResponse, include_in_schema=False)
def mod_carousel():
    return """
    <!DOCTYPE html>
    <html lang="en">
    <head>
        <meta charset="UTF-8">
        <meta name="viewport" content="width=device-width, initial-scale=1.0">
        <title>Newest BeamNG Mods</title>
        <style>
            body {
                background: radial-gradient(circle at center, #1e1e1e 0%, #0a0a0a 100%);
                color: #ffffff;
                font-family: 'Inter', 'Segoe UI', Tahoma, sans-serif;
                display: flex;
                flex-direction: column;
                align-items: center;
                justify-content: center;
                min-height: 100vh;
                margin: 0;
                overflow: hidden;
            }
            .carousel-card {
                width: 420px;
                background: rgba(30, 30, 30, 0.85);
                backdrop-filter: blur(10px);
                border: 1px solid rgba(255, 255, 255, 0.1);
                border-radius: 16px;
                box-shadow: 0 20px 50px rgba(0,0,0,0.7);
                overflow: hidden;
            }
            .image-container {
                position: relative;
                width: 100%;
                height: 240px;
                background: #111;
                overflow: hidden;
            }
            .image-container::after {
                content: '';
                position: absolute;
                bottom: 0;
                left: 0;
                right: 0;
                height: 50%;
                background: linear-gradient(to top, rgba(30, 30, 30, 1) 0%, rgba(30, 30, 30, 0) 100%);
                pointer-events: none;
                z-index: 2;
            }
            .mod-image {
                width: 100%;
                height: 100%;
                object-fit: cover;
                opacity: 0;
                transition: opacity 0.4s ease, filter 0.4s ease;
                z-index: 1;
            }
            .mod-image.loading {
                opacity: 0.6;
                filter: blur(15px) brightness(0.6);
            }
            .mod-image.loaded {
                opacity: 1;
                filter: blur(0px) brightness(1);
            }
            .mod-image.thumbnail-mode {
                opacity: 1;
                filter: blur(3px) brightness(0.7);
                transform: scale(1.1);
            }
            .mod-info {
                padding: 24px;
                position: relative;
                z-index: 3;
                margin-top: -20px;
            }
            .mod-title {
                font-size: 1.4rem;
                font-weight: 800;
                margin: 0 0 4px 0;
                white-space: nowrap;
                overflow: hidden;
                text-overflow: ellipsis;
            }
            .mod-author {
                color: #9e9e9e;
                font-size: 0.95rem;
                margin-bottom: 16px;
            }
            .mod-stats {
                display: flex;
                justify-content: space-between;
                align-items: center;
                font-size: 0.9rem;
                font-weight: 700;
                margin-bottom: 16px;
            }
            .category-badge {
                background: rgba(76, 175, 80, 0.15);
                color: #4caf50;
                padding: 4px 10px;
                border-radius: 20px;
                text-transform: uppercase;
                font-size: 0.75rem;
            }
        </style>
    </head>
    <body>
        <div class="carousel-card">
            <div class="image-container">
                <img id="modImg" class="mod-image" alt="Mod preview">
            </div>
            <div class="mod-info">
                <div id="modTitle" class="mod-title">Loading mods...</div>
                <div id="modAuthor" class="mod-author">BeamNG Mod Index</div>
                <div class="mod-stats">
                    <span id="modCategory" class="category-badge">ALL</span>
                    <span id="modDownloads">0 downloads</span>
                </div>
            </div>
        </div>
        <script>
            async function loadCarousel() {
                try {
                    const res = await fetch('/mods?page=1&limit=10&sort=newest');
                    const data = await res.json();
                    const mods = data.data || [];
                    if (!mods.length) return;
                    let idx = 0;
                    const imgEl = document.getElementById('modImg');
                    const titleEl = document.getElementById('modTitle');
                    const authorEl = document.getElementById('modAuthor');
                    const catEl = document.getElementById('modCategory');
                    const dlEl = document.getElementById('modDownloads');

                    function render(mod) {
                        titleEl.textContent = mod.title;
                        authorEl.textContent = 'by ' + mod.author;
                        catEl.textContent = mod.category;
                        dlEl.textContent = (mod.downloads || 0).toLocaleString() + ' downloads';
                        imgEl.className = 'mod-image loading';
                        if (mod.image_url) {
                            imgEl.src = mod.image_url;
                            imgEl.onload = () => { imgEl.className = 'mod-image loaded'; };
                            imgEl.onerror = () => { imgEl.className = 'mod-image thumbnail-mode'; };
                        } else {
                            imgEl.removeAttribute('src');
                            imgEl.className = 'mod-image thumbnail-mode';
                        }
                    }

                    render(mods[0]);
                    setInterval(() => {
                        idx = (idx + 1) % mods.length;
                        render(mods[idx]);
                    }, 4000);
                } catch (e) {
                    console.error(e);
                }
            }
            loadCarousel();
        </script>
        <script>
          window.va = window.va || function () { (window.vaq = window.vaq || []).push(arguments); };
        </script>
        <script defer src="/_vercel/insights/script.js"></script>
    </body>
    </html>
    """


@app.get("/widget", response_class=HTMLResponse, include_in_schema=False)
def widget_html():
    """The dynamic Mod Spotlight widget."""
    return """
    <!DOCTYPE html>
    <html>
    <head>
        <style>
            @import url('https://fonts.googleapis.com/css2?family=Inter:wght@400;600;800&display=swap');
            body {
                margin: 0; padding: 0; font-family: 'Inter', sans-serif; background: transparent;
            }
            .widget-card {
                background: #18181b;
                border: 1px solid #27272a;
                border-radius: 12px;
                width: 320px;
                color: #fff;
                box-shadow: 0 10px 30px rgba(0,0,0,0.5);
                text-decoration: none;
                display: flex;
                flex-direction: column;
                overflow: hidden;
                transition: transform 0.2s, border-color 0.2s;
            }
            .widget-card:hover {
                transform: translateY(-2px);
                border-color: #4caf50;
            }
            .widget-header {
                display: flex;
                justify-content: space-between;
                align-items: center;
                padding: 12px 16px;
                background: #1e1e24;
                border-bottom: 1px solid #27272a;
                font-size: 0.75rem;
                font-weight: 800;
                color: #a1a1aa;
                text-transform: uppercase;
                letter-spacing: 0.5px;
            }
            .widget-status {
                color: #4caf50;
                display: flex;
                align-items: center;
                gap: 4px;
            }
            .widget-status::before {
                content: '';
                width: 6px; height: 6px;
                background: #4caf50;
                border-radius: 50%;
                display: inline-block;
                box-shadow: 0 0 8px #4caf50;
            }
            .mod-content {
                display: flex;
                padding: 16px;
                gap: 12px;
                align-items: center;
            }
            .mod-img {
                width: 64px; height: 64px;
                border-radius: 8px;
                object-fit: cover;
                background: #27272a;
                flex-shrink: 0;
            }
            .mod-info {
                display: flex;
                flex-direction: column;
                min-width: 0;
            }
            .mod-title {
                font-weight: 800;
                font-size: 0.95rem;
                color: #fff;
                white-space: nowrap;
                overflow: hidden;
                text-overflow: ellipsis;
                margin: 0 0 2px 0;
            }
            .mod-author {
                font-size: 0.8rem;
                color: #a1a1aa;
                white-space: nowrap;
                overflow: hidden;
                text-overflow: ellipsis;
                margin: 0;
            }
            .widget-footer {
                padding: 10px 16px;
                background: #1e1e24;
                font-size: 0.75rem;
                color: #71717a;
                display: flex;
                justify-content: space-between;
                align-items: center;
                border-top: 1px solid #27272a;
            }
            .footer-stat { font-weight: 600; color: #4caf50; }
        </style>
    </head>
    <body>
        <a href="https://beamng-api.neondoesstuff.com" target="_blank" class="widget-card">
            <div class="widget-header">
                <span>Random Mod</span>
                <span class="widget-status">Live Index</span>
            </div>

            <div class="mod-content">
                <img id="mod-img" class="mod-img" src="" alt="Mod Thumbnail" referrerpolicy="no-referrer">
                <div class="mod-info">
                    <p class="mod-title" id="mod-title">Loading...</p>
                    <p class="mod-author" id="mod-author">by ...</p>
                </div>
            </div>

            <div class="widget-footer">
                <span id="mod-downloads">0 Downloads</span>
                <span id="mod-count">...</span>
            </div>
        </a>

        <script>
            async function updateWidget() {
                try {
                    // 1. Fetch the total count first
                    const statsRes = await fetch('https://beamng-api.neondoesstuff.com/stats');
                    const statsData = await statsRes.json();
                    const totalMods = statsData.total_mods;

                    // 2. Pick a random page (since limit=1, page = offset)
                    const randomPage = Math.floor(Math.random() * totalMods) + 1;

                    // 3. Fetch that one random mod
                    const modRes = await fetch(`https://beamng-api.neondoesstuff.com/mods?page=${randomPage}&limit=1`);
                    const modData = await modRes.json();

                    if (modData.data && modData.data.length > 0) {
                        const randomMod = modData.data[0];

                        document.getElementById('mod-img').src = randomMod.image_url || 'https://www.beamng.com/styles/uix/xenresource/resource_icon.png';
                        document.getElementById('mod-title').innerText = randomMod.title;
                        document.getElementById('mod-author').innerText = "by " + randomMod.author;
                        document.getElementById('mod-downloads').innerText = randomMod.downloads.toLocaleString() + " Downloads";
                    }

                    if (totalMods) {
                        document.getElementById('mod-count').innerText = totalMods.toLocaleString() + " Mods Indexed";
                    }
                } catch (e) {
                    console.error("Widget failed to load data", e);
                }
            }

            updateWidget();
            setInterval(updateWidget, 10000);
        </script>
    </body>
    </html>
    """


@app.get("/widget.js", response_class=PlainTextResponse, include_in_schema=False)
def widget_script():
    """The embed script."""
    return """
    (function() {
        const container = document.createElement('div');
        container.id = 'beamng-api-widget';

        const iframe = document.createElement('iframe');
        iframe.src = 'https://beamng-api.neondoesstuff.com/widget';
        iframe.style.width = '322px'; // 320px + borders
        iframe.style.height = '160px';
        iframe.style.border = 'none';
        iframe.style.overflow = 'hidden';
        iframe.style.background = 'transparent';
        iframe.scrolling = 'no';

        container.appendChild(iframe);
        document.currentScript.parentNode.insertBefore(container, document.currentScript.nextSibling);
    })();
    """


@app.get("/favicon.ico", include_in_schema=False)
async def favicon():
    svg = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 100"><text y=".9em" font-size="90">🏗️</text></svg>'
    return Response(content=svg, media_type="image/svg+xml")


@app.get("/mods/{mod_id}", summary="Get a single mod by ID")
async def get_mod(request: Request, mod_id: int):
    await enforce_read_limit(request)
    conn = get_db()
    try:
        cursor = conn.cursor()
        cursor.execute("SELECT * FROM mods WHERE id = ?", (mod_id,))
        row = cursor.fetchone()

        if not row:
            raise HTTPException(status_code=404, detail="Mod not found")

        result = dict(row)

        cursor.execute("SELECT * FROM mod_details WHERE id = ?", (mod_id,))
        detail_row = cursor.fetchone()

        if detail_row:
            detail = dict(detail_row)

            # Parse JSON columns into lists before returning them.
            for key in ("screenshots_json", "videos_json", "tags_json"):
                raw = detail.pop(key, None)
                try:
                    detail[key.replace("_json", "")] = json.loads(raw) if raw else []
                except json.JSONDecodeError:
                    detail[key.replace("_json", "")] = []

            result["details"] = detail
        else:
            result["details"] = None

    finally:
        conn.close()

    return pretty_json_response(
        result,
        headers=rate_limit_headers(request.state.limit, request.state.reset_at),
    )
