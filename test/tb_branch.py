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
            ("score-direction with a lock", tag, {**release, "score-direction": "higher"}, "for an eval without a lock"),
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
    project = pulls.Project(WORK, "branch", venv)

    # Nothing is stored yet.
    first = project.pull()
    result = project.check(project.pull_event(first, 100))
    ok = (result.code == 0 and reasons(result).get("no_baseline") == "warn"
          and "holds no usable plan of the base branch" in result.summary and "release of any kind" not in result.summary
          and result.outputs["baseline-commit"] == "")
    report.check("a pull request before any stored plan passes with a warning that names the base branch", ok,
                 f"{result!r} {result.summary[:900]}")
    result = project.check(project.pull_event(first, 101), {"on-no-baseline": "block"})
    report.check("on-no-baseline: block blocks it", result.code == 3 and reasons(result).get("no_baseline") == "block",
                 repr(result))
    refused = project.store(project.pull_event(first, 102))
    report.check("store refuses a pull request event (exit 2)", refused.failed
                 and "never runs on pull request events" in refused.log, repr(refused))

    start = project.commit("before the first plan")
    one = project.commit("the first recorded commit")
    check, store = project.record(110)
    context = gate_report(check).get("context", {})
    ok = (check.code == 0 and check.outputs["verdict"] == "recorded" and not store.failed
          and context.get("event") == "push" and context.get("ref") == "refs/heads/main"
          and "recorded as a baseline for pull requests" in check.summary)
    report.check("a push to main with baseline: branch is recorded and stored, not compared", ok, f"{check!r} {store!r}")
    plan_one = check.outputs["plan-id"]

    same = project.pull(edit=lambda: (project.repo/"notes.txt").write_text("no change to the model\n"))
    result = project.check(project.pull_event(same, 120))
    found = gate_report(result)
    ok = (result.code == 0 and result.outputs["pass-rate"] == "not_worse" and result.outputs["baseline-commit"] == one
          and found["baseline"]["plan_id"] == plan_one and found["action"]["branch_baseline"]["behind"] == 0
          and f"stored plan at commit {one[:8]}, the merge base" in result.summary
          and "chosen by the team" not in result.summary + json.dumps(found) and "no clear change" in result.summary)
    report.check("no change: passes against the plan of the merge base, and the wording is about the branch", ok,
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

    # The next pushes are not recorded, so the baseline is an older commit of the first-parent chain.
    project.commit("not recorded, one")
    two = project.commit("not recorded, two")
    later = project.pull(edit=lambda: (project.repo/"notes.txt").write_text("later\n"))
    result = project.check(project.pull_event(later, 130))
    ok = (result.code == 0 and result.outputs["baseline-commit"] == one
          and f"commit {one[:8]}, 2 commits behind the merge base {two[:8]}" in result.summary)
    report.check("the nearest recorded ancestor is used, and its distance is shown", ok,
                 f"{result!r} {result.summary[:1500]}")

    # Plans that must never be a baseline. Each would be nearer, or first in order, and each has failing cases.
    tip = project.tip()
    side = project.pull(fail=SIX)  # its head is a commit of main's history only through a second parent
    h.sh(["git", "push", "-q", "-f", f"file://{project.bare}", f"{side.head}:refs/heads/feature"], cwd=project.repo)
    h.sh(["git", "branch", "-q", "-f", "feature", side.head], cwd=project.repo)
    project.record(140, ref="refs/heads/feature")
    h.sh(["git", "merge", "-q", "--no-ff", "-m", "merge the feature", side.head], cwd=project.repo)
    project.model(fail=[])
    merged = project.commit("undo the feature")
    after = project.pull(edit=lambda: (project.repo/"notes.txt").write_text("after\n"))
    result = project.check(project.pull_event(after, 141))
    report.check("a plan of another branch is no baseline, even when that commit was merged",
                 result.outputs["baseline-commit"] == one and result.code == 0, f"{result!r} {merged[:8]}")
    for case, edit in (
            ("whose event is not push", {"event": "workflow_dispatch"}),
            ("whose ref is a tag", {"ref": "refs/tags/v1"}), ("without a context", None)):
        project.put_back(tip)
        check, _ = project.record(150, env={"FIXTURE_FAIL": json.dumps(SIX)})
        plan = check.outputs["plan-id"]

        def forge(folder, plan=plan, edit=edit):
            path = folder/plan/"gates"/"150-1-release.json"
            value = json.loads(path.read_text())
            value["context"] = {**value["context"], **edit} if edit else None
            path.write_text(json.dumps(value))
        # The bytes of a stored report cannot change (S-2), so the planted plan is a new store commit from the old tip.
        planted = project.base/"planted"
        shutil.rmtree(planted, ignore_errors=True)
        h.sh(["git", "clone", "-q", "--branch", pulls.BRANCH, f"file://{project.bare}", planted])
        project.put_back(tip)
        forge(planted/".tallylock"/"plans")
        project.edit_store(lambda folder: shutil.copytree(planted/".tallylock"/"plans"/plan, folder/plan))
        result = project.check(project.pull_event(after, 151))
        report.check(f"a planted plan {case} is no baseline", result.outputs["baseline-commit"] == one
                     and result.code == 0, f"{result!r}")
    project.put_back(tip)

    # Two plans at one commit: the lower plan number, whatever its results.
    check_a, _ = project.record(160)
    check_b, _ = project.record(161, inputs={"max-attempts": "99"})
    result = project.check(project.pull_event(after, 162))
    found = gate_report(result)
    ok = (check_a.outputs["plan-id"] != check_b.outputs["plan-id"] and result.outputs["baseline-commit"] == merged
          and found["baseline"]["plan_id"] == check_a.outputs["plan-id"])
    report.check("two plans at one commit: the lower plan number is the baseline", ok, repr(result))

    # A pull request that branched off before the first plan, tested against that old base.
    old = project.pull(base=start, edit=lambda: (project.repo/"notes.txt").write_text("old\n"))
    result = project.check(project.pull_event(old, 170))
    found = gate_report(result)
    ok = (result.code == 3 and result.outputs["reasons"] == "branch_baseline_not_found"
          and found["verdict"] == "blocked" and "TallyLock release check: blocked." in result.summary
          and "Update the pull request with the base branch" in result.summary)
    report.check("plans exist but none at the merge base or before it: blocked", ok,
                 f"{result!r} {result.summary[:600]}")
    result = project.check(project.pull_event(old, 171), {"on-no-baseline": "pass"})
    report.check("on-no-baseline: pass lets it through with a note", result.code == 0
                 and "none at the merge base or before it, so nothing was compared" in result.summary, repr(result))

    # The event must match the tested commit.
    result = project.check({**project.pull_event(after, 172), "GITHUB_EVENT_PATH": project.pull_event(
        pulls.Pull(one, after.merge), 173)["GITHUB_EVENT_PATH"]})
    report.check("a tested commit that is not a merge of the head commit is refused (exit 2)", result.code == 2
                 and "not a test merge" in result.log, repr(result))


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
    refs = h.sh(["git", "for-each-ref", "--format=%(refname)"], cwd=project.bare)
    report.check("nothing of that reached the store", pulls.BRANCH not in refs, refs)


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
    parts = {"inputs": inputs, "branch": branch, "forged": forged, "history": history, "anchor": anchor,
             "plain": plain}
    for name in os.environ.get("PARTS", " ".join(parts)).split():
        parts[name](report, venv)
    return report.finish()


if __name__ == "__main__":
    sys.exit(main())
