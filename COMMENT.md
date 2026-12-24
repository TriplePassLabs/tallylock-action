# What the TallyLock comment means

This project tests its AI with an eval, a fixed set of cases. A check ran that eval several times on this pull request, and compared the results with earlier ones. The comment is its answer.

## May I merge?

**Red: not yet.** The first line says why.

**Green: this check found no loss that it is set to stop.** The first line says what it found. When it goes on with "but", read that first. Review the change as always.

Red stops the merge only if this repository requires the check. Otherwise the decision is yours.

## What to do next

- **worse**: the results got worse by more than chance explains. The comment names the cases that broke. Find the cause in what changed, and push a fix.
- **no clear change**: nothing stands out. A small drop can still hide, and the comment says how small. Merge if you can live with that.
- **better**: something improved by more than chance explains. Single cases can still break, and the first line then says so.
- **no results**, **only 2 of the 5 runs gave results**, **most results are errors** or **no answer**: the eval or a job stopped early, or the eval got no answers. The comment says why, or names the log that does. Repair it and push again. After an outage, run the check again.
- **not enough runs**: the check was too weak to tell. That does not mean that something got worse. Whoever looks after the check can raise the number of runs, or add cases.
- **not compared**: there was nothing to compare with, or the set of cases itself changed. The comment says what to do.
- **nothing to compare with yet**: the check is new here. The comment says how the cases did.

With the usual setup, every new commit runs the check again, and the comment changes in place. It keeps count of earlier red answers.

## What is noise?

An AI does not answer the same way each time. The same version can pass 97 of 100 cases today and 95 tomorrow. So the check runs every case several times, and says how often chance alone makes a drop this large: "at most 2 times in 10,000" is hardly chance, "as often as 35 times in 100" may well be.

## What the comment cannot see

- A small drop that is spread over many cases.
- Whether the cases are good and cover what changed here.
- Whether the test itself got easier. The first line says when a file changed that can be a part of the test, but not every such file is seen.
- Whether the numbers are true. They are what the eval reported.

## Look at the runs yourself

