"""T-S: attach with sign: true, offline, with a stand-in gh and a fake `tallylock label` (v1.1.0, step 5 Part 6).

The check and the store run for real. The attach job's signing install is a fake tallylock that answers
`--version`, `label sign` and `label verify` as FAKE_LABEL_* say, and logs its arguments. A copy of this repository
ships requirements/sign/tallylock-<version>.txt, so A-S3 finds a signing file.
Usage: python3 test/ts_sign.py [WORK_DIR]
"""
import importlib.util
import json
import os
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import harness as h  # noqa: E402
import t4_store  # noqa: E402

WORK = Path(sys.argv[1] if len(sys.argv) > 1 else os.environ.get("RUNNER_TEMP", "/tmp"))/"ts"
REAL_ROOT = h.ROOT
FAKE = r'''#!/usr/bin/env python3
"""A fake tallylock for the attach signing step: --version, label sign and label verify."""
import json, os, sys
from pathlib import Path
args = sys.argv[1:]
with open(os.environ["FAKE_LABEL_LOG"], "a") as log:
    log.write(json.dumps(args) + "\n")
if args == ["--version"]:
    print(os.environ["FAKE_LABEL_VERSION"])
    sys.exit(0)
mode = os.environ.get("FAKE_LABEL_MODE", "ok")
if args[:2] == ["label", "sign"]:
    receipt = Path(args[2])
    if mode == "no-token":
        print(json.dumps({"format": "tallylock.label-sign.v1", "code": 2, "state": "no_identity_token"}))
        sys.exit(2)
    if mode == "sigstore-down":
        print(json.dumps({"format": "tallylock.label-sign.v1", "code": 5, "state": "sigstore_failed"}))
        sys.exit(5)
    label = receipt.with_name(receipt.name[:-5] + ".label.sigstore.json")
    label.write_text(json.dumps({"mediaType": "application/vnd.dev.sigstore.bundle.v0.3+json", "fake": True}))
    problem = None
    if mode == "old-root":
        problem = {"stage": 7, "state": "trust_root_outdated", "text": "Readers with TallyLock 0.2.0b3 or older need tallylock label verify --tuf (or --trusted-root) for this label, until a TallyLock release whose bundled root is dated 2027-03-01 or later."}
    print(json.dumps({"format": "tallylock.label-sign.v1", "code": 0, "state": "signed", "identity": "x",
                      "bundled_root_verifies": problem is None, "bundled_root_problem": problem}))
    sys.exit(0)
if args[:2] == ["label", "verify"]:
    digest = os.environ.get("FAKE_LABEL_DIGEST")
    binding = os.environ.get("FAKE_LABEL_BINDING", "matched")
    # As tallylock 0.2.0b3: a declared tag passes only with --allow-declared-tag (spec r2.2).
    allowed = binding == "matched" or (binding == "tag_declared" and "--allow-declared-tag" in args)
    code = 0 if allowed else 3
    repo = os.environ["GITHUB_REPOSITORY"]
    print(json.dumps({"format": "tallylock.label-verify.v1", "code": code,
                      "state": "signed" if code == 0 else "github_commit_" + ("tag_declared" if binding == "tag_declared" else "unverified"),
                      "signer": {"identity": f"https://github.com/{repo}/.github/workflows/release.yml@{os.environ['GITHUB_REF']}",
                                 "github": {"digest": digest, "commit_binding": binding}},
                      "log": {"log_index": 4242}}))
    sys.exit(code)
sys.exit(9)
'''


