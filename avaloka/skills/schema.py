"""The SKILL.md contract: front matter over closed vocabularies, five body sections.

``parse_skill`` turns text into a :class:`Skill` or raises :class:`SkillError`
naming the field. Every vocabulary here is a recognizer: an out-of-vocabulary
value is a failure, never a coerced default, which is what lets the planner
trust a skill it has only read, lets a golden test assert a plan exactly, and
lets ``skill_id`` and ``check`` names go to telemetry.

``validate`` checks what parsing alone cannot (directory names, lane and step
cross-references, edition rules). ``resolve`` says which ``uses:`` and which
generator exist today; a ``ready`` skill must resolve completely and a
``planned`` skill must not, so nothing passes silently in either direction.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from importlib import import_module
from pathlib import Path
from typing import Any, Iterator, Mapping, Sequence

import yaml

from avaloka.outcomes import semantics as _sem
from avaloka.recipes.registry import RECIPE_IDS

from . import primitives as _prim

# ── closed vocabularies ────────────────────────────────────────────────────

STATUSES: tuple[str, ...] = ("planned", "ready")
DOMAINS: tuple[str, ...] = ("finance", "retail", "subscription", "supply_chain", "adtech",
                            "healthcare", "marketing", "hr", "operations", "general",
                            # v1.1: method domains for the breadth catalogue, plus the business
                            # domains the blogs name that the first list did not
                            "data_engineering", "statistics", "econometrics", "time_series", "ml",
                            "customer", "risk")
#: The skill domain → ``avaloka.domains`` vocabulary id, where one exists.
DOMAIN_TO_VOCAB: Mapping[str, str] = {
    "finance": "finance", "retail": "retail", "subscription": "telecom", "supply_chain": "logistics",
    "adtech": "marketing", "healthcare": "healthcare", "marketing": "marketing", "hr": "hr",
    "operations": "manufacturing", "general": "generic",
    "data_engineering": "generic", "statistics": "generic", "econometrics": "generic",
    "time_series": "generic", "ml": "generic", "customer": "retail", "risk": "finance",
}
LEVELS: tuple[str, ...] = ("data_engineering", "statistics", "data_science", "ml")
EDITIONS: tuple[str, ...] = ("oss", "free", "professional", "enterprise")
PREVIEW_EDITIONS: tuple[str, ...] = ("oss", "free")     # avaloka.swarm_limits.PREVIEW_MAX_CLONES = 2
PREVIEW_MAX_LANES = 2
USES_KINDS: tuple[str, ...] = ("recipe", "primitive", "sql")
OUTPUTS: tuple[str, ...] = ("table", "chart", "metric", "model", "report_section", "notebook")
MERGE_RULES: tuple[str, ...] = ("worst_verdict", "union", "vote", "best_score")
TRUTH_KINDS: tuple[str, ...] = ("count", "set", "value", "label", "interval")
CHECKS: tuple[str, ...] = (
    "leakage_safe_split", "temporal_holdout", "baseline_to_beat", "multiple_testing_control",
    "min_rows", "duplicates", "fanout_join", "sample_ratio", "class_balance", "calibration",
    "backtest_horizon", "seasonality_detected", "stationarity", "double_entry_balance",
    "period_completeness", "entity_match_precision", "contamination_bound", "missing_share",
    "unit_consistency", "outlier_share", "causal_wording",
    # v1.1: the breadth catalogue's statistical guards. Each id is the machine-checked
    # part; a SKILL.md may attach a one-sentence ``guard`` with the number behind it.
    "min_group_n", "exactly_two_groups", "welch_not_student", "rank_test_when_skewed",
    "effect_size_reported", "parallel_trends_tested", "clustered_errors", "weak_instrument_f",
    "bandwidth_sensitivity", "density_continuity", "overlap_balance", "wilson_not_wald",
    "equivalence_margin_declared", "expected_count_min5", "no_peeking", "right_censoring",
    "small_cell_suppression", "complementary_suppression", "control_total_tie_out",
    "exposure_offset", "overdispersion_check", "pacing_window", "as_of_date", "grouped_cv",
    "interval_coverage_backtested", "min_periods", "incomplete_period_excluded", "monotone_bins",
    "out_of_time_validation", "protected_attributes_excluded", "declared_before_running",
    "rows_listed_not_deleted", "normality_at_scale", "collinearity_reported",
    "scope_limit_stated", "lane_by_volume", "type_from_values", "robustness_cross_check", "power_declared",
)
#: Permissive licences only (owner ruling 2026-11-29; CC-BY-4.0 with attribution).
PERMISSIVE_SPDX: tuple[str, ...] = (
    "MIT", "Apache-2.0", "BSD-2-Clause", "BSD-3-Clause", "ISC", "CC0-1.0", "Unlicense",
    "CC-BY-4.0", "LicenseRef-US-Government-Public-Domain",
)
BODY_SECTIONS: tuple[str, ...] = ("Use when", "Clarify first", "Method", "Statistical guards", "Report")
OPTIONAL_SECTIONS: tuple[str, ...] = ("Editions",)

#: Semantic roles a skill may require. Each maps to the structural role the
#: column binder already recognises (``avaloka.outcomes.semantics.ROLES``) and
#: carries default name hints; a SKILL.md may add hints, never a new role.
ROLE_CATALOGUE: Mapping[str, tuple[str, tuple[str, ...]]] = {
    "entity_id": ("id", ("entity_id", "id", "key")),
    "customer_id": ("id", ("customer_id", "cust_id", "user_id", "subscriber_id")),
    "account_id": ("id", ("account_id", "acct_id", "account")),
    "merchant_id": ("id", ("merchant_id", "merchant", "vendor_id")),
    "device_id": ("id", ("device_id", "device", "fingerprint")),
    "session_id": ("id", ("session_id", "session")),
    "order_id": ("id", ("order_id", "order_no", "invoice", "invoice_no")),
    "journal_id": ("id", ("journal_id", "journal", "entry_id", "document_no")),
    "timestamp": ("time", ("timestamp", "date", "created_at", "order_date", "posted_at", "event_time")),
    "period": ("time", ("period", "month", "week", "fiscal_period")),
    "amount": ("measure", ("amount", "amt", "value", "total")),
    "quantity": ("measure", ("quantity", "qty", "units", "volume")),
    "price": ("measure", ("price", "unit_price")),
    "cost": ("measure", ("cost", "cogs", "expense")),
    "revenue": ("measure", ("revenue", "sales", "gmv")),
    "margin": ("measure", ("margin", "profit", "gross_margin")),
    "balance": ("measure", ("balance", "closing_balance")),
    "debit": ("measure", ("debit", "dr")),
    "credit": ("measure", ("credit", "cr")),
    "account_code": ("dimension", ("account_code", "gl_account", "ledger_account")),
    "item": ("high_card_dimension", ("item", "product", "product_id", "description")),
    "sku": ("high_card_dimension", ("sku", "stock_code", "article")),
    "category": ("dimension", ("category", "product_category", "type")),
    "location": ("geo", ("location", "store", "warehouse", "country", "city")),
    "region": ("geo", ("region", "state", "territory")),
    "channel": ("dimension", ("channel", "source", "medium")),
    "segment": ("dimension", ("segment", "tier", "cohort")),
    "plan": ("dimension", ("plan", "contract", "subscription_type")),
    "tenure": ("measure", ("tenure", "tenure_months", "months_active", "age")),
    "status": ("dimension", ("status", "state")),
    "label": ("target", ("label", "target", "y")),
    "churn_flag": ("target", ("churned", "churn", "is_churn", "cancelled")),
    "fraud_flag": ("target", ("is_fraud", "fraud", "fraudulent", "flagged")),
    "impression": ("measure", ("impressions", "impression", "requests", "ad_requests")),
    "click": ("measure", ("clicks", "click")),
    "conversion": ("measure", ("conversions", "conversion", "orders")),
    "bid": ("measure", ("bid", "bid_price", "cpm_bid")),
    "win": ("measure", ("won", "win", "filled", "is_filled")),
    "floor_price": ("measure", ("floor", "floor_price", "reserve")),
    "spend": ("measure", ("spend", "cost", "media_cost")),
    "budget": ("measure", ("budget", "daily_budget")),
    "stock_on_hand": ("measure", ("stock", "stock_on_hand", "inventory", "on_hand")),
    "lead_time": ("measure", ("lead_time", "lead_time_days")),
    "supplier": ("dimension", ("supplier", "vendor")),
    "demand": ("measure", ("demand", "units_sold", "sales_qty")),
    "score": ("measure", ("score", "risk_score")),
    "text": ("text", ("notes", "memo", "description", "comment")),
    # v1.1: structural roles for method skills (a t-test binds "a measure and a
    # dimension", not a business column). Each maps straight onto its base role.
    "measure": ("measure", ("measure", "value", "amount", "metric")),
    "dimension": ("dimension", ("dimension", "group", "category", "segment")),
    "group": ("dimension", ("group", "arm", "variant", "cohort", "plant")),
    "arm": ("dimension", ("arm", "variant", "treatment", "treated", "group", "bucket")),
    "outcome": ("target", ("outcome", "target", "y", "label", "converted")),
    "unit_id": ("id", ("unit_id", "id", "customer_id", "store_id", "patient_id")),
    "weight": ("measure", ("weight", "sample_weight", "survey_weight")),
    "key": ("id", ("key", "join_key", "foreign_key", "ref")),
    "stage": ("stage", ("stage", "step", "funnel_stage", "status")),
    "treatment_date": ("time", ("treatment_date", "launch_date", "cutover")),
}
for _r, (_base, _) in ROLE_CATALOGUE.items():
    assert _base in _sem.ROLES, (_r, _base)

_VERSION = re.compile(r"^(0|[1-9]\d*)\.(0|[1-9]\d*)$")
_KEBAB = re.compile(r"^[a-z][a-z0-9]*(?:-[a-z0-9]+)*$")
_STEP_ID = re.compile(r"^(?:s[1-9]\d*|[a-z][a-z0-9]*(?:[-_][a-z0-9]+)*)$")
_GENERATOR = re.compile(r"^avaloka\.skills\.datasets\.[a-z_][a-z0-9_]*:[a-z_][a-z0-9_]*$")
_SQL_PLACEHOLDER = re.compile(r"\{([a-z_]+)\}")
_FRONT = re.compile(r"\A---\n(.*?)\n---\n(.*)\Z", re.DOTALL)
_H2 = re.compile(r"^## (.+?)\s*$", re.MULTILINE)


class SkillError(ValueError):
    """A SKILL.md that cannot be used, with the field named."""


def _fail(path: str, msg: str) -> SkillError:
    return SkillError(f"{path}: {msg}")


def _one_of(path: str, value: Any, allowed: Sequence[str]) -> str:
    if not isinstance(value, str) or value not in allowed:
        raise _fail(path, f"{value!r} is not one of {list(allowed)}")
    return value


def _str_list(path: str, value: Any, allowed: Sequence[str] | None = None, *, min_len: int = 0) -> tuple[str, ...]:
    if not isinstance(value, list) or any(not isinstance(v, str) for v in value):
        raise _fail(path, "must be a list of strings")
    if len(value) < min_len:
        raise _fail(path, f"needs at least {min_len} entries")
    if len(set(value)) != len(value):
        raise _fail(path, "has duplicates")
    if allowed is not None:
        bad = [v for v in value if v not in allowed]
        if bad:
            raise _fail(path, f"{bad} not in {list(allowed)}")
    return tuple(value)


def _mapping(path: str, value: Any, allowed_keys: Sequence[str], required: Sequence[str] = ()) -> Mapping[str, Any]:
    if not isinstance(value, dict):
        raise _fail(path, "must be a mapping")
    extra = [k for k in value if k not in allowed_keys]
    if extra:
        raise _fail(path, f"unknown keys {extra}; allowed: {list(allowed_keys)}")
    missing = [k for k in required if k not in value]
    if missing:
        raise _fail(path, f"missing keys {missing}")
    return value


# ── the parsed skill ───────────────────────────────────────────────────────

@dataclass(frozen=True)
class RoleBinding:
    role: str
    base: str                       # a semantics.ROLES member, from the catalogue
    hints: tuple[str, ...]
    many: bool = False


@dataclass(frozen=True)
class Step:
    id: str
    kind: str                       # USES_KINDS member
    target: str                     # recipe id, primitive id or sql name
    lane: str
    after: tuple[str, ...] = ()
    params: Mapping[str, Any] = field(default_factory=dict)
    query: str | None = None        # sql steps only

    @property
    def uses(self) -> str:
        return f"{self.kind}:{self.target}"


@dataclass(frozen=True)
class Swarm:
    lanes: tuple[str, ...]
    min_lanes: int
    essential: tuple[str, ...]
    merge: str


@dataclass(frozen=True)
class PlantedTruth:
    id: str
    kind: str
    description: str


@dataclass(frozen=True)
class PublicDataset:
    name: str
    url: str
    spdx: str
    attribution: str


@dataclass(frozen=True)
class Dataset:
    generator: str                  # "avaloka.skills.datasets.<module>:<fn>"
    seed: int
    planted_truth: tuple[PlantedTruth, ...]
    public: tuple[PublicDataset, ...] = ()


@dataclass(frozen=True)
class Skill:
    name: str
    version: str
    status: str
    description: str
    domain: str
    level: str
    editions: tuple[str, ...]
    sources_min: int
    sources_max: int
    required: tuple[RoleBinding, ...]
    optional: tuple[RoleBinding, ...]
    steps: tuple[Step, ...]
    checks: tuple[str, ...]
    outputs: tuple[str, ...]
    swarm: Swarm
    dataset: Dataset
    questions: tuple[str, ...]
    references: tuple[str, ...]
    sections: Mapping[str, str]     # H2 title -> body text
    path: Path | None = None
    guards: Mapping[str, str] = field(default_factory=dict)   # check id -> its one-sentence guard (v1.1)
    blogs: tuple[int, ...] = ()                                # indices into the 100 product blogs (v1.1)

    @property
    def id(self) -> str:
        return f"{self.domain}/{self.name}"

    @property
    def roles(self) -> tuple[str, ...]:
        return tuple(r.role for r in self.required + self.optional)

    @property
    def major(self) -> int:
        return int(self.version.split(".")[0])


# ── parsing ────────────────────────────────────────────────────────────────

_TOP_KEYS = ("name", "version", "status", "description", "domain", "level", "editions", "sources",
             "roles", "steps", "checks", "outputs", "swarm", "dataset", "questions", "references",
             "blogs")                                   # v1.1: optional, the product blogs a skill answers
_TOP_REQUIRED = tuple(k for k in _TOP_KEYS if k not in ("sources", "blogs"))


def _roles(path: str, value: Any) -> tuple[RoleBinding, ...]:
    if value is None:
        return ()
    if not isinstance(value, list):
        raise _fail(path, "must be a list")
    out: list[RoleBinding] = []
    for i, item in enumerate(value):
        p = f"{path}[{i}]"
        m = _mapping(p, item, ("role", "hints", "many"), ("role",))
        role = _one_of(f"{p}.role", m["role"], tuple(ROLE_CATALOGUE))
        base, defaults = ROLE_CATALOGUE[role]
        hints = _str_list(f"{p}.hints", m.get("hints", []))
        many = m.get("many", False)
        if not isinstance(many, bool):
            raise _fail(f"{p}.many", "must be true or false")
        out.append(RoleBinding(role, base, tuple(dict.fromkeys(defaults + hints)), many))
    names = [r.role for r in out]
    if len(set(names)) != len(names):
        raise _fail(path, f"duplicate roles {names}")
    return tuple(out)


def _steps(value: Any, roles: Sequence[str]) -> tuple[Step, ...]:
    if not isinstance(value, list) or not value:
        raise _fail("steps", "must be a non-empty list")
    out: list[Step] = []
    for i, item in enumerate(value):
        p = f"steps[{i}]"
        m = _mapping(p, item, ("id", "uses", "params", "lane", "after", "query"), ("id", "uses", "lane"))
        sid = m["id"]
        if not isinstance(sid, str) or not _STEP_ID.match(sid):
            raise _fail(f"{p}.id", f"{sid!r} is not a step id (sN or kebab)")
        uses = m["uses"]
        if not isinstance(uses, str) or ":" not in uses:
            raise _fail(f"{p}.uses", f"{uses!r} must be <kind>:<id>")
        kind, _, target = uses.partition(":")
        _one_of(f"{p}.uses", kind, USES_KINDS)
        if kind == "recipe" and target not in RECIPE_IDS:
            raise _fail(f"{p}.uses", f"unknown recipe {target!r}; allowed: {list(RECIPE_IDS)}")
        if kind == "primitive" and target not in _prim.PRIMITIVES:
            raise _fail(f"{p}.uses", f"unknown primitive {target!r}; declare it in avaloka/skills/primitives.py")
        query = m.get("query")
        if kind == "sql":
            if not _KEBAB.match(target or "") and not re.match(r"^[a-z_][a-z0-9_]*$", target or ""):
                raise _fail(f"{p}.uses", f"sql name {target!r} must be a lowercase identifier")
            if not isinstance(query, str) or not query.strip():
                raise _fail(f"{p}.query", "sql steps need a query")
            bad = [h for h in _SQL_PLACEHOLDER.findall(query) if h not in roles]
            if bad:
                raise _fail(f"{p}.query", f"placeholders {bad} are not declared roles")
        elif query is not None:
            raise _fail(f"{p}.query", "only sql steps carry a query")
        lane = m["lane"]
        if not isinstance(lane, str) or not re.match(r"^[a-z][a-z0-9_]*$", lane):
            raise _fail(f"{p}.lane", f"{lane!r} must be a lowercase identifier")
        after = _str_list(f"{p}.after", m.get("after", []))
        params = m.get("params", {})
        if not isinstance(params, dict):
            raise _fail(f"{p}.params", "must be a mapping")
        for k, v in params.items():
            for ref in _role_refs(v):
                if ref not in roles:
                    raise _fail(f"{p}.params.{k}", f"${ref} is not a declared role")
        out.append(Step(sid, kind, target, lane, after, dict(params), query))
    ids = [s.id for s in out]
    if len(set(ids)) != len(ids):
        raise _fail("steps", f"duplicate step ids {ids}")
    for s in out:
        for a in s.after:
            if a not in ids:
                raise _fail(f"steps.{s.id}.after", f"{a!r} is not a step")
    _assert_acyclic(out)
    return tuple(out)


def _role_refs(value: Any) -> Iterator[str]:
    if isinstance(value, str) and value.startswith("$"):
        yield value[1:]
    elif isinstance(value, list):
        for v in value:
            yield from _role_refs(v)
    elif isinstance(value, dict):
        for v in value.values():
            yield from _role_refs(v)


def _assert_acyclic(steps: Sequence[Step]) -> None:
    deps = {s.id: set(s.after) for s in steps}
    done: set[str] = set()
    while len(done) < len(deps):
        ready = [k for k, d in deps.items() if k not in done and d <= done]
        if not ready:
            raise _fail("steps", f"cycle among {sorted(set(deps) - done)}")
        done.update(ready)


def _swarm(value: Any, steps: Sequence[Step]) -> Swarm:
    m = _mapping("swarm", value, ("lanes", "min_lanes", "essential", "merge"),
                 ("lanes", "min_lanes", "essential", "merge"))
    lanes = _str_list("swarm.lanes", m["lanes"], min_len=1)
    used = {s.lane for s in steps}
    bad = [s.lane for s in steps if s.lane not in lanes]
    if bad:
        raise _fail("swarm.lanes", f"steps use undeclared lanes {sorted(set(bad))}")
    idle = [l for l in lanes if l not in used]
    if idle:
        raise _fail("swarm.lanes", f"lanes with no step {idle}")
    n = m["min_lanes"]
    if not isinstance(n, int) or isinstance(n, bool) or n < 1 or n > len(lanes):
        raise _fail("swarm.min_lanes", f"must be an integer in 1..{len(lanes)}")
    essential = _str_list("swarm.essential", m["essential"], lanes)
    if len(essential) != n:
        raise _fail("swarm.essential", f"must name exactly min_lanes={n} lanes")
    merge = _one_of("swarm.merge", m["merge"], MERGE_RULES)
    return Swarm(lanes, n, essential, merge)


def _dataset(value: Any) -> Dataset:
    m = _mapping("dataset", value, ("generator", "seed", "planted_truth", "public"),
                 ("generator", "seed", "planted_truth"))
    gen = m["generator"]
    if not isinstance(gen, str) or not _GENERATOR.match(gen):
        raise _fail("dataset.generator", f"{gen!r} must be avaloka.skills.datasets.<module>:<fn>")
    seed = m["seed"]
    if not isinstance(seed, int) or isinstance(seed, bool):
        raise _fail("dataset.seed", "must be an integer")
    truths: list[PlantedTruth] = []
    if not isinstance(m["planted_truth"], list) or not m["planted_truth"]:
        raise _fail("dataset.planted_truth", "must be a non-empty list")
    for i, t in enumerate(m["planted_truth"]):
        p = f"dataset.planted_truth[{i}]"
        tm = _mapping(p, t, ("id", "kind", "description"), ("id", "kind", "description"))
        if not isinstance(tm["id"], str) or not re.match(r"^[a-z][a-z0-9_]*$", tm["id"]):
            raise _fail(f"{p}.id", "must be a lowercase identifier")
        truths.append(PlantedTruth(tm["id"], _one_of(f"{p}.kind", tm["kind"], TRUTH_KINDS), str(tm["description"])))
    ids = [t.id for t in truths]
    if len(set(ids)) != len(ids):
        raise _fail("dataset.planted_truth", f"duplicate ids {ids}")
    public: list[PublicDataset] = []
    for i, d in enumerate(m.get("public", []) or []):
        p = f"dataset.public[{i}]"
        dm = _mapping(p, d, ("name", "url", "spdx", "attribution"), ("name", "url", "spdx", "attribution"))
        spdx = _one_of(f"{p}.spdx", dm["spdx"], PERMISSIVE_SPDX)
        public.append(PublicDataset(str(dm["name"]), str(dm["url"]), spdx, str(dm["attribution"])))
    return Dataset(gen, seed, tuple(truths), tuple(public))


def _checks(value: Any) -> tuple[tuple[str, ...], Mapping[str, str]]:
    """``checks`` entries are a check id or ``{id, guard}`` (v1.1). The id is the
    machine-checked part and must be in CHECKS; the guard is the sentence a reviewer
    reads, with the number in it."""
    if not isinstance(value, list) or not value:
        raise _fail("checks", "must be a non-empty list")
    ids: list[str] = []
    guards: dict[str, str] = {}
    for i, item in enumerate(value):
        p = f"checks[{i}]"
        if isinstance(item, dict):
            m = _mapping(p, item, ("id", "guard"), ("id", "guard"))
            cid = _one_of(f"{p}.id", m["id"], CHECKS)
            if not isinstance(m["guard"], str) or not m["guard"].strip() or "\n" in m["guard"].strip():
                raise _fail(f"{p}.guard", "must be one non-empty sentence")
            guards[cid] = m["guard"].strip()
        else:
            cid = _one_of(p, item, CHECKS)
        ids.append(cid)
    if len(set(ids)) != len(ids):
        raise _fail("checks", f"has duplicates {ids}")
    return tuple(ids), guards


def _sections(body: str) -> Mapping[str, str]:
    heads = list(_H2.finditer(body))
    titles = [h.group(1) for h in heads]
    required = list(BODY_SECTIONS)
    if titles[: len(required)] != required:
        raise _fail("body", f"sections must start {required} in order; got {titles}")
    extra = [t for t in titles[len(required):] if t not in OPTIONAL_SECTIONS]
    if extra:
        raise _fail("body", f"unknown sections {extra}; optional ones: {list(OPTIONAL_SECTIONS)}")
    if len(set(titles)) != len(titles):
        raise _fail("body", f"repeated sections in {titles}")
    out: dict[str, str] = {}
    for i, h in enumerate(heads):
        end = heads[i + 1].start() if i + 1 < len(heads) else len(body)
        text = body[h.end():end].strip()
        if not text:
            raise _fail("body", f"section {h.group(1)!r} is empty")
        out[h.group(1)] = text
    return out


def parse_skill(text: str, path: Path | None = None) -> Skill:
    """Parse one SKILL.md. Raises :class:`SkillError` naming the first bad field."""
    m = _FRONT.match(text)
    if not m:
        raise _fail("front matter", "file must start with a --- YAML block ---")
    try:
        fm = yaml.safe_load(m.group(1))
    except yaml.YAMLError as e:
        raise _fail("front matter", f"YAML error: {e}") from None
    fm = _mapping("front matter", fm, _TOP_KEYS, _TOP_REQUIRED)
    name = fm["name"]
    if not isinstance(name, str) or not _KEBAB.match(name):
        raise _fail("name", f"{name!r} is not kebab-case")
    version = fm["version"]
    if not isinstance(version, str) or not _VERSION.match(version):
        raise _fail("version", f'must be a "MAJOR.MINOR" string, got {version!r}')
    status = _one_of("status", fm["status"], STATUSES)
    description = fm["description"]
    if not isinstance(description, str) or not description.strip() or "\n" in description.strip():
        raise _fail("description", "must be one non-empty line")
    domain = _one_of("domain", fm["domain"], DOMAINS)
    level = _one_of("level", fm["level"], LEVELS)
    editions = _str_list("editions", fm["editions"], EDITIONS, min_len=1)
    src = _mapping("sources", fm.get("sources", {"min": 1, "max": 1}), ("min", "max"), ("min", "max"))
    smin, smax = src["min"], src["max"]
    if not all(isinstance(v, int) and not isinstance(v, bool) and v >= 1 for v in (smin, smax)) or smin > smax:
        raise _fail("sources", "min and max must be integers with 1 <= min <= max")
    roles = _mapping("roles", fm["roles"], ("required", "optional"), ("required",))
    required = _roles("roles.required", roles["required"])
    if not required:
        raise _fail("roles.required", "needs at least one role")
    optional = _roles("roles.optional", roles.get("optional"))
    overlap = set(r.role for r in required) & set(r.role for r in optional)
    if overlap:
        raise _fail("roles", f"{sorted(overlap)} are both required and optional")
    role_names = [r.role for r in required + optional]
    steps = _steps(fm["steps"], role_names)
    checks, guards = _checks(fm["checks"])
    outputs = _str_list("outputs", fm["outputs"], OUTPUTS, min_len=1)
    swarm = _swarm(fm["swarm"], steps)
    if any(e in PREVIEW_EDITIONS for e in editions) and swarm.min_lanes > PREVIEW_MAX_LANES:
        raise _fail("swarm.min_lanes", f"{swarm.min_lanes} > {PREVIEW_MAX_LANES} but the skill is offered in {PREVIEW_EDITIONS}")
    dataset = _dataset(fm["dataset"])
    questions = _str_list("questions", fm["questions"], min_len=3)
    references = _str_list("references", fm["references"])
    for i, r in enumerate(references):
        if "http://" in r or "https://" in r:
            raise _fail(f"references[{i}]", "topic names only, no URLs")
    blogs = fm.get("blogs", [])
    if not isinstance(blogs, list) or any(not isinstance(b, int) or isinstance(b, bool) or not 1 <= b <= 100
                                          for b in blogs):
        raise _fail("blogs", "must be a list of integers in 1..100")
    sections = _sections(m.group(2))
    return Skill(name, version, status, description.strip(), domain, level, editions, smin, smax,
                 required, optional, steps, checks, outputs, swarm, dataset, questions, references,
                 sections, path, guards, tuple(blogs))


def load_skill(path: str | Path) -> Skill:
    p = Path(path)
    skill = parse_skill(p.read_text(encoding="utf-8"), p)
    problems = validate(skill)
    if problems:
        raise SkillError(f"{p}: " + "; ".join(problems))
    return skill


# ── validation and resolution ──────────────────────────────────────────────

def validate(skill: Skill) -> list[str]:
    """What parsing cannot see: the file's place in the tree."""
    problems: list[str] = []
    if skill.path is not None:
        if skill.path.name != "SKILL.md":
            problems.append(f"file must be named SKILL.md, not {skill.path.name}")
        if skill.path.parent.name != skill.name:
            problems.append(f"name {skill.name!r} != directory {skill.path.parent.name!r}")
        if skill.path.parent.parent.name != skill.domain:
            problems.append(f"domain {skill.domain!r} != directory {skill.path.parent.parent.name!r}")
    return problems


