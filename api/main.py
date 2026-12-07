import base64
import hashlib
import hmac
import json
import os
import secrets
import sqlite3
import time
from datetime import date
from typing import Optional

import httpx
import psycopg
from fastapi import FastAPI, File, Form, HTTPException, Query, Request, UploadFile, Depends
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, RedirectResponse, Response, PlainTextResponse
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from fastapi.openapi.docs import get_swagger_ui_html, get_redoc_html
from psycopg.rows import dict_row
from dotenv import load_dotenv

load_dotenv()

app = FastAPI(title="BeamNG Mod API", docs_url=None, redoc_url=None)


def pretty_json_response(content, headers=None):
    return Response(
        content=json.dumps(content, indent=2, ensure_ascii=False),
        media_type="application/json",
        headers=headers,
    )


# Enable CORS for public access
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],  
    allow_credentials=True,
    allow_methods=["*"],  
    allow_headers=["*"],  
)

TMP_DB_PATH = "/tmp/mods.db"

GITHUB_TOKEN = os.getenv("GITHUB_TOKEN")
GITHUB_REPO = os.getenv("GITHUB_REPO")
GITHUB_BRANCH = os.getenv("GITHUB_BRANCH", "main")

DATABASE_URL = os.getenv("DATABASE_URL")
TURNSTILE_SITE_KEY = os.getenv("TURNSTILE_SITE_KEY")
TURNSTILE_SECRET_KEY = os.getenv("TURNSTILE_SECRET_KEY")

# Admin secret for the dev dashboard
ADMIN_SECRET = os.getenv("ADMIN_SECRET", "supersecretpassword") 
TMP_DB_PATH = "/tmp/mods.db"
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

    raw_db_url = (
        f"https://raw.githubusercontent.com/{GITHUB_REPO}/"
        f"{GITHUB_BRANCH}/databases/mods.db"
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
    db_path = get_db_path()  # Now it can find the function above!
    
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
    key_hash = get_valid_api_key(request)

    if key_hash:
        allowed, reset_at = consume_limit(f"read:key:{key_hash}", 120, 60)
        limit = 120
        identity = key_hash
    else:
        ip_hash = hashlib.sha256(client_ip(request).encode()).hexdigest()
        allowed, reset_at = consume_limit(f"read:ip:{ip_hash}", ANON_LIMIT, ANON_WINDOW_SECONDS)
        limit = ANON_LIMIT
        identity = ip_hash

    if not allowed:
        raise HTTPException(
            status_code=429,
            detail="Rate limit exceeded",
            headers=rate_limit_headers(limit, reset_at),
        )

    request.state.api_key_hash = key_hash
    request.state.limit = limit
    request.state.reset_at = reset_at


async def enforce_bulk_limit(request: Request):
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
        
        # Total mods in the main list
        cursor.execute("SELECT COUNT(*) FROM mods")
        total_mods = cursor.fetchone()[0]
        
        # Total mods that have details
        cursor.execute("SELECT COUNT(*) FROM mod_details")
        total_enriched = cursor.fetchone()[0]
        
        # Mods missing details (Tier 0 Backlog)
        cursor.execute("""
            SELECT COUNT(*) FROM mods m 
            LEFT JOIN mod_details d ON m.id = d.id 
            WHERE d.id IS NULL
        """)
        backlog = cursor.fetchone()[0]
        
        # Calculate percentage
        percent_enriched = (total_enriched / total_mods * 100) if total_mods > 0 else 0
        
    finally:
        db_conn.close()

    # 3. Generate HTML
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
        created_str = time.strftime('%Y-%m-%d %H:%M', time.localtime(k["created_at"]))
        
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
    ).body.decode('utf-8')
    
    # Inject Vercel Analytics script before closing body tag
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
    ).body.decode('utf-8')
    
    # Inject Vercel Analytics script before closing body tag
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

@app.get("/robots.txt", response_class=PlainTextResponse, include_in_schema=False)
def robots_txt():
    return """User-agent: *
Allow: /
Disallow: /mods/
Disallow: /mods/all
Disallow: /dev
"""

@app.get("/", summary="API Root & Health Check")
def read_root():
    return pretty_json_response({
        "message": "Welcome to the BeamNG Mod Index API!",
        "status": "online",
        "documentation": "Visit /docs for interactive Swagger UI",
        "repo": "https://github.com/Neon727/BeamNG-Mod-Index-API",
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
        "authenticated_read_limit": "120 requests per minute per API key",
    })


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


