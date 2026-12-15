# Cloud live test (EKS and AKS)

Tooling for a cost-capped, fully reversible live test of Avaloka on AWS EKS and Azure AKS.
Start with the runbook: [docs/deploy/eks-aks-live-test.md](../../docs/deploy/eks-aks-live-test.md).

```bash
./run.sh estimate --cloud eks --max-hours 3 --max-usd 5
./run.sh all --cloud eks --region <region> --alert-email <you> --max-hours 3 --max-usd 5 --dry-run
```

`run.sh` refuses to run without `--max-hours` and `--max-usd`, always finishes with a
teardown verified by tag, and exits `3` if anything tagged with the run remains.
This directory creates cloud resources only when `run.sh` is run without `--dry-run`.
