"""TallyLock release check: the steps of action.yml, store/action.yml and attach/action.yml.

Each composite step runs one phase: python3 -I tallylock_action.py check|store|attach PHASE.
Inputs arrive as TL_* environment variables set from `inputs` in each step's `env:` block, never written
into a script. State passes between the steps of one action through files under RUNNER_TEMP. Whatever a
command prints runs between ::stop-commands:: markers, so it can never become a workflow command, and
annotations come only from the fixed sentences below. Standard library only: it runs on the runner's python3.
"""
import base64
import hashlib
import io
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import tarfile
import time
import urllib.parse
import traceback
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
GATE_FORMAT = "tallylock.release-gate.v1"
# tallylock gate's own verdict heading and first trust sentence, for a report the action blocks after a pass.
PASS_HEADING = "## TallyLock release check: passed."
BLOCKED_HEADING = "## TallyLock release check: blocked."
PASS_TRUST = ("This check compared the claims in two receipt files under the locked rules: none of the gated claims "
              "of this release's recorded runs was worse than the baseline's, by the baseline's tolerance.")
BLOCKED_TRUST = ("This check compared the claims in two receipt files under the locked rules: at least one gated "
                 "claim was worse than the baseline's, could not be compared, or the check did not complete.")
STAMPED = ("stamped", "partial")

# Inputs of the check (action.yml) and their defaults. test/static_check.py keeps action.yml equal to this.
CHECK_INPUTS = {
    "mode": "gate", "name": "release", "lock": "", "command": "", "import": "", "repeat": "1", "configs": "",
    "setup": "", "max-attempts": "100", "baseline": "release:previous", "baseline-prereleases": "false",
    "on-no-baseline": "first-only", "allow-unknown": "", "on-lock-change": "block", "on-tolerance-widen": "block",
    "max-failed-runs": "0", "on-identical": "warn", "require-timestamp": "true",
    "require-immutable-baseline": "auto", "anchor-baseline": "", "on-earlier-blocked": "warn",
    "ledger-store-content": "auto", "tsa": "true", "tsa-urls": "", "anchor": "false", "ledger-store": "branch",
    "ledger-branch": "tallylock-ledger", "allow-dirty": "false", "tallylock-version": "",
}
# The gate policy: inputs of the check that attach takes too, so it can re-run the gate itself (finding 2).
POLICY_INPUTS = {name: CHECK_INPUTS[name] for name in (
    "baseline", "baseline-prereleases", "on-no-baseline", "allow-unknown", "on-lock-change", "on-tolerance-widen",
    "max-failed-runs", "on-identical", "require-timestamp", "require-immutable-baseline", "anchor-baseline",
    "allow-dirty")}
# Report policy fields attach requires to be equal; the store-only ones (store, earlier plans) are left out.
COMPARED_POLICY = ("mode", "name", "baseline", "candidate_commit", "baseline_commit", "baseline_ancestor",
                   "require_immutable_baseline", "anchor", "anchor_commit", "anchor_ancestor", "allow_unknown",
                   "on_lock_change", "on_tolerance_widen", "max_failed_runs", "on_identical", "on_no_baseline",
                   "require_timestamp", "allow_dirty", "record_only")
STORE_INPUTS = {"name": "release", "ledger-branch": "tallylock-ledger", "ledger-store-content": "auto",
                "tallylock-version": ""}
ATTACH_INPUTS = {"name": "release", "store-tip": "", "tag": "", "title": "", "notes-file": "", "prerelease": "false",
                 "publish": "true", "tallylock-version": "", **POLICY_INPUTS, "sign": "false",
                 "sign-private-repository": "false"}

# One fixed sentence per reason code, for annotations and the fallback summary. Never text from a file.
SENTENCES = {
    "candidate_not_valid": "The candidate receipt file did not pass verification.",
    "candidate_unsupported": "The candidate receipt file uses a format this TallyLock version cannot check.",
    "candidate_wrong_commit": "The candidate plan was not recorded at the tagged commit.",
    "candidate_dirty": "Tracked files were changed before the check ran, so the plan is not the tagged commit.",
    "no_timestamp": "The candidate's newest ledger head has no checked RFC 3161 timestamp.",
    "too_many_failed_runs": "The candidate plan holds more failed attempts than max-failed-runs allows.",
    "candidate_no_lock": "The candidate plan has no lock, so it cannot be compared.",
    "no_baseline": "No baseline receipt was found for this gate, and this is not a first adoption.",
    "baseline_not_valid": "The baseline receipt file did not pass verification.",
    "baseline_unsupported": "The baseline receipt file uses a format this TallyLock version cannot check. "
                            "Raise tallylock-version.",
    "baseline_no_lock": "The baseline receipt file has no lock, so it cannot be compared.",
    "baseline_wrong_commit": "The baseline plan was not recorded at the baseline release commit.",
    "baseline_mutable": "The baseline release is not immutable, and this repository requires an immutable baseline.",
    "compare_disagrees": "The comparison and the receipt verifier disagreed about a file.",
    "lock_changed": "The candidate uses a different lock than the baseline.",
    "tolerance_widened": "The candidate's lock widens a tolerance of the baseline's lock.",
    "replayed_baseline_export": "A candidate attempt imported the same export file as a baseline attempt.",
    "identical_to_baseline": "Candidate attempts have the same results as baseline attempts.",
    "identical_case_results": "Candidate attempts have identical case results.",
    "claim_worse": "A gated claim is worse than the baseline's, beyond the baseline's tolerance.",
    "claim_unknown": "A gated claim could not be compared and is not in allow-unknown.",
    "anchor_wrong_commit": "The anchor release could not be bound to an ancestor of the candidate commit.",
    "earlier_plans_blocked": "Earlier plans since the baseline were blocked.",
    "baseline_ambiguous": "The baseline release carries more than one receipt file for this gate.",
    "ledger_store_rewritten": "The ledger store branch was rewritten: an earlier store commit is not kept.",
    "ledger_conflict": "The ledger store and this run's ledger disagree: a stored line or file would change.",
    "baseline_not_in_store": "The baseline's plan is not in the ledger store, or its ledger is not a prefix of the "
                             "stored one.",
    "ledger_store_missing": "A baseline exists but the ledger store branch does not.",
    "replay_prior_unavailable": "An earlier attempt in the redacted store has no stored digest for the replay "
                                "check, so nothing was recorded.",
    "checkout_mismatch": "The checked-out commit is not the commit of this event.",
    "shallow_clone": "The checkout is shallow. Check out with fetch-depth: 0.",
    "claim_too_long": "The candidate claim set is too long to export.",
    "release_already_published": "A release for this tag is already published, so nothing was attached.",
    "earlier_plan_unknown_head": "An earlier plan's head commit cannot be resolved in this repository, so it is "
                                 "counted as an earlier plan of unknown ancestry.",
    "sign_needs_tag_push": "sign: true needs a tag push: the event must be push and the ref a tag, the tag being "
                           "released.",
    "sign_private_repository": "Signing writes this repository's name, the workflow path, the tag and the commit to "
                               "Sigstore's public log, where they stay forever. Set sign-private-repository: true to "
                               "allow it.",
    "sign_not_shipped": "This action ships no signing requirements file for that TallyLock version, so sign: true "
                        "cannot install it.",
    "sign_tag_not_plan_head": "The tag does not peel to the candidate plan's commit through the GitHub API, so "
                              "nothing was signed.",
    "no_identity_token": "No identity token for signing: the release job needs permissions: id-token: write.",
    "sign_failed": "Signing the receipt file failed, so no release was created. A re-run of the release job "
                   "retries.",
    "label_check_failed": "The new signed label did not pass the reader's check, so no release was created.",
}

