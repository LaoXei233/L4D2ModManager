/* L4D2 模组管理器 · 页面逻辑（无依赖） */
'use strict';

window.__errs = [];
window.addEventListener('error', (e) => { window.__errs.push(String((e && e.message) || e)); });
window.addEventListener('unhandledrejection', (e) => { window.__errs.push('promise: ' + String(e && e.reason)); });

const $ = (s, r = document) => r.querySelector(s);
const $$ = (s, r = document) => [...r.querySelectorAll(s)];
const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => (
  { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]
));
const ico = (n, cls = '') => `<svg class="ico ${cls}" aria-hidden="true"><use href="#i-${n}"></use></svg>`;

/* ------------------------------------------------------- version conflict  */
function fmtBytes(n) {
  n = Number(n) || 0;
  if (n < 1024) return `${n} B`;
  const units = ['KB', 'MB', 'GB'];
  let v = n, i = -1;
  do { v /= 1024; i += 1; } while (v >= 1024 && i < units.length - 1);
  return `${v.toFixed(1)} ${units[i]}`;
}
function fmtTime(sec) {
  if (!sec) return '—';
  const d = new Date(sec * 1000);
  const p = (x) => String(x).padStart(2, '0');
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}`;
}
function conflictOf(id) {
  return (S && S.conflicts || []).find((c) => c.localId === id || c.workshopId === id) || null;
}
function conflictSideText(c, side) {
  const size = side === 'local' ? c.localSize : c.workshopSize;
  const mt = side === 'local' ? c.localMtime : c.workshopMtime;
  const ver = side === 'local' ? c.localVersion : c.workshopVersion;
  const h = side === 'local' ? c.localMd5 : c.workshopMd5;
  return [
    size !== undefined ? fmtBytes(size) : '',
    mt ? fmtTime(mt) : '',
    ver ? `v${ver}` : '',
    h ? `#${h.slice(0, 8)}` : '',
  ].filter(Boolean).join(' · ') || '—';
}
function conflictPickHtml(conflicts, remembered) {
  if (!conflicts || !conflicts.length) return '';
  const mem = remembered || {};
  return `<div class="warn-line">有 ${conflicts.length} 个模组：本地版本与工坊版本内容不同，请选择这次用哪一份。</div>
    <div class="cf-pick-list">${conflicts.map((c, i) => {
      const pick = mem[c.key] === 'workshop' ? 'workshop' : 'local';
      return `
      <div class="cf-pick" data-key="${esc(c.key)}">
        <div class="cf-name">${esc(c.name)} <span class="sub num">${esc(c.key)}</span></div>
        <div class="radio-list">
          <label class="radio"><input type="radio" name="cf_${i}" value="local" ${pick === 'local' ? 'checked' : ''}>
            <span><span class="rl">本地版本${c.localLocation === 'disabled' ? '（disabled）' : ''}</span><br>
            <span class="rd">${esc(conflictSideText(c, 'local'))}</span></span></label>
          <label class="radio"><input type="radio" name="cf_${i}" value="workshop" ${pick === 'workshop' ? 'checked' : ''}>
            <span><span class="rl">工坊版本</span><br>
            <span class="rd">${esc(conflictSideText(c, 'workshop'))}</span></span></label>
        </div>
      </div>`; }).join('')}</div>`;
}
function collectConflictChoices(root) {
  const out = {};
  (root || document).querySelectorAll('.cf-pick').forEach((el) => {
    const r = el.querySelector('input[type=radio]:checked');
    if (r) out[el.dataset.key] = r.value;
  });
  return out;
}
async function askConflictChoices(conflicts, title = '版本冲突') {
  const res = await openDialog({
    title,
    html: `<div class="sub">这些模组在本地（addons 根 / disabled）与 addons\\workshop 里各有一份，内容不同。选这次用哪一份（默认不记住，每次都问；可在设置里打开「记住每个整合包的选择」）。</div>${conflictPickHtml(conflicts)}`,
    buttons: [{ label: '取消', value: null, kind: 'ghost' }, { label: '确定', value: 'ok', kind: 'primary' }],
    wide: true,
  });
  if (!res || res.value !== 'ok') return null;
  return collectConflictChoices(res.body);
}
function showConflictSummary() {
  if (!S || !S.conflicts || !S.conflicts.length) return;
  openDialog({
    title: `发现 ${S.conflicts.length} 个版本冲突`,
    html: `<div class="sub">这些模组本地（addons 根 / disabled）与 addons\\workshop 各有一份、内容不同。切到模组看详情，或切换整合包时选择用哪一份。</div>
      <div class="cf-list">${S.conflicts.map((c) => `
        <div class="cf-row">
          <div class="cf-name">${esc(c.name)} <span class="sub num">${esc(c.key)}</span></div>
          <div class="sub">本地：${esc(conflictSideText(c, 'local'))}</div>
          <div class="sub">工坊：${esc(conflictSideText(c, 'workshop'))}</div>
        </div>`).join('')}</div>`,
    buttons: [{ label: '知道了', value: 'ok', kind: 'primary' }],
    wide: true,
  });
}

/* ------------------------------------------------------------------ state */
let S = null;
let ready = false;
let busy = 0;

const ui = {
  view: 'mods',
  sel: new Set(),
  current: null,
  pack: null,
  overlay: [],        // 左侧列表的勾选（唯一一套：叠加启用 + 批量操作都用它；顺序 = 列表顺序）
  packQ: '',
  packFilter: 'all',
  packSort: 'order',
  account: 'all',
  sub: null,          // 当前查看的订阅工坊 ID
  packMember: null,   // 当前查看的整合包模组 key
};
const filters = { q: '', state: 'all', source: 'all', loc: 'all', subs: 'all' };
const sort = { key: 'name', dir: 1 };
const pfilters = { q: '', state: 'all', source: 'all', loc: 'all', subs: 'all' };
const psort = { key: 'name', dir: 1 };
const coverCache = new Map();

/* ------------------------------------------------------------------ utils */
function toast(msg, kind = 'ok', ms = 3200) {
  if (!msg) return;
  const box = $('#toasts');
  const el = document.createElement('div');
  el.className = `toast ${kind}`;
  el.textContent = msg;
  box.appendChild(el);
  setTimeout(() => { el.style.opacity = '0'; el.style.transition = 'opacity .2s'; setTimeout(() => el.remove(), 220); }, ms);
}

/* 全屏加载遮罩（1.9.2）：延迟 160ms 出现（短操作不闪）、最短显示 500ms、带文案 */
let busyLabel = '正在加载中…';
let busyShowTimer = 0;
let busyHideTimer = 0;
let busyShownAt = 0;

function setBusy(delta, label) {
  const ov = $('#loadOverlay');
  const txt = $('#loadText');
  if (label && delta > 0) busyLabel = label;
  busy = Math.max(0, busy + delta);
  let bar = $('.busy-bar');
  if (busy > 0 && !bar) {
    bar = document.createElement('div');
    bar.className = 'busy-bar';
    document.body.appendChild(bar);
  } else if (busy === 0 && bar) {
    bar.remove();
  }
  if (!ov) return;
  if (busy > 0) {
    clearTimeout(busyHideTimer);
    if (!ov.classList.contains('show')) {
      if (!busyShowTimer) busyShowTimer = setTimeout(() => {
        busyShowTimer = 0;
        if (busy <= 0) return;
        if (txt) txt.textContent = busyLabel;
        ov.classList.add('show');
        ov.setAttribute('aria-hidden', 'false');
        busyShownAt = Date.now();
      }, 160);
    } else if (txt && label) {
      txt.textContent = busyLabel;
    }
  } else {
    clearTimeout(busyShowTimer);
    busyShowTimer = 0;
    if (ov.classList.contains('show')) {
      const wait = Math.max(0, 500 - (Date.now() - busyShownAt));
      clearTimeout(busyHideTimer);
      busyHideTimer = setTimeout(() => {
        if (busy > 0) return;
        ov.classList.remove('show');
        ov.setAttribute('aria-hidden', 'true');
      }, wait);
    }
  }
}

/* 轻量调用 / 局部 spinner 已表达的调用：不弹全屏遮罩 */
const QUIET_CALLS = new Set([
  'window_min', 'window_toggle_max', 'window_close', 'window_rect', 'window_set_rect',
  'cover', 'cover_wid', 'background_get', 'background_pick', 'background_clear',
  'open_link', 'open_workshop', 'open_addons', 'launch_game', 'reveal', 'settings_set',
]);

/* 全屏遮罩文案（没列出的用默认「正在加载中…」） */
const CALL_TEXT = {
  bootstrap: '正在启动 · 扫描模组…',
  rescan: '正在刷新模组列表…',
  fetch_details: '正在更新 Steam 信息…',
  toggle: '正在切换模组状态…',
  localize: '正在本地化模组…',
  pack_save: '正在保存整合包…',
  pack_switch: '正在切换整合包…',
  overlay_preview: '正在准备叠加…',
  overlay_apply: '正在应用叠加启用…',
  switch_preview: '正在准备切换…',
  pack_archive: '正在归档整合包…',
  pack_archive_info: '正在检查归档内容…',
  pack_archive_many: '正在归档整合包…',
  pack_repair: '正在修复整合包…',
  pack_import: '正在导入整合包…',
  pack_export: '正在导出整合包…',
  pack_export_many: '正在导出整合包…',
  pack_from_folder: '正在从文件夹载入…',
  packs_merge: '正在合并整合包…',
  packs_bulk_edit: '正在批量修改整合包…',
  packs_reorder: '正在保存整合包顺序…',
  conflict_apply: '正在应用版本选择…',
  undo: '正在撤销…',
  choose_game: '正在选择游戏目录…',
  auto_detect: '正在自动检测游戏目录…',
  pack_delete: '正在删除整合包…',
  packs_delete_many: '正在删除整合包…',
  pack_duplicate: '正在复制整合包…',
  pack_problems: '正在检查整合包问题…',
};

async function call(name, ...args) {
  if (!window.pywebview || !window.pywebview.api) {
    toast('后端未就绪', 'error');
    return { ok: false };
  }
  const quiet = QUIET_CALLS.has(name);
  if (!quiet) setBusy(1, CALL_TEXT[name] || '正在加载中…');
  try {
    return (await window.pywebview.api[name](...args)) || { ok: false };
  } catch (e) {
    const msg = (e && e.message) || String(e);
    toast(msg, 'error');
    return { ok: false, message: msg };
  } finally {
    if (!quiet) setBusy(-1);
  }
}

function absorb(r) {
  if (!r) return r;
  if (r.state) {
    S = r.state;
    pruneState();
    renderAll();
  }
  if (r.message) toast(r.message, r.ok === false ? 'error' : 'ok');
  if (r.gameHint) showGameHint();
  if (r.askLaunch) askLaunchGame();
  return r;
}

/* 游戏联动（1.9.4）：操作真的改到游戏会读的文件 + L4D2 正在运行时，提示回游戏刷一次 */
let gameHintOpen = false;
function showGameHint() {
  if (gameHintOpen) return;
  gameHintOpen = true;
  openDialog({
    title: '游戏正在运行',
    html: `<div>模组已经改好了。</div>
      <div style="margin-top:6px">要生效：回游戏 → 打开「<b>附加组件</b>」→ 点一下「<b>返回（Back）</b>」→ 直接开局。</div>
      <div class="sub" style="margin-top:8px">已同步 addonlist.txt，打开菜单就能看到新模组。</div>`,
    buttons: [{ label: '知道了', value: 'ok', kind: 'primary' }],
  }).then(() => { gameHintOpen = false; });
}

/* 切换整合包 / 叠加启用后（1.9.9）：游戏没在跑 → 问要不要现在启动游戏。
   弹窗里的「以后不再询问」= 把设置 ui.askLaunchAfterSwitch 关掉（设置里可再打开）。 */
let askLaunchOpen = false;
function askLaunchGame() {
  if (askLaunchOpen) return;
  askLaunchOpen = true;
  openDialog({
    title: '启动游戏？',
    html: `<div>整合包已经换好了。要现在启动 Left 4 Dead 2 吗？</div>
      <label class="radio" style="margin-top:10px"><input type="checkbox" id="askLaunchNoMore">
        <span><span class="rl">以后不再询问</span><br>
        <span class="rd">之后可在「设置 → 切换整合包后」里重新打开这项询问</span></span></label>`,
    buttons: [{ label: '先不启动', value: 'no', kind: 'ghost' },
              { label: '启动游戏', value: 'yes', kind: 'primary' }],
    onOpen(el) {
      const cb = el.querySelector('#askLaunchNoMore');
      if (cb) cb.addEventListener('change', async () => {
        if (!cb.checked) return;
        S.settings.askLaunchAfterSwitch = false;
        await saveSettings({ askLaunchAfterSwitch: false });
      });
    },
  }).then(async (res) => {
    askLaunchOpen = false;
    if (res && res.value === 'yes') absorb(await call('launch_game'));
  });
}

function pruneState() {
  if (!S) return;
  const ids = new Set(S.entries.map((e) => e.id));
  for (const id of [...ui.sel]) if (!ids.has(id)) ui.sel.delete(id);
  if (ui.current && !ids.has(ui.current)) ui.current = null;
  const names = new Set(S.packs.map((p) => p.name));
  ui.overlay = ui.overlay.filter((n) => names.has(n));
  if (ui.pack && !names.has(ui.pack)) ui.pack = null;
  if (!ui.pack && S.packs.length) ui.pack = S.activePacks[0] && names.has(S.activePacks[0]) ? S.activePacks[0] : S.packs[0].name;
  const accKeys = new Set(['all', ...S.accounts.map((a) => a.key)]);
  if (!accKeys.has(ui.account)) ui.account = 'all';
  const wids = new Set(S.subs.map((r) => r.wid));
  if (ui.sub && !wids.has(ui.sub)) ui.sub = null;
}

/* ------------------------------------------------------------------ theme */
const mq = window.matchMedia('(prefers-color-scheme: dark)');

function applySettings(settings) {
  if (!settings) return;
  const html = document.documentElement;
  html.dataset.theme = settings.theme === 'system'
    ? (mq.matches ? 'dark' : 'light')
    : settings.theme;
  html.dataset.density = settings.density === 'compact' ? 'compact' : 'standard';
  html.style.setProperty('--glass', String(settings.glass ?? 0.72));
  html.style.setProperty('--blur', `${settings.blur ?? 18}px`);
}
mq.addEventListener('change', () => { if (S) applySettings(S.settings); });

async function saveSettings(patch) {
  const r = await call('settings_set', patch);
  if (r.ok) {
    S.settings = r.settings;
    applySettings(S.settings);
  }
}

/* ------------------------------------------------------------------- boot */
function applyBackground(data) {
  const bd = document.querySelector('.backdrop');
  if (!bd) return;
  if (data) {
    bd.style.backgroundImage = `url("${data}")`;
    bd.classList.add('bg-image');
  } else {
    bd.style.backgroundImage = '';
    bd.classList.remove('bg-image');
  }
}
async function loadBackground() {
  try {
    const r = await call('background_get');
    if (r && r.ok) applyBackground(r.data || '');
  } catch (err) { /* ignore */ }
}

async function boot() {
  if (ready) return;
  const r = await call('bootstrap');
  if (!r.ok) { toast('初始化失败', 'error'); return; }
  S = r.state;
  ready = true;
  applySettings(S.settings);
  pruneState();
  ui.pack = ui.pack || (S.packs[0] ? S.packs[0].name : null);
  renderAll();
  if (r.message) toast(r.message, 'ok', 2200);
  if (!S.addonsDir) toast('未检测到游戏目录，请点左下角「更换游戏目录」', 'warn', 5000);
  showConflictSummary();
  loadBackground();
  setTimeout(maybeAutoTour, 700);
}

