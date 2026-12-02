"""Online tab: a TMDb catalog of movies and series that play through frameXTV's iframe player (by TMDb id).

Nothing here downloads video; the browser plays the embed directly. This module lists what exists on TMDb, keeps the
catalog and its posters on the server so devices without internet still see them, remembers the titles someone
opened (for Continue Watching and My List), and works out the next episode."""
import json
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor

from . import media, metadata
from .config import PUBLIC, TMDB_KEY
from .db import session

# TMDb's genre ids (stable), named as TMDb's tr-TR genre list names them.
GENRES = {
    28: 'Aksiyon', 12: 'Macera', 16: 'Animasyon', 35: 'Komedi', 80: 'Suç', 99: 'Belgesel', 18: 'Dram', 10751: 'Aile',
    14: 'Fantastik', 36: 'Tarih', 27: 'Korku', 10402: 'Müzik', 9648: 'Gizem', 10749: 'Romantik', 878: 'Bilim-Kurgu',
    10770: 'TV Filmi', 53: 'Gerilim', 10752: 'Savaş', 37: 'Vahşi Batı', 10759: 'Aksiyon & Macera', 10762: 'Çocuk',
    10763: 'Haber', 10764: 'Gerçeklik', 10765: 'Bilim Kurgu & Fantazi', 10766: 'Pembe Dizi', 10767: 'Talk Show',
    10768: 'Savaş & Politik',
}

GENRES_EN = {
    28: 'Action', 12: 'Adventure', 16: 'Animation', 35: 'Comedy', 80: 'Crime', 99: 'Documentary', 18: 'Drama',
    10751: 'Family', 14: 'Fantasy', 36: 'History', 27: 'Horror', 10402: 'Music', 9648: 'Mystery', 10749: 'Romance',
    878: 'Science Fiction', 10770: 'TV Movie', 53: 'Thriller', 10752: 'War', 37: 'Western',
    10759: 'Action & Adventure', 10762: 'Kids', 10763: 'News', 10764: 'Reality', 10765: 'Sci-Fi & Fantasy',
    10766: 'Soap', 10767: 'Talk', 10768: 'War & Politics',
}

# English names of the home rows, by their Turkish title.
ROW_EN = {
    'Trend Filmler': 'Trending Movies', 'Trend Diziler': 'Trending Series', 'Vizyondakiler': 'In Theaters',
    'Popüler Filmler': 'Popular Movies', 'Popüler Diziler': 'Popular Series', 'Türk Filmleri': 'Turkish Movies',
    'Türk Dizileri': 'Turkish Series', 'En Yüksek Puanlı Filmler': 'Top Rated Movies',
    'En Yüksek Puanlı Diziler': 'Top Rated Series', 'Aksiyon': 'Action', 'Komedi': 'Comedy',
    'Bilim-Kurgu': 'Science Fiction', 'Korku': 'Horror', 'Animasyon': 'Animation', 'Belgesel': 'Documentary',
    'Popüler Çocuk Filmleri': 'Popular Kids Movies', 'Animasyon Filmleri': 'Animated Movies',
    'En Sevilen Animasyonlar': 'Best-Loved Animations', 'Çizgi Diziler': 'Cartoon Series',
    'Aile Dizileri': 'Family Series', 'Türk Çizgi Dizileri': 'Turkish Cartoons',
}
LANGS = ('tr', 'en')


def tm_lang(lang):
    return metadata.EN_LANG if lang == 'en' else 'tr-TR'


# (row title, TMDb path, extra params, 'm' / 's'); 'm' rows hold movies, 's' rows series.
HOME_ROWS = [
    ('Trend Filmler', '/trending/movie/week', {}, 'm'),
    ('Trend Diziler', '/trending/tv/week', {}, 's'),
    ('Vizyondakiler', '/movie/now_playing', {'region': 'TR'}, 'm'),
    ('Popüler Filmler', '/movie/popular', {}, 'm'),
    # /tv/popular is full of talk shows and untranslated imports; asking for well-voted series cleans it up.
    ('Popüler Diziler', '/discover/tv', {'sort_by': 'popularity.desc', 'vote_count.gte': 200}, 's'),
    ('Türk Filmleri', '/discover/movie', {'with_original_language': 'tr', 'sort_by': 'popularity.desc'}, 'm'),
    ('Türk Dizileri', '/discover/tv', {'with_original_language': 'tr', 'sort_by': 'popularity.desc'}, 's'),
    ('En Yüksek Puanlı Filmler', '/movie/top_rated', {}, 'm'),
    ('En Yüksek Puanlı Diziler', '/tv/top_rated', {}, 's'),
    ('Aksiyon', '/discover/movie', {'with_genres': 28, 'sort_by': 'popularity.desc'}, 'm'),
    ('Komedi', '/discover/movie', {'with_genres': 35, 'sort_by': 'popularity.desc'}, 'm'),
    ('Bilim-Kurgu', '/discover/movie', {'with_genres': 878, 'sort_by': 'popularity.desc'}, 'm'),
    ('Korku', '/discover/movie', {'with_genres': 27, 'sort_by': 'popularity.desc'}, 'm'),
    ('Animasyon', '/discover/movie', {'with_genres': 16, 'sort_by': 'popularity.desc'}, 'm'),
    ('Belgesel', '/discover/movie', {'with_genres': 99, 'sort_by': 'popularity.desc'}, 'm'),
]

