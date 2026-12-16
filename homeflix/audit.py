"""Read-only audit of the library already stored in homeflix.db.

This repo has no ``probe_all.py``. The library scan (``library.py``) writes
movies and episodes into ``homeflix.db``; ``metadata.fetch_season`` only fills
episode titles on rows that already have a file, and ``season_fetch`` stores a
timestamp, not the TMDb episode list. Embedded subtitle streams are not stored
either (``media.probe`` is an in-memory ffprobe call).

So the three reports are:

* **missing** — gaps in the season/episode numbers already in the database.
  Extras (episode numbers from ``names.EXTRA_BASE`` upward) and season 0 are
  ignored. There is no offline TMDb season list to compare against.
* **dupes** — the same movie (normalized title + year, or the same TMDb id)
  or the same episode (series + SxxEyy) stored as more than one file. Runtime
  and file size only adjust confidence.
* **nosubs** — a video with no sidecar subtitle, using
  ``subtitles.local_subtitles`` (a ``.srt`` next to the file, or a ``Subs/``
  folder when that folder holds a single video). Pass ``probe_embedded=True``
  (CLI ``--probe``) to also skip files whose ffprobe data shows a subtitle
  stream. Files that are not on disk are skipped, never reported as missing
  subtitles.

Nothing here deletes, moves, or renames media, and nothing writes library
rows. The database is opened with SQLite ``mode=ro`` and ``query_only``.
``db.py`` is not imported: importing it creates the data directories. Folder
settings are read with the same rules as ``db.library_dirs``.

If the configured media folders (or, when none are configured, the drive
prefix of the stored paths) are not mounted, file checks are skipped and the
process still exits 0. Missing episodes and duplicates are reported from the
database alone.

CLI::

    python -m homeflix.audit
    python -m homeflix.audit missing
    python -m homeflix.audit dupes --json
    python -m homeflix.audit nosubs --probe
    python -m homeflix.audit all --db /path/to/homeflix.db

A later ``/health`` page can call :func:`audit` and render the dict it returns.
"""

import argparse
from datetime import date
import json
import os
import re
import sqlite3
import sys
import urllib.parse
from collections import defaultdict

from .names import EXTRA_BASE, fold

REPORTS = ('missing', 'dupes', 'nosubs', 'all')

# Runtime is minutes (movies.runtime from the .nfo, episodes.runtime from TMDb).
RUNTIME_SLACK_MIN = 3
RUNTIME_SLACK_RATIO = 0.15
# Sizes within 2% count as the same file copied. A file under 50 MB that is
# also 20x smaller than its partner is treated as a sample or trailer.
SIZE_MATCH_RATIO = 0.98
SMALL_FILE = 50 * 1024 * 1024
SMALL_FILE_RATIO = 20
# A hole this wide is still reported, but flagged so a bad file name
# (episode 99 of a 10-episode season) is not trusted blindly.
SUSPICIOUS_EPISODE_SPAN = 60
SUSPICIOUS_SEASON_HOLES = 6
MISSING_LIST_CAP = 200

_MOVIE_FIELDS = ('id', 'title', 'year', 'path', 'runtime', 'size', 'tmdb_id', 'original_title')
_SERIES_FIELDS = ('id', 'title', 'year', 'tmdb_id', 'display_title')
_EPISODE_FIELDS = ('id', 'series_id', 'series_name', 'season', 'episode', 'title', 'path', 'filename', 'runtime')
_MOUNT_MARKERS = {'media', 'mnt', 'volumes'}


