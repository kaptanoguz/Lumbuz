package arsiv

import (
	"context"
	"encoding/json"
	"fmt"
	"io"
	"math"
	"net/http"
	"net/url"
	"regexp"
	"strconv"
	"strings"
	"time"
	"unicode"
)

// TVHit is one TMDb search result.
type TVHit struct {
	ID       int    `json:"id"`
	Name     string `json:"name"`
	Original string `json:"original_name"`
	FirstAir string `json:"first_air_date"`
	Votes    int    `json:"vote_count"`
}

// SeasonEP is one episode from /tv/{id}/season/{n}.
type SeasonEP struct {
	N    int    `json:"episode_number"`
	Name string `json:"name"`
	Air  string `json:"air_date"`
}

// TMDB looks up series and seasons. Tests use a fake.
type TMDB interface {
	SearchTV(ctx context.Context, query, year string) ([]TVHit, error)
	Season(ctx context.Context, id, season int) ([]SeasonEP, error)
}

// HTTP TMDB client. The key is never written into errors.
type TMDBClient struct {
	Key  string
	HTTP *http.Client
	Base string
}

func (c *TMDBClient) client() *http.Client {
	if c.HTTP != nil {
		return c.HTTP
	}
	return &http.Client{Timeout: 20 * time.Second}
}

func (c *TMDBClient) base() string {
	if c.Base != "" {
		return strings.TrimRight(c.Base, "/")
	}
	return "https://api.themoviedb.org/3"
}

func (c *TMDBClient) get(ctx context.Context, path string, q url.Values) ([]byte, error) {
	if strings.TrimSpace(c.Key) == "" {
		return nil, fmt.Errorf("TMDb anahtarı yok (LUMBUZ_TMDB_KEY veya secrets.json içindeki tmdb_key)")
	}
	q.Set("api_key", c.Key)
	req, err := http.NewRequestWithContext(ctx, http.MethodGet, c.base()+path+"?"+q.Encode(), nil)
	if err != nil {
		return nil, err
	}
	req.Header.Set("User-Agent", "Lumbuz-Arsiv/1.0")
	res, err := c.client().Do(req)
	if err != nil {
		return nil, fmt.Errorf("TMDb'ye ulaşılamadı")
	}
	defer res.Body.Close()
	body, err := io.ReadAll(io.LimitReader(res.Body, 4<<20))
	if err != nil {
		return nil, err
	}
	if res.StatusCode == http.StatusNotFound {
		return nil, nil
	}
	if res.StatusCode != http.StatusOK {
		return nil, fmt.Errorf("TMDb %d", res.StatusCode)
	}
	return body, nil
}

func (c *TMDBClient) SearchTV(ctx context.Context, query, year string) ([]TVHit, error) {
	q := url.Values{"query": {query}, "language": {"tr-TR"}}
	if year != "" {
		q.Set("first_air_date_year", year)
	}
	body, err := c.get(ctx, "/search/tv", q)
	if err != nil || body == nil {
		return nil, err
	}
	var doc struct {
		Results []TVHit `json:"results"`
	}
	if err := json.Unmarshal(body, &doc); err != nil {
		return nil, err
	}
	return doc.Results, nil
}

func (c *TMDBClient) Season(ctx context.Context, id, season int) ([]SeasonEP, error) {
	q := url.Values{"language": {"en-US"}}
	body, err := c.get(ctx, fmt.Sprintf("/tv/%d/season/%d", id, season), q)
	if err != nil || body == nil {
		return nil, err
	}
	var doc struct {
		Episodes []SeasonEP `json:"episodes"`
	}
	if err := json.Unmarshal(body, &doc); err != nil {
		return nil, err
	}
	return doc.Episodes, nil
}

// CachedTMDB stores responses in SQLite. ttl 0 means the cached body never expires.
type CachedTMDB struct {
	Inner TMDB
	Store *Store
	TTL   time.Duration
	now   func() time.Time
}

func (c *CachedTMDB) SearchTV(ctx context.Context, query, year string) ([]TVHit, error) {
	key := "search|" + query + "|" + year
	var hits []TVHit
	if ok, err := c.load(key, &hits); err != nil || ok {
		return hits, err
	}
	hits, err := c.Inner.SearchTV(ctx, query, year)
	if err != nil {
		return nil, err
	}
	if err := c.store(key, hits); err != nil {
		return hits, err
	}
	return hits, nil
}

