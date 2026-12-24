# Try it on your computer first

You can see the answer before you push anything. You need the lock of step 2 in the [README](../README.md#check-every-pull-request), and git: the version that you compare is a commit.

1. Record the version you have:

   ```sh
   tallylock run --repeat 5 --no-tsa --no-anchor --lock evals/lock.json --import cases-jsonl-v1:results.jsonl -- python evals/run_eval.py
   tallylock score
   tallylock export PLAN --format receipt --out before.json
   ```

   In place of `PLAN` write the ID that `tallylock score` shows. "Exit code 1, from your command" is fine when some cases fail.

2. Make your change and commit it. Give the same three commands again, with the new ID and `after.json`.

3. Compare the two:

   ```sh
   tallylock gate after.json --baseline before.json --no-require-timestamp --name release --comment-md comment.md
   ```

`comment.md` holds the answer, the numbers and the broken cases, as the pull request would show them. Exit code 3 means that the check would fail. To try another change, delete `after.json` and `comment.md` first.

With DeepEval, Inspect AI or promptfoo, the first of the three commands is another one: [EVAL_TOOLS.md](../EVAL_TOOLS.md) has it.