def audit(report='all', db_path=None, probe_embedded=False, lang=None, tmdb=False,
          sidecar=None, probe_streams=None, stat_size=None, fetch_tmdb=None):
    """Run one or all reports. Returns a plain dict and writes nothing.

    ``report`` is ``missing``, ``dupes``, ``nosubs``, or ``all``.
    ``probe_embedded`` checks subtitle streams inside the file with ffprobe.
    ``lang`` filters ``nosubs`` to files missing a subtitle in that language (e.g. ``tr``).
    ``tmdb`` checks aired episodes from TMDb so season-end gaps are also reported.
    ``sidecar``, ``probe_streams``, ``stat_size``, and ``fetch_tmdb`` override the
    I/O helpers (used by tests); leave them None for the real library.
    """
    report = (report or 'all').lower()
    if report not in REPORTS:
        raise ValueError(f'unknown report {report!r}; expected one of {REPORTS}')
    norm_lang = _norm_lang(lang) if lang else None
    if db_path is None:
        db_path = _default_db_path()
    db_path = os.path.abspath(db_path)
    base = _empty_result(db_path, probe_embedded, lang=norm_lang, tmdb=bool(tmdb))
    if not os.path.isfile(db_path):
        base['reason'] = 'no-database'
        base['notes'].append(f'No library database at {db_path}; nothing to audit.')
        return base
    try:
        conn = _connect_readonly(db_path)
    except sqlite3.Error as exc:
        base['reason'] = 'database-unavailable'
        base['notes'].append(f'Could not read the library database: {exc}')
        return base
    try:
        movies = _load_rows(conn, 'movies', _MOVIE_FIELDS)
        series_rows = _load_rows(conn, 'series', _SERIES_FIELDS)
        episodes = _load_rows(conn, 'episodes', _EPISODE_FIELDS)
        roots = _library_roots(_load_settings(conn))
    finally:
        conn.close()

    series = {row['id']: row for row in series_rows if row.get('id') is not None}
    base['ok'] = True
    base['counts'] = {'movies': len(movies), 'episodes': len(episodes), 'series': len(series)}
    paths = [row.get('path') or '' for row in movies + episodes]
    available, drive_on = _available_roots(roots, paths)
    base['drive_available'] = drive_on
    if not drive_on:
        base['reason'] = 'drive-unavailable'
        base['notes'].append(
            'Media folders are not available. File checks were skipped; '
            'missing episodes and duplicates are reported from the database only.')

    want_missing = report in ('missing', 'all')
    want_dupes = report in ('dupes', 'all')
    want_nosubs = report in ('nosubs', 'all')

    if want_missing:
        aired_map = None
        if tmdb:
            aired_map, tmdb_notes = _fetch_aired_map(series, fetch_tmdb)
            base['notes'].extend(tmdb_notes)
        base['missing'] = missing_episodes(episodes, series, aired_by_tmdb=aired_map)
    if want_dupes:
        sized = _with_disk_size(movies, episodes, available, drive_on, stat_size)
        base['dupes'] = duplicate_groups(sized['movies'], sized['episodes'], series)
    if want_nosubs:
        if not drive_on:
            base['nosubs'] = []
        else:
            entries = _existing_entries(movies, episodes, series, available)
            base['nosubs_skipped'] = (len(movies) + len(episodes)) - len(entries)
            if probe_embedded and probe_streams is None:
                probe_streams, probe_note = _default_probe(norm_lang)
                if probe_note:
                    base['notes'].append(probe_note)
            if sidecar is None:
                sidecar = _default_sidecar
            base['nosubs'] = videos_without_subtitles(
                entries, sidecar, probe_streams if probe_embedded else None, lang=norm_lang)
            if not probe_embedded:
                base['notes'].append(
                    'Embedded subtitle streams are not stored in the database and were not probed; '
                    'nosubs lists files with no sidecar subtitle. Re-run with --probe to check inside the video.')
    return base


