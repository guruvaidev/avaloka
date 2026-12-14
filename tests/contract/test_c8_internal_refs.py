"""Suite C8 (internal references) -- published text names no internal change.

The published documents used to carry "#NNN" references to the internal
tracker's changes and issues in prose, tables and headings. A public reader
cannot open those records, and the boundary is path-based, so a file that
publishes carries whatever it says. The documents were reworded at source;
``assert_no_match`` in oss/manifest.yaml is the content check that keeps them
that way: a pattern that must match nowhere in the published files a glob
selects, with ``unless_after`` admitting a reference written as a public
GitHub one.

The same section forbids the names of internal development branches: the
integration line, the development lines other than the one the public tree is
generated from, remote-qualified refs, work-in-progress snapshots and the
version-prefixed or hyphenated feature/fix/hotfix names, over documents and
code alike (a docstring publishes as surely as a page). The example strings in
this file are assembled from parts so that the file, which publishes, does not
itself carry one.

Three checks, because the mechanism has failed vacuously before (a pattern
that never matched because a trailing comment was not stripped):

1. the manifest declares the entries, and the pattern as declared matches
   what it must and spares what it must not;
2. the entries, applied to this checkout's tracked files that survive the
   exclusions, find nothing -- the check that fails the day a number is
   written back into a published document, without running the generator;
3. the real section, copied verbatim into a throwaway repository's manifest,
   makes the real generator refuse a tree carrying one such number and pass
   a tree carrying only the GitHub form -- so the quoting in the manifest
   reaches the regex engine as written.
"""
from __future__ import annotations

import pytest

import re
from pathlib import Path

from tests.contract.test_c8_public_tree_generator import (_MANIFEST, REPO_ROOT, _git, _run_generator,
                                                          _survives, _tracked_paths, _write,
                                                          source_repo)  # noqa: F401  (fixture)

MANIFEST = REPO_ROOT / "oss" / "manifest.yaml"


def _section() -> str:
    m = re.search(r"^assert_no_match:\n((?:(?![a-z_]+:).*\n)*)", MANIFEST.read_text(encoding="utf-8"), re.M)
    assert m, "oss/manifest.yaml has no assert_no_match section; the generator would skip the check"
    return m.group(1)


def _scalar(raw: str) -> str:
    """The generator's own reading of a manifest scalar (scripts/generate-oss.sh, PAT block)."""
    raw = raw.strip()
    if raw[:1] == "'":
        return raw[1:raw.rindex("'")].replace("''", "'")
    if raw[:1] == '"':
        return re.sub(r'\\(.)', r'\1', raw[1:raw.rindex('"')])
    return re.split(r"\s+#", raw, maxsplit=1)[0].strip()


def _entries() -> list:
    entries, cur = [], None
    for line in _section().split("\n"):
        m = re.match(r"^  - glob: *(.*)$", line)
        if m:
            cur = {"glob": _scalar(m.group(1))}
            entries.append(cur)
            continue
        m = re.match(r"^    ([a-z_]+): *(.*)$", line)
        if m and cur is not None:
            cur[m.group(1)] = _scalar(m.group(2))
    return entries


def _change_number_entries() -> list:
    """The "#NNN" entries: the ones that admit the GitHub form."""
    return [e for e in _entries() if "#" in e.get("pattern", "")]


def _merge_decision_entries() -> list:
    """The entries that forbid a reference to where an internal merge settled a rule."""
    return [e for e in _entries() if e.get("pattern", "").startswith("(?i)")]


def _branch_name_entries() -> list:
    return [e for e in _entries() if "#" not in e.get("pattern", "")
            and not e.get("pattern", "").startswith("(?i)")]


def _br(*parts: str) -> str:
    """A branch-shaped string from parts, so this file never spells one out."""
    return "/".join(parts)


def _hits(text: str, entry: dict) -> list:
    rx, unless = re.compile(entry["pattern"]), entry.get("unless_after", "")
    out = []
    for n, line in enumerate(text.split("\n"), 1):
        for m in rx.finditer(line):
            if unless and line[: m.start()].endswith(unless):
                continue
            out.append((n, m.group(0)))
    return out


def test_c8_22_manifest_forbids_internal_change_numbers_in_published_text():
    entries = _change_number_entries()
    assert entries, "assert_no_match declares no change-number entries"
    globs = {e["glob"] for e in entries}
    for needed in ("**/*.md", "**/*.csv", "**/*.yaml", "**/*.yml"):
        assert needed in globs, f"assert_no_match covers no {needed}"
    for e in entries:
        assert e.get("pattern"), f"entry {e['glob']} has no pattern"
        assert e.get("unless_after") == "GitHub ", f"entry {e['glob']} does not admit the GitHub form"
        # The internal forms, as they were actually written.
        for text in ("Fixed in #687.", "(#510)", "since #776", "| #457 | Merge", "mainline #1794",
                     "#485–#490 are merged", "fixed by #663:", "review (#733)"):
            assert _hits(text, e), f"{e['glob']}: pattern misses {text!r}"
        # What is not an internal reference.
        for text in ("See GitHub #482.", "[link](#20-the-swarm-goes-public)", "(#2026-plan)",
                     "step #1", "issue&#160;", "/pull/101", "Python#3.11", "#2 of 5"):
            assert not _hits(text, e), f"{e['glob']}: pattern trips on {text!r}"


