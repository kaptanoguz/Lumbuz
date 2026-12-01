"""Dizi takibi (HolyArrs tarzı sezon takibi).

Takip edilen bir dizinin TMDb'deki yayınlanmış bölümleri kütüphanedeki bölümlerle karşılaştırılır; eksik olanlar için
Compass'ın arama servisinde (Jackett) torrent aranır ve en iyi sürüm Compass'a indirmeye gönderilir. Compass indirme
bitince dosyayı Drive'a taşır ve Lumbuz kütüphanesi onu görür. Her bölüm için tek seferde bir indirme gönderilir;
3 günde kütüphaneye düşmezse yeniden denenir.
"""
import json
import os
import re
import threading
import time
from datetime import date, datetime

import requests

from . import metadata
from .db import session

COMPASS = os.environ.get('LUMBUZ_COMPASS_URL', 'http://127.0.0.1:8085')
CHECK_EVERY = 6 * 3600          # otomatik tarama aralığı
REGRAB_AFTER = 3 * 24 * 3600    # gönderilen indirme bu sürede gelmezse tekrar dene
PACK_MIN = 3                    # bir sezonda bu kadar bölüm eksikse önce sezon paketi aranır

_lock = threading.Lock()
_running = False

SCHEMA = """
CREATE TABLE IF NOT EXISTS follows (
    tmdb_id INTEGER PRIMARY KEY, title TEXT, original_title TEXT, year TEXT, poster TEXT,
    monitor TEXT DEFAULT 'new', added_at REAL, last_check REAL, status TEXT DEFAULT '', next_air TEXT DEFAULT '',
    enabled INTEGER DEFAULT 1
);
CREATE TABLE IF NOT EXISTS follow_grabs (
    tmdb_id INTEGER NOT NULL, season INTEGER NOT NULL, episode INTEGER NOT NULL, release TEXT, at REAL,
    PRIMARY KEY (tmdb_id, season, episode)
);
"""


def ensure():
    with session() as c:
        c.executescript(SCHEMA)


# ---------------------------------------------------------------- follow list

def _row(r):
    return {'tmdb_id': r['tmdb_id'], 'title': r['title'], 'original_title': r['original_title'], 'year': r['year'],
            'poster': r['poster'], 'monitor': r['monitor'], 'added_at': r['added_at'], 'last_check': r['last_check'],
            'status': r['status'] or '', 'next_air': r['next_air'] or '', 'enabled': bool(r['enabled'])}


def listing():
    with session() as c:
        return [_row(r) for r in c.execute("SELECT * FROM follows ORDER BY added_at DESC")]


def tmdb_of_local(sid):
    with session() as c:
        r = c.execute("SELECT tmdb_id FROM series WHERE id = ?", (sid,)).fetchone()
    return r['tmdb_id'] if r else None


def follow(tmdb_id, monitor='new'):
    """Diziyi takibe alır. monitor: 'new' = bundan sonra yayınlanacak bölümler, 'all' = eksik tüm bölümler."""
    if monitor not in ('new', 'all'):
        monitor = 'new'
    d = metadata.tmdb(f"/tv/{tmdb_id}", language='en-US')
    if not d:
        raise ValueError('Dizi TMDb\'de bulunamadı.')
    tr = metadata.tmdb(f"/tv/{tmdb_id}") or {}
    title = tr.get('name') or d.get('name') or ''
    ymatch = re.match(r'\d{4}', d.get('first_air_date') or '')
    with session() as c:
        c.execute("INSERT INTO follows (tmdb_id, title, original_title, year, poster, monitor, added_at, enabled) "
                  "VALUES (?, ?, ?, ?, ?, ?, ?, 1) ON CONFLICT(tmdb_id) DO UPDATE SET monitor = excluded.monitor, "
                  "enabled = 1, title = excluded.title, original_title = excluded.original_title, poster = excluded.poster",
                  (tmdb_id, title, d.get('original_name') or d.get('name') or '', ymatch.group(0) if ymatch else '',
                   d.get('poster_path') or '', monitor, time.time()))
    check_async(tmdb_id)
    return True


def unfollow(tmdb_id):
    with session() as c:
        c.execute("DELETE FROM follows WHERE tmdb_id = ?", (tmdb_id,))
        c.execute("DELETE FROM follow_grabs WHERE tmdb_id = ?", (tmdb_id,))


# ---------------------------------------------------------------- Compass

_token = {'v': '', 'at': 0}


def _compass_token(force=False):
    if _token['v'] and not force and time.time() - _token['at'] < 600:
        return _token['v']
    r = requests.get(COMPASS + '/', timeout=8)
    m = re.search(r'name="app-token"\s+content="([a-f0-9]+)"', r.text)
    if not m:
        raise RuntimeError('Compass anahtarı okunamadı')
    _token.update(v=m.group(1), at=time.time())
    return _token['v']


