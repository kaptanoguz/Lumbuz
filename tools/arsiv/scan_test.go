package arsiv

import (
	"context"
	"os"
	"path/filepath"
	"sync"
	"testing"
	"time"
)

type fakeProber struct {
	mu    sync.Mutex
	calls map[string]int
	info  ProbeInfo
}

func (f *fakeProber) Probe(_ context.Context, path string) (ProbeInfo, error) {
	f.mu.Lock()
	defer f.mu.Unlock()
	if f.calls == nil {
		f.calls = map[string]int{}
	}
	f.calls[path]++
	return f.info, nil
}

func (f *fakeProber) n(path string) int {
	f.mu.Lock()
	defer f.mu.Unlock()
	return f.calls[path]
}

func TestScanCacheAndSafety(t *testing.T) {
	root := t.TempDir()
	dbPath := filepath.Join(t.TempDir(), "arsiv.db")
	video := filepath.Join(root, "Show", "Show.S01E02.mkv")
	if err := os.MkdirAll(filepath.Dir(video), 0o755); err != nil {
		t.Fatal(err)
	}
	body := []byte("video-bytes")
	if err := os.WriteFile(video, body, 0o644); err != nil {
		t.Fatal(err)
	}
	before := snapshot(t, root)

	st, err := Open(dbPath)
	if err != nil {
		t.Fatal(err)
	}
	defer st.Close()
	p := &fakeProber{info: ProbeInfo{Duration: 1200, Width: 1920, Height: 1080, Codec: "hevc", SubLangs: []string{"en"}}}
	roots := []Root{{Path: root, Kind: "series"}}
	out, err := Scan(context.Background(), st, roots, p, ScanOpts{Jobs: 2, Gen: 1})
	if err != nil || out.Failed {
		t.Fatalf("scan: %v %+v", err, out)
	}
	if p.n(video) != 1 {
		t.Fatalf("probes = %d", p.n(video))
	}
	if after := snapshot(t, root); !sameSnap(before, after) {
		t.Fatalf("media root changed\n before %#v\n after %#v", before, after)
	}

	out, err = Scan(context.Background(), st, roots, p, ScanOpts{Jobs: 2, Gen: 2})
	if err != nil || out.Failed {
		t.Fatalf("rescan: %v %+v", err, out)
	}
	if p.n(video) != 1 {
		t.Fatalf("unchanged file was probed again: %d", p.n(video))
	}

	sub := video[:len(video)-len(".mkv")] + ".tr.srt"
	if err := os.WriteFile(sub, []byte("1\n"), 0o644); err != nil {
		t.Fatal(err)
	}
	if _, err := Scan(context.Background(), st, roots, p, ScanOpts{Jobs: 2, Gen: 3}); err != nil {
		t.Fatal(err)
	}
	if p.n(video) != 1 {
		t.Fatalf("sidecar must not force ffprobe: %d", p.n(video))
	}
	got, err := st.Get(video)
	if err != nil {
		t.Fatal(err)
	}
	if !HasLang(got.SubLangs, "tr") || got.Season != 1 || got.Episode != 2 {
		t.Fatalf("file = %+v", got)
	}

	future := time.Now().Add(time.Hour)
	if err := os.Chtimes(video, future, future); err != nil {
		t.Fatal(err)
	}
	if _, err := Scan(context.Background(), st, roots, p, ScanOpts{Jobs: 2, Gen: 4}); err != nil {
		t.Fatal(err)
	}
	if p.n(video) != 2 {
		t.Fatalf("mtime change probes = %d", p.n(video))
	}

	if err := os.WriteFile(video, append(body, 'x'), 0o644); err != nil {
		t.Fatal(err)
	}
	if _, err := Scan(context.Background(), st, roots, p, ScanOpts{Jobs: 2, Gen: 5}); err != nil {
		t.Fatal(err)
	}
	if p.n(video) != 3 {
		t.Fatalf("size change probes = %d", p.n(video))
	}
	kept, err := st.Get(video)
	if err != nil {
		t.Fatal(err)
	}

	// Empty root: drive unplugged or rclone down. Cache must stay.
	if err := os.RemoveAll(root); err != nil {
		t.Fatal(err)
	}
	if err := os.Mkdir(root, 0o755); err != nil {
		t.Fatal(err)
	}
	out, err = Scan(context.Background(), st, roots, p, ScanOpts{Jobs: 2, Gen: 6})
	if err != nil {
		t.Fatal(err)
	}
	if !out.Failed || out.Roots[0].Problem != RootEmpty {
		t.Fatalf("empty root: %+v", out)
	}
	if p.n(video) != 3 {
		t.Fatal("empty root probed")
	}
	still, err := st.Get(video)
	if err != nil {
		t.Fatal(err)
	}
	if !still.Present || still.ScanGen != kept.ScanGen || still.MtimeNS != kept.MtimeNS || still.Size != kept.Size {
		t.Fatalf("cache changed on empty root: %+v vs %+v", still, kept)
	}

	// Missing root.
	if err := os.RemoveAll(root); err != nil {
		t.Fatal(err)
	}
	out, err = Scan(context.Background(), st, roots, p, ScanOpts{Jobs: 2, Gen: 7})
	if err != nil {
		t.Fatal(err)
	}
	if out.Roots[0].Problem != RootMissing {
		t.Fatalf("missing: %+v", out.Roots[0])
	}
	still, _ = st.Get(video)
	if !still.Present || still.ScanGen != kept.ScanGen {
		t.Fatalf("cache changed on missing root: %+v", still)
	}
}

