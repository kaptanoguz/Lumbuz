// Filename parsing ported from homeflix/names.py. Regex order and the defaults
// (season 1, episode 1 when nothing matches) follow that module, including
// quirks such as "Sezon.4.Bolum.2" reading the episode as 4.
package arsiv

import (
	"path/filepath"
	"regexp"
	"strings"
	"unicode"
	"unicode/utf8"

	"golang.org/x/text/unicode/norm"
)

// ExtraBase is where extras without an SxxEyy number are numbered, matching names.EXTRA_BASE.
const ExtraBase = 1000

var (
	vtsRe = regexp.MustCompile(`(?i)^VTS_(\d+)_(\d+)\.VOB$`)

	extrasDirRe  = regexp.MustCompile(`(?i)^(specials?|extras?|featurettes?|behind[ ._-]?the[ ._-]?scenes|deleted[ ._-]?scenes|interviews?|scenes|shorts|trailers?|bonus|other|ekstra(lar)?|özel(ler)?|kamera[ ._-]?arkası)$`)
	extrasFileRe = regexp.MustCompile(`(?i)-(featurette|behindthescenes|deleted|interview|trailer|short|scene|other|extra)\.\w+$`)

	sxxEyyRe    = regexp.MustCompile(`(?i)[Ss](\d+)\s*[Ee][Pp]?\s*(\d+)`)
	xRe         = regexp.MustCompile(`(?i)\b(\d{1,2})[xX](\d{1,3})\b`)
	sezonPairRe = regexp.MustCompile(`(?i)(\d+)\s*\.?\s*sezon\s*\.?\s*(\d+)`)
	epBeforeRe  = regexp.MustCompile(`(?i)(\d+)\s*\.?\s*(?:b[oö]l[uü]m|b[oö]lm|blm|bö)`)
	epAfterRe   = regexp.MustCompile(`(?i)(?:b[oö]l[uü]m|b[oö]lm|blm|bö)\s*\.?\s*(\d+)`)
	episodeRe   = regexp.MustCompile(`(?i)episode\s*(\d+)`)
	eDigitsRe   = regexp.MustCompile(`[Ee](\d+)`)
	dottedEpRe  = regexp.MustCompile(`\b(\d{1,2})\.([0-9]{2})\b`)
	bareEpRe    = regexp.MustCompile(`^(\d{1,3})\.\w+$`)

	folderSezonRe  = regexp.MustCompile(`(?i)(\d+)\s*\.?\s*sezon`)
	folderSezon2Re = regexp.MustCompile(`(?i)sezon\s*(\d+)`)
	folderSeasonRe = regexp.MustCompile(`(?i)season\s*(\d+)`)
	folderNSRe     = regexp.MustCompile(`(?i)^(\d+)S$`)

	// [iİı] because Go's (?i) does not fold Turkish İ/ı onto i.
	titleJunkWord  = regexp.MustCompile(`(?i)(?:film[iİı]zle\w*|[iİı]zle|full\s*hd|hd\s*film|t[üu]rk[çc]e|dublaj|altyaz[ıiİ]l?[ıiİ]?|1080p|720p|480p|bluray|web-?dl|dvdrip|brrip|webrip|xvid|divx|dvdscr|trdub|x26[45]|set\s*film|fullhdfilm\w*|hdfilm\w*|dizipal\w*|dizimag|diziyo)`)
	qualityRe      = regexp.MustCompile(`(?i)\b(1080p|720p|480p|BluRay|WEB-DL|DVDRip|x264|x265|AAC|DTS|HDR|BrRip|WEBRip)\b`)
	yearDelimRe    = regexp.MustCompile(`[\(\[\.\s](19\d{2}|20\d{2})[\)\]\.\s]`)
	yearWordRe     = regexp.MustCompile(`\b(19\d{2}|20\d{2})\b`)
	trailingFilmRe = regexp.MustCompile(`(?i)\s+(Full|film|filmi)$`)

	seriesYearCutRe   = regexp.MustCompile(`[\(\[\.\s](19\d{2}|20\d{2})[\)\]\.\s].*`)
	seriesSezonCutRe  = regexp.MustCompile(`(?i)\s*\d+\.?\s*sezon.*`)
	seriesSeasonCutRe = regexp.MustCompile(`(?i)\s*Season\s*\d+.*`)

	seriesIndicatorRe = regexp.MustCompile(`(?i)([Ss]\d+\s*[Ee][Pp]?\s*\d+|\b\d{1,2}[xX]\d{1,3}\b|\b\d+\s*\.?\s*(?:sezon|season)\b|\b(?:sezon|season)\s*\.?\s*\d+\b|\bS\d{2}\b|\b\d+\s*\.?\s*sezon\s*.*?b[oö]l[uü]m\s*\d+)`)

	searchJunk = []*regexp.Regexp{
		regexp.MustCompile(`(?i)film\s*[iİı]zle.*`),
		regexp.MustCompile(`(?i)türkçe\s*dublaj.*`),
		regexp.MustCompile(`(?i)türkçe\s*altyazı.*`),
		regexp.MustCompile(`(?i)turkce\s*dublaj.*`),
		regexp.MustCompile(`(?i)full\s*hd.*`),
		regexp.MustCompile(`(?i)hd\s*film.*`),
		regexp.MustCompile(`(?i)diziyo.*`),
		regexp.MustCompile(`(?i)dizimag.*`),
		regexp.MustCompile(`(?i)1080p.*`),
		regexp.MustCompile(`(?i)720p.*`),
		regexp.MustCompile(`(?i)bluray.*`),
		regexp.MustCompile(`(?i)web-dl.*`),
		regexp.MustCompile(`(?i)dvdrip.*`),
		regexp.MustCompile(`(?i)x264.*`),
		regexp.MustCompile(`(?i)x265.*`),
		regexp.MustCompile(`(?i)set\s*film.*`),
		regexp.MustCompile(`(?i)(?:^|[^0-9A-Za-z_])[iİı]zle(?:[^0-9A-Za-z_]|$).*`),
		regexp.MustCompile(`(?i)\bfilm[iİı]?$`),
	}
	splitCandRe = regexp.MustCompile(`[-–():]`)
)