func (c *CachedTMDB) Season(ctx context.Context, id, season int) ([]SeasonEP, error) {
	key := fmt.Sprintf("season|%d|%d", id, season)
	var eps []SeasonEP
	if ok, err := c.load(key, &eps); err != nil || ok {
		return eps, err
	}
	eps, err := c.Inner.Season(ctx, id, season)
	if err != nil {
		return nil, err
	}
	if err := c.store(key, eps); err != nil {
		return eps, err
	}
	return eps, nil
}

func (c *CachedTMDB) load(key string, dest any) (bool, error) {
	body, ok, err := c.Store.CachedJSON(key, c.TTL)
	if err != nil || !ok {
		return false, err
	}
	return true, json.Unmarshal(body, dest)
}

func (c *CachedTMDB) store(key string, v any) error {
	b, err := json.Marshal(v)
	if err != nil {
		return err
	}
	return c.Store.PutJSON(key, b)
}

// ResolveSeries picks a TMDb series the way metadata.search_tmdb does.
func ResolveSeries(ctx context.Context, api TMDB, title, year string) (TVHit, bool, error) {
	queries := SearchCandidates(title)
	seen := map[string]struct{}{}
	var uniq []string
	for _, q := range queries {
		if _, ok := seen[q]; ok {
			continue
		}
		seen[q] = struct{}{}
		uniq = append(uniq, q)
	}
	for _, q := range uniq {
		hits, err := api.SearchTV(ctx, q, year)
		if err != nil {
			return TVHit{}, false, err
		}
		if hit, ok := PickTV(hits, q, year); ok {
			return hit, true, nil
		}
		if year != "" {
			hits, err = api.SearchTV(ctx, q, "")
			if err != nil {
				return TVHit{}, false, err
			}
			if hit, ok := PickTV(hits, q, year); ok {
				return hit, true, nil
			}
		}
	}
	return TVHit{}, false, nil
}

// PickTV chooses the best of the first 10 hits, ported from metadata._pick / _score.
func PickTV(hits []TVHit, query, year string) (TVHit, bool) {
	if len(hits) == 0 {
		return TVHit{}, false
	}
	if len(hits) > 10 {
		hits = hits[:10]
	}
	best := hits[0]
	bestS := scoreTV(hits[0], query, year)
	for _, h := range hits[1:] {
		if s := scoreTV(h, query, year); s > bestS {
			best, bestS = h, s
		}
	}
	return best, true
}

var nonAlnum = regexp.MustCompile(`[^a-z0-9]+`)

func normAlnum(s string) string {
	return nonAlnum.ReplaceAllString(Fold(s), "")
}

func scoreTV(h TVHit, query, year string) float64 {
	nq := normAlnum(query)
	nt, no := normAlnum(h.Name), normAlnum(h.Original)
	s := 0.0
	if nq != "" && (nq == nt || nq == no) {
		s += 10
	} else if nq != "" && (strings.HasPrefix(nt, nq) || strings.HasPrefix(no, nq) || (nt != "" && strings.HasPrefix(nq, nt))) {
		s += 4
	}
	qw := wordSet(query)
	tw := wordSet(h.Name + " " + h.Original)
	inter := 0
	for w := range qw {
		if _, ok := tw[w]; ok {
			inter++
		}
	}
	s += 4 * float64(inter) / math.Max(1, float64(len(qw)))
	ry := ""
	if len(h.FirstAir) >= 4 {
		ry = h.FirstAir[:4]
	}
	if year != "" && ry != "" {
		yi, e1 := strconv.Atoi(year)
		ri, e2 := strconv.Atoi(ry)
		if e1 == nil && e2 == nil {
			if abs(yi-ri) <= 1 {
				s += 5
			} else {
				s -= 4
			}
		}
	}
	s += math.Min(3.5, math.Log10(1+float64(h.Votes)))
	return s
}

func wordSet(s string) map[string]struct{} {
	s = Fold(s)
	var b strings.Builder
	for _, r := range s {
		if unicode.IsLetter(r) || unicode.IsDigit(r) || r == ' ' {
			b.WriteRune(r)
		} else {
			b.WriteRune(' ')
		}
	}
	out := map[string]struct{}{}
	for _, w := range strings.Fields(b.String()) {
		out[w] = struct{}{}
	}
	return out
}

func abs(n int) int {
	if n < 0 {
		return -n
	}
	return n
}

// Aired reports whether an air date is on or before today. Empty dates have not aired.
// Dates are YYYY-MM-DD, so string order matches calendar order.
func Aired(air, today string) bool {
	return air != "" && air <= today
}
