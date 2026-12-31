"""Fetch and synchronize IPL squad rosters, profiles, and player photos."""

from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date, datetime
from io import BytesIO
import json
import os
from pathlib import Path
import re
import tempfile
import time
from typing import Generator, Optional, TypedDict
from urllib.parse import parse_qs, urlencode, urljoin, urlsplit
from uuid import UUID

import resvg_py
from bs4 import BeautifulSoup
from flask import current_app
from PIL import Image
from requests import RequestException, Session
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.sql import text

from .. import db
from ..config import SEASON_YEAR, TEAMS, full_name
from ..models import Squad

SITE_ROOT = "https://www.iplt20.com"
ALLOWED_HOSTS = {"www.iplt20.com", "iplt20.com"}
ADVISORY_LOCK_KEY = 22620261230
REQUEST_TIMEOUT_SECONDS = 20
REQUEST_RETRIES = 2
REQUEST_DELAY_SECONDS = 0.25
MAX_IMAGE_BYTES = 20 * 1024 * 1024
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
MICRO_CROP_WIDTH = 400
MICRO_CROP_HEIGHT = 400
MICRO_CROP_TOP = 35
ROLE_LABELS = {
    "batter": "Batter",
    "batsman": "Batter",
    "allrounder": "All Rounder",
    "bowler": "Bowler",
    "wicketkeeper": "Wicket Keeper",
}


class SquadSyncError(Exception):
    """Raised when a source page cannot be safely parsed or synchronized."""


class SquadSyncResult(TypedDict):
    skipped: bool
    teams: int
    players: int
    images: int


@dataclass(frozen=True)
class RosterPlayer:
    name: str
    url_id: str
    player_url: str
    image_url: Optional[str]
    jersey_number: Optional[str]
    role: str
    captain: str
    overseas: str
    keeper: str
    nationality: Optional[str]


@dataclass(frozen=True)
class PlayerProfile:
    batting: Optional[str]
    bowling: Optional[str]
    dob: Optional[date]
    debut: Optional[str]


def team_squad_url(team: str) -> str:
    """Build the official season squad URL for a configured team code."""
    team_name = full_name.get(team)
    if not team_name or team == "TBA":
        raise SquadSyncError("Unknown team code: {}".format(team))
    slug = re.sub(r"[^a-z0-9]+", "-", team_name.casefold()).strip("-")
    return "{}/teams/{}/squad?season={}".format(SITE_ROOT, slug, SEASON_YEAR)


def team_squad_data_url(team: str) -> str:
    """Build the official JSON endpoint used to render a team's squad."""
    team_name = full_name.get(team)
    if not team_name or team == "TBA":
        raise SquadSyncError("Unknown team code: {}".format(team))
    slug = re.sub(r"[^a-z0-9]+", "-", team_name.casefold()).strip("-")
    query = urlencode({"season": SEASON_YEAR, "tab": "squad"})
    return "{}/api/bff/cms/teams/{}?{}".format(SITE_ROOT, slug, query)


def _official_url(url: str) -> str:
    absolute_url = urljoin(SITE_ROOT, url)
    parsed = urlsplit(absolute_url)
    if parsed.scheme != "https" or parsed.hostname not in ALLOWED_HOSTS:
        raise SquadSyncError("Unexpected IPL source URL: {}".format(url))
    return absolute_url


def _image_source_url(image_url: str) -> str:
    absolute_url = _official_url(image_url)
    parsed = urlsplit(absolute_url)
    if parsed.path == "/_next/image":
        original = parse_qs(parsed.query).get("url", [None])[0]
        if original:
            absolute_url = _official_url(urljoin(SITE_ROOT, original))
    return absolute_url


