"""Web Push delivery and feed-driven IPL match alerts."""
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import json
import logging
import os
import re
import threading
from urllib.parse import urlsplit

import requests
from pywebpush import WebPushException, webpush

from .. import db
from ..config import full_name, pofs, teamID
from ..models import Fixture, MatchNotificationState, PushSubscription
from ..utils.dates import start_DT, tz
from ..utils.formatting import num_suffix
from .feeds import get_innings_data, render_live_URL

logger = logging.getLogger(__name__)

ALERT_TYPES = ('toss', 'starting', 'over', 'wicket', 'innings', 'milestone', 'result')
PUSH_LOCK_KEY = 2026122801
PREMATCH_POLL_SECONDS = 45
LIVE_POLL_SECONDS = 20
PREMATCH_LOOKAHEAD = timedelta(minutes=45)
MATCH_LIFETIME = timedelta(hours=5)
_sqlite_worker_lock = threading.Lock()


def _utcnow():
    return datetime.now(timezone.utc)


def _fixture_start(fixture):
    value = start_DT(fixture.Date, fixture.Time)
    return tz.localize(value) if value.tzinfo is None else value


def _team_code(value):
    if value is None:
        return ''
    try:
        mapped = teamID.get(int(value))
    except (TypeError, ValueError):
        mapped = None
    if mapped:
        return mapped[0]
    text = str(value).strip()
    if text in full_name:
        return text
    for code, name in full_name.items():
        if text.casefold() == name.casefold():
            return code
    return text if not text.isdigit() else ''


def _team_label(value, fixture=None, payload=None):
    code = _team_code(value)
    if code in full_name and code != 'TBA':
        return code
    text = str(value or '').strip()
    if payload:
        for side in payload.get('score_strip') or []:
            if not isinstance(side, dict):
                continue
            names = (side.get('team_id'), side.get('name'),
                     side.get('p_name'), side.get('short_name'))
            if text.casefold() in {
                    str(name).strip().casefold() for name in names if name is not None}:
                short = side.get('short_name')
                if short:
                    return str(short).strip()
    if fixture and text in (fixture.Team_A, fixture.Team_B):
        return text
    return text


def _match_title(fixture):
    match_no = str(fixture.Match_No)
    if not match_no.isdigit():
        return next(
            (label for short, label in pofs.items() if short == match_no),
            match_no,
        )
    return (f"{_team_label(fixture.Team_A)} vs {_team_label(fixture.Team_B)}, "
            f"{num_suffix(int(match_no))} Match")


def _score_overs(side):
    for key in ('overs', 'over', 'overs_completed', 'overs_text'):
        value = side.get(key)
        if isinstance(value, dict):
            value = value.get('display') or value.get('overs')
        if value not in (None, ''):
            return str(value).strip().removesuffix(' ov')
    return ''


def _score_strip_text(payload):
    sides = payload.get('score_strip') or []
    selected = next((side for side in sides
                     if isinstance(side, dict) and side.get('currently_batting')), None)
    if selected is None:
        selected = next((side for side in sides
                         if isinstance(side, dict) and side.get('score')), None)
    if selected is None:
        return ''
    score = str(selected.get('score') or '').replace('*', '').strip()
    overs = _score_overs(selected)
    if overs and '(' not in score:
        score = f"{score} ({overs})"
    team = _team_label(
        selected.get('team_id') or selected.get('name') or selected.get('short_name'),
        payload=payload,
    )
    return f"{team}: {score}" if team and score else score


def _current_batter_summary(payload):
    batters = payload.get('now_batting')
    if not isinstance(batters, dict):
        return ''
    result = []
    for key in ('b1', 'b2'):
        player = batters.get(key)
        if not isinstance(player, dict) or not player.get('name'):
            continue
        stats = player.get('stats') or {}
        result.append(f"{player['name']} {stats.get('runs', 0)}({stats.get('balls', 0)})")
    return ', '.join(result)


def _partnership_summary(payload):
    candidates = [payload, payload.get('now_batting')]
    candidates.extend(row for row in payload.get('innings') or [] if isinstance(row, dict))
    candidates.extend(
        side for side in payload.get('score_strip') or []
        if isinstance(side, dict) and side.get('currently_batting')
    )
    for candidate in candidates:
        if not isinstance(candidate, dict):
            continue
        value = next((v for k, v in candidate.items()
                      if 'partnership' in k.casefold()), None)
        if isinstance(value, dict):
            stats = value.get('stats') or value
            runs = stats.get('runs', stats.get('run'))
            balls = stats.get('balls', stats.get('ball'))
            if runs is not None and balls is not None:
                return f"Partnership {runs}({balls})"
        elif isinstance(value, str) and value.strip():
            return f"Partnership {value.strip()}"
        runs, balls = candidate.get('partnership_runs'), candidate.get('partnership_balls')
        if runs is not None and balls is not None:
            return f"Partnership {runs}({balls})"
    return ''


