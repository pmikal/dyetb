"""GitHub observation mode. Invoke with python -I so the checkout cannot shadow dyetb."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time

TOOL = Path(__file__).resolve().parents[1] / "tool"
sys.path.insert(0, str(TOOL))
from dyetb import CACHE_FORMAT
from dyetb.xcache import KEY_SEED
from dyetb.observe import digest, selected


def install(root, command, work):
    """Use the job's Python, matching the check action's auto/none/custom install contract."""
    pip = [sys.executable, "-m", "pip", "install", "--disable-pip-version-check", "-q"]
    subprocess.run([*pip, str(TOOL)], check=True, cwd=work)
    if command == "none":
        return
    if command != "auto":
        subprocess.run(["bash", "-c", command], check=True, cwd=root)
        return
    requirements = sorted(root.glob("requirements*.txt"))
    for req in requirements:
        subprocess.run([*pip, "-r", req.name], check=True, cwd=root)
    if not requirements and any((root / p).is_file() for p in ("pyproject.toml", "setup.py")):
        subprocess.run([*pip, "-e", "."], check=True, cwd=root)


def base_ref(root, env):
    if env.get("DYETB_BASE"):
        return env["DYETB_BASE"]
    if env.get("DYETB_PR_BASE_SHA"):
        # pull_request checks out a generated merge. Its first parent is the
        # exact base for this run, even if the event's base SHA is outdated.
        commit = subprocess.check_output(["git", "cat-file", "-p", "HEAD"], cwd=root, text=True)
        headers = commit.split("\n\n", 1)[0].splitlines()
        parents = [line.split()[1] for line in headers if line.startswith("parent ")]
        return parents[0] if len(parents) == 2 else env["DYETB_PR_BASE_SHA"]
    return None


def output(**values):
    with open(os.environ["GITHUB_OUTPUT"], "a") as stream:
        for name, value in values.items():
            print(f"{name.replace('_', '-')}={value}", file=stream)


def selection(env):
    key = env["GITHUB_REPOSITORY"] + ("#" + env["PR_NUMBER"] if env.get("PR_NUMBER") else "@" + env["GITHUB_SHA"])
    return key, int(env["DYETB_SAMPLE"])


def prepare():
    """Compute one prefix for warm, check and shadow, before any project code runs."""
    started = time.monotonic()
    env = os.environ
    path = os.path.normpath(env["DYETB_PATH"])
    suffix = hashlib.sha1(path.encode()).hexdigest()[:8]
    version = f"{sys.version_info.major}.{sys.version_info.minor}"
    # KEY_SEED, not dyetb's version: a new dyetb restores the cache unless the cache format changed
    prefix = f"dyetb-{KEY_SEED}-f{CACHE_FORMAT}-{env['RUNNER_OS']}-py{version}-{suffix}-"
    sampled = env["DYETB_MODE"] == "shadow" and selected(*selection(env))
    output(cache_prefix=prefix, selected=str(sampled).lower(), started=started)


def main():
    env = os.environ
    started = float(env.get("DYETB_START") or time.monotonic())
    root = Path(env["DYETB_PATH"]).resolve()
    work = Path(tempfile.mkdtemp(prefix="dyetb-", dir=env["RUNNER_TEMP"]))
    out = work / "observation"
    project = hashlib.sha256(os.path.normpath(env["DYETB_PATH"]).encode()).hexdigest()[:10]
    output(directory=out, artifact=f"dyetb-{project}-{env['GITHUB_RUN_ID']}-{env['GITHUB_RUN_ATTEMPT']}")
    key, percent = selection(env)
    base = None
    head = env.get("DYETB_PR_HEAD_SHA") or env["GITHUB_SHA"]
    # Even excluded PRs get a metrics record. Use the same code for the
    # sampler and the CLI, including when pip was skipped.
    command = [sys.executable, "-m", "dyetb", "observe", str(root), "--key", key,
               "--group", env.get("DYETB_GROUP", "observation"),
               "--sample", str(percent), "--out", str(out), "--budget", env["DYETB_BUDGET"]]
    if selected(key, percent):
        try:
            if env.get("DYETB_INTENT"):
                manifest = Path(env["DYETB_INTENT"])
                if manifest.is_absolute() or not (root / manifest).resolve().is_relative_to(root):
                    raise OSError("Intent manifest must be project-relative")
                command.extend(["--intent", str(root / manifest)])
            base = base_ref(root, env)
            if base:
                command.extend(["--base", base])
            install(root, env["INSTALL"], work)
        except (OSError, subprocess.SubprocessError):
            command.append("--setup-failed")
    if env["DYETB_NO_FORK"] == "true":
        command.append("--no-fork")
    paths = os.pathsep.join(filter(None, [str(TOOL), env.get("PYTHONPATH")]))
    setup_s = time.monotonic() - started
    rc = subprocess.run(command, cwd=work, env=dict(env, PYTHONPATH=paths)).returncode
    result = json.loads((out / "metrics.json").read_text())
    status = result["status"]
    if status not in {"complete", "partial", "nothing_judged", "error", "sampled_out"}:
        raise ValueError("Invalid status")
    run_id, attempt = int(env["GITHUB_RUN_ID"]), int(env["GITHUB_RUN_ATTEMPT"])
    result.update(ci_run_id=run_id, ci_attempt=attempt, project_id=project, revision_id=digest(head)[:24],
                  setup_s=round(setup_s, 3), action_s=round(time.monotonic() - started, 3))
    result["cache"]["restored"] = env.get("DYETB_RESTORED") == "true"
    (out / "metrics.json").write_text(json.dumps(result, indent=2, sort_keys=True) + "\n")
    report = out / "report.json"
    if env.get("DYETB_DETAILS") == "true" and report.is_file():
        details = json.loads(report.read_text())
        details["locator"] = dict(pr_number=int(env["PR_NUMBER"]) if env.get("PR_NUMBER") else None,
                                  head_sha=head, base=base, run_id=run_id, attempt=attempt)
        report.write_text(json.dumps(details, indent=1) + "\n")
    code = result.get("check_exit")
    output(status=status, findings=len(result.get("findings", [])), metrics=out / "metrics.json",
           exit_code=code if type(code) is int else "",
           report=out / "report.json" if (out / "report.json").is_file() else "")
    if env.get("GITHUB_STEP_SUMMARY"):
        with open(env["GITHUB_STEP_SUMMARY"], "a") as summary:
            judged, count = int(result["judged"]), len(result["findings"])
            print(f"**dyetb observation** · {status} · {judged} breaks judged · "
                  f"{count} finding{'s' if count != 1 else ''}", file=summary)
    return rc


if __name__ == "__main__":
    try:
        sys.exit(prepare() if sys.argv[1:] == ["prepare"] else main())
    except (OSError, ValueError, KeyError, subprocess.SubprocessError):
        sys.exit(2)
