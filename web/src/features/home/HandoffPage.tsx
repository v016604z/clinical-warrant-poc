import { useEffect, useMemo, useRef, useState } from 'react';
import { useParams } from 'react-router-dom';
import { api } from '../../api';
import { ApiError, factStatusLabels, type Claim, type FormalSourceRef, type ReviewInput, type ReviewRevision, type SessionDetail, type SourceRef } from '../../api/contracts';
import './HandoffPage.css';

const kindLabels: Record<Claim['kind'], string> = {
  need: '主要需求',
  fact: '已知事實',
  education: '已提供衛教',
  limitation: '衛教範圍與限制',
  missing_information: '尚未取得',
  contradiction: '矛盾與待釐清',
  follow_up: '待處理事項',
  other: '其他紀錄',
};

const kindOrder: Claim['kind'][] = ['need', 'fact', 'education', 'limitation', 'missing_information', 'contradiction', 'follow_up', 'other'];

function requestId(): string {
  return typeof crypto !== 'undefined' && 'randomUUID' in crypto ? crypto.randomUUID() : `${Date.now()}-${Math.random().toString(36).slice(2)}`;
}
function isSafeHttpUrl(raw: string): boolean {
  try {
    const parsed = new URL(raw);
    return parsed.protocol === 'http:' || parsed.protocol === 'https:';
  } catch {
    return false;
  }
}
function errorText(error: unknown, fallback: string): string {
  if (!(error instanceof ApiError)) return fallback;
  const messages: Record<string, string> = {
    validation_error: '資料不符合要求，請確認後再試。', revision_conflict: '資料版本已有更新，請重新載入後再操作。',
    request_conflict: '請求內容與先前不同，請重新載入後再操作。', operation_in_progress: '目前有操作正在處理，請稍候。',
    network_error: '無法連線，請檢查服務後再試。', request_timeout: '等待服務逾時，請稍後重試。',
    model_error: '服務未能完成處理，請稍後再試。', model_timeout: '等待服務逾時，請稍後再試。',
    session_not_found: '找不到這筆訪談。', not_found: '找不到這筆訪談。',
  };
  return messages[error.detail.code] ?? fallback;
}

function sourceKey(claimId: string, index: number): string {
  return `${claimId}:${index}`;
}

function FactCard({
  claim,
  messages,
  onLocate,
  activeSource,
  detail,
}: {
  claim: Claim;
  messages: SessionDetail['messages'];
  onLocate: (key: string, turnId: string, quote: string) => void;
  activeSource: string | null;
  detail?: { reason: string | null; time_text: string | null; time_precision: string | null };
}) {
  return <article className="handoff-claim" data-claim-id={claim.claim_id}>
    <div className="handoff-claim-heading">
      <h4>{claim.label}</h4>
      <span className={`handoff-status handoff-status-${claim.status}`}>{factStatusLabels[claim.status]}</span>
    </div>
    <p className="handoff-claim-value">{claim.value ?? '未提供'}</p>
    {detail?.time_text && <p className="handoff-muted">時間紀錄：{detail.time_text}{detail.time_precision ? `（${timePrecisionLabels[detail.time_precision] ?? '精度未提供'}）` : ''}</p>}
    {detail?.reason && <p className="handoff-muted">狀態註記：{detail.reason}</p>}
    {claim.status === 'unresolved' && <p className="handoff-inline-note">保留待釐清狀態；請依來源核對，不自動選定其中一種說法。</p>}
    {claim.source_refs.length > 0 ? <ul className="handoff-sources" aria-label={`${claim.label}的來源`}>
      {claim.source_refs.map((source, index) => <SourceItem key={`${source.kind}-${index}`} source={source} claim={claim} index={index} messages={messages} onLocate={onLocate} active={activeSource === sourceKey(claim.claim_id, index)} />)}
    </ul> : <p className="handoff-no-source">目前沒有可定位的來源。</p>}
  </article>;
}