/* -------------------------------------------------- frameless window chrome */
function initTitlebar() {
  const bar = $('#titlebar');
  if (!bar) return;
  const click = (id, fn) => { const el = $(id); if (el) el.addEventListener('click', fn); };
  click('#winMin', async () => { await call('window_min'); });
  click('#winMax', async () => { await call('window_toggle_max'); });
  click('#winClose', async () => { await call('window_close'); });
  let drag = null;
  bar.addEventListener('mousedown', (e) => {
    if (e.button !== 0 || e.target.closest('button')) return;
    drag = { dx: e.clientX, dy: e.clientY };
    e.preventDefault();
  });
  bar.addEventListener('dblclick', async (e) => {
    if (e.target.closest('button')) return;
    await call('window_toggle_max');
  });
  window.addEventListener('mousemove', (e) => {
    if (!drag) return;
    const x = e.screenX - drag.dx;
    const y = e.screenY - drag.dy;
    try {
      window.pywebview._jsApiCallback('pywebviewMoveWindow', [x, y], 'move');
    } catch (err) {
      call('window_set_rect', Math.round(x), Math.round(y),
           window.outerWidth || 1200, window.outerHeight || 800);
    }
  });
  window.addEventListener('mouseup', () => { drag = null; });
}

function initWindowResize() {
  const EDGE = 6;
  const CURSORS = { n: 'ns-resize', s: 'ns-resize', e: 'ew-resize', w: 'ew-resize',
    ne: 'nesw-resize', sw: 'nesw-resize', nw: 'nwse-resize', se: 'nwse-resize' };
  const edgeOf = (e) => {
    const w = window.innerWidth, h = window.innerHeight;
    let dir = '';
    if (e.clientY <= EDGE) dir += 'n'; else if (e.clientY >= h - EDGE) dir += 's';
    if (e.clientX <= EDGE) dir += 'w'; else if (e.clientX >= w - EDGE) dir += 'e';
    return dir;
  };
  let st = null;
  let raf = 0;
  let last = null;
  document.addEventListener('mousemove', (e) => {
    if (st) return;
    document.body.style.cursor = CURSORS[edgeOf(e)] || '';
  });
  document.addEventListener('mousedown', async (e) => {
    if (e.button !== 0) return;
    const dir = edgeOf(e);
    if (!dir) return;
    e.preventDefault();
    const r = await call('window_rect');
    if (!r || !r.ok) return;
    st = { dir, sx: e.screenX, sy: e.screenY, x: r.x, y: r.y, w: r.w, h: r.h };
  });
  window.addEventListener('mousemove', (e) => {
    if (!st) return;
    last = e;
    if (raf) return;
    raf = requestAnimationFrame(() => {
      raf = 0;
      if (!last || !st) return;
      const dx = last.screenX - st.sx, dy = last.screenY - st.sy;
      let x = st.x, y = st.y, w = st.w, h = st.h;
      if (st.dir.includes('e')) w = st.w + dx;
      if (st.dir.includes('s')) h = st.h + dy;
      if (st.dir.includes('w')) { w = st.w - dx; x = st.x + dx; }
      if (st.dir.includes('n')) { h = st.h - dy; y = st.y + dy; }
      if (w < 1040) { if (st.dir.includes('w')) x = st.x + (st.w - 1040); w = 1040; }
      if (h < 640) { if (st.dir.includes('n')) y = st.y + (st.h - 640); h = 640; }
      call('window_set_rect', Math.round(x), Math.round(y), Math.round(w), Math.round(h));
    });
  });
  window.addEventListener('mouseup', () => { st = null; last = null; });
}

window.addEventListener('pywebviewready', boot);
window.addEventListener('DOMContentLoaded', () => {
  setTimeout(() => { if (!ready && window.pywebview) boot(); }, 300);
  setTimeout(() => { if (!ready && window.pywebview) boot(); }, 1200);
});

/* ------------------------------------------------------------------ shell */
const VIEW_TITLES = { mods: '模组管理', packs: '整合包', subs: 'Steam 订阅' };

function renderShell() {
  $('#versionText').textContent = `v${S.version}`;
  $('#gamePath').textContent = S.addonsDir || '未检测到游戏目录';
  $('#gamePath').title = S.addonsDir || '';
  $('#navMods').textContent = String(S.entries.length);
  $('#navPacks').textContent = String(S.packs.length);
  $('#navSubs').textContent = String(S.subs.length);

  for (const b of $$('#nav .nav-item[data-view]')) {
    b.classList.toggle('active', b.dataset.view === ui.view);
  }
  $('#pageTitle').textContent = VIEW_TITLES[ui.view] || '';
  const subs = {
    mods: S.addonsDir ? 'addons 与 disabled 直接启停，workshop 内模组先本地化' : '未检测到游戏目录',
    packs: S.activePacks.length ? `当前生效：${S.activePacks.join(' + ')}` : '没有生效的整合包',
    subs: S.accounts.length ? `本机 ${S.accounts.length} 个账号，共 ${S.subs.length} 项订阅` : '没有检测到本机订阅文件',
  };
  $('#pageSub').textContent = subs[ui.view] || '';
  $('#undoHint').textContent = S.undoDepth ? `可撤销 ${S.undoDepth} 步` : '';

  for (const [id, view] of [['viewMods', 'mods'], ['viewPacks', 'packs'], ['viewSubs', 'subs']]) {
    $(`#${id}`).classList.toggle('hidden', ui.view !== view);
  }
}

/* ------------------------------------------------------------------- kpis */
function countData() {
  const e = S.entries;
  const total = e.length;
  const enabled = e.filter((x) => x.enabled).length;
  const disabled = e.filter((x) => x.localized && !x.enabled).length;
  const unloc = e.filter((x) => !x.localized).length;
  const ws = e.filter((x) => x.wid).length;
  return { total, enabled, disabled, unloc, ws };
}

function renderKpis() {
  const c = countData();
  const loc = c.enabled + c.disabled;
  const rate = loc ? (c.enabled / loc * 100).toFixed(1) : '0.0';
  const items = [
    ['模组总数', c.total, S.addonsDir ? 'addons 全量扫描' : '等待选择目录'],
    ['已启用', c.enabled, `占本地化 ${rate}%`],
    ['已禁用', c.disabled, 'addons\\disabled'],
    ['未本地化', c.unloc, 'addons\\workshop'],
    ['工坊模组', c.ws, `订阅列表 ${S.subs.length} 项`],
  ];
  $('#kpis').innerHTML = items.map(([label, value, sub]) => `
    <div class="glass kpi">
      <span class="kpi-label">${esc(label)}</span>
      <span class="kpi-value num">${value}</span>
      <span class="kpi-sub">${esc(sub)}</span>
    </div>`).join('');
}

/* ------------------------------------------------------------------- mods */
function entryMatches(e) {
  const q = filters.q.trim().toLowerCase();
  if (q) {
    const hay = `${e.name} ${e.filename} ${e.wid} ${e.author} ${e.tagsAll.join(' ')} ${e.description}`.toLowerCase();
    if (!hay.includes(q)) return false;
  }
  if (filters.state === 'enabled' && !e.enabled) return false;
  if (filters.state === 'disabled' && !(e.localized && !e.enabled)) return false;
  if (filters.source === 'workshop' && !e.wid) return false;
  if (filters.source === 'local' && e.wid) return false;
  if (filters.loc === 'yes' && !e.localized) return false;
  if (filters.loc === 'no' && e.localized) return false;
  if (filters.subs === 'yes' && !e.subscribed) return false;
  if (filters.subs === 'no' && e.subscribed) return false;
  return true;
}

const SORT_KEYS = {
  state: (e) => (e.enabled ? 0 : e.localized ? 1 : 2),
  name: (e) => (e.name || '').toLowerCase(),
  wid: (e) => e.wid || '',
  source: (e) => (e.wid ? 0 : 1),
  loc: (e) => (e.localized ? 0 : 1),
  subs: (e) => (e.subscribed ? 0 : 1),
  tags: (e) => (e.tags || []).join(','),
  size: (e) => e.size,
};

function filteredEntries() {
  const rows = S.entries.filter(entryMatches);
  const key = SORT_KEYS[sort.key] || SORT_KEYS.name;
  rows.sort((a, b) => {
    const ka = key(a), kb = key(b);
    if (ka < kb) return -sort.dir;
    if (ka > kb) return sort.dir;
    return (a.name || '').localeCompare(b.name || '', 'zh');
  });
  return rows;
}

function renderMods() {
  if (!S) return;
  const rows = filteredEntries();
  const body = $('#modsBody');
  const html = rows.map((e) => {
    const st = !e.localized ? 'unloc' : (e.enabled ? 'on' : 'off');
    const stText = !e.localized ? '未本地化' : (e.enabled ? '启用' : '禁用');
    const tags = e.tags.slice(0, 3).map((t) => `<span class="tag">${esc(t)}</span>`).join('');
    return `<tr data-id="${e.id}" class="${ui.sel.has(e.id) ? 'sel' : ''} ${ui.current === e.id ? 'cur' : ''}">
      <td class="c-cb"><input type="checkbox" data-cb="${e.id}" ${ui.sel.has(e.id) ? 'checked' : ''} aria-label="选择"></td>
      <td class="c-state"><span class="dot ${st}"></span>${stText}</td>
      <td class="c-name" title="${esc(e.filename)}">${esc(e.name)}${e.conflict ? '<span class="badge conflict">冲突</span>' : ''}${e.error ? '<span class="badge bad">损坏</span>' : ''}</td>
      <td class="c-wid num">${esc(e.wid || '—')}</td>
      <td class="c-src">${e.wid ? '工坊' : '本地'}</td>
      <td class="c-loc">${e.localized ? '是' : '否'}</td>
      <td class="c-sub">${e.subscribed ? ico('check', 'ok') : ''}</td>
      <td class="c-tags">${tags}</td>
      <td class="c-size num">${esc(e.sizeText)}</td>
    </tr>`;
  }).join('');
  body.innerHTML = html || `<tr><td colspan="9" class="empty">没有匹配的模组</td></tr>`;
  $('#modCount').textContent = `显示 ${rows.length} / ${S.entries.length}`;
  syncFilterLabels();
  $('#checkAll').checked = rows.length > 0 && rows.every((e) => ui.sel.has(e.id));
  // header sort arrows
  for (const th of $$('#modsTable thead th[data-sort]')) {
    th.classList.toggle('sorted', th.dataset.sort === sort.key);
    const old = th.querySelector('.arrow');
    if (old) old.remove();
    if (th.dataset.sort === sort.key) {
      const s = document.createElement('span');
      s.className = 'arrow';
      s.textContent = sort.dir > 0 ? '↑' : '↓';
      th.appendChild(s);
    }
  }
}

/* ----------------------------------------------------------------- detail */
function coverPlaceholder() {
  return `<div class="cover"><span class="sub">${ico('image')} 无封面</span></div>`;
}

async function renderDetail() {
  const box = $('#detail');
  const e = ui.current ? S.entries.find((x) => x.id === ui.current) : null;
  if (!e) {
    box.innerHTML = `<div class="d-empty">${ico('cursor')}<div style="margin-top:8px">选择一个模组查看详情</div></div>`;
    return;
  }
  const kind = e.wid
    ? `Steam 创意工坊 · ${e.wid} · ${e.subscribed ? '已订阅' : '未订阅'}`
    : '本地模组';
  const cf = conflictOf(e.id);
  const cfHtml = cf ? `
    <div class="conflict-box">
      <div class="cf-title">${ico('info')} 版本冲突：本地与工坊内容不同</div>
      <div class="cf-side"><b>本地</b><span>${esc(conflictSideText(cf, 'local'))}</span></div>
      <div class="cf-side"><b>工坊</b><span>${esc(conflictSideText(cf, 'workshop'))}</span></div>
      <div class="d-actions">
        <button class="btn ghost" data-cact="local">用本地版本</button>
        <button class="btn ghost" data-cact="workshop">用工坊版本</button>
      </div>
    </div>` : '';
  box.innerHTML = `
    <div class="cover" id="detailCover"><div class="cv-loading"><span class="cv-spin"></span><span>加载封面…</span></div></div>
    <div class="d-name">${esc(e.name)}</div>
    <div class="d-kind">${esc(kind)}</div>
    <div class="d-meta">${[
      e.author ? `作者：${e.author}` : '',
      e.addonTitle && e.addonTitle !== e.name ? `VPK 内标题：${e.addonTitle}` : '',
      e.version ? `版本：${e.version}` : '',
      `大小：${e.sizeText} · ${e.entriesCount} 个文件条目`,
      `状态：${!e.localized ? '未本地化（在 addons\\\\workshop 里）' : (e.enabled ? '已启用' : '已禁用')}`,
      `路径：${e.filename}`,
    ].filter(Boolean).join('\n')}</div>
    <div class="d-tags">${(e.tagsAll || []).map((t) => `<span class="tag">${esc(t)}</span>`).join('') || '<span class="sub">未标注类型</span>'}</div>
    ${cfHtml}
    <div class="d-actions">
      ${e.wid ? `<button class="btn ghost" data-dact="ws">${ico('external')}工坊页面</button>` : ''}
      <button class="btn ghost" data-dact="loc">${ico(e.localized ? 'toggle' : 'download')}${e.localized ? (e.enabled ? '禁用' : '启用') : '本地化…'}</button>
      <button class="btn ghost" data-dact="reveal">${ico('location')}文件位置</button>
    </div>
    <div class="d-desc">${esc(e.description || '（无简介）')}</div>`;

  const box2 = $('#detailCover');
  if (e.hasCover) {
    let src = coverCache.get(e.id);
    if (!src) {
      const r = await call('cover', e.id);
      if (r && r.ok) { src = r.src; coverCache.set(e.id, src); }
    }
    if (ui.current === e.id && src) {
      box2.innerHTML = `<img alt="" src="${src}">`;
    } else if (ui.current === e.id) {
      box2.innerHTML = `<span class="sub">无封面</span>`;
    }
  } else {
    box2.innerHTML = `<span class="sub">无封面</span>`;
  }
}

/* ------------------------------------------------------------------ packs */
function packMemberRows(pack) {
  const byFile = new Map();     // 本地化（addons 根 / disabled）：同名优先「已启用」
  const wsByFile = new Map();   // addons\workshop（未本地化）
  for (const e of S.entries) {
    const k = e.filename.toLowerCase();
    if (!e.localized) { wsByFile.set(k, e); continue; }
    const cur = byFile.get(k);
    if (!cur || (!cur.enabled && e.enabled)) byFile.set(k, e);
  }
  const folder = new Set((pack.folder || []).map((f) => f.toLowerCase()));
  return pack.members.map((m) => {
    const k = m.toLowerCase();
    const e = byFile.get(k);
    if (e) {
      return {
        key: k, entryId: e.id, hasEntry: true, e,
        state: e.enabled ? '已启用' : '已禁用',
        stateKey: e.enabled ? 'enabled' : 'disabled',
        cls: e.enabled ? 'on' : 'off',
        name: e.name, filename: e.filename,
        source: e.wid ? '工坊' : '本地', wid: e.wid || '',
        localized: true, subscribed: e.subscribed,
        conflict: !!e.conflict,
        tags: e.tagsAll || [], size: e.size, sizeText: e.sizeText,
        author: e.author || '',
      };
    }
    if (folder.has(k)) {
      return { key: k, entryId: '', hasEntry: false, e: null, state: '包文件夹', stateKey: 'folder',
        cls: 'off', name: '（切换时从包文件夹复制）', filename: m, source: '—', wid: '',
        localized: true, subscribed: false, tags: [], size: 0, sizeText: '—', author: '' };
    }
    const w = wsByFile.get(k);
    if (w) {
      return {
        key: k, entryId: w.id, hasEntry: true, e: w,
        state: '未本地化', stateKey: 'unlocalized', cls: 'unloc',
        name: w.name, filename: w.filename,
        source: w.wid ? '工坊' : '本地', wid: w.wid || '',
        localized: false, subscribed: w.subscribed,
        conflict: !!w.conflict,
        tags: w.tagsAll || [], size: w.size, sizeText: w.sizeText,
        author: w.author || '',
      };
    }
    return { key: k, entryId: '', hasEntry: false, e: null, state: '缺失', stateKey: 'missing',
      cls: 'bad', name: '（找不到这个 VPK）', filename: m, source: '—', wid: '',
      localized: false, subscribed: false, tags: [], size: 0, sizeText: '—', author: '' };
  });
}

