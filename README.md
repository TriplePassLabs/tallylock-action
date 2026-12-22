# TallyLock check for pull requests and releases

This GitHub Action runs your eval a few times on every pull request, compares it with your main branch, and posts one comment: better, worse, no clear change, or not enough runs. When something broke, the comment names the cases. Noise from run to run does not block a pull request. A drop that noise does not explain does. The same check can hold back a release.

It is built on [TallyLock](https://github.com/TriplePassLabs/tallylock). Every run is recorded, and every answer comes with a receipt file that anyone can check again.

## Check every pull request

1. Make your eval write `results.jsonl`, one line for each case: `{"case": "arith-1", "pass": true}`. If you use DeepEval, Inspect AI, promptfoo, Phoenix, LangSmith, Braintrust or OpenTelemetry, TallyLock reads their files too: see [Import results](https://github.com/TriplePassLabs/tallylock/blob/main/docs/IMPORTS.md).
2. Lock the list of cases, once, and commit the lock:

   ```sh
   pip install tallylock
   python evals/run_eval.py
   tallylock lock new --profile cases-jsonl-v1 --cases-from results.jsonl --name "my cases" --out evals/lock.json
   git add evals/lock.json && git commit -m "Lock the eval cases"
   ```

3. Save this as `.github/workflows/tallylock.yml`, change the lines that install and run your eval, and merge it into `main`. The push to `main` records the first baseline. When that run is done, every pull request gets an answer.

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
      - uses: TriplePassLabs/tallylock-action@2222222222222222222222222222222222222222 # v2.0.0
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
      - uses: TriplePassLabs/tallylock-action/comment@2222222222222222222222222222222222222222 # v2.0.0
        with:
          lock: evals/lock.json
          baseline: branch
          check-result: ${{ needs.check.result }}
```

4. Make the job `check` a required status check for `main`, in the repository's rules. Without that, a red check does not stop a merge.

No job here can write to your repository. The monthly run on `main` is there because GitHub deletes artifacts after 90 days, and the last run on `main` is the baseline. In a public repository GitHub turns a schedule off after 60 days without activity. If a check then says that there is no baseline, open Actions, choose this workflow and press "Run workflow" on `main`.

If your eval calls a model, give the key to the check step only:

```yaml
        env:
          OPENAI_API_KEY: ${{ secrets.OPENAI_API_KEY }}
```

How many cases and runs? The check runs your eval 5 times on each commit (`repeat`). It must be able to see a loss of 10% of your cases (`min-detectable`), or it says "not enough runs" and blocks. More runs always help. When no case is flaky, the default 5 runs are enough for a set of any size, and 3 runs need at least 11 cases. Flaky cases need more runs: a set of up to 10 cases with flaky ones can need 7. When your results have costs, stay with 5 runs or more: with 3 runs the cost can often not be judged, and that blocks.

### An eval that prints one number

No cases, only a score? Let your eval print it on a line of its own. In Python: `print(f"tallylock: score={passed / total}")`. Leave out the lock, and say which way is better. In the check:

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

### What the comment says

| First line | What it means | Check |
|---|---|---|
| worse | A drop that noise does not explain. The broken cases are listed | blocks |
| worse than the anchor | No worse than `main`, but worse than the last release: small steps have added up | blocks |
| no clear change | No drop beyond noise. If the numbers went down a little, the comment says so | passes |
| better | A rise that noise does not explain, and nothing got worse | passes |
| better or no clear change "overall, but 3 cases broke" | The average did not fall, but these cases passed in every run on `main` and fail in every run now | passes |
| a real drop, inside your tolerance | Noise does not explain it, and your lock's tolerance allows it | passes |
| the runs disagree with each other | The numbers fell, but one run does not look like the next. Run it again | passes, unless `on-unclear: block` |
| the baseline runs disagree with each other | A few very bad runs of `main` pull its average down. Without them, this pull request would be worse. The comment names them. Look at them, or [record `main` again](#record-main-again). The last release can have such runs too: "the anchor runs" | passes, unless `on-unclear: block` |
| not enough runs | The check could not have seen a real loss. It does not say that something got worse | blocks |
| the cost is not known | Some tasks have no recorded cost, or no run finished a task | blocks |
| not compared | There was nothing to compare with, and the comment says why | blocks, except for a first adoption and with `on-lock-change: accept` |
| no answer | The check left no receipt file. See its log | failed |

The first line also says what limits the answer:

- "this pull request changes the check itself": it changes the lock, the test set, the baseline file or anything under `.github/`. Review that change first. This stands in place of "better" and "no clear change", and next to every other answer. The comment also lists every option that is not the default.
- "against a baseline that had itself got worse at" a commit: the run on `main` was itself worse than the one before it, so "no clear change" means as bad as that.
- "against a baseline that could not be compared itself at" a commit: there was no older baseline left to compare that run with, or the comparison gave no clear answer.
- "against a baseline started by hand": the baseline is from a manual run of `main`, or from a run of `main` that somebody ran again. A person can repeat those until the numbers suit them.
- "baseline 3 commits older than the base": the newer commits on `main` have no recorded baseline.
- "but the check job did not pass": this comparison is fine, and the check failed for another reason. See its log.
- "blocked here, but the check job passed": the comment makes the comparison again in a clean job, and the two do not agree. Find out why before you merge.

There is one comment for each gate `name`, updated in place. It answers only for the commit it names. It says which run of `main` recorded the baseline, and whether a push, the schedule or a person started that run. Every earlier check of the same commit stays in it as a line, and one line counts the answers for earlier commits, so neither a re-run nor a new commit hides a red one. If somebody else edits the comment, it says so from then on.

The comment is there to read. The required check decides. That `github-actions[bot]` wrote a comment proves only that some workflow of your repository wrote it.

### When your cases change

To add cases, put them into your eval and write a new lock in the same pull request. TallyLock never writes over a lock, so delete the old one first, and give the same options as the last time:

```sh
rm evals/lock.json
python evals/run_eval.py
tallylock lock new --profile cases-jsonl-v1 --cases-from results.jsonl --name "my cases" --out evals/lock.json
```

The check compares all the old cases, and the comment says how many are new and how often they passed. Its first line says "this pull request changes the check itself", because the lock is a part of the check. From the next run of `main` on, every case counts. If you forget the new lock, the old cases are compared too, and a warning says how many cases are not in it.

To take out or rename a case, or to change a rule of the lock such as the pass rule, a person has to decide, because that can hide a drop. Nothing is compared then, and the check blocks. The first line says "not compared, and this pull request changes the check itself", and the comment says what changed, for example "1 case is gone". Make this change in a pull request of its own, so that it hides nothing else. There are two ways to merge it:

- Set `on-lock-change: accept` in `check` and in `comment`. The check then passes with a warning. Take the option out again after the merge.
- Or a person who may bypass the rule merges it.

The next run of `main` records the first baseline with the new lock. Until it is done, a pull request that changes neither the lock nor the workflow file blocks with `baseline_old_lock`, also with `accept`. Run those checks again after it. The last release still has the old lock, so it is not used as the anchor, and your next release needs `on-lock-change: accept` in its `check` and `attach`.

A case is known by its name only. When you change what a case asks or expects, the check compares the new version with the old one. If it fails now, the comment lists it as broken.

An eval that prints one number has no lock. A changed `dataset` blocks with `setup_changed`, and no option accepts it, so a person who may bypass the rule has to merge it.

### Required checks

GitHub counts a skipped job as a success. So do not put an `if:` or a `paths:` filter on the check, and keep `!cancelled()` on the comment job. The workflow also runs on `edited`, because a pull request can change its base branch and the check must then answer again. GitHub sends the same event for a new title, and the check runs then too. Skipping it there would turn a red check green.

### Forks

A pull request from a fork gets a read-only token and no secrets. The check still runs when the eval needs no key. The comment job writes its text to the job summary instead, and succeeds. Never use `pull_request_target`: the action refuses it. Repository variables do not reach forks either, so write inputs such as `name` as plain text in the workflow.

A fork can change the workflow file in its own pull request, and then the check runs as the fork wrote it. Turn on [approval for workflow runs from outside contributors](https://docs.github.com/en/actions/how-tos/manage-workflow-runs/approve-runs-from-forks), and read changes to `.github/workflows` before you approve.

### Dependabot

Dependabot's runs get no Actions secrets, so an eval that needs a key cannot run there. Add the key as a Dependabot secret, or put this step before the check. It stops the job with a clear message, and a person decides:

```yaml
      - name: Dependabot has no key for the eval
        if: ${{ github.event.pull_request.user.login == 'dependabot[bot]' }}
        run: |
          echo "::error title=The eval did not run::Dependabot gets no Actions secrets. Push this branch yourself to run it."
          exit 1
```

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
        uses: TriplePassLabs/tallylock-action@2222222222222222222222222222222222222222 # v2.0.0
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
        uses: TriplePassLabs/tallylock-action/store@2222222222222222222222222222222222222222 # v2.0.0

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
        uses: TriplePassLabs/tallylock-action/attach@2222222222222222222222222222222222222222 # v2.0.0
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

## What changed from v1

The moving `v1` tag stays on v1.2.0. Nothing changes until you change the pin.

- The noise rule decides. v1 blocked any drop. v2 blocks a drop that noise does not explain, and blocks when there are too few runs to tell. `rule: exact` brings back v1's rule and its report format.
- `repeat` is 5 by default, not 1, and at least 3 in `mode: gate`. If the last release has fewer than 3 runs, the first v2 release blocks with `too_few_runs`. Set `rule: exact` for that one release.
- Results identical to an earlier run's are a note, not a warning, unless you set `on-identical`.
- TallyLock 0.3.0 or later only. The 0.2 versions do not know the noise rule. If you need one, stay on v1.
- New: the `comment` action, `baseline: branch`, plain scores (`score-direction`), merge queues, and the options `rule`, `on-unclear`, `min-detectable`, `score-tolerance`, `on-command-change`, `on-dataset-unknown` and `dataset`.
- `require-timestamp` is `auto` by default. A release still needs a timestamp. A pull request no longer blocks when the timestamp services do not answer.
- Fixed: when a timestamp was missing, v1 asked TallyLock's own two services again, even if `tsa-urls` named others. It also waited for every service, although one timestamp is enough.
- A check of a pull request no longer reads the ledger store. The store is for releases.
- `baseline` is `release` by default. It means the same as v1's `release:previous`, which still works.
- On a pull request, a `file:` baseline is read at the commit the pull request starts from. v1 read the pull request's own copy. This needs `fetch-depth: 0`.
- `store` refuses a plan that another run, event or commit made. The history check refuses merge commits on the store branch, and gate reports with a name that `store` never writes.
- Every command has a time limit: 2 minutes for a call to GitHub, 5 for git, 15 for anything else. The eval has none, so set `timeout-minutes` on the check job.
- The gate report has the format `tallylock.release-gate.v2`. The outputs `score` and `baseline-commit` are new, and a claim can be `unclear`.
- The history check reads git's own differences, and stored plans of other commits are not checked again on every run. In v1 each stored plan added about half a second to every check.

## Signed labels (`sign: true`)

`attach` can sign the receipt file with the release job's own workflow identity and attach the signed label as a third asset, `tallylock-<name>-<plan8>.tallylock.label.sigstore.json`. A signed label is a Sigstore bundle: a keyless signature over the receipt file's exact bytes, with the statement "tested by the builder", recorded in Sigstore's public transparency log. See [Sign a receipt](https://github.com/TriplePassLabs/tallylock#sign-a-receipt).

The release job of the example becomes:

```yaml
  release:
    needs: [check, store]
    if: ${{ needs.check.outputs.verdict == 'pass' }}
    runs-on: ubuntu-24.04
    timeout-minutes: 10
    environment: release
    permissions:
      contents: write
      id-token: write
    steps:
      - name: Create the release with the receipt and a signed label attached
        uses: TriplePassLabs/tallylock-action/attach@2222222222222222222222222222222222222222 # v2.0.0
        with:
          store-tip: ${{ needs.store.outputs.tip }}
          sign: 'true'
```

What `sign: 'true'` does, after the re-gate passed and before the draft exists:

1. It runs only on a tag push of the tag being released (`sign_needs_tag_push`, exit 2 otherwise).
2. In a private or internal repository it stops with exit 2 (`sign_private_repository`) unless `sign-private-repository: 'true'`: signing writes the repository's name, the workflow path, the tag and the commit to a public log, where they stay forever.
3. It installs TallyLock with the signing extra from `requirements/sign/tallylock-<version>.txt`, hash-pinned like the base install. A version with no signing file is exit 2 (`sign_not_shipped`).
4. It peels the tag through the GitHub API, up to four tag objects deep, and requires the commit to be the candidate plan's commit (exit 3 otherwise).
5. It runs `tallylock label sign` with the job's OIDC token and the tag statement, then the reader's own check, `tallylock label verify ... --github OWNER/REPO --repository-id N --allow-declared-tag --tuf`. Both must pass, with the commit binding `matched` or `tag_declared`, or the job stops with exit 5. It allows a declared tag because step 4 has just peeled the tag through the GitHub API itself. If the API cannot be read the job stops with exit 5; if the tag peels to another commit, or to something that is not a commit, it stops with exit 3.
6. It uploads the receipt file, the gate report and the label, never with `--clobber`, and runs `gh release verify-asset` on all three when the release is immutable.

Any signing failure (Sigstore unreachable, no token, a failed check) fails the release job before the draft is created. Nothing is published, and a re-run of the release job retries. The release is never published without its label: an immutable release cannot take one afterwards. Without `permissions: id-token: write` the job stops with `no_identity_token`.

Only the release job needs `id-token: write`. The check job, which runs your eval, must never have it; the action also removes the token request variables from the eval's environment. The gate never reads a label, and the baseline finder never takes a label for a receipt.

The certificate names `https://github.com/OWNER/REPO/.github/workflows/<file>@refs/tags/<tag>` under the issuer `https://token.actions.githubusercontent.com`. A reader checks the label with:

```sh
pipx install 'tallylock[sign]'
tallylock label verify tallylock-release-3f2a9c1d.tallylock.json tallylock-release-3f2a9c1d.tallylock.label.sigstore.json --github OWNER/REPO
```

The job summary prints this command with the real names, the signer, the Rekor log entry and the commit binding. When the binding is `tag_declared` it adds `--allow-declared-tag`, which a reader needs for such a label because only the signer states where the tag points. If the TallyLock version the action installs has an older Sigstore trust root than the one used to sign, the summary also says which TallyLock version, or `--tuf`, a reader needs.

A team that signs from a reusable workflow in another repository signs as that workflow; `--github` refuses it, and readers use `--identity` with that workflow's exact identity.

### Checking a label with GitHub's tools

The label has the same format as a GitHub artifact attestation: a Sigstore bundle with an in-toto statement over the receipt file's digest. `gh` checks it directly:

```sh
gh attestation verify tallylock-release-3f2a9c1d.tallylock.json --bundle tallylock-release-3f2a9c1d.tallylock.label.sigstore.json \
  --repo OWNER/REPO --predicate-type https://triplepasslabs.com/tallylock/label/v1
```

`attach` does not store the label in GitHub's attestation store. A public repository can add it by hand, so that `gh attestation verify` finds it without `--bundle`, with the REST endpoint that `actions/attest` uses, from a job with `permissions: attestations: write`:

```sh
jq -n --slurpfile bundle LABEL '{bundle: $bundle[0]}' | gh api -X POST repos/OWNER/REPO/attestations --input -
```

In a private repository, GitHub's own attestations are signed by GitHub's Sigstore instance, which has no public log and a different trust root; a label from `attach` is always signed on Sigstore's public instance.

## How it works

### The check

Each step is one composite step. Inputs reach the scripts only through `env:`, never written into a script.

1. Preconditions: a Linux runner, not `pull_request_target`, Python 3.11 to 3.14 (add `actions/setup-python` first), and every input checked. This step records the absolute paths of `python3`, `git` and `gh`, the SHA-256 of the interpreter and the `PATH`. Every later step runs that interpreter only after checking its SHA-256, and makes no new `PATH` lookup.
2. The commit under test is `GITHUB_SHA`. `HEAD` must equal it, or exit 2 `checkout_mismatch`. A baseline from a release or a branch needs the full history, or exit 2 `shallow_clone`. On a pull request it must be GitHub's test merge of the head commit.
3. Tracked files must be unchanged, or exit 3 `candidate_dirty` before anything runs.
4. TallyLock is installed in a virtual environment with `pip install --require-hashes --only-binary :all: --no-deps` from this repository's requirements file, three tries.
5. The baseline is found (see [Baselines](#baselines)).
6. For a release, the ledger store branch is fetched and its history is checked: under `.tallylock/plans/` each commit may add files and append lines to a ledger, nothing else, or `ledger_store_rewritten`. For a release baseline, the store commit recorded with it must still be in the history, and its plan must be in the store. The stored plans are put into the working tree. TallyLock checks and merges those of this commit; the others are copied as they are. Pull requests, merge queues and `baseline: branch` skip this step.
7. The eval runs under `tallylock run`. Its output is printed between `::stop-commands::` markers with a random token, so nothing it prints becomes a workflow command. Its environment has no `GITHUB_ENV`, `GITHUB_PATH`, `GITHUB_OUTPUT`, `GITHUB_STEP_SUMMARY`, `GITHUB_STATE` or Actions runtime token. If it changed one of the runner's command files, the file is put back and the check stops with an error.
8. Where a timestamp is required and no service gave one, the same services are asked again up to three times. One timestamp is enough.
9. The receipt file is exported, never with outputs, and verified.
10. `tallylock gate` decides. When the action itself blocks (for example `branch_baseline_not_found`), it writes that into the gate report too, so no stored report says `pass` for a check that blocked.
11. One error annotation for each block reason, from a fixed table of sentences, never from a file. The summary goes to the job summary.
12. The receipt file and the gate report are uploaded as the artifact `tallylock-<name>`. For the store, the plan is uploaded as `tallylock-<name>-ledger`, kept for 1 day.
13. The step exits with the gate's code: 0 pass or recorded, 3 blocked, 2 or 5 on errors.

With `baseline: branch`, a push to a branch, a scheduled run and a manual run are recorded and never blocked. Each is still compared with the baseline before it, and that answer goes into its gate report. This is how a later pull request can say that its baseline had itself got worse.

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
- When a commit has only runs by hand, and the best of them got worse or could not be compared itself, it is passed over. The check then uses the nearest older automatic run. The comment says which run was passed over and why. The next push or scheduled run on `main` gives a new baseline. If the check stops every merge until then, wait for the scheduled run, push to `main` directly, or take the check off the required ones for one merge. Only when there is no older automatic run does the check use the one by hand, and the first line says so.
- The artifact must hold exactly one receipt file and one gate report, both made by that run at that commit. If no run of the commit has such an artifact, the check blocks with `baseline_refused`.
- GitHub deletes artifacts after 90 days, or sooner if your settings say so. The monthly schedule makes a new one in time. With no baseline left, the check blocks with `branch_baseline_not_found`, or with `baseline_expired` when GitHub still says so. Run the workflow on the base branch, then run the check again.
- The first pull request that brings the workflow has nothing to compare with. It passes with a warning. That is so only while the base branch does not have the workflow file, or has it with `release`, `release:<tag>`, `file:<path>` or `none` written out as every `baseline`, and while no branch has a baseline. An expression counts as a branch baseline, and so does the use of a reusable workflow or of an action from your own repository (`uses: ./...`), because the file does not show what they do. Otherwise a missing baseline would give a green check.
- A pull request that adds a gate to such a workflow blocks for the same reason. Set `on-no-baseline: pass` for that gate, and take it out after the merge.

When a release with a receipt file exists, it is a second baseline, the anchor. So a slow decline over many merges still shows. You can name one with `anchor-baseline`. An anchor that you did not name is left out when it cannot be compared, for example because [the lock lost a case](#when-your-cases-change), and the summary says so.

#### Record `main` again

Sometimes the run of `main` is the problem, for example after an outage of your model provider. There are two ways to record that commit again. In both, the new run counts as started by hand.

1. Start a manual run first: Actions, this workflow, "Run workflow" on `main`. It counts when main's own run had got worse and the new one is fine. In every other case the check stays with main's own run, and nothing is lost.
2. If that does not help, open main's own run and choose "Re-run all jobs". Think before that click: GitHub then no longer lists the first attempt, so its baseline is gone. When the new attempt got worse than the automatic run before it, or cannot be compared, it is passed over. Pull requests are then compared with that older run until the next push or scheduled run on `main`.

Do neither when `main` got worse on purpose. Pull requests are already compared with the new level, and a re-run would take it away.

After a new run, run the check of the pull request again. The first line then says "against a baseline started by hand", and the comment names the run, for example "attempt 2, started by hand". That is expected.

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

The store grows with every release. Its size is the size of the case results of every run, without outputs in a public repository.

Everyone who can write to the repository can push to this branch, and can also push tags and publish releases by hand. So the store does not protect a release from them. The rulesets below do more.

## Repository settings

The action runs without these. Each one closes a gap.

| Setting | What it closes |
|---|---|
| Ruleset on `main`: require the status check `check` | A pull request cannot be merged while its check is red |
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
| `repeat` | `5` | Runs per check, 1 to 20, and at least 3 in `mode: gate` |
| `configs` | (empty) | Newline-separated config files, each passed as `--config` |
| `setup` | (empty) | Path passed as `--setup` |
| `dataset` | (empty) | The test set file, passed as `--dataset`, so a changed test set shows. For plain scores |
| `max-attempts` | `100` | Passed as `--max-attempts` (part of the plan identity) |
| `baseline` | `release` | `release`, `branch`, `release:<tag>`, `file:<path>` or `none` |
| `baseline-prereleases` | `false` | Whether `baseline: release` may pick a prerelease |
| `on-no-baseline` | `first-only` | `block`, `first-only` or `pass` |
| `allow-unknown` | (empty) | Comma list of claim types allowed to be `unknown`: `pass_rate`, `cost`, `interventions` |
| `on-lock-change` | `block` | `block` or `accept`: what happens when the lock [lost a case or changed a rule](#when-your-cases-change) |
| `on-tolerance-widen` | `block` | `block` or `accept` |
| `max-failed-runs` | `0` | Most failed runs the plan may hold |
| `on-identical` | (empty) | `note`, `warn` or `block`: results identical to an earlier run's. Empty means `note`, or `warn` with `rule: exact` |
| `require-timestamp` | `auto` | `auto`, `true` or `false`: the plan's newest ledger head must carry a checked RFC 3161 token, and no token in the receipt file may be damaged. `auto` asks that of a release only. With `baseline: branch`, on a pull request and in a merge queue, a missing one is a note in the summary |
| `require-immutable-baseline` | `auto` | `auto`, `true` or `false` |
| `anchor-baseline` | (empty) | `release:<tag>` of a fixed anchor release. A second comparison against it must also pass |
| `rule` | `noise` | `noise` blocks what run-to-run noise does not explain. `exact` is v1's rule: any drop beyond the tolerance blocks |
| `on-unclear` | `warn` | `warn` or `block`: a claim that looks worse, but noise could explain it, or runs that disagree with each other |
| `min-detectable` | `0.10` | The largest loss you are willing to miss, as a share. A check that could not see that much blocks with `too_few_runs` |
| `score-direction` | (empty) | `higher` or `lower`: compare the plain score of an eval without a lock, and which way is better |
| `score-tolerance` | `0` | How far the mean plain score may move the wrong way |
| `on-command-change` | `block` | `block` or `accept`: a plain score made by another command than the baseline's |
| `on-dataset-unknown` | `warn` | `warn` or `block`: a plain score whose plan does not record the test set |
| `on-earlier-blocked` | `warn` | `warn` or `block`: what earlier blocked plans since the baseline do |
| `ledger-store-content` | `auto` | `auto`, `redacted` or `full`. `auto` is `redacted` in a public repository and `full` otherwise |
| `tsa` | `true` | Request RFC 3161 timestamps; `false` passes `--no-tsa` |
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

Pass `attach` the same policy inputs as the check (none, with the defaults). It refuses a check report whose policy differs from its own, and it refuses `baseline: branch`.

Outputs: `release-url`, and `immutable` (`true` or `false`).

## Supply chain

Every `uses:` in the actions and in the examples is pinned to a full commit with the version in a comment. Each action release is an immutable GitHub release, so its tag cannot move. The moving tags `v1` and `v2` exist for convenience only; pin the commit.

TallyLock is installed only from `requirements/tallylock-<version>.txt`: TallyLock and every dependency pinned with `==` and SHA-256 hashes, wheels for CPython 3.11 to 3.14 on manylinux x86_64 and aarch64, installed with `--require-hashes --only-binary :all: --no-deps`. With `sign: true`, `attach` installs from `requirements/sign/tallylock-<version>.txt` instead: TallyLock with its signing extra, pinned and hashed the same way. `requirements/lint.txt` pins zizmor for the action's own tests. `tools/gen_requirements.py` writes all three:

```sh
python tools/gen_requirements.py requirements 0.3.0 zizmor==1.33.1
```

It resolves the dependencies with `uv` for each Python version and architecture, takes the hashes from PyPI, and then checks that every target downloads with `--require-hashes` for the glibc of ubuntu-22.04 and ubuntu-24.04. A branch may ship a beta of TallyLock for a test. The checks refuse one on a release tag.

TallyLock's files on PyPI carry attestations (PEP 740, trusted publishing from `TriplePassLabs/tallylock`). Check them with the [`pypi-attestations`](https://pypi.org/project/pypi-attestations/) tool, and compare the SHA-256 with the hash in the requirements file:

```sh
pypi-attestations verify pypi --repository https://github.com/TriplePassLabs/tallylock pypi:tallylock-0.3.0-py3-none-any.whl
```

The trust that remains is in the hashes recorded when an action release is made, and in the dependencies' own publishers.

## Security

The eval is code in the check job. It runs with the job's read-only token and the step's environment, and on GitHub-hosted runners it can run anything as the runner user, sudo included. The check removes the file command channels from its environment, undoes any write to them, and checks the interpreter and the TallyLock install after the eval. The records for that are in folders the eval can write too, so this raises the cost of an attack and does not stop it. The defence that holds is outside the job: `attach` and `comment` run in jobs of their own, which run no repository code and nothing from the artifacts, and decide again on the receipt file.

What remains:

- The receipt file is made by a job that ran the pull request's code. It is only as honest as that code. Every comment says so.
- A pull request that changes the lock, the test set, the baseline file or anything under `.github/` is named in the first line. A change of the eval's own code, or of a script that the workflow calls, is not. Read such changes in the review.
- Another workflow of your repository can write a comment that looks like this one. That needs a change under `.github/`, or a workflow that is already there and can be made to. The required check decides, not the comment.
- A pull request that rewrites the workflow can also rewrite or remove the comment job. Then nothing it shows can be trusted. Protect `.github/` with a code owner, and read such changes in the review.
- Someone with write access can delete the comment. They can also run `main` again, or delete its runs and start new ones by hand, until one is weak. A run by hand that got worse is passed over for the nearest older automatic one, and a run by hand that is used is named in the first line. Two ways stay open. A weak run that is not clearly worse counts as fine. And when every older automatic run was deleted, has expired or was itself run again, the run by hand is used whatever it says of itself. Without any run the check blocks.
- For releases, people with write access are trusted. They can push to the store branch, push a tag, or publish a weak release that then becomes the anchor. The settings above make that harder.
- A check job taken over by its eval can choose not to record, or forge the plan that `store` merges. That is why `store` accepts only a ledger that verifies and only appends to it.

[DESIGN_V2.md](DESIGN_V2.md) has the threat table.

## What a passed check shows

A passed check means that under the locked cases and rules, the recorded runs of this commit were not worse than the baseline's by more than run-to-run noise. It never means verified, certified, safe or good. The job summary says this for every check.

It does not show that the eval ran honestly or ran the model named; that the tool's scores, costs or human records are true; that no runs happened outside TallyLock; that the lock was not chosen after private runs; or that the baseline was a fair one.

With nothing changed and independent runs, one comparison calls something worse at most 5% of the time. When whole runs go bad together, it can be more. An anchor is a second comparison, with its own 5%. [Methods](https://github.com/TriplePassLabs/tallylock/blob/main/docs/METHODS.md) has the tests and the simulations.

## Limits

- Runs outside TallyLock, files never imported and private runs before a push stay invisible.
- Without the store, re-runs start from a fresh ledger. The summary says when a run was not stored.
- A redacted store cannot be re-imported and cannot rebuild a receipt with outputs.
- Drift smaller than noise adds up over many merges. The anchor bounds it against one release only.
- Every release adds a plan to the store, and every plan makes later releases a little slower to check. In a test with 30 cases, a check took 4 seconds with 3 stored plans and 12 seconds with 123.
- The attached receipt holds the runs stored up to that check. Later re-runs at the same commit are in the store only.
- The comment can differ from the check when `main` recorded a new baseline between the two jobs. It names the run it used.
- With a matrix, `needs.check.result` covers every check of the matrix. When one of them fails, each comment says that the check job did not pass. Give each gate its own job when that matters.
- A baseline must hold at most 16 MiB in one receipt file, and an artifact 40 MiB.
- A repository can post a limited number of comments an hour. The comment job tries three times and then fails, with its text in the job summary.
- Cost blocks as `unknown` whenever the baseline has any case with unknown cost, until the data is fixed or `allow-unknown: cost` is set.
- Linux runners only. Self-hosted runners on public repositories are not recommended.
- GitHub Enterprise Server is not supported.

## Tests

`.github/workflows/test.yml` runs the action's own tests on every push. [TESTING.md](TESTING.md) lists every test, and which ones ran live on the demo repository [`TriplePassLabs/tallylock-action-demo`](https://github.com/TriplePassLabs/tallylock-action-demo).

## License

Apache-2.0. See [LICENSE](LICENSE).
