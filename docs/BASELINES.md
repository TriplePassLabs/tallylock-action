# Baselines

What a check compares your version with. The [README](../README.md) shows the usual way, `baseline: branch`: each pull request is compared with the last run on `main`.

| `baseline` | Baseline | Bound to |
|---|---|---|
| `release` (default), the same as `release:previous` | the receipt file `tallylock-<name>-<plan8>.tallylock.json` on the newest earlier published release whose tag commit is an ancestor of the commit under test | that release's tag commit |
| `branch` | the receipt file in the artifact of the last run of this workflow on the pull request's base branch | a commit of the base branch, by GitHub's own record of the run |
| `release:<tag>` | the receipt file on the named release | that tag's commit |
| `file:<path>` | a receipt file committed in the repository | its plan head, which must be an ancestor |
| `none` | none; nothing is compared | |

[Check a release](RELEASES.md#which-release-is-the-baseline) has more about `release`.

## `baseline: branch`

The baseline is what this workflow recorded on the base branch itself. GitHub ties an artifact to the run that made it, and only the jobs of that run can make one. So nobody can plant a baseline by pushing a branch.

- The search starts at the first parent of the test merge and goes back along first parents, to the nearest commit with a recorded baseline. It reads at most the newest 1,000 pushes and 1,000 scheduled runs, and asks 100 of them for an artifact. A pull request that starts further back than that blocks when its own base commit has no baseline. Update it with the base branch.
- The check looks before its runs. When it finds no usable result of exactly that commit, it looks again after them, because the run of a fresh merge has often ended by then. If that run is still going, the check waits for it, 3 minutes at most. It does not wait for a run by hand or a re-run, or in a merge queue. After that the older baseline counts.
- The comment is compared with the same run as the check. When a later run of `main` gives a better comparison, it says so, and what to do: run this check again, or bring your branch up to date.
- After a force push of `main`, push to `main` or run the workflow there once before you trust an answer that was compared with an older run.
- To skip the eval for some pushes, filter them with `on.push.paths` and not with a job condition, because a run without an artifact uses up one of the 100, and the comment names it.
- GitHub can start a scheduled run hours late, or leave it out. So a push to `main` is the baseline to count on.
- The run must be of the same workflow, on the base branch: a push, a scheduled run or a manual run. So keep the pushes and the pull requests in one workflow file.
- A push or a scheduled run that nobody ran again is automatic. A manual run and every later attempt of a run are started by hand, and a person can repeat them until one fits. So at one commit an automatic run comes first. One by hand comes before it only when the automatic one gave [no results](#a-run-of-main-without-results), or got worse while the one by hand is fine: it could be compared and is not clearly worse. Of two that are equal, the newest counts.
- When a commit has only runs by hand, and the best of them got worse or may have, it is passed over. The check then uses the nearest older automatic run. The comment says which run was passed over and why. The next push or scheduled run on `main` gives a new baseline. Only when there is no older automatic run does the check use the one by hand, and the first line says so.
- A run that has finished without an artifact does not stop the search. Somebody may have stopped it, or deleted the artifact. The baseline is then an older one. The comment and the job summary say how old it is, and link to the newest such run when the workflow file at its commit had this check for certain.
- The artifact must hold exactly one receipt file and one gate report, both made by that run at that commit. If no run of the commit has such an artifact, the check blocks with `baseline_refused`.
- GitHub usually deletes artifacts after 90 days. With no baseline left, the check blocks with `branch_baseline_not_found` or `baseline_expired`. Run the workflow on the base branch, then run the check again.
- The first pull request that brings the workflow has nothing to compare with yet. It passes when its own eval gave results, but only while no branch has a baseline, and the workflow file on the base branch is missing or writes out `release`, `release:<tag>`, `file:<path>` or `none` as every `baseline`. An expression, a reusable workflow or an action from your own repository (`uses: ./...`) counts as a branch baseline, because the file does not show what it does. Otherwise a missing baseline would give a green check.
- A pull request that adds a gate to such a workflow blocks for the same reason. Set `on-no-baseline: pass` for that gate, and take it out after the merge.

## A run of `main` without results

Your eval can fail before it says anything: a key is missing, the model is down, or a package is gone. Nothing can be compared with a run in which fewer than 3 runs of the eval gave results, or in which half of the results or more are errors or missing. So on `main` it ends red, and its job summary says why. It never counts as a baseline:

1. When another run of the same commit has usable results, that one counts. It can be a manual run or a later attempt. "Re-run all jobs" is the way to one when the failure was an outage: GitHub then lists the artifact of the newest attempt only, so that attempt counts in place of the one before.
2. Otherwise the nearest older run with usable results counts. The comment names the run that was passed over, and how much older the baseline is. When the artifact of an older run has expired on the way there, the check blocks with `baseline_expired`.
3. When there is none at all, each pull request blocks with `branch_without_results`, and the comment links to the run on `main`. Open it, repair what is wrong, and choose "Re-run all jobs". Then run the check of the pull request again.

When a pull request is itself the repair, nothing can be compared yet, so its check is red too. There are two ways to merge it:

- A person who may bypass the check merges it. The comment has the numbers of its own runs, so you see whether the repair works.
- Nobody may bypass the check? Set `on-no-baseline: pass` in both jobs, in that pull request. It then passes when its own runs gave usable results, and the comment names the option for as long as it is set. Take the line out again right after the merge. While it stands there, every check without a baseline is green.

The push to `main` then records the first baseline.

## Record `main` again

Sometimes the run of `main` has results, and they are the problem, for example after a bad hour of your model provider. There are two ways to record that commit again, and both count as started by hand.

1. Start a manual run first: Actions, this workflow, "Run workflow" on `main`. It counts when main's own run had got worse and the new one is fine. In every other case the check stays with main's own run, and nothing is lost.
2. If that does not help, open main's own run and choose "Re-run all jobs". GitHub then no longer lists the first attempt, so its baseline is gone. When the new attempt got worse than the automatic run before it, or cannot be compared, it is passed over. Pull requests are then compared with that older run until the next push or scheduled run on `main`.

Do neither when `main` got worse on purpose. Pull requests are already compared with the new level, and a re-run would take it away.

After a new run, run the check of the pull request again.

When main's run is fine and only old, any push to `main` renews it, even an empty commit (`git commit --allow-empty`). Then update your pull request. A monthly run of the same commit counts only when it is fine too.

## The anchor

When a release with a receipt file exists, it is a second baseline, the anchor. The check also blocks when the pull request is worse than that release. So a slow decline over many merges still shows.

When `main` itself was already worse than the release, the pull request is not the cause. If it is no worse than `main`, it passes, and the first line ends with "but still worse than release `v1.0.1`, as `main` already was". The comment shows the numbers of the release, of `main` and of the pull request, names the cases that broke on `main`, and links to what changed there since the release. Look for the cause soon. This has a price: from then on only the comparison with `main` guards it, until your next release. The check of the release itself stays strict.

A release whose eval gave no results is passed over for the one before it. You can name one with `anchor-baseline`. An anchor that you did not name is left out when it cannot be compared, for example because [the lock lost a case](CASES.md#when-your-cases-change), and the summary says so.