def missing_episodes(episodes, series, aired_by_tmdb=None):
    """Gaps in season/episode numbers already stored for each series.

    ``series`` maps series id to a row (``title``, ``display_title``, ``year``,
    ``tmdb_id``). Series that share a TMDb id are combined. Returns a list of
    shows that are missing at least one season or episode number between the
    lowest and highest number present (or any aired episode in ``aired_by_tmdb``
    when provided). Season 0 and extras are ignored.
    """
    grouped = defaultdict(list)
    meta = {}
    for ep in episodes:
        season, number = _int(ep.get('season')), _int(ep.get('episode'))
        if season is None or number is None or number >= EXTRA_BASE or season <= 0 or number <= 0:
            continue
        sid = ep.get('series_id')
        row = series.get(sid) or {}
        tmdb = _int(row.get('tmdb_id'))
        key = ('tmdb', tmdb) if tmdb else ('series', sid)
        grouped[key].append((season, number))
        bucket = meta.setdefault(key, {'series_ids': set(), 'titles': [], 'year': '', 'tmdb_id': tmdb})
        if sid is not None:
            bucket['series_ids'].add(sid)
        title = row.get('display_title') or row.get('title') or ep.get('series_name') or ''
        if title and title not in bucket['titles']:
            bucket['titles'].append(title)
        if not bucket['year']:
            bucket['year'] = str(row.get('year') or '').strip()

    shows = []
    for key, pairs in grouped.items():
        by_season = defaultdict(set)
        for season, number in pairs:
            by_season[season].add(number)
        info = meta[key]
        aired_seasons = (aired_by_tmdb or {}).get(info['tmdb_id']) if info['tmdb_id'] else None
        seasons_out = []
        all_seasons = sorted(set(by_season) | set(aired_seasons or ()))
        for season in sorted(by_season):
            have = sorted(by_season[season])
            aired = sorted(aired_seasons[season]) if aired_seasons and season in aired_seasons else None
            if aired:
                missing = sorted(set(aired) - set(have))
                suspicious = len(aired) > SUSPICIOUS_EPISODE_SPAN or (have[-1] - have[0]) > SUSPICIOUS_EPISODE_SPAN
            else:
                missing = _holes(have)
                suspicious = (have[-1] - have[0]) > SUSPICIOUS_EPISODE_SPAN
            if not missing:
                continue
            seasons_out.append({
                'season': season,
                'have': have,
                'missing': missing[:MISSING_LIST_CAP],
                'missing_count': len(missing),
                'truncated': len(missing) > MISSING_LIST_CAP,
                'suspicious': suspicious,
            })
        have_seasons = sorted(by_season)
        if aired_seasons:
            missing_seasons = sorted(s for s in all_seasons if s not in by_season)
        else:
            missing_seasons = _holes(have_seasons)
        if not seasons_out and not missing_seasons:
            continue
        shows.append({
            'series_ids': sorted(info['series_ids']),
            'title': info['titles'][0] if info['titles'] else '',
            'year': info['year'],
            'tmdb_id': info['tmdb_id'],
            'have_seasons': have_seasons,
            'missing_seasons': missing_seasons,
            'suspicious_seasons': len(missing_seasons) > SUSPICIOUS_SEASON_HOLES,
            'seasons': seasons_out,
        })
    shows.sort(key=lambda show: (fold(show['title']), show['series_ids']))
    return shows


def duplicate_groups(movies, episodes, series):
    """Movies and episodes that look like the same title stored more than once.

    Returns ``{'movies': [...], 'episodes': [...]}``. Each group has
    ``confidence`` (``high``, ``medium``, or ``low``) and ``signals``.
    """
    return {
        'movies': _movie_dupes(movies),
        'episodes': _episode_dupes(episodes, series),
    }


def videos_without_subtitles(entries, sidecar, probe_streams=None, lang=None):
    """Entries with no sidecar subtitle (or none in ``lang`` when specified).

    ``sidecar(path)`` is true (or a list of subtitle dicts) when a subtitle file
    is found (the real implementation is ``subtitles.local_subtitles``).
    ``probe_streams(path)`` returns True/False/None (or a list of stream dicts)
    for an embedded subtitle stream. None means the stream list is unknown; the
    file stays in the list with ``embedded`` null when the sidecar is also
    missing. Files with a matching embedded stream are left out.
    """
    norm_lang = _norm_lang(lang) if lang else None
    found = []
    for entry in entries:
        path = entry.get('path') or ''
        try:
            sidecar_res = sidecar(path)
        except OSError:
            continue
        if _has_sub_match(sidecar_res, norm_lang):
            continue
        embedded = None
        if probe_streams is not None:
            try:
                probe_res = probe_streams(path)
            except OSError:
                probe_res = None
            if _has_sub_match(probe_res, norm_lang):
                continue
            embedded = False if probe_res is False or isinstance(probe_res, (list, tuple)) else None
        item = dict(entry)
        item['sidecar'] = False
        item['embedded'] = embedded
        if norm_lang:
            item['missing_lang'] = norm_lang
        found.append(item)
    found.sort(key=lambda item: (
        item.get('kind') or '',
        fold(item.get('series') or item.get('title') or ''),
        item.get('season') or 0,
        item.get('episode') or 0,
        item.get('path') or '',
    ))
    return found


