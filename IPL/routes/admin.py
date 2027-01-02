"""Admin pages: adding a match result, removing one, and the manual overrides.

Every view here is behind @login_required. The update/delete pair are mirrors
of each other - whatever an up* writes, the matching del* takes back off - and
both re-stamp the standings rank and kick off a qualification refresh in the
background once the table has moved.
"""
import threading
import requests
from flask import current_app, render_template, request, redirect, url_for, flash, jsonify
from flask_login import login_required
from sqlalchemy.sql import text
from forex_python.converter import RatesNotAvailableError

from .. import db
from ..main import main
from ..models import Pointstable, Fixture
from ..config import pofs, full_name, clr
from ..services.playoffs import run_refresh_qualification_bg
from ..services.standings import update_rank_for_fixture, delete_rank_for_fixture
from ..services.results import (upMatchNormal, upMatchSuperOver, upMatchTied, upMatchAbandoned,
                                upMatchDLS, delMatchNormal, delMatchSuperOver, delMatchTied,
                                delMatchAbandoned, delMatchDLS)
from ..services.llm_usage import dashboard_data, usd_inr_rate
from ..services.result_validation import (
    ResultValidationError, parse_match_result,
)

def _legacy_match_type(form):
    """Infer an exact result type for existing forms; the template should send one explicitly."""
    match_type = (form.get('match_type') or '').strip().upper()
    if match_type:
        return match_type
    status = form.get('match_status')
    if status == 'completed':
        try:
            allocation = float(form.get('overs_per_side') or 20)
        except (TypeError, ValueError):
            allocation = 20
        return 'NORMAL' if allocation == 20 else 'REDUCED_OVERS'
    if status == 'interrupted_dls':
        try:
            allocation = float(form.get('overs_per_side') or 20)
        except (TypeError, ValueError):
            allocation = 20
        return 'DLS' if allocation == 20 else 'REDUCED_OVERS_DLS'
    if status == 'tied':
        if form.get('superover_outcome') == 'not_completed':
            return 'TIE_NO_SUPER_OVER'
        rounds = 1
        while 'so{}_runsA'.format(rounds + 1) in form:
            rounds += 1
        return 'MULTIPLE_SUPER_OVERS' if rounds > 1 else 'SUPER_OVER'
    if status == 'abandoned':
        if form.get('abandon_toss_status') == 'without_toss':
            return 'NO_RESULT_WITHOUT_TOSS'
        return 'NO_RESULT_AFTER_PLAY'
    return ''

def _overs_per_side(form):
    """How many overs each innings was entitled to: 20, or less if rain cut it.

    Only the completed and tied sections ask - a DLS result carries the revised
    allocation already. Five is the minimum a T20 can be reduced to and still
    count, and anything outside 5-20 is read as the full twenty rather than
    quietly booking an allocation the match cannot have had.
    """
    try:
        overs = float(form.get('overs_per_side') or 20)
    except (TypeError, ValueError):
        return 20
    return overs if 5 <= overs <= 20 else 20

def _revised(form, side):
    """What DLS credited one side with, and the target and overs it was set.

    The tied section shares the DLS panel with the DLS section, so the field
    names are the same ones upMatchDLS() reads.
    """
    return {'runsDLS': int(form.get('dls_runs' + side) or 0),
            'oversDLS': float(form.get('dls_overs' + side) or 0),
            'revTarget': int(form.get('dls_target') or 0),
            'revOvers': float(form.get('dls_overs') or 0)}

def _super_overs(form, side):
    """Every super over one side played, oldest first, off the update form.

    The super-over panel in updatematch.html is repeatable - a tied super over is
    replayed - and its blocks are numbered from 1 and renumbered on every add or
    remove, so they are walked until the next one is not there. Blank boxes come
    back as 0: the admin may well have only the runs for a two-ball super over.
    """
    innings = []
    n = 1
    while 'so{}_runs{}'.format(n, side) in form:
        innings.append({'runs': int(form['so{}_runs{}'.format(n, side)] or 0),
                        'overs': float(form['so{}_overs{}'.format(n, side)] or 0),
                        'wkts': int(form['so{}_wkts{}'.format(n, side)] or 0)})
        n += 1
    return innings

@main.route('/update')
@login_required
def update():
    FR = sorted(
        Fixture.query.all(),
        key=lambda r: (
            int(r.Match_No)
            if str(r.Match_No).isdigit()
            else {
                "Qualifier 1": 71,
                "Eliminator": 72,
                "Qualifier 2": 73,
                "Final": 74
            }[r.Match_No]
        )
    )

    key = request.args.get('key')

    return render_template('update.html', key=key, FR=FR)

