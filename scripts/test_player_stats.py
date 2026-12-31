"""Focused tests for the IPL player-stats API and its profile consumers."""

from pathlib import Path
import json
import sys
import unittest
from unittest.mock import MagicMock, patch
from urllib.parse import parse_qs, urlparse

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from IPL.config import playerStatsURL
from IPL.services.player_stats import get_player_stats
from IPL.services.player_stats_stub import DUMMY_PLAYER_STATS, stub_stats_payload
from IPL.services.toppers import _potm_player_stats


def api_envelope(data=None):
    return {
        'status': 200,
        'data': data or {
            'timelineFilter': {
                'tags': [
                    {'name': 'Career', 'slug': 'career'},
                    {'name': '2026', 'slug': '2026'},
                    {'name': '2025', 'slug': '2025'},
                ],
            },
            'careerTables': {
                'batting': {
                    'rows': [
                        {'season': '2026', 'matches': '10', 'runs': '250'},
                        {'season': '2025', 'matches': '8', 'runs': '120'},
                    ],
                    'career': {'matches': '18', 'runs': '370'},
                },
                'bowling': {
                    'rows': [{'season': '2026', 'matches': '10', 'wickets': '4'}],
                    'career': {'matches': '18', 'wickets': '4'},
                },
            },
            'summaryCards': [{'metric': 'runs', 'label': 'Runs', 'value': '370'}],
        },
        'error': {},
    }


class PlayerStatsApiTests(unittest.TestCase):
    @patch('IPL.services.player_stats.urlopen')
    def test_fetches_and_unwraps_new_api_payload(self, urlopen):
        response = MagicMock()
        response.status = 200
        response.read.return_value = json.dumps(api_envelope()).encode('utf-8')
        response.__enter__.return_value = response
        urlopen.return_value = response

        stats = get_player_stats('player-id')

        request = urlopen.call_args[0][0]
        self.assertEqual(
            request.full_url,
            f'{playerStatsURL}player-id/stats?timeline=career&channel=web',
        )
        self.assertEqual(
            parse_qs(urlparse(request.full_url).query),
            {'timeline': ['career'], 'channel': ['web']},
        )
        urlopen.assert_called_once_with(request, timeout=15)
        self.assertEqual(stats['years'], ['2026', '2025'])
        self.assertEqual(stats['careerTables']['batting']['rows'][0]['runs'], '250')

    @patch('IPL.services.player_stats.urlopen')
    def test_rejects_non_success_api_envelope(self, urlopen):
        response = MagicMock()
        response.status = 200
        response.read.return_value = b'{"status":500,"data":null,"error":"unavailable"}'
        response.__enter__.return_value = response
        urlopen.return_value = response

        self.assertIsNone(get_player_stats('player-id'))

    def test_stub_fixture_adapts_to_api_shape_and_cricket_balls(self):
        fixture = DUMMY_PLAYER_STATS['bowler-all']

        stats = stub_stats_payload(fixture, 'Bowler')

        self.assertEqual(stats['summaryCards'][1]['metric'], 'wickets')
        self.assertEqual(len(stats['playedFor']), 2)
        self.assertEqual(
            stats['playedFor'][0]['name'],
            fixture['2026']['batting']['TeamName'],
        )
        self.assertTrue(all(team['abbreviation'] for team in stats['playedFor']))
        overs = fixture['2026']['bowling']['Overs']
        whole_overs, balls = overs.split('.', 1)
        expected_balls = str(int(whole_overs) * 6 + int(balls[:1]))
        self.assertEqual(stats['careerTables']['bowling']['rows'][0]['balls'], expected_balls)
        self.assertEqual(stats['careerTables']['batting']['rows'][0]['season'], '2026')

    def test_empty_stub_remains_empty_in_new_shape(self):
        fixture = DUMMY_PLAYER_STATS['batter-none']

        stats = stub_stats_payload(fixture, 'Batter')

        self.assertEqual(stats['summaryCards'], [])
        self.assertEqual(stats['careerTables']['batting']['rows'], [])
        self.assertEqual(stats['years'], [])

    def test_stub_adapter_supports_each_squad_role(self):
        fixtures = (
            ('batter-all', 'Batter'),
            ('bowler-all', 'Bowler'),
            ('allrounder-all', 'All Rounder'),
            ('batter-all', 'Wicket Keeper'),
        )
        for fixture_key, role in fixtures:
            with self.subTest(role=role):
                stats = stub_stats_payload(DUMMY_PLAYER_STATS[fixture_key], role)
                self.assertTrue(stats['summaryCards'])
                self.assertTrue(stats['careerTables']['batting']['rows'])

    def test_potm_fields_use_new_rows_and_keep_unavailable_values_none(self):
        stats = api_envelope()['data']

        fields = _potm_player_stats(stats)

        self.assertEqual(fields, {
            'matches': 10,
            'innings': None,
            'runs': 250,
            'wickets': 4,
        })

    def test_potm_fields_are_none_when_current_season_is_absent(self):
        self.assertEqual(_potm_player_stats(None), {
            'matches': None,
            'innings': None,
            'runs': None,
            'wickets': None,
        })


if __name__ == '__main__':
    unittest.main()
