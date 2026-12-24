# Your cases

How many cases and runs you need, what to do when your cases change, which files belong to your test, and an eval without cases. Back to the [README](../README.md).

## How many cases and runs

The check runs your eval 5 times on each commit (`repeat`). That is made for cases that break outright: they passed all 5 runs on `main`, and none of the 5 runs now. If more than 10% of your cases could break like that without this check usually noticing (`min-detectable`), it says "not enough runs" and blocks. When no case is flaky, the default 5 runs are enough for a set of any size, and 3 runs need at least 11 cases. Flaky cases need more runs: a set of up to 10 cases with flaky ones can need 7. When your results have costs, stay with 5 runs or more: with 3 runs the cost can often not be judged, and that blocks.

So `repeat: '3'` saves money if you have at least 11 cases, none is flaky, and your results hold no costs.

A small drop that is spread over many cases is much harder to see. With 14 cases, a drop of 5 points was found 11 times in 100 with 5 runs, 63 times with 20 and 96 times with 50. With 100 cases, 5 runs found it 81 times. [Methods](https://github.com/TriplePassLabs/tallylock/blob/main/docs/METHODS.md#how-many-runs-do-i-need) has the table. The comment says how small a drop can look like noise. More runs need more time: 50 runs of an eval that takes 2 minutes need 100, so raise `timeout-minutes` with them. GitHub ends a job on its own runners after 6 hours.

## When your cases change

**New cases.** Put them into your eval and write a new lock in the same pull request, with the same options as the last time. `--replace` writes over the old one:

```sh
python evals/run_eval.py
tallylock lock new --replace --profile cases-jsonl-v1 --cases-from results.jsonl --name "my cases" --out evals/lock.json
```

The check compares all the old cases, and the comment says how many are new and how often they passed. Its first line goes on with "but this pull request changes the check itself", because the lock belongs to the check. From the next run of `main` on, every case counts. If you forget the new lock, the old cases are compared too. A warning says how many cases are not in it and names up to ten of them, and the comment has the commands for a new one. A case that you took out then counts as failed, and the comment says that it has no result.

**Fewer cases, or another rule.** To take out or rename a case, or to change a rule of the lock such as the pass rule, a person has to decide, because that can hide a drop. Nothing is compared then, and the check blocks. The first line says "not compared, so this check is red, and this pull request changes the check itself", and the comment names up to five of the cases that are gone. Make this change in a pull request of its own, so that it hides nothing else. To see what it hides, record the old version again on your computer with the new eval: keep the new test cases and the new lock, put back only what you are testing (the old prompt, model or code), and compare the two as in [the preview](PREVIEW.md). Then:

- Paste the line from the comment into `check` and into `comment`, below `with:`. It is `on-lock-change: accept:` with the digest of the new lock. The check then passes with a warning. The line can stay in the file, because it accepts this one lock only. The next change of the lock blocks again. You need not wait for the red check: `tallylock lock new --replace` prints this line when a case is gone, so both changes fit into one commit.
- Or a person who may bypass the rule merges it.

The next run of `main` records the first baseline with the new lock. Until it is done, a pull request that changes neither the lock nor the workflow file blocks with `baseline_old_lock`, also with that line. Run those checks again after it. The last release still has the old lock, so it is not used as the anchor, and your next release needs the same line in its `check` and `attach`.

**Another question, the same name.** A case is known by its name only. When you change what a case asks or expects, the check compares the new version with the old one. If it fails now, the comment lists it as broken.

**An eval that prints one number** has no lock. A changed `dataset` blocks with `setup_changed`, and no option accepts it, so a person who may bypass the rule has to merge it.

## Files that are a part of the test

A pull request can make its own test easier, and the numbers do not show that. The first line says "this pull request changes the check itself" for the lock, the file of `dataset`, the baseline file, the workflow file, and each file under `.github/` that the workflow file names, or that such a file names in turn. A folder counts whole, and a script counts with the files beside it. Any other changed file there is named in the fold of the comment. A reusable workflow or an action in another repository can change without a file in the pull request, so pin it to a full commit. When the check is green, it says "may change the test itself" for a file of `check-files` and for what `command` runs: a program, a config, or tests in a folder. Other code and data files in the same folder count too when a folder in their path has "eval", "test" or "bench" in its name (not "retrieval" or "latest"). What your eval loads from elsewhere is not seen, and `npm run eval` shows no file.

Keep what you test, such as a prompt, out of `evals/`, or every new one counts. If it must stay there, make it a `.txt` or `.md` file. A folder below helps too, unless a tool like pytest gets all of `evals/`. Let `check-files` name the files of the test one by one. `*` stays within one folder, `**` does not, and a folder stands for all its files. Name a submodule by its folder, a linked file by its real path.

## An eval that prints one number

No cases, only a score? Let your eval print it on a line of its own. In Python: `print(f"tallylock: score={passed / total}")`. It must end with exit code 0. Leave out the lock, and say which way is better. In the check:

```yaml
        with:
          command: '["python", "evals/run_eval.py"]'
          score-direction: higher
          dataset: evals/cases.csv
          baseline: branch
```

In the comment:

```yaml
        with:
          score-direction: higher
          dataset: evals/cases.csv
          baseline: branch
          check-result: ${{ needs.check.result }}
```

If the command names what you compare, for example `--model B`, set `on-command-change: accept` in both. Otherwise every new model blocks as another command.