def _over_info(payload, inning_no):
    values = [str(payload.get(key) or '').strip()
              for key in ('info', 'secondary_info')]
    values = [value for value in values if value]
    if inning_no >= 2:
        chase = next((value for value in values
                      if re.search(r'\bneed\b.*\bruns?\b', value, re.IGNORECASE)), None)
        if chase:
            return chase
    return values[0] if values else ''


def _commentary_balls(commentary):
    found = []
    for fallback, response in enumerate(commentary or [], start=1):
        inning = response.get('inning') if isinstance(response, dict) else None
        if not isinstance(inning, dict):
            continue
        try:
            inning_no = int(inning.get('inningNumber') or inning.get('innings_no') or fallback)
        except (TypeError, ValueError):
            inning_no = fallback
        for over in inning.get('overs') or []:
            if not isinstance(over, dict):
                continue
            for ball in over.get('balls') or []:
                if not isinstance(ball, dict):
                    continue
                try:
                    marker = int(ball.get('totalBallNumber') or ball.get('id'))
                except (TypeError, ValueError):
                    continue
                found.append((inning_no, marker, over.get('overNumber'), ball))
    return sorted(found, key=lambda row: (row[0], row[1]))


def _normalized_player(name):
    return re.sub(r'[^a-z0-9]', '', str(name or '').casefold())


def _wicket_batter(payload, inning_no, comments):
    dismissed = ''
    for comment in comments:
        message = str(comment.get('message') or '')
        match = re.search(r'\bOUT!\s+.*?\bto\s+(.+?)(?:[.,]|$)', message, re.I)
        if match:
            dismissed = match.group(1).strip()
            break
    for fallback, inning in enumerate(payload.get('innings') or [], start=1):
        if not isinstance(inning, dict):
            continue
        try:
            current = int(inning.get('inningNumber') or inning.get('innings_no') or fallback)
        except (TypeError, ValueError):
            current = fallback
        if current != inning_no:
            continue
        wanted = _normalized_player(dismissed)
        for batter in inning.get('batting') or []:
            if isinstance(batter, dict) and wanted and \
                    _normalized_player(batter.get('name')) == wanted:
                return (f"{batter.get('name') or dismissed} "
                        f"{batter.get('runs', '')}({batter.get('balls', '')})").strip()
    return dismissed


def _toss_event(fixture, payload):
    decision = str(payload.get('toss_decision') or '').strip().upper()
    winner = payload.get('toss_won_by')
    info = str(payload.get('secondary_info') or '')
    if decision not in ('BAT', 'BOWL'):
        match = re.search(r'elected to\s+(bat|bowl)', info, re.I)
        decision = match.group(1).upper() if match else ''
    if winner in (None, ''):
        match = re.match(r'(.+?)\s+elected to\s+(?:bat|bowl)', info, re.I)
        winner = match.group(1).strip() if match else ''
    team = _team_label(winner, fixture, payload)
    if not team or decision not in ('BAT', 'BOWL'):
        return None
    return {
        'type': 'toss', 'key': 'toss', 'title': _match_title(fixture),
        'body': f"TOSS: {team} opt to {'Bat' if decision == 'BAT' else 'Bowl'} 🏏",
        'url': f"/match-{fixture.Match_No}/FRScore",
    }


def _result_event(fixture, payload):
    status = str(payload.get('match_status') or '').casefold()
    winner = payload.get('winner_team') or fixture.Win_T
    terminal = bool(winner) or any(
        value in status for value in ('result', 'complete', 'finished', 'ended',
                                      'abandoned', 'no result')
    )
    if not terminal:
        return None
    result = next(
        (str(payload.get(key) or '').strip()
         for key in ('info', 'secondary_info', 'description')
         if re.search(r'\b(won|tied|draw|abandoned|no result)\b',
                      str(payload.get(key) or ''), re.I)),
        '',
    )
    if not result and winner:
        result = f"{_team_label(winner, fixture, payload)} won."
    return {
        'type': 'result', 'key': 'result', 'title': _match_title(fixture),
        'body': f"COMPLETED: {result or 'The match has ended.'} 🏆"[:220],
        'url': f"/match-{fixture.Match_No}/FRScore",
    }


