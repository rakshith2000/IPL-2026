(() => {
  'use strict';

  const MOBILE = window.matchMedia('(max-width: 600px)').matches;
  const CARD_W = MOBILE ? 280 : 220;
  const CHAMPION_W = 210;
  const SLOT_H = MOBILE ? 66 : 48;
  const SLOT_GAP = 8;
  const MATCH_H = SLOT_H * 2 + SLOT_GAP;
  const BAR_GAP = 18;
  const BADGE_OFFSET = 24;
  const COL = CARD_W + 110;
  const STAGE_W = COL * 3 + CHAMPION_W;
  const STAGE_H = MOBILE ? 390 : 350;

  const matches = {
    qualifier1: { label: 'Qualifier 1', x: 0, y: 0 },
    eliminator: { label: 'Eliminator', x: 0, y: MOBILE ? 220 : 210 },
    qualifier2: { label: 'Qualifier 2', x: COL, y: MOBILE ? 110 : 105 },
    final: { label: 'Final', x: COL * 2, y: MOBILE ? 110 : 105 },
  };
  const routes = [
    { from: 'qualifier1', kind: 'W', to: 'final', toSlot: 0, dy: -16, bend: 18 },
    { from: 'qualifier1', kind: 'L', to: 'qualifier2', toSlot: 0, dy: 16, bend: 18 },
    { from: 'eliminator', kind: 'W', to: 'qualifier2', toSlot: 1, dy: 0, bend: 18 },
    { from: 'qualifier2', kind: 'W', to: 'final', toSlot: 1, dy: 0, bend: 18 },
    { from: 'final', kind: 'W', to: 'champion', dy: 0, bend: 0 },
  ];

  const wrap = document.getElementById('iplBracketWrap');
  const sizer = document.getElementById('iplBracketSizer');
  const stage = document.getElementById('iplBracketStage');
  if (!wrap || !sizer || !stage) return;
  const shell = wrap.parentElement;

  const updateScrollHints = () => {
    const maxScroll = wrap.scrollWidth - wrap.clientWidth;
    shell.classList.toggle('can-scroll-left', wrap.scrollLeft > 4);
    shell.classList.toggle('can-scroll-right', maxScroll - wrap.scrollLeft > 4);
  };

  stage.style.width = `${STAGE_W}px`;
  stage.style.height = `${STAGE_H}px`;

  const svgNS = 'http://www.w3.org/2000/svg';
  const svg = document.createElementNS(svgNS, 'svg');
  svg.setAttribute('class', 'ipl-bracket-lines');
  svg.setAttribute('width', String(STAGE_W));
  svg.setAttribute('height', String(STAGE_H));
  svg.setAttribute('aria-hidden', 'true');
  stage.prepend(svg);

  const addPath = (d, className = '') => {
    const path = document.createElementNS(svgNS, 'path');
    path.setAttribute('d', d);
    if (className) path.setAttribute('class', className);
    svg.append(path);
  };

  Object.entries(matches).forEach(([id, match]) => {
    const el = stage.querySelector(`[data-match="${id}"]`);
    el.style.left = `${match.x}px`;
    el.style.top = `${match.y}px`;
  });

  const slotCenterY = (id, index) =>
    matches[id].y + index * (SLOT_H + SLOT_GAP) + SLOT_H / 2;
  const champion = stage.querySelector('.ipl-bracket-champion');
  champion.style.left = `${COL * 3}px`;
  champion.style.top = `${matches.final.y + MATCH_H / 2 - champion.offsetHeight / 2}px`;

  const getOutcome = (id, kind) => {
    const el = stage.querySelector(`[data-match="${id}"]`);
    const winner = el.dataset.winner;
    if (!winner) return null;
    const slots = [...el.querySelectorAll('.ipl-bracket-slot')];
    const winnerIndex = slots.findIndex((slot) => slot.dataset.team === winner);
    if (winnerIndex < 0) return null;
    return kind === 'W'
      ? { team: winner, index: winnerIndex }
      : { team: slots[1 - winnerIndex].dataset.team, index: 1 - winnerIndex };
  };

  const exits = new Set(routes.map((route) => route.from));
  exits.forEach((id) => {
    const match = matches[id];
    const el = stage.querySelector(`[data-match="${id}"]`);
    const right = match.x + CARD_W;
    const branch = right + BAR_GAP;
    const centerY = match.y + MATCH_H / 2;
    const y0 = slotCenterY(id, 0);
    const y1 = slotCenterY(id, 1);
    const winner = el.dataset.winner;
    const slots = [...el.querySelectorAll('.ipl-bracket-slot')];
    const winnerIndex = slots.findIndex((slot) => slot.dataset.team === winner);

    if (winner && winnerIndex >= 0) {
      [winnerIndex, 1 - winnerIndex].forEach((index) => {
        const outcome = index === winnerIndex ? 'is-win' : 'is-loss';
        addPath(`M${right} ${slotCenterY(id, index)} H${branch} V${centerY}`, outcome);
      });
    } else {
      addPath(`M${right} ${y0} H${branch} V${y1} H${right}`);
    }
  });

  routes.forEach((route) => {
    const match = matches[route.from];
    const outcome = getOutcome(route.from, route.kind);
    const sourceCenter = match.y + MATCH_H / 2;
    const branchOffset = route.from === 'qualifier1' && outcome
      ? (outcome.index === 0 ? -16 : 16)
      : route.dy;
    const startY = sourceCenter + branchOffset;
    const startX = match.x + CARD_W + BAR_GAP;
    let endX;
    let endY;

    if (route.to === 'champion') {
      endX = COL * 3;
      endY = champion.offsetTop + champion.offsetHeight / 2;
    } else {
      const target = matches[route.to];
      const targetEl = stage.querySelector(`[data-match="${route.to}"]`);
      const targetSlots = [...targetEl.querySelectorAll('.ipl-bracket-slot')];
      const slotIndex = outcome
        ? targetSlots.findIndex((slot) => slot.dataset.team === outcome.team)
        : -1;
      const resolvedIndex = slotIndex >= 0 ? slotIndex : route.toSlot;
      endX = target.x;
      endY = slotCenterY(route.to, resolvedIndex);
    }

    const midX = endX - route.bend;
    const d = startY === endY
      ? `M${startX} ${startY} H${endX}`
      : `M${startX} ${startY} H${midX} V${endY} H${endX}`;
    const className = outcome
      ? route.kind === 'W' ? 'is-win' : 'is-loss'
      : '';
    addPath(d, className);

    const badge = document.createElement('span');
    badge.className = `ipl-bracket-badge is-${route.kind.toLowerCase()}${outcome ? ' is-active' : ''}`;
    badge.style.left = `${startX + BADGE_OFFSET}px`;
    badge.style.top = `${startY}px`;
    badge.textContent = route.kind;
    badge.setAttribute('aria-hidden', 'true');
    stage.append(badge);
  });

  const fit = () => {
    const minScale = parseFloat(getComputedStyle(wrap).getPropertyValue('--ipl-bracket-mobile-scale')) || 0.72;
    const scale = Math.min(1, Math.max(MOBILE ? minScale : 0.6, wrap.clientWidth / STAGE_W));
    stage.style.transform = `scale(${scale})`;
    sizer.style.width = `${STAGE_W * scale}px`;
    sizer.style.height = `${STAGE_H * scale}px`;
    updateScrollHints();
  };

  wrap.addEventListener('scroll', updateScrollHints, { passive: true });
  window.addEventListener('resize', fit);
  window.addEventListener('load', updateScrollHints);
  fit();
})();
