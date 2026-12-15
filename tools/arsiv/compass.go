package arsiv

import (
	"bytes"
	"context"
	"encoding/json"
	"fmt"
	"io"
	"net/http"
	"net/url"
	"regexp"
	"strings"
	"time"
)

// Release is one Compass search hit, using the camelCase fields Compass sends.
type Release struct {
	Title      string `json:"title"`
	Source     string `json:"source"`
	Year       *int   `json:"year"`
	Seeders    int    `json:"seeders"`
	Magnet     string `json:"magnet"`
	TorrentURL string `json:"torrentUrl"`
}

// Compass talks to the local Compass server the way homeflix/tracker.py does:
// the session token is read from the homepage, search is GET /api/search, and a
// download is POST /api/downloads. Compass itself searches Jackett when one is
// configured in its settings; this client does not talk to Jackett directly.
type Compass struct {
	BaseURL string
	HTTP    *http.Client
	token   string
}

func (c *Compass) client() *http.Client {
	if c.HTTP != nil {
		return c.HTTP
	}
	return &http.Client{Timeout: 45 * time.Second}
}

var tokenRe = regexp.MustCompile(`name="app-token"\s+content="([a-f0-9]+)"`)

func (c *Compass) tokenHeader(ctx context.Context, force bool) (string, error) {
	if c.token != "" && !force {
		return c.token, nil
	}
	req, err := http.NewRequestWithContext(ctx, http.MethodGet, strings.TrimRight(c.BaseURL, "/")+"/", nil)
	if err != nil {
		return "", err
	}
	res, err := c.client().Do(req)
	if err != nil {
		return "", fmt.Errorf("Compass'a ulaşılamadı (%s)", strings.TrimRight(c.BaseURL, "/"))
	}
	defer res.Body.Close()
	body, err := io.ReadAll(io.LimitReader(res.Body, 2<<20))
	if err != nil {
		return "", err
	}
	m := tokenRe.FindSubmatch(body)
	if m == nil {
		return "", fmt.Errorf("Compass anahtarı okunamadı")
	}
	c.token = string(m[1])
	return c.token, nil
}

func (c *Compass) do(ctx context.Context, method, path string, query url.Values, body any) (*http.Response, error) {
	var last *http.Response
	for attempt := 0; attempt < 2; attempt++ {
		tok, err := c.tokenHeader(ctx, attempt > 0)
		if err != nil {
			return nil, err
		}
		var rdr io.Reader
		if body != nil {
			b, err := json.Marshal(body)
			if err != nil {
				return nil, err
			}
			rdr = bytes.NewReader(b)
		}
		u := strings.TrimRight(c.BaseURL, "/") + path
		if len(query) > 0 {
			u += "?" + query.Encode()
		}
		req, err := http.NewRequestWithContext(ctx, method, u, rdr)
		if err != nil {
			return nil, err
		}
		req.Header.Set("x-app-token", tok)
		if body != nil {
			req.Header.Set("Content-Type", "application/json")
		}
		res, err := c.client().Do(req)
		if err != nil {
			return nil, err
		}
		if res.StatusCode == http.StatusForbidden && attempt == 0 {
			res.Body.Close()
			c.token = ""
			continue
		}
		last = res
		break
	}
	return last, nil
}

// Search asks Compass for TV releases. Compass runs the configured providers
// (Internet Archive, and Jackett/Torznab when the user added one).
func (c *Compass) Search(ctx context.Context, query string) ([]Release, error) {
	res, err := c.do(ctx, http.MethodGet, "/api/search", url.Values{"q": {query}, "category": {"tv"}}, nil)
	if err != nil {
		return nil, err
	}
	defer res.Body.Close()
	body, _ := io.ReadAll(io.LimitReader(res.Body, 8<<20))
	if res.StatusCode != http.StatusOK {
		return nil, fmt.Errorf("Compass arama %d", res.StatusCode)
	}
	var doc struct {
		Results []Release `json:"results"`
	}
	if err := json.Unmarshal(body, &doc); err != nil {
		return nil, err
	}
	return doc.Results, nil
}

