# tallylock-action v2: design

Implements Part 3 (A-1 to A-6) of the TallyLock 0.3 spec, r3.5. v1 rules that are not named here stay. Design r7, after the independent reviews r1 (design) and r2 to r6 (code). The six lists are at the end of this file.

## Jobs

| Job | Action | Event | Permissions | Runs repository code |
|---|---|---|---|---|
| check | `.` | pull request, merge queue, push to a branch, schedule, manual run, tag | `contents: read`, `actions: read` | yes, the eval |
| comment | `comment` (new) | `pull_request` only | `contents: read`, `actions: read`, `pull-requests: write` | no |
| store | `store` | tag | `contents: write` | no |
| release | `attach` | tag | `contents: write` | no |

Pull requests need the first two only. No job of theirs has `contents: write`.

## Data flow

A run on `main` (push, schedule or manual): the check records the plan, compares it with what was recorded before (8), writes that answer into its gate report, and uploads `tallylock-<name>`: one receipt file and one gate report. That answer never blocks. Runs without usable results do (11), and the two files are uploaded then too. Pull request: the check runs the eval on the test merge (`GITHUB_SHA`), gates it against the artifact of the base branch's run and uploads `tallylock-<name>`. The comment job takes one file from that artifact, `tallylock-<name>-<plan8>.tallylock.json`. The number, head, base branch and fork state come from the event file the runner writes. Baseline, anchor, install, gate and text are made again in the comment job. The steps that parse the pull request's receipt have no token.

The ledger store plays no part in any of this. Checks of pull requests and merge groups never read it, whatever their baseline, so the candidate's runs are those of its own job. With `baseline: branch` no run reads or writes it.

## Inputs and outputs

