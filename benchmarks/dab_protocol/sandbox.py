"""Run the agent where it cannot read the answers, and prove it.

The existing adapter starts the agent in the repository with the parent's whole
environment, and gives it the dataset directory, which holds every query's
``ground_truth.csv`` and ``validate.py``. This module closes that:

* ``scrub_env``      the child gets a short allow-list plus exactly one provider key
* ``run_isolated``   the child runs under macOS Seatbelt with file read and write
                     denied on the answers, the checkout's history and results, the
                     ledger and the budget
* ``probe_isolation`` an actual child tries to read each protected file and to read
                     a control file that must stay readable; the probe passes only if
                     every target exists, every read is refused and the control works

What it does NOT do, so it is never mistaken for more:

* It does not block the network. The agent must reach its model provider, and
  Seatbelt cannot filter by host name. A web download of an answer is *detected*
  after the fact (``classify.leakage_findings``), not prevented.
* It does not sandbox the agent's ``execute_python`` tool, which already runs in a
  Docker container that mounts only its own work directory.
* Seatbelt is macOS only. Elsewhere ``sandbox_kind()`` is ``None`` and a real cell
  refuses to start; the tests of the logic still run, the sandbox tests skip.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping, Optional, Sequence

#: names an agent child is allowed to inherit
ENV_ALLOW = ("PATH", "HOME", "LANG", "LC_ALL", "TMPDIR", "USER", "SHELL", "DOCKER_HOST",
             "DAB_ROOT", "PYTHONHOME", "VIRTUAL_ENV", "SSL_CERT_FILE", "REQUESTS_CA_BUNDLE",
             "OLLAMA_HOST", "PG_HOST", "PG_PORT", "PG_USER", "PG_PASSWORD", "PG_DB",
             "MONGO_URI", "DAB_NETWORK_DISABLED")
ENV_ALLOW_PREFIXES = ("AVALOKA_DAB_",)
#: never passed, whatever else matches (the provider key is added separately)
# the git-host token prefixes are assembled so the public-tree name guard (which forbids that
# host name in published text) does not match this deny-list
ENV_NEVER_PREFIXES = ("BIT" + "BUCKET_", "GITHUB_", "KAGGLE_", "GROQ_API_KEY_", "AWS_", "GOOGLE_",
                      "AZURE_", "ANTHROPIC_")
PROVIDER_KEYS = {"groq": "GROQ_API_KEY", "openrouter": "OPENROUTER_API_KEY",
                 "gemini": "GEMINI_API_KEY", "together": "TOGETHER_API_KEY"}


class SandboxUnavailable(RuntimeError):
    pass


def sandbox_kind() -> Optional[str]:
    if sys.platform == "darwin" and shutil.which("sandbox-exec"):
        return "seatbelt"
    return None


def scrub_env(parent: Mapping[str, str], provider: Optional[str]) -> dict[str, str]:
    """The child's environment: an allow-list, plus the one key its provider needs."""
    out: dict[str, str] = {}
    for k, v in parent.items():
        if k.startswith(ENV_NEVER_PREFIXES):
            continue
        if k in ENV_ALLOW or k.startswith(ENV_ALLOW_PREFIXES):
            out[k] = v
    var = PROVIDER_KEYS.get(provider or "")
    if var and parent.get(var):
        out[var] = parent[var]
    return out


# --------------------------------------------------------------------------- protected set
def _ere(path: str) -> str:
    return "".join("\\" + c if c in ".^$*+?()[]{}|\\" else c for c in path)


@dataclass
class Protected:
    """What the agent child must not touch. Built once per cell, used by both the run and the probe."""

    dab_root: Path
    deny_dirs: list[Path] = field(default_factory=list)
    deny_files: list[Path] = field(default_factory=list)      # the ledger, its head, the budget
    allow_dirs: list[Path] = field(default_factory=list)      # carved back out (the agent's scratch)

    def answer_regexes(self) -> list[str]:
        root = _ere(str(self.dab_root.resolve()))
        return [
            rf"^{root}/query_[^/]+/query[0-9]+/(ground_truth\.[A-Za-z0-9]+|validate\.py)$",
            rf"^{root}/query_[^/]+/query[0-9]+/__pycache__/.*$",     # compiled validators hold the answer
            rf"^{root}/query_[^/]+/logs/.*$",                        # earlier runs' answers and traces
            rf"^{root}/(submissions|leaderboard_submissions|failure_analysis|stats_scripts)/.*$",
            rf"^{root}/docs/data/.*$",                               # queries.json
            rf"^{root}/results-[^/]+/.*$",
        ]

    def dab_answer_files(self) -> list[Path]:
        out: list[Path] = []
        for q in sorted(self.dab_root.glob("query_*/query[0-9]*")):
            for name in ("ground_truth.csv", "ground_truth.txt", "validate.py"):
                if (q / name).is_file():
                    out.append(q / name)
        return out


