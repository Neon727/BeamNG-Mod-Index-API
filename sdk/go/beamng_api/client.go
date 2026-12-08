package beamng_api

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net/http"
	"net/url"
	"strconv"
	"strings"
)

const defaultBaseURL = "https://beamng-api.neondoesstuff.com"

// Client is a client for the BeamNG Mod Index API.
type Client struct {
	BaseURL string
	APIKey  string
	HTTP    *http.Client
}

// New creates a client with no API key.
func New() *Client {
	return &Client{
		BaseURL: defaultBaseURL,
		HTTP:    &http.Client{Timeout: 30 * 1e9},
	}
}

// NewWithKey creates a client configured with an API key.
func NewWithKey(apiKey string) *Client {
	client := New()
	client.APIKey = apiKey
	return client
}

// APIError describes a non-success HTTP response from the API.
type APIError struct {
	StatusCode int
	Body       string
}

func (e *APIError) Error() string {
	return fmt.Sprintf("beamng API: HTTP %d: %s", e.StatusCode, e.Body)
}

func (c *Client) get(ctx context.Context, path string, params url.Values, headers map[string]string, out any) error {
	base := strings.TrimRight(c.BaseURL, "/")
	endpoint := base + "/" + strings.TrimLeft(path, "/")
	reqURL, err := url.Parse(endpoint)
	if err != nil {
		return fmt.Errorf("beamng API: build URL: %w", err)
	}
	if len(params) > 0 {
		query := reqURL.Query()
		for key, values := range params {
			for _, value := range values {
				query.Add(key, value)
			}
		}
		reqURL.RawQuery = query.Encode()
	}

	req, err := http.NewRequestWithContext(ctx, http.MethodGet, reqURL.String(), nil)
	if err != nil {
		return fmt.Errorf("beamng API: create request: %w", err)
	}
	req.Header.Set("Accept", "application/json")
	for key, value := range headers {
		req.Header.Set(key, value)
	}

	httpClient := c.HTTP
	if httpClient == nil {
		httpClient = http.DefaultClient
	}
	resp, err := httpClient.Do(req)
	if err != nil {
		return fmt.Errorf("beamng API: request failed: %w", err)
	}
	defer resp.Body.Close()

	body, err := io.ReadAll(resp.Body)
	if err != nil {
		return fmt.Errorf("beamng API: read response: %w", err)
	}
	if resp.StatusCode < http.StatusOK || resp.StatusCode >= http.StatusMultipleChoices {
		return &APIError{StatusCode: resp.StatusCode, Body: string(body)}
	}
	if out == nil || len(body) == 0 {
		return nil
	}
	if err := json.Unmarshal(body, out); err != nil {
		return fmt.Errorf("beamng API: decode response: %w", err)
	}
	return nil
}

// Ping checks whether the API root is reachable.
func (c *Client) Ping(ctx context.Context) error {
	return c.get(ctx, "/", nil, nil, nil)
}

// GetStats retrieves total mod and download counts.
func (c *Client) GetStats(ctx context.Context) (*Stats, error) {
	var result Stats
	if err := c.get(ctx, "/stats", nil, nil, &result); err != nil {
		return nil, err
	}
	return &result, nil
}

// GetCategories retrieves all categories and their mod counts.
func (c *Client) GetCategories(ctx context.Context) ([]Category, error) {
	var response struct {
		Categories []Category `json:"categories"`
	}
	if err := c.get(ctx, "/categories", nil, nil, &response); err != nil {
		return nil, err
	}
	return response.Categories, nil
}

// GetMod retrieves a mod by its database ID, including any scraped details.
func (c *Client) GetMod(ctx context.Context, id int) (*Mod, error) {
	var result Mod
	path := "/mods/" + strconv.Itoa(id)
	if err := c.get(ctx, path, nil, nil, &result); err != nil {
		return nil, err
	}
	return &result, nil
}

// GetMods retrieves a page of mods using optional filters.
func (c *Client) GetMods(ctx context.Context, query ModQuery) (*ModPage, error) {
	params := make(url.Values)
	if query.Page != nil {
		params.Set("page", strconv.Itoa(*query.Page))
	}
	if query.Limit != nil {
		params.Set("limit", strconv.Itoa(*query.Limit))
	}
	if query.Category != "" {
		params.Set("category", query.Category)
	}
	if query.ExcludeCategory != "" {
		params.Set("exclude_category", query.ExcludeCategory)
	}
	if query.Author != "" {
		params.Set("author", query.Author)
	}
	if query.Sort != "" {
		params.Set("sort", query.Sort)
	}
	var result ModPage
	if err := c.get(ctx, "/mods", params, nil, &result); err != nil {
		return nil, err
	}
	return &result, nil
}

// SearchMods searches mod titles and returns the matching mods.
func (c *Client) SearchMods(ctx context.Context, q string) ([]Mod, error) {
	var response struct {
		Data []Mod `json:"data"`
	}
	if err := c.get(ctx, "/mods/search", url.Values{"q": []string{q}}, nil, &response); err != nil {
		return nil, err
	}
	return response.Data, nil
}

// GetAllMods retrieves the full mod index. The endpoint requires an API key.
func (c *Client) GetAllMods(ctx context.Context) ([]Mod, error) {
	if strings.TrimSpace(c.APIKey) == "" {
		return nil, errors.New("beamng API: GetAllMods requires an API key")
	}
	var response struct {
		Data []Mod `json:"data"`
	}
	if err := c.get(ctx, "/mods/all", nil, map[string]string{"X-API-Key": c.APIKey}, &response); err != nil {
		return nil, err
	}
	return response.Data, nil
}
