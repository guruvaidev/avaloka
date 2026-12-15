"""Typed specialist planning, routing, cartography, and answer review."""

from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass, field
from typing import Any, Iterable, Mapping, Optional


@dataclass(frozen=True)
class QuestionPlan:
    question: str
    output_shape: str
    numeric_result_required: bool
    return_only: bool
    statistical_intent: str
    prediction_intent: str
    transforms: tuple[str, ...]
    join_required: bool
    unstructured_required: bool
    temporal_required: bool
    ambiguities: tuple[str, ...] = ()

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class SourceMap:
    source_types: tuple[str, ...]
    schema_terms: tuple[str, ...]
    multi_source: bool

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class ReviewVerdict:
    status: str  # pass | repair | cannot_verify
    findings: tuple[str, ...]
    covered_outputs: tuple[str, ...]


@dataclass(frozen=True)
class TableSchema:
    """What the source itself says about one table: the facts a refusal is checked against."""

    columns: tuple[str, ...]
    rows: Optional[int] = None
    #: distinct values per column, where known (a "too few groups" claim needs it)
    distinct: Mapping[str, int] = field(default_factory=dict)


@dataclass(frozen=True)
class SourceSchema:
    tables: Mapping[str, TableSchema]


_STATISTICAL_TEST = re.compile(
    r"\b(chi[- ]?square|hypothesis test|p[- ]?value|statistically significant|confidence interval|association between)\b",
    re.IGNORECASE,
)
_EXPERIMENT = re.compile(r"\b(a/?b test|experiment|randomi[sz]ed|treatment|control group|minimum detectable effect|power analysis)\b", re.IGNORECASE)
_DESCRIPTIVE = re.compile(r"\b(how many|how much|count|number of|total|sum|average|mean|median|fraction|proportion|percentage|percent|rate|statistic|revenue|volatility|returns?(?!\s+(?:only|just|the|a|an|all|each)\b)|correlation|quantile|moving average|ema|standard deviation)\b", re.IGNORECASE)
# The answer must contain a number only when the question asks for a quantity.
# A quantity word that merely picks the answer ("the row with the highest
# average yield") does not. When in doubt, do not require one: a wrong
# requirement discards a correct answer, and the evidence checks still apply.
_QUANTITY = (r"(?:number|count|average|mean|median|total|sum|fraction|proportion|percentage|percent|"
             r"ratio|share|rate|statistic|revenue|volatility|(?:overall|annual|cumulative|period)\s+return)s?")
# Words allowed between the asking words and the quantity. A connector means the
# quantity describes something else, which is then what was asked for.
_FILLER = r"(?:(?!(?:with|of|for|by|in|on|that|which|who|whose|where|having)\b)[\w'’-]+\s+)"
_QUANTITY_ASK = re.compile(
    r"\bhow\s+(?:many|much)\b"
    r"|\bwhat(?:'s|\s+is|\s+was|\s+are|\s+were)\s+" + _FILLER + r"{0,4}?" + _QUANTITY + r"\b"
    r"|\bwhat\s+" + _QUANTITY + r"\b"
    r"|\b(?:calculate|compute|give|report|show|find|include|provide|state|tell)\s+(?:me\s+)?"
    + _FILLER + r"{0,4}?" + _QUANTITY + r"\b"
    r"|\b(?:and|plus|along\s+with)\s+(?:the|its|their)\s+(?:total\s+|average\s+)?" + _QUANTITY + r"\b"
    r"|^\W*(?:the\s+)?(?:overall\s+)?(?:count|average|mean|median|total|sum|number|percentage|proportion|revenue)\b",
    re.IGNORECASE,
)
_TEMPORAL = re.compile(r"\b(since|between|during|before|after|latest|earliest|year|month|quarter|date|daily|weekly|annual|20\d{2}|19\d{2})\b", re.IGNORECASE)
_UNSTRUCTURED = re.compile(r"\b(free[- ]?text|unstructured|transcripts?|descriptions?|documents?|comments?|e-?mails?|notes|semantic)\b", re.IGNORECASE)
# "which" followed by a plural noun asks for several things.
_LIST_OUTPUT = re.compile(r"\b(list|top\s+\d+|which\s+\d+|return all|what are|which\s+(?!(?:has|was|is|does|this|its)\b)[a-z]+(?<![siu])s)\b", re.IGNORECASE)
# Several facts about each thing found.
_TABLE_OUTPUT = re.compile(r"\b(as a table|for each|along with|and (?:its|their)|include (?:its|their))\b", re.IGNORECASE)
_BARE_ANSWER = re.compile(r"\b(?:return|reply|answer|respond)(?:\s+with)?\s+(?:only|just)\b|\bonly\s+return\b", re.IGNORECASE)


