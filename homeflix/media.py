import hashlib
import json
import os
import re
import shutil
import subprocess
import threading
import time

import requests
from flask import Response

from .config import CACHE_DIR, IMAGES_DIR, MAX_ENCODES, THUMBS_DIR, TMDB_IMG, USER_AGENT
from .names import vob_parts

_vaapi = None


def has_vaapi():
    """True when hardware H.264 encoding really works. A render node alone is not enough: cloud VMs (e.g. Oracle)
    have a virtio /dev/dri/renderD128 without a VA driver, and every transcode would fail. Tested once with a tiny
    encode; otherwise ffmpeg falls back to libx264."""
    global _vaapi
    if _vaapi is None:
        _vaapi = False
        if os.path.exists('/dev/dri/renderD128'):
            try:
                _vaapi = subprocess.run(
                    ['ffmpeg', '-hide_banner', '-nostdin', '-loglevel', 'error', '-vaapi_device', '/dev/dri/renderD128',
                     '-f', 'lavfi', '-i', 'nullsrc=s=256x144', '-t', '0.1', '-vf', 'format=nv12,hwupload',
                     '-c:v', 'h264_vaapi', '-f', 'null', '-'], capture_output=True, timeout=15).returncode == 0
            except Exception:
                _vaapi = False
    return _vaapi
BROWSER_VIDEO = ('h264', 'vp8', 'vp9', 'av1')
BROWSER_AUDIO = ('aac', 'mp3', 'opus', 'vorbis')
TEXT_SUBS = ('subrip', 'ass', 'ssa', 'mov_text', 'webvtt', 'text')

LANG_NAMES = {'tur': 'Türkçe', 'tr': 'Türkçe', 'eng': 'İngilizce', 'en': 'İngilizce', 'ger': 'Almanca', 'deu': 'Almanca',
              'fre': 'Fransızca', 'fra': 'Fransızca', 'spa': 'İspanyolca', 'ita': 'İtalyanca', 'rus': 'Rusça',
              'jpn': 'Japonca', 'kor': 'Korece', 'ara': 'Arapça', 'und': ''}

_probe_cache = {}
_probe_lock = threading.Lock()

# Lower playback quality (picked in the player): the target frame width and bitrate cap for each choice. The server
# re-encodes the picture on the CPU for these, so their number is limited (see encoders_busy).
QUALITY = {720: (1280, '2500k'), 480: (854, '1200k')}
_encoders = set()
_enc_lock = threading.Lock()


def quality_width(info, q):
    """Frame width to scale to for quality q (720 / 480), or 0 when the source is already that small."""
    target = QUALITY.get(q, (0,))[0]
    width = (info.get('video') or {}).get('width') or 0
    return target if target and width > target * 1.05 else 0


def needs_encode(info, q=0, hevc_ok=False):
    """True when playback re-encodes the picture (not H.264/HEVC-if-supported, or a lower quality was picked)."""
    v = (info.get('video') or {}).get('codec', 'h264')
    if v == 'h264' or (hevc_ok and v in ('hevc', 'h265')):
        return bool(quality_width(info, q))
    return True


def encoders_busy():
    """True when MAX_ENCODES picture re-encodes already run (0 = no limit). A small server (4 ARM cores, no GPU)
    can only keep a couple going in real time; more would make every viewer stutter."""
    if MAX_ENCODES <= 0:
        return False
    with _enc_lock:
        for p in [p for p in _encoders if p.poll() is not None]:
            _encoders.discard(p)
        return len(_encoders) >= MAX_ENCODES


def _track_encoder(proc):
    with _enc_lock:
        _encoders.add(proc)


def _stat_key(path):
    try:
        st = os.stat(path)
        return (st.st_size, st.st_mtime)
    except OSError:
        return None


