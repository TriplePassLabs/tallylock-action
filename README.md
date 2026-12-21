# TallyLock release check

A GitHub Action that puts [TallyLock](https://github.com/TriplePassLabs/tallylock) in front of a release. When you push a tag, it runs your locked eval, records every attempt, writes the receipt file and compares it with the receipt attached to the previous release. If the pass rate, the cost per finished task or the human intervention rate got worse, the check fails, no release is created and nothing downstream publishes. If nothing got worse, the release is created with the receipt file attached.

It is three composite actions in one repository:

- `TriplePassLabs/tallylock-action`, the check. It runs the eval with a read-only token.
- `TriplePassLabs/tallylock-action/store`, which keeps every attempt in a ledger store branch, so a re-run adds attempts instead of starting over.
- `TriplePassLabs/tallylock-action/attach`, which creates the release as a draft, attaches the receipt file and the gate report, then publishes it.

The logic lives in the TallyLock CLI (`tallylock gate` and `tallylock merge-ledger`, from 0.2.0b2). The action only resolves what needs git or GitHub and passes it to the CLI. So anyone can rerun the comparison on a laptop: download the two receipt files and run `tallylock gate` or `tallylock compare --claims`.

The full design is the TallyLock step 3 spec, `docs/roadmap/V0.2_STEP3_RELEASE_CHECK.md` in the TallyLock repository.

## What a passed check shows

A passed check means "not worse than the baseline under the locked rules". It never means verified, certified, safe or good. The job summary says this for every gated release, in this order:

1. "This check compared the claims in two receipt files under the locked rules: none of the gated claims of this release's recorded runs was worse than the baseline's, by the baseline's tolerance." (For a blocked release: "... at least one gated claim was worse than the baseline's, could not be compared, or the check did not complete.")
2. "It used only the runs recorded in these files. It does not show that the runs were honest, that the eval tool's numbers are true, or that no other runs happened."
3. "The baseline is the receipt attached to release <tag>. TallyLock checked that it is intact and that it names that release's commit as its plan head. It cannot know whether that baseline was a fair one."
4. The trust sentences of the candidate's import plan, unchanged.

What a green check shows: under the locked case set, pass rule, cost rule and intervention rule, the candidate's pass rate, cost per finished task and human intervention rate (each headline and each worst value) were not worse than the baseline's beyond the baseline's tolerance, computed exactly from the case results in the two files. The candidate was recorded at the tagged commit with a clean tracked tree. Every attempt of the candidate plan that reached the ledger store is in the file. With a timestamp, all of this existed by the stated time.

What it does not show: that the eval ran honestly or ran the model named; that the tool's scores, costs or human records are true; that no runs happened outside TallyLock; that the lock was not chosen after private runs; that the baseline was not itself a weak run; that small steps, each within tolerance, have not added up to a large decline over many releases (see `anchor-baseline`).

The gate report's `context` (repository, run ID, attempt, tag) is written by your own workflow and shown as declared. The receipt label the action writes (title, submitter, run link) is a label supplied by the file, not checked.

## What the ledger store keeps

The store is an orphan branch, `tallylock-ledger` by default, in your repository. In a public repository it is public too. So by default (`ledger-store-content: auto`):

- In a public repository each attempt is stored redacted: its manifest, result, records and case results, without `stdout.log`, `stderr.log` or the export files. A file `attempts/<id>/redacted.json` lists what was left out.
- In a private repository each attempt is stored in full.

`ledger-store-content: full` stores in full anyway; `redacted` always redacts. GitHub masks secrets only in its own logs, not inside these files. The summary names the mode on every stored run.

The same rule covers the artifact that carries the plan from the check job to the store job, `tallylock-<name>-ledger`. Anyone who can read a public repository can download its artifacts until they expire. So when the content mode is redacted, the check uploads the plan only after `tallylock merge-ledger --redact` has removed the outputs, and the artifact is kept for 1 day in every mode. Set `ledger-store-content` to the same value on the check and on `store`: a redacted plan is never merged over a full one.

This was found in the first live run on the demo repository: the check uploaded the full plan, with `stdout.log` and the export files, as a public artifact while the store kept it redacted. The spec did not cover it: S-7 defines redaction for the store branch only, and 6.1 step 14 uploads "the candidate plan directory" as it is. The check now redacts the artifact (fixed after action commit 2b6277c), T-4 checks that a public repository's artifacts hold no outputs, and the live scenario checks every artifact of its runs.

## Example workflow

`evals/lock.json` was made with `tallylock lock new` and committed before the first release. The example pins v1.1.1 by its full commit. Use the same commit in all three places.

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
        uses: TriplePassLabs/tallylock-action@f4bd7a99c7337540e2b8a885ee45c6f2a40bbb7e # v1.1.1
        env:
          OPENAI_API_KEY: ${{ secrets.OPENAI_API_KEY }}
        with:
          lock: evals/lock.json
          command: '["deepeval", "test", "run", "evals/test_arith.py"]'
          import: deepeval-test-run-v1:.deepeval/.latest_run_full.json
          repeat: '3'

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
        uses: TriplePassLabs/tallylock-action/store@f4bd7a99c7337540e2b8a885ee45c6f2a40bbb7e # v1.1.1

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
        uses: TriplePassLabs/tallylock-action/attach@f4bd7a99c7337540e2b8a885ee45c6f2a40bbb7e # v1.1.1
        with:
          store-tip: ${{ needs.store.outputs.tip }}

  publish:
    needs: release
    runs-on: ubuntu-24.04
    environment: release
    permissions:
      contents: read
      id-token: write
    steps:
      - run: echo "Publish packages here. This job runs only after the check passed and the release exists."
```

Notes on the example:

- The check job runs the eval with `contents: read`. The store and release jobs have `contents: write`, check out no code and run nothing from the artifacts.
- `store` runs whatever the verdict, so a blocked attempt is kept. `release` needs the check to pass. Anything that publishes needs `release`.
- Never gate on `release: published`: by then the release is public, and an immutable release cannot take the receipt as an asset afterwards.
- A release created with `GITHUB_TOKEN` starts no other workflow, so publishing must be a job in this workflow, not a workflow on `release: published`.
- One concurrency group for every workflow that writes the store, with `queue: max`, so two tag pushes never race on the store and a queued release is not dropped.
- Push one tag at a time. GitHub creates no event when more than three tags are pushed at once.
- Model API keys reach the eval through `env:` on the check step. The eval and the tools the action runs in that step share that environment. The action never logs it and never writes it to the ledger, the receipt, the gate report or an artifact. The store and release jobs never see it.

## Signed labels (`sign: true`)

From v1.1.0, `attach` can sign the receipt file with the release job's own workflow identity and attach the signed label as a third asset, `tallylock-<name>-<plan8>.tallylock.label.sigstore.json`. A signed label is a Sigstore bundle: a keyless signature over the receipt file's exact bytes, with the statement "tested by the builder", recorded in Sigstore's public transparency log. It needs TallyLock 0.2.0b3 or later, with its signing extra; see [Sign a receipt](https://github.com/TriplePassLabs/tallylock#sign-a-receipt).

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
        uses: TriplePassLabs/tallylock-action/attach@f4bd7a99c7337540e2b8a885ee45c6f2a40bbb7e # v1.1.1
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

`attach` does not store the label in GitHub's attestation store in v1.1.0. A public repository can add it by hand, so that `gh attestation verify` finds it without `--bundle`, with the REST endpoint that `actions/attest` uses, from a job with `permissions: attestations: write`:

```sh
jq -n --slurpfile bundle LABEL '{bundle: $bundle[0]}' | gh api -X POST repos/OWNER/REPO/attestations --input -
```

In a private repository, GitHub's own attestations are signed by GitHub's Sigstore instance, which has no public log and a different trust root; a label from `attach` is always signed on Sigstore's public instance.

## How the check runs

Each step is one composite step. Inputs reach the scripts only through `env:`, never written into a script.

1. Preconditions: a Linux runner, not `pull_request_target`, Python 3.11 to 3.14 (add `actions/setup-python` first), and every input checked. This step records the absolute paths of `python3`, `git` and `gh`, the SHA-256 of the interpreter and the `PATH`. Every later step runs that interpreter only after checking its SHA-256, and makes no new `PATH` lookup. These records sit in `RUNNER_TEMP`, which the eval can write, so they raise the cost of an attack and do not hold the boundary (see Security). With a release baseline, `gh release verify` must exist (`gh release verify --help`), so a failed verification is never mistaken for an old GitHub CLI.
2. The candidate commit is `GITHUB_SHA` peeled to a commit (for an annotated tag, `GITHUB_SHA` names the tag object). `HEAD` must equal it, or exit 2 `checkout_mismatch`. A release baseline needs the full history, or exit 2 `shallow_clone`.
3. Tracked files must be unchanged, or exit 3 `candidate_dirty` before anything runs.
4. TallyLock is installed in a virtual environment with `pip install --require-hashes --only-binary :all: --no-deps` from this repository's requirements file, three tries.
5. The baseline is resolved (see Baselines).
6. The ledger store branch is fetched, its history is checked (each store commit may only add to the one before it, else `ledger_store_rewritten`), the store tip recorded with the baseline release must still be in its history (else `ledger_store_rewritten`), the baseline plan must be in the store (else `baseline_not_in_store`), and every stored plan is merged into the working tree with `tallylock merge-ledger`.
7. The eval runs under `tallylock run`. Its output is printed between `::stop-commands::` markers with a random token, so nothing it prints becomes a workflow command. Its environment has no `GITHUB_ENV`, `GITHUB_PATH`, `GITHUB_OUTPUT`, `GITHUB_STEP_SUMMARY`, `GITHUB_STATE` or Actions runtime token. Every file in the folder of the runner's file command files is saved before the eval runs and put back after it; if the eval changed one, the check stops with an error. The steps after the eval also compare a digest of the TallyLock install with the one recorded before it ran, and stop when the record is missing. That record is writable by the eval too, so this is a cost, not a boundary (see Security).
8. A missing RFC 3161 timestamp is requested again up to three times.
9. The receipt file is exported, never with outputs.
10. The receipt file is verified.
11. `tallylock gate` decides, with the baseline, the store and the earlier plans since the baseline. The action writes its own verdict into the gate report as `action` (`verdict`, `gate_verdict`, `reasons`). When it blocks after a passing gate (`earlier_plan_unknown_head`), it also sets the report's `verdict` to `blocked`, code 3, and adds the reason, so no uploaded or stored report says `pass` for a check that blocked. First adoption (B-1a) and earlier plans (G-18) read that stored verdict.
12. One error annotation per block reason, from a fixed table of sentences, never from a file.
13. The summary goes to the job summary.
14. The receipt file and the gate report are uploaded as the artifact `tallylock-<name>`, and the candidate plan as `tallylock-<name>-ledger` (not on pull requests; redacted under the redacted content mode; kept 1 day).
15. The outputs are set and the step exits with the gate's code: 0 pass or recorded, 3 blocked, 2 or 5 on errors.

`store` refuses pull request events, downloads `tallylock-<name>-ledger` (none: "Nothing to store."), checks the branch history again, merges append only (redacting per the content mode), adds the gate report under `gates/<run_id>-<run_attempt>-<name>.json`, commits as `github-actions[bot]` and pushes, with one retry. Its output `tip` is the store commit.

`attach` downloads `tallylock-<name>`, refuses a tag whose release is already published, verifies the receipt file with a fresh hash-pinned install, and requires the gate report's `verdict` and `action.verdict` to say `pass` for this receipt file and for the tag's commit, so a check that blocked is refused even when attach runs under `if: always()`. Then it runs `tallylock gate` again in its own job: on the receipt file it is about to attach, against the baseline it resolves and downloads again (through the GitHub API, because it checks out no code), with its own policy inputs. That verdict must be `pass`, and its claim states, baseline file SHA-256 and policy must equal the check's report; else exit 3 and nothing is created. The store-only facts (earlier plans since the baseline, and the stored gate reports that first adoption reads) are left out of this second gate, and the summary says so. Then it writes `store_tip` into the gate report, refuses a tag whose release is already published (`release_already_published`), creates a draft (or uses an existing draft), uploads both files without `--clobber`, publishes, and runs `gh release verify` and `gh release verify-asset` when the release is immutable.

## Baselines

| `baseline` | Baseline file | Bound to |
|---|---|---|
| `release:previous` (default) | the one asset `tallylock-<name>-<plan8>.tallylock.json` on the newest earlier published release whose tag commit is an ancestor of the candidate | that release's tag commit |
| `release:<tag>` | the same asset on the named release | that tag's commit |
| `file:<path>` | a receipt file committed in the repository, shown as chosen by the team | its plan head, which must be an ancestor of the candidate |
| `none` | none; nothing is compared | |

Prereleases count for `release:previous` only with `baseline-prereleases: true`. Two matching assets on the chosen release is exit 2 `baseline_ambiguous`. With no baseline, the first release of a gate passes with a warning (`first_adoption`) only when no release of any kind carries a receipt for this gate and no stored gate report for it passed; otherwise it is `not_found`, which blocks under the default `on-no-baseline: first-only`.

With `require-immutable-baseline: auto` a mutable baseline release blocks when the repository has immutable releases on, and warns otherwise. When the token cannot read that setting, the action treats it as on when the baseline release itself is immutable, and the summary says so otherwise.

## Repository settings

None is required for the action to run. Each one closes a gap.

| Setting | What it closes |
|---|---|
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

## Pull requests

The same check can run on `pull_request` to preview a release against the previous one. Never on `pull_request_target`: the action refuses it. A fork pull request gets a read-only token and no secrets, so an eval that needs an API key cannot run there; skip forks with `if: github.event.pull_request.head.repo.full_name == github.repository`. Use no `store` or `attach` job in pull request workflows. The summary says the run was not stored. A pull request check is advisory; the tag workflow gates the release. Repository variables and secrets are not passed to fork pull request runs, so write the gate `name` and `ledger-branch` literally in the workflow, never from `vars`.

## Inputs and outputs

All inputs are strings.

### Inputs of the check

| Input | Default | Meaning |
|---|---|---|
| `mode` | `gate` | `gate` or `record`. `record` records, exports, verifies and uploads; it never compares or blocks, except for an invalid receipt or an error |
| `name` | `release` | The gate's name, `[a-z0-9][a-z0-9-]{0,31}`. Names the artifacts and release assets, so one repository can run several gates |
| `lock` | (empty) | Path of the `tallylock.lock.v1` file. Required in gate mode |
| `command` | (empty) | The eval command as a JSON array of 1 to 256 nonempty strings, for example `["deepeval","test","run","evals/test_arith.py"]`. Never run through a shell. `{seed}` becomes the attempt number. Never put secrets here: the command is in the plan and in every receipt |
| `import` | (empty) | `PROFILE:PATH[,PATH2]`, as `tallylock run --import` takes it |
| `repeat` | `1` | Attempts per check, 1 to 20 |
| `configs` | (empty) | Newline-separated config files, each passed as `--config` |
| `setup` | (empty) | Path passed as `--setup` |
| `max-attempts` | `100` | Passed as `--max-attempts` (part of the plan identity) |
| `baseline` | `release:previous` | `release:previous`, `release:<tag>`, `file:<path>` or `none` |
| `baseline-prereleases` | `false` | Whether `release:previous` may pick a prerelease |
| `on-no-baseline` | `first-only` | `block`, `first-only` or `pass` |
| `allow-unknown` | (empty) | Comma list of claim types allowed to be `unknown`: `pass_rate`, `cost`, `interventions` |
| `on-lock-change` | `block` | `block` or `accept` |
| `on-tolerance-widen` | `block` | `block` or `accept` |
| `max-failed-runs` | `0` | Most failed attempts the candidate plan may hold |
| `on-identical` | `warn` | `warn` or `block`: candidate results identical to the baseline's |
| `require-timestamp` | `true` | The candidate's newest ledger head must carry a checked RFC 3161 token |
| `require-immutable-baseline` | `auto` | `auto`, `true` or `false` |
| `anchor-baseline` | (empty) | `release:<tag>` of a fixed anchor release. A second comparison against it must also pass |
| `on-earlier-blocked` | `warn` | `warn` or `block`: what earlier blocked plans since the baseline do |
| `ledger-store-content` | `auto` | `auto`, `redacted` or `full`. `auto` is `redacted` in a public repository and `full` otherwise |
| `tsa` | `true` | Request RFC 3161 timestamps; `false` passes `--no-tsa` |
| `tsa-urls` | (empty) | Newline-separated `--tsa` URLs; empty uses TallyLock's defaults |
| `anchor` | `false` | `true` requests OpenTimestamps anchoring |
| `ledger-store` | `branch` | `branch` or `none` |
| `ledger-branch` | `tallylock-ledger` | The store branch |
| `allow-dirty` | `false` | Record even with changed tracked files; the gate then only warns |
| `tallylock-version` | (empty) | A version this action ships a requirements file for; empty uses the newest. v1.0.0 ships `0.2.0b2` only; v1.1.0 ships `0.2.0b2` and `0.2.0b3`; v1.2.0 ships `0.2.0b2`, `0.2.0b3` and `0.2.0`. `sign: true` needs a version with a sign file: `0.2.0b3` or `0.2.0` |
| `token` | `${{ github.token }}` | Used only for release reads, the repository's `private` flag and the store fetch |

Modes: `command` and `import` runs the command under `tallylock run --lock --import` (recommended: the command is in the plan). `import` alone records an export made by earlier steps with `tallylock import` (weaker: the command is not in the plan; `repeat`, `configs` and `setup` then do not apply). `command` alone is a classic plan with a score line: `mode: record` only, because a plan without a lock has no comparison; `mode: gate` refuses it with exit 2.

### Outputs of the check

| Output | Value |
|---|---|
| `verdict` | `pass`, `blocked`, `recorded` or `error` |
| `reasons` | Space-separated reason codes of severity `block`, in gate order (empty on pass) |
| `pass-rate` | `worse`, `not_worse`, `unknown`, `not_comparable`, `not_compared` or `disabled` |
| `cost` | The same states, for the cost per finished task |
| `interventions` | The same states, for the human intervention rate |
| `plan-id` | The candidate plan ID, 64 hex |
| `receipt` | Absolute path of the candidate receipt file on the runner |
| `receipt-sha256` | Its SHA-256 |
| `claim-set` | The candidate's claim set line, up to 1000 characters |
| `gate-report` | Absolute path of the `tallylock.release-gate.v1` file |
| `baseline-tag` | The baseline release tag, or empty |
| `baseline-sha256` | The baseline file's SHA-256, or empty |
| `earlier-plans` | `N K`: plans of this gate since the baseline, and how many were blocked |

Artifacts: `tallylock-<name>` holds `tallylock-<name>-<plan8>.tallylock.json` and `tallylock-<name>-gate.json`. `tallylock-<name>-ledger` holds the candidate plan, when `ledger-store: branch` and the event is not a pull request. The release gets the same two files under the same names.

Reason codes the action adds itself (the rest come from `tallylock gate`): `baseline_ambiguous` (exit 2), `checkout_mismatch` and `shallow_clone` (exit 2), `candidate_dirty` before the eval runs (exit 3), `ledger_store_rewritten`, `ledger_conflict`, `baseline_not_in_store` and `ledger_store_missing` (exit 3), `replay_prior_unavailable` (exit 5).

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
| `baseline` | `release:previous` | Same value as the check: attach re-runs the gate with it |
| `baseline-prereleases` | `false` | Same value as the check |
| `on-no-baseline` | `first-only` | Same value as the check |
| `allow-unknown` | (empty) | Same value as the check |
| `on-lock-change` | `block` | Same value as the check |
| `on-tolerance-widen` | `block` | Same value as the check |
| `max-failed-runs` | `0` | Same value as the check |
| `on-identical` | `warn` | Same value as the check |
| `require-timestamp` | `true` | Same value as the check |
| `require-immutable-baseline` | `auto` | Same value as the check |
| `anchor-baseline` | (empty) | Same value as the check |
| `allow-dirty` | `false` | Same value as the check |
| `sign` | `false` | `true` signs the receipt file with this job's workflow identity and attaches the signed label; needs a tag push and `id-token: write` (see [Signed labels](#signed-labels-sign-true)) |
| `sign-private-repository` | `false` | `true` allows `sign` in a private or internal repository |
| `token` | `${{ github.token }}` | Creates the release: the job needs `contents: write` |

Pass attach the same policy inputs as the check (none, with the defaults): attach refuses a check report whose policy differs from its own.

Outputs: `release-url`, and `immutable` (`true` or `false`).

## Supply chain

Every `uses:` in the actions and in the example is pinned to a full commit with the version in a comment. Each action release `v1.x.y` is an immutable GitHub release, so its tag cannot move. A moving `v1` tag exists for convenience only; pin the commit. A repository that uses GitHub's workflow lockfile may write `@v1` and let the lockfile pin it.

TallyLock is installed only from `requirements/tallylock-<version>.txt` (`0.2.0b2`, `0.2.0b3` and `0.2.0` in v1.2.0): TallyLock and every dependency pinned with `==` and SHA-256 hashes, wheels for CPython 3.11 to 3.14 on manylinux x86_64 and aarch64, installed with `--require-hashes --only-binary :all: --no-deps`. The 0.2.0b2 file was generated with:

```sh
python tools/gen_requirements.py requirements 0.2.0b2 zizmor==1.33.1
```

The script resolves the dependencies with `pip download` for each Python version and architecture, takes the hashes from PyPI, and then checks that every target downloads with `--require-hashes` for the glibc of ubuntu-22.04 and ubuntu-24.04. The 0.2.0b3 files were made the same way from the release workflow's own wheel and sdist, the bytes it uploaded, so they could be written before the upload was public: `pip download` resolves the base file, and `uv pip compile --generate-hashes` (uv 0.13.17) resolves the sign file for each target. Both were installed with `--require-hashes --only-binary :all: --no-deps` on CPython 3.11 and 3.14.

With `sign: true`, `attach` installs from `requirements/sign/tallylock-<version>.txt` instead: TallyLock with its signing extra (sigstore and its dependencies), pinned and hashed the same way. That file pins the TallyLock wheel's own hash, so it is made after the wheel is built. v1.2.0 ships `requirements/sign/tallylock-0.2.0b3.txt` and `requirements/sign/tallylock-0.2.0.txt`, so `sign: true` needs `tallylock-version` empty, `0.2.0b3` or `0.2.0`.

With `tallylock-version` empty, moving from v1.1.x to v1.2.0 moves `check`, `store` and `attach` from TallyLock 0.2.0b3 to 0.2.0, the stable release. Its code is the same as 0.2.0b3; only the version changes, and it shows in the gate report. A team that wants no change sets `tallylock-version: 0.2.0b3`.

With `tallylock-version` empty, moving from v1.0.0 to v1.1.0 also moves `check`, `store` and `attach` from TallyLock 0.2.0b2 to 0.2.0b3. Nothing they do changes. 0.2.0b3 adds the `label` commands and the `sign` extra; the code behind `run`, `export`, `gate` and `merge-ledger`, the receipt file format, the gate rules and the ledger store are the same as in 0.2.0b2. A baseline made with 0.2.0b2 is compared exactly as before. `verify` gains only the optional `--signed-label` and a `signed_label_file` note when a signed label sits next to the receipt file, which the action never puts there before it verifies; its exit codes do not change. The visible difference is the version in the gate report. The base dependencies are the same versions. A team that wants no change at all sets `tallylock-version: 0.2.0b2`. `tallylock-version` reads only the files directly in `requirements/`, so a signing file is never taken for a version. `requirements/lint.txt` pins zizmor the same way for the action's own tests.

The TallyLock hashes were checked against PyPI's attestations (PEP 740, trusted publishing from `TriplePassLabs/tallylock`) with pypi-attestations 0.0.32 (sigstore 4.6.0): on 2026-12-19 for 0.2.0b2 and 0.2.0b3, and on 2026-12-20 for 0.2.0:

```text
$ pypi-attestations verify pypi --repository https://github.com/TriplePassLabs/tallylock pypi:tallylock-0.2.0b2-py3-none-any.whl
OK: tallylock-0.2.0b2-py3-none-any.whl
$ pypi-attestations verify pypi --repository https://github.com/TriplePassLabs/tallylock pypi:tallylock-0.2.0b2.tar.gz
OK: tallylock-0.2.0b2.tar.gz
$ pypi-attestations verify pypi --repository https://github.com/TriplePassLabs/tallylock pypi:tallylock-0.2.0b3-py3-none-any.whl
OK: tallylock-0.2.0b3-py3-none-any.whl
$ pypi-attestations verify pypi --repository https://github.com/TriplePassLabs/tallylock pypi:tallylock-0.2.0b3.tar.gz
OK: tallylock-0.2.0b3.tar.gz
$ pypi-attestations verify pypi --repository https://github.com/TriplePassLabs/tallylock pypi:tallylock-0.2.0-py3-none-any.whl
OK: tallylock-0.2.0-py3-none-any.whl
$ pypi-attestations verify pypi --repository https://github.com/TriplePassLabs/tallylock pypi:tallylock-0.2.0.tar.gz
OK: tallylock-0.2.0.tar.gz
```

The same files, downloaded and verified as local files, have these SHA-256 digests, which are the TallyLock hashes in the requirements files (for 0.2.0b3 and 0.2.0, in both the base file and the sign file):

```text
tallylock-0.2.0b2-py3-none-any.whl  93549e97854799391652d6df8d6b9949d5c3851ae6c332c658d28338a246fea7
tallylock-0.2.0b2.tar.gz            bfafdc059fc5d4635b6a5ce55ce7b307abb31120380639831a07589b0bf88002
tallylock-0.2.0b3-py3-none-any.whl  c89d2319b0453485db22c4ef5863206687f30e12f124610cc08e26807b394970
tallylock-0.2.0b3.tar.gz            2f71257bc1b686ab6e0ced13e6e8cb47404855b73b314cb5d3d8ef35571a4f2c
tallylock-0.2.0-py3-none-any.whl    c96e617e3f1888afa75a858161ea1219d28e0fd7b51be48dcefbfc3c549722fa
tallylock-0.2.0.tar.gz              8d26f21d0097dfa2679c8cb90a481bc1f32ae3bc44cc7b3273ed22c609b923ee
```

Every new requirements file is checked the same way before it ships. The trust that remains is in the hashes recorded when an action release is made, and in the dependencies' own publishers: only TallyLock carries an attestation that names this project.

## Security

The eval is code in the check job. It runs with the job's read-only token and the step's environment, and on GitHub-hosted runners it can run anything as the runner user, sudo included. The check removes the file command channels from its environment and undoes any write to the file command files, and the later steps check the interpreter and the TallyLock install against records the eval can also write (under `RUNNER_TEMP` and the action's own `scripts` folder). Those raise the cost of an attack; they cannot make a job trust code that ran inside it. The defence that holds is outside the job: `attach` runs in a separate job, which runs no repository code and nothing from the artifacts, and it decides again with its own `tallylock gate` on the receipt file it attaches and a baseline it downloads itself. A forged gate report or a forged verdict output in the check job therefore cannot create a release whose receipt is worse than the baseline under the locked rules. What remains: a check job taken over by its eval can still choose not to record, or forge the ledger artifact that `store` merges, which is why `store` accepts only a ledger that verifies and only appends to it.

## Limits

- A green check is relative: "not worse than the baseline under the locked rules", never "good".
- Runs outside TallyLock, exports never imported and private runs before tagging stay invisible.
- Without the store, or after an administrator bypasses the rulesets and deletes both the store and the releases that recorded its tip, re-runs can start from a fresh ledger. The summary says when a run was not stored.
- A redacted store cannot be re-imported and cannot rebuild a receipt with outputs.
- Drift within tolerance adds up across releases unless `anchor-baseline` is set, and an anchor only bounds drift against that one release.
- The attached receipt holds the attempts stored up to that check. Later re-runs at the same commit are in the store only.
- Linux runners only. Self-hosted runners on public repositories are not recommended.
- Cost blocks as `unknown` whenever the baseline has any case with unknown cost, until the data is fixed or `allow-unknown: cost` is set.
- The gate report and the summary are written by your own workflow. The two receipt files are the evidence.
- The eval runs on the same runner as the check, so it could change files before they are uploaded. The store accepts only a ledger that verifies and only appends to it.
- When a baseline release carries no gate report (for example, it was made by hand), store continuity is not checked, and the summary says so. Immutable releases keep the gate report from being removed later.
- The history check reads every store commit on each run, so its cost grows with the store's history. Measured in the offline tests (2 CPU cores, a store of up to 4 small plans): 0.46 to 0.62 s per store commit, and each commit costs more as the store holds more plans, so a store of 1,000 commits adds roughly 10 minutes or more to every check. The check prints its own time per commit in the step log ("History check: N store commits in T s").
- GitHub Enterprise Server is not supported in v1.

## Tests

`.github/workflows/test.yml` runs the action's own tests: T-1 (actionlint, zizmor and static checks), T-2 (the hashed install on ubuntu-24.04 and ubuntu-22.04 with Python 3.11 to 3.14, and a copy with one hash changed that must fail), T-3 (offline scenarios on a fixture repository), T-4 (the ledger store on a local bare remote) and T-S (`attach` with `sign: true`, a stand-in `gh` and a fake `tallylock label`), plus a run of `action.yml` itself on a runner. The live scenarios T-6 to T-15 run on `TriplePassLabs/tallylock-action-demo`. [TESTING.md](TESTING.md) lists every test with its run.

## License

Apache-2.0. See [LICENSE](LICENSE).
