"""TallyLock release check: the steps of action.yml, store/action.yml, attach/action.yml and comment/action.yml.

Each composite step runs one phase: python3 -I tallylock_action.py check|store|attach|comment PHASE.
Inputs arrive as TL_* environment variables set from `inputs` in each step's `env:` block, never written
into a script. State passes between the steps of one action through files under RUNNER_TEMP. Whatever a
command prints runs between ::stop-commands:: markers, so it can never become a workflow command, and
annotations come only from the fixed sentences below. Standard library only: it runs on the runner's python3.
"""
import base64
import hashlib
import heapq
import io
import itertools
import json
import os
import posixpath
import re
import secrets
import shutil
import stat
import subprocess
import sys
import tarfile
import time
import urllib.parse
import traceback
import unicodedata
import zipfile
import zlib
from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path

NAME_RE = re.compile(r"[a-z0-9][a-z0-9-]{0,31}\Z")
TAG_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._+/-]{0,127}\Z")
COMMIT_RE = re.compile(r"[0-9a-f]{40}(?:[0-9a-f]{24})?\Z")
HEX64_RE = re.compile(r"[0-9a-f]{64}\Z")
CODE_RE = re.compile(r"[a-z][a-z_]{0,63}\Z")
VERSION_RE = re.compile(r"[0-9][0-9A-Za-z.+-]{0,63}\Z")
BRANCH_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._/-]{0,99}\Z")
CLAIMS = ("pass_rate", "cost", "interventions")
TITLE = "TallyLock release check"
BOT_NAME, BOT_EMAIL = "github-actions[bot]", "41898282+github-actions[bot]@users.noreply.github.com"
ROOT = Path(__file__).resolve().parent.parent
RUN_FORMAT = "tallylock.run.v1"
# v1 is the report of rule: exact, v2 of rule: noise.
GATE_FORMATS = ("tallylock.release-gate.v1", "tallylock.release-gate.v2")
# v2 of this action passes options that TallyLock 0.2 does not know.
OLDEST = (0, 3)
# The first TallyLock whose refresh takes --wait. One before it waits up to 30 seconds for a silent service.
WAIT_KNOWN = (0, 3, 2)
# tallylock gate's verdict heading, which the noise rule ends with a word such as ", better", and what follows its
# first trust sentence when the action blocks what the gate did not.
PASS_HEADING = re.compile(r"^## TallyLock release check: (?:passed|recorded)[^\n]*$", re.M)
# The gate's answer in its first line. Since 0.3.8 it can name a release.
ANSWER = r"[a-z](?:[a-z0-9 ,()]|(?<=release )`+[^`\n]+`+)*"
HEADING = re.compile(rf"^(## TallyLock release check: (?:passed|blocked), )({ANSWER})\.$", re.M)
BLOCKED_HEADING = "## TallyLock release check: blocked."
BLOCKED_TRUST = "It blocks for the reason named here as Blocked."
# What tallylock says of a service whose timestamp is there and checked: asked for just now, or before.
STAMPED = ("stamped", "unchanged")

# Inputs of the check (action.yml) and their defaults. test/static_check.py keeps action.yml equal to this.
CHECK_INPUTS = {
    "mode": "gate", "name": "release", "lock": "", "command": "", "import": "", "repeat": "5", "configs": "",
    "setup": "", "dataset": "", "check-files": "", "max-attempts": "", "baseline": "release",
    "baseline-prereleases": "false",
    "on-no-baseline": "first-only", "allow-unknown": "", "on-lock-change": "block", "on-tolerance-widen": "block",
    "max-failed-runs": "0", "on-identical": "", "require-timestamp": "auto",
    "require-immutable-baseline": "auto", "anchor-baseline": "", "rule": "noise", "on-unclear": "warn",
    "min-detectable": "0.10", "score-direction": "", "score-tolerance": "0", "on-command-change": "block",
    "on-dataset-unknown": "warn", "on-earlier-blocked": "warn",
    "ledger-store-content": "auto", "tsa": "true", "tsa-urls": "", "anchor": "false", "ledger-store": "branch",
    "ledger-branch": "tallylock-ledger", "allow-dirty": "false", "tallylock-version": "",
}
# The gate policy: inputs of the check that attach and comment take too, so each can run the gate itself (finding 2).
POLICY_INPUTS = {name: CHECK_INPUTS[name] for name in (
    "baseline", "baseline-prereleases", "on-no-baseline", "allow-unknown", "on-lock-change", "on-tolerance-widen",
    "max-failed-runs", "on-identical", "require-timestamp", "require-immutable-baseline", "anchor-baseline",
    "rule", "on-unclear", "min-detectable", "score-direction", "score-tolerance", "on-command-change",
    "on-dataset-unknown", "allow-dirty")}
# The options only the noise rule knows, and among them those only a plain score uses.
NOISE_INPUTS = ("on-unclear", "min-detectable", "score-direction", "score-tolerance", "on-command-change",
                "on-dataset-unknown")
SCORE_INPUTS = NOISE_INPUTS[3:]
# Report policy fields attach requires to be equal; the store-only ones (store, earlier plans) are left out.
COMPARED_POLICY = ("mode", "name", "baseline", "candidate_commit", "baseline_commit", "baseline_ancestor",
                   "require_immutable_baseline", "anchor", "anchor_commit", "anchor_ancestor", "allow_unknown",
                   "on_lock_change", "on_tolerance_widen", "max_failed_runs", "on_identical", "on_no_baseline",
                   "require_timestamp", "allow_dirty", "record_only", "rule", "on_unclear", "min_detectable",
                   "score_direction", "score_tolerance", "on_command_change", "on_dataset_unknown")
STORE_INPUTS = {"name": "release", "ledger-branch": "tallylock-ledger", "ledger-store-content": "auto",
                "tallylock-version": ""}
ATTACH_INPUTS = {"name": "release", "store-tip": "", "tag": "", "title": "", "notes-file": "",
                 "generate-notes": "false", "prerelease": "false", "publish": "true", "tallylock-version": "",
                 **POLICY_INPUTS, "sign": "false", "sign-private-repository": "false"}
COMMENT_INPUTS = {"name": "release", "check-result": "", "lock": "", "dataset": "", "check-files": "", **POLICY_INPUTS,
                  "tallylock-version": ""}
# The most runs of a plan that a later check may go on with, when nobody sets max-attempts.
OPEN_PLAN = 100

# One fixed sentence per reason code, for annotations and the fallback summary. Never text from a file.
SENTENCES = {
    "candidate_not_valid": "The receipt file with this commit's runs did not pass its own check, so nothing was "
                           "compared.",
    "candidate_unsupported": "The receipt file with this commit's runs has a form that this TallyLock version cannot "
                             "read.",
    "candidate_wrong_commit": "The runs were recorded at another commit than the one that this check is for.",
    "candidate_dirty": "Files that git tracks were changed before the eval ran, so its runs would not be those of "
                       "this commit.",
    "no_timestamp": "The receipt file has no checked timestamp for its newest run, and this check needs one. If no "
                    "timestamp service answered, run the check again later.",
    "candidate_damaged_timestamp": "A timestamp in the receipt file with this commit's runs is damaged or not "
                                   "genuine.",
    "too_many_failed_runs": "More runs failed than max-failed-runs allows. The step log says for each run what went "
                            "wrong.",
    "no_results": "No run of this version gave results, so there is nothing to compare. The step log says for each "
                  "run what was wrong.",
    "mostly_errors": "Half or more of the results of this version are errors or missing, so there is nothing to "
                     "compare. The step log holds what the eval printed.",
    "baseline_no_results": "No run of the baseline gave results, so there is nothing to compare with.",
    "baseline_mostly_errors": "Half or more of the baseline's results are errors or missing, so there is nothing to "
                              "compare with.",
    "few_results": "Fewer than 3 runs gave results, and an answer needs at least 3 on each side.",
    "candidate_no_lock": "This commit's runs were recorded without a lock, so there is no rule for worse. Use a "
                         "lock, or set score-direction to compare the plain score.",
    "no_baseline": "There is no receipt file to compare with, and on-no-baseline does not let that pass.",
    "baseline_not_valid": "The receipt file of the baseline did not pass its own check, so nothing was compared with "
                          "it.",
    "baseline_unsupported": "The receipt file of the baseline has a form that this TallyLock version cannot read. "
                            "Raise tallylock-version.",
    "baseline_no_lock": "The receipt file of the baseline has no lock that fits its results, so its cases cannot be "
                        "compared.",
    "baseline_wrong_commit": "The runs of the baseline were not recorded at the baseline's commit.",
    "baseline_mutable": "The release with the baseline was not shown to be immutable, so somebody could have "
                        "replaced its receipt file.",
    "compare_disagrees": "Two parts of TallyLock do not agree about a receipt file, so nothing was compared. Please "
                         "report this.",
    "lock_changed": "The lock is not the same as the baseline's, so nothing was compared. A person has to decide "
                    "whether that change is right.",
    "tolerance_widened": "The lock now allows a larger loss than the baseline's lock did.",
    "replayed_baseline_export": "A run brought the same results file as a run of the baseline, byte for byte. So the "
                                "eval may not have written a new one.",
    "identical_to_baseline": "Runs have exactly the same results as runs of the baseline. Answers from a cache can "
                             "do that.",
    "identical_case_results": "Runs of this commit have exactly the same results as each other. Answers from a cache "
                              "can do that.",
    "claim_worse": "This commit did worse than the baseline, by more than this check lets pass. The job summary has "
                   "the numbers.",
    "claim_unknown": "A number could not be compared, for example because a cost is missing. The job summary says "
                     "which. Input allow-unknown can let that pass.",
    "claim_unclear": "A result looks worse, but noise could explain that, or some runs disagree with the others. "
                     "This check is set to stop for that (on-unclear: block).",
    "too_few_runs": "There are too few runs or cases to tell a real loss from noise. This does not say that "
                    "something got worse. Raise repeat, or add cases.",
    "unscored_runs": "A finished run has no score, so an average would leave it out.",
    "scores_too_long": "The exact average of these scores is too long to write down, so they were not compared. "
                       "Print scores with a few decimals.",
    "command_changed": "The eval was started with another command than the baseline's, so the scores may not measure "
                       "the same thing. If the command names what you compare, such as the model, set "
                       "on-command-change: accept.",
    "setup_changed": "The recorded setup is not the same as the baseline's, for example another test set, so the "
                     "scores cannot be compared.",
    "dataset_unknown": "TallyLock was not told which test set was used, so it cannot see if it changed. Set the "
                       "input dataset.",
    "branch_baseline_not_found": "GitHub holds no baseline of the base branch for this gate, at the commit this change "
                                 "starts from or before it. The run of the base branch is not done or failed, or its "
                                 "artifact was deleted or has expired, which happens after 90 days by default. Run "
                                 "this workflow on the base branch (Actions, Run workflow), then run this check again. "
                                 "If this change is far behind the base branch, update it first. A pull request that "
                                 "adds this gate to a workflow of the base branch can need on-no-baseline: pass until "
                                 "it is merged.",
    "branch_without_results": "GitHub holds no run of the base branch with usable results for this gate, so nothing "
                              "was compared. Open the base branch's own run in Actions, repair what is wrong there, "
                              "and choose Re-run all jobs. Then run this check again. If this pull request is the "
                              "repair, somebody who may bypass the check has to merge it.",
    "baseline_expired": "The artifact with the base branch's baseline has expired, which happens after 90 days by "
                        "default. Run this workflow on the base branch (Actions, Run workflow), then run this check "
                        "again.",
    "baseline_gone": "The baseline that the check's report names has no receipt file on GitHub any more, and there is "
                     "no other one. Run this check again.",
    "baseline_refused": "The artifact of the base branch's run is not what this check makes there, so it is not used "
                        "as a baseline. Run this workflow on the base branch (Actions, Run workflow), then run this "
                        "check again.",
    "baseline_old_lock": "The baseline does not have the same lock as this commit. This pull request changes neither "
                         "the lock file nor the workflow file, so for the baseline the option on-lock-change does not "
                         "count. Usually the base branch has changed its lock, and its run after that is not done yet, "
                         "or it failed. Run this check again when that run has succeeded.",
    "anchor_wrong_commit": "The runs of the older release that this check also compares with were not shown to be from "
                           "an earlier version of this commit, so they were not compared.",
    "earlier_plans_blocked": "An earlier check since the baseline failed. This check is set to stop for that "
                             "(on-earlier-blocked: block).",
    "baseline_ambiguous": "The release with the baseline has more than one receipt file for this check, so it is not "
                          "clear which one counts.",
    "ledger_store_rewritten": "The ledger store branch was rewritten: what an earlier run stored there was changed "
                              "or is gone.",
    "ledger_conflict": "What this run recorded does not fit the ledger store: a stored line or file would change.",
    "baseline_not_in_store": "The ledger store does not hold the runs of the baseline as its receipt file shows "
                             "them.",
    "ledger_store_missing": "There is a baseline, but this repository has no ledger store branch of that name. It was "
                            "deleted, or the earlier checks did not store their runs in it.",
    "replay_prior_unavailable": "The ledger store has no hash of an earlier run's results file, so a copied file "
                                "would not be noticed. Nothing was recorded.",
    "checkout_mismatch": "The checkout is not the commit that this check is for.",
    "shallow_clone": "The checkout does not have the whole history. Check out with fetch-depth: 0.",
    "claim_too_long": "The line that sums up these runs is too long for a receipt file.",
    "release_already_published": "A release for this tag is already published, so nothing was attached.",
    "earlier_plan_unknown_head": "An earlier check ran at a commit that this repository does not have, so nobody can "
                                 "tell whether it counts here. This check is set to stop for that "
                                 "(on-earlier-blocked: block).",
    "sign_needs_tag_push": "sign: true works only when a tag is pushed, and only for that tag.",
    "sign_private_repository": "Signing writes this repository's name, the workflow path, the tag and the commit to "
                               "Sigstore's public log, where they stay forever. Set sign-private-repository: true to "
                               "allow it.",
    "sign_not_shipped": "This action ships no signing requirements file for that TallyLock version, so sign: true "
                        "cannot install it.",
    "sign_tag_not_plan_head": "GitHub says that the tag points to another commit than the one whose runs were "
                              "checked, so nothing was signed.",
    "no_identity_token": "No identity token for signing: the release job needs permissions: id-token: write.",
    "sign_failed": "Signing the receipt file failed, so no release was created. A re-run of the release job "
                   "retries.",
    "label_check_failed": "The new signed label did not pass the check that its readers make, so no release was "
                          "created.",
}

NOTES = {
    "immutable_unreadable": "The immutable releases setting could not be read with this token, so a mutable "
                            "baseline only warns.",
    "s8_checked": "Store continuity: the store tip recorded with the baseline release is an ancestor of the "
                  "current store tip.",
    "s8_null": "Store continuity was not checked: the baseline's gate report records no store tip (it was made "
               "without a ledger store).",
    "s8_missing": "Store continuity was not checked: the baseline release carries no gate report for this gate.",
    "no_timestamp": "No timestamp service gave a usable answer in time, so this receipt file has no checked timestamp. "
                    "That does not block here. Only a release needs one.",
    "nobody_asked": "No timestamp service could be asked, so this receipt file has no checked timestamp. The step log "
                    "says why. That does not block here. Only a release needs one.",
    "no_score": "Some of these runs printed no score, so nothing can be compared with them. Let your eval print it on "
                "a line of its own, for example `tallylock: score=0.74`.",
    "no_results": "Some of these runs failed, so they do not count. With a lock, a run counts when your eval wrote the "
                  "file that `import` names. The check's log says for each run what was wrong.",
    "bad_exit": "Some of these runs ended with another exit code than 0, so they do not count. An eval that "
                "prints its score must end with 0, also when cases fail.",
    "store_new": "There is no ledger store branch yet. The store job of this run starts it.",
    "store_none": "ledger-store is none: nothing is restored or stored, so a re-run starts from the ledger "
                  "committed in the repository.",
    "pr_not_stored": "This run was not stored. A re-run of this check in another workflow run would not see it.",
    "anchor_skipped": "anchor-baseline was set, but there is no baseline to compare first, so the release that it "
                      "names was not compared.",
    "anchor_left_out": "The last release could not be compared with this commit (for example, another lock or too few "
                       "runs), so it was not used as a second baseline.",
    "anchor_unread": "The last release could not be read from GitHub, so nothing was compared with it.",
    "anchor_mutable": "The last release is not immutable, and this repository requires an immutable baseline, so it "
                      "was not used as a second baseline.",
    "branch_push": "baseline is branch and this is a run on a branch, so it was recorded as a baseline for pull "
                   "requests. It never blocks because something got worse.",
    "branch_not_found": "GitHub holds no baseline of the base branch that can be used, so nothing was compared. With "
                        "on-no-baseline: pass that does not block, here or in any later check. Take the option out "
                        "again when the base branch has a baseline.",
    "branch_first": "When this workflow runs on the base branch, that run records the baseline for the pull requests "
                    "after it.",
    "test_unseen": "Neither `command` nor `check-files` shows a file of your test in this repository. So a changed "
                   "test can go unnoticed. Name its files in `check-files`, for the check and for the comment.",
    "check_files_once": "`check-files` stands only once in this workflow file. If its `comment` step belongs to this "
                        "check, give it the same value. Without it, the comment can miss a change of these files.",
    "artifact_refused": "The check's artifact must hold exactly one receipt file of at most 16 MiB, so nothing in it "
                        "was read.",
}
# GitHub's own line on the page of a red run says no more than "Process completed with exit code 3."
EXIT_THREE = ("Exit code 3 does not mean that the check crashed. It means that the check found a reason to fail. The "
              "job summary names that reason.")
# The notes on runs that no comparison can use: also a warning on the page of the run, and in the comment.
UNCOUNTED = ("no_score", "no_results", "bad_exit")
# What tallylock gate says itself since 0.3.7, in better words than these notes.
OLDER_NOTES = (*UNCOUNTED, "branch_first")
# Why no comparison can use a receipt file at all, in tallylock gate's codes since 0.3.7.
EMPTY = ("no_results", "mostly_errors", "few_results")


# Events whose commit is a merge into a base branch.
MERGES = ("pull_request", "merge_group")


class Stop(Exception):
    """End a phase with an exit code, an optional reason code and an optional fixed message. why: a key of STOPPED."""

    def __init__(self, code, reason=None, message=None, why=None):
        super().__init__(message or reason or str(code))
        self.code, self.reason, self.message, self.why = code, reason, message, why or reason


def env(key, default=""):
    return os.environ.get(key, default)


class Quiet:
    """Pause workflow commands while anything else writes to the log (T-3, Part 8)."""

    def __init__(self):
        self.token = None

    def begin(self):
        if self.token is None:
            self.token = secrets.token_hex(16)
            print(f"::stop-commands::{self.token}", flush=True)

    def end(self):
        if self.token is not None:
            print(f"::{self.token}::", flush=True)
            self.token = None


QUIET = Quiet()


def annotate(level, sentence):
    QUIET.end()
    print(f"::{level} title={TITLE}::{sentence}", flush=True)


def temp_root():
    value = env("RUNNER_TEMP")
    if not value:
        raise Stop(5, None, "RUNNER_TEMP is not set.")
    return Path(value)


class State:
    """Files one action keeps between its steps: RUNNER_TEMP/tallylock/<kind>-<name>/."""

    def __init__(self, kind):
        name = env("TL_NAME", "release")
        self.name = name if NAME_RE.fullmatch(name) else None
        self.dir = temp_root()/"tallylock"/f"{kind}-{self.name or 'invalid'}"

    def path(self, *parts):
        return self.dir.joinpath(*parts)

    def load(self):
        path = self.path("state.json")
        return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}

    def save(self, data):
        self.dir.mkdir(parents=True, exist_ok=True)
        tmp = self.path("state.json.tmp")
        tmp.write_text(json.dumps(data, indent=1, sort_keys=True), encoding="utf-8")
        tmp.replace(self.path("state.json"))

    def update(self, **values):
        data = self.load()
        data.update(values)
        self.save(data)
        return data

    def fail(self, code, reason, said=None, why=None):
        """said: the message of the stop, a fixed text. why: see Stop."""
        data = self.load()
        if "code" not in data:
            data.update(code=code, said=said, why=why)
        if reason:
            data.setdefault("reasons", []).append(reason)
        self.save(data)

    def note(self, key):
        data = self.load()
        if key not in data.setdefault("notes", []):
            data["notes"].append(key)
        self.save(data)


# Subprocesses: argv lists only, never a shell.

# Seconds after which a command is stopped, so that a stalled connection ends a step long before the job's own limit.
LIMITS = {"gh": 120, "git": 300}
OTHER_LIMIT = 900


def run(cmd, *, cwd=None, extra=None, capture=True, data=None):
    sys.stdout.flush()
    # Only gh and git get the token, and each through extra: TallyLock reads files that other jobs made.
    environ = {key: value for key, value in os.environ.items() if key != "TL_TOKEN"}
    environ.update(extra or {})
    name = Path(str(cmd[0])).name
    limit = LIMITS.get(name, OTHER_LIMIT)
    try:
        return subprocess.run([str(item) for item in cmd], cwd=cwd, env=environ, input=data, timeout=limit,
                              stdout=subprocess.PIPE if capture else None, stderr=subprocess.PIPE if capture else None)
    except subprocess.TimeoutExpired:
        print(f"{name} was stopped after {limit} seconds.", flush=True)
        return subprocess.CompletedProcess(cmd, 124, b"", b"stopped: too slow\n")


def git(*args, cwd=None, extra=None):
    """stdout of a git command, stripped, or None when it fails."""
    result = run([tool("git"), *args], cwd=cwd, extra=extra)
    return result.stdout.decode("utf-8", "replace").strip() if result.returncode == 0 else None


def git_init(folder):
    """An empty git folder of the action's own: nothing is ever checked out from a pull request into it."""
    if folder.exists():
        shutil.rmtree(folder)
    folder.mkdir(parents=True)
    if run([tool("git"), "init", "-q", "-b", "store"], cwd=folder).returncode != 0:
        raise Stop(5, None, "Could not start a git folder for the action.")


def is_ancestor(older, newer, cwd=None):
    return run([tool("git"), "merge-base", "--is-ancestor", older, newer], cwd=cwd).returncode == 0


def commit_of(ref, cwd=None):
    value = git("rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}", cwd=cwd)
    return value if value and COMMIT_RE.fullmatch(value) else None


# Tools are resolved once, in each action's first step, and used by absolute path afterwards (review finding 1).
TOOLS = {"git": None, "gh": None}
# File command channels and runtime tokens that never reach the eval.
EVAL_HIDDEN = ("GITHUB_ENV", "GITHUB_PATH", "GITHUB_OUTPUT", "GITHUB_STEP_SUMMARY", "GITHUB_STATE",
               "ACTIONS_RUNTIME_TOKEN", "ACTIONS_RUNTIME_URL", "ACTIONS_RESULTS_URL", "ACTIONS_CACHE_URL",
               "ACTIONS_ID_TOKEN_REQUEST_TOKEN", "ACTIONS_ID_TOKEN_REQUEST_URL")
FILE_COMMANDS = EVAL_HIDDEN[:5]


def tool(name):
    path = TOOLS.get(name)
    if not path:
        raise Stop(2 if name == "gh" else 5, None, f"{name} is not installed on this runner.")
    return path


def prepare_state(st):
    """The first step of each action: a clean state folder, the interpreter with its SHA-256 (scripts/run.sh
    checks it before every later step), and absolute paths of git and gh with the PATH they came from."""
    st.dir.mkdir(parents=True, exist_ok=True)
    for item in st.dir.iterdir():
        if item.is_dir() and not item.is_symlink():
            shutil.rmtree(item)
        else:
            item.unlink()
    python = os.path.realpath(sys.executable)
    st.path("interpreter").write_text(f"{python}\n{sha256_file(python)}\n", encoding="utf-8")
    tools = {}
    for name in ("git", "gh"):
        found = shutil.which(name)
        tools[name] = os.path.realpath(found) if found else None
    st.path("tools.json").write_text(json.dumps({"tools": tools, "path": env("PATH")}), encoding="utf-8")
    TOOLS.update(tools)
    st.save({})


def load_tools(st):
    """Later steps: the tools and PATH recorded by the first step, never a fresh PATH lookup."""
    path = st.path("tools.json")
    if path.is_file():
        saved = json.loads(path.read_text(encoding="utf-8"))
        TOOLS.update(saved["tools"])
        os.environ["PATH"] = saved["path"]


def tree_digest(folder):
    """SHA-256 over every file of a folder (the TallyLock install), with relative paths."""
    digest = hashlib.sha256()
    for root, dirs, files in os.walk(folder):
        dirs.sort()
        for name in sorted(files):
            path = Path(root)/name
            digest.update(path.relative_to(folder).as_posix().encode("utf-8") + b"\0")
            digest.update((sha256_file(path) if path.exists() else "dangling").encode("ascii") + b"\n")
    return digest.hexdigest()


def probe_gh_verify():
    """gh release verify must exist, so a failed verification is never mistaken for an old gh (finding 6)."""
    version = run([tool("gh"), "--version"])
    sys.stdout.buffer.write(version.stdout[:200])
    if run([tool("gh"), "release", "verify", "--help"]).returncode != 0:
        raise Stop(2, None, "The gh on this runner has no gh release verify, so release immutability cannot be "
                            "checked. Use a runner image with a newer GitHub CLI.")


def sha256_file(path):
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def gh(args, token, *, read=True, final="401|403|404|410"):
    """Run gh with the token from the environment. Reads retry twice (5 and 15 seconds) unless the answer is one of
    the final codes and not a rate limit."""
    extra = {"GH_TOKEN": token, "GH_REPO": env("GITHUB_REPOSITORY"), "GH_PROMPT_DISABLED": "1",
             "GH_NO_UPDATE_NOTIFIER": "1", "NO_COLOR": "1"}
    waits = (5, 15) if read else ()
    for attempt in range(len(waits) + 1):
        result = run([tool("gh"), *args], extra=extra)
        if result.returncode == 0:
            return result
        text = result.stderr.decode("utf-8", "replace")
        done = re.search(f"HTTP (?:{final})", text) and "rate limit" not in text
        if done or attempt == len(waits):
            return result
        time.sleep(waits[attempt])
    return result


def gh_json(args, token):
    result = gh(args, token)
    if result.returncode != 0:
        return None
    try:
        return json.loads(result.stdout.decode("utf-8"))
    except ValueError:
        return None


def auth_env(token):
    """http.extraHeader for one git command through GIT_CONFIG_*: the token is in no argv and no file (S-1)."""
    server = env("GITHUB_SERVER_URL", "https://github.com")
    if not token or not server.startswith("https://"):
        return {"GIT_TERMINAL_PROMPT": "0"}
    basic = base64.b64encode(f"x-access-token:{token}".encode("utf-8")).decode("ascii")
    return {"GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": f"http.{server}/.extraheader",
            "GIT_CONFIG_VALUE_0": f"AUTHORIZATION: basic {basic}", "GIT_TERMINAL_PROMPT": "0"}


def mask_token(token):
    """Ask the runner to mask the derived header value too; must run before commands are paused."""
    if token:
        print("::add-mask::" + base64.b64encode(f"x-access-token:{token}".encode("utf-8")).decode("ascii"),
              flush=True)


def repo_url():
    return f"{env('GITHUB_SERVER_URL', 'https://github.com')}/{env('GITHUB_REPOSITORY')}.git"


def set_outputs(values):
    """Write step outputs, each with a random heredoc delimiter that is not in the value."""
    path = env("GITHUB_OUTPUT")
    if not path:
        return
    with open(path, "a", encoding="utf-8") as handle:
        for key, value in values.items():
            value = "" if value is None else str(value)
            delimiter = "tallylock_" + secrets.token_hex(16)
            while delimiter in value:
                delimiter = "tallylock_" + secrets.token_hex(16)
            handle.write(f"{key}<<{delimiter}\n{value}\n{delimiter}\n")


def append_summary(text):
    path = env("GITHUB_STEP_SUMMARY")
    if path:
        with open(path, "a", encoding="utf-8") as handle:
            handle.write(text)


# Inputs.

def raw_inputs(table):
    return {name: env("TL_" + name.upper().replace("-", "_"), default) for name, default in table.items()}


def bad(name):
    return Stop(2, None, f"Input {name} is not valid. See the inputs table in the README.")


def choice(values, name, options):
    if values[name] not in options:
        raise Stop(2, None, f"Input {name} must be one of: {', '.join(filter(None, options))}.")
    return values[name]


def boolean(values, name):
    return choice(values, name, ("true", "false")) == "true"


def safe_path(value, name):
    if not value or value.startswith("-") or any(ch in value for ch in "\n\r\x00") or len(value) > 4096:
        raise bad(name)
    return value


def lines(value):
    return [line.strip() for line in value.replace("\r", "").split("\n") if line.strip()]


def file_patterns(values):
    """The lines of check-files. A list of YAML, a path from the root and a "!" are mistakes, so they are refused."""
    found = lines(values["check-files"])
    if len(found) > 100 or any(len(item) > 1000 or item[0] in "-/!" or "\x00" in item or ".." in item.split("/")
                               for item in found):
        raise bad("check-files")
    return found


def matching(patterns, paths):
    """The paths that one of these patterns names. "*" and "?" stay inside a folder, "**" does not, and a folder stands
    for all files in it."""
    signs = {"**/": "(?:.*/)?", "**": ".*", "*": "[^/]*", "?": "[^/]"}
    rules = [re.compile("".join(signs.get(part, re.escape(part)) for part in re.split(
        r"(\*\*/|\*\*|\*|\?)", posixpath.normpath(pattern))) + "(?:/.*)?", re.S) for pattern in patterns]
    return [path for path in paths if any(rule.fullmatch(path) for rule in rules)]


def parse_command(text):
    """A-5: a JSON array of 1 to 256 nonempty strings, each at most 4096 bytes; nothing else."""
    def refuse(*_):
        raise ValueError("not allowed")
    try:
        value = json.loads(text, object_pairs_hook=refuse, parse_constant=refuse, parse_float=refuse,
                           parse_int=refuse)
    except (ValueError, RecursionError):
        raise Stop(2, None, "Input command must be a JSON array of strings, for example "
                            '["python", "evals/run.py"].') from None
    if not isinstance(value, list) or not 1 <= len(value) <= 256 or not all(
            isinstance(item, str) and item and "\x00" not in item for item in value):
        raise Stop(2, None, "Input command must be a JSON array of 1 to 256 nonempty strings.")
    try:
        if any(len(item.encode("utf-8")) > 4096 for item in value):
            raise Stop(2, None, "Each string of input command must be at most 4096 bytes.")
    except UnicodeEncodeError:
        raise Stop(2, None, "Input command must be valid Unicode.") from None
    return value


def version_key(text):
    match = re.match(r"(\d+(?:\.\d+)*)(?:(a|b|rc)(\d+))?", text)
    if not match:
        return ((), 0, 0)
    release = tuple(int(part) for part in match.group(1).split("."))
    rank = {"a": 0, "b": 1, "rc": 2, None: 3}[match.group(2)]
    return (release, rank, int(match.group(3) or 0))


def requirements_file(version):
    """A-7: the version must name a requirements file this action ships; empty means the newest."""
    if VERSION_RE.fullmatch(version) and version_key(version)[0] < OLDEST:
        raise Stop(2, None, "This version of the action needs TallyLock 0.3.0 or later. Set rule: exact for the rule "
                            "of TallyLock 0.2, or stay on v1 of the action.")
    folder = ROOT/"requirements"
    shipped = sorted((path.name[len("tallylock-"):-len(".txt")] for path in folder.glob("tallylock-*.txt")),
                     key=version_key)
    if not version:
        if not shipped:
            raise Stop(5, None, "This action ships no requirements file.")
        version = shipped[-1]
    if not VERSION_RE.fullmatch(version) or version not in shipped:
        raise Stop(2, None, "Input tallylock-version must name a version this action ships: "
                            + ", ".join(shipped) + ".")
    return version, str(folder/f"tallylock-{version}.txt")


def or_option(read, *args):
    """What read gives. When it stops, one of the options is why."""
    try:
        return read(*args)
    except Stop as stop:
        stop.why = "option"
        raise


def check_inputs(values=None):
    """The options of the check, from its inputs or from values like them."""
    values = values or raw_inputs(CHECK_INPUTS)
    out = {"mode": choice(values, "mode", ("gate", "record"))}
    if not NAME_RE.fullmatch(values["name"]):
        raise Stop(2, None, "Input name must be 1 to 32 of a-z, 0-9 and -, starting with a letter or digit.")
    out["name"] = values["name"]
    out["lock"] = safe_path(values["lock"], "lock") if values["lock"] else None
    out["command"] = parse_command(values["command"]) if values["command"].strip() else None
    spec = values["import"].strip()
    if spec:
        profile, colon, paths = spec.partition(":")
        if not colon or not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,63}", profile):
            raise bad("import")
        parts = paths.split(",")
        if not 1 <= len(parts) <= 2:
            raise bad("import")
        for part in parts:
            safe_path(part, "import")
    out["import"] = spec or None
    if not out["command"] and not out["import"]:
        raise Stop(2, None, "Give the input command, import or both.")
    policy = parse_policy(values)
    if out["import"] and not out["lock"]:
        raise Stop(2, None, "Input import needs a lock.")
    if out["lock"] and not out["import"]:
        raise Stop(2, None, "Input lock goes with import: a lock describes an imported export.")
    if out["lock"] and policy["score_direction"]:
        raise Stop(2, None, "Input score-direction is for an eval without a lock. A lock already says what is worse.")
    if out["mode"] == "gate" and not out["lock"] and not policy["score_direction"]:
        raise Stop(2, None, "A release check needs a lock, or score-direction: higher or lower to compare the plain "
                            "score. Use mode: record to record a plan and compare nothing.")
    # The rule itself takes any number. This one is there because a slip of the finger would cost money and time.
    if not re.fullmatch(r"[1-9][0-9]?", values["repeat"]) or int(values["repeat"]) > 50:
        raise Stop(2, None, "Input repeat must be a whole number from 1 to 50.")
    out["repeat"] = int(values["repeat"])
    out["configs"] = [safe_path(item, "configs") for item in lines(values["configs"])]
    out["setup"] = safe_path(values["setup"], "setup") if values["setup"] else None
    out["dataset"] = safe_path(values["dataset"], "dataset") if values["dataset"] else None
    out["check_files"] = file_patterns(values)
    if out["import"] and not out["command"]:
        if values["repeat"] not in (CHECK_INPUTS["repeat"], "1") or out["configs"] or out["setup"] or out["dataset"]:
            raise Stop(2, None, "With import and no command, TallyLock records one existing export: repeat, configs, "
                                "setup and dataset apply only with command.")
        if out["mode"] == "gate" and policy["rule"] == "noise":
            raise Stop(2, None, "With import and no command there is one run, and the noise rule needs at least 3. "
                                "Give the input command, or set rule: exact.")
    elif out["mode"] == "gate" and out["repeat"] < 3:
        raise Stop(2, None, "Input repeat must be at least 3 in gate mode: fewer runs cannot tell a bad day from a "
                            "bad version.")
    if not re.fullmatch(r"(?:[1-9][0-9]{0,5})?", values["max-attempts"]):
        raise bad("max-attempts")
    out["max_attempts"] = int(values["max-attempts"] or 0)
    if out["command"] and 0 < out["max_attempts"] < out["repeat"]:
        raise Stop(2, None, "Input max-attempts must be at least the value of repeat, or empty.")
    out.update(policy)
    out["on_earlier_blocked"] = choice(values, "on-earlier-blocked", ("warn", "block"))
    out["ledger_store_content"] = choice(values, "ledger-store-content", ("auto", "redacted", "full"))
    out["tsa"] = boolean(values, "tsa")
    urls = lines(values["tsa-urls"])
    if any(not re.fullmatch(r"https?://[^\s\x00]{1,2000}", url) for url in urls):
        raise bad("tsa-urls")
    out["tsa_urls"] = urls
    out["anchor"] = boolean(values, "anchor")
    out["ledger_store"] = choice(values, "ledger-store", ("branch", "none"))
    out["ledger_branch"] = branch_name(values["ledger-branch"])
    branch_baseline(out)
    out["version"], out["requirements"] = requirements_file(values["tallylock-version"])
    return out


