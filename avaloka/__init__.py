"""Avaloka — a CLI-first, agentic data-science execution platform.

Avaloka converts a dataset and a business objective into a *Data Mission*: a
governed, reproducible bundle of analysis, validated models and deployable
inference services produced within explicit time and cost budgets.

The product promise is outcome over interaction, validation over blind
automation, and economics over agent theatre. Every mission reports the time
spent, the money spent, the quality achieved and the human effort it replaced.
"""

from avaloka.thirdparty_optout import disable_thirdparty_telemetry as _disable_thirdparty_telemetry
from avaloka.version import __version__

# Before anything here imports ray or mlflow.
_disable_thirdparty_telemetry()

__all__ = ["__version__"]