def format_report(result):
    """Human-readable form of an :func:`audit` result."""
    if not result.get('ok'):
        note = (result.get('notes') or ['Nothing to audit.'])[0]
        return note + '\n'
    counts = result.get('counts') or {}
    lines = ['{movies} movies, {episodes} episodes, {series} series'.format(
        movies=counts.get('movies', 0), episodes=counts.get('episodes', 0), series=counts.get('series', 0))]
    if result.get('drive_available') is False:
        lines[-1] += ' (media folders not available)'
    if result.get('missing') is not None:
        lines += ['', 'Missing episodes']
        lines.extend(_format_missing(result['missing']))
    dupes = result.get('dupes')
    if dupes is not None:
        lines += ['', 'Duplicates']
        lines.extend(_format_dupes(dupes))
    if result.get('nosubs') is not None:
        lang_tag = f", lang={result['lang']}" if result.get('lang') else ''
        lines += ['', f"No subtitles ({len(result['nosubs'])}{lang_tag})"]
        lines.extend(_format_nosubs(result['nosubs']))
        skipped = result.get('nosubs_skipped') or 0
        if skipped:
            lines.append(f'  {skipped} files were not on disk and were skipped')
    if result.get('notes'):
        lines.append('')
        lines.extend(result['notes'])
    return '\n'.join(lines).rstrip() + '\n'


def main(argv=None):
    parser = argparse.ArgumentParser(
        prog='python -m homeflix.audit',
        description='Read-only library audit: missing episodes, duplicate files, videos without subtitles.')
    parser.add_argument('report', nargs='?', default='all', choices=REPORTS)
    parser.add_argument('--json', action='store_true', help='Print the report dict as JSON.')
    parser.add_argument('--probe', action='store_true',
                        help='For nosubs, also check embedded subtitle streams with ffprobe.')
    parser.add_argument('--lang', help='For nosubs, require a subtitle in this language (e.g. tr).')
    parser.add_argument('--tmdb', action='store_true',
                        help='For missing, also compare against aired episodes on TMDb.')
    parser.add_argument('--db', help='Path to homeflix.db. Defaults to the app data directory.')
    args = parser.parse_args(argv)
    result = audit(report=args.report, db_path=args.db, probe_embedded=args.probe,
                   lang=args.lang, tmdb=args.tmdb)
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        sys.stdout.write(format_report(result))
    return 0


# ---------------------------------------------------------------- internals


def _default_db_path():
    from .config import DB_FILE
    return DB_FILE


def _connect_readonly(path):
    # Slashes stay so SQLite sees an absolute file: URI. Spaces and the rest are escaped.
    quoted = urllib.parse.quote(os.path.abspath(path), safe='/')
    conn = sqlite3.connect(f'file:{quoted}?mode=ro', uri=True, timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute('PRAGMA query_only = ON')
    return conn


def _empty_result(db_path, probe_embedded, lang=None, tmdb=False):
    return {
        'ok': False,
        'reason': None,
        'source': 'homeflix.db',
        'db_path': db_path,
        'drive_available': False,
        'probe_embedded': bool(probe_embedded),
        'lang': lang,
        'tmdb': bool(tmdb),
        'counts': {'movies': 0, 'episodes': 0, 'series': 0},
        'missing': None,
        'dupes': None,
        'nosubs': None,
        'notes': [],
    }


def _load_settings(conn):
    if not _table_exists(conn, 'config'):
        return {}
    return {row['key']: row['value'] for row in conn.execute('SELECT key, value FROM config')}


def _library_roots(settings):
    """Movie and series folders, same rules as ``db.library_dirs``."""
    roots = []
    for kind in ('movie', 'series'):
        raw = settings.get(f'{kind}_dirs')
        if raw is None:
            single = settings.get(f'{kind}_dir')
            if isinstance(single, str) and single:
                roots.append(single)
            continue
        try:
            dirs = json.loads(raw) if isinstance(raw, str) else raw
        except (TypeError, ValueError):
            continue
        roots.extend(d for d in dirs if isinstance(d, str) and d)
    return roots


def _table_exists(conn, name):
    row = conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (name,)).fetchone()
    return row is not None


def _load_rows(conn, table, fields):
    if not _table_exists(conn, table):
        return []
    have = {row['name'] for row in conn.execute(f'PRAGMA table_info({table})')}
    cols = [name for name in fields if name in have]
    if not cols:
        return []
    rows = []
    for row in conn.execute(f"SELECT {', '.join(cols)} FROM {table}"):
        item = {name: row[name] for name in cols}
        for name in fields:
            item.setdefault(name, None)
        rows.append(item)
    return rows


def _available_roots(roots, paths):
    """Return (roots that exist, drive_is_up).

    Configured library folders are checked directly. With no folders stored,
    one anchor per external drive (for example ``/media/<user>/<drive>``) is
    checked, so a missing mount is a single stat rather than a walk.
    """
    if roots:
        available = [root for root in roots if os.path.isdir(root)]
        return available, bool(available)
    anchors = []
    seen = set()
    for path in paths:
        if not path:
            continue
        anchor = _anchor(path)
        if anchor not in seen:
            seen.add(anchor)
            anchors.append(anchor)
    if not anchors:
        return [], True
    available = [anchor for anchor in anchors if os.path.isdir(anchor)]
    return available, bool(available)


