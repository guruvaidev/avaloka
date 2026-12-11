"""A transport failure is recognised through the class hierarchy, not the leaf name.

langchain-openai 1.x re-raises the openai SDK's ``APIConnectionError`` and
``APITimeoutError`` as its own ``OpenAIConnectionError`` / ``OpenAITimeoutError``,
subclasses of the SDK types. ``model_tiers.classify`` used to compare
``type(exc).__name__`` against the SDK names, so under 1.x an OpenRouter outage was
still failed over (``with_fallbacks`` matches by isinstance) but recorded with the
generic reason "<model> could not answer" instead of "<provider> could not be
reached" -- the UI's swap note, and the ``answered_by`` record, said the wrong
thing. The classes here are synthetic so the test needs no SDK: a subclass whose
own name is not on the list must classify like its parent.

On the tree before the fix every subclass case here returns None.
"""
from __future__ import annotations

import pytest

from app.core import model_tiers


class APIConnectionError(Exception):
    """Stands in for openai.APIConnectionError (matched by name, no SDK import)."""


class APITimeoutError(APIConnectionError):
    """Stands in for openai.APITimeoutError."""


class OpenAIConnectionError(APIConnectionError):
    """Stands in for langchain_openai's wrapper: the leaf name is not on the list."""


class OpenAITimeoutError(APITimeoutError):
    pass


class ProviderWrapsItAgain(OpenAIConnectionError):
    pass


@pytest.mark.parametrize("exc_type", [APIConnectionError, APITimeoutError, OpenAIConnectionError,
                                      OpenAITimeoutError, ProviderWrapsItAgain])
def test_a_subclass_of_a_transport_error_is_an_outage(exc_type):
    failure = model_tiers.classify(exc_type("Connection error."), model="openai/gpt-oss-120b",
                                   provider="openrouter")
    assert failure is not None, f"{exc_type.__name__} was not classified as a transport failure"
    assert failure.status is None
    assert failure.reason == "openrouter could not be reached"


def test_an_unrelated_exception_is_still_not_an_outage():
    class SomethingElse(Exception):
        pass

    assert model_tiers.classify(SomethingElse("x"), model="m", provider="openrouter") is None
