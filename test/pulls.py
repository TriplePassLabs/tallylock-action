"""One repository with its remote, its releases, its workflow runs, a ledger store and one pull request (number 7), for
tb_branch.py and tc_comment.py. Every job gets a fresh clone of the commit of its event, as actions/checkout makes one,
and talks to a stand-in gh, which knows each run and the artifact its check made. The server name is https, so links
are written, and git reads it from a local folder.
"""
import hashlib
import io
import json
import os
import shutil
import sys
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import harness as h  # noqa: E402

SERVER = h.SERVER
BRANCH = "tallylock-ledger"
WORKFLOW = ".github/workflows/tallylock.yml"
# What makes a missing baseline more than a first adoption: the base branch's workflow file asks for them.
ASKS = """name: TallyLock
# made for the tests
jobs:
  check:
    steps:
      - uses: TriplePassLabs/tallylock-action@v2
        with:
          baseline: branch
"""
# Timestamps off: nothing here may need the network except the install.
OFF = {"require-timestamp": "false"}
LOCKED = {"lock": "evals/lock.json", "command": json.dumps(h.COMMAND), "import": h.IMPORT}
PLAIN = {"command": json.dumps([*h.COMMAND, "--plain"]), "score-direction": "higher"}


def make_venv(work, version=None):
    """TallyLock from a requirements file of this action, the newest by default, once for every check job."""
    path = h.ROOT/"requirements"/f"tallylock-{version}.txt" if version else h.requirements()[-1]
    h.sh([sys.executable, "-m", "venv", work/"venv"])
    h.sh([work/"venv"/"bin"/"python", "-m", "pip", "install", "-q", "--disable-pip-version-check", "--require-hashes",
          "--only-binary", ":all:", "--no-deps", "-r", path])
    return work/"venv"


class Pull:
    def __init__(self, head, merge, base="main"):
        self.head, self.merge, self.base = head, merge, base