def probe(path):
    # Önbellek dosyanın boyutu ve değişiklik zamanıyla birlikte tutulur; böylece
    # yüklemesi süren (yarım) bir dosya tamamlanınca yeniden incelenir.
    key = _stat_key(path)
    with _probe_lock:
        hit = _probe_cache.get(path)
        if hit and hit[0] == key:
            return hit[1]
    parts = vob_parts(path) or [path]
    info = {'duration': 0.0, 'video': None, 'audio': [], 'subs': [], 'container': os.path.splitext(path)[1].lower()}
    for i, part in enumerate(parts):
        try:
            out = subprocess.run(['ffprobe', '-v', 'quiet', '-print_format', 'json', '-show_format', '-show_streams', part],
                                 capture_output=True, text=True, timeout=15).stdout
            d = json.loads(out or '{}')
        except Exception:
            continue
        info['duration'] += float((d.get('format') or {}).get('duration') or 0)
        if i:
            continue
        for st in d.get('streams', []):
            tags = st.get('tags') or {}
            lang = (tags.get('language') or 'und').lower()
            t = st.get('codec_type')
            if t == 'video' and not info['video'] and (st.get('disposition') or {}).get('attached_pic') != 1:
                info['video'] = {'codec': (st.get('codec_name') or '').lower(), 'width': st.get('width'),
                                 'height': st.get('height')}
            elif t == 'audio':
                info['audio'].append({'index': len(info['audio']), 'codec': (st.get('codec_name') or '').lower(),
                                      'lang': lang, 'channels': st.get('channels') or 2,
                                      'layout': (st.get('channel_layout') or '').lower(),
                                      'title': tags.get('title') or '',
                                      'label': _track_label(lang, tags.get('title'), st.get('channels'))})
            elif t == 'subtitle':
                codec = (st.get('codec_name') or '').lower()
                info['subs'].append({'index': len(info['subs']), 'codec': codec, 'lang': lang,
                                     'title': tags.get('title') or '', 'text': codec in TEXT_SUBS,
                                     'label': _track_label(lang, tags.get('title'))})
    v = (info['video'] or {}).get('codec')
    a = info['audio'][0]['codec'] if info['audio'] else 'aac'
    info['direct'] = (info['container'] in ('.mp4', '.m4v', '.webm') and v in BROWSER_VIDEO and a in BROWSER_AUDIO
                      and not vob_parts(path))
    if info['duration'] > 0 and info['video']:
        with _probe_lock:
            _probe_cache[path] = (key, info)
    return info


def _track_label(lang, title=None, channels=None):
    name = LANG_NAMES.get(lang, lang.upper() if lang else '')
    title = (title or '').strip()
    if len(title) > 32 or re.search(r'encoded|www\.|\.com|\.org|x26[45]|S\d{2}E\d{2}|\d{3,4}p|\w\.\w+\.', title, re.I):
        title = ''
    bits = [b for b in (name, title) if b]
    label = ' · '.join(dict.fromkeys(bits)) or 'Varsayılan'
    if channels and channels > 2:
        label += ' (5.1)' if channels == 6 else f' ({channels}ch)'
    return label


# Channel order of the common surround layouts, as ffmpeg names them (ffprobe reports the same names).
LAYOUTS = {
    '3.0': 'FL FR FC', '3.1': 'FL FR FC LFE', '4.0': 'FL FR FC BC', '4.1': 'FL FR FC LFE BC',
    '5.0': 'FL FR FC BL BR', '5.0(side)': 'FL FR FC SL SR', '5.1': 'FL FR FC LFE BL BR', '5.1(side)': 'FL FR FC LFE SL SR',
    '6.0': 'FL FR FC BC SL SR', '6.1': 'FL FR FC LFE BC SL SR', '6.1(back)': 'FL FR FC LFE BL BR BC',
    '7.0': 'FL FR FC BL BR SL SR', '7.1': 'FL FR FC LFE BL BR SL SR', '7.1(wide)': 'FL FR FC LFE BL BR FLC FRC',
    '7.1(wide-side)': 'FL FR FC LFE FLC FRC SL SR',
}
# Unnamed 6/8-channel tracks come out of ffmpeg's decoders in the standard 5.1 / 7.1 order.
UNNAMED = {6: 'FL FR FC LFE SL SR', 8: 'FL FR FC LFE BL BR SL SR'}
VOICE_WEIGHTS = {'FC': 1.0, 'FL': 0.6, 'FLC': 0.6, 'SL': 0.4, 'BL': 0.4, 'BC': 0.3, 'LFE': 0.3}
MIRROR = {'FL': 'FR', 'FLC': 'FRC', 'SL': 'SR', 'BL': 'BR'}


