# How the public branch is produced

The public repository's `main` is **generated** from an internal source branch. It is not a
parallel branch, and editing it directly is not supported — the next generation
overwrites it.

```
source branch  ──(scripts/generate-oss.sh --publish)──▶  one squash commit  ──▶  github.com/guruvaidev/avaloka  main
```

There are two hops and no branch in between. The generator builds the public
tree in a temporary directory, checks it, and lands it as a single commit on
top of the public `main`. The public repository's own history is the record of
what was published; nothing else holds a copy of it.

The two remotes this involves are `origin`
(the private development repository) and `github`
(`git@github.com:guruvaidev/avaloka.git`, public) — `git remote -v` in a
checkout shows both. `SRC_BRANCH` names the source branch
(`scripts/generate-oss.sh`).

## Why this changed

The public tree used to be a branch of its own, maintained by hand and merged
from the source branch when someone remembered. Measured before the
switch:

| | |
|---|---|
| Commits on the source branch absent from the public branch | 114 |
| Commits on the public branch absent from the source branch | 57 |
| Files differing in content under `app/`, `avaloka/`, `tests/` | 61 (+5,791 / −1,199) |
| A test merge of the source branch into the public branch | 20 conflicts across 113 files |

Drift that size is not a merge problem, it is a process problem. Three concrete
consequences had already reached the public branch:

- **Third-party LaTeX templates shipped in an Apache-2.0 tree.** `natbib.sty`
  (Patrick W Daly), `iclr2026_conference.bst` (Hal Daumé III), `fancyhdr.sty`
  and the ICLR class file sat on the public branch for weeks.
- **A stray file leaked a developer's machine.** A 7 KB file named `2.2.0` —
  captured `pip` output — carried a local Windows path and username.
- **Committed test output.** `artifacts/` is listed in `.gitignore` on both
  branches, but the files predate the rule and were never removed.

None of these were decisions. They were things nobody got round to, which is
exactly what a hand-maintained mirror accumulates.

## The failure this is designed to prevent

The public quickstart deliberately does **not** assume `SUPABASE_JWT_SECRET` or
a running `redis-server`; the internal one does. Copying the source branch's README
onto the public tree silently reverts that, along with the scale-boundary language
(`support@avaloka.ai`, "at your own risk", "Not tested on"). That has happened.

So the README is spliced, not copied: `oss/overlay/README.quickstart.md`
replaces the `## Quickstart` section, and five README invariants are asserted
after every generation. A violation aborts before anything is written.

```
== invariants ==
   ok   README.md present: support@avaloka.ai
   ok   README.md present: at your own risk
   ok   README.md present: Not tested on
   ok   README.md absent: SUPABASE_JWT_SECRET
   ok   README.md absent: redis-server
```

Those five are the README's. The manifest asserts four more kinds besides, and
the script fails the run on any of them:

| Manifest key | What it checks |
| --- | --- |
| `assert_present` / `assert_absent` | Literal substrings in named files — the README five, plus the `factory.py` commercial gate, the `.gitignore` rules that guard the withheld paths, and the `pyproject.toml` Python range |
| `assert_no_paths` | Globs that must match nothing in the generated tree: `**/*.sty`, `**/*.bst`, `artifacts/**`, `**/.lovable/**`, `docs/research/**/*.tex`, `avaloka/arena/**`, `tests/arena/**` |
| `assert_no_secrets` | Credential prefixes (`sk-or-v1-`, `gsk_`, `sk-ant-`, `ghp_`) with at least 20 trailing credential-ish characters, plus PEM private-key headers built at runtime so the manifest does not itself trip the scanner |
| `assert_unreachable` | `.env` and `.env.bak.pre-docker-switch` must not be reachable from the ref about to be pushed — a tree check is not enough, see below |

### A literal assertion goes stale when the file it names changes

`assert_present.pyproject.toml` currently asserts the substring
`">=3.10,<3.13"`. `pyproject.toml:16` now reads `requires-python = ">=3.11,<3.13"`
— the floor was raised because `app/services/session_service.py:170` uses
`asyncio.timeout`, which is 3.11+. The substring no longer occurs:

```bash
$ grep -c '>=3.10,<3.13' pyproject.toml
0
```

So the invariant **fails and generation refuses to write** until the manifest is
updated to `">=3.11,<3.13"`. This is the mechanism working — the assertion
exists because the CI matrix and the images run 3.11 and 3.12 only, and an
uncapped floor offers an untested interpreter — but it is also
the mechanism's cost: a substring assertion has to be maintained alongside the
file it guards. Fix the manifest, do not delete the assertion.

## Why exclusion works here

The public/internal boundary is **path-based, not content-based**. There is no
systematic redaction inside shared files — `internal` appears in 23 files on
both branches, `supabase.co` in 2 on both. Nothing has to be rewritten on the
way out; whole paths are withheld. That is what makes generation safe.

If that ever stops being true — if a shared source file needs different content
in public — this mechanism is the wrong one, and the right move is to split the
file, not to add a content filter.

## Two trees, one source