NOTES = {
    "immutable_unreadable": "The immutable releases setting could not be read with this token, so a mutable "
                            "baseline only warns.",
    "s8_checked": "Store continuity: the store tip recorded with the baseline release is an ancestor of the "
                  "current store tip.",
    "s8_null": "Store continuity was not checked: the baseline's gate report records no store tip (it was made "
               "without a ledger store).",
    "s8_missing": "Store continuity was not checked: the baseline release carries no gate report for this gate.",
    "store_new": "There is no ledger store branch yet. The store job of this run starts it.",
    "store_none": "ledger-store is none: nothing is restored or stored, so a re-run starts from the ledger "
                  "committed in the repository.",
    "pr_not_stored": "This run was not stored. A re-run of this check in another workflow run would not see it.",
    "anchor_skipped": "anchor-baseline was set, but there is no baseline to compare first, so the anchor was not "
                      "compared.",
}


class Stop(Exception):
    """End a phase with an exit code, an optional reason code and an optional fixed message."""

    def __init__(self, code, reason=None, message=None):
        super().__init__(message or reason or str(code))
        self.code, self.reason, self.message = code, reason, message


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

    def fail(self, code, reason):
        data = self.load()
        data.setdefault("code", code)
        if reason:
            data.setdefault("reasons", []).append(reason)
        self.save(data)

    def note(self, key):
        data = self.load()
        if key not in data.setdefault("notes", []):
            data["notes"].append(key)
        self.save(data)


# Subprocesses: argv lists only, never a shell.

def run(cmd, *, cwd=None, extra=None, capture=True, data=None):
    sys.stdout.flush()
    environ = dict(os.environ)
    environ.update(extra or {})
    return subprocess.run([str(item) for item in cmd], cwd=cwd, env=environ, input=data,
                          stdout=subprocess.PIPE if capture else None, stderr=subprocess.PIPE if capture else None)


def git(*args, cwd=None, extra=None):
    """stdout of a git command, stripped, or None when it fails."""
    result = run([tool("git"), *args], cwd=cwd, extra=extra)
    return result.stdout.decode("utf-8", "replace").strip() if result.returncode == 0 else None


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


def gh(args, token, *, read=True):
    """Run gh with the token from the environment. Reads retry twice (5 and 15 seconds) unless the answer is a 403
    or 404 that is not a rate limit."""
    extra = {"GH_TOKEN": token, "GH_REPO": env("GITHUB_REPOSITORY"), "GH_PROMPT_DISABLED": "1",
             "GH_NO_UPDATE_NOTIFIER": "1", "NO_COLOR": "1"}
    waits = (5, 15) if read else ()
    for attempt in range(len(waits) + 1):
        result = run([tool("gh"), *args], extra=extra)
        if result.returncode == 0:
            return result
        text = result.stderr.decode("utf-8", "replace")
        final = ("HTTP 404" in text or "HTTP 403" in text or "HTTP 401" in text) and "rate limit" not in text
        if final or attempt == len(waits):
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
        raise Stop(2, None, f"Input {name} must be one of: {', '.join(options)}.")
    return values[name]


def boolean(values, name):
    return choice(values, name, ("true", "false")) == "true"


def safe_path(value, name):
    if not value or value.startswith("-") or any(ch in value for ch in "\n\r\x00") or len(value) > 4096:
        raise bad(name)
    return value


def lines(value):
    return [line.strip() for line in value.replace("\r", "").split("\n") if line.strip()]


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