// SplitRel splits a library-relative path on / or \.
func SplitRel(rel string) []string {
	return strings.FieldsFunc(rel, func(r rune) bool { return r == '/' || r == '\\' })
}

// IsExtra reports folders and Plex/Jellyfin suffixes that hold extras rather than episodes.
func IsExtra(rel string) bool {
	parts := SplitRel(rel)
	if len(parts) == 0 {
		return false
	}
	if extrasFileRe.MatchString(parts[len(parts)-1]) {
		return true
	}
	if len(parts) < 3 {
		return false
	}
	for _, p := range parts[1 : len(parts)-1] {
		if extrasDirRe.MatchString(strings.TrimSpace(p)) {
			return true
		}
	}
	return false
}

// ParseSeasonEpisode returns the season and episode of a file under the series folder.
// Specials and extras are season 0: an explicit SxxEyy keeps its number, other extras are 0,0.
// When nothing matches, the season and episode default to 1, as in names.py.
func ParseSeasonEpisode(rel string) (int, int) {
	parts := SplitRel(rel)
	if len(parts) == 0 {
		return 1, 1
	}
	filename := parts[len(parts)-1]
	if IsExtra(rel) {
		if m := sxxEyyRe.FindStringSubmatch(filename); m != nil {
			return atoi(m[1]), atoi(m[2])
		}
		return 0, 0
	}
	var season *int
	for _, part := range parts[:len(parts)-1] {
		if n, ok := folderSeason(part); ok {
			season = &n
			break
		}
	}
	if m := sxxEyyRe.FindStringSubmatch(filename); m != nil {
		return atoi(m[1]), atoi(m[2])
	}
	if m := xRe.FindStringSubmatch(filename); m != nil {
		return atoi(m[1]), atoi(m[2])
	}
	if m := sezonPairRe.FindStringSubmatch(filename); m != nil {
		return atoi(m[1]), atoi(m[2])
	}
	if s, e, ok := episodeFromFile(filename, season); ok {
		return s, e
	}
	return orSeason(season), 1
}