# --- ONLY THIS ROUTE WAS MODIFIED ---
@app.get("/mods", summary="Get paginated list of mods")
async def get_mods(
    request: Request,
    page: int = Query(1, ge=1),
    limit: int = Query(10, ge=1, le=50),
    category: Optional[str] = Query(None, description="Comma-separated list of categories to INCLUDE (e.g., vehicles,maps)"),
    exclude_category: Optional[str] = Query(None, description="Comma-separated list of categories to EXCLUDE (e.g., automation)"),
    author: Optional[str] = Query(None, description="Filter by author name (partial match)"),
    sort: str = Query("newest", description="Sort by: newest, oldest, downloads, title, author"),
):
    await enforce_read_limit(request)
    
    # Prevent SQL Injection by whitelisting the sort columns
    sort_options = {
        "newest": "id DESC",          # Higher BeamNG IDs = newer mods
        "oldest": "id ASC",
        "downloads": "downloads DESC",
        "title": "title ASC",
        "author": "author ASC"
    }
    order_by = sort_options.get(sort, "id DESC")

    conn = get_db()
    try:
        cursor = conn.cursor()
        offset = (page - 1) * limit

        # Dynamically build the WHERE clause based on provided filters
        conditions = []
        params = []

        # 1. Handle Multiple Includes
        if category:
            include_list = [c.strip() for c in category.split(",") if c.strip()]
            if include_list:
                placeholders = ",".join(["?"] * len(include_list))
                conditions.append(f"category IN ({placeholders})")
                params.extend(include_list)

        # 2. Handle Multiple Excludes
        if exclude_category:
            exclude_list = [c.strip() for c in exclude_category.split(",") if c.strip()]
            if exclude_list:
                placeholders = ",".join(["?"] * len(exclude_list))
                conditions.append(f"category NOT IN ({placeholders})")
                params.extend(exclude_list)
            
        # 3. Handle Author
        if author:
            conditions.append("author LIKE ?")
            params.append(f"%{author}%")

        where_clause = ""
        if conditions:
            where_clause = " WHERE " + " AND ".join(conditions)

        # 1. Get the total count matching the filters
        count_query = f"SELECT COUNT(*) FROM mods{where_clause}"
        cursor.execute(count_query, params)
        total_count = cursor.fetchone()[0]

        # 2. Get the actual paginated data
        data_query = f"SELECT * FROM mods{where_clause} ORDER BY {order_by} LIMIT ? OFFSET ?"
        cursor.execute(data_query, params + [limit, offset])
        mods = [dict(row) for row in cursor.fetchall()]

    finally:
        conn.close()

    return pretty_json_response(
        {"page": page, "limit": limit, "total": total_count, "data": mods},
        headers=rate_limit_headers(request.state.limit, request.state.reset_at),
    )
