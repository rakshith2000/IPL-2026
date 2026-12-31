"""Focused tests for the official IPL squad synchronization."""

import unittest
from io import BytesIO
from pathlib import Path
import sys
import tempfile
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from flask import Flask
from PIL import Image
from requests import Session
from requests.exceptions import ConnectionError as RequestConnectionError

from IPL import db
from IPL.models import Squad
from IPL.services.squad_sync import (
    RosterPlayer,
    SquadSyncError,
    _convert_to_png,
    _fetch_image,
    _sync_team,
    parse_player_profile,
    parse_squad_data,
    team_squad_data_url,
    team_squad_url,
)


def squad_payload():
    return {
        "data": {
            "squad": {
                "players": [
                    {
                        "playerGid": "1f8498f3-a468-43f6-b7aa-33a8a5700440",
                        "slug": "dewald-brevis",
                        "name": "Dewald Brevis",
                        "role": "batsman",
                        "country": "South Africa",
                        "isCaptain": False,
                        "isInternational": True,
                        "isWicketKeeper": False,
                        "jerseyNumber": "12",
                        "imageUrl": "https://www.iplt20.com/api/team-assets?pathname=player%2F1.png",
                    },
                    {
                        "playerGid": "8896ead7-bac4-452d-bad8-251abc420267",
                        "slug": "ruturaj-gaikwad",
                        "name": "Ruturaj Gaikwad",
                        "role": "wicketkeeper",
                        "country": "India",
                        "isCaptain": True,
                        "isInternational": False,
                        "isWicketKeeper": True,
                        "jerseyNumber": "7",
                        "imageUrl": "https://www.iplt20.com/api/team-assets?pathname=player%2F2.png",
                    },
                ]
            }
        }
    }


def png_image(width=700, height=500):
    image = Image.new("RGBA", (width, height), (20, 30, 40, 255))
    image.putpixel((150, 35), (255, 0, 0, 255))
    image.putpixel((549, 434), (0, 255, 0, 255))
    image.putpixel((149, 35), (0, 0, 255, 255))
    image.putpixel((150, 34), (255, 255, 0, 255))
    with BytesIO() as output:
        image.save(output, format="PNG")
        return output.getvalue()


