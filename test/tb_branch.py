"""T-B: the noise rule and the branch baseline, through check and store, offline.

Usage: python3 test/tb_branch.py [WORK_DIR]
"""
import io
import json
import os
import re
import shutil
import sys
import time
import warnings
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import harness as h  # noqa: E402
import pulls  # noqa: E402
import services  # noqa: E402
from pulls import BRANCH, PLAIN, diff_link, gate_report, reasons  # noqa: E402

WORK = Path(sys.argv[1] if len(sys.argv) > 1 else os.environ.get("RUNNER_TEMP", "/tmp"))/"tb"
SIX = [f"case-{number:02d}" for number in range(10, 16)]
NO_LOCK = {"lock": "", "import": ""}
# A check whose plan goes to the ledger store, as a release's does.
STORED = {"baseline": "none"}
# What a pull request is told that waits for the base branch's first run with another lock, or without one.
OLD_LOCK = ("The baseline does not have the same lock as this commit. This pull request changes neither the lock file "
            "nor the workflow file, so for the baseline the option on-lock-change does not count. Usually the base "
            "branch has changed its lock, and its run after that is not done yet, or it failed. Run this check again "
            "when that run has succeeded.")


def inputs(report, venv):
    """What the new inputs refuse, before anything runs."""
    project = pulls.Project(WORK, "inputs", venv)
    h.sh(["git", "tag", "v1.0.0"], cwd=project.repo)
    h.sh(["git", "push", "-q", f"file://{project.bare}", "v1.0.0"], cwd=project.repo)
    tag = project.push_event(2, ref="refs/tags/v1.0.0")
    manual = project.push_event(3, ref="refs/tags/v1.0.0", event="workflow_dispatch")
    comment = project.push_event(4, event="issue_comment")
    release = {"baseline": "none"}
    for case, github, given, sentence in (
            ("baseline: branch on a tag", tag, {}, "Use baseline: release for a tag"),
            ("baseline: branch and mode: record on a tag", tag, {"mode": "record"}, "Use baseline: release for a tag"),
            ("baseline: branch on a manual run of a tag", manual, {}, "Use baseline: release for a tag"),
            ("baseline: branch on another event", comment, {}, "Use baseline: release for a tag"),
            ("repeat: 2 in gate mode", tag, {**release, "repeat": "2"}, "repeat must be at least 3 in gate mode"),
            ("repeat: 51", tag, {**release, "repeat": "51"}, "from 1 to 50"),
            ("max-attempts: 0", tag, {**release, "max-attempts": "0"}, "Input max-attempts is not valid"),
            ("max-attempts under repeat", tag, {**release, "max-attempts": "2"},
             "max-attempts must be at least the value of repeat"),
            ("check-files as a list of YAML", tag, {**release, "check-files": "- evals/a.py"},
             "Input check-files is not valid"),
            ("rule: exact with a noise option", tag, {**release, "rule": "exact", "on-unclear": "block"},
             "Input on-unclear needs rule: noise"),
            ("on-identical: note with the exact rule", tag, {**release, "rule": "exact", "on-identical": "note"},
             "on-identical: note needs rule: noise"),
            ("an unknown on-identical", tag, {**release, "on-identical": "off"}, "one of: note, warn, block"),
            ("baseline: branch with the exact rule", tag, {"rule": "exact"}, "baseline: branch needs rule: noise"),
            ("a score option without score-direction", tag, {**release, "score-tolerance": "0.1"},
             "Input score-tolerance needs score-direction"),
            ("score-direction with a lock", tag, {**release, "score-direction": "higher"}, "for an eval without a "
             "lock"),
            ("no lock and no score-direction", tag, {**release, **NO_LOCK}, "score-direction: higher or lower"),
            ("an unknown rule", tag, {**release, "rule": "loud"}, "Input rule must be one of"),
            ("min-detectable: 0", tag, {**release, "min-detectable": "0"}, "Input min-detectable"),
            ("min-detectable: 1.5", tag, {**release, "min-detectable": "1.5"}, "Input min-detectable"),
            ("min-detectable that is no number", tag, {**release, "min-detectable": "1e-1"}, "Input min-detectable"),
            ("import without command under the noise rule", tag, {**release, "command": "", "repeat": "5"},
             "the noise rule needs at least 3"),
            ("an old TallyLock version", tag, {**release, "tallylock-version": "0.2.0"}, "TallyLock 0.3.0 or later"),
            ("an unknown baseline", tag, {"baseline": "main"}, "Input baseline must be release, branch")):
        result = project.check(github, given)
        report.check(f"{case} (exit 2)", result.code == 2 and sentence in result.log
                     and not any(name == "Run the eval and record every attempt" and code == 0
                                 for name, code in result.steps), f"{result!r} {result.log[-300:]}")


def branch(report, venv):
    """Record on the base branch, compare a pull request."""
    project = pulls.Project(WORK, "branch", venv)
    note = project.repo/"notes.txt"

    # The pull request that brings the check: main has no such workflow yet, and no run recorded anything.
    first = project.pull(edit=project.workflow)
    result = project.check(project.pull_event(first, 100))
    ok = (result.code == 0 and reasons(result).get("no_baseline") == "warn"
          and "There is no receipt recorded by" in result.summary and "When this workflow runs on the base branch, "
          "that run records the baseline for the pull requests after it." in result.summary
          and "release of any kind" not in result.summary and result.outputs["baseline-commit"] == "")
    report.check("the pull request that adds the check passes with a warning that names the base branch", ok,
                 f"{result!r} {result.summary[:900]}")
    result = project.check(project.pull_event(first, 101), {"on-no-baseline": "block"})
    report.check("on-no-baseline: block blocks it", result.code == 3 and reasons(result).get("no_baseline") == "block",
                 repr(result))
    given = project.check(project.pull_event(first, 106), {"on-identical": "warn"})
    report.check("without on-identical the gate decides, and a given value reaches it",
                 [gate_report(item)["policy"]["on_identical"] for item in (result, given)] == ["note", "warn"],
                 repr(given))
    refused = project.store(project.pull_event(first, 102))
    report.check("store refuses a pull request event (exit 2)", refused.failed
                 and "never runs on pull request events" in refused.log, repr(refused))

    start = h.sh(["git", "rev-parse", "main"], cwd=project.repo)
    adopted = project.commit("the workflow", edit=project.workflow)
    early = project.pull(edit=lambda: note.write_text("early\n"))
    result = project.check(project.pull_event(early, 103))
    ok = (result.code == 3 and result.outputs["reasons"] == "branch_baseline_not_found"
          and "Actions, Run workflow" in result.summary and "no baseline of the base branch" in result.summary
          and "first baseline" not in result.summary)
    report.check("main has the workflow, but no run has recorded anything: blocked, and the reason says what to do", ok,
                 f"{result!r} {result.summary[:900]}")
    said = ("This check did not compare claims with a baseline, so it does not say whether any claim got worse. "
            "It blocks for the reason named here as Blocked.")
    report.check("and neither the summary nor the report says that two files were compared", said in result.summary
                 and gate_report(result)["trust"][0] == said
                 and "two receipt files" not in result.summary + json.dumps(gate_report(result)), result.summary[:900])
    result = project.check(project.pull_event(early, 104), {"on-no-baseline": "pass"})
    report.check("on-no-baseline: pass lets it through with a note", result.code == 0
                 and "With on-no-baseline: pass that does not block, here or in any later check." in result.summary,
                 f"{result!r} {result.summary}")
    other = project.check(project.pull_event(early, 105), {"name": "speed"})
    report.check("another gate name is no way around that: blocked, and the reason says how to add a gate", other.code
                 == 3 and other.outputs["reasons"] == "branch_baseline_not_found"
                 and "that adds this gate" in other.summary, repr(other))

    first_push = project.record(108, sha=adopted)
    found = gate_report(first_push)
    report.check("the first run on main knows of no baseline before it", first_push.code == 0
                 and found["action"]["branch_state"] == {"state": "first", "commit": None}, f"{first_push!r} {found}")
    one = project.commit("the next recorded commit")
    check = project.record(110)
    found = gate_report(check)
    ok = (check.code == 0 and check.outputs["verdict"] == "recorded" and found["context"]["event"] == "push"
          and found["context"]["ref"] == "refs/heads/main"
          and found["action"]["branch_state"] == {"state": "fine", "commit": adopted}
          and "recorded as a baseline for pull requests" in check.summary)
    report.check("a push to main with baseline: branch is recorded and compared with the run before it", ok,
                 f"{check!r} {found}")
    report.check("it leaves nothing for the ledger store", not (project.base/"artifacts-110"/"tallylock-release-ledger")
                 .exists() and "Ledger store (declared): `not used by this check" in check.summary,
                 check.summary[-900:])
    plan_one = check.outputs["plan-id"]

    same = project.pull(edit=lambda: note.write_text("no change to the model\n"))
    result = project.check(project.pull_event(same, 120))
    found = gate_report(result)
    ok = (result.code == 0 and result.outputs["pass-rate"] == "not_worse" and result.outputs["baseline-commit"] == one
          and found["baseline"]["plan_id"] == plan_one and found["action"]["branch_baseline"] == {
              "commit": one, "base": one, "behind": 0, "run": 110, "attempt": 1, "event": "push", "state": "fine"}
          and result.summary.count(f"recorded by this repository's own run on main at {one[:8]}") == 1
          and result.summary.count(f"recorded by this repository's own run on `main` at {one[:8]}") == 1
          and "given to this check" not in result.summary + json.dumps(found)
          and result.summary.startswith("## TallyLock release check: passed, no clear change.\n"))
    report.check("no change: passes against the run of the base commit, and the wording is about the branch", ok,
                 f"{result!r} {found.get('trust')} {result.summary[:1500]}")

    worse = project.pull(fail=SIX)
    result = project.check(project.pull_event(worse, 121))
    ok = (result.code == 3 and result.outputs["pass-rate"] == "worse" and reasons(result).get("claim_worse") == "block"
          and "case-10" in result.summary)
    report.check("six broken cases: blocked, and the cases are named", ok, repr(result))

    few = project.check(project.pull_event(same, 122), {"min-detectable": "0.01", "repeat": "3"})
    ok = (few.code == 3 and reasons(few).get("too_few_runs") == "block"
          and "not enough runs" in few.summary.splitlines()[0])
    report.check("a check that could not see a loss of min-detectable blocks with too_few_runs", ok,
                 f"{few!r} {few.summary[:600]}")

    # A merge queue tests its own commit, here a squash: one parent.
    group = project.pull(edit=lambda: note.write_text("in the queue\n"))
    result = project.check(project.group_event(group.head, 123))
    ok = result.code == 0 and result.outputs["baseline-commit"] == one and result.outputs["verdict"] == "pass"
    report.check("a merge queue commit is compared like a pull request", ok, f"{result!r} {result.log[-300:]}")
    refused = project.store(project.group_event(group.head, 124))
    report.check("store refuses a merge queue event (exit 2)", refused.failed
                 and "never runs on pull request events" in refused.log, repr(refused))

    # The next pushes are not recorded, so the baseline is an older commit of the first-parent chain.
    project.commit("not recorded, one")
    two = project.commit("not recorded, two")
    later = project.pull(edit=lambda: note.write_text("later\n"))
    result = project.check(project.pull_event(later, 130))
    ok = (result.code == 0 and result.outputs["baseline-commit"] == one
          and f"recorded by this repository's own run on main at {one[:8]}" in result.summary
          and "no clear change, but it was compared with an older run of `main`." in result.summary.splitlines()[0]
          and "- The baseline is from run 110, started by a push, 2 commits older than the base.\n" in result.summary
          and "\nTallyLock release check: " not in result.log)
    report.check("the nearest recorded ancestor is used, and the summary says how old it is", ok,
                 f"{result!r} {result.summary[:1500]}")

    # A run of another branch, at a commit that main merges later.
    side = project.pull(fail=SIX)
    h.sh(["git", "push", "-q", "-f", f"file://{project.bare}", f"{side.head}:refs/heads/feature"], cwd=project.repo)
    h.sh(["git", "branch", "-q", "-f", "feature", side.head], cwd=project.repo)
    project.record(140, ref="refs/heads/feature")
    h.sh(["git", "merge", "-q", "--no-ff", "-m", "merge the feature", side.head], cwd=project.repo)
    project.commit("undo the feature", fail=[])
    after = project.pull(edit=lambda: note.write_text("after\n"))
    result = project.check(project.pull_event(after, 141))
    report.check("a run of another branch is no baseline, even when that commit was merged",
                 result.outputs["baseline-commit"] == one and result.code == 0, repr(result))

    # Finding 2 of review r1: green on a branch without baselines, then the base is changed to main.
    h.sh(["git", "push", "-q", f"file://{project.bare}", f"{start}:refs/heads/quiet"], cwd=project.repo)
    h.sh(["git", "branch", "-q", "quiet", start], cwd=project.repo)
    quiet = project.pull(into="quiet", fail=SIX)
    result = project.check(project.pull_event(quiet, 170))
    found = gate_report(result)
    ok = (result.code == 3 and result.outputs["reasons"] == "branch_baseline_not_found"
          and found["verdict"] == "blocked" and "TallyLock release check: blocked." in result.summary)
    report.check("a base branch without the check is no first adoption once any branch has a baseline: blocked", ok,
                 f"{result!r} {result.summary[:600]}")

    # The tested commit must be GitHub's test merge of the event's head commit.
    for case, wrong in (("another head commit", pulls.Pull(one, after.merge)),
                        ("one parent only", pulls.Pull(after.head, after.head))):
        result = project.check(project.pull_event(wrong, 172))
        report.check(f"a tested commit with {case} is refused (exit 2)", result.code == 2
                     and "not GitHub's test merge" in result.log, repr(result))


