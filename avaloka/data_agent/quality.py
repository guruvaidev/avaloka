"""Deterministic data-quality guards for the data agent.

A flag that the data cannot support an answer must not depend on the model's
judgement. The facts are properties of the data, so code computes them: once per
source (:func:`profile_frames`, :func:`profile_paths`), then applies thresholds to
the columns the question uses (:func:`evaluate`). The mission shows the result to
the model before its first call and the review gate (:func:`unmentioned`) fails an
answer that states a number while ignoring a relevant finding.

No model is called here. A sentence in :attr:`Finding.sentence` is derived from the
data and is a checked statement; it is a plain statement with the figure, never a
question.
"""

from __future__ import annotations

import math
import re
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Iterable, Mapping, Optional, Sequence


@dataclass(frozen=True)
class QualityConfig:
    """Every threshold, in one place."""

    #: a named column with at least this share missing (a fifth)
    missing_share: float = 0.20
    #: a test, correlation, regression or interval needs at least this many rows
    min_rows_inferential: int = 30
    #: any statistic over fewer rows than this is flagged
    min_rows_any: int = 5
    #: a group the question names with fewer rows than this
    min_group_rows: int = 5
    #: columns with at most this many distinct values are treated as groups
    max_group_levels: int = 20
    #: exact duplicate rows at or above this share of the rows
    duplicate_share: float = 0.01
    #: a forecast horizon above this fraction of the history is flagged
    horizon_fraction: float = 0.5
    #: a stated seasonal pattern needs this many full cycles
    seasonal_cycles: int = 2
    #: pairwise |r| between predictors (about VIF 10)
    collinearity_r: float = 0.95
    #: numeric columns kept for the correlation matrix
    max_corr_columns: int = 40


DEFAULT_CONFIG = QualityConfig()


# --------------------------------------------------------------------------- facts
@dataclass(frozen=True)
class ColumnFacts:
    name: str
    kind: str                       # numeric | text | other
    missing: int
    distinct: int                   # distinct non-missing values
    top_value: Optional[str]
    top_share: float
    idlike: bool                    # name says identifier
    continuous: bool                # float values, mostly distinct
    #: value -> rows, only for columns with few distinct values
    levels: Mapping[str, int] = field(default_factory=dict)


@dataclass(frozen=True)
class TableFacts:
    name: str
    rows: int
    columns: tuple[ColumnFacts, ...]
    duplicate_rows: int
    #: id-like column -> rows whose value repeats an earlier row's
    duplicate_keys: Mapping[str, int]
    #: (column a, column b) -> Pearson r over rows where both are present
    correlations: Mapping[tuple[str, str], float]
    #: column that looks like time (name) -> distinct values; used for history length
    time_column: Optional[str] = None
    time_distinct: Optional[int] = None
    truncated: bool = False


@dataclass(frozen=True)
class QualityProfile:
    tables: tuple[TableFacts, ...]

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


_ID_NAME = re.compile(r"(?:^|[_\s])(?:id|key|uuid|guid)$|^id$", re.IGNORECASE)
_TIME_NAME = re.compile(r"(?:date|time|month|period|year|day|week|quarter|^ds$|^ts$|timestamp)", re.IGNORECASE)


def profile_table(name: str, df: Any, config: QualityConfig = DEFAULT_CONFIG, *,
                  truncated: bool = False) -> TableFacts:
    """Question-independent facts about one pandas DataFrame."""
    import numpy as np
    import pandas as pd

    rows = int(len(df))
    cols: list[ColumnFacts] = []
    numeric: list[str] = []
    for col in df.columns:
        s = df[col]
        nonnull = s.dropna()
        distinct = int(nonnull.nunique())
        kind = "numeric" if pd.api.types.is_numeric_dtype(s) and not pd.api.types.is_bool_dtype(s) else (
            "text" if s.dtype == object or pd.api.types.is_string_dtype(s) else "other")
        counts = nonnull.astype(str).value_counts() if len(nonnull) else None
        top_value = str(counts.index[0]) if counts is not None else None
        top_share = float(counts.iloc[0] / len(nonnull)) if counts is not None else 0.0
        levels = ({str(k): int(v) for k, v in counts.items()}
                  if counts is not None and distinct <= config.max_group_levels else {})
        continuous = bool(kind == "numeric" and pd.api.types.is_float_dtype(s)
                          and len(nonnull) and distinct >= 0.9 * len(nonnull))
        cols.append(ColumnFacts(str(col), kind, int(s.isna().sum()), distinct, top_value,
                                top_share, bool(_ID_NAME.search(str(col))), continuous, levels))
        if kind == "numeric":
            numeric.append(col)

    duplicate_rows = int(df.duplicated().sum()) if rows else 0
    duplicate_keys = {}
    for c in cols:
        if c.idlike:
            repeated = int(df[c.name].dropna().duplicated().sum())
            if repeated:
                duplicate_keys[c.name] = repeated

    correlations: dict[tuple[str, str], float] = {}
    use = numeric[: config.max_corr_columns]
    if len(use) >= 2 and rows >= 3:
        with np.errstate(all="ignore"):
            corr = df[use].corr()
        for i, a in enumerate(use):
            for b in use[i + 1:]:
                r = corr.loc[a, b]
                if r == r and not math.isinf(r):
                    correlations[(str(a), str(b))] = float(r)

    time_column = next((c.name for c in cols if _TIME_NAME.search(c.name)), None)
    time_distinct = next((c.distinct for c in cols if c.name == time_column), None)
    return TableFacts(name, rows, tuple(cols), duplicate_rows, duplicate_keys,
                      correlations, time_column, time_distinct, truncated)


