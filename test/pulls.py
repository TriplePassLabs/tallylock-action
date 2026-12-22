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
WORKFLOW = ".github/workflows/tallylock.yml"
# Timestamps off: nothing here may need the network except the install.
OFF = {"require-timestamp": "false"}
LOCKED = {"lock": "evals/lock.json", "command": json.dumps(h.COMMAND), "import": h.IMPORT}
PLAIN = {"command": json.dumps([*h.COMMAND, "--plain"]), "score-direction": "higher"}


def make_venv(work):
    """TallyLock from the newest requirements file of this action, once for every check job."""
    path = h.newest_requirements()
    h.sh([sys.executable, "-m", "venv", work/"venv"])
    h.sh([work/"venv"/"bin"/"python", "-m", "pip", "install", "-q", "--disable-pip-version-check", "--require-hashes",
          "--only-binary", ":all:", "--no-deps", "-r", path])
    return work/"venv"


class Pull:
    def __init__(self, head, merge, base="main"):
        self.head, self.merge, self.base = head, merge, base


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

    def commit(self, message, edit=None, date=None, **values):
        """A commit on main, pushed. date sets when it was made."""
        if edit:
            edit()
        if values:
            self.model(**values)
        sha = h.commit(self.repo, message)
        if date:
            h.sh(["git", "commit", "-q", "--amend", "--no-edit", "--allow-empty"], cwd=self.repo,
                 extra={"GIT_COMMITTER_DATE": date})
            sha = h.sh(["git", "rev-parse", "HEAD"], cwd=self.repo)
        h.sh(["git", "push", "-q", "-f", f"file://{self.bare}", "main"], cwd=self.repo)
        return sha

    def pull(self, base=None, edit=None, into="main", **values):
        """A pull request head on top of base (default: the tip of the branch into) and GitHub's test merge of it."""
        base = base or h.sh(["git", "rev-parse", into], cwd=self.repo)
        h.sh(["git", "checkout", "-q", "--detach", base], cwd=self.repo)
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
        found = Pull(head, merge, into)
        h.sh(["git", "push", "-q", "-f", f"file://{self.bare}", f"{merge}:refs/pull/7/merge",
              f"{head}:refs/pull/7/head"], cwd=self.repo)
        self.head(found)
        return found

    def head(self, pull, **more):
        """What GitHub says about pull request 7 now."""
        names = h.sh(["git", "diff", "--name-only", f"{pull.merge}^1", pull.merge], cwd=self.repo).splitlines()
        value = {"head": pull.head, "base": pull.base, "files": [{"filename": name} for name in names], **more}
        (self.gh/"pulls.json").write_text(json.dumps({"7": value}))

    def run_record(self, run_id, attempt=1, **values):
        """What GitHub's Actions API says about a run; a None value removes it."""
        path = self.gh/"runs.json"
        runs = json.loads(path.read_text()) if path.exists() else {}
        if values.get("jobs", "") is None:
            runs.pop(str(run_id), None)
        else:
            run = runs.setdefault(str(run_id), {"path": WORKFLOW, "jobs": {}})
            run["run_attempt"] = max(attempt, run.get("run_attempt", 0))
            run["jobs"][str(attempt)] = values.pop("jobs", [{"name": "store", "conclusion": None}])
            run.update(values)
        path.write_text(json.dumps(runs))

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
        return {**github, "GITHUB_REF": ref, "GITHUB_REF_NAME": ref.split("/", 2)[2],
                "GITHUB_WORKFLOW_REF": f"owner/demo/{WORKFLOW}@{ref}"}

    def pull_event(self, pull, run_id, attempt=1, fork=False):
        path = self.base/f"event-{run_id}-{attempt}.json"
        source = "somebody/demo" if fork else "owner/demo"
        path.write_text(json.dumps({"pull_request": {"number": 7, "head": {"sha": pull.head, "repo": {
            "full_name": source}}, "base": {"ref": pull.base}}}))
        github = h.github_env(self.repo, sha=pull.merge, event="pull_request", run_id=str(run_id),
                              attempt=str(attempt), server=SERVER)
        return {**github, "GITHUB_REF": "refs/pull/7/merge", "GITHUB_REF_NAME": "7/merge",
                "GITHUB_EVENT_PATH": str(path), "GITHUB_WORKFLOW_REF": f"owner/demo/{WORKFLOW}@refs/pull/7/merge"}

    def group_event(self, sha, run_id):
        """A merge queue's commit for main."""
        path = self.base/f"event-{run_id}-1.json"
        path.write_text(json.dumps({"merge_group": {"head_sha": sha, "base_ref": "refs/heads/main"}}))
        github = h.github_env(self.repo, sha=sha, event="merge_group", run_id=str(run_id), server=SERVER)
        ref = "refs/heads/gh-readonly-queue/main/pr-7"
        return {**github, "GITHUB_REF": ref, "GITHUB_REF_NAME": ref[len("refs/heads/"):],
                "GITHUB_EVENT_PATH": str(path), "GITHUB_WORKFLOW_REF": f"owner/demo/{WORKFLOW}@{ref}"}

    def check(self, github, inputs=None, env=None):
        run_id, attempt = github["GITHUB_RUN_ID"], github["GITHUB_RUN_ATTEMPT"]
        return self.job("check", run_id, attempt, github, env, self.venv).run(
            "action.yml", self.clone(github["GITHUB_SHA"]),
            {"tsa": "false", "repeat": "3", "baseline": "branch", **OFF, **LOCKED, **(inputs or {})})

    def store(self, github, inputs=None):
        return self.job("store", github["GITHUB_RUN_ID"], github["GITHUB_RUN_ATTEMPT"], github, None, self.venv).run(
            "store/action.yml", self.base, inputs)

    def record(self, run_id, ref="refs/heads/main", inputs=None, sha=None, env=None, attempt=1):
        """A push of a branch: check, then store, with GitHub's record of the run."""
        github = self.push_event(run_id, attempt, ref=ref, sha=sha)
        self.run_record(run_id, attempt, event="push", head_branch=github["GITHUB_REF_NAME"],
                        head_sha=github["GITHUB_SHA"])
        check, store = self.check(github, inputs, env), self.store(github)
        self.run_record(run_id, attempt, jobs=[{"name": "check", "conclusion": "success"}, {
            "name": "store", "conclusion": "failure" if store.failed else "success"}])
        return check, store

    def comment(self, github, inputs=None, env=None, label="comment", before=None):
        job = self.job(label, github["GITHUB_RUN_ID"], github["GITHUB_RUN_ATTEMPT"], github, env)
        if before:
            before(job)
        given = {} if (inputs or {}).get("score-direction") else {"lock": "evals/lock.json"}
        result = job.run("comment/action.yml", self.base, {"baseline": "branch", **OFF, **given, **(inputs or {})})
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

    def plant(self, folder_of, gate, edit=None):
        """Copy a plan folder into the store by hand and add gate reports to it: {file name: change of the context}.
        Reports that are stored already stay as they are."""
        def add(folder):
            target = folder/folder_of.name
            value = json.loads(sorted((folder_of/"gates").iterdir())[0].read_text())
            shutil.copytree(folder_of, target, dirs_exist_ok=True, ignore=lambda *_: ["gates"])
            (target/"gates").mkdir(exist_ok=True)
            for name, change in gate.items():
                report = {**value, "context": {**value["context"], **change}}
                (target/"gates"/name).write_text(json.dumps(report))
            if edit:
                edit(target)
        self.edit_store(add, "planted by hand")

    def plans_at(self, commit, name="kept"):
        """The plans folder of the store as it stood at a store commit, copied out."""
        path = self.base/name
        shutil.rmtree(path, ignore_errors=True)
        h.sh(["git", "clone", "-q", "--no-checkout", f"file://{self.bare}", path])
        h.sh(["git", "fetch", "-q", "origin", commit], cwd=path)
        h.sh(["git", "checkout", "-q", "--detach", commit], cwd=path)
        return path/".tallylock"/"plans"

    def tip(self):
        return h.sh(["git", "rev-parse", f"refs/heads/{BRANCH}"], cwd=self.bare)

    def put_back(self, tip):
        h.sh(["git", "update-ref", f"refs/heads/{BRANCH}", tip], cwd=self.bare)


def gate_report(result):
    path = Path(result.outputs.get("gate-report") or "/missing")
    return json.loads(path.read_text()) if path.is_file() else {}


def reasons(result):
    return {item["code"]: item["severity"] for item in gate_report(result).get("reasons", [])}