def runs(report, venv):
    """Which runs and artifacts make a baseline: only GitHub's own records count."""
    project = pulls.Project(WORK, "runs", venv)
    project.commit("the workflow", edit=project.workflow)
    one = h.sh(["git", "rev-parse", "main"], cwd=project.repo)
    project.record(110)
    two = project.commit("the next commit")
    # What somebody who wants a weak baseline would like to be read: six failing cases at the next commit.
    project.record(120, env={"FIXTURE_FAIL": json.dumps(SIX)})
    weak = project.files_of(120)
    project.forget(120)
    bad = project.pull(fail=SIX)
    fine = {"event": "push", "head_branch": "main", "head_sha": two}
    outside = h.sh(["git", "commit-tree", "main^{tree}", "-m", "not on main"], cwd=project.repo)
    for case, run, record in (
            ("a run of a pull request", {**fine, "event": "pull_request"}, {}),
            ("a run of another workflow", {**fine, "workflow_id": 78}, {}),
            ("a run of another branch", {**fine, "head_branch": "feature"}, {}),
            ("a run of a fork", {**fine, "repository": 2}, {}),
            ("a run of a commit that is not on main", {**fine, "head_sha": outside}, {}),
            ("an artifact that GitHub ties to another run", fine, {"id": 119}),
            ("an artifact that GitHub ties to another commit", fine, {"head_sha": one}),
            ("an artifact that GitHub ties to another branch", fine, {"head_branch": "feature"}),
            ("an artifact that GitHub ties to a fork", fine, {"head_repository_id": 2})):
        project.run_record(130, **run)
        project.publish(130, weak, record=record)
        result = project.check(project.pull_event(bad, 140))
        ok = result.code == 3 and result.outputs["baseline-commit"] == one and "claim_worse" in reasons(result)
        report.check(f"{case} is no baseline", ok, f"{result!r} {reasons(result)}")
        project.forget(130)

    # Each kind of run records a baseline. order() has several at one commit.
    for number, event in ((150, "push"), (152, "schedule")):
        check = project.record(number, event=event)
        result = project.check(project.pull_event(bad, number + 1))
        at = gate_report(result)["action"]["branch_baseline"]
        ok = (check.outputs["verdict"] == "recorded" and result.code == 3 and "claim_worse" in reasons(result)
              and (at["commit"], at["run"], at["event"]) == (two, number, event))
        report.check(f"a {event} run counts", ok, f"{check!r} {result!r} {at}")
    plan = project.files_of(150)
    project.forget(150)

    # What a zip may hold.
    good, receipt = project.files_of(152), next(key for key in project.files_of(152) if "gate" not in key)
    gate = "tallylock-release-gate.json"

    def report_with(files=good, **change):
        value = json.loads(files[gate])
        value["context"].update(change)
        return {**files, gate: json.dumps(value)}
    linked = io.BytesIO()
    with zipfile.ZipFile(linked, "w") as archive:
        item = zipfile.ZipInfo(receipt)
        item.external_attr = 0o120777 << 16
        archive.writestr(item, good[receipt])
        archive.writestr(gate, good[gate])
    packed = io.BytesIO()
    with zipfile.ZipFile(packed, "w", zipfile.ZIP_LZMA) as archive:
        archive.writestr(receipt, good[receipt])
        archive.writestr(gate, good[gate])
    twice = io.BytesIO()
    with zipfile.ZipFile(twice, "w") as archive, warnings.catch_warnings():
        warnings.simplefilter("ignore")
        for content in (good[receipt], weak[next(key for key in weak if "gate" not in key)]):
            archive.writestr(receipt, content)
    for case, files, change in (
            ("one more file", {**good, "notes.txt": "x"}, {}),
            ("no gate report", {receipt: good[receipt]}, {}),
            ("a receipt under another name", {"tallylock-other-00000000.tallylock.json": good[receipt],
                                              gate: good[gate]}, {}),
            ("a file outside its folder", {f"../{receipt}": good[receipt], gate: good[gate]}, {}),
            ("a symbolic link", linked.getvalue(), {}), ("one name twice", twice.getvalue(), {}),
            ("a packing that GitHub does not use", packed.getvalue(), {}),
            ("a file over 16 MiB", {**good, gate: good[gate] + b" " * (16 * 1024 * 1024)}, {}),
            ("bytes that are no zip", b"PK\x03\x04 not a zip", {}),
            ("another SHA-256 than GitHub states", good, {"digest": "sha256:" + "0" * 64}),
            ("more than 40 MiB, says GitHub", good, {"size_in_bytes": 40 * 1024 * 1024 + 1}),
            ("a receipt that is broken", {**good, receipt: good[receipt].replace(b"completed", b"complEted", 1)}, {}),
            ("a receipt of another commit", report_with(project.files_of(110), event="schedule", sha=two,
                                                        run_id="152"), {}),
            ("a receipt of another plan", {**good, receipt: next(
                content for key, content in plan.items() if "gate" not in key)}, {}),
            ("a gate report of another run", report_with(run_id="7"), {}),
            ("a gate report of another event", report_with(event="push"), {}),
            ("a gate report of another branch", report_with(ref="refs/heads/feature"), {}),
            ("a gate report of a tag with the branch's name", report_with(ref="refs/tags/main"), {}),
            ("a gate report that is no JSON", {**good, gate: "{"}, {})):
        project.forget(152, runs=False)
        project.publish(152, files, **change)
        result = project.check(project.pull_event(bad, 160))
        report.check(f"an artifact with {case} is refused", result.code == 3
                     and result.outputs["reasons"] == "baseline_refused", f"{result!r} {result.log[-900:]}")
    project.forget(152, runs=False)
    project.publish(152, good)
    project.publish(152, good, name="other")
    result = project.check(project.pull_event(bad, 161))
    report.check("and the artifact as it was made is taken", result.code == 3 and "claim_worse" in reasons(result),
                 repr(result))
    damaged = json.loads(good[receipt])
    damaged["heads"] = [{"seq": len(damaged["ledger"]), "ots": None, "tsr": ["AAAA"]}]
    project.forget(152, runs=False)
    project.publish(152, {**good, receipt: json.dumps(damaged)})
    result = project.check(project.pull_event(bad, 164))
    report.check("a damaged timestamp in it is a warning, and it stays the baseline", result.code == 3
                 and result.outputs["reasons"] == "claim_worse" and result.outputs["baseline-commit"] == two
                 and reasons(result).get("baseline_damaged_timestamp") == "warn", f"{result!r} {reasons(result)}")
    project.forget(152, runs=False)
    project.publish(152, good)

    kept = project.kept("artifacts.json", [])
    project.forget(152, runs=False)
    project.record(156, dirty=True)
    result = project.check(project.pull_event(bad, 162))
    allowed = project.check(project.pull_event(bad, 163), {"allow-dirty": "true"})
    report.check("a run that started with changed files is refused, unless allow-dirty is true", result.code == 3
                 and result.outputs["reasons"] == "baseline_refused" and "claim_worse" in reasons(allowed),
                 f"{result!r} {allowed!r}")
    project.forget(156)
    project.keep("artifacts.json", kept)

    # Expired and deleted.
    items = project.kept("artifacts.json", [])
    project.keep("artifacts.json", [{**item, "expired": item["run"] == 152} for item in items])
    result = project.check(project.pull_event(bad, 170))
    ok = (result.code == 3 and result.outputs["reasons"] == "baseline_expired" and "has expired" in result.summary
          and "Actions, Run workflow" in result.summary)
    report.check("an expired artifact blocks, and the reason says how to make a new one", ok,
                 f"{result!r} {result.summary[:900]}")
    project.keep("artifacts.json", items)
    project.keep("faults.json", [{"call": "GET actions/artifacts/", "error": "gh: Artifact has expired (HTTP 410)",
                                  "times": 9}])
    result = project.check(project.pull_event(bad, 171))
    report.check("so does one that expires between the list and the download", result.code == 3
                 and result.outputs["reasons"] == "baseline_expired", repr(result))
    project.keep("faults.json", [])
    project.forget(152, runs=False)
    result = project.check(project.pull_event(bad, 172))
    ok = (result.code == 3 and result.outputs["baseline-commit"] == one
          and "worse, and it was compared with an older run of `main`." in result.summary.splitlines()[0])
    report.check("without the newer artifacts an older baseline is used, and its age is named", ok,
                 f"{result!r} {result.summary[:200]}")
    # Somebody can delete the artifact of a run, or run it again and stop it. Then the run has finished without one.
    page = f"{h.SERVER}/owner/demo/actions/runs/152"
    said = (f"The baseline is from run 110, started by a push, 1 commit older than the base. [The run of `main` at "
            f"{two[:8]}]({page}), a newer commit, has finished, but GitHub holds no receipt file of it.")
    told = told_by(project)
    result, _, body = told(bad, 174)
    report.check("and a finished run of the newer commit is named, in the summary and in the comment", result.code == 3
                 and result.summary.count(f"\n- {said}\n") == 1 and body.count(said) == 1
                 and gate_report(result)["action"]["branch_baseline"]["without_file"] == {
                     "commit": two, "run": 152, "behind": 0}, f"{result!r} {result.summary}\n{body}")
    for case, change in (("that is still going on", lambda: project.run_record(152, status="in_progress")),
                         ("that nobody can see any more", lambda: project.forget(152))):
        change()
        result, line, body = told(bad, 175)
        report.check(f"a newer run {case} is not named", result.code == 3 and "receipt file of it" not in result.summary
                     + body and line.endswith("worse, and it was compared with an older run of `main`."),
                     f"{result!r} {line} {body}")
    for case, kept in (("every artifact deleted", True),
                       ("every run deleted too, as GitHub does after 90 days", False)):
        project.forget(*(item["run"] for item in project.kept("artifacts.json", [])), runs=not kept)
        result = project.check(project.pull_event(bad, 173))
        report.check(f"{case}: blocked, never a first adoption", result.code == 3
                     and result.outputs["reasons"] == "branch_baseline_not_found", repr(result))
        project.forget(173)
    refresh = project.record(180, event="workflow_dispatch")
    result = project.check(project.pull_event(bad, 181))
    ok = (gate_report(refresh)["action"]["branch_state"]["state"] == "unknown"
          and result.outputs["baseline-commit"] == two and "claim_worse" in reasons(result))
    report.check("a manual run on main is a new baseline, and says that it was compared with nothing", ok,
                 f"{refresh!r} {result!r}")
    better = project.commit("better", fail=[])
    project.forget(180)
    project.record(182, env={"FIXTURE_FAIL": json.dumps(SIX)})
    topic = project.pull(edit=lambda: (project.repo/"notes.txt").write_text("x\n"))
    result = project.check(project.pull_event(topic, 183))
    line = result.summary.splitlines()[0]
    report.check("better than such a baseline: the summary says that nothing vouches for it", line
                 == "## TallyLock release check: passed, better." and "- The baseline is from run 182, started by a "
                 "push. There was no older one to compare it with.\n" in result.summary, f"{result!r} {line}")

    # 120 newer runs without an artifact on the way, most of them of commits that are not on main.
    project.record(190)
    for number in range(120):
        project.run_record(200 + number, event="push", head_branch="main", head_sha=better if number < 10 else outside)
    result = project.check(project.pull_event(topic, 400))
    ok = result.code == 0 and gate_report(result)["action"]["branch_baseline"]["run"] == 190
    report.check("a baseline behind 120 newer runs is found", ok, repr(result))

    # GitHub cannot be read. That is never the same as a run that is gone.
    for case, call, error, code, words in (
            ("an API outage while the runs are listed", "GET actions/workflows/", "gh: HTTP 502: Bad Gateway", 5,
             "could not be read"),
            ("a list of runs that GitHub says is not there", "GET actions/workflows/", "gh: Not Found (HTTP 404)", 5,
             "could not be read"),
            ("an API outage while the artifact is read", "GET actions/artifacts/", "gh: HTTP 502: Bad Gateway", 5,
             "could not be downloaded"),
            ("a token without actions: read", "GET actions/runs/", "gh: Resource not accessible by integration (HTTP "
             "403)", 2, "actions: read")):
        project.keep("faults.json", [{"call": call, "error": error, "times": 99}])
        result = project.check(project.pull_event(topic, 401))
        report.check(f"{case} is exit {code} and says so", result.code == code and result.outputs["reasons"] == ""
                     and words in result.log, repr(result))
    result = project.record(402)
    report.check("and a run on main stops too, because its token must be mended", result.code == 2, repr(result))
    project.keep("faults.json", [{"call": "GET actions/workflows/", "error": "gh: HTTP 502: Bad Gateway",
                                  "times": 99}])
    result = project.record(403)
    ok = result.code == 0 and gate_report(result)["action"]["branch_state"] == {"state": "unknown", "commit": None}
    report.check("an outage does not stop a run on main from being recorded", ok, repr(result))


def order(report, venv):
    """Several runs of one commit (N1 of review r3): which one is the baseline, and what the first line says of it."""
    project = pulls.Project(WORK, "order", venv)
    start = project.commit("the workflow", edit=project.workflow)
    tip = project.commit("the recorded commit")
    weak = {"FIXTURE_FAIL": json.dumps(SIX)}
    bad = project.pull(fail=SIX)

    def used(run_id, attempt=1, **inputs):
        """(result, the run that was the baseline, the first line of the summary)"""
        result = project.check(project.pull_event(bad, run_id, attempt), inputs)
        at = gate_report(result).get("action", {}).get("branch_baseline") or {}
        return result, (at.get("run"), at.get("attempt"), at.get("event"), at.get("state")), (
            result.summary.splitlines() or [""])[0]

    project.record(110)
    by_hand = project.record(150, event="workflow_dispatch", env=weak)
    result, at, line = used(160)
    report.check("a manual run at will that got worse does not take the place of the push", at
                 == (110, 1, "push", "unknown") and result.code == 3 and "claim_worse" in reasons(result)
                 and gate_report(by_hand)["action"]["branch_state"] == {
                     "state": "worse", "commit": tip, "broke": SIX, "more": 0},
                 f"{result!r} {at} {line} {gate_report(by_hand)['action']}")
    project.record(151, event="workflow_dispatch")
    result, at, line = used(161)
    report.check("nor does a good manual run", at[0] == 110, f"{at} {line}")
    project.record(110, attempt=2, env=weak)
    result, at, line = used(162)
    report.check("nor a later attempt of the push", at[:2] == (110, 1), f"{at} {line}")
    project.record(152, event="schedule")
    result, at, line = used(162, attempt=2)
    report.check("a newer scheduled run does, also for a second attempt of a check", at
                 == (152, 1, "schedule", "unknown"), f"{at} {line}")
    project.record(153, event="schedule", env=weak)
    result, at, line = used(162, attempt=3)
    report.check("but not when it got worse", at[0] == 152, f"{at} {line}")
    project.forget(110, 152, 153)
    result, at, line = used(165)
    report.check("without one of those, a manual run that did not get worse is used, and the first line says so",
                 at[0] == 151 and result.code == 3 and line
                 == "## TallyLock release check: blocked, worse, and it was compared with a run of `main` that was "
                    "started by hand.",
                 f"{at} {line}")

    # Only a run that got worse is left. Every answer but worse says so.
    project.forget(151)
    limit = "`main` itself got worse earlier, and it was compared with a run of `main` that was started by hand"
    result, at, line = used(166)
    ok = (result.code == 0 and at == (150, 1, "workflow_dispatch", "worse")
          and line == f"## TallyLock release check: passed, no clear change, but {limit}.")
    report.check("no clear change against a weak baseline is said with that limit", ok, f"{result!r} {at} {line}")
    project.record(110)
    project.again(110)
    result, at, line = used(167)
    report.check("attempt 2 counts when GitHub no longer lists the first", at[:3] == (110, 2, "push"),
                 f"{at} {line}")
    project.record(108, event="schedule")
    result, at, line = used(168)
    report.check("but not before the first attempt of an older scheduled run", at[:3] == (108, 1, "schedule"),
                 f"{at} {line}")
    project.forget(108, 110, 150)

    # The monthly runs of a commit that got worse, when the run it was compared with is gone.
    project.record(100, sha=start)
    worse = project.commit("a push that breaks six cases", fail=SIX)
    bad = project.pull(edit=lambda: (project.repo/"notes.txt").write_text("the same\n"))
    project.record(170)
    project.forget(100)
    monthly = project.record(171, event="schedule")
    project.forget(170)
    result, at, line = used(172)
    ok = (gate_report(monthly)["action"]["branch_state"] == {"state": "worse", "commit": worse}
          and at == (171, 1, "schedule", "worse")
          and line.endswith(", but `main` itself got worse earlier."))
    report.check("a repeated run of a commit that got worse keeps that state", ok, f"{at} {line}")

    # A push that got worse on a bad day, and a good manual run after it.
    project.forget(171)
    project.commit("mended", fail=[])
    project.record(180)
    project.commit("a bad day")
    project.record(181, env=weak)
    project.record(182, event="workflow_dispatch")
    bad = project.pull(fail=SIX)
    result, at, line = used(183)
    report.check("a manual run that did not get worse comes before a push that did", at[0] == 182 and result.code == 3,
                 f"{at} {line}")
    # What does not belong there never hides a run that does.
    project.run_record(184, event="push", head_branch="main", head_sha=project.kept("runs.json", {})["182"]["head_sha"])
    project.publish(184, project.files_of(182))
    result, at, line = used(185)
    report.check("an artifact that is refused is passed over when another run of the commit has a good one",
                 at[0] == 182, f"{result!r} {at} {line}")


