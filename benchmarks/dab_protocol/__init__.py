"""The official DataAgentBench protocol, run honestly.

A wrapper around the existing DAB harness (``benchmarks.run run dab``), not a
replacement for it. It adds what an official, comparable, auditable score needs:

* ``protocol``  five runs per query; pass@1 per dataset, then the mean over datasets
* ``budget``    a hard spend cap across providers, checked before every cell
* ``sandbox``   the agent process cannot read the answers or the checkout, proven by a probe
* ``ledger``    an append-only, hash-chained record of every attempt, retry and refusal
* ``selector``  a deterministic stratified subset for a cheap first stage
* ``classify``  failure categories from the traces, with manual ones marked
* ``report``    one report per cell, every item marked measured / vacuous / skipped / untraced

See docs/benchmarks/dab-protocol-runner.md.
"""
