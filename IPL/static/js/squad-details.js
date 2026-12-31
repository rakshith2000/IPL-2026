/* ==========================================================================
   IPL 2026 · Player profile — season-by-season stats
   Builds one pane per discipline from `statsData` (set by squad_details.html,
   shaped by the player-stats service): a season trend chart, then the same
   numbers as a table on desktop and as a key/value card on phones.

   The season chips in the filter row scope everything below them — both
   disciplines re-render against the same choice.
   ========================================================================== */

(function () {
  'use strict';

  /* Column order for each discipline. `k` is the feed's key, `l` the header,
     `t` the long form for the header tooltip, and `kv` marks the handful that
     are worth a cell on the phone card. */
  var BATTING = [
    { k: 'matches',     l: 'Mat',  t: 'Matches',          kv: 1 },
    { k: 'notOuts',     l: 'NO',   t: 'Not outs' },
    { k: 'runs',        l: 'Runs', t: 'Runs scored',      kv: 1 },
    { k: 'highScore',   l: 'HS',   t: 'Highest score',    kv: 1 },
    { k: 'average',     l: 'Avg',  t: 'Batting average',  kv: 1 },
    { k: 'ballsFaced',  l: 'BF',   t: 'Balls faced' },
    { k: 'strikeRate',  l: 'SR',   t: 'Strike rate',      kv: 1 },
    { k: 'hundreds',    l: '100s', t: 'Hundreds',         kv: 1 },
    { k: 'fifties',     l: '50s',  t: 'Fifties',          kv: 1 },
    { k: 'fours',       l: '4s',   t: 'Fours' },
    { k: 'sixes',       l: '6s',   t: 'Sixes' },
    { k: 'catches',     l: 'Ct',   t: 'Catches' },
    { k: 'stumpings',   l: 'St',   t: 'Stumpings' }
  ];

  var BOWLING = [
    { k: 'matches',      l: 'Mat',   t: 'Matches',                  kv: 1 },
    { k: 'balls',        l: 'Balls', t: 'Balls bowled',             kv: 1 },
    { k: 'runs',         l: 'Runs',  t: 'Runs conceded' },
    { k: 'wickets',      l: 'Wkts',  t: 'Wickets',                  kv: 1 },
    { k: 'bestBowling',  l: 'BBM',   t: 'Best bowling in a match',  kv: 1 },
    { k: 'average',      l: 'Avg',   t: 'Bowling average',          kv: 1 },
    { k: 'economy',      l: 'Econ',  t: 'Economy rate',             kv: 1 },
    { k: 'strikeRate',   l: 'SR',    t: 'Bowling strike rate',      kv: 1 },
    { k: 'fourWickets',  l: '4w',    t: 'Four-wicket hauls' },
    { k: 'fiveWickets',  l: '5w',    t: 'Five-wicket hauls' }
  ];

  /* Each discipline plots the one measure it is actually judged on. Two
     measures of different scale never share an axis — they get a pane each. */
  var PANES = [
    { key: 'batting', title: 'Batting &amp; Fielding', cols: BATTING, plot: 'runs', unit: 'runs' },
    { key: 'bowling', title: 'Bowling', cols: BOWLING, plot: 'wickets', unit: 'wickets' }
  ];

  var TEAM_ABV = {
    'Chennai Super Kings': 'CSK', 'Delhi Capitals': 'DC', 'Gujarat Titans': 'GT',
    'Kolkata Knight Riders': 'KKR', 'Lucknow Super Giants': 'LSG',
    'Mumbai Indians': 'MI', 'Punjab Kings': 'PBKS', 'Rajasthan Royals': 'RR',
    'Royal Challengers Bengaluru': 'RCB', 'Sunrisers Hyderabad': 'SRH'
  };

  var stats = typeof statsData !== 'undefined' ? statsData : null;
  var ctl = document.getElementById('pdCtl');
  var chips = document.getElementById('pdSeasons');
  var panes = document.getElementById('pdPanes');
  if (!panes) return;

  function esc(s) {
    return String(s == null ? '' : s).replace(/[&<>"']/g, function (c) {
      return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c];
    });
  }

  var tables = stats && stats.careerTables || {};

  function rowsFor(category) {
    var table = tables[category];
    return table && Array.isArray(table.rows) ? table.rows : [];
  }

  function careerRow(category) {
    var table = tables[category];
    return table && table.career || null;
  }

  function seasonRow(category, season) {
    var rows = rowsFor(category);
    for (var i = 0; i < rows.length; i++) {
      if (String(rows[i].season) === String(season)) return rows[i];
    }
    return null;
  }

  /* The API sends '' for "does not apply" and '-' for "no value yet". */
  function val(row, key) {
    var v = row && row[key];
    v = v == null ? '' : String(v).trim();
    return v === '' ? '—' : v;
  }

  /* Leading digits only: "4/27" plots as 4, "12.40" as 12.4, "79*" as 79. */
  function num(row, key) {
    if (!row) return 0;
    var m = String(row[key] == null ? '' : row[key]).match(/-?\d+(\.\d+)?/);
    return m ? parseFloat(m[0]) : 0;
  }

  /* Seasons are shared by both panes and retain the API's newest-first order. */
  function seasonsWith(category) {
    return rowsFor(category).map(function (row) { return String(row.season); });
  }

  function anySeasons() {
    if (!stats) return [];
    var seasons = Array.isArray(stats.years) ? stats.years.map(String) : [];
    if (!seasons.length) {
      seasons = rowsFor('batting').concat(rowsFor('bowling')).map(function (row) {
        return String(row.season);
      });
    }
    return seasons.filter(function (season, index) {
      return seasons.indexOf(season) === index &&
        (seasonRow('batting', season) || seasonRow('bowling', season));
    });
  }

  function teamTag(row) {
    var team = row && row.team;
    var full = team && (team.abbreviation || team.name);
    if (!full) return '';
    return '<span class="pd-team">' + esc(TEAM_ABV[full] || full) + '</span>';
  }

  function teamLogoItem(team, className) {
    var abbreviation = team && team.abbreviation;
    if (!abbreviation) return '';
    var name = team.name || abbreviation;
    var logo = '/static/images/squad_logos/' + encodeURIComponent(abbreviation) + '.png';
    return '<span class="' + className + '" title="' + esc(name) + '">' +
             '<img src="' + esc(logo) + '" alt="" loading="lazy" ' +
               'onerror="this.onerror=null;this.src=\'/static/images/squad_logos/TBA.png\';">' +
             '<b>' + esc(abbreviation) + '</b>' +
           '</span>';
  }

  function teamCell(selected) {
    if (selected === 'Overall') return '';
    var teams = [seasonRow('batting', selected), seasonRow('bowling', selected)]
      .map(function (row) { return row && row.team; })
      .filter(function (team, index, list) {
        return team && list.findIndex(function (item) {
          return item && item.abbreviation === team.abbreviation;
        }) === index;
      });
    var items = teams.map(function (team) {
      return teamLogoItem(team, 'pd-kv__team-item');
    }).join('');
    return '<div class="pd-kv__cell pd-kv__team-cell">' +
             '<span class="pd-kv__team-label">' +
               'Team' +
             '</span>' +
             '<div class="pd-kv__team-list">' + (items || '<span>—</span>') + '</div>' +
           '</div>';
  }

  /* ------------------------------------------------------------ the chart */

  /* A single series of discrete seasons: one hue for every column, the
     selected season in the team accent and the rest in the de-emphasis gray.
     Values are direct-labelled only on the selected season and the career
     best — the axis, the tooltip and the table carry the others. */
  function chart(pane, years, selected) {
    if (years.length < 2) return '';     /* one column is a stat, not a chart */

    var vals = years.map(function (y) { return num(seasonRow(pane.key, y), pane.plot); });
    var peak = Math.max.apply(null, vals);
    if (peak <= 0) return '';
    var best = vals.indexOf(peak);

    /* oldest season on the left, so the chart reads left to right in time */
    var order = years.map(function (y, i) { return i; }).reverse();

    /* On the career view no season is "the other ones", so every column wears
       the accent. Pick a season and the emphasis form kicks in: that one keeps
       the accent, the rest drop to the de-emphasis gray. */
    var all = selected === 'Overall';

    var cols = order.map(function (i) {
      var y = years[i];
      var v = vals[i];
      var on = all || y === selected;
      var show = i === best || (!all && y === selected);
      return '<div class="pd-col" data-on="' + (on ? 1 : 0) + '" tabindex="0" ' +
               'role="img" aria-label="' + esc(y + ': ' + v + ' ' + pane.unit) + '">' +
               '<span class="pd-col__tip">' + esc(y) + ' · <b>' + esc(v) + '</b> ' + esc(pane.unit) + '</span>' +
               (show ? '<span class="pd-col__val">' + esc(v) + '</span>' : '') +
               '<span class="pd-col__fill" style="height:' + Math.max(2, Math.round(v / peak * 100)) + '%"></span>' +
             '</div>';
    }).join('');

    var axis = order.map(function (i) {
      return '<span data-on="' + (all || years[i] === selected ? 1 : 0) + '">' +
             esc(years[i]) + '</span>';
    }).join('');

    return '<div class="pd-viz">' +
             '<p class="pd-viz__cap">' + esc(pane.unit.charAt(0).toUpperCase() + pane.unit.slice(1)) +
               ' per season &middot; best <b>' + esc(peak) + '</b> in ' + esc(years[best]) + '</p>' +
             /* plot and axis share one scroller so a label cannot drift off
                the column it names */
             '<div class="pd-viz__scroll pd-fade">' +
               '<div class="pd-plot">' + cols + '</div>' +
               '<div class="pd-axis">' + axis + '</div>' +
             '</div>' +
           '</div>';
  }

  /* ------------------------------------------------------------ the table */

  function table(pane, years, selected) {
    var head = pane.cols.map(function (c) {
      return '<th scope="col"><abbr title="' + esc(c.t) + '">' + esc(c.l) + '</abbr></th>';
    }).join('');

    function row(y, cls) {
      var data = y === 'Overall' ? careerRow(pane.key) : seasonRow(pane.key, y);
      if (!data) return '';
      var cells = pane.cols.map(function (c) { return '<td>' + esc(val(data, c.k)) + '</td>'; }).join('');
      return '<tr class="' + cls + '"><td><span class="pd-year">' +
             esc(y === 'Overall' ? 'Career' : y) + '</span>' + teamTag(data) + '</td>' + cells + '</tr>';
    }

    var body = row('Overall', 'is-career') +
      years.map(function (y) { return row(y, y === selected ? 'is-on' : ''); }).join('');

    return '<div class="pd-scroll"><table class="pd-table">' +
             '<thead><tr><th scope="col">Season</th>' + head + '</tr></thead>' +
             '<tbody>' + body + '</tbody>' +
           '</table></div>';
  }

  /* The phone view of the same numbers — not a tooltip-only shortcut, the
     values are all here too. */
  function kv(pane, selected) {
    var data = selected === 'Overall'
      ? careerRow(pane.key)
      : seasonRow(pane.key, selected);
    var team = teamCell(selected);
    if (!data) {
      return '<div class="pd-kv"><div class="pd-kv__grid">' + team +
             '<div class="pd-kv__cell"><b>—</b><span>Did not ' +
             (pane.key === 'bowling' ? 'bowl' : 'bat') +
             ' in ' + esc(selected) + '</span></div></div></div>';
    }
    var cells = pane.cols.filter(function (c) { return c.kv; }).map(function (c) {
      return '<div class="pd-kv__cell"><b>' + esc(val(data, c.k)) + '</b><span>' + esc(c.t) + '</span></div>';
    }).join('');
    return '<div class="pd-kv"><div class="pd-kv__grid">' + team + cells + '</div></div>';
  }

  /* --------------------------------------------------------------- render */

  function render(selected) {
    var html = '';

    PANES.forEach(function (pane) {
      var years = seasonsWith(pane.key);
      var career = careerRow(pane.key);
      if (!years.length && !career) return;
      if (pane.key === 'bowling' && num(career, 'balls') <= 0) return;

      var sub = years.length
        ? '<span class="pd-pane__sub"><b>' + years.length + '</b> season' +
          (years.length === 1 ? '' : 's') + '</span>'
        : '<span class="pd-pane__sub">Career total only</span>';

      html += '<section class="pd-pane">' +
                '<div class="pd-pane__head">' +
                  '<h3 class="pd-pane__title">' + pane.title + '</h3>' + sub +
                '</div>' +
                chart(pane, years, selected) +
                table(pane, years, selected) +
                kv(pane, selected) +
              '</section>';
    });

    panes.innerHTML = html || empty();
    reveal();                 /* position first, then read the edges off it */
    watchFades(panes);
  }

  /* ----------------------------------------------------------- edge fades */

  /* Which side still has content out of view. 'end' means there is more to the
     right, 'start' more to the left, 'none' that it all fits — so the fade is
     never showing where the content has actually ended. */
  var faders = [];

  function markEdges(box) {
    var max = box.scrollWidth - box.clientWidth;
    if (max <= 1) { box.setAttribute('data-fade', 'none'); return; }
    var atStart = box.scrollLeft <= 1;
    var atEnd = box.scrollLeft >= max - 1;
    box.setAttribute('data-fade', atStart ? 'end' : atEnd ? 'start' : 'both');
  }

  function watchFades(root) {
    faders = faders.filter(function (b) { return b.isConnected; });
    Array.prototype.forEach.call(root.querySelectorAll('.pd-fade'), function (box) {
      if (faders.indexOf(box) < 0) {
        faders.push(box);
        box.addEventListener('scroll', function () { markEdges(box); }, { passive: true });
      }
      markEdges(box);
    });
  }

  function refreshFades() { faders.forEach(function (b) { markEdges(b); }); }

  /* The panes can change width without the window doing so — a scrollbar
     appearing, or the chips row rewrapping — so observe the boxes too. */
  if (window.ResizeObserver) {
    var ro = new ResizeObserver(refreshFades);
    ro.observe(panes);
    if (ctl) ro.observe(ctl);
  }
  window.addEventListener('resize', refreshFades, { passive: true });

  /* Park each chart's scroll where the reader needs it: on the season they
     picked, or on the most recent ones when they are looking at the career.
     Set scrollLeft rather than scrollIntoView(), which would also drag the
     page up or down to reach the chart. */
  function reveal() {
    Array.prototype.forEach.call(panes.querySelectorAll('.pd-viz__scroll'), function (box) {
      var plot = box.querySelector('.pd-plot');
      /* the plot's own laid-out width, not box.scrollWidth: the latter counts
         absolutely positioned tooltips, which are not content to scroll to */
      if (!plot || plot.getBoundingClientRect().width <= box.clientWidth + 1) return;
      var cols = box.querySelectorAll('.pd-col');
      var on = box.querySelectorAll('.pd-col[data-on="1"]');
      if (on.length === cols.length) {        /* career view: newest is at the right */
        box.scrollLeft = box.scrollWidth;
      } else if (on.length) {
        box.scrollLeft = Math.max(0, on[0].offsetLeft - (box.clientWidth - on[0].offsetWidth) / 2);
      }
    });
  }

  /* A capped player with no figures means the feed came back empty, which is a
     different thing from never having played — and the bio above already shows
     their debut season, so the two must not contradict each other. */
  function empty() {
    var capped = panes.dataset.capped === '1';
    return '<div class="pd-empty">' +
             '<span class="material-icons-round">query_stats</span>' +
             '<span class="pd-empty__title">' +
               (capped ? 'Figures unavailable' : 'No IPL record yet') + '</span>' +
             '<span class="pd-empty__text">' +
               (capped
                 ? 'This player&rsquo;s season-by-season record could not be loaded just now. ' +
                   'Try again shortly.'
                 : 'This player is yet to appear in an IPL match. Batting and bowling ' +
                   'figures will show here from their first game.') +
             '</span>' +
           '</div>';
  }

  function pick(season) {
    Array.prototype.forEach.call(chips.querySelectorAll('.pd-chip'), function (b) {
      b.setAttribute('aria-selected', String(b.dataset.season === season));
    });
    render(season);
  }

  /* ----------------------------------------------------------------- init */

  var years = anySeasons();
  var battingCareer = careerRow('batting');
  var bowlingCareer = careerRow('bowling');
  var hasCareer = num(battingCareer, 'matches') > 0 || num(bowlingCareer, 'matches') > 0;

  if (!years.length && !hasCareer) {
    panes.innerHTML = empty();
    return;
  }

  if (years.length) {
    var list = ['Overall'].concat(years);
    chips.innerHTML = list.map(function (y) {
      return '<button type="button" class="pd-chip" role="tab" data-season="' + esc(y) + '" ' +
             'aria-selected="' + (y === 'Overall') + '">' +
             esc(y === 'Overall' ? 'Career' : y) + '</button>';
    }).join('');
    ctl.hidden = false;
    watchFades(ctl);          /* only measurable once ctl is no longer hidden */

    chips.addEventListener('click', function (e) {
      var btn = e.target.closest('.pd-chip');
      if (btn) pick(btn.dataset.season);
    });

    /* left/right walk the chips, the way a tablist is expected to behave */
    chips.addEventListener('keydown', function (e) {
      if (e.key !== 'ArrowRight' && e.key !== 'ArrowLeft') return;
      var all = Array.prototype.slice.call(chips.querySelectorAll('.pd-chip'));
      var at = all.indexOf(document.activeElement);
      if (at < 0) return;
      e.preventDefault();
      var next = all[(at + (e.key === 'ArrowRight' ? 1 : all.length - 1)) % all.length];
      next.focus();
      pick(next.dataset.season);
    });
  }

  render('Overall');
}());
