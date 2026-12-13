/* The homepage: the quick-start card (it hands the job and address to /start/), the FAQ and the sample viewer. */
(() => {
  const $ = (selector) => document.querySelector(selector);
  const $$ = (selector) => [...document.querySelectorAll(selector)];
  const { attachSuggest } = window.PP;

  /* ---- Quick start card: the pills choose the job, the form submits to /start/?job=&address= ---- */
  $$('.jt-pill').forEach((pill) => pill.addEventListener('click', () => {
    $$('.jt-pill').forEach((other) => other.setAttribute('aria-checked', String(other === pill)));
    $('#hero-job').value = pill.dataset.job;
  }));
  const heroForm = $('#hero-form');
  /* ---- Audience switch on hero card: Homeowner/DIY vs. Electrician/Pro (progressive enhancement, SEO-safe) ---- */
  const audTabs = $$('.aud-tab');
  const heroTitle = $('#hero-card-title');
  const heroSub = $('#hero-card-sub');
  const heroStep = $('#hero-step-note');
  const sampleLink = $('#hero-sample-link');
  const heroProOffer = $('#hero-pro-offer');
  const heroProInline = $('#hero-pro-inline');
  const heroMainSub = $('#hero-main-sub');
  const heroCheckGrid = $('#hero-check-grid');
  const heroSubmitBtn = $('#hero-submit-btn');
  const defaultSubHtml = heroSub ? heroSub.innerHTML : '';
  const defaultMainSubHtml = heroMainSub ? heroMainSub.innerHTML : '';
  const defaultCheckGridHtml = heroCheckGrid ? heroCheckGrid.innerHTML : '';
  const defaultSubmitHtml = heroSubmitBtn ? heroSubmitBtn.innerHTML : '';
  const proCheckGridHtml = [
    'Company name, license # &amp; logo title block',
    'Editable 1:1 AutoCAD (.dwg + .dxf)',
    'GIS parcel site plan &amp; NEC 220 calc',
    'Split portal ZIP + labeled site photos'
  ].map((t) => `<li><svg class="ic" aria-hidden="true"><use href="#i-check"/></svg>${t}</li>`).join('');

  function syncRoleLinks(proRole) {
    $$('a[href]').forEach((link) => {
      const raw = link.getAttribute('href') || '';
      if (!raw.startsWith('/start/')) return;
      try {
        const url = new URL(raw, location.origin);
        if (proRole) {
          if (!url.searchParams.has('role')) url.searchParams.set('role', proRole);
        } else if (url.searchParams.get('role') === 'electrician' && link.id !== 'aud-fixed') {
          url.searchParams.delete('role');
        }
        link.setAttribute('href', url.pathname + url.search + url.hash);
      } catch { /* ignore */ }
    });
  }

  function applyAudience(mode, persist) {
    const isPro = mode === 'electrician' || mode === 'contractor';
    const proRole = mode === 'contractor' ? 'contractor' : 'electrician';
    audTabs.forEach((btn) => btn.setAttribute('aria-pressed', String((btn.dataset.aud === 'electrician') === isPro)));
    let roleInput = heroForm.querySelector('input[name="role"]');
    if (isPro) {
      if (!roleInput) {
        roleInput = document.createElement('input');
        roleInput.type = 'hidden';
        roleInput.name = 'role';
        heroForm.append(roleInput);
      }
      roleInput.value = proRole;
      if (heroTitle) heroTitle.textContent = 'Start a Contractor Permit Packet';
      if (heroStep) heroStep.textContent = 'Step 1 of 3 · Company & License # Title Block · ~2 min';
      if (heroSub) heroSub.innerHTML = 'Includes editable <b>AutoCAD (.dwg + .dxf)</b>, site photos &amp; your license # · Preview free';
      if (heroMainSub) heroMainSub.textContent = 'Stop paying an estimated $300–$500+ to CAD drafters or losing billable hours to permit prep. Enter a job address and get a submittal-ready packet in under 5 minutes—with your company name, license # and logo in the title block, editable 1:1 AutoCAD (.dwg + .dxf), GIS site plan, NEC 220 load calc, and labeled site photo sheets.';
      if (heroCheckGrid) heroCheckGrid.innerHTML = proCheckGridHtml;
      if (heroSubmitBtn) heroSubmitBtn.innerHTML = 'Start Free Pro Preview <svg class="ic" aria-hidden="true"><use href="#i-arrow"/></svg>';
      if (heroProOffer) heroProOffer.hidden = false;
      if (heroProInline) heroProInline.hidden = true;
      if (persist && window.PP) window.PP.saveRole(proRole);
      syncRoleLinks(proRole);
    } else {
      if (roleInput) roleInput.remove();
      if (heroTitle) heroTitle.textContent = 'Start Your Permit Packet';
      if (heroStep) heroStep.textContent = 'Step 1 of 3 · Owner-Builder or Hiring · ~2 min';
      if (heroSub) heroSub.innerHTML = defaultSubHtml;
      if (heroMainSub) heroMainSub.innerHTML = defaultMainSubHtml;
      if (heroCheckGrid) heroCheckGrid.innerHTML = defaultCheckGridHtml;
      if (heroSubmitBtn) heroSubmitBtn.innerHTML = defaultSubmitHtml;
      if (heroProOffer) heroProOffer.hidden = true;
      if (heroProInline) heroProInline.hidden = false;
      if (persist && window.PP) window.PP.saveRole('diy');
      if (sampleLink) sampleLink.setAttribute('href', sampleLink.getAttribute('href').replace(/[?&]role=electrician/, ''));
      syncRoleLinks('');
    }
  }

  if (audTabs.length) {
    audTabs.forEach((btn) => btn.addEventListener('click', () => applyAudience(btn.dataset.aud, true)));
    const initialRole = window.PP && window.PP.savedRole ? window.PP.savedRole() : '';
    if (initialRole === 'electrician' || initialRole === 'contractor') applyAudience(initialRole, false);
  }

  const heroSuggest = attachSuggest($('#hero-address'), $('#hero-suggestions'), () => heroForm.requestSubmit(), 'hero-suggestion');
  heroForm.addEventListener('submit', () => heroSuggest.cancel());

  /* ---- FAQ accordion: one open at a time, real buttons with aria-expanded; the height animates in CSS ---- */
  const faqItems = $$('.faq-item');
  faqItems.forEach((item) => item.querySelector('.faq-q').addEventListener('click', () => {
    const open = !item.classList.contains('is-open');
    faqItems.forEach((other) => {
      const isThis = other === item && open;
      other.classList.toggle('is-open', isThis);
      other.querySelector('.faq-q').setAttribute('aria-expanded', String(isThis));
    });
  }));

  /* ---- Sample packet viewer ---- */
  const lightbox = $('#lightbox');
  const closeLightbox = () => { lightbox.hidden = true; $('#lightbox-img').classList.remove('zoomed'); };
  $('#lightbox-img').addEventListener('click', (event) => event.currentTarget.classList.toggle('zoomed'));
  $('#lightbox-close').addEventListener('click', closeLightbox);
  document.addEventListener('keydown', (event) => { if (event.key === 'Escape' && !lightbox.hidden) closeLightbox(); });

  const sampleTabs = $$('.doc-tab');
  function showSample(tab) {
    sampleTabs.forEach((item) => item.setAttribute('aria-selected', String(item === tab)));
    const image = $('#sample-img');
    image.srcset = `/assets/samples/${tab.dataset.sample}-300.webp 300w, /assets/samples/${tab.dataset.sample}-1000.webp 1000w`;
    image.src = `/assets/samples/${tab.dataset.sample}-1000.webp`;
    image.dataset.full = `/assets/samples/${tab.dataset.sample}-2000.webp`;
    image.alt = `Sample packet sheet: ${tab.dataset.label}`;
    $('#zoom-text').textContent = ['02-site-plan', '03-single-line'].includes(tab.dataset.sample) ? 'Click diagram to zoom' : 'Click sheet to zoom';
  }
  sampleTabs.forEach((tab) => tab.addEventListener('click', () => showSample(tab)));
  $('.doc-tabs').addEventListener('keydown', (event) => {
    const index = sampleTabs.indexOf(document.activeElement);
    const step = { ArrowRight: 1, ArrowLeft: -1 }[event.key];
    if (index < 0 || !step) return;
    event.preventDefault();
    const next = sampleTabs[(index + step + sampleTabs.length) % sampleTabs.length];
    showSample(next);
    next.focus();
  });
  function openLightbox(src, alt) {
    const image = $('#lightbox-img');
    image.src = src;
    image.alt = alt || 'Sample permit packet sheet';
    lightbox.hidden = false;
    $('#lightbox-close').focus();
  }
  $('#sample-open').addEventListener('click', () => {
    const sampleImg = $('#sample-img');
    openLightbox(sampleImg.dataset.full || sampleImg.src.replace(/-1000\.webp$/, '-2000.webp'), sampleImg.alt);
  });
  $$('.hero-sheet[data-full]').forEach((card) => card.addEventListener('click', (event) => {
    if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey || event.button !== 0) return;
    event.preventDefault();
    const img = card.querySelector('img');
    openLightbox(card.dataset.full, img ? img.alt : card.getAttribute('aria-label'));
  }));
})();
