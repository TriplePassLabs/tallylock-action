"""Write the hash-pinned requirements files of this action.

Usage: python tools/gen_requirements.py OUT_DIR TALLYLOCK_VERSION [LINT_SPEC ...]

Resolves TallyLock and its dependencies with pip for CPython 3.11 to 3.14 on manylinux x86_64 and aarch64,
takes every matching wheel's SHA-256 from PyPI (and TallyLock's own sdist, for the attestation check), writes
requirements/tallylock-VERSION.txt, then checks that every target downloads with --require-hashes for the
glibc of ubuntu-22.04 (2.35) and ubuntu-24.04 (2.39). Needs network access to PyPI only.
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


def platforms(arch, top):
    return [f"manylinux_2_{n}_{arch}" for n in range(17, top + 1)] + [f"manylinux2014_{arch}"]


def download(spec, py, arch, top, dest):
    abi = "cp" + py.replace(".", "")
    cmd = [sys.executable, "-m", "pip", "download", "--disable-pip-version-check", "--only-binary", ":all:",
           "--python-version", py, "--implementation", "cp", "--abi", abi, "--abi", "abi3", "--abi", "none",
           "-d", str(dest)]
    for name in platforms(arch, top):
        cmd += ["--platform", name]
    return subprocess.run(cmd + spec, capture_output=True, text=True)


def normalize(name):
    return re.sub(r"[-_.]+", "-", name).lower()


def resolve(spec, targets):
    """(name, version) of every distribution pip picks, over all targets."""
    found = set()
    for py, arch in targets:
        with tempfile.TemporaryDirectory() as folder:
            result = download([spec], py, arch, 39, folder)
            if result.returncode != 0:
                sys.exit(f"resolving {spec} failed for CPython {py} {arch}:\n{result.stderr}")
            for path in Path(folder).iterdir():
                match = re.match(r"([A-Za-z0-9_.]+)-([0-9][^-]*)-", path.name)
                found.add((normalize(match.group(1)), match.group(2)))
    return found


def wanted(filename, arches):
    if not filename.endswith(".whl"):
        return False
    _, abi, platform = filename[:-4].split("-")[-3:]
    if not set(abi.split(".")) & WANT_ABI:
        return False
    return platform == "any" or any(item.startswith("manylinux") and item.endswith("_" + arch)
                                    for item in platform.split(".") for arch in arches)


def write(path, header, found, arches, sdist_for=()):
    lines = [header]
    for name, version in sorted(found):
        with urllib.request.urlopen(f"https://pypi.org/pypi/{name}/{version}/json", timeout=60) as response:
            files = json.load(response)["urls"]
        hashes = sorted((item["filename"], item["digests"]["sha256"]) for item in files
                        if wanted(item["filename"], arches) or (name in sdist_for and item["packagetype"] == "sdist"))
        lines.append(f"{name}=={version} \\")
        lines += [f"    --hash=sha256:{digest}" + (" \\" if index < len(hashes) - 1 else "")
                  for index, (_, digest) in enumerate(hashes)]
    path.write_text("\n".join(lines) + "\n")


def main():
    out, version, lint = Path(sys.argv[1]), sys.argv[2], sys.argv[3:]
    out.mkdir(parents=True, exist_ok=True)
    target = out/f"tallylock-{version}.txt"
    header = (f"# TallyLock {version} and every dependency, pinned with SHA-256 hashes.\n"
              "# Wheels for CPython 3.11 to 3.14 on manylinux x86_64 and aarch64; TallyLock's own sdist hash is\n"
              "# listed too, so it can be compared with the PyPI attestation (README, Supply chain).\n"
              "# Install: pip install --require-hashes --only-binary :all: --no-deps -r THIS_FILE\n"
              "# Generated with tools/gen_requirements.py; see README, Supply chain.")
    write(target, header, resolve(f"tallylock=={version}", [(py, arch) for py in PYS for arch in ARCHES]),
          ARCHES, sdist_for={"tallylock"})
    if lint:
        found = set()
        for spec in lint:
            found |= resolve(spec, [("3.12", "x86_64")])
        write(out/"lint.txt", "# Lint tools for the action's own tests (T-1), pinned with SHA-256 hashes.\n"
              "# CPython 3.12 on manylinux x86_64 (ubuntu-24.04 runner).\n"
              "# Install: pip install --require-hashes --only-binary :all: --no-deps -r THIS_FILE", found, ["x86_64"])
    failed = 0
    for py in PYS:
        for arch in ARCHES:
            for top in (35, 39):
                with tempfile.TemporaryDirectory() as folder:
                    result = download(["--no-deps", "--require-hashes", "-r", str(target)], py, arch, top, folder)
                print(f"CPython {py} {arch} glibc 2.{top}: {'ok' if result.returncode == 0 else 'FAILED'}")
                failed += result.returncode != 0
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
