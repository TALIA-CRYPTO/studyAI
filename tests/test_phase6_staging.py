"""Regression tests for the synthetic staging gate's reporting and safety."""
import tempfile
from pathlib import Path
import unittest
from unittest.mock import patch

from scripts import staging_check


class StagingGateTests(unittest.TestCase):
    def test_expected_denials_do_not_count_as_failure(self):
        samples = [{"ms": n, "status": code, "ok": good}
                   for n, code, good in [(1, 200, True), (2, 404, True), (5, 503, False)]]
        result = staging_check.summarize(samples, 1.0)
        self.assertEqual(result["failed"], 1)
        self.assertEqual(result["statuses"], {"200":1, "404":1, "503":1})
        self.assertEqual(result["p95_ms"], 5)
        self.assertEqual(result["requests_per_second"], 3)

    def test_output_cannot_overwrite_existing_path(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)/"existing"
            path.mkdir()
            sentinel = path/"staging_result.json"
            sentinel.write_text("untouched")
            with patch.object(staging_check, "exercise") as exercise:
                with self.assertRaises(FileExistsError):
                    staging_check.run(path)
                exercise.assert_not_called()
            self.assertEqual(sentinel.read_text(), "untouched")

    def test_setup_failure_fails_closed_without_exposing_error_text(self):
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp)/"new"
            with patch.object(staging_check, "exercise", side_effect=RuntimeError("synthetic private value")):
                self.assertFalse(staging_check.run(output))
            result = (output/"staging_result.json").read_text()
            self.assertNotIn("synthetic private value", result)
            self.assertIn('"passed": false', result)
