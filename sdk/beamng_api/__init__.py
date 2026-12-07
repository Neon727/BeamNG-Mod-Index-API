import httpx
import time
import asyncio
import random
import os
from typing import Optional, Generator, Any, List
from pydantic import BaseModel, Field
from tqdm import tqdm

# ==========================================
# 📦 PYDANTIC MODELS (For IDE Autocomplete)
# ==========================================
class ModDetails(BaseModel):
    subscriptions: Optional[int] = 0
    rating_average: Optional[float] = None
    first_release_date: Optional[str] = None
    current_version_name: Optional[str] = None
    download_url: Optional[str] = None
    screenshots: List[str] = []
    tags: List[str] = []

class Mod(BaseModel):
    id: int
    title: str
    author: str
    category: str
    mod_url: str
    image_url: str
    downloads: int
    details: Optional[ModDetails] = None

class ModListResponse(BaseModel):
    page: int
    limit: int
    total: int
    data: List[Mod]

class StatsResponse(BaseModel):
    total_mods: int
    total_downloads: int

# ==========================================
# 🚨 CUSTOM EXCEPTIONS
# ==========================================
class BeamNGError(Exception):
    """Base exception for all BeamNG API errors."""
    pass

class BeamNGRateLimitError(BeamNGError):
    """Raised when the API rate limit is exceeded."""
    pass

class BeamNGNotFoundError(BeamNGError):
    """Raised when a mod is not found."""
    pass

# ==========================================
# 🟢 SYNCHRONOUS CLIENT
# ==========================================
class BeamNGClient:
    def __init__(self, api_key: Optional[str] = None):
        self.base_url = "https://beamng-api.neondoesstuff.com"
        self.headers = {"User-Agent": "BeamNG-Python-SDK/1.2.0"}
        if api_key:
            self.headers["X-API-Key"] = api_key
        
        self.client = httpx.Client(base_url=self.base_url, headers=self.headers, timeout=20.0, follow_redirects=True)

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        self.client.close()

    def _request(self, endpoint: str, params: dict = None) -> dict:
        retries = 3
        for attempt in range(retries):
            try:
                response = self.client.get(endpoint, params=params)
                if response.status_code == 404:
                    raise BeamNGNotFoundError("The requested resource was not found.")
                if response.status_code == 429:
                    raise BeamNGRateLimitError("Rate limit exceeded. Please slow down.")
                
                response.raise_for_status()
                return response.json()
            except httpx.HTTPStatusError as e:
                if e.response.status_code >= 500 and attempt < retries - 1:
                    time.sleep(2 ** attempt) # Exponential backoff
                    continue
                raise BeamNGError(f"API request failed with status {e.response.status_code}")

    def get_mods(self, page: int = 1, limit: int = 10, category: Optional[str] = None, 
                 exclude_category: Optional[str] = None, author: Optional[str] = None, 
                 sort: str = "newest") -> ModListResponse:
        params = {
            "page": page, "limit": limit, "sort": sort,
            "category": category, "exclude_category": exclude_category, "author": author
        }
        params = {k: v for k, v in params.items() if v is not None}
        return ModListResponse(**self._request("/mods", params=params))

    def get_top_mods(self, limit: int = 10) -> ModListResponse:
        return self.get_mods(sort="downloads", limit=limit)

    def get_mod(self, mod_id: int) -> Mod:
        return Mod(**self._request(f"/mods/{mod_id}"))

    def get_random_mod(self) -> Mod:
        """Fetches a completely random mod from the database."""
        stats = self.get_stats()
        random_page = random.randint(1, stats.total_mods)
        res = self.get_mods(page=random_page, limit=1)
        if res.data:
            return res.data[0]
        return self.get_random_mod()

    def search(self, query: str) -> List[Mod]:
        res = self._request("/mods/search", params={"q": query})
        return [Mod(**m) for m in res.get("data", [])]

    def get_stats(self) -> StatsResponse:
        return StatsResponse(**self._request("/stats"))

    def download_mod(self, mod_id: int, save_directory: str = ".") -> str:
        """Downloads the mod's .zip file directly to your PC."""
        mod = self.get_mod(mod_id)
        if not mod.details or not mod.details.download_url:
            raise BeamNGError("No download URL available for this mod.")
        
        # Clean filename
        safe_title = "".join([c for c in mod.title if c.isalpha() or c.isdigit() or c in ' -_']).strip()
        filepath = os.path.join(save_directory, f"{safe_title}.zip")

        print(f"Downloading {mod.title}...")
        with self.client.stream("GET", mod.details.download_url) as response:
            response.raise_for_status()
            total_size = int(response.headers.get('content-length', 0))
            with open(filepath, 'wb') as f, tqdm(
                desc=safe_title,
                total=total_size,
                unit='iB',
                unit_scale=True,
                unit_divisor=1024,
            ) as bar:
                for data in response.iter_bytes():
                    size = f.write(data)
                    bar.update(size)
                    
        return filepath


# ==========================================
# 🔵 ASYNCHRONOUS CLIENT
# ==========================================
class AsyncBeamNGClient:
    def __init__(self, api_key: Optional[str] = None):
        self.base_url = "https://beamng-api.neondoesstuff.com"
        self.headers = {"User-Agent": "BeamNG-Python-SDK/1.2.0"}
        if api_key:
            self.headers["X-API-Key"] = api_key
        
        self.client = httpx.AsyncClient(base_url=self.base_url, headers=self.headers, timeout=20.0, follow_redirects=True)

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc_val, exc_tb):
        await self.client.aclose()

    async def _request(self, endpoint: str, params: dict = None) -> dict:
        retries = 3
        for attempt in range(retries):
            try:
                response = await self.client.get(endpoint, params=params)
                if response.status_code == 404:
                    raise BeamNGNotFoundError("The requested resource was not found.")
                if response.status_code == 429:
                    raise BeamNGRateLimitError("Rate limit exceeded. Please slow down.")
                
                response.raise_for_status()
                return response.json()
            except httpx.HTTPStatusError as e:
                if e.response.status_code >= 500 and attempt < retries - 1:
                    await asyncio.sleep(2 ** attempt)
                    continue
                raise BeamNGError(f"API request failed with status {e.response.status_code}")

    async def get_mods(self, page: int = 1, limit: int = 10, category: Optional[str] = None, 
                       exclude_category: Optional[str] = None, author: Optional[str] = None, 
                       sort: str = "newest") -> ModListResponse:
        params = {
            "page": page, "limit": limit, "sort": sort,
            "category": category, "exclude_category": exclude_category, "author": author
        }
        params = {k: v for k, v in params.items() if v is not None}
        return ModListResponse(**await self._request("/mods", params=params))

    async def get_top_mods(self, limit: int = 10) -> ModListResponse:
        return await self.get_mods(sort="downloads", limit=limit)

    async def get_mod(self, mod_id: int) -> Mod:
        return Mod(**await self._request(f"/mods/{mod_id}"))

    async def get_random_mod(self) -> Mod:
        stats = await self.get_stats()
        random_page = random.randint(1, stats.total_mods)
        res = await self.get_mods(page=random_page, limit=1)
        if res.data:
            return res.data[0]
        return await self.get_random_mod()

    async def search(self, query: str) -> List[Mod]:
        res = await self._request("/mods/search", params={"q": query})
        return [Mod(**m) for m in res.get("data", [])]

    async def get_stats(self) -> StatsResponse:
        return StatsResponse(**await self._request("/stats"))
