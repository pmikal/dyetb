"""Local Action integration tests. Run with python -m unittest action.test_shadow."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from action import shadow


class ShadowTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.work = Path(tmp.name)
        self.root = self.work / "repo"
        self.root.mkdir()
        self.outputs = self.work / "outputs"
        env = dict(GITHUB_REPOSITORY="sample/project", GITHUB_RUN_ID="12", GITHUB_RUN_ATTEMPT="2",
                   DYETB_MODE="shadow", DYETB_PR_HEAD_SHA="a" * 40, DYETB_START="", RUNNER_OS="Linux",
                   DYETB_RESTORED="false", DYETB_DETAILS="false",
                   PR_NUMBER="42", RUNNER_TEMP=tmp.name, GITHUB_OUTPUT=str(self.outputs),
                   GITHUB_STEP_SUMMARY=str(self.work / "summary"),
                   DYETB_PATH=str(self.root), DYETB_SAMPLE="100", DYETB_BUDGET="1m",
                   DYETB_GROUP="D", DYETB_INTENT="", DYETB_PR_BASE_SHA="", DYETB_BASE="", DYETB_NO_FORK="true", INSTALL="none")
        override = patch.dict(os.environ, env)
        override.start()
        self.addCleanup(override.stop)

    def read(self):
        outputs = dict(line.split("=", 1) for line in self.outputs.read_text().splitlines())
        metrics = json.loads(Path(outputs["metrics"]).read_text())
        self.assertEqual(outputs["status"], metrics["status"])
        self.assertEqual(metrics["group"], "D")
        self.assertEqual(metrics["ci_run_id"], 12)
        self.assertEqual(metrics["ci_attempt"], 2)
        self.assertEqual(metrics["revision_id"], hashlib.sha256(b"a" * 40).hexdigest()[:24])
        self.assertEqual(metrics["project_id"], hashlib.sha256(str(self.root).encode()).hexdigest()[:10])
        self.assertNotIn("a" * 40, json.dumps(metrics))
        self.assertNotIn("locator", metrics)
        self.assertEqual(metrics["cache"]["restored"], os.environ["DYETB_RESTORED"] == "true")
        self.assertGreaterEqual(metrics["setup_s"], 0)
        self.assertGreaterEqual(metrics["action_s"], metrics["setup_s"])
        self.assertIn(metrics["status"], (self.work / "summary").read_text())
        self.assertNotIn("sample/project", json.dumps(metrics))
        self.assertNotIn(str(self.root), json.dumps(metrics))
        return outputs

    def test_shared_cache_prefix_and_sampling(self):
        for mode, percent, selected in (("shadow", "100", "true"), ("warm", "100", "false"),
                                        ("check", "100", "false"), ("shadow", "0", "false")):
            with patch.dict(os.environ, DYETB_MODE=mode, DYETB_SAMPLE=percent, DYETB_PATH="./"):
                shadow.prepare()
            data = dict(line.split("=", 1) for line in self.outputs.read_text().splitlines())
            py = f"{sys.version_info.major}.{sys.version_info.minor}"
            self.assertEqual(data["cache-prefix"],
                             f"dyetb-{shadow.__version__}-f{shadow.CACHE_FORMAT}-Linux-py{py}-3a52ce78-")
            self.assertEqual(data["selected"], selected)

    def test_excluded_pr_skips_install_and_still_records_metrics(self):
        os.environ["DYETB_SAMPLE"] = "0"
        with patch.object(shadow, "install") as installer:
            self.assertEqual(shadow.main(), 0)
            installer.assert_not_called()
        outputs = self.read()
        self.assertEqual(outputs["status"], "sampled_out")
        self.assertEqual(outputs["report"], "")

    def test_install_failure_is_measured(self):
        with patch.object(shadow, "install", side_effect=subprocess.CalledProcessError(1, "install")):
            self.assertEqual(shadow.main(), 2)
        self.assertEqual(self.read()["status"], "error")

    def test_measurement_without_source_changes(self):
        def git(*args):
            return subprocess.check_output(["git", *args], cwd=self.root, text=True).strip()

        git("init", "-q")
        git("-c", "user.name=Example", "-c", "user.email=example@example.org",
            "commit", "-qm", "empty", "--allow-empty")
        os.environ["DYETB_PR_BASE_SHA"] = git("rev-parse", "HEAD")
        with patch.object(shadow, "install") as installer:
            self.assertEqual(shadow.main(), 0)
            installer.assert_called_once()
        outputs = self.read()
        self.assertEqual(outputs["status"], "nothing_judged")
        self.assertEqual(outputs["exit-code"], "4")
        self.assertNotIn("locator", json.loads(Path(outputs["report"]).read_text()))
        with patch.dict(os.environ, DYETB_RESTORED="true", DYETB_DETAILS="true"), patch.object(shadow, "install"):
            self.assertEqual(shadow.main(), 0)
            details = json.loads(Path(self.read()["report"]).read_text())
            self.assertEqual(details["locator"], dict(pr_number=42, head_sha="a" * 40,
                                                     base=git("rev-parse", "HEAD"), run_id=12, attempt=2))

    def test_manifest_is_relative_to_project(self):
        os.environ["DYETB_INTENT"] = "checks/requirements.json"
        with patch.object(shadow, "install"), patch.object(shadow.subprocess, "run", side_effect=OSError) as cli:
            with self.assertRaises(OSError):
                shadow.main()
        args = cli.call_args.args[0]
        self.assertEqual(args[args.index("--intent") + 1], str(self.root.resolve() / "checks/requirements.json"))

    def test_manifest_stays_in_project(self):
        os.environ["DYETB_INTENT"] = "../outside.json"
        with patch.object(shadow, "install") as installer:
            self.assertEqual(shadow.main(), 2)
            installer.assert_not_called()
        self.assertEqual(self.read()["status"], "error")

    def test_merge_uses_first_parent(self):
        with patch.object(shadow.subprocess, "check_output", return_value="tree t\nparent a\nparent b\n\nparent c"):
            self.assertEqual(shadow.base_ref(self.root, {"DYETB_PR_BASE_SHA": "old"}), "a")
            self.assertEqual(shadow.base_ref(self.root, {"DYETB_BASE": "explicit"}), "explicit")
