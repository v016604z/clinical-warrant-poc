import { useEffect, useState } from 'react';
import { Link, NavLink, Route, Routes, Navigate, useLocation } from 'react-router-dom';
import { api, apiMode } from '../api';
import { mockApi } from '../api/mock';
import { ApiError, type SessionRecord } from '../api/contracts';
import InterviewPage from '../features/home/InterviewPage';
import HandoffPage from '../features/home/HandoffPage';

const statusLabel: Record<SessionRecord['status'], string> = {
  active: '進行中', processing: '處理中', stop_requested: '正在結束', finished: '已結束', summary_failed: '摘要未完成',
};
const withSearch = (path: string, search: string) => `${path}${search}`;
function SessionList() {
  const location = useLocation();
  const [sessions, setSessions] = useState<SessionRecord[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [refresh, setRefresh] = useState(0);
  useEffect(() => {
    let active = true;
    setSessions(null); setError(null);
    api.listSessions().then((rows) => { if (active) setSessions(rows); }).catch((cause: unknown) => {
      if (active) setError(cause instanceof ApiError ? cause.message : '目前無法載入訪談，請稍後重試。');
    });
    return () => { active = false; };
  }, [refresh]);
  if (error) return <section className="state-panel" role="alert"><span className="state-icon">!</span><h2>暫時無法載入</h2><p>{error}</p><button className="button button-secondary" onClick={() => setRefresh((n) => n + 1)}>重新載入</button></section>;
  if (!sessions) return <section className="state-panel" aria-live="polite"><span className="loader" /><h2>正在載入訪談</h2><p>請稍候</p></section>;
  if (!sessions.length) return <section className="state-panel"><span className="state-icon">○</span><h2>目前沒有訪談</h2><p>建立新的訪談後，這裡會顯示進度。</p><Link className="button button-primary" to={withSearch('/case/new', location.search)}>開始新訪談</Link></section>;
  return <div className="session-list">{sessions.map((session) => <Link to={withSearch(session.status === 'finished' || session.status === 'summary_failed' ? `/staff/sessions/${session.session_id}` : `/interview/${session.session_id}`, location.search)} className="session-card" key={session.session_id}>
    <span className={`status-dot status-${session.status}`} aria-hidden="true" />
    <div className="session-main"><div className="session-title"><strong>{session.anonymous_id || '匿名個案'}</strong><span className={`badge badge-${session.status}`}>{statusLabel[session.status]}</span></div>
      <p>{session.summary?.formal_claims ? `摘要 ${session.summary.formal_claims.length} 項` : session.summary?.claims.length ? `摘要 ${session.summary.claims.length} 項` : '尚無摘要'}<span className="separator">·</span>{session.handoff_count === undefined ? '待處理數未提供' : session.handoff_count ? `${session.handoff_count} 項待處理` : '沒有待處理事項'}</p>
    </div><time>{new Intl.DateTimeFormat('zh-TW', { month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit' }).format(new Date(session.updated_at))}</time><span className="arrow">›</span>
  </Link>)}</div>;
}
function Shell() {
  const [mode, setMode] = useState(apiMode);
  const location = useLocation();
  const showMockScenario = mode === 'mock' && !location.pathname.startsWith('/interview/');
  const switchMode = (next: 'mock' | 'real') => {
    const url = new URL(window.location.href);
    url.searchParams.set('mode', next);
    window.location.href = url.toString();
  };
  const mockScenario = (event: React.ChangeEvent<HTMLSelectElement>) => {
    mockApi.setMode(event.target.value as 'normal' | 'empty' | 'failed' | 'interrupted' | 'summary_failed' | 'conflict'); setMode('mock'); setTimeout(() => window.location.reload(), 80);
  };
  return <div className="app-shell">
    <header className="topbar"><Link className="brand" to="/"><span className="brand-mark">cw</span><span>訪談工作台<small>Clinical Warrant</small></span></Link><div className="topbar-actions"><label className="mode-control"><span>資料來源</span><select value={mode} onChange={(e) => switchMode(e.target.value as 'mock' | 'real')} aria-label="資料來源"><option value="mock">模擬資料</option><option value="real">API 連線</option></select></label>{showMockScenario && <label className="mode-control scenario"><span>畫面情境</span><select onChange={mockScenario} defaultValue="normal" aria-label="模擬情境"><option value="normal">一般資料</option><option value="empty">空清單</option><option value="failed">服務失敗</option><option value="interrupted">中斷狀態</option><option value="summary_failed">摘要失敗</option><option value="conflict">版本衝突</option></select></label>}</div></header>
    <div className="layout"><aside className="sidebar"><div className="side-label">工作區</div><NavLink to={withSearch('/case', location.search)} className={({ isActive }) => `nav-item ${isActive ? 'active' : ''}`}><span className="nav-icon">＋</span>個案入口</NavLink><NavLink to={withSearch('/staff', location.search)} className={({ isActive }) => `nav-item ${isActive ? 'active' : ''}`}><span className="nav-icon">▤</span>個管師入口</NavLink><div className="sidebar-bottom"><span className="privacy-dot" />匿名資料僅供此工作區操作</div></aside>
      <main className="main"><Routes><Route path="/" element={<Navigate to={withSearch('/case', location.search)} replace />} /><Route path="/case" element={<><PageHeading eyebrow="個案入口" title="我的訪談" description="查看訪談狀態，或開始新的訪談。" action={<Link className="button button-primary" to={withSearch('/case/new', location.search)}><span>＋</span>開始新訪談</Link>} /><SessionList /></>} /><Route path="/case/new" element={<><PageHeading eyebrow="個案入口" title="開始訪談" description="訪談將以匿名識別資料建立。" /><InterviewPage /></>} /><Route path="/interview/:sessionId" element={<><PageHeading eyebrow="個案入口" title="訪談" description="訪談內容會由工作區 API 載入。" /><InterviewPage /></>} /><Route path="/staff" element={<><PageHeading eyebrow="個管師入口" title="訪談總覽" description="依更新時間查看個案訪談與交接狀態。" /><SessionList /></>} /><Route path="/staff/sessions/:sessionId" element={<><PageHeading eyebrow="個管師入口" title="交接審閱" description="摘要來源與人工註記將各自保存。" /><HandoffPage /></>} /><Route path="*" element={<Navigate to={withSearch('/case', location.search)} replace />} /></Routes><footer>操作介面範例 <span>·</span> 此工作區資料為模擬或開發資料</footer></main></div>
  </div>;
}
function PageHeading({ eyebrow, title, description, action }: { eyebrow: string; title: string; description: string; action?: React.ReactNode }) {
  return <div className="page-heading"><div><div className="eyebrow">{eyebrow}</div><h1>{title}</h1><p>{description}</p></div>{action}</div>;
}
export default Shell;
