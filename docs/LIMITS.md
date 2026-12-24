# What a passed check shows, and its limits

Back to the [README](../README.md).

## What a passed check shows

A passed check means that under the locked cases and rules, the recorded runs of this commit were not worse than the baseline's by more than run-to-run noise. It never means verified, certified, safe or good.

It does not show that the eval ran honestly or ran the model named; that the tool's scores, costs or human records are true; that no runs happened outside TallyLock; that the lock was not chosen after private runs; or that the baseline was a fair one.

With nothing changed, independent runs and equally many on both sides, one comparison calls something worse at most 5% of the time. A changed `repeat` makes the sides unequal until `main` has run with it too. When whole runs go bad together, it can be more than 5%. An anchor is a second comparison, with its own 5%. [Methods](https://github.com/TriplePassLabs/tallylock/blob/main/docs/METHODS.md) has the numbers.

## Limits

- Runs outside TallyLock, files never imported and private runs before a push stay invisible.
- Without the store, re-runs start from a fresh ledger. The summary says when a run was not stored.
- A redacted store cannot be re-imported and cannot rebuild a receipt with outputs.
- Drift smaller than noise adds up over many merges. The anchor bounds it against one release only.
- The attached receipt holds the runs stored up to that check. Later re-runs at the same commit are in the store only.
- The comment can differ from the check when `main` recorded a new baseline between the two jobs. It names the run it used.
- With a matrix, `needs.check.result` covers every check of it. When one fails, each comment says that the check job did not pass. Give each gate its own job when that matters.
- A baseline must hold at most 16 MiB in one receipt file, and an artifact 40 MiB.
- A repository can post a limited number of comments an hour. The comment job tries three times and then fails, with its text in the job summary.
- Cost blocks as `unknown` whenever the baseline has any case with unknown cost, until the data is fixed or `allow-unknown: cost` is set.
- When PyPI is down, the check fails, because it installs TallyLock from there.
- Linux runners only. Self-hosted runners on public repositories are not recommended.
- GitHub Enterprise Server is not supported.
