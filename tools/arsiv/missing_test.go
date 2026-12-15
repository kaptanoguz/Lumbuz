package arsiv

import (
	"context"
	"path/filepath"
	"testing"
	"time"
)

type fakeTMDB struct {
	searchN int
	seasonN int
}

func (f *fakeTMDB) SearchTV(_ context.Context, query, year string) ([]TVHit, error) {
	f.searchN++
	if query == "Dark" || query == "Dark" && year == "2017" {
		return []TVHit{{ID: 42, Name: "Dark", Original: "Dark", FirstAir: "2017-12-01", Votes: 1000}}, nil
	}
	if query == "Dark" {
		return []TVHit{{ID: 42, Name: "Dark", Original: "Dark", FirstAir: "2017-12-01", Votes: 1000}}, nil
	}
	return nil, nil
}

func (f *fakeTMDB) Season(_ context.Context, id, season int) ([]SeasonEP, error) {
	f.seasonN++
	if id != 42 || season != 1 {
		return nil, nil
	}
	return []SeasonEP{
		{N: 1, Name: "One", Air: "2020-01-01"},
		{N: 2, Name: "Two", Air: "2020-01-02"},
		{N: 3, Name: "Three", Air: "2020-01-03"},
		{N: 4, Name: "Tomorrow", Air: "2099-01-01"},
		{N: 5, Name: "No date", Air: ""},
	}, nil
}

func TestMissingAiredOnly(t *testing.T) {
	files := []File{
		{Present: true, Kind: "episode", Series: "Dark", SeriesKey: "dark", Year: "2017", Season: 1, Episode: 1, ProbeOK: true},
		// A trailer parsed as S01E02 must not count as having the episode.
		{Present: true, Kind: "episode", Series: "Dark", SeriesKey: "dark", Year: "2017", Season: 1, Episode: 2, Extra: true, ProbeOK: true},
		{Present: true, Kind: "episode", Series: "Dark", SeriesKey: "dark", Year: "2017", Season: 1, Episode: 1, Path: "copy", ProbeOK: true},
		{Present: true, Kind: "episode", Series: "Yok Boyle", SeriesKey: "yok boyle", Season: 1, Episode: 1, ProbeOK: true},
		{Present: false, Kind: "episode", Series: "Dark", SeriesKey: "dark", Season: 1, Episode: 3},
	}
	api := &fakeTMDB{}
	res, err := Missing(context.Background(), files, api, time.Date(2026, 6, 1, 0, 0, 0, 0, time.UTC))
	if err != nil {
		t.Fatal(err)
	}
	if len(res.Gaps) != 2 || res.Gaps[0].Code() != "S01E02" || res.Gaps[1].Code() != "S01E03" {
		t.Fatalf("gaps = %+v", res.Gaps)
	}
	if res.Gaps[0].TMDBID != 42 || res.Gaps[0].EpName != "Two" {
		t.Fatalf("gap detail %+v", res.Gaps[0])
	}
	if len(res.Unresolved) != 1 || res.Unresolved[0].Series != "Yok Boyle" {
		t.Fatalf("unresolved = %+v", res.Unresolved)
	}
	// Not-yet-aired and dateless episodes are absent from the list.
	for _, g := range res.Gaps {
		if g.Episode >= 4 {
			t.Fatalf("future episode counted: %+v", g)
		}
	}
}

func TestTMDBCache(t *testing.T) {
	st, err := Open(filepath.Join(t.TempDir(), "a.db"))
	if err != nil {
		t.Fatal(err)
	}
	defer st.Close()
	inner := &fakeTMDB{}
	api := &CachedTMDB{Inner: inner, Store: st, TTL: time.Hour}
	files := []File{{Present: true, Kind: "episode", Series: "Dark", SeriesKey: "dark", Year: "2017", Season: 1, Episode: 1}}
	today := time.Date(2026, 6, 1, 0, 0, 0, 0, time.UTC)
	if _, err := Missing(context.Background(), files, api, today); err != nil {
		t.Fatal(err)
	}
	s1, n1 := inner.searchN, inner.seasonN
	if s1 == 0 || n1 == 0 {
		t.Fatalf("no calls %d %d", s1, n1)
	}
	if _, err := Missing(context.Background(), files, api, today); err != nil {
		t.Fatal(err)
	}
	if inner.searchN != s1 || inner.seasonN != n1 {
		t.Fatalf("cache miss: search %d->%d season %d->%d", s1, inner.searchN, n1, inner.seasonN)
	}
}
