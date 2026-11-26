"""控制台页面（单文件 HTML，无外部资源）。"""

from __future__ import annotations

import html

_TEMPLATE = """<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>__TITLE__ · AIchatExport 控制台</title>
<style>
:root {
  --bg:#0f1115; --panel:#171a21; --panel2:#1d212b; --line:#2a2f3a;
  --text:#e6e8ee; --muted:#8b93a7; --accent:#6ea8fe; --ok:#7ee0b8; --warn:#f7b267; --bad:#f48498;
}
* { box-sizing:border-box; }
body { margin:0; background:var(--bg); color:var(--text); font:13px/1.6 -apple-system,"Segoe UI","PingFang SC","Microsoft YaHei",sans-serif; }
header { position:sticky; top:0; z-index:10; display:flex; align-items:center; gap:14px;
  padding:14px 20px; background:rgba(15,17,21,.94); backdrop-filter:blur(8px); border-bottom:1px solid var(--line); }
h1 { font-size:16px; margin:0; font-weight:650; }
.root { color:var(--muted); font-size:12px; font-family:ui-monospace,Consolas,monospace; }
.head-actions { margin-left:auto; display:flex; align-items:center; gap:8px; }
.status { display:inline-flex; align-items:center; gap:8px; padding:6px 14px; border-radius:999px;
  border:1px solid var(--line); background:var(--panel2); color:var(--muted);
  font-size:13px; font-weight:600; letter-spacing:.02em; transition:.2s; }
.status .dot { width:10px; height:10px; }
.status.running { border-color:#3a5f92; background:linear-gradient(90deg,#1b2a42,#253c60); color:#d7e6ff;
  box-shadow:0 0 0 1px rgba(110,168,254,.25), 0 0 16px rgba(110,168,254,.25); }
.status.ok { border-color:#2f5c4c; background:linear-gradient(90deg,#142a23,#1b3a30); color:#a9f0d3; }
.status.warn { border-color:#6a5330; background:linear-gradient(90deg,#2e2413,#3c2f19); color:#ffd9a3; }
.status.bad { border-color:#5c3038; background:linear-gradient(90deg,#311b20,#40232a); color:#ffb4c0; }
.dot { width:8px; height:8px; border-radius:50%; background:var(--muted); }
.dot.running { background:var(--accent); animation:pulse 1s infinite; }
.dot.ok { background:var(--ok); }
.dot.warn { background:var(--warn); }
.dot.bad { background:var(--bad); }
@keyframes pulse { 50% { opacity:.25; } }
main { display:grid; grid-template-columns:340px minmax(0,1fr) 300px; gap:14px; padding:14px 18px 28px; align-items:start; }
@media (max-width:1180px) { main { grid-template-columns:340px minmax(0,1fr); } aside.artifacts { grid-column:1 / -1; } }
@media (max-width:820px) { main { grid-template-columns:1fr; } }
.panel { background:var(--panel); border:1px solid var(--line); border-radius:12px; }
.side { padding:14px; display:flex; flex-direction:column; gap:16px; }
.group h2 { font-size:12px; color:var(--muted); text-transform:uppercase; letter-spacing:.08em; margin:0 0 8px; font-weight:600; }
.step { position:relative; padding-left:30px; margin-bottom:12px; }
.step::before { content:""; position:absolute; left:12px; top:26px; bottom:-12px; width:1px; background:var(--line); }
.steps > .step:last-child::before { display:none; }
.step .no { position:absolute; left:0; top:0; width:25px; height:25px; border-radius:50%; background:var(--panel2);
  border:1px solid var(--line); color:var(--muted); display:flex; align-items:center; justify-content:center;
  font-size:11px; font-weight:650; }
.step .title { font-size:12px; font-weight:600; color:var(--text); line-height:25px; }
.step .title small { font-weight:400; color:var(--muted); margin-left:6px; font-size:11px; }
.step .body { margin-top:6px; }
.row { display:flex; gap:8px; margin-bottom:8px; flex-wrap:wrap; }
label.field { display:flex; flex-direction:column; gap:3px; flex:1; min-width:110px; font-size:11px; color:var(--muted); }
select, input[type=number], input[type=text], input[type=password] { width:100%; padding:6px 8px; border-radius:7px; border:1px solid var(--line);
  background:var(--panel2); color:var(--text); outline:none; font-size:12px; }
button { padding:7px 12px; border-radius:8px; border:1px solid var(--line); background:var(--panel2);
  color:var(--text); cursor:pointer; font-size:12px; transition:.15s; }
button:hover:not(:disabled) { border-color:var(--accent); color:#fff; }
button.primary { background:#20304a; border-color:#33507a; color:#cfe0ff; }
button:disabled { opacity:.45; cursor:not-allowed; }
button.busy { opacity:.5; cursor:not-allowed; }
.checks { display:flex; gap:10px; flex-wrap:wrap; font-size:12px; color:var(--muted); }
.checks label { display:inline-flex; align-items:center; gap:4px; }
.fmts { display:flex; flex-direction:column; gap:5px; }
.fmts label { display:flex; align-items:center; gap:6px; font-size:12px; color:var(--text); cursor:pointer; }
.fmts .what { color:var(--muted); font-size:11px; }
.client { background:var(--panel2); border:1px solid var(--line); border-radius:9px; padding:9px 10px; margin-bottom:8px; }
.client .name { font-weight:600; font-size:12px; display:flex; justify-content:space-between; }
.badge { font-size:10px; padding:1px 7px; border-radius:999px; border:1px solid var(--line); color:var(--muted); }
.badge.ok { color:var(--ok); border-color:#2f5c4c; }
.badge.bad { color:var(--bad); border-color:#5c3038; }
.client .meta { color:var(--muted); font-size:11px; margin-top:3px; word-break:break-all; }
.center { display:flex; flex-direction:column; gap:14px; min-width:0; }
.metrics { display:grid; grid-template-columns:repeat(4,1fr); gap:10px; }
.metric { background:var(--panel); border:1px solid var(--line); border-radius:12px; padding:12px 14px; }
.metric .k { color:var(--muted); font-size:11px; }
.metric .v { font-size:22px; font-weight:650; margin-top:2px; }
.pending { min-height:16px; margin:6px 2px 0; color:var(--warn); font-size:12px; }
.logbox { background:var(--panel); border:1px solid var(--line); border-radius:12px; display:flex; flex-direction:column; overflow:hidden; }
.logbox .head { display:flex; align-items:center; gap:10px; padding:10px 14px; border-bottom:1px solid var(--line); }
.logbox .head .t { font-weight:600; font-size:13px; }
.logbox .head .s { color:var(--muted); font-size:11px; }
.logbox .head .status { margin-left:auto; }
pre#log { margin:0; padding:12px 14px; height:620px; overflow:auto; white-space:pre-wrap; word-break:break-word;
  font:12px/1.6 ui-monospace,Consolas,"Cascadia Mono",monospace; color:#c5cede; }
pre#log a { color:var(--accent); text-decoration:underline; }
aside.artifacts { padding:14px; }
aside.artifacts h2 { font-size:12px; color:var(--muted); margin:0 0 10px; letter-spacing:.06em; }
.file { display:block; padding:6px 8px; border-radius:7px; text-decoration:none; color:var(--text); font-size:12px; }
.file:hover { background:var(--panel2); }
.file .sub { color:var(--muted); font-size:10px; font-family:ui-monospace,Consolas,monospace; }
.file-row { display:flex; align-items:center; gap:4px; }
.file-row .file { flex:1; min-width:0; overflow:hidden; text-overflow:ellipsis; white-space:nowrap; }
button.tiny { padding:2px 7px; font-size:11px; line-height:1.5; }
button.danger { border-color:#5c3038; color:#ffb4c0; }
button.danger:hover:not(:disabled) { border-color:#8a3a46; color:#fff; background:#3a1f24; }
.storage { border:1px solid var(--line); border-radius:9px; padding:6px 8px; margin-bottom:12px; }
.storage .row2 { display:flex; align-items:center; gap:8px; font-size:11px; padding:4px 0; }
.storage .row2 + .row2 { border-top:1px solid rgba(255,255,255,.05); }
.storage .grow { flex:1; min-width:0; color:var(--muted); }
.storage .grow b { color:var(--text); font-weight:600; }
.empty { color:var(--muted); font-size:12px; padding:6px 2px; }
.hint { color:#586074; font-size:11px; margin-top:6px; }
details.adv summary { cursor:pointer; color:var(--muted); font-size:11px; }
.llm-card { border:1px solid #3a4a6b; border-left:3px solid var(--accent); border-radius:10px;
  background:linear-gradient(180deg, rgba(110,168,254,.13), rgba(110,168,254,.03));
  padding:10px 12px; margin-bottom:12px; }
.llm-card.warn { border-color:#6b4a2a; border-left-color:var(--warn);
  background:linear-gradient(180deg, rgba(247,178,103,.16), rgba(247,178,103,.03)); }
.llm-card.ok { border-color:#2f5c4c; border-left-color:var(--ok);
  background:linear-gradient(180deg, rgba(126,224,184,.12), rgba(126,224,184,.03)); }
.llm-head { display:flex; align-items:center; gap:8px; }
.llm-head .t { font-weight:650; font-size:12px; letter-spacing:.02em; }
.llm-head .s { margin-left:auto; font-size:11px; color:var(--muted); }
.llm-card.warn .llm-head .s { color:var(--warn); }
.llm-card.ok .llm-head .s { color:var(--ok); }
.llm-body { margin-top:9px; }
.llm-note { margin:0 0 9px; padding:7px 10px; border-radius:7px; font-size:11.5px; line-height:1.6;
  background:rgba(255,255,255,.06); border-left:2px solid var(--warn); color:#d8e1f2; }
.llm-card.ok .llm-note { border-left-color:var(--ok); }
.llm-note b { color:#fff; font-weight:650; }
.llm-hints { margin-top:6px; color:#a8b8d0; font-size:11px; line-height:1.8; }
.llm-hints code { color:#cfe0ff; background:rgba(110,168,254,.14); padding:0 4px; border-radius:3px;
  font-family:ui-monospace,Consolas,monospace; }
.modal { position:fixed; inset:0; z-index:60; display:flex; align-items:center; justify-content:center;
  background:rgba(0,0,0,.58); backdrop-filter:blur(2px); }
.modal[hidden] { display:none; }
.modal-card { width:min(430px, calc(100vw - 40px)); background:var(--panel); border:1px solid var(--line);
  border-radius:12px; padding:18px 18px 14px; box-shadow:0 20px 60px rgba(0,0,0,.55); }
.modal-title { font-size:14px; font-weight:650; margin-bottom:8px; }
.modal-text { color:#b9c3d6; font-size:12.5px; line-height:1.75; }
.modal-actions { display:flex; justify-content:flex-end; gap:8px; margin-top:16px; }
</style>
</head>
<body>
<header>
  <h1>AIchatExport 控制台</h1>
  <span class="root">__DATA_ROOT__</span>
  <div class="head-actions">
    <button class="danger" data-del-scope="all" title="删除采集、对话、知识汇总、脑图和缓存（保留登录态与模型配置）">全部重置</button>
  </div>
</header>

<main>
  <section class="panel side">
    <div class="group">
      <h2>1 · 环境</h2>
      <button data-action="detect">侦测客户端</button>
      <div id="clients"><div class="empty">点击后显示安装位置、调试端口、缓存状态</div></div>
    </div>

    <div class="group">
      <h2>2 · 采集</h2>
      <div class="row">
        <label class="field">客户端
          <select id="product"><option value="yuanbao">元宝</option><option value="doubao">豆包</option><option value="ima">ima</option><option value="qwen">千问</option></select>
        </label>
        <label class="field">方式
          <select id="mode">
            <option value="cache">cache（离线，先退出客户端）</option>
            <option value="auto">auto（自动降级）</option>
            <option value="cdp">cdp（需调试端口）</option>
            <option value="replay">replay（凭证重放）</option>
            <option value="ui">ui（网页兜底）</option>
          </select>
        </label>
      </div>
      <div class="row">
        <button class="primary" data-action="collect">开始采集并归一化</button>
        <button id="btnStop" class="danger" disabled>停止采集</button>
        <button data-action="export">导出对话 (md)</button>
      </div>
      <div class="row">
        <button data-action="launch" title="带 --remote-debugging-port 启动当前客户端，供 cdp / auto 方式读取页面数据">启动客户端（调试端口）</button>
      </div>
      <div class="hint">采集当前客户端后自动归一化同一个客户端，结束时在任务日志列出可汇总话题。cache 需要客户端完全退出；cdp 会等你在客户端里滚动列表、点开会话。千问桌面端要先点「启动客户端（调试端口）」，方式选 cdp 才能拿到正文。过程中可随时「停止采集」，已落盘的数据会保留，再次采集可从断点继续。</div>
    </div>

    <div class="group">
      <h2>3 · 汇总与脑图</h2>
      <div class="hint" style="margin-bottom:10px">按 1 → 2 顺序操作，后一步读取前一步的产物；采集与归一化已合并在上一步完成。</div>

      <div class="llm-card warn" id="llmCard">
        <div class="llm-head">
          <span class="t">大模型配置</span>
          <span class="s" id="llmState">检测中…</span>
          <button class="tiny" id="llmToggle">展开</button>
        </div>
        <div class="llm-body" id="llmBody" hidden>
          <div class="llm-note"><b>不填也能用</b>：未配置时「知识汇总」和「生成脑图」直接用规则抽取，要点少、归纳弱。填入自己的 API Key 后调用大模型，效果明显更好。Key 只保存在本机 <b>data/llm.local.json</b>，不会上传。</div>
          <div class="row">
            <label class="field">服务地址（base_url）
              <input id="llmBase" type="text" placeholder="https://api.openai.com/v1">
            </label>
            <label class="field">模型
              <input id="llmModel" type="text" placeholder="gpt-4o-mini">
            </label>
          </div>
          <div class="row">
            <label class="field">API Key
              <input id="llmKey" type="password" autocomplete="off" placeholder="sk-...">
            </label>
            <label class="field" style="max-width:118px">超时（秒）
              <input id="llmTimeout" type="number" min="5" max="600" placeholder="120">
            </label>
          </div>
          <div class="row">
            <button class="primary" id="llmSave">保存</button>
            <button id="llmTest">测试连接</button>
            <button class="danger" id="llmClear">清除配置</button>
          </div>
          <div class="llm-hints" id="llmMsg">常用：DeepSeek <code>https://api.deepseek.com/v1</code> · OpenAI <code>https://api.openai.com/v1</code> · 混元 <code>https://tokenhub.tencentmaas.com/v1</code></div>
        </div>
      </div>

      <div class="steps">
        <div class="step">
          <span class="no">1</span>
          <div class="title">知识汇总 <small>逐会话摘要 + 跨会话主题合并 → data/out/knowledge</small></div>
          <div class="body">
            <div class="hint" id="llmHint">以助手回答为知识主体；正在检测 LLM 配置…</div>
            <div class="checks" id="kProdFilter"></div>
            <div class="row">
              <label class="field">会话范围（如 1、1,2、1-5，留空=全部）
                <input id="kSelect" type="text" placeholder="1-5">
              </label>
            </div>
            <div class="row"><button data-action="knowledge">知识汇总</button></div>
            <div class="hint">不勾选客户端=汇总全部；序号见归一化后任务日志里列出的话题（按更新时间从新到旧，1=最新），可填单个、逗号分隔或区间。改完范围可反复汇总，不用重新采集。</div>
          </div>
        </div>
        <div class="step">
          <span class="no">2</span>
          <div class="title">生成脑图 <small>知识汇总 → LLM 归类合并 → data/out/mindmap</small></div>
          <div class="body">
            <div class="row">
              <div class="fmts">
                <label><input type="radio" name="fmt" class="fmt" value="html" checked>html<span class="what">浏览器打开，可折叠/搜索/看引用</span></label>
                <label><input type="radio" name="fmt" class="fmt" value="md">md<span class="what">任意 Markdown 编辑器 / 笔记软件</span></label>
                <label><input type="radio" name="fmt" class="fmt" value="mm">mm<span class="what">FreeMind、XMind 等思维导图软件</span></label>
                <label><input type="radio" name="fmt" class="fmt" value="xmind">xmind<span class="what">XMind 直接打开</span></label>
              </div>
            </div>
            <div class="hint">单选，只生成选中的一种格式。生成时会调用 LLM 把主题下的零散要点归类、合并成有层次的脑图；LLM 不可用时自动回落到规则大纲。</div>
            <div class="row"><button data-action="mindmap">生成脑图</button></div>
          </div>
        </div>
      </div>
      <div class="row"><button data-action="verify">验收自检</button></div>
      <div class="hint">采集归一化、知识汇总、生成脑图都跑完后再自检，检查覆盖率、完整性、幂等与来源可回溯。</div>
    </div>
  </section>

  <section class="center">
    <div class="metrics">
      <div class="metric"><div class="k">会话</div><div class="v" id="mConv">-</div></div>
      <div class="metric"><div class="k">消息</div><div class="v" id="mMsg">-</div></div>
      <div class="metric"><div class="k">主题</div><div class="v" id="mTopic">-</div></div>
      <div class="metric"><div class="k">要点</div><div class="v" id="mPoint">-</div></div>
    </div>
    <div class="pending" id="mPending"></div>

    <div class="logbox">
      <div class="head">
        <span class="t">任务日志</span>
        <span class="s" id="jobMeta">尚未运行</span>
        <span class="status" id="statusBar"><i class="dot" id="dot"></i><span id="statusText">空闲</span></span>
      </div>
      <pre id="log">等待操作…</pre>
    </div>
  </section>

  <aside class="panel artifacts">
    <h2>产物</h2>
    <div id="storage" class="storage"></div>
    <div id="artifacts"><div class="empty">还没有生成结果</div></div>
  </aside>
</main>

<div class="modal" id="confirmModal" hidden>
  <div class="modal-card" role="dialog" aria-modal="true">
    <div class="modal-title" id="confirmTitle">确认操作</div>
    <div class="modal-text" id="confirmText"></div>
    <div class="modal-actions">
      <button id="confirmCancel">取消</button>
      <button class="danger" id="confirmOk">确定删除</button>
    </div>
  </div>
</div>

<script>
const POLL_MS = 1200;
const ACTION_NAMES = {detect:'侦测客户端', launch:'启动客户端', collect:'采集并归一化', harvest:'采集', normalize:'归一化', knowledge:'知识汇总', mindmap:'生成脑图', verify:'验收自检', export:'导出对话'};
const STATUS_NAMES = {running:'运行中', done:'完成', error:'失败', stopped:'已停止'};
let currentJob = null;
let lastLogCount = -1;
let lastStatus = null;
let lastFinished = null;
let busy = false;
let serverDown = false;
let kFilterSig = '';
let storageSig = '';

// 页面内确认框：不依赖 window.confirm，避免浏览器拦截对话框后按钮无反应
let confirmResolve = null;
function askConfirm(title, text, okLabel) {
  return new Promise(resolve => {
    const modal = document.getElementById('confirmModal');
    if (!modal) { resolve(false); return; }
    document.getElementById('confirmTitle').textContent = title;
    document.getElementById('confirmText').textContent = text;
    document.getElementById('confirmOk').textContent = okLabel || '确定删除';
    confirmResolve = resolve;
    modal.hidden = false;
    document.getElementById('confirmCancel').focus();
  });
}
function closeConfirm(result) {
  const modal = document.getElementById('confirmModal');
  if (modal) modal.hidden = true;
  const resolve = confirmResolve;
  confirmResolve = null;
  if (resolve) resolve(result);
}
document.getElementById('confirmOk').addEventListener('click', () => closeConfirm(true));
document.getElementById('confirmCancel').addEventListener('click', () => closeConfirm(false));
document.getElementById('confirmModal').addEventListener('click', ev => {
  if (ev.target.id === 'confirmModal') closeConfirm(false);
});
document.addEventListener('keydown', ev => {
  if (ev.key === 'Escape' && confirmResolve) closeConfirm(false);
});


async function api(url, options) {
  const resp = await fetch(url, options);
  const data = await resp.json().catch(() => ({}));
  if (!resp.ok) throw new Error(data.error || ("HTTP " + resp.status));
  return data;
}

function setStatus(kind, text) {
  const bar = document.getElementById('statusBar');
  if (bar) bar.className = 'status' + (kind ? ' ' + kind : '');
  const dot = document.getElementById('dot');
  if (dot) dot.className = 'dot' + (kind ? ' ' + kind : '');
  document.getElementById('statusText').textContent = text;
}

function lock(disabled) {
  busy = disabled;
  // 按钮保持可点击：任务运行中/服务断开时点击也能得到明确提示
  document.querySelectorAll('[data-action]').forEach(btn => btn.classList.toggle('busy', disabled));
  document.querySelectorAll('select, input').forEach(el => el.disabled = disabled);
  // 运行中才允许停止；空闲时禁用
  const stopBtn = document.getElementById('btnStop');
  if (stopBtn) stopBtn.disabled = !disabled;
}

function escHtml(text) {
  return String(text == null ? '' : text).replace(/[&<>"']/g, ch =>
    ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[ch]));
}

// 日志里的 /files/... 渲染成可点击链接（如生成的脑图）
function linkify(line) {
  return escHtml(line).replace(/(\\/files\\/[^\\s"'<>]+)/g,
    '<a href="$1" target="_blank" rel="noopener">$1</a>');
}

function renderLogs(lines) {
  lines = lines || [];
  const log = document.getElementById('log');
  if (!lines.length) {
    if (lastLogCount !== 0) { log.textContent = '等待操作…'; lastLogCount = 0; }
    return;
  }
  // 服务端历史被清空/重置后重新来过；平时只追加新行，保留界面上的本地提示
  if (lastLogCount < 0 || lines.length < lastLogCount) {
    log.innerHTML = '';
    lastLogCount = 0;
  }
  const fresh = lines.slice(lastLogCount);
  if (!fresh.length) return;
  const sep = log.textContent && !log.textContent.endsWith('\\n') ? '\\n' : '';
  log.insertAdjacentHTML('beforeend', sep + fresh.map(linkify).join('\\n'));
  lastLogCount = lines.length;
  log.scrollTop = log.scrollHeight;
}

function appendLog(text) {
  const log = document.getElementById('log');
  if (lastLogCount === 0) { log.textContent = ''; lastLogCount = 1; }
  log.insertAdjacentHTML('beforeend', (log.textContent ? '\\n' : '') + linkify(text));
  log.scrollTop = log.scrollHeight;
}

function fmtSize(n) {
  if (n > 1048576) return (n / 1048576).toFixed(1) + ' MB';
  if (n > 1024) return (n / 1024).toFixed(1) + ' KB';
  return n + ' B';
}

function renderCounts(counts) {
  document.getElementById('mConv').textContent = counts.conversations ?? 0;
  document.getElementById('mMsg').textContent = counts.messages ?? 0;
  document.getElementById('mTopic').textContent = counts.topics ?? 0;
  document.getElementById('mPoint').textContent = counts.points ?? 0;
  const pending = document.getElementById('mPending');
  if (!pending) return;
  const sc = counts.staged_conversations ?? 0;
  const sm = counts.staged_messages ?? 0;
  const hasNew = sc > (counts.conversations ?? 0) || sm > (counts.messages ?? 0);
  pending.textContent = hasNew ? `采集层已有 ${sc} 会话 / ${sm} 消息，完成「采集并归一化」后计入上方指标` : '';
}

function renderClients(products) {
  if (!products || !products.length) return;
  document.getElementById('clients').innerHTML = products.map(p => {
    const port = p.cdp_open ? '<span class="badge ok">端口开</span>' : '<span class="badge">端口关</span>';
    const run = p.running ? '<span class="badge bad">运行中</span>' : '<span class="badge ok">未运行</span>';
    const profile = p.profile ? p.profile : '未找到 profile';
    return `<div class="client">
      <div class="name"><span>${p.display_name}</span><span>${port} ${run}</span></div>
      <div class="meta">${profile}</div>
      ${p.warnings && p.warnings.length ? `<div class="meta">! ${p.warnings[0]}</div>` : ''}
    </div>`;
  }).join('');
}

function renderArtifacts(items) {
  const box = document.getElementById('artifacts');
  if (!items || !items.length) {
    box.innerHTML = '<div class="empty">还没有生成结果</div>';
    return;
  }
  box.innerHTML = items.map(item => {
    const dir = item.path.split('/').slice(0, -1).join('/');
    return `<div class="file-row">
      <a class="file" href="${item.url}" target="_blank" rel="noopener">
        ${item.name}<span class="sub"> · ${dir} · ${fmtSize(item.size)}</span></a>
      <button class="tiny danger" data-del-file="${item.path}" title="删除该产物">删</button>
    </div>`;
  }).join('');
}

function renderKnowledgeFilter(items) {
  const box = document.getElementById('kProdFilter');
  if (!box) return;
  const list = (items || []).filter(p => (p.conversations || 0) > 0);
  const sig = (busy ? 'B' : '') + list.map(p => `${p.product}:${p.conversations}`).join(',');
  if (sig === kFilterSig) return;  // 轮询重绘会打断勾选，内容没变就不动
  kFilterSig = sig;
  // 记住已勾选的客户端
  const checked = new Set(Array.from(box.querySelectorAll('.kprod:checked')).map(el => el.value));
  if (!list.length) {
    box.innerHTML = '<div class="hint">暂无已归一化的会话：先完成「采集并归一化」。</div>';
    return;
  }
  const dis = busy ? ' disabled' : '';
  box.innerHTML = list.map(p =>
    `<label><input type="checkbox" class="kprod" value="${p.product}"${checked.has(p.product) ? ' checked' : ''}${dis}> ${p.display || p.product}（${p.conversations}）</label>`
  ).join('');
}

let llmOpen = null;   // null=按配置状态自动展开（未配置展开、已配置收起）
let llmTouched = false;  // 用户改过输入框后，轮询不再覆盖

function llmSetMsg(text, kind) {
  const el = document.getElementById('llmMsg');
  if (!el) return;
  el.textContent = text || '';
  el.style.color = kind === 'bad' ? 'var(--bad)' : (kind === 'ok' ? 'var(--ok)' : '');
}

function renderLlm(llm) {
  llm = llm || {};
  const ok = !!llm.configured;
  const card = document.getElementById('llmCard');
  if (card) {
    card.classList.toggle('warn', !ok);
    card.classList.toggle('ok', ok);
  }
  const srcText = { env: '环境变量', file: '本机配置', disabled: '已禁用', none: '' }[llm.source] || '';
  const state = document.getElementById('llmState');
  if (state) {
    state.textContent = ok
      ? `已配置 · ${llm.model}${srcText ? ' · ' + srcText : ''}`
      : (llm.source === 'disabled' ? '环境变量已禁用 LLM' : '未配置 · 当前用规则抽取');
  }
  const body = document.getElementById('llmBody');
  if (body && llmOpen === null) body.hidden = ok;
  const toggle = document.getElementById('llmToggle');
  if (toggle && body) toggle.textContent = body.hidden ? '展开' : '收起';
  if (!llmTouched) {
    document.getElementById('llmBase').value = llm.base_url || '';
    document.getElementById('llmModel').value = llm.model || '';
    document.getElementById('llmTimeout').value = llm.timeout || 120;
    document.getElementById('llmKey').placeholder = ok ? `已保存 ${llm.key_masked}，留空则不改` : 'sk-...';
  }
  const el = document.getElementById('llmHint');
  if (!el) return;
  if (ok) {
    el.textContent = `已启用 LLM（${llm.model}）：汇总时调用模型提炼要点，调用失败才降级为抽取式摘要。`;
    el.style.color = '';
  } else if (llm.source === 'disabled') {
    el.textContent = '环境变量 AI_MEMORY_LLM_DISABLE=1，LLM 被强制关闭：当前用规则抽取。';
    el.style.color = 'var(--warn)';
  } else {
    el.textContent = '未配置大模型：当前用规则抽取（要点少、归纳弱）。在上方「大模型配置」填入 API Key 可显著提升效果。';
    el.style.color = 'var(--warn)';
  }
}

function llmForm() {
  return {
    base_url: document.getElementById('llmBase').value.trim(),
    api_key: document.getElementById('llmKey').value.trim(),
    model: document.getElementById('llmModel').value.trim(),
    timeout: Number(document.getElementById('llmTimeout').value || 120)
  };
}

async function llmTest() {
  try {
    llmSetMsg('正在测试连接…');
    const res = await api('/api/llm/test', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(llmForm())
    });
    llmSetMsg((res.ok ? '✓ ' : '✗ ') + res.message, res.ok ? 'ok' : 'bad');
    await refresh();
  } catch (err) {
    llmSetMsg(err.message || String(err), 'bad');
  }
}

async function llmSave() {
  try {
    llmSetMsg('正在保存…');
    const res = await api('/api/llm', {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(llmForm())
    });
    document.getElementById('llmKey').value = '';
    llmTouched = false;
    llmOpen = true;
    renderLlm(res);
    await llmTest();
  } catch (err) {
    llmSetMsg(err.message || String(err), 'bad');
  }
}

async function llmClear() {
  if (!(await askConfirm('清除大模型配置', '清除本机保存的 API Key？清除后知识汇总与脑图会改用规则抽取。', '确定清除'))) return;
  try {
    await api('/api/llm', { method: 'DELETE' });
    document.getElementById('llmKey').value = '';
    llmTouched = false;
    llmSetMsg('已清除：后续汇总用规则抽取', 'ok');
    await refresh();
  } catch (err) {
    llmSetMsg(err.message || String(err), 'bad');
  }
}

document.addEventListener('click', ev => {
  if (ev.target.closest('#llmToggle')) {
    const body = document.getElementById('llmBody');
    body.hidden = !body.hidden;
    llmOpen = !body.hidden;
    document.getElementById('llmToggle').textContent = body.hidden ? '展开' : '收起';
    return;
  }
  if (ev.target.closest('#llmSave')) { llmSave(); return; }
  if (ev.target.closest('#llmTest')) { llmTest(); return; }
  if (ev.target.closest('#llmClear')) { llmClear(); return; }
});

['llmBase', 'llmModel', 'llmKey', 'llmTimeout'].forEach(id => {
  const el = document.getElementById(id);
  if (el) el.addEventListener('input', () => { llmTouched = true; });
});

function renderStorage(items) {
  const box = document.getElementById('storage');
  if (!items || !items.length) { box.innerHTML = ''; storageSig = ''; return; }
  // 轮询每次重绘会让按钮 ref 失效、点击落空，内容没变就不动
  const sig = JSON.stringify(items.map(p => [p.product, p.conversations, p.messages, p.staged_conversations, p.staged_messages, p.staged])) + (busy ? 'B' : '');
  if (sig === storageSig) return;
  storageSig = sig;
  const rows = items.map(p => {
    const has = p.conversations || p.staged;
    // 采集层（staging）与对话库（out）分开显示：刚采集完还没归一化时，前者有数、后者为 0
    const stg = `采集 ${p.staged_conversations ?? 0} 会话 / ${p.staged_messages ?? 0} 消息`;
    const out = `已归一化 ${p.conversations} 会话 / ${p.messages} 消息`;
    const pending = (p.staged_messages || 0) > p.messages;
    return `<div class="row2">
      <span class="grow"><b>${p.display || p.product}</b> · ${out}${pending ? ' <span class="sub">（' + stg + '，待归一化）</span>' : ''}</span>
      <button class="tiny danger" data-del-product="${p.product}" ${has ? '' : 'disabled'}>删除</button>
    </div>`;
  }).join('');
  box.innerHTML = rows + `
    <div class="row2"><span class="grow">知识汇总与脑图</span>
      <button class="tiny danger" data-del-scope="knowledge">清空汇总</button></div>`;
}

async function doDelete(payload, label) {
  try {
    appendLog(`[删除] ${label}…`);
    const res = await api('/api/delete', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload)
    });
    const parts = [];
    if (res.conversations) parts.push(`会话 ${res.conversations}`);
    if (res.messages) parts.push(`消息 ${res.messages}`);
    parts.push(`文件 ${res.removed_files ?? 0}`);
    appendLog(`[删除] ${label} 完成：${parts.join('，')}`);
    await refresh();
  } catch (err) {
    appendLog(`[失败] 删除 ${label}: ${err.message || err}`);
  }
}

document.addEventListener('click', async (ev) => {
  const fileBtn = ev.target.closest('[data-del-file]');
  if (fileBtn) {
    const path = fileBtn.getAttribute('data-del-file');
    if (await askConfirm('删除产物', `删除产物「${path}」？此操作不可恢复。`)) {
      doDelete({ scope: 'file', target: path }, path);
    }
    return;
  }
  const productBtn = ev.target.closest('[data-del-product]');
  if (productBtn) {
    const product = productBtn.getAttribute('data-del-product');
    if (await askConfirm('删除客户端数据', `删除「${product}」的全部数据？知识汇总与脑图会一并清空，需要重新汇总；此操作不可恢复。`)) {
      doDelete({ scope: 'product', product }, product);
    }
    return;
  }
  const scopeBtn = ev.target.closest('[data-del-scope]');
  if (scopeBtn) {
    const scope = scopeBtn.getAttribute('data-del-scope');
    const text = scope === 'all'
      ? '删除采集、对话、知识汇总、脑图和缓存（保留登录态与模型配置），此操作不可恢复。'
      : '对话记录会保留，之后需要重新「知识汇总」。';
    if (await askConfirm(scope === 'all' ? '全部重置' : '清空知识汇总与脑图', text)) {
      doDelete({ scope }, scope === 'all' ? '全部重置' : '清空汇总');
    }
  }
});

function renderJob(job) {
  if (!job) return;
  currentJob = job.id;
  lastStatus = job.status;
  lastFinished = job.finished_at;
  const name = ACTION_NAMES[job.action] || job.action;
  document.getElementById('jobMeta').textContent =
    `${name} · ${STATUS_NAMES[job.status] || job.status} · ${job.duration}s`;
  if (job.status === 'running') { setStatus('running', '运行中 · ' + name); lock(true); }
  else if (job.status === 'error') { setStatus('bad', '失败'); lock(false); }
  else if (job.status === 'stopped') { setStatus('warn', '已停止'); lock(false); }
  else { setStatus('ok', '完成'); lock(false); }
}

function clearJobView() {
  currentJob = null;
  lastLogCount = -1;
  lastStatus = null;
  lastFinished = null;
  document.getElementById('log').textContent = '等待操作…';
  document.getElementById('jobMeta').textContent = '';
  setStatus('', '空闲');
  lock(false);
}

async function refresh(withDetect = false) {
  try {
    const data = await api('/api/status' + (withDetect ? '?detect=1' : ''));
    serverDown = false;
    renderCounts(data.counts || {});
    renderArtifacts(data.artifacts || []);
    renderStorage(data.storage || []);
    renderKnowledgeFilter(data.storage || []);
    renderLlm(data.llm || {});
    if (data.products) renderClients(data.products);
    // 日志跨任务累积：知识汇总不会覆盖归一化列出的话题列表
    renderLogs(data.logs || []);
    if (data.job) {
      renderJob(data.job);
    } else if (!(data.logs || []).length) {
      // 后端已清空任务（全部重置/清空汇总）
      clearJobView();
    } else {
      currentJob = null;
      document.getElementById('jobMeta').textContent = '';
      setStatus('', '空闲');
      lock(false);
    }
  } catch (err) {
    serverDown = true;
    setStatus('bad', '连接中断');
  }
}

async function runAction(action, params) {
  try {
    lock(true);
    setStatus('running', '提交中 · ' + action);
    appendLog(`[请求] 正在执行 ${action}…`);
    await api('/api/run', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(Object.assign({ action }, params || {}))
    });
    currentJob = null;
    await refresh(action === 'detect');
  } catch (err) {
    setStatus('bad', '失败');
    appendLog(`[失败] ${action}: ${err.message || err}`);
    lock(false);
  }
}

function paramsFor(action) {
  const formats = Array.from(document.querySelectorAll('.fmt:checked')).map(el => el.value);
  const base = {
    product: document.getElementById('product').value,
    mode: document.getElementById('mode').value,
    formats: formats.length ? formats : ['html']
  };
  if (action === 'collect') return { product: base.product, mode: base.mode };
  if (action === 'launch') return { product: base.product };
  if (action === 'knowledge') {
    // 汇总范围：按客户端勾选 + 会话序号范围（如 1,3,5-10）
    const products = Array.from(document.querySelectorAll('.kprod:checked')).map(el => el.value);
    const selection = document.getElementById('kSelect').value.trim();
    const params = {};
    if (products.length) params.products = products;
    if (selection) params.selection = selection;
    return params;
  }
  if (action === 'detect' || action === 'verify' || action === 'export') return {};
  return base;
}

async function stopJob() {
  try {
    const res = await api('/api/stop', { method: 'POST' });
    appendLog(res.ok ? '[停止] 已请求停止，正在收尾（已采集的数据会保留）…' : ('[停止] ' + (res.error || '未能停止')));
    await refresh(false);
  } catch (err) {
    appendLog('[失败] 停止: ' + (err.message || err));
  }
}

document.addEventListener('click', ev => {
  if (ev.target.closest('#btnStop')) { stopJob(); return; }
  const btn = ev.target.closest('[data-action]');
  if (!btn) return;
  const action = btn.dataset.action;
  if (busy) {
    appendLog(`[提示] 已有任务在运行（${currentJob ? '当前任务' : '请稍候'}），请等待完成后再操作。`);
    setStatus('running', '运行中');
    return;
  }
  if (serverDown) {
    appendLog('[错误] 控制台服务未连接：请确认启动窗口仍在运行，或重新双击 start.bat。');
    setStatus('bad', '连接中断');
    return;
  }
  runAction(action, paramsFor(action));
});

refresh(true);
setInterval(() => refresh(false), POLL_MS);
</script>
</body>
</html>
"""


def render_console(title: str, data_root: str) -> str:
    return _TEMPLATE.replace("__TITLE__", html.escape(title)).replace(
        "__DATA_ROOT__", html.escape(data_root)
    )
