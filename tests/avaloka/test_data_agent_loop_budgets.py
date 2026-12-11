"""Error and rejection budgets count consecutive failures; a repeat gets the cached result."""
from avaloka.data_agent import (DataQueryMission, MissionPolicy, PricingPolicy,
                                ToolObservation)
from tests.avaloka.test_data_agent import FakeTools, ScriptedProvider, _request, _response
from tests.avaloka.test_data_agent_tool_call_rejected import (RejectingProvider)

OK = ToolObservation(True, 'result_key=var-1; result=[{"n":7}]', result_key="var-1", rows_read=1, bytes_read=8)
BAD = ToolObservation(False, "boom")
ANSWER = lambda i: _response(f"a{i}", "return_answer", {"answer": "7"})  # noqa: E731


def _run(provider, tools, **policy):
    return DataQueryMission(provider, tools, PricingPolicy()).run(
        _request(policy=MissionPolicy(max_iterations=30, **policy)))


def test_tool_errors_that_are_not_consecutive_do_not_end_the_mission():
    # error, success, error, success ... : 4 errors in all, never more than 1 in a row
    obs = [BAD, OK] * 4
    provider = ScriptedProvider(
        [_response(f"q{i}", "query_db", {"query": f"select {i}"}) for i in range(8)] + [ANSWER(0)])
    result = _run(provider, FakeTools(obs), max_tool_errors=2)
    assert result.termination_reason == "return_answer", result.error


def test_consecutive_tool_errors_still_end_it():
    provider = ScriptedProvider([_response(f"q{i}", "query_db", {"query": f"s{i}"}) for i in range(4)])
    result = _run(provider, FakeTools([BAD] * 4), max_tool_errors=3)
    assert result.termination_reason == "tool_error_limit"


def test_provider_rejections_that_are_not_consecutive_do_not_end_the_mission():
    good = lambda i: _response(f"q{i}", "query_db", {"query": f"s{i}"})  # noqa: E731
    provider = RejectingProvider([None, good(0), None, good(1), None, good(2), ANSWER(1)])
    result = _run(provider, FakeTools(), max_tool_call_rejections=1)
    assert result.termination_reason == "return_answer", result.error


def test_a_repeated_call_is_not_run_again_and_returns_the_cached_result():
    same = [_response(f"q{i}", "query_db", {"query": "select n"}) for i in range(3)]
    tools = FakeTools([OK])
    provider = ScriptedProvider(same + [ANSWER(2)])
    result = _run(provider, tools)
    assert result.termination_reason == "return_answer", result.error
    assert len(tools.calls) == 1, "the repeat was executed again"
    last_tool = [m for m in provider.calls[2] if m.get("role") == "tool"][-1]["content"]
    assert '[{"n":7}]' in last_tool and "already" in last_tool