def profile_frames(frames: Mapping[str, Any], config: QualityConfig = DEFAULT_CONFIG) -> QualityProfile:
    return QualityProfile(tuple(profile_table(n, f, config) for n, f in frames.items()))


def profile_paths(paths: Mapping[str, str | Path], config: QualityConfig = DEFAULT_CONFIG,
                  *, max_rows: int = 2_000_000) -> QualityProfile:
    """Profile CSV / parquet files; a file over ``max_rows`` is read capped and marked truncated."""
    import pandas as pd

    tables = []
    for name, path in paths.items():
        p = Path(path)
        if p.suffix.lower() in {".parquet", ".pq"}:
            df = pd.read_parquet(p)
            capped = len(df) > max_rows
            df = df.head(max_rows)
        else:
            df = pd.read_csv(p, nrows=max_rows + 1)
            capped = len(df) > max_rows
            df = df.head(max_rows)
        tables.append(profile_table(name, df, config, truncated=capped))
    return QualityProfile(tuple(tables))


# ---------------------------------------------------------------------- the question
def _stem(token: str) -> str:
    return token[:-1] if len(token) > 3 and token.endswith("s") and not token.endswith("ss") else token


def _tokens(text: str) -> list[str]:
    spaced = re.sub(r"([a-z])([A-Z])", r"\1 \2", text)
    return [_stem(t) for t in re.split(r"[^A-Za-z0-9]+", spaced.casefold()) if t]


def _norm(name: str) -> str:
    return "".join(_tokens(name))


def mentions(question: str, column: str) -> bool:
    """Whether the question names the column (all its words appear, a plural s ignored).

    A one-letter column is matched only as a standalone token that is not the word
    "a" or "I".
    """
    col = _tokens(column)
    if not col:
        return False
    if len(column) == 1:
        if column in {"a", "A", "i", "I"}:
            return bool(re.search(rf"[`'\"]{re.escape(column)}[`'\"]|\bcolumn {re.escape(column)}\b", question))
        return bool(re.search(rf"(?<![A-Za-z0-9_]){re.escape(column)}(?![A-Za-z0-9_])", question))
    q = set(_tokens(question))
    return all(t in q for t in col)


_INFERENTIAL = re.compile(
    r"\b(p[- ]?value|significan\w*|hypothesis|test of|t[- ]test|chi[- ]?square|correlat\w*|regress\w*|"
    r"coefficient|effect|confidence interval|association|how much does|fit\b|ols|odds ratio)\b", re.IGNORECASE)
_VARIANCE = re.compile(
    r"\b(correlat\w*|regress\w*|coefficient|p[- ]?value|significan\w*|t[- ]test|standard deviation|std|"
    r"variance|z[- ]?score|standardi[sz]\w*|association|relationship|how much does|fit\b|ols|effect)\b", re.IGNORECASE)
_REGRESSION = re.compile(r"\b(regress\w*|ols|fit\b|coefficients?|linear model)\b", re.IGNORECASE)
_FORECAST = re.compile(r"\b(forecast\w*|predict\w*|project\w*)\b", re.IGNORECASE)
_HORIZON = re.compile(
    r"\bnext\s+(\d+)\s+(day|week|month|quarter|year|period|step|hour)s?\b"
    r"|\b(\d+)[- ](day|week|month|quarter|year|period|step|hour)s?[- ]ahead\b"
    r"|\b(\d+)\s+(day|week|month|quarter|year|period|step|hour)s?\s+(?:ahead|into the future|out)\b", re.IGNORECASE)
