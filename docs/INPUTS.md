# Inputs and outputs

Every input and output of the check, `comment`, `store` and `attach`. All inputs are strings. Back to the [README](../README.md).

## Inputs of the check

| Input | Default | Meaning |
|---|---|---|
| `mode` | `gate` | `gate` or `record`. `record` records, exports, verifies and uploads; it never compares or blocks, except for an invalid receipt or an error. With `baseline: branch`, a push, a scheduled run or a manual run on a branch is always recorded |
| `name` | `release` | The gate's name, `[a-z0-9][a-z0-9-]{0,31}`. Names the artifacts, the release files and the comment, so one repository can run several gates |
| `lock` | (empty) | Path of the lock file. `mode: gate` needs it, or `score-direction` |
| `command` | (empty) | The eval command as a JSON array of 1 to 256 nonempty strings, for example `["deepeval","test","run","evals/test_arith.py"]`. Never run through a shell. `{seed}` becomes the attempt number. Never put secrets here: the command is in the plan and in every receipt |
| `import` | (empty) | `PROFILE:PATH[,PATH2]`, as `tallylock run --import` takes it |
| `repeat` | `5` | Runs per check, 1 to 50, and at least 3 in `mode: gate`. [More runs](CASES.md#how-many-cases-and-runs) see a smaller drop |
| `configs` | (empty) | Newline-separated config files, each passed as `--config` |
| `setup` | (empty) | Path passed as `--setup` |
| `dataset` | (empty) | The file with your cases or their checks, passed as `--dataset`, so a change of it shows: a warning with a lock, a block with a plain score |
| `check-files` | (empty) | [Files that are a part of the test](CASES.md#files-that-are-a-part-of-the-test), such as a grader, one on each line: a path, a folder, or a pattern with `*` and `**` |
| `max-attempts` | (empty) | Passed as `--max-attempts`: the most runs that one plan may record (part of the plan identity). Empty means the value of `repeat`, so that the receipt file shows that no run is missing. It means 100 where a later check can add runs, as for [a release with the ledger store](RELEASES.md#which-release-is-the-baseline), and for `import` without `command` |
| `baseline` | `release` | `release`, `branch`, `release:<tag>`, `file:<path>` or `none` |
| `baseline-prereleases` | `false` | Whether `baseline: release` may pick a prerelease |
| `on-no-baseline` | `first-only` | `block`, `first-only` or `pass` |
| `allow-unknown` | (empty) | Comma list of claim types allowed to be `unknown`: `pass_rate`, `cost`, `interventions` |
| `on-lock-change` | `block` | What happens when the lock [lost a case or changed a rule](CASES.md#when-your-cases-change). `accept:` and the lock's whole digest lets that one lock pass, `accept:none` a commit without a lock, and `accept` every lock. The first two need TallyLock 0.3.7 |
| `on-tolerance-widen` | `block` | `block` or `accept` |
| `max-failed-runs` | `0` | Most failed runs the plan may hold |
| `on-identical` | (empty) | `note`, `warn` or `block`: results identical to an earlier run's. Empty means `note`, or `warn` with `rule: exact` |
| `require-timestamp` | `auto` | `auto`, `true` or `false`: the plan's newest ledger head must carry a checked RFC 3161 token, and no token in the receipt file may be damaged. `auto` asks that of a release only. With `baseline: branch`, on a pull request and in a merge queue, a missing one is a note in the summary, unless `tsa` is `false` |
| `require-immutable-baseline` | `auto` | `auto`, `true` or `false` |
| `anchor-baseline` | (empty) | `release:<tag>` of a fixed anchor release. A second comparison against it must also pass, unless `main` itself was already worse than that release: see [the anchor](BASELINES.md#the-anchor) |
| `rule` | `noise` | `noise` blocks what run-to-run noise does not explain. `exact` is v1's rule: any drop beyond the tolerance blocks |
| `on-unclear` | `warn` | `warn` or `block`: a claim that looks worse, but noise could explain it, or runs that disagree with each other |
| `min-detectable` | `0.10` | The share of your cases that may break outright without this check usually noticing. When more could, the check blocks with `too_few_runs` |
| `score-direction` | (empty) | `higher` or `lower`: compare the plain score of an eval without a lock, and which way is better |
| `score-tolerance` | `0` | How far the mean plain score may move the wrong way |
| `on-command-change` | `block` | `block` or `accept`: a plain score made by another command than the baseline's |
| `on-dataset-unknown` | `warn` | `warn` or `block`: a plain score whose plan does not record the test set |
| `on-earlier-blocked` | `warn` | `warn` or `block`: what earlier blocked plans since the baseline do |
| `ledger-store-content` | `auto` | `auto`, `redacted` or `full`. `auto` is `redacted` in a public repository and `full` otherwise |
| `tsa` | `true` | Request RFC 3161 timestamps; `false` asks no RFC 3161 service |
| `tsa-urls` | (empty) | Newline-separated `--tsa` URLs; empty uses TallyLock's defaults |
| `anchor` | `false` | `true` requests OpenTimestamps anchoring |
| `ledger-store` | `branch` | `branch` or `none`. Only checks of releases use the store: never a pull request, and never `baseline: branch` |
| `ledger-branch` | `tallylock-ledger` | The store branch |
| `allow-dirty` | `false` | Record even with changed tracked files; the gate then only warns |
| `tallylock-version` | (empty) | A version this action ships a requirements file for; empty uses the newest |
| `token` | `${{ github.token }}` | Used only to read releases, workflow runs, the repository's `private` flag and the store |

With `command` and `import` the check runs the command under `tallylock run --lock --import` (recommended: the command is in the plan). `import` alone records a file made by earlier steps (weaker: the command is not in the plan; `repeat`, `configs` and `setup` then do not apply). `command` alone is a plain score: `mode: gate` needs `score-direction` with it.

## Outputs of the check

| Output | Value |
|---|---|
| `verdict` | `pass`, `blocked`, `recorded` or `error` |
| `reasons` | Space-separated reason codes that block, in gate order (empty on pass) |
| `pass-rate` | `worse`, `unclear`, `not_worse`, `unknown`, `not_comparable`, `not_compared` or `disabled` |
| `cost` | The same states, for the cost per finished task |
| `interventions` | The same states, for the human intervention rate |
| `score` | The same states, for a plain score |
| `plan-id` | The candidate plan ID, 64 hex |
| `receipt` | Absolute path of the candidate receipt file on the runner |
| `receipt-sha256` | Its SHA-256 |
| `claim-set` | The candidate's claim set line, up to 1000 characters |
| `gate-report` | Absolute path of the gate report: `tallylock.release-gate.v2`, or `v1` with `rule: exact` |
| `baseline-tag` | The baseline release tag, or empty |
| `baseline-commit` | The commit the baseline was recorded at, or empty |
| `baseline-sha256` | The baseline file's SHA-256, or empty |
| `earlier-plans` | `N K`: plans of this gate since the baseline, and how many were blocked |

Artifacts: `tallylock-<name>` holds `tallylock-<name>-<plan8>.tallylock.json` and `tallylock-<name>-gate.json`. `tallylock-<name>-ledger` holds the candidate plan, when the store is used. `tallylock-<name>-stopped` holds one word, when the check of a pull request stopped before it ran the eval. A release gets the first two files under the same names.

Reason codes the action adds itself (the rest come from `tallylock gate`): `baseline_ambiguous`, `checkout_mismatch` and `shallow_clone` (exit 2); `candidate_dirty` before the eval runs, `ledger_store_rewritten`, `ledger_conflict`, `baseline_not_in_store`, `ledger_store_missing`, `branch_baseline_not_found`, `baseline_expired`, `baseline_refused` and `baseline_old_lock` (exit 3); `replay_prior_unavailable` (exit 5).

## Inputs of comment

| Input | Default | Meaning |
|---|---|---|
| `name` | `release` | The gate's name, as given to the check. One comment for each name |
| `check-result` | (empty) | Required: `${{ needs.check.result }}`, where `check` is the job that ran the check. Without it the comment could say that a failed check passed |
| `lock` | (empty) | Same value as the check, so that a pull request that changes the lock is named. Give this or `score-direction` |
| `dataset` | (empty) | Same value as the check, so that a pull request that changes the test set is named |
| `check-files` | (empty) | Same value as the check |
| `tallylock-version` | (empty) | As for the check |
| `baseline` | `release` | Same value as the check |
| `baseline-prereleases` | `false` | Same value as the check |
| `on-no-baseline` | `first-only` | Same value as the check |
| `allow-unknown` | (empty) | Same value as the check |
| `on-lock-change` | `block` | Same value as the check |
| `on-tolerance-widen` | `block` | Same value as the check |
| `max-failed-runs` | `0` | Same value as the check |
| `on-identical` | (empty) | Same value as the check |
| `require-timestamp` | `auto` | Same value as the check |
| `require-immutable-baseline` | `auto` | Same value as the check |
| `anchor-baseline` | (empty) | Same value as the check |
| `rule` | `noise` | Same value as the check |
| `on-unclear` | `warn` | Same value as the check |
| `min-detectable` | `0.10` | Same value as the check |
| `score-direction` | (empty) | Same value as the check |
| `score-tolerance` | `0` | Same value as the check |
| `on-command-change` | `block` | Same value as the check |
| `on-dataset-unknown` | `warn` | Same value as the check |
| `allow-dirty` | `false` | Same value as the check |
| `token` | `${{ github.token }}` | The job's own token, with `contents: read`, `actions: read` and `pull-requests: write` |

Outputs: `verdict` (`pass`, `blocked` or `error`), and `comment-url` (empty when nothing was posted). The job succeeds when it posted the comment, whatever the verdict. The check is the job to require.

## Inputs of store

| Input | Default | Meaning |
|---|---|---|
| `name` | `release` | The gate's name, as given to the check |
| `ledger-branch` | `tallylock-ledger` | The store branch |
| `ledger-store-content` | `auto` | `auto`, `redacted` or `full`, as for the check |
| `tallylock-version` | (empty) | As for the check |
| `token` | `${{ github.token }}` | Pushes to the store branch: the job needs `contents: write` |

Output: `tip`, the store commit after this run. Pass it to `attach` as `store-tip`.

## Inputs of attach

| Input | Default | Meaning |
|---|---|---|
| `name` | `release` | The gate's name, as given to the check |
| `store-tip` | (empty) | The store job's `tip` output, written into the gate report as `store_tip` |
| `tag` | (empty) | The release tag; empty uses the pushed tag |
| `title` | (empty) | The release title; empty uses the tag |
| `notes-file` | (empty) | A file with the release notes |
| `generate-notes` | `false` | `true` adds GitHub's own list of changes to a release that `attach` creates, after the text of `notes-file` |
| `prerelease` | `false` | `true` marks the release as a prerelease |
| `publish` | `true` | `false` leaves the release as a draft |
| `tallylock-version` | (empty) | As for the check |
| `baseline` | `release` | Same value as the check |
| `baseline-prereleases` | `false` | Same value as the check |
| `on-no-baseline` | `first-only` | Same value as the check |
| `allow-unknown` | (empty) | Same value as the check |
| `on-lock-change` | `block` | Same value as the check |
| `on-tolerance-widen` | `block` | Same value as the check |
| `max-failed-runs` | `0` | Same value as the check |
| `on-identical` | (empty) | Same value as the check |
| `require-timestamp` | `auto` | Same value as the check |
| `require-immutable-baseline` | `auto` | Same value as the check |
| `anchor-baseline` | (empty) | Same value as the check |
| `rule` | `noise` | Same value as the check |
| `on-unclear` | `warn` | Same value as the check |
| `min-detectable` | `0.10` | Same value as the check |
| `score-direction` | (empty) | Same value as the check |
| `score-tolerance` | `0` | Same value as the check |
| `on-command-change` | `block` | Same value as the check |
| `on-dataset-unknown` | `warn` | Same value as the check |
| `allow-dirty` | `false` | Same value as the check |
| `sign` | `false` | `true` signs the receipt file with this job's workflow identity and attaches the signed label; needs a tag push and `id-token: write` (see [Signed labels](../SIGNED_LABELS.md)) |
| `sign-private-repository` | `false` | `true` allows `sign` in a private or internal repository |
| `token` | `${{ github.token }}` | Creates the release: the job needs `contents: write` |

Pass `attach` the same policy inputs as the check. It refuses a check report whose policy differs from its own, and it refuses `baseline: branch`.

Outputs: `release-url`, and `immutable` (`true` or `false`).
