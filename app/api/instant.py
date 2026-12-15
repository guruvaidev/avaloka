"""/api/instant: Instant Analysis, one question about one uploaded file.

    POST /api/instant                       {dataset_id, question, clarify?} -> the run's id
    GET  /api/instant/{run_id}              the run: verdict, report, links
    GET  /api/instant/{run_id}/export.html  the self-contained interactive report
    GET  /api/instant/{run_id}/report.md    the same report as Markdown
    GET  /api/instant/{run_id}/notebook.ipynb  the notebook that reproduces it

The recipe library does the work (``avaloka.recipes.ask``): code computes every
number, a recipe is chosen by rules first, and a model is consulted only when
the rules are unsure and only if the inference provider runs on hardware the
deployment owns (``serves_locally``). Even then it sees the question and the
column names and roles, never a row. A hosted provider is never asked.

A run is one JSON object (and one notebook) under ``instant/<user hash>/`` in
the same blob store the uploads use (S3-compatible, GCS or Azure; the API runs
as several pods, so a pod-local file would 404 on the next request and vanish
on a restart). Another user's run id is simply unknown to you. Only a
single-process development install, whose blob store is a local directory, keeps
runs on local disk. Wired in app/api/server.py:

    app.include_router(build_router(_resolve_user_id, _uploaded_dataset_path))
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import re
import tempfile
import uuid
from pathlib import Path
from typing import Any, Awaitable, Callable, Dict, Optional

from fastapi import APIRouter, HTTPException, Request, Response, status
from pydantic import BaseModel, Field

logger = logging.getLogger(__name__)

MAX_QUESTION_CHARS = 1000
_RUN_ID = re.compile(r"^[0-9a-f]{32}$")

UserResolver = Callable[[Request], Optional[str]]
DatasetPath = Callable[[str, str], Awaitable[Optional[str]]]

NOT_AVAILABLE = ("Instant Analysis needs the analysis libraries (DuckDB, SciPy, statsmodels), which are not "
                 "installed on this server.")


class ClarifyIn(BaseModel):
    parameter: str = Field(..., min_length=1, max_length=64)
    option: str = Field(..., min_length=1, max_length=256)


class InstantAskIn(BaseModel):
    dataset_id: str = Field(..., min_length=1, max_length=200)
    question: str = Field(..., min_length=1, max_length=MAX_QUESTION_CHARS)
    clarify: Optional[ClarifyIn] = None


def _prefix(user_id: str) -> str:
    return "instant/" + hashlib.sha256(user_id.encode()).hexdigest()[:32]


def _default_store() -> Any:
    """The app's blob store; a local directory only when none is configured (single-process dev)."""
    from app.services import storage_service

    if storage_service.blob_store is not None:
        return storage_service.blob_store
    from app.services.storage_service import LocalBlobStore

    base = os.environ.get("AVALOKA_INSTANT_DIR") or os.path.join(tempfile.gettempdir(), "avaloka-instant")
    return LocalBlobStore(base)


def _put(store: Any, key: str, data: bytes) -> None:
    with tempfile.TemporaryDirectory() as d:
        src = Path(d) / "obj"
        src.write_bytes(data)
        store.put_file(src, key)


def _get(store: Any, key: str) -> Optional[bytes]:
    with tempfile.TemporaryDirectory() as d:
        dest = Path(d) / "obj"
        try:
            store.get_file(key, dest)
            return dest.read_bytes()
        except Exception:  # missing object, or a store that cannot be reached: either way, no such run
            return None


class _ModelClient:
    """The recipe library's IntentClient over the app's chat model, local providers only."""

    def __init__(self, llm: Any) -> None:
        self._llm = llm

    def complete(self, system: str, prompt: str, *, max_tokens: int = 300) -> Optional[str]:
        try:
            reply = self._llm.invoke([("system", system), ("user", prompt)], max_tokens=max_tokens)
        except Exception:
            logger.warning("[instant] intent model call failed", exc_info=True)
            return None
        content = getattr(reply, "content", reply)
        return content if isinstance(content, str) else None


def build_intent_llm() -> Any:
    """The chat model that breaks a tie between recipes (agent INSTANT, the small tier).

    Built through the one model factory, so the provider, its model and its fallbacks are the
    deployment's. Callers must not use it unless the provider serves locally
    (:func:`default_intent_client` is the gate)."""
    from app.core import inference
    from app.core.model_config import resolve as resolve_model

    return inference.build_chat_model(role="planning", agent="INSTANT", groq_model=resolve_model("instant"),
                                      groq_api_key=(os.environ.get("GROQ_API_KEY_PLANNING_AGENT") or os.environ.get("GROQ_API_KEY")),
                                      tier="small", temperature=0.0)


def default_intent_client() -> Optional[_ModelClient]:
    """A model client when, and only when, the provider serves on the deployment's own hardware."""
    if os.environ.get("AVALOKA_INSTANT_INTENT_MODEL", "auto").lower() in ("0", "off", "none"):
        return None
    try:
        from app.core import inference

        provider = inference.resolve_provider(role="planning", agent="INSTANT")
        if not inference.serves_locally(provider):
            return None
        llm = build_intent_llm()
    except Exception:
        logger.warning("[instant] no intent model available; using rules only", exc_info=True)
        return None
    return _ModelClient(llm) if llm is not None else None


