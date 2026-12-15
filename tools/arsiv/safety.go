package arsiv

import (
	"fmt"
	"io"
	"os"
	"path/filepath"
	"strings"
	"syscall"
)

// RootProblem is why a library root must not be scanned. Cached rows under that
// root are left untouched.
type RootProblem string

const (
	RootOK         RootProblem = ""
	RootMissing    RootProblem = "missing"
	RootEmpty      RootProblem = "empty"
	RootNotDir     RootProblem = "not-dir"
	RootNotMount   RootProblem = "not-mount"
	RootUnreadable RootProblem = "unreadable"
)

// RootStatus is the outcome of checking one library root.
type RootStatus struct {
	Path    string      `json:"path"`
	Kind    string      `json:"kind"`
	Problem RootProblem `json:"problem,omitempty"`
	Message string      `json:"message,omitempty"`
	Files   int         `json:"files,omitempty"`
}

func (s RootStatus) OK() bool { return s.Problem == RootOK }

// Under reports whether path is the same as root or a descendant of it.
func Under(path, root string) bool {
	path = filepath.Clean(path)
	root = filepath.Clean(root)
	if path == root {
		return true
	}
	rel, err := filepath.Rel(root, path)
	if err != nil {
		return false
	}
	return rel != "." && rel != ".." && !strings.HasPrefix(rel, ".."+string(os.PathSeparator))
}

// DBAllowed refuses a database path inside a media root. The tool's only write
// is its own SQLite file.
func DBAllowed(db string, roots []string) error {
	abs, err := filepath.Abs(db)
	if err != nil {
		return err
	}
	for _, r := range roots {
		if r == "" {
			continue
		}
		ra, err := filepath.Abs(r)
		if err != nil {
			continue
		}
		if Under(abs, ra) {
			return fmt.Errorf("medya kökünün içine yazılamaz: %s", abs)
		}
	}
	return nil
}

// MountBaseFor returns the longest configured mount base that contains path.
func MountBaseFor(path string, mounts []string) string {
	path = filepath.Clean(path)
	best := ""
	for _, m := range mounts {
		m = filepath.Clean(m)
		if m == "" {
			continue
		}
		if path == m || strings.HasPrefix(path, m+string(os.PathSeparator)) {
			if len(m) > len(best) {
				best = m
			}
		}
	}
	return best
}

// IsMountpoint reports whether path is a mount point by comparing device ids
// with its parent. path itself must exist.
func IsMountpoint(path string) (bool, error) {
	path = filepath.Clean(path)
	parent := filepath.Dir(path)
	if parent == path {
		return true, nil
	}
	var a, b syscall.Stat_t
	if err := syscall.Stat(path, &a); err != nil {
		return false, err
	}
	if err := syscall.Stat(parent, &b); err != nil {
		return false, err
	}
	return a.Dev != b.Dev, nil
}

// InspectRoot decides whether a root is safe to scan. isMount may be nil, in
// which case IsMountpoint is used. An unavailable root must not be walked and
// must not have its cached rows changed.
func InspectRoot(root, mountBase string, isMount func(string) (bool, error)) (RootProblem, string) {
	if isMount == nil {
		isMount = IsMountpoint
	}
	root = filepath.Clean(root)
	if mountBase != "" {
		mountBase = filepath.Clean(mountBase)
		st, err := os.Stat(mountBase)
		if err != nil || !st.IsDir() {
			if os.IsNotExist(err) || err == nil {
				return RootMissing, fmt.Sprintf("kök yok, önbellek duruyor: %s", root)
			}
			return RootUnreadable, fmt.Sprintf("bağlama noktası okunamadı, önbellek duruyor: %s (%s)", mountBase, err)
		}
		ok, err := isMount(mountBase)
		if err != nil || !ok {
			return RootNotMount, fmt.Sprintf("bağlama noktası değil, önbellek duruyor: %s", mountBase)
		}
	}
	st, err := os.Stat(root)
	if err != nil {
		if os.IsNotExist(err) {
			return RootMissing, fmt.Sprintf("kök yok, önbellek duruyor: %s", root)
		}
		return RootUnreadable, fmt.Sprintf("kök okunamadı, önbellek duruyor: %s (%s)", root, err)
	}
	if !st.IsDir() {
		return RootNotDir, fmt.Sprintf("klasör değil, önbellek duruyor: %s", root)
	}
	empty, err := dirEmpty(root)
	if err != nil {
		return RootUnreadable, fmt.Sprintf("kök okunamadı, önbellek duruyor: %s (%s)", root, err)
	}
	if empty {
		return RootEmpty, fmt.Sprintf("kök boş (sürücü takılı değil ya da bağlama inmiş olabilir), önbellek duruyor: %s", root)
	}
	return RootOK, ""
}

func dirEmpty(root string) (bool, error) {
	f, err := os.Open(root)
	if err != nil {
		return false, err
	}
	defer f.Close()
	_, err = f.Readdirnames(1)
	if err == io.EOF {
		return true, nil
	}
	return false, err
}
