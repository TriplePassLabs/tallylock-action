"""One repository with its remote, its releases, a ledger store and one pull request (number 7), for tb_branch.py and
tc_comment.py. Every job gets a fresh clone of the commit of its event, as actions/checkout makes one, and talks to a
stand-in gh. The server name is https, so links are written, and git reads it from a local folder.
"""
import json
import os
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import harness as h  # noqa: E402

SERVER = "https://github.invalid"
BRANCH = "tallylock-ledger"
# Timestamps off: nothing here may need the network except the install.
OFF = {"require-timestamp": "false"}
LOCKED = {"lock": "evals/lock.json", "command": json.dumps(h.COMMAND), "import": h.IMPORT}
PLAIN = {"command": json.dumps([*h.COMMAND, "--plain"]), "score-direction": "higher"}


def make_venv(work):
    """TallyLock from the newest requirements file of this action, once for every check job."""
    path = max((h.ROOT/"requirements").glob("tallylock-*.txt"))
    h.sh([sys.executable, "-m", "venv", work/"venv"])
    h.sh([work/"venv"/"bin"/"python", "-m", "pip", "install", "-q", "--disable-pip-version-check", "--require-hashes",
          "--only-binary", ":all:", "--no-deps", "-r", path])
    return work/"venv"


class Pull:
    def __init__(self, head, merge):
        self.head, self.merge = head, merge