def voice_downmix(track):
    """A stereo pan filter that keeps dialogue clear, for a surround track. Films put speech on the centre channel,
    and some browsers (the Tesla's) play a surround track through two speakers by keeping only front left/right:
    the speech nearly disappears while music and effects stay. Here the centre gets the most weight, the other
    channels less, and '<' scales each side down so loud scenes don't clip. None when the track has no centre."""
    layout = track.get('layout') or ''
    names, by_index = LAYOUTS.get(layout), False
    if not names and layout in ('', 'unknown'):
        names, by_index = UNNAMED.get(track.get('channels')), True
    chans = (names or '').split()
    if 'FC' not in chans:
        return None
    ref = (lambda n: f'c{chans.index(n)}') if by_index else (lambda n: n)
    sides = []
    for out, mirror in (('FL', {}), ('FR', MIRROR)):
        terms = [f'{w}*{ref(mirror.get(n, n))}' for n, w in VOICE_WEIGHTS.items() if mirror.get(n, n) in chans]
        sides.append(f"{out}<{'+'.join(terms)}")
    return 'pan=stereo|' + '|'.join(sides)


# Films are mixed quiet with a wide range (speech often 20 dB under the loud scenes); car radio is loud and even.
# In the Tesla the film then sounds weak next to the radio. The first compressor lifts quiet passages by about
# 15 dB and holds loud ones down; the second catches peaks so loud scenes don't clip. Neither looks ahead, so they
# add no delay and keep the sound in sync (dynaudnorm and loudnorm buffer whole seconds). alimiter is avoided on
# purpose: its auto-level option changed between ffmpeg 4.4 (the server) and newer builds.
LOUDER = ('acompressor=threshold=0.05:ratio=4:knee=4:attack=5:release=250:makeup=6,'
          'acompressor=threshold=0.5:ratio=20:attack=0.5:release=50')


def _audio_args(track, copy_ok, voice):
    """Audio codec options: a copy when the browser can play the track as it is, otherwise stereo AAC. With voice
    (the Tesla mode), every track is made louder and evener, and surround tracks also get the dialogue-friendly
    downmix instead of a straight copy or ffmpeg's default downmix."""
    if voice:
        pan = voice_downmix(track) if (track.get('channels') or 2) > 2 else None
        return ['-af', ','.join(f for f in (pan, LOUDER) if f), '-c:a', 'aac', '-b:a', '192k', '-ac', '2']
    if copy_ok:
        return ['-c:a', 'copy']
    return ['-c:a', 'aac', '-b:a', '192k', '-ac', '2']


def _transcode_cmd(path, start, audio, input_opts=(), q=0, hevc_ok=False):
    """ffmpeg command up to the audio codec (input, mapping, H.264/HEVC video); returns it with the source audio codec.
    q (720 / 480) scales the picture down and caps its bitrate for slow connections."""
    info = probe(path)
    v = (info['video'] or {}).get('codec', 'h264')
    width = quality_width(info, q)
    copy = (v == 'h264' or (hevc_ok and v in ('hevc', 'h265'))) and not width
    tracks = info['audio']
    audio = audio if 0 <= audio < len(tracks) else 0
    parts = vob_parts(path)
    cmd = ['ffmpeg', '-hide_banner', '-nostdin', '-loglevel', 'error']
    if not copy and has_vaapi():
        cmd += ['-vaapi_device', '/dev/dri/renderD128']
    if start > 0:
        # A copied video stream can only start at the keyframe before the seek point. Without -noaccurate_seek an
        # encoded audio track starts exactly at the seek point instead, and older ffmpeg (4.4 on the server) then
        # plays the sound up to one keyframe gap (several seconds) ahead of the picture.
        cmd += (['-noaccurate_seek'] if copy else []) + ['-ss', f"{start:.2f}"]
    cmd += ['-fflags', '+genpts', *input_opts, '-i', ('concat:' + '|'.join(parts)) if parts else path, '-map', '0:v:0', '-map', f'0:a:{audio}?']
    if copy:
        cmd += ['-c:v', 'copy'] + (['-tag:v', 'hvc1'] if v in ('hevc', 'h265') else [])
    elif has_vaapi():
        scale = f',scale_vaapi=w={width}:h=-2' if width else ''
        cmd += ['-vf', f'format=nv12,hwupload{scale}', '-c:v', 'h264_vaapi']
    else:
        # On 4 ARM cores without hardware encoding, ultrafast + fast_bilinear keeps 10-bit x265 transcodes safely above 1x.
        cmd += (['-vf', f'scale={width}:-2:flags=fast_bilinear'] if width else []) + \
               ['-c:v', 'libx264', '-preset', 'ultrafast', '-crf', '23', '-g', '48', '-pix_fmt', 'yuv420p']
    if not copy:
        rate = QUALITY[q][1] if width else '6000k'
        cmd += ['-maxrate', rate, '-bufsize', str(int(rate[:-1]) * 2) + 'k']
    return cmd, (tracks[audio] if tracks else {'codec': 'aac', 'channels': 2})


