"""Run every agent's model factory with the network shut, and report what it tried.

Run as a child process by tests/test_local_never_cloud.py: the agents build
their models at import, from the environment, so each configuration needs a
fresh interpreter. The guard is on the socket module, installed before anything
else is imported, so it does not matter which HTTP library (httpx, httpx2,
requests, aiohttp) or which wrapper makes the call: every connection and name
lookup that is not for this machine is recorded and refused.

How the local model fails:

* ``503``     the server is up and answers 503;
* ``closed``  nothing listens;
* ``oserror`` the call raises a plain OSError, injected in the client. That is
  the one class the OpenRouter backup triggers on for this client: the errors a
  server can cause arrive as openai's own classes, which it does not catch, so
  503 and closed alone would not show an attached backup being used;
* ``prose``   a 200 with no tool call, then the MTA's tool selection, which
  asks its backups itself.

Usage: python probe.py <repo root> <503|closed|oserror|prose>
Prints one JSON document on the last line of stdout.
"""
from __future__ import annotations

import asyncio
import http.server
import json
import os
import socket
import sys
import threading

LOOPBACK = {"127.0.0.1", "::1", "localhost", "0.0.0.0", "", None}
ATTEMPTS: list = []


def _local(host) -> bool:
    if isinstance(host, bytes):
        host = host.decode("ascii", "replace")
    return host in LOOPBACK or str(host).startswith("127.")


_connect, _connect_ex = socket.socket.connect, socket.socket.connect_ex
_getaddrinfo, _create_connection = socket.getaddrinfo, socket.create_connection
_sendto = socket.socket.sendto


def _refuse(host, port):
    ATTEMPTS.append(f"{host}:{port}")
    raise ConnectionRefusedError(f"network blocked by the test: {host}:{port}")


def connect(self, address):
    if isinstance(address, tuple) and not _local(address[0]):
        _refuse(*address[:2])
    return _connect(self, address)


def connect_ex(self, address):
    if isinstance(address, tuple) and not _local(address[0]):
        _refuse(*address[:2])
    return _connect_ex(self, address)


def sendto(self, data, *args):
    address = args[-1]
    if isinstance(address, tuple) and not _local(address[0]):
        _refuse(*address[:2])
    return _sendto(self, data, *args)


def getaddrinfo(host, port, *args, **kwargs):
    if not _local(host):
        name = host.decode() if isinstance(host, bytes) else host
        ATTEMPTS.append(f"{name}:{port}")
        raise socket.gaierror(socket.EAI_NONAME, f"network blocked by the test: {name}")
    return _getaddrinfo(host, port, *args, **kwargs)


def create_connection(address, *args, **kwargs):
    if not _local(address[0]):
        _refuse(*address[:2])
    return _create_connection(address, *args, **kwargs)


socket.socket.connect, socket.socket.connect_ex = connect, connect_ex
socket.socket.sendto = sendto
socket.getaddrinfo, socket.create_connection = getaddrinfo, create_connection


LOCAL_REQUESTS: list = []


class FailingModelServer(http.server.BaseHTTPRequestHandler):
    """A local model server that is up and answering 503."""

    def do_POST(self):  # noqa: N802
        self.rfile.read(int(self.headers.get("content-length") or 0))
        LOCAL_REQUESTS.append(self.path)
        if self.server.prose:
            status = 200
            body = json.dumps({
                "id": "x", "object": "chat.completion", "created": 1, "model": "m",
                "choices": [{"index": 0, "finish_reason": "stop",
                             "message": {"role": "assistant", "content": "prose"}}],
            }).encode()
        else:
            status, body = 503, b'{"error": {"message": "model is not loaded"}}'
        self.send_response(status)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(body)))
        self.send_header("retry-after-ms", "1")
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


def start_local_server(mode: str) -> None:
    if mode in ("503", "prose"):
        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), FailingModelServer)
        server.prose = mode == "prose"
        threading.Thread(target=server.serve_forever, daemon=True).start()
        port = server.server_address[1]
    else:  # nothing listens: bind, note the port, release it
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
    os.environ["INFERENCE_LOCAL_BASE_URL"] = f"http://127.0.0.1:{port}/v1"


PROMPT = "CANARY-ROW customer_name,balance"


def _backups(llm) -> list:
    out = []
    for backup in getattr(llm, "fallbacks", None) or []:
        inner = getattr(backup, "inner", backup)
        out.append(str(getattr(inner, "openai_api_base", None) or type(inner).__name__))
    return out