Every run is in a receipt file, and the comment says where. Open it on [the check page](https://triplepasslabs.com/tallylock/verify/), which shows each run and uploads nothing.

<details><summary>Every first line, and whether it is red or green</summary>

The check is red:

- **worse**: noise does not explain the loss. The comment lists the cases that broke, or else those that passed less often.
- **worse than release `v1.0.1`**: no worse than the base branch, but worse than the last release. Small steps have added up. Up to TallyLock 0.3.7 the line says "worse than the anchor".
- **it may be worse** (or "than release `v1.0.1`"): it looks worse, and noise could explain that. This project stops a pull request for it (`on-unclear: block`).
- **no results from any of the 5 runs**: the eval ended without results every time. The comment says what was wrong, for example that the results file was missing, and no option lets this pass. "5 runs before" are those of the base branch.
- **only 2 of the 5 runs gave results**: the others failed, and an answer needs at least 3 runs on each side.
- **most results are errors (48 of 80)**: the eval ran, but it got no answer or no score for more than half of all results. When it is exactly half, the line says "half of the results are errors (40 of 80)". No option lets this pass. "Missing" means that the eval left cases out. The line can also say "every case ended in an error" or "no case passed or failed".
- **`main` has no usable results**: the pull request has results, but the base branch has none to compare them with. Its last run ended like one of the three above. The comment says what to do.
- **not enough runs**: this check might not have noticed if cases had broken outright. An option can let it pass.
- **the cost is not known**: some tasks have no recorded cost, or no run finished a task. `allow-unknown: cost` lets it pass.
- **not compared**: there was nothing to compare with, and the comment says why. It is green when an option allows that, such as `on-lock-change` or `on-no-baseline`, and in a first check with a TallyLock before 0.3.7.
- **this check is green, but its comparison cannot be shown here** (or "is red"): somebody deleted the receipt file of `main` that the check had compared with, and there is no other one. Run the check again.
- **no answer**: the check stopped before it ran the eval, or the job that writes the comment stopped early. The comment says why when it knows, for example a wrong option or a lock file that is not there. Otherwise it says which log to open. It is green when only the comment has no answer.

The check is green:

- **nothing to compare with yet**: a first check. When the workflow runs on the base branch, that run records the baseline for the pull requests after it.
- **no clear change**: no loss beyond noise. If the numbers went down a little, the comment says so.
- **better**: something got better by more than noise explains, and no average got worse by more than this project allows.
- **better** or **no clear change** "overall, but 3 cases broke": the average did not fall, but these cases passed all the runs before and none of the runs now. "No result" or "only errors": no run now has an answer for them.
- **a real drop, inside the tolerance**: noise does not explain it, and this project allows that much. For a cost it says "a real rise".
- **the runs disagree with each other**: the numbers fell, but one run does not look like the next. Run it again. It is red with `on-unclear: block`.
- **the baseline runs disagree with each other**: a few very bad runs of the base branch pull its average down. Without them, this pull request would be worse. The comment names them. Look at them, or [record the base branch again](docs/BASELINES.md#record-main-again). The last release can have such runs too: "the runs of release `v1.0.1`". It is red with `on-unclear: block`.

"But this check is red for another reason" means that this answer is not why the check failed, and the comment names the reason. When it says only "but this check is red", the comment could not find the reason: open the check's log. "Worse, but this check is green" means that the comment and the check do not agree: the comment makes the comparison again, in a clean job. Find out why before you merge.

In the log, "exit code 3" does not mean that the check crashed. It means that the check found a reason to fail.

</details>

<details><summary>What else the first line can say</summary>

- "this pull request changes the check itself": it changes the lock (the list of cases and the rules), the test set, the baseline file, or a file under `.github/` that the check uses. That is its workflow file, each script, action or workflow there that this one names, and what lies beside such a script. The comment links to the change. Look at it first.
- "this pull request may change the test itself": it changes a file that can be a part of the test, and the numbers cannot show whether the test got easier there. The comment links to the change. Such a file is one that this project listed, or one that the check's command runs: a program, a config, or the tests in a folder. Other code and data files in the same folder count too when a folder in their path has "eval", "test" or "bench" in its name ("retrieval" and "latest" do not count). Texts (`.txt`, `.md`), hidden files, and what lies in a folder below the program do not count there. What a program or a shell script loads from another folder is not seen. The comment of a red check says all this further down.
- "the test itself may have changed since the baseline": somebody else changed such a file, the lock or the test set after the run that this pull request is compared with. So the two sides may not have had the same test.
- "2 new cases are not in the lock": the eval has cases that the lock does not name, so they do not count. The comment has the commands for a new lock.
- "`main` itself got worse earlier": the run of the base branch that this pull request is compared with was worse than the one before it. So "no clear change" means as bad as that. The comment links to what changed there and names up to five cases that broke. It names none when that run had errors or cases without a result, because an outage can be the cause then. When the test set or a metric changed there too, it says so: then the test may only have become harder.
- "it was compared with an older run of `main`": the newer commits of the base branch have no recorded runs yet, or their runs gave no results that can be compared, or a run has finished and left no receipt file (somebody stopped it, or deleted the file). In the last two cases the comment links to the newest such run. It names one without a file only when the workflow file at that commit had this check for certain. The fold says how old the baseline is: "3 commits older than the base".
- "it was compared with a run of `main` that was started by hand": a person started that run of the base branch, or ran it again. A person can repeat a run until the numbers suit.
- "whose own comparison gave no clear answer": nobody knows whether that run of the base branch had got worse. The fold can also say: "There was no older one to compare it with."
- "but still worse than release `v1.0.1`, as `main` already was": the base branch had got worse than the last release before this pull request came. So that is no reason to stop this one. The comment names the cases that broke there, and links to what changed there since that release. Somebody should look for the cause, because every later pull request is compared with the lower level.
- A word in brackets, as in "TallyLock (safety)", is the name of the check. A project can have more than one.

At most two of these stand in the first line. The others are sentences below it.

</details>

<details><summary>More lines of the comment</summary>

- "`main` got worse with 1a2b3c4d: `delivery-time` broke there": the base branch lost these cases before this pull request came. The link leads to that change. "And still do not pass on `main`": newer runs of the base branch came after that, and these cases passed in none of the runs that this pull request is compared with.
- "The check of `main` at 1a2b3c4d gave no results either": the base branch has the same trouble, so the cause may lie there. This check tests your changes on top of that commit, also when somebody runs it again. So wait for the repair, and bring your branch up to date then.
- "To be compared with the newest `main`, bring your branch up to date": the base branch has a newer run by now. Merge the base branch into yours, with "Update branch" or in git. A new run of the same check would still test the old commit.
- "The check of `main` at 1a2b3c4d ended after this check had looked for its baseline", or "had not ended when this comment was written": run this check again, and it is compared with that run.
- "The check's own report names another run of `main` as its baseline": this comment and the check did not compare with the same run. Most often somebody has deleted a run of `main`, or ran it again, in between. Run the check again when the two do not agree.
- "Two workflow files use the name `tone`": somebody copied a workflow file and left the name of its check. Then nobody can tell the two comments apart. Give each check a `name` of its own.
- "This comment is out of date": the check that wrote it has another name now, or its workflow file is gone. The newest answers stand in the other comments. It still counts its earlier checks, so a new name hides no red one.

- "The baseline's runs were timestamped 45 days before the new ones": in that time something outside the code may have changed, such as the model behind an API. So a loss need not come from this pull request. The next push to the base branch that runs this check records a newer baseline. Update the pull request after that, with "Update branch" or a new commit. Then both sides are from about the same time. A scheduled run on the same commit can be enough too: run this check again after it. But when that run got worse itself, the older one can stay the baseline.
- "No file matches `evals/judge.py` of the input check-files": this project's list of test files names something that is not there, perhaps because it has a new name. A change of the right file may not show then, so somebody should correct that list.
- "This pull request changes `prompts/new.json`, which the check's command names: look at that change": the file stands in the command that starts the eval. It can be what is tested, such as a prompt, or something that decides the numbers, such as a list of cases.
- "The check ran with `max-failed-runs: 1`, and this comment step did not": the two steps of the workflow have different options, so their answers can differ. Give both the same ones.

</details>

<details><summary>How the comment keeps count</summary>

There is one comment for each check, which is known by its name and its workflow file. Every new answer replaces the last one. It answers only for the commit that it names. Every earlier check of the same commit stays in it as a line, which names the base branch if that was another one. One more line counts all earlier checks of the pull request, and how many of them were red. So neither a new run nor a new commit hides a red answer. If somebody else edits the comment, it says so from then on.

A line "Looser than the default" lists options that let more through than usual. [The list of inputs](docs/INPUTS.md#inputs-of-the-check) explains each of them.

</details>

<details><summary>Is this the real comment?</summary>

The check's comment comes from `github-actions`, with GitHub's label "bot" beside the name, and it usually links its run. Nobody can type that label: only a workflow of this repository can write under that name. That can also be a workflow that the pull request itself brings. So when it changes a file under `.github/`, read that change before you trust a comment. The real one names that file, on top when the check uses it and else in the fold, unless it has no answer.

The check edits its own comment after each new run, so the word "edited" alone says nothing. GitHub's menu behind that word shows who changed the comment last. If this project gave the action a token of its own, the name is another one.

</details>