def _anchor(path):
    """Directory that stands in for the drive holding ``path``."""
    drive, tail = os.path.splitdrive(os.path.abspath(path))
    parts = [part for part in tail.split(os.sep) if part]
    file_parts = parts[:-1] if parts else parts
    lower = [part.lower() for part in file_parts]

    def joined(count):
        count = max(1, min(count, len(file_parts))) if file_parts else 0
        if not count:
            return drive + os.sep if drive else os.sep
        return os.path.join(drive + os.sep, *file_parts[:count])

    if 'media' in lower:
        return joined(lower.index('media') + 3)
    if 'volumes' in lower:
        return joined(lower.index('volumes') + 2)
    if 'mnt' in lower:
        return joined(lower.index('mnt') + 2)
    return joined(min(2, len(file_parts)) or 1)


def _path_under(path, root):
    path = os.path.normcase(os.path.abspath(path))
    root = os.path.normcase(os.path.abspath(root))
    return path == root or path.startswith(root + os.sep)


def _on_drive(path, available):
    return bool(path) and any(_path_under(path, root) for root in available)


def _with_disk_size(movies, episodes, available, drive_on, stat_size):
    """Copy rows, filling episode (and missing movie) sizes from disk when the drive is up."""
    def fill(row):
        item = dict(row)
        if _pos_int(item.get('size')) or not drive_on or not _on_drive(item.get('path') or '', available):
            item['size'] = _pos_int(item.get('size'))
            return item
        reader = stat_size or _safe_size
        try:
            item['size'] = _pos_int(reader(item.get('path') or ''))
        except OSError:
            item['size'] = None
        return item
    return {'movies': [fill(row) for row in movies], 'episodes': [fill(row) for row in episodes]}


def _safe_size(path):
    try:
        return os.path.getsize(path)
    except OSError:
        return None


def _existing_entries(movies, episodes, series, available):
    entries = []
    for movie in movies:
        path = movie.get('path') or ''
        if not _on_drive(path, available) or not os.path.isfile(path):
            continue
        entries.append(_movie_entry(movie))
    for ep in episodes:
        path = ep.get('path') or ''
        if not _on_drive(path, available) or not os.path.isfile(path):
            continue
        entries.append(_episode_entry(ep, series))
    return entries


def _movie_entry(movie):
    return {
        'kind': 'movie',
        'id': movie.get('id'),
        'title': movie.get('title') or '',
        'year': str(movie.get('year') or '').strip(),
        'path': movie.get('path') or '',
        'series': None,
        'series_id': None,
        'season': None,
        'episode': None,
        'code': None,
    }


def _episode_entry(ep, series):
    row = series.get(ep.get('series_id')) or {}
    season, number = _int(ep.get('season')) or 0, _int(ep.get('episode')) or 0
    return {
        'kind': 'episode',
        'id': ep.get('id'),
        'title': row.get('display_title') or row.get('title') or ep.get('series_name') or '',
        'year': str(row.get('year') or '').strip(),
        'path': ep.get('path') or '',
        'series': row.get('display_title') or row.get('title') or ep.get('series_name') or '',
        'series_id': ep.get('series_id'),
        'season': season,
        'episode': number,
        'code': f'S{season:02d}E{number:02d}',
    }