function packRowMatches(r) {
  const q = pfilters.q.trim().toLowerCase();
  if (q) {
    const hay = `${r.name} ${r.filename} ${r.wid} ${r.author} ${r.tags.join(' ')}`.toLowerCase();
    if (!hay.includes(q)) return false;
  }
  if (pfilters.state !== 'all' && r.stateKey !== pfilters.state) return false;
  if (pfilters.source === 'workshop' && r.source !== '工坊') return false;
  if (pfilters.source === 'local' && r.source !== '本地') return false;
  if (pfilters.loc === 'yes' && !r.localized) return false;
  if (pfilters.loc === 'no' && r.localized) return false;
  if (pfilters.subs === 'yes' && !r.subscribed) return false;
  if (pfilters.subs === 'no' && r.subscribed) return false;
  return true;
}

const PACK_SORT_KEYS = {
  state: (r) => ['enabled', 'disabled', 'unlocalized', 'folder', 'missing'].indexOf(r.stateKey),
  name: (r) => (r.name || '').toLowerCase(),
  wid: (r) => r.wid || '',
  source: (r) => (r.source === '工坊' ? 0 : 1),
  loc: (r) => (r.localized ? 0 : 1),
  subs: (r) => (r.subscribed ? 0 : 1),
  tags: (r) => (r.tags || []).join(','),
  size: (r) => r.size || 0,
};

function currentPack() {
  return ui.pack ? S.packs.find((p) => p.name === ui.pack) : null;
}

function renderPackMembers() {
  const pack = currentPack();
  const tbody = $('#packMembers');
  if (!pack) {
    tbody.innerHTML = '';
    $('#packCountText').textContent = '';
    renderPackMemberDetail();
    return;
  }
  const all = packMemberRows(pack);
  const rows = all.filter(packRowMatches);
  const keyFn = PACK_SORT_KEYS[psort.key] || PACK_SORT_KEYS.name;
  rows.sort((a, b) => {
    const ka = keyFn(a), kb = keyFn(b);
    if (ka < kb) return -psort.dir;
    if (ka > kb) return psort.dir;
    return (a.name || '').localeCompare(b.name || '', 'zh');
  });
  tbody.innerHTML = rows.map((r) => `
    <tr data-key="${esc(r.key)}" class="${ui.packMember === r.key ? 'cur' : ''}">
      <td class="c-state"><span class="dot ${r.cls}"></span>${esc(r.state)}</td>
      <td class="c-name" title="${esc(r.filename)}">${esc(r.name)}${r.conflict ? '<span class="badge conflict">冲突</span>' : ''}</td>
      <td class="num c-wid">${esc(r.wid || '—')}</td>
      <td class="c-src">${esc(r.source)}</td>
      <td class="c-loc">${r.hasEntry ? (r.localized ? '是' : '否') : '—'}</td>
      <td class="c-sub">${r.subscribed ? ico('check', 'ok') : ''}</td>
      <td class="c-tags">${(r.tags || []).slice(0, 3).map((x) => `<span class="tag">${esc(x)}</span>`).join('')}</td>
      <td class="c-size num">${esc(r.sizeText)}</td>
    </tr>`).join('') || `<tr><td colspan="8" class="empty">没有匹配的模组</td></tr>`;
  $('#packCountText').textContent = `显示 ${rows.length} / ${pack.count} 个模组`;
  syncPackFilterLabels();
  for (const th of $$('#packTable thead th[data-sort]')) {
    const old = th.querySelector('.arrow');
    if (old) old.remove();
    if (th.dataset.sort === psort.key) {
      const s = document.createElement('span');
      s.className = 'arrow';
      s.textContent = psort.dir > 0 ? '↑' : '↓';
      th.appendChild(s);
    }
  }
  renderPackMemberDetail();
}

async function renderPackMemberDetail() {
  const box = $('#packMemberDetail');
  if (!box) return;
  const pack = currentPack();
  const rows = pack ? packMemberRows(pack) : [];
  const r = ui.packMember ? rows.find((x) => x.key === ui.packMember) : null;
  if (!r) {
    box.innerHTML = `<div class="d-empty">${ico('cursor')}<div style="margin-top:8px">选择一个模组查看详情</div></div>`;
    return;
  }
  const e = r.e;
  if (!e) {
    box.innerHTML = `
      <div class="d-name">${esc(r.filename)}</div>
      <div class="d-kind">整合包模组 · ${esc(r.state)}</div>
      <div class="d-meta">路径：${esc(r.filename)}</div>
      <div class="d-desc">${r.stateKey === 'missing'
        ? '这个 VPK 现在不在 addons 根目录、disabled，也不在包文件夹里。本地化或重新订阅下载之后才能切换启用。'
        : '这个模组保存在包文件夹里，切换整合包时才会复制到 addons 根目录并启用。'}</div>`;
    return;
  }
  const kind = e.wid
    ? `Steam 创意工坊 · ${e.wid} · ${e.subscribed ? '已订阅' : '未订阅'}`
    : '本地模组';
  const meta = [
    e.author ? `作者：${e.author}` : '',
    e.addonTitle && e.addonTitle !== e.name ? `VPK 内标题：${e.addonTitle}` : '',
    e.version ? `版本：${e.version}` : '',
    `大小：${e.sizeText} · ${e.entriesCount} 个文件条目`,
    `状态：${!e.localized ? '未本地化（在 addons\\\\workshop 里）' : (e.enabled ? '已启用' : '已禁用')}`,
    `路径：${e.filename}`,
  ].filter(Boolean).join('\n');
  box.innerHTML = `
    <div class="cover" id="pmCover"><div class="cv-loading"><span class="cv-spin"></span><span>加载封面…</span></div></div>
    <div class="d-name">${esc(e.name)}</div>
    <div class="d-kind">${esc(kind)}</div>
    <div class="d-meta">${esc(meta)}</div>
    <div class="d-tags">${(e.tagsAll || []).map((x) => `<span class="tag">${esc(x)}</span>`).join('') || '<span class="sub">未标注类型</span>'}</div>
    <div class="d-actions">
      ${e.wid ? `<button class="btn ghost" data-pmact="ws">${ico('external')}工坊页面</button>` : ''}
      <button class="btn ghost" data-pmact="toggle">${ico(e.localized ? 'toggle' : 'download')}${e.localized ? (e.enabled ? '禁用' : '启用') : '本地化…'}</button>
      <button class="btn ghost" data-pmact="reveal">${ico('location')}文件位置</button>
    </div>
    <div class="d-desc">${esc(e.description || '（无简介）')}</div>`;
  const cacheKey = e.id;
  let src = coverCache.get(cacheKey);
  if (!src) {
    const rr = await call('cover', e.id);
    if (rr && rr.ok) { src = rr.src; coverCache.set(cacheKey, src); }
  }
  const cov = $('#pmCover');
  if (cov && ui.packMember === r.key) {
    cov.innerHTML = src ? `<img alt="" src="${src}">` : `<span class="sub">无封面</span>`;
  }
}

/* ---------------------------------------------------------- pack list view */
const PACK_FILTERS = [['all', '全部'], ['active', '已启用'], ['inactive', '未启用'], ['drift', '已偏离']];
const PACK_SORTS = [['order', '手动顺序'], ['name', '名称'], ['count', '模组数'], ['unloc', '未本地化数']];

function packHealth(name) {
  return (S && S.packHealth && S.packHealth[name]) || null;
}

function packStateOf(p) {
  const h = packHealth(p.name);
  if (!h) return { cls: 'off', text: '未启用' };
  if (h.active) {
    const modeTxt = h.mode === 'overlay' ? '叠加' : '独占';
    if (!h.ok) return { cls: 'warn', text: `已启用（${modeTxt}）· 已偏离${h.summary ? ' · ' + h.summary : ''}` };
    return { cls: 'on', text: `已启用（${modeTxt}）` };
  }
  return { cls: 'off', text: '未启用' };
}

function visiblePacks() {
  const q = (ui.packQ || '').trim().toLowerCase();
  let list = S.packs.filter((p) => {
    if (q && !`${p.name} ${p.description || ''}`.toLowerCase().includes(q)) return false;
    const h = packHealth(p.name) || {};
    if (ui.packFilter === 'active' && !h.active) return false;
    if (ui.packFilter === 'inactive' && h.active) return false;
    if (ui.packFilter === 'drift' && !(h.active && !h.ok)) return false;
    return true;
  });
  if (ui.packSort === 'name') list = list.slice().sort((a, b) => a.name.localeCompare(b.name, 'zh'));
  else if (ui.packSort === 'count') list = list.slice().sort((a, b) => b.count - a.count);
  else if (ui.packSort === 'unloc') {
    const n = (p) => ((packHealth(p.name) || {}).counts || {}).unlocalized || 0;
    list = list.slice().sort((a, b) => n(b) - n(a));
  }
  return list;
}

function orderedOverlay() {
  return S.packs.filter((p) => ui.overlay.includes(p.name)).map((p) => p.name);
}

function syncPackListLabels() {
  const f = PACK_FILTERS.find(([v]) => v === ui.packFilter);
  const fe = $('#ddPackFilter .pv');
  if (fe && f) fe.textContent = f[1];
  const s = PACK_SORTS.find(([v]) => v === ui.packSort);
  const se = $('#ddPackSort .pv');
  if (se && s) se.textContent = s[1];
}

function renderPacks() {
  if (!S) return;
  const canDrag = ui.packSort === 'order' && !(ui.packQ || '').trim() && ui.packFilter === 'all';
  const rows = visiblePacks();
  const listHtml = rows.map((p) => {
    const checked = ui.overlay.includes(p.name);
    const st = packStateOf(p);
    const h = packHealth(p.name) || {};
    return `<div class="pack-row ${ui.pack === p.name ? 'cur' : ''}" data-pack="${esc(p.name)}"
        draggable="${canDrag ? 'true' : 'false'}" title="双击改名 · 右键更多操作">
      <input type="checkbox" data-pick="${esc(p.name)}" ${checked ? 'checked' : ''} title="勾选：叠加启用 / 批量操作都按勾选的包走" aria-label="选中整合包">
      <div class="pmain">
        <div class="pline">
          <span class="pname" title="${esc(p.name)}">${esc(p.name)}</span>
          <span class="pcount num">${p.count}</span>
        </div>
        <div class="pstate" title="${esc(st.text)}"><span class="dot ${st.cls}"></span>${esc(st.text)}${h.conflicts ? ` · 冲突 ${h.conflicts}` : ''}</div>
      </div>
      <span class="row-acts">
        <button class="icon-btn" data-pact="switch" title="切换这个整合包">${ico('toggle')}</button>
        <button class="icon-btn" data-pact="edit" title="编辑这个整合包">${ico('edit')}</button>
      </span>
    </div>`;
  }).join('');
  $('#packList').innerHTML = listHtml || `<div class="empty">${S.packs.length ? '没有匹配的整合包' : '还没有整合包'}</div>`;
  $('#packCount').textContent = String(S.packs.length);
  $('#navPacks').textContent = String(S.packs.length);
  const bar = $('#packBulkBar');
  if (bar) {
    const selCount = orderedOverlay().length;
    bar.classList.toggle('hidden', selCount === 0);
    const bc = $('#packBulkCount');
    if (bc) bc.textContent = `已选 ${selCount} 个整合包`;
  }
  syncPackListLabels();

  const pack = currentPack();
  const titleEl = $('#packTitle');
  const statusEl = $('#packStatus');
  const descEl = $('#packDesc');
  const statsEl = $('#packStats');
  if (!pack) {
    titleEl.textContent = '还没有整合包';
    statusEl.textContent = '';
    descEl.textContent = '点左上角 + 新建，或在主列表选中模组后「从主列表选中新建」。';
    statsEl.innerHTML = '';
    ui.packMember = null;
    renderPackMembers();
    return;
  }
  if (ui.packMember && !pack.members.some((m) => m.toLowerCase() === ui.packMember)) ui.packMember = null;
  titleEl.textContent = `${pack.name} · ${pack.count} 个模组`;
  descEl.textContent = pack.description || '';
  const drift = S.drift || { text: '' };
  statusEl.textContent = drift.text || '';
  statusEl.classList.toggle('drift', !!(drift && drift.ok === false && drift.label));

  const all = packMemberRows(pack);
  const cnt = { enabled: 0, disabled: 0, unlocalized: 0, folder: 0, missing: 0 };
  for (const r of all) cnt[r.stateKey] = (cnt[r.stateKey] || 0) + 1;
  statsEl.innerHTML = [
    ['已启用', cnt.enabled, ''], ['已禁用', cnt.disabled, ''],
    ['未本地化', cnt.unlocalized, cnt.unlocalized ? 'warn' : ''],
    ['包文件夹', cnt.folder, ''], ['缺失', cnt.missing, cnt.missing ? 'bad' : ''],
  ].map(([label, v, cls]) => `<span class="chip ${cls}">${label} <b class="num">${v}</b></span>`).join('');
  renderPackMembers();
}

/* ------------------------------------------------------------------- subs */
function renderSubs() {
  if (!S) return;
  // account pill label
  const acc = ui.account === 'all' ? null : S.accounts.find((a) => a.key === ui.account);
  const accLabel = acc ? `${acc.label}（${acc.count}）` : '全部账号';
  const accBtn = $('#ddAccount .pv');
  if (accBtn) accBtn.textContent = accLabel;

  let rows = S.subs;
  if (ui.account !== 'all' && acc) rows = rows.filter((r) => r.accounts.includes(acc.label));
  $('#subsBody').innerHTML = rows.map((r) => `
    <tr data-wid="${esc(r.wid)}" class="${ui.sub === r.wid ? 'cur' : ''}">
      <td class="num c-wid">${esc(r.wid)}</td>
      <td class="c-name" title="${esc(r.title)}">${esc(r.title)}</td>
      <td class="c-state"><span class="dot ${r.status === '已启用' ? 'on' : r.status === '未本地化' ? 'unloc' : 'off'}"></span>${esc(r.status)}</td>
      <td class="num">${esc(r.timeText)}</td>
      <td>${esc(r.accounts.join('、'))}</td>
    </tr>`).join('') || '<tr><td colspan="5" class="empty">没有订阅记录</td></tr>';
  $('#subsHint').textContent = `共 ${S.subs.length} 项订阅` + (rows.length !== S.subs.length ? ` · 当前显示 ${rows.length}` : '');
  renderSubDetail();
}

