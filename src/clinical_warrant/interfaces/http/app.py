from __future__ import annotations

import hashlib
import json
import threading
import uuid
from datetime import datetime, timezone
from typing import Any, Literal

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field
from starlette.exceptions import HTTPException as StarletteHTTPException
from fastapi.middleware.cors import CORSMiddleware

from clinical_warrant.bootstrap.interview import build_interview_lifecycle
from clinical_warrant.modules.interview.infrastructure.sqlite_repository import (InterviewRepository, OperationInProgress,
    RequestConflict, RevisionConflict)
from clinical_warrant.modules.interview.application.service import InterviewService
from clinical_warrant.modules.interview.application.recovery import HUMAN_CONTINUATION_MESSAGE
from clinical_warrant.modules.interview.application.agents import (
    EVIDENCE_TRANSPORT_VERSION, prompt_digest, prompt_version,
)
from clinical_warrant import __version__
from clinical_warrant.shared.domain.interview_contracts import CONTRACT_VERSION, CHECKPOINT_VERSION, REPAIR_POLICY_VERSION, Group, RunConfig, SummarySnapshot, to_dict


class ConfigurationConflict(Exception):
    pass


def _sha256_json(value: Any) -> str:
    encoded = json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


class StrictRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class CreateRequest(StrictRequest):
    client_request_id: str = Field(min_length=1)
    expected_revision: int = Field(ge=0)
    anonymous_id: str = Field(min_length=1)
    self_gender: str = Field(min_length=1)


class MessageRequest(StrictRequest):
    client_request_id: str = Field(min_length=1)
    expected_revision: int = Field(ge=0)
    text: str = Field(min_length=1)
    retry: bool = False


class FinishRequest(StrictRequest):
    client_request_id: str = Field(min_length=1)
    expected_revision: int = Field(ge=0)
    reason: Literal["participant_stop", "completed", "human_handoff"]
    retry: bool = False


class ReviewRequest(StrictRequest):
    client_request_id: str = Field(min_length=1)
    expected_revision: int = Field(ge=0)
    session_revision: int = Field(ge=0)
    based_on_summary: str | None
    text: str = Field(min_length=1)


