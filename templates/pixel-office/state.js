/** Shared read-only presentation contract. No API credentials or task mutations belong here. */
export const HEARTBEAT_TTL_MS = 120_000;
export const HANDOFF_MOTION_MS = 8_000;
export const DEPARTMENT_IDS = Object.freeze(['research', 'writing', 'images', 'review', 'publishing', 'maintenance']);
export const ROLE_IDS = Object.freeze(['worker', 'peer', 'supervisor']);

const text = (value, limit = 400) => typeof value === 'string' ? value.slice(0, limit) : '';
const record = value => value !== null && typeof value === 'object' && !Array.isArray(value);
const validId = (value, limit) => typeof value === 'string' && value.trim().length > 0 && value.length <= limit;
const stamp = value => {
  if (typeof value !== 'string' || !/^\d{4}-\d{2}-\d{2}T.*(?:Z|[+-]\d{2}:\d{2})$/.test(value)) return null;
  const time = Date.parse(value);
  return Number.isFinite(time) ? new Date(time).toISOString() : null;
};

export function safeUrl(value) {
  if (typeof value !== 'string' || value.length > 2048) return null;
  try {
    const url = new URL(value);
    return ['https:', 'http:'].includes(url.protocol) && !url.username && !url.password ? url.href : null;
  } catch { return null; }
}

/** Accept only the small UI projection, never copy raw secrets or arbitrary task payloads. */
export function normalizeOffice(raw, { now = Date.now() } = {}) {
  if (!record(raw) || raw.schema_version !== 1 || !Array.isArray(raw.floors)) throw new Error('対応するオフィスデータを取得できませんでした。');
  if (raw.floors.length > 100) throw new Error('フロア数が表示上限を超えています。');
  const floorIds = new Set();
  const runJobs = new Map();
  let jobCount = 0;
  const floors = raw.floors.map(floor => {
    if (!record(floor) || !validId(floor.id, 120) || floorIds.has(floor.id) || !Array.isArray(floor.jobs)) throw new Error('フロアの識別情報を確認してください。');
    floorIds.add(floor.id);
    const jobIds = new Set();
    const jobs = floor.jobs.map(job => {
      if (++jobCount > 2000) throw new Error('案件数が表示上限を超えています。');
      if (!record(job) || !validId(job.id, 160) || jobIds.has(job.id)) throw new Error('案件の識別情報を確認してください。');
      jobIds.add(job.id);
      const logs = Array.isArray(job.logs) ? job.logs.slice(-120).filter(record).map(log => ({
        at: stamp(log.at), actor: text(log.actor, 80), text: text(log.text, 1600), kind: text(log.kind, 40),
      })) : [];
      const normalized = {
        id: text(job.id, 160), title: text(job.title, 300) || '名称未取得',
        department: DEPARTMENT_IDS.includes(job.department) ? job.department : null,
        state: text(job.state, 60) || 'unknown',
        assignee: text(job.assignee, 100) || null,
        role: ROLE_IDS.includes(job.role) ? job.role : null,
        run_id: text(job.run_id, 200) || null,
        started_at: stamp(job.started_at), heartbeat_at: stamp(job.heartbeat_at), updated_at: stamp(job.updated_at),
        next_action: text(job.next_action, 1000) || null, blocked_reason: text(job.blocked_reason, 1000) || null,
        evidence_ref: text(job.evidence_ref, 1000) || null, artifact_url: safeUrl(job.artifact_url), logs,
        handoff: record(job.handoff) ? {
          id: text(job.handoff.id, 160) || null, at: stamp(job.handoff.at),
          from_department: DEPARTMENT_IDS.includes(job.handoff.from_department) ? job.handoff.from_department : null,
          to_department: DEPARTMENT_IDS.includes(job.handoff.to_department) ? job.handoff.to_department : null,
        } : null,
        activity_conflict: false,
      };
      if (normalized.run_id && ['working', 'running', 'revision', 'peer_review', 'supervisor_review', 'reviewing', 'handoff'].includes(normalized.state)) {
        const shared = runJobs.get(normalized.run_id) || [];
        shared.push(normalized);
        runJobs.set(normalized.run_id, shared);
      }
      return normalized;
    });
    return {
      id: text(floor.id, 120), label: text(floor.label, 30), name: text(floor.name, 150) || '名称未取得',
      domain: text(floor.domain, 200), description: text(floor.description, 600), theme: text(floor.theme, 40), jobs,
    };
  });
  // One run must not masquerade as multiple independent colleagues.
  for (const group of runJobs.values()) if (group.length > 1) for (const job of group) job.activity_conflict = true;
  return {
    schema_version: 1, mode: raw.mode === 'demo' ? 'demo' : 'live',
    office_name: text(raw.office_name, 150) || 'AIオフィス', updated_at: stamp(raw.updated_at), floors,
  };
}

