package arsiv

import (
	"context"
	"io"
	"net/http"
	"net/http/httptest"
	"path/filepath"
	"strings"
	"sync"
	"testing"
)

func TestPickRelease(t *testing.T) {
	results := []Release{
		{Title: "Other.Show.S01E02.1080p", Seeders: 100, Magnet: "magnet:?xt=urn:btih:OTHER"},
		{Title: "Dark.S01E02.720p.WEB-DL", Seeders: 50, Magnet: "magnet:?xt=urn:btih:SEVEN"},
		{Title: "Dark.S01E02.1080p.WEB-DL", Seeders: 10, Magnet: "magnet:?xt=urn:btih:TEN"},
		{Title: "Dark.S01E02.CAM.1080p", Seeders: 1000, Magnet: "magnet:?xt=urn:btih:CAM"},
		{Title: "Dark.S01E02.1080p", Seeders: 0, Magnet: "magnet:?xt=urn:btih:ZERO"},
		{Title: "Dark.S01E02.1080p.WEB", Seeders: 40},
	}
	got, ok := PickRelease(results, []string{"Dark"}, 1, 2)
	if !ok || !strings.Contains(got.Title, "1080p.WEB-DL") {
		t.Fatalf("pick = %+v ok=%v", got, ok)
	}
	pack := []Release{
		{Title: "Dark.S01E02.1080p", Seeders: 20, Magnet: "magnet:?xt=urn:btih:EP"},
		{Title: "Dark.S01.1080p.WEB-DL", Seeders: 15, Magnet: "magnet:?xt=urn:btih:PACK"},
	}
	got, ok = PickRelease(pack, []string{"Dark"}, 1, -1)
	if !ok || !strings.Contains(got.Title, "S01.1080p") {
		t.Fatalf("pack = %+v", got)
	}
}

func TestQueueDryRunThenSendOnce(t *testing.T) {
	var mu sync.Mutex
	var posts int
	var searches int
	var token string
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		switch {
		case r.URL.Path == "/":
			token = "abc123"
			io.WriteString(w, `<meta name="app-token" content="abc123">`)
		case r.URL.Path == "/api/search":
			if r.Header.Get("x-app-token") != token {
				http.Error(w, "no", 403)
				return
			}
			mu.Lock()
			searches++
			mu.Unlock()
			io.WriteString(w, `{"results":[{"title":"Dark.S01E02.1080p.WEB-DL","source":"Jackett","seeders":12,"magnet":"magnet:?xt=urn:btih:ABCDEF","year":2017}]}`)
		case r.URL.Path == "/api/downloads":
			if r.Header.Get("x-app-token") != token {
				http.Error(w, "no", 403)
				return
			}
			mu.Lock()
			posts++
			mu.Unlock()
			w.WriteHeader(201)
			io.WriteString(w, `{"id":"1","status":"connecting"}`)
		default:
			http.NotFound(w, r)
		}
	}))
	defer srv.Close()

	st, err := Open(filepath.Join(t.TempDir(), "a.db"))
	if err != nil {
		t.Fatal(err)
	}
	defer st.Close()
	c := &Compass{BaseURL: srv.URL, HTTP: srv.Client()}
	gaps := []Gap{{Series: "Dark", SeriesKey: "dark", TMDBID: 42, Names: []string{"Dark"}, Season: 1, Episode: 2}}

	actions, err := QueueMissing(context.Background(), st, c, gaps, false, false)
	if err != nil {
		t.Fatal(err)
	}
	if len(actions) != 1 || actions[0].Status != "dry-run" || actions[0].Payload.Magnet == "" {
		t.Fatalf("dry-run = %+v", actions)
	}
	if posts != 0 {
		t.Fatalf("dry-run posted %d", posts)
	}
	sent, err := st.AlreadySent("dark", 1, 2)
	if err != nil || sent {
		t.Fatalf("dry-run recorded sent: %v %v", sent, err)
	}

	actions, err = QueueMissing(context.Background(), st, c, gaps, true, false)
	if err != nil {
		t.Fatal(err)
	}
	if actions[0].Status != "sent" || posts != 1 {
		t.Fatalf("send = %+v posts=%d", actions, posts)
	}

	actions, err = QueueMissing(context.Background(), st, c, gaps, true, false)
	if err != nil {
		t.Fatal(err)
	}
	if actions[0].Status != "already" || posts != 1 {
		t.Fatalf("second send = %+v posts=%d", actions, posts)
	}
	if searches < 1 {
		t.Fatal("expected a search")
	}
}