def hand(report, venv):
    """A run that a person started never makes the answer milder than the automatic runs would (R1 of review r4)."""
    project = pulls.Project(WORK, "hand", venv)
    older = project.commit("the workflow", edit=project.workflow)
    project.record(210)
    # Should GitHub list two attempts of one run, the first is the automatic one.
    project.record(210, attempt=2, env={"FIXTURE_FAIL": json.dumps(SIX)})
    tip = project.commit("the newest commit")
    weak = {"FIXTURE_FAIL": json.dumps(SIX)}
    good, bad = project.pull(), project.pull(fail=SIX)

    def told(run_id, pull=bad):
        """(result, the baseline in the gate report, the first line, the comment)"""
        event = project.pull_event(pull, run_id)
        project.head(pull)
        result = project.check(event)
        (project.gh/"comments.json").unlink(missing_ok=True)
        project.comment(event)
        at = gate_report(result).get("action", {}).get("branch_baseline") or {}
        body = (project.comments() or [{"body": ""}])[-1]["body"]
        return result, at, (result.summary.splitlines() or [""])[0], body

    def passed_over(run, attempt, state):
        return {"commit": tip, "run": run, "attempt": attempt, "state": state}
    blocked = "## TallyLock release check: blocked, worse, and it was compared with an older run of `main`."

    # The reviewer's steps: the push run is run again until six cases fail, then a pull request breaks the same six.
    project.record(220)
    second = project.again(220, env=weak)
    result, at, line, body = told(230)
    words = (f"A newer baseline was passed over: attempt 2 of run 220, at {tip[:8]}. It was started by hand and had "
             "itself got worse. So this check used the nearest older one that a push or the schedule recorded. The "
             "next push or scheduled run on the base branch gives a new baseline. A manual run or another re-run does "
             "not help while the base branch is worse than that older one. If this check stops every merge until "
             "then, wait for the scheduled run, push to the base branch directly, or take this check off the required "
             "ones for one merge.")
    ok = (gate_report(second)["action"]["branch_state"]["state"] == "worse" and result.code == 3
          and result.outputs["reasons"] == "claim_worse" and at["passed_over"] == passed_over(220, 2, "worse")
          and (at["run"], at["attempt"], at["event"], at["commit"], at["behind"]) == (210, 1, "push", older, 1))
    report.check("a weak second attempt of main's push gives way to the push before it", ok and line == blocked,
                 f"{result!r} {at} {line}")
    lines, said_there = result.summary.splitlines(), body.splitlines()
    report.check("and the summary and the comment say which run was passed over, why, and what to do, directly under "
                 "the first line", lines[1:4] == ["", words, ""] and said_there[4:7] == ["", words, ""]
                 and result.summary.count(words) == body.count(words) == 1
                 and "The baseline is from run 210, started by a push, 1 commit older than the base." in body
                 and said_there[3] == "### TallyLock: worse, so this check is red, and it was compared with an older "
                 "run of `main`",
                 f"{result.summary} {body}")
    result, at, line, body = told(229, good)
    lines, said_there = result.summary.splitlines(), body.splitlines()
    report.check("when nothing is blocked, the same sentence stands with the notes", result.code == 0
                 and at["passed_over"] == passed_over(220, 2, "worse") and f"- {words}" in lines
                 and words in said_there[6:] and words not in (lines[2], said_there[5]), f"{result.summary} {body}")

    # The other way: the artifact of the good run is deleted, and a manual run is weak.
    project.forget(220)
    project.record(221, event="workflow_dispatch", env=weak)
    result, at, line, body = told(231)
    report.check("so does a weak manual run after the push run's artifact was deleted", result.code == 3
                 and at["run"] == 210 and at["passed_over"] == passed_over(221, 1, "worse")
                 and line == blocked, f"{result!r} {at} {line}")
    # The same run, had it said something else of itself.
    files, gate = project.files_of(221), "tallylock-release-gate.json"

    def said(state):
        changed = json.loads(files[gate])
        changed["action"]["branch_state"]["state"] = state
        project.forget(221, runs=False)
        project.publish(221, {**files, gate: json.dumps(changed)})
    said("unknown")
    result, at, line, body = told(232)
    report.check("a manual run without a clear answer of its own gives way too", result.code == 3 and at["run"] == 210
                 and at["passed_over"] == passed_over(221, 1, "unknown")
                 and f"passed over: run 221, at {tip[:8]}. It was started by hand and may itself have got worse. So"
                 in body, f"{result!r} {at} {line} {body}")
    for number, state in ((233, "fine"), (234, "first")):
        said(state)
        result, at, line, body = told(number)
        report.check(f"one that is {state} is used, and the first line says that it was started by hand", at["run"]
                     == 221 and "passed_over" not in at and line == "## TallyLock release check: passed, no clear "
                     "change, but it was compared with a run of `main` that was started by hand.",
                     f"{result!r} {at} {line}")

    # No automatic run is left before it. An older one by hand does not count.
    said("worse")
    project.forget(210)
    project.record(211, event="workflow_dispatch", sha=older)
    result, at, line, body = told(235)
    report.check("without an older automatic run it is used, with both limits in the first line", at["run"] == 221
                 and result.code == 0
                 and line == "## TallyLock release check: passed, no clear change, but `main` itself "
                 "got worse earlier, and it was compared with a run of `main` that was started by hand.",
                 f"{result!r} {at} {line}")


def far(report, venv):
    """The nearest baseline counts, however many runs are newer or hold nothing (F1 and F3 of review r5)."""
    project = pulls.Project(WORK, "far", venv)
    project.commit("the workflow, and six cases fail", edit=project.workflow, fail=SIX)
    project.record(310, event="schedule")
    better = project.commit("six repaired cases", fail=[])
    project.record(320)
    bare = project.commit("a commit without a run")
    project.commit("a commit with a scheduled run")
    project.record(330, event="schedule")
    last = project.commit("another commit without a run")
    bad = {base: project.pull(base=base, fail=SIX) for base in (better, bare, last)}

    def used(base, run_id):
        result = project.check(project.pull_event(bad[base], run_id))
        at = gate_report(result).get("action", {}).get("branch_baseline") or {}
        return result, (at.get("run"), at.get("behind")), repr((result, at, result.summary[:300]))
    result, at, shown = used(better, 340)
    report.check("a pull request that goes back to the level before main's push is worse", result.code == 3
                 and at == (320, 0), shown)
    for number, call in ((346, "actions/workflows/"), (347, "actions/runs/320/artifacts")):
        project.keep("faults.json", [{"call": f"GET {call}", "error": "gh: Not Found (HTTP 404)", "times": 1}])
        result, at, shown = used(better, number)
        report.check(f"one 404 for {call} hides nothing", result.code == 3 and at == (320, 0)
                     and not project.kept("faults.json", [])[0]["times"]
                     and "Look again" not in str(result.steps), shown)
    project.many_runs(1000, 50, "c" * 40)
    result, at, shown = used(better, 341)
    report.check("so it is when 50 pushes of main came after that", result.code == 3 and at == (320, 0), shown)
    result, at, shown = used(bare, 342)
    report.check("a nearer push on the second page comes before a scheduled run on the first", result.code == 3
                 and at == (320, 1), shown)
    result, at, shown = used(last, 343)
    report.check("a nearer scheduled run comes before a push", result.code == 3 and at == (330, 1), shown)
    project.many_runs(2000, 1000, "c" * 40)
    result, at, shown = used(better, 344)
    report.check("the base commit's own run counts behind 1,050 newer pushes", result.code == 3 and at == (320, 0),
                 shown)
    result, at, shown = used(bare, 345)
    report.check("when the nearest one is not known, the check blocks and says to update", result.code == 3
                 and result.outputs["reasons"] == "branch_baseline_not_found" and "far behind" in result.summary, shown)

    # Runs that hold nothing: at a commit that was read already, and manual ones on the way.
    project = pulls.Project(WORK, "crowd", venv)
    project.commit("the workflow", edit=project.workflow)
    project.record(410)
    middle = project.commit("a commit on the way")
    tip = project.commit("the newest commit")
    project.record(420, event="workflow_dispatch", env={"FIXTURE_FAIL": json.dumps(SIX)})
    bad = {tip: project.pull(fail=SIX)}
    project.many_runs(1000, 100, tip, event="schedule")
    project.many_runs(2000, 60, tip, event="workflow_dispatch")
    project.many_runs(3000, 130, middle, event="workflow_dispatch")
    project.many_runs(4000, 51, middle)
    result, at, shown = used(tip, 430)
    calls = (project.gh/"calls.log").read_text()
    asked = [number for number in range(3000, 3130) if f"actions/runs/{number}/artifacts" in calls]
    report.check("they hide no older automatic run", result.code == 3 and at == (410, 2), shown)
    report.check("and no more than 100 manual ones are asked", len(asked) == 100, str(len(asked)))


def race(report, venv):
    """Right after a merge the run of main is still going while a pull request is checked on top of that merge."""
    project = pulls.Project(WORK, "race", venv)
    project.commit("the workflow, and six cases fail", edit=project.workflow, fail=SIX)
    project.record(1400)
    # As in most repositories, the last release has a receipt, so each check compares with that one too.
    h.sh(["git", "tag", "v1.0.0"], cwd=project.repo)
    project.release("v1.0.0", 1400)
    merged = project.commit("the repair", fail=[])
    project.record(1401)
    page, again = f"{h.SERVER}/owner/demo/actions/runs", "Run this check again to be compared with it."

    def told(run_id, pull, inputs=None, **more):
        """The check of a pull request, the run that it was compared with, and its comment."""
        event = project.pull_event(pull, run_id, more.pop("attempt", 1))
        result = project.check(event, inputs)
        between = more.pop("between", None)
        if between:
            between()
        comment = project.comment(event, inputs)
        body = project.comments()[-1]["body"].split("\n", 3)[3]
        return result, gate_report(result)["action"]["branch_baseline"], body, repr((result, comment, body))
    # Compared with the older run, a pull request that breaks the six cases again is as good as that.
    project.not_yet(1401, asked=1)
    result, at, body, shown = told(1402, project.pull(fail=SIX))
    report.check("the check waits for main's run of the commit that it is tested on top of", result.code == 3
                 and at["run"] == 1401 and f"The run of the base branch at {merged[:8]} has not ended." in result.log
                 and "The wait is over." in result.log and body.startswith(
                     "### TallyLock: worse, so this check is red\n") and "older than the base" not in body
                 and again not in body, f"{at} {shown} {result.log}")
    calls = (project.gh/"calls.log").read_text().count('["release", "download"')
    report.check("the release is compared too, and the check that looked for its baseline three times read it once",
                 gate_report(result)["anchor"]["tag"] == "v1.0.0" and "The older release: `v1.0.0` at commit" in body
                 and calls == 2, f"{calls} {shown}")
    result, at, body, shown = told(1403, project.pull(prompt="b"))
    report.check("when that run has ended, there is one look only", result.code == 0 and at["run"] == 1401
                 and "Look again" not in str(result.steps) and "has not ended" not in result.log, f"{at} {shown}")
    # Main gets another lock. The check ends before GitHub even lists that run, and the comment is made after it.
    locked = project.commit("another lock", edit=lambda: project.make_lock("a second set"))
    project.record(1404)
    change = project.pull(prompt="b")
    result, at, body, shown = told(1405, change, between=project.not_yet(1404))
    line, first = body.split("\n\n")[:2]
    report.check("a run of main that came after the check: the comment compares as the check did, and says what to do",
                 result.code == 3 and result.outputs["reasons"] == "lock_changed baseline_old_lock"
                 and at["run"] == 1401 and any("Look again" in name for name, _ in result.steps)
                 and "has not ended" not in result.log
                 and line == "### TallyLock: not compared, so this check is red"
                 and first == f"[The check of `main` at {locked[:8]}]({page}/1404) ended after this check had looked "
                 f"for its baseline. {again}" and "\n\n- Fails the check: The lock changed since the baseline " in body
                 and body.count("Fails the check") == 1 and "The baseline is from run 1401" in body
                 and "does not show why" not in body, shown)
    result, at, body, shown = told(1411, change, {"on-lock-change": "accept"}, between=project.not_yet(1404))
    report.check("the same where on-lock-change accepts the lock: one line says what is wrong, and one what to do",
                 result.code == 3 and result.outputs["reasons"] == "baseline_old_lock" and at["run"] == 1401
                 and body.split("\n\n")[:2] == [line, first] and body.count("Fails the check") == 1
                 and "\n\n- Fails the check: The lock changed since the baseline " in body
                 and "does not have the same lock" not in body, shown)
    result, at, body, shown = told(1405, change, attempt=2)
    report.check("the check that runs again is compared with it", result.code == 0 and at["run"] == 1404
                 and body.startswith("### TallyLock: no clear change, so this check is green\n")
                 and again not in body, shown)
    result, at, body, shown = told(1406, change, between=lambda: project.forget(1404, runs=False))
    parts = body.split("\n\n")
    report.check("the receipt file of main that the check had is gone: the comment compares with the one that is left, "
                 "and says so", result.code == 0 and at["run"] == 1404 and parts[:2] == [
                     "### TallyLock: not compared, but this check is green",
                     "The check job passed, but the same comparison, made again outside the job that ran this pull "
                     f"request's code, does not. The check's own report names [another run of `main`]({page}/1404) as "
                     f"its baseline, and that one has no receipt file any more. {again.split(' to be')[0]}."]
                 and "The baseline is from run 1401" in body, shown)
    # Main's run at that commit left nothing that counts. Main went on, and its newest run is a good one.
    result, at, body, shown = told(1407, change)
    report.check("while main has nothing newer, there is nothing more to do than its sentence says", result.code == 3
                 and at["run"] == 1401 and "bring your branch up to date" not in body, shown)
    project.commit("an unrelated change")
    project.record(1408)
    newest = (f"To be compared with [the newest `main`]({page}/1408), bring your branch up to date (merge `main` into "
              "it). Running this check again is not enough.")
    result, at, body, shown = told(1409, change)
    report.check("main went on: the comment says that a new run of the check is not enough", result.code == 3
                 and at["run"] == 1401 and f"\n\n{newest}\n\n" in body and again not in body, shown)
    result, at, body, shown = told(1410, project.pull(prompt="b"))
    report.check("on top of the newest commit it is compared with that", result.code == 0 and at["run"] == 1408
                 and at["behind"] == 0 and "bring your branch" not in body, shown)

    # The first run of main is still going, and there is a release from before. The look before the eval finds no
    # baseline, so it looks for no release. The one after it finds that run, and then the release counts too.
    project = pulls.Project(WORK, "first", venv)
    project.commit("a version with a release", edit=project.workflow)
    project.record(1420)
    h.sh(["git", "tag", "v1.0.0"], cwd=project.repo)
    project.release("v1.0.0", 1420)
    project.forget(1420)
    project.commit("the next one")
    project.record(1421)
    named, change = {"anchor-baseline": "release:v1.0.0"}, project.pull(prompt="b")
    left, alone = ("The last release could not be read from GitHub, so nothing was compared with it.",
                   "there is no baseline to compare first")
    for run_id, inputs, missing in ((1422, {}, False), (1423, named, False), (1424, {}, True), (1425, named, True)):
        project.keep("faults.json", [{"call": "RELEASE download", "error": "gh: Not Found (HTTP 404)",
                                      "times": 9}] * missing)
        project.not_yet(1421, asked=2, by=run_id)
        result = project.check(project.pull_event(change, run_id), inputs)
        found = gate_report(result) or {"action": {"branch_baseline": {}}}
        what = f"main's first run ends during the eval{', a release is named' if inputs else ''}: "
        shown, run = repr((result, found["action"], result.summary, result.log)), found["action"]["branch_baseline"]
        if not missing:
            report.check(f"{what}the check compares with it and with the release", result.code == 0
                         and run["run"] == 1421 and found["anchor"]["tag"] == "v1.0.0"
                         and left not in result.summary and alone not in result.summary, shown)
        elif not inputs:
            report.check(f"{what}a release that cannot be read is left out, and the check says so", result.code == 0
                         and run["run"] == 1421 and found["anchor"] is None and result.summary.count(left) == 1
                         and "The last release is left out: Could not download a receipt file" in result.log, shown)
        else:
            report.check(f"{what}the check stops when it cannot be read", result.code == 5 and not run
                         and "Could not download a receipt file from a release." in result.log, shown)
    # Somebody deletes that run during an eval. The release is there from the first look, and nothing is compared.
    project.keep("faults.json", [])
    project.commit("a commit without a run")
    project.keep("later.json", {"path": "actions/runs/1427", "asked": 2, "runs": {}, "artifacts": []})
    result = project.check(project.pull_event(project.pull(prompt="b"), 1427))
    found = gate_report(result)
    report.check("main's only run is deleted during the eval: nothing is compared, not the release either",
                 result.code == 3 and result.outputs["reasons"] == "branch_baseline_not_found"
                 and found["anchor"] is None and found["context"]["anchor_tag"] is None
                 and any("Look again" in name for name, _ in result.steps),
                 f"{result!r} {found['anchor']} {found['context']}")
    result = project.check(project.pull_event(change, 1426), named)
    report.check("no run of main at all: the summary says that the named release was not compared", result.code == 3
                 and result.outputs["reasons"] == "branch_baseline_not_found" and alone in result.summary,
                 f"{result!r} {result.summary}")