def _movie_dupes(movies):
    rows = [row for row in movies if row.get('id') is not None]
    parent = {row['id']: row['id'] for row in rows}
    by_id = {row['id']: row for row in rows}
    yearless_attached = set()

    def find(item_id):
        while parent[item_id] != item_id:
            parent[item_id] = parent[parent[item_id]]
            item_id = parent[item_id]
        return item_id

    def union(a, b):
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[rb] = ra

    def link(group):
        ids = [row['id'] for row in group]
        for other in ids[1:]:
            union(ids[0], other)

    buckets = defaultdict(list)
    yearless = defaultdict(list)
    years_for = defaultdict(set)
    by_tmdb = defaultdict(list)
    for row in rows:
        year = str(row.get('year') or '').strip()
        key = _title_key(row.get('title'))
        if key:
            if year:
                buckets[(key, year)].append(row)
                years_for[key].add(year)
            else:
                yearless[key].append(row)
        tmdb = _int(row.get('tmdb_id'))
        if tmdb:
            by_tmdb[tmdb].append(row)
    for group in buckets.values():
        if len(group) >= 2:
            link(group)
    for group in by_tmdb.values():
        if len(group) >= 2:
            link(group)
    for key, group in yearless.items():
        years = years_for.get(key) or set()
        if len(years) == 1:
            combined = buckets.get((key, next(iter(years))), []) + group
            if len(combined) >= 2:
                link(combined)
                yearless_attached.update(row['id'] for row in group)
        elif len(group) >= 2:
            link(group)

    components = defaultdict(list)
    for row in rows:
        components[find(row['id'])].append(row)
    groups = []
    for members in components.values():
        if len(members) < 2:
            continue
        groups.append(_movie_group(members, any(row['id'] in yearless_attached for row in members)))
    groups.sort(key=lambda group: (fold(group['title']), group['year'], group['files'][0]['path']))
    return groups


def _movie_group(members, year_inferred):
    members = sorted(members, key=lambda row: (row.get('path') or '', row.get('id')))
    tmdb_ids = sorted({_int(row.get('tmdb_id')) for row in members if _int(row.get('tmdb_id'))})
    years = sorted({str(row.get('year') or '').strip() for row in members if str(row.get('year') or '').strip()})
    titles = [row.get('title') or '' for row in members if row.get('title')]
    runtimes = [n for n in (_pos_int(row.get('runtime')) for row in members) if n]
    sizes = [n for n in (_pos_int(row.get('size')) for row in members) if n]
    same_tmdb = len(tmdb_ids) == 1
    signals = []
    if same_tmdb:
        signals.append('tmdb_id')
    elif len(tmdb_ids) > 1:
        signals.append('tmdb_id_conflict')
    if len({_title_key(title) for title in titles if _title_key(title)}) == 1:
        signals.append('title')
    if len(years) == 1:
        signals.append('year')
    if year_inferred:
        signals.append('year_inferred')
    runtime_matches, runtime_differs = _runtime_relation(runtimes)
    if runtime_matches:
        signals.append('runtime')
    elif runtime_differs:
        signals.append('runtime_differs')
    size_match, size_outlier = _size_relation(sizes)
    if size_match:
        signals.append('size')
    elif size_outlier:
        signals.append('size_outlier')
    elif len(sizes) >= 2:
        signals.append('size_differs')

    level = 'high'
    if year_inferred and not same_tmdb:
        level = 'medium'
    if len(tmdb_ids) > 1:
        level = 'low'
    if runtime_differs and not same_tmdb:
        level = 'low'
    if size_outlier:
        level = 'low'
    if (year_inferred and runtime_matches and len(runtimes) == len(members)
            and not size_outlier and len(tmdb_ids) <= 1):
        level = 'high'
    titled = sorted(members, key=lambda row: (not _int(row.get('tmdb_id')), row.get('title') or ''))[0]
    return {
        'kind': 'movie',
        'title': titled.get('title') or '',
        'year': years[0] if len(years) == 1 else '',
        'tmdb_id': tmdb_ids[0] if same_tmdb else None,
        'confidence': level,
        'signals': signals,
        'files': [_public_file(row) for row in members],
    }


def _episode_dupes(episodes, series):
    buckets = defaultdict(list)
    for ep in episodes:
        season, number = _int(ep.get('season')), _int(ep.get('episode'))
        if season is None or number is None or number >= EXTRA_BASE:
            continue
        row = series.get(ep.get('series_id')) or {}
        tmdb = _int(row.get('tmdb_id'))
        ident = ('tmdb', tmdb) if tmdb else ('series', ep.get('series_id'))
        buckets[(ident, season, number)].append(ep)
    groups = []
    for (ident, season, number), members in buckets.items():
        if len(members) < 2:
            continue
        members = sorted(members, key=lambda row: (row.get('path') or '', row.get('id')))
        row = series.get(members[0].get('series_id')) or {}
        title = row.get('display_title') or row.get('title') or members[0].get('series_name') or ''
        sizes = [n for n in (_pos_int(member.get('size')) for member in members) if n]
        signals = ['tmdb_id'] if ident[0] == 'tmdb' else ['series']
        signals.extend(['season', 'episode'])
        size_match, size_outlier = _size_relation(sizes)
        if size_match:
            signals.append('size')
        elif size_outlier:
            signals.append('size_outlier')
        elif len(sizes) >= 2:
            signals.append('size_differs')
        groups.append({
            'kind': 'episode',
            'series': title,
            'series_ids': sorted({member.get('series_id') for member in members}),
            'tmdb_id': ident[1] if ident[0] == 'tmdb' else None,
            'season': season,
            'episode': number,
            'code': f'S{season:02d}E{number:02d}',
            'confidence': 'low' if size_outlier else 'high',
            'signals': signals,
            'files': [_public_file(member) for member in members],
        })
    groups.sort(key=lambda group: (fold(group['series']), group['season'], group['episode'], group['files'][0]['path']))
    return groups