function SourceItem({
  source,
  claim,
  index,
  messages,
  onLocate,
  active,
}: {
  source: SourceRef;
  claim: Claim;
  index: number;
  messages: SessionDetail['messages'];
  onLocate: (key: string, turnId: string, quote: string) => void;
  active: boolean;
}) {
  if (source.kind === 'dialogue') {
    const message = messages.find((item) => item.turn_id === source.turn_id);
    const exact = Boolean(message && source.quote.trim() && message.text.includes(source.quote));
    const eventMismatch = Boolean(claim.event_id && source.event_id && claim.event_id !== source.event_id);
    if (!exact || eventMismatch) {
      const reason = !message ? `找不到回合 ${source.turn_id}` : eventMismatch ? '來源事件與主張所屬事件不同' : '原句片段不符合來源回合';
      return <li className="handoff-source-error"><span>無法精確定位：{reason}。</span><span className="handoff-quote">「{source.quote}」</span></li>;
    }
    return <li><button className={`handoff-source-button${active ? ' is-active' : ''}`} type="button" onClick={() => onLocate(sourceKey(claim.claim_id, index), source.turn_id, source.quote)}>
      <span>定位原句</span><code>{source.turn_id}</code><span className="handoff-quote">「{source.quote}」</span>
    </button>{claim.event_id && !source.event_id && <small className="handoff-source-caveat">來源未提供事件標記；僅依回合與原句定位。</small>}{source.event_id && !claim.event_id && <small className="handoff-source-caveat">主張未指定事件；來源自帶標記 {source.event_id}。</small>}</li>;
  }
  if (source.kind === 'initial_metadata') {
    const value = source.value === null ? '未提供' : source.value;
    return <li className="handoff-source-static"><span>初始資料</span><strong>{source.field_key}</strong><span>{value}</span><small>{source.version == null ? '版本未提供' : `版本 ${source.version}`}</small></li>;
  }
  if (source.kind === 'education') {
    const safeUrl = isSafeHttpUrl(source.url);
    return <li className="handoff-source-static">
      <span>衛教來源</span>
      {safeUrl ? <a href={source.url} target="_blank" rel="noopener noreferrer">{source.title}</a> : <strong>{source.title}</strong>}
      <span>版本 {source.version}</span>
      {source.passage && <span className="handoff-quote">「{source.passage}」</span>}
      {source.url && !safeUrl && <small>來源連結格式無效，未提供連結。</small>}
    </li>;
  }
  return <li className="handoff-source-static">
    <span>參考來源</span>
    <strong>{source.reference_id}</strong>
    {source.version !== null && <span>版本 {source.version}</span>}
    <span className="handoff-quote">來源引文：「{source.quote}」</span>
    <small>目前資料未提供來源名稱或連結，無法進一步定位；引文僅照錄。</small>
  </li>;
}

type FormalClaim = NonNullable<NonNullable<SessionDetail['summary']>['formal_claims']>[number];

const sectionLabels: Record<string, string> = {
  basic_data: '基本資料', main_needs: '主要需求', known_facts: '已知事實', education: '衛教資訊',
  information_status: '資訊狀態', handoff: '交接事項', end_reason: '結束原因',
};
const timePrecisionLabels: Record<string, string> = { month: '月份', day: '日期', relative: '相對時間', unknown: '精度未知' };
const endReasonLabels: Record<string, string> = {
  completed: '訪談完成', participant_stop: '個案選擇結束', human_handoff: '轉交人工',
  round_limit: '達到訪談回合上限', technical_failure: '系統無法繼續處理', budget_exhausted: '系統無法繼續處理',
};
function reviewVersionLabel(review: ReviewRevision): string {
  return review.text !== undefined ? `訪談版本 ${review.session_revision}` : `人工版本 ${review.revision ?? '未提供'}`;
}