async function renderSubDetail() {
  const box = $('#subDetail');
  if (!box) return;
  const row = ui.sub ? S.subs.find((r) => r.wid === ui.sub) : null;
  if (!row) {
    box.innerHTML = `<div class="d-empty">${ico('cloud')}<div style="margin-top:8px">选择一项订阅查看详情</div></div>`;
    return;
  }
  const e = S.entries.find((x) => x.wid === row.wid) || null;
  const kind = `Steam 创意工坊 · ${row.wid} · ${row.status}`;
  const meta = [
    row.author ? `作者：${row.author}` : '',
    row.timeText && row.timeText !== '—' ? `订阅时间：${row.timeText}` : '',
    row.accounts.length ? `账号：${row.accounts.join('、')}` : '',
    row.sizeText && row.sizeText !== '—' ? `大小：${row.sizeText}` : '',
    e ? `状态：${e.localized ? (e.enabled ? '已启用' : '已禁用') : '未本地化（在 addons\\workshop 里）'}` : '状态：未安装到本地 addons',
    e ? `路径：${e.filename}` : '',
  ].filter(Boolean).join('\n');
  const tags = (row.tags || []).map((x) => `<span class="tag">${esc(x)}</span>`).join('') || '<span class="sub">未标注类型</span>';
  const actions = [
    `<button class="btn ghost" data-sact="ws">${ico('external')}工坊页面</button>`,
    e && !e.localized ? `<button class="btn ghost" data-sact="loc">${ico('download')}本地化…</button>` : '',
    e && e.localized ? `<button class="btn ghost" data-sact="toggle">${ico('toggle')}${e.enabled ? '禁用' : '启用'}</button>` : '',
    e ? `<button class="btn ghost" data-sact="reveal">${ico('location')}文件位置</button>` : '',
  ].filter(Boolean).join('');
  box.innerHTML = `
    <div class="cover" id="subCover"><div class="cv-loading"><span class="cv-spin"></span><span>加载封面…</span></div></div>
    <div class="d-name">${esc(row.title)}</div>
    <div class="d-kind">${esc(kind)}</div>
    <div class="d-meta">${esc(meta)}</div>
    <div class="d-tags">${tags}</div>
    <div class="d-actions">${actions}</div>
    <div class="d-desc">${esc(row.description || '（无简介）')}</div>`;

  const cacheKey = e ? e.id : ('wid:' + row.wid);
  let src = coverCache.get(cacheKey);
  if (!src) {
    const r = await call(e ? 'cover' : 'cover_wid', e ? e.id : row.wid);
    if (r && r.ok) { src = r.src; coverCache.set(cacheKey, src); }
  }
  const cov = $('#subCover');
  if (cov && ui.sub === row.wid) {
    cov.innerHTML = src ? `<img alt="" src="${src}">` : `<span class="sub">无封面</span>`;
  }
}

/* ------------------------------------------------------------------ render */
function renderAll() {
  if (!S) return;
  renderShell();
  renderKpis();
  renderMods();
  renderDetail();
  renderPacks();
  renderSubs();
}

/* ----------------------------------------------------------------- dialogs */
function openDialog({ title, html, buttons, wide = false, xwide = false, onOpen }) {
  return new Promise((resolve) => {
    const wrap = document.createElement('div');
    wrap.className = 'modal-back';
    const btns = buttons || [
      { label: '取消', value: null, kind: 'ghost' },
      { label: '确定', value: 'ok', kind: 'primary' },
    ];
    wrap.innerHTML = `<div class="modal ${xwide ? 'xl' : (wide ? 'wide' : '')}" role="dialog" aria-modal="true">
      <div class="modal-head"><h2>${esc(title)}</h2><button class="icon-btn" data-close>${ico('x')}</button></div>
      <div class="modal-body">${html}</div>
      <div class="modal-foot">${btns.map((b, i) => `<button class="btn ${b.kind || ''}" data-btn="${i}">${esc(b.label)}</button>`).join('')}</div>
    </div>`;
    document.body.appendChild(wrap);
    const body = wrap.querySelector('.modal-body');
    if (typeof onOpen === 'function') {
      try { onOpen(body, wrap); } catch (e) { console.error(e); window.__errs.push('onOpen: ' + e); }
    }
    const finish = (val) => { wrap.remove(); document.removeEventListener('keydown', onKey); resolve(val); };
    const onKey = (e) => { if (e.key === 'Escape') finish(null); };
    document.addEventListener('keydown', onKey);
    wrap.addEventListener('click', (e) => {
      if (e.target === wrap) { finish(null); return; }
      if (e.target.closest('[data-close]')) { finish(null); return; }
      const b = e.target.closest('[data-btn]');
      if (b) {
        const def = btns[Number(b.dataset.btn)];
        finish({ value: def.value, body });
      }
    });
    const first = wrap.querySelector('[data-btn]:last-child');
    if (first) first.focus();
  });
}

/* ------------------------------------------------------------- onboarding */
/* 初次使用指引：5 步气泡导览，聚光高亮对应界面元素。首次启动自动弹一次，
   设置里「重新查看使用指引」可随时重看；看过或跳过后记 settings.onboardingDone。 */
const TOUR_STEPS = [
  {
    selector: '#gamePath',
    title: '① 确认游戏目录',
    html: '左下角显示当前识别到的 <b>Left 4 Dead 2</b> 路径。没识别到或路径不对，点「<b>更换游戏目录</b>」手动选 <code>Left 4 Dead 2</code> 文件夹；旁边的放大镜按钮 = 重新自动检测。',
  },
  {
    selector: '#modsTable',
    before() { if (ui.view !== 'mods') { ui.view = 'mods'; renderAll(); } },
    title: '② 模组列表',
    html: '这里列出 addons 里的所有 VPK。状态分三种：<b>已启用</b>、<b>已禁用</b>（在 disabled 里）、<b>未本地化</b>（还在 workshop 里）。勾选后点上面的「启用 / 禁用 / 切换」批量操作，<b>双击一行</b>也能单独切换。',
  },
  {
    selector: '#ddLoc',
    before() { if (ui.view !== 'mods') { ui.view = 'mods'; renderAll(); } },
    title: '③ 本地化',
    html: '「本地化」= 把模组复制进 <b>整合包文件夹</b>（<code>addons\\packs\\包名</code>）。未本地化的模组不能直接启用 —— 双击它会弹「本地化」窗口。做完这一步，模组才真正属于某个整合包。',
  },
  {
    selector: '#nav .nav-item[data-view="packs"]',
    title: '④ 整合包',
    html: '整合包 = 一组模组的清单。把常用模组「加入整合包」并保存，之后就能整套切换。推荐顺序：<b>加进包 → 保存（统一本地化）→ 到 Steam 取消全部订阅 → 回来切包</b>。',
  },
  {
    selector: '#btnPackSwitch',
    before() { if (ui.view !== 'packs') { ui.view = 'packs'; renderAll(); } },
    title: '⑤ 切换与撤销',
    html: '选中整合包后点「切换」：<b>独占</b> = 只启用包内、其余全禁用；<b>叠加</b> = 保留其它模组。每次切换都记为一步，随时回「<b>模组管理</b>」工具栏点「<b>撤销</b>」还原。到这里就懂了，开始用吧。',
  },
];

let tourState = null;

function tourTarget(step) {
  if (!step.selector) return null;
  try { return document.querySelector(step.selector); } catch (e) { return null; }
}

/* 计算高亮洞的位置 + 气泡位置（尽量贴在目标下方/上方，放不下就贴目标内或居中） */
function tourLayout() {
  if (!tourState) return;
  const { layer, spot, bubble } = tourState;
  const step = TOUR_STEPS[tourState.i];
  const target = tourTarget(step);
  let rect = null;
  if (target) {
    const r = target.getBoundingClientRect();
    if (r.width > 1 && r.height > 1) rect = r;
  }
  layer.classList.toggle('no-spot', !rect);
  if (rect) {
    const pad = 6;
    const x = Math.max(4, rect.left - pad);
    const y = Math.max(4, rect.top - pad);
    const w = Math.min(window.innerWidth - 8 - x, rect.width + pad * 2);
    const h = Math.min(window.innerHeight - 8 - y, rect.height + pad * 2);
    spot.style.left = `${Math.round(x)}px`;
    spot.style.top = `${Math.round(y)}px`;
    spot.style.width = `${Math.round(w)}px`;
    spot.style.height = `${Math.round(h)}px`;
  }
  const bw = bubble.offsetWidth, bh = bubble.offsetHeight;
  const gap = 14, m = 10;
  const maxX = Math.max(m, window.innerWidth - bw - m);
  const maxY = Math.max(m, window.innerHeight - bh - m);
  let bx, by;
  if (rect) {
    const minX = Math.max(m, Math.min(rect.left, maxX));
    if (window.innerHeight - rect.bottom - gap >= bh) { bx = minX; by = rect.bottom + gap; }
    else if (rect.top - gap >= bh) { bx = minX; by = rect.top - bh - gap; }
    else { bx = rect.right - bw - 8; by = rect.bottom - bh - 8; }
  } else {
    bx = (window.innerWidth - bw) / 2;
    by = (window.innerHeight - bh) / 2;
  }
  bx = Math.max(m, Math.min(maxX, bx));
  by = Math.max(m, Math.min(maxY, by));
  bubble.style.left = `${Math.round(bx)}px`;
  bubble.style.top = `${Math.round(by)}px`;
}

function tourRender() {
  if (!tourState) return;
  const step = TOUR_STEPS[tourState.i];
  if (typeof step.before === 'function') step.before();
  const { layer } = tourState;
  layer.querySelector('#tourKicker').textContent = `新手引导 · ${tourState.i + 1} / ${TOUR_STEPS.length}`;
  layer.querySelector('#tourTitle').textContent = step.title;
  layer.querySelector('#tourText').innerHTML = step.html;
  layer.querySelector('#tourDots').innerHTML = TOUR_STEPS.map((_, n) =>
    `<span class="tour-dot${n === tourState.i ? ' on' : ''}"></span>`).join('');
  const prev = layer.querySelector('#tourPrev');
  const next = layer.querySelector('#tourNext');
  prev.disabled = tourState.i === 0;
  next.textContent = tourState.i === TOUR_STEPS.length - 1 ? '开始使用' : '下一步';
  tourLayout();
}

function tourGo(i) {
  if (!tourState) return;
  if (i < 0) i = 0;
  if (i >= TOUR_STEPS.length) { tourEnd(); return; }
  tourState.i = i;
  tourRender();
}

function tourKey(e) {
  if (!tourState) return;
  if (e.key === 'Escape') { e.preventDefault(); tourEnd(); return; }
  if (e.key === 'ArrowRight') { e.preventDefault(); tourGo(tourState.i + 1); return; }
  if (e.key === 'ArrowLeft') { e.preventDefault(); tourGo(tourState.i - 1); }
}

function startTour() {
  if (tourState) return;
  const layer = document.createElement('div');
  layer.id = 'tourLayer';
  layer.className = 'tour-layer';
  layer.innerHTML = `
    <div class="tour-spot"></div>
    <div class="tour-bubble" role="dialog" aria-modal="true" aria-label="新手指引">
      <div class="tour-kicker" id="tourKicker"></div>
      <div class="tour-title" id="tourTitle"></div>
      <div class="tour-text" id="tourText"></div>
      <div class="tour-foot">
        <div class="tour-dots" id="tourDots"></div>
        <div class="tour-btns">
          <button class="btn ghost" id="tourSkip" type="button">跳过</button>
          <button class="btn ghost" id="tourPrev" type="button">上一步</button>
          <button class="btn primary" id="tourNext" type="button">下一步</button>
        </div>
      </div>
    </div>`;
  document.body.appendChild(layer);
  tourState = {
    i: 0, startView: ui.view, layer,
    spot: layer.querySelector('.tour-spot'),
    bubble: layer.querySelector('.tour-bubble'),
  };
  layer.querySelector('#tourSkip').addEventListener('click', () => tourEnd());
  layer.querySelector('#tourPrev').addEventListener('click', () => tourGo(tourState.i - 1));
  layer.querySelector('#tourNext').addEventListener('click', () => tourGo(tourState.i + 1));
  window.addEventListener('resize', tourLayout);
  document.addEventListener('keydown', tourKey);
  tourRender();
}

function tourEnd() {
  if (!tourState) return;
  const { layer, startView } = tourState;
  window.removeEventListener('resize', tourLayout);
  document.removeEventListener('keydown', tourKey);
  layer.remove();
  tourState = null;
  if (ui.view !== startView) { ui.view = startView; renderAll(); }
  if (S && S.settings && !S.settings.onboardingDone) {
    S.settings.onboardingDone = true;
    saveSettings({ onboardingDone: true });
  }
}

/* 首次启动自动弹：若 boot 后还有汇总弹窗开着，等它关掉再弹（最多等约 30 秒） */
let tourAutoWait = 0;
function maybeAutoTour() {
  if (!ready || !S || tourState) return;
  if (S.settings && S.settings.onboardingDone) return;
  if (document.querySelector('.modal-back')) {
    if (++tourAutoWait <= 40) setTimeout(maybeAutoTour, 800);
    return;
  }
  startTour();
}

/* ------------------------------------------------------------- localize */
// 本地化只有一种方式：复制到整合包文件夹（addons\workshop 原文件保留）
function packDirName(name) {
  const p = (S.packs || []).find((x) => x.name === name);
  return (p && p.dirName) || name;
}

async function askLocalize(ids, packName) {
  const pack = (S.packs || []).find((p) => p.name === packName);
  if (!pack) {
    toast('先在整合包页选中一个整合包，再本地化模组', 'warn');
    return null;
  }
  const dir = `addons\\packs\\${packDirName(pack.name)}\\`;
  const res = await openDialog({
    title: `本地化 ${ids.length} 个模组`,
    html: `<div class="sub">来源：addons\\workshop\\</div>
      <div class="radio-list">
        <label class="radio"><input type="radio" name="locmode" value="copy_pack" checked>
          <span><span class="rl">复制到整合包文件夹</span><br>
          <span class="rd">${esc(dir)}（保留原文件）</span></span></label>
      </div>
      <div class="warn-line">本地化会复制 vpk 与封面；之后可用「撤销」还原。</div>`,
    buttons: [{ label: '取消', value: null, kind: 'ghost' }, { label: '本地化', value: 'ok', kind: 'primary' }],
  });
  if (!res || res.value !== 'ok') return null;
  return 'copy_pack';
}

async function runLocalize(ids, packName) {
  if (!ids.length) return;
  const name = (packName && S.packs.some((p) => p.name === packName)) ? packName : ui.pack;
  const mode = await askLocalize(ids, name);
  if (!mode) return;
  absorb(await call('localize', ids, mode, name || ''));
}

/* --------------------------------------------------------------- switch */
function planLines(p) {
  const lines = [];
  if (p.folderCopies.length) lines.push(`包文件夹复制 ${p.folderCopies.length} 个`);
  if (p.duplicates.length) lines.push(`同名模组 ${p.duplicates.length} 个（先勾的生效）：${p.duplicates.slice(0, 4).join('、')}`);
  if (p.unlocalized.length) lines.push(`未本地化跳过 ${p.unlocalized.length} 个：${p.unlocalized.slice(0, 4).join('、')}`);
  if (p.missing.length) lines.push(`缺失跳过 ${p.missing.length} 个：${p.missing.slice(0, 4).join('、')}`);
  if (p.conflicts.length) lines.push(`重名冲突 ${p.conflicts.length} 个：${p.conflicts.slice(0, 4).join('、')}`);
  return lines.map((l) => `<div class="warn-line">${esc(l)}</div>`).join('');
}

