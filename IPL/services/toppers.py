"""The stats leaderboards: refreshing them from the feed, and reading them back."""
import logging
from collections import Counter
from concurrent.futures import ThreadPoolExecutor

import requests
from sqlalchemy.sql import text

from .. import db
from ..models import Squad, Toppers
from ..config import SEASON_YEAR, full_name, statsList, seasonStatsURL
from ..utils.formatting import serialize
from .players import find_player
from .player_stats import get_player_stats

logger = logging.getLogger(__name__)

_TEAM_CODE_BY_NAME = {
    name.casefold(): code for code, name in full_name.items()
}

_LEGACY_ROW_FIELDS = (
    'PlayerName', 'StrikerName', 'BowlerName', 'TeamCode', 'TeamName',
    'TeamFullName', 'Matches', 'Innings', 'NotOuts', 'TotalRuns',
    'HighestScore', 'BattingAverage', 'StrikeRate', 'Centuries',
    'FiftyPlusRuns', 'Fours', 'Sixes', 'Balls', 'OversBowled',
    'TotalRunsConceded', 'Wickets', 'BBIW', 'BowlingAverage',
    'EconomyRate', 'BowlingSR', 'FourWickets', 'FiveWickets',
    'InningsRuns', 'InningsWickets', 'Maidens', 'DotBallsBowled',
    'IndexValue', 'caught', 'RunOut', 'Stumping', 'Points', 'No',
    'AvePoints', 'Catches', 'RunOuts', 'Stumpings', 'ThreeWickets',
    'FastestBalls',
)

_PLAYER_STATS_ENRICHMENT_CATEGORIES = {
    'Most Runs',
    'Highest Average',
    'Highest Strike Rate',
    'Most 50s',
    'Most 100s',
    'Most Fours',
    'Most Sixes',
    'Most Wickets',
    'Best Average',
    'Best Economy',
    'Best Strike Rate',
    'Most 3-Wicket Hauls',
    'Most 5-Wicket Hauls',
    'Most Maidens',
    'Most Dot Balls',
    'Most Valuable Player',
}


def _integer_or_none(value):
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _potm_player_stats(stats, season=SEASON_YEAR):
    """Extract this season's fields supported by the player-stats API."""
    tables = (stats or {}).get('careerTables') or {}
    batting_rows = (tables.get('batting') or {}).get('rows') or []
    bowling_rows = (tables.get('bowling') or {}).get('rows') or []
    batting = next(
        (row for row in batting_rows if str(row.get('season')) == season),
        {},
    )
    bowling = next(
        (row for row in bowling_rows if str(row.get('season')) == season),
        {},
    )
    return {
        'matches': _integer_or_none(
            batting.get('matches') if batting else bowling.get('matches')
        ),
        'innings': _integer_or_none(batting.get('innings')),
        'runs': _integer_or_none(batting.get('runs')),
        'wickets': _integer_or_none(bowling.get('wickets')),
    }


def _stat_page(session, slug, page, season=SEASON_YEAR):
    response = session.get(
        seasonStatsURL,
        params={
            'channel': 'web',
            'page': page,
            'season': season,
            'stat': slug,
        },
        timeout=20,
        verify=False
    )
    response.raise_for_status()
    payload = response.json()
    if not isinstance(payload, dict):
        raise ValueError(f'Invalid stats response for {slug} page {page}')
    if payload.get('status') != 200:
        raise ValueError(
            f"Stats API returned status {payload.get('status')} for "
            f"{slug} page {page}: {payload.get('error')}"
        )

    data = payload.get('data')
    leaderboard = data.get('leaderboard') if isinstance(data, dict) else None
    if not isinstance(leaderboard, dict):
        raise ValueError(f'Missing leaderboard for {slug} page {page}')
    rows = leaderboard.get('rows')
    meta = leaderboard.get('meta')
    if not isinstance(rows, list) or not isinstance(meta, dict):
        raise ValueError(f'Invalid leaderboard shape for {slug} page {page}')
    if meta.get('page') != page:
        raise ValueError(f'Unexpected page number for {slug}: requested {page}')

    total_pages = meta.get('totalPages')
    if (not isinstance(total_pages, int) or isinstance(total_pages, bool)
            or total_pages < 0):
        raise ValueError(f'Invalid totalPages for {slug} page {page}')
    return rows, meta, total_pages


