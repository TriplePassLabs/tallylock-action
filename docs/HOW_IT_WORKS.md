# How it works

What each part of the action does, step by step. Back to the [README](../README.md).

## The check

Each step is one composite step. Inputs reach the scripts only through `env:`, never written into a script.

1. Preconditions: a Linux runner, not `pull_request_target`, Python 3.11 to 3.14 (add `actions/setup-python` first), and every input checked. This step records the absolute paths of `python3`, `git` and `gh`, the SHA-256 of the interpreter and the `PATH`. Every later step runs that interpreter only after checking its SHA-256, and makes no new `PATH` lookup.
2. The commit under test is `GITHUB_SHA`. `HEAD` must equal it, or exit 2 `checkout_mismatch`. A baseline from a release or a branch needs the full history, or exit 2 `shallow_clone`. On a pull request it must be GitHub's test merge of the head commit.
3. Tracked files must be unchanged, or exit 3 `candidate_dirty` before anything runs.
4. TallyLock is installed in a virtual environment with `pip install --require-hashes --only-binary :all: --no-deps` from this repository's requirements file, three tries.
5. The baseline is found: see [Baselines](BASELINES.md).
6. For a release, the ledger store branch is fetched and its history is checked: under `.tallylock/plans/` a commit may only add files and append lines to a ledger, or `ledger_store_rewritten`. For a release baseline, the store commit recorded with it must still be in the history, and its plan in the store. TallyLock checks and merges the stored plans of this commit, and copies the others as they are. Pull requests, merge queues and `baseline: branch` skip this step.
7. The eval runs under `tallylock run`. Its output is printed between `::stop-commands::` markers with a random token, so nothing it prints becomes a workflow command. Its environment has no `GITHUB_ENV`, `GITHUB_PATH`, `GITHUB_OUTPUT`, `GITHUB_STEP_SUMMARY`, `GITHUB_STATE` or Actions runtime token. If it changed one of the runner's command files, the file is put back and the check stops with an error.
8. The timestamp services get the hash of the newest ledger head. One timestamp is enough, and the check waits 10 seconds at most. Where one is required, it waits 30, and asks again after 10, 30 and 90 seconds.
9. The receipt file is exported, never with outputs, and verified.
10. `tallylock gate` decides. When the action itself blocks (for example `branch_baseline_not_found`), it writes that into the gate report too.
11. One error annotation for each block reason, from a fixed table of sentences, never from a file. The summary goes to the job summary.
12. The receipt file and the gate report are uploaded as the artifact `tallylock-<name>`, and for the store the plan as `tallylock-<name>-ledger`, kept for 1 day. When the check of a pull request stopped before it ran the eval, one word that says why is uploaded as `tallylock-<name>-stopped`, for the comment.
13. The step exits with the gate's code: 0 pass or recorded, 3 blocked, 2 or 5 on errors. When it is red, the log ends with the reasons, and with the last lines that a run without results printed. They were in the log before, further up.

With `baseline: branch`, a run on a branch is recorded. It is compared with the baseline before it, so that a later pull request can say that `main` itself got worse earlier, and which cases broke there, but that never blocks it. Only a run [without results](BASELINES.md#a-run-of-main-without-results) ends red.

## `store`

It refuses pull request and merge queue events, downloads the plan, checks the branch history again, and refuses a gate report that names another run, event, ref or commit. It leaves out any gate report inside the plan, merges append only, adds its own report as `gates/<run_id>-<run_attempt>-<name>.json`, commits as `github-actions[bot]` and pushes, with one retry. Its output `tip` is the store commit.

## `comment`

It checks out no code. From the check's artifact it takes one file, the receipt file, as data. It finds the baseline and the anchor again, installs TallyLock from the same hash-pinned file, runs the gate again in a step without a token, and writes the comment itself. A run of `main` that GitHub stored after the check had ended does not count, because the check could not see it. Of the gate report the comment job reads two numbers: the run and the attempt that the check was compared with. They can only choose between runs of `main` that GitHub lists and that ended around the same time. So a forged gate report cannot bring a baseline of its own. What the pull request changes is read from the tested merge commit itself. Whether the check job passed comes from GitHub, through `check-result`. Case names are shown only inside code spans, so they cannot mention people or make links. It changes only a comment that `github-actions[bot]` wrote, that starts with its own marker and that belongs to its own workflow file, and reads that comment again right before it writes. When the pull request has a newer head commit or another base branch by then, it writes nothing.

## `attach`

It downloads `tallylock-<name>`, refuses a tag whose release is already published, verifies the receipt file with a fresh install, and requires the gate report to say `pass` for this receipt file and for the tag's commit. Then it runs `tallylock gate` again in its own job, against the baseline it resolves and downloads again, with its own policy inputs. That verdict must be `pass`, and its claim states, baseline file and policy must equal the check's report; else exit 3 and nothing is created. It creates a draft (or uses an existing draft), uploads both files without `--clobber`, publishes, and runs `gh release verify` and `gh release verify-asset` when the release is immutable.