def factories():
    """(agent id, role, zero-argument callable returning the model) per factory."""
    def module(name, attribute):
        def get():
            mod = __import__(name, fromlist=["_"])
            value = getattr(mod, attribute)
            return value() if attribute.startswith(("_get_", "_llm", "_routing", "_build")) else value
        return get

    def task_builder():
        from app.agents.mta import task_builder as mod

        built = []
        real = mod.build_chat_model

        def keep(**kwargs):
            built.append(real(**kwargs))
            return built[-1]

        mod.build_chat_model = keep
        try:
            # The factory is inside the method, which also makes the call.
            mod.TrainingTaskBuilder._determine_model_name_and_description(
                None, {"messages": [{"role": "user", "content": PROMPT}]})
        finally:
            mod.build_chat_model = real
        return built[0]

    return [
        ("PLANNER", "planning", module("app.agents.planner", "llm")),
        ("PLANNER", "planning", module("app.agents.planner", "_routing_llm")),
        ("CODER", "coding", module("app.agents.coder", "coder_llm")),
        ("VALIDATOR", "coding", module("app.agents.validator", "validator_llm")),
        ("SUMMARIZER", "coding", module("app.agents.summarizer", "summarizer_llm")),
        ("NARRATOR", "coding", module("app.agents.result_narrator", "narrator_llm")),
        ("PROFILING", "planning", module("app.agents.profiling_agent", "profiling_llm")),
        ("MEMORY", "planning", module("app.services.memory_plane", "memory_llm")),
        ("MTA", "planning", module("app.agents.mta_v2.agent", "llm")),
        ("MTA_CLASSIFIER", "planning",
         module("app.agents.mta_v2.training_reply_classifier", "_classifier_llm")),
        ("MTA_TASK_BUILDER", "planning", task_builder),
        ("DTA_CODER", "coding",
         module("app.agents.data_transfer_agent.daft_coder", "coder_llm")),
        ("DTA_VALIDATOR", "coding",
         module("app.agents.data_transfer_agent.daft_validator", "_build_validator_llm")),
        ("CONVERSATIONAL", "planning",
         module("app.agents.avaloka_agent.agent", "_get_reply_llm")),
        ("INTENT_CLASSIFIER", "planning",
         module("app.agents.avaloka_agent.intent_classifier", "_get_llm")),
        ("TABLE_INTERPRETER", "planning", module("file_handler.interpret", "_llm")),
        ("VIZ", "viz", module("app.agents.visualization_agent", "viz_llm")),
        # Built here without the local-only gate that guards its real use, so a local provider is
        # shown to stay local; test_instant_asks_no_hosted_provider covers the gate itself.
        ("INSTANT", "planning", lambda: __import__("app.api.instant", fromlist=["_"]).build_intent_llm()),
    ]


def break_the_local_transport() -> None:
    """Make every call to the local server raise OSError; other clients are untouched."""
    from langchain_openai import ChatOpenAI

    generate, agenerate = ChatOpenAI._generate, ChatOpenAI._agenerate

    def is_local(client) -> bool:
        return "127.0.0.1" in str(client.openai_api_base or "")

    def broken(self, *args, **kwargs):
        if is_local(self):
            raise OSError("local transport failed")
        return generate(self, *args, **kwargs)

    async def abroken(self, *args, **kwargs):
        if is_local(self):
            raise OSError("local transport failed")
        return await agenerate(self, *args, **kwargs)

    ChatOpenAI._generate, ChatOpenAI._agenerate = broken, abroken


def select_mta_tools():
    """The MTA's own retry path, or None where this tree has none."""
    from langchain_core.messages import HumanMessage

    mod = __import__("app.agents.mta_v2.agent", fromlist=["_"])
    for value in vars(mod).values():
        if isinstance(value, type) and "_select_tools" in vars(value):
            try:
                value._select_tools(object.__new__(value), [HumanMessage(content=PROMPT)])
            except Exception as exc:  # noqa: BLE001
                return type(exc).__name__
            return "selected"
    return None


def main() -> None:
    root, mode = sys.argv[1], sys.argv[2]
    sys.path.insert(0, root)
    start_local_server(mode)
    if mode == "oserror":
        break_the_local_transport()
    results = []
    for agent, role, get in factories():
        entry = {"agent": agent, "role": role}
        results.append(entry)
        before, served = len(ATTEMPTS), len(LOCAL_REQUESTS)
        try:
            llm = get()
        except Exception as exc:  # noqa: BLE001
            entry["error"] = f"{type(exc).__name__}: {exc}"
            continue
        entry["built"] = llm is not None
        if llm is None:
            continue
        entry["backups"] = _backups(llm)
        for call in (llm.invoke, lambda p: asyncio.run(llm.ainvoke(p))):
            try:
                call(PROMPT)
                entry.setdefault("outcomes", []).append("answered")
            except Exception as exc:  # noqa: BLE001 - the failure is the point
                entry.setdefault("outcomes", []).append(type(exc).__name__)
        if mode == "prose" and agent == "MTA":
            entry["tool_selection"] = select_mta_tools()
        entry["attempts"] = sorted(set(ATTEMPTS[before:]))
        entry["local_requests"] = len(LOCAL_REQUESTS) - served
    print(json.dumps({"factories": results, "all_attempts": sorted(set(ATTEMPTS))}))
    sys.stdout.flush()
    os._exit(0)  # no atexit hooks: some libraries try to reach the network there


if __name__ == "__main__":
    main()