The goal is not a smaller public tree for its own sake. It is that
the source branch and the public tree stay as close as possible, differing only
where there is a reason:

| | source branch | public `main` |
|---|---|---|
| Product code | full | full |
| Enterprise features | yes | withheld |
| Research paper | full conference bundle, buildable | compiled PDFs only |
| Internal planning notes | yes | **partly** — see below |

"Internal planning notes are withheld" is true of exactly one path:
`ui/.lovable/`. It is **not** a general guarantee about `docs/`. The manifest's
`exclude:` list withholds `artifacts/`, `ui/.lovable/`, `avaloka/arena/`,
`tests/arena/`, the stray `2.2.0` file,
`docs/Avaloka-1.6-Master-Test-Plan.xlsx`, `research_paper/` and the sources
under `docs/research/` — and nothing else. Every other file under `docs/` is
published, so **a document that should not be public has to be deleted from
the source branch or added to `exclude:`; there is no third state.**

Four documents were published that way until the 1.6 documentation refresh, and
they were retired from the source branch rather than added to `exclude:`, because
each was stale on *both* branches rather than merely internal:

| Retired | Why |
| --- | --- |
| `docs/OSS_LAUNCH_READINESS.md` | A launch plan for a date that has passed, naming the internal GCP project id, the hosted Supabase project URL and twelve internal PR numbers, with its go/no-go boxes still unticked — so a reader could not tell whether the credential rotation it describes ever happened |
| `docs/TEST_PLAN-1.5.2.md`, `docs/TEST_REPORT-1.5.2.md` | 58 KB of QA material for the 1.5.2 Kubernetes deployment work, two releases gone. Three of its four Day-0 blockers are now false — the chart has `celery.yaml`, `mlflow.yaml` and `mcp.yaml` — and its defect register of P0 findings carried no way to tell which entries were still open |
| `docs/TASK-conversational-friendliness.md` | An internal ticket (`Owner: TBD`), whose two headline findings were measured against a `track6` harness that is not on this branch |

Git history keeps all four. The durable lessons were folded into the documents
that are maintained: [`testing.md`](testing.md) for the test tiers,
[`test-reports/three-pillar-coverage.md`](test-reports/three-pillar-coverage.md)
for the conversational probes, and [`DOCS_MAP.md`](DOCS_MAP.md) for what each
surviving document is for.

> **Retiring a QA document does not close the defects it recorded.** Two items
> from the 1.5.2 register were re-verified during the refresh and are still
> live in code; they were handed to the release lead rather than left in a
> stale register. Check the issue tracker, not this directory, for defect
> status — `docs/` has never been the right place for it.

The research split is the clearest case. The source branch keeps the whole ICLR
bundle — `.tex`, `.bib`, and the templates — so the paper can actually be
rebuilt for a submission. The public tree carries the compiled PDFs, because
the templates are third-party licensed and cannot ship under Apache-2.0. That
is expressed as `keep_globs: ["*.pdf"]` rather than as two diverging trees.

## Reconciling, not overwriting

Generation is one-way, so anything valuable that only exists in the public
tree must be moved to the source branch first or it is lost. Before switching, every
public-only path was checked against develop rather than assumed stale — the
avatar work is the worked example, and the manifest records the date evidence
for why the older implementation goes and the newer one stays.

Run the dry run and read the removals — the lines marked `D` — before every
`--publish`. A file disappearing that you did not expect is the signal that
something needs to go back to the source branch first.

The first pass found eleven files where the hand-maintained branch was ahead. They were sorted
by last-touched date on each branch rather than by assuming the internal branch
leads:

| | |
|---|---|
| Moved to the source branch | `avaloka/version.py`, `tests/plan_execution/host_checks.py`, three dataset tests, `tests/test_supabase_url_default.py`, `tests/k8s/README.md`, `tests/test_oss_readiness.py` |
| Left alone — equivalent fix on both sides | `tests/test_memory_semantics.py` |
| Left alone — cosmetic | `app/agents/mta_v2/training_reply_classifier.py` |
| Moved to `oss/overlay/` — commercial boundary | `app/infra/providers/factory.py` |

`avaloka/version.py` is the one worth noting: the source branch hardcoded `0.3.0`
while its own `VERSION` file and `pyproject.toml` both said `1.6.0`. The fix
had been sitting on the public branch.

`factory.py` is the shape the rest of the commercial boundary should take. The
public build gates GKE/EKS/AKS on `cloud_provisioning` — a flag
`app.core.editions` already marked `COMMERCIAL` while nothing checked it. Two
invariants assert the gate survives generation.

## Publishing is a squash, never a push of an internal branch

`git push <internal-branch> <public-remote>` carries every commit behind that
branch, no matter how clean its tip tree is. The source branch has 50 commits
touching a `.env` that was force-added in July 2026 and deleted in August, and
so did the hand-maintained public branch. A tree-level check passes on such a branch
and tells you nothing.

That is not hypothetical — it happened. A test branch pushed to the public repo
on 29 Sep 2026 tripped GitHub secret scanning on a `.env` that was nowhere in
its tree, only in the history it dragged along. The leaked values were a
Supabase service-role key, the JWT secret, and an MLflow URI with an embedded
password.