class Signing(t4_store.Timeline):
    """A Timeline whose attach job gets the fake signing install."""

    def __init__(self, name, private):
        super().__init__(name, private)
        self.log = self.base/"fake-label.log"

    def attach(self, label, run_id, tag, inputs, *, event="push", env=None, ref_tag=None):
        github = h.github_env(self.repo, tag=ref_tag or tag, run_id=str(run_id), server=f"file://{self.server}",
                              event=event)
        github["GITHUB_REPOSITORY_ID"] = "812345678"
        extra = {**self.env, "FAKE_LABEL_LOG": str(self.log), "FAKE_LABEL_VERSION": VERSION, **(env or {})}
        job = h.Job(self.base/f"run-{run_id}-1-{label}", self.base/f"artifacts-{run_id}-1", github, extra)
        fake = job.temp/"tallylock-sign-venv"/"bin"/"tallylock"
        fake.parent.mkdir(parents=True)
        fake.write_text(FAKE)
        fake.chmod(0o755)
        self.log.write_text("")
        result = job.run("attach/action.yml", self.base/"empty",
                         {"store-tip": "", **t4_store.ATTACH_POLICY, "sign": "true", **inputs})
        state = job.temp/"tallylock"/"attach-release"/"state.json"
        result.state = json.loads(state.read_text()) if state.exists() else {}
        result.calls = [json.loads(line) for line in self.log.read_text().splitlines()]
        return result

    def check_and_store(self, tag, run_id):
        """The check and the store for a tag; attach is run separately with sign inputs."""
        for name in (".tallylock", ".deepeval"):
            shutil.rmtree(self.repo/name, ignore_errors=True)
        job = self.job("check", run_id, 1, tag)
        check = job.run("action.yml", self.repo, t4_store.BASE)
        if self.venv is None and (job.temp/"tallylock-venv"/"bin"/"tallylock").exists():
            self.venv = job.temp/"tallylock-venv"
        (self.base/"empty").mkdir(exist_ok=True)
        store = self.job("store", run_id, 1, tag).run("store/action.yml", self.base/"empty")
        return check, store


VERSION = ""