class Project:
    def __init__(self, work, name, venv, names=None, private=False):
        self.base, self.venv, self.count, self.published, self.ended = work/name, venv, 0, 0, {}
        self.repo = h.make_fixture(self.base/"repo", h.ROOT/"test"/"fixture-noise")
        self.bare = self.base/"server"/"owner"/"demo.git"
        self.bare.mkdir(parents=True)
        h.sh(["git", "init", "-q", "--bare", "-b", "main"], cwd=self.bare)
        self.gh = self.base/"gh"
        self.gh.mkdir()
        self.env = h.stand_ins(self.base, self.repo, private)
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

    def workflow(self, text=ASKS):
        path = self.repo/WORKFLOW
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)

    def model(self, **values):
        path = self.repo/"app"/"model.json"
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
        value = {"head": pull.head, "base": pull.base, **more}
        (self.gh/"pulls.json").write_text(json.dumps({"7": value}))

    # Runs and artifacts, as GitHub keeps them.

    def kept(self, name, default):
        path = self.gh/name
        return json.loads(path.read_text()) if path.exists() else default

    def keep(self, name, value):
        (self.gh/name).write_text(json.dumps(value))

    def run_record(self, run_id, github=None, **values):
        """What GitHub's Actions API says about a run."""
        runs = self.kept("runs.json", {})
        run = runs.setdefault(str(run_id), {})
        if github:
            run.update(event=github["GITHUB_EVENT_NAME"], head_branch=github["GITHUB_REF_NAME"],
                       head_sha=github["GITHUB_SHA"], run_attempt=int(github["GITHUB_RUN_ATTEMPT"]))
        run.update(values)
        self.keep("runs.json", runs)

    def many_runs(self, first, count, sha, event="push"):
        """Runs of main that left no artifact, all at once: cancelled ones, say."""
        self.keep("runs.json", {**self.kept("runs.json", {}), **{str(number): {
            "event": event, "head_branch": "main", "head_sha": sha} for number in range(first, first + count)}})

    def forget(self, *run_ids, runs=True):
        """GitHub deletes the artifacts of these runs, and the runs too unless runs is False."""
        gone = {int(run_id) for run_id in run_ids}
        self.keep("artifacts.json", [item for item in self.kept("artifacts.json", []) if item["run"] not in gone])
        if runs:
            self.keep("runs.json", {key: run for key, run in self.kept("runs.json", {}).items()
                                    if int(key) not in gone})

    def files_of(self, run_id, name="release"):
        """{file name: bytes} of the artifact that the check of a run uploaded."""
        folder = self.base/f"artifacts-{run_id}"/f"tallylock-{name}"
        return {path.name: path.read_bytes() for path in sorted(folder.iterdir())} if folder.is_dir() else {}

    def publish(self, run_id, files, name="release", record=None, **values):
        """GitHub's copy of an artifact. files is {file name: bytes} or the bytes of the zip itself; record changes what
        GitHub says about the run that made it."""
        data = files
        if isinstance(files, dict):
            out = io.BytesIO()
            with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as archive:
                for key, content in files.items():
                    archive.writestr(key, content)
            data = out.getvalue()
        items, run = self.kept("artifacts.json", []), self.kept("runs.json", {})[str(run_id)]
        # On GitHub a newer artifact can have a lower ID. Here it always has.
        made, number = self.clock(), 50000 - self.published
        (self.gh/"zips").mkdir(exist_ok=True)
        (self.gh/"zips"/str(number)).write_bytes(data)
        items.append({"id": number, "run": int(run_id), "name": f"tallylock-{name}", "size_in_bytes": len(data),
                      "expired": False, "created_at": made,
                      "digest": f"sha256:{hashlib.sha256(data).hexdigest()}", "workflow_run": {
                          "id": int(run_id), "repository_id": 1, "head_repository_id": run.get("repository", 1),
                          "head_branch": run["head_branch"], "head_sha": run["head_sha"], **(record or {})}, **values})
        self.keep("artifacts.json", items)

    def clock(self):
        """The time of the next thing that GitHub stores, one second later each time."""
        self.published += 1
        return f"2026-12-01T{self.published // 3600:02d}:{self.published // 60 % 60:02d}:{self.published % 60:02d}Z"

    def not_yet(self, run_id, asked=0, by=None):
        """GitHub before this run has ended. With asked it is going, and ends when somebody has asked for it that often,
        or for the run by, which each look of its check does once. Else GitHub does not list it yet, and it ends with a
        call of what comes back."""
        items, runs = self.kept("artifacts.json", []), self.kept("runs.json", {})
        self.keep("artifacts.json", [item for item in items if item["run"] != run_id])
        if asked:
            self.keep("runs.json", {**runs, str(run_id): {**runs[str(run_id)], "status": "in_progress"}})
            self.keep("later.json", {"path": f"actions/runs/{by or run_id}", "asked": asked, "runs": runs,
                                     "artifacts": items})
        else:
            self.forget(run_id)

        def ends():
            self.run_record(run_id, **runs[str(run_id)])
            self.keep("artifacts.json", [*self.kept("artifacts.json", []), *(
                {**item, "created_at": self.clock()} for item in items if item["run"] == run_id)])
        return ends

    def release(self, tag, run_id):
        """A published release with the files that the check of a run left, whatever that check said."""
        h.sh(["git", "push", "-q", f"file://{self.bare}", tag], cwd=self.repo)
        releases, files = self.kept("releases.json", []), self.files_of(run_id)
        number, made = len(releases) + 1, f"2026-12-02T00:00:{len(releases) + 1:02d}Z"
        folder = self.gh/"assets"/str(number)
        folder.mkdir(parents=True)
        for name, data in files.items():
            (folder/name).write_bytes(data)
        self.keep("releases.json", [*releases, {
            "id": number, "tag_name": tag, "name": tag, "draft": False, "prerelease": False, "created_at": made,
            "published_at": made, "immutable": True, "html_url": f"https://example.invalid/releases/tag/{tag}",
            "assets": [{"name": name} for name in files]}])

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
        github = h.github_env(self.repo, sha=sha, event=event, run_id=str(run_id), attempt=str(attempt))
        return {**github, "GITHUB_REF": ref, "GITHUB_REF_NAME": ref.split("/", 2)[2],
                "GITHUB_WORKFLOW_REF": f"owner/demo/{WORKFLOW}@{ref}"}

    def pull_event(self, pull, run_id, attempt=1, fork=False):
        path = self.base/f"event-{run_id}-{attempt}.json"
        source = "somebody/demo" if fork else "owner/demo"
        path.write_text(json.dumps({"pull_request": {"number": 7, "head": {"sha": pull.head, "repo": {
            "full_name": source}}, "base": {"ref": pull.base}}}))
        github = h.github_env(self.repo, sha=pull.merge, event="pull_request", run_id=str(run_id),
                              attempt=str(attempt))
        return {**github, "GITHUB_REF": "refs/pull/7/merge", "GITHUB_REF_NAME": "7/merge",
                "GITHUB_EVENT_PATH": str(path), "GITHUB_WORKFLOW_REF": f"owner/demo/{WORKFLOW}@refs/pull/7/merge"}

    def group_event(self, sha, run_id):
        """A merge queue's commit for main."""
        path = self.base/f"event-{run_id}-1.json"
        path.write_text(json.dumps({"merge_group": {"head_sha": sha, "base_ref": "refs/heads/main"}}))
        github = h.github_env(self.repo, sha=sha, event="merge_group", run_id=str(run_id))
        ref = "refs/heads/gh-readonly-queue/main/pr-7"
        return {**github, "GITHUB_REF": ref, "GITHUB_REF_NAME": ref[len("refs/heads/"):],
                "GITHUB_EVENT_PATH": str(path), "GITHUB_WORKFLOW_REF": f"owner/demo/{WORKFLOW}@{ref}"}

    def check(self, github, inputs=None, env=None, dirty=False):
        """The check job. GitHub then knows the run and its artifact, if there is one."""
        run_id, attempt, name = github["GITHUB_RUN_ID"], github["GITHUB_RUN_ATTEMPT"], (inputs or {}).get(
            "name", "release")
        clone = self.clone(github["GITHUB_SHA"])
        if dirty:
            (clone/"app"/"model.json").write_text((clone/"app"/"model.json").read_text() + "\n")
        result = self.job("check", run_id, attempt, github, env, self.venv).run(
            "action.yml", clone,
            {"tsa": "false", "repeat": "3", "baseline": "branch", **OFF, **LOCKED, **(inputs or {})})
        self.run_record(run_id, github)
        if ("Upload the receipt file and the gate report", True) in result.steps:
            self.publish(run_id, self.files_of(run_id, name), name)
        if ("Upload why the check stopped", True) in result.steps:
            self.publish(run_id, self.files_of(run_id, f"{name}-stopped"), f"{name}-stopped")
        self.ended[run_id, attempt] = "failure" if result.failed else "success"
        # What GitHub says of the jobs of this attempt while the comment job runs.
        self.keep("jobs.json", {**self.kept("jobs.json", {}), f"{run_id}/{attempt}": [
            {"id": int(run_id) * 10, "name": "check", "conclusion": self.ended[run_id, attempt]},
            {"id": int(run_id) * 10 + 1, "name": "comment", "conclusion": None}]})
        return result

    def store(self, github, inputs=None):
        return self.job("store", github["GITHUB_RUN_ID"], github["GITHUB_RUN_ATTEMPT"], github, None, self.venv).run(
            "store/action.yml", self.base, inputs)

    def record(self, run_id, ref="refs/heads/main", inputs=None, sha=None, env=None, attempt=1, event="push",
               dirty=False):
        """A push, a scheduled run or a manual run on a branch, which records a baseline."""
        return self.check(self.push_event(run_id, attempt, ref=ref, sha=sha, event=event), inputs, env, dirty)

    def again(self, run_id, **more):
        """A person runs a run again. As on GitHub, only the artifact of the newest attempt is listed after that."""
        before = [item["id"] for item in self.kept("artifacts.json", []) if item["run"] == run_id]
        result = self.record(run_id, attempt=2, **more)
        self.keep("artifacts.json", [item for item in self.kept("artifacts.json", []) if item["id"] not in before])
        return result

    def comment(self, github, inputs=None, env=None, label="comment", before=None):
        job = self.job(label, github["GITHUB_RUN_ID"], github["GITHUB_RUN_ATTEMPT"], github, env)
        if before:
            before(job)
        given = {} if (inputs or {}).get("score-direction") else {"lock": "evals/lock.json"}
        ended = self.ended.get((github["GITHUB_RUN_ID"], github["GITHUB_RUN_ATTEMPT"]), "failure")
        result = job.run("comment/action.yml", self.base, {"baseline": "branch", "check-result": ended, **OFF, **given,
                                                           **(inputs or {})})
        state = job.temp/"tallylock"/f"comment-{(inputs or {}).get('name', 'release')}"/"state.json"
        result.state = json.loads(state.read_text()) if state.exists() else {}
        return result

    # What is there now.

    def kept_state(self, kind, run_id, attempt=1, name="release"):
        """The state file that a job left."""
        path = self.base/f"job-{run_id}-{attempt}-{kind}"/"tallylock"/f"{kind}-{name}"/"state.json"
        return json.loads(path.read_text())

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


def diff_link(path, words=None):
    """The link that a summary and a comment give to one file among the changes of the pull request."""
    place = hashlib.sha256(path.encode()).hexdigest()
    return f"[{words or f'`{path}`'}]({SERVER}/owner/demo/pull/7/files#diff-{place})"


def gate_report(result):
    path = Path(result.outputs.get("gate-report") or "/missing")
    return json.loads(path.read_text()) if path.is_file() else {}


def reasons(result):
    return {item["code"]: item["severity"] for item in gate_report(result).get("reasons", [])}
