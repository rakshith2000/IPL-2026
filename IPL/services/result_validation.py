"""Central validation and normalization for admin-entered match results."""

MATCH_TYPES = {
    'NORMAL',
    'REDUCED_OVERS',
    'DLS',
    'REDUCED_OVERS_DLS',
    'SUPER_OVER',
    'MULTIPLE_SUPER_OVERS',
    'TIE_NO_SUPER_OVER',
    'NO_RESULT_WITHOUT_TOSS',
    'NO_RESULT_AFTER_TOSS',
    'NO_RESULT_AFTER_PLAY',
    'ABANDONED_DURING_SUPER_OVER',
}

WINNER_TYPES = {
    'NORMAL', 'REDUCED_OVERS', 'DLS', 'REDUCED_OVERS_DLS',
    'SUPER_OVER', 'MULTIPLE_SUPER_OVERS',
}
TIED_TYPES = {'TIE_NO_SUPER_OVER', 'ABANDONED_DURING_SUPER_OVER'}
NO_RESULT_TYPES = {
    'NO_RESULT_WITHOUT_TOSS', 'NO_RESULT_AFTER_TOSS', 'NO_RESULT_AFTER_PLAY',
}


class ResultValidationError(ValueError):
    pass


def _int(form, name, default=None, minimum=0, maximum=None):
    raw = form.get(name)
    if raw is None or str(raw).strip() == '':
        if default is not None:
            return default
        raise ResultValidationError('Missing required field: {}'.format(name))
    try:
        value = int(raw)
    except (TypeError, ValueError):
        raise ResultValidationError('{} must be a whole number'.format(name))
    if value < minimum:
        raise ResultValidationError('{} must be at least {}'.format(name, minimum))
    if maximum is not None and value > maximum:
        raise ResultValidationError('{} must be at most {}'.format(name, maximum))
    return value


def _float(form, name, default=None, minimum=0.0, maximum=20.0):
    raw = form.get(name)
    if raw is None or str(raw).strip() == '':
        if default is not None:
            return default
        raise ResultValidationError('Missing required field: {}'.format(name))
    try:
        value = float(raw)
    except (TypeError, ValueError):
        raise ResultValidationError('{} must be numeric'.format(name))
    if value < minimum or value > maximum:
        raise ResultValidationError('{} is outside the valid overs range'.format(name))
    whole = int(value)
    balls = round((value - whole) * 10)
    if balls < 0 or balls > 5:
        raise ResultValidationError('{} is not a valid cricket overs value'.format(name))
    return value


def _allocation(form, match_type):
    if match_type in {'REDUCED_OVERS', 'REDUCED_OVERS_DLS'}:
        value = _float(form, 'overs_per_side', maximum=20.0)
        if value < 5:
            raise ResultValidationError('Overs per side must be at least 5')
        if value == 20:
            raise ResultValidationError('Use NORMAL or DLS for a 20-over match')
        return value
    if match_type in {'SUPER_OVER', 'MULTIPLE_SUPER_OVERS',
                      'TIE_NO_SUPER_OVER', 'ABANDONED_DURING_SUPER_OVER'}:
        if form.get('tied_reduced_overs') != 'yes':
            return 20.0
        value = _float(form, 'overs_per_side', maximum=20.0)
        if value < 5 or value == 20:
            raise ResultValidationError('Reduced regulation overs must be between 5 and less than 20')
        return value
    if form.get('overs_per_side') not in (None, ''):
        value = _float(form, 'overs_per_side', maximum=20.0)
        if 5 <= value <= 20:
            return value
    return 20.0


def _reduced_reason(form, allocation):
    if allocation == 20:
        return ''
    reason = (form.get('reduced_reason') or '').strip()
    if not reason:
        raise ResultValidationError('A reason is required for a reduced-overs match')
    return reason


def _innings(form, prefix, allocation, label, suffix=''):
    runs = _int(form, prefix + 'runs' + suffix, minimum=0)
    wkts = _int(form, prefix + 'wkts' + suffix, minimum=0, maximum=10)
    overs = _float(form, prefix + 'overs' + suffix, maximum=allocation)
    if wkts == 10 and overs > allocation:
        raise ResultValidationError('{} overs exceed the match allocation'.format(label))
    return {'runs': runs, 'overs': overs, 'wkts': wkts}


