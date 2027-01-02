"""Focused tests for the paginated season-stats feed and DB refresh."""

from pathlib import Path
import sys
import unittest
from unittest.mock import patch

from flask import Flask
from sqlalchemy import text

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from IPL import db
from IPL.config import SEASON_YEAR, statsList
from IPL.models import Squad, Toppers, migrate_toppers_season
from IPL.services.toppers import (
    _LEGACY_ROW_FIELDS,
    _enrich_player_row,
    _fetch_player_stats_for_leaderboards,
    _fetch_stat_rows,
    get_stats,
    _normalized_stat_row,
    update_toppers,
)


def leaderboard_page(page, total_pages, rows, total_rows):
    return {
        'status': 200,
        'data': {
            'leaderboard': {
                'rows': rows,
                'meta': {
                    'page': page,
                    'pageSize': 10,
                    'totalPages': total_pages,
                    'totalRows': total_rows,
                },
            },
        },
        'error': {},
    }


def _category_labels():
    return [label for group in statsList.values() for label in group]


class FakeResponse:
    def __init__(self, payload, error=None):
        self.payload = payload
        self.error = error

    def raise_for_status(self):
        if self.error:
            raise self.error

    def json(self):
        return self.payload


class FakeSession:
    def __init__(self, pages):
        self.pages = pages
        self.calls = []

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False

    def get(self, _url, params, timeout, **_kwargs):
        self.calls.append((params, timeout))
        page = params['page']
        slug = params['stat']
        return self.pages[(slug, page)]


class SeasonStatsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = Flask(__name__)
        cls.app.config.update(
            SQLALCHEMY_DATABASE_URI='sqlite://',
            SQLALCHEMY_TRACK_MODIFICATIONS=False,
        )
        db.init_app(cls.app)

    def setUp(self):
        with self.app.app_context():
            db.create_all()

    def tearDown(self):
        with self.app.app_context():
            db.session.remove()
            db.drop_all()

    def test_category_config_contains_the_25_requested_slugs(self):
        categories = [slug for group in statsList.values() for slug in group.values()]
        self.assertEqual(len(categories), 25)
        self.assertEqual(len(set(categories)), 25)

    def test_existing_toppers_rows_are_backfilled_with_current_season(self):
        with self.app.app_context():
            db.drop_all()
            db.session.execute(text(
                'CREATE TABLE toppers (id INTEGER PRIMARY KEY, '
                'category VARCHAR(255), stats JSON)'
            ))
            db.session.execute(text(
                "INSERT INTO toppers (category, stats) VALUES "
                "('Most Runs', '[]')"
            ))
            db.session.commit()

            previous_season = str(int(SEASON_YEAR) - 1)
            migrate_toppers_season(previous_season)
            row = db.session.execute(
                text('SELECT season FROM toppers WHERE category = :category'),
                {'category': 'Most Runs'},
            ).one()

        self.assertEqual(row[0], previous_season)

    def test_fetches_all_pages_from_nested_meta(self):
        pages = {
            ('most-runs', 1): FakeResponse(
                leaderboard_page(1, 2, [{'id': 1}], 2)
            ),
            ('most-runs', 2): FakeResponse(
                leaderboard_page(2, 2, [{'id': 2}], 2)
            ),
        }
        session = FakeSession(pages)

        rows = _fetch_stat_rows(session, 'most-runs')

        self.assertEqual(rows, [{'id': 1}, {'id': 2}])
        self.assertEqual([call[0]['page'] for call in session.calls], [1, 2])
        self.assertTrue(all(call[0]['channel'] == 'web' for call in session.calls))
        self.assertTrue(all(call[0]['season'] == SEASON_YEAR for call in session.calls))
        self.assertTrue(all(call[0]['stat'] == 'most-runs' for call in session.calls))
        self.assertTrue(all(call[1] == 20 for call in session.calls))

    def test_empty_leaderboard_metadata_is_a_valid_empty_result(self):
        session = FakeSession({
            ('most-runs', 1): FakeResponse(leaderboard_page(1, 0, [], 0)),
        })

        self.assertEqual(_fetch_stat_rows(session, 'most-runs'), [])
        self.assertEqual(len(session.calls), 1)

    def test_normalizes_new_cells_and_keeps_unavailable_legacy_fields_null(self):
        row = {
            'teamAbbreviation': 'RR',
            'cells': [
                {'key': 'player', 'data': {'name': 'Vaibhav Sooryavanshi'}},
                {'key': 'team', 'data': {'name': 'Rajasthan Royals'}},
                {'key': 'mts', 'data': '16'},
                {'key': 'runs', 'data': '776'},
                {'key': 'sr', 'data': '237.31'},
            ],
        }

        normalized = _normalized_stat_row(row, 'batting_stats', [])

        self.assertEqual(normalized['PlayerName'], 'Vaibhav Sooryavanshi')
        self.assertEqual(normalized['TeamCode'], 'RR')
        self.assertEqual(normalized['Matches'], '16')
        self.assertEqual(normalized['TotalRuns'], '776')
        self.assertEqual(normalized['StrikeRate'], '237.31')
        self.assertIsNone(normalized['HighestScore'])
        self.assertEqual(set(normalized), set(_LEGACY_ROW_FIELDS))

    def test_awards_distinguish_mvp_players_from_fair_play_teams(self):
        player = {
            'teamAbbreviation': 'RR',
            'cells': [
                {'key': 'player', 'data': {'name': 'Player One'}},
                {'key': 'team', 'data': {'name': 'Rajasthan Royals'}},
                {'key': 'pts', 'data': '436.50'},
            ],
        }
        team = {
            'teamAbbreviation': 'PBKS',
            'cells': [
                {'key': 'team', 'data': {'name': 'Punjab Kings'}},
                {'key': 'pts', 'data': '140'},
                {'key': 'mts', 'data': '14'},
                {'key': 'avg', 'data': '10.00'},
            ],
        }

        mvp = _normalized_stat_row(player, 'awards', [])
        fair_play = _normalized_stat_row(team, 'awards', [])

        self.assertEqual(mvp['IndexValue'], '436.50')
        self.assertIsNone(mvp['Points'])
        self.assertEqual(fair_play['Points'], '140')
        self.assertEqual(fair_play['TeamFullName'], 'Punjab Kings')

    def test_derives_team_code_from_full_name_when_abbreviation_is_missing(self):
        row = {
            'cells': [
                {'key': 'player', 'data': {'name': 'Player One'}},
                {'key': 'team', 'data': {'name': ' Rajasthan Royals '}},
                {'key': 'mts', 'data': '1'},
            ],
        }

        normalized = _normalized_stat_row(row, 'batting_stats', [])

        self.assertEqual(normalized['TeamCode'], 'RR')
        self.assertEqual(normalized['TeamName'], 'RR')

    def test_enrichment_uses_current_season_and_does_not_replace_category_values(self):
        row = {field: None for field in _LEGACY_ROW_FIELDS}
        row['TotalRuns'] = '776'
        player_stats = {
            'careerTables': {
                'batting': {
                    'rows': [
                        {'season': '2025', 'runs': '400', 'notOuts': '1'},
                        {
                            'season': '2026',
                            'innings': '8',
                            'runs': '700',
                            'notOuts': '5',
                            'highScore': '108*',
                            'average': '50.00',
                            'ballsFaced': '480',
                            'strikeRate': '145.83',
                            'hundreds': '1',
                            'fifties': '5',
                            'fours': '70',
                            'sixes': '20',
                        },
                    ],
                },
                'bowling': {
                    'rows': [{
                        'season': '2026',
                        'innings': '12',
                        'balls': '63',
                        'runs': '92',
                        'wickets': '4',
                        'bestBowling': '2/18',
                        'average': '23.00',
                        'economy': '8.76',
                        'strikeRate': '15.75',
                        'fourWickets': '0',
                        'fiveWickets': '0',
                    }],
                },
            },
        }

        _enrich_player_row(row, player_stats)

        self.assertEqual(row['TotalRuns'], '776')
        self.assertEqual(row['Innings'], '8')
        self.assertEqual(row['NotOuts'], '5')
        self.assertEqual(row['HighestScore'], '108*')
        self.assertEqual(row['Centuries'], '1')
        self.assertEqual(row['FiftyPlusRuns'], '5')
        self.assertEqual(row['OversBowled'], '10.3')
        self.assertEqual(row['TotalRunsConceded'], '92')
        self.assertEqual(row['BowlingAverage'], '23.00')
        self.assertIsNone(row['ThreeWickets'])

        bowling_row = {field: None for field in _LEGACY_ROW_FIELDS}
        _enrich_player_row(bowling_row, player_stats, 'bowling_stats')
        self.assertEqual(bowling_row['Innings'], '12')

        historical_row = {field: None for field in _LEGACY_ROW_FIELDS}
        _enrich_player_row(
            historical_row, player_stats, 'batting_stats', season='2025'
        )
        self.assertEqual(historical_row['TotalRuns'], '400')
        self.assertEqual(historical_row['NotOuts'], '1')

    def test_player_stats_are_fetched_once_per_url_across_categories(self):
        row = {'PlayerName': 'Player One', 'TeamCode': 'RR'}
        fetched = {
            'Most Runs': [row],
            'Most 50s': [dict(row)],
        }
        squad_rows = [(1, 1, 'Player One', 'RR', 'player-url')]

        with patch(
            'IPL.services.toppers.get_player_stats',
            return_value={'careerTables': {}},
        ) as get_player_stats:
            urls_by_identity, stats_by_url = _fetch_player_stats_for_leaderboards(
                fetched, squad_rows
            )

        self.assertEqual(urls_by_identity[('player one', 'rr')], 'player-url')
        self.assertIn('player-url', stats_by_url)
        get_player_stats.assert_called_once_with('player-url')

    def test_refresh_replaces_only_current_season_categories_and_preserves_potm(self):
        player_row = {
            'teamAbbreviation': 'RR',
            'cells': [
                {'key': 'player', 'data': {'name': 'Player One'}},
                {'key': 'team', 'data': {'name': 'Rajasthan Royals'}},
                {'key': 'mts', 'data': '1'},
                {'key': 'runs', 'data': '10'},
            ],
        }
        pages = {}
        for group in statsList.values():
            for slug in group.values():
                rows = [player_row] if slug == 'most-runs' else []
                pages[(slug, 1)] = FakeResponse(
                    leaderboard_page(1, 1, rows, len(rows))
                )
        session = FakeSession(pages)
        previous_season = str(int(SEASON_YEAR) - 1)

        with self.app.app_context():
            potm_stats = [{'name': 'POTM sentinel'}]
            db.session.add_all([
                Toppers(category='Most POTM', season=SEASON_YEAR, stats=potm_stats),
                Toppers(category='Most Runs', season=SEASON_YEAR, stats=[{'old': True}]),
                Toppers(category='Obsolete category', season=SEASON_YEAR, stats=[{'old': True}]),
            ])
            db.session.commit()

            with patch(
                'IPL.services.toppers.requests.Session', return_value=session
            ), patch('IPL.services.toppers.get_player_stats', return_value=None):
                update_toppers()

            current = {
                row.category: row.stats
                for row in Toppers.query.filter_by(season=SEASON_YEAR).all()
            }
            previous = {
                row.category: row.stats
                for row in Toppers.query.filter_by(season=previous_season).all()
            }

        self.assertEqual(set(current), {'Most POTM'} | {
            label for group in statsList.values() for label in group
        })
        self.assertEqual(current['Most POTM'], potm_stats)
        self.assertEqual(current['Most Runs'][0]['TotalRuns'], '10')
        self.assertNotIn('Obsolete category', current)
        self.assertEqual(set(previous), {
            label for group in statsList.values() for label in group
        })
        self.assertEqual(previous['Most Runs'][0]['TotalRuns'], '10')
        self.assertEqual(
            {call[0]['season'] for call in session.calls},
            {SEASON_YEAR, previous_season},
        )
        self.assertTrue(all(
            current[label] == []
            for group in statsList.values()
            for label in group
            if label != 'Most Runs'
        ))

    def test_empty_current_season_uses_previous_snapshot_and_reports_year(self):
        previous_season = str(int(SEASON_YEAR) - 1)
        labels = [label for group in statsList.values() for label in group]
        with self.app.app_context():
            db.session.add_all(
                Toppers(
                    category=label,
                    season=previous_season,
                    stats=[{'PlayerName': 'Previous leader'}] if label == 'Most Runs' else [],
                )
                for label in labels
            )
            db.session.add(Toppers(category='Most POTM', season=SEASON_YEAR, stats=[]))
            db.session.commit()

            session = FakeSession({
                ('most-runs', 1): FakeResponse(leaderboard_page(1, 0, [], 0)),
            })
            with patch(
                'IPL.services.toppers.requests.Session', return_value=session
            ):
                update_toppers()
            payload = get_stats()

        self.assertEqual(payload['season'], previous_season)
        self.assertEqual(payload['targetSeason'], SEASON_YEAR)
        self.assertTrue(payload['isFallback'])
        self.assertEqual(
            payload['stats']['Most Runs'][0]['PlayerName'],
            'Previous leader',
        )

    def test_refresh_enriches_rows_once_per_player(self):
        player_row = {
            'teamAbbreviation': 'RR',
            'cells': [
                {'key': 'player', 'data': {'name': 'Player One'}},
                {'key': 'team', 'data': {'name': 'Rajasthan Royals'}},
                {'key': 'mts', 'data': '16'},
                {'key': 'runs', 'data': '776'},
            ],
        }
        pages = {}
        for group in statsList.values():
            for slug in group.values():
                rows = [player_row] if slug in ('most-runs', 'most-fifties') else []
                pages[(slug, 1)] = FakeResponse(
                    leaderboard_page(1, 1, rows, len(rows))
                )
        session = FakeSession(pages)
        player_stats = {
            'careerTables': {
                'batting': {
                    'rows': [{
                        'season': SEASON_YEAR,
                        'notOuts': '5',
                        'highScore': '108*',
                        'average': '48.50',
                        'strikeRate': '237.31',
                        'hundreds': '1',
                        'fifties': '5',
                        'fours': '70',
                        'sixes': '20',
                        'ballsFaced': '327',
                    }],
                },
                'bowling': {'rows': []},
            },
        }

        with self.app.app_context():
            db.session.add_all([
                Squad(Name='Player One', Team='RR', URL_ID='player-url'),
                Toppers(category='Most POTM', season=SEASON_YEAR, stats=[]),
                *[
                    Toppers(
                        category=label,
                        season=str(int(SEASON_YEAR) - 1),
                        stats=[{'PlayerName': 'Previous leader'}] if label == 'Most Runs' else [],
                    )
                    for label in _category_labels()
                ],
            ])
            db.session.commit()

            with patch('IPL.services.toppers.update_potm'), patch(
                'IPL.services.toppers.requests.Session', return_value=session
            ), patch(
                'IPL.services.toppers.get_player_stats',
                return_value=player_stats,
            ) as get_player_stats:
                update_toppers()

            most_runs = Toppers.query.filter_by(
                category='Most Runs', season=SEASON_YEAR
            ).one().stats[0]
            most_fifties = (
                Toppers.query.filter_by(category='Most 50s', season=SEASON_YEAR).one().stats[0]
            )

        get_player_stats.assert_called_once_with('player-url')
        self.assertEqual(most_runs['TotalRuns'], '776')
        self.assertEqual(most_runs['NotOuts'], '5')
        self.assertEqual(most_runs['HighestScore'], '108*')
        self.assertEqual(most_runs['Fours'], '70')
        self.assertEqual(most_fifties['FiftyPlusRuns'], '5')
        self.assertEqual(set(most_runs), set(_LEGACY_ROW_FIELDS))

    def test_failed_fetch_does_not_change_existing_categories(self):
        pages = {
            (next(iter(next(iter(statsList.values())).values())), 1):
                FakeResponse(None, error=RuntimeError('feed unavailable')),
        }
        session = FakeSession(pages)

        with self.app.app_context():
            db.session.add_all([
                Toppers(category='Most POTM', stats=[{'name': 'POTM sentinel'}]),
                Toppers(category='Obsolete category', stats=[{'old': True}]),
            ])
            db.session.commit()

            with patch('IPL.services.toppers.update_potm'), patch(
                'IPL.services.toppers.requests.Session', return_value=session
            ):
                with self.assertRaisesRegex(RuntimeError, 'feed unavailable'):
                    update_toppers()
            stored = {row.category: row.stats for row in Toppers.query.all()}

        self.assertEqual(stored['Most POTM'], [{'name': 'POTM sentinel'}])
        self.assertEqual(stored['Obsolete category'], [{'old': True}])


if __name__ == '__main__':
    unittest.main()
