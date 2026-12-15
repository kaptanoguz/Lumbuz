package arsiv

import (
	"context"
	"flag"
	"fmt"
	"io"
	"os"
	"strings"
	"time"
)

// Main runs the CLI and returns a process exit code.
func Main(args []string) int {
	if len(args) == 0 {
		fmt.Fprint(os.Stderr, usageText)
		return 2
	}
	if args[0] == "-h" || args[0] == "--help" || args[0] == "help" {
		fmt.Fprint(os.Stdout, usageText)
		return 0
	}
	switch args[0] {
	case "scan":
		return cmdScan(args[1:])
	case "missing":
		return cmdMissing(args[1:])
	case "dupes":
		return cmdDupes(args[1:])
	case "nosubs":
		return cmdNoSubs(args[1:])
	case "report":
		return cmdReport(args[1:])
	default:
		fmt.Fprintf(os.Stderr, "bilinmeyen komut: %s\n\n%s", args[0], usageText)
		return 2
	}
}

const usageText = `lumbuz-arsiv — Lumbuz arşiv bakımı

Kullanım:
  lumbuz-arsiv scan     [--config dosya] [--db dosya] [--movies klasör] [--series klasör] [--jobs N]
  lumbuz-arsiv missing  [--send-to-compass] [--yes] [--force]
  lumbuz-arsiv dupes
  lumbuz-arsiv nosubs   [--lang tr]
  lumbuz-arsiv report   [--json] [--output dosya] [--lang tr]

Medya klasörlerine yazılmaz; silinmez, taşınmaz, adı değiştirilmez.
Yalnızca kendi SQLite dosyasına yazar. Ayrıntı için tools/arsiv/README.md.
`

type stringList []string

func (s *stringList) String() string { return strings.Join(*s, ",") }
func (s *stringList) Set(v string) error {
	*s = append(*s, v)
	return nil
}

type commonFlags struct {
	fs      *flag.FlagSet
	config  string
	db      string
	movies  stringList
	series  stringList
	jobs    int
	timeout int
	secrets string
	compass string
	retry   bool
	lang    string
	json    bool
	output  string
	send    bool
	yes     bool
	force   bool
}

func newFlags(name string) *commonFlags {
	c := &commonFlags{}
	c.fs = flag.NewFlagSet(name, flag.ContinueOnError)
	c.fs.SetOutput(io.Discard)
	c.fs.StringVar(&c.config, "config", "", "JSON ayar dosyası")
	c.fs.StringVar(&c.db, "db", "", "SQLite dosyası")
	c.fs.Var(&c.movies, "movies", "film klasörü (tekrarlanabilir)")
	c.fs.Var(&c.series, "series", "dizi klasörü (tekrarlanabilir)")
	c.fs.IntVar(&c.jobs, "jobs", 0, "aynı anda ffprobe sayısı (varsayılan 2)")
	c.fs.IntVar(&c.timeout, "probe-timeout", 0, "ffprobe zaman aşımı, saniye")
	c.fs.StringVar(&c.secrets, "secrets", "", "secrets.json yolu")
	c.fs.StringVar(&c.compass, "compass-url", "", "Compass adresi (LUMBUZ_COMPASS_URL)")
	c.fs.BoolVar(&c.retry, "retry-errors", false, "boyutu değişmemiş hatalı dosyaları yeniden incele")
	c.fs.StringVar(&c.lang, "lang", "", "altyazı dili (ör. tr)")
	c.fs.BoolVar(&c.json, "json", false, "raporu JSON yaz")
	c.fs.StringVar(&c.output, "output", "", "raporu bu dosyaya yaz")
	c.fs.BoolVar(&c.send, "send-to-compass", false, "eksik bölümleri Compass kuyruğuna hazırla")
	c.fs.BoolVar(&c.yes, "yes", false, "Compass'a gerçekten gönder (yoksa deneme)")
	c.fs.BoolVar(&c.force, "force", false, "daha önce gönderilmiş bölümü yine gönder")
	return c
}

