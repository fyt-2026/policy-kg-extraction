/* 通用小工具：请求、DOM、图标、侧边面板、提示条、颜色角色。所有页面共用。 */
const KG = window.KG = { pages: {} };

KG.ICON = {
  ask: 'M21 6h-2v9H6v2c0 .55.45 1 1 1h11l4 4V7c0-.55-.45-1-1-1zm-4 6V3c0-.55-.45-1-1-1H3c-.55 0-1 .45-1 1v14l4-4h10c.55 0 1-.45 1-1z',
  doc: 'M14 2H6c-1.1 0-1.99.9-1.99 2L4 20c0 1.1.89 2 1.99 2H18c1.1 0 2-.9 2-2V8l-6-6zm2 16H8v-2h8v2zm0-4H8v-2h8v2zm-3-5V3.5L18.5 9H13z',
  graph: 'M18 16.08c-.76 0-1.44.3-1.96.77L8.91 12.7c.05-.23.09-.46.09-.7s-.04-.47-.09-.7l7.05-4.11c.54.5 1.25.81 2.04.81 1.66 0 3-1.34 3-3s-1.34-3-3-3-3 1.34-3 3c0 .24.04.47.09.7L8.04 9.81C7.5 9.31 6.79 9 6 9c-1.66 0-3 1.34-3 3s1.34 3 3 3c.79 0 1.5-.31 2.04-.81l7.12 4.16c-.05.21-.08.43-.08.65 0 1.61 1.31 2.92 2.92 2.92 1.61 0 2.92-1.31 2.92-2.92s-1.31-2.92-2.92-2.92z',
  eval: 'M19 3H5c-1.1 0-2 .9-2 2v14c0 1.1.9 2 2 2h14c1.1 0 2-.9 2-2V5c0-1.1-.9-2-2-2zM9 17H7v-7h2v7zm4 0h-2V7h2v10zm4 0h-2v-4h2v4z',
  settings: 'M19.14 12.94c.04-.3.06-.61.06-.94 0-.32-.02-.64-.07-.94l2.03-1.58c.18-.14.23-.41.12-.61l-1.92-3.32c-.12-.22-.37-.29-.59-.22l-2.39.96c-.5-.38-1.03-.7-1.62-.94l-.36-2.54c-.04-.24-.24-.41-.48-.41h-3.84c-.24 0-.43.17-.47.41l-.36 2.54c-.59.24-1.13.57-1.62.94l-2.39-.96c-.22-.08-.47 0-.59.22L2.74 8.87c-.12.21-.08.47.12.61l2.03 1.58c-.05.3-.09.63-.09.94s.02.64.07.94l-2.03 1.58c-.18.14-.23.41-.12.61l1.92 3.32c.12.22.37.29.59.22l2.39-.96c.5.38 1.03.7 1.62.94l.36 2.54c.05.24.24.41.48.41h3.84c.24 0 .44-.17.47-.41l.36-2.54c.59-.24 1.13-.56 1.62-.94l2.39.96c.22.08.47 0 .59-.22l1.92-3.32c.12-.22.07-.47-.12-.61l-2.01-1.58zM12 15.6c-1.98 0-3.6-1.62-3.6-3.6s1.62-3.6 3.6-3.6 3.6 1.62 3.6 3.6-1.62 3.6-3.6 3.6z',
  search: 'M15.5 14h-.79l-.28-.27A6.471 6.471 0 0016 9.5 6.5 6.5 0 109.5 16c1.61 0 3.09-.59 4.23-1.57l.27.28v.79l5 4.99L20.49 19l-4.99-5zm-6 0C7.01 14 5 11.99 5 9.5S7.01 5 9.5 5 14 7.01 14 9.5 11.99 14 9.5 14z',
  send: 'M4 12l1.41 1.41L11 7.83V20h2V7.83l5.58 5.59L20 12l-8-8-8 8z',
  check: 'M9 16.17L4.83 12l-1.42 1.41L9 19 21 7l-1.41-1.41z',
  warn: 'M1 21h22L12 2 1 21zm12-3h-2v-2h2v2zm0-4h-2v-4h2v4z',
  info: 'M12 2C6.48 2 2 6.48 2 12s4.48 10 10 10 10-4.48 10-10S17.52 2 12 2zm1 15h-2v-6h2v6zm0-8h-2V7h2v2z',
  error: 'M12 2C6.48 2 2 6.48 2 12s4.48 10 10 10 10-4.48 10-10S17.52 2 12 2zm1 15h-2v-2h2v2zm0-4h-2V7h2v6z',
  open: 'M19 19H5V5h7V3H5c-1.11 0-2 .9-2 2v14c0 1.1.89 2 2 2h14c1.1 0 2-.9 2-2v-7h-2v7zM14 3v2h3.59l-9.83 9.83 1.41 1.41L19 6.41V10h2V3h-7z',
  more: 'M16.59 8.59L12 13.17 7.41 8.59 6 10l6 6 6-6z',
  back: 'M20 11H7.83l5.59-5.59L12 4l-8 8 8 8 1.41-1.41L7.83 13H20v-2z',
  history: 'M13 3a9 9 0 0 0-9 9H1l3.89 3.89.07.14L9 12H6c0-3.87 3.13-7 7-7s7 3.13 7 7-3.13 7-7 7c-1.93 0-3.68-.79-4.94-2.06l-1.42 1.42A8.954 8.954 0 0 0 13 21a9 9 0 0 0 0-18zm-1 5v5l4.28 2.54.72-1.21-3.5-2.08V8H12z',
  focus: 'M12 8c-2.21 0-4 1.79-4 4s1.79 4 4 4 4-1.79 4-4-1.79-4-4-4zm8.94 3A8.994 8.994 0 0 0 13 3.06V1h-2v2.06A8.994 8.994 0 0 0 3.06 11H1v2h2.06A8.994 8.994 0 0 0 11 20.94V23h2v-2.06A8.994 8.994 0 0 0 20.94 13H23v-2h-2.06zM12 19c-3.87 0-7-3.13-7-7s3.13-7 7-7 7 3.13 7 7-3.13 7-7 7z',
  plus: 'M19 13h-6v6h-2v-6H5v-2h6V5h2v6h6v2z',
  minus: 'M19 13H5v-2h14v2z',
  stop: 'M6 6h12v12H6z',
  speed: 'M20.38 8.57l-1.23 1.85a8 8 0 0 1-.22 7.58H5.07A8 8 0 0 1 15.58 6.85l1.85-1.23A10 10 0 0 0 3.35 19a2 2 0 0 0 1.72 1h13.85a2 2 0 0 0 1.74-1 10 10 0 0 0-.27-10.44zm-9.79 6.84a2 2 0 0 0 2.83 0l5.66-8.49-8.49 5.66a2 2 0 0 0 0 2.83z',
  close: 'M19 6.41L17.59 5 12 10.59 6.41 5 5 6.41 10.59 12 5 17.59 6.41 19 12 13.41 17.59 19 19 17.59 13.41 12z',
  arrowUp: 'M7 14l5-5 5 5z',
  arrowDown: 'M7 10l5 5 5-5z',
};