func TestNeedsProbe(t *testing.T) {
	st, err := Open(filepath.Join(t.TempDir(), "a.db"))
	if err != nil {
		t.Fatal(err)
	}
	defer st.Close()
	f := File{Path: "/v.mkv", Root: "/r", Kind: "movie", Size: 10, MtimeNS: 10, Title: "V", ProbeOK: false, ProbeError: "ffprobe: exit status 1"}
	if err := st.Save(f, false); err != nil {
		t.Fatal(err)
	}
	need, err := st.NeedsProbe(f.Path, 10, 10, false)
	if err != nil || need {
		t.Fatalf("hard failure should stay cached: need=%v err=%v", need, err)
	}
	need, err = st.NeedsProbe(f.Path, 10, 10, true)
	if err != nil || !need {
		t.Fatalf("retry-errors: need=%v err=%v", need, err)
	}
	f.ProbeError = "ffprobe zaman aşımı"
	if err := st.Save(f, false); err != nil {
		t.Fatal(err)
	}
	need, err = st.NeedsProbe(f.Path, 10, 10, false)
	if err != nil || !need {
		t.Fatalf("timeout should be retried: need=%v err=%v", need, err)
	}
	need, err = st.NeedsProbe(f.Path, 11, 10, false)
	if err != nil || !need {
		t.Fatalf("size change: need=%v err=%v", need, err)
	}
}

func TestScanGoneOnlyWhenRootIsReadable(t *testing.T) {
	root := t.TempDir()
	dbPath := filepath.Join(t.TempDir(), "arsiv.db")
	a := filepath.Join(root, "A.mkv")
	b := filepath.Join(root, "B.mkv")
	os.WriteFile(a, []byte("a"), 0o644)
	os.WriteFile(b, []byte("b"), 0o644)
	st, err := Open(dbPath)
	if err != nil {
		t.Fatal(err)
	}
	defer st.Close()
	p := &fakeProber{info: ProbeInfo{Duration: 10, Width: 640, Height: 360, Codec: "h264"}}
	roots := []Root{{Path: root, Kind: "movie"}}
	if _, err := Scan(context.Background(), st, roots, p, ScanOpts{Gen: 1}); err != nil {
		t.Fatal(err)
	}
	if err := os.Remove(b); err != nil {
		t.Fatal(err)
	}
	if _, err := Scan(context.Background(), st, roots, p, ScanOpts{Gen: 2}); err != nil {
		t.Fatal(err)
	}
	bf, err := st.Get(b)
	if err != nil {
		t.Fatal(err)
	}
	if bf.Present {
		t.Fatal("deleted file on a healthy root should be marked not present")
	}
	af, err := st.Get(a)
	if err != nil || !af.Present {
		t.Fatalf("remaining file: %+v %v", af, err)
	}
}

func TestScanSkipsUnmounted(t *testing.T) {
	base := t.TempDir()
	root := filepath.Join(base, "Filmler")
	if err := os.Mkdir(root, 0o755); err != nil {
		t.Fatal(err)
	}
	video := filepath.Join(root, "a.mkv")
	if err := os.WriteFile(video, []byte("a"), 0o644); err != nil {
		t.Fatal(err)
	}
	st, err := Open(filepath.Join(t.TempDir(), "a.db"))
	if err != nil {
		t.Fatal(err)
	}
	defer st.Close()
	if err := st.Save(File{Path: video, Root: root, Kind: "movie", Title: "A", Size: 1, MtimeNS: 1, Present: true, ScanGen: 9, ProbeOK: true}, false); err != nil {
		t.Fatal(err)
	}
	p := &fakeProber{info: ProbeInfo{Width: 1, Height: 1, Codec: "h264"}}
	out, err := Scan(context.Background(), st, []Root{{Path: root, Kind: "movie", MountBase: base}}, p, ScanOpts{
		Gen:     10,
		IsMount: func(string) (bool, error) { return false, nil },
	})
	if err != nil {
		t.Fatal(err)
	}
	if out.Roots[0].Problem != RootNotMount {
		t.Fatalf("problem = %s", out.Roots[0].Problem)
	}
	if p.n(video) != 0 {
		t.Fatal("unmounted root was probed")
	}
	got, err := st.Get(video)
	if err != nil {
		t.Fatal(err)
	}
	if !got.Present || got.ScanGen != 9 || got.Title != "A" {
		t.Fatalf("row changed: %+v", got)
	}
}

type snap map[string]string

func snapshot(t *testing.T, root string) snap {
	t.Helper()
	out := snap{}
	err := filepath.WalkDir(root, func(path string, d os.DirEntry, err error) error {
		if err != nil {
			return err
		}
		rel, _ := filepath.Rel(root, path)
		if d.IsDir() {
			out[rel] = "dir"
			return nil
		}
		b, err := os.ReadFile(path)
		if err != nil {
			return err
		}
		out[rel] = string(b)
		return nil
	})
	if err != nil {
		t.Fatal(err)
	}
	return out
}

func sameSnap(a, b snap) bool {
	if len(a) != len(b) {
		return false
	}
	for k, v := range a {
		if b[k] != v {
			return false
		}
	}
	return true
}