async function doSwitch(name) {
  const r = await call('switch_preview', name);
  if (!r.ok) { toast(r.message || '预览失败', 'error'); return; }
  const x = r.exclusive, o = r.overlay;
  const packObj = S.packs.find((p) => p.name === name);
  const remembered = (S.settings && S.settings.conflictRemember && packObj && packObj.versions) || {};
  const res = await openDialog({
    title: `切换整合包 · ${r.name}`,
    html: `<div class="sub">包内模组 ${r.memberCount} 个</div>
      <div class="radio-list">
        <label class="radio"><input type="radio" name="swmode" value="exclusive" checked>
          <span><span class="rl">独占 — 只启用包内，其余全部禁用</span><br>
          <span class="rd">启用 ${x.enable} · 禁用 ${x.disable}</span></span></label>
        <label class="radio"><input type="radio" name="swmode" value="overlay">
          <span><span class="rl">叠加 — 启用包内，其余保持原状</span><br>
          <span class="rd">启用 ${o.enable}${o.disable ? ` · 禁用 ${o.disable}（之前叠加的包不再覆盖的模组）` : ' · 不禁用任何模组'}</span></span></label>
      </div>
      ${planLines(x)}${planLines(o)}
      ${conflictPickHtml(r.conflicts, remembered)}
      <div class="sub">整次切换记为一步，可用「撤销」还原。</div>`,
    buttons: [{ label: '取消', value: null, kind: 'ghost' }, { label: '切换', value: 'ok', kind: 'primary' }],
  });
  if (!res || res.value !== 'ok') return;
  const mode = res.body.querySelector('input[name=swmode]:checked').value;
  const choices = collectConflictChoices(res.body);
  absorb(await call('pack_switch', name, mode, Object.keys(choices).length ? choices : null));
}

async function doOverlay(names) {
  const list = Array.isArray(names) && names.length ? names : orderedOverlay();
  if (!list.length) { toast('先在左侧列表勾选整合包', 'warn'); return; }
  const r = await call('overlay_preview', list);
  if (!r.ok) { toast(r.message || '预览失败', 'error'); return; }
  const p = r.plan;
  const remembered = {};
  if (S.settings && S.settings.conflictRemember) {
    for (const n of list) {
      const po = S.packs.find((x) => x.name === n);
      if (!po || !po.versions) continue;
      for (const [k, v] of Object.entries(po.versions)) if (!(k in remembered)) remembered[k] = v;
    }
  }
  const res = await openDialog({
    title: `叠加启用 ${r.packs.length} 个整合包`,
    html: `<div class="sub">生效顺序：${esc(r.packs.join('  →  '))}</div>
      <dl class="kv">
        <dt>将启用</dt><dd class="num">${p.enable}</dd>
        <dt>将禁用</dt><dd class="num">${p.disable}（之前叠加、这次没勾的包模组）</dd>
        <dt>不在包内</dt><dd>保持原状</dd>
      </dl>${planLines(p)}
      ${conflictPickHtml(r.conflicts, remembered)}
      <div class="sub">整次叠加记为一步，可用「撤销」还原。</div>`,
    buttons: [{ label: '取消', value: null, kind: 'ghost' }, { label: '叠加启用', value: 'ok', kind: 'primary' }],
  });
  if (!res || res.value !== 'ok') return;
  const choices = collectConflictChoices(res.body);
  absorb(await call('overlay_apply', list, Object.keys(choices).length ? choices : null));
}

/* ------------------------------------------------------- pack list actions */
async function renamePack(oldName, newName) {
  const p = S.packs.find((x) => x.name === oldName);
  if (!p) return;
  newName = String(newName || '').trim();
  if (!newName || newName === oldName) return;
  absorb(await call('pack_save', { name: newName, description: p.description || '',
                                   members: p.members, oldName }));
}

async function promptRename(name) {
  const p = S.packs.find((x) => x.name === name);
  if (!p) return;
  const res = await openDialog({
    title: '重命名整合包',
    html: `<div class="field"><label>名称</label><input class="input" id="rnName" value="${esc(p.name)}" spellcheck="false"></div>`,
    buttons: [{ label: '取消', value: null, kind: 'ghost' }, { label: '保存', value: 'ok', kind: 'primary' }],
  });
  if (!res || res.value !== 'ok') return;
  await renamePack(name, res.body.querySelector('#rnName').value);
}

async function promptDesc(name) {
  const p = S.packs.find((x) => x.name === name);
  if (!p) return;
  const res = await openDialog({
    title: '改描述',
    html: `<div class="field"><label>描述（可空）</label><input class="input" id="pdDesc" value="${esc(p.description || '')}" spellcheck="false"></div>`,
    buttons: [{ label: '取消', value: null, kind: 'ghost' }, { label: '保存', value: 'ok', kind: 'primary' }],
  });
  if (!res || res.value !== 'ok') return;
  absorb(await call('pack_save', {
    name: p.name, description: res.body.querySelector('#pdDesc').value,
    members: p.members, oldName: p.name,
  }));
}

function inlinePackRename(rowEl, name) {
  if (rowEl.querySelector('input.prename')) return;
  const span = rowEl.querySelector('.pname');
  if (!span) return;
  const inp = document.createElement('input');
  inp.className = 'input prename';
  inp.value = name;
  span.replaceWith(inp);
  inp.focus();
  inp.select();
  let done = false;
  const finish = async (ok) => {
    if (done) return;
    done = true;
    const val = inp.value.trim();
    if (ok && val && val !== name) await renamePack(name, val);
    else renderPacks();
  };
  inp.addEventListener('keydown', (e) => {
    if (e.key === 'Enter') { e.preventDefault(); finish(true); }
    if (e.key === 'Escape') { e.preventDefault(); finish(false); }
  });
  inp.addEventListener('blur', () => finish(true));
  inp.addEventListener('click', (e) => e.stopPropagation());
}

function showPackMenu(evt, name) {
  evt.preventDefault();
  if (!S.packs.some((x) => x.name === name)) return;
  closeCtxMenu();
  const items = [
    ['switch', '切换…'],
    ['overlay-one', '只叠加这个包'],
    ['edit', '编辑模组…'],
    ['rename', '重命名…'],
    ['desc', '改描述…'],
    ['repair', '修复…'],
    ['dup', '复制一份'],
    ['export', '导出 JSON…'],
    ['archive', '归档到文件夹…'],
    ['delete', '删除…'],
  ];
  const m = document.createElement('div');
  m.className = 'ctx-menu';
  m.style.left = Math.min(evt.clientX, window.innerWidth - 210) + 'px';
  m.style.top = Math.min(evt.clientY, window.innerHeight - 330) + 'px';
  m.innerHTML = items.map(([a, t]) => `<button class="ctx-item" data-pctx="${a}">${esc(t)}</button>`).join('');
  m.addEventListener('click', async (e) => {
    const b = e.target.closest('[data-pctx]');
    if (!b) return;
    closeCtxMenu();
    const act = b.dataset.pctx;
    ui.pack = name;
    renderPacks();
    if (act === 'switch') return doSwitch(name);
    if (act === 'overlay-one') { ui.overlay = [name]; return doOverlay([name]); }
    if (act === 'edit') return openPackEditor(name);
    if (act === 'rename') return promptRename(name);
    if (act === 'desc') return promptDesc(name);
    if (act === 'repair') return doRepair(name);
    if (act === 'dup') return absorb(await call('pack_duplicate', name));
    if (act === 'export') {
      const r = await call('pack_export', name);
      if (r && r.message) toast(r.message, r.ok ? 'ok' : 'error');
      return;
    }
    if (act === 'archive') { absorb(await call('pack_archive', name, true)); return; }
    if (act === 'delete') return confirmDeletePack([name]);
  });
  document.body.appendChild(m);
  ctxMenu = m;
}

async function confirmDeletePack(names) {
  if (!names.length) return;
  const res = await openDialog({
    title: names.length > 1 ? `批量删除 ${names.length} 个整合包` : '删除整合包',
    html: `<div>删除 ${names.length > 1 ? `${names.length} 个整合包` : `<b>${esc(names[0])}</b>`}？</div>
      <div class="sub">只删清单定义，不删任何 VPK 文件。</div>
      ${names.length > 1 ? `<div class="bad-line">${names.map(esc).join('<br>')}</div>` : ''}`,
    buttons: [{ label: '取消', value: null, kind: 'ghost' }, { label: '删除', value: 'ok', kind: 'danger' }],
  });
  if (!res || res.value !== 'ok') return;
  if (names.length === 1) absorb(await call('pack_delete', names[0]));
  else absorb(await call('packs_delete_many', names));
  if (ui.pack && !S.packs.some((p) => p.name === ui.pack)) {
    ui.pack = S.packs.length ? S.packs[0].name : null;
  }
  renderAll();
}

/* ----------------------------------------------------------- pack bulk ops */
/* 左侧列表的勾选只有一份：批量操作的对象 = 当前勾选的包（= 叠加启用的那批） */
function selectedPackNames() {
  return orderedOverlay();
}

function openPackBulkMenu() {
  const names = selectedPackNames();
  if (!names.length) { toast('先在左侧列表勾选要批量操作的整合包', 'warn'); return; }
  const btn = $('#btnPackBulk');
  openDropMenu(btn, [
    ['overlay', `叠加启用（${names.length} 个，按列表顺序）`],
    ['delete', '批量删除…'],
    ['export', '批量导出 JSON…'],
    ['archive', '批量归档到文件夹…'],
    ['merge', '合并成一个新包…'],
    ['add', '批量加模组…'],
    ['remove', '批量移除模组…'],
    ['desc', '批量改描述…'],
    ['rename', '批量重命名…'],
  ], null, (v) => { bulkPackOp(v, names); });
}

async function bulkPackOp(op, names) {
  if (op === 'overlay') return doOverlay(names);
  if (op === 'delete') return confirmDeletePack(names);
  if (op === 'export') {
    const r = await call('pack_export_many', names);
    if (r && r.message) toast(r.message, r.ok === false ? 'error' : 'ok');
    return;
  }
  if (op === 'archive') return absorb(await call('pack_archive_many', names));
  if (op === 'merge') return bulkMerge(names);
  if (op === 'add') return bulkAddMembers(names);
  if (op === 'remove') return bulkRemoveMembers(names);
  if (op === 'desc') return bulkDesc(names);
  if (op === 'rename') return bulkRename(names);
}

async function bulkMerge(names) {
  const res = await openDialog({
    title: `合并 ${names.length} 个整合包`,
    html: `<div class="sub">模组合并去重后写入一个新整合包；原来的包保留不动。</div>
      <div class="field"><label>新整合包名称</label><input class="input" id="mgName" value="${esc(names[0] + ' 合并')}" spellcheck="false"></div>
      <div class="field"><label>描述（可空）</label><input class="input" id="mgDesc" value="" spellcheck="false"></div>
      <div class="sub">${names.map(esc).join('、')}</div>`,
    buttons: [{ label: '取消', value: null, kind: 'ghost' }, { label: '合并', value: 'ok', kind: 'primary' }],
  });
  if (!res || res.value !== 'ok') return;
  absorb(await call('packs_merge', names,
    res.body.querySelector('#mgName').value.trim(),
    res.body.querySelector('#mgDesc').value.trim()));
  renderAll();
}

function modPickOptions() {
  const seen = new Set();
  const out = [];
  for (const e of S.entries) {
    const k = e.filename.toLowerCase();
    if (seen.has(k)) continue;
    seen.add(k);
    out.push({ value: e.filename, label: e.name, sub: e.filename,
      hay: `${e.name} ${e.filename} ${e.wid} ${e.author}`.toLowerCase() });
  }
  return out;
}

function memberPickOptions(names) {
  const set = new Map();
  for (const n of names) {
    const p = S.packs.find((x) => x.name === n);
    if (!p) continue;
    for (const m of p.members) {
      const k = m.toLowerCase();
      if (!set.has(k)) set.set(k, m);
    }
  }
  return [...set.values()].map((m) => ({ value: m, label: m, sub: '', hay: m.toLowerCase() }));
}

async function pickModsDialog(title, options, hint) {
  const res = await openDialog({
    title,
    wide: true,
    html: `<div class="sub">${esc(hint || '')}</div>
      <div class="editor-search">
        <div class="search" style="max-width:none;flex:1">
          ${ico('search')}<input id="mpSearch" type="search" placeholder="搜索 名称 / 文件名 / 工坊 ID / 作者" autocomplete="off">
        </div>
      </div>
      <div class="editor-list" id="mpList">${options.map((o) => `
        <label class="pick-row" data-hay="${esc(o.hay || '')}">
          <input type="checkbox" value="${esc(o.value)}">
          <span class="ec-name">${esc(o.label)}</span>
          <span class="ec-file">${esc(o.sub || '')}</span>
        </label>`).join('') || '<div class="empty">没有可选的模组</div>'}</div>
      <div class="sub num" id="mpCount">已选 0 个</div>`,
    buttons: [{ label: '取消', value: null, kind: 'ghost' }, { label: '确定', value: 'ok', kind: 'primary' }],
    onOpen(body) {
      const list = body.querySelector('#mpList');
      const search = body.querySelector('#mpSearch');
      const count = body.querySelector('#mpCount');
      const refresh = () => {
        count.textContent = `已选 ${body.querySelectorAll('#mpList input:checked').length} 个`;
      };
      search.addEventListener('input', () => {
        const q = search.value.trim().toLowerCase();
        list.querySelectorAll('.pick-row').forEach((el) => {
          el.classList.toggle('hidden', !!q && !el.dataset.hay.includes(q));
        });
      });
      list.addEventListener('change', refresh);
    },
  });
  if (!res || res.value !== 'ok') return null;
  return [...res.body.querySelectorAll('#mpList input:checked')].map((i) => i.value);
}

async function bulkAddMembers(names) {
  const picked = await pickModsDialog(`批量加模组进 ${names.length} 个整合包`, modPickOptions(),
    '勾选的模组会加进所有选中的整合包（已经有的不重复加）。');
  if (!picked || !picked.length) return;
  absorb(await call('packs_bulk_edit', names, { add: picked }));
}

async function bulkRemoveMembers(names) {
  const picked = await pickModsDialog(`批量从 ${names.length} 个整合包移除模组`, memberPickOptions(names),
    '勾选的模组会从所有选中的整合包里移除（只改清单，不删 VPK）。');
  if (!picked || !picked.length) return;
  absorb(await call('packs_bulk_edit', names, { remove: picked }));
}

async function bulkDesc(names) {
  const res = await openDialog({
    title: `批量改描述（${names.length} 个整合包）`,
    html: `<div class="sub">会把下面这段描述写到所有选中的整合包上。</div>
      <div class="field"><label>描述</label><input class="input" id="bdDesc" value="" spellcheck="false"></div>`,
    buttons: [{ label: '取消', value: null, kind: 'ghost' }, { label: '保存', value: 'ok', kind: 'primary' }],
  });
  if (!res || res.value !== 'ok') return;
  absorb(await call('packs_bulk_edit', names, { description: res.body.querySelector('#bdDesc').value }));
}

async function bulkRename(names) {
  const res = await openDialog({
    title: `批量重命名（${names.length} 个整合包）`,
    html: `<div class="sub">新名字 = 前缀 + 原名 + 后缀；改名撞车的那个保持原名。</div>
      <div class="field"><label>前缀</label><input class="input" id="brPrefix" value="" spellcheck="false"></div>
      <div class="field"><label>后缀</label><input class="input" id="brSuffix" value="" spellcheck="false"></div>`,
    buttons: [{ label: '取消', value: null, kind: 'ghost' }, { label: '改名', value: 'ok', kind: 'primary' }],
  });
  if (!res || res.value !== 'ok') return;
  absorb(await call('packs_bulk_edit', names, {
    prefix: res.body.querySelector('#brPrefix').value,
    suffix: res.body.querySelector('#brSuffix').value,
  }));
}