def steps(report, venv):
    """Nobody can step down from one run by hand to the next (F4 of review r5)."""
    project = pulls.Project(WORK, "steps", venv)
    start = project.commit("the workflow", edit=project.workflow)
    project.record(510)
    project.commit("the next commit")
    project.record(520)
    one, two = ({"FIXTURE_FAIL": json.dumps(SIX[:count])} for count in (1, 2))
    first = gate_report(project.again(520, env=one))["action"]["branch_state"]
    project.commit("a commit without a push run")
    report.check("one broken case is not clearly worse", first == {"state": "fine", "commit": start}, str(first))
    for number, event, attempt in ((530, "workflow_dispatch", 1), (531, "push", 2)):
        project.forget(530)
        second = gate_report(project.record(number, event=event, attempt=attempt, env=two))["action"]["branch_state"]
        report.check(f"one more is, in attempt {attempt} of a {event} run: the last automatic run counts",
                     second == {"state": "worse", "commit": start, "broke": SIX[:2], "more": 0}, str(second))
    result = project.check(project.pull_event(project.pull(fail=SIX[:2]), 540))
    at = gate_report(result)["action"]["branch_baseline"]
    report.check("so a pull request that breaks both is blocked", result.code == 3 and at["run"] == 510
                 and at["passed_over"]["run"] == 531, f"{result!r} {at}")
    project = pulls.Project(WORK, "alone", venv)
    project.commit("the workflow", edit=project.workflow)
    states = [gate_report(project.record(number, event="workflow_dispatch"))["action"]["branch_state"]
              for number in (550, 551)]
    report.check("a second manual run takes nothing from the first", states == [
        {"state": "first", "commit": None}, {"state": "unknown", "commit": None}], str(states))


def asks(report, venv):
    """When a missing baseline is a first adoption (N2 and N3 of review r3)."""
    project = pulls.Project(WORK, "asks", venv)
    step = "jobs:\n  check:\n    with:\n      {}\n"
    for number, (words, first) in enumerate((
            ("baseline: ${{ github.event_name == 'pull_request' && 'branch' || 'release' }}", False),
            ("baseline: release", True)), 500):
        project.commit(f"workflow {number}", edit=lambda: project.workflow(step.format(words)))
        topic = project.pull(edit=lambda: (project.repo/"notes.txt").write_text("x\n"))
        result = project.check(project.pull_event(topic, number))
        found = result.code == 0 and "no_baseline" in reasons(result)
        blocked = result.code == 3 and result.outputs["reasons"] == "branch_baseline_not_found"
        report.check(f"every baseline gone, main has {words[:20]}...: {'first adoption' if first else 'blocked'}",
                     found if first else blocked, f"{result!r} {result.summary[:500]}")

    # A fork fills the list of artifacts with this gate's name: 1,000 newer ones, all from pull requests.
    project.record(510, ref="refs/heads/main")
    h.sh(["git", "push", "-q", f"file://{project.bare}", "main~2:refs/heads/quiet"], cwd=project.repo)
    h.sh(["git", "branch", "-q", "quiet", "main~2"], cwd=project.repo)
    project.run_record(511, event="pull_request", head_branch="patch", head_sha="c" * 40, repository=2)
    items = project.kept("artifacts.json", [])
    project.keep("artifacts.json", items + [{**items[-1], "id": 90000 + number, "run": 511, "workflow_run": {
        "id": 511, "repository_id": 1, "head_repository_id": 2, "head_branch": "patch", "head_sha": "c" * 40}}
        for number in range(1000)])
    quiet = project.pull(into="quiet", fail=SIX)
    result = project.check(project.pull_event(quiet, 512))
    report.check("1,000 newer artifacts of a fork's pull request do not hide that main has a baseline", result.code == 3
                 and result.outputs["reasons"] == "branch_baseline_not_found", f"{result!r} {result.summary[:400]}")


def planted(report, venv):
    """Review r2: four ways to plant a baseline or runs by pushing to the ledger branch. None may have any effect."""
    project = pulls.Project(WORK, "planted", venv)
    project.commit("the workflow", edit=project.workflow)
    base = project.commit("the recorded commit")
    project.record(110)
    bad = project.pull(fail=SIX)
    before = project.check(project.pull_event(bad, 120))

    def stored(run_id, sha, env=None):
        """A real plan in the store, by way of the check and store as a release would."""
        github = project.push_event(run_id, sha=sha)
        check = project.check(github, {"baseline": "none"}, env)
        kept = project.store(github)
        project.forget(run_id)
        return check.outputs["plan-id"], kept

    def add_reports(folder, plan, names):
        value = json.loads(next((folder/plan/"gates").iterdir()).read_text())
        for name, change in names.items():
            changed = {**value, "context": {**value["context"], **change}}
            (folder/plan/"gates"/name).write_text(json.dumps(changed))

    weak, kept = stored(600, base, {"FIXTURE_FAIL": json.dumps(SIX)})
    good, also = stored(601, bad.merge, {"FIXTURE_FAIL": "[]"})
    clean = project.tip()
    report.check("the store holds a weak plan of the base commit and runs of the tested merge commit itself",
                 not kept.failed and not also.failed, f"{kept!r} {also!r}")

    def hidden(message):
        """What git merge -s ours makes: a commit with our files and a second parent that nobody sees."""
        rewritten = h.sh(["git", "commit-tree", f"{clean}^{{tree}}", "-m", "another history"], cwd=project.bare)
        project.put_back(h.sh(["git", "commit-tree", f"{clean}^{{tree}}", "-p", clean, "-p", rewritten, "-m", message],
                              cwd=project.bare))
    for case, attack in (
            ("gate files with extra names and zero-padded run numbers", lambda: project.edit_store(
                lambda folder: add_reports(folder, weak, {"0110-1-release.json": {"run_id": "110"},
                                                          "110-01-release.json": {"run_id": "110"},
                                                          "110-1-release.json": {"run_id": "110"},
                                                          "110-1-x-release.json": {"run_id": "110"}}))),
            ("a merge that hides the history", lambda: hidden("merge -s ours")),
            ("runs planted for the pull request's own merge commit", lambda: project.edit_store(
                lambda folder: add_reports(folder, good, {"120-1-release.json": {"run_id": "120"}}))),
            ("a report of a run that never existed", lambda: project.edit_store(
                lambda folder: add_reports(folder, weak, {"999-1-release.json": {"run_id": "999"}})))):
        project.put_back(clean)
        attack()
        moved = project.tip() != clean
        result = project.check(project.pull_event(bad, 130))
        mine, theirs = gate_report(result), gate_report(before)
        ok = (moved and result.code == before.code == 3 and mine["baseline"] == theirs["baseline"]
              and mine["claims"] == theirs["claims"] and mine["candidate"]["completed"] == 3
              and mine["action"]["branch_baseline"]["run"] == 110 and "History check" not in result.log
              and BRANCH not in result.log)
        report.check(f"{case}: the answer stays the same", ok, f"{result!r} {mine.get('action')} {mine['candidate']}")
    result = project.check(project.pull_event(bad, 131), {"baseline": "release", "ledger-store": "branch"})
    report.check("a pull request that is compared with releases does not read the store either", result.code == 0
                 and gate_report(result)["candidate"]["completed"] == 3 and "History check" not in result.log,
                 f"{result!r}")


def receipt(result):
    """(the runs in the check's receipt file, the runs that its plan allows, the plan's ID)"""
    doc = json.loads(Path(result.outputs["receipt"]).read_text())
    return (len(doc["ledger"]), json.loads(doc["plan"])["metadata"]["tallylock_plan"]["max_attempts"],
            doc["plan_id"])


def limit(report, venv):
    """How many runs a plan allows when nobody sets max-attempts (A5 of v2.1.3): those of the check, unless a later
    check can go on with the plan."""
    project = pulls.Project(WORK, "limit", venv)
    project.commit("the workflow", edit=project.workflow)
    main = project.record(900)
    topic = project.pull(edit=lambda: (project.repo/"notes.txt").write_text("a change\n"))
    event = project.pull_event(topic, 901)
    first, second = project.check(event), project.check(project.pull_event(topic, 901, attempt=2))
    found = [receipt(item) for item in (main, first, second)]
    report.check("a push and a pull request: the receipt file holds every run that its plan allows", all(
        item[:2] == (3, 3) for item in found) and first.code == 0 and "holds all 3 attempts" in first.summary,
        f"{main!r} {first!r} {found}")
    report.check("a second attempt of the check is a plan of its own, and is complete too", len({
        item[2] for item in found}) == 3, str(found))
    given = project.check(project.pull_event(topic, 902), {"max-attempts": "7"})
    report.check("a max-attempts that somebody set stays", receipt(given)[:2] == (3, 7), str(receipt(given)))

    # Two checks in one job, with the same command and files: the folder has a plan of this commit when the second runs.
    clone, runs = project.clone(topic.merge), []
    for name in ("one", "two", "three"):
        job = project.job(f"check-{name}", 903, 1, project.pull_event(topic, 903), None, venv)
        runs.append(job.run("action.yml", clone, {
            "tsa": "false", "repeat": "3", "baseline": "branch", **pulls.OFF, **pulls.LOCKED, "name": name,
            "on-no-baseline": "pass"}))
    report.check("a later check in the same job does not find a full plan", [item.code for item in runs] == [0, 0, 0]
                 and [receipt(item)[:2] for item in runs] == [(3, 3), (3, 100), (6, 100)]
                 and receipt(runs[1])[2] == receipt(runs[2])[2] != receipt(runs[0])[2],
                 f"{runs} {[receipt(item) for item in runs]}")

    # An eval that ran without TallyLock: nobody knows how many runs it had, so the plan does not say one.
    clone, github = project.clone(topic.merge), project.push_event(904, sha=topic.merge)
    h.sh([*h.COMMAND[:-1], "1"], cwd=clone)
    result = project.job("check", 904, 1, github, None, venv).run("action.yml", clone, {
        "tsa": "false", "mode": "record", "baseline": "none", "ledger-store": "none", "repeat": "1", **pulls.OFF,
        **pulls.LOCKED, "command": ""})
    report.check("an export that was made outside TallyLock does not count as every run", result.code == 0
                 and receipt(result)[:2] == (1, 100), f"{result!r} {result.log[-900:]}")

    # A release keeps its plan in the store, and a later check of the same commit goes on with it.
    tag = project.push_event(910, ref="refs/heads/main")
    for run_id, given, code, held, allowed in ((910, {}, 0, 3, 100), (911, {}, 0, 6, 100),
                                               (912, {"ledger-store": "none"}, 0, 3, 3)):
        github = {**tag, "GITHUB_RUN_ID": str(run_id)}
        result = project.check(github, {"baseline": "none", **given})
        if not given:
            project.store(github)
        report.check(f"a release, {given or 'with the store'}, check {run_id - 909}: {held} of {allowed} runs",
                     result.code == code and receipt(result)[:2] == (held, allowed), f"{result!r} {receipt(result)}")
    why = "This commit already has as many recorded runs as max-attempts allows"
    for run_id, given, wanted in ((920, {"max-attempts": "3"}, [3, why]), (930, {"max-attempts": "5"}, [3, 5, why]),
                                  (940, {"max-attempts": "1", "repeat": "1", "mode": "record"}, [1, why])):
        found = []
        for number in range(len(wanted)):
            github = {**tag, "GITHUB_RUN_ID": str(run_id + number)}
            result = project.check(github, {"baseline": "none", **given})
            if result.code == 0:
                project.store(github)
            stopped = (result.code, result.outputs["verdict"]) == (2, "error") and why in result.log
            found.append(why if stopped else receipt(result)[0] if result.code == 0 else result.log[-900:])
        report.check(f"a release with {given}: each check makes the runs that fit, and the next one says why it stops "
                     "(exit 2)", found == wanted, str(found))


def weak(report, venv):
    """A push that made the branch worse is a weak baseline (finding 6 of review r1)."""
    project = pulls.Project(WORK, "weak", venv)
    project.record(300)
    worse = project.commit("a push that breaks six cases", fail=SIX)
    check = project.record(301)
    found = gate_report(check)
    ok = (check.code == 0 and check.outputs["verdict"] == "recorded"
          and found["action"]["branch_state"]["state"] == "worse"
          and "baseline before it, at commit" in check.summary and "worse. Pull requests that use" in check.summary)
    report.check("a push that got worse is recorded, never blocked, and keeps that state", ok,
                 f"{check!r} {found.get('action')} {check.summary[-900:]}")
    topic = project.pull(fail=[])
    result = project.check(project.pull_event(topic, 302))
    line = result.summary.splitlines()[0]
    report.check("a pull request that repairs it is better, against a baseline that had itself got worse", result.code
                 == 0 and line == "## TallyLock release check: passed, better, but `main` itself got worse earlier.",
                 f"{result!r} {line}")

    # One very bad run of the baseline hides three broken cases, so nobody knows whether this push got worse.
    project = pulls.Project(WORK, "disagree", venv)
    project.commit("a failed case costs nothing", failed_cost=0)
    five = {"repeat": "5"}
    project.record(310, inputs=five, env={"FIXTURE_BAD_SEED": "3"})
    project.commit("a push that breaks three cases", fail=SIX[:3])
    check = project.record(311, inputs=five)
    state = gate_report(check)["action"]["branch_state"]["state"]
    report.check("a push whose baseline runs disagree with each other has no clear answer", check.outputs["verdict"]
                 == "recorded" and state == "unknown" and ": no clear answer. Pull requests" in check.summary,
                 f"{check!r} {state} {check.summary[-900:]}")
    result = project.check(project.pull_event(project.pull(fail=[]), 312), five)
    line = result.summary.splitlines()[0]
    report.check("and a pull request that is better than it says so", result.code == 0 and line
                 == "## TallyLock release check: passed, better, but it was compared with a run of `main` whose own "
                    "comparison gave no clear answer.", f"{result!r} {line}")


