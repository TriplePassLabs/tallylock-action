"""T-B: the noise rule and the branch baseline, through check and store, offline.

Usage: python3 test/tb_branch.py [WORK_DIR]
"""
import json
import os
import shutil
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import harness as h  # noqa: E402
import pulls  # noqa: E402
from pulls import PLAIN, gate_report, reasons  # noqa: E402

WORK = Path(sys.argv[1] if len(sys.argv) > 1 else os.environ.get("RUNNER_TEMP", "/tmp"))/"tb"
SIX = [f"case-{number:02d}" for number in range(10, 16)]
NO_LOCK = {"lock": "", "import": ""}


def inputs(report, venv):
    """What the new inputs refuse, before anything runs."""
    project = pulls.Project(WORK, "inputs", venv)
    h.sh(["git", "tag", "v1.0.0"], cwd=project.repo)
    h.sh(["git", "push", "-q", f"file://{project.bare}", "v1.0.0"], cwd=project.repo)
    push = project.push_event(1)
    tag = project.push_event(2, ref="refs/tags/v1.0.0")
    dispatch = project.push_event(3, event="workflow_dispatch")
    release = {"baseline": "none"}
    for case, github, given, sentence in (
            ("baseline: branch on a tag", tag, {}, "Use baseline: release for a tag"),
            ("baseline: branch and mode: record on a tag", tag, {"mode": "record"}, "Use baseline: release for a tag"),
            ("baseline: branch on workflow_dispatch", dispatch, {}, "Use baseline: release for a tag"),
            ("baseline: branch without a store", push, {"ledger-store": "none"}, "ledger-store must be branch"),
            ("repeat: 2 in gate mode", tag, {**release, "repeat": "2"}, "repeat must be at least 3 in gate mode"),
            ("repeat: 21", tag, {**release, "repeat": "21"}, "from 1 to 20"),
            ("rule: exact with a noise option", tag, {**release, "rule": "exact", "on-unclear": "block"},
             "Input on-unclear needs rule: noise"),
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
    """Record on a push, compare a pull request."""
    project = pulls.Project(WORK, "branch", venv)
    note = project.repo/"notes.txt"

    # Nothing is stored yet, and the workflow never ran on a push.
    first = project.pull()
    result = project.check(project.pull_event(first, 100))
    ok = (result.code == 0 and reasons(result).get("no_baseline") == "warn"
          and "holds no usable plan of the base branch" in result.summary
          and "release of any kind" not in result.summary and result.outputs["baseline-commit"] == "")
    report.check("a pull request before any stored plan passes with a warning that names the base branch", ok,
                 f"{result!r} {result.summary[:900]}")
    result = project.check(project.pull_event(first, 101), {"on-no-baseline": "block"})
    report.check("on-no-baseline: block blocks it", result.code == 3 and reasons(result).get("no_baseline") == "block",
                 repr(result))
    refused = project.store(project.pull_event(first, 102))
    report.check("store refuses a pull request event (exit 2)", refused.failed
                 and "never runs on pull request events" in refused.log, repr(refused))
    project.run_record(103, event="push", head_branch="main", head_sha=first.merge)
    result = project.check(project.pull_event(first, 104))
    report.check("no store branch although this workflow has run on a push: blocked", result.code == 3
                 and result.outputs["reasons"] == "branch_store_missing", repr(result))
    project.run_record(103, jobs=None)

    start = project.commit("before the first plan")
    one = project.commit("the first recorded commit")
    check, store = project.record(110)
    found = gate_report(check)
    ok = (check.code == 0 and check.outputs["verdict"] == "recorded" and not store.failed
          and found["context"]["event"] == "push" and found["context"]["ref"] == "refs/heads/main"
          and found["action"]["branch_state"] == {"state": "first", "commit": None}
          and "recorded as a baseline for pull requests" in check.summary)
    report.check("a push to main with baseline: branch is recorded and stored", ok, f"{check!r} {store!r} {found}")
    plan_one = check.outputs["plan-id"]

    same = project.pull(edit=lambda: note.write_text("no change to the model\n"))
    result = project.check(project.pull_event(same, 120))
    found = gate_report(result)
    ok = (result.code == 0 and result.outputs["pass-rate"] == "not_worse" and result.outputs["baseline-commit"] == one
          and found["baseline"]["plan_id"] == plan_one and found["action"]["branch_baseline"]["behind"] == 0
          and f"stored plan at commit {one[:8]}, the base commit" in result.summary
          and "chosen by the team" not in result.summary + json.dumps(found)
          and result.summary.startswith("## TallyLock release check: passed, no clear change.\n"))
    report.check("no change: passes against the plan of the base commit, and the wording is about the branch", ok,
                 f"{result!r} {found.get('trust')} {result.summary[:1500]}")

    worse = project.pull(fail=SIX)
    result = project.check(project.pull_event(worse, 121))
    ok = (result.code == 3 and result.outputs["pass-rate"] == "worse" and reasons(result).get("claim_worse") == "block"
          and "case-10" in result.summary)
    report.check("six broken cases: blocked, and the cases are named", ok, repr(result))

    few = project.check(project.pull_event(same, 122), {"min-detectable": "0.01"})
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
          and f"commit {one[:8]}, 2 commits older than the base commit {two[:8]}" in result.summary
          and "no clear change, baseline 2 commits older than the base." in result.summary.splitlines()[0])
    report.check("the nearest recorded ancestor is used, and the headline says how old it is", ok,
                 f"{result!r} {result.summary[:1500]}")

    # A plan of another branch, at a commit that main merges later.
    side = project.pull(fail=SIX)
    h.sh(["git", "push", "-q", "-f", f"file://{project.bare}", f"{side.head}:refs/heads/feature"], cwd=project.repo)
    h.sh(["git", "branch", "-q", "-f", "feature", side.head], cwd=project.repo)
    project.record(140, ref="refs/heads/feature")
    h.sh(["git", "merge", "-q", "--no-ff", "-m", "merge the feature", side.head], cwd=project.repo)
    project.commit("undo the feature", fail=[])
    after = project.pull(edit=lambda: note.write_text("after\n"))
    result = project.check(project.pull_event(after, 141))
    report.check("a plan of another branch is no baseline, even when that commit was merged",
                 result.outputs["baseline-commit"] == one and result.code == 0, repr(result))

    # Finding 2 of review r1: green on a branch without plans, then the base is changed to main.
    h.sh(["git", "push", "-q", f"file://{project.bare}", f"{start}:refs/heads/quiet"], cwd=project.repo)
    h.sh(["git", "branch", "-q", "quiet", start], cwd=project.repo)
    quiet = project.pull(into="quiet", fail=SIX)
    result = project.check(project.pull_event(quiet, 170))
    found = gate_report(result)
    ok = (result.code == 3 and result.outputs["reasons"] == "branch_baseline_not_found"
          and found["verdict"] == "blocked" and "TallyLock release check: blocked." in result.summary
          and "Update the pull request with the base branch" in result.summary)
    report.check("a base branch without plans is no first adoption once any branch has one: blocked", ok,
                 f"{result!r} {result.summary[:600]}")
    result = project.check(project.pull_event(quiet, 171), {"on-no-baseline": "pass"})
    report.check("on-no-baseline: pass lets it through with a note", result.code == 0
                 and "or before it, so nothing was compared" in result.summary, repr(result))

    # The tested commit must be GitHub's test merge of the event's head commit.
    for case, wrong in (("another head commit", pulls.Pull(one, after.merge)),
                        ("one parent only", pulls.Pull(after.head, after.head))):
        result = project.check(project.pull_event(wrong, 172))
        report.check(f"a tested commit with {case} is refused (exit 2)", result.code == 2
                     and "not GitHub's test merge" in result.log, repr(result))