KG.icon = (name, cls = '') => `<svg class="i ${cls}" viewBox="0 0 24 24" aria-hidden="true"><path d="${KG.ICON[name]}"/></svg>`;

KG.esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
KG.fmt = (n, d = 0) => (n == null || Number.isNaN(+n)) ? '—' : (+n).toLocaleString('zh-CN', { maximumFractionDigits: d, minimumFractionDigits: d });
KG.pct = (x, d = 0) => x == null ? '—' : `${(x * 100).toFixed(d)}%`;
KG.$ = (sel, root = document) => root.querySelector(sel);
KG.$$ = (sel, root = document) => [...root.querySelectorAll(sel)];
KG.h = (html) => { const t = document.createElement('template'); t.innerHTML = html.trim(); return t.content.firstElementChild; };
KG.reduced = () => matchMedia('(prefers-reduced-motion: reduce)').matches;

KG.api = async (path, opts = {}) => {
  const o = { ...opts, headers: { ...(opts.body ? { 'Content-Type': 'application/json' } : {}), ...(opts.headers || {}) } };
  if (o.body && typeof o.body !== 'string') o.body = JSON.stringify(o.body);
  const r = await fetch(path, o);
  if (r.status === 401) { location.href = '/login'; throw new Error('请先登录'); }
  const j = await r.json().catch(() => ({}));
  if (!r.ok) { const e = new Error(j.detail || `请求失败（${r.status}）`); e.status = r.status; throw e; }
  return j;
};

