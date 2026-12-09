import hashlib
import json
import os
import re
import struct
import subprocess
import threading
import time
import zlib

import requests

from .config import OPENSUBTITLES_API_KEY, SUBS_DIR, TMDB_KEY, USER_AGENT
from .names import vob_parts

SUB_EXTS = ('.srt', '.vtt', '.sub', '.ass', '.ssa')
OS_HEADERS = {'Api-Key': OPENSUBTITLES_API_KEY, 'Content-Type': 'application/json', 'User-Agent': USER_AGENT}


def local_subtitles(video_path):
    folder, fname = os.path.split(video_path)
    base = os.path.splitext(fname)[0].lower()
    search_dirs = [folder]
    for sub_dir in ('Subs', 'subs', 'Subtitles', 'subtitles'):
        cand = os.path.join(folder, sub_dir)
        if os.path.isdir(cand):
            search_dirs.append(cand)
    try:
        videos = [f for f in os.listdir(folder) if os.path.splitext(f)[1].lower() in
                  ('.mp4', '.mkv', '.avi', '.ts', '.mov', '.m4v', '.wmv', '.webm', '.mpg', '.mpeg', '.vob')]
    except OSError:
        return []
    matches = []
    for d in search_dirs:
        try:
            files = sorted(f for f in os.listdir(d) if f.lower().endswith(SUB_EXTS) and not f.startswith('._'))
        except OSError:
            continue
        if d == folder:
            direct = [f for f in files if f.lower().startswith(base)]
            if not direct and (len(videos) <= 1 or vob_parts(video_path)):
                direct = files
            matches.extend((d, f) for f in direct)
        elif len(videos) <= 1:
            matches.extend((d, f) for f in files)
    out = []
    for i, (d, f) in enumerate(matches):
        stem = os.path.splitext(f)[0]
        rest = stem[len(base):].strip('._- ').lower() if stem.lower().startswith(base) else stem.strip('._- ').lower()
        tail = rest.split('.')[-1] if '.' in rest else rest
        label = {'tr': 'Türkçe', 'tur': 'Türkçe', 'turkish': 'Türkçe', 'en': 'İngilizce', 'eng': 'İngilizce',
                 'english': 'İngilizce'}.get(tail, rest.upper() if rest else ('Yerel altyazı' if len(matches) == 1 else f))
        lang = 'tr' if label == 'Türkçe' else ('en' if label == 'İngilizce' else '')
        out.append({'index': i, 'path': os.path.join(d, f), 'label': label, 'lang': lang})
    out.sort(key=lambda s: (s['lang'] != 'tr', s['index']))
    for i, s in enumerate(out):
        s['index'] = i
    return out


_MOJIBAKE_MARKERS = ('Ã§', 'Ã¶', 'Ã¼', 'Ä±', 'ÄŸ', 'ÅŸ', 'Ã‡', 'Ã–', 'Ãœ', 'Ä°', 'Äž', 'Åž', 'Ã¢')


def fix_mojibake(text):
    if not any(m in text for m in _MOJIBAKE_MARKERS):
        return text
    for enc in ('latin-1', 'cp1252'):
        try:
            fixed = text.encode(enc).decode('utf-8')
            if not any(m in fixed for m in _MOJIBAKE_MARKERS):
                return fixed
        except (UnicodeEncodeError, UnicodeDecodeError):
            continue
    return text


def decode_text(data):
    for enc in ('utf-8-sig', 'cp1254', 'latin-1'):
        try:
            return fix_mojibake(data.decode(enc))
        except UnicodeDecodeError:
            continue
    return fix_mojibake(data.decode('latin-1', errors='ignore'))


def to_vtt(text):
    text = text.replace('\r\n', '\n').replace('\r', '\n')
    if text.lstrip().startswith('WEBVTT'):
        return text
    if re.search(r'^\[Script Info\]', text, re.M):
        return ass_to_vtt(text)
    return "WEBVTT\n\n" + re.sub(r'(\d{1,2}:\d{2}:\d{2}),(\d{3})', r'\1.\2', text)