@main.route('/updatematch', methods=['POST'])
@login_required
def updatematch():
    hint = request.form.get('hint')
    key = 1
    # Before: To render Update Input Web page
    if request.method == "POST" and hint == 'before':
        match = str(request.form.get('match')).upper()
        match = int(match) if match.isdigit() else pofs[match]
        FR = Fixture.query.filter_by(Match_No=str(match)).first()
        if match not in [i for i in range(1, 71)]+list(pofs.values()):
            flash('Invalid Match number to update', category='error')
            return redirect(url_for('main.update', key=key))
        if FR.Win_T != None:
            flash('Result for Match {} already updated, delete to update it again'.format(match), category='warning')
            return redirect(url_for('main.update', key=key))
        if FR.Team_A == 'TBA' or FR.Team_B == 'TBA':
            flash('Teams are not updated for Playoff Match {} to update its result'.format(match), category='warning')
            return redirect(url_for('main.update', key=key))
        return render_template('updatematch.html', FR=FR, fn=full_name, match=match, clr=clr)
    
    # After: To update Match Result to Database
    if request.method == 'POST' and hint == 'after':
        form = request.form.copy()
        form['match_type'] = _legacy_match_type(form)
        match_no = str(form.get('match') or '')
        fixture = Fixture.query.filter_by(Match_No=match_no).first()
        if fixture is None:
            flash('Invalid Match number to update', category='error')
            return redirect(url_for('main.update', key=key))
        if fixture.Win_T is not None:
            flash('Result for Match {} already updated, delete to update it again'.format(match_no), category='warning')
            return redirect(url_for('main.update', key=key))
        try:
            data = parse_match_result(form, fixture)
        except ResultValidationError as error:
            flash(str(error), category='error')
            return redirect(url_for('main.update', key=key))

        match_type = data['match_type']
        if match_type in {'NORMAL', 'REDUCED_OVERS'}:
            upMatchNormal(data)
        elif match_type in {'SUPER_OVER', 'MULTIPLE_SUPER_OVERS'}:
            upMatchSuperOver(data)
        elif match_type in {'TIE_NO_SUPER_OVER', 'ABANDONED_DURING_SUPER_OVER'}:
            upMatchTied(data)
        elif match_type in {'NO_RESULT_WITHOUT_TOSS', 'NO_RESULT_AFTER_TOSS', 'NO_RESULT_AFTER_PLAY'}:
            upMatchAbandoned(data)
        elif match_type in {'DLS', 'REDUCED_OVERS_DLS'}:
            upMatchDLS(data)

        update_rank_for_fixture(data['match'])
        flash('Match {} result updated successfully'.format(data['match']), category='success')
        from run import app as flask_app
        threading.Thread(target=run_refresh_qualification_bg, args=(flask_app,)).start()
        return redirect(url_for('main.update', key=key))

@main.route('/deletematch', methods=['POST'])
@login_required
def deletematch():
    hint = request.form.get('hint')
    key = 2
    # Before: To render Delete Input Web page
    if request.method == "POST" and hint == 'before':
        dmatch = str(request.form.get('dmatch')).upper()
        dmatch = int(dmatch) if dmatch.isdigit() else pofs[dmatch]
        FR = Fixture.query.filter_by(Match_No=str(dmatch)).first()
        if dmatch not in [i for i in range(1, 71)] + list(pofs.values()):
            flash('Invalid Match number to delete', category='error')
            return redirect(url_for('main.update', key=key))
        if FR.Win_T == None:
            flash('Result for Match {} is not yet updated to delete'.format(dmatch), category='warning')
            return redirect(url_for('main.update', key=key))
        return render_template('deletematch.html', FR=FR, fn=full_name, dmatch=dmatch, clr=clr)
    
    # After: To delete Match Result from Database
    if request.method == "POST" and hint == 'after':
        dmatch = request.form.get('dmatch')
        result = db.session.execute(text('SELECT "Result" FROM fixture WHERE "Match_No" = :match_no'),{'match_no': dmatch}).fetchall()
        res = result[0][0]
        data = {'match': dmatch}
        fixture = Fixture.query.filter_by(Match_No=str(dmatch)).first()
        match_type = getattr(fixture, 'Match_Type', None)

        # Stored match type is authoritative. Keyword checks remain only as a
        # migration fallback for fixtures created before Match_Type existed.
        if match_type in {'TIE_NO_SUPER_OVER', 'ABANDONED_DURING_SUPER_OVER'} or (
                not match_type and "Match tied" in res):
            delMatchTied(data)
        elif match_type in {'SUPER_OVER', 'MULTIPLE_SUPER_OVERS'} or (
                not match_type and "Super over" in res):
            delMatchSuperOver(data)
        elif match_type in {'NO_RESULT_WITHOUT_TOSS', 'NO_RESULT_AFTER_TOSS',
                            'NO_RESULT_AFTER_PLAY'} or (
                not match_type and "Match abandoned" in res):
            delMatchAbandoned(data)
        elif match_type in {'DLS', 'REDUCED_OVERS_DLS'} or (
                not match_type and "DLS" in res):
            delMatchDLS(data)
        else:
            delMatchNormal(data)

        delete_rank_for_fixture(dmatch)
        flash('Match {} result deleted successfully'.format(dmatch), category='success')
        from run import app as flask_app
        threading.Thread(target=run_refresh_qualification_bg, args=(flask_app,)).start()
        return redirect(url_for('main.update', key=key))

