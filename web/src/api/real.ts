import { ApiError, type ApiErrorShape, type CreateSessionInput, type FinishInput, type InterviewApi, type MessageInput, type ReviewInput } from './contracts';
import { adaptWireSession, reconcileMessageOperation, serializeReviewText, type WireError, type WireHandoff, type WireOperationIntent, type WireSession } from './wire';

const apiPrefix = '/api/v1';
const baseUrl = (import.meta.env.VITE_API_BASE_URL ?? '').replace(/\/$/, '');
const requestTimeoutMs = 30_000;
const intentStorageKey = 'clinical-warrant.real-intents.v1';
type Intent = WireOperationIntent & { session_id: string };

function readIntents(): Record<string, Intent[]> {
  try { return JSON.parse(sessionStorage.getItem(intentStorageKey) ?? '{}') as Record<string, Intent[]>; }
  catch { return {}; }
}
function storeIntent(intent: Intent) {
  const intents = readIntents();
  const sessionIntents = intents[intent.session_id] ?? [];
  const existing = sessionIntents.find((item) => item.request_id === intent.request_id);
  if (existing && (existing.kind !== intent.kind || JSON.stringify(existing.payload) !== JSON.stringify(intent.payload))) {
    throw new ApiError({ code: 'request_conflict', message: '同一請求編號不可用於不同操作內容。', retryable: false, request_id: intent.request_id, current_revision: null });
  }
  if (existing?.kind === 'message' && intent.kind === 'message') { existing.turn_id ??= intent.turn_id; }
  else sessionIntents.push(intent);
  intents[intent.session_id] = sessionIntents.slice(-8);
  sessionStorage.setItem(intentStorageKey, JSON.stringify(intents));
}
function removeIntent(sessionId: string, requestId: string) {
  const intents = readIntents();
  intents[sessionId] = (intents[sessionId] ?? []).filter((intent) => intent.request_id !== requestId);
  if (intents[sessionId].length === 0) delete intents[sessionId];
  sessionStorage.setItem(intentStorageKey, JSON.stringify(intents));
}
function clearTerminalMessageIntents(sessionId: string) {
  const intents = readIntents();
  intents[sessionId] = (intents[sessionId] ?? []).filter((intent) => intent.kind !== 'message');
  if (intents[sessionId].length === 0) delete intents[sessionId];
  sessionStorage.setItem(intentStorageKey, JSON.stringify(intents));
}
function intentFor(sessionId: string, requestId?: string) {
  if (!requestId) return undefined;
  return (readIntents()[sessionId] ?? []).find((intent) => intent.request_id === requestId);
}
function adaptWithIntent(sessionId: string, wire: WireSession) {
  const session = adaptWireSession(wire);
  if (wire.status === 'finished') clearTerminalMessageIntents(sessionId);
  const intent = intentFor(sessionId, wire.operation?.client_request_id);
  if (!intent || !session.latest_operation) return session;
  session.latest_operation.kind = intent.kind;
  session.latest_operation.retry_payload = intent.payload;
  if (wire.operation && ['failed', 'interrupted'].includes(wire.operation.status)) session.latest_operation.retryable = true;
  if (intent.kind === 'message') {
    const latestUser = [...session.messages].reverse().find((message) => message.role === 'patient' && message.text === intent.payload.text);
    if (latestUser && (!intent.turn_id || intent.turn_id === latestUser.turn_id)) {
      intent.turn_id ??= latestUser.turn_id;
      storeIntent(intent);
      reconcileMessageOperation(session, intent, intent.turn_id);
    }
  }
  if (wire.operation?.status === 'succeeded') removeIntent(sessionId, intent.request_id);
  return session;
}

async function requestResponse<T>(path: string, init?: RequestInit): Promise<{ data: T; status: number }> {
  const controller = new AbortController();
  const timeout = setTimeout(() => controller.abort(), requestTimeoutMs);
  let response: Response;
  try {
    response = await fetch(`${baseUrl}${apiPrefix}${path}`, { ...init, signal: controller.signal,
      headers: { 'content-type': 'application/json', ...init?.headers } });
  } catch (error) {
    const isTimeout = error instanceof DOMException && error.name === 'AbortError';
    const requestId = typeof init?.body === 'string' ? (JSON.parse(init.body) as { client_request_id?: string }).client_request_id ?? '' : '';
    throw new ApiError({ code: isTimeout ? 'request_timeout' : 'network_error',
      message: isTimeout ? '等待服務逾時，請使用相同請求編號重試或重新載入。' : '無法連線至服務，請確認連線後重試。',
      retryable: true, request_id: requestId, current_revision: null });
  } finally { clearTimeout(timeout); }
  if (!response.ok) {
    let detail: ApiErrorShape;
    try {
      const wrapped = await response.json() as WireError;
      const wire = wrapped?.error;
      detail = wire ? adaptWireError(wire) : fallbackError(response.status);
    } catch { detail = fallbackError(response.status); }
    throw new ApiError(detail);
  }
  if (response.status === 204) return { data: undefined as T, status: response.status };
  return { data: await response.json() as T, status: response.status };
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  return (await requestResponse<T>(path, init)).data;
}