/* POST + SSE：fetch 读流，按空行切事件。 */
KG.sse = async function* (url, body, signal) {
  const r = await fetch(url, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body), signal });
  if (r.status === 401) { location.href = '/login'; return; }
  if (!r.ok) { const j = await r.json().catch(() => ({})); throw new Error(j.detail || `请求失败（${r.status}）`); }
  const reader = r.body.getReader(); const dec = new TextDecoder(); let buf = '';
  for (;;) {
    const { value, done } = await reader.read();
    if (done) break;
    buf += dec.decode(value, { stream: true });
    let i;
    while ((i = buf.indexOf('\n\n')) >= 0) {
      const raw = buf.slice(0, i); buf = buf.slice(i + 2);
      let ev = 'message', data = '';
      for (const line of raw.split('\n')) {
        if (line.startsWith('event:')) ev = line.slice(6).trim();
        else if (line.startsWith('data:')) data += line.slice(5).trim();
      }
      if (data) yield [ev, JSON.parse(data)];
    }
  }
};

/* 颜色角色：从 CSS 变量读，给 canvas / ECharts 用（组件里不写死颜色）。 */
KG.role = (name) => getComputedStyle(document.documentElement).getPropertyValue(`--md-sys-color-${name}`).trim();
KG.dataColor = (i) => i < 0 ? KG.role('outline') : getComputedStyle(document.documentElement).getPropertyValue(`--kg-data-${i % 14}`).trim();
KG.mix = (hex, toHex, t) => {
  const p = (h) => [1, 3, 5].map((k) => parseInt(h.slice(k, k + 2), 16));
  const a = p(hex), b = p(toHex);
  return '#' + a.map((v, k) => Math.round(v + (b[k] - v) * t).toString(16).padStart(2, '0')).join('');
};
KG.alpha = (hex, a) => { const p = [1, 3, 5].map((k) => parseInt(hex.slice(k, k + 2), 16)); return `rgba(${p.join(',')},${a})`; };

/* 提示条 */
let snackTimer;
KG.snack = (msg, ms = 4000) => {
  const s = KG.$('#snack'); s.textContent = msg; s.classList.add('show');
  clearTimeout(snackTimer); snackTimer = setTimeout(() => s.classList.remove('show'), ms);
};

/* 侧边面板（M3 side sheet，从右侧滑入，标准缓动 emphasized-decelerate） */
KG.sheet = {
  open(title, html) {
    KG.$('#sheet-title').textContent = title;
    const body = KG.$('#sheet-body');
    if (typeof html === 'string') body.innerHTML = html; else { body.innerHTML = ''; body.append(html); }
    body.scrollTop = 0;
    const s = KG.$('#sheet'); s.classList.add('open'); s.setAttribute('aria-hidden', 'false');
    document.body.classList.add('sheet-open');
    setTimeout(() => window.dispatchEvent(new Event('kg-sheet')), 520);
    setTimeout(() => KG.$('#sheet-close').focus({ preventScroll: true }), 50);
    return body;
  },
  close() {
    const s = KG.$('#sheet'); s.classList.remove('open'); s.setAttribute('aria-hidden', 'true');
    document.body.classList.remove('sheet-open');
    setTimeout(() => window.dispatchEvent(new Event('kg-sheet')), 420);
    KG.sheet.onclose && KG.sheet.onclose(); KG.sheet.onclose = null;
  },
  isOpen: () => KG.$('#sheet').classList.contains('open'),
};

/* 对话框 */
KG.dialog = (title, bodyHtml, actions) => new Promise((resolve) => {
  const scrim = KG.h('<div class="scrim"></div>');
  const d = KG.h(`<div class="dialog" role="alertdialog" aria-modal="true"><h2>${KG.esc(title)}</h2><div class="body-medium cjk-read on-variant">${bodyHtml}</div><div class="actions"></div></div>`);
  for (const [label, value, cls] of actions) {
    const b = KG.h(`<button class="btn ${cls || 'btn-text'} sl" type="button">${KG.esc(label)}</button>`);
    b.onclick = () => done(value); d.querySelector('.actions').append(b);
  }
  const done = (v) => { d.classList.remove('show'); scrim.classList.remove('show'); setTimeout(() => { d.remove(); scrim.remove(); }, 220); resolve(v); };
  scrim.onclick = () => done(null);
  document.body.append(scrim, d);
  requestAnimationFrame(() => { scrim.classList.add('show'); d.classList.add('show'); d.querySelector('.actions .btn:last-child').focus(); });
});

