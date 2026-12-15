package arsiv

import "testing"

func TestParseSeasonEpisode(t *testing.T) {
	// Expected values were generated from homeflix/names.py.
	cases := []struct {
		rel   string
		s, e  int
		extra bool
	}{
		{"Show/Show.S01E02.mkv", 1, 2, false},
		{"Show/Show.s1e2.mkv", 1, 2, false},
		{"Show/Show.S01EP02.mkv", 1, 2, false},
		{"Show/Show.1x02.mkv", 1, 2, false},
		{"Show/Show.1X02.mkv", 1, 2, false},
		{"Show/2.Sezon/07.mkv", 2, 7, false},
		{"Show/2 Sezon/bolum.mkv", 2, 1, false},
		{"Show/Sezon 3/Episode 4.mkv", 3, 4, false},
		{"Show/Season 2/Show.mkv", 2, 1, false},
		{"Show/2S/05.mkv", 2, 5, false},
		{"Show/Show.2.Sezon.7.Bolum.mkv", 2, 7, false},
		{"Show/Show 2 Sezon 7 Bölüm.mkv", 2, 7, false},
		{"Show/Show.3.Sezon.4.Bolum.mkv", 3, 4, false},
		{"Show/Show.5.Bölm.mkv", 1, 5, false},
		{"Show/Show.Bölüm.8.mkv", 1, 8, false},
		{"Show/Show.Blm.9.mkv", 1, 9, false},
		{"Show/Show.BÖ.4.mkv", 1, 4, false},
		{"Show/Show.Episode.6.mkv", 1, 1, false},
		{"Show/Show.E07.mkv", 1, 7, false},
		{"Show/Show.2.07.mkv", 2, 7, false},
		{"Show/12.mkv", 1, 12, false},
		{"Show/extras/Interview.mkv", 0, 0, true},
		{"Show/Season 1/extras/Sketch.mkv", 0, 0, true},
		{"Show/Specials/Show.S00E05.mkv", 0, 5, true},
		{"Show/Season 1/Show.S01E03-trailer.mkv", 1, 3, true},
		{"Show/Season 1/Show.S02E04.mkv", 2, 4, false},
		{"Show/1.Sezon/Show.S01E01.1080p.mkv", 1, 1, false},
		{"Show/Something.mkv", 1, 1, false},
		{"Show/Season 1/01.mkv", 1, 1, false},
		{"Show/3. Sezon/Show 10. Bölüm.mkv", 3, 10, false},
		{"Dizi (2019)/Season 1/Dizi.S01E01.mkv", 1, 1, false},
		{"The Office/Season 2/The.Office.S02E05.720p.mkv", 2, 5, false},
		{"Show/featurettes/Behind.mkv", 0, 0, true},
		{"Show/Season 01/Show - S01E10.mkv", 1, 10, false},
		{"Show/Show.S01E02E03.mkv", 1, 2, false},
		{"Show/Show.5.Bölümler.mkv", 1, 1, false},
		{"Show/Show.5.Bolum.mkv", 1, 5, false},
		{"Show/Bölüm 12.mkv", 1, 12, false},
		{"Show/bolum-3.mkv", 1, 1, false},
		{"Show/Show.Sezon.4.Bolum.2.mkv", 1, 4, false},
		{"Show/1.Sezon/Show.mkv", 1, 1, false},
		{"Show/Sezon1/05.mkv", 1, 5, false},
		{"Show/1sezon/05.mkv", 1, 5, false},
		{"Show/SEZON 2/03.mkv", 2, 3, false},
		{"Show/season 4/Show.S04E01.mkv", 4, 1, false},
		{"Show/Season 5/Show.S01.E02.mkv", 5, 2, false},
		{"Show/Season 5/Show.S01E02.mkv", 1, 2, false},
		{"Show/10.mkv", 1, 10, false},
		{"Show/100.mkv", 1, 100, false},
		{"Show/1000.mkv", 1, 1, false},
		{"Show/Show.10x100.mkv", 10, 100, false},
		{"Show/Show.S1 E2.mkv", 1, 2, false},
		{"Show/2. sezon 9.mkv", 2, 9, false},
		{"Show/Show 2.sezon.9.mkv", 2, 9, false},
		{"Show/özel/foo.mkv", 0, 0, true},
		{"Show/Özel/foo.mkv", 0, 0, true},
		{"Show/Ozel/foo.mkv", 1, 1, false},
		{"Show/ekstralar/foo.mkv", 0, 0, true},
		{"Show/behind the scenes/foo.mkv", 0, 0, true},
		{"Show/deleted scenes/foo.mkv", 0, 0, true},
		{"Show/Season 1/clip-deleted.mkv", 0, 0, true},
		{"Show/Season 1/clip-scene.mkv", 0, 0, true},
		{"Show/kamera arkası/a.mkv", 0, 0, true},
		{"Show/a 1x02 b.mkv", 1, 2, false},
		{"Show/a1x02b.mkv", 1, 1, false},
	}
	for _, c := range cases {
		s, e := ParseSeasonEpisode(c.rel)
		if s != c.s || e != c.e || IsExtra(c.rel) != c.extra {
			t.Errorf("%s: got %d,%d extra=%v want %d,%d extra=%v", c.rel, s, e, IsExtra(c.rel), c.s, c.e, c.extra)
		}
	}
}

