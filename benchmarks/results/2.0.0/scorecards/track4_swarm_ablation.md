# Scorecard — suite `track4_swarm_ablation` (harness 0.2.0)

- Observed spend: **$5.0780** over 43 calls · ceiling $5.00 · **43 unpriced**

> 🛑 **RUN INCOMPLETE — spend ceiling exceeded: $5.0780 spent against a $5.00 ceiling — run halted with partial results. Raise it with --max-spend-usd if this was intended.**
> Configs below this point may be missing or all-errored because the run STOPPED, not because they scored badly. This scorecard must not be published as a model comparison.

## Config `t4_single_general`

- sut: `local_swarm` · llm: `local-reference-swarm` · sampling: `adaptive` · env: `local` · agents: `['coder']` · trials: 5 · internet: False

| Task | Pass@1 | Best-of-N | Quality (mean) | Cost $ (mean) | Latency s (mean) | Data scanned (mean) | Errors | Price src |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| t4_mean_amount | 0.00 | 0.00 | 0.88 | 0.218 | 0.19 | 1 | — | `unknown` |
| t4_fraud_recall | 1.00 | 1.00 | 0.94 | 0.218 | 0.19 | 1 | — | `unknown` |

## Config `t4_general_tools`

- sut: `local_swarm` · llm: `local-reference-swarm` · sampling: `adaptive` · env: `local` · agents: `['coder', 'sampling']` · trials: 5 · internet: False

| Task | Pass@1 | Best-of-N | Quality (mean) | Cost $ (mean) | Latency s (mean) | Data scanned (mean) | Errors | Price src |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| t4_mean_amount | 0.00 | 0.00 | 0.8761 | 0.118 | 0.14 | 0.5 | — | `unknown` |
| t4_fraud_recall | 0.00 | 0.00 | 0.5163 | 0.06 | 0.111 | 0.21 | — | `unknown` |

## Config `t4_specialized_only`

- sut: `local_swarm` · llm: `local-reference-swarm` · sampling: `adaptive` · env: `local` · agents: `['coder', 'sampling', 'validator']` · trials: 5 · internet: False

| Task | Pass@1 | Best-of-N | Quality (mean) | Cost $ (mean) | Latency s (mean) | Data scanned (mean) | Errors | Price src |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| t4_mean_amount | 1.00 | 1.00 | 0.993 | 0.118 | 0.14 | 0.5 | — | `unknown` |
| t4_fraud_recall | 0.00 | 0.00 | 0.5405 | 0.06 | 0.111 | 0.21 | — | `unknown` |

## Config `t4_full_swarm`

- sut: `local_swarm` · llm: `local-reference-swarm` · sampling: `adaptive` · env: `local` · agents: `full_swarm` · trials: 5 · internet: False

| Task | Pass@1 | Best-of-N | Quality (mean) | Cost $ (mean) | Latency s (mean) | Data scanned (mean) | Errors | Price src |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| t4_mean_amount | 1.00 | 1.00 | 0.999 | 0.106 | 0.08 | 0.5 | — | `unknown` |
| t4_fraud_recall | 0.00 | 0.00 | 0.5299 | 0.054 | 0.054 | 0.24 | — | `unknown` |

