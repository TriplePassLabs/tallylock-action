# What the TallyLock comment means

This project tests its AI with an eval, a fixed set of cases. A check ran that eval several times on this pull request, and compared the results with earlier ones. The comment is its answer.

## May I merge?

**Red: not yet.** The first line says why.

**Green: the check has nothing against it.** That does not prove that the change is good. Read the first line, and review the change as always.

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
- Whether the cases are good ones, and whether they cover what changed here.
- Whether the eval itself got easier. The check runs this pull request's own code. The comment names a changed file if the check's command names it, but not the files that this file loads.
- Whether the numbers are true. They are what the eval reported.

## Look at the runs yourself

Every run is in a receipt file. The comment links to it, mostly under the line that starts with "More". Download the file while you are signed in to GitHub. Then open it on [the check page](https://triplepasslabs.com/tallylock/verify/). It shows each run and says whether the file still fits together. The page uploads nothing.

<details><summary>Every first line, and whether it is red or green</summary>

| First line | What it means | The check is |
|---|---|---|
| worse | A loss that noise does not explain. The comment lists the cases that broke, or else those that passed less often | red |
| worse than the anchor | No worse than the base branch, but worse than the last release: small steps have added up | red |
| it may be worse (or "than the anchor") | It looks worse, and noise could explain that. This project stops a pull request for it (`on-unclear: block`) | red |
| no clear change | No loss beyond noise. If the numbers went down a little, the comment says so | green |
| better | Something got better by more than noise explains, and no average got worse by more than this project allows | green |
| better or no clear change "overall, but 3 cases broke" | The average did not fall, but these cases passed in every run before and fail in every run now. "No result" or "only errors": no run now has an answer for them | green |
| a real drop, inside the tolerance | Noise does not explain it, and this project allows that much. For a cost it says "a real rise" | green |
| the runs disagree with each other | The numbers fell, but one run does not look like the next. Run it again | green, unless `on-unclear: block` |
| the baseline runs disagree with each other | A few very bad runs of the base branch pull its average down. Without them, this pull request would be worse. The comment names them. Look at them, or [record the base branch again](README.md#record-main-again). The last release can have such runs too: "the anchor runs" | green, unless `on-unclear: block` |
| not enough runs | This check might not have noticed if cases had broken outright | red, unless an option allows it |
| the cost is not known | Some tasks have no recorded cost, or no run finished a task | red, unless `allow-unknown: cost` |
| not compared | There was nothing to compare with, and the comment says why | red, except where the check is new, and with `on-lock-change: accept` |
| no answer | The check left no receipt file, or the job that writes the comment stopped early. The comment says which log to open | red, or green when only the comment has no answer |

"But this check is red for another reason" means that this answer is not why the check failed, and the comment names the reason. When it says only "but this check is red", the comment could not find the reason: open the check's log. "Worse, but this check is green" means that the comment and the check do not agree: the comment makes the comparison again, in a clean job. Find out why before you merge.

In the log, "exit code 3" does not mean that the check crashed. It means that the check found a reason to fail.

</details>

<details><summary>What else the first line can say</summary>

- "this pull request changes the check itself": it changes the lock (the list of cases and the rules), the test set, the baseline file or anything under `.github/`. Look at that change first. This stands in place of "better" and "no clear change", and next to every other answer.
- "this pull request may change how answers are counted": it changes a file that this project listed for that, such as a grader. The comment names it.
- "against the baseline at 57a8b38c, which had itself got worse": that run of the base branch was worse than the one before it. So "no clear change" means as bad as that.
- "with no older one to compare it with": no older run was left, none could be read, or the branch is new. So that run may have got worse too. "Whose own comparison gave no clear answer" means the same.
- "started by hand": a person started that run of the base branch, or ran it again. A person can repeat a run until the numbers suit.
- "3 commits older than the base": the newer commits of the base branch have no recorded runs yet.
- A word in brackets, as in "TallyLock (safety)", is the name of the check. A project can have more than one.

</details>

<details><summary>How the comment keeps count</summary>

There is one comment for each check, and every new answer replaces the last one. It answers only for the commit that it names. Every earlier check of the same commit stays in it as a line, which names the base branch if that was another one. One more line counts the answers for earlier commits. So neither a new run nor a new commit hides a red answer. If somebody else edits the comment, it says so from then on.

A line "Looser than the default" lists options that let more through than usual. [The README](README.md#inputs-of-the-check) explains each of them.

</details>