def _fetch_stat_rows(session, slug, season=SEASON_YEAR, first_page=None):
    rows, meta, total_pages = (
        first_page if first_page is not None
        else _stat_page(session, slug, 1, season)
    )
    total_rows = meta.get('totalRows')
    if (not isinstance(total_rows, int) or isinstance(total_rows, bool)
            or total_rows < 0):
        raise ValueError(f'Invalid totalRows for {slug} page 1')
    if total_rows == 0:
        if rows or total_pages not in (0, 1):
            raise ValueError(f'Invalid empty leaderboard metadata for {slug}')
        return []
    if total_pages < 1:
        raise ValueError(f'Invalid totalPages for {slug} page 1')

    all_rows = list(rows)
    for page in range(2, total_pages + 1):
        page_rows, page_meta, page_total = _stat_page(session, slug, page, season)
        if page_total != total_pages:
            raise ValueError(f'Pagination changed while fetching {slug}')
        if page_meta.get('totalRows') != total_rows:
            raise ValueError(f'Row count changed while fetching {slug}')
        all_rows.extend(page_rows)

    if len(all_rows) != total_rows:
        raise ValueError(
            f'Incomplete stats for {slug}: expected {total_rows} rows, '
            f'received {len(all_rows)}'
        )
    return all_rows


def _normalized_stat_row(row, stats_type, squad_rows):
    if not isinstance(row, dict) or not isinstance(row.get('cells'), list):
        raise ValueError('Invalid leaderboard row')

    values = {}
    for cell in row['cells']:
        if not isinstance(cell, dict) or not isinstance(cell.get('key'), str):
            raise ValueError('Invalid leaderboard cell')
        values[cell['key']] = cell.get('data')

    player_data = values.get('player')
    team_data = values.get('team')
    player_name = player_data.get('name') if isinstance(player_data, dict) else None
    team_name = team_data.get('name') if isinstance(team_data, dict) else None
    team_code = row.get('teamAbbreviation')
    if not team_code and isinstance(team_name, str):
        team_code = _TEAM_CODE_BY_NAME.get(team_name.strip().casefold())

    if player_name:
        player = find_player(player_name, squad_rows, team=team_code)
        if player is not None:
            player_name, team_code = player[2], player[3]

    normalized = {key: None for key in _LEGACY_ROW_FIELDS}
    normalized.update({
        'PlayerName': player_name,
        'StrikerName': player_name,
        'BowlerName': player_name,
        'TeamCode': team_code,
        'TeamName': team_code,
        'TeamFullName': team_name,
        'Matches': values.get('mts'),
    })

    if stats_type == 'batting_stats':
        normalized.update({
            'TotalRuns': values.get('runs'),
            'HighestScore': values.get('hs'),
            'BattingAverage': values.get('avg'),
            'StrikeRate': values.get('sr'),
            'Centuries': values.get('hundreds'),
            'FiftyPlusRuns': values.get('fifties'),
            'Fours': values.get('fours'),
            'Sixes': values.get('sixes'),
            'Balls': values.get('bf'),
            'FastestBalls': values.get('balls'),
            'InningsRuns': values.get('scr'),
        })
    elif stats_type == 'bowling_stats':
        normalized.update({
            'Wickets': values.get('wkts'),
            'BowlingAverage': values.get('avg'),
            'EconomyRate': values.get('econ'),
            'BowlingSR': values.get('sr'),
            'StrikeRate': values.get('sr'),
            'OversBowled': values.get('ovs'),
            'BBIW': values.get('bbf'),
            'Maidens': values.get('mdns'),
            'DotBallsBowled': values.get('dots'),
            'ThreeWickets': values.get('threeW'),
            'FiveWickets': values.get('fiveW'),
        })
    elif stats_type == 'fielding_stats':
        normalized.update({
            'Catches': values.get('ct'),
            'caught': values.get('ct'),
            'RunOut': values.get('ro'),
            'RunOuts': values.get('ro'),
            'Stumping': values.get('st'),
            'Stumpings': values.get('st'),
        })
    elif stats_type == 'awards':
        if not player_name:
            normalized.update({
                'Points': values.get('pts'),
                'No': values.get('mts'),
                'AvePoints': values.get('avg'),
            })
        else:
            normalized.update({
                'IndexValue': values.get('pts'),
                'Wickets': values.get('wkts'),
                'caught': values.get('ct'),
            })

    return normalized


def _season_table_row(stats, table_name, season=SEASON_YEAR):
    rows = (
        ((stats or {}).get('careerTables') or {}).get(table_name) or {}
    ).get('rows') or []
    return next(
        (row for row in rows if str(row.get('season')) == season),
        {},
    )


def _overs_from_balls(value):
    try:
        balls = int(value)
    except (TypeError, ValueError):
        return None
    return f'{balls // 6}.{balls % 6}'