def parse_squad_data(team: str, payload: object) -> list[RosterPlayer]:
    """Extract roster records from the JSON endpoint used by the IPL squad page."""
    if not isinstance(payload, dict):
        raise SquadSyncError("Invalid squad response for {}".format(team))
    data = payload.get("data")
    squad = data.get("squad") if isinstance(data, dict) else None
    records = squad.get("players") if isinstance(squad, dict) else None
    if not isinstance(records, list) or not records:
        raise SquadSyncError(
            "No squad players found in source response for {}".format(team)
        )

    players = []
    seen_ids = set()
    captain_count = 0
    overseas_count = 0
    for record in records:
        if not isinstance(record, dict):
            raise SquadSyncError("Invalid player record in {} roster".format(team))
        raw_id = record.get("playerGid")
        slug = record.get("slug")
        name = record.get("name")
        raw_role = record.get("role")
        country = record.get("country")
        captain = record.get("isCaptain")
        overseas = record.get("isInternational")
        keeper = record.get("isWicketKeeper")
        raw_jersey_number = record.get("jerseyNumber")
        if isinstance(raw_jersey_number, bool) or not (
            raw_jersey_number is None
            or isinstance(raw_jersey_number, (int, str))
        ):
            raise SquadSyncError(
                "Invalid jersey number for player {}".format(name)
            )
        jersey_number = (
            str(raw_jersey_number).strip()
            if raw_jersey_number is not None and raw_jersey_number != ""
            else None
        )
        jersey_number = jersey_number or None
        image_url = record.get("imageUrl")
        role = (
            ROLE_LABELS.get(re.sub(r"[\s_-]+", "", raw_role).casefold())
            if isinstance(raw_role, str) else None
        )
        if (
            not isinstance(raw_id, str)
            or not isinstance(slug, str)
            or not re.fullmatch(r"[a-z0-9-]+", slug)
            or not isinstance(name, str)
            or not name.strip()
            or role is None
            or (country is not None and not isinstance(country, str))
            or not isinstance(captain, bool)
            or not isinstance(overseas, bool)
            or not isinstance(keeper, bool)
        ):
            raise SquadSyncError("Incomplete player record in {} roster".format(team))
        try:
            url_id = str(UUID(raw_id))
        except ValueError as error:
            raise SquadSyncError(
                "Player record does not contain a UUID: {}".format(raw_id)
            ) from error
        if url_id in seen_ids:
            raise SquadSyncError("Duplicate player UUID in {} roster".format(team))
        seen_ids.add(url_id)

        profile_url = _official_url("/players/{}/{}".format(url_id, slug))
        if image_url is not None:
            if not isinstance(image_url, str) or not image_url:
                raise SquadSyncError(
                    "Invalid player image URL for {}".format(name.strip())
                )
            image_url = _image_source_url(image_url)

        captain_value = "Y" if captain else "N"
        overseas_value = "Y" if overseas else "N"
        keeper_value = "Y" if keeper else "N"
        captain_count += captain
        overseas_count += overseas
        players.append(RosterPlayer(
            name=" ".join(name.split()),
            url_id=url_id,
            player_url=profile_url,
            image_url=image_url,
            jersey_number=(jersey_number.strip() or None) if jersey_number else None,
            role=role,
            captain=captain_value,
            overseas=overseas_value,
            keeper=keeper_value,
            nationality=country.strip() if country and country.strip() else None,
        ))

    if captain_count != 1:
        raise SquadSyncError(
            "Expected one captain in {}, found {}".format(team, captain_count)
        )
    if len(players) > 1 and overseas_count == 0:
        raise SquadSyncError(
            "No international players found in {}; refusing to clear overseas flags"
            .format(team)
        )
    return players


def _parse_dob(value: Optional[str]) -> Optional[date]:
    if not value or value.strip().casefold() in {"-", "—", "n/a"}:
        return None
    normalized = re.sub(r"(?<=\d)(st|nd|rd|th)\b", "", value.strip(), flags=re.I)
    normalized = re.sub(r"\bSept\b", "Sep", normalized, flags=re.I)
    for date_format in ("%d %B %Y", "%d %b %Y", "%B %d, %Y", "%Y-%m-%d"):
        try:
            return datetime.strptime(normalized, date_format).date()
        except ValueError:
            continue
    raise SquadSyncError("Unrecognized player date of birth: {}".format(value))