/* ------------------------------------------------------------ pack repair */
async function doRepair(name) {
  const nm = name || ui.pack;
  if (!nm) { toast('先选一个整合包', 'warn'); return; }
  const r = await call('pack_problems', nm);
  if (!r.ok) { toast(r.message || '读取失败', 'error'); return; }
  const unloc = r.unlocalized || [], miss = r.missing || [], confl = r.conflicts || [];
  if (!unloc.length && !miss.length && !confl.length) {
    toast(`「${nm}」没有需要修复的问题`, 'ok');
    return;
  }
  const lines = [];
  if (unloc.length) {
    lines.push(`<div class="warn-line">未本地化 ${unloc.length} 个：${unloc.slice(0, 8).map(esc).join('、')}${unloc.length > 8 ? ' …' : ''}</div>`);
  }
  if (miss.length) {
    lines.push(`<div class="bad-line">缺失 ${miss.length} 个：${miss.slice(0, 8).map(esc).join('、')}${miss.length > 8 ? ' …' : ''}</div>`);
  }
  if (confl.length) {
    lines.push(`<div class="warn-line">版本冲突 ${confl.length} 个：${confl.map((c) => esc(c.name)).join('、')}</div>`);
  }
  const buttons = [{ label: '关闭', value: null, kind: 'ghost' }];
  if (unloc.length) buttons.push({ label: `修复未本地化（${unloc.length}）`, value: 'loc', kind: 'primary' });
  if (confl.length) buttons.push({ label: `选版本（${confl.length}）`, value: 'cf', kind: 'primary' });
  const res = await openDialog({ title: `修复 · ${nm}`, html: lines.join(''), buttons, wide: true });
  if (!res || !res.value) return;
  if (res.value === 'loc') absorb(await call('pack_repair', nm));
  if (res.value === 'cf') {
    const picked = await askConflictChoices(confl, '版本冲突 · 选择用哪一份');
    if (!picked) return;
    for (const [k, v] of Object.entries(picked)) absorb(await call('conflict_apply', k, v));
  }
}

/* ------------------------------------------------------------ pack editor */
async function openPackEditor(oldName, prefill, defaultName) {
  const pack = oldName ? S.packs.find((p) => p.name === oldName) : null;
  const cur = pack || { name: defaultName || '', description: '', members: prefill || [] };
  const byKey = new Map();
  for (const e of S.entries) {
    const k = e.filename.toLowerCase();
    const old = byKey.get(k);
    if (!old || (e.localized && !old.localized)) byKey.set(k, e);
  }
  const checked = new Set(cur.members.map((m) => m.toLowerCase()));
  const missing = new Map();
  for (const m of cur.members) {
    const k = m.toLowerCase();
    if (!byKey.has(k)) missing.set(k, m);
  }

  const STATE_TXT = { enabled: '已启用', disabled: '已禁用', unlocalized: '未本地化', missing: '缺失' };
  const STATE_CLS = { enabled: 'on', disabled: 'off', unlocalized: 'unloc', missing: 'bad' };
  const STATE_RANK = ['enabled', 'disabled', 'unlocalized', 'missing'];
  const ED_FILTER_DEFS = {
    state: [['all', '全部'], ['enabled', '已启用'], ['disabled', '已禁用'], ['unlocalized', '未本地化'], ['missing', '缺失']],
    source: [['all', '全部'], ['workshop', 'Steam 工坊'], ['local', '本地模组']],
    loc: [['all', '全部'], ['yes', '已本地化'], ['no', '未本地化']],
    subs: [['all', '全部'], ['yes', '已订阅'], ['no', '未订阅']],
  };
  const ef = { q: '', state: 'all', source: 'all', loc: 'all', subs: 'all' };
  const esort = { key: 'name', dir: 1 };

  const allItems = () => {
    const out = [];
    for (const e of byKey.values()) {
      out.push({
        key: e.filename.toLowerCase(), e,
        stateKey: !e.localized ? 'unlocalized' : (e.enabled ? 'enabled' : 'disabled'),
      });
    }
    for (const [k, name] of missing) out.push({ key: k, e: null, filename: name, stateKey: 'missing' });
    return out;
  };

  const SORT_KEYS = {
    state: (it) => STATE_RANK.indexOf(it.stateKey),
    name: (it) => ((it.e && it.e.name) || '（找不到这个 VPK）').toLowerCase(),
    wid: (it) => (it.e && it.e.wid) || '',
    source: (it) => (it.e && it.e.wid ? 0 : 1),
    loc: (it) => (it.e && it.e.localized ? 0 : 1),
    subs: (it) => (it.e && it.e.subscribed ? 0 : 1),
    tags: (it) => ((it.e && it.e.tagsAll) || []).join(','),
    size: (it) => (it.e ? it.e.size : 0),
  };

  const itemMatches = (it) => {
    const e = it.e;
    if (ef.q) {
      const hay = e ? `${e.name} ${e.filename} ${e.wid} ${e.author} ${(e.tagsAll || []).join(' ')}` : it.filename;
      if (!hay.toLowerCase().includes(ef.q)) return false;
    }
    if (ef.state !== 'all' && it.stateKey !== ef.state) return false;
    if (ef.source === 'workshop' && !(e && e.wid)) return false;
    if (ef.source === 'local' && (!e || e.wid)) return false;
    if (ef.loc === 'yes' && !(e && e.localized)) return false;
    if (ef.loc === 'no' && (e ? e.localized : false)) return false;
    if (ef.subs === 'yes' && !(e && e.subscribed)) return false;
    if (ef.subs === 'no' && (e ? e.subscribed : false)) return false;
    return true;
  };

  const visibleItems = () => {
    const rows = allItems().filter(itemMatches);
    const keyFn = SORT_KEYS[esort.key] || SORT_KEYS.name;
    rows.sort((a, b) => {
      const ka = keyFn(a), kb = keyFn(b);
      if (ka < kb) return -esort.dir;
      if (ka > kb) return esort.dir;
      return ((a.e && a.e.name) || a.key).localeCompare((b.e && b.e.name) || b.key, 'zh');
    });
    return rows;
  };

  const rowHtml = (it) => {
    const e = it.e;
    const cl = STATE_CLS[it.stateKey] || 'off';
    const tags = e ? (e.tagsAll || []).slice(0, 2).map((t) => `<span class="tag">${esc(t)}</span>`).join('') : '';
    const thumb = e
      ? `<span class="ec-thumb-wrap"><span class="ec-thumb-load"></span><img class="ec-thumb-img" data-cid="${esc(e.id)}" alt=""></span>`
      : '<span class="ec-thumb-none"></span>';
    return `<div class="editor-row" data-key="${esc(it.key)}">
      <input type="checkbox" data-ek="${esc(it.key)}" ${checked.has(it.key) ? 'checked' : ''}>
      ${thumb}
      <span class="ec-state"><span class="dot ${cl}"></span>${STATE_TXT[it.stateKey]}</span>
      <span class="ec-name" title="${esc(e ? e.filename : it.filename)}">${esc(e ? e.name : '（找不到这个 VPK）')}</span>
      <span class="ec-wid num">${esc(e && e.wid ? e.wid : '—')}</span>
      <span class="ec-src">${e ? (e.wid ? '工坊' : '本地') : '—'}</span>
      <span class="ec-loc">${e ? (e.localized ? '是' : '否') : '—'}</span>
      <span class="ec-sub">${e && e.subscribed ? ico('check', 'ok') : ''}</span>
      <span class="ec-tags">${tags}</span>
      <span class="ec-size num">${esc(e ? e.sizeText : '—')}</span>
    </div>`;
  };

  const html = `
    <div class="ed-head-fields">
      <div class="field"><label>名称</label><input class="input" id="edName" value="${esc(cur.name)}" spellcheck="false"></div>
      <div class="field"><label>描述（可空）</label><input class="input" id="edDesc" value="${esc(cur.description)}" spellcheck="false"></div>
    </div>
    <div class="ed-stats sub num" id="edStats"></div>
    <div class="ed-tools">
      <div class="search" style="max-width:none;flex:1">
        ${ico('search')}<input id="edSearch" type="search" placeholder="搜索 名称 / 文件名 / 工坊 ID / 作者" autocomplete="off" spellcheck="false">
      </div>
      <button class="pill drop" id="edddState" type="button"><span class="pk">状态</span><span class="pv">全部</span><svg class="ico chev"><use href="#i-chevron"/></svg></button>
      <button class="pill drop" id="edddSource" type="button"><span class="pk">来源</span><span class="pv">全部</span><svg class="ico chev"><use href="#i-chevron"/></svg></button>
      <button class="pill drop" id="edddLoc" type="button"><span class="pk">本地化</span><span class="pv">全部</span><svg class="ico chev"><use href="#i-chevron"/></svg></button>
      <button class="pill drop" id="edddSubs" type="button"><span class="pk">订阅</span><span class="pv">全部</span><svg class="ico chev"><use href="#i-chevron"/></svg></button>
    </div>
    <div class="editor-head">
      <span></span><span></span>
      ${[['state', '状态'], ['name', '名称'], ['wid', '工坊 ID'], ['source', '来源'], ['loc', '本地化'], ['subs', '订阅'], ['tags', '类型'], ['size', '大小']].map(([k, l]) => `
        <button class="ed-sort" type="button" data-esort="${k}">${l}<span class="arrow"></span></button>`).join('')}
    </div>
    <div class="editor-list" id="edList"></div>
    <div class="editor-foot">
      <div class="btn-row">
        <button class="btn ghost" id="edAll">全选当前筛选</button>
        <button class="btn ghost" id="edNone">清空</button>
      </div>
      <span class="sub num" id="edCount"></span>
    </div>`;

  const res = await openDialog({
    title: pack ? `编辑整合包 · ${pack.name}` : '新建整合包',
    html, xwide: true,
    buttons: [{ label: '取消', value: null, kind: 'ghost' }, { label: '保存', value: 'ok', kind: 'primary' }],
    onOpen(body) {
      const list = body.querySelector('#edList');
      const statsEl = body.querySelector('#edStats');
      const countEl = body.querySelector('#edCount');
      const searchEl = body.querySelector('#edSearch');
      const headEl = body.querySelector('.editor-head');

      const refreshStats = () => {
        const all = allItems();
        const cnt = { enabled: 0, disabled: 0, unlocalized: 0, missing: 0 };
        for (const it of all) cnt[it.stateKey] = (cnt[it.stateKey] || 0) + 1;
        statsEl.textContent = `共 ${all.length} 个模组 · 已选 ${checked.size} 个 · 已启用 ${cnt.enabled} · 已禁用 ${cnt.disabled} · 未本地化 ${cnt.unlocalized} · 缺失 ${cnt.missing}`;
      };

      const syncSortArrows = () => {
        headEl.querySelectorAll('[data-esort]').forEach((b) => {
          const arr = b.querySelector('.arrow');
          if (arr) arr.textContent = b.dataset.esort === esort.key ? (esort.dir > 0 ? '↑' : '↓') : '';
        });
      };

      const loadThumb = (img) => {
        const cid = img.dataset.cid;
        if (!cid || img.src) return;
        call('cover', cid).then((r) => {
          if (r && r.ok && r.src) { coverCache.set(cid, r.src); img.src = r.src; }
        });
      };

      let thumbIO = null;
      if ('IntersectionObserver' in window) {
        thumbIO = new IntersectionObserver((ents) => {
          for (const en of ents) {
            if (!en.isIntersecting) continue;
            thumbIO.unobserve(en.target);
            loadThumb(en.target);
          }
        }, { root: list, rootMargin: '80px' });
      }

      const hydrateThumbs = () => {
        list.querySelectorAll('img.ec-thumb-img').forEach((img) => {
          const got = coverCache.get(img.dataset.cid);
          if (got) { img.src = got; return; }
          if (thumbIO) thumbIO.observe(img);
          else loadThumb(img);
        });
      };

      const render = () => {
        const rows = visibleItems();
        list.innerHTML = rows.map(rowHtml).join('') || '<div class="empty">没有匹配的模组</div>';
        countEl.textContent = `显示 ${rows.length} / ${allItems().length} 个模组`;
        refreshStats();
        syncSortArrows();
        hydrateThumbs();
      };

      searchEl.addEventListener('input', () => { ef.q = searchEl.value.trim().toLowerCase(); render(); });

      const bindDrop = (id, key) => {
        const btn = body.querySelector(id);
        if (!btn) return;
        btn.addEventListener('click', () => {
          openDropMenu(btn, ED_FILTER_DEFS[key], ef[key], (v) => {
            ef[key] = v;
            const pv = btn.querySelector('.pv');
            const opt = ED_FILTER_DEFS[key].find(([k]) => k === v);
            if (pv && opt) pv.textContent = opt[1];
            render();
          });
        });
      };
      bindDrop('#edddState', 'state');
      bindDrop('#edddSource', 'source');
      bindDrop('#edddLoc', 'loc');
      bindDrop('#edddSubs', 'subs');

      headEl.addEventListener('click', (e) => {
        const b = e.target.closest('[data-esort]');
        if (!b) return;
        const k = b.dataset.esort;
        if (esort.key === k) esort.dir = -esort.dir; else { esort.key = k; esort.dir = 1; }
        render();
      });

      list.addEventListener('change', (e) => {
        const cb = e.target.closest('input[data-ek]');
        if (!cb) return;
        if (cb.checked) checked.add(cb.dataset.ek); else checked.delete(cb.dataset.ek);
        refreshStats();
      });
      body.querySelector('#edAll').addEventListener('click', () => {
        for (const it of visibleItems()) checked.add(it.key);
        render();
      });
      body.querySelector('#edNone').addEventListener('click', () => {
        checked.clear();
        render();
      });

      render();
    },
  });
  if (!res || res.value !== 'ok') return;
  const body = res.body;
  const name = body.querySelector('#edName').value.trim();
  if (!name) { toast('整合包名称不能为空', 'warn'); return; }
  const description = body.querySelector('#edDesc').value.trim();
  const members = [];
  for (const k of checked) {
    if (byKey.has(k)) members.push(byKey.get(k).filename);
    else if (missing.has(k)) members.push(missing.get(k));
  }
  const saved = await call('pack_save', { name, description, members, oldName: pack ? pack.name : null });
  absorb(saved);
  if (saved.ok) {
    ui.pack = saved.state ? (saved.state.packs.find((p) => p.name === name) ? name : ui.pack) : ui.pack;
    renderAll();
    if (saved.unlocalized && saved.unlocalized.length) await runLocalize(saved.unlocalized, name);
  }
  return saved;
}