# -----------------------------------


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
            /* Gradient overlay so text is readable even if the image is bright */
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
            /* Fallback for mods with no screenshots: keep it slightly blurred so it looks cinematic */
            .mod-image.thumbnail-mode {
                opacity: 1;
                filter: blur(3px) brightness(0.7); 
                transform: scale(1.1); /* Slight zoom to hide blur edges */
            }
            .mod-info {
                padding: 24px;
                position: relative;
                z-index: 3;
                margin-top: -20px; /* Pulls text slightly over the gradient */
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
            .downloads-text { color: #4caf50; }
            .mod-details {
                background: rgba(0, 0, 0, 0.3);
                border: 1px solid rgba(255, 255, 255, 0.05);
                padding: 14px;
                border-radius: 10px;
                font-size: 0.85rem;
                color: #ccc;
                margin-bottom: 20px;
                line-height: 1.6;
                display: flex;
                flex-direction: column;
                gap: 6px;
                min-height: 65px;
            }
            .mod-link {
                display: block;
                text-align: center;
                background: #e53935;
                color: white;
                text-decoration: none;
                padding: 14px;
                border-radius: 8px;
                font-weight: 700;
                transition: background 0.2s, transform 0.2s;
            }
            .mod-link:hover { background: #d32f2f; transform: scale(1.02); }
            .loading-text { font-size: 0.85rem; color: #888; text-align: center; font-style: italic; }
        </style>
    </head>
    <body>

        <div class="carousel-card" id="carousel" style="display: none;">
            <div class="image-container">
                <img id="mod-image" class="mod-image" src="" alt="Mod Image" referrerpolicy="no-referrer">
            </div>
            <div class="mod-info">
                <h2 class="mod-title" id="mod-title">Title</h2>
                <div class="mod-author" id="mod-author">by Author</div>
                
                <div class="mod-stats">
                    <span class="category-badge" id="mod-category">Category</span>
                    <span class="downloads-text" id="mod-downloads">0 Downloads</span>
                </div>
                
                <div class="mod-details" id="mod-details"></div>
                <a href="#" id="mod-link" class="mod-link" target="_blank">Download on BeamNG</a>
            </div>
        </div>

        <script>
            let mods = [];
            let currentIndex = 0;
            let autoPlayTimer;
            let isHovered = false;

            async function fetchMods() {
                try {
                    // CHANGED: Fetching newest mods instead of most downloaded
                    const response = await fetch('/mods?limit=20&sort=newest');
                    const data = await response.json();
                    mods = data.data;
                    
                    if (mods.length > 0) {
                        document.getElementById('carousel').style.display = 'block';
                        updateCarousel();
                        startAutoPlay();
                    }
                } catch (error) { console.error(error); }
            }

            async function updateCarousel() {
                const mod = mods[currentIndex];
                const imgEl = document.getElementById('mod-image');
                const detailsDiv = document.getElementById('mod-details');
                
                // Reset image to blurred thumbnail placeholder
                imgEl.className = 'mod-image loading';
                imgEl.src = mod.image_url; 

                // Fill text instantly
                document.getElementById('mod-title').innerText = mod.title;
                document.getElementById('mod-author').innerText = "by " + mod.author;
                document.getElementById('mod-category').innerText = mod.category;
                document.getElementById('mod-downloads').innerText = mod.downloads.toLocaleString() + " Downloads";
                document.getElementById('mod-link').href = mod.mod_url;
                detailsDiv.innerHTML = '<div class="loading-text">⏳ Fetching details...</div>';

                try {
                    const res = await fetch(`/mods/${mod.id}`);
                    const fullMod = await res.json();
                    
                    let hasHighRes = false;

                    if (fullMod.details) {
                        const d = fullMod.details;
                        
                        // Check if the author actually uploaded screenshots
                        if (d.screenshots && Array.isArray(d.screenshots) && d.screenshots.length > 0) {
                            hasHighRes = true;
                            const targetImage = d.screenshots[0]; 
                            
                            // Preload the high-res image
                            const hiResImage = new Image();
                            hiResImage.src = targetImage;
                            hiResImage.onload = () => {
                                imgEl.src = targetImage;
                                imgEl.className = 'mod-image loaded'; 
                            };
                        }

                        // Populate details text
                        const rating = d.rating_average ? `⭐ <b>${d.rating_average}</b> (${d.rating_count} votes)` : "⭐ Unrated";
                        const subs = d.subscriptions ? `👥 <b>${d.subscriptions.toLocaleString()}</b> Subs` : "👥 0 Subs";
                        const version = d.current_version_name ? `📦 v${d.current_version_name}` : "";
                        
                        detailsDiv.innerHTML = `
                            <div style="display:flex; justify-content:space-between;">
                                <span>${rating}</span>
                                <span>${subs}</span>
                            </div>
                            <div style="color:#888; font-size:0.8rem; margin-top:4px;">
                                ${version} ${d.first_release_date ? `• Released: ${d.first_release_date.split('T')[0]}` : ''}
                            </div>
                        `;
                    } else {
                         detailsDiv.innerHTML = '<div class="loading-text">No extra details indexed yet.</div>';
                    }

                    // If the mod has no screenshots, keep it in cinematic thumbnail mode
                    if (!hasHighRes) {
                        setTimeout(() => {
                            imgEl.className = 'mod-image thumbnail-mode';
                        }, 300); 
                    }

                } catch (e) {
                    imgEl.className = 'mod-image thumbnail-mode';
                    detailsDiv.innerHTML = '<div class="loading-text">Failed to load details.</div>';
                }
            }

            function changeMod(direction) {
                currentIndex += direction;
                if (currentIndex >= mods.length) currentIndex = 0;
                if (currentIndex < 0) currentIndex = mods.length - 1;
                
                document.getElementById('mod-image').className = 'mod-image'; // Fade out
                setTimeout(() => updateCarousel(), 300);
            }

            function startAutoPlay() {
                autoPlayTimer = setInterval(() => {
                    if (!isHovered) changeMod(1);
                }, 6000); 
            }

            const card = document.getElementById('carousel');
            card.addEventListener('mouseenter', () => isHovered = true);
            card.addEventListener('mouseleave', () => isHovered = false);

            fetchMods();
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
