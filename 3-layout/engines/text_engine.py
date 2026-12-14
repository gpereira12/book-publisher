"""Motor de diagramação de texto contínuo (Typst + EPUB3 Reflowable)."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List

from shared.book_config import BookConfig, resolve_book_outputs


def run_text_engine(
    cfg: BookConfig,
    md_file: Path,
    targets: List[str],
    *,
    repo_root: Path,
    cmyk: bool = False,
    strict: bool = False,
) -> List[str]:
    """Executa diagramação Typst (pdf_print / pdf_digital) e EPUB3 Reflowable."""
    from src.epub_exporter import export_epub
    from src.typst_exporter import export_typst_from_file

    outputs = resolve_book_outputs(repo_root, cfg.slug)
    results: List[str] = []

    override_meta: Dict[str, Any] = {
        "title": cfg.titulo,
        "subtitle": cfg.subtitulo or None,
        "author": cfg.autor,
        "publisher": cfg.editora,
        "city": cfg.cidade,
        "year": str(cfg.ano),
        "format": cfg.layout.format,
        "theme": cfg.layout.theme,
        "isbn": cfg.isbn or "978-0-00000-000-0",
        "genre": cfg.genero,
        "cdd": cfg.cdd or "808.83",
        "acabamento": cfg.cover.binding,
    }

    if "pdf_print" in targets:
        out_print = outputs["pdf"] / f"{cfg.slug}_impressao.pdf"
        ok = export_typst_from_file(
            md_file,
            out_print,
            preset=cfg.layout.preset,
            override_metadata=override_meta,
            build_dir=outputs["build"],
            print_mode=True,
            bleed_mm=cfg.layout.bleed_mm,
            cmyk=cmyk or cfg.prepress.cmyk,
            icc_profile=cfg.prepress.icc_profile or None,
            strict=strict,
        )
        if ok:
            results.append(f"PDF Impressão (Typst/{cfg.layout.preset}): {out_print}")

    if "pdf_digital" in targets:
        out_digital = outputs["pdf"] / f"{cfg.slug}_digital.pdf"
        ok = export_typst_from_file(
            md_file,
            out_digital,
            preset=cfg.layout.preset,
            override_metadata=override_meta,
            build_dir=outputs["build"],
            print_mode=False,
            bleed_mm=0.0,
            cmyk=False,
            strict=strict,
        )
        if ok:
            results.append(f"PDF Digital (Typst/{cfg.layout.preset}): {out_digital}")

    if "epub" in targets:
        out_epub = outputs["epub"] / f"{cfg.slug}.epub"
        epub_cfg = {
            "title": cfg.titulo,
            "author": cfg.autor,
            "publisher": cfg.editora,
            "synopsis": cfg.sinopse,
            "cover_image": cfg.cover.cover_image,
            "input_dir": cfg.book_dir,
        }
        if export_epub(md_file, out_epub, epub_cfg):
            results.append(f"EPUB3 Reflowable: {out_epub}")

    return results
