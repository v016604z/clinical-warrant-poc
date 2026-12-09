import { expect, test } from '@playwright/test';
import { readFileSync } from 'node:fs';
import { adaptWireHandoff, adaptWireSession, reconcileMessageOperation, serializeReviewText } from '../../src/api/wire';
import type { WireHandoff, WireOperationIntent, WireSession } from '../../src/api/wire';

const fixture = JSON.parse(readFileSync(new URL('./fixtures/formal-session.json', import.meta.url), 'utf8')) as WireSession;

test('formal session DTO adapts six fact states and exact source anchors', () => {
  const session = adaptWireSession(fixture as WireSession);

  expect(session.status).toBe('finished');
  expect(session.messages.map((message) => message.role)).toEqual(['assistant', 'patient']);
  expect(session.facts?.map((fact) => fact.status)).toEqual([
    'known', 'not_obtained', 'unknown', 'declined', 'not_applicable', 'unresolved',
  ]);
  expect(session.facts?.[0].source_refs[0]).toEqual({ kind: 'dialogue', turn_id: 'fixture-turn-2', quote: 'fixture user text' });
  expect(session.summary?.formal_claims?.[0]).toMatchObject({ claim_id: 'fixture-claim', section: 'known_facts', text: 'Fixture summary text.' });
  expect(session.summary?.formal_claims?.[0].source_refs).toEqual([
    { kind: 'initial_metadata', field_key: 'self_gender', quote: '未提供', version: 'initial.v1', value: '未提供' },
    { kind: 'reference', reference_id: 'fixture-ref', quote: 'Fixture source quote.', version: null },
  ]);
  expect(session.summary?.claims).toEqual([]);
  expect(session.reviews[0].text).toBe(fixture.reviews[0].text);
  expect(session.reviews[0].note).toBe('');
});

test('failed summary and stop request stay distinct in adapter', () => {
  const summaryFailed = adaptWireSession({ ...fixture, status: 'finished', summary_status: 'failed', summary: null } as WireSession);
  const stopping = adaptWireSession({ ...fixture, status: 'stop_requested', stop_requested: true,
    operation: { client_request_id: 'finish-id', status: 'processing', attempts: 0 } } as WireSession);

  expect(summaryFailed.status).toBe('summary_failed');
  expect(summaryFailed.summary).toBeNull();
  expect(stopping.status).toBe('stop_requested');
  expect(stopping.messages[1].client_request_id).toBeUndefined();
});

test('matched message intent reflects operation failure while finish intent leaves turns untouched', () => {
  const wire = { ...fixture, operation: { client_request_id: 'message-request', status: 'failed', attempts: 1 } } as WireSession;
  const failedMessageSession = adaptWireSession(wire);
  const messageIntent: WireOperationIntent = { kind: 'message', request_id: 'message-request', payload: { text: 'fixture user text' }, turn_id: 'fixture-turn-2' };
  reconcileMessageOperation(failedMessageSession, messageIntent, 'fixture-turn-2');

  expect(failedMessageSession.messages[1].delivery_status).toBe('delivered');
  expect(failedMessageSession.messages[1].operation_status).toBe('failed');
  expect(failedMessageSession.messages[1].client_request_id).toBe('message-request');

  const finishSession = adaptWireSession({ ...wire, operation: { ...wire.operation!, client_request_id: 'finish-request' } } as WireSession);
  reconcileMessageOperation(finishSession, { kind: 'finish', request_id: 'finish-request', payload: { end_reason: 'participant_stop' } }, 'fixture-turn-2');
  expect(finishSession.messages[1].client_request_id).toBeUndefined();
  expect(finishSession.messages[1].operation_status).toBe('succeeded');
});

test('handoff envelope replaces embedded summary/reviews with envelope values', () => {
  const value: WireHandoff = { session: { ...fixture, summary: null, reviews: [] } as WireSession,
    summary: fixture.summary, reviews: fixture.reviews };
  const adapted = adaptWireHandoff(value);
  expect(adapted.summary?.formal_claims?.[0].claim_id).toBe('fixture-claim');
  expect(adapted.reviews[0].text).toBe(fixture.reviews[0].text);
});

test('review facade fields serialize as labeled full text and omit empty fields', () => {
  expect(serializeReviewText({ revised_summary: 'Edited', follow_up_items: ['Next A', '', 'Next B'], note: 'Note' }))
    .toBe('人工修訂摘要\nEdited\n\n待追問事項\nNext A\nNext B\n\n人工註記\nNote');
  expect(serializeReviewText({ revised_summary: null, follow_up_items: ['  '], note: '' })).toBe('');
});