def check_inputs():
    values = raw_inputs(CHECK_INPUTS)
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
    if out["mode"] == "gate" and (not out["import"] or not out["lock"]):
        raise Stop(2, None, "A release check needs a lock: use mode: record for a plan without one.")
    if out["import"] and not out["lock"]:
        raise Stop(2, None, "Input import needs a lock.")
    if out["lock"] and not out["import"]:
        raise Stop(2, None, "Input lock goes with import: a lock describes an imported export.")
    if not re.fullmatch(r"[1-9][0-9]?", values["repeat"]) or int(values["repeat"]) > 20:
        raise Stop(2, None, "Input repeat must be a whole number from 1 to 20.")
    out["repeat"] = int(values["repeat"])
    out["configs"] = [safe_path(item, "configs") for item in lines(values["configs"])]
    out["setup"] = safe_path(values["setup"], "setup") if values["setup"] else None
    if out["import"] and not out["command"] and (out["repeat"] != 1 or out["configs"] or out["setup"]):
        raise Stop(2, None, "With import and no command, TallyLock records one existing export: repeat, configs "
                            "and setup apply only with command.")
    if not re.fullmatch(r"[1-9][0-9]{0,5}", values["max-attempts"]):
        raise bad("max-attempts")
    out["max_attempts"] = int(values["max-attempts"])
    out.update(parse_policy(values))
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
    out["version"], out["requirements"] = requirements_file(values["tallylock-version"])
    return out


def parse_policy(values):
    """The gate policy inputs (POLICY_INPUTS), as the check and attach read them."""
    policy = {}
    baseline = values["baseline"]
    if baseline in ("none", "release:previous"):
        pass
    elif baseline.startswith("release:"):
        if not TAG_RE.fullmatch(baseline[len("release:"):]):
            raise bad("baseline")
    elif baseline.startswith("file:"):
        safe_path(baseline[len("file:"):], "baseline")
    else:
        raise Stop(2, None, "Input baseline must be release:previous, release:<tag>, file:<path> or none.")
    policy["baseline"] = baseline
    policy["baseline_prereleases"] = boolean(values, "baseline-prereleases")
    policy["on_no_baseline"] = choice(values, "on-no-baseline", ("block", "first-only", "pass"))
    allowed = [item.strip() for item in values["allow-unknown"].split(",") if item.strip()]
    if any(item not in CLAIMS for item in allowed) or len(set(allowed)) != len(allowed):
        raise Stop(2, None, "Input allow-unknown takes a comma list of pass_rate, cost and interventions.")
    policy["allow_unknown"] = allowed
    policy["on_lock_change"] = choice(values, "on-lock-change", ("block", "accept"))
    policy["on_tolerance_widen"] = choice(values, "on-tolerance-widen", ("block", "accept"))
    if not re.fullmatch(r"[0-9]{1,6}", values["max-failed-runs"]):
        raise bad("max-failed-runs")
    policy["max_failed_runs"] = int(values["max-failed-runs"])
    policy["on_identical"] = choice(values, "on-identical", ("warn", "block"))
    policy["require_timestamp"] = boolean(values, "require-timestamp")
    policy["require_immutable_baseline"] = choice(values, "require-immutable-baseline", ("auto", "true", "false"))
    anchor = values["anchor-baseline"].strip()
    if anchor:
        if not anchor.startswith("release:") or not TAG_RE.fullmatch(anchor[len("release:"):]):
            raise Stop(2, None, "Input anchor-baseline must be release:<tag>.")
        if baseline == "none":
            raise Stop(2, None, "Input anchor-baseline needs a baseline: the anchor is a second comparison.")
    policy["anchor_baseline"] = anchor or None
    policy["allow_dirty"] = boolean(values, "allow-dirty")
    return policy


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
        raise Stop(5, None, "Could not create the virtual environment for TallyLock.")
    for wait in (5, 15, None):
        result = run([venv/"bin"/"python", "-m", "pip", "install", "--disable-pip-version-check", "--no-input",
                      "--require-hashes", "--only-binary", ":all:", "--no-deps", "-r", requirements], capture=False)
        if result.returncode == 0:
            break
        if wait is None:
            raise Stop(5, None, "The hash-pinned install of TallyLock failed three times.")
        time.sleep(wait)
    if installed_version(tallylock) != version:
        raise Stop(5, None, "The installed TallyLock does not print the pinned version.")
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
    inp = check_inputs()
    st.update(inputs=inp)
    tool("git")
    releases = inp["mode"] == "gate" and (inp["baseline"].startswith("release:") or inp["anchor_baseline"])
    if releases or (inp["ledger_store"] == "branch" and inp["ledger_store_content"] == "auto"):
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
    wants_history = inp["mode"] == "gate" and (inp["baseline"].startswith("release:") or inp["anchor_baseline"])
    if wants_history and git("rev-parse", "--is-shallow-repository") != "false":
        raise Stop(2, "shallow_clone", "Check out with fetch-depth: 0. A release baseline needs the full history.")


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
        raise Stop(5, None, "Could not list the releases of this repository.")
    out = []
    for page in pages if isinstance(pages, list) else []:
        for item in page if isinstance(page, list) else [page]:
            if isinstance(item, dict) and isinstance(item.get("tag_name"), str):
                out.append(item)
    return out


def tag_commit(tag, token):
    if not TAG_RE.fullmatch(tag):
        return None
    found = commit_of(f"refs/tags/{tag}")
    if found:
        return found
    value = gh_json(["api", f"repos/{env('GITHUB_REPOSITORY')}/commits/{tag}"], token)
    sha = value.get("sha") if isinstance(value, dict) else None
    if isinstance(sha, str) and COMMIT_RE.fullmatch(sha) and commit_of(sha):
        return sha
    return None


class Commits:
    """Tag commits and ancestry from the local clone (the check), or from the GitHub API (attach, which checks out
    no code)."""

    def __init__(self, local, token):
        self.local, self.token = local, token

    def tag(self, tag):
        if not TAG_RE.fullmatch(tag):
            return None
        if self.local:
            return tag_commit(tag, self.token)
        value = gh_json(["api", f"repos/{env('GITHUB_REPOSITORY')}/commits/{tag}"], self.token)
        sha = value.get("sha") if isinstance(value, dict) else None
        return sha if isinstance(sha, str) and COMMIT_RE.fullmatch(sha) else None

    def ancestor(self, older, newer):
        if self.local:
            return bool(commit_of(older)) and is_ancestor(older, newer)
        value = gh_json(["api", f"repos/{env('GITHUB_REPOSITORY')}/compare/{older}...{newer}"], self.token)
        return isinstance(value, dict) and value.get("status") in ("ahead", "identical")


