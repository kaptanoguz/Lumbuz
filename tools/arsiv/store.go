package arsiv

import (
	"database/sql"
	"encoding/json"
	"net/url"
	"os"
	"path/filepath"
	"strings"
	"time"

	_ "modernc.org/sqlite"
)

// Store is the tool's only writable location.
type Store struct {
	DB *sql.DB
}

func Open(path string) (*Store, error) {
	if err := os.MkdirAll(filepath.Dir(path), 0o755); err != nil {
		return nil, err
	}
	u := url.URL{Scheme: "file", Path: filepath.ToSlash(path)}
	u.RawQuery = "_pragma=busy_timeout(5000)&_pragma=journal_mode(WAL)"
	dsn := u.String()
	db, err := sql.Open("sqlite", dsn)
	if err != nil {
		return nil, err
	}
	db.SetMaxOpenConns(1)
	s := &Store{DB: db}
	if err := s.migrate(); err != nil {
		db.Close()
		return nil, err
	}
	return s, nil
}

func (s *Store) Close() error { return s.DB.Close() }

func (s *Store) migrate() error {
	_, err := s.DB.Exec(`
CREATE TABLE IF NOT EXISTS files (
    path TEXT PRIMARY KEY,
    root TEXT NOT NULL,
    kind TEXT NOT NULL,
    size INTEGER NOT NULL,
    mtime_ns INTEGER NOT NULL,
    present INTEGER NOT NULL,
    scan_gen INTEGER NOT NULL,
    extra INTEGER NOT NULL,
    series TEXT NOT NULL DEFAULT '',
    series_key TEXT NOT NULL DEFAULT '',
    season INTEGER NOT NULL DEFAULT 0,
    episode INTEGER NOT NULL DEFAULT 0,
    title TEXT NOT NULL DEFAULT '',
    year TEXT NOT NULL DEFAULT '',
    filename TEXT NOT NULL DEFAULT '',
    duration_sec REAL NOT NULL DEFAULT 0,
    width INTEGER NOT NULL DEFAULT 0,
    height INTEGER NOT NULL DEFAULT 0,
    video_codec TEXT NOT NULL DEFAULT '',
    audio_langs TEXT NOT NULL DEFAULT '[]',
    embedded_langs TEXT NOT NULL DEFAULT '[]',
    sub_langs TEXT NOT NULL DEFAULT '[]',
    probe_ok INTEGER NOT NULL DEFAULT 0,
    probe_error TEXT NOT NULL DEFAULT '',
    probed_at INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS files_root ON files(root, present);
CREATE INDEX IF NOT EXISTS files_series ON files(series_key, season, episode);
CREATE TABLE IF NOT EXISTS tmdb_cache (
    cache_key TEXT PRIMARY KEY,
    body TEXT NOT NULL,
    fetched_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS compass_sent (
    series_key TEXT NOT NULL,
    season INTEGER NOT NULL,
    episode INTEGER NOT NULL,
    tmdb_id INTEGER NOT NULL DEFAULT 0,
    query TEXT NOT NULL DEFAULT '',
    release_title TEXT NOT NULL DEFAULT '',
    magnet TEXT NOT NULL DEFAULT '',
    torrent_url TEXT NOT NULL DEFAULT '',
    sent_at INTEGER NOT NULL,
    PRIMARY KEY (series_key, season, episode)
);
`)
	return err
}

// File is one video the scanner knows about.
type File struct {
	Path          string
	Root          string
	Kind          string
	Size          int64
	MtimeNS       int64
	Present       bool
	ScanGen       int64
	Extra         bool
	Series        string
	SeriesKey     string
	Season        int
	Episode       int
	Title         string
	Year          string
	Filename      string
	Duration      float64
	Width         int
	Height        int
	Codec         string
	AudioLangs    []string
	EmbeddedLangs []string
	SubLangs      []string
	ProbeOK       bool
	ProbeError    string
	ProbedAt      int64
}

func (f File) Resolution() string { return ResolutionBucket(f.Width, f.Height) }