# Kids Zone rows on the online site. US certification keeps films at G / PG.
_KID_FILM = {'certification_country': 'US', 'certification.lte': 'PG', 'sort_by': 'popularity.desc', 'vote_count.gte': 50}
KIDS_ROWS = [
    ('Popüler Çocuk Filmleri', '/discover/movie', {'with_genres': 10751, **_KID_FILM}, 'm'),
    ('Animasyon Filmleri', '/discover/movie', {'with_genres': 16, **_KID_FILM}, 'm'),
    ('En Sevilen Animasyonlar', '/discover/movie',
     {'with_genres': 16, **_KID_FILM, 'sort_by': 'vote_average.desc', 'vote_count.gte': 1000}, 'm'),
    ('Çizgi Diziler', '/discover/tv', {'with_genres': 10762, 'sort_by': 'popularity.desc', 'vote_count.gte': 20}, 's'),
    ('Aile Dizileri', '/discover/tv', {'with_genres': '16,10751', 'sort_by': 'popularity.desc', 'vote_count.gte': 20}, 's'),
    ('Türk Çizgi Dizileri', '/discover/tv', {'with_genres': 10762, 'with_original_language': 'tr',
                                            'sort_by': 'popularity.desc'}, 's'),
]

# News, reality and talk shows aren't what the tab is for; adult titles never show.
SKIP_GENRES = {10763, 10764, 10767}

HOME_MAX_AGE = 6 * 3600
TITLE_MAX_AGE = 24 * 3600
SEARCH_MAX_AGE = 3600

_cache = {}
_cache_lock = threading.Lock()


class Unavailable(Exception):
    """TMDb can't be reached (or no TMDb key is set) and nothing is cached."""


def _cached(key, max_age, fetch):
    """fetch() at most once per max_age; when TMDb is down, the last good answer is served however old it is."""
    with _cache_lock:
        hit = _cache.get(key)
    if hit and time.time() - hit[0] < max_age:
        return hit[1]
    if not TMDB_KEY:
        raise Unavailable('TMDb anahtarı yok')
    try:
        value = fetch()
    except metadata.NetworkError as e:
        if hit:
            return hit[1]
        raise Unavailable(str(e))
    with _cache_lock:
        _cache[key] = (time.time(), value)
        if len(_cache) > 600:
            for k in sorted(_cache, key=lambda k: _cache[k][0])[:200]:
                del _cache[k]
    return value


def _year(d):
    return (d.get('release_date') or d.get('first_air_date') or '')[:4]


def _rating(d):
    v = d.get('vote_average') or 0
    return f"{v:.1f}" if v and (d.get('vote_count') or 0) >= 20 else ''


def item(d, kind, lang='tr'):
    """A TMDb list / search result in the shape the web app's cards use."""
    genres = GENRES_EN if lang == 'en' else GENRES
    names = [genres[g] for g in d.get('genre_ids') or [] if g in genres]
    names = names or [g.get('name') for g in d.get('genres') or [] if g.get('name')]
    return {'kind': kind, 'tm': d['id'], 't': d.get('title') or d.get('name') or '',
            'ot': d.get('original_title') or d.get('original_name') or '', 'y': _year(d), 'r': _rating(d),
            'g': ', '.join(names), 'p': d.get('overview') or '', 'op': d.get('poster_path') or '',
            'ob': d.get('backdrop_path') or ''}


def wanted(r):
    return bool(r.get('poster_path')) and not r.get('adult') and not SKIP_GENRES & set(r.get('genre_ids') or [])


