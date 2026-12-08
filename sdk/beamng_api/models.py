from typing import Optional, List
from pydantic import BaseModel

class ModDetails(BaseModel):
    subscriptions: Optional[int] = 0
    rating_average: Optional[float] = None
    rating_count: Optional[int] = None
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