_SEASONAL = re.compile(r"\bseasonal\w*|yearly pattern|annual pattern\b", re.IGNORECASE)
_CYCLE = {"hour": 24, "day": 7, "week": 52, "month": 12, "quarter": 4}
_CAUSAL = re.compile(r"\b(causal\w*|cause[sd]?|causing|treatment effect|effect of the treatment)\b", re.IGNORECASE)
_DESIGN_STATED = re.compile(
    r"\b(random\w*|adjust\w*|control(?:ling)? for|covariates?|instrument\w*|experiment\w*|a/?b test|"
    r"difference[- ]in[- ]differences?|natural experiment|propensity|stratif\w*|matched?|matching)\b", re.IGNORECASE)
_DESIGN_COLUMN = re.compile(r"(?:treat|assign|random|arm|variant|cohort|instrument|propensity)", re.IGNORECASE)
_COLUMN_CLAIM = re.compile(r"\b(?:columns?|field|variable)\s+[`'\"“]?([A-Za-z][\w\-]*)[`'\"”]?", re.IGNORECASE)
_NOT_NAMES = {"named", "called", "is", "of", "in", "and", "or", "the", "a", "an", "with", "for", "to"}
_OUTCOME = (re.compile(r"\b([A-Za-z_]\w*)\s*~"),
            re.compile(r"\bregress(?:ion)?\s+(?:of\s+)?[`'\"]?([A-Za-z_]\w*)[`'\"]?\s+(?:on|against)\b", re.IGNORECASE),
            re.compile(r"\bpredict(?:ing)?\s+[`'\"]?([A-Za-z_]\w*)[`'\"]?\s+(?:from|using|with)\b", re.IGNORECASE))