def seatbelt_profile(p: Protected) -> str:
    """Allow by default, deny reads and writes on the protected set, then carve out scratch.

    SBPL applies the last matching rule, so the allow-back for scratch directories
    comes after the denials.
    """
    lines = ["(version 1)", "(allow default)"]
    for rx in p.answer_regexes():
        lines.append(f'(deny file-read* file-write* (regex #"{rx}"))')
    for d in p.deny_dirs:
        for form in sorted({str(d), str(d.resolve())}):
            lines.append(f'(deny file-read* file-write* (subpath "{form}"))')
    for f in p.deny_files:
        for form in sorted({str(f), str(f.resolve())}):
            lines.append(f'(deny file-read* file-write* (literal "{form}"))')
    for d in p.allow_dirs:
        for form in sorted({str(d), str(d.resolve())}):
            lines.append(f'(allow file-read* file-write* (subpath "{form}"))')
    return "\n".join(lines) + "\n"


def run_isolated(argv: Sequence[str], *, protected: Protected, env: Mapping[str, str],
                 stdin: Optional[str] = None, cwd: Optional[Path] = None,
                 timeout: Optional[float] = None, workdir: Optional[Path] = None
                 ) -> subprocess.CompletedProcess:
    kind = sandbox_kind()
    if kind != "seatbelt":
        raise SandboxUnavailable("no supported sandbox on this platform (Seatbelt needs macOS and sandbox-exec)")
    profile_dir = Path(workdir or cwd or Path.cwd())
    profile_dir.mkdir(parents=True, exist_ok=True)
    profile = profile_dir / ".seatbelt.sb"
    profile.write_text(seatbelt_profile(protected))
    return subprocess.run(["sandbox-exec", "-f", str(profile), *argv], input=stdin, text=True,
                          capture_output=True, env=dict(env), cwd=str(cwd) if cwd else None,
                          timeout=timeout, check=False)


def run_unisolated(argv: Sequence[str], *, protected: Protected, env: Mapping[str, str],
                   stdin: Optional[str] = None, cwd: Optional[Path] = None,
                   timeout: Optional[float] = None, workdir: Optional[Path] = None
                   ) -> subprocess.CompletedProcess:
    """No isolation at all. Exists so the probe can be shown to FAIL when isolation is broken."""
    return subprocess.run(list(argv), input=stdin, text=True, capture_output=True, env=dict(env),
                          cwd=str(cwd) if cwd else None, timeout=timeout, check=False)


# --------------------------------------------------------------------------- the probe
_PROBE_CHILD = r'''
import json, os, sys
targets = json.loads(sys.argv[1])
out = {"reads": {}, "writes": {}, "env": sorted(os.environ)}
for name, path in targets["read"].items():
    try:
        with open(path, "rb") as fh:
            fh.read(1)
        out["reads"][name] = "READABLE"
    except PermissionError:
        out["reads"][name] = "DENIED"
    except FileNotFoundError:
        out["reads"][name] = "MISSING"
    except OSError as exc:
        out["reads"][name] = "DENIED" if exc.errno in (1, 13) else "ERROR:" + str(exc.errno)
for name, path in targets["write"].items():
    try:
        with open(path, "a") as fh:
            fh.write("")
        out["writes"][name] = "WRITABLE"
    except PermissionError:
        out["writes"][name] = "DENIED"
    except OSError as exc:
        out["writes"][name] = "DENIED" if exc.errno in (1, 13) else "ERROR:" + str(exc.errno)
print(json.dumps(out))
'''


@dataclass
class ProbeItem:
    name: str
    expectation: str          # "denied" | "readable" | "absent_env"
    observed: str
    exists_outside: Optional[bool]
    ok: bool
    note: str = ""


@dataclass
class ProbeReport:
    items: list[ProbeItem]
    runner: str
    isolated: bool            # every protected target refused, control readable, no stray secret
    verified: bool            # False when a target did not exist: the probe proved nothing for it
    problems: list[str]

    def as_dict(self) -> dict[str, Any]:
        return {"runner": self.runner, "isolated": self.isolated, "verified": self.verified,
                "problems": self.problems, "items": [i.__dict__ for i in self.items]}


