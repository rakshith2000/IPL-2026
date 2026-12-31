"""One player's career record from the official IPL player-stats API."""
import json
import logging
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from ..config import playerStatsURL

logger = logging.getLogger(__name__)


def get_player_stats(URL_ID):
    query = urlencode({'timeline': 'career', 'channel': 'web'})
    url = f"{playerStatsURL}{URL_ID}/stats?{query}"
    request = Request(url, headers={'Accept': 'application/json'})
    try:
        with urlopen(request, timeout=15) as response:
            if response.status != 200:
                logger.error(
                    "Player-stats API returned HTTP %s for %s",
                    response.status,
                    URL_ID,
                )
                return None
            payload = json.loads(response.read().decode('utf-8'))
    except HTTPError as exc:
        logger.error("Player-stats API returned HTTP %s for %s", exc.code, URL_ID)
        return None
    except (URLError, TimeoutError, OSError) as exc:
        logger.error("Error fetching player stats for %s: %s", URL_ID, exc)
        return None
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        logger.error("Invalid JSON returned for player stats %s: %s", URL_ID, exc)
        return None

    if not isinstance(payload, dict) or str(payload.get('status')) != '200':
        logger.error("Unexpected player-stats response for %s", URL_ID)
        return None
    if payload.get('error') not in (None, {}, ''):
        logger.error("Player-stats API returned an error for %s: %s", URL_ID, payload['error'])
        return None

    data = payload.get('data')
    if not isinstance(data, dict) or not isinstance(data.get('careerTables'), dict):
        logger.error("Player-stats response has an invalid data shape for %s", URL_ID)
        return None

    data = dict(data)
    timeline_filter = data.get('timelineFilter')
    timeline_tags = (
        timeline_filter.get('tags') or []
        if isinstance(timeline_filter, dict)
        else []
    )
    data['years'] = [
        tag['name'] for tag in timeline_tags
        if isinstance(tag, dict) and tag.get('slug') != 'career' and tag.get('name')
    ]
    return data
