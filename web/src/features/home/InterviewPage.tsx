import { useCallback, useEffect, useRef, useState, type FormEvent } from 'react';
import { Link, useNavigate, useParams } from 'react-router-dom';
import { api } from '../../api';
import { ApiError, type CreateSessionInput, type FinishInput, type Message, type MessageInput, type SessionDetail } from '../../api/contracts';
import './InterviewPage.css';

const newId = () => crypto.randomUUID();
const displayTime = (value: string) => new Intl.DateTimeFormat('zh-TW', { hour: '2-digit', minute: '2-digit' }).format(new Date(value));

export default function InterviewPage() {
  const { sessionId } = useParams();
  const navigate = useNavigate();
  const [session, setSession] = useState<SessionDetail | null>(null);
  const [loading, setLoading] = useState(Boolean(sessionId));
  const [error, setError] = useState<string | null>(null);
  const [anonymousId, setAnonymousId] = useState('');
  const [gender, setGender] = useState('');
  const [draft, setDraft] = useState('');
  const [submitting, setSubmitting] = useState(false);
  const [retryRequest, setRetryRequest] = useState<MessageInput | null>(null);
  const [finishAccepted, setFinishAccepted] = useState(false);
  const requestGuard = useRef(false);

  const refreshSession = useCallback(async (recoverInterrupted = false) => {
    if (!sessionId) return;
    try {
      const latest = await api.getSession(sessionId, recoverInterrupted);
      setSession(latest); setError(null);
      const op = latest.latest_operation;
      if (op && (op.status === 'failed' || op.status === 'interrupted') && op.retryable) {
        const source = latest.messages.find((message) => message.client_request_id === op.client_request_id);
        if (source) setRetryRequest({ text: source.text, client_request_id: op.client_request_id, expected_revision: op.expected_revision });
      }
      if (op?.stop_requested) setFinishAccepted(true);
    } catch (cause) {
      setError(cause instanceof ApiError ? cause.message : '無法載入訪談內容。');
    } finally { setLoading(false); }
  }, [sessionId]);

  useEffect(() => { if (sessionId) void refreshSession(true); }, [sessionId, refreshSession]);
  useEffect(() => {
    if (!sessionId || session?.latest_operation?.status !== 'processing') return;
    const timer = window.setInterval(() => { void refreshSession(false); }, 400);
    return () => window.clearInterval(timer);
  }, [sessionId, session?.latest_operation?.status, refreshSession]);

  const createSession = async (event: FormEvent) => {
    event.preventDefault(); if (requestGuard.current) return;
    const trimmed = anonymousId.trim(); if (!trimmed) return;
    requestGuard.current = true; setSubmitting(true); setError(null);
    const input: CreateSessionInput = { anonymous_id: trimmed, participant_gender: gender || null, client_request_id: newId() };
    try {
      const created = await api.createSession(input);
      navigate(`/interview/${created.session_id}`, { replace: true });
    } catch (cause) {
      setError(cause instanceof ApiError ? cause.message : '建立訪談失敗，請再試一次。');
    } finally { requestGuard.current = false; setSubmitting(false); }
  };

  const submitMessage = async (event: FormEvent) => {
    event.preventDefault();
    const text = retryRequest?.text ?? draft.trim();
    if (!session || !text || requestGuard.current || session.status === 'finished' || session.status === 'summary_failed') return;
    requestGuard.current = true; setSubmitting(true); setError(null);
    const input: MessageInput = retryRequest ?? { text, client_request_id: newId(), expected_revision: session.revision };
    try {
      const accepted = await api.sendMessage(session.session_id, input);
      setSession(accepted); setRetryRequest(null); setDraft(''); setFinishAccepted(Boolean(accepted.latest_operation?.stop_requested));
    } catch (cause) {
      setError(cause instanceof ApiError ? cause.message : '訊息未能送出，請檢查連線後重試。');
      if (!(cause instanceof ApiError) || cause.detail.retryable) setRetryRequest(input);
      void refreshSession(false);
    } finally { requestGuard.current = false; setSubmitting(false); }
  };

  const finish = async () => {
    if (!session || requestGuard.current || session.status === 'finished' || session.status === 'summary_failed' || finishAccepted) return;
    requestGuard.current = true; setSubmitting(true); setError(null);
    const input: FinishInput = { end_reason: '使用者選擇結束', client_request_id: newId(), expected_revision: session.latest_operation?.expected_revision ?? session.revision };
    try {
      const ended = await api.finishSession(session.session_id, input);
      setSession(ended);
      if (ended.latest_operation?.stop_requested) setFinishAccepted(true);
    } catch (cause) {
      setError(cause instanceof ApiError ? cause.message : '目前無法結束訪談，請再試一次。');
    } finally { requestGuard.current = false; setSubmitting(false); }
  };

  if (!sessionId) return <section className="interview-card"><div className="interview-card-head"><span className="eyebrow">新訪談</span><h2>開始訪談</h2><p>只填寫辨識這次訪談所需的匿名資料。</p></div>
    <form className="interview-form" onSubmit={createSession}><label>匿名識別碼<input value={anonymousId} onChange={(event) => setAnonymousId(event.target.value)} maxLength={80} required autoComplete="off" placeholder="例如：個案 A" /></label>
      <label>本人性別 <span className="optional">選填</span><select value={gender} onChange={(event) => setGender(event.target.value)}><option value="">未提供</option><option value="woman">女性</option><option value="man">男性</option><option value="another">其他</option><option value="prefer_not_to_say">不願回答</option></select></label>
      {error && <p className="interview-error" role="alert">{error}</p>}<div className="form-actions"><Link className="button button-secondary" to="/case">返回</Link><button className="button button-primary" disabled={submitting || !anonymousId.trim()}>{submitting ? '正在建立…' : '建立並開始'}</button></div>
    </form></section>;

  if (loading && !session) return <section className="interview-state" aria-live="polite"><span className="loader" /><h2>正在載入訪談</h2><p>正在恢復已保存的對話。</p></section>;
  if (error && !session) return <section className="interview-state" role="alert"><h2>無法載入訪談</h2><p>{error}</p><button className="button button-secondary" onClick={() => { setLoading(true); void refreshSession(true); }}>重新載入</button></section>;
  if (!session) return null;

  const activeOperation = session.latest_operation;
  const busy = session.status === 'processing' || activeOperation?.status === 'processing';
  const ended = session.status === 'finished' || session.status === 'summary_failed';
  const waitingForFinish = finishAccepted && busy;
  return <div className="interview-workspace">
    <div className="interview-toolbar"><div><Link to="/case" className="back-link">‹ 返回訪談列表</Link><h2>{session.anonymous_id || '匿名個案'}</h2></div><span className={`interview-badge ${ended ? 'complete' : busy ? 'working' : 'open'}`}>{ended ? '訪談已結束' : busy ? '正在處理' : '訪談進行中'}</span></div>
    <section className="conversation" aria-label="對話歷程" aria-live="polite">
      {session.messages.length === 0 && <div className="conversation-empty">請在下方輸入您想分享的內容。</div>}
      {session.messages.map((message) => <MessageBubble key={message.turn_id} message={message} pending={busy && message.client_request_id === activeOperation?.client_request_id} />)}
      {busy && <div className="processing-note"><span className="loader" />正在處理這則訊息。您可以等待，或先結束訪談。</div>}
    </section>
    {error && <div className="interview-error" role="alert">{error}</div>}
    {retryRequest && activeOperation?.status !== 'processing' && !ended && <div className="retry-panel"><span>{activeOperation?.status === 'interrupted' ? '上次操作中斷，原訊息已保留。' : '這則訊息尚未完成，原文已保留。'}</span><button className="button button-secondary" onClick={(event) => { event.preventDefault(); void submitMessage(new Event('submit') as unknown as FormEvent); }} disabled={submitting}>使用原訊息重試</button></div>}
    {waitingForFinish && <div className="accepted-note" role="status">已收到結束要求；目前訊息完成後會停止後續提問。</div>}
    {!ended && !waitingForFinish && <form className="composer" onSubmit={submitMessage}><label className="sr-only" htmlFor="message-input">輸入訊息</label><textarea id="message-input" value={retryRequest ? retryRequest.text : draft} onChange={(event) => setDraft(event.target.value)} disabled={Boolean(retryRequest) || submitting || busy} rows={3} maxLength={4000} placeholder="請輸入訊息…" />
      <div className="composer-actions"><span>{busy ? '訊息已送達，等待完成回覆' : '可以隨時結束訪談'}</span><div>{!finishAccepted && <button type="button" className="button button-secondary finish-button" onClick={() => void finish()} disabled={submitting}>{busy ? "結束並停止後續提問" : "結束訪談"}</button>}<button className="button button-primary" disabled={submitting || busy || (!retryRequest && !draft.trim())}>{submitting ? '正在送出…' : '送出'}</button></div></div>
    </form>}
    {ended && <section className="finish-result" role="status"><div className="finish-result-icon">✓</div><div><h3>訪談已結束</h3><p>{session.summary ? '交接摘要已準備完成。' : '摘要尚未產生，仍可由個管師查看對話並記錄。'}</p></div><Link className="button button-secondary" to={`/staff/sessions/${session.session_id}`}>查看交接</Link></section>}
  </div>;
}
function MessageBubble({ message, pending }: { message: Message; pending: boolean }) {
  const patient = message.role === 'patient';
  const label = pending ? '已送達・正在處理' : message.operation_status === 'failed' ? '處理失敗' : message.operation_status === 'interrupted' ? '處理中斷' : patient ? '已處理' : '';
  return <article className={`message-row ${patient ? 'from-patient' : 'from-assistant'}`}><div className="message-avatar">{patient ? '我' : '訪談'}</div><div className="message-content"><div className="message-meta"><strong>{patient ? '您' : '訪談回覆'}</strong><time>{displayTime(message.created_at)}</time></div><div className="message-bubble">{message.text}</div>{label && <span className={`message-status ${pending ? 'is-pending' : ''}`}>{label}</span>}</div></article>;
}
