from __future__ import annotations

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

EDIT_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = EDIT_DIR.parent
if str(EDIT_DIR) not in sys.path:
    sys.path.insert(0, str(EDIT_DIR))

from rules.style_sheet import get_protected_terms, load_style_sheet
from rules.text_diff_guard import evaluate_text_diff_guard


SAMPLE_STYLE_SHEET = {
    "grafia_estrita": {"Sai Weng": ["Saiweng"], "Han Xin": ["Hanxin"]},
    "nomes_proprios_protegidos": ["Sai Weng", "Han Xin"],
    "glossario_protegido": ["塞翁失馬", "bambu"],
}


class TestTextDiffGuard(unittest.TestCase):
    def test_safe_revision_passes(self) -> None:
        orig = (
            "# Capítulo 1\n\n"
            "Sai Weng olhou para o bambu antigo e sorriu com serenidade.\n\n"
            "> *Provérbio 塞翁失馬 — A perda pode ser bênção.*\n"
        )
        rev = (
            "# Capítulo 1\n\n"
            "Sai Weng olhou para o bambu antigo e sorriu, com serenidade.\n\n"
            "> *Provérbio 塞翁失馬 — A perda pode ser bênção.*\n"
        )
        rep = evaluate_text_diff_guard(orig, rev, style_sheet=SAMPLE_STYLE_SHEET)
        self.assertTrue(rep.passed)
        self.assertEqual(rep.issues, [])
        self.assertLessEqual(rep.lexical_drift_ratio, 0.15)

    def test_blocks_protected_term_drift(self) -> None:
        orig = "Sai Weng encontrou Han Xin sob o bambu do jardim."
        rev = "Saiweng encontrou Han Xin sob o bambu do jardim."
        rep = evaluate_text_diff_guard(orig, rev, style_sheet=SAMPLE_STYLE_SHEET)
        self.assertFalse(rep.passed)
        codes = {i.code for i in rep.issues}
        self.assertIn("PROTECTED_TERM_DRIFT", codes)

    def test_blocks_glossary_term_drift(self) -> None:
        orig = "O conto cita o provérbio 塞翁失馬 antes do amanhecer."
        rev = "O conto cita o provérbio antigo antes do amanhecer."
        rep = evaluate_text_diff_guard(orig, rev, style_sheet=SAMPLE_STYLE_SHEET)
        self.assertFalse(rep.passed)
        self.assertTrue(any(i.code == "PROTECTED_TERM_DRIFT" for i in rep.issues))

    def test_blocks_mutated_literal_quote(self) -> None:
        orig = (
            "Texto introdutório.\n\n"
            "> Citação literal que não deve ser alterada.\n\n"
            "Texto final."
        )
        rev = (
            "Texto introdutório.\n\n"
            "> Citação literal que foi modificada silenciosamente.\n\n"
            "Texto final."
        )
        rep = evaluate_text_diff_guard(orig, rev, style_sheet=SAMPLE_STYLE_SHEET)
        self.assertFalse(rep.passed)
        self.assertTrue(any(i.code == "QUOTE_MUTATED" for i in rep.issues))

    def test_blocks_excessive_lexical_drift_unless_allowed(self) -> None:
        orig = " ".join(f"palavra{i}" for i in range(40))
        rev = " ".join(f"outra{i}" for i in range(40))
        rep_blocked = evaluate_text_diff_guard(orig, rev, style_sheet={})
        self.assertFalse(rep_blocked.passed)
        self.assertTrue(any(i.code == "LEXICAL_DRIFT_EXCEEDED" for i in rep_blocked.issues))

        rep_allowed = evaluate_text_diff_guard(
            orig, rev, style_sheet={}, allow_structural_rewrite=True
        )
        self.assertTrue(rep_allowed.passed)

    def test_book_style_sheet_protects_names_and_glossary(self) -> None:
        sheet = load_style_sheet(
            REPO_ROOT / "inputs" / "cronicas_chinesas_para_pequenos_guerreiros" / "style_sheet.yaml"
        )
        protected = get_protected_terms(sheet)
        self.assertIn("Sai Weng", protected["nomes_proprios_protegidos"])
        self.assertIn("Han Xin", protected["nomes_proprios_protegidos"])
        self.assertIn("塞翁失馬", protected["glossario_protegido"])

    def test_cli_compare_diff_guard_strict_exits_2_on_violation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            bdir = root / "inputs" / "livro_guard"
            bdir.mkdir(parents=True)
            (bdir / "style_sheet.yaml").write_text(
                "nomes_proprios_protegidos:\n  - 'Sai Weng'\n", encoding="utf-8"
            )
            (bdir / "texto_original.md").write_text(
                "Sai Weng caminhou pela montanha.\n\n> Citação fixa.\n", encoding="utf-8"
            )
            (bdir / "texto_revisado.md").write_text(
                "Saiweng caminhou pela montanha.\n\n> Citação alterada.\n", encoding="utf-8"
            )
            proc = subprocess.run(
                [
                    sys.executable,
                    str(EDIT_DIR / "main.py"),
                    "--book-dir",
                    "livro_guard",
                    "--compare",
                    "--diff-guard",
                    "--strict",
                ],
                cwd=str(root),
                capture_output=True,
                text=True,
            )
            self.assertEqual(proc.returncode, 2)
            self.assertIn("PROTECTED_TERM_DRIFT", proc.stderr)
            self.assertIn("QUOTE_MUTATED", proc.stderr)


if __name__ == "__main__":
    unittest.main()
