package arsiv

import (
	"bytes"
	"encoding/json"
	"strings"
	"testing"
	"time"
)

func TestReportSchema(t *testing.T) {
	files := []File{
		{Present: true, Kind: "movie", Path: "/m/A.mkv", Title: "Dune", Year: "2021", Width: 1920, Height: 1080, Codec: "hevc", ProbeOK: true, SubLangs: []string{"en"}, Duration: 9000, Size: 100},
		{Present: true, Kind: "movie", Path: "/m/A-low.mkv", Title: "Dune", Year: "2021", Width: 1280, Height: 720, Codec: "h264", ProbeOK: true, Duration: 9000, Size: 40},
		{Present: true, Kind: "episode", Path: "/s/a.mkv", Series: "Dark", SeriesKey: "dark", Season: 1, Episode: 1, Width: 1920, Height: 1080, Codec: "h264", ProbeOK: true},
		{Present: true, Kind: "episode", Path: "/s/b.mkv", Series: "Dark", SeriesKey: "dark", Season: 1, Episode: 2, ProbeOK: true},
	}
	miss := MissingResult{
		Gaps:       []Gap{{Series: "Dark", SeriesKey: "dark", TMDBID: 42, Season: 1, Episode: 3, EpName: "Three", AirDate: "2020-01-03"}},
		Unresolved: []Unresolved{},
	}
	rep := BuildReport(files, miss, "tr", nil, time.Date(2026, 12, 15, 12, 0, 0, 0, time.UTC))
	if rep.Schema != Schema {
		t.Fatal(rep.Schema)
	}
	if rep.Counts.Movies != 2 || rep.Counts.Episodes != 2 || rep.Counts.DuplicateGroups != 1 || rep.Counts.MissingEpisodes != 1 {
		t.Fatalf("counts %+v", rep.Counts)
	}
	if !rep.Duplicates[0].Copies[0].Best || rep.Duplicates[0].Copies[0].Height != 1080 {
		t.Fatalf("best copy %+v", rep.Duplicates[0].Copies)
	}
	if rep.Counts.NoSubs != 4 { // none of the four files has a Turkish subtitle
		t.Fatalf("nosubs %d", rep.Counts.NoSubs)
	}
	var buf bytes.Buffer
	if err := WriteJSON(&buf, rep); err != nil {
		t.Fatal(err)
	}
	var raw map[string]any
	if err := json.Unmarshal(buf.Bytes(), &raw); err != nil {
		t.Fatal(err)
	}
	for _, k := range []string{"schema", "generated_at", "counts", "breakdown", "missing", "missing_by_series", "duplicates", "no_subs", "unresolved_series", "warnings"} {
		if _, ok := raw[k]; !ok {
			t.Errorf("missing key %s", k)
		}
	}
	if raw["schema"] != Schema {
		t.Fatal(raw["schema"])
	}
	counts := raw["counts"].(map[string]any)
	for _, k := range []string{"files", "movies", "episodes", "series", "missing_episodes", "duplicate_groups", "duplicate_files", "no_subs", "probe_errors"} {
		if _, ok := counts[k]; !ok {
			t.Errorf("counts.%s", k)
		}
	}
	var text bytes.Buffer
	WriteText(&text, rep)
	if !strings.Contains(text.String(), "Dark") || !strings.Contains(text.String(), "S01E03") {
		t.Fatalf("text:\n%s", text.String())
	}
}

func TestDuplicateRankingAndNoSubs(t *testing.T) {
	hi := File{Present: true, Kind: "episode", Series: "Dark", SeriesKey: "dark", Season: 1, Episode: 1, Path: "/a", Width: 1920, Height: 1080, Codec: "h264", SubLangs: []string{"tr"}, Duration: 3600}
	lo := File{Present: true, Kind: "episode", Series: "Dark", SeriesKey: "dark", Season: 1, Episode: 1, Path: "/b", Width: 1920, Height: 1080, Codec: "h264", Duration: 3600}
	if copyScore(hi) <= copyScore(lo) {
		t.Fatal("turkish sub should win at the same resolution")
	}
	low := File{Present: true, Kind: "episode", Series: "Dark", SeriesKey: "dark", Season: 1, Episode: 1, Path: "/c", Width: 1280, Height: 720, Codec: "hevc", SubLangs: []string{"tr"}, Duration: 3600}
	if copyScore(low) >= copyScore(lo) && copyScore(low) >= copyScore(hi) {
		t.Fatal("720p should not beat 1080p")
	}
	none := MissingSubs([]File{hi, lo}, "")
	if len(none) != 1 || none[0].Path != "/b" {
		t.Fatalf("nosubs = %+v", none)
	}
	tr := MissingSubs([]File{hi, lo}, "tr")
	if len(tr) != 1 || tr[0].Path != "/b" {
		t.Fatalf("tr = %+v", tr)
	}
}

func TestProbeJSON(t *testing.T) {
	raw := []byte(`{"format":{"duration":"12.5"},"streams":[
		{"codec_type":"video","codec_name":"h265","width":1920,"height":800,"disposition":{"attached_pic":0}},
		{"codec_type":"video","codec_name":"mjpeg","width":200,"height":200,"disposition":{"attached_pic":1}},
		{"codec_type":"audio","codec_name":"aac","tags":{"language":"tur"}},
		{"codec_type":"subtitle","codec_name":"subrip","tags":{"language":"eng"}}
	]}`)
	info, err := ParseProbeJSON(raw)
	if err != nil {
		t.Fatal(err)
	}
	if info.Codec != "hevc" || info.Width != 1920 || info.Duration != 12.5 {
		t.Fatalf("%+v", info)
	}
	if !HasLang(info.AudioLangs, "tr") || !HasLang(info.SubLangs, "en") {
		t.Fatalf("langs %+v %+v", info.AudioLangs, info.SubLangs)
	}
	if ResolutionBucket(1920, 1080) != "1080p" || ResolutionBucket(3840, 2160) != "2160p" || ResolutionBucket(0, 0) != "unknown" {
		t.Fatal("buckets")
	}
}

func TestSidecarLangs(t *testing.T) {
	langs := SidecarLangs("/film/Movie.mkv", []string{"Movie.mkv", "Movie.tr.srt", "Movie.en.ass", "other.vtt"})
	if !HasLang(langs, "tr") || !HasLang(langs, "en") {
		t.Fatalf("langs = %#v", langs)
	}
	if HasLang(langs, "und") && len(langs) > 2 {
		t.Fatalf("other.vtt should not attach when the name does not match and another video exists? langs=%v", langs)
	}
	only := SidecarLangs("/film/Movie.mkv", []string{"Movie.mkv", "notes.srt"})
	if len(only) != 1 || only[0] != "und" {
		t.Fatalf("single video folder = %#v", only)
	}
}
