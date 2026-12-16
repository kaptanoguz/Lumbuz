"""Read-only archive audit. Run from the repo root: python -m unittest discover -s tests -t ."""

import hashlib
import io
import json
import os
import sqlite3
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from homeflix.audit import (  # noqa: E402
    _anchor,
    audit,
    duplicate_groups,
    format_report,
    main,
    missing_episodes,
    videos_without_subtitles,
)
from homeflix.names import EXTRA_BASE  # noqa: E402


def _movie(mid, title, year, path, runtime=None, size=None, tmdb_id=None):
    return {'id': mid, 'title': title, 'year': year, 'path': path, 'runtime': runtime,
            'size': size, 'tmdb_id': tmdb_id, 'original_title': None}


def _series(sid, title, year='', tmdb_id=None, display_title=None):
    return {'id': sid, 'title': title, 'year': year, 'tmdb_id': tmdb_id, 'display_title': display_title}


def _episode(eid, sid, name, season, episode, path, runtime=None, size=None):
    return {'id': eid, 'series_id': sid, 'series_name': name, 'season': season, 'episode': episode,
            'title': f'{name} {season}x{episode}', 'path': path, 'filename': os.path.basename(path),
            'runtime': runtime, 'size': size}


class MissingTests(unittest.TestCase):
    def test_episode_and_season_holes(self):
        series = {1: _series(1, 'The Office', '2005', tmdb_id=9)}
        episodes = [
            _episode(1, 1, 'The Office', 1, 1, '/a/1.mkv'),
            _episode(2, 1, 'The Office', 1, 2, '/a/2.mkv'),
            _episode(3, 1, 'The Office', 1, 4, '/a/4.mkv'),
            _episode(4, 1, 'The Office', 3, 1, '/a/s3.mkv'),
        ]
        shows = missing_episodes(episodes, series)
        self.assertEqual(len(shows), 1)
        show = shows[0]
        self.assertEqual(show['title'], 'The Office')
        self.assertEqual(show['missing_seasons'], [2])
        self.assertEqual(show['seasons'][0]['missing'], [3])
        self.assertEqual(show['seasons'][0]['have'], [1, 2, 4])
        self.assertFalse(show['seasons'][0]['suspicious'])

    def test_ignores_extras_and_season_zero(self):
        series = {1: _series(1, 'Show')}
        episodes = [
            _episode(1, 1, 'Show', 1, 1, '/a/1.mkv'),
            _episode(2, 1, 'Show', 1, 2, '/a/2.mkv'),
            _episode(3, 1, 'Show', 0, 1, '/a/s00e01.mkv'),
            _episode(4, 1, 'Show', 0, 5, '/a/s00e05.mkv'),
            _episode(5, 1, 'Show', 1, EXTRA_BASE, '/a/extra.mkv'),
            _episode(6, 1, 'Show', 1, EXTRA_BASE + 3, '/a/extra2.mkv'),
        ]
        self.assertEqual(missing_episodes(episodes, series), [])

    def test_merges_series_with_the_same_tmdb_id(self):
        series = {
            1: _series(1, 'Office', tmdb_id=9),
            2: _series(2, 'The Office', tmdb_id=9),
        }
        episodes = [
            _episode(1, 1, 'Office', 1, 1, '/a/1.mkv'),
            _episode(2, 2, 'The Office', 1, 3, '/b/3.mkv'),
        ]
        shows = missing_episodes(episodes, series)
        self.assertEqual(shows[0]['series_ids'], [1, 2])
        self.assertEqual(shows[0]['seasons'][0]['missing'], [2])

    def test_large_hole_is_flagged(self):
        series = {1: _series(1, 'Show')}
        episodes = [
            _episode(1, 1, 'Show', 1, 1, '/a/1.mkv'),
            _episode(2, 1, 'Show', 1, 99, '/a/99.mkv'),
        ]
        season = missing_episodes(episodes, series)[0]['seasons'][0]
        self.assertTrue(season['suspicious'])
        self.assertEqual(season['missing_count'], 97)
        self.assertFalse(season['truncated'])


