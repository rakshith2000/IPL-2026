import unittest
from types import SimpleNamespace
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from IPL.services.result_validation import (
    MATCH_TYPES,
    ResultValidationError,
    parse_match_result,
)
from IPL.services.results import _reduced_note


class MatchResultValidationTests(unittest.TestCase):
    def setUp(self):
        self.fixture = SimpleNamespace(
            Match_No='1',
            Team_A='A',
            Team_B='B',
        )

    def result(self, match_type, **extra):
        form = {'match': '1', 'match_type': match_type}
        form.update(extra)
        return parse_match_result(form, self.fixture)

    def test_all_match_types_are_declared(self):
        self.assertEqual(len(MATCH_TYPES), 11)

    def test_normal(self):
        data = self.result(
            'NORMAL',
            runsA='180', oversA='20.0', wktsA='4',
            runsB='170', oversB='20.0', wktsB='7',
            wt='A', win_type='runs', win_by='10',
        )
        self.assertEqual(data['match_type'], 'NORMAL')
        self.assertEqual(data['team_A']['maxOvers'], 20)

    def test_reduced_overs(self):
        data = self.result(
            'REDUCED_OVERS',
            overs_per_side='14.0',
            reduced_reason='Rain',
            runsA='120', oversA='14.0', wktsA='4',
            runsB='115', oversB='13.5', wktsB='8',
            wt='A', win_type='runs', win_by='5',
        )
        self.assertEqual(data['team_A']['maxOvers'], 14.0)

    def test_dls_and_reduced_dls(self):
        common = {
            'runsA': '150', 'oversA': '20.0', 'wktsA=': '4',
            'runsB': '145', 'oversB': '18.0', 'wktsB': '7',
            'dls_runsA': '150', 'dls_oversA': '20.0',
            'dls_runsB': '145', 'dls_oversB': '18.0',
            'dls_target': '146', 'dls_overs': '18.0',
            'dls_reason': 'Rain',
            'wt': 'B', 'win_type': 'wickets', 'win_by': '3',
        }
        common['wktsA'] = '4'
        common.pop('wktsA=', None)
        dls = self.result('DLS', **common)
        reduced_common = dict(common)
        reduced_common.update({'runsA': '135', 'oversA': '18.0', 'runsB': '130', 'oversB': '18.0',
                               'dls_runsA': '135', 'dls_runsB': '130',
                               'dls_oversA': '18.0', 'dls_oversB': '18.0',
                               'dls_target': '131', 'dls_overs': '18.0'})
        reduced = self.result('REDUCED_OVERS_DLS', overs_per_side='18.0',
                              reduced_reason='Rain before play', **reduced_common)
        self.assertEqual(dls['match_type'], 'DLS')
        self.assertEqual(reduced['team_A']['maxOvers'], 18.0)

    def test_super_over(self):
        data = self.result(
            'SUPER_OVER',
            tied_runsA='150', tied_oversA='20.0', tied_wktsA='6',
            tied_runsB='150', tied_oversB='20.0', tied_wktsB='7',
            regulation_batting_first='A',
            so1_runsA='12', so1_oversA='1.0', so1_wktsA='1',
            so1_runsB='10', so1_oversB='1.0', so1_wktsB='2',
            superover_winner='A', superover_win_type='runs', superover_win_by='2',
        )
        self.assertEqual(len(data['team_A']['SO']), 1)
        self.assertEqual(data['regulation_batting_first'], 'A')

    def test_multiple_super_overs(self):
        data = self.result(
            'MULTIPLE_SUPER_OVERS',
            tied_runsA='150', tied_oversA='20.0', tied_wktsA='6',
            tied_runsB='150', tied_oversB='20.0', tied_wktsB='7',
            regulation_batting_first='B',
            so1_runsA='12', so1_oversA='1.0', so1_wktsA='1',
            so1_runsB='12', so1_oversB='1.0', so1_wktsB='1',
            so2_runsA='16', so2_oversA='1.0', so2_wktsA='1',
            so2_runsB='14', so2_oversB='1.0', so2_wktsB='2',
            superover_winner='A', superover_win_type='runs', superover_win_by='2',
        )
        self.assertEqual(len(data['team_A']['SO']), 2)

    def test_tie_no_super_over(self):
        data = self.result(
            'TIE_NO_SUPER_OVER',
            tied_runsA='150', tied_oversA='20.0', tied_wktsA='6',
            tied_runsB='150', tied_oversB='20.0', tied_wktsB='7',
            tied_reason='No Super Over could be completed',
        )
        self.assertEqual(data['match_type'], 'TIE_NO_SUPER_OVER')
        self.assertEqual(data['team_A']['maxOvers'], 20.0)

    def test_tied_reduced_overs_only_when_selected(self):
        data = self.result(
            'TIE_NO_SUPER_OVER',
            tied_reduced_overs='yes', overs_per_side='14.0', reduced_reason='Rain',
            tied_runsA='100', tied_oversA='14.0', tied_wktsA='6',
            tied_runsB='100', tied_oversB='14.0', tied_wktsB='7',
            tied_reason='No Super Over could be completed',
        )
        self.assertEqual(data['team_A']['maxOvers'], 14.0)

    def test_reduced_overs_requires_reason(self):
        with self.assertRaises(ResultValidationError):
            self.result(
                'REDUCED_OVERS',
                overs_per_side='14.0',
                runsA='120', oversA='14.0', wktsA='4',
                runsB='115', oversB='13.5', wktsB='8',
                wt='A', win_type='runs', win_by='5',
            )

    def test_reduced_result_text_uses_overs_wording(self):
        self.assertEqual(
            _reduced_note({
                'team_A': {'maxOvers': 11.0},
                'reduced_reason': 'rain',
            }),
            '11 overs game due to rain',
        )

    def test_no_result_types(self):
        for match_type in (
            'NO_RESULT_WITHOUT_TOSS',
            'NO_RESULT_AFTER_TOSS',
            'NO_RESULT_AFTER_PLAY',
        ):
            extra = {'abandon_reason': 'Rain'}
            if match_type == 'NO_RESULT_AFTER_PLAY':
                extra.update({
                    'abandon_runsA': '40', 'abandon_oversA': '5.0', 'abandon_wktsA': '2',
                    'abandon_runsB': '0', 'abandon_oversB': '0.0', 'abandon_wktsB': '0',
                })
            data = self.result(match_type, **extra)
            self.assertEqual(data['match_type'], match_type)

    def test_abandoned_during_super_over(self):
        data = self.result(
            'ABANDONED_DURING_SUPER_OVER',
            tied_runsA='150', tied_oversA='20.0', tied_wktsA='6',
            tied_runsB='150', tied_oversB='20.0', tied_wktsB='7',
            tied_reason='Super Over process abandoned',
        )
        self.assertEqual(data['match_type'], 'ABANDONED_DURING_SUPER_OVER')

    def test_rejects_invalid_wickets(self):
        with self.assertRaises(ResultValidationError):
            self.result(
                'NORMAL',
                runsA='180', oversA='20.0', wktsA='11',
                runsB='170', oversB='20.0', wktsB='7',
                wt='A', win_type='runs', win_by='10',
            )

    def test_rejects_invalid_overs_fraction(self):
        with self.assertRaises(ResultValidationError):
            self.result(
                'NORMAL',
                runsA='180', oversA='20.6', wktsA='4',
                runsB='170', oversB='20.0', wktsB='7',
                wt='A', win_type='runs', win_by='10',
            )

    def test_rejects_missing_fields(self):
        with self.assertRaises(ResultValidationError):
            self.result('NORMAL')


if __name__ == '__main__':
    unittest.main()