function FormalSourceItem({ source, sourceKey, session, messages, onLocate, active }: {
  sourceKey: string;
  source: FormalSourceRef; session: SessionDetail; messages: SessionDetail['messages'];
  onLocate: (key: string, turnId: string, quote: string) => void; active: boolean;
}) {
  if (source.kind === 'dialogue') {
    const message = messages.find((item) => item.turn_id === source.turn_id);
    const exact = Boolean(message && source.quote.trim() && message.text.includes(source.quote));
    if (!message || !exact) return <li className="handoff-source-error"><span>無法定位：找不到回合或原句片段不符合該回合。</span><code>{source.turn_id}</code><span className="handoff-quote">「{source.quote}」</span></li>;
    return <li><button className={`handoff-source-button${active ? ' is-active' : ''}`} type="button" onClick={() => onLocate(sourceKey, source.turn_id, source.quote)}>
      <span>定位原句</span><code>{source.turn_id}</code><span className="handoff-quote">「{source.quote}」</span>
    </button></li>;
  }
  const metadataValue = source.kind === 'initial_metadata'
    ? source.field_key === 'anonymous_id' ? session.anonymous_id : source.field_key === 'self_gender' ? session.initial_metadata.self_gender?.value : undefined
    : undefined;
  return <li className="handoff-source-static">
    <span>{source.kind === 'initial_metadata' ? '初始資料來源' : '參考來源'}</span>
    <strong>{source.kind === 'initial_metadata' ? source.field_key : source.reference_id}</strong>
    {source.version !== null && <span>版本 {source.version}</span>}
    {metadataValue !== undefined && <span>目前資料：{metadataValue ?? '未提供'}</span>}
    <span className="handoff-quote">來源引文：「{source.quote}」</span>
    <small>目前資料未提供可核對的來源快照／名稱連結，無法進一步定位；引文僅照錄。</small>
  </li>;
}

function FormalClaimCard({ claim, session, onLocate, activeSource }: {
  claim: FormalClaim; session: SessionDetail; onLocate: (key: string, turnId: string, quote: string) => void; activeSource: string | null;
}) {
  return <article className="handoff-claim" data-claim-id={claim.claim_id}>
    <div className="handoff-claim-heading"><h4>{sectionLabels[claim.section] ?? claim.section}</h4></div>
    <p className="handoff-claim-value">{claim.text || '未提供'}</p>
    {claim.source_refs.length ? <ul className="handoff-sources" aria-label={`${sectionLabels[claim.section] ?? claim.section}的來源`}>
      {claim.source_refs.map((source, index) => {
        const anchor = source.kind === 'dialogue' ? source.turn_id : source.kind === 'initial_metadata' ? source.field_key : source.reference_id;
        const key = `formal:${claim.claim_id}:${source.kind}:${anchor}:${index}`;
        return <FormalSourceItem key={key} sourceKey={key} source={source} session={session} messages={session.messages} onLocate={onLocate} active={activeSource === key} />;
      })}
    </ul> : <p className="handoff-no-source">未提供可定位來源。</p>}
  </article>;
}

function factValueToText(value: unknown): string {
  if (value === null || value === undefined || value === '') return '未提供';
  if (typeof value === 'string' || typeof value === 'number') return String(value);
  if (typeof value === 'boolean') return value ? '是' : '否';
  return JSON.stringify(value);
}

function SessionFacts({ session, onLocate, activeSource }: {
  session: SessionDetail; onLocate: (key: string, turnId: string, quote: string) => void; activeSource: string | null;
}) {
  const facts = session.facts ?? [];
  const buckets = new Map<string | null, typeof facts>();
  for (const fact of facts) buckets.set(fact.event_id, [...(buckets.get(fact.event_id) ?? []), fact]);
  if (!facts.length) return <section className="handoff-section"><div className="handoff-section-heading"><h2>訪談事實</h2></div><p className="handoff-muted">{session.facts === undefined ? '訪談事實資料未提供。' : '目前沒有可呈現的訪談事實資料。'}</p></section>;
  return <section className="handoff-section">
    <div className="handoff-section-heading"><h2>訪談事實</h2><span>{facts.length} 項</span></div>
    {[...buckets.entries()].map(([eventId, items], groupIndex) => <section className="handoff-event" key={eventId ?? 'unassigned-facts'}>
      <header><h3>{eventId === null ? '未指定事件' : `事件資料 ${groupIndex + 1}`}</h3></header>
      <div className="handoff-kind-list">{items.map((fact) => {
        const claim: Claim = { claim_id: fact.fact_id, event_id: fact.event_id, kind: 'fact', label: fact.field_key, value: factValueToText(fact.value), status: fact.status, source_refs: fact.source_refs };
        return <FactCard key={fact.fact_id} claim={claim} messages={session.messages} onLocate={onLocate} activeSource={activeSource} detail={fact} />;
      })}</div>
    </section>)}
  </section>;
}