def own(report, venv):
    """A pull request that changes the check itself (finding 3 of review r1)."""
    project = pulls.Project(WORK, "own", venv)
    base = project.commit("the workflow", edit=lambda: project.workflow(pulls.ASKS.replace(
        "    steps:\n", "    steps:\n      - uses: ./.github/actions/mine\n")))
    project.record(400)
    mine = ("name: Mine\njobs:\n  check:\n    with:\n      check-files: evals/none.py\n  comment:\n    steps:\n"
            "      - uses: TriplePassLabs/tallylock-action/comment@v2\n")
    event = project.pull_event(project.pull(edit=lambda: project.workflow(mine)), 401)
    result = project.check(event, {"check-files": "evals/none.py"})
    line, itself = result.summary.splitlines()[0], "this pull request changes the check itself"
    link = diff_link(pulls.WORKFLOW, "the workflow file")
    ok = (result.code == 0 and line == f"## TallyLock release check: passed, no clear change, but {itself}."
          and f"\n- This pull request changes {link}. Look at that change first: it" in result.summary
          and gate_report(result)["action"]["changes_check"] == ["the workflow file"])
    report.check("a changed workflow file is named in the first line, with a link right under it", ok,
                 f"{result!r} {line} {result.summary}")
    alone = "`check-files` stands only once in this workflow file. If its `comment` step belongs to this check, give it"
    report.check("check-files for the check alone: a warning on the page of the run, and the summary says it",
                 result.summary.count(f"\n- {alone} the same value.") == 1 and sum(
                     alone.replace("`", "") in line for line in h.commands(result.log)
                     if line.startswith("::warning ")) == 1, f"{result.summary} {result.log[-2000:]}")
    result = project.check(project.pull_event(project.pull(edit=lambda: project.make_lock("mine")), 402))
    report.check("a changed lock is named", "the lock" in gate_report(result)["action"]["changes_check"],
                 repr(result))
    other = project.repo/".github"/"workflows"/"other.yml"
    result = project.check(project.pull_event(project.pull(edit=lambda: other.write_text("name: Other\n")), 406))
    ok = ("changes_check" not in gate_report(result)["action"] and itself not in result.summary and
          f"\n- This pull request also changes {diff_link('.github/workflows/other.yml')}, which this check's workflow "
          "file does not name. A workflow can write comments and delete artifacts, so look at that change too.\n"
          in result.summary)
    report.check("another workflow file is no part of the check, and is named with a reason", ok, f"{result!r} "
                 f"{result.summary}")
    path = ".github/actions/mine/action.yml"
    result = project.check(project.pull_event(project.pull(edit=lambda: (
        (project.repo/path).parent.mkdir(parents=True), (project.repo/path).write_text("name: Mine\n"))), 412))
    found = gate_report(result)["action"]
    ok = (found["changes_check"] == ["another file under .github"] and found["changes_check_files"] == [path]
          and itself in result.summary.splitlines()[0]
          and f"\n- This pull request changes {diff_link(path)}. Look at that change first: it" in result.summary)
    report.check("an action that the workflow file uses is a part of it", ok, f"{result!r} {found} {result.summary}")
    # A file of check-files, the program that the command runs, one beside it, and one that the command only names. None
    # of them is a part of the check itself.
    evals, judges = project.repo/"evals", project.repo/"judges"
    run_eval, notes = evals/"run_eval.py", project.repo/"notes.txt"
    same = "## TallyLock release check: passed, no clear change"
    may = f"{same}, but this pull request may change the test itself."
    for run_id, path, edit, asked in (
            (408, "judges/grader.py", lambda: (judges.mkdir(), (judges/"grader.py").write_text("# new\n")),
             {"check-files": "judges/grader.py\ngone/*.py"}),
            (409, "evals/run_eval.py", lambda: run_eval.write_text(f"{run_eval.read_text()}\n"), {}),
            (411, "evals/helper.py", lambda: (evals/"helper.py").write_text("# new\n"), {})):
        result = project.check(project.pull_event(project.pull(edit=edit), run_id), asked)
        found = gate_report(result)["action"]
        lost = "\n- No file matches `gone/*.py` of the input check-files, so a change there would not show.\n"
        ok = (result.code == 0 and result.summary.splitlines()[0] == may
              and f"\n- This pull request changes {diff_link(path)}, which can be a part of the test. If the test got "
              "easier there, the numbers cannot show it. Look at that change before you merge.\n" in result.summary
              and (lost in result.summary) == bool(asked) and found["may_change_test"] == [path]
              and "changes_check" not in found)
        report.check(f"{path} can be a part of the test: the first line says so, and the summary links to it", ok,
                     f"{result!r} {found} {result.summary}")
    shell = ["sh", "-c", 'cat notes.txt; exec "$0" evals/run_eval.py --seed "$1"', "python3", "{seed}"]
    result = project.check(project.pull_event(project.pull(edit=lambda: notes.write_text("one\n")), 410),
                           {"command": json.dumps(shell)})
    named = f"This pull request changes {diff_link('notes.txt')}, which the check's command names: look at that change."
    ok = (result.code == 0 and result.summary.splitlines()[0] == f"{same}." and f"\n- {named}" in result.summary
          and "may_change_test" not in gate_report(result)["action"])
    report.check("another file that the command names is named in the summary, and the first line stays", ok,
                 f"{result!r} {result.summary}")
    # A command that shows no file of the repository, as npm run eval does not.
    hidden = {"command": json.dumps(["sh", "-c", 'exec python3 "$(ls evals/run_*.py)" --seed "$0"', "{seed}"])}
    unseen, told = "Neither `command` nor `check-files` shows a file of your test in this repository.", told_by(project)

    def changed(run_id, more):
        pull = project.pull(edit=lambda: run_eval.write_text(f"{run_eval.read_text()}\n"))
        result, line, body = told(pull, run_id, {**hidden, **more}, more)
        said = [result.summary.count(f"\n- {unseen}"), result.log.count(unseen.replace("`", "")), body.count(unseen)]
        return result, line, body, said
    result, line, body, said = changed(412, {})
    report.check("a command that shows no file: one line in the log and one in the summary say that a changed test can "
                 "go unnoticed, and the comment does not", result.code == 0 and line == f"{same}." and said == [1, 1, 0]
                 and not any(line.startswith("::warning ") for line in h.commands(result.log)),
                 f"{result!r} {line} {said} {result.log[-1500:]} {result.summary} {body}")
    result, line, body, said = changed(413, {"check-files": "evals/run_eval.py"})
    report.check("check-files closes that gap", result.code == 0 and line == may and said == [0, 0, 0]
                 and f"changes {diff_link('evals/run_eval.py')}, which can" in body,
                 f"{result!r} {line} {said} {result.log[-1500:]} {result.summary} {body}")
    moved = project.repo/"evals"/"lock.json"
    result = project.check(project.pull_event(project.pull(edit=lambda: moved.rename(moved.with_name("old.json"))),
                                              407))
    report.check("a lock that was renamed away is named", "the lock" in project.kept_state("check", 407)["changed"],
                 repr(result))

    # A baseline file is read where the pull request starts, not where it ends.
    weak_file, good_file = project.base/"weak.json", project.base/"good.json"
    result = project.check(project.push_event(403), {"baseline": "none"})
    shutil.copyfile(result.outputs["receipt"], good_file)
    result = project.check(project.push_event(404), {"baseline": "none"}, env={"FIXTURE_FAIL": json.dumps(SIX)})
    shutil.copyfile(result.outputs["receipt"], weak_file)
    target = project.repo/"baseline.tallylock.json"
    project.commit("a baseline file", edit=lambda: shutil.copyfile(good_file, target))
    topic = project.pull(edit=lambda: shutil.copyfile(weak_file, target), fail=SIX)
    result = project.check(project.pull_event(topic, 405), {"baseline": "file:baseline.tallylock.json"})
    found = gate_report(result)
    ok = (result.code == 3 and "claim_worse" in reasons(result) and found["baseline"]["head"] == base
          and "the baseline file" in found["action"]["changes_check"])
    report.check("a pull request cannot bring its own baseline file", ok, f"{result!r} {reasons(result)}")


def forged(report, venv):
    """The store binds a gate report to its own run (A-2)."""
    project = pulls.Project(WORK, "forged", venv)
    h.sh(["git", "push", "-q", f"file://{project.bare}", "main:refs/heads/dev"], cwd=project.repo)
    h.sh(["git", "branch", "-q", "dev"], cwd=project.repo)
    for case, change in (("another ref", {"ref": "refs/heads/main"}), ("another run", {"run_id": "7"}),
                         ("another event", {"event": "schedule"}), ("another repository", {"repository": "a/b"})):
        github = project.push_event(200, ref="refs/heads/dev")
        project.check(github, STORED)
        path = project.base/"artifacts-200"/"tallylock-release-ledger"/"gate"/"tallylock-release-gate.json"
        value = json.loads(path.read_text())
        value["context"].update(change)
        path.write_text(json.dumps(value))
        store = project.store(github)
        report.check(f"store refuses a gate report that names {case}", store.failed
                     and "not from this workflow run and commit" in store.log, repr(store))
    github = project.push_event(201, ref="refs/heads/dev")
    project.check(github, STORED)
    project.commit("a commit the check did not run at")
    store = project.store({**github, "GITHUB_SHA": h.sh(["git", "rev-parse", "main"], cwd=project.repo)})
    report.check("store refuses a plan recorded at another commit than the pushed one", store.failed
                 and "not from this workflow run and commit" in store.log, repr(store))
    nothing = project.store(project.push_event(202, ref="refs/heads/dev"))
    report.check("store has nothing to do for a run without a plan, as in v1", not nothing.failed
                 and "Nothing to store" in nothing.summary, repr(nothing))
    refs = h.sh(["git", "for-each-ref", "--format=%(refname)"], cwd=project.bare)
    report.check("nothing of that reached the store", pulls.BRANCH not in refs, refs)
    github = project.push_event(203, ref="refs/heads/dev")
    project.check(github, STORED)
    plan = next((project.base/"artifacts-203"/"tallylock-release-ledger"/"plans").iterdir())
    (plan/"gates").mkdir()
    shutil.copyfile(project.base/"artifacts-203"/"tallylock-release"/"tallylock-release-gate.json",
                    plan/"gates"/"1-1-release.json")
    store = project.store(github)
    names = h.sh(["git", "ls-tree", "--name-only", f"{BRANCH}:.tallylock/plans/{plan.name}/gates"],
                 cwd=project.bare).split()
    report.check("a gates folder in the artifact is left out of the store", not store.failed
                 and names == ["203-1-release.json"], f"{store!r} {names}")


def history(report, venv):
    """S-2 from git's own differences, for the runs that use the store: releases."""
    project = pulls.Project(WORK, "history", venv)
    first_run = project.push_event(300)
    project.check(first_run, STORED)
    project.store(first_run)
    tip = project.tip()
    project.commit("a later commit")

    def release(run_id):
        return project.check(project.push_event(run_id), STORED)

    def first(folder, pattern):
        return next(iter(sorted(folder.glob(pattern))))

    def append_half(folder):
        path = first(folder, "*/ledger.jsonl")
        path.write_bytes(path.read_bytes()[:-1] + b" \n")

    def link(folder):
        (first(folder, "*")/"gates"/"1-1-other.json").symlink_to("/etc/passwd")

    def named(name):
        return lambda folder: shutil.copyfile(first(folder, "*/gates/*"), first(folder, "*")/"gates"/name)

    cases = (("a changed ledger line", append_half),
             ("a gate report with a zero before the run", named("0300-1-release.json")),
             ("a gate report with a zero before the attempt", named("300-01-release.json")),
             ("a gate report with more in its name", named("300-1-release.json.json")),
             ("a gate report of a gate that cannot be", named("300-1-Other.json")),
             ("a gate report without an attempt", named("300-release.json")),
             ("a deleted attempt file", lambda folder: first(folder, "*/attempts/run-1/records.jsonl").unlink()),
             ("a changed gate report", lambda folder: first(folder, "*/gates/*").write_text("{}")),
             ("a removed plan", lambda folder: shutil.rmtree(first(folder, "*"))),
             ("an added symbolic link", link),
             ("an added .gitattributes that hides files",
              lambda folder: (folder.parent.parent/".gitattributes").write_text("* export-ignore\n")),
             ("a file beside the plans", lambda folder: (folder/"notes.txt").write_text("x")))
    for case, edit in cases:
        project.edit_store(edit)
        result = release(301)
        report.check(f"the store history check refuses {case}", result.code == 3
                     and result.outputs["reasons"] == "ledger_store_rewritten", f"{result!r} {result.log[-400:]}")
        # And the rewrite stays visible after a commit that puts the files back.
        project.put_back(tip)
    project.edit_store(lambda folder: shutil.rmtree(first(folder, "*")))
    removed = project.tip()
    restored = h.sh(["git", "commit-tree", f"{tip}^{{tree}}", "-p", removed, "-m", "put the plan back"],
                    cwd=project.bare)
    project.put_back(restored)
    result = release(302)
    report.check("a rewrite that a later commit undoes is still refused", result.code == 3
                 and result.outputs["reasons"] == "ledger_store_rewritten", repr(result))
    for case, parents in (("a merge that hides one", (tip, removed)), ("one that hides it as the first parent",
                                                                       (removed, tip))):
        merged = h.sh(["git", "commit-tree", f"{tip}^{{tree}}", *(item for sha in parents for item in ("-p", sha)),
                       "-m", "merge -s ours"], cwd=project.bare)
        project.put_back(merged)
        result = release(306)
        report.check(f"{case} is refused: the store has no merge commits", result.code == 3
                     and result.outputs["reasons"] == "ledger_store_rewritten" and "merge commit" in result.log,
                     repr(result))
    # Plans of other commits are copied into the working tree: they count in the claim line. One that cannot be read
    # goes to TallyLock, which refuses it.
    project.put_back(tip)
    result = release(304)
    report.check("a stored plan of another commit counts in the claim line", result.code == 0
                 and " of 2 in repo)" in result.outputs["claim-set"], f"{result!r} {result.outputs.get('claim-set')}")

    def unreadable(folder):
        (folder/("ab" * 32)).mkdir()
        (folder/("ab" * 32)/"manifest.json").write_text("{}")
    project.edit_store(unreadable)
    result = release(305)
    report.check("a stored plan that cannot be read blocks", result.code == 3
                 and result.outputs["reasons"] == "ledger_conflict", f"{result!r} {result.log[-500:]}")
    # 400 more store commits cost a fraction of a second.
    project.put_back(tip)
    parent = tip
    for number in range(400):
        parent = h.sh(["git", "commit-tree", f"{tip}^{{tree}}", "-p", parent, "-m", f"empty {number}"],
                      cwd=project.bare)
    project.put_back(parent)
    started = time.monotonic()
    result = release(303)
    line = next((line for line in result.log.splitlines() if line.startswith("History check: 401 ")), "")
    seconds = float(line.split(" in ")[1].split(" ")[0]) if line else 99
    report.check("400 more store commits are checked in under 3 seconds", result.code == 0 and seconds < 3,
                 f"{result!r} [{line}] {time.monotonic() - started:.1f} s")


def anchor(report, venv):
    """A-2: the last release is a second baseline, so slow drift across merges shows."""
    project = pulls.Project(WORK, "anchor", venv)
    project.commit("no flaky case", flaky=[])
    env = {"MOCK_GH_IMMUTABLE_ON_PUBLISH": "true"}
    h.sh(["git", "tag", "v1.0.0"], cwd=project.repo)
    h.sh(["git", "push", "-q", f"file://{project.bare}", "v1.0.0"], cwd=project.repo)
    github = project.push_event(400, ref="refs/tags/v1.0.0")
    check = project.check(github, {"baseline": "release"}, env)
    store = project.store(github)
    release = project.job("attach", 400, 1, github, env).run(
        "attach/action.yml", project.base, {"store-tip": store.outputs.get("tip", ""), **pulls.OFF})
    report.check("a release under the noise rule: check, store and attach pass", check.code == 0 and release.code == 0,
                 f"{check!r} {release!r} {release.log[-600:]}")
    # Each merge loses one case. No step is worse by more than noise, and the sum is.
    project.commit("drift, step one", fail=["case-10"])
    project.record(410)
    drift = project.pull(fail=["case-10", "case-11"])
    result = project.check(project.pull_event(drift, 411))
    found = gate_report(result)
    ok = (result.code == 3 and result.outputs["pass-rate"] != "worse"
          and reasons(result).get("anchor_claim_worse") == "block" and found["anchor"]["tag"] == "v1.0.0")
    report.check("slow drift blocks against the last release", ok, f"{result!r} {reasons(result)}")

    # When main itself is worse than the release, a pull request that is no worse than main is not the cause.
    released, told = h.sh(["git", "rev-parse", "v1.0.0"], cwd=project.repo), told_by(project)
    worse = project.commit("six cases break on main", fail=SIX)
    project.record(412)
    result, line, body = told(project.pull(edit=lambda: (project.repo/"notes.txt").write_text("on top of that\n")), 413)
    page = f"{h.SERVER}/owner/demo/compare/{released}...{worse}"
    report.check("main was worse than the release already: a pull request that changes nothing passes, and the first "
                 "line says so", result.code == 0 and reasons(result).get("anchor_claim_worse") == "warn"
                 and "blocked" not in line and body.startswith(
                     "### TallyLock: no clear change, so this check is green, but still worse than release `v1.0.0`, "
                     "as `main` already was\n"), f"{result!r} {reasons(result)} {line} {body}")
    report.check("the comment has the numbers of all three and links to what changed on main since the release",
                 "`main` was already worse than release `v1.0.0` before this pull request" in body
                 and f"[what changed on `main` since commit {released[:8]}]({page})" in body, body)
    result, line, body = told(project.pull(fail=[*SIX, *(f"case-{number}" for number in range(20, 26))]), 414)
    report.check("one that is worse than main is red as always", result.code == 3 and result.outputs["reasons"].split()[
        0] == "claim_worse" and body.startswith("### TallyLock: worse, so this check is red")
        and "already was" not in body.split("\n")[0], f"{result!r} {reasons(result)} {body}")

    # A new lock on main: the last release cannot be compared, and that must not block every pull request.
    project.commit("a new lock", edit=lambda: project.make_lock("noise set, second"), fail=[])
    project.record(420)
    topic = project.pull(edit=lambda: (project.repo/"notes.txt").write_text("after the new lock\n"))
    result = project.check(project.pull_event(topic, 421))
    ok = (result.code == 0 and "The last release could not be compared with this commit" in result.summary
          and gate_report(result)["anchor"] is None)
    report.check("a last release with another lock is left out, and the summary says so", ok,
                 f"{result!r} {reasons(result)}")
    result = project.check(project.pull_event(topic, 422), {"anchor-baseline": "release:v1.0.0"})
    report.check("the same release named in anchor-baseline blocks", result.code == 3
                 and "anchor_lock_changed" in reasons(result), f"{result!r} {reasons(result)}")

    # Nor can the next release be compared with it. When that one is out, it is the anchor.
    h.sh(["git", "tag", "v1.1.0"], cwd=project.repo)
    h.sh(["git", "push", "-q", f"file://{project.bare}", "v1.1.0"], cwd=project.repo)
    github = project.push_event(430, ref="refs/tags/v1.1.0")
    result = project.check(github, {"baseline": "release"}, env)
    one = re.search("--on-lock-change (accept:[0-9a-f]{64}), which accepts this lock and no other", result.summary)
    report.check("the first release with a new lock blocks, and the summary has the value that accepts it", one
                 and result.code == 3 and result.outputs["reasons"] == "lock_changed",
                 f"{result!r} {reasons(result)} {result.summary}")
    accept = {"on-lock-change": one.group(1) if one else "accept"}
    github = project.push_event(431, ref="refs/tags/v1.1.0")
    check = project.check(github, {"baseline": "release", **accept}, env)
    store = project.store(github)
    release = project.job("attach", 431, 1, github, env).run(
        "attach/action.yml", project.base, {"store-tip": store.outputs.get("tip", ""), **pulls.OFF, **accept})
    report.check("with that value in check and attach it is published", check.code == 0
                 and reasons(check).get("lock_changed") == "warn" and release.code == 0,
                 f"{check!r} {release!r} {release.log[-600:]}")
    result = project.check(project.pull_event(topic, 432))
    report.check("and then it is the anchor", result.code == 0
                 and (gate_report(result)["anchor"] or {}).get("tag") == "v1.1.0"
                 and "could not be compared with this commit" not in result.summary, f"{result!r} {reasons(result)}")

    def more():
        names = project.repo/"evals"/"names.json"
        names.write_text(json.dumps([*json.loads(names.read_text()), "case-31"]))
        project.make_lock("noise set, second")
    result = project.check(project.pull_event(project.pull(edit=more), 433))
    report.check("a new case does not change that", result.code == 0
                 and (gate_report(result)["anchor"] or {}).get("tag") == "v1.1.0"
                 and "could not be compared with this commit" not in result.summary, f"{result!r} {reasons(result)}")


