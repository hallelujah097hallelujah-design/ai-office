import { normalizeOffice, motionFor, formatTime, safeUrl } from './state.js';
import { demoOffice } from './demo-data.js';

const DEPARTMENTS = [
  { id: 'research', name: 'リサーチ部', mark: '⌕', color: '#547e5a', light: '#dfead2', x: 4, y: 22 },
  { id: 'writing', name: '記事制作部', mark: '▤', color: '#4c7b91', light: '#dce9ed', x: 36, y: 22 },
  { id: 'images', name: '画像制作部', mark: '▧', color: '#97739c', light: '#eee0eb', x: 68, y: 22 },
  { id: 'review', name: 'チェック部', mark: '✓', color: '#9b814c', light: '#eee5cc', x: 4, y: 54 },
  { id: 'publishing', name: '公開部', mark: '▣', color: '#6d799a', light: '#e0e5ef', x: 36, y: 54 },
  { id: 'maintenance', name: '保守部', mark: '✦', color: '#ab7f61', light: '#efdfcd', x: 68, y: 54 },
];
const ROLES = [{ id: 'worker', label: '社員A' }, { id: 'peer', label: '社員B' }, { id: 'supervisor', label: '上司' }];
const THEME_COLORS = { mint: '#dce9d6', blue: '#dce8ee', lavender: '#eaddEC', amber: '#eee3cb' };
const POLL_MS = 5_000;
const REQUEST_TIMEOUT_MS = 8_000;
const $ = id => document.getElementById(id);
const escapeHtml = value => String(value ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const timeValue = value => Number.isFinite(Date.parse(value)) ? Date.parse(value) : 0;
const shortTime = value => value && Number.isFinite(new Date(value).getTime())
  ? new Intl.DateTimeFormat('ja-JP', { timeZone: 'Asia/Tokyo', hour: '2-digit', minute: '2-digit', hour12: false }).format(new Date(value))
  : '未取得';
const clone = value => JSON.parse(JSON.stringify(value));

const requestedMode = new URLSearchParams(location.search).get('mode');
const sourceMode = requestedMode === 'live' ? 'live' : requestedMode === 'demo' ? 'demo' : document.documentElement.dataset.officeMode === 'live' ? 'live' : 'demo';
document.querySelector('.brand').href = `${location.pathname}${location.search}`;
let office = sourceMode === 'demo' ? normalizeOffice(clone(demoOffice)) : { schema_version: 1, mode: 'live', office_name: 'AIオフィス', updated_at: null, floors: [] };
let connected = sourceMode === 'demo';
let lastError = '';
let selectedFloorId = new URLSearchParams(location.hash.slice(1)).get('floor') || '';
let selectedDepartmentId = 'research';
let selectedRoleId = 'worker';
let selectedJobId = null;
let animationPaused = false;
let loading = false;
let pollTimer = null;
let activeController = null;
let liveRequestGeneration = 0;
let previousJobMotion = '';
let sceneSignature = '';
let viewSuspended = document.hidden;
let clockTimer = null;
const floorSelections = new Map();
const auditExpanded = new Map();
const reducedMotion = window.matchMedia('(prefers-reduced-motion: reduce)');

try { animationPaused = localStorage.getItem('ai-office-animation-paused') === 'true'; } catch { /* A view preference is optional. */ }

function currentFloor() { return office.floors.find(f => f.id === selectedFloorId) || office.floors[0] || null; }
function currentDepartment() { return DEPARTMENTS.find(d => d.id === selectedDepartmentId) || DEPARTMENTS[0]; }
function jobMotion(job) { return motionFor(job, { now: Date.now(), mode: sourceMode, paused: animationPaused || reducedMotion.matches || viewSuspended, connected }); }
function floorJobs() { return currentFloor()?.jobs || []; }
function departmentJobs(departmentId) { return floorJobs().filter(job => job.department === departmentId); }
function staffJob(departmentId, roleId) {
  const jobs = departmentJobs(departmentId).filter(job => job.role === roleId);
  return jobs.find(job => ['work', 'review', 'handoff'].includes(jobMotion(job).kind)) || jobs.find(job => jobMotion(job).kind === 'blocked') || jobs[0] || null;
}
function selectedJob() {
  return floorJobs().find(job => job.id === selectedJobId) || staffJob(selectedDepartmentId, selectedRoleId);
}
function compactMotion(motion) {
  if (motion.kind === 'review') return motion.label.includes('上司') ? '上司確認' : '同僚確認';
  if (motion.kind === 'stale') return '更新待ち';
  if (motion.kind === 'unknown') return connected ? '未確認' : '接続待ち';
  if (motion.kind === 'blocked') return motion.label.includes('接続') ? '接続待ち' : motion.label.includes('判断') ? '判断待ち' : '確認待ち';
  if (motion.kind === 'handoff') return '引継ぎ';
  if (motion.kind === 'idle') return motion.label.includes('引継ぎ') ? '引継ぎ待ち' : '待機';
  return motion.label;
}
function motionCounts(floor) {
  const counts = { active: 0, waiting: 0, paused: 0, unknown: 0, done: 0 };
  for (const job of floor?.jobs || []) {
    const motion = jobMotion(job);
    if (['work', 'review', 'handoff'].includes(motion.kind)) counts.active++;
    else if (motion.kind === 'blocked') counts.waiting++;
    else if (motion.kind === 'paused') counts.paused++;
    else if (['unknown', 'stale'].includes(motion.kind)) counts.unknown++;
    else if (motion.kind === 'done') counts.done++;
  }
  return counts;
}
function floorSummary(floor) {
  if (sourceMode === 'live' && !connected) return { text: loading && !office.updated_at ? '読み込み中' : '接続待ち', active: false };
  const counts = motionCounts(floor);
  if (counts.active) return { text: `${counts.active}件進行中${counts.waiting ? `・${counts.waiting}件確認待ち` : ''}`, active: true };
  if (counts.waiting) return { text: `${counts.waiting}件確認待ち`, active: false };
  if (counts.paused) return { text: '作業を一時停止中', active: false };
  if (counts.unknown) return { text: '最新状態を確認中', active: false };
  return { text: floor.jobs.length ? '次の仕事を待っています' : '担当記録はまだありません', active: false };
}
function announce(message) { $('announcement').textContent = message; }
function captureView() {
  const audit = document.querySelector('.audit-disclosure');
  if (audit?.dataset.auditKey) auditExpanded.set(audit.dataset.auditKey, audit.open);
  const active = document.activeElement;
  let selector = active?.id ? `#${CSS.escape(active.id)}` : null;
  if (!selector && active?.classList.contains('employee')) selector = `.employee[data-department="${CSS.escape(active.dataset.department)}"][data-role="${CSS.escape(active.dataset.role)}"]`;
  for (const attribute of ['data-select-department', 'data-select-role', 'data-select-job', 'data-president-job']) {
    if (!selector && active?.hasAttribute(attribute)) selector = `[${attribute}="${CSS.escape(active.getAttribute(attribute))}"]`;
  }
  if (!selector && active?.matches('.audit-disclosure summary')) selector = '.audit-disclosure summary';
  if (!selector && active?.matches('.detail-link')) selector = '.detail-link';
  if (!selector && active?.matches('.audit-disclosure a')) selector = '.audit-disclosure a';
  return { selector, tabsLeft: $('floor-tabs').scrollLeft, tabsTop: $('floor-tabs').scrollTop };
}
function restoreView(view) {
  if (view.selector) document.querySelector(view.selector)?.focus({ preventScroll: true });
  $('floor-tabs').scrollLeft = view.tabsLeft;
  $('floor-tabs').scrollTop = view.tabsTop;
}
function saveSelection() {
  const floor = currentFloor();
  if (floor) floorSelections.set(floor.id, { department: selectedDepartmentId, role: selectedRoleId, job: selectedJobId });
}
function ensureSelection() {
  const floor = currentFloor();
  if (!floor) return;
  selectedFloorId = floor.id;
  const record = selectedJobId ? floor.jobs.find(job => job.id === selectedJobId) : null;
  if (record) {
    selectedDepartmentId = record.department || 'unknown';
    selectedRoleId = record.role || 'unknown';
  } else if (selectedJobId) selectedJobId = null;
}
function chooseFloor(floorId, { restore = true, announceChange = true } = {}) {
  if (!office.floors.some(floor => floor.id === floorId)) return;
  saveSelection();
  selectedFloorId = floorId;
  const saved = restore ? floorSelections.get(floorId) : null;
  const firstJob = currentFloor().jobs.find(job => ['work', 'review', 'handoff'].includes(jobMotion(job).kind)) || currentFloor().jobs[0];
  selectedDepartmentId = saved?.department || firstJob?.department || 'research';
  selectedRoleId = saved?.role || firstJob?.role || 'worker';
  selectedJobId = saved?.job || firstJob?.id || null;
  ensureSelection();
  history.replaceState(null, '', `${location.pathname}${location.search}#floor=${encodeURIComponent(floorId)}`);
  renderAll();
  if (announceChange) announce(`${currentFloor().label} ${currentFloor().name}を表示しました。`);
}
function chooseEmployee(departmentId, roleId) {
  selectedDepartmentId = departmentId;
  selectedRoleId = roleId;
  selectedJobId = staffJob(departmentId, roleId)?.id || null;
  saveSelection();
  renderSelection();
  renderDetail();
  announce(`${currentDepartment().name}の${ROLES.find(role => role.id === roleId)?.label || '担当者'}を選びました。`);
}
function chooseDepartment(departmentId) {
  selectedDepartmentId = departmentId;
  const jobs = departmentJobs(departmentId);
  const job = jobs.find(item => ['work', 'review', 'handoff'].includes(jobMotion(item).kind)) || jobs[0];
  selectedRoleId = job?.role || 'worker';
  selectedJobId = job?.id || null;
  saveSelection();
  renderSelection();
  renderDetail();
  announce(`${currentDepartment().name}を選びました。`);
}
function chooseJob(jobId) {
  const job = floorJobs().find(item => item.id === jobId);
  if (!job) return;
  selectedDepartmentId = job.department || 'research';
  selectedRoleId = job.role || 'worker';
  selectedJobId = job.id;
  saveSelection();
  renderSelection();
  renderDetail();
}

function renderTabs() {
  $('floor-count').textContent = office.floors.length ? `${office.floors.length}フロア` : sourceMode === 'live' && !connected ? '未取得' : '0フロア';
  $('floor-tabs').innerHTML = office.floors.map(floor => {
    const summary = floorSummary(floor);
    const selected = floor.id === selectedFloorId;
    return `<button type="button" class="floor-tab" role="tab" id="floor-tab-${escapeHtml(floor.id)}" data-floor-id="${escapeHtml(floor.id)}" aria-controls="floor-panel" aria-selected="${selected}" tabindex="${selected ? 0 : -1}" style="--floor-color:${THEME_COLORS[floor.theme] || '#e6e7d8'}"><span class="floor-tab-badge">${escapeHtml(floor.label || 'F')}</span><span class="floor-tab-copy"><strong>${escapeHtml(floor.name)}</strong><small data-active="${summary.active}"><span aria-hidden="true"></span>${escapeHtml(summary.text)}</small></span></button>`;
  }).join('');
  $('floor-tabs').setAttribute('aria-orientation', matchMedia('(max-width:760px)').matches ? 'horizontal' : 'vertical');
  $('floor-panel').setAttribute('aria-labelledby', `floor-tab-${selectedFloorId}`);
}
function renderHeading() {
  const floor = currentFloor();
  $('floor-number').textContent = floor?.label || '—';
  $('floor-name').textContent = floor?.name || (loading ? 'オフィスを読み込み中' : connected ? 'フロアはまだありません' : 'オフィスに接続できません');
  $('floor-description').textContent = floor?.description || (sourceMode === 'live' ? '接続したオフィスの状態を、この場所に表示します。' : 'フロアが追加されると、部署と社員が表示されます。');
  const domain = floor?.domain || '';
  const link = safeUrl(domain) || (/^[a-z0-9.-]+\.[a-z]{2,}(?:\/[^\s]*)?$/i.test(domain) ? safeUrl(`https://${domain}`) : null);
  $('site-link').hidden = !link;
  if (link) { $('site-link').href = link; $('site-link').lastElementChild.textContent = new URL(link).host + (new URL(link).pathname === '/' ? '' : new URL(link).pathname); }
  $('last-sync').textContent = office.updated_at ? `最終報告 ${formatTime(office.updated_at)}` : sourceMode === 'live' ? '報告時刻は未取得' : '';
  $('office-name').textContent = office.office_name || 'AIオフィス';
  document.title = floor ? `${floor.name}｜AIオフィス` : 'AIオフィス — フロアビュー';
}
function renderSource() {
  $('mode-stamp').textContent = sourceMode === 'demo' ? '見本' : connected ? '実データ' : '接続待ち';
  $('mode-stamp').dataset.mode = sourceMode;
  $('mode-stamp').title = sourceMode === 'demo' ? '動きの見本・サンプルデータ' : connected ? '接続したオフィスの実行記録' : '実行記録を受信できるまで動きを停止中';
  $('mode-stamp').setAttribute('aria-label', $('mode-stamp').title);
  const badge = $('connection-status');
  badge.dataset.state = sourceMode === 'demo' ? 'demo' : connected ? 'live' : 'error';
  badge.textContent = sourceMode === 'demo' ? '見本を表示中' : connected ? '状態を受信中' : loading ? '接続を確認中' : '接続待ち';
  $('source-banner').dataset.source = sourceMode;
  $('source-banner').innerHTML = sourceMode === 'demo'
    ? '<span class="source-mark" aria-hidden="true">見本</span><p><strong>動きの見本・サンプルデータ</strong><span>キャラクターやフロアを選んで、画面の動きを試せます。</span></p>'
    : '<span class="source-mark" aria-hidden="true">接続</span><p><strong>接続したオフィスの記録</strong><span>最新の実行状態に合わせて、社員の動きを更新します。</span></p>';
  const warning = $('connection-warning');
  warning.hidden = !lastError;
  warning.textContent = lastError;
  $('connection-description').textContent = sourceMode === 'demo'
    ? 'いまは架空の3フロアを使った見本を表示しています。この画面から実際の記事を公開したり、AIの仕事を開始・停止したりすることはありません。'
    : connected ? '接続したオフィスから、5秒間隔で状態を確認しています。画面を閉じる操作やアニメーションの停止は、AIの仕事を停止しません。' : '現在、オフィスの実行状況を受信できていません。確認できるまで社員の動きを停止し、受信済みの記録があればそのまま表示します。';
  $('refresh-button').classList.toggle('is-loading', loading);
  $('refresh-button').disabled = loading;
}
function renderScene() {
  const floor = currentFloor();
  if (!floor) {
    $('department-layer').innerHTML = '';
    $('scene-nameplate').textContent = 'AI OFFICE';
    sceneSignature = '';
    return;
  }
  $('scene-nameplate').innerHTML = `${escapeHtml(floor.label)} ${escapeHtml(floor.name)}<span>${sourceMode === 'demo' ? 'SAMPLE FLOOR' : 'MEDIA OFFICE'}</span>`;
  const signature = JSON.stringify([floor.id, ...DEPARTMENTS.flatMap(department => ROLES.map(role => staffJob(department.id, role.id)?.id || ''))]);
  if (signature === sceneSignature) { updateSceneStates(); renderSelection(); return; }
  sceneSignature = signature;
  $('department-layer').innerHTML = DEPARTMENTS.map(department => {
    const jobs = departmentJobs(department.id);
    const active = jobs.filter(job => ['work', 'review', 'handoff'].includes(jobMotion(job).kind)).length;
    const status = active ? `${active}件進行中` : jobs.some(job => jobMotion(job).kind === 'blocked') ? '確認待ち' : !connected ? '接続待ち' : jobs.length ? '待機・停止中' : '割当待ち';
    return `<section class="department-zone" data-department="${department.id}" data-selected="${selectedDepartmentId === department.id}" aria-label="${department.name}" style="--zone-x:${department.x}%;--zone-y:${department.y}%;--dept-color:${department.color};--dept-light:${department.light}"><button type="button" class="department-title" data-select-department="${department.id}" aria-label="${department.name}の仕事を見る"><strong>${department.name}</strong><span class="department-status" data-active="${Boolean(active)}">${status}</span></button>${ROLES.map(role => {
      const job = staffJob(department.id, role.id);
      const motion = jobMotion(job);
      const selected = selectedDepartmentId === department.id && selectedRoleId === role.id;
      return `<button type="button" class="employee role-${role.id}" data-department="${department.id}" data-role="${role.id}" data-job-id="${escapeHtml(job?.id || '')}" data-motion="${motion.kind}" data-animated="${motion.animate}" data-selected="${selected}" aria-pressed="${selected}" aria-label="${department.name} ${role.label}、${escapeHtml(motion.label)}${job ? `、${escapeHtml(job.title)}` : ''}"><span class="employee-bubble" aria-hidden="true" title="${escapeHtml(motion.label)}">${escapeHtml(compactMotion(motion))}</span><span class="employee-body" aria-hidden="true"><span class="employee-sprite"></span></span><span class="pixel-desk" aria-hidden="true"><span class="pixel-monitor"><span class="pixel-screen"></span></span><span class="pixel-page"></span><span class="pixel-mug"></span></span><span class="employee-label" aria-hidden="true">${role.label}</span></button>`;
    }).join('')}</section>`;
  }).join('');
}
function renderSelection() {
  document.querySelectorAll('.department-zone').forEach(element => element.dataset.selected = String(element.dataset.department === selectedDepartmentId));
  document.querySelectorAll('.employee').forEach(element => {
    const selected = element.dataset.department === selectedDepartmentId && element.dataset.role === selectedRoleId;
    element.dataset.selected = String(selected);
    element.setAttribute('aria-pressed', String(selected));
  });
}
function renderStats() {
  const floor = currentFloor();
  if (sourceMode === 'live' && !connected) { $('floor-stats').innerHTML = '<span>最新の稼働状態は未取得</span>'; return; }
  const counts = motionCounts(floor);
  $('floor-stats').innerHTML = `<span><strong>${counts.active}</strong>進行中</span><span><strong>${counts.waiting}</strong>確認待ち</span><span><strong>${counts.paused}</strong>停止中</span>${counts.unknown ? `<span><strong>${counts.unknown}</strong>状態未確認</span>` : ''}`;
}
function renderDetail() {
  const view = captureView();
  const department = currentDepartment();
  const role = ROLES.find(item => item.id === selectedRoleId) || ROLES[0];
  const job = selectedJob();
  const motion = jobMotion(job);
  previousJobMotion = `${job?.id}:${motion.kind}:${motion.label}:${motion.reason}`;
  $('details-panel').style.setProperty('--dept-color', department.color);
  $('details-panel').style.setProperty('--dept-light', department.light);
  const header = `<div class="detail-topline"><span class="department-emblem" aria-hidden="true">${job && !job.department ? '?' : department.mark}</span><div class="detail-heading-group"><span class="detail-eyebrow">いま、何をしている？</span><h2 id="detail-heading">${job && !job.department ? '部署未確認' : department.name} / ${job && !job.role ? '担当未確認' : role.label}</h2></div></div><div class="role-tabs" aria-label="部署の担当を選択">${ROLES.map(item => `<button class="role-tab" type="button" data-select-role="${item.id}" aria-pressed="${item.id === selectedRoleId}">${item.label}</button>`).join('')}</div>`;
  if (!currentFloor() || !job) {
    $('detail-content').innerHTML = header + `<div class="detail-empty-art" aria-hidden="true" style="--sprite-index:${ROLES.indexOf(role)}"><span></span></div><span class="status-tag" data-kind="${motion.kind}">${escapeHtml(motion.label)}</span><h3 class="detail-task-title">${!connected ? '状態の受信を待っています' : '次の仕事を待っています'}</h3><p class="detail-empty-copy">${!connected ? '受信できるまで、動きの表示を止めています。確認できていない作業を稼働中として表示しません。' : '仕事が割り当てられると、ここに担当中の作業と判断の記録が表示されます。'}</p>`;
    restoreView(view);
    return;
  }
  const taskLogs = [...job.logs].sort((a, b) => timeValue(b.at) - timeValue(a.at)).slice(0, 4);
  const blocker = motion.reason || job.blocked_reason;
  const siblings = departmentJobs(department.id).filter(item => item.id !== job.id);
  const evidenceUrl = safeUrl(job.evidence_ref);
  const details = `<span class="status-tag" data-kind="${motion.kind}">${escapeHtml(motion.label)}</span><h3 class="detail-task-title">${escapeHtml(job.title)}</h3>${blocker ? `<section class="detail-section detail-blocker"><h3>${['paused', 'blocked', 'stale', 'unknown'].includes(motion.kind) ? '止まっている理由' : '確認していること'}</h3><p>${escapeHtml(blocker)}</p></section>` : ''}${job.next_action ? `<section class="detail-section detail-next"><h3>次の作業</h3><p>${escapeHtml(job.next_action)}</p></section>` : '<p class="detail-placeholder">次の作業は、まだ記録されていません。</p>'}<p class="detail-meta">担当：${escapeHtml(job.assignee || '未取得')}<br>最終報告 ${escapeHtml(formatTime(job.updated_at))}</p>${job.artifact_url ? `<a class="detail-link" href="${escapeHtml(job.artifact_url)}" target="_blank" rel="noopener noreferrer"><span aria-hidden="true">↗</span>成果物をひらく</a>` : '<p class="detail-placeholder">成果物リンクは未登録です。</p>'}<section class="detail-section"><h3>判断の記録</h3>${taskLogs.length ? `<ul class="detail-log">${taskLogs.map(log => `<li><p>${escapeHtml(log.text)}</p><small>${escapeHtml(log.actor || '担当未記録')} · ${escapeHtml(formatTime(log.at))}</small></li>`).join('')}</ul>` : '<p class="detail-placeholder">判断の記録はまだありません。</p>'}</section>${siblings.length ? `<section class="detail-jobs"><h3>この部署のほかの仕事</h3>${siblings.map(item => `<button type="button" class="detail-job-button" data-select-job="${escapeHtml(item.id)}" aria-pressed="false">${escapeHtml(item.title)}<span>${escapeHtml(item.assignee || '担当未取得')} · ${escapeHtml(jobMotion(item).label)}</span></button>`).join('')}</section>` : ''}<details class="audit-disclosure"><summary>元の記録を確認</summary><dl><dt>案件</dt><dd>${escapeHtml(job.id)}</dd><dt>実行</dt><dd>${escapeHtml(job.run_id || '未取得')}</dd><dt>稼働報告</dt><dd>${escapeHtml(formatTime(job.heartbeat_at))}</dd>${job.evidence_ref ? `<dt>根拠</dt><dd>${evidenceUrl ? `<a href="${escapeHtml(evidenceUrl)}" target="_blank" rel="noopener noreferrer">根拠の記録をひらく</a>` : escapeHtml(job.evidence_ref)}</dd>` : ''}</dl></details>${sourceMode === 'demo' ? `<div class="demo-controls"><label for="demo-state-select">この社員の動きを試す</label><select id="demo-state-select" aria-label="見本の状態を切り替える"><option value="${escapeHtml(job.state)}">現在：${escapeHtml(motion.label)}</option><option value="working">作業中にする</option><option value="decision_required">判断待ちにする</option><option value="paused">停止中にする</option><option value="done">完了にする</option></select><p>見本の表示だけが変わります。実際の仕事は変更しません。</p></div>` : ''}`;
  $('detail-content').innerHTML = header + details;
  const audit = document.querySelector('.audit-disclosure');
  audit.dataset.auditKey = `${currentFloor().id}/${job.id}`;
  audit.open = auditExpanded.get(audit.dataset.auditKey) === true;
  restoreView(view);
}
function renderActivity() {
  const events = floorJobs().flatMap(job => job.logs.map(log => ({ ...log, job, department: DEPARTMENTS.find(item => item.id === job.department) })));
  events.sort((a, b) => timeValue(b.at) - timeValue(a.at));
  $('activity-list').innerHTML = events.length ? events.slice(0, 5).map(event => `<article class="activity-row"><time class="activity-time">${escapeHtml(shortTime(event.at))}</time><div class="activity-main"><p><strong>${escapeHtml(event.department?.name || '部署未取得')} · ${escapeHtml(event.actor || '担当未取得')}</strong>　${escapeHtml(event.text)}</p><small>${escapeHtml(event.job.title)}</small></div></article>`).join('') : '<p class="empty-state">このフロアの作業記録を受け取ると、ここに表示します。</p>';
}
function decisionJobs() {
  return office.floors.flatMap(floor => floor.jobs.filter(job => ['blocked', 'blocked_access', 'blocked_policy', 'blocked_connection', 'blocked_evidence', 'decision_required', 'needs_approval', 'outcome_unknown', 'failed'].includes(job.state)).map(job => ({ floor, job })));
}
function renderPresident() {
  const decisions = decisionJobs();
  $('decision-count').hidden = !decisions.length || !connected;
  $('decision-count').textContent = String(decisions.length);
  $('president-content').innerHTML = !connected
    ? '<p class="empty-state">最新の確認事項を取得できていません。接続が戻るまで、受信済みの仕事は各フロアで確認できます。</p>'
    : decisions.length ? decisions.map(({ floor, job }) => `<button type="button" class="president-item" data-president-floor="${escapeHtml(floor.id)}" data-president-job="${escapeHtml(job.id)}"><span class="status-tag" data-kind="${jobMotion(job).kind}">${escapeHtml(jobMotion(job).label)}</span><strong>${escapeHtml(job.title)}</strong><small>${escapeHtml(floor.label)} ${escapeHtml(floor.name)} · ${escapeHtml(job.assignee || '担当未取得')}</small></button>`).join('') : '<p class="empty-state">受信した記録の中には、いま本人の判断を待っている仕事はありません。</p>';
}
function applyMotionPreference() {
  document.body.classList.toggle('animations-paused', animationPaused);
  $('animation-setting').checked = !animationPaused;
  $('motion-toggle').setAttribute('aria-pressed', String(animationPaused));
  $('motion-toggle').innerHTML = animationPaused ? '<span aria-hidden="true">▶</span><span>アニメを再生</span>' : '<span aria-hidden="true">Ⅱ</span><span>アニメを止める</span>';
  $('motion-note').textContent = reducedMotion.matches ? '端末設定に合わせて動きを抑制' : animationPaused ? '画面のアニメだけ停止中' : '実行状態に合わせて表示';
  $('reduced-motion-note').hidden = !reducedMotion.matches;
}
function renderAll() {
  const view = captureView();
  ensureSelection();
  renderTabs(); renderHeading(); renderSource(); renderScene(); renderStats(); renderDetail(); renderActivity(); renderPresident(); applyMotionPreference();
  restoreView(view);
}
function updateSceneStates() {
  const jobs = new Map(floorJobs().map(job => [job.id, job]));
  document.querySelectorAll('.employee').forEach(element => {
    const job = jobs.get(element.dataset.jobId) || null;
    const motion = jobMotion(job);
    element.dataset.motion = motion.kind;
    element.dataset.animated = String(motion.animate);
    const bubble = element.querySelector('.employee-bubble');
    bubble.textContent = compactMotion(motion);
    bubble.title = motion.label;
    const department = DEPARTMENTS.find(item => item.id === element.dataset.department);
    const role = ROLES.find(item => item.id === element.dataset.role);
    element.setAttribute('aria-label', `${department?.name || '部署'} ${role?.label || '担当'}、${motion.label}${job ? `、${job.title}` : ''}`);
  });
  document.querySelectorAll('.department-zone').forEach(element => {
    const jobs = departmentJobs(element.dataset.department);
    const active = jobs.filter(job => ['work', 'review', 'handoff'].includes(jobMotion(job).kind)).length;
    const badge = element.querySelector('.department-status');
    badge.dataset.active = String(Boolean(active));
    badge.textContent = active ? `${active}件進行中` : jobs.some(job => jobMotion(job).kind === 'blocked') ? '確認待ち' : !connected ? '接続待ち' : jobs.length ? '待機・停止中' : '割当待ち';
  });
}
function refreshMotionOnly() {
  updateSceneStates();
  renderStats();
  const job = selectedJob();
  const motion = jobMotion(job);
  const next = `${job?.id}:${motion.kind}:${motion.label}:${motion.reason}`;
  if (next !== previousJobMotion) renderDetail();
}
function setAnimationPaused(value) {
  animationPaused = Boolean(value);
  try { localStorage.setItem('ai-office-animation-paused', String(animationPaused)); } catch { /* No persistent preference in restricted browsers. */ }
  applyMotionPreference(); refreshMotionOnly();
  announce(animationPaused ? '画面のアニメーションを止めました。AIの仕事は停止しません。' : '画面のアニメーションを再開しました。');
}
function simulateSelectedState(value) {
  if (sourceMode !== 'demo' || !['working', 'decision_required', 'paused', 'done'].includes(value)) return;
  const job = selectedJob();
  if (!job) return;
  job.state = value;
  job.updated_at = new Date().toISOString();
  job.heartbeat_at = job.updated_at;
  job.blocked_reason = value === 'paused' ? '見本：この社員の仕事を停止した状態です。キャラクターの動きも止まります。' : value === 'decision_required' ? '見本：次に進むための判断を待っている状態です。ほかの社員の仕事はそのまま進みます。' : null;
  job.logs.push({ at: job.updated_at, actor: job.assignee, kind: 'demo', text: `見本の状態を「${jobMotion(job).label}」へ切り替えました。実際の仕事は変更していません。` });
  office.updated_at = job.updated_at;
  renderAll();
  $('demo-state-select')?.focus({ preventScroll: true });
  announce(`見本の${job.assignee}を${jobMotion(job).label}へ切り替えました。`);
}

async function pollLive() {
  if (sourceMode !== 'live' || loading || document.hidden || viewSuspended) return;
  clearTimeout(pollTimer);
  loading = true;
  renderSource();
  const generation = ++liveRequestGeneration;
  const controller = new AbortController();
  activeController = controller;
  const requestTimeout = setTimeout(() => controller.abort(), REQUEST_TIMEOUT_MS);
  try {
    const response = await fetch(new URL('/api/office-state', location.origin), { credentials: 'same-origin', cache: 'no-store', signal: controller.signal, headers: { Accept: 'application/json' } });
    if (!response.ok) throw new Error('状態を受信できませんでした。');
    if (!(response.headers.get('content-type') || '').includes('application/json')) throw new Error('対応する状態データを受信できませんでした。');
    const raw = await response.json();
    if (generation !== liveRequestGeneration) return;
    if (raw?.mode !== 'live') throw new Error('本番の接続から見本データは使用できません。');
    const incoming = normalizeOffice(raw, { now: Date.now() });
    if (incoming.mode !== 'live') throw new Error('オフィスの接続状態を確認してください。');
    office = incoming;
    connected = true;
    lastError = '';
    ensureSelection();
  } catch (error) {
    if (generation !== liveRequestGeneration) return;
    connected = false;
    lastError = office.floors.length ? '最新状態を取得できません。最後に受信した記録を表示し、社員の動きを止めています。接続を再確認しています。' : 'オフィスの状態をまだ受信できません。実行状況が確認できるまで、稼働中として表示しません。';
  } finally {
    clearTimeout(requestTimeout);
    if (activeController === controller) activeController = null;
    if (generation === liveRequestGeneration) {
      loading = false;
      renderAll();
      if (!document.hidden && !viewSuspended) pollTimer = setTimeout(pollLive, POLL_MS);
    }
  }
}

$('floor-tabs').addEventListener('click', event => { const tab = event.target.closest('[data-floor-id]'); if (tab) chooseFloor(tab.dataset.floorId); });
$('floor-tabs').addEventListener('keydown', event => {
  if (!['ArrowDown', 'ArrowUp', 'ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(event.key)) return;
  const tabs = Array.from($('floor-tabs').querySelectorAll('[role=tab]'));
  const index = tabs.indexOf(event.target.closest('[role=tab]'));
  if (index < 0 || !tabs.length) return;
  event.preventDefault();
  const next = event.key === 'Home' ? 0 : event.key === 'End' ? tabs.length - 1 : (index + (['ArrowDown', 'ArrowRight'].includes(event.key) ? 1 : -1) + tabs.length) % tabs.length;
  const id = tabs[next].dataset.floorId;
  chooseFloor(id);
  Array.from($('floor-tabs').querySelectorAll('[role=tab]')).find(tab => tab.dataset.floorId === id)?.focus();
});
$('department-layer').addEventListener('click', event => {
  const employee = event.target.closest('.employee');
  if (employee) { chooseEmployee(employee.dataset.department, employee.dataset.role); return; }
  const department = event.target.closest('[data-select-department]');
  if (department) chooseDepartment(department.dataset.selectDepartment);
});
$('detail-content').addEventListener('click', event => {
  const role = event.target.closest('[data-select-role]');
  if (role) { chooseEmployee(selectedDepartmentId, role.dataset.selectRole); return; }
  const job = event.target.closest('[data-select-job]');
  if (job) chooseJob(job.dataset.selectJob);
});
$('detail-content').addEventListener('change', event => { if (event.target.id === 'demo-state-select') simulateSelectedState(event.target.value); });
$('motion-toggle').addEventListener('click', () => setAnimationPaused(!animationPaused));
$('animation-setting').addEventListener('change', event => setAnimationPaused(!event.target.checked));
$('refresh-button').addEventListener('click', () => {
  if (sourceMode === 'live') { pollLive(); return; }
  office = normalizeOffice(clone(demoOffice));
  renderAll(); announce('見本を初期状態へ戻しました。実際の仕事は変更していません。');
});
$('settings-button').addEventListener('click', () => $('settings-dialog').showModal());
$('president-button').addEventListener('click', () => { renderPresident(); $('president-dialog').showModal(); });
document.querySelectorAll('.close-dialog').forEach(button => button.addEventListener('click', () => button.closest('dialog').close()));
document.querySelectorAll('dialog').forEach(dialog => dialog.addEventListener('click', event => {
  if (event.target !== dialog) return;
  const rect = dialog.getBoundingClientRect();
  if (event.clientX < rect.left || event.clientX > rect.right || event.clientY < rect.top || event.clientY > rect.bottom) dialog.close();
}));
$('president-content').addEventListener('click', event => {
  const item = event.target.closest('[data-president-job]');
  if (!item) return;
  chooseFloor(item.dataset.presidentFloor); chooseJob(item.dataset.presidentJob); $('president-dialog').close();
  $('details-panel').scrollIntoView({ behavior: reducedMotion.matches ? 'auto' : 'smooth', block: 'nearest' });
});
reducedMotion.addEventListener('change', () => { applyMotionPreference(); refreshMotionOnly(); });
window.addEventListener('resize', () => $('floor-tabs').setAttribute('aria-orientation', matchMedia('(max-width:760px)').matches ? 'horizontal' : 'vertical'));
window.addEventListener('offline', () => {
  if (sourceMode !== 'live') return;
  ++liveRequestGeneration;
  clearTimeout(pollTimer);
  activeController?.abort();
  activeController = null;
  loading = false;
  connected = false;
  lastError = '通信が切れています。最後に受信した記録を表示し、社員の動きを止めています。';
  renderSource(); refreshMotionOnly();
  if (!document.hidden && !viewSuspended) pollTimer = setTimeout(pollLive, POLL_MS);
});
window.addEventListener('online', () => { if (sourceMode === 'live') pollLive(); });
function startClock() {
  if (clockTimer !== null) return;
  $('office-clock').textContent = shortTime(new Date().toISOString()) + ' JST';
  clockTimer = setInterval(() => { $('office-clock').textContent = shortTime(new Date().toISOString()) + ' JST'; refreshMotionOnly(); }, 1_000);
}
function suspendView() {
  viewSuspended = true;
  ++liveRequestGeneration;
  clearTimeout(pollTimer);
  activeController?.abort();
  activeController = null;
  loading = false;
  clearInterval(clockTimer);
  clockTimer = null;
  if (sourceMode === 'live') connected = false;
  renderSource();
  refreshMotionOnly();
}
function resumeView() {
  if (document.hidden) return;
  viewSuspended = false;
  startClock();
  if (sourceMode === 'live') { connected = false; renderAll(); pollLive(); }
  else refreshMotionOnly();
}
document.addEventListener('visibilitychange', () => document.hidden ? suspendView() : resumeView());
window.addEventListener('pagehide', suspendView);
window.addEventListener('pageshow', event => { if (event.persisted) resumeView(); });

const sprite = new Image();
sprite.addEventListener('load', () => { if (sprite.naturalWidth && sprite.naturalHeight) document.documentElement.style.setProperty('--sprite-cell-aspect', String(sprite.naturalWidth / 3 / sprite.naturalHeight)); });
sprite.src = './assets/employee-sprite.webp';
if (!document.hidden) startClock();
if (office.floors.length) chooseFloor(currentFloor().id, { restore: false, announceChange: false }); else renderAll();
if (sourceMode === 'live') pollLive();
