"""Canned player-stats fixtures, used while the live feed is unavailable."""
import random

# ------------------------------------------------------------------ stats stand-in
# These fixtures retain the legacy shape internally and are adapted to the new
# API response shape before reaching the profile page.
#
#   .../squad_details/MS%20Dhoni?stats=bowler-gaps      pick one explicitly
#   STUB_PLAYER_STATS = True                            pick by the player's role
#
# Values are strings and years run newest-first, like the old feed.

STUB_PLAYER_STATS = False

_STUB_SEASONS = ('2026', '2025', '2024', '2023', '2022', '2021', '2020', '2019', '2018', '2017', '2016', '2015', '2014', '2013', '2012', '2011', '2010', '2009', '2008')

_STUB_SHAPES = {
    'all':  _STUB_SEASONS,                               # ever-present
    'gaps': ('2026', '2024', '2023', '2020', '2019'),    # in and out of the side
    'none': (),                                          # uncapped, never played
}

# runs per innings, strike rate, wickets per innings, economy. wpi None means
# the player does not bowl at all, which is a shape the page has to render too.
_STUB_PROFILE = {
    'batter':     {'rpi': (30, 48), 'sr': (134, 162), 'wpi': None,       'econ': None},
    'bowler':     {'rpi': (4, 12),  'sr': (92, 128),  'wpi': (1.0, 1.8), 'econ': (7.2, 9.1)},
    'allrounder': {'rpi': (18, 33), 'sr': (126, 154), 'wpi': (0.5, 1.1), 'econ': (7.8, 9.6)},
}

_STUB_ROLE_OF = {'Batter': 'batter', 'Wicket Keeper': 'batter',
                 'Bowler': 'bowler', 'All Rounder': 'allrounder'}

# TeamName comes through as the full name; squad-details.js maps it back to the
# abbreviation, so a fixture that changes team exercises that lookup.
_STUB_TEAMS = ('Chennai Super Kings', 'Mumbai Indians', 'Rajasthan Royals',
               'Gujarat Titans', 'Punjab Kings', 'Delhi Capitals')
_STUB_TEAM_ABBREVIATIONS = {
    'Chennai Super Kings': 'CSK',
    'Delhi Capitals': 'DC',
    'Gujarat Titans': 'GT',
    'Mumbai Indians': 'MI',
    'Punjab Kings': 'PBKS',
    'Rajasthan Royals': 'RR',
}

_STUB_BAT_SUM = ('Matches', 'Innings', 'NotOuts', 'Runs', 'Balls', 'Hundreds',
                 'Fifties', 'Fours', 'Sixes', 'Catches', 'Stumpings')
_STUB_BOWL_SUM = ('Matches', 'Innings', 'Balls', 'Runs', 'Wickets', 'FourWkts', 'FiveWkts')


def _stub_overs(balls):
    """Balls to the cricket over count: 47 balls is 7.5 overs, not 7.83."""
    return f'{balls // 6}.{balls % 6}'