def confirmed(report, venv):
    """Only GitHub's own records make a stored plan a baseline (finding 1 of review r1)."""
    project = pulls.Project(WORK, "confirmed", venv)
    note = project.repo/"notes.txt"
    one = project.commit("the first recorded commit")
    project.record(110)
    old_tip = project.tip()
    project.run_record(120, event="pull_request", head_branch="topic", head_sha=one)

    # A plan at the next commit with six failing cases: what somebody who wants a weak baseline would plant.
    two = project.commit("the next commit")
    check, _ = project.record(130, env={"FIXTURE_FAIL": json.dumps(SIX)})
    weak = project.plans_at(project.tip(), "weak")/check.outputs["plan-id"]
    project.run_record(130, jobs=None)
    good = [{"name": "store", "conclusion": "success"}]
    project.run_record(131, event="push", head_branch="main", head_sha=two, jobs=[{
        "name": "store", "conclusion": "failure"}, {"name": "other", "conclusion": "success"}])
    project.run_record(132, event="push", head_branch="main", head_sha=two, jobs=good, path=".github/workflows/x.yml")
    project.run_record(133, event="push", head_branch="feature", head_sha=two, jobs=good)
    project.run_record(134, event="workflow_dispatch", head_branch="main", head_sha=two, jobs=good)
    bad = project.pull(fail=SIX)
    for case, gate, expected in (
            ("a run that was a pull request", "120-1", one), ("a push of another commit", "110-1", one),
            ("a push whose store job failed", "131-1", one), ("a push of another workflow file", "132-1", one),
            ("a push of another branch", "133-1", one), ("a dispatch", "134-1", one),
            ("an attempt that never was", "110-2", one), ("a run GitHub does not know", "999-1", None)):
        project.put_back(old_tip)
        project.plant(weak, {f"{gate}-release.json": {"run_id": gate.split("-")[0]}})
        result = project.check(project.pull_event(bad, 140))
        if expected:
            ok = result.code == 3 and result.outputs["baseline-commit"] == one and "claim_worse" in reasons(result)
        else:
            ok = result.code == 3 and result.outputs["reasons"] == "branch_baseline_unconfirmed"
        report.check(f"a planted plan that names {case} is no baseline", ok, f"{result!r} {reasons(result)}")

    # The real push of that commit, then failing runs added to its plan by hand.
    project.put_back(old_tip)
    check, _ = project.record(150)
    real_tip = project.tip()
    project.record(151, env={"FIXTURE_FAIL": json.dumps(SIX)})
    longer = project.plans_at(project.tip(), "longer")/check.outputs["plan-id"]
    project.put_back(real_tip)
    project.plant(longer, {"998-1-release.json": {"run_id": "998"}})
    result = project.check(project.pull_event(bad, 160))
    found = gate_report(result)
    ok = (result.code == 3 and result.outputs["baseline-commit"] == two and found["baseline"]["completed"] == 3
          and "claim_worse" in reasons(result))
    report.check("runs added to a real plan by hand are not read: the plan is taken at its own store commit", ok,
                 f"{result!r} {found.get('baseline')}")

    # Failing runs planted before the real push stores its own.
    three = project.commit("a third commit")
    check, _ = project.record(170, env={"FIXTURE_FAIL": json.dumps(SIX)})
    early = project.plans_at(project.tip(), "early")/check.outputs["plan-id"]
    project.put_back(real_tip)
    project.plant(early, {"997-1-other.json": {"run_id": "997"}})
    project.run_record(170, jobs=None)
    check, store = project.record(171)
    topic = project.pull(edit=lambda: note.write_text("x\n"))
    result = project.check(project.pull_event(topic, 172))
    ok = (not store.failed and "6 runs" in check.outputs["claim-set"] and result.code == 3
          and result.outputs["reasons"] == "branch_baseline_unconfirmed")
    report.check("a real plan that already held runs from nowhere blocks", ok, f"{check!r} {store!r} {result!r}")
    project.put_back(real_tip)

    # A release run of the same commit stores the plan first (git push --follow-tags), then the push of main.
    h.sh(["git", "tag", "v1.0.0", three], cwd=project.repo)
    h.sh(["git", "push", "-q", f"file://{project.bare}", "v1.0.0"], cwd=project.repo)
    project.record(180, ref="refs/tags/v1.0.0", inputs={"baseline": "none"})
    project.record(181)
    result = project.check(project.pull_event(topic, 182))
    found = gate_report(result)
    ok = (result.code == 0 and result.outputs["baseline-commit"] == three and found["baseline"]["completed"] == 6)
    report.check("a tag push of the same commit that stored first is a confirmed part of the plan", ok,
                 f"{result!r} {found.get('baseline')}")

    # A second plan at the same commit, confirmed too.
    tip = project.tip()
    project.record(190, inputs={"max-attempts": "99"})
    result = project.check(project.pull_event(topic, 191))
    report.check("two confirmed plans at one commit block", result.code == 3
                 and result.outputs["reasons"] == "branch_baseline_ambiguous", repr(result))
    project.put_back(tip)

    # GitHub cannot be read. That is never the same as a run that is gone.
    (project.gh/"faults.json").write_text(json.dumps([{"call": "GET actions/runs/", "error": "gh: HTTP 502: Bad "
                                                       "Gateway", "times": 99}]))
    result = project.check(project.pull_event(topic, 192))
    report.check("an API outage is exit 5", result.code == 5 and result.outputs["reasons"] == "", repr(result))
    (project.gh/"faults.json").write_text(json.dumps([{"call": "GET actions/runs/", "error": "gh: Resource not "
                                                       "accessible by integration (HTTP 403)", "times": 99}]))
    result = project.check(project.pull_event(topic, 193))
    report.check("a token without actions: read is exit 2 and names it", result.code == 2
                 and "actions: read" in result.log, repr(result))
    (project.gh/"faults.json").unlink()

    # The run is gone, and the commit is old enough for that to be normal.
    aged = pulls.Project(WORK, "aged", venv)
    aged.commit("an old commit", fail=SIX, date="2026-01-05T12:00:00Z")
    aged.record(200)
    aged.run_record(200, jobs=None)
    topic = aged.pull(fail=[])
    result = aged.check(aged.pull_event(topic, 201))
    line = result.summary.splitlines()[0]
    ok = (result.code == 0 and line == "## TallyLock release check: passed, not worse, against a baseline too old to "
                                       "confirm." and gate_report(result)["action"]["branch_baseline"]["old"])
    report.check("a run GitHub deleted, at an old commit: used, called too old to confirm, and never better", ok,
                 f"{result!r} {line}")