def test_c8_26_manifest_forbids_internal_branch_names_in_published_text():
    entries = _branch_name_entries()
    assert entries, "assert_no_match declares no branch-name entries"
    globs = {e["glob"] for e in entries}
    for needed in ("**/*.md", "**/*.py", "**/*.yaml", "**/*.yml", "**/*.csv", "**/*.sh",
                   "**/*.sql", "**/*.ts", "**/*.tsx", "**/*.txt"):
        assert needed in globs, f"branch-name entries cover no {needed}"
    patterns = {e["pattern"] for e in entries}
    assert len(patterns) == 1, "the branch-name entries do not share one pattern"
    e = entries[0]
    # The internal forms, as they were actually written in published files.
    for text in (f"ported from {_br('integration', '2.0')} @ 360ba64f",
                 f"on {_br('origin', 'develop-1' + '.7')} the test failed",
                 f"`{_br('origin', 'feat', 'x-y')}` carries it",
                 f"{_br('wip', 'feat', '2.x-replan')}, 9 commits ahead",
                 "The develop-1" + ".7 API wiring", "carried to develop-1" + ".8",
                 "> **Branch:** `benchmarks-develop-1" + ".7`",
                 f"fixed by {_br('hotfix', '1.6-plan-rules')}.",
                 f"({_br('fix', '2.x-no-raw-errors')} 396baf8e)",
                 f"on branch `{_br('feat', 'seaweedfs-object-storage')}`",
                 f"re-run on `{_br('base', '2.0-rc7')}` at 616d2ee4",
                 f"({_br('release', '2.0-rc18d')} a9f99aef)"):
        assert _hits(text, e), f"pattern misses {text!r}"
    # What is not an internal branch name.
    for text in ("generated from develop-1.6", f"`{_br('origin', 'develop-1.6')}` is a local ref",
                 "see docs/design/2.0-OUTCOMES.md", "no fix/break oscillation",
                 "framed as feature/input columns", f"{_br('release', 'avaloka-2.0.0')} on GitHub",
                 "https://dl.k8s.io/release/stable.txt", "compare with github/main",
                 "ported from the 2.0 line", "develop-1.6-to-1.7 impact"):
        assert not _hits(text, e), f"pattern trips on {text!r}"


def test_c8_28_manifest_forbids_internal_merge_decision_references():
    entries = _merge_decision_entries()
    assert entries, "assert_no_match declares no merge-decision entries"
    globs = {e["glob"] for e in entries}
    for needed in ("**/*.md", "**/*.py", "**/*.yaml", "**/*.yml", "**/*.sh", "**/*.ts", "**/*.tsx"):
        assert needed in globs, f"merge-decision entries cover no {needed}"
    for e in entries:
        # The forms as they were written in published tests and comments, assembled
        # from parts so that this file, which publishes, does not carry one.
        for text in ('"""Decision 4 of' + ' the 1.7/2.0 merge: the static token',
                     "(1.7 merge" + ", decision 1); the api_key is never sent",
                     "# (merge" + " decision 1): 403, for any id",
                     "line" + "'s merge" + ", decision 1), never",
                     "Decision 1 of" + " the 1.7 merge"):
            assert _hits(text, e), f"{e['glob']}: pattern misses {text!r}"
        # What states the rule itself, or is ordinary prose.
        for text in ("ownership decides", "the owner's ruling: ASK", "a decision of the user",
                     "merge the branch", "decision tree of the model", "git merge --no-ff",
                     "the merge, then the decision"):
            assert not _hits(text, e), f"{e['glob']}: pattern trips on {text!r}"


def test_c8_23_no_published_tracked_file_carries_an_internal_change_number():
    """The check without the generator: the manifest's entries over the tracked
    files that survive ``exclude``. Fails the day one is written back, whether
    a change number or a branch name: every entry whose glob selects the file
    is applied."""
    import yaml

    excludes = (yaml.safe_load(MANIFEST.read_text(encoding="utf-8")).get("exclude") or [])
    entries = _entries()
    found = []
    for rel in _tracked_paths():
        if not _survives(rel, excludes):
            continue
        p = REPO_ROOT / rel
        if not p.is_file():
            continue
        try:
            text = p.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        for e in entries:
            # Every entry is "**/*.<ext>": a file is selected by its extension.
            if not rel.endswith("." + e["glob"].rsplit(".", 1)[-1]):
                continue
            found.extend(f"{rel}:{n} {m}" for n, m in _hits(text, e))
    assert not found, (
        f"{len(found)} internal reference(s) in published text; reword at source "
        f"(oss/manifest.yaml assert_no_match):\n  " + "\n  ".join(found[:40])
        + ("\n  ..." if len(found) > 40 else ""))