def branch_baseline(inp):
    """A-2: baseline: branch compares a pull request. A run on a branch records what is compared later."""
    if inp["baseline"] != "branch":
        return
    event = env("GITHUB_EVENT_NAME")
    if event in RECORDING and env("GITHUB_REF").startswith("refs/heads/"):
        inp["mode"], inp["branch_push"] = "record", True
    elif event not in MERGES:
        raise Stop(2, None, "baseline: branch compares pull requests, and records pushes, scheduled runs and manual "
                            "runs on a branch. Use baseline: release for a tag.")


def uses_store(inp):
    """The ledger store is for releases: no check of a pull request reads it, and baseline: branch never does."""
    return (inp.get("ledger_store") == "branch" and inp["baseline"] != "branch"
            and env("GITHUB_EVENT_NAME") not in MERGES)


def parse_policy(values):
    """The gate policy inputs (POLICY_INPUTS), as the check and attach read them."""
    policy = {}
    baseline = "release:previous" if values["baseline"] == "release" else values["baseline"]
    if baseline in ("none", "release:previous", "branch"):
        pass
    elif baseline.startswith("release:"):
        if not TAG_RE.fullmatch(baseline[len("release:"):]):
            raise bad("baseline")
    elif baseline.startswith("file:"):
        safe_path(baseline[len("file:"):], "baseline")
    else:
        raise Stop(2, None, "Input baseline must be release, branch, release:<tag>, file:<path> or none.")
    policy["baseline"] = baseline
    policy["baseline_prereleases"] = boolean(values, "baseline-prereleases")
    policy["on_no_baseline"] = choice(values, "on-no-baseline", ("block", "first-only", "pass"))
    allowed = [item.strip() for item in values["allow-unknown"].split(",") if item.strip()]
    if any(item not in CLAIMS for item in allowed) or len(set(allowed)) != len(allowed):
        raise Stop(2, None, "Input allow-unknown takes a comma list of pass_rate, cost and interventions.")
    policy["allow_unknown"] = allowed
    policy["on_lock_change"] = lock_change(values)
    policy["on_tolerance_widen"] = choice(values, "on-tolerance-widen", ("block", "accept"))
    if not re.fullmatch(r"[0-9]{1,6}", values["max-failed-runs"]):
        raise bad("max-failed-runs")
    policy["max_failed_runs"] = int(values["max-failed-runs"])
    policy["on_identical"] = choice(values, "on-identical", ("", "note", "warn", "block")) or None
    stamp = choice(values, "require-timestamp", ("auto", "true", "false"))
    # The receipt file of a release goes out into the world, so it has to show when its runs were made. Nothing that a
    # check of a pull request decides depends on that, and an outage of the timestamp services must not block one.
    optional = baseline == "branch" or env("GITHUB_EVENT_NAME") in MERGES
    policy["require_timestamp"] = stamp == "true" or stamp == "auto" and not optional
    policy["timestamp_optional"] = stamp == "auto" and optional
    policy["require_immutable_baseline"] = choice(values, "require-immutable-baseline", ("auto", "true", "false"))
    anchor = values["anchor-baseline"].strip()
    if anchor:
        if not anchor.startswith("release:") or not TAG_RE.fullmatch(anchor[len("release:"):]):
            raise Stop(2, None, "Input anchor-baseline must be release:<tag>.")
        if baseline == "none":
            raise Stop(2, None, "Input anchor-baseline needs a baseline: the anchor is a second comparison.")
    policy["anchor_baseline"] = anchor or None
    policy["allow_dirty"] = boolean(values, "allow-dirty")
    policy["rule"] = choice(values, "rule", ("noise", "exact"))
    policy["on_unclear"] = choice(values, "on-unclear", ("warn", "block"))
    policy["min_detectable"] = decimal(values, "min-detectable")
    if not 0 < Decimal(policy["min_detectable"]) <= 1:
        raise Stop(2, None, "Input min-detectable must be over 0 and at most 1.")
    if values["score-direction"] not in ("", "higher", "lower"):
        raise Stop(2, None, "Input score-direction must be higher, lower or empty.")
    policy["score_direction"] = values["score-direction"] or None
    policy["score_tolerance"] = decimal(values, "score-tolerance")
    policy["on_command_change"] = choice(values, "on-command-change", ("block", "accept"))
    policy["on_dataset_unknown"] = choice(values, "on-dataset-unknown", ("warn", "block"))
    for names, missing, needs in ((NOISE_INPUTS, policy["rule"] == "exact", "rule: noise"),
                                  (SCORE_INPUTS, not policy["score_direction"], "score-direction")):
        used = [name for name in names if values[name] != POLICY_INPUTS[name]]
        if missing and used:
            raise Stop(2, None, f"Input {used[0]} needs {needs}.")
    if policy["on_identical"] == "note" and policy["rule"] == "exact":
        raise Stop(2, None, "Input on-identical: note needs rule: noise.")
    if baseline == "branch" and policy["rule"] == "exact":
        raise Stop(2, None, "baseline: branch needs rule: noise.")
    return policy


def lock_change(values):
    """block, accept, or since TallyLock 0.3.7 the one lock that is accepted: accept:DIGEST, or accept:none for no
    lock."""
    value = values["on-lock-change"]
    if not value.startswith("accept:"):
        return choice(values, "on-lock-change", ("block", "accept"))
    value = value.lower()
    if not re.fullmatch(r"accept:(?:[0-9a-f]{64}|none)", value):
        raise Stop(2, None, "Input on-lock-change: accept: needs the whole digest of the lock, 64 characters. "
                            "tallylock lock new prints it, and so does a check that stops because of the lock.")
    if version_key(requirements_file(values["tallylock-version"])[0])[0] < (0, 3, 7):
        raise Stop(2, None, "Input on-lock-change: accept:DIGEST needs TallyLock 0.3.7 or later.")
    return value


def decimal(values, name):
    """An unsigned decimal, as tallylock gate takes it."""
    if not re.fullmatch(r"(?:0|[1-9][0-9]{0,8})(?:\.[0-9]{1,18})?", values[name]):
        raise Stop(2, None, f"Input {name} must be a decimal number such as 0.05.")
    return values[name]


def pull_facts():
    """The pull request or merge group of this event, from the event file the runner wrote: never from an input or an
    artifact. number is None for a merge group."""
    try:
        event = json.loads(Path(env("GITHUB_EVENT_PATH")).read_text(encoding="utf-8"))
        if env("GITHUB_EVENT_NAME") == "merge_group":
            number, head, base = None, event["merge_group"]["head_sha"], event["merge_group"]["base_ref"]
            base, source = base.removeprefix("refs/heads/"), env("GITHUB_REPOSITORY")
        else:
            pull = event["pull_request"]
            number, head, base = pull["number"], pull["head"]["sha"], pull["base"]["ref"]
            source = (pull["head"].get("repo") or {}).get("full_name")
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        raise Stop(5, None, "The event file of this run could not be read.") from None
    if (not (number is None or type(number) is int and number > 0) or not COMMIT_RE.fullmatch(str(head))
            or not isinstance(base, str)
            or run([tool("git"), "check-ref-format", f"refs/heads/{base}"]).returncode != 0):
        raise Stop(5, None, "The event file of this run could not be read.")
    return {"number": number, "head": head, "base_ref": f"refs/heads/{base}",
            "fork": str(source).lower() != env("GITHUB_REPOSITORY").lower()}


def branch_name(value):
    if not BRANCH_RE.fullmatch(value) or run([tool("git"), "check-ref-format", f"refs/heads/{value}"]).returncode != 0:
        raise Stop(2, None, "Input ledger-branch is not a valid branch name.")
    return value


# Install (6.1 step 4).

def install(requirements, version, folder="tallylock-venv", fresh=False):
    venv = temp_root()/folder
    tallylock = venv/"bin"/"tallylock"
    if not fresh and tallylock.exists() and installed_version(tallylock) == version:
        return str(tallylock)
    shutil.rmtree(venv, ignore_errors=True)
    if run([sys.executable, "-m", "venv", venv], capture=False).returncode != 0:
        raise Stop(5, None, "Could not create the virtual environment for TallyLock.", "install")
    for wait in (5, 15, None):
        result = run([venv/"bin"/"python", "-m", "pip", "install", "--disable-pip-version-check", "--no-input",
                      "--require-hashes", "--only-binary", ":all:", "--no-deps", "-r", requirements], capture=False)
        if result.returncode == 0:
            break
        if wait is None:
            raise Stop(5, None, "The hash-pinned install of TallyLock failed three times.", "install")
        time.sleep(wait)
    if installed_version(tallylock) != version:
        raise Stop(5, None, "The installed TallyLock does not print the pinned version.", "install")
    return str(tallylock)


def installed_version(tallylock):
    result = run([tallylock, "--version"])
    return result.stdout.decode("utf-8", "replace").strip() if result.returncode == 0 else None


def tallylock_json(tallylock, args, *, cwd=None):
    """Run a TallyLock command with --json: (exit code, the last JSON object it printed or None)."""
    result = run([tallylock, *args, "--json"], cwd=cwd)
    sys.stderr.buffer.write(result.stderr[-20000:])
    if result.returncode != 0:
        sys.stdout.buffer.write(result.stdout[-20000:])
        sys.stdout.flush()
    report = None
    for line in reversed(result.stdout.decode("utf-8", "replace").splitlines()):
        try:
            value = json.loads(line)
        except ValueError:
            continue
        if isinstance(value, dict):
            report = value
            break
    return result.returncode, report


# The check (6.1).

def asset_re(name):
    return re.compile(rf"tallylock-{re.escape(name)}-[0-9a-f]{{8}}\.tallylock\.json\Z")


def check_pre(st):
    if env("RUNNER_OS") != "Linux":
        raise Stop(2, None, "TallyLock runs on Linux runners only.")
    if env("GITHUB_EVENT_NAME") == "pull_request_target":
        raise Stop(2, None, "Never run an eval on pull_request_target.")
    tool("git")
    inp = or_option(check_inputs)
    st.update(inputs=inp)
    if inp.get("branch_push"):
        st.note("branch_push")
    if comment_lacks_files(inp):
        st.note("check_files_once")
    if env("GITHUB_EVENT_NAME") in MERGES:
        st.update(pull=pull_facts())
    if inp["baseline"] == "branch":
        tool("gh")
    releases = inp["mode"] == "gate" and (inp["baseline"].startswith("release:") or inp["anchor_baseline"])
    if releases or uses_store(inp) and inp["ledger_store_content"] == "auto":
        tool("gh")
    if releases:
        probe_gh_verify()


def check_checkout(st):
    data = st.load()
    inp = data["inputs"]
    candidate = commit_of(env("GITHUB_SHA")) if COMMIT_RE.fullmatch(env("GITHUB_SHA")) else None
    head = commit_of("HEAD")
    if candidate is None or head != candidate:
        raise Stop(2, "checkout_mismatch", "The checked-out commit is not the commit of this event. Check out "
                                           "the event's commit; for a tag, that is the tagged commit.")
    st.update(candidate=candidate)
    wants_history = inp.get("branch_push") or inp["mode"] == "gate" and (
        inp["baseline"].startswith(("release:", "branch")) or inp["anchor_baseline"])
    if wants_history and git("rev-parse", "--is-shallow-repository") != "false":
        raise Stop(2, "shallow_clone", "Check out with fetch-depth: 0. The baseline needs the full history.")


def check_clean(st):
    inp = st.load()["inputs"]
    if inp["mode"] != "gate" or inp["allow_dirty"]:
        return
    status = run([tool("git"), "status", "--porcelain", "--untracked-files=no", "--", ".", ":(exclude).tallylock"])
    if status.returncode != 0 or status.stdout.strip():
        # Diagnostics for the log only (commands are paused): which tracked paths changed, or why git failed.
        print(f"git status exit code {status.returncode}; changed tracked files (first 50):", flush=True)
        sys.stdout.buffer.write(b"\n".join(status.stdout.splitlines()[:50]) + b"\n")
        sys.stdout.buffer.write(status.stderr[-4000:])
        sys.stdout.flush()
        raise Stop(3, "candidate_dirty", SENTENCES["candidate_dirty"])


def check_install(st):
    inp = st.load()["inputs"]
    tallylock = install(inp["requirements"], inp["version"])
    st.update(tallylock=tallylock, venv_digest=tree_digest(Path(tallylock).parent.parent))


def list_releases(token):
    pages = gh_json(["api", "--paginate", "--slurp", f"repos/{env('GITHUB_REPOSITORY')}/releases?per_page=100"],
                    token)
    if pages is None:
        raise Stop(5, None, "Could not list the releases of this repository.", "github")
    out = []
    for page in pages if isinstance(pages, list) else []:
        for item in page if isinstance(page, list) else [page]:
            if isinstance(item, dict) and isinstance(item.get("tag_name"), str):
                out.append(item)
    return out


def tag_commit(tag, token, cwd=None):
    if not TAG_RE.fullmatch(tag):
        return None
    found = commit_of(f"refs/tags/{tag}", cwd=cwd)
    if found:
        return found
    value = gh_json(["api", f"repos/{env('GITHUB_REPOSITORY')}/commits/{tag}"], token)
    sha = value.get("sha") if isinstance(value, dict) else None
    if isinstance(sha, str) and COMMIT_RE.fullmatch(sha) and commit_of(sha, cwd=cwd):
        return sha
    return None


class Commits:
    """Tag commits and ancestry from a git folder (the clone in the check, a folder with commits only in comment), or
    from the GitHub API (attach). checkout says whether the repository's files are there too."""

    def __init__(self, local, token, cwd=None):
        self.local, self.token, self.cwd = local, token, cwd
        self.checkout = local and cwd is None

    def tag(self, tag):
        if not TAG_RE.fullmatch(tag):
            return None
        if self.local:
            return tag_commit(tag, self.token, self.cwd)
        value = gh_json(["api", f"repos/{env('GITHUB_REPOSITORY')}/commits/{tag}"], self.token)
        sha = value.get("sha") if isinstance(value, dict) else None
        return sha if isinstance(sha, str) and COMMIT_RE.fullmatch(sha) else None

    def ancestor(self, older, newer):
        if self.local:
            return bool(commit_of(older, cwd=self.cwd)) and is_ancestor(older, newer, cwd=self.cwd)
        value = gh_json(["api", f"repos/{env('GITHUB_REPOSITORY')}/compare/{older}...{newer}"], self.token)
        return isinstance(value, dict) and value.get("status") in ("ahead", "identical")


def download_asset(tag, asset, folder, token):
    """A file of a release. gh refuses to write over a file, and leaves what it got when a download breaks off. So
    without --clobber the second try would never succeed."""
    folder.mkdir(parents=True, exist_ok=True)
    result = gh(["release", "download", tag, "--pattern", asset, "--dir", str(folder), "--clobber"], token)
    path = folder/asset
    if result.returncode != 0 or not path.is_file() or path.is_symlink():
        raise Stop(5, None, "Could not download a receipt file from a release.")
    return path


def file_facts(tallylock, path, policy):
    """(the plan facts of a receipt file, whether it is intact, why no comparison can use it), read by
    `tallylock gate --record-only` (it reads files only)."""
    direction = ["--score-direction", policy["score_direction"]] if policy["score_direction"] else []
    code, report = tallylock_json(tallylock, ["gate", str(path), "--record-only", "--no-require-timestamp",
                                              "--allow-dirty", *direction])
    if not isinstance(report, dict) or report.get("format") not in GATE_FORMATS:
        return None, False, None
    codes = {item.get("code") for item in report.get("reasons", [])}
    intact = not codes & {"candidate_not_valid", "candidate_unsupported"}
    return report.get("candidate") or {}, intact, without_results(report) if intact else None


def without_results(report):
    """Why no comparison can use the candidate's runs of a gate report, or None. Before 0.3.7 tallylock gate only counts
    those that completed, which is enough to see an eval that never ran."""
    codes, done = {item.get("code") for item in report["reasons"]}, (report.get("candidate") or {}).get("completed")
    found = next((code for code in EMPTY if code in codes), None)
    if found or type(done) is not int or done >= 3:
        return found
    return "few_results" if done else "no_results"


def usable_release(st, tallylock, path, policy, tag):
    """Whether something can be compared with the receipt file of a release. Up to v2.1.4 max-failed-runs could publish
    one whose eval never ran. Too few runs are no reason here: tallylock gate says that itself, and it blocks."""
    if file_facts(tallylock, path, policy)[2] not in ("no_results", "mostly_errors"):
        return True
    st.update(empty_releases=sorted({*st.load().get("empty_releases", []), tag}))
    return False


def knows(data, *version):
    """Whether the TallyLock of this job is that version or a later one."""
    return version_key((data.get("inputs") or {}).get("version") or "")[0] >= version


def release_facts(name, candidate, token, commits):
    """Every release the token can list, with its receipt files for this gate, its tag commit and its ancestry."""
    pattern = asset_re(name)
    facts = []
    for rel in list_releases(token):
        tag = rel["tag_name"]
        assets = [item.get("name") for item in rel.get("assets") or [] if isinstance(item, dict)]
        matching = sorted(item for item in assets if isinstance(item, str) and pattern.fullmatch(item))
        commit = None if rel.get("draft") else commits.tag(tag)
        facts.append({"rel": rel, "tag": tag, "matching": matching, "commit": commit,
                      "ancestor": bool(commit) and commits.ancestor(commit, candidate)})
    return facts


def previous_releases(facts, inp, current_tag):
    """3.1: the published releases before this commit, newest first."""
    pool = [item for item in facts if not item["rel"].get("draft")
            and (inp["baseline_prereleases"] or not item["rel"].get("prerelease"))
            and item["tag"] != current_tag and item["ancestor"]]
    return sorted(pool, key=lambda item: item["rel"].get("published_at") or "", reverse=True)


def release_baseline(st, inp, token, spec, name, candidate, current_tag, commits, tallylock):
    """Part 3 for release:previous and release:<tag>: (baseline dict or None, the B-1 release list). The previous
    release is the newest one before this commit, without those that nothing can be compared with."""
    facts = release_facts(name, candidate, token, commits)
    if spec == "release:previous":
        pool = previous_releases(facts, inp, current_tag)
    else:
        wanted = spec[len("release:"):]
        pool = [item for item in facts if item["tag"] == wanted]
        # A release the team named must exist, be published and still have its tag (finding 4).
        if not pool or pool[0]["rel"].get("draft"):
            raise Stop(2, None, "The baseline release named by input baseline was not found among the published "
                                "releases.")
        if pool[0]["commit"] is None:
            raise Stop(2, None, "The tag of the baseline release named by input baseline no longer resolves to a "
                                "commit.")
    path = None
    for number, chosen in enumerate(pool):
        if len(chosen["matching"]) > 1:
            raise Stop(2, "baseline_ambiguous", SENTENCES["baseline_ambiguous"])
        path = download_asset(chosen["tag"], chosen["matching"][0], st.path(f"baseline-{number}"), token) if (
            chosen["matching"] and chosen["commit"]) else None
        if not path or spec != "release:previous" or usable_release(st, tallylock, path, inp, chosen["tag"]):
            break
        path = None  # The one before it, then.
    if path is None:
        listed, empty = [], st.load().get("empty_releases") if knows(st.load(), 0, 3, 7) else None
        for item in sorted(facts, key=lambda item: item["rel"].get("published_at") or item["rel"].get(
                "created_at") or "", reverse=True):
            if not TAG_RE.fullmatch(item["tag"]):
                if item["matching"]:
                    raise Stop(2, None, "A release whose tag uses characters outside A-Z, a-z, 0-9 and ._+/- "
                                        "carries a receipt file for this gate.")
                continue
            listed.append({"tag": item["tag"], "draft": bool(item["rel"].get("draft")),
                           "prerelease": bool(item["rel"].get("prerelease")), "ancestor": item["ancestor"],
                           "has_asset": bool(item["matching"]),
                           **({"no_results": True} if item["tag"] in (empty or ()) else {})})
        return None, listed
    rel, tag = chosen["rel"], chosen["tag"]
    out = {"kind": "release", "file": str(path), "sha256": sha256_file(path), "tag": tag, "commit": chosen["commit"]}
    # S-8: the store tip recorded with the baseline release, from its gate report asset.
    report_name = f"tallylock-{name}-gate.json"
    assets = [item.get("name") for item in rel.get("assets") or [] if isinstance(item, dict)]
    out["store_tip"], out["store_tip_state"] = None, "missing"
    if report_name in assets:
        report_path = download_asset(tag, report_name, st.path("baseline-report"), token)
        try:
            report = json.loads(report_path.read_text(encoding="utf-8"))
        except ValueError:
            report = None
        tip = report.get("store_tip", "absent") if isinstance(report, dict) else "absent"
        if tip is None:
            out["store_tip_state"] = "null"
        elif isinstance(tip, str) and COMMIT_RE.fullmatch(tip):
            out["store_tip"], out["store_tip_state"] = tip, "set"
    out["immutable"], out["require_immutable"] = immutability(st, inp, rel, token)
    return out, None


def immutability(st, inp, rel, token):
    """B-3: ("true" or "false" for this release, whether the policy requires an immutable one)."""
    setting = gh_json(["api", f"repos/{env('GITHUB_REPOSITORY')}/immutable-releases"], token)
    enabled = setting.get("enabled") if isinstance(setting, dict) and isinstance(setting.get("enabled"),
                                                                                 bool) else None
    released_immutable = rel.get("immutable") is True
    verified = released_immutable and gh(["release", "verify", rel["tag_name"]], token).returncode == 0
    rule = inp["require_immutable_baseline"]
    if rule in ("true", "false"):
        required = rule == "true"
    elif enabled is not None:
        required = enabled
    else:
        required = released_immutable
        if not released_immutable:
            st.note("immutable_unreadable")
    return "true" if verified else "false", required


def check_baseline(st):
    data = st.load()
    inp, pull, candidate, token = data["inputs"], data.get("pull"), data["candidate"], env("TL_TOKEN")
    base = None
    if pull and git("rev-parse", "--is-shallow-repository") == "false":
        base = base_commit(candidate, pull, None)
        st.update(base=base, **what_changed(inp, base, candidate, {}, inp["command"]))
    elif pull and inp["baseline"].startswith("file:"):
        raise Stop(2, "shallow_clone", "Check out with fetch-depth: 0. A pull request's baseline file is read at the "
                                       "commit it starts from.")
    if inp["mode"] != "gate":
        st.update(baseline={"kind": "record"}, anchor=None)
        if inp.get("branch_push"):
            st.update(before=baselines_before(st, inp, candidate, data["tallylock"], token))
        return
    baseline = find_baseline(st, data, base)
    # Then the last look comes after the eval.
    set_outputs({"again": "true" if inp["baseline"] == "branch" and baseline.get("commit") != base else "false"})
    if base and st.load()["unseen"]:
        print(NOTES["test_unseen"].replace("`", ""), flush=True)
        st.note("test_unseen")


def find_baseline(st, data, base):
    """The baseline. Writes it down with what changed since then, and with the anchor, when there is a baseline: without
    one nobody has looked for an anchor."""
    inp, pull, candidate, token = data["inputs"], data.get("pull"), data["candidate"], env("TL_TOKEN")
    current = env("GITHUB_REF_NAME") if env("GITHUB_REF").startswith("refs/tags/") else None
    baseline, anchor = resolve_baseline(st, inp, inp["name"], token, candidate, current, data["tallylock"],
                                        Commits(True, token), base, pull and pull["base_ref"])
    st.update(baseline=baseline, **({"anchor": anchor} if baseline["kind"] in COMPARED else {}),
              **(what_changed(inp, base, candidate, baseline, inp["command"]) if base else {}))
    return baseline


def look_again(st, data, base, runs=None):
    """The baseline of the branch as GitHub has it now. Writes it down with what changed since then."""
    inp, candidate, token = data["inputs"], data["candidate"], env("TL_TOKEN")
    found = recorded_baseline(st, inp, inp["name"], token, data["tallylock"], Commits(True, token),
                              data["pull"]["base_ref"], base, base, runs=runs)
    st.update(baseline=found, **what_changed(inp, base, candidate, found, inp["command"]))
    return found


# How often the last look waits for a run of the base branch, and for how many seconds: 3 minutes at most.
LOOKS, LOOK_PAUSE = 11, 15


def check_look(st):
    """The last look for the baseline, after the eval, when the first one found no usable result of exactly the commit
    that this change is tested on top of. The run of that commit began when it was merged, so its result is often there
    by now, or soon. Without it an older baseline counts, and the check can be red for what that merge changed. When
    GitHub cannot be read now, the baseline from before stays.

    The anchor depends on this commit and the releases, not on the baseline. So the one from the first look stays, and
    only when that look found no baseline, one is looked for here. A release that cannot be read never takes the new
    baseline away: the last one is then left out, and one that anchor-baseline names stops the check, as always."""
    data = st.load()
    try:
        wait_for_base(st, data)
    except Stop as stop:
        if stop.code != 5:
            raise
        print(("The baseline that was found before stays: " if st.load()["baseline"]["kind"] in COMPARED else
               "There is still no baseline: ") + stop.message, flush=True)
    inp, token, now = data["inputs"], env("TL_TOKEN"), st.load()
    if "anchor" in now or now["baseline"]["kind"] not in COMPARED:
        return
    try:
        st.update(anchor=resolve_anchor(st, inp, now["baseline"], inp["name"], token, data["candidate"],
                                        data["tallylock"], Commits(True, token)))
    except Stop as stop:
        if stop.code != 5 or inp["anchor_baseline"]:
            raise
        st.note("anchor_unread")
        print(f"The last release is left out: {stop.message}", flush=True)


def wait_for_base(st, data):
    """Look for the baseline again, and once more after the run of the tested base commit, when that is still going."""
    token, base, branch = env("TL_TOKEN"), data["base"], data["pull"]["base_ref"].removeprefix("refs/heads/")
    runs = Runs(token, data["inputs"]["name"])
    found = look_again(st, data, base, runs)
    if found.get("commit") == base or env("GITHUB_EVENT_NAME") == "merge_group" or not asks_for_branch(
            (workflow_path() and content_at(workflow_path(), base, token, True) or b"").decode("utf-8", "replace")):
        return
    going = [run for page in runs.pages(branch, base) for run in page if runs.unfinished(run)]
    if not going:
        return
    print(f"The run of the base branch at {base[:8]} has not ended. This check waits for its receipt file, for 3 "
          "minutes at most.", flush=True)
    for _ in range(LOOKS):
        time.sleep(LOOK_PAUSE)
        runs.answers.clear()
        going = [run for run in (api_or_missing(f"actions/runs/{run['id']}", token) or {} for run in going)
                 if runs.unfinished(run)]
        if not going:
            break
    print("It is not there yet, so this check goes on without it." if going else "The wait is over.", flush=True)
    if look_again(st, data, base).get("commit") != base and going:
        st.update(later=["going", base, going[0]["id"]])


def baselines_before(st, inp, candidate, tallylock, token):
    """[what the branch recorded before this commit, what another run of this commit recorded]. A run on the base branch
    is compared with both, so that a later pull request can say what its own baseline was worth. A run by hand is
    compared with automatic runs only, so that nobody can step down from one to the next. Nothing here stops the run
    from being recorded."""
    name, ref, parent, found = inp["name"], env("GITHUB_REF"), commit_of(f"{candidate}^1"), []
    mine = by_hand({"event": env("GITHUB_EVENT_NAME"), "attempt": int(env("GITHUB_RUN_ATTEMPT"))})
    for older in (True, False):
        try:
            if not older:
                item = baseline_at(st, inp, name, tallylock, Runs(token, name), ref.removeprefix("refs/heads/"),
                                   candidate, automatic=mine)
            else:
                item = parent and recorded_baseline(st, inp, name, token, tallylock, Commits(True, token), ref, parent,
                                                    parent, automatic=mine)
        except Stop as stop:
            if stop.code == 2:
                raise
            print(f"A baseline before this run could not be read: {stop.message}", flush=True)
            item = {"kind": "unknown"}
        found.append(item if isinstance(item, dict) and not item.get("empty") else None)
    return found


def resolve_baseline(st, policy, name, token, candidate, current, tallylock, commits, base=None, base_ref=None,
                     found=None):
    """Part 3: the baseline and the anchor of a policy, for the check (local clone), attach and comment (API). base is
    the first parent of a pull request's test merge, on the branch base_ref: its files are read there, never at the
    candidate. found: the baseline of the branch, where somebody looked for it already."""
    spec = policy["baseline"]
    if spec == "none":
        baseline = {"kind": "not_requested"}
    elif spec == "branch":
        baseline = found or recorded_baseline(st, policy, name, token, tallylock, commits, base_ref, base, base)
    elif spec.startswith("file:"):
        relative = spec[len("file:"):]
        if base:
            path = file_at(relative, base, st.path("baseline"), token, commits.checkout)
        elif commits.checkout:
            path = Path(relative)
            if not path.is_file() or path.is_symlink():
                raise Stop(2, None, "The baseline file named by input baseline does not exist.")
        else:
            path = file_at(relative, candidate, st.path("baseline"), token, False)
        facts, intact, _ = file_facts(tallylock, path, policy)
        head = (facts or {}).get("head")
        ancestor = False
        if intact:
            if not (isinstance(head, str) and COMMIT_RE.fullmatch(head)):
                raise Stop(2, None, "The baseline file names no commit as its plan head.")
            if commits.checkout and not commit_of(head) and git("rev-parse", "--is-shallow-repository") == "true":
                raise Stop(2, "shallow_clone", "Check out with fetch-depth: 0. The baseline file's plan head is "
                                               "not in this shallow clone, so its ancestry cannot be checked.")
            if not commits.ancestor(head, candidate):
                raise Stop(2, None, "The baseline file's plan head is not an ancestor of the candidate commit.")
            ancestor = True
        baseline = {"kind": "file", "file": str(path.resolve()), "sha256": sha256_file(path), "ancestor": ancestor,
                    "commit": head if ancestor else None}
    else:
        baseline, releases = release_baseline(st, policy, token, spec, name, candidate, current, commits, tallylock)
        if baseline is None:
            baseline = {"kind": "releases"}
            st.path("releases.json").write_text(json.dumps(releases), encoding="utf-8")
    return baseline, resolve_anchor(st, policy, baseline, name, token, candidate, tallylock, commits)


def resolve_anchor(st, policy, baseline, name, token, candidate, tallylock, commits):
    """The release that a check compares with too: the one that anchor-baseline names, or for a baseline of the branch
    the last one. None without a baseline."""
    if baseline["kind"] not in COMPARED:
        return None
    if policy["anchor_baseline"]:
        return anchor_release(st, policy["anchor_baseline"][len("release:"):], name, candidate, token, commits)
    if baseline["kind"] == "branch":
        return last_release_anchor(st, policy, name, candidate, token, commits, tallylock)
    return None


# Baselines a gate compares with, as opposed to the reasons for having none.
COMPARED = ("file", "release", "branch")
# Where the comment job keeps the commit under test, the one it is merged into, and the baseline's.
TESTED_REF, BASE_REF, OLD_REF = "refs/tallylock/tested", "refs/tallylock/base", "refs/tallylock/baseline"
NEWEST_REF = "refs/tallylock/newest"


def fetch_commits(cwd, refs, token, *extra):
    """Fetch SOURCE:DEST refs of this repository. Nothing is checked out."""
    done = run([tool("git"), "fetch", "-q", "--no-tags", *extra, repo_url(), *(f"+{ref}" for ref in refs)], cwd=cwd,
               extra=auth_env(token))
    if done.returncode != 0:
        raise Stop(5, None, "Could not fetch the commits of this pull request and its base.", "github")


def base_commit(candidate, pull, cwd):
    """The commit the tested change is merged into: the first parent. For a pull request GITHUB_SHA must be GitHub's
    test merge, whose second parent is the head commit of the event."""
    parents = (git("rev-parse", f"{candidate}^@", cwd=cwd) or "").split()
    if pull["number"] is None:
        if not parents:
            raise Stop(2, None, "The merge group's commit has no parent.")
    elif len(parents) != 2 or parents[1] != pull["head"]:
        raise Stop(2, None, "The tested commit is not GitHub's test merge of this pull request's head commit.")
    return parents[0]


def git_changes(base, candidate, cwd=None):
    """The paths a change touches, both sides of a rename included. Only the trees of the two commits are read."""
    return git_paths(["diff-tree", "-r", "--name-only", "--no-renames", "-z", base, candidate], cwd)


def git_paths(args, cwd):
    result = run([tool("git"), *args], cwd=cwd)
    if result.returncode != 0:
        raise Stop(5, None, "Could not read what this pull request changes.")
    return set(result.stdout.decode("utf-8", "replace").split("\0")) - {""}


FLOW_FILE = re.compile(r"\.github/workflows/[^/\x00-\x1f]{1,200}\.ya?ml")


def workflow_path():
    """This workflow's file, from GITHUB_WORKFLOW_REF: OWNER/REPO/PATH@refs/.... The name of a file can hold an @, but
    no slash, so the first "@refs/" ends it."""
    path = env("GITHUB_WORKFLOW_REF").removeprefix(env("GITHUB_REPOSITORY") + "/").split("@refs/")[0]
    return path if FLOW_FILE.fullmatch(path) else None


def comment_lacks_files(inp):
    """Whether this workflow file gives check-files to one step only, and has a step that writes a comment. The comment
    job cannot know what the check got, so the check looks, in the text of the file: without comment lines, and not in
    one where an alias of YAML can stand for the inputs of a step."""
    try:
        text = re.sub(r"^[ \t]*#.*$", "", Path(workflow_path() or "").read_text(encoding="utf-8"), flags=re.M)
    except (OSError, ValueError):
        return False
    return bool(inp["check_files"]) and "tallylock-action/comment@" in text and ": *" not in text and len(
        re.findall(r"""^[ \t]*["']?check-files["']?[ \t]*:""", text, re.M)) == 1