def create_app(*, mode: str = "mock", repository: InterviewRepository | None = None,
               task_policy: dict[str, Any] | None = None, knowledge_bundle: dict[str, Any] | None = None,
               agent_factory=None, config: RunConfig | None = None) -> FastAPI:
    if mode not in {"mock", "live"}: raise ValueError("mode must be mock or live")
    if mode == "live" and config is None: raise ValueError("live mode requires explicit RunConfig limits and model")
    active_config = config or RunConfig("engineering-mock")
    runtime_manifest = {
        "contract_version": CONTRACT_VERSION,
        "program_version": __version__,
        "mode": mode,
        "run_config": {"model": active_config.model, "max_rounds": active_config.max_rounds,
            "max_calls": active_config.max_calls, "max_output_tokens": active_config.max_output_tokens,
            "time_anchor": active_config.time_anchor, "max_attempts": active_config.max_attempts,
            **({"reasoning_effort": active_config.reasoning_effort}
               if active_config.reasoning_effort is not None else {}),
            **({"service_tier": active_config.service_tier}
               if active_config.service_tier is not None else {})},
        "task_policy_sha256": _sha256_json(task_policy or {}),
        "knowledge_bundle_sha256": _sha256_json(knowledge_bundle or {}),
        "prompt_version": prompt_version(Group.B),
        "prompt_digest": prompt_digest(Group.B),
        "evidence_transport_version": EVIDENCE_TRANSPORT_VERSION,
        "checkpoint_version": CHECKPOINT_VERSION,
        **({"repair_policy_version": REPAIR_POLICY_VERSION} if active_config.max_attempts > 1 else {}),
    }
    repo = repository or InterviewRepository()
    service = InterviewService(repo, mode=mode, config=active_config, task_policy=task_policy,
                               knowledge_bundle=knowledge_bundle, agent_factory=agent_factory or build_interview_lifecycle)
    app = FastAPI(title="Clinical Warrant Interview API", version="1.0.0")
    app.state.repository = repo
    app.state.runtime_manifest = runtime_manifest
    app.state.session_locks = {}
    app.state.lifecycles = service.lifecycles
    app.state.stop_flags = set()
    app.state.stop_request_ids = {}
    service.stop_checker = lambda sid: sid in app.state.stop_flags
    app.add_middleware(CORSMiddleware, allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
                       allow_credentials=False, allow_methods=["GET", "POST"], allow_headers=["*"])

    @app.exception_handler(Exception)
    async def errors(request: Request, exc: Exception):
        request_id = getattr(request.state, "client_request_id", None) or request.headers.get("x-request-id")
        code, status_code, message = ("internal_error", 500, "The operation could not be completed.")
        if isinstance(exc, RevisionConflict): code, status_code, message = "revision_conflict", 409, "Session revision is stale."
        if isinstance(exc, OperationInProgress) or (isinstance(exc, RuntimeError) and str(exc) == "operation_in_progress"):
            code, status_code, message = "operation_in_progress", 409, "A session operation is already in progress."
        if isinstance(exc, RuntimeError) and str(exc) == "operation_not_retryable": code, status_code, message = "operation_in_progress", 409, "This request is already being processed or requires an explicit retry."
        if isinstance(exc, RuntimeError) and str(exc) == "model_error": code, status_code, message = "model_error", 502, HUMAN_CONTINUATION_MESSAGE
        if isinstance(exc, ConfigurationConflict): code, status_code, message = "configuration_conflict", 409, "Session configuration changed; this session cannot resume model processing."
        if isinstance(exc, RuntimeError) and str(exc) == "session_finished": code, status_code, message = "session_finished", 409, "The session has already finished."
        if isinstance(exc, KeyError): code, status_code, message = "session_not_found", 404, "Session not found."
        if isinstance(exc, RequestConflict) or (isinstance(exc, ValueError) and str(exc) == "client_request_id_conflict"):
            code, status_code, message = "request_conflict", 409, "client_request_id was reused with different content."
        elif isinstance(exc, ValueError): code, status_code, message = "validation_error", 422, "Request does not match the session contract."
        if isinstance(exc, TimeoutError): code, status_code, message = "model_timeout", 504, "The model request timed out."
        revision = getattr(exc, "revision", None)
        sid = request.path_params.get("sid")
        if revision is None and sid:
            session = repo.get_session(sid)
            revision = session.get("revision") if session else None
        return JSONResponse(status_code=status_code, content={"error": {"code": code, "message": message,
                            "retryable": status_code >= 500 or code == "revision_conflict", "request_id": request_id,
                            "revision": revision}})

    @app.exception_handler(RequestValidationError)
    async def validation_error(request: Request, exc: RequestValidationError):
        try:
            body = await request.json()
            request_id = body.get("client_request_id") if isinstance(body, dict) else None
        except Exception:
            request_id = None
        sid = request.path_params.get("sid")
        session = repo.get_session(sid) if sid else None
        return JSONResponse(status_code=422, content={"error": {"code": "validation_error", "message": "Invalid request.",
                            "retryable": False, "request_id": request_id or request.headers.get("x-request-id"),
                            "revision": session.get("revision") if session else None}})

    @app.exception_handler(StarletteHTTPException)
    async def http_error(request: Request, exc: StarletteHTTPException):
        return JSONResponse(status_code=exc.status_code, content={"error": {"code": "not_found" if exc.status_code == 404 else "http_error",
                            "message": "Route not found." if exc.status_code == 404 else "Request failed.", "retryable": False,
                            "request_id": getattr(request.state, "client_request_id", None) or request.headers.get("x-request-id"), "revision": None}})

    def now() -> str: return datetime.now(timezone.utc).isoformat()

    def public_session(session):
        keys = ("session_id", "anonymous_id", "self_gender", "revision", "status", "messages", "facts", "operation",
                "summary_status", "summary", "reviews", "end_reason", "created_at", "updated_at", "stop_requested", "summary_error", "failure_handoff")
        value = {key: session.get(key) for key in keys}
        return value

    def assert_runtime_matches(session):
        if session.get("runtime_manifest") != runtime_manifest:
            raise ConfigurationConflict("runtime manifest changed")

    def lifecycle_for(session):
        return service.lifecycle(session)

    def persist(session, expected):
        session["revision"] += 1
        session["updated_at"] = now()
        repo.save_session(session, expected_revision=expected)

    def start_operation(session_id: str, route: str, payload: dict[str, Any]):
        request_id = payload["client_request_id"]
        digest = operation_digest(session_id, route, payload)
        old = repo.get_operation(request_id)
        if old:
            if old["digest"] != digest: raise ValueError("client_request_id_conflict")
            if old["status"] == "succeeded" and old["payload"]: return json.loads(old["payload"])
            if route == "reviews" and old["status"] == "interrupted":
                repo.save_operation(request_id, session_id, digest, "processing")
                return None
            if payload.get("retry") and old["status"] in {"failed", "interrupted"}:
                repo.save_operation(request_id, session_id, digest, "processing")
                return None
            raise RuntimeError("operation_not_retryable")
        repo.save_operation(request_id, session_id, digest, "processing")
        return None

    def operation_digest(session_id: str, route: str, payload: dict[str, Any]) -> str:
        content = {k: v for k, v in payload.items() if k not in {"retry", "expected_revision"}}
        return hashlib.sha256(json.dumps([session_id, route, content], sort_keys=True, ensure_ascii=False).encode()).hexdigest()

    def complete_operation(session, request_id, payload, result):
        digest = operation_digest(session["session_id"], "messages", payload)
        session["operation"] = {"client_request_id": request_id, "status": "succeeded", "attempts": 0}
        repo.save_operation(request_id, session["session_id"], digest, "succeeded", result)

    @app.get("/api/v1/health")
    def health(): return {"status": "ok", "contract_version": "interview.v1", "mode": mode}

    @app.post("/api/v1/sessions", status_code=201)
    def create(payload: CreateRequest, request: Request):
        payload = payload.model_dump()
        request.state.client_request_id = payload.get("client_request_id")
        if not payload.get("client_request_id") or not payload.get("anonymous_id") or not payload.get("self_gender"):
            raise ValueError("client_request_id, anonymous_id, self_gender are required")
        if payload.get("expected_revision") != 0: raise ValueError("expected_revision must be 0")
        digest = operation_digest("create", "sessions", payload)
        old = repo.get_operation(payload["client_request_id"])
        if old:
            if old["digest"] != digest: raise ValueError("client_request_id_conflict")
            if old["status"] == "succeeded" and old["payload"]:
                return JSONResponse(status_code=200, content=public_session(json.loads(old["payload"])))
            raise RuntimeError("operation_not_retryable")
        sid, timestamp = str(uuid.uuid4()), now()
        session = {"session_id": sid, "anonymous_id": payload["anonymous_id"], "self_gender": payload["self_gender"],
                   "revision": 0, "status": "active", "messages": [], "facts": [], "operation": None,
                   "summary_status": "not_started", "summary": None, "reviews": [], "end_reason": None,
                   "created_at": timestamp, "updated_at": timestamp, "stop_requested": False, "summary_error": None,
                   "stop_operation_id": None, "runtime_manifest": runtime_manifest}
        session["messages"].append({"turn_id": str(uuid.uuid4()), "session_id": sid, "sequence": 1, "role": "assistant",
                                    "text": "Hello. Share only what you are comfortable discussing.", "round_index": 0,
                                    "created_at": timestamp, "status": "completed"})
        repo.create_session(session, payload["client_request_id"], digest)
        return public_session(session)

    @app.get("/api/v1/sessions")
    def listing(): return [public_session(session) for session in repo.list_sessions()]

    @app.get("/api/v1/sessions/{sid}")
    def get(sid: str):
        session = repo.get_session(sid)
        if session is None: raise KeyError("session not found")
        return public_session(session)

    @app.post("/api/v1/sessions/{sid}/messages")
    def message(sid: str, payload: MessageRequest, request: Request):
        payload = payload.model_dump()
        request.state.client_request_id = payload.get("client_request_id")
        session = repo.get_session(sid)
        if session is None: raise KeyError("session not found")
        prior = repo.get_operation(payload["client_request_id"])
        digest = operation_digest(sid, "messages", payload)
        if prior and prior["digest"] != digest:
            raise RequestConflict("client_request_id was reused with different content")
        if prior and prior["status"] == "succeeded":
            replay = start_operation(sid, "messages", payload)
            if replay is not None: return replay
        if prior and prior["status"] == "processing":
            return JSONResponse(status_code=202, content=public_session(session))
        retrying = bool(prior and prior["status"] in {"failed", "interrupted"} and payload.get("retry"))
        if prior and prior["status"] in {"failed", "interrupted"} and not retrying:
            raise OperationInProgress(prior["status"])
        assert_runtime_matches(session)
        expected = session["revision"] if retrying else payload["expected_revision"]
        if session["revision"] != expected: raise RevisionConflict(session["revision"])
        if session["status"] in {"processing", "stop_requested"}:
            raise OperationInProgress("session processing")
        if session["status"] == "finished": raise RuntimeError("session_finished")
        if session["status"] != "active": raise ValueError("session is not active")
        lock = app.state.session_locks.setdefault(sid, threading.Lock())
        if not lock.acquire(blocking=False): raise RuntimeError("operation_in_progress")
        session["operation"] = {"client_request_id": payload["client_request_id"], "status": "processing", "attempts": 0}
        session["status"] = "processing"
        timestamp = now(); turn_id = str(uuid.uuid4())
        if retrying:
            if not any(m["role"] == "user" and m["text"] == payload["text"] for m in session["messages"]):
                lock.release(); raise ValueError("retry has no previously received matching user message")
        else:
            session["messages"].append({"turn_id": turn_id, "session_id": sid, "sequence": len(session["messages"])+1,
                "role": "user", "text": payload["text"], "round_index": sum(m["role"] == "user" for m in session["messages"])+1,
                "created_at": timestamp, "status": "completed"})
        try:
            repo.begin_operation_with_session(session, payload["client_request_id"],
                operation_digest(sid, "messages", payload), expected, retry=retrying and bool(payload.get("retry")))
        except Exception:
            lock.release()
            raise
        if retrying:
            service.lifecycles.pop(sid, None)
        lifecycle = lifecycle_for(session)
        if retrying and lifecycle.rounds_used:
            lifecycle.rounds_used -= 1
        try:
            output = service.run_turn(session, lifecycle,
                                     force_end_reason=lambda: "participant_stop" if sid in app.state.stop_flags else None)
        except Exception:
            session["operation"] = {"client_request_id": payload["client_request_id"], "status": "failed", "attempts": lifecycle.calls_used, "error": "model_failure"}
            session["status"] = "active"
            session["engine_calls"], session["engine_rounds"] = lifecycle.calls_used, lifecycle.rounds_used
            persist(session, expected); lock.release()
            raise RuntimeError("model_error")
        pending_finish_id = session.get("stop_operation_id")
        persisted = repo.get_session(sid)
        if persisted and persisted.get("stop_operation_id"):
            pending_finish_id = persisted["stop_operation_id"]
            session["stop_operation_id"] = pending_finish_id
            session["stop_requested"] = persisted.get("stop_requested", False)
        if sid in app.state.stop_flags:
            pending_finish_id = pending_finish_id or app.state.stop_request_ids.get(sid)
            session["stop_requested"], session["stop_operation_id"] = True, pending_finish_id
            if session.get("status") != "finished":
                service.finish(session, lifecycle, "participant_stop")
        stop_completed = bool(session.get("stop_requested") and session.get("status") == "finished")
        if output.end_reason == "technical_failure" and not stop_completed:
            session["status"] = "active"
            session["engine_calls"], session["engine_rounds"] = lifecycle.calls_used, lifecycle.rounds_used
            session["operation"] = {"client_request_id": payload["client_request_id"], "status": "failed",
                                    "attempts": lifecycle.calls_used, "error": output.end_reason}
            persist(session, expected)
            repo.save_operation(payload["client_request_id"], sid, operation_digest(sid, "messages", payload),
                                "failed", public_session(session))
            lock.release()
            raise RuntimeError("model_error")
        if session["summary"] is not None:
            repo.add_artifact("summaries", session["summary"]["summary_id"], sid, session["summary"])
        session["engine_calls"], session["engine_rounds"] = lifecycle.calls_used, lifecycle.rounds_used
        if session["status"] == "processing":
            session["status"] = "active"
        failed_operation = output.end_reason == "technical_failure" and not stop_completed
        session["operation"] = {"client_request_id": pending_finish_id if stop_completed else payload["client_request_id"],
                                 "status": "succeeded" if stop_completed or not failed_operation else "failed",
                                 "attempts": lifecycle.calls_used,
                                 **({"error": output.end_reason} if failed_operation else {})}
        persist(session, expected)
        if sid in app.state.stop_flags and session.get("status") != "finished":
            # A stop can arrive after the earlier completion check but before
            # persist. The local flag is set before its DB write; reservation
            # checks prevent a model call while completing this stop.
            pending_finish_id = session.get("stop_operation_id") or app.state.stop_request_ids.get(sid)
            session["stop_requested"], session["stop_operation_id"] = True, pending_finish_id
            service.finish(session, lifecycle, "participant_stop")
            session["operation"] = {"client_request_id": pending_finish_id, "status": "succeeded", "attempts": lifecycle.calls_used}
            persist(session, session["revision"])
            stop_completed = True
        result = public_session(session)
        repo.save_operation(payload["client_request_id"], sid, operation_digest(sid, "messages", payload),
                            "failed" if failed_operation else "succeeded", result)
        if stop_completed and pending_finish_id:
            stop_operation = repo.get_operation(pending_finish_id)
            if stop_operation:
                repo.save_operation(pending_finish_id, sid, stop_operation["digest"], "succeeded", result)
            app.state.stop_flags.discard(sid)
            app.state.stop_request_ids.pop(sid, None)
        lock.release()
        return result

    @app.post("/api/v1/sessions/{sid}/finish")
    def finish(sid: str, payload: FinishRequest, request: Request):
        payload = payload.model_dump()
        request.state.client_request_id = payload.get("client_request_id")
        session = repo.get_session(sid)
        if session is None: raise KeyError("session not found")
        expected = payload["expected_revision"]
        prior = repo.get_operation(payload["client_request_id"])
        if prior:
            digest = operation_digest(sid, "finish", payload)
            if prior["digest"] != digest:
                raise RequestConflict("client_request_id was reused with different content")
            if prior["status"] == "succeeded" and prior["payload"]:
                return JSONResponse(status_code=200, content=json.loads(prior["payload"]))
            if prior["status"] == "processing":
                return JSONResponse(status_code=202, content=public_session(session))
            if prior["status"] in {"failed", "interrupted"}:
                if not payload.get("retry"):
                    raise OperationInProgress(prior["status"])
                assert_runtime_matches(session)
                start_operation(sid, "finish", payload)
            else:
                raise OperationInProgress(prior["status"])
        else:
            if session["revision"] != expected: raise RevisionConflict(session["revision"])
            if session["status"] == "finished": raise RuntimeError("session_finished")
            assert_runtime_matches(session)
            replay = start_operation(sid, "finish", payload)
            if replay is not None: return replay
        lock = app.state.session_locks.setdefault(sid, threading.Lock())
        if not lock.acquire(blocking=False):
            app.state.stop_flags.add(sid)
            app.state.stop_request_ids[sid] = payload["client_request_id"]
            session, was_processing = repo.mark_stop(sid, payload["client_request_id"])
            if was_processing:
                return JSONResponse(status_code=202, content=public_session(session))
            # The message may have finished between the failed lock acquisition
            # and this atomic read. Complete this stop after its short cleanup.
            lock.acquire()
            session = repo.get_session(sid)
            if session.get("status") == "finished":
                result = public_session(session)
                repo.save_operation(payload["client_request_id"], sid, operation_digest(sid, "finish", payload), "succeeded", result)
                app.state.stop_flags.discard(sid)
                app.state.stop_request_ids.pop(sid, None)
                lock.release()
                return result
        if prior and prior["status"] in {"failed", "interrupted"}:
            service.lifecycles.pop(sid, None)
        lifecycle = lifecycle_for(session)
        try:
            summary = service.finish(session, lifecycle, payload.get("reason", "participant_stop"))
        except Exception:
            session["summary_status"] = "failed"; session["summary_error"] = "model_failure"
            session["status"] = "finished"; session["end_reason"] = payload.get("reason", "participant_stop")
            session["engine_calls"], session["engine_rounds"] = lifecycle.calls_used, lifecycle.rounds_used
            session["operation"] = {"client_request_id": payload["client_request_id"], "status": "failed", "attempts": lifecycle.calls_used, "error": "model_error"}
            persist(session, expected)
            repo.save_operation(payload["client_request_id"], sid, operation_digest(sid, "finish", payload), "failed", public_session(session))
            lock.release()
            raise RuntimeError("model_error")
        session["operation"] = {"client_request_id": payload["client_request_id"], "status": "succeeded", "attempts": lifecycle.calls_used}
        session["engine_calls"], session["engine_rounds"] = lifecycle.calls_used, lifecycle.rounds_used
        persist(session, expected)
        if summary is not None: repo.add_artifact("summaries", summary["summary_id"], sid, summary)
        result = public_session(session)
        repo.save_operation(payload["client_request_id"], sid, operation_digest(sid, "finish", payload), "succeeded", result)
        lock.release()
        return result

    @app.get("/api/v1/sessions/{sid}/handoff")
    def handoff(sid: str):
        session = repo.get_session(sid)
        if session is None: raise KeyError("session not found")
        return {"session": public_session(session), "summary": session["summary"], "reviews": session["reviews"]}

    @app.post("/api/v1/sessions/{sid}/reviews", status_code=201)
    def review(sid: str, payload: ReviewRequest, request: Request):
        payload = payload.model_dump()
        request.state.client_request_id = payload.get("client_request_id")
        session = repo.get_session(sid)
        if session is None: raise KeyError("session not found")
        prior = repo.get_operation(payload["client_request_id"])
        expected = payload["expected_revision"]
        if session["status"] in {"processing", "stop_requested"}:
            raise OperationInProgress("session processing")
        if prior:
            digest = operation_digest(sid, "reviews", payload)
            if prior["digest"] != digest: raise RequestConflict("client_request_id was reused with different content")
            if prior["status"] == "succeeded" and prior["payload"]:
                return json.loads(prior["payload"])
            if prior["status"] not in {"failed", "interrupted", "processing"}:
                raise OperationInProgress(prior["status"])
        else:
            if session["revision"] != expected: raise RevisionConflict(session["revision"])
            if payload["session_revision"] > session["revision"]: raise ValueError("review session_revision is from the future")
            summary = session["summary"]
            if payload["based_on_summary"] is not None and (not summary or payload["based_on_summary"] != summary["summary_id"]):
                raise ValueError("based_on_summary does not belong to this session")
        item = {"review_id": str(uuid.uuid4()), "session_id": sid, "session_revision": payload["session_revision"],
                "based_on_summary": payload.get("based_on_summary"), "text": payload["text"], "created_at": now()}
        session["reviews"].append(item)
        session["operation"] = {"client_request_id": payload["client_request_id"], "status": "succeeded", "attempts": 0}
        session["revision"] += 1; session["updated_at"] = now()
        digest = operation_digest(sid, "reviews", payload)
        repo.save_review_revision(session, expected, item, payload["client_request_id"], digest)
        return item

    @app.get("/api/v1/sessions/{sid}/export")
    def export(sid: str):
        session = repo.get_session(sid)
        if session is None: raise KeyError("session not found")
        return {"session": public_session(session), "summary": session["summary"], "reviews": session["reviews"]}
    return app
