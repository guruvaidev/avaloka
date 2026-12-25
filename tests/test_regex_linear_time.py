"""Four patterns that read model or user text ran in more than linear time.

Each one had two adjacent quantifiers that can split the same run of text
many ways, so a run of spaces, tabs or empty comments that fails to match
made the engine try every split:

* ``DatabaseWriteVisitor._WRITE_SQL_LEAD_RE`` -- ``(?:--..\\n|/\\*.*?\\*/)\\s*)*``
  is exponential in the number of leading comments (20 empty ones took a
  second, 30 do not finish);
* ``card_quantifiers._MOST_ONCE_RE`` -- ``\\s+(?:verb)?\\s*``;
* ``chat_swarm.STATUS_RE`` -- ``\\s*[?.!]*\\s*$``;
* ``reply_segments._TABLE_SEPARATOR`` -- ``[ \\t]*\\|?[ \\t]*`` and a trailing pair.

Each is rewritten without the overlap and must accept and reject what it did.
The timing limit is far above what the linear forms take and far below what
the old ones took at these sizes.
"""
from __future__ import annotations

import random
import re
import time

import pytest

from app.agents import card_quantifiers as cq
from app.agents.validator import DatabaseWriteVisitor
from app.api import chat_swarm
from app.api import reply_segments as rs

LIMIT_S = 0.5


def _seconds(fn, *args) -> float:
    t0 = time.perf_counter()
    fn(*args)
    return time.perf_counter() - t0


def test_write_sql_lead_is_linear_in_leading_comments():
    sql = "/**/ " * 24 + "SELECT 1"
    assert _seconds(DatabaseWriteVisitor._sql_write_verb, sql) < LIMIT_S
    assert DatabaseWriteVisitor._sql_write_verb(sql) is None


@pytest.mark.parametrize("sql,verb", [
    ("DROP TABLE t", "DROP"),
    ("/* note */ DELETE FROM t", "DELETE"),
    ("-- note\nINSERT INTO t VALUES (1)", "INSERT"),
    ("/* a */ -- b\n /* c * d */ TRUNCATE t", "TRUNCATE"),
    ("/**/ /**/ /**/ UPDATE t SET a = 1", "UPDATE"),
    ("/* multi\nline */ ALTER TABLE t ADD c int", "ALTER"),
])
def test_write_sql_lead_still_sees_a_write_behind_comments(sql, verb):
    assert DatabaseWriteVisitor._sql_write_verb(sql) == verb


@pytest.mark.parametrize("sql", [
    "SELECT 1", "/* DROP */ SELECT 1", "-- DROP\nSELECT 1", "/* unterminated DROP t",
    "SELECT REPLACE(a, 'b', 'c') FROM t",
])
def test_write_sql_lead_leaves_reads_alone(sql):
    assert DatabaseWriteVisitor._sql_write_verb(sql) is None


def test_most_once_is_linear_in_whitespace():
    text = "most" + " " * 6000
    assert _seconds(cq._MOST_ONCE_RE.search, text) < LIMIT_S
    assert cq._MOST_ONCE_RE.search(text) is None


@pytest.mark.parametrize("sentence", [
    "Most customers are seen only once.",
    "most of them  have  only once",
    "Most order ids appear once in the data",
    "most values occur just once",
    "most items are unique",
    "most users have their own unique",
    "most   rows   once",
])
def test_most_once_still_matches(sentence):
    assert cq._MOST_ONCE_RE.search(sentence)


def test_status_ask_is_linear_in_whitespace():
    text = "team status" + " " * 30000 + "x"
    assert _seconds(chat_swarm.is_status_ask, text) < LIMIT_S
    assert chat_swarm.is_status_ask(text) is False


@pytest.mark.parametrize("text,expected", [
    ("team status", True), ("  Team Status ?!  ", True), ("how's the swarm doing?", True),
    ("check in on the team...", True), ("swarm progress \t\n", True),
    ("team status please", False), ("", False), (None, False),
])
def test_status_ask_keeps_its_meaning(text, expected):
    assert chat_swarm.is_status_ask(text) is expected


def test_table_separator_is_linear_in_blanks():
    assert _seconds(rs._TABLE_SEPARATOR.match, "\t" * 12000 + "x") < LIMIT_S
    assert _seconds(rs._TABLE_SEPARATOR.match, "|--" + "\t" * 12000 + "x") < LIMIT_S


@pytest.mark.parametrize("line,expected", [
    ("|---|---|", True), ("| --- | :---: | ---: |", True), ("--- | ---", True),
    ("---|---|", True), ("|:--|", True), ("  | -- |  ", True), ("|--", True),
    ("|---|abc|", False), ("| - |", False), ("abc", False), ("", False),
])
def test_table_separator_keeps_its_meaning(line, expected):
    assert bool(rs._TABLE_SEPARATOR.match(line)) is expected


# The old and the new form must agree on every string, not just the examples.
_OLD_SEPARATOR = re.compile(r"^[ \t]*\|?[ \t]*:?-{2,}:?[ \t]*(\|[ \t]*:?-{2,}:?[ \t]*)*\|?[ \t]*$")
_OLD_STATUS_TAIL = r"\s*[?.!]*\s*$"
_OLD_LEAD = re.compile(
    r"^\s*(?:(?:--[^\n]*\n|/\*.*?\*/)\s*)*(INSERT|UPDATE|DELETE|DROP)\b", re.IGNORECASE | re.DOTALL)
_NEW_LEAD = re.compile(
    r"^\s*(?:(?:--[^\n]*\n|/\*[^*]*(?:\*(?!/)[^*]*)*\*/)\s*)*(INSERT|UPDATE|DELETE|DROP)\b",
    re.IGNORECASE | re.DOTALL)


def _corpus(alphabet, n, length, seed):
    rng = random.Random(seed)
    return ["".join(rng.choice(alphabet) for _ in range(rng.randint(0, length))) for _ in range(n)]


def test_separator_agrees_with_the_old_pattern_on_random_lines():
    for line in _corpus(["|", "-", ":", " ", "\t", "-", "-", "a"], 20000, 14, 1):
        assert bool(rs._TABLE_SEPARATOR.match(line)) == bool(_OLD_SEPARATOR.match(line)), repr(line)


def test_status_tail_agrees_with_the_old_pattern():
    old = re.compile(chat_swarm.STATUS_RE.pattern.replace(r"\s*(?:[?.!]+\s*)?$", _OLD_STATUS_TAIL), re.I)
    assert old.pattern != chat_swarm.STATUS_RE.pattern
    for tail in _corpus(["?", ".", "!", " ", "\t", "\n", "x"], 5000, 8, 2):
        text = "team status" + tail
        assert bool(chat_swarm.STATUS_RE.match(text)) == bool(old.match(text)), repr(text)


def test_lead_agrees_with_the_old_pattern_on_comment_soup():
    # Where they differ is a "*/" inside a comment's own text, which SQL does not allow.
    for sql in _corpus(["/*", "*/", "--", "\n", " ", "x", "DROP ", "*"], 20000, 10, 3):
        if re.search(r"\*/.*\*/", sql, re.S) and bool(_OLD_LEAD.match(sql)) != bool(_NEW_LEAD.match(sql)):
            continue
        assert bool(_OLD_LEAD.match(sql)) == bool(_NEW_LEAD.match(sql)), repr(sql)