func (c *commonFlags) load(args []string) (Config, error) {
	if err := c.fs.Parse(args); err != nil {
		return Config{}, err
	}
	var file ConfigFile
	if c.config != "" {
		f, err := LoadFile(c.config)
		if err != nil {
			return Config{}, err
		}
		file = f
	} else if p := os.Getenv("LUMBUZ_ARSIV_CONFIG"); p != "" {
		f, err := LoadFile(p)
		if err != nil {
			return Config{}, err
		}
		file = f
	}
	fl := Flags{
		Movies: c.movies, Series: c.series, DB: c.db, Jobs: c.jobs,
		Secrets: c.secrets, CompassURL: c.compass, RetryErrors: c.retry,
	}
	if c.timeout > 0 {
		fl.ProbeTimeout = time.Duration(c.timeout) * time.Second
	}
	return Resolve(fl, file)
}

func openApp(cfg Config) (*Store, []Root, error) {
	roots := append(append([]string{}, cfg.MovieRoots...), cfg.SeriesRoots...)
	if err := DBAllowed(cfg.DB, roots); err != nil {
		return nil, nil, err
	}
	st, err := Open(cfg.DB)
	if err != nil {
		return nil, nil, err
	}
	cached, err := st.CachedRoots()
	if err != nil {
		st.Close()
		return nil, nil, err
	}
	return st, SelectRoots(cfg, cached), nil
}

func cmdScan(args []string) int {
	f := newFlags("scan")
	cfg, err := f.load(args)
	if err != nil {
		fmt.Fprintln(os.Stderr, err)
		return 2
	}
	st, roots, err := openApp(cfg)
	if err != nil {
		fmt.Fprintln(os.Stderr, err)
		return 1
	}
	defer st.Close()
	if len(roots) == 0 {
		fmt.Fprintln(os.Stderr, "taranacak klasör yok")
		return 0
	}
	prober, err := NewFFProbe(cfg.ProbeTimeout)
	if err != nil {
		fmt.Fprintln(os.Stderr, err)
		return 1
	}
	out, err := Scan(context.Background(), st, roots, prober, ScanOpts{Jobs: cfg.Jobs, RetryErrors: cfg.RetryErrors})
	if err != nil {
		fmt.Fprintln(os.Stderr, err)
		return 1
	}
	for _, r := range out.Roots {
		if r.OK() {
			fmt.Fprintf(os.Stderr, "tarandı %s (%d dosya)\n", r.Path, r.Files)
		} else {
			fmt.Fprintln(os.Stderr, r.Message)
		}
	}
	if out.Failed {
		return 1
	}
	return 0
}

func library(cfg Config) (*Store, []File, error) {
	st, _, err := openApp(cfg)
	if err != nil {
		return nil, nil, err
	}
	files, err := st.Present()
	if err != nil {
		st.Close()
		return nil, nil, err
	}
	return st, files, nil
}

func cmdMissing(args []string) int {
	f := newFlags("missing")
	cfg, err := f.load(args)
	if err != nil {
		fmt.Fprintln(os.Stderr, err)
		return 2
	}
	st, files, err := library(cfg)
	if err != nil {
		fmt.Fprintln(os.Stderr, err)
		return 1
	}
	defer st.Close()
	if cfg.TMDBKey == "" {
		fmt.Fprintln(os.Stderr, "TMDb anahtarı yok: LUMBUZ_TMDB_KEY veya secrets.json (tmdb_key)")
		return 1
	}
	api := &CachedTMDB{Inner: &TMDBClient{Key: cfg.TMDBKey}, Store: st, TTL: 12 * time.Hour}
	res, err := Missing(context.Background(), files, api, time.Now())
	if err != nil {
		fmt.Fprintln(os.Stderr, err)
		return 1
	}
	for _, u := range res.Unresolved {
		fmt.Fprintf(os.Stderr, "eşleşmedi: %s — %s\n", u.Series, u.Reason)
	}
	for _, w := range res.Warnings {
		fmt.Fprintln(os.Stderr, "uyarı:", w)
	}
	if len(res.Gaps) == 0 {
		fmt.Println("eksik yayınlanmış bölüm yok")
	} else {
		cur := ""
		for _, g := range res.Gaps {
			if g.Series != cur {
				fmt.Printf("\n%s\n", g.Series)
				cur = g.Series
			}
			name := g.EpName
			if name != "" {
				name = "  " + name
			}
			fmt.Printf("  %s  %s%s\n", g.Code(), g.AirDate, name)
		}
		fmt.Printf("\n%d eksik bölüm\n", len(res.Gaps))
	}
	if !f.send {
		return 0
	}
	actions, err := QueueMissing(context.Background(), st, &Compass{BaseURL: cfg.CompassURL}, res.Gaps, f.yes, f.force)
	if err != nil {
		fmt.Fprintln(os.Stderr, err)
		return 1
	}
	if !f.yes {
		fmt.Fprintln(os.Stderr, "deneme: Compass'a bir şey gönderilmedi (--yes ile gönderilir)")
	}
	FormatActions(os.Stdout, actions)
	for _, a := range actions {
		if a.Status == "error" {
			return 1
		}
	}
	return 0
}

