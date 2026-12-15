package arsiv

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"os"
	"os/exec"
	"strconv"
	"strings"
	"time"
)

// Prober reads container metadata. Tests substitute a fake.
type Prober interface {
	Probe(ctx context.Context, path string) (ProbeInfo, error)
}

// ProbeInfo is the part of an ffprobe result the archive tool keeps.
type ProbeInfo struct {
	Duration   float64
	Width      int
	Height     int
	Codec      string
	AudioLangs []string
	SubLangs   []string
}

// FFProbe shells out to ffprobe. The binary stays CGO-free; ffprobe is the
// same program Lumbuz's media.py uses.
type FFProbe struct {
	Bin     string
	Timeout time.Duration
}

func NewFFProbe(timeout time.Duration) (FFProbe, error) {
	bin, err := exec.LookPath("ffprobe")
	if err != nil {
		return FFProbe{}, errors.New("ffprobe bulunamadı (ffmpeg kurulu olmalı)")
	}
	if timeout <= 0 {
		timeout = 30 * time.Second
	}
	return FFProbe{Bin: bin, Timeout: timeout}, nil
}

func (p FFProbe) Probe(ctx context.Context, path string) (ProbeInfo, error) {
	ctx, cancel := context.WithTimeout(ctx, p.Timeout)
	defer cancel()
	cmd := exec.CommandContext(ctx, p.Bin, "-v", "quiet", "-print_format", "json", "-show_format", "-show_streams", path)
	out, err := cmd.Output()
	if err != nil {
		if ctx.Err() != nil {
			return ProbeInfo{}, fmt.Errorf("ffprobe zaman aşımı")
		}
		return ProbeInfo{}, fmt.Errorf("ffprobe: %w", err)
	}
	return ParseProbeJSON(out)
}

// ParseProbeJSON reads one ffprobe document the way media.probe reads the first part.
func ParseProbeJSON(out []byte) (ProbeInfo, error) {
	var doc struct {
		Format struct {
			Duration string `json:"duration"`
		} `json:"format"`
		Streams []struct {
			CodecType string `json:"codec_type"`
			CodecName string `json:"codec_name"`
			Width     int    `json:"width"`
			Height    int    `json:"height"`
			Tags      struct {
				Language string `json:"language"`
			} `json:"tags"`
			Disposition struct {
				AttachedPic int `json:"attached_pic"`
			} `json:"disposition"`
		} `json:"streams"`
	}
	if err := json.Unmarshal(out, &doc); err != nil {
		return ProbeInfo{}, err
	}
	info := ProbeInfo{}
	if doc.Format.Duration != "" {
		if d, err := strconv.ParseFloat(doc.Format.Duration, 64); err == nil {
			info.Duration = d
		}
	}
	for _, st := range doc.Streams {
		lang := NormLang(st.Tags.Language)
		switch st.CodecType {
		case "video":
			if info.Codec == "" && st.Disposition.AttachedPic != 1 {
				info.Codec = strings.ToLower(st.CodecName)
				if info.Codec == "h265" {
					info.Codec = "hevc"
				}
				info.Width = st.Width
				info.Height = st.Height
			}
		case "audio":
			if lang == "" {
				lang = "und"
			}
			info.AudioLangs = append(info.AudioLangs, lang)
		case "subtitle":
			if lang == "" {
				lang = "und"
			}
			info.SubLangs = append(info.SubLangs, lang)
		}
	}
	info.AudioLangs = dedupe(info.AudioLangs)
	info.SubLangs = dedupe(info.SubLangs)
	return info, nil
}

// ProbeVideo probes path, summing duration across VOB parts the way media.probe does.
// Stream details come from the first part only.
func ProbeVideo(ctx context.Context, p Prober, path string) (ProbeInfo, error) {
	parts := []string{path}
	if names, err := os.ReadDir(parentDir(path)); err == nil {
		var base []string
		for _, n := range names {
			base = append(base, n.Name())
		}
		if more := VOBParts(path, base); len(more) > 0 {
			parts = more
		}
	}
	var info ProbeInfo
	for i, part := range parts {
		one, err := p.Probe(ctx, part)
		if err != nil {
			return ProbeInfo{}, err
		}
		info.Duration += one.Duration
		if i == 0 {
			info.Width = one.Width
			info.Height = one.Height
			info.Codec = one.Codec
			info.AudioLangs = one.AudioLangs
			info.SubLangs = one.SubLangs
		}
	}
	return info, nil
}

func parentDir(path string) string {
	d := strings.TrimRight(path, "/")
	if i := strings.LastIndex(d, "/"); i >= 0 {
		return d[:i]
	}
	return "."
}

func dedupe(in []string) []string {
	if len(in) == 0 {
		return []string{}
	}
	seen := map[string]struct{}{}
	var out []string
	for _, s := range in {
		if _, ok := seen[s]; ok {
			continue
		}
		seen[s] = struct{}{}
		out = append(out, s)
	}
	return out
}