def own_parts(inp):
    """The files of the check itself that have fixed words: {path: words}."""
    baseline = inp["baseline"][len("file:"):] if inp["baseline"].startswith("file:") else None
    return {posixpath.normpath(path): words for words, path in (
        ("the workflow file", workflow_path()), ("the lock", inp.get("lock")), ("the test set", inp.get("dataset")),
        ("the baseline file", baseline)) if path}


# A path under .github/ in a workflow file, an action or a script, up to a blank, a quote, a sign of a shell or the end
# of a list. What a step uses of this repository, and of another one. A line that is only a comment.
HUB_PATH = re.compile(r"""(?<![\w.-])\.github(?![\w.-])(?:/[^\s"'`;|&<>(),\\{}\[\]]*(?:[{\[]\S*)?)?""")
USES_HERE = re.compile(r"""\buses["']?\s*:\s*["']?\./([^\s"'#,{}]+)""")
USES_THERE = re.compile(r"""\buses["']?\s*:\s*["']?(?!\./)[^\s"'#,{}]+@[^\s"'#,{}]*""")
COMMENT_LINE = re.compile(r"^\s*#.*$", re.M)
# What starts a workflow: its on:, with every line below it. A list can stand as far left as the word above it. And
# pull_request there, behind on: or first in its line: no word of a comment, and no branch of that name.
STARTS = re.compile(r"""^\ufeff?(["']?)on\1[ \t]*:.*\n(?:[ \t#-].*\n|\n)*""", re.M)
ON_PULLS = re.compile(r"""^(?:\ufeff?["']?on["']?[ \t]*:[^#\n]*?|[ \t\[{"',\w-]*?)\bpull_request"""
                      r"""["']?[ \t]*(?:[:,\]}#]|$)""", re.M)
# How many files are read to see what a workflow uses, and how many workflows to find another check of the same name.
HUB_READS = 12


def hub_names(text):
    """The paths in this repository that the text of a workflow file, an action or a script uses: any under .github/
    that it names, and actions elsewhere. Nothing of a comment line, of another repository or of the filters of on:."""
    text = USES_THERE.sub("", COMMENT_LINE.sub("", STARTS.sub("", f"{text}\n")))
    return {posixpath.normpath(name) for name in [*HUB_PATH.findall(text), *USES_HERE.findall(text)]}


def counts_with(name, there):
    """What a name stands for: a folder, or a file with the folder that it lies in, because a script can use what is
    beside it. .github/ and .github/workflows/ hold files of every kind, so there it is the file alone. A name that is
    not there can be the beginning of one with a blank."""
    if any(path.startswith(f"{name}/") for path in there):
        return [name]
    folder = posixpath.dirname(name)
    return [name if name in there else f"{name}*"] + [folder] * (folder not in (".github", ".github/workflows"))


def used_there(changed, there, read):
    """The changed files under .github/ that this check uses: those that its workflow file names, or a file that it
    names in turn, with all that counts with them. An action is a folder. A name with an expression or a variable in it,
    or a file that cannot be read, can stand for every one."""
    names, queue, seen = set(), [workflow_path()], set()
    while queue:
        path = queue.pop(0)
        if path in seen:
            continue
        seen.add(path)
        text = read(path) if path and len(seen) <= HUB_READS else None
        if text is None:
            return changed
        found = hub_names(text.decode("utf-8", "replace")) - names
        if any(re.search(r"[${\[]", name) for name in found):
            return changed
        names |= found
        for name in sorted(found):
            actions = [f"{name}/{end}" for end in ("action.yml", "action.yaml") if f"{name}/{end}" in there]
            queue += actions or ([name] if name in there else sorted(matching([name], there)))
    used = matching([item for name in names for item in counts_with(name, there)], changed)
    return [path for path in changed if path in used]


# The fixed words for such a file. The comment has its name.
IN_HUB = "another file under .github"


def changed_here(inp, paths, there, read):
    """What a pull request changes of the check itself: changed holds fixed words. hub holds the files under .github/
    that count too, because this check uses them, and other_hub the rest of those. A workflow among these cannot change
    this check, but it could write a comment as the same bot."""
    parts = own_parts(inp)
    changed = [words for path, words in parts.items() if path in paths]
    hub = sorted(path for path in paths if path.startswith(".github/") and path not in parts)
    used = used_there(hub, there, read) if hub else []
    return {"changed": changed + [IN_HUB] * bool(used), "hub": used,
            "other_hub": [path for path in hub if path not in used]}


def plan_command(path):
    """The command in the plan of a receipt file, or nothing when it cannot be read."""
    try:
        plan = json.loads(json.loads(Path(path).read_text(encoding="utf-8"))["plan"])
        return [item for item in plan["metadata"]["tallylock_plan"]["argv"] if isinstance(item, str)]
    except (OSError, ValueError, KeyError, TypeError, RecursionError):
        return []


def named_by(command, paths):
    """The paths that a command names as an argument, or inside one: --data=evals/a.csv, or the text for a shell."""
    command = command or []
    words = [word for item in command for word in re.split(r"""[\s"'`=:,;&|()<>]+""", item)]
    named = {posixpath.normpath(word) for word in (*command, *words) if word}
    return [path for path in paths if path in named]


# How the words of a command are read. An interpreter runs the file right behind it, whatever its name. After an option,
# a script is the program only when a known runner is there: another tool can call anything --script. LOADS are options
# of node whose file comes before the program.
SHELL = re.compile(r"(?:.*/)?(?:ba|z|da|k)?sh")
INTERPRETER = re.compile(r"(?:.*/)?(?:python|pypy|node|ruby|perl|php|Rscript|(?:ba|z|da|k)?sh)[0-9.]*")
RUNNER = re.compile(rf"{INTERPRETER.pattern}|(?:.*/)?(?:uvx?|npx|bunx?|deno|tsx|ts-node)")
SCRIPT = re.compile(r".*\.(?:py|ipynb|[cm]?[jt]sx?|(?:ba|z)?sh|rb|pl|php|r|jl|go)", re.I)
LOADS = ("-r", "--require", "--import", "--loader")
# The config that promptfoo finds by itself. The tools that get files or folders with tests, and after how many words,
# as in "deepeval test run FILE". Options of theirs whose value is no file. What they run in a folder: Inspect AI every
# file of Python, the others what pytest takes for a test.
PROMPTFOO = tuple(f"promptfooconfig.{end}" for end in ("yaml", "yml", "json", "js", "cjs", "mjs", "ts", "cts", "mts"))
SUITES = {"pytest": 1, "py.test": 1, "inspect": 2, "inspect_ai": 2, "deepeval": 3}
VALUES = ("-k", "-m", "-n", "-o", "-p", "-W")
INSPECT = re.compile(r"\.(?:py|ipynb)$")
PYTEST = re.compile(r"/(?:test_[^/]*|[^/]*_test|conftest)\.py$")
# The name of a folder that holds a test. "retrieval" and "latest" have two of these words in them by chance.
TEST_FOLDER = re.compile(r"(?<!ri)eval|(?<!la)test|bench", re.I)


def test_files(command, there):
    """(files, folders) that the test is made of, as far as the words of its command tell: what pytest and the like get
    and run, and for any other line the program that it runs, or else its config. there: every file of the tested
    commit. What a program or a shell script loads is not seen."""
    command = command or []
    lines, shell, inside, files, folders = [command], False, "", [], []
    for word, text in zip(command, command[1:]):
        shell = shell or bool(SHELL.fullmatch(word))
        if shell and re.fullmatch(r"-[a-z]*c", word):
            lines += [re.findall(r"""[^\s"'`<>()]+""", part) for part in re.split(r"[;&|\n]+", text)]

    def place(word):
        """The path in the repository. After "@" Inspect AI names a task, and after "::" pytest names a test."""
        found = [posixpath.normpath(posixpath.join(inside, part)) for part in (word, re.split("@|::", word)[0])]
        return found[0] if found[0] in there else found[1]
    for words in lines:
        if words[:1] == ["cd"]:
            # A variable or a full path is most likely the top of the repository, as $GITHUB_WORKSPACE is.
            inside = posixpath.join(inside, *words[1:2]) if not re.match(r"[$/~]", "".join(words[1:2])) else ""
            continue
        tools = [posixpath.basename(word).partition("@")[0] for word in words]
        runner, pairs = any(RUNNER.fullmatch(word) for word in words), list(zip(["", *words], words))
        configs = [place(word.removeprefix("--config=")) for before, word in pairs
                   if before in ("-c", "--config") or word.startswith("--config=")]
        suite = next((number + SUITES[name] for number, name in enumerate(tools) if name in SUITES), None)
        if "promptfoo" in tools:
            files += configs or [place(name) for name in PROMPTFOO]
        elif suite:
            given = [place(word) for before, word in pairs[suite:] if before not in VALUES and word[:1] != "-"]
            for path in given or [place(".")]:
                inner = [name for name in there if name.startswith(f"{path}/")]  # none for "." itself
                files += [path, *filter((INSPECT if {"inspect", "inspect_ai"} & {*tools} else PYTEST).search, inner)]
                folders += [f"{path}/"] * bool(inner)
        else:
            scripts = []
            for number, (before, word) in enumerate(pairs):
                if before == "-m":
                    scripts += [place(word.replace(".", "/") + end) for end in (".py", "/__main__.py")]
                elif not number or INTERPRETER.fullmatch(before) or SCRIPT.fullmatch(place(word)) and (
                        before not in LOADS and (runner or before[:1] != "-")):
                    scripts.append(place(word))
            files += next(([path] for path in scripts if path in there), configs)
    return {path for path in files if path in there}, tuple(folders)


def test_parts(command, paths, there):
    """Those of the changed paths that can be a part of the test: its files, and what lies beside one of them or in a
    folder that pytest gets, when a folder on the path has a name for tests. Elsewhere it can be the code that is
    tested. A text (.txt, .md) and a hidden file count only by their own name. More likely the first is what is tested,
    or a page for people."""
    files, folders = test_files(command, there)
    beside = {posixpath.dirname(path) for path in files}
    return [path for path in paths if path in files or TEST_FOLDER.search(posixpath.dirname(path))
            and (posixpath.dirname(path) in beside or path.startswith(folders))
            and not re.search(r"(?:^|/)\.[^/]*$|\.(?:txt|md)$", path, re.I)]


def what_changed(inp, base, candidate, baseline, command, cwd=None, token=None, read=None):
    """What a pull request changes of its own check, for the state: see changed_here(). test holds the files that
    can be a part of the test: those of check-files, and what the command tells. named holds the other files that the
    command names. Both also hold what somebody else changed after the baseline, a lock or a test set too: [path,
    whether this pull request changes it]. lost holds the lines of check-files that name no file. unseen: nothing here
    shows a file of the test. token: that of the comment job, which has to fetch the baseline's commit first. read: a
    file of the candidate, where no clone has it."""
    own = since = git_changes(base, candidate, cwd)
    if baseline.get("commit") not in (None, base):
        try:
            if token:
                fetch_commits(cwd, [f"{baseline['commit']}:{OLD_REF}"], token, "--depth=1", "--filter=blob:none")
            since = git_changes(baseline["commit"], candidate, cwd)
        except Stop:
            pass  # Only a line that warns needs that commit, and a clone does not always have it.
    parts, patterns = own_parts(inp), inp["check_files"]
    there = own | git_paths(["ls-tree", "-r", "--name-only", "-z", candidate], cwd)
    rest = sorted(path for path in since | own if path not in parts and not path.startswith(".github/"))
    test = {*matching(patterns, rest), *test_parts(command, rest, there),
            *(path for path in since - own if parts.get(path) in ("the lock", "the test set"))}
    named = {*named_by(command, rest)} - test - (own - since)
    return {**changed_here(inp, own, there, read or (lambda path: content_at(path, candidate, None, True))),
            "test": [[path, path in own] for path in sorted(test)],
            "named": [[path, path in own] for path in sorted(named)],
            "lost": [pattern for pattern in patterns if not matching([pattern], there)],
            "unseen": not (patterns or any(test_files(command, there)) or named_by(command, there))}


# A-2: the baseline of a pull request is the artifact that the base branch's own run made. GitHub says which run made
# an artifact, and only the jobs of that run can make one. A push to some branch adds none, the ledger store included.

# What may record a baseline on a branch.
RECORDING = ("push", "schedule", "workflow_dispatch")
# How far a search goes: 20 pages of 50 runs for each event, the artifacts of 100 runs, and at one commit those of 10.
RUN_PAGES, RUNS_ASKED, RUNS_READ = 20, 100, 10
# What GitHub calls a run that nobody has to do anything for. One that waits for an approval can wait for days.
GOING = ("requested", "queued", "pending", "in_progress")
ARCHIVE_LIMIT, FILE_LIMIT = 40 * 1024 * 1024, 16 * 1024 * 1024


class Unread(Exception):
    """GitHub has more automatic runs than a search reads, so the nearest one is not known."""


class Runs:
    """The push, scheduled and manual runs of this workflow and their artifacts for one gate, as GitHub's Actions API
    records them, or as they were at a time (at). Every list and every artifact is read once."""

    def __init__(self, token, name):
        self.token, self.name, self.answers, self.read = token, f"tallylock-{name}", {}, {}
        # (when GitHub stored it, its commit) of every artifact of this gate that was found, whatever the time.
        self.stored = set()
        self.at(None)
        me = api_or_missing(f"actions/runs/{env('GITHUB_RUN_ID')}", token) or {}
        self.workflow, self.repository = me.get("workflow_id"), (me.get("repository") or {}).get("id")
        if type(self.workflow) is not int or type(self.repository) is not int:
            raise Stop(5, None, "GitHub does not say which workflow this run belongs to.")

    def at(self, before):
        """Look at the runs as they were before a time, where an artifact that GitHub stored later is not there yet.
        None: as they are now."""
        # The commits that hold an artifact of this gate, and finished runs that hold none, as far as anybody asked.
        self.before, self.holding, self.bare = before, set(), {}

    def ask(self, path):
        """A list from the API that must be there."""
        if path not in self.answers:
            self.answers[path] = api_or_missing(path, self.token, there=True)
        return self.answers[path]

    def page(self, event, number, branch=None, commit=None):
        """(one page of the runs of an event, newest first, whether it was full). Each event is asked for by itself, so
        runs of pull requests, which a fork can make, never fill a page."""
        where = (f"&branch={urllib.parse.quote(branch, safe='')}" if branch else "") + (
            f"&head_sha={commit}" if commit else "")
        value = self.ask(f"actions/workflows/{self.workflow}/runs?event={event}&per_page=50&page={number}{where}")
        items = value.get("workflow_runs") or []
        return [run for run in items if self.counts(run, event, branch) and commit in (None, run["head_sha"])], len(
            items) == 50

    def pages(self, branch=None, commit=None):
        """These runs, newest first, page by page: on one branch, or on any, and of one commit or of all."""
        events = list(RECORDING)
        for number in range(1, RUN_PAGES + 1):
            found = []
            for event in list(events):
                items, full = self.page(event, number, branch, commit)
                if not full:
                    events.remove(event)
                found += items
            yield found
            if not events:
                return

    def nearest(self, branch, chain):
        """The runs of a branch at the commits of chain, {commit: commits back}, the nearest first over all pages. A
        branch moves forward, so the newest run of each event is its nearest too, and three sorted lists are merged.
        Each is read only as far as it is needed."""
        def near(run):
            return chain[run["head_sha"]], -run["id"]

        def listed(event):
            for number in range(1, RUN_PAGES + 1):
                items, full = self.page(event, number, branch)
                yield from sorted((run for run in items if run["head_sha"] in chain), key=near)
                if not full:
                    return
            if event != "workflow_dispatch":
                raise Unread
        return heapq.merge(*map(listed, RECORDING), key=near)

    def counts(self, run, event, branch):
        """Whether GitHub's own record says what was asked for."""
        return (type(run.get("id")) is int and run.get("event") == event and run.get("workflow_id") == self.workflow
                and (run.get("head_repository") or {}).get("id") == self.repository
                and bool(COMMIT_RE.fullmatch(str(run.get("head_sha")))) and branch in (None, run.get("head_branch")))

    def artifacts(self, run):
        """The artifacts of this gate that a run made, newest first by their time, because GitHub's artifact IDs do not
        follow it. GitHub's record of each must name that run."""
        value = self.ask(f"actions/runs/{run['id']}/artifacts?name={self.name}&per_page=100")
        own = {"id": run["id"], "head_sha": run["head_sha"], "head_branch": run["head_branch"],
               "repository_id": self.repository, "head_repository_id": self.repository}
        found = [item for item in value.get("artifacts") or [] if type(item.get("id")) is int
                 and item.get("name") == self.name and isinstance(item.get("workflow_run"), dict)
                 and all(item["workflow_run"].get(key) == wanted for key, wanted in own.items())]
        self.stored.update((made_at(item), run["head_sha"]) for item in found)
        there = [item for item in found if self.before is None or made_at(item) < self.before]
        if there:
            self.holding.add(run["head_sha"])
        elif not found and run.get("status") == "completed":
            self.bare.setdefault(run["head_sha"], run)
        return sorted(there, key=made_at, reverse=True)

    def unfinished(self, run):
        """Whether a run is the first attempt of a push or a scheduled run, is queued or going, and has stored no
        artifact of this gate yet. Then its result comes by itself."""
        return (run.get("event") in ("push", "schedule") and run.get("run_attempt") == 1
                and run.get("status") in GOING and not self.artifacts(run))

    def download(self, artifact):
        """The bytes of an artifact's zip, or None when it has expired."""
        size, digest = artifact.get("size_in_bytes"), artifact.get("digest")
        if type(size) is not int or size > ARCHIVE_LIMIT:
            raise refused_baseline()
        result = gh(["api", f"repos/{env('GITHUB_REPOSITORY')}/actions/artifacts/{artifact['id']}/zip"], self.token)
        if result.returncode != 0:
            if re.search(rb"HTTP (?:404|410)", result.stderr):
                return None
            raise Stop(5, None, "The artifact of the base branch's run could not be downloaded.", "github")
        if digest is not None and digest != f"sha256:{hashlib.sha256(result.stdout).hexdigest()}":
            raise refused_baseline()
        return result.stdout

    def recorded(self):
        """Whether one of the newest of these runs, on any branch, holds an artifact of this gate."""
        newest = (run for page in self.pages() for run in page)
        return any(self.artifacts(run) for run in itertools.islice(newest, RUNS_ASKED))


def made_at(artifact):
    return str(artifact.get("created_at"))


def refused_baseline():
    return Stop(3, "baseline_refused", SENTENCES["baseline_refused"])


def api_or_missing(path, token, *flags, there=False):
    """The API's answer, or None when it says 404. Any other failure stops the job, so that an outage never looks
    like a run that is gone. So does a 404 for a list that must be there, because one that holds nothing is empty."""
    result = gh(["api", *flags, f"repos/{env('GITHUB_REPOSITORY')}/{path}"], token,
                final="401|403" if there else "401|403|404|410")
    text = result.stderr.decode("utf-8", "replace")
    if result.returncode != 0 and "HTTP 404" in text and not there:
        return None
    if result.returncode != 0 and "HTTP 403" in text and "rate limit" not in text:
        raise Stop(2, None, "GitHub did not let this job read workflow runs or pull requests. The check needs "
                            "permissions: actions: read, and comment needs pull-requests: write too.", "permission")
    try:
        value = json.loads(result.stdout.decode("utf-8")) if result.returncode == 0 else None
    except ValueError:
        value = None
    if not isinstance(value, (dict, list)):
        raise Stop(5, None, "The GitHub API could not be read.", "github")
    return value


def by_hand(baseline):
    """Whether a person chose to make a branch baseline: a manual run, or any attempt after the first."""
    return baseline.get("event") == "workflow_dispatch" or baseline.get("attempt", 1) > 1


def recorded_commits(runs, branch, start, chain):
    """The commits that may have a baseline, the nearest first: start, whatever else ran since, then those of the runs
    that hold an artifact. Manual runs are counted apart from the 100 others, so they never use up the search."""
    yield start
    seen, asked, manual = {start}, 0, 0
    for run in runs.nearest(branch, chain):
        if run["head_sha"] in seen:
            continue
        if run["event"] == "workflow_dispatch":
            manual += 1
            if manual > RUNS_ASKED:
                continue
        else:
            asked += 1
            if asked > RUNS_ASKED:
                return
        if runs.artifacts(run):
            seen.add(run["head_sha"])
            yield run["head_sha"]


def recorded_baseline(st, policy, name, token, tallylock, commits, ref, start, before, automatic=False, runs=None):
    """What runs on the branch ref recorded at the commit start, or at its nearest first-parent ancestor. A run without
    usable results never counts. When the nearest is a run by hand which got worse or could not be compared, the nearest
    older automatic run counts instead, if there is one. With automatic, runs by hand never count. before is the commit
    whose workflow file says whether the branch records baselines already."""
    runs, branch = runs or Runs(token, name), ref.removeprefix("refs/heads/")
    chain = {start: 0, **{commit: behind for behind, commit in enumerate(
        (git("rev-list", "--first-parent", start, cwd=commits.cwd) or "").split())}}
    missing, hand, empty = {"kind": "branch_missing", "branch": branch, "base": start}, None, {}

    def chosen(found, **more):
        return {**found, **more, **without_file(runs, name, chain, found["behind"], token, commits.checkout)}
    try:
        for commit in recorded_commits(runs, branch, start, chain):
            found = baseline_at(st, policy, name, tallylock, runs, branch, commit, automatic=automatic or bool(hand))
            if isinstance(found, dict) and found["empty"]:
                # The nearest one is named, whatever lies behind it.
                empty = empty or {"without_results": {"behind": chain[commit], **{key: found[key] for key in (
                    "commit", "run", "attempt", "empty", "completed", "runs")}}}
                found = found["other"]
            if isinstance(found, dict):
                found.update(base=start, behind=chain[commit], **empty)
                if hand:
                    return chosen(found, passed_over={key: hand[key] for key in ("commit", "run", "attempt", "state")})
                if not by_hand(found) or found["state"] in ("fine", "first"):
                    return chosen(found)
                hand = found
            elif found == "baseline_refused" and not hand:
                raise refused_baseline()
            elif found and not hand:
                return {**missing, "reason": found, **empty}
    except Unread:
        return {**missing, "reason": "branch_baseline_not_found"}
    if hand:
        return chosen(hand)
    if empty:
        return {**missing, "reason": "branch_without_results", **empty}
    # GitHub deletes old runs with their artifacts, so "nothing there" is a first adoption only when the branch's own
    # workflow file does not ask for baselines yet. Nor is it one when another branch has some: a pull request must not
    # get a green check on a branch without baselines and then change its base.
    path = workflow_path()
    if path is None:
        raise Stop(5, None, "GITHUB_WORKFLOW_REF does not name this workflow's file.")
    text = before and content_at(path, before, token, commits.checkout)
    known = asks_for_branch((text or b"").decode("utf-8", "replace")) or runs.recorded()
    return {**missing, "reason": "branch_baseline_not_found" if known else None}


def without_file(runs, name, chain, behind, token, checkout):
    """The nearest run of the branch that has finished, is nearer than the baseline and has no artifact of this gate:
    somebody deleted it, or ran it again and stopped it, or it never made one. That blocks nothing. It is said only
    where the workflow file of that commit has this gate for certain."""
    near = [(chain[commit], run) for commit, run in runs.bare.items()
            if commit not in runs.holding and chain.get(commit, behind) < behind]
    if not near:
        return {}
    away, run = min(near, key=lambda item: item[0])
    try:
        text = workflow_path() and content_at(workflow_path(), run["head_sha"], token, checkout)
    except Stop:
        text = None
    return {"without_file": {"commit": run["head_sha"], "run": run["id"], "behind": away}} if (
        name in check_names(text)) else {}


def check_names(text):
    """The names of the checks in a workflow file, None for one that is not known."""
    return [step_name(inputs) for kind, _, inputs in action_steps((text or b"").decode("utf-8", "replace")) if not kind]


def step_name(inputs):
    """The name that a step of ours works under, from its inputs in a workflow file. None: the file does not show it."""
    return None if inputs is None else inputs.get("name", CHECK_INPUTS["name"])


def standing(baseline):
    """Which baseline of one commit counts: the lowest number. A run by hand comes after every automatic one, except
    that a fine one comes before an automatic one that got worse. One without usable results comes last."""
    if baseline["empty"]:
        return 9
    if by_hand(baseline):
        return {"fine": 2, "first": 4, "unknown": 5}.get(baseline["state"], 6)
    return {"unknown": 1, "worse": 3}.get(baseline["state"], 0)


def baseline_at(st, policy, name, tallylock, runs, branch, commit, automatic=False):
    """The baseline among what the runs of one commit recorded, or what its automatic runs did: a dictionary, None, or
    the reason that none of them can be used. Of two that stand equal the newest counts."""
    usable, reason = [], None
    for run, artifact, at_will in recorded_at(runs, branch, commit):
        # What is left cannot stand before a good automatic run, nor manual runs before any that did not get worse.
        if at_will and automatic or usable and min(map(standing, usable)) <= at_will:
            break
        found = runs.read.get(artifact["id"])
        try:
            data = None if found or artifact.get("expired") else runs.download(artifact)
            found = found or data and read_baseline(st, policy, name, tallylock, data, run, artifact["id"])
        except Stop as stop:
            if stop.reason != "baseline_refused":
                raise
            found, reason = None, stop.reason
        runs.read[artifact["id"]] = found
        if not found:
            reason = reason or "baseline_expired"
        elif not automatic or not by_hand(found):
            usable.append({**found, "made": made_at(artifact)})
    usable.sort(key=lambda item: item["made"], reverse=True)
    best = min(usable, key=standing, default=reason)
    # A run without usable results stands for nothing. What else was there can still end the search.
    return {**best, "other": reason} if isinstance(best, dict) and best["empty"] else best


def recorded_at(runs, branch, commit):
    """(run, artifact, whether somebody chose to make it) for the runs of one commit: the first attempt of each push and
    scheduled run, then manual runs and later attempts. Each group is newest first, from 10 runs at most."""
    found = sorted((run for page in runs.pages(branch, commit) for run in page), key=lambda run: -run["id"])

    def holders(by_hand):
        asked = [run for run in found if (run["event"] == "workflow_dispatch") == by_hand][:RUNS_ASKED]
        return itertools.islice(((run, made) for run in asked for made in [runs.artifacts(run)] if made), RUNS_READ)
    later = []
    for run, (*more, first) in holders(False):
        later += [(run, artifact, True) for artifact in more]
        yield run, first, False
    later += [(run, artifact, True) for run, made in holders(True) for artifact in made]
    yield from sorted(later, key=lambda item: made_at(item[1]), reverse=True)


# A baseline input, however it is written, and the values that are no branch for certain.
BASELINE_KEY = re.compile(r"""(?<![\w-])(["']?)baseline\1\s*:([^\n]*)""", re.I)
OTHER_BASELINE = re.compile(r"""\s*(["']?)(?:none|release|(?:release|file):[^\s"'#,{}$]+)\1\s*(?:#.*)?""")


def asks_for_branch(text):
    """Whether a workflow file may give a gate baseline: branch. An expression may, and so may a workflow or a local
    action that it calls."""
    text = re.sub(r"(?m)^\s*#.*$", "", text)
    return bool(re.search(r"""\buses["']?\s*:\s*["']?(?:\.|[^\s"'@]+\.ya?ml\b)""", text)) or any(
        not OTHER_BASELINE.fullmatch(value) for _, value in BASELINE_KEY.findall(text))


def read_baseline(st, policy, name, tallylock, data, run, number):
    """The receipt file in the zip of a run, bound to that run, and what the run's own check said about it."""
    receipt, content, report = artifact_files(data, name)
    path = st.path("baseline", str(number), receipt)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    facts, intact, empty = file_facts(tallylock, path, policy)
    report = parsed_report(report) or {"candidate": {}, "context": {}}
    own = {"event": run["event"], "ref": f"refs/heads/{run['head_branch']}", "sha": run["head_sha"],
           "run_id": str(run["id"])}
    attempt = str(report["context"].get("run_attempt"))
    if not (intact and facts.get("head") == run["head_sha"] and (facts.get("diff_clean") or policy["allow_dirty"])
            and facts.get("plan_id") == report["candidate"].get("plan_id")
            and all(report["context"].get(key) == wanted for key, wanted in own.items())
            and re.fullmatch(r"[1-9][0-9]{0,8}", attempt)):
        raise refused_baseline()
    said = (report.get("action") or {}).get("branch_state") or {}
    return {"kind": "branch", "branch": run["head_branch"], "commit": run["head_sha"], "run": run["id"],
            "event": run["event"], "attempt": int(attempt), "file": str(path), "sha256": sha256_file(path),
            "empty": empty, "completed": facts.get("completed"), "runs": facts.get("runs"),
            "state": said["state"] if said.get("state") in OWN_STATES else "unknown", "against": said.get("commit"),
            **said_broken(said)}


def said_broken(said):
    """What own_words() and still_broken() left in a report, as far as it has the form that they give it."""
    def kept(item):
        return isinstance(item, list) and len(item) == 3 and case_names(item[2]) and all(
            isinstance(commit, str) and COMMIT_RE.fullmatch(commit) for commit in item[:2])
    names, more, since = said.get("broke"), said.get("more"), said.get("since")
    return {**({"broke": names, "more": more} if case_names(names) and type(more) is int and (
                0 <= more < 10 ** 6) else {}),
            **({"since": since} if isinstance(since, list) and all(map(kept, since)) and sum(
                len(item[2]) for item in since) <= KEPT else {}),
            **{key: True for key in ("only_cost", "test_changed", "since_more") if said.get(key) is True}}


def case_names(names):
    """Whether this is a list of names of cases, each as long as a lock allows."""
    try:
        return isinstance(names, list) and 0 < len(names) <= KEPT and all(
            isinstance(name, str) and 0 < len(name.encode("utf-8")) <= 128 for name in names)
    except UnicodeEncodeError:
        return False


def artifact_files(data, name):
    """(name of the receipt file, its bytes, the bytes of the gate report) from an artifact's zip, which must hold
    exactly these two, as regular files."""
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            items = {item.filename: item for item in archive.infolist()}
            receipt = next((key for key in items if asset_re(name).fullmatch(key)), None)
            files = [items.get(receipt), items.get(f"tallylock-{name}-gate.json")]
            if len(archive.infolist()) != 2 or None in files or any(
                    item.file_size > FILE_LIMIT or stat.S_IFMT(item.external_attr >> 16) not in (0, stat.S_IFREG)
                    or item.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED) for item in files):
                raise refused_baseline()
            return receipt, *(archive.read(item) for item in files)
    except (zipfile.BadZipFile, zlib.error, EOFError, NotImplementedError, RuntimeError, ValueError, OSError):
        raise refused_baseline() from None


# What a run on the base branch said about itself: its plan compared with the baseline before it.
OWN_STATES = ("fine", "worse", "unknown", "first")


def own_state(report):
    """What a comparison says of a run on the base branch. Runs that disagree with each other leave it open. Another
    lock gives None: this run is then the first one with its lock."""
    states, codes = set(report["claims"].values()), {item["code"] for item in report["reasons"]}
    if "lock_changed" in codes:
        return None
    undecided = states & {"unknown", "not_comparable", "not_compared"} or "runs_disagree" in codes
    return "worse" if "worse" in states else "unknown" if undecided else "fine"


def gate_files(plan, name):
    """The gate reports stored beside a plan for this gate's name: gates/<run>-<attempt>-<name>.json."""
    folder = plan/"gates"
    return sorted(path for path in folder.iterdir() if (match := GATE_FILE_RE.fullmatch(f"gates/{path.name}"))
                  and match.group(1) == name) if folder.is_dir() else []


def parsed_report(data):
    """A gate report with its candidate and context as objects, or None."""
    try:
        value = json.loads(data.decode("utf-8"))
    except (ValueError, RecursionError):
        return None
    if not isinstance(value, dict) or value.get("format") not in GATE_FORMATS:
        return None
    return value if all(isinstance(value.get(key), dict) for key in ("candidate", "context")) else None


def last_release_anchor(st, policy, name, candidate, token, commits, tallylock):
    """A-2: with a branch baseline, the newest earlier release that carries a receipt is the anchor, without those that
    nothing can be compared with. auto marks an anchor nobody named: gate_run leaves it out when it cannot be compared.
    """
    facts = previous_releases(release_facts(name, candidate, token, commits), policy, None)
    for number, chosen in enumerate(item for item in facts if len(item["matching"]) == 1):
        immutable, required = immutability(st, policy, chosen["rel"], token)
        if required and immutable != "true":
            st.note("anchor_mutable")
            return None
        path = download_asset(chosen["tag"], chosen["matching"][0], st.path(f"anchor-{number}"), token)
        if usable_release(st, tallylock, path, policy, chosen["tag"]):
            return {"file": str(path), "tag": chosen["tag"], "commit": chosen["commit"], "ancestor": True,
                    "auto": True}
    return None


def content_at(relative, ref, token, checkout):
    """A file of the repository at a commit, or None: from the clone, or through the contents API where there is
    none."""
    if checkout:
        result = run([tool("git"), "show", f"{ref}:{posixpath.normpath(relative)}"])
    else:
        quoted = "/".join(urllib.parse.quote(part) for part in relative.split("/"))
        result = gh(["api", "-H", "Accept: application/vnd.github.raw", f"repos/{env('GITHUB_REPOSITORY')}/contents/"
                     f"{quoted}?ref={ref}"], token)
        if result.returncode != 0 and b"HTTP 404" not in result.stderr:
            raise Stop(5, None, "The GitHub API could not be read.", "github")
    return result.stdout if result.returncode == 0 else None


def file_at(relative, ref, folder, token, checkout):
    """The baseline file as it stands at a commit."""
    data = content_at(relative, ref, token, checkout)
    if data is None:
        raise Stop(2, None, f"The baseline file named by input baseline does not exist at commit {ref[:8]}.")
    folder.mkdir(parents=True, exist_ok=True)
    path = folder/"baseline.tallylock.json"
    path.write_bytes(data)
    return path


def anchor_release(st, tag, name, candidate, token, commits):
    """G-17: resolve the anchor like a release:<tag> baseline; the gate checks ancestry through --anchor-ancestor."""
    rel = next((item for item in list_releases(token) if item["tag_name"] == tag and not item.get("draft")), None)
    if rel is None:
        raise Stop(2, None, "The anchor release named by anchor-baseline was not found.")
    matching = [item.get("name") for item in rel.get("assets") or []
                if isinstance(item, dict) and isinstance(item.get("name"), str) and asset_re(name).fullmatch(
                    item["name"])]
    if len(matching) != 1:
        raise Stop(2, "baseline_ambiguous" if matching else None,
                   SENTENCES["baseline_ambiguous"] if matching else "The anchor release carries no receipt file "
                                                                     "for this gate.")
    commit = commits.tag(tag)
    if commit is None:
        raise Stop(2, None, "The anchor release's tag could not be resolved to a commit.")
    path = download_asset(tag, matching[0], st.path("anchor"), token)
    return {"file": str(path), "tag": tag, "commit": commit, "ancestor": commits.ancestor(commit, candidate)}