def _fill_missing_fields(target, source, fields):
    for target_key, source_key in fields.items():
        value = source.get(source_key)
        if target.get(target_key) in (None, '', '-') and value not in (None, ''):
            target[target_key] = value


def _enrich_player_row(row, stats, stats_type=None, season=SEASON_YEAR):
    batting = _season_table_row(stats, 'batting', season)
    bowling = _season_table_row(stats, 'bowling', season)

    batting_fields = {
        'Matches': 'matches',
        'NotOuts': 'notOuts',
        'TotalRuns': 'runs',
        'HighestScore': 'highScore',
        'BattingAverage': 'average',
        'StrikeRate': 'strikeRate',
        'Centuries': 'hundreds',
        'FiftyPlusRuns': 'fifties',
        'Fours': 'fours',
        'Sixes': 'sixes',
        'Balls': 'ballsFaced',
        'Catches': 'catches',
        'caught': 'catches',
        'Stumping': 'stumpings',
        'Stumpings': 'stumpings',
    }
    if stats_type != 'bowling_stats':
        batting_fields['Innings'] = 'innings'
    _fill_missing_fields(row, batting, batting_fields)

    bowling_fields = {
        'Matches': 'matches',
        'TotalRunsConceded': 'runs',
        'Wickets': 'wickets',
        'BBIW': 'bestBowling',
        'BowlingAverage': 'average',
        'EconomyRate': 'economy',
        'BowlingSR': 'strikeRate',
        'FourWickets': 'fourWickets',
        'FiveWickets': 'fiveWickets',
    }
    if stats_type == 'bowling_stats':
        bowling_fields['Innings'] = 'innings'
    _fill_missing_fields(row, bowling, bowling_fields)
    if row.get('OversBowled') in (None, '', '-'):
        row['OversBowled'] = _overs_from_balls(bowling.get('balls'))


def _squad_url_by_identity(squad_rows):
    return {
        (str(row[2]).strip().casefold(), str(row[3]).strip().casefold()): row[4]
        for row in squad_rows
        if row[2] and row[3] and row[4]
    }


def _fetch_player_stats_for_leaderboards(fetched, squad_rows):
    urls_by_identity = _squad_url_by_identity(squad_rows)
    player_urls = set()
    for category in _PLAYER_STATS_ENRICHMENT_CATEGORIES:
        for row in fetched.get(category, []):
            identity = (
                str(row.get('PlayerName') or '').strip().casefold(),
                str(row.get('TeamCode') or '').strip().casefold(),
            )
            player_url = urls_by_identity.get(identity)
            if player_url:
                player_urls.add(player_url)

    if not player_urls:
        return urls_by_identity, {}

    ordered_urls = sorted(player_urls)
    with ThreadPoolExecutor(max_workers=min(8, len(ordered_urls))) as executor:
        stats = executor.map(get_player_stats, ordered_urls)
        player_stats_by_url = dict(zip(ordered_urls, stats))
    return urls_by_identity, player_stats_by_url


def _category_types():
    return {
        category: stats_type
        for stats_type, categories in statsList.items()
        for category in categories
    }


def _category_names():
    return set(_category_types())


def _fetch_season_stats(session, season, squad_rows, most_runs_page=None):
    fetched = {}
    for stats_type, categories in statsList.items():
        for category, slug in categories.items():
            first_page = most_runs_page if category == 'Most Runs' else None
            rows = _fetch_stat_rows(
                session,
                slug,
                season=season,
                first_page=first_page,
            )
            fetched[category] = [
                _normalized_stat_row(row, stats_type, squad_rows)
                for row in rows
            ]

    urls_by_identity, player_stats_by_url = _fetch_player_stats_for_leaderboards(
        fetched, squad_rows
    )
    category_types = _category_types()
    for category in _PLAYER_STATS_ENRICHMENT_CATEGORIES:
        for row in fetched.get(category, []):
            identity = (
                str(row.get('PlayerName') or '').strip().casefold(),
                str(row.get('TeamCode') or '').strip().casefold(),
            )
            player_url = urls_by_identity.get(identity)
            if player_url:
                _enrich_player_row(
                    row,
                    player_stats_by_url.get(player_url),
                    category_types.get(category),
                    season=season,
                )
    return fetched


