"""T-3: offline scenarios of the check on a fixture repository made in RUNNER_TEMP.

Timestamps off (tsa: false, require-timestamp: false), no ledger store, a committed file: baseline. rule: exact: these
are the v1 behaviors, which v2 keeps. The noise rule is tested in tb_branch.py and tc_comment.py.
Usage: python3 test/t3_offline.py [WORK_DIR]
"""
import json
import os
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import harness as h  # noqa: E402

WORK = Path(sys.argv[1] if len(sys.argv) > 1 else os.environ.get("RUNNER_TEMP", "/tmp"))/"t3"
BASE = {"lock": "evals/lock.json", "command": json.dumps(h.COMMAND), "import": h.IMPORT, "tsa": "false",
        "require-timestamp": "false", "ledger-store": "none", "repeat": "3", "rule": "exact"}
CLASSIC = json.dumps(["python3", "evals/run_eval.py", "--seed", "{seed}", "--classic"])
MASK = "::add-mask::"


def main():
    if WORK.exists():
        shutil.rmtree(WORK)
    WORK.mkdir(parents=True)
    report = h.Report("T-3")
    repo = h.make_fixture(WORK/"repo")
    first = h.sh(["git", "rev-parse", "HEAD"], cwd=repo)
    h.sh(["git", "tag", "v0.1.0"], cwd=repo)
    venv = None
    # A stand-in gh with no releases, for the cases whose baseline is a release.
    gh_dir = WORK/"gh"
    gh_dir.mkdir(exist_ok=True)
    mock = {"PATH": f"{h.ROOT/'test'/'mock'}:{h.os.environ['PATH']}", "MOCK_GH_DIR": str(gh_dir),
            "MOCK_GH_GITDIR": str(repo)}

    def job(case, tag=None, sha=None, event="push", inputs=None, cwd=None, extra=None):
        nonlocal venv
        for name in (".tallylock", ".deepeval"):
            shutil.rmtree((cwd or repo)/name, ignore_errors=True)
        run = h.Job(WORK/f"job-{case}", WORK/f"artifacts-{case}", h.github_env(cwd or repo, tag=tag, sha=sha,
                                                                             event=event), extra, venv=venv)
        result = run.run("action.yml", cwd or repo, {**BASE, **(inputs or {})})
        if venv is None and (run.temp/"tallylock-venv"/"bin"/"tallylock").exists():
            venv = run.temp/"tallylock-venv"
        return result

    # The baseline: the first release's receipt file, committed in the repository.
    base = job("baseline", tag="v0.1.0", inputs={"baseline": "none"})
    report.check("baseline run (baseline: none)", base.outputs.get("verdict") == "pass" and base.code == 0,
                 repr(base))
    receipt = Path(base.outputs.get("receipt", "/missing"))
    (repo/"baselines").mkdir()
    shutil.copyfile(receipt, repo/"baselines"/"v0.1.0.tallylock.json")
    second = h.commit(repo, "commit the v0.1.0 receipt as the baseline")
    h.sh(["git", "tag", "v0.2.0"], cwd=repo)
    file_baseline = {"baseline": "file:baselines/v0.1.0.tallylock.json"}

    result = job("pass", tag="v0.2.0", inputs=file_baseline)
    ok = (result.code == 0 and result.outputs.get("verdict") == "pass"
          and all(result.outputs.get(key) == "not_worse" for key in ("pass-rate", "cost", "interventions"))
          and "TallyLock release check: passed." in result.summary)
    report.check("pass", ok, repr(result))

    h.sh(["git", "checkout", "-q", "-B", "worse", second], cwd=repo)
    h.commit(repo, "break multiplication", h.break_multiply)
    h.sh(["git", "tag", "v0.3.0-worse"], cwd=repo)
    result = job("worse", tag="v0.3.0-worse", inputs=file_baseline)
    # The page of the run shows these lines beside GitHub's "Process completed with exit code 3."
    acted = [line for line in h.commands(result.log) if not line.startswith(MASK)]
    title = "title=TallyLock release check::"
    ok = (result.code == 3 and result.outputs.get("verdict") == "blocked"
          and "claim_worse" in result.outputs.get("reasons", "").split()
          and result.outputs.get("pass-rate") == "worse"
          and f"::error {title}This commit did worse than the baseline, by more than this check lets pass. The job "
              "summary has the numbers." in acted
          and acted[-1] == f"::notice {title}Exit code 3 does not mean that the check crashed. It means that the check "
                           "found a reason to fail. The job summary names that reason.")
    report.check("worse", ok, f"{result!r} {acted}")

    h.sh(["git", "checkout", "-q", "-B", "lock-change", second], cwd=repo)
    tallylock = venv/"bin"/"tallylock"
    h.sh(["python3", "evals/run_eval.py", "--seed", "ref", "--out", WORK/"ref.json"], cwd=repo)
    (repo/"evals"/"lock.json").unlink()
    h.sh([tallylock, "lock", "new", "--profile", "deepeval-test-run-v1", "--cases-from", WORK/"ref.json",
          "--name", "fixture arithmetic set, second lock", "--pass-rule", "evals/rules/pass-rule.json",
          "--cost", "evals/rules/cost.json", "--interventions", "evals/rules/interventions.json",
          "--out", "evals/lock.json"], cwd=repo)
    h.commit(repo, "a new lock")
    h.sh(["git", "tag", "v0.3.0-lock"], cwd=repo)
    result = job("lock-change", tag="v0.3.0-lock", inputs=file_baseline)
    ok = result.code == 3 and "lock_changed" in result.outputs.get("reasons", "").split()
    report.check("lock change", ok, repr(result))

    h.sh(["git", "checkout", "-q", "-B", "dirty", second], cwd=repo)
    cases = repo/"evals"/"cases.json"
    original = cases.read_text()
    cases.write_text(original + "\n")
    result = job("dirty", tag="v0.2.0", inputs=file_baseline)
    cases.write_text(original)
    ok = (result.code == 3 and result.outputs.get("reasons") == "candidate_dirty"
          and result.outputs.get("receipt") == "" and "::Exit code 3 does not mean" in result.log)
    report.check("dirty tree", ok, repr(result))

    h.sh(["git", "checkout", "-q", "--detach", second], cwd=repo)
    h.sh(["git", "tag", "-a", "v0.2.0-annotated", "-m", "an annotated tag"], cwd=repo)
    tag_object = h.sh(["git", "rev-parse", "refs/tags/v0.2.0-annotated"], cwd=repo)
    result = job("annotated-tag", tag="v0.2.0-annotated", sha=tag_object, inputs=file_baseline)
    gate = json.loads(Path(result.outputs.get("gate-report", "/missing")).read_text()) \
        if result.outputs.get("gate-report") else {}
    ok = (tag_object != second and result.code == 0 and result.outputs.get("verdict") == "pass"
          and gate.get("candidate", {}).get("head") == second)
    report.check("annotated tag (GITHUB_SHA is the tag object)", ok, repr(result))

    classic = {"mode": "record", "command": CLASSIC, "lock": "", "import": ""}
    result = job("classic-record", tag="v0.2.0", inputs=classic)
    report.check("classic plan in record mode", result.code == 0 and result.outputs.get("verdict") == "recorded",
                 repr(result))
    result = job("classic-dead", tag="v0.2.0", inputs={**classic, "command": '["python3", "-c", "raise SystemExit(1)"]'})
    kept = [path.name for path in (WORK/"artifacts-classic-dead"/"tallylock-release").glob("*")]
    report.check("record mode without results: exit 3, and both files are kept as evidence", result.code == 3
                 and result.outputs.get("reasons") == "no_results" and len(kept) == 2, f"{result!r} {kept}")

    result = job("classic-gate", tag="v0.2.0", inputs={**classic, "mode": "gate"})
    ok = (result.code == 2 and result.outputs.get("verdict") == "error"
          and "A release check needs a lock" in result.log and not (WORK/"job-classic-gate"/"tallylock").joinpath(
              "out").exists())
    report.check("classic plan in gate mode (exit 2)", ok, repr(result))

    shallow = WORK/"shallow"
    h.sh(["git", "clone", "-q", "--depth", "1", "--branch", "v0.2.0", f"file://{repo}", shallow])
    result = job("shallow", tag="v0.2.0", sha=second, cwd=shallow, inputs={"baseline": "release:previous"},
                 extra=mock)
    ok = (result.code == 2 and result.outputs.get("reasons") == "shallow_clone"
          and "This check did not complete, so it does not say whether anything got worse." in result.summary
          and "two receipt files" not in result.summary and "Exit code 3" not in result.log)
    report.check("shallow clone (exit 2), and the summary does not say that two files were compared", ok,
                 f"{result!r} {result.summary[:600]}")

    result = job("pull-request-target", tag="v0.2.0", event="pull_request_target", inputs=file_baseline)
    ok = result.code == 2 and "Never run an eval on pull_request_target" in result.log
    report.check("pull_request_target (exit 2)", ok, repr(result))

    hostile = json.dumps(h.COMMAND + ["--hostile"])
    result = job("hostile-output", tag="v0.2.0", inputs={**file_baseline, "command": hostile})
    acted = [line for line in h.commands(result.log) if not line.startswith(MASK)]
    masks = [line for line in h.commands(result.log) if line.startswith(MASK)]
    ok = (result.code == 0 and result.outputs.get("verdict") == "pass" and not acted
          and "::set-env name=TALLYLOCK_HOSTILE::1" in result.log and "hostile" not in "".join(masks))
    report.check("hostile command output makes no workflow command", ok, f"{result!r} acted={acted} masks={masks}")

    result = job("checkout-mismatch", tag="v0.2.0", sha=first, inputs=file_baseline)
    ok = result.code == 2 and result.outputs.get("reasons") == "checkout_mismatch"
    report.check("checkout mismatch (exit 2)", ok, repr(result))

    # Review finding 1: the eval gets no file command channel, and what it writes to those files is undone.
    command = json.dumps(h.COMMAND + ["--file-commands"])
    result = job("file-commands", tag="v0.2.0", inputs={**file_baseline, "command": command})
    commands = WORK/"job-file-commands"/"_runner_file_commands"
    leaked = [path.name for path in commands.iterdir() if "TALLYLOCK_HOSTILE" in path.read_text()]
    ok = (result.code == 5 and result.outputs.get("verdict") == "error" and not leaked
          and "file command variables seen by the eval: none" in result.log
          and "The eval wrote to the runner's workflow command files" in result.log
          and not (commands/"add_path_planted").exists())
    report.check("the eval cannot write GITHUB_ENV, GITHUB_PATH, GITHUB_STEP_SUMMARY or the file command files", ok,
                 f"{result!r} leaked={leaked}")

    # Review finding 1: a later step refuses to run when the recorded interpreter changed.
    record = WORK/"job-pass"/"tallylock"/"check-release"/"interpreter"
    lines = record.read_text().splitlines()
    record.write_text(lines[0] + "\n" + "0" * 64 + "\n")
    proc = h.subprocess.run(["bash", str(h.ROOT/"scripts"/"run.sh"), "check", "summary"], capture_output=True,
                            text=True, env={**h.os.environ, "RUNNER_TEMP": str(WORK/"job-pass"), "TL_NAME": "release"})
    ok = proc.returncode == 5 and "The Python interpreter changed after the first step" in proc.stdout
    report.check("a changed interpreter stops every later step", ok, proc.stdout + proc.stderr)

    # Closure check of finding 1: a missing install record fails closed instead of skipping the check.
    record.write_text("\n".join(lines) + "\n")
    state = record.parent/"state.json"
    value = json.loads(state.read_text())
    value.pop("venv_digest", None)
    state.write_text(json.dumps(value))
    proc = h.subprocess.run(["bash", str(h.ROOT/"scripts"/"run.sh"), "check", "gate"], capture_output=True,
                            text=True, env={**h.os.environ, "RUNNER_TEMP": str(WORK/"job-pass"), "TL_NAME": "release"})
    ok = proc.returncode == 5 and "The TallyLock install changed after the eval ran" in proc.stdout
    report.check("a missing install record stops a later step (fails closed)", ok, proc.stdout + proc.stderr)

    # Review finding 4: an explicit release baseline that does not exist is exit 2, not "no baseline".
    h.sh(["git", "checkout", "-q", "--detach", second], cwd=repo)
    result = job("missing-release", tag="v0.2.0", inputs={"baseline": "release:v9.9.9"}, extra=mock)
    ok = (result.code == 2 and result.outputs.get("verdict") == "error"
          and "The baseline release named by input baseline was not found" in result.log)
    report.check("release:<tag> naming a missing release (exit 2)", ok, repr(result))

    # Review finding 8: a shallow clone with a file: baseline names the shallow clone, not the ancestry.
    result = job("shallow-file", tag="v0.2.0", sha=second, cwd=shallow, inputs=file_baseline)
    ok = (result.code == 2 and result.outputs.get("reasons") == "shallow_clone"
          and "not in this shallow clone" in result.log)
    report.check("shallow clone with a file: baseline (exit 2, shallow_clone)", ok, repr(result))
    return report.finish()


if __name__ == "__main__":
    sys.exit(main())