New on the check, with the same defaults on `comment` and `attach`, which must get the same values: `rule` (`noise`), `on-unclear` (`warn`), `min-detectable` (`0.10`), `score-direction` (empty), `score-tolerance` (`0`), `on-command-change` (`block`), `on-dataset-unknown` (`warn`). On the check and `comment`: `dataset` and `check-files` (both empty). `repeat` is 5 by default, at least 3 in gate mode and at most 50. `max-attempts` is empty by default: see [Runs that a plan allows](#runs-that-a-plan-allows). `on-identical` is empty by default, so the gate decides: `note`, or `warn` with `rule: exact`. `require-timestamp` is `auto` by default: see [Timestamps](#timestamps). `baseline` takes `release` (default, the same as `release:previous`), `branch`, `release:<tag>`, `file:<path>`, `none`. New check outputs: `score`, `baseline-commit`. `comment` also takes `name`, `lock`, `check-result` (required: `${{ needs.check.result }}`), `tallylock-version`, `token`; it outputs `verdict` (`pass`, `blocked`, `error`) and `comment-url`. Only TallyLock 0.3.0 or later: older versions do not know the options, `rule: exact` gives their rule, and v1 stays for them.

## The branch baseline

1. `baseline: branch` compares pull requests and merge groups, and records a push, a scheduled run and a manual run on a branch. Any other event, tags included, is exit 2.
2. The base is the first parent of `GITHUB_SHA`. For a pull request `GITHUB_SHA` must have exactly two parents, the second being the event's head commit. The search goes from the base back along first parents. The check uses its clone. The comment job fetches commit objects only (`--filter=tree:0`) and checks nothing out.
3. A run counts when GitHub's Actions API says all of this: the same workflow, by workflow ID (the ID of the run that asks); event `push`, `schedule` or `workflow_dispatch`; this repository; head branch the base branch; head commit on that chain. The three events are asked for one by one, so runs of pull requests, which a fork can make, never fill the list.
4. The nearest commit with such a run that holds an artifact `tallylock-<name>` gives the baseline. A run without one is passed over. When such a run has finished and its commit is newer than the baseline's, the comment and the summary link to the nearest one, if the workflow file at that commit had this check for certain: somebody may have deleted its artifact, or run it again and stopped it. A run that was stopped for a good reason looks the same, so this does not block. The artifact's own record must name the same run, commit, branch and repository. Only jobs of that run could write it, so pushing a branch plants nothing. Attempt 1 of a push or a scheduled run is automatic. A manual run and every later attempt are started by hand, and a person can repeat those at will. When that commit has several artifacts, the order by kind and own state (8) is: automatic and `fine` or `first`; automatic and `unknown`; by hand and `fine`; automatic and `worse`; by hand and `first`, `unknown`, `worse`; without usable results (11). Of equal ones the newest counts. When the best is by hand and `unknown` or `worse`, the nearest older commit with an automatic artifact that fits gives the baseline, and the comment and the summary say which run was passed over and why. Without an older automatic one, the run by hand is used. At most 10 automatic and 10 manual runs of the commit are read. On GitHub the artifact of a re-run takes the place of the one before it in the lists, so usually only the last attempt is there, and it counts as started by hand. The search asks for the base commit's own runs first, however many runs are newer. Then the lists of the three events are merged by nearness over all pages, so a scheduled run far back never comes before a nearer push. It reads 1,000 runs of each event and asks 100 automatic and 100 manual ones for an artifact, so manual runs cannot use up the search. A 404 for a list of runs or artifacts is an outage and not an empty list: it is asked again, and then the check stops with exit 5. When 1,000 pushes or scheduled runs are not enough to know the nearest, the check blocks with `branch_baseline_not_found`. Artifacts are ordered by the time they were made: their IDs do not follow it. The comment names the run and who started it.
5. The zip is read by our own code: at most 40 MiB, its SHA-256 as GitHub states it, exactly two entries with the expected names, regular files of at most 16 MiB each, stored or deflated. The receipt must be intact, with a clean tree and the run's commit as its head. The gate report must name this run, event, branch, commit and plan. Anything else is refused, and the check blocks with `baseline_refused` when that commit has no other artifact that fits.
6. GitHub deletes artifacts after 90 days by default, and since October 2026 the runs with them. When it still lists the artifact as expired, or answers 410 for it, the check blocks with `baseline_expired`. In practice an expired artifact is no longer listed, so it looks the same as a deleted one or a run that recorded nothing. Then the check blocks with `branch_baseline_not_found`. Both sentences say what to do: run the workflow on the base branch. An expired artifact ends the search also behind or beside a run without usable results (11). `on-no-baseline: pass` lets both through. The README's monthly schedule keeps a baseline fresh.
7. A first adoption (a warning under `first-only`) needs two things. The workflow file is absent at the base commit, or every `baseline` value in it is written out as `release`, `release:<tag>`, `file:<path>` or `none` and it uses no reusable workflow and no local action. And none of the newest 100 push, scheduled and manual runs of this workflow, on any branch, holds an artifact of this gate; those runs are asked one by one, because a list of artifacts by name holds the pull requests of forks too. The first is what makes 6 sound: when every trace of the runs is gone, the base branch's own file still says that it records baselines. When in doubt the check blocks, also for a gate that joins such a workflow. The reason then names `on-no-baseline: pass`.
8. A run on the base branch is compared with the baseline before its commit, and with what another run of its own commit recorded, by the same rules. It is `worse` when it is worse than either, else `unknown` when either comparison has no clear answer. When there is no older baseline, or that comparison has no clear answer, a `worse` of the other run is kept. When only its own commit has another run and it is as good as that one, it takes over its state, so monthly runs do not wash a bad commit clean. A run by hand is compared with automatic runs only, so nobody can go down in small steps from one to the next. A run whose lock cannot be compared with the older one, because a case was removed or a rule other than the tolerance changed, is `first`: the first baseline with its lock. `fine`, `worse`, `unknown` or `first` goes into its gate report. Runs that disagree with each other (`runs_disagree`) leave the answer open, so that is `unknown`. A pull request whose baseline was itself `worse` or `unknown` says so in the first line, whatever its own answer is, except `worse`. An `unknown` that names no commit was compared with no older baseline: none was left, or none could be read. The first line says so, and does not say that a comparison gave no answer. A baseline started by hand is named there with every answer.
9. Anchor: `anchor-baseline` when set, with the v1 rules. Otherwise the newest earlier release with a receipt, under the same immutability rule as a release baseline. This automatic anchor blocks only for a claim that is worse (or unclear, when that blocks). When it cannot be compared, the gate runs again without it and the text says so. Otherwise every lock that lost a case would block all pull requests until the next release. Since TallyLock 0.3.7 the anchor does not block when the base branch's own run was already worse than it for the same claim: the pull request is not the cause. The gate computes that from the two receipt files, with every error and every missing result on the base branch counted as passed, and shows the numbers of all three. The action writes the end of the first line from its own branch and tag. This has a price. Once the base branch is worse, only the comparison with it guards it until the next release. The check of a release has no run of the base branch as its baseline, so it makes no exception.
10. `on-lock-change: accept` is for a pull request that changes the lock itself. When it changes neither the lock file nor the workflow file, and its baseline still has another lock, or only one of the two has a lock, then the base branch has usually changed its lock and its run after that is not there yet. The check and the comment then block with `baseline_old_lock`, whatever `on-lock-change` says. TallyLock's own line about the lock keeps its first sentence and the names of the cases there. Its advice is for a pull request that changes the lock, adds the first one or takes it away, so it is left out. Without this rule, `accept` would let every pull request pass uncompared until that run is done. A lock that only gained cases can be compared, so none of this happens then. A lock that the workflow makes from another file is not seen as changed. `accept` works there too, because a pull request that sets it changes the workflow file. `accept:` with the digest of a lock (0.3.7) accepts that one lock and no other, and `accept:none` a version without a lock. So the line can stay in the file. All of 10 holds for it too.
11. A run of the check can end without anything to compare, when the eval dies, writes no file or gets no answer. A receipt file has no usable results when no run of the eval gave any (`no_results`), when more than half of all results are errors or missing (`mostly_errors`), or when fewer than 3 runs gave results (`few_results`). On the base branch each of the three ends the check red, whatever the options say, and such a run is never a baseline. At its own commit it comes last (4), and the search goes on behind it. The comment and the summary name the nearest one and link to it. When nothing else is left, a pull request blocks with `branch_without_results`, and `on-no-baseline: pass` lets it through when its own runs gave results. In a pull request the first two always block. With the third the gate says that it has too few runs to tell. `release:previous` and the automatic anchor pass over a release of the first two kinds. A release that was named stays the baseline, and the check blocks. TallyLock says all this itself since 0.3.7. For an older version the action counts the runs that completed, so it does not see an eval in which every case ended in an error.

`file:` baselines of a pull request are read at the first parent, never at the candidate.

## The ledger store, for releases

Releases keep the store, and v1's rules for it. New: the history check reads git's own differences. Under `.tallylock/plans/` a commit may add files and append lines to `ledger.jsonl`, nothing else. A gate report must be called `gates/<run>-<attempt>-<name>.json`, without leading zeros and with a valid gate name, so each run and attempt has at most one report for a gate and plan. No store commit may have more than one parent. `store` uses no `gates/` folder from the artifact, writes only its own report, and refuses a report that names another run, event, ref or commit. TallyLock checks and merges only the stored plans a run may extend; the others are copied, so a check does not get slower with every release.

## Runs that a plan allows

A plan says how many runs it allows, and that number is part of its ID. When every one of them is in the receipt file, the file shows that none is missing. So `max-attempts`, when nobody sets it, is `repeat`: each check of a push, a pull request or a merge queue has a plan of its own, because a new plan gets a random part. It stays 100 for a release that keeps its plan in the ledger store, because a later check goes on with that plan, and for an export that was made outside TallyLock, because nobody knows how many runs that eval had. It is 100 too when the folder already has a plan of this commit, from an earlier check in the same job. That plan is full, and another limit makes a new one. So the first check of a job has a plan of 5 runs, the second a new one with room for 100, and only a third goes on with the second's. Up to v2.1.2 the second check went on with the first plan and counted 10 runs. A plan of the folder that cannot be read counts as one of this commit. With `max-attempts` at the value of `repeat`, a release is complete too, and a second check of the same commit then stops with exit 2 and says why. When the plan has room for some of the runs, TallyLock makes those (since 0.3.5), and the check answers with all runs of the plan. A `max-attempts` under `repeat` is refused before the first run.

## Timestamps

`require-timestamp` is `auto` by default: a timestamp is required for a release, and not with `baseline: branch`, on a pull request or in a merge queue. There GitHub's own record says which run made a receipt and when, and nothing that the check decides depends on the timestamp. With `true`, an outage of both services would block every pull request. When the timestamp is missing, the job summary says so. The comment does not, because it changes nothing there. The receipt file of a release leaves GitHub and has to show when its runs were made, so it keeps v1's rule. `attach` takes a tag by hand, so it refuses pull requests and merge queues, and `auto` always asks it for a timestamp.

The check asks the services after the runs, with `tallylock refresh`, for one hash: that of the newest ledger head, which covers every run before it. `tallylock run` gets `--no-tsa`, so it does not ask here. Since TallyLock 0.3.1, `--no-anchor` alone does not keep it from asking a service given with `--tsa`. For a plan recorded with `--no-anchor`, this action's default, `refresh` sends nothing to OpenTimestamps. With `anchor: true` the run itself asks the calendars and the services, for every run.

One answer is enough. When a timestamp is required and none came, `refresh` asks the same services again after 10, 30 and 90 seconds. Otherwise there is one try in all, and the check goes on. A try takes about 2 seconds when both services answer. It waits for a silent one too, also when the other has answered: 10 seconds in the one try of a check that needs no timestamp (`--wait 10`), and 30 in each try of one that does. TallyLock ends a request without an answer after 10 seconds, the default of `_http.request`, and sends at most three (`rfc3161._post`) in 30 (`stamps.REQUEST_LIMIT`). So a longer try would gain nothing. Without any answer, a release waits 130 seconds between the tries and 120 in them. TallyLock 0.3.0 does not know `--wait`, and waits 30 seconds in every try. When nobody could be asked, because TallyLock refuses the list in `tsa-urls`, the summary says that and does not blame the services. v1 waited 10 seconds before it asked, and left out `--tsa`, so without `anchor: true` it asked TallyLock's own two services whatever `tsa-urls` said.

## Runs that do not count

A run gives no results when it printed no score, did not write the file that `import` names, or ended an eval without a lock with another exit code than 0. The action reads the outcomes in the receipt's ledger and says how to give a run that counts, as a warning on the page of the run. Since 0.3.7 the summary and the comment have that from the gate. Before, the gate was silent on the base branch, which compares nothing, so for an older version the action adds its sentences there too. The three sentences are fixed. No text of the file is shown.

## The comment

First line: `<!-- tallylock-action comment: <name> -->`. Second line: a hidden list of answers (run, attempt, head commit, verdict, word) in a closed format, at most 100, passed ones dropped first and counted. Third line: the base branch of each answer, percent-encoded, so that no name can end the line, and cut to 64 characters. It is left out when the comment would get too long with it.

Pull requests can have v2.0.0 and a later version answer in turn, for example while one of them brings the update. v2.0.0 reads the first two lines only, and takes an answer in another form for an edit by somebody else. So the list keeps its form. v2.0.0 leaves out the third line when it writes. An answer without a base branch counts like any other.

The text is that of `tallylock gate --comment-md`, unchanged but for its first line, the base branch in the lines of earlier checks, the advice after another lock (10 above), the warning about another test set file, which goes when the first line says that this pull request changes it, links in its next step and to the log of the check, the place of an option that it advises, the way to a newer baseline, and lines at the end of its fold. A case, a file or a branch can have a name that reads like one of these sentences. So every code span and every fence is taken out of the text before anything is changed, and put back after that. A text in which that cannot be told is not changed. The gate gets the base branch's name in its context (`baseline_branch`) and words a branch baseline itself. The action writes the first line: the answer, whether the check is red or green, and what limits the answer. "This pull request changes the check itself" follows the colour when the tested merge commit changes the lock, the dataset, the baseline file or any file under `.github/`: another workflow of the same pull request could write as the same bot. A baseline that had itself got worse or could not be compared, one that was started by hand, and one N commits older than the base are said there too.

"This pull request may change the test itself" follows a green answer when the tested merge commit changes a file that can be a part of the test. That is a file of `check-files`, the program that the check's command runs or the config that it reads, and in a folder that a test tool gets, the tests: every file of Python for Inspect AI, and what pytest takes for a test, also for DeepEval. What else lies beside such a file, or in such a folder, counts only when a folder in its path has "eval", "test" or "bench" in its name ("retrieval" and "latest" do not count for that). In a folder such as `src/` it can be the code that is tested, and nobody reads a warning that stands on every pull request. A text (`.txt`, `.md`) or a hidden file counts only when it is named itself: a prompt often lies beside the eval. The comment job has no command of its own, so it reads the one in the receipt's plan. "The test itself may have changed since the baseline" says the same of a change by somebody else, a changed lock or test set included. All this stands after the answer and never in its place. A warning at the end of a comment is easily missed. A red answer keeps its first line short and says it after its next step. Where nothing was compared, there are no numbers that an easier test could hide behind, so the comment does not speak of the test. A line says "but" once: a second one would make the first weaker. An answer without any numbers, such as "no results from any of the 5 runs", stands alone in the first line. What the pull request changes and what the baseline is worth then come after the next step.

When the eval gave no results, the gate says what was wrong in how many runs, and sends the reader to the log of the check. The action puts the link there. It leads to the log of the job when just one job of this attempt failed, and to the page of the run otherwise. A run that a fork's pull request or Dependabot started gets no secrets or only some, so the comment says there that this can be the reason. Who started it is what counts, not who opened the pull request.

The gate ends an advice with the line to paste, for example `max-failed-runs: 1`. It does not know the workflow file, so the action says where the line goes: the two jobs, the file, and the gate's name when the file has several. The comment job reads that file at the tested commit, as data and line by line. It names a place only when the file has this check once and this comment step once in the plain form of our pages, and when the inputs there are what this step really got. Otherwise it says "in the step of this check and in the step of its comment". Options that the check and this step do not share are named in the same way: known names, and values that the check takes. They can be why the two answers differ. All these words help a reader and decide nothing, because a pull request can change the file.

When the command shows no file of the repository, as `npm run eval` does not, and `check-files` is empty, the check says in its log and in the job summary that a changed test can go unnoticed. The comment does not say it, because its reader did not set the check up.

Right under the first line: what the pull request changes of the check, what it may change of the test, a line of `check-files` that names no file, and a check whose result this comparison does not show. Each changed file is a link to its place among the pull request's changes. GitHub names that place with the SHA-256 of the path, so a name that is no UTF-8 gets no link. The gate's next step names the baseline's commit. GitHub would make a link to that one old commit of it, so the action links to the comparison of that commit with the newest one of the pull request.

When the baseline's runs were timestamped more than a week before the new ones, the gate says that a change outside the code can be in the comparison too, and advises to record the baseline again. With `baseline: branch` a manual run would change nothing: at one commit an automatic run comes first (4 above). Nor does a scheduled run of the same commit when it got worse, which is what a worse model behind an API makes it. So the action names what always helps. The next push to the base branch that runs the check records a newer baseline, and the pull request is updated after it, because its test merge names the base commit.

The gate's text ends with one fold. Its last lines are the action's: the commit that this one was tested on, the baseline's run and what started it, and the options that are not the default. Options that let more through than the default stand outside, in a line of their own. The last sentences say which commit this is for, that the check ran the pull request's own code, and which other files changed that the check's command names, such as a prompt. A last link leads to COMMENT.md, which is written for people who did not install the check. Then comes how many earlier checks this pull request had, on this commit and on others, and how many of them were red. Up to TallyLock 0.3.4 the gate's text has no such fold, so the action's lines get one of their own.

Every reason and every note is a fixed sentence. Names of files and options stand in code spans.

What the comment says about the check comes from GitHub: `check-result` is the result of the check job. The gate's first line ends with "so the check fails", or with "but the check fails for another reason" and the like, and the action keeps that word when the job ended as the gate says: "so this check is red". When only one of the two is good, the first line says so with "but", and the verdict is `blocked`. There the action never says that the reason is another one: an option that only the check job has can make the same answer fail. Up to 0.3.4 the gate does not say whether its answer is the reason. Then the action writes "and" where it cannot know.

The changed files come from git: the two trees of the tested merge and its first parent, fetched without file contents. So they belong to the commit that was tested, and there is no limit of 3,000 files.

Earlier checks of the same commit are listed by the gate alone. The resolve step reads them from the hidden lines of our own comment, and the gate step passes them as `--earlier-verdicts`. Then it adds the base branch, as code, to the line of each one that had another base branch than this check: such a commit can be green there and red here. When another job answered in between, the post step writes nothing, and the gate and post steps run once more. A check that gave no answer is passed as `no_answer`. So is an earlier attempt of this run that left nothing in our comment, except the one that made the receipt in use. When there is no gate text (no receipt, or nothing to compare with), one line counts the earlier checks.

Life cycle, at most three tries: stop when the head or the base branch moved; take the oldest comment by `github-actions[bot]` whose first line is exactly the marker; ask GraphQL who edited it last, and when that is someone else, say so from then on; read the comment again right before the update, and start over when it changed; update it or create one; list again, and start over when our answer is not in it. If another job created one first, delete the one just created and merge into the older. A failed write is retried only after listing, so it cannot post twice. Whoever answers last for a commit is shown, and every other check of that commit stays as a line. No receipt: the comment says the check did not complete.

The job succeeds when it posted, skipped or ran on a fork, whatever the verdict. The check is the one to require.

Limits: a comment may hold 65,536 characters. A gate text over 40,000 bytes is left out, and the comment says so; the hidden list and our own lines need under 20,000. The third hidden line gives way when the whole would not fit, so it never costs a visible text. A receipt file may hold 16 MiB. Every call to the GitHub API ends after 2 minutes, a git transfer after 5, any other command after 15. The eval has no limit of ours, so the README's jobs set `timeout-minutes`.

## Threats

| Threat | Defence |
|---|---|
| Hostile pull request code | Runs only in the check job, with a read token and the v1 defences |
| It forges the gate report, outputs or a green check | The comment job reads none of them, decides again and says when the two differ. The check stays green |
| Forged or extra artifact files | Exactly one receipt by name, not a link, at most 16 MiB, parsed without a token, bound to `GITHUB_SHA` |
| Hostile case names | Only in code spans; the finished text is checked again, and only the headline is posted when that fails. One piece of HTML passes that check: the gate's one fold, as the last part of its text, with fixed words between its tags (up to 0.3.4: its closed list of the cases that moved). What stands in it is checked like the rest |
| A baseline planted by pushing a branch, the ledger branch included | The baseline is an artifact of a run on the base branch, and GitHub says which run made it. The store is not read |
| Runs or artifacts deleted, or expired | An older baseline, whose age is named, with a link to a finished run of a newer commit that has no artifact (4), or a block, as long as 7 holds: the base branch's file asks for branch baselines, or some branch still has one |
| Main run again until a weak baseline | 4 and 8: a run by hand that got worse or could not be compared gives way to the nearest older automatic run; the first line names a baseline started by hand; the release anchor. Not caught: a weak draw that is not significantly worse, and the case that no older automatic artifact is left. `first` by hand is used and named. It needs a base commit from before the workflow and no artifact at all, or a commit of the base branch whose lock lost a case or changed a rule other than the tolerance |
| An eval that dies on the base branch, so that every pull request is a first one | 11: that run is red and no baseline |
| A name that holds a sentence of the gate, so that our change of that sentence opens its code span | Names are taken out before a word is changed: see "The comment" |
| Green on another base branch, then a base change | 7; the comment stops when the base moved; the README runs on `edited`, so the check runs again for the new base; the line of the green check names its base branch |
| A pull request that changes its own check | Headline, `check-files`, the changed files that the command tells of the test, options that are not the default, `file:` at the first parent. Only as long as the pull request leaves the comment job as it is: see below |
| New commits or re-runs until noise gives green | The counts and lines of earlier answers. They are shown, they do not block |
| A copied marker, an edited comment | Author login no user can register; the last editor is checked |
| Another workflow writes our comment | A comment proves only that some workflow of the repository wrote it. Any change under `.github/` is in the headline. The required check decides |
| Planted store plans, for a release | People who can write to the repository can also push tags and publish releases by hand, so a release trusts them. History that only grows, exact names, no merge commits; a ruleset on `tallylock-ledger` |
| Someone publishes a weak release as anchor | The same people. Immutable releases keep an old receipt from being replaced; the anchor only ever adds a second comparison |
| Forks | Read-only token: the same text goes to the job summary and the job succeeds. `pull_request_target` is refused |
| Private repositories | Read with the job's token; the comment goes only where the pull request is readable |
| A timestamp service is down | One of two is enough. Without both, a pull request goes on after one try and its summary says so, and a release blocks |
| API errors, stalls | Reads three times, 5 and 15 seconds apart; a time limit on every command |

## Not defended

- The receipt is made by a job that ran the pull request's code, and is as honest as that code. So is a check's green on a fork that rewrote the workflow file. The comment says so for the first; review and "require approval for outside contributors" are the answer to the second.
- A pull request from the same repository runs its own copy of the workflow. It can rewrite the comment job, or remove it. The headline about `.github/` helps against an accident, not against that. A code owner for `.github/` and the review do.
- A change of the test is named only for files of `check-files` and for what the check's command tells: see "The comment" above. What a program or a shell script loads from another folder is not seen. The jobs compare the names of files only, so they do not read such a script. Git has one path for a submodule, and one for a link to a folder, so a file inside of them is not seen either. The comment then says that no file matches that line of `check-files`. The comment job cannot know the check's `check-files`, so the check itself warns when the text of the workflow file has the input once and a step that writes a comment.
- A run by hand whose draw is low but not significantly lower is `fine`, so it can become the baseline of its commit when the automatic artifact is gone: a re-run takes that artifact's place, and a person can delete it. The first line says that the baseline was started by hand.
- An older automatic artifact that was deleted, has expired or gave way to a re-run cannot be used. When none is left, a run by hand is the baseline whatever its own state is. The first line says both.
- A person with write access can delete the comment.
- A person with write access can delete the artifact of the newest run, or run it again and stop it. The older baseline then counts, and the comment links to the run that has none. When the whole run was deleted, nobody can see from here that it was there.
- A gate inside a composite action of another repository: the workflow file does not show it. Then only the runs that are left tell that a baseline is missing.
- The comment can differ from the check when `main` recorded a new baseline between the two jobs. It names the run it used.

## Seen live

What live runs of v2 showed on GitHub, where the design depends on it. The first was on 2026-12-22. Those at the commits of v2.0.0, v2.1.0, v2.1.1, v2.1.2, v2.1.3, v2.1.4 and v2.1.5 showed the same in T-P12, T-P14, T-P16 and T-P17.

- After two attempts of a run, GitHub lists one artifact of a name: that of the newest attempt (T-P12, T-P16, T-P17). It is in the list as soon as the run is done.
- Attempt 2 of a push run cannot see what attempt 1 recorded. In T-P16 it found nothing to compare with and called itself `unknown`. So it cannot count like attempt 1 when it is as good. Decided: a run that was started again counts as started by hand, and the comment and the README say what to do (F2 of review r5).
- GitHub starts a manual run of a workflow that is only on the base branch, through its API, although its documentation asks for the file on the default branch (T-P14). So a missing baseline can be made again there too.
- GitHub started no scheduled run of the demo repository in three tries of 90 minutes and more (T-P15). Until that case passes, a baseline from a scheduled run is tested offline only.

## Review r1

1 planted plans: replaced by review r2. 2 first adoption: 7, life cycle, README `edited`. 3 own check: headline, `file:`, options. 4 retry by commit: earlier commits line, last editor. 5 merge base: 2. 6 weak push: 8, headline. 7 stale comment: text, README. 8 merge queue and Dependabot: 1, README.

One part of finding 2 was not taken as written. Running the check only on `edited` events that change the base would skip the job for a title edit, and a skipped required job counts as success, so a title edit could turn a red check green. The README runs the check on every `edited` event and says why.

## Review r2

The reviewer planted a baseline in four ways, all through pushes to `tallylock-ledger`: gate files with extra names or a zero-padded run number, a merge that hides the history, runs for the candidate's own merge commit, and a run that never existed. Write access to a branch must not decide a baseline, so the design changed instead of the four checks.

| Point | Change |
|---|---|
| A | The baseline is the artifact of the base branch's own run: 3 to 5 |
| B | Pull request and merge queue checks restore nothing: data flow |
| C | `baseline_expired`, monthly schedule: 6. No "too old to confirm" any more |
| D | First adoption judged from the runs, and from the base branch's own workflow file: 7 |
| E | The README's pull request workflow has no store job and no `contents: write` |
| F | The store is for releases, by trusted writers: canonical report names, no merge commits, threats |
| 5 | Any path under `.github/` changes the check; the comment's author proves little: headline, threats |
| 6 | Changed files from the tested merge commit |
| 7 | `check-result`, required |
| 8 | Time limits: limits, README |
| 9 | The comment is read again right before the update |
| 10 | A missing gate sentence stopped the job, until the gate had its own (review r3); size limits corrected |

Two things differ from the review as written. D asked for the runs alone. But GitHub no longer lists an expired artifact, and it now deletes the runs too, so from the runs alone a quiet repository looks new again after 90 days. That is why the base branch's workflow file decides as well. And F asked for each run and attempt once per plan. Two gates with different names can share a plan in one run, so it is once per plan and gate name.

## Review r3

The redesign held against everything planted in r2. Three new findings:

| Finding | Change |
|---|---|
| N1 The newest run of a commit was the baseline, so somebody could start manual runs of `main` until one was bad. The first line named that only after "better" | The order in 4, both comparisons in 8, the first line for every answer but worse, the run and who started it in the comment |
| N2 Only the literal text `baseline: branch` counted as asking for a branch baseline, so with an expression or another spelling a deleted baseline looked like a first adoption | 7: only values that are something else for certain count as not asking, and a reusable workflow or a local action counts as asking |
| N3 The search for baselines of other branches listed artifacts by name, and pull requests of a fork could fill that list | 7: the push, scheduled and manual runs are asked for their artifacts |

The gate now words branch baselines and checks without an answer itself, so point 10 of r2 (`reword`) is gone.

## Review r4

N1 to N3 are fixed. The principle for what follows: a run that a person started never makes the answer milder than the automatic runs would.

| Finding | Change |
|---|---|
| R1 A push run of `main`, run again until it is weak, became the baseline, because GitHub lists only the last attempt | 4: such a run gives way to the nearest older automatic run, or is named in the first line |
| R2 "Changes the check itself" replaced more than better and no clear change | It follows the answer, and never stands in its place |
| A run by hand with `unknown` came before an automatic one with `worse` | The order in 4 |
| `unknown` against another run of the commit was lost, and so was the `worse` of that run when both were `unknown` | 8 |
| "Could not be compared itself" was said only after better | The first line says it with every answer but worse |
| The summary of a run on the base branch said "not worse" for an unclear answer | "Not clearly worse" |

## Review r5

| Finding | Change |
|---|---|
| F1 Nearness was sorted inside one page, so a scheduled run far back could come before the base commit's own push | 4: the base commit first, then one order over all pages |
| F2 After an accepted drop, a re-run of main's push stops every pull request | The comment and the README say the way out, and the README warns before the re-run. A second attempt could count like the first only if it saw the first one's artifact. It does not (T-P16), so this stays with words |
| F3 Runs of commits already seen, and cancelled manual runs, used up the search | 4: neither counts against the automatic runs |
| F4 A run by hand could be `fine` next to another run by hand | 8: automatic runs only |
| F5 The README said that a manual run does not help | Corrected |
| F6 `first` by hand is used | In the threat table |

## Review r6

| Finding | Change |
|---|---|
| N1 One 404 for a list of runs hid the base commit's own run, and an older baseline was used | 4: an outage, for the lists of runs and of artifacts |
| N2 After a force push of main, the order over the pages can be wrong | One sentence in the README |
| N3 100 automatic runs without an artifact end the search | One sentence in the README on how to filter pushes |
| The sentence on a run that was passed over stood below the broken cases | Directly under the first line when the check is blocked. It also says when a manual run does not help |