def download_asset(tag, asset, folder, token):
    folder.mkdir(parents=True, exist_ok=True)
    result = gh(["release", "download", tag, "--pattern", asset, "--dir", str(folder)], token)
    path = folder/asset
    if result.returncode != 0 or not path.is_file() or path.is_symlink():
        raise Stop(5, None, "Could not download a receipt file from a release.")
    return path


def file_facts(tallylock, path):
    """The plan facts of a receipt file, read by `tallylock gate --record-only` (it reads files only)."""
    code, report = tallylock_json(tallylock, ["gate", str(path), "--record-only", "--no-require-timestamp",
                                              "--allow-dirty"])
    if not isinstance(report, dict) or report.get("format") != GATE_FORMAT:
        return None, False
    codes = {item.get("code") for item in report.get("reasons", [])}
    intact = not codes & {"candidate_not_valid", "candidate_unsupported"}
    return report.get("candidate") or {}, intact


def release_baseline(st, inp, token, spec, name, candidate, current_tag, commits):
    """Part 3 for release:previous and release:<tag>: (baseline dict or None, the B-1 release list)."""
    pattern = asset_re(name)
    releases = list_releases(token)
    facts = []
    for rel in releases:
        tag = rel["tag_name"]
        assets = [item.get("name") for item in rel.get("assets") or [] if isinstance(item, dict)]
        matching = sorted(item for item in assets if isinstance(item, str) and pattern.fullmatch(item))
        commit = None if rel.get("draft") else commits.tag(tag)
        facts.append({"rel": rel, "tag": tag, "matching": matching, "commit": commit,
                      "ancestor": bool(commit) and commits.ancestor(commit, candidate)})
    if spec == "release:previous":
        pool = [item for item in facts if not item["rel"].get("draft")
                and (inp["baseline_prereleases"] or not item["rel"].get("prerelease"))
                and item["tag"] != current_tag and item["ancestor"]]
        pool.sort(key=lambda item: item["rel"].get("published_at") or "", reverse=True)
        chosen = pool[0] if pool else None
    else:
        wanted = spec[len("release:"):]
        chosen = next((item for item in facts if item["tag"] == wanted), None)
        # A release the team named must exist, be published and still have its tag (finding 4).
        if chosen is None or chosen["rel"].get("draft"):
            raise Stop(2, None, "The baseline release named by input baseline was not found among the published "
                                "releases.")
        if chosen["commit"] is None:
            raise Stop(2, None, "The tag of the baseline release named by input baseline no longer resolves to a "
                                "commit.")
    if chosen is not None and len(chosen["matching"]) > 1:
        raise Stop(2, "baseline_ambiguous", SENTENCES["baseline_ambiguous"])
    if chosen is None or not chosen["matching"] or chosen["commit"] is None:
        listed = []
        for item in sorted(facts, key=lambda item: item["rel"].get("published_at") or item["rel"].get(
                "created_at") or "", reverse=True):
            if not TAG_RE.fullmatch(item["tag"]):
                if item["matching"]:
                    raise Stop(2, None, "A release whose tag uses characters outside A-Z, a-z, 0-9 and ._+/- "
                                        "carries a receipt file for this gate.")
                continue
            listed.append({"tag": item["tag"], "draft": bool(item["rel"].get("draft")),
                           "prerelease": bool(item["rel"].get("prerelease")), "ancestor": item["ancestor"],
                           "has_asset": bool(item["matching"])})
        return None, listed
    rel, tag = chosen["rel"], chosen["tag"]
    path = download_asset(tag, chosen["matching"][0], st.path("baseline"), token)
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
    # B-3: immutable baseline.
    setting = gh_json(["api", f"repos/{env('GITHUB_REPOSITORY')}/immutable-releases"], token)
    enabled = setting.get("enabled") if isinstance(setting, dict) and isinstance(setting.get("enabled"),
                                                                                 bool) else None
    released_immutable = rel.get("immutable") is True
    verified = released_immutable and gh(["release", "verify", tag], token).returncode == 0
    out["immutable"] = "true" if verified else "false"
    rule = inp["require_immutable_baseline"]
    if rule == "true":
        out["require_immutable"] = True
    elif rule == "false":
        out["require_immutable"] = False
    elif enabled is not None:
        out["require_immutable"] = enabled
    else:
        out["require_immutable"] = released_immutable
        if not released_immutable:
            st.note("immutable_unreadable")
    return out, None


def check_baseline(st):
    data = st.load()
    inp = data["inputs"]
    if inp["mode"] != "gate":
        st.update(baseline={"kind": "record"}, anchor=None)
        return
    current = env("GITHUB_REF_NAME") if env("GITHUB_REF").startswith("refs/tags/") else None
    baseline, anchor = resolve_baseline(st, inp, inp["name"], env("TL_TOKEN"), data["candidate"], current,
                                        data["tallylock"], Commits(True, env("TL_TOKEN")))
    st.update(baseline=baseline, anchor=anchor)


