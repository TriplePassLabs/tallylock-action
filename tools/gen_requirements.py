"""Write the hash-pinned requirements files of this action for one TallyLock version, a beta included.

Usage: python tools/gen_requirements.py OUT_DIR TALLYLOCK_VERSION [LINT_SPEC ...]

Writes OUT_DIR/tallylock-VERSION.txt, OUT_DIR/sign/tallylock-VERSION.txt (the sign extra too) and, with a LINT_SPEC,
OUT_DIR/lint.txt. uv resolves TallyLock and its dependencies for CPython 3.11 to 3.14 on manylinux x86_64 and aarch64.
The hashes are PyPI's: every matching wheel, and TallyLock's own sdist for the attestation check. Then every target
downloads both files with --require-hashes for the glibc of ubuntu-22.04 (2.35) and ubuntu-24.04 (2.39). Needs uv, pip
and PyPI.
"""
import json
import re
import subprocess
import sys
import tempfile
import urllib.request
from pathlib import Path

PYS = ["3.11", "3.12", "3.13", "3.14"]
ARCHES = ["x86_64", "aarch64"]
WANT_ABI = {"cp311", "cp312", "cp313", "cp314", "abi3", "none"}
INSTALL = "# Install: pip install --require-hashes --only-binary :all: --no-deps -r THIS_FILE"
WHEELS = ("# Wheels for CPython 3.11 to 3.14 on manylinux x86_64 and aarch64; TallyLock's own sdist hash is\n"
          "# listed too, so it can be compared with the PyPI attestation (README, Supply chain).\n"
          f"{INSTALL}\n# Generated with tools/gen_requirements.py; see README, Supply chain.")


def resolve(spec, targets):
    """(name, version) of every distribution that a target needs, over all targets. One file serves them all, so when a
    new version is not for the oldest Python any more, every target gets the version of the first one that needs it."""
    held = {}
    while True:
        found, differs = {}, {}
        for py, arch in targets:
            asked = "\n".join([spec, *(f"{name}=={version}" for name, version in held.items())])
            result = subprocess.run(["uv", "pip", "compile", "-", "--no-config", "--quiet", "--no-header",
                                     "--no-annotate", "--only-binary", ":all:", "--refresh-package", "tallylock",
                                     "--python-version", py, "--python-platform", f"{arch}-manylinux_2_35"],
                                    input=asked, capture_output=True, text=True)
            if result.returncode != 0:
                sys.exit(f"resolving {asked} failed for CPython {py} {arch}:\n{result.stderr}")
            for name, version in re.findall(r"^([a-z0-9-]+)==([^\s;]+)$", result.stdout, re.M):
                if found.setdefault(name, version) != version:
                    differs[name] = found[name]
        if not differs:
            return sorted(found.items())
        if set(differs) <= set(held):
            sys.exit(f"{spec}: no one version for all targets of {', '.join(sorted(differs))}")
        print("one version for all targets:", *(f"{name} {version}" for name, version in sorted(differs.items())),
              flush=True)
        held |= differs


def wanted(filename, arches):
    if not filename.endswith(".whl"):
        return False
    _, abi, platform = filename[:-4].rsplit("-", 2)
    if not set(abi.split(".")) & WANT_ABI:
        return False
    return platform == "any" or any(item.startswith("manylinux") and item.endswith("_" + arch)
                                    for item in platform.split(".") for arch in arches)


def write(path, header, found, arches):
    lines = [header]
    for name, version in found:
        with urllib.request.urlopen(f"https://pypi.org/pypi/{name}/{version}/json", timeout=60) as response:
            files = json.load(response)["urls"]
        hashes = sorted((item["filename"], item["digests"]["sha256"]) for item in files
                        if wanted(item["filename"], arches) or (name == "tallylock" and item["packagetype"] == "sdist"))
        if not hashes:
            sys.exit(f"PyPI has no wheel of {name} {version} for these targets")
        lines.append(f"{name}=={version} \\")
        lines += [f"    --hash=sha256:{digest}" + (" \\" if index < len(hashes) - 1 else "")
                  for index, (_, digest) in enumerate(hashes)]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n")


def download(path, py, arch, top):
    """Whether pip finds a wheel with a listed hash for every line of a file, for a glibc of 2.top at most."""
    cmd = [sys.executable, "-m", "pip", "download", "--disable-pip-version-check", "--quiet", "--only-binary", ":all:",
           "--no-deps", "--require-hashes", "-r", str(path), "--python-version", py, "--implementation", "cp"]
    for abi in ("cp" + py.replace(".", ""), "abi3", "none"):
        cmd += ["--abi", abi]
    for name in [f"manylinux_2_{number}_{arch}" for number in range(17, top + 1)] + [f"manylinux2014_{arch}"]:
        cmd += ["--platform", name]
    with tempfile.TemporaryDirectory() as folder:
        result = subprocess.run([*cmd, "-d", folder], capture_output=True, text=True)
    print(f"{path.parent.name}/{path.name} CPython {py} {arch} glibc 2.{top}: "
          + ("ok" if result.returncode == 0 else f"FAILED\n{result.stderr}"), flush=True)
    return result.returncode == 0


def main():
    out, version, lint = Path(sys.argv[1]), sys.argv[2], sys.argv[3:]
    targets = [(py, arch) for py in PYS for arch in ARCHES]
    base, sign = out/f"tallylock-{version}.txt", out/"sign"/f"tallylock-{version}.txt"
    write(base, f"# TallyLock {version} and every dependency, pinned with SHA-256 hashes.\n{WHEELS}",
          resolve(f"tallylock=={version}", targets), ARCHES)
    write(sign, f"# TallyLock {version} with the sign extra and every dependency, pinned with SHA-256 hashes.\n"
                f"{WHEELS}",
          resolve(f"tallylock[sign]=={version}", targets), ARCHES)
    if lint:
        write(out/"lint.txt", "# Lint tools for the action's own tests (T-1), pinned with SHA-256 hashes.\n"
              f"# CPython 3.12 on manylinux x86_64 (ubuntu-24.04 runner).\n{INSTALL}",
              resolve("\n".join(lint), [("3.12", "x86_64")]), ["x86_64"])
    results = [download(path, py, arch, top) for path in (base, sign) for py, arch in targets for top in (35, 39)]
    sys.exit(0 if all(results) else 1)


if __name__ == "__main__":
    main()