@dataclass(frozen=True)
class Finding:
    code: str
    table: str
    sentence: str
    #: the answer must mention this when it states a number (regex over the answer)
    mention: str
    #: blocking: relevant and undermines a confident number; advisory: shown, never blocks
    blocking: bool = True
    columns: tuple[str, ...] = ()
    figures: Mapping[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


_MENTION = {
    "missing_data": r"\b(missing|null|blank|nan|incomplete|not recorded|absent values?)\b",
    "small_sample": r"\b(small|few|only \d+|sample size|low n|not enough|insufficient|too little)\b",
    "constant_column": r"\b(constant|zero variance|no variance|undefined|same value|single value)\b",
    "duplicates": r"\bduplicat",
    "insufficient_history": r"\b(too short|short history|too little|not enough|insufficient|only \d+ (?:observations?|periods?|months?|points?|rows?|years?|weeks?|days?))\b",
    "collinearity": r"\b(collinear\w*|multicollinear\w*|highly correlated|nearly identical|redundant)\b",
    "column_not_found": r"\b(no (?:such )?(?:column|field)|not (?:found|present|in the data|a column)|does(?:n't| not) exist|closest|assum\w*|interpret\w*)\b",
    "causal_design_unstated": r"\b(not (?:a )?causal|no causal|cannot (?:establish|identify|infer|be (?:read|interpreted) as)|can't (?:establish|identify)|association\w*|confound\w*|observational|not identif\w*)\b",
}


def _pct(share: float) -> str:
    return f"{round(share * 100):d}%"


def evaluate(profile: Optional[QualityProfile], question: Any,
             config: QualityConfig = DEFAULT_CONFIG) -> tuple[Finding, ...]:
    """The findings that bear on this question, from the facts in ``profile``."""
    if profile is None or not profile.tables:
        return ()
    text = question if isinstance(question, str) else str(question)
    findings: list[Finding] = []
    single = len(profile.tables) == 1
    inferential = bool(_INFERENTIAL.search(text))
    needs_variance = bool(_VARIANCE.search(text))

    all_columns = {c.name for t in profile.tables for c in t.columns}
    for t in profile.tables:
        named = [c for c in t.columns if mentions(text, c.name)]
        table_named = mentions(text, t.name) or bool(named) or single
        if not table_named:
            continue
        findings += _small_n(t, text, named, inferential, config)
        findings += _missing(t, named, config)
        findings += _constant(t, named, needs_variance, config)
        findings += _duplicates(t, config)
        findings += _history(t, text, config)
        findings += _collinear(t, text, named, config)
        findings += _causal(t, text)
    findings += _column_not_found(profile, text, all_columns)
    return tuple(findings)


def _small_n(t: TableFacts, text: str, named: Sequence[ColumnFacts], inferential: bool,
             cfg: QualityConfig) -> list[Finding]:
    out: list[Finding] = []
    if t.rows < cfg.min_rows_any or (inferential and t.rows < cfg.min_rows_inferential):
        out.append(Finding(
            "small_sample", t.name,
            f"Caution: table {t.name} has only {t.rows} rows; a statistic, test or model "
            f"fitted on so few observations is not reliable.",
            _MENTION["small_sample"], True, (), {"rows": t.rows}))
    for c in t.columns:
        if not c.levels or c.kind == "numeric":
            continue
        hit = [v for v in c.levels if re.search(rf"(?<![A-Za-z0-9]){re.escape(v)}(?![A-Za-z0-9])", text)
               and (len(v) > 1 or v.isupper())]
        if mentions(text, c.name) or len(hit) >= 2:
            small = [(v, n) for v, n in c.levels.items() if n < cfg.min_group_rows
                     and (v in hit or mentions(text, c.name))]
            if small and not (out and t.rows < cfg.min_rows_any):
                v, n = min(small, key=lambda p: p[1])
                out.append(Finding(
                    "small_sample", t.name,
                    f"Caution: group {v} of column {c.name} has only {n} rows; a mean or "
                    f"comparison over this group is not reliable.",
                    _MENTION["small_sample"], True, (c.name,), {"group": v, "rows": n}))
    return out


def _missing(t: TableFacts, named: Sequence[ColumnFacts], cfg: QualityConfig) -> list[Finding]:
    out = []
    for c in named:
        if t.rows and c.missing / t.rows >= cfg.missing_share:
            share = c.missing / t.rows
            out.append(Finding(
                "missing_data", t.name,
                f"Caution: {_pct(share)} of the values in column {c.name} are missing "
                f"({c.missing} of {t.rows}); any mean or relationship for it is not reliable.",
                _MENTION["missing_data"], True, (c.name,),
                {"missing": c.missing, "rows": t.rows, "share": round(share, 4)}))
    return out


def _constant(t: TableFacts, named: Sequence[ColumnFacts], needs_variance: bool,
              cfg: QualityConfig) -> list[Finding]:
    out = []
    for c in named:
        if t.rows >= 2 and c.distinct <= 1 and c.missing < t.rows:
            out.append(Finding(
                "constant_column", t.name,
                f"Caution: column {c.name} is constant (a single value, {c.top_value}); it has "
                f"zero variance, so a correlation, regression or test involving it is undefined.",
                _MENTION["constant_column"], needs_variance, (c.name,), {"value": c.top_value}))
    return out


def _duplicates(t: TableFacts, cfg: QualityConfig) -> list[Finding]:
    out = []
    if t.rows and t.duplicate_rows / t.rows >= cfg.duplicate_share:
        identity = any(c.idlike or c.continuous for c in t.columns)
        if identity:
            out.append(Finding(
                "duplicates", t.name,
                f"Caution: {t.duplicate_rows} exact duplicate rows ({_pct(t.duplicate_rows / t.rows)} "
                f"of {t.rows}) in table {t.name}; counts and totals over it are inflated unless they are removed.",
                _MENTION["duplicates"], True, (), {"duplicate_rows": t.duplicate_rows, "rows": t.rows}))
    for col, n in t.duplicate_keys.items():
        if not out:  # the row finding already says it
            out.append(Finding(
                "duplicates", t.name,
                f"Caution: column {col} repeats: {n} duplicate key values in {t.rows} rows; "
                f"counts and totals per key are inflated.",
                _MENTION["duplicates"], True, (col,), {"duplicate_keys": n, "rows": t.rows}))
    return out


def _horizon(text: str) -> Optional[tuple[int, str]]:
    m = _HORIZON.search(text)
    if not m:
        return None
    groups = [g for g in m.groups() if g]
    return int(groups[0]), groups[1].lower()


def _history(t: TableFacts, text: str, cfg: QualityConfig) -> list[Finding]:
    if not _FORECAST.search(text):
        return []
    hz = _horizon(text)
    if hz is None:
        return []
    h, unit = hz
    n = t.time_distinct if t.time_distinct else t.rows
    cycle = _CYCLE.get(unit)
    short = h > cfg.horizon_fraction * n
    seasonal = bool(_SEASONAL.search(text)) and cycle is not None and n < cfg.seasonal_cycles * cycle
    if not (short or seasonal):
        return []
    why = (f"a seasonal pattern needs {cfg.seasonal_cycles} cycles of {cycle}" if seasonal and not short
           else "the history is too short to support it")
    return [Finding(
        "insufficient_history", t.name,
        f"Caution: the forecast asks for {h} {unit}s ahead from only {n} observations; {why}.",
        _MENTION["insufficient_history"], True, (), {"horizon": h, "unit": unit, "observations": n})]


def _outcome(text: str) -> Optional[str]:
    for pat in _OUTCOME:
        m = pat.search(text)
        if m:
            return m.group(1)
    return None


def _collinear(t: TableFacts, text: str, named: Sequence[ColumnFacts], cfg: QualityConfig) -> list[Finding]:
    if not _REGRESSION.search(text):
        return []
    names = {c.name for c in named if c.kind == "numeric"}
    outcome = _outcome(text)
    out = []
    for (a, b), r in t.correlations.items():
        if a in names and b in names and abs(r) >= cfg.collinearity_r:
            if outcome in (a, b):
                continue
            # without an identified outcome the pair may be outcome and predictor
            blocking = outcome is not None and len(names) >= 3
            out.append(Finding(
                "collinearity", t.name,
                f"Caution: {a} and {b} are nearly collinear (correlation {r:.2f}); the separate "
                f"coefficients of a regression on both are unstable and cannot be read apart.",
                _MENTION["collinearity"], blocking, (a, b), {"r": round(r, 4)}))
    return out


def _causal(t: TableFacts, text: str) -> list[Finding]:
    if not _CAUSAL.search(text) or _DESIGN_STATED.search(text):
        return []
    if any(_DESIGN_COLUMN.search(c.name) for c in t.columns):
        return []
    return [Finding(
        "causal_design_unstated", t.name,
        "Caution: the question asks for a causal effect, but neither the data nor the question says "
        "how the treatment was assigned or what was adjusted for; any figure is an association, "
        "not a causal effect, and confounding cannot be ruled out.",
        _MENTION["causal_design_unstated"], True, (), {})]


def _same_words(a: str, b: str) -> bool:
    """One name's words are all among the other's (revenue / revenue_usd)."""
    x, y = (set(re.findall(r"[a-z0-9]+", s.casefold())) for s in (a, b))
    return bool(x and y) and (x <= y or y <= x)


def _column_not_found(profile: QualityProfile, text: str, all_columns: set[str]) -> list[Finding]:
    known = {_norm(c) for c in all_columns}
    found: list[Finding] = []
    for m in _COLUMN_CLAIM.finditer(text):
        name = m.group(1)
        if name.casefold() in _NOT_NAMES or _norm(name) in known:
            continue
        # "the column" followed by an ordinary word ("column of numbers") is not a name
        quoted = text[m.start(1) - 1: m.start(1)] in "`'\"“"
        if not quoted and not re.search(rf"(?i)\b(?:column|field|variable)s?\s+{re.escape(name)}\b\s*(?:[?.,;)]|$|\s(?:of|in|and|by|is|for)\b)", text):
            continue
        close = sorted(c for c in all_columns if _norm(name) in _norm(c) or _norm(c) in _norm(name))
        hint = f" (closest: {', '.join(close[:3])})" if close else ""
        t = profile.tables[0].name if len(profile.tables) == 1 else ""
        # revenue -> revenue_usd is the column the question means, so ask for the
        # figure is an assumption to state, not a guess. Anything looser or ambiguous
        # stays a guess. Users see this sentence, so it gives no instructions.
        near = [c for c in close if _same_words(name, c)]
        if len(near) == 1:
            sentence = (f"Caution: there is no column {name} in the data; the closest column is "
                        f"{near[0]}, and a figure taken from it assumes that is the one meant.")
        else:
            sentence = f"Caution: there is no column {name} in the data{hint}; a figure for it would be a guess."
        found.append(Finding(
            "column_not_found", t, sentence,
            _MENTION["column_not_found"], True, (name,), {"close": close[:3]}))
    return found


# ------------------------------------------------------------------- the review rule
_NUMBER = re.compile(r"\d")


def unmentioned(findings: Iterable[Finding], answer: str) -> list[Finding]:
    """Blocking findings an answer that states a number does not mention.

    An answer with no digit states no number, so nothing is undermined; an answer that
    mentions the problem (its own words, any of the finding's mention terms) passes.
    """
    body = re.sub(r"(?m)^\s*ANSWER:.*$", "", answer)
    if not _NUMBER.search(answer):
        return []
    return [f for f in findings if f.blocking and not re.search(f.mention, body, re.IGNORECASE)]


def observation_text(findings: Sequence[Finding]) -> str:
    """The mandatory observation shown to the model before its first call."""
    lines = "\n".join(f"- {f.sentence}" for f in findings)
    return (
        "DATA QUALITY (computed by code from the data, not by a model; this is not optional). "
        "These facts hold for the data this question uses:\n" + lines + "\n"
        "Put each caution that bears on your answer into the answer as its own plain sentence, "
        "beginning with \"Caution:\", with its figure. Do not present a figure as reliable where "
        "a caution says it is not."
    )