/* ----------------------------------------------------- add to pack */
async function openAddToPack() {
  const ids = [...ui.sel];
  if (!ids.length) { toast('先在列表里勾选要放进整合包的模组', 'warn'); return; }
  const chosen = S.entries.filter((e) => ui.sel.has(e.id));
  const names = chosen.map((e) => e.filename);
  const packsList = S.packs || [];
  let prefillName = '';
  let prefillDesc = '';
  let prefillMode = 'new';
  let prefillPack = '';

  for (;;) {
    const html = `
      <div class="sub">已选 ${names.length} 个模组：${esc(names.slice(0, 3).join('、'))}${names.length > 3 ? ' …' : ''}</div>
      <div class="radio-list">
        <label class="radio"><input type="radio" name="atpMode" value="new" ${prefillMode === 'new' ? 'checked' : ''}>
          <span class="rl">新建整合包</span></label>
        <label class="radio ${packsList.length ? '' : 'disabled'}"><input type="radio" name="atpMode" value="existing"
          ${packsList.length ? '' : 'disabled'} ${prefillMode === 'existing' ? 'checked' : ''}>
          <span class="rl">加入已有整合包（${packsList.length} 个）</span></label>
      </div>
      <div id="atpNew" class="${prefillMode === 'new' ? '' : 'hidden'}">
        <div class="field"><label>整合包名称</label>
          <input class="input" id="atpName" value="${esc(prefillName)}" placeholder="例如：人物皮肤" spellcheck="false"></div>
        <div class="field"><label>描述（可空）</label>
          <input class="input" id="atpDesc" value="${esc(prefillDesc)}" spellcheck="false"></div>
      </div>
      <div id="atpExisting" class="${prefillMode === 'existing' ? '' : 'hidden'}">
        <div class="field"><label>选择整合包</label>
          <div class="radio-list" style="max-height:200px;overflow:auto">
            ${packsList.map((p) => `
              <label class="radio">
                <input type="radio" name="atpPack" value="${esc(p.name)}" ${prefillPack === p.name ? 'checked' : ''}>
                <span class="rl">${esc(p.name)}</span>
                <span class="rd" style="margin-left:auto">${p.count} 个模组</span>
              </label>`).join('') || '<span class="sub">还没有整合包</span>'}
          </div>
        </div>
      </div>
      <div class="sub">未本地化的模组加入后会照常询问本地化方式。</div>`;

    const res = await openDialog({
      title: '加入整合包',
      html,
      buttons: [{ label: '取消', value: null, kind: 'ghost' }, { label: '确定', value: 'ok', kind: 'primary' }],
      onOpen(body) {
        const sync = () => {
          const mode = (body.querySelector('input[name=atpMode]:checked') || {}).value || 'new';
          body.querySelector('#atpNew').classList.toggle('hidden', mode !== 'new');
          body.querySelector('#atpExisting').classList.toggle('hidden', mode !== 'existing');
        };
        body.querySelectorAll('input[name=atpMode]').forEach((r) => r.addEventListener('change', sync));
        sync();
      },
    });
    if (!res || res.value !== 'ok') return;

    const body = res.body;
    const mode = (body.querySelector('input[name=atpMode]:checked') || {}).value || 'new';
    const nameInput = body.querySelector('#atpName');
    const descInput = body.querySelector('#atpDesc');
    prefillName = nameInput ? nameInput.value.trim() : '';
    prefillDesc = descInput ? descInput.value.trim() : '';
    prefillMode = mode;

    let payload;
    if (mode === 'new') {
      if (!prefillName) { toast('整合包名称不能为空', 'warn'); continue; }
      payload = { name: prefillName, description: prefillDesc, members: names, oldName: null };
    } else {
      const pick = body.querySelector('input[name=atpPack]:checked');
      if (!pick) { toast('先选择一个整合包', 'warn'); continue; }
      prefillPack = pick.value;
      const existing = packsList.find((p) => p.name === pick.value);
      const merged = Array.from(new Set([...existing.members, ...names]));
      payload = { name: existing.name, description: existing.description || '',
                  members: merged, oldName: existing.name };
    }

    const saved = await call('pack_save', payload);
    absorb(saved);
    if (!saved.ok) return;
    ui.pack = payload.name;
    renderAll();
    const added = mode === 'new' ? names.length : names.length;
    toast(mode === 'new'
      ? `已新建整合包「${payload.name}」（${names.length} 个模组）`
      : `已加入「${payload.name}」：${added} 个模组`, 'ok');
    if (saved.unlocalized && saved.unlocalized.length) await runLocalize(saved.unlocalized, payload.name);
    return;
  }
}

/* ------------------------------------------------------------- archive */
async function doArchive() {
  if (!ui.pack) { toast('先选一个整合包', 'warn'); return; }
  const info = await call('pack_archive_info', ui.pack);
  if (!info || !info.ok) { toast((info && info.message) || '读取失败', 'error'); return; }
  if (info.missing && info.missing.length) {
    await openDialog({
      title: '无法归档',
      html: `<div>整合包「${esc(info.pack)}」有 <span class="num">${info.missing.length}</span> 个模组不在本地：</div>
        <div class="bad-line">${info.missing.slice(0, 12).map(esc).join('<br>')}</div>
        <div class="sub" style="margin-top:8px">为了不把整合包拆成半包，这次不会写入任何文件。请先把这些模组本地化。</div>`,
      buttons: [{ label: '知道了', value: 'ok', kind: 'primary' }],
    });
    return;
  }
  let overwrite = true;
  if (info.exists) {
    const res = await openDialog({
      title: '归档到文件夹',
      html: `<div class="sub">目标文件夹已存在：</div>
        <div class="num" style="word-break:break-all">${esc(info.dest)}</div>
        <div class="sub" style="margin-top:10px">覆盖 = 文件夹变成这个包的精确快照（清掉已不在包里的旧模组）；<br>跳过 = 只补缺失文件，保留旧文件。</div>`,
      buttons: [
        { label: '取消', value: null, kind: 'ghost' },
        { label: '跳过已存在', value: 'skip', kind: '' },
        { label: '覆盖', value: 'over', kind: 'primary' },
      ],
    });
    if (!res || !res.value) return;
    overwrite = res.value === 'over';
  } else {
    const res = await openDialog({
      title: '归档到文件夹',
      html: `<div>把「${esc(ui.pack)}」的 <span class="num">${info.count}</span> 个模组归档到：</div>
        <div class="num" style="word-break:break-all;margin-top:6px">${esc(info.dest)}</div>
        <div class="sub" style="margin-top:6px">一个整合包 = 一个文件夹；不改变当前启停状态。</div>`,
      buttons: [{ label: '取消', value: null, kind: 'ghost' }, { label: '归档', value: 'ok', kind: 'primary' }],
    });
    if (!res || res.value !== 'ok') return;
  }
  absorb(await call('pack_archive', ui.pack, overwrite));
}

/* ------------------------------------------------------------- settings */
function openSettings() {
  const s = S.settings;
  const body = `
    <div class="field"><label>外观</label>
      <div class="radio-list">
        ${[['system', '跟随系统'], ['light', '浅色'], ['dark', '深色']].map(([v, l]) => `
          <label class="radio"><input type="radio" name="setTheme" value="${v}" ${s.theme === v ? 'checked' : ''}>
          <span class="rl">${l}</span></label>`).join('')}
      </div>
    </div>
    <div class="field"><label>毛玻璃不透明度 <span class="num" id="glassVal">${Math.round(s.glass * 100)}%</span></label>
      <input type="range" id="setGlass" min="35" max="100" step="1" value="${Math.round(s.glass * 100)}"></div>
    <div class="field"><label>背景模糊 <span class="num" id="blurVal">${s.blur}px</span></label>
      <input type="range" id="setBlur" min="0" max="40" step="1" value="${s.blur}"></div>
    <div class="field"><label>界面密度</label>
      <div class="radio-list">
        ${[['standard', '标准'], ['compact', '紧凑']].map(([v, l]) => `
          <label class="radio"><input type="radio" name="setDensity" value="${v}" ${s.density === v ? 'checked' : ''}>
          <span class="rl">${l}</span></label>`).join('')}
      </div>
    </div>
    <div class="field"><label>版本冲突</label>
      <label class="radio"><input type="checkbox" id="setConflictRemember" ${s.conflictRemember ? 'checked' : ''}>
        <span><span class="rl">记住每个整合包的选择</span><br>
        <span class="rd">关（默认）= 每次碰到版本冲突都问；开 = 每个包各记「本地版 / 工坊版」</span></span></label>
    </div>
    <div class="field"><label>游戏联动</label>
      <label class="radio"><input type="checkbox" id="setAddonlistSync" ${s.addonlistSync ? 'checked' : ''}>
        <span><span class="rl">游戏运行时自动同步花名册并提示</span><br>
        <span class="rd">改完模组同步写 addonlist.txt（游戏的花名册）；切换整合包 / 叠加启用后游戏在跑 → 自动重启游戏；其它操作在跑时弹窗提示回游戏刷新</span></span></label>
    </div>
    <div class="field"><label>切换整合包后</label>
      <label class="radio"><input type="checkbox" id="setAskLaunchAfterSwitch" ${s.askLaunchAfterSwitch ? 'checked' : ''}>
        <span><span class="rl">游戏没在运行时，询问是否现在启动游戏</span><br>
        <span class="rd">切换整合包 / 叠加启用真的改了文件后：游戏开着就自动重启；没开就弹窗问「要现在启动游戏吗？」。弹窗里勾了「以后不再询问」会自动关掉这项，可随时在这里再打开</span></span></label>
    </div>
    <div class="field"><label>背景图片</label>
      <div class="btn-row">
        <button class="btn ghost" id="bgPick">选择图片…</button>
        <button class="btn ghost" id="bgClear">恢复默认</button>
      </div>
      <div class="sub" id="bgHint" style="margin-top:6px">默认渐变背景；选一张本地图片（jpg / png / webp）替换整个窗口的背景。</div>
    </div>
    <div class="field"><label>使用指引</label>
      <div class="btn-row">
        <button class="btn ghost" id="btnTourOpen">重新查看使用指引</button>
      </div>
      <div class="sub" style="margin-top:6px">第一次启动会自动弹出 5 步新手引导；之后随时可以点这里再看一遍。</div>
    </div>`;
  openDialog({
    title: '设置', html: body, buttons: [{ label: '完成', value: 'ok', kind: 'primary' }],
    onOpen(el) {
      const bgPick = el.querySelector('#bgPick');
      if (bgPick) bgPick.addEventListener('click', async () => {
        const r = await call('background_pick');
        if (r && r.ok) { applyBackground(r.data || ''); toast(r.message || '已设置背景'); }
        else if (r && r.message) toast(r.message, 'error');
      });
      const bgClear = el.querySelector('#bgClear');
      if (bgClear) bgClear.addEventListener('click', async () => {
        const r = await call('background_clear');
        if (r && r.ok) { applyBackground(''); toast(r.message || '已恢复默认背景'); }
      });
      const tourBtn = el.querySelector('#btnTourOpen');
      if (tourBtn) tourBtn.addEventListener('click', () => {
        const back = el.closest('.modal-back');
        const closer = back && back.querySelector('[data-close]');
        if (closer) closer.click();          // 先关掉设置弹窗再开始导览
        setTimeout(startTour, 80);
      });
      const cr = el.querySelector('#setConflictRemember');
      if (cr) cr.addEventListener('change', async () => {
        S.settings.conflictRemember = cr.checked;
        await saveSettings({ conflictRemember: cr.checked });
      });
      const als = el.querySelector('#setAddonlistSync');
      if (als) als.addEventListener('change', async () => {
        S.settings.addonlistSync = als.checked;
        await saveSettings({ addonlistSync: als.checked });
      });
      const ql = el.querySelector('#setAskLaunchAfterSwitch');
      if (ql) ql.addEventListener('change', async () => {
        S.settings.askLaunchAfterSwitch = ql.checked;
        await saveSettings({ askLaunchAfterSwitch: ql.checked });
      });
      el.querySelectorAll('input[name=setTheme]').forEach((r) => r.addEventListener('change', async () => {
        S.settings.theme = r.value; applySettings(S.settings); await saveSettings({ theme: r.value });
      }));
      el.querySelectorAll('input[name=setDensity]').forEach((r) => r.addEventListener('change', async () => {
        S.settings.density = r.value; applySettings(S.settings); await saveSettings({ density: r.value });
      }));
      const g = el.querySelector('#setGlass');
      g.addEventListener('input', () => {
        S.settings.glass = Number(g.value) / 100;
        el.querySelector('#glassVal').textContent = `${g.value}%`;
        applySettings(S.settings);
      });
      g.addEventListener('change', () => saveSettings({ glass: S.settings.glass }));
      const b = el.querySelector('#setBlur');
      b.addEventListener('input', () => {
        S.settings.blur = Number(b.value);
        el.querySelector('#blurVal').textContent = `${b.value}px`;
        applySettings(S.settings);
      });
      b.addEventListener('change', () => saveSettings({ blur: S.settings.blur }));
    },
  });
}

/* -------------------------------------------------------- context menu */
let ctxMenu = null;
function closeCtxMenu() { if (ctxMenu) { ctxMenu.remove(); ctxMenu = null; } }

function showRowMenu(evt, id) {
  const e0 = S.entries.find((x) => x.id === id);
  if (!e0) return;
  closeCtxMenu();
  const m = document.createElement('div');
  m.className = 'ctx-menu';
  m.style.left = Math.min(evt.clientX, window.innerWidth - 190) + 'px';
  m.style.top = Math.min(evt.clientY, window.innerHeight - 210) + 'px';
  const items = [];
  if (e0.localized) {
    items.push(['toggle', e0.enabled ? '禁用' : '启用']);
  } else {
    items.push(['localize', '本地化…']);
  }
  items.push(['pack', '加入整合包…']);
  if (e0.wid) items.push(['ws', '工坊页面'], ['copywid', '复制工坊 ID']);
  items.push(['reveal', '文件位置']);
  m.innerHTML = items.map(([act, label]) => `<button class="ctx-item" data-ctx="${act}">${esc(label)}</button>`).join('');
  m.addEventListener('click', async (e) => {
    const b = e.target.closest('[data-ctx]');
    if (!b) return;
    closeCtxMenu();
    const act = b.dataset.ctx;
    if (act === 'pack') {
      if (!ui.sel.has(id)) ui.sel = new Set([id]);
      await openAddToPack();
      return;
    }
    if (act === 'toggle') { ui.sel = new Set([id]); await toggleSelected(e0.enabled ? 'disable' : 'enable'); }
    if (act === 'localize') await runLocalize([id], ui.pack);
    if (act === 'ws') await call('open_workshop', e0.wid);
    if (act === 'reveal') absorb(await call('reveal', id));
    if (act === 'copywid') {
      try { await navigator.clipboard.writeText(e0.wid); toast('已复制工坊 ID：' + e0.wid); }
      catch (err) { toast('复制失败', 'error'); }
    }
  });
  document.body.appendChild(m);
  ctxMenu = m;
}

document.addEventListener('click', (e) => { if (ctxMenu && !e.target.closest('.ctx-menu')) closeCtxMenu(); });
document.addEventListener('keydown', (e) => {
  const tag = (document.activeElement && document.activeElement.tagName || '').toLowerCase();
  if (tag === 'input' || tag === 'textarea' || tag === 'select') return;
  if (e.key === 'Escape') closeCtxMenu();
  if (e.key === ' ' && ui.view === 'mods' && ui.sel.size && !document.querySelector('.modal-back') && !tourState) {
    e.preventDefault();
    toggleSelected('toggle');
  }
});

/* --------------------------------------------------------- dropdowns */
let dropMenu = null;
const FILTER_DEFS = {
  state: { id: 'ddState', opts: [['all', '全部'], ['enabled', '已启用'], ['disabled', '已禁用']] },
  source: { id: 'ddSource', opts: [['all', '全部'], ['workshop', 'Steam 工坊'], ['local', '本地模组']] },
  loc: { id: 'ddLoc', opts: [['all', '全部'], ['yes', '已本地化'], ['no', '未本地化']] },
  subs: { id: 'ddSubs', opts: [['all', '全部'], ['yes', '已订阅'], ['no', '未订阅']] },
};

function closeDropMenu() { if (dropMenu) { dropMenu.remove(); dropMenu = null; } }

function syncFilterLabels() {
  for (const [key, def] of Object.entries(FILTER_DEFS)) {
    const el = document.querySelector(`#${def.id} .pv`);
    if (el) {
      const cur = filters[key];
      const found = def.opts.find(([v]) => v === cur);
      el.textContent = found ? found[1] : '全部';
    }
  }
}