@main.route('/updatepotm', methods=['POST'])
@login_required
def updatepotm():
    hint = request.form.get('hint')
    key = 6
    if request.method == "POST" and hint == 'before':
        match = str(request.form.get('potmmatch')).upper()
        match = int(match) if match.isdigit() else pofs[match]
        FR = Fixture.query.filter_by(Match_No=str(match)).first()
        sq = db.session.execute(text('SELECT * FROM squad WHERE "Team" = :team_a OR "Team" = :team_b ORDER BY "Name"'),{'team_a': FR.Team_A, 'team_b': FR.Team_B}).fetchall()
        sq = [dict(row._mapping) for row in sq]
        if match not in [i for i in range(1, 71)]+list(pofs.values()):
            flash('Invalid Match number to update potm', category='error')
            return redirect(url_for('main.update', key=key))
        return render_template('updatepotm.html', FR=FR, fn=full_name, match=match, sq=sq, clr=clr)
    if request.method == 'POST' and hint == 'after':
        match_no = request.form.get('match')
        potm = request.form.get('potm')
        potmteam = request.form.get('team')
        FR = Fixture.query.filter_by(Match_No=match_no).first()
        FR.POTM = {'name': potm, 'team': potmteam}
        db.session.commit()

        flash('POTM for match {} updated successfully'.format(match_no), category='success')
        return redirect(url_for('main.update', key=key))

@main.route('/updateplayoffs', methods=['POST'])
@login_required
def updateplayoffs():
    hint = request.form.get('hint')
    key = 3
    if request.method == "POST" and hint == 'before':
        pomatch = request.form.get('pomatch').upper()
        if pomatch not in [str(i) for i in range(1, 71)] + ['Q1', 'E', 'Q2', 'F']:
            flash('Invalid match, Select a valid Playoff Match', category='error')
            return redirect(url_for('main.update', key=key))
        FR = Fixture.query.filter_by(Match_No=pofs[pomatch]).first()
        return render_template('playoffsupdate.html', pomatch=pofs[pomatch], teams=full_name, FR=FR, clr=clr)
    if request.method == 'POST' and hint == 'after':
        pomatch = request.form.get('pomatch')
        FR = Fixture.query.filter_by(Match_No=pomatch).first()
        if request.form.get('checkA') == 'YES':
            FR.Team_A = request.form.get('teamA')
        if request.form.get('checkB') == 'YES':
            FR.Team_B = request.form.get('teamB')
        if request.form.get('checkV') == 'YES':
            FR.Venue = request.form.get('venue')
        db.session.commit()
        flash('{} Playoff teams updated successfully'.format(pomatch), category='success')
        return redirect(url_for('main.update', key=key))

@main.route('/updatequalification', methods=['POST'])
@login_required
def updatequalification():
    key = 4
    qteam = request.form.get('qteam')
    PT = Pointstable.query.filter_by(team_name=qteam).first()
    PT.qed = "Q"
    db.session.commit()
    flash('Updated Qualification status for {} successfully'.format(qteam), category='success')
    return redirect(url_for('main.update', key=key))

@main.route('/updateelimination', methods=['POST'])
@login_required
def updateelimination():
    key = 5
    eteam = request.form.get('eteam')
    PT = Pointstable.query.filter_by(team_name=eteam).first()
    PT.qed = "E"
    db.session.commit()
    flash('Updated Elimination status for {} successfully'.format(eteam), category='success')
    return redirect(url_for('main.update', key=key))


@main.route('/admin/llm-usage')
@login_required
def llm_usage():
    period = request.args.get('period', '30d')
    if period not in ('7d', '30d', '90d', 'all'):
        period = '30d'
    return render_template('llm_usage.html', usage=dashboard_data(period))


@main.route('/admin/llm-usage/exchange-rate')
@login_required
def llm_usage_exchange_rate():
    try:
        rate = usd_inr_rate()
    except (RatesNotAvailableError, requests.RequestException, ValueError):
        current_app.logger.exception("Failed to fetch the USD/INR exchange rate.")
        return jsonify({"error": "The current USD/INR exchange rate is unavailable."}), 502
    return jsonify({"base": "USD", "quote": "INR", "rate": str(rate)})