def _results(path, kind, lang='tr', **params):
    if path.startswith('/discover/'):
        params = {'include_adult': 'false', **params}
        if kind == 's' and 'with_genres' not in params:
            params['without_genres'] = ','.join(map(str, sorted(SKIP_GENRES)))
    d = metadata.tmdb(path, quick=True, language=tm_lang(lang), **params) or {}
    return [item(r, kind, lang) for r in d.get('results') or [] if wanted(r)]


def home_key(lang):
    return _db_key('home', lang)
# Card posters and hero / detail backdrops; the web app asks for exactly these sizes.
POSTER_SIZE, BACKDROP_SIZE = 'w342', 'w1280'
PREFETCH_PAUSE = 0.5


def _load_rows(name, lang='tr'):
    """The rows saved by the last successful fetch, so they survive a restart without internet."""
    with session() as c:
        r = c.execute("SELECT value FROM config WHERE key = ?", (_db_key(name, lang),)).fetchone()
    try:
        saved = json.loads(r['value']) if r else None
        return (saved['at'], saved['rows']) if saved else None
    except (ValueError, KeyError, TypeError):
        return None


def _db_key(name, lang):
    return f"online_{name}" + ('_en' if lang == 'en' else '')


def _hk(lang, name='home'):
    return name + ('_en' if lang == 'en' else '')


def _rows(name, defs, lang):
    with _cache_lock:
        if _hk(lang, name) not in _cache:
            saved = _load_rows(name, lang)
            if saved:
                _cache[_hk(lang, name)] = saved

    def fetch():
        with ThreadPoolExecutor(6) as pool:
            jobs = [(title, pool.submit(_results, path, kind, lang, **params)) for title, path, params, kind in defs]
            rows, failed = [], 0
            for title, job in jobs:
                try:
                    items = job.result()
                except metadata.NetworkError:
                    failed += 1
                    continue
                if items:
                    rows.append({'title': ROW_EN.get(title, title) if lang == 'en' else title, 'items': items})
        if failed == len(defs):
            raise metadata.NetworkError('TMDb')
        with session() as c:
            c.execute("INSERT OR REPLACE INTO config (key, value) VALUES (?, ?)",
                      (_db_key(name, lang), json.dumps({'at': time.time(), 'rows': rows}, ensure_ascii=False)))
        return rows
    return _cached(_hk(lang, name), HOME_MAX_AGE, fetch)


def home(lang='tr'):
    return _rows('home', HOME_ROWS, lang)


def kids(lang='tr'):
    """Online rows for Kids Zone (online site): family and animation films rated G/PG in the US, kids' series."""
    return _rows('kids', KIDS_ROWS, lang)


def prefetch_images(rows):
    """Downloads every poster and backdrop in the catalog to the server. It runs in the background one image at a
    time with a short pause between them, so playback and the web app's own image requests aren't slowed down.
    Already-saved images are skipped. Returns how many were missing and fetched."""
    fetched = 0
    for r in rows:
        for it in r['items']:
            for path, size in ((it.get('op'), POSTER_SIZE), (it.get('ob'), BACKDROP_SIZE)):
                if path and not os.path.exists(media.image_path(path, size)):
                    if media.remote_image(path, size):
                        fetched += 1
                    time.sleep(PREFETCH_PAUSE)
    return fetched


OFFLINE_RETRY = 600


# ---------------------------------------------------------------- collections (online site's Collections page)
# Film series (TMDb collections) that movies in the catalog belong to. Built in the background with the catalog and
# kept on the server, so the Collections page never waits for TMDb.
COLLECTION_PAUSE = 0.25


def cols_key(lang):
    return 'online_cols_en' if lang == 'en' else 'online_cols'


def _config(c, key, default):
    r = c.execute("SELECT value FROM config WHERE key = ?", (key,)).fetchone()
    try:
        return json.loads(r['value']) if r else default
    except ValueError:
        return default


def collections(lang='tr'):
    with session() as c:
        return _config(c, cols_key(lang), {}).get('items', [])