def _convert_to_png(content: bytes, content_type: str) -> bytes:
    if content.startswith(PNG_SIGNATURE):
        return content

    media_type = content_type.split(";", 1)[0].strip().casefold()
    svg_prefix = content.lstrip(b"\xef\xbb\xbf \t\r\n")[:2048]
    if media_type != "image/svg+xml" and not re.search(
        rb"<svg(?:\s|>)", svg_prefix, flags=re.IGNORECASE
    ):
        raise SquadSyncError("Player image response is neither PNG nor SVG")

    try:
        svg_text = content.decode("utf-8-sig")
        png_content = resvg_py.svg_to_bytes(svg_string=svg_text)
    except (UnicodeDecodeError, ValueError) as error:
        raise SquadSyncError("Could not convert player SVG to PNG") from error
    if not png_content.startswith(PNG_SIGNATURE):
        raise SquadSyncError("SVG conversion did not produce a PNG")
    if len(png_content) > MAX_IMAGE_BYTES:
        raise SquadSyncError("Converted player image exceeds the size limit")
    return png_content


def parse_player_profile(html: str) -> PlayerProfile:
    """Extract the labelled facts displayed on an IPL player profile."""
    soup = BeautifulSoup(html, "html.parser")
    facts = soup.select_one('[data-testid="player-profile-facts"]')
    if facts is None:
        raise SquadSyncError("Player profile facts section was not found")

    values = {}
    for label in facts.find_all("dt"):
        value = label.find_next_sibling("dd")
        if value is not None:
            values[label.get_text(" ", strip=True).casefold()] = value.get_text(
                " ", strip=True
            )

    return PlayerProfile(
        batting=values.get("batting style"),
        bowling=values.get("bowling style"),
        dob=_parse_dob(values.get("born")),
        debut=values.get("ipl debut"),
    )


def _get(session: Session, url: str, accept: str) -> str:
    last_error = None
    for attempt in range(REQUEST_RETRIES):
        try:
            response = session.get(
                url,
                headers={"Accept": accept},
                timeout=REQUEST_TIMEOUT_SECONDS,
                verify=False
            )
            response.raise_for_status()
            return response.text
        except RequestException as error:
            last_error = error
            if attempt + 1 < REQUEST_RETRIES:
                time.sleep(1)
    raise last_error


def _write_png(target: Path, content: bytes) -> bool:
    try:
        if target.read_bytes() == content:
            return False
    except OSError:
        pass

    temporary_path = None
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(
            mode="wb", prefix=".squad-image-", suffix=".tmp",
            dir=str(target.parent), delete=False,
        ) as temporary:
            temporary_path = Path(temporary.name)
            temporary.write(content)
        os.replace(str(temporary_path), str(target))
    except OSError:
        if temporary_path and temporary_path.exists():
            try:
                temporary_path.unlink()
            except OSError:
                current_app.logger.exception(
                    "Could not remove temporary player image %s", temporary_path
                )
        raise
    return True


def _save_default_svg(
    target: Path, filename: str, player: RosterPlayer, team: str
) -> bool:
    default_svg = Path(current_app.static_folder) / "images" / filename
    try:
        content = default_svg.read_bytes()
        if len(content) > MAX_IMAGE_BYTES:
            raise SquadSyncError("Default player image exceeds the size limit")
        png_content = _convert_to_png(content, "image/svg+xml")
        _write_png(target, png_content)
        current_app.logger.info(
            "Saved %s for %s (%s)", filename, player.name, team
        )
        return True
    except (OSError, SquadSyncError) as error:
        current_app.logger.warning(
            "Could not save %s for %s (%s): %s",
            filename, player.name, team, error,
        )
        return False


def _save_default_images(
    target: Path, micro_target: Path, player: RosterPlayer, team: str
) -> bool:
    full_saved = _save_default_svg(target, "Default.svg", player, team)
    micro_saved = _save_default_svg(
        micro_target, "Default-MICRO.svg", player, team
    )
    return full_saved or micro_saved