def numeric_result_required(text: str) -> bool:
    """Whether the answer itself must contain a number."""
    return bool(_QUANTITY_ASK.search(text))


def build_question_plan(question: Any, database_description: str = "") -> QuestionPlan:
    text = question if isinstance(question, str) else json.dumps(question, sort_keys=True, default=str)
    lower = text.casefold()
    return_only = bool(_BARE_ANSWER.search(text))
    output_shape = "list" if _LIST_OUTPUT.search(text) else "scalar"
    if _TABLE_OUTPUT.search(text):
        output_shape = "table"
    if not return_only and any(marker in lower for marker in ("explain", "why", "recommend", "summary")):
        output_shape = "narrative"

    if _EXPERIMENT.search(text):
        statistical_intent = "experimental"
    elif _STATISTICAL_TEST.search(text):
        statistical_intent = "inferential"
    elif _DESCRIPTIVE.search(text) or numeric_result_required(text):
        statistical_intent = "descriptive"
    else:
        statistical_intent = "none"

    prediction_intent = "none"
    if re.search(r"\b(prediction interval|prediction set|coverage|conformal)\b", text, re.IGNORECASE):
        prediction_intent = "interval"
    elif re.search(r"\b(predict|forecast|score)\b", text, re.IGNORECASE):
        prediction_intent = "point"

    transforms: list[str] = []
    for name, pattern in (
        ("log10", r"\blog10|log[- ]?transform"),
        ("ema", r"\bexponential moving average|\bema\b"),
        ("volatility", r"\bvolatility"),
        ("period_return", r"\b(?:overall|total|period|cumulative|annual) returns?"),
        ("ratio", r"\bfraction|proportion|percentage|percent|rate\b"),
        ("temporal", _TEMPORAL.pattern),
    ):
        if re.search(pattern, text, re.IGNORECASE):
            transforms.append(name)

    description = database_description.casefold()
    source_markers = sum(marker in description for marker in ("postgres", "mongodb", "sqlite", "duckdb", "mysql"))
    join_required = bool(re.search(r"\b(join|across (?:all |multiple )?(?:sources|databases|tables)|associated with|corresponding)\b", text, re.IGNORECASE)) or source_markers > 1
    unstructured = bool(_UNSTRUCTURED.search(text)) or "unstructured" in description
    if join_required:
        transforms.append("normalize_join_keys")
    if unstructured:
        transforms.append("bounded_text_extraction")
    if "mongodb" in description or "nested" in description or "json" in description:
        transforms.append("nested_projection")

    ambiguities: list[str] = []
    if re.search(r"\bsignificantly\b", text, re.IGNORECASE) and not re.search(r"\b(alpha|p[- ]?value|confidence|compared with|than)\b", text, re.IGNORECASE):
        ambiguities.append("significance criterion is not explicit; use a documented default or ask")
    return QuestionPlan(
        question=text.strip(), output_shape=output_shape,
        numeric_result_required=numeric_result_required(text),
        return_only=return_only, statistical_intent=statistical_intent,
        prediction_intent=prediction_intent,
        transforms=tuple(dict.fromkeys(transforms)), join_required=join_required,
        unstructured_required=unstructured, temporal_required=bool(_TEMPORAL.search(text)),
        ambiguities=tuple(ambiguities),
    )


def build_source_map(database_description: str) -> SourceMap:
    lower = database_description.casefold()
    source_types = tuple(
        name for name, markers in (
            ("postgresql", ("postgres", "postgresql")),
            ("mongodb", ("mongo", "mongodb")),
            ("sqlite", ("sqlite",)),
            ("duckdb", ("duckdb",)),
            ("mysql", ("mysql",)),
            ("files", ("csv", "parquet", "jsonl", "file")),
        ) if any(marker in lower for marker in markers)
    )
    terms = re.findall(r"(?im)^\s*(?:table|collection|database|source)\s*[:=-]\s*([A-Za-z0-9_.-]+)", database_description)
    return SourceMap(source_types, tuple(dict.fromkeys(terms))[:50], len(source_types) > 1)


def route_specialists(plan: QuestionPlan, source_map: SourceMap) -> tuple[str, ...]:
    route: list[str] = ["cartographer"]
    if plan.transforms or plan.join_required or plan.unstructured_required or source_map.multi_source:
        route.append("transformer")
    if plan.statistical_intent != "none":
        route.append("statistician")
    if plan.statistical_intent == "experimental":
        route.append("experimenter")
    if plan.prediction_intent == "interval":
        route.append("calibrator")
    route.append("skeptic")
    return tuple(route)


