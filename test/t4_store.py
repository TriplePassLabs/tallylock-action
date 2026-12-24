"""T-4: the ledger store on a local bare remote, through check, store and attach, with a stand-in gh.
rule: exact: these are the v1 behaviors, which v2 keeps.

Usage: python3 test/t4_store.py [WORK_DIR]
"""
import json
import os
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import harness as h  # noqa: E402

WORK = Path(sys.argv[1] if len(sys.argv) > 1 else os.environ.get("RUNNER_TEMP", "/tmp"))/"t4"
BASE = {"lock": "evals/lock.json", "command": json.dumps(h.COMMAND), "import": h.IMPORT, "tsa": "false",
        "require-timestamp": "false", "repeat": "3", "rule": "exact"}
BRANCH = "tallylock-ledger"
# attach re-runs the gate with the same policy inputs as the check.
ATTACH_POLICY = {"require-timestamp": "false", "rule": "exact"}


class Timeline:
    """One repository with its bare remote, its releases (mock gh) and its workflow runs."""

    def __init__(self, name, private):
        self.base = WORK/name
        self.repo = h.make_fixture(self.base/"repo")
        self.bare = self.base/"server"/"owner"/"demo.git"
        self.bare.mkdir(parents=True)
        h.sh(["git", "init", "-q", "--bare", "-b", "main"], cwd=self.bare)
        self.env = {**h.stand_ins(self.base, self.repo, private), "MOCK_GH_IMMUTABLE_SETTING": "",
                    "MOCK_GH_IMMUTABLE_ON_PUBLISH": "true"}
        (self.base/"gh").mkdir()
        self.venv = None

    def job(self, label, run_id, attempt, tag, repo=None):
        github = h.github_env(repo or self.repo, tag=tag, run_id=str(run_id), attempt=str(attempt))
        job = h.Job(self.base/f"run-{run_id}-{attempt}-{label}", self.base/f"artifacts-{run_id}-{attempt}", github,
                    self.env, venv=self.venv)
        return job

    def cycle(self, tag, run_id, attempt=1, inputs=None, repo=None):
        """The 7.2 workflow: check, store (always), attach when the check passed."""
        repo = repo or self.repo
        for name in (".tallylock", ".deepeval"):
            shutil.rmtree(repo/name, ignore_errors=True)
        job = self.job("check", run_id, attempt, tag, repo)
        check = job.run("action.yml", repo, {**BASE, **(inputs or {})})
        if self.venv is None and (job.temp/"tallylock-venv"/"bin"/"tallylock").exists():
            self.venv = job.temp/"tallylock-venv"
        empty = self.base/"empty"
        empty.mkdir(exist_ok=True)
        store = self.job("store", run_id, attempt, tag, repo).run("store/action.yml", empty)
        attach = None
        if check.outputs.get("verdict") == "pass" and not check.failed and not store.failed:
            attach = self.job("attach", run_id, attempt, tag).run(
                "attach/action.yml", empty, {"store-tip": store.outputs.get("tip", ""), **ATTACH_POLICY})
        return check, store, attach

    def tip(self):
        return h.sh(["git", "rev-parse", f"refs/heads/{BRANCH}"], cwd=self.bare)

    def files(self, commit=None):
        return h.sh(["git", "ls-tree", "-r", "--name-only", commit or self.tip()], cwd=self.bare).splitlines()

    def show(self, path):
        return h.sh(["git", "show", f"{self.tip()}:{path}"], cwd=self.bare)

    def releases(self):
        path = self.base/"gh"/"releases.json"
        return json.loads(path.read_text()) if path.exists() else []

    def rewrite(self, edit, message):
        """Push one ordinary commit to the store branch that changes stored bytes (S-2 must refuse it)."""
        clone = self.base/"tamper"
        shutil.rmtree(clone, ignore_errors=True)
        h.sh(["git", "clone", "-q", "--branch", BRANCH, f"file://{self.bare}", clone])
        edit(clone)
        h.sh(["git", "commit", "-q", "-am", message], cwd=clone)
        h.sh(["git", "push", "-q", "origin", f"HEAD:refs/heads/{BRANCH}"], cwd=clone)

    def force(self, commit):
        h.sh(["git", "update-ref", f"refs/heads/{BRANCH}", commit], cwd=self.bare)


def plans(timeline):
    return sorted({path.split("/")[2] for path in timeline.files() if path.startswith(".tallylock/plans/")})


