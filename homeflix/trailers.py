"""Film ve dizi fragmanları: TMDb'nin /videos listesinden YouTube fragmanı seçilir (Türkçe önce, sonra İngilizce)."""
import threading
import time

from . import metadata

_cache = {}
_lock = threading.Lock()
TTL = 12 * 3600


def _pick(videos):
    ok = [v for v in videos if v.get('site') == 'YouTube' and v.get('key')]

    def rank(v):
        return (v.get('type') == 'Trailer', v.get('iso_639_1') == 'tr', v.get('iso_639_1') == 'en',
                bool(v.get('official')), v.get('type') == 'Teaser', v.get('published_at') or '')
    ok.sort(key=rank, reverse=True)
    ok = [v for v in ok if v.get('type') in ('Trailer', 'Teaser')] or ok
    return ok[0] if ok else None


def find(kind, tmdb_id):
    """kind: 'm' | 's'. {'key', 'name', 'lang'} ya da None."""
    k = (kind, int(tmdb_id))
    with _lock:
        hit = _cache.get(k)
    if hit and time.time() - hit[0] < TTL:
        return hit[1]
    path = f"/{'movie' if kind == 'm' else 'tv'}/{int(tmdb_id)}/videos"
    d = metadata.tmdb(path, language='tr-TR', include_video_language='tr,en,null')
    v = _pick((d or {}).get('results') or [])
    out = {'key': v['key'], 'name': v.get('name') or '', 'lang': v.get('iso_639_1') or ''} if v else None
    with _lock:
        _cache[k] = (time.time(), out)
    return out