/** Motion is evidence of activity, not evidence manufactured by an animation timer. */
export function motionFor(job, { now = Date.now(), mode = 'live', paused = false, connected = true } = {}) {
  const result = (kind, label, reason = null, moving = false) => ({ kind, label, reason, animate: Boolean(moving && !paused) });
  if (!connected) return result('unknown', '接続待ち', '実行状況を受信できないため、動きの表示を止めています。');
  if (!job) return result('idle', '待機', '担当中の案件はありません。');
  const state = job.state;
  if (['queued', 'pending', 'idle', 'ready', 'ready_next'].includes(state)) return result('idle', state === 'ready_next' ? '引継ぎ待ち' : '順番待ち');
  if (['done', 'completed', 'published'].includes(state)) return result('done', '完了');
  if (['paused', 'stopped', 'cancelled'].includes(state)) return result('paused', state === 'cancelled' ? '中止' : '停止中', job.blocked_reason);
  const blockedLabels = {
    blocked: '確認待ち', blocked_access: '接続設定待ち', blocked_connection: '接続設定待ち', blocked_evidence: '根拠確認待ち', blocked_policy: 'ルール確認待ち', decision_required: '判断待ち', needs_approval: '承認待ち',
    retry_wait: '再試行待ち', outcome_unknown: '結果確認待ち', failed: '要対応',
  };
  if (blockedLabels[state]) return result('blocked', blockedLabels[state], job.blocked_reason);
  if (!['working', 'running', 'revision', 'peer_review', 'supervisor_review', 'reviewing', 'handoff'].includes(state)) return result('unknown', '状態未確認');
  if (!ROLE_IDS.includes(job.role) || !job.assignee) return result('unknown', '担当未確認', '実際の担当と役割が必要です。');
  if (job.activity_conflict) return result('unknown', '実行の重複', '同じ実行IDが複数の社員に割り当てられています。');
  if ((state === 'peer_review' && job.role !== 'peer') || (state === 'supervisor_review' && job.role !== 'supervisor') || (state === 'reviewing' && !['peer', 'supervisor'].includes(job.role))) return result('unknown', '確認担当未確認');
  if (mode !== 'demo') {
    if (!job.run_id) return result('unknown', '実行未確認', '実行元のrun_idがありません。');
    const heartbeat = job.heartbeat_at ? Date.parse(job.heartbeat_at) : NaN;
    if (!Number.isFinite(heartbeat)) return result('unknown', '稼働未確認', '実行元のheartbeatをまだ受信していません。');
    const age = now - heartbeat;
    if (age < -30_000) return result('unknown', '時刻を確認', '実行元の時刻が現在時刻より大きく進んでいます。');
    if (age > HEARTBEAT_TTL_MS) return result('stale', '更新が途切れています', '最後のheartbeatから120秒以上経過しました。');
  }
  if (state === 'handoff') {
    const event = job.handoff;
    const elapsed = event?.at ? now - Date.parse(event.at) : NaN;
    if (!event?.id || !event.from_department || !event.to_department || !Number.isFinite(elapsed)) return result('idle', '引継ぎ待ち', '実際の引継ぎイベントを待っています。');
    if (elapsed < 0) return result('unknown', '引継ぎ時刻を確認');
    return elapsed < HANDOFF_MOTION_MS ? result('handoff', '引継ぎ中', null, true) : result('idle', '引継ぎ済み');
  }
  if (['peer_review', 'supervisor_review', 'reviewing'].includes(state)) return result('review', job.role === 'supervisor' ? '上司が確認中' : '同僚が確認中', null, true);
  return result('work', state === 'revision' ? '修正中' : '作業中', null, true);
}

export function formatTime(value) {
  const date = value ? new Date(value) : null;
  if (!date || !Number.isFinite(date.getTime())) return '未取得';
  return new Intl.DateTimeFormat('ja-JP', { timeZone: 'Asia/Tokyo', month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit', hour12: false }).format(date) + ' JST';
}