func folderSeason(part string) (int, bool) {
	for _, re := range []*regexp.Regexp{folderSezonRe, folderSezon2Re, folderSeasonRe, folderNSRe} {
		if m := re.FindStringSubmatch(part); m != nil {
			return atoi(m[1]), true
		}
	}
	return 0, false
}

func orSeason(s *int) int {
	if s == nil {
		return 1
	}
	return *s
}

func episodeFromFile(filename string, season *int) (int, int, bool) {
	if n, ok := matchEpisodeWordBefore(filename); ok {
		return orSeason(season), n, true
	}
	if n, ok := matchEpisodeWordAfter(filename); ok {
		return orSeason(season), n, true
	}
	if m := episodeRe.FindStringSubmatch(filename); m != nil {
		return orSeason(season), atoi(m[1]), true
	}
	if m := eDigitsRe.FindStringSubmatch(filename); m != nil {
		return orSeason(season), atoi(m[1]), true
	}
	if m := dottedEpRe.FindStringSubmatch(filename); m != nil {
		return atoi(m[1]), atoi(m[2]), true
	}
	if m := bareEpRe.FindStringSubmatch(filename); m != nil {
		return orSeason(season), atoi(m[1]), true
	}
	return 0, 0, false
}

// matchEpisodeWordBefore is "5. Bölüm", rejected when the word continues
// ("Bölümler"), matching names.py's negative lookahead.
func matchEpisodeWordBefore(s string) (int, bool) {
	rest := s
	for {
		loc := epBeforeRe.FindStringSubmatchIndex(rest)
		if loc == nil {
			return 0, false
		}
		if !followedByTRLetter(rest, loc[1]) {
			return atoi(rest[loc[2]:loc[3]]), true
		}
		_, w := utf8.DecodeRuneInString(rest[loc[0]:])
		if w < 1 {
			w = 1
		}
		if loc[0]+w >= len(rest) {
			return 0, false
		}
		rest = rest[loc[0]+w:]
	}
}

// matchEpisodeWordAfter is "Bölüm 12", and the word must start on a boundary.
func matchEpisodeWordAfter(s string) (int, bool) {
	for _, loc := range epAfterRe.FindAllStringSubmatchIndex(s, -1) {
		if loc[0] > 0 && wordRune(prevRune(s, loc[0])) && wordRune(runeAt(s, loc[0])) {
			continue
		}
		return atoi(s[loc[2]:loc[3]]), true
	}
	return 0, false
}

func followedByTRLetter(s string, i int) bool {
	if i >= len(s) {
		return false
	}
	r, _ := utf8.DecodeRuneInString(s[i:])
	r = unicode.ToLower(r)
	if r >= 'a' && r <= 'z' {
		return true
	}
	switch r {
	case 'ç', 'ğ', 'ı', 'ö', 'ş', 'ü':
		return true
	default:
		return false
	}
}

func runeAt(s string, i int) rune {
	r, _ := utf8.DecodeRuneInString(s[i:])
	return r
}

func prevRune(s string, i int) rune {
	r, _ := utf8.DecodeLastRuneInString(s[:i])
	return r
}

func wordRune(r rune) bool {
	return unicode.IsLetter(r) || unicode.IsDigit(r) || r == '_'
}

// LooksLikeSeries reports a movie-folder path that is really a series, using
// library.py's SERIES_INDICATOR_RE.
func LooksLikeSeries(path string) bool {
	return seriesIndicatorRe.MatchString(path)
}

