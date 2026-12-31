"""Tests for scripts/validate_manifests.py against the real manifests."""

import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


class ValidatorTest(unittest.TestCase):
    def run_validator(self):
        return subprocess.run(
            [sys.executable, str(ROOT / "scripts" / "validate_manifests.py")],
            capture_output=True, text=True, timeout=60)

    def test_validator_passes_on_repo_manifests(self):
        result = self.run_validator()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("checks passed", result.stdout)
        self.assertNotIn("FAIL", result.stdout)

    def test_validator_covers_the_wiring_checks(self):
        out = self.run_validator().stdout
        for phrase in ("liveness probe path", "readiness probe path",
                       "service selector", "resource limits",
                       "not latest", "non-root", "placeholder",
                       "ingress backend", "hpa targets"):
            self.assertIn(phrase, out)

    def test_every_manifest_file_is_checked(self):
        out = self.run_validator().stdout
        manifests = sorted((ROOT / "k8s").rglob("*.yaml"))
        self.assertGreaterEqual(len(manifests), 12)
        for path in manifests:
            self.assertIn(path.relative_to(ROOT).as_posix(), out)


if __name__ == "__main__":
    unittest.main()