def _compass(method, path, **kw):
    timeout = kw.pop('timeout', 40)
    for attempt in (0, 1):
        r = requests.request(method, COMPASS + path, headers={'x-app-token': _compass_token(force=bool(attempt))},
                             timeout=timeout, **kw)
        if r.status_code == 403 and not attempt:
            continue
        return r
    return r


def _search(q):
    r = _compass('GET', '/api/search', params={'q': q, 'category': 'tv'}, timeout=45)
    if r.status_code != 200:
        raise RuntimeError(f"Compass arama {r.status_code}")
    return r.json().get('results') or []


# ---------------------------------------------------------------- release matching

_STOP = {'the', 'a', 'an', 'of', 'and', 've'}


def _norm(s):
    s = (s or '').lower().replace('&amp;', ' and ').replace('&', ' and ')
    s = re.sub(r"['’`]", '', s)
    s = re.sub(r'[^a-z0-9ğüşıöçâîû]+', ' ', s)
    return ' '.join(w for w in s.split() if w not in _STOP)


def _ep_tag(season, ep):
    return re.compile(rf'(?<![a-z0-9])(?:s0*{season}[\s._-]*e0*{ep}|0*{season}x0*{ep})(?![0-9])', re.I)


def _season_tag(season):
    return re.compile(rf'(?<![a-z0-9])(?:s0*{season}(?![0-9e])|season[\s._-]*0*{season}(?![0-9]))', re.I)


_EP_ANY = re.compile(r'(?<![a-z0-9])s\d+[\s._-]*e\d+|(?<![a-z0-9])\d+x\d+(?![0-9])', re.I)
_BAD = re.compile(r'(?<![a-z0-9])(cam|hdcam|camrip|telesync|hdts|ts|tsrip|screener|scr)(?![a-z0-9])', re.I)


def _head_matches(title, tag_match, names):
    """Çıkış adının SxxExx'ten önceki kısmı dizi adını içeriyor mu (yıl etiketi yok sayılarak)."""
    head = _norm(re.sub(r'\b(19|20)\d{2}\b', ' ', title[:tag_match.start()]))
    for n in names:
        nn = _norm(re.sub(r'\b(19|20)\d{2}\b', ' ', n))
        if nn and (head == nn or head.endswith(" " + nn)):
            return True
    return False


def _score(r):
    t = r.get('title') or ''
    s = min(r.get('seeders') or 0, 300) * 0.5
    if re.search(r'1080p', t, re.I):
        s += 40
    elif re.search(r'720p', t, re.I):
        s += 15
    elif re.search(r'2160p|4k|uhd', t, re.I):
        s += 20
    if re.search(r'x265|hevc|h\.?265', t, re.I):
        s += 5
    if re.search(r'web[-. ]?(dl|rip)|bluray|hdtv', t, re.I):
        s += 8
    return s


def _pick(results, names, season, ep=None):
    """ep verilirse tek bölüm, verilmezse sezon paketi seçer."""
    best, best_s = None, -1
    tag = _ep_tag(season, ep) if ep is not None else _season_tag(season)
    for r in results:
        t = r.get('title') or ''
        if (r.get('seeders') or 0) < 1 or _BAD.search(t) or not (r.get('magnet') or r.get('torrentUrl')):
            continue
        m = tag.search(t)
        if not m:
            continue
        if ep is None and _EP_ANY.search(t):
            continue
        if not _head_matches(t, m, names):
            continue
        sc = _score(r)
        if sc > best_s:
            best, best_s = r, sc
    return best


def _send(r):
    body = {'title': r.get('title'), 'source': r.get('source') or 'Takip'}
    for k in ('magnet', 'torrentUrl', 'year'):
        if r.get(k):
            body[k] = r[k]
    resp = _compass('POST', '/api/downloads', json=body)
    if resp.status_code not in (200, 201):
        raise RuntimeError(f"Compass indirme {resp.status_code}: {resp.text[:120]}")


# ---------------------------------------------------------------- the check

def _have(c, tmdb_id):
    return {(r['season'], r['episode']) for r in c.execute(
        "SELECT e.season, e.episode FROM episodes e JOIN series s ON s.id = e.series_id WHERE s.tmdb_id = ?", (tmdb_id,))}


def _aired(tmdb_id, seasons):
    """{(season, episode): air_date} yalnız yayınlanmış bölümler."""
    out, today = {}, date.today().isoformat()
    for n in seasons:
        d = metadata.tmdb(f"/tv/{tmdb_id}/season/{n}", language='en-US')
        for e in (d or {}).get('episodes') or []:
            ad = e.get('air_date') or ''
            if ad and ad <= today and e.get('episode_number'):
                out[(n, e['episode_number'])] = ad
    return out


