import { ApiError, type ApiErrorShape, type InterviewApi } from './contracts';

const apiPrefix = '/api/v1';
const baseUrl = (import.meta.env.VITE_API_BASE_URL ?? '').replace(/\/$/, '');

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(`${baseUrl}${apiPrefix}${path}`, {
    ...init,
    headers: { 'content-type': 'application/json', ...init?.headers },
  });
  if (!response.ok) {
    let detail: ApiErrorShape;
    try {
      detail = await response.json() as ApiErrorShape;
    } catch {
      detail = { code: 'http_error', message: `服務回應 ${response.status}`, retryable: response.status >= 500, request_id: '', current_revision: null };
    }
    throw new ApiError(detail);
  }
  if (response.status === 204) return undefined as T;
  return response.json() as Promise<T>;
}

const json = (body: unknown): RequestInit => ({ method: 'POST', body: JSON.stringify(body) });
export const realApi: InterviewApi = {
  listSessions: () => request('/sessions'),
  getSession: (id) => request(`/sessions/${encodeURIComponent(id)}`),
  createSession: (input) => request('/sessions', json(input)),
  sendMessage: (id, input) => request(`/sessions/${encodeURIComponent(id)}/messages`, json(input)),
  finishSession: (id, input) => request(`/sessions/${encodeURIComponent(id)}/finish`, json(input)),
  getHandoff: (id) => request(`/sessions/${encodeURIComponent(id)}/handoff`),
  saveReview: (id, input) => request(`/sessions/${encodeURIComponent(id)}/reviews`, json(input)),
  exportHandoff: async (id) => {
    const response = await fetch(`${baseUrl}${apiPrefix}/sessions/${encodeURIComponent(id)}/export`);
    if (!response.ok) throw new ApiError({ code: 'http_error', message: `服務回應 ${response.status}`, retryable: response.status >= 500, request_id: '', current_revision: null });
    return response.blob();
  },
};
