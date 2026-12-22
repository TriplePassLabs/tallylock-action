# tallylock-action v2: design

Implements Part 3 (A-1 to A-6) of the TallyLock 0.3 spec, r2.2. v1 rules that are not named here stay. Design r2, after the independent review r1 (end of this file).

## Jobs

| Job | Action | Event | Permissions | Runs repository code |
|---|---|---|---|---|
| check | `.` | pull request, merge queue, push to a branch, tag | `contents: read`, `actions: read` | yes, the eval |
| store | `store` | push only | `contents: write` | no |
| comment | `comment` (new) | `pull_request` only | `contents: read`, `actions: read`, `pull-requests: write` | no |
| release | `attach` | tag | `contents: write` | no |

## Data flow

Push to `main`: the check records the plan, compares it with the branch plan before it, writes that state into its gate report and never blocks. Store appends the plan to the ledger branch. Pull request: the check runs the eval on the test merge (`GITHUB_SHA`), gates it and uploads `tallylock-<name>`. The comment job takes one file from that artifact, `tallylock-<name>-<plan8>.tallylock.json`. The number, head, base branch and fork state come from the event file the runner writes. Baseline, anchor, install, gate and text are made again in the comment job. The steps that parse the receipt have no token.

## Inputs and outputs

New on the check, with the same defaults on `comment` and `attach`, which must get the same values: `rule` (`noise`), `on-unclear` (`warn`), `min-detectable` (`0.10`), `score-direction` (empty), `score-tolerance` (`0`), `on-command-change` (`block`), `on-dataset-unknown` (`warn`). On the check and `comment`: `dataset` (empty), `store-job` (`store`, the store job's name). `repeat` is 5 by default and at least 3 in gate mode. `baseline` takes `release` (default, the same as `release:previous`), `branch`, `release:<tag>`, `file:<path>`, `none`. New check outputs: `score`, `baseline-commit`. `comment` also takes `name`, `lock`, `ledger-store`, `ledger-branch`, `tallylock-version`, `token`; it outputs `verdict` (`pass`, `blocked`, `error`) and `comment-url`. Only TallyLock 0.3.0 or later: older versions do not know the options, `rule: exact` gives their rule, and v1 stays for them.

## The branch baseline

1. `baseline: branch` compares pull requests and merge groups, and records branch pushes. Any other event, tags included, is exit 2. So is `ledger-store: none`.
2. The base is the first parent of `GITHUB_SHA`. For a pull request `GITHUB_SHA` must have exactly two parents, the second being the event's head commit. The search goes from the base back along first parents. The check uses its clone. The comment job fetches commit objects only (`--filter=tree:0`) and checks nothing out.
3. A claim is a stored gate report of this gate that names a push to the base branch, beside a plan with a clean tree whose head is a commit of that chain. GitHub decides whether it is true: the run (`actions/runs/ID`) must be a `push` of that branch at that commit by this workflow file, and that attempt's store job must have succeeded. Store now fails when it has nothing to store, so a succeeded store job means a store commit.
4. The plan is read at the store commit that added the claim, not at the tip. Every store commit that added runs to the plan up to there must itself belong to a confirmed push of that commit; runs from a commit nobody can explain stop it (`branch_baseline_unconfirmed`).
5. At the nearest commit with a claim: one confirmed plan is the baseline; two block (`branch_baseline_ambiguous`); a claim GitHub contradicts is ignored. GitHub deletes old runs. When the run is gone and the commit is over 90 days old, the plan is used, the headline says it is too old to confirm, and nothing is called better. When the commit is younger, it blocks.
6. No plan on the chain: a first adoption (a warning under `first-only`) only when the store holds no push report of this gate for any branch. With no store branch at all, it blocks once this workflow has a push run. Otherwise `branch_baseline_not_found`, which blocks unless `on-no-baseline: pass`.
7. Anchor: `anchor-baseline` when set, with the v1 rules. Otherwise the newest earlier release with a receipt, under the same immutability rule as a release baseline. This automatic anchor blocks only for a claim that is worse (or unclear, when that blocks). When it cannot be compared, the gate runs again without it and the text says so. Otherwise every lock change would block all pull requests until the next release.

Every push adds a plan, so a check must not check all of them again. TallyLock checks and merges only the stored plans a run may extend (those of its own commit, those already in the working tree) and any that cannot be read. The others are copied into the working tree, where they count in the claim line.

`file:` baselines of a pull request are read at the first parent, never at the candidate. `store` uses no `gates/` folder from the artifact, writes only its own report, and refuses a report that names another run, event, ref or commit. The history check (S-2) reads git's own differences, because the store now grows with every push: under `.tallylock/plans/` a commit may add files and append lines to `ledger.jsonl`, nothing else.

## The comment

First line: `<!-- tallylock-action comment: <name> -->`. Second line: a hidden list of answers (run, attempt, head commit, verdict, word) in a closed format, at most 100, passed ones dropped first and counted.

The text is that of `tallylock gate --comment-md`, unchanged but for its first line and its sentences about where a baseline comes from. The first line is replaced when something the gate cannot know limits the answer. "This pull request changes the check itself" stands in place of better and no clear change when the files API shows a change of the workflow file, lock, dataset or baseline file. A baseline too old to confirm, a baseline that had itself got worse or could not be compared, and a baseline N commits older than the base are said there too. Below the gate's text: the base branch and baseline commit, every policy option that is not the default, and one line for earlier commits of the pull request: how many answers, how many blocked. The text says that it answers only for the commit it names.

Earlier checks of the same commit are listed by the gate alone. The resolve step reads them from the hidden list of our own comment, and the gate step passes them as `--earlier-verdicts`. When another job answered in between, the post step writes nothing, and the gate and post steps run once more. Checks that gave no answer are counted, because the gate has no word for them. When there is no gate text (no receipt, or nothing to compare with), one line counts the earlier checks.

Life cycle, at most three tries: stop when the head or the base branch moved; take the oldest comment by `github-actions[bot]` whose first line is exactly the marker; ask GraphQL who edited it last, and when that is someone else, say so from then on; update it or create one; list again. If another job created one first, delete the one just created and merge into the older. A failed write is retried only after listing, so it cannot post twice. Whoever answers last for a commit is shown, and every other check of that commit stays as a line. No receipt: the comment says the check did not complete.

The job succeeds when it posted, skipped or ran on a fork, whatever the verdict. The check is the one to require.

## Threats

| Threat | Defence |
|---|---|
| Hostile pull request code | Runs only in the check job, with a read token and the v1 defences |
| It forges the gate report, outputs or a green check | The comment job reads none of them and decides again |
| Forged or extra artifact files | Exactly one receipt by name, not a link, at most 16 MiB, parsed without a token, bound to `GITHUB_SHA` |
| Hostile case names | Only in code spans; the finished text is checked again, and only the headline is posted when that fails |
| Planted store plans, runs added to a real plan | GitHub confirms the run; the plan is read at its own store commit; append-only history |
| Green on another base branch, then a base change | First adoption rule above; the comment stops when the base moved; the README runs on `edited` |
| A pull request that changes its own check | Headline, options that are not the default, `file:` at the first parent |
| New commits or re-runs until noise gives green | The counts and lines of earlier answers |
| A weak push as baseline | Its own stored state is named; the release anchor |
| A copied marker, an edited comment | Author login no user can register; the last editor is checked |
| Someone publishes a weak release as anchor | Anyone with `contents: write` can publish one. Immutable releases keep an old receipt from being replaced; the anchor only ever adds a second comparison |
| Forks | Read-only token: the same text goes to the job summary and the job succeeds. `pull_request_target` is refused |
| Private repositories | Read with the job's token; the comment goes only where the pull request is readable |
| API errors, long text | Three tries, 5 and 15 seconds apart; text cut at 60,000 bytes |

## Not defended

- The receipt is made by a job that ran the pull request's code, and is as honest as that code. So is a check's green on a fork that rewrote the workflow file. The comment says so for the first; review and "require approval for outside contributors" are the answer to the second.
- A change of the eval's own code, or of a local or reusable workflow the workflow file calls, is not named in the headline.
- A person with write access can delete the comment, force-push the store without a ruleset, or block pull requests with junk claims.
- The comment can differ from the check when the store changed between the two jobs. It names the baseline it used.

## Review r1

1 planted plans: branch baseline 3 to 5, store, threats. 2 first adoption: 6, life cycle, README `edited`. 3 own check: headline, `file:`, options. 4 retry by commit: earlier commits line, last editor. 5 merge base: 2. 6 weak push: data flow, headline. 7 stale comment: text, README. 8 merge queue and Dependabot: 1, README.

One part of finding 2 was not taken as written. Running the check only on `edited` events that change the base would skip the job for a title edit, and a skipped required job counts as success, so a title edit could turn a red check green. The README runs the check on every `edited` event and says why.
