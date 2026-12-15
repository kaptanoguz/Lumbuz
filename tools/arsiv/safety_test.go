package arsiv

import (
	"os"
	"path/filepath"
	"testing"
)

func TestUnderAndDBAllowed(t *testing.T) {
	if !Under("/media/film/a.mkv", "/media/film") {
		t.Fatal("expected under")
	}
	if Under("/media/film2/a.mkv", "/media/film") {
		t.Fatal("prefix must not count")
	}
	if err := DBAllowed("/media/film/arsiv.db", []string{"/media/film"}); err == nil {
		t.Fatal("db inside a root must be refused")
	}
	if err := DBAllowed("/var/lib/lumbuz/arsiv.db", []string{"/media/film", "/srv/lumbuz/Drive/Filmler"}); err != nil {
		t.Fatal(err)
	}
}

func TestInspectRoot(t *testing.T) {
	dir := t.TempDir()
	root := filepath.Join(dir, "Film")
	if err := os.Mkdir(root, 0o755); err != nil {
		t.Fatal(err)
	}

	prob, _ := InspectRoot(root, "", nil)
	if prob != RootEmpty {
		t.Fatalf("empty dir: %s", prob)
	}

	if err := os.WriteFile(filepath.Join(root, "a.mkv"), []byte("x"), 0o644); err != nil {
		t.Fatal(err)
	}
	prob, _ = InspectRoot(root, "", nil)
	if prob != RootOK {
		t.Fatalf("with a file: %s", prob)
	}

	missing := filepath.Join(dir, "yok")
	prob, msg := InspectRoot(missing, "", nil)
	if prob != RootMissing || msg == "" {
		t.Fatalf("missing: %s %s", prob, msg)
	}

	mount := filepath.Join(dir, "Drive")
	if err := os.Mkdir(mount, 0o755); err != nil {
		t.Fatal(err)
	}
	filmler := filepath.Join(mount, "Filmler")
	if err := os.Mkdir(filmler, 0o755); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(filepath.Join(filmler, "a.mkv"), []byte("x"), 0o644); err != nil {
		t.Fatal(err)
	}
	prob, _ = InspectRoot(filmler, mount, func(string) (bool, error) { return false, nil })
	if prob != RootNotMount {
		t.Fatalf("not mount: %s", prob)
	}
	prob, _ = InspectRoot(filmler, mount, func(string) (bool, error) { return true, nil })
	if prob != RootOK {
		t.Fatalf("mounted: %s", prob)
	}

	// A file, not a directory.
	file := filepath.Join(dir, "dosya")
	if err := os.WriteFile(file, []byte("x"), 0o644); err != nil {
		t.Fatal(err)
	}
	prob, _ = InspectRoot(file, "", nil)
	if prob != RootNotDir {
		t.Fatalf("file: %s", prob)
	}
}

func TestMountBaseFor(t *testing.T) {
	got := MountBaseFor("/srv/lumbuz/Drive/Filmler", []string{"/srv/lumbuz/Drive", "/srv/lumbuz"})
	if got != "/srv/lumbuz/Drive" {
		t.Fatalf("base = %s", got)
	}
	if MountBaseFor("/media/oguz/BackupPlus/Film", []string{"/srv/lumbuz/Drive"}) != "" {
		t.Fatal("backupplus is not the drive mount")
	}
}