def extract_commit(gitdir, commit, dest):
    """Write one store commit's tree to dest (S-2 reads each commit as a ledger folder)."""
    if dest.exists():
        shutil.rmtree(dest)
    dest.mkdir(parents=True)
    result = run([tool("git"), "archive", "--format=tar", commit], cwd=gitdir)
    if result.returncode != 0:
        raise Stop(5, None, "Could not read a commit of the ledger store branch.")
    with tarfile.open(fileobj=io.BytesIO(result.stdout)) as archive:
        members = archive.getmembers()
        if any(member.issym() or member.islnk() or member.name.startswith("/") or ".." in Path(member.name).parts
               for member in members):
            raise Stop(3, "ledger_store_rewritten", "The ledger store holds a link or a path outside the store.")
        try:
            archive.extractall(dest, filter="data")
        except TypeError:
            archive.extractall(dest)


def fetch_store(gitdir, branch, token):
    """Clone the store branch with full history; return its tip, or None when the branch does not exist."""
    extra = auth_env(token)
    git_init(gitdir)
    listing = run([tool("git"), "ls-remote", "--heads", repo_url(), f"refs/heads/{branch}"], cwd=gitdir, extra=extra)
    if listing.returncode != 0:
        raise Stop(5, None, "Could not reach the ledger store branch.", "github")
    if not listing.stdout.strip():
        return None
    fetched = run([tool("git"), "fetch", "-q", "--no-tags", repo_url(), f"+refs/heads/{branch}:refs/remotes/store/tip"],
                  cwd=gitdir, extra=extra)
    if fetched.returncode != 0:
        raise Stop(5, None, "Could not fetch the ledger store branch.", "github")
    return commit_of("refs/remotes/store/tip", cwd=gitdir)


PLAN_FILE_RE = re.compile(r"\.tallylock/plans/[0-9a-f]{64}/(.+)\Z")
# The only names that store gives a gate report: gates/<run>-<attempt>-<name>.json, with no zero in front of a number.
GATE_FILE_RE = re.compile(r"gates/[1-9][0-9]{0,19}-[1-9][0-9]{0,9}-([a-z0-9][a-z0-9-]{0,31})\.json\Z")


def history_check(gitdir, tip):
    """S-2: each store commit may only add to the one before it, and has one parent at most. Read from git's own
    differences, so the cost is a few milliseconds a commit: under .tallylock/plans a commit may add plain files and
    append whole lines to a plan's ledger.jsonl. Anything else there is a rewrite. Whether the tip itself is a valid
    store is checked by TallyLock when its plans are merged."""
    rewritten = Stop(3, "ledger_store_rewritten", SENTENCES["ledger_store_rewritten"])
    unreadable = Stop(5, None, "Could not check the history of the ledger store branch.")
    started = time.monotonic()
    listed = [line.split() for line in (git("rev-list", "--parents", "--reverse", tip, cwd=gitdir) or "").splitlines()]
    if any(len(line) > 2 for line in listed):
        raise Stop(3, "ledger_store_rewritten", "The ledger store branch holds a merge commit. The store action never "
                                                "makes one, and it can hide a rewrite.")
    commits = [line[0] for line in listed]
    pairs = "".join(f"{new} {old}".strip() + "\n" for old, new in zip(["", *commits], commits))
    diff = run([tool("git"), "-c", "core.quotePath=true", "diff-tree", "--stdin", "-r", "--root", "--raw",
                "--no-renames", "--no-abbrev"], cwd=gitdir, data=pairs.encode("ascii"))
    if not commits or diff.returncode != 0:
        raise unreadable
    appended = []
    for line in diff.stdout.decode("ascii", "replace").splitlines():
        if not line.startswith(":"):
            continue
        fields, _, path = line[1:].partition("\t")
        old_mode, new_mode, old, new, status = fields.split(" ")
        # Attributes could hide files from git archive, which extract_commit uses.
        if path.strip('"').split("/")[-1] == ".gitattributes":
            raise rewritten
        if not path.lstrip('"').startswith(".tallylock/plans/"):
            continue
        match = PLAN_FILE_RE.fullmatch(path)
        if not match or not new_mode.startswith("100"):
            raise rewritten
        name = match.group(1)
        if name.startswith("gates/") and not GATE_FILE_RE.fullmatch(name):
            raise Stop(3, "ledger_store_rewritten", "The ledger store holds a gate report under a name that the store "
                                                    "action never writes.")
        if status == "M" and name == "ledger.jsonl" and old_mode.startswith("100"):
            appended.append((old, new))
        elif status != "A":
            raise rewritten
    for older, newer in blob_pairs(gitdir, appended, unreadable):
        if not newer.startswith(older) or older and not older.endswith(b"\n"):
            raise rewritten
    print(f"History check: {len(commits)} store commits in {time.monotonic() - started:.2f} s.", flush=True)


def blob_pairs(gitdir, pairs, unreadable):
    """The bytes of each (older, newer) pair of blob IDs, one pair at a time."""
    if not pairs:
        return
    with subprocess.Popen([tool("git"), "cat-file", "--batch"], cwd=gitdir, stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE) as process:
        def read(blob):
            process.stdin.write(blob.encode("ascii") + b"\n")
            process.stdin.flush()
            header = process.stdout.readline().split()
            if len(header) != 3 or header[1] != b"blob":
                raise unreadable
            data = process.stdout.read(int(header[2]) + 1)
            return data[:-1]
        for older, newer in pairs:
            yield read(older), read(newer)
        process.stdin.close()


def content_mode(choice_value, token):
    """S-7: redacted in a public repository, full in a private one, unless chosen."""
    if choice_value != "auto":
        return choice_value, "chosen"
    value = gh_json(["api", f"repos/{env('GITHUB_REPOSITORY')}"], token)
    private = value.get("private") if isinstance(value, dict) else None
    if not isinstance(private, bool):
        raise Stop(5, None, "Could not read whether this repository is private (ledger-store-content: auto).")
    return ("full", "private repository") if private else ("redacted", "public repository")


def read_plan(manifest):
    """The head commit, the plan number and whether the tree was clean, from a stored plan's manifest, or None."""
    try:
        value = json.loads(manifest.read_text(encoding="utf-8"))["metadata"]["tallylock_plan"]
        head, number, diff = value["head"], value["plan_number"], value["diff_sha256"]
    except (OSError, ValueError, KeyError, TypeError):
        return None
    if not isinstance(head, str) or not COMMIT_RE.fullmatch(head) or type(number) is not int:
        return None
    return {"head": head, "number": number, "clean": diff == hashlib.sha256(b"").hexdigest()}


def check_restore(st):
    data = st.load()
    inp, baseline = data["inputs"], data["baseline"]
    token = env("TL_TOKEN")
    if not uses_store(inp):
        # A pull request is compared with releases or with runs of the base branch. Its runs are those of this job.
        if inp["ledger_store"] == "none":
            st.note("store_none")
        st.update(store={"state": "none"})
        return
    # S-7: the content mode decides what this run may upload as the ledger artifact too (6.1 step 14).
    mode, why = content_mode(inp["ledger_store_content"], token)
    st.update(content=[mode, why])
    tip = fetch_store(st.path("store", "git"), inp["ledger_branch"], token)
    from_release = baseline.get("kind") == "release"
    if tip is None:
        if from_release:
            raise Stop(3, "ledger_store_missing", SENTENCES["ledger_store_missing"])
        st.note("store_new")
        st.update(store={"state": "new"})
        return
    history_check(st.path("store", "git"), tip)
    tree = st.path("store", "tree")
    extract_commit(st.path("store", "git"), tip, tree)
    if from_release:
        release_in_store(st, baseline, tip, tree)
    restore_plans(st, data["tallylock"], tree, data["candidate"])
    # G-18 (6.1 step 6): stored plans with a gate report for this name, recorded after the baseline commit.
    earlier, unknown = [], []
    base_commit = baseline.get("commit")
    plans = tree/".tallylock"/"plans"
    if base_commit and plans.is_dir():
        for plan in sorted(plans.iterdir()):
            if not HEX64_RE.fullmatch(plan.name) or not gate_files(plan, inp["name"]):
                continue
            head = (read_plan(plan/"manifest.json") or {}).get("head")
            if not head or head == base_commit:
                continue
            if not commit_of(head):
                run([tool("git"), "fetch", "-q", "--no-tags", repo_url(), head], extra=auth_env(token))
            if not commit_of(head):
                # A head this repository cannot resolve is counted as an earlier plan of unknown ancestry.
                earlier.append({"plan_id": plan.name, "head": head})
                unknown.append(plan.name)
            elif is_ancestor(base_commit, head):
                earlier.append({"plan_id": plan.name, "head": head})
    st.update(store={"state": "restored", "tip": tip, "tree": str(tree)}, earlier=earlier, earlier_unknown=unknown)


def restore_plans(st, tallylock, tree, candidate):
    """Put the stored plans into the working tree. TallyLock checks and merges each plan this run may extend: one made
    at this commit, one the working tree holds already, and one that cannot be read. The others are only counted, so
    they are copied: the history check showed that nobody changed them, and checking all of them again would take
    longer with every push."""
    stored, target, chosen = tree/".tallylock"/"plans", Path(".tallylock")/"plans", st.path("restore")
    for plan in sorted(stored.iterdir()) if stored.is_dir() else ():
        head = (read_plan(plan/"manifest.json") or {}).get("head")
        same = head in (None, candidate) or (target/plan.name).exists()
        shutil.copytree(plan, chosen/target/plan.name if same else target/plan.name)
    if not chosen.exists():
        return
    code, _ = tallylock_json(tallylock, ["merge-ledger", "--from", chosen, "--into", "."])
    if code == 3:
        raise Stop(3, "ledger_conflict", SENTENCES["ledger_conflict"])
    if code != 0:
        raise Stop(5, None, "Could not restore the ledger store into the working tree.")


def release_in_store(st, baseline, tip, tree):
    """S-8 and S-6: a baseline release's store tip and plan must still be in the store."""
    state = baseline.get("store_tip_state")
    if state == "set":
        if not is_ancestor(baseline["store_tip"], tip, cwd=st.path("store", "git")):
            raise Stop(3, "ledger_store_rewritten", "The ledger store branch was rebuilt: the store tip recorded "
                                                    "with the baseline release is not in its history.")
        st.note("s8_checked")
    else:
        st.note("s8_null" if state == "null" else "s8_missing")
    try:
        doc = json.loads(Path(baseline["file"]).read_text(encoding="utf-8"))
        plan_id, ledger_lines = doc["plan_id"], doc["ledger"]
        ok_shape = (isinstance(plan_id, str) and HEX64_RE.fullmatch(plan_id) and isinstance(ledger_lines, list)
                    and all(isinstance(line, str) for line in ledger_lines))
    except (OSError, ValueError, KeyError, TypeError):
        ok_shape = False
    if ok_shape:
        stored = tree/".tallylock"/"plans"/plan_id/"ledger.jsonl"
        prefix = "".join(line + "\n" for line in ledger_lines).encode("utf-8")
        if not stored.is_file() or not stored.read_bytes().startswith(prefix):
            raise Stop(3, "baseline_not_in_store", SENTENCES["baseline_not_in_store"])


def most_runs(inp, candidate):
    """max-attempts when nobody set it: the runs of this one check, so that the receipt file shows that none is missing.
    A plan stays open when a later check can go on with it from the ledger store. So does one for an export that was
    made outside TallyLock, because nobody knows how many runs that eval had. And when the folder has a plan of this
    commit already, that plan is full, so this check needs another one: another limit makes it."""
    plans = Path(".tallylock")/"plans"
    begun = any((read_plan(plan/"manifest.json") or {}).get("head") in (None, candidate)
                for plan in (plans.iterdir() if plans.is_dir() else ()))
    return OPEN_PLAN if begun or uses_store(inp) or not inp["command"] else inp["repeat"]


def check_record(st):
    data = st.load()
    inp = data["inputs"]
    tallylock = data["tallylock"]
    flags = ["--max-attempts", str(inp["max_attempts"] or most_runs(inp, data["candidate"]))]
    # With anchor: true every run of the eval gets its own timestamps here. Otherwise the next step asks, once.
    flags += named_services(inp) if inp["tsa"] and inp["anchor"] else ["--no-tsa"]
    if not inp["anchor"]:
        flags.append("--no-anchor")
    if inp["command"]:
        args = ["run", *flags, "--repeat", str(inp["repeat"])]
        for config in inp["configs"]:
            args += ["--config", config]
        if inp["setup"]:
            args += ["--setup", inp["setup"]]
        if inp["dataset"]:
            args += ["--dataset", inp["dataset"]]
        if inp["import"]:
            args += ["--lock", inp["lock"], "--import", inp["import"]]
        args += ["--json", "--", *inp["command"]]
    else:
        profile, _, paths = inp["import"].partition(":")
        args = ["import", profile, paths, "--lock", inp["lock"], *flags, "--json"]
    # The eval's output reaches the log only while workflow commands are paused (7: ::stop-commands::). It gets
    # no file command channel and no runtime token, and every file command file it could reach is put back.
    snapshot = file_command_snapshot()
    child = {key: value for key, value in os.environ.items() if key not in EVAL_HIDDEN}
    sys.stdout.flush()
    process = subprocess.Popen([tallylock, *args], stdout=subprocess.PIPE, env=child)
    captured = []
    for line in process.stdout:
        captured.append(line)
        sys.stdout.buffer.write(line)
        sys.stdout.buffer.flush()
    code = process.wait()
    tampered = file_command_restore(snapshot)
    report = None
    for line in reversed(captured):
        try:
            value = json.loads(line.decode("utf-8", "replace"))
        except ValueError:
            continue
        if isinstance(value, dict) and "code" in value:
            report = value
            break
    if report is None:
        raise Stop(5, None, "TallyLock wrote no run report.")
    plan_id = report.get("plan_id")
    if report.get("format") != RUN_FORMAT or not (isinstance(plan_id, str) and HEX64_RE.fullmatch(plan_id)):
        message = str(report.get("errors"))
        if "replay_prior_unavailable" in message:
            raise Stop(5, "replay_prior_unavailable", SENTENCES["replay_prior_unavailable"])
        if "this plan has used " in message:
            raise Stop(2, None, "This commit already has as many recorded runs as max-attempts allows, so the check "
                                "stopped. Check a new commit. Or raise max-attempts: that starts a new plan, and the "
                                "runs so far stay on record.", "attempts")
        st.update(told=[str(item.get("message")) for item in report.get("errors") or [] if isinstance(item, dict)][:3])
        if inp["lock"] and not lock_is_there(Path(inp["lock"])):
            raise Stop(code if code in (2, 5) else 5, None, "There is no file at the path of input lock, or a link "
                                                            "stands there. TallyLock follows no link.", "lock")
        raise Stop(code if code in (2, 5) else 5, None, "TallyLock could not record the run. See the step log.")
    st.update(plan_id=plan_id, run_code=code, stamps=stamps_of(report), no_file=no_file(report))
    if tampered:
        raise Stop(5, None, "The eval wrote to the runner's workflow command files. The writes were undone and "
                            "the check stopped.")


# Why TallyLock could not take a results file, in the words of its run report. A receipt file says only that it was one
# of the three. TallyLock before 0.3.10 says the second by itself, and does not tell the other two apart.
NO_FILE = {"missing": re.compile(r"the export file is missing\Z"), "older": re.compile(r"the command did not write "),
           "unreadable": re.compile(r"the export file (?:is a link|cannot be read)\Z")}


def no_file(report):
    """[why, in how many runs] the results file could not be taken, when that is one reason for all of these runs, or
    None. report: what tallylock run said of its runs."""
    runs = [item for item in report.get("repeat") or [report] if item.get("reason") == "import import_unreadable"]
    found = {next((why for why, words in NO_FILE.items() if words.search(item.get("import_message") or "")), None)
             for item in runs}
    return [*found, len(runs)] if len(found) == 1 and None not in found else None


def lock_is_there(path):
    """Whether a file stands at the path of the lock. TallyLock follows no link, also not to a folder on the way."""
    return path.is_file() and not any(part.is_symlink() for part in (path, *path.parents))


def file_command_snapshot():
    """Bytes of every file in the folders of this step's file command files, before the eval runs."""
    folders = {Path(env(key)).parent for key in FILE_COMMANDS if env(key)}
    files = {}
    for folder in folders:
        for path in folder.iterdir() if folder.is_dir() else ():
            if path.is_file() and not path.is_symlink():
                files[path] = path.read_bytes()
    return folders, files


def file_command_restore(snapshot):
    """Put back any file command file the eval changed and remove any it added; True when something changed."""
    folders, files = snapshot
    changed = False
    for path, data in files.items():
        if not path.is_file() or path.read_bytes() != data:
            path.write_bytes(data)
            changed = True
    for folder in folders:
        for path in folder.iterdir() if folder.is_dir() else ():
            if path not in files:
                if path.is_dir() and not path.is_symlink():
                    shutil.rmtree(path)
                else:
                    path.unlink()
                changed = True
    return changed


def stamps_of(report):
    """What each timestamp service did for the newest run, such as ["stamped", "failed"]. Empty: nobody was asked."""
    instant = report.get("instant") if isinstance(report, dict) else None
    tokens = instant.get("tsas") if isinstance(instant, dict) else None
    return [item.get("state") for item in tokens or () if isinstance(item, dict)]


def one_stamp(stamps):
    """The gate needs one stamp, whatever the other services do."""
    return any(state in STAMPED for state in stamps)


def named_services(inp):
    """tsa-urls for TallyLock. Without them it asks its own services, and the user may have chosen others for a
    reason."""
    return [item for url in inp["tsa_urls"] for item in ("--tsa", url)]


def check_timestamp(st):
    data = st.load()
    inp, stamps = data["inputs"], data["stamps"]
    if not inp["tsa"] or one_stamp(stamps):
        return
    # refresh sends nothing to OpenTimestamps for a plan that was recorded with --no-anchor. A timestamp that is not
    # required gets one try in all, and a silent service may hold the check up for 10 seconds only. That is one request.
    # A required one gets 30 seconds a try, in which TallyLock asks such a service three times.
    waits, limit = ((0, 10, 30, 90), 30) if inp["require_timestamp"] else (() if stamps else (0,), 10)
    args = ["refresh", "--plan", data["plan_id"], *named_services(inp)]
    if version_key(inp["version"])[0] >= WAIT_KNOWN:
        args += ["--wait", str(limit)]
    for wait in waits:
        time.sleep(wait)
        _, report = tallylock_json(data["tallylock"], args)
        plans = report.get("plans") if isinstance(report, dict) else None
        stamps = stamps_of(plans[0]) if isinstance(plans, list) and plans else []
        st.update(stamps=stamps)
        if one_stamp(stamps):
            return


def out_dir():
    return temp_root()/"tallylock"/"out"


def run_url():
    """The run's page; None when the server is not https (the offline tests use a file:// server)."""
    server = env("GITHUB_SERVER_URL", "https://github.com")
    if not server.startswith("https://"):
        return None
    return (f"{server}/{env('GITHUB_REPOSITORY')}/actions/runs/{env('GITHUB_RUN_ID')}/attempts/"
            f"{env('GITHUB_RUN_ATTEMPT')}")


def check_export(st):
    data = st.load()
    inp = data["inputs"]
    out_dir().mkdir(parents=True, exist_ok=True)
    receipt = out_dir()/f"tallylock-{inp['name']}-{data['plan_id'][:8]}.tallylock.json"
    if receipt.exists():
        receipt.unlink()
    args = ["export", data["plan_id"], "--format", "receipt", "--out", receipt,
            "--label-title", f"{env('GITHUB_REPOSITORY')} {env('GITHUB_REF_NAME')} release check ({inp['name']})",
            "--label-submitted-by", f"GitHub Actions run {env('GITHUB_RUN_ID')}, attempt {env('GITHUB_RUN_ATTEMPT')}"]
    if run_url():
        args += ["--label-link", run_url()]
    code, report = tallylock_json(data["tallylock"], args)
    if code != 0 or not receipt.is_file():
        text = json.dumps(report or {})
        reason = "claim_too_long" if "claim_too_long" in text else None
        raise Stop(5, reason, SENTENCES["claim_too_long"] if reason else "TallyLock could not export the receipt "
                                                                          "file. See the step log.")
    st.update(receipt=str(receipt), receipt_sha256=sha256_file(receipt))


def check_verify(st):
    data = st.load()
    code, report = tallylock_json(data["tallylock"], ["verify", data["receipt"]])
    st.path("verify.json").write_text(json.dumps(report), encoding="utf-8")
    st.update(verify_code=code)


def store_description(inp, content):
    if inp["ledger_store"] == "none":
        return "none"
    if not uses_store(inp):
        return "not used by this check"
    if not content:
        return f"branch {inp['ledger_branch']}, content mode not decided (the store was not restored)"
    mode, why = content
    return f"branch {inp['ledger_branch']}, {mode} content ({why})"


def canonical(tallylock, raw, dest):
    """Re-serialize a gate report as canonical JSON with TallyLock's own serializer (RFC 8785)."""
    python = Path(tallylock).parent/"python"
    program = ("import sys; from tallylock import canonical; "
               "sys.stdout.buffer.write(canonical.dumps(canonical.loads(sys.stdin.buffer.read())))")
    result = run([python, "-I", "-c", program], data=raw)
    if result.returncode != 0:
        raise Stop(5, None, "Could not write the gate report as canonical JSON.")
    dest.write_bytes(result.stdout)


def check_gate(st):
    data = st.load()
    inp, baseline, anchor = data["inputs"], data["baseline"], data.get("anchor")
    store = data.get("store") or {}
    name = inp["name"]
    context = {**run_context(data["candidate"], baseline, data, inp["import"]),
               "ledger_store": store_description(inp, data.get("content"))}
    options = ["--summary-md", st.path("summary.md"), "--on-earlier-blocked", inp["on_earlier_blocked"]]
    kind = baseline["kind"]
    if inp["mode"] == "gate" and store.get("state") == "restored":
        options += ["--store", store["tree"]]
        if kind in ("file", "release"):
            earlier = [item for item in data.get("earlier", []) if item["plan_id"] != data["plan_id"]]
            st.path("earlier.json").write_text(json.dumps(earlier), encoding="utf-8")
            options += ["--earlier-plans", st.path("earlier.json")]
    result = gate_run(st, data["tallylock"], data["receipt"], inp, name, baseline,
                      anchor if kind in COMPARED else None, data["candidate"], context, options,
                      record=inp["mode"] == "record")
    code = result.returncode
    if code not in (0, 3):
        raise Stop(code if code in (2, 5) else 5, None, "TallyLock could not run the gate. See the step log.")
    time_row = ((parsed_report(result.stdout) or {}).get("candidate") or {}).get("time")
    if inp["timestamp_optional"] and inp["tsa"] and time_row != "checked":
        st.note("no_timestamp" if data["stamps"] else "nobody_asked")
    for key in uncounted(Path(data["receipt"]), inp["lock"]):
        st.note(key)
    st.update(seen=seen_in_runs(st, result.stdout))
    report_path = out_dir()/f"tallylock-{name}-gate.json"
    blocks = own_blocks(st, inp, baseline, result, data.get("changed"))
    empty, facts = inp.get("branch_push") and without_results(parsed_report(result.stdout)), parsed_report(
        result.stdout)["candidate"]
    if empty:
        st.update(empty={"empty": empty, "completed": facts.get("completed"), "runs": facts.get("runs")})
    unknown = [item for item in data.get("earlier_unknown", []) if item != data["plan_id"]]
    if unknown:
        # Finding 3: an earlier plan whose head this repository cannot resolve counts as earlier and unknown.
        st.update(unknown_plans=[item[:8] for item in unknown])
        if inp["on_earlier_blocked"] == "block":
            blocks.append("earlier_plan_unknown_head")
    own = push_state(st, data, context) if data.get("before") and not empty else None
    raw = action_verdict(result.stdout.strip(), blocks, st.path("summary.md"), st.load(), own)
    canonical(data["tallylock"], raw, report_path)
    st.update(gate_code=code, gate_report=str(report_path))
    for reason in blocks:
        st.fail(3, reason)


def seen_in_runs(st, raw):
    """What only this job knows of its runs, for the texts here and in the comment: why the results file could not be
    taken, and the names of the cases that the lock does not have. The receipt file holds neither. raw: the report of
    tallylock gate."""
    data, report, found = st.load(), parsed_report(raw) or {}, {}
    if (why := data.get("no_file")) and why[1] == runs_without_a_file(report):
        found["results_file"] = why[0]
    if count := not_in_the_lock(report):
        if names := names_not_in_the_lock(st, data, count):
            found["not_locked"] = {"count": count, "cases": names}
    return found


def runs_without_a_file(report):
    """How many runs of this version have on record that their results file could not be taken."""
    groups = (report.get("candidate") or {}).get("failures") or []
    return sum(group["runs"] for group in groups if group["reason"] == "results_file")


def not_in_the_lock(report):
    """How many cases of the results the lock does not have, or None. TallyLock counts them since 0.3.7."""
    return next(((item.get("new_lock") or {}).get("cases") for item in report.get("reasons") or []
                 if item["code"] == "cases_not_locked"), None)


def names_not_in_the_lock(st, data, count):
    """The names of these cases, as many as tallylock gate gives, or None. It reads them from a receipt file that also
    holds the results files. That one stays in this job."""
    path = st.path("with-outputs.json")
    path.unlink(missing_ok=True)
    code, _ = tallylock_json(data["tallylock"], ["export", data["plan_id"], "--format", "receipt", "--with-outputs",
                                                 "--out", path])
    if code != 0:
        return None
    _, report = tallylock_json(data["tallylock"], ["gate", path, "--record-only", "--no-require-timestamp"])
    path.unlink(missing_ok=True)
    found = [item for item in (report or {}).get("reasons") or [] if item["code"] == "cases_not_locked"]
    return (found[0].get("parts") or [])[1::2] if found and not_in_the_lock(report) == count else None


def uncounted(receipt, lock):
    """The notes for runs that no comparison can use, from the ledger of a receipt file. On the base branch nothing is
    compared, so tallylock gate does not speak of them, and the next pull request would be the first to block."""
    try:
        runs = [json.loads(line) for line in json.loads(receipt.read_text(encoding="utf-8"))["ledger"]]
        if lock:
            return ["no_results"] * any(run["outcome"] != "completed" for run in runs)
        return ["no_score"] * any(run["outcome"] == "completed" and run["score"] is None for run in runs) + [
            "bad_exit"] * any(run["exit_code"] != 0 for run in runs)
    except (OSError, ValueError, KeyError, TypeError, RecursionError):
        return []


def push_state(st, data, context):
    """What a run on the base branch says about itself: its plan compared with the baseline before its commit, and with
    another run of the same commit. This goes into its gate report and never blocks."""
    inp, (older, same) = data["inputs"], data["before"]

    broke, kept = {}, {}

    def against(before):
        """fine, worse, unknown, or None when there is nothing to compare with."""
        if not before or before["kind"] == "branch_missing":
            return None
        if before["kind"] == "unknown":
            return "unknown"
        result = gate_run(st, data["tallylock"], data["receipt"], inp, inp["name"], before, None, data["candidate"],
                          context, [])
        try:
            report = json.loads(result.stdout) if result.returncode in (0, 3) else {}
            state = own_state(report)
            broke[before["commit"]] = own_words(report) if state == "worse" else {}
            if before is older:
                kept.update(still_broken(older, report))
            return state
        except (ValueError, KeyError, TypeError, AttributeError):
            return "unknown"
    found, theirs = [against(older), against(same)], (same or {}).get("state") or "unknown"
    if "worse" in found or found[0] != "fine" and theirs == "worse":
        state = "worse"
    elif "unknown" in found:
        state = "unknown"
    elif found[0] is None and found[1]:
        # As good as another run of this commit says no more than that run could say of itself.
        state = theirs
    else:
        state = found[0] or ("unknown" if older and older.get("reason") else "first")
    # No commit stands for an "unknown" that no comparison gave: there was no older baseline to compare this run with,
    # or it could not be read.
    source = None if state == "unknown" and "unknown" not in found else older if found[0] == state else same
    commit = (source or {}).get("commit")
    if commit:
        st.update(own=[state, commit])
    if found == [None, None] and older and older["kind"] == "branch":
        st.update(new_lock=older["commit"])
    return {"state": state, "commit": commit, **(broke.get(commit, {}) if state == "worse" else {}), **kept}


def still_broken(before, report):
    """What broke on the base branch in an earlier run and passes in no run of this one either. since: [[the commit that
    it broke with, the one that this was compared with, the names of the cases], ...], the newest first, with 50 names
    in all. since_more: there can be more of them. before: the baseline before this run. Its report says what broke
    there and what it kept itself, and the comparison with it, since 0.3.8, which cases passed on neither side."""
    never, found, room = report.get("never_passed") or {}, [], KEPT
    own = [[before["commit"], before["against"], before["broke"]]] if before.get("state") == "worse" and before.get(
        "broke") and before["against"] not in (None, before["commit"]) else []
    more = never.get("left_out") or own and before.get("more") or before.get("since_more")
    for commit, earlier, names in own + before.get("since", []):
        names = [name for name in names if name in never.get("cases", [])]
        more, names = more or len(names) > room, names[:room]
        room -= len(names)
        found += [[commit, earlier, names]] * bool(names)
    return {"since": found, **({"since_more": True} if more else {})} if found else {}


# How many of the cases that broke on the base branch a comment names, how many a report holds, as many as one of
# tallylock gate, and the warnings that its test changed there.
NAMED, KEPT = 5, 50
TEST_CHANGED = ("dataset_changed", "metrics_changed", "cases_added")


def own_words(report):
    """What later comments can say of a run on the base branch that got worse: whether only the cost rose, whether its
    test changed too, and else the names of the cases that broke beyond chance, and how many more there are. Without
    names when some results were errors or were missing, because then an outage can be the cause."""
    compare = report.get("compare") or {}
    side, rate = (compare.get("error_results") or {}).get("candidate") or {}, compare.get("pass_rate") or {}
    broken, said = rate.get("broken") or {}, {}
    if [name for name, state in report["claims"].items() if state == "worse"] == ["cost"]:
        said["only_cost"] = True
    if any(item["code"] in TEST_CHANGED for item in report["reasons"]):
        said["test_changed"] = True
    elif broken.get("significant") and not (side.get("errors") or side.get("missing") or rate.get("no_result")):
        said.update(broke=broken["cases"][:KEPT], more=max(broken["count"] - KEPT, 0))
    return said


def run_context(candidate, baseline, data, spec=None):
    """The declared --context of this run and its baseline. Only the noise rule knows receipt_url and baseline_branch,
    and since 0.3.7 the paths of the lock and of the results file. spec: the input import, where it is known."""
    page, inp = run_url(), data["inputs"]
    context = {"repository": env("GITHUB_REPOSITORY") or None, "ref": env("GITHUB_REF") or None, "sha": candidate,
               "run_id": env("GITHUB_RUN_ID") or None, "run_attempt": env("GITHUB_RUN_ATTEMPT") or None,
               "run_url": page, "event": env("GITHUB_EVENT_NAME") or None, "baseline_tag": baseline.get("tag"),
               "baseline_immutable": baseline.get("immutable")}
    if inp["rule"] == "noise":
        context.update(receipt_url=page and f"{page}#artifacts", baseline_branch=baseline.get("branch"))
        if knows(data, 0, 3, 7):
            path = (spec or "").partition(":")[2]
            context.update(lock_path=inp["lock"], import_path=path if path and "," not in path else None)
    return context


def gate_run(st, tallylock, receipt, policy, name, baseline, anchor, candidate, context, options, record=False):
    """Run tallylock gate. An automatic anchor blocks only for a claim that is worse or unclear: when any other
    anchor reason blocks, it cannot be compared, and the gate runs again without it."""
    if policy["anchor_baseline"] and baseline["kind"] not in COMPARED and not record:
        st.note("anchor_skipped")

    def once(second):
        st.path("context.json").write_text(json.dumps({**context, "anchor_tag": second["tag"] if second else None}),
                                           encoding="utf-8")
        for flag in ("--summary-md", "--comment-md"):
            if flag in options:  # tallylock never writes over a file
                Path(options[options.index(flag) + 1]).unlink(missing_ok=True)
        args = ["gate", receipt, "--context", st.path("context.json"), *options,
                *gate_policy_args(st, policy, name, baseline, second, candidate, record=record)]
        result = run([tallylock, *args, "--json"])
        sys.stderr.buffer.write(result.stderr[-20000:])
        if result.returncode not in (0, 3):
            sys.stdout.buffer.write(result.stdout[-20000:])
            sys.stdout.flush()
        return result
    result = once(anchor)
    if anchor and anchor.get("auto") and result.returncode == 3:
        codes = {item["code"] for item in json.loads(result.stdout)["reasons"] if item["severity"] == "block"}
        codes = {code for code in codes if code.startswith("anchor_")}
        if codes and not codes & {"anchor_claim_worse", "anchor_claim_unclear"}:
            st.note("anchor_left_out")
            return once(None)
    return result


def own_blocks(st, inp, baseline, result, changed):
    """The reasons that the action adds to those of tallylock gate. An eval that never ran is red whatever the options
    say, and before 0.3.7 the gate let max-failed-runs pass one. On the base branch every run is red that no pull
    request can be compared with, and there the gate alone does not block."""
    empty = result.returncode == 0 and without_results(parsed_report(result.stdout))
    never = [empty] * bool(empty == "no_results" or empty and inp.get("branch_push"))
    return never + missing_baseline_blocks(st, inp, baseline) + old_lock_blocks(result.stdout, baseline, changed)


def missing_baseline_blocks(st, policy, baseline):
    """A-2: the base branch records baselines, but there is none to use. The gate sees no baseline and calls that a
    first adoption, so the action blocks it itself."""
    if baseline["kind"] != "branch_missing":
        return []
    if not baseline["reason"]:
        st.note("branch_first")
        return []
    if policy["on_no_baseline"] == "pass" and baseline["reason"] != "baseline_gone":
        st.note("branch_not_found")
        return []
    return [baseline["reason"]]


def old_lock_blocks(raw, baseline, changed):
    """on-lock-change is for a pull request's own change of the lock. When it changes neither the lock file nor the
    workflow file, the base branch usually has a new lock whose run is not there yet, and the option does not count. A
    lock that the workflow makes from a changed file is not seen here. A pull request that sets the option for it
    changes the workflow file, so it counts then."""
    if baseline["kind"] != "branch" or {"the lock", "the workflow file"} & set(changed or ()):
        return []
    report = parsed_report(raw) or {}
    return ["baseline_old_lock"] * any(item["code"] == "lock_changed" for item in report.get("reasons", []))