def _public_file(row):
    return {
        'id': row.get('id'),
        'title': row.get('title') or '',
        'year': str(row.get('year') or '').strip(),
        'path': row.get('path') or '',
        'size': _pos_int(row.get('size')),
        'runtime': _pos_int(row.get('runtime')),
        'tmdb_id': _int(row.get('tmdb_id')),
        'series_id': row.get('series_id'),
        'season': _int(row.get('season')),
        'episode': _int(row.get('episode')),
    }


def _runtime_relation(runtimes):
    if len(runtimes) < 2:
        return False, False
    lo, hi = min(runtimes), max(runtimes)
    if hi - lo <= max(RUNTIME_SLACK_MIN, RUNTIME_SLACK_RATIO * hi):
        return True, False
    return False, True


def _size_relation(sizes):
    if len(sizes) < 2:
        return False, False
    lo, hi = min(sizes), max(sizes)
    if not hi:
        return False, False
    if lo / hi >= SIZE_MATCH_RATIO:
        return True, False
    if lo < SMALL_FILE and hi > SMALL_FILE_RATIO * lo:
        return False, True
    return False, False


def _holes(numbers):
    nums = sorted(set(numbers))
    if len(nums) < 2:
        return []
    missing = []
    for left, right in zip(nums, nums[1:]):
        missing.extend(range(left + 1, right))
    return missing


def _title_key(title):
    key = re.sub(r'\s+', ' ', fold(title or '')).strip()
    return key if len(key) >= 2 else ''


def _int(value):
    if value is None or value == '':
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _pos_int(value):
    number = _int(value)
    return number if number and number > 0 else None


def _ranges(numbers):
    nums = sorted(set(numbers))
    if not nums:
        return ''
    chunks = []
    start = prev = nums[0]
    for number in nums[1:]:
        if number == prev + 1:
            prev = number
            continue
        chunks.append(f'{start}-{prev}' if start != prev else str(start))
        start = prev = number
    chunks.append(f'{start}-{prev}' if start != prev else str(start))
    return ', '.join(chunks)


def _format_missing(shows):
    if not shows:
        return ['  None.']
    lines = []
    for show in shows:
        label = show['title'] or 'Untitled'
        if show.get('year'):
            label += f" ({show['year']})"
        lines.append(f'  {label}')
        for season in show['seasons']:
            if season.get('truncated'):
                text = (f"    Season {season['season']}: {season['missing_count']} missing "
                        f"between {season['have'][0]} and {season['have'][-1]}")
            else:
                text = (f"    Season {season['season']}: missing {_ranges(season['missing'])} "
                        f"(have {_ranges(season['have'])})")
            if season.get('suspicious'):
                text += ' — large gap, check file names'
            lines.append(text)
        if show['missing_seasons']:
            text = f"    Missing seasons: {_ranges(show['missing_seasons'])} (have {_ranges(show['have_seasons'])})"
            if show.get('suspicious_seasons'):
                text += ' — large gap, check folder names'
            lines.append(text)
    return lines


def _format_dupes(dupes):
    movies, episodes = dupes.get('movies') or [], dupes.get('episodes') or []
    if not movies and not episodes:
        return ['  None.']
    lines = []
    if movies:
        lines.append('  Movies')
        for group in movies:
            year = f" ({group['year']})" if group.get('year') else ''
            signals = ', '.join(group.get('signals') or [])
            lines.append(f"    {group['title']}{year} — {group['confidence']} ({signals})")
            for item in group['files']:
                lines.append(f"      {item['path']}{_file_facts(item)}")
    if episodes:
        lines.append('  Episodes')
        for group in episodes:
            signals = ', '.join(group.get('signals') or [])
            lines.append(f"    {group['series']} {group['code']} — {group['confidence']} ({signals})")
            for item in group['files']:
                lines.append(f"      {item['path']}{_file_facts(item)}")
    return lines