def ass_to_vtt(text):
    out = ["WEBVTT", ""]
    fmt = None
    for line in text.split('\n'):
        if line.startswith('Format:') and fmt is None and 'Start' in line:
            fmt = [x.strip().lower() for x in line[7:].split(',')]
        elif line.startswith('Dialogue:') and fmt:
            vals = line[9:].split(',', len(fmt) - 1)
            row = dict(zip(fmt, vals))

            def ts(v):
                h, m, s = v.strip().split(':')
                return f"{int(h):02d}:{int(m):02d}:{float(s):06.3f}"
            body = re.sub(r'\{[^}]*\}', '', row.get('text', '')).replace('\\N', '\n').replace('\\n', '\n')
            out += [f"{ts(row['start'])} --> {ts(row['end'])}", body.strip(), ""]
    return '\n'.join(out)


def read_subtitle(path):
    with open(path, 'rb') as f:
        return to_vtt(decode_text(f.read()))


def extract_embedded(path, index):
    st = os.stat(path)
    key = hashlib.sha1(f"{path}|{st.st_mtime}|{index}".encode()).hexdigest()
    dest = os.path.join(SUBS_DIR, key + '.vtt')
    if os.path.exists(dest):
        with open(dest, encoding='utf-8') as f:
            return f.read()
    out = subprocess.run(['ffmpeg', '-v', 'error', '-nostdin', '-i', path, '-map', f'0:s:{index}', '-f', 'webvtt', 'pipe:1'],
                         capture_output=True, timeout=180).stdout
    if not out:
        return None
    text = decode_text(out)
    with open(dest, 'w', encoding='utf-8') as f:
        f.write(text)
    return text


def opensubtitles_hash(path):
    size = os.path.getsize(path)
    if size < 131072:
        return None
    h = size
    with open(path, 'rb') as f:
        for off in (0, size - 65536):
            f.seek(off)
            h = (h + sum(struct.unpack('<8192Q', f.read(65536)))) & 0xFFFFFFFFFFFFFFFF
    return f"{h:016x}"


_imdb_cache = {}
_url_lock = threading.Lock()
_stremio_urls = {}


def _url_map_path():
    return os.path.join(SUBS_DIR, 'stremio_urls.json')


def _remember_url(fid, url):
    with _url_lock:
        _stremio_urls[int(fid)] = url
        try:
            path = _url_map_path()
            data = {}
            if os.path.exists(path):
                with open(path, encoding='utf-8') as f:
                    data = json.load(f)
            if len(data) > 2000:
                data = dict(list(data.items())[-1000:])
            data[str(int(fid))] = url
            with open(path, 'w', encoding='utf-8') as f:
                json.dump(data, f)
        except Exception:
            pass


def _lookup_url(fid):
    key = int(fid)
    with _url_lock:
        if key in _stremio_urls:
            return _stremio_urls[key]
        try:
            path = _url_map_path()
            if os.path.exists(path):
                with open(path, encoding='utf-8') as f:
                    data = json.load(f)
                for k, v in data.items():
                    _stremio_urls[int(k)] = v
                return _stremio_urls.get(key)
        except Exception:
            pass
    return None


def _resolve_imdb_id(ids):
    if not ids:
        return None
    raw = ids.get('imdb_id')
    if raw:
        s = str(raw).strip()
        if s.startswith('tt'):
            return s
        if s.isdigit():
            return f"tt{int(s):07d}"
    kind = 'tv' if ids.get('parent_tmdb_id') else ('movie' if ids.get('tmdb_id') else None)
    tid = ids.get('parent_tmdb_id') or ids.get('tmdb_id')
    if not kind or not tid or not TMDB_KEY:
        return None
    ck = (kind, int(tid))
    if ck in _imdb_cache:
        return _imdb_cache[ck]
    try:
        r = requests.get(f"https://api.themoviedb.org/3/{kind}/{tid}/external_ids",
                         params={'api_key': TMDB_KEY}, timeout=6)
        if r.status_code == 200:
            imdb = r.json().get('imdb_id') or None
            _imdb_cache[ck] = imdb
            return imdb
    except requests.RequestException:
        pass
    return None


