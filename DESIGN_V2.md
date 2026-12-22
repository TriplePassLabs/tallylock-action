# tallylock-action v2: design

Implements Part 3 (A-1 to A-6) of the TallyLock 0.3 spec. v1 rules that are not named here stay.

## Jobs

| Job | Action | Event | Permissions | Runs repository code |
|---|---|---|---|---|
| check | `.` | pull request, push to the base branch, tag | `contents: read` | yes, the eval |
| store | `store` | push only, never a pull request | `contents: write` | no |
| comment | `comment` (new) | `pull_request` only | `contents: read`, `pull-requests: write` | no |
| release | `attach` | tag | `contents: write` | no |

## Data flow

Push to `main`: check records the plan (`mode` becomes `record` when `baseline: branch`), store appends it to the ledger branch. Pull request: check runs the eval on the test merge commit (`GITHUB_SHA`), gates it and uploads `tallylock-<name>`. The comment job takes one thing from that artifact: the one file `tallylock-<name>-<plan8>.tallylock.json`. The number, head commit, base branch and fork state come from the event file the runner writes. Baseline, anchor, install, gate and text are made again in the comment job. The steps that parse the receipt have no token.

## Inputs and outputs

New on the check, with the same defaults on `comment` and `attach`, which must be given the same values: `rule` (`noise`), `on-unclear` (`warn`), `min-detectable` (`0.10`), `score-direction` (empty), `score-tolerance` (`0`), `on-command-change` (`block`), `on-dataset-unknown` (`warn`). Check only: `dataset` (empty; passed as `tallylock run --dataset`), `repeat` default 5 and at least 3 in gate mode. `baseline` takes `release` (default, the same as `release:previous`), `branch`, `release:<tag>`, `file:<path>`, `none`. New check outputs: `score`, `baseline-commit`. `comment` takes `name`, `ledger-store`, `ledger-branch`, `tallylock-version`, `token` and every policy input; it outputs `verdict` (`pass`, `blocked`, `error`) and `comment-url`. Only TallyLock 0.3.0 or later: older versions do not know the options, `rule: exact` gives their rule, and v1 stays for them.

## The branch baseline

1. `baseline: branch` needs a `pull_request` event or a push to a branch (recorded, not compared). Any other event, tags included, is exit 2. So is `ledger-store: none`.
2. Merge base: `git merge-base GITHUB_SHA <base branch tip>`. For the test merge commit that is its first parent. The check uses the clone. The comment job fetches commit objects only (`--filter=tree:0`) into an empty git folder and checks nothing out.
3. A stored plan counts when a gate report `gates/<run>-<attempt>-<name>.json` names event `push` and ref `refs/heads/<base>`, that report names this plan, the plan was recorded with a clean tree, and its head is on the first-parent chain of the merge base. The nearest one wins. Two at one commit: the lower plan number, then the lower plan ID.
4. Its receipt is exported from the store and passed as `--baseline --baseline-commit --baseline-ancestor`.
5. No push plan of this branch yet: a first adoption, which passes with a warning under `first-only`. Plans exist but none is on the chain: `branch_baseline_not_found`, which blocks unless `on-no-baseline: pass`.
6. Anchor: `anchor-baseline` when set, with the v1 rules. Otherwise the previous release's receipt, when one exists. This automatic anchor blocks only for a claim that is worse (or unclear, when that blocks). When it cannot be compared (another lock, too few runs) the gate runs again without it and the text says so. Otherwise every lock change would block all pull requests until the next release.

`store` now also refuses a gate report that does not name its own run, event and ref, and on a branch a plan whose head is not `GITHUB_SHA`. So a job cannot store a plan as another branch's push.

The store now grows with every push, so the history check (S-2) reads git's own diffs instead of unpacking every commit: under `.tallylock/plans/` a commit may add files and append to `ledger.jsonl`, nothing else. The tip is still verified by TallyLock.

## The comment

First line: `<!-- tallylock-action comment: <name> -->`. Second line: a hidden list of earlier answers (run, attempt, head commit, verdict, word) in a closed format, at most 100. Then the text of `tallylock gate --comment-md`, the baseline commit and its distance from the merge base, notes, and the earlier answers for the same head commit.

Life cycle, at most three tries: read the pull request and stop when its head moved; list comments; take the oldest one by `github-actions[bot]` whose first line is exactly the marker; update it, or create one; list again. If another job created one first, delete the one just created and merge into the older one. If another job overwrote this answer, merge again. A failed write is retried only after listing, so it cannot post twice.

Concurrency: the README puts the comment job in one group per pull request with `queue: max`. Without it, step 3 still converges. Same commit, runs out of order: the text of the newest run and attempt stays, an older one adds only its line. Re-run: the earlier answer stays as a line. An attempt that left no answer is listed as not recorded. A receipt from an earlier attempt is named as such. No receipt: the comment says the check did not complete, so an old answer never stands for a new commit.

The job succeeds when it posted, skipped or ran on a fork, whatever the verdict. The red or green is the check's; `verdict` is there for a team that wants to fail on it.

## Threats

| Threat | Defence |
|---|---|
| Hostile pull request code | Runs only in the check job, with a read token and the v1 defences. It cannot reach the comment job's machine or token |
| It forges the gate report, outputs or a green check | The comment job reads none of them and decides again |
| Forged or extra artifact files | Exactly one receipt file by name, not a link, at most 16 MiB; parsed without a token; bound to `GITHUB_SHA` |
| Hostile case names | Shown only in code spans with control and bidirectional characters escaped. The action checks the finished text: outside code spans no `@`, `<`, `&`, backtick or link other than to its own run; otherwise only the verdict line is posted |
| Planted store plans | `store` refuses pull requests and binds each report to its run; append-only history; the rules of step 3; the baseline is verified again |
| Someone copies the marker | Author must be `github-actions[bot]`, a name no user can register |
| Stale comment, moved head | Head check before each write; the comment names its commit |
| Forks | Read-only token: the same text goes to the job summary and the job succeeds. `pull_request_target` is refused |
| Private repositories | Everything is read with the job's token; the comment goes only where the pull request is readable |
| API errors, long text | Three tries, 5 and 15 seconds apart; text cut at 60,000 characters |

## Not defended

- The receipt is made by a job that ran the pull request's code. It is as honest as that code. The comment and the README say so.
- A person with write access can edit the comment, the store branch, the workflow or the lock. A lock change blocks and shows; the others need rulesets and review.
- Plans pushed to the store by hand with a lower plan number, when no ruleset protects the branch.
- The comment can differ from the check when the store or the releases changed between the two jobs. It names the baseline it used.
- Merge queues (`merge_group`) have no branch baseline.