def refresh_collections(rows_by_lang):
    """Finds the collections of the catalog's movies (each movie is looked up once, ever) and saves every collection
    with at least two movies, parts in release order. Returns the images it should keep on the server."""
    with session() as c:
        movie_col = _config(c, 'online_movie_col', {})
    tms = []
    for rows in rows_by_lang.values():
        for r in rows:
            for it in r['items']:
                if it['kind'] == 'm' and it['tm'] not in tms:
                    tms.append(it['tm'])
    for tm in tms:
        if str(tm) in movie_col:
            continue
        try:
            d = metadata.tmdb(f"/movie/{tm}", quick=True)
        except metadata.NetworkError:
            break  # offline: what was found so far is kept, the rest is looked up next time
        movie_col[str(tm)] = ((d or {}).get('belongs_to_collection') or {}).get('id') or 0
        time.sleep(COLLECTION_PAUSE)
    with session() as c:
        c.execute("INSERT OR REPLACE INTO config (key, value) VALUES (?, ?)",
                  ('online_movie_col', json.dumps(movie_col)))
    cids = []
    for tm in tms:
        cid = movie_col.get(str(tm))
        if cid and cid not in cids:
            cids.append(cid)
    images = []
    for lang in rows_by_lang:
        out = []
        for cid in cids:
            d = metadata.tmdb(f"/collection/{cid}", quick=True, language=tm_lang(lang))
            time.sleep(COLLECTION_PAUSE)
            if not d:
                continue
            parts = sorted((p for p in d.get('parts') or [] if wanted(p) and p.get('release_date')),
                           key=lambda p: p['release_date'])
            if len(parts) < 2:
                continue
            col = {'id': cid, 'name': d.get('name') or '', 'ov': d.get('overview') or '',
                   'op': d.get('poster_path') or '', 'ob': d.get('backdrop_path') or '',
                   'parts': [item(p, 'm', lang) for p in parts]}
            out.append(col)
            images.append({'items': [{'op': col['op'], 'ob': col['ob']}] + col['parts']})
        with session() as c:
            c.execute("INSERT OR REPLACE INTO config (key, value) VALUES (?, ?)",
                      (cols_key(lang), json.dumps({'at': time.time(), 'items': out}, ensure_ascii=False)))
    return images


def _home_age():
    with _cache_lock:
        hit = _cache.get('home_en' if 'home_en' in _cache and 'home' not in _cache else 'home')
    return time.time() - hit[0] if hit else float('inf')


def warm_loop():
    """Keeps the catalog and its images on the server. Refreshes at startup and every HOME_MAX_AGE; while TMDb can't
    be reached (no internet) it tries again every OFFLINE_RETRY, so changes arrive soon after the server is online."""
    time.sleep(20)
    while True:
        try:
            if TMDB_KEY:
                tr, en = home(), home('en')
                n = prefetch_images(tr)
                # The English catalog shares most images; only what the Turkish one lacks is downloaded.
                n += prefetch_images(en)
                if PUBLIC:
                    n += prefetch_images(kids()) + prefetch_images(kids('en'))
                    n += prefetch_images(refresh_collections({'tr': tr, 'en': en}))
                if n:
                    print(f"Online: {n} poster indirildi")
        except Unavailable:
            pass
        except Exception as e:
            print(f"Online katalog hatası: {e}")
        # A stale catalog after home() means the refresh failed (home() then serves the saved copy).
        online_now = _home_age() < HOME_MAX_AGE
        time.sleep(HOME_MAX_AGE - _home_age() + 30 if online_now else OFFLINE_RETRY)


def search(q, lang='tr'):
    q = ' '.join(q.split())[:80]
    if len(q) < 2:
        return []

    def fetch():
        d = metadata.tmdb('/search/multi', quick=True, query=q, include_adult='false', language=tm_lang(lang)) or {}
        out = []
        for r in d.get('results') or []:
            kind = {'movie': 'm', 'tv': 's'}.get(r.get('media_type'))
            if kind and wanted(r):
                out.append(item(r, kind, lang))
        return out
    return _cached(('search', q.lower(), lang),  SEARCH_MAX_AGE, fetch)


