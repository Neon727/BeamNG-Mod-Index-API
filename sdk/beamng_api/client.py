import httpx
import time
import asyncio
import random
import os
import json
import csv
from typing import Optional, Generator, List
from tqdm import tqdm

from .models import Mod, ModListResponse, StatsResponse
from .exceptions import BeamNGError, BeamNGRateLimitError, BeamNGNotFoundError

# ==========================================
# 🟢 SYNCHRONOUS CLIENT
# ==========================================
class BeamNGClient:
    def __init__(self, api_key: Optional[str] = None):
        self.base_url = "https://beamng-api.neondoesstuff.com"
        self.headers = {"User-Agent": "BeamNG-Python-SDK/1.3.0"}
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
                    time.sleep(2 ** attempt)
                    continue
                raise BeamNGError(f"API request failed with status {e.response.status_code}")

    # --- Core Fetching ---
    def get_mods(self, page: int = 1, limit: int = 10, category: Optional[str] = None, 
                 exclude_category: Optional[str] = None, author: Optional[str] = None, 
                 sort: str = "newest") -> ModListResponse:
        params = {
            "page": page, "limit": limit, "sort": sort,
            "category": category, "exclude_category": exclude_category, "author": author
        }
        params = {k: v for k, v in params.items() if v is not None}
        return ModListResponse(**self._request("/mods", params=params))

    def get_mod(self, mod_id: int) -> Mod:
        return Mod(**self._request(f"/mods/{mod_id}"))

    def search(self, query: str) -> List[Mod]:
        res = self._request("/mods/search", params={"q": query})
        return [Mod(**m) for m in res.get("data", [])]

    def get_stats(self) -> StatsResponse:
        return StatsResponse(**self._request("/stats"))

    def get_categories(self) -> dict:
        return self._request("/categories")

    # --- Shortcuts ---
    def get_top_mods(self, limit: int = 10) -> ModListResponse:
        return self.get_mods(sort="downloads", limit=limit)

    def get_mods_by_author(self, author: str, limit: int = 20) -> ModListResponse:
        return self.get_mods(author=author, limit=limit)

    def get_mods_by_category(self, category: str, limit: int = 20) -> ModListResponse:
        return self.get_mods(category=category, limit=limit)

    def get_random_mod(self) -> Mod:
        stats = self.get_stats()
        random_page = random.randint(1, stats.total_mods)
        res = self.get_mods(page=random_page, limit=1)
        if res.data:
            return res.data[0]
        return self.get_random_mod()

    # --- Advanced Utilities ---
    def is_mod_outdated(self, mod_id: int, local_version: str) -> bool:
        """Checks if the API has a newer version than the local version provided."""
        mod = self.get_mod(mod_id)
        if mod.details and mod.details.current_version_name:
            return mod.details.current_version_name != local_version
        return False

    def export_to_json(self, mods: List[Mod], filename: str):
        """Exports a list of Mod objects to a JSON file."""
        with open(filename, "w", encoding="utf-8") as f:
            json.dump([mod.model_dump() for mod in mods], f, indent=4)
        print(f"Exported {len(mods)} mods to {filename}")

    def export_to_csv(self, mods: List[Mod], filename: str):
        """Exports a list of Mod objects to a CSV file."""
        if not mods:
            return
        # Extract keys from the first mod to use as headers
        headers = list(mods[0].model_dump().keys())
        with open(filename, "w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=headers)
            writer.writeheader()
            for mod in mods:
                # Flatten details dictionary for CSV compatibility
                row = mod.model_dump()
                row["details"] = str(row["details"]) 
                writer.writerow(row)
        print(f"Exported {len(mods)} mods to {filename}")

    def iter_all_mods(self, category: Optional[str] = None, exclude_category: Optional[str] = None,
                      author: Optional[str] = None, limit: int = 50, delay: float = 1.0) -> Generator[Mod, None, None]:
        page = 1
        while True:
            data = self.get_mods(page=page, limit=limit, category=category, 
                                 exclude_category=exclude_category, author=author)
            mods = data.data
            if not mods: break
            for mod in mods: yield mod
            total_pages = (data.total + limit - 1) // limit
            if page >= total_pages: break
            page += 1
            time.sleep(delay)

    def download_mod(self, mod_id: int, save_directory: str = ".") -> str:
        mod = self.get_mod(mod_id)
        if not mod.details or not mod.details.download_url:
            raise BeamNGError("No download URL available for this mod.")
        
        safe_title = "".join([c for c in mod.title if c.isalpha() or c.isdigit() or c in ' -_']).strip()
        filepath = os.path.join(save_directory, f"{safe_title}.zip")

        with self.client.stream("GET", mod.details.download_url) as response:
            response.raise_for_status()
            total_size = int(response.headers.get('content-length', 0))
            with open(filepath, 'wb') as f, tqdm(
                desc=safe_title, total=total_size, unit='iB', unit_scale=True, unit_divisor=1024,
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
        self.headers = {"User-Agent": "BeamNG-Python-SDK/1.3.0"}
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

    async def get_mod(self, mod_id: int) -> Mod:
        return Mod(**await self._request(f"/mods/{mod_id}"))

    async def get_top_mods(self, limit: int = 10) -> ModListResponse:
        return await self.get_mods(sort="downloads", limit=limit)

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