function HighlightedText({ text, quote }: { text: string; quote?: string }) {
  if (!quote) return <>{text}</>;
  const at = text.indexOf(quote);
  if (at < 0) return <>{text}</>;
  return <>{text.slice(0, at)}<mark>{quote}</mark>{text.slice(at + quote.length)}</>;
}

function HandoffPage() {
  const { sessionId } = useParams<{ sessionId: string }>();
  const [session, setSession] = useState<SessionDetail | null>(null);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [refreshKey, setRefreshKey] = useState(0);
  const [selectedReview, setSelectedReview] = useState<string>('ai');
  const [note, setNote] = useState('');
  const [revisedSummary, setRevisedSummary] = useState('');
  const [followUpText, setFollowUpText] = useState('');
  const [followUpChecks, setFollowUpChecks] = useState<string[]>([]);
  const [saving, setSaving] = useState(false);
  const [pendingReview, setPendingReview] = useState<ReviewInput | null>(null);
  const [saveError, setSaveError] = useState<string | null>(null);
  const [saveConflict, setSaveConflict] = useState(false);
  const [savedMessage, setSavedMessage] = useState<string | null>(null);
  const [activeSource, setActiveSource] = useState<string | null>(null);
  const [activeQuote, setActiveQuote] = useState<string | null>(null);
  const [activeTurnId, setActiveTurnId] = useState<string | null>(null);
  const messageRefs = useRef<Record<string, HTMLElement | null>>({});
  const pendingReviewRef = useRef<ReviewInput | null>(null);
  const savingRef = useRef(false);

  useEffect(() => {
    let current = true;
    setLoading(true);
    setLoadError(null);
    if (!sessionId) {
      setLoadError('找不到訪談識別碼。');
      setLoading(false);
      return () => { current = false; };
    }
    api.getHandoff(sessionId).then((value) => {
      if (!current) return;
      setSession(value);
      setSelectedReview('ai');
      setNote('');
      setRevisedSummary('');
      setFollowUpText('');
      setFollowUpChecks([]);
    }).catch((error: unknown) => {
      if (current) setLoadError(errorText(error, '目前無法載入交接資料。'));
    }).finally(() => { if (current) setLoading(false); });
    return () => { current = false; };
  }, [sessionId, refreshKey]);

  const summary = session?.summary ?? null;
  const selectedRevision = session?.reviews.find((review) => review.review_id === selectedReview) ?? null;
  const displayedClaims = useMemo(() => summary?.claims ?? [], [summary]);

  const showRevision = (review: ReviewRevision | null) => {
    setSelectedReview(review?.review_id ?? 'ai');
    setNote(review?.text ? '' : review?.note ?? '');
    setRevisedSummary(review?.text ? '' : review?.revised_summary ?? '');
    setFollowUpText('');
    setFollowUpChecks(review?.text ? [] : review?.follow_up_items ?? []);
    setSaveError(null);
    setSaveConflict(false);
    setSavedMessage(null);
  };

  const locateSource = (key: string, turnId: string, quote: string) => {
    setActiveSource(key);
    setActiveQuote(quote);
    setActiveTurnId(turnId);
    messageRefs.current[turnId]?.scrollIntoView({ behavior: 'smooth', block: 'center' });
  };

  const reloadAfterConflict = async () => {
    if (!sessionId) return;
    try {
      const latest = await api.getHandoff(sessionId);
      setSession(latest);
      setSaveConflict(false);
      setSaveError(null);
      setSavedMessage('已載入最新資料。原草稿仍保留；請確認內容後再手動另存新版本。');
    } catch (error) {
      setSaveError(`重新載入失敗：${errorText(error, '草稿仍保留。')}`);
    }
  };

  const toggleFollowUp = (item: string) => {
    setFollowUpChecks((current) => current.includes(item) ? current.filter((value) => value !== item) : [...current, item]);
  };

  const save = async (retryPending = false) => {
    if (!session || !sessionId || savingRef.current) return;
    if (pendingReviewRef.current && !retryPending) return;
    setSaving(true);
    savingRef.current = true;
    setSaveError(null);
    setSaveConflict(false);
    setSavedMessage(null);
    let input = retryPending ? pendingReviewRef.current : null;
    if (!input) {
      const followUps = [...new Set([...followUpChecks, ...followUpText.split(/\r?\n/).map((item) => item.trim()).filter(Boolean)])];
      if (!note.trim() && !revisedSummary.trim() && followUps.length === 0) {
        setSaveError('請先加入人工摘要、註記或追蹤事項。');
        setSaving(false);
        savingRef.current = false;
        return;
      }
      input = {
        note: note.trim(), revised_summary: revisedSummary.trim() || null, follow_up_items: followUps,
        based_on_summary: summary?.summary_id ?? null, expected_revision: session.revision,
        session_revision: summary?.session_revision ?? session.revision, client_request_id: requestId(),
      };
      pendingReviewRef.current = input;
      setPendingReview(input);
    }
    try {
      const updated = await api.saveReview(sessionId, input);
      pendingReviewRef.current = null;
      setPendingReview(null);
      setSession(updated);
      const latest = updated.reviews[updated.reviews.length - 1];
      if (latest) showRevision(latest);
      setSavedMessage(summary ? '人工審閱已另存為新版本。' : '無 AI 摘要的人工註記已綁定目前訪談版本。');
    } catch (error) {
      if (error instanceof ApiError && (error.detail.code === 'revision_conflict' || error.detail.code === 'request_conflict')) {
        pendingReviewRef.current = null;
        setPendingReview(null);
        setSaveConflict(true);
        setSaveError('資料版本已有更新。草稿仍保留；請先重新載入並確認內容，再手動重新編輯與儲存。');
      } else {
        if (error instanceof ApiError && !error.detail.retryable) {
          pendingReviewRef.current = null;
          setPendingReview(null);
        }
        setSaveError(errorText(error, '儲存未完成。草稿仍保留，請確認後再試。'));
      }
    } finally {
      savingRef.current = false;
      setSaving(false);
    }
  };

  const exportJson = async () => {
    if (!sessionId) return;
    try {
      const blob = await api.exportHandoff(sessionId);
      const href = URL.createObjectURL(blob);
      const link = document.createElement('a');
      link.href = href;
      link.download = `handoff-${sessionId}.json`;
      document.body.append(link);
      link.click();
      link.remove();
      URL.revokeObjectURL(href);
    } catch (error) {
      setSaveError(`匯出失敗：${errorText(error, '請稍後再試。')}`);
    }
  };

  if (loading) return <section className="handoff-state" aria-live="polite"><span className="handoff-spinner" /><p>正在載入交接資料</p></section>;
  if (loadError || !session) return <section className="handoff-state" role="alert"><h2>無法載入交接資料</h2><p>{loadError ?? '目前找不到這筆訪談。'}</p><button className="handoff-button handoff-button-secondary" type="button" onClick={() => setRefreshKey((value) => value + 1)}>重新載入</button></section>;

  const groups = summary?.events.map((event) => ({ event, claims: displayedClaims.filter((claim) => claim.event_id === event.event_id) })) ?? [];
  const unassigned = displayedClaims.filter((claim) => claim.event_id === null || !summary?.events.some((event) => event.event_id === claim.event_id));
  const noSummary = !summary;
  const renderClaimGroups = (claims: Claim[]) => kindOrder.map((kind) => {
    const matches = claims.filter((claim) => claim.kind === kind);
    if (!matches.length) return null;
    return <section className="handoff-kind-group" key={kind}><h4>{kindLabels[kind]}</h4>{matches.map((claim) => <FactCard key={claim.claim_id} claim={claim} messages={session.messages} onLocate={locateSource} activeSource={activeSource} />)}</section>;
  });

  return <section className="handoff-page" aria-label="交接審閱">
    <header className="handoff-overview">
      <div className="handoff-identity"><span>匿名識別</span><strong>{session.anonymous_id || '未提供'}</strong></div>
      <div className="handoff-meta"><span>訪談狀態</span><strong>{session.status === 'summary_failed' ? '摘要未完成' : session.status === 'finished' ? '已結束' : '進行中'}</strong></div>
      <div className="handoff-meta"><span>結束原因</span><strong>{(() => { const reason = summary?.finish_reason ?? session.finish_reason; return reason ? endReasonLabels[reason] ?? (reason.includes('_') ? '未提供' : reason) : '尚未結束'; })()}</strong></div>
      <button className="handoff-button handoff-button-secondary" type="button" onClick={exportJson}>匯出 JSON</button>
    </header>

    <div className="handoff-switcher" role="group" aria-label="檢視版本">
      <button type="button" disabled={Boolean(pendingReview)} className={selectedReview === 'ai' ? 'is-selected' : ''} aria-pressed={selectedReview === 'ai'} onClick={() => showRevision(null)}>AI 原稿</button>
      {session.reviews.map((review) => <button key={review.review_id} type="button" disabled={Boolean(pendingReview)} className={selectedReview === review.review_id ? 'is-selected' : ''} aria-pressed={selectedReview === review.review_id} onClick={() => showRevision(review)}>{reviewVersionLabel(review)}</button>)}
    </div>

    {noSummary ? <section className="handoff-empty-summary"><span className="handoff-tag">無 AI 摘要</span>{selectedRevision ? <><h2>{reviewVersionLabel(selectedRevision)}</h2>{selectedRevision.text !== undefined ? <p className="handoff-revised-text">{selectedRevision.text || '未提供'}</p> : <>{selectedRevision.revised_summary && <p className="handoff-revised-text">{selectedRevision.revised_summary}</p>}{selectedRevision.note && <p>{selectedRevision.note}</p>}</>}</> : <><h2>仍可查看原始對話並保存人工註記</h2><p>這份註記會綁定目前訪談版本，不會建立或代替 AI 摘要。</p></>}</section> : <>
      {summary && <section className="handoff-section">
        <div className="handoff-section-heading"><h2>{selectedRevision ? `人工審閱 · ${reviewVersionLabel(selectedRevision)}` : summary.formal_claims ? 'AI 摘要' : 'AI 原始摘要'}</h2><span>{selectedRevision ? `${selectedRevision.based_on_summary ? '有對應 AI 摘要' : '未提供 AI 摘要'} · 訪談版本 ${selectedRevision.session_revision}` : summary.formal_claims ? `訪談版本 ${summary.session_revision}` : `摘要版本 ${summary.version ?? '未提供'} · 訪談版本 ${summary.session_revision}`}</span></div>
        {selectedRevision ? <div className="handoff-revised-view"><span className="handoff-tag">{reviewVersionLabel(selectedRevision)}</span>{selectedRevision.text !== undefined ? <><strong>人工審閱全文</strong><p>{selectedRevision.text || '未提供'}</p></> : <>{selectedRevision.revised_summary && <p>{selectedRevision.revised_summary}</p>}{selectedRevision.note && <p className="handoff-review-note"><strong>人工註記</strong>{selectedRevision.note}</p>}{selectedRevision.follow_up_items.length > 0 && <ul className="handoff-next-steps">{selectedRevision.follow_up_items.map((item, index) => <li key={`${index}-${item}`}>{item}</li>)}</ul>}</>}</div> : summary.formal_claims ? summary.formal_claims.length ? <div className="handoff-kind-list">{summary.formal_claims.map((claim) => <FormalClaimCard key={claim.claim_id} claim={claim} session={session} onLocate={locateSource} activeSource={activeSource} />)}</div> : <p className="handoff-muted">未提供摘要內容。</p> : <>
        {groups.map(({ event, claims }) => <section className="handoff-event" key={event.event_id}>
          <header><h3>{event.label}</h3><span>{event.time_text ?? '時間未提供'}{event.time_precision === 'month' ? '（月份）' : event.time_precision === 'day' ? '（日期）' : event.time_precision === 'relative' ? '（相對時間）' : event.time_precision === 'unknown' ? '（精度未知）' : ''}</span></header>
          {claims.length ? <div className="handoff-kind-list">{renderClaimGroups(claims)}</div> : <p className="handoff-muted">此事件沒有列出的主張。</p>}
        </section>)}
        {unassigned.length > 0 && <section className="handoff-unassigned"><h3>未指定事件的資訊</h3><div className="handoff-kind-list">{renderClaimGroups(unassigned)}</div></section>}
        {summary.next_steps.length > 0 && <section className="handoff-kind-group"><h3>待處理事項</h3><ul className="handoff-next-steps">{summary.next_steps.map((step, index) => <li key={`${index}-${step}`}>{step}</li>)}</ul></section>}
        </>}
      </section>}
    </>}

    <SessionFacts session={session} onLocate={locateSource} activeSource={activeSource} />

    <section className="handoff-section handoff-review">
      <div className="handoff-section-heading"><h2>{selectedRevision ? reviewVersionLabel(selectedRevision) : '人工審閱'}</h2><span>{selectedRevision ? `儲存於 ${new Date(selectedRevision.created_at).toLocaleString('zh-TW')}` : '另存新版本，不覆蓋 AI 原稿'}</span></div>
      {noSummary && <span className="handoff-tag">無 AI 摘要的人工註記</span>}
      {pendingReview && <p className="handoff-saved" role="status">儲存結果尚未確認。為避免重複版本，請以原內容重試；編輯欄暫時鎖定。</p>}
      <label className="handoff-field"><span>人工修訂摘要</span><textarea rows={4} value={revisedSummary} disabled={Boolean(pendingReview)} onChange={(event) => setRevisedSummary(event.target.value)} placeholder="需要時，記錄整理後的摘要；留白表示不另寫摘要。" /></label>
      {(summary?.next_steps.length || selectedRevision?.follow_up_items.length) ? <fieldset className="handoff-follow-ups" disabled={Boolean(pendingReview)}><legend>待追蹤事項</legend>{[...new Set([...(summary?.next_steps ?? []), ...(selectedRevision?.follow_up_items ?? [])])].map((item) => <label key={item}><input type="checkbox" checked={followUpChecks.includes(item)} onChange={() => toggleFollowUp(item)} /><span>{item}</span></label>)}</fieldset> : null}
      <label className="handoff-field"><span>新增追蹤事項</span><textarea rows={3} value={followUpText} disabled={Boolean(pendingReview)} onChange={(event) => setFollowUpText(event.target.value)} placeholder="每行一項" /></label>
      <label className="handoff-field"><span>人工註記</span><textarea rows={4} value={note} disabled={Boolean(pendingReview)} onChange={(event) => setNote(event.target.value)} placeholder="記錄審閱註記" /></label>
      {saveError && <div className="handoff-alert" role="alert"><p>{saveError}</p>{pendingReview && <button className="handoff-button handoff-button-primary" type="button" disabled={saving} onClick={() => void save(true)}>使用原請求重試</button>}{saveConflict && <button className="handoff-button handoff-button-secondary" type="button" onClick={reloadAfterConflict}>重新載入最新資料</button>}</div>}
      {savedMessage && <p className="handoff-saved" role="status">{savedMessage}</p>}
      <button className="handoff-button handoff-button-primary" type="button" disabled={saving || Boolean(pendingReview)} onClick={() => void save()}>{saving ? '正在儲存…' : '另存人工版本'}</button>
    </section>

    <section className="handoff-section handoff-transcript">
      <div className="handoff-section-heading"><h2>完整對話</h2><span>{session.messages.length} 則訊息</span></div>
      {session.messages.length ? <ol className="handoff-message-list">{session.messages.map((message) => <li key={message.turn_id} ref={(element) => { messageRefs.current[message.turn_id] = element; }} className={`handoff-message handoff-message-${message.role}${activeTurnId === message.turn_id ? ' is-source-target' : ''}`}>
        <div className="handoff-message-meta"><strong>{message.role === 'patient' ? '個案' : '助理'}</strong><code>{message.turn_id}</code><time dateTime={message.created_at}>{new Date(message.created_at).toLocaleString('zh-TW')}</time></div>
        <p><HighlightedText text={message.text} quote={activeTurnId === message.turn_id ? activeQuote ?? undefined : undefined} /></p>
      </li>)}</ol> : <p className="handoff-muted">目前沒有對話訊息。</p>}
    </section>
  </section>;
}

export default HandoffPage;
