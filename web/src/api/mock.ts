import { ApiError, type CreateSessionInput, type FinishInput, type InterviewApi, type MessageInput, type ReviewInput, type SessionDetail, type SessionRecord } from './contracts';

type Mode = 'normal' | 'empty' | 'failed' | 'interrupted' | 'summary_failed' | 'conflict';
interface MockState {
  sessions: SessionDetail[];
  mode: Mode;
  requestHashes: Record<string, string>;
  requestResults: Record<string, SessionDetail>;
  attempts: Record<string, number>;
}
const storageKey = 'clinical-warrant.mock.v1';
const timestamp = () => new Date().toISOString();
const uuid = () => crypto.randomUUID();
function makeMessage(sessionId: string): SessionDetail['messages'][number] {
  return { turn_id: uuid(), session_id: sessionId, round_index: 0, role: 'assistant',
    text: '您好，這是介面操作用的虛構範例。請依您的步調開始說明。', created_at: timestamp(),
    delivery_status: 'delivered', operation_status: 'succeeded' };
}
function seed(): MockState {
  const now = timestamp();
  const reviewTurnId = 'turn-review-demo-1';
  const summary: NonNullable<SessionDetail['summary']> = {
    summary_id: 'summary-demo-1', version: 1, session_revision: 2, finish_reason: '使用者結束', created_at: now,
    events: [{ event_id: 'event-demo-1', label: '範例事件一', time_text: null, time_precision: 'unknown' }, { event_id: 'event-demo-2', label: '範例事件二', time_text: null, time_precision: 'unknown' }],
    claims: [
      { claim_id: 'claim-known', event_id: 'event-demo-1', kind: 'fact', label: '範例資料', value: '純介面示例', status: 'known', source_refs: [{ kind: 'dialogue', turn_id: reviewTurnId, quote: '您好，這是介面操作用的虛構範例。' }] },
      { claim_id: 'claim-not-obtained', event_id: 'event-demo-1', kind: 'missing_information', label: '尚未提供', value: null, status: 'not_obtained', source_refs: [] },
      { claim_id: 'claim-unknown', event_id: 'event-demo-2', kind: 'fact', label: '記不清的範例', value: null, status: 'unknown', source_refs: [{ kind: 'dialogue', turn_id: reviewTurnId, quote: '請依您的步調開始說明。', event_id: 'event-demo-2' }] },
      { claim_id: 'claim-declined', event_id: 'event-demo-2', kind: 'fact', label: '拒答範例', value: null, status: 'declined', source_refs: [] },
      { claim_id: 'claim-na', event_id: null, kind: 'other', label: '不適用範例', value: null, status: 'not_applicable', source_refs: [] },
      { claim_id: 'claim-unresolved', event_id: 'event-demo-2', kind: 'contradiction', label: '來源缺漏示例', value: null, status: 'unresolved', source_refs: [{ kind: 'dialogue', turn_id: 'missing-turn', quote: '此來源不存在，介面應明確呈現找不到來源。' }] },
      { claim_id: 'claim-limitation', event_id: null, kind: 'limitation', label: '衛教範圍與限制', value: '此為介面展示，後續由個管師確認。', status: 'known', source_refs: [] },
    ], next_steps: ['此為介面狀態範例，沒有醫療內容'],
  };
  const a = makeMessage('session-demo'); a.turn_id = 'turn-active-demo-1';
  const b = makeMessage('session-review-demo'); b.turn_id = reviewTurnId;
  const c = makeMessage('session-summary-failed'); c.turn_id = 'turn-failed-demo-1';
  return { mode: 'normal', requestHashes: {}, requestResults: {}, attempts: {}, sessions: [
    { session_id: 'session-demo', anonymous_id: '示範個案 A', updated_at: now, status: 'active', revision: 1, initial_metadata: { anonymous_id: { value: '示範個案 A', version: 1 } }, summary: null, finish_reason: null, handoff_count: 0, messages: [a], reviews: [] },
    { session_id: 'session-review-demo', anonymous_id: '示範個案 B', updated_at: now, status: 'finished', revision: 2, initial_metadata: { anonymous_id: { value: '示範個案 B', version: 1 }, participant_gender: { value: null, version: 1 } }, summary, finish_reason: '使用者結束', handoff_count: 1, messages: [b], reviews: [] },
    { session_id: 'session-summary-failed', anonymous_id: '示範個案 C', updated_at: now, status: 'summary_failed', revision: 2, initial_metadata: { anonymous_id: { value: '示範個案 C', version: 1 } }, summary: null, finish_reason: '使用者結束', handoff_count: 0, messages: [c], reviews: [] },
  ] };
}
function load(): MockState {
  try {
    const value = localStorage.getItem(storageKey);
    if (value) {
      const state = JSON.parse(value) as Partial<MockState>;
      return { ...seed(), ...state, requestHashes: state.requestHashes ?? {}, requestResults: state.requestResults ?? {}, attempts: state.attempts ?? {} };
    }
  } catch { /* reset corrupt local mock state */ }
  const value = seed(); save(value); return value;
}
function save(state: MockState) { localStorage.setItem(storageKey, JSON.stringify(state)); }
function delay(ms = 650) { return new Promise((resolve) => setTimeout(resolve, ms)); }
function apiError(code: string, message: string, current_revision: number | null = null, retryable = false): ApiError {
  return new ApiError({ code, message, retryable, request_id: uuid(), current_revision });
}
function fingerprint(input: unknown) { return JSON.stringify(input); }
function checkRevision(session: SessionDetail, revision: number) {
  if (session.revision !== revision) throw apiError('revision_conflict', '訪談內容已有更新，請重新載入。', session.revision);
}
function get(state: MockState, id: string) {
  const session = state.sessions.find((item) => item.session_id === id);
  if (!session) throw apiError('not_found', '找不到這筆訪談。');
  return session;
}
function ensureRequest(state: MockState, requestId: string, payload: unknown): 'new' | 'retry' | 'duplicate' {
  const mark = fingerprint(payload);
  const previous = state.requestHashes[requestId];
  if (previous !== undefined && previous !== mark) throw apiError('request_conflict', '此請求編號已用於不同內容。');
  if (state.requestResults[requestId]) return 'duplicate';
  if (previous !== undefined) return 'retry';
  state.requestHashes[requestId] = mark;
  return 'new';
}
function resultFor(state: MockState, requestId: string, session: SessionDetail) {
  state.requestResults[requestId] = structuredClone(session); save(state); return structuredClone(session);
}
function finalize(session: SessionDetail, state: MockState, requestId: string, endReason: string) {
  session.status = state.mode === 'summary_failed' ? 'summary_failed' : 'finished';
  session.finish_reason = endReason; session.revision += 1; session.updated_at = timestamp(); session.handoff_count = 1;
  if (session.latest_operation?.stop_requested) {
    session.latest_operation.status = 'succeeded'; session.latest_operation.retryable = false;
    if (session.latest_operation.stop_request_id) state.requestResults[session.latest_operation.stop_request_id] = structuredClone(session);
  } else if (session.latest_operation?.kind === 'finish' && session.latest_operation.client_request_id === requestId) {
    session.latest_operation.status = 'succeeded'; session.latest_operation.retryable = false;
  }
  session.summary = state.mode === 'summary_failed' ? null : {
    summary_id: uuid(), version: 1, session_revision: session.revision, finish_reason: endReason, created_at: timestamp(), events: [],
    claims: [], next_steps: ['???????????????'],
  };
  if (session.latest_operation) state.requestResults[session.latest_operation.client_request_id] = structuredClone(session);
  state.requestResults[requestId] = structuredClone(session);
  save(state);
}
function completeMessage(sessionId: string, requestId: string) {
  setTimeout(() => {
    const state = load(); const session = state.sessions.find((item) => item.session_id === sessionId);
    if (!session || session.latest_operation?.client_request_id !== requestId || session.latest_operation.status !== 'processing') return;
    const operation = session.latest_operation;
    const message = session.messages.find((item) => item.client_request_id === requestId);
    if (!message) return;
    if (state.mode === 'failed') {
      operation.status = 'failed'; operation.retryable = true; message.operation_status = 'failed';
      session.status = 'active'; session.updated_at = timestamp(); state.requestResults[requestId] = undefined as unknown as SessionDetail; save(state); return;
    }
    if (state.mode === 'interrupted') {
      operation.status = 'interrupted'; operation.retryable = true; message.operation_status = 'interrupted';
      session.status = 'active'; session.updated_at = timestamp(); save(state); return;
    }
    operation.status = 'succeeded'; operation.retryable = false; message.delivery_status = 'delivered'; message.operation_status = 'succeeded';
    if (operation.stop_requested) {
      finalize(session, state, requestId, session.finish_reason ?? '使用者結束'); return;
    }
    const round = message.round_index;
    session.messages.push({ turn_id: uuid(), session_id: sessionId, round_index: round, role: 'assistant', text: '已收到，感謝補充。此為操作展示回覆。', created_at: timestamp(), delivery_status: 'delivered', operation_status: 'succeeded' });
    session.revision += 1; session.status = 'active'; session.updated_at = timestamp(); state.requestResults[requestId] = structuredClone(session); save(state);
  }, 650);
}
export const mockApi: InterviewApi & { setMode(mode: Mode): void; reset(): void } = {
  setMode(mode) { const state = load(); state.mode = mode; save(state); },
  reset() { localStorage.removeItem(storageKey); load(); },
  async listSessions(): Promise<SessionRecord[]> {
    await delay(80); const state = load(); if (state.mode === 'empty') return [];
    if (state.mode === 'failed') throw apiError('service_unavailable', '模擬服務暫時無法使用。', null, true);
    return state.sessions.map(({ messages: _messages, reviews: _reviews, ...record }) => record).sort((a, b) => b.updated_at.localeCompare(a.updated_at));
  },
  async getSession(id, recoverInterrupted = false) {
    await delay(80); const state = load(); const session = get(state, id);
    if (recoverInterrupted && session.latest_operation?.status === 'processing') {
      const op = session.latest_operation;
      if (op.stop_requested) {
        finalize(session, state, op.client_request_id, session.finish_reason ?? '???????');
      } else {
        op.status = 'interrupted'; op.retryable = true;
        const message = session.messages.find((item) => item.client_request_id === op.client_request_id);
        if (message) message.operation_status = 'interrupted';
        session.status = 'active'; save(state);
      }
    }
    return structuredClone(session);
  },
  async createSession(input: CreateSessionInput) {
    const state = load(); const payload = { anonymous_id: input.anonymous_id, participant_gender: input.participant_gender ?? null };
    const requestState = ensureRequest(state, input.client_request_id, payload);
    if (requestState === 'duplicate') return structuredClone(state.requestResults[input.client_request_id]!);
    if (requestState === 'retry') throw apiError('request_conflict', '建立訪談請求已完成，請從列表開啟原訪談。');
    const now = timestamp(); const sessionId = uuid();
    const session: SessionDetail = { session_id: sessionId, anonymous_id: input.anonymous_id, updated_at: now, status: 'active', revision: 1,
      initial_metadata: { anonymous_id: { value: input.anonymous_id, version: 1 }, participant_gender: { value: input.participant_gender ?? null, version: 1 } },
      summary: null, finish_reason: null, handoff_count: 0,
      messages: [{ turn_id: uuid(), session_id: sessionId, round_index: 0, role: 'assistant', text: '您好，請依您的步調開始說明。這是介面流程展示。', created_at: now, delivery_status: 'delivered', operation_status: 'succeeded' }], reviews: [] };
    state.sessions.push(session); return resultFor(state, input.client_request_id, session);
  },
  async sendMessage(id: string, input: MessageInput) {
    const state = load(); const session = get(state, id); const requestId = input.client_request_id;
    const payload = { session_id: id, text: input.text };
    const requestState = ensureRequest(state, requestId, payload);
    if (requestState === 'duplicate') return structuredClone(state.requestResults[requestId]!);
    if (requestState === 'retry') {
      const op = session.latest_operation;
      if (!op || op.client_request_id !== requestId || !['failed', 'interrupted'].includes(op.status)) throw apiError('operation_processing', '這則訊息仍在處理中。', session.revision, true);
      op.status = 'processing'; op.attempt += 1; op.retryable = false; op.stop_requested = false;
      session.status = 'processing'; session.updated_at = timestamp();
      const message = session.messages.find((item) => item.client_request_id === requestId);
      if (message) message.operation_status = 'processing';
      delete state.requestResults[requestId]; save(state); completeMessage(id, requestId); return structuredClone(session);
    }
    if (state.mode === 'conflict') throw apiError('revision_conflict', '??????????????????', session.revision + 1);
    checkRevision(session, input.expected_revision);
    if (session.status === 'finished' || session.status === 'summary_failed') throw apiError('session_finished', '此訪談已結束。', session.revision);
    if (session.latest_operation?.status === 'processing') throw apiError('operation_processing', '請等待目前訊息完成。', session.revision, true);
    const round = session.messages.filter((item) => item.role === 'patient').length + 1;
    const userMessage = { turn_id: uuid(), session_id: id, round_index: round, role: 'patient' as const, text: input.text, created_at: timestamp(), delivery_status: 'delivered' as const, operation_status: 'processing' as const, client_request_id: requestId };
    session.messages.push(userMessage); session.revision += 1; session.status = 'processing'; session.updated_at = timestamp();
    state.attempts[requestId] = 1;
    session.latest_operation = { client_request_id: requestId, expected_revision: input.expected_revision, status: 'processing', attempt: 1, retryable: false,
      kind: 'message', retry_payload: { text: input.text } };
    save(state); completeMessage(id, requestId); return structuredClone(session);
  },
  async finishSession(id: string, input: FinishInput) {
    const state = load(); const session = get(state, id); const requestId = input.client_request_id;
    const payload = { session_id: id, end_reason: input.end_reason };
    const requestState = ensureRequest(state, requestId, payload);
    if (requestState === 'duplicate') return structuredClone(state.requestResults[requestId]!);
    if (session.latest_operation?.status === 'processing') {
      session.latest_operation.stop_requested = true; session.latest_operation.stop_request_id = requestId; session.finish_reason = input.end_reason; session.updated_at = timestamp();
      state.requestResults[requestId] = structuredClone(session); save(state); return structuredClone(session);
    }
    if (state.mode === 'conflict') throw apiError('revision_conflict', '??????????????????', session.revision + 1);
    checkRevision(session, input.expected_revision);
    session.latest_operation = { client_request_id: requestId, expected_revision: input.expected_revision, status: 'processing', attempt: 1,
      retryable: false, kind: 'finish', retry_payload: { end_reason: input.end_reason } };
    finalize(session, state, requestId, input.end_reason); return structuredClone(session);
  },
  async getHandoff(id) { await delay(80); return structuredClone(get(load(), id)); },
  async saveReview(id: string, input: ReviewInput) {
    const state = load(); const session = get(state, id); const requestId = input.client_request_id;
    const payload = { session_id: id, note: input.note, revised_summary: input.revised_summary, follow_up_items: input.follow_up_items, based_on_summary: input.based_on_summary };
    const requestState = ensureRequest(state, requestId, payload);
    if (requestState === 'duplicate') return structuredClone(state.requestResults[requestId]!);
    if (state.mode === 'conflict') throw apiError('revision_conflict', '??????????????????', session.revision + 1);
    checkRevision(session, input.expected_revision); session.revision += 1; session.updated_at = timestamp();
    session.reviews.push({ review_id: uuid(), revision: session.reviews.length + 1, based_on_summary: input.based_on_summary, session_revision: session.revision, revised_summary: input.revised_summary, follow_up_items: input.follow_up_items, note: input.note, created_at: timestamp() });
    return resultFor(state, requestId, session);
  },
  async exportHandoff(id) { await delay(80); return new Blob([JSON.stringify(get(load(), id), null, 2)], { type: 'application/json' }); },
};
