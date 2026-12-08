from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from clinical_warrant.bootstrap.interview import build_interview_lifecycle
from clinical_warrant.modules.interview.infrastructure.sqlite_repository import InterviewRepository, RevisionConflict
from clinical_warrant.shared.domain.interview_contracts import Group, RunConfig, VisibleContext, Message, to_dict


def create_app(*, mode: str = "mock", repository: InterviewRepository | None = None) -> FastAPI:
    repo = repository or InterviewRepository()
    app = FastAPI(title="Clinical Warrant Interview API", version="1.0.0")
    app.state.repository = repo
    app.add_middleware(CORSMiddleware, allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
                       allow_credentials=False, allow_methods=["GET", "POST"], allow_headers=["*"])

    @app.exception_handler(Exception)
    async def errors(request: Request, exc: Exception):
        code = "conflict" if isinstance(exc, RevisionConflict) else "internal_error"
        status = 409 if isinstance(exc, RevisionConflict) else 500
        return JSONResponse(status_code=status, content={"error": {"code": code, "message": str(exc),
                            "retryable": status >= 500, "request_id": request.headers.get("x-request-id"),
                            "revision": getattr(exc, "revision", None)}})

    def now(): return datetime.now(timezone.utc).isoformat()
    def context(session):
        messages = tuple(Message(**{**item, "session_id": session["session_id"]}) for item in session["messages"])
        return VisibleContext(session["session_id"], {"anonymous_id": session["anonymous_id"],
            "self_gender": session["self_gender"]}, messages, {}, {}, now())
    def persist(session, expected):
        session["revision"] += 1
        repo.save_session(session, expected_revision=expected)
        return session

    @app.get("/api/v1/health")
    def health(): return {"status": "ok", "mode": mode, "model": "not configured" if mode == "mock" else "live"}

    @app.post("/api/v1/sessions")
    def create(payload: dict[str, Any]):
        sid = str(uuid.uuid4()); t = now()
        session = {"session_id": sid, "anonymous_id": payload["anonymous_id"], "self_gender": payload["self_gender"],
                   "revision": 0, "status": "active", "messages": [], "facts": [], "reviews": [],
                   "summary": None, "summary_status": "not_started", "operation": None, "created_at": t,
                   "updated_at": t, "end_reason": None}
        session["messages"].append({"turn_id": str(uuid.uuid4()), "sequence": 1, "role": "assistant",
                                    "text": "你好，我會依你願意分享的內容進行訪談。", "round_index": 0,
                                    "created_at": t, "status": "completed"})
        repo.save_session(session)
        return session

    @app.get("/api/v1/sessions")
    def listing(): return [{k: s[k] for k in ("session_id", "anonymous_id", "status", "updated_at", "summary_status")} for s in repo.list_sessions()]

    @app.get("/api/v1/sessions/{sid}")
    def get(sid: str):
        session = repo.get_session(sid)
        if session is None: raise KeyError("session not found")
        return session

    @app.post("/api/v1/sessions/{sid}/messages")
    def message(sid: str, payload: dict[str, Any]):
        session = repo.get_session(sid)
        if session is None: raise KeyError("session not found")
        expected = payload["expected_revision"]
        if session["revision"] != expected: raise RevisionConflict(session["revision"])
        if session["status"] != "active": raise ValueError("session is not active")
        t = now(); session["messages"].append({"turn_id": str(uuid.uuid4()), "sequence": len(session["messages"])+1,
            "role": "patient", "text": payload["text"], "round_index": len([m for m in session["messages"] if m["role"] == "patient"])+1,
            "created_at": t, "status": "completed"})
        lifecycle = build_interview_lifecycle(Group.B, mode=mode, config=RunConfig("mock"))
        result = lifecycle.step(context(session))
        if result.patient_message:
            session["messages"].append({"turn_id": str(uuid.uuid4()), "sequence": len(session["messages"])+1,
                "role": "assistant", "text": result.patient_message, "round_index": len([m for m in session["messages"] if m["role"] == "patient"]),
                "created_at": now(), "status": "completed"})
        session["status"] = "active"; session["updated_at"] = now()
        return persist(session, expected)

    @app.post("/api/v1/sessions/{sid}/finish")
    def finish(sid: str, payload: dict[str, Any]):
        session = repo.get_session(sid)
        if session is None: raise KeyError("session not found")
        expected = payload["expected_revision"]
        if session["revision"] != expected: raise RevisionConflict(session["revision"])
        lifecycle = build_interview_lifecycle(Group.B, mode=mode, config=RunConfig("mock"))
        result = lifecycle.finalize(context(session), payload.get("reason", "participant_stop"))
        session["summary"] = to_dict(result); session["summary_status"] = "succeeded"
        session["status"] = "finished"; session["end_reason"] = payload.get("reason", "participant_stop")
        session["updated_at"] = now(); persist(session, expected)
        repo.add_artifact("summaries", str(uuid.uuid4()), sid, session["summary"])
        return {"session": session, "summary": session["summary"]}

    @app.get("/api/v1/sessions/{sid}/handoff")
    def handoff(sid: str):
        session = repo.get_session(sid)
        if session is None: raise KeyError("session not found")
        return {"session": session, "summary": session["summary"], "reviews": session["reviews"]}

    @app.post("/api/v1/sessions/{sid}/reviews")
    def review(sid: str, payload: dict[str, Any]):
        session = repo.get_session(sid)
        if session is None: raise KeyError("session not found")
        expected = payload["expected_revision"]
        if session["revision"] != expected: raise RevisionConflict(session["revision"])
        item = {"review_id": str(uuid.uuid4()), "session_id": sid, "session_revision": payload["session_revision"],
                "based_on_summary": payload.get("based_on_summary"), "text": payload["text"], "created_at": now()}
        repo.add_artifact("reviews", item["review_id"], sid, item); session["reviews"].append(item)
        session["updated_at"] = now(); persist(session, expected)
        return item

    @app.get("/api/v1/sessions/{sid}/export")
    def export(sid: str):
        session = repo.get_session(sid)
        if session is None: raise KeyError("session not found")
        return {"session": session, "ai_summary": session["summary"], "human_reviews": session["reviews"]}
    return app