def resolve_baseline(st, policy, name, token, candidate, current, tallylock, commits):
    """Part 3: the baseline and the anchor of a policy, for the check (local clone) and attach (API)."""
    spec = policy["baseline"]
    if spec == "none":
        baseline = {"kind": "not_requested"}
    elif spec.startswith("file:"):
        relative = spec[len("file:"):]
        if commits.local:
            path = Path(relative)
            if not path.is_file() or path.is_symlink():
                raise Stop(2, None, "The baseline file named by input baseline does not exist.")
        else:
            path = remote_file(relative, candidate, st.path("baseline"), token)
        facts, intact = file_facts(tallylock, path)
        head = (facts or {}).get("head")
        ancestor = False
        if intact:
            if not (isinstance(head, str) and COMMIT_RE.fullmatch(head)):
                raise Stop(2, None, "The baseline file names no commit as its plan head.")
            if commits.local and not commit_of(head) and git("rev-parse", "--is-shallow-repository") == "true":
                raise Stop(2, "shallow_clone", "Check out with fetch-depth: 0. The baseline file's plan head is "
                                               "not in this shallow clone, so its ancestry cannot be checked.")
            if not commits.ancestor(head, candidate):
                raise Stop(2, None, "The baseline file's plan head is not an ancestor of the candidate commit.")
            ancestor = True
        baseline = {"kind": "file", "file": str(path.resolve()), "sha256": sha256_file(path), "ancestor": ancestor,
                    "commit": head if ancestor else None}
    else:
        baseline, releases = release_baseline(st, policy, token, spec, name, candidate, current, commits)
        if baseline is None:
            baseline = {"kind": "releases"}
            st.path("releases.json").write_text(json.dumps(releases), encoding="utf-8")
    anchor = None
    if policy["anchor_baseline"]:
        if baseline["kind"] not in ("file", "release"):
            st.note("anchor_skipped")
        else:
            anchor = anchor_release(st, policy["anchor_baseline"][len("release:"):], name, candidate, token,
                                    commits)
    return baseline, anchor


def remote_file(relative, ref, folder, token):
    """A file of the repository at a commit, through the contents API (attach checks out no code)."""
    folder.mkdir(parents=True, exist_ok=True)
    quoted = "/".join(urllib.parse.quote(part) for part in relative.split("/"))
    result = gh(["api", "-H", "Accept: application/vnd.github.raw", f"repos/{env('GITHUB_REPOSITORY')}/contents/"
                 f"{quoted}?ref={ref}"], token)
    if result.returncode != 0:
        raise Stop(2, None, "The baseline file named by input baseline does not exist at the tagged commit.")
    path = folder/"baseline.tallylock.json"
    path.write_bytes(result.stdout)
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
    if gitdir.exists():
        shutil.rmtree(gitdir)
    gitdir.mkdir(parents=True)
    if run([tool("git"), "init", "-q", "-b", "store"], cwd=gitdir).returncode != 0:
        raise Stop(5, None, "Could not start a git folder for the ledger store.")
    listing = run([tool("git"), "ls-remote", "--heads", repo_url(), f"refs/heads/{branch}"], cwd=gitdir, extra=extra)
    if listing.returncode != 0:
        raise Stop(5, None, "Could not reach the ledger store branch.")
    if not listing.stdout.strip():
        return None
    fetched = run([tool("git"), "fetch", "-q", "--no-tags", repo_url(), f"+refs/heads/{branch}:refs/remotes/store/tip"],
                  cwd=gitdir, extra=extra)
    if fetched.returncode != 0:
        raise Stop(5, None, "Could not fetch the ledger store branch.")
    return commit_of("refs/remotes/store/tip", cwd=gitdir)


def history_check(tallylock, gitdir, tip, work):
    """S-2: each first-parent store commit must only add to the one before it."""
    commits = (git("rev-list", "--first-parent", "--reverse", tip, cwd=gitdir) or "").split()
    older = work/"older"
    shutil.rmtree(older, ignore_errors=True)
    older.mkdir(parents=True)
    started = time.monotonic()
    for commit in commits:
        newer = work/"newer"
        extract_commit(gitdir, commit, newer)
        code, report = tallylock_json(tallylock, ["merge-ledger", "--check", "--from", newer, "--into", older])
        if code == 3:
            raise Stop(3, "ledger_store_rewritten", SENTENCES["ledger_store_rewritten"])
        if code != 0:
            raise Stop(5, None, "Could not check the history of the ledger store branch.")
        shutil.rmtree(older)
        newer.rename(older)
    elapsed = time.monotonic() - started
    print(f"History check: {len(commits)} store commits in {elapsed:.2f} s "
          f"({elapsed / max(len(commits), 1):.2f} s per commit).", flush=True)
    return older


def content_mode(choice_value, token):
    """S-7: redacted in a public repository, full in a private one, unless chosen."""
    if choice_value != "auto":
        return choice_value, "chosen"
    value = gh_json(["api", f"repos/{env('GITHUB_REPOSITORY')}"], token)
    private = value.get("private") if isinstance(value, dict) else None
    if not isinstance(private, bool):
        raise Stop(5, None, "Could not read whether this repository is private (ledger-store-content: auto).")
    return ("full", "private repository") if private else ("redacted", "public repository")


def read_head(manifest):
    try:
        value = json.loads(manifest.read_text(encoding="utf-8"))
        head = value["metadata"]["tallylock_plan"]["head"]
    except (OSError, ValueError, KeyError, TypeError):
        return None
    return head if isinstance(head, str) and COMMIT_RE.fullmatch(head) else None


