package beamng_api

// Mod is a mod row returned by the API. Details is populated by GET /mods/{id}.
type Mod struct {
	ID        int         `json:"id"`
	Title     string      `json:"title"`
	Author    string      `json:"author"`
	Category  string      `json:"category"`
	ModURL    string      `json:"mod_url"`
	ImageURL  string      `json:"image_url"`
	Downloads int         `json:"downloads"`
	IndexedAt string      `json:"indexed_at,omitempty"`
	Details   *ModDetails `json:"details,omitempty"`
}

// ModDetails contains scraped resource fields included by GET /mods/{id}.
type ModDetails struct {
	ID                          int      `json:"id"`
	UniqueID                    *string  `json:"unique_id"`
	Featured                    int      `json:"featured"`
	Subscriptions                int      `json:"subscriptions"`
	FirstReleaseDate             *string  `json:"first_release_date"`
	LastUpdateDate               *string  `json:"last_update_date"`
	RatingAverage                *float64 `json:"rating_average"`
	RatingCount                  *int     `json:"rating_count"`
	CurrentVersionName           *string  `json:"current_version_name"`
	CurrentVersionReleasedAt     *string  `json:"current_version_released_at"`
	CurrentVersionDownloads      *int     `json:"current_version_downloads"`
	CurrentVersionRatingAverage  *float64 `json:"current_version_rating_average"`
	CurrentVersionRatingCount    *int     `json:"current_version_rating_count"`
	Screenshots                  []string `json:"screenshots"`
	Videos                       []Video  `json:"videos"`
	Tags                         []string `json:"tags"`
	DownloadURL                  *string  `json:"download_url"`
	ScrapedAt                    *string  `json:"scraped_at"`
}

// Video represents a scraped video link.
type Video struct {
	Type string `json:"type"`
	URL  string `json:"url"`
}

// ModPage is the paginated /mods response.
type ModPage struct {
	Page  int   `json:"page"`
	Limit int   `json:"limit"`
	Total int   `json:"total"`
	Data  []Mod `json:"data"`
}

// Stats contains global API index statistics.
type Stats struct {
	TotalMods      int `json:"total_mods"`
	TotalDownloads int `json:"total_downloads"`
}

// Category contains a category name and its count of indexed mods.
type Category struct {
	Category string `json:"category"`
	Count    int    `json:"count"`
}

// ModQuery contains optional filters for GET /mods. Nil Page and Limit omit
// those query parameters; the API applies its own defaults when omitted.
type ModQuery struct {
	Page            *int
	Limit           *int
	Category        string
	ExcludeCategory string
	Author          string
	Sort            string
}