// stripTitleJunk removes the same suffix names.TITLE_JUNK does. RE2 has no
// Unicode \b, so the boundary is checked on the runes around the match.
func stripTitleJunk(name string) string {
	for _, loc := range titleJunkWord.FindAllStringIndex(name, -1) {
		if loc[0] > 0 && wordRune(prevRune(name, loc[0])) {
			continue
		}
		if loc[1] < len(name) && wordRune(runeAt(name, loc[1])) {
			continue
		}
		start := loc[0]
		for start > 0 {
			r := prevRune(name, start)
			if r == ' ' || r == ',' || r == '(' || r == '[' || r == '-' {
				start -= utf8.RuneLen(r)
				continue
			}
			break
		}
		return name[:start]
	}
	return name
}

// CleanSeriesName strips a year and a trailing season from a folder name.
func CleanSeriesName(folder string) string {
	name := seriesYearCutRe.ReplaceAllString(folder, "")
	name = seriesSezonCutRe.ReplaceAllString(name, "")
	name = seriesSeasonCutRe.ReplaceAllString(name, "")
	name = strings.TrimSpace(name)
	if name == "" {
		return folder
	}
	return name
}

// SeriesYear is the year embedded in a series folder name, or "".
func SeriesYear(folder string) string {
	if m := yearDelimRe.FindStringSubmatch(folder); m != nil {
		return m[1]
	}
	if m := yearWordRe.FindStringSubmatch(folder); m != nil {
		return m[1]
	}
	return ""
}

// CleanDisplayTitle strips release junk the way names.clean_display_title does.
func CleanDisplayTitle(name string) string {
	cleaned := stripTitleJunk(name)
	cleaned = strings.Join(strings.Fields(cleaned), " ")
	cleaned = strings.Trim(cleaned, " ,-–._")
	cleaned = trailingFilmRe.ReplaceAllString(cleaned, "")
	if utf8.RuneCountInString(cleaned) >= 2 {
		return cleaned
	}
	return strings.TrimSpace(name)
}

// SmartTitle returns the display title and year for a movie path.
func SmartTitle(path string) (string, string) {
	filename := filepath.Base(path)
	name := strings.TrimSuffix(filename, filepath.Ext(filename))
	if vtsRe.MatchString(filename) {
		name = filepath.Base(filepath.Dir(path))
	}
	year := ""
	if loc := yearDelimRe.FindStringSubmatchIndex(name); loc != nil {
		year = name[loc[2]:loc[3]]
		name = name[:loc[0]]
	}
	name = strings.NewReplacer(".", " ", "-", " ", "_", " ").Replace(name)
	name = qualityRe.ReplaceAllString(name, "")
	name = CleanDisplayTitle(strings.Join(strings.Fields(name), " "))
	if year == "" {
		parent := filepath.Base(filepath.Dir(path))
		if m := yearWordRe.FindStringSubmatch(parent); m != nil {
			year = m[1]
		}
	}
	return name, year
}

// SearchCandidates returns TMDb query strings, ported from names.search_candidates.
func SearchCandidates(title string) []string {
	cleaned := title
	for _, j := range searchJunk {
		cleaned = j.ReplaceAllString(cleaned, "")
	}
	var cands []string
	add := func(c string) {
		c = strings.NewReplacer(".", " ", "-", " ", "_", " ").Replace(c)
		c = strings.Join(strings.Fields(c), " ")
		c = strings.Trim(c, " ,:")
		c = strings.TrimSpace(yearWordRe.ReplaceAllString(c, ""))
		if c == "" || utf8.RuneCountInString(c) <= 1 {
			return
		}
		for _, e := range cands {
			if e == c {
				return
			}
		}
		cands = append(cands, c)
	}
	add(cleaned)
	for _, p := range splitCandRe.Split(cleaned, -1) {
		add(p)
	}
	snapshot := append([]string(nil), cands...)
	for _, p := range snapshot {
		w := strings.Fields(p)
		if len(w) >= 4 {
			half := len(w) / 2
			add(strings.Join(w[:half], " "))
			add(strings.Join(w[half:], " "))
			add(strings.Join(w[len(w)-3:], " "))
		}
	}
	if len(cands) == 0 {
		return []string{title}
	}
	if len(cands) > 8 {
		return cands[:8]
	}
	return cands
}

