from __future__ import annotations

import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

from PIL import Image
from pypdf import PdfReader

LAYOUT_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = LAYOUT_DIR.parent
for p in (str(REPO_ROOT), str(LAYOUT_DIR)):
    if p not in sys.path:
        sys.path.insert(0, p)

from engines.comic_engine import run_comic_engine
from engines.illustrated_engine import run_illustrated_engine
from engines.text_engine import run_text_engine
from shared.book_config import BookConfig, LayoutSettings
from src.epub_exporter import export_epub


def _assert_all_fonts_embedded(testcase: unittest.TestCase, pdf_path: Path) -> None:
    if not shutil.which("pdffonts"):
        return
    proc = subprocess.run(["pdffonts", str(pdf_path)], capture_output=True, text=True, check=True)
    lines = proc.stdout.splitlines()[2:]
    for line in lines:
        if not line.strip():
            continue
        testcase.assertNotIn("Type 3", line, f"Fonte Type 3 encontrada em {pdf_path}: {line}")
        # colunas: name type encoding emb sub uni object ID
        parts = line.split()
        if len(parts) >= 5:
            # 'emb' é 'yes' ou 'no'
            testcase.assertIn("yes", parts, f"Fonte não embutida em {pdf_path}: {line}")


class TestLayoutEngines(unittest.TestCase):
    def test_typst_presets_padrao_romance_apostila(self) -> None:
        if not shutil.which("typst"):
            self.skipTest("typst não instalado")
        for preset in ("padrao", "romance", "apostila"):
            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                bdir = root / "inputs" / f"livro_{preset}"
                bdir.mkdir(parents=True)
                md = bdir / "texto_original.md"
                md.write_text(
                    "---\ntitle: Teste Preset\nauthor: Gabriel\n---\n\n# Capítulo 1\n\nTexto de prova editorial.\n",
                    encoding="utf-8",
                )
                cfg = BookConfig(
                    slug=f"livro_{preset}",
                    book_dir=bdir,
                    titulo="Teste Preset",
                    autor="Gabriel",
                    layout=LayoutSettings(mode="text", preset=preset, format="a5", theme="creme"),
                )
                results = run_text_engine(cfg, md, ["pdf_print", "pdf_digital"], repo_root=root)
                self.assertEqual(len(results), 2)
                print_pdf = root / "outputs" / cfg.slug / "pdf" / f"{cfg.slug}_impressao.pdf"
                self.assertTrue(print_pdf.exists())
                # Não suja inputs/ com .typ
                self.assertEqual(list(bdir.glob("*.typ")), [])
                reader = PdfReader(str(print_pdf))
                self.assertIsNotNone(reader.pages[0].get("/TrimBox"))
                self.assertIsNotNone(reader.pages[0].get("/BleedBox"))
                _assert_all_fonts_embedded(self, print_pdf)

    def test_illustrated_engine_print_mode_boxes_and_fonts(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            bdir = root / "inputs" / "livro_ilus"
            assets = bdir / "assets"
            assets.mkdir(parents=True)
            img = assets / "cena1.png"
            Image.new("RGB", (900, 1200), (200, 180, 150)).save(img)
            md = bdir / "texto_original.md"
            md.write_text(
                "---\ntitle: Conto Ilustrado\n---\n\n# O Dragão\n\nEra uma vez um dragão sereno.\n",
                encoding="utf-8",
            )
            cfg = BookConfig(
                slug="livro_ilus",
                book_dir=bdir,
                titulo="Conto Ilustrado",
                autor="Gabriel",
                layout=LayoutSettings(mode="illustrated", format="pocket", theme="creme"),
            )
            run_illustrated_engine(cfg, md, ["pdf_print"], repo_root=root, proof=False)
            pdf = root / "outputs" / "livro_ilus" / "pdf" / "livro_ilus_ilustrado_impressao.pdf"
            self.assertTrue(pdf.exists())
            reader = PdfReader(str(pdf))
            self.assertIsNotNone(reader.pages[0].get("/TrimBox"))
            _assert_all_fonts_embedded(self, pdf)

    def test_comic_engine_pdf_fxl_epub_and_cbz(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            bdir = root / "inputs" / "hq_teste"
            assets = bdir / "assets"
            assets.mkdir(parents=True)
            panel_img = assets / "p1.png"
            Image.new("RGB", (800, 600), (120, 160, 210)).save(panel_img)
            (bdir / "comic_script.yaml").write_text(
                """
schema_version: 1
titulo: HQ Teste
page:
  width_mm: 160
  height_mm: 230
  bleed_mm: 3.0
  margin_mm: 10.0
pages:
  - number: 1
    panels:
      - id: q1
        x: 0.0
        y: 0.0
        w: 1.0
        h: 1.0
        image: assets/p1.png
    overlays:
      captions:
        - x: 0.05
          y: 0.05
          w: 0.4
          h: 0.1
          text: "No início..."
      balloons:
        - type: speech
          x: 0.25
          y: 0.3
          w: 0.4
          h: 0.15
          tail: [0.5, 0.6]
          text: "Vamos lá!"
      sfx:
        - x: 0.7
          y: 0.7
          text: "BOOM!"
          size: 24
          angle: 15
""",
                encoding="utf-8",
            )
            cfg = BookConfig(
                slug="hq_teste",
                book_dir=bdir,
                titulo="HQ Teste",
                autor="Gabriel",
                layout=LayoutSettings(mode="comic", format="16x23"),
            )
            run_comic_engine(cfg, ["pdf_print", "epub"], repo_root=root, cbz=True)
            pdf = root / "outputs" / "hq_teste" / "pdf" / "hq_teste_hq_impressao.pdf"
            epub_fxl = root / "outputs" / "hq_teste" / "epub" / "hq_teste_hq.epub"
            cbz = root / "outputs" / "hq_teste" / "epub" / "hq_teste.cbz"
            self.assertTrue(pdf.exists())
            self.assertTrue(epub_fxl.exists())
            self.assertTrue(cbz.exists())
            reader = PdfReader(str(pdf))
            self.assertIsNotNone(reader.pages[0].get("/TrimBox"))
            _assert_all_fonts_embedded(self, pdf)
            with zipfile.ZipFile(epub_fxl) as zf:
                opf = zf.read("EPUB/content.opf").decode("utf-8")
                self.assertIn("pre-paginated", opf)

    def test_epub_exporter_embeds_images_and_strips_moldura(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            bdir = Path(tmp) / "livro_epub"
            assets = bdir / "assets"
            assets.mkdir(parents=True)
            Image.new("RGB", (200, 200), (50, 90, 120)).save(assets / "figura.png")
            md = bdir / "texto_original.md"
            md.write_text(
                "---\ntitle: Livro EPUB\nauthor: Ana\n---\n\n"
                "# Capítulo 1\n\n"
                "![Ilustração](assets/figura.png)\n\n"
                "::: moldura\nNota em destaque.\n:::\n",
                encoding="utf-8",
            )
            out_epub = Path(tmp) / "out.epub"
            ok = export_epub(md, out_epub, {"input_dir": bdir})
            self.assertTrue(ok)
            with zipfile.ZipFile(out_epub) as zf:
                names = zf.namelist()
                self.assertTrue(any("figura.png" in n for n in names))
                chap = zf.read("EPUB/chap_01.xhtml").decode("utf-8")
                self.assertNotIn(":::", chap)
                self.assertIn('<aside class="moldura">', chap)
                self.assertIn("images/figura.png", chap)

    def test_compile_typst_strict_exits_2_on_warning(self) -> None:
        if not shutil.which("typst"):
            self.skipTest("typst não instalado")
        from src.typst_exporter import compile_typst

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            typ_file = root / "warn.typ"
            # Usar texto com fonte ausente ou #emph/#panic? Não: #text(font: "FonteInexistente123")[Oi] gera warning: no Typst!
            typ_file.write_text('#set text(font: "FonteInexistenteXYZ123")\nOlá mundo\n', encoding="utf-8")
            out_pdf = root / "warn.pdf"
            self.assertTrue(compile_typst(typ_file, out_pdf, root_dir=root, strict=False))
            with self.assertRaises(SystemExit) as ctx:
                compile_typst(typ_file, out_pdf, root_dir=root, strict=True)
            self.assertEqual(ctx.exception.code, 2)


if __name__ == "__main__":
    unittest.main()