def _milestone_events(fixture, payload, state):
    seen = state.get('milestones')
    if not isinstance(seen, dict):
        seen = {}
    events = []
    for fallback, inning in enumerate(payload.get('innings') or [], start=1):
        if not isinstance(inning, dict):
            continue
        try:
            inning_no = int(inning.get('inningNumber') or inning.get('innings_no') or fallback)
        except (TypeError, ValueError):
            inning_no = fallback
        for batter in inning.get('batting') or []:
            if not isinstance(batter, dict) or not batter.get('name'):
                continue
            try:
                runs, balls = int(batter.get('runs') or 0), int(batter.get('balls') or 0)
            except (TypeError, ValueError):
                continue
            identity = str(batter.get('slug') or batter.get('player_id')
                           or batter['name']).casefold()
            key = f"{inning_no}:{identity}"
            sent = set(seen.get(key) or [])
            not_out = str(batter.get('out_str') or '').strip().casefold() == 'not out'
            for milestone, label, icon in ((50, 'FIFTY', '⚪'), (100, 'CENTURY', '🟡')):
                if runs >= milestone and milestone not in sent:
                    events.append({
                        'type': 'milestone',
                        'key': f"milestone-{inning_no}-{identity}-{milestone}",
                        'title': _match_title(fixture),
                        'body': (f"{label}: {batter['name']} "
                                 f"{runs}{'*' if not_out else ''}({balls}) {icon}"),
                        'url': f"/match-{fixture.Match_No}/FRScore",
                    })
                    sent.add(milestone)
            if sent:
                seen[key] = sorted(sent)
    state['milestones'] = seen
    return events


def _innings_start_events(fixture, payload, commentary, state):
    sent = state.get('innings_started')
    if not isinstance(sent, dict):
        sent = {}
    teams = {}
    for fallback, inning in enumerate(payload.get('innings') or [], start=1):
        if not isinstance(inning, dict):
            continue
        try:
            number = int(inning.get('inningNumber') or inning.get('innings_no') or fallback)
        except (TypeError, ValueError):
            number = fallback
        team_id = inning.get('batting_team_id')
        teams[number] = _team_label(team_id, fixture, payload)
    events = []
    for inning_no, marker, over_no, ball in _commentary_balls(commentary):
        if inning_no not in (1, 2):
            continue
        try:
            ball_no, over_number = int(ball.get('ballNumber') or 0), int(over_no or 0)
        except (TypeError, ValueError):
            continue
        if over_number != 1 or (ball_no != 1 and marker != 1):
            continue
        inning_key = str(inning_no)
        if sent.get(inning_key):
            continue
        team = teams.get(inning_no, '')
        events.append({
            'type': 'innings', 'key': f"innings-start-{inning_no}",
            'title': _match_title(fixture),
            'body': (f"INN START: {num_suffix(inning_no)} Inns - {team} starting 🏏"
                     if team else f"INN START: {num_suffix(inning_no)} Inns starting 🏏"),
            'url': f"/match-{fixture.Match_No}/FRScore",
        })
        sent[inning_key] = True
    state['innings_started'] = sent
    return events


