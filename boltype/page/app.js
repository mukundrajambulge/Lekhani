(function () {
  'use strict';

  // ---------------- TEST BRIDGE (browser standalone only, no sample data) ----------------
  if (!window.chrome || !window.chrome.webview) {
    const listeners = [];
    window.sent = [];
    window.chrome = {
      webview: {
        postMessage(msg) {
          window.sent.push(msg);
        },
        addEventListener(type, fn) {
          if (type === 'message' && typeof fn === 'function') listeners.push(fn);
        }
      }
    };
    window.receive = function (data) {
      for (let i = 0; i < listeners.length; i++) {
        listeners[i]({ data });
      }
    };
  }

  function send(payload) {
    try {
      window.chrome.webview.postMessage(payload);
    } catch (_) {
      // ignore if host disconnected
    }
  }

  function act(name, extra) {
    send(Object.assign({ do: name }, extra || {}));
  }

  // ---------------- CONSTANTS & STATE ----------------
  // DOM order of .fan-sheet in #fanDeck strictly follows PAGES order 0..7.
  const PAGES = [
    { id: 'home',     name: 'Home',     icon: 'home',     desc: 'Your latest dictation and quick actions' },
    { id: 'today',    name: 'Today',    icon: 'today',    desc: 'Everything you spoke since morning' },
    { id: 'meetings', name: 'Meetings', icon: 'meetings', desc: 'Transcripts and summaries from calls' },
    { id: 'notes',    name: 'Notes',    icon: 'notes',    desc: 'Saved dictations and longer drafts' },
    { id: 'words',    name: 'My words', icon: 'words',    desc: 'Names, terms, and mixed-language phrases' },
    { id: 'style',    name: 'Style',    icon: 'style',    desc: 'Tone, punctuation, and formatting rules' },
    { id: 'insights', name: 'Insights', icon: 'insights', desc: 'Speaking pace, languages, and time saved' },
    { id: 'settings', name: 'Settings', icon: 'settings', desc: 'Microphone, shortcuts, and Windows startup' }
  ];

  // Visual menu order for keyboard navigation (two columns of 4)
  const MENU_COL_LEFT = [0, 1, 3, 2];  // Home, Today, Notes, Meetings
  const MENU_COL_RIGHT = [4, 5, 6, 7]; // My words, Style, Insights, Settings

  const PAGE_ID_TO_IDX = {};
  PAGES.forEach((p, i) => { PAGE_ID_TO_IDX[p.id] = i; });

  const reducedMotionMQ = window.matchMedia ? window.matchMedia('(prefers-reduced-motion: reduce)') : { matches: false };
  const darkSchemeMQ = window.matchMedia ? window.matchMedia('(prefers-color-scheme: dark)') : { matches: false };

  function prefersReduced() {
    return !!(reducedMotionMQ && reducedMotionMQ.matches);
  }

  // Empty initial state (populated strictly from app messages)
  const state = {
    phase: 'idle',
    seconds: 0,
    mode: '',
    modes: [],
    canRetry: false,
    update: false,
    version: '',
    place: '',
    key: '',
    recordingKey: false,
    history: [],
    keepHistory: true,
    today: '',
    meetings: [],
    folders: [],
    thinking: false,
    meeting: null,
    recordingMeeting: null,
    meetingOptions: { canAsk: false, telegram: false, drive: false, voice: '', voiceKnown: false, folder: '' },
    notes: [],
    noteTalking: false,
    words: { names: [], corrections: [], snippets: [], apart: [], noticed: [], learned: [] },
    styles: {},
    styleChoices: [],
    styleApps: [],
    styleKinds: [],
    styleApart: [],
    rewrites: [],
    numbers: null,
    settings: {},
    lists: { keys: [], mics: [], languages: [], hasServer: false },
    shortcuts: [],
    fixedKeys: [],
    privacy: '',
    credits: [],
    drive: { connected: false, text: '' },
    mic: { testing: false, text: '' }
  };

  // UI view state
  let currentPage = 0;
  let menuOpen = false;
  let speakOpen = false;
  let speakRequestedFromPage = false;
  let awaitingNewEntry = false;
  let prevTopEntryId = null;
  let prevPhase = 'idle';
  let liveWords = '';
  let currentLevel = 0;
  let speakStartedAt = 0;
  let speakTimerInt = null;
  let speakBarsRaf = null;
  let speakBarsLastDraw = 0;
  let speakBarsPhase = 0;
  let meetingTimerInt = null;
  let meetingStartedAt = 0;
  let micDecayTimer = null;

  // Undo buffers (hold exact objects returned by app)
  let lastDeletedEntry = null;
  let lastDeletedNote = null;

  // Home UI state
  let homeCorrectMode = false;
  let homeSelectedWordIdx = -1;
  let homeFullEditOpen = false;
  let homeRetryOpen = false;
  let homeMoreOpen = false;
  let homeRenderedText = null;
  let statusTimers = {};

  // Today UI state
  let todayViewMode = 'list'; // 'list' | 'focus'
  let todaySelectedDay = '';
  let todaySelectedId = null;
  let todayListLimit = 40;
  let todayCorrectOpen = false;
  let todayRetryOpen = false;
  let todayListCorrectId = null;
  let todayListRetryId = null;
  let todayListMoreId = null;

  // Meetings UI state
  let activeMeetingTab = 'summary';
  let meetingFolderValue = '';
  let meetingSearchQuery = '';
  let meetingSearchTimer = null;
  let meetingOptionsOpen = false;
  let meetingNow = '';
  let meetingSound = null;
  let meetingSoundId = '';
  let shownVoice = { id: null, who: '', drawn: null }; // whose words the transcript shows; '' is everybody
  let meetingRenameTarget = null; // { id, old }
  let meetingFolderBarOpen = false;
  let meetingAgainOpen = false;
  let meetingAskOpen = false;
  let meetingMoreOpen = false;
  let missChoicesOpen = false;
  let missSheetOpen = false;
  let lastMeetingId = null;

  // Notes UI state
  let activeNoteId = null;
  let noteSearchQuery = '';
  let awaitingNewNote = false;
  let awaitingNewNoteForTalk = false;
  let prevNoteIds = new Set();

  // My words UI state
  let activeWordsTab = 'names';
  let editingWordRow = null; // { kind, index }

  // Style UI state
  let stylePreviewId = null;

  // Insights UI state
  let activeRingDay = '';

  // Autosave manager (700ms debounce + flush on leave)
  const autosavers = {};

  function scheduleAutosave(key, fn) {
    if (autosavers[key]) clearTimeout(autosavers[key].timer);
    autosavers[key] = {
      fn,
      timer: setTimeout(() => {
        const entry = autosavers[key];
        delete autosavers[key];
        if (entry) entry.fn();
      }, 700)
    };
  }

  function flushAutosave(key) {
    const entry = autosavers[key];
    if (!entry) return false;
    clearTimeout(entry.timer);
    delete autosavers[key];
    entry.fn();
    return true;
  }

  function flushAllAutosaves() {
    Object.keys(autosavers).forEach(flushAutosave);
  }

  function hasPendingAutosave(key) {
    return !!autosavers[key];
  }

  // ---------------- DOM & SVG HELPERS ----------------
  function $(id) {
    return document.getElementById(id);
  }

  function clearEl(node) {
    while (node && node.firstChild) node.removeChild(node.firstChild);
  }

  function el(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined && text !== null) node.textContent = String(text);
    return node;
  }

  const SVG_NS = 'http://www.w3.org/2000/svg';
  const ICON_PATHS = {
    menu: ['M4 7h16', 'M4 12h16', 'M4 17h16'],
    close: ['M6 6l12 12', 'M18 6L6 18'],
    mic: ['M12 3a3 3 0 0 0-3 3v5a3 3 0 0 0 6 0V6a3 3 0 0 0-3-3z', 'M5 11a7 7 0 0 0 14 0', 'M12 18v3', 'M9 21h6'],
    home: ['M3 10.5L12 3l9 7.5', 'M5 9.5V20a1 1 0 0 0 1 1h4v-6h4v6h4a1 1 0 0 0 1-1V9.5'],
    today: ['M3 7a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2v12a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V7z', 'M16 3v4', 'M8 3v4', 'M3 10h18'],
    notes: ['M6 3h9l4 4v14a1 1 0 0 1-1 1H6a1 1 0 0 1-1-1V4a1 1 0 0 1 1-1z', 'M14 3v5h5', 'M9 13h6', 'M9 17h4'],
    meetings: ['M16 19v-1a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v1', 'M9 10a3 3 0 1 0 0-6 3 3 0 0 0 0 6z', 'M22 19v-1a4 4 0 0 0-3-3.87', 'M16 4.13a3 3 0 0 1 0 5.74'],
    words: ['M4 5a2 2 0 0 1 2-2h5a3 3 0 0 1 3 3v14a2 2 0 0 0-2-2H4V5z', 'M20 5a2 2 0 0 0-2-2h-5a3 3 0 0 0-3 3v14a2 2 0 0 1 2-2h8V5z'],
    style: ['M4 6h4', 'M12 6h8', 'M8 4v4', 'M4 12h10', 'M18 12h2', 'M16 10v4', 'M4 18h6', 'M14 18h6', 'M10 16v4'],
    insights: ['M5 20v-6', 'M12 20V4', 'M19 20v-10'],
    settings: ['M12 15a3 3 0 1 0 0-6 3 3 0 0 0 0 6z', 'M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 1 1-2.83 2.83l-.06-.06a1.65 1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21a2 2 0 1 1-4 0v-.09a1.65 1.65 0 0 0-1-1.51 1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 1 1-2.83-2.83l.06-.06a1.65 1.65 0 0 0 .33-1.82 1.65 1.65 0 0 0-1.51-1H3a2 2 0 1 1 0-4h.09a1.65 1.65 0 0 0 1.51-1 1.65 1.65 0 0 0-.33-1.82l-.06-.06a2 2 0 1 1 2.83-2.83l.06.06a1.65 1.65 0 0 0 1.82.33H9a1.65 1.65 0 0 0 1-1.51V3a2 2 0 1 1 4 0v.09a1.65 1.65 0 0 0 1 1.51 1.65 1.65 0 0 0 1.82-.33l.06-.06a2 2 0 1 1 2.83 2.83l-.06.06a1.65 1.65 0 0 0-.33 1.82V9c0 .66.39 1.26 1 1.51H21a2 2 0 1 1 0 4h-.09a1.65 1.65 0 0 0-1.51 1z'],
    chevronDown: ['M6 9l6 6 6-6'],
    mail: ['M3 6a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2v12a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V6z', 'M3 7l9 6 9-6'],
    email: ['M3 6a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2v12a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V6z', 'M3 7l9 6 9-6'],
    chat: ['M4 5a2 2 0 0 1 2-2h12a2 2 0 0 1 2 2v10a2 2 0 0 1-2 2H9l-5 4V5z'],
    work: ['M4 7a2 2 0 0 1 2-2h12a2 2 0 0 1 2 2v11a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2V7z', 'M9 5V4a1 1 0 0 1 1-1h4a1 1 0 0 1 1 1v1'],
    other: ['M4 4h6v6H4z', 'M14 4h6v6h-6z', 'M4 14h6v6H4z', 'M14 14h6v6h-6z']
  };

  function svgIcon(name, className) {
    const svg = document.createElementNS(SVG_NS, 'svg');
    svg.setAttribute('width', '20');
    svg.setAttribute('height', '20');
    svg.setAttribute('viewBox', '0 0 24 24');
    svg.setAttribute('fill', 'none');
    svg.setAttribute('stroke', 'currentColor');
    svg.setAttribute('stroke-width', '1.5');
    svg.setAttribute('stroke-linecap', 'round');
    svg.setAttribute('stroke-linejoin', 'round');
    svg.setAttribute('aria-hidden', 'true');
    svg.setAttribute('class', className ? ('icon ' + className) : 'icon');
    const paths = ICON_PATHS[name] || ICON_PATHS.other;
    paths.forEach((d) => {
      const p = document.createElementNS(SVG_NS, 'path');
      p.setAttribute('d', d);
      svg.appendChild(p);
    });
    return svg;
  }

  function setMenuBtnIcon(name) {
    const svg = $('btnMenuIcon');
    if (!svg) return;
    while (svg.firstChild) svg.removeChild(svg.firstChild);
    const paths = ICON_PATHS[name] || ICON_PATHS.menu;
    paths.forEach((d) => {
      const p = document.createElementNS(SVG_NS, 'path');
      p.setAttribute('d', d);
      svg.appendChild(p);
    });
  }

  function formatClock(totalSeconds) {
    const s = Math.max(0, Math.floor(Number(totalSeconds) || 0));
    const mm = String(Math.floor(s / 60)).padStart(2, '0');
    const ss = String(s % 60).padStart(2, '0');
    return mm + ':' + ss;
  }

  function niceDay(iso) {
    if (!iso || !/^\d{4}-\d{2}-\d{2}$/.test(iso)) return iso || '';
    if (state.today && iso === state.today) return 'Today';
    const parts = iso.split('-').map(Number);
    const d = new Date(parts[0], parts[1] - 1, parts[2]);
    if (state.today && /^\d{4}-\d{2}-\d{2}$/.test(state.today)) {
      const tp = state.today.split('-').map(Number);
      const t = new Date(tp[0], tp[1] - 1, tp[2]);
      const diff = Math.round((t - d) / 86400000);
      if (diff === 1) return 'Yesterday';
    }
    try {
      return d.toLocaleDateString(undefined, { weekday: 'short', day: 'numeric', month: 'short', year: 'numeric' });
    } catch (_) {
      return iso;
    }
  }

  function shortDay(iso) {
    if (!iso || !/^\d{4}-\d{2}-\d{2}$/.test(iso)) return iso || '';
    const parts = iso.split('-').map(Number);
    const d = new Date(parts[0], parts[1] - 1, parts[2]);
    try {
      return d.toLocaleDateString(undefined, { weekday: 'short' });
    } catch (_) {
      return iso.slice(5);
    }
  }

  function setStatus(elNode, text, timerRefName) {
    if (!elNode) return;
    elNode.textContent = text || '';
    const key = timerRefName || 'default';
    if (statusTimers[key]) {
      clearTimeout(statusTimers[key]);
      delete statusTimers[key];
    }
    if (!text) return;
    statusTimers[key] = setTimeout(() => {
      if (elNode.textContent === text) elNode.textContent = '';
      delete statusTimers[key];
    }, 2400);
  }

  function splitNoteText(fullText) {
    const text = String(fullText || '');
    const nl = text.indexOf('\n');
    if (nl === -1) return { title: text, body: '' };
    return { title: text.slice(0, nl), body: text.slice(nl + 1) };
  }

  function joinNoteText(title, body) {
    const t = String(title || '').replace(/\r?\n/g, ' ');
    const b = String(body || '');
    return b ? (t + '\n' + b) : t;
  }

  function toggleSwitchBtn(btn, on) {
    if (!btn) return;
    const isOn = !!on;
    btn.setAttribute('aria-checked', String(isOn));
    btn.setAttribute('aria-pressed', String(isOn));
  }

  function applySentenceSizeClass(node, text) {
    const len = String(text || '').length;
    node.classList.toggle('len-long', len > 200 && len <= 600);
    node.classList.toggle('len-very-long', len > 600);
  }

  // ---------------- THEME ----------------
  function effectiveDark() {
    const theme = state.settings && state.settings.theme;
    if (theme === 'dark') return true;
    if (theme === 'light') return false;
    return !!darkSchemeMQ.matches;
  }

  function applyPagePalette() {
    document.documentElement.classList.toggle('dark', effectiveDark());
  }

  const app = $('app');
  const btnMenu = $('btnMenu');
  const btnMenuLabel = $('btnMenuLabel');
  const btnSpeak = $('btnSpeak');
  const btnToday = $('btnToday');

  // ---------------- TOAST ----------------
  const calmToast = $('calmToast');
  const calmToastText = $('calmToastText');
  const calmToastAction = $('calmToastAction');
  const calmToastBtn = $('calmToastBtn');
  let toastActionFn = null;
  let toastAutoTimer = null;

  function hideToast() {
    calmToast.hidden = true;
    toastActionFn = null;
    if (toastAutoTimer) {
      clearTimeout(toastAutoTimer);
      toastAutoTimer = null;
    }
  }

  function showToast(msg, opts) {
    const o = opts || {};
    calmToastText.textContent = String(msg || '');
    calmToast.classList.toggle('is-bad', !!o.bad);
    toastActionFn = typeof o.onAction === 'function' ? o.onAction : null;
    if (toastActionFn && o.actionLabel) {
      calmToastAction.textContent = o.actionLabel;
      calmToastAction.hidden = false;
    } else {
      calmToastAction.hidden = true;
    }
    calmToast.hidden = false;
    if (toastAutoTimer) clearTimeout(toastAutoTimer);
    if (!o.bad && !toastActionFn) {
      toastAutoTimer = setTimeout(hideToast, 4500);
    }
  }

  calmToastBtn.addEventListener('click', hideToast);
  calmToastAction.addEventListener('click', () => {
    const fn = toastActionFn;
    hideToast();
    if (fn) fn();
  });

  // ---------------- IN-PAGE CONFIRMATION SHEET ----------------
  const confirmOverlay = $('confirmOverlay');
  const confirmTitle = $('confirmTitle');
  const confirmMessage = $('confirmMessage');
  const btnConfirmYes = $('btnConfirmYes');
  const btnConfirmNo = $('btnConfirmNo');
  let confirmCallback = null;
  let confirmCancelCallback = null;
  let confirmReturnFocus = null;

  function openConfirm(title, message, yesLabel, onYes, onNo) {
    confirmReturnFocus = document.activeElement;
    confirmTitle.textContent = title;
    confirmMessage.textContent = message;
    btnConfirmYes.textContent = yesLabel || 'Yes';
    confirmCallback = onYes;
    confirmCancelCallback = onNo || null;
    confirmOverlay.hidden = false;
    btnConfirmNo.focus();
  }

  function closeConfirm(accepted) {
    if (confirmOverlay.hidden) return;
    confirmOverlay.hidden = true;
    const yesFn = confirmCallback;
    const noFn = confirmCancelCallback;
    const ret = confirmReturnFocus;
    confirmCallback = null;
    confirmCancelCallback = null;
    confirmReturnFocus = null;
    if (accepted && typeof yesFn === 'function') yesFn();
    else if (!accepted && typeof noFn === 'function') noFn();
    if (ret && typeof ret.focus === 'function' && document.body.contains(ret)) ret.focus();
  }

  btnConfirmYes.addEventListener('click', () => closeConfirm(true));
  btnConfirmNo.addEventListener('click', () => closeConfirm(false));

  // ---------------- NAVIGATION & FOLDED MENU CARD ----------------
  const menuOverlay = $('menuOverlay');
  const menuBackdrop = $('menuBackdrop');
  const fanDeck = $('fanDeck');

  function buildFanSheets() {
    clearEl(fanDeck);
    // Background leaves for the two-leaf folded card
    const leftLeaf = el('div', 'menu-leaf-bg menu-leaf-left');
    leftLeaf.setAttribute('aria-hidden', 'true');
    const rightLeaf = el('div', 'menu-leaf-bg menu-leaf-right');
    rightLeaf.setAttribute('aria-hidden', 'true');
    fanDeck.appendChild(leftLeaf);
    fanDeck.appendChild(rightLeaf);

    const hWrite = el('div', 'menu-group-head', 'Write');
    hWrite.dataset.group = 'write';
    hWrite.setAttribute('aria-hidden', 'true');
    const hYours = el('div', 'menu-group-head', 'Make it yours');
    hYours.dataset.group = 'yours';
    hYours.setAttribute('aria-hidden', 'true');
    fanDeck.appendChild(hWrite);
    fanDeck.appendChild(hYours);

    // Menu buttons MUST stay in exact PAGES order 0..7 in DOM; CSS grid arranges the groups.
    PAGES.forEach((p, i) => {
      const sheet = el('button', 'fan-sheet');
      sheet.type = 'button';
      sheet.dataset.pageIdx = String(i);
      sheet.appendChild(svgIcon(p.icon, 'fan-sheet-icon'));
      const copy = el('span', 'fan-sheet-copy');
      copy.appendChild(el('span', 'fan-sheet-name', p.name));
      copy.appendChild(el('span', 'fan-sheet-desc', p.desc));
      sheet.appendChild(copy);
      sheet.addEventListener('click', () => {
        closeMenu(false);
        if (i !== currentPage) goToPage(i);
      });
      fanDeck.appendChild(sheet);
    });
    syncFanCurrent();
  }

  function syncFanCurrent() {
    const sheets = fanDeck.querySelectorAll('.fan-sheet');
    sheets.forEach((s) => {
      const idx = Number(s.dataset.pageIdx);
      const isCur = idx === currentPage;
      s.classList.toggle('is-current', isCur);
      if (isCur) s.setAttribute('aria-current', 'page');
      else s.removeAttribute('aria-current');
    });
    btnToday.classList.toggle('is-current', currentPage === PAGE_ID_TO_IDX.today && !menuOpen);
  }

  function openMenu() {
    menuOpen = true;
    syncFanCurrent();
    app.classList.add('menu-open');
    menuOverlay.classList.add('open');
    menuOverlay.setAttribute('aria-hidden', 'false');
    btnMenuLabel.textContent = 'Close';
    setMenuBtnIcon('close');
    btnMenu.setAttribute('aria-expanded', 'true');
    const curSheet = fanDeck.querySelector('.fan-sheet[data-page-idx="' + currentPage + '"]');
    if (curSheet) curSheet.focus();
  }

  function closeMenu(returnFocus) {
    if (!menuOpen) return;
    menuOpen = false;
    app.classList.remove('menu-open');
    menuOverlay.classList.remove('open');
    menuOverlay.setAttribute('aria-hidden', 'true');
    btnMenuLabel.textContent = 'Menu';
    setMenuBtnIcon('menu');
    btnMenu.setAttribute('aria-expanded', 'false');
    syncFanCurrent();
    if (returnFocus !== false) btnMenu.focus();
  }

  function goToPage(idx) {
    flushAllAutosaves();
    closeAllMoreMenus();
    currentPage = ((idx % PAGES.length) + PAGES.length) % PAGES.length;
    applyPagePalette();
    syncFanCurrent();
    const pageEls = document.querySelectorAll('.page');
    pageEls.forEach((sec, i) => {
      sec.classList.toggle('active', i === currentPage);
      if (i === currentPage) sec.scrollTop = 0;
    });
    renderCurrentPage();
  }

  function closeAllMoreMenus() {
    homeMoreOpen = false;
    const hm = $('homeMoreMenu');
    if (hm) hm.hidden = true;
    const hb = $('btnHomeMore');
    if (hb) hb.setAttribute('aria-expanded', 'false');

    meetingMoreOpen = false;
    const mm = $('meetingMoreMenu');
    if (mm) mm.hidden = true;
    const mb = $('btnMeetingMore');
    if (mb) mb.setAttribute('aria-expanded', 'false');

    if (todayListMoreId !== null) {
      todayListMoreId = null;
      document.querySelectorAll('.td-more-menu').forEach((m) => { m.hidden = true; });
      document.querySelectorAll('.td-more-btn').forEach((b) => { b.setAttribute('aria-expanded', 'false'); });
    }
  }

  fanDeck.addEventListener('keydown', (e) => {
    if (!menuOpen) return;
    const active = document.activeElement;
    if (!active || !active.classList.contains('fan-sheet')) return;
    const idx = Number(active.dataset.pageIdx);
    const inLeft = MENU_COL_LEFT.indexOf(idx);
    const inRight = MENU_COL_RIGHT.indexOf(idx);
    let nextIdx = null;

    if (e.key === 'ArrowDown') {
      if (inLeft !== -1) nextIdx = MENU_COL_LEFT[(inLeft + 1) % MENU_COL_LEFT.length];
      else if (inRight !== -1) nextIdx = MENU_COL_RIGHT[(inRight + 1) % MENU_COL_RIGHT.length];
    } else if (e.key === 'ArrowUp') {
      if (inLeft !== -1) nextIdx = MENU_COL_LEFT[(inLeft - 1 + MENU_COL_LEFT.length) % MENU_COL_LEFT.length];
      else if (inRight !== -1) nextIdx = MENU_COL_RIGHT[(inRight - 1 + MENU_COL_RIGHT.length) % MENU_COL_RIGHT.length];
    } else if (e.key === 'ArrowRight' && inLeft !== -1) {
      nextIdx = MENU_COL_RIGHT[inLeft];
    } else if (e.key === 'ArrowLeft' && inRight !== -1) {
      nextIdx = MENU_COL_LEFT[inRight];
    } else if (e.key === 'Home') {
      nextIdx = MENU_COL_LEFT[0];
    } else if (e.key === 'End') {
      nextIdx = MENU_COL_RIGHT[MENU_COL_RIGHT.length - 1];
    }

    if (nextIdx !== null) {
      e.preventDefault();
      const target = fanDeck.querySelector('.fan-sheet[data-page-idx="' + nextIdx + '"]');
      if (target) target.focus();
    }
  });

  menuBackdrop.addEventListener('click', () => closeMenu(true));

  btnMenu.addEventListener('click', () => {
    if (menuOpen) closeMenu(true);
    else openMenu();
  });

  btnToday.addEventListener('click', () => {
    if (menuOpen) closeMenu(false);
    goToPage(PAGE_ID_TO_IDX.today);
  });

  $('btnBrandHome').addEventListener('click', () => {
    if (menuOpen) closeMenu(false);
    goToPage(PAGE_ID_TO_IDX.home);
  });

  buildFanSheets();

  // ---------------- SPEAK OVERLAY (STRICTLY FOLLOWS state.phase) ----------------
  const speakOverlay = $('speakOverlay');
  const speakLabel = $('speakLabel');
  const speakTimerEl = $('speakTimer');
  const speakLive = $('speakLive');
  const speakLiveWrap = $('speakLiveWrap');
  const speakBars = $('speakBars');
  const BAR_COUNT = 48;
  const barEls = [];

  for (let i = 0; i < BAR_COUNT; i++) {
    const bar = el('span', 'voice-bar is-idle');
    speakBars.appendChild(bar);
    barEls.push(bar);
  }

  function paintSpeakBarsIdle() {
    for (let i = 0; i < barEls.length; i++) {
      barEls[i].style.transform = 'scaleY(0.12)';
      barEls[i].classList.add('is-idle');
    }
  }

  function stopSpeakBars() {
    if (speakBarsRaf !== null) {
      cancelAnimationFrame(speakBarsRaf);
      speakBarsRaf = null;
    }
  }

  function startSpeakBars() {
    if (speakBarsRaf !== null || prefersReduced() || document.hidden) {
      if (prefersReduced()) paintSpeakBarsIdle();
      return;
    }
    speakBars.classList.remove('is-settled');
    speakBarsLastDraw = 0;

    function tick(now) {
      const listening = state.phase === 'recording' || state.phase === 'free';
      if (!speakOpen || !listening || document.hidden || prefersReduced()) {
        speakBarsRaf = null;
        return;
      }
      if (now - speakBarsLastDraw >= 50) {
        speakBarsLastDraw = now;
        speakBarsPhase += 0.35;
        const lvl = Math.max(0, Math.min(1, currentLevel));
        for (let i = 0; i < barEls.length; i++) {
          const wave = 0.55 + 0.45 * Math.sin(i * 0.45 + speakBarsPhase) * Math.cos(i * 0.17 - speakBarsPhase * 0.5);
          const scale = 0.12 + lvl * 0.88 * wave;
          const bar = barEls[i];
          bar.style.transform = 'scaleY(' + scale.toFixed(3) + ')';
          if (scale > 0.22) bar.classList.remove('is-idle');
          else bar.classList.add('is-idle');
        }
      }
      speakBarsRaf = requestAnimationFrame(tick);
    }
    speakBarsRaf = requestAnimationFrame(tick);
  }

  function startSpeakTimer() {
    if (speakTimerInt) clearInterval(speakTimerInt);
    speakTimerEl.textContent = formatClock(state.seconds || 0);
    speakTimerInt = setInterval(() => {
      if (document.hidden) return;
      if (state.phase === 'recording' || state.phase === 'free') {
        speakTimerEl.textContent = formatClock((Date.now() - speakStartedAt) / 1000);
      }
    }, 500);
  }

  function stopSpeakTimer() {
    if (speakTimerInt) {
      clearInterval(speakTimerInt);
      speakTimerInt = null;
    }
  }

  function syncSpeakUI() {
    const phase = state.phase || 'idle';
    const isListening = phase === 'recording' || phase === 'free';
    const isWorking = phase === 'working';

    // Bottom bar round mic button strictly follows phase (keeps SVG icon intact)
    btnSpeak.classList.toggle('is-listening', isListening);
    btnSpeak.classList.toggle('is-working', isWorking);
    btnSpeak.setAttribute('aria-pressed', String(isListening));
    btnSpeak.setAttribute('aria-busy', String(isWorking));
    btnSpeak.setAttribute('aria-label', isListening ? 'Stop' : isWorking ? 'Writing…' : 'Speak');
    btnSpeak.disabled = isWorking;

    if (isListening) {
      if (prevPhase !== 'recording' && prevPhase !== 'free') {
        speakStartedAt = Date.now() - (Number(state.seconds) || 0) * 1000;
        startSpeakTimer();
      }
    } else {
      stopSpeakTimer();
    }

    const shouldShowOverlay = speakRequestedFromPage && (isListening || isWorking);
    if (shouldShowOverlay && !speakOpen) {
      if (menuOpen) closeMenu(false);
      speakOpen = true;
      speakOverlay.classList.add('open');
      speakOverlay.setAttribute('aria-hidden', 'false');
    } else if (!shouldShowOverlay && speakOpen) {
      speakOpen = false;
      stopSpeakBars();
      paintSpeakBarsIdle();
      speakBars.classList.remove('is-settled');
      speakOverlay.classList.remove('open');
      speakOverlay.setAttribute('aria-hidden', 'true');
    }

    if (speakOpen) {
      speakLabel.textContent = isWorking ? 'Writing…' : phase === 'free' ? 'Listening (hands-free)' : 'Listening';
      speakLabel.classList.toggle('is-working', isWorking);
      $('btnSpeakDone').disabled = isWorking;
      $('btnSpeakCancel').disabled = isWorking;
      speakLive.textContent = liveWords;
      speakLiveWrap.scrollTop = speakLiveWrap.scrollHeight;
      if (isWorking) {
        stopSpeakBars();
        speakBars.classList.add('is-settled');
      } else if (isListening) {
        startSpeakBars();
      }
    }

    const topId = state.history && state.history[0] ? state.history[0].id : null;
    if (phase === 'idle' || phase === 'note') {
      if (awaitingNewEntry && topId !== null && topId !== prevTopEntryId) {
        awaitingNewEntry = false;
        speakRequestedFromPage = false;
        goToPage(PAGE_ID_TO_IDX.home);
      } else if (prevPhase === 'working' || prevPhase === 'recording' || prevPhase === 'free') {
        speakRequestedFromPage = false;
        awaitingNewEntry = false;
      }
    }
    prevTopEntryId = topId;
    prevPhase = phase;
  }

  btnSpeak.addEventListener('click', () => {
    const phase = state.phase || 'idle';
    if (phase === 'working') return;
    if (phase === 'idle' || phase === 'note') {
      const isEditingNote = currentPage === PAGE_ID_TO_IDX.notes && activeNoteId !== null;
      if (!isEditingNote) {
        const active = document.activeElement;
        if (active && typeof active.blur === 'function' && (active.tagName === 'INPUT' || active.tagName === 'TEXTAREA' || active.tagName === 'SELECT' || active.isContentEditable)) {
          active.blur();
        }
      }
      speakRequestedFromPage = true;
      awaitingNewEntry = true;
      liveWords = '';
      speakLive.textContent = '';
    } else if (phase === 'recording' || phase === 'free') {
      awaitingNewEntry = speakRequestedFromPage;
    }
    act('speak');
  });

  $('btnSpeakDone').addEventListener('click', () => {
    if (state.phase === 'working') return;
    awaitingNewEntry = true;
    act('speak');
  });

  $('btnSpeakCancel').addEventListener('click', () => {
    speakRequestedFromPage = false;
    awaitingNewEntry = false;
    act('cancel');
  });

  // ---------------- HEADER LANGUAGE MODES ----------------
  const homeModesEl = $('homeModes');

  function renderHomeModes() {
    clearEl(homeModesEl);
    const modes = Array.isArray(state.modes) ? state.modes : [];
    modes.forEach((m) => {
      const btn = el('button', 'mode-btn' + (state.mode === m.id ? ' active' : ''), m.name);
      btn.type = 'button';
      btn.setAttribute('role', 'radio');
      btn.setAttribute('aria-checked', String(state.mode === m.id));
      btn.addEventListener('click', () => act('mode', { id: m.id }));
      homeModesEl.appendChild(btn);
    });
  }

  function renderRetryChoices(container, entryId, onDone) {
    clearEl(container);
    const modes = Array.isArray(state.modes) ? state.modes : [];
    modes.forEach((m) => {
      const b = el('button', 'btn btn-normal', m.name);
      b.type = 'button';
      b.addEventListener('click', () => {
        act('retry', { id: entryId, mode: m.id });
        if (onDone) onDone();
      });
      container.appendChild(b);
    });
  }

  // ---------------- HOME ----------------
  const homeSentenceEl = $('homeSentence');
  const homeEntryWrap = $('homeEntryWrap');
  const homeEntryMeta = $('homeEntryMeta');
  const homeEmpty = $('homeEmpty');
  const homeEmptyText = $('homeEmptyText');
  const btnHomeEmpty = $('btnHomeEmpty');
  const homeActionRow = $('homeActionRow');
  const correctBar = $('correctBar');
  const correctInput = $('correctInput');
  const homeFullEditBar = $('homeFullEditBar');
  const homeFullEditInput = $('homeFullEditInput');
  const homeRetryBar = $('homeRetryBar');
  const homeRetryChoices = $('homeRetryChoices');
  const homeStatus = $('homeStatus');
  const homeEarlierWrap = $('homeEarlierWrap');
  const homeEarlierList = $('homeEarlierList');

  function renderHomeSentence(text) {
    clearEl(homeSentenceEl);
    applySentenceSizeClass(homeSentenceEl, text);
    const words = String(text || '').split(/\s+/).filter(Boolean);
    words.forEach((w, i) => {
      const span = el('span', 'word-chip' + (homeCorrectMode && i === homeSelectedWordIdx ? ' is-selected' : ''), w);
      span.addEventListener('click', () => {
        if (!homeCorrectMode) return;
        homeSelectedWordIdx = i;
        homeSentenceEl.querySelectorAll('.word-chip').forEach((c, idx) => {
          c.classList.toggle('is-selected', idx === i);
        });
        correctInput.value = w;
        correctInput.focus();
        correctInput.select();
      });
      homeSentenceEl.appendChild(span);
      if (i < words.length - 1) homeSentenceEl.appendChild(document.createTextNode(' '));
    });
  }

  function renderHomeEarlier() {
    clearEl(homeEarlierList);
    const earlier = Array.isArray(state.history) ? state.history.slice(1, 4) : [];
    if (!earlier.length) {
      homeEarlierWrap.hidden = true;
      return;
    }
    homeEarlierWrap.hidden = false;
    earlier.forEach((entry) => {
      const li = document.createElement('li');
      const btn = el('button', 'entry-row');
      btn.type = 'button';
      btn.appendChild(el('span', 'entry-row-time tabular-nums', entry.time || niceDay(entry.day)));
      btn.appendChild(el('span', 'entry-row-text' + (entry.failed ? ' is-failed' : ''), entry.text || ''));
      btn.addEventListener('click', () => {
        todaySearch.value = '';
        todayViewMode = 'list';
        todaySelectedDay = entry.day || '';
        todaySelectedId = entry.id;
        todayListCorrectId = null;
        todayListRetryId = null;
        goToPage(PAGE_ID_TO_IDX.today);
      });
      li.appendChild(btn);
      homeEarlierList.appendChild(li);
    });
  }

  function renderHome() {
    renderHomeModes();
    const versionEl = $('homeVersion');
    if (state.version) {
      versionEl.textContent = 'v' + state.version;
      versionEl.hidden = false;
    } else {
      versionEl.hidden = true;
    }
    $('btnUpdateHome').hidden = !state.update;
    $('btnUpdateSettings').hidden = !state.update;

    const parts = [];
    if (state.place) parts.push(state.place);
    if (state.key) parts.push('Hold ' + state.key + ' to dictate, or double-tap for hands-free.');
    $('homePlace').textContent = parts.join(' · ');

    const latest = state.history && state.history.length ? state.history[0] : null;
    $('btnHomeUndo').hidden = !lastDeletedEntry;

    if (!latest) {
      homeRenderedText = null;
      homeEntryWrap.hidden = true;
      homeEarlierWrap.hidden = true;
      homeEmpty.hidden = false;
      if (state.keepHistory === false) {
        homeEmptyText.textContent = 'History is turned off in Settings.';
        btnHomeEmpty.textContent = 'Open Settings';
      } else {
        homeEmptyText.textContent = 'Your latest dictation appears here.';
        btnHomeEmpty.textContent = 'Speak';
      }
      return;
    }

    homeEmpty.hidden = true;
    homeEntryWrap.hidden = false;
    homeEntryMeta.textContent = niceDay(latest.day) + (latest.time ? ' · ' + latest.time : '');
    if (!homeFullEditOpen && document.activeElement !== correctInput && homeRenderedText !== latest.text) {
      renderHomeSentence(latest.text);
      homeRenderedText = latest.text;
    } else if (homeCorrectMode) {
      homeSentenceEl.querySelectorAll('.word-chip').forEach((c, idx) => {
        c.classList.toggle('is-selected', idx === homeSelectedWordIdx);
      });
    } else {
      homeSentenceEl.querySelectorAll('.word-chip.is-selected').forEach((c) => c.classList.remove('is-selected'));
    }

    homeSentenceEl.classList.toggle('correct-mode', homeCorrectMode);
    const failed = !!latest.failed;
    const canAgain = !!latest.again;
    const showSoundNote = !!latest.sound && !failed;
    if (failed) {
      homeCorrectMode = false;
      homeFullEditOpen = false;
      homeSentenceEl.classList.remove('correct-mode');
    }
    homeSentenceEl.classList.toggle('is-failed', failed);
    $('homeSoundNote').hidden = !showSoundNote;

    // Replace action row in place when Correct / Edit / Retry is active
    const subBarOpen = homeCorrectMode || homeFullEditOpen || (homeRetryOpen && canAgain);
    homeActionRow.hidden = subBarOpen;
    correctBar.hidden = !homeCorrectMode || homeFullEditOpen;
    homeFullEditBar.hidden = !homeFullEditOpen;
    homeRetryBar.hidden = !homeRetryOpen || !canAgain;

    $('btnCopy').hidden = failed;
    $('btnCopyExact').hidden = failed || !latest.exact;
    $('btnCorrect').hidden = failed;
    $('btnTryAgain').hidden = !canAgain;
    $('btnToNotes').hidden = failed;

    // More menu holds Copy my exact words and quick Retry in another language
    const moreLangs = $('homeMoreLangs');
    clearEl(moreLangs);
    const modes = Array.isArray(state.modes) ? state.modes : [];
    if (canAgain) {
      modes.forEach((m) => {
        const mb = el('button', 'more-item', 'Try again in ' + m.name);
        mb.type = 'button';
        mb.setAttribute('role', 'menuitem');
        mb.addEventListener('click', () => {
          closeAllMoreMenus();
          act('retry', { id: latest.id, mode: m.id });
          setStatus(homeStatus, 'Trying again…', 'home');
        });
        moreLangs.appendChild(mb);
      });
    }
    const showExact = !failed && !!latest.exact;
    $('homeMoreSep').hidden = !(showExact && canAgain);
    $('btnHomeMore').hidden = !(showExact || canAgain);
    $('homeMoreMenu').hidden = !homeMoreOpen;
    $('btnHomeMore').setAttribute('aria-expanded', String(homeMoreOpen));

    if (homeRetryOpen && canAgain) {
      renderRetryChoices(homeRetryChoices, latest.id, () => {
        homeRetryOpen = false;
        homeRetryBar.hidden = true;
        homeActionRow.hidden = false;
        setStatus(homeStatus, 'Trying again…', 'home');
      });
    }

    renderHomeEarlier();
  }

  btnHomeEmpty.addEventListener('click', () => {
    if (state.keepHistory === false) {
      goToPage(PAGE_ID_TO_IDX.settings);
      expandSettingsSection('more');
    } else {
      btnSpeak.click();
    }
  });

  $('btnUpdateHome').addEventListener('click', () => act('update'));
  $('btnUpdateSettings').addEventListener('click', () => act('update'));

  $('btnCopy').addEventListener('click', () => {
    const latest = state.history && state.history[0];
    if (!latest) return;
    act('copy', { text: latest.text });
    setStatus(homeStatus, 'Copied', 'home');
  });

  $('btnCopyExact').addEventListener('click', () => {
    closeAllMoreMenus();
    const latest = state.history && state.history[0];
    if (!latest) return;
    act('copyExact', { id: latest.id });
    setStatus(homeStatus, 'Exact words copied', 'home');
  });

  $('btnHomeMore').addEventListener('click', (e) => {
    e.stopPropagation();
    const wasOpen = homeMoreOpen;
    closeAllMoreMenus();
    homeMoreOpen = !wasOpen;
    $('homeMoreMenu').hidden = !homeMoreOpen;
    $('btnHomeMore').setAttribute('aria-expanded', String(homeMoreOpen));
  });

  $('btnCorrect').addEventListener('click', () => {
    const latest = state.history && state.history[0];
    if (!latest) return;
    closeAllMoreMenus();
    homeCorrectMode = !homeCorrectMode;
    homeFullEditOpen = false;
    homeRetryOpen = false;
    if (homeCorrectMode) {
      homeSelectedWordIdx = 0;
      const firstWord = String(latest.text || '').split(/\s+/).filter(Boolean)[0] || '';
      correctInput.value = firstWord;
      renderHome();
      correctInput.focus();
      correctInput.select();
    } else {
      homeSelectedWordIdx = -1;
      renderHome();
    }
  });

  $('btnDoneCorrect').addEventListener('click', () => {
    homeCorrectMode = false;
    homeFullEditOpen = false;
    homeSelectedWordIdx = -1;
    renderHome();
  });

  function applyHomeWordCorrection() {
    const latest = state.history && state.history[0];
    if (!latest) return;
    const words = String(latest.text || '').split(/\s+/).filter(Boolean);
    const idx = homeSelectedWordIdx >= 0 && homeSelectedWordIdx < words.length ? homeSelectedWordIdx : 0;
    const newWord = correctInput.value.trim();
    if (!newWord) return;
    words[idx] = newWord;
    const nextText = words.join(' ');
    act('correctEntry', { id: latest.id, text: nextText });
    homeRenderedText = nextText;
    renderHomeSentence(nextText);
    setStatus(homeStatus, 'Saved correction', 'home');
  }

  $('btnApplyCorrect').addEventListener('click', applyHomeWordCorrection);
  correctInput.addEventListener('keydown', (e) => {
    if (e.key === 'Enter') applyHomeWordCorrection();
  });

  $('btnFullEditToggle').addEventListener('click', () => {
    const latest = state.history && state.history[0];
    if (!latest) return;
    homeFullEditOpen = true;
    homeFullEditInput.value = latest.text || '';
    renderHome();
    homeFullEditInput.focus();
  });

  $('btnCancelFullEdit').addEventListener('click', () => {
    homeFullEditOpen = false;
    renderHome();
  });

  $('btnSaveFullEdit').addEventListener('click', () => {
    const latest = state.history && state.history[0];
    const nextText = homeFullEditInput.value.trim();
    if (latest && nextText) {
      act('correctEntry', { id: latest.id, text: nextText });
      setStatus(homeStatus, 'Saved correction', 'home');
    }
    homeFullEditOpen = false;
    homeCorrectMode = false;
    homeSelectedWordIdx = -1;
    renderHome();
  });

  $('btnTryAgain').addEventListener('click', () => {
    closeAllMoreMenus();
    homeRetryOpen = !homeRetryOpen;
    renderHome();
  });

  $('btnCloseHomeRetry').addEventListener('click', () => {
    homeRetryOpen = false;
    renderHome();
  });

  $('btnToNotes').addEventListener('click', () => {
    const latest = state.history && state.history[0];
    if (!latest) return;
    act('toNotes', { text: latest.text });
    setStatus(homeStatus, 'Saved to Notes', 'home');
  });

  function deleteHistoryEntry(entry) {
    if (!entry) return;
    lastDeletedEntry = Object.assign({}, entry);
    act('deleteEntry', { id: entry.id });
    showToast('Dictation deleted.', {
      bad: false,
      actionLabel: 'Undo',
      onAction: () => {
        if (lastDeletedEntry) {
          const restore = lastDeletedEntry;
          lastDeletedEntry = null;
          act('restoreEntry', { entry: restore });
          renderHome();
          renderToday();
        }
      }
    });
    renderHome();
    renderToday();
  }

  $('btnHomeDelete').addEventListener('click', () => {
    const latest = state.history && state.history[0];
    deleteHistoryEntry(latest);
  });

  $('btnHomeUndo').addEventListener('click', () => {
    if (!lastDeletedEntry) return;
    const restore = lastDeletedEntry;
    lastDeletedEntry = null;
    act('restoreEntry', { entry: restore });
    renderHome();
    renderToday();
  });

  // ---------------- TODAY ----------------
  const todayDaySelect = $('todayDaySelect');
  const todaySearch = $('todaySearch');
  const todaySelectedTime = $('todaySelectedTime');
  const todaySelectedText = $('todaySelectedText');
  const todayCorrectRow = $('todayCorrectRow');
  const todayCorrectInput = $('todayCorrectInput');
  const todayRetryBar = $('todayRetryBar');
  const todayRetryChoices = $('todayRetryChoices');
  const todayStatus = $('todayStatus');
  const todayListItems = $('todayListItems');
  const btnTodayShowMore = $('btnTodayShowMore');

  function getHistoryDays() {
    const seen = new Set();
    const days = [];
    (state.history || []).forEach((h) => {
      if (h && h.day && !seen.has(h.day)) {
        seen.add(h.day);
        days.push(h.day);
      }
    });
    if (state.today && !seen.has(state.today)) days.unshift(state.today);
    days.sort((a, b) => (a < b ? 1 : a > b ? -1 : 0));
    return days;
  }

  function ensureTodaySelection() {
    const days = getHistoryDays();
    if (!days.length) {
      todaySelectedDay = '';
      todaySelectedId = null;
      return;
    }
    if (!todaySelectedDay || days.indexOf(todaySelectedDay) === -1) {
      todaySelectedDay = state.today && days.indexOf(state.today) !== -1 ? state.today : days[0];
    }
  }

  function getDayEntries(day) {
    return (state.history || []).filter((h) => h && h.day === day);
  }

  function getFilteredAllEntries() {
    const q = todaySearch.value.trim().toLowerCase();
    if (!q) return getDayEntries(todaySelectedDay);
    return (state.history || []).filter((h) =>
      String(h.text || '').toLowerCase().includes(q) ||
      String(h.day || '').toLowerCase().includes(q) ||
      String(h.time || '').toLowerCase().includes(q)
    );
  }

  function getSelectedTodayEntry() {
    const list = getDayEntries(todaySelectedDay);
    if (!list.length) return null;
    const found = list.find((h) => h.id === todaySelectedId);
    return found || list[0];
  }

  function renderTodayDetailOnly() {
    const entry = getSelectedTodayEntry();
    if (!entry) return;
    const failed = !!entry.failed;
    const canAgain = !!entry.again;
    const showSoundNote = !!entry.sound && !failed;
    todaySelectedTime.textContent = niceDay(entry.day) + (entry.time ? ' · ' + entry.time : '');
    todaySelectedText.textContent = entry.text;
    applySentenceSizeClass(todaySelectedText, entry.text);
    todaySelectedText.classList.toggle('is-failed', failed);
    $('todaySoundNote').hidden = !showSoundNote;
    if (failed) todayCorrectOpen = false;
    $('btnTodayCopy').hidden = failed;
    $('btnTodayCopyExact').hidden = failed || !entry.exact;
    $('btnTodayCorrect').hidden = failed;
    $('btnTodayTryAgain').hidden = !canAgain;
    $('btnTodayToNotes').hidden = failed;
    todayCorrectRow.hidden = !todayCorrectOpen;
    todayRetryBar.hidden = !(todayRetryOpen && canAgain);
    if (todayRetryOpen && canAgain) {
      renderRetryChoices(todayRetryChoices, entry.id, () => {
        todayRetryOpen = false;
        todayRetryBar.hidden = true;
        setStatus(todayStatus, 'Trying again…', 'today');
      });
    }
  }

  function renderTodayList() {
    const all = getFilteredAllEntries();
    const q = todaySearch.value.trim();
    const shown = all.slice(0, todayListLimit);

    if (shown.length && !shown.some((e) => e.id === todaySelectedId)) {
      todaySelectedId = shown[0].id;
    }

    $('todayListSummary').textContent = q
      ? (all.length + ' match' + (all.length === 1 ? '' : 'es') + ' across all days')
      : (all.length + ' dictation' + (all.length === 1 ? '' : 's'));

    clearEl(todayListItems);
    let lastDay = '';
    const frag = document.createDocumentFragment();

    shown.forEach((h) => {
      if (q && h.day !== lastDay) {
        lastDay = h.day;
        frag.appendChild(el('div', 'history-day-head', niceDay(h.day)));
      }
      const failed = !!h.failed;
      const canAgain = !!h.again;
      const showSoundNote = !!h.sound && !failed;
      const isOpen = h.id === todaySelectedId;

      const wrap = el('div', 'today-row');
      if (isOpen) {
        const openRow = el('div', 'today-row-open');
        openRow.appendChild(el('span', 'today-row-open-time tabular-nums', h.time || ''));

        const body = el('div', 'today-row-open-body');
        body.appendChild(el('p', 'today-open-text' + (failed ? ' is-failed' : ''), h.text));
        if (showSoundNote) {
          body.appendChild(el('p', 'hint-text', 'Written by this laptop. Try again asks your server for a better text.'));
        }

        if (todayListCorrectId === h.id && !failed) {
          const cCol = el('div', 'inline-col');
          cCol.style.width = '100%';
          const ta = el('textarea', 'field-textarea');
          ta.rows = 3;
          ta.value = h.text || '';
          ta.setAttribute('aria-label', 'Correct dictation text');
          const cBtns = el('div', 'btn-row');
          const bSave = el('button', 'btn btn-main', 'Save');
          bSave.type = 'button';
          bSave.addEventListener('click', () => {
            const val = ta.value.trim();
            if (val) {
              act('correctEntry', { id: h.id, text: val });
              showToast('Saved correction.', { bad: false });
            }
            todayListCorrectId = null;
            renderTodayList();
          });
          const bCancel = el('button', 'btn btn-normal', 'Cancel');
          bCancel.type = 'button';
          bCancel.addEventListener('click', () => {
            todayListCorrectId = null;
            renderTodayList();
          });
          cBtns.appendChild(bSave);
          cBtns.appendChild(bCancel);
          cCol.appendChild(ta);
          cCol.appendChild(cBtns);
          body.appendChild(cCol);
        } else if (todayListRetryId === h.id && canAgain) {
          const retryBar = el('div', 'inline-bar');
          retryBar.appendChild(el('span', 'bar-hint', 'Try again in:'));
          const choices = el('div', 'btn-row');
          renderRetryChoices(choices, h.id, () => {
            todayListRetryId = null;
            renderTodayList();
            showToast('Trying again…', { bad: false });
          });
          retryBar.appendChild(choices);
          const bClose = el('button', 'btn btn-normal', 'Close');
          bClose.type = 'button';
          bClose.addEventListener('click', () => {
            todayListRetryId = null;
            renderTodayList();
          });
          retryBar.appendChild(bClose);
          body.appendChild(retryBar);
        } else {
          const actions = el('div', 'btn-row');
          if (!failed) {
            const bCopy = el('button', 'btn btn-main', 'Copy');
            bCopy.type = 'button';
            bCopy.addEventListener('click', () => {
              act('copy', { text: h.text });
              showToast('Copied.', { bad: false });
            });
            const bCorr = el('button', 'btn btn-normal', 'Correct');
            bCorr.type = 'button';
            bCorr.addEventListener('click', () => {
              todayListCorrectId = h.id;
              todayListRetryId = null;
              renderTodayList();
            });
            actions.appendChild(bCopy);
            actions.appendChild(bCorr);
          }
          if (canAgain) {
            const bAgain = el('button', 'btn btn-normal', 'Try again');
            bAgain.type = 'button';
            bAgain.addEventListener('click', () => {
              todayListRetryId = h.id;
              todayListCorrectId = null;
              renderTodayList();
            });
            actions.appendChild(bAgain);
          }
          if (!failed) {
            const bNote = el('button', 'btn btn-normal', 'To notes');
            bNote.type = 'button';
            bNote.addEventListener('click', () => {
              act('toNotes', { text: h.text });
              showToast('Saved to Notes.', { bad: false });
            });
            actions.appendChild(bNote);
          }
          const bDel = el('button', 'btn btn-quiet btn-danger', 'Delete');
          bDel.type = 'button';
          bDel.addEventListener('click', () => deleteHistoryEntry(h));
          actions.appendChild(bDel);

          const showExact = !failed && !!h.exact;
          if (showExact || canAgain) {
            const mWrap = el('div', 'more-wrap');
            const mBtn = el('button', 'btn btn-quiet td-more-btn');
            mBtn.type = 'button';
            mBtn.setAttribute('aria-haspopup', 'menu');
            mBtn.setAttribute('aria-expanded', String(todayListMoreId === h.id));
            mBtn.appendChild(el('span', '', 'More'));
            mBtn.appendChild(svgIcon('chevronDown'));

            const mMenu = el('div', 'more-menu td-more-menu');
            mMenu.setAttribute('role', 'menu');
            mMenu.hidden = todayListMoreId !== h.id;

            mBtn.addEventListener('click', (e) => {
              e.stopPropagation();
              const willOpen = todayListMoreId !== h.id;
              closeAllMoreMenus();
              if (willOpen) {
                todayListMoreId = h.id;
                mMenu.hidden = false;
                mBtn.setAttribute('aria-expanded', 'true');
              }
            });

            if (showExact) {
              const exItem = el('button', 'more-item', 'Copy my exact words');
              exItem.type = 'button';
              exItem.setAttribute('role', 'menuitem');
              exItem.addEventListener('click', () => {
                closeAllMoreMenus();
                act('copyExact', { id: h.id });
                showToast('Exact words copied.', { bad: false });
              });
              mMenu.appendChild(exItem);
              if (canAgain) mMenu.appendChild(el('div', 'more-sep'));
            }
            if (canAgain) {
              (Array.isArray(state.modes) ? state.modes : []).forEach((m) => {
                const lItem = el('button', 'more-item', 'Try again in ' + m.name);
                lItem.type = 'button';
                lItem.setAttribute('role', 'menuitem');
                lItem.addEventListener('click', () => {
                  closeAllMoreMenus();
                  act('retry', { id: h.id, mode: m.id });
                  showToast('Trying again…', { bad: false });
                });
                mMenu.appendChild(lItem);
              });
            }
            mWrap.appendChild(mBtn);
            mWrap.appendChild(mMenu);
            actions.appendChild(mWrap);
          }

          body.appendChild(actions);
        }

        openRow.appendChild(body);
        wrap.appendChild(openRow);
      } else {
        const btn = el('button', 'today-row-btn');
        btn.type = 'button';
        btn.appendChild(el('span', 'entry-row-time tabular-nums', h.time || ''));
        btn.appendChild(el('span', 'entry-row-text' + (failed ? ' is-failed' : ''), h.text));
        btn.addEventListener('click', () => {
          todaySelectedId = h.id;
          todayListCorrectId = null;
          todayListRetryId = null;
          todayListMoreId = null;
          renderTodayList();
        });
        wrap.appendChild(btn);
      }
      frag.appendChild(wrap);
    });

    todayListItems.appendChild(frag);
    btnTodayShowMore.hidden = all.length <= todayListLimit;
    btnTodayShowMore.textContent = 'Show more (' + Math.max(0, all.length - todayListLimit) + ' left)';
  }

  function renderToday() {
    ensureTodaySelection();
    const days = getHistoryDays();
    const curDayIdx = days.indexOf(todaySelectedDay);

    if (document.activeElement !== todayDaySelect) {
      clearEl(todayDaySelect);
      days.forEach((d) => {
        const opt = document.createElement('option');
        opt.value = d;
        opt.textContent = niceDay(d);
        todayDaySelect.appendChild(opt);
      });
      if (todaySelectedDay) todayDaySelect.value = todaySelectedDay;
    }

    const searching = !!todaySearch.value.trim();
    $('todayHeading').textContent = searching ? 'Search' : (todaySelectedDay ? niceDay(todaySelectedDay) : 'Today');
    $('todayDateLabel').textContent = (!searching && todaySelectedDay && niceDay(todaySelectedDay) !== todaySelectedDay) ? new Date(todaySelectedDay + 'T12:00').toLocaleDateString('en-GB', { weekday: 'long', day: 'numeric', month: 'long', year: 'numeric' }) : '';
    $('btnDayOlder').disabled = searching || curDayIdx === -1 || curDayIdx >= days.length - 1;
    $('btnDayNewer').disabled = searching || curDayIdx <= 0;
    $('btnTodayUndo').hidden = !lastDeletedEntry;

    const showList = searching || todayViewMode === 'list';
    $('btnTodayViewMode').textContent = showList && !searching ? 'Focus' : 'List';
    $('btnTodayViewMode').disabled = searching;

    const allFiltered = getFilteredAllEntries();
    const dayEntries = getDayEntries(todaySelectedDay);

    if ((showList && !allFiltered.length) || (!showList && !dayEntries.length)) {
      $('todayClockStage').hidden = true;
      $('todayListStage').hidden = true;
      $('todayEmpty').hidden = false;
      if (searching) {
        $('todayEmptyText').textContent = 'Nothing found across your history.';
        $('btnTodayEmpty').textContent = 'Clear search';
      } else if (state.keepHistory === false) {
        $('todayEmptyText').textContent = 'History is turned off in Settings.';
        $('btnTodayEmpty').textContent = 'Open Settings';
      } else {
        $('todayEmptyText').textContent = 'No dictations for this day.';
        $('btnTodayEmpty').textContent = 'Speak';
      }
      return;
    }

    $('todayEmpty').hidden = true;
    if (showList) {
      $('todayClockStage').hidden = true;
      $('todayListStage').hidden = false;
      renderTodayList();
    } else {
      $('todayListStage').hidden = true;
      $('todayClockStage').hidden = false;
      const sel = getSelectedTodayEntry();
      if (sel) todaySelectedId = sel.id;
      renderTodayDetailOnly();
    }
  }

  $('btnTodayEmpty').addEventListener('click', () => {
    if (todaySearch.value.trim()) {
      todaySearch.value = '';
      todayListLimit = 40;
      renderToday();
    } else if (state.keepHistory === false) {
      goToPage(PAGE_ID_TO_IDX.settings);
      expandSettingsSection('more');
    } else {
      btnSpeak.click();
    }
  });

  $('btnDayOlder').addEventListener('click', () => {
    const days = getHistoryDays();
    const idx = days.indexOf(todaySelectedDay);
    if (idx !== -1 && idx < days.length - 1) {
      todaySelectedDay = days[idx + 1];
      todaySelectedId = null;
      todayCorrectOpen = false;
      todayListCorrectId = null;
      renderToday();
    }
  });

  $('btnDayNewer').addEventListener('click', () => {
    const days = getHistoryDays();
    const idx = days.indexOf(todaySelectedDay);
    if (idx > 0) {
      todaySelectedDay = days[idx - 1];
      todaySelectedId = null;
      todayCorrectOpen = false;
      todayListCorrectId = null;
      renderToday();
    }
  });

  todayDaySelect.addEventListener('change', () => {
    todaySelectedDay = todayDaySelect.value;
    todaySelectedId = null;
    todayCorrectOpen = false;
    todayListCorrectId = null;
    renderToday();
  });

  $('btnTodayViewMode').addEventListener('click', () => {
    todayViewMode = todayViewMode === 'list' ? 'focus' : 'list';
    todayListLimit = 40;
    renderToday();
  });

  todaySearch.addEventListener('input', () => {
    todayListLimit = 40;
    todayListCorrectId = null;
    todayListRetryId = null;
    renderToday();
  });

  btnTodayShowMore.addEventListener('click', () => {
    todayListLimit += 40;
    renderTodayList();
  });

  $('btnTodayCopy').addEventListener('click', () => {
    const entry = getSelectedTodayEntry();
    if (!entry) return;
    act('copy', { text: entry.text });
    setStatus(todayStatus, 'Copied', 'today');
  });

  $('btnTodayCopyExact').addEventListener('click', () => {
    const entry = getSelectedTodayEntry();
    if (!entry) return;
    act('copyExact', { id: entry.id });
    setStatus(todayStatus, 'Exact words copied', 'today');
  });

  $('btnTodayCorrect').addEventListener('click', () => {
    const entry = getSelectedTodayEntry();
    if (!entry) return;
    todayCorrectOpen = true;
    todayCorrectInput.value = entry.text || '';
    todayCorrectRow.hidden = false;
    todayCorrectInput.focus();
  });

  $('btnTodayCancelCorrect').addEventListener('click', () => {
    todayCorrectOpen = false;
    todayCorrectRow.hidden = true;
  });

  $('btnTodaySaveCorrect').addEventListener('click', () => {
    const entry = getSelectedTodayEntry();
    const val = todayCorrectInput.value.trim();
    if (entry && val) {
      act('correctEntry', { id: entry.id, text: val });
      setStatus(todayStatus, 'Saved correction', 'today');
    }
    todayCorrectOpen = false;
    todayCorrectRow.hidden = true;
  });

  $('btnTodayTryAgain').addEventListener('click', () => {
    todayRetryOpen = !todayRetryOpen;
    renderTodayDetailOnly();
  });

  $('btnCloseTodayRetry').addEventListener('click', () => {
    todayRetryOpen = false;
    todayRetryBar.hidden = true;
  });

  $('btnTodayToNotes').addEventListener('click', () => {
    const entry = getSelectedTodayEntry();
    if (!entry) return;
    act('toNotes', { text: entry.text });
    setStatus(todayStatus, 'Saved to Notes', 'today');
  });

  $('btnTodayDelete').addEventListener('click', () => {
    deleteHistoryEntry(getSelectedTodayEntry());
  });

  $('btnTodayUndo').addEventListener('click', () => {
    if (!lastDeletedEntry) return;
    const restore = lastDeletedEntry;
    lastDeletedEntry = null;
    act('restoreEntry', { entry: restore });
    renderHome();
    renderToday();
  });

  // ---------------- MEETINGS ----------------
  const meetingsOverview = $('meetingsOverview');
  const meetingsLive = $('meetingsLive');
  const meetingsFinished = $('meetingsFinished');
  const meetingOptionsPanel = $('meetingOptionsPanel');
  const btnMeetingOptions = $('btnMeetingOptions');
  const meetingFolderFilter = $('meetingFolderFilter');
  const meetingSearch = $('meetingSearch');
  const pastMeetingsList = $('pastMeetingsList');
  const askAllInput = $('askAllInput');
  const btnAskAll = $('btnAskAll');
  const btnClearAskAll = $('btnClearAskAll');
  const askAllResult = $('askAllResult');
  const askAllAnswer = $('askAllAnswer');
  const askAllPassages = $('askAllPassages');
  const askAllSources = $('askAllSources');
  const meetingTimerEl = $('meetingTimer');
  const liveMyNotes = $('liveMyNotes');
  const finTitleInput = $('finTitleInput');
  const finSummaryInput = $('finSummaryInput');
  const finNotesInput = $('finNotesInput');
  const finTranscriptLines = $('finTranscriptLines');
  const meetingStatusEl = $('meetingStatus');
  const missSheet = $('missSheet');
  const missBody = $('missBody');

  function startMeetingTimer() {
    if (meetingTimerInt) clearInterval(meetingTimerInt);
    const rec = state.recordingMeeting;
    meetingTimerEl.textContent = formatClock(rec ? rec.seconds : 0);
    meetingTimerInt = setInterval(() => {
      if (document.hidden) return;
      if (state.recordingMeeting && state.recordingMeeting.state === 'listening') {
        meetingTimerEl.textContent = formatClock((Date.now() - meetingStartedAt) / 1000);
      }
    }, 500);
  }

  function stopMeetingTimer() {
    if (meetingTimerInt) {
      clearInterval(meetingTimerInt);
      meetingTimerInt = null;
    }
  }

  function saveCurrentMeetingNow() {
    const m = state.meeting;
    if (!m || !m.id) return;
    const isLive = !!(m.running || (state.recordingMeeting && state.recordingMeeting.id === m.id && state.recordingMeeting.state === 'listening'));
    const title = (finTitleInput && m.id === lastMeetingId ? finTitleInput.value : m.title) || m.title || '';
    const summary = (finSummaryInput && m.id === lastMeetingId ? finSummaryInput.value : m.summary) || '';
    const notes = isLive
      ? liveMyNotes.value
      : (finNotesInput && m.id === lastMeetingId ? finNotesInput.value : m.notes) || '';
    act('saveMeeting', { id: m.id, title: title.trim() || m.title || 'Meeting', summary, notes });
  }

  function scheduleMeetingSave() {
    if (!state.meeting || !state.meeting.id) return;
    scheduleAutosave('meeting:' + state.meeting.id, saveCurrentMeetingNow);
  }

  function showMeetingsView(viewEl) {
    [meetingsOverview, meetingsLive, meetingsFinished].forEach((v) => v.classList.remove('active'));
    viewEl.classList.add('active');
  }

  function renderMeetingOptions() {
    const s = state.settings || {};
    const mo = state.meetingOptions || {};
    const langs = (state.lists && Array.isArray(state.lists.languages)) ? state.lists.languages : [];

    toggleSwitchBtn($('optMeetingPc'), s.meeting_pc);
    toggleSwitchBtn($('optMeetingSound'), s.meeting_sound);
    toggleSwitchBtn($('optSoundDrive'), s.sound_to_drive && mo.drive);
    $('optSoundDriveHint').textContent = mo.drive ? 'Then it is deleted from this PC. The text stays here.' : 'Connect Google Drive first.';
    $('optMeetingPc').disabled = !!(state.recordingMeeting && state.recordingMeeting.state === 'listening');
    toggleSwitchBtn($('optLearnVoice'), s.learn_voice);
    $('btnForgetVoice').hidden = !(s.learn_voice || mo.voiceKnown);
    $('optVoiceStatus').textContent = mo.voice || '';
    $('optVoiceStatus').hidden = !mo.voice;

    if (document.activeElement !== $('optAutoMeeting')) {
      $('optAutoMeeting').value = s.auto_meeting || 'off';
    }
    if (document.activeElement !== $('optNotesKind')) {
      $('optNotesKind').value = s.notes_kind || 'meeting';
    }
    if (document.activeElement !== $('optSummaryLang')) {
      clearEl($('optSummaryLang'));
      langs.forEach((lang) => {
        const name = typeof lang === 'string' ? lang : (lang.name || lang.id);
        const val = typeof lang === 'string' ? lang : (lang.id || lang.name);
        const opt = document.createElement('option');
        opt.value = val;
        opt.textContent = name;
        $('optSummaryLang').appendChild(opt);
      });
      if (s.summary_language) $('optSummaryLang').value = s.summary_language;
    }

    $('optTelegram').hidden = !mo.telegram;
    $('optTelegramRow').hidden = !mo.telegram;
    toggleSwitchBtn($('optTelegram'), s.telegram);
    $('optDrive').hidden = !mo.drive;
    $('optDriveRow').hidden = !mo.drive;
    toggleSwitchBtn($('optDrive'), s.drive);
    $('optDriveAll').hidden = !mo.drive;
    $('optDriveAllRow').hidden = !mo.drive;
    toggleSwitchBtn($('optDriveAll'), s.drive_all);
    $('btnMeetingDriveSetup').textContent = mo.drive ? 'Google Drive settings' : 'Connect Google Drive';
    $('optFolderPath').textContent = mo.folder ? ('Copy folder: ' + mo.folder) : 'No extra copy in a folder.';
    $('btnNoFolder').hidden = !mo.folder;
  }

  function renderMeetingsOverview() {
    renderMeetingOptions();
    meetingOptionsPanel.hidden = !meetingOptionsOpen;
    btnMeetingOptions.setAttribute('aria-expanded', String(meetingOptionsOpen));

    const rec = state.recordingMeeting;
    const banner = $('meetingRecordingBanner');
    if (rec && rec.state) {
      banner.hidden = false;
      $('meetingBannerText').textContent = (rec.status || ('Meeting ' + rec.state)) + (rec.problem ? (' — ' + rec.problem) : '');
      $('btnReturnLiveMeeting').hidden = !rec.id;
    } else {
      banner.hidden = true;
    }

    const startBtn = $('btnStartMeeting');
    if (rec && rec.state === 'listening') {
      startBtn.textContent = (state.meetingOptions || {}).canAsk ? 'Stop and summarise' : 'Stop notes';
    } else if (rec && (rec.state === 'starting' || rec.state === 'finishing' || rec.state === 'summing up')) {
      startBtn.textContent = rec.state === 'starting' ? 'Starting…' : rec.state === 'finishing' ? 'Finishing…' : 'Summarising…';
    } else {
      clearEl(startBtn);
      startBtn.appendChild(svgIcon('mic'));
      startBtn.appendChild(el('span', '', 'Start notes'));
    }
    startBtn.disabled = !!(rec && (rec.state === 'starting' || rec.state === 'finishing' || rec.state === 'summing up'));

    if (document.activeElement !== meetingFolderFilter) {
      clearEl(meetingFolderFilter);
      const allOpt = document.createElement('option');
      allOpt.value = '';
      allOpt.textContent = 'All folders';
      meetingFolderFilter.appendChild(allOpt);
      (state.folders || []).forEach((f) => {
        const opt = document.createElement('option');
        opt.value = f;
        opt.textContent = f;
        meetingFolderFilter.appendChild(opt);
      });
      meetingFolderFilter.value = meetingFolderValue;
    }

    const canAsk = !!(state.meetingOptions && state.meetingOptions.canAsk);
    btnAskAll.disabled = !canAsk || !!state.thinking;
    btnAskAll.textContent = state.thinking ? 'Thinking…' : 'Ask';
    btnAskAll.classList.toggle('is-busy', !!state.thinking);

    const list = Array.isArray(state.meetings) ? state.meetings : [];
    clearEl(pastMeetingsList);
    if (!list.length) {
      pastMeetingsList.hidden = true;
      $('meetingsEmpty').hidden = false;
      if (meetingSearchQuery || meetingFolderValue) {
        $('meetingsEmptyText').textContent = 'No matching meetings.';
        $('btnMeetingsEmpty').textContent = 'Clear search';
      } else {
        $('meetingsEmptyText').textContent = 'No meetings yet.';
        $('btnMeetingsEmpty').textContent = 'Start notes';
      }
      return;
    }
    pastMeetingsList.hidden = false;
    $('meetingsEmpty').hidden = true;
    list.forEach((m) => {
      const btn = el('button', 'past-row');
      btn.type = 'button';
      const main = el('div', 'past-row-main');
      main.appendChild(el('span', 'past-title', m.title || 'Untitled meeting'));
      const metaParts = [];
      if (m.day) metaParts.push(niceDay(m.day));
      if (m.time) metaParts.push(m.time);
      if (m.minutes !== undefined && m.minutes !== null) metaParts.push(Math.max(1, Number(m.minutes) || 1) + ' min');
      main.appendChild(el('span', 'past-meta tabular-nums', metaParts.join(' · ')));
      btn.appendChild(main);
      if (m.folder) btn.appendChild(el('span', 'past-folder', m.folder));
      btn.addEventListener('click', () => {
        act('openMeeting', { id: m.id });
      });
      pastMeetingsList.appendChild(btn);
    });
  }

  // The words being said right now; the accurate lines take their place a little later.
  function drawMeetingNow() {
    const box = $('liveNow');
    const listening = state.recordingMeeting && state.recordingMeeting.state === 'listening';
    box.parentElement.hidden = !listening || (state.settings || {}).live === false;
    box.textContent = meetingNow || 'Listening…';
    box.classList.toggle('is-waiting', !meetingNow);
    box.scrollTop = box.scrollHeight;
  }

  const soundTime = (s) => { const n = Math.floor(s || 0), h = Math.floor(n / 3600), m = Math.floor(n / 60) % 60; return (h ? h + ':' + String(m).padStart(2, '0') : m) + ':' + String(n % 60).padStart(2, '0'); };
  function drawSound() {
    if (!meetingSound) return;
    const total = Number.isFinite(meetingSound.duration) ? meetingSound.duration : 0;
    $('btnSoundPlay').textContent = meetingSound.paused ? 'Play' : 'Pause';
    $('soundAt').max = String(Math.max(1, Math.floor(total)));
    if (document.activeElement !== $('soundAt') || !meetingSound.paused) $('soundAt').value = String(Math.floor(meetingSound.currentTime));
    $('soundAt').setAttribute('aria-valuetext', soundTime(meetingSound.currentTime));
    $('soundTime').textContent = soundTime(meetingSound.currentTime) + ' / ' + soundTime(total);
  }
  function closeSound() {
    if (meetingSound) { meetingSound.pause(); meetingSound.removeAttribute('src'); meetingSound.load(); }
    meetingSound = null;
    meetingSoundId = '';
  }
  function openSound(m) {
    $('finSound').hidden = !m.sound;
    $('finNoSound').textContent = m.soundPlace || "The sound of this meeting wasn't saved.";
    $('btnSoundThere').hidden = !!m.sound || !m.soundPlace;
    $('btnSoundDrive').hidden = !/^On this PC/.test(m.soundPlace || '');
    if (!m.sound) { closeSound(); return; }
    if (meetingSoundId === m.id) return;
    closeSound();
    meetingSoundId = m.id;
    meetingSound = new Audio();
    meetingSound.preload = 'metadata';
    ['loadedmetadata', 'timeupdate', 'play', 'pause', 'ended', 'seeked'].forEach((e) => meetingSound.addEventListener(e, drawSound));
    const own = meetingSound;
    own.addEventListener('error', () => { if (own === meetingSound) $('soundTime').textContent = "Can't play it here"; });
    meetingSound.src = 'https://sound.lekhani.local/' + encodeURIComponent(m.id) + '.wav';
    drawSound();
  }
  function playFrom(seconds) {
    if (!meetingSound) return;
    meetingSound.currentTime = seconds;
    meetingSound.play().catch(() => {});
  }

  // The row above a transcript: everybody, or one person only. Returns whether the choice differs from what was drawn last.
  function renderWho(row, m, canRename) {
    const speakers = Array.isArray(m.speakers) ? m.speakers : [];
    if (shownVoice.id !== m.id || (shownVoice.who && !speakers.includes(shownVoice.who))) shownVoice = { id: m.id, who: '', drawn: null };
    row.hidden = speakers.length < 2 && !speakers.some((s) => s !== 'You');
    const key = JSON.stringify([m.id, speakers, shownVoice.who]);
    const changed = shownVoice.drawn !== shownVoice.who;
    shownVoice.drawn = shownVoice.who;
    if (row.dataset.key === key) return changed; // keeps the keyboard focus while new lines arrive
    const focused = row.contains(document.activeElement) ? document.activeElement.dataset.who : undefined;
    row.dataset.key = key;
    clearEl(row);
    const group = el('div', 'segmented');
    group.setAttribute('role', 'group');
    group.setAttribute('aria-label', 'Whose words to show');
    ['', ...speakers].forEach((who) => {
      const b = el('button', 'seg-btn', who || 'All');
      b.type = 'button';
      b.dataset.who = who;
      b.setAttribute('aria-pressed', String(shownVoice.who === who));
      b.addEventListener('click', () => {
        shownVoice.who = who;
        if (state.meeting && state.meeting.id === m.id) renderMeetings();
      });
      group.appendChild(b);
      if (focused === who) setTimeout(() => b.focus(), 0);
    });
    row.appendChild(group);
    if (shownVoice.who && canRename) {
      const b = el('button', 'btn btn-quiet', 'Rename ' + shownVoice.who);
      b.type = 'button';
      b.addEventListener('click', () => {
        row.after($('speakerRenameBar'));
        openSpeakerRename(m.id, shownVoice.who);
      });
      row.appendChild(b);
    }
    return changed;
  }

  // Like a chat: you on the right, everybody else on the left, each with a colour of their own.
  const isMe = (who) => /^(you|me)$/i.test(who);
  function drawTranscript(box, lines, canPlay) {
    clearEl(box);
    const shown = shownVoice.who ? lines.filter((ln) => ln.who === shownVoice.who) : lines;
    if (!shown.length) {
      box.appendChild(el('p', 'hint-text', 'No transcript lines yet.'));
      return;
    }
    const frag = document.createDocumentFragment();
    const others = [...new Set(lines.map((ln) => String(ln.who || '')))].filter((w) => !isMe(w));
    let before = null;
    shown.forEach((ln) => {
      const who = String(ln.who || '');
      const row = el('div', 'transcript-row' + (isMe(who) ? ' is-you' : '') + (who === before ? ' is-more' : ''));
      const name = el('span', 'transcript-who', who);
      if (!isMe(who)) name.dataset.voice = String(others.indexOf(who) % 5);
      row.appendChild(name); // hidden from the eye when the same person goes on, still read aloud
      before = who;
      const meta = el('div', 'transcript-meta');
      if (ln.at && canPlay) {
        const at = el('button', 'transcript-at is-play tabular-nums', ln.at);
        at.type = 'button';
        at.title = 'Hear it from here';
        at.addEventListener('click', () => playFrom(ln.sec || 0));
        meta.appendChild(at);
      } else if (ln.at) meta.appendChild(el('span', 'transcript-at tabular-nums', ln.at));
      const said = el('div', 'transcript-said');
      said.appendChild(el('span', 'transcript-text', ln.text || ''));
      said.appendChild(meta);
      row.appendChild(said);
      frag.appendChild(row);
    });
    box.appendChild(frag);
  }

  function openSpeakerRename(meetingId, oldName) {
    meetingRenameTarget = { id: meetingId, old: oldName };
    $('speakerRenameLabel').textContent = 'Rename "' + oldName + '" to:';
    $('speakerRenameInput').value = oldName.startsWith('Speaker ') || oldName === 'Others' ? '' : oldName;
    $('speakerRenameBar').hidden = false;
    $('speakerRenameInput').focus();
  }

  function renderMeetingsLive(m) {
    const rec = state.recordingMeeting;
    const recState = rec && rec.state ? rec.state : (m.running ? 'listening' : '');
    const isListening = recState === 'listening';

    if (isListening) {
      if (!meetingTimerInt) {
        meetingStartedAt = Date.now() - (Number(rec ? rec.seconds : 0) || 0) * 1000;
        startMeetingTimer();
      }
    } else {
      stopMeetingTimer();
    }

    const fallbackStatus = recState === 'starting' ? 'Starting…'
      : recState === 'finishing' ? 'Writing down the last words…'
      : recState === 'summing up' ? 'Writing the summary…'
      : 'Listening';
    $('meetingLiveStatus').textContent = (rec && rec.status) ? rec.status : fallbackStatus;
    meetingTimerEl.hidden = !isListening;

    const problem = rec && rec.problem ? rec.problem : '';
    $('meetingProblemBar').hidden = !problem;
    $('meetingProblemText').textContent = problem;

    $('btnStopMeeting').hidden = !isListening;
    $('btnStopMeeting').textContent = (state.meetingOptions || {}).canAsk ? 'Stop and summarise' : 'Stop notes';
    $('btnMissSummary').hidden = !isListening;
    $('btnMissSummary').disabled = !!(state.thinking || !(state.meetingOptions && state.meetingOptions.canAsk));
    if (!isListening) {
      missChoicesOpen = false;
      $('btnMissSummary').setAttribute('aria-expanded', 'false');
    }
    $('missChoicesBar').hidden = !isListening || !missChoicesOpen;
    $('btnLiveBack').hidden = false;
    $('btnLiveBack').disabled = false;

    const lines = Array.isArray(m.lines) ? m.lines : [];
    const box = $('liveLines');
    const shownChanged = renderWho($('liveWho'), m);
    const atEnd = shownChanged || box.scrollTop >= box.scrollHeight - box.clientHeight - 16;
    drawTranscript(box, lines);
    drawMeetingNow();
    if (atEnd) box.scrollTop = box.scrollHeight;

    if (document.activeElement !== liveMyNotes && !hasPendingAutosave('meeting:' + m.id)) {
      liveMyNotes.value = m.notes || '';
    }

    missSheet.hidden = !missSheetOpen;
    missSheet.setAttribute('aria-hidden', String(!missSheetOpen));
  }

  function renderMeetingsFinished(m) {
    stopMeetingTimer();
    const saveKey = 'meeting:' + m.id;
    if (m.id !== lastMeetingId) {
      lastMeetingId = m.id;
      activeMeetingTab = m.summary ? 'summary' : 'transcript';
      meetingFolderBarOpen = false;
      meetingAgainOpen = false;
      meetingAskOpen = false;
      meetingMoreOpen = false;
      meetingRenameTarget = null;
      $('speakerRenameBar').hidden = true;
    }

    if (document.activeElement !== finTitleInput && !hasPendingAutosave(saveKey)) {
      finTitleInput.value = m.title || '';
    }
    const metaParts = [];
    if (m.day) metaParts.push(niceDay(m.day));
    if (m.time) metaParts.push(m.time);
    if (m.minutes !== undefined && m.minutes !== null) metaParts.push(Math.max(1, Number(m.minutes) || 1) + ' min');
    if (m.folder) metaParts.push(m.folder);
    if (Array.isArray(m.speakers) && m.speakers.length) metaParts.push(m.speakers.join(', '));
    $('finMeta').textContent = metaParts.join(' · ');

    if (!meetingsFinished.contains($('speakerRenameBar'))) $('finWho').after($('speakerRenameBar'));
    $('speakerRenameBar').hidden = !meetingRenameTarget;

    $('meetingFolderBar').hidden = !meetingFolderBarOpen;
    if (meetingFolderBarOpen) {
      const chips = $('meetingFolderChips');
      clearEl(chips);
      (state.folders || []).forEach((f) => {
        const b = el('button', 'btn ' + (m.folder === f ? 'btn-main' : 'btn-normal'), f);
        b.type = 'button';
        b.addEventListener('click', () => {
          act('meetingFolder', { id: m.id, name: f });
          meetingFolderBarOpen = false;
          $('meetingFolderBar').hidden = true;
        });
        chips.appendChild(b);
      });
    }

    document.querySelectorAll('.fin-tab').forEach((t) => {
      const isAct = t.dataset.mtab === activeMeetingTab;
      t.classList.toggle('active', isAct);
      t.setAttribute('aria-selected', String(isAct));
    });
    $('mtabSummary').hidden = activeMeetingTab !== 'summary';
    $('mtabNotes').hidden = activeMeetingTab !== 'notes';
    $('mtabTranscript').hidden = activeMeetingTab !== 'transcript';

    if (document.activeElement !== finSummaryInput && !hasPendingAutosave(saveKey)) {
      finSummaryInput.value = m.summary || '';
    }
    if (document.activeElement !== finNotesInput && !hasPendingAutosave(saveKey)) {
      finNotesInput.value = m.notes || '';
    }

    const tScroll = finTranscriptLines.scrollTop;
    const shownChanged = renderWho($('finWho'), m, true);
    openSound(m);
    drawTranscript(finTranscriptLines, Array.isArray(m.lines) ? m.lines : [], !!m.sound);
    finTranscriptLines.scrollTop = shownChanged ? 0 : tScroll;

    $('meetingAgainBar').hidden = !meetingAgainOpen;
    if (meetingAgainOpen) {
      const choices = $('meetingAgainChoices');
      clearEl(choices);
      const langs = Array.isArray(m.languages) && m.languages.length
        ? m.languages
        : (state.lists && Array.isArray(state.lists.languages) ? state.lists.languages : []);
      langs.forEach((lang) => {
        const name = typeof lang === 'string' ? lang : (lang.name || lang.id);
        const val = typeof lang === 'string' ? lang : (lang.id || lang.name);
        const b = el('button', 'btn btn-normal', name);
        b.type = 'button';
        b.addEventListener('click', () => {
          flushAutosave(saveKey);
          act('meetingAgain', { id: m.id, language: val });
          meetingAgainOpen = false;
          $('meetingAgainBar').hidden = true;
          setStatus(meetingStatusEl, 'Writing summary…', 'meeting');
        });
        choices.appendChild(b);
      });
      const defBtn = el('button', 'btn btn-normal', 'Use summary settings');
      defBtn.type = 'button';
      defBtn.addEventListener('click', () => {
        flushAutosave(saveKey);
        act('meetingAgain', { id: m.id, language: '' });
        meetingAgainOpen = false;
        $('meetingAgainBar').hidden = true;
        setStatus(meetingStatusEl, 'Writing summary…', 'meeting');
      });
      choices.appendChild(defBtn);
    }

    const canAsk = !!(state.meetingOptions && state.meetingOptions.canAsk);
    const busy = !!state.thinking;
    $('btnMeetingAgain').disabled = !canAsk || busy;
    $('btnMeetingAsk').disabled = !canAsk || busy;
    $('btnMeetingAskGo').disabled = !canAsk || busy;
    $('btnMeetingAskGo').textContent = busy ? 'Thinking…' : 'Ask';
    $('btnMeetingDelete').disabled = busy;
    $('btnMeetingTelegram').hidden = !(state.meetingOptions && state.meetingOptions.telegram);
    $('btnMeetingDrive').textContent = (state.meetingOptions && state.meetingOptions.drive) ? 'Save to Drive' : 'Connect Drive';
    $('meetingAskRow').hidden = !meetingAskOpen;
    $('meetingMoreMenu').hidden = !meetingMoreOpen;
    $('btnMeetingMore').setAttribute('aria-expanded', String(meetingMoreOpen));
  }

  function renderMeetings() {
    const m = state.meeting;
    if (!m || m.running) closeSound();
    if (!m) {
      stopMeetingTimer();
      showMeetingsView(meetingsOverview);
      renderMeetingsOverview();
      return;
    }
    const rec = state.recordingMeeting;
    const isRecForThis = !!(rec && rec.id === m.id && (rec.state === 'starting' || rec.state === 'listening' || rec.state === 'finishing' || rec.state === 'summing up'));
    const isLive = !!(m.running || isRecForThis);
    if (isLive) {
      showMeetingsView(meetingsLive);
      renderMeetingsLive(m);
    } else {
      showMeetingsView(meetingsFinished);
      renderMeetingsFinished(m);
    }
  }

  // Meeting listeners
  btnMeetingOptions.addEventListener('click', () => {
    meetingOptionsOpen = !meetingOptionsOpen;
    meetingOptionsPanel.hidden = !meetingOptionsOpen;
    btnMeetingOptions.setAttribute('aria-expanded', String(meetingOptionsOpen));
  });

  $('btnStartMeeting').addEventListener('click', () => {
    const rec = state.recordingMeeting;
    if (rec && rec.state === 'listening') act('meetingStop');
    else act('meetingStart');
  });

  $('btnReturnLiveMeeting').addEventListener('click', () => {
    if (state.recordingMeeting && state.recordingMeeting.id) {
      act('openMeeting', { id: state.recordingMeeting.id });
    }
  });

  $('btnMeetingsEmpty').addEventListener('click', () => {
    if (meetingSearchQuery || meetingFolderValue) {
      meetingSearchQuery = '';
      meetingFolderValue = '';
      meetingSearch.value = '';
      meetingFolderFilter.value = '';
      act('searchMeetings', { text: '', folder: '' });
    } else {
      act('meetingStart');
    }
  });

  meetingSearch.addEventListener('input', () => {
    meetingSearchQuery = meetingSearch.value.trim();
    if (meetingSearchTimer) clearTimeout(meetingSearchTimer);
    meetingSearchTimer = setTimeout(() => {
      act('searchMeetings', { text: meetingSearchQuery, folder: meetingFolderValue });
    }, 240);
  });

  meetingFolderFilter.addEventListener('change', () => {
    meetingFolderValue = meetingFolderFilter.value;
    act('searchMeetings', { text: meetingSearchQuery, folder: meetingFolderValue });
  });

  $('optSoundDrive').addEventListener('click', () => {
    if ((state.meetingOptions || {}).drive) act('set', { name: 'sound_to_drive', value: !state.settings.sound_to_drive });
    else act('driveSetup');
  });
  $('optMeetingSound').addEventListener('click', () => act('set', { name: 'meeting_sound', value: !state.settings.meeting_sound }));
  $('optMeetingPc').addEventListener('click', () => act('set', { name: 'meeting_pc', value: !state.settings.meeting_pc }));
  $('optLearnVoice').addEventListener('click', () => act('set', { name: 'learn_voice', value: !state.settings.learn_voice }));
  $('btnForgetVoice').addEventListener('click', () => {
    openConfirm('Delete my voice?', 'What was learned about your voice is deleted and this switches off.', 'Delete my voice', () => {
      act('forgetVoice');
    });
  });
  $('optAutoMeeting').addEventListener('change', (e) => act('set', { name: 'auto_meeting', value: e.target.value }));
  $('optSummaryLang').addEventListener('change', (e) => act('set', { name: 'summary_language', value: e.target.value }));
  $('optNotesKind').addEventListener('change', (e) => act('set', { name: 'notes_kind', value: e.target.value }));
  $('optTelegram').addEventListener('click', () => act('set', { name: 'telegram', value: !state.settings.telegram }));
  $('optDrive').addEventListener('click', () => act('set', { name: 'drive', value: !state.settings.drive }));
  $('optDriveAll').addEventListener('click', () => act('set', { name: 'drive_all', value: !state.settings.drive_all }));
  $('btnMeetingDriveSetup').addEventListener('click', () => act('driveSetup'));
  $('btnChooseFolder').addEventListener('click', () => act('chooseFolder'));
  $('btnNoFolder').addEventListener('click', () => act('noFolder'));

  function runAskAll() {
    const q = askAllInput.value.trim();
    if (!q || state.thinking) return;
    askAllAnswer.textContent = 'Looking through your meetings…';
    askAllPassages.hidden = true;
    clearEl(askAllSources);
    askAllResult.hidden = false;
    btnClearAskAll.hidden = false;
    act('askAll', { question: q, folder: meetingFolderValue });
  }
  btnAskAll.addEventListener('click', runAskAll);
  askAllInput.addEventListener('keydown', (e) => {
    if (e.key === 'Enter') runAskAll();
  });
  btnClearAskAll.addEventListener('click', () => {
    askAllResult.hidden = true;
    btnClearAskAll.hidden = true;
    askAllAnswer.textContent = '';
    askAllPassages.value = '';
    clearEl(askAllSources);
  });

  $('btnLiveBack').addEventListener('click', () => {
    flushAllAutosaves();
    act('openMeeting', { id: '' });
  });
  $('btnStopMeeting').addEventListener('click', () => {
    flushAllAutosaves();
    act('meetingStop');
  });
  $('btnMissSummary').addEventListener('click', () => {
    missChoicesOpen = !missChoicesOpen;
    $('missChoicesBar').hidden = !missChoicesOpen;
    $('btnMissSummary').setAttribute('aria-expanded', String(missChoicesOpen));
  });
  $('btnCancelMissChoices').addEventListener('click', () => {
    missChoicesOpen = false;
    $('missChoicesBar').hidden = true;
    $('btnMissSummary').setAttribute('aria-expanded', 'false');
  });
  document.querySelectorAll('[data-miss]').forEach((btn) => {
    btn.addEventListener('click', () => {
      const mins = Number(btn.dataset.miss);
      missChoicesOpen = false;
      $('missChoicesBar').hidden = true;
      $('btnMissSummary').setAttribute('aria-expanded', 'false');
      missBody.textContent = 'Reading what was said…';
      missSheetOpen = true;
      missSheet.hidden = false;
      missSheet.setAttribute('aria-hidden', 'false');
      act('missed', { minutes: mins });
    });
  });
  $('btnCloseMiss').addEventListener('click', () => {
    missSheetOpen = false;
    missSheet.hidden = true;
    missSheet.setAttribute('aria-hidden', 'true');
  });
  liveMyNotes.addEventListener('input', scheduleMeetingSave);

  function commitSpeakerRename() {
    if (!meetingRenameTarget) return;
    const nextName = $('speakerRenameInput').value.trim();
    if (nextName && nextName !== meetingRenameTarget.old) {
      if (shownVoice.who === meetingRenameTarget.old) shownVoice.who = nextName; // stay with the same person
      act('renameSpeaker', { id: meetingRenameTarget.id, old: meetingRenameTarget.old, new: nextName });
    }
    meetingRenameTarget = null;
    $('speakerRenameBar').hidden = true;
  }
  $('btnSaveSpeakerRename').addEventListener('click', commitSpeakerRename);
  $('speakerRenameInput').addEventListener('keydown', (e) => {
    if (e.key === 'Enter') commitSpeakerRename();
  });
  $('btnCancelSpeakerRename').addEventListener('click', () => {
    meetingRenameTarget = null;
    $('speakerRenameBar').hidden = true;
  });

  $('btnMeetingBack').addEventListener('click', () => {
    flushAllAutosaves();
    closeAllMoreMenus();
    act('openMeeting', { id: '' });
  });
  $('btnMeetingFolder').addEventListener('click', () => {
    meetingFolderBarOpen = !meetingFolderBarOpen;
    if (meetingFolderBarOpen && state.meeting) {
      $('meetingFolderInput').value = state.meeting.folder || '';
      renderMeetingsFinished(state.meeting);
      $('meetingFolderInput').focus();
    } else {
      $('meetingFolderBar').hidden = true;
    }
  });
  $('btnSaveMeetingFolder').addEventListener('click', () => {
    if (!state.meeting) return;
    act('meetingFolder', { id: state.meeting.id, name: $('meetingFolderInput').value.trim() });
    meetingFolderBarOpen = false;
    $('meetingFolderBar').hidden = true;
  });
  $('btnClearMeetingFolder').addEventListener('click', () => {
    if (!state.meeting) return;
    act('meetingFolder', { id: state.meeting.id, name: '' });
    meetingFolderBarOpen = false;
    $('meetingFolderBar').hidden = true;
  });
  $('btnCloseMeetingFolder').addEventListener('click', () => {
    meetingFolderBarOpen = false;
    $('meetingFolderBar').hidden = true;
  });
  document.querySelectorAll('.fin-tab').forEach((tab) => {
    tab.addEventListener('click', () => {
      activeMeetingTab = tab.dataset.mtab;
      if (state.meeting) renderMeetingsFinished(state.meeting);
    });
  });
  finTitleInput.addEventListener('input', scheduleMeetingSave);
  finSummaryInput.addEventListener('input', scheduleMeetingSave);
  finNotesInput.addEventListener('input', scheduleMeetingSave);

  $('btnMeetingMore').addEventListener('click', (e) => {
    e.stopPropagation();
    const wasOpen = meetingMoreOpen;
    closeAllMoreMenus();
    meetingMoreOpen = !wasOpen;
    $('meetingMoreMenu').hidden = !meetingMoreOpen;
    $('btnMeetingMore').setAttribute('aria-expanded', String(meetingMoreOpen));
  });

  $('btnSoundPlay').addEventListener('click', () => {
    if (!meetingSound) return;
    if (meetingSound.paused) meetingSound.play().catch(() => {}); else meetingSound.pause();
  });
  $('soundAt').addEventListener('input', () => { if (meetingSound) meetingSound.currentTime = Number($('soundAt').value); });
  $('btnSoundDrive').addEventListener('click', () => { if (state.meeting) act('soundToDrive', { id: state.meeting.id }); });
  $('btnSoundThere').addEventListener('click', () => { if (state.meeting) act('meetingSound', { id: state.meeting.id }); });
  $('btnSoundFolder').addEventListener('click', () => { if (state.meeting) act('meetingSound', { id: state.meeting.id }); });
  $('btnMeetingCopy').addEventListener('click', () => {
    if (!state.meeting) return;
    act('meetingCopy', { id: state.meeting.id });
    setStatus(meetingStatusEl, 'Copied', 'meeting');
  });
  [['btnCopyTranscript', 'text', 'Transcript copied'], ['btnCopyForAi', 'ai', 'Copied. Paste it into ChatGPT or Claude']].forEach(([id, kind, done]) => {
    $(id).addEventListener('click', () => {
      if (!state.meeting) return;
      act('meetingCopy', { id: state.meeting.id, for: kind });
      setStatus(meetingStatusEl, done, 'meeting');
    });
  });
  $('btnMeetingSaveFile').addEventListener('click', () => {
    if (!state.meeting) return;
    flushAllAutosaves();
    act('meetingExport', { id: state.meeting.id });
  });
  $('btnMeetingAgain').addEventListener('click', () => {
    closeAllMoreMenus();
    meetingAgainOpen = !meetingAgainOpen;
    if (state.meeting) renderMeetingsFinished(state.meeting);
  });
  $('btnCloseMeetingAgain').addEventListener('click', () => {
    meetingAgainOpen = false;
    $('meetingAgainBar').hidden = true;
  });
  $('btnMeetingDrive').addEventListener('click', () => {
    closeAllMoreMenus();
    if (!state.meeting) return;
    if (state.meetingOptions && state.meetingOptions.drive) {
      flushAllAutosaves();
      act('meetingDrive', { id: state.meeting.id });
    } else {
      act('driveSetup');
    }
  });
  $('btnMeetingTelegram').addEventListener('click', () => {
    closeAllMoreMenus();
    if (!state.meeting) return;
    flushAllAutosaves();
    act('meetingTelegram', { id: state.meeting.id });
  });
  $('btnMeetingAsk').addEventListener('click', () => {
    closeAllMoreMenus();
    meetingAskOpen = !meetingAskOpen;
    $('meetingAskRow').hidden = !meetingAskOpen;
    if (meetingAskOpen) $('meetingAskInput').focus();
  });
  $('btnMeetingAskClose').addEventListener('click', () => {
    meetingAskOpen = false;
    $('meetingAskRow').hidden = true;
  });
  function runMeetingAsk() {
    if (!state.meeting || state.thinking) return;
    const q = $('meetingAskInput').value.trim();
    if (!q) return;
    $('meetingAskAnswer').textContent = 'Reading the meeting…';
    $('meetingAnswerBox').hidden = false;
    act('ask', { id: state.meeting.id, question: q });
  }
  $('btnMeetingAskGo').addEventListener('click', runMeetingAsk);
  $('meetingAskInput').addEventListener('keydown', (e) => {
    if (e.key === 'Enter') runMeetingAsk();
  });
  $('btnClearMeetingAnswer').addEventListener('click', () => {
    $('meetingAnswerBox').hidden = true;
    $('meetingAskAnswer').textContent = '';
  });
  $('btnMeetingDelete').addEventListener('click', () => {
    closeAllMoreMenus();
    if (!state.meeting) return;
    const m = state.meeting;
    openConfirm('Delete this meeting?', '"' + (m.title || 'Untitled meeting') + '" with its transcript and notes is deleted for good.', 'Delete', () => {
      delete autosavers['meeting:' + m.id];
      act('deleteMeeting', { id: m.id });
    });
  });

  // ---------------- NOTES (list left, inline editor right) ----------------
  const notesSearch = $('notesSearch');
  const notesSplit = $('notesSplit');
  const notesPileStage = $('notesPileStage');
  const noteEditorOverlay = $('noteEditorOverlay');
  const noteEditTitle = $('noteEditTitle');
  const noteEditDate = $('noteEditDate');
  const noteEditBody = $('noteEditBody');
  const noteEditorStatus = $('noteEditorStatus');

  function getFilteredNotes() {
    const q = noteSearchQuery.trim().toLowerCase();
    const list = Array.isArray(state.notes) ? state.notes : [];
    if (!q) return list;
    return list.filter((n) => String(n.text || '').toLowerCase().includes(q));
  }

  function showNoteInEditor(id, opts) {
    const o = opts || {};
    const note = (state.notes || []).find((n) => n.id === id);
    if (!note) {
      activeNoteId = null;
      noteEditorOverlay.hidden = true;
      noteEditorOverlay.setAttribute('aria-hidden', 'true');
      return;
    }
    const alreadySame = activeNoteId === id;
    activeNoteId = id;
    if (!alreadySame || (!state.noteTalking && state.phase !== 'note')) {
      const saveKey = 'note:' + note.id;
      if (!hasPendingAutosave(saveKey) && (o.force || (document.activeElement !== noteEditTitle && document.activeElement !== noteEditBody))) {
        const parts = splitNoteText(note.text);
        noteEditTitle.value = parts.title;
        noteEditBody.value = parts.body;
      }
    }
    noteEditDate.textContent = note.time || '';
    noteEditorOverlay.hidden = false;
    noteEditorOverlay.setAttribute('aria-hidden', 'false');
    if (o.focusBody) {
      noteEditBody.focus();
      try {
        const end = noteEditBody.value.length;
        noteEditBody.setSelectionRange(end, end);
      } catch (_) {}
    } else if (o.focusTitle) {
      noteEditTitle.focus();
    }
  }

  function renderNotes() {
    $('btnNoteUndo').hidden = !lastDeletedNote;
    const talkLabel = state.noteTalking ? 'Stop speaking' : 'Speak a note';
    clearEl($('btnSpeakNote'));
    $('btnSpeakNote').appendChild(svgIcon('mic'));
    $('btnSpeakNote').appendChild(el('span', '', talkLabel));
    $('btnNoteSheetSpeak').textContent = talkLabel;

    const list = getFilteredNotes();
    if (awaitingNewNote || awaitingNewNoteForTalk) {
      const added = (state.notes || []).find((n) => !prevNoteIds.has(n.id));
      if (added) {
        const shouldTalk = awaitingNewNoteForTalk;
        awaitingNewNote = false;
        awaitingNewNoteForTalk = false;
        activeNoteId = added.id;
        setTimeout(() => {
          showNoteInEditor(added.id, { focusBody: shouldTalk, focusTitle: !shouldTalk, force: true });
          renderNotes();
          if (shouldTalk) waitForBodyFocusAndTalk(added.id);
        }, 0);
      }
    }

    clearEl(notesPileStage);
    if (!list.length) {
      notesSplit.hidden = true;
      noteEditorOverlay.hidden = true;
      noteEditorOverlay.setAttribute('aria-hidden', 'true');
      $('notesEmpty').hidden = false;
      if (noteSearchQuery) {
        $('notesEmptyText').textContent = 'Nothing found in your notes.';
        $('btnNotesEmpty').textContent = 'Clear search';
      } else {
        $('notesEmptyText').textContent = 'No notes yet.';
        $('btnNotesEmpty').textContent = 'New note';
      }
      return;
    }

    $('notesEmpty').hidden = true;
    notesSplit.hidden = false;

    if (!activeNoteId || !list.some((n) => n.id === activeNoteId)) {
      activeNoteId = list[0].id;
    }

    const frag = document.createDocumentFragment();
    list.forEach((n) => {
      const parts = splitNoteText(n.text);
      const titleTrim = parts.title.trim();
      const bodyTrim = parts.body.trim();
      const isSel = n.id === activeNoteId;
      const btn = el('button', 'note-sheet' + (isSel ? ' is-selected' : ''));
      btn.type = 'button';
      btn.setAttribute('aria-current', String(isSel));
      const top = el('div', 'note-sheet-top');
      top.appendChild(el('span', 'note-sheet-title', titleTrim || 'Untitled note'));
      if (n.time) top.appendChild(el('span', 'note-sheet-time tabular-nums', n.time.slice(11, 16) || n.time));
      btn.appendChild(top);
      btn.appendChild(el('p', 'note-sheet-preview', bodyTrim || 'Empty note'));
      btn.addEventListener('click', () => {
        if (activeNoteId && activeNoteId !== n.id) flushAutosave('note:' + activeNoteId);
        showNoteInEditor(n.id, { force: true });
        renderNotes();
      });
      frag.appendChild(btn);
    });
    notesPileStage.appendChild(frag);

    if (activeNoteId !== null && !state.noteTalking && state.phase !== 'note') {
      showNoteInEditor(activeNoteId);
    }
  }

  function waitForBodyFocusAndTalk(noteId) {
    let attempts = 0;
    function tryStart() {
      noteEditBody.focus();
      try {
        const end = noteEditBody.value.length;
        noteEditBody.setSelectionRange(end, end);
      } catch (_) {}
      if (document.activeElement === noteEditBody || attempts >= 10) {
        act('noteTalk', { id: noteId || '' });
        return;
      }
      attempts++;
      setTimeout(tryStart, 25);
    }
    requestAnimationFrame(tryStart);
  }

  function triggerSpeakNote() {
    if (state.noteTalking) {
      act('noteTalk', { id: activeNoteId || '' });
      return;
    }
    if (activeNoteId !== null) {
      flushAutosave('note:' + activeNoteId);
      waitForBodyFocusAndTalk(activeNoteId);
    } else {
      awaitingNewNoteForTalk = true;
      prevNoteIds = new Set((state.notes || []).map((n) => n.id));
      act('newNote', { text: '' });
    }
  }

  function saveActiveNoteNow() {
    if (activeNoteId === null) return;
    const text = joinNoteText(noteEditTitle.value, noteEditBody.value);
    act('saveNote', { id: activeNoteId, text });
  }

  function scheduleNoteSave() {
    if (activeNoteId === null) return;
    scheduleAutosave('note:' + activeNoteId, saveActiveNoteNow);
  }

  notesSearch.addEventListener('input', () => {
    noteSearchQuery = notesSearch.value;
    renderNotes();
  });

  $('btnNotesEmpty').addEventListener('click', () => {
    if (noteSearchQuery) {
      noteSearchQuery = '';
      notesSearch.value = '';
      renderNotes();
    } else {
      awaitingNewNote = true;
      prevNoteIds = new Set((state.notes || []).map((n) => n.id));
      act('newNote', { text: '' });
    }
  });

  $('btnNewNote').addEventListener('click', () => {
    awaitingNewNote = true;
    prevNoteIds = new Set((state.notes || []).map((n) => n.id));
    act('newNote', { text: '' });
  });

  $('btnSpeakNote').addEventListener('click', triggerSpeakNote);

  noteEditTitle.addEventListener('input', scheduleNoteSave);
  noteEditBody.addEventListener('input', scheduleNoteSave);

  $('btnNoteDone').addEventListener('click', () => {
    if (activeNoteId === null) return;
    const flushed = flushAutosave('note:' + activeNoteId);
    if (!flushed) {
      const note = (state.notes || []).find((n) => n.id === activeNoteId);
      const nextText = joinNoteText(noteEditTitle.value, noteEditBody.value);
      if (note && note.text !== nextText) saveActiveNoteNow();
    }
    setStatus(noteEditorStatus, 'Saved', 'note');
  });

  $('btnNoteSheetSpeak').addEventListener('click', triggerSpeakNote);

  $('btnNoteCopy').addEventListener('click', () => {
    act('copy', { text: joinNoteText(noteEditTitle.value, noteEditBody.value) });
    setStatus(noteEditorStatus, 'Copied', 'note');
  });

  $('btnNoteDelete').addEventListener('click', () => {
    const note = (state.notes || []).find((n) => n.id === activeNoteId);
    if (!note) return;
    if (autosavers['note:' + note.id]) {
      clearTimeout(autosavers['note:' + note.id].timer);
      delete autosavers['note:' + note.id];
    }
    lastDeletedNote = Object.assign({}, note);
    const id = note.id;
    activeNoteId = null;
    act('deleteNote', { id });
    showToast('Note deleted.', {
      bad: false,
      actionLabel: 'Undo',
      onAction: () => {
        if (lastDeletedNote) {
          const restore = lastDeletedNote;
          lastDeletedNote = null;
          activeNoteId = restore.id;
          act('restoreNote', { note: restore });
          renderNotes();
        }
      }
    });
    renderNotes();
  });

  $('btnNoteUndo').addEventListener('click', () => {
    if (!lastDeletedNote) return;
    const restore = lastDeletedNote;
    lastDeletedNote = null;
    activeNoteId = restore.id;
    act('restoreNote', { note: restore });
    renderNotes();
  });

  // ---------------- MY WORDS ----------------
  const wordsInput1 = $('wordsInput1');
  const wordsInput2 = $('wordsInput2');
  const wordsSnippetBody = $('wordsSnippetBody');
  const wordsListEl = $('wordsList');
  const wordsCorrectedPreview = $('wordsCorrectedPreview');

  const WORDS_META = {
    names: { about: 'Names and special terms spelled your way.', p1: 'Add name…', empty: 'No custom names yet.' },
    corrections: { about: 'For a word Lekhani keeps getting wrong.', p1: 'Heard as', p2: 'Write as', empty: 'No corrections yet.' },
    snippets: { about: 'Expand a spoken phrase into longer text.', p1: 'Phrase you say…', p2: 'Text it types…', empty: 'No snippets yet.' },
    apart: { about: 'Words to always leave out (optionally only in one app).', p1: 'Word to leave out…', p2: 'App (optional)…', empty: 'No excluded words.' }
  };

  function getWordItems(kind) {
    const w = state.words || {};
    return Array.isArray(w[kind]) ? w[kind] : [];
  }

  function renderWords() {
    const meta = WORDS_META[activeWordsTab];
    document.querySelectorAll('.words-tab').forEach((t) => {
      const actv = t.dataset.wtab === activeWordsTab;
      t.classList.toggle('active', actv);
      t.setAttribute('aria-selected', String(actv));
    });
    $('wordsAbout').textContent = meta.about;
    wordsInput1.placeholder = meta.p1;
    wordsInput1.setAttribute('aria-label', meta.p1);
    if (activeWordsTab === 'names') {
      wordsInput2.hidden = true;
      wordsSnippetBody.hidden = true;
    } else if (activeWordsTab === 'snippets') {
      wordsInput2.hidden = true;
      wordsSnippetBody.hidden = false;
      wordsSnippetBody.placeholder = meta.p2;
    } else {
      wordsInput2.hidden = false;
      wordsSnippetBody.hidden = true;
      wordsInput2.placeholder = meta.p2;
      wordsInput2.setAttribute('aria-label', meta.p2);
    }

    const items = getWordItems(activeWordsTab);
    clearEl(wordsListEl);
    if (!items.length) {
      $('wordsEmpty').hidden = false;
      $('wordsEmptyText').textContent = meta.empty;
      renderWordsNoticedAndLearned();
      return;
    }
    $('wordsEmpty').hidden = true;

    const frag = document.createDocumentFragment();
    items.forEach((item, idx) => {
      const row = el('div', 'words-row');
      const isEditing = editingWordRow && editingWordRow.kind === activeWordsTab && editingWordRow.index === idx;

      if (isEditing) {
        const e1 = el('input', 'field-input grow-input');
        e1.type = 'text';
        let e2 = null;
        if (activeWordsTab === 'names') {
          e1.value = String(item);
        } else if (activeWordsTab === 'snippets') {
          e1.value = item[0] || '';
          e2 = el('textarea', 'field-textarea grow-input');
          e2.rows = 2;
          e2.value = item[1] || '';
        } else {
          e1.value = item[0] || '';
          e2 = el('input', 'field-input grow-input');
          e2.type = 'text';
          e2.value = item[1] || '';
          if (activeWordsTab === 'apart') e2.placeholder = 'App (optional)';
        }
        row.appendChild(e1);
        if (e2) row.appendChild(e2);
        const btns = el('div', 'btn-row');
        const bSave = el('button', 'btn btn-main', 'Save');
        bSave.type = 'button';
        bSave.addEventListener('click', () => {
          const v1 = e1.value.trim();
          const v2 = e2 ? e2.value.trim() : '';
          if (!v1) { e1.focus(); return; }
          if (activeWordsTab !== 'names' && activeWordsTab !== 'apart' && !v2) { e2.focus(); return; }
          const next = items.slice();
          next[idx] = activeWordsTab === 'names' ? v1 : [v1, v2];
          editingWordRow = null;
          act('saveWords', { kind: activeWordsTab, items: next });
        });
        const bCancel = el('button', 'btn btn-normal', 'Cancel');
        bCancel.type = 'button';
        bCancel.addEventListener('click', () => {
          editingWordRow = null;
          renderWords();
        });
        btns.appendChild(bSave);
        btns.appendChild(bCancel);
        row.appendChild(btns);
        frag.appendChild(row);
        return;
      }

      const txt = el('div', 'words-row-text');
      if (activeWordsTab === 'names') {
        txt.textContent = String(item);
      } else if (activeWordsTab === 'corrections' || activeWordsTab === 'snippets') {
        txt.appendChild(el('span', 'words-row-heard', item[0] || ''));
        txt.appendChild(el('span', 'words-row-arrow', '→'));
        txt.appendChild(el('span', 'words-row-write', item[1] || ''));
      } else {
        txt.textContent = item[0] || '';
        if (item[1]) txt.appendChild(el('span', 'words-row-sub', item[1]));
      }
      row.appendChild(txt);

      const btns = el('div', 'btn-row');
      const bEdit = el('button', 'btn btn-quiet', 'Edit');
      bEdit.type = 'button';
      bEdit.addEventListener('click', () => {
        editingWordRow = { kind: activeWordsTab, index: idx };
        renderWords();
      });
      const bDel = el('button', 'btn btn-quiet btn-danger', 'Remove');
      bDel.type = 'button';
      bDel.addEventListener('click', () => {
        const next = items.filter((_, i) => i !== idx);
        act('saveWords', { kind: activeWordsTab, items: next });
      });
      btns.appendChild(bEdit);
      btns.appendChild(bDel);
      row.appendChild(btns);
      frag.appendChild(row);
    });
    wordsListEl.appendChild(frag);
    renderWordsNoticedAndLearned();
  }

  function renderWordsNoticedAndLearned() {
    const noticedSec = $('wordsNoticedSection');
    const noticedList = $('wordsNoticedList');
    const learnedSec = $('wordsLearnedSection');
    const learnedList = $('wordsLearnedList');

    if (activeWordsTab !== 'corrections') {
      noticedSec.hidden = true;
      learnedSec.hidden = true;
      return;
    }

    const noticed = Array.isArray(state.words && state.words.noticed) ? state.words.noticed : [];
    const learned = Array.isArray(state.words && state.words.learned) ? state.words.learned : [];

    clearEl(noticedList);
    if (noticed.length) {
      noticedSec.hidden = false;
      noticed.forEach((item) => {
        const heard = item[0] || '';
        const written = item[1] || '';
        const count = item[2];
        const row = el('div', 'words-row');
        const txt = el('div', 'words-row-text');
        txt.appendChild(el('span', 'words-row-heard', heard));
        txt.appendChild(el('span', 'words-row-arrow', '→'));
        txt.appendChild(el('span', 'words-row-write', written));
        if (count !== undefined && count !== null && Number(count) > 0) {
          txt.appendChild(el('span', 'words-row-count tabular-nums', '×' + count));
        }
        row.appendChild(txt);
        const btn = el('button', 'btn btn-normal', 'Learn it');
        btn.type = 'button';
        btn.addEventListener('click', () => act('acceptWord', { pair: [heard, written] }));
        row.appendChild(btn);
        noticedList.appendChild(row);
      });
    } else {
      noticedSec.hidden = true;
    }

    clearEl(learnedList);
    if (learned.length) {
      learnedSec.hidden = false;
      learned.forEach((item) => {
        const heard = item[0] || '';
        const written = item[1] || '';
        const row = el('div', 'words-row');
        const txt = el('div', 'words-row-text');
        txt.appendChild(el('span', 'words-row-heard', heard));
        txt.appendChild(el('span', 'words-row-arrow', '→'));
        txt.appendChild(el('span', 'words-row-write', written));
        row.appendChild(txt);
        const btn = el('button', 'btn btn-quiet btn-danger', 'Forget');
        btn.type = 'button';
        btn.addEventListener('click', () => act('unlearnWord', { pair: [heard, written] }));
        row.appendChild(btn);
        learnedList.appendChild(row);
      });
    } else {
      learnedSec.hidden = true;
    }
  }

  document.querySelectorAll('.words-tab').forEach((tab) => {
    tab.addEventListener('click', () => {
      activeWordsTab = tab.dataset.wtab;
      editingWordRow = null;
      wordsCorrectedPreview.textContent = '';
      renderWords();
    });
  });

  $('btnWordsEmpty').addEventListener('click', () => wordsInput1.focus());

  function addWordItem() {
    const v1 = wordsInput1.value.trim();
    const v2 = activeWordsTab === 'snippets' ? wordsSnippetBody.value.trim() : wordsInput2.value.trim();
    if (!v1) { wordsInput1.focus(); return; }
    if ((activeWordsTab === 'corrections' || activeWordsTab === 'snippets') && !v2) {
      (activeWordsTab === 'snippets' ? wordsSnippetBody : wordsInput2).focus();
      return;
    }
    const items = getWordItems(activeWordsTab).slice();
    const entry = activeWordsTab === 'names' ? v1 : [v1, v2];
    const next = [entry].concat(items);
    wordsInput1.value = '';
    wordsInput2.value = '';
    wordsSnippetBody.value = '';
    if (activeWordsTab === 'corrections') {
      setStatus(wordsCorrectedPreview, 'Saved: ' + v1 + ' → ' + v2, 'words');
    }
    act('saveWords', { kind: activeWordsTab, items: next });
    wordsInput1.focus();
  }
  $('btnWordsAdd').addEventListener('click', addWordItem);
  wordsInput1.addEventListener('keydown', (e) => {
    if (e.key === 'Enter') {
      if (activeWordsTab === 'names' || activeWordsTab === 'apart') addWordItem();
      else (activeWordsTab === 'snippets' ? wordsSnippetBody : wordsInput2).focus();
    }
  });
  wordsInput2.addEventListener('keydown', (e) => {
    if (e.key === 'Enter') addWordItem();
  });

  // ---------------- STYLE ----------------
  const stylePreview = $('stylePreview');
  const stylePreviewChoices = $('stylePreviewChoices');
  const styleAppsGrid = $('styleAppsGrid');
  const styleApartChoice = $('styleApartChoice');
  const styleApartList = $('styleApartList');
  const rewritesGrid = $('rewritesGrid');
  const rewritesStatus = $('rewritesStatus');

  let rewriteDrafts = [['', ''], ['', ''], ['', ''], ['', '']];

  const CLEAN_LABELS = {
    clean: 'Leave out "uh", "um" and stutters',
    roman: 'Write Hindi and Marathi in English letters',
    grammar: 'Fix English grammar',
    marks: 'Say "comma", "full stop", "new line"',
    guess_names: 'Fix misheard names from context',
    paragraphs: 'Split long dictations into paragraphs',
    fit: 'Fit spaces and capitals into sentence',
    code: 'Code editor variable and file names'
  };

  function readRewritesFromInputs() {
    const out = [];
    for (let i = 0; i < 4; i++) {
      const a = $('rewriteName' + i);
      const b = $('rewriteBody' + i);
      out.push([
        a ? a.value.trim() : (rewriteDrafts[i][0] || ''),
        b ? b.value.trim() : (rewriteDrafts[i][1] || '')
      ]);
    }
    return out;
  }

  function saveRewritesNow() {
    const items = readRewritesFromInputs();
    rewriteDrafts = items;
    act('saveRewrites', { items });
    setStatus(rewritesStatus, 'Saved', 'rewrites');
  }

  function renderStyle() {
    const choices = Array.isArray(state.styleChoices) ? state.styleChoices : [];
    const apps = Array.isArray(state.styleApps) ? state.styleApps : [];
    const styles = state.styles || {};

    if (stylePreviewId === null && choices.length) {
      stylePreviewId = apps.length ? (styles[apps[0].id] || '') : choices[0].id;
    }

    clearEl(stylePreviewChoices);
    choices.forEach((c) => {
      const isSel = c.id === stylePreviewId;
      const b = el('button', 'seg-btn' + (isSel ? ' active' : ''), c.name);
      b.type = 'button';
      b.setAttribute('role', 'radio');
      b.setAttribute('aria-checked', String(isSel));
      b.addEventListener('click', () => {
        stylePreviewId = c.id;
        renderStyle();
      });
      stylePreviewChoices.appendChild(b);
    });

    const activeChoice = choices.find((c) => c.id === stylePreviewId) || choices[0];
    if (activeChoice) {
      stylePreview.textContent = activeChoice.about || activeChoice.name;
    } else {
      stylePreview.textContent = 'Choose how your words look in each kind of app.';
    }

    clearEl(styleAppsGrid);
    apps.forEach((appObj) => {
      const row = el('div', 'style-app-row');
      const info = el('div', 'style-app-info');
      const nameRow = el('div', 'style-app-name-row');
      nameRow.appendChild(svgIcon(appObj.id || 'other'));
      nameRow.appendChild(el('span', 'style-app-name', appObj.name));
      info.appendChild(nameRow);
      if (appObj.about) info.appendChild(el('span', 'hint-text', appObj.about));
      row.appendChild(info);

      const seg = el('div', 'segmented');
      seg.setAttribute('role', 'radiogroup');
      seg.setAttribute('aria-label', 'Style for ' + appObj.name);
      choices.forEach((c) => {
        const isAct = (styles[appObj.id] || '') === c.id;
        const b = el('button', 'seg-btn' + (isAct ? ' active' : ''), c.name);
        b.type = 'button';
        b.title = c.about || '';
        b.setAttribute('role', 'radio');
        b.setAttribute('aria-checked', String(isAct));
        b.addEventListener('click', () => act('saveStyle', { app: appObj.id, id: c.id }));
        seg.appendChild(b);
      });
      row.appendChild(seg);
      styleAppsGrid.appendChild(row);
    });

    const cleanWrap = $('styleCleanSwitches');
    clearEl(cleanWrap);
    let hasClean = false;
    Object.keys(CLEAN_LABELS).forEach((key) => {
      if (Object.prototype.hasOwnProperty.call(state.settings || {}, key)) {
        hasClean = true;
        const row = el('div', 'option-row');
        row.appendChild(el('span', 'option-label', CLEAN_LABELS[key]));
        const sw = el('button', 'lk-switch');
        sw.type = 'button';
        sw.setAttribute('role', 'switch');
        sw.setAttribute('aria-label', CLEAN_LABELS[key]);
        toggleSwitchBtn(sw, state.settings[key]);
        sw.appendChild(el('span', 'lk-switch-thumb'));
        sw.addEventListener('click', () => act('set', { name: key, value: !state.settings[key] }));
        row.appendChild(sw);
        cleanWrap.appendChild(row);
      }
    });
    $('styleCleanSection').hidden = !hasClean;

    const kinds = Array.isArray(state.styleKinds) ? state.styleKinds : [];
    if (document.activeElement !== styleApartChoice) {
      clearEl(styleApartChoice);
      kinds.forEach((k) => {
        const opt = document.createElement('option');
        opt.value = k.id;
        opt.textContent = k.name;
        styleApartChoice.appendChild(opt);
      });
    }

    const apart = Array.isArray(state.styleApart) ? state.styleApart : [];
    clearEl(styleApartList);
    apart.forEach((pair, idx) => {
      const row = el('div', 'style-apart-row');
      const kindObj = kinds.find((k) => k.id === pair[1]);
      row.appendChild(el('span', 'shortcut-what', pair[0] + ' → ' + (kindObj ? kindObj.name : (pair[1] || ''))));
      const btns = el('div', 'btn-row');
      const sel = el('select', 'field-select');
      sel.setAttribute('aria-label', 'Lekhani treats ' + pair[0] + ' as');
      kinds.forEach((k) => {
        const opt = document.createElement('option');
        opt.value = k.id;
        opt.textContent = k.name;
        sel.appendChild(opt);
      });
      sel.value = pair[1] || '';
      sel.addEventListener('change', () => {
        const next = apart.slice();
        next[idx] = [pair[0], sel.value];
        act('saveStyleApart', { items: next });
      });
      const bDel = el('button', 'btn btn-quiet btn-danger', 'Remove');
      bDel.type = 'button';
      bDel.addEventListener('click', () => {
        const next = apart.filter((_, i) => i !== idx);
        act('saveStyleApart', { items: next });
      });
      btns.appendChild(sel);
      btns.appendChild(bDel);
      row.appendChild(btns);
      styleApartList.appendChild(row);
    });

    const incoming = Array.isArray(state.rewrites) ? state.rewrites : [];
    for (let i = 0; i < 4; i++) {
      if (incoming[i]) rewriteDrafts[i] = [String(incoming[i][0] || ''), String(incoming[i][1] || '')];
    }
    if (!rewritesGrid.children.length) {
      for (let i = 0; i < 4; i++) {
        const slot = el('div', 'rewrite-slot');
        slot.appendChild(el('div', 'rewrite-key', 'Ctrl+Shift+Alt+' + (i + 1)));
        const nameIn = el('input', 'field-input');
        nameIn.type = 'text';
        nameIn.id = 'rewriteName' + i;
        nameIn.placeholder = 'Name';
        nameIn.setAttribute('aria-label', 'Rewrite ' + (i + 1) + ' name');
        const bodyIn = el('textarea', 'field-textarea');
        bodyIn.id = 'rewriteBody' + i;
        bodyIn.rows = 3;
        bodyIn.placeholder = 'Instruction';
        bodyIn.setAttribute('aria-label', 'Rewrite ' + (i + 1) + ' instruction');
        const onEdit = () => scheduleAutosave('rewrites', saveRewritesNow);
        nameIn.addEventListener('input', onEdit);
        bodyIn.addEventListener('input', onEdit);
        slot.appendChild(nameIn);
        slot.appendChild(bodyIn);
        rewritesGrid.appendChild(slot);
      }
    }
    if (!hasPendingAutosave('rewrites')) {
      for (let i = 0; i < 4; i++) {
        const nameIn = $('rewriteName' + i);
        const bodyIn = $('rewriteBody' + i);
        if (nameIn && document.activeElement !== nameIn) nameIn.value = rewriteDrafts[i][0];
        if (bodyIn && document.activeElement !== bodyIn) bodyIn.value = rewriteDrafts[i][1];
      }
    }
  }

  $('btnAddStyleApart').addEventListener('click', () => {
    const appName = $('styleApartApp').value.trim();
    if (!appName) { $('styleApartApp').focus(); return; }
    const apart = Array.isArray(state.styleApart) ? state.styleApart.slice() : [];
    const filtered = apart.filter((p) => String(p[0]).toLowerCase() !== appName.toLowerCase());
    filtered.unshift([appName, styleApartChoice.value || '']);
    $('styleApartApp').value = '';
    act('saveStyleApart', { items: filtered });
  });

  $('btnSaveRewrites').addEventListener('click', () => {
    const flushed = flushAutosave('rewrites');
    if (!flushed) saveRewritesNow();
  });

  // ---------------- INSIGHTS (3 numbers, bars, by app) ----------------
  const ringsGrid = $('ringsGrid');
  const insightsUnroll = $('insightsUnroll');
  const statWords = $('statWords');
  const statSpeed = $('statSpeed');
  const statSaved = $('statSaved');

  function getNumbersSummary() {
    const n = state.numbers;
    if (!n || typeof n !== 'object') return null;
    const days = Array.isArray(n.days) ? n.days : [];
    return {
      words: n.total !== undefined ? n.total : (n.words !== undefined ? n.words : 0),
      speed: n.speed !== undefined ? n.speed : 0,
      saved: n.saved !== undefined ? n.saved : (n.savedMinutes !== undefined ? n.savedMinutes : 0),
      streak: n.streak !== undefined ? n.streak : 0,
      days,
      perApp: n.perApp || null
    };
  }

  function renderInsights() {
    const summary = getNumbersSummary();
    if (!summary || (!summary.days.length && !summary.words)) {
      $('insightsEmpty').hidden = false;
      $('insightsBody').hidden = true;
      return;
    }
    $('insightsEmpty').hidden = true;
    $('insightsBody').hidden = false;

    const hintParts = ['Last ' + (summary.days.length || 14) + ' days'];
    if (summary.streak > 0) hintParts.push(summary.streak + '-day streak');
    $('insightsHint').textContent = hintParts.join(' · ');

    const totals = $('insightsTotals');
    clearEl(totals);
    const addStat = (label, val) => {
      const box = el('div', 'stat-box');
      box.appendChild(el('span', 'stat-label', label));
      box.appendChild(el('span', 'tabular-nums stat-val', String(val)));
      totals.appendChild(box);
    };
    addStat('Words', Number(summary.words || 0).toLocaleString());
    addStat('Speed', String(summary.speed) + ' per minute');
    addStat('Time saved', String(summary.saved));

    const days = summary.days;
    const maxWords = days.reduce((m, d) => Math.max(m, Number(d.words) || 0), 0);
    if (!activeRingDay && days.length) {
      let peakDay = days[days.length - 1];
      days.forEach((d) => {
        if ((Number(d.words) || 0) >= (Number(peakDay.words) || 0)) peakDay = d;
      });
      activeRingDay = peakDay.day;
    }

    clearEl(ringsGrid);
    days.forEach((d) => {
      const w = Number(d.words) || 0;
      const isPeak = maxWords > 0 && w === maxWords;
      const isAct = activeRingDay === d.day;
      const btn = el('button', 'bar-col-btn' + (isAct ? ' is-active' : '') + (isPeak ? ' is-peak' : ''));
      btn.type = 'button';
      btn.setAttribute('aria-pressed', String(isAct));
      btn.setAttribute('aria-label', niceDay(d.day) + ': ' + w + ' words');

      const fill = el('span', 'bar-fill');
      const pct = maxWords > 0 ? Math.max(6, Math.round((w / maxWords) * 140)) : 6;
      fill.style.height = pct + 'px';

      btn.appendChild(fill);
      btn.appendChild(el('span', 'bar-day-label', shortDay(d.day)));
      btn.addEventListener('click', () => {
        activeRingDay = d.day;
        renderInsights();
      });
      ringsGrid.appendChild(btn);
    });

    const selected = days.find((d) => d.day === activeRingDay);
    if (selected) {
      $('insightDayLabel').textContent = niceDay(selected.day) + ' · ' + Number(selected.words || 0).toLocaleString() + ' words';
      statWords.textContent = Number(selected.words || 0).toLocaleString();
      statSpeed.textContent = String(summary.speed);
      statSaved.textContent = String(summary.saved);
      insightsUnroll.classList.add('open');
    } else {
      insightsUnroll.classList.remove('open');
    }

    const perAppWrap = $('insightsPerApp');
    const perAppList = $('insightsPerAppList');
    clearEl(perAppList);
    if (summary.perApp) {
      const entries = Array.isArray(summary.perApp)
        ? summary.perApp.map((x) => [x.app || x.name || '', x.words !== undefined ? x.words : x.count])
        : Object.keys(summary.perApp).map((k) => [k, summary.perApp[k]]);
      if (entries.length) {
        perAppWrap.hidden = false;
        entries.forEach(([k, v]) => {
          const item = el('div', 'simple-item');
          item.appendChild(el('span', '', String(k)));
          item.appendChild(el('span', 'simple-item-val tabular-nums', Number(v || 0).toLocaleString() + ' words'));
          perAppList.appendChild(item);
        });
      } else {
        perAppWrap.hidden = true;
      }
    } else {
      perAppWrap.hidden = true;
    }
  }

  $('btnInsightsEmpty').addEventListener('click', () => btnSpeak.click());

  // ---------------- SETTINGS ----------------
  const settingsSections = document.querySelectorAll('.settings-section');
  const micMeter = $('micMeter');

  function scrollSettingsSectionToTop(sec) {
    if (!sec) return;
    requestAnimationFrame(() => {
      sec.scrollIntoView({ behavior: prefersReduced() ? 'auto' : 'smooth', block: 'start' });
    });
  }

  function expandSettingsSection(skey) {
    let target = null;
    settingsSections.forEach((sec) => {
      const on = sec.dataset.skey === skey;
      sec.classList.toggle('expanded', on);
      const head = sec.querySelector('.settings-word');
      if (head) head.setAttribute('aria-expanded', String(on));
      if (on) target = sec;
    });
    if (target) scrollSettingsSectionToTop(target);
  }

  settingsSections.forEach((sec) => {
    const head = sec.querySelector('.settings-word');
    head.addEventListener('click', () => {
      const wasExpanded = sec.classList.contains('expanded');
      settingsSections.forEach((s) => {
        s.classList.remove('expanded');
        const h = s.querySelector('.settings-word');
        if (h) h.setAttribute('aria-expanded', 'false');
      });
      if (!wasExpanded) {
        sec.classList.add('expanded');
        head.setAttribute('aria-expanded', 'true');
        scrollSettingsSectionToTop(sec);
      }
    });
  });

  function updateMicMeter(level) {
    if (!micMeter) return;
    const segs = micMeter.querySelectorAll('.mic-seg');
    const lvl = Math.max(0, Math.min(1, Number(level) || 0));
    const lit = Math.round(lvl * segs.length);
    segs.forEach((seg, i) => seg.classList.toggle('is-lit', i < lit));
  }

  function formatCapturedShortcut(e) {
    if (e.key === 'Tab') return null;
    if (e.key === 'Backspace' || e.key === 'Delete') return '';
    if (['Control', 'Shift', 'Alt', 'Meta'].indexOf(e.key) !== -1) return undefined;
    if (e.metaKey) return undefined;
    const parts = [];
    if (e.ctrlKey) parts.push('Ctrl');
    if (e.shiftKey) parts.push('Shift');
    if (e.altKey) parts.push('Alt');
    if (parts.length < 2) return undefined;
    let key = e.key;
    if (key.length === 1) key = key.toUpperCase();
    else if (/^F([1-9]|1[0-2])$/i.test(key)) key = key.toUpperCase();
    else return undefined;
    if (e.ctrlKey && e.shiftKey && e.altKey && /^[1-4]$/.test(key)) {
      showToast('Ctrl+Shift+Alt+1 to 4 are reserved for AI rewrites.', { bad: true });
      return undefined;
    }
    parts.push(key);
    return parts.join('+');
  }

  function renderSettings() {
    const s = state.settings || {};
    const lists = state.lists || {};
    const mo = state.meetingOptions || {};

    const modeSel = $('setModeSelect');
    if (document.activeElement !== modeSel) {
      clearEl(modeSel);
      (state.modes || []).forEach((m) => {
        const opt = document.createElement('option');
        opt.value = m.id;
        opt.textContent = m.name;
        modeSel.appendChild(opt);
      });
      if (state.mode) modeSel.value = state.mode;
    }

    const micSel = $('micSelect');
    if (document.activeElement !== micSel) {
      clearEl(micSel);
      const mics = Array.isArray(lists.mics) ? lists.mics : [];
      mics.forEach((m) => {
        const opt = document.createElement('option');
        opt.value = m.id;
        opt.textContent = m.name;
        micSel.appendChild(opt);
      });
      if (s.mic !== undefined) micSel.value = s.mic;
    }

    const mic = state.mic || { testing: false, text: '' };
    $('btnTestMic').disabled = !!mic.testing;
    $('btnTestMic').textContent = mic.testing ? 'Testing…' : 'Test';
    $('btnTestMic').classList.toggle('is-busy', !!mic.testing);
    $('micTestText').textContent = mic.text || '';
    updateMicMeter(mic.testing ? currentLevel : 0);

    toggleSwitchBtn($('swLiveWords'), s.live);
    toggleSwitchBtn($('swWake'), s.wake);
    toggleSwitchBtn($('swPressEnter'), s.say_enter);
    toggleSwitchBtn($('swQuietApps'), s.quiet);

    $('serverChoiceRow').hidden = !lists.hasServer;
    $('btnServerCloud').classList.toggle('active', !s.only_here);
    $('btnServerLocal').classList.toggle('active', !!s.only_here);
    $('serverDesc').textContent = lists.hasServer && !s.only_here
      ? 'Uses your server when reachable, and falls back to this laptop offline.'
      : (lists.hasServer
        ? (lists.strong ? 'Speech stays on this laptop, with the accurate model.' : 'Speech stays on this laptop. Only Try again sends that one recording to your server.')
        : 'Speech stays on this laptop and works without internet.');
    if (document.activeElement !== $('setIdleMinutes') && s.idle_minutes !== undefined) {
      $('setIdleMinutes').value = String(s.idle_minutes);
    }

    const curTheme = s.theme || '';
    document.querySelectorAll('[data-look]').forEach((b) => {
      const actv = b.dataset.look === curTheme;
      b.classList.toggle('active', actv);
      b.setAttribute('aria-pressed', String(actv));
    });

    toggleSwitchBtn($('swShowPill'), s.show_pill);
    toggleSwitchBtn($('swSounds'), s.sounds);
    toggleSwitchBtn($('swStartup'), s.startup);

    const cmdSel = $('setCommandKey');
    if (document.activeElement !== cmdSel) {
      clearEl(cmdSel);
      ['', ...(lists.commandKeys || [])].forEach((k) => {
        const opt = document.createElement('option');
        opt.value = k;
        opt.textContent = k || 'Off';
        cmdSel.appendChild(opt);
      });
      cmdSel.value = s.command_key || '';
    }

    const keySel = $('setKeySelect');
    if (document.activeElement !== keySel) {
      clearEl(keySel);
      (lists.keys || []).forEach((k) => {
        const opt = document.createElement('option');
        opt.value = k;
        opt.textContent = k;
        keySel.appendChild(opt);
      });
      if (s.key) keySel.value = s.key;
    }

    const recBtn = $('btnRecordKey');
    const recording = !!state.recordingKey;
    if (recBtn.classList.contains('is-recording') && !recording) keyRecordedAt = performance.now();
    recBtn.textContent = recording ? 'Press it now (Esc stops)' : 'Press a key…';
    recBtn.setAttribute('aria-pressed', String(recording));
    recBtn.classList.toggle('is-recording', recording);

    const scList = $('shortcutsList');
    if (!scList.contains(document.activeElement)) {
      clearEl(scList);
      (state.shortcuts || []).forEach((sc) => {
        const row = el('div', 'shortcut-row');
        const cap = el('input', 'shortcut-capture' + (sc.taken ? ' is-taken' : ''));
        cap.type = 'text';
        cap.readOnly = true;
        cap.value = sc.keys || 'Off';
        cap.setAttribute('aria-label', sc.what + ' shortcut');
        cap.title = 'Click and press the new keys (at least two of Ctrl, Alt, Shift plus a key). Backspace clears.';
        cap.addEventListener('keydown', (e) => {
          if (e.key === 'Escape') { cap.blur(); return; }
          const combo = formatCapturedShortcut(e);
          if (combo === null) return;
          e.preventDefault();
          if (combo !== undefined) {
            act('setShortcut', { action: sc.action, keys: combo });
            cap.blur();
          }
        });
        row.appendChild(cap);
        row.appendChild(el('span', 'shortcut-what', sc.what + (sc.taken ? ' (taken by another app)' : '')));
        if (sc.changed) {
          const defBtn = el('button', 'btn btn-normal', 'Default');
          defBtn.type = 'button';
          defBtn.title = sc.standard || '';
          defBtn.addEventListener('click', () => act('resetShortcut', { action: sc.action }));
          row.appendChild(defBtn);
        }
        scList.appendChild(row);
      });
    }

    const fkList = $('fixedKeysList');
    clearEl(fkList);
    (state.fixedKeys || []).forEach((fk) => {
      const row = el('div', 'shortcut-row');
      row.appendChild(el('span', 'shortcut-key-badge', fk.keys));
      row.appendChild(el('span', 'shortcut-what', fk.what));
      fkList.appendChild(row);
    });

    const drv = state.drive || { connected: false, text: '' };
    $('settingsDriveText').textContent = drv.text || '';
    $('btnDriveConnect').textContent = drv.connected ? 'Google Drive settings' : 'Connect Google Drive';
    const autoLabel = s.auto_meeting === 'start' ? 'Auto' : s.auto_meeting === 'ask' ? 'Remind' : 'Off';
    $('swSettingsAutoMeeting').textContent = 'Call notes: ' + autoLabel;
    $('swSettingsAutoMeeting').setAttribute('aria-pressed', String(s.auto_meeting === 'start'));
    toggleSwitchBtn($('swSettingsMeetingPc'), s.meeting_pc);
    $('swSettingsDriveSave').hidden = !mo.drive;
    $('swSettingsDriveSaveRow').hidden = !mo.drive;
    toggleSwitchBtn($('swSettingsDriveSave'), s.drive);
    $('swSettingsDriveAll').hidden = !mo.drive;
    $('swSettingsDriveAllRow').hidden = !mo.drive;
    toggleSwitchBtn($('swSettingsDriveAll'), s.drive_all);
    $('swSettingsTelegram').hidden = !mo.telegram;
    $('swSettingsTelegramRow').hidden = !mo.telegram;
    toggleSwitchBtn($('swSettingsTelegram'), s.telegram);
    $('settingsFolderText').textContent = mo.folder ? ('Copy folder: ' + mo.folder) : 'No extra copy in a folder.';
    $('btnSettingsNoFolder').hidden = !mo.folder;
    toggleSwitchBtn($('swSettingsLearnVoice'), s.learn_voice);
    $('btnSettingsForgetVoice').hidden = !(s.learn_voice || mo.voiceKnown);

    $('settingsPrivacy').textContent = state.privacy || '';
    toggleSwitchBtn($('swKeepHistory'), state.keepHistory !== false && s.keep_history !== false);
    const sv = $('settingsVersion');
    sv.textContent = state.version ? ('Version ' + state.version) : '';
    sv.hidden = !state.version;
    const creditsWrap = $('settingsCredits');
    clearEl(creditsWrap);
    (state.credits || []).forEach((line) => creditsWrap.appendChild(el('p', '', line)));
  }

  // Settings listeners
  $('setModeSelect').addEventListener('change', (e) => act('mode', { id: e.target.value }));
  $('micSelect').addEventListener('change', (e) => act('set', { name: 'mic', value: e.target.value }));
  $('btnTestMic').addEventListener('click', () => act('micTest'));
  $('swWake').addEventListener('click', () => act('set', { name: 'wake', value: !state.settings.wake }));
  $('swLiveWords').addEventListener('click', () => act('set', { name: 'live', value: !state.settings.live }));
  $('swPressEnter').addEventListener('click', () => act('set', { name: 'say_enter', value: !state.settings.say_enter }));
  $('swQuietApps').addEventListener('click', () => act('set', { name: 'quiet', value: !state.settings.quiet }));
  $('btnServerCloud').addEventListener('click', () => act('set', { name: 'only_here', value: false }));
  $('btnServerLocal').addEventListener('click', () => act('set', { name: 'only_here', value: true }));
  $('setIdleMinutes').addEventListener('change', (e) => act('set', { name: 'idle_minutes', value: Number(e.target.value) }));

  document.querySelectorAll('[data-look]').forEach((btn) => {
    btn.addEventListener('click', () => {
      act('set', { name: 'theme', value: btn.dataset.look });
    });
  });

  // Pill preview drag
  const pillStage = $('pillStage');
  const smallBarPill = $('smallBarPill');
  let pillDragging = false;
  let pillOffX = 0;
  let pillOffY = 0;
  smallBarPill.addEventListener('pointerdown', (e) => {
    pillDragging = true;
    const r = smallBarPill.getBoundingClientRect();
    pillOffX = e.clientX - r.left;
    pillOffY = e.clientY - r.top;
    try { smallBarPill.setPointerCapture(e.pointerId); } catch (_) {}
  });
  smallBarPill.addEventListener('pointermove', (e) => {
    if (!pillDragging) return;
    const stageR = pillStage.getBoundingClientRect();
    const pillR = smallBarPill.getBoundingClientRect();
    const nx = Math.max(8, Math.min(stageR.width - pillR.width - 8, e.clientX - stageR.left - pillOffX));
    const ny = Math.max(8, Math.min(stageR.height - pillR.height - 8, e.clientY - stageR.top - pillOffY));
    smallBarPill.style.left = nx + 'px';
    smallBarPill.style.top = ny + 'px';
  });
  smallBarPill.addEventListener('pointerup', () => { pillDragging = false; });

  $('swShowPill').addEventListener('click', () => act('set', { name: 'show_pill', value: !state.settings.show_pill }));
  $('swSounds').addEventListener('click', () => act('set', { name: 'sounds', value: !state.settings.sounds }));
  $('swStartup').addEventListener('click', () => act('startup', { on: !state.settings.startup }));
  $('setCommandKey').addEventListener('change', (e) => act('set', { name: 'command_key', value: e.target.value }));
  $('setKeySelect').addEventListener('change', (e) => act('set', { name: 'key', value: e.target.value }));
  $('btnRecordKey').addEventListener('click', () => {
    if (state.recordingKey) act('recordKeyStop');
    else act('recordKey');
  });

  let keyRecordedAt = -1000;
  function blockMouseDuringKeyRecord(e) {
    if (!state.recordingKey) return;
    if (e.button === 1 || e.button === 3 || e.button === 4) {
      e.preventDefault();
      e.stopPropagation();
    }
  }
  window.addEventListener('mousedown', blockMouseDuringKeyRecord, true);
  window.addEventListener('mouseup', blockMouseDuringKeyRecord, true);
  window.addEventListener('auxclick', blockMouseDuringKeyRecord, true);

  $('btnDriveConnect').addEventListener('click', () => act('driveSetup'));
  $('btnSettingsGoMeetings').addEventListener('click', () => goToPage(PAGE_ID_TO_IDX.meetings));
  $('swSettingsAutoMeeting').addEventListener('click', () => {
    const order = ['off', 'ask', 'start'];
    const cur = state.settings.auto_meeting || 'off';
    const next = order[(order.indexOf(cur) + 1) % order.length];
    act('set', { name: 'auto_meeting', value: next });
  });
  $('swSettingsMeetingPc').addEventListener('click', () => act('set', { name: 'meeting_pc', value: !state.settings.meeting_pc }));
  $('swSettingsDriveSave').addEventListener('click', () => act('set', { name: 'drive', value: !state.settings.drive }));
  $('swSettingsDriveAll').addEventListener('click', () => act('set', { name: 'drive_all', value: !state.settings.drive_all }));
  $('swSettingsTelegram').addEventListener('click', () => act('set', { name: 'telegram', value: !state.settings.telegram }));
  $('btnSettingsChooseFolder').addEventListener('click', () => act('chooseFolder'));
  $('btnSettingsNoFolder').addEventListener('click', () => act('noFolder'));
  $('swSettingsLearnVoice').addEventListener('click', () => act('set', { name: 'learn_voice', value: !state.settings.learn_voice }));
  $('btnSettingsForgetVoice').addEventListener('click', () => {
    openConfirm('Delete my voice?', 'What was learned about your voice is deleted and this switches off.', 'Delete my voice', () => act('forgetVoice'));
  });

  $('swKeepHistory').addEventListener('click', () => {
    const currentlyOn = state.keepHistory !== false && state.settings.keep_history !== false;
    if (currentlyOn && state.history && state.history.length > 0) {
      openConfirm('Stop keeping dictations?', 'This also deletes all dictations saved on this PC, for good.', 'Turn off and delete', () => {
        act('keepHistory', { on: false });
      });
    } else {
      act('keepHistory', { on: !currentlyOn });
    }
  });
  $('btnForgetHistory').addEventListener('click', () => {
    openConfirm('Delete all history?', 'All saved dictations are deleted for good. Meetings and notes stay.', 'Delete all', () => {
      lastDeletedEntry = null;
      act('forgetHistory');
    });
  });
  $('btnBackupSave').addEventListener('click', () => act('backupSave'));
  $('btnBackupLoad').addEventListener('click', () => {
    openConfirm('Load a backup?', 'Your settings will be replaced by the backup. Dictionary, corrections, snippets and leave-out lists will be merged.', 'Load backup', () => {
      act('backupLoad');
    });
  });
  $('btnShowGuide').addEventListener('click', () => act('guide'));

  // ---------------- PAGE DISPATCH ----------------
  function renderCurrentPage() {
    switch (currentPage) {
      case 0: renderHome(); break;
      case 1: renderToday(); break;
      case 2: renderMeetings(); break;
      case 3: renderNotes(); break;
      case 4: renderWords(); break;
      case 5: renderStyle(); break;
      case 6: renderInsights(); break;
      case 7: renderSettings(); break;
    }
  }

  // Global click closes More dropdowns
  document.addEventListener('click', () => {
    closeAllMoreMenus();
  });

  // ---------------- ESC KEY LAYERED CLOSE ----------------
  window.addEventListener('keydown', (e) => {
    if (e.key !== 'Escape') return;
    if (state.recordingKey || performance.now() - keyRecordedAt < 600) {
      e.preventDefault();
      return;
    }
    if (!confirmOverlay.hidden) { closeConfirm(false); e.preventDefault(); return; }
    if (homeMoreOpen || meetingMoreOpen || todayListMoreId !== null) {
      closeAllMoreMenus();
      e.preventDefault();
      return;
    }
    if (menuOpen) { closeMenu(true); e.preventDefault(); return; }
    if (speakOpen) {
      speakRequestedFromPage = false;
      awaitingNewEntry = false;
      act('cancel');
      e.preventDefault();
      return;
    }
    if (missSheetOpen) {
      missSheetOpen = false;
      missSheet.hidden = true;
      missSheet.setAttribute('aria-hidden', 'true');
      e.preventDefault();
      return;
    }
    if (currentPage === PAGE_ID_TO_IDX.home && (homeCorrectMode || homeFullEditOpen || homeRetryOpen)) {
      homeCorrectMode = false;
      homeFullEditOpen = false;
      homeRetryOpen = false;
      homeSelectedWordIdx = -1;
      renderHome();
      e.preventDefault();
      return;
    }
    if (currentPage === PAGE_ID_TO_IDX.today && (todayCorrectOpen || todayRetryOpen || todayListCorrectId !== null || todayListRetryId !== null)) {
      todayCorrectOpen = false;
      todayRetryOpen = false;
      todayListCorrectId = null;
      todayListRetryId = null;
      renderToday();
      e.preventDefault();
      return;
    }
    if (currentPage === PAGE_ID_TO_IDX.meetings) {
      if (missChoicesOpen) { missChoicesOpen = false; $('missChoicesBar').hidden = true; e.preventDefault(); return; }
      if (meetingRenameTarget) { meetingRenameTarget = null; $('speakerRenameBar').hidden = true; e.preventDefault(); return; }
      if (meetingFolderBarOpen) { meetingFolderBarOpen = false; $('meetingFolderBar').hidden = true; e.preventDefault(); return; }
      if (meetingAgainOpen) { meetingAgainOpen = false; $('meetingAgainBar').hidden = true; e.preventDefault(); return; }
      if (meetingAskOpen) { meetingAskOpen = false; $('meetingAskRow').hidden = true; e.preventDefault(); return; }
      if (meetingOptionsOpen) { meetingOptionsOpen = false; meetingOptionsPanel.hidden = true; btnMeetingOptions.setAttribute('aria-expanded', 'false'); e.preventDefault(); return; }
      if (state.meeting) { flushAllAutosaves(); act('openMeeting', { id: '' }); e.preventDefault(); return; }
    }
    if (currentPage === PAGE_ID_TO_IDX.words && editingWordRow) {
      editingWordRow = null;
      renderWords();
      e.preventDefault();
      return;
    }
    if (currentPage === PAGE_ID_TO_IDX.settings) {
      const expanded = document.querySelector('.settings-section.expanded');
      if (expanded) {
        expanded.classList.remove('expanded');
        const h = expanded.querySelector('.settings-word');
        if (h) h.setAttribute('aria-expanded', 'false');
        e.preventDefault();
      }
    }
  });

  document.addEventListener('visibilitychange', () => {
    if (document.hidden) {
      stopSpeakBars();
    } else {
      syncSpeakUI();
      renderCurrentPage();
    }
  });

  if (darkSchemeMQ && typeof darkSchemeMQ.addEventListener === 'function') {
    darkSchemeMQ.addEventListener('change', () => {
      if (!state.settings || !state.settings.theme) applyPagePalette();
    });
  }

  // ---------------- INCOMING MESSAGE HANDLER ----------------
  function handleMessage(msg) {
    if (!msg || typeof msg !== 'object') return;

    if (msg.state && typeof msg.state === 'object') {
      Object.keys(msg.state).forEach((k) => {
        state[k] = msg.state[k];
      });
      applyPagePalette();
      renderHomeModes();
      syncSpeakUI();
      renderCurrentPage();
      $('btnUpdateHome').hidden = !state.update;
      $('btnUpdateSettings').hidden = !state.update;
    }

    if (typeof msg.level === 'number') {
      currentLevel = Math.max(0, Math.min(1, msg.level));
      if (!document.hidden && currentPage === PAGE_ID_TO_IDX.settings && state.mic && state.mic.testing) {
        updateMicMeter(currentLevel);
        if (micDecayTimer) clearTimeout(micDecayTimer);
        micDecayTimer = setTimeout(() => updateMicMeter(0), 220);
      }
    }

    if (typeof msg.meetingNow === 'string') {
      meetingNow = msg.meetingNow;
      drawMeetingNow();
    }

    if (typeof msg.live === 'string') {
      liveWords = msg.live;
      if (speakOpen) {
        speakLive.textContent = liveWords;
        speakLiveWrap.scrollTop = speakLiveWrap.scrollHeight;
      }
    }

    if (typeof msg.tell === 'string' && msg.tell) {
      showToast(msg.tell, { bad: !!msg.bad });
    }

    if (typeof msg.go === 'string') {
      const idx = PAGE_ID_TO_IDX[msg.go];
      if (idx !== undefined) {
        if (menuOpen) closeMenu(false);
        goToPage(idx);
        if (msg.id) {
          if (msg.go === 'meetings') {
            act('openMeeting', { id: msg.id });
          } else if (msg.go === 'notes') {
            const shouldTalk = awaitingNewNoteForTalk;
            awaitingNewNoteForTalk = false;
            awaitingNewNote = false;
            showNoteInEditor(msg.id, { focusBody: shouldTalk, force: true });
            renderNotes();
            if (shouldTalk) waitForBodyFocusAndTalk(msg.id);
          } else if (msg.go === 'settings') {
            expandSettingsSection(msg.id);
          }
        }
      }
    }

    if (Object.prototype.hasOwnProperty.call(msg, 'answer')) {
      const ans = String(msg.answer || '');
      const about = String(msg.about || '');
      if (about) {
        if (!ans) {
          $('meetingAnswerBox').hidden = true;
          $('meetingAskAnswer').textContent = '';
          missSheetOpen = false;
          missSheet.hidden = true;
        } else if (state.meeting && state.meeting.id === about && (state.meeting.running || (state.recordingMeeting && state.recordingMeeting.id === about && state.recordingMeeting.state === 'listening'))) {
          missBody.textContent = ans;
          missSheetOpen = true;
          missSheet.hidden = false;
          missSheet.setAttribute('aria-hidden', 'false');
        } else {
          $('meetingAskAnswer').textContent = ans;
          $('meetingAnswerBox').hidden = false;
        }
      } else {
        if (!ans) {
          askAllResult.hidden = true;
          btnClearAskAll.hidden = true;
          askAllAnswer.textContent = '';
          askAllPassages.value = '';
          clearEl(askAllSources);
        } else {
          askAllResult.hidden = false;
          btnClearAskAll.hidden = false;
          askAllAnswer.textContent = ans;
          const passages = String(msg.passages || '');
          askAllPassages.value = passages;
          askAllPassages.hidden = !passages;
          clearEl(askAllSources);
          (Array.isArray(msg.sources) ? msg.sources : []).forEach((src) => {
            const b = el('button', 'btn btn-normal', (src.title || 'Meeting') + (src.date ? ' (' + src.date + ')' : ''));
            b.type = 'button';
            b.addEventListener('click', () => act('openMeeting', { id: src.id }));
            askAllSources.appendChild(b);
          });
        }
      }
    }
  }

  window.chrome.webview.addEventListener('message', (e) => {
    handleMessage(e && e.data);
  });

  // Initial paint (empty clean state) + signal readiness
  applyPagePalette();
  renderCurrentPage();
  syncSpeakUI();
  send('ready');
})();
