# The check for promptfoo, DeepEval and Inspect AI

The [README](README.md) shows the check for a script that writes `results.jsonl`. This page has the whole way for [promptfoo](#promptfoo), [DeepEval](#deepeval) and [Inspect AI](#inspect-ai): how to lock your cases, and a workflow file to copy. [Other tools](#other-tools) come at the end. The rest of the README stays true for all of them: what to do when the check is red, required checks, forks and releases.

Every file here lies in the top folder of the repository. If yours lies in another folder, leave it there and write its path wherever this page names the file.

## promptfoo

1. Give each test in `promptfooconfig.yaml` a short `description`. The comment calls the case by that name. Without one it takes the test's variables, so your question stands there. Everybody who can read the repository can read these names.

   ```yaml
   tests:
     - description: refund-after-20-days
       vars: { question: 'Can I get my money back after 20 days?' }
       assert: [{ type: icontains, value: '30 days' }]
   ```

2. Run the eval, lock the list of cases, once, and commit the lock. The eval calls your model here, so this shell needs your key, as for every `promptfoo eval`:

   ```sh
   pip install tallylock
   npm install -g promptfoo@0.128.0
   promptfoo eval --no-cache -o results.json
   tallylock lock new --profile promptfoo-results-v1 --cases-from results.json --name "my cases" --out lock.json
   printf '%s\n' '' results.json .tallylock/ /before.json /after.json /comment.md >> .gitignore
   git add promptfooconfig.yaml lock.json .gitignore && git commit -m "Lock the eval cases"
   ```

3. Try it on your computer before you push, if you like: [the preview](docs/PREVIEW.md), with this as the first of its three commands.

   ```sh
   tallylock run --repeat 5 --no-tsa --no-anchor --lock lock.json --dataset promptfooconfig.yaml --import promptfoo-results-v1:results.json -- promptfoo eval --no-cache -o results.json
   ```

4. Give the repository your key: Settings, "Secrets and variables", "Actions". If it is not called `OPENAI_API_KEY`, change the three places where the workflow says that name. An eval without a key needs neither the first step nor the line with the key in the check's `env`.

5. Save this as `.github/workflows/tallylock.yml`, and merge it into `main`. The push to `main` records the first baseline. When that run is done, every pull request gets an answer. Then make the job `check` a required status check: step 4 of the [README](README.md#check-every-pull-request).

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
      - name: Stop when there is no key
        env:
          KEY: ${{ secrets.OPENAI_API_KEY }}
        run: |
          if [ -z "$KEY" ]; then
            echo "::error title=The eval did not run::This run got no key. Forks and Dependabot get none, so a maintainer has to push their changes to a branch of this repository."
            exit 1
          fi
      - uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1 # v7.0.1
        with:
          fetch-depth: 0
          persist-credentials: false
      - uses: actions/setup-python@6d4fd22b20465ccc0f7354476588e8df7c9ca0e0 # v7.1.0
        with:
          python-version: '3.12'
      - uses: actions/setup-node@8fccf151e3ba8038c300f83b40c8fd1e94f9c5ce # v7.2.0
        with:
          node-version: '24'
      - run: npm install -g promptfoo@0.128.0
      - uses: TriplePassLabs/tallylock-action@278f0da18b11f25fab6db7cec4fc3ed7b9d242b6 # v2.1.7
        env:
          OPENAI_API_KEY: ${{ secrets.OPENAI_API_KEY }}
          PROMPTFOO_DISABLE_TELEMETRY: '1' # else promptfoo sends usage data to its makers
        with:
          lock: lock.json
          command: '["promptfoo", "eval", "--no-cache", "-o", "results.json"]'
          import: promptfoo-results-v1:results.json
          dataset: promptfooconfig.yaml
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
      - uses: TriplePassLabs/tallylock-action/comment@278f0da18b11f25fab6db7cec4fc3ed7b9d242b6 # v2.1.7
        with:
          lock: lock.json
          dataset: promptfooconfig.yaml
          baseline: branch
          check-result: ${{ needs.check.result }}
```

Good to know:

- **Exit code 100.** promptfoo ends with it when a test failed. That is fine here, because only the results count.
- **No cache.** promptfoo keeps answers on disk, and then every run would show the same ones. A file with such answers is refused, so keep `--no-cache`.
- **Its packages.** `npm install -g` fixes the version of promptfoo, but not of the packages below it, and those run next to your key. To fix them too, commit a `package.json` and a `package-lock.json` with promptfoo in them, write `npm ci` in place of `npm install -g`, and begin `command` with `"npx", "promptfoo"`.
- **More runs.** The check runs the whole eval 5 times. [`repeat`](docs/CASES.md#how-many-cases-and-runs) changes that, not promptfoo's own `--repeat`.
- **Your checks.** The `assert` lines are in `promptfooconfig.yaml`, not in the lock. `dataset` names that file, so the first line goes on with "but this pull request changes the check itself" when one does. If the baseline was recorded with another version of the file, the comment says that. A grader in a file of its own belongs in [`check-files`](docs/CASES.md#files-that-are-a-part-of-the-test), in both jobs. Keep your prompts in files of their own, such as `file://prompts/support.txt`. Otherwise every new prompt is called that too.
- **The log.** promptfoo prints a table with the answers. Add `"--no-table"` to `command` if not everybody who can read the repository may see them.
- **Another folder.** The command starts in the top folder of the repository. Add `"-c", "evals/promptfooconfig.yaml"` when the file lies in `evals/`, and write that path in `dataset` too.
- **Two providers or prompts.** Each test then counts once for each of them, as a case of its own. A second one renames every case, so it needs a new lock.
- **Other tests.** When you add, rename or remove tests, delete `lock.json` and give the third and fourth command of step 2 again, in the same pull request. [When your cases change](docs/CASES.md#when-your-cases-change) says what the comment shows then.

## DeepEval

1. Give each test case a `name`, as in `LLMTestCase(name="refund-after-20-days", ...)`. The comment calls the case by it. Everybody who can read the repository can read these names.

2. List the packages of your eval in `requirements.txt`, `deepeval` too. Run the eval, lock the list of cases, once, and commit the lock. If your app or your metrics call a model, this shell needs your key:

   ```sh
   pip install tallylock -r requirements.txt
   deepeval test run test_support.py
   tallylock lock new --profile deepeval-test-run-v2 --cases-from .deepeval/.latest_run_full.json --name "my cases" --out lock.json
   printf '%s\n' '' .deepeval/ __pycache__/ .tallylock/ /before.json /after.json /comment.md >> .gitignore
   git add test_support.py requirements.txt lock.json .gitignore && git commit -m "Lock the eval cases"
   ```

3. Try it on your computer before you push, if you like: [the preview](docs/PREVIEW.md), with this as the first of its three commands.

   ```sh
   tallylock run --repeat 5 --no-tsa --no-anchor --lock lock.json --dataset test_support.py --import deepeval-test-run-v2:.deepeval/.latest_run_full.json -- deepeval test run test_support.py
   ```

4. Give the repository your key: Settings, "Secrets and variables", "Actions". If it is not called `OPENAI_API_KEY`, change the three places where the workflow says that name. An eval without a key needs neither the first step nor the line with the key in the check's `env`.

5. Save this as `.github/workflows/tallylock.yml`, and merge it into `main`. The push to `main` records the first baseline. When that run is done, every pull request gets an answer. Then make the job `check` a required status check: step 4 of the [README](README.md#check-every-pull-request).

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
      - name: Stop when there is no key
        env:
          KEY: ${{ secrets.OPENAI_API_KEY }}
        run: |
          if [ -z "$KEY" ]; then
            echo "::error title=The eval did not run::This run got no key. Forks and Dependabot get none, so a maintainer has to push their changes to a branch of this repository."
            exit 1
          fi
      - uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1 # v7.0.1
        with:
          fetch-depth: 0
          persist-credentials: false
      - uses: actions/setup-python@6d4fd22b20465ccc0f7354476588e8df7c9ca0e0 # v7.1.0
        with:
          python-version: '3.12'
      - run: python -m pip install -r requirements.txt
      - uses: TriplePassLabs/tallylock-action@278f0da18b11f25fab6db7cec4fc3ed7b9d242b6 # v2.1.7
        env:
          OPENAI_API_KEY: ${{ secrets.OPENAI_API_KEY }}
          DEEPEVAL_TELEMETRY_OPT_OUT: 'YES' # else DeepEval sends usage data to its makers
        with:
          lock: lock.json
          command: '["deepeval", "test", "run", "test_support.py"]'
          import: deepeval-test-run-v2:.deepeval/.latest_run_full.json
          dataset: test_support.py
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
      - uses: TriplePassLabs/tallylock-action/comment@278f0da18b11f25fab6db7cec4fc3ed7b9d242b6 # v2.1.7
        with:
          lock: lock.json
          dataset: test_support.py
          baseline: branch
          check-result: ${{ needs.check.result }}
```

Good to know:

- **Exit code 1.** DeepEval ends with it when a test failed. That is fine here, because only the results count.
- **What passes.** A case passes when DeepEval says that it passed. So your metrics and their thresholds decide, and the lock needs no rule.
- **No answer.** A metric without a score, for example because its judge did not answer, makes its case an error. A test that stops before `assert_test` leaves no result. Both count as failed. When a tenth of the results or more are errors, the comment says so first.
- **Your checks.** The metrics and their thresholds are in the test file, not in the lock. `dataset` names that file, so the first line goes on with "but this pull request changes the check itself" when one does. The comment also names the metrics whose thresholds are not the same on both sides. What the test loads from other files, such as a list of cases or the prompt of a judge, belongs in [`check-files`](docs/CASES.md#files-that-are-a-part-of-the-test), in both jobs. Your own prompt does not: keep it in a file of its own.
- **Several test files.** Put them into one folder and write the folder in `command`: `"evals"` in place of `"test_support.py"`. Then leave out `dataset`, and write `check-files: evals/` in both jobs.
- **No cache.** Do not add `-c`. With it, a case that gets the same answer again keeps the score of the last run.
- **The log.** It shows the question and the answer of each test that failed. Add `"--tb=no"` to `command` if not everybody who can read the repository may see them. The reasons that a judge gives stay in DeepEval's table.
- **Other tests.** When you add, rename or remove tests, delete `lock.json` and give the second and third command of step 2 again, in the same pull request. Then commit the new lock. [When your cases change](docs/CASES.md#when-your-cases-change) says what the comment shows then.

## Inspect AI

1. Give every sample an `id`. The comment calls the case by it. Everybody who can read the repository can read these names.

2. Inspect gives each log a new name. So put the eval into a script, `eval.sh`, with your task and your model:

   ```sh
   rm -rf inspect-logs
   inspect eval support.py --model YOUR_MODEL --log-format json --log-dir inspect-logs --no-fail-on-error
   mv inspect-logs/*.json inspect.json
   ```

3. List the packages of your eval in `requirements.txt`: `inspect-ai`, and that of your model's provider. Run the eval, lock the list of cases, once, and commit the lock. The script calls your model here, so this shell needs your key. The rule says which score is a pass, here a right answer of the scorer `includes`:

   ```sh
   pip install tallylock -r requirements.txt
   sh eval.sh
   echo '{"conditions": [{"name": "includes", "source": "any", "test": ">=", "value": "1"}]}' > rule.json
   tallylock lock new --profile inspect-log-v1 --cases-from inspect.json --name "my cases" --pass-rule rule.json --out lock.json
   printf '%s\n' '' inspect.json inspect-logs/ __pycache__/ .tallylock/ /before.json /after.json /comment.md >> .gitignore
   git add support.py eval.sh rule.json requirements.txt lock.json .gitignore && git commit -m "Lock the eval cases"
   ```

4. Try it on your computer before you push, if you like: [the preview](docs/PREVIEW.md), with this as the first of its three commands.

   ```sh
   tallylock run --repeat 5 --no-tsa --no-anchor --lock lock.json --dataset support.py --import inspect-log-v1:inspect.json -- sh eval.sh
   ```

5. Give the repository your key: Settings, "Secrets and variables", "Actions". If it is not called `OPENAI_API_KEY`, change the three places where the workflow says that name. An eval without a key needs neither the first step nor the line with the key in the check's `env`.

6. Save this as `.github/workflows/tallylock.yml`, and merge it into `main`. The push to `main` records the first baseline. When that run is done, every pull request gets an answer. Then make the job `check` a required status check: step 4 of the [README](README.md#check-every-pull-request).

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
      - name: Stop when there is no key
        env:
          KEY: ${{ secrets.OPENAI_API_KEY }}
        run: |
          if [ -z "$KEY" ]; then
            echo "::error title=The eval did not run::This run got no key. Forks and Dependabot get none, so a maintainer has to push their changes to a branch of this repository."
            exit 1
          fi
      - uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1 # v7.0.1
        with:
          fetch-depth: 0
          persist-credentials: false
      - uses: actions/setup-python@6d4fd22b20465ccc0f7354476588e8df7c9ca0e0 # v7.1.0
        with:
          python-version: '3.12'
      - run: python -m pip install -r requirements.txt
      - uses: TriplePassLabs/tallylock-action@278f0da18b11f25fab6db7cec4fc3ed7b9d242b6 # v2.1.7
        env:
          OPENAI_API_KEY: ${{ secrets.OPENAI_API_KEY }}
        with:
          lock: lock.json
          command: '["sh", "eval.sh"]'
          import: inspect-log-v1:inspect.json
          dataset: support.py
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
      - uses: TriplePassLabs/tallylock-action/comment@278f0da18b11f25fab6db7cec4fc3ed7b9d242b6 # v2.1.7
        with:
          lock: lock.json
          dataset: support.py
          baseline: branch
          check-result: ${{ needs.check.result }}
```

Good to know:

- **The exit code.** `inspect eval` ends with 0, also when answers are wrong. When it cannot start, there is no log, and the run counts as failed.
- **Failed samples.** With `--no-fail-on-error` the run goes on when a sample fails. That sample is an error, and counts as failed. When a tenth of the results or more are errors, the comment says so first.
- **Your checks.** The samples and the scorer are in the task file, not in the lock. `dataset` names that file, so the first line goes on with "but this pull request changes the check itself" when one does. What the task loads from other files, such as a list of samples or the prompt of a grader, belongs in [`check-files`](docs/CASES.md#files-that-are-a-part-of-the-test), in both jobs. Your own prompt does not: keep it in a file of its own.
- **One epoch, no cache.** A log with more than one epoch is refused, because the check repeats the eval itself. If your task turns on Inspect's cache for answers, turn it off here.
- **Usage data.** Inspect AI sends none, so there is no switch for it.
- **Other samples.** When you add, rename or remove samples, delete `lock.json` and give the second and fourth command of step 3 again, in the same pull request. Then commit the new lock. [When your cases change](docs/CASES.md#when-your-cases-change) says what the comment shows then.

## Other tools

TallyLock also reads the files of Phoenix, OpenTelemetry, LangSmith and Braintrust. [Import results](https://github.com/TriplePassLabs/tallylock/blob/main/docs/IMPORTS.md) has a part for each: the name of its profile, the file, and the rule that says what passes. Take the workflow of the [README](README.md#check-every-pull-request) and change three things:

1. **The lock.** Lock the cases with that tool's profile and rule, as its part shows. Write the path of the lock in both jobs.
2. **`command`.** It has to run your eval and leave the tool's export in a file. For a tool that keeps its results on a server, that is a script of yours, which runs the eval and then downloads the export. Every run needs a new export: the same one twice is refused.
3. **`import`.** The profile, a colon and that file: `import: phoenix-experiment-v1:experiment.json`. If the profile reads a second file, such as the spans, write it behind a comma.

For any other tool, let a script write `results.jsonl`, as the README shows.