def _winner(form, fixture):
    team = form.get('wt') or form.get('superover_winner')
    if team not in {fixture.Team_A, fixture.Team_B}:
        raise ResultValidationError('Winning team must be one of the fixture teams')
    win_type = form.get('win_type') or form.get('superover_win_type')
    win_by = form.get('win_by') or form.get('superover_win_by')
    if win_type not in {'runs', 'wickets'}:
        raise ResultValidationError('Win type must be runs or wickets')
    margin = _int({'win_by': win_by}, 'win_by', minimum=1,
                  maximum=10 if win_type == 'wickets' else None)
    if win_type == 'wickets' and margin > 10:
        raise ResultValidationError('A team cannot win by more than 10 wickets')
    return {'win_team': team, 'win_type': win_type, 'win_by': margin}


def _super_overs(form, side, fixture, at_least=1):
    innings = []
    number = 1
    while ('so{}_runs{}'.format(number, side)) in form:
        innings.append({
            'runs': _int(form, 'so{}_runs{}'.format(number, side), minimum=0),
            'overs': _float(form, 'so{}_overs{}'.format(number, side),
                             default=0.0, maximum=1.0),
            'wkts': _int(form, 'so{}_wkts{}'.format(number, side),
                         minimum=0, maximum=10),
        })
        number += 1
    if at_least and len(innings) < at_least:
        raise ResultValidationError('At least one Super Over is required')
    return innings