function fallbackError(status: number): ApiErrorShape {
  return { code: 'http_error', message: `服務回應 ${status}`, retryable: status >= 500, request_id: '', current_revision: null };
}
function adaptWireError(wire: WireError['error']): ApiErrorShape {
  return { code: wire.code === 'session_not_found' ? 'not_found' : wire.code, message: wire.message,
    retryable: wire.retryable, request_id: wire.request_id ?? '', current_revision: wire.revision };
}
const json = (body: unknown): RequestInit => ({ method: 'POST', body: JSON.stringify(body) });
const sessionPath = (id: string) => `/sessions/${encodeURIComponent(id)}`;
const reasonValues = new Set(['participant_stop', 'completed', 'human_handoff']);

export const realApi: InterviewApi = {
  async listSessions() {
    const sessions = await request<WireSession[]>('/sessions');
    return sessions.map((session) => {
      const adapted = adaptWithIntent(session.session_id, session);
      const { messages: _messages, reviews: _reviews, ...record } = adapted;
      return record;
    });
  },
  async getSession(id) {
    return adaptWithIntent(id, await request<WireSession>(sessionPath(id)));
  },
  async createSession(input: CreateSessionInput) {
    const selfGender = input.participant_gender?.trim();
    if (!selfGender) throw new ApiError({ code: 'validation_error', message: '請填寫本人性別。', retryable: false, request_id: input.client_request_id, current_revision: 0 });
    const session = await request<WireSession>('/sessions', json({ client_request_id: input.client_request_id, expected_revision: 0,
      anonymous_id: input.anonymous_id, self_gender: selfGender }));
    return adaptWireSession(session);
  },
  async sendMessage(id: string, input: MessageInput) {
    storeIntent({ session_id: id, request_id: input.client_request_id, kind: 'message', payload: { text: input.text } });
    const result = await requestResponse<WireSession>(`${sessionPath(id)}/messages`, json({ client_request_id: input.client_request_id,
      expected_revision: input.expected_revision, text: input.text, ...(input.retry ? { retry: true } : {}) }));
    const session = result.status === 202 ? await request<WireSession>(sessionPath(id)) : result.data;
    return adaptWithIntent(id, session);
  },
  async finishSession(id: string, input: FinishInput) {
    if (!reasonValues.has(input.end_reason)) throw new ApiError({ code: 'validation_error', message: '結束原因不符合正式 API 契約。', retryable: false, request_id: input.client_request_id, current_revision: input.expected_revision });
    storeIntent({ session_id: id, request_id: input.client_request_id, kind: 'finish', payload: { end_reason: input.end_reason } });
    const result = await requestResponse<WireSession>(`${sessionPath(id)}/finish`, json({ client_request_id: input.client_request_id,
      expected_revision: input.expected_revision, reason: input.end_reason, ...(input.retry ? { retry: true } : {}) }));
    const session = result.status === 202 ? await request<WireSession>(sessionPath(id)) : result.data;
    return adaptWithIntent(id, session);
  },
  async getHandoff(id) {
    const handoff = await request<WireHandoff>(`${sessionPath(id)}/handoff`);
    const session = adaptWithIntent(id, { ...handoff.session, summary: handoff.summary, reviews: handoff.reviews });
    return session;
  },
  async saveReview(id: string, input: ReviewInput) {
    const text = serializeReviewText(input);
    if (!text) throw new ApiError({ code: 'validation_error', message: '請至少填寫一項人工修訂內容。', retryable: false, request_id: input.client_request_id, current_revision: input.expected_revision });
    await request(`${sessionPath(id)}/reviews`, json({ client_request_id: input.client_request_id,
      expected_revision: input.expected_revision, session_revision: input.session_revision ?? input.expected_revision,
      based_on_summary: input.based_on_summary, text }));
    return adaptWireSession(await request<WireSession>(sessionPath(id)));
  },
  async exportHandoff(id: string) {
    const controller = new AbortController();
    const timeout = setTimeout(() => controller.abort(), requestTimeoutMs);
    try {
      const response = await fetch(`${baseUrl}${apiPrefix}${sessionPath(id)}/export`, { signal: controller.signal });
      if (!response.ok) {
        try {
          const wrapped = await response.json() as WireError;
          const wire = wrapped?.error;
          if (wire) throw new ApiError(adaptWireError(wire));
        } catch (error) { if (error instanceof ApiError) throw error; }
        throw new ApiError(fallbackError(response.status));
      }
      return await response.blob();
    } catch (error) {
      if (error instanceof ApiError) throw error;
      const isTimeout = error instanceof DOMException && error.name === 'AbortError';
      throw new ApiError({ code: isTimeout ? 'request_timeout' : 'network_error',
        message: isTimeout ? '等待服務逾時，請重新載入交接資料。' : '無法連線至服務，請確認連線後重試。',
        retryable: true, request_id: '', current_revision: null });
    } finally { clearTimeout(timeout); }
  },
};
