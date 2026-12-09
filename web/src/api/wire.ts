import type { FormalSourceRef, Message, OperationRecord, ReviewRevision, SessionDetail, SessionRecord, SummarySnapshot } from './contracts';

/** Public Interview v1 DTOs. Kept separate from the UI/mock facade on purpose. */
export interface WireSourceRef { kind: 'dialogue' | 'initial_metadata' | 'reference'; source_id: string; quote: string; version: string | null }
export interface WireMessage { turn_id: string; session_id: string; sequence: number; role: 'user' | 'assistant'; text: string; round_index: number; created_at: string; status: 'completed' | 'received' | 'failed' | 'interrupted' }
export interface WireOperation { client_request_id: string; status: 'processing' | 'succeeded' | 'failed' | 'interrupted'; attempts: number; error?: string | null }
export interface WireSummary { summary_id: string; session_revision: number; claims: Array<{ claim_id: string; section: string; text: string; source_refs: WireSourceRef[] }>; end_reason: string; created_at: string }
export interface WireReview { review_id: string; session_id: string; session_revision: number; based_on_summary: string | null; text: string; created_at: string }
export interface WireFact { fact_id: string; field_key: string; event_id: string | null; status: 'known' | 'not_obtained' | 'unknown' | 'declined' | 'not_applicable' | 'unresolved'; value: unknown; source_refs: WireSourceRef[]; revision: number; reason: string | null; time_text: string | null; time_precision: string | null }
export interface WireSession {
  session_id: string; anonymous_id: string; self_gender: string; revision: number;
  status: 'active' | 'processing' | 'stop_requested' | 'finished'; messages: WireMessage[];
  facts?: WireFact[]; operation?: WireOperation | null; summary_status: 'not_started' | 'processing' | 'succeeded' | 'failed';
  summary?: WireSummary | null; reviews?: WireReview[]; end_reason?: string | null; created_at?: string; updated_at?: string;
  stop_requested?: boolean; summary_error?: string | null;
}
export interface WireHandoff { session: WireSession; summary: WireSummary | null; reviews: WireReview[] }
export interface WireError { error: { code: string; message: string; retryable: boolean; request_id: string | null; revision: number | null } }
export type WireOperationIntent =
  | { kind: 'message'; request_id: string; payload: { text: string }; turn_id?: string }
  | { kind: 'finish'; request_id: string; payload: { end_reason: string } };

export function adaptSourceRef(source: WireSourceRef, metadataValues?: Record<string, string>): FormalSourceRef {
  switch (source.kind) {
    case 'dialogue': return { kind: 'dialogue', turn_id: source.source_id, quote: source.quote };
    case 'initial_metadata': return { kind: 'initial_metadata', field_key: source.source_id, version: source.version, quote: source.quote,
      ...(source.source_id in (metadataValues ?? {}) ? { value: metadataValues![source.source_id] } : {}) };
    case 'reference': return { kind: 'reference', reference_id: source.source_id, version: source.version, quote: source.quote };
  }
}

function adaptMessage(message: WireMessage, operation?: WireOperation | null): Message {
  const state = message.status === 'completed' ? 'succeeded' : message.status === 'received' ? operation?.status ?? 'processing' : message.status;
  return {
    turn_id: message.turn_id, session_id: message.session_id, round_index: message.round_index,
    role: message.role === 'user' ? 'patient' : 'assistant', text: message.text, created_at: message.created_at,
    delivery_status: message.status === 'completed' ? 'delivered' : message.status === 'received' ? 'received' : 'failed',
    operation_status: state,
  };
}

function adaptOperation(operation?: WireOperation | null): OperationRecord | undefined {
  if (!operation) return undefined;
  return { client_request_id: operation.client_request_id, status: operation.status, attempt: operation.attempts, error: operation.error ?? null };
}

function adaptSummary(summary: WireSummary | null | undefined, metadataValues: Record<string, string>): SummarySnapshot | null {
  if (!summary) return null;
  return {
    summary_id: summary.summary_id, session_revision: summary.session_revision,
    finish_reason: summary.end_reason, created_at: summary.created_at, events: [], claims: [], next_steps: [],
    formal_claims: summary.claims.map((claim) => ({ claim_id: claim.claim_id, section: claim.section, text: claim.text, source_refs: claim.source_refs.map((source) => adaptSourceRef(source, metadataValues)) })),
  };
}

function adaptReview(review: WireReview): ReviewRevision {
  return { review_id: review.review_id, based_on_summary: review.based_on_summary,
    session_revision: review.session_revision, revised_summary: null, follow_up_items: [], note: '', text: review.text, created_at: review.created_at };
}

export function adaptWireSession(session: WireSession): SessionDetail {
  const metadataValues = { anonymous_id: session.anonymous_id, self_gender: session.self_gender };
  const failedSummary = session.summary_status === 'failed';
  const summary = adaptSummary(session.summary, metadataValues);
  return {
    session_id: session.session_id, anonymous_id: session.anonymous_id,
    updated_at: session.updated_at ?? session.created_at ?? '',
    status: failedSummary ? 'summary_failed' : session.status, revision: session.revision,
    initial_metadata: {
      anonymous_id: { value: session.anonymous_id, version: null },
      self_gender: { value: session.self_gender, version: null },
    },
    summary, finish_reason: session.end_reason ?? null,
    latest_operation: adaptOperation(session.operation),
    ...(session.facts !== undefined ? { facts: session.facts.map((fact) => ({ fact_id: fact.fact_id, field_key: fact.field_key, event_id: fact.event_id,
      status: fact.status, value: fact.value, source_refs: fact.source_refs.map((source) => adaptSourceRef(source, metadataValues)), revision: fact.revision,
      reason: fact.reason, time_text: fact.time_text, time_precision: fact.time_precision })) } : {}),
    messages: (session.messages ?? []).map((message) => adaptMessage(message, session.stop_requested ? null : session.operation)),
    reviews: (session.reviews ?? []).map(adaptReview),
  };
}

export function adaptWireRecord(session: WireSession): SessionRecord {
  const { messages: _messages, reviews: _reviews, ...record } = adaptWireSession(session);
  return record;
}

export function adaptWireHandoff(value: WireHandoff): SessionDetail {
  return adaptWireSession({ ...value.session, summary: value.summary, reviews: value.reviews });
}

export function reconcileMessageOperation(session: SessionDetail, intent: WireOperationIntent, turnId: string): void {
  if (intent.kind !== 'message' || session.latest_operation?.client_request_id !== intent.request_id) return;
  const message = session.messages.find((item) => item.turn_id === turnId && item.role === 'patient');
  if (!message) return;
  message.client_request_id = intent.request_id;
  message.operation_status = session.latest_operation.status;
}

export function serializeReviewText(input: { revised_summary: string | null; follow_up_items: string[]; note: string }): string {
  const sections = [
    input.revised_summary?.trim() ? `人工修訂摘要\n${input.revised_summary}` : '',
    input.follow_up_items.some((item) => item.trim()) ? `待追問事項\n${input.follow_up_items.filter((item) => item.trim()).join('\n')}` : '',
    input.note.trim() ? `人工註記\n${input.note}` : '',
  ].filter(Boolean);
  return sections.join('\n\n');
}