def check_restore(st):
    data = st.load()
    inp, baseline = data["inputs"], data["baseline"]
    token = env("TL_TOKEN")
    if inp["ledger_store"] == "none":
        st.note("store_none")
        st.update(store={"state": "none"})
        return
    # S-7: the content mode decides what this run may upload as the ledger artifact too (6.1 step 14).
    mode, why = content_mode(inp["ledger_store_content"], token)
    st.update(content=[mode, why])
    work = st.path("store")
    tip = fetch_store(work/"git", inp["ledger_branch"], token)
    from_release = baseline.get("kind") == "release"
    if tip is None:
        if from_release:
            raise Stop(3, "ledger_store_missing", SENTENCES["ledger_store_missing"])
        st.note("store_new")
        st.update(store={"state": "new"})
        return
    tree = history_check(data["tallylock"], work/"git", tip, work)
    if from_release:
        # S-8: store tip continuity.
        state = baseline.get("store_tip_state")
        if state == "set":
            if not is_ancestor(baseline["store_tip"], tip, cwd=work/"git"):
                raise Stop(3, "ledger_store_rewritten", "The ledger store branch was rebuilt: the store tip "
                                                        "recorded with the baseline release is not in its history.")
            st.note("s8_checked")
        else:
            st.note("s8_null" if state == "null" else "s8_missing")
        # S-6: the baseline plan and its ledger lines must be in the store.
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
    code, _ = tallylock_json(data["tallylock"], ["merge-ledger", "--from", tree, "--into", "."])
    if code == 3:
        raise Stop(3, "ledger_conflict", SENTENCES["ledger_conflict"])
    if code != 0:
        raise Stop(5, None, "Could not restore the ledger store into the working tree.")
    # G-18 (6.1 step 6): stored plans with a gate report for this name, recorded after the baseline commit.
    earlier, unknown = [], []
    base_commit = baseline.get("commit")
    plans = tree/".tallylock"/"plans"
    gate_name = re.compile(rf"[0-9]{{1,20}}-[0-9]{{1,10}}-{re.escape(inp['name'])}\.json\Z")
    if base_commit and plans.is_dir():
        for plan in sorted(plans.iterdir()):
            gates = plan/"gates"
            if not HEX64_RE.fullmatch(plan.name) or not gates.is_dir():
                continue
            if not any(gate_name.fullmatch(item.name) for item in gates.iterdir()):
                continue
            head = read_head(plan/"manifest.json")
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


def check_record(st):
    data = st.load()
    inp = data["inputs"]
    tallylock = data["tallylock"]
    flags = ["--max-attempts", str(inp["max_attempts"])]
    if not inp["tsa"]:
        flags.append("--no-tsa")
    for url in inp["tsa_urls"]:
        flags += ["--tsa", url]
    if not inp["anchor"]:
        flags.append("--no-anchor")
    if inp["command"]:
        args = ["run", *flags, "--repeat", str(inp["repeat"])]
        for config in inp["configs"]:
            args += ["--config", config]
        if inp["setup"]:
            args += ["--setup", inp["setup"]]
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
        message = str(report.get("message") or report.get("error") or "")
        if "replay_prior_unavailable" in message:
            raise Stop(5, "replay_prior_unavailable", SENTENCES["replay_prior_unavailable"])
        raise Stop(code if code in (2, 5) else 5, None, "TallyLock could not record the run. See the step log.")
    instant = report.get("instant") if isinstance(report.get("instant"), dict) else {}
    st.update(plan_id=plan_id, run_code=code, instant=instant.get("state"))
    if tampered:
        raise Stop(5, None, "The eval wrote to the runner's workflow command files. The writes were undone and "
                            "the check stopped.")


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


def check_timestamp(st):
    data = st.load()
    inp = data["inputs"]
    if not inp["require_timestamp"] or not inp["tsa"] or data.get("instant") in STAMPED:
        return
    for wait in (10, 30, 90):
        time.sleep(wait)
        _, report = tallylock_json(data["tallylock"], ["refresh", "--plan", data["plan_id"]])
        plans = report.get("plans") if isinstance(report, dict) else None
        state = (plans[0].get("instant") or {}).get("state") if isinstance(plans, list) and plans and isinstance(
            plans[0], dict) else None
        if state in STAMPED:
            st.update(instant=state)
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
    context = {"repository": env("GITHUB_REPOSITORY") or None, "ref": env("GITHUB_REF") or None,
               "sha": data["candidate"], "run_id": env("GITHUB_RUN_ID") or None,
               "run_attempt": env("GITHUB_RUN_ATTEMPT") or None, "run_url": run_url(),
               "event": env("GITHUB_EVENT_NAME") or None, "baseline_tag": baseline.get("tag"),
               "baseline_immutable": baseline.get("immutable"),
               "ledger_store": store_description(inp, data.get("content")),
               "anchor_tag": anchor["tag"] if anchor else None}
    st.path("context.json").write_text(json.dumps(context), encoding="utf-8")
    args = ["gate", data["receipt"], "--context", st.path("context.json"), "--summary-md", st.path("summary.md"),
            "--on-earlier-blocked", inp["on_earlier_blocked"]]
    args += gate_policy_args(st, inp, name, baseline, anchor if inp["mode"] == "gate" else None, data["candidate"],
                             record=inp["mode"] == "record")
    kind = baseline["kind"]
    if inp["mode"] == "gate" and store.get("state") == "restored":
        args += ["--store", store["tree"]]
        if kind in ("file", "release"):
            earlier = [item for item in data.get("earlier", []) if item["plan_id"] != data["plan_id"]]
            st.path("earlier.json").write_text(json.dumps(earlier), encoding="utf-8")
            args += ["--earlier-plans", st.path("earlier.json")]
    result = run([data["tallylock"], *args, "--json"])
    sys.stderr.buffer.write(result.stderr[-20000:])
    code = result.returncode
    if code not in (0, 3):
        raise Stop(code if code in (2, 5) else 5, None, "TallyLock could not run the gate. See the step log.")
    report_path = out_dir()/f"tallylock-{name}-gate.json"
    blocks = []
    unknown = [item for item in data.get("earlier_unknown", []) if item != data["plan_id"]]
    if unknown:
        # Finding 3: an earlier plan whose head this repository cannot resolve counts as earlier and unknown.
        st.update(unknown_plans=[item[:8] for item in unknown])
        if inp["on_earlier_blocked"] == "block":
            blocks.append("earlier_plan_unknown_head")
    raw = action_verdict(result.stdout.strip(), blocks, st.path("summary.md"))
    canonical(data["tallylock"], raw, report_path)
    st.update(gate_code=code, gate_report=str(report_path))
    for reason in blocks:
        st.fail(3, reason)