// DownloadPayload is the POST /api/downloads body Lumbuz's tracker sends.
type DownloadPayload struct {
	Title      string `json:"title,omitempty"`
	Source     string `json:"source,omitempty"`
	Magnet     string `json:"magnet,omitempty"`
	TorrentURL string `json:"torrentUrl,omitempty"`
	Year       *int   `json:"year,omitempty"`
}

func payloadOf(r Release) DownloadPayload {
	src := r.Source
	if src == "" {
		src = "Arşiv"
	}
	return DownloadPayload{Title: r.Title, Source: src, Magnet: r.Magnet, TorrentURL: r.TorrentURL, Year: r.Year}
}

// Add posts a download. Compass returns 201. A multi-file magnet stays in
// Compass's "picking" state until someone chooses files; that is Compass's own
// behavior and this client does not invent a file-selection call.
func (c *Compass) Add(ctx context.Context, p DownloadPayload) error {
	res, err := c.do(ctx, http.MethodPost, "/api/downloads", nil, p)
	if err != nil {
		return err
	}
	defer res.Body.Close()
	body, _ := io.ReadAll(io.LimitReader(res.Body, 1<<20))
	if res.StatusCode != http.StatusOK && res.StatusCode != http.StatusCreated {
		msg := strings.TrimSpace(string(body))
		if len(msg) > 160 {
			msg = msg[:160]
		}
		return fmt.Errorf("Compass indirme %d: %s", res.StatusCode, msg)
	}
	return nil
}

var (
	badReleaseRe = regexp.MustCompile(`(?i)(?:^|[^a-z0-9])(cam|hdcam|camrip|telesync|hdts|ts|tsrip|screener|scr)(?:[^a-z0-9]|$)`)
	epAnyRe      = regexp.MustCompile(`(?i)(?:^|[^a-z0-9])s\d+[\s._-]*e\d+|(?:^|[^a-z0-9])\d+x\d+`)
	stopWords    = map[string]struct{}{"the": {}, "a": {}, "an": {}, "of": {}, "and": {}, "ve": {}}
)

// PickRelease chooses a search hit the way tracker._pick does.
// ep < 0 selects a season pack instead of one episode.
func PickRelease(results []Release, names []string, season, ep int) (Release, bool) {
	best := Release{}
	bestS := -1.0
	found := false
	for _, r := range results {
		if r.Seeders < 1 || badReleaseRe.MatchString(r.Title) || (r.Magnet == "" && r.TorrentURL == "") {
			continue
		}
		start, ok := tagStart(r.Title, season, ep)
		if !ok {
			continue
		}
		if ep < 0 && epAnyRe.MatchString(r.Title) {
			continue
		}
		if !headMatches(r.Title, start, names) {
			continue
		}
		sc := releaseScore(r)
		if sc > bestS {
			best, bestS, found = r, sc, true
		}
	}
	return best, found
}

func tagStart(title string, season, ep int) (int, bool) {
	if ep >= 0 {
		re := regexp.MustCompile(fmt.Sprintf(`(?i)(?:s0*%d[\s._-]*e0*%d|0*%dx0*%d)`, season, ep, season, ep))
		for _, loc := range re.FindAllStringIndex(title, -1) {
			if boundaryBefore(title, loc[0]) && boundaryAfterDigit(title, loc[1]) {
				return loc[0], true
			}
		}
		return 0, false
	}
	re := regexp.MustCompile(fmt.Sprintf(`(?i)(?:s0*%d|season[\s._-]*0*%d)`, season, season))
	for _, loc := range re.FindAllStringIndex(title, -1) {
		if !boundaryBefore(title, loc[0]) {
			continue
		}
		rest := title[loc[1]:]
		matched := strings.ToLower(title[loc[0]:loc[1]])
		if strings.HasPrefix(matched, "s") && !strings.HasPrefix(matched, "season") {
			if rest != "" {
				c := rest[0]
				if (c >= '0' && c <= '9') || c == 'e' || c == 'E' {
					continue
				}
			}
		} else if rest != "" && rest[0] >= '0' && rest[0] <= '9' {
			continue
		}
		return loc[0], true
	}
	return 0, false
}

