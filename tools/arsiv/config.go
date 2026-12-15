package arsiv

import (
	"encoding/json"
	"fmt"
	"os"
	"path/filepath"
	"strings"
	"time"
)

// Default library folders. Lumbuz's config.py paths, plus the server disk and
// the read-only Google Drive mount from Lumbuz-Drive's drive-kur.sh.
func DefaultMovieRoots() []string {
	home, _ := os.UserHomeDir()
	return []string{
		"/media/oguz/BackupPlus/Film",
		"/media/oguz/BackupPlus/Movies",
		"/srv/lumbuz/Drive/Filmler",
		"/srv/lumbuz/Filmler",
		filepath.Join(home, "Videos/Film"),
		filepath.Join(home, "Videos/Movies"),
	}
}

func DefaultSeriesRoots() []string {
	home, _ := os.UserHomeDir()
	return []string{
		"/media/oguz/BackupPlus/dizi",
		"/media/oguz/BackupPlus/Diziler",
		"/srv/lumbuz/Drive/Diziler",
		"/srv/lumbuz/Diziler",
		filepath.Join(home, "Videos/dizi"),
		filepath.Join(home, "Videos/Diziler"),
	}
}

// DefaultMounts are rclone (or other) mount points. A root under one of these
// is not scanned unless that path is actually a mount.
func DefaultMounts() []string { return []string{"/srv/lumbuz/Drive"} }

// ConfigFile is the on-disk config. Empty lists mean "not set".
type ConfigFile struct {
	MovieRoots      []string `json:"movie_roots,omitempty"`
	SeriesRoots     []string `json:"series_roots,omitempty"`
	Mounts          []string `json:"mounts,omitempty"`
	DB              string   `json:"db,omitempty"`
	Jobs            int      `json:"jobs,omitempty"`
	ProbeTimeoutSec int      `json:"probe_timeout_sec,omitempty"`
	SecretsFile     string   `json:"secrets_file,omitempty"`
	CompassURL      string   `json:"compass_url,omitempty"`
	TMDBKey         string   `json:"tmdb_key,omitempty"`
}

// Config is the resolved runtime configuration.
type Config struct {
	MovieRoots     []string
	SeriesRoots    []string
	MovieExplicit  bool
	SeriesExplicit bool
	Mounts         []string
	DB             string
	Jobs           int
	ProbeTimeout   time.Duration
	TMDBKey        string
	CompassURL     string
	RetryErrors    bool
}

// LoadFile reads a JSON config. A missing path returns an empty file and a nil error
// when missingOK is set.
func LoadFile(path string) (ConfigFile, error) {
	var f ConfigFile
	b, err := os.ReadFile(path)
	if err != nil {
		return f, err
	}
	if err := json.Unmarshal(b, &f); err != nil {
		return f, fmt.Errorf("%s: %w", path, err)
	}
	return f, nil
}

// Resolve builds a Config. Flags win, then the config file, then
// LUMBUZ_MOVIE_DIRS / LUMBUZ_SERIES_DIRS, then Lumbuz's default folders.
func Resolve(flags Flags, file ConfigFile) (Config, error) {
	cfg := Config{
		Mounts:       append([]string{}, DefaultMounts()...),
		Jobs:         2,
		ProbeTimeout: 30 * time.Second,
		CompassURL:   strings.TrimRight(env("LUMBUZ_COMPASS_URL"), "/"),
	}
	if cfg.CompassURL == "" {
		cfg.CompassURL = "http://127.0.0.1:8085"
	}
	if len(file.Mounts) > 0 {
		cfg.Mounts = cleanList(file.Mounts)
	}
	if file.Jobs > 0 {
		cfg.Jobs = file.Jobs
	}
	if file.ProbeTimeoutSec > 0 {
		cfg.ProbeTimeout = time.Duration(file.ProbeTimeoutSec) * time.Second
	}
	if file.CompassURL != "" {
		cfg.CompassURL = strings.TrimRight(file.CompassURL, "/")
	}
	if flags.Jobs > 0 {
		cfg.Jobs = flags.Jobs
	}
	if flags.ProbeTimeout > 0 {
		cfg.ProbeTimeout = flags.ProbeTimeout
	}
	if flags.CompassURL != "" {
		cfg.CompassURL = strings.TrimRight(flags.CompassURL, "/")
	}
	cfg.RetryErrors = flags.RetryErrors

	cfg.MovieRoots, cfg.MovieExplicit = pickRoots(flags.Movies, file.MovieRoots, envList("MOVIE_DIRS"), DefaultMovieRoots())
	cfg.SeriesRoots, cfg.SeriesExplicit = pickRoots(flags.Series, file.SeriesRoots, envList("SERIES_DIRS"), DefaultSeriesRoots())

	cfg.DB = flags.DB
	if cfg.DB == "" {
		cfg.DB = file.DB
	}
	if cfg.DB == "" {
		cfg.DB = defaultDB()
	}
	abs, err := filepath.Abs(cfg.DB)
	if err != nil {
		return cfg, err
	}
	cfg.DB = abs

	key, err := tmdbKey(flags.Secrets, file)
	if err != nil {
		return cfg, err
	}
	cfg.TMDBKey = key
	return cfg, nil
}

