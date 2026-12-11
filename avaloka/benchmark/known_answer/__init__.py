"""The internal known-answer suite.

Answers are computed independently of Avaloka (pandas, scipy, statsmodels) and
every case is run N times; the suite reports whether the answer is right, whether
it is the same every time, and whether the system says so when the data cannot
support an answer. See README.md.
"""

from .answer import AnswerFn, AnswerRecord, AnswerRequest, parse_answer
from .cases import CASE_INDEX, CASES, Case, select
from .runner import CLASSES, CaseOutcome, run_case, run_suite
from .scorecard import FAMILY, known_answer_results

__all__ = ["AnswerFn", "AnswerRecord", "AnswerRequest", "parse_answer", "CASES",
           "CASE_INDEX", "Case", "select", "CLASSES", "CaseOutcome", "run_case",
           "run_suite", "FAMILY", "known_answer_results"]
