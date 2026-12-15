package arsiv

import (
	"os"
	"path/filepath"
	"strings"
)

// SubExts are sidecar subtitle suffixes. .ssa is included with .ass, matching Lumbuz.
var SubExts = map[string]struct{}{
	".srt": {}, ".ass": {}, ".ssa": {}, ".vtt": {},
}

var videoExts = map[string]struct{}{
	".mp4": {}, ".mkv": {}, ".avi": {}, ".mov": {}, ".wmv": {}, ".flv": {},
	".webm": {}, ".m4v": {}, ".ts": {}, ".vob": {}, ".divx": {}, ".mpg": {},
	".mpeg": {}, ".m2ts": {}, ".3gp": {}, ".ogv": {},
}

func isVideo(name string) bool {
	_, ok := videoExts[strings.ToLower(filepath.Ext(name))]
	return ok
}

func isSub(name string) bool {
	_, ok := SubExts[strings.ToLower(filepath.Ext(name))]
	return ok && !strings.HasPrefix(name, "._")
}

// SidecarLangs lists subtitle languages sitting next to a video, using the same
// filename rules as subtitles.local_subtitles. "und" means a subtitle whose name
// does not say which language it is.
func SidecarLangs(video string, dirNames []string) []string {
	base := strings.ToLower(strings.TrimSuffix(filepath.Base(video), filepath.Ext(video)))
	videos := 0
	var subs []string
	for _, n := range dirNames {
		if isVideo(n) && !strings.HasPrefix(n, "._") {
			videos++
		}
		if isSub(n) {
			subs = append(subs, n)
		}
	}
	var matched []string
	direct := false
	for _, n := range subs {
		if strings.HasPrefix(strings.ToLower(n), base) {
			matched = append(matched, n)
			direct = true
		}
	}
	if !direct && (videos <= 1 || len(VOBParts(video, dirNames)) > 0) {
		matched = subs
	}
	langs := langsFromNames(base, matched)

	// A Subs/ folder is used when this is the only video in the folder.
	if videos <= 1 {
		dir := filepath.Dir(video)
		for _, sub := range []string{"Subs", "subs", "Subtitles", "subtitles"} {
			names, err := readNames(filepath.Join(dir, sub))
			if err != nil {
				continue
			}
			var extra []string
			for _, n := range names {
				if isSub(n) {
					extra = append(extra, n)
				}
			}
			langs = append(langs, langsFromNames(base, extra)...)
		}
	}
	return dedupe(langs)
}

func readNames(dir string) ([]string, error) {
	entries, err := os.ReadDir(dir)
	if err != nil {
		return nil, err
	}
	var names []string
	for _, e := range entries {
		names = append(names, e.Name())
	}
	return names, nil
}

func langsFromNames(base string, names []string) []string {
	var langs []string
	for _, n := range names {
		stem := strings.ToLower(strings.TrimSuffix(n, filepath.Ext(n)))
		rest := stem
		if strings.HasPrefix(stem, base) {
			rest = strings.Trim(stem[len(base):], "._- ")
		} else {
			rest = strings.Trim(stem, "._- ")
		}
		langs = append(langs, langFromRest(rest))
	}
	return langs
}

func langFromRest(rest string) string {
	rest = strings.ToLower(strings.Trim(rest, "._- "))
	if rest == "" {
		return "und"
	}
	parts := strings.FieldsFunc(rest, func(r rune) bool {
		return r == '.' || r == '-' || r == '_' || r == ' '
	})
	for i := len(parts) - 1; i >= 0; i-- {
		if n := NormLang(parts[i]); n != "" {
			return n
		}
	}
	return "und"
}

// MergeLangs appends sidecar languages onto embedded ones.
func MergeLangs(embedded, sidecar []string) []string {
	return dedupe(append(append([]string{}, embedded...), sidecar...))
}
