# Security

The settings of your repository that make the check hold, what somebody can still do, and where the action's own code comes from. Back to the [README](../README.md).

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

## What the action does, and what remains

The eval is code in the check job. It runs with the job's read-only token and the step's environment, and on GitHub-hosted runners it can run anything as the runner user, sudo included. The check removes the file command channels from its environment, undoes any write to them, and checks the interpreter and the TallyLock install after the eval. The records for that are in folders the eval can write too, so this raises the cost of an attack and does not stop it. The defence that holds is outside the job: `attach` and `comment` run in jobs of their own, which run no repository code and nothing from the artifacts, and decide again on the receipt file.

What remains:

- The receipt file is made by a job that ran the pull request's code. It is only as honest as that code.
- The comment says when a pull request changes the check, or [a file of the test](CASES.md#files-that-are-a-part-of-the-test) that it can see. Read the rest in the review.
- Another workflow of your repository can write a comment that looks like this one, or delete an artifact of `main`. That needs a change under `.github/`, or a workflow that is already there and can be made to. The comment names every file under `.github/` that the pull request changes. The required check decides, not the comment.
- When the check finds no receipt of exactly the commit that a pull request is tested on top of, mostly right after a merge, it looks a second time after the eval, in a step that gets the job's token. The eval runs as the same user, so it can take that token: it can leave a process running, or change what the step runs. Nothing in that job can prevent it. With the permissions of the README's workflow the token can read the code of this repository, its workflow runs, their logs and their artifacts. It can write nothing, and it is void when the job ends.
- What the eval did can change what the check's report says of its runs: why there was no results file, and the names of cases that are not in the lock. These are words in the comment, and no answer depends on them.
- What the eval did can also change what that report says of its baseline, and when the check ends. The comment job uses the report only to choose between runs of `main` that can have been the newest one when the check looked. All of them are real, and GitHub says which they are. So a check can hide a run of `main` that ended in the last two minutes before it did, or a second run of the tested commit that ended while it ran. The comment links to that later run, and the first line says when it compares with an older one.
- A pull request that rewrites the workflow can also rewrite or remove the comment job. Then nothing it shows can be trusted. Protect `.github/` with a code owner.
- Someone with write access can delete the comment. They can also run `main` again, or delete its runs and start new ones by hand, until one is weak. A run by hand that got worse is passed over for the nearest older automatic one, and a run by hand that is used is named in the first line. Three ways stay open:
  - A weak run that is not clearly worse counts as fine.
  - When every older automatic run was deleted, has expired or was itself run again, the run by hand is used whatever it says of itself.
  - When the receipt file of the newest run was deleted, or that run was run again and stopped, an older baseline counts. A run that was stopped for a good reason looks the same, so this does not block. The first line says how old the baseline is. The comment and the summary also link to the run that has finished without a file, when the workflow file at its commit had this check for certain. When the whole run was deleted, nobody can see that from here.

  Without any run the check blocks.
- For releases, people with write access are trusted. They can push to the store branch, push a tag, or publish a weak release that then becomes the anchor. The settings above make that harder.
- A check job taken over by its eval can choose not to record, or forge the plan that `store` merges. That is why `store` accepts only a ledger that verifies and only appends to it.

[DESIGN_V2.md](../DESIGN_V2.md) has the threat table.

## Supply chain

Every `uses:` in the actions and in the examples is pinned to a full commit with the version in a comment. Each action release is an immutable GitHub release, so its tag cannot move. The moving tags `v1` and `v2` exist for convenience only; pin the commit.

TallyLock is installed only from `requirements/tallylock-<version>.txt`: TallyLock and every dependency pinned with `==` and SHA-256 hashes, wheels for CPython 3.11 to 3.14 on manylinux x86_64 and aarch64. With `sign: true`, `attach` installs from `requirements/sign/tallylock-<version>.txt` instead: TallyLock with its signing extra, pinned and hashed the same way. `tools/gen_requirements.py` writes both files with the hashes from PyPI.

TallyLock's files on PyPI carry attestations (PEP 740, trusted publishing from `TriplePassLabs/tallylock`). Check them with the [`pypi-attestations`](https://pypi.org/project/pypi-attestations/) tool, and compare the SHA-256 with the hash in the requirements file:

```sh
pypi-attestations verify pypi --repository https://github.com/TriplePassLabs/tallylock pypi:tallylock-0.3.10-py3-none-any.whl
```

The trust that remains is in the hashes recorded when an action release is made, and in the dependencies' own publishers.