So publishing builds **one commit whose only parent is the public branch tip**:

```bash
PUBLISH_REMOTE=github PUBLISH_BRANCH=main scripts/generate-oss.sh --publish
# prints the commit and the exact push command; set PUBLISH_CONFIRM=yes to push
```

Internal commits are never parents, so nothing ever force-added into the
internal history can be reached from the published ref. `assert_unreachable` in
the manifest then verifies that claim against the commit that is about to be
pushed, and refuses if any probe path is reachable.

## Using it

```bash
scripts/generate-oss.sh             # dry run: generate, check, compare
scripts/generate-oss.sh --publish   # build the squash commit, print the push
```

The dry run generates the tree, runs every invariant and the secret scan, and
then lists what differs from the published tree — `github/main` by default, the
same base `--publish` builds on:

```
== compare vs github/main (dry run; nothing is written or pushed) ==
   base: github/main at <sha>
   M	app/api/server.py
   A	app/core/plan_limits.py
   ...
   12 added, 32 modified, 0 removed
```

`A` is a file the next publish would add, `M` one whose content would change,
`D` one it would remove. The dry run commits nothing and pushes nothing.

A checkout that does not have the public repository as a remote can still run
it. The generation, invariants and secret scan all run; the comparison is
skipped and the output says so, rather than printing an empty diff that would
read as "nothing would change":

```
== compare vs github/main (dry run; nothing is written or pushed) ==
   SKIPPED -- this checkout has no remote named 'github'
```

`PUBLISH_REMOTE` and `PUBLISH_BASE` choose what to compare against, and are the
same variables `--publish` reads.

### There is no intermediate branch

An earlier version of this flow had a third hop: `--write` committed the
generated tree onto an intermediate branch, and that branch was then pushed to the public
repository. Once publishing became a squash onto the public tip, nothing read
the intermediate branch any more. It kept existing, fell behind what was
actually published, and still looked like a branch one could open a pull
request against — a second copy of the public tree, and the wrong one.

So it is retired. `--write` now exits with an error that names the two modes
above instead of committing anywhere, and the generator no longer reads or
writes that branch. Changes go to the source branch; the public `main` is where the
published tree lives.

`oss/manifest.yaml` is the whole contract: what is withheld, what is added,
what is spliced, what is asserted. Change the manifest, not the output.

### The public tree numbers its own releases

The public repository's first tagged release is 1.0.0; the source branch keeps
its own version line. The public number is set only in the manifest: `VERSION` is an
overlay, and splices set `pyproject.toml`, the chart's `version` and
`appVersion`, the release entry at the top of `CHANGELOG.md`, the advisory in
`SECURITY.md`, and the docs that name image tags or the chart version. The
version lines are matched by pattern, so a bump on the source branch leaves the
public number alone. `assert_present` requires `1.0.0` in each of those files
and `assert_absent` refuses `1.6.0` in `VERSION`, `pyproject.toml` and
`Chart.yaml`.

A splice names one anchor (`section`, `line`, `match` or `before`) and one
replacement (`with` or `from`). An anchor that matches no line, or more than
one, fails the generation. A splice that silently did nothing would publish
the source text it was meant to replace.

On the 1.6 line, text whose old form must not be published at all -- internal
change numbers, branch names, commit ids, that line's own release wording -- is
replaced from a table, `oss/internal/public-text.tsv`, that the public tree does
not carry (`replace_table:` in its manifest; the path is excluded and asserted
absent). Each row is a literal replacement that must match exactly as often as
it says, and `assert_no_match` then checks the result with patterns: no "#"
followed by three or four digits in Markdown, the CSV reports or the manifest,
unless written as a GitHub reference, and no commit id in the demo guide.

This line takes the other route. Its documents were reworded at source so
that no internal change number, branch name or hosting name remains in a
published file, and its manifest carries no replacement table: there is
nothing left to replace at generation time. What it does carry is
`assert_no_match`, with the same "#" pattern over every published Markdown,
CSV and YAML file (a GitHub reference, "GitHub #NN", is allowed), so a number
that reappears fails the generation rather than publishing. A second pattern
forbids the names of internal development branches -- the integration line,
the development lines other than this one, remote-qualified refs,
work-in-progress snapshots and version-prefixed or hyphenated feature, fix and
hotfix names -- over documents and code alike, because a docstring or a code
comment publishes as surely as a page. One development line's name is still
admitted, because the generator and some older files use it; this document, the
manifest's prose and the image workflow do not.
`tests/contract/test_c8_internal_refs.py` applies the same entries to the
tracked tree without the generator, and proves the entries as written parse
and bite.

To look at the generated tree, or run its tests, keep a copy:
`OSS_OUT_DIR=<new dir> scripts/generate-oss.sh`. The copy is written only after
every check has passed.

## Flowing work the other way

Anything genuinely public-first — governance, the DCO, community docs — belongs
in `oss/overlay/`. Anything else that lands only in the public repository and matters
should be committed to the source branch instead, or it will be erased on the next
run. The
57 divergent commits are how the current gap was built.