def parse_match_result(form, fixture):
    """Validate and normalize an update POST into the existing result services."""
    match_type = (form.get('match_type') or '').strip().upper()
    if match_type not in MATCH_TYPES:
        raise ResultValidationError('Invalid match type')

    data = {'match': str(form.get('match') or fixture.Match_No), 'match_type': match_type}
    if str(data['match']) != str(fixture.Match_No):
        raise ResultValidationError('Submitted match does not match the fixture')

    if match_type in {'NORMAL', 'REDUCED_OVERS'}:
        allocation = _allocation(form, match_type)
        data['reduced_reason'] = _reduced_reason(form, allocation)
        data['team_A'] = _innings(form, '', allocation, 'Team A', 'A')
        data['team_B'] = _innings(form, '', allocation, 'Team B', 'B')
        data['team_A']['maxOvers'] = allocation
        data['team_B']['maxOvers'] = allocation
        data['result'] = _winner(form, fixture)
        return data

    if match_type in {'DLS', 'REDUCED_OVERS_DLS'}:
        allocation = _allocation(form, match_type)
        data['reduced_reason'] = _reduced_reason(form, allocation)
        data['team_A'] = _innings(form, '', allocation, 'Team A', 'A')
        data['team_B'] = _innings(form, '', allocation, 'Team B', 'B')
        data['team_A'].update({
            'runsDLS': _int(form, 'dls_runsA', minimum=0),
            'oversDLS': _float(form, 'dls_oversA', maximum=allocation),
        })
        data['team_B'].update({
            'runsDLS': _int(form, 'dls_runsB', minimum=0),
            'oversDLS': _float(form, 'dls_oversB', maximum=allocation),
        })
        target = _int(form, 'dls_target', minimum=1)
        target_overs = _float(form, 'dls_overs', minimum=0.1, maximum=allocation)
        data['team_A'].update({'revTarget': target, 'revOvers': target_overs})
        data['team_B'].update({'revTarget': target, 'revOvers': target_overs})
        data['team_A']['maxOvers'] = allocation
        data['team_B']['maxOvers'] = allocation
        data['dls_reason'] = (form.get('dls_reason') or '').strip()
        data['result'] = _winner(form, fixture)
        data['result'].update({'dls_target': target, 'dls_overs': target_overs})
        return data

    if match_type in {'SUPER_OVER', 'MULTIPLE_SUPER_OVERS',
                      'TIE_NO_SUPER_OVER', 'ABANDONED_DURING_SUPER_OVER'}:
        allocation = _allocation(form, match_type)
        data['reduced_reason'] = _reduced_reason(form, allocation)
        data['team_A'] = _innings(form, 'tied_', allocation, 'Team A', 'A')
        data['team_B'] = _innings(form, 'tied_', allocation, 'Team B', 'B')
        data['team_A']['maxOvers'] = allocation
        data['team_B']['maxOvers'] = allocation

        if form.get('tied_dls') == 'yes':
            target = _int(form, 'dls_target', minimum=1)
            target_overs = _float(form, 'dls_overs', minimum=0.1, maximum=allocation)
            for side in ('team_A', 'team_B'):
                data[side].update({
                    'runsDLS': _int(form, 'dls_runs{}'.format('A' if side == 'team_A' else 'B'), minimum=0),
                    'oversDLS': _float(form, 'dls_overs{}'.format('A' if side == 'team_A' else 'B'), maximum=allocation),
                    'revTarget': target,
                    'revOvers': target_overs,
                })
        elif data['team_A']['runs'] != data['team_B']['runs']:
            raise ResultValidationError('Regulation innings must be tied')

        if match_type in {'SUPER_OVER', 'MULTIPLE_SUPER_OVERS'}:
            first_batting = form.get('regulation_batting_first')
            if first_batting not in {fixture.Team_A, fixture.Team_B}:
                raise ResultValidationError('Select which team batted first in the tied innings')
            data['regulation_batting_first'] = first_batting
            data['team_A']['SO'] = _super_overs(form, 'A', fixture,
                                                at_least=2 if match_type == 'MULTIPLE_SUPER_OVERS' else 1)
            data['team_B']['SO'] = _super_overs(form, 'B', fixture,
                                                at_least=2 if match_type == 'MULTIPLE_SUPER_OVERS' else 1)
            if len(data['team_A']['SO']) != len(data['team_B']['SO']):
                raise ResultValidationError('Both teams must have the same number of Super Overs')
            if match_type == 'MULTIPLE_SUPER_OVERS':
                for index in range(len(data['team_A']['SO']) - 1):
                    if data['team_A']['SO'][index]['runs'] != data['team_B']['SO'][index]['runs']:
                        raise ResultValidationError('Only the final Super Over may decide the match')
            else:
                if len(data['team_A']['SO']) != 1:
                    raise ResultValidationError('Use MULTIPLE_SUPER_OVERS for more than one Super Over')
            data['result'] = {
                'so_win_team': form.get('superover_winner'),
                'so_win_type': form.get('superover_win_type'),
                'so_win_by': form.get('superover_win_by'),
            }
            winner = _winner({
                'wt': data['result']['so_win_team'],
                'win_type': data['result']['so_win_type'],
                'win_by': data['result']['so_win_by'],
            }, fixture)
            data['result'] = {
                'so_win_team': winner['win_team'],
                'so_win_type': winner['win_type'],
                'so_win_by': winner['win_by'],
            }
            return data

        data['reason'] = (form.get('tied_reason') or '').strip()
        if not data['reason']:
            raise ResultValidationError('A reason is required when no Super Over produces a winner')
        if match_type == 'TIE_NO_SUPER_OVER':
            data['team_A']['SO'] = []
            data['team_B']['SO'] = []
        else:
            data['team_A']['SO'] = _super_overs(form, 'A', fixture, at_least=0)
            data['team_B']['SO'] = _super_overs(form, 'B', fixture, at_least=0)
        return data

    if match_type in NO_RESULT_TYPES:
        data['reason'] = (form.get('abandon_reason') or '').strip()
        if not data['reason']:
            raise ResultValidationError('An abandonment reason is required')
        if match_type == 'NO_RESULT_WITHOUT_TOSS':
            data['toss_status'] = 'without_toss'
            data['team_A'] = {'runs': 0, 'overs': 0.0, 'wkts': 0}
            data['team_B'] = {'runs': 0, 'overs': 0.0, 'wkts': 0}
        elif match_type == 'NO_RESULT_AFTER_TOSS':
            data['toss_status'] = 'after_toss'
            data['team_A'] = {'runs': 0, 'overs': 0.0, 'wkts': 0}
            data['team_B'] = {'runs': 0, 'overs': 0.0, 'wkts': 0}
        else:
            data['toss_status'] = 'after_play'
            allocation = _allocation(form, 'NO_RESULT_AFTER_PLAY')
            data['team_A'] = _innings(form, 'abandon_', allocation, 'Team A', 'A')
            data['team_B'] = _innings(form, 'abandon_', allocation, 'Team B', 'B')
            data['team_A']['maxOvers'] = allocation
            data['team_B']['maxOvers'] = allocation
        return data

    raise ResultValidationError('Unsupported match type')
