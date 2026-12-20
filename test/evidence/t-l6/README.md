# T-L6 evidence

T-L6 ran on 2026-12-20 on a private copy of the demo repository, `TriplePassLabs/tallylock-action-t-l6`, at action v1.1.1 (`f4bd7a9`). The repository was deleted after the test, so its run link no longer opens. This folder keeps what the run produced.

- `release.yml`: the workflow that ran. `sign: 'true'` without `sign-private-repository`, and `id-token: write` on the release job. The jobs have no `environment:`, because private repositories on the Free plan have none.
- `run-50693075274.log` and `run-50693075274.json`: the full run log and the run's jobs, as `gh run view` printed them. The check job passed. The release job stopped in the signing step with exit 2 and the `sign_private_repository` sentence, before the sign extra was installed.
- `tallylock-release-65437604.tallylock.json` and `tallylock-release-gate.json`: the receipt file and the gate report from the check job.

No release or draft existed after the run. Rekor's index had no entry for the receipt file's SHA-256, `9df3280f19a58ca19e309136a151a29531efa3e636871995e6dd676951e9579b`. The same query found the T-L1 receipt from the demo repository.