/* 原文段落的侧边面板：点引用编号或来源卡片时打开 */
KG.openChunk = async (chunk, highlight = '') => {
  const body = KG.sheet.open('原文', '<div class="sheet-skel"><div class="skeleton" style="height:20px;width:70%"></div><div class="skeleton" style="height:120px;margin-top:16px"></div></div>');
  try {
    const c = await KG.api(`/api/chunk/${chunk}`);
    let text = KG.esc(c.text);
    if (highlight) {
      const hs = highlight.split(/[，。；、\s]+/).filter((s) => s.length >= 4).slice(0, 6);
      for (const h of hs) text = text.split(KG.esc(h)).join(`<mark>${KG.esc(h)}</mark>`);
    }
    body.innerHTML = `
      <div class="title-medium">${KG.esc(c.title)}</div>
      <div class="meta-row body-small on-variant">${c.wenhao ? `<span class="num">${KG.esc(c.wenhao)}</span>` : ''}<span>${KG.esc(c.issuer)}</span><span class="num">${KG.esc(c.date)}</span>${c.timeliness ? KG.tl(c.timeliness.state, c.timeliness.text) : ''}</div>
      <p class="body-small on-variant passage-pos num">第 ${c.position} / ${c.of} 段 · chunk ${c.chunk}</p>
      ${c.prev ? `<p class="passage-ctx body-medium cjk-read">…${KG.esc(c.prev)}</p>` : ''}
      <p class="passage body-large cjk-read">${text}</p>
      ${c.next ? `<p class="passage-ctx body-medium cjk-read">${KG.esc(c.next)}…</p>` : ''}
      <div class="sheet-actions">
        <a class="btn btn-tonal sl" href="#/doc/${encodeURIComponent(c.doc_id)}">打开文件</a>
        <a class="btn btn-text sl" href="${KG.esc(c.url)}" target="_blank" rel="noopener">政府网原文 ${KG.icon('open', 's18')}</a>
      </div>`;
  } catch (e) { body.innerHTML = `<p class="state-msg">${KG.esc(e.message)}</p>`; }
};

KG.TYPE_LABEL = { doc: '库内文件', extdoc: '库外文件', org: '机关', region: '地区', topic: '主题', category: '分类' };
KG.REL_PLAIN = {
  引用: '提到了', 依据: '是依据……制定的', 修订: '修改了', 废止: '宣布作废了', 批准: '批准了', 答复: '答复了（批复）',
  牵头: '由……牵头办', 负责: '由……参与办', 主送: '发给了', 转发: '转发了……的文件', 发布: '发布了', 涉及主题: '讲到了主题', 涉及地区: '涉及地区', 属于分类: '属于分类',
};

/* 时效性标签（北大法宝式）：只有库内废止 / 修订 / 同名新版本能推出的三档 */
KG.TL = { valid: '现行有效', amended: '已修改', superseded: '已修改', repealed: '已废止' };
KG.tl = (state, text) => state ? `<span class="tl tl-${state === 'superseded' ? 'amended' : state}" title="${KG.esc(text || '库内未见废止或修订记录')}">${KG.TL[state]}</span>` : '';
/* 一行说明放进 (i) 提示里，不占版面 */
KG.tip = (text) => `<span class="tip" tabindex="0" title="${KG.esc(text)}" aria-label="${KG.esc(text)}">${KG.icon('info', 's16')}</span>`;
KG.ms = (ms) => ms == null ? '—' : ms >= 1000 ? `${(ms / 1000).toFixed(1)} s` : `${Math.round(ms)} ms`;
KG.tok = (t) => t ? `<span class="num">${KG.fmt(t.in)}${t.out ? ` / ${KG.fmt(t.out)}` : ''} tok</span>` : '';

/* 空状态 / 出错状态 */
KG.stateBox = (title, text, action = '') => `<div class="state-box"><div class="title-medium">${KG.esc(title)}</div><p class="body-medium cjk-read on-variant">${text}</p>${action}</div>`;
