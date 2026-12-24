# Changes

What is new in each version of the action. The tags `v1` and `v2` move, so pin the commit of a version, as the [README](README.md#supply-chain) says.

## v2.1.7

What the comment says when something is wrong:

- When your eval left no results file, the comment and the job summary say why: it was missing, or it was older than the run, so the run did not write it, or it could not be read. Until now they listed all three. When the runs differ in this, they still do.
- Cases that are not in the lock are named, up to ten of them. Until now the comment sent you to the log.
- When you take a case out of the eval, the first red comment already says that a second step follows: the new lock has to be accepted. It has that line too, so both changes fit into one commit.
- When the last release has another lock than your pull request, and the pull request did not change it, the comment no longer warns and names no cases. One line in the fold says that nothing was compared with that release.
- "The option on-lock-change does not count" and "accepts this lock" say which comparison they are about.

Also new:

- TallyLock 0.3.10. `tallylock-version` still takes 0.3.0 and 0.3.2 to 0.3.9. When exactly half of the results are errors or missing, the check fails now. It took more than half before.
- "With 20 runs of each version" stands only beside "no clear change" and "not enough runs", and it says what to do: more runs find smaller drops.
- [Baselines](docs/BASELINES.md) says why a push to `main` is the baseline to count on: GitHub can start a scheduled run hours late, or leave it out.

## v2.1.6

Right after a merge:

- The check and its comment compare with the same run of `main`. Until now a check that began right after a merge could be red for a lock or a case that this merge had brought. Its comment came later, found the newer run, and said "no clear change, but this check is red". Now the check looks again after its runs, and waits up to 3 minutes for the run of the commit that it is tested on top of.
- When a later run of `main` gives a better comparison, the comment says whether to run the check again or to bring the branch up to date.

When `main` is broken:

- When the run of `main` gave no results either, the comment says so before it sends you to look for the cause in your pull request.
- When `main` itself got worse earlier, the comment links to that change and names up to five cases that broke there. After another merge, or a repair of some of them, it still names those that do not pass. That ends early after a run of `main` in which fewer than 3 runs of the eval gave results, or one that an older version recorded.

What to do next:

- A check that stops before it runs your eval says why in the comment: a wrong option, a missing permission, a clone without its history, an outage. When the lock file is not there, the comment has the commands that write one. A wrong option in both steps no longer leaves the pull request without a comment.
- The log of a red check ends with the reasons, and with the last lines that a run without results printed.
- TallyLock 0.3.9. `tallylock-version` still takes 0.3.0 and 0.3.2 to 0.3.8. Wherever the comment says to write a new lock, it has the commands. It names the cases that passed none of the runs, before or now, and those that passed none before and all of them now. Its sentences say which runs they speak of: "passed all 5 runs before and none of the 5 runs now". A first line that is green says how many new cases are not in the lock.

Also new:

- Two workflow files whose checks have the same name each get a comment of their own, and the later one says that the names are the same. When the pull request adds or changes one of the two files, both say so from the start. Until now one replaced the other's. When a check gets another name, its old comment says that it is out of date, and still counts its earlier checks.
- "This pull request changes the check itself" stands only for files that the check uses. Every other changed file under `.github/` is named and linked in the fold.
- At most two remarks stand behind the answer in the first line. The others are sentences below it.
- When the download of a release's receipt breaks off, the next try works. Until now a part of the file was in its way, so all three tries failed.

## v2.1.5

Security:

- The comment and the job summary change a few fixed sentences of TallyLock, for example to say how a branch gets a newer baseline. They looked for these sentences in the whole text, names of cases included. So a pull request could bring a case whose name holds such a sentence, and a link or a mention behind it. The name then left its code span, and the bot's comment showed that link or mention as if it were our own. Now every name is taken out before a word is changed. This was in v2.1.4 only.

An eval that does not run:

- A check whose eval gave no results at all is always red, whatever the options say. Until now `max-failed-runs: 5` could make one green in which all 5 runs had died, and our own comment advised that option.
- A run on `main` that nothing can be compared with ends red, says why, and is no baseline. That is a run in which fewer than 3 runs of the eval gave results, or in which more than half of the results are errors or missing. Pull requests are compared with the nearest older run that has results, and the comment names the one that was passed over. Without any such run, the comment links to the run on `main` and says what to do: [A run of `main` without results](docs/BASELINES.md#a-run-of-main-without-results).
- A release whose eval never ran is no baseline and no anchor. The one before it is used.

The baseline:

- When `main` itself was already worse than the last release, a pull request that is no worse than `main` passes. Until now such a pull request was red. The first line ends with "but still worse than release `v1.0.1`, as `main` already was", and the comment shows the numbers of all three, the cases that broke on `main`, and a link to what changed there since that release. [The anchor](docs/BASELINES.md#the-anchor) says what this costs.
- When the artifact of main's newest run was deleted, or that run was run again and stopped, an older baseline counts, as before. Now the comment and the job summary link to the run that has finished without a receipt file.

The comment:

- TallyLock 0.3.7. `tallylock-version` still takes 0.3.0 and 0.3.2 to 0.3.6.
- When the eval gave no results, the first line says so, then comes what was wrong in each run, and a link to the log of the job that failed. A pull request from a fork, or a run that Dependabot started, is told that it may have had no key.
- The first comment in a repository says that there is nothing to compare with yet, how your cases did, and which run makes the baseline.
- An option that the comment advises comes with its place: the line to paste, the jobs and the workflow file. When the check and the comment have different options, the comment names them.
- New: `on-lock-change: accept:` with the digest of a lock lets that one lock pass and no other, so the line can stay in the file. `accept` works as before.
- Earlier checks of a pull request are counted as red and green: "3, and 2 were red."

Also new:

- `attach` takes `generate-notes: 'true'`: a new release then gets GitHub's own list of changes.
- The README is a fifth as long. The rest has pages of its own under [docs/](docs/).

## v2.1.4

- TallyLock 0.3.6. `tallylock-version` still takes 0.3.0 and 0.3.2 to 0.3.5.
- When the baseline's runs were timestamped more than a week before the new ones, the comment says that a change outside your code can be in the comparison too, such as the model behind an API, and how to get a newer baseline.
- After a run that failed for a reason outside your version, such as an outage, the comment says what to do. The job summary names the next step too.
- [EVAL_TOOLS.md](EVAL_TOOLS.md) has the whole way for DeepEval and for Inspect AI too: the commands, the lines of the workflow, and what each tool does when a test fails.
- New for DeepEval: the format `deepeval-test-run-v2` takes DeepEval's own answer for each case, so the lock needs no rule. `deepeval-test-run-v1` works as before. With the new format, the comment also warns when a metric or its threshold is not the same on both sides.
- [COMMENT.md](COMMENT.md) lists the first lines as red and green, which is easier to read on a phone.

## v2.1.3

- TallyLock 0.3.5. The comment is written for people who did not install the check, and it fits a phone: the answer, the broken cases and the next step come first, the numbers are in percent, and the rest opens with a tap. `tallylock-version` still takes 0.3.0 and 0.3.2 to 0.3.4.
- The first line says whether the check is red or green, in place of "check blocked" and "check passed". If you search comments for the old words, change your search. Outputs, exit codes and reports are as they were.
- [COMMENT.md](COMMENT.md) explains the comment to everybody who gets one, and every comment links to it.
- New: the first line says when a pull request may change the test itself. That is the file that your command runs, a code or data file beside it in a folder for evals or tests, or a file of the new input `check-files`, such as a grader in another folder. [Your cases](docs/CASES.md#files-that-are-a-part-of-the-test) says what is seen. Give `comment` the same `check-files`: the check warns when the workflow file gives it to one step only. When your command shows no file, as `npm run eval` does not, the job summary says that only `check-files` helps.
- "This pull request changes the check itself" now follows the answer. It stood in place of "better" and "no clear change".
- The comment links to each of these changes, and to what changed since the baseline.
- When you do not set `max-attempts`, a check now allows only its own runs, so its receipt file shows that none is missing. It was 100. [A release](docs/RELEASES.md#which-release-is-the-baseline) keeps 100 while the ledger store keeps its plan.
- When one job checks the same command and files twice, the second check no longer adds the runs of the first to its own. With half the runs it can say "not enough runs" where it passed before. `max-attempts: 100` in both steps brings the old way back.
- A `max-attempts` smaller than `repeat` is refused before the first run, not after the runs that you paid for. When the plan of a release has room for some of the runs, a check makes those and answers. It stopped with exit code 2 after them.
- Options that let more through than the default stand in a line of their own, "Looser than the default".
- The reasons on the page of a red run are in plain words, and one line there says what exit code 3 means.

## v2.1.2

- TallyLock 0.3.4. The comment says how small a drop can look like noise. When a tenth of the results are errors, it says so first. A closed list at its end names the cases that moved. With `dataset`, it also says when the baseline was recorded with another version of that file. `tallylock-version` still takes 0.3.0, 0.3.2 and 0.3.3.
- `repeat` takes up to 50 runs, not 20. A small drop that is spread over many cases needs that many.
- [EVAL_TOOLS.md](EVAL_TOOLS.md) has the whole workflow for a promptfoo eval, and what is different for Inspect AI.
- `min-detectable` is described as what it is: the share of your cases that may break outright without this check usually noticing. What it does has not changed.

## v2.1.1

- TallyLock 0.3.3. The comment says when a case was not run, and what to do about a first or a dropped lock.
- The README says what a pull request without a key shows, and has a step that says so before the check.

## v2.1.0

- TallyLock 0.3.2. When a lock lost cases, the comment names them.
- When the baseline limits the answer, the first line names its commit.
- An earlier check against another base branch names that branch.
- Where no timestamp is required, a silent service costs 10 seconds, not 30.

## v2.0.0: what changed from v1

- The noise rule decides. v1 blocked any drop. v2 blocks a drop that noise does not explain, and blocks when there are too few runs to tell. `rule: exact` brings back v1's rule and its report format.
- `repeat` is 5 by default, not 1, and at least 3 in `mode: gate`. If the last release has fewer than 3 runs, the first v2 release blocks with `too_few_runs`. Set `rule: exact` for that one release.
- Results identical to an earlier run's are a note, not a warning, unless you set `on-identical`.
- TallyLock 0.3.0 or later only. The 0.2 versions do not know the noise rule. If you need one, stay on v1.
- New: the `comment` action, `baseline: branch`, plain scores (`score-direction`), merge queues, and the options `rule`, `on-unclear`, `min-detectable`, `score-tolerance`, `on-command-change`, `on-dataset-unknown` and `dataset`.
- `require-timestamp` is `auto` by default. A release still needs a timestamp. A pull request no longer blocks when no service answers.
- Fixed: v1 ignored `tsa-urls` without `anchor: true`.
- A check of a pull request no longer reads the ledger store. The store is for releases.
- `baseline` is `release` by default, the same as v1's `release:previous`, which still works.
- On a pull request, a `file:` baseline is read at the commit the pull request starts from. v1 read the pull request's own copy. This needs `fetch-depth: 0`.
- `store` refuses a plan that another run, event or commit made. The history check refuses merge commits on the store branch, and gate reports with a name that `store` never writes.
- Every command has a time limit: 2 minutes for a call to GitHub, 5 for git, 15 for anything else. The eval has none, so set `timeout-minutes` on the check job.
- The gate report has the format `tallylock.release-gate.v2`. The outputs `score` and `baseline-commit` are new, and a claim can be `unclear`.