def load_action(root):
    spec = importlib.util.spec_from_file_location("tallylock_action_copy", root/"scripts"/"tallylock_action.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def main():
    global VERSION
    if WORK.exists():
        shutil.rmtree(WORK)
    WORK.mkdir(parents=True)
    report = h.Report("T-S")
    t4_store.WORK = WORK

    # requirements_file() never lists requirements/sign/, and sign: true needs a signing file (A-S3, build step 9).
    copy = WORK/"action"
    shutil.copytree(REAL_ROOT, copy, ignore=shutil.ignore_patterns(".git"))
    version_key = load_action(REAL_ROOT).version_key
    base_files = sorted((path.name for path in (copy/"requirements").glob("tallylock-*.txt")),
                        key=lambda name: version_key(name[len("tallylock-"):-len(".txt")]))
    VERSION = base_files[-1][len("tallylock-"):-len(".txt")]
    (copy/"requirements"/"sign").mkdir(exist_ok=True)
    shutil.copyfile(copy/"requirements"/base_files[-1], copy/"requirements"/"sign"/base_files[-1])
    (copy/"requirements"/"sign"/"tallylock-9.9.9.txt").write_text("# a sign file with no base file\n")
    action = load_action(copy)
    newest, _ = action.requirements_file("")
    try:
        action.requirements_file("9.9.9")
        refused = None
    except action.Stop as stop:
        refused = stop.code
    report.check("requirements_file() lists only the files directly in requirements/", newest == VERSION
                 and refused == 2 and "9.9.9" not in "".join(base_files), f"{newest} {refused}")
    real = load_action(REAL_ROOT)
    shipped = {path.name for path in (REAL_ROOT/"requirements"/"sign").glob("*.txt")} \
        if (REAL_ROOT/"requirements"/"sign").is_dir() else set()
    try:
        real.sign_requirements_file(VERSION)
        missing = None
    except real.Stop as stop:
        missing = (stop.code, stop.reason)
    report.check("sign: true with a version that has no sign file is exit 2, sign_not_shipped",
                 f"tallylock-{VERSION}.txt" in shipped or missing == (2, "sign_not_shipped"), repr(missing))
    report.check("A-S7: the baseline finder never takes a label for a receipt",
                 action.asset_re("release").fullmatch("tallylock-release-3f2a9c1d.tallylock.json") is not None
                 and action.asset_re("release").fullmatch("tallylock-release-3f2a9c1d.tallylock.label.sigstore.json")
                 is None)
    h.ROOT = copy

    t = Signing("public", private=False)
    h.sh(["git", "tag", "v0.1.0"], cwd=t.repo)
    check, store = t.check_and_store("v0.1.0", 2001)
    head = h.sh(["git", "rev-parse", "v0.1.0^{commit}"], cwd=t.repo)
    report.check("the check and the store pass", check.code == 0 and not store.failed, f"{check!r} {store!r}")

    def nothing_created(result):
        return not any(item["tag_name"] == "v0.1.0" for item in t.releases())

    # A-S1: only a tag push of the tag being released.
    result = t.attach("dispatch", 2001, "v0.1.0", {"tag": "v0.1.0"}, event="workflow_dispatch")
    report.check("A-S1: sign on workflow_dispatch is exit 2, sign_needs_tag_push", result.code == 2
                 and result.state.get("reasons") == ["sign_needs_tag_push"] and not result.calls
                 and nothing_created(result), f"{result!r} {result.state}")
    h.sh(["git", "tag", "v0.1.0-other"], cwd=t.repo)
    result = t.attach("other-tag", 2001, "v0.1.0", {"tag": "v0.1.0"}, ref_tag="v0.1.0-other")
    report.check("A-S1: a release tag that is not the pushed tag is exit 2", result.code == 2
                 and result.state.get("reasons") == ["sign_needs_tag_push"], f"{result!r}")

    # A-S2: private and internal repositories need sign-private-repository.
    for visibility in ("private", "internal"):
        result = t.attach(f"vis-{visibility}", 2001, "v0.1.0", {}, env={"MOCK_GH_VISIBILITY": visibility,
                                                                        "FAKE_LABEL_DIGEST": head})
        report.check(f"A-S2: visibility {visibility} is exit 2, sign_private_repository, nothing signed",
                     result.code == 2 and result.state.get("reasons") == ["sign_private_repository"]
                     and not any(call[:2] == ["label", "sign"] for call in result.calls) and nothing_created(result),
                     f"{result!r} {result.state}")

    # A-S4a: a tag that peels to another commit.
    result = t.attach("peel-other", 2001, "v0.1.0", {}, env={"MOCK_GH_REF_OVERRIDE": "ab" * 20,
                                                            "FAKE_LABEL_DIGEST": head})
    report.check("A-S4a: a tag that peels to another commit is exit 3, nothing signed or created", result.code == 3
                 and result.state.get("reasons") == ["sign_tag_not_plan_head"] and not result.calls
                 and nothing_created(result), f"{result!r} {result.state}")

    # A-S4a: an API that cannot be read is operational (exit 5); a peel to something that is not a commit is exit 3.
    for label, env, code, why in (("peel-api-down", {"MOCK_GH_REF_FAIL": "1"}, 5, "an unreadable tag API"),
                                  ("peel-garbled", {"MOCK_GH_REF_OVERRIDE": head, "MOCK_GH_REF_TYPE": "kommit"}, 5,
                                   "an API answer out of shape"),
                                  ("peel-tree", {"MOCK_GH_REF_OVERRIDE": head, "MOCK_GH_REF_TYPE": "tree"}, 3,
                                   "a tag that peels to a tree")):
        result = t.attach(label, 2001, "v0.1.0", {}, env={**env, "FAKE_LABEL_DIGEST": head})
        reasons = ["sign_tag_not_plan_head"] if code == 3 else []
        report.check(f"A-S4a: {why} is exit {code}, nothing signed or created", result.code == code
                     and (result.state.get("reasons") or []) == reasons and not result.calls
                     and nothing_created(result), f"{result!r} {result.state}")

    # A-S6: signing failures stop the job before the draft exists.
    for mode, code, reason in (("no-token", 2, "no_identity_token"), ("sigstore-down", 5, "sign_failed")):
        result = t.attach(f"fail-{mode}", 2001, "v0.1.0", {}, env={"FAKE_LABEL_MODE": mode, "FAKE_LABEL_DIGEST": head})
        report.check(f"A-S6: {mode} is exit {code}, {reason}, and no draft exists", result.code == code
                     and result.state.get("reasons") == [reason] and nothing_created(result)
                     and ("id-token: write" in result.log) == (mode == "no-token"), f"{result!r} {result.state}")

    # A-S4 and A-S5: the certificate's .1.13 and the reader's check.
    for label, env, why in (("digest-other", {"FAKE_LABEL_DIGEST": "cd" * 20}, "a .1.13 that is neither the object nor "
                                                                                 "the plan head"),
                            ("unverified", {"FAKE_LABEL_DIGEST": head, "FAKE_LABEL_BINDING": "unverified"},
                             "an unverified commit binding")):
        result = t.attach(label, 2001, "v0.1.0", {}, env=env)
        report.check(f"A-S4/A-S5: {why} is exit 5, label_check_failed, and no draft exists", result.code == 5
                     and result.state.get("reasons") == ["label_check_failed"] and nothing_created(result),
                     f"{result!r} {result.state}")

    # A lightweight tag: signed, three assets, the reader's command in the summary.
    result = t.attach("signed", 2001, "v0.1.0", {}, env={"FAKE_LABEL_DIGEST": head})
    release = next((item for item in t.releases() if item["tag_name"] == "v0.1.0"), {})
    names = sorted(item["name"] for item in release.get("assets", []))
    sign_call = next((call for call in result.calls if call[:2] == ["label", "sign"]), [])
    verify_call = next((call for call in result.calls if call[:2] == ["label", "verify"]), [])
    ok = (result.code == 0 and len(names) == 3 and any(name.endswith(".tallylock.label.sigstore.json") for name in names)
          and sign_call[3:] == ["--git-tag-ref", "refs/tags/v0.1.0", "--git-tag-object", head, "--public-log-ok",
                                "--json"]
          and verify_call[4:] == ["--github", "owner/demo", "--repository-id", "812345678", "--allow-declared-tag",
                                 "--tuf", "--json"]
          and "tallylock label verify " in result.summary and "--github owner/demo" in result.summary
          and "commit binding matched" in result.summary and "Rekor log entry 4242" in result.summary)
    report.check("A lightweight tag: label signed with the commit as object, three assets, the reader command", ok,
                 f"{result!r} {names} {sign_call} {verify_call} {result.summary[-600:]}")
    verified = [call for call in t.gh_calls() if call[:2] == ["release", "verify-asset"]]
    report.check("Step 5 of 6.3: verify-asset on all three files of the immutable release",
                 len(verified) == 3 and release.get("immutable"), f"{verified}")

    # An annotated tag: the object is the tag object; an outdated bundled root adds the reader sentence.
    h.commit(t.repo, "a second release")
    h.sh(["git", "tag", "-a", "v0.2.0", "-m", "annotated"], cwd=t.repo, extra=h.GIT_ID)
    head = h.sh(["git", "rev-parse", "v0.2.0^{commit}"], cwd=t.repo)
    check, store = t.check_and_store("v0.2.0", 2002)
    tag_object = h.sh(["git", "rev-parse", "refs/tags/v0.2.0"], cwd=t.repo)
    result = t.attach("annotated", 2002, "v0.2.0", {}, env={"FAKE_LABEL_DIGEST": head, "FAKE_LABEL_MODE": "old-root"})
    sign_call = next((call for call in result.calls if call[:2] == ["label", "sign"]), [])
    ok = (check.code == 0 and result.code == 0 and tag_object != head
          and sign_call[3:7] == ["--git-tag-ref", "refs/tags/v0.2.0", "--git-tag-object", tag_object]
          and "dated 2027-03-01 or later" in result.summary)
    report.check("An annotated tag: the tag object from the API, and the bundled-root sentence in the summary", ok,
                 f"{check!r} {result!r} {sign_call} {result.summary[-400:]}")
    baseline_tag = check.outputs.get("baseline-tag")
    report.check("A-S7: the next check took the receipt, not the label, of the signed v0.1.0 release",
                 baseline_tag == "v0.1.0" and check.outputs.get("verdict") == "pass", f"{check!r}")

    # A private repository that allows signing.
    p = Signing("private", private=True)
    h.sh(["git", "tag", "v0.1.0"], cwd=p.repo)
    check, store = p.check_and_store("v0.1.0", 3001)
    head = h.sh(["git", "rev-parse", "v0.1.0^{commit}"], cwd=p.repo)
    result = p.attach("allowed", 3001, "v0.1.0", {"sign-private-repository": "true"}, env={"FAKE_LABEL_DIGEST": head})
    report.check("A-S2: sign-private-repository: true allows a private repository", result.code == 0
                 and len(next(item for item in p.releases() if item["tag_name"] == "v0.1.0")["assets"]) == 3,
                 f"{result!r} {result.state}")

    # A declared tag passes A-S5 through --allow-declared-tag, and the reader's command carries it.
    h.sh(["git", "tag", "v0.1.1"], cwd=p.repo)
    check, store = p.check_and_store("v0.1.1", 3002)
    result = p.attach("declared", 3002, "v0.1.1", {"sign-private-repository": "true"},
                      env={"FAKE_LABEL_DIGEST": head, "FAKE_LABEL_BINDING": "tag_declared"})
    report.check("A-S5: commit binding tag_declared passes, and the summary command adds --allow-declared-tag",
                 check.code == 0 and result.code == 0 and "commit binding tag_declared" in result.summary
                 and "--github owner/demo --allow-declared-tag" in result.summary,
                 f"{check!r} {result!r} {result.summary[-400:]}")
    return report.finish()


def _gh_calls(self):
    path = self.base/"gh"/"calls.log"
    return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []


Signing.gh_calls = _gh_calls


if __name__ == "__main__":
    sys.exit(main())
