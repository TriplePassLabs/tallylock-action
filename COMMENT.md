# What the TallyLock comment means

This project tests its AI with an eval, a fixed set of cases. A check ran that eval several times on this pull request, and compared the results with earlier ones. The comment is its answer.

## May I merge?

**Red: not yet.** The first line says why.

**Green: this check found no loss that it is set to stop.** The first line says what it found. When it goes on with "but", read that first. Review the change as always.

Red stops the merge only if this repository requires the check. If it does not, the decision is yours.

## What to do next

- **worse**: the results got worse by more than chance explains. If single cases broke, the comment names them. Find the cause in what changed, and push a fix.
- **no clear change**: nothing stands out. A small drop can still hide, and the comment says how small. Merge if you can live with that.
- **better**: something improved by more than chance explains, and no average got worse by more than this project allows. Single cases can still break. The first line then says so, and the comment names them.
- **not enough runs**: the check was too weak to tell. That does not mean that something got worse. Whoever looks after the check can raise the number of runs, or add cases.
- **not compared**: there was nothing to compare with, or the set of cases itself changed. The comment says which, and what to do.
- **no answer**: a job stopped before it had a result. Open the log that the comment names, then run it again.

With the usual setup, every new commit runs the check again, and the comment changes in place. It keeps count of earlier red answers.

## What is noise?

An AI does not answer the same way each time. The same version can pass 97 of 100 cases today and 95 tomorrow. So the check runs every case several times, and says how often chance alone makes a drop this large: "at most 2 times in 10,000" is hardly chance, "as often as 35 times in 100" may well be.

## What the comment cannot see

- A small drop that is spread over many cases.
- Whether the cases are good, and whether they cover what changed here.
- Whether the test itself got easier. The check runs this pull request's own code. The first line says when a file changed that can be a part of the test, but not every such file is seen.
- Whether the numbers are true. They are what the eval reported.

## Look at the runs yourself

Every run is in a receipt file. The comment says where it is, mostly under the line that starts with "More". Open the file on [the check page](https://triplepasslabs.com/tallylock/verify/). It shows each run and says whether the file still fits together. The page uploads nothing.

<details><summary>Every first line, and whether it is red or green</summary>

The check is red:

- **worse**: noise does not explain the loss. The comment lists the cases that broke, or else those that passed less often.
- **worse than the anchor**: no worse than the base branch, but worse than the last release. Small steps have added up.
- **it may be worse** (or "than the anchor"): it looks worse, and noise could explain that. This project stops a pull request for it (`on-unclear: block`).
- **not enough runs**: this check might not have noticed if cases had broken outright. An option can let it pass.
- **the cost is not known**: some tasks have no recorded cost, or no run finished a task. `allow-unknown: cost` lets it pass.
- **not compared**: there was nothing to compare with, and the comment says why. It is green where the check is new, and with `on-lock-change: accept`.
- **no answer**: the check left no receipt file, or the job that writes the comment stopped early. The comment says which log to open. It is green when only the comment has no answer.

The check is green:

- **no clear change**: no loss beyond noise. If the numbers went down a little, the comment says so.
- **better**: something got better by more than noise explains, and no average got worse by more than this project allows.
- **better** or **no clear change** "overall, but 3 cases broke": the average did not fall, but these cases passed in every run before and fail in every run now. "No result" or "only errors": no run now has an answer for them.
- **a real drop, inside the tolerance**: noise does not explain it, and this project allows that much. For a cost it says "a real rise".
- **the runs disagree with each other**: the numbers fell, but one run does not look like the next. Run it again. It is red with `on-unclear: block`.
- **the baseline runs disagree with each other**: a few very bad runs of the base branch pull its average down. Without them, this pull request would be worse. The comment names them. Look at them, or [record the base branch again](docs/BASELINES.md#record-main-again). The last release can have such runs too: "the anchor runs". It is red with `on-unclear: block`.

"But this check is red for another reason" means that this answer is not why the check failed, and the comment names the reason. When it says only "but this check is red", the comment could not find the reason: open the check's log. "Worse, but this check is green" means that the comment and the check do not agree: the comment makes the comparison again, in a clean job. Find out why before you merge.

In the log, "exit code 3" does not mean that the check crashed. It means that the check found a reason to fail.

</details>

<details><summary>What else the first line can say</summary>

- "this pull request changes the check itself": it changes the lock (the list of cases and the rules), the test set, the baseline file or anything under `.github/`. Look at that change first.
- "this pull request may change the test itself": it changes a file that can be a part of the test, and the numbers cannot show whether the test got easier there. The comment links to the change. Such a file is one that this project listed, or one that the check's command runs: a program, a config, or the tests in a folder. Other code and data files in the same folder count too when a folder in their path has "eval", "test" or "bench" in its name ("retrieval" and "latest" do not count). Texts (`.txt`, `.md`), hidden files, and what lies in a folder below the program do not count there. What a program or a shell script loads from another folder is not seen. The comment of a red check says all this further down.
- "the test itself may have changed since the baseline": somebody else changed such a file, the lock or the test set after the run that this pull request is compared with. So the two sides may not have had the same test.
- "against the baseline at 57a8b38c, which had itself got worse": that run of the base branch was worse than the one before it. So "no clear change" means as bad as that.
- "with no older one to compare it with": no older run was left, none could be read, or the branch is new. So that run may have got worse too. "Whose own comparison gave no clear answer" means the same.
- "started by hand": a person started that run of the base branch, or ran it again. A person can repeat a run until the numbers suit.
- "3 commits older than the base": the newer commits of the base branch have no recorded runs yet.
- A word in brackets, as in "TallyLock (safety)", is the name of the check. A project can have more than one.

</details>

<details><summary>Three more lines of the comment</summary>

- "The baseline's runs were timestamped 45 days before the new ones": in that time something outside the code may have changed, such as the model behind an API. So a loss need not come from this pull request. The next push to the base branch that runs this check records a newer baseline. Update the pull request after that, with "Update branch" or a new commit. Then both sides are from about the same time. A scheduled run on the same commit can be enough too: run this check again after it. But when that run got worse itself, the older one can stay the baseline.
- "No file matches `evals/judge.py` of the input check-files": this project's list of test files names something that is not there, perhaps because it has a new name. A change of the right file may not show then, so somebody should correct that list.
- "This pull request changes `prompts/new.json`, which the check's command names: look at that change": the file stands in the command that starts the eval. It can be what is tested, such as a prompt, or something that decides the numbers, such as a list of cases.

</details>

<details><summary>How the comment keeps count</summary>

There is one comment for each check, and every new answer replaces the last one. It answers only for the commit that it names. Every earlier check of the same commit stays in it as a line, which names the base branch if that was another one. One more line counts the answers for earlier commits. So neither a new run nor a new commit hides a red answer. If somebody else edits the comment, it says so from then on.

A line "Looser than the default" lists options that let more through than usual. [The list of inputs](docs/INPUTS.md#inputs-of-the-check) explains each of them.

</details>

<details><summary>Is this the real comment?</summary>

The check's comment comes from `github-actions`, with GitHub's label "bot" beside the name, and it usually links its run. Nobody can type that label: only a workflow of this repository can write under that name. That can also be a workflow that the pull request itself brings. So when it changes a file under `.github/`, read that change before you trust a comment. The real one then says that the pull request changes the check itself, unless it has no answer.

The check edits its own comment after each new run, so the word "edited" alone says nothing. GitHub's menu behind that word shows who changed the comment last. If this project gave the action a token of its own, the name is another one.

</details>
