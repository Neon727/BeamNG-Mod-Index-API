from typing import Optional, List, Literal, Final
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


class CategoryInfo(BaseModel):
    category: str
    count: int

class CategoriesResponse(BaseModel):
    categories: List[CategoryInfo]

CategoryLiteral = Literal[
    "automation", "mods_of_mods", "skins", "vehicles", "maps",
    "ui_apps", "license_plates", "scenarios", "sounds", "track_builder",
]

class Categories:
    """Canonical category names + typo guard.

    Matches the live /categories response; update if the repo adds categories.
    """
    AUTOMATION: Final = "automation"
    MODS_OF_MODS: Final = "mods_of_mods"
    SKINS: Final = "skins"
    VEHICLES: Final = "vehicles"
    MAPS: Final = "maps"
    UI_APPS: Final = "ui_apps"
    LICENSE_PLATES: Final = "license_plates"
    SCENARIOS: Final = "scenarios"
    SOUNDS: Final = "sounds"
    TRACK_BUILDER: Final = "track_builder"

    ALL: Final[tuple] = (
        AUTOMATION, MODS_OF_MODS, SKINS, VEHICLES, MAPS,
        UI_APPS, LICENSE_PLATES, SCENARIOS, SOUNDS, TRACK_BUILDER,
    )

    @classmethod
    def normalize(cls, value: str) -> Optional[str]:
        """'UI Apps', 'UI Apps', 'ui-apps' -> 'ui_apps'."""
        slug = value.strip().lower().replace(" ", "_").replace("-", "_")
        return slug if slug in cls.ALL else None

    @classmethod
    def require(cls, value: str) -> str:
        """Typo guard — raises on unknown category."""
        canonical = cls.normalize(value)
        if canonical is None:
            raise ValueError(
                f"Unknown category {value!r}. Valid: {', '.join(cls.ALL)}"
            )
        return canonical
