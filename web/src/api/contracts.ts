export type FactStatus = 'known' | 'not_obtained' | 'unknown' | 'declined' | 'not_applicable' | 'unresolved';
export type ClaimKind = 'need' | 'fact' | 'education' | 'missing_information' | 'contradiction' | 'follow_up' | 'limitation' | 'other';
export type SourceRef =
  | { kind: 'dialogue'; turn_id: string; quote: string; event_id?: string }
  | { kind: 'initial_metadata'; field_key: string; version: string | null; quote: string; value?: string | null }
  | { kind: 'education'; reference_id: string; title: string; version: string; url: string; passage: string }
  | { kind: 'reference'; reference_id: string; version: string | null; quote: string };
export type FormalSourceRef = Exclude<SourceRef, { kind: 'education' }>;
export type OperationStatus = 'processing' | 'succeeded' | 'failed' | 'interrupted';
export interface OperationRecord { client_request_id: string; expected_revision?: number; status: OperationStatus; attempt: number; retryable?: boolean; stop_requested?: boolean; stop_request_id?: string; error?: string | null; kind?: 'message' | 'finish'; retry_payload?: { text: string } | { end_reason: string }; }
export interface Message {
  turn_id: string; session_id: string; round_index: number; role: 'patient' | 'assistant'; text: string; created_at: string;
  delivery_status: 'received' | 'delivered' | 'failed'; operation_status: OperationStatus; client_request_id?: string;
}
export interface Claim {
  claim_id: string; event_id: string | null; kind: ClaimKind; label: string; value: string | null; status: FactStatus; source_refs: SourceRef[];
}
export interface EventMetadata { event_id: string; label: string; time_text: string | null; time_precision: 'month' | 'day' | 'relative' | 'unknown'; }
export interface SummarySnapshot {
  summary_id: string; version?: number; session_revision: number; finish_reason: string; created_at: string;
  events: EventMetadata[]; claims: Claim[]; next_steps: string[];
  /** Contract-native summary claims. They have no inferred status or event grouping. */
  formal_claims?: Array<{ claim_id: string; section: string; text: string; source_refs: FormalSourceRef[] }>;
}
export interface ReviewRevision {
  review_id: string; revision?: number; based_on_summary: string | null; session_revision: number;
  revised_summary: string | null; follow_up_items: string[]; note: string; created_at: string;
  /** Full unparsed text returned by the formal API. */
  text?: string;
}
export type SessionStatus = 'active' | 'processing' | 'stop_requested' | 'finished' | 'summary_failed';
export interface SessionRecord {
  session_id: string; anonymous_id: string; updated_at: string; status: SessionStatus; revision: number;
  initial_metadata: Record<string, { value: string | null; version: number | string | null }>;
  summary: SummarySnapshot | null; finish_reason: string | null; handoff_count?: number; latest_operation?: OperationRecord;
  facts?: Array<{ fact_id: string; field_key: string; event_id: string | null; status: FactStatus; value: unknown; source_refs: FormalSourceRef[]; revision: number; reason: string | null; time_text: string | null; time_precision: string | null }>;
}
export interface SessionDetail extends SessionRecord { messages: Message[]; reviews: ReviewRevision[]; }
export interface CreateSessionInput { anonymous_id: string; participant_gender?: string | null; client_request_id: string; }
export interface MessageInput { text: string; client_request_id: string; expected_revision: number; retry?: boolean; }
export interface FinishInput { end_reason: string; client_request_id: string; expected_revision: number; retry?: boolean; }
export interface ReviewInput {
  note: string; revised_summary: string | null; follow_up_items: string[]; based_on_summary: string | null;
  expected_revision: number; session_revision?: number; client_request_id: string;
}
export interface ApiErrorShape {
  code: 'validation_error' | 'revision_conflict' | 'request_conflict' | 'not_found' | 'model_error' | 'summary_failed' | string;
  message: string; retryable: boolean; request_id: string; current_revision: number | null;
}
export class ApiError extends Error {
  constructor(readonly detail: ApiErrorShape) { super(detail.message); this.name = 'ApiError'; }
}
export interface InterviewApi {
  listSessions(): Promise<SessionRecord[]>; getSession(sessionId: string, recoverInterrupted?: boolean): Promise<SessionDetail>;
  createSession(input: CreateSessionInput): Promise<SessionDetail>; sendMessage(sessionId: string, input: MessageInput): Promise<SessionDetail>;
  finishSession(sessionId: string, input: FinishInput): Promise<SessionDetail>; getHandoff(sessionId: string): Promise<SessionDetail>;
  saveReview(sessionId: string, input: ReviewInput): Promise<SessionDetail>; exportHandoff(sessionId: string): Promise<Blob>;
}
export const factStatusLabels: Record<FactStatus, string> = {
  known: '已取得', not_obtained: '尚未取得', unknown: '不知道／不記得', declined: '不願回答', not_applicable: '不適用', unresolved: '待釐清／有矛盾',
};