def _stremio_candidates(ids):
    imdb = _resolve_imdb_id(ids)
    if not imdb:
        return []
    if ids.get('season_number') is not None and ids.get('episode_number') is not None:
        ep_url = f"https://opensubtitles-v3.strem.io/subtitles/series/{imdb}:{int(ids['season_number'])}:{int(ids['episode_number'])}.json"
    else:
        ep_url = f"https://opensubtitles-v3.strem.io/subtitles/movie/{imdb}.json"
    try:
        r = requests.get(ep_url, timeout=8)
        if r.status_code != 200:
            return []
        subs = r.json().get('subtitles') or []
    except (requests.RequestException, ValueError):
        return []
    out = []
    for item in subs:
        raw_lang = (item.get('lang') or '').lower()
        lang = 'tr' if raw_lang in ('tur', 'tr') else ('en' if raw_lang in ('eng', 'en') else None)
        url = item.get('url')
        if not lang or not url:
            continue
        fid = 2_000_000_000 + (zlib.crc32(url.encode('utf-8')) % 1_000_000_000)
        _remember_url(fid, url)
        release = item.get('movieReleaseName') or item.get('subtitleFileName') or ''
        out.append({'file_id': fid, 'lang': lang, 'release': release,
                    'downloads': 1, 'match': 'OSv3',
                    'title': f"[OSv3] {lang} - {release}", 'url': url})
    return out


def search_online(path, query, ids=None):
    results, seen = [], set()

    for s in _stremio_candidates(ids):
        if s['file_id'] in seen:
            continue
        seen.add(s['file_id'])
        results.append({k: v for k, v in s.items() if k != 'url'})

    def collect(params, tag):
        if not OPENSUBTITLES_API_KEY:
            return
        try:
            r = requests.get("https://api.opensubtitles.com/api/v1/subtitles", params=params, headers=OS_HEADERS, timeout=10)
            if r.status_code != 200:
                return
            for item in r.json().get('data', []):
                attr = item['attributes']
                if attr.get('language') not in ('tr', 'en') or not attr.get('files'):
                    continue
                fid = attr['files'][0]['file_id']
                if fid in seen:
                    continue
                seen.add(fid)
                results.append({'file_id': fid, 'lang': attr['language'], 'release': attr.get('release') or '',
                                'downloads': attr.get('download_count') or 0, 'match': tag,
                                'title': f"[{tag}] {attr['language']} - {attr.get('release') or ''}"})
        except (requests.RequestException, ValueError, KeyError):
            pass

    try:
        mh = opensubtitles_hash(path)
    except OSError:
        mh = None
    if mh:
        collect({'moviehash': mh, 'languages': 'tr,en'}, 'HASH')
    if len(results) < 5 and query:
        collect({'query': query, 'languages': 'tr,en'}, 'ISIM')
    results.sort(key=lambda x: (x['match'] not in ('HASH', 'OSv3'), x['lang'] != 'tr', -x['downloads']))
    return results


def download_online(file_id):
    cache_path = os.path.join(SUBS_DIR, f"dl-{int(file_id)}.vtt")
    if os.path.exists(cache_path):
        with open(cache_path, encoding='utf-8') as f:
            cached = f.read()
        if cached and '-->' in cached:
            return cached

    direct_url = _lookup_url(file_id)
    if direct_url:
        r = requests.get(direct_url, timeout=15)
        if r.status_code != 200 or not r.content:
            return None
        vtt = to_vtt(decode_text(r.content))
    else:
        if not OPENSUBTITLES_API_KEY:
            return None
        r = requests.post("https://api.opensubtitles.com/api/v1/download", headers=OS_HEADERS,
                          json={'file_id': file_id}, timeout=10)
        if r.status_code != 200:
            return None
        link = r.json().get('link')
        if not link:
            return None
        vtt = to_vtt(decode_text(requests.get(link, timeout=15).content))

    if vtt and '-->' in vtt:
        try:
            with open(cache_path, 'w', encoding='utf-8') as f:
                f.write(vtt)
        except OSError:
            pass
    return vtt


