from flask import Flask, send_from_directory
from flask_apscheduler import APScheduler
from flask_sqlalchemy import SQLAlchemy
from flask_login import LoginManager
from werkzeug.security import generate_password_hash, check_password_hash
import os, requests, uuid
from datetime import datetime, timedelta

# Same season reference data main.py reads, out of config.json
from .config import liveURL_Prefix, liveURL_Suffix, full_name, SEASON_YEAR, PLAYOFF_SPOTS
from .utils.formatting import super_overs

def render_live_URL(tA, tB, mn, dt):
    teamAB = full_name[tA].replace(" ", "-").lower() + "-vs-" + full_name[tB].replace(" ", "-").lower()
    if mn.isdigit():
        matchNo = "match-" + mn
    elif tA != "TBA" and tB != "TBA":
        matchNo = mn.lower().replace(' ','-')
    else:
        matchNo = mn.lower().replace(' ','-') + "-ipl-2026t20"
    dt = dt.strftime("%d-%B-%Y").lower()
    URL = liveURL_Prefix + teamAB + "-" + matchNo + "-" + dt + liveURL_Suffix
    print(URL)
    return URL

def add_days(value, days):
    return value + timedelta(days=days)

def eval_str(value):
    return eval(value)

db = SQLAlchemy()

def create_app():
    app = Flask(__name__)

    # Set config from environment variables or defaults
    app.config['SECRET_KEY'] = os.environ.get('SECRET_KEY', 'secret-key')
    app.config['SQLALCHEMY_DATABASE_URI'] = os.environ.get('DATABASE_URL', 'sqlite:///IPL.sqlite')

    @app.route('/service-worker.js')
    def service_worker():
        response = send_from_directory(app.static_folder, 'sw.js')
        response.headers['Service-Worker-Allowed'] = '/'
        response.headers['Cache-Control'] = 'no-cache'
        return response

    app.jinja_env.filters['add_days'] = add_days
    app.jinja_env.filters['eval_str'] = eval_str
    app.jinja_env.filters['render_live_URL'] = render_live_URL

    # Three templates print a fixture's super overs; they all read the stored
    # A_info/B_info through this rather than reaching for the keys themselves.
    app.jinja_env.globals['super_overs'] = super_overs
    app.jinja_env.globals['SEASON'] = SEASON_YEAR
    app.jinja_env.globals['SPOTS'] = PLAYOFF_SPOTS

    db.init_app(app)
    login_manager = LoginManager()
    login_manager.login_view = 'auth.login'
    login_manager.init_app(app)

    from .models import User, migrate_toppers_season, migrate_fixture_result_fields
    #
    @login_manager.user_loader
    def load_user(user_id):
        return User.query.get(user_id)

    from .main import main as main_blueprint
    app.register_blueprint(main_blueprint)

    from .auth import auth as auth_blueprint
    app.register_blueprint(auth_blueprint)

    from .api import api as api_blueprint
    app.register_blueprint(api_blueprint)

    from . import models
    from .main import refresh_qualification, update_toppers
    from .services.team_intelligence import refresh_team_intelligence
    from .services.notifications import run_notification_monitor
    from .services.squad_sync import SquadSyncError, sync_squads
    from click import ClickException

    scheduler = APScheduler()
    scheduler.init_app(app)
    scheduler.start()

    @scheduler.task('interval', id='notification_monitor_task',
                    seconds=15, misfire_grace_time=30)
    def notification_monitor_task():
        with app.app_context():
            try:
                run_notification_monitor()
            except Exception:
                app.logger.exception('Scheduled notification monitor failed')

    @scheduler.task('interval', id='ping_task', seconds=600, misfire_grace_time=120)
    def ping():
        try:
            # Replace with your app's URL
            response = requests.get('https://tata-ipl2026.onrender.com/login')
            print(f"Ping successful, status code: {response.status_code}")
        except Exception as e:
            print(f"Error pinging app: {e}")
    
    from .seed import seed_all, seed_all_locked

    @app.cli.command('seed')
    def seed_command():
        """Load reference data into the tables."""
        seed_all()

    @app.cli.command('refresh-team-intelligence')
    def refresh_team_intelligence_command():
        """Fetch, validate, and store source-backed team research now."""
        with app.app_context():
            result = refresh_team_intelligence()
            print(f"Team research refreshed for {result['teams']} teams.")

    @app.cli.command('sync-squad')
    def sync_squad_command():
        """Fetch current team rosters, player profiles, and photos."""
        with app.app_context():
            try:
                result = sync_squads()
            except SquadSyncError as error:
                raise ClickException(str(error)) from error
        if result['skipped']:
            print("Squad sync skipped because another worker holds the lock.")
        else:
            print(
                "Squad sync completed for {teams} teams and {players} players; "
                "downloaded {images} images.".format(**result)
            )

    with app.app_context():
        db.create_all()
        migrate_toppers_season(str(int(SEASON_YEAR) - 1))
        migrate_fixture_result_fields()
        if os.environ.get('SEED_ON_STARTUP', '1') == '1':
            try:
                seed_all_locked()
            except Exception:
                app.logger.exception('seeding failed')   # never block boot

    @scheduler.task('interval', id='qualification_task', hours=1, misfire_grace_time=120)
    def update_qualification():
        with app.app_context():
            try:
                refresh_qualification()
                print("Qualification percentages updated.")
            except Exception as e:
                print(f"Error updating qualifications: {e}")

    @scheduler.task('interval', id='update_toppers_task', minutes=10, misfire_grace_time=120)
    def update_toppers_task():
        with app.app_context():
            try:
                update_toppers()
                print("Top players updated.")
            except Exception as e:
                print(f"Error updating toppers: {e}")

    @scheduler.task(
        'cron', id='team_intelligence_task', hour='*/6',
        timezone='Asia/Kolkata', misfire_grace_time=3600,
    )
    def update_team_intelligence_task():
        with app.app_context():
            try:
                result = refresh_team_intelligence()
                app.logger.info(
                    "Team research refreshed for %s teams at %s",
                    result['teams'], result['refreshed_at'],
                )
            except Exception:
                app.logger.exception("Scheduled team research refresh failed")

    @scheduler.task(
        'cron', id='squad_sync_task', hour=3, minute=30,
        timezone='Asia/Kolkata', misfire_grace_time=3600,
    )
    def update_squad_task():
        with app.app_context():
            try:
                result = sync_squads()
            except SquadSyncError:
                app.logger.exception("Scheduled squad sync failed")
            else:
                if result['skipped']:
                    app.logger.info("Scheduled squad sync skipped; another worker holds the lock")
                else:
                    app.logger.info(
                        "Scheduled squad sync completed for %s teams and %s players",
                        result['teams'], result['players'],
                    )

    return app