def action_verdict(raw, blocks, summary):
    """Write the action's own verdict into the gate report before anything uploads or stores it.

    B-1a and G-18 read only the verdict of a stored report, and attach reads the uploaded one, so a block the
    action adds after tallylock gate (earlier_plan_unknown_head) must change the verdict itself: the report then
    says blocked, lists the reason with severity block, and keeps tallylock's own verdict under action."""
    try:
        report = json.loads(raw)
    except ValueError:
        raise Stop(5, None, "Could not read the gate report.") from None
    if not isinstance(report, dict) or report.get("format") != GATE_FORMAT:
        raise Stop(5, None, "Could not read the gate report.")
    gate = report.get("verdict")
    report["action"] = {"verdict": "blocked" if blocks else gate, "gate_verdict": gate, "reasons": blocks}
    if not blocks:
        return json.dumps(report).encode("utf-8")
    report["verdict"], report["code"] = "blocked", 3
    report["reasons"] = list(report.get("reasons") or []) + [
        {"code": code, "severity": "block", "claim": None, "detail": SENTENCES[code]} for code in blocks]
    trust = report.get("trust")
    if gate == "pass" and isinstance(trust, list) and trust and trust[0] == PASS_TRUST:
        trust[0] = BLOCKED_TRUST
    if summary.is_file():
        text = summary.read_text(encoding="utf-8")
        lines = "".join(f"- Blocked: `{code}`. {SENTENCES[code]}\n" for code in blocks)
        text = text.replace(PASS_HEADING, f"{BLOCKED_HEADING}\n\n{lines.rstrip()}", 1).replace(
            PASS_TRUST, BLOCKED_TRUST, 1)
        summary.write_text(text, encoding="utf-8")
    return json.dumps(report).encode("utf-8")


def gate_policy_args(st, policy, name, baseline, anchor, candidate, record=False):
    """The tallylock gate options of a policy and a resolved baseline, shared by the check and attach."""
    args = ["--name", name, "--candidate-commit", candidate, "--on-lock-change", policy["on_lock_change"],
            "--on-tolerance-widen", policy["on_tolerance_widen"], "--max-failed-runs", str(policy["max_failed_runs"]),
            "--on-identical", policy["on_identical"], "--on-no-baseline", policy["on_no_baseline"]]
    if policy["allow_unknown"]:
        args += ["--allow-unknown", ",".join(policy["allow_unknown"])]
    if not policy["require_timestamp"]:
        args.append("--no-require-timestamp")
    if policy["allow_dirty"]:
        args.append("--allow-dirty")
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
    elif kind == "release":
        args += ["--baseline", baseline["file"], "--baseline-commit", baseline["commit"]]
        if baseline["require_immutable"]:
            args.append("--require-immutable-baseline")
    if anchor and kind in ("file", "release"):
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
    return value if isinstance(value, dict) and value.get("format") == GATE_FORMAT else None


def sentence(code):
    if code.startswith("anchor_") and code[len("anchor_"):] in SENTENCES and code != "anchor_wrong_commit":
        return "Anchor comparison: " + SENTENCES[code[len("anchor_"):]]
    return SENTENCES.get(code, f"The release check blocked with reason {code}.")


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


def verdict_of(data, report):
    if data.get("code") == 3:
        return "blocked"
    if report is not None and report.get("verdict") in ("pass", "blocked", "recorded"):
        return report["verdict"]
    return "error"


def check_summary(st):
    data = st.load()
    report = load_report(data)
    summary = st.path("summary.md")
    if report is not None and summary.is_file():
        text = summary.read_text(encoding="utf-8")
    else:
        verdict = verdict_of(data, report)
        line = "blocked." if verdict == "blocked" else "could not complete."
        text = (f"## TallyLock release check: {line}\n\n"
                "This check compared the claims in two receipt files under the locked rules: at least one gated "
                "claim was worse than the baseline's, could not be compared, or the check did not complete.\n"
                "It used only the runs recorded in these files. It does not show that the runs were honest, that "
                "the eval tool's numbers are true, or that no other runs happened.\n\n")
        for code in block_codes(data, report) or ["none"]:
            if code != "none":
                text += f"- Blocked: `{code}`. {sentence(code)}\n"
        if not block_codes(data, report):
            text += f"- The check stopped with exit code {int(data.get('code', 5))}. See the step log.\n"
        text += "\n"
    notes = [NOTES[key] for key in data.get("notes", []) if key in NOTES]
    if data.get("unknown_plans"):
        effect = "blocks" if data.get("code") == 3 else "is a warning"
        notes.append("Earlier plans whose head commit this repository cannot resolve, counted as earlier plans of "
                     f"unknown ancestry ({effect}): plan " + ", plan ".join(data["unknown_plans"]) + ".")
    if env("GITHUB_EVENT_NAME") == "pull_request" and "pr_not_stored" not in data.get("notes", []):
        if report is None:
            notes.append(NOTES["pr_not_stored"])
    if notes:
        text = text.rstrip("\n") + "\n\n" + "\n".join(f"- {item}" for item in notes) + "\n"
    append_summary(text)