// Flags are the values a subcommand parsed. Zero means "not set".
type Flags struct {
	Movies       []string
	Series       []string
	DB           string
	Jobs         int
	ProbeTimeout time.Duration
	Secrets      string
	CompassURL   string
	RetryErrors  bool
}

func pickRoots(flag, file, env, def []string) ([]string, bool) {
	if len(flag) > 0 {
		return cleanList(flag), true
	}
	if len(file) > 0 {
		return cleanList(file), true
	}
	if len(env) > 0 {
		return cleanList(env), true
	}
	return cleanList(def), false
}

func cleanList(in []string) []string {
	var out []string
	for _, s := range in {
		s = strings.TrimSpace(s)
		if s == "" {
			continue
		}
		if strings.HasPrefix(s, "~/") {
			if home, err := os.UserHomeDir(); err == nil {
				s = filepath.Join(home, s[2:])
			}
		}
		out = append(out, filepath.Clean(s))
	}
	return out
}

func env(name string) string {
	if v := os.Getenv(name); v != "" {
		return v
	}
	if strings.HasPrefix(name, "LUMBUZ_") {
		return os.Getenv("HOMEFLIX_" + strings.TrimPrefix(name, "LUMBUZ_"))
	}
	return ""
}

func envList(suffix string) []string {
	raw := env("LUMBUZ_" + suffix)
	if raw == "" {
		return nil
	}
	return strings.Split(raw, "|")
}

func defaultDB() string {
	if dir := env("LUMBUZ_DATA_DIR"); dir != "" {
		return filepath.Join(dir, "arsiv.db")
	}
	if xdg := os.Getenv("XDG_DATA_HOME"); xdg != "" {
		return filepath.Join(xdg, "lumbuz", "arsiv.db")
	}
	home, err := os.UserHomeDir()
	if err != nil {
		return "arsiv.db"
	}
	return filepath.Join(home, ".local", "share", "lumbuz", "arsiv.db")
}

// tmdbKey reads the key the way Lumbuz does: LUMBUZ_TMDB_KEY / HOMEFLIX_TMDB_KEY,
// then tmdb_key in secrets.json. A config-file key is only a last resort.
func tmdbKey(flagSecrets string, file ConfigFile) (string, error) {
	if k := strings.TrimSpace(env("LUMBUZ_TMDB_KEY")); k != "" {
		return k, nil
	}
	path, err := secretsPath(flagSecrets, file.SecretsFile)
	if err != nil {
		return "", err
	}
	if path != "" {
		b, err := os.ReadFile(path)
		if err != nil {
			return "", err
		}
		var s struct {
			TMDBKey string `json:"tmdb_key"`
		}
		if err := json.Unmarshal(b, &s); err != nil {
			return "", fmt.Errorf("%s: %w", path, err)
		}
		if strings.TrimSpace(s.TMDBKey) != "" {
			return strings.TrimSpace(s.TMDBKey), nil
		}
	}
	return strings.TrimSpace(file.TMDBKey), nil
}

func secretsPath(flag, fromFile string) (string, error) {
	var cands []string
	if flag != "" {
		cands = append(cands, flag)
	}
	if v := os.Getenv("LUMBUZ_SECRETS"); v != "" {
		cands = append(cands, v)
	}
	if fromFile != "" {
		cands = append(cands, fromFile)
	}
	cands = append(cands, "secrets.json", "/opt/lumbuz/secrets.json")
	if dir := env("LUMBUZ_DATA_DIR"); dir != "" {
		cands = append(cands, filepath.Join(dir, "secrets.json"))
	}
	for _, c := range cands {
		st, err := os.Stat(c)
		if err == nil && !st.IsDir() {
			return c, nil
		}
	}
	if flag != "" {
		return "", fmt.Errorf("secrets dosyası yok: %s", flag)
	}
	return "", nil
}

// SelectRoots drops default folders that are not on this machine. An explicit
// root is always kept. A default root is kept when it exists, when the cache
// already has rows for it, or when its mount base exists (so a down rclone
// mount is reported instead of silently ignored).
func SelectRoots(cfg Config, cached map[string]struct{}) []Root {
	var out []Root
	out = append(out, selectKind(cfg.MovieRoots, "movie", cfg.MovieExplicit, cfg.Mounts, cached)...)
	out = append(out, selectKind(cfg.SeriesRoots, "series", cfg.SeriesExplicit, cfg.Mounts, cached)...)
	return out
}

// Root is one library folder to consider.
type Root struct {
	Path      string
	Kind      string
	MountBase string
}

func selectKind(paths []string, kind string, explicit bool, mounts []string, cached map[string]struct{}) []Root {
	var out []Root
	for _, p := range paths {
		base := MountBaseFor(p, mounts)
		if !explicit && !keepDefault(p, base, cached) {
			continue
		}
		out = append(out, Root{Path: p, Kind: kind, MountBase: base})
	}
	return out
}

func keepDefault(path, mountBase string, cached map[string]struct{}) bool {
	if _, ok := cached[filepath.Clean(path)]; ok {
		return true
	}
	if st, err := os.Stat(path); err == nil && st.IsDir() {
		return true
	}
	if mountBase != "" {
		if st, err := os.Stat(mountBase); err == nil && st.IsDir() {
			return true
		}
	}
	return false
}
