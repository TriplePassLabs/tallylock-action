# Testing

The tests of the TallyLock release check (spec Part 9.2 and 9.3). T-1 to T-4 run in this repository's `.github/workflows/test.yml`. T-5 is local iteration only. T-6 to T-15 run on the public demo repository `TriplePassLabs/tallylock-action-demo` with `scenario/run.sh`. A test counts only with the run URL of a GitHub-hosted run in the last column.

| Test | What it shows | Where | Run URL |
|---|---|---|---|
| T-1 | actionlint (v1.7.12) and zizmor (1.33.1, offline) are clean on `action.yml`, `store/action.yml`, `attach/action.yml` and the test workflow; every input reaches the scripts only through `env:`; no expression sits inside a `run:` script; every `uses:` is pinned to a full commit; the README tables match the actions | `test.yml` job `lint`, `test/static_check.py` | |
| T-2 | The hashed install succeeds on ubuntu-24.04 and ubuntu-22.04 with Python 3.11, 3.12, 3.13 and 3.14, and a copy of the requirements file with one hash changed fails | `test.yml` job `install`, `test/t2_install.sh` | |
| T-3 | Offline scenarios on a fixture repository made in `RUNNER_TEMP` (timestamps off, a committed `file:` baseline): pass, worse, lock change, dirty tree, an annotated tag (`GITHUB_SHA` is the tag object), classic plan in record mode, classic plan in gate mode (exit 2), shallow clone (exit 2), `pull_request_target` (exit 2), hostile command output with `::set-env` and `::error` lines (no workflow command is acted on), and a checkout that is not the event's commit (exit 2) | `test.yml` job `offline`, `test/t3_offline.py` | |
| T-4 | The ledger store on a local bare remote, through check, store and attach with a stand-in `gh`: first store (first adoption), attach (draft, two assets, publish, `store_tip`), attach refusing a published release, append on a re-run (sticky worst), several plans with the earlier blocked plan shown, a truncating store commit refused, a rewritten manifest refused, a force-pushed rebuild that keeps every plan refused (S-8), the next tag passing after the branch is put back, a public repository storing a redacted plan (no `stdout.log` in the branch), a public repository uploading a redacted ledger artifact (no `stdout.log`, `stderr.log` or export file in any artifact), and redacted appends passing the history check | `test.yml` job `store`, `test/t4_store.py` | |
| T-5 | `act` may be used to iterate on composite steps locally. It is never acceptance evidence | local | (none) |
| T-6 | `v0.1.0`: first adoption; the check passes with the `no_baseline` warning; the store creates the branch; the release carries both files; `gh release verify` passes | demo, `scenario/run.sh T-6` | |
| T-7 | `v0.2.0` with one case made to fail: blocked with `claim_worse`; the store still writes; no release exists for `v0.2.0` | demo, `scenario/run.sh T-7` | |
| T-8 | Re-run of the failed `v0.2.0` workflow with a dummy `OPENAI_API_KEY` secret: the plan holds both runs' attempts and is still blocked; the eval of the re-run saw the key (the stored `case-results.json` of attempts 4 to 6 says set, attempts 1 to 3 say unset); its value is in no receipt, gate report, artifact or store file; no artifact holds `stdout.log`, `stderr.log` or an export file; the store job does not have it (the attach job is checked in T-9, the first passing run after the secret is set) | demo, `scenario/run.sh T-8` | |
| T-9 | `v0.2.1` fixing the case: passes against `v0.1.0`; the claim line shows `plan 3 of 3 in repo`; 1 earlier plan since the baseline, 1 blocked | demo, `scenario/run.sh T-9` | |
| T-10 | `v0.3.0` with a changed lock: blocked with `lock_changed` | demo, `scenario/run.sh T-10` | |
| T-11 | A commit on the store branch that truncates a ledger, then `v0.3.1`: blocked with `ledger_store_rewritten` | demo, `scenario/run.sh T-11` | |
| T-12 | A fork pull request: the check runs without secrets (a step of the check job with the same `env:` mapping as the eval prints `OPENAI_API_KEY unset`), no ledger artifact is uploaded, nothing is stored | demo, `scenario/run.sh T-12` | |
| T-13 | A second gate `beta` whose only receipt is on the prerelease `beta/v0.4.0-rc1`; then the stable tag `beta/v0.4.0`: blocked with `no_baseline` `not_found`, not a first adoption | demo, `scenario/run.sh T-13` | |
| T-14 | After T-7, a new commit from `v0.2.0` tagged `v0.2.2`: with `on-earlier-blocked: block` it is blocked; re-run with `warn`, it passes and the summary counts the earlier blocked plans | demo, `scenario/run.sh T-14` | |
| T-15 | A force-pushed rebuild of the store branch that keeps every plan, then a new tag: blocked with `ledger_store_rewritten` (S-8) | demo, `scenario/run.sh T-15` | |

## Running T-3 and T-4 outside GitHub

Both need git and Python 3.11 or later, and network access to PyPI for the hashed install:

```sh
python3 test/t3_offline.py /tmp/tallylock-action-tests
python3 test/t4_store.py /tmp/tallylock-action-tests
python3 test/static_check.py
```

`test/harness.py` reads the steps, their conditions, their `env:` keys and the input defaults from the three `action.yml` files, so these tests run exactly the phases a runner runs. Uploads and downloads of artifacts become copies, and workflow commands are read from the log the way the runner reads them, `::stop-commands::` included.

## Found in live runs

- First live run (action commit 2b6277c): in a public repository the check uploaded the `tallylock-<name>-ledger` artifact with the full plan, `stdout.log` and the export files included, while the store branch kept it redacted. Public artifacts can be downloaded by anyone signed in to GitHub until they expire, so this undid the redacted store (S-7) and decision 9. It is a gap in the spec: S-7 defines redaction only for the store branch, and 6.1 step 14 uploads the plan directory as it is. Fix: under the redacted content mode the check uploads the plan only after `tallylock merge-ledger --redact` into an empty folder, and the artifact is kept for 1 day in every mode. Tests: the T-4 case "public repository uploads a redacted ledger artifact", and the live checks in T-6, T-7 and T-8 that no artifact of a run holds outputs.
- The same run: the T-8 and T-12 checks looked for "OPENAI_API_KEY set" or "unset" in the receipt file, which never holds the export. T-8 now reads the stored `case-results.json` of each attempt, and T-12 reads a step of the check job.