def _event_payloads(fixture, payload, commentary, state):
    events = []
    for key, event in (('toss', _toss_event(fixture, payload)),
                       ('result', _result_event(fixture, payload))):
        if event and not state.get(key):
            state[key] = True
            events.append(event)
    events.extend(_milestone_events(fixture, payload, state))
    events.extend(_innings_start_events(fixture, payload, commentary, state))

    marker_state = state.get('last_ball_by_inning')
    first_observation = not isinstance(marker_state, dict)
    marker_state = marker_state if isinstance(marker_state, dict) else {}
    max_seen = {}
    balls = _commentary_balls(commentary)
    for inning_no, marker, over_no, ball in balls:
        inning_key = str(inning_no)
        try:
            previous = int(marker_state[inning_key]) if inning_key in marker_state else None
        except (TypeError, ValueError):
            previous = None
        max_seen[inning_key] = max(max_seen.get(inning_key, 0), marker)
        if first_observation or previous is None or marker <= previous:
            continue
        comments = ball.get('comments') or []
        over_comment = next(
            (comment for comment in comments
             if str(comment.get('commentTypeId') or '').casefold().replace(' ', '')
             == 'endofover'),
            None,
        )
        if ball.get('isWicket'):
            batter = _wicket_batter(payload, inning_no, comments)
            events.append({
                'type': 'wicket', 'key': f"wicket-{inning_no}-{marker}",
                'title': _match_title(fixture),
                'body': f"WICKET: {batter} 🔴" if batter else "WICKET: A wicket has fallen 🔴",
                'url': f"/match-{fixture.Match_No}/FRScore",
            })
        if over_comment:
            score = _score_strip_text(payload)
            info = _over_info(payload, inning_no)
            batters = _current_batter_summary(payload)
            partnership = _partnership_summary(payload)
            details = [value for value in (info, batters, partnership) if value]
            body = score + ((' | ' if score else '') + ', '.join(details) if details else '')
            events.append({
                'type': 'over', 'key': f"over-{inning_no}-{over_no or marker}",
                'title': _match_title(fixture),
                'body': body or str(over_comment.get('message') or '')[:220],
                'url': f"/match-{fixture.Match_No}/FRScore",
            })
    if first_observation:
        state['last_ball_by_inning'] = max_seen
    else:
        for key, marker in max_seen.items():
            try:
                marker_state[key] = max(int(marker_state.get(key) or 0), marker)
            except (TypeError, ValueError):
                marker_state[key] = marker
        state['last_ball_by_inning'] = marker_state
    return events


def _push_configured():
    return bool(os.environ.get('VAPID_PUBLIC_KEY') and os.environ.get('VAPID_PRIVATE_KEY'))


def _send_event(event):
    if not _push_configured():
        return
    for subscription in PushSubscription.query.all():
        preferences = subscription.alerts if isinstance(subscription.alerts, dict) else {}
        if preferences.get(event['type'], True) is False:
            continue
        payload = {
            'title': event['title'], 'body': event['body'], 'url': event['url'],
            'tag': f"ipl-{event['key']}",
        }
        try:
            webpush(
                subscription_info={'endpoint': subscription.endpoint,
                                   'keys': subscription.keys},
                data=json.dumps(payload, ensure_ascii=True),
                vapid_private_key=os.environ['VAPID_PRIVATE_KEY'],
                vapid_claims={'sub': os.environ.get(
                    'VAPID_SUBJECT', 'mailto:admin@example.com')},
                ttl=120,
            )
        except WebPushException as error:
            response = getattr(error, 'response', None)
            if response is not None and response.status_code in (404, 410):
                db.session.delete(subscription)
                db.session.commit()
            else:
                logger.warning("Web Push delivery failed: %s", error)
        except Exception:
            logger.exception("Unexpected Web Push delivery failure.")


def _fetch_match_payload(fixture):
    url = render_live_URL(fixture.Team_A, fixture.Team_B,
                          str(fixture.Match_No), fixture.Date)
    response = requests.get(url, timeout=12)
    response.raise_for_status()
    payload = response.json()
    if not isinstance(payload, dict):
        raise ValueError("The live match feed did not return a JSON object.")
    return payload


def _state_row(match_no):
    row = MatchNotificationState.query.filter_by(match_no=str(match_no)).first()
    if row is None:
        row = MatchNotificationState(match_no=str(match_no), state={})
        db.session.add(row)
        db.session.flush()
    return row


def _poll_due(state, now):
    value = state.get('next_poll_at')
    if not value:
        return True
    try:
        due = datetime.fromisoformat(value)
        if due.tzinfo is None:
            due = due.replace(tzinfo=timezone.utc)
        return due <= now
    except (TypeError, ValueError):
        return True


