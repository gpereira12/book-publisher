from __future__ import annotations

import importlib
import json
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

import hub  # noqa: E402
from shared.editorial_receipt import (  # noqa: E402
    GateResult,
    build_editorial_receipt,
    write_editorial_receipt,
)


def _assert_valid_receipt_schema(testcase: unittest.TestCase, payload: dict[str, object]) -> None:
    testcase.assertEqual(payload["schemaVersion"], "1.0.0")
    testcase.assertEqual(payload["projectId"], "livros")
    testcase.assertEqual(payload["targetDir"], str(REPO_ROOT.resolve()))
    testcase.assertEqual(payload["mode"], "editorial")
    testcase.assertIsNone(payload["overlayDir"])
    testcase.assertRegex(str(payload["gitHeadSha"]), re.compile(r"^[0-9a-f]{40}$"))
    testcase.assertIsInstance(payload["gitDirty"], bool)
    testcase.assertIsInstance(payload["strict"], bool)
    testcase.assertIn(payload["status"], ("pass", "fail"))
    testcase.assertIsInstance(payload["exitCode"], int)
    testcase.assertRegex(str(payload["generatedAt"]), re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$"))
    testcase.assertIsInstance(payload["durationMs"], int)
    testcase.assertGreaterEqual(int(payload["durationMs"]), 0)
    testcase.assertIsInstance(payload["gates"], list)
    testcase.assertGreaterEqual(len(payload["gates"]), 1)
    for gate in payload["gates"]:
        testcase.assertIn("name", gate)
        testcase.assertIn(gate["status"], ("pass", "fail"))
        testcase.assertIn("detail", gate)
        testcase.assertIn("durationMs", gate)
    editorial = payload["editorial"]
    testcase.assertIsInstance(editorial, dict)
    testcase.assertIn("bookSlug", editorial)
    testcase.assertIn("stage", editorial)


class TestHubCLI(unittest.TestCase):
    def test_hub_doctor_and_help(self) -> None:
        proc = subprocess.run(
            [sys.executable, str(REPO_ROOT / "hub.py"), "doctor"],
            capture_output=True,
            text=True,
            check=True,
        )
        self.assertIn("fts5", proc.stdout)
        self.assertIn("MCP SDK", proc.stdout)

    def test_hub_doctor_strict_passes_when_complete(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            receipt_path = Path(tmpdir) / "verification-receipt.json"
            proc = subprocess.run(
                [
                    sys.executable,
                    str(REPO_ROOT / "hub.py"),
                    "doctor",
                    "--strict",
                    "--receipt-out",
                    str(receipt_path),
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, msg=proc.stdout + proc.stderr)
            self.assertTrue(receipt_path.exists())
            payload = json.loads(receipt_path.read_text(encoding="utf-8"))
            _assert_valid_receipt_schema(self, payload)
            self.assertTrue(payload["strict"])
            self.assertEqual(payload["status"], "pass")
            self.assertEqual(payload["exitCode"], 0)

    def test_hub_doctor_strict_exits_2_when_binary_missing(self) -> None:
        real_which = shutil.which

        def fake_which(name: str) -> str | None:
            if name == "epubcheck":
                return None
            return real_which(name)

        with tempfile.TemporaryDirectory() as tmpdir:
            receipt_path = Path(tmpdir) / "verification-receipt.json"
            with mock.patch("shared.stack_diagnostics.shutil.which", side_effect=fake_which):
                exit_code = hub.main(["doctor", "--strict", "--receipt-out", str(receipt_path)])
            self.assertEqual(exit_code, 2)
            payload = json.loads(receipt_path.read_text(encoding="utf-8"))
            _assert_valid_receipt_schema(self, payload)
            self.assertEqual(payload["status"], "fail")
            self.assertEqual(payload["exitCode"], 2)
            bin_gate = next(g for g in payload["gates"] if g["name"] == "required-binaries")
            self.assertEqual(bin_gate["status"], "fail")
            self.assertIn("epubcheck", bin_gate["detail"])

    def test_hub_doctor_strict_exits_2_when_python_package_missing(self) -> None:
        real_import = importlib.import_module

        def fake_import(name: str, package: str | None = None):
            if name == "pypdf":
                raise ImportError("No module named 'pypdf'")
            return real_import(name, package)

        with mock.patch("shared.stack_diagnostics.importlib.import_module", side_effect=fake_import):
            exit_code = hub.main(["doctor", "--strict"])
        self.assertEqual(exit_code, 2)

    def test_editorial_receipt_schema_1_0_0(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            out_path = Path(tmpdir) / "nested" / "verification-receipt.json"
            receipt = build_editorial_receipt(
                target_dir=REPO_ROOT,
                strict=True,
                status="pass",
                exit_code=0,
                duration_ms=42,
                gates=[GateResult(name="smoke", status="pass", detail="ok", duration_ms=42)],
                book_slug="cronicas_chinesas",
                stage="ship",
            )
            write_editorial_receipt(receipt, out_path)
            loaded = json.loads(out_path.read_text(encoding="utf-8"))
            _assert_valid_receipt_schema(self, loaded)
            self.assertEqual(loaded["editorial"], {"bookSlug": "cronicas_chinesas", "stage": "ship"})

    def test_hub_status_on_real_book(self) -> None:
        book_dir = REPO_ROOT / "inputs" / "cronicas_chinesas_para_pequenos_guerreiros"
        if not book_dir.exists():
            self.skipTest("Livro piloto ausente")
        proc = subprocess.run(
            [sys.executable, str(REPO_ROOT / "hub.py"), "status", "--book-dir", "cronicas_chinesas_para_pequenos_guerreiros"],
            capture_output=True,
            text=True,
            check=True,
        )
        self.assertIn("Crônicas Chinesas", proc.stdout)


if __name__ == "__main__":
    unittest.main()