def release_notes(report, t, tip):
    """The text of a release: none, GitHub's own list of changes, a file, or both. Each time there is no release yet."""
    path, made = t.base/"gh"/"releases.json", []
    (t.base/"empty"/"notes.md").write_text("Our text.\n")
    kept = path.read_text()
    for number, (given, wanted) in enumerate((
            ({}, ["--notes", ""]), ({"generate-notes": "true"}, ["--generate-notes"]),
            ({"notes-file": "notes.md"}, ["--notes-file", "notes.md"]),
            ({"generate-notes": "true", "notes-file": "notes.md"},
             ["--generate-notes", "--notes-file", "notes.md"]))):
        path.write_text("[]")
        job = t.job(f"attach-notes-{number}", 1001, 1, "v0.1.0").run("attach/action.yml", t.base/"empty", {
            "store-tip": tip, "publish": "false", **given, **ATTACH_POLICY})
        calls = [json.loads(line) for line in (t.base/"gh"/"calls.log").read_text().splitlines()]
        create = [row for row in calls if row[:2] == ["release", "create"]][-1]
        made.append([job.code, create[create.index("--title") + 2:] == wanted or create])
    path.write_text(kept)
    report.check("attach asks GitHub for its list of changes with generate-notes, behind the text of notes-file",
                 made == [[0, True]] * 4, str(made))


