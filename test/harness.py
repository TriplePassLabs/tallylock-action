"""Run the composite actions of this repository the way a runner does, without a runner.

The steps, their `if:` conditions, their `env:` keys and the input defaults are read from action.yml,
store/action.yml, attach/action.yml and comment/action.yml, so the tests run exactly the phases the actions
run. Uploads and downloads of artifacts are copies into a folder. Workflow commands are read from the log as the
runner reads them, including ::stop-commands::.
"""
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FIXTURE = ROOT/"test"/"fixture"
KINDS = {"action.yml": "check", "store/action.yml": "store", "attach/action.yml": "attach",
         "comment/action.yml": "comment"}
COMMAND = ["python3", "evals/run_eval.py", "--seed", "{seed}"]
IMPORT = "deepeval-test-run-v1:.deepeval/.latest_run_full.json"
GIT_ID = {"GIT_AUTHOR_NAME": "Fixture", "GIT_AUTHOR_EMAIL": "fixture@example.invalid",
          "GIT_COMMITTER_NAME": "Fixture", "GIT_COMMITTER_EMAIL": "fixture@example.invalid"}


def requirements():
    """The requirements files of this action, that of the newest TallyLock last."""
    def key(path):
        final = re.fullmatch(r"tallylock-([0-9.]+)((?:a|b|rc)[0-9]+)?", path.stem)
        return [int(part) for part in final.group(1).split(".")], final.group(2) is None, final.group(2) or ""
    return sorted((ROOT/"requirements").glob("tallylock-*.txt"), key=key)


def sh(cmd, cwd=None, check=True, extra=None):
    environ = dict(os.environ)
    environ.update(GIT_ID)
    environ.update(extra or {})
    result = subprocess.run([str(item) for item in cmd], cwd=cwd, env=environ, capture_output=True, text=True)
    if check and result.returncode != 0:
        raise RuntimeError(f"{cmd} failed: {result.stdout}\n{result.stderr}")
    return result.stdout.strip()


def parse_action(path):
    """inputs (name: default) and steps [{name, id, if, uses, phase, kind, env, with, continue}]."""
    text = Path(path).read_text()
    inputs, steps, section, current, input_name = {}, [], None, None, None
    for line in text.splitlines():
        if re.match(r"^[a-z]+:", line):
            section = line.split(":")[0]
            continue
        if section == "inputs":
            match = re.match(r"^  ([a-z-]+):$", line)
            if match:
                input_name = match.group(1)
            match = re.match(r"^    default: '(.*)'$", line)
            if match:
                inputs[input_name] = match.group(1).replace("''", "'")
            if line.strip() == "default: ${{ github.token }}":
                inputs[input_name] = None
        if section == "runs":
            match = re.match(r"^    - name: (.*)$", line)
            if match:
                current = {"name": match.group(1), "env": [], "with": {}, "if": None, "continue": False}
                steps.append(current)
                continue
            if current is None:
                continue
            stripped = line.strip()
            if stripped.startswith("id: "):
                current["id"] = stripped[4:]
            elif stripped.startswith("if: "):
                current["if"] = stripped[4:]
            elif stripped.startswith("uses: "):
                current["uses"] = stripped[6:].split("@")[0]
            elif stripped == "continue-on-error: true":
                current["continue"] = True
            elif re.match(r"^TL_[A-Z_]+: \$\{\{ inputs\.[a-z-]+ \}\}$", stripped):
                current["env"].append((stripped.split(":")[0], re.search(r"inputs\.([a-z-]+)", stripped).group(1)))
            elif "run.sh" in stripped:
                current["kind"], current["phase"] = stripped.split()[-2:]
            elif re.match(r"^(name|path|if-no-files-found|retention-days): ", stripped) and "uses" in current:
                key, value = stripped.split(": ", 1)
                current["with"][key] = value
    return inputs, steps


def commands(log):
    """The workflow commands a runner would act on: lines starting with :: while commands are not paused."""
    found, paused = [], None
    for line in log.splitlines():
        if paused is not None:
            if line == f"::{paused}::":
                paused = None
            continue
        match = re.match(r"^::stop-commands::(.+)$", line)
        if match:
            paused = match.group(1)
            continue
        if line.startswith("::"):
            found.append(line)
    return found


class Result:
    def __init__(self):
        self.code, self.outputs, self.summary, self.log, self.failed, self.steps = None, {}, "", "", False, []

    def __repr__(self):
        return f"Result(code={self.code}, outputs={self.outputs.get('verdict')}, reasons={self.outputs.get('reasons')})"