function openDropMenu(anchor, opts, current, onPick) {
  closeDropMenu();
  const r = anchor.getBoundingClientRect();
  const m = document.createElement('div');
  m.className = 'drop-menu';
  m.style.left = Math.round(Math.min(r.left, window.innerWidth - 190)) + 'px';
  m.style.top = Math.round(r.bottom + 4) + 'px';
  m.innerHTML = opts.map(([v, l]) => `<button class="drop-item ${v === current ? 'on' : ''}" type="button" data-v="${esc(v)}"><span>${esc(l)}</span>${v === current ? ico('check') : ''}</button>`).join('');
  m.addEventListener('click', (e) => {
    const b = e.target.closest('[data-v]');
    if (!b) return;
    const v = b.dataset.v;
    closeDropMenu();
    onPick(v);
  });
  document.body.appendChild(m);
  dropMenu = m;
}

const PACK_FILTER_DEFS = {
  state: { id: 'pdState', opts: [['all', '全部'], ['enabled', '已启用'], ['disabled', '已禁用'], ['unlocalized', '未本地化'], ['folder', '包文件夹'], ['missing', '缺失']] },
  source: { id: 'pdSource', opts: [['all', '全部'], ['workshop', 'Steam 工坊'], ['local', '本地模组']] },
  loc: { id: 'pdLoc', opts: [['all', '全部'], ['yes', '已本地化'], ['no', '未本地化']] },
  subs: { id: 'pdSubs', opts: [['all', '全部'], ['yes', '已订阅'], ['no', '未订阅']] },
};

function syncPackFilterLabels() {
  for (const [key, def] of Object.entries(PACK_FILTER_DEFS)) {
    const el = document.querySelector(`#${def.id} .pv`);
    if (!el) continue;
    const found = def.opts.find(([v]) => v === pfilters[key]);
    el.textContent = found ? found[1] : '全部';
  }
}

function bindDropdowns() {
  for (const [key, def] of Object.entries(FILTER_DEFS)) {
    const btn = $('#' + def.id);
    btn.addEventListener('click', () => openDropMenu(btn, def.opts, filters[key], (v) => {
      filters[key] = v; renderMods();
    }));
  }
  const accBtn = $('#ddAccount');
  accBtn.addEventListener('click', () => {
    const opts = [['all', '全部账号']].concat(
      S.accounts.map((a) => [a.key, `${a.label}（${a.count}）`]));
    openDropMenu(accBtn, opts, ui.account, (v) => { ui.account = v; renderSubs(); });
  });
  for (const [key, def] of Object.entries(PACK_FILTER_DEFS)) {
    const btn = $('#' + def.id);
    btn.addEventListener('click', () => openDropMenu(btn, def.opts, pfilters[key], (v) => {
      pfilters[key] = v; syncPackFilterLabels(); renderPackMembers();
    }));
  }
}

document.addEventListener('click', (e) => {
  if (dropMenu && !e.target.closest('.drop-menu') && !e.target.closest('.pill.drop')
      && !e.target.closest('#btnPackBulk')) closeDropMenu();
});

/* ------------------------------------------------------------- events */

function bind() {
  // nav
  $('#nav').addEventListener('click', (e) => {
    const b = e.target.closest('.nav-item[data-view]');
    if (!b) return;
    ui.view = b.dataset.view;
    renderAll();
  });

  // top actions
  $('#btnOpenAddons').addEventListener('click', async () => absorb(await call('open_addons')));
  $('#btnLaunch').addEventListener('click', async () => absorb(await call('launch_game')));
  $('#btnChooseGame').addEventListener('click', async () => absorb(await call('choose_game')));
  $('#btnAutoDetect').addEventListener('click', async () => absorb(await call('auto_detect')));
  $('#btnSettings').addEventListener('click', openSettings);
  const authorLink = $('#authorLink');
  if (authorLink) authorLink.addEventListener('click', (e) => {
    e.preventDefault();
    call('open_link', authorLink.getAttribute('href'));
  });

  // filters
  $('#q').addEventListener('input', (e) => { filters.q = e.target.value; renderMods(); });
  bindDropdowns();

  // table interactions
  $('#modsBody').addEventListener('click', async (e) => {
    const tr = e.target.closest('tr[data-id]');
    if (!tr) return;
    const id = tr.dataset.id;
    if (e.target.matches('input[data-cb]')) {
      if (e.target.checked) ui.sel.add(id); else ui.sel.delete(id);
      tr.classList.toggle('sel', ui.sel.has(id));
      renderMods();
      return;
    }
    if (ui.current !== id) { ui.current = id; }
    renderMods();
    renderDetail();
  });
  $('#modsBody').addEventListener('dblclick', async (e) => {
    const tr = e.target.closest('tr[data-id]');
    if (!tr || e.target.matches('input[data-cb]')) return;
    ui.sel = new Set([tr.dataset.id]);
    ui.current = tr.dataset.id;
    await toggleSelected('toggle');
  });
  $('#modsBody').addEventListener('contextmenu', (e) => {
    const tr = e.target.closest('tr[data-id]');
    if (!tr) return;
    e.preventDefault();
    showRowMenu(e, tr.dataset.id);
  });
  $('#checkAll').addEventListener('change', (e) => {
    const rows = filteredEntries();
    if (e.target.checked) rows.forEach((r) => ui.sel.add(r.id));
    else rows.forEach((r) => ui.sel.delete(r.id));
    renderMods();
  });
  for (const th of $$('#modsTable thead th[data-sort]')) {
    th.addEventListener('click', () => {
      const k = th.dataset.sort;
      if (sort.key === k) sort.dir = -sort.dir; else { sort.key = k; sort.dir = 1; }
      renderMods();
    });
  }

  // mod actions
  $('#btnEnable').addEventListener('click', () => toggleSelected('enable'));
  $('#btnDisable').addEventListener('click', () => toggleSelected('disable'));
  $('#btnToggle').addEventListener('click', () => toggleSelected('toggle'));
  $('#btnUndo').addEventListener('click', async () => absorb(await call('undo')));
  $('#btnRefresh').addEventListener('click', async () => {
    absorb(await call('rescan'));
    showConflictSummary();
  });
  $('#btnFetch').addEventListener('click', async () => {
    toast('正在更新 Steam 信息…', 'ok', 1500);
    absorb(await call('fetch_details', true));
    showConflictSummary();
  });
  $('#btnAddToPack').addEventListener('click', openAddToPack);

  // detail actions
  $('#detail').addEventListener('click', async (e) => {
    const cfBtn = e.target.closest('[data-cact]');
    if (!cfBtn) return;
    const cf = conflictOf(ui.current);
    if (!cf) return;
    absorb(await call('conflict_apply', cf.key, cfBtn.dataset.cact));
  });
  $('#detail').addEventListener('click', async (e) => {
    const b = e.target.closest('[data-dact]');
    if (!b || !ui.current) return;
    const e0 = S.entries.find((x) => x.id === ui.current);
    if (!e0) return;
    const act = b.dataset.dact;
    if (act === 'ws') { await call('open_workshop', e0.wid); }
    if (act === 'reveal') { absorb(await call('reveal', e0.id)); }
    if (act === 'loc') {
      if (!e0.localized) await runLocalize([e0.id], ui.pack);
      else { ui.sel = new Set([e0.id]); await toggleSelected(e0.enabled ? 'disable' : 'enable'); }
    }
  });

  // packs list：一个复选框 = 选中（叠加启用 + 批量操作共用这一份勾选）
  $('#packList').addEventListener('change', (e) => {
    const pick = e.target.closest('input[data-pick]');
    if (!pick) return;
    const name = pick.dataset.pick;
    if (pick.checked) { if (!ui.overlay.includes(name)) ui.overlay.push(name); }
    else ui.overlay = ui.overlay.filter((n) => n !== name);
    ui.overlay = orderedOverlay();          // 生效顺序 = 列表顺序
    renderPacks();                          // 批量条计数 / 可见性跟着刷新
  });
  $('#packList').addEventListener('click', async (e) => {
    const act = e.target.closest('[data-pact]');
    if (act) {
      const name = act.closest('.pack-row').dataset.pack;
      if (act.dataset.pact === 'switch') return doSwitch(name);
      if (act.dataset.pact === 'edit') return openPackEditor(name);
      return;
    }
    const row = e.target.closest('.pack-row');
    if (!row || e.target.matches('input[data-pick], input.prename')) return;
    ui.pack = row.dataset.pack;
    renderPacks();
  });
  $('#packList').addEventListener('dblclick', (e) => {
    const span = e.target.closest('.pname');
    if (!span) return;
    const row = span.closest('.pack-row');
    if (row) inlinePackRename(row, row.dataset.pack);
  });
  $('#packList').addEventListener('contextmenu', (e) => {
    const row = e.target.closest('.pack-row');
    if (!row) return;
    showPackMenu(e, row.dataset.pack);
  });
  // drag reorder（仅手动顺序 / 无筛选时）
  $('#packList').addEventListener('dragstart', (e) => {
    const row = e.target.closest('.pack-row');
    if (!row || row.getAttribute('draggable') !== 'true') return;
    ui.dragPack = row.dataset.pack;
    try { e.dataTransfer.setData('text/plain', row.dataset.pack); } catch (err) { /* ignore */ }
    row.classList.add('dragging');
  });
  $('#packList').addEventListener('dragend', (e) => {
    const row = e.target.closest('.pack-row');
    if (row) row.classList.remove('dragging');
    ui.dragPack = null;
  });
  $('#packList').addEventListener('dragover', (e) => {
    if (!ui.dragPack) return;
    e.preventDefault();
  });
  $('#packList').addEventListener('drop', async (e) => {
    if (!ui.dragPack) return;
    e.preventDefault();
    const row = e.target.closest('.pack-row');
    const target = row ? row.dataset.pack : '';
    const src = ui.dragPack;
    ui.dragPack = null;
    const order = S.packs.map((p) => p.name).filter((n) => n !== src);
    let idx = order.indexOf(target);
    if (idx < 0) idx = order.length;       // 放到最后
    order.splice(idx, 0, src);
    absorb(await call('packs_reorder', order));
  });
  $('#packQ').addEventListener('input', (e) => { ui.packQ = e.target.value; renderPacks(); });
  $('#ddPackFilter').addEventListener('click', () => {
    openDropMenu($('#ddPackFilter'), PACK_FILTERS, ui.packFilter, (v) => { ui.packFilter = v; renderPacks(); });
  });
  $('#ddPackSort').addEventListener('click', () => {
    openDropMenu($('#ddPackSort'), PACK_SORTS, ui.packSort, (v) => { ui.packSort = v; renderPacks(); });
  });
  $('#btnPackBulk').addEventListener('click', openPackBulkMenu);
  $('#btnPackRepair').addEventListener('click', () => doRepair(ui.pack));

  $('#btnOverlayApply').addEventListener('click', () => doOverlay());
  $('#btnPackSwitch').addEventListener('click', () => ui.pack && doSwitch(ui.pack));
  $('#btnPackNew').addEventListener('click', () => openPackEditor(null, null, ''));
  $('#btnPackEdit').addEventListener('click', () => ui.pack && openPackEditor(ui.pack));
  $('#btnPackDelete').addEventListener('click', async () => {
    if (!ui.pack) { toast('先选一个整合包', 'warn'); return; }
    const res = await openDialog({
      title: '删除整合包',
      html: `<div>删除整合包 <b>${esc(ui.pack)}</b>？</div><div class="sub">只删清单定义，不删任何 VPK 文件。</div>`,
      buttons: [{ label: '取消', value: null, kind: 'ghost' }, { label: '删除', value: 'ok', kind: 'danger' }],
    });
    if (!res || res.value !== 'ok') return;
    absorb(await call('pack_delete', ui.pack));
    ui.pack = null;
    renderAll();
  });

  $('#btnPackFromEnabled').addEventListener('click', () => {
    const members = S.entries.filter((e) => e.enabled).map((e) => e.filename);
    if (!members.length) { toast('当前没有已启用的模组', 'warn'); return; }
    openPackEditor(null, members, '');
  });
  $('#btnPackFromSelection').addEventListener('click', () => {
    const members = S.entries.filter((e) => ui.sel.has(e.id)).map((e) => e.filename);
    if (!members.length) { toast('先在「模组管理」勾选要放进包的模组', 'warn'); return; }
    openPackEditor(null, members, '');
  });

  $('#btnPackArchive').addEventListener('click', doArchive);
  $('#btnPackFromFolder').addEventListener('click', async () => {
    const r = await call('pack_from_folder');
    if (!r) return;
    absorb(r);
    if (r.ok && r.names) await openPackEditor(null, r.names, r.packName || '');
  });
  $('#btnPackImport').addEventListener('click', async () => {
    const r = await call('pack_import');
    if (r && !r.cancelled) absorb(r);
  });
  $('#btnPackExport').addEventListener('click', async () => {
    if (!ui.pack) { toast('先选一个整合包', 'warn'); return; }
    const r = await call('pack_export', ui.pack);
    if (r && r.message) toast(r.message, r.ok ? 'ok' : 'error');
  });

  // pack member filter / sort / selection
  $('#pq').addEventListener('input', (e) => { pfilters.q = e.target.value; renderPackMembers(); });
  for (const th of $$('#packTable thead th[data-sort]')) {
    th.addEventListener('click', () => {
      const k = th.dataset.sort;
      if (psort.key === k) psort.dir = -psort.dir; else { psort.key = k; psort.dir = 1; }
      renderPackMembers();
    });
  }
  $('#packMembers').addEventListener('click', (e) => {
    const tr = e.target.closest('tr[data-key]');
    if (!tr) return;
    ui.packMember = tr.dataset.key;
    renderPackMembers();
  });
  $('#packMemberDetail').addEventListener('click', async (e) => {
    const b = e.target.closest('[data-pmact]');
    if (!b || !ui.packMember) return;
    const pack = currentPack();
    const row = pack ? packMemberRows(pack).find((x) => x.key === ui.packMember) : null;
    const e0 = row && row.e;
    if (!e0) return;
    const act = b.dataset.pmact;
    if (act === 'ws') await call('open_workshop', e0.wid);
    if (act === 'reveal') absorb(await call('reveal', e0.id));
    if (act === 'toggle') {
      if (!e0.localized) await runLocalize([e0.id], ui.pack);
      else { ui.sel = new Set([e0.id]); await toggleSelected(e0.enabled ? 'disable' : 'enable'); }
    }
  });

  // subs
  $('#subsBody').addEventListener('click', (e) => {
    const tr = e.target.closest('tr[data-wid]');
    if (!tr) return;
    ui.sub = tr.dataset.wid;
    renderSubs();
  });
  $('#subDetail').addEventListener('click', async (e) => {
    const b = e.target.closest('[data-sact]');
    if (!b || !ui.sub) return;
    const e0 = S.entries.find((x) => x.wid === ui.sub) || null;
    const act = b.dataset.sact;
    if (act === 'ws') await call('open_workshop', ui.sub);
    if (act === 'loc' && e0) await runLocalize([e0.id], ui.pack);
    if (act === 'reveal' && e0) absorb(await call('reveal', e0.id));
    if (act === 'toggle' && e0) { ui.sel = new Set([e0.id]); await toggleSelected(e0.enabled ? 'disable' : 'enable'); }
  });
  $('#btnFetchSubs').addEventListener('click', async () => absorb(await call('fetch_details', true)));
  $('#btnSubsRefresh').addEventListener('click', async () => absorb(await call('rescan')));
}

async function toggleSelected(mode, choices = null) {
  const ids = [...ui.sel];
  if (!ids.length) { toast('先在列表里勾选模组', 'warn'); return; }
  const r = await call('toggle', ids, mode, choices);
  if (r && r.needsConflict) {
    const picked = await askConflictChoices(r.conflicts, '版本冲突 · 启用前先选');
    if (!picked) return;
    return toggleSelected(mode, picked);
  }
  absorb(r);
}
bind();
initTitlebar();
initWindowResize();
