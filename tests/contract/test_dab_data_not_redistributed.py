"""We evaluate with DataAgentBench; we never ship it.

The benchmark's data, query text, ground truths and validators stay in a checkout
outside this repository. This guard fails if any of them is added to the tree.
Pure git/path assertion: it reads file names only.
"""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]

DATASETS = ("agnews", "bookreview", "crmarenapro", "DEPS_DEV_V1", "GITHUB_REPOS", "googlelocal",
            "music_brainz_20k", "PANCANCER_ATLAS", "PATENTS", "stockindex", "stockmarket", "yelp")

FORBIDDEN = {
    "a ground-truth file": re.compile(r"(^|/)ground_truth\.[A-Za-z0-9]+$"),
    "a DAB validator": re.compile(r"(^|/)validate\.py$"),
    "a DAB database description": re.compile(r"(^|/)db_description[^/]*\.txt$"),
    "a DAB database config": re.compile(r"(^|/)db_config\.yaml$"),
    "a DAB dataset or query directory": re.compile(r"(^|/)query_(%s)/" % "|".join(DATASETS)),
    "a DAB query file": re.compile(r"(^|/)query[0-9]+/query\.json$"),
    "a DAB database dump": re.compile(r"(^|/)query_dataset/"),
    "a database or dump file": re.compile(r"\.(db|duckdb|bson)$"),
    "a DAB submission or results folder": re.compile(r"(^|/)(leaderboard_submissions|results-[^/]+)/"),
}


def tracked() -> list[str]:
    try:
        out = subprocess.run(["git", "ls-files"], cwd=ROOT, capture_output=True, text=True, check=True)
    except (OSError, subprocess.CalledProcessError):
        pytest.skip("not a git work tree")
    return out.stdout.splitlines()


def violations(paths: list[str]) -> list[str]:
    return [f"{p}: {why}" for p in paths for why, rx in FORBIDDEN.items() if rx.search(p)]


def test_no_dab_data_or_answers_are_in_the_repository():
    assert violations(tracked()) == []


def test_the_guard_can_fail():
    bad = ["x/query_yelp/query1/ground_truth.csv", "a/validate.py", "d/db_description_withhint.txt",
           "q/query_dataset/yelp_user.db", "q/query3/query.json", "s/tracks.duckdb"]
    found = violations(bad)
    assert len(found) >= len(bad)
    assert violations(["benchmarks/dab_protocol/cell.py", "docs/benchmarks/2.0-vs-1.0.md"]) == []


# --- what the guard above cannot see: text inside files with ordinary names -----------
#
# DataAgentBench's query text and ground-truth values are the benchmark's property.
# Our own pass counts and failure categories are ours to publish; a copy of a query, or
# a record that carries one in its trajectory, is not. The questions are held here only
# as hashes (dab_question_fingerprints.json: one list of hashes per question, one hash per
# eight-word window of its normalised text), so this file does not itself publish them.
# A file is flagged when it carries at least MIN_WINDOWS windows of one question.
# Regenerate from the committed question list in the benchmark checkout, never from a
# published file.

import fnmatch  # noqa: E402
import hashlib  # noqa: E402
import json  # noqa: E402

from tests.contract.test_c8_public_tree_generator import _MANIFEST, _survives  # noqa: E402,F401

FINGERPRINTS = Path(__file__).with_name("dab_question_fingerprints.json")
MIN_WINDOWS = 3
MAX_BYTES = 8_000_000


def _normal(text: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^\w\s]", " ", text.lower())).strip()


def _windows(text: str, size: int):
    words = _normal(text).split()
    for i in range(len(words) - size + 1):
        yield hashlib.sha256(" ".join(words[i:i + size]).encode()).hexdigest()[:14]


def question_hits(text: str, fingerprints: dict | None = None) -> int:
    """How many questions this text carries MIN_WINDOWS windows or more of."""
    data = fingerprints or json.loads(FINGERPRINTS.read_text())
    present = set(_windows(text, data["window_words"]))
    return sum(1 for q in data["questions"] if len(present.intersection(q)) >= MIN_WINDOWS)


def _published_text_files() -> list[str]:
    import yaml

    excludes = (yaml.safe_load((ROOT / "oss" / "manifest.yaml").read_text(encoding="utf-8")) or {}).get("exclude") or []
    return [p for p in tracked() if _survives(p, excludes)]


def test_no_published_file_carries_dab_query_text():
    flagged = []
    for rel in _published_text_files():
        path = ROOT / rel
        try:
            if not path.is_file() or path.stat().st_size > MAX_BYTES:
                continue
            text = path.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        n = question_hits(text)
        if n:
            flagged.append(f"{rel}: {n} DAB question(s)")
    assert not flagged, ("DataAgentBench query text reaches the public tree; withhold the file in "
                         "oss/manifest.yaml or rewrite it with questions of our own:\n" + "\n".join(flagged))


def test_the_fingerprints_can_find_a_quoted_question():
    data = json.loads(FINGERPRINTS.read_text())
    assert len(data["questions"]) >= 50, "the fingerprint list is not the benchmark's question set"
    # Rebuild a question from a stored window is impossible by design; check the mechanism on text
    # whose hashes are computed here, so the test needs no real question in it.
    probe = "how many orders did the pilot store ship during the third week of march last year"
    synthetic = {"window_words": data["window_words"],
                 "questions": [sorted(set(_windows(probe, data["window_words"])))]}
    assert question_hits("Quoted: " + probe.upper() + "?", synthetic) == 1
    assert question_hits("a different sentence about nothing in particular at all here", synthetic) == 0


# Published scores of other teams' runs. Our own numbers may be published and compared in
# prose; a copy of someone else's table may not. The patterns use character classes so
# this file does not contain the rows it forbids.
LEADERBOARD_ROWS = [re.compile(p) for p in (
    r"Gemini-2\.5-Fl[a]sh\s+0\.10", r"Kimi-K[2]\s+0\.29", r"GPT-5\.[2]\s+0\.30",
    r"GPT-5-m[i]ni\s+0\.37", r"Gemini-3-Pr[o]\s+0\.47", r"Camb[e]r v2",
)]


def test_no_published_text_copies_leaderboard_rows():
    flagged = []
    for rel in _published_text_files():
        if not rel.endswith((".md", ".py", ".txt", ".yaml", ".yml", ".json", ".tex")):
            continue
        path = ROOT / rel
        try:
            if not path.is_file() or path.stat().st_size > MAX_BYTES:
                continue
            text = path.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        flagged += [f"{rel}: {rx.pattern}" for rx in LEADERBOARD_ROWS if rx.search(text)]
    assert not flagged, "another team's leaderboard rows are quoted:\n" + "\n".join(flagged)
