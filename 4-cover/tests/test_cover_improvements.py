from __future__ import annotations

import sys
import unittest
from pathlib import Path

COVER_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = COVER_DIR.parent
for p in (str(REPO_ROOT), str(COVER_DIR)):
    if p not in sys.path:
        sys.path.insert(0, p)

from design_engine.cover_spec import build_cover_spec
from shared.logo_resolver import resolve_publisher_logo


class TestCoverImprovements(unittest.TestCase):
    def test_16x23_and_a4_formats_supported(self) -> None:
        spec_16x23 = build_cover_spec({"formato": "16x23", "acabamento": "brochura"}, spine_mm=15.0)
        self.assertEqual((spec_16x23.page_w_mm, spec_16x23.page_h_mm), (160.0, 230.0))
        spec_a4 = build_cover_spec({"formato": "A4", "acabamento": "brochura"}, spine_mm=8.0)
        self.assertEqual((spec_a4.page_w_mm, spec_a4.page_h_mm), (210.0, 297.0))

    def test_capadura_includes_vertical_turn_overhang_and_board(self) -> None:
        spec = build_cover_spec(
            {"formato": "A5", "acabamento": "capadura", "vira_mm": 35.0, "overhang_mm": 3.0, "espessura_papelao_mm": 2.0},
            spine_mm=12.0,
        )
        # total_h_mm deve incluir 2*vira_mm (70) + 2*overhang_mm (6) + A5 page_h_mm (210)
        self.assertEqual(spec.total_h_mm, 286.0)
        # spine_mm inclui 2*espessura_papelao_mm
        self.assertEqual(spec.spine_mm, 16.0)

    def test_logo_resolver_handles_all_four_seals(self) -> None:
        for seal in ("coala", "ilios", "cia-de-jesus", "eldoria"):
            dark_logo = resolve_publisher_logo(seal, bg_hex="#111111")
            light_logo = resolve_publisher_logo(seal, bg_hex="#FFFFFF")
            self.assertIsNotNone(dark_logo, f"Logo ausente para fundo escuro: {seal}")
            self.assertIsNotNone(light_logo, f"Logo ausente para fundo claro: {seal}")
            self.assertTrue(dark_logo.exists())
            self.assertTrue(light_logo.exists())

    def test_validate_cover_physical_width_tolerance(self) -> None:
        import tempfile
        from reportlab.pdfgen import canvas
        from shared.pdf_prepress import mm_to_pt
        from spine_calculator import validate_cover_physical_width

        # 2*125 + 10 + 2*5 = 270mm
        with tempfile.TemporaryDirectory() as tmp:
            ok_pdf = Path(tmp) / "ok.pdf"
            c = canvas.Canvas(str(ok_pdf), pagesize=(mm_to_pt(270.2), mm_to_pt(190.0)))
            c.showPage()
            c.save()
            res_ok = validate_cover_physical_width(
                ok_pdf, page_width_mm=125.0, spine_mm=10.0, bleed_mm=5.0, tolerance_mm=0.5
            )
            self.assertTrue(res_ok["valid"])

            bad_pdf = Path(tmp) / "bad.pdf"
            c2 = canvas.Canvas(str(bad_pdf), pagesize=(mm_to_pt(273.0), mm_to_pt(190.0)))
            c2.showPage()
            c2.save()
            res_bad = validate_cover_physical_width(
                bad_pdf, page_width_mm=125.0, spine_mm=10.0, bleed_mm=5.0, tolerance_mm=0.5
            )
            self.assertFalse(res_bad["valid"])
            self.assertGreater(res_bad["diff_mm"], 0.5)


if __name__ == "__main__":
    unittest.main()