class Project:
    def __init__(self, work, name, venv, names=None, private=False):
        self.base, self.venv, self.count = work/name, venv, 0
        self.repo = h.make_fixture(self.base/"repo", h.ROOT/"test"/"fixture-noise")
        self.bare = self.base/"server"/"owner"/"demo.git"
        self.bare.mkdir(parents=True)
        h.sh(["git", "init", "-q", "--bare", "-b", "main"], cwd=self.bare)
        self.gh = self.base/"gh"
        self.gh.mkdir()
        config = self.base/"gitconfig"
        config.write_text(f'[url "file://{self.base}/server/"]\n\tinsteadOf = {SERVER}/\n')
        self.env = {"PATH": f"{h.ROOT/'test'/'mock'}:{os.environ['PATH']}", "MOCK_GH_DIR": str(self.gh),
                    "MOCK_GH_GITDIR": str(self.repo), "MOCK_GH_PRIVATE": "true" if private else "false",
                    "GIT_CONFIG_GLOBAL": str(config)}
        if names:
            (self.repo/"evals"/"names.json").write_text(json.dumps(names))
        self.make_lock()
        self.commit("the lock")

    # Commits.

    def make_lock(self, name="noise set"):
        reference = self.base/"reference.json"
        lock = self.repo/"evals"/"lock.json"
        lock.unlink(missing_ok=True)
        h.sh(["python3", "evals/run_eval.py", "--seed", "2", "--out", reference], cwd=self.repo)
        h.sh([self.venv/"bin"/"tallylock", "lock", "new", "--profile", "deepeval-test-run-v1", "--cases-from",
              reference, "--name", name, "--pass-rule", "evals/rules/pass-rule.json", "--out", "evals/lock.json"],
             cwd=self.repo)

    def model(self, **values):
        path = self.repo/"evals"/"model.json"
        path.write_text(json.dumps({**json.loads(path.read_text()), **values}))

    def commit(self, message, edit=None, **values):
        """A commit on main, pushed."""
        if edit:
            edit()
        if values:
            self.model(**values)
        sha = h.commit(self.repo, message)
        h.sh(["git", "push", "-q", "-f", f"file://{self.bare}", "main"], cwd=self.repo)
        return sha

    def pull(self, base=None, edit=None, behind=None, **values):
        """A pull request head on top of behind (default base) and GitHub's test merge of it into base."""
        base = base or h.sh(["git", "rev-parse", "main"], cwd=self.repo)
        h.sh(["git", "checkout", "-q", "--detach", behind or base], cwd=self.repo)
        if edit:
            edit()
        if values:
            self.model(**values)
        self.count += 1
        head = h.commit(self.repo, f"pull request change {self.count}")
        h.sh(["git", "checkout", "-q", "--detach", base], cwd=self.repo)
        h.sh(["git", "merge", "-q", "--no-ff", "-m", "test merge", head], cwd=self.repo)
        merge = h.sh(["git", "rev-parse", "HEAD"], cwd=self.repo)
        h.sh(["git", "checkout", "-q", "main"], cwd=self.repo)
        found = Pull(head, merge)
        h.sh(["git", "push", "-q", "-f", f"file://{self.bare}", f"{merge}:refs/pull/7/merge",
              f"{head}:refs/pull/7/head"], cwd=self.repo)
        self.head(found)
        return found

    def head(self, pull):
        (self.gh/"pulls.json").write_text(json.dumps({"7": pull.head}))

    # Jobs.

    def job(self, label, run_id, attempt, github, env=None, venv=None):
        return h.Job(self.base/f"job-{run_id}-{attempt}-{label}", self.base/f"artifacts-{run_id}", github,
                     {**self.env, **(env or {})}, venv=venv)

    def clone(self, sha):
        path = self.base/"clone"
        shutil.rmtree(path, ignore_errors=True)
        h.sh(["git", "clone", "-q", "--no-checkout", f"file://{self.bare}", path])
        h.sh(["git", "fetch", "-q", "origin", sha], cwd=path)
        h.sh(["git", "checkout", "-q", "--detach", sha], cwd=path)
        return path

    def push_event(self, run_id, attempt=1, ref="refs/heads/main", sha=None, event="push"):
        """The GitHub variables of a push of a branch or a tag."""
        sha = sha or h.sh(["git", "rev-parse", ref], cwd=self.repo)
        github = h.github_env(self.repo, sha=sha, event=event, run_id=str(run_id), attempt=str(attempt),
                              server=SERVER)
        return {**github, "GITHUB_REF": ref, "GITHUB_REF_NAME": ref.split("/", 2)[2]}

    def pull_event(self, pull, run_id, attempt=1, fork=False, base="main"):
        path = self.base/f"event-{run_id}-{attempt}.json"
        source = "somebody/demo" if fork else "owner/demo"
        path.write_text(json.dumps({"pull_request": {"number": 7, "head": {"sha": pull.head, "repo": {
            "full_name": source}}, "base": {"ref": base}}}))
        github = h.github_env(self.repo, sha=pull.merge, event="pull_request", run_id=str(run_id),
                              attempt=str(attempt), server=SERVER)
        return {**github, "GITHUB_REF": "refs/pull/7/merge", "GITHUB_REF_NAME": "7/merge",
                "GITHUB_EVENT_PATH": str(path)}

    def check(self, github, inputs=None, env=None):
        run_id, attempt = github["GITHUB_RUN_ID"], github["GITHUB_RUN_ATTEMPT"]
        return self.job("check", run_id, attempt, github, env, self.venv).run(
            "action.yml", self.clone(github["GITHUB_SHA"]),
            {"tsa": "false", "repeat": "3", "baseline": "branch", **OFF, **LOCKED, **(inputs or {})})

    def store(self, github, inputs=None):
        return self.job("store", github["GITHUB_RUN_ID"], github["GITHUB_RUN_ATTEMPT"], github, None, self.venv).run(
            "store/action.yml", self.base, inputs)

    def record(self, run_id, ref="refs/heads/main", inputs=None, sha=None, env=None):
        """A push to a branch: check, then store."""
        github = self.push_event(run_id, ref=ref, sha=sha)
        return self.check(github, inputs, env), self.store(github)

    def comment(self, github, inputs=None, env=None, label="comment", before=None):
        job = self.job(label, github["GITHUB_RUN_ID"], github["GITHUB_RUN_ATTEMPT"], github, env)
        if before:
            before(job)
        result = job.run("comment/action.yml", self.base, {"baseline": "branch", **OFF, **(inputs or {})})
        state = job.temp/"tallylock"/f"comment-{(inputs or {}).get('name', 'release')}"/"state.json"
        result.state = json.loads(state.read_text()) if state.exists() else {}
        return result

    # What is there now.

    def comments(self):
        path = self.gh/"comments.json"
        return json.loads(path.read_text()) if path.exists() else []

    def calls(self, method):
        path = self.gh/"calls.log"
        rows = [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []
        return [row for row in rows if "-X" in row and row[row.index("-X") + 1] == method]

    def edit_store(self, edit, message="an edit by hand"):
        """One ordinary commit on the store branch, made outside the store action."""
        path = self.base/"tamper"
        shutil.rmtree(path, ignore_errors=True)
        h.sh(["git", "clone", "-q", "--branch", BRANCH, f"file://{self.bare}", path])
        edit(path/".tallylock"/"plans")
        h.sh(["git", "add", "-A"], cwd=path)
        h.sh(["git", "commit", "-q", "-m", message], cwd=path)
        h.sh(["git", "push", "-q", "origin", f"HEAD:refs/heads/{BRANCH}"], cwd=path)

    def tip(self):
        return h.sh(["git", "rev-parse", f"refs/heads/{BRANCH}"], cwd=self.bare)

    def put_back(self, tip):
        h.sh(["git", "update-ref", f"refs/heads/{BRANCH}", tip], cwd=self.bare)


def gate_report(result):
    path = Path(result.outputs.get("gate-report") or "/missing")
    return json.loads(path.read_text()) if path.is_file() else {}


def reasons(result):
    return {item["code"]: item["severity"] for item in gate_report(result).get("reasons", [])}
