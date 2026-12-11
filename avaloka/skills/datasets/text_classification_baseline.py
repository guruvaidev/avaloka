"""Six hundred short survey verbatims from three templated topics.

The topics (delivery, pricing, support) each contribute exactly 200 rows, so the
planted truth is the topic count and the count per topic. No reference method: the
skill waits for the ``text.embed`` primitive and the module has none.
"""

from __future__ import annotations

import pandas as pd

from ._common import as_dataset, rng

SEED = 20261129
PER_TOPIC = 200
TRUTH = {"n_topics": 3, "topic_counts": [200, 200, 200]}
TEMPLATES = {
    "delivery": ["The parcel arrived {adv} late", "Delivery took {n} days longer than promised",
                 "Courier left the box {place}", "Shipping was {adv} slow this time"],
    "pricing": ["The price went up {adv} without notice", "Too expensive compared with {n} months ago",
                "Discount code did not apply to {place}", "Pricing is {adv} unclear on the site"],
    "support": ["Support took {n} days to reply", "The agent was {adv} unhelpful",
                "Chat disconnected {n} times", "No one answered about {place}"],
}
FILLERS = {"adv": ["very", "quite", "really", "somewhat"], "n": ["2", "3", "5", "10"],
           "place": ["the porch", "the wrong address", "my order", "the account page"]}


def generate(seed: int = SEED) -> pd.DataFrame:
    r = rng(seed)
    rows = []
    for topic, templates in TEMPLATES.items():
        for i in range(PER_TOPIC):
            t = templates[int(r.integers(len(templates)))]
            text = t.format(**{k: v[int(r.integers(len(v)))] for k, v in FILLERS.items()})
            rows.append((len(rows) + 1, text, int(r.integers(0, 11)), topic))
    df = pd.DataFrame(rows, columns=["response_id", "verbatim", "score", "topic"])
    return df.sample(frac=1.0, random_state=seed).reset_index(drop=True)


dataset = as_dataset(generate, TRUTH)

ROLES = {"text": "verbatim", "measure": "score", "unit_id": "response_id", "outcome": "topic"}
SQL_PARAMS: dict = {}


def _expect_kinds(out, ref) -> None:
    assert int(out["rows"].sum()) == 600


SQL_EXPECT = {"na_as_category": _expect_kinds}