// Fold folds Turkish text the way names.fold does: ı/İ become i, then accents drop.
func Fold(text string) string {
	text = strings.ReplaceAll(text, "ı", "i")
	text = strings.ReplaceAll(text, "İ", "i")
	text = norm.NFKD.String(text)
	var b strings.Builder
	b.Grow(len(text))
	for _, r := range text {
		if unicode.Is(unicode.Mn, r) {
			continue
		}
		b.WriteRune(unicode.ToLower(r))
	}
	return b.String()
}

// VOBParts returns the ordered VTS parts of a DVD title when path is VTS_N_1.VOB.
func VOBParts(path string, names []string) []string {
	base := filepath.Base(path)
	m := vtsRe.FindStringSubmatch(base)
	if m == nil || m[2] != "1" {
		return nil
	}
	type pair struct {
		n    int
		name string
	}
	var found []pair
	for _, f := range names {
		pm := vtsRe.FindStringSubmatch(f)
		if pm == nil || pm[1] != m[1] {
			continue
		}
		n := atoi(pm[2])
		if n >= 1 {
			found = append(found, pair{n, f})
		}
	}
	for i := 1; i < len(found); i++ {
		j := i
		for j > 0 && found[j-1].n > found[j].n {
			found[j-1], found[j] = found[j], found[j-1]
			j--
		}
	}
	dir := filepath.Dir(path)
	parts := make([]string, 0, len(found))
	for _, p := range found {
		parts = append(parts, filepath.Join(dir, p.name))
	}
	return parts
}

// SkipVideo reports files Lumbuz's movie scan ignores: AppleDouble, VIDEO_TS.VOB,
// and DVD parts other than VTS_N_1.VOB.
func SkipVideo(name string) bool {
	if strings.HasPrefix(name, "._") {
		return true
	}
	if strings.EqualFold(name, "VIDEO_TS.VOB") {
		return true
	}
	if m := vtsRe.FindStringSubmatch(name); m != nil && m[2] != "1" {
		return true
	}
	return false
}

func atoi(s string) int {
	n := 0
	for _, r := range s {
		if r < '0' || r > '9' {
			break
		}
		n = n*10 + int(r-'0')
	}
	return n
}

// Identity is the parsed movie or episode a file belongs to.
type Identity struct {
	Kind      string // movie | episode
	Extra     bool
	Series    string
	SeriesKey string
	Season    int
	Episode   int
	Title     string
	Year      string
}

// Identify classifies a file. Series roots are always episodes. Movie roots are
// episodes only when the path matches Lumbuz's series indicator; nothing is moved.
func Identify(rootKind, rel, abs string) Identity {
	rel = filepath.ToSlash(rel)
	episode := rootKind == "series" || LooksLikeSeries(rel) || LooksLikeSeries(filepath.Base(abs))
	if !episode {
		title, year := SmartTitle(abs)
		return Identity{Kind: "movie", Title: title, Year: year}
	}
	parts := SplitRel(rel)
	folder := ""
	if len(parts) > 0 {
		folder = parts[0]
	}
	series := CleanSeriesName(folder)
	s, e := ParseSeasonEpisode(rel)
	return Identity{
		Kind: "episode", Extra: IsExtra(rel), Series: series, SeriesKey: Fold(series),
		Season: s, Episode: e, Title: series, Year: SeriesYear(folder),
	}
}