// NeedsProbe is false when path still has the same size and mtime and a previous
// probe (or a cached failure, unless retryErrors) is on record.
func (s *Store) NeedsProbe(path string, size, mtimeNS int64, retryErrors bool) (bool, error) {
	var psz, pmtime int64
	var ok int
	var perr string
	err := s.DB.QueryRow(`SELECT size, mtime_ns, probe_ok, probe_error FROM files WHERE path = ?`, path).Scan(&psz, &pmtime, &ok, &perr)
	if err == sql.ErrNoRows {
		return true, nil
	}
	if err != nil {
		return false, err
	}
	if psz != size || pmtime != mtimeNS {
		return true, nil
	}
	// A timeout is the mount being slow, not a fact about the file. Other
	// failures are remembered until the file changes, unless retryErrors.
	if ok == 0 && (retryErrors || strings.Contains(perr, "zaman aşımı")) {
		return true, nil
	}
	return false, nil
}

// Save inserts or updates a file. keepProbe leaves the previous probe columns in
// place (the file's size and mtime did not change).
func (s *Store) Save(f File, keepProbe bool) error {
	audio, err := json.Marshal(nonNil(f.AudioLangs))
	if err != nil {
		return err
	}
	embedded, err := json.Marshal(nonNil(f.EmbeddedLangs))
	if err != nil {
		return err
	}
	subs, err := json.Marshal(nonNil(f.SubLangs))
	if err != nil {
		return err
	}
	if keepProbe {
		_, err = s.DB.Exec(`UPDATE files SET root=?, kind=?, size=?, mtime_ns=?, present=1, scan_gen=?, extra=?,
			series=?, series_key=?, season=?, episode=?, title=?, year=?, filename=?, sub_langs=? WHERE path=?`,
			f.Root, f.Kind, f.Size, f.MtimeNS, f.ScanGen, boolInt(f.Extra),
			f.Series, f.SeriesKey, f.Season, f.Episode, f.Title, f.Year, f.Filename, string(subs), f.Path)
		return err
	}
	_, err = s.DB.Exec(`INSERT INTO files (
		path, root, kind, size, mtime_ns, present, scan_gen, extra, series, series_key, season, episode,
		title, year, filename, duration_sec, width, height, video_codec, audio_langs, embedded_langs, sub_langs, probe_ok, probe_error, probed_at
	) VALUES (?,?,?,?,?,1,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
	ON CONFLICT(path) DO UPDATE SET
		root=excluded.root, kind=excluded.kind, size=excluded.size, mtime_ns=excluded.mtime_ns, present=1,
		scan_gen=excluded.scan_gen, extra=excluded.extra, series=excluded.series, series_key=excluded.series_key,
		season=excluded.season, episode=excluded.episode, title=excluded.title, year=excluded.year, filename=excluded.filename,
		duration_sec=excluded.duration_sec, width=excluded.width, height=excluded.height, video_codec=excluded.video_codec,
		audio_langs=excluded.audio_langs, embedded_langs=excluded.embedded_langs, sub_langs=excluded.sub_langs,
		probe_ok=excluded.probe_ok, probe_error=excluded.probe_error, probed_at=excluded.probed_at`,
		f.Path, f.Root, f.Kind, f.Size, f.MtimeNS, f.ScanGen, boolInt(f.Extra), f.Series, f.SeriesKey, f.Season, f.Episode,
		f.Title, f.Year, f.Filename, f.Duration, f.Width, f.Height, f.Codec, string(audio), string(embedded), string(subs),
		boolInt(f.ProbeOK), f.ProbeError, f.ProbedAt)
	return err
}

// MarkUnseen marks files under a root that this scan did not see as not present.
// It is only called after a complete walk of an available root.
func (s *Store) MarkUnseen(root string, gen int64) error {
	_, err := s.DB.Exec(`UPDATE files SET present=0 WHERE root=? AND scan_gen<>? AND present=1`, root, gen)
	return err
}

// RenumberExtras numbers season-0 episode-0 extras from ExtraBase, in filename order,
// matching library.py. Only rows under the given roots are changed.
func (s *Store) RenumberExtras(roots []string) error {
	if len(roots) == 0 {
		return nil
	}
	q := `SELECT path, series_key, filename FROM files WHERE present=1 AND extra=1 AND season=0 AND episode=0 AND root IN (` + placeholders(len(roots)) + `) ORDER BY series_key, filename COLLATE NOCASE`
	args := make([]any, len(roots))
	for i, r := range roots {
		args[i] = r
	}
	rows, err := s.DB.Query(q, args...)
	if err != nil {
		return err
	}
	defer rows.Close()
	type item struct{ path, key string }
	var items []item
	for rows.Next() {
		var it item
		if err := rows.Scan(&it.path, &it.key, new(string)); err != nil {
			return err
		}
		items = append(items, it)
	}
	if err := rows.Err(); err != nil {
		return err
	}
	n := map[string]int{}
	for _, it := range items {
		n[it.key]++
		ep := ExtraBase + n[it.key]
		if _, err := s.DB.Exec(`UPDATE files SET episode=? WHERE path=?`, ep, it.path); err != nil {
			return err
		}
	}
	return nil
}

