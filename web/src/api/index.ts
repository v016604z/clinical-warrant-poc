import { mockApi } from './mock';
import { realApi } from './real';
import type { InterviewApi } from './contracts';

export type ApiMode = 'mock' | 'real';
const queryMode = new URLSearchParams(window.location.search).get('mode');
export const apiMode: ApiMode = queryMode === 'real' ? 'real' : queryMode === 'mock' ? 'mock' : import.meta.env.VITE_API_MODE === 'real' ? 'real' : 'mock';
export const api: InterviewApi = apiMode === 'real' ? realApi : mockApi;
