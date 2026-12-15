package arsiv

import (
	"context"
	"fmt"
	"sort"
	"time"
)

// Gap is one aired episode that is not in the library.
type Gap struct {
	Series    string   `json:"series"`
	SeriesKey string   `json:"series_key"`
	TMDBID    int      `json:"tmdb_id"`
	Names     []string `json:"names,omitempty"`
	Season    int      `json:"season"`
	Episode   int      `json:"episode"`
	EpName    string   `json:"name"`
	AirDate   string   `json:"air_date"`
}

// Unresolved is a local series TMDb could not be matched to.
type Unresolved struct {
	Series string `json:"series"`
	Reason string `json:"reason"`
}

// MissingResult is the aired-but-absent episode list.
type MissingResult struct {
	Gaps       []Gap
	Unresolved []Unresolved
	Warnings   []string
}

// Missing compares present, non-extra episodes with TMDb season lists.
// Only episodes whose air date is on or before today are counted.
// A file marked extra (a trailer, a featurette) does not satisfy an episode.
func Missing(ctx context.Context, files []File, api TMDB, today time.Time) (MissingResult, error) {
	if today.IsZero() {
		today = time.Now()
	}
	day := today.Format("2006-01-02")
	type show struct {
		name    string
		year    string
		have    map[[2]int]struct{}
		seasons map[int]struct{}
	}
	shows := map[string]*show{}
	for _, f := range files {
		if !f.Present || f.Kind != "episode" || f.SeriesKey == "" {
			continue
		}
		sh := shows[f.SeriesKey]
		if sh == nil {
			sh = &show{name: f.Series, year: f.Year, have: map[[2]int]struct{}{}, seasons: map[int]struct{}{}}
			shows[f.SeriesKey] = sh
		}
		if f.Series != "" && (sh.name == "" || len(f.Series) > len(sh.name)) {
			sh.name = f.Series
		}
		if sh.year == "" {
			sh.year = f.Year
		}
		if f.Extra || f.Season <= 0 || f.Episode <= 0 || f.Episode >= ExtraBase {
			continue
		}
		sh.have[[2]int{f.Season, f.Episode}] = struct{}{}
		sh.seasons[f.Season] = struct{}{}
	}
	var res MissingResult
	if len(shows) == 0 {
		res.Gaps = []Gap{}
		res.Unresolved = []Unresolved{}
		return res, nil
	}
	keys := make([]string, 0, len(shows))
	for k := range shows {
		keys = append(keys, k)
	}
	sort.Strings(keys)
	for _, k := range keys {
		sh := shows[k]
		hit, ok, err := ResolveSeries(ctx, api, sh.name, sh.year)
		if err != nil {
			res.Unresolved = append(res.Unresolved, Unresolved{Series: sh.name, Reason: err.Error()})
			res.Warnings = append(res.Warnings, fmt.Sprintf("%s: %s", sh.name, err.Error()))
			continue
		}
		if !ok || hit.ID == 0 {
			res.Unresolved = append(res.Unresolved, Unresolved{Series: sh.name, Reason: "TMDb eşleşmesi yok"})
			continue
		}
		names := uniqueNonEmpty(sh.name, hit.Name, hit.Original)
		seasons := make([]int, 0, len(sh.seasons))
		for n := range sh.seasons {
			seasons = append(seasons, n)
		}
		sort.Ints(seasons)
		for _, n := range seasons {
			eps, err := api.Season(ctx, hit.ID, n)
			if err != nil {
				res.Warnings = append(res.Warnings, fmt.Sprintf("%s sezon %d: %s", sh.name, n, err.Error()))
				continue
			}
			for _, ep := range eps {
				if ep.N <= 0 || !Aired(ep.Air, day) {
					continue
				}
				if _, ok := sh.have[[2]int{n, ep.N}]; ok {
					continue
				}
				res.Gaps = append(res.Gaps, Gap{
					Series: sh.name, SeriesKey: k, TMDBID: hit.ID, Names: names,
					Season: n, Episode: ep.N, EpName: ep.Name, AirDate: ep.Air,
				})
			}
		}
	}
	if res.Gaps == nil {
		res.Gaps = []Gap{}
	}
	if res.Unresolved == nil {
		res.Unresolved = []Unresolved{}
	}
	sort.Slice(res.Gaps, func(i, j int) bool {
		a, b := res.Gaps[i], res.Gaps[j]
		if a.Series != b.Series {
			return a.Series < b.Series
		}
		if a.Season != b.Season {
			return a.Season < b.Season
		}
		return a.Episode < b.Episode
	})
	return res, nil
}

func uniqueNonEmpty(ss ...string) []string {
	var out []string
	seen := map[string]struct{}{}
	for _, s := range ss {
		if s == "" {
			continue
		}
		if _, ok := seen[s]; ok {
			continue
		}
		seen[s] = struct{}{}
		out = append(out, s)
	}
	return out
}

// Code returns S01E02.
func (g Gap) Code() string {
	return fmt.Sprintf("S%02dE%02d", g.Season, g.Episode)
}
