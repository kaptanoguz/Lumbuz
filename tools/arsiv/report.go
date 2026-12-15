package arsiv

import (
	"encoding/json"
	"fmt"
	"io"
	"sort"
	"strings"
	"time"
)

// Schema is the stable name of the report document. New fields may be added;
// the fields below keep their names and JSON types for this value.
const Schema = "lumbuz.arsiv.report.v1"

// Report is the archive-health document a future Lumbuz tab can read.
type Report struct {
	Schema           string       `json:"schema"`
	GeneratedAt      string       `json:"generated_at"`
	Counts           Counts       `json:"counts"`
	Breakdown        Breakdown    `json:"breakdown"`
	Missing          []Gap        `json:"missing"`
	MissingBySeries  []SeriesMiss `json:"missing_by_series"`
	Duplicates       []DupeGroup  `json:"duplicates"`
	NoSubs           []NoSub      `json:"no_subs"`
	UnresolvedSeries []Unresolved `json:"unresolved_series"`
	Warnings         []string     `json:"warnings"`
	Roots            []RootStatus `json:"roots,omitempty"`
}

// Counts are the headline numbers.
type Counts struct {
	Files           int `json:"files"`
	Movies          int `json:"movies"`
	Episodes        int `json:"episodes"`
	Series          int `json:"series"`
	MissingEpisodes int `json:"missing_episodes"`
	DuplicateGroups int `json:"duplicate_groups"`
	DuplicateFiles  int `json:"duplicate_files"`
	NoSubs          int `json:"no_subs"`
	ProbeErrors     int `json:"probe_errors"`
}

// Breakdown is the codec and resolution tally of present files.
type Breakdown struct {
	Resolution map[string]int `json:"resolution"`
	VideoCodec map[string]int `json:"video_codec"`
}

// SeriesMiss is the missing-episode list for one series.
type SeriesMiss struct {
	Series   string   `json:"series"`
	TMDBID   int      `json:"tmdb_id"`
	Count    int      `json:"count"`
	Episodes []string `json:"episodes"`
}

// NoSub is a file that failed the subtitle filter.
type NoSub struct {
	Path        string   `json:"path"`
	Kind        string   `json:"kind"`
	Series      string   `json:"series,omitempty"`
	Season      int      `json:"season,omitempty"`
	Episode     int      `json:"episode,omitempty"`
	Title       string   `json:"title,omitempty"`
	Year        string   `json:"year,omitempty"`
	SubLangs    []string `json:"sub_langs"`
	MissingLang string   `json:"missing_lang,omitempty"`
}

// BuildReport assembles the document from an already-scanned library.
func BuildReport(files []File, missing MissingResult, lang string, roots []RootStatus, now time.Time) Report {
	if now.IsZero() {
		now = time.Now().UTC()
	}
	dupes := Duplicates(files)
	nosubs := MissingSubs(files, lang)
	rep := Report{
		Schema:           Schema,
		GeneratedAt:      now.UTC().Format(time.RFC3339),
		Duplicates:       dupes,
		Missing:          missing.Gaps,
		UnresolvedSeries: missing.Unresolved,
		Warnings:         append([]string{}, missing.Warnings...),
		Roots:            roots,
		Breakdown: Breakdown{
			Resolution: map[string]int{"2160p": 0, "1080p": 0, "720p": 0, "480p": 0, "other": 0, "unknown": 0},
			VideoCodec: map[string]int{},
		},
	}
	series := map[string]struct{}{}
	for _, f := range files {
		if !f.Present {
			continue
		}
		rep.Counts.Files++
		switch f.Kind {
		case "movie":
			rep.Counts.Movies++
		case "episode":
			rep.Counts.Episodes++
			if f.SeriesKey != "" {
				series[f.SeriesKey] = struct{}{}
			}
		}
		if !f.ProbeOK {
			rep.Counts.ProbeErrors++
		}
		rep.Breakdown.Resolution[f.Resolution()]++
		codec := f.Codec
		if codec == "" {
			codec = "unknown"
		}
		rep.Breakdown.VideoCodec[codec]++
	}
	rep.Counts.Series = len(series)
	rep.Counts.MissingEpisodes = len(missing.Gaps)
	rep.Counts.DuplicateGroups = len(dupes)
	for _, g := range dupes {
		rep.Counts.DuplicateFiles += len(g.Copies)
	}
	rep.Counts.NoSubs = len(nosubs)
	rep.NoSubs = make([]NoSub, 0, len(nosubs))
	for _, f := range nosubs {
		rep.NoSubs = append(rep.NoSubs, NoSub{
			Path: f.Path, Kind: f.Kind, Series: f.Series, Season: f.Season, Episode: f.Episode,
			Title: f.Title, Year: f.Year, SubLangs: nonNil(f.SubLangs), MissingLang: lang,
		})
	}
	by := map[string]*SeriesMiss{}
	var order []string
	for _, g := range missing.Gaps {
		sm := by[g.SeriesKey]
		if sm == nil {
			sm = &SeriesMiss{Series: g.Series, TMDBID: g.TMDBID}
			by[g.SeriesKey] = sm
			order = append(order, g.SeriesKey)
		}
		sm.Count++
		sm.Episodes = append(sm.Episodes, g.Code())
	}
	rep.MissingBySeries = make([]SeriesMiss, 0, len(order))
	for _, k := range order {
		rep.MissingBySeries = append(rep.MissingBySeries, *by[k])
	}
	sort.Slice(rep.MissingBySeries, func(i, j int) bool {
		return rep.MissingBySeries[i].Series < rep.MissingBySeries[j].Series
	})
	if rep.Missing == nil {
		rep.Missing = []Gap{}
	}
	if rep.UnresolvedSeries == nil {
		rep.UnresolvedSeries = []Unresolved{}
	}
	if rep.Warnings == nil {
		rep.Warnings = []string{}
	}
	return rep
}

