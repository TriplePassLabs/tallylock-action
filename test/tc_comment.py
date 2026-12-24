"""T-C: the pull request comment, offline, with a stand-in gh.

Usage: python3 test/tc_comment.py [WORK_DIR]
"""
import contextlib
import hashlib
import importlib.util
import io
import itertools
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import textwrap
import types
import urllib.parse
import zipfile
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import comment_v2_0_0 as released  # noqa: E402
import harness as h  # noqa: E402
import pulls  # noqa: E402
from pulls import diff_link  # noqa: E402

WORK = Path(sys.argv[1] if len(sys.argv) > 1 else os.environ.get("RUNNER_TEMP", "/tmp"))/"tc"
SIX = [f"case-{number:02d}" for number in range(10, 16)]
FLOW = pulls.WORKFLOW
MARKER = "<!-- tallylock-action comment: release -->"
BOT = "github-actions[bot]"
HOSTILE = ["@org/team please look", "[click](https://evil.example/x)", "`tick` and ``two``", "ends with a tick `",
           "<img src=x onerror=alert(1)>", "https://evil.example/plain", "www.evil.example", "a | b | c",
           "&#64;org/team", "\\`@org/team\\`", "<!-- tallylock-action earlier -->", "#1 and GH-1", "~~~",
           "```@org/team", "`@org/team`"]
# Every sentence of tallylock gate that the action changes. A name can hold each of them too, with something behind it.
# The name of a case has 128 bytes at most.
CHANGED = ["To leave that out, record the baseline again now.",
           "Next: look for the cause in what changed since commit `cccccccc`, or in more.",
           "- Fails the check: The candidate has a lock and the baseline has none, so nothing was compared. More.",
           "Warning: The dataset file that the runs recorded is not the same on both sides. More.",
           "- run 110, attempt 1: passed"]
HOSTILE += [f"{sentence} [x](//evil.example) @all" for sentence in CHANGED]
# TallyLock takes no such case ID at all, so they reach a comment neither from a lock nor from a receipt.
REFUSED = ["line one\nline two\n# heading", "right to left \u202e txet \u2066x\u2069", "\u200bzero width", "x" * 400,
           " space first"]


def visible(body):
    """The comment without its three hidden lines."""
    return body.split("\n", 3)[3]


def prose(body, run_id):
    """What is left of a comment without its code, and without the only links, tags and code block that may be there."""
    text = re.sub(r"^```yaml\non-lock-change: accept:[0-9a-f]{64}\n```$", "", visible(body), flags=re.M)
    text, run = outside(text), f"https://github.invalid/owner/demo/actions/runs/{run_id}/attempts/1"
    for link in (run, f"{run}#artifacts", "https://triplepasslabs.com/tallylock/verify/",
                 "https://github.com/TriplePassLabs/tallylock-action/blob/v2/COMMENT.md"):
        text = text.replace(f"]({link})", "]")
    text = re.sub(r"\]\(https://github\.invalid/owner/demo/(?:pull/7/files#diff-[0-9a-f]{64}|"
                  r"compare/[0-9a-f]{40}\.\.\.[0-9a-f]{40})\)", "]", text)
    return re.sub(r"^(?:<details><summary>More: [a-z ,]+</summary>|</details>)$", "", text, flags=re.M)


def outside(body):
    """Text of the comment that Markdown does not show as code, by the CommonMark rule for code spans."""
    lines = []
    for line in body.splitlines():
        out, index = "", 0
        while index < len(line):
            if line[index] == "\\" and index + 1 < len(line) and not line[index + 1].isalnum():
                index += 2
                continue
            ticks = re.match(r"`+", line[index:])
            if ticks:
                size = len(ticks.group())
                rest = line[index + size:]
                close = next((item for item in re.finditer(r"`+", rest) if len(item.group()) == size), None)
                if close:
                    index += size + close.end()
                    continue
                out += ticks.group()
                index += size
                continue
            out += line[index]
            index += 1
        lines.append(out)
    return "\n".join(lines)


def load_action():
    spec = importlib.util.spec_from_file_location("tallylock_action", h.ROOT/"scripts"/"tallylock_action.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def life(report, venv):
    """Create, update, re-run, order."""
    project = pulls.Project(WORK, "life", venv)
    topic = project.pull(fail=SIX)
    event = project.pull_event(topic, 90)
    project.check(event)
    result = project.comment(event)
    text = project.comments()[0]["body"] if project.comments() else ""
    first = ["### TallyLock: nothing to compare with yet, so this check is green", "Your 30 cases ran 3 times: ",
             "When this workflow runs on `main`, that run records the baseline for the pull requests after it."]
    shown = visible(text).split("\n\n")
    ok = (result.code == 0 and [*map(str.startswith, shown[:3], first)] == [True] * 3
          and "no receipt" not in text and "release of any kind" not in text)
    report.check("no baseline yet: how the cases did, and which run makes one", ok, f"{result!r} {text}")
    (project.gh/"comments.json").unlink()

    project.record(100)
    base = h.sh(["git", "rev-parse", "main"], cwd=project.repo)
    planted = [{"id": 11, "body": f"{MARKER}\nmine now", "user": {"login": "somebody", "type": "User"}},
               {"id": 12, "body": f"Look: {MARKER}", "user": {"login": BOT, "type": "Bot"}},
               {"id": 13, "body": "<!-- tallylock-action comment: release2 -->\nother gate", "user": {
                   "login": BOT, "type": "Bot"}},
               {"id": 14, "body": f"{MARKER}\nanother app", "user": {"login": "other-app[bot]", "type": "Bot"}}]
    (project.gh/"comments.json").write_text(json.dumps(planted))
    event = project.pull_event(topic, 200)
    red = project.check(event)
    result = project.comment(event)
    now = project.comments()
    body = now[-1]["body"]
    first = visible(body).splitlines()[0]
    ok = (red.code == 3 and result.code == 0 and result.outputs["verdict"] == "blocked"
          and first == "### TallyLock: worse, so this check is red" and body.startswith(MARKER + "\n")
          and body.count("Before (the baseline): the receipt recorded by this repository's own run on `main` at "
                         f"{base[:8]}.") == 1
          and f"This is for commit {topic.head[:8]}, as it would be after the merge into `main`." in body
          and f"\n\nTested on top of `main` at {base[:8]}. The baseline is from run 100, started by a push. " in body
          and "Options that are not the default: `require-timestamp: false`." in body and "Earlier commits" not in body
          and "](https://github.invalid/owner/demo/actions/runs/200/attempts/1)" in body
          and "open [this run](https://github.invalid/owner/demo/actions/runs/200/attempts/1#artifacts), and take the "
          'file from "Artifacts" at the bottom.' in body
          and "- `case-10`" in body and "cannot tell whether the eval itself got easier. [What does" in body
          and result.outputs["comment-url"].endswith(str(now[-1]["id"])))
    report.check("a worse pull request: verdict first, broken cases, baseline commit, links to receipt and run", ok,
                 f"{red!r} {result!r} {body}")
    report.check("comments of other people, of other bots and of another gate are left alone, marker or not",
                 now[:4] == planted and len(now) == 5, json.dumps(now)[:900])
    report.check("the job summary has the same answer", first in result.summary and "- `case-10`" in result.summary,
                 result.summary[:400])
    print("----- the comment -----\n" + body + "\n-----------------------", flush=True)

    # A new push to the pull request: the same comment, updated.
    topic = project.pull(edit=lambda: (project.repo/"notes.txt").write_text("fixed\n"))
    event = project.pull_event(topic, 201)
    project.check(event)
    result = project.comment(event)
    now = project.comments()
    body = now[-1]["body"]
    ok = (result.code == 0 and len(now) == 5
          and visible(body).splitlines()[0] == "### TallyLock: no clear change, so this check is green"
          and f"commit {topic.head[:8]}" in body and "Earlier checks of this commit" not in body
          and "Earlier checks of this pull request: 1, and it was red." in body
          and len(project.calls("POST")) == 2)
    report.check("a new commit updates the same comment instead of adding one", ok, f"{result!r} {body}")

    # A red result, then a re-run of the same run that passes.
    topic = project.pull(edit=lambda: (project.repo/"notes.txt").write_text("flaky\n"))
    event = project.pull_event(topic, 210)
    project.check(event, env={"FIXTURE_FAIL": json.dumps(SIX)})
    project.comment(event)
    event = project.pull_event(topic, 210, attempt=2)
    project.check(event)
    result = project.comment(event)
    body = project.comments()[-1]["body"]
    ok = ("so this check is green" in visible(body).splitlines()[0] and body.count("Earlier checks of this commit") == 1
          and "\n\nEarlier checks of this commit:\n\n- run 210, attempt 1: **failed**\n\n" in body)
    report.check("a re-run that passes keeps the earlier red answer as a line, written once and by the gate", ok,
                 f"{result!r} {body}")

    # Another commit, then back to the red one: the answers for it are still known.
    other = project.pull(edit=lambda: (project.repo/"notes.txt").write_text("in between\n"))
    event = project.pull_event(other, 211)
    project.check(event)
    project.comment(event)
    between = project.comments()[-1]["body"]
    project.head(topic)
    event = project.pull_event(topic, 212)
    project.check(event)
    project.comment(event)
    body = project.comments()[-1]["body"]
    ok = ("Earlier checks of this commit" not in between
          and "- run 210, attempt 1: **failed**\n- run 210, attempt 2: passed\n\n" in body
          and "Earlier checks of this pull request: 4, and 2 were red." in between)
    report.check("going back to an earlier commit brings its earlier answers back", ok, f"{between}\n{body}")

    # Runs that finish out of order, on one commit: 221 is done first, then 220 with a red answer.
    topic = project.pull(edit=lambda: (project.repo/"notes.txt").write_text("order\n"))
    newer, older = project.pull_event(topic, 221), project.pull_event(topic, 220)
    project.check(newer)
    project.comment(newer)
    project.check(older, env={"FIXTURE_FAIL": json.dumps(SIX)})
    result = project.comment(older)
    body = project.comments()[-1]["body"]
    ok = ("worse, so this check is red" in visible(body).splitlines()[0] and "runs/220/attempts/1#artifacts" in body
          and "\n- run 221, attempt 1: passed\n" in body and result.outputs["verdict"] == "blocked")
    report.check("an older run that answers last is shown, and the newer answer stays as a line", ok,
                 f"{result!r} {body}")

    # The head moved while this run was busy.
    before = project.comments()
    newest = project.pull(edit=lambda: (project.repo/"notes.txt").write_text("moved on\n"))
    calls = len(project.calls("PATCH")) + len(project.calls("POST"))
    event = project.pull_event(topic, 230)
    project.check(event)
    result = project.comment(event)
    ok = (result.code == 0 and project.comments() == before and result.outputs["comment-url"] == ""
          and len(project.calls("PATCH")) + len(project.calls("POST")) == calls
          and "another head commit or another base branch than the one checked here" in result.summary)
    report.check("nothing is written when the head is no longer the checked commit", ok, f"{result!r} {result.summary}")
    project.head(newest, base="other")
    result = project.comment(project.pull_event(newest, 231))
    report.check("nothing is written when the base branch is no longer the checked one", result.code == 0
                 and project.comments() == before and "another base branch" in result.summary, repr(result))
    project.head(newest)

    # The check made nothing: the comment must not keep an old answer for the new commit.
    event = project.pull_event(newest, 240)
    crashed = project.check(event, env={"FIXTURE_CRASH": "1"})
    shutil.rmtree(project.base/"artifacts-240", ignore_errors=True)
    result = project.comment(event)
    body = project.comments()[-1]["body"]
    ok = (crashed.failed and result.code == 0 and result.outputs["verdict"] == "error"
          and visible(body).splitlines()[0] == "### TallyLock: no answer, and this check is red"
          and f"commit {newest.head[:8]}" in body)
    report.check("a check that left no receipt gives a comment without an answer", ok, f"{crashed!r} {result!r} {body}")

    # Attempt 2 whose check made no receipt still finds the artifact of attempt 1. Attempt 1 left no comment.
    event = project.pull_event(newest, 250)
    project.check(event)
    event = project.pull_event(newest, 250, attempt=2)
    result = project.comment(event)
    body = project.comments()[-1]["body"]
    ok = ("The receipt is from attempt 1 of this run." in body and "\n- run 240, attempt 1: no answer" in body
          and "- run 250, attempt 1" not in body)
    report.check("a receipt of an earlier attempt is named, and the gate lists the check without an answer", ok,
                 f"{result!r} {body}")
    event = project.pull_event(newest, 250, attempt=4)
    project.check(event)
    result = project.comment(event)
    body = project.comments()[-1]["body"]
    ok = all(f"\n- run 250, attempt {number}: {word}" in body for number, word in (
        (1, "no answer"), (2, "**failed**\n"), (3, "no answer"))) and body.count(": no answer") == 3
    report.check("attempts of this run that left nothing in the comment are listed too", ok, f"{result!r} {body}")

    # A person with write access edits the comment: the bot's next edit hides that on GitHub, so the comment says it.
    edited = "Somebody else edited this comment, so earlier answers may be missing or changed."

    def edit_by(login, change=lambda text: text):
        now = project.comments()
        now[-1]["body"], now[-1]["editor"] = change(now[-1]["body"]), login
        (project.gh/"comments.json").write_text(json.dumps(now))
    unedited = body
    edit_by("somebody", lambda text: re.sub(r"; [0-9.]+ [0-9a-f]{40} blocked [a-z-]+", "", text))
    event = project.pull_event(newest, 260)
    project.check(event)
    result = project.comment(event)
    body = project.comments()[-1]["body"]
    report.check("an answer removed by hand: the comment says that somebody else edited it", result.code == 0
                 and edited in body and edited not in unedited and len(project.comments()) == 5, f"{result!r} {body}")
    result = project.comment(project.pull_event(newest, 261))
    report.check("and it still says so after the action's own next edit", edited in project.comments()[-1]["body"],
                 f"{result!r}")
    edit_by(BOT, lambda text: text.replace("answers: dropped=", "answers: dropped=x"))
    event = project.pull_event(newest, 262)
    project.check(event)
    result = project.comment(event)
    body = project.comments()[-1]["body"]
    report.check("a hidden line that cannot be read counts as edited", result.code == 0
                 and len(project.comments()) == 5 and "Earlier checks" not in body and edited in body,
                 f"{result!r} {body}")

    # Green on a branch whose baseline is weak, then the pull request gets another base branch.
    h.sh(["git", "branch", "-q", "release/1.x", "main"], cwd=project.repo)
    h.sh(["git", "push", "-q", f"file://{project.bare}", "release/1.x"], cwd=project.repo)
    project.record(270, ref="refs/heads/release/1.x", env={"FIXTURE_FAIL": json.dumps(SIX)})
    topic = project.pull(into="release/1.x", fail=SIX)
    event = project.pull_event(topic, 271)
    project.check(event)
    project.comment(event)
    first = project.comments()[-1]["body"]
    topic.base = "main"
    project.head(topic)
    for attempt in (1, 2):
        event = project.pull_event(topic, 272, attempt=attempt)
        project.check(event)
        result = project.comment(event)
    body, line = project.comments()[-1]["body"], visible(first).splitlines()[0]
    report.check("an earlier check against another base branch says so, and one against this branch does not",
                 "no clear change" in line and "this check is green" in line
                 and visible(body).startswith("### TallyLock: worse, so this check is red\n")
                 and "\n\nEarlier checks of this commit:\n\n- run 271, attempt 1, against `release/1.x`: passed\n"
                 "- run 272, attempt 1: **failed**\n\n" in body, f"{first} {result!r} {body}")

    # A second workflow file, copied from the first one, whose check has the same name.
    project.keep("comments.json", planted)
    flow = project.repo/".github"/"workflows"/"prices.yml"
    topic = project.pull(edit=lambda: (project.workflow(), flow.write_text(STEPS)))
    said = ("\n\nTwo workflow files use the name `release` for a TallyLock check: `prices.yml` and `tallylock.yml`. "
            "Give each a name of its own: the input `name`, in the step of the check and in the step of its comment."
            f"\n\nThis is for commit {topic.head[:8]}, ")
    shown = []
    for run_id, name in ((280, "tallylock.yml"), (281, "prices.yml"), (282, "tallylock.yml")):
        event = {**project.pull_event(topic, run_id),
                 "GITHUB_WORKFLOW_REF": f"owner/demo/.github/workflows/{name}@refs/pull/7/merge"}
        project.check(event)
        project.comment(event)
        now = project.comments()
        shown.append((len(now), [said in item["body"] for item in now[4:]], [
            f"/runs/{number}/attempts/1)" in now[-1]["body"] for number in (280, 281, 282)]))
    report.check("a second workflow file with the same name of the check has a comment of its own, and each of the two "
                 "says so from the start", shown == [
                     (5, [True], [True, False, False]), (6, [True, True], [False, True, False]),
                     (6, [True, True], [False, True, False])] and f"/runs/282/attempts/1)" in now[4]["body"],
                 f"{shown} {[item['body'] for item in now[4:]]}")

    # The first check gets a name of its own. The other one goes on in its own comment, though that is the newer one.
    def answered(topic, *runs):
        """These checks one after the other, each (run ID, workflow file, name): the comments after the last one."""
        for run_id, file, name in runs:
            event = {**project.pull_event(topic, run_id),
                     "GITHUB_WORKFLOW_REF": f"owner/demo/.github/workflows/{file}@refs/pull/7/merge"}
            project.check(event, {"name": name})
            project.comment(event, {"name": name})
        return [item["body"] for item in project.comments()]
    named = STEPS.replace("          lock:", "          name: tone\n          lock:")
    topic = project.pull(edit=lambda: (project.workflow(named), flow.write_text(STEPS)))
    was, now = [item["body"] for item in now], answered(topic, (283, "prices.yml", "release"))
    said = ("### TallyLock: this comment is out of date\n\n`tallylock.yml` has no check with the name `release` any "
            "more. The newest answers stand in the other comments.\n\nEarlier checks of this pull request: 2, and both "
            "were green.\n")
    report.check("a check writes into its own comment, and one that no check writes any more says so", len(now) == 6
                 and now[:4] == was[:4] and now[4] == "\n".join([*was[4].split("\n")[:3], said])
                 and f"/runs/283/attempts/1)" in now[5] and "Two workflow files" not in now[5]
                 and "\n\nEarlier checks of this pull request: 1, and it was green.\n" in now[5], f"{now[4:]}")
    writes = len(project.calls("PATCH"))
    later = answered(topic, (284, "prices.yml", "release"), (285, "tallylock.yml", "tone"))
    report.check("the next check does not write it again, and the first one has a comment with its new name", len(
        later) == 7 and len(project.calls("PATCH")) == writes + 1 and later[4] == now[4]
                 and "/runs/284/attempts/1)" in later[5] and "### TallyLock (tone): " in later[6], f"{later[4:]}")
    topic = project.pull(edit=lambda: (project.workflow(STEPS), flow.write_text(STEPS)))
    later = answered(topic, (286, "tallylock.yml", "release"))
    # The only workflow file gives its check another name.
    project.keep("comments.json", planted)
    old = answered(project.pull(edit=lambda: project.workflow(STEPS)), (287, "tallylock.yml", "release"))[-1]
    now = answered(project.pull(edit=lambda: project.workflow(named)), (288, "tallylock.yml", "tone"))
    report.check("the check of the only workflow file gets another name: its old comment says that it is out of date",
                 len(now) == 6 and now[4] == "\n".join([*old.split("\n")[:3], said.replace(
                     "2, and both were green", "1, and it was green")]) and "/runs/288/attempts/1)" in now[5]
                 and "### TallyLock (tone): " in now[5] and "out of date" not in now[5], f"{now[4:]}")
    report.check("with its old name it goes on in the comment that was out of date", len(later) == 7
                 and "/runs/286/attempts/1)" in later[4] and "out of date" not in later[4]
                 and "\n\nEarlier checks of this pull request: 2, and both were green.\n" in later[4], f"{later[4:]}")


def review(report, venv):
    """What the design review asked for: the comment never says better or no clear change without its limits."""
    project = pulls.Project(WORK, "review", venv)
    note, moved = project.repo/"notes.txt", project.repo/"evals"/"lock.json"
    first = project.commit("the workflow", edit=project.workflow)
    project.record(500)

    def shown(pull, run_id, inputs=None, checked=None):
        (project.gh/"comments.json").unlink(missing_ok=True)
        event = project.pull_event(pull, run_id)
        project.check(event, checked)
        result = project.comment(event, inputs)
        body = project.comments()[-1]["body"] if project.comments() else result.log[-900:]
        return result, visible(body).splitlines()[0], body

    topic = project.pull(edit=lambda: project.workflow("name: Mine\n"))
    result, line, body = shown(topic, 501)
    itself = "this pull request changes the check itself"
    report.check("a pull request that changes the workflow file: the first line goes on with that, and the next one "
                 "links to the change",
                 line == f"### TallyLock: no clear change, so this check is green, but {itself}"
                 and visible(body).splitlines()[2] == "This pull request changes "
                 f"{diff_link(FLOW, 'the workflow file')}. Look at that change first: it decides what this check can "
                 "say.",
                 f"{result!r} {body}")
    topic = project.pull(edit=lambda: project.workflow("name: Mine\n"), fail=SIX)
    result, line, body = shown(topic, 502)
    report.check("and next to worse", line == f"### TallyLock: worse, so this check is red, and {itself}",
                 f"{result!r} {body}")
    other = project.repo/".github"/"actions"/"mine"/"action.yml"
    topic = project.pull(edit=lambda: (other.parent.mkdir(parents=True), other.write_text("name: Mine\n")))
    result, line, body = shown(topic, 503)
    fold = body.partition("<details>")[2]
    report.check("a file under .github that this workflow does not use is named in the fold", line == "### TallyLock: "
                 "no clear change, so this check is green" and "\n\nThis pull request also changes "
                 f"{diff_link('.github/actions/mine/action.yml')}, which this check's workflow file does not name.\n\n"
                 in fold, f"{result!r} {body}")

    # Files that can be a part of the test: those of check-files, and what the command tells. The comment job reads the
    # command in the receipt, because it has no such input.
    run_eval, judge = project.repo/"evals"/"run_eval.py", project.repo/"judges"/"judge.py"
    asked = {"check-files": "judges/judg?.py\ngone/**"}
    topic = project.pull(edit=lambda: (judge.parent.mkdir(), judge.write_text("# new\n"),
                                       run_eval.write_text(f"{run_eval.read_text()}\n")))
    result, line, body = shown(topic, 511, asked, asked)
    summary = Path(project.base/"job-511-1-check"/"tallylock"/"check-release"/"summary.md").read_text()
    said = (f"This pull request changes {diff_link('evals/run_eval.py')} and {diff_link('judges/judge.py')}, which can "
            "be parts of the test. If the test got easier there, the numbers below cannot show it. Look at those "
            "changes before you merge.",
            "No file matches `gone/**` of the input check-files, so a change there would not "
            "show.")
    may = "but this pull request may change the test itself"
    report.check("a file of check-files and the one that the command runs: the first line says that the test may have "
                 "changed, and the next line links to both", result.code == 0
                 and line == f"### TallyLock: no clear change, so this check is green, {may}"
                 and visible(body).split("\n\n")[1:3] == [*said] and " itself got easier. [What does" in body
                 and summary.startswith(f"## TallyLock release check: passed, no clear change, {may}.\n"),
                 f"{result!r} {summary[:300]} {body}")
    # A red answer first says what is wrong and what to do next. Its first line stays short.
    weak = project.pull(fail=SIX, edit=lambda: run_eval.write_text(f"{run_eval.read_text()}\n"))
    result, line, body = shown(weak, 512)
    parts = visible(body).split("\n\n")
    after = [number for number, part in enumerate(parts) if part.startswith("Next: ")]
    newest = h.sh(["git", "rev-parse", "main"], cwd=project.repo)
    link = f"[what changed since commit {newest[:8]}](https://github.invalid/owner/demo/compare/{newest}...{weak.head})"
    report.check("next to worse, a changed test stands after the next step, and that step links to what changed since "
                 "the baseline", result.code == 0 and line == "### TallyLock: worse, so this check is red"
                 and len(after) == 1 and parts[after[0]].startswith(f"Next: look for the cause in {link}, or in ")
                 and parts[after[0] + 1] == f"This pull request changes {diff_link('evals/run_eval.py')}, which can be "
                 "a part of the test. If the test got easier there, the numbers cannot show it. Look at that change "
                 "before you merge." and body.count("run_eval.py`") == 1, f"{result!r} {body}")

    # What the pull request changes comes from the tested commit, whatever GitHub says about its files now.
    renamed = project.pull(edit=lambda: moved.rename(moved.with_name("old.json")))
    event = project.pull_event(renamed, 504)
    result = project.comment(event)
    changed = [project.kept_state("comment", 504)["changed"]]
    names = project.repo/"evals"/"names.json"
    many = project.pull(edit=lambda: ([(project.repo/f"{number}.md").write_text("x") for number in range(3100)],
                                      names.write_text(names.read_text() + "\n")))
    project.head(renamed)
    project.comment(project.pull_event(many, 505), {"dataset": "evals/names.json"})
    changed.append(project.kept_state("comment", 505)["changed"])
    report.check("a lock that was renamed away is named, and a test set among 3,101 files, after a newer push too",
                 changed == [["the lock"], ["the test set"]], f"{result!r} {changed}")

    topic = project.pull(edit=lambda: note.write_text("one\n"))
    options = {"min-detectable": "0.5", "on-unclear": "block"}
    result, line, body = shown(topic, 506, options, options)
    report.check("every option that is not the default is printed", "no clear change" in line
                 and "Options that are not the default: `require-timestamp: false`, `on-unclear: block`.\n" in body
                 and "\n</details>\n\nLooser than the default: `min-detectable: 0.5`.\n\nThis is for commit" in body,
                 f"{result!r} {body}")

    # What GitHub says about the check job counts as much as this job's own answer.
    def ended(result, run_id, pull=topic, label="ended"):
        (project.gh/"comments.json").unlink(missing_ok=True)
        done = project.comment(project.pull_event(pull, run_id), {"check-result": result}, label=label)
        body = project.comments()[-1]["body"] if project.comments() else ""
        return done, visible(body).splitlines()[0] if body else "", body
    project.check(project.pull_event(topic, 507))
    result, line, body = ended("failure", 507)
    ok = (line == "### TallyLock: no clear change, but this check is red"
          and "GitHub says that the check job ended as failure, and this comparison does not show why." in body
          and result.outputs["verdict"] == "blocked"
          and f" edited=0; 507.1 {topic.head} blocked no-clear-change -->\n<!-- tallylock-action bases: 507.1 main; "
          "workflow .github%2Fworkflows%2Ftallylock.yml -->" in body)
    report.check("the check failed for a reason this job does not see: the comment never says that it passed", ok,
                 f"{result!r} {body}")
    result, line, body = ended("cancelled", 507, label="cancelled")
    report.check("nor when the check was cancelled",
                 line == "### TallyLock: no clear change, but this check was cancelled"
                 and "ended as cancelled" in body, f"{result!r} {body}")
    broken = project.pull(fail=SIX)
    project.check(project.pull_event(broken, 508))
    result, line, body = ended("success", 508, broken)
    ok = (line == "### TallyLock: worse, but this check is green"
          and "Find out why before you merge." in body and result.outputs["verdict"] == "blocked")
    report.check("a green check that this comparison does not confirm is said in the first line", ok,
                 f"{result!r} {body}")
    result, line, body = ended("success", 509, broken)
    report.check("a green check without a receipt gives no answer, and the comment says that the job passed",
                 line == "### TallyLock: no answer, but this check is green"
                 and result.outputs["verdict"] == "error", f"{result!r} {body}")
    for value in ("", "neutral"):
        result, line, body = ended(value, 510)
        report.check(f"check-result: {value or 'left out'} is refused (exit 2)", result.code == 2 and not body
                     and "needs.check.result" in result.log, f"{result!r} {body}")

    # The base branch itself got worse, and two commits later nothing was recorded. The newer one changes the eval.
    worse = project.commit("six cases break on main", fail=SIX)
    project.record(520)
    project.commit("not recorded", edit=lambda: run_eval.write_text(f"{run_eval.read_text()}\n"))
    topic = project.pull(fail=[])
    result, line, body = shown(topic, 521)
    old = "`main` itself got worse earlier, and it was compared with an older run of `main`"
    since, parts = "The test itself may have changed since then.", visible(body).split("\n\n")
    report.check("better than a weak push says so in the first line, and the gate's own table stays as it is",
                 line == f"### TallyLock: better, so this check is green, but {old}" and "| better |" in body
                 and parts[1] == since, f"{result!r} {body}")
    report.check("a test that somebody else changed after the baseline is named, but not as this pull request's",
                 parts[2] == "`evals/run_eval.py` changed after the baseline, outside this pull request. So the two "
                 "sides may not have had the same test.", body)
    kept = json.loads(project.files_of(520)["tallylock-release-gate.json"])["action"]["branch_state"]
    report.check("what broke with that push is in its report, and the comment names five of the six cases and links to "
                 "the commit", kept == {"state": "worse", "commit": first, "broke": SIX, "more": 0} and parts[3]
                 == f"`main` got worse with [{worse[:8]}](https://github.invalid/owner/demo/commit/{worse}): "
                 f"{', '.join(f'`{name}`' for name in SIX[:5])} and 1 more case broke there.", f"{kept} {body}")
    # As many cases break as are mended: the gate's longer first line stays whole, in the comment and the summary.
    swapped = project.pull(fail=[f"case-{number:02d}" for number in range(20, 26)])
    result, line, body = shown(swapped, 523)
    summary = Path(project.base/"job-523-1-check"/"tallylock"/"check-release"/"summary.md").read_text()
    words = "no clear change overall, but 6 cases broke"
    report.check("cases that broke while the average stayed are said in the first line",
                 line == f"### TallyLock: {words}, and this check is green, and {old}" and "- `case-20`" in body
                 and summary.startswith(f"## TallyLock release check: passed, {words}, and {old}.\n\n{since}\n")
                 and f"; 523.1 {swapped.head} pass no-clear-change-overall -->" in body
                 and result.outputs["verdict"] == "pass", f"{result!r} {summary[:200]} {body}")
    # GitHub no longer has any run of main: the check and the comment block, and both say what to do.
    project.forget(500, 520)
    project.head(topic)
    result, line, body = shown(topic, 522)
    report.check("no baseline that GitHub still holds: blocked, and the comment says what to do", line
                 == "### TallyLock: not compared, so this check is red"
                 and "- Fails the check: GitHub holds no baseline of the base branch" in body
                 and "Actions, Run workflow" in body and "There is no receipt recorded by" not in body
                 and "first baseline" not in body and result.outputs["verdict"] == "blocked",
                 f"{result!r} {body}")

    disagree(report, venv)
    stays_broken(report, venv)

    # A merge queue, and inputs that do not match a check.
    calls = len((project.gh/"calls.log").read_text().splitlines())
    result = project.comment(project.group_event(topic.head, 530))
    ok = (result.code == 0 and "no comment to write" in result.summary and not result.failed
          and len((project.gh/"calls.log").read_text().splitlines()) == calls)
    report.check("in a merge queue the comment job succeeds and does nothing", ok, f"{result!r} {result.summary}")
    result = project.comment(project.pull_event(topic, 531), {"lock": ""})
    report.check("comment without a lock or score-direction is refused (exit 2)", result.code == 2
                 and "same lock or the same score-direction" in result.log, repr(result))
    project.keep("faults.json", [{"call": "GET actions/runs/", "error": "gh: Resource not accessible by integration "
                                  "(HTTP 403)", "times": 9}])
    result = project.comment(project.pull_event(topic, 532))
    body = project.comments()[-1]["body"]
    report.check("when the runs of main cannot be read there is no answer (exit 2)", result.code == 2
                 and "no answer" in visible(body).splitlines()[0], f"{result!r} {body}")
    # with_renewal() takes the place of one sentence of the gate, and COMMENT.md explains the one before it.
    program = ("from tallylock import gatewords; print(gatewords._older({'baseline_days_older': 45, 'compare': "
               "{'same_plan': False}}, '.', ''))")
    said = subprocess.run([venv/"bin"/"python", "-c", program], capture_output=True, text=True)
    fact, _, advice = said.stdout.partition(". ")
    report.check("the gate ends its words about an old baseline with the advice that this action replaces",
                 advice == f"{RECORD_AGAIN}\n", f"{said}")
    report.check("COMMENT.md explains those words as the gate says them",
                 (h.ROOT/"COMMENT.md").read_text().count(f'\n- "{fact}": ') == 1, f"{said}")


def asks_services(report, action):
    """Who is asked for a timestamp, when, and for how long. Without anchor: true the run itself has asked nobody. One
    answer is enough. Only a timestamp that is required is asked for again, and the state remembers what the services
    did."""
    calls, waits, answers, real = [], [], [], (action.tallylock_json, action.time)

    def asked(tool, args):
        calls.append(args)
        states = answers.pop(0) if answers else ["failed"]
        return (0, {"plans": [{"instant": {"state": "pending", "tsas": [{"state": state} for state in states]}}]}
                ) if states is not None else (2, {"code": 2, "error": "the services are not valid"})
    action.tallylock_json, action.time = asked, types.SimpleNamespace(sleep=waits.append)

    class Kept(dict):
        def load(self):
            return self
    two = ["https://one.example/tsr", "https://two.example"]
    try:
        for case, urls, needed, run, answers, waited, kept in (
                ("at once, and once when one service answers", [], True, [], [["failed", "stamped"]], [0],
                 ["failed", "stamped"]),
                ("the user's services, until one answers", two, True, [],
                 [["failed", "failed"], ["pending", "stamped"]], [0, 10], ["pending", "stamped"]),
                ("four times at most when a timestamp is required", [], True, [], [["failed"]] * 3 + [["pending"]],
                 [0, 10, 30, 90], ["pending"]),
                ("again when the run itself got none and one is required", [], True, ["failed"], [["unchanged"]], [0],
                 ["unchanged"]),
                ("once when none is required", [], False, [], [["failed", "failed"]], [0], ["failed", "failed"]),
                ("nobody after the run itself when none is required", [], False, ["failed", "pending"], [], [],
                 ["failed", "pending"]),
                ("nobody when the run has one", [], True, ["stamped", "pending"], [], [], ["stamped", "pending"]),
                ("nothing more when TallyLock refuses the list", two, False, [], [None], [0], [])):
            calls.clear(), waits.clear()
            state = Kept(tallylock="tallylock", plan_id="a" * 64, stamps=run, inputs={
                "require_timestamp": needed, "tsa": True, "tsa_urls": urls, "version": "0.3.2"})
            action.check_timestamp(state)
            wanted = ["refresh", "--plan", "a" * 64, *(item for url in urls for item in ("--tsa", url)), "--wait",
                      "30" if needed else "10"]
            report.check(f"a timestamp: the action asks {case}", waits == waited and calls == [wanted] * len(waited)
                         and state["stamps"] == kept, f"{waits} {calls} {state['stamps']}")
        calls.clear()
        action.check_timestamp(Kept(tallylock="tallylock", plan_id="a" * 64, stamps=[], inputs={
            "require_timestamp": True, "tsa": False, "tsa_urls": [], "version": "0.3.2"}))
        report.check("a timestamp: tsa: false asks nobody", calls == [], str(calls))
        for version, limit in (("0.3.0", []), ("0.3.1", []), ("0.3.2", ["--wait", "10"]), ("0.4.0b1", ["--wait", "10"]),
                               ("0.3.10", ["--wait", "10"])):
            calls.clear()
            action.check_timestamp(Kept(tallylock="tallylock", plan_id="a" * 64, stamps=[], inputs={
                "require_timestamp": False, "tsa": True, "tsa_urls": [], "version": version}))
            report.check(f"a timestamp: TallyLock {version} is {'' if limit else 'not '}told how long to wait",
                         calls == [["refresh", "--plan", "a" * 64, *limit]], str(calls))
    finally:
        action.tallylock_json, action.time = real
    order = ["0.3.0b1", "0.3.0", "0.3.2", "0.3.9", "0.3.10rc1", "0.3.10", "0.3.11", "0.4.0"]
    report.check("TallyLock 0.3.10 is newer than 0.3.9", sorted(reversed(order), key=action.version_key) == order)
    known = sorted((path.stem.removeprefix("tallylock-") for path in (h.ROOT/"requirements").glob("tallylock-*.txt")),
                   key=action.version_key)
    found = action.requirements_file("")[0]
    report.check("without tallylock-version the check takes the newest of them", found == known[-1]
                 and h.requirements()[-1].stem == f"tallylock-{found}", f"{found} {known}")
    found = [action.stamps_of(value) for value in (
        {"instant": {"state": "pending", "tsas": [{"state": "stamped"}, {"state": "pending"}]}},
        {"instant": {"state": "failed", "tsas": []}}, {"instant": {"state": "not_requested"}}, {"instant": None},
        {}, None, {"instant": {"tsas": [None, {"state": "failed"}]}})]
    report.check("what a report says about each service", found == [["stamped", "pending"], [], [], [], [], [],
                                                                    ["failed"]], str(found))


def other_bases(report, action, commit):
    """An earlier check of the same commit against another base branch says so in tallylock gate's list."""
    names = {"main": "main", "release/1.x": "release%2F1.x", "a-->b": "a--%3Eb", "a`b": "a%60b", "é;x": "%C3%A9%3Bx"}
    report.check("the hidden line holds the name of a base branch as letters, digits, _.-~ and %XX", all(
        action.base_word(f"refs/heads/{name}") == word for name, word in names.items()), str(names))
    # The third answer is one that v2.0.0 wrote.
    body, os.environ["GITHUB_RUN_ID"] = None, "9"
    for number, name in enumerate(("main", "release/1.x", None, "a`b"), 1):
        answer = (number, 1, commit, "pass", "better", name and action.base_word(f"refs/heads/{name}"))
        body = action.compose("release", "text\n", answer, body, False)
    lines, listed = body.split("\n"), action.earlier_checks(body, commit)
    report.check("an answer keeps its base branch, and one that v2.0.0 wrote has none", listed == [
        [1, 1, "pass", "main"], [2, 1, "pass", "release%2F1.x"], [3, 1, "pass", None], [4, 1, "pass", "a%60b"]]
        and lines[2] == "<!-- tallylock-action bases: 1.1 main; 2.1 release%2F1.x; 4.1 a%60b -->", f"{listed} {body}")
    for third, base in (("1.1 main; 2.1 x -->", "main"), ("1.1 ma<in; 2.1 x -->", None), (" -->", None),
                        ("1.1 main; 2.1 x", None)):
        found = action.read_answers("\n".join([*lines[:2], f"<!-- tallylock-action bases: {third}", *lines[3:]]))
        report.check(f"a line of base branches that ends with {third!r} costs no answer", len(found["answers"]) == 4
                     and found["answers"][0][5] == base and not found["edited"], str(found))
    text = ("The text.\n\nEarlier checks of this commit:\n\n- run 1, attempt 1: passed\n- run 2, attempt 1{}: "
            "**failed**\n- run 3, attempt 1: passed\n- run 4, attempt 1{}: passed\n\n- `- run 2, attempt 1: `\n")
    path = WORK/"list.md"
    path.write_text(text.format("", ""))
    action.name_bases(path, listed, "refs/heads/main")
    report.check("the list names the base branch of a check that had another one, as code", path.read_text()
                 == text.format(", against `release/1.x`", ", against ``a`b``"), path.read_text())
    os.environ["GITHUB_RUN_ID"] = "500"


def both_versions(report, action, commit):
    """v2.0.0 and this version answer on one pull request in turn. No answer may get lost, and neither may take the
    other's lines for an edit by somebody else."""
    one, two, three = ((number, 1, commit, "pass", "better") for number in (1, 2, 3))
    clean = {"dropped": (0, 0), "edited": False}
    body, os.environ["GITHUB_RUN_ID"] = None, "9"
    for answer, name in ((one, "main"), (two, "release/1.x")):
        answer = (*answer, action.base_word(f"refs/heads/{name}"))
        body = action.compose("release", "text\n", answer, body, False)
    report.check("v2.0.0 reads every answer of this version", released.read_answers(body) == {
        **clean, "answers": [one, two]}, f"{released.read_answers(body)} {body}")
    body = released.compose("release", "text\n", three, body, False, True)
    found = action.read_answers(body)
    report.check("this version reads every answer that v2.0.0 left, and none has a base branch any more", found == {
        **clean, "answers": [(*answer, None) for answer in (one, two, three)]} and body.split("\n", 2)[2] == "text\n",
        f"{found} {body}")
    body = action.compose("release", "text\n", (4, 1, commit, "pass", "better", "main"), body, False)
    listed = action.earlier_checks(body, commit)
    report.check("and gives its own next answer one", listed == [[1, 1, "pass", None], [2, 1, "pass", None],
                 [3, 1, "pass", None], [4, 1, "pass", "main"]] and visible(body)
                 == "text\n\nEarlier checks of this pull request: 4, and all were green.\n", f"{listed} {body}")
    os.environ["GITHUB_RUN_ID"] = "500"


def longest_comment(report, action):
    """The most that the hidden lines can hold: 100 answers with the longest run IDs, commits and names. GitHub refuses
    a comment that is too long, so the line of base branches gives way, and never a visible text."""
    commit, limit, body, real = "a" * 64, 65536, None, (action.comment_call, action.edited_by_other)
    os.environ["GITHUB_RUN_ATTEMPT"] = "9999"
    for number in range(100):
        answer = (10**19 + number, 9999, commit, "blocked", "w" * 24, f"{number:064}")
        os.environ["GITHUB_RUN_ID"] = str(answer[0])
        body = action.compose("release", "", answer, body, False)
    count = visible(body)
    room, listed, given = limit - len(body), action.earlier_checks(body, commit), action.read_answers(body)["answers"]
    report.check("the longest hidden lines leave room for the gate's longest text", room > action.GATE_TEXT_LIMIT
                 and count.startswith("\nEarlier checks of this pull request: 100, and 99 were red.")
                 and len(given) == 100, f"{room} {body[:900]}")
    own = {"id": 6, "user": {"login": BOT, "type": "Bot"}}

    def call(st, token, method, path, *flags, body=None):
        if method == "PATCH" and len(body) <= limit:
            written.append(body)
            return own.update(body=body) or own
        if path == "pulls/7":
            return {"head": {"sha": commit}, "base": {"ref": "main"}}
        return None if method != "GET" else own if path == "issues/comments/6" else [[own]]
    action.comment_call, action.edited_by_other = call, lambda *args: False
    try:
        for size, kept in ((room, True), (room + 1, False), (action.GATE_TEXT_LIMIT + 5000, False)):
            text, written = "x" * size, []
            own["body"] = body
            done = action.post_once(None, "", "release", {"number": 7, "head": commit, "base_ref": "refs/heads/main"},
                                    answer, text, listed)
            found = action.read_answers(own["body"])
            ok = (done == ("posted", own, []) and len(written) == 1 and own["body"].endswith(f" -->\n{text}{count}")
                  and own["body"].count("\n") == 4 + kept and not found["edited"]
                  and found["answers"] == [(*item[:5], item[5] if kept else None) for item in given])
            report.check(f"a text of {size} characters is posted whole, with{'' if kept else 'out'} the base branches",
                         ok, f"{done and done[0]} {len(written)} {len(own['body'])} {own['body'][:300]}")
    finally:
        action.comment_call, action.edited_by_other = real
        os.environ.update({"GITHUB_RUN_ID": "500", "GITHUB_RUN_ATTEMPT": "1"})


def own_states(report, action):
    """What a run on the base branch says of itself, from its comparison with the baseline before its commit, that with
    another run of its commit, and what the other run said of itself. And which run of a commit stands first."""
    one, two, gate_run, kept = "a" * 40, "b" * 40, action.gate_run, {}

    class Kept:
        def update(self, **values):
            kept.update(values)

    def answer(*args):
        claim = args[5]["says"]
        codes = {"open": ["claim_unclear", "runs_disagree"], "lock": ["lock_changed"]}.get(claim, [])
        found = {"claims": {"pass_rate": {"open": "unclear", "noise": "unclear", "lock": "not_compared"}.get(
            claim, claim)}, "reasons": [{"code": code} for code in codes]}
        return subprocess.CompletedProcess([], 0, json.dumps(found).encode(), b"")
    first, gone = ({"kind": "branch_missing", "reason": reason} for reason in (None, "baseline_expired"))
    action.gate_run = answer
    for older, same, theirs, state, commit in (
            ("not_worse", None, None, "fine", one), ("noise", None, None, "fine", one),
            ("open", None, None, "unknown", one), ("worse", None, None, "worse", one),
            ("not_worse", "not_worse", "worse", "fine", one), ("not_worse", "worse", "fine", "worse", two),
            ("not_worse", "open", "fine", "unknown", two), ("open", "not_worse", "fine", "unknown", one),
            ("open", "open", "fine", "unknown", one), ("open", "open", "worse", "worse", two),
            ("open", "not_worse", "worse", "worse", two), ("worse", "open", "fine", "worse", one),
            (first, None, None, "first", None), (gone, None, None, "unknown", None),
            (first, "not_worse", "first", "first", two), (gone, "not_worse", "fine", "fine", two),
            (gone, "not_worse", "unknown", "unknown", None), (gone, "open", "worse", "worse", two),
            (gone, "open", "fine", "unknown", two),
            ("lock", None, None, "first", None), ("lock", "not_worse", "first", "first", two),
            ("lock", "worse", "fine", "worse", two), ("lock", "open", "fine", "unknown", two),
            ("not_compared", None, None, "unknown", one),
            ({"kind": "unknown"}, "not_worse", "fine", "unknown", None),
            ("not_worse", {"kind": "unknown"}, None, "unknown", None)):
        before = [older if isinstance(older, dict) else {"kind": "branch", "commit": one, "says": older},
                  same if isinstance(same, dict) or not same else
                  {"kind": "branch", "commit": two, "says": same, "state": theirs}]
        kept.clear()
        found = action.push_state(Kept(), {"inputs": {"name": "release"}, "before": before, "tallylock": "",
                                           "receipt": "", "candidate": one}, {})
        report.check(f"a run on main: {older} next to the commit before, {same} next to a run that said {theirs}",
                     found == {"state": state, "commit": commit}
                     and ("new_lock" in kept) == (older == "lock" and not same), f"{found} {kept}")
    # The names of what broke there, for the comments after it.
    names = [f"case-{number}" for number in range(50)]

    def report_of(count=2, sure=True, worse=("pass_rate",), code="claim_worse", none=0, **side):
        return {"claims": {claim: "worse" if claim in worse else "not_worse" for claim in action.CLAIMS},
                "reasons": [{"code": code}], "compare": {
                    "error_results": {"baseline": {"errors": 3, "missing": 3}, "candidate": side},
                    "pass_rate": {"no_result": none, "broken": {"count": count, "cases": names[:count],
                                                                "significant": sure}}}}
    action.gate_run = lambda *args: subprocess.CompletedProcess([], 0, json.dumps(args[5]["says"]).encode(), b"")
    fine, two_names = report_of(0, False, ()), {"broke": names[:2], "more": 0}
    for what, older, same, wanted in (
            ("two cases", report_of(), None, two_names),
            ("five cases", report_of(5), None, {"broke": names[:5], "more": 0}),
            ("nine cases", report_of(9), None, {"broke": names[:9], "more": 0}),
            ("sixty cases, of which the gate names fifty", report_of(60), None, {"broke": names[:50], "more": 10}),
            ("cases that chance can explain", report_of(sure=False), None, {}),
            ("two cases, and errors", report_of(errors=1, missing=0), None, {}),
            ("two cases, and results that are missing", report_of(errors=0, missing=1), None, {}),
            ("two cases, and none for another", report_of(none=1), None, {}),
            ("two cases without one error", report_of(errors=0, missing=0), None, two_names),
            ("the cost only", report_of(0, False, ("cost",)), None, {"only_cost": True}),
            ("the cost too", report_of(worse=("pass_rate", "cost")), None, two_names),
            *((f"two cases, with the warning {code}", report_of(code=code), None, {"test_changed": True})
              for code in ("dataset_changed", "metrics_changed", "cases_added")),
            ("two cases since the other run of this commit", fine, report_of(), two_names)):
        before = [{"kind": "branch", "commit": one, "says": older},
                  same and {"kind": "branch", "commit": two, "says": same, "state": "fine"}]
        found = action.push_state(Kept(), {"inputs": {"name": "release"}, "before": before, "tallylock": "",
                                           "receipt": "", "candidate": one}, {})
        report.check(f"a run on main that got worse leaves its words: {what}", found == {
            "state": "worse", "commit": two if same else one, **wanted}, str(found))
    before[1]["says"] = {**report_of(), "claims": {"pass_rate": "not_worse"}}
    found = action.push_state(Kept(), {"inputs": {"name": "release"}, "before": before, "tallylock": "", "receipt": "",
                                       "candidate": one}, {})
    report.check("one that did not leaves none", found == {"state": "fine", "commit": one}, str(found))
    # What broke in an earlier run stays, as long as it passes in no run of the newest one either.
    three, was, long = "c" * 40, "d" * 40, [f"long-{number}" for number in range(50)]
    for what, before, never, wanted, *more in (
            ("what the run before broke", {"state": "worse", "against": was, "broke": ["a", "b", "c"], "more": 0}, [
                "x", "c", "a"], [[one, was, ["a", "c"]]]),
            ("more broke than a report names", {"state": "worse", "against": was, "broke": ["a", "b"], "more": 1}, [
                "a"], [[one, was, ["a"]]], True),
            ("there were more before that", {"since": [[three, was, ["a", "b"]]], "since_more": True}, ["b"], [
                [three, was, ["b"]]], True),
            ("more of this run got worse than its report names", {"broke": ["a"], "more": 1, "since": [
                [three, was, ["b"]]]}, ["b"], [[three, was, ["b"]]]),
            ("more never passed than a report names", {"since": [[three, was, ["a", "b"]]]}, [*long[:49], "a"], [
                [three, was, ["a"]]], True, 1),
            ("none of those that a report names", {"since": [[three, was, ["a", "b"]]]}, long, [], False, 1),
            ("what it kept itself", {"since": [[three, was, ["a", "b"]]]}, ["b"], [[three, was, ["b"]]]),
            ("both, the newer first", {"state": "worse", "against": three, "broke": ["c"], "since": [
                [three, was, ["a", "b"]]]}, ["a", "b", "c"], [[one, three, ["c"]], [three, was, ["a", "b"]]]),
            ("fifty names in all", {"state": "worse", "against": three, "broke": long[:49], "since": [
                [three, was, ["a", "b"]], [was, two, ["d"]]]}, [*long, "a", "b", "d"], [
                    [one, three, long[:49]], [three, was, ["a"]]], True),
            ("fifty names, and that is all", {"state": "worse", "against": three, "broke": long[:49], "since": [
                [three, was, ["a"]], [was, two, ["d"]]]}, [*long, "a"], [
                    [one, three, long[:49]], [three, was, ["a"]]]),
            ("all pass again", {"state": "worse", "against": was, "broke": ["a"], "since": [[three, was, ["b"]]]}, [
                "x"], []),
            ("a report without such names", {"state": "worse", "against": was, "broke": ["a"]}, None, []),
            ("a run that was no worse", {"broke": ["a"], "against": was}, ["a"], []),
            ("a run that was worse than another one of its commit", {"state": "worse", "against": one, "broke": ["a"]},
             ["a"], []),
            ("a run that broke nothing by name", {"state": "worse", "against": was}, ["a"], [])):
        says = {**fine, **({"never_passed": {"cases": never, "left_out": len(more[1:])}} if never is not None else {})}
        found = action.push_state(Kept(), {"inputs": {"name": "release"}, "before": [
            {"kind": "branch", "commit": one, "state": "fine", "against": None, "says": says, **before}, None],
            "tallylock": "", "receipt": "", "candidate": two}, {})
        report.check(f"what broke earlier and still does not pass: {what}", found == {
            "state": "fine", "commit": one, **({"since": wanted} if wanted else {}), **(
                {"since_more": True} if more and more[0] else {})}, str(found))
    same = {"kind": "branch", "commit": two, "state": "fine", "says": {**fine, "never_passed": {"cases": ["a"]}},
            "since": [[three, was, ["a"]]]}
    found = action.push_state(Kept(), {"inputs": {"name": "release"}, "before": [
        {"kind": "branch", "commit": one, "state": "fine", "against": None, "says": fine}, same], "tallylock": "",
        "receipt": "", "candidate": two}, {})
    report.check("what another run of the same commit kept is no news of this one", "since" not in found, str(found))
    action.gate_run = gate_run
    # They come back from an artifact, so only what has that form is taken.
    entry = ["c" * 40, "d" * 64, ["a", "b"]]
    for since, right in (([entry], True), ([entry] * 25, True), ([entry] * 26, False), ("x", False), ({}, False), (
            [entry[:2]], False), ([[*entry, 1]], False), ([["c" * 39, *entry[1:]]], False), (
                [[int("1" * 40), *entry[1:]]], False), ([[entry[0], None, entry[2]]], False), (
                    [[*entry[:2], []]], False), ([[*entry[:2], ["a"] * 50]], True), (
                        [[*entry[:2], ["a"] * 51]], False), (
                        [[*entry[:2], [1]]], False), ([[*entry[:2], "ab"]], False), ([entry, None], False), (
                            [[*entry[:2], ["é" * 64]]], True), ([[*entry[:2], ["é" * 64 + "x"]]], False), (
                                [[*entry[:2], ["\ud800"]]], False), ([[*entry[:2], [""]]], False)):
        found = action.said_broken({"since": since, "only_cost": True})
        report.check(f"what broke earlier, as a report has it: {json.dumps(since)[:80]}", found == {
            "only_cost": True, **({"since": since} if right else {})}, str(found))
    marks = {"only_cost": True, "test_changed": True, "since_more": True}
    good = {"broke": ["a", "b"], "more": 3, **marks}
    for said, wanted in ((good, good), ({}, {}), ({"broke": ["a"], "more": 0}, {"broke": ["a"], "more": 0}), *(
            ({**good, **bad}, marks) for bad in (
                {"broke": []}, {"broke": ["a"] * 51}, {"broke": "ab"}, {"broke": ["a", 1]}, {"broke": None},
                {"broke": ["a" * 129]}, {"broke": ["a", ""]}, {"broke": ["\udfff"]},
                {"more": -1}, {"more": True}, {"more": "3"}, {"more": 10 ** 6}, {"more": None})), *(
            ({key: bad}, {}) for key in marks for bad in (1, "yes", False, None))):
        found = action.said_broken(said)
        report.check(f"what broke, as a report has it: {json.dumps(said)}", found == wanted, str(found))
    order = [("push", 1, "fine", None), ("schedule", 1, "unknown", None), ("push", 2, "fine", None),
             ("push", 1, "worse", None), ("workflow_dispatch", 1, "first", None),
             ("workflow_dispatch", 1, "unknown", None), ("schedule", 2, "worse", None),
             ("push", 1, "fine", "few_results")]
    places = [action.standing({"event": event, "attempt": attempt, "state": state, "empty": empty})
              for event, attempt, state, empty in order]
    report.check("which run of a commit stands first", places == sorted(set(places)), str(places))


def stays_broken(report, venv):
    """main is repaired in part, and then something else is merged. Each run compares itself with the one before it, so
    only what that one kept says that main is still broken, and since when."""
    project = pulls.Project(WORK, "stays", venv)
    first = project.commit("the workflow", edit=project.workflow)
    project.record(560)
    worse = project.commit("three cases break on main", fail=SIX[:3])
    project.record(561)
    link = f"[{worse[:8]}](https://github.invalid/owner/demo/commit/{worse})"
    good, two = "### TallyLock: no clear change, so this check is green", (
        "`case-10` and `case-11` broke there and still do not pass on `main`")
    old = None
    for run_id, message, model, left, wanted in (
            (562, "one of them is repaired", {"fail": SIX[:2]}, SIX[:2], two),
            (564, "something else is merged", {"flaky": ["case-20"]}, SIX[:2], two),
            (566, "another one is repaired", {"fail": SIX[1:2]}, SIX[1:2],
             "`case-11` broke there and still does not pass on `main`"),
            (568, "the last one is repaired", {"fail": []}, [], "")):
        project.commit(message, **model)
        project.record(run_id)
        kept = json.loads(project.files_of(run_id)["tallylock-release-gate.json"])["action"]["branch_state"]
        topic = project.pull(prompt=message)
        event = project.pull_event(topic, run_id + 1)
        check, result = project.check(event), project.comment(event)
        parts = visible(project.comments()[-1]["body"]).split("\n\n")
        report.check(f"main broke three cases, and then {message}: its run keeps {left}, and the comment says it",
                     check.code == 0 and kept["state"] == "fine" and kept.get("since", []) == (
                         [[worse, first, left]] if left else []) and (parts[:2] == [
                             f"{good}, but `main` itself got worse earlier", f"`main` got worse with {link}: {wanted}."]
                         if left else parts[0] == good and "broke there" not in "".join(parts)),
                     f"{kept} {check!r} {result!r} {parts}")
        old = topic if left else old
        if len(left) == 1:
            repair = project.pull(fail=[])
            event = project.pull_event(repair, 567, attempt=2)
            check, result = project.check(event), project.comment(event)
            body = visible(project.comments()[-1]["body"])
            report.check("the pull request that repairs the last one: still broken on main, and all runs pass now",
                         check.code == 0 and f": {wanted}.\n" in body and "1 case passed none of the 3 runs before and "
                         "all 3 runs now: `case-11`." in body, body)
    project.head(old)
    event = project.pull_event(old, 572)
    project.check(event), project.comment(event)
    body = visible(project.comments()[-1]["body"])
    report.check("a pull request on top of a commit in which one is broken is sent to the newest one", "still does not "
                 "pass" in body and "To be compared with [the newest `main`](https://github.invalid/owner/demo/actions/"
                 "runs/568), bring your branch up to date (merge `main` into it)." in body, body)


def disagree(report, venv):
    """One very bad run of the baseline hides three broken cases (N-8c of the gate's rule, its vector
    baseline-run-far-below)."""
    project = pulls.Project(WORK, "disagree", venv)
    tip = project.commit("the workflow, and a failed case costs nothing", edit=project.workflow, failed_cost=0)
    five = {"repeat": "5"}
    project.record(540, inputs=five, env={"FIXTURE_BAD_SEED": "3"})
    lower = project.pull(fail=SIX[:3])

    def told(run_id, inputs=None):
        event = project.pull_event(lower, run_id)
        check = project.check(event, {**five, **(inputs or {})})
        done = project.comment(event, inputs)
        body = project.comments()[-1]["body"]
        return check, done, visible(body).splitlines()[0], body

    words = "the baseline runs disagree with each other"
    check, done, line, body = told(541)
    ok = (check.code == 0 and check.outputs["pass-rate"] == "unclear" and not check.outputs["reasons"]
          and check.summary.startswith(f"## TallyLock release check: passed, {words}.\n")
          and done.outputs["verdict"] == "pass" and line == f"### TallyLock: {words}, but this check is green"
          and "- Warning: `runs_disagree`" in check.summary and "No average got worse" not in body
          and "The baseline is from run 540, started by a push." in body)
    report.check("a bad baseline run that hides a drop is the first line, in the summary and the comment", ok,
                 f"{check!r} {check.summary[:1200]} {done!r} {body}")
    check, done, line, body = told(542, {"on-unclear": "block"})
    ok = (check.code == 3 and check.outputs["reasons"] == "claim_unclear" and "some runs disagree" in check.log
          and check.summary.startswith(f"## TallyLock release check: blocked, {words}.\n")
          and done.outputs["verdict"] == "blocked" and line == f"### TallyLock: {words}, so this check is red")
    report.check("on-unclear: block blocks it, and the annotation says why", ok, f"{check!r} {check.log[-900:]} {body}")

    # The push run is run again. GitHub then lists the artifact of attempt 2 only.
    project.record(540, inputs=five, attempt=2)
    items = project.kept("artifacts.json", [])
    items.remove(next(item for item in items if item["run"] == 540))
    project.keep("artifacts.json", items)
    check, done, line, body = told(543)
    report.check("when main is recorded again, the drop shows", check.code == 3 and check.outputs["reasons"]
                 == "claim_worse" and line
                 == "### TallyLock: worse, so this check is red, and it was compared with a run of `main` that was "
                    "started by hand"
                 and "The baseline is from attempt 2 of run 540, started by hand." in body
                 and "- The baseline is from attempt 2 of run 540, started by hand.\n" in check.summary,
                 f"{check!r} {done!r} {check.summary} {body}")


def hostile(report, venv):
    """Case names and artifacts made to do harm."""
    names = [*HOSTILE, *(f"case-{number:03d}" for number in range(1, 81))]
    project = pulls.Project(WORK, "hostile", venv, names=names)
    for name in REFUSED:
        (project.repo/"evals"/"names.json").write_text(json.dumps([name]))
        try:
            project.make_lock()
            refused = False
        except RuntimeError as error:
            refused = "Give each case a short name or a number" in str(error)
        report.check(f"TallyLock refuses the case name {name[:30]!r}", refused)
    h.sh(["git", "checkout", "-q", "--", "evals"], cwd=project.repo)
    project.record(300)
    topic = project.pull(fail=[*HOSTILE, *(f"case-{number:03d}" for number in range(10, 71))])
    event = project.pull_event(topic, 301)
    red = project.check(event)
    result = project.comment(event)
    body = project.comments()[-1]["body"]
    rest = prose(body, 301)
    listed = [line for line in visible(body).splitlines() if line.startswith("- `")]
    found = pulls.gate_report(red)
    count = found["compare"]["pass_rate"]["broken"]["count"] if found.get("compare") else None
    ok = (red.code == 3 and result.outputs["verdict"] == "blocked" and "worse, so this check is red" in body
          and not re.search(r"[@<`]|&#|evil|https?:|www\.|onerror", rest))
    report.check("hostile case names stay inside code spans: no mention, link, HTML, heading or new line", ok,
                 f"{result!r}\n{rest}\n=====\n{body}")
    report.check("81 broken cases: ten are listed, the rest is counted, and the comment is short", count == 81
                 and len(listed) == 10 and "- and 71 more" in body and len(body) < 8000,
                 f"{count} {len(listed)} {len(body)} {body[-900:]}")
    print("----- hostile names -----\n" + body + "\n-------------------------", flush=True)
    # The same names among the cases that moved, in the comment's fold: some passed less often, some more often.
    moved = pulls.Project(WORK, "moved", venv, names=names)
    moved.commit("ten names that fail now and then", edit=moved.workflow, flaky=HOSTILE[:10])
    moved.record(306)
    event = moved.pull_event(moved.pull(flaky=HOSTILE[10:]), 307)
    moved.check(event)
    moved.comment(event)
    body = moved.comments()[-1]["body"]
    rest, fold = prose(body, 307), body.partition("\n<details><summary>More: the runs, cases that moved, ")[2]
    listed = [[line for line in part.splitlines() if line.startswith("- `")] for part in fold.partition(
        "\nPassed more often:\n")[::2]]
    report.check("hostile names stay code among the cases that moved, and those are in the fold", [
        len(names) for names in listed] == [10, 10] and body.count("\n- `") == 20 and all(
            outside(line).startswith("- : ") for names in listed for line in names)
        and not re.search(r"[@<`]|&#|evil|https?:|www\.|onerror", rest), f"{rest}\n=====\n{body}")
    # The names of cases that a new lock does not have. tallylock gate shows five.
    for number in range(0, len(HOSTILE), 5):
        gone = HOSTILE[number:number + 5]

        def lock():
            (project.repo/"evals"/"names.json").write_text(json.dumps([name for name in names if name not in gone]))
            project.make_lock()
        event = project.pull_event(project.pull(edit=lock), 320 + number)
        red = project.check(event)
        result = project.comment(event)
        body, title = project.comments()[-1]["body"], "Cases that are gone since the baseline (5):\n"
        rest = prose(body, 320 + number)
        shown = [text.partition(title)[2].strip("\n").split("\n\n")[0].splitlines() for text in (body, red.summary)]
        ok = (red.outputs["reasons"] == "lock_changed" and body.count(title) == 1 and red.summary.count(title) == 1
              and body.count("```yaml\non-lock-change: accept:") == 1
              and shown[0] == shown[1] and len(shown[0]) == 5 and all(outside(line) == "- " for line in shown[0])
              and not re.search(r"[@<`]|&#|evil|https?:|www\.|onerror", rest))
        report.check(f"the names of cases that are gone, from {gone[0]!r} on, are code in the summary and the comment",
                     ok, f"{red!r} {result!r} {shown}\n{rest}\n=====\n{body}")
    project.head(topic)

    # The artifact of a hostile check. The comment reads the one receipt file and nothing else.
    artifact = project.base/"artifacts-301"/"tallylock-release"
    keep = project.base/"kept"
    shutil.copytree(artifact, keep)
    receipt = next(artifact.glob("*.tallylock.json"))
    gate = artifact/"tallylock-release-gate.json"

    def with_artifact(edit, label, run_id, pull=topic):
        shutil.rmtree(artifact)
        shutil.copytree(keep, artifact)
        edit()
        shutil.copytree(artifact, project.base/f"artifacts-{run_id}"/"tallylock-release", symlinks=True)
        return project.comment(project.pull_event(pull, run_id), label=label), project.comments()[-1]["body"]

    def forge_pass():
        value = json.loads(gate.read_text())
        value.update(verdict="pass", code=0, reasons=[], claims={key: "not_worse" for key in value["claims"]})
        gate.write_text(json.dumps(value))
    result, body = with_artifact(forge_pass, "forged", 302)
    report.check("a forged gate report changes nothing: the comment decides from the receipt",
                 "worse, so this check is red" in visible(body).splitlines()[0], f"{result!r} {body}")
    result, body = with_artifact(lambda: shutil.copyfile(receipt, artifact/"tallylock-release-00000000.tallylock.json"),
                                 "two", 303)
    report.check("two receipt files: neither is read", "no answer" in visible(body).splitlines()[0]
                 and "exactly one receipt file" in body and result.code == 0, f"{result!r} {body}")

    def link_job(job):
        # The runner's download never makes links. Should one appear, it is not followed.
        folder = job.temp/"tallylock-comment"/"release"/"artifact"
        folder.mkdir(parents=True)
        (folder/receipt.name).symlink_to("/etc/passwd")
    result = project.comment(project.pull_event(topic, 304), label="link", before=link_job)
    body = project.comments()[-1]["body"]
    report.check("a link in place of the receipt is not followed", "no answer" in visible(body).splitlines()[0]
                 and "root:" not in body + result.summary, f"{result!r} {body}")
    result, body = with_artifact(lambda: receipt.write_text("{\"format\": \"<img src=x>\"}"), "garbage", 305)
    report.check("a broken receipt blocks", "so this check is red" in visible(body).splitlines()[0]
                 and "<img" not in body
                 and result.outputs["verdict"] == "blocked", f"{result!r} {body}")

    # A good receipt of another commit.
    good = project.pull(edit=lambda: (project.repo/"notes.txt").write_text("good\n"))
    project.check(project.pull_event(good, 310))
    bad = project.pull(fail=HOSTILE)
    shutil.copytree(project.base/"artifacts-310"/"tallylock-release",
                    project.base/"artifacts-311"/"tallylock-release")
    result = project.comment(project.pull_event(bad, 311))
    body = project.comments()[-1]["body"]
    report.check("a receipt of another commit blocks", "### TallyLock: no clear change, but this check is red for "
                 "another reason\n\n- Fails the check: The candidate plan was recorded at commit " in visible(body)
                 and result.state.get("verdict") == "blocked", f"{result!r} {body}")

    # Something else than a baseline in the artifact of main's run: the comment says so, whatever the check says.
    kept = project.files_of(300)
    project.forget(300, runs=False)
    project.publish(300, {**kept, "@org": "x"})
    result, body = with_artifact(lambda: None, "refused", 312, pull=bad)
    ok = (result.code == 0 and "not compared, so this check is red" in visible(body).splitlines()[0]
          and "is not what this check makes there" in body and "@org" not in outside(visible(body)))
    report.check("a refused baseline blocks here too, and the comment says why", ok, f"{result!r} {body}")


def trouble(report, venv):
    """Failing calls, races, forks and misuse."""
    project = pulls.Project(WORK, "trouble", venv)
    project.record(400)
    topic = project.pull(fail=SIX)
    event = project.pull_event(topic, 401)
    project.check(event)

    def faults(*items):
        (project.gh/"faults.json").write_text(json.dumps(items))

    def attempt(label, **more):
        (project.gh/"comments.json").unlink(missing_ok=True)
        (project.gh/"calls.log").unlink(missing_ok=True)
        return project.comment(event, label=label, **more)

    faults({"call": "GET pulls/7", "error": "gh: HTTP 502: Bad Gateway", "times": 1})
    result = attempt("read-502")
    report.check("one failed read is tried again", result.code == 0 and len(project.comments()) == 1, repr(result))
    other, kept = project.repo/".github"/"other.yml", event
    project.commit("the workflow", edit=project.workflow)
    project.record(403)
    event = project.pull_event(project.pull(edit=lambda: other.write_text("x\n")), 402)
    project.check(event)
    for times, end in ((0, ""), (99, ", but this pull request changes the check itself")):
        faults({"call": "GET contents/", "error": "gh: Resource not accessible by integration (HTTP 403)",
                "times": times})
        result = attempt(f"contents-{times}")
        line = visible(project.comments()[0]["body"]).splitlines()[0] if project.comments() else ""
        report.check("the comment job reads which files the check uses" if not times else "nobody can read that: there "
                     "is a comment, and each file under .github counts", result.code == 0 and line
                     == f"### TallyLock: no clear change, so this check is green{end}", f"{result!r} {line}")
    event = kept
    project.head(topic)
    faults({"call": "POST issues/7/comments", "error": "gh: HTTP 502: Bad Gateway", "times": 1, "after": True})
    result = attempt("post-502")
    report.check("a create whose answer was lost is not repeated", result.code == 0 and len(project.comments()) == 1
                 and len(project.calls("POST")) == 1, f"{result!r} {len(project.comments())}")
    faults({"call": "POST issues/7/comments", "error": "gh: API rate limit exceeded (HTTP 403)", "times": 1})
    result = attempt("rate")
    report.check("a rate limit is tried again", result.code == 0 and len(project.comments()) == 1, repr(result))
    faults({"call": "POST issues/7/comments", "error": "gh: HTTP 502: Bad Gateway", "times": 99})
    result = attempt("down")
    ok = (result.code == 5 and len(project.calls("POST")) == 3 and "worse, so this check is red" in result.summary
          and "in three tries" in result.log and "could not be written" in result.summary)
    report.check("after three tries the job fails, with the answer in the job summary", ok, f"{result!r}")
    faults({"call": "POST issues/7/comments", "error": "gh: Resource not accessible by integration (HTTP 403)",
            "times": 99})
    result = attempt("forbidden")
    ok = (result.code == 2 and len(project.calls("POST")) == 1 and "pull-requests: write" in result.log
          and "worse, so this check is red" in result.summary)
    report.check("a token without the permission fails at once and names it (exit 2)", ok, repr(result))
    faults()

    # Another job of this pull request creates its comment between our list and our create.
    rival = (f"{MARKER}\n<!-- tallylock-action answers: dropped=0.0 edited=0; 390.1 {topic.head} blocked worse -->\n"
             "<!-- tallylock-action bases: workflow .github%2Fworkflows%2Ftallylock.yml -->\nx")
    (project.gh/"comments.json").unlink(missing_ok=True)
    (project.gh/"race.json").write_text(json.dumps(rival))
    result = project.comment(event, label="race")
    now = project.comments()
    ok = (result.code == 0 and len(now) == 1 and now[0]["id"] == 101
          and "\n\nEarlier checks of this commit:\n\n- run 390, attempt 1: **failed**\n" in now[0]["body"]
          and "worse, so this check is red" in visible(now[0]["body"]).splitlines()[0]
          and len(project.calls("DELETE")) == 1 and result.state["posted"] == "posted")
    report.check("two jobs that create at once end with one comment: the gate runs again and lists the other answer",
                 ok, f"{result!r} {now}")

    # Another job writes its answer into our comment after we read the list: writing now would lose it.
    attempt("before-edit")
    body = project.comments()[-1]["body"]
    project.keep("edit.json", body.replace(" edited=0", f" edited=0; 395.1 {topic.head} blocked worse", 1))
    next_event = project.pull_event(topic, 402)
    project.check(next_event)
    result = project.comment(next_event, label="edit")
    body = project.comments()[-1]["body"]
    ok = (result.code == 0 and all(f"; {number}.1 {topic.head} blocked worse" in body for number in (395, 401, 402))
          and "- run 395, attempt 1: **failed**\n- run 401, attempt 1: **failed**\n" in body
          and len(project.calls("PATCH")) == 1)
    report.check("an answer that another job wrote in the meantime is kept: the update starts over", ok,
                 f"{result!r} {body}")

    project.comment(event, label="before-graphql")
    faults({"call": "GRAPHQL", "error": "gh: HTTP 502: Bad Gateway", "times": 1})
    result = project.comment(event, label="graphql")
    report.check("an unknown last editor is not held against anybody", result.code == 0
                 and "Somebody else edited" not in project.comments()[-1]["body"]
                 and "could not be read" in result.log, repr(result))
    faults()

    result = attempt("other-login", env={"MOCK_GH_LOGIN": "my-app[bot]"})
    report.check("another token's comment could not be found again, so it is removed (exit 2)", result.code == 2
                 and project.comments() == [] and "GITHUB_TOKEN" in result.log, repr(result))

    many = [{"id": number, "body": "talk", "user": {"login": "somebody", "type": "User"}} for number in range(1, 8)]
    mine = {"id": 6, "body": f"{MARKER}\n<!-- x -->\nold", "user": {"login": BOT, "type": "Bot"}}
    (project.gh/"comments.json").write_text(json.dumps([*many[:5], mine, many[6]]))
    result = project.comment(event, label="pages", env={"MOCK_GH_PAGE": "2"})
    now = project.comments()
    report.check("our comment is found on a later page", len(now) == 7
                 and "worse, so this check is red" in now[5]["body"],
                 f"{result!r}")

    before = project.comments()
    (project.gh/"calls.log").unlink()
    fork = project.pull_event(topic, 401, fork=True)
    result = project.comment(fork, label="fork")
    ok = (result.code == 0 and project.comments() == before and "worse, so this check is red" in result.summary
          and "comes from a fork" in result.summary and not any(project.calls(name) for name in (
              "POST", "PATCH", "DELETE")) and result.outputs["verdict"] == "blocked")
    report.check("a fork: the same text in the job summary, no call that writes, and success", ok, f"{result!r}")

    for name, github, sentence in (
            ("pull_request_target", {**event, "GITHUB_EVENT_NAME": "pull_request_target"}, "Never run a check"),
            ("push", {**event, "GITHUB_EVENT_NAME": "push"}, "runs on pull_request events only")):
        result = project.comment(github, label=name)
        report.check(f"comment refuses {name} (exit 2)", result.code == 2 and sentence in result.log, repr(result))
    result = project.comment(event, {"rule": "exact"}, label="exact")
    report.check("comment refuses rule: exact (exit 2)", result.code == 2 and "needs rule: noise" in result.log,
                 repr(result))
    result = project.comment(event, label="same-job",
                             before=lambda job: (job.temp/"tallylock"/"check-release").mkdir(parents=True))
    report.check("comment refuses to share a job with the check (exit 2)", result.code == 2
                 and "must run in its own job" in result.log, repr(result))
    log = attempt("quiet").log
    acted = [line for line in h.commands(log) if not line.startswith("::add-mask::")]
    report.check("nothing the job prints is a workflow command", not acted, repr(acted))


def stops(report, venv):
    """A check that stops before it runs the eval: its comment says why, and what to do."""
    project = pulls.Project(WORK, "stops", venv)
    ran = "          command: '[\"python3\", \"evals/run_eval.py\"]'\n"
    project.commit("the workflow", edit=lambda: project.workflow(STEPS.replace(CHECK_WITH, ran + CHECK_WITH)))
    project.record(970)
    start, note = "The check stopped before it ran your eval", project.repo/"notes.txt"
    version = sorted((h.ROOT/"requirements").glob("tallylock-*.txt"), key=lambda path: [
        int(part) for part in path.stem.partition("-")[2].split(".")])[-1].stem.partition("-")[2]

    def with_option(line, steps=2):
        """The workflow file with one more line in the check, and in the comment too."""
        text = STEPS.replace(CHECK_WITH, ran + CHECK_WITH)
        for place in (CHECK_WITH, COMMENT_WITH)[:steps]:
            text = text.replace(place, f"          {line}\n{place}")
        return lambda: project.workflow(text)

    def stopped(run_id, edit=None, inputs=None, mine=None, fault=None, attempt=1):
        event = project.pull_event(project.pull(edit=edit or (lambda: note.write_text(f"{run_id}\n"))), run_id, attempt)
        project.run_record(run_id, event, run_started_at=project.clock())
        project.keep("faults.json", [{"call": fault, "error": "gh: HTTP 502: Bad Gateway", "times": 99}] * bool(fault))
        result = project.check(event, inputs)
        project.keep("faults.json", [])
        (project.gh/"comments.json").unlink(missing_ok=True)
        done = project.comment(event, mine)
        return result, done, visible(project.comments()[-1]["body"]) if project.comments() else ""
    log, lock = f"{h.SERVER}/owner/demo/actions/runs/{{0}}/job/{{0}}0", "evals/prices-lock.json"
    red = "### TallyLock: no answer, and this check is red"
    itself = f"{red}, and this pull request changes the check itself"
    text = STEPS.replace(CHECK_WITH, ran + CHECK_WITH).replace("evals/lock.json", lock)
    result, done, body = stopped(971, lambda: project.workflow(text), {"lock": lock}, {"lock": lock})
    parts, wanted = body.split("\n\n"), [
        f"{start}. There is no file `{lock}` at the tested commit. If the lock has another name, correct `lock:` in "
        "the workflow file. If there is none yet, run your eval once, write a lock with these commands, and commit it "
        "in this pull request:", f"```sh\npipx install --force 'tallylock=={version}'\ntallylock lock new --profile "
        f"'deepeval-test-run-v2' --cases-from '.deepeval/.latest_run_full.json' --name 'release' --out '{lock}'\n```",
        "Without pipx, `uv tool install` works as well, or `pip install` in a virtual environment."]
    report.check("a lock file that is not there: the commands that write one", [result.code, done.code] == [5, 0]
                 and parts[0] == itself and parts[1].startswith("This pull request changes [the workflow file](")
                 and parts[2:5] == wanted and parts[5].startswith("This is for commit ") and len(parts) == 6,
                 f"{result!r} {done!r} {body}")
    said = "The check stopped with exit code 5. There is no file at the path of input lock, or a link stands there."
    report.check("and the check's own log and summary say it too", (
        f"\nTallyLock release check: could not complete.\n- {said} TallyLock follows no link.\n    cannot open file "
        "'prices-lock.json': No such file or directory\n\n::") in result.log and f"\n- {said} " in result.summary,
        f"{result.log[-900:]} {result.summary}")
    result, done, body = stopped(972, lambda: (project.repo/"evals"/"lock.json").unlink())
    parts = body.split("\n\n")
    report.check("a pull request that deletes the lock: put it back", done.code == 0 and parts[0] == itself
                 and parts[1].startswith("This pull request changes [the lock](") and parts[2] == f"{start}. This pull "
                 "request deletes the lock file `evals/lock.json`. Put it back.", body)
    wrong, option = "`Input min-detectable must be over 0 and at most 1.`", {"min-detectable": "5"}
    said = f"{start}, because one of its options is wrong: {wrong}"
    result, done, body = stopped(973, with_option("min-detectable: 5"), option, option)
    report.check("a wrong option in both steps: the comment job is red too, and says what is wrong with the check",
                 [result.code, done.code] == [2, 2] and body.split("\n\n")[:2] == [red, said], f"{done!r} {body}")
    result, done, body = stopped(974, with_option("min-detectable: 5", 1), option)
    report.check("and in the check only", [result.code, done.code] == [2, 0] and wrong[1:-1] in result.summary
                 and body.split("\n\n")[::2][:2] == [itself, said], f"{done!r} {body}")
    result, done, body = stopped(975, None, None, option)
    report.check("and in the comment only: it says that of itself, and the check stays green", [result.code, done.code]
                 == [0, 2] and body.split("\n\n")[:2] == [
                     "### TallyLock: no answer, but this check is green", "The job that writes this comment stopped, "
                     f"because one of its options is wrong: {wrong}"], f"{result!r} {done!r} {body}")
    result, done, body = stopped(976, fault="GET actions/workflows/")
    report.check("an outage while the check looked for its baseline", [result.code, done.code] == [5, 0]
                 and body.split("\n\n")[:2] == [
                     red, f"{start}: it could not read from GitHub. That can be an outage. Run this check again. [Its "
                     f"log]({log.format(976)}) says more."], f"{result!r} {body}")
    result, done, body = stopped(977, None, None, {"check-result": "success"}, "GET actions/workflows/")
    report.check("a word in the artifact of a check that passed counts for nothing", [result.code, done.code] == [5, 0]
                 and body.split("\n\n")[:2] == [
                     "### TallyLock: no answer, but this check is green", "The check left no receipt file for this "
                     f"commit, so there is nothing to compare. Open [the log of this check]({log.format(977)})."],
                 f"{result!r} {body}")
    broken = {"lock": "evals/run_eval.py"}
    result, done, body = stopped(976, None, broken, broken, attempt=2)
    report.check("the word of an earlier attempt does not count", [result.code, done.code] == [2, 0]
                 and body.split("\n\n")[:2] == [
                     red, "The check left no receipt file for this commit, so there is nothing to compare. Open [the "
                     f"log of this check]({log.format(976)})."], f"{result!r} {body}")


def document(name):
    """One of the documents, as its reader sees it."""
    return (h.ROOT/name).read_text()


def workflow(text):
    """What the pull request workflow of a page gives to the check and to the comment."""
    flow, given = re.search(r"```yaml\n(name: .*?)```", text, re.S).group(1), {}
    step = r"uses: TriplePassLabs/tallylock-action(/[a-z]+)?@\S+ # \S+\n((?:        .*\n)*)"
    for kind, body in re.findall(step, flow):
        pairs = re.findall(r"^          ([a-z-]+): (.*)$", body, re.M)
        given[kind or "/check"] = {key: value[1:-1] if value.startswith("'") else value for key, value in pairs}
    return given


def commands(text):
    """The commands of a page's numbered steps, as they are written: one list for each step that has some."""
    blocks = re.findall(r"^   ```sh\n(.*?)^   ```$", text, re.S | re.M)
    return [[line.strip() for line in block.splitlines()] for block in blocks]


def shell(project, line):
    """A person's own shell in the repository, with TallyLock and the tools of the project."""
    return subprocess.run(["sh", "-ec", line], cwd=project.repo, capture_output=True, text=True, env={
        **os.environ, **h.GIT_ID, "PATH": f"{project.venv/'bin'}{os.pathsep}{project.env['PATH']}"})


def recorded(project, three, name):
    """The three commands of docs/PREVIEW.md. A person takes the ID from what tallylock score shows in a terminal."""
    run, score, export = three
    ran = shell(project, run)
    plan = re.search(r"^Plan ([0-9a-f]{8}): ", shell(project, f"{score} --human").stdout, re.M)
    out = shell(project, export.replace("PLAN", plan.group(1) if plan else "none").replace("before.json", name))
    return out.returncode == 0 and (project.repo/name).exists(), f"{ran} {plan} {out}"


def readme(report, venv):
    """The README's own commands and pull request workflow, run as they are written. Only the eval is this fixture's."""
    text, cases = document("README.md"), document("docs/CASES.md")
    given = workflow(text)
    asked = given["/comment"].pop("check-result", None)
    lock_command = re.search(r"^   (tallylock lock new .*)$", text, re.M).group(1)
    project = pulls.Project(WORK, "readme", venv)
    h.sh(["python3", "evals/run_eval.py", "--seed", "2", "--cases"], cwd=project.repo)
    (project.repo/"evals"/"lock.json").unlink()
    h.sh([venv/"bin"/"tallylock", *shlex.split(lock_command)[1:]], cwd=project.repo)
    (project.repo/"results.jsonl").unlink()
    (project.repo/".gitignore").write_text("results.jsonl\n")
    project.commit("the README's lock")
    # The defaults of the action, repeat 5 included. Only timestamps are off, because nothing here may need the network.
    inputs = {**given["/check"], "command": json.dumps([*h.COMMAND, "--cases"]), "repeat": "5"}
    check = project.record(600, inputs=inputs)
    report.check("the README's lock command and workflow record a baseline on a push to main", asked
                 == "${{ needs.check.result }}" and check.outputs["verdict"] == "recorded"
                 and sorted(given) == ["/check", "/comment"], f"{check!r} {asked} {given} {check.log[-600:]}")
    for fail, line in ((SIX, "worse, so this check is red"), ([], "no clear change, so this check is green")):
        topic = project.pull(edit=lambda: (project.repo/"notes.txt").write_text(line), fail=fail)
        event = project.pull_event(topic, 601 + len(fail))
        result = project.check(event, inputs)
        project.comment(event, given["/comment"])
        body = project.comments()[-1]["body"]
        report.check(f"and answer a pull request: {line}", visible(body).splitlines()[0]
                     == f"### TallyLock: {line}" and "\n5 runs before and 5 now, with 30 cases each.\n" in body,
                     f"{result!r} {body}")

    # A case without an answer, written down as step 1 says: the comment names it, and says so first when many are.
    line = json.loads(re.search(r"When a case got no answer, write `(\{.*?\})`", text).group(1))
    for run_id, lost, place, said in (
            (612, SIX[:2], slice(2, None), "10 of 150 results now are errors and count as failed."),
            (613, SIX, slice(1, 2), "Warning: 30 of 150 results now are errors: the eval got no answer")):
        event = project.pull_event(project.pull(no_answer=lost), run_id)
        result = project.check(event, inputs)
        project.comment(event, given["/comment"])
        body = visible(project.comments()[-1]["body"])
        report.check(f"{len(lost)} of 30 cases without an answer: the comment says that they are errors", result.code
                     == 3 and sorted(line) == ["case", "error"] and body.startswith("### TallyLock: worse, ")
                     and any(part.startswith(said) for part in body.split("\n\n")[place])
                     and all(f"- `{name}`: only errors or no result now" in body for name in lost),
                     f"{result!r} {body}")

    # "When your cases change": its commands as they are written, and what it quotes.
    part = cases.split("## When your cases change\n")[1].split("\n## ")[0]
    commands = [shlex.split(line) for line in re.search(r"```sh\n(.*?)```", part, re.S).group(1).splitlines()]
    first = shlex.split(lock_command)
    report.check("the section on changed cases writes over the old lock, with the options of the first one", commands
                 == [["python", "evals/run_eval.py"], [*first[:3], "--replace", *first[3:]]], str(commands))
    names = project.repo/"evals"/"names.json"
    before = json.loads(names.read_text())

    def renew(now):
        names.write_text(json.dumps(now))
        h.sh(["python3", *commands[0][1:], "--seed", "2", "--cases"], cwd=project.repo)
        h.sh([venv/"bin"/"tallylock", *commands[1][1:]], cwd=project.repo)
    for run_id, case, now, code, said, more in (
            (620, "added", [*before, "case-31"], 0, "but this pull request changes the check itself",
             "with 30 cases each"),
            (621, "removed", before[:-1], 3, "not compared, so this check is red, and this pull request changes the "
             "check itself",
             "Case that is gone since the baseline (1):\n\n- `case-30`\n")):
        event = project.pull_event(project.pull(edit=lambda: renew(now)), run_id)
        result = project.check(event, inputs)
        project.comment(event, given["/comment"])
        body = visible(project.comments()[-1]["body"])
        whole = "no clear change, so this check is green, " * (not code) + said
        report.check(f"a case {case}: the first line is what the section says", result.code == code and body.splitlines(
            )[0] == f"### TallyLock: {whole}" and more in body and f'"{said}"' in part
            and (not code or "the comment names up to five of the cases that are gone" in part), f"{result!r} {body}")

    # "Forks": the words that a run without a key ends with, and the step that gives the real reason.
    part = document("docs/FORKS.md")
    step = re.search(r"```yaml\n(.*?)```", part, re.S).group(1)
    script, ran = project.base/"step.sh", {}
    script.write_text(textwrap.dedent(re.search(r"^        run: \|\n(.*)", step, re.S | re.M).group(1)))
    for key in ("", "a key"):
        done = subprocess.run(["bash", "-e", script], capture_output=True, text=True, env={
            "PATH": os.environ["PATH"], "KEY": key})
        ran[key] = [done.returncode, done.stderr, *done.stdout.splitlines()]
    report.check("the step for a run without a key stops it with one error, and does nothing when there is a key",
                 ran["a key"] == [0, ""] and ran[""][:2] == [1, ""] and len(ran[""]) == 3
                 and ran[""][2].startswith("::error title=The eval did not run::"), f"{step} {ran}")
    report.check("a reader with another key changes one name in it, and is told so", step.count("OPENAI_API_KEY") == 1
                 and "          KEY: ${{ secrets.OPENAI_API_KEY }}\n" in step and "with the name of your key" in part,
                 part)
    why = "This pull request comes from a fork, and GitHub gives such a run no secrets unless the repository allows it."
    for run_id, case, values, word, told in (
            (630, "writes no results", {"crash": True}, "no results from any of the 5 runs", True),
            (631, "calls every case failed", {"fail": before}, "worse", False),
            (632, "calls every case an error", {"no_answer": before}, "every case ended in an error in all 5 runs",
             True)):
        event = project.pull_event(project.pull(**values), run_id, fork=True)
        result, answer = project.check(event, inputs), project.comment(event, given["/comment"])
        report.check(f"a fork's eval that {case}: both job summaries say what the section says", f'"{word}"' in part
                     and result.code == 3 and result.summary.startswith(
                         f"## TallyLock release check: blocked, {word.replace('5 runs', '5 candidate runs')}.")
                     and answer.code == 0 and f"### TallyLock: {word}, so this check is red\n" in answer.summary
                     and (why in answer.summary) is told and "comes from a fork" in answer.summary,
                     f"{result!r} {result.summary[:900]} {answer.summary}")

    # How many runs a small set needs, when no case is flaky.
    said = ("When no case is flaky, the default 5 runs are enough for a set of any size, and 3 runs need at least 11 "
            "cases.")
    for number, repeat, enough in ((1, "5", True), (9, "5", True), (11, "3", True), (10, "3", False)):
        project = pulls.Project(WORK, f"cases-{number}", venv, names=[f"case-{place}" for place in range(number)])
        project.commit("no flaky case", flaky=[])
        project.record(610, inputs={"repeat": repeat})
        topic = project.pull(edit=lambda: (project.repo/"notes.txt").write_text("nothing\n"))
        result = project.check(project.pull_event(topic, 611), {"repeat": repeat})
        words = "passed, no clear change." if enough else "blocked, not enough runs."
        report.check(f"{number} cases at {repeat} runs are {'enough' if enough else 'too few'}, as docs/CASES.md says",
                     said in cases and result.summary.startswith(f"## TallyLock release check: {words}"),
                     f"{result!r} {result.summary[:300]}")


# The evals of a newcomer. Both take no option, write one line for each case, and end with 1 like a test runner.
SMALL_EVAL = '''import json
import sys
from pathlib import Path
names, model = (json.loads(Path(path).read_text()) for path in ("evals/names.json", "app/model.json"))
Path("results.jsonl").write_text("".join(
    json.dumps({"case": name, "pass": name not in model["fail"]}) + "\\n" for name in names))
sys.exit(bool(model["fail"]))
'''
SHELL_EVAL = '''while read -r name; do
  printf '{"case": "%s", "pass": true}\\n' "$name"
done < evals/names.txt > results.jsonl
exit 1
'''


def newcomer(report, venv):
    """The first steps of the README and docs/PREVIEW.md as a newcomer takes them: their commands, given to a shell as
    they are written."""
    preview = document("docs/PREVIEW.md")
    project = pulls.Project(WORK, "newcomer", venv)
    repo = project.repo
    (repo/"evals"/"run_eval.py").write_text(SMALL_EVAL)
    (repo/"evals"/"run.sh").write_text(SHELL_EVAL)
    (repo/"evals"/"names.txt").write_text("".join(f"{name}\n" for name in json.loads(
        (repo/"evals"/"names.json").read_text())))
    (repo/"evals"/"lock.json").unlink()
    (lock,), (record, compare) = commands(document("README.md")), commands(preview)

    def status():
        return h.sh(["git", "status", "--porcelain"], cwd=repo)
    done, kept = shell(project, "\n".join(lock[1:])), h.sh(["git", "ls-files"], cwd=repo).split("\n")
    report.check("step 2 installs TallyLock, locks the cases, commits the eval and leaves nothing behind",
                 done.returncode == 0 and lock[0] == "pip install tallylock" and not status()
                 and "evals/lock.json" in kept and "results.jsonl" not in kept and (repo/"results.jsonl").exists(),
                 f"{done} {status()} {kept}")
    ok, seen = recorded(project, record, "before.json")
    report.check("the preview records and exports the version that is there", ok, seen)
    here = ""
    for fail, code, line in (([], 0, "no clear change, so the check passes"), (SIX, 3, "worse, so the check fails")):
        # TallyLock writes over no file, so the page says which two to delete before another try.
        for name in re.findall(r"To try another change, delete `(.+?)` and `(.+?)` first\.", preview)[0]:
            (repo/name).unlink(missing_ok=True)
        project.model(fail=fail)
        (repo/"notes.txt").write_text(line)
        h.sh(["git", "add", "app", "notes.txt"], cwd=repo)
        h.sh(["git", "commit", "-q", "-m", "my change"], cwd=repo)
        ok, seen = recorded(project, record, "after.json")
        result = shell(project, compare[0])
        here = (repo/"comment.md").read_text() if (repo/"comment.md").exists() else ""
        report.check(f"and compares a change with it: {line}", ok and result.returncode == code and here.startswith(
            f"### TallyLock: {line}\n") and not status(), f"{seen} {result} {here} {status()}")

    # The same change in a pull request: the comment has the same answer, numbers and cases.
    for name in ("before.json", "after.json", "comment.md"):
        (repo/name).unlink()
    given = {"import": "cases-jsonl-v1:results.jsonl", "repeat": "5", "command": '["python3", "evals/run_eval.py"]'}
    project.commit("the workflow", edit=project.workflow, fail=[])
    project.record(640, inputs=given)
    event = project.pull_event(project.pull(fail=SIX), 641)
    result = project.check(event, given)
    project.comment(event)

    def facts(body):
        return [line for line in body.splitlines() if line.startswith(("| ", "- `"))]
    body = visible(project.comments()[-1]["body"])
    report.check("the pull request shows what the preview showed", facts(body) == facts(here)
                 and {f"- `{name}`" for name in SIX} <= set(facts(here))
                 and body.startswith("### TallyLock: worse, so this check is red\n"), f"{body} {facts(here)}")
    counts = pulls.gate_report(result)["candidate"]
    report.check("an eval that ends with 1 when cases fail has no failed run", (counts["completed"], counts["failed"])
                 == (5, 0) and "too_many_failed_runs" not in pulls.reasons(result)
                 and "do not count" not in result.summary + body, f"{result!r} {counts} {body}")
    given["command"] = '["sh", "evals/run.sh"]'
    first = project.record(642, inputs=given)
    event = project.pull_event(project.pull(edit=lambda: (repo/"notes.txt").write_text("a change\n")), 643)
    result = project.check(event, given)
    counts = pulls.gate_report(result)["candidate"]
    report.check("an eval in another language works in the same way", first.outputs["verdict"] == "recorded"
                 and result.code == 0 and counts["completed"] == 5 and result.summary.startswith(
                     "## TallyLock release check: passed, no clear change."), f"{first!r} {result!r} {result.summary}")
    given["lock"] = "lock.json"
    project.commit("the lock at the top", edit=lambda: (repo/"evals"/"lock.json").rename(repo/"lock.json"))
    first = project.record(644, inputs=given)
    names = (repo/"evals"/"names.txt").read_text().splitlines(keepends=True)
    event = project.pull_event(project.pull(edit=lambda: (repo/"evals"/"names.txt").write_text(
        "".join(name for name in names if name.strip() not in SIX))), 645)
    result = project.check(event, given)
    project.comment(event, {"lock": given["lock"]})
    body = visible(project.comments()[-1]["body"])
    report.check("the lock may lie at the top of the repository", first.outputs["verdict"] == "recorded"
                 and result.code == 3 and body.startswith("### TallyLock: worse, so this check is red\n"),
                 f"{first!r} {result!r} {body}")


# The first lines of the comment when no case got an answer in any run.
SILENT = ["### TallyLock: every case ended in an error in all 5 runs, so this check is red",
          "The eval got no answer or no score there. That can be the key, the service, or a version that stops at "
          "these cases."]


def tools(report, venv):
    """EVAL_TOOLS.md with a promptfoo eval: its commands and its workflow as they are written. The model is made up and
    needs no key. test/mock/promptfoo stands in for promptfoo, unless PROMPTFOO names the folder of the real one."""
    part, (three, compare) = h.tool_part(document("EVAL_TOOLS.md"), "promptfoo"), commands(document("docs/PREVIEW.md"))
    given = workflow(part)
    given["/comment"].pop("check-result")
    project = pulls.Project(WORK, "tools", venv)
    repo, config, prompt = project.repo, project.repo/"promptfooconfig.yaml", project.repo/"prompts"/"support.txt"
    if "PROMPTFOO" in os.environ:
        project.env["PATH"] = f"{os.environ['PROMPTFOO']}{os.pathsep}{project.env['PATH']}"
    shutil.copytree(h.ROOT/"test"/"fixture-promptfoo", repo, dirs_exist_ok=True)
    project.commit("a promptfoo eval")
    names, whole = re.findall(r'"description": "([a-z0-9-]+)"', config.read_text()), prompt.read_text()
    weak = "".join(line for line in whole.splitlines(True) if not line.startswith("Logins:"))
    lost = ["forgot-password", "login-code"]

    def status():
        return h.sh(["git", "status", "--porcelain"], cwd=repo)
    lock, (record,) = commands(part)
    done, kept = shell(project, "\n".join(lock[2:])), h.sh(["git", "ls-files"], cwd=repo).split("\n")
    report.check("promptfoo: step 2 locks the tests by their descriptions, commits the lock and leaves nothing behind",
                 done.returncode == 0 and lock[:2] == ["pip install tallylock", "npm install -g promptfoo@0.128.0"]
                 and not status() and "lock.json" in kept and "results.json" not in kept and len(names) == 10
                 and json.loads((repo/"lock.json").read_text())["set"]["case_ids"] == sorted(names),
                 f"{done} {status()} {kept} {names}")

    # On one's own computer: docs/PREVIEW.md with this page's first command, then a prompt that lost a line.
    ok, seen = recorded(project, [record, *three[1:]], "before.json")
    prompt.write_text(weak)
    h.sh(["git", "commit", "-q", "-am", "a shorter prompt"], cwd=repo)
    also, more = recorded(project, [record, *three[1:]], "after.json")
    result = shell(project, compare[0])
    here = (repo/"comment.md").read_text() if (repo/"comment.md").exists() else ""
    report.check("promptfoo: the page's command and those of the preview show the two tests that the prompt breaks",
                 ok and also and result.returncode == 3 and here.startswith("### TallyLock: worse, so the check fails")
                 and all(f"- `{name}`" in here for name in lost) and not status(), f"{seen} {more} {result} {here}")
    for name in ("before.json", "after.json", "comment.md"):
        (repo/name).unlink(missing_ok=True)

    # In the pull request workflow. "spam" stands in one of the model's answers and nowhere else.
    check, comment = {**given["/check"], "repeat": "5"}, given["/comment"]

    def start():
        prompt.write_text(whole)
        project.workflow()
    project.commit("the whole prompt again, and the workflow", edit=start)
    first = project.record(650, inputs=check)
    report.check("promptfoo: the page's workflow records a baseline, and the answers stand in the log",
                 first.outputs["verdict"] == "recorded" and "spam" in first.log, f"{first!r} {first.log[-1500:]}")

    def answer(run_id, edit, **more):
        event = project.pull_event(project.pull(edit=edit), run_id)
        result = project.check(event, {**check, **more})
        project.comment(event, {**comment, **{key: more[key] for key in ("dataset", "lock") if key in more}})
        return result, visible(project.comments()[-1]["body"])
    result, body = answer(651, lambda: (repo/"notes.txt").write_text("nothing\n"))
    report.check("promptfoo: a pull request that changes nothing passes", result.code == 0 and body.startswith(
        "### TallyLock: no clear change, so this check is green\n"), f"{result!r} {body}")
    result, body = answer(652, lambda: prompt.write_text(weak))
    counts = pulls.gate_report(result)["candidate"]
    report.check("promptfoo: a prompt that lost a line is worse, and the comment names the two tests", result.code == 3
                 and body.startswith("### TallyLock: worse, so this check is red\n")
                 and all(f"- `{name}`" in body for name in lost), f"{result!r} {body}")
    report.check("promptfoo: its exit code 100 for a failed test is no failed run", (counts["completed"], counts[
        "failed"]) == (5, 0) and "too_many_failed_runs" not in pulls.reasons(result), f"{counts} {result.log[-900:]}")
    easy = config.read_text().replace('"value": "reset link"', '"value": "i"')
    result, body = answer(653, lambda: config.write_text(easy))
    said = "but this pull request changes the check itself"
    report.check("promptfoo: a pull request that makes a check easier says that it changes the check",
                 easy != config.read_text() and result.code == 0 and f'"{said}"' in part and body.startswith(
                     f"### TallyLock: no clear change, so this check is green, {said}\n")
                 and f"changes {diff_link('promptfooconfig.yaml', 'the test set')}." in body
                 and "`dataset_changed`" in result.summary and "same on both sides" not in body,
                 f"{result!r} {result.summary[:900]} {body}")
    # On main the check got easier too, and its run is not done yet. Only the gate can tell, so its warning stays.
    now = config.read_text()
    project.commit("an easier check on main", edit=lambda: config.write_text(easy))
    result, body = answer(654, lambda: (repo/"notes.txt").write_text("on top of it\n"))
    report.check("promptfoo: and one that did not change it is told that the baseline had other checks", result.code
                 == 0 and body.startswith(
                     "### TallyLock: no clear change, so this check is green, but it was compared with an older run of "
                     "`main`, and the test itself may have changed since then\n\n`promptfooconfig.yaml` changed "
                     "after the baseline, outside this pull request. So the two sides may not have had the same test."
                     "\n\nWarning: The dataset file that the runs recorded is not the same on both sides. "),
                 f"{result!r} {body}")
    project.commit("the old check on main", edit=lambda: config.write_text(now))
    project.record(655, inputs=check)

    # The service was down. No answer is no wrong answer, and the comment says so before anything else.
    event = project.pull_event(project.pull(edit=lambda: (repo/"notes.txt").write_text("a change\n")), 656)
    result = project.check(event, check, env={"MODEL_DOWN": "1"})
    project.comment(event, comment)
    body = visible(project.comments()[-1]["body"]).split("\n\n")
    report.check("promptfoo: a model that gives no answer: the comment says that alone, and what to do",
                 result.code == 3 and body[:2] == SILENT and "| pass rate |" not in str(body)
                 and body[2].startswith("Next: open [the log of this check]("),
                 f"{result!r} {body}")
    # The same on main: its own run is red and no baseline, so the next pull request is compared with the run before it.
    project.commit("while the service is down", edit=lambda: (repo/"notes.txt").write_text("down\n"))
    first = project.record(657, inputs=check, env={"MODEL_DOWN": "1"})
    result, body = answer(658, lambda: (repo/"notes.txt").write_text("up again\n"))
    report.check("promptfoo: and on main: its run is red, and the next pull request takes the run before it", first.code
                 == 3 and "- Blocked: `mostly_errors`. 50 of 50 candidate results are errors" in first.summary
                 and result.code == 0 and body.startswith("### TallyLock: no clear change, so this check is green, but "
                                                          "it was compared with an older run of `main`\n")
                 and "\n\nHalf or more of the results were errors or missing in [the check of `main` at " in body,
                 f"{first!r} {first.summary[:900]} {result!r} {body}")
    project.commit("the service is up", edit=lambda: (repo/"notes.txt").write_text("up\n"))
    project.record(659, inputs=check)
    made = []

    def renew():
        config.write_text(config.read_text().replace('"return-parcel"', '"pays-for-return"'))
        (repo/"lock.json").unlink()
        made.append(shell(project, "\n".join(lock[2:4])).returncode)
    result, body = answer(660, renew)
    report.check("promptfoo: a test with another name and a new lock: a person has to decide", made == [0]
                 and "the third and fourth command of step 2" in part and result.code == 3
                 and body.startswith("### TallyLock: not compared, so this check is red, and this pull request changes "
                                     "the check itself\n") and "- `return-parcel`" in body, f"{made} {result!r} {body}")

    # The config in a folder of its own, and no table in the log, both as the page says it.
    folder = re.search(r'Add `("-c", "(evals/\S+)")` when the file lies in `evals/`', part)
    quiet = re.search(r'Add `("--no-table")` to `command`', part).group(1)
    moved = {"command": check["command"].replace('"eval"', f'"eval", {folder.group(1)}, {quiet}'),
             "dataset": folder.group(2)}

    def move():
        for path in ("promptfooconfig.yaml", "prompts", "provider.js", "answers.json"):
            h.sh(["git", "mv", path, f"evals/{path}"], cwd=repo)
    project.commit("the eval in a folder", edit=move)
    first = project.record(661, inputs={**check, **moved})
    result, body = answer(662, lambda: (repo/"evals"/"prompts"/"support.txt").write_text(weak), **moved)
    report.check("promptfoo: the config may lie in a folder, and the answers may stay out of the log", result.code == 3
                 and first.outputs["verdict"] == "recorded" and "spam" not in first.log
                 and body.startswith("### TallyLock: worse, so this check is red\n"),
                 f"{first!r} {result!r} {body} {first.log[-900:]}")


def others(report, venv):
    """EVAL_TOOLS.md with a DeepEval and an Inspect AI eval: the commands and the workflows of their parts as they are
    written. test/mock stands in for the two tools, unless DEEPEVAL or INSPECT names the folder of the real one."""
    three, _ = commands(document("docs/PREVIEW.md"))
    for run_id, tool, file, easier in (
            (670, "DeepEval", "test_support.py", ("self.threshold = 1", "self.threshold = 0")),
            (680, "Inspect AI", "support.py", ('target=case["wanted"]', 'target=""'))):
        word, part = tool.split()[0].lower(), h.tool_part(document("EVAL_TOOLS.md"), tool)
        project = pulls.Project(WORK, word, venv)
        repo, prompt = project.repo, project.repo/"prompts"/"support.txt"
        if word.upper() in os.environ:
            project.env["PATH"] = f"{os.environ[word.upper()]}{os.pathsep}{project.env['PATH']}"
        for name in ("fixture-promptfoo", "fixture-support"):
            shutil.copytree(h.ROOT/"test"/name, repo, dirs_exist_ok=True)
        (repo/"evals"/"lock.json").unlink()
        (repo/".gitignore").unlink()
        (repo/"requirements.txt").write_text("the packages\n")
        names = [case["id"] for case in json.loads((repo/"cases.json").read_text())]
        weak = "".join(line for line in prompt.read_text().splitlines(True) if not line.startswith("Logins:"))
        *script, lock, (record,) = commands(part)
        if script:
            text = "\n".join(script[0]).replace("YOUR_MODEL", "mockllm/model")
            (repo/"eval.sh").write_text(f"{text}\n")
        project.commit(f"an eval of {tool}")
        done = shell(project, "\n".join(lock[1:]))
        left, kept = h.sh(["git", "status", "--porcelain"], cwd=repo), repo/"lock.json"
        report.check(f"{tool}: the page's commands lock the cases by their names, and leave nothing behind",
                     done.returncode == 0 and lock[0] == "pip install tallylock -r requirements.txt" and not left
                     and len(names) == 10 and json.loads(kept.read_text())["set"]["case_ids"] == sorted(names),
                     f"{done} {left}")
        ok, seen = recorded(project, [record, *three[1:]], "before.json")
        report.check(f"{tool}: the page's command records the eval on a computer", ok, seen)
        (repo/"before.json").unlink(missing_ok=True)

        given = workflow(part)
        given["/comment"].pop("check-result")
        check = {**given["/check"], "repeat": "5"}
        project.commit("the workflow", edit=project.workflow)
        first = project.record(run_id, inputs=check)
        report.check(f"{tool}: the page's workflow records a baseline", first.outputs["verdict"] == "recorded",
                     f"{first!r} {first.log[-1500:]}")

        def answer(number, edit, **env):
            event = project.pull_event(project.pull(edit=edit), number)
            result = project.check(event, check, env=env)
            project.comment(event, given["/comment"])
            return result, visible(project.comments()[-1]["body"])
        result, body = answer(run_id + 1, lambda: prompt.write_text(weak))
        counts = pulls.gate_report(result)["candidate"]
        report.check(f"{tool}: a prompt that lost a line is worse, the comment names the two cases, and no run counts "
                     "as failed", result.code == 3 and body.startswith("### TallyLock: worse, so this check is red\n")
                     and all(f"- `{name}`" in body for name in ("forgot-password", "login-code"))
                     and (counts["completed"], counts["failed"]) == (5, 0), f"{result!r} {counts} {body}")
        path, said = repo/file, "but this pull request changes the check itself"
        result, body = answer(run_id + 2, lambda: path.write_text(path.read_text().replace(*easier)))
        report.check(f"{tool}: a pull request that makes its test easier says that it changes the check", result.code
                     == 0 and f'"{said}"' in part and body.startswith(
                         f"### TallyLock: no clear change, so this check is green, {said}\n")
                     and f"changes {diff_link(file, 'the test set')}." in body, f"{result!r} {body}")
        if word == "deepeval":
            report.check("DeepEval: and the comment names the metric whose threshold changed", re.search(
                r"\n\nWarning: The thresholds of the DeepEval metrics are not the same on both sides: `Contains` "
                r"1(?:\.0)? before, 0(?:\.0)? now \(10 cases\)\. ", body), body)
        result, body = answer(run_id + 3, lambda: (repo/"notes.txt").write_text("a change\n"),
                              **{"JUDGE_DOWN" if word == "deepeval" else "MODEL_DOWN": "1"})
        body = body.split("\n\n")
        report.check(f"{tool}: no answer is an error, and the comment says so first", result.code == 3
                     and body[:2] == SILENT, f"{result!r} {body}")


def first_lines(report, action):
    """Every first line that tallylock gate writes, up to 0.3.4 and since 0.3.5, and the end the action gives it."""
    good = ("better", "no clear change", "a real drop, inside the tolerance", "a real rise, inside the tolerance",
            "a real drop, inside your tolerance")
    broke = ("better overall, but 1 case broke", "no clear change overall, but 12 cases now always need a human",
             "better overall, but 1 case has no result", "no clear change overall, but 2 cases have no result",
             "no clear change overall, but 1 case gave only errors or no result")
    worse = ("worse", "worse than release `v1.0.1`", "the cost is not known", "worse than the older release",
             "worse than the anchor")
    others = ("it may be worse", "it may be worse than release `v1.0.1`", "not enough runs", "not compared",
              "the runs disagree with each other", "the baseline runs disagree with each other",
              "the runs of release `v1.0.1` disagree with each other", "it may be worse than the older release",
              "the runs of the older release disagree with each other", "it may be worse than the anchor",
              "the anchor runs disagree with each other")

    def shown(text, verdict, result):
        """What the comment's first line says about the check when the gate's first line is this one."""
        word, *said = action.gate_answer(text, "release")
        line = f"{word}, {action.ending(word, verdict, result, *said[:3])}"
        return word, action.last_words(line, verdict, result, said).removeprefix(f"{word}, ")
    colours, other = {"pass": ("passes", "is green"), "blocked": ("fails", "is red")}, " for another reason"
    # The gate's own link word stays: it knows whether its answer is the reason. The older ones left that open.
    for words, passes, fails, old_passes, old_fails in (
            (good, "so", ("but",), "so", "and"), (broke, "and", ("and",), "and", "and"),
            (worse, "but", ("so",), "but", "so"), (others, "but", ("so", "but"), "but", "and")):
        for word in words:
            wanted = [(f"{link} the check {colours[verdict][0]}{more}", verdict,
                       f"{link} this check {colours[verdict][1]}{more}") for verdict, link, more in (
                           ("pass", passes, ""), *(("blocked", link, other * (link != "so")) for link in fails))]
            wanted += [("check passed", "pass", f"{old_passes} this check is green"),
                       ("check blocked", "blocked", f"{old_fails} this check is red")]
            for end, verdict, ours in wanted:
                name = " (release)" * end.startswith("check ")
                text = f"### TallyLock{name}: {word}, {end}\n\nThe text.\n"
                found = shown(text, verdict, "success" if verdict == "pass" else "failure")
                report.check(f"the first line {word!r}, {end}, is read whole: {ours}", found == (word, ours)
                             and action.shown_safely(text, "release"), str(found))
            heading = action.HEADING.match(f"## TallyLock release check: passed, {word}.")
            report.check(f"and so is the summary's: {word}", heading and heading.group(2) == word, str(heading))
    # What the gate says last: that new cases are not in the lock. A red check has its own words for that further down.
    for line, green, red in (
            ("no clear change, so the check passes, but 2 new cases are not in the lock",
             "so this check is green, but 2 new cases are not in the lock", "but this check is red"),
            ("better, so the check passes, but still worse than release `v1.0.1`, as `main` already was, and 1 new "
             "case is not in the lock", "so this check is green, but still worse than release `v1.0.1`, as `main` "
             "already was, and 1 new case is not in the lock", "but this check is red"),
            ("no clear change overall, but 12 cases broke, and the check passes, and still worse than release "
             "`v1.1.1`, as `main` already was, and 2 new cases are not in the lock",
             "and this check is green, and still worse than release `v1.1.1`, as `main` already was, and 2 new cases "
             "are not in the lock",
             "and this check is red"),
            ("not compared, but the check passes, and 3 new cases are not in the lock",
             "but this check is green, and 3 new cases are not in the lock", "but this check is red")):
        text = f"### TallyLock: {line}\n\nThe text.\n"
        found = [shown(text, "pass", result)[1] for result in ("success", "failure")]
        report.check(f"what the gate says last stays last: {line}", found == [green, red]
                     and action.shown_safely(text, "release"), str(found))
    # COMMENT.md is the page that every comment links to.
    page = document("COMMENT.md")
    red = page.split("\nThe check is red:\n\n", 1)[-1].split("\n\n", 1)[0].split("\n")
    green = page.split("\nThe check is green:\n\n", 1)[-1].split("\n\n", 1)[0].split("\n")
    reds = [*worse[:3], others[0], *others[2:4], "no answer",
            "this check is green, but its comparison cannot be shown here", "no results from any of the 5 runs",
            "only 2 of the 5 runs gave results", "most results are errors (48 of 80)", "`main` has no usable results"]
    greens = [*good[:3], *others[4:6], "nothing to compare with yet"]
    parts = ["this pull request changes the check itself", "this pull request may change the test itself",
             "the test itself may have changed since the baseline", "`main` itself got worse earlier",
             "it was compared with an older run of `main`",
             "it was compared with a run of `main` that was started by hand",
             "whose own comparison gave no clear answer", "commits older than the base", "no older one to compare it",
             "but this check is red for another reason", "but this check is green", "looser than the default",
             "exit code 3", "the runs of release `v1.0.1`", "than the anchor", "a real rise", "cases broke",
             "are not in the lock", "but its comparison cannot be shown here", "no file matches",
             "of the input check-files", "which the check's command names: look at that change", "`github-actions`",
             "days before the new ones", "that runs this check records a newer baseline", "github's label \"bot\"",
             "every case ended in an error", "no case passed or failed", "\"5 runs before\"",
             "but still worse than release `v1.0.1`, as `main` already was", "and this comment step did not",
             "`main` got worse with ", " broke there", " gave no results either",
             "to be compared with the newest `main`, bring your branch up to date",
             " ended after this check had looked for its baseline",
             "had not ended when this comment was written", "workflow files use the name `tone`"]
    missing = [part for part in parts if part not in page.lower()] + [
        word for words, lines in ((reds, red), (greens, green)) for word in words
        if sum(line.startswith((f"- **{word}**:", f"- **{word}** (")) for line in lines) != 1]
    report.check("COMMENT.md has a line for every first line, under its colour, and says what each of its other parts "
                 "means", not missing and len(red) == len(reds) and len(green) == len(greens) + 1, str(missing))
    row = next((line for line in red if line.startswith("- **no answer**")), "")
    report.check("COMMENT.md says that a check can be green although its comment has no answer",
                 "It is green when only the comment has no answer." in row, row)
    case = broke[0]
    for word, verdict, result, end in (
            ("better", "pass", "failure", "but this check is red"),
            ("not compared", "pass", "failure", "but this check is red"),
            (case, "pass", "failure", "and this check is red"),
            ("better", "pass", "cancelled", "but this check was cancelled"),
            ("better", "pass", "skipped", "but this check was skipped"),
            ("worse", "blocked", "success", "but this check is green"),
            ("better", "blocked", "success", "but this check is green"),
            ("worse", "blocked", "cancelled", "and this check was cancelled"),
            ("worse", "blocked", "skipped", "and this check was skipped"),
            ("no answer", "error", "success", "but this check is green"),
            ("no answer", "error", "failure", "and this check is red"),
            ("no answer", "error", "cancelled", "and this check was cancelled"),
            ("no answer", "error", "skipped", "and this check was skipped")):
        # What the gate said of its own verdict counts only when the check ended the same way. An option that only the
        # check job has can be the reason, so another one is never claimed here.
        found = {action.ending(word, verdict, result, *said) for said in ((), ("so", None), ("but", other))}
        report.check(f"{word!r}, {verdict} here, and the check job's result is {result}: {end}", found == {end},
                     str(found))
    new, old = "### TallyLock{}: worse, so the check fails\n", "### TallyLock ({}): worse, check blocked\n"
    texts = (new.format(""), new.format(" (safety)"), new.format(" (release)"), old.format("release"),
             old.format("safety"))
    found = [[bool(action.gate_answer(text, name)) for text in texts] for name in ("release", "safety")]
    report.check("a first line counts only for its own check, and the default name stands in none", found == [
        [True, False, False, True, False], [False, True, False, False, True]] and action.named("release")
        == "### TallyLock" and action.named("safety") == "### TallyLock (safety)", str(found))


RECORD_AGAIN = "To leave that out, record the baseline again now."  # The gate's own words, since 0.3.6.
GATE_TEXT = """### TallyLock: {}

The pass rate fell.

- `a`

<details><summary>More: the runs, and the receipt</summary>

5 runs before and 5 now.

</details>
"""
RED = """### TallyLock: worse, so this check is red

The pass rate fell.

- `a`

<details><summary>More: the runs, and the receipt</summary>

5 runs before and 5 now.

Tested on top of `main` at bbbbbbbb. The baseline is from run 110, started by a push.

</details>

"""
GREEN = """### TallyLock: no clear change, so this check is green, but this pull request may change the test \
itself, {limits}

This pull request changes `evals/run_eval.py`, which can be a part of the test. If the test got easier there, the \
numbers below cannot show it. Look at that change before you merge.

`evals/b.py` changed after the baseline, outside this pull request. So the two sides may not have had the same test.

The pass rate fell.

- `a`

{no_score}

<details><summary>More: the runs, and the receipt</summary>

5 runs before and 5 now.

Tested on top of `main` at bbbbbbbb. The baseline is from attempt 2 of run 110, started by hand. {facts}

{anchor_left_out}

</details>

Looser than the default: `on-lock-change: accept`, `min-detectable: 0.2`.

"""
# The last line of every comment. {} is what it says about the pull request's own code, when that ran.
END = ("This is for commit aaaaaaaa, as it would be after the merge into `main`.{} [What does this comment mean?]"
       "(https://github.com/TriplePassLabs/tallylock-action/blob/v2/COMMENT.md)\n")
CODE = " The check ran this pull request's own code, so it cannot tell whether the eval itself got easier."
MAIN_END = END.format(CODE).strip()


def whole_comment(report, action, state, data):
    """The comment around the gate's text: the warnings, the fold and the end."""
    at = {"kind": "branch", "branch": "main", "run": 110, "attempt": 1, "event": "push", "commit": "c" * 40,
          "state": "fine"}
    plain = {**action.POLICY_INPUTS, "baseline": "branch"}
    data = {**data, "baseline": at, "pull": {"head": "a" * 40, "base_ref": "refs/heads/main"}}

    def shown(line="worse, so the check fails", options=None, result="failure", text=GATE_TEXT, **more):
        state.path("comment.md").write_text(text.replace("{}", line))
        inputs = {**data["inputs"], "raw": {**plain, **(options or {})}, "check_result": result}
        return action.answer_text(state, {**data, "inputs": inputs, **more})
    found = shown()
    report.check("the whole comment: the answer, the gate's text, its fold with this action's facts, and the end",
                 found == ("blocked", "worse", RED + END.format(CODE), True), found[2])
    found = shown("the runs disagree with each other, but the check fails for another reason")[2].splitlines()[0]
    report.check("the gate knows whether its answer is the reason, and its word stays", found
                 == "### TallyLock: the runs disagree with each other, but this check is red for another reason", found)
    found = shown(baseline={**at, "behind": 1})[2].splitlines()[0]
    report.check("what limits a red answer is no objection to it", found == "### TallyLock: worse, so this check is "
                 "red, and it was compared with an older run of `main`", found)
    found = shown(text="### TallyLock: {}\n\nThe pass rate fell.\n")[2]
    own = "<details><summary>More: the commits, the baseline and the options</summary>"
    wanted = RED.replace("- `a`\n\n", "").replace("5 runs before and 5 now.\n\n", "").replace(
        "<details><summary>More: the runs, and the receipt</summary>", own)
    report.check("a gate's text without a fold gets one of this action's own", found == wanted + END.format(CODE),
                 found)
    loose = {"on-lock-change": "accept", "min-detectable": "0.2", "on-unclear": "block", "require-timestamp": "false"}
    files = {"test": [["evals/b.py", False], ["evals/run_eval.py", True]], "named": [["c.py", False], ["p.txt", True]]}
    found = shown("no clear change, so the check passes", loose, "success", verdict="pass", **files, made_in=3,
                  notes=["anchor_left_out", "no_score"], baseline={**at, "attempt": 2, "behind": 1})[2]
    wanted = GREEN.replace("started by hand. {facts}", "started by hand, 1 commit older than the base. {facts}").format(
        limits="and it was compared with an older run of `main` that was started by hand", facts=(
        "The receipt is from attempt 3 of this run. Options that are not the default: `require-timestamp: false`, "
        "`on-unclear: block`."), **action.NOTES) + END.format(
            f"{CODE} This pull request changes `p.txt`, which the check's command names: look at that change. `c.py` "
            "changed after the baseline, outside this pull request: look at that change.")
    report.check("a green one: what limits it stands in the first line, a test that changed right under it, and what "
                 "makes it looser in a line of its own", found == wanted, found)
    easier = ("This pull request changes {}, which can be a part of the test. If the test got easier there, the "
              "numbers cannot show it. Look at that change before you merge.")
    after = ["`evals/b.py` changed after the baseline, outside this pull request. So the two sides may not have had "
             "the same test.", "No file matches `x/**` of the input check-files, so a change there would not show."]
    lines, files["lost"] = [easier.format("`evals/run_eval.py`"), *after], ["x/**"]
    found = shown("no clear change, so the check passes", {}, "success", GATE_TEXT.replace("- `a`", "- @a"),
                  verdict="pass", **files)[2]
    report.check("a green one without the gate's details speaks of no numbers below", found.split("\n\n")[1:5]
                 == [*lines, found.split("\n\n")[4]] and "\n\nThe details were left out, because " in found, found)
    usual = {key: os.environ.get(key) for key in ("GITHUB_SERVER_URL", "GITHUB_REPOSITORY")}
    os.environ.update({"GITHUB_SERVER_URL": "file:///tmp", "GITHUB_REPOSITORY": "owner/demo"})
    found = shown(**files)[2]
    report.check("a red one without a next step: what may have made the test easier stands under all the gate says",
                 found.startswith(RED.replace("- `a`\n\n", "\n\n".join(["- `a`", *lines, ""]))), found)
    step = "Next: look for the cause in {}, or in something outside the code.\n\n"
    text = GATE_TEXT.replace("- `a`\n\n", f"- `a`\n\n{step}| The table |\n\n")
    plain_step, more = "what changed since commit cccccccc", {"changed": ["the lock", "another file under .github"],
                                                              "hub": [".github/x.sh"]}
    found = shown(text=text.replace("{}, or", f"{plain_step}, or"), **files)[2]
    report.check("and with one, right after that step", found.startswith(RED.replace("- `a`\n\n", "\n\n".join([
        "- `a`", step.format(plain_step).strip(), *lines, "| The table |", ""]))), found)
    # With a number and an https server each of these words is a link. A lock says so where it stands, right on top.
    inputs = {**data["inputs"], "lock": "evals/lock.json"}
    pull, os.environ["GITHUB_SERVER_URL"] = {**data["pull"], "number": 7}, "https://github.invalid"
    compare = f"https://github.invalid/owner/demo/compare/{'c' * 40}...{'a' * 40}"
    for words, anchor, link in (("cccccccc", None, compare), ("`cccccccc`", None, compare), ("dddddddd", None, None),
                                ("`dddddddd`", {"commit": "d" * 40}, compare.replace("c" * 40, "d" * 40))):
        state.path("comment.md").write_text(text.replace("{}, or", f"what changed since commit {words}, or").replace(
            "{}", "worse, so the check fails"))
        found = action.answer_text(state, {**data, **files, **more, "anchor": anchor, "pull": pull, "inputs": {
            **inputs, "raw": plain, "check_result": "failure"}})[2]
        since = f"what changed since commit {words}"
        since = f"[{since.replace('`', '')}]({link})" if link else since
        wanted = ["### TallyLock: worse, so this check is red, and this pull request changes the check itself",
                  f"This pull request changes {diff_link('evals/lock.json', 'the lock')} and "
                  f"{diff_link('.github/x.sh')}. Look at that change first: it decides what this check can say.",
                  "The pass rate fell.",
                  "- `a`", step.format(since).strip(), easier.format(diff_link("evals/run_eval.py")), *after,
                  "| The table |"]
        report.check(f"links: to each changed file, and to what changed since {words} when that is the baseline or the "
                     "anchor", found.startswith("\n\n".join([*wanted, "<details>"])) and found.endswith(END.format(
                         f"{CODE} This pull request changes {diff_link('p.txt')}, which the check's command names: "
                         "look at that change. `c.py` changed after the baseline, outside this pull request: look at "
                         "that change.")), found)
    # What changed on the base branch since the last release, when it was worse than that already.
    cause = "Look for the cause in {}, or in something outside the code, such as the model itself."
    for branch, words, start, linked in (
            ("main", "what changed on `main` since commit `dddddddd`", "", True),
            ("a`b", "what changed on ``a`b`` since commit `dddddddd`", "", True),
            ("main", "what changed on `other` since commit `dddddddd`", "", False),
            ("main", "what changed on `main` since commit `cccccccc`", "", False),
            ("main", "what changed on `main` since commit `dddddddd`", "- ", False)):
        text = f"{start}{cause.format(words)}\n"
        found = action.with_comparison(text, {**data, "pull": pull, "baseline": {**at, "branch": branch}, "anchor": {
            "commit": "d" * 40}})
        page = f"https://github.invalid/owner/demo/compare/{'d' * 40}...{'c' * 40}"
        link = f"[{words.replace('`dddddddd`', 'dddddddd')}]({page})"
        report.check(f"{start}{words}, on {branch}: {'a link, from release to baseline' if linked else 'no link'}",
                     found == (text.replace(words, link) if linked else text), found)
    long, odd, lines_two = f"evals/{'x' * 200}.py", "evals/\ufffd.py", "evals/a\nb`.py"
    found = action.first_looks({**data, "inputs": inputs, "pull": pull, "test": [[path, True] for path in (
        long, odd, lines_two, "evals/z.py", "evals/zz.py")]})
    code = action.safe_code
    report.check("a link has the whole path, a name that is no UTF-8 has none, and after three names comes a number",
                 found == ([], [f"This pull request changes {diff_link(long, code(long))}, {code(odd)}, "
                                f"{diff_link(lines_two, code(lines_two))} and 2 more, which can be parts of the test. "
                                "If the test got easier there, the numbers cannot show it. Look at those changes "
                                "before you merge."]) and code(long) != f"`{long}`", str(found))
    for server, number in (("file:///tmp", 7), ("https://github.invalid", None)):
        os.environ["GITHUB_SERVER_URL"] = server
        found = action.first_looks({**data, "inputs": inputs, "pull": {**pull, "number": number}, "test": files["test"],
                                    "changed": ["the lock"]})
        report.check(f"no link without a page of the changes: {server}, {number}", found == ([
            "This pull request changes the lock. Look at that change first: it decides what this check can say."],
            lines[:2]), str(found))
    os.environ.update({key: value for key, value in usual.items() if value is not None})
    for key in [key for key, value in usual.items() if value is None]:
        del os.environ[key]
    # An old baseline. The gate's advice is right for one that a person records. A branch gets its own by a push.
    usual, os.environ["GITHUB_EVENT_NAME"] = os.environ.get("GITHUB_EVENT_NAME"), "pull_request"
    aged = ("The baseline's runs were timestamped 45 days before the new ones. A change outside the code since then, "
            "such as the model behind an API, can be in this comparison too.")
    text = GATE_TEXT.replace("- `a`\n\n", f"- `a`\n\n{step.format('its code').strip()} {aged} {RECORD_AGAIN}\n\n")
    text = text.replace("5 runs before and 5 now.", f"5 runs before and 5 now. {aged} {RECORD_AGAIN}")
    for baseline, way in (
            ({**at, "branch": "main"}, "The next push to `main` that runs this check records a newer baseline. Update "
             "this pull request after it."),
            ({**at, "branch": "release/1.x"}, "The next push to `release/1.x` that runs this check records a newer "
             "baseline. Update this pull request after it."),
            ({**at, "branch": "a`b"}, "The next push to ``a`b`` that runs this check records a newer baseline. Update "
             "this pull request after it."),
            ({"kind": "file", "commit": "c" * 40}, RECORD_AGAIN),
            ({"kind": "release", "commit": "c" * 40}, RECORD_AGAIN)):
        found = shown(text=text, baseline=baseline)[2]
        report.check(f"an old baseline, {baseline.get('branch', baseline['kind'])}: the comment says how to get a "
                     "newer one", found.count(f"{aged} {way}") == 2 and found.count(RECORD_AGAIN)
                     == 2 * (way == RECORD_AGAIN), found)
    os.environ.pop("GITHUB_EVENT_NAME")
    if usual is not None:
        os.environ["GITHUB_EVENT_NAME"] = usual
    old = {"passed_over": {"run": 120, "attempt": 1, "commit": "d" * 40, "state": "worse"}}
    red = shown(baseline={**at, **old})[2]
    green = shown("better, so the check passes", result="success", verdict="pass", baseline={**at, **old})[2]
    said = "A newer baseline was passed over: run 120, at dddddddd."
    report.check("a baseline that was passed over: under the answer of a red check, in the fold of a green one",
                 red.split("\n\n")[1].startswith(said) and green.index("<details>") < green.index(said)
                 < green.index("</details>"), f"{red}\n{green}")
    for word in ("not compared, but", "recorded, not compared, so"):
        found = shown(f"{word} the check passes", result="success", verdict="pass", **files)[2]
        report.check("a green one that compared nothing: no numbers can hide an easier test, so it speaks of none",
                     found.startswith(f"### TallyLock: {word} this check is green\n\nNo file matches ")
                     and found.endswith(f"\n\n{END.format(CODE)}") and not re.search(r"evals/|p\.txt|c\.py", found),
                     found)
    found = shown(notes=["test_unseen"])[2]
    report.check("that a changed test can go unnoticed is said to who set the check up, and not in the comment",
                 found == RED + END.format(CODE), found)
    for case, more, first, said in (
            ("nothing to compare", {"verdict": None, **files, "lost": []}, "no answer, and this check is red",
             "The check left no receipt file for this commit, so there is nothing to compare. Open [the log of this "
             "check](https://github.com/owner/demo/actions/runs/500/attempts/1)."),
            ("a comment job that failed", {"code": 5, **files, "lost": []}, "no answer, and this check is red",
             "The comment job could not decide. See its log."),
            ("a comment job that failed before it knew the base commit", {"code": 5, "base": None, "baseline": None},
             "no answer, and this check is red", "The comment job could not decide. See its log."),
            ("a baseline that is not one", {"stopped": "baseline_refused"}, "not compared, so this check is red",
             f"- Fails the check: {action.SENTENCES['baseline_refused']}")):
        found = shown(**more)[2]
        report.check(f"{case}: the comment says no more than it knows", found
                     == f"### TallyLock: {first}\n\n{said}\n\n{END.format('')}", found)
    for text, verdict, result, said in (
            ("better, so the check passes", "pass", "failure", "GitHub says that the check job ended as failure, and "
             "this comparison does not show why. Open [the log of this check](https://github.com/owner/demo/actions/"
             "runs/500/attempts/1)."),
            ("worse, so the check fails", "blocked", "success", "The check job passed, but the same comparison, made "
             "again outside the job that ran this pull request's code, does not. Find out why before you merge.")):
        found = shown(text, result=result, verdict=verdict)
        report.check(f"the check job's {result} and this answer do not agree: the comment says so under the answer",
                     found[0] == "blocked" and found[2].split("\n\n")[1] == said, found[2])
    # The two steps of the workflow file have different options.
    usual, os.environ["GITHUB_JOB"] = os.environ.get("GITHUB_JOB"), "comment"
    steps = action.action_steps(STEPS.replace(CHECK_WITH, f"          max-failed-runs: 1\n{CHECK_WITH}"))
    apart = "The check ran with `max-failed-runs: 1`, and this comment step did not. Add the line there too."
    for text, verdict, result, at, said in (
            ("better, so the check passes", "pass", "failure", 1, "GitHub says that the check job ended as failure, "
             f"and this comparison does not show why. {apart}"),
            ("worse, so the check fails", "blocked", "success", 1, "The check job passed, but the same comparison, "
             f"made again outside the job that ran this pull request's code, does not. {apart}"),
            ("better, so the check passes", "pass", "success", -2, apart),
            ("worse, so the check fails", "blocked", "failure", -2, apart)):
        found = shown(text, result=result, verdict=verdict, steps=steps)[2]
        report.check(f"the check and the comment have different options, {verdict} here and {result} there: said once",
                     found.split("\n\n")[at] == said and found.count(apart) == 1, found)
    if usual is None:
        del os.environ["GITHUB_JOB"]
    else:
        os.environ["GITHUB_JOB"] = usual
    # Which options make a check looser. One that is added must find its place here too.
    kinds = (("baseline", "none", True), ("baseline", "release:v1", False), ("baseline-prereleases", "true", False),
             ("on-no-baseline", "pass", True), ("on-no-baseline", "block", False), ("allow-unknown", "cost", True),
             ("on-lock-change", "accept", True), ("on-tolerance-widen", "accept", True), ("max-failed-runs", "1", True),
             ("on-identical", "block", False), ("on-identical", "note", False), ("require-timestamp", "false", False),
             ("require-timestamp", "true", False), ("require-immutable-baseline", "true", False),
             ("require-immutable-baseline", "false", True), ("anchor-baseline", "release:v1", False),
             ("rule", "exact", False), ("on-unclear", "block", False), ("min-detectable", "0.11", True),
             ("min-detectable", "0.05", False), ("score-direction", "lower", False), ("score-tolerance", "0.01", True),
             ("on-command-change", "accept", True), ("on-dataset-unknown", "block", False),
             ("allow-dirty", "true", True))
    found = [action.chosen_options({**action.POLICY_INPUTS, name: value}) for name, value, _ in kinds]
    wanted = [([f"`{name}: {value}`"], []) if weak else ([], [f"`{name}: {value}`"]) for name, value, weak in kinds]
    report.check("each option that lets more through is called looser, and no other", found == wanted
                 and {name for name, _, _ in kinds} == set(action.POLICY_INPUTS), str(found))
    options = action.chosen_options({**plain, "require-immutable-baseline": "false"})
    report.check("with baseline: branch a baseline that can be changed is the anchor, and using it is no loss",
                 options == ([], ["`require-immutable-baseline: false`"]), str(options))


def no_numbers(report, action, state):
    """The job summary of a check that compared nothing: it names a change of the check itself, and nothing that the
    numbers cannot show. A check can also stop before it has read its inputs."""
    page, gate, usual = WORK/"pieces"/"page.md", WORK/"pieces"/"page.json", os.environ.get("GITHUB_STEP_SUMMARY")
    os.environ["GITHUB_STEP_SUMMARY"] = str(page)
    known = {"inputs": {"name": "release", "baseline": "branch", "lock": "evals/lock.json"}, "changed": ["the lock"],
             "test": [["evals/a.py", True], ["evals/b.py", False]], "named": [["c.txt", True]]}
    gate.write_text(json.dumps({"format": action.GATE_FORMATS[0], "verdict": "pass", "reasons": []}))
    for case, line, values, first, rest in (
            ("that stopped in the middle", "could not complete.", {**known, "code": 5}, 1, 0),
            ("that stopped before its inputs", "could not complete.", {"code": 5}, 0, 0),
            ("that had nothing to compare", "passed, not compared.", {**known, "gate_report": str(gate)}, 1, 0),
            ("that blocked for no baseline", "blocked.", {**known, "gate_report": str(gate)}, 1, 0),
            ("that compared", "passed, better.", {**known, "gate_report": str(gate)}, 1, 1),
            ("that found a loss", "blocked, worse.", {**known, "gate_report": str(gate)}, 1, 1)):
        page.unlink(missing_ok=True)
        state.save(values)
        state.path("summary.md").write_text(f"## TallyLock release check: {line}\n\nThe text.\n")
        action.check_summary(state)
        text = page.read_text()
        found = [text.count(said) for said in (
            "This pull request changes the lock. Look at that change first: it", "- This pull request changes "
            "`evals/a.py`, which can", "\n- `evals/b.py` changed after", "- This pull request changes `c.txt`, which")]
        report.check(f"the summary of a check {case} names what the pull request changes", text.startswith(
            f"## TallyLock release check: {line}\n") and found == [first, rest, rest, rest], text)
    event = os.environ.get("GITHUB_EVENT_NAME")
    for name, kind, way in (
            ("pull_request", "branch", "The next push to `main` that runs this check records a newer baseline. Update "
             "this pull request after it."),
            ("merge_group", "branch", "The next push to `main` that runs this check records a newer baseline."),
            ("push", "release", RECORD_AGAIN)):
        page.unlink(missing_ok=True)
        os.environ["GITHUB_EVENT_NAME"] = name
        state.save({"gate_report": str(gate), "inputs": known["inputs"], "baseline": {
            "kind": kind, "branch": "main", "commit": "c" * 40}, "notes": ["pr_not_stored"]})
        state.path("summary.md").write_text(f"## TallyLock release check: passed, better.\n\nOld. {RECORD_AGAIN}\n")
        action.check_summary(state)
        text = page.read_text()
        report.check(f"an old baseline, {kind}, {name}: the summary says how to get a newer one", f"\n\nOld. {way}\n"
                     in text, text)
    for key, value in (("GITHUB_EVENT_NAME", event), ("GITHUB_STEP_SUMMARY", usual)):
        os.environ.pop(key)
        if value is not None:
            os.environ[key] = value


def two_files(report, action):
    """A comment belongs to the check of one workflow file. The check of another file with the same name has its own."""
    real = action.workflow_path, action.content_at
    flow, commit, answer = ".github/workflows/{}.yml".format, "a" * 40, (500, 1, "a" * 40, "pass", "better", "main")
    # The file stands in the hidden third line, whatever its name is, and older versions pass over it.
    for name in ("tallylock", "a-->b", "é; 1.1 x", "x" * 180):
        action.workflow_path = lambda: flow(name)
        body = action.compose("release", "text\n", answer, None, False)
        found = [action.owner_of(body), action.read_answers(body)["answers"], released.read_answers(body)["answers"]]
        report.check(f"the comment of {name[:20]}.yml says so in its hidden line, and keeps its answers", found == [
            flow(name), [answer], [answer[:5]]] and body.count("-->") == 3 and body.endswith(" -->\ntext\n"), body)
    for path in ("../../pulls", ".github/workflows/../tone.yml", ".github/workflows/a/tone.yml", ".github/tone.yml",
                 "tone.yml", "/.github/workflows/tone.yml", ".github/workflows/tone.txt", ".github/workflows/.yml",
                 ".github/workflows/to\nne.yml", ".github/workflows/tone.yml\n"):
        body = body.replace(body.split("workflow ")[1].split(" ")[0], urllib.parse.quote(path, safe=""))
        report.check(f"no owner of a comment: {path!r}", action.owner_of(body) is None and urllib.parse.quote(
            path, safe="") in body, body)
    old = "\n".join([action.marker("release"), "<!-- tallylock-action answers: dropped=0.0 edited=0" + "".join(
        f"; {number}.1 {commit} pass better" for number in (2, 3)) + " -->",
        f"<!-- tallylock-action bases: 2.1 {'b' * 60}; 3.1 {'c' * 60} -->", ""])
    seen = []
    for size in range(action.COMMENT_LIMIT - 1200, action.COMMENT_LIMIT - 200, 10):
        body = action.compose("release", "x" * size, answer, old, False)
        third = body.split("\n")[2]
        seen.append(("bases and workflow" if "bbb" in third else "workflow") if "workflow" in third else "nothing")
        if seen[-1] != "nothing" and (len(body) > action.COMMENT_LIMIT or action.owner_of(body) != flow(name)):
            seen.append(f"{len(body)}: {third}")
    report.check("a comment that is nearly too long loses the base branches first, then whose it is", [
        word for number, word in enumerate(seen) if word not in seen[:number]] == [
            "bases and workflow", "workflow", "nothing"] and seen == sorted(seen, key=[
                "bases and workflow", "workflow", "nothing"].index), str(seen)[:900])
    action.workflow_path = lambda: flow("tone")
    named = {word: STEPS.replace("          lock:", f"          name: {name}\n          lock:", times)
             for word, name, times in (("other name", "x", 2), ("a name out of an expression", "${{ x }}", 2),
                                       ("other name in one step", "x", 1))}
    texts, asked = {flow(word): text for word, text in {"same": STEPS, **named}.items()}, []

    def there(path, _1, _2, checkout):
        asked.append(path)
        if path in (flow("down"), "tools/down/action.yml"):
            raise action.Stop(5, None, "The GitHub API could not be read.")
        return texts[path].encode() if path in texts else None
    job = "on: pull_request\njobs:\n  check:\n    {}uses: {}\n    with:\n      name: release\n".format
    part = "name: x\nruns:\n  using: composite\n  steps:\n    - uses: {}\n      with:\n        name: {}\n".format
    ours = "TriplePassLabs/tallylock-action@v2"
    texts.update({flow(word): job(*uses) for word, uses in {
        "calls": ("", "./.github/workflows/same.yml"), "calls one without it": ("", "./.github/workflows/a.yaml"),
        "calls another": ("", "'acme/shared/.github/workflows/check.yml@v1'"),
        "calls none": ("steps:\n    - ", "actions/checkout@v7\n# uses: ./.github/workflows/same.yml"),
        "from elsewhere": ("steps:\n    - ", '"acme/shared/check@v1"'),
        "of GitHub": ("steps:\n    - ", "Actions/checkout@v7\n    - uses: github/codeql-action/init@v4\n    - uses: "
                      f"docker://alpine:3.21\n    - uses: {ours}\n      with:\n        name: x\n    - uses: "
                      "\"TriplePassLabs/tallylock-action/comment@v2\"\n      with:\n        name: x"),
        "both": ("steps:\n    - ", f"acme/x@v1\n    - uses: {ours}\n      with:\n        name: release"),
        "bare": ("steps:\n    - ", f"actions/checkout@v7\n    - uses: {ours}"),
        "on one line": ("steps:\n    - ", f"actions/checkout@v7\n    - {{uses: {ours}, with: {{name: release}}}}"),
        **{name: ("steps:\n    - ", f"./tools/{name} # ours") for name in (
            "check", "any", "flat", "setup", "outer", "loop", "deep0", "down", "gone", "inner")},
        "outside": ("steps:\n    - ", "./../../x")}.items()})
    texts.update({"tools/any/action.yaml": part(ours, "${{ inputs.a }}"), "tools/flat/action.yml": part(
        ours, "release").replace("\n    ", "\n  "),
                  ".github/workflows/a.yaml": job("steps:\n    - ", "actions/checkout@v7"),
                  **{f"tools/{name}/action.yml": part(*uses) for name, uses in {
                      "check": (ours, "release"), "setup": ("actions/setup-python@v6", "release"),
                      "outer": ("./tools/check/", "x"), "loop": ("./tools/loop", "x"), "inner": ("acme/x@v1", "x"),
                      **{f"deep{number}": (f"./tools/deep{number + 1}", "x") for number in range(99)}}.items()}})
    action.content_at = there

    def comment(number, owner, name="release", login=action.BOT_NAME):
        quoted = owner and urllib.parse.quote(flow(owner), safe="")
        third = f"<!-- tallylock-action bases: workflow {quoted} -->" if owner else ""
        return {"id": number, "user": {"login": login, "type": "Bot"}, "body": "\n".join([
            action.marker(name), "<!-- tallylock-action answers: dropped=0.0 edited=0 -->", third, "text"])}
    def old_one(number, owner):
        """A comment that says already that it is out of date."""
        item = comment(number, owner)
        return {**item, "body": action.retired(item["body"], False)}
    for what, items, mine, others, *left in (
            ("none", [], [], []), ("one from an older version", [comment(5, None)], [5], []),
            ("our own", [comment(5, "tone")], [5], []),
            ("two of ours", [comment(7, "tone"), comment(5, "tone")], [5, 7], []),
            ("two from an older version", [comment(7, None), comment(5, None)], [5, 7], []),
            ("ours and an older one from an older version", [comment(7, "tone"), comment(5, None)], [7], []),
            ("ours and an older one of a file that is gone", [comment(5, "none"), comment(6, "tone")], [6], [], 5),
            ("ours and a newer one of a file whose check has another name now", [
                comment(5, "tone"), comment(6, "other name")], [5], [], 6),
            ("one from an older version and one of a file that is gone", [
                comment(5, "none"), comment(6, None)], [6], [], 5),
            ("two of files that are gone", [comment(6, "nobody"), comment(5, "none")], [5], [], 6),
            ("one that is out of date", [old_one(5, "none")], [], []),
            ("one that is out of date, and one of a file that is gone", [old_one(5, "none"), comment(6, "nobody")], [6],
             []), ("ours and one that is out of date", [old_one(5, "none"), comment(6, "tone")], [6], []),
            ("our own that is out of date, because the check has its name again", [old_one(5, "tone")], [5], []),
            ("one that is out of date, of a file that has the check again", [old_one(5, "same")], [], ["same"]),
            ("that of another file", [comment(5, "same")], [], ["same"]),
            ("ours and that of another file", [comment(5, "same"), comment(6, "tone")], [6], ["same"]),
            ("that of a file that is gone", [comment(5, "none")], [5], []),
            ("that of a file whose check has another name now", [comment(5, "other name")], [5], []),
            ("that of a file whose comment step has the name still", [comment(5, "other name in one step")], [], []),
            ("that of a file whose name nobody knows", [comment(5, "a name out of an expression")], [], []),
            ("that of a file that cannot be read now", [comment(5, "down")], [], []),
            ("that of a file that calls a workflow with one", [comment(5, "calls")], [], ["calls"]),
            ("that of a file that calls one without it", [comment(5, "calls one without it")], [5], []),
            ("that of a file that calls one elsewhere", [comment(5, "calls another")], [], []),
            ("that of a file with an action from elsewhere", [comment(5, "from elsewhere")], [], []),
            ("ours, and that of a file with an action from elsewhere", [
                comment(5, "from elsewhere"), comment(6, "tone")], [6], []),
            ("that of a file whose own action has one from elsewhere", [comment(5, "inner")], [], []),
            ("that of a file with the check and an action from elsewhere", [comment(5, "both")], [], ["both"]),
            ("that of a file with GitHub's own actions", [comment(5, "of GitHub")], [5], []),
            ("that of a file with a step that is not read", [comment(5, "on one line")], [], []),
            ("that of a file whose check has no inputs", [comment(5, "bare")], [], ["bare"]),
            ("that of a file that calls neither", [comment(5, "calls none")], [5], []),
            ("that of a file whose own action has one", [comment(5, "check")], [], ["check"]),
            ("that of a file whose own action has one of any name", [comment(5, "any")], [], []),
            ("that of a file whose own action has its steps as far left", [comment(5, "flat")], [], ["flat"]),
            ("that of a file whose check moved away, with an own action", [comment(5, "setup")], [5], []),
            ("that of a file whose own action uses another", [comment(5, "outer")], [], ["outer"]),
            ("that of a file whose own action uses itself", [comment(5, "loop")], [5], []),
            ("that of a file whose own actions never end", [comment(5, "deep0")], [], []),
            ("that of a file whose own action is not there", [comment(5, "gone")], [5], []),
            ("that of a file that names an action outside", [comment(5, "outside")], [], []),
            ("one of another check, and one of a person", [comment(5, None, "x"), comment(6, None, login="me")], [],
             [])):
        found = action.own_comments([items], "release", "")
        report.check(f"which comment is ours, with {what}", ([item["id"] for item in found[0]], [
            item["id"] for item in found[1]], found[2]) == (mine, left, [flow(name) for name in others]), str(found))
    report.check("nothing outside the repository is asked for, and few files for one that never ends", not [
        path for path in asked if ".." in path] and sum("deep" in path for path in asked) <= action.HUB_READS + 2,
                 str(asked))
    # The check of this very file had another name before, and its old comment is there.
    asked.clear()
    first = "      - uses: actions/checkout"
    one, both = STEPS.replace("          lock:", "          name: {}\n          lock:", 1), STEPS + STEPS[STEPS.index(
        "  check:"):].replace("          lock:", "          name: old\n          lock:")
    for what, now, left in (
            ("a new name", STEPS, [5]), ("two checks, one with that name", both, []),
            ("that name in the step of the check only", one.replace("{}", "old"), []),
            ("that name in the step of the comment only", STEPS.replace("          lock:", "          name: old\n"
                                                                        "          lock:").replace("old", "x", 1), []),
            ("a name out of an expression", one.replace("{}", "${{ matrix.eval }}"), []),
            ("no check", None, [5]), *((what, STEPS.replace(first, f"      - uses: {uses}\n{first}"), left) for (
                what, uses, left) in (
                ("a step from elsewhere", "astral-sh/setup-uv@v5", [5]),
                ("one with inputs", "acme/x@v1\n        with:\n          version: 1\n          cache: 'true'", [5]),
                ("one that gets that name", "acme/x@v1\n        with:\n          gate: old", []),
                ("one that gets that name in a line", "acme/x@v1\n        with:\n          args: --gate old -v", []),
                ("one that gets an expression", "acme/x@v1\n        with:\n          gate: ${{ matrix.eval }}", []),
                ("one whose inputs nobody reads", "acme/x@v1\n        with: {gate: old}", []),
                ("one from elsewhere that nobody reads", "actions/x@v1\n      - {uses: acme/x@v1}", []),
                ("a workflow from elsewhere", "actions/x@v1\n  y:\n    uses: acme/x/.github/workflows/y.yml@v1", [])))):
        texts[flow("tone")] = now
        texts.pop(flow("tone")) if now is None else None
        items = [comment(5, "tone", "old"), comment(6, "tone"), comment(7, "none", "old"), comment(8, None, "old"),
                 comment(9, "tone", "old", "me"), {**comment(4, "tone", "old"), "body": action.retired(
                     comment(4, "tone", "old")["body"], False)}]
        found = [action.own_comments([part], "release", "") for part in (items, [items[0]], items[2:])]
        report.check(f"the old comment of a check whose file has {what} now", [[[item["id"] for item in part[place]] for
                     place in (0, 1)] for part in found] == [[[6], left], [[], left], [[], []]] and not any(
                         part[2] for part in found) and {*asked} == {flow("tone")}, f"{found} {asked}")
    texts.pop(flow("tone"), None)
    text = "### TallyLock: better, so this check is green\n\nThe rest.\n\nThis is for commit aaaaaaaa.\n"
    said = (" workflow files use the name `release` for a TallyLock check: {}. Give each a name of its own: the input "
            "`name`, in the step of the check and in the step of its comment.")
    for others, start in (([], None), ([flow("prices")], "Two" + said.format("`prices.yml` and `tone.yml`")), (
            [flow("prices"), flow("a`b")], "3" + said.format("``a`b.yml``, `prices.yml` and `tone.yml`"))):
        found = [action.same_name(text, "release", others, verdict) for verdict in ("pass", "blocked", "error")]
        end, top = [text if not start else text.replace(place, f"\n\n{start}{place}", 1) for place in (
            "\n\nThis is for", "\n\nThe rest")]
        report.check(f"the comment names {len(others)} other workflow files before its last paragraph, and above all "
                     "without an answer", found == [end, end, top], str(found))
    late_list(report, action, comment, answer)
    taken_by_two(report, action, comment, answer)
    action.workflow_path, action.content_at = real
    nobody_writes(report, action, comment, answer)


def one_name(report, action):
    """A pull request adds or changes a workflow file. Both comments of two checks with one name say so at once."""
    real, repo = action.workflow_path, WORK/"one-name"
    action.TOOLS["git"], flow = shutil.which("git"), ".github/workflows/{}.yml".format
    shutil.rmtree(repo, ignore_errors=True)
    (repo/flow("x")).parent.mkdir(parents=True)
    h.sh(["git", "init", "-q", "-b", "main"], cwd=repo)
    own = "TriplePassLabs/tallylock-action"
    no_comment = STEPS[:STEPS.index("  comment:")]
    texts = {"lint": STEPS.replace(own, "acme/lint"), "release": STEPS.replace("pull_request:", "push:"),
             "called": STEPS.replace("pull_request:", "workflow_call:"), "silent": no_comment,
             "tone": STEPS.replace("          lock:", "          name: tone\n          lock:"),
             "target": STEPS.replace("pull_request:", "pull_request_target:"), "calls": (
                 "on: [push, pull_request]\njobs:\n  x:\n    uses: ./.github/workflows/called.yml\n"),
             "later": STEPS.replace("  pull_request:", "  push:\n  # pull_request: soon"),
             "quoted": STEPS.replace("on:\n  pull_request:", "'on': pull_request"),
             "listed": STEPS.replace("on:\n  pull_request:", "on:\n# When.\n\n- push\n- pull_request"),
             "half": no_comment + STEPS[STEPS.index("  comment:"):].replace("          lock:", (
                 "          name: x\n          lock:"))}

    def commit(**files):
        """A commit on top of main. A file without a text is deleted, and "=" stands for a copy of the first one."""
        h.sh(["git", "checkout", "-q", "--detach", "main"], cwd=repo) if base else None
        for name, text in files.items():
            path = repo/(flow(name) if name != "other" else "other.py")
            path.unlink() if text is None else path.write_text(STEPS if text == "=" else text)
        return h.commit(repo, "a commit")
    base = None
    base = commit(tallylock="=", other="1", **texts)
    asked = []

    def found(tested, mine):
        action.workflow_path = lambda: flow(mine)
        asked.clear()
        return [Path(path).stem for path in action.namesakes("release", base, tested, repo, read)]

    def read(path):
        asked.append(path)
        try:
            return h.sh(["git", "show", f"{tested}:{path}"], cwd=repo).encode() if "down" not in path else None
        except Exception:
            return None
    for text, right in (
            ("on: pull_request", True), ("on: [push, pull_request]", True), ("'on': [ 'pull_request' ]", True),
            ("on:\n  pull_request:\n    branches: [main]", True), ("on:\n- push\n- pull_request", True),
            ("on:\n  push:\n  pull_request: # both", True), ("on:\n  \"pull_request\":", True), (
                "on: [push,\n     pull_request]", True), ("on: {push: {}, pull_request: {}}", True),
            ("on : pull_request", True), ("\ufeffon: pull_request", True), ("name: x\n\non: pull_request\njobs:", True),
            ("on:\n  push:\n    branches: [pull_request]", False), ("on: push # not pull_request", False),
            ("on:\n  push: # pull_request:\n  # pull_request:", False), ("on: pull_request_target", False),
            ("on:\n  pull_request_target:\n  pull_request_review:", False), ("on: push\njobs:\n  pull_request:", False),
            ("jobs:\n  pull_request:", False), ("", False)):
        report.check(f"{text!r} {'starts' if right else 'does not start'} on pull requests", action.on_pulls(
            text) is right)
    many = {f"many-{number:02}": "=" for number in range(14)}
    for what, files, mine, wanted, reads in (
            ("a copy of this file", {"prices": "="}, "tallylock", ["prices"], 1),
            ("this file, a copy of another", {"prices": "="}, "prices", ["calls", "listed", "quoted", "tallylock"], 12),
            ("nothing of a workflow", {"other": "2"}, "tallylock", [], 0),
            ("the workflow of the releases", {"release": texts["release"] + "#"}, "tallylock", [], 1),
            ("one that only others call", {"called": texts["called"] + "#"}, "tallylock", [], 1),
            ("one that calls such a one", {"calls": texts["calls"] + "#"}, "tallylock", ["calls"], 2),
            ("one without a comment", {"silent": texts["silent"] + "#"}, "tallylock", [], 1),
            ("one whose comment has another name", {"half": texts["half"] + "#"}, "tallylock", [], 1),
            ("one of another name", {"tone": texts["tone"] + "#"}, "tallylock", [], 1),
            ("one that starts on something else", {"target": texts["target"] + "#"}, "tallylock", [], 1),
            ("one that will start on pull requests", {"later": texts["later"] + "#"}, "tallylock", [], 1),
            ("one that cannot be read", {"down": "="}, "tallylock", [], 1),
            ("one that is gone", {"quoted": None}, "tallylock", [], 0),
            ("the name of this check back", {"tone": "="}, "tone", ["calls", "listed", "quoted", "tallylock"], 11),
            ("fourteen copies", many, "tallylock", sorted(many)[:12], 12)):
        tested = commit(**files)
        names = found(tested, mine)
        report.check(f"which other checks have this name, when a pull request changes {what}", names == wanted and len(
            {*asked}) == reads, f"{names} {asked}")
    action.workflow_path = real


def late_list(report, action, comment, answer):
    """GitHub's list can miss a comment for a moment that was just written. It is not written again, nor deleted."""
    real, old = (action.comment_call, action.edited_by_other), comment(5, "none")
    pull, calls = {"number": 7, "head": answer[2], "base_ref": "refs/heads/main"}, []
    own = {"id": 9, "user": {"login": BOT, "type": "Bot"}}

    def call(_1, _2, method, path, *_, body=None):
        calls.append(method)
        if method == "POST":
            return {**own, "body": body}
        return {"head": {"sha": answer[2]}, "base": {"ref": "main"}} if path == "pulls/7" else [[old]]
    action.comment_call, action.edited_by_other = call, lambda *_: False
    kept, action.workflow_path = action.workflow_path, lambda: ".github/workflows/tone.yml"
    taken = action.own_comments
    action.own_comments = lambda pages, *more: taken([[item for item in page if item["id"] != 5 or calls.count(
        "POST")] for page in pages], *more)
    found = action.post_once(None, "", "release", pull, answer, "text\n", None)
    action.comment_call, action.edited_by_other = real
    action.own_comments, action.workflow_path = taken, kept
    report.check("a new comment that is not in the list yet stays, though one that nobody writes is there", found and (
        found[0], found[1]["id"], [item["id"] for item in found[2]]) == ("posted", 9, [5]) and "DELETE" not in calls
                 and calls.count("POST") == 1, f"{found} {calls}")


def taken_by_two(report, action, comment, answer):
    """The checks of two files take over the same comment at the same time, and the other one writes last. So this one
    starts over, and gets a comment of its own."""
    real = action.comment_call, action.edited_by_other, action.workflow_path
    pull, there, calls = {"number": 7, "head": answer[2], "base_ref": "refs/heads/main"}, {5: comment(5, "none")}, []

    def call(_1, _2, method, path, *_, body=None):
        calls.append(f"{method} {path.split('/')[-1]}" if method != "GET" else method)
        if method == "PATCH":
            mine, there[5] = {**there[5], "body": body}, comment(5, "same")
            return mine
        if method == "POST":
            there[9] = {**comment(9, "tone"), "body": body}
            return there[9]
        return {"head": {"sha": answer[2]}, "base": {"ref": "main"}} if path == "pulls/7" else (
            there[5] if path == "issues/comments/5" else [[*there.values()]])
    action.comment_call, action.edited_by_other = call, lambda *_: False
    action.workflow_path = lambda: ".github/workflows/tone.yml"
    found = [action.post_once(None, "", "release", pull, answer, "text\n\nend\n", None) for _ in "12"]
    action.comment_call, action.edited_by_other, action.workflow_path = real
    report.check("another check takes over the same comment at the same time: each has one of its own then",
                 found[0] is None and found[1] == ("posted", there[9], []) and there[5] == comment(5, "same")
                 and [name for name in calls if name != "GET"] == ["PATCH 5", "POST comments"]
                 and "`same.yml` and `tone.yml`" in there[9]["body"], f"{found} {calls}")


def nobody_writes(report, action, comment, answer):
    """A comment that no check writes any more says so. It keeps what its hidden lines hold, and counts its answers."""
    real = action.comment_call, action.edited_by_other
    flow = ".github/workflows/{}.yml".format
    red = (400, 2, "b" * 40, "blocked", "worse", "main")
    said = ("\n### TallyLock: this comment is out of date\n\n{} has no check with the name `release` any more. The "
            "newest answers stand in the other comments.\n")
    count = "\nEarlier checks of this pull request: 2, and 1 was red.\n"
    other = "\nSomebody else edited this comment, so earlier answers may be missing or changed.\n"
    kept, action.workflow_path = action.workflow_path, lambda: flow("a`b")
    body = action.compose("release", "### TallyLock: better\n", answer, action.compose(
        "release", "x\n", red, None, False), False)
    action.workflow_path = kept
    for what, text, edited, wanted in (
            ("with a red and a green answer", body, False, said.format("``a`b.yml``") + count),
            ("that a person edited", body, True, said.format("``a`b.yml``") + count + other),
            ("with other ends of its lines", body.replace("\n", "\r\n"), False, said.format("``a`b.yml``") + count),
            ("without an answer", comment(5, "none")["body"], False, said.format("`none.yml`")),
            ("whose hidden line nobody can read", comment(5, "none")["body"].replace("dropped", "x"), False,
             said.format("`none.yml`") + other)):
        found = action.retired(text, edited)
        report.check(f"a comment that nobody writes any more, {what}: it says so, and keeps its answers", found.split(
            "\n", 3)[3] == wanted[1:] and action.read_answers(found) == {**action.read_answers(text), "edited": bool(
                edited or action.read_answers(text)["edited"])} and action.owner_of(found) == action.owner_of(text)
                     and action.retired(found, False) == found, found)
    found = action.retired(body.replace("comment: release", "comment: tone"), False)
    report.check("such a comment of a check with a name of its own", "\n### TallyLock (tone): this comment is out of "
                 "date\n\n``a`b.yml`` has no check with the name `tone` any more. " in found, found)
    first, second = comment(5, "none"), comment(6, "gone")
    for what, now, wanted in (("both", {}, [5, 6]), ("not one that changed in between", {5: "new"}, [6]),
                              ("not one that cannot be read now", {5: None}, [6])):
        calls = []

        def call(_1, _2, method, path, *_, body=None):
            number = int(path.split("/")[-1])
            calls.append((method, number, body))
            return None if method == "PATCH" else {"body": now.get(number, {5: first, 6: second}[number]["body"])}
        action.comment_call, action.edited_by_other = call, lambda *_: False
        action.retire(None, "", [first, second])
        found = [(number, text) for method, number, text in calls if method == "PATCH"]
        report.check(f"comments that nobody writes any more get their new text: {what}", found == [
            (number, action.retired({5: first, 6: second}[number]["body"], False)) for number in wanted],
                     str(calls))
    action.comment_call, action.edited_by_other = real



def under_github(report, action):
    """Which files under .github/ belong to this check: those that its workflow file names, or a file that it names."""
    real = action.workflow_path
    action.workflow_path = lambda: ".github/workflows/tallylock.yml"
    run, scripts = "jobs:\n  check:\n    steps:\n      - run: {}\n", ".github/scripts"
    use = "jobs:\n  check:\n    steps:\n      - uses: {}\n"
    files = {f"{scripts}/a.py": "import helpers\nopen('.github/data/b.csv')\n", f"{scripts}/lib/helpers.py": "open(\"'",
             ".github/data/b.csv": "1\n", ".github/data/c.csv": "2\n", ".github/my tools/d.py": "print()\n",
             ".github/actions/setup/action.yml": "runs:\n  steps:\n    - run: x\n",
             ".github/actions/setup/run.sh": "echo\n", ".github/workflows/eval.yml": run.format("bash .github/x.sh"),
             ".github/actions/setup/page.md": "See .github/CODEOWNERS.\n", ".github/actions/x/action.yml": "runs:\n",
             ".github/x.sh": "echo\n", ".github/CODEOWNERS": "* @a\n", "ci/act/action.yaml": run.format(
                 "bash .github/x.sh"), ".github/workflows/other.yml": "on: push\n"}
    big = [f".github/actions/big/{name}" for name in ("action.yml", *range(action.HUB_READS))]
    files.update({path: "x\n" for path in big})
    every = sorted(path for path in files if path.startswith(".github/"))
    a, b, c, x, setup = f"{scripts}/a.py", ".github/data/b.csv", ".github/data/c.csv", ".github/x.sh", [
        f".github/actions/setup/{name}" for name in ("action.yml", "page.md", "run.sh")]
    data, script = [b, c], [a, f"{scripts}/lib/helpers.py", b, c]
    for what, text, wanted in (
            ("names nothing", run.format("python evals/run.py"), []),
            ("names a file, which counts with its folder", run.format(f"cat {b}"), data),
            ("names a script, which names a file elsewhere", run.format(f"python {a}"), script),
            ("names it from the workspace", run.format(f'cat "$GITHUB_WORKSPACE/{b}"'), data),
            ("names a folder", f"{run.format('python a.py')}        working-directory: {scripts}/\n", script),
            ("names it in another way", run.format("cat .github//scripts/../data/./b.csv"), data),
            ("names a folder in another way", run.format("ls .github/./data"), data),
            ("names a file whose line goes on", run.format(f"|\n          python {scripts}/a.py\\\n            --fast"),
             script), ("names a folder whose line goes on", run.format(
                 "|\n          cat .github/data/\\\n          b.csv"), data),
            ("names a file in one line with its end", run.format(f'"cat {b}\\n"'), data),
            ("names a file with a blank", run.format('python ".github/my tools/d.py"'), [".github/my tools/d.py"]),
            ("names a file that is not there", run.format("python a.py > .github/data/out.txt"), data),
            ("names a file right under .github", run.format(f"bash {x}"), [x]),
            ("names another workflow file", run.format("cat .github/workflows/eval.yml"),
             [".github/workflows/eval.yml", x]),
            ("uses an action", use.format("./.github/actions/setup"), setup),
            ("uses an action with many files, of which one is read", use.format("./.github/actions/big"), big),
            ("names a file of an action", run.format("bash .github/actions/setup/run.sh"), setup),
            ("uses an action elsewhere, which names a script", use.format("./ci/act"), [x]),
            ("calls a workflow, which names a script", "jobs:\n  check:\n    uses: './.github/workflows/eval.yml'\n",
             [".github/workflows/eval.yml", x]),
            ("names a file beside an action of another repository", use[:-3].replace("uses: ", "") + "{uses: "
             f"actions/setup-python@v6, with: {{cache-dependency-path: {x}}}}}\n", [x]),
            ("names two files in a list", run.format("x") + f"        env: {{A: [{x}, {b}]}}\n", [b, c, x]),
            ("names a path with a choice", run.format(f"cat {scripts}/{{a,b}}.py"), every),
            ("uses an action of a repository with that name", use.format("acme/.github/actions/x@v1"), []),
            ("names a glob", run.format("cat .github/data/*.csv"), data), ("names a path with a variable", run.format(
                f"bash {scripts}/$NAME.sh"), every), ("names a path with an expression", run.format(
                    f"bash {scripts}/${{{{ matrix.name }}}}.sh"), every),
            ("names all of .github", run.format("cp -r .github out"), every),
            ("uses a workflow of another repository",
             "jobs:\n  check:\n    uses: owner/a/.github/workflows/eval.yml@v1\n", []),
            ("names one only in a comment", f"# see {a}\n{run.format('make')}", []),
            ("names some only as a filter", f"on:\n  push:\n    paths:\n      - '.github/**'\n\n      - {a}\n"
             f"{run.format('make')}", []), ("speaks of a page", run.format("curl https://a.github.io/.github-x"), []),
            ("cannot be read", None, every)):
        texts = {**files, ".github/workflows/tallylock.yml": text}
        found = action.used_there(every, {*texts}, lambda path: texts[path] and texts[path].encode())
        report.check(f"a workflow file that {what}: these files under .github belong to the check", found == [
            path for path in every if path in wanted], str(found))
    many = {f"{scripts}/{number}.sh": "echo\n" for number in range(20)}
    texts, asked = {**many, ".github/workflows/tallylock.yml": run.format(f"cp -r {scripts} out")}, []
    found = action.used_there([".github/CODEOWNERS"], {*texts}, lambda path: asked.append(path) or texts[path].encode())
    report.check("a check reads few files for that, and then every one belongs to it", found == [".github/CODEOWNERS"]
                 and len(asked) == action.HUB_READS, f"{found} {len(asked)}")
    flow, names = ".github/workflows/tallylock.yml", {".github/CODEOWNERS", x, "evals/run.py"}
    found = action.changed_here({"lock": None, "baseline": "branch"}, {flow, *names}, {flow, *names}, lambda path: {
        flow: use.format("./ci/act"), "ci/act/action.yaml": files["ci/act/action.yaml"]}.get(path, "").encode())
    report.check("only a file that the check uses changes it, and the others are kept for the fold", found == {
        "changed": ["the workflow file"], "hub": [], "other_hub": [".github/CODEOWNERS", x]}, str(found))
    found = action.changed_here({"lock": None, "baseline": "branch"}, names, {flow, *names}, lambda path: run.format(
        f"bash {x}").encode())
    report.check("one that it uses changes it", found == {
        "changed": ["another file under .github"], "hub": [x], "other_hub": [".github/CODEOWNERS"]}, str(found))
    gone = [f"{scripts}/gone.py", f"{scripts}/helpers.py"]
    found = action.used_there([".github/CODEOWNERS", *gone], {".github/workflows/tallylock.yml"}, lambda _: run.format(
        f"python {gone[0]}").encode())
    report.check("a file that is taken away and is still named belongs to it, and so does what was beside it",
                 found == gone, str(found))
    action.workflow_path = real
    # The words, with links.
    pull = {"number": 7}
    page = "https://github.com/owner/demo/pull/7/files#diff-"
    link = {path: f"[`{path}`]({page}{hashlib.sha256(path.encode()).hexdigest()})" for path in every}
    inputs = {"baseline": "branch", "lock": None}
    for hub, said in (([a], link[a]), ([a, b, c], f"{link[a]}, {link[b]} and {link[c]}"),
                      ([a, b, c, x, *setup], f"{link[a]}, {link[b]}, {link[c]} and 4 more files under .github/")):
        found = action.first_looks({"pull": pull, "inputs": inputs, "changed": ["another file under .github"],
                                    "hub": hub})[0]
        report.check(f"{len(hub)} files that the check uses are named with links", found == [
            f"This pull request changes {said}. Look at that change first: it decides what this check can say."],
                     str(found))
    flow, owners, other = ".github/workflows/other.yml", ".github/CODEOWNERS", ".github/workflows/eval.yml"
    end = "which this check's workflow file does not name."
    why = "A workflow can write comments and delete artifacts, so look at"
    for names, said in (([], []), ([owners], [f"This pull request also changes {link[owners]}, {end}"]), (
            [owners, flow], [f"This pull request also changes {link[flow]}, {end} {why} that change too.",
                             f"This pull request also changes {link[owners]}, {end}"]),
            ([other, flow], [f"This pull request also changes {link[other]} and {link[flow]}, {end} {why} those "
                             "changes too."])):
        found = action.other_hub({"pull": pull, "other_hub": names})
        report.check(f"{len(names)} other files under .github are named in the fold", found == said, str(found))


def last_look(report, action):
    """The check looks for its baseline again after its runs. It waits for a run of the base branch only when that run
    began by itself, is the first attempt, and can still leave a receipt file."""
    names = ("Runs", "look_again", "resolve_anchor", "api_or_missing", "content_at", "workflow_path", "time")
    real, base, release = {name: getattr(action, name) for name in names}, "a" * 40, {"tag": "v1.0.0"}
    run, at = {"id": 7, "event": "push", "run_attempt": 1, "status": "in_progress", "head_sha": base}, {
        "candidate": "c" * 40, "base": base, "pull": {"base_ref": "refs/heads/main"}, "tallylock": "x",
        "baseline": {"kind": "branch"}, "anchor": None}

    def look(found, states=(), event="pull_request", text=STEPS, error=None, first=True, named=None, missing=None,
             **more):
        """(waits, looks, what the summary gets to know, the log) when the search finds these commits one after the
        other, and GitHub says these states of the run one after the other. first: whether the look before the runs
        found a baseline. missing: why no release can be read. The looks have an R at the end for a look for one."""
        waits, looks, later, states, found = [], [], {}, list(states), list(found)
        held = {**at, "inputs": {"name": "release", "anchor_baseline": named}}
        if not first:
            held["baseline"] = {"kind": "branch_missing"}
            held.pop("anchor")

        class Runs:
            def __init__(self, *_):
                self.answers = {}

            def pages(self, *_):
                return [[{**run, **more}] * bool(states or more)]

            def unfinished(self, item):
                return real["Runs"].unfinished(self, item)

            def artifacts(self, item):
                """GitHub's list of them, which is asked for once."""
                return self.answers.setdefault(item.get("id"), item.get("made", []))

        def search(*_, **__):
            looks.append("L")
            if error:
                raise action.Stop(*error)
            commit = found.pop(0) if found else None
            held["baseline"] = {"kind": "branch" if commit else "branch_missing"}
            return {"commit": commit}

        def second(*_):
            looks.append("R")
            if missing:
                raise action.Stop(*missing)
            return release

        def asked(where, *_, **__):
            state = states.pop(0) if len(states) > 1 else states[0]
            return state and {**run, **(state if isinstance(state, dict) else {"status": state})}
        action.Runs, action.look_again, action.api_or_missing, action.resolve_anchor = Runs, search, asked, second
        action.content_at, action.workflow_path = lambda *_: text and text.encode(), lambda: "x.yml"
        action.time = types.SimpleNamespace(sleep=waits.append)
        before, os.environ["GITHUB_EVENT_NAME"] = os.environ.get("GITHUB_EVENT_NAME"), event
        out = io.StringIO()
        try:
            with contextlib.redirect_stdout(out):
                action.check_look(types.SimpleNamespace(load=lambda: held, update=later.update, note=lambda key: (
                    later.setdefault("notes", []).append(key))))
        except action.Stop as stop:
            return stop.reason or stop.code
        finally:
            os.environ.pop("GITHUB_EVENT_NAME")
            if before is not None:
                os.environ["GITHUB_EVENT_NAME"] = before
        return waits, "".join(looks), later, out.getvalue()
    old, going = "b" * 40, "in_progress"
    start = ("The run of the base branch at aaaaaaaa has not ended. This check waits for its receipt file, for 3 "
             "minutes at most.\n")
    over, late = "The wait is over.\n", "It is not there yet, so this check goes on without it.\n"
    sent, stays = [{"id": 9}], "The baseline that was found before stays: No answer.\n"
    for what, wanted, args in (
            ("it ends in the third pause", ([15] * 3, "LL", {}, start + over),
             ([old, base], [going, "queued", "completed"])),
            ("its receipt file comes first", ([15] * 2, "LL", {}, start + over), (
                [old, base], [going, {"made": sent}])),
            ("it never ends", ([15] * 11, "LL", {"later": ["going", base, 7]}, start + late), ([old, old], [going])),
            ("its receipt file comes at the last moment", ([15] * 11, "LL", {}, start + late), ([old, base], [going])),
            ("somebody deletes it", ([15], "LL", {}, start + over), ([None, old], [None])),
            ("it gave results by now", ([], "L", {}, ""), ([base], [going])),
            ("no run of that commit is there", ([], "L", {}, ""), ([old], []))):
        found = look(*args)
        report.check(f"the last look: {what}", found == wanted, str(found))
    for what, more in (("a merge queue", {"event": "merge_group"}), ("a run by hand", {"event_": "workflow_dispatch"}),
                       ("a second attempt", {"run_attempt": 2}),
                       ("a run that waits for an approval", {"status": "waiting"}),
                       ("a run that has its artifact", {"made": sent}), ("a workflow without this check", {
                           "text": "on: push\njobs:\n  test:\n    steps:\n      - run: make test\n"}),
                       ("no workflow file at that commit", {"text": None})):
        by_hand = {"event": "workflow_dispatch"} if more.pop("event_", None) else {}
        kept, run = run, {**run, **by_hand}
        found = look([old], [going], **more)
        run = kept
        report.check(f"the last look does not wait for {what}", found == ([], "L", {}, ""), str(found))
    found = [look([old], [going], error=error) for error in ((5, None, "No answer."), (3, "baseline_refused", ""))]
    report.check("when GitHub does not answer, the baseline from before stays, and a refused one blocks", found == [
        ([], "L", {}, stays), "baseline_refused"], str(found))
    # The release that is compared with too. The one that the first look found is not looked for again.
    none, left = "There is still no baseline: No answer.\n", "The last release is left out: No file.\n"
    unread, wrong, named = (5, None, "No file."), (2, None, "No such release."), "release:v1.0.0"
    for what, wanted, found, more in (
            ("the first look found no baseline, and this one does", ([], "LR", {"anchor": release}, ""), [base], {}),
            ("it found one only after the wait", ([15], "LLR", {"anchor": release}, start + over), [None, base], {
                "states": ["completed"]}),
            ("an older one, and the run of the tested commit goes on", (
                [15] * 11, "LLR", {"later": ["going", base, 7], "anchor": release}, start + late), [old, old], {
                    "states": [going]}),
            ("nothing is there to compare with", ([], "L", {}, ""), [None], {}),
            ("GitHub does not answer", ([], "L", {}, none), [], {"error": (5, None, "No answer.")}),
            ("the release cannot be read", ([], "LR", {"notes": ["anchor_unread"]}, left), [base], {
                "missing": unread}),
            ("the one that anchor-baseline names cannot be read", 5, [base], {"missing": unread, "named": named}),
            ("the one that it names is not there", 2, [base], {"missing": wrong, "named": named})):
        result = look(found, first=False, **more)
        report.check(f"the last look for a release: {what}", result == wanted, str(result))
    for name, value in real.items():
        setattr(action, name, value)


def release_file(report, action):
    """A download that breaks off leaves a part of the file, and gh refuses to write over a file that is there."""
    home, name, data = WORK/"pieces"/"gh", "tallylock-release-aaaaaaaa.tallylock.json", b"0123456789" * 9
    shutil.rmtree(home, ignore_errors=True)
    (home/"assets"/"1").mkdir(parents=True)
    (home/"assets"/"1"/name).write_bytes(data)
    (home/"releases.json").write_text(json.dumps([{"id": 1, "tag_name": "v1.0.0", "assets": [{"name": name}]}]))
    (home/"faults.json").write_text(json.dumps([
        {"call": "RELEASE download v1.0.0", "error": "unexpected EOF", "times": 1, "after": True}]))
    waits, real, before = [], (action.TOOLS.get("gh"), action.time), os.environ.get("MOCK_GH_DIR")
    action.TOOLS["gh"], action.time = h.ROOT/"test"/"mock"/"gh", types.SimpleNamespace(sleep=waits.append)
    os.environ["MOCK_GH_DIR"] = str(home)
    try:
        found = [action.download_asset("v1.0.0", name, home/"to", "test-token").read_bytes() == data for _ in (1, 2)]
    except action.Stop as stop:
        found = stop.message
    action.TOOLS["gh"], action.time = real
    os.environ.pop("MOCK_GH_DIR")
    if before is not None:
        os.environ["MOCK_GH_DIR"] = before
    report.check("a file of a release: the second try writes over what the first one left", found == [True, True]
                 and waits == [5], f"{found} {waits}")


def no_second(report, action):
    """Only the gate knows whether the release that anchor-baseline names had to be left out for want of a baseline."""
    real = action.run, action.gate_policy_args
    action.run = lambda *_, **__: types.SimpleNamespace(returncode=0, stdout=b'{"reasons": []}', stderr=b"")
    action.gate_policy_args = lambda *_, **__: []
    for named, kind, record, wanted in (
            ("release:v1.0.0", "branch_missing", False, ["anchor_skipped"]), ("release:v1.0.0", "releases", False, [
                "anchor_skipped"]), ("release:v1.0.0", "branch", False, []), ("release:v1.0.0", "record", True, []),
            (None, "branch_missing", False, [])):
        noted = []
        state = types.SimpleNamespace(path=lambda _: WORK/"pieces"/"context.json", note=noted.append)
        action.gate_run(state, "x", "y", {"anchor_baseline": named}, "release", {"kind": kind}, None, "c" * 40, {}, [],
                        record=record)
        report.check(f"anchor-baseline is {named} and the baseline {kind}: {'' if wanted else 'no '}word about it",
                     noted == wanted, str(noted))
    action.run, action.gate_policy_args = real


def base_words(report, action, state, data):
    """What the comment says about the base branch: that it got worse or gives no results, that a later run of it
    counts, and that the check was compared with something else. Each once, where a person needs it."""
    page = "https://github.com/owner/demo"
    at = {"kind": "branch", "branch": "main", "run": 110, "attempt": 1, "event": "push", "commit": "c" * 40,
          "state": "fine", "against": "b" * 40, "behind": 0, "direct": True}
    data = {**data, "baseline": at, "base": "a" * 40, "anchor": None, "changed": [], "test": [], "named": [],
            "lost": [], "earlier": [], "steps": [],
            "pull": {"head": "9" * 40, "base_ref": "refs/heads/main", "fork": False}}

    def shown(line, result, verdict=None, text=GATE_TEXT, fork=False, **more):
        """(the paragraphs above the fold, those in it) of the comment for this first line of the gate."""
        state.path("comment.md").write_text(text.replace("{}", line))
        inputs = {**data["inputs"], "raw": {**action.POLICY_INPUTS, "baseline": "branch"}, "check_result": result}
        values = {"verdict": verdict or ("pass" if "passes" in line else "blocked"), "inputs": inputs, **more}
        body = action.answer_text(state, {**data, **values, "pull": {**data["pull"], "fork": fork}})[2]
        above, _, rest = body.partition("<details>")
        return above.strip().split("\n\n"), rest.partition("</details>")[0].strip().split("\n\n")
    red, green, none = ("worse, so the check fails", "failure"), ("no clear change, so the check passes", "success"), (
        "no results from any of the 5 runs, so the check fails", "failure")
    unknown = ("the runs disagree with each other, so the check fails", "failure")
    # The base branch got worse.
    worse = {**at, "state": "worse", "broke": ["refund-time"], "more": 0}
    said = f"`main` got worse with [cccccccc]({page}/commit/{'c' * 40}): `refund-time` broke there."
    for what, (line, result), above, first in (
            ("a green one", green, True, "no clear change, so this check is green, but `main` itself got worse "
             "earlier"),
            ("a red one", unknown, True, "the runs disagree with each other, so this check is red, and `main` itself "
             "got worse earlier"),
            ("one that is worse than that", red, False, "worse, so this check is red")):
        top, fold = shown(line, result, baseline=worse)
        report.check(f"main got worse: {what} says since when {'under the first line' if above else 'in the fold'}",
                     top[0] == f"### TallyLock: {first}" and (top[1] == said, said in fold) == (above, not above),
                     str((top, fold)))
    # What limits the answer comes before the gate's last words, that new cases are not in the lock.
    lock = "2 new cases are not in the lock"
    for what, line, result, more, wanted in (
            ("nothing", green[0], "success", {}, f"no clear change, so this check is green, but {lock}"),
            ("an older run", green[0], "success", {"baseline": {**at, "behind": 1}}, "no clear change, so this check "
             f"is green, but it was compared with an older run of `main`, and {lock}"),
            ("an older run that got worse, and a changed check", green[0], "success", {
                "baseline": {**at, "behind": 1, "state": "worse"}, "changed": ["the lock"]}, "no clear change, so this "
             "check is green, but this pull request changes the check itself, and `main` itself got worse earlier, and "
             f"{lock}"), ("broken cases", "no clear change overall, but 2 cases broke, and the check passes", "success",
                          {"baseline": {**at, "behind": 1}}, "no clear change overall, but 2 cases broke, and this "
                          f"check is green, and it was compared with an older run of `main`, and {lock}"),
            ("a red check", green[0], "failure", {"baseline": {**at, "behind": 1}},
             "no clear change, but this check is red, and it was compared with an older run of `main`")):
        top, _ = shown(f"{line}, {'and' if ', but ' in line else 'but'} {lock}", result, **more)
        report.check(f"new cases that are not in the lock stand last in the first line, behind {what}", top[0]
                     == f"### TallyLock: {wanted}", top[0])
    # A later run of it counts.
    run = f"{page}/actions/runs/120"
    ended = (f"[The check of `main` at dddddddd]({run}) ended after this check had looked for its baseline. {{}}")
    going = (f"[The check of `main` at dddddddd]({run}) had not ended when this comment was written. When it has ended "
             "with results, {}")
    newest = (f"To be compared with [the newest `main`]({run}), bring your branch up to date (merge `main` into it). "
              "Running this check again is not enough.")
    fork = "ush a new commit, or ask somebody with write access to run this check again."
    for what, wanted, theirs in (
            ("ended", ended.format("Run this check again to be compared with it."), ended.format(f"P{fork}")),
            ("going", going.format("run this check again to be compared with it."), going.format(f"p{fork}")),
            ("newest", newest, newest)):
        later = {"later": [what, "d" * 40, 120]}
        for case, (line, result), above, more, sentence in (
                ("a red check", red, True, {}, wanted), ("a green one", green, False, {}, wanted),
                ("a red one from a fork", red, True, {"fork": True}, theirs)):
            top, fold = shown(line, result, **more, **later)
            report.check(f"a later run of main, {what}: {case} says it {'above' if above else 'in the fold'}",
                         (top.count(sentence), fold.count(sentence)) == (above, not above), str((top, fold)))
    # Another lock: the gate's own line is enough when it is said what to do. That line only warns when the option
    # on-lock-change accepts the lock, but the option does not count here.
    lock = GATE_TEXT.replace("The pass rate fell.", "- Fails the check: The lock changed since the baseline (its "
                             "name), so nothing was compared.")
    report.check("and both sentences about on-lock-change say what they are about", "for the baseline the option "
                 "on-lock-change does not count" in action.SENTENCES["baseline_old_lock"])
    old, accepts = f"- Fails the check: {action.SENTENCES['baseline_old_lock']}", (
        " The option on-lock-change accepts this lock.")
    for label in ("Fails the check: ", "Warning: ", "Blocked: `lock_changed`. ", "Warning: `lock_changed`. "):
        for line in ("The lock changed since the baseline (1 case is gone), so nothing was compared.",
                     "The candidate has a lock and the baseline has none, so nothing was compared.",
                     "The baseline has a lock and the candidate has none, so nothing was compared."):
            for later, rest in itertools.product((["ended", "d" * 40, 120], ["going", "d" * 40, 120], [
                    "newest", "d" * 40, 120], None), (accepts, "")):
                top, _ = shown("not compared, so the check fails", "failure", blocks=["baseline_old_lock"], later=later,
                               text=GATE_TEXT.replace("The pass rate fell.", f"- {label}{line}{rest}"))
                said = label.replace("Warning", "Fails the check") if later else label
                report.check(f"an old lock on main, {label}{line[:18]}, with {(later or ['no later run'])[0]}: what "
                             "fails the check stands there once", top.count(old) == (not later) and
                             top.count(f"- {said}{line}") == 1 and accepts not in "".join(top), str(top))
    for what, line in (("another release", "The lock changed since release `v1.0.0`, so nothing was compared with it."),
                       ("the anchor's line of an older version", "`anchor_lock_changed`. The lock changed since the "
                        "baseline (its name), so nothing was compared."), (
                            "a case with that name", "`x`\n- `Warning: The lock changed since the baseline (its name), "
                                                     "so nothing was compared.`"), ("none", "More.")):
        top, _ = shown("not compared, so the check fails", "failure", blocks=["baseline_old_lock"], later=[
            "ended", "d" * 40, 120], text=GATE_TEXT.replace("The pass rate fell.", f"- Warning: {line}"))
        report.check(f"an old lock on main and no line of the gate about it, but {what}: the long sentence stays",
                     top.count(old) == 1 and f"- Warning: {line}" in "\n\n".join(top), str(top))
    # Neither main nor this pull request gives results.
    empty = {"commit": "a" * 40, "run": 120, "attempt": 1, "behind": 0, "empty": "no_results", "completed": 0,
             "runs": 5}
    dead = {**at, "commit": "b" * 40, "behind": 1, "without_results": empty}
    repair = " Repair it and push again, or run the workflow again if it was an outage."
    text = ("### TallyLock: {}\n\nIn 5 of 5 runs, the results file was missing.\n\nNext: open the log of this check. "
            f"It says for each run what was wrong.{repair}\n\nThe rest.\n")
    start = (f"[The check of `main` at aaaaaaaa]({run}) gave no results either, so the cause may not be in this pull "
             "request.")
    end = ("your branch up to date (merge `main` into it). Running this check again would only test the old `main` "
           "again.")
    broken = f"{start} If `main` is broken, it has to be repaired first. Then bring {end}"
    for what, more, wanted in (
            ("nothing newer", {}, broken), ("a run that is going", {"later": ["going", "a" * 40, 120]}, broken),
            ("a newer one", {"later": ["newest", "d" * 40, 121]},
             f"{start} A newer check of `main` has results: bring {end}"),
            ("too few results there", {"baseline": {**dead, "without_results": {**empty, "empty": "few_results"}}},
             broken.replace("gave no results", "gave no usable results")),
            ("another commit", {"baseline": {**dead, "without_results": {**empty, "commit": "e" * 40}}}, None)):
        top, fold = shown(*none, text=text, **{"baseline": dead, "blocks": ["no_results"], **more})
        found = [line for line in top if "either, so the cause" in line]
        report.check(f"no results here and on main, with {what}: said right before the next step", found == [
            wanted] * bool(wanted) and (not wanted or top[2] == wanted) and [
                line.partition(" It says for each run what was wrong.")[2] for line in top if line.startswith(
                    "Next: open [the log")] == ["" if wanted else repair] and top.index(next(filter(re.compile(
                        "Next: ").match, top))) == 2 + bool(wanted)
            and not any("To be compared with" in line or "had not ended" in line for line in top + fold),
                     str((top, fold)))
    os.environ["GITHUB_EVENT_NAME"] = "merge_group"
    found = action.also_without({"base": "a" * 40, "baseline": dead}, "no results from any of the 5 runs")
    report.check("no results here and on main, in a merge queue: nobody can bring a branch up to date there", found
                 == f"{start} When `main` is repaired, add the pull request to the queue again.", found)
    os.environ.pop("GITHUB_EVENT_NAME")
    # Whoever opened a pull request from a fork cannot run a check again.
    for fork in (False, True):
        top, _ = shown("not compared, so the check fails", "failure", text=lock, blocks=["baseline_old_lock"],
                       fork=fork)
        found = [line for line in top if line.startswith("- Fails the check: The baseline does not have")]
        report.check(f"what to do about an old lock on main, {'from a fork' if fork else 'from a branch'}", len(found)
                     == 1 and found[0].endswith("Push a new commit, or ask somebody with write access to run this "
                                                "check again when that run has succeeded." if fork else
                                                " Run this check again when that run has succeeded."), str(found))
    # The check's report names something else. This comparison stands all the same, and the sentence is beside it: above
    # where the two do not agree, with what to do, and else in the fold.
    log, says = f"[the log of this check]({page}/actions/runs/500/attempts/1)", "The check's own report "
    again, any_run = " Run this check again.", f"[another run of `main`]({page}/actions/runs/7)"
    gone, same = ", and that one has no receipt file any more.", f"[this run of `main`]({page}/actions/runs/110)"
    late = [("newest", newest), ("ended", ended.format("Run this check again to be compared with it."))]
    for named, sentence in (
            (None, None), ([7, True, False], f"{says}names {any_run} as its baseline."),
            ([7, True, True], f"{says}names {any_run} as its baseline{gone}"),
            ([110, True, False], f"{says}names another attempt of {same} as its baseline."),
            ([110, True, True], f"{says}names another attempt of {same} as its baseline{gone}"),
            ([7, False, False], f"{says}names another baseline."),
            ([7, False, True], f"{says}names a run as its baseline that GitHub does not have."),
            ([None, False, False], f"{says}says that it had no baseline.")):
        top, fold = shown(green[0], "failure", other=named)
        why = "GitHub says that the check job ended as failure"
        report.check(f"red, and nothing here says why, with another baseline {named}", top[0].startswith(
            "### TallyLock: no clear change, but this check is red") and top[1] == (
            f"{why}, and this comparison does not show why. Open {log}." if not named else
            f"{why}. {sentence}{again}") and "own report" not in str(fold), str((top, fold)))
        top, fold = shown(red[0], "success", other=named)
        why = ("The check job passed, but the same comparison, made again outside the job that ran this pull request's "
               "code, does not. ")
        report.check(f"green, and worse here, with another baseline {named}", top[0].startswith(
            "### TallyLock: worse, but this check is green") and top[1] == why + (
            f"{sentence}{again}" if named else "Find out why before you merge.") and "own report" not in str(fold),
                     str((top, fold)))
        for line, result in (red, green):
            top, fold = shown(line, result, other=named)
            report.check(f"{result}, as here, with another baseline {named}: said in the fold, with nothing to do",
                         "own report" not in str(top) and [text for text in fold if "own report" in text]
                         == [sentence] * bool(named), str((top, fold)))
        # The check itself was not compared with this older run then, or nobody knows it.
        top, _ = shown(green[0], "failure", other=named, baseline={**at, "behind": 1})
        report.check(f"an older run, with another baseline {named}: the first line says who was compared with it",
                     top[0] == "### TallyLock: no clear change, but this check is red, and "
                     f"{'this comment compares' if named else 'it was compared'} with an older run of `main`", top[0])
        # Two sentences about what to do next would not agree.
        for (what, sent), (line, result) in itertools.product(late * bool(named), (
                (green[0], "failure"), (red[0], "success"))):
            top, fold = shown(line, result, other=named, later=[what, "d" * 40, 120])
            report.check(f"{result}, not as here, with another baseline {named} and a later run ({what}): one advice",
                         top[1].endswith(f". {sentence}") and top.count(sent) == 1 and sent not in fold, str(top))
    # There is nothing else to compare with.
    missing = {"kind": "branch_missing", "branch": "main", "base": "a" * 40, "reason": "baseline_gone"}
    for result, colour in (("success", "is green"), ("failure", "is red"), ("cancelled", "was cancelled")):
        top, fold = shown("nothing to compare with yet, so the check passes", result, "blocked", baseline=missing,
                          blocks=["baseline_gone"], other=[7, True, True])
        report.check(f"no receipt file of main is left, and the check {colour}", top[:2] == [
            f"### TallyLock: this check {colour}, but its comparison cannot be shown here", "[The run of `main`]"
            f"({page}/actions/runs/7) that this check was compared with has no receipt file any more.{again}"]
            and not re.search("Fails the check|does not\\. |own report", str(top + fold)), str((top, fold)))
    # The option on-no-baseline is for a branch without a baseline, and not for one whose receipt file is gone.
    for (reason, note), option in itertools.product((
            (None, "branch_first"), ("branch_baseline_not_found", "branch_not_found"), ("baseline_gone", None)), (
                "block", "pass")):
        notes, passes = [], reason is None or option == "pass" and note is not None
        found = action.missing_baseline_blocks(types.SimpleNamespace(note=notes.append), {"on_no_baseline": option}, {
            **missing, "reason": reason})
        report.check(f"on-no-baseline: {option} with {reason}", (found, notes) == (
            ([], [note]) if passes else ([reason], [])), f"{found} {notes}")
    # A report that names no run of GitHub takes no numbers away: this is a first check like any other.
    unknown = f"{says}names a run as its baseline that GitHub does not have."
    top, fold = shown("nothing to compare with yet, so the check passes", "success", baseline={
        **missing, "reason": None}, other=[7, False, True])
    report.check("nothing to compare with, and a report that names a run that GitHub does not have", top[0]
                 == "### TallyLock: nothing to compare with yet, so this check is green" and unknown in fold
                 and "own report" not in str(top), str((top, fold)))


def two_times(report, action):
    """The check looks for its baseline, and minutes later the comment job does. A run of the base branch can end in
    between. "a:good+30 b:good-900": GitHub stored the artifact of the run at a 30 seconds after that of this run's
    check, and the one at b 15 minutes before it. This run began 10 minutes before that time. 9 is a commit of the base
    branch that came after a, the one that the change is tested on top of. h: a run by hand. 2 behind a word: the second
    attempt. ~ a run that is going, ? one that waits for an approval, - one that ended without an artifact."""
    real = {name: getattr(action, name) for name in (
        "api_or_missing", "git", "read_baseline", "content_at", "commit_of", "workflow_path", "artifact_receipt",
        "said_baseline", "fetch_commits")}
    download, runs, asked, own = action.Runs.download, [], [], {"began": [-600], "stored": 0, "more": [], "flow": STEPS}

    def at(seconds):
        return (datetime(2026, 12, 24, 8) + timedelta(seconds=seconds)).strftime("%Y-%m-%dT%H:%M:%SZ")

    def api(where, *_, **__):
        asked.append(where)
        parts, _, query = where.partition("?")
        wanted = dict(item.split("=") for item in query.split("&")) if query else {}
        if parts.endswith("/runs"):
            found = [run for run in runs if run["event"] == wanted["event"]
                     and wanted.get("head_sha") in (None, run["head_sha"])]
            return {"workflow_runs": found if wanted["page"] == "1" else []}
        if parts == "actions/runs/900/artifacts":
            return {"artifacts": own["more"] + ([] if own["stored"] is None else [{
                "id": 1, "name": "tallylock-release", "created_at": at(own["stored"]), "workflow_run": {"id": 900}}])}
        if parts.endswith("/artifacts"):
            run = next((run for run in runs if run["id"] == int(parts.split("/")[2])), {"stored": None})
            return {"artifacts": [{
                "id": run["id"], "name": "tallylock-release", "expired": run["word"] == "gone",
                "created_at": at(run["stored"]), "workflow_run": {**run, "repository_id": 1, "head_repository_id": 1}}
                ] if run["stored"] is not None else []}
        if "/attempts/" in parts:
            return {"run_started_at": at(own["began"][int(parts.split("/")[-1]) - 1])}
        number = int(parts.split("/")[-1])
        return {"workflow_id": 77, "repository": {"id": 1}} if number == 900 else {
            **runs[0], "id": 6, "event": "pull_request"} if number == 6 else next(
                (run for run in runs if run["id"] == number), None)

    def read(_1, _2, _3, _4, _5, run, _6):
        if run["word"] == "refused":
            raise action.refused_baseline()
        return {"kind": "branch", "branch": "main", "commit": run["head_sha"], "run": run["id"],
                "attempt": run["run_attempt"], "event": run["event"], "completed": 0, "runs": 5,
                "state": "worse" if run["word"] == "worse" else "fine",
                "empty": {"dead": "no_results"}.get(run["word"])}

    def look(case, said):
        """The baseline of the comment, whether the report named another one, and the later run."""
        runs.clear(), asked.clear()
        for token in case.split():
            where, word, attempt, stored = re.fullmatch(r"(h?[9a-f]):([a-z]*|[-~?])(2?)([+-][0-9]+)?", token).groups()
            runs.append({"id": 100 - len(runs), "head_sha": where[-1] * 40, "head_branch": "main", "workflow_id": 77,
                         "event": "workflow_dispatch" if where[0] == "h" and len(where) > 1 else "push",
                         "head_repository": {"id": 1}, "word": word, "name": where, "run_attempt": int(attempt or 1),
                         "status": {"~": "in_progress", "?": "waiting"}.get(word, "completed"),
                         "stored": int(stored) if stored else None})
        names = {run["name"]: (run["id"], 1) for run in runs}
        action.said_baseline = lambda _: {"none": (None, None), "nothing": None, "x": (5, 1), "y": (6, 1)}.get(
            said, names.get(said))
        try:
            found, more = action.as_checked(None, {"name": "release"}, "", "", types.SimpleNamespace(
                cwd=None, checkout=True, ancestor=lambda one, _: one[0] != "9"), "a" * 40,
                "refs/heads/main")
        except action.Stop as stop:
            return stop.reason
        known = {run["id"]: run["name"] for run in runs}
        return ", ".join([known[found["run"]] if found["kind"] == "branch" else str(found["reason"]),
                          *(f"{words} {found[key]['commit'][0]}" for key, words in (
                              ("without_results", "empty"), ("without_file", "bare")) if found.get(key)),
                          *(["other {}{}{}".format(known.get(more["other"][0], more["other"][0]), "" if more[
                              "other"][1] else "?", " gone" * more["other"][2])] if more["other"] else []),
                          *([f"{more['later'][0]} {known[more['later'][2]]}"] if more.get("later") else [])])
    action.api_or_missing, action.read_baseline = api, read
    action.Runs.download = lambda _, artifact: asked.append(f"zip {artifact['id']}") or b"zip"
    action.git = lambda *words, **_: "\n".join(letter * 40 for letter in "9abcdef"["9abcdef".index(words[2][0]):])
    action.workflow_path = lambda: ".github/workflows/tallylock.yml"
    action.content_at = lambda *_, **__: own["flow"].encode()
    action.artifact_receipt, action.fetch_commits = lambda *_: "a receipt file", lambda *_: asked.append("fetch")
    action.commit_of = lambda *_, **__: runs[0]["head_sha"] if runs[0]["name"] == "9" else "a" * 40
    ours = {"GITHUB_RUN_ID": "900", "GITHUB_RUN_ATTEMPT": "1"}
    before = {key: os.environ.get(key) for key in ours}
    os.environ.update(ours)
    for case, said, wanted in (
            # Stored after the check's own artifact: the check cannot have had it, whatever its report says.
            ("a:good+30 b:good-900", "b", "b, ended a"), ("a:good+30 b:good-900", "nothing", "b, ended a"),
            ("a:good+0 b:good-900", "b", "b, ended a"), ("a:good+30 b:good-900", "a", "b, other a, ended a"),
            ("a:good+30", "none", "branch_baseline_not_found, ended a"),
            ("a:good+60 b:good+30 c:good-900", "c", "c, ended a"),
            ("a:- b:good+30 c:good-900", "c", "c, bare a, ended b"),
            # Stored in the two minutes before: the check may have had it or not, and its report says which.
            ("a:good-30 b:good-900", "b", "b, ended a"), ("a:good-30 b:good-900", "a", "a"),
            ("a:good-120 b:good-900", "b", "b, ended a"), ("a:good-30", "none", "branch_baseline_not_found, ended a"),
            ("a:good-30 b:good-60 c:good-900", "c", "c, ended a"),
            ("a:good-30 b:good-60 c:good-900", "b", "b, ended a"),
            ("a:good-30 b:good-60 c:good-900", "a", "a"), ("a:good+30 b:good-60 c:good-900", "c", "c, ended a"),
            # A report that nobody can read, or that names what the search never finds, chooses nothing.
            ("a:good-30 b:good-900", "nothing", "a"), ("a:good-30 b:good-60 c:good-900", "none", "a, other None?"),
            # Stored earlier: the check has had it, however long its eval took and whatever its report says.
            ("a:good-121 b:good-900", "b", "a, other b"), ("a:good-121 b:good-900", "none", "a, other None?"),
            ("a:good-121 b:good-900", "a", "a"), ("a:good-30 b:good-300 c:good-900", "c", "a, other c"),
            # At the very commit that the change is tested on top of, the first look may have been the last one.
            ("a:worse-900 ha:good-300", "a", "a, ended ha"), ("a:worse-900 ha:good-300", "ha", "ha"),
            ("a:worse-900 ha:good-300", "nothing", "ha"), ("a:worse-900 ha:good-700", "a", "ha, other a"),
            ("a:worse-900 ha:good-600", "a", "a, ended ha"), ("ha:good-300 b:good-900", "b", "ha, other b"),
            # Another commit is no later result, and neither is a run without one.
            ("a:refused+30 b:good-900", "b", "b"), ("a:refused-30 b:good-900", "b", "b"),
            ("a:refused-30 b:good-900", "nothing", "baseline_refused"),
            ("a:refused-300 b:good-900", "b", "baseline_refused"), ("a:dead+30 b:good-900", "b", "b"),
            ("a:dead-30 b:good-900", "b", "b, empty a"),
            # The receipt that the check had is gone: deleted, expired or made again. The comparison is made all the
            # same, with what the search finds, because anybody can write such a report.
            ("a:- b:good-900", "a", "b, bare a, other a gone"),
            ("a:good2-30 b:good-900", "a", "a, other a gone"),
            ("a:good2+30 b:good-900", "a", "b, other a gone, ended a"),
            ("a:good-300", "x", "a, other 5? gone"), ("a:good-300 c:gone-9000", "c", "a, other c gone"),
            ("a:refused-300 b:good-900", "x", "baseline_refused"),
            ("a:refused-300 b:gone-900", "b", "baseline_refused"),
            # Only when nothing else is there, there is nothing to compare with.
            ("a:-", "a", "baseline_gone, other a gone"), ("a:gone-300 b:good-900", "a", "baseline_gone, other a gone"),
            # A report can name any number. One of a run that GitHub does not have takes nothing away.
            ("a:dead-300", "x", "branch_without_results, empty a, other 5? gone"),
            ("a:~", "x", "branch_baseline_not_found, other 5? gone, going a"),
            ("a:gone-300 b:good-900", "x", "baseline_expired, other 5? gone"),
            # A number that is no run of this workflow on the base branch chooses nothing, and gets no link.
            ("a:good-300", "y", "a, other 6?"), ("a:good-30 b:good-900", "y", "a, other 6?"),
            # The run of that commit has not ended, or nobody knows when it will.
            ("a:~ b:good-900", "b", "b, going a"), ("a:~", "none", "branch_baseline_not_found, going a"),
            ("a:? b:good-900", "b", "b"), ("a:~2 b:good-900", "b", "b"), ("ha:~ b:good-900", "b", "b"),
            ("a:~ ha:good-300 b:good-900", "ha", "ha"), ("a:~ b:good-30 c:good-900", "c", "c, ended b"),
            ("a:~ ha:worse-300", "ha", "ha"),
            # The base branch went on. That helps when the baseline is an old one, is worse or is missing.
            ("9:good-60 b:good-900", "b", "b, newest 9"), ("9:good+60 a:worse-900", "a", "a, newest 9"),
            ("9:good-60 a:dead-900", "none", "branch_without_results, empty a, newest 9"),
            ("9:worse-60 b:good-900", "b", "b, newest 9"),
            ("9:dead-60 b:good-900", "b", "b"), ("9:~ b:good-900", "b", "b"),
            ("9:good-60 a:good-900", "a", "a"), ("9:good-60 a:good+30 b:good-900", "b", "b, newest 9"),
            ("9:good-60 a:~ b:good-900", "b", "b, newest 9"), ("9:dead-60 a:good+30 b:good-900", "b", "b, ended a"),
            ("9:dead-60 a:~ b:good-900", "b", "b, going a"),
            ("9:good-60 a:~", "none", "branch_baseline_not_found, newest 9")):
        found = look(case, said)
        report.check(f"with the runs {case} and a check that names {said} the comment has {wanted}",
                     found == wanted, found)
    # One look is enough when nothing was stored since, and a good baseline of that very commit needs no second one.
    look("a:good-900 b:good-900", "a")
    report.check("nothing is asked for twice", len(set(asked)) == len(asked) == 7 and "fetch" not in asked, str(asked))
    look("a:good-30 b:good-60 c:good-900", "c")
    report.check("not when it searches at several times either", len(set(asked)) == len(asked) and [
        item for item in asked if "zip" in item] == ["zip 100", "zip 99", "zip 98"], str(asked))
    look("a:dead-30 b:good-60 c:good-900", "c")
    report.check("nor a receipt file that two of these searches find", len(set(asked)) == len(asked) and [
        item for item in asked if "zip" in item] == ["zip 100", "zip 99", "zip 98"], str(asked))
    own["flow"] = "on: push\n"
    found = look("a:~", "none")
    report.check("a branch without any baseline, whose workflow asks for none, has no later one", found == "None"
                 and "fetch" not in asked, f"{found} {asked}")
    own["flow"] = STEPS

    def no_fetch(*_):
        raise action.Stop(5, None, "No.")
    fetch, action.fetch_commits = action.fetch_commits, no_fetch
    seen = [look("9:good-60 a:good+30 b:good-900", "b"), look("9:good-60 a:~ b:good-900", "b")]
    report.check("the newest commit cannot be fetched: the comment goes on without it", seen == ["b, ended a", "b"],
                 str(seen))
    action.fetch_commits = fetch
    # GitHub's list of the artifacts of this run: only its own ones count, and the newest of them.
    old = {"id": 2, "name": "tallylock-release", "created_at": at(-700), "workflow_run": {"id": 900}}
    for what, more in (("an older one", {}), ("a newer one of another run", {
            "created_at": at(50), "workflow_run": {"id": 901}}), ("one without a time", {"created_at": "soon"}),
                       ("a newer one of another name", {"created_at": at(50), "name": "tallylock-release-ledger"})):
        own["more"] = [{**old, **more}]
        seen = [look("a:good+30 b:good-900", "nothing"), look("a:good-300 b:good-900", "nothing")]
        report.check(f"the time of this check's artifact, beside {what}", seen == ["b, ended a", "a"], str(seen))
    own["more"] = []
    # The comment job alone runs again, days later: the artifact is that of the first attempt.
    own["began"], os.environ["GITHUB_RUN_ATTEMPT"] = [-600, 90000], "2"
    seen = [look("a:good+80000 b:good-900", "b"), look("a:worse-900 ha:good-300", "a")]
    # The check ran again too: what the first attempt could not see, it had.
    own["stored"] = 90600
    seen += [look("a:good+80000 b:good-900", "a"), look("a:good+80000 b:good-900", "b"),
             look("a:good+90590 b:good-900", "b"), look("a:worse-900 ha:good+80000", "a"),
             look("a:worse-900 ha:good+90300", "a")]
    report.check("the times are those of the attempt that made the artifact", seen == [
        "b, ended a", "a, ended ha", "a", "a, other b", "b, ended a", "ha, other a", "a, ended ha"], str(seen))
    own["stored"] = None
    report.check("without an artifact of this check there is one time only: now", look(
        "a:good+300 b:good-900", "b") == "a")
    # The two numbers that the comment takes from the check's report, and nothing else.
    temp, folder = os.environ.get("RUNNER_TEMP"), WORK/"pieces"/"said"
    shutil.rmtree(folder, ignore_errors=True)
    file = folder/"tallylock-comment"/"release"/"artifact"/"tallylock-release-gate.json"
    file.parent.mkdir(parents=True)
    os.environ["RUNNER_TEMP"] = str(folder)
    whole = {"format": action.GATE_FORMATS[0], "candidate": {}, "context": {}}
    for said, wanted in (
            ({"run": 5, "attempt": 2}, (5, 2)), ({"run": None, "attempt": None}, (None, None)),
            ({"kind": "branch_missing"}, (None, None)), ({"run": 5}, None), ({"attempt": 2}, None),
            ({"run": "5", "attempt": 2}, None), ({"run": 5, "attempt": True}, None), ({"run": 0, "attempt": 1}, None),
            ({"run": -5, "attempt": 1}, None), ({"run": 5.0, "attempt": 1}, None), ([5, 2], None), ("5.2", None),
            (None, None)):
        file.write_text(json.dumps({**whole, "action": {"branch_baseline": said}}))
        found = real["said_baseline"]("release")
        report.check(f"the baseline of the check's report: {json.dumps(said)}", found == wanted, str(found))
    good = json.dumps({**whole, "action": {"branch_baseline": {"run": 5, "attempt": 2}}})
    for what, text in (("no action", json.dumps(whole)), ("a list for an action", json.dumps({**whole, "action": [1]})),
                       ("no JSON", "{"), ("another format", good.replace(action.GATE_FORMATS[0], "x"))):
        file.write_text(text)
        report.check(f"a report with {what} names no baseline", real["said_baseline"]("release") is None)
    file.unlink()
    seen = [real["said_baseline"]("release")]
    (folder/"other.json").write_text(good)
    file.symlink_to(folder/"other.json")
    seen.append(real["said_baseline"]("release"))
    report.check("no report, and a link in its place, name none", seen == [None, None], str(seen))
    os.environ.pop("RUNNER_TEMP")
    if temp is not None:
        os.environ["RUNNER_TEMP"] = temp
    action.Runs.download = download
    for name, value in real.items():
        setattr(action, name, value)
    for key, value in before.items():
        os.environ.pop(key)
        if value is not None:
            os.environ[key] = value


def base_walk(report, action):
    """Which run of the base branch is the baseline: the way back over its commits, a (the newest) to f, with a small
    GitHub behind it. "a:dead b:good" is a run at a with an artifact without results, then an older run at b with a good
    one. h stands for a run by hand, - for a finished run that has no artifact, ~ for one that is still going on, and
    good+dead for two attempts, the newest first."""
    real = {name: getattr(action, name) for name in ("api_or_missing", "git", "read_baseline", "content_at",
                                                     "workflow_path")}
    download, runs, held, files = action.Runs.download, [], {}, {}

    def api(where, *_, **__):
        parts, _, query = where.partition("?")
        if parts.endswith("/runs"):
            wanted = dict(item.split("=") for item in query.split("&"))
            found = [run for run in runs if run["event"] == wanted["event"]
                     and wanted.get("head_sha") in (None, run["head_sha"])]
            return {"workflow_runs": found if wanted["page"] == "1" else []}
        if parts.endswith("/artifacts"):
            run = next(run for run in runs if run["id"] == int(parts.split("/")[2]))
            return {"artifacts": [{
                "id": number, "name": query[5:].split("&")[0], "expired": word == "expired", "created_at": number,
                "workflow_run": {**run, "repository_id": 1, "head_repository_id": 1}}
                for number, (its, word, _) in held.items() if its is run]}
        return {"workflow_id": 77, "repository": {"id": 1}}

    def read(_1, _2, _3, _4, _5, run, number):
        word, attempt = held[number][1:]
        if word == "refused":
            raise action.refused_baseline()
        empty = {"dead": "no_results", "few": "few_results"}.get(word)
        return {"kind": "branch", "branch": "main", "commit": run["head_sha"], "run": run["id"], "attempt": attempt,
                "event": run["event"], "state": "worse" if word == "worse" else "fine", "empty": empty, "completed": 0,
                "runs": 5}

    def walk(case, name="release"):
        """The baseline of a case, and what is said of others: "c, a without results"."""
        runs.clear(), held.clear()
        for token in case.split():
            where, _, words = token.partition(":")
            runs.append({"id": 100 - len(runs), "head_sha": where[-1] * 40, "head_branch": "main", "workflow_id": 77,
                         "event": "workflow_dispatch" if where[0] == "h" else "push", "head_repository": {"id": 1},
                         "status": "in_progress" if words == "~" else "completed"})
            words = [] if words in "-~" else words.split("+")
            for back, word in enumerate(words):
                held[len(held) + 1000 * (9 - back)] = (runs[-1], word, len(words) - back)
        try:
            found = action.recorded_baseline(None, {}, name, "", "", types.SimpleNamespace(cwd=None, checkout=True),
                                             "refs/heads/main", "a" * 40, "a" * 40)
        except action.Stop as stop:
            return stop.reason
        said = [found["commit"][0] if found["kind"] == "branch" else str(found["reason"])]
        for key, words in (("passed_over", "over"), ("without_results", "empty"), ("without_file", "bare")):
            if found.get(key):
                item = found[key]
                said.append(f"{words} {item['commit'][0]}" + "!" * (
                    item.get("behind", "abcdef".index(item["commit"][0])) != "abcdef".index(item["commit"][0])
                    or item["run"] not in (run["id"] for run in runs if run["head_sha"] == item["commit"])))
        return ", ".join(said)
    action.api_or_missing, action.read_baseline, action.Runs.download = api, read, lambda _, artifact: b"zip"
    action.git = lambda *_, **__: "\n".join(character * 40 for character in "abcdef")
    action.workflow_path = lambda: ".github/workflows/tallylock.yml"
    action.content_at = lambda _, commit, *__: files.get(commit[0], STEPS).encode() if files.get(
        commit[0], STEPS) is not None else None
    for case, wanted in (
            ("a:good", "a"), ("a:good b:good", "a"), ("b:good", "b"),
            # Runs without usable results never count. The nearest one is named, whatever lies behind it.
            ("a:dead b:good", "b, empty a"), ("a:few b:dead c:good", "c, empty a"),
            ("a:dead c:few d:good", "d, empty a"), ("a:dead", "branch_without_results, empty a"),
            ("a:dead a:good b:good", "a"), ("a:good a:dead", "a"),
            # What has expired or is refused ends the search, also behind or beside one without results.
            ("a:expired b:good", "baseline_expired"), ("a:refused b:good", "baseline_refused"),
            ("a:dead b:expired", "baseline_expired, empty a"), ("a:dead b:expired c:good", "baseline_expired, empty a"),
            ("a:dead a:expired b:good", "baseline_expired, empty a"),
            ("a:expired a:dead b:good", "baseline_expired, empty a"),
            ("a:dead+expired b:good", "baseline_expired, empty a"),
            ("a:dead a:refused b:good", "baseline_refused"), ("a:dead b:refused c:good", "baseline_refused"),
            ("a:expired a:good", "a"),
            # Runs by hand that got worse give way to the nearest older automatic one, if there is one.
            ("ha:good b:good", "a"), ("ha:worse b:good", "b, over a"), ("ha:worse", "a"), ("a:worse b:good", "a"),
            ("a:dead hb:worse c:good", "c, over b, empty a"), ("ha:worse b:dead c:good", "c, over a, empty b"),
            ("a:dead hb:worse", "b, empty a"), ("ha:worse b:expired", "a"), ("ha:worse hb:good c:good", "c, over a"),
            # A finished run of a newer commit that has no artifact blocks nothing. It is named.
            ("a:- b:good", "b, bare a"), ("a:~ b:good", "b"), ("a:- b:- c:good", "c, bare a"),
            ("a:~ b:- c:good", "c, bare b"), ("a:- a:good b:good", "a"), ("a:good b:- c:good", "a"),
            ("a:~ a:- b:good", "b, bare a"), ("a:- b:dead c:good", "c, empty b, bare a"),
            ("ha:- b:good", "b, bare a"), ("a:- hb:worse", "b, bare a"), ("ha:worse b:- c:good", "c, over a, bare b"),
            ("ha:worse b:-", "a"),
            ("a:- a:dead b:good", "b, empty a"), ("a:-", "branch_baseline_not_found"),
            ("a:- b:expired", "baseline_expired"), ("a:- b:dead", "branch_without_results, empty b")):
        found = walk(case)
        report.check(f"the baseline among the runs {case} is {wanted}", found == wanted, found)
    # It is named only when the workflow file of that commit had this check for certain.
    seen, tone = [], STEPS.replace("          lock:", "          name: tone\n          lock:")
    for case, name, file, wanted in (
            ("another check", "tone", STEPS, "b"), ("this check", "tone", tone, "b, bare a"),
            ("no check yet", "release", "on: push\njobs:\n  test:\n    steps:\n      - run: make test\n", "b"),
            ("a name out of an expression", "release", STEPS.replace(
                CHECK_WITH, f"          name: ${{{{ matrix.x }}}}\n{CHECK_WITH}"), "b"),
            ("inputs that nobody can read", "release", STEPS.replace("        with:\n", "        with: *all\n"), "b"),
            ("no such file", "release", None, "b")):
        files["a"] = file
        seen.append(walk("a:- b:good", name) == wanted or [case, walk("a:- b:good", name)])
    files.clear()

    def refuse(*_, **__):
        raise action.Stop(5, None, "The GitHub API could not be read.")
    action.content_at = refuse
    seen.append(walk("a:- b:good") == "b" or ["GitHub does not answer", walk("a:- b:good")])
    action.Runs.download = download
    for name, value in real.items():
        setattr(action, name, value)
    report.check("a run without an artifact is named only when that commit's workflow file had this check for certain",
                 seen == [True] * 7, str(seen))
    # The words for both, in the summary and in the comment.
    main = {"kind": "branch", "branch": "main", "commit": "c" * 40, "run": 98, "attempt": 1, "event": "push",
            "behind": 2, "state": "fine"}
    bare = {"commit": "a" * 40, "run": 100, "behind": 0}
    page = "https://github.com/owner/demo/actions/runs/100"
    end = (f" [The run of `main` at aaaaaaaa]({page}), a newer commit, has finished, but GitHub holds no receipt file "
           "of it.")
    old, alone = ", 2 commits older than the base", " There was no older one to compare it with."
    for more, said in (({}, f"run 98, started by a push{old}."), ({"behind": 0}, "run 98, started by a push."),
                       ({"attempt": 3}, f"attempt 3 of run 98, started by hand{old}."),
                       ({"event": "schedule", "without_file": bare}, f"run 98, started by the schedule{old}.{end}"),
                       ({"state": "unknown", "behind": 1}, "run 98, started by a push, 1 commit older than the base."
                        f"{alone}"), ({"state": "unknown", "against": "d" * 40, "behind": 0}, "run 98, started by a "
                                                                                              "push.")):
        found = action.baseline_run({**main, **more})
        report.check(f"the baseline's run in words: {said}", found == f"The baseline is from {said}", found)
    empty = {"without_results": {"commit": "a" * 40, "run": 100, "attempt": 2, "behind": 0, "empty": "no_results",
                                 "completed": 0, "runs": 5}}
    start = f"No run gave results in [attempt 2 of the check of `main` at aaaaaaaa]({page}), "
    for more, said in ((main, "so the baseline is an older one, from 2 commits before it."),
                       ({"reason": "baseline_expired"}, "and the baseline that would count in its place has expired."),
                       ({"reason": "branch_without_results"}, "and GitHub holds no older baseline that can be used.")):
        found = action.passed_over({"kind": "branch_missing", "branch": "main", **more, **empty})
        report.check(f"a run without results, {said}", found == [start + said], str(found))


def own_reasons(report, action, state):
    """The reasons that the action adds for runs without results. A TallyLock before 0.3.7 only counts those that
    completed, and lets max-failed-runs pass a check in which none did."""
    def result(code, done, *codes):
        return types.SimpleNamespace(returncode=code, stdout=json.dumps({
            "format": action.GATE_FORMATS[0], "verdict": "pass", "candidate": {"completed": done, "runs": 5},
            "context": {}, "claims": {}, "reasons": [{"code": item, "severity": "warn"} for item in codes]}).encode())
    here = {"kind": "branch"}
    seen = []
    for case, given, push, wanted in (
            ("none completed", result(0, 0), False, ["no_results"]),
            ("none on main", result(0, 0), True, ["no_results"]),
            ("two completed", result(0, 2), False, []), ("two on main", result(0, 2), True, ["few_results"]),
            ("three on main", result(0, 3), True, []),
            ("the gate said it itself", result(3, 0, "no_results"), True, []),
            ("the gate warns on main", result(0, 5, "few_results"), True, ["few_results"]),
            ("the gate warns in a pull request", result(0, 5, "few_results"), False, []),
            ("no number at all", result(0, None), True, [])):
        found = action.own_blocks(state, {"branch_push": push, "on_no_baseline": "pass"}, here, given, [])
        seen.append(found == wanted or [case, found])
    report.check("runs without results block whatever the options say, and on the base branch too few do as well",
                 seen == [True] * 9, str(seen))
    # attach asks the gate once more, and an old one would let such a release pass.
    real = {name: getattr(action, name) for name in ("resolve_baseline", "gate_run", "Commits")}
    action.resolve_baseline, action.Commits = lambda *_, **__: ({"kind": "none"}, None), lambda *_: None
    seen = []
    for done in (5, 0):
        action.gate_run = lambda *_, done=done, **__: result(0, done)
        try:
            action.regate(state, {"name": "release", "policy": {}, "tag": "v1"}, "", "", "", "a" * 40, {"claims": {}})
            seen.append("passed")
        except action.Stop as stop:
            seen.append(stop.code)
    for name, value in real.items():
        setattr(action, name, value)
    report.check("attach makes no release whose eval never ran", seen == ["passed", 3], str(seen))
    # A release counts when something can be compared with it. Too few runs are for the gate to say.
    real, seen = action.file_facts, []
    for why in (None, "few_results", "no_results", "mostly_errors"):
        action.file_facts = lambda *_, why=why: ({}, True, why)
        state.update(empty_releases=[])
        seen.append([action.usable_release(state, "", "", {}, "v1"), state.load()["empty_releases"]])
    action.file_facts = real
    report.check("a release without usable results is no baseline and is named, one with few runs is one", seen == [
        [True, []], [True, []], [False, ["v1"]], [False, ["v1"]]], str(seen))
    # The releases that nothing was compared with.
    found = [action.empty_releases({"empty_releases": tags}) for tags in (
        [], ["v1"], ["v1", "v`2"], ["a", "b", "c", "d"])]
    end = "their receipt files have no usable results."
    report.check("releases without results are named", found == [
        [], ["Nothing was compared with release `v1`: its receipt file has no usable results."],
        [f"Nothing was compared with releases `v1` and ``v`2``: {end}"],
        [f"Nothing was compared with releases `a`, `b`, `c` and 1 more: {end}"]], str(found))


def seen_in_runs(report, action):
    """What the check knows of its runs and the receipt file does not: why the results file could not be taken, and the
    names of the cases that the lock does not have."""
    def row(message, reason="import import_unreadable"):
        return {"outcome": "failed", "reason": reason, "import_message": message}
    missing, older = row("a.jsonl: the export file is missing"), row(
        "the command did not write a.jsonl during this run: its modification time is older than the start of the run")
    link, closed = row("a.jsonl: the export file is a link"), row("a.jsonl: the export file cannot be read")
    old, good = row("a.jsonl: the export file is missing, unreadable or a link"), row(None, None)
    crowd = row("a.jsonl: the export file is over 64 MiB", "import import_too_large")
    found = [action.no_file(value) for value in (
        {"repeat": [missing]*5}, {"repeat": [older, good, older]}, {"repeat": [link, closed, crowd]}, missing, older,
        {"repeat": [missing, older]}, {"repeat": [missing, old]}, {"repeat": [old]*3}, {"repeat": [good, crowd]}, {},
        {"repeat": [row(None)]})]
    report.check("why no results file could be taken: only when it is one reason for all of these runs", found == [
        ["missing", 5], ["older", 2], ["unreadable", 2], ["missing", 1], ["older", 1], *[None]*6], str(found))

    def gate(runs=0, count=0, more=()):
        return json.dumps({"format": action.GATE_FORMATS[0], "context": {}, "candidate": {"failures": [
            {"reason": "results_file", "runs": runs}, {"reason": "exit_code", "runs": 1}]}, "reasons": [
                {"code": "cases_not_locked", "severity": "warn", "new_lock": {"cases": count}, **dict(more)}]
            if count else []}).encode()
    # The check's own report, which the code of a pull request can have written.
    file = Path(os.environ["RUNNER_TEMP"])/"tallylock-comment"/"seen"/"artifact"/"tallylock-seen-gate.json"
    file.parent.mkdir(parents=True, exist_ok=True)
    names, kept = {"count": 2, "cases": ["a", "b"]}, []
    for said, wanted in (
            ({"results_file": "missing", "not_locked": names}, {"results_file": "missing", "not_locked": names}),
            ({"results_file": "older"}, {"results_file": "older"}), ({"results_file": "gone"}, {}),
            ({"results_file": ["missing"]}, {}), ({"not_locked": ["a", "b"]}, {}),
            ({"not_locked": {"count": 3, "cases": ["a", "b"]}}, {}), ({"not_locked": {"count": 2, "cases": []}}, {}),
            ({"not_locked": {"count": 2, "cases": "ab"}}, {}), ({"not_locked": {"count": 2, "cases": ["a", 1]}}, {}),
            ({"not_locked": {"count": 2, "cases": ["a", "b", "c"]}}, {}), ({"not_locked": None}, {}), (["x"], {}),
            (None, {}), ("missing", {})):
        file.write_text(json.dumps({"format": action.GATE_FORMATS[0], "candidate": {}, "context": {},
                                    "action": {"runs": said}}))
        found = action.said_of_runs("seen", gate(5, 2))
        kept.append(found == wanted or [said, found])
    file.write_text(json.dumps({"format": action.GATE_FORMATS[0], "candidate": {}, "context": {}, "action": {"runs": {
        "results_file": "missing", "not_locked": {"count": 12, "cases": [str(number) for number in range(11)]}}}}))
    kept += [action.said_of_runs("seen", gate(5, 12)) == {"results_file": "missing"},
             action.said_of_runs("seen", gate()) == {}, action.said_of_runs("seen", b"no report") == {}]
    file.write_text("{")
    kept.append(action.said_of_runs("seen", gate(5, 2)) == {})
    file.unlink()
    kept.append(action.said_of_runs("seen", gate(5, 2)) == {})
    report.check("the comment takes from the check's report only what fits the gate's own numbers", kept == [True]*19,
                 str([item for item in kept if item is not True]))

    # The check reads the names from a receipt file with the results, and only when the numbers are the same.
    state, real, asked = action.State("seen"), action.tallylock_json, []
    state.save({"tallylock": "tallylock", "plan_id": "a"*64, "no_file": ["missing", 5]})
    named = {"parts": ["12 cases: ", "a", ", ", "b`c", " and 10 more"]}
    seen = []
    for count, code in ((12, 0), (13, 0), (12, 5)):
        action.tallylock_json = lambda _, args, code=code: asked.append(args[0]) or (
            (code, {}) if args[0] == "export" else (0, json.loads(gate(0, 12, named))))
        seen.append(action.seen_in_runs(state, gate(5, count)))
    seen.append(action.seen_in_runs(state, gate(4)))
    action.tallylock_json = real
    names = {"count": 12, "cases": ["a", "b`c"]}
    report.check("the check adds the names and the one reason to its report, and nothing that does not fit", seen == [
        {"results_file": "missing", "not_locked": names}, {"results_file": "missing"}, {"results_file": "missing"}, {}]
        and asked == ["export", "gate", "export", "gate", "export"], f"{seen} {asked}")

    # In the gate's sentences of this version, and nowhere else.
    three, says = "was missing, was older than the run, or could not be read", {
        "missing": "was missing", "older": "was older than the run, so the run did not write it",
        "unreadable": "could not be read"}
    for why, words in says.items():
        for start in (
                "In 5 of 5 runs, the results file `a.jsonl`", "In 2 of 5 candidate runs, the results file `a`",
                "In both runs now, the results file", "The results file `a.jsonl`",
                "In the one run now, the results file `a`", "In 5 of 5 runs, one of the results files `a` and `b`",
                "In 5 of 5 runs, one of the two results files",
                "- No run gave results, so this blocks. In 3 of 3 runs, the results file `a.jsonl`"):
            for end in (".", ", and the command ended with exit code 127."):
                found = action.with_seen(f"### X\n\n{start} {three}{end}\n\nMore.\n", {"seen": {"results_file": why}})
                report.check(f"the reason in the text, {why}: {start[:40]}{end[:5]}", found
                             == f"### X\n\n{start} {words}{end}\n\nMore.\n", found)
    for text in (f"In 5 of 5 runs before, the results file `a` {three}.\n",
                 f"In 5 of 5 baseline runs, the results file {three}.\n",
                 f"In 5 of 5 runs in the baseline, the results file `a` {three}.\n",
                 f"- `The results file {three}.`\n"):
        report.check(f"what is said of another side stays: {text[:36]}", action.with_seen(text, {"seen": {
            "results_file": "missing"}}) == text)
    text = f"In 5 of 5 runs, the results file {three}.\n"
    report.check("without one reason the sentence stays", action.with_seen(text, {"seen": {}}) == text
                 and action.with_seen(text, {}) == text)
    # The names: in the comment for its sentence about the log, in the summary between the gate's words.
    line, two = "- Warning: 2 cases in the results are not in the lock, so they were not compared", {"seen": {
        "not_locked": {"count": 2, "cases": ["a", "b`c @x"]}}}
    short, given = line.replace("- Warning: ", "- Warning: `cases_not_locked`. ").replace(
        "the results", "the candidate's results"), "`a` and ``b`c @x``"
    for before, after in (
            (f"{line}. The log of this check says which.\n", f"{line}: {given}.\n"),
            (f"{line}. The log of the check that ran them names up to ten of them.\n", f"{line}: {given}.\n"),
            (f"{line}.\n", f"{line}: {given}.\n"),
            (f"{short}. To count them, write a new lock.\n", f"{short}: {given}. To count them, write a new lock.\n"),
            (line.replace("2 cases", "3 cases") + ".", line.replace("2 cases", "3 cases") + "."),
            (f"- `x\n{line}.`", f"- `x\n{line}.`")):
        found = action.with_seen(before, two)
        report.check(f"the names in the text: {before[:70]!r}", found == after, found)
    one = "- Warning: 1 case in the results is not in the lock, so it was not compared"
    found = action.with_seen(f"{one}. The log of this check says which.\n", {"seen": {"not_locked": {
        "count": 1, "cases": ["a"]}}})
    report.check("one name", found == f"{one}: `a`.\n", found)
    many = [f"case-{number}" for number in range(10)]
    found = action.with_seen(f"{line.replace('2 cases', '14 cases')}.", {"seen": {"not_locked": {
        "count": 14, "cases": many}}})
    report.check("ten names and a number", found.endswith(
        ": " + ", ".join(f"`{name}`" for name in many) + " and 4 more."), found)


def check_page(report, action):
    """The link to the log: the job that failed, when it is the only one, and else the run."""
    usual = {key: os.environ.get(key) for key in ("GITHUB_SERVER_URL", "GITHUB_REPOSITORY")}
    os.environ.update({"GITHUB_SERVER_URL": "https://github.invalid", "GITHUB_REPOSITORY": "owner/demo"})
    real, run, seen, asked = action.gh_json, "https://github.invalid/owner/demo/actions/runs/500", [], []
    red, green, busy = ({"id": number, "conclusion": end} for number, end in (
        (7, "failure"), (8, "success"), (9, None)))
    for answer, page in (({"jobs": [green, red, busy]}, f"{run}/job/7"), ({"jobs": [red, {**red, "id": 6}]}, None),
                         ({"jobs": [green, busy]}, None), ({"jobs": []}, None), (None, None), ([], None),
                         ({"jobs": [{**red, "id": "7/../x"}]}, None), ({"jobs": ["x"]}, None)):
        action.gh_json = lambda args, _, answer=answer: asked.append(args[1]) or answer
        found = action.check_log("")
        seen.append(found == (page or f"{run}/attempts/1") or found)
    action.gh_json = real
    report.check("the link to the log goes to the job that failed, and to the run when that is not certain", seen
                 == [True] * 8 and set(asked) == {"repos/owner/demo/actions/runs/500/attempts/1/jobs?per_page=100"},
                 f"{seen} {asked}")
    for key, value in usual.items():
        os.environ.pop(key)
        if value is not None:
            os.environ[key] = value


def end_of_log(report, action, state):
    """The end of a red check's log: the outcome, the reasons, and what the runs without results printed last."""
    folder, plan = WORK/"pieces"/"dead-runs", "a" * 64
    shutil.rmtree(folder, ignore_errors=True)
    folder.mkdir(parents=True)
    file = folder/"output.log"
    long, tail = "x" * action.LONG_LINE, action.OUTPUT_TAIL
    left_out, hidden = "(a line that is too long to show here)", "(a line with characters that cannot be shown here)"
    for what, data, count, wanted in (
            ("few lines", b"one\n\ntwo\n", 15, ["one", "two"]), ("no last line end", b"one\ntwo", 15, ["one", "two"]),
            ("nothing", b"", 15, []), ("only blanks", b" \n\t\n\r\n", 15, []),
            ("many lines", b"".join(b"%d\n" % number for number in range(40)), 15, [str(n) for n in range(25, 40)]),
            ("no room", b"one\n", 0, []), ("a line as long as it can be", f"{long}\n".encode(), 15, [long]),
            ("a longer one", f"first\n{long}y\nlast\n".encode(), 15, ["first", left_out, "last"]),
            ("colours, a title and a tab", b"\x1b[1;31mred\x1b(B\x1b[m\tone\n\x1b]0;title\x07two\n\x1b7three\x1b8\n",
             15, ["red\tone", "two", "three"]), ("half of such a command", b"one\x1b(\ntwo\n", 15, [hidden, "two"]),
            ("a progress bar", b"start\r  0%\r 50%\r100%\r\nend\r\n", 15, ["100%", "end"]),
            # GitHub hides a secret where all of it stands as it is. So a line is never changed, only left out.
            ("a secret with a sign that nobody sees", b"key=ab\x01cd\nkey=\xe2\x80\xaeabcd\n", 15, [hidden] * 2),
            *((f"a line with {char!r}", f"one\n{char}two{char}\n".encode(), 15, ["one", hidden]) for char in (
                "\0", "\x07", "\x0b", "\x7f", "\x85", "\x9b", "\u200b", "\u202e", "\u2028", "\ue000")),
            ("other blanks, and some at the end", "  10\u00a0%\u3000\u00e9 \t \n".encode(), 15, [
                "  10\u00a0%\u3000\u00e9 \t "]),
            ("bytes that are no text", b"\xff\xfe\n", 15, ["\ufffd\ufffd"]),
            ("more than is read", b"KEY" + b"k" * tail + b"\nend\n", 15, ["end"]),
            ("one line, and more than is read", b"KEY" + b"k" * tail, 15, [left_out]),
            ("one line with its end, and more than is read", b"KEY" + b"k" * tail + b"\n", 15, [left_out])):
        file.write_bytes(data)
        found = action.last_lines(file, count)
        report.check(f"the last lines of an output with {what}", found == wanted, str(found)[:300])
    os.mkfifo(folder/"pipe")
    (folder/"link").symlink_to(file)
    found = [action.last_lines(folder/name, 15) for name in ("none", "pipe", "link", ".")]
    report.check("nothing but a file is read as an output", found == [None] * 4, str(found))
    # The first run of each kind, with its number.
    trace = "Traceback\n  File x\nKeyError: 'k'\n"
    kinds = {"fine": ("completed", 0, None), "exit": ("failed", 1, "exit code 1"), "none": (
        "failed", 0, "import import_unreadable"), "term": ("aborted", None, "interrupted by SIGTERM"), "rows": (
            "failed", 0, "import import_no_rows")}

    def ledger(*runs):
        """A plan with these runs, each as (kind, output, error output, score), and its receipt file."""
        shutil.rmtree(folder/".tallylock", ignore_errors=True)
        lines = []
        for number, (kind, usual, errors, score) in enumerate(runs, 1):
            place = folder/".tallylock"/"plans"/plan/"attempts"/f"run-{number}"
            (place/"artifacts").mkdir(parents=True)
            outcome, code, reason = kinds[kind]
            (place/"result.json").write_text(json.dumps({"reason": reason}))
            for name, text in (("stdout.log", usual), ("stderr.log", errors)):
                if text is not None:
                    (place/"artifacts"/name).write_text(text)
            lines.append(json.dumps({"attempt_id": place.name, "outcome": outcome, "exit_code": code, "score": score}))
        (folder/"receipt.json").write_text(json.dumps({"ledger": lines}))
    here, usual = os.getcwd(), {"plan_id": plan, "receipt": str(folder/"receipt.json"), "inputs": {"lock": "x.json"}}
    os.chdir(folder)
    fine, crash, quiet = ("fine", "30 of 30\n", "", None), ("exit", "", trace, None), ("none", "", "", None)
    traced = [f"    {line}" for line in trace.splitlines()]
    numbers = "".join(f"{number}\n" for number in range(30))
    for what, lock, runs, wanted in (
            ("all runs gave results", True, [fine, fine], []),
            ("two died in the same way", True, [fine, crash, crash], [
                "Run 2 of 3 gave no results. The last lines of its error output:", *traced]),
            ("one was silent", True, [quiet, fine], ["Run 1 of 2 gave no results, and it printed nothing."]),
            ("one printed to both", True, [("exit", numbers, trace, None)], [
                "Run 1 of 1 gave no results. The last lines of its output:", *(f"    {n}" for n in range(18, 30)),
                "The last lines of its error output:", *traced]),
            ("one printed no errors", True, [("exit", "a\nb\n", "", None)], [
                "Run 1 of 1 gave no results. The last lines of its output:", "    a", "    b"]),
            ("each died in another way", True, [crash, quiet, ("term", "x\n", "", None), ("rows", "y\n", "", None)], [
                "Run 1 of 4 gave no results. The last lines of its error output:", *traced,
                "Run 2 of 4 gave no results, and it printed nothing.",
                "Run 3 of 4 gave no results. The last lines of its output:", "    x"]),
            ("the first of a kind has no output on file", True, [("exit", None, None, None), crash], [
                "Run 2 of 2 gave no results. The last lines of its error output:", *traced]),
            ("one gave no score", False, [("fine", "x\n", "", None), ("fine", "x\n", "", {"numerator": 1})], [
                "Run 1 of 2 gave no score. The last lines of its output:", "    x"]),
            ("a score, but an exit code", False, [("exit", "s\n", "", {"numerator": 1})], [
                "Run 1 of 1 failed. The last lines of its output:", "    s"])):
        ledger(*runs)
        found = action.dead_runs({**usual, "inputs": {"lock": lock and "x.json"}})
        report.check(f"the end of the log when {what}", found == wanted, str(found))
    ledger(crash)
    (folder/"receipt.json").write_text(json.dumps({"ledger": [json.dumps({
        "attempt_id": "../run-1", "outcome": "failed", "exit_code": 1, "score": None})]}))
    report.check("no name of a run leads out of its plan", action.dead_runs(usual) == [])
    # What stands before that. A step of the action that stops leaves its message, and it is the reason then.
    gate = folder/"gate.json"
    gate.write_text(json.dumps({"format": action.GATE_FORMATS[0], "verdict": "blocked", "reasons": [
        {"code": "no_results", "severity": "block"}, {"code": "no_lock", "severity": "warn"}]}))
    stopped = "TallyLock release check: could not complete.\n- The check stopped with exit code 2. "
    ran = [f"- {action.SENTENCES['no_results']}\n", "Run 1 of 1 gave no results. The last lines of its error output:\n"]
    for what, data, wanted in (
            ("compared", {**usual, "gate_report": str(gate)}, "TallyLock release check: blocked, no `x` results.\n"),
            ("stopped", {"code": 2, "said": "Input `repeat` is wrong."}, f"{stopped}Input `repeat` is wrong.\n"),
            ("stopped for a reason", {"code": 3, "reasons": ["candidate_dirty"], "said": "x"},
             f"TallyLock release check: blocked.\n- {action.SENTENCES['candidate_dirty']}\n"),
            ("stopped, and nobody knows why", {"code": 2}, f"{stopped}See the step log.\n"),
            ("was refused by TallyLock", {"code": 2, "said": "No.", "told": [
                "cannot open\x1b[1m 'a`b'\n\n::x\n", "a\x07"]},
             f"{stopped}No.\n    cannot open 'a`b'\n    ::x\n    {hidden}\n"),
            ("lost its receipt file", {**usual, "code": 2, "receipt": "none.json"}, f"{stopped}See the step log.\n")):
        ledger(crash)
        state.save(data)
        state.path("summary.md").write_text("## TallyLock release check: blocked, no `x` results.\n\nThe text.\n")
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            action.log_end(state, data, action.load_report(data))
        wanted = "".join([wanted, *ran, "\n".join(traced), "\n"] if what == "compared" else [wanted])
        text = out.getvalue()
        if "lost" in what:
            report.check("a lost receipt file does not stop the last step", text.startswith(
                "The output of the runs could not be read: FileNotFoundError\n"), text)
            text = text.partition("\n")[2]
        report.check(f"the end of the log of a check that {what}", text == "\n" + (
            wanted if "refused" in what else wanted.replace("`", "")) + "\n", text)
    os.chdir(here)


def stopped_checks(report, action, state):
    """A check that stops before it runs the eval leaves one word. The comment has the sentence, and looks at the tested
    commit itself."""
    usual = {key: os.environ.get(key) for key in (
        "GITHUB_OUTPUT", "GITHUB_EVENT_NAME", "GITHUB_WORKSPACE", "GITHUB_REPOSITORY", "GITHUB_SERVER_URL", "TL_NAME")}
    folder = WORK/"pieces"/"stopped"
    shutil.rmtree(folder, ignore_errors=True)
    folder.mkdir(parents=True)
    os.environ.update({"GITHUB_EVENT_NAME": "pull_request", "GITHUB_OUTPUT": str(folder/"outputs"),
                       "GITHUB_REPOSITORY": "owner/demo", "GITHUB_SERVER_URL": "https://github.com"})
    source = (h.ROOT/"scripts"/"tallylock_action.py").read_text(encoding="utf-8")
    words = set(re.findall(r'raise Stop\((?:[^()]|\([^()]*\))*"([a-z]+)"\)\n', source))
    words |= set(re.findall(r'raise Stop\([0-9], "([a-z_]+)"', source)) | {"option"}
    report.check("every word for a stop has its sentence, and no sentence is without one", set(action.STOPPED) <= words
                 and {"lock", "permission", "install", "github", "attempts"} <= words, str(sorted(words)))

    # The check: the word in a file of its own, for a comment, and only when the eval did not run.
    for what, data, event, name, wanted in (
            ("stopped for an option, before it knew its name", {"code": 2, "why": "option"}, "pull_request", "tone",
             ["true", "tallylock-tone-stopped", "option"]),
            ("stopped later", {"code": 5, "why": "github", "inputs": {"name": "tone", "ledger_store": "none"}},
             "pull_request", "tone", ["true", "tallylock-tone-stopped", "github"]),
            ("stopped after its runs", {"code": 5, "why": "github", "plan_id": "a" * 64, "inputs": {
                "name": "tone", "ledger_store": "none"}}, "pull_request", "tone",
             ["false", "tallylock-tone-stopped", None]),
            ("stopped for something else", {"code": 5, "why": "claim_too_long"}, "pull_request", "tone",
             ["false", "tallylock-tone-stopped", None]),
            ("stopped, and nobody knows why", {"code": 5}, "pull_request", "tone",
             ["false", "tallylock-tone-stopped", None]),
            ("stopped on the base branch", {"code": 5, "why": "github"}, "push", "tone",
             ["false", "tallylock-tone-stopped", None]),
            ("has a name that is none", {"code": 2, "why": "option"}, "pull_request", "../x",
             ["true", "tallylock-release-stopped", "option"])):
        os.environ.update({"TL_NAME": name, "GITHUB_EVENT_NAME": event})
        (folder/"outputs").write_text("")
        own = action.State("check")
        own.save(data)
        own.path(action.WHY_FILE).unlink(missing_ok=True)
        action.check_paths(own)
        found = h.read_outputs(folder/"outputs")
        file = Path(found["stopped-file"])
        report.check(f"a check that {what}: its word", [found["stopped"], found["stopped-artifact"], file.read_text(
            ) if file.is_file() else None] == wanted, str(found))
    os.environ["GITHUB_EVENT_NAME"] = "pull_request"
    # The message, the word and the exit code belong to the first stop.
    own.save({})
    own.fail(2, "shallow_clone", "First.", "shallow_clone")
    own.fail(5, None, "Second.", "github")
    found = own.load()
    report.check("the first stop of a check says why", found == {
        "code": 2, "said": "First.", "why": "shallow_clone", "reasons": ["shallow_clone"]}, str(found))

    # The comment: the word of this attempt, and nothing else.
    real = action.api_or_missing, action.gh
    now, label = "2026-12-01T10:00:00Z", "tallylock-tone-stopped"

    def packed(word, name=action.WHY_FILE):
        out = io.BytesIO()
        with zipfile.ZipFile(out, "w") as archive:
            archive.writestr(name, word)
        return out.getvalue()

    def item(number=1, made="2026-12-01T10:00:05Z", **more):
        return {"id": number, "name": label, "size_in_bytes": 200, "created_at": made, "workflow_run": {"id": 500},
                **more}
    for what, items, zips, wanted in (
            ("nothing", [], {}, None), ("the word of this attempt", [item()], {1: packed("lock")}, "lock"),
            ("the word of the attempt before", [item(made="2026-12-01T09:59:59Z")], {1: packed("lock")}, None),
            ("one of each", [item(), item(2, "2026-12-01T09:00:00Z")], {1: packed("lock"), 2: packed("option")},
             "lock"),
            ("two of this attempt", [item(2, "2026-12-01T10:00:06Z"), item()], {1: packed("lock"), 2: packed("option")},
             "option"),
            ("another name", [item(name="tallylock-tone")], {1: packed("lock")}, None),
            ("another run", [item(workflow_run={"id": 501})], {1: packed("lock")}, None),
            ("a large one", [item(size_in_bytes=4096)], {1: packed("lock")}, None),
            ("a word that nobody knows", [item()], {1: packed("<b>")}, None),
            ("a long text", [item()], {1: packed("lock" * 100)}, None),
            ("another file", [item()], {1: packed("lock", "x.txt")}, None),
            ("bytes that are no zip", [item()], {1: b"lock"}, None), ("no answer", None, {}, None)):
        def api(path, _, *flags, there=False):
            if items is None:
                raise action.Stop(5, None, "No.", "github")
            return {"artifacts": items} if "/artifacts?" in path else {"run_started_at": now} if path.endswith(
                "/attempts/1") else None
        action.api_or_missing = api
        action.gh = lambda args, _: subprocess.CompletedProcess(args, 0, zips[int(args[1].split("/")[-2])], b"")
        report.check(f"why the check stopped, with {what}", action.why_stopped("tone", "") == wanted)
    action.api_or_missing, action.gh = real

    # The lock, at the tested commit.
    repo = folder/"repo"
    repo.mkdir()
    h.sh(["git", "init", "-q", "-b", "main"], cwd=repo)
    (repo/"evals").mkdir()
    (repo/"evals"/"lock.json").write_text("{}")
    base = h.commit(repo, "the base")
    commits = {"the same": base}
    for name, edit in (("gone", lambda: (repo/"evals"/"lock.json").unlink()),
                       ("a link", lambda: (repo/"evals"/"lock.json").symlink_to("../x.json")),
                       ("a folder", lambda: ((repo/"evals"/"lock.json").unlink(), (repo/"evals"/"lock.json").mkdir(),
                                             (repo/"evals"/"lock.json"/"x").write_text("x"))),
                       ("in a link", lambda: (shutil.rmtree(repo/"evals"), (repo/"real").mkdir(), (
                           repo/"real"/"lock.json").write_text("{}"), (repo/"evals").symlink_to("real")))):
        edit()
        commits[name] = h.commit(repo, name)
    os.environ["GITHUB_WORKSPACE"] = "/job/demo"
    for path, where, wanted in (
            ("evals/lock.json", "the same", None), ("./evals//lock.json", "the same", None),
            ("/job/demo/evals/lock.json", "the same", None), ("evals/x.json", "the same", ["none", "evals/x.json"]),
            ("evals/lock.json", "gone", ["deleted", "evals/lock.json"]),
            ("evals/lock.json", "a link", ["link", "evals/lock.json"]),
            ("evals/lock.json", "a folder", ["deleted", "evals/lock.json"]),
            ("evals/lock.json", "in a link", ["link", "evals"]),
            ("../lock.json", "the same", ["outside", "../lock.json"]),
            ("evals/../../x/lock.json", "the same", ["outside", "../x/lock.json"]),
            ("/tmp/lock.json", "the same", ["outside", "/tmp/lock.json"]), (None, "the same", None)):
        found = action.lock_place(path, base, commits[where], repo)
        report.check(f"the lock {path} in a commit where it is {where}", found == wanted, str(found))
    os.environ["GITHUB_WORKSPACE"] = ""
    report.check("an absolute path is outside where nobody knows the workspace", action.lock_place(
        "/evals/lock.json", base, base, repo) == ["outside", "/evals/lock.json"])
    path = folder/"disk"
    path.mkdir()
    (path/"lock.json").write_text("{}")
    (path/"link.json").symlink_to("lock.json")
    (path/"linked").symlink_to(path)
    found = [action.lock_is_there(path/name) for name in (
        "lock.json", "link.json", "linked/lock.json", "none.json", ".")]
    report.check("the check itself takes a file for a lock, and no link", found == [True, False, False, False, False],
                 str(found))

    # The sentences.
    log = "https://github.com/owner/demo/actions/runs/500/job/9"
    steps = STEPS.replace("          lock: evals/lock.json\n          import", "          command: '[\"python\", "
                          "\"evals/run.py\"]'\n          lock: evals/lock.json\n          import")
    start, about = "The check stopped before it ran your eval", action.START_PAGE

    def told(text=steps, path="evals/lock.json", **more):
        return action.stopped_words({"log": log, "steps": action.action_steps(text), "inputs": {
            "name": "release", "version": "0.3.7", "lock": path}, **more})
    for why, said in (
            ("option", ": one of its options has a value that it does not take, or does not go with another one. "
             f"[Its log]({log}) names it."),
            ("lock", f": it could not read its lock file. [Its log]({log}) says more."),
            ("shallow_clone", ": it needs the whole history. Give the step `actions/checkout` in its job `fetch-depth: "
             "0`."),
            ("checkout_mismatch", ": its job had checked out another commit than the one that is tested. Without "
             "`ref:`, the step `actions/checkout` takes the right one."),
            ("candidate_dirty", ": something in its job had changed files that git tracks, so its runs would not be "
             f"those of this commit. [Its log]({log}) names them."),
            ("permission", ": GitHub did not let it read workflow runs. It needs `permissions:` with `actions: read`, "
             f"as [the README]({about}) shows."),
            ("install", ": TallyLock could not be installed. That can be an outage. Run this check again. "
             f"[Its log]({log}) says more."),
            ("github", ": it could not read from GitHub. That can be an outage. Run this check again. "
             f"[Its log]({log}) says more."),
            ("attempts", ": this commit has as many recorded runs as `max-attempts` allows. Push a new commit, or "
             "raise `max-attempts`.")):
        found = told(check_why=why)
        report.check(f"the sentence for {why}", found == start + said, found)
    for what, text, said in (
            ("repeat", steps.replace("          lock: evals", "          repeat: 60\n          lock: evals", 1),
             "`Input repeat must be a whole number from 1 to 50.`"),
            ("no command", STEPS, "`With import and no command there is one run, and the noise rule needs at least 3. "
             "Give the input command, or set rule: exact.`"),
            ("a baseline with signs in its words", steps.replace("baseline: branch", "baseline: main", 1),
             "`Input baseline must be release, branch, release:<tag>, file:<path> or none.`"),
            ("a value that the file does not show", steps.replace(
                "          lock: evals", "          repeat: ${{ x }}\n          lock: evals", 1), None),
            ("two checks of one name", steps.replace("  comment:\n", "  other:\n" + "".join(re.findall(
                "    steps:\n.*?(?=  comment:)", steps, re.S)) + "  comment:\n").replace(
                    "          lock: evals", "          repeat: 60\n          lock: evals", 1), None),
            ("a comment that has the wrong value", steps.replace("          check-result:", "          repeat: 60\n"
                                                                "          check-result:"), None)):
        found = told(text, check_why="option")
        report.check(f"a wrong option, {what}: named as the check names it, or not at all", found == (
            f"{start}, because one of its options is wrong: {said}" if said else told(check_why="option")), found)
    none = (f"{start}. There is no file `evals/lock.json` at the tested commit. If the lock has another name, correct "
            "`lock:` in the workflow file. If there is none yet, ")
    block = [f"{none}run your eval once, write a lock with these commands, and commit it in this pull request:",
             "```sh\npipx install --force 'tallylock==0.3.7'\ntallylock lock new --profile 'deepeval-test-run-v2' "
             "--cases-from '.deepeval/.latest_run_full.json' --name 'release' --out 'evals/lock.json'\n```",
             "Without pipx, `uv tool install` works as well, or `pip install` in a virtual environment."]
    imported = "import: deepeval-test-run-v2:.deepeval/.latest_run_full.json"
    for what, place, text, said in (
            ("outside", ["outside", "../x.json"], steps, f"{start}. `lock:` points outside this repository."),
            ("a link", ["link", "ev`als"], steps, f"{start}. ``ev`als`` is a link, and TallyLock does not follow "
             "links."),
            ("deleted", ["deleted", "evals/lock.json"], steps, f"{start}. This pull request deletes the lock file "
             "`evals/lock.json`. Put it back."),
            ("not there", ["none", "evals/lock.json"], steps, "\n\n".join(block)),
            ("not there, and nobody knows another option", ["none", "evals/lock.json"], steps.replace(
                "          lock: evals", "          repeat: ${{ x }}\n          lock: evals", 1), "\n\n".join(block)),
            ("not there, and nobody knows the results file", ["none", "evals/lock.json"], STEPS.replace(
                imported, "import: ${{ x }}"), f"{none}[write one]({about})."),
            ("not there, and the format has a strange name", ["none", "evals/lock.json"], steps.replace(
                imported, "import: 'x v1:a.json'"), f"{none}[write one]({about})."),
            ("not there, with two results files", ["none", "evals/lock.json"], steps.replace(
                imported, "import: x-v1:a.json,b.json"), f"{none}[write one]({about})."),
            ("not there, and the results are elsewhere", ["none", "evals/lock.json"], steps.replace(
                imported, "import: x-v1:../a.json"), f"{none}[write one]({about})."),
            ("not there, and it has a strange name", ["none", "evals/a'b.json"], steps, none.replace(
                "lock.json", "a'b.json") + f"[write one]({about})."),
            ("not there, and it is no JSON file", ["none", "evals/lock"], steps, none.replace("lock.json", "lock")
             + f"[write one]({about}).")):
        found = told(text, check_why="lock", lock_place=place)
        report.check(f"a lock that is {what}: the way out", found == said, found)
    # Nobody left a word, or it is this job that stopped.
    ours = "The job that writes this comment stopped"
    page = "https://github.com/owner/demo/actions/runs/500/attempts/1"
    for what, more, said in (
            ("nobody knows why", {}, "The check left no receipt file for this commit, so there is nothing to compare. "
             f"Open [the log of this check]({log})."),
            ("this job stopped", {"code": 5}, "The comment job could not decide. See its log."),
            ("this job stopped for a lost history", {"code": 2, "why": "shallow_clone"},
             "The comment job could not decide. See its log."),
            ("this job has a wrong option", {"code": 2, "why": "option", "said": "Input x is `<b>`."},
             f"{ours}, because one of its options is wrong: ``Input x is `<b>`.``"),
            ("this job cannot read runs", {"code": 2, "why": "permission"}, f"{ours}{{permission}}"),
            ("this job cannot read from GitHub", {"code": 5, "why": "github"}, f"{ours}{{github}}"),
            ("this job cannot install TallyLock", {"code": 5, "why": "install"}, f"{ours}{{install}}"),
            ("both stopped", {"code": 2, "why": "option", "said": "x", "check_why": "install"}, f"{start}{{install}}")):
        found, link = told(**more), f"[Its log]({log if 'check_why' in more else page})"
        said = said.replace("{permission}", f": {action.STOPPED['permission']}").replace(
            "{github}", f": {action.STOPPED['github']}").replace("{install}", f": {action.STOPPED['install']}").replace(
            "{log}", link)
        report.check(f"no receipt file, and {what}", found == said, found)
    for key, value in usual.items():
        os.environ.pop(key, None)
        if value is not None:
            os.environ[key] = value


def no_baseline(report, action, state, data):
    """A base branch without a baseline that can be used: what the action says in place of the gate, which only knows
    that it got none. The gate's own words are those of 0.3.6 and of 0.3.7."""
    gone = "There is no receipt recorded by this repository's own run on {} for this gate, so nothing was compared.\n"
    way = "When this workflow runs on {}, that run records the baseline for the pull requests after it.\n"
    fails, ran = "- Fails the check: Another reason.\n", "Your 16 cases ran 5 times: 98.8% passed.\n"
    texts = ((f"{fails}- Warning: {gone.format('main')}\nMore.\n", f"{fails}\nMore.\n"),
             (f"- Warning: {gone.format('a_b')}- Warning: More.\n", "- Warning: More.\n"),
             (f"- Warning: `no_baseline`. {gone.format('`main`')}\nMore.\n", "\nMore.\n"),
             (f"{ran}\n{way.format('`main`')}\nMore.\n", f"{ran}\nMore.\n"),
             (f"- `{way.format('x').strip()}`\n",) * 2)
    for number, (text, without) in enumerate(texts):
        text, without = f"The first line.\n\n{text}", f"The first line.\n\n{without}".replace("\n\n\n", "\n\n")
        found = [action.with_reason(text, {"baseline": baseline}) for baseline in (
            {"kind": "branch_missing", "reason": "baseline_expired"}, {"kind": "branch_missing", "reason": None},
            {"kind": "branch"}, None)]
        report.check(f"what the gate says when it gets no baseline goes only where the action knows why ({number})",
                     found == [without, text, text, text], str(found))
    # The sentences for a run of the base branch that nothing can be compared with.
    usual = {key: os.environ.get(key) for key in ("GITHUB_SERVER_URL", "GITHUB_REPOSITORY")}
    os.environ.update({"GITHUB_SERVER_URL": "https://github.invalid", "GITHUB_REPOSITORY": "owner/demo"})
    page, seen = "https://github.invalid/owner/demo/actions/runs/120", []
    for empty, done, words in (("no_results", 0, "No run gave results"),
                               ("mostly_errors", 5, "Half or more of the results were errors or missing"),
                               ("few_results", 2, "Only 2 of 5 runs gave results"),
                               ("few_results", 1, "Only 1 of 5 runs gave results")):
        item = {"commit": "d" * 40, "run": 120, "attempt": 1, "behind": 1, "empty": empty, "completed": done, "runs": 5}
        for branch, behind, kind, rest in (
                ("main", 2, "branch", "so the baseline is an older one, from 1 commit before it."),
                ("a`b", 5, "branch", "so the baseline is an older one, from 4 commits before it."),
                ("main", None, "branch_missing", "and GitHub holds no older baseline that can be used.")):
            baseline = {"kind": kind, "branch": branch, "behind": behind, "without_results": item}
            said = action.passed_over(baseline)
            wanted = f"{words} in [the check of {action.safe_code(branch)} at dddddddd]({page}), {rest}"
            seen.append(said == [wanted] or [said, wanted])
        text = action.repair_first(baseline)
        seen.append(text.startswith(f"Next: open [that check]({page}). ") and "on-no-baseline" not in text or text)
    report.check("a run of the base branch without usable results: what it gave, where it is, and what counts instead",
                 seen == [True] * 16, str(seen))
    # The first line and its place, for a pull request that has results and for one that has none itself.
    raw = {**action.POLICY_INPUTS, "baseline": "branch"}
    missing = {"kind": "branch_missing", "branch": "main", "reason": "branch_without_results", "without_results": item}
    data = {**data, "baseline": missing, "changed": [], "pull": {"head": "a" * 40, "base_ref": "refs/heads/main"}}
    words = f"Only 1 of 5 runs gave results in [the check of `main` at dddddddd]({page}), and GitHub holds no older"
    for blocks, notes, verdict, line, top in (
            (["branch_without_results"], [], "blocked", "`main` has no usable results, so this check is red", True),
            (["no_results", "branch_without_results"], [], "blocked", "not compared, so this check is red", False),
            (["no_results"], ["branch_not_found"], "blocked", "not compared, so this check is red", False),
            ([], ["branch_not_found"], "pass", "not compared, but this check is green", True)):
        state.path("comment.md").write_text(GATE_TEXT.replace("{}", "not compared, but the check passes"))
        inputs = {**data["inputs"], "raw": raw, "check_result": "failure" if verdict == "blocked" else "success"}
        found = action.answer_text(state, {**data, "inputs": inputs, "blocks": blocks, "notes": notes,
                                           "verdict": verdict})[2]
        report.check(f"{blocks or 'no block'}: the first line, and what the base branch has", found.splitlines()[0]
                     == f"### TallyLock: {line}" and words in found and (found.find(words) < found.index("<details>"))
                     is top and ("Next: open [that check](" in found) is (top and verdict == "blocked")
                     and (action.NOTES["branch_not_found"] in found) is (verdict == "pass"), found)
    for key, value in usual.items():
        os.environ.pop(key)
        if value is not None:
            os.environ[key] = value


def counts(report, action):
    """What became of the earlier checks of a pull request, in words that fit every number."""
    red, green, none = "blocked", "pass", "no_answer"
    cases = (([red], "1, and it was red."), ([green], "1, and it was green."), (["error"], "1, and it gave no answer."),
             ([red, red], "2, and both were red."), ([green, green], "2, and both were green."),
             ([none, none], "2, and neither gave an answer."), ([red, green], "2, and 1 was red."),
             ([green, none], "2, and 1 was green. 1 gave no answer."),
             ([red, none], "2, and 1 was red. 1 gave no answer."),
             ([red] * 5, "5, and all were red."), ([green] * 3, "3, and all were green."),
             ([none] * 4, "4, and none gave an answer."), ([red, red, green, green, green], "5, and 2 were red."),
             ([red, green, green], "3, and 1 was red."),
             ([red, red, green, none, none], "5, and 2 were red. 2 gave no answer."),
             ([green, green, none], "3, and 2 were green. 1 gave no answer."))
    found = [(action.colours(verdicts), wanted) for verdicts, wanted in cases]
    report.check("earlier checks: how many, and what became of them", all(one == two for one, two in found), str(
        [item for item in found if item[0] != item[1]]))
    found = [action.other_answers([], dropped, False) for dropped in ((0, 0), (3, 0), (3, 1), (3, 2))]
    start = "\nOlder checks that this comment no longer holds: 3, and"
    report.check("and those that the comment no longer holds", found == [
        "", f"{start} none was red.\n", f"{start} 1 was red.\n", f"{start} 2 were red.\n"], str(found))


# The workflow file of the README, cut down to what a reader of it looks for.
STEPS = """name: TallyLock
on:
  pull_request:
jobs:
  check:
    runs-on: ubuntu-24.04
    steps:
      - uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1 # v7.0.1
        with:
          fetch-depth: 0
      - uses: TriplePassLabs/tallylock-action@0123456789abcdef0123456789abcdef01234567 # v2.1.5
        env:
          KEY: ${{ secrets.KEY }}
        with:
          lock: evals/lock.json
          import: deepeval-test-run-v2:.deepeval/.latest_run_full.json
          baseline: branch
  comment:
    needs: check
    steps:
      - uses: TriplePassLabs/tallylock-action/comment@0123456789abcdef0123456789abcdef01234567 # v2.1.5
        with:
          lock: evals/lock.json
          baseline: branch
          check-result: ${{ needs.check.result }}
"""
CHECK_WITH, COMMENT_WITH = "          import: deepeval-test-run-v2:", "          check-result: "


def workflow_file(report, action, data):
    """What the action reads in a workflow file: the place of an option, and options that only one step has. Whatever is
    not in the plain form of our pages is not known, and then no place is named."""
    usual = {key: os.environ.get(key) for key in ("GITHUB_JOB", "GITHUB_WORKFLOW_REF", "GITHUB_REPOSITORY")}
    os.environ.update({"GITHUB_JOB": "comment", "GITHUB_REPOSITORY": "owner/demo",
                       "GITHUB_WORKFLOW_REF": "owner/demo/.github/workflows/tallylock.yml@refs/pull/7/merge"})
    raw = {**action.POLICY_INPUTS, "baseline": "branch", "tallylock-version": ""}
    results = "deepeval-test-run-v2:.deepeval/.latest_run_full.json"

    def told(text, name="release", **more):
        return {"steps": action.action_steps(text), "inputs": {"name": name, "raw": {**raw, **more}}}

    def place(text, name="release"):
        return action.option_place(told(text, name)).replace("under `with:` ", "")
    here = "in the jobs `check` and `comment` of `.github/workflows/tallylock.yml`"
    unknown = "in the step of this check and in the step of its comment"
    report.check("a workflow file in the README's form: both steps, their jobs and their inputs", action.action_steps(
        STEPS) == [["", "check", {"lock": "evals/lock.json", "import": results, "baseline": "branch"}],
                   ["/comment", "comment", {"lock": "evals/lock.json", "baseline": "branch", "check-result": None}]]
                 and place(STEPS) == here, str(action.action_steps(STEPS)))
    for name, count in (("README.md", 1), ("EVAL_TOOLS.md", 3)):
        blocks = re.findall(r"^```yaml\n(name: .*?)^```$", document(name), re.M | re.S)
        found = [[(kind, job) for kind, job, _ in action.action_steps(block)] for block in blocks]
        report.check(f"every whole workflow file of {name} is read",
                     found == [[("", "check"), ("/comment", "comment")]] * count, str(found))
    tone = STEPS.replace("          lock:", "          name: tone\n          lock:")
    two = STEPS + tone.split("jobs:\n")[1].replace("  check:", "  check-tone:").replace("  comment:", "  comment-tone:")
    found = [place(two), place(two, "tone")]
    os.environ["GITHUB_JOB"] = "comment-tone"
    found += [place(two, "tone")]
    os.environ["GITHUB_JOB"] = "comment"
    report.check("two gates in one file: the gate is named, and only in the job of its own comment", found == [
        f"of the gate `release` {here}", unknown, "of the gate `tone` in the jobs `check-tone` and `comment-tone` of "
        "`.github/workflows/tallylock.yml`"], str(found))
    os.environ["GITHUB_JOB"] = "check"
    found = place(STEPS.replace("  comment:\n    needs: check\n    steps:\n", ""))
    os.environ["GITHUB_JOB"] = "comment"
    report.check("both steps in one job: the job is named once", found == "in the step of this check and in the step "
                 "of its comment, both in the job `check` of `.github/workflows/tallylock.yml`", found)
    seen = []
    for ref, path in (("tallylock.yml@refs/heads/main", "tallylock.yml"), ("a@b.yml@refs/pull/7/merge", "a@b.yml"),
                      ("x.yml@y.yml@refs/tags/v1", "x.yml@y.yml"), ("x.yml@refs/heads/a@refs/b.yml", "x.yml"),
                      ("x.yml@refs@refs/heads/main", None), ("x.txt@refs/heads/x.yml", None), ("x.yml", "x.yml"),
                      ("a/x.yml@refs/heads/main", None), ("", None)):
        os.environ["GITHUB_WORKFLOW_REF"] = f"owner/demo/.github/workflows/{ref}"
        found = action.workflow_path()
        seen.append(found == (path and f".github/workflows/{path}") or [ref, found])
    os.environ["GITHUB_WORKFLOW_REF"] = "owner/demo/.github/workflows/tallylock.yml@refs/pull/7/merge"
    report.check("the workflow's file is known by its whole name, also with an @ in it", seen == [True] * 9, str(seen))
    swap, ours, dash = STEPS.replace, "TriplePassLabs/tallylock-action@", "      - uses: "
    whole = f"{dash}{ours}" + STEPS.split(f"{dash}{ours}")[1].split("\n  comment:")[0]
    for case, text, known in (
            ("quoted keys and values", swap("baseline: branch", """'baseline': "branch" # main"""), True),
            ("the name of a step first", swap(f"{dash}{ours}", f"      - name: Check\n        uses: {ours}"), True),
            ("the action under another owner", swap("TriplePassLabs/", "acme/"), True),
            ("a list right under its key", swap("\n      ", "\n    "), True),
            ("a value of the check that goes on in the next line", swap(
                CHECK_WITH, f"          allow-unknown: cost,\n            interventions\n{CHECK_WITH}"), True),
            ("a value over several lines beside the inputs", swap(
                CHECK_WITH, f"          check-files: |\n            name: tone\n            evals/**\n{CHECK_WITH}"),
             True),
            ("comments and empty lines", swap("        with:\n", "\n        # baseline: none\n        with: # x\n"),
             True),
            ("a list of another kind", swap("    needs: check\n", "    needs: check\n    strategy:\n      matrix:\n"
                                            "        include:\n          - name: tone\n"), True),
            ("a command that looks like a step", swap(
                f"{dash}actions", "      - run: |\n          - uses: a/tallylock-action@v2\n            with:\n"
                f"              name: x\n{dash}actions"), True),
            ("nothing in it", "", False),
            ("a call of a workflow", "jobs:\n  check:\n    uses: ./.github/workflows/x.yml\n", False),
            ("a name out of an expression", swap(CHECK_WITH, f"          name: ${{{{ matrix.x }}}}\n{CHECK_WITH}"),
             False),
            ("inputs with an anchor", swap("        with:\n          lock", "        with: &all\n          lock"),
             False),
            ("inputs that are merged in", swap(CHECK_WITH, f"          <<: *all\n{CHECK_WITH}"), False),
            ("inputs on one line", swap(COMMENT_WITH, f"          {{x: y}}\n{COMMENT_WITH}"), False),
            ("a step on one line", swap(whole, f"      - {{uses: {ours}v2, with: {{lock: x}}}}"), False),
            ("two checks of one name", swap(whole, f"{whole}\n{whole}"), False),
            ("another check whose inputs are not known", swap(whole, f"{whole}\n{dash}{ours}v2\n        with: *all"),
             False),
            ("inputs that do not stand under each other", swap(CHECK_WITH, f"         repeat: 5\n{CHECK_WITH}"),
             False),
            ("two comments of one name", STEPS + "      - uses: " + STEPS.split("      - uses: ")[-1], False),
            ("no comment", STEPS.split("  comment:")[0], False), ("no check", swap(ours, "x/y@"), False),
            ("the comment in another job", swap("  comment:", "  other:"), False),
            ("another baseline than this step got", swap(
                f"baseline: branch\n{COMMENT_WITH}", f"baseline: release\n{COMMENT_WITH}"), False)):
        found = place(text)
        report.check(f"a workflow file with {case}: {'the' if known else 'no'} place is named",
                     found == (here if known else unknown), f"{found} {action.action_steps(text)}")
    # Options that only one step has. A lock can be named since TallyLock 0.3.7.
    digest, both, shipped = "9e72e5c3" * 8, "Give both steps the same options.", action.requirements_file
    action.requirements_file = lambda _: ("0.3.7", "")
    theirs = "The check ran with {}, and this comment step did not.".format
    mine = "This comment step has {}, and the check did not.".format
    gates, accept, one, two = two, "on-lock-change: accept", "max-failed-runs: 1", "max-failed-runs: 2"
    for check, comment, said in (
            ("", "", ""), ("on-lock-change: block", "", ""), ("min-detectable: 0.10", "min-detectable: 0.1", ""),
            ("require-timestamp: 'false'", "", ""), ("max-failed-runs: ${{ vars.X }}", "", ""),
            (f"{accept}:{digest}", "", f"{theirs(f'`{accept}:9e72e5c3...`')} Add the line there too."),
            (f"{two}\n{accept}", "", f"{theirs(f'`{accept}` and `{two}`')} Add these lines there too."),
            ("", one, f"{mine(f'`{one}`')} {both}"), (two, one, f"{theirs(f'`{two}`')} {mine(f'`{one}`')} {both}"),
            # Not a value that the check takes, or not one of a plain form.
            ("allow-unknown: cost,\n  interventions", "", ""),
            ("on-lock-change: yes [x](//evil.example)", "", ""), (f"{accept}:9e72e5c3", "", ""),
            ("min-detectable: 7", "", ""), ("baseline: file:[x](//evil.example)", "", ""),
            ("baseline: file:/x", "", f"{theirs('`baseline: file:/x`')} {mine('`baseline: branch`')} {both}")):
        text, added = STEPS, [("".join(f"          {line}\n" for line in has.splitlines()), behind) for has, behind in (
            (check, CHECK_WITH), (comment, COMMENT_WITH))]
        if "baseline" in check:
            text = text.replace("          baseline: branch\n  comment:", "  comment:")
        for more, behind in added:
            text = text.replace(behind, more + behind)
        found = action.other_options(told(text, **dict(line.split(": ", 1) for line in comment.splitlines())))
        report.check(f"the check has {check!r} and the comment has {comment!r}: {said or 'nothing is said'}",
                     found == said, found)
    action.requirements_file = shipped
    # The sentence of the gate that asks for a line, with the place.
    advice, fence = "If the change of the lock is meant, accept this lock and no other. For that,", (
        f"```yaml\non-lock-change: accept:{digest}\n```")
    add, change = "add this line", "change the line with `on-lock-change` to this one"
    instead = f"put this line, in place of an old one, under `with:` {here}"
    both = f"change the line with `on-lock-change` {here} to this one"

    def having(text, check="", comment=""):
        for line, behind in ((check, CHECK_WITH), (comment, COMMENT_WITH)):
            text = text.replace(behind, f"          {line}\n{behind}" if line else behind)
        return text
    block, one_lock_only = "on-lock-change: block", {"on-lock-change": "accept"}
    for case, text, given, said, start in (
            ("a file that is read", STEPS, {}, add, f"add this line under `with:` {here}"),
            ("a file that is not", "", {}, add, f"add this line under `with:` {unknown}"),
            ("a file that is not, and this step has a value", "", one_lock_only, change,
             f"put this line, in place of an old one, under `with:` {unknown}"),
            ("a line that is there already", having(STEPS, accept, accept), one_lock_only, change, both),
            ("the default is written out in both", having(STEPS, block, block), {}, add, both),
            ("a line that only the check has", having(STEPS, accept), {}, add, instead),
            ("a line that only the comment has", having(STEPS, "", accept), one_lock_only, change, instead),
            ("two gates, and the lines are there", having(gates, accept, accept), one_lock_only, change,
             both.replace("in the jobs", "of the gate `release` in the jobs"))):
        rest = f"\n\n{fence}\n\nMore. {said}: `{said.replace('`', '')}:`\n"
        found = action.with_place(f"{advice} {said}:{rest}", told(text, **given))
        report.check(f"where a line goes: {case}", found == f"{advice} {start}:{rest}", found)
    for key, value in usual.items():
        os.environ.pop(key, None)
        if value is not None:
            os.environ[key] = value


def one_lock(report, action):
    """on-lock-change: accept:DIGEST, which takes the whole digest and TallyLock 0.3.7 or later."""
    digest, real, seen = "9E72e5c3" * 8, action.requirements_file, []
    for version in ("0.3.7", "0.3.8rc1", "0.4.0", "0.3.6"):
        action.requirements_file = lambda _, version=version: (version, "")
        for value in ("block", "accept", f"accept:{digest}", "accept:none", "accept:9e72e5c3", f"accept:{digest}0",
                      "accept:", f"accept: {digest}", "Accept"):
            try:
                found = action.parse_policy({**action.POLICY_INPUTS, "on-lock-change": value, "tallylock-version": ""})
                seen.append((version, value, found["on_lock_change"]))
            except action.Stop as stop:
                seen.append((version, value, (stop.code, stop.message[:60])))
    action.requirements_file = real
    short = (2, "Input on-lock-change: accept: needs the whole digest of the lock"[:60])
    older = (2, "Input on-lock-change: accept:DIGEST needs TallyLock 0.3.7 or "[:60])
    wrong = (2, "Input on-lock-change must be one of: block, accept."[:60])
    wanted = [(version, value, older if version == "0.3.6" and str(found).startswith("accept:") else found)
              for version in ("0.3.7", "0.3.8rc1", "0.4.0", "0.3.6") for value, found in (
                  ("block", "block"), ("accept", "accept"), (f"accept:{digest}", f"accept:{digest.lower()}"),
                  ("accept:none", "accept:none"), ("accept:9e72e5c3", short), (f"accept:{digest}0", short),
                  ("accept:", short), (f"accept: {digest}", short), ("Accept", wrong))]
    report.check("on-lock-change takes the whole digest of one lock, or none, since TallyLock 0.3.7", seen == wanted,
                 str([pair for pair in zip(seen, wanted) if pair[0] != pair[1]]))


# What tallylock gate writes since 0.3.7 when the eval gave no results, and in the first comment of a repository.
NOTHING = """### TallyLock: no results from any of the 5 runs, so the check fails

In 5 of 5 runs, the results file `.latest_run_full.json` was missing, was older than the run, or could not be read.

Next: open the log of this check. It says for each run what was wrong. Repair it and push again, or run the workflow \
again if it was an outage.

<details><summary>More: the commits and the receipt</summary>

The candidate: plan e647459e at commit c0c0c0c0.

</details>
"""
FIRST = """### TallyLock: nothing to compare with yet, so the check passes

Your 16 cases ran 5 times: 98.8% passed.

When this workflow runs on `main`, that run records the baseline for the pull requests after it.

<details><summary>More: the commits and the receipt</summary>

The candidate: plan 3602af60 at commit c0c0c0c0.

</details>
"""


LOCKED = """### TallyLock: not compared, so the check fails

- Fails the check: The lock changed since the baseline \\(1 case is gone\\), so nothing was compared. That can hide a \
drop, so a person has to decide.

Case that is gone since the baseline (1):

- `accept`

{}

```yaml
on-lock-change: accept:92c05f36da08062d92f0cf7d43958041d24dd5c37dacbc2224b2fd371cbc0e85
```

The line can stay in the file: it accepts this lock only, also later. Or let somebody who may bypass the check merge \
it. The next run of the base branch then records the new baseline.

To let 2 failed runs pass, add this line:

```yaml
max-failed-runs: 2
```
"""


def no_results(report, action, state, data):
    """The comment for an eval that gave no results, for the first check of a repository, and for a base branch that was
    worse than the last release already."""
    keys = ("GITHUB_SERVER_URL", "GITHUB_REPOSITORY", "GITHUB_ACTOR", "GITHUB_EVENT_NAME")
    usual = {key: os.environ.get(key) for key in keys}
    os.environ.update({"GITHUB_SERVER_URL": "https://github.invalid", "GITHUB_REPOSITORY": "owner/demo",
                       "GITHUB_ACTOR": "somebody", "GITHUB_EVENT_NAME": "pull_request"})
    run = "https://github.invalid/owner/demo/actions/runs/500"
    main = {"kind": "branch", "branch": "main", "run": 110, "attempt": 1, "event": "push", "commit": "c" * 40,
            "state": "worse", "behind": 2}
    empty = {"commit": "d" * 40, "run": 120, "attempt": 1, "behind": 0, "empty": "no_results", "completed": 0,
             "runs": 5}
    missing = {"kind": "branch_missing", "branch": "main", "reason": None}
    dead = {**missing, "reason": "branch_without_results", "without_results": empty}
    raw = {**action.POLICY_INPUTS, "baseline": "branch", "tallylock-version": ""}
    looks = {"changed": ["the lock"], "test": [["evals/b.py", True]], "named": [["p.txt", True]], "steps": []}

    def shown(text, result="failure", **more):
        state.path("comment.md").write_text(text)
        inputs = {**data["inputs"], "raw": {**raw, **more.pop("raw", {})}, "check_result": result, "version": "0.3.7"}
        pull = {"head": "a" * 40, "base_ref": "refs/heads/main", "fork": more.pop("fork", False)}
        found = action.answer_text(state, {**data, "baseline": main, **looks, "inputs": inputs, "pull": pull, **more})
        return found[0], found[2].replace(MAIN_END, "END").split("\n\n"), found[3]
    changes = "This pull request changes the lock. Look at that change first: it decides what this check can say."
    reason = NOTHING.split("\n\n")[1]
    step = (f"Next: open [the log of this check]({run}/attempts/1). It says for each run what was wrong. Repair it and "
            "push again, or run the workflow again if it was an outage.")
    red = ["### TallyLock: no results from any of the 5 runs, so this check is red", reason, step, changes]
    noted = {"notes": ["no_results", "bad_exit"]}
    found = shown(NOTHING, **noted)
    report.check("no results: the reason, the way to the log, and only then what the pull request changes",
                 found[1][:5] == [*red, "<details><summary>More: the commits and the receipt</summary>"]
                 and found[1][-1] == "END\n" and "too many" not in str(found) and action.NOTES["no_results"] not in
                 "\n\n".join(found[1]) and found[2], str(found))
    found = shown(NOTHING, log=f"{run}/job/9")[1]
    report.check("with the page of the job that failed, the link goes there", found[2]
                 == step.replace(f"{run}/attempts/1", f"{run}/job/9"), found[2])
    forks = "https://github.com/TriplePassLabs/tallylock-action/blob/v2/docs/FORKS.md"
    ours = (f"Next: open [the log of this check]({run}/attempts/1). {{}} If your eval needs a key, that can be the "
            f"reason: see [Forks]({forks}).")
    from_fork = ("This pull request comes from a fork, and GitHub gives such a run no secrets unless the repository "
                 "allows it.")
    from_bot = "Dependabot started this run, and GitHub gives such a run only the secrets that are set for Dependabot."
    for case, fork, actor, event, words in (
            ("a fork", True, "somebody", "pull_request", from_fork), ("a fork of Dependabot", True, "dependabot[bot]",
                                                                      "pull_request", from_fork),
            ("a run that Dependabot started", False, "dependabot[bot]", "pull_request", from_bot),
            ("a push of a person to a branch of Dependabot", False, "somebody", "pull_request", None),
            ("a name that only looks like it", False, "dependabot", "pull_request", None),
            ("a push to main", False, "dependabot[bot]", "push", None)):
        os.environ.update({"GITHUB_ACTOR": actor, "GITHUB_EVENT_NAME": event})
        found = shown(NOTHING, fork=fork)[1]
        report.check(f"no results in {case}: {'the likely reason' if words else 'the usual step'}", found[2]
                     == (ours.format(words) if words else step) and found[3] == changes, found[2])
        said = action.with_log(NOTHING, {"pull": {"fork": fork}})
        report.check(f"and in the job summary, without a link to the log: {case}", (words or "It says for each") in said
                     and "[the log" not in said and said.count("Next: ") == 1, said)
    os.environ.update({"GITHUB_ACTOR": "somebody", "GITHUB_EVENT_NAME": "pull_request"})
    # A base branch without results beside a pull request without results: its own eval first.
    found = shown(NOTHING, baseline=dead, blocks=["branch_without_results"])[1]
    report.check("no results on both sides: this pull request's eval first, then the reason from the base branch",
                 found[:5] == [*red[:3], f"- Fails the check: {action.SENTENCES['branch_without_results']}", changes]
                 and found[-3].startswith("No run gave results in [the check of `main` at dddddddd]("), str(found))
    for word in ("every case ended in an error in all 5 runs", "no results from any of the 5 candidate runs",
                 "every case ended in an error in the one run that finished",
                 "no case passed or failed in either of the 2 runs", "most results are errors (48 of 80)",
                 "most results are missing (75 of 80)", "most results are errors or missing (50 of 80)",
                 "half of the results are errors (40 of 80)", "half of the results are errors or missing (40 of 80)",
                 "only 2 of the 5 runs gave results", "no results from the only run", "no run was recorded",
                 "no results from any of the 5 runs before", "only 1 of the 5 runs in the baseline gave results"):
        own = " before" not in word and "in the baseline" not in word
        text = NOTHING.replace("no results from any of the 5 runs", word)
        found, both = shown(text)[1], shown(text, baseline=dead, blocks=["branch_without_results"])[1]
        report.check(f"{word!r}: the first line stands alone, and it is first when it is this pull request's own",
                     found[0] == f"### TallyLock: {word}, so this check is red" and (both[0] == found[0]) is own
                     and action.shown_safely(text, "release"), f"{found[0]}\n{both[0]}")
        heading = action.HEADING.match(f"## TallyLock release check: blocked, {word}.")
        line = heading and action.headline("T", heading.group(2), {**looks, "baseline": main}, False)
        report.check(f"and so is the summary's: {word!r}", line == ("T", ""), str(line))
    # The first check of a repository.
    green = ["### TallyLock: nothing to compare with yet, so this check is green", *FIRST.split("\n\n")[1:3], changes]
    found = shown(FIRST, "success", verdict="pass", baseline=missing, notes=["branch_first"])[1]
    report.check("the first check: green without a further clause, the numbers, what comes next, then what changes",
                 found[:5] == [*green, "<details><summary>More: the commits and the receipt</summary>"]
                 and action.NOTES["branch_first"] not in "\n\n".join(found), str(found))
    found = shown(FIRST, baseline=dead, blocks=["branch_without_results"])[1]
    report.check("a base branch whose eval died: that is the answer, and the numbers of this pull request stay",
                 found[0] == "### TallyLock: `main` has no usable results, so this check is red"
                 and found[1].startswith("No run gave results in [the check of `main`") and found[2].startswith(
                     "Next: open [that check](") and found[3:5] == [green[1], changes] and green[2] not in found,
                 str(found))
    found = shown(FIRST, "success", verdict="pass", baseline=dead, notes=["branch_not_found"], raw={
        "on-no-baseline": "pass"})[1]
    report.check("with on-no-baseline: pass it is green, but it does not call that a first check", found[0].startswith(
        "### TallyLock: not compared, but this check is green") and green[2] not in found and green[1] in found
        and action.NOTES["branch_not_found"] in found, str(found))
    # The base branch was worse than the last release already.
    for word, link, tag, end in (
            ("better", "so", "v1.0.1", "but still worse than release `v1.0.1`, as `main` already was"),
            ("no clear change", "so", None, "but still worse than the older release, as `main` already was"),
            ("no clear change overall, but 2 cases broke", "and", "v`1",
             "and still worse than release ``v`1``, as `main` already was"),
            ("the baseline runs disagree with each other", "but", "v1.0.1",
             "and still worse than release `v1.0.1`, as `main` already was")):
        theirs = end.replace("main", "other").replace("v1.0.1", "v9")
        text = GATE_TEXT.replace("{}", f"{word}, {link} the check passes, {theirs}")
        ours = f"### TallyLock: {word}, {link} this check is green, {end}"
        plain = {"verdict": "pass", "anchor": {"tag": tag, "commit": "e" * 40}, "changed": [], "test": [], "baseline": {
            **main, "since": [["d" * 40, "e" * 40, ["a"], True]]}}
        found = [shown(text, result, **{**plain, "changed": changed})[1][0] for result, changed in (
            ("success", []), ("success", ["the lock"]), ("failure", []))]
        old = "it was compared with an older run of `main`"
        report.check(f"{word}, but main was worse than the release already: that ends the first line", found == [
            f"{ours}, and {old}", f"{ours}, and this pull request changes the check itself, and {old}",
            f"### TallyLock: {word}, {'and' if link == 'and' else 'but'} this check is red, and {old}"],
                     str(found))
        report.check("and such a line is safe to show", action.shown_safely(text, "release"), text)
    # A piece of a file or a command in the gate's text.
    head = "### TallyLock: worse, so the check fails\n\n"
    for text, safe in (("```yaml\non-lock-change: accept:" + "9" * 64 + "\n```\n", True),
                       ("```sh\ntallylock lock new --replace --name 'support cases' --out 'lock.json'\n```\n", True),
                       ("````sh\nx\n````\n", True), ("```sh\nx\n````\n", False), ("```js\nx\n```\n", False),
                       ("```sh\nx `y`\n```\n", False), ("```sh\n@org/team\n```\n", True), ("```sh\n<b>\n```\n", False),
                       ("```sh\nx\n```\n@org/team\n", False), ("```sh\n$(x)\n```\n", False), ("```sh\n```\n", False)):
        report.check(f"a line to copy is {'shown' if safe else 'not shown'}: {text!r}", action.shown_safely(
            f"{head}{text}", "release") is safe, text)
    for key, value in usual.items():
        os.environ.pop(key, None)
        if value is not None:
            os.environ[key] = value


def names_hold(report, action, state, data):
    """A name that holds a sentence of the gate. The action changes the gate's own words only, and every name stays as
    it is, in its code span: in the comment, in the job summary, and in the list of earlier checks."""
    at = {"kind": "branch", "branch": "main", "run": 110, "attempt": 1, "event": "push", "commit": "c" * 40,
          "state": "fine"}
    plain = {**action.POLICY_INPUTS, "baseline": "branch"}
    inputs = {**data["inputs"], "raw": plain, "check_result": "failure"}
    data = {**data, "baseline": at, "blocks": ["baseline_old_lock"], "changed": ["the test set"], "pull": {
        "head": "a" * 40, "base_ref": "refs/heads/main", "number": 7}, "inputs": inputs}
    again, since, lock, file, _ = CHANGED
    page, gate = WORK/"pieces"/"held.md", WORK/"pieces"/"held.json"
    usual = {key: os.environ.get(key) for key in ("GITHUB_SERVER_URL", "GITHUB_REPOSITORY", "GITHUB_STEP_SUMMARY")}
    os.environ.update({"GITHUB_SERVER_URL": "https://github.invalid", "GITHUB_REPOSITORY": "owner/demo",
                       "GITHUB_STEP_SUMMARY": str(page)})
    gate.write_text(json.dumps({"format": action.GATE_FORMATS[0], "verdict": "pass", "reasons": []}))
    names = [*HOSTILE[-5:], f"`{again}` [Fix](https://evil.example/) ``{since}``",
             f"{again} \\`{again}\\` @everyone `", f"```yaml{again}"]
    for name in names:
        code = action.safe_code(name, 1000)
        places = [f"- {code}", f"- {code}: 5 of 5 runs before, 4 of 5 now",
                  f"Warning: The thresholds of the DeepEval metrics are not the same on both sides: {code} 1 before, "
                  "0.5 now (16 cases).", f"In 5 of 5 runs, the results file {code} was missing.",
                  f"The receipt recorded by this repository's own run on {code} at cccccccc, {code}."]
        body = "\n\n".join([*places, file, lock, f"{since} It is old. {again}"])
        state.path("comment.md").write_text(GATE_TEXT.replace("- `a`\n", f"{body}\n").replace(
            "{}", "worse, so the check fails").replace("5 runs before and 5 now.", f"- {code}\n\nOld. {again}"))
        action.name_bases(state.path("comment.md"), [[110, 1, "pass", "older"]], "refs/heads/main")
        found = action.answer_text(state, data)
        rest = outside(found[2])
        report.check(f"a name with a sentence that the action changes stays whole in the comment: {name[:60]!r}",
                     found[3] and found[2].count(code) == len(places) + 2 and "evil" not in rest and "@" not in rest
                     and rest.count("records a newer baseline.") == 2 and again not in rest
                     and "](https://github.invalid/owner/demo/compare/" in found[2]
                     and "not the same on both sides. More." not in rest and "compared. More." not in rest,
                     f"{found[3]} {found[2].count(code)}\n{rest}\n=====\n{found[2]}")
        page.unlink(missing_ok=True)
        state.save({"gate_report": str(gate), "inputs": {"name": "release", "baseline": "branch", "lock": "l.json"},
                    "baseline": at, "notes": ["pr_not_stored"]})
        state.path("summary.md").write_text("## TallyLock release check: passed, better.\n\n"
                                            f"- {code}\n\n{again}\n\nSet {code}.\n\n```text\n{name}\n```\n")
        action.check_summary(state)
        text = page.read_text()
        rest = outside(text.replace(f"```text\n{name}\n```\n", ""))
        report.check(f"and in the job summary: {name[:60]!r}", text.count(code) == 2 and f"\n{name}\n" in text
                     and "evil" not in rest and "@" not in rest and rest.count("records a newer baseline.") == 1
                     and again not in rest, f"{rest}\n=====\n{text}")
    # A text that is no Markdown of the gate is left alone, and the comment does not show it.
    for case, text in (("a code span that nobody closes", f"`open {again}\n"),
                       ("a mark of the action", f"\0000\0 {again}\n")):
        report.check(f"nothing is changed in a text with {case}", action.with_renewal(text, data) == text, text)
    for key, value in usual.items():
        os.environ.pop(key)
        if value is not None:
            os.environ[key] = value


def test_words(report, action):
    """Which files the test is made of, as far as the words of a command tell."""
    there = {"run.py", "run.sh", "bin/eval", "setup.js", "js/eval.mjs", "js/lib.js", "pack/__main__.py", "src/app.py",
             "evals/run.py", "evals/run/__main__.py", "evals/go.sh", "evals/task.py", "evals/test_a.py",
             "evals/a@b.py", "evals/helper.py", "evals/cases.csv", "other/x.yaml", "main.go", "a/promptfooconfig.ts",
             "promptfooconfig.yaml", "evals/promptfooconfig.yml", "test/test_unit.py", "eval/x.py", "run/test_y.py"}
    run, config, unit = ["evals/run.py"], ["promptfooconfig.yaml"], ["evals/test_a.py"]
    tasks = [path for path in there if path.startswith("evals/") and path.endswith(".py")]
    for command, files, folders in (
            (["python", "evals/run.py", "--data", "src/app.py"], run, []), ([], [], []), (None, [], []),
            (["/usr/bin/python3.12", "-u", "-X", "utf8", "./evals/run.py", "run.py"], run, []),
            (["python", "-m", "evals.run"], run, []), (["python", "-m", "pack"], ["pack/__main__.py"], []),
            (["python", "-c", "print(1)"], [], []), (["uv", "run", "--isolated", "evals/run.py"], run, []),
            (["uv", "run", "--with", "x", "python", "bin/eval"], ["bin/eval"], []),
            (["bash", "bin/eval"], ["bin/eval"], []),
            (["node", "-r", "./setup.js", "--import=./js/lib.js", "js/eval.mjs"], ["js/eval.mjs"], []),
            (["npx", "tsx", "js/eval.mjs"], ["js/eval.mjs"], []), (["go", "run", "main.go"], ["main.go"], []),
            (["./run.sh", "evals/run.py"], ["run.sh"], []), (["bin/eval"], ["bin/eval"], []),
            (["env", "bin/eval"], [], []),
            (["docker", "run", "--rm", "image", "python", "evals/run.py"], run, []),
            (["tool", "--grader", "evals/helper.py"], [], []),
            (["tool", "--config", "other/x.yaml"], ["other/x.yaml"], []),
            (["tool", "eval", "--config=other/x.yaml"], ["other/x.yaml"], []), (["npm", "run", "eval"], [], []),
            (["python", "evals/run.py", "--config", "other/x.yaml"], run, []), (["python", "gone.py"], [], []),
            (["sh", "-c", "cd evals && python 'run.py' >out.txt; bash ../run.sh"], [*run, "run.sh"], []),
            (["bash", "-lc", "set -e\nA=1 python3 evals/run.py\nnode js/eval.mjs | tee log"],
             [*run, "js/eval.mjs"], []),
            (["bash", "-c"], [], []), (["bash", "-c", "cd"], [], []), (["bash", "run.sh", "-c", "x"], ["run.sh"], []),
            (["bash", "-o", "pipefail", "-c", 'cd "$GITHUB_WORKSPACE" && python run.py'], ["run.py"], []),
            (["sh", "-c", "cd js && ls; cd /w/repo; python evals/run.py; cd evals; cd ..; node js/eval.mjs"],
             [*run, "js/eval.mjs"], []),
            (["tar", "-c", "cd evals && python run.py"], [], []), (["pytest"], [], []), (["pytest", "."], [], []),
            (["python", "-m", "pytest", "-q", "evals/"], unit, ["evals/"]), (["pytest", "$TESTS", "gone"], [], []),
            (["pytest", "evals/test_a.py::test_one", "-k", "src", "js"], unit, ["js/"]),
            (["sh", "-c", "cd evals && py.test"], unit, ["evals/"]),
            (["deepeval", "test", "run", "evals/test_a.py", "-n", "4"], unit, []),
            (["uv", "run", "deepeval", "test", "run", "evals"], unit, ["evals/"]),
            (["inspect", "eval", "evals/task.py@mine"], ["evals/task.py"], []),
            (["python", "-m", "inspect_ai", "eval", "evals"], tasks, ["evals/"]),
            (["inspect", "eval", "evals/a@b.py"], ["evals/a@b.py"], []),
            (["inspect", "eval", "evals"], tasks, ["evals/"]),
            (["promptfoo", "eval"], config, []), (["npx", "promptfoo@0.120.0", "eval", "--no-cache"], config, []),
            (["sh", "-c", "cd evals && promptfoo eval"], ["evals/promptfooconfig.yml"], []),
            (["promptfoo", "eval", "-c", "evals/promptfooconfig.yml"], ["evals/promptfooconfig.yml"], []),
            (["promptfoo", "eval", "--config=a/promptfooconfig.ts"], ["a/promptfooconfig.ts"], [])):
        found = action.test_files(command, there)
        report.check(f"the test of the command {command}", [sorted(found[0]), [*found[1]]] == [sorted(files), folders],
                     str(found))
    beside = ["evals/run.py", "evals/helper.py", "evals/cases.csv", "evals/new.png"]
    deep, texts = ["evals/deep/a.py"], ["evals/prompt.txt", "evals/README.MD", "evals/.gitignore", "evals/deep/b.md"]
    paths = [*beside, *deep, *texts, "run.py", "helper.py", "evals.py", "js/eval.mjs", "js/lib.js", "src/agent.py"]
    for folder in ("src", "src/Evaluation", "e2etests", "bench/a", "src/retrieval", "latest", "retrieval/evals"):
        paths += [f"{folder}/x.py", f"{folder}/y.py", f"{folder}/z/x.py"]
    # Code with its tests beside it, and with the data of the tests in a folder of its own.
    units = ["src/z/test_b.py", "src/z/k/b_test.py", "src/z/conftest.py", "src/z/tests/data/c.json"]
    paths += [*units, "src/z/test_b.json", "src/z/my_test_b.py", "src/z/n.ipynb", "src/z/tests/c.md"]
    for command, wanted in (
            (["python", "evals/run.py"], beside), (["python", "run.py"], ["run.py"]), (["npm", "run", "eval"], []),
            (["pytest", "evals"], [*beside, *deep]), (["node", "js/eval.mjs"], ["js/eval.mjs"]), (None, []),
            *((["python", f"{folder}/x.py"], [f"{folder}/{name}.py" for name in names]) for folder, names in (
                ("src", "x"), ("src/Evaluation", "xy"), ("e2etests", "xy"), ("bench/a", "xy"), ("src/retrieval", "x"),
                ("latest", "x"), ("retrieval/evals", "xy"))), (["pytest", "src/z"], units),
            (["inspect", "eval", "src/z"], [*units, "src/z/x.py", "src/z/my_test_b.py", "src/z/n.ipynb"]),
            (["python", "evals/prompt.txt"], [*beside, "evals/prompt.txt"]),
            (["bash", "evals/deep/b.md"], [*deep, "evals/deep/b.md"])):
        found = action.test_parts(command, paths, {*there, *paths})
        report.check(f"changed files that can be a part of the test of {command}", sorted(found) == sorted(wanted),
                     str(found))


def changed_files(report, action):
    """Which changed files a comment names: those of check-files, and those that the command tells."""
    folder = ["evals/grader.py", "evals/deep/grader.py", "evals/prompts/judge-1.txt", "evals/run.py",
              "evals/run/__main__.py", "evals/new\nline.csv"]
    top = ["grader.py", "evals.py", "a[1].py", "with space.py", "new\nline.py"]
    paths = [*folder, *top, "src/run.py"]
    for pattern, wanted in (
            ("evals/grader.py", folder[:1]), ("./evals//grader.py", folder[:1]), ("evals", folder), ("evals/", folder),
            ("evals/**", folder), ("*.py", top), ("**/grader.py", [*folder[:2], "grader.py"]),
            ("evals/*/judge-?.txt", folder[2:3]), ("evals/*.txt", []), ("a[1].py", ["a[1].py"]),
            ("evals/**/run.py", ["evals/run.py"]), ("ev*s/*/grader.py", ["evals/deep/grader.py"]),
            ("evals/**.py", [name for name in folder if name.endswith(".py")]), ("Evals/grader.py", []),
            ("grader", [])):
        found = action.matching([pattern], paths)
        report.check(f"check-files: {pattern} names {len(wanted)} of the files", sorted(found) == sorted(wanted),
                     str(found))
    refused = []
    for value in ("- evals/a.py", "/evals/a.py", "!evals/a.py", "evals/../../a.py", "a\x00b", "a" * 1001, "a\n" * 101):
        try:
            refused.append(action.file_patterns({"check-files": value}))
        except action.Stop as stop:
            refused.append(stop.code)
    kept = [action.file_patterns({"check-files": value}) for value in (" evals/a.py \r\n\n  b/**\n", "")]
    report.check("a list of YAML, a path from the root, a negation and a way out are refused in check-files (exit 2)",
                 refused == [2] * 7 and kept == [["evals/a.py", "b/**"], []], f"{refused} {kept}")
    for command, wanted in (
            (["python", "evals/run.py"], ["evals/run.py"]),
            (["python", "./evals/run.py", "--data=evals.py"], ["evals.py", "evals/run.py"]),
            (["pytest", "-m", "evals", "src/run.py"], ["src/run.py"]),
            (["sh", "-c", "cd . && python 'evals/run.py' >out; python src/run.py"], ["evals/run.py", "src/run.py"]),
            (["python", "with space.py"], ["with space.py"]), (["pytest", "evals/"], []), (["python", "run.py"], []),
            (["python", "/evals/run.py"], []), (["-m"], []), ([], []), (None, [])):
        found = action.named_by(command, paths)
        report.check(f"the files that the command {command} names", sorted(found) == wanted, str(found))
    test_words(report, action)
    named = "which the check's command names"
    for files, said in (
            ([["a.py", True]], f"This pull request changes `a.py`, {named}: look at that change."),
            ([["a.py", True], ["b.py", True]], f"This pull request changes `a.py` and `b.py`, {named}: look at those "
                                               "changes."),
            ([[name, False] for name in "abcde"], "`a`, `b`, `c` and 2 more changed after the baseline, outside this "
                                                  "pull request: look at those changes."), ([], "")):
        found = action.named_changes({"named": files})
        report.check(f"{len(files)} changed files in words", found == said, found)

    # The same from commits: the baseline's, the one that a pull request starts from, and the tested merge.
    action.TOOLS["git"], repo = shutil.which("git"), WORK/"changes"
    repo.mkdir(parents=True, exist_ok=True)
    h.sh(["git", "init", "-q", "-b", "main"], cwd=repo)
    places = {"run": "evals/run.py", "judge": "judges/one.py", "prompt": "prompts/a.json", "lock": "evals/lock.json",
              "cases": "evals/cases.csv", "flow": ".github/workflows/x.yml", "other": "other.py", "note": "note.md"}

    def commit(message, **files):
        for name, content in files.items():
            (repo/places[name]).parent.mkdir(parents=True, exist_ok=True)
            (repo/places[name]).write_text(content)
        return h.commit(repo, message)
    first = commit("the baseline", **{name: "1" for name in places})
    base = commit("on main after it", run="2", judge="2", prompt="2", note="2")
    reverted = commit("a pull request that goes back", run="1", prompt="1", note="3")
    h.sh(["git", "checkout", "-q", "--detach", base], cwd=repo)
    restored = commit("a pull request that brings the whole baseline back", run="1", judge="1", prompt="1", note="1")
    h.sh(["git", "checkout", "-q", "--detach", base], cwd=repo)
    (repo/places["judge"]).unlink()
    (repo/places["run"]).unlink()
    deleted = commit("a pull request that takes the judge and the program away", note="4")
    h.sh(["git", "checkout", "-q", "--detach", base], cwd=repo)
    tested = commit("a pull request", run="3", lock="2", cases="2", flow="2", other="2")
    inp = {"baseline": "branch", "lock": "evals/lock.json", "dataset": "evals/cases.csv",
           "check_files": ["judges/on*", "gone.py"]}
    command = ["python", "evals/run.py", "--cases", "evals/cases.csv", "--prompt", "prompts/a.json"]
    names, lost = ["the lock", "the test set", "another file under .github"], ["gone.py"]

    def files(*items):
        """[path, whether the pull request changes it] of each: a name here, or a name after a minus for the other."""
        return [[places[item.lstrip("-")], item[0] != "-"] for item in items]
    for case, candidate, baseline, changed, test, named in (
            ("an older baseline", tested, first, names, ["run", "-judge"], ["-prompt"]),
            ("no baseline", tested, None, names, ["run"], []),
            ("a baseline whose commit is not here", tested, "f" * 40, names, ["run"], []),
            ("the baseline that it starts from", tested, base, names, ["run"], []),
            ("an older baseline, whose files it brings back", reverted, first, [], ["run", "-judge"], []),
            ("an older baseline, which it brings back whole", restored, first, [], ["run", "judge"], []),
            ("files of the test that it takes away", deleted, base, [], ["run", "judge"], [])):
        found = action.what_changed(inp, base, candidate, {"commit": baseline}, command, repo)
        report.check(f"what a pull request changes of its check, with {case}", found == {
            "changed": changed, "hub": [places["flow"]] * bool(changed), "other_hub": [], "test": files(*test),
            "named": files(*named), "lost": lost, "unseen": False},
            str(found))
    h.sh(["git", "checkout", "-q", "--detach", base], cwd=repo)
    newer = commit("on main: a new baseline file, lock and test set", lock="3", cases="3", flow="3", other="3")
    found = action.what_changed({**inp, "baseline": "file:other.py"}, newer, commit("on top of it", note="5"),
                                {"commit": base}, command, repo)
    report.check("a lock and a test set that somebody else changed after the baseline can have changed the test, and a "
                 "baseline file cannot", found == {
                     "changed": [], "hub": [], "other_hub": [], "test": files("-cases", "-lock"), "named": [],
                     "lost": lost, "unseen": False}, str(found))
    # A command that shows no file, and one that shows something: a file, a folder, or a file of its own words only.
    for words, patterns, unseen in (
            (["npm", "run", "eval"], [], True), (["pytest"], [], True), ([], [], True),
            (["python", "gone.py"], [], True), (["pytest", "$TESTS"], [], True), (None, [], True),
            (["npm", "run", "eval"], ["judges"], False), (["python", "evals/run.py"], [], False),
            (["pytest", "judges"], [], False), (["tool", "--prompt", "prompts/a.json"], [], False)):
        found = action.what_changed({**inp, "check_files": patterns}, base, tested, {}, words, repo)["unseen"]
        report.check(f"{words} and check-files {patterns}: a changed test {'can go unnoticed' if unseen else 'shows'}",
                     found is unseen, str(found))
    found = action.what_changed({**inp, "check_files": ["prompts", "evals", "**/x.yml", "evals/*.json"]}, base, tested,
                                {"commit": first}, command, repo)
    report.check("a file of check-files is named once, and one that has words of its own keeps them", found == {
        "changed": names, "hub": [places["flow"]], "other_hub": [], "test": files("run", "-prompt"),
        "named": [], "lost": [], "unseen": False}, str(found))
    # The comment job has to fetch the baseline's commit. Only a line that warns needs it, so nothing stops without it.
    real, asked, found = action.fetch_commits, [], []

    def refused(*args):
        asked.append(args)
        raise action.Stop(5, None, "Could not fetch.")
    try:
        for action.fetch_commits in (refused, lambda *args: asked.append(args)):
            found.append(action.what_changed(inp, base, tested, {"commit": first}, command, repo, "a token")["test"])
        action.what_changed(inp, base, tested, {"commit": base}, command, repo, "a token")
        action.what_changed(inp, base, tested, {"commit": first}, command, repo)
    finally:
        action.fetch_commits = real
    report.check("a comment job that cannot fetch the baseline's commit leaves out what changed after it", found == [
        files("run"), files("run", "-judge")] and asked == [
            (repo, [f"{first}:refs/tallylock/baseline"], "a token", "--depth=1", "--filter=blob:none")] * 2,
        f"{found} {asked}")
    # check-files in the check's step alone. Only the text of the workflow file can show that.
    here, folder = Path.cwd(), WORK/"flow"
    (folder/".github"/"workflows").mkdir(parents=True, exist_ok=True)
    flow = folder/".github"/"workflows"/"a.yml"
    files, comment = "      check-files: evals/grader.py\n", "  - uses: TriplePassLabs/tallylock-action/comment@v2\n"
    os.environ["GITHUB_WORKFLOW_REF"], found = "owner/demo/.github/workflows/a.yml@refs/heads/main", []
    try:
        os.chdir(folder)
        for text in (files + comment, files + comment + files, files, comment, f"#{files}{files}#{comment}",
                     f"{files}{comment}    with: *same\n", f'{files}{comment}      "check-files": evals/a.py\n', None):
            flow.write_text(text) if text else flow.unlink()
            found.append(action.comment_lacks_files({"check_files": ["evals/grader.py"]}))
        flow.write_text(files + comment)
        found.append(action.comment_lacks_files({"check_files": []}))
    finally:
        os.chdir(here)
        del os.environ["GITHUB_WORKFLOW_REF"]
    report.check("a workflow file that gives check-files to the check alone is noticed", found == [
        True, False, False, False, False, False, False, False, False], str(found))
    # How many runs a plan allows when nobody says it: a folder with a plan of this commit, or with one that cannot be
    # read, may have a later check that goes on with it.
    here, plan = Path.cwd(), WORK/"folder"/".tallylock"/"plans"/"one"/"manifest.json"
    plan.parent.mkdir(parents=True, exist_ok=True)
    found = []
    try:
        os.chdir(WORK/"folder")
        for head in (tested, first, None):
            plan.write_text(json.dumps({"metadata": {"tallylock_plan": {
                "head": head, "plan_number": 1, "diff_sha256": ""}}}) if head else "[")
            found.append(action.most_runs({"command": command, "repeat": 5, "baseline": "branch"}, tested))
    finally:
        os.chdir(here)
    report.check("a plan stays open when the folder has a plan of this commit, or one that cannot be read",
                 found == [100, 5, 100], str(found))
    path, found = WORK/"receipt.json", []
    for text in ('{"plan": "{\\"metadata\\": {\\"tallylock_plan\\": {\\"argv\\": [\\"a\\", 1, \\"b.py\\"]}}}"}',
                 '{"plan": "{\\"metadata\\": {\\"tallylock_plan\\": {}}}"}', '{"plan": "[]"}', "[", "[" * 100000):
        path.write_text(text)
        found.append(action.plan_command(path))
    report.check("the command of the runs comes from their receipt file, and a broken one names no command",
                 [*found, action.plan_command("")] == [["a", "b.py"], [], [], [], [], []], str(found))


def first_line_ends(report, action):
    """What follows the answer and the colour in a first line: what the pull request does to the check or to the test,
    and what the baseline is worth. In a job summary, "passed" and "blocked" stand before the answer."""
    itself, may = "this pull request changes the check itself", "this pull request may change the test itself"
    since, had, run = ("the test itself may have changed since", "`main` itself got worse earlier",
                       "it was compared with ")
    old, hand, unknown = (f"{run}an older run of `main`", f"{run}a run of `main` that was started by hand",
                          f"{run}a run of `main` whose own comparison gave no clear answer")
    lock, mine, theirs = ["the lock"], [["a.py", True]], [["b.py", False]]
    worse, late, first = {"state": "worse"}, {"behind": 1}, {"state": "unknown", "against": None}
    ends = {"green": ("T: {}, so this check is green", True), "passed": ("T: passed, {}", True),
            "red": ("T: {}, so this check is red", False), "blocked": ("T: blocked, {}", False)}

    def told(line, word, passed, more=(), changed=(), test=(), below=False):
        at = {"kind": "branch", "branch": "main", "commit": "a" * 40, "base": "b" * 40, "behind": 0, "run": 7,
              "attempt": 1, "event": "push", "state": "fine", "against": "b" * 40, **dict(more)}
        line = line.format(word)
        found, rest = action.headline(line, word, {"baseline": at, "changed": changed, "test": test}, passed)
        return rest if below else found.removeprefix(line) if found.startswith(line) else found
    for what, baseline, changed, test, good, bad in (
            ("nothing", {}, [], [], "", ""),
            ("the first baseline", {"state": "first", "against": None}, [], [], "", ""),
            ("the lock", {}, lock, [], f", but {itself}", f", and {itself}"),
            ("the lock and the test", {}, lock, mine + theirs, f", but {itself}", f", and {itself}"),
            ("the test", {}, [], mine, f", but {may}", ""),
            ("the test, by both", {}, [], theirs + mine, f", but {may}", ""),
            ("the test, by somebody else", {}, [], theirs, f", but {since} the baseline", ""),
            ("a worse baseline", worse, [], [], f", but {had}", f", and {had}"),
            ("one of unknown worth", {"state": "unknown"}, [], [], f", but {unknown}", f", and {unknown}"),
            ("one that stands alone", first, [], [], "", ""),
            ("one by hand", {"event": "workflow_dispatch"}, [], [], f", but {hand}", f", and {hand}"),
            ("a worse one by hand", {**worse, "attempt": 2}, [], [], f", but {had}, and {hand}",
             f", and {had}, and {hand}"),
            ("one by hand of unknown worth", {"state": "unknown", "attempt": 2}, [], [],
             f", but {hand} and whose own comparison gave no clear answer",
             f", and {hand} and whose own comparison gave no clear answer"),
            ("an older one", late, [], [], f", but {old}", f", and {old}"),
            ("an older one by hand", {**late, "attempt": 2}, [], [], f", but {old} that was started by hand",
             f", and {old} that was started by hand"),
            ("an older and worse one", {**worse, **late}, [], [], f", but {had}, and {old}", f", and {had}, and {old}"),
            ("the lock, a worse one", worse, lock, [], f", but {itself}, and {had}", f", and {itself}, and {had}"),
            ("the lock, an older one", late, lock, [], f", but {itself}, and {old}", f", and {itself}, and {old}"),
            ("the test, an older and worse one", {**worse, **late}, [], mine, f", but {may}, and {had}",
             f", and {had}, and {old}"),
            ("the test by somebody else, a worse one", worse, [], theirs, f", but {had}, and {since} then",
             f", and {had}"),
            ("the test by somebody else, an older one", late, [], theirs, f", but {old}, and {since} then",
             f", and {old}"),
            ("no branch baseline", {"kind": "release", "state": "worse", "behind": 2}, [], [], "", "")):
        for colour, (line, ok) in ends.items():
            wanted, word = (good, "better") if ok else (bad, "worse than the anchor")
            found = told(line, word, ok, baseline, changed, test)
            report.check(f"the first line, {colour}, with {what}: {wanted or 'nothing more'}", found == wanted, found)
    disagree = "the runs disagree with each other"
    for line, word, passed, baseline, changed, test, wanted in (
            # A line says "but" once: about the check, or before the cases that broke. Then it goes on with "and".
            ("T: {}, but this check is green", "not compared", True, {}, lock, [], f", and {itself}"),
            ("T: {}, but this check is green", disagree, True, {}, [], mine, f", and {may}"),
            ("T: {}, but this check is green", disagree, True, {}, [], theirs, f", and {since} the baseline"),
            ("T: {}, but this check is green", disagree, True, worse, [], [], f", and {had}"),
            ("T: {}, but this check is green", disagree, True, late, [], [], f", and {old}"),
            ("T: {}, and this check is green", "better overall, but 2 cases broke", True, {}, [], mine, f", and {may}"),
            ("T: {}, and this check is green", "better overall, but 2 cases broke", True, worse, [], [],
             f", and {had}"),
            ("T: {}, and this check is green", "better overall, but 2 cases broke", True, late, lock, [],
             f", and {itself}, and {old}"),
            ("T: passed, {}", "better overall, but 2 cases broke", True, {}, lock, [], f", and {itself}"),
            ("T: passed, {}", "not compared", True, {}, lock, [], f", but {itself}"),
            # Nothing was compared, so no numbers can hide an easier test, and what the baseline is worth does not
            # matter. That it is old has its own words further down.
            ("T: {}, but this check is green", "not compared", True, {}, [], mine + theirs, ""),
            ("T: {}, but this check is green", "no answer", True, {}, [], mine + theirs, ""),
            ("T: passed, {}", "not compared", True, {}, [], theirs, ""),
            ("T: {}, so this check is green", "recorded, not compared", True, worse, [], mine + theirs, ""),
            ("T: {}, so this check is red", "not compared", False, {**worse, "attempt": 2}, [], [], ""),
            ("T: {}, but this check is green", "not compared", True, {**first, **late}, [], [], ""),
            ("T: {}, and this check is red", "no answer", False, worse, [], [], ""),
            # Worse than something that had itself got worse is worse.
            *(("T: {}, so this check is red", "worse", False, state, [], [], "") for state in (
                worse, first, {"state": "unknown"})),
            ("T: {}, so this check is red", "worse", False, {**worse, "attempt": 2}, [], [], f", and {hand}")):
        found = told(line, word, passed, baseline, changed, test)
        report.check(f"{line.format(word)[3:]}, with {baseline}, {changed} and {test}: {wanted or 'nothing more'}",
                     found == wanted, found)
    # The first line has two limits at most. The others stand below it, in the same order.
    for what, more, changed, test, wanted in (
            ("two", {**worse, **late}, [], [], ""), ("three, with the lock", {**worse, **late}, lock, mine, f"{old}."),
            ("three, with somebody else's test", {**worse, **late}, [], theirs, f"{since} then."),
            ("three by hand", {**worse, "attempt": 2}, lock, [], f"{hand}.")):
        for colour, (line, ok) in ends.items():
            found = told(line, "better" if ok else "worse than the anchor", ok, more, changed, test, below=True)
            expected = wanted if ok or "then" not in wanted else ""
            report.check(f"below a first line, {colour}, with {what} limits: {expected or 'nothing'}", found
                         == expected[:1].upper() + expected[1:], found)
    named = told("T: {}, so this check is green", "better", True, {**worse, "branch": "x`[a](b)"})
    report.check("the name of the base branch stays in its code span",
                 named == ", but ``x`[a](b)`` itself got worse earlier", named)
    # Since when the base branch is worse, and what broke there.
    page = "https://github.com/owner/demo"
    with_, between = (f"`main` got worse with [aaaaaaaa]({page}/commit/{'a' * 40})",
                      f"`main` got worse between [bbbbbbbb and aaaaaaaa]({page}/compare/{'b' * 40}...{'a' * 40})")
    for what, more, wanted in (
            ("one commit, one case", {"direct": True, "broke": ["x"], "more": 0}, f"{with_}: `x` broke there."),
            ("some commits, three cases", {"broke": ["x", "y", "z"], "more": 0},
             f"{between}: `x`, `y` and `z` broke there."),
            ("many cases", {"broke": list("abcde"), "more": 3},
             f"{between}: `a`, `b`, `c`, `d`, `e` and 3 more cases broke there."),
            ("one case more", {"direct": True, "broke": list("abcdef"), "more": 0},
             f"{with_}: `a`, `b`, `c`, `d`, `e` and 1 more case broke there."),
            ("more than a report names", {"direct": True, "broke": list("abcdefg"), "more": 10},
             f"{with_}: `a`, `b`, `c`, `d`, `e` and 12 more cases broke there."),
            ("a name made to do harm", {"direct": True, "broke": ["`@x\n[a](b)"], "more": 0},
             f"{with_}: ``  `@x\\n[a](b) `` broke there.".replace("``  `", "`` `")),
            ("no names", {"direct": True}, f"{with_}."), ("another run of the same commit", {"against": "a" * 40}, ""),
            ("nothing to compare with", {"against": None}, ""), ("a good one", {"state": "fine", "broke": ["x"]}, ""),
            ("another test", {"direct": True, "test_changed": True}, f"{with_}, and its test changed there too."),
            ("the cost", {"direct": True, "only_cost": True},
             f"The cost per finished task on {with_.replace('got worse', 'rose')}."),
            ("the cost, some commits", {"only_cost": True},
             f"The cost per finished task on {between.replace('got worse', 'rose')}.")):
        found = action.got_worse({"kind": "branch", "branch": "main", "commit": "a" * 40, "against": "b" * 40, **worse,
                                  **more})
        report.check(f"the base branch got worse, {what}: {wanted or 'nothing'}", found == wanted, found)
    # What broke in an earlier run and still does not pass. The newest news comes first.
    own, still = {"direct": True, "broke": ["x"], "more": 0}, (
        f"`main` got worse with [cccccccc]({page}/commit/{'c' * 40}): ")
    for what, more, wanted in (
            ("one case", {"state": "fine", "since": [["c" * 40, "d" * 40, ["a"], True]]},
             f"{still}`a` broke there and still does not pass on `main`."),
            ("two cases, some commits", {"state": "unknown", "since": [["c" * 40, "d" * 40, ["a", "b"], False]]},
             f"`main` got worse between [dddddddd and cccccccc]({page}/compare/{'d' * 40}...{'c' * 40}): `a` and `b` "
             "broke there and still do not pass on `main`."),
            ("behind what broke now", {**own, "since": [["c" * 40, "d" * 40, ["a"], True]]},
             f"{with_}: `x` broke there. {still}`a` broke there and still does not pass on `main`."),
            ("five names in all", {**own, "since": [["c" * 40, "d" * 40, list("abcd"), True]]},
             f"{with_}: `x` broke there. {still}`a`, `b`, `c` and `d` broke there and still do not pass on `main`."),
            ("six", {**own, "since": [["c" * 40, "d" * 40, list("abcde"), True]]}, f"{with_}: `x` broke there."),
            ("eight, and nothing newer", {"state": "fine", "since": [["c" * 40, "d" * 40, list("abcdefgh"), True], [
                "c" * 40, "d" * 40, ["x"], True]]},
             f"{still}`a`, `b`, `c`, `d`, `e` and 3 more cases broke there and still do not pass on `main`."),
            ("fifty, and maybe more", {"state": "fine", "since_more": True, "since": [
                ["c" * 40, "d" * 40, ["a"] * 5 + ["b"] * 45, True]]},
             f"{still}`a`, `a`, `a`, `a`, `a` and at least 45 more cases broke there and still do not pass on `main`."),
            ("five, and maybe more", {"state": "fine", "since_more": True, "since": [
                ["c" * 40, "d" * 40, list("abcde"), True]]},
             f"{still}`a`, `b`, `c`, `d`, `e` and maybe more cases broke there and still do not pass on `main`."),
            ("one, and maybe more", {"state": "fine", "since_more": True, "since": [["c" * 40, "d" * 40, ["a"], True]]},
             f"{still}`a` and maybe more cases broke there and still do not pass on `main`."),
            ("two times", {"state": "fine", "since": [
                ["c" * 40, "d" * 40, [name], True] for name in ("a", "`b\n")]},
             f"{still}`a` broke there and still does not pass on `main`. {still}`` `b\\n `` broke there and still does "
             "not pass on `main`."),
            ("nothing", {"state": "fine", "since": []}, "")):
        given = {"kind": "branch", "branch": "main", "commit": "a" * 40, "against": "b" * 40, **worse, **more}
        found, line = action.got_worse(given), told("T: {}, so this check is green", "better", True, given)
        report.check(f"what broke earlier and still does not pass, {what}: {wanted or 'nothing'}", found == wanted and (
            line == (", but `main` itself got worse earlier" if wanted else "")), f"{found} {line}")


def pieces(report, venv):
    """The parts that a whole run reaches only after a hundred others."""
    action = load_action()
    os.environ.update({"GITHUB_REPOSITORY": "owner/demo", "GITHUB_SERVER_URL": "https://github.com",
                       "GITHUB_RUN_ID": "500", "GITHUB_RUN_ATTEMPT": "1"})
    commit, other = "a" * 40, "b" * 40
    body, limit = None, 0
    for number in range(1, 301):
        # Every tenth answer is a red one for this commit. All others passed, on another commit or this one.
        answer = (number, 1, commit if number % 5 == 0 else other, "blocked" if number % 10 == 0 else "pass", "worse"
                  if number % 10 == 0 else "better", action.base_word(f"refs/heads/{'<'*200}{number}"))
        text = f"### TallyLock: text {number}\n\n{'x' * (action.GATE_TEXT_LIMIT - 100)}\n"
        os.environ.update({"GITHUB_RUN_ID": str(number)})
        body = action.compose("release", text, answer, body, False)
        limit = max(limit, len(body.encode("utf-8")))
    os.environ.update({"GITHUB_RUN_ID": "500"})
    state = action.read_answers(body)
    dropped, answers = state["dropped"], state["answers"]
    red = [item for item in answers if item[3] == "blocked"]
    ok = (len(answers) == 100 and dropped == (200, 0) and answers[-1][0] == 300 and len(red) == 30 and limit < 60000
          and not state["edited"] and "this comment no longer holds: 200, and none was red." in body)
    report.check("300 answers: the comment stays under the limit and no red answer is dropped for a green one", ok,
                 f"{len(answers)} {dropped} {len(red)} {limit} {body[-900:]}")
    report.check("a long name of a base branch is cut, and still told from others", len({item[5] for item in answers})
                 == 100 and all(len(item[5]) == 64 for item in answers), str(answers[:2]))
    listed = action.earlier_checks(body, commit)
    ok = (len(listed) == sum(item[2] == commit for item in answers)
          and sum(item[2] == "blocked" for item in listed) == 30
          and "\nEarlier checks of this pull request: 99, and 29 were red.\n" in body
          and len(listed) <= 100 and [item[0] for item in listed] == sorted(item[0] for item in listed))
    report.check("the gate gets the earlier checks of this commit, oldest first, and the comment counts them all",
                 ok, f"{listed} {body[-900:]}")
    counts(report, action)
    os.environ.update({"GITHUB_RUN_ID": "300"})
    report.check("this run's own answer is no earlier check", 300 not in [item[0] for item in action.earlier_checks(
        body, commit)] and len(action.earlier_checks(body, commit)) == len(listed) - 1)
    # Attempts of this run that left nothing count as checks without an answer, as far as the gate's list has room.
    os.environ.update({"GITHUB_RUN_ID": "500", "GITHUB_RUN_ATTEMPT": "1000"})
    long = action.earlier_checks(body, commit)
    ok = (len(long) == 100 and long[:len(listed)] == listed and long[-1] == [500, 999, "no_answer", None]
          and action.earlier_checks(None, commit)[0] == [500, 900, "no_answer", None])
    report.check("the gate's list never holds more than 100 checks, and no recorded one is left out", ok, str(long))
    os.environ.update({"GITHUB_RUN_ATTEMPT": "1"})
    lines = body.splitlines()
    report.check("the hidden lines stay the first three", lines[0] == MARKER and all(
        line.startswith(f"<!-- tallylock-action {word}: ") and line.endswith(" -->")
        for line, word in zip(lines[1:3], ("answers", "bases"))) and lines[3].startswith(
            "### TallyLock: text 300"), str(lines[:4])[:900])
    other_bases(report, action, commit)
    both_versions(report, action, commit)
    longest_comment(report, action)
    page, site = "https://github.com/owner/demo/actions/runs/500/attempts/1", "https://triplepasslabs.com/tallylock/"
    head = "### TallyLock: worse, so the check fails\n\n"
    for text, safe in ((f"[Run]({page}) and [Receipt]({page}#artifacts)", True), ("`@a <b> https://x`", True),
                       ("- ``a ` @b``", True), ("5 \\< 6 and \\`", True), ("@org/team", False), ("a <b>", False),
                       ("https://x.example", False), ("[a](https://x.example)", False), ("[a](/x)", False),
                       ("www.x.example", False), ("`open @a", False), ("\\`@a\\`", False), ("&#64;a", False),
                       ("``a` @b", False), (f"[Run]({page}0)", False), (f"[the page]({site}verify/)", True),
                       (f"[the page]({site}verify/?x)", False), (f"[the site]({site})", False),
                       (f"{site}verify/", False)):
        report.check(f"the last check of the text says {'safe' if safe else 'unsafe'}: {text[:60]}",
                     action.shown_safely(head + text + "\n", "release") is safe)
    report.check("a text with another first line is unsafe", not action.shown_safely("hello\n", "release"))
    # The gate's one fold is the only HTML that may be there: as the gate writes it, and as the last part of its text.
    opens = "<details><summary>More: the runs, cases that moved, what this check can see, and the receipt</summary>"
    fold = f"{opens}\n\n5 runs before and 5 now.\n\n- `<b>@a`: 4 of 5 runs before, 2 of 5 now\n\n</details>\n"
    for case, text, safe in (
            ("as the gate writes it", fold, True), ("two of them", f"{fold}\n{fold}", False),
            ("one in another", fold.replace("5 runs", f"{opens}\n\nA.\n\n</details>\n\n5 runs"), False),
            ("never closed", fold.replace("</details>\n", ""), False), ("only its end", "</details>\n", False),
            ("open", fold.replace("<details>", "<details open>"), False),
            ("a name between the tags", fold.replace("the runs", "`@org/team`"), False),
            ("a number between the tags", fold.replace("the runs", "5 runs"), False),
            ("no word that starts it", fold.replace("More: ", ""), False),
            ("a second line between the tags", fold.replace("receipt<", "receipt\n@a<"), False),
            ("HTML in it", fold.replace("`<b>@a`", "<b>"), False),
            ("a mention in it", fold.replace("`<b>@a`", "@a"), False),
            ("no empty line after its first line", fold.replace("</summary>\n\n", "</summary>\n"), False),
            ("no empty line before its end", fold.replace("now\n\n<", "now\n<"), False),
            ("something behind it", f"{fold}\nMore.\n", False), ("in a list", f"- {fold}", False),
            ("something after its end", fold.replace("</details>", "</details> x"), False)):
        report.check(f"the last check of the text says {'safe' if safe else 'unsafe'}: a fold, {case}",
                     action.shown_safely(f"{head}Before.\n\n{text}", "release") is safe
                     and (text == fold) == (case == "as the gate writes it"), text)
    # Up to 0.3.4 it was a closed list of the cases that moved, in the middle of the text.
    opens = "<details><summary>Cases that moved (3 passed less often, 2 more often). One case alone can move by chance."
    fold = f"{opens}</summary>\n\nPassed less often:\n\n- `<b>@a`: 4 of 5 runs before, 2 of 5 now\n\n</details>\n\n"
    two = "1 passed more often; 12 needed a human more often, 2 less often"
    for case, text, safe in (
            ("as the gate writes it", fold, True),
            ("for both claims", fold.replace("Cases that moved (3 passed less often, 2 more often)",
                                             f"Other cases that moved ({two})"), True),
            ("two of them", fold + fold, False), ("one in another", fold.replace("Passed", f"{opens}</summary>\n\nP"),
                                                  False),
            ("never closed", fold.replace("</details>\n\n", ""), False), ("only its end", "</details>\n\n", False),
            ("its end first", f"</details>\n\n{fold.replace('</details>', '')}", False),
            ("open", fold.replace("<details>", "<details open>"), False),
            ("a name between the tags", fold.replace("Cases that", "Cases of @org/team that"), False),
            ("a case name between the tags", fold.replace("(3 passed", "(case-07 passed"), False),
            ("a second line between the tags", fold.replace("chance.<", "chance.\n@a<"), False),
            ("HTML in the list", fold.replace("`<b>@a`", "<b>"), False),
            ("no empty line after its first line", fold.replace("</summary>\n\n", "</summary>\n"), False),
            ("no empty line before its end", fold.replace("now\n\n", "now\n"), False),
            ("no empty line after its end", fold.replace("</details>\n\n", "</details>\n") + "More.\n", False),
            ("something after its end", fold.replace("</details>", "</details> x"), False),
            ("in a list", fold.replace("<details>", "- <details>"), False)):
        report.check(f"the last check of the text says {'safe' if safe else 'unsafe'}: a fold of 0.3.4, {case}",
                     action.shown_safely(f"{head}Before.\n\n{text}[Run]({page})\n", "release") is safe
                     and (text == fold) == (case == "as the gate writes it"), text)
    first_lines(report, action)
    # What the gate says of another lock ends in advice for a pull request that changes the lock. For one that does not,
    # only that end is left out. An anchor's line stays whole: its advice is right for every pull request.
    more, seen = "That can hide a drop, so a person has to decide.", []
    for said, cut in (("The lock changed since the baseline (1 case is gone), so nothing was compared.", True),
                      ("The candidate has a lock and the baseline has none, so nothing was compared.", True),
                      ("The baseline has a lock and the candidate has none, so nothing was compared.", True),
                      ("The lock changed since the anchor (1 case is gone), so nothing was compared with it.", False),
                      ("The candidate has a lock and the anchor has none, so nothing was compared with it.", False)):
        for lead in ("- Fails the check: ", "- Warning: ", "- Blocked: `lock_changed`. ",
                     "- Warning: `lock_changed`. ", "- Blocked: `another_code`. "):
            text = [f"{head}{lead}{said}{end}\n- Warning: {more}\n" for end in (f" {more}", "")]
            seen.append([said, lead, action.without_advice(text[0], ["baseline_old_lock"])
                         == text[cut and "another" not in lead],
                         action.without_advice(text[1], ["baseline_old_lock"]) == text[1],
                         action.without_advice(text[0], ["lock_changed"]) == text[0]])
    for case, says, accept in (("another lock", "", "this lock and no other"),
                               ("another lock than the accepted one", "The option on-lock-change accepts another lock "
                                "than this one. ", "this lock and no other"),
                               ("no lock", "", "that there is no lock any more")):
        found = action.without_advice(LOCKED.format(f"{says}If the change of the lock is meant, accept {accept}. For "
                                                    "that, add this line:"), ["baseline_old_lock"])
        report.check(f"the lines that accept a lock are left out too: {case}. Those of another option stay", found
                     == LOCKED.split(" That can hide")[0] + "\n\nCase that is gone since the baseline (1):\n\n- `accept"
                     "`\n\nTo let 2 " + LOCKED.split("To let 2 ")[1], found)
    report.check("the advice after another lock, a first one and one that is gone is left out where it does not help",
                 len(seen) == 25 and all(all(item[2:]) for item in seen), str([item for item in seen if not all(
                     item[2:])]))
    # The gate's warning about another test set file goes when the first line says that this pull request changes it.
    line, other = ("- Warning: The dataset file that the runs recorded is not the same on both sides. More.\n",
                   "- Warning: The setup differs.\n")
    many = "\nWarning: 5 of 5 candidate results are errors.\n\n"
    for case, text, left in (("right under it, not", f"\n{line[2:]}\nA.\n", "\n\nA.\n"),
                             ("under the errors, not", f"{many}{line[2:]}\nA.\n", f"{many}A.\n"),
                             ("alone", f"\nA.\n\n{line}\n[Run](x)\n", "\nA.\n\n[Run](x)\n"),
                             ("the first", f"\nA.\n\n{line}{other}\n[Run](x)\n", f"\nA.\n\n{other}\n[Run](x)\n"),
                             ("the last", f"\nA.\n\n{other}{line}\n[Run](x)\n", f"\nA.\n\n{other}\n[Run](x)\n"),
                             ("not there", f"\nA.\n\n{other}\n[Run](x)\n", f"\nA.\n\n{other}\n[Run](x)\n")):
        report.check(f"a comment says once that the pull request changes the test set: {case} in the list",
                     action.said_once(text, ["the lock", "the test set"]) == left
                     and action.said_once(text, ["the lock"]) == action.said_once(text, []) == text, text)
    # Should tallylock ever let such a text through, only the verdict line is posted.
    os.environ.update({"RUNNER_TEMP": str(WORK/"pieces"), "TL_NAME": "release"})
    state = action.State("comment")
    state.save({})
    state.path("comment.md").write_text(head + "Broken: @org/team <img src=x>\n")
    raw = {**action.POLICY_INPUTS, "baseline": "file:a`b @org\n.json"}
    data = {"inputs": {"name": "release", "raw": raw, "check_result": "failure", "baseline": "branch"},
            "base": "b" * 40, "verdict": "blocked",
            "pull": {"head": commit, "base_ref": "refs/heads/@org/`x`<b>"}, "baseline": {"kind": "none"}, "blocks": [],
            "changed": ["the lock"], "test": [["@org/`y`<b>.py", True], ["`z`", False]], "lost": ["<b>*"],
            "named": [["evals/@org <i>.py", True], ["`@z`", False]]}
    verdict, word, text, by_gate = action.answer_text(state, data)
    for event, attempt, words in (("push", 1, "run 110, started by a push."),
                                  ("schedule", 1, "run 110, started by the schedule."),
                                  ("workflow_dispatch", 1, "run 110, started by hand."),
                                  ("push", 2, "attempt 2 of run 110, started by hand.")):
        at = {"kind": "branch", "branch": "main", "run": 110, "attempt": attempt, "event": event, "commit": commit,
              "state": "fine"}
        shown = action.answer_text(state, {**data, "baseline": at})[2]
        report.check(f"the comment names the baseline's run: {words}", f"The baseline is from {words}" in shown, shown)
    own_states(report, action)
    base_walk(report, action)
    two_times(report, action)
    last_look(report, action)
    release_file(report, action)
    no_second(report, action)
    under_github(report, action)
    two_files(report, action)
    one_name(report, action)
    base_words(report, action, state, data)
    new = {"reasons": [{"code": code, "severity": "block"} for code in ("a_new_code", "anchor_a_new_code")]}
    said = [action.sentence(code) for code in action.block_codes({}, new)]
    report.check("a reason that this script does not know passes through under its own name", said == [
        f"This check stopped for the reason {code}." for code in ("a_new_code", "anchor_a_new_code")], str(said))
    said = {code: action.sentence(f"anchor_{code}") for code in action.SENTENCES if code != "anchor_wrong_commit"}
    start = "This check also compares with an older release. "
    report.check("a reason about an older release says so, and never speaks of the baseline or of an anchor", all(
        text.startswith(start) and not re.search("the baseline|anchor(?!-)", text) for text in said.values())
        and said["claim_worse"].startswith(f"{start}This commit did worse than the older release, ")
        and "release" not in action.sentence("claim_worse") and action.sentence("anchor_wrong_commit")
        == action.SENTENCES["anchor_wrong_commit"], str(said))
    source = Path(h.sh([venv/"bin"/"python", "-c", "import tallylock.gate as gate; print(gate.__file__)"])).read_text()
    codes = set(re.findall(r'^        "([a-z_]+)": ', source.split("sentences = {")[1].split("\n    }\n")[0], re.M))
    left = codes - set(action.SENTENCES)
    needs, usual = {}, os.environ.get("GITHUB_EVENT_NAME", "")
    for event, baseline in (("push", "release"), ("workflow_dispatch", "release:v1.0.0"), ("push", "file:a.json"),
                            ("push", "branch"), ("schedule", "branch"), ("pull_request", "branch"),
                            ("pull_request", "release"), ("merge_group", "none")):
        os.environ["GITHUB_EVENT_NAME"] = event
        needs[event, baseline] = [action.parse_policy({**action.POLICY_INPUTS, "baseline": baseline,
                                                       "require-timestamp": value})["require_timestamp"]
                                  for value in ("auto", "true", "false")]
    release = [key for key, value in needs.items() if value == [True, True, False]]
    report.check("auto needs a timestamp for a release only, and true and false always win", release == [
        ("push", "release"), ("workflow_dispatch", "release:v1.0.0"), ("push", "file:a.json")] and all(
        value == [False, True, False] for key, value in needs.items() if key not in release), str(needs))
    os.environ["GITHUB_EVENT_NAME"] = usual
    asks_services(report, action)
    report.check("only the reasons of the gate that never block have no sentence here", left == {
        "baseline_damaged_timestamp", "cases_added", "cases_broken", "cases_not_locked", "dataset_changed",
        "drop_within_tolerance", "errors", "metrics_changed", "metrics_unknown", "policy_changed", "runs_disagree",
        "same_plan", "setup_differs", "tolerance_narrowed", "tool_disagrees"}, str(sorted(left)))
    # N2 of review r3: a workflow file asks for branch baselines unless every value in it is another one for certain.
    for words, answer in (
            ("baseline: branch", True), ("baseline : branch", True), ('"baseline": branch', True), ("baseline:", True),
            ("'baseline': 'branch'", True), ("baseline: >-\n        branch", True), ("Baseline: branch", True),
            ("baseline: ${{ vars.BASE }}", True), ("baseline: *shared", True), ("baseline: release ${{ x }}", True),
            ("{name: a, baseline: branch}", True), ("baseline: release\n      baseline: ${{ x }}", True),
            ("uses: ./.github/workflows/check.yml", True), ("uses: org/repo/.github/workflows/a.yaml@v1", True),
            ("uses: ./tools/gate", True), ('"uses" : "./tools/gate"', True), ("? baseline\n      : branch", True),
            ("", False), ("baseline: release", False), ("baseline: 'release:v1.0.0' # the old one", False),
            ('baseline: "file:evals/base.json"', False), ("baseline: none", False), ("# baseline: branch", False),
            ("on-no-baseline: pass\n      baseline-prereleases: true", False),
            ("uses: owner/action@" + "a" * 40 + " # v2", False)):
        found = action.asks_for_branch(f"jobs:\n  check:\n    with:\n      {words}\n")
        report.check(f"main's workflow with {words!r} {'asks' if answer else 'does not ask'} for branch baselines",
                     found is answer)
    report.check("an unsafe text is replaced by the verdict line and a sentence", (verdict, word, by_gate)
                 == ("blocked", "worse", False) and text.startswith(
                     "### TallyLock: worse, so this check is red, and this pull request changes the check itself\n")
                 and not re.search("[@<`]", re.sub(r"</?(details|summary)>", "", outside(text)))
                 and text.count("<details>") == outside(text).count("<details>") == 1
                 and "not safe to show" in text, text)
    report.check("branch names, options and file names from the pull request stay inside code spans", all(
        part in text for part in ("the merge into ``@org/`x`<b>``.", "Tested on top of ``@org/`x`<b>`` at bbbbbbbb.",
                                  "``baseline: file:a`b @org\\n.json``", "changes ``@org/`y`<b>.py``, which",
                                  "No file matches `<b>*` of", "changes `evals/@org <i>.py`, which",
                                  "\n\n`` `z` `` changed after", "`` `@z` `` changed after")), text)
    verdict, word, text, _ = action.answer_text(state, {**data, "blocks": ["branch_baseline_not_found"], "changed": []})
    report.check("a reason the action adds changes the first line", text.startswith(
        "### TallyLock: not compared, so this check is red\n") and verdict == "blocked"
        and "\n\n- Fails the check: GitHub holds no baseline " in text, text)
    whole_comment(report, action, state, {**data, **{key: [] for key in ("changed", "test", "lost", "named")}})
    names_hold(report, action, state, {**data, **{key: [] for key in ("test", "lost", "named")}})
    no_baseline(report, action, state, {**data, **{key: [] for key in ("test", "lost", "named")}})
    no_results(report, action, state, {**data, "lost": []})
    workflow_file(report, action, data)
    one_lock(report, action)
    own_reasons(report, action, state)
    seen_in_runs(report, action)
    check_page(report, action)
    changed_files(report, action)
    no_numbers(report, action, action.State("check"))
    end_of_log(report, action, action.State("check"))
    stopped_checks(report, action, state)
    for size, kept in ((action.GATE_TEXT_LIMIT - len(head), True), (action.GATE_TEXT_LIMIT - len(head) + 1, False)):
        state.path("comment.md").write_text(head + "x" * size)
        verdict, word, text, by_gate = action.answer_text(state, data)
        report.check(f"a text of {len(head) + size} bytes is {'kept' if kept else 'left out'}", by_gate is kept
                     and ("xxx" in text) is kept and word == "worse" and ("too long" in text) is not kept, text[:300])
    # A second round that finds yet another answer gives up.
    state.save({**data, "posted": "again", "earlier": []})
    os.environ["TL_TOKEN"] = "none"
    action.post_once, action.check_log = lambda *_: ("again", [[1, 1, "blocked"]]), lambda _: ""
    state.path("comment.md").write_text(head + "fine\n")
    data["pull"].update(number=7, fork=False)
    state.save({**data, "posted": "again", "earlier": []})
    try:
        action.comment_post(state)
        stopped = None
    except action.Stop as stop:
        stopped = stop.code
    report.check("a job that never gets a quiet moment stops with exit 5", stopped == 5, str(stopped))
    # What the comment job knows of another check with this name stands in its summary too, a fork's included.
    said, given = "Two workflow files use the name `release` for a TallyLock check: `x.yml`. Give each a name of", []
    action.post_once = lambda *args: given.append(args[-1]) or ("moved", None)
    for fork, verdict, place in ((True, "blocked", -2), (False, "blocked", -2), (True, None, 1)):
        state.save({**data, "verdict": verdict, "earlier": [], "namesakes": [".github/workflows/x.yml"], "pull": {
            **data["pull"], "fork": fork}})
        action.comment_post(state)
        parts = state.path("answer.md").read_text().split("\n\n")
        report.check(f"the summary of a comment job {'for a fork ' * fork}names the other file, verdict {verdict}",
                     parts[place].startswith(said) and str(parts).count(said) == 1, str(parts))
    report.check("the comment gets it too", given == [[".github/workflows/x.yml"]], str(given))
    first_line_ends(report, action)

    # Every command has a time limit but the eval, and one that is stopped is a failure like any other.
    usual, action.OTHER_LIMIT = action.OTHER_LIMIT, 1
    slow = action.run([sys.executable, "-c", "import time; time.sleep(60)"])
    action.OTHER_LIMIT = usual
    report.check("a command that hangs is stopped", slow.returncode == 124 and slow.stdout == b"", repr(slow))
    os.environ["TL_TOKEN"] = "a secret"
    seen = action.run([sys.executable, "-c", "import os; print(sorted(key for key in os.environ if 'TOKEN' in key))"],
                      extra={"GH_TOKEN": "x"})
    report.check("a command does not get the token unless it is given", b"'GH_TOKEN'" in seen.stdout
                 and b"TL_TOKEN" not in seen.stdout, repr(seen))
    limits, real, path = {}, subprocess.run, WORK/"pieces"

    def noted(cmd, **more):
        limits[Path(cmd[0]).name] = more.get("timeout")
        return real([sys.executable, "-c", ""], **{key: value for key, value in more.items() if key != "cwd"})
    subprocess.run = noted
    action.TOOLS.update(git="/usr/bin/git", gh="/usr/bin/gh")
    try:
        action.gh(["api", "x"], "none", read=False)
        action.fetch_commits(path, ["a:b"], "none")
        action.run(["/opt/tallylock", "gate"])
    finally:
        subprocess.run = real
    report.check("gh, git and everything else have one", limits == {"gh": 120, "git": 300, "tallylock": 900},
                 str(limits))


def main():
    if WORK.exists():
        shutil.rmtree(WORK)
    WORK.mkdir(parents=True)
    report = h.Report("T-C")
    parts = {"pieces": pieces, "readme": readme, "newcomer": newcomer, "tools": tools, "others": others,
             "life": life, "review": review, "hostile": hostile, "trouble": trouble, "stops": stops}
    venv = pulls.make_venv(WORK)
    for name in os.environ.get("PARTS", " ".join(parts)).split():
        parts[name](report, venv)
    return report.finish()


if __name__ == "__main__":
    sys.exit(main())
