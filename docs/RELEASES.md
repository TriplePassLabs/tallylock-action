# Check a release

When you push a tag, the workflow below runs the eval, compares it with the receipt file attached to the previous release, and creates the release only when the check passed. Back to the [README](../README.md).

## The workflow

Save this as `.github/workflows/release.yml`, and change the lines that install and run your eval. You need the lock of step 2 in the [README](../README.md#check-every-pull-request). If your eval calls a model, give the key to the check step only, as there.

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
        run: python -m pip install -r evals/requirements.txt

      - name: Run the locked tests and compare with the previous release
        id: gate
        uses: TriplePassLabs/tallylock-action@71e7c77e42a55cfad8d80a5a009fefba224a76cf # v2.1.5
        with:
          lock: evals/lock.json
          command: '["python", "evals/run_eval.py"]'
          import: cases-jsonl-v1:results.jsonl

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
        uses: TriplePassLabs/tallylock-action/store@71e7c77e42a55cfad8d80a5a009fefba224a76cf # v2.1.5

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
        uses: TriplePassLabs/tallylock-action/attach@71e7c77e42a55cfad8d80a5a009fefba224a76cf # v2.1.5
        with:
          store-tip: ${{ needs.store.outputs.tip }}
          generate-notes: 'true'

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

To install exactly the files that you tested, write the hashes of all packages into `evals/requirements.txt`, for example with `pip-compile --generate-hashes`, and add `--require-hashes` to that line of the workflow.

Good to know:

- The check job runs the eval with `contents: read`. The store and release jobs have `contents: write`, check out no code and run nothing from the artifacts.
- `store` runs whatever the verdict, so a blocked run is kept. `release` needs the check to pass. Anything that publishes needs `release`.
- Never gate on `release: published`: by then the release is public, and an immutable release takes no more files.
- A release created with `GITHUB_TOKEN` starts no other workflow, so publishing must be a job in this workflow.
- Every job that writes the store is in one concurrency group with `queue: max`, so two pushes never race and none is dropped.
- Push one tag at a time. GitHub creates no event when more than three tags are pushed at once.
- With both workflows in one repository, give the two checks the same `name` only when they run the same eval and the same lock.
- `sign: 'true'` on `attach` signs the receipt file with the release job's own identity, and puts the signature on the release as a third file: see [SIGNED_LABELS.md](../SIGNED_LABELS.md).

## What the release holds

`attach` puts two files on the release:

- `tallylock-release-1a2b3c4d.tallylock.json` is the receipt file. It holds every run of this version's eval: the result of each case, the command, the commit and the timestamps, but nothing that your eval printed. Anybody who can see the release can check it: download the file and open it on [the check page](https://triplepasslabs.com/tallylock/verify/), which uploads nothing. The page shows each run and says whether the file still fits together.
- `tallylock-release-gate.json` is the check's report, for programs: the verdict, its reasons and the options. The next release reads it. The check page does not open it.

In place of `release` stands the `name` of your check, and `1a2b3c4d` is the start of the record's ID.

`generate-notes: 'true'` gives a release that `attach` creates GitHub's own list of changes since the last one. The action adds no text to it. A text of your own goes into a file that `notes-file` names. With both, your text comes first. A draft that is there already keeps its text.

## Which release is the baseline

The newest earlier published release whose tag commit is an ancestor of yours. Nothing can be compared with a release whose eval gave no results, or in which more than half of the results are errors or missing. It is passed over for the one before it, and the job summary says so.

Prereleases count for `release` only with `baseline-prereleases: true`. Two matching files on the chosen release is exit 2 `baseline_ambiguous`. With no baseline, the first release of a gate passes with a warning only when no release of any kind carries a receipt for this gate and no stored gate report for it passed. Otherwise it blocks under the default `on-no-baseline: first-only`.

Set the same `configs`, `setup` and `max-attempts` in every release workflow that records a gate `name`. A later check of the same commit then goes on with the same plan, and its new runs count together with the old ones.

For that, the plan of a release allows 100 runs, so its receipt file says that later runs may have been left out. If you publish the file as proof, set `max-attempts` to the value of `repeat`. The file then shows that every run of its plan is in it. The price: when you check that commit again, for example after an outage of the timestamp services, the check stops with exit code 2. A new commit helps. A pull request needs none of this, because every check of one makes a plan of its own.

With `require-immutable-baseline: auto` a mutable baseline release blocks when the repository has immutable releases on, and warns otherwise.

## What the ledger store keeps

The store keeps every attempt of your releases, so that a re-run cannot hide a bad one. It is an orphan branch, `tallylock-ledger` by default, in your repository. In a public repository it is public too. So by default (`ledger-store-content: auto`):

- In a public repository each attempt is stored redacted: its manifest, result, records and case results, without `stdout.log`, `stderr.log` or the export files. A file `attempts/<id>/redacted.json` lists what was left out.
- In a private repository each attempt is stored in full.

`ledger-store-content: full` stores in full anyway; `redacted` always redacts. GitHub masks secrets only in its own logs, not inside these files. The summary names the mode on every stored run.

The same rule covers the artifact that carries the plan from the check job to the store job, `tallylock-<name>-ledger`. Anyone who can read a public repository can download its artifacts until they expire. So when the content mode is redacted, the check uploads the plan only after `tallylock merge-ledger --redact` has removed the outputs, and the artifact is kept for 1 day in every mode. Set `ledger-store-content` to the same value on the check and on `store`: a redacted plan is never merged over a full one.

Everyone who can write to the repository can push to this branch, so the store does not protect a release from them. [The rulesets](SECURITY.md#repository-settings) do more.