func (s *Store) Get(path string) (File, error) {
	rows, err := s.DB.Query(`SELECT `+fileCols+` FROM files WHERE path=?`, path)
	if err != nil {
		return File{}, err
	}
	defer rows.Close()
	if !rows.Next() {
		return File{}, sql.ErrNoRows
	}
	return scanFile(rows)
}

func (s *Store) CachedRoots() (map[string]struct{}, error) {
	rows, err := s.DB.Query(`SELECT DISTINCT root FROM files`)
	if err != nil {
		return nil, err
	}
	defer rows.Close()
	out := map[string]struct{}{}
	for rows.Next() {
		var r string
		if err := rows.Scan(&r); err != nil {
			return nil, err
		}
		out[r] = struct{}{}
	}
	return out, rows.Err()
}

func (s *Store) Present() ([]File, error) {
	rows, err := s.DB.Query(`SELECT ` + fileCols + ` FROM files WHERE present=1`)
	if err != nil {
		return nil, err
	}
	defer rows.Close()
	var out []File
	for rows.Next() {
		f, err := scanFile(rows)
		if err != nil {
			return nil, err
		}
		out = append(out, f)
	}
	return out, rows.Err()
}

const fileCols = `path, root, kind, size, mtime_ns, present, scan_gen, extra, series, series_key, season, episode,
title, year, filename, duration_sec, width, height, video_codec, audio_langs, embedded_langs, sub_langs, probe_ok, probe_error, probed_at`

type scanner interface {
	Scan(dest ...any) error
}

func scanFile(rows scanner) (File, error) {
	var f File
	var present, extra, probeOK int
	var audio, embedded, subs string
	err := rows.Scan(&f.Path, &f.Root, &f.Kind, &f.Size, &f.MtimeNS, &present, &f.ScanGen, &extra,
		&f.Series, &f.SeriesKey, &f.Season, &f.Episode, &f.Title, &f.Year, &f.Filename, &f.Duration,
		&f.Width, &f.Height, &f.Codec, &audio, &embedded, &subs, &probeOK, &f.ProbeError, &f.ProbedAt)
	if err != nil {
		return f, err
	}
	f.Present = present == 1
	f.Extra = extra == 1
	f.ProbeOK = probeOK == 1
	_ = json.Unmarshal([]byte(audio), &f.AudioLangs)
	_ = json.Unmarshal([]byte(embedded), &f.EmbeddedLangs)
	_ = json.Unmarshal([]byte(subs), &f.SubLangs)
	return f, nil
}

func (s *Store) CachedJSON(key string, ttl time.Duration) ([]byte, bool, error) {
	var body string
	var at int64
	err := s.DB.QueryRow(`SELECT body, fetched_at FROM tmdb_cache WHERE cache_key=?`, key).Scan(&body, &at)
	if err == sql.ErrNoRows {
		return nil, false, nil
	}
	if err != nil {
		return nil, false, err
	}
	if ttl > 0 && time.Since(time.Unix(at, 0)) > ttl {
		return nil, false, nil
	}
	return []byte(body), true, nil
}

func (s *Store) PutJSON(key string, body []byte) error {
	_, err := s.DB.Exec(`INSERT INTO tmdb_cache (cache_key, body, fetched_at) VALUES (?,?,?)
		ON CONFLICT(cache_key) DO UPDATE SET body=excluded.body, fetched_at=excluded.fetched_at`,
		key, string(body), time.Now().Unix())
	return err
}

// Sent records one episode queued in Compass. Dry-runs are not recorded.
type Sent struct {
	SeriesKey string
	Season    int
	Episode   int
	TMDBID    int
	Query     string
	Title     string
	Magnet    string
	Torrent   string
}

