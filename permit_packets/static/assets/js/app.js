/* The core flow: job type, property, details, review, submit. Job types plug in through
   window.PermitJobTypes (see job-types/). Everything type-specific comes from /api/job-types
   and from each packet response, so this file knows nothing about any one permit. */
(() => {
  const $ = (selector) => document.querySelector(selector);
  const $$ = (selector) => [...document.querySelectorAll(selector)];
  /* esc, api, attachSuggest and track come from site.js (loaded first on every page). */
  const { esc, api, attachSuggest, track } = window.PP;

  const TICK_MS = matchMedia('(prefers-reduced-motion: reduce)').matches ? 0 : 320;
  /* The address used by "Try with a sample address". */
  // The sample job: the same El Cajon address the sample sheets on the homepage were generated from (tools/make_sample.py).
  const SAMPLE = { address: '453 Brockton St, El Cajon, CA 92020', jurisdiction_key: 'el-cajon-ca', label: 'El Cajon, CA', owner: 'Sample Homeowner', location: 'detached_garage' };
  const TYPE_COPY = {
    ev_charger: ['EV Charger', 'A Level 2 home charger circuit'],
    service_upgrade: ['200A Service Upgrade', 'A new or larger main panel and service'],
    subpanel: ['Subpanel', 'A feeder and a new subpanel'],
    appliance_circuit: ['Hot Tub / 240V Circuit', 'Spa, sauna, heat pump or mini-split'],
    generator: ['Generator / Interlock', 'Standby transfer switch or panel interlock'],
    solar_storage: ['Solar PV & Battery', 'Grid-tied solar + ESS with 120% busbar calc'],
  };
  const ICON_ATTRS = 'viewBox="0 0 28 28" width="28" height="28" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"';
  const ICONS = {
    ev: `<svg ${ICON_ATTRS}><rect x="4" y="3" width="12" height="22" rx="2"/><path d="M11 8l-3 5h4l-3 5"/><path d="M16 13h4a3 3 0 0 1 3 3v5"/><rect x="20" y="21" width="6" height="4" rx="1"/></svg>`,
    panel: `<svg ${ICON_ATTRS}><rect x="5" y="3" width="18" height="22" rx="2"/><path d="M9 8h4M15 8h4M9 13h4M15 13h4M9 18h4M15 18h4"/></svg>`,
    subpanel: `<svg ${ICON_ATTRS}><rect x="3" y="3" width="13" height="16" rx="2"/><path d="M6 8h2M11 8h2M6 12h2M11 12h2"/><path d="M16 14h3v4"/><rect x="17" y="18" width="8" height="8" rx="1.5"/></svg>`,
    circuit: `<svg ${ICON_ATTRS}><path d="M10 3v6M18 3v6"/><path d="M7 9h14v4a7 7 0 0 1-14 0z"/><path d="M14 20v3a3 3 0 0 0 3 3h5"/></svg>`,
    generator: `<svg ${ICON_ATTRS}><rect x="3" y="6" width="22" height="16" rx="2.5"/><path d="M14 10l-3 4h4l-3 4"/><path d="M7 6V4M21 6V4"/></svg>`,
    solar: `<svg ${ICON_ATTRS}><circle cx="14" cy="14" r="4.5"/><path d="M14 3v3M14 22v3M3 14h3M22 14h3M6.2 6.2l2.1 2.1M19.7 19.7l2.1 2.1M19.7 8.3l2.1-2.1M6.2 21.8l2.1-2.1"/></svg>`,
  };
  const FALLBACK_ICON = `<svg ${ICON_ATTRS}><rect x="5" y="5" width="18" height="18" rx="2"/></svg>`;

  const form = $('#job');
  let jobTypes = [];
  let current = null;
  let property = null;
  let aerial = null;
  let aerialCredit = null;
  let marks = { points: {}, bends: [] };
  let tool = null;
  let picking = false;
  let packetUrl = null;
  let lastJob = null;
  let lastResult = null;
  let lastType = null;
  let lastWasSample = false;

  const emptyMarks = () => ({ points: {}, bends: [] });
  const emptyStudio = () => ({ overlays: [], dimensions: [], annotations: [], draftPoly: [], dimStart: null });
  let cadStudio = emptyStudio();
  const modules = () => window.PermitJobTypes.modules;
  const typeModule = () => (current && modules()[current.key]) || {};
  const hasMarks = () => marks.bends.length > 0 || Object.keys(marks.points).length > 0;

  /* ---- Steps ---- */
  function show(step, scroll = true) {
    $$('[data-panel]').forEach((panel) => { panel.hidden = panel.dataset.panel !== String(step); });
    const now = step === 'building' ? 3 : step;
    $$('ol.steps li').forEach((item) => {
      const number = Number(item.dataset.step);
      item.classList.toggle('done', number < now);
      item.classList.toggle('now', number === now);
    });
    if (scroll) $('#steps').scrollIntoView({ behavior: TICK_MS ? 'smooth' : 'auto', block: 'start' });
  }

  /* ---- The selected job type ---- */
  function markerKeys() { return current.markers.map((marker) => marker.key); }
  function firstTool() { return current.markers[0]?.key ?? 'bend'; }

  function renderTools() {
    const bend = '<button type="button" class="tool" data-tool="bend"><span class="dot" style="background:#566572">+</span>Add a bend in the route<span class="state" id="state-bend"></span></button>';
    const cadTools = [
      ['structure', '#0f766e', 'S', 'Draft structure (click vertices)'],
      ['paving', '#475569', 'V', 'Draft paving / pad'],
      ['parking', '#1d4ed8', 'K', 'Draft parking / stall area'],
      ['setback', '#b45309', 'B', 'Draft setback line / zone'],
      ['fence', '#64748b', 'F', 'Draft fence / barrier line'],
      ['dimension', '#0f172a', 'D', 'Measure dimension (2 taps)'],
      ['annotation', '#334155', 'T', 'Add text callout'],
    ].map(([k, col, ltr, lbl]) =>
      `<button type="button" class="tool" data-tool="${k}"><span class="dot" style="background:${col}">${ltr}</span>${lbl}<span class="state" id="state-${k}"></span></button>`
    ).join('');
    const extras = `<details class="cad-extras"><summary>Site plan extras <span class="extras-count" id="extras-count"></span></summary><div class="tools cad-extras-list">${cadTools}</div></details>`;
    $('#tools').innerHTML = current.markers.map((marker) =>
      `<button type="button" class="tool" data-tool="${esc(marker.key)}"><span class="dot" style="background:${esc(marker.color)}">${esc(marker.letter)}</span>${esc(marker.prompt)}<span class="state" id="state-${esc(marker.key)}"></span></button>`).join('') + bend + extras;
    const names = current.markers.map((marker) => `the ${marker.key}`).join(', ');
    $('#overlay').setAttribute('aria-label', `Plan of the property. Tap to place ${names} and any bends.`);
    $('#tb-route-block').hidden = !current.route_between;
  }

  /* Shows the form sections that belong to this type, and keeps hidden fields out of the payload. */
  function applyType() {
    $$('[data-job-type]').forEach((element) => { element.hidden = element.dataset.jobType !== current.key; });
    $$('[data-uses]').forEach((element) => { element.hidden = !current[`uses_${element.dataset.uses}`]; });
    $$('[data-hide-for]').forEach((element) => { element.hidden = element.dataset.hideFor === current.key; });
    [...form.elements].forEach((field) => { field.disabled = Boolean(field.closest('[data-job-type][hidden], [data-uses][hidden], [data-hide-for][hidden]')); });
    renderTools();
    renderPhotos();
    tool = firstTool();
    if (property) drawPlan();
  }

  /* Who may file in this city, from the city's own values; a no-plan Simple Permit note for the picked job. */
  function applyFiling() {
    const box = $('#filing-note');
    if (!box) return;
    const j = property && property.jurisdiction;
    box.hidden = !j;
    if (!j) return;
    $('#filing-line').textContent = j.filing_line;
    const plan = current && j.no_plan && j.no_plan[current.key];
    const line = $('#no-plan-line');
    line.hidden = !plan;
    line.textContent = '';
    if (plan) {
      const link = document.createElement('a');
      link.href = plan.url; link.rel = 'noopener'; link.textContent = 'Simple Permit';
      line.append(plan.before, link, plan.after);
    }
    applyRole();
    applyTier();
  }

  function chooseType(key) {
    const next = jobTypes.find((type) => type.key === key);
    if (!next) return;
    const changed = current && current.key !== next.key;
    current = next;
    applyType();
    if (changed && hasMarks()) {
      marks = emptyMarks();
      tool = firstTool();
      if (property) drawPlan();
    }
    if (property) applyFiling();
    $$('.type-card').forEach((card) => {
      const selected = card.dataset.type === key;
      card.setAttribute('aria-checked', String(selected));
      card.tabIndex = selected ? 0 : -1;
    });
  }

  function renderTypeCards() {
    $('#type-list').innerHTML = jobTypes.map((type, index) =>
      {
      const [title, blurb] = TYPE_COPY[type.key] || [type.label, type.blurb];
      return `<button type="button" class="type-card" role="radio" aria-checked="false" tabindex="${index === 0 ? 0 : -1}" data-type="${esc(type.key)}">${ICONS[type.icon] || FALLBACK_ICON}<span class="type-title">${esc(title)}</span><span class="type-blurb">${esc(blurb)}</span></button>`;
    }).join('');
  }
  $('#type-list').addEventListener('click', (event) => {
    const card = event.target.closest('.type-card');
    if (card) chooseType(card.dataset.type);
  });
  $('#type-list').addEventListener('keydown', (event) => {
    const cards = $$('.type-card');
    const index = cards.indexOf(document.activeElement);
    if (index < 0) return;
    const step = { ArrowRight: 1, ArrowDown: 1, ArrowLeft: -1, ArrowUp: -1 }[event.key];
    if (!step) return;
    event.preventDefault();
    const next = cards[(index + step + cards.length) % cards.length];
    chooseType(next.dataset.type);
    next.focus();
  });

  /* ---- The plan: outlines, lot line and the marked route, in 0-1000 plan units ---- */
  function poly(points, attrs) {
    return `<polygon points="${points.map((p) => p.join(',')).join(' ')}" ${attrs}/>`;
  }
  function routePoints() {
    const between = current.route_between;
    if (!between) return [];
    const [start, end] = between.map((key) => marks.points[key]);
    return start && end ? [start, ...marks.bends, end] : [];
  }
  function measuredFt() {
    const points = routePoints();
    if (!property || !points.length) return null;
    let units = 0;
    for (let i = 1; i < points.length; i += 1) units += Math.hypot(points[i][0] - points[i - 1][0], points[i][1] - points[i - 1][1]);
    return Math.round(units * property.view.feet_per_unit);
  }
  /* Exact SVG units per CSS screen pixel under preserveAspectRatio="xMidYMid slice" */
  function svgUnitPerPx() {
    const el = $('#overlay');
    if (el) {
      const ctm = el.getScreenCTM && el.getScreenCTM();
      if (ctm && ctm.a > 0) return 1 / ctm.a;
      const box = el.getBoundingClientRect();
      const span = Math.max(box.width, box.height);
      if (span > 0) return 1000 / span;
    }
    return 1;
  }
  function px(n) {
    return Number((n * svgUnitPerPx()).toFixed(2));
  }

  function marker(point, fill, text) {
    const r = px(13);
    const sw = px(2.25);
    const fs = px(text.length > 1 ? 10.5 : 12);
    return `<g transform="translate(${point[0]} ${point[1]})"><circle r="${r}" fill="${fill}" stroke="#fff" stroke-width="${sw}"/><text text-anchor="middle" dominant-baseline="central" font-size="${fs}" font-weight="700" fill="#fff" font-family="IBM Plex Sans, sans-serif">${esc(text)}</text></g>`;
  }
  function overlaysSvg() {
    const sw = px(2);
    const fs = px(11.5);
    const halo = px(2.5);
    const styleMap = {
      proposed_structure: { stroke: '#0f766e', fill: 'rgba(153,246,228,0.34)', dash: '' },
      paving: { stroke: '#475569', fill: 'rgba(203,213,225,0.28)', dash: '' },
      parking: { stroke: '#1d4ed8', fill: 'rgba(219,234,254,0.32)', dash: '' },
      setback: { stroke: '#b45309', fill: 'none', dash: `${px(8)} ${px(5)}` },
      fence: { stroke: '#64748b', fill: 'none', dash: `${px(7)} ${px(3.5)} ${px(2)} ${px(3.5)}` },
    };
    let out = '';
    for (const ov of cadStudio.overlays) {
      if (!ov.points || ov.points.length < 2) continue;
      const st = styleMap[ov.kind] || { stroke: '#15212c', fill: 'none', dash: '' };
      const pts = ov.points.map((p) => p.join(',')).join(' ');
      if (ov.closed && ov.points.length >= 3 && st.fill !== 'none') {
        out += `<polygon points="${pts}" fill="${st.fill}" stroke="${st.stroke}" stroke-width="${sw}" stroke-dasharray="${st.dash}"/>`;
      } else {
        out += `<polyline points="${pts}" fill="none" stroke="${st.stroke}" stroke-width="${sw}" stroke-dasharray="${st.dash}"/>`;
      }
      if (ov.label && ov.points.length >= 2) {
        const cx = ov.points.reduce((a, b) => a + b[0], 0) / ov.points.length;
        const cy = ov.points.reduce((a, b) => a + b[1], 0) / ov.points.length;
        out += `<text x="${cx}" y="${cy}" text-anchor="middle" dominant-baseline="central" font-size="${fs}" font-weight="700" fill="#fff" stroke="#0f172a" stroke-width="${halo}" paint-order="stroke">${esc(ov.label)}</text>`;
      }
    }
    if (cadStudio.draftPoly.length) {
      out += `<polyline points="${cadStudio.draftPoly.map((p) => p.join(',')).join(' ')}" fill="none" stroke="#0f766e" stroke-width="${sw}" stroke-dasharray="${px(5)} ${px(3.5)}"/>`;
      for (const pt of cadStudio.draftPoly) {
        out += `<circle cx="${pt[0]}" cy="${pt[1]}" r="${px(4)}" fill="#0f766e" stroke="#fff" stroke-width="${px(1.5)}"/>`;
      }
    }
    for (const d of cadStudio.dimensions) {
      out += `<line x1="${d.start[0]}" y1="${d.start[1]}" x2="${d.end[0]}" y2="${d.end[1]}" stroke="#0f172a" stroke-width="${sw}"/>`;
      const mx = (d.start[0] + d.end[0]) / 2, my = (d.start[1] + d.end[1]) / 2 - px(8);
      out += `<text x="${mx}" y="${my}" text-anchor="middle" font-size="${fs}" font-weight="700" fill="#fff" stroke="#0f172a" stroke-width="${halo}" paint-order="stroke">${esc(d.label || '')}</text>`;
    }
    for (const a of cadStudio.annotations) {
      out += `<text x="${a.point[0]}" y="${a.point[1]}" text-anchor="middle" dominant-baseline="central" font-size="${fs}" font-weight="700" fill="#fff" stroke="#0f172a" stroke-width="${halo}" paint-order="stroke">${esc(a.text)}</text>`;
    }
    return out;
  }

  function drawPlan() {
    const showAerial = !$('#layer-aerial') || $('#layer-aerial').checked;
    const showLot = !$('#layer-lot') || $('#layer-lot').checked;
    const showBldg = !$('#layer-bldg') || $('#layer-bldg').checked;
    $('#aerial').hidden = !(aerial && showAerial);

    let svg = showBldg ? property.buildings.map((building, index) => {
      const primary = index === property.primary_building;
      if (aerial && showAerial) {
        if (!primary) return '';
        return poly(building, `fill="rgba(59,130,246,.12)" stroke="#2563eb" stroke-width="${px(1.8)}"`);
      }
      return poly(
        building,
        `fill="${primary ? 'rgba(255,255,255,.14)' : 'none'}" stroke="#15212c" stroke-width="${px(primary ? 2.5 : 1.5)}"`
      );
    }).join('') : '';
    if (showLot && property.lot.length) {
      svg += poly(property.lot, `fill="none" stroke="#15212c" stroke-width="${px(4)}"`);
      svg += poly(property.lot, `fill="none" stroke="#ffd84d" stroke-width="${px(2)}" stroke-dasharray="${px(10)} ${px(6)}"`);
    }
    const route = routePoints();
    if (route.length) {
      const line = route.map((p) => p.join(',')).join(' ');
      svg += `<polyline points="${line}" fill="none" stroke="#fff" stroke-width="${px(6.5)}" stroke-linejoin="round" stroke-linecap="round"/>`;
      svg += `<polyline points="${line}" fill="none" stroke="#c8682a" stroke-width="${px(3.5)}" stroke-linejoin="round" stroke-linecap="round"/>`;
    }
    marks.bends.forEach((point) => { svg += `<circle cx="${point[0]}" cy="${point[1]}" r="${px(4.5)}" fill="#fff" stroke="#c8682a" stroke-width="${px(2.2)}"/>`; });
    current.markers.forEach((spot) => {
      if (marks.points[spot.key]) svg += marker(marks.points[spot.key], spot.color, spot.letter);
    });
    svg += overlaysSvg();
    $('#overlay').innerHTML = svg;

    $$('.tool').forEach((button) => button.setAttribute('aria-pressed', String(button.dataset.tool === tool)));
    current.markers.forEach((spot) => { $(`#state-${spot.key}`).textContent = marks.points[spot.key] ? 'Placed' : ''; });
    $('#state-bend').textContent = marks.bends.length ? String(marks.bends.length) : '';
    ['structure', 'paving', 'parking', 'setback', 'fence'].forEach((k) => {
      const kind = k === 'structure' ? 'proposed_structure' : k;
      const cnt = cadStudio.overlays.filter((o) => o.kind === kind).length;
      const el = $(`#state-${k}`);
      if (el) el.textContent = cnt ? String(cnt) : '';
    });
    if ($('#state-dimension')) $('#state-dimension').textContent = cadStudio.dimensions.length ? String(cadStudio.dimensions.length) : '';
    if ($('#state-annotation')) $('#state-annotation').textContent = cadStudio.annotations.length ? String(cadStudio.annotations.length) : '';
    const extrasTotal = cadStudio.overlays.length + cadStudio.dimensions.length + cadStudio.annotations.length;
    if ($('#extras-count')) $('#extras-count').textContent = extrasTotal ? `(${extrasTotal})` : '';
    const feet = measuredFt();
    $('#tb-route').textContent = feet === null ? 'Not marked yet' : `${feet} ft`;
    $('#to-job').disabled = !current.markers.every((spot) => marks.points[spot.key]);
  }

  /* After a marker, the next unplaced one in order, then bends. */
  function nextTool(key) {
    const keys = markerKeys();
    const later = keys.slice(keys.indexOf(key) + 1).find((other) => !marks.points[other]);
    return later || 'bend';
  }

  function svgPlanPoint(svgEl, event) {
    const ctm = svgEl.getScreenCTM && svgEl.getScreenCTM();
    if (ctm) {
      const pt = svgEl.createSVGPoint();
      pt.x = event.clientX;
      pt.y = event.clientY;
      const mapped = pt.matrixTransform(ctm.inverse());
      return [
        Math.max(0, Math.min(1000, Math.round(mapped.x))),
        Math.max(0, Math.min(1000, Math.round(mapped.y))),
      ];
    }
    const box = svgEl.getBoundingClientRect();
    return [
      Math.round((event.clientX - box.left) / box.width * 1000),
      Math.round((event.clientY - box.top) / box.height * 1000),
    ];
  }

  ['#layer-aerial', '#layer-lot', '#layer-bldg'].forEach((sel) => {
    const el = $(sel);
    if (el) el.addEventListener('change', () => { if (property) drawPlan(); });
  });

  window.addEventListener('resize', () => { if (property) drawPlan(); });

  $('#overlay').addEventListener('click', (event) => {
    const point = svgPlanPoint(event.currentTarget, event);
    if (picking) { setPicking(false); changeView({ tap: point }); return; }
    if (tool === 'bend') marks.bends.push(point);
    else if (['structure', 'paving', 'parking', 'setback', 'fence'].includes(tool)) {
      const kind = tool === 'structure' ? 'proposed_structure' : tool;
      const closedKind = kind !== 'fence';
      const firstPt = cadStudio.draftPoly[0];
      if (closedKind && cadStudio.draftPoly.length >= 3 && firstPt && Math.hypot(point[0] - firstPt[0], point[1] - firstPt[1]) < px(14)) {
        const lbl = window.prompt('Label for this shape (optional):', kind.replace('_', ' ').toUpperCase()) ?? '';
        cadStudio.overlays.push({ kind, points: [...cadStudio.draftPoly], label: lbl.trim(), closed: true, impervious: kind !== 'setback' && kind !== 'fence' });
        cadStudio.draftPoly = [];
      } else {
        cadStudio.draftPoly.push(point);
        if (!closedKind && cadStudio.draftPoly.length >= 2) {
          const lbl = window.prompt('Fence / barrier label (optional):', 'FENCE') ?? 'FENCE';
          cadStudio.overlays.push({ kind, points: [...cadStudio.draftPoly], label: lbl.trim(), closed: false, impervious: false });
          cadStudio.draftPoly = [];
        }
      }
    } else if (tool === 'dimension') {
      if (!cadStudio.dimStart) {
        cadStudio.dimStart = point;
      } else {
        const ft = property ? (Math.hypot(point[0] - cadStudio.dimStart[0], point[1] - cadStudio.dimStart[1]) * property.view.feet_per_unit).toFixed(1) : '';
        const lbl = window.prompt('Dimension label:', ft ? `${ft.replace(/\.0$/, '')}'` : '') ?? '';
        cadStudio.dimensions.push({ start: cadStudio.dimStart, end: point, label: lbl.trim(), layer: 'C-ANNO-DIMS' });
        cadStudio.dimStart = null;
      }
    } else if (tool === 'annotation') {
      const txt = (window.prompt('Callout text:', 'PROPOSED CONDUIT') || '').trim();
      if (txt) cadStudio.annotations.push({ point, text: txt, angle: 0 });
    }
    else { marks.points[tool] = point; tool = nextTool(tool); }
    drawPlan();
  });
  $('#tools').addEventListener('click', (event) => {
    const button = event.target.closest('.tool');
    if (!button) return;
    tool = button.dataset.tool;
    drawPlan();
  });
  /* Undo takes back the last bend, then the markers, newest first. */
  $('#undo').addEventListener('click', () => {
    if (cadStudio.draftPoly.length) cadStudio.draftPoly.pop();
    else if (cadStudio.dimStart) cadStudio.dimStart = null;
    else if (cadStudio.annotations.length && tool === 'annotation') cadStudio.annotations.pop();
    else if (cadStudio.dimensions.length && tool === 'dimension') cadStudio.dimensions.pop();
    else if (cadStudio.overlays.length && ['structure', 'paving', 'parking', 'setback', 'fence'].includes(tool)) cadStudio.overlays.pop();
    else if (marks.bends.length) marks.bends.pop();
    else {
      const last = [...current.markers].reverse().find((spot) => marks.points[spot.key]);
      if (last) { delete marks.points[last.key]; tool = last.key; }
      else if (cadStudio.annotations.length) cadStudio.annotations.pop();
      else if (cadStudio.dimensions.length) cadStudio.dimensions.pop();
      else if (cadStudio.overlays.length) cadStudio.overlays.pop();
    }
    drawPlan();
  });
  $('#clear').addEventListener('click', () => { marks = emptyMarks(); cadStudio = emptyStudio(); tool = firstTool(); drawPlan(); });

  async function loadAerial(found) {
    const status = $('#aerial-status');
    status.hidden = false;
    status.textContent = 'Loading the aerial photo, about 15 seconds. You can start marking now.';
    try {
      const response = await api('/api/property/aerial', {
        latitude: found.view.latitude, longitude: found.view.longitude, scale_ft_per_in: found.view.scale_ft_per_in,
      });
      const data = await response.json();
      if (property !== found) return;
      aerial = data.image;
      aerialCredit = data.credit;
      $('#aerial').src = `data:image/jpeg;base64,${aerial}`;
      $('#aerial').hidden = false;
      status.hidden = true;
      drawPlan();
    } catch (error) {
      if (property === found) status.textContent = 'No aerial right now. The plan still works from the outlines.';
    }
  }

  const addressInput = $('#address');
  const suggestionList = $('#suggestions');
  const workspaceSuggest = attachSuggest(addressInput, suggestionList, () => $('#find').requestSubmit(), 'suggestion');

  /* ---- The property ---- */
  function locatedNote(found) {
    if (found.address_confirmed === true) return ['good', 'Matched to the county record'];
    if (found.address_confirmed === false) return ['check', `County lists this parcel as number ${found.parcel_house_number}. Check the house.`];
    if (found.located_by === 'map') return ['good', 'Matched to the house on the map'];
    if (found.located_by === 'tap') return ['good', 'House chosen by you'];
    return ['check', 'Estimated from the street. Check this is the right house.'];
  }

  /* Plain text for a city with no checklist of its own. */
  function localName(found) {
    const name = found.city || found.jurisdiction.name;
    return name && name !== 'This area' ? name : 'your city';
  }
  function nationalChecklistNote(found) {
    return `Using the national NEC checklist. Confirm local amendments with ${localName(found)}.`;
  }

  function showProperty(found) {
    property = found;
    aerial = null;
    aerialCredit = null;
    marks = emptyMarks();
    tool = firstTool();
    typeModule().onProperty?.();
    $('#aerial').hidden = true;
    $('#tb-address').textContent = found.address;
    $('#tb-parcel').textContent = found.parcel_number ? `Parcel ${found.parcel_number}` : 'Parcel lines not set up for this county';
    const [tone, note] = locatedNote(found);
    $('#tb-located').className = `located ${tone}`;
    $('#tb-located').textContent = note;
    $('#tb-city').textContent = found.jurisdiction.label;
    const link = $('#tb-checklist');
    const checklistNote = $('#tb-checklist-note');
    const loaded = `${found.jurisdiction.checklist.length}-item checklist loaded`;
    if (found.jurisdiction.known && found.jurisdiction.source_url) {
      link.textContent = loaded;
      link.href = found.jurisdiction.source_url;
      link.hidden = false;
      checklistNote.textContent = '';
    } else {
      link.hidden = true;
      link.removeAttribute('href');
      checklistNote.textContent = found.jurisdiction.known ? loaded : nationalChecklistNote(found);
    }
    applyFiling();
    $('#tb-scale').textContent = `Plan scale: 1 in = ${found.view.scale_ft_per_in} ft`;
    $('#site').hidden = false;
    drawPlan();
    loadAerial(found);
  }

  async function changeView(change) {
    const found = property;
    const status = $('#aerial-status');
    status.hidden = false;
    status.textContent = 'Updating the plan';
    try {
      const response = await api('/api/property/view', {
        address: found.address, city: found.city, state: found.state, county_fips: found.county_fips,
        house_number: found.house_number, located_by: found.located_by,
        latitude: found.view.latitude, longitude: found.view.longitude,
        anchor_latitude: found.anchor.latitude, anchor_longitude: found.anchor.longitude,
        scale_ft_per_in: found.view.scale_ft_per_in, job_type: current.key, ...change,
      });
      showProperty(await response.json());
    } catch (error) {
      status.textContent = error.message;
    }
  }

  function setPicking(on) {
    picking = on;
    $('#pick-note').hidden = !on;
  }
  $('#wrong-house').addEventListener('click', () => setPicking(!picking));
  $('#zoom-out').addEventListener('click', () => changeView({ zoom: 1 }));
  $('#zoom-in').addEventListener('click', () => changeView({ zoom: -1 }));

  $('#find').addEventListener('submit', async (event) => {
    event.preventDefault();
    setPicking(false);
    workspaceSuggest.cancel();
    const button = $('#find-button');
    $('#find-error').hidden = true;
    button.disabled = true;
    button.textContent = 'Finding';
    try {
      await ready;
      if (!current) throw new Error('Something went wrong loading job types. Please refresh.');
      const response = await api('/api/property', { address: $('#address').value, job_type: current.key });
      const found = await response.json();
      showProperty(found);
      $('#site').scrollIntoView({ behavior: TICK_MS ? 'smooth' : 'auto', block: 'start' });
    } catch (error) {
      property = null;
      $('#site').hidden = true;
      $('#find-error').textContent = error.message;
      $('#find-error').hidden = false;
    } finally {
      button.disabled = false;
      button.textContent = 'Find property';
    }
  });

  /* What a job type's script can ask of the page. */
  const context = { form, $, $$, measuredFt };

  $('#to-job').addEventListener('click', () => {
    track('preview_started', eventParams());
    typeModule().onDetails?.();
    $('#job-lead').textContent = property.jurisdiction.known
      ? `${property.address}, using the ${property.jurisdiction.label} checklist.`
      : `${property.address}. ${nationalChecklistNote(property)}`;
    show(2);
  });
  // The sample runs the real lookup on the sample address, so it shows the same plan as the homepage sample sheets.
  $('#use-sample').addEventListener('click', async () => {
    await ready;
    if (!current) return;
    $('#address').value = SAMPLE.address;
    form.elements.customer.value = SAMPLE.owner;
    const garage = form.querySelector(`input[name=location][value=${SAMPLE.location}]`);
    if (garage) { garage.checked = true; garage.dispatchEvent(new Event('change', { bubbles: true })); }
    show(1, false);
    $('#find').requestSubmit();
  });
  $('#back-property').addEventListener('click', () => show(1));
  $$('#appliances input[data-load]').forEach((box) => box.addEventListener('change', () => {
    form.elements[box.dataset.load].value = box.checked ? box.dataset.va : 0;
  }));

  /* ---- Who is this packet for ---- */
  // diy and hiring print the Owner-Builder title block; electrician and contractor print the contractor and license block.
  const OWNER = { contractor: 'Homeowner (Owner-Builder)', license: 'Owner-Builder' };
  const OWNER_ROLES = ['diy', 'hiring'];
  const MAX_LOGO_BYTES = 500 * 1024;
  let contractorLogo = null;
  const role = () => ($('input[name="who"]:checked') || {}).value || 'diy';

  /* A city where only a licensed electrician may file hides the do-it-yourself role. */
  function applyRole() {
    const noDiy = property && property.jurisdiction && property.jurisdiction.owner_may_file === false;
    const diy = $('input[name="who"][value="diy"]');
    if (diy) {
      diy.closest('label').hidden = Boolean(noDiy);
      if (noDiy && diy.checked) $('input[name="who"][value="hiring"]').checked = true;
    }
    const owner = OWNER_ROLES.includes(role());
    const peakHint = $('#peak-hint');
    if (peakHint) peakHint.hidden = role() !== 'hiring';
    $('#contractor-grid').hidden = owner;
    const { contractor, license_number: license } = form.elements;
    if (owner) {
      contractor.value = OWNER.contractor;
      license.value = OWNER.license;
      contractorLogo = null;
      $('#logo-file').value = '';
      $('#logo-note').textContent = '';
    } else {
      if (contractor.value === OWNER.contractor) contractor.value = '';
      if (license.value === OWNER.license) license.value = '';
    }
  }

  /* The recommended package: the Panel Capacity Report for a homeowner hiring an electrician, the Instant Permit Packet for everyone else, unless ?tier= chose one.
     The visitor can still pick any package; once they have, a change of role no longer moves it. */
  // Prices come from the server (window.PP_PRICES, rendered from permit_packets/pricing.py).
  const TIER_PRICE = Object.fromEntries(Object.entries((window.PP_PRICES || {}).tiers || {}).map(([key, tier]) => [key, tier.price]));
  const studio = $('#start');
  const explicitTier = studio.dataset.tierExplicit ? studio.dataset.tier : '';
  let tierTouched = Boolean(explicitTier);
  const chosenTier = () => ($('input[name="tier"]:checked') || {}).value || 'instant_packet';
  const noPlanJob = () => Boolean(property && property.jurisdiction.no_plan && current && property.jurisdiction.no_plan[current.key]);
  function recommendedTier() { return explicitTier || (role() === 'hiring' || noPlanJob() ? 'load_calc' : 'instant_packet'); }
  function applyTier() {
    const key = recommendedTier();
    $$('.plan').forEach((plan) => {
      const badge = plan.querySelector('.badge.reco');
      if (badge) badge.hidden = plan.querySelector('input').value !== key || key === 'instant_packet';  // the Instant Permit Packet already says Most popular
    });
    if (!tierTouched) $(`input[name="tier"][value="${key}"]`).checked = true;
  }
  /* Prepaid credits are offered to electricians and contractors only. */
  const PRO_ROLES = ['electrician', 'contractor'];
  function applyCreditOption() {
    const pro = PRO_ROLES.includes(role());
    $('#credit-plans').hidden = !pro;
    if (!pro && chosenTier() === 'credit') $('input[name="tier"][value="instant_packet"]').checked = true;
    syncCredit();
  }
  /* The Panel Capacity Report credit line, shown before payment when this email has a paid one from the last 30 days. */
  let creditQuoteKey = '';
  async function syncCredit() {
    const tier = chosenTier(), email = $('#email').value.trim();
    syncUnlockLabels();
    $('#credit-email-field').hidden = tier !== 'credit';
    $('#email').closest('.field').hidden = tier === 'credit';
    if (tier === 'credit' || !EMAIL.test(email) || !TIER_PRICE[tier]) { $('#credit-summary').hidden = true; creditQuoteKey = ''; return; }
    const key = `${email}|${tier}`;
    creditQuoteKey = key;
    try {
      const data = await (await api('/api/public/credit-quote', { email, tier })).json();
      if (creditQuoteKey !== key) return;
      const credit = Number(data.credit) || 0;
      $('#credit-summary').hidden = credit <= 0;
      $('#credit-amount').textContent = `\u2212$${credit}`;
      $('#credit-total').textContent = `$${TIER_PRICE[tier] - credit}`;
    } catch { $('#credit-summary').hidden = true; }
  }
  /* /start/ reached without ?role= (a bookmark, a typed address): a pro seen earlier this session stays a pro. */
  function restoreProRole() {
    if (new URLSearchParams(location.search).get('role')) return;
    const saved = window.PP.savedRole();
    if (PRO_ROLES.includes(saved)) $(`input[name="who"][value="${saved}"]`).checked = true;
  }
  $$('input[name="who"]').forEach((radio) => radio.addEventListener('change', () => {
    window.PP.saveRole(role());  // the visitor's own choice replaces what earlier pages suggested
    applyRole(); applyTier(); applyCreditOption();
  }));
  $$('input[name="tier"]').forEach((radio) => radio.addEventListener('change', () => {
    tierTouched = true; syncCredit();
    track('tier_selected', { tier: chosenTier(), role: role() });
  }));
  $('#email').addEventListener('change', syncCredit);

  /* ---- Conversion events: every one carries job, city, role and tier (landing_page is added by track) ---- */
  const JOB_SLUGS = Object.fromEntries(Object.entries(JSON.parse(studio.dataset.jobTypes || '{}')).map(([slug, key]) => [key, slug]));
  function eventParams() {
    return {
      job: current ? JOB_SLUGS[current.key] || current.key : '',
      city: property?.jurisdiction?.key || '',
      role: role(),
      tier: TIER_PRICE[chosenTier()],
    };
  }

  $('#logo-file').addEventListener('change', (event) => {
    const file = event.target.files[0];
    contractorLogo = null;
    $('#logo-note').textContent = '';
    if (!file) return;
    if (!['image/png', 'image/jpeg'].includes(file.type) || file.size > MAX_LOGO_BYTES) {
      event.target.value = '';
      $('#logo-note').textContent = 'Please choose a PNG or JPEG under 500 KB.';
      return;
    }
    const reader = new FileReader();
    reader.onload = () => { contractorLogo = String(reader.result).split(',')[1]; $('#logo-note').textContent = `${file.name} added.`; };
    reader.readAsDataURL(file);
  });

  /* ---- Site photos ----
     Each photo goes straight to storage on a signed URL, then the server cleans it (upright, metadata removed) and
     answers a thumbnail link. The packet carries only references: { id, slot, caption }. */
  let photoUploads = false;
  let maxPhotos = 8;
  let sitePhotos = [];  // { key, id, slot, caption, state: 'uploading' | 'ready' | 'failed', thumb, message }
  let photoKey = 0;
  const PHOTO_TYPES = { jpg: 'image/jpeg', jpeg: 'image/jpeg', png: 'image/png', heic: 'image/heic', heif: 'image/heif', webp: 'image/webp' };
  const MAX_PHOTO_BYTES = 20 * 1024 * 1024;
  const photoType = (file) => (Object.values(PHOTO_TYPES).includes(file.type) ? file.type
    : PHOTO_TYPES[(file.name.split('.').pop() || '').toLowerCase()] || '');  // some browsers leave HEIC's type empty
  const photosUploading = () => sitePhotos.some((photo) => photo.state === 'uploading');

  function renderPhotos() {
    const block = $('#photos-block');
    const slots = (current && current.photo_slots) || [];
    block.hidden = !photoUploads || !slots.length;
    if (block.hidden) return;
    sitePhotos = sitePhotos.filter((photo) => slots.some((slot) => slot.key === photo.slot));  // a job type change drops other slots
    const full = sitePhotos.length >= maxPhotos;
    const typing = document.activeElement?.dataset?.caption;  // an upload finishing must not take the caption box away
    const caret = typing ? document.activeElement.selectionStart : 0;
    $('#photo-slots').innerHTML = slots.map((slot) => {
      const mine = sitePhotos.filter((photo) => photo.slot === slot.key);
      const items = mine.map((photo) => `<div class="photo-item ${photo.state}" data-photo="${photo.key}">
          <span class="photo-thumb"${photo.thumb ? ` style="background-image:url('${esc(photo.thumb)}')"` : ''} role="img" aria-label="${esc(slot.label)}"></span>
          <div>${photo.state === 'ready'
            ? `<input type="text" maxlength="80" placeholder="Caption (optional)" value="${esc(photo.caption)}" data-caption="${photo.key}" aria-label="Caption for ${esc(slot.label)}">`
            : ''}<span class="photo-state">${esc(photo.state === 'uploading' ? 'Uploading…' : photo.state === 'failed' ? photo.message : 'Added')}</span>
            <button type="button" class="link" data-remove-photo="${photo.key}">Remove</button></div></div>`).join('');
      return `<div class="photo-slot${mine.length ? ' filled' : ''}"><span class="photo-slot-name">${esc(slot.label)}</span>
        <span class="photo-slot-hint">${esc(slot.hint)}</span>${items}
        <label class="photo-add${full ? ' disabled' : ''}">${mine.length ? 'Add another' : 'Add photo'}<input type="file" accept="image/jpeg,image/png,image/heic,image/heif,image/webp,.heic,.heif" multiple data-photo-slot="${esc(slot.key)}"${full ? ' disabled' : ''}></label></div>`;
    }).join('');
    $('#photo-note').textContent = sitePhotos.length ? `${sitePhotos.length} of ${maxPhotos} photos` : '';
    const box = typing && $(`[data-caption="${typing}"]`);
    if (box) { box.focus(); box.setSelectionRange(caret, caret); }
  }

  async function uploadPhoto(photo, file, type) {
    try {
      const slot = await (await api('/api/photos', { content_type: type, size_bytes: file.size })).json();
      const put = await fetch(slot.upload_url, { method: 'PUT', headers: { 'Content-Type': type }, body: file });
      if (!put.ok) throw new Error('The upload didn\'t go through. Check your connection and try again.');
      const done = await (await api(`/api/photos/${slot.id}/finish`, {})).json();
      Object.assign(photo, { id: done.id, thumb: done.thumbnail_url, state: 'ready' });
    } catch (error) {
      Object.assign(photo, { state: 'failed', message: error instanceof TypeError ? 'The upload didn\'t go through. Check your connection and try again.' : error.message });
    }
    if (sitePhotos.includes(photo)) renderPhotos();
  }

  $('#photo-slots').addEventListener('change', (event) => {
    const input = event.target.closest('input[data-photo-slot]');
    if (!input) return;
    const room = maxPhotos - sitePhotos.length;
    const files = [...input.files];
    input.value = '';
    files.slice(0, room).forEach((file) => {
      const type = photoType(file);
      const photo = { key: ++photoKey, id: '', slot: input.dataset.photoSlot, caption: '', state: 'uploading', thumb: '', message: '' };
      sitePhotos.push(photo);
      if (!type) Object.assign(photo, { state: 'failed', message: 'Choose a JPEG, PNG, HEIC or WebP photo.' });
      else if (file.size > MAX_PHOTO_BYTES) Object.assign(photo, { state: 'failed', message: 'Choose a photo under 20 MB.' });
      else uploadPhoto(photo, file, type);
    });
    renderPhotos();
    if (files.length > room) $('#photo-note').textContent = `A packet holds up to ${maxPhotos} photos, so ${files.length - room} weren't added.`;
  });
  $('#photo-slots').addEventListener('input', (event) => {
    const photo = sitePhotos.find((item) => String(item.key) === event.target.dataset.caption);
    if (photo) photo.caption = event.target.value;
  });
  $('#photo-slots').addEventListener('click', (event) => {
    const button = event.target.closest('[data-remove-photo]');
    if (!button) return;
    sitePhotos = sitePhotos.filter((photo) => String(photo.key) !== button.dataset.removePhoto);
    renderPhotos();
  });
  const photoRefs = () => sitePhotos.filter((photo) => photo.state === 'ready')
    .map((photo) => ({ id: photo.id, slot: photo.slot, caption: photo.caption.trim() }));

  document.addEventListener('click', (event) => {
    const pill = event.target.closest('[data-fill]');
    if (pill) { form.elements[pill.dataset.fill].value = pill.dataset.value; return; }
  });

  /* ---- The job ---- */
  // "Kitchen counter, 20, 1" per line. Lines that don't parse are skipped.
  function parseCircuits(text) {
    return text.split('\n').map((line) => line.split(',').map((part) => part.trim())).flatMap(([label, amps, poles]) => {
      const breaker = parseInt(amps, 10);
      if (!label || !(breaker >= 15 && breaker <= 200)) return [];
      return [{ label: label.slice(0, 60), amps: breaker, poles: poles === '2' ? 2 : 1 }];
    }).slice(0, 60);
  }

  function jobData() {
    const data = new FormData(form);
    const job = {
      customer: data.get('customer'), contractor: data.get('contractor'), license_number: data.get('license_number'),
      sample_mode: data.has('sample_mode'),
      ...typeModule().jobFields(data),
    };
    if (contractorLogo) job.contractor_logo_base64 = contractorLogo;
    const photos = photoRefs();
    if (photos.length) job.photos = photos;
    job.existing_circuits = parseCircuits(data.get('existing_circuits') || '');
    if (data.get('sheet_size')) job.sheet_size = data.get('sheet_size');
    if (current.uses_home_loads) {
      job.home = {};
      $$('[data-home]').forEach((input) => {
        const kind = input.dataset.homeKind;
        job.home[input.name] = kind === 'text' ? input.value : kind === 'check' ? input.checked : Number(input.value);
      });
    }
    if (!property) return { ...job, address: SAMPLE.address, jurisdiction_key: SAMPLE.jurisdiction_key };
    const planFields = typeModule().planFields
      ? typeModule().planFields(marks)
      : { markers: marks.points, route: marks.bends };
    return {
      ...job, address: property.address, city: property.city, state: property.state,
      jurisdiction_key: property.jurisdiction.key,
      plan: {
        scale_ft_per_in: property.view.scale_ft_per_in, ...planFields,
        buildings: property.buildings, primary_building: property.primary_building, lot: property.lot,
        parcel_number: property.parcel_number, aerial_base64: aerial,
        credits: [...property.credits.filter((credit) => !aerial || !credit.startsWith('Building')), ...(aerialCredit ? [aerialCredit] : [])],
        overlays: cadStudio.overlays,
        dimensions: cadStudio.dimensions,
        annotations: cadStudio.annotations,
      },
    };
  }

  const wait = (ms) => new Promise((resolve) => { setTimeout(resolve, ms); });

  async function tickResults(result) {
    $('#build-list').innerHTML = result.build_steps.map((line) => `<li>${esc(line)}</li>`).join('');
    for (const item of $$('#build-list li')) {
      await wait(TICK_MS);
      item.classList.add('done');
    }
    await wait(TICK_MS);
  }

  /* ---- Step 3: the free preview ---- */
  function renderPreview(result) {
    const flags = result.flags || [];
    const card = $('#status');
    card.classList.toggle('warn', !result.ready);
    $('#status-icon').textContent = result.ready ? '✓' : '!';
    $('#status-title').textContent = result.ready ? 'Engineering & NEC 220 check: passed' : 'Almost there: a few items need attention';
    $('#status-note').textContent = result.ready
      ? (flags.length ? 'Every calculation passes. A few items are worth a second look below.' : 'Every calculation passes.')
      : 'See the items marked Fix below. You can add the missing details and preview again, or order as is.';
    $('#stats').innerHTML = result.summary.map((stat) => `<div><dt>${esc(stat.label)}</dt><dd>${esc(stat.value)}</dd></div>`).join('');
    $('#checks').innerHTML = result.checks
      .map((check) => {
        const [tone, label] = check.passed ? ['pass', 'Pass'] : check.neutral ? ['info', 'Note'] : ['fix', 'Fix'];
        return `<li><span class="${tone}">${label}</span> ${esc(check.name)}: ${esc(check.result)}</li>`;
      }).join('');
    $('#flags-wrap').hidden = !flags.length;
    $('#flags').innerHTML = flags.map((flag) => `<li>${esc(flag)}</li>`).join('');
    $('#not-ready').hidden = result.ready;
    const images = result.packet_page_images;
    const feature = result.feature_page;
    const order = [feature, ...images.map((_, index) => index).filter((index) => index !== feature)].filter((index) => index < images.length);
    $('#pages').innerHTML = order.map((index) => {
      const title = result.documents[index]?.title || '';
      return `<button type="button" class="page quiet${index === feature ? ' feature' : ''}" data-page="${index}" aria-label="Zoom packet page ${index + 1}: ${esc(title)}"><img src="data:image/jpeg;base64,${images[index]}" alt="Packet page ${index + 1}: ${esc(title)}"></button>`;
    }).join('');
  }

  /* Zoomable sheets */
  const lightbox = $('#lightbox');
  function closeLightbox() { lightbox.hidden = true; $('#lightbox-img').classList.remove('zoomed'); }
  $('#pages').addEventListener('click', (event) => {
    const page = event.target.closest('button.page');
    if (!page) return;
    const image = $('#lightbox-img');
    image.src = page.querySelector('img').src;
    image.alt = page.querySelector('img').alt;
    lightbox.hidden = false;
    $('#lightbox-close').focus();
  });
  $('#lightbox-img').addEventListener('click', (event) => event.currentTarget.classList.toggle('zoomed'));
  $('#lightbox-close').addEventListener('click', closeLightbox);
  document.addEventListener('keydown', (event) => { if (event.key === 'Escape' && !lightbox.hidden) closeLightbox(); });

  form.addEventListener('submit', async (event) => {
    event.preventDefault();
    $('#job-error').hidden = true;
    if (photosUploading()) {
      $('#job-error').textContent = 'Your photos are still uploading. The preview can be built as soon as they finish.';
      $('#job-error').hidden = false;
      return;
    }
    const job = jobData();
    const type = current;
    const sample = !property;
    syncUnlockLabels(sample);
    if ($('#email-capture-box')) $('#email-capture-box').hidden = sample;
    $('#build-list').innerHTML = '';
    show('building');
    try {
      const response = await api(`/api/public/preview/${type.slug}`, { ...job, tier: chosenTier() });
      const result = await response.json();
      lastJob = job;
      lastResult = result;
      lastType = type;
      lastWasSample = sample;
      await tickResults(result);
      renderPreview(result);
      show(3);
      track('preview_completed', eventParams());
    } catch (error) {
      show(2);
      $('#job-error').textContent = error.message;
      $('#job-error').hidden = false;
    }
  });
  $('#edit').addEventListener('click', () => show(2));
  if ($('#jump-email-preview')) {
    $('#jump-email-preview').addEventListener('click', () => {
      const form = $('#save-preview-form');
      const input = $('#draft-email');
      if (form) form.scrollIntoView({ behavior: 'smooth', block: 'center' });
      if (input) setTimeout(() => input.focus(), 250);
    });
  }
  function syncUnlockLabels(sampleOverride) {
    const sample = typeof sampleOverride === 'boolean' ? sampleOverride : lastWasSample;
    const tier = chosenTier();
    const price = TIER_PRICE[tier];
    const unlockText = sample
      ? 'Enter your address to order'
      : (price ? `Unlock Clean Packet — $${price} →` : 'Unlock Clean Packet →');
    ['#to-pay', '#to-pay-top', '#to-pay-sticky'].forEach((sel) => {
      const el = $(sel);
      if (el) el.textContent = unlockText;
    });
    const payBtn = $('#pay-button');
    if (payBtn && !payBtn.disabled) {
      payBtn.textContent = tier === 'credit'
        ? 'Use 1 Prepaid Credit →'
        : (price ? `Unlock Clean Packet — $${price} →` : 'Continue to Payment →');
    }
  }
  $$('.js-to-pay').forEach((btn) => btn.addEventListener('click', () => $('#to-pay').click()));
  $$('.js-edit').forEach((btn) => btn.addEventListener('click', () => $('#edit').click()));
  syncUnlockLabels(false);
  $('#back-preview').addEventListener('click', () => show(2));
  $('#to-pay').addEventListener('click', () => {
    $('#pay-error').hidden = true;
    if (lastWasSample) {  // a sample preview can't be ordered: back to step 1, job type kept
      show(1);
      $('#address').focus({ preventScroll: true });
      return;
    }
    const unlockSec = $('#unlock-section');
    if (unlockSec) unlockSec.scrollIntoView({ behavior: 'smooth', block: 'start' });
    const emailInput = chosenTier() === 'credit' ? $('#credit-email') : $('#email');
    if (emailInput && !emailInput.value) setTimeout(() => emailInput.focus({ preventScroll: true }), 260);
  });
  if ('IntersectionObserver' in window && $('#unlock-section') && $('#sticky-unlock-bar')) {
    const stickyObserver = new IntersectionObserver((entries) => {
      $('#sticky-unlock-bar').classList.toggle('is-hidden', entries[0].isIntersecting);
    }, { threshold: 0.12 });
    stickyObserver.observe($('#unlock-section'));
  }

  if ($('#save-preview-form')) {
    $('#save-preview-form').addEventListener('submit', async (e) => {
      e.preventDefault();
      const email = $('#draft-email').value.trim(), msg = $('#save-preview-msg'), btn = $('#save-preview-btn');
      if (!EMAIL.test(email)) { msg.textContent = 'Enter a valid email address.'; msg.hidden = false; return; }
      btn.disabled = true; btn.textContent = 'Sending…'; msg.hidden = true;
      try {
        const res = await api(`/api/public/preview/${lastType.slug}/email`, { customer_email: email, tier: new FormData($('#checkout')).get('tier') || 'instant_packet', payload: lastJob, role: role() });
        const saved = await res.json();
        if (!$('#email').value) $('#email').value = email;
        track('preview_saved', { job: eventParams().job, city: eventParams().city, role: eventParams().role });
        msg.innerHTML = `Saved! Emailed your link to <b>${esc(email)}</b> (<a href="${esc(saved.order_url)}">open saved link</a>).`;
        msg.hidden = false; btn.textContent = 'Sent';
      } catch (err) { msg.textContent = err.message; msg.hidden = false; btn.disabled = false; btn.textContent = 'Email my preview'; }
    });
  }
  /* ---- Step 4: package and payment ---- */
  const EMAIL = /^[^@\s]+@[^@\s]+\.[^@\s]+$/;
  function payError(message) { $('#pay-error').textContent = message; $('#pay-error').hidden = false; }

  $('#checkout').addEventListener('submit', async (event) => {
    event.preventDefault();
    $('#pay-error').hidden = true;
    const paysWithCredit = chosenTier() === 'credit';
    const email = (paysWithCredit ? $('#credit-email') : $('#email')).value.trim();
    if (lastWasSample) return payError('This preview uses the sample address. Go back and enter the real job address before ordering.');
    if (!EMAIL.test(email)) return payError('Enter a valid email address so we can find your order.');
    if (!$('#ack').checked) return payError('Please confirm you understand this is a drafting & calculation document, not a PE stamp, and that you agree to the Terms and Refund Policy.');
    if (paysWithCredit) return redeemWithCredit(email);
    track('checkout_started', eventParams());
    const button = $('#pay-button');
    button.disabled = true;
    button.textContent = 'Opening secure Square checkout…';
    try {
      const response = await api('/api/public/orders', {
        job_slug: lastType.slug, customer_email: email, tier: new FormData($('#checkout')).get('tier'), payload: lastJob, role: role(),
      });
      const order = await response.json();
      location.assign(order.checkout_url || order.order_url);
    } catch (error) {
      payError(error.message);
      button.disabled = false;
      syncUnlockLabels();
    }
  });

  /* Asks for the confirmation email. The answer is the same whether or not the email has credits. */
  async function redeemWithCredit(email) {
    const button = $('#pay-button');
    button.disabled = true;
    button.textContent = 'Sending…';
    try {
      const response = await api('/api/public/orders/credit', {
        job_slug: lastType.slug, customer_email: email, payload: lastJob, role: role(),
      });
      const data = await response.json();
      $('#credit-sent').textContent = data.message;
      $('#credit-sent').hidden = false;
    } catch (error) {
      payError(error.message);
    }
    button.disabled = false;
    button.textContent = 'Continue to Payment';
  }

  /* ---- Start ---- */
  async function start() {
    try {
      const response = await fetch('/api/job-types');
      if (!response.ok) throw new Error(`The request failed (${response.status}).`);
      const listing = await response.json();
      jobTypes = listing.job_types;
      photoUploads = Boolean(listing.photo_uploads);
      maxPhotos = jobTypes[0]?.max_photos || maxPhotos;
    } catch (error) {
      $('#find-error').textContent = 'Could not load the job types. Reload the page to try again.';
      $('#find-error').hidden = false;
      return;
    }
    jobTypes.forEach((type) => modules()[type.key]?.init?.(context));
    renderTypeCards();
    const wanted = studio.dataset.job;  // ?job= on /start/
    chooseType(jobTypes.some((type) => type.key === wanted) ? wanted
      : jobTypes.some((type) => type.key === 'ev_charger') ? 'ev_charger' : jobTypes[0].key);
    restoreProRole();
    applyRole();
    applyTier();
    applyCreditOption();
    show(1, false);
    // /start/?address=... (the homepage form, a hub CTA, a sample link): run the lookup without another click.
    if (studio.dataset.autolookup && addressInput.value.trim()) $('#find').requestSubmit();
  }
  const ready = start();
})();
