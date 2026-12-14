from __future__ import annotations

import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

from PIL import Image
from reportlab import rl_config
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen import canvas

SHIP_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = SHIP_DIR.parent
COVER_DIR = REPO_ROOT / "4-cover"
for p in (str(REPO_ROOT), str(SHIP_DIR), str(COVER_DIR)):
    if p not in sys.path:
        sys.path.insert(0, p)

from packager import build_ship_package
from shared.pdf_prepress import apply_pdf_boxes, mm_to_pt
from spine_calculator import calculate_spine_width_mm
from validators import validate_epub, validate_isbn13_checksum, validate_pdf


def _register_test_font() -> None:
    ttf = Path("/System/Library/Fonts/Supplemental/Georgia.ttf")
    if ttf.exists():
        if "ShipTestGeorgia" not in pdfmetrics.getRegisteredFontNames():
            pdfmetrics.registerFont(TTFont("ShipTestGeorgia", str(ttf)))
        rl_config.canvas_basefontname = "ShipTestGeorgia"


class TestShip(unittest.TestCase):
    def test_validate_pdf_detects_missing_trimbox_and_passes_when_boxed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            raw = t / "raw.pdf"
            _register_test_font()
            c = canvas.Canvas(str(raw), pagesize=(mm_to_pt(154), mm_to_pt(216)))
            c.rect(0, 0, 100, 100, fill=1)
            c.showPage()
            c.save()

            rep_fail = validate_pdf(raw, require_boxes=True)
            self.assertFalse(rep_fail.passed)
            self.assertTrue(any(i.code == "MISSING_TRIMBOX" for i in rep_fail.issues))

            boxed = t / "boxed.pdf"
            apply_pdf_boxes(raw, 148.0, 210.0, 3.0, boxed)
            rep_ok = validate_pdf(
                boxed,
                require_boxes=True,
                expected_trim_mm=(148.0, 210.0),
                expected_bleed_mm=3.0,
            )
            self.assertTrue(rep_ok.passed)

    def test_validate_pdf_inspects_all_pages_and_fails_low_dpi_after_page_15(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            _register_test_font()
            low_img = t / "low.png"
            Image.new("RGB", (150, 150), (200, 120, 80)).save(low_img)

            raw = t / "long.pdf"
            c = canvas.Canvas(str(raw), pagesize=(mm_to_pt(154), mm_to_pt(216)))
            for idx in range(17):
                c.drawString(50, 500, f"Página {idx + 1}")
                if idx == 16:
                    # 150px em 2in (144pt) => 75 DPI (< 300 DPI) na página 17 (> [:15])
                    c.drawImage(str(low_img), 50, 100, width=144, height=144)
                c.showPage()
            c.save()

            boxed = t / "long_boxed.pdf"
            apply_pdf_boxes(raw, 148.0, 210.0, 3.0, boxed)
            rep = validate_pdf(boxed, require_boxes=True)
            self.assertFalse(rep.passed)
            self.assertEqual(rep.pages, 17)
            self.assertTrue(any(i.code == "LOW_DPI_PRINT" for i in rep.issues))
            self.assertIsNotNone(rep.min_effective_dpi)
            self.assertLess(rep.min_effective_dpi, 300.0)

    def test_validate_pdf_detects_spine_width_mismatch(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            _register_test_font()
            spine_mm = calculate_spine_width_mm(120, "polen_soft_80g", "brochura")
            expected_w = (2 * 125.0) + spine_mm + (2 * 5.0)
            wrong_w = expected_w + 4.0

            cover_raw = t / "cover_wrong.pdf"
            c = canvas.Canvas(str(cover_raw), pagesize=(mm_to_pt(wrong_w), mm_to_pt(190.0)))
            c.rect(0, 0, 100, 100, fill=1)
            c.showPage()
            c.save()

            cover_boxed = t / "cover_wrong_boxed.pdf"
            apply_pdf_boxes(cover_raw, wrong_w - 10.0, 180.0, 5.0, cover_boxed)
            rep = validate_pdf(cover_boxed, require_boxes=True, expected_cover_width_mm=expected_w)
            self.assertFalse(rep.passed)
            self.assertTrue(any(i.code == "SPINE_WIDTH_MISMATCH" for i in rep.issues))

    def test_validate_isbn13_checksum_and_box_mismatch(self) -> None:
        self.assertTrue(validate_isbn13_checksum("978-65-988202-7-5"))
        self.assertFalse(validate_isbn13_checksum("978-65-988202-7-0"))
        self.assertFalse(validate_isbn13_checksum("1234567890"))

        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            _register_test_font()
            raw = t / "raw.pdf"
            c = canvas.Canvas(str(raw), pagesize=(mm_to_pt(154), mm_to_pt(216)))
            c.showPage()
            c.save()
            boxed = t / "boxed.pdf"
            apply_pdf_boxes(raw, 148.0, 210.0, 3.0, boxed)

            rep = validate_pdf(
                boxed,
                require_boxes=True,
                expected_trim_mm=(160.0, 230.0),
                expected_bleed_mm=3.0,
                isbn="978-65-988202-7-0",
            )
            self.assertFalse(rep.passed)
            codes = {i.code for i in rep.issues}
            self.assertIn("INVALID_ISBN_CHECKSUM", codes)
            self.assertIn("TRIMBOX_MISMATCH", codes)

    def test_validate_epub_and_package(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            ep = t / "book.epub"
            with zipfile.ZipFile(ep, "w") as zf:
                zf.writestr("mimetype", "application/epub+zip", compress_type=zipfile.ZIP_STORED)
                zf.writestr(
                    "META-INF/container.xml",
                    '<?xml version="1.0" encoding="UTF-8"?>'
                    '<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
                    '<rootfiles><rootfile full-path="EPUB/content.opf" media-type="application/oebps-package+xml"/></rootfiles>'
                    "</container>",
                )
                zf.writestr(
                    "EPUB/content.opf",
                    '<?xml version="1.0" encoding="UTF-8"?>'
                    '<package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="uid">'
                    '<metadata xmlns:dc="http://purl.org/dc/elements/1.1/">'
                    '<dc:identifier id="uid">urn:uuid:12345678-1234-1234-1234-123456789012</dc:identifier>'
                    '<dc:title>Teste</dc:title><dc:language>pt-BR</dc:language>'
                    '<meta property="dcterms:modified">2026-01-01T00:00:00Z</meta>'
                    '</metadata>'
                    '<manifest>'
                    '<item id="nav" href="nav.xhtml" media-type="application/xhtml+xml" properties="nav"/>'
                    '<item id="c1" href="chap_01.xhtml" media-type="application/xhtml+xml"/>'
                    '</manifest>'
                    '<spine><itemref idref="c1"/></spine>'
                    "</package>",
                )
                zf.writestr(
                    "EPUB/nav.xhtml",
                    '<?xml version="1.0" encoding="UTF-8"?>'
                    '<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops">'
                    '<head><title>Sumário</title></head>'
                    '<body><nav epub:type="toc"><ol><li><a href="chap_01.xhtml">Cap 1</a></li></ol></nav></body>'
                    '</html>',
                )
                zf.writestr(
                    "EPUB/chap_01.xhtml",
                    '<?xml version="1.0" encoding="UTF-8"?>'
                    '<html xmlns="http://www.w3.org/1999/xhtml"><head><title>Cap 1</title></head><body><p>Oi</p></body></html>',
                )

            rep = validate_epub(ep)
            self.assertTrue(rep.passed, msg=str(rep.issues))
            self.assertEqual(rep.manifest_items, 2)

            ship_dir = t / "ship"
            pkg = build_ship_package(
                "teste",
                ship_dir,
                artifacts=[ep],
                pdf_reports=[],
                epub_reports=[rep.to_dict()],
            )
            self.assertEqual(pkg["status"], "passed")
            self.assertTrue((ship_dir / "teste_pacote_final.zip").exists())


if __name__ == "__main__":
    unittest.main()