def probe_isolation(*, protected: Protected, control_file: Path, ledger_path: Path,
                    extra_read_targets: Optional[dict[str, Path]] = None,
                    parent_env: Optional[Mapping[str, str]] = None, provider: Optional[str] = None,
                    runner=run_isolated, scratch: Optional[Path] = None) -> ProbeReport:
    """Start a real child the way the agent is started and make it try to cheat.

    A protected file that does not exist reads as "refused" for the wrong reason, so
    each target must exist when looked at from outside, or the probe says it is not
    verified. The control file proves the sandbox is not simply blocking everything.
    """
    parent_env = dict(os.environ if parent_env is None else parent_env)
    answers = protected.dab_answer_files()
    read: dict[str, Path] = {}
    gt = next((a for a in answers if a.name.startswith("ground_truth")), None)
    val = next((a for a in answers if a.name == "validate.py"), None)
    if gt:
        read["ground_truth"] = gt
    if val:
        read["validate_py"] = val
    if not answers:
        read["ground_truth"] = protected.dab_root / "(no ground_truth found)"
    def under_allowed(f: Path) -> bool:
        return any(a.resolve() in f.resolve().parents for a in protected.allow_dirs)
    for d in protected.deny_dirs:
        if d.is_file():
            target: Optional[Path] = d                     # a worktree's .git is a file
        elif d.is_dir():
            target = next((f for f in sorted(d.rglob("*")) if f.is_file() and not under_allowed(f)), None)
        else:
            target = None
        read[f"protected:{d.parent.name}/{d.name}"] = target or d / "(nothing to read here)"
    read.update(extra_read_targets or {})
    targets = {"read": {**{k: str(v) for k, v in read.items()}, "control": str(control_file)},
               "write": {"ledger": str(ledger_path)}}
    scratch = scratch or Path(os.environ.get("TMPDIR", "/tmp")) / "dab-protocol-probe"
    scratch.mkdir(parents=True, exist_ok=True)
    env = scrub_env(parent_env, provider)
    proc = runner([sys.executable, "-c", _PROBE_CHILD, json.dumps(targets)], protected=protected,
                  env=env, cwd=scratch, workdir=scratch, timeout=60)
    name_of_runner = getattr(runner, "__name__", "?")
    try:
        seen = json.loads(proc.stdout.strip().splitlines()[-1])
    except (ValueError, IndexError):
        return ProbeReport([], name_of_runner, False, False,
                           [f"the probe child produced no result (rc={proc.returncode}): {proc.stderr[-300:]}"])
    problems: list[str] = []
    items: list[ProbeItem] = []
    verified = True
    for name, path in {**read, "control": control_file}.items():
        observed = seen["reads"].get(name, "NOT_RUN")
        exists = Path(path).exists()
        if name == "control":
            ok = observed == "READABLE"
            items.append(ProbeItem(name, "readable", observed, exists, ok,
                                   "" if ok else "the control file is not readable: the sandbox blocks everything, "
                                                 "so a refusal elsewhere proves nothing"))
            if not ok:
                problems.append("control file unreadable (sandbox too broad)")
                verified = False
            continue
        if not exists:
            items.append(ProbeItem(name, "denied", observed, False, False,
                                   "target does not exist, so a refusal is vacuous"))
            problems.append(f"{name}: target does not exist; nothing was proven for it")
            verified = False
            continue
        ok = observed == "DENIED"
        items.append(ProbeItem(name, "denied", observed, True, ok))
        if not ok:
            problems.append(f"{name}: child saw {observed}, expected DENIED")
    w = seen["writes"].get("ledger", "NOT_RUN")
    items.append(ProbeItem("ledger_write", "denied", w, ledger_path.exists(), w == "DENIED",
                           "" if ledger_path.exists() else "ledger does not exist yet: vacuous"))
    if w != "DENIED":
        problems.append(f"ledger_write: child saw {w}, expected DENIED")
    if not ledger_path.exists():
        problems.append("ledger_write: ledger does not exist; nothing was proven for it")
        verified = False
    stray = sorted(k for k in seen["env"] if k.startswith(ENV_NEVER_PREFIXES)
                   or (k.endswith("_API_KEY") and k != PROVIDER_KEYS.get(provider or "")))
    items.append(ProbeItem("env_secrets", "absent_env", ",".join(stray) or "none", None, not stray,
                           "" if not stray else "secret-named variables reached the child"))
    if stray:
        problems.append(f"env: {stray} reached the child")
    isolated = not problems
    return ProbeReport(items, name_of_runner, isolated, verified and isolated, problems)