def _store_season_stats(season, fetched):
    expected_categories = _category_names()
    if set(fetched) != expected_categories:
        raise ValueError(f'Incomplete category set for season {season}')

    existing_rows = Toppers.query.filter_by(season=season).order_by(Toppers.id).all()
    by_category = {}
    try:
        for toppers in existing_rows:
            if toppers.category == 'Most POTM':
                continue
            if toppers.category not in expected_categories:
                db.session.delete(toppers)
            elif toppers.category not in by_category:
                by_category[toppers.category] = toppers
            else:
                db.session.delete(toppers)

        for category, data in fetched.items():
            toppers = by_category.get(category)
            if toppers is None:
                toppers = Toppers(category=category, season=season)
                db.session.add(toppers)
            toppers.season = season
            toppers.stats = data

        db.session.commit()
    except Exception:
        db.session.rollback()
        raise


def _has_complete_season_snapshot(season):
    rows = Toppers.query.filter_by(season=season).all()
    stats_rows = {row.category: row.stats for row in rows}
    return (
        _category_names().issubset(stats_rows)
        and bool(stats_rows.get('Most Runs'))
        and all(stats_rows[category] is not None for category in _category_names())
    )


def _ensure_previous_season_snapshot(session, squad_rows):
    previous_season = str(int(SEASON_YEAR) - 1)
    if _has_complete_season_snapshot(previous_season):
        return

    try:
        fetched = _fetch_season_stats(session, previous_season, squad_rows)
    except (requests.RequestException, ValueError):
        logger.exception('Could not fetch previous-season stats for %s', previous_season)
        return

    if not fetched.get('Most Runs'):
        logger.warning('No completed-season data returned for %s', previous_season)
        return

    _store_season_stats(previous_season, fetched)
    logger.info('Stored %d previous-season stat categories for %s',
                len(fetched), previous_season)


def update_potm(season=SEASON_YEAR):
    potm_rows = db.session.execute(
        text('SELECT "POTM" FROM Fixture WHERE "POTM" IS NOT NULL')
    ).fetchall()
    counts = Counter(
        (row[0]['name'], row[0]['team'])
        for row in potm_rows
        if isinstance(row[0], dict) and row[0].get('name') and row[0].get('team')
    )
    if not counts:
        return

    potms = [
        {'name': name, 'team': team, 'potm': count}
        for (name, team), count in counts.items()
    ]
    for potm in potms:
        squad = Squad.query.filter_by(Name=potm['name']).first()
        player_stats = get_player_stats(squad.URL_ID) if squad else None
        potm.update(_potm_player_stats(player_stats, season))
    potms.sort(key=lambda row: row['potm'], reverse=True)

    toppers = Toppers.query.filter_by(category='Most POTM', season=season).first()
    if toppers is None:
        toppers = Toppers(category='Most POTM', season=season)
        db.session.add(toppers)
    toppers.stats = potms
    db.session.commit()


def update_toppers():
    """Refresh current season stats and keep a previous-season snapshot."""
    squad_rows = db.session.query(
        Squad.id, Squad.Player_ID, Squad.Name, Squad.Team, Squad.URL_ID
    ).all()
    most_runs_slug = statsList['batting_stats']['Most Runs']

    with requests.Session() as session:
        _ensure_previous_season_snapshot(session, squad_rows)
        most_runs_page = _stat_page(session, most_runs_slug, 1, SEASON_YEAR)
        current_rows = _fetch_stat_rows(
            session,
            most_runs_slug,
            season=SEASON_YEAR,
            first_page=most_runs_page,
        )

        if not current_rows:
            logger.info(
                'No %s season stats yet; serving the previous-season snapshot',
                SEASON_YEAR,
            )
            return

        fetched = _fetch_season_stats(
            session,
            SEASON_YEAR,
            squad_rows,
            most_runs_page=most_runs_page,
        )

    _store_season_stats(SEASON_YEAR, fetched)
    update_potm(SEASON_YEAR)
    logger.info('Refreshed %d season stat categories for %s',
                len(fetched), SEASON_YEAR)


def _display_season():
    most_runs_rows = (
        Toppers.query.filter_by(category='Most Runs')
        .order_by(Toppers.season.desc(), Toppers.id.desc())
        .all()
    )
    current = next(
        (row for row in most_runs_rows if row.season == SEASON_YEAR),
        None,
    )
    if current is not None and current.stats:
        return SEASON_YEAR

    previous = [
        row.season for row in most_runs_rows
        if row.season and row.season.isdigit()
        and int(row.season) < int(SEASON_YEAR) and row.stats
    ]
    return previous[0] if previous else SEASON_YEAR


def get_stats():
    display_season = _display_season()
    rows = Toppers.query.filter_by(season=display_season).order_by(Toppers.id).all()
    stats = {row.category: row.stats for row in rows}
    is_fallback = display_season != SEASON_YEAR
    return serialize({
        'stats': stats,
        'season': display_season,
        'targetSeason': SEASON_YEAR,
        'isFallback': is_fallback,
    })
