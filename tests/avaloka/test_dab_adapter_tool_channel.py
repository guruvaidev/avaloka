"""The DAB adapter end to end, with stand-ins for DAB's tools and a real subprocess."""
import importlib.util
import json
import subprocess
import sys
import types
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


def _fake_dab(monkeypatch, mongo_docs):
    class _Base:
        def __init__(self, log_path, name, **kw):
            self.log_path, self.name, self.kw = Path(log_path), name, kw

        def exec(self, args):
            try:
                return {"success": True, "result": self._exec(args)}
            except Exception as exc:  # DAB reports tool errors as results
                return {"success": False, "result": str(exc)}

        def get_spec(self):
            return {"type": "function", "function": {"name": self.name, "description": ""}}

    class ExecTool(_Base):
        def __init__(self, log_path, name, work_dir, timeout):
            super().__init__(log_path, name)
            self.work_dir, self.timeout = Path(work_dir), timeout
            self.artifact_log_path = str(self.log_path.parent / "artifacts.jsonl")

        def run_python(self, script):
            p = subprocess.run([sys.executable, "-c", script], cwd=self.work_dir, capture_output=True, text=True)
            return types.SimpleNamespace(exit_code=p.returncode, output=p.stdout + p.stderr, code_file="x")

    class QueryDBTool(_Base):
        def _exec(self, args):
            q = json.loads(args["query"])
            return mongo_docs[: q.get("limit", 5)]

    class ListDBTool(_Base):
        pass

    for name, cls in (("ExecTool", ExecTool), ("QueryDBTool", QueryDBTool), ("ListDBTool", ListDBTool)):
        mod = types.ModuleType(f"common_scaffold.tools.{name}")
        setattr(mod, name, cls)
        monkeypatch.setitem(sys.modules, f"common_scaffold.tools.{name}", mod)
    for name in ("common_scaffold", "common_scaffold.tools"):
        monkeypatch.setitem(sys.modules, name, types.ModuleType(name))


def _registry(monkeypatch, tmp_path, docs):
    _fake_dab(monkeypatch, docs)
    spec = importlib.util.spec_from_file_location("dab_adapter_uut", ROOT / "scripts" / "avaloka_dab_agent.py")
    adapter = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(adapter)
    monkeypatch.setattr(adapter, "_ensure_databases", lambda path: None)
    return adapter.DABToolRegistry(tmp_path / "db.yaml", tmp_path / "run", python_timeout_s=30,
                                   max_prompt_bytes=3000)


def test_a_large_query_result_is_data_in_the_next_step(monkeypatch, tmp_path):
    docs = [{"id": i, "note": "n" * 50} for i in range(4000)]
    reg = _registry(monkeypatch, tmp_path, docs)
    first = reg.execute("query_db", {"db_name": "d", "query": '{"collection": "c"}'}, call_id="call_1")
    assert first.success and "total_rows=4000" in first.content and len(first.content) < 8000
    code = f'import json\nrows = {first.result_key}\nprint("__RESULT__:")\nprint(json.dumps([len(rows), rows[-1]["id"]]))'
    second = reg.execute("execute_python", {"code": code}, call_id="call_2")
    assert second.success, second.content
    assert "[4000, 3999]" in second.content


def test_printed_output_reaches_the_model_and_errors_keep_their_traceback(monkeypatch, tmp_path):
    reg = _registry(monkeypatch, tmp_path, [])
    seen = reg.execute("execute_python", {"code": "print('debug', 41 + 1)"}, call_id="c1")
    assert seen.success and "debug 42" in seen.content
    failed = reg.execute("execute_python", {"code": "x = {}\nx['missing']"}, call_id="c2")
    assert not failed.success and "KeyError" in failed.content and "tool_code" in failed.content