def _create_micro_image(source: Path, target: Path) -> None:
    with Image.open(source) as image:
        width, height = image.size
        if width < MICRO_CROP_WIDTH or height < MICRO_CROP_TOP + MICRO_CROP_HEIGHT:
            raise SquadSyncError(
                "Player image is too small for the configured micro crop"
            )
        left = (width - MICRO_CROP_WIDTH) // 2
        box = (
            left,
            MICRO_CROP_TOP,
            left + MICRO_CROP_WIDTH,
            MICRO_CROP_TOP + MICRO_CROP_HEIGHT,
        )
        micro = image.convert("RGBA").crop(box)
        with BytesIO() as output:
            micro.save(output, format="PNG")
            _write_png(target, output.getvalue())


def _is_png_file(path: Path) -> bool:
    try:
        with path.open("rb") as image_file:
            return image_file.read(len(PNG_SIGNATURE)) == PNG_SIGNATURE
    except OSError:
        return False


def _ensure_micro_image(
    source: Path, target: Path, player: RosterPlayer, team: str,
    force: bool = False,
) -> bool:
    if not force and _is_png_file(target):
        return False
    try:
        _create_micro_image(source, target)
        return True
    except (OSError, SquadSyncError) as error:
        current_app.logger.warning(
            "Could not crop micro image for %s (%s): %s; using default micro image",
            player.name, team, error,
        )
        return _save_default_svg(
            target, "Default-MICRO.svg", player, team
        )


def _fetch_image(session: Session, player: RosterPlayer, team: str) -> bool:
    directory = Path(current_app.static_folder) / "images" / "squads" / team
    micro_directory = (
        Path(current_app.static_folder) / "images" / "squads" / (team + "-MICRO")
    )
    filename = re.sub(r"\s+", "-", player.name.strip())
    if filename in ("", ".", "..") or Path(filename).name != filename:
        raise SquadSyncError("Unsafe image filename for {}".format(player.name))
    target = directory / (filename + ".png")
    micro_target = micro_directory / (filename + ".png")
    if not player.image_url:
        current_app.logger.warning(
            "Player image URL missing for %s (%s); using default image",
            player.name, team,
        )
        if _is_png_file(target):
            return _ensure_micro_image(target, micro_target, player, team)
        return _save_default_images(target, micro_target, player, team)

    try:
        directory.mkdir(parents=True, exist_ok=True)
        response = session.get(
            player.image_url,
            headers={"Accept": "image/png"},
            timeout=REQUEST_TIMEOUT_SECONDS,
            verify=False
        )
        response.raise_for_status()
        content = response.content
        if len(content) > MAX_IMAGE_BYTES:
            raise SquadSyncError("Player image exceeds the size limit")
        if not content.startswith(PNG_SIGNATURE):
            raise SquadSyncError("Player image response is not PNG")
        image_changed = _write_png(target, content)
        micro_changed = _ensure_micro_image(
            target, micro_target, player, team, force=image_changed
        )
        if image_changed:
            time.sleep(REQUEST_DELAY_SECONDS)
        return image_changed or micro_changed
    except RequestException as error:
        current_app.logger.warning(
            "Could not fetch player image for %s (%s): %s",
            player.name, team, error,
        )
        if _is_png_file(target):
            return _ensure_micro_image(target, micro_target, player, team)
        return _save_default_images(target, micro_target, player, team)
    except (OSError, SquadSyncError) as error:
        current_app.logger.warning(
            "Could not save player image for %s (%s): %s; using default image",
            player.name, team, error,
        )
        return _save_default_images(target, micro_target, player, team)


def _fetch_text(session: Session, url: str) -> str:
    return _get(session, url, "text/html,application/xhtml+xml")


def _fetch_squad_data(session: Session, team: str) -> object:
    try:
        return json.loads(
            _get(session, team_squad_data_url(team), "application/json")
        )
    except json.JSONDecodeError as error:
        raise SquadSyncError(
            "Invalid JSON squad response for {}".format(team)
        ) from error


