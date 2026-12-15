package arsiv

import (
	"math"
	"sort"
)

// Copy is one file inside a duplicate group.
type Copy struct {
	Path       string   `json:"path"`
	Size       int64    `json:"size"`
	Duration   float64  `json:"duration_sec"`
	Width      int      `json:"width"`
	Height     int      `json:"height"`
	Resolution string   `json:"resolution"`
	Codec      string   `json:"video_codec"`
	AudioLangs []string `json:"audio_langs"`
	SubLangs   []string `json:"sub_langs"`
	Score      int      `json:"score"`
	Best       bool     `json:"best"`
}

// DupeGroup is the same movie or episode stored more than once.
type DupeGroup struct {
	Kind            string `json:"kind"`
	Series          string `json:"series,omitempty"`
	Season          int    `json:"season,omitempty"`
	Episode         int    `json:"episode,omitempty"`
	Title           string `json:"title,omitempty"`
	Year            string `json:"year,omitempty"`
	DurationSimilar bool   `json:"duration_similar"`
	Copies          []Copy `json:"copies"`
}

// Duplicates groups present files by parsed identity. A group is reported when
// two or more files share that identity. duration_similar is true when every
// pair of known durations is within 3 percent (or 3 seconds). Resolution, then
// codec, then Turkish subtitles decide which copy is better.
func Duplicates(files []File) []DupeGroup {
	type acc struct {
		kind, series, title, year string
		season, episode           int
		files                     []File
	}
	groups := map[string]*acc{}
	for _, f := range files {
		if !f.Present {
			continue
		}
		key, ok := identityKey(f)
		if !ok {
			continue
		}
		g := groups[key]
		if g == nil {
			g = &acc{kind: f.Kind, series: f.Series, title: f.Title, year: f.Year, season: f.Season, episode: f.Episode}
			groups[key] = g
		}
		g.files = append(g.files, f)
	}
	var out []DupeGroup
	for _, g := range groups {
		if len(g.files) < 2 {
			continue
		}
		copies := make([]Copy, len(g.files))
		best := 0
		for i, f := range g.files {
			copies[i] = Copy{
				Path: f.Path, Size: f.Size, Duration: f.Duration, Width: f.Width, Height: f.Height,
				Resolution: f.Resolution(), Codec: f.Codec,
				AudioLangs: nonNil(f.AudioLangs), SubLangs: nonNil(f.SubLangs), Score: copyScore(f),
			}
			if copies[i].Score > copies[best].Score {
				best = i
			}
		}
		copies[best].Best = true
		sort.SliceStable(copies, func(i, j int) bool { return copies[i].Score > copies[j].Score })
		out = append(out, DupeGroup{
			Kind: g.kind, Series: g.series, Season: g.season, Episode: g.episode,
			Title: g.title, Year: g.year, DurationSimilar: durationsSimilar(g.files), Copies: copies,
		})
	}
	sort.Slice(out, func(i, j int) bool {
		if out[i].Kind != out[j].Kind {
			return out[i].Kind < out[j].Kind
		}
		if out[i].Series != out[j].Series {
			return out[i].Series < out[j].Series
		}
		if out[i].Title != out[j].Title {
			return out[i].Title < out[j].Title
		}
		if out[i].Season != out[j].Season {
			return out[i].Season < out[j].Season
		}
		return out[i].Episode < out[j].Episode
	})
	if out == nil {
		out = []DupeGroup{}
	}
	return out
}

func identityKey(f File) (string, bool) {
	if f.Kind == "movie" {
		if f.Title == "" {
			return "", false
		}
		return "m\x00" + Fold(f.Title) + "\x00" + f.Year, true
	}
	if f.Kind != "episode" || f.SeriesKey == "" || f.Episode <= 0 {
		return "", false
	}
	return "e\x00" + f.SeriesKey + "\x00" + itoa(f.Season) + "\x00" + itoa(f.Episode), true
}

func itoa(n int) string {
	if n == 0 {
		return "0"
	}
	neg := n < 0
	if neg {
		n = -n
	}
	var b [16]byte
	i := len(b)
	for n > 0 {
		i--
		b[i] = byte('0' + n%10)
		n /= 10
	}
	if neg {
		i--
		b[i] = '-'
	}
	return string(b[i:])
}

// copyScore ranks a copy. Pixel count dominates, then codec, then a Turkish subtitle.
func copyScore(f File) int {
	s := f.Width * f.Height / 1000
	switch f.Codec {
	case "av1":
		s += 50
	case "hevc", "h265":
		s += 40
	case "h264":
		s += 30
	case "vp9":
		s += 25
	default:
		if f.Codec != "" {
			s += 5
		}
	}
	if HasLang(f.SubLangs, "tr") {
		s += 20
	}
	s += len(f.SubLangs) * 3
	if f.Duration > 0 {
		s += int(f.Duration) / 60
	}
	return s
}

func durationsSimilar(files []File) bool {
	var known []float64
	for _, f := range files {
		if f.Duration > 1 {
			known = append(known, f.Duration)
		}
	}
	if len(known) < 2 {
		return true
	}
	for i := 0; i < len(known); i++ {
		for j := i + 1; j < len(known); j++ {
			d := math.Abs(known[i] - known[j])
			m := math.Max(known[i], known[j])
			if d > 3 && d/m > 0.03 {
				return false
			}
		}
	}
	return true
}

// MissingSubs lists files with no subtitle, or none in lang when lang is set.
func MissingSubs(files []File, lang string) []File {
	var out []File
	for _, f := range files {
		if !f.Present {
			continue
		}
		if lang == "" {
			if len(f.SubLangs) == 0 {
				out = append(out, f)
			}
			continue
		}
		if !HasLang(f.SubLangs, lang) {
			out = append(out, f)
		}
	}
	sort.Slice(out, func(i, j int) bool { return out[i].Path < out[j].Path })
	return out
}