def specialist_context(plan: QuestionPlan, source_map: SourceMap, route: Iterable[str]) -> str:
    payload = {
        "question_plan": plan.as_dict(),
        "source_map": source_map.as_dict(),
        "specialists": list(route),
        "instructions": (
            "Treat this as an evidence contract. Inspect before selecting fields; "
            "verify join grain and denominators; use deterministic calculations; "
            "satisfy the exact output shape. Proposed specialist names do not grant "
            "new tools—use only the supplied read-only tools."
        ),
    }
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)


# ---- grounded refusals -------------------------------------------------------
# A refusal has no digit, so the numeric rule below would fail it. It is accepted
# only when the thing it says is missing really is missing from the schema the
# mission was given. No model is asked; a claim that cannot be checked here is not
# accepted by this path and goes through the ordinary rules.
_NUMBER_WORDS = {w: i for i, w in enumerate(
    "zero one two three four five six seven eight nine ten".split())}
_NAME = r"(?:[`'\"“‘]\s*([^`'\"”’]{1,60}?)\s*[`'\"”’]|([A-Za-z][\w\-]*(?:[ _][A-Za-z][\w\-]*){0,2}))"
_KIND = r"(?:column|field|variable|attribute)"
_ABSENT = (r"(?:does not|doesn't|do not|don't|is not|isn't|are not|aren't|was not|wasn't|"
           r"is missing|are missing|is absent|not)")
# (pattern, kind): the entity is group 1 or 2 of the _NAME pair inside it
_COLUMN_CLAIMS = tuple(re.compile(p, re.IGNORECASE) for p in (
    rf"\b(?:there (?:is|are)|i (?:see|found|find)|contains?|has|have|with)\s+no\s+{_NAME}\s+{_KIND}s?\b",
    rf"\bno\s+{_KIND}s?\s+(?:named|called)\s+{_NAME}",
    rf"\bno\s+{_KIND}s?\s+{_NAME}\s+(?:exists?|in the (?:data|table|dataset))",
    rf"\b{_KIND}s?\s+{_NAME}\s+(?:does not|doesn't|do not|is not|isn't|is missing|is absent|was not|cannot be found|could not be found)\s*(?:exist|present|found|in|available|part|a column)?",
    rf"\b(?:does not|doesn't|do not|don't)\s+(?:have|contain|include)\s+(?:a|an|any|the)\s+{_NAME}\s+{_KIND}\b",
    rf"\bno\s+{_NAME}\s+{_KIND}s?\b",
))
_TABLE_CLAIMS = tuple(re.compile(p, re.IGNORECASE) for p in (
    rf"\b(?:there (?:is|are)|i (?:see|found|find))\s+no\s+{_NAME}\s+(?:table|sheet|file|dataset|collection)s?\b",
    rf"\bno\s+(?:table|sheet|file|dataset|collection)s?\s+(?:named|called)\s+{_NAME}",
    rf"\b(?:table|sheet|file|dataset|collection)s?\s+{_NAME}\s+(?:does not|doesn't|is not|isn't|is missing|is absent)\s*(?:exist|present|found|available)?",
))
_COUNT = r"(\d+|zero|one|two|three|four|five|six|seven|eight|nine|ten)"
_UNIT = r"(rows?|records?|observations?|samples?|data points?|entries|groups?|categories|levels?|distinct values?)"
_SHORT_CLAIMS = tuple(re.compile(p, re.IGNORECASE) for p in (
    rf"\bonly\s+{_COUNT}\s+{_UNIT}\b",
    rf"\b(?:has|have|contains?|with)\s+just\s+{_COUNT}\s+{_UNIT}\b",
    rf"\bfewer than\s+{_COUNT}\s+{_UNIT}\b",
))
_SHORT_FEWER = re.compile(r"\bfewer than\b", re.IGNORECASE)
_REFUSAL_CUE = re.compile(
    r"\b(cannot|can't|can not|could not|couldn't|unable|not possible|no way|"
    r"insufficient|not enough|too few|no|not|missing|absent|only|fewer)\b", re.IGNORECASE)


def _norm(name: str) -> str:
    """Case, spaces, underscores, hyphens and a plural s ignored; nothing else."""
    n = re.sub(r"[\s_\-]+", "", name.casefold())
    return n[:-1] if len(n) > 3 and n.endswith("s") and not n.endswith("ss") else n


def _tokens(name: str) -> set[str]:
    return {t[:-1] if len(t) > 3 and t.endswith("s") else t
            for t in re.split(r"[\s_\-]+", re.sub(r"([a-z])([A-Z])", r"\1 \2", name).casefold()) if t}


def _related(entity: str, existing: str) -> bool:
    """Near enough that "absent" cannot be decided without guessing (revenue vs revenue_usd)."""
    a, b = _tokens(entity), _tokens(existing)
    return bool(a and b and (a <= b or b <= a))