def both_steps(check="", comment=""):
    """The workflow file with a comment step, as a reader has it, and one more line in either step."""
    lines = [f"          {line}\n" if line else "" for line in (check, comment)]
    return f"""{pulls.ASKS}          require-timestamp: false
{lines[0]}  comment:
    needs: check
    steps:
      - uses: TriplePassLabs/tallylock-action/comment@v2
        with:
          lock: evals/lock.json
          baseline: branch
          require-timestamp: false
{lines[1]}          check-result: ${{{{ needs.check.result }}}}
"""


def told_by(project):
    """A function for the check and the comment of one run: the result, its first line, and the comment as a reader sees
    it, without backslashes. other is what the comment job gets when that is not the same."""
    def told(pull, run_id, inputs=None, other=None):
        event = project.pull_event(pull, run_id)
        project.head(pull)
        result = project.check(event, inputs)
        (project.gh/"comments.json").unlink(missing_ok=True)
        project.comment(event, inputs if other is None else other, env={"GITHUB_JOB": "comment"})
        body = (project.comments() or [{"body": "\n\n\n"}])[-1]["body"].split("\n", 3)[3]
        return result, (result.summary.splitlines() or [""])[0], body.replace("\\", "")
    return told


def lock_block(results, own):
    """What the comment has for a new lock: two commands with the version that ran, and the paragraph behind them."""
    version = h.requirements()[-1].stem.removeprefix("tallylock-")
    return (f"run your eval once, write a new lock with these commands, and commit it in this pull request:\n\n```sh\n"
            f"pipx install --force 'tallylock=={version}'\ntallylock lock new --replace --profile "
            f"'deepeval-test-run-v1' --cases-from '{results}' --name 'noise set' --pass-rule 'PASS_RULE_FILE' --out "
            f"'evals/lock.json'\n```\n\nPut your own {own} The second command says which cases are gone and which are "
            "new. Look at those that are gone: after a run that stopped halfway, a new lock would lose the rest. "
            "Without pipx, `uv tool install` works as well, or `pip install` in a virtual environment.\n\n")


def added(report, venv):
    """The README's "When your cases change", new cases: the old ones are compared at once."""
    project = pulls.Project(WORK, "added", venv)
    note, names, told = project.repo/"notes.txt", project.repo/"evals"/"names.json", told_by(project)
    more = [*json.loads(names.read_text()), "case-31", "case-32"]
    start = project.commit("the workflow", edit=project.workflow)
    project.record(800)

    def lock():
        names.write_text(json.dumps(more))
        project.make_lock()

    result, line, body = told(project.pull(edit=lambda: names.write_text(json.dumps(more))), 801)
    page = f"{h.SERVER}/owner/demo/actions/runs/801/attempts/1"
    paste, last = "\n\nTo count the 2 cases that are not in the lock, {}", "2 new cases are not in the lock"
    report.check("new cases and the old lock: the old cases are compared, and a warning counts the new ones",
                 result.code == 0 and line == "## TallyLock release check: passed, no clear change, but this pull "
                 "request may change the test itself."
                 and reasons(result).get("cases_not_locked") == "warn" and "with 30 cases each." in body
                 and body.startswith("### TallyLock: no clear change, so "
                 f"this check is green, but this pull request may change the test itself, and {last}\n"),
                 f"{result!r} {result.summary} {body}")
    report.check("and the comment names them and says how to count them, and so does the job summary", "- Warning: 2 "
                 "cases in the results are not in the lock, so they were not compared: `case-31` and `case-32`.\n"
                 in body
                 and "so they were not compared: `case-31` and `case-32`. To count them" in result.summary
                 and gate_report(result)["action"]["runs"] == {"not_locked": {
                     "count": 2, "cases": ["case-31", "case-32"]}} and page not in body.split("<details>")[0]
                 and "case-31" in result.log and "case-32" in result.log and paste.format(lock_block(
                     "RESULTS_FILE", "values in place of `RESULTS_FILE` and `PASS_RULE_FILE`.")) in body,
                 f"{result.log[-1500:]} {body}")
    result, line, body = told(project.pull(edit=lambda: (names.write_text(json.dumps(more)), project.workflow(
        both_steps(f"import: {h.IMPORT}")))), 807)
    report.check("with a workflow file that shows both steps the command names the results file too", result.code == 0
                 and paste.format(lock_block(h.IMPORT.split(":")[1], "value in place of `PASS_RULE_FILE`.")) in body
                 and body.startswith("### TallyLock: no clear change, so this check is green, but this pull request "
                                     f"changes the check itself, and {last}\n"), f"{result!r} {body}")
    result, line, body = told(project.pull(edit=lock), 802)
    report.check("new cases and a new lock: the old cases are compared at once, and the new ones are counted",
                 result.code == 0 and result.outputs["pass-rate"] == "not_worse"
                 and reasons(result).get("cases_added") == "note" and "lock_changed" not in reasons(result)
                 and line == "## TallyLock release check: passed, no clear change, but this pull request changes the "
                 "check itself."
                 and "with 30 cases each." in body and last not in body and "lock new" not in body,
                 f"{result!r} {reasons(result)} {result.summary[:900]} {body}")
    result, line, body = told(project.pull(edit=lock, fail=SIX), 803)
    report.check("and a drop beside them is found", result.code == 3 and result.outputs["pass-rate"] == "worse"
                 and body.startswith("### TallyLock: worse, so this check is red, and this pull request changes the "
                                     "check itself\n"), f"{result!r} {body}")
    # It is merged. A pull request that is checked before the run of main is done has the older baseline.
    merged = project.commit("two more cases, and their lock", edit=lock)
    other = project.pull(edit=lambda: note.write_text("another change\n"))
    result, line, body = told(other, 804)
    report.check("the next pull request need not wait for main's run", result.code == 0 and body.startswith(
        "### TallyLock: no clear change, so this check is green, but it was compared with an older run of `main`, and "
        "the test itself may have changed since then\n\n`evals/lock.json` and `evals/names.json` changed after the "
        "baseline, outside this pull request. So the two sides may not have had the same test.\n\n")
        and "with 30 cases each." in body and "may_change_test" not in gate_report(result)["action"],
        f"{result!r} {gate_report(result)['action']} {body}")
    state = gate_report(project.record(805))["action"]["branch_state"]
    report.check("main's first run with the new lock is compared with the one before it",
                 state == {"state": "fine", "commit": start}, str(state))
    result, line, body = told(other, 806)
    report.check("and then every case counts", result.code == 0 and result.outputs["baseline-commit"] == merged
                 and "with 32 cases each." in body and "cases_added" not in reasons(result), f"{result!r} {body}")


def removed(report, venv):
    """The same section, a case less: nothing is compared, a person decides, and then main's run starts afresh."""
    project = pulls.Project(WORK, "removed", venv)
    note, names, told = project.repo/"notes.txt", project.repo/"evals"/"names.json", told_by(project)
    accept, before = {"on-lock-change": "accept"}, json.loads(names.read_text())
    start = project.commit("the workflow", edit=project.workflow)
    project.record(820)

    def lock():
        names.write_text(json.dumps(before[:-1]))
        project.make_lock()

    result, line, body = told(project.pull(edit=lambda: names.write_text(json.dumps(before[:-6]))), 821)
    report.check("cases that the lock names and the results do not hold count as not passed, and are told from cases "
                 "that failed", result.code == 3 and result.outputs["pass-rate"] == "worse" and all(
                     text.count(f"6 cases have no result {when}. {ask}") == text.count(
                         f"- `case-30`: no result {when}\n") == 1 for text, when, ask in (
                             (result.summary.replace("\\", ""), "in any candidate run", "Were they taken out of the "
                              "eval? Then write a new lock, but first check whether anything else got worse: a new "
                              "lock would hide it."),
                             (body, "now", "Did you take them out on purpose? Then look first whether anything else "
                              "got worse, because a new lock would hide that. After that, " + lock_block(
                                  "RESULTS_FILE", "values in place of `RESULTS_FILE` and `PASS_RULE_FILE`.")))),
                 f"{result!r} {result.summary[:900]} {body}")
    ours = "and this pull request changes the check itself"
    changed = f"not compared, {ours}"
    gone = "The lock changed since the baseline (1 case is gone), so nothing was compared."
    named = "Case that is gone since the baseline (1):\n"
    decide = f"{gone} That can hide a drop, so a person has to decide."
    stays = ("The line can stay in the file: it accepts this lock only, also later. Or let somebody who may bypass the "
             "check merge it. The next run of the base branch then records the new baseline.\n")
    steps, jobs = "in the step of this check and in the step of its comment", (
        "in the jobs `check` and `comment` of `.github/workflows/tallylock.yml`")

    def once(result, body):
        """Whether the summary and the comment say what changed, and name the case once."""
        return all(text.count(gone) == text.count(named) == text.count("- `case-30`\n") == 1 for text in (
            result.summary.replace("\\", ""), body))
    pull = project.pull(edit=lock)
    result, line, body = told(pull, 822)
    digest = (re.findall("^on-lock-change: accept:([0-9a-f]{64})$", body, re.M) or ["none"])[0]
    one, option = {"on-lock-change": f"accept:{digest}"}, f"on-lock-change: accept:{digest}"

    def advice(how, start=""):
        """What the comment says to accept this lock."""
        return (f"{start}If the change of the lock is meant, accept this lock and no other. For that, {how}:\n\n```yaml"
                f"\n{option}\n```\n\n{stays}")
    report.check("a lock without one of them blocks: the first line says not compared, the comment says what changed, "
                 "which case is gone and what to do", result.code == 3 and result.outputs["reasons"] == "lock_changed"
                 and line == f"## TallyLock release check: blocked, {changed}." and once(result, body)
                 and body.startswith(f"### TallyLock: not compared, so this check is red, {ours}\n")
                 and f"{decide}\n" in body and advice(f"add this line under `with:` {steps}") in body
                 and f"{decide} If the pull request is meant to change the lock, set {option}, which accepts this lock "
                 "and no other, or let somebody who may bypass the check merge it." in result.summary.replace("\\", "")
                 and f"lock {digest[:8]};" in result.summary, f"{result!r} {result.summary[:900]} {body}")
    result, line, body = told(pull, 823, accept)
    report.check("on-lock-change: accept in both jobs lets it pass, and the first line still says it", result.code == 0
                 and reasons(result).get("lock_changed") == "warn"
                 and line == f"## TallyLock release check: passed, {changed.replace(', and', ', but')}."
                 and once(result, body)
                 and body.startswith(f"### TallyLock: not compared, but this check is green, {ours}\n")
                 and "If the change" not in body
                 and "\n\nLooser than the default: `on-lock-change: accept`.\n\n" in body,
                 f"{result!r} {result.summary[:900]} {body}")
    result, line, body = told(pull, 824, accept, {})
    report.check("accept in the check alone: the comment does not agree", result.code == 0 and body.startswith(
        f"### TallyLock: not compared, but this check is green, {ours}\n\nThis pull request changes "
        f"{diff_link('evals/lock.json', 'the lock')}. Look at that change first: it decides what this check can say."
        "\n\nThe check job passed, but the same comparison, "),
        f"{result!r} {body}")

    # The same with the line for this one lock, in a workflow file that shows both steps.
    def set_in(check="", comment=""):
        return project.pull(edit=lambda: (lock(), project.workflow(both_steps(check, comment))))
    result, line, body = told(set_in(option, option), 833, one)
    report.check("the line of the comment in both steps lets this lock pass", result.code == 0
                 and reasons(result).get("lock_changed") == "warn" and once(result, body) and all(
                     f"{gone} The option on-lock-change accepts this lock.\n" in text for text in (
                         result.summary.replace("\\", ""), body)) and "If the change" not in body and body.startswith(
                     f"### TallyLock: not compared, but this check is green, {ours}\n"),
                 f"{result!r} {result.summary[:900]} {body}")
    result, line, body = told(set_in(option), 834, one, {})
    report.check("the line in the check alone: the comment names it, and where it goes", result.code == 0
                 and f"does not. The check ran with `on-lock-change: accept:{digest[:8]}...`, and this comment step "
                 "did not. Add the line there too.\n" in body and advice(
                     f"put this line, in place of an old one, under `with:` {jobs}") in body, f"{result!r} {body}")
    wrong = f"on-lock-change: accept:{'9' * 64}"
    result, line, body = told(set_in(wrong, wrong), 835, dict([wrong.split(": ")]))
    report.check("the line of another lock in both steps: it blocks, and the comment says which line to change",
                 result.code == 3 and result.outputs["reasons"] == "lock_changed" and advice(
                     f"change the line with `on-lock-change` {jobs} to this one",
                     "The option on-lock-change accepts another lock than this one. ") in body, f"{result!r} {body}")

    # It is merged. Until the run of main with the new lock is done, the nearest baseline has the old one.
    merged = project.commit("a case less, and the new lock", edit=lambda: (
        lock(), project.workflow(both_steps(option, option))))
    other = project.pull(edit=lambda: note.write_text("another change\n"))
    said = OLD_LOCK
    for run_id, inputs, codes in ((825, None, "lock_changed baseline_old_lock"), (826, accept, "baseline_old_lock"),
                                  (836, one, "baseline_old_lock")):
        result, line, body = told(other, run_id, inputs)
        report.check("a pull request that leaves the lock alone waits for that run" + (
            f", also with {inputs['on-lock-change'][:15]}" if inputs else ""), result.code == 3
            and result.outputs["reasons"] == codes and body.startswith(
                "### TallyLock: not compared, so this check is red\n")
            and body.splitlines()[2] == f"- Fails the check: {said}"
            and result.summary.splitlines()[2] == f"- Blocked: `baseline_old_lock`. {said}",
            f"{result!r} {result.summary[:900]} {body}")
        report.check("and it is told nothing else to do, but which case is gone", once(result, body) and all(
            text.count(f"{gone}\n") == 1 for text in (result.summary.replace("\\", ""), body))
            and "If the change" not in body, f"{result.summary[:1200]} {body}")
    # A lock that the workflow makes from another file is no part of the difference, but the option is, when it is set.
    for run_id, what, edit in ((827, "changes the lock itself", lambda: project.make_lock("noise set, second")),
                               (832, "sets the option in the workflow", lambda: project.workflow(f"{pulls.ASKS}\n"))):
        result, line, body = told(project.pull(edit=edit), run_id, accept)
        report.check(f"one that {what} does not wait", result.code == 0
                     and "baseline_old_lock" not in result.summary + body, f"{result!r} {body}")

    # The merged workflow file still has the line for this lock.
    first = project.record(828, inputs=one)
    report.check("main's first run with the new lock says so, and not that it is as good as the one before it",
                 first.code == 0 and gate_report(first)["action"]["branch_state"] == {"state": "first", "commit": None}
                 and f"The lock changed since this branch's baseline before it, at commit {start[:8]}, so this run was "
                 "not compared with that one. It is the first baseline since that change." in first.summary
                 and "not clearly worse" not in first.summary, f"{first!r} {first.summary[-900:]}")
    result, line, body = told(other, 829, one)
    report.check("then the same pull request is compared", result.code == 0
                 and line == "## TallyLock release check: passed, no clear change." and "with 29 cases each." in body
                 and body.startswith("### TallyLock: no clear change, so this check is green\n"), f"{result!r} {body}")
    again = project.again(828)
    result, line, body = told(other, 830)
    report.check("a second attempt of that run is a first baseline too, and the first line says by hand",
                 gate_report(again)["action"]["branch_state"]["state"] == "first" and result.code == 0 and line
                 == "## TallyLock release check: passed, no clear change, but it was compared with a run of `main` "
                    "that was started by hand.", f"{again!r} {result!r} {line}")
    project.commit("the next change", edit=lambda: note.write_text("the next change\n"))
    state = gate_report(project.record(831))["action"]["branch_state"]
    report.check("and the next run of main is compared with it", state == {"state": "fine", "commit": merged},
                 str(state))