def stream(path, start=0.0, audio=0, voice=False, q=0, hevc_ok=False):
    """Live transcode as fragmented MP4, or None when the picture must be re-encoded and the server is busy."""
    encode = needs_encode(probe(path), q, hevc_ok=hevc_ok)
    if encode and encoders_busy():
        return None
    cmd, track = _transcode_cmd(path, start, audio, q=q, hevc_ok=hevc_ok)
    args = _audio_args(track, track['codec'] in ('aac', 'mp3'), voice)
    if args[-1] == 'copy' and track['codec'] == 'aac':
        args += ['-bsf:a', 'aac_adtstoasc']
    cmd += args
    cmd += ['-sn', '-movflags', 'frag_keyframe+empty_moov+default_base_moof', '-f', 'mp4', 'pipe:1']

    def generate():
        p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, bufsize=0)
        if encode:
            _track_encoder(p)
        try:
            while True:
                chunk = p.stdout.read(262144)
                if not chunk:
                    break
                yield chunk
        finally:
            p.kill()
            p.wait()

    r = Response(generate(), mimetype='video/mp4')
    r.headers['Cache-Control'] = 'no-store'
    return r


# ---------------------------------------------------------------- HLS (iOS / Safari)
# Apple's WebKit only plays progressive video it can fetch with byte ranges, which a live ffmpeg pipe can't offer.
# For those clients the same transcode is segmented into an HLS event playlist on disk instead.

HLS_DIR = os.path.join(CACHE_DIR, 'hls')
HLS_IDLE = 600
HLS_MAX = 8
HLS_FILE = re.compile(r'^(index\.m3u8|seg\d{5}\.ts)$')
_hls = {}
_hls_lock = threading.Lock()
_hls_reaper = None
shutil.rmtree(HLS_DIR, ignore_errors=True)


def _hls_kill(sid):
    s = _hls.pop(sid, None)
    if s:
        s['proc'].kill()
        s['proc'].wait()
        shutil.rmtree(s['dir'], ignore_errors=True)


def _hls_reap():
    while True:
        time.sleep(30)
        with _hls_lock:
            for sid, s in list(_hls.items()):
                if time.time() - s['last'] > HLS_IDLE:
                    _hls_kill(sid)


def _hls_ready(s):
    try:
        with open(os.path.join(s['dir'], 'index.m3u8')) as f:
            return '.ts' in f.read()
    except OSError:
        return False


_readrate_opts = None


def _hls_input_opts():
    """Read-rate limits for the HLS encoder, as far as this ffmpeg knows them: -readrate came in ffmpeg 5,
    -readrate_initial_burst in 6.1. Older builds (Ubuntu 22.04 ships 4.4) reject unknown options and play nothing."""
    global _readrate_opts
    if _readrate_opts is None:
        try:
            out = subprocess.run(['ffmpeg', '-hide_banner', '-h', 'full'], capture_output=True, text=True, timeout=10).stdout
        except Exception:
            out = ''
        opts = []
        if '-readrate ' in out:
            opts += ['-readrate', '4']
            if '-readrate_initial_burst' in out:
                opts += ['-readrate_initial_burst', '60']
        _readrate_opts = tuple(opts)
    return _readrate_opts