class DupeTests(unittest.TestCase):
    def test_same_title_and_year(self):
        movies = [
            _movie(1, 'Inception', '2010', '/a.mkv', runtime=148, size=1_500_000_000),
            _movie(2, 'Inception', '2010', '/b.mkv', runtime=148, size=2_000_000_000),
            _movie(3, 'Inception', '2012', '/c.mkv'),
        ]
        groups = duplicate_groups(movies, [], {})['movies']
        self.assertEqual(len(groups), 1)
        self.assertEqual(sorted(item['path'] for item in groups[0]['files']), ['/a.mkv', '/b.mkv'])
        self.assertEqual(groups[0]['confidence'], 'high')
        self.assertIn('runtime', groups[0]['signals'])
        self.assertIn('size_differs', groups[0]['signals'])

    def test_different_years_are_not_dupes(self):
        movies = [
            _movie(1, 'Dune', '1984', '/a.mkv'),
            _movie(2, 'Dune', '2021', '/b.mkv'),
        ]
        self.assertEqual(duplicate_groups(movies, [], {})['movies'], [])

    def test_same_tmdb_id_links_different_titles(self):
        movies = [
            _movie(1, 'Yerel Ad', '2010', '/a.mkv', tmdb_id=42),
            _movie(2, 'Local Name', '2010', '/b.mkv', tmdb_id=42),
        ]
        groups = duplicate_groups(movies, [], {})['movies']
        self.assertEqual(len(groups), 1)
        self.assertEqual(groups[0]['tmdb_id'], 42)
        self.assertIn('tmdb_id', groups[0]['signals'])
        self.assertEqual(groups[0]['confidence'], 'high')

    def test_missing_year_attaches_only_when_one_year_is_known(self):
        one_year = [
            _movie(1, 'Arrival', '2016', '/a.mkv', runtime=116),
            _movie(2, 'Arrival', '', '/b.mkv', runtime=116),
        ]
        group = duplicate_groups(one_year, [], {})['movies'][0]
        self.assertEqual(group['confidence'], 'high')
        self.assertIn('year_inferred', group['signals'])

        two_years = [
            _movie(1, 'Dune', '1984', '/a.mkv'),
            _movie(2, 'Dune', '2021', '/b.mkv'),
            _movie(3, 'Dune', '', '/c.mkv'),
        ]
        self.assertEqual(duplicate_groups(two_years, [], {})['movies'], [])

    def test_runtime_and_size_heuristics(self):
        cut = duplicate_groups([
            _movie(1, 'Blade Runner', '1982', '/theatrical.mkv', runtime=117),
            _movie(2, 'Blade Runner', '1982', '/final.mkv', runtime=117 + 40),
        ], [], {})['movies'][0]
        self.assertEqual(cut['confidence'], 'low')
        self.assertIn('runtime_differs', cut['signals'])

        trailer = duplicate_groups([
            _movie(1, 'Arrival', '2016', '/film.mkv', size=2_000_000_000, tmdb_id=7),
            _movie(2, 'Arrival', '2016', '/trailer.mkv', size=10 * 1024 * 1024, tmdb_id=7),
        ], [], {})['movies'][0]
        self.assertEqual(trailer['confidence'], 'low')
        self.assertIn('size_outlier', trailer['signals'])

        copy = duplicate_groups([
            _movie(1, 'Arrival', '2016', '/a.mkv', size=1000, runtime=116),
            _movie(2, 'Arrival', '2016', '/b.mkv', size=1004, runtime=116),
        ], [], {})['movies'][0]
        self.assertIn('size', copy['signals'])
        self.assertEqual(copy['confidence'], 'high')

    def test_episode_dupes_skip_extras(self):
        series = {1: _series(1, 'Show', tmdb_id=3)}
        episodes = [
            _episode(1, 1, 'Show', 1, 1, '/a.mkv', size=700_000_000),
            _episode(2, 1, 'Show', 1, 1, '/b.mkv', size=900_000_000),
            _episode(3, 1, 'Show', 1, EXTRA_BASE, '/extra1.mkv'),
            _episode(4, 1, 'Show', 1, EXTRA_BASE + 1, '/extra2.mkv'),
        ]
        groups = duplicate_groups([], episodes, series)['episodes']
        self.assertEqual(len(groups), 1)
        self.assertEqual(groups[0]['code'], 'S01E01')
        self.assertEqual(groups[0]['confidence'], 'high')
        self.assertEqual(sorted(item['path'] for item in groups[0]['files']), ['/a.mkv', '/b.mkv'])

    def test_episode_dupes_merge_on_tmdb_id(self):
        series = {1: _series(1, 'Show', tmdb_id=3), 2: _series(2, 'Show US', tmdb_id=3)}
        episodes = [
            _episode(1, 1, 'Show', 2, 4, '/a.mkv'),
            _episode(2, 2, 'Show US', 2, 4, '/b.mkv'),
        ]
        groups = duplicate_groups([], episodes, series)['episodes']
        self.assertEqual(groups[0]['series_ids'], [1, 2])
        self.assertIn('tmdb_id', groups[0]['signals'])