func boundaryBefore(s string, i int) bool {
	if i <= 0 {
		return true
	}
	c := s[i-1]
	return !((c >= 'a' && c <= 'z') || (c >= '0' && c <= '9'))
}

func boundaryAfterDigit(s string, i int) bool {
	if i >= len(s) {
		return true
	}
	c := s[i]
	return c < '0' || c > '9'
}

func headMatches(title string, tagStart int, names []string) bool {
	head := releaseNorm(stripYear(title[:tagStart]))
	for _, n := range names {
		nn := releaseNorm(stripYear(n))
		if nn != "" && (head == nn || strings.HasSuffix(head, " "+nn)) {
			return true
		}
	}
	return false
}

var yearInTitle = regexp.MustCompile(`\b(19|20)\d{2}\b`)

func stripYear(s string) string { return yearInTitle.ReplaceAllString(s, " ") }

func releaseNorm(s string) string {
	s = strings.ToLower(s)
	s = strings.ReplaceAll(s, "&amp;", " and ")
	s = strings.ReplaceAll(s, "&", " and ")
	s = strings.Map(func(r rune) rune {
		switch r {
		case '\'', '’', '`':
			return -1
		}
		return r
	}, s)
	var b strings.Builder
	for _, r := range s {
		if (r >= 'a' && r <= 'z') || (r >= '0' && r <= '9') || strings.ContainsRune("ğüşıöçâîû", r) {
			b.WriteRune(r)
		} else {
			b.WriteRune(' ')
		}
	}
	var words []string
	for _, w := range strings.Fields(b.String()) {
		if _, stop := stopWords[w]; stop {
			continue
		}
		words = append(words, w)
	}
	return strings.Join(words, " ")
}

func releaseScore(r Release) float64 {
	seed := r.Seeders
	if seed > 300 {
		seed = 300
	}
	s := float64(seed) * 0.5
	t := r.Title
	switch {
	case regexp.MustCompile(`(?i)1080p`).MatchString(t):
		s += 40
	case regexp.MustCompile(`(?i)720p`).MatchString(t):
		s += 15
	case regexp.MustCompile(`(?i)2160p|4k|uhd`).MatchString(t):
		s += 20
	}
	if regexp.MustCompile(`(?i)x265|hevc|h\.?265`).MatchString(t) {
		s += 5
	}
	if regexp.MustCompile(`(?i)web[-. ]?(dl|rip)|bluray|hdtv`).MatchString(t) {
		s += 8
	}
	return s
}

// QueueAction is one line of a Compass queue attempt.
type QueueAction struct {
	Gap     Gap
	Query   string
	Release Release
	Payload DownloadPayload
	Status  string // dry-run, sent, already, missing, error
	Err     string
	Pack    bool
}

const packMin = 3