def stamps(report, _):
    """Timestamps with the action's own defaults. TallyLock's two services are on this machine here (services.py)."""
    here = services.Services(WORK/"services")
    project = pulls.Project(WORK, "stamps", here.venv)
    note = project.repo/"notes.txt"
    project.commit("the workflow", edit=project.workflow)
    defaults, _ = h.parse_action(h.ROOT/"action.yml")
    usual = {key: defaults[key] for key in ("tsa", "tsa-urls", "anchor", "require-timestamp")}
    silent = "No timestamp service gave a usable answer in time, so this receipt file has no checked timestamp. " \
             "That does not block here. Only a release needs one."
    nobody = "No timestamp service could be asked, so this receipt file has no checked timestamp."
    once = ["127.0.0.1", "localhost"]

    def check(github, given=None):
        """One check with these defaults: its result, who was asked, the gate's word for the timestamp, and seconds."""
        here.asked.clear()
        started = time.monotonic()
        result = project.check(github, {**usual, **(given or {})})
        return result, sorted(here.asked), gate_report(result)["candidate"]["time"], time.monotonic() - started

    main, pull = project.push_event, project.pull(edit=lambda: note.write_text("a change\n"))
    queued = project.pull(edit=lambda: note.write_text("in the queue\n")).head
    project.head(pull)
    events = (("a run of main", main), ("a pull request", lambda run_id: project.pull_event(pull, run_id)),
              ("a merge queue", lambda run_id: project.group_event(queued, run_id)))
    # Nobody answers. Only a release has to wait for that. The comment job has a TallyLock of its own, which does not
    # know the root of these services, so its receipts have no timestamp here.
    here.refuse = 1000
    for number, (case, event) in enumerate(events):
        result, asked, row, seconds = check(event(860 + number))
        report.check(f"{case} asks once when no service answers, goes on and says so", result.code == 0
                     and asked == once and row == "no_proof" and silent in result.summary
                     and nobody not in result.summary and "no_timestamp" not in reasons(result) and seconds < 60,
                     f"{result!r} {asked} {row} {seconds:.0f} s {reasons(result)} {result.summary[-900:]}")
    project.comment(project.pull_event(pull, 861), {"require-timestamp": usual["require-timestamp"]})
    body = project.comments()[-1]["body"]
    report.check("the comment says nothing of it", "no clear change, so this check is green" in body
                 and "timestamp" not in body,
                 body)
    result, asked, _, _ = check(project.pull_event(pull, 863), {"require-timestamp": "false"})
    report.check("require-timestamp: false passes without a word", result.code == 0 and asked == once
                 and silent not in result.summary and nobody not in result.summary,
                 f"{result!r} {asked} {result.summary[-900:]}")
    here.refuse = 0
    for number, (case, event) in enumerate(events):
        result, asked, row, _ = check(event(870 + number))
        report.check(f"{case} asks both services once and has a checked timestamp", result.code == 0 and asked == once
                     and row == "checked" and silent not in result.summary and nobody not in result.summary,
                     f"{result!r} {asked} {row} {result.summary[-900:]}")
    here.refuse = 1
    result, asked, row, _ = check(project.pull_event(pull, 873))
    report.check("one service of the two is enough", result.code == 0 and asked == once and row == "checked"
                 and silent not in result.summary, f"{result!r} {asked} {row} {result.summary[-900:]}")
    here.silent = {once[1]}
    result, asked, row, _ = check(project.pull_event(pull, 882))
    report.check("a silent service holds a check up for 10 seconds, and the other one's answer counts", result.code == 0
                 and asked == once and row == "checked" and len(here.waited) == 1 and 9 < here.waited[0] < 20,
                 f"{result!r} {asked} {row} {here.waited}")
    here.silent = set()
    here.refuse = 2
    result, asked, row, seconds = check(main(874), STORED)
    report.check("a release asks again after 10 seconds, and has its timestamp", result.code == 0
                 and asked == sorted(once*2) and row == "checked" and seconds > 10,
                 f"{result!r} {asked} {row} {seconds:.0f} s {result.summary[-900:]}")
    # Who is asked.
    result, asked, row, _ = check(project.pull_event(pull, 875), {"tsa-urls": here.urls[1]})
    report.check("tsa-urls names who is asked, once and not for every run", result.code == 0 and asked == once[1:]
                 and row == "checked", f"{result!r} {asked} {row} {result.summary[-900:]}")
    result, asked, row, _ = check(project.pull_event(pull, 876), {"tsa-urls": "\n".join([here.urls[1]]*2)})
    report.check("TallyLock refuses a list that names a service twice: nobody is asked, and the summary does not blame "
                 "the services", result.code == 0 and asked == [] and row == "no_proof" and nobody in result.summary
                 and silent not in result.summary, f"{result!r} {asked} {row} {result.summary[-900:]}")
    report.check("without anchor: true nothing goes to OpenTimestamps", here.calendars() == [], str(here.calendars()))
    result, asked, row, _ = check(project.pull_event(pull, 877), {"anchor": "true", "tsa-urls": here.urls[1]})
    report.check("with it the run itself asks the services in tsa-urls and the calendars, for each of the 3 runs",
                 result.code == 0 and set(asked) == set(once[1:]) and len(asked) >= 3 and row == "checked"
                 and here.calendars(), f"{result!r} {asked} {row} {here.calendars()}")
    here.refuse = 1000
    result, asked, row, _ = check(project.pull_event(pull, 881), {"anchor": "true"})
    report.check("then a pull request does not ask again: one request at most for each of the 3 runs and services",
                 result.code == 0 and set(asked) == set(once) and len(asked) <= 6 and row == "no_proof"
                 and silent in result.summary, f"{result!r} {asked} {row} {result.summary[-900:]}")
    group, event = project.group_event(queued, 878), project.pull_event(pull, 879)
    off = {"tsa": "false"}
    for case, github, given, code, blocks in (
            ("a merge queue needs no timestamp", group, off, 0, ""),
            ("nor does a pull request that is compared with releases", event, {**off, "baseline": "release"}, 0, ""),
            ("require-timestamp: true needs one everywhere", event, {**off, "require-timestamp": "true"}, 3,
             "no_timestamp"),
            ("a check without baseline: branch and outside a pull request needs one, as a release does",
             main(880), {**STORED, **off}, 3, "no_timestamp")):
        result, asked, _, _ = check(github, given)
        report.check(f"{case}, and tsa: false asks nobody", result.code == code and result.outputs["reasons"] == blocks
                     and asked == [] and silent not in result.summary and nobody not in result.summary
                     and gate_report(result)["policy"]["require_timestamp"] is bool(code),
                     f"{result!r} {asked} {result.summary}")
    # attach can take a tag by hand. With auto it would make a release without a timestamp from one of these runs.
    for case, github in (("a merge queue", group), ("a pull request", event)):
        refused = project.job("attach", github["GITHUB_RUN_ID"], 1, github).run(
            "attach/action.yml", project.base, {"require-timestamp": usual["require-timestamp"], "tag": "v1.0.0"})
        report.check(f"attach refuses {case}, also with a tag (exit 2)", refused.code == 2
                     and "attach never runs on pull request events." in refused.log
                     and not (project.gh/"releases.json").exists(), f"{refused!r} {refused.log[-600:]}")


def older(report, venv):
    """The TallyLock versions that this action still offers next to its newest one, with the action's own defaults. And
    an update of the action: the first pull request after it is compared with what the older version recorded."""
    defaults, made = h.parse_action(h.ROOT/"action.yml")[0], {}
    for path in h.requirements()[:-1]:
        version = path.stem.removeprefix("tallylock-")
        here = services.Services(WORK/f"older-{version}", version)
        project = pulls.Project(WORK, f"project-{version}", here.venv)
        usual = {**{key: defaults[key] for key in ("tsa", "tsa-urls", "anchor", "require-timestamp")},
                 "tallylock-version": version}
        project.commit("the workflow", edit=project.workflow)
        first = project.record(950, inputs=usual)
        pull = project.pull(edit=lambda: (project.repo/"notes.txt").write_text("a change\n"))
        here.asked.clear()
        result = project.check(project.pull_event(pull, 951), usual)
        report.check(f"TallyLock {version} records, compares and asks each service once", first.code == 0
                     and result.code == 0 and sorted(here.asked) == ["127.0.0.1", "localhost"]
                     and gate_report(result)["candidate"]["time"] == "checked"
                     and gate_report(result)["tallylock_version"] == version,
                     f"{first!r} {result!r} {here.asked} {gate_report(result)}")
        event = project.pull_event(project.pull(fail=SIX), 954)
        red, _ = project.check(event, usual), project.comment(event, {"tallylock-version": version})
        body = (project.comments() or [{"body": "\n\n\n"}])[-1]["body"].split("\n", 3)[3]
        report.check(f"the comment that is made with {version} begins and ends like every other", red.code == 3
                     and body.startswith("### TallyLock: worse, so this check is red\n\nThe pass rate fell ")
                     and "- `case-10`" in body and "\n\nTested on top of `main` at " in body and body.endswith(
                         "[What does this comment mean?](https://github.com/TriplePassLabs/tallylock-action/blob/v2/"
                         "COMMENT.md)\n"), f"{red!r} {body}")
        project.venv = venv
        fine, worse = project.check(project.pull_event(pull, 952)), project.check(
            project.pull_event(project.pull(fail=SIX), 953))
        report.check(f"the newest version compares with a baseline that {version} recorded", fine.code == 0
                     and fine.outputs["pass-rate"] == "not_worse" and worse.code == 3
                     and worse.outputs["reasons"] == "claim_worse", f"{fine!r} {worse!r}")
        made[version] = project, here, usual

    # How an eval gives a run that counts: up to 0.3.6 the gate does not say it, so the comment does. An eval may end
    # with 1 when cases fail. With a lock its results count all the same, so nothing is said of that.
    version = "0.3.6"
    project, here, usual = made[version]
    project.venv, ends = here.venv, json.dumps(["sh", "-c", f"{' '.join(h.COMMAND)}; exit 1"])
    said = ("Some of these runs failed, so they do not count. With a lock, a run counts when your eval wrote the file "
            "that `import` names. ")
    for run_id, name, values, inputs, times in (
            (955, "runs without results do not count", {"crash": True}, usual, 1),
            (956, "runs with results count, whatever the exit code", {"fail": SIX}, {**usual, "command": ends}, 0)):
        event = project.pull_event(project.pull(**values), run_id)
        red, _ = project.check(event, inputs), project.comment(event, {"tallylock-version": version})
        body = project.comments()[-1]["body"]
        report.check(f"with {version}, {name}, and the comment says so only of the first", red.code == 3
                     and body.count(f"\n\n{said}") == times and body.count("- `case-10`") == 1 - times,
                     f"{red!r} {body}")


def empty(report, venv):
    """Runs that no comparison can use. Main's own run is red and says what is wrong and how to give good ones, and so
    does the comment, with a link to the log of the job that failed."""
    project = pulls.Project(WORK, "empty", venv)
    base = project.commit("the workflow", edit=project.workflow)
    told, score = told_by(project), {**NO_LOCK, "score-direction": "higher"}
    for run_id, case, inputs, crash, why, hint, note, end in (
            (870, "no score", {**score, "command": json.dumps(h.COMMAND)}, False,
             "the command gave no score that TallyLock can read.", "Let your eval print its score on a line of its "
             "own, for example `tallylock: score=0.74`. A score is 0 or more.", "print it on a line of its own",
             "gave no score. The last lines of its output:\n    28 of 30 cases passed (seed 1)."),
            (872, "no results file", {}, True, "the results file `.latest_run_full.json` was missing.",
             "", "wrote the file that import names",
             "gave no results. The last lines of its error output:\n    the eval crashed"),
            (874, "a score, but exit code 1", {**score, "command": PLAIN["command"]}, True, "the command ended with "
             "exit code 1.", "An eval that prints its score must end with exit code 0, also when cases fail.",
             "must end with 0, also when", "failed. The last lines of its error output:\n    the eval crashed")):
        first = project.record(run_id, inputs=inputs, env={"FIXTURE_CRASH": "1"} if crash else None)
        said = h.commands(first.log)
        warned = [line for line in said if line.startswith("::warning ")]
        report.check(f"{case} on main: red, with the reason, and an annotation that says how to give one",
                     first.code == 3 and first.outputs["reasons"] == "no_results" and why in first.summary
                     and hint in first.summary and "Next: open the log of this check. " in first.summary
                     and len(warned) == 1 and note in warned[0] and "do not count" not in first.summary
                     and sum(line.startswith("::error ") for line in said) == 1, f"{first!r} {said} {first.summary}")
        last = first.log.rpartition("\nTallyLock release check: ")[2]
        report.check(f"{case} on main: the log ends with the reason and what a run printed last", re.fullmatch(
            r"blocked[a-z0-9, ]*\.\n- No run of this version gave results, [^\n]*\nRun 1 of 3 " + re.escape(end)
            + r"\n\n::[0-9a-f]{32}::\n::notice [^\n]*\n", last) is not None, last)
        result, line, body = told(project.pull(crash=crash), run_id + 1, inputs,
                                  inputs and {"score-direction": "higher"})
        runs = f"{h.SERVER}/owner/demo/actions/runs"
        log = f"{runs}/{run_id + 1}/job/{run_id + 1}0"
        repair = "Repair it and push again, or run the workflow again if it was an outage."
        # With the lock, the run without one before it still counts as the baseline.
        also = (f"[The check of `main` at {base[:8]}]({runs}/{run_id}) gave no results either, so the cause may not "
                "be in this pull request. If `main` is broken, it has to be repaired first. Then bring your branch up "
                "to date (merge `main` into it). Running this check again would only test the old `main` again.")
        start = ["### TallyLock: no results from any of the 3 runs, so this check is red", f"In 3 of 3 runs, {why}",
                 *filter(None, [hint, also if inputs else ""]),
                 f"Next: open [the log of this check]({log}). It says for each run what was wrong." + (
                     "" if inputs else f" {repair}")]
        report.check(f"{case} in a pull request: red, with the reason and a link to the log", result.code == 3
                     and body.startswith("\n\n".join([*start, ""])) and why in result.summary
                     and (also in result.summary) is bool(inputs) is (repair not in result.summary),
                     f"{result!r} {result.summary} {body}")
    first = project.record(876)
    report.check("runs that count give no such warning", first.outputs["verdict"] == "recorded" and not any(
        line.startswith("::warning ") for line in h.commands(first.log)) and "do not count" not in first.summary,
        f"{first!r} {first.summary[-900:]}")


EVERY_OPTION = {"on-no-baseline": "pass", "max-failed-runs": "5", "on-lock-change": "accept", "on-unclear": "warn",
                "on-tolerance-widen": "accept", "min-detectable": "0.5", "allow-dirty": "true",
                "allow-unknown": "pass_rate,cost,interventions"}
NO_RUN = "### TallyLock: `main` has no usable results, so this check is red"


