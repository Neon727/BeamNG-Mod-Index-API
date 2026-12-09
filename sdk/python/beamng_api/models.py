from typing import Optional, List
from pydantic import BaseModel

class ModDetails(BaseModel):
    id: int
    unique_id: Optional[str] = None
    featured: int = 0
    subscriptions: int = 0
    first_release_date: Optional[str] = None
    last_update_date: Optional[str] = None
    rating_average: Optional[float] = None
    rating_count: int = 0
    current_version_name: Optional[str] = None
    current_version_released_at: Optional[str] = None
    current_version_downloads: Optional[int] = None
    current_version_rating_average: Optional[float] = None
    current_version_rating_count: Optional[int] = None
    scraped_at: Optional[str] = None
    download_url: Optional[str] = None
    screenshots: List[str] = []
    videos: List[dict] = []
    tags: List[str] = []

class Mod(BaseModel):
    id: int
    title: str
    author: str
    category: str
    mod_url: str
    image_url: str
    downloads: int
    indexed_at: Optional[str] = None
    details: Optional[ModDetails] = None

class ModListResponse(BaseModel):
    page: int
    limit: int
    total: int
    data: List[Mod]

class StatsResponse(BaseModel):
    total_mods: int
    total_downloads: int