@dataclass(frozen=True)
class Resolution:
    """Which of a skill's references exist today. ``complete`` is what ``ready`` means."""
    skill_id: str
    status: str
    unresolved_uses: tuple[str, ...]
    generator_resolved: bool

    @property
    def complete(self) -> bool:
        return not self.unresolved_uses and self.generator_resolved

    @property
    def consistent(self) -> bool:
        """ready ⇔ complete. A planned skill that resolves must be promoted; a ready one that does not is broken."""
        return (self.status == "ready") == self.complete

    def missing(self) -> list[str]:
        out = list(self.unresolved_uses)
        if not self.generator_resolved:
            out.append("generator")
        return out


def _generator_resolves(spec: str) -> bool:
    mod, _, fn = spec.partition(":")
    try:
        return callable(getattr(import_module(mod), fn, None))
    except ImportError:
        return False


def resolve(skill: Skill) -> Resolution:
    unresolved: list[str] = []
    for s in skill.steps:
        if s.kind == "recipe":
            continue                                # parse already checked RECIPE_IDS
        if s.kind == "primitive" and not _prim.PRIMITIVES[s.target].resolve():
            unresolved.append(s.uses)
        # sql steps resolve by construction: the engine runs them as text
    return Resolution(skill.id, skill.status, tuple(dict.fromkeys(unresolved)),
                      _generator_resolves(skill.dataset.generator))


SKILLS_ROOT = Path(__file__).resolve().parent


def discover(root: str | Path = SKILLS_ROOT) -> list[Path]:
    """Every ``<domain>/<name>/SKILL.md`` under ``root``, sorted."""
    return sorted(p for p in Path(root).glob("*/*/SKILL.md"))


def load_all(root: str | Path = SKILLS_ROOT) -> list[Skill]:
    return [load_skill(p) for p in discover(root)]
