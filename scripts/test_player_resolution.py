import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from IPL.services.players import find_player


class SqlSquadRow:
    def __init__(self, values):
        self._mapping = values


class PlayerResolutionTests(unittest.TestCase):
    def test_sql_row_with_jersey_column_resolves_name_and_team_by_column(self):
        row = SqlSquadRow({
            'id': 42,
            'Player_ID': 975975,
            'Jersey_No': '17',
            'Name': 'Tim David',
            'Team': 'RCB',
            'Captain': 'N',
            'Keeper': 'N',
            'Overseas': 'Y',
        })

        match = find_player('Tim David', [row], team='RCB')

        self.assertIsNotNone(match)
        self.assertEqual(match[2], 'Tim David')
        self.assertEqual(match[3], 'RCB')
        self.assertEqual(match[6], 'Y')

    def test_legacy_positional_squad_rows_still_resolve(self):
        match = find_player('Tim David', [(42, 975975, 'Tim David', 'RCB', 'N', 'N', 'Y')])

        self.assertIsNotNone(match)
        self.assertEqual(match[2], 'Tim David')
        self.assertEqual(match[3], 'RCB')


if __name__ == '__main__':
    unittest.main()
