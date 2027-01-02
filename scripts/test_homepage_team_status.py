import unittest
from pathlib import Path
import sys
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from IPL.services.standings import getSeasonTeamStatus


class HomepageTeamStatusTests(unittest.TestCase):
    def test_orders_franchises_by_name_and_marks_season_records(self):
        teams = getSeasonTeamStatus([
            SimpleNamespace(team_name='CSK', P=2, W=1, L=0),
            SimpleNamespace(team_name='DC', P=2, W=0, L=2),
            SimpleNamespace(team_name='MI', P=0, W=0, L=0),
        ])

        self.assertEqual(
            [team['name'] for team in teams],
            sorted(team['name'] for team in teams),
        )
        by_code = {team['code']: team for team in teams}
        self.assertTrue(by_code['CSK']['unbeaten'])
        self.assertFalse(by_code['CSK']['yet_to_win'])
        self.assertTrue(by_code['DC']['yet_to_win'])
        self.assertFalse(by_code['DC']['unbeaten'])
        self.assertFalse(by_code['MI']['unbeaten'])
        self.assertFalse(by_code['MI']['yet_to_win'])

    def test_missing_standings_rows_are_inactive(self):
        teams = getSeasonTeamStatus([])

        self.assertEqual(len(teams), 10)
        self.assertTrue(all(not team['unbeaten'] and not team['yet_to_win']
                            for team in teams))


if __name__ == '__main__':
    unittest.main()