def _poll_fixture(fixture, now):
    row = _state_row(fixture.Match_No)
    state = dict(row.state or {})
    start = _fixture_start(fixture)
    local_now = now.astimezone(tz)
    events = []
    if (not state.get('starting')
            and start - timedelta(minutes=5) <= local_now < start):
        events.append({
            'type': 'starting', 'key': 'starting-5m', 'title': _match_title(fixture),
            'body': f"MATCH START: Match {fixture.Match_No} starts in 5 minutes",
            'url': f"/match-{fixture.Match_No}/FRScore",
        })
        state['starting'] = True
    if state.get('result'):
        row.state = state
        db.session.commit()
        for event in events:
            _send_event(event)
        return
    if (start - PREMATCH_LOOKAHEAD > local_now
            or local_now > start + MATCH_LIFETIME):
        row.state = state
        db.session.commit()
        for event in events:
            _send_event(event)
        return
    if not _poll_due(state, now):
        row.state = state
        db.session.commit()
        for event in events:
            _send_event(event)
        return
    is_live = local_now >= start
    try:
        payload = _fetch_match_payload(fixture)
        status = str(payload.get('match_status') or '').casefold()
        is_live = bool(payload.get('in_play')) or (
            local_now >= start and not any(
                marker in status for marker in
                ('result', 'complete', 'finished', 'ended', 'abandoned', 'no result')
            )
        )
        commentary = []
        if is_live:
            commentary = get_innings_data(
                fixture.Match_ID, len(payload.get('innings') or []))
        events.extend(_event_payloads(fixture, payload, commentary, state))
    except (requests.RequestException, ValueError, TypeError):
        logger.exception("Failed to poll notification feed for match %s.",
                         fixture.Match_No)
    except Exception:
        logger.exception("Unexpected notification monitor failure for match %s.",
                         fixture.Match_No)
    interval = LIVE_POLL_SECONDS if is_live else PREMATCH_POLL_SECONDS
    state['next_poll_at'] = (now + timedelta(seconds=interval)).isoformat()
    row.state = state
    db.session.commit()
    for event in events:
        _send_event(event)


@contextmanager
def _worker_lock():
    if db.engine.dialect.name != 'postgresql':
        acquired = _sqlite_worker_lock.acquire(blocking=False)
        try:
            yield acquired
        finally:
            if acquired:
                _sqlite_worker_lock.release()
        return
    connection = db.engine.connect()
    acquired = False
    try:
        acquired = bool(connection.exec_driver_sql(
            f"SELECT pg_try_advisory_lock({PUSH_LOCK_KEY})").scalar())
        yield acquired
    finally:
        if acquired:
            connection.exec_driver_sql(
                f"SELECT pg_advisory_unlock({PUSH_LOCK_KEY})")
        connection.close()


def run_notification_monitor():
    if not _push_configured() or PushSubscription.query.count() == 0:
        return
    with _worker_lock() as acquired:
        if not acquired:
            return
        now = _utcnow()
        for fixture in Fixture.query.all():
            if fixture.Team_A == 'TBA' or fixture.Team_B == 'TBA':
                continue
            try:
                start = _fixture_start(fixture)
                local_now = now.astimezone(tz)
                if start - PREMATCH_LOOKAHEAD <= local_now <= start + MATCH_LIFETIME:
                    _poll_fixture(fixture, now)
            except Exception:
                db.session.rollback()
                logger.exception("Could not process notification state for match %s.",
                                 fixture.Match_No)


def public_vapid_key():
    return os.environ.get('VAPID_PUBLIC_KEY', '')


def push_enabled():
    return _push_configured()


def save_subscription(subscription_data, alerts):
    if not isinstance(subscription_data, dict):
        raise ValueError("A valid PushSubscription is required.")
    endpoint = subscription_data.get('endpoint')
    keys = subscription_data.get('keys')
    if not isinstance(endpoint, str) or len(endpoint) > 2048:
        raise ValueError("The push endpoint must be an HTTPS URL.")
    parsed = urlsplit(endpoint)
    host = (parsed.hostname or '').casefold()
    if parsed.scheme != 'https' or not host:
        raise ValueError("The push endpoint must be an HTTPS URL.")
    if not (host == 'fcm.googleapis.com'
            or host.endswith('.push.services.mozilla.com')
            or host == 'push.services.mozilla.com'
            or host.endswith('.push.apple.com')):
        raise ValueError("The push endpoint is not from a supported push service.")
    if not isinstance(keys, dict) or not keys.get('p256dh') or not keys.get('auth'):
        raise ValueError("The push subscription is missing encryption keys.")
    subscription = PushSubscription.query.filter_by(endpoint=endpoint).first()
    if subscription is None:
        subscription = PushSubscription(endpoint=endpoint, keys=keys, alerts={})
        db.session.add(subscription)
    subscription.keys = keys
    subscription.alerts = {
        alert: bool(alerts.get(alert, True)) for alert in ALERT_TYPES
    } if isinstance(alerts, dict) else {alert: True for alert in ALERT_TYPES}
    db.session.commit()
    return subscription


def delete_subscription(endpoint):
    if not isinstance(endpoint, str):
        raise ValueError("A subscription endpoint is required.")
    subscription = PushSubscription.query.filter_by(endpoint=endpoint).first()
    if subscription:
        db.session.delete(subscription)
        db.session.commit()