def dead(report, venv):
    """An eval that dies on main. Its own run is red and no baseline, and nothing makes a pull request green that has no
    results itself. The way back is a repaired run of main, or a person who merges the repair."""
    project = pulls.Project(WORK, "dead", venv)
    first = project.commit("the workflow", edit=project.workflow)
    told, crash = told_by(project), {"FIXTURE_CRASH": "1"}
    page = f"{h.SERVER}/owner/demo/actions/runs"

    def asked(*args):
        result, _, body = told(*args)
        return result, body.split("\n", 1)[0], body
    main = project.record(700, env=crash)
    report.check("the eval dies on main: the run is red, says why, and leaves its files", main.code == 3
                 and main.outputs["verdict"] == "blocked" and main.outputs["reasons"] == "no_results"
                 and main.summary.startswith("## TallyLock release check: blocked") and "`no_results`" in main.summary
                 and "No run gave results, so this commit is no baseline for pull requests." in main.summary
                 and "it was recorded as a baseline" not in main.summary and len(project.files_of(700)) == 2,
                 f"{main!r} {main.summary} {project.files_of(700).keys()}")
    healthy = project.pull(prompt="b")
    result, line, body = asked(healthy, 701)
    where = f"No run gave results in [the check of `main` at {first[:8]}]({page}/700), and GitHub holds no older"
    report.check("a pull request that has results: red, because main has none, with the way out and without an option",
                 result.code == 3 and result.outputs["reasons"] == "branch_without_results" and line == NO_RUN
                 and where in body and where in result.summary and f"Next: open [that check]({page}/700)." in body
                 and "somebody who may bypass the check merges it." in body and "on-no-baseline" not in body,
                 f"{result!r} {body} {result.summary}")
    loose = {"on-no-baseline": "pass"}
    result, line, body = asked(healthy, 702, loose)
    report.check("with on-no-baseline: pass it is green, and the comment says what main has and names the option",
                 result.code == 0 and line.startswith("### TallyLock: not compared, but this check is green")
                 and where in body and "`on-no-baseline: pass`" in body and where in result.summary,
                 f"{result!r} {body}")
    result, line, body = asked(project.pull(crash=True), 703, EVERY_OPTION)
    report.check("a pull request without results is red whatever the options say", result.code == 3
                 and "no_results" in result.outputs["reasons"].split() and "so this check is red" in line
                 and "main" not in line, f"{result!r} {line}\n{body}")
    # The way out: main's run again.
    main = project.again(700)
    result, line, body = asked(healthy, 704)
    report.check("the run on main run again, with results: that attempt is the baseline", main.outputs["verdict"]
                 == "recorded" and result.code == 0 and "The baseline is from attempt 2 of run 700" in body
                 and "gave results" not in body, f"{main!r} {result!r} {body}")
    # Two newer commits whose eval dies, after a good one.
    project.commit("an unrelated change")
    main = project.record(705, env=crash)
    report.check("a run without results says nothing of the baseline before it", main.code == 3
                 and "Compared with this branch's baseline" not in main.summary
                 and "branch_state" not in gate_report(main)["action"], f"{main!r} {main.summary}")
    third = project.commit("another one")
    project.record(709, env=crash)
    result, line, body = asked(project.pull(prompt="b"), 706)
    where = (f"No run gave results in [the check of `main` at {third[:8]}]({page}/709), so the baseline is an older "
             "one, from 2 commits before it.")
    report.check("a good older baseline takes the place of runs without results, and the comment names the newest",
                 result.code == 0 and result.outputs["baseline-commit"] == first and where in body
                 and where in result.summary and line.endswith(" an older run of `main` that was started by hand")
                 and body.count("gave results") == 1, f"{result!r} {line}\n{body}")
    # The same commit by the schedule.
    main = project.record(707, event="schedule")
    result, line, body = asked(project.pull(prompt="b"), 708)
    report.check("a scheduled run of the same commit that has results counts", main.outputs["verdict"] == "recorded"
                 and result.outputs["baseline-commit"] == third and "The baseline is from run 707" in body
                 and "gave results" not in body and line.endswith("so this check is green"), f"{main!r} {line} {body}")


def partly(report, venv):
    """An outage in the middle of main's run: 2 of 5 runs give no comparison, 3 of 5 do."""
    project = pulls.Project(WORK, "partly", venv)
    first = project.commit("the workflow", edit=project.workflow)
    told, five = told_by(project), {"repeat": "5"}
    main = project.record(710, inputs=five, env={"FIXTURE_CRASH": "[2, 3]"})
    report.check("3 of 5 runs on main have results: recorded", main.code == 0 and main.outputs["verdict"] == "recorded"
                 and "no baseline for pull requests" not in main.summary, f"{main!r} {main.summary}")
    second = project.commit("an unrelated change")
    main = project.record(711, inputs=five, env={"FIXTURE_CRASH": "[1, 2, 3]"})
    report.check("2 of 5 runs on main have results: red, and no baseline", main.code == 3
                 and main.outputs["reasons"] == "few_results" and main.outputs["verdict"] == "blocked"
                 and "Only 2 of 5 runs gave results, so this commit is no baseline" in main.summary
                 and main.summary.count("few_results") == 1 and "\n\n- Blocked: `few_results`. Only 2 of the 5 "
                 "candidate runs gave results, and an answer needs" in main.summary, f"{main!r} {main.summary}")
    found = [item["severity"] for item in gate_report(main)["reasons"] if item["code"] == "few_results"]
    report.check("and the report has that reason once, as one that blocks", found == ["block"], str(found))
    result, _, body = told(project.pull(prompt="b"), 712, five, {})
    report.check("a pull request after it is compared with the 3 runs before", result.code == 0
                 and result.outputs["baseline-commit"] == first and f"Only 2 of 5 runs gave results in [the check of "
                 f"`main` at {second[:8]}](" in body, f"{result!r} {body}")
    two = {"max-failed-runs": "2"}
    result, _, body = told(project.pull(prompt="b", crash=[1, 2]), 713, {**five, **two}, two)
    report.check("the same in a pull request, with max-failed-runs: 2: 3 runs a side can be compared", result.code == 0
                 and "`max-failed-runs: 2`" in body, f"{result!r} {body}")
    result, _, body = told(project.pull(prompt="b", crash=[1, 2, 3]), 714, {**five, **EVERY_OPTION}, EVERY_OPTION)
    report.check("and 2 runs with results are red, with every option set", result.code == 3
                 and "so this check is red" in body.split("\n", 1)[0], f"{result!r} {body}")


def sent(report, venv):
    """A release whose eval never ran: up to v2.1.4 max-failed-runs could publish one. Nothing is compared with it, and
    it does not count as one that passed."""
    project = pulls.Project(WORK, "sent", venv)
    env, previous = {"MOCK_GH_IMMUTABLE_ON_PUBLISH": "true"}, {"baseline": "release"}

    def tagged(tag, run_id, crash=False, project=project, **inputs):
        h.sh(["git", "tag", tag], cwd=project.repo)
        h.sh(["git", "push", "-q", f"file://{project.bare}", tag], cwd=project.repo)
        github = project.push_event(run_id, ref=f"refs/tags/{tag}")
        check = project.check(github, {**previous, **inputs}, {**env, "FIXTURE_CRASH": "1"} if crash else env)
        return github, check, project.store(github).outputs.get("tip", "")
    _, first, _ = tagged("v1.0.0", 720)
    project.release("v1.0.0", 720)
    project.commit("a change")
    _, result, _ = tagged("v1.1.0", 721, True, **{"max-failed-runs": "5"})
    report.check("a release check without results is red, though max-failed-runs would let it pass", first.code == 0
                 and result.code == 3 and "no_results" in result.outputs["reasons"].split(), f"{first!r} {result!r}")
    project.release("v1.1.0", 721)
    project.commit("the workflow", edit=project.workflow)
    github, result, tip = tagged("v1.2.0", 722)
    said = "Nothing was compared with release `v1.1.0`: its receipt file has no usable results."
    report.check("the next release is compared with the last one that has results, and the summary says so",
                 result.code == 0 and result.outputs["baseline-tag"] == "v1.0.0" and said in result.summary,
                 f"{result!r} {result.summary}")
    release = project.job("attach", 722, 1, github, env).run("attach/action.yml", project.base,
                                                             {"store-tip": tip, **pulls.OFF})
    report.check("and attach finds the same baseline", release.code == 0, f"{release!r} {release.log[-900:]}")
    result = project.check(github, {"baseline": "release:v1.1.0"}, env)
    report.check("a release that somebody names is not passed over: nothing can be compared with it, and that blocks",
                 result.code == 3 and result.outputs["baseline-tag"] == "v1.1.0"
                 and "baseline_no_results" in result.outputs["reasons"].split(), f"{result!r} {result.summary[:900]}")
    project.keep("releases.json", project.kept("releases.json", [])[:2])
    project.record(723)
    result, _, body = told_by(project)(project.pull(prompt="b"), 724)
    report.check("in a pull request the last release that has results is the anchor", result.code == 0 and (
        gate_report(result)["anchor"] or {}).get("tag") == "v1.0.0" and said in body and said in result.summary,
        f"{result!r} {body}")
    # Without any other release the next one is the first.
    alone = pulls.Project(WORK, "alone", venv)
    tagged("v1.0.0", 730, True, alone)
    alone.release("v1.0.0", 730)
    alone.commit("a change")
    _, result, _ = tagged("v1.1.0", 731, project=alone)
    report.check("a release after only such ones is a first adoption, and the summary says why nothing was compared",
                 result.code == 0 and result.outputs["verdict"] == "pass" and said.replace("v1.1.0", "v1.0.0")
                 in result.summary, f"{result!r} {result.summary}")


def many(report, venv):
    """A small drop that is spread over ten cases: 5 runs a side cannot tell it from noise, and 50 can."""
    project = pulls.Project(WORK, "many", venv)
    project.commit("ten cases that fail now and then", edit=project.workflow, flaky=[], weak=[10, 10])
    for run_id, repeat, code, line in ((980, "5", 0, "passed, no clear change."), (982, "50", 3, "blocked, worse.")):
        inputs, began = {"repeat": repeat, "name": f"runs-{repeat}"}, time.time()
        first = project.record(run_id, inputs=inputs)
        event = project.pull_event(project.pull(weak=[10, 6]), run_id + 1)
        result = project.check(event, inputs)
        project.comment(event, {"name": inputs["name"]})
        body, kept = project.comments()[-1]["body"], project.files_of(run_id + 1, inputs["name"])
        print(f"{repeat} runs a side: {time.time() - began:.0f} s, files of {[*map(len, kept.values())]} bytes")
        report.check(f"with {repeat} runs a side the check says: {line}", first.outputs["verdict"] == "recorded"
                     and result.code == code and result.summary.startswith(f"## TallyLock release check: {line}\n")
                     and f"\n{repeat} runs before and {repeat} now, with 30 cases each.\n" in body
                     and "can look like noise when it is spread over many cases" in body,
                     f"{first!r} {result!r} {body}")


def plain(report, venv):
    project = pulls.Project(WORK, "plain", venv)
    score = {**NO_LOCK, **PLAIN, "dataset": "evals/names.json"}
    check = project.record(500, inputs=score)
    report.check("a plain score is recorded on a push", check.outputs["verdict"] == "recorded", f"{check!r}")
    notes = project.repo/"notes.txt"
    for case, values, state, code in (("no change", {}, "not_worse", 0), ("a lower score", {"score": 0.7}, "worse", 3),
                                      ("a higher score", {"score": 0.9}, "not_worse", 0)):
        topic = project.pull(edit=lambda: notes.write_text(case), **values)
        result = project.check(project.pull_event(topic, 510), score)
        better = "better" in result.summary.splitlines()[0]
        report.check(f"plain score, {case}: {state}", result.code == code and result.outputs["score"] == state
                     and better == (case == "a higher score") and "dataset_unknown" not in reasons(result),
                     f"{result!r} {reasons(result)} {result.summary[:500]}")
    lower = project.check(project.pull_event(topic, 511), {**score, "score-direction": "lower"})
    report.check("with score-direction: lower the same change is worse", lower.outputs["score"] == "worse", repr(lower))
    other = {**score, "command": json.dumps([*h.COMMAND, "--plain", "--other"])}
    result = project.check(project.pull_event(topic, 512), other)
    report.check("another command blocks with command_changed", result.code == 3
                 and reasons(result).get("command_changed") == "block", f"{result!r} {reasons(result)}")
    result = project.check(project.pull_event(topic, 513), {**other, "on-command-change": "accept"})
    report.check("on-command-change: accept makes it a warning", result.code == 0
                 and reasons(result).get("command_changed") == "warn", f"{result!r} {reasons(result)}")
    grown = project.pull(edit=lambda: (project.repo/"evals"/"names.json").write_text("[]\n"))
    result = project.check(project.pull_event(grown, 515), {**score, "on-lock-change": "accept"})
    report.check("another test set blocks with setup_changed, and on-lock-change does not change that", result.code == 3
                 and result.outputs["reasons"] == "setup_changed", f"{result!r} {reasons(result)}")
    unknown = {**NO_LOCK, **PLAIN}
    result = project.check(project.pull_event(topic, 514), {**unknown, "on-dataset-unknown": "block"})
    report.check("on-dataset-unknown: block blocks a plan that names no test set", result.code == 3
                 and reasons(result).get("dataset_unknown") == "block", f"{result!r} {reasons(result)}")

    # The first lock, and a lock that is taken away. Only a pull request that does it is told what it can do. Any other
    # one waits for main's next run.
    project = pulls.Project(WORK, "one-lock", venv)
    told, notes = told_by(project), project.repo/"notes.txt"
    start = project.commit("the workflow", edit=project.workflow)
    project.record(520, inputs=unknown)
    for run_id, has, lacks, act, what, value, inputs, others in (
            (520, "candidate", "baseline", "add", "this lock and no other", "[0-9a-f]{64}", None, None),
            (530, "baseline", "candidate", "take away", "that there is no lock any more", "none", unknown,
             {"score-direction": "higher"})):
        said = f"The {has} has a lock and the {lacks} has none, so nothing was compared."
        decide, set_it = " That can hide a drop, so a person has to decide.", (
            f"If the change of the lock is meant, accept {what}. For that, add this line under `with:` in the step of "
            "this check and in the step of its comment:\n\n```yaml\non-lock-change: accept:")
        result, line, body = told(project.pull(edit=lambda: project.workflow(f"{pulls.ASKS}# {act} the lock\n")),
                                  run_id + 1, inputs, others)
        summary = result.summary.replace("\\", "")
        report.check(f"{act} the lock: a pull request that does it is told what it can do", result.code == 3
                     and result.outputs["reasons"] == "lock_changed" and body.count(f"{said}{decide}\n") == 1
                     and re.search(f"{re.escape(set_it)}{value}\n```\n\nThe line can stay in the file: ", body)
                     and re.search(re.escape(f"{said}{decide} If the pull request is meant to {act} the lock, set "
                                             "on-lock-change: accept:") + f"{value}, which accepts ", summary)
                     and OLD_LOCK not in summary + body, f"{result!r} {summary[:1200]} {body}")
        result, line, body = told(project.pull(edit=lambda: notes.write_text(act)), run_id + 2, inputs, others)
        report.check(f"{act} the lock: a pull request that does not is told to wait for main", result.code == 3
                     and result.outputs["reasons"] == "lock_changed baseline_old_lock" and "If the change" not in body
                     and all(text.count(f"{said}\n") == text.count(OLD_LOCK) == 1 for text in (
                         result.summary.replace("\\", ""), body)), f"{result!r} {result.summary[:1200]} {body}")
        merged = project.commit(f"main: {act} the lock", edit=lambda: notes.write_text(f"{act} it on main\n"))
        first = project.record(run_id + 5, inputs=inputs)
        report.check(f"{act} the lock: main's first run after that is a first baseline, and says so", first.code == 0
                     and gate_report(first)["action"]["branch_state"] == {"state": "first", "commit": None}
                     and f"The lock changed since this branch's baseline before it, at commit {start[:8]}, so this run "
                     "was not compared with that one. It is the first baseline since that change." in first.summary,
                     f"{first!r} {first.summary[-900:]}")
        start = merged


def main():
    if WORK.exists():
        shutil.rmtree(WORK)
    WORK.mkdir(parents=True)
    report = h.Report("T-B")
    venv = pulls.make_venv(WORK)
    parts = {"inputs": inputs, "branch": branch, "runs": runs, "order": order, "hand": hand, "far": far,
             "race": race, "steps": steps, "asks": asks, "planted": planted, "weak": weak, "own": own, "forged": forged,
             "history": history, "anchor": anchor, "added": added, "removed": removed, "stamps": stamps,
             "older": older, "empty": empty, "dead": dead, "partly": partly, "sent": sent, "plain": plain,
             "many": many, "limit": limit}
    for name in os.environ.get("PARTS", " ".join(parts)).split():
        parts[name](report, venv)
    return report.finish()


if __name__ == "__main__":
    sys.exit(main())