func cmdDupes(args []string) int {
	f := newFlags("dupes")
	cfg, err := f.load(args)
	if err != nil {
		fmt.Fprintln(os.Stderr, err)
		return 2
	}
	st, files, err := library(cfg)
	if err != nil {
		fmt.Fprintln(os.Stderr, err)
		return 1
	}
	defer st.Close()
	groups := Duplicates(files)
	if len(groups) == 0 {
		fmt.Println("kopya yok")
		return 0
	}
	fmt.Printf("%d kopya grubu\n", len(groups))
	for _, g := range groups {
		label := g.Title
		if g.Kind == "episode" {
			label = fmt.Sprintf("%s S%02dE%02d", g.Series, g.Season, g.Episode)
		} else if g.Year != "" {
			label = g.Title + " (" + g.Year + ")"
		}
		if !g.DurationSimilar {
			label += " (süreler farklı)"
		}
		fmt.Println(label)
		for _, c := range g.Copies {
			mark := " "
			if c.Best {
				mark = "*"
			}
			fmt.Printf(" %s %s %s %s  %s\n", mark, c.Resolution, emptyDash(c.Codec), strings.Join(c.SubLangs, ","), c.Path)
		}
	}
	return 0
}

func emptyDash(s string) string {
	if s == "" {
		return "-"
	}
	return s
}

func cmdNoSubs(args []string) int {
	f := newFlags("nosubs")
	cfg, err := f.load(args)
	if err != nil {
		fmt.Fprintln(os.Stderr, err)
		return 2
	}
	st, files, err := library(cfg)
	if err != nil {
		fmt.Fprintln(os.Stderr, err)
		return 1
	}
	defer st.Close()
	list := MissingSubs(files, f.lang)
	if f.lang == "" {
		fmt.Printf("altyazısız %d\n", len(list))
	} else {
		fmt.Printf("%s altyazısı yok: %d\n", f.lang, len(list))
	}
	for _, file := range list {
		fmt.Println(file.Path)
	}
	return 0
}

func cmdReport(args []string) int {
	f := newFlags("report")
	cfg, err := f.load(args)
	if err != nil {
		fmt.Fprintln(os.Stderr, err)
		return 2
	}
	st, files, err := library(cfg)
	if err != nil {
		fmt.Fprintln(os.Stderr, err)
		return 1
	}
	defer st.Close()
	var miss MissingResult
	if cfg.TMDBKey == "" {
		miss.Warnings = []string{"TMDb anahtarı yok; eksik bölümler hesaplanmadı"}
		miss.Gaps = []Gap{}
		miss.Unresolved = []Unresolved{}
	} else {
		api := &CachedTMDB{Inner: &TMDBClient{Key: cfg.TMDBKey}, Store: st, TTL: 12 * time.Hour}
		miss, err = Missing(context.Background(), files, api, time.Now())
		if err != nil {
			fmt.Fprintln(os.Stderr, err)
			return 1
		}
	}
	rep := BuildReport(files, miss, f.lang, nil, time.Now())
	var w io.Writer = os.Stdout
	var closer io.Closer
	if f.output != "" {
		roots := append(append([]string{}, cfg.MovieRoots...), cfg.SeriesRoots...)
		if err := DBAllowed(f.output, roots); err != nil {
			fmt.Fprintln(os.Stderr, err)
			return 1
		}
		fh, err := os.Create(f.output)
		if err != nil {
			fmt.Fprintln(os.Stderr, err)
			return 1
		}
		closer = fh
		w = fh
	}
	var werr error
	if f.json {
		werr = WriteJSON(w, rep)
	} else {
		WriteText(w, rep)
	}
	if closer != nil {
		closer.Close()
	}
	if werr != nil {
		fmt.Fprintln(os.Stderr, werr)
		return 1
	}
	return 0
}
