import { useEffect, useMemo, useRef, useState } from 'react';
import { useParams } from 'react-router-dom';
import { api } from '../../api';
import { ApiError, factStatusLabels, type Claim, type ReviewRevision, type SessionDetail, type SourceRef } from '../../api/contracts';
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

function isSafeHttpUrl(raw: string): boolean {
  try {
    const parsed = new URL(raw);
    return parsed.protocol === 'http:' || parsed.protocol === 'https:';
  } catch {
    return false;
  }
}

function requestId(): string {
  return typeof crypto !== 'undefined' && 'randomUUID' in crypto ? crypto.randomUUID() : `${Date.now()}-${Math.random().toString(36).slice(2)}`;
}

function sourceKey(claimId: string, index: number): string {
  return `${claimId}:${index}`;
}

function FactCard({
  claim,
  messages,
  onLocate,
  activeSource,
}: {
  claim: Claim;
  messages: SessionDetail['messages'];
  onLocate: (key: string, turnId: string, quote: string) => void;
  activeSource: string | null;
}) {
  return <article className="handoff-claim" data-claim-id={claim.claim_id}>
    <div className="handoff-claim-heading">
      <h4>{claim.label}</h4>
      <span className={`handoff-status handoff-status-${claim.status}`}>{factStatusLabels[claim.status]}</span>
    </div>
    {claim.value !== null && <p className="handoff-claim-value">{claim.value}</p>}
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
    return <li className="handoff-source-static"><span>初始資料</span><strong>{source.field_key}</strong><span>{value}</span><small>版本 {source.version}</small></li>;
  }
  return <li className="handoff-source-static">
    <span>衛教來源</span>
    {isSafeHttpUrl(source.url) ? <a href={source.url} target="_blank" rel="noopener noreferrer">{source.title}</a> : <strong>{source.title}</strong>}
    <span>版本 {source.version}</span>
    {source.passage && <span className="handoff-quote">「{source.passage}」</span>}
    {source.url && !isSafeHttpUrl(source.url) && <small>來源連結格式無效，未提供連結。</small>}
  </li>;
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
  const [saveError, setSaveError] = useState<string | null>(null);
  const [saveConflict, setSaveConflict] = useState(false);
  const [savedMessage, setSavedMessage] = useState<string | null>(null);
  const [activeSource, setActiveSource] = useState<string | null>(null);
  const [activeQuote, setActiveQuote] = useState<string | null>(null);
  const [activeTurnId, setActiveTurnId] = useState<string | null>(null);
  const messageRefs = useRef<Record<string, HTMLElement | null>>({});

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
      if (current) setLoadError(error instanceof Error ? error.message : '目前無法載入交接資料。');
    }).finally(() => { if (current) setLoading(false); });
    return () => { current = false; };
  }, [sessionId, refreshKey]);

  const summary = session?.summary ?? null;
  const selectedRevision = session?.reviews.find((review) => review.review_id === selectedReview) ?? null;
  const displayedClaims = useMemo(() => summary?.claims ?? [], [summary]);

  const showRevision = (review: ReviewRevision | null) => {
    setSelectedReview(review?.review_id ?? 'ai');
    setNote(review?.note ?? '');
    setRevisedSummary(review?.revised_summary ?? '');
    setFollowUpText('');
    setFollowUpChecks(review?.follow_up_items ?? []);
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
      setSaveError(error instanceof Error ? `重新載入失敗：${error.message}` : '重新載入失敗。草稿仍保留。');
    }
  };

  const toggleFollowUp = (item: string) => {
    setFollowUpChecks((current) => current.includes(item) ? current.filter((value) => value !== item) : [...current, item]);
  };

  const save = async () => {
    if (!session || !sessionId || saving) return;
    setSaving(true);
    setSaveError(null);
    setSaveConflict(false);
    setSavedMessage(null);
    const followUps = [...new Set([...followUpChecks, ...followUpText.split(/\r?\n/).map((item) => item.trim()).filter(Boolean)])];
    if (!note.trim() && !revisedSummary.trim() && followUps.length === 0) {
      setSaveError('請先加入人工摘要、註記或追蹤事項。');
      setSaving(false);
      return;
    }
    try {
      const updated = await api.saveReview(sessionId, {
        note: note.trim(),
        revised_summary: revisedSummary.trim() || null,
        follow_up_items: followUps,
        based_on_summary: summary?.summary_id ?? null,
        expected_revision: session.revision,
        client_request_id: requestId(),
      });
      setSession(updated);
      const latest = updated.reviews[updated.reviews.length - 1];
      if (latest) showRevision(latest);
      setSavedMessage(summary ? '人工審閱已另存為新版本。' : '無 AI 摘要的人工註記已綁定目前訪談版本。');
    } catch (error) {
      if (error instanceof ApiError && (error.detail.code === 'revision_conflict' || error.detail.code === 'request_conflict')) {
        setSaveConflict(true);
        setSaveError('資料版本已有更新。草稿仍保留；請先重新載入並確認內容，再手動重新編輯與儲存。');
      } else {
        setSaveError(error instanceof Error ? error.message : '儲存未完成。草稿仍保留，請確認後再試。');
      }
    } finally {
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
      setSaveError(error instanceof Error ? `匯出失敗：${error.message}` : '匯出失敗，請稍後再試。');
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
      <div className="handoff-identity"><span>匿名識別</span><strong>{session.anonymous_id || '未提供'}</strong><code>{session.session_id}</code></div>
      <div className="handoff-meta"><span>訪談狀態</span><strong>{session.status === 'summary_failed' ? '摘要未完成' : session.status === 'finished' ? '已結束' : '進行中'}</strong></div>
      <div className="handoff-meta"><span>結束原因</span><strong>{summary?.finish_reason ?? session.finish_reason ?? '尚未結束'}</strong></div>
      <button className="handoff-button handoff-button-secondary" type="button" onClick={exportJson}>匯出 JSON</button>
    </header>

    <div className="handoff-switcher" role="group" aria-label="檢視版本">
      <button type="button" className={selectedReview === 'ai' ? 'is-selected' : ''} aria-pressed={selectedReview === 'ai'} onClick={() => showRevision(null)}>AI 原稿</button>
      {session.reviews.map((review) => <button key={review.review_id} type="button" className={selectedReview === review.review_id ? 'is-selected' : ''} aria-pressed={selectedReview === review.review_id} onClick={() => showRevision(review)}>人工版本 {review.revision}</button>)}
    </div>

    {noSummary ? <section className="handoff-empty-summary"><span className="handoff-tag">無 AI 摘要</span>{selectedRevision ? <><h2>人工版本 {selectedRevision.revision}</h2>{selectedRevision.revised_summary && <p className="handoff-revised-text">{selectedRevision.revised_summary}</p>}{selectedRevision.note && <p>{selectedRevision.note}</p>}</> : <><h2>仍可查看原始對話並保存人工註記</h2><p>這份註記會綁定目前訪談版本，不會建立或代替 AI 摘要。</p></>}</section> : <>
      {summary && <section className="handoff-section">
        <div className="handoff-section-heading"><h2>{selectedRevision ? `人工修訂摘要 · 版本 ${selectedRevision.revision}` : 'AI 原始摘要'}</h2><span>{selectedRevision ? `對應摘要版本 ${selectedRevision.based_on_summary ?? '無'} · 訪談版本 ${selectedRevision.session_revision}` : `摘要版本 ${summary.version} · 訪談版本 ${summary.session_revision}`}</span></div>
        {selectedRevision ? <div className="handoff-revised-view"><span className="handoff-tag">人工版本 {selectedRevision.revision}</span><p>{selectedRevision.revised_summary || '此版本未另寫修訂摘要。'}</p>{selectedRevision.note && <p className="handoff-review-note"><strong>人工註記</strong>{selectedRevision.note}</p>}</div> : <>
        {groups.map(({ event, claims }) => <section className="handoff-event" key={event.event_id}>
          <header><h3>{event.label}</h3><span>{event.time_text ?? '時間未提供'}{event.time_precision === 'month' ? '（月份）' : event.time_precision === 'day' ? '（日期）' : event.time_precision === 'relative' ? '（相對時間）' : event.time_precision === 'unknown' ? '（精度未知）' : ''}</span></header>
          {claims.length ? <div className="handoff-kind-list">{renderClaimGroups(claims)}</div> : <p className="handoff-muted">此事件沒有列出的主張。</p>}
        </section>)}
        {unassigned.length > 0 && <section className="handoff-unassigned"><h3>未指定事件的資訊</h3><div className="handoff-kind-list">{renderClaimGroups(unassigned)}</div></section>}
        {summary.next_steps.length > 0 && <section className="handoff-kind-group"><h3>待處理事項</h3><ul className="handoff-next-steps">{summary.next_steps.map((step, index) => <li key={`${index}-${step}`}>{step}</li>)}</ul></section>}
        </>}
      </section>}
    </>}

    <section className="handoff-section handoff-review">
      <div className="handoff-section-heading"><h2>{selectedRevision ? `人工版本 ${selectedRevision.revision}` : '人工審閱'}</h2><span>{selectedRevision ? `儲存於 ${new Date(selectedRevision.created_at).toLocaleString('zh-TW')}` : '另存新版本，不覆蓋 AI 原稿'}</span></div>
      {noSummary && <span className="handoff-tag">無 AI 摘要的人工註記</span>}
      <label className="handoff-field"><span>人工修訂摘要</span><textarea rows={4} value={revisedSummary} onChange={(event) => setRevisedSummary(event.target.value)} placeholder="需要時，記錄整理後的摘要；留白表示不另寫摘要。" /></label>
      {(summary?.next_steps.length || selectedRevision?.follow_up_items.length) ? <fieldset className="handoff-follow-ups"><legend>待追蹤事項</legend>{[...new Set([...(summary?.next_steps ?? []), ...(selectedRevision?.follow_up_items ?? [])])].map((item) => <label key={item}><input type="checkbox" checked={followUpChecks.includes(item)} onChange={() => toggleFollowUp(item)} /><span>{item}</span></label>)}</fieldset> : null}
      <label className="handoff-field"><span>新增追蹤事項</span><textarea rows={3} value={followUpText} onChange={(event) => setFollowUpText(event.target.value)} placeholder="每行一項" /></label>
      <label className="handoff-field"><span>人工註記</span><textarea rows={4} value={note} onChange={(event) => setNote(event.target.value)} placeholder="記錄審閱註記" /></label>
      {saveError && <div className="handoff-alert" role="alert"><p>{saveError}</p>{saveConflict && <button className="handoff-button handoff-button-secondary" type="button" onClick={reloadAfterConflict}>重新載入最新資料</button>}</div>}
      {savedMessage && <p className="handoff-saved" role="status">{savedMessage}</p>}
      <button className="handoff-button handoff-button-primary" type="button" disabled={saving} onClick={save}>{saving ? '正在儲存…' : '另存人工版本'}</button>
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