def hls_start(path, start=0.0, audio=0, client='', voice=False, q=0, hevc_ok=False):
    """Starts (or reuses) a segmenting session and returns its id once the first segment exists. Returns 'busy'
    when the picture must be re-encoded and the server already runs as many encodes as it can."""
    global _hls_reaper
    sid = hashlib.sha1(f"{client}|{path}|{start:.1f}|{audio}|{int(voice)}|{q}|{int(hevc_ok)}".encode()).hexdigest()[:20]
    with _hls_lock:
        if _hls_reaper is None:
            _hls_reaper = threading.Thread(target=_hls_reap, daemon=True)
            _hls_reaper.start()
        s = _hls.get(sid)
        if not s:
            for other in [k for k, o in _hls.items() if client and o['client'] == client]:
                _hls_kill(other)
            encode = needs_encode(probe(path), q, hevc_ok=hevc_ok)
            if encode and encoders_busy():
                return 'busy'
            for old in sorted(_hls, key=lambda k: _hls[k]['last'])[:max(0, len(_hls) - HLS_MAX + 1)]:
                _hls_kill(old)
            d = os.path.join(HLS_DIR, sid)
            shutil.rmtree(d, ignore_errors=True)
            os.makedirs(d)
            # Burst the first minute for a quick start, then stay a few times ahead of playback.
            cmd, track = _transcode_cmd(path, start, audio, _hls_input_opts(), q, hevc_ok=hevc_ok)
            cmd += _audio_args(track, track['codec'] == 'aac', voice)
            cmd += ['-sn', '-avoid_negative_ts', 'make_zero', '-f', 'hls', '-hls_time', '4', '-hls_init_time', '1', '-hls_list_size', '0',
                    '-hls_playlist_type', 'event', '-hls_flags', 'independent_segments+temp_file',
                    '-hls_segment_filename', os.path.join(d, 'seg%05d.ts'), os.path.join(d, 'index.m3u8')]
            proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            if encode:
                _track_encoder(proc)
            s = _hls[sid] = {'proc': proc, 'dir': d, 'client': client, 'last': time.time()}
        s['last'] = time.time()
    deadline = time.time() + 25
    while not _hls_ready(s):
        if s['proc'].poll() is not None or time.time() > deadline:
            if not _hls_ready(s):
                with _hls_lock:
                    _hls_kill(sid)
                return None
        time.sleep(0.05)
    return sid


def hls_stop(client, sid):
    with _hls_lock:
        if sid in _hls and _hls[sid]['client'] == client:
            _hls_kill(sid)


def hls_file(sid, name):
    if not HLS_FILE.match(name):
        return None
    with _hls_lock:
        s = _hls.get(sid)
        if not s:
            return None
        s['last'] = time.time()
    p = os.path.join(s['dir'], name)
    return p if os.path.exists(p) else None


# ---------------------------------------------------------------- images

def thumbnail(src, width):
    """Resized JPEG copy of a local image, cached by source path + mtime."""
    try:
        st = os.stat(src)
    except OSError:
        return None
    key = hashlib.sha1(f"{src}|{st.st_mtime}|{st.st_size}|{width}".encode()).hexdigest()
    dest = os.path.join(THUMBS_DIR, f"{key}.jpg")
    if os.path.exists(dest):
        return dest
    try:
        from PIL import Image
        with Image.open(src) as im:
            im = im.convert('RGB')
            if im.width > width:
                im = im.resize((width, round(im.height * width / im.width)), Image.LANCZOS)
            tmp = dest + '.part'
            im.save(tmp, 'JPEG', quality=84, optimize=True, progressive=True)
            os.replace(tmp, dest)
        return dest
    except Exception:
        return src


# Image requests are served by the same worker threads as video streams. Without internet (VPN reconnects etc.) a
# retrying download could hold a thread for a minute and starve playback, so these fetches fail fast, run at most
# a few at a time and are not retried for a while after a failure.
_img_http = requests.Session()
_img_http.headers.update({'User-Agent': USER_AGENT})
_img_slots = threading.BoundedSemaphore(4)
_img_failed = {}
_img_lock = threading.Lock()
IMG_RETRY_AFTER = 300


def _fetch_image(url, dest):
    try:
        r = _img_http.get(url, timeout=(3, 8))
        if r.status_code == 200 and len(r.content) > 1000:
            tmp = f"{dest}.{threading.get_ident()}.part"
            with open(tmp, 'wb') as f:
                f.write(r.content)
            os.replace(tmp, dest)
            return True
    except (requests.RequestException, OSError):
        pass
    return False


def image_path(tmdb_path, size):
    """Where remote_image keeps its copy of a TMDb image."""
    return os.path.join(IMAGES_DIR, hashlib.sha1(f"{size}{tmdb_path}".encode()).hexdigest() + '.jpg')


def remote_image(tmdb_path, size='w1280'):
    if not tmdb_path:
        return None
    dest = image_path(tmdb_path, size)
    name = os.path.basename(dest)
    if os.path.exists(dest):
        return dest
    with _img_lock:
        if time.time() - _img_failed.get(name, 0) < IMG_RETRY_AFTER:
            return None
    if not _img_slots.acquire(timeout=2):
        return None
    try:
        if os.path.exists(dest) or _fetch_image(f"{TMDB_IMG}{size}{tmdb_path}", dest):
            return dest
    finally:
        _img_slots.release()
    with _img_lock:
        _img_failed[name] = time.time()
    return None