def read_outputs(path):
    values, lines = {}, Path(path).read_text().splitlines() if Path(path).exists() else []
    index = 0
    while index < len(lines):
        match = re.match(r"^([A-Za-z0-9_-]+)<<(.+)$", lines[index])
        if match:
            end = lines.index(match.group(2), index + 1)
            values[match.group(1)] = "\n".join(lines[index + 1:end])
            index = end + 1
        else:
            key, _, value = lines[index].partition("=")
            values[key] = value
            index += 1
    return values


class Job:
    """One job: a RUNNER_TEMP, an artifact store shared by the run, and the GitHub variables of the event."""

    def __init__(self, base, artifacts, github, extra_env=None, venv=None):
        self.temp = Path(base)
        if self.temp.exists():
            shutil.rmtree(self.temp)
        self.temp.mkdir(parents=True)
        if venv is not None:
            (self.temp/"tallylock-venv").symlink_to(venv)
        self.artifacts = Path(artifacts)
        self.github = github
        self.extra = extra_env or {}

    def run(self, action, cwd, inputs=None):
        kind = KINDS[action]
        defaults, steps = parse_action(ROOT/action)
        values = {**defaults, **(inputs or {})}
        if values.get("token") is None:
            values["token"] = "test-token"
        result, outputs, failed = Result(), {}, False
        for index, step in enumerate(steps):
            condition = step["if"] or ""
            if failed and "always()" not in condition:
                continue
            match = re.search(r"steps\.([a-z]+)\.outputs\.([a-z-]+) == 'true'", condition)
            if match and outputs.get(match.group(1), {}).get(match.group(2)) != "true":
                continue
            commands = self.temp/"_runner_file_commands"
            commands.mkdir(exist_ok=True)
            out_file, summary = commands/f"set_output_{kind}_{index}", commands/f"step_summary_{kind}_{index}"
            set_env, add_path, state = (commands/f"set_env_{kind}_{index}", commands/f"add_path_{kind}_{index}",
                                        commands/f"save_state_{kind}_{index}")
            for path in (out_file, summary, set_env, add_path, state):
                path.write_text("")
            environ = dict(os.environ)
            environ.update(self.github)
            environ.update(self.extra)
            environ.update({"RUNNER_TEMP": str(self.temp), "RUNNER_OS": "Linux", "GITHUB_OUTPUT": str(out_file),
                            "GITHUB_STEP_SUMMARY": str(summary), "GITHUB_ENV": str(set_env),
                            "GITHUB_PATH": str(add_path), "GITHUB_STATE": str(state),
                            "GITHUB_ACTION_PATH": str(ROOT if kind == "check" else ROOT/kind)})
            for key in [key for key in environ if key.startswith("TL_")]:
                del environ[key]
            for key, name in step["env"]:
                environ[key] = values.get(name, "")
            if "uses" in step:
                ok = self.artifact(step, values, outputs)
                result.steps.append((step["name"], ok))
                failed = failed or (not ok and not step["continue"])
                continue
            proc = subprocess.run(["bash", str(ROOT/"scripts"/"run.sh"), step["kind"], step["phase"]], cwd=cwd,
                                  env=environ, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
            result.log += proc.stdout.decode("utf-8", "replace")
            result.summary += summary.read_text()
            if step.get("id"):
                outputs[step["id"]] = read_outputs(out_file)
            result.steps.append((step["name"], proc.returncode))
            result.code = proc.returncode
            failed = failed or proc.returncode != 0
        result.outputs, result.failed = outputs.get("final", {}), failed
        (self.temp/f"{kind}.log").write_text(result.log)
        return result

    def artifact(self, step, values, outputs):
        def resolve(text):
            text = re.sub(r"\$\{\{ inputs\.([a-z-]+) \}\}", lambda m: values[m.group(1)], text)
            text = re.sub(r"\$\{\{ runner\.temp \}\}", str(self.temp), text)
            return re.sub(r"\$\{\{ steps\.([a-z]+)\.outputs\.([a-z-]+) \}\}",
                          lambda m: outputs.get(m.group(1), {}).get(m.group(2), ""), text)
        name, path = resolve(step["with"]["name"]), resolve(step["with"]["path"])
        stored = self.artifacts/name
        if step["uses"] == "actions/upload-artifact":
            if stored.exists():
                shutil.rmtree(stored)
            stored.mkdir(parents=True)
            items = [Path(item) for item in path.split("\n") if item]
            if len(items) == 1 and items[0].is_dir():
                shutil.copytree(items[0], stored, dirs_exist_ok=True,
                                ignore=lambda _, names: [item for item in names if item.startswith(".")])
            else:
                for item in items:
                    shutil.copyfile(item, stored/item.name)
            return True
        if not stored.is_dir():
            return False
        shutil.copytree(stored, Path(path), dirs_exist_ok=True)
        return True


SERVER = "https://github.invalid"


def stand_ins(base, repo, private=False):
    """The environment in which an action meets the gh and the git of test/mock, and SERVER is the folder server/ of
    base. Both of them, as GitHub for a private repository, answer only to the job's token."""
    config = Path(base)/"gitconfig"
    config.write_text(f'[url "file://{base}/server/"]\n\tinsteadOf = {SERVER}/\n')
    return {"PATH": f"{ROOT/'test'/'mock'}:{os.environ['PATH']}", "MOCK_GH_DIR": str(Path(base)/"gh"),
            "MOCK_GH_GITDIR": str(repo), "MOCK_GH_PRIVATE": "true" if private else "false",
            "GIT_CONFIG_GLOBAL": str(config)}


def make_fixture(path, source=None):
    """A git repository holding a fixture eval, committed on main."""
    path = Path(path)
    if path.exists():
        shutil.rmtree(path)
    shutil.copytree(source or FIXTURE, path)
    (path/".gitignore").write_text(".deepeval/\n.tallylock/\n__pycache__/\n")
    sh(["git", "init", "-q", "-b", "main"], cwd=path)
    sh(["git", "add", "-A"], cwd=path)
    sh(["git", "commit", "-q", "-m", "fixture"], cwd=path)
    return path


def commit(repo, message, edit=None):
    if edit is not None:
        edit(Path(repo))
    sh(["git", "add", "-A"], cwd=repo)
    sh(["git", "commit", "-q", "--allow-empty", "-m", message], cwd=repo)
    return sh(["git", "rev-parse", "HEAD"], cwd=repo)


def break_multiply(repo):
    path = Path(repo)/"src"/"calc.py"
    path.write_text(path.read_text().replace("return a * b", "return a * b + (1 if a == 7 else 0)"))


def fix_multiply(repo):
    path = Path(repo)/"src"/"calc.py"
    path.write_text(path.read_text().replace("return a * b + (1 if a == 7 else 0)", "return a * b"))


def github_env(repo, tag=None, sha=None, event="push", run_id="1000", attempt="1", repository="owner/demo"):
    sha = sha or sh(["git", "rev-parse", f"refs/tags/{tag}" if tag else "HEAD"], cwd=repo)
    return {"GITHUB_SHA": sha, "GITHUB_REF": f"refs/tags/{tag}" if tag else "refs/heads/main",
            "GITHUB_REF_NAME": tag or "main", "GITHUB_EVENT_NAME": event, "GITHUB_REPOSITORY": repository,
            "GITHUB_SERVER_URL": SERVER, "GITHUB_RUN_ID": run_id, "GITHUB_RUN_ATTEMPT": attempt}


def tool_part(page, tool):
    """The part of EVAL_TOOLS.md about one tool."""
    return page.split(f"\n## {tool}\n", 1)[1].split("\n## ", 1)[0]


def tool_workflow(readme, part):
    """The README's pull request workflow with the two steps of such a part, each in the place that the part names: the
    last step of check, and the only one of comment."""
    flow = re.search(r"```yaml\n(name: .*?)```", readme, re.S).group(1)
    steps = [re.sub(r"^   ", "", block, flags=re.M) for block in re.findall(
        r"^   ```yaml\n(.*?)^   ```$", part, re.S | re.M)]
    jobs = flow.split("\n  comment:\n")
    return "\n  comment:\n".join(job[:job.rindex("\n      - ") + 1] + step.rstrip("\n")
                                 for job, step in zip(jobs, steps, strict=True)) + "\n"


class Report:
    """PASS or FAIL lines, one per case; the exit code says whether every case passed."""

    def __init__(self, title):
        self.title, self.failures, self.count = title, [], 0

    def check(self, case, ok, detail=""):
        self.count += 1
        print(f"{'PASS' if ok else 'FAIL'} {self.title} {case}" + (f": {detail}" if not ok and detail else ""),
              flush=True)
        if not ok:
            self.failures.append(case)

    def finish(self):
        print(f"{self.title}: {self.count - len(self.failures)} of {self.count} passed", flush=True)
        return 1 if self.failures else 0


if __name__ == "__main__" and sys.argv[1:] == ["newest-requirements"]:
    print(requirements()[-1].relative_to(ROOT))
