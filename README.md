# TallyLock check for pull requests and releases

This GitHub Action runs your eval a few times on every pull request, compares it with your main branch, and posts one comment: better, worse, no clear change, or not enough runs. When something broke, the comment names the cases. Noise from run to run does not block a pull request. A drop that noise does not explain does. The same check can hold back a release.

It is built on [TallyLock](https://github.com/TriplePassLabs/tallylock). Every run is recorded, and every answer comes with a receipt file that anyone can check again.

See it on two real pull requests: [one breaks three cases](https://github.com/TriplePassLabs/tallylock-action-demo/pull/41), and [one breaks none](https://github.com/TriplePassLabs/tallylock-action-demo/pull/42).

What it costs, and what leaves the runner:

- **Your model bill.** The eval runs 5 times for each push to a pull request and each push to `main`, each time somebody edits a pull request's title or text, and once a month. [Fewer runs](#how-many-cases-and-runs) are possible.
- **No fee, no account.** The action is free. In a private repository, GitHub counts the minutes that the runs take.
- **A hash, never your data.** Two public timestamp services get one hash per check. The names and results of your cases are in your repository's artifacts, for everybody who can read the repository.

## Check every pull request

1. Make your eval write `results.jsonl`, one line for each case: `{"case": "arith-1", "pass": true}`. It may end with any exit code when cases fail, because only the file counts. A run that writes no file counts as failed, and the check blocks. If you use DeepEval, Inspect AI, promptfoo, Phoenix, LangSmith, Braintrust or OpenTelemetry, TallyLock reads their files too: see [Import results](https://github.com/TriplePassLabs/tallylock/blob/main/docs/IMPORTS.md). [EVAL_TOOLS.md](EVAL_TOOLS.md) has the whole workflow for promptfoo, and what is different for Inspect AI.
2. Lock the list of cases, once, and commit the lock. The `.gitignore` lines keep the results and the files of step 3 out of your commits, and `.tallylock/` too, because in CI the record lives in the runs' receipt files and, for releases, in [the store](#what-the-ledger-store-keeps):

   ```sh
   pip install tallylock
   python evals/run_eval.py
   tallylock lock new --profile cases-jsonl-v1 --cases-from results.jsonl --name "my cases" --out evals/lock.json
   printf '%s\n' '' results.jsonl .tallylock/ /before.json /after.json /comment.md >> .gitignore
   git add evals .gitignore && git commit -m "Lock the eval cases"
   ```

3. Try it on your computer before you push, if you like. Record the version you have:

   ```sh
   tallylock run --repeat 5 --no-tsa --no-anchor --lock evals/lock.json --import cases-jsonl-v1:results.jsonl -- python evals/run_eval.py
   tallylock score
   tallylock export PLAN --format receipt --out before.json
   ```

   In place of `PLAN` write the ID that `tallylock score` shows. "Exit code 1, from your command" is fine when some cases fail. Now make your change and commit it. Then give the same three commands again, with the new ID and `after.json`, and compare:

   ```sh
   tallylock gate after.json --baseline before.json --no-require-timestamp --name release --comment-md comment.md
   ```

   `comment.md` holds the answer, the numbers and the broken cases, as the pull request would show them. Exit code 3 means that the check would block. To try another change, delete `after.json` and `comment.md` first.

4. Save this as `.github/workflows/tallylock.yml`, and change the lines that install and run your eval. If your eval needs no packages, delete the line with `requirements.txt`. The lock may lie anywhere in the repository: write its path in both jobs. `{seed}` in `command` becomes the number of the run. Then merge the file into `main`. The push to `main` records the first baseline. When that run is done, every pull request gets an answer.

```yaml
name: TallyLock
on:
  push:
    branches: [main]
  pull_request:
    types: [opened, synchronize, reopened, edited]
  schedule:
    - cron: '23 5 1 * *'
  workflow_dispatch:
permissions: {}
jobs:
  check:
    runs-on: ubuntu-24.04
    timeout-minutes: 60
    permissions:
      contents: read
      actions: read
    steps:
      - uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1 # v7.0.1
        with:
          fetch-depth: 0
          persist-credentials: false
      - uses: actions/setup-python@6d4fd22b20465ccc0f7354476588e8df7c9ca0e0 # v7.1.0
        with:
          python-version: '3.12'
      - run: python -m pip install -r evals/requirements.txt
      - uses: TriplePassLabs/tallylock-action@3a830c1c219ad610a83b7a57fca693a4c7952082 # v2.1.1
        with:
          lock: evals/lock.json
          command: '["python", "evals/run_eval.py"]'
          import: cases-jsonl-v1:results.jsonl
          baseline: branch
  comment:
    needs: check
    if: ${{ !cancelled() && github.event_name == 'pull_request' }}
    runs-on: ubuntu-24.04
    timeout-minutes: 15
    concurrency:
      group: tallylock-comment-${{ github.event.pull_request.number }}
      queue: max
    permissions:
      contents: read
      actions: read
      pull-requests: write
    steps:
      - uses: TriplePassLabs/tallylock-action/comment@3a830c1c219ad610a83b7a57fca693a4c7952082 # v2.1.1
        with:
          lock: evals/lock.json
          baseline: branch
          check-result: ${{ needs.check.result }}
```

5. Make the job `check` a required status check for `main`, in the repository's rules. Without that, a red check does not stop a merge.

No job here can write to your repository. The last run on `main` is the baseline, and the monthly run is there because GitHub deletes artifacts after 90 days. In a public repository GitHub turns a schedule off after 60 days without activity. If a check says that there is no baseline, open Actions, choose this workflow and press "Run workflow" on `main`.

If your eval calls a model, give the key to the check step only ([forks](#forks) get none):

```yaml
        env:
          OPENAI_API_KEY: ${{ secrets.OPENAI_API_KEY }}
```

### Questions

**Can a colleague loosen the check in their own pull request and stay green?** Yes. GitHub runs the workflow file of the pull request itself. The first line of the comment then says "this pull request changes the check itself", and the comment lists every option of the comparison that is not the default. But a change of the eval's own code is not named, and whoever rewrites the workflow can take the comment out too. So let a code owner review `.github/` and `evals/`: see [Repository settings](#repository-settings).

**Can we use 3 runs to save money?** Yes, with `repeat: '3'`, if you have at least 11 cases, none is flaky, and your results hold no costs. See [How many cases and runs](#how-many-cases-and-runs).

**How do we take a bad case out without an admin?** With `on-lock-change: accept`: see [When your cases change](#when-your-cases-change).

**Does it work with an eval that is not Python?** Yes. `command` starts any program, for example `'["node", "evals/run.js"]'`. The program has to write `results.jsonl`, or another file that TallyLock reads. Set up your language before the check, and keep `setup-python`: the action itself runs on Python.

**What if a timestamp service is down?** One of the two is enough. When both are down, a pull request is checked as always, and the job summary says that the timestamp is missing. A release blocks until you run it again later, because its receipt file has to show when the runs were made. `require-timestamp` changes that.

### An eval that prints one number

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

### What the comment says

| First line | What it means | Check |
|---|---|---|
| worse | A drop that noise does not explain. The comment lists the cases that broke, or else those that passed less often | blocks |
| worse than the anchor | No worse than `main`, but worse than the last release: small steps have added up | blocks |
| no clear change | No drop beyond noise. If the numbers went down a little, the comment says so | passes |
| better | A rise that noise does not explain, and nothing got worse | passes |
| better or no clear change "overall, but 3 cases broke" | The average did not fall, but these cases passed in every run on `main` and fail in every run now. "Have no result": no run now holds them | passes |
| a real drop, inside your tolerance | Noise does not explain it, and your lock's tolerance allows it | passes |
| the runs disagree with each other | The numbers fell, but one run does not look like the next. Run it again | passes, unless `on-unclear: block` |
| the baseline runs disagree with each other | A few very bad runs of `main` pull its average down. Without them, this pull request would be worse. The comment names them. Look at them, or [record `main` again](#record-main-again). The last release can have such runs too: "the anchor runs" | passes, unless `on-unclear: block` |
| not enough runs | The check could not have seen a real loss. It does not say that something got worse | blocks |
| the cost is not known | Some tasks have no recorded cost, or no run finished a task | blocks |
| not compared | There was nothing to compare with, and the comment says why | blocks, except for a first adoption and with `on-lock-change: accept` |
| no answer | The check left no receipt file. See its log | failed |

The first line also says what limits the answer:

- "this pull request changes the check itself": it changes the lock, the test set, the baseline file or anything under `.github/`. Review that change first. This stands in place of "better" and "no clear change", and next to every other answer. The comment also lists every option of the comparison that is not the default.
- "against the baseline at 57a8b38c, which had itself got worse": that run of `main` was worse than the one before it, so "no clear change" means as bad as that.
- "with no older one to compare it with": none was left, none could be read, or the base branch is new. So that run may have got worse. "Whose own comparison gave no clear answer" means that too.
- "started by hand": a manual run of `main`, or one that somebody ran again. A person can repeat those until the numbers suit them.
- "baseline 3 commits older than the base": the newer commits on `main` have no baseline.
- "but the check job did not pass": this comparison is fine, and the check failed for another reason. See its log.
- "blocked here, but the check job passed": the comment makes the comparison again in a clean job, and the two do not agree. Find out why before you merge.

There is one comment for each gate `name` (in brackets, `release` by default), updated in place. It answers only for the commit it names. The commit of the "candidate plan" is GitHub's test merge of that commit. It says which run of `main` recorded the baseline, and what started it. Every earlier check of the same commit stays in it as a line, which names the base branch if that was another one. One line counts the answers for earlier commits. So neither a re-run nor a new commit hides a red one. If somebody else edits the comment, it says so from then on.

The comment is there to read. The required check decides.

### How many cases and runs

The check runs your eval 5 times on each commit (`repeat`). That is made for cases that break outright: they passed in every run on `main`, and fail in every run now. If more than 10% of your cases could break like that without this check usually noticing (`min-detectable`), it says "not enough runs" and blocks. When no case is flaky, the default 5 runs are enough for a set of any size, and 3 runs need at least 11 cases. Flaky cases need more runs: a set of up to 10 cases with flaky ones can need 7. When your results have costs, stay with 5 runs or more: with 3 runs the cost can often not be judged, and that blocks.

A small drop that is spread over many cases is much harder to see. In one set of 14 cases, a fall of the pass rate from 86% to 81% was found 8 times in 100 with 5 runs, 37 times with 20, and 77 times with 50, which is the most that `repeat` takes. The comment says how small a drop can look like noise. More runs need more time: 50 runs of an eval that takes 2 minutes need 100, so raise `timeout-minutes` with them. GitHub ends every job after 6 hours.

### When your cases change

To add cases, put them into your eval and write a new lock in the same pull request. TallyLock never writes over a lock, so delete the old one first, and give the same options as the last time:

```sh
rm evals/lock.json
python evals/run_eval.py
tallylock lock new --profile cases-jsonl-v1 --cases-from results.jsonl --name "my cases" --out evals/lock.json
```

The check compares all the old cases, and the comment says how many are new and how often they passed. Its first line says "this pull request changes the check itself", because the lock is a part of the check. From the next run of `main` on, every case counts. If you forget the new lock, the old cases are compared too, and a warning says how many cases are not in it. A case that you took out then counts as failed, and the comment says that it has no result.

To take out or rename a case, or to change a rule of the lock such as the pass rule, a person has to decide, because that can hide a drop. Nothing is compared then, and the check blocks. The first line says "not compared, and this pull request changes the check itself", and the comment names up to five of the cases that are gone. Make this change in a pull request of its own, so that it hides nothing else. To see what it hides, record the old version again on your computer with the new eval: keep the new test cases and the new lock, put back only what you are testing (the old prompt, model or code), and compare the two as in [step 3](#check-every-pull-request). Then:

- Set `on-lock-change: accept` in `check` and in `comment`. The check then passes with a warning. Take the option out again after the merge.
- Or a person who may bypass the rule merges it.

The next run of `main` records the first baseline with the new lock. Until it is done, a pull request that changes neither the lock nor the workflow file blocks with `baseline_old_lock`, also with `accept`. Run those checks again after it. The last release still has the old lock, so it is not used as the anchor, and your next release needs `on-lock-change: accept` in its `check` and `attach`.

A case is known by its name only. When you change what a case asks or expects, the check compares the new version with the old one. If it fails now, the comment lists it as broken.

An eval that prints one number has no lock. A changed `dataset` blocks with `setup_changed`, and no option accepts it, so a person who may bypass the rule has to merge it.

### Required checks

GitHub counts a skipped job as a success. So do not put an `if:` or a `paths:` filter on the check, and keep `!cancelled()` on the comment job. The workflow also runs on `edited`, because a pull request can change its base branch and the check must then answer again. GitHub sends the same event for a new title, and the check runs then too. Skipping it there would turn a red check green.

### Forks

A pull request from a fork gets a read-only token and no secrets. An eval that needs no key is checked as always, and the comment job writes its text to the job summary instead. Never use `pull_request_target`: the action refuses it. Repository variables do not reach forks either, so write inputs such as `name` as plain text in the workflow.

An eval that needs a key cannot run there. The check is red, and its job summary says "not enough runs", or "worse" when your eval counts a case without an answer as failed. Put this step before the check, with the name of your key, and it says the real reason:

```yaml
      - name: Stop when there is no key
        env:
          KEY: ${{ secrets.OPENAI_API_KEY }}
        run: |
          if [ -z "$KEY" ]; then
            echo "::error title=The eval did not run::This run got no key. Forks and Dependabot get none, so a maintainer has to push their changes to a branch of this repository."
            exit 1
          fi
```

To get such a change checked, fetch it and read all of it, the workflow files too:

```sh
gh pr checkout 123 --branch from-fork-123
git diff origin/main...from-fork-123
```

Then push what you read: `git push origin from-fork-123`. Open a pull request from that branch, and merge that one. From the push on, its code runs with your key, and its workflow files with every secret that they name and a token that can write.

A fork can change the workflow file in its own pull request, and then the check runs as the fork wrote it. Turn on [approval for workflow runs from outside contributors](https://docs.github.com/en/actions/how-tos/manage-workflow-runs/approve-runs-from-forks), and read changes to `.github/workflows` before you approve.

### Dependabot

Dependabot's runs get no Actions secrets either. Add the key as a Dependabot secret, or push the change yourself the same way.

### Merge queue

If `main` has a merge queue, add `merge_group:` under `on:`. The check then compares the queue's commit with the commit it goes on top of. `comment` does not run there.

## Check a release

When you push a tag, this workflow runs the eval, compares it with the receipt file attached to the previous release, and creates the release only when the check passed.

```yaml
name: Release

on:
  push:
    tags:
      - 'v*'

permissions: {}

concurrency:
  group: tallylock-ledger
  cancel-in-progress: false
  queue: max

jobs:
  check:
    runs-on: ubuntu-24.04
    timeout-minutes: 60
    permissions:
      contents: read
    outputs:
      verdict: ${{ steps.gate.outputs.verdict }}
    steps:
      - name: Check out the tagged commit with full history
        uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1 # v7.0.1
        with:
          fetch-depth: 0
          persist-credentials: false

      - name: Set up Python
        uses: actions/setup-python@6d4fd22b20465ccc0f7354476588e8df7c9ca0e0 # v7.1.0
        with:
          python-version: '3.12'

      - name: Install the eval's dependencies
        run: python -m pip install --require-hashes -r evals/requirements.txt

      - name: Run the locked tests and compare with the previous release
        id: gate
        uses: TriplePassLabs/tallylock-action@3a830c1c219ad610a83b7a57fca693a4c7952082 # v2.1.1
        env:
          OPENAI_API_KEY: ${{ secrets.OPENAI_API_KEY }}
        with:
          lock: evals/lock.json
          command: '["deepeval", "test", "run", "evals/test_arith.py"]'
          import: deepeval-test-run-v1:.deepeval/.latest_run_full.json

  store:
    needs: check
    if: ${{ !cancelled() }}
    runs-on: ubuntu-24.04
    timeout-minutes: 10
    permissions:
      contents: write
    outputs:
      tip: ${{ steps.store.outputs.tip }}
    steps:
      - name: Keep every attempt in the ledger store
        id: store
        uses: TriplePassLabs/tallylock-action/store@3a830c1c219ad610a83b7a57fca693a4c7952082 # v2.1.1

  release:
    needs: [check, store]
    if: ${{ needs.check.outputs.verdict == 'pass' }}
    runs-on: ubuntu-24.04
    timeout-minutes: 10
    environment: release
    permissions:
      contents: write
    steps:
      - name: Create the release with the receipt attached
        uses: TriplePassLabs/tallylock-action/attach@3a830c1c219ad610a83b7a57fca693a4c7952082 # v2.1.1
        with:
          store-tip: ${{ needs.store.outputs.tip }}

  publish:
    needs: release
    runs-on: ubuntu-24.04
    timeout-minutes: 15
    environment: release
    permissions:
      contents: read
      id-token: write
    steps:
      - run: echo "Publish packages here. This job runs only after the check passed and the release exists."
```

- The check job runs the eval with `contents: read`. The store and release jobs have `contents: write`, check out no code and run nothing from the artifacts.
- `store` runs whatever the verdict, so a blocked run is kept. `release` needs the check to pass. Anything that publishes needs `release`.
- Never gate on `release: published`: by then the release is public, and an immutable release takes no more files.
- A release created with `GITHUB_TOKEN` starts no other workflow, so publishing must be a job in this workflow.
- Every job that writes the store is in one concurrency group with `queue: max`, so two pushes never race and none is dropped.
- Push one tag at a time. GitHub creates no event when more than three tags are pushed at once.
- With both workflows in one repository, give the two checks the same `name` only when they run the same eval and the same lock.

## What changed since v2.0.0

- v2.1.1: TallyLock 0.3.3. The comment says when a case was not run, and what to do about a first or a dropped lock. `tallylock-version` still takes 0.3.0 and 0.3.2.
- v2.1.0: when a lock lost cases, the comment names them. When the baseline limits the answer, the first line names its commit. An earlier check against another base branch names that branch. Where no timestamp is required, a silent service costs 10 seconds, not 30.

## What changed from v1

The moving `v1` tag stays on v1.2.0. Nothing changes until you change the pin.

- The noise rule decides. v1 blocked any drop. v2 blocks a drop that noise does not explain, and blocks when there are too few runs to tell. `rule: exact` brings back v1's rule and its report format.
- `repeat` is 5 by default, not 1, and at least 3 in `mode: gate`. If the last release has fewer than 3 runs, the first v2 release blocks with `too_few_runs`. Set `rule: exact` for that one release.
- TallyLock 0.3.0 or later only. If you need an older one, stay on v1.
- New: the `comment` action, `baseline: branch`, plain scores, merge queues, and their options.
- `require-timestamp` is `auto`. A release still needs a timestamp, and a pull request does not.
- On a pull request, a `file:` baseline is read at the commit the pull request starts from. v1 read the pull request's own copy. This needs `fetch-depth: 0`.
- `store` refuses a plan that another run, event or commit made, and the history check refuses merge commits on the store branch.
- Every command but the eval has a time limit, so set `timeout-minutes` on the check job.
- The gate report has the format `tallylock.release-gate.v2`. The outputs `score` and `baseline-commit` are new, and a claim can be `unclear`.

## Signed labels (`sign: true`)

`attach` can sign the receipt file with the release job's own identity, and add the signed label to the release as a third file. Set `sign: 'true'` on `attach`, and give the release job `id-token: write`. Signing writes the repository's name, the workflow path, the tag and the commit to a public log, where they stay forever. [SIGNED_LABELS.md](SIGNED_LABELS.md) has the job, what happens in it, and how a reader checks a label.

## How it works

### The check

Each step is one composite step. Inputs reach the scripts only through `env:`, never written into a script.

1. Preconditions: a Linux runner, not `pull_request_target`, Python 3.11 to 3.14 (add `actions/setup-python` first), and every input checked. This step records the absolute paths of `python3`, `git` and `gh`, the SHA-256 of the interpreter and the `PATH`. Every later step runs that interpreter only after checking its SHA-256, and makes no new `PATH` lookup.
2. The commit under test is `GITHUB_SHA`. `HEAD` must equal it, or exit 2 `checkout_mismatch`. A baseline from a release or a branch needs the full history, or exit 2 `shallow_clone`. On a pull request it must be GitHub's test merge of the head commit.
3. Tracked files must be unchanged, or exit 3 `candidate_dirty` before anything runs.
4. TallyLock is installed in a virtual environment with `pip install --require-hashes --only-binary :all: --no-deps` from this repository's requirements file, three tries.
5. The baseline is found (see [Baselines](#baselines)).
6. For a release, the ledger store branch is fetched and its history is checked: under `.tallylock/plans/` a commit may only add files and append lines to a ledger, or `ledger_store_rewritten`. For a release baseline, the store commit recorded with it must still be in the history, and its plan in the store. TallyLock checks and merges the stored plans of this commit, and copies the others as they are. Pull requests, merge queues and `baseline: branch` skip this step.
7. The eval runs under `tallylock run`. Its output is printed between `::stop-commands::` markers with a random token, so nothing it prints becomes a workflow command. Its environment has no `GITHUB_ENV`, `GITHUB_PATH`, `GITHUB_OUTPUT`, `GITHUB_STEP_SUMMARY`, `GITHUB_STATE` or Actions runtime token. If it changed one of the runner's command files, the file is put back and the check stops with an error.
8. The timestamp services get the hash of the newest ledger head. One timestamp is enough, and the check waits 10 seconds at most. Where one is required, it waits 30, and asks again after 10, 30 and 90 seconds.
9. The receipt file is exported, never with outputs, and verified.
10. `tallylock gate` decides. When the action itself blocks (for example `branch_baseline_not_found`), it writes that into the gate report too.
11. One error annotation for each block reason, from a fixed table of sentences, never from a file. The summary goes to the job summary.
12. The receipt file and the gate report are uploaded as the artifact `tallylock-<name>`, and for the store the plan as `tallylock-<name>-ledger`, kept for 1 day.
13. The step exits with the gate's code: 0 pass or recorded, 3 blocked, 2 or 5 on errors.

With `baseline: branch`, a run on a branch is recorded and never blocked. It is still compared with the baseline before it, so a later pull request can say that its baseline had itself got worse.

### `store`

It refuses pull request and merge queue events, downloads the plan, checks the branch history again, and refuses a gate report that names another run, event, ref or commit. It leaves out any gate report inside the plan, merges append only, adds its own report as `gates/<run_id>-<run_attempt>-<name>.json`, commits as `github-actions[bot]` and pushes, with one retry. Its output `tip` is the store commit.

### `comment`

It checks out no code. From the check's artifact it takes one file, the receipt file, as data. It finds the baseline and the anchor again, installs TallyLock from the same hash-pinned file, runs the gate again in a step without a token, and writes the comment itself. So a forged gate report changes nothing. What the pull request changes is read from the tested merge commit itself. Whether the check job passed comes from GitHub, through `check-result`. Case names are shown only inside code spans, so they cannot mention people or make links. It changes only a comment that `github-actions[bot]` wrote and that starts with its own marker, and reads that comment again right before it writes. When the pull request has a newer head commit or another base branch by then, it writes nothing.

### `attach`

It downloads `tallylock-<name>`, refuses a tag whose release is already published, verifies the receipt file with a fresh install, and requires the gate report to say `pass` for this receipt file and for the tag's commit. Then it runs `tallylock gate` again in its own job, against the baseline it resolves and downloads again, with its own policy inputs. That verdict must be `pass`, and its claim states, baseline file and policy must equal the check's report; else exit 3 and nothing is created. It creates a draft (or uses an existing draft), uploads both files without `--clobber`, publishes, and runs `gh release verify` and `gh release verify-asset` when the release is immutable.

## Baselines

| `baseline` | Baseline | Bound to |
|---|---|---|
| `release` (default), the same as `release:previous` | the receipt file `tallylock-<name>-<plan8>.tallylock.json` on the newest earlier published release whose tag commit is an ancestor of the commit under test | that release's tag commit |
| `branch` | the receipt file in the artifact of the last run of this workflow on the pull request's base branch | a commit of the base branch, by GitHub's own record of the run |
| `release:<tag>` | the receipt file on the named release | that tag's commit |
| `file:<path>` | a receipt file committed in the repository | its plan head, which must be an ancestor |
| `none` | none; nothing is compared | |

### `baseline: branch`

The baseline is what this workflow recorded on the base branch itself. GitHub ties an artifact to the run that made it, and only the jobs of that run can make one. So nobody can plant a baseline by pushing a branch.

- The search starts at the first parent of the test merge and goes back along first parents, to the nearest commit with a recorded baseline. It reads at most the newest 1,000 pushes and 1,000 scheduled runs, and asks 100 of them for an artifact. A pull request that starts further back than that blocks when its own base commit has no baseline. Update it with the base branch.
- After a force push of `main`, push to `main` or run the workflow there once before you trust an answer that says "older than the base".
- To skip the eval for some pushes, filter them with `on.push.paths` and not with a job condition, because a run without an artifact uses up one of the 100.
- The run must be of the same workflow, on the base branch: a push, a scheduled run or a manual run. So keep the pushes and the pull requests in one workflow file.
- A push or a scheduled run that nobody ran again is automatic. A manual run and every later attempt of a run are started by hand, and a person can repeat them until one fits. So at one commit an automatic run comes first. One by hand comes before it only when the automatic one got worse and the one by hand is fine: it could be compared and is not clearly worse. Of two that are equal, the newest counts.
- When a commit has only runs by hand, and the best of them got worse or may have, it is passed over. The check then uses the nearest older automatic run. The comment says which run was passed over and why. The next push or scheduled run on `main` gives a new baseline. Only when there is no older automatic run does the check use the one by hand, and the first line says so.
- The artifact must hold exactly one receipt file and one gate report, both made by that run at that commit. If no run of the commit has such an artifact, the check blocks with `baseline_refused`.
- GitHub deletes artifacts after 90 days, or sooner if you set that. With no baseline left, the check blocks with `branch_baseline_not_found` or `baseline_expired`. Run the workflow on the base branch, then run the check again.
- The first pull request that brings the workflow has nothing to compare with. It passes with a warning, but only while no branch has a baseline, and the workflow file on the base branch is missing or writes out `release`, `release:<tag>`, `file:<path>` or `none` as every `baseline`. An expression, a reusable workflow or an action from your own repository (`uses: ./...`) counts as a branch baseline, because the file does not show what it does. Otherwise a missing baseline would give a green check.
- A pull request that adds a gate to such a workflow blocks for the same reason. Set `on-no-baseline: pass` for that gate, and take it out after the merge.

When a release with a receipt file exists, it is a second baseline, the anchor. So a slow decline over many merges still shows. You can name one with `anchor-baseline`. An anchor that you did not name is left out when it cannot be compared, for example because [the lock lost a case](#when-your-cases-change), and the summary says so.

#### Record `main` again

Sometimes the run of `main` is the problem, for example after an outage of your model provider. There are two ways to record that commit again. In both, the new run counts as started by hand.

1. Start a manual run first: Actions, this workflow, "Run workflow" on `main`. It counts when main's own run had got worse and the new one is fine. In every other case the check stays with main's own run, and nothing is lost.
2. If that does not help, open main's own run and choose "Re-run all jobs". GitHub then no longer lists the first attempt, so its baseline is gone. When the new attempt got worse than the automatic run before it, or cannot be compared, it is passed over. Pull requests are then compared with that older run until the next push or scheduled run on `main`.

Do neither when `main` got worse on purpose. Pull requests are already compared with the new level, and a re-run would take it away.

After a new run, run the check of the pull request again.

### Releases

Prereleases count for `release` only with `baseline-prereleases: true`. Two matching files on the chosen release is exit 2 `baseline_ambiguous`. With no baseline, the first release of a gate passes with a warning only when no release of any kind carries a receipt for this gate and no stored gate report for it passed. Otherwise it blocks under the default `on-no-baseline: first-only`.

Set the same `max-attempts`, `configs` and `setup` in every workflow that records a gate `name`.

With `require-immutable-baseline: auto` a mutable baseline release blocks when the repository has immutable releases on, and warns otherwise.

## What the ledger store keeps

The store keeps every attempt of your releases, so that a re-run cannot hide a bad one. It is an orphan branch, `tallylock-ledger` by default, in your repository. In a public repository it is public too. So by default (`ledger-store-content: auto`):

- In a public repository each attempt is stored redacted: its manifest, result, records and case results, without `stdout.log`, `stderr.log` or the export files. A file `attempts/<id>/redacted.json` lists what was left out.
- In a private repository each attempt is stored in full.

`ledger-store-content: full` stores in full anyway; `redacted` always redacts. GitHub masks secrets only in its own logs, not inside these files. The summary names the mode on every stored run.

The same rule covers the artifact that carries the plan from the check job to the store job, `tallylock-<name>-ledger`. Anyone who can read a public repository can download its artifacts until they expire. So when the content mode is redacted, the check uploads the plan only after `tallylock merge-ledger --redact` has removed the outputs, and the artifact is kept for 1 day in every mode. Set `ledger-store-content` to the same value on the check and on `store`: a redacted plan is never merged over a full one.

Everyone who can write to the repository can push to this branch, so the store does not protect a release from them. The rulesets below do more.

## Repository settings

The action runs without these. Each one closes a gap.

| Setting | What it closes |
|---|---|
| Ruleset on `main`: require the status check `check` | A pull request cannot be merged while its check is red |
| A `CODEOWNERS` file for `/.github/` and `/evals/`, and "Require review from Code Owners" in that ruleset | Nobody can loosen the check in their own pull request without a review |
| Immutable releases on | A baseline asset cannot be replaced or deleted after publication, and its tag cannot move |
| Tag ruleset on `v*`: restrict updates and deletions, block force pushes | A tag cannot be moved to a commit that was not checked |
| Branch ruleset on `tallylock-ledger`: block force pushes, restrict deletions | The store cannot be rewritten by force push; the history check catches rewrites by new commits |
| Environment `release` with a deployment tag rule `v*` | Release and publishing secrets exist only in the release job, after the check passed |
| Default `GITHUB_TOKEN` permissions read-only | Every job states its own permissions |

With the GitHub CLI and an admin token (`OWNER/REPO` is your repository):

```sh
gh api -X PUT repos/OWNER/REPO/immutable-releases
gh api -X PUT repos/OWNER/REPO/actions/permissions/workflow -f default_workflow_permissions=read
printf '%s' '{"name": "release tags", "target": "tag", "enforcement": "active",
  "conditions": {"ref_name": {"include": ["refs/tags/v*"], "exclude": []}},
  "rules": [{"type": "update"}, {"type": "deletion"}, {"type": "non_fast_forward"}]}' |
  gh api -X POST repos/OWNER/REPO/rulesets --input -
printf '%s' '{"name": "ledger store", "target": "branch", "enforcement": "active",
  "conditions": {"ref_name": {"include": ["refs/heads/tallylock-ledger"], "exclude": []}},
  "rules": [{"type": "deletion"}, {"type": "non_fast_forward"}]}' |
  gh api -X POST repos/OWNER/REPO/rulesets --input -
printf '%s' '{"deployment_branch_policy": {"protected_branches": false, "custom_branch_policies": true}}' |
  gh api -X PUT repos/OWNER/REPO/environments/release --input -
gh api -X POST repos/OWNER/REPO/environments/release/deployment-branch-policies -f name='v*' -f type=tag
```

## Inputs and outputs

All inputs are strings.

### Inputs of the check

| Input | Default | Meaning |
|---|---|---|
| `mode` | `gate` | `gate` or `record`. `record` records, exports, verifies and uploads; it never compares or blocks, except for an invalid receipt or an error. With `baseline: branch`, a push, a scheduled run or a manual run on a branch is always recorded |
| `name` | `release` | The gate's name, `[a-z0-9][a-z0-9-]{0,31}`. Names the artifacts, the release files and the comment, so one repository can run several gates |
| `lock` | (empty) | Path of the lock file. `mode: gate` needs it, or `score-direction` |
| `command` | (empty) | The eval command as a JSON array of 1 to 256 nonempty strings, for example `["deepeval","test","run","evals/test_arith.py"]`. Never run through a shell. `{seed}` becomes the attempt number. Never put secrets here: the command is in the plan and in every receipt |
| `import` | (empty) | `PROFILE:PATH[,PATH2]`, as `tallylock run --import` takes it |
| `repeat` | `5` | Runs per check, 1 to 50, and at least 3 in `mode: gate`. [More runs](#how-many-cases-and-runs) see a smaller drop |
| `configs` | (empty) | Newline-separated config files, each passed as `--config` |
| `setup` | (empty) | Path passed as `--setup` |
| `dataset` | (empty) | The test set file, passed as `--dataset`, so a changed test set shows. For plain scores, and for a file that holds your cases and their checks |
| `max-attempts` | `100` | Passed as `--max-attempts`: the most runs that one plan may record, also when you run a release again (part of the plan identity) |
| `baseline` | `release` | `release`, `branch`, `release:<tag>`, `file:<path>` or `none` |
| `baseline-prereleases` | `false` | Whether `baseline: release` may pick a prerelease |
| `on-no-baseline` | `first-only` | `block`, `first-only` or `pass` |
| `allow-unknown` | (empty) | Comma list of claim types allowed to be `unknown`: `pass_rate`, `cost`, `interventions` |
| `on-lock-change` | `block` | `block` or `accept`: what happens when the lock [lost a case or changed a rule](#when-your-cases-change) |
| `on-tolerance-widen` | `block` | `block` or `accept` |
| `max-failed-runs` | `0` | Most failed runs the plan may hold |
| `on-identical` | (empty) | `note`, `warn` or `block`: results identical to an earlier run's. Empty means `note`, or `warn` with `rule: exact` |
| `require-timestamp` | `auto` | `auto`, `true` or `false`: the plan's newest ledger head must carry a checked RFC 3161 token, and no token in the receipt file may be damaged. `auto` asks that of a release only. With `baseline: branch`, on a pull request and in a merge queue, a missing one is a note in the summary, unless `tsa` is `false` |
| `require-immutable-baseline` | `auto` | `auto`, `true` or `false` |
| `anchor-baseline` | (empty) | `release:<tag>` of a fixed anchor release. A second comparison against it must also pass |
| `rule` | `noise` | `noise` blocks what run-to-run noise does not explain. `exact` is v1's rule: any drop beyond the tolerance blocks |
| `on-unclear` | `warn` | `warn` or `block`: a claim that looks worse, but noise could explain it, or runs that disagree with each other |
| `min-detectable` | `0.10` | The share of your cases that may break outright without this check usually noticing. When more could, the check blocks with `too_few_runs` |
| `score-direction` | (empty) | `higher` or `lower`: compare the plain score of an eval without a lock, and which way is better |
| `score-tolerance` | `0` | How far the mean plain score may move the wrong way |
| `on-command-change` | `block` | `block` or `accept`: a plain score made by another command than the baseline's |
| `on-dataset-unknown` | `warn` | `warn` or `block`: a plain score whose plan does not record the test set |
| `on-earlier-blocked` | `warn` | `warn` or `block`: what earlier blocked plans since the baseline do |
| `ledger-store-content` | `auto` | `auto`, `redacted` or `full`. `auto` is `redacted` in a public repository and `full` otherwise |
| `tsa` | `true` | Request RFC 3161 timestamps; `false` asks no RFC 3161 service |
| `tsa-urls` | (empty) | Newline-separated `--tsa` URLs; empty uses TallyLock's defaults |
| `anchor` | `false` | `true` requests OpenTimestamps anchoring |
| `ledger-store` | `branch` | `branch` or `none`. Only checks of releases use the store: never a pull request, and never `baseline: branch` |
| `ledger-branch` | `tallylock-ledger` | The store branch |
| `allow-dirty` | `false` | Record even with changed tracked files; the gate then only warns |
| `tallylock-version` | (empty) | A version this action ships a requirements file for; empty uses the newest |
| `token` | `${{ github.token }}` | Used only to read releases, workflow runs, the repository's `private` flag and the store |

With `command` and `import` the check runs the command under `tallylock run --lock --import` (recommended: the command is in the plan). `import` alone records a file made by earlier steps (weaker: the command is not in the plan; `repeat`, `configs` and `setup` then do not apply). `command` alone is a plain score: `mode: gate` needs `score-direction` with it.

### Outputs of the check

| Output | Value |
|---|---|
| `verdict` | `pass`, `blocked`, `recorded` or `error` |
| `reasons` | Space-separated reason codes that block, in gate order (empty on pass) |
| `pass-rate` | `worse`, `unclear`, `not_worse`, `unknown`, `not_comparable`, `not_compared` or `disabled` |
| `cost` | The same states, for the cost per finished task |
| `interventions` | The same states, for the human intervention rate |
| `score` | The same states, for a plain score |
| `plan-id` | The candidate plan ID, 64 hex |
| `receipt` | Absolute path of the candidate receipt file on the runner |
| `receipt-sha256` | Its SHA-256 |
| `claim-set` | The candidate's claim set line, up to 1000 characters |
| `gate-report` | Absolute path of the gate report: `tallylock.release-gate.v2`, or `v1` with `rule: exact` |
| `baseline-tag` | The baseline release tag, or empty |
| `baseline-commit` | The commit the baseline was recorded at, or empty |
| `baseline-sha256` | The baseline file's SHA-256, or empty |
| `earlier-plans` | `N K`: plans of this gate since the baseline, and how many were blocked |

Artifacts: `tallylock-<name>` holds `tallylock-<name>-<plan8>.tallylock.json` and `tallylock-<name>-gate.json`. `tallylock-<name>-ledger` holds the candidate plan, when the store is used. A release gets the first two files under the same names.

Reason codes the action adds itself (the rest come from `tallylock gate`): `baseline_ambiguous`, `checkout_mismatch` and `shallow_clone` (exit 2); `candidate_dirty` before the eval runs, `ledger_store_rewritten`, `ledger_conflict`, `baseline_not_in_store`, `ledger_store_missing`, `branch_baseline_not_found`, `baseline_expired`, `baseline_refused` and `baseline_old_lock` (exit 3); `replay_prior_unavailable` (exit 5).

### Inputs of comment

| Input | Default | Meaning |
|---|---|---|
| `name` | `release` | The gate's name, as given to the check. One comment for each name |
| `check-result` | (empty) | Required: `${{ needs.check.result }}`, where `check` is the job that ran the check. Without it the comment could say that a failed check passed |
| `lock` | (empty) | Same value as the check, so that a pull request that changes the lock is named. Give this or `score-direction` |
| `dataset` | (empty) | Same value as the check, so that a pull request that changes the test set is named |
| `tallylock-version` | (empty) | As for the check |
| `baseline` | `release` | Same value as the check |
| `baseline-prereleases` | `false` | Same value as the check |
| `on-no-baseline` | `first-only` | Same value as the check |
| `allow-unknown` | (empty) | Same value as the check |
| `on-lock-change` | `block` | Same value as the check |
| `on-tolerance-widen` | `block` | Same value as the check |
| `max-failed-runs` | `0` | Same value as the check |
| `on-identical` | (empty) | Same value as the check |
| `require-timestamp` | `auto` | Same value as the check |
| `require-immutable-baseline` | `auto` | Same value as the check |
| `anchor-baseline` | (empty) | Same value as the check |
| `rule` | `noise` | Same value as the check |
| `on-unclear` | `warn` | Same value as the check |
| `min-detectable` | `0.10` | Same value as the check |
| `score-direction` | (empty) | Same value as the check |
| `score-tolerance` | `0` | Same value as the check |
| `on-command-change` | `block` | Same value as the check |
| `on-dataset-unknown` | `warn` | Same value as the check |
| `allow-dirty` | `false` | Same value as the check |
| `token` | `${{ github.token }}` | The job's own token, with `contents: read`, `actions: read` and `pull-requests: write` |

Outputs: `verdict` (`pass`, `blocked` or `error`), and `comment-url` (empty when nothing was posted). The job succeeds when it posted the comment, whatever the verdict. The check is the job to require.

### Inputs of store

| Input | Default | Meaning |
|---|---|---|
| `name` | `release` | The gate's name, as given to the check |
| `ledger-branch` | `tallylock-ledger` | The store branch |
| `ledger-store-content` | `auto` | `auto`, `redacted` or `full`, as for the check |
| `tallylock-version` | (empty) | As for the check |
| `token` | `${{ github.token }}` | Pushes to the store branch: the job needs `contents: write` |

Output: `tip`, the store commit after this run. Pass it to `attach` as `store-tip`.

### Inputs of attach

| Input | Default | Meaning |
|---|---|---|
| `name` | `release` | The gate's name, as given to the check |
| `store-tip` | (empty) | The store job's `tip` output, written into the gate report as `store_tip` |
| `tag` | (empty) | The release tag; empty uses the pushed tag |
| `title` | (empty) | The release title; empty uses the tag |
| `notes-file` | (empty) | A file with the release notes |
| `prerelease` | `false` | `true` marks the release as a prerelease |
| `publish` | `true` | `false` leaves the release as a draft |
| `tallylock-version` | (empty) | As for the check |
| `baseline` | `release` | Same value as the check |
| `baseline-prereleases` | `false` | Same value as the check |
| `on-no-baseline` | `first-only` | Same value as the check |
| `allow-unknown` | (empty) | Same value as the check |
| `on-lock-change` | `block` | Same value as the check |
| `on-tolerance-widen` | `block` | Same value as the check |
| `max-failed-runs` | `0` | Same value as the check |
| `on-identical` | (empty) | Same value as the check |
| `require-timestamp` | `auto` | Same value as the check |
| `require-immutable-baseline` | `auto` | Same value as the check |
| `anchor-baseline` | (empty) | Same value as the check |
| `rule` | `noise` | Same value as the check |
| `on-unclear` | `warn` | Same value as the check |
| `min-detectable` | `0.10` | Same value as the check |
| `score-direction` | (empty) | Same value as the check |
| `score-tolerance` | `0` | Same value as the check |
| `on-command-change` | `block` | Same value as the check |
| `on-dataset-unknown` | `warn` | Same value as the check |
| `allow-dirty` | `false` | Same value as the check |
| `sign` | `false` | `true` signs the receipt file with this job's workflow identity and attaches the signed label; needs a tag push and `id-token: write` (see [Signed labels](#signed-labels-sign-true)) |
| `sign-private-repository` | `false` | `true` allows `sign` in a private or internal repository |
| `token` | `${{ github.token }}` | Creates the release: the job needs `contents: write` |

Pass `attach` the same policy inputs as the check. It refuses a check report whose policy differs from its own, and it refuses `baseline: branch`.

Outputs: `release-url`, and `immutable` (`true` or `false`).

## Supply chain

Every `uses:` in the actions and in the examples is pinned to a full commit with the version in a comment. Each action release is an immutable GitHub release, so its tag cannot move. The moving tags `v1` and `v2` exist for convenience only; pin the commit.

TallyLock is installed only from `requirements/tallylock-<version>.txt`: TallyLock and every dependency pinned with `==` and SHA-256 hashes, wheels for CPython 3.11 to 3.14 on manylinux x86_64 and aarch64. With `sign: true`, `attach` installs from `requirements/sign/tallylock-<version>.txt` instead: TallyLock with its signing extra, pinned and hashed the same way. `requirements/lint.txt` pins zizmor for the action's own tests. `tools/gen_requirements.py` writes all three:

```sh
python tools/gen_requirements.py requirements 0.3.3 zizmor==1.33.1
```

It takes the hashes from PyPI, and checks them for every Python version and architecture.

TallyLock's files on PyPI carry attestations (PEP 740, trusted publishing from `TriplePassLabs/tallylock`). Check them with the [`pypi-attestations`](https://pypi.org/project/pypi-attestations/) tool, and compare the SHA-256 with the hash in the requirements file:

```sh
pypi-attestations verify pypi --repository https://github.com/TriplePassLabs/tallylock pypi:tallylock-0.3.3-py3-none-any.whl
```

The trust that remains is in the hashes recorded when an action release is made, and in the dependencies' own publishers.

## Security

The eval is code in the check job. It runs with the job's read-only token and the step's environment, and on GitHub-hosted runners it can run anything as the runner user, sudo included. The check removes the file command channels from its environment, undoes any write to them, and checks the interpreter and the TallyLock install after the eval. The records for that are in folders the eval can write too, so this raises the cost of an attack and does not stop it. The defence that holds is outside the job: `attach` and `comment` run in jobs of their own, which run no repository code and nothing from the artifacts, and decide again on the receipt file.

What remains:

- The receipt file is made by a job that ran the pull request's code. It is only as honest as that code. Every comment says so.
- A pull request that changes the lock, the test set, the baseline file or anything under `.github/` is named in the first line. A change of the eval's own code, or of a script that the workflow calls, is not. Read such changes in the review.
- Another workflow of your repository can write a comment that looks like this one. That needs a change under `.github/`, or a workflow that is already there and can be made to. The required check decides, not the comment.
- A pull request that rewrites the workflow can also rewrite or remove the comment job. Then nothing it shows can be trusted. Protect `.github/` with a code owner.
- Someone with write access can delete the comment. They can also run `main` again, or delete its runs and start new ones by hand, until one is weak. A run by hand that got worse is passed over for the nearest older automatic one, and a run by hand that is used is named in the first line. Two ways stay open. A weak run that is not clearly worse counts as fine. And when every older automatic run was deleted, has expired or was itself run again, the run by hand is used whatever it says of itself. Without any run the check blocks.
- For releases, people with write access are trusted. They can push to the store branch, push a tag, or publish a weak release that then becomes the anchor. The settings above make that harder.
- A check job taken over by its eval can choose not to record, or forge the plan that `store` merges. That is why `store` accepts only a ledger that verifies and only appends to it.

[DESIGN_V2.md](DESIGN_V2.md) has the threat table.

## What a passed check shows

A passed check means that under the locked cases and rules, the recorded runs of this commit were not worse than the baseline's by more than run-to-run noise. It never means verified, certified, safe or good.

It does not show that the eval ran honestly or ran the model named; that the tool's scores, costs or human records are true; that no runs happened outside TallyLock; that the lock was not chosen after private runs; or that the baseline was a fair one.

With nothing changed, independent runs and equally many on both sides, one comparison calls something worse at most 5% of the time. A changed `repeat` makes the sides unequal until `main` has run with it too. When whole runs go bad together, it can be more than 5%. An anchor is a second comparison, with its own 5%. [Methods](https://github.com/TriplePassLabs/tallylock/blob/main/docs/METHODS.md) has the numbers.

## Limits

- Runs outside TallyLock, files never imported and private runs before a push stay invisible.
- Without the store, re-runs start from a fresh ledger. The summary says when a run was not stored.
- A redacted store cannot be re-imported and cannot rebuild a receipt with outputs.
- Drift smaller than noise adds up over many merges. The anchor bounds it against one release only.
- The store grows with every release, and later releases take a little longer to check. In a test a check took 4 seconds with 3 stored plans, and 12 with 123.
- The attached receipt holds the runs stored up to that check. Later re-runs at the same commit are in the store only.
- The comment can differ from the check when `main` recorded a new baseline between the two jobs. It names the run it used.
- With a matrix, `needs.check.result` covers every check of it. When one fails, each comment says that the check job did not pass. Give each gate its own job when that matters.
- A baseline must hold at most 16 MiB in one receipt file, and an artifact 40 MiB.
- A repository can post a limited number of comments an hour. The comment job tries three times and then fails, with its text in the job summary.
- Cost blocks as `unknown` whenever the baseline has any case with unknown cost, until the data is fixed or `allow-unknown: cost` is set.
- The check installs TallyLock from PyPI, in three tries. When PyPI is down, the check fails.
- Linux runners only. Self-hosted runners on public repositories are not recommended.
- GitHub Enterprise Server is not supported.

## Tests

They run on every push. [TESTING.md](TESTING.md) lists them, and which ones ran live on [the demo repository](https://github.com/TriplePassLabs/tallylock-action-demo).

## License

Apache-2.0. See [LICENSE](LICENSE).