class NosubsTests(unittest.TestCase):
    def test_sidecar_and_embedded(self):
        entries = [
            {'kind': 'movie', 'id': 1, 'title': 'A', 'year': '2001', 'path': '/a.mkv',
             'series': None, 'season': None, 'episode': None, 'code': None},
            {'kind': 'movie', 'id': 2, 'title': 'B', 'year': '', 'path': '/b.mkv',
             'series': None, 'season': None, 'episode': None, 'code': None},
            {'kind': 'movie', 'id': 3, 'title': 'C', 'year': '', 'path': '/c.mkv',
             'series': None, 'season': None, 'episode': None, 'code': None},
        ]

        def sidecar(path):
            return path == '/b.mkv'

        def probe(path):
            return {'/a.mkv': False, '/c.mkv': True, '/b.mkv': False}[path]

        found = videos_without_subtitles(entries, sidecar, probe)
        self.assertEqual([item['path'] for item in found], ['/a.mkv'])
        self.assertFalse(found[0]['sidecar'])
        self.assertIs(found[0]['embedded'], False)

    def test_unknown_embedded_stays_in_the_list(self):
        entries = [{'kind': 'movie', 'id': 1, 'title': 'A', 'year': '', 'path': '/a.mkv',
                    'series': None, 'season': None, 'episode': None, 'code': None}]
        found = videos_without_subtitles(entries, lambda _path: [], probe_streams=None)
        self.assertIsNone(found[0]['embedded'])

    def test_real_sidecar_rules(self):
        data = tempfile.mkdtemp()
        os.environ['LUMBUZ_DATA_DIR'] = data
        try:
            from homeflix.subtitles import local_subtitles
        except ModuleNotFoundError as exc:
            self.skipTest(f'subtitle helper dependencies are not installed ({exc})')

        root = tempfile.mkdtemp()
        alone = os.path.join(root, 'alone')
        os.makedirs(os.path.join(alone, 'Subs'))
        video = os.path.join(alone, 'Film.mkv')
        open(video, 'wb').close()
        self.assertEqual(local_subtitles(video), [])
        open(os.path.join(alone, 'Subs', 'tr.srt'), 'wb').close()
        self.assertTrue(local_subtitles(video))

        shared = os.path.join(root, 'shared')
        os.makedirs(os.path.join(shared, 'Subs'))
        first = os.path.join(shared, 'One.mkv')
        second = os.path.join(shared, 'Two.mkv')
        open(first, 'wb').close()
        open(second, 'wb').close()
        open(os.path.join(shared, 'Subs', 'tr.srt'), 'wb').close()
        self.assertEqual(local_subtitles(first), [])
        open(os.path.join(shared, 'One.en.srt'), 'wb').close()
        self.assertTrue(local_subtitles(first))
        self.assertEqual(local_subtitles(second), [])