class SquadSyncParserTests(unittest.TestCase):
    def test_team_url_uses_full_name_and_configured_season(self):
        self.assertEqual(
            team_squad_url("CSK"),
            "https://www.iplt20.com/teams/chennai-super-kings/squad?season=2026",
        )

    def test_team_data_url_requests_json_squad_for_configured_season(self):
        self.assertEqual(
            team_squad_data_url("CSK"),
            "https://www.iplt20.com/api/bff/cms/teams/chennai-super-kings"
            "?season=2026&tab=squad",
        )

    def test_squad_data_parser_extracts_roster_identity_badges_and_images(self):
        players = parse_squad_data("CSK", squad_payload())

        self.assertEqual(len(players), 2)
        self.assertEqual(players[0].name, "Dewald Brevis")
        self.assertEqual(players[0].url_id, "1f8498f3-a468-43f6-b7aa-33a8a5700440")
        self.assertEqual(
            players[0].player_url,
            "https://www.iplt20.com/players/"
            "1f8498f3-a468-43f6-b7aa-33a8a5700440/dewald-brevis",
        )
        self.assertEqual(players[0].overseas, "Y")
        self.assertEqual(players[0].role, "Batter")
        self.assertEqual(players[0].keeper, "N")
        self.assertEqual(players[0].nationality, "South Africa")
        self.assertEqual(players[0].jersey_number, "12")
        self.assertEqual(
            players[0].image_url,
            "https://www.iplt20.com/api/team-assets?pathname=player%2F1.png",
        )
        self.assertEqual(players[1].captain, "Y")
        self.assertEqual(players[1].role, "Wicket Keeper")
        self.assertEqual(players[1].keeper, "Y")
        self.assertEqual(players[1].nationality, "India")
        self.assertEqual(players[1].jersey_number, "7")

        allrounder_payload = squad_payload()
        allrounder_payload["data"]["squad"]["players"][0]["role"] = "allrounder"
        self.assertEqual(
            parse_squad_data("CSK", allrounder_payload)[0].role,
            "All Rounder",
        )

    def test_squad_data_parser_rejects_empty_roster_response(self):
        with self.assertRaises(SquadSyncError):
            parse_squad_data("CSK", {"data": {"squad": {"players": []}}})

    def test_squad_data_parser_normalizes_missing_jersey_numbers(self):
        for jersey_number in (None, "   "):
            with self.subTest(jersey_number=jersey_number):
                payload = squad_payload()
                payload["data"]["squad"]["players"][0]["jerseyNumber"] = jersey_number

                player = parse_squad_data("CSK", payload)[0]

                self.assertIsNone(player.jersey_number)

    def test_squad_data_parser_normalizes_numeric_jersey_numbers(self):
        payload = squad_payload()
        payload["data"]["squad"]["players"][0]["jerseyNumber"] = 12

        player = parse_squad_data("CSK", payload)[0]

        self.assertEqual(player.jersey_number, "12")

    def test_profile_parser_extracts_remaining_profile_facts(self):
        html = """
        <dl data-testid="player-profile-facts">
          <div><dt>Born</dt><dd>8 May 1993</dd></div>
          <div><dt>Bowling Style</dt><dd>Right Arm Fast</dd></div>
          <div><dt>Batting Style</dt><dd>Right Handed</dd></div>
          <div><dt>IPL Debut</dt><dd>2014</dd></div>
        </dl>
        """

        profile = parse_player_profile(html)

        self.assertEqual(profile.batting, "Right Handed")
        self.assertEqual(profile.bowling, "Right Arm Fast")
        self.assertEqual(profile.dob.isoformat(), "1993-05-08")
        self.assertEqual(profile.debut, "2014")

    def test_profile_parser_accepts_sept_month_abbreviation(self):
        html = """
        <dl data-testid="player-profile-facts">
          <div><dt>Born</dt><dd>22 Sept 1994</dd></div>
        </dl>
        """

        profile = parse_player_profile(html)

        self.assertEqual(profile.dob.isoformat(), "1994-09-22")

    def test_image_downloader_saves_png_using_existing_squad_path(self):
        response = Mock()
        response.content = png_image()
        response.headers = {"Content-Type": "image/png"}
        player = RosterPlayer(
            name="Player One",
            url_id="1f8498f3-a468-43f6-b7aa-33a8a5700440",
            player_url="https://www.iplt20.com/players/1f8498f3-a468-43f6-b7aa-33a8a5700440/player-one",
            image_url="https://www.iplt20.com/api/team-assets?pathname=player%2F1.png",
            jersey_number="12",
            role="Batter",
            captain="N",
            overseas="N",
            keeper="N",
            nationality="India",
        )
        session = Session()
        session.get = Mock(return_value=response)

        with patch("IPL.services.squad_sync.time.sleep"):
            downloaded = _fetch_image(session, player, "CSK")

        image_path = (
            Path(self.app.static_folder) / "images" / "squads" / "CSK" / "Player-One.png"
        )
        self.assertTrue(downloaded)
        self.assertEqual(image_path.read_bytes(), response.content)
        micro_path = (
            Path(self.app.static_folder)
            / "images"
            / "squads"
            / "CSK-MICRO"
            / "Player-One.png"
        )
        with Image.open(micro_path) as micro:
            self.assertEqual(micro.size, (400, 400))
            self.assertEqual(micro.getpixel((0, 0)), (255, 0, 0, 255))
            self.assertEqual(micro.getpixel((399, 399)), (0, 255, 0, 255))

    def test_existing_player_png_is_checked_but_not_rewritten_when_unchanged(self):
        player = RosterPlayer(
            name="Existing Player",
            url_id="1f8498f3-a468-43f6-b7aa-33a8a5700440",
            player_url="https://www.iplt20.com/players/"
            "1f8498f3-a468-43f6-b7aa-33a8a5700440/existing-player",
            image_url="https://www.iplt20.com/api/player-image",
            jersey_number=None,
            role="Batter",
            captain="N",
            overseas="N",
            keeper="N",
            nationality="India",
        )
        full_path = (
            Path(self.app.static_folder)
            / "images"
            / "squads"
            / "CSK"
            / "Existing-Player.png"
        )
        full_path.parent.mkdir(parents=True, exist_ok=True)
        existing_png = png_image()
        full_path.write_bytes(existing_png)
        response = Mock()
        response.content = existing_png
        response.headers = {"Content-Type": "image/png"}
        session = Session()
        session.get = Mock(return_value=response)

        with patch("IPL.services.squad_sync.time.sleep"):
            created = _fetch_image(session, player, "CSK")

        micro_path = (
            Path(self.app.static_folder)
            / "images"
            / "squads"
            / "CSK-MICRO"
            / "Existing-Player.png"
        )
        self.assertTrue(created)
        self.assertTrue(micro_path.is_file())
        session.get.assert_called_once()
        micro_content = micro_path.read_bytes()

        with patch("IPL.services.squad_sync.time.sleep"):
            changed = _fetch_image(session, player, "CSK")

        self.assertFalse(changed)
        self.assertEqual(full_path.read_bytes(), existing_png)
        self.assertEqual(micro_path.read_bytes(), micro_content)
        self.assertEqual(session.get.call_count, 2)

    def test_changed_web_png_replaces_full_and_micro_images(self):
        player = RosterPlayer(
            name="Updated Player",
            url_id="1f8498f3-a468-43f6-b7aa-33a8a5700440",
            player_url="https://www.iplt20.com/players/"
            "1f8498f3-a468-43f6-b7aa-33a8a5700440/updated-player",
            image_url="https://www.iplt20.com/api/player-image",
            jersey_number=None,
            role="Batter",
            captain="N",
            overseas="N",
            keeper="N",
            nationality="India",
        )
        full_path = (
            Path(self.app.static_folder)
            / "images"
            / "squads"
            / "CSK"
            / "Updated-Player.png"
        )
        full_path.parent.mkdir(parents=True, exist_ok=True)
        full_path.write_bytes(png_image())
        updated_png = png_image()
        with Image.open(BytesIO(updated_png)) as image:
            image.putpixel((350, 250), (255, 0, 255, 255))
            with BytesIO() as output:
                image.save(output, format="PNG")
                updated_png = output.getvalue()

        response = Mock()
        response.content = updated_png
        response.headers = {"Content-Type": "image/png"}
        session = Session()
        session.get = Mock(return_value=response)

        with patch("IPL.services.squad_sync.time.sleep"):
            changed = _fetch_image(session, player, "CSK")

        micro_path = (
            Path(self.app.static_folder)
            / "images"
            / "squads"
            / "CSK-MICRO"
            / "Updated-Player.png"
        )
        self.assertTrue(changed)
        self.assertEqual(full_path.read_bytes(), updated_png)
        with Image.open(micro_path) as micro:
            self.assertEqual(micro.getpixel((200, 215)), (255, 0, 255, 255))
        session.get.assert_called_once()

    def test_failed_refresh_preserves_existing_player_image(self):
        player = RosterPlayer(
            name="Offline Player",
            url_id="1f8498f3-a468-43f6-b7aa-33a8a5700440",
            player_url="https://www.iplt20.com/players/"
            "1f8498f3-a468-43f6-b7aa-33a8a5700440/offline-player",
            image_url="https://www.iplt20.com/api/player-image",
            jersey_number=None,
            role="Batter",
            captain="N",
            overseas="N",
            keeper="N",
            nationality="India",
        )
        full_path = (
            Path(self.app.static_folder)
            / "images"
            / "squads"
            / "CSK"
            / "Offline-Player.png"
        )
        full_path.parent.mkdir(parents=True, exist_ok=True)
        existing_png = png_image()
        full_path.write_bytes(existing_png)
        session = Session()
        session.get = Mock(side_effect=RequestConnectionError("offline"))

        created = _fetch_image(session, player, "CSK")

        self.assertTrue(created)
        self.assertEqual(full_path.read_bytes(), existing_png)
        self.assertTrue(
            (
                Path(self.app.static_folder)
                / "images"
                / "squads"
                / "CSK-MICRO"
                / "Offline-Player.png"
            ).is_file()
        )

    def test_image_downloader_uses_default_for_svg_player_image(self):
        default_svg = (
            b'<svg xmlns="http://www.w3.org/2000/svg" width="3" height="3">'
            b'<rect width="3" height="3" fill="#00ff00"/></svg>'
        )
        default_path = Path(self.app.static_folder) / "images" / "Default.svg"
        default_path.parent.mkdir(parents=True, exist_ok=True)
        default_path.write_bytes(default_svg)
        default_micro_svg = (
            b'<svg xmlns="http://www.w3.org/2000/svg" width="2" height="2" '
            b'viewBox="0 0 2 2"><rect width="2" height="2" fill="#0000ff"/></svg>'
        )
        default_micro_path = default_path.parent / "Default-MICRO.svg"
        default_micro_path.write_bytes(default_micro_svg)

        response = Mock()
        response.content = (
            b'<svg xmlns="http://www.w3.org/2000/svg" width="2" height="2">'
            b'<rect width="2" height="2" fill="#ff0000"/></svg>'
        )
        response.headers = {"Content-Type": "image/svg+xml; charset=utf-8"}
        player = RosterPlayer(
            name="Vector Player",
            url_id="1f8498f3-a468-43f6-b7aa-33a8a5700440",
            player_url="https://www.iplt20.com/players/1f8498f3-a468-43f6-b7aa-33a8a5700440/vector-player",
            image_url="https://www.iplt20.com/api/team-assets?pathname=player%2F3.svg",
            jersey_number="99",
            role="Batter",
            captain="N",
            overseas="N",
            keeper="N",
            nationality="India",
        )
        session = Session()
        session.get = Mock(return_value=response)

        with patch("IPL.services.squad_sync.time.sleep"):
            downloaded = _fetch_image(session, player, "CSK")

        image_path = (
            Path(self.app.static_folder) / "images" / "squads" / "CSK" / "Vector-Player.png"
        )
        self.assertTrue(downloaded)
        self.assertEqual(
            image_path.read_bytes(),
            _convert_to_png(default_svg, "image/svg+xml"),
        )
        micro_path = (
            Path(self.app.static_folder)
            / "images"
            / "squads"
            / "CSK-MICRO"
            / "Vector-Player.png"
        )
        self.assertEqual(
            micro_path.read_bytes(),
            _convert_to_png(default_micro_svg, "image/svg+xml"),
        )

    def test_image_downloader_uses_default_svg_when_player_image_is_unavailable(self):
        default_svg = (
            b'<svg xmlns="http://www.w3.org/2000/svg" width="2" height="2">'
            b'<rect width="2" height="2" fill="#777777"/></svg>'
        )
        default_path = Path(self.app.static_folder) / "images" / "Default.svg"
        default_path.parent.mkdir(parents=True, exist_ok=True)
        default_path.write_bytes(default_svg)
        default_micro_svg = (
            b'<svg xmlns="http://www.w3.org/2000/svg" width="2" height="2">'
            b'<rect width="2" height="2" fill="#0000ff"/></svg>'
        )
        (default_path.parent / "Default-MICRO.svg").write_bytes(default_micro_svg)

        players = (
            RosterPlayer(
                name="Player Missing",
                url_id="1f8498f3-a468-43f6-b7aa-33a8a5700440",
                player_url="https://www.iplt20.com/players/"
                "1f8498f3-a468-43f6-b7aa-33a8a5700440/player-missing",
                image_url=None,
                jersey_number=None,
                role="Batter",
                captain="N",
                overseas="N",
                keeper="N",
                nationality="India",
            ),
            RosterPlayer(
                name="Player Failed",
                url_id="8896ead7-bac4-452d-bad8-251abc420267",
                player_url="https://www.iplt20.com/players/"
                "8896ead7-bac4-452d-bad8-251abc420267/player-failed",
                image_url="https://www.iplt20.com/api/player-image",
                jersey_number=None,
                role="Batter",
                captain="N",
                overseas="N",
                keeper="N",
                nationality="India",
            ),
        )

        for player in players:
            with self.subTest(player=player.name):
                session = Session()
                session.get = Mock(side_effect=RequestConnectionError("unavailable"))

                with patch("IPL.services.squad_sync.time.sleep"):
                    downloaded = _fetch_image(session, player, "CSK")

                image_path = (
                    Path(self.app.static_folder)
                    / "images"
                    / "squads"
                    / "CSK"
                    / (player.name.replace(" ", "-") + ".png")
                )
                self.assertTrue(downloaded)
                self.assertTrue(image_path.read_bytes().startswith(b"\x89PNG\r\n\x1a\n"))
                micro_path = (
                    Path(self.app.static_folder)
                    / "images"
                    / "squads"
                    / "CSK-MICRO"
                    / (player.name.replace(" ", "-") + ".png")
                )
                self.assertEqual(
                    micro_path.read_bytes(),
                    _convert_to_png(default_micro_svg, "image/svg+xml"),
                )
                if player.image_url:
                    session.get.assert_called_once()
                else:
                    session.get.assert_not_called()

    def test_svg_conversion_detects_svg_content_without_svg_mime_type(self):
        svg = (
            b'<?xml version="1.0" encoding="UTF-8"?>'
            b'<svg xmlns="http://www.w3.org/2000/svg" width="1" height="1"/>'
        )

        png = _convert_to_png(svg, "application/octet-stream")

        self.assertTrue(png.startswith(b"\x89PNG\r\n\x1a\n"))

    @classmethod
    def setUpClass(cls):
        cls.static_dir = tempfile.TemporaryDirectory()
        cls.app = Flask("squad-sync-tests", static_folder=cls.static_dir.name)
        cls.app.config["SQLALCHEMY_DATABASE_URI"] = "sqlite://"
        cls.app.config["SQLALCHEMY_TRACK_MODIFICATIONS"] = False
        db.init_app(cls.app)

    @classmethod
    def tearDownClass(cls):
        cls.static_dir.cleanup()

    def setUp(self):
        self.app_context = self.app.app_context()
        self.app_context.push()
        db.create_all()

    def tearDown(self):
        db.session.remove()
        db.drop_all()
        self.app_context.pop()

    def test_team_sync_numbers_roster_and_reuses_matching_player_row(self):
        existing_player = Squad(
            Player_ID=8, Team="CSK", Name="Ruturaj Gaikwad", URL_ID="258"
        )
        stale_player = Squad(
            Player_ID=3, Team="CSK", Name="Former Player", URL_ID="99"
        )
        other_team_player = Squad(
            Player_ID=1, Team="DC", Name="KL Rahul", URL_ID="1125"
        )
        db.session.add_all((existing_player, stale_player, other_team_player))
        db.session.commit()
        existing_id = existing_player.id

        profile_template = """
        <dl data-testid="player-profile-facts">
          <div><dt>Born</dt><dd>8 May 1993</dd></div>
          <div><dt>Batting Style</dt><dd>Right Handed</dd></div>
          <div><dt>Bowling Style</dt><dd>Right Arm Fast</dd></div>
          <div><dt>IPL Debut</dt><dd>2014</dd></div>
        </dl>
        """

        with patch(
            "IPL.services.squad_sync._fetch_squad_data",
            return_value=squad_payload(),
        ), patch(
            "IPL.services.squad_sync._fetch_text",
            return_value=profile_template,
        ), \
                patch("IPL.services.squad_sync._fetch_image", return_value=False):
            player_count, image_count = _sync_team("CSK", Session())

        players = Squad.query.filter_by(Team="CSK").order_by(Squad.Player_ID).all()
        self.assertEqual((player_count, image_count), (2, 0))
        self.assertEqual([player.Player_ID for player in players], [1, 2])
        self.assertEqual(players[0].Name, "Dewald Brevis")
        self.assertEqual(players[0].URL_ID, "1f8498f3-a468-43f6-b7aa-33a8a5700440")
        self.assertEqual(players[0].Jersey_No, "12")
        self.assertEqual(players[0].Role, "Batter")
        self.assertEqual(players[0].Keeper, "N")
        self.assertEqual(players[0].Nationality, "South Africa")
        self.assertEqual(players[1].id, existing_id)
        self.assertEqual(players[1].Keeper, "Y")
        self.assertEqual(players[1].Jersey_No, "7")
        self.assertEqual(players[1].Role, "Wicket Keeper")
        self.assertEqual(players[1].Nationality, "India")
        self.assertEqual(Squad.query.filter_by(Team="DC").count(), 1)
        self.assertEqual(Squad.query.filter_by(Name="Former Player").count(), 0)


if __name__ == "__main__":
    unittest.main()
