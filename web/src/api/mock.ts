import { ApiError, type CreateSessionInput, type FinishInput, type InterviewApi, type MessageInput, type ReviewInput, type SessionDetail, type SessionRecord, type SourceRef } from './contracts';

type Mode = 'normal' | 'empty' | 'failed' | 'interrupted' | 'summary_failed' | 'conflict';
interface MockState { sessions: SessionDetail[]; mode: Mode; requestHashes: Record<string, string>; }
const storageKey = 'clinical-warrant.mock.v1';
const timestamp = () => new Date().toISOString();
const uuid = () => crypto.randomUUID();
const dialogueRef = (turn_id: string, quote: string): SourceRef => ({ kind: 'dialogue', turn_id, quote });

function seed(): MockState {
  const now = timestamp();
  const message: SessionDetail['messages'][number] = {
    turn_id: 'turn-demo-1', session_id: 'session-demo', round_index: 0, role: 'assistant',
    text: '您好，這是介面操作用的虛構範例。請依您的步調開始說明。', created_at: now,
    delivery_status: 'delivered', operation_status: 'succeeded',
  };
  const summary = {
    summary_id: 'summary-demo-1', version: 1, session_revision: 2, finish_reason: '使用者結束', created_at: now,
    events: [{ event_id: 'event-demo-1', label: '範例事件一', time_text: null, time_precision: 'unknown' as const }, { event_id: 'event-demo-2', label: '範例事件二', time_text: null, time_precision: 'unknown' as const }],
    claims: [
      { claim_id: 'claim-known', event_id: 'event-demo-1', kind: 'fact' as const, label: '範例資料', value: '純介面示例', status: 'known' as const, source_refs: [{ kind: 'dialogue' as const, turn_id: 'turn-demo-1', quote: '您好，這是介面操作用的虛構範例。' }] },
      { claim_id: 'claim-not-obtained', event_id: 'event-demo-1', kind: 'missing_information' as const, label: '尚未提供', value: null, status: 'not_obtained' as const, source_refs: [] },
      { claim_id: 'claim-unknown', event_id: 'event-demo-2', kind: 'fact' as const, label: '記不清的範例', value: null, status: 'unknown' as const, source_refs: [{ kind: 'dialogue' as const, turn_id: 'turn-demo-1', quote: '請依您的步調開始說明。', event_id: 'event-demo-2' }] },
      { claim_id: 'claim-declined', event_id: 'event-demo-2', kind: 'fact' as const, label: '拒答範例', value: null, status: 'declined' as const, source_refs: [] },
      { claim_id: 'claim-na', event_id: null, kind: 'other' as const, label: '不適用範例', value: null, status: 'not_applicable' as const, source_refs: [] },
      { claim_id: 'claim-unresolved', event_id: 'event-demo-2', kind: 'contradiction' as const, label: '來源缺漏示例', value: null, status: 'unresolved' as const, source_refs: [{ kind: 'dialogue' as const, turn_id: 'missing-turn', quote: '此來源不存在，介面應明確呈現找不到來源。' }],
      },
    ], next_steps: ['此為介面狀態範例，沒有醫療內容'],
  };
  return { mode: 'normal', requestHashes: {}, sessions: [{
    session_id: 'session-demo', anonymous_id: '示範個案 A', updated_at: now, status: 'active', revision: 1, initial_metadata: { anonymous_id: { value: '示範個案 A', version: 1 } },
    summary: null, finish_reason: null, handoff_count: 0, messages: [message], reviews: [],
  }, { session_id: 'session-review-demo', anonymous_id: '示範個案 B', updated_at: now, status: 'finished', revision: 2, initial_metadata: { anonymous_id: { value: '示範個案 B', version: 1 }, participant_gender: { value: null, version: 1 } },
    summary, finish_reason: '使用者結束', handoff_count: 1, messages: [message], reviews: [] }, { session_id: 'session-summary-failed', anonymous_id: '示範個案 C', updated_at: now, status: 'summary_failed', revision: 2, initial_metadata: { anonymous_id: { value: '示範個案 C', version: 1 } }, summary: null, finish_reason: '使用者結束', handoff_count: 0, messages: [message], reviews: [] } ] };
}
function load(): MockState {
  try {
    const value = localStorage.getItem(storageKey);
    if (value) return JSON.parse(value) as MockState;
  } catch { /* reset corrupt local mock state */ }
  const value = seed(); save(value); return value;
}
function save(state: MockState) { localStorage.setItem(storageKey, JSON.stringify(state)); }
function delay() { return new Promise((resolve) => setTimeout(resolve, 220)); }
function error(code: string, message: string, current_revision: number | null = null, retryable = false): ApiError {
  return new ApiError({ code, message, retryable, request_id: uuid(), current_revision });
}
function hash(input: unknown) { return JSON.stringify(input); }
function checkRevision(session: SessionDetail, revision: number) {
  if (session.revision !== revision) throw error('revision_conflict', '資料已有更新，請重新載入後再保存。', session.revision);
}
function get(state: MockState, id: string) {
  const session = state.sessions.find((item) => item.session_id === id);
  if (!session) throw error('not_found', '找不到這筆訪談。');
  return session;
}
async function operation<T>(state: MockState, requestId: string, input: unknown, work: () => T): Promise<T> {
  const fingerprint = hash(input);
  const prior = state.requestHashes[requestId];
  if (prior && prior !== fingerprint) throw error('request_conflict', '此請求編號已用於不同內容。');
  state.requestHashes[requestId] = fingerprint;
  await delay();
  if (state.mode === 'failed') throw error('model_error', '模擬服務錯誤；可用同一請求編號重試。', null, true);
  if (state.mode === 'interrupted') throw error('interrupted', '模擬程序中斷；可明確重試原操作。', null, true);
  if (state.mode === 'conflict') throw error('revision_conflict', '模擬版本已更新，請重新載入後重試。', 3);
  return work();
}
export const mockApi: InterviewApi & { setMode(mode: Mode): void; reset(): void } = {
  setMode(mode) { const state = load(); state.mode = mode; save(state); },
  reset() { localStorage.removeItem(storageKey); load(); },
  async listSessions(): Promise<SessionRecord[]> {
    await delay(); const state = load(); if (state.mode === 'empty') return [];
    if (state.mode === 'failed') throw error('service_unavailable', '模擬服務暫時無法使用。', null, true);
    return state.sessions.map(({ messages: _messages, reviews: _reviews, ...record }) => state.mode === 'interrupted'
      ? { ...record, status: 'processing' as const, latest_operation: { client_request_id: 'mock-interrupted-request', status: 'interrupted' as const, attempt: 1, retryable: true } }
      : record).sort((a, b) => b.updated_at.localeCompare(a.updated_at));
  },
  async getSession(id) { await delay(); return structuredClone(get(load(), id)); },
  async createSession(input: CreateSessionInput) {
    const state = load();
    return operation(state, input.client_request_id, input, () => {
      const now = timestamp(); const id = uuid();
      const session: SessionDetail = { session_id: id, anonymous_id: input.anonymous_id, updated_at: now, status: 'active', revision: 1, initial_metadata: { anonymous_id: { value: input.anonymous_id, version: 1 }, participant_gender: { value: input.participant_gender ?? null, version: 1 } }, summary: null, finish_reason: null, handoff_count: 0, messages: [], reviews: [] };
      state.sessions.push(session); save(state); return structuredClone(session);
    });
  },
  async sendMessage(id: string, input: MessageInput) {
    const state = load(); const session = get(state, id);
    return operation(state, input.client_request_id, { session_id: id, ...input }, () => {
      checkRevision(session, input.expected_revision);
      const now = timestamp(); const userTurn = uuid(); const round = session.messages.filter((m) => m.role === 'patient').length + 1;
      session.messages.push({ turn_id: userTurn, session_id: id, round_index: round, role: 'patient', text: input.text, created_at: now, delivery_status: 'received', operation_status: 'processing', client_request_id: input.client_request_id });
      session.revision += 1; session.status = 'processing'; session.updated_at = now;
      const operationRecord = { client_request_id: input.client_request_id, status: state.mode === 'interrupted' ? 'interrupted' as const : 'succeeded' as const, attempt: 1, retryable: false };
      session.latest_operation = operationRecord;
      session.messages[session.messages.length - 1]!.delivery_status = 'delivered';
      session.messages[session.messages.length - 1]!.operation_status = 'succeeded';
      session.messages.push({ turn_id: uuid(), session_id: id, round_index: round, role: 'assistant', text: '已收到，感謝補充。此為操作展示回覆。', created_at: timestamp(), delivery_status: 'delivered', operation_status: 'succeeded' });
      session.revision += 1; session.status = 'active'; session.updated_at = timestamp(); save(state); return structuredClone(session);
    });
  },
  async finishSession(id: string, input: FinishInput) {
    const state = load(); const session = get(state, id);
    return operation(state, input.client_request_id, { session_id: id, ...input }, () => {
      checkRevision(session, input.expected_revision); session.status = state.mode === 'summary_failed' ? 'summary_failed' : 'finished'; session.finish_reason = input.end_reason; session.revision += 1; session.updated_at = timestamp(); session.handoff_count = 1;
      const turn = uuid(); const quote = '訪談已結束';
      session.messages.push({ turn_id: turn, session_id: id, round_index: session.messages.length, role: 'assistant', text: quote, created_at: timestamp(), delivery_status: 'delivered', operation_status: 'succeeded' });
      session.summary = state.mode === 'summary_failed' ? null : { summary_id: uuid(), version: 1, session_revision: session.revision, finish_reason: input.end_reason, created_at: timestamp(), events: [], claims: [{ claim_id: uuid(), event_id: null, kind: 'other', label: '結束狀態', value: null, status: 'not_obtained', source_refs: [dialogueRef(turn, quote)] }], next_steps: [] };
      save(state); return structuredClone(session);
    });
  },
  async getHandoff(id) { await delay(); return structuredClone(get(load(), id)); },
  async saveReview(id: string, input: ReviewInput) {
    const state = load(); const session = get(state, id);
    return operation(state, input.client_request_id, { session_id: id, ...input }, () => {
      checkRevision(session, input.expected_revision);
      session.revision += 1; session.updated_at = timestamp();
      session.reviews.push({ review_id: uuid(), revision: session.reviews.length + 1, based_on_summary: input.based_on_summary, session_revision: session.revision, revised_summary: input.revised_summary, follow_up_items: input.follow_up_items, note: input.note, created_at: timestamp() });
      save(state); return structuredClone(session);
    });
  },
  async exportHandoff(id) { await delay(); return new Blob([JSON.stringify(get(load(), id), null, 2)], { type: 'application/json' }); },
};