# Where a name stands that somebody else chose: a fence, or a code span in one line. A character behind a backslash
# opens neither. HELD is the place of one while the words around it are changed.
CODE = re.compile(r"^(`{3,})[^`\n]*\n.*?^\1[ \t]*$|\\[!-/:-@\[-`{-~]|(?<!`)(`+)(?!`)[^\n]*?(?<!`)\2(?!`)",
                  re.M | re.S)
HELD = "\0([0-9]+)\0"


def reworded(text, change):
    """tallylock gate's text after change(words, held). A case, a file or a branch can have a name that holds any
    sentence of the gate, and something behind it that must never leave its code span. So each code span and each fence
    is taken out first, held has what they are, and change sees the gate's own words only. A text in which that cannot
    be told stays as it is."""
    held = []

    def take(match):
        if match.group().startswith("\\"):
            return match.group()
        held.append(match.group())
        return f"\0{len(held) - 1}\0"
    if "\0" in text or "`" in CODE.sub("", text):
        return text
    return re.sub(HELD, lambda match: held[int(match.group(1))], change(CODE.sub(take, text), held))


# tallylock gate's line about another lock, or a lock on one side only. After its first sentence it says how a pull
# request can change the lock.
LOCK_LINE = re.compile(rf"^(- (?:Blocked|Fails the check|Warning): (?:{HELD}\. )?The (?:lock changed since the "
                       r"baseline [^\n]*?|candidate has a lock and the baseline has none|baseline has a lock and the "
                       r"candidate has none), so nothing was compared\.)(?: [^\n]*)?$", re.M)


# What its comment says since 0.3.7 to accept that lock, below the names of the cases.
LOCK_ADVICE = re.compile(r"^(?:The option on-lock-change [^\n]*?\. )?If the change of the lock is meant, [^\n]*:\n\n"
                         + HELD + r"\n\nThe line can stay in the file: [^\n]*\n\n?", re.M)


def without_advice(text, blocks):
    """baseline_old_lock is for a pull request that does not change the lock, and it says something else to do."""
    return text if "baseline_old_lock" not in blocks else reworded(text, lambda words, held: LOCK_ADVICE.sub(
        "", LOCK_LINE.sub(lambda match: match.group(1) if about_lock(match, held) else match.group(), words)))


def about_lock(match, held):
    """Whether such a line is about the baseline. Before 0.3.7 it has a code, and the one for the anchor is another."""
    return match.group(2) is None or held[int(match.group(2))] == "`lock_changed`"


def lock_fails(text):
    """The gate's text whose line about another lock says that this fails the check, or None when it has no such line.
    With on-lock-change: accept the gate only warns there, but beside baseline_old_lock that option does not count."""
    found = []

    def change(words, held):
        def fails(match):
            if not about_lock(match, held):
                return match.group()
            found.append(match)
            return match.group().replace("- Warning: ", "- Fails the check: ", 1)
        return LOCK_LINE.sub(fails, words)
    text = reworded(text, change)
    return text if found else None


# tallylock gate's warning that the two sides recorded different test set files. It cannot know who changed the file.
DATASET_LINE = re.compile(r"(?:- )?Warning: The dataset file that the runs recorded is not the same on both sides\. ")


def said_once(text, changed):
    """The gate's comment without that warning, when this pull request changes the file: the first line says so."""
    def change(words, _):
        kept = "".join(line for line in words.splitlines(True) if not DATASET_LINE.match(line))
        return kept.replace("\n\n\n", "\n\n")
    return reworded(text, change) if "the test set" in changed else text


# The step after an eval that gave no results, since 0.3.7, and the words in it that get a link.
OPEN_LOG = re.compile(r"^Next: open the log of this check\. [^\n]*$", re.M)
LOG = re.compile(r"\b[Tt]he log of this check\b")


def with_log(text, data, page=""):
    """The gate's text with a link to the log of the check. A run that GitHub gives no secrets, or only some, is told so
    in place of that step: that depends on who started it."""
    why = ""
    if (data.get("pull") or {}).get("fork"):
        why = ("This pull request comes from a fork, and GitHub gives such a run no secrets unless the repository "
               "allows it.")
    elif env("GITHUB_EVENT_NAME") == "pull_request" and env("GITHUB_ACTOR") == "dependabot[bot]":
        why = "Dependabot started this run, and GitHub gives such a run only the secrets that are set for Dependabot."

    def change(words, _):
        if why:
            words = OPEN_LOG.sub(f"Next: open the log of this check. {why} If your eval needs a key, that can be the "
                                 f"reason: see [Forks]({FORKS_PAGE}).", words)
        return LOG.sub(lambda match: linked(match.group(), page), words)
    return reworded(text, change)


# What tallylock gate says of runs of this version that left no results file, and of cases that the lock does not have.
# It knows neither which of the three it was nor, from a receipt file without the results, the names of the cases.
FILE_WORDS = {"missing": "was missing", "older": "was older than the run, so the run did not write it",
              "unreadable": "could not be read"}
OUR_RUNS = r"In (?:both|[0-9]+ of [0-9]+|the one) (?:candidate )?runs?(?: now)?, "
ONE_OF_THREE = re.compile(rf"(?:^|(?<=\. ))((?:{OUR_RUNS}t|T)he results file|{OUR_RUNS}one of the [^\n.]*?|"
                          rf"One of the [^\n.]*?)((?: {HELD})?) was missing, was older than the run, or could not be "
                          r"read(?=[,.])", re.M)
NO_NAMES = re.compile(rf"^(- Warning: (?:{HELD}\. )?([0-9]+) cases? in the (?:candidate\\?'s )?results (?:is|are) not "
                      r"in the lock, so (?:it was|they were) not compared)\.(?: The log of (?:this check|the check "
                      r"that ran (?:it|them)) (?:says which|names up to (?:five|ten) of them)\.)?", re.M)


def with_seen(text, data):
    """The gate's text with what the check knows of its runs: see seen_in_runs."""
    seen = data.get("seen") or {}
    why, names = seen.get("results_file"), seen.get("not_locked") or {"count": 0, "cases": []}
    more = names["count"] - len(names["cases"])

    def named_cases(match):
        if int(match.group(3)) != names["count"]:
            return match.group()
        return f"{match.group(1)}: {series([*map(safe_code, names['cases']), *[f'{more} more'] * (more > 0)])}."

    def change(words, _):
        if why:
            words = ONE_OF_THREE.sub(lambda match: f"{match.group(1)}{match.group(2)} {FILE_WORDS[why]}", words)
        return NO_NAMES.sub(named_cases, words) if names["cases"] else words
    return reworded(text, change)


# What the gate says when it was given no baseline, as a warning and, since 0.3.7, as the way to the first one. The gate
# does not know that the branch has runs, or had some.
NO_RECEIPT = re.compile(r"^(?:(?:- )?Warning: (?:" + HELD + r"\. )?There is no receipt recorded by this repository's "
                        r"own run on [^\n]* for this gate, so nothing was compared\.|When this workflow runs on "
                        + HELD + r", that run records the baseline for the pull requests after it\.)\n", re.M)


def with_reason(text, data):
    """The gate's text without that, when the action knows why there is no baseline and says it."""
    baseline = data.get("baseline") or {}
    return text if baseline.get("kind") != "branch_missing" or not baseline.get("reason") else reworded(
        text, lambda words, _: re.sub(r"\n{3,}", "\n\n", NO_RECEIPT.sub("", words)))


def series(items):
    """a, b and c"""
    return items[0] if len(items) == 1 else f"{', '.join(items[:-1])} and {items[-1]}"


def repository_page():
    """This repository on GitHub, or nothing where run_url() knows no page either."""
    return f"{env('GITHUB_SERVER_URL', 'https://github.com')}/{env('GITHUB_REPOSITORY')}" if run_url() else ""


def change_link(path, pull, words=None):
    """A file that a pull request changes, as a link to its place among the changes. GitHub names that place with the
    SHA-256 of the path as it is after the change."""
    words = words or safe_code(path)
    if not pull or not pull.get("number") or not repository_page() or "\ufffd" in path:
        return words
    place = hashlib.sha256(path.encode("utf-8")).hexdigest()
    return f"[{words}]({repository_page()}/pull/{pull['number']}/files#diff-{place})"


def listed(names, pull=None, most=3):
    """Names that somebody else chose, as code spans, and how many more there are. pull: that which changes them."""
    more = len(names) - most
    return series([change_link(name, pull) for name in names[:most]] + [f"{more} more"] * (more > 0))


def first_looks(data, where=""):
    """(what a pull request changes of the check itself, what can make the test easier): lines for a place under the
    answer. A red answer says the second part later. where: "below " when the numbers come after these lines."""
    pull, first, second = data.get("pull"), [], []
    if data.get("changed"):
        paths, hub = {words: path for path, words in own_parts(data["inputs"]).items()}, data.get("hub") or []
        parts = [change_link(paths[words], pull, words) if words in paths else words for words in data["changed"]
                 if words != IN_HUB]
        parts += [change_link(path, pull) for path in hub[:3]] + [
            f"{counted(len(hub) - 3, 'more file')} under .github/"] * (len(hub) > 3)
        first.append(f"This pull request changes {series(parts)}. Look at that change first: it decides what this "
                     "check can say.")
    here, other = ([path for path, own in data.get("test") or () if own is wanted] for wanted in (True, False))
    if here:
        kind, look = ("a part", "that change") if len(here) == 1 else ("parts", "those changes")
        second.append(f"This pull request changes {listed(here, pull)}, which can be {kind} of the test. If the test "
                      f"got easier there, the numbers {where}cannot show it. Look at {look} before you merge.")
    if other:
        second.append(f"{listed(other)} changed after the baseline, outside this pull request. So the two sides may "
                      "not have had the same test.")
    if data.get("lost"):
        second.append(f"No file matches {listed(data['lost'])} of the input check-files, so a change there would not "
                      "show.")
    return first, second


def other_hub(data):
    """The changed files under .github/ that this check does not use, as at most two sentences."""
    said, paths = [], data.get("other_hub") or []
    for flows in (True, False):
        names = [path for path in paths if path.startswith(".github/workflows/") is flows]
        look = "that change" if len(names) == 1 else "those changes"
        if names:
            why = f" A workflow can write comments and delete artifacts, so look at {look} too." if flows else ""
            said.append(f"This pull request also changes {listed(names, data.get('pull'))}, which this check's "
                        f"workflow file does not name.{why}")
    return said


def named_changes(data):
    """The other changed files that the command names, such as a prompt."""
    said = []
    for wanted, text in ((True, "This pull request changes {}, which the check's command names"),
                         (False, "{} changed after the baseline, outside this pull request")):
        names = [path for path, own in data.get("named") or () if own is wanted]
        if names:
            look = "that change" if len(names) == 1 else "those changes"
            said.append(f"{text.format(listed(names, data.get('pull') if wanted else None))}: look at {look}.")
    return " ".join(said)


# The gate writes this without knowing the pull request. GitHub turns the number of a commit into a link to that one
# commit, which is not what changed since then.
SINCE = re.compile(r"^(Next: look for the cause in )(what changed since commit) (?:([0-9a-f]{8})|" + HELD
                   + r")(?=, or in )", re.M)
ON_BRANCH = re.compile(r"^(Look for the cause in )(what changed on " + HELD + r" since commit) " + HELD
                       + r"(?=, or in )", re.M)


def with_comparison(text, data):
    """The gate's text with links to what changed: between the baseline and the newest commit of the pull request, and,
    when the base branch was worse than the last release already, between that release and the baseline."""
    baseline, anchor = data.get("baseline") or {}, data.get("anchor") or {}
    known = {item["commit"][:8]: item["commit"] for item in (baseline, anchor) if item.get("commit")}

    def linked(match, held):
        start, words, short, place = match.groups()
        short = short or held[int(place)].strip("`")
        page = f"{repository_page()}/compare/{known.get(short)}...{data['pull']['head']}"
        return f"{start}[{words} {short}]({page})" if short in known and repository_page() else match.group()

    def between(match, held):
        start, words, branch, short = match.groups()
        ours = (safe_code(baseline.get("branch") or ""), f"`{(anchor.get('commit') or '')[:8]}`")
        page = f"{repository_page()}/compare/{anchor.get('commit')}...{baseline.get('commit')}"
        return f"{start}[{words} {ours[1].strip('`')}]({page})" if repository_page() and ours == (
            held[int(branch)], held[int(short)]) else match.group()
    return reworded(text, lambda words, held: ON_BRANCH.sub(lambda match: between(match, held), SINCE.sub(
        lambda match: linked(match, held), words)))


# What the gate says at the end of its words about an old baseline.
RECORD_AGAIN = "To leave that out, record the baseline again now."


def with_renewal(text, data):
    """The gate's text, with the way to a newer baseline that a branch has. "Run workflow" is none: at one commit an
    automatic run comes first, and of two of those one that did not get worse (standing). So neither is a scheduled run
    of the same commit, when what changed made the results worse. After a push the pull request needs a new test merge.
    """
    baseline = data.get("baseline") or {}
    if baseline.get("kind") != "branch":
        return text
    way = f"The next push to {safe_code(baseline['branch'])} that runs this check records a newer baseline."
    if env("GITHUB_EVENT_NAME") == "pull_request":
        way += " Update this pull request after it."
    return reworded(text, lambda words, _: words.replace(RECORD_AGAIN, way))


# The gate's answers when the runs of one side gave too few results, or when there is no other side yet.
NO_NUMBERS = re.compile(r"no results|no run|no case passed|every case ended|most results|half of the results|"
                        "only [0-9]|nothing to compare")


def compared(word):
    """Whether the gate's answer comes from numbers. Without any, an easier test has none to hide behind."""
    return not (NO_NUMBERS.match(word) or re.match("(?:recorded, )?not compared|no answer", word))


def without_own_results(word):
    """Whether the gate's answer is that the runs of this pull request itself gave too few results."""
    return bool(NO_NUMBERS.match(word)) and not re.search(r"nothing to compare| before\b| in the baseline\b", word)


# How many limits of an answer the first line names. The others are sentences below it.
IN_LINE = 2


def headline(line, word, data, good):
    """(the first line with what its answer cannot know, more of that as sentences): what this pull request does to the
    check or to the test, and what the baseline is worth. Fixed words and the name of the base branch. word: the gate's
    answer. good: the check passed. In a bad answer a changed test waits for a line further down. A line says "but"
    once: before what limits a good answer, or before the cases that broke. An answer without numbers stands alone."""
    if NO_NUMBERS.match(word):
        return line, ""
    test, said = compared(word) and data.get("test") or [], []
    if data.get("changed"):
        said.append("this pull request changes the check itself")
    elif good and any(own for _, own in test):
        said.append("this pull request may change the test itself")
    ours, limits = bool(said), limits_of(data, word) if compared(word) else []
    said += limits
    if good and test and not ours:
        said.append(f"the test itself may have changed since {'then' if limits else 'the baseline'}")
    link = "but" if good and ", but " not in line else "and"
    line += "".join(f", {'and' if number else link} {words}" for number, words in enumerate(said[:IN_LINE]))
    return line, " ".join(f"{words[0].upper()}{words[1:]}." for words in said[IN_LINE:])


def limits_of(data, word):
    """What an answer against a branch baseline cannot know, in fixed words. Worse than something that had got worse
    itself is worse."""
    baseline, who = data.get("baseline") or {}, "this comment compares" if data.get("other") else "it was compared"
    if baseline.get("kind") != "branch":
        return []
    name, state = safe_code(baseline["branch"]), "fine" if word == "worse" else "worse" if baseline.get(
        "since") else baseline.get("state")
    more = " and ".join(["that was started by hand"] * by_hand(baseline) + ["whose own comparison gave no clear answer"]
                        * (state == "unknown" and bool(baseline.get("against"))))
    run = f"{'an older' if baseline.get('behind') else 'a'} run of {name}" + f" {more}" * bool(more)
    return [f"{name} itself got worse earlier"] * (state == "worse") + [f"{who} with {run}"] * bool(
        more or baseline.get("behind"))


def got_worse(baseline):
    """Since when the base branch is worse than before, and which cases broke there, or nothing when no other commit is
    known. The run that made the baseline says so itself (own_words), and what broke earlier and still does not pass
    (still_broken). That stands behind newer news only when all of it has few names together."""
    names = len(baseline.get("broke") or []) if baseline.get("state") == "worse" else 0
    said, name = [worse_now(baseline)] if worse_now(baseline) else [], safe_code(baseline.get("branch") or "")
    for commit, before, cases, direct in baseline.get("since") or []:
        names, more = names + len(cases), bool(baseline.get("since_more"))
        if not said or names <= NAMED:
            does = "does" if len(cases) == 1 and not more else "do"
            said.append(f"{name} got worse {since_when(commit, before, direct)}: {few_of(cases, 0, more)} broke there "
                        f"and still {does} not pass on {name}.")
    return " ".join(said)


def few_of(cases, more, least=False):
    """The names of a few of these cases, and how many more there are. least: there can be more than that."""
    more += max(len(cases) - NAMED, 0)
    rest = "at least " * least + counted(more, "more case") if more else "maybe more cases" * least
    return series([*map(safe_code, cases[:NAMED]), *filter(None, [rest])])


def since_when(commit, before, direct):
    """The commit that the base branch changed with, or the two that it changed between, with a link."""
    page = repository_page()
    return f"with {linked(commit[:8], page and f'{page}/commit/{commit}')}" if direct else (
        f"between {linked(f'{before[:8]} and {commit[:8]}', page and f'{page}/compare/{before}...{commit}')}")


def worse_now(baseline):
    """What the run that made the baseline says of itself when it got worse."""
    now, before, names = baseline.get("commit"), baseline.get("against"), baseline.get("broke") or []
    if baseline.get("state") != "worse" or before in (None, now):
        return ""
    name, where = safe_code(baseline["branch"]), since_when(now, before, baseline.get("direct"))
    said = f"The cost per finished task on {name} rose {where}" if baseline.get("only_cost") else (
        f"{name} got worse {where}")
    if baseline.get("test_changed"):
        return f"{said}, and its test changed there too."
    return said + (f": {few_of(names, baseline.get('more', 0))} broke there" if names else "") + "."


def run_words(item):
    """The run of a branch baseline, and its attempt when it is not the first."""
    return (f"attempt {item['attempt']} of " if item["attempt"] > 1 else "") + f"run {item['run']}"


def linked(words, page):
    return f"[{words}]({page})" if page else words


def few_words(item):
    """What the runs of a receipt file gave when no comparison can use them."""
    return {"no_results": "No run gave results",
            "mostly_errors": "Half or more of the results were errors or missing"}.get(
        item["empty"], f"Only {item['completed']} of {counted(item['runs'], 'run')} gave results")


def run_page(item):
    """The page of a run of the base branch, or nothing where run_url() knows none either."""
    return repository_page() and f"{repository_page()}/actions/runs/{item['run']}"


def stands_alone(baseline):
    """Whether a branch baseline had no older one to be compared with, so that nobody knows what it is worth."""
    return baseline.get("state") == "unknown" and not baseline.get("against")


def baseline_run(baseline):
    """The run that made a branch baseline, and one of a newer commit that has no receipt file. Nobody can see from
    here why it has none."""
    started = "hand" if by_hand(baseline) else {"push": "a push", "schedule": "the schedule"}[baseline["event"]]
    old = f", {counted(baseline['behind'], 'commit')} older than the base" if baseline.get("behind") else ""
    said, bare = f"The baseline is from {run_words(baseline)}, started by {started}{old}.", baseline.get("without_file")
    if stands_alone(baseline):
        said += " There was no older one to compare it with."
    if bare:
        page = linked(f"The run of {safe_code(baseline['branch'])} at {bare['commit'][:8]}", run_page(bare))
        said += f" {page}, a newer commit, has finished, but GitHub holds no receipt file of it."
    return said


def passed_over(baseline):
    """Why newer runs of the base branch are not the baseline, as sentences for a summary or a comment: one that gave no
    usable results, and one by hand."""
    item, empty, said = baseline.get("passed_over"), baseline.get("without_results"), []
    if empty:
        where = linked((f"attempt {empty['attempt']} of " if empty["attempt"] > 1 else "") + "the check of "
                       f"{safe_code(baseline['branch'])} at {empty['commit'][:8]}", run_page(empty))
        if baseline["kind"] == "branch":
            away = counted(baseline["behind"] - empty["behind"], "commit")
            end = f"so the baseline is an older one, from {away} before it."
        elif baseline.get("reason") == "baseline_expired":
            end = "and the baseline that would count in its place has expired."
        else:
            end = "and GitHub holds no older baseline that can be used."
        said.append(f"{few_words(empty)} in {where}, {end}")
    if item:
        said.append(f"A newer baseline was passed over: {run_words(item)}, at {item['commit'][:8]}. It was started by "
                    f"hand and {'had itself' if item['state'] == 'worse' else 'may itself have'} got worse. So this "
                    "check used the nearest older one that a push or the schedule recorded. The next push or scheduled "
                    "run on the base branch gives a new baseline. A manual run or another re-run does not help while "
                    "the base branch is worse than that older one. If this check stops every merge until then, wait "
                    "for the scheduled run, push to the base branch directly, or take this check off the required ones "
                    "for one merge.")
    return said


def empty_releases(data):
    """The releases that nothing can be compared with, as a list of at most one sentence."""
    tags = data.get("empty_releases") or []
    what, have = ("releases", "their receipt files have") if len(tags) > 1 else ("release", "its receipt file has")
    return [f"Nothing was compared with {what} {listed(tags)}: {have} no usable results."] if tags else []


# A reason that the gate only warns of, in its summary.
WARNED = re.compile(r"^- Warning: " + HELD + r"\. ([^\n]*)\n", re.M)


def action_verdict(raw, blocks, summary, data, own=None):
    """Write the action's own verdict into the gate report before anything uploads or stores it.

    B-1a and G-18 read only the verdict of a stored report, and attach reads the uploaded one, so a block the
    action adds after tallylock gate (earlier_plan_unknown_head) must change the verdict itself: the report then
    says blocked, lists the reason with severity block, and keeps tallylock's own verdict under action. own is what a
    run on the base branch says about itself (push_state)."""
    try:
        report = json.loads(raw)
    except ValueError:
        raise Stop(5, None, "Could not read the gate report.") from None
    if not isinstance(report, dict) or report.get("format") not in GATE_FORMATS:
        raise Stop(5, None, "Could not read the gate report.")
    gate, baseline = report.get("verdict"), data["baseline"]
    report["action"] = {"verdict": "blocked" if blocks else gate, "gate_verdict": gate, "reasons": blocks}
    if baseline["kind"] in ("branch", "branch_missing"):
        report["action"]["branch_baseline"] = {key: baseline.get(key) for key in (
            "commit", "base", "behind", "run", "attempt", "event", "state")}
        report["action"]["branch_baseline"].update({
            key: baseline[key] for key in ("passed_over", "without_results", "without_file") if baseline.get(key)})
    if own:
        report["action"]["branch_state"] = own
    if data.get("changed"):
        report["action"]["changes_check"] = data["changed"]
        report["action"].update({"changes_check_files": data["hub"]} if data.get("hub") else {})
    if test := [path for path, here in data.get("test") or () if here]:
        report["action"]["may_change_test"] = test
    if data.get("seen"):
        report["action"]["runs"] = data["seen"]
    trust = report.get("trust") if isinstance(report.get("trust"), list) else []
    reasons = report.get("reasons") or []
    text = summary.read_text(encoding="utf-8") if summary.is_file() else ""
    def limited(match):
        line, more = headline("".join(match.groups()), match.group(2), data, "passed" in match.group(1))
        return f"{line}." + f"\n\n{more}" * bool(more)
    text = HEADING.sub(limited, text, count=1)
    text = without_advice(text, blocks)
    if blocks:
        report["verdict"], report["code"] = "blocked", 3
        # What the gate only warns of has its line and its reason already.
        warned = [item["code"] for item in reasons if item["code"] in blocks]
        report["reasons"] = [{**item, "severity": "block"} if item["code"] in warned else item for item in reasons]
        report["reasons"] += [{"code": code, "severity": "block", "claim": None, "detail": SENTENCES[code]}
                              for code in blocks if code not in warned]
        raised = {}

        def cut(match, held):
            code = held[int(match.group(1))].strip("`")
            if code not in warned:
                return match.group()
            raised.setdefault(code, []).append(re.sub(HELD, lambda item: held[int(item.group(1))], match.group(2)))
            return ""
        text = reworded(text, lambda words, held: re.sub(r"\n{3,}", "\n\n", WARNED.sub(
            lambda match: cut(match, held), words)))
        lines = "".join(f"- Blocked: `{code}`. {said}\n" for code in blocks for said in raised.get(code) or [
            SENTENCES[code]])
        if gate != "blocked":
            text = PASS_HEADING.sub(lambda _: f"{BLOCKED_HEADING}\n\n{lines}".rstrip(), text, count=1)
        elif text:
            first, _, rest = text.partition("\n")
            text = f"{first}\n\n{lines.rstrip()}\n{rest}"
        if gate != "blocked" and trust:
            first = trust[0]
            trust[0] = f"{first} {BLOCKED_TRUST}"
            text = reworded(text, lambda words, _: words.replace(first, trust[0], 1))
    if text:
        summary.write_text(text, encoding="utf-8")
    return json.dumps(report).encode("utf-8")


def gate_policy_args(st, policy, name, baseline, anchor, candidate, record=False):
    """The tallylock gate options of a policy and a resolved baseline, shared by the check and attach."""
    args = ["--name", name, "--candidate-commit", candidate, "--on-lock-change", policy["on_lock_change"],
            "--on-tolerance-widen", policy["on_tolerance_widen"], "--max-failed-runs", str(policy["max_failed_runs"]),
            "--on-no-baseline", policy["on_no_baseline"]]
    if policy["on_identical"]:
        args += ["--on-identical", policy["on_identical"]]
    if policy["allow_unknown"]:
        args += ["--allow-unknown", ",".join(policy["allow_unknown"])]
    if not policy["require_timestamp"]:
        args.append("--no-require-timestamp")
    if policy["allow_dirty"]:
        args.append("--allow-dirty")
    args += ["--rule", policy["rule"]]
    if policy["rule"] == "noise":
        args += ["--on-unclear", policy["on_unclear"], "--min-detectable", policy["min_detectable"]]
    if policy["score_direction"]:
        args += ["--score-direction", policy["score_direction"], "--score-tolerance", policy["score_tolerance"],
                 "--on-command-change", policy["on_command_change"],
                 "--on-dataset-unknown", policy["on_dataset_unknown"]]
    kind = baseline["kind"]
    if record:
        return args + ["--record-only"]
    if kind == "not_requested":
        args += ["--no-baseline", "not_requested"]
    elif kind == "releases":
        args += ["--releases", st.path("releases.json")]
    elif kind == "file":
        args += ["--baseline", baseline["file"]]
        if baseline["ancestor"]:
            args.append("--baseline-ancestor")
    elif kind == "branch":
        args += ["--baseline", baseline["file"], "--baseline-commit", baseline["commit"], "--baseline-ancestor"]
    elif kind == "branch_missing":
        st.path("releases.json").write_text("[]", encoding="utf-8")
        args += ["--releases", st.path("releases.json")]
    elif kind == "release":
        args += ["--baseline", baseline["file"], "--baseline-commit", baseline["commit"]]
        if baseline["require_immutable"]:
            args.append("--require-immutable-baseline")
    if anchor and kind in COMPARED:
        args += ["--anchor", anchor["file"], "--anchor-commit", anchor["commit"]]
        if anchor["ancestor"]:
            args.append("--anchor-ancestor")
    return args


def load_report(data):
    path = data.get("gate_report")
    if not path or not Path(path).is_file():
        return None
    try:
        value = json.loads(Path(path).read_text(encoding="utf-8"))
    except ValueError:
        return None
    return value if isinstance(value, dict) and value.get("format") in GATE_FORMATS else None


def sentence(code):
    said = SENTENCES.get(code.removeprefix("anchor_"))
    if said and code.startswith("anchor_"):
        return "This check also compares with an older release. " + said.replace("the baseline", "the older release")
    return SENTENCES.get(code, f"This check stopped for the reason {code}.")


def block_codes(data, report):
    codes = []
    if report is not None:
        codes += [item.get("code") for item in report.get("reasons", [])
                  if isinstance(item, dict) and item.get("severity") == "block"]
    codes += data.get("reasons", [])
    out = []
    for code in codes:
        if isinstance(code, str) and CODE_RE.fullmatch(code) and code not in out:
            out.append(code)
    return out


def check_annotate(st):
    data = st.load()
    for code in block_codes(data, load_report(data)):
        annotate("error", sentence(code))
    for key in (*UNCOUNTED, "check_files_once"):
        if key in data.get("notes", []):
            annotate("warning", NOTES[key].replace("`", ""))


def verdict_of(data, report):
    if data.get("code") == 3:
        return "blocked"
    if report is not None and report.get("verdict") in ("pass", "blocked", "recorded"):
        return report["verdict"]
    return "error"


def outcome(st, data, report):
    """The first line of the job summary, without its mark."""
    summary = st.path("summary.md")
    if report is not None and summary.is_file():
        return first_line(summary.read_text(encoding="utf-8")).removeprefix("## ")
    return f"TallyLock release check: {'blocked' if verdict_of(data, report) == 'blocked' else 'could not complete'}."


def stopped_with(data):
    return f"The check stopped with exit code {int(data.get('code', 5))}. {data.get('said') or 'See the step log.'}"


def check_summary(st):
    data = st.load()
    report = load_report(data)
    summary = st.path("summary.md")
    if report is not None and summary.is_file():
        text = with_seen(summary.read_text(encoding="utf-8"), data)
        text = with_log(with_reason(with_renewal(text, data), data), data)
    else:
        text = (f"## {outcome(st, data, report)}\n\n"
                "This check did not complete, so it does not say whether anything got worse.\n\n")
        for code in block_codes(data, report) or ["none"]:
            if code != "none":
                text += f"- Blocked: `{code}`. {sentence(code)}\n"
        if not block_codes(data, report):
            text += f"- {stopped_with(data)}\n"
        text += "\n"
    heading = re.match(r"## TallyLock release check: (?:passed|blocked), ([^\n]*)\.\n", text)
    if not heading or not compared(heading.group(1)):
        data = {**data, "test": [], "named": []}
    notes = [NOTES[key] for key in data.get("notes", []) if key in NOTES and not (
        key == "branch_push" and data.get("empty") or key in UNCOUNTED and knows(data, 0, 3, 7))]
    if data.get("empty"):
        notes.append(f"{few_words(data['empty'])}, so this commit is no baseline for pull requests. The nearest older "
                     "commit of this branch with usable results takes its place, when there is one. When the cause is "
                     "gone, choose \"Re-run all jobs\", or push the repair.")
    if data.get("unknown_plans"):
        effect = "blocks" if data.get("code") == 3 else "is a warning"
        notes.append("Earlier plans whose head commit this repository cannot resolve, counted as earlier plans of "
                     f"unknown ancestry ({effect}): plan " + ", plan ".join(data["unknown_plans"]) + ".")
    if data.get("own"):
        words = {"fine": "not clearly worse", "worse": "worse", "unknown": "no clear answer",
                 "first": "not clearly worse, and nothing was recorded before that"}
        notes.append(f"Compared with this branch's baseline before it, at commit {data['own'][1][:8]}: "
                     f"{words[data['own'][0]]}. Pull requests that use this run as their baseline will say so.")
    if data.get("new_lock"):
        notes.append(f"The lock changed since this branch's baseline before it, at commit {data['new_lock'][:8]}, so "
                     "this run was not compared with that one. It is the first baseline since that change.")
    notes += empty_releases(data)
    baseline = data.get("baseline") or {}
    if baseline.get("kind") == "branch" and (
            baseline.get("attempt", 1) > 1 or stands_alone(baseline) or baseline.get("behind")):
        notes.append(baseline_run(baseline))
    newer, word = passed_over(baseline), heading.group(1) if heading else ""
    also = also_without(data, word) if report is not None and without_own_results(word) else ""
    newer += [also or later_words({**data, "place": "summary"})] * bool(also or data.get("later"))
    text = reworded(text, lambda words, _: REPAIR.sub("", words)) if also else text
    if newer and verdict_of(data, report) == "blocked":
        first, rest = text.split("\n", 1)
        text = "\n\n".join([first, *newer]) + f"\n{rest}"
    else:
        notes += newer
    notes += [line for part in first_looks(data) for line in part] + [named_changes(data)] * bool(data.get("named"))
    notes += other_hub(data)
    if env("GITHUB_EVENT_NAME") in MERGES and "pr_not_stored" not in data.get("notes", []):
        if report is None:
            notes.append(NOTES["pr_not_stored"])
    if notes:
        text = text.rstrip("\n") + "\n\n" + "\n".join(f"- {item}" for item in notes) + "\n"
    append_summary(for_fork(text, data))


def check_paths(st):
    data = st.load()
    report = load_report(data)
    if report is not None and data.get("code") == 3 and report.get("verdict") == "pass":
        raise Stop(5, None, "The check blocked but its gate report says pass, so nothing was uploaded.")
    inp = data.get("inputs") or {}
    name = inp.get("name") or st.name or "release"
    files = [path for path in (data.get("receipt"), data.get("gate_report")) if path and Path(path).is_file()]
    values = {"artifact": f"tallylock-{name}", "receipt": "true" if data.get("receipt") in files else "false",
              "files": "\n".join(files), "ledger": "false", "ledger-artifact": f"tallylock-{name}-ledger",
              "ledger-dir": "", "stopped": "false", "stopped-artifact": f"tallylock-{name}-stopped",
              "stopped-file": str(st.path(WHY_FILE))}
    if data.get("why") in STOPPED and "plan_id" not in data and env("GITHUB_EVENT_NAME") == "pull_request":
        # The check stopped before it ran the eval. The comment says why, and all that it takes from here is this word.
        st.path(WHY_FILE).write_text(data["why"], encoding="utf-8")
        values["stopped"] = "true"
    plan_id = data.get("plan_id")
    plan_dir = Path(".tallylock")/"plans"/plan_id if plan_id else None
    if plan_dir is not None and uses_store(inp) and plan_dir.is_dir():
        staging = temp_root()/"tallylock"/f"ledger-upload-{name}"
        shutil.rmtree(staging, ignore_errors=True)
        # Hidden files and folders (an attempt's .prove/) and run.lock are local state and never stored.
        skip = lambda _, names: [item for item in names if item.startswith(".") or item == "run.lock"]  # noqa: E731
        mode = (data.get("content") or ["full"])[0]
        if mode == "redacted":
            # The artifact is downloadable by anyone who can read a public repository, so it carries no more than
            # the redacted store: merge the plan with --redact into an empty folder and upload only that.
            work = temp_root()/"tallylock"/f"ledger-redact-{name}"
            shutil.rmtree(work, ignore_errors=True)
            shutil.copytree(plan_dir, work/"from"/".tallylock"/"plans"/plan_id, symlinks=True, ignore=skip)
            (work/"into").mkdir()
            code, _ = tallylock_json(data["tallylock"], ["merge-ledger", "--from", work/"from", "--into",
                                                         work/"into", "--redact"])
            redacted = work/"into"/".tallylock"/"plans"/plan_id
            if code != 0 or not redacted.is_dir():
                set_outputs(values)
                raise Stop(5, None, "Could not redact the plan for the ledger artifact, so it was not uploaded.")
            shutil.copytree(redacted, staging/"plans"/plan_id, symlinks=True, ignore=skip)
        else:
            shutil.copytree(plan_dir, staging/"plans"/plan_id, symlinks=True, ignore=skip)
        if data.get("gate_report") and Path(data["gate_report"]).is_file():
            (staging/"gate").mkdir()
            shutil.copyfile(data["gate_report"], staging/"gate"/f"tallylock-{name}-gate.json")
        values.update({"ledger": "true", "ledger-dir": str(staging)})
    set_outputs(values)