# Automatic Turkish subtitles for library videos that have none. The free OpenSubtitles plan allows only a few
# downloads a day, so each video is fetched once and kept in SUBS_DIR; later plays, also offline ones, read the file.
AUTO_RETRY = 3 * 86400  # after "nothing in Turkish", look again in three days
_auto_lock = threading.Lock()


def _auto_paths(path):
    key = hashlib.sha1(f"{path}|{os.path.getsize(path)}".encode()).hexdigest()
    base = os.path.join(SUBS_DIR, 'auto-' + key)
    return base + '.vtt', base + '.none'


def auto_cached(path):
    try:
        vtt = _auto_paths(path)[0]
    except OSError:
        return None
    if os.path.exists(vtt):
        with open(vtt, encoding='utf-8') as f:
            return f.read()
    return None


def _turkish_candidates(path, ids, query):
    """Turkish results, best first: same file (hash), then same title by TMDb/IMDb id, then by name.
    Returns None when OpenSubtitles could not be reached, so being offline is not taken for "no subtitle"."""
    found, seen, reached = [], set(), False

    def collect(params, rank):
        nonlocal reached
        params = dict(sorted({**params, 'languages': 'tr'}.items()))
        try:
            r = requests.get("https://api.opensubtitles.com/api/v1/subtitles", params=params, headers=OS_HEADERS, timeout=8)
        except requests.RequestException:
            return
        if r.status_code != 200:
            return
        reached = True
        try:
            data = r.json().get('data', [])
        except ValueError:
            return
        for item in data:
            attr = item.get('attributes') or {}
            if attr.get('language') != 'tr' or not attr.get('files'):
                continue
            fid = attr['files'][0].get('file_id')
            if not fid or fid in seen:
                continue
            seen.add(fid)
            machine = bool(attr.get('machine_translated') or attr.get('ai_translated'))
            rank_ = 0 if rank == 0 or attr.get('moviehash_match') else rank
            found.append((rank_, machine, -(attr.get('download_count') or 0), fid, attr.get('release') or ''))

    try:
        mh = opensubtitles_hash(path)
    except OSError:
        mh = None
    if mh:
        collect({'moviehash': mh}, 0)
    if ids:
        collect(ids, 1)
    if not found and query:
        collect({'query': query}, 2)
    if not reached:
        return None
    return sorted(found)


def auto_turkish(path, ids, query):
    """The video's Turkish subtitle as (vtt, label), downloading it once if needed; None if there is none
    (or no internet, quota used up)."""
    try:
        vtt_path, none_path = _auto_paths(path)
    except OSError:
        return None
    with _auto_lock:  # two devices starting the same video must not spend two downloads
        cached = auto_cached(path)
        if cached:
            return cached, 'Türkçe (internet)'
        try:
            if time.time() - os.path.getmtime(none_path) < AUTO_RETRY:
                return None
        except OSError:
            pass
        for s in [x for x in _stremio_candidates(ids) if x['lang'] == 'tr'][:2]:
            try:
                vtt = download_online(s['file_id'])
            except (requests.RequestException, ValueError):
                vtt = None
            if vtt and '-->' in vtt:
                with open(vtt_path, 'w', encoding='utf-8') as f:
                    f.write(vtt)
                return vtt, 'Türkçe (internet)'
        if not OPENSUBTITLES_API_KEY:
            return None
        cands = _turkish_candidates(path, ids, query)
        if cands is None:
            return None
        if not cands:
            open(none_path, 'w').close()
            return None
        for _, _, _, fid, release in cands[:2]:
            try:
                vtt = download_online(fid)
            except (requests.RequestException, ValueError):
                vtt = None
            if vtt and '-->' in vtt:
                with open(vtt_path, 'w', encoding='utf-8') as f:
                    f.write(vtt)
                return vtt, 'Türkçe (internet)'
        return None