def title(kind, tmdb_id, lang='tr'):
    """Details for the online detail page: TMDb info, credits, seasons for series and recommendations."""
    path = f"/{'movie' if kind == 'm' else 'tv'}/{tmdb_id}"

    def fetch():
        d = metadata.tmdb(path, quick=True, append_to_response='recommendations,watch/providers,credits',
                          language=tm_lang(lang))
        if not d:
            return None
        out = item(d, kind, lang)
        out['tagline'] = d.get('tagline') or ''
        if lang != 'en' and not out.get('p'):
            try:
                d_en = metadata.tmdb(path, quick=True, language=metadata.EN_LANG)
                if d_en:
                    if d_en.get('overview'):
                        out['p'] = d_en['overview']
                    if not out['tagline'] and d_en.get('tagline'):
                        out['tagline'] = d_en['tagline']
            except metadata.NetworkError:
                pass
        out['prov'] = metadata.providers(d)
        cr = d.get('credits') or {}
        if kind == 'm':
            dirs = [p['name'] for p in cr.get('crew') or [] if p.get('job') == 'Director' and p.get('name')]
            out['rt'] = d.get('runtime') or 0
            out['date'] = d.get('release_date') or ''
        else:
            dirs = [p['name'] for p in d.get('created_by') or [] if p.get('name')]
            if not dirs:
                dirs = [p['name'] for p in cr.get('crew') or []
                        if p.get('job') in ('Director', 'Executive Producer') and p.get('name')]
            out['date'] = d.get('first_air_date') or ''
            out['seasons'] = [[s['season_number'], s.get('episode_count') or 0] for s in d.get('seasons') or []
                              if s.get('season_number') and s.get('episode_count')]
        cast = [{'id': p.get('id'), 'n': p.get('name') or '', 'c': p.get('character') or '',
                 'p': p.get('profile_path') or ''}
                for p in (cr.get('cast') or [])[:16] if p.get('name')]
        out['credits'] = {'directors': list(dict.fromkeys(dirs))[:4], 'cast': cast}
        out['rec'] = [item(r, kind, lang) for r in (d.get('recommendations') or {}).get('results') or []
                      if wanted(r)][:18]
        return out
    data = _cached(('title', kind, tmdb_id, lang), TITLE_MAX_AGE, fetch)
    if data:
        remember(kind, tmdb_id, data, lang)
    return data


def season(tmdb_id, n, lang='tr'):
    def fetch():
        d = metadata.tmdb(f"/tv/{tmdb_id}/season/{n}", quick=True, language=tm_lang(lang)) or {}
        return [{'n': e.get('episode_number'), 'name': e.get('name') or '', 'ov': e.get('overview') or '',
                 'still': e.get('still_path') or '', 'rt': e.get('runtime') or 0, 'air': e.get('air_date') or ''}
                for e in d.get('episodes') or [] if e.get('episode_number')]
    return _cached(('season', tmdb_id, n, lang), TITLE_MAX_AGE, fetch)


# ---------------------------------------------------------------- remembered titles

KEEP = ('kind', 'tm', 't', 'ot', 'y', 'r', 'g', 'p', 'op', 'ob', 'rt', 'seasons')


EN_KEYS = ('t', 'p', 'g')


def remember(kind, tmdb_id, data, lang='tr'):
    """Saves what Continue Watching and My List need. Turkish and English texts are kept side by side ('t' / 't_en')."""
    with session() as c:
        old = known(c, kind, tmdb_id) or {}
        if lang == 'en':
            keep = dict(old)
            for k in EN_KEYS:
                if k in data:
                    keep[k + '_en'] = data[k]
            for k in KEEP:
                if k not in EN_KEYS and k in data and k not in keep:
                    keep[k] = data[k]
        else:
            keep = {k: data[k] for k in KEEP if k in data}
            keep.update({k: v for k, v in old.items() if k.endswith('_en')})
        c.execute("INSERT OR REPLACE INTO online_titles (kind, tmdb_id, data, updated_at) VALUES (?, ?, ?, ?)",
                  (kind, tmdb_id, json.dumps(keep, ensure_ascii=False), time.time()))


def known(c, kind, tmdb_id, lang='tr'):
    r = c.execute("SELECT data FROM online_titles WHERE kind = ? AND tmdb_id = ?", (kind, tmdb_id)).fetchone()
    if not r:
        return None
    info = json.loads(r['data'])
    if lang == 'en':
        for k in EN_KEYS:
            if info.get(k + '_en'):
                info[k] = info[k + '_en']
    return info


def next_episode(info, s, e):
    """(season, episode) after s:e from the season sizes TMDb gave, or None after the last one."""
    sizes = dict((n, count) for n, count in (info or {}).get('seasons') or [])
    if e < sizes.get(s, 0):
        return s, e + 1
    later = sorted(n for n in sizes if n > s and sizes[n])
    return (later[0], 1) if later else None


def parse_key(key):
    """'om:<tmdb>' -> ('m', tm, 0, 0); 'oe:<tmdb>:<s>:<e>' -> ('s', tm, s, e); None for anything else."""
    kind, _, rest = key.partition(':')
    parts = rest.split(':')
    if not all(p.isdigit() for p in parts):
        return None
    if kind == 'om' and len(parts) == 1:
        return 'm', int(parts[0]), 0, 0
    if kind == 'oe' and len(parts) == 3:
        return 's', int(parts[0]), int(parts[1]), int(parts[2])
    if kind == 'os' and len(parts) == 1:
        return 's', int(parts[0]), 0, 0
    return None