func (s *Store) AlreadySent(key string, season, episode int) (bool, error) {
	var n int
	err := s.DB.QueryRow(`SELECT COUNT(*) FROM compass_sent WHERE series_key=? AND season=? AND episode=?`, key, season, episode).Scan(&n)
	return n > 0, err
}

func (s *Store) MarkSent(items []Sent) error {
	tx, err := s.DB.Begin()
	if err != nil {
		return err
	}
	now := time.Now().Unix()
	for _, it := range items {
		if _, err := tx.Exec(`INSERT INTO compass_sent (series_key, season, episode, tmdb_id, query, release_title, magnet, torrent_url, sent_at)
			VALUES (?,?,?,?,?,?,?,?,?)
			ON CONFLICT(series_key, season, episode) DO UPDATE SET
				tmdb_id=excluded.tmdb_id, query=excluded.query, release_title=excluded.release_title,
				magnet=excluded.magnet, torrent_url=excluded.torrent_url, sent_at=excluded.sent_at`,
			it.SeriesKey, it.Season, it.Episode, it.TMDBID, it.Query, it.Title, it.Magnet, it.Torrent, now); err != nil {
			tx.Rollback()
			return err
		}
	}
	return tx.Commit()
}

func nonNil(s []string) []string {
	if s == nil {
		return []string{}
	}
	return s
}

func boolInt(b bool) int {
	if b {
		return 1
	}
	return 0
}

func placeholders(n int) string {
	if n <= 0 {
		return ""
	}
	s := "?"
	for i := 1; i < n; i++ {
		s += ",?"
	}
	return s
}

// ResolutionBucket maps pixel size to a stable label used by the report schema.
func ResolutionBucket(w, h int) string {
	if w <= 0 && h <= 0 {
		return "unknown"
	}
	long, short := w, h
	if h > w {
		long, short = h, w
	}
	switch {
	case short >= 1600 || long >= 3200:
		return "2160p"
	case short >= 900 || long >= 1800:
		return "1080p"
	case short >= 650 || long >= 1200:
		return "720p"
	case short >= 400 || long >= 700:
		return "480p"
	default:
		return "other"
	}
}

// NormLang maps ffprobe and filename language tags to a short code.
// Unknown tags return "" so they are not treated as a real language.
func NormLang(s string) string {
	switch stringsLower(s) {
	case "", "und", "unknown":
		return ""
	case "tr", "tur", "turkish", "turkce", "türkçe":
		return "tr"
	case "en", "eng", "english":
		return "en"
	case "de", "deu", "ger", "german":
		return "de"
	case "fr", "fra", "fre", "french":
		return "fr"
	case "es", "spa", "spanish":
		return "es"
	case "it", "ita", "italian":
		return "it"
	case "ru", "rus", "russian":
		return "ru"
	case "ja", "jpn", "japanese":
		return "ja"
	case "ko", "kor", "korean":
		return "ko"
	case "ar", "ara", "arabic":
		return "ar"
	case "pt", "por", "portuguese":
		return "pt"
	case "nl", "nld", "dut", "dutch":
		return "nl"
	case "pl", "pol", "polish":
		return "pl"
	case "sv", "swe", "swedish":
		return "sv"
	case "no", "nor", "norwegian":
		return "no"
	case "da", "dan", "danish":
		return "da"
	case "fi", "fin", "finnish":
		return "fi"
	case "el", "ell", "gre", "greek":
		return "el"
	case "he", "heb", "hebrew":
		return "he"
	case "hi", "hin", "hindi":
		return "hi"
	case "zh", "zho", "chi", "cmn", "chinese":
		return "zh"
	case "uk", "ukr", "ukrainian":
		return "uk"
	default:
		if len(s) == 2 && isASCIIAlpha(s) {
			return stringsLower(s)
		}
		return ""
	}
}

func stringsLower(s string) string { return strings.ToLower(strings.TrimSpace(s)) }

func isASCIIAlpha(s string) bool {
	if len(s) == 0 {
		return false
	}
	for i := 0; i < len(s); i++ {
		c := s[i]
		if c >= 'A' && c <= 'Z' || c >= 'a' && c <= 'z' {
			continue
		}
		return false
	}
	return true
}

// HasLang reports whether langs contains the normalized code.
func HasLang(langs []string, want string) bool {
	want = NormLang(want)
	if want == "" {
		return false
	}
	for _, l := range langs {
		if NormLang(l) == want {
			return true
		}
	}
	return false
}
