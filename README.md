# TallyLock check for pull requests and releases

This GitHub Action runs your eval a few times on every pull request, compares it with your main branch, and posts one comment: better, worse, no clear change, or not enough runs. When something broke, the comment names the cases. Noise from run to run does not block a pull request. A drop that noise does not explain does. The same check can hold back a release.

**DeepEval, Inspect AI or promptfoo?** [EVAL_TOOLS.md](EVAL_TOOLS.md) has a whole workflow file for each, ready to copy.

See it on two real pull requests: [one breaks three cases](https://github.com/TriplePassLabs/tallylock-action-demo/pull/41), and [one breaks none](https://github.com/TriplePassLabs/tallylock-action-demo/pull/42). The comment on the first one begins like this:

> **TallyLock: worse, so this check is red**
>
> The pass rate fell from 96.7% to 85.0%. That is more than noise: with nothing changed, a drop this large shows up at most 2 times in 10,000.
>
> Broken cases (3). They passed all 5 runs before and none of the 5 runs now:
>
> - `date-launch`
> - `date-outage`
> - `date-renewal`

What it costs, and what leaves the runner:

- **Your model bill.** The eval runs 5 times for each push to a pull request and each push to `main`, each time somebody edits a pull request's title or text, and once a month. [Fewer runs](docs/CASES.md#how-many-cases-and-runs) are possible.
- **No fee, no account.** The action is free. In a private repository, GitHub counts the minutes that the runs take.
- **A hash, never your data.** Two public timestamp services get one hash per check. The names and results of your cases are in your repository's artifacts, for everybody who can read the repository.

It is built on [TallyLock](https://github.com/TriplePassLabs/tallylock). Every run is recorded, and every answer comes with a receipt file that anyone can check again.

## Check every pull request

1. Make your eval write `results.jsonl`, one line for each case: `{"case": "arith-1", "pass": true}`. It may end with any exit code when cases fail, because only the file counts. A run that writes no file counts as failed. When a case got no answer, write `{"case": "arith-2", "error": "timed out"}`. It counts as failed, and the comment says so. TallyLock also reads [the files of more tools](EVAL_TOOLS.md#other-tools), and it can compare [one single number](docs/CASES.md#an-eval-that-prints-one-number).

2. Lock the list of cases, once, and commit the lock. The `.gitignore` line keeps the results and TallyLock's own files out of your commits. In CI, the record lives in the receipt file of each run:

   ```sh
   pip install tallylock
   python evals/run_eval.py
   tallylock lock new --profile cases-jsonl-v1 --cases-from results.jsonl --name "my cases" --out evals/lock.json
   printf '%s\n' '' results.jsonl .tallylock/ /before.json /after.json /comment.md >> .gitignore
   git add evals .gitignore && git commit -m "Lock the eval cases"
   ```

   You can [see an answer on your computer](docs/PREVIEW.md) before you push anything.

3. Save this as `.github/workflows/tallylock.yml`, and change the lines that install and run your eval. `command` is what you type to start it, each word in its own quotes. It can be any program, such as `'["node", "evals/run.js"]'`. Keep `setup-python` then too, because the action itself runs on Python. `{seed}` in the command becomes the number of the run. `import` is the format of the results, a colon, and the file that your eval writes. If your eval needs no packages, delete the line with `requirements.txt`. The lock may lie anywhere in the repository: write its path in both jobs.

   Merge the file into `main`. The push to `main` records the first baseline. When that run is done, every pull request gets an answer.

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
      - uses: TriplePassLabs/tallylock-action@71e7c77e42a55cfad8d80a5a009fefba224a76cf # v2.1.5
        with:
          lock: evals/lock.json
          command: '["python", "evals/run_eval.py"]'
          import: cases-jsonl-v1:results.jsonl
          # The files of your test. Leave out what you test, such as a prompt.
          check-files: evals/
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
      - uses: TriplePassLabs/tallylock-action/comment@71e7c77e42a55cfad8d80a5a009fefba224a76cf # v2.1.5
        with:
          lock: evals/lock.json
          check-files: evals/
          baseline: branch
          check-result: ${{ needs.check.result }}
```

4. Make the job `check` a required status check for `main`, in the repository's rules. Without that, a red check does not stop a merge.

If your eval calls a model, add its key to the repository's secrets (Settings, "Secrets and variables", "Actions"), and give it to the check step only:

```yaml
        env:
          OPENAI_API_KEY: ${{ secrets.OPENAI_API_KEY }}
```

No job here can change your code: the only write permission is `pull-requests: write`, for the comment. The last run on `main` is the baseline. The monthly run is there because GitHub usually deletes artifacts after 90 days. In a public repository GitHub turns a schedule off after 60 days without activity.

## When the check is red

The first line of the comment says why. [COMMENT.md](COMMENT.md) explains each of these lines, and every comment links to it.

| What the comment says | What to do |
|---|---|
| Worse | Look at the cases that broke and at what changed. The comment links to both. Push a fix. When you accept the loss, a person who may bypass the rule merges it. |
| No results from any of the 5 runs, only 2 of the 5 runs gave results, or most results are errors or missing | Your eval did not run, or it got no answer. The comment links to the check's log, which says for each run what was wrong. Repair it and push again. After an outage, run the check again. |
| No answer | The check stopped before it ran your eval, for example for a wrong option or a lock file that is not there. The comment says why and what to do. |
| Not enough runs | You asked for too few runs to tell, or you have few cases. Raise `repeat`, or add cases: [how many](docs/CASES.md#how-many-cases-and-runs). |
| Not compared: the lock changed | A person decides whether that is right. The comment has the line that accepts this one lock: [when your cases change](docs/CASES.md#when-your-cases-change). |
| `main` has no run with usable results | Open the run on `main`, repair what is wrong and choose "Re-run all jobs". When the pull request is itself the repair, a person who may bypass the check merges it: [more](docs/BASELINES.md#a-run-of-main-without-results). |
| Not compared: no baseline, or it has expired | Open Actions, choose this workflow and press "Run workflow" on `main`. Then run the check again. |

**When you run `main` again**, the newest attempt of that run takes the place of the one before. A run that a push or the schedule started counts before one that a person started, [with two exceptions](docs/BASELINES.md#baseline-branch).

### What the comment says

[COMMENT.md](COMMENT.md) explains it to people who did not install the check: each first line, what to do next, and what the check cannot see.

### Required checks

GitHub counts a skipped job as a success. So do not put an `if:` or a `paths:` filter on the check, and keep `!cancelled()` on the comment job. The workflow also runs on `edited`, because a pull request can change its base branch, and the check must then answer again. GitHub sends the same event for a new title. Skipping it there would turn a red check green.

### Forks

A pull request from a fork gets no secrets and a token that can only read. An eval without a key is checked as always, and the comment goes to the job summary. An eval that needs a key cannot run there. [Forks and Dependabot](docs/FORKS.md) has a step that says so, and shows how you check such a change yourself. Never use `pull_request_target`: the action refuses it. Dependabot's pull requests get no Actions secrets either.

### Merge queue

If `main` has a merge queue, add `merge_group:` under `on:`. The check then compares the queue's commit with the commit it goes on top of. `comment` does not run there.

### An eval that prints one number

It needs no lock, and two other options: [an eval that prints one number](docs/CASES.md#an-eval-that-prints-one-number).

### When your cases change

New cases need a new lock in the same pull request, and the old cases are still compared. Taking a case out needs a person's decision, because it can hide a drop. [When your cases change](docs/CASES.md#when-your-cases-change) has the commands.

### `baseline: branch`

A pull request is compared with the last run that a push or the schedule made on its base branch. [Baselines](docs/BASELINES.md#baseline-branch) has the exact rules, the other kinds of baseline, and what to do after a bad run of `main`.

## Check a release

The same check can stand in front of a release: it compares the new version with the last released one, and creates the release only when it passed. [Check a release](docs/RELEASES.md) has the workflow to copy, and says what the files of a release are.

## Signed labels (`sign: true`)

A release can carry a signature on its receipt file, made with the release job's own identity: [SIGNED_LABELS.md](SIGNED_LABELS.md).

## Inputs and outputs

[All inputs and outputs](docs/INPUTS.md) of the check, `comment`, `store` and `attach`, with their defaults.

## Repository settings

The check works without them. But GitHub runs the workflow file of the pull request itself, so a colleague can loosen the check there and stay green. The first line of the comment then says "this pull request changes the check itself". Let a code owner review `.github/` and `evals/`: [the settings and their commands](docs/SECURITY.md#repository-settings).

## Security

The eval is code of the pull request, so the check job has no secrets but yours and a token that can only read. The comment is written by a job of its own, which runs no code of the pull request and makes the comparison again. [What the action does, and what remains](docs/SECURITY.md#what-the-action-does-and-what-remains) says what somebody with write access can still do.

## Limits

A passed check says that the recorded runs were not worse by more than noise. It does not say that a version is good. [What a passed check shows, and its limits](docs/LIMITS.md) has the list. Linux runners only, and no GitHub Enterprise Server.

## Supply chain

Pin the full commit of a version, as the examples do. Every release of this action is immutable, and it installs TallyLock with fixed hashes: [how to check that](docs/SECURITY.md#supply-chain).

## What changed from v1

The tag `v1` stays on v1.2.0. v1 blocked any drop. v2 blocks a drop that noise does not explain, and needs more runs for that. [CHANGES.md](CHANGES.md#v200-what-changed-from-v1) has the whole list, and what is new in each version.

## Tests

They run on every push. [TESTING.md](TESTING.md) lists them, and which ones ran live on [the demo repository](https://github.com/TriplePassLabs/tallylock-action-demo). [How it works](docs/HOW_IT_WORKS.md) goes through the steps, and [DESIGN_V2.md](DESIGN_V2.md) says why they are as they are.

## License

Apache-2.0. See [LICENSE](LICENSE).
