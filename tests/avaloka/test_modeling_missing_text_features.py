# Copyright 2026 Avaloka.ai Authors
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.
"""A text feature with missing values must train, whatever dtype holds it.

`avaloka train` on a table with a missing value in a text column stopped with
"TypeError: boolean value of NA is ambiguous". The Data Engineer trims
whitespace through pandas' nullable ``string`` dtype, which marks a missing value
as ``pd.NA``; scikit-learn's ``SimpleImputer`` detects missing object values with
``X != X``, and ``pd.NA != pd.NA`` is ``pd.NA``, which cannot be used as a bool.
The CLI's hint -- check for ragged rows or an unusual encoding -- pointed at the
file, which was fine.
"""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from avaloka.modeling import train_candidates


def _frame(dtype: str, n: int = 300) -> pd.DataFrame:
    rng = np.random.default_rng(0)
    x = rng.normal(size=n)
    colour = pd.Series(rng.choice(["red", "green", "blue"], n), dtype="object")
    colour[rng.choice(n, 45, replace=False)] = np.nan
    return pd.DataFrame({
        "x": x,
        "colour": colour.astype(dtype),
        "y": (x + rng.normal(scale=0.5, size=n) > 0).astype(int),
    })


@pytest.mark.parametrize("dtype", ["object", "string", "category"])
def test_a_text_feature_with_missing_values_trains_in_every_dtype(dtype: str) -> None:
    outcome = train_candidates(_frame(dtype), "y", "binary_classification")

    assert outcome.candidates, "no candidate was trained"


def test_the_fitted_pipeline_predicts_on_rows_with_missing_text() -> None:
    frame = _frame("string")
    outcome = train_candidates(frame, "y", "binary_classification")

    predictions = outcome.best.pipeline.predict(frame.drop(columns=["y"]).head(20))

    assert len(predictions) == 20