def main():
    if WORK.exists():
        shutil.rmtree(WORK)
    WORK.mkdir(parents=True)
    report = h.Report("T-4")
    t = Timeline("private", private=True)

    h.sh(["git", "tag", "v0.1.0"], cwd=t.repo)
    check, store, attach = t.cycle("v0.1.0", 1001)
    gate = json.loads(Path(check.outputs["gate-report"]).read_text()) if check.outputs.get("gate-report") else {}
    plan_a = check.outputs.get("plan-id", "")
    tip1 = store.outputs.get("tip", "")
    ok = (check.code == 0 and (gate.get("no_baseline") or {}).get("value") == "first_adoption" and tip1 == t.tip()
          and len(t.show(f".tallylock/plans/{plan_a}/ledger.jsonl").splitlines()) == 3
          and f".tallylock/plans/{plan_a}/gates/1001-1-release.json" in t.files()
          and any(path.endswith("/stdout.log") for path in t.files()))
    report.check("first store (first adoption, full content in a private repository)", ok,
                 f"{check!r} {store!r} tip={tip1}")
    release = next((item for item in t.releases() if item["tag_name"] == "v0.1.0"), {})
    stored_report = json.loads((t.base/"gh"/"assets"/str(release.get("id"))/"tallylock-release-gate.json")
                               .read_text()) if release else {}
    ok = (attach is not None and attach.code == 0 and not release.get("draft") and release.get("immutable")
          and sorted(item["name"] for item in release.get("assets", [])) == sorted(
              [f"tallylock-release-{plan_a[:8]}.tallylock.json", "tallylock-release-gate.json"])
          and stored_report.get("store_tip") == tip1)
    report.check("attach: draft, two assets, publish, store_tip recorded", ok, f"{attach!r} {release}")

    release_notes(report, t, tip1)
    again = t.job("attach-again", 1001, 1, "v0.1.0").run("attach/action.yml", t.base/"empty",
                                                         {"store-tip": tip1, **ATTACH_POLICY})
    state = t.base/"run-1001-1-attach-again"/"tallylock"/"attach-release"/"state.json"
    reasons = json.loads(state.read_text()).get("reasons", []) if state.exists() else []
    report.check("attach refuses a release that is already published", again.code == 3
                 and reasons == ["release_already_published"], f"{again!r} {reasons}")

    second = h.commit(t.repo, "break multiplication", h.break_multiply)
    h.sh(["git", "tag", "v0.2.0"], cwd=t.repo)
    check, store, attach = t.cycle("v0.2.0", 1002)
    plan_b = check.outputs.get("plan-id", "")
    first_blocked = (check.code == 3 and "claim_worse" in check.outputs.get("reasons", "").split()
                     and check.outputs.get("baseline-tag") == "v0.1.0" and attach is None and not store.failed)
    # Review finding 2: a forged pass report for this worse candidate is refused by attach's own gate.
    forged_dir = t.base/"artifacts-forged"/"tallylock-release"
    shutil.copytree(t.base/"artifacts-1002-1"/"tallylock-release", forged_dir)
    forged = json.loads((forged_dir/"tallylock-release-gate.json").read_text())
    forged.update(verdict="pass", code=0, reasons=[], claims={key: "not_worse" for key in forged["claims"]},
                  action={"verdict": "pass", "gate_verdict": "pass", "reasons": []})
    (forged_dir/"tallylock-release-gate.json").write_text(json.dumps(forged))
    github = h.github_env(t.repo, tag="v0.2.0", run_id="1002", attempt="9")
    forged_job = h.Job(t.base/"attach-forged", t.base/"artifacts-forged", github, t.env, venv=t.venv)
    refused = forged_job.run("attach/action.yml", t.base/"empty", {"store-tip": "", **ATTACH_POLICY})
    ok = (refused.code == 3 and "did not confirm the check's report (verdict blocked" in refused.log
          and not any(item["tag_name"] == "v0.2.0" for item in t.releases()))
    report.check("attach refuses a forged pass report for a worse candidate (its own gate blocks)", ok,
                 repr(refused))

    rerun, store2, attach2 = t.cycle("v0.2.0", 1002, attempt=2)
    ledger_b = t.show(f".tallylock/plans/{plan_b}/ledger.jsonl").splitlines() if plan_b else []
    history = h.sh(["git", "rev-list", "--first-parent", t.tip()], cwd=t.bare).split()
    ok = (first_blocked and rerun.code == 3 and rerun.outputs.get("plan-id") == plan_b and len(ledger_b) == 6
          and "6 runs" in rerun.outputs.get("claim-set", "") and len(history) == 3 and attach2 is None
          and "Store continuity: the store tip recorded with the baseline release is an ancestor" in rerun.summary)
    report.check("append: a re-run restores the store and adds attempts (sticky worst)", ok,
                 f"{check!r} {rerun!r} lines={len(ledger_b)} commits={len(history)}")

    h.commit(t.repo, "fix multiplication", h.fix_multiply)
    h.sh(["git", "tag", "v0.2.1"], cwd=t.repo)
    check, store, attach = t.cycle("v0.2.1", 1003)
    ok = (check.code == 0 and check.outputs.get("earlier-plans") == "1 1" and len(plans(t)) == 3
          and plan_a in plans(t) and plan_b in plans(t) and attach is not None and attach.code == 0
          and "1 earlier plan since the baseline, 1 blocked." in check.summary)
    report.check("several plans; earlier blocked plan shown (G-18)", ok, f"{check!r} plans={plans(t)}")
    good_tip = t.tip()

    def truncate(clone):
        path = clone/".tallylock"/"plans"/plan_b/"ledger.jsonl"
        path.write_bytes(b"".join(path.read_bytes().splitlines(keepends=True)[:-1]))

    t.rewrite(truncate, "truncate a ledger")
    h.commit(t.repo, "next commit")
    h.sh(["git", "tag", "v0.2.2"], cwd=t.repo)
    check, store, attach = t.cycle("v0.2.2", 1004)
    ok = check.code == 3 and check.outputs.get("reasons") == "ledger_store_rewritten" and attach is None
    report.check("a truncating store commit is refused (S-2)", ok, repr(check))
    t.force(good_tip)

    def manifest(clone):
        path = clone/".tallylock"/"plans"/plan_a/"manifest.json"
        path.write_bytes(path.read_bytes() + b" ")

    t.rewrite(manifest, "rewrite a manifest")
    check, store, attach = t.cycle("v0.2.2", 1005)
    ok = check.code == 3 and check.outputs.get("reasons") == "ledger_store_rewritten"
    report.check("a rewritten manifest is refused (S-2)", ok, repr(check))
    t.force(good_tip)

    rebuilt = h.sh(["git", "commit-tree", f"{good_tip}^{{tree}}", "-m", "rebuilt store"], cwd=t.bare)
    t.force(rebuilt)
    check, store, attach = t.cycle("v0.2.2", 1006)
    ok = (check.code == 3 and check.outputs.get("reasons") == "ledger_store_rewritten"
          and set(t.files(rebuilt)) == set(t.files(good_tip)))
    report.check("a force-pushed rebuild that keeps every plan is refused (S-8)", ok, repr(check))
    t.force(good_tip)

    check, store, attach = t.cycle("v0.2.2", 1007)
    ok = check.code == 0 and attach is not None and attach.code == 0
    report.check("after the branch is put back, the next tag passes", ok, repr(check))

    # Review finding 3: a stored plan whose head this repository cannot resolve still counts as an earlier plan.
    other = t.base/"other"
    h.sh(["git", "clone", "-q", f"file://{t.repo}", other])
    h.commit(other, "a commit the main repository never sees")
    unseen = h.sh(["git", "rev-parse", "HEAD"], cwd=other)
    t.cycle(None, 3001, repo=other, inputs={"baseline": "none"})
    h.commit(t.repo, "after the unseen plan")
    h.sh(["git", "tag", "v0.2.3"], cwd=t.repo)
    blocked, _, attach = t.cycle("v0.2.3", 1008, inputs={"on-earlier-blocked": "block"})
    unseen_plan = next((name for name in plans(t) if t.show(f".tallylock/plans/{name}/manifest.json").count(unseen)),
                       "")
    ok = (bool(unseen_plan) and blocked.code == 3 and "earlier_plan_unknown_head" in blocked.outputs.get("reasons", "")
          and f"plan {unseen_plan[:8]}" in blocked.summary and attach is None)
    report.check("an earlier plan with an unresolvable head blocks under on-earlier-blocked: block", ok,
                 f"{blocked!r} plan={unseen_plan[:8]}")
    # Closure check of finding 3: the uploaded and the stored gate report say blocked, so B-1a and G-18 never
    # read this run as a pass, and attach run under if: always() refuses it.
    plan_c = blocked.outputs.get("plan-id", "")
    stored = [json.loads(t.show(path)) for path in t.files()
              if plan_c and path.startswith(f".tallylock/plans/{plan_c}/gates/")]
    uploaded = json.loads((t.base/"artifacts-1008-1"/"tallylock-release"/"tallylock-release-gate.json").read_text())
    reasons = [item["code"] for item in uploaded.get("reasons", []) if item.get("severity") == "block"]
    always = t.job("attach", 1008, 1, "v0.2.3").run("attach/action.yml", t.base/"empty",
                                                     {"store-tip": "", **ATTACH_POLICY})
    ok = (len(stored) == 1 and all(item["verdict"] == "blocked" for item in stored)
          and stored[0].get("action", {}).get("gate_verdict") == "pass" and uploaded["verdict"] == "blocked"
          and uploaded["code"] == 3 and "earlier_plan_unknown_head" in reasons
          and uploaded["action"] == {"verdict": "blocked", "gate_verdict": "pass",
                                     "reasons": ["earlier_plan_unknown_head"]}
          and "TallyLock release check: blocked." in blocked.summary
          and "TallyLock release check: passed." not in blocked.summary
          and uploaded["trust"][0].endswith("was worse than the baseline's, by the baseline's tolerance. It blocks for "
                                            "the reason named here as Blocked.")
          and uploaded["trust"][0] in blocked.summary
          and always.code == 3 and "does not say pass" in always.log
          and not any(item["tag_name"] == "v0.2.3" for item in t.releases()))
    report.check("that block is in the uploaded and stored gate report, and attach under if: always() refuses it",
                 ok, f"stored={[item['verdict'] for item in stored]} uploaded={uploaded.get('verdict')} {always!r}")
    warned, _, attach = t.cycle("v0.2.3", 1009)
    ok = (warned.code == 0 and "unknown ancestry (is a warning)" in warned.summary and attach is not None
          and attach.code == 0)
    report.check("the same plan only warns under on-earlier-blocked: warn", ok, repr(warned))
    h.sh(["git", "push", "-q", f"file://{t.bare}", "HEAD:refs/heads/elsewhere"], cwd=other)
    found, _, _ = t.cycle("v0.2.3", 1010)
    ok = found.code == 0 and found.outputs.get("earlier-plans") == "1 0" and "unknown ancestry" not in found.summary
    report.check("and counts like any other when its commit, which the clone lacks, is on the server", ok, repr(found))

    p = Timeline("public", private=False)
    h.sh(["git", "tag", "v0.1.0"], cwd=p.repo)
    p.venv = t.venv
    check, store, attach = p.cycle("v0.1.0", 2001)
    files = p.files()
    redacted = [path for path in files if path.endswith("/redacted.json")]
    ok = (check.code == 0 and not any(path.endswith(("stdout.log", "stderr.log", "1-export.json")) for path in files)
          and len(redacted) == 3 and "redacted content (public repository)" in store.summary)
    report.check("public repository stores a redacted plan (no stdout.log in the branch)", ok,
                 f"{check!r} {store!r} {files}")
    uploaded = [path.relative_to(p.base).as_posix() for path in (p.base/"artifacts-2001-1").rglob("*")
                 if path.is_file()]
    ok = (bool(uploaded) and any(path.endswith("/redacted.json") for path in uploaded)
          and not any(path.endswith(("stdout.log", "stderr.log")) or "/import/" in path for path in uploaded))
    report.check("public repository uploads a redacted ledger artifact (no outputs in any artifact)", ok,
                 f"{uploaded}")
    rerun, store2, _ = p.cycle("v0.1.0", 2001, attempt=2)
    third, store3, _ = p.cycle("v0.1.0", 2001, attempt=3)
    redacted = [path for path in p.files() if path.endswith("/redacted.json")]
    ok = (rerun.outputs.get("reasons") == "no_baseline" and third.outputs.get("reasons") == "no_baseline"
          and len(redacted) == 9 and not store2.failed and not store3.failed)
    report.check("redacted appends pass the history check (re-run after its own release: not_found)", ok,
                 f"{rerun!r} {third!r} redacted={len(redacted)}")
    return report.finish()


if __name__ == "__main__":
    sys.exit(main())
