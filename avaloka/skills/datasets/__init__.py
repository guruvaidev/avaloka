"""Seeded generators with planted truth, one module per skill (design §4).

Each generator is ``generate(seed: int) -> Generated`` where ``Generated`` has
``tables`` (name -> DataFrame) and ``truth`` (planted id -> value), the ids
being exactly the skill's ``dataset.planted_truth`` ids. The truth never
leaves this module next to the data: a fixture writes the tables, the test
holds the truth (the ``avaloka/rl/synthetic.py`` Manifest rule on 1.8).

The breadth catalogue's modules keep a flatter shape and adapt to it:
``generate(seed) -> DataFrame`` (one table), a module-level ``TRUTH``, and for a
ready skill ``reference(df) -> dict`` (the SKILL.md method run with the shipped
primitives) and ``check(result)`` (asserts the truth was recovered). The front
matter's ``generator`` names ``<module>:dataset``, built by
:func:`avaloka.skills.datasets._common.as_dataset` from that pair, so one loader
reads both kinds. A module also binds its skill's roles to its own columns
(``ROLES``), supplies the ``$name`` constants its queries take (``SQL_PARAMS``)
and may assert a step's output against ``reference()`` (``SQL_EXPECT``), so
:mod:`avaloka.skills.sqlrun` can run the SKILL.md's SQL on the generated frame.
Generators are fixtures, never benchmarks: small enough for the gate.
"""
