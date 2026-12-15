package arsiv

import (
	"context"
	"io/fs"
	"os"
	"path/filepath"
	"sync"
	"time"
)

// ScanOpts controls one walk.
type ScanOpts struct {
	Jobs        int
	RetryErrors bool
	IsMount     func(string) (bool, error)
	Gen         int64
}

// ScanOutcome is what a scan did. Unavailable roots are listed and their cached
// rows are not modified.
type ScanOutcome struct {
	Roots  []RootStatus
	Failed bool
}

// Scan walks roots, probing changed files with bounded concurrency.
func Scan(ctx context.Context, st *Store, roots []Root, prober Prober, opts ScanOpts) (ScanOutcome, error) {
	if opts.Jobs < 1 {
		opts.Jobs = 2
	}
	if opts.Gen == 0 {
		opts.Gen = time.Now().UnixNano()
	}
	var out ScanOutcome
	var okRoots []string
	for _, r := range roots {
		prob, msg := InspectRoot(r.Path, r.MountBase, opts.IsMount)
		stt := RootStatus{Path: r.Path, Kind: r.Kind, Problem: prob, Message: msg}
		if prob != RootOK {
			out.Roots = append(out.Roots, stt)
			out.Failed = true
			continue
		}
		n, walkOK, err := scanOne(ctx, st, r, prober, opts)
		if err != nil {
			return out, err
		}
		stt.Files = n
		if !walkOK {
			stt.Problem = RootUnreadable
			stt.Message = "tarama yarım kaldı, eksik dosyalar silinmiş sayılmadı: " + r.Path
			out.Failed = true
		} else {
			okRoots = append(okRoots, r.Path)
		}
		out.Roots = append(out.Roots, stt)
	}
	if err := st.RenumberExtras(okRoots); err != nil {
		return out, err
	}
	return out, nil
}

func scanOne(ctx context.Context, st *Store, root Root, prober Prober, opts ScanOpts) (int, bool, error) {
	sem := make(chan struct{}, opts.Jobs)
	var wg sync.WaitGroup
	var mu sync.Mutex
	var dbMu sync.Mutex
	dirLists := map[string][]string{}
	incomplete := false
	count := 0
	var firstErr error

	listDir := func(dir string) []string {
		mu.Lock()
		if names, ok := dirLists[dir]; ok {
			mu.Unlock()
			return names
		}
		mu.Unlock()
		entries, err := os.ReadDir(dir)
		var names []string
		if err == nil {
			names = make([]string, 0, len(entries))
			for _, e := range entries {
				names = append(names, e.Name())
			}
		}
		mu.Lock()
		dirLists[dir] = names
		mu.Unlock()
		return names
	}

	err := filepath.WalkDir(root.Path, func(path string, d fs.DirEntry, err error) error {
		if ctx.Err() != nil {
			mu.Lock()
			incomplete = true
			mu.Unlock()
			return ctx.Err()
		}
		if err != nil {
			mu.Lock()
			incomplete = true
			mu.Unlock()
			return nil
		}
		if d.IsDir() {
			return nil
		}
		if d.Type()&os.ModeSymlink != 0 {
			return nil
		}
		name := d.Name()
		if SkipVideo(name) || !isVideo(name) {
			return nil
		}
		sem <- struct{}{}
		wg.Add(1)
		go func(path, name string) {
			defer wg.Done()
			defer func() { <-sem }()
			if ctx.Err() != nil {
				mu.Lock()
				incomplete = true
				mu.Unlock()
				return
			}
			n, err := handleFile(ctx, st, &dbMu, root, path, name, prober, opts, listDir)
			mu.Lock()
			defer mu.Unlock()
			if err != nil {
				if firstErr == nil {
					firstErr = err
				}
				incomplete = true
				return
			}
			if n {
				count++
			}
		}(path, name)
		return nil
	})
	wg.Wait()
	if err != nil && ctx.Err() == nil && firstErr == nil {
		firstErr = err
	}
	if firstErr != nil {
		return count, false, firstErr
	}
	mu.Lock()
	inc := incomplete
	mu.Unlock()
	if inc {
		return count, false, nil
	}
	dbMu.Lock()
	defer dbMu.Unlock()
	if err := st.MarkUnseen(root.Path, opts.Gen); err != nil {
		return count, false, err
	}
	return count, true, nil
}

func handleFile(ctx context.Context, st *Store, dbMu *sync.Mutex, root Root, path, name string, prober Prober, opts ScanOpts, listDir func(string) []string) (bool, error) {
	size, mtime, err := fileStat(path)
	if err != nil {
		return false, nil
	}
	rel, err := filepath.Rel(root.Path, path)
	if err != nil {
		return false, nil
	}
	id := Identify(root.Kind, rel, path)
	dirNames := listDir(filepath.Dir(path))
	sidecars := SidecarLangs(path, dirNames)

	dbMu.Lock()
	need, err := st.NeedsProbe(path, size, mtime, opts.RetryErrors)
	dbMu.Unlock()
	if err != nil {
		return false, err
	}

	f := File{
		Path: path, Root: root.Path, Kind: id.Kind, Size: size, MtimeNS: mtime,
		ScanGen: opts.Gen, Extra: id.Extra, Series: id.Series, SeriesKey: id.SeriesKey,
		Season: id.Season, Episode: id.Episode, Title: id.Title, Year: id.Year, Filename: name,
	}
	if !need {
		dbMu.Lock()
		old, gerr := st.Get(path)
		if gerr != nil {
			dbMu.Unlock()
			return false, gerr
		}
		f.SubLangs = MergeLangs(old.EmbeddedLangs, sidecars)
		err = st.Save(f, true)
		dbMu.Unlock()
		return true, err
	}
	info, perr := ProbeVideo(ctx, prober, path)
	f.Duration = info.Duration
	f.Width = info.Width
	f.Height = info.Height
	f.Codec = info.Codec
	f.AudioLangs = info.AudioLangs
	f.EmbeddedLangs = info.SubLangs
	f.SubLangs = MergeLangs(info.SubLangs, sidecars)
	f.ProbedAt = time.Now().Unix()
	if perr != nil {
		f.ProbeOK = false
		f.ProbeError = perr.Error()
	} else {
		f.ProbeOK = true
	}
	dbMu.Lock()
	err = st.Save(f, false)
	dbMu.Unlock()
	return true, err
}

func fileStat(path string) (int64, int64, error) {
	st, err := os.Stat(path)
	if err != nil {
		return 0, 0, err
	}
	size := st.Size()
	mtime := st.ModTime().UnixNano()
	if names, err := os.ReadDir(filepath.Dir(path)); err == nil {
		var base []string
		for _, n := range names {
			base = append(base, n.Name())
		}
		if parts := VOBParts(path, base); len(parts) > 1 {
			var sum int64
			var maxT int64
			for _, p := range parts {
				ps, err := os.Stat(p)
				if err != nil {
					continue
				}
				sum += ps.Size()
				if ns := ps.ModTime().UnixNano(); ns > maxT {
					maxT = ns
				}
			}
			if sum > 0 {
				size = sum
				mtime = maxT
			}
		}
	}
	return size, mtime, nil
}