def _record(run_id: str, dataset_id: str, question: str, result: Any) -> Dict[str, Any]:
    rec: Dict[str, Any] = {
        "run_id": run_id, "dataset_id": dataset_id, "question": question,
        "recipe": {"id": result.recipe_id, "version": result.version},
        "verdict": result.verdict.value,
    }
    if result.reason:
        rec["reason"] = result.reason
    if result.report is not None:
        rec["report"] = dict(result.report)
    if result.ask is not None:
        rec["ask"] = {"parameter": result.ask.parameter, "text": result.ask.text,
                      "options": list(result.ask.options)}
    if result.refusal is not None:
        rec["refusal"] = {"reason": result.refusal.reason, "text": result.refusal.text}
    return rec


def build_router(resolve_user_id: UserResolver, dataset_path: DatasetPath, *,
                 intent_client: Optional[Callable[[], Any]] = None,
                 blob_store: Optional[Callable[[], Any]] = None) -> APIRouter:
    router = APIRouter(prefix="/api/instant", tags=["instant"])
    make_client = intent_client or default_intent_client
    store = blob_store or _default_store

    def _user(request: Request) -> str:
        user_id = resolve_user_id(request)
        if not user_id:
            raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Missing or invalid auth token")
        return str(user_id)

    def _keys(user_id: str, run_id: str) -> tuple[str, str]:
        if not _RUN_ID.match(run_id):
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Unknown run")
        base = f"{_prefix(user_id)}/{run_id}"
        return base + ".json", base + ".ipynb"

    async def _load(user_id: str, run_id: str) -> Dict[str, Any]:
        raw = await asyncio.to_thread(_get, store(), _keys(user_id, run_id)[0])
        try:
            rec = json.loads(raw) if raw else None
        except ValueError:
            rec = None
        if not isinstance(rec, dict):
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Unknown run")
        return rec

    def _links(run_id: str, rec: Dict[str, Any], has_notebook: bool) -> Dict[str, str]:
        if "report" not in rec:
            return {}
        base = f"/api/instant/{run_id}"
        out = {"export_url": f"{base}/export.html", "markdown_url": f"{base}/report.md"}
        if has_notebook:
            out["notebook_url"] = f"{base}/notebook.ipynb"
        return out

    @router.post("")
    async def ask(request: Request, body: InstantAskIn) -> Dict[str, Any]:
        user_id = _user(request)
        question = body.question.strip()
        if not question:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Ask one question first.")
        path = await dataset_path(body.dataset_id, user_id)
        if not path:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Unknown dataset")
        try:
            from avaloka.recipes.ask import answer
            from avaloka.recipes.engine import missing_dependency
        except ImportError:
            raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, NOT_AVAILABLE)
        if missing_dependency():
            raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, NOT_AVAILABLE)
        clarify = body.clarify.model_dump() if body.clarify else None
        client = make_client()
        result, _intent = await asyncio.to_thread(
            lambda: answer(path, question, clarify=clarify, client=client))
        run_id = uuid.uuid4().hex
        rec = _record(run_id, body.dataset_id, question, result)
        jkey, nkey = _keys(user_id, run_id)
        try:
            await asyncio.to_thread(_put, store(), jkey, json.dumps(rec).encode())
            if result.notebook is not None:
                await asyncio.to_thread(_put, store(), nkey, json.dumps(result.notebook).encode())
        except Exception:
            logger.exception("[instant] could not store run %s", run_id)
            raise HTTPException(status.HTTP_500_INTERNAL_SERVER_ERROR, "The run could not be saved.")
        return {"status": "ready", "dataset_id": body.dataset_id, "question": question,
                "run_id": run_id, "recipe": result.recipe_id}

    @router.get("/{run_id}")
    async def get_run(request: Request, run_id: str) -> Dict[str, Any]:
        user_id = _user(request)
        rec = await _load(user_id, run_id)
        has_notebook = bool(rec.get("report")) and await asyncio.to_thread(_get, store(), _keys(user_id, run_id)[1]) is not None
        return {**rec, **_links(run_id, rec, has_notebook)}

    @router.get("/{run_id}/export.html")
    async def export_html(request: Request, run_id: str) -> Response:
        rec = await _load(_user(request), run_id)
        report = rec.get("report")
        if report is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "This run has no report")
        from avaloka.outcomes.render_html import ExportTooLarge, render_html
        try:
            html = await asyncio.to_thread(render_html, report)
        except ExportTooLarge:
            raise HTTPException(status.HTTP_413_REQUEST_ENTITY_TOO_LARGE, "This report is too large to export.")
        return Response(html, media_type="text/html; charset=utf-8",
                        headers={"Content-Disposition": f'attachment; filename="avaloka-{run_id[:8]}.html"'})

    @router.get("/{run_id}/report.md")
    async def export_md(request: Request, run_id: str) -> Response:
        rec = await _load(_user(request), run_id)
        report = rec.get("report")
        if report is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "This run has no report")
        from avaloka.outcomes.render_md import render_md
        return Response(render_md(report), media_type="text/markdown; charset=utf-8",
                        headers={"Content-Disposition": f'attachment; filename="avaloka-{run_id[:8]}.md"'})

    @router.get("/{run_id}/notebook.ipynb")
    async def export_notebook(request: Request, run_id: str) -> Response:
        user_id = _user(request)
        await _load(user_id, run_id)
        data = await asyncio.to_thread(_get, store(), _keys(user_id, run_id)[1])
        if data is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "This run has no notebook")
        return Response(data, media_type="application/x-ipynb+json",
                        headers={"Content-Disposition": f'attachment; filename="avaloka-{run_id[:8]}.ipynb"'})

    return router