def _file_facts(item):
    bits = []
    if item.get('size'):
        bits.append(_format_size(item['size']))
    if item.get('runtime'):
        bits.append(f"{item['runtime']} min")
    return f"  ({', '.join(bits)})" if bits else ''


def _format_size(size):
    value = float(size)
    for unit in ('B', 'KB', 'MB', 'GB', 'TB'):
        if value < 1024 or unit == 'TB':
            return f'{value:.0f} {unit}' if unit == 'B' else f'{value:.1f} {unit}'
        value /= 1024
    return f'{size} B'


def _format_nosubs(items):
    if not items:
        return ['  None.']
    lines = []
    for item in items:
        if item['kind'] == 'episode':
            label = f"{item.get('series') or item.get('title') or 'Episode'} {item.get('code') or ''}".strip()
        else:
            label = item.get('title') or 'Movie'
            if item.get('year'):
                label += f" ({item['year']})"
        if item.get('embedded') is False:
            embedded = 'no embedded subtitles'
        else:
            embedded = 'embedded not checked'
        lines.append(f"  {item['kind']}  {label}  {item.get('path') or ''}  [{embedded}]")
    return lines


def _default_sidecar(path):
    from .subtitles import local_subtitles
    return local_subtitles(path)


_LANG_ALIASES = {
    'tr': 'tr', 'tur': 'tr', 'turkish': 'tr', 'turkce': 'tr', 'türkçe': 'tr',
    'en': 'en', 'eng': 'en', 'english': 'en', 'ingilizce': 'en',
}


def _norm_lang(value):
    s = (value or '').strip().lower()
    if not s:
        return ''
    return _LANG_ALIASES.get(s) or _LANG_ALIASES.get(fold(s)) or s


def _has_sub_match(res, norm_lang):
    if res is None or res is False:
        return False
    if isinstance(res, bool):
        return res if not norm_lang else False
    if isinstance(res, (list, tuple)):
        if not norm_lang:
            return bool(res)
        return any(_norm_lang((s or {}).get('lang')) == norm_lang for s in res)
    return bool(res)


def _fetch_aired_map(series, fetch_tmdb=None):
    if fetch_tmdb is None:
        try:
            from . import config, metadata
        except Exception as exc:
            return {}, [f'TMDb lookup is unavailable ({exc}).']
        if not getattr(config, 'TMDB_KEY', ''):
            return {}, ['TMDb key is not configured; falling back to database-only episode gaps.']
        fetch_tmdb = metadata.tmdb

    tmdb_ids = sorted({_int(row.get('tmdb_id')) for row in series.values() if _int(row.get('tmdb_id'))})
    today = date.today().isoformat()
    aired_map = {}
    failed = 0
    for tid in tmdb_ids:
        try:
            show = fetch_tmdb(f'/tv/{tid}', language='en-US')
        except Exception:
            failed += 1
            continue
        if not show:
            continue
        season_nums = sorted({
            _int(s.get('season_number'))
            for s in (show.get('seasons') or [])
            if _int(s.get('season_number')) and _int(s.get('season_number')) > 0
            and (not s.get('air_date') or s.get('air_date') <= today)
        })
        by_season = {}
        for snum in season_nums:
            try:
                sdata = fetch_tmdb(f'/tv/{tid}/season/{snum}', language='en-US')
            except Exception:
                failed += 1
                continue
            eps = set()
            for ep in (sdata or {}).get('episodes') or []:
                ad = ep.get('air_date') or ''
                enum = _int(ep.get('episode_number'))
                if ad and ad <= today and enum and enum > 0:
                    eps.add(enum)
            if eps:
                by_season[snum] = eps
        if by_season:
            aired_map[tid] = by_season
    notes = [f'TMDb lookup failed for {failed} request(s); partial results shown.'] if failed else []
    return aired_map, notes


def _default_probe(lang=None):
    try:
        from .media import probe
    except Exception as exc:
        return (lambda _path: None), f'Embedded subtitle check is unavailable ({exc}).'

    def probe_streams(path):
        try:
            info = probe(path) or {}
        except Exception:
            return None
        if not info.get('video') and not info.get('duration') and not info.get('audio'):
            return None
        subs = info.get('subs') or []
        if lang:
            return any(_norm_lang(s.get('lang')) == lang for s in subs)
        return bool(subs)

    return probe_streams, None


if __name__ == '__main__':
    raise SystemExit(main())