def check(tmdb_id):
    """Tek diziyi tarar. (durum metni) döndürür ve follows tablosuna yazar."""
    with session() as c:
        f = c.execute("SELECT * FROM follows WHERE tmdb_id = ?", (tmdb_id,)).fetchone()
    if not f or not f['enabled']:
        return ''
    status, next_air = '', ''
    try:
        d = metadata.tmdb(f"/tv/{tmdb_id}", language='en-US')
        if not d:
            raise RuntimeError('TMDb\'de bulunamadı')
        ne = d.get('next_episode_to_air') or {}
        if ne.get('air_date'):
            next_air = f"{ne['air_date']}|S{ne.get('season_number', 0):02d}E{ne.get('episode_number', 0):02d}"
        nums = sorted(s['season_number'] for s in d.get('seasons') or [] if s.get('season_number', 0) > 0)
        if f['monitor'] != 'all':
            nums = nums[-2:]
        aired = _aired(tmdb_id, nums)
        floor = datetime.fromtimestamp(f['added_at'] or 0).date().isoformat() if f['monitor'] != 'all' else ''
        names = [n for n in dict.fromkeys([d.get('name') or '', d.get('original_name') or '', f['title'] or '']) if n]
        with session() as c:
            have = _have(c, tmdb_id)
            grabbed = {(r['season'], r['episode']): r['at'] for r in c.execute(
                "SELECT season, episode, at FROM follow_grabs WHERE tmdb_id = ?", (tmdb_id,))}
        missing = []
        for (s, e), ad in sorted(aired.items()):
            if (s, e) in have:
                continue
            if floor and ad < floor:
                continue
            if (s, e) in grabbed and time.time() - grabbed[(s, e)] < REGRAB_AFTER:
                continue
            missing.append((s, e))
        sent, failed = 0, []
        by_season = {}
        for s, e in missing:
            by_season.setdefault(s, []).append(e)
        for s, eps in by_season.items():
            left = list(eps)
            if len(eps) >= PACK_MIN:
                try:
                    pick = _pick(_search(f"{names[0]} S{s:02d}"), names, s)
                    if pick:
                        _send(pick)
                        _mark(tmdb_id, s, eps, pick['title'])
                        sent += len(eps)
                        left = []
                except Exception as ex:
                    print(f"[takip] {names[0]} S{s:02d} paketi: {ex}")
            for e in left:
                try:
                    pick = _pick(_search(f"{names[0]} S{s:02d}E{e:02d}"), names, s, e)
                    if pick:
                        _send(pick)
                        _mark(tmdb_id, s, [e], pick['title'])
                        sent += 1
                    else:
                        failed.append(f"S{s:02d}E{e:02d}")
                except Exception as ex:
                    failed.append(f"S{s:02d}E{e:02d}")
                    print(f"[takip] {names[0]} S{s:02d}E{e:02d}: {ex}")
        if sent and failed:
            status = f"{sent} bölüm indirmeye gönderildi · bulunamadı: {', '.join(failed[:4])}"
        elif sent:
            status = f"{sent} bölüm indirmeye gönderildi"
        elif failed:
            status = f"Kaynak bulunamadı: {', '.join(failed[:4])}"
        else:
            status = 'Güncel'
    except Exception as ex:
        status = f"Hata: {ex}"
        print(f"[takip] {tmdb_id}: {ex}")
    with session() as c:
        c.execute("UPDATE follows SET last_check = ?, status = ?, next_air = ? WHERE tmdb_id = ?",
                  (time.time(), status, next_air, tmdb_id))
    return status


def _mark(tmdb_id, season, eps, release):
    with session() as c:
        for e in eps:
            c.execute("INSERT OR REPLACE INTO follow_grabs (tmdb_id, season, episode, release, at) VALUES (?, ?, ?, ?, ?)",
                      (tmdb_id, season, e, release, time.time()))


def check_all(only=None):
    global _running
    if not _lock.acquire(blocking=False):
        return
    _running = True
    try:
        ids = [only] if only else [f['tmdb_id'] for f in listing() if f['enabled']]
        for i in ids:
            check(i)
    finally:
        _running = False
        _lock.release()


def check_async(only=None):
    threading.Thread(target=check_all, args=(only,), daemon=True).start()


def running():
    return _running


def loop():
    ensure()
    time.sleep(90)
    while True:
        try:
            check_all()
        except Exception as ex:
            print(f"[takip] döngü hatası: {ex}")
        time.sleep(CHECK_EVERY)