class AuditIntegrationTests(unittest.TestCase):
    def _db(self, root, movies, series, episodes, dirs=None):
        parent = tempfile.mkdtemp(prefix='lumbuz audit ')
        fd, path = tempfile.mkstemp(suffix='.db', dir=parent)
        os.close(fd)
        conn = sqlite3.connect(path)
        conn.executescript("""
            CREATE TABLE config (key TEXT PRIMARY KEY, value TEXT);
            CREATE TABLE movies (
                id INTEGER PRIMARY KEY, title TEXT, year TEXT, path TEXT,
                runtime INTEGER, size INTEGER, tmdb_id INTEGER, original_title TEXT);
            CREATE TABLE series (
                id INTEGER PRIMARY KEY, title TEXT, year TEXT, tmdb_id INTEGER, display_title TEXT);
            CREATE TABLE episodes (
                id INTEGER PRIMARY KEY, series_id INTEGER, series_name TEXT, season INTEGER,
                episode INTEGER, title TEXT, path TEXT, filename TEXT, runtime INTEGER);
        """)
        if dirs is None:
            dirs = {'movie_dirs': json.dumps([root]), 'series_dirs': json.dumps([root])}
        for key, value in dirs.items():
            conn.execute('INSERT INTO config (key, value) VALUES (?, ?)', (key, value))
        for row in movies:
            conn.execute('INSERT INTO movies (id, title, year, path, runtime, size, tmdb_id) VALUES (?, ?, ?, ?, ?, ?, ?)',
                         (row['id'], row['title'], row['year'], row['path'], row['runtime'], row['size'], row['tmdb_id']))
        for row in series:
            conn.execute('INSERT INTO series (id, title, year, tmdb_id, display_title) VALUES (?, ?, ?, ?, ?)',
                         (row['id'], row['title'], row['year'], row['tmdb_id'], row['display_title']))
        for row in episodes:
            conn.execute(
                'INSERT INTO episodes (id, series_id, series_name, season, episode, title, path, filename, runtime) '
                'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)',
                (row['id'], row['series_id'], row['series_name'], row['season'], row['episode'],
                 row['title'], row['path'], row['filename'], row['runtime']))
        conn.commit()
        conn.close()
        return path

    def test_readonly_and_reports(self):
        root = tempfile.mkdtemp()
        film = os.path.join(root, 'Inception.mkv')
        copy = os.path.join(root, 'Inception copy.mkv')
        ep1 = os.path.join(root, 'E01.mkv')
        ep3 = os.path.join(root, 'E03.mkv')
        for path in (film, copy, ep1, ep3):
            open(path, 'wb').close()
        open(film + '.srt', 'wb').close()
        movies = [
            _movie(1, 'Inception', '2010', film, runtime=148, size=1000),
            _movie(2, 'Inception', '2010', copy, runtime=148, size=1000),
        ]
        series = [_series(1, 'Show', '2010')]
        episodes = [
            _episode(1, 1, 'Show', 1, 1, ep1),
            _episode(2, 1, 'Show', 1, 3, ep3),
        ]
        db = self._db(root, movies, series, episodes)
        def digest(path):
            with open(path, 'rb') as handle:
                return hashlib.sha256(handle.read()).hexdigest()

        before = digest(db)
        seen = []

        def sidecar(path):
            seen.append(path)
            return path == film

        result = audit(db_path=db, sidecar=sidecar)
        after = digest(db)
        self.assertEqual(before, after)
        self.assertFalse(os.path.exists(db + '-journal'))
        self.assertFalse(os.path.exists(db + '-wal'))
        self.assertTrue(result['ok'])
        self.assertTrue(result['drive_available'])
        self.assertEqual(result['missing'][0]['seasons'][0]['missing'], [2])
        self.assertEqual(len(result['dupes']['movies']), 1)
        self.assertEqual(sorted(item['path'] for item in result['nosubs']), sorted([copy, ep1, ep3]))
        self.assertTrue(seen)
        text = format_report(result)
        self.assertIn('Season 1: missing 2', text)
        self.assertIn('Inception (2010)', text)
        self.assertIn('Show S01E01', text)

    def test_unmounted_drive_does_not_touch_files(self):
        root = '/no/such/lumbuz-mount/Film'
        movies = [_movie(1, 'Inception', '2010', root + '/a.mkv', size=10),
                  _movie(2, 'Inception', '2010', root + '/b.mkv', size=10)]
        episodes = [_episode(1, 1, 'Show', 1, 1, root + '/e1.mkv'),
                    _episode(2, 1, 'Show', 1, 3, root + '/e3.mkv')]
        db = self._db(root, movies, [_series(1, 'Show')], episodes)

        def boom(_path):
            raise AssertionError('file check ran while the drive was unavailable')

        result = audit(db_path=db, sidecar=boom, stat_size=boom, probe_streams=boom, probe_embedded=True)
        self.assertTrue(result['ok'])
        self.assertFalse(result['drive_available'])
        self.assertEqual(result['reason'], 'drive-unavailable')
        self.assertEqual(result['nosubs'], [])
        self.assertEqual(len(result['dupes']['movies']), 1)
        self.assertEqual(result['missing'][0]['seasons'][0]['missing'], [2])
        self.assertIn('not available', format_report(result))

    def test_missing_database_exits_cleanly(self):
        missing = os.path.join(tempfile.mkdtemp(), 'nope.db')
        result = audit(db_path=missing)
        self.assertFalse(result['ok'])
        self.assertEqual(result['reason'], 'no-database')
        self.assertIsNone(result['missing'])
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = main(['all', '--json', '--db', missing])
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(buf.getvalue())['reason'], 'no-database')

    def test_cli_json_and_bad_report(self):
        root = tempfile.mkdtemp()
        db = self._db(root, [], [], [])
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = main(['dupes', '--json', '--db', db])
        self.assertEqual(code, 0)
        payload = json.loads(buf.getvalue())
        self.assertEqual(payload['dupes'], {'movies': [], 'episodes': []})
        self.assertIsNone(payload['missing'])
        with redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit) as caught:
                main(['nope', '--db', db])
        self.assertEqual(caught.exception.code, 2)

    def test_anchor_is_the_volume_not_the_file(self):
        self.assertEqual(_anchor('/media/oguz/BackupPlus/Film/Inception.mkv'), '/media/oguz/BackupPlus')
        self.assertEqual(_anchor('/mnt/disk/Diziler/Show/S01E01.mkv'), '/mnt/disk')
        self.assertEqual(_anchor('/run/media/oguz/Backup/a.mkv'), '/run/media/oguz/Backup')

    def test_nosubs_lang_filter(self):
        entries = [
            {'kind': 'movie', 'id': 1, 'title': 'Has TR', 'year': '2024', 'path': '/a.mkv'},
            {'kind': 'movie', 'id': 2, 'title': 'Only EN', 'year': '2024', 'path': '/b.mkv'},
            {'kind': 'movie', 'id': 3, 'title': 'Embedded TR', 'year': '2024', 'path': '/c.mkv'},
        ]

        def sidecar(path):
            if path == '/a.mkv':
                return [{'lang': 'tur', 'label': 'Türkçe'}]
            if path == '/b.mkv':
                return [{'lang': 'en', 'label': 'English'}]
            return []

        def probe(path):
            if path == '/c.mkv':
                return [{'lang': 'turkish'}]
            return [{'lang': 'eng'}]

        out = videos_without_subtitles(entries, sidecar, probe_streams=probe, lang='tr')
        self.assertEqual([item['id'] for item in out], [2])
        self.assertEqual(out[0]['missing_lang'], 'tr')

    def test_tmdb_finds_season_end_and_missing_aired_season(self):
        root = tempfile.mkdtemp()
        open(os.path.join(root, 'e1.mkv'), 'w').close()
        movies = []
        series = [_series(1, 'Show', tmdb_id=999)]
        episodes = [
            _episode(1, 1, 'Show', 1, 1, os.path.join(root, 'e1.mkv')),
            _episode(2, 1, 'Show', 1, 2, os.path.join(root, 'e2.mkv')),
        ]
        db = self._db(root, movies, series, episodes)

        def fake_tmdb(path, **_kw):
            if path == '/tv/999':
                return {'seasons': [
                    {'season_number': 1, 'air_date': '2020-01-01'},
                    {'season_number': 2, 'air_date': '2021-01-01'},
                    {'season_number': 3, 'air_date': '2099-01-01'},
                ]}
            if path == '/tv/999/season/1':
                return {'episodes': [
                    {'episode_number': 1, 'air_date': '2020-01-01'},
                    {'episode_number': 2, 'air_date': '2020-01-08'},
                    {'episode_number': 3, 'air_date': '2020-01-15'},
                    {'episode_number': 4, 'air_date': '2099-01-01'},
                ]}
            if path == '/tv/999/season/2':
                return {'episodes': [
                    {'episode_number': 1, 'air_date': '2021-01-01'},
                ]}
            return None

        result = audit('missing', db_path=db, tmdb=True, fetch_tmdb=fake_tmdb)
        self.assertTrue(result['ok'])
        self.assertEqual(len(result['missing']), 1)
        show = result['missing'][0]
        self.assertEqual(show['seasons'][0]['missing'], [3])
        self.assertEqual(show['missing_seasons'], [2])


if __name__ == '__main__':
    unittest.main()