def weak(report, venv):
    """A push that made the branch worse is a weak baseline (finding 6 of review r1)."""
    project = pulls.Project(WORK, "weak", venv)
    project.record(300)
    worse = project.commit("a push that breaks six cases", fail=SIX)
    check, store = project.record(301)
    found = gate_report(check)
    ok = (check.code == 0 and check.outputs["verdict"] == "recorded" and not store.failed
          and found["action"]["branch_state"]["state"] == "worse"
          and "plan before it, at commit" in check.summary and "worse. Pull requests that use" in check.summary)
    report.check("a push that got worse is recorded, never blocked, and stores that state", ok,
                 f"{check!r} {found.get('action')} {check.summary[-900:]}")
    topic = project.pull(fail=[])
    result = project.check(project.pull_event(topic, 302))
    line = result.summary.splitlines()[0]
    report.check("a pull request that repairs it is better than a baseline that had itself got worse", result.code == 0
                 and line == "## TallyLock release check: passed, better than a baseline that had itself got worse at "
                             f"{worse[:8]}.", f"{result!r} {line}")


def own(report, venv):
    """A pull request that changes the check itself (finding 3 of review r1)."""
    project = pulls.Project(WORK, "own", venv)
    workflow = project.repo/pulls.WORKFLOW
    workflow.parent.mkdir(parents=True)
    workflow.write_text("name: TallyLock\n")
    base = project.commit("the workflow")
    project.record(400)
    event = project.pull_event(project.pull(edit=lambda: workflow.write_text("name: Mine\n")), 401)
    result = project.check(event)
    line = result.summary.splitlines()[0]
    ok = (result.code == 0 and line.endswith("passed, this pull request changes the check itself.")
          and "changes the check itself: the workflow file." in result.summary
          and gate_report(result)["action"]["changes_check"] == ["the workflow file"])
    report.check("a changed workflow file is named in place of no clear change", ok, f"{result!r} {line}")
    result = project.check(project.pull_event(project.pull(edit=lambda: project.make_lock("mine")), 402))
    report.check("a changed lock is named", "the lock" in gate_report(result)["action"]["changes_check"],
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
        project.check(github)
        path = project.base/"artifacts-200"/"tallylock-release-ledger"/"gate"/"tallylock-release-gate.json"
        value = json.loads(path.read_text())
        value["context"].update(change)
        path.write_text(json.dumps(value))
        store = project.store(github)
        report.check(f"store refuses a gate report that names {case}", store.failed
                     and "not from this workflow run and commit" in store.log, repr(store))
    github = project.push_event(201, ref="refs/heads/dev")
    project.check(github)
    project.commit("a commit the check did not run at")
    store = project.store({**github, "GITHUB_SHA": h.sh(["git", "rev-parse", "main"], cwd=project.repo)})
    report.check("store refuses a plan recorded at another commit than the pushed one", store.failed
                 and "not from this workflow run and commit" in store.log, repr(store))
    nothing = project.store(project.push_event(202, ref="refs/heads/dev"))
    report.check("store fails when there is nothing to store, so that its success means a stored plan", nothing.failed
                 and nothing.code == 3 and "Nothing to store" in nothing.summary, repr(nothing))
    refs = h.sh(["git", "for-each-ref", "--format=%(refname)"], cwd=project.bare)
    report.check("nothing of that reached the store", pulls.BRANCH not in refs, refs)
    github = project.push_event(203, ref="refs/heads/dev")
    project.check(github)
    plan = next((project.base/"artifacts-203"/"tallylock-release-ledger"/"plans").iterdir())
    (plan/"gates").mkdir()
    shutil.copyfile(project.base/"artifacts-203"/"tallylock-release"/"tallylock-release-gate.json",
                    plan/"gates"/"1-1-release.json")
    store = project.store(github)
    names = sorted(path.name for path in (project.plans_at(project.tip())/plan.name/"gates").iterdir())
    report.check("a gates folder in the artifact is left out of the store", not store.failed
                 and names == ["203-1-release.json"], f"{store!r} {names}")


def history(report, venv):
    """S-2 from git's own differences."""
    project = pulls.Project(WORK, "history", venv)
    project.record(300)
    tip = project.tip()
    topic = project.pull()

    def first(folder, pattern):
        return next(iter(sorted(folder.glob(pattern))))

    def append_half(folder):
        path = first(folder, "*/ledger.jsonl")
        path.write_bytes(path.read_bytes()[:-1] + b" \n")

    def link(folder):
        (first(folder, "*")/"gates"/"1-1-other.json").symlink_to("/etc/passwd")

    cases = (("a changed ledger line", append_half),
             ("a deleted attempt file", lambda folder: first(folder, "*/attempts/run-1/records.jsonl").unlink()),
             ("a changed gate report", lambda folder: first(folder, "*/gates/*").write_text("{}")),
             ("a removed plan", lambda folder: shutil.rmtree(first(folder, "*"))),
             ("an added symbolic link", link),
             ("an added .gitattributes that hides files",
              lambda folder: (folder.parent.parent/".gitattributes").write_text("* export-ignore\n")),
             ("a file beside the plans", lambda folder: (folder/"notes.txt").write_text("x")))
    for case, edit in cases:
        project.edit_store(edit)
        result = project.check(project.pull_event(topic, 301))
        report.check(f"the store history check refuses {case}", result.code == 3
                     and result.outputs["reasons"] == "ledger_store_rewritten", f"{result!r} {result.log[-400:]}")
        # And the rewrite stays visible after a commit that puts the files back.
        project.put_back(tip)
    project.edit_store(lambda folder: shutil.rmtree(first(folder, "*")))
    removed = project.tip()
    restored = h.sh(["git", "commit-tree", f"{tip}^{{tree}}", "-p", removed, "-m", "put the plan back"],
                    cwd=project.bare)
    project.put_back(restored)
    result = project.check(project.pull_event(topic, 302))
    report.check("a rewrite that a later commit undoes is still refused", result.code == 3
                 and result.outputs["reasons"] == "ledger_store_rewritten", repr(result))
    # Plans of other commits are copied into the working tree: they count in the claim line. One that cannot be read
    # goes to TallyLock, which refuses it.
    project.put_back(tip)
    result = project.check(project.pull_event(topic, 304))
    report.check("a stored plan of another commit counts in the claim line", result.code == 0
                 and " of 2 in repo)" in result.outputs["claim-set"], f"{result!r} {result.outputs.get('claim-set')}")

    def unreadable(folder):
        (folder/("ab" * 32)).mkdir()
        (folder/("ab" * 32)/"manifest.json").write_text("{}")
    project.edit_store(unreadable)
    result = project.check(project.pull_event(topic, 305))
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
    result = project.check(project.pull_event(topic, 303))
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


def plain(report, venv):
    project = pulls.Project(WORK, "plain", venv)
    score = {**NO_LOCK, **PLAIN, "dataset": "evals/names.json"}
    check, store = project.record(500, inputs=score)
    report.check("a plain score is recorded on a push", check.outputs["verdict"] == "recorded" and not store.failed,
                 f"{check!r}")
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
    unknown = {**NO_LOCK, **PLAIN}
    result = project.check(project.pull_event(topic, 514), {**unknown, "on-dataset-unknown": "block"})
    report.check("on-dataset-unknown: block blocks a plan that names no test set", result.code == 3
                 and reasons(result).get("dataset_unknown") == "block", f"{result!r} {reasons(result)}")


def main():
    if WORK.exists():
        shutil.rmtree(WORK)
    WORK.mkdir(parents=True)
    report = h.Report("T-B")
    venv = pulls.make_venv(WORK)
    parts = {"inputs": inputs, "branch": branch, "confirmed": confirmed, "weak": weak, "own": own, "forged": forged,
             "history": history, "anchor": anchor, "plain": plain}
    for name in os.environ.get("PARTS", " ".join(parts)).split():
        parts[name](report, venv)
    return report.finish()


if __name__ == "__main__":
    sys.exit(main())
