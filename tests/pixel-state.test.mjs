import test from 'node:test';
import assert from 'node:assert/strict';
import { normalizeOffice, motionFor, safeUrl, formatTime } from '../templates/pixel-office/state.js';
import { demoOffice } from '../templates/pixel-office/demo-data.js';

const now = Date.parse('2026-12-09T05:00:00Z');
const active = () => ({ id: 'job-1', title: '記事', department: 'research', state: 'working', role: 'worker', assignee: '実行担当A', run_id: 'run-real-1', heartbeat_at: new Date(now - 1000).toISOString() });
const office = jobs => ({ schema_version: 1, mode: 'live', floors: [{ id: 'f1', name: '本人のフロア', jobs }] });
const motion = (job, overrides = {}) => motionFor(job, { now, ...overrides });

test('recent actual execution animates; display pause does not change job state', () => {
  const job = active();
  assert.equal(motion(job).kind, 'work');
  assert.equal(motion(job).animate, true);
  assert.deepEqual(motion(job, { paused: true }), { kind: 'work', label: '作業中', reason: null, animate: false });
  assert.equal(job.state, 'working');
});
test('missing proof, stale/future heartbeat and disconnected input never animate', () => {
  for (const change of [{ run_id: null }, { assignee: null }, { heartbeat_at: null }, { heartbeat_at: 'invalid' }, { heartbeat_at: new Date(now - 120001).toISOString() }, { heartbeat_at: new Date(now + 30001).toISOString() }]) assert.equal(motion({ ...active(), ...change }).animate, false);
  assert.equal(motion(active(), { connected: false }).kind, 'unknown');
  assert.equal(motion({ ...active(), heartbeat_at: null, updated_at: new Date(now).toISOString() }).animate, false);
});
test('queued, stopped, blocked, completed and unknown states remain still', () => {
  for (const state of ['queued', 'ready_next', 'paused', 'stopped', 'blocked', 'decision_required', 'retry_wait', 'outcome_unknown', 'completed', 'made_up_state']) assert.equal(motion({ ...active(), state }).animate, false);
});
test('review activity requires the corresponding independently running role', () => {
  assert.equal(motion({ ...active(), state: 'peer_review' }).animate, false);
  assert.equal(motion({ ...active(), state: 'peer_review', role: 'peer' }).animate, true);
  assert.equal(motion({ ...active(), state: 'supervisor_review', role: 'peer' }).animate, false);
  assert.equal(motion({ ...active(), state: 'supervisor_review', role: 'supervisor' }).animate, true);
});
test('revision is active only when the revision worker has current execution evidence', () => {
  assert.equal(motion({ ...active(), state: 'revision' }).label, '修正中');
  assert.equal(motion({ ...active(), state: 'revision' }).animate, true);
  assert.equal(motion({ ...active(), state: 'revision', run_id: null }).animate, false);
});
test('handoff only moves for eight seconds after a real handoff event', () => {
  const job = { ...active(), state: 'handoff' };
  assert.equal(motion(job).animate, false);
  job.handoff = { id: 'event-1', at: new Date(now - 3000).toISOString(), from_department: 'research', to_department: 'writing' };
  assert.equal(motion(job).kind, 'handoff');
  assert.equal(motion(job).animate, true);
  assert.equal(motionFor(job, { now: now + 6000 }).animate, false);
});
test('one run cannot pretend to be multiple independent employees', () => {
  const normalized = normalizeOffice(office([active(), { ...active(), id: 'job-2', assignee: '担当B', role: 'peer' }]));
  for (const job of normalized.floors[0].jobs) {
    assert.equal(job.activity_conflict, true);
    assert.equal(motion(job).animate, false);
  }
});
test('normalization strips secrets and unsafe artifact links without interpreting HTML', () => {
  const raw = office([{ ...active(), secret: 'DO-NOT-PROJECT', title: '<img src=x onerror=alert(1)>', artifact_url: 'javascript:alert(1)', logs: [{ at: 'bad', actor: 'A', text: '<script>bad()</script>', token: 'DO-NOT-PROJECT' }] }]);
  raw.api_key = 'DO-NOT-PROJECT';
  const output = normalizeOffice(raw);
  assert.equal(JSON.stringify(output).includes('DO-NOT-PROJECT'), false);
  assert.equal(output.floors[0].jobs[0].artifact_url, null);
  assert.equal(output.floors[0].jobs[0].title, raw.floors[0].jobs[0].title);
  assert.equal(output.floors[0].jobs[0].logs[0].at, null);
  for (const url of ['javascript:alert(1)', 'data:text/html,a', 'https://user:password@example.com/', '//example.com/', 'file:///tmp/file']) assert.equal(safeUrl(url), null);
  assert.equal(safeUrl('https://example.com/result'), 'https://example.com/result');
});
test('invalid snapshots and duplicate IDs fail explicitly', () => {
  for (const raw of [null, {}, { schema_version: 2, floors: [] }, { schema_version: 1, floors: 'not-an-array' }, office([active(), active()])]) assert.throws(() => normalizeOffice(raw));
  assert.throws(() => normalizeOffice(office([{ ...active(), id: 'j'.repeat(161) }])));
  const longFloor = office([active()]);
  longFloor.floors[0].id = 'f'.repeat(121);
  assert.throws(() => normalizeOffice(longFloor));
});
test('sample office is visibly modeled as demo and never supplies real artifact URLs', () => {
  const normalized = normalizeOffice(demoOffice);
  assert.equal(normalized.mode, 'demo');
  assert.equal(normalized.floors.length, 3);
  assert.equal(normalized.floors.every(f => f.jobs.every(j => j.run_id.startsWith('demo-') && j.artifact_url === null)), true);
  assert.equal(formatTime(null), '未取得');
  assert.match(formatTime('2026-12-09T05:00:00Z'), /14:00 JST/);
});