# What the end of a red check's log shows again: how many lines of a run, of how many runs, how long a line can be, and
# how much of a file is read for that.
LAST_LINES, LAST_RUNS, LONG_LINE, OUTPUT_TAIL = 15, 3, 1000, 1 << 18
# What a terminal does not show: colours and other commands to it.
ESCAPES = re.compile(r"\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07\x1b]*(?:\x07|\x1b\\)?|[ -/]+[0-~]|[0-~])")
TOO_LONG = "(a line that is too long to show here)"


def plain_line(text):
    """A line of an output without the commands to a terminal. Of one that was written again and again, such as a
    progress bar, the last. Nothing else is changed or cut, because GitHub hides a secret in the log only where all of
    it stands. So a line that is very long, or has a character that nobody sees, is left out."""
    text = ESCAPES.sub("", text).rstrip("\r")
    text = text[text.rfind("\r") + 1:]
    if len(text) > LONG_LINE:
        return TOO_LONG
    seen = all(char.isprintable() or char == "\t" or unicodedata.category(char) == "Zs" for char in text)
    return text if seen else "(a line with characters that cannot be shown here)"


def last_lines(path, count):
    """The last lines with text in a file, at most count, or None without the file."""
    if path.is_symlink() or not path.is_file():
        return None
    with open(path, "rb") as handle:
        size = handle.seek(0, 2)
        handle.seek(max(0, size - OUTPUT_TAIL))
        text = handle.read(OUTPUT_TAIL).decode("utf-8", "replace")
    lines = (text if size <= OUTPUT_TAIL else text.partition("\n")[2]).split("\n")
    lines = [line for line in map(plain_line, lines) if line.strip()] or [TOO_LONG] * (size > OUTPUT_TAIL)
    return lines[len(lines) - min(count, len(lines)):]


def dead_runs(data):
    """What the first run of each kind that gave no results printed last, as lines of text. The kind is the reason that
    TallyLock recorded. The log has that output already, far above."""
    lock, folder, found = data["inputs"]["lock"], Path(".tallylock")/"plans"/data["plan_id"]/"attempts", {}
    runs = [json.loads(line) for line in json.loads(Path(data["receipt"]).read_text(encoding="utf-8"))["ledger"]]
    for number, run in enumerate(runs, 1):
        done, place = run["outcome"] == "completed", folder/run["attempt_id"]
        if done and (lock or run["score"] is not None) or not re.fullmatch(r"run-[0-9]{1,9}", run["attempt_id"]):
            continue
        kind = json.loads((place/"result.json").read_text(encoding="utf-8"))["reason"]
        errors = last_lines(place/"artifacts"/"stderr.log", LAST_LINES)
        usual = last_lines(place/"artifacts"/"stdout.log", LAST_LINES - len(errors or []))
        if kind in found or len(found) == LAST_RUNS or errors is None and usual is None:
            continue
        what = "gave no results" if lock else "gave no score" if done else "failed"
        said = [[f"The last lines of its {name}:", *(f"    {line}" for line in lines)]
                for name, lines in (("output", usual), ("error output", errors)) if lines]
        start = f"Run {number} of {len(runs)} {what}"
        found[kind] = [f"{start}. {said[0][0]}", *said[0][1:], *itertools.chain(*said[1:])] if said else [
            f"{start}, and it printed nothing."]
    return [line for lines in found.values() for line in lines]


def log_end(st, data, report):
    """The end of the log of a red check, where a reader begins: the outcome, the reasons, and what the runs without
    results printed last."""
    lines = [outcome(st, data, report)] + [f"- {text}" for text in map(sentence, block_codes(data, report))]
    lines = [line.replace("`", "") for line in lines + [f"- {stopped_with(data)}"] * (len(lines) == 1)]
    lines += [f"    {line}" for text in data.get("told", []) for line in map(plain_line, text.split("\n")) if line]
    try:
        lines += dead_runs(data) if data.get("receipt") and data.get("plan_id") else []
    except (OSError, ValueError, KeyError, TypeError, RecursionError) as error:
        print(f"The output of the runs could not be read: {type(error).__name__}", flush=True)
    print("\n".join(["", *lines, ""]), flush=True)


def check_outputs(st):
    data = st.load()
    report = load_report(data)
    verdict = verdict_of(data, report)
    claims = (report or {}).get("claims") or {}
    candidate = (report or {}).get("candidate") or {}
    earlier = (report or {}).get("earlier_plans") or {}
    baseline = data.get("baseline") or {}
    values = {
        "verdict": verdict, "reasons": " ".join(block_codes(data, report)),
        "pass-rate": claims.get("pass_rate", "not_compared"), "cost": claims.get("cost", "not_compared"),
        "interventions": claims.get("interventions", "not_compared"), "score": claims.get("score", "not_compared"),
        "plan-id": data.get("plan_id", ""),
        "receipt": data.get("receipt", ""), "receipt-sha256": data.get("receipt_sha256", ""),
        "claim-set": (candidate.get("claim_set") or "")[:1000], "gate-report": data.get("gate_report", ""),
        "baseline-tag": baseline.get("tag", ""), "baseline-commit": baseline.get("commit", ""),
        "baseline-sha256": baseline.get("sha256", ""),
        "earlier-plans": f"{int(earlier.get('count', 0))} {int(earlier.get('blocked', 0))}",
    }
    set_outputs(values)
    code = int(data.get("code", 5))
    if code != 3 and report is not None and data.get("gate_code") in (0, 3):
        code = data["gate_code"]
    if code:
        log_end(st, data, report)
    if code == 3:
        annotate("notice", EXIT_THREE)
    return code


# Store (6.2).

def store_pre(st):
    if env("GITHUB_EVENT_NAME") in (*MERGES, "pull_request_target"):
        raise Stop(2, None, "The store never runs on pull request events: a pull request check is not stored.")
    values = raw_inputs(STORE_INPUTS)
    if not NAME_RE.fullmatch(values["name"]):
        raise Stop(2, None, "Input name must be 1 to 32 of a-z, 0-9 and -, starting with a letter or digit.")
    version, requirements = requirements_file(values["tallylock-version"])
    st.update(inputs={"name": values["name"], "ledger_branch": branch_name(values["ledger-branch"]),
                      "content": choice(values, "ledger-store-content", ("auto", "redacted", "full")),
                      "version": version, "requirements": requirements})
    tool("git")
    if values["ledger-store-content"] == "auto":
        tool("gh")


def store_layout(artifact, name):
    """The ledger artifact as data: plans/<plan_id>/... and optionally gate/tallylock-<name>-gate.json."""
    if not artifact.is_dir() or not any(artifact.iterdir()):
        return None
    allowed = {"plans", "gate"}
    if {item.name for item in artifact.iterdir()} - allowed or any(path.is_symlink() for path in artifact.rglob("*")):
        raise Stop(5, None, "The ledger artifact holds something other than one plan and its gate report.")
    plans = [item for item in (artifact/"plans").iterdir()] if (artifact/"plans").is_dir() else []
    if len(plans) != 1 or not HEX64_RE.fullmatch(plans[0].name):
        raise Stop(5, None, "The ledger artifact must hold exactly one plan.")
    report = artifact/"gate"/f"tallylock-{name}-gate.json"
    gate_dir = artifact/"gate"
    if gate_dir.exists() and [item.name for item in gate_dir.iterdir()] != [report.name]:
        raise Stop(5, None, "The ledger artifact holds an unexpected gate file.")
    return plans[0], report if report.is_file() else None


def store_merge(st):
    data = st.load()
    inp = data["inputs"]
    artifact = temp_root()/"tallylock-store"/inp["name"]/"artifact"
    token = env("TL_TOKEN")
    layout = store_layout(artifact, inp["name"])
    work = st.path("work")
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True)
    if layout is None:
        tip = fetch_store(work/"git", inp["ledger_branch"], token)
        st.update(nothing=True, tip=tip or "")
        return
    plan, report = layout
    tallylock = install(inp["requirements"], inp["version"])
    mode, why = content_mode(inp["content"], token)
    # The plan, with this run's gate report under gates/, as a ledger folder FROM (S-3 copies new gates/ files).
    source = work/"from"
    # Its gates/ folder is left out: those reports are in the store already, and only this job writes new ones.
    shutil.copytree(plan, source/".tallylock"/"plans"/plan.name, symlinks=True,
                    ignore=lambda folder, _: ["gates"] if Path(folder) == plan else [])
    if report is not None:
        try:
            value = json.loads(report.read_text(encoding="utf-8"))
        except ValueError:
            value = None
        if not (isinstance(value, dict) and value.get("format") in GATE_FORMATS and isinstance(
                value.get("candidate"), dict) and value["candidate"].get("plan_id") == plan.name):
            raise Stop(5, None, "The gate report in the ledger artifact is not this plan's.")
        if not from_this_run(value.get("context"), plan):
            raise Stop(5, None, "The gate report in the ledger artifact is not from this workflow run and commit.")
        gates = source/".tallylock"/"plans"/plan.name/"gates"
        gates.mkdir()
        shutil.copyfile(report, gates/f"{env('GITHUB_RUN_ID')}-{env('GITHUB_RUN_ATTEMPT')}-{inp['name']}.json")
    for attempt in (1, 2):
        result = store_once(st, tallylock, work, source, plan.name, mode, token, inp)
        if result is not None:
            break
        if attempt == 2:
            raise Stop(5, None, "The ledger store push was rejected twice.")
    tip, added, seq = result
    st.update(tip=tip, plan8=plan.name[:8], added=added, seq=seq, mode=mode, why=why)


def from_this_run(context, plan):
    """The job that wrote the gate report also ran the eval, so this job compares the run it names with its own. The
    commit is compared on a branch only: for an annotated tag GITHUB_SHA is the tag object."""
    same = isinstance(context, dict) and all(context.get(key) == env(name) for key, name in (
        ("repository", "GITHUB_REPOSITORY"), ("event", "GITHUB_EVENT_NAME"), ("ref", "GITHUB_REF"),
        ("run_id", "GITHUB_RUN_ID")))
    if not same or not env("GITHUB_REF").startswith("refs/heads/"):
        return same
    return (read_plan(plan/"manifest.json") or {}).get("head") == env("GITHUB_SHA")


def store_once(st, tallylock, work, source, plan_id, mode, token, inp):
    """One fetch, S-2, merge, commit and push. None when the push was rejected (another run stored first)."""
    gitdir = work/"git"
    tip = fetch_store(gitdir, inp["ledger_branch"], token)
    if tip is not None:
        history_check(gitdir, tip)
        if run([tool("git"), "checkout", "-q", "-B", "store", tip], cwd=gitdir).returncode != 0:
            raise Stop(5, None, "Could not check out the ledger store branch.")
    before = work/"before"
    shutil.rmtree(before, ignore_errors=True)
    shutil.copytree(gitdir, before, ignore=shutil.ignore_patterns(".git"))
    args = ["merge-ledger", "--from", source, "--into", gitdir] + (["--redact"] if mode == "redacted" else [])
    code, report = tallylock_json(tallylock, args)
    if code == 3:
        raise Stop(3, "ledger_conflict", SENTENCES["ledger_conflict"])
    if code != 0:
        raise Stop(5, None, "Could not merge this run's plan into the ledger store.")
    # Never push anything that is not an append: the same check S-2 runs on every later restore.
    code, _ = tallylock_json(tallylock, ["merge-ledger", "--check", "--from", gitdir, "--into", before])
    if code != 0:
        raise Stop(3, "ledger_conflict", SENTENCES["ledger_conflict"])
    added = next((len(item.get("attempts_added") or []) for item in (report or {}).get("plans", [])
                  if isinstance(item, dict) and item.get("plan_id") == plan_id), 0)
    ledger = gitdir/".tallylock"/"plans"/plan_id/"ledger.jsonl"
    total = len(ledger.read_bytes().splitlines()) if ledger.is_file() else 0
    seq = f"{total - added + 1}-{total}" if added else "none"
    run([tool("git"), "add", "-A", "--", ".tallylock"], cwd=gitdir)
    if run([tool("git"), "diff", "--cached", "--quiet"], cwd=gitdir).returncode == 0:
        return tip or "", added, seq
    message = (f"tallylock store: plan {plan_id[:8]} seq {seq} run {env('GITHUB_RUN_ID')} "
               f"attempt {env('GITHUB_RUN_ATTEMPT')}")
    identity = {"GIT_AUTHOR_NAME": BOT_NAME, "GIT_AUTHOR_EMAIL": BOT_EMAIL, "GIT_COMMITTER_NAME": BOT_NAME,
                "GIT_COMMITTER_EMAIL": BOT_EMAIL}
    if run([tool("git"), "commit", "-q", "--no-verify", "-m", message], cwd=gitdir, extra=identity).returncode != 0:
        raise Stop(5, None, "Could not commit to the ledger store.")
    new_tip = commit_of("HEAD", cwd=gitdir)
    pushed = run([tool("git"), "push", "-q", repo_url(), f"HEAD:refs/heads/{inp['ledger_branch']}"], cwd=gitdir,
                 extra=auth_env(token))
    if pushed.returncode != 0:
        return None
    return new_tip, added, seq


def store_outputs(st):
    data = st.load()
    if data.get("nothing"):
        append_summary("## TallyLock store\n\nNothing to store: this run has no ledger artifact for this gate.\n")
    elif data.get("tip") is not None and "plan8" in data:
        append_summary(f"## TallyLock store\n\nPlan {data['plan8']}: attempts {data['seq']} stored "
                       f"({data['added']} new), {data['mode']} content ({data['why']}). "
                       f"Store commit {data['tip']}.\n")
    set_outputs({"tip": data.get("tip", "")})
    return int(data.get("code", 0))


# Attach (6.3).

def attach_pre(st):
    if env("GITHUB_EVENT_NAME") in (*MERGES, "pull_request_target"):
        raise Stop(2, None, "attach never runs on pull request events.")
    values = raw_inputs(ATTACH_INPUTS)
    if not NAME_RE.fullmatch(values["name"]):
        raise Stop(2, None, "Input name must be 1 to 32 of a-z, 0-9 and -, starting with a letter or digit.")
    tag = values["tag"] or (env("GITHUB_REF_NAME") if env("GITHUB_REF").startswith("refs/tags/") else "")
    if not tag:
        raise Stop(2, None, "Input tag is required when the workflow did not start from a tag.")
    if not TAG_RE.fullmatch(tag):
        raise Stop(2, None, "The tag uses characters outside A-Z, a-z, 0-9 and ._+/-.")
    tip = values["store-tip"].strip()
    if tip and not COMMIT_RE.fullmatch(tip):
        raise bad("store-tip")
    notes = safe_path(values["notes-file"], "notes-file") if values["notes-file"] else None
    if notes and not Path(notes).is_file():
        raise Stop(2, None, "The file named by notes-file does not exist.")
    policy = parse_policy(values)
    if policy["baseline"] == "branch":
        raise Stop(2, None, "attach releases a tag, and baseline: branch is for pull requests. Use baseline: release.")
    version, requirements = requirements_file(values["tallylock-version"])
    sign, sign_private = boolean(values, "sign"), boolean(values, "sign-private-repository")
    sign_requirements = None
    if sign:
        # A-S1: a tag push of the tag being released. A-S3: a signing requirements file for this version.
        if env("GITHUB_EVENT_NAME") != "push" or env("GITHUB_REF") != f"refs/tags/{tag}":
            raise Stop(2, "sign_needs_tag_push", SENTENCES["sign_needs_tag_push"])
        sign_requirements = sign_requirements_file(version)
    st.update(inputs={"name": values["name"], "tag": tag, "store_tip": tip or None,
                      "title": values["title"] or tag, "notes": notes,
                      "generate_notes": boolean(values, "generate-notes"),
                      "prerelease": boolean(values, "prerelease"), "publish": boolean(values, "publish"),
                      "version": version, "requirements": requirements, "policy": policy,
                      "sign": sign, "sign_private_repository": sign_private, "sign_requirements": sign_requirements})
    probe_gh_verify()


def attach_recheck(st):
    data = st.load()
    inp = data["inputs"]
    token = env("TL_TOKEN")
    folder = temp_root()/"tallylock-attach"/inp["name"]/"artifact"
    receipts = [path for path in folder.iterdir() if asset_re(inp["name"]).fullmatch(path.name)] \
        if folder.is_dir() else []
    report_path = folder/f"tallylock-{inp['name']}-gate.json"
    if len(receipts) != 1 or not report_path.is_file() or receipts[0].is_symlink() or report_path.is_symlink():
        raise Stop(3, None, "The check artifact must hold one receipt file and the gate report.")
    receipt = receipts[0]
    published = find_release(inp["tag"], token)
    if published is not None and not published.get("draft"):
        raise Stop(3, "release_already_published", SENTENCES["release_already_published"])
    tallylock = install(inp["requirements"], inp["version"], folder="tallylock-attach-venv", fresh=True)
    code, _ = tallylock_json(tallylock, ["verify", receipt])
    if code != 0:
        raise Stop(3, None, "The receipt file did not verify, so no release was created.")
    try:
        report = json.loads(report_path.read_text(encoding="utf-8"))
    except ValueError:
        report = None
    candidate = report.get("candidate") if isinstance(report, dict) else None
    if not (isinstance(report, dict) and report.get("format") in GATE_FORMATS and report.get("verdict") == "pass"
            and isinstance(candidate, dict)):
        raise Stop(3, None, "The gate report does not say pass, so no release was created.")
    if (report.get("action") or {}).get("verdict") != "pass":
        raise Stop(3, None, "The check did not pass (its action verdict is not pass), so no release was created.")
    if candidate.get("file_sha256") != sha256_file(receipt):
        raise Stop(3, None, "The gate report is not about this receipt file, so no release was created.")
    value = gh_json(["api", f"repos/{env('GITHUB_REPOSITORY')}/commits/{inp['tag']}"], token)
    commit = value.get("sha") if isinstance(value, dict) else None
    if not (isinstance(commit, str) and COMMIT_RE.fullmatch(commit)) or candidate.get("head") != commit:
        raise Stop(3, None, "The candidate plan was not recorded at the tag's commit, so no release was created.")
    regate(st, inp, token, tallylock, receipt, commit, report)
    assets = st.path("assets")
    shutil.rmtree(assets, ignore_errors=True)
    assets.mkdir(parents=True)
    shutil.copyfile(receipt, assets/receipt.name)
    report["store_tip"] = inp["store_tip"]
    canonical(tallylock, json.dumps(report).encode("utf-8"), assets/report_path.name)
    st.update(files=[str(assets/receipt.name), str(assets/report_path.name)], head=commit)


def regate(st, inp, token, tallylock, receipt, commit, report):
    """Finding 2: attach re-runs tallylock gate in its own job, from the receipt it attaches, the baseline it
    downloads again from the baseline release, and its own policy inputs. It leaves out the store-only facts
    (earlier plans, stored gate reports) and requires the verdict, claims, baseline file and policy to match."""
    policy = inp["policy"]
    baseline, anchor = resolve_baseline(st, policy, inp["name"], token, commit, inp["tag"], tallylock,
                                        Commits(False, token))
    context = {"baseline_tag": baseline.get("tag"), "baseline_immutable": baseline.get("immutable")}
    result = gate_run(st, tallylock, receipt, policy, inp["name"], baseline, anchor, commit, context, [])
    if result.returncode not in (0, 3):
        raise Stop(5, None, "Attach could not re-run the gate. See the step log.")
    try:
        again = json.loads(result.stdout.decode("utf-8"))
    except ValueError:
        raise Stop(5, None, "Attach could not read its own gate report.") from None
    st.path("regate.json").write_bytes(result.stdout)
    problems = []
    if again.get("verdict") != "pass" or without_results(again) == "no_results":
        problems.append("verdict " + str(again.get("verdict")))
    if again.get("claims") != report.get("claims"):
        problems.append("claims")
    if (again.get("baseline") or {}).get("file_sha256") != (report.get("baseline") or {}).get("file_sha256"):
        problems.append("baseline file")
    mine, theirs = again.get("policy") or {}, report.get("policy") or {}
    problems += [f"policy {key}" for key in COMPARED_POLICY if mine.get(key) != theirs.get(key)]
    st.update(regate={"verdict": again.get("verdict"), "problems": problems})
    if problems:
        raise Stop(3, None, "Attach re-ran the gate in its own job and it did not confirm the check's report ("
                            + ", ".join(problems) + "), so no release was created.")


def sign_requirements_file(version):
    """A-S3: requirements/sign/tallylock-<version>.txt. requirements_file() reads only the files directly in
    requirements/, so these never count as versions."""
    path = ROOT/"requirements"/"sign"/f"tallylock-{version}.txt"
    if not path.is_file():
        raise Stop(2, "sign_not_shipped", SENTENCES["sign_not_shipped"])
    return str(path)


def peel_tag(tag, token):
    """A-S4a: (tag object, commit) through the GitHub API, following tag objects at most 4 levels. None when the
    tag peels to something that is not a commit; exit 5 when the API cannot be read or answers out of shape."""
    repo = env("GITHUB_REPOSITORY")

    def target_of(path):
        value = gh_json(["api", path], token)
        target = value.get("object") if isinstance(value, dict) else None
        if not isinstance(target, dict) or not COMMIT_RE.fullmatch(str(target.get("sha", ""))) \
                or target.get("type") not in ("commit", "tag", "tree", "blob"):
            raise Stop(5, None, "The tag could not be read through the GitHub API, so nothing was signed.")
        return target
    target = target_of(f"repos/{repo}/git/ref/tags/{tag}")
    first = target["sha"]
    for _ in range(4):
        if target["type"] != "tag":
            break
        target = target_of(f"repos/{repo}/git/tags/{target['sha']}")
    return (first, target["sha"]) if target["type"] == "commit" else None


def attach_sign(st):
    """6.2 with sign: true, after the re-gate and before the draft exists. Any failure stops the job here, so the
    release is never published without its label (A-S6)."""
    data = st.load()
    inp = data["inputs"]
    if not inp.get("sign"):
        return 0
    token = env("TL_TOKEN")
    repo = env("GITHUB_REPOSITORY")
    # A-S2: the repository's visibility; signing writes its name to a public log.
    value = gh_json(["api", f"repos/{repo}"], token)
    visibility = value.get("visibility") if isinstance(value, dict) else None
    if visibility not in ("public", "private", "internal"):
        raise Stop(5, None, "The repository's visibility could not be read, so nothing was signed.")
    if visibility != "public" and not inp["sign_private_repository"]:
        raise Stop(2, "sign_private_repository", SENTENCES["sign_private_repository"])
    # A-S4a: the tag must peel to the candidate plan's commit.
    peeled = peel_tag(inp["tag"], token)
    head = data.get("head")
    if peeled is None or peeled[1] != head:
        raise Stop(3, "sign_tag_not_plan_head", SENTENCES["sign_tag_not_plan_head"])
    tag_object = peeled[0]
    # A-S3: the hash-pinned install with the sign extra.
    tallylock = install(inp["sign_requirements"], inp["version"], folder="tallylock-sign-venv")
    receipt = next(Path(path) for path in data["files"] if asset_re(inp["name"]).fullmatch(Path(path).name))
    label = receipt.with_name(receipt.name[:-len(".json")] + ".label.sigstore.json")
    # A-S4: sign with the job's own workflow identity (the ambient token).
    code, signed = tallylock_json(tallylock, ["label", "sign", receipt, "--git-tag-ref", f"refs/tags/{inp['tag']}",
                                              "--git-tag-object", tag_object, "--public-log-ok"])
    signed = signed if isinstance(signed, dict) and signed.get("format") == "tallylock.label-sign.v1" else {}
    if code != 0 or signed.get("code") != 0 or not label.is_file():
        if signed.get("state") == "no_identity_token":
            raise Stop(2, "no_identity_token", SENTENCES["no_identity_token"])
        raise Stop(5, "sign_failed", SENTENCES["sign_failed"])
    # A-S5: the reader's own check, against the current root through TUF. A-S4a peeled the tag itself, so a
    # declared tag is allowed here (spec r2.2).
    code, checked = tallylock_json(tallylock, ["label", "verify", receipt, label, "--github", repo,
                                               "--repository-id", env("GITHUB_REPOSITORY_ID"),
                                               "--allow-declared-tag", "--tuf"])
    checked = checked if isinstance(checked, dict) and checked.get("format") == "tallylock.label-verify.v1" else {}
    github = (checked.get("signer") or {}).get("github") or {}
    # A-S4: the certificate's .1.13 must be the tag object or the plan's commit.
    if github.get("digest") not in (tag_object, head):
        raise Stop(5, "label_check_failed", SENTENCES["label_check_failed"])
    if code != 0 or checked.get("state") != "signed" or github.get("commit_binding") not in ("matched",
                                                                                              "tag_declared"):
        raise Stop(5, "label_check_failed", SENTENCES["label_check_failed"])
    problem = signed.get("bundled_root_problem")
    st.update(files=[*data["files"], str(label)],
              signed={"label": label.name, "receipt": receipt.name, "identity": checked["signer"]["identity"],
                      "log_index": checked["log"]["log_index"], "commit_binding": github["commit_binding"],
                      "bundled_root_text": problem.get("text") if isinstance(problem, dict) else None})


def find_release(tag, token):
    return next((item for item in list_releases(token) if item["tag_name"] == tag), None)


def attach_release(st):
    data = st.load()
    inp = data["inputs"]
    token = env("TL_TOKEN")
    tag = inp["tag"]
    release = find_release(tag, token)
    if release is not None and not release.get("draft"):
        raise Stop(3, "release_already_published", SENTENCES["release_already_published"])
    if release is None:
        args = ["release", "create", tag, "--verify-tag", "--draft", "--title", inp["title"]]
        # GitHub writes its own list of changes, behind the text of notes-file.
        args += ["--generate-notes"] if inp["generate_notes"] else []
        args += ["--notes-file", inp["notes"]] if inp["notes"] else ["--notes", ""] * (not inp["generate_notes"])
        if inp["prerelease"]:
            args.append("--prerelease")
        if gh(args, token, read=False).returncode != 0:
            raise Stop(5, None, "Could not create the draft release.")
    if gh(["release", "upload", tag, *data["files"]], token, read=False).returncode != 0:
        raise Stop(5, None, "Could not attach the files to the draft release.")
    immutable, url, checks = "false", "", []
    if inp["publish"]:
        if gh(["release", "edit", tag, "--draft=false"], token, read=False).returncode != 0:
            raise Stop(5, None, "Could not publish the release.")
        value = gh_json(["api", f"repos/{env('GITHUB_REPOSITORY')}/releases/tags/{tag}"], token) or {}
        url = value.get("html_url", "") if isinstance(value.get("html_url"), str) else ""
        if value.get("immutable") is True:
            immutable = "true"
            checks.append(("release", gh(["release", "verify", tag], token).returncode == 0))
            for path in data["files"]:
                checks.append((Path(path).name, gh(["release", "verify-asset", tag, path], token).returncode == 0))
    else:
        found = find_release(tag, token) or {}
        url = found.get("html_url", "") if isinstance(found.get("html_url"), str) else ""
    st.update(url=url, immutable=immutable, checks=checks)
    if any(not ok for _, ok in checks):
        raise Stop(5, None, "The release is immutable but gh release verify did not pass.")


def attach_outputs(st):
    data = st.load()
    inp = data.get("inputs") or {}
    if data.get("url") is not None:
        text = f"## TallyLock attach\n\nRelease {inp.get('tag')}: {'published' if inp.get('publish') else 'draft'}"
        text += f", immutable {data.get('immutable')}.\n"
        for label, ok in data.get("checks", []):
            text += f"- gh release verify{'' if label == 'release' else '-asset'} {label}: " \
                    f"{'passed' if ok else 'FAILED'}\n"
        signed = data.get("signed")
        if signed:
            who = re.sub(r"[^A-Za-z0-9._/@:+-]", "?", signed["identity"])
            text += (f"\nSigned label {signed['label']}: signed by {who}, Rekor log entry "
                     f"{signed['log_index']}, commit binding {signed['commit_binding']}. A reader checks it with:\n\n"
                     f"    tallylock label verify {signed['receipt']} {signed['label']} --github "
                     f"{env('GITHUB_REPOSITORY')}"
                     + (" --allow-declared-tag" if signed["commit_binding"] == "tag_declared" else "") + "\n")
            if signed.get("bundled_root_text"):
                text += "\n" + signed["bundled_root_text"] + "\n"
        append_summary(text)
    if (data.get("regate") or {}).get("problems") == []:
        append_summary("\nAttach re-ran tallylock gate in its own job, with a fresh install, the baseline downloaded "
                       "again and its own policy inputs, and got the same verdict, claims and baseline file. It left "
                       "out the store-only facts: the earlier plans since the baseline (G-18) and the stored gate "
                       "reports that first adoption reads (B-1a).\n")
    set_outputs({"release-url": data.get("url", ""), "immutable": data.get("immutable", "false")})
    return int(data.get("code", 0))


# Comment (0.3 A-3 to A-6). This job runs no code of the pull request. It takes one file from the check's artifact, the
# candidate receipt, and decides everything else itself.

STATE_RE = re.compile(r"<!-- tallylock-action answers: dropped=([0-9]{1,9})\.([0-9]{1,9}) edited=([01])(.*) -->")
ANSWER_RE = re.compile(r"([0-9]{1,20})\.([0-9]{1,4}) ([0-9a-f]{40}|[0-9a-f]{64}) (pass|blocked|error) ([a-z-]{1,24})")
# The base branch of each answer (base_word) has a line of its own, because v2.0.0 reads the answers too and takes
# another form of them for an edit by somebody else. It leaves that line out when it writes.
BASES_RE = re.compile(r"<!-- tallylock-action bases: (.*) -->")
BASE_RE = re.compile(r"([0-9]{1,20})\.([0-9]{1,4}) ([A-Za-z0-9_.~%-]{1,64})")
OWNER_RE = re.compile(r"workflow ([A-Za-z0-9_.~%-]{1,900})")
ANSWERS_KEPT = 100
# GitHub takes 65,536 characters. The hidden list of 100 answers and this action's own lines need under 20,000. The line
# of the base branches is left out when it does not fit, so no visible text gives way to it.
COMMENT_LIMIT = 65536
GATE_TEXT_LIMIT = 40000
COMMENT_NOTES = (*UNCOUNTED, "branch_not_found", "branch_first", "artifact_refused")
FOLD_NOTES = ("anchor_left_out", "anchor_mutable", "anchor_skipped")


def comment_pre(st):
    if env("GITHUB_EVENT_NAME") == "pull_request_target":
        raise Stop(2, None, "Never run a check of a pull request on pull_request_target.")
    if env("GITHUB_EVENT_NAME") == "merge_group":
        # A merge queue runs the workflow for a commit that belongs to no single pull request.
        st.update(idle=True)
        return
    if env("GITHUB_EVENT_NAME") != "pull_request":
        raise Stop(2, None, "comment runs on pull_request events only.")
    values = raw_inputs(COMMENT_INPUTS)
    if values["check-result"] not in ("success", "failure", "cancelled", "skipped"):
        raise Stop(2, None, "comment needs check-result: ${{ needs.check.result }}, where check is the job that ran "
                            "the check. Without it the comment could say that a failed check passed.")
    if list((temp_root()/"tallylock").glob("check-*")):
        raise Stop(2, None, "comment must run in its own job. This job ran the eval, and code of the pull request must "
                            "never share a job with a token that can write.")
    if not NAME_RE.fullmatch(values["name"]):
        raise Stop(2, None, "Input name must be 1 to 32 of a-z, 0-9 and -, starting with a letter or digit.")
    tool("git")
    tool("gh")
    # With this much the comment can say that an option is wrong.
    st.update(pull=pull_facts(), inputs={"name": values["name"], "check_result": values["check-result"], "lock": None,
                                         "raw": POLICY_INPUTS})
    inp = or_option(comment_inputs, values)
    st.update(inputs=inp)
    if inp["baseline"].startswith("release:"):
        probe_gh_verify()


def comment_inputs(values):
    """The options of the comment, from its inputs."""
    inp = {"name": values["name"], "mode": "gate", **parse_policy(values), "check_result": values["check-result"],
           "lock": safe_path(values["lock"], "lock") if values["lock"] else None,
           "dataset": safe_path(values["dataset"], "dataset") if values["dataset"] else None,
           "check_files": file_patterns(values), "raw": values}
    if bool(inp["lock"]) == bool(inp["score_direction"]):
        raise Stop(2, None, "Give comment the same lock or the same score-direction as the check, so that it can tell "
                            "whether the pull request changes the check itself.")
    if inp["rule"] != "noise":
        raise Stop(2, None, "comment needs rule: noise. The exact rule writes no comment.")
    branch_baseline(inp)
    inp["version"], inp["requirements"] = requirements_file(values["tallylock-version"])
    return inp


def comment_install(st):
    inp = st.load()["inputs"]
    st.update(tallylock=install(inp["requirements"], inp["version"], folder="tallylock-comment-venv", fresh=True))