def _stub_bat_season(rng, role, year, team):
    """One season of batting, held as numbers so Overall can be summed from it."""
    matches = rng.randint(9, 16)
    innings = max(1, matches - rng.randint(0, 2))
    not_outs = min(innings - 1, rng.randint(0, 4 if role == 'bowler' else 2))
    runs = int(innings * rng.uniform(*_STUB_PROFILE[role]['rpi']))
    balls = max(1, int(runs * 100.0 / rng.uniform(*_STUB_PROFILE[role]['sr'])))
    hundreds = 1 if role == 'batter' and runs >= 520 and rng.random() < 0.4 else 0
    best = 100 + rng.randint(1, 22) if hundreds else max(1, int(runs * rng.uniform(0.22, 0.38)))
    return {'Year': year, 'TeamName': team, 'Matches': matches, 'Innings': innings,
            'NotOuts': not_outs, 'Runs': runs, 'Balls': balls,
            'Best': min(best, runs) or 1, 'BestNO': bool(not_outs and rng.random() < 0.4),
            'Hundreds': hundreds, 'Fifties': max(0, runs // 135 - hundreds),
            'Fours': int(runs * rng.uniform(0.085, 0.125)),
            'Sixes': int(runs * rng.uniform(0.035, 0.075)),
            'Catches': rng.randint(1, 9),
            'Stumpings': rng.randint(0, 4) if role == 'batter' else 0}


def _stub_bowl_season(rng, role, year, team, matches):
    """The bowling half of the same season, or None for someone who never bowls."""
    prof = _STUB_PROFILE[role]
    if prof['wpi'] is None:
        return None
    innings = max(1, matches - rng.randint(0, 3))
    balls = innings * rng.randint(18, 24)
    runs = int(balls / 6.0 * rng.uniform(*prof['econ']))
    wickets = max(0, int(innings * rng.uniform(*prof['wpi'])))
    best_w = min(wickets, rng.randint(2, 5))
    return {'Year': year, 'TeamName': team, 'Matches': matches, 'Innings': innings,
            'Balls': balls, 'Runs': runs, 'Wickets': wickets,
            'BestW': best_w, 'BestR': rng.randint(9, 38),
            'FourWkts': 1 if best_w >= 4 else 0, 'FiveWkts': 1 if best_w >= 5 else 0}


def _stub_bat_feed(s):
    """Season numbers -> the string-valued row the feed actually sends."""
    outs = max(1, s['Innings'] - s['NotOuts'])
    return {'Year': s['Year'], 'Matches': str(s['Matches']), 'Innings': str(s['Innings']),
            'NotOuts': str(s['NotOuts']), 'Runs': str(s['Runs']),
            'BallsFaced': str(s['Balls']),
            'HighestScore': f"{s['Best']}{'*' if s['BestNO'] else ''}",
            'BattingAvg': f"{s['Runs'] / outs:.2f}",
            'StrikeRate': f"{s['Runs'] * 100.0 / s['Balls']:.2f}",
            'Hundreds': str(s['Hundreds']), 'Fifties': str(s['Fifties']),
            'Fours': str(s['Fours']), 'Sixes': str(s['Sixes']),
            'Catches': str(s['Catches']), 'Stumpings': str(s['Stumpings']),
            'TeamName': s['TeamName']}


def _stub_bowl_feed(s):
    wkts = max(1, s['Wickets'])
    return {'Year': s['Year'], 'Matches': str(s['Matches']), 'Innings': str(s['Innings']),
            'Overs': _stub_overs(s['Balls']), 'Runs': str(s['Runs']),
            'Wickets': str(s['Wickets']), 'BBM': f"{s['BestW']}/{s['BestR']}",
            'Average': f"{s['Runs'] / wkts:.2f}" if s['Wickets'] else '-',
            'Econ': f"{s['Runs'] * 6.0 / s['Balls']:.2f}",
            'StrikeRate': f"{s['Balls'] / wkts:.2f}" if s['Wickets'] else '-',
            'FourWkts': str(s['FourWkts']), 'FiveWkts': str(s['FiveWkts']),
            'TeamName': s['TeamName']}


def _stub_never_bowled(matches, team):
    """What the career row looks like for a batter who has never bowled."""
    return {'Year': 'Overall', 'Matches': str(matches), 'Innings': '0', 'Overs': '0.0',
            'Runs': '0', 'Wickets': '0', 'BBM': '-', 'Average': '-', 'Econ': '-',
            'StrikeRate': '-', 'FourWkts': '0', 'FiveWkts': '0', 'TeamName': team}


def _build_stub(role, shape, seed):
    years = _STUB_SHAPES[shape]
    if not years:
        # An empty legacy fixture for testing the uncapped-player state.
        return {'Overall': {'batting': None, 'bowling': None}, 'years': None}

    rng = random.Random(seed)
    current, former = rng.sample(_STUB_TEAMS, 2)
    bat, bowl = [], []
    for i, year in enumerate(years):
        team = current if i < 3 else former      # traded three seasons ago
        season = _stub_bat_season(rng, role, year, team)
        bat.append(season)
        spell = _stub_bowl_season(rng, role, year, team, season['Matches'])
        # On a patchy career, leave one season batted-but-not-bowled: that is
        # the only way to reach the per-year "bowling is None" branch.
        if spell and not (shape == 'gaps' and i == 1):
            bowl.append(spell)

    bat_all = {k: sum(s[k] for s in bat) for k in _STUB_BAT_SUM}
    peak = max(bat, key=lambda s: s['Best'])
    bat_all.update({'Year': 'Overall', 'TeamName': current,
                    'Best': peak['Best'], 'BestNO': peak['BestNO']})

    if bowl:
        bowl_all = {k: sum(s[k] for s in bowl) for k in _STUB_BOWL_SUM}
        haul = max(bowl, key=lambda s: (s['BestW'], -s['BestR']))
        bowl_all.update({'Year': 'Overall', 'TeamName': current,
                         'Matches': bat_all['Matches'],
                         'BestW': haul['BestW'], 'BestR': haul['BestR']})
        career_bowling = _stub_bowl_feed(bowl_all)
    else:
        career_bowling = _stub_never_bowled(bat_all['Matches'], current)

    stats = {'Overall': {'batting': _stub_bat_feed(bat_all), 'bowling': career_bowling},
             'years': [s['Year'] for s in bat]}
    for season in bat:
        spell = next((s for s in bowl if s['Year'] == season['Year']), None)
        stats[season['Year']] = {'batting': _stub_bat_feed(season),
                                 'bowling': _stub_bowl_feed(spell) if spell else None}
    return stats


# Seeded, so a given fixture is the same on every restart and a layout change
# can be compared against the last screenshot.
DUMMY_PLAYER_STATS = {
    f'{role}-{shape}': _build_stub(role, shape, 4200 + i)
    for i, (role, shape) in enumerate((r, s) for r in _STUB_PROFILE for s in _STUB_SHAPES)
}


def stub_player_stats(key=None, role=None, seed=0):
    """Return a legacy-shaped fixture for the profile page.

    `key` is a ?stats= value such as "bowler-gaps". With no key, and only when
    STUB_PLAYER_STATS is on, a fixture is picked from the player's own role so
    that browsing the squad shows all three career shapes. Returns None when
    neither applies, which tells the caller to go to the live feed.
    """
    if key:
        return DUMMY_PLAYER_STATS.get(key)
    if not STUB_PLAYER_STATS:
        return None
    shape = ('all', 'gaps', 'none')[int(seed or 0) % 3]
    return DUMMY_PLAYER_STATS[f"{_STUB_ROLE_OF.get(role, 'batter')}-{shape}"]


def _team_payload(row):
    name = row.get('TeamName')
    if not name:
        return None
    return {'name': name, 'abbreviation': _STUB_TEAM_ABBREVIATIONS.get(name)}


def _batting_row(row):
    return {
        'season': row.get('Year') if row.get('Year') != 'Overall' else None,
        'team': _team_payload(row),
        'matches': row.get('Matches'),
        'notOuts': row.get('NotOuts'),
        'runs': row.get('Runs'),
        'highScore': row.get('HighestScore'),
        'average': row.get('BattingAvg'),
        'ballsFaced': row.get('BallsFaced'),
        'strikeRate': row.get('StrikeRate'),
        'hundreds': row.get('Hundreds'),
        'fifties': row.get('Fifties'),
        'fours': row.get('Fours'),
        'sixes': row.get('Sixes'),
        'catches': row.get('Catches'),
        'stumpings': row.get('Stumpings'),
    }


def _balls_from_overs(overs):
    try:
        whole_overs, balls = str(overs).split('.', 1)
        return str(int(whole_overs) * 6 + int(balls[:1]))
    except (TypeError, ValueError):
        return None


def _bowling_row(row):
    return {
        'season': row.get('Year') if row.get('Year') != 'Overall' else None,
        'team': _team_payload(row),
        'matches': row.get('Matches'),
        'balls': _balls_from_overs(row.get('Overs')),
        'runs': row.get('Runs'),
        'wickets': row.get('Wickets'),
        'bestBowling': row.get('BBM'),
        'average': row.get('Average'),
        'economy': row.get('Econ'),
        'strikeRate': row.get('StrikeRate'),
        'fourWickets': row.get('FourWkts'),
        'fiveWickets': row.get('FiveWkts'),
    }


def stub_stats_payload(stats, role):
    """Adapt a legacy stub fixture to the player-stats API response shape."""
    career = stats.get('Overall') or {}
    batting = career.get('batting')
    bowling = career.get('bowling')
    years = stats.get('years') or []

    batting_rows = [
        _batting_row(stats[year]['batting'])
        for year in years
        if stats.get(year) and stats[year].get('batting')
    ]
    bowling_rows = [
        _bowling_row(stats[year]['bowling'])
        for year in years
        if stats.get(year) and stats[year].get('bowling')
    ]
    batting_career = _batting_row(batting) if batting else {}
    bowling_career = _bowling_row(bowling) if bowling else {}
    played_for = []
    seen_teams = set()
    for row in batting_rows:
        team = row.get('team')
        abbreviation = team and team.get('abbreviation')
        if abbreviation and abbreviation not in seen_teams:
            played_for.append(team)
            seen_teams.add(abbreviation)

    cards = []

    def add_card(metric, label, value):
        if value is not None:
            cards.append({'metric': metric, 'label': label, 'value': str(value)})

    if batting or bowling:
        add_card('matches', 'Matches',
                 (batting or {}).get('Matches') or (bowling or {}).get('Matches'))

        if role == 'Bowler':
            add_card('wickets', 'Total Wickets', (bowling or {}).get('Wickets'))
            add_card('bowling-average', 'Bowling Average', (bowling or {}).get('Average'))
            add_card('economy', 'Economy Rate', (bowling or {}).get('Econ'))
            add_card('best-bowling-figures', 'Best Bowling Figures', (bowling or {}).get('BBM'))
        elif role == 'Wicket Keeper':
            add_card('catches', 'Catches', (batting or {}).get('Catches'))
            add_card('stumpings', 'Stumpings', (batting or {}).get('Stumpings'))
            add_card('runs', 'Runs', (batting or {}).get('Runs'))
            add_card('strike-rate', 'Strike Rate', (batting or {}).get('StrikeRate'))
        elif role == 'All Rounder':
            add_card('runs', 'Total Runs', (batting or {}).get('Runs'))
            add_card('wickets', 'Total Wickets', (bowling or {}).get('Wickets'))
            add_card('strike-rate', 'Batting Strike Rate', (batting or {}).get('StrikeRate'))
            add_card('economy', 'Bowling Economy', (bowling or {}).get('Econ'))
        else:
            add_card('runs', 'Total Runs', (batting or {}).get('Runs'))
            add_card('batting-average', 'Batting Average', (batting or {}).get('BattingAvg'))
            add_card('strike-rate', 'Strike Rate', (batting or {}).get('StrikeRate'))
            add_card('high-score', 'Highest Score', (batting or {}).get('HighestScore'))

    return {
        'summaryCards': cards,
        'playedFor': played_for,
        'careerTables': {
            'batting': {'rows': batting_rows, 'career': batting_career},
            'bowling': {'rows': bowling_rows, 'career': bowling_career},
        },
        'years': years,
    }