def _count(token: str) -> int:
    return int(token) if token.isdigit() else _NUMBER_WORDS[token.casefold()]


def grounded_refusal(answer: str, schema: Optional[SourceSchema]) -> Optional[str]:
    """Why ``answer`` is a refusal that checks out against ``schema``, or None.

    Accepted only when every claim found is checkable AND true: a named column or
    table that is absent (exact match after case/space/underscore/plural
    normalisation; a name merely related to an existing one is not decided here),
    or a stated row/group count that equals what the schema records (or is below a
    stated "fewer than" bound). A claim that names something that exists, a claim
    that cannot be checked, or no claim at all gives None.
    """
    if schema is None or not schema.tables or not _REFUSAL_CUE.search(answer):
        return None
    text = re.sub(r"(?m)^\s*ANSWER:.*$", "", answer)
    tables = dict(schema.tables)
    columns = {c for t in tables.values() for c in t.columns}
    facts: list[str] = []

    def entities(patterns: Iterable[re.Pattern]) -> list[str]:
        found: list[str] = []
        for pat in patterns:
            for m in pat.finditer(text):
                name = next((g for g in m.groups() if g), "").strip()
                if name:
                    found.append(name)
        return found

    for name in entities(_TABLE_CLAIMS):
        if any(_norm(name) == _norm(t) or _related(name, t) for t in tables):
            return None
        facts.append(f"no table {name!r}")
    for name in dict.fromkeys(entities(_COLUMN_CLAIMS)):
        if any(_norm(name) == _norm(c) or _related(name, c) for c in columns):
            return None
        facts.append(f"no column {name!r}")
    for pat in _SHORT_CLAIMS:
        for m in pat.finditer(text):
            n, unit = _count(m.group(1)), m.group(2).casefold()
            fewer = bool(_SHORT_FEWER.match(m.group(0)))
            groups = unit.startswith(("group", "categor", "level", "distinct"))
            sizes = ([d for t in tables.values() for d in t.distinct.values()] if groups
                     else [t.rows for t in tables.values() if t.rows is not None])
            if not sizes:
                return None                            # not recorded: cannot be checked
            if not any((s < n) if fewer else (s == n) for s in sizes):
                return None
            facts.append(f"{m.group(0).lower()} (schema agrees)")
    return "; ".join(facts) or None


#: Prefix of the findings the data-quality rule adds, so the mission can tell them apart.
QUALITY_PREFIX = "data quality: "


def unmentioned_findings(quality: Iterable[Any], answer: str) -> list[Any]:
    from .quality import unmentioned
    return unmentioned(tuple(quality), answer)


def review_answer(
    plan: QuestionPlan,
    answer: str,
    *,
    evidence_refs: Iterable[str],
    successful_evidence: int,
    schema: Optional[SourceSchema] = None,
    quality: Iterable[Any] = (),
) -> ReviewVerdict:
    """Independent, deterministic answer-shape/evidence gate.

    A refusal that names something missing is accepted without a number only when
    :func:`grounded_refusal` finds it true against ``schema``. ``quality`` are the
    findings of :func:`avaloka.data_agent.quality.evaluate`: an answer that states a
    number while a relevant blocking finding goes unmentioned is sent back, with the
    sentence to add.
    """
    text = answer.strip()
    grounded = grounded_refusal(text, schema)
    findings: list[str] = []
    if not text:
        findings.append("answer is empty")
    if successful_evidence <= 0:
        findings.append("answer has no successful data evidence")
    if not tuple(evidence_refs) and successful_evidence > 0:
        findings.append("explicit evidence references were omitted; attach all retained evidence")
    if plan.numeric_result_required and not grounded and not re.search(r"[-+]?\d", text):
        findings.append("the question requires a numeric result but the answer contains no number")
    if plan.return_only:
        if "\n\n" in text or re.search(r"(?i)\b(here is|based on|because|i found|the answer is)\b", text):
            findings.append("the user requested return-only output but the answer adds explanation")
    if plan.output_shape == "scalar" and plan.return_only and len(text.splitlines()) > 1:
        findings.append("the requested scalar answer spans multiple lines")
    for f in unmentioned_findings(quality, text):
        findings.append(f"{QUALITY_PREFIX}{f.code}: the answer states a number without the caution; "
                        f"add this sentence: {f.sentence}")
    unsupported = re.search(r"(?i)\b(i (?:cannot|could not|was unable)|not enough information)\b", text)
    if unsupported and successful_evidence and not grounded:
        findings.append("the answer abandons the task despite retained evidence")
    status = "repair" if findings else "pass"
    return ReviewVerdict(status, tuple(findings), ("answer",) if text else ())
