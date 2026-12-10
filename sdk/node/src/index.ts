export interface ModDetails {
    id: number;
    unique_id?: string;
    featured: number;
    subscriptions: number;
    first_release_date?: string;
    last_update_date?: string;
    rating_average?: number;
    rating_count: number;
    current_version_name?: string;
    download_url?: string;
    screenshots: string[];
    videos: any[];
    tags: string[];
}

export interface Mod {
    id: number;
    title: string;
    author: string;
    category: string;
    mod_url: string;
    image_url: string;
    downloads: number;
    indexed_at?: string;
    details?: ModDetails;
}

export interface ModListResponse {
    page: number;
    limit: number;
    total: number;
    data: Mod[];
}

export interface StatsResponse {
    total_mods: number;
    total_downloads: number;
}

export interface ModQuery {
    page?: number;
    limit?: number;
    category?: string;
    exclude_category?: string;
    author?: string;
    sort?: 'newest' | 'oldest' | 'downloads' | 'title' | 'author';
}

export class BeamNGClient {
    private baseUrl = "https://beamng-api.neondoesstuff.com";
    private headers: Record<string, string> = {
        "User-Agent": "BeamNG-Node-SDK/1.0.0",
    };

    constructor(apiKey?: string) {
        if (apiKey) {
            this.headers["X-API-Key"] = apiKey;
        }
    }

    private async request<T>(endpoint: string, params?: Record<string, any>): Promise<T> {
        const url = new URL(`${this.baseUrl}${endpoint}`);
        if (params) {
            Object.keys(params).forEach(key => {
                if (params[key] !== undefined) {
                    url.searchParams.append(key, params[key].toString());
                }
            });
        }

        const response = await fetch(url.toString(), { headers: this.headers });
        
        if (!response.ok) {
            throw new Error(`API error: ${response.status} ${response.statusText}`);
        }
        
        return response.json() as Promise<T>;
    }

    async getStats(): Promise<StatsResponse> {
        return this.request<StatsResponse>("/stats");
    }

    async getMod(id: number): Promise<Mod> {
        return this.request<Mod>(`/mods/${id}`);
    }

    async getMods(query: ModQuery = {}): Promise<ModListResponse> {
        return this.request<ModListResponse>("/mods", query);
    }

    async search(q: string): Promise<Mod[]> {
        const res = await this.request<{ data: Mod[] }>("/mods/search", { q });
        return res.data;
    }
}