// QueueMissing searches Compass for missing episodes and, with send=true, posts them.
// send=false prints the payload and does not record anything. Already-sent episodes
// are skipped unless force is set. Three or more gaps in one season are offered as
// one season pack first, matching Lumbuz's tracker.
func QueueMissing(ctx context.Context, st *Store, c *Compass, gaps []Gap, send, force bool) ([]QueueAction, error) {
	by := map[string][]Gap{}
	var order []string
	for _, g := range gaps {
		k := fmt.Sprintf("%s|%d", g.SeriesKey, g.Season)
		if _, ok := by[k]; !ok {
			order = append(order, k)
		}
		by[k] = append(by[k], g)
	}
	var actions []QueueAction
	for _, k := range order {
		eps := by[k]
		left := append([]Gap(nil), eps...)
		if len(eps) >= packMin {
			name := eps[0].Names
			if len(name) == 0 {
				name = []string{eps[0].Series}
			}
			query := fmt.Sprintf("%s S%02d", name[0], eps[0].Season)
			act, used, err := queueOne(ctx, st, c, eps, query, eps[0].Season, -1, send, force)
			if err != nil {
				return actions, err
			}
			if used || act.Status == "already" {
				actions = append(actions, act)
				left = nil
			}
		}
		for _, g := range left {
			name := g.Names
			if len(name) == 0 {
				name = []string{g.Series}
			}
			query := fmt.Sprintf("%s S%02dE%02d", name[0], g.Season, g.Episode)
			act, _, err := queueOne(ctx, st, c, []Gap{g}, query, g.Season, g.Episode, send, force)
			if err != nil {
				return actions, err
			}
			actions = append(actions, act)
		}
	}
	return actions, nil
}

func queueOne(ctx context.Context, st *Store, c *Compass, gaps []Gap, query string, season, ep int, send, force bool) (QueueAction, bool, error) {
	act := QueueAction{Gap: gaps[0], Query: query, Pack: ep < 0}
	if !force {
		allSent := true
		for _, g := range gaps {
			ok, err := st.AlreadySent(g.SeriesKey, g.Season, g.Episode)
			if err != nil {
				return act, false, err
			}
			if !ok {
				allSent = false
				break
			}
		}
		if allSent && len(gaps) > 0 {
			act.Status = "already"
			return act, false, nil
		}
	}
	names := gaps[0].Names
	if len(names) == 0 {
		names = []string{gaps[0].Series}
	}
	results, err := c.Search(ctx, query)
	if err != nil {
		act.Status = "error"
		act.Err = err.Error()
		return act, false, nil
	}
	rel, ok := PickRelease(results, names, season, ep)
	if !ok {
		act.Status = "missing"
		return act, false, nil
	}
	act.Release = rel
	act.Payload = payloadOf(rel)
	if !send {
		act.Status = "dry-run"
		return act, true, nil
	}
	if err := c.Add(ctx, act.Payload); err != nil {
		act.Status = "error"
		act.Err = err.Error()
		return act, false, nil
	}
	var sent []Sent
	for _, g := range gaps {
		sent = append(sent, Sent{
			SeriesKey: g.SeriesKey, Season: g.Season, Episode: g.Episode, TMDBID: g.TMDBID,
			Query: query, Title: rel.Title, Magnet: rel.Magnet, Torrent: rel.TorrentURL,
		})
	}
	if err := st.MarkSent(sent); err != nil {
		return act, false, err
	}
	act.Status = "sent"
	return act, true, nil
}

// FormatActions writes the queue log. Dry-run lines include the JSON that would be posted.
func FormatActions(w io.Writer, actions []QueueAction) {
	for _, a := range actions {
		label := a.Gap.Series + " " + a.Gap.Code()
		if a.Pack {
			label = a.Gap.Series + " sezon paketi (" + a.Query + ")"
		}
		switch a.Status {
		case "dry-run":
			b, _ := json.Marshal(a.Payload)
			fmt.Fprintf(w, "[deneme] %s\n  arama: %s\n  seçilen: %s\n  POST /api/downloads %s\n", label, a.Query, a.Release.Title, b)
		case "sent":
			fmt.Fprintf(w, "[gönderildi] %s — %s\n", label, a.Release.Title)
		case "already":
			fmt.Fprintf(w, "[zaten gönderildi] %s\n", label)
		case "missing":
			fmt.Fprintf(w, "[bulunamadı] %s — %s\n", label, a.Query)
		case "error":
			fmt.Fprintf(w, "[hata] %s — %s\n", label, a.Err)
		}
	}
}