// WriteJSON writes the report with a stable key order from the struct tags.
func WriteJSON(w io.Writer, rep Report) error {
	enc := json.NewEncoder(w)
	enc.SetIndent("", "  ")
	enc.SetEscapeHTML(false)
	return enc.Encode(rep)
}

// WriteText writes the human summary.
func WriteText(w io.Writer, rep Report) {
	fmt.Fprintf(w, "Arşiv sağlığı\n")
	fmt.Fprintf(w, "  dosya %d   film %d   bölüm %d   dizi %d\n", rep.Counts.Files, rep.Counts.Movies, rep.Counts.Episodes, rep.Counts.Series)
	fmt.Fprintf(w, "  eksik bölüm %d   kopya grubu %d   altyazısız %d   inceleme hatası %d\n",
		rep.Counts.MissingEpisodes, rep.Counts.DuplicateGroups, rep.Counts.NoSubs, rep.Counts.ProbeErrors)
	if len(rep.Breakdown.Resolution) > 0 {
		fmt.Fprintf(w, "  çözünürlük: %s\n", joinCounts(rep.Breakdown.Resolution))
		fmt.Fprintf(w, "  kodek: %s\n", joinCounts(rep.Breakdown.VideoCodec))
	}
	if len(rep.MissingBySeries) > 0 {
		fmt.Fprintf(w, "\nEksik bölümler\n")
		for _, s := range rep.MissingBySeries {
			fmt.Fprintf(w, "  %s (%d): %s\n", s.Series, s.Count, strings.Join(s.Episodes, ", "))
		}
	}
	if len(rep.UnresolvedSeries) > 0 {
		fmt.Fprintf(w, "\nTMDb eşleşmedi\n")
		for _, u := range rep.UnresolvedSeries {
			fmt.Fprintf(w, "  %s — %s\n", u.Series, u.Reason)
		}
	}
	if len(rep.Duplicates) > 0 {
		fmt.Fprintf(w, "\nKopyalar\n")
		for _, g := range rep.Duplicates {
			label := g.Title
			if g.Kind == "episode" {
				label = fmt.Sprintf("%s S%02dE%02d", g.Series, g.Season, g.Episode)
			} else if g.Year != "" {
				label = g.Title + " (" + g.Year + ")"
			}
			sim := ""
			if !g.DurationSimilar {
				sim = " (süreler farklı)"
			}
			fmt.Fprintf(w, "  %s%s\n", label, sim)
			for _, c := range g.Copies {
				mark := " "
				if c.Best {
					mark = "*"
				}
				fmt.Fprintf(w, "   %s %s %s %s  %s\n", mark, c.Resolution, c.Codec, strings.Join(c.SubLangs, ","), c.Path)
			}
		}
	}
	if len(rep.NoSubs) > 0 {
		fmt.Fprintf(w, "\nAltyazı yok")
		if rep.NoSubs[0].MissingLang != "" {
			fmt.Fprintf(w, " (%s)", rep.NoSubs[0].MissingLang)
		}
		fmt.Fprintln(w)
		limit := len(rep.NoSubs)
		if limit > 40 {
			limit = 40
		}
		for _, n := range rep.NoSubs[:limit] {
			fmt.Fprintf(w, "  %s\n", n.Path)
		}
		if len(rep.NoSubs) > limit {
			fmt.Fprintf(w, "  … %d tane daha (--json tam listesi verir)\n", len(rep.NoSubs)-limit)
		}
	}
	if len(rep.Warnings) > 0 {
		fmt.Fprintf(w, "\nUyarılar\n")
		for _, wmsg := range rep.Warnings {
			fmt.Fprintf(w, "  %s\n", wmsg)
		}
	}
}

func joinCounts(m map[string]int) string {
	keys := make([]string, 0, len(m))
	for k, n := range m {
		if n > 0 {
			keys = append(keys, k)
		}
	}
	sort.Strings(keys)
	parts := make([]string, 0, len(keys))
	for _, k := range keys {
		parts = append(parts, fmt.Sprintf("%s %d", k, m[k]))
	}
	if len(parts) == 0 {
		return "—"
	}
	return strings.Join(parts, ", ")
}
