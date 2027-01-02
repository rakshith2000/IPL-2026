from . import db
from flask_login import UserMixin
from werkzeug.security import generate_password_hash, check_password_hash
from datetime import datetime
from sqlalchemy import inspect, text
import uuid

class User(db.Model, UserMixin):
    id = db.Column(db.UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    email = db.Column(db.String(100), unique=True)
    password = db.Column(db.String(100))
    name = db.Column(db.String(100))
    webauthn_credential_id = db.Column(db.LargeBinary)
    webauthn_public_key = db.Column(db.LargeBinary)
    webauthn_sign_count = db.Column(db.Integer, default=0)

class Pointstable(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    logo_path = db.Column(db.String)
    team_name = db.Column(db.String)
    P = db.Column(db.Integer)
    W = db.Column(db.Integer)
    L = db.Column(db.Integer)
    NR = db.Column(db.Integer)
    Points = db.Column(db.Integer)
    NRR = db.Column(db.Float)
    For = db.Column(db.JSON)
    Against = db.Column(db.JSON)
    Win_List = db.Column(db.String)
    qed = db.Column(db.String)
    Qual = db.Column(db.Float)
    Top2 = db.Column(db.Float)

class Fixture(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    Match_No = db.Column(db.String)
    Date = db.Column(db.Date)
    Time = db.Column(db.Time)
    Team_A = db.Column(db.String)
    Team_B = db.Column(db.String)
    Venue = db.Column(db.String)
    Result = db.Column(db.String)
    A_info = db.Column(db.JSON)
    B_info = db.Column(db.JSON)
    Win_T = db.Column(db.String)
    Match_ID = db.Column(db.Integer)
    POTM = db.Column(db.JSON)
    Rank = db.Column(db.JSON)
    Match_Type = db.Column(db.String(32), nullable=True)
    Result_Data = db.Column(db.JSON, nullable=True)

class Squad(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    Player_ID = db.Column(db.Integer)
    Jersey_No = db.Column(db.String)
    Name = db.Column(db.String)
    Team = db.Column(db.String)
    Captain = db.Column(db.String)
    Keeper = db.Column(db.String)
    Overseas = db.Column(db.String)
    Role = db.Column(db.String)
    Batting = db.Column(db.String)
    Bowling = db.Column(db.String)
    Nationality = db.Column(db.String)
    DOB = db.Column(db.Date)
    Debut = db.Column(db.String)
    URL_ID = db.Column(db.String)
    Player_URL = db.Column(db.String)

class Toppers(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    category = db.Column(db.String(255))
    stats = db.Column(db.JSON)
    season = db.Column(db.String(4))


def migrate_toppers_season(legacy_season):
    """Add season to existing Toppers tables and tag unversioned rows as legacy."""
    columns = {column['name'] for column in inspect(db.engine).get_columns('toppers')}
    if 'season' not in columns:
        with db.engine.begin() as connection:
            connection.execute(text('ALTER TABLE toppers ADD COLUMN season VARCHAR(4)'))

    with db.engine.begin() as connection:
        connection.execute(
            text('UPDATE toppers SET season = :season WHERE season IS NULL'),
            {'season': legacy_season},
        )


def migrate_fixture_result_fields():
    """Add machine-readable match result columns to existing IPL databases."""
    columns = {column['name'] for column in inspect(db.engine).get_columns('fixture')}
    with db.engine.begin() as connection:
        if 'Match_Type' not in columns:
            connection.execute(text('ALTER TABLE fixture ADD COLUMN "Match_Type" VARCHAR(32)'))
        if 'Result_Data' not in columns:
            connection.execute(text('ALTER TABLE fixture ADD COLUMN "Result_Data" JSON'))


class TeamIntelligence(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    season = db.Column(db.String(16), nullable=False, index=True)
    team_name = db.Column(db.String(64), nullable=False, index=True)
    refreshed_at = db.Column(db.DateTime, nullable=False, index=True)
    data = db.Column(db.JSON, nullable=False)


class LLMUsage(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    created_at = db.Column(db.DateTime, nullable=False, index=True)
    model = db.Column(db.String(64), nullable=False)
    operation = db.Column(db.String(32), nullable=False)
    input_tokens = db.Column(db.Integer, nullable=False, default=0)
    cached_tokens = db.Column(db.Integer, nullable=False, default=0)
    output_tokens = db.Column(db.Integer, nullable=False, default=0)
    total_tokens = db.Column(db.Integer, nullable=False, default=0)
    cost_usd = db.Column(db.Numeric(18, 12), nullable=False, default=0)
    usage_available = db.Column(db.Boolean, nullable=False, default=True)


class PushSubscription(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    endpoint = db.Column(db.String(2048), unique=True, nullable=False)
    keys = db.Column(db.JSON, nullable=False)
    alerts = db.Column(db.JSON, nullable=False, default=dict)
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow,
                           onupdate=datetime.utcnow)


class MatchNotificationState(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    match_no = db.Column(db.String(32), unique=True, nullable=False, index=True)
    state = db.Column(db.JSON, nullable=False, default=dict)
    updated_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow,
                           onupdate=datetime.utcnow)