def _sync_team(team: str, session: Session) -> tuple[int, int]:
    players = parse_squad_data(team, _fetch_squad_data(session, team))
    profiles = []
    for index, player in enumerate(players):
        profile_html = _fetch_text(session, player.player_url)
        profiles.append(parse_player_profile(profile_html))
        if index + 1 < len(players):
            time.sleep(REQUEST_DELAY_SECONDS)

    downloaded_images = sum(_fetch_image(session, player, team) for player in players)

    existing = Squad.query.filter_by(Team=team).all()
    by_url_id = {
        str(player.URL_ID): player for player in existing if player.URL_ID is not None
    }
    by_name = {player.Name.casefold(): player for player in existing if player.Name}
    matched = set()

    try:
        for player_id, (roster_player, profile) in enumerate(
            zip(players, profiles), start=1
        ):
            row = by_url_id.get(roster_player.url_id)
            if row is None:
                row = by_name.get(roster_player.name.casefold())
            if row is None:
                row = Squad(Team=team)
                db.session.add(row)

            matched.add(id(row))
            row.Player_ID = player_id
            row.Jersey_No = roster_player.jersey_number
            row.Name = roster_player.name
            row.Team = team
            row.URL_ID = roster_player.url_id
            row.Player_URL = roster_player.player_url
            row.Captain = roster_player.captain
            row.Overseas = roster_player.overseas
            row.Role = roster_player.role
            row.Keeper = roster_player.keeper
            row.Batting = profile.batting
            row.Bowling = profile.bowling
            row.DOB = profile.dob
            row.Nationality = roster_player.nationality
            row.Debut = profile.debut

        for old_player in existing:
            if id(old_player) not in matched:
                db.session.delete(old_player)
        db.session.commit()
    except SQLAlchemyError:
        db.session.rollback()
        raise

    current_app.logger.info(
        "Squad sync completed for %s: %d players, %d new images",
        team, len(players), downloaded_images,
    )
    return len(players), downloaded_images


@contextmanager
def _sync_lock() -> Generator[bool, None, None]:
    if db.engine.dialect.name != "postgresql":
        yield True
        return

    with db.engine.connect() as connection:
        acquired = bool(connection.execute(
            text("SELECT pg_try_advisory_lock(:lock_key)"),
            {"lock_key": ADVISORY_LOCK_KEY},
        ).scalar())
        try:
            yield acquired
        finally:
            if acquired:
                connection.execute(
                    text("SELECT pg_advisory_unlock(:lock_key)"),
                    {"lock_key": ADVISORY_LOCK_KEY},
                )


def sync_squads() -> SquadSyncResult:
    """Refresh all configured teams, preserving a team's rows on scrape failure."""
    with _sync_lock() as acquired:
        if not acquired:
            current_app.logger.info("Squad sync skipped; another worker holds the lock")
            return {"skipped": True, "teams": 0, "players": 0, "images": 0}

        successful_teams = 0
        player_count = 0
        image_count = 0
        failures = []
        with Session() as session:
            session.headers.update({
                "User-Agent": "IPL-2026-squad-sync/1.0 "
                              "(https://github.com/rakshith2000/IPL-2026)",
                "Accept-Language": "en-US,en;q=0.9",
            })
            for team in TEAMS:
                try:
                    players, images = _sync_team(team, session)
                except (RequestException, SquadSyncError, SQLAlchemyError) as error:
                    db.session.rollback()
                    failures.append(team)
                    current_app.logger.exception(
                        "Squad sync failed for %s: %s", team, error
                    )
                    continue
                successful_teams += 1
                player_count += players
                image_count += images

        if failures:
            raise SquadSyncError(
                "Squad sync failed for teams: {}".format(", ".join(failures))
            )
        return {
            "skipped": False,
            "teams": successful_teams,
            "players": player_count,
            "images": image_count,
        }