def comment_resolve(st):
    """The baseline and the anchor, from the runs of the base branch and the releases. A reason that blocks the check
    blocks here too, and the comment says it."""
    data = st.load()
    inp, pull, token, candidate = data["inputs"], data["pull"], env("TL_TOKEN"), env("GITHUB_SHA")
    if not COMMIT_RE.fullmatch(candidate):
        raise Stop(5, None, "GITHUB_SHA is not a commit ID.")
    folder = st.path("commits")
    git_init(folder)
    fetch_commits(folder, [f"{candidate}:{TESTED_REF}", "refs/tags/*:refs/tags/*"], token, "--filter=tree:0")
    commits, base, found, more = Commits(True, token, folder), base_commit(candidate, pull, folder), None, {}
    # What the tested commit changes, by the trees of both commits. No file content is fetched.
    trees = st.path("trees")
    git_init(trees)
    fetch_commits(trees, [f"{candidate}:{TESTED_REF}", f"{base}:{BASE_REF}"], token, "--depth=1", "--filter=blob:none")
    command, texts = plan_command(artifact_receipt(st, inp["name"]) or ""), {}

    def read(path):
        """A file of the tested commit, asked for once. None: it cannot be read."""
        if path not in texts:
            try:
                texts[path] = content_at(path, candidate, token, False)
            except Stop:
                texts[path] = None
        return texts[path]
    st.update(base=base, earlier=[] if pull["fork"] else answered_before(inp["name"], pull, token),
              lock_place=lock_place(inp["lock"], base, candidate, trees),
              namesakes=namesakes(inp["name"], base, candidate, trees, read),
              **what_changed(inp, base, candidate, {}, command, trees, read=read))
    try:
        if inp["baseline"] == "branch":
            found, more = as_checked(st, inp, token, data["tallylock"], commits, base, pull["base_ref"])
        baseline, anchor = resolve_baseline(st, inp, inp["name"], token, candidate, None, data["tallylock"], commits,
                                            base, pull["base_ref"], found)
    except Stop as stop:
        if stop.code != 3:
            raise
        st.update(stopped=stop.reason)
        return
    if baseline.get("against"):
        baseline["direct"] = commit_of(f"{baseline['commit']}^1", cwd=folder) == baseline["against"]
    if baseline.get("since"):
        baseline["since"] = [[*item, commit_of(f"{item[0]}^1", cwd=folder) == item[1]] for item in baseline["since"]]
    st.update(baseline=baseline, anchor=anchor, **more, steps=workflow_steps(candidate, token),
              **what_changed(inp, base, candidate, baseline, command, trees, token, read))


def on_pulls(text):
    """Whether a workflow file starts on pull requests by itself."""
    starts = STARTS.search(f"{text}\n")
    return bool(starts and ON_PULLS.search(starts.group()))


def namesakes(name, base, candidate, cwd, read):
    """The other workflow files that check pull requests under this name and write a comment, when this pull request
    adds or changes one of them, or this check's own file. So each of the comments says so at once. The check of a
    release writes no comment and may share the name. The changed files come first, and no more than HUB_READS."""
    changed, mine = git_changes(base, candidate, cwd), workflow_path()
    files = {path for path in git_paths(["ls-tree", "--name-only", "-z", candidate, ".github/workflows/"], cwd)
             if FLOW_FILE.fullmatch(path) and path != mine and (mine in changed or path in changed)}

    def answers(path):
        return on_pulls((read(path) or b"").decode("utf-8", "replace")) and (
            {"", "/comment"} <= own_kinds(path, name, read))
    return [path for path in sorted(files, key=lambda path: (path not in changed, path))[:HUB_READS] if answers(path)]


def lock_place(path, base, candidate, cwd):
    """[what is wrong with the path of the lock at the tested commit, the path that is meant], or None when a file
    stands there."""
    if not path:
        return None
    path = posixpath.normpath(path.removeprefix(f"{env('GITHUB_WORKSPACE') or '//'}/"))
    if path.startswith(("/", "../")):
        return ["outside", path]
    parts, kinds = path.split("/"), {}
    for commit in (candidate, base):
        listed = git("ls-tree", "-z", commit, "--", *("/".join(parts[:count]) for count in range(1, len(parts) + 1)),
                     cwd=cwd) or ""
        kinds[commit] = {item.partition("\t")[2]: item[:3] for item in listed.split("\0") if item}
    link = next((place for place, kind in kinds[candidate].items() if kind == "120"), None)
    return ["link", link] if link else None if kinds[candidate].get(path) == "100" else [
        "deleted" if kinds[base].get(path) == "100" else "none", path]


# A time as GitHub's API writes it, so that two of them compare as texts.
API_TIME, TIME_RE = "%Y-%m-%dT%H:%M:%SZ", re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ")
# The check looks for its baseline for the last time right before its end: at most this many seconds before GitHub
# stores its artifact.
LAST_LOOK = 120


def as_checked(st, inp, token, tallylock, commits, base, base_ref):
    """(the baseline that the check had, more). other: [the run that its report names when it is not that one, or None
    when it names none, whether GitHub knows it as one of the base branch, whether its receipt file is gone]. later: see
    later_run().

    This job can begin minutes after the check, and a run of the base branch can have ended in between. GitHub says
    when it stored an artifact. What it stored after the check's own was not there for the check, and what it stored
    more than two minutes before that was. In between the check's report says which run it was, by two numbers. That
    report comes from a job that ran the pull request's code, so it only chooses among what the search finds, and takes
    nothing of that away."""
    runs, name, branch = Runs(token, inp["name"]), inp["name"], base_ref.removeprefix("refs/heads/")

    def search(before=None):
        runs.at(before)
        try:
            return recorded_baseline(st, inp, name, token, tallylock, commits, base_ref, base, base, runs=runs)
        except Stop as stop:
            if stop.code != 3:
                raise
            return stop
    now = found = search()
    until, said = own_time(runs) if artifact_receipt(st, name) else None, None
    if until:
        said = said_baseline(name)
        if any(time >= until for time, _ in runs.stored):
            found = search(until)
        found = view_as_said(runs, search, found, said, until, base)
    if isinstance(found, Stop):
        raise found
    other = None if said in (None, which_run(found)) else [None, False, False]
    if other and said[0]:
        # A report can name any run. Only one that GitHub knows as a run of this workflow on that branch gets a link.
        run = api_or_missing(f"actions/runs/{said[0]}", token)
        known = bool(run) and any(runs.counts(run, event, branch) for event in RECORDING)
        other = [said[0], known, not run or known and lost(runs, said)]
        if known and other[2] and found["kind"] != "branch":
            return {"kind": "branch_missing", "branch": branch, "base": base, "reason": "baseline_gone"}, {
                "other": other}
    return found, {"other": other, "later": until and later_run(
        st, inp, token, tallylock, commits, base, branch, runs, now, found)}


def view_as_said(runs, search, found, said, until, base):
    """The baseline that the check's report names, as the search finds it at a time that is possible, or found. A run of
    the very commit that this change is tested on top of can have been there for the first look already, and another
    run of the same commit can have come before it since then."""
    first, before, began = found, until, None
    early = (datetime.strptime(until, API_TIME) - timedelta(seconds=LAST_LOOK)).strftime(API_TIME)
    while said and not (which_run(found) == said and (before >= early or found.get("commit") == base)):
        times = [time for time, commit in runs.stored if time < before and (time >= early or commit == base)]
        if not times:
            return first
        before = max(times)
        if before < early:
            began = began or attempt_began(until, runs.token)
            if before < began:
                return first
        found = search(before)
    return found


def which_run(found):
    """The run and the attempt that made a branch baseline, twice None without one, or nothing when it was refused."""
    return () if isinstance(found, Stop) else (found.get("run"), found.get("attempt"))


def own_time(runs):
    """When GitHub stored the artifact of this run's check, or None."""
    run_id = env("GITHUB_RUN_ID")
    listed = api_or_missing(f"actions/runs/{run_id}/artifacts?name={runs.name}&per_page=100", runs.token, there=True)
    return max((made_at(item) for item in listed.get("artifacts") or [] if item.get("name") == runs.name and str(
        (item.get("workflow_run") or {}).get("id")) == run_id and TIME_RE.fullmatch(made_at(item))), default=None)


def attempt_began(until, token):
    """When the attempt of this run began that stored its artifact at a time."""
    for attempt in range(int(env("GITHUB_RUN_ATTEMPT")), 0, -1):
        found = api_or_missing(f"actions/runs/{env('GITHUB_RUN_ID')}/attempts/{attempt}", token) or {}
        if str(found.get("run_started_at") or until) < until:
            return found["run_started_at"]
    return until


def check_report(name):
    """The report that the check left in its artifact, or an empty one. Two places in it are read, said_baseline and
    said_of_runs, and nothing else."""
    path = temp_root()/"tallylock-comment"/name/"artifact"/f"tallylock-{name}-gate.json"
    if path.is_symlink() or not path.is_file() or path.stat().st_size > FILE_LIMIT:
        return {}
    return parsed_report(path.read_bytes()) or {}


def said_baseline(name):
    """The run and the attempt that the check's report names as its baseline, twice None when it had none, or
    nothing."""
    said = check_report(name).get("action")
    said = said.get("branch_baseline") if isinstance(said, dict) else None
    found = (said.get("run"), said.get("attempt")) if isinstance(said, dict) else ()
    return found if found == (None, None) or found and all(type(item) is int and item > 0 for item in found) else None


def said_of_runs(name, raw):
    """What the check's report says that only its job knew (seen_in_runs), as far as it fits what tallylock gate says in
    this job. The code of a pull request can write anything there: a reason has to be one of ours, and names go into
    code spans. raw: the report of the gate in this job."""
    said, report, found = (check_report(name).get("action") or {}), parsed_report(raw) or {}, {}
    said = said.get("runs") if isinstance(said, dict) and isinstance(said.get("runs"), dict) else {}
    if isinstance(why := said.get("results_file"), str) and why in NO_FILE and runs_without_a_file(report):
        found["results_file"] = why
    names, count = said.get("not_locked"), not_in_the_lock(report)
    cases = names.get("cases") if isinstance(names, dict) else None
    if count and isinstance(cases, list) and names.get("count") == count and 0 < len(cases) <= min(count, 10) and all(
            isinstance(case, str) for case in cases):
        found["not_locked"] = {"count": count, "cases": cases}
    return found


def lost(runs, said):
    """Whether GitHub holds no receipt file any more of the run and the attempt that the check's report names: somebody
    deleted it, or ran that run again, or it has expired."""
    listed = api_or_missing(f"actions/runs/{said[0]}/artifacts?name={runs.name}&per_page=100", runs.token) or {}
    held = [item.get("id") for item in listed.get("artifacts") or [] if item.get("name") == runs.name
            and not item.get("expired")]
    return all((runs.read.get(number) or {}).get("attempt", said[1]) != said[1] for number in held)


def later_run(st, inp, token, tallylock, commits, base, branch, runs, now, found):
    """[what to say of a later run of the base branch, its commit, its run], or None. newest: this change has to be
    tested on top of it first. ended: a new run of this check is compared with it. going: so it is when that run has
    ended. The newest commit comes first, because it covers the others. Nothing is looked up where the baseline is of
    the very commit and nothing is broken in it, or where the branch has none yet."""
    ended = not isinstance(now, Stop) and now["kind"] == "branch" and now["made"] > found.get("made", "")
    if not ended and (found["kind"] == "branch" and not found["behind"] and found["state"] != "worse"
                      and not found.get("since") or found["kind"] != "branch" and not found["reason"]):
        return None
    try:
        runs.at(None)
        fetch_commits(commits.cwd, [f"refs/heads/{branch}:{NEWEST_REF}"], token, "--filter=tree:0")
        tip = commit_of(NEWEST_REF, cwd=commits.cwd)
        newest = {} if not tip or commits.ancestor(tip, base) else recorded_baseline(
            st, inp, inp["name"], token, tallylock, commits, branch, tip, None, runs=runs)
        if newest.get("kind") == "branch" and not commits.ancestor(newest["commit"], base):
            return ["newest", newest["commit"], newest["run"]]
        going = [] if ended or found.get("commit") == base else [
            run for page in runs.pages(branch, base) for run in page if runs.unfinished(run)]
    except Stop:
        going = []
    return ["ended", now["commit"], now["run"]] if ended else ["going", base, going[0]["id"]] if going else None


def workflow_steps(commit, token):
    """action_steps() of this workflow's file at the commit under test. Only words for a person depend on it, so a file
    that cannot be read is no reason to stop."""
    try:
        text = workflow_path() and content_at(workflow_path(), commit, token, False)
    except Stop:
        text = None
    return action_steps((text or b"").decode("utf-8", "replace"))


def check_log(token):
    """The page with the log of a red check: its job's when just one job of this attempt failed, else the run's."""
    run_id = env("GITHUB_RUN_ID")
    found = gh_json(["api", f"repos/{env('GITHUB_REPOSITORY')}/actions/runs/{run_id}/attempts/"
                            f"{env('GITHUB_RUN_ATTEMPT')}/jobs?per_page=100"], token)
    jobs = found.get("jobs") if isinstance(found, dict) else None
    failed = [job["id"] for job in jobs or [] if isinstance(job, dict) and job.get("conclusion") == "failure"
              and type(job.get("id")) is int]
    return f"{repository_page()}/actions/runs/{run_id}/job/{failed[0]}" if repository_page() and len(failed) == 1 else (
        run_url())


def answered_before(name, pull, token):
    """The earlier checks of this commit, from our own comment."""
    pages = api_or_missing(f"issues/{pull['number']}/comments?per_page=100", token, "--paginate", "--slurp") or []
    own = own_comments(pages, name, token)[0]
    return earlier_checks(own[0]["body"] if own else None, pull["head"])


def artifact_receipt(st, name):
    """The one receipt file of the check's artifact, or None. No other file of the artifact is read."""
    folder = temp_root()/"tallylock-comment"/name/"artifact"
    found = [path for path in folder.iterdir() if asset_re(name).fullmatch(path.name)] if folder.is_dir() else []
    if not found:
        return None
    if len(found) > 1 or found[0].is_symlink() or not found[0].is_file() or found[0].stat().st_size > FILE_LIMIT:
        st.note("artifact_refused")
        return None
    return found[0]


def receipt_attempt(receipt):
    """The attempt of this run that made the receipt, as its label says, or None."""
    try:
        label = json.loads(receipt.read_text(encoding="utf-8"))["label"]["submitted_by"]
        match = re.fullmatch(r"GitHub Actions run ([0-9]{1,20}), attempt ([0-9]{1,4})", label)
    except (OSError, ValueError, KeyError, TypeError, RecursionError):
        return None
    return int(match.group(2)) if match and match.group(1) == env("GITHUB_RUN_ID") else None


def comment_gate(st):
    """tallylock gate on the candidate receipt, in this job and without a token. It runs a second time when another
    job answered for this commit after our comment was read (post_once), because only the gate lists earlier checks."""
    data = st.load()
    if data.get("stopped") or data.get("posted") not in (None, "again"):
        return
    inp, baseline = data["inputs"], data["baseline"]
    receipt = artifact_receipt(st, inp["name"])
    if receipt is None:
        return
    made_in = receipt_attempt(receipt)
    # The check of the attempt that made this receipt did complete, whatever became of its comment job.
    verdicts = [{"run_id": run_id, "run_attempt": attempt, "verdict": verdict}
                for run_id, attempt, verdict, _ in data["earlier"]
                if (run_id, attempt, verdict) != (int(env("GITHUB_RUN_ID")), made_in, "no_answer")]
    st.path("earlier-verdicts.json").write_text(json.dumps(verdicts), encoding="utf-8")
    options = ["--comment-md", st.path("comment.md"), "--earlier-verdicts", st.path("earlier-verdicts.json")]
    steps = own_steps(data)
    context = run_context(env("GITHUB_SHA"), baseline, data, steps and steps[0][2].get("import"))
    result = gate_run(st, data["tallylock"], receipt, inp, inp["name"], baseline, data["anchor"], env("GITHUB_SHA"),
                      context, options)
    if result.returncode not in (0, 3):
        raise Stop(5, None, "TallyLock could not run the gate. See the step log.")
    name_bases(st.path("comment.md"), data["earlier"], data["pull"]["base_ref"])
    for key in uncounted(receipt, inp["lock"]):
        st.note(key)
    blocks = own_blocks(st, inp, baseline, result, data["changed"])
    st.update(verdict="blocked" if blocks or result.returncode == 3 else "pass", blocks=blocks, made_in=made_in,
              seen=said_of_runs(inp["name"], result.stdout))


def base_word(ref):
    """A base branch's name for the hidden line: at most 64 letters, digits, "_.-~" and "%XX". A longer one is cut, and
    a part of its hash tells it from others. No branch name holds "~"."""
    name = urllib.parse.quote(ref.removeprefix("refs/heads/"), safe="")
    return name if len(name) <= 64 else f"{name[:55]}~{hashlib.sha256(name.encode('ascii')).hexdigest()[:8]}"


def name_bases(path, earlier, ref):
    """A commit can be worse than one base branch and as good as another. So an earlier check of it that had another
    base branch names that one, in its line of tallylock gate's list."""
    def change(words, _):
        for run, attempt, _, base in earlier:
            if base not in (None, base_word(ref)):
                line = f"\n- run {run}, attempt {attempt}"
                words = words.replace(f"{line}: ", f"{line}, against {safe_code(urllib.parse.unquote(base))}: ", 1)
        return words
    path.write_text(reworded(path.read_text(encoding="utf-8"), change), encoding="utf-8")


def outside_code(line):
    """What a line of Markdown holds outside code spans, without backslash escapes. An open code span keeps its
    backticks."""
    out, index = [], 0
    while index < len(line):
        ticks = re.compile("`+").match(line, index)
        if ticks:
            close = next((found for found in re.compile("`+").finditer(line, ticks.end())
                          if len(found.group()) == len(ticks.group())), None)
            if close is None:
                return "".join(out) + line[index:]
            index = close.end()
        elif line[index] == "\\" and re.match(r"[!-/:-@\[-`{-~]", line[index + 1:]):
            index += 2
        else:
            out.append(line[index])
            index += 1
    return "".join(out)


def named(name):
    """The start of every first line. Only a name that somebody chose is worth the room."""
    return "### TallyLock" + (f" ({name})" if name != CHECK_INPUTS["name"] else "")


def gate_answer(text, name):
    """(the answer, "so" or "but" or "and", " for another reason" or None, what follows or None, how many new cases are
    not in the lock or None) from the first line of tallylock gate's comment, or None. Since 0.3.7 it can follow that
    the base branch was worse than the last release already, and since 0.3.8 that cases are not in the lock. Up to 0.3.4
    that line always has the name, and does not say whether the answer is the reason."""
    new = rf"{re.escape(named(name))}: ({ANSWER}?), (so|but|and) the check (?:passes|fails)( for another reason)?" + (
        r"(, (?:but|and) still worse than (?:the anchor|the older release|release [^\n]+?), as [^\n]+? already was)?"
        r"(?:, (?:but|and) ([0-9]+ new cases? (?:is|are) not in the lock))?\n")
    old = rf"{re.escape(f'### TallyLock ({name})')}: ({ANSWER}?), check (?:passed|blocked)()()()()\n"
    found = re.match(new, text) or re.match(old, text)
    return found and found.groups()


def already_worse(data, word, link):
    """The end of a first line when the base branch was worse than the last release already, from the action's facts."""
    tag, branch = (data.get("anchor") or {}).get("tag"), (data.get("baseline") or {}).get("branch")
    return f", {'and' if ', but ' in word or link == 'but' else 'but'} still worse than " + (
        f"release {safe_code(tag)}" if tag else "the older release") + f", as {safe_code(branch or '')} already was"


# The only HTML in tallylock gate's comment: one fold, with fixed words between its tags. The empty lines end each
# piece of HTML, so that GitHub reads what is around them as Markdown. The fold is the end of the text. Up to 0.3.4 it
# was a closed list of the cases that moved, in the middle, and numbers stood between its tags.
FOLD = re.compile(r"^<details><summary>(More: [a-z ,]{1,300})</summary>\n\n(.+?\n)\n</details>\n\Z", re.M | re.S)
MOVED = "[0-9]{1,6} (?:passed|needed a human) (?:less|more) often(?:, [0-9]{1,6} (?:less|more) often)?"
OLD_FOLD = re.compile(rf"^<details><summary>(?:Cases|Other cases) that moved \({MOVED}(?:; {MOVED})?\)\. One case "
                      r"alone can move by chance\.</summary>\n\n(.+?\n)\n</details>\n\n", re.M | re.S)
# The pages that a comment links to, beside the run.
CHECK_PAGE = "https://triplepasslabs.com/tallylock/verify/"
OUR_PAGES = "https://github.com/TriplePassLabs/tallylock-action/blob/v2/"
HELP_PAGE = f"{OUR_PAGES}COMMENT.md"
MAIN_PAGE = f"{OUR_PAGES}docs/BASELINES.md#a-run-of-main-without-results"
FORKS_PAGE = f"{OUR_PAGES}docs/FORKS.md"
START_PAGE = f"{OUR_PAGES}README.md#check-every-pull-request"
# A line for a file or a command that the gate prints for a person to copy. No character in it means anything outside.
FENCE = re.compile(r"^(`{3,})(?:yaml|sh)\n(?:[A-Za-z0-9 _.,:/@%+='-]+\n)+\1$", re.M)


def shown_safely(text, name):
    """A second check of the finished text, in case an escape was missed: outside code spans there is nothing that
    can mention, link or be HTML, except links to this run and to the check page, and the tags of one fold."""
    page = run_url()
    inside = FOLD.sub(r"\2", text, count=1)
    for line in FENCE.sub("", inside if inside != text else OLD_FOLD.sub(r"\1", text, count=1)).splitlines():
        rest = outside_code(line).replace(f"]({CHECK_PAGE})", "]")
        if page:
            for anchor in ("", "#artifacts"):
                rest = rest.replace(f"]({page}{anchor})", "]")
        if re.search(r"[`@<&]|\]\(|://|www\.", rest):
            return False
    return bool(gate_answer(text, name))


def safe_code(value, limit=100):
    """Text that somebody else chose, as a code span: printable ASCII, and anything else as an escape."""
    text = value if len(value) <= limit else value[:limit - 3] + "..."
    text = re.sub(r"[^ -~]", lambda match: match.group().encode("unicode_escape").decode("ascii"), text)
    fence = "`" * (max((len(run) for run in re.findall("`+", text)), default=0) + 1)
    pad = " " if text[:1] in ("`", " ", "") or text[-1:] in ("`", " ") else ""
    return f"{fence}{pad}{text}{pad}{fence}"


# The values of a policy option that let more through than its default does. Of the numbers, every higher one does.
LOOSER = {"baseline": "none", "on-no-baseline": "pass", "on-lock-change": "accept", "on-tolerance-widen": "accept",
          "on-command-change": "accept", "allow-dirty": "true"}
LOOSER_NUMBERS = ("max-failed-runs", "min-detectable", "score-tolerance")


def looser(raw, name):
    """Whether an option that is not the default makes a pull request's check weaker. A timestamp is not needed there
    anyway. With baseline: branch, a baseline that can be changed is the anchor, and using it adds a comparison."""
    if name in LOOSER_NUMBERS:
        return Decimal(raw[name]) > Decimal(POLICY_INPUTS[name])
    if name == "require-immutable-baseline":
        return raw[name] == "false" and raw["baseline"] != "branch"
    return name == "allow-unknown" or LOOSER.get(name) == raw[name]


def option_code(name, value):
    """An option as a code span, with the first characters of a digest only."""
    return safe_code(re.sub(r"(accept:[0-9a-fA-F]{8})[0-9a-fA-F]{56}", r"\1...", f"{name}: {value}"))


def chosen_options(raw):
    """(those that make the check looser, the others): every policy option that is not the default, as code spans.
    baseline: branch has its own sentence."""
    names = [name for name, default in POLICY_INPUTS.items()
             if raw[name] != default and (name, raw[name]) != ("baseline", "branch")]
    return tuple([option_code(name, raw[name]) for name in names if looser(raw, name) is wanted]
                 for wanted in (True, False))


# A workflow file is read line by line, in the form that every page of this action shows: one key on a line. Whatever
# looks different is not known, so that no comment names a wrong place or a wrong value.
YAML_LINE = re.compile(r""" *((?:- +)?)(["']?)([A-Za-z_][\w-]*)\2:(?: +(.*))?""")
YAML_VALUE = re.compile(r"""(?:'([^']*)'|"([^"\\]*)"|([^\s'"&*!|>{}\[\]%@`#,](?:[^#]|(?<! )#)*?))(?: +#.*)?""")
OWN_STEP = re.compile(r"[\w.-]+/tallylock-action(|/[a-z]+)@\S+", re.I)


def yaml_value(text):
    """A value that stands whole on its line, or None for anything else, such as an expression."""
    text = (text or "").strip()
    if not text or text.startswith("#"):
        return ""
    match = YAML_VALUE.fullmatch(text)
    value = match and next(part for part in match.groups() if part is not None)
    return None if value is None or "${{" in value else value


def action_steps(text):
    """[[kind, job, {input: value}], ...]: the steps of a workflow file, or of an action, that use this action. kind is
    "" for the check and "/comment" for the comment."""
    found = [(OWN_STEP.fullmatch(uses or ""), job, inputs) for uses, job, inputs in file_steps(text)]
    return [[own.group(1).lower(), job, inputs] for own, job, inputs in found if own]


def file_steps(text):
    """[[what it uses, job, {input: value}], ...]: every step of a workflow file, or of an action. An input is None when
    its value is not known, and so is the whole of them."""
    steps, jobs, level, job, step = [], False, None, None, None
    for line in text.splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        indent, match = len(line) - len(line.lstrip(" ")), YAML_LINE.fullmatch(line.rstrip())
        dash, key, value = match.group(1, 3, 4) if match else ("", None, None)
        if indent == 0:
            jobs, level, job, step = key in ("jobs", "runs"), None, None, None
        elif jobs and (level is None or indent <= level) and not line.lstrip().startswith("-"):
            level, job, step = indent, key, None
        elif jobs and (step is None or indent <= step["at"]):
            step = {"at": indent, "keys": indent + len(dash), "inside": None, "job": job, "uses": None, "with": {},
                    "inputs": None, "last": None} if line.lstrip().startswith("-") else None
            steps += [step] * bool(step)
        if step is None:
            continue
        column = indent + len(dash)
        if column == step["keys"]:
            step["inside"] = key
            if key == "uses":
                step["uses"] = yaml_value(value)
            elif key is None or key == "with" and yaml_value(value) != "":
                step["with"] = None
        elif step["inside"] == "with" and step["with"] is not None:
            step["inputs"] = step["inputs"] or column
            if column > step["inputs"] and step["last"]:
                step["with"][step["last"]] = None  # Its value goes on here.
            elif key is None or column != step["inputs"]:
                step["with"] = None
            else:
                step["with"][key], step["last"] = yaml_value(value), key
    return [[step["uses"], step["job"], step["with"]] for step in steps]


def alike(one, two):
    """Whether two values of an option are the same. GitHub gives 0.10 to a step as 0.1."""
    return one == two or all(re.fullmatch(r"[0-9]{1,9}(?:\.[0-9]{1,18})?", item or "") for item in (one, two)) and (
        Decimal(one) == Decimal(two))


def own_steps(data):
    """[the step of this check, this comment step] in the workflow file, or None when the file does not show both for
    certain. What it says of this step has to be what this step really got."""
    steps, inp = data.get("steps") or [], data["inputs"]
    if any(inputs is None or inputs.get("name", "") is None for _, _, inputs in steps):
        return None
    found = [step for kind in ("", "/comment") for step in steps
             if step[0] == kind and step[2].get("name", CHECK_INPUTS["name"]) == inp["name"]]
    if [kind for kind, _, _ in found] != ["", "/comment"] or not found[0][1] or found[1][1] != env("GITHUB_JOB"):
        return None
    mine = {name: found[1][2].get(name, default) for name, default in POLICY_INPUTS.items()}
    return found if all(value is None or alike(value, inp["raw"][name]) for name, value in mine.items()) else None


def option_place(data):
    """Where the options of this gate stand, for a person who edits the workflow file."""
    found = own_steps(data)
    if not found:
        return "in the step of this check and in the step of its comment"
    gates = {inputs.get("name", CHECK_INPUTS["name"]) for kind, _, inputs in data["steps"] if not kind}
    gate, (check, comment) = f"of the gate `{data['inputs']['name']}` " if len(gates) > 1 else "", [
        job for _, job, _ in found]
    jobs = f"in the jobs `{check}` and `{comment}`" if check != comment else (
        f"in the step of this check and in the step of its comment, both in the job `{check}`")
    return f"{gate}{jobs} of {safe_code(workflow_path())}"


# What the gate says in front of a line for the workflow file, since 0.3.7. It does not know the file. It knows only
# whether this step has a value for that option.
ADD_LINE = re.compile(r"\b(?:add this line|change the line with " + HELD + r" to this one):(?=\n\n" + HELD + r"\n)")


def with_place(text, data):
    """The gate's text with the place of each option that it advises. A second line with the same name would be an
    error in the file, also beside one that only writes out the default."""
    found = own_steps(data)

    def placed(match, held):
        place, name = option_place(data), re.match(r"`+yaml\n([a-z-]+): ", held[int(match.group(2))])
        # Without the file only this step is known, and the other one can be without that line.
        there = [bool(name) and name.group(1) in step[2] for step in found] if found else [bool(match.group(1)), False]
        if name and all(there):
            return f"change the line with `{name.group(1)}` {place} to this one:"
        return f"{'put this line, in place of an old one,' if any(there) else 'add this line'} under `with:` {place}:"
    return reworded(text, lambda words, held: ADD_LINE.sub(lambda match: placed(match, held), words))


def other_options(data):
    """What tells the options of the check and of this comment step apart, or nothing. The words are for a person: the
    answer here comes from this step's options, whatever the check got."""
    found, raw, theirs, mine = own_steps(data), data["inputs"]["raw"], [], []

    def policy(values):
        return {**parse_policy(values), "timestamp_optional": None}
    for name, default in POLICY_INPUTS.items() if found else ():
        value = found[0][2].get(name, default)
        try:
            if value is None or not re.fullmatch(r"[A-Za-z0-9._,:/+@-]{0,200}", value) or alike(value, raw[name]) or (
                    policy({**raw, name: value}) == policy(raw)):
                continue
        except Stop:
            continue  # No value that the check takes, or not beside the others here.
        theirs += [option_code(name, value)] * (value != default)
        mine += [option_code(name, raw[name])] * (raw[name] != default)
    said = [f"The check ran with {series(theirs)}, and this comment step did not."] if theirs else []
    said += [f"This comment step has {series(mine)}, and the check did not."] if mine else []
    said += [] if not said else ["Give both steps the same options."] if mine else [
        f"Add {'the line' if len(theirs) == 1 else 'these lines'} there too."]
    return " ".join(said)


# How the check's job ended, as GitHub says it.
ENDED = {"success": "is green", "failure": "is red", "cancelled": "was cancelled", "skipped": "was skipped"}


def ending(word, verdict, result, link="", other="", more=""):
    """What the first line says about the check. Only GitHub knows how its job ended, so this job's own answer is not
    enough to say it. "so": the answer is the reason. "but": it is not, or the two do not agree. "and" is always true.
    link, other and more: what tallylock gate wrote there itself. It counts when the check ended as this job says."""
    agree = (verdict, result) in (("pass", "success"), ("blocked", "failure"))
    if not (agree and link):
        good = "better|no clear change|a real (?:drop|rise)," if verdict == "pass" else "worse|the cost is not known"
        link = "so" if agree and re.match(good, word) else "but" if verdict == "pass" or result == "success" else "and"
        other = more = ""
    if ", but " in word:
        link = "and"
    return f"{link} this check {ENDED[result]}" + (other or "") + (more or "")


def last_words(line, verdict, result, said):
    """The first line with the last words of the gate's own: that new cases are not in the lock. They stay the last, and
    they count when the check passed and this job says so too."""
    found = said[3] if len(said) == 4 and (verdict, result) == ("pass", "success") else None
    return f"{line}, {'and' if ', but ' in line else 'but'} {found}" if found else line


def repair_first(baseline):
    """What to do when the base branch has runs, but none with usable results. No option is named here: one that lets
    this pull request pass would let every later one pass too."""
    check = linked("that check", run_page(baseline["without_results"]))
    return (f"Next: open {check}. Its log says what was wrong. When the cause is gone, choose \"Re-run all jobs\" "
            "there, and then run this check again. If this pull request is itself the repair, somebody who may bypass "
            f"the check merges it. [What else you can do]({MAIN_PAGE})")


def main_run(baseline, words, run):
    """Words about a run of the base branch, with a link to its page, or without one for no run."""
    return linked(words.format(safe_code(baseline["branch"])), run and run_page({"run": run}))


def again(data, words="", start=""):
    """Run this check again, for whoever can: the author of a pull request from a fork cannot. start: the words before
    it. words: what that gives, where it is that commit's own check again."""
    if (data.get("pull") or {}).get("fork"):
        said = "push a new commit, or ask somebody with write access to run this check again."
    else:
        said = f"run this check again{words}."
    return f"{start}{said}" if start else said[0].upper() + said[1:]


def for_fork(text, data):
    """A text of this action in which nobody is told to do what the author of a pull request from a fork cannot do."""
    return text if not (data.get("pull") or {}).get("fork") else reworded(text, lambda words, _: words.replace(
        "Run this check again", "Push a new commit, or ask somebody with write access to run this check again"))


def later_words(data):
    """What to do when a later run of the base branch gives a better comparison, as at most one sentence."""
    baseline, (what, commit, run) = data.get("baseline"), data.get("later") or (None, "", 0)
    if not what:
        return ""
    if what == "newest":
        return (f"To be compared with {main_run(baseline, 'the newest {}', run)}, bring your branch up to date (merge "
                f"{safe_code(baseline['branch'])} into it). Running this check again is not enough.")
    check, there = main_run(baseline, "The check of {} at " + commit[:8], run), " to be compared with it"
    if what == "ended":
        return f"{check} ended after this check had looked for its baseline. {again(data, there)}"
    return (f"{check} had not ended when this {data.get('place', 'comment')} was written. "
            f"{again(data, there, 'When it has ended with results, ')}")


# The gate's advice about runs without results. Where the base branch gives none either, that comes first, and to push
# or to run this check again helps nobody.
REPAIR = re.compile(r" Repair it and push again, or run the workflow again if it was an outage\.")


def also_without(data, word):
    """That the base branch itself gives no results where this pull request was tested, and what to do then. For a check
    whose own runs gave none either."""
    baseline = data.get("baseline") or {}
    empty, name = baseline.get("without_results") or {}, safe_code(baseline.get("branch") or "")
    if not empty or empty["commit"] != data.get("base"):
        return ""
    none = "no" if empty["empty"] == "no_results" and re.match("no results|no run", word) else "no usable"
    said = (main_run(baseline, "The check of {} at " + empty["commit"][:8], empty["run"])
            + f" gave {none} results either, so the cause may not be in this pull request. ")
    if env("GITHUB_EVENT_NAME") == "merge_group":
        return f"{said}When {name} is repaired, add the pull request to the queue again."
    newer = (data.get("later") or [""])[0] == "newest"
    start = f"A newer check of {name} has results: bring" if newer else (
        f"If {name} is broken, it has to be repaired first. Then bring")
    return (f"{said}{start} your branch up to date (merge {name} into it). Running this check again would only test "
            f"the old {name} again.")


