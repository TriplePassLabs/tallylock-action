# Forks and Dependabot

A pull request from a fork gets a read-only token and no secrets. An eval that needs no key is checked as always, and the comment job writes its text to the job summary instead. Never use `pull_request_target`: the action refuses it. Repository variables do not reach forks either, so write inputs such as `name` as plain text in the workflow.

## When your eval needs a key

Such an eval cannot run in a pull request from a fork. The check is red, and its job summary says "not enough runs", or "worse" when your eval counts a case without an answer as failed. Put this step before the check, with the name of your key, and it says the real reason:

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

## Check a change from a fork

To get such a change checked, fetch it and read all of it, the workflow files too:

```sh
gh pr checkout 123 --branch from-fork-123
git diff origin/main...from-fork-123
```

Then push what you read: `git push origin from-fork-123`. Open a pull request from that branch, and merge that one. From the push on, its code runs with your key, and its workflow files with every secret that they name and a token that can write.

A fork can change the workflow file in its own pull request, and then the check runs as the fork wrote it. Turn on [approval for workflow runs from outside contributors](https://docs.github.com/en/actions/how-tos/manage-workflow-runs/approve-runs-from-forks), and read changes to `.github/workflows` before you approve.

## Dependabot

Dependabot's runs get no Actions secrets either. Add the key as a Dependabot secret, or push the change yourself the same way.