def check_paths(st):
    data = st.load()
    report = load_report(data)
    if report is not None and data.get("code") == 3 and report.get("verdict") == "pass":
        raise Stop(5, None, "The check blocked but its gate report says pass, so nothing was uploaded.")
    inp = data.get("inputs") or {}
    name = inp.get("name") or "release"
    files = [path for path in (data.get("receipt"), data.get("gate_report")) if path and Path(path).is_file()]
    values = {"artifact": f"tallylock-{name}", "receipt": "true" if data.get("receipt") in files else "false",
              "files": "\n".join(files), "ledger": "false", "ledger-artifact": f"tallylock-{name}-ledger",
              "ledger-dir": ""}
    plan_id = data.get("plan_id")
    plan_dir = Path(".tallylock")/"plans"/plan_id if plan_id else None
    if (inp.get("ledger_store") == "branch" and env("GITHUB_EVENT_NAME") not in ("pull_request",
                                                                               "pull_request_target")
            and plan_dir is not None and plan_dir.is_dir()):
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
        "interventions": claims.get("interventions", "not_compared"), "plan-id": data.get("plan_id", ""),
        "receipt": data.get("receipt", ""), "receipt-sha256": data.get("receipt_sha256", ""),
        "claim-set": (candidate.get("claim_set") or "")[:1000], "gate-report": data.get("gate_report", ""),
        "baseline-tag": baseline.get("tag", ""), "baseline-sha256": baseline.get("sha256", ""),
        "earlier-plans": f"{int(earlier.get('count', 0))} {int(earlier.get('blocked', 0))}",
    }
    set_outputs(values)
    if data.get("code") == 3:
        return 3
    if report is not None and data.get("gate_code") in (0, 3):
        return data["gate_code"]
    return int(data.get("code", 5))


# Store (6.2).

def store_pre(st):
    if env("GITHUB_EVENT_NAME") in ("pull_request", "pull_request_target"):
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
    shutil.copytree(plan, source/".tallylock"/"plans"/plan.name, symlinks=True)
    if report is not None:
        try:
            value = json.loads(report.read_text(encoding="utf-8"))
        except ValueError:
            value = None
        if not (isinstance(value, dict) and value.get("format") == GATE_FORMAT and isinstance(
                value.get("candidate"), dict) and value["candidate"].get("plan_id") == plan.name):
            raise Stop(5, None, "The gate report in the ledger artifact is not this plan's.")
        gates = source/".tallylock"/"plans"/plan.name/"gates"
        gates.mkdir(exist_ok=True)
        shutil.copyfile(report, gates/f"{env('GITHUB_RUN_ID')}-{env('GITHUB_RUN_ATTEMPT')}-{inp['name']}.json")
    for attempt in (1, 2):
        result = store_once(st, tallylock, work, source, plan.name, mode, token, inp)
        if result is not None:
            break
        if attempt == 2:
            raise Stop(5, None, "The ledger store push was rejected twice.")
    tip, added, seq = result
    st.update(tip=tip, plan8=plan.name[:8], added=added, seq=seq, mode=mode, why=why)


def store_once(st, tallylock, work, source, plan_id, mode, token, inp):
    """One fetch, S-2, merge, commit and push. None when the push was rejected (another run stored first)."""
    gitdir = work/"git"
    tip = fetch_store(gitdir, inp["ledger_branch"], token)
    if tip is not None:
        history_check(tallylock, gitdir, tip, work)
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
    if env("GITHUB_EVENT_NAME") in ("pull_request", "pull_request_target"):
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
                      "prerelease": boolean(values, "prerelease"), "publish": boolean(values, "publish"),
                      "version": version, "requirements": requirements, "policy": parse_policy(values),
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
    if not (isinstance(report, dict) and report.get("format") == GATE_FORMAT and report.get("verdict") == "pass"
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
    context = {"baseline_tag": baseline.get("tag"), "baseline_immutable": baseline.get("immutable"),
               "anchor_tag": anchor["tag"] if anchor else None}
    st.path("context.json").write_text(json.dumps(context), encoding="utf-8")
    args = ["gate", receipt, "--context", st.path("context.json")]
    args += gate_policy_args(st, policy, inp["name"], baseline, anchor, commit)
    result = run([tallylock, *args, "--json"])
    sys.stderr.buffer.write(result.stderr[-20000:])
    if result.returncode not in (0, 3):
        raise Stop(5, None, "Attach could not re-run the gate. See the step log.")
    try:
        again = json.loads(result.stdout.decode("utf-8"))
    except ValueError:
        raise Stop(5, None, "Attach could not read its own gate report.") from None
    st.path("regate.json").write_bytes(result.stdout)
    problems = []
    if again.get("verdict") != "pass":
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
        args += ["--notes-file", inp["notes"]] if inp["notes"] else ["--notes", ""]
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


PHASES = {
    "check": {"pre": check_pre, "checkout": check_checkout, "clean": check_clean, "install": check_install,
              "baseline": check_baseline, "restore": check_restore, "record": check_record,
              "timestamp": check_timestamp, "export": check_export, "verify": check_verify, "gate": check_gate,
              "annotate": check_annotate, "summary": check_summary, "paths": check_paths,
              "outputs": check_outputs},
    "store": {"pre": store_pre, "merge": store_merge, "outputs": store_outputs},
    "attach": {"pre": attach_pre, "recheck": attach_recheck, "sign": attach_sign, "release": attach_release,
               "outputs": attach_outputs},
}
# Phases that print annotations or must see the token mask before commands pause.
LOUD = {"annotate"}
TOKEN_PHASES = {("check", "baseline"), ("check", "restore"), ("store", "merge"), ("attach", "recheck"),
                ("attach", "sign"), ("attach", "release")}
# Check phases after the eval: the TallyLock install must be the one recorded before it ran.
AFTER_EVAL = {"timestamp", "export", "verify", "gate", "paths"}


def main(argv):
    if len(argv) != 3 or argv[1] not in PHASES or argv[2] not in PHASES[argv[1]]:
        print("usage: tallylock_action.py check|store|attach PHASE", file=sys.stderr)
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
        code = PHASES[kind][phase](st)
        return code if isinstance(code, int) else 0
    except Stop as stop:
        QUIET.end()
        st.fail(stop.code, stop.reason)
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