# Why a job stopped by itself before it had anything to compare. A check leaves the word in an artifact of its own, and
# here is the sentence. "option" and "lock" have more words.
STOPPED = {
    "option": "one of its options has a value that it does not take, or does not go with another one. {log} names it.",
    "lock": "it could not read its lock file. {log} says more.",
    "shallow_clone": "it needs the whole history. Give the step `actions/checkout` in its job `fetch-depth: 0`.",
    "checkout_mismatch": "its job had checked out another commit than the one that is tested. Without `ref:`, the "
                         "step `actions/checkout` takes the right one.",
    "candidate_dirty": "something in its job had changed files that git tracks, so its runs would not be those of this "
                       "commit. {log} names them.",
    "permission": "GitHub did not let it read workflow runs. It needs `permissions:` with `actions: read`, as "
                  f"[the README]({START_PAGE}) shows.",
    "install": "TallyLock could not be installed. That can be an outage. Run this check again. {log} says more.",
    "github": "it could not read from GitHub. That can be an outage. Run this check again. {log} says more.",
    "attempts": "this commit has as many recorded runs as `max-attempts` allows. Push a new commit, or raise "
                "`max-attempts`.",
}
WHY_FILE = "why.txt"
# What can stand between the quotes of a command that people paste into a shell, as tallylock gate has it.
PASTED = re.compile(r"(?!.*: )(?!.*\.\./)[A-Za-z0-9_.+:=@%][A-Za-z0-9 _./+:=@%-]{0,199}")


def why_stopped(name, token):
    """The word that the check of this attempt left when it stopped by itself, or None. The code of a pull request can
    write anything there, so only a key of STOPPED counts, and all that comes of it is a sentence."""
    run_id, label = env("GITHUB_RUN_ID"), f"tallylock-{name}-stopped"
    try:
        listed = api_or_missing(f"actions/runs/{run_id}/artifacts?name={label}&per_page=100", token) or {}
        found = [item for item in listed.get("artifacts") or [] if item.get("name") == label
                 and type(item.get("id")) is int and item.get("size_in_bytes") in range(4096)
                 and str((item.get("workflow_run") or {}).get("id")) == run_id and TIME_RE.fullmatch(made_at(item))]
        now = found and api_or_missing(f"actions/runs/{run_id}/attempts/{env('GITHUB_RUN_ATTEMPT')}", token) or {}
        newest = max(found, key=made_at, default=None)
        if not newest or made_at(newest) < str(now.get("run_started_at") or "x"):
            return None
        result = gh(["api", f"repos/{env('GITHUB_REPOSITORY')}/actions/artifacts/{newest['id']}/zip"], token)
        with zipfile.ZipFile(io.BytesIO(result.stdout)) as archive:
            word = archive.read(WHY_FILE).decode("ascii") if archive.getinfo(WHY_FILE).file_size < 100 else ""
    except (Stop, zipfile.BadZipFile, zlib.error, EOFError, NotImplementedError, RuntimeError, ValueError, OSError,
            KeyError):
        return None
    return word if word in STOPPED else None


def check_step(data):
    """The options of this check in the workflow file, or None where nobody can tell which step that is. A value that
    the file does not show is None."""
    found = [inputs for kind, _, inputs in data.get("steps") or [] if not kind and (
        inputs is None or inputs.get("name", CHECK_INPUTS["name"]) in (None, data["inputs"]["name"]))]
    return found[0] if len(found) == 1 else None


def wrong_option(data):
    """What the check says of its options, found out again from the workflow file, or None. Every value has to be known
    for that."""
    step = check_step(data)
    try:
        if step is not None and None not in step.values():
            check_inputs({**CHECK_INPUTS, **step})
    except Stop as stop:
        return stop.message
    return None


def lock_words(data):
    """What to do about a lock that is not at its path, or None when nothing is wrong there in the tested commit."""
    what, path = data.get("lock_place") or (None, "")
    said = {"outside": "`lock:` points outside this repository.",
            "link": f"{safe_code(path)} is a link, and TallyLock does not follow links.",
            "deleted": f"This pull request deletes the lock file {safe_code(path)}. Put it back."}.get(what)
    if what != "none":
        return said
    said = (f"There is no file {safe_code(path)} at the tested commit. If the lock has another name, correct `lock:` "
            "in the workflow file. If there is none yet, ")
    profile, _, results = ((check_step(data) or {}).get("import") or "").partition(":")
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,63}", profile) or not PASTED.fullmatch(results) or not PASTED.fullmatch(
            path) or not path.endswith(".json"):
        return f"{said}[write one]({START_PAGE})."
    inp = data["inputs"]
    return "\n\n".join([
        f"{said}run your eval once, write a lock with these commands, and commit it in this pull request:",
        f"```sh\npipx install --force 'tallylock=={inp['version']}'\ntallylock lock new --profile '{profile}' "
        f"--cases-from '{results}' --name '{inp['name']}' --out '{path}'\n```",
        "Without pipx, `uv tool install` works as well, or `pip install` in a virtual environment."])


def stopped_words(data):
    """Why there is nothing to compare: the check stopped by itself, or else this job did, or nobody knows it here."""
    log, why, more = data.get("log") or run_url(), data.get("check_why"), None
    if why:
        start = "The check stopped before it ran your eval"
        wrong, more = wrong_option(data) if why == "option" else None, lock_words(data) if why == "lock" else None
    elif data.get("code"):
        start, why, log = "The job that writes this comment stopped", data.get("why"), run_url()
        wrong = data["said"] if why == "option" else None
        if why not in ("option", "permission", "install", "github"):
            return "The comment job could not decide. See its log."
    else:
        return ("The check left no receipt file for this commit, so there is nothing to compare. Open "
                f"{linked('the log of this check', log)}.")
    if more:
        return f"{start}. {more}"
    return f"{start}, because one of its options is wrong: {safe_code(wrong, 400)}" if wrong else (
        f"{start}: {STOPPED[why].format(log=linked('Its log', log))}")


def other_words(data):
    """That the check's report names another baseline than this comment has, or nothing."""
    run, known, gone = data.get("other") or (None, False, False)
    if not data.get("other"):
        return ""
    same = known and run == data["baseline"].get("run")
    named = main_run(data["baseline"], f"{'this' if same else 'another'} run of {{}}", run)
    return "The check's own report " + (
        "says that it had no baseline." if not run else "names another baseline." if not known and not gone else
        "names a run as its baseline that GitHub does not have." if not known else
        f"names {'another attempt of ' * same}{named} as its baseline"
        f"{', and that one has no receipt file any more' * gone}.")


def answer_text(st, data):
    """(verdict, word, text, by_gate): this job's answer, and whether its text is the gate's own. The action writes the
    first line, the warnings right under it and the end, because tallylock gate cannot know what limits the answer."""
    inp, pull, baseline, changed = data["inputs"], data["pull"], data.get("baseline") or {}, data.get("changed") or []
    name, verdict, path = inp["name"], data.get("verdict"), st.path("comment.md")
    base, blocks = safe_code(pull["base_ref"].removeprefix("refs/heads/")), data.get("blocks") or []
    noted = [key for key in data.get("notes", []) if key not in OLDER_NOTES or not knows(data, 0, 3, 7)]
    ran, by_gate, said, own, repair, gone, late, also = False, False, (), False, False, False, [], ""
    # What to do about another baseline is said once: by the sentence about a later run, when there is one.
    other, advice = other_words(data), "" if data.get("later") else f" {again(data)}"
    if data.get("stopped"):
        verdict, word = "blocked", "not compared"
        body = f"- Fails the check: {SENTENCES[data['stopped']]}"
    elif verdict is None or data.get("code"):
        verdict, word, body = "error", "no answer", stopped_words(data)
    else:
        ran, text = True, path.read_text(encoding="utf-8")
        body, first = text.partition("\n")[2], gate_answer(text, name)
        word, *said = first or ("not compared",)
        # The first thing to repair is this pull request's own eval. A reason that the action adds comes after that, or
        # it means that nothing was compared.
        own = "no_results" in blocks or without_own_results(word)
        repair, gone = blocks[:1] == ["branch_without_results"] and not own, "baseline_gone" in blocks and not own
        # With a sentence about a later run it is said already what to do, and the gate says the rest about the lock.
        fails = lock_fails(body) if data.get("later") and "baseline_old_lock" in blocks else None
        told, body = ["baseline_gone"] + ["baseline_old_lock"] * bool(fails), fails or body
        lines = [repair_first(baseline)] if repair else [
            f"- Fails the check: {SENTENCES[code]}" for code in blocks if code not in told]
        if without_own_results(word):
            also = also_without(data, word)
            lines, late = [], [] if also else lines
        elif gone:
            word, lines, other = "not compared", [
                f"{main_run(baseline, 'The run of {}', data['other'][0])} that this check was compared with has no "
                f"receipt file any more. {again(data)}"], ""
        elif blocks:
            word, said = "not compared", ("so",)
        elif baseline.get("reason") and word.startswith("nothing to compare"):
            word, said = "not compared", ("but",)
        by_gate = shown_safely(text, name) and len(text.encode("utf-8")) <= GATE_TEXT_LIMIT
        body = with_place(with_log(with_reason(with_comparison(with_renewal(with_seen(body, data), data), data), data),
                                   data, data.get("log") or run_url() or ""), data) if by_gate else (
            "The details were left out, because they are too long or not safe to show in a comment. The job summary of "
            "the check has them.")
        body = "\n\n".join([*lines, said_once(without_advice(body, blocks), changed).strip("\n")])
    if data.get("stopped"):
        said = ("so",)
    seen = data
    if len(said) == 4 and said[2]:
        # What the last run of the base branch said of itself is no news beside that.
        said = (*said[:2], already_worse(data, word, said[0]), said[3])
        seen = {**data, "baseline": {**baseline, "state": "fine", "since": []}}
    if not compared(word):
        data = {**data, "test": [], "named": []}
    result, passed = inp["check_result"], inp["check_result"] == "success"
    first, second = first_looks(data, "below " if passed and by_gate else "")
    shown, alone = f"{base} has no usable results" if repair else word, repair or gone or bool(NO_NUMBERS.match(word))
    line = f"{named(name)}: {shown}, {ending(word, verdict, result, *said[:3])}" if not gone else (
        f"{named(name)}: this check {ENDED[result]}, but its comparison cannot be shown here")
    top = [line] if alone else [*headline(line, word, seen, passed), *first, *(second if passed else [])]
    top[0] = last_words(top[0], verdict, result, said)
    apart = other_options(data) if ran else ""
    if verdict == "pass" and not passed:
        verdict = "blocked"
        top.append(f"GitHub says that the check job ended as {result}" + (
            f". {other}{advice}" if other and not apart else ", and this comparison does not show why. "
            f"{apart or 'Open ' + linked('the log of this check', data.get('log') or run_url()) + '.'}"))
        apart, other = "", other if apart else ""
    elif verdict == "blocked" and passed and not gone:
        top.append("The check job passed, but the same comparison, made again outside the job that ran this pull "
                   f"request's code, does not. "
                   f"{apart or other and other + advice or 'Find out why before you merge.'}")
        apart, other = "", other if apart else ""
    facts = [f"Tested on top of {base} at {data['base'][:8]}."] if data.get("base") else []
    facts += [baseline_run(baseline)] if baseline.get("kind") == "branch" else []
    made_in = data.get("made_in")
    if made_in and made_in != int(env("GITHUB_RUN_ATTEMPT")):
        facts.append(f"The receipt is from attempt {made_in} of this run.")
    loose, others = chosen_options(inp["raw"])
    if others:
        facts.append(f"Options that are not the default: {', '.join(others)}.")
    details = [" ".join(facts), other, *(NOTES[key] for key in FOLD_NOTES if key in noted), *empty_releases(data),
               *other_hub(data)]
    (top if (verdict == "blocked" or baseline.get("kind") == "branch_missing") and not own else details).extend(
        passed_over(baseline))
    (top if compared(word) and word != "worse" else details).append(got_worse(baseline))
    (details if own or passed and verdict == "pass" else top).append("" if also else later_words(data))
    fold, title = FOLD.search(f"{body}\n"), "More: the commits, the baseline and the options"
    if fold:
        body, title = body[:fold.start()].rstrip("\n"), fold.group(1)
        details.insert(0, fold.group(2).strip("\n"))
    late += first + second if alone else [] if passed else second
    if late or also:
        # A red answer first says what is wrong and what to do next, and a first one what there is.
        start, step, rest = body.partition("\n\nNext: ")
        step, _, rest = rest.partition("\n\n") if step else ("", "", "")
        step = REPAIR.sub("", step) if also else step
        body = "\n\n".join(filter(None, [start, also, f"Next: {step}" * bool(step), *late, rest]))
    details = [f"<details><summary>{title}</summary>", *filter(None, details), "</details>"]
    end = [f"This is for commit {pull['head'][:8]}, as it would be after the merge into {base}."]
    if ran:
        end += ["The check ran this pull request's own code, so it cannot tell whether the eval itself got easier.",
                named_changes(data)]
    end.append(f"[What does this comment mean?]({HELP_PAGE})")
    parts = [*top, body, *(NOTES[key] for key in COMMENT_NOTES if key in noted and not (
                 own and key == "branch_not_found")),
             *(details if ran and len(details) > 2 else []), apart,
             f"Looser than the default: {', '.join(loose)}." if loose else "", " ".join(filter(None, end))]
    return verdict, word, for_fork("\n\n".join(filter(None, parts)), data) + "\n", by_gate


def marker(name):
    return f"<!-- tallylock-action comment: {name} -->"


MARKER_RE = re.compile(marker("([a-z0-9][a-z0-9-]{0,31})"))


def first_line(body):
    return body.split("\n", 1)[0].rstrip("\r")


def read_answers(body):
    """The hidden second line of our own comment: how many answers were dropped and how many of those had blocked,
    whether somebody else ever edited the comment, and the answers, oldest first. A line that cannot be read counts as
    edited. Each answer ends with its base branch from the third line, or None when that has none."""
    second, third = [*(body or "").replace("\r", "").split("\n"), "", ""][1:3]
    match, named = STATE_RE.fullmatch(second), BASES_RE.fullmatch(third)
    if not match:
        return {"dropped": (0, 0), "edited": body is not None, "answers": []}
    found = [ANSWER_RE.fullmatch(item) for item in match.group(4).split("; ")[1:]]
    bases = [BASE_RE.fullmatch(item) for item in named.group(1).split("; ")] if named else []
    bases = {(int(item.group(1)), int(item.group(2))): item.group(3) for item in bases if item}
    answers = [(int(item.group(1)), int(item.group(2)), *item.group(3, 4, 5)) for item in found if item]
    return {"dropped": (int(match.group(1)), int(match.group(2))), "edited": match.group(3) == "1" or None in found,
            "answers": [(*item, bases.get(item[:2])) for item in answers]}


def owner_of(body):
    """The workflow file whose check writes this comment, from the hidden third line. None: up to v2.1.5 none is there,
    and those versions pass over it."""
    named = BASES_RE.fullmatch([*body.replace("\r", "").split("\n"), "", ""][2])
    found = [OWNER_RE.fullmatch(item) for item in named.group(1).split("; ")] if named else []
    found = [urllib.parse.unquote(item.group(1)) for item in found if item]
    return next(filter(FLOW_FILE.fullmatch, found), None)


def earlier_checks(body, commit):
    """[[run, attempt, verdict, base branch or None], ...]: the earlier checks of this commit, at most 100, with the
    verdicts of tallylock gate. An attempt of this run that left nothing in our comment is one without an answer too."""
    run, attempt = int(env("GITHUB_RUN_ID")), int(env("GITHUB_RUN_ATTEMPT"))
    found = {item[:2]: ("no_answer" if item[3] == "error" else item[3], item[5]) for item in
             read_answers(body)["answers"] if item[2] == commit and item[:2] != (run, attempt)}
    for number in range(max(1, attempt - ANSWERS_KEPT + len(found)), attempt):
        found.setdefault((run, number), ("no_answer", None))
    return [[*key, *said] for key, said in sorted(found.items())]


def compose(name, text, answer, body, edited):
    """The whole comment. body is our comment as it stands, or None."""
    state = read_answers(body)
    dropped, edited = state["dropped"], edited or state["edited"]
    answers = [item for item in state["answers"] if item[:2] != answer[:2]]
    while len(answers) >= ANSWERS_KEPT:
        gone = next((item for item in answers if item[3] == "pass"), answers[0])
        answers.remove(gone)
        dropped = (dropped[0] + 1, dropped[1] + (gone[3] == "blocked"))
    listed = "".join(f"; {run}.{attempt} {commit} {verdict} {word}"
                     for run, attempt, commit, verdict, word, _ in [*answers, answer])
    bases = [f"{run}.{attempt} {base}" for run, attempt, _, _, _, base in [*answers, answer] if base]
    owner = [f"workflow {urllib.parse.quote(workflow_path(), safe='')}"] if workflow_path() else []
    head = (f"{marker(name)}\n<!-- tallylock-action answers: dropped={dropped[0]}.{dropped[1]} edited={int(edited)}"
            f"{listed} -->\n")
    # An attempt that left nothing in this comment counts too, so the number fits the list that the gate writes.
    before = [item[3] for item in answers if item[2] != answer[2]] + [
        verdict for _, _, verdict, _ in earlier_checks(head, answer[2])]
    text += other_answers(before, dropped, edited)
    for third in [bases + owner] + [owner] * bool(owner):
        whole = f"{head}<!-- tallylock-action bases: {'; '.join(third)} -->\n{text}"
        if len(whole.encode("utf-8")) <= COMMENT_LIMIT:
            return whole
    return head + text


def counted(count, noun):
    return f"{count} {noun}{'' if count == 1 else 's'}"


def colours(verdicts):
    """How many checks there were and what became of them, such as "3, and 2 were red. 1 gave no answer.\""""
    total, red, green = len(verdicts), verdicts.count("blocked"), verdicts.count("pass")
    many, colour = (red, "red") if red else (green, "green")
    if not many:
        return f"{total}, and " + {1: "it gave no answer.", 2: "neither gave an answer."}.get(
            total, "none gave an answer.")
    who = {1: "it was", 2: "both were"}.get(total, "all were") if many == total else (
        f"{many} {'was' if many == 1 else 'were'}")
    return f"{total}, and {who} {colour}." + f" {total - red - green} gave no answer." * (red + green < total)


def other_answers(before, dropped, edited):
    """What tallylock gate cannot know: every earlier check of the pull request, so that a new commit hides no red one.
    before: their verdicts. dropped: how many more there were, and how many of those were red."""
    parts = []
    if before:
        parts.append(f"Earlier checks of this pull request: {colours(before)}")
    if dropped[0]:
        red = "none was" if not dropped[1] else f"{dropped[1]} {'was' if dropped[1] == 1 else 'were'}"
        parts.append(f"Older checks that this comment no longer holds: {dropped[0]}, and {red} red.")
    if edited:
        parts.append("Somebody else edited this comment, so earlier answers may be missing or changed.")
    return "".join(f"\n{part}\n" for part in parts)


def comment_call(st, token, method, path, *flags, body=None):
    """One API call: its JSON value, or None when it failed. Never retried here: comment_post starts over from a new
    list instead, so a create whose answer was lost is not repeated."""
    args = ["api", *flags, "-X", method, f"repos/{env('GITHUB_REPOSITORY')}/{path}"]
    if body is not None:
        st.path("body.json").write_text(json.dumps({"body": body}), encoding="utf-8")
        args += ["--input", st.path("body.json")]
    result = gh(args, token, read=False)
    if result.returncode == 0:
        try:
            return json.loads(result.stdout.decode("utf-8")) if result.stdout.strip() else {}
        except ValueError:
            return None
    text = result.stderr.decode("utf-8", "replace")
    sys.stderr.write(text[-2000:] + "\n")
    if ("HTTP 403" in text or "HTTP 401" in text) and "rate limit" not in text:
        raise Stop(2, None, "GitHub refused the comment. The comment job needs permissions: pull-requests: write, and "
                            "a locked conversation takes no comment. The answer is in the job summary.")
    return None


def own_comments(pages, name, token):
    """(our comments, those that nobody writes any more, the other workflow files whose check writes comments of this
    name), the oldest comment first. A comment is written by github-actions[bot], a login no person can have, and starts
    with exactly the marker of its gate. It belongs to the workflow file that it names. Without one of this file, one
    without a file is ours, because it is from an older version. Without that too it is the oldest of a file that has no
    such check any more at the tested commit, for certain: the file or its check has another name now. When such a
    comment says already that it is out of date, only its own file takes it again. A comment of this file with a name
    that its checks had before is one that nobody writes any more."""
    every = sorted((item for page in pages if isinstance(page, list) for item in page if isinstance(item, dict)
                    and type(item.get("id")) is int and isinstance(item.get("body"), str)
                    and isinstance(item.get("user"), dict) and item["user"].get("login") == BOT_NAME
                    and item["user"].get("type") == "Bot" and MARKER_RE.fullmatch(first_line(item["body"]))),
                   key=lambda item: item["id"])
    whose, mine = {item["id"]: (owner_of(item["body"]), name_of(item["body"])) for item in every}, workflow_path()
    # This name in another file, and another name in this one.
    kinds = {(path, word): own_kinds(path, word, lambda path: content_at(path, env("GITHUB_SHA"), token, False))
             for path, word in {*whose.values()} if path and (path == mine) != (word == name)}
    left = [item for item in every if not kinds.get(whose[item["id"]], {None}) & {"", "/comment", None}
            and not out_of_date(item["body"])]
    ours = [item for item in every if whose[item["id"]] == (mine, name)] or [
        item for item in every if whose[item["id"]] == (None, name)] or [
        item for item in left if whose[item["id"]][1] == name][:1]
    return ours, [item for item in left if item not in ours], sorted(
        path for (path, word), found in kinds.items() if word == name and "" in found)


def name_of(body):
    """The name of the check that a comment belongs to."""
    return MARKER_RE.fullmatch(first_line(body)).group(1)


def outdated(name):
    """The first line of a comment that nobody writes any more."""
    return f"{named(name)}: this comment is out of date"


def out_of_date(body):
    """Whether a comment says that already."""
    return body.replace("\r", "").split("\n")[3:4] == [outdated(name_of(body))]


def retired(body, edited):
    """The new text of such a comment, so that nobody reads its old answer. The answers that it holds stay in its hidden
    lines, and their colours in sight: a new name for a check hides no red one."""
    first, second, third = body.replace("\r", "").split("\n")[:3]
    state, file, name = read_answers(body), posixpath.basename(owner_of(body)), name_of(body)
    if edited:
        second = second.replace(" edited=0", " edited=1", 1)
    text = (f"{first}\n{second}\n{third}\n{outdated(name)}\n\n{safe_code(file)} has no check with the name "
            f"{safe_code(name)} any more. The newest answers stand in the other comments.\n")
    return text + other_answers([item[3] for item in state["answers"]], state["dropped"], edited or state["edited"])


def retire(st, token, left):
    """Write that text into these comments. One that changed since they were listed waits for the next check, and so
    does one that cannot be written now: the answer of this check is posted already."""
    for item in left:
        body = retired(item["body"], edited_by_other(token, item))
        path = f"issues/comments/{item['id']}"
        if (comment_call(st, token, "GET", path) or {}).get("body") == item["body"]:
            comment_call(st, token, "PATCH", path, body=body)


# An action or a workflow of another repository. It can hold any step, but GitHub's own hold none of ours.
ELSEWHERE = re.compile(r"""\buses["']?\s*:\s*["']?(?!\./|docker://|(?:actions|github)/)[^\s"'#,{}]""", re.I)


def own_kinds(path, name, read):
    """The kinds of the steps of this name (see action_steps) in a workflow file, or in an action or a workflow of this
    repository that it uses. None is among them when there can be more: something of another repository, a name that
    the file does not show, or a file that cannot be read. read gives a file, or None where there is none."""
    queue, seen, kinds = [path], set(), set()
    while queue:
        path = posixpath.normpath(queue.pop(0))
        if path in seen:
            continue
        seen.add(path)
        if path.startswith("..") or len(seen) > HUB_READS:
            return {*kinds, None}
        try:
            text = COMMENT_LINE.sub("", (read(path) or b"").decode("utf-8", "replace"))
        except Stop:
            return {*kinds, None}
        steps = action_steps(text)
        said = [(kind, step_name(inputs)) for kind, _, inputs in steps]
        kinds |= {kind for kind, value in said if value == name}
        # Each use of something elsewhere has to be a step of ours that was read. In this check's own file it can be one
        # whose inputs are all known and do not hold this name, too: astral-sh/setup-uv is no check.
        aside = [uses for uses, _, inputs in file_steps(text) if uses and path == workflow_path()
                 and ELSEWHERE.match(f"uses: {uses}") and not OWN_STEP.fullmatch(uses)
                 and inputs is not None and not any(value is None or name in value for value in inputs.values())]
        if len(ELSEWHERE.findall(text)) != len(steps) + len(aside) or None in [value for _, value in said]:
            kinds.add(None)
        for used in USES_HERE.findall(text):
            queue += [used] if used.endswith((".yml", ".yaml")) else [f"{used}/action.yml", f"{used}/action.yaml"]
    return kinds


def post_once(st, token, name, pull, answer, text, listed, others=()):
    """One try: ("moved", None), ("posted", comment, those that nobody writes any more), ("again", earlier checks) when
    the text lists other earlier checks than our comment holds by now, or None to try again. listed is None when the
    gate did not write the text. others: the workflow files with a check of the same name that are known already."""
    now = comment_call(st, token, "GET", f"pulls/{pull['number']}")
    if now is None:
        return None
    if ((now.get("head") or {}).get("sha") != pull["head"]
            or f"refs/heads/{(now.get('base') or {}).get('ref')}" != pull["base_ref"]):
        return "moved", None
    listing = f"issues/{pull['number']}/comments"
    pages = comment_call(st, token, "GET", f"{listing}?per_page=100", "--paginate", "--slurp")
    if pages is None:
        return None
    own, left, there = own_comments(pages, name, token)
    before = own[0]["body"] if own else None
    if listed is not None and earlier_checks(before, pull["head"]) != listed:
        return "again", earlier_checks(before, pull["head"])
    body = compose(name, same_name(text, name, {*others, *there}, answer[3]), answer, before,
                   bool(own) and edited_by_other(token, own[0]))
    if own and own[0]["body"].replace("\r", "").strip() == body.strip():
        return "posted", own[0], left
    if own:
        # Another job may have added its answer since the list was read. Writing now would lose it.
        last = comment_call(st, token, "GET", f"issues/comments/{own[0]['id']}")
        if last is None or last.get("body") != before:
            return None
        written = comment_call(st, token, "PATCH", f"issues/comments/{own[0]['id']}", body=body)
    else:
        written = comment_call(st, token, "POST", listing, body=body)
    if not written:
        return None
    if not own_comments([[written]], name, token)[0]:
        if not own:
            comment_call(st, token, "DELETE", f"issues/comments/{int(written['id'])}")
        raise Stop(2, None, "comment needs the job's own GITHUB_TOKEN: with another token it could not find its "
                            "comment again.")
    pages = comment_call(st, token, "GET", f"{listing}?per_page=100", "--paginate", "--slurp")
    if pages is None:
        return None
    # The list may not have the one just written yet.
    found, left, _ = own_comments([[written], *pages], name, token)
    if not found:
        # The check of another file has taken over the same comment in between. So this one starts over.
        return None
    after = {item["id"]: item for item in found}
    oldest = after[min(after)]
    if oldest["id"] != written["id"]:
        # Another job of this pull request created one at the same time: keep the older, and add this answer to it.
        if not own:
            comment_call(st, token, "DELETE", f"issues/comments/{written['id']}")
        return None
    # A comment without the line of the base branches holds this answer too.
    return ("posted", oldest, left) if answer[:5] in [
        item[:5] for item in read_answers(oldest["body"])["answers"]] else None


def same_name(text, name, others, verdict):
    """The answer with a line about other workflow files whose check has the same name, before its last paragraph.
    Without an answer the line comes first: the commands of such a comment would write that name into a lock."""
    if not others:
        return text
    files = series([safe_code(posixpath.basename(path)) for path in sorted([*others, workflow_path() or ""]) if path])
    parts, count = text.rstrip("\n").split("\n\n"), "Two" if len(others) == 1 else len(others) + 1
    parts.insert(1 if verdict == "error" else -1, (
        f"{count} workflow files use the name {safe_code(name)} for a TallyLock check: {files}. Give each a name of "
        "its own: the input `name`, in the step of the check and in the step of its comment."))
    return "\n\n".join(parts) + "\n"


EDITOR_QUERY = "query($id:ID!){node(id:$id){... on IssueComment{editor{__typename login}}}}"


def edited_by_other(token, comment):
    """Whether the last edit of our comment was somebody else's. Our own next edit hides it, so the answer is kept in
    the comment. When GitHub does not say, that is not held against anybody."""
    result = gh(["api", "graphql", "-f", f"query={EDITOR_QUERY}", "-f", f"id={comment.get('node_id')}"], token,
                read=False)
    try:
        editor = json.loads(result.stdout.decode("utf-8"))["data"]["node"]["editor"]
    except (ValueError, KeyError, TypeError):
        print("Who edited the comment last could not be read.", flush=True)
        return False
    return editor is not None and (editor.get("__typename"), str(editor.get("login")).removesuffix("[bot]")) != (
        "Bot", "github-actions")


def comment_post(st):
    data = st.load()
    if "pull" not in data or data.get("posted") not in (None, "again"):
        return
    pull, name = data["pull"], data["inputs"]["name"]
    text = st.path("comment.md").read_text(encoding="utf-8") if st.path("comment.md").is_file() else ""
    if LOG.search(text) or not text or data["inputs"]["check_result"] == "failure":
        data["log"] = check_log(env("TL_TOKEN"))
    if data["inputs"]["check_result"] == "failure" and data.get("verdict") is None and not data.get("stopped"):
        data["check_why"] = why_stopped(name, env("TL_TOKEN"))
        if data["check_why"] and "steps" not in data:
            data["steps"] = workflow_steps(env("GITHUB_SHA"), env("TL_TOKEN"))
    verdict, word, text, by_gate = answer_text(st, data)
    others = data.get("namesakes") or []
    st.path("answer.md").write_text(same_name(text, name, others, verdict), encoding="utf-8")
    st.update(answer=[verdict, word])
    if pull["fork"]:
        st.update(posted="fork")
        return
    answer = (int(env("GITHUB_RUN_ID")), int(env("GITHUB_RUN_ATTEMPT")), pull["head"], verdict,
              re.sub(r"[^a-z]+", "-", word)[:24].strip("-"), base_word(pull["base_ref"]))
    for wait in (5, 15, None):
        done = post_once(st, env("TL_TOKEN"), name, pull, answer, text, data["earlier"] if by_gate else None, others)
        if done and done[0] == "again":
            if data.get("posted") == "again":
                raise Stop(5, None, "Other jobs of this pull request keep changing the comment. Give the comment job "
                                    "the concurrency group of the README's workflow, then run it again.")
            st.update(posted="again", earlier=done[1])
            return
        if done:
            url = done[1].get("html_url") if done[1] else None
            good = isinstance(url, str) and re.fullmatch(r"https://[A-Za-z0-9._/#-]{1,500}", url)
            st.update(posted=done[0], url=url if good else "")
            if done[0] == "posted":
                retire(st, env("TL_TOKEN"), done[2])
            return
        if wait is not None:
            time.sleep(wait)
    raise Stop(5, None, "The comment could not be written in three tries. The answer is in the job summary.")


POSTED = {"fork": "This pull request comes from a fork, so this job's token can only read, and the answer is here "
                  "instead of in a comment.",
          "moved": "The pull request has another head commit or another base branch than the one checked here, so its "
                   "comment stays as it is.",
          "posted": "The same answer is in the pull request's comment."}


def comment_outputs(st):
    data = st.load()
    if data.get("idle"):
        append_summary("A merge queue commit belongs to no single pull request, so there is no comment to write.\n")
    path = st.path("answer.md")
    if path.is_file():
        append_summary(path.read_text(encoding="utf-8") + "\n"
                       + POSTED.get(data.get("posted"), "The comment could not be written. See the step log.") + "\n")
    set_outputs({"verdict": (data.get("answer") or ["error"])[0], "comment-url": data.get("url") or ""})
    return int(data.get("code", 0))


PHASES = {
    "check": {"pre": check_pre, "checkout": check_checkout, "clean": check_clean, "install": check_install,
              "baseline": check_baseline, "restore": check_restore, "record": check_record,
              "timestamp": check_timestamp, "export": check_export, "verify": check_verify, "look": check_look,
              "gate": check_gate,
              "annotate": check_annotate, "summary": check_summary, "paths": check_paths,
              "outputs": check_outputs},
    "store": {"pre": store_pre, "merge": store_merge, "outputs": store_outputs},
    "attach": {"pre": attach_pre, "recheck": attach_recheck, "sign": attach_sign, "release": attach_release,
               "outputs": attach_outputs},
    "comment": {"pre": comment_pre, "install": comment_install, "resolve": comment_resolve, "gate": comment_gate,
                "post": comment_post, "outputs": comment_outputs},
}
# Phases that print annotations or must see the token mask before commands pause.
LOUD = {"annotate"}
TOKEN_PHASES = {("check", "baseline"), ("check", "restore"), ("check", "look"), ("store", "merge"),
                ("attach", "recheck"), ("attach", "sign"), ("attach", "release"), ("comment", "resolve"),
                ("comment", "post")}
# Check phases after the eval: the TallyLock install must be the one recorded before it ran.
AFTER_EVAL = {"timestamp", "export", "verify", "look", "gate", "paths"}


def main(argv):
    if len(argv) != 3 or argv[1] not in PHASES or argv[2] not in PHASES[argv[1]]:
        print("usage: tallylock_action.py check|store|attach|comment PHASE", file=sys.stderr)
        return 2
    kind, phase = argv[1], argv[2]
    os.environ["PYTHONDONTWRITEBYTECODE"] = "1"
    try:
        st = State(kind)
        if phase == "pre":
            prepare_state(st)
        else:
            load_tools(st)
    except Stop as stop:
        annotate("error", stop.message)
        return stop.code
    if (kind, phase) in TOKEN_PHASES:
        mask_token(env("TL_TOKEN"))
    if phase not in LOUD:
        QUIET.begin()
    try:
        data = st.load()
        if kind == "check" and phase in AFTER_EVAL and (phase != "paths" or any(
                key in data for key in ("tallylock", "venv_digest", "plan_id"))):
            # Fail closed: a missing record is treated as a changed install, never as nothing to check.
            if not (data.get("venv_digest") and data.get("tallylock")) or tree_digest(
                    Path(data["tallylock"]).parent.parent) != data["venv_digest"]:
                raise Stop(5, None, "The TallyLock install changed after the eval ran, so the check stopped.")
        if data.get("idle") and phase != "outputs":
            return 0
        code = PHASES[kind][phase](st)
        return code if isinstance(code, int) else 0
    except Stop as stop:
        QUIET.end()
        st.fail(stop.code, stop.reason, stop.message, stop.why)
        if stop.message:
            annotate("error", stop.message)
        return stop.code
    except Exception:  # an unexpected failure is an operational error (5), with its traceback in the log
        traceback.print_exc()
        QUIET.end()
        st.fail(5, None)
        annotate("error", "The action failed unexpectedly. See the step log.")
        return 5
    finally:
        QUIET.end()


if __name__ == "__main__":
    sys.exit(main(sys.argv))