@pytest.mark.parametrize("rel", ["docs/oss-branch-model.md", "oss/manifest.yaml",
                                 ".github/workflows/images.yml"])
def test_c8_27_the_publishing_files_name_no_internal_branch(rel):
    """These three describe publishing, so they are where a name comes back."""
    rx = re.compile(r"develop-[0-9]|\boss/[0-9]|integration/[0-9]")
    found = [f"{n}: {line.strip()}" for n, line in
             enumerate((REPO_ROOT / rel).read_text(encoding="utf-8").split("\n"), 1)
             if rx.search(line) and not line.lstrip().startswith("pattern:")]
    assert not found, f"{rel} names an internal branch:\n  " + "\n  ".join(found)


def _fixture_manifest() -> str:
    """The throwaway repository's manifest with the real section, verbatim."""
    return _MANIFEST + "assert_no_match:\n" + _section()


def _commit(src: Path, env, notes: str) -> None:
    _write(src, "oss/manifest.yaml", _fixture_manifest())
    _write(src, "NOTES.md", notes)
    (src / "report.csv").write_bytes(b"id,note\r\n1,fixed by the output-contract change\r\n")
    _git(src, env, "add", "-A")
    _git(src, env, "add", "-f", "report.csv")
    _git(src, env, "commit", "-q", "-m", "text source")
    _git(src, env, "update-ref", "refs/remotes/origin/develop-1.6", "HEAD")


def test_c8_24_the_real_section_as_written_makes_the_generator_refuse(source_repo) -> None:
    """Quoting is the trap: a backslash eaten on the way to the regex engine
    makes a pattern that matches nothing and a check that passes vacuously.
    The real section, copied byte for byte, must bite."""
    src, env = source_repo
    _commit(src, env, "# Notes\n\nFixed in #687. See GitHub #482.\n")
    run = _run_generator(src, env)
    assert run.returncode != 0, run.stdout
    assert "FAIL no match for" in run.stdout and "(1: NOTES.md:3)" in run.stdout, run.stdout
    assert "pattern invariant(s) failed -- refusing to write" in run.stderr


def test_c8_25_the_real_section_passes_a_clean_tree_with_a_github_reference(source_repo, tmp_path: Path) -> None:
    src, env = source_repo
    _commit(src, env, "# Notes\n\nFixed in 1.0.0. See GitHub #482. [Swarm](#20-the-swarm-goes-public).\n")
    out_dir = tmp_path / "kept"
    run = _run_generator(src, {**env, "OSS_OUT_DIR": str(out_dir)})
    assert run.returncode == 0, f"{run.stdout}\n{run.stderr}"
    assert run.stdout.count("ok   no match for") == len(_entries()), run.stdout


def test_c8_27_the_real_section_refuses_a_branch_name_in_a_code_comment(source_repo) -> None:
    """The branch-name entries bite through the generator, and on code, not
    only on documents: a .py docstring that names an internal branch refuses
    the whole generation."""
    src, env = source_repo
    _commit(src, env, "# Notes\n\nFixed in 1.0.0.\n")
    _write(src, "module.py", f'"""Ported from {_br("integration", "2.0")} @ 360ba64f."""\n')
    _git(src, env, "add", "module.py")
    _git(src, env, "commit", "-q", "-m", "a comment names a branch")
    _git(src, env, "update-ref", "refs/remotes/origin/develop-1.6", "HEAD")
    run = _run_generator(src, env)
    assert run.returncode != 0, run.stdout
    assert "FAIL no match for" in run.stdout and "(1: module.py:1)" in run.stdout, run.stdout
    assert "pattern invariant(s) failed -- refusing to write" in run.stderr


def test_c8_29_the_real_section_refuses_a_numbered_decision_reference_in_a_test(source_repo) -> None:
    """The numbered-decision entries bite through the generator, on a test file's
    comment: the quoting in the manifest must reach the regex engine, including
    the inline (?i) flag."""
    src, env = source_repo
    _commit(src, env, "# Notes\n\nFixed in 1.0.0.\n")
    _write(src, "test_planted.py", "# Refused (" + "Decision 1 of" + " the merge): ownership decides.\n")
    _git(src, env, "add", "test_planted.py")
    _git(src, env, "commit", "-q", "-m", "a comment cites a numbered decision")
    _git(src, env, "update-ref", "refs/remotes/origin/develop-1.6", "HEAD")
    run = _run_generator(src, env)
    assert run.returncode != 0, run.stdout
    assert "FAIL no match for" in run.stdout and "(1: test_planted.py:1)" in run.stdout, run.stdout
    assert "pattern invariant(s) failed -- refusing to write" in run.stderr