func TestCleanSeriesAndYear(t *testing.T) {
	if got := CleanSeriesName("Dizi (2019)"); got != "Dizi" {
		t.Errorf("clean (2019) = %q", got)
	}
	if got := CleanSeriesName("Dizi [2018]"); got != "Dizi" {
		t.Errorf("clean [2018] = %q", got)
	}
	if got := CleanSeriesName("Show 2. Sezon"); got != "Show" {
		t.Errorf("clean sezon = %q", got)
	}
	if got := CleanSeriesName("Show Season 3"); got != "Show" {
		t.Errorf("clean season = %q", got)
	}
	if got := CleanSeriesName("Show.Name.2020.More"); got != "Show.Name" {
		t.Errorf("clean dotted year = %q", got)
	}
	if got := CleanSeriesName("Show Name 2020"); got != "Show Name 2020" {
		t.Errorf("clean bare year = %q", got)
	}
	if got := SeriesYear("Dizi (2019)"); got != "2019" {
		t.Errorf("year = %q", got)
	}
	if got := SeriesYear("Show Name 2020"); got != "2020" {
		t.Errorf("bare year = %q", got)
	}
}

func TestSmartTitle(t *testing.T) {
	cases := []struct{ path, title, year string }{
		{"/x/The.Matrix.1999.1080p.BluRay.x264.mkv", "The Matrix", "1999"},
		{"/x/Film (2020)/movie.mkv", "movie", "2020"},
		{"/x/Inception 2010.mp4", "Inception 2010", ""},
		{"/x/VIDEO_TS/VTS_01_1.VOB", "VIDEO TS", ""},
		{"/x/Türkçe Dublaj Film İzle.mkv", "Türkçe Dublaj Film İzle", ""},
		{"/x/Harry Potter 3.mkv", "Harry Potter 3", ""},
		{"/a/The.Dark.Knight.2008.1080p.BluRay.x264-GROUP.mkv", "The Dark Knight", "2008"},
		{"/a/Movies/Inception (2010) 720p.mkv", "Inception", "2010"},
		{"/a/Dune (2021)/Dune.mkv", "Dune", "2021"},
	}
	for _, c := range cases {
		title, year := SmartTitle(c.path)
		if title != c.title || year != c.year {
			t.Errorf("%s: got (%q, %q) want (%q, %q)", c.path, title, year, c.title, c.year)
		}
	}
	if got := CleanDisplayTitle("The Matrix 1080p BluRay x264"); got != "The Matrix" {
		t.Errorf("display = %q", got)
	}
	if got := CleanDisplayTitle("Film İzle Full HD"); got != "Film" {
		t.Errorf("display film = %q", got)
	}
	if got := CleanDisplayTitle("Matrix Türkçe Dublaj 1080p"); got != "Matrix" {
		t.Errorf("display tr = %q", got)
	}
}

func TestFoldAndCandidates(t *testing.T) {
	if got := Fold("Şirin İle İğde"); got != "sirin ile igde" {
		t.Errorf("fold = %q", got)
	}
	if got := Fold("İstanbul"); got != "istanbul" {
		t.Errorf("fold istanbul = %q", got)
	}
	if got := Fold("Istanbul"); got != "istanbul" {
		t.Errorf("fold Istanbul = %q", got)
	}
	got := SearchCandidates("Inception - Türkçe Altyazılı 1080p")
	if len(got) != 1 || got[0] != "Inception" {
		t.Errorf("candidates inception = %#v", got)
	}
	got = SearchCandidates("Harry Potter and the Sorcerer's Stone")
	want := []string{"Harry Potter and the Sorcerer's Stone", "Harry Potter and", "the Sorcerer's Stone"}
	if len(got) != len(want) {
		t.Fatalf("candidates potter = %#v", got)
	}
	for i := range want {
		if got[i] != want[i] {
			t.Errorf("potter[%d] = %q want %q", i, got[i], want[i])
		}
	}
	got = SearchCandidates("Türkçe Dublaj Film İzle 2019")
	if len(got) != 1 || got[0] != "Türkçe Dublaj Film İzle 2019" {
		t.Errorf("candidates junk-only = %#v", got)
	}
}

func TestSkipVideo(t *testing.T) {
	if !SkipVideo("._hidden.mkv") || !SkipVideo("VIDEO_TS.VOB") || !SkipVideo("VTS_01_2.VOB") {
		t.Fatal("expected skips")
	}
	if SkipVideo("VTS_01_1.VOB") || SkipVideo("movie.mkv") {
		t.Fatal("unexpected skip")
	}
	parts := VOBParts("/dvd/VTS_01_1.VOB", []string{"VTS_01_0.VOB", "VTS_01_1.VOB", "VTS_01_2.VOB", "VTS_02_1.VOB"})
	if len(parts) != 2 || parts[0] != "/dvd/VTS_01_1.VOB" || parts[1] != "/dvd/VTS_01_2.VOB" {
		t.Fatalf("parts = %#v", parts)
	}
}
