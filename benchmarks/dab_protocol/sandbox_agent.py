#!/usr/bin/env python3
"""The command the harness runs in place of the agent: it runs the agent, isolated.

``AVALOKA_DAB_AGENT_CMD`` points here. The harness's command adapter sends one
``dab-command-v2`` request on stdin and expects one JSON response on stdout; this
wrapper keeps both, and between them:

1. gives the agent a private scratch working directory (its logs go there, not into
   the dataset directory that holds earlier runs' answers),
2. runs the real agent command (``DAB_PROTOCOL_REAL_AGENT_CMD``) under the sandbox
   with a scrubbed environment,
3. copies the run's full trace (model and tool logs) next to the answer, and
4. points the response at the retained copy, so the answer and its trace stay together.

Configuration arrives through the environment, written by ``cell.py``:
``DAB_PROTOCOL_REAL_AGENT_CMD``, ``DAB_PROTOCOL_PROVIDER``, ``DAB_PROTOCOL_PROTECTED``
(a JSON file), ``DAB_PROTOCOL_SCRATCH``, ``DAB_PROTOCOL_TRACE_DIR``,
``DAB_PROTOCOL_ISOLATION`` (``required`` or ``none-for-test``).
"""

from __future__ import annotations

import json
import os
import shlex
import shutil
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from benchmarks.dab_protocol import sandbox  # noqa: E402


def _protected(spec_path: str) -> sandbox.Protected:
    spec = json.loads(Path(spec_path).read_text())
    return sandbox.Protected(
        dab_root=Path(spec["dab_root"]),
        deny_dirs=[Path(p) for p in spec.get("deny_dirs", [])],
        deny_files=[Path(p) for p in spec.get("deny_files", [])],
        allow_dirs=[Path(p) for p in spec.get("allow_dirs", [])])


def main() -> int:
    request = json.load(sys.stdin)
    env = os.environ
    command = shlex.split(env["DAB_PROTOCOL_REAL_AGENT_CMD"])
    provider = env.get("DAB_PROTOCOL_PROVIDER") or None
    isolation = env.get("DAB_PROTOCOL_ISOLATION", "required")
    scratch_root = Path(env["DAB_PROTOCOL_SCRATCH"])
    trace_root = Path(env["DAB_PROTOCOL_TRACE_DIR"])
    protected = _protected(env["DAB_PROTOCOL_PROTECTED"])

    run = request["run"]
    name = f"{run['dataset']}_query{run['query']}_run{run['trial']}_{os.getpid()}"
    scratch = scratch_root / name
    scratch.mkdir(parents=True, exist_ok=True)
    request["sources"]["working_directory"] = str(scratch)

    child_env = sandbox.scrub_env(env, provider)
    runner = sandbox.run_isolated
    if isolation == "none-for-test":
        runner = sandbox.run_unisolated
    elif isolation != "required":
        print(f"sandbox_agent: unknown isolation {isolation!r}", file=sys.stderr)
        return 3
    try:
        proc = runner(command, protected=protected, env=child_env, stdin=json.dumps(request),
                      cwd=scratch, workdir=scratch, timeout=None)
    except sandbox.SandboxUnavailable as exc:
        print(f"sandbox_agent: {exc}; refusing to run the agent unisolated", file=sys.stderr)
        return 3
    if proc.returncode:
        sys.stderr.write(proc.stderr[-4000:])
        return proc.returncode
    try:
        response = json.loads(proc.stdout)
    except ValueError:
        sys.stderr.write("sandbox_agent: the agent printed no JSON response\n" + proc.stderr[-2000:])
        return 4

    artifacts = response.setdefault("artifacts", {})
    keep = trace_root / f"{run['dataset']}_query{run['query']}_run{run['trial']}"
    run_dir = artifacts.get("run_dir")
    if run_dir and Path(run_dir).is_dir():
        if keep.exists():                 # a retried trial: the failed run's trace is evidence, keep it
            n = 1
            while keep.with_name(f"{keep.name}.superseded-{n}").exists():
                n += 1
            keep.rename(keep.with_name(f"{keep.name}.superseded-{n}"))
        shutil.copytree(run_dir, keep)
        for key, fname in (("model_log", "model_calls.jsonl"), ("tool_log", "tool_calls.jsonl")):
            if (keep / fname).is_file():
                artifacts[key] = str(keep / fname)
        artifacts["run_dir"] = str(keep)
        artifacts["trace_retained"] = True
    else:
        artifacts["trace_retained"] = False
    artifacts["isolation"] = {"mode": isolation,
                              "sandbox": sandbox.sandbox_kind() if isolation == "required" else None}
    json.dump(response, sys.stdout)
    sys.stdout.write("\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
