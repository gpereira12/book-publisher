#!/usr/bin/env python3
"""
5-ship/main.py
--------------
QA Pre-Flight & Empacotamento Final (Projeto 5 — Ship).
Valida PDFs de miolo/capa, EPUBs (Reflowable & Fixed-Layout) e gera o pacote .zip final.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import List

SHIP_DIR = Path(__file__).resolve().parent
REPO_ROOT = SHIP_DIR.parent
COVER_DIR = REPO_ROOT / "4-cover"
for p in (str(REPO_ROOT), str(SHIP_DIR), str(COVER_DIR)):
    if p not in sys.path:
        sys.path.insert(0, p)

from packager import build_ship_package  # noqa: E402
from shared.book_config import load_book_config, resolve_book_dir, resolve_book_outputs  # noqa: E402
from spine_calculator import calculate_spine_width_mm, count_pdf_pages  # noqa: E402
from validators import generate_contact_sheets, validate_epub, validate_isbn, validate_pdf  # noqa: E402


def run_ship(
    book_dir: Path,
    *,
    require_cmyk: bool = False,
    contact_sheet: bool = False,
    create_zip: bool = True,
    include_proofs: bool = False,
    explicit_pdf: Path | None = None,
) -> dict:
    cfg = load_book_config(book_dir)
    outputs = resolve_book_outputs(REPO_ROOT, cfg.slug)

    if explicit_pdf:
        pdf_files: List[Path] = [explicit_pdf.resolve()]
    else:
        raw_pdfs = sorted((outputs["pdf"]).glob("*.pdf")) + sorted((outputs["capas"]).glob("*.pdf"))
        pdf_files = [
            p for p in raw_pdfs
            if include_proofs or not p.stem.lower().startswith("prova_")
        ]
    epub_files: List[Path] = sorted((outputs["epub"]).glob("*.epub"))

    interior_pdf = outputs["pdf"] / f"{cfg.slug}_impressao.pdf"
    expected_cover_width_mm = None
    if interior_pdf.exists():
        page_count = count_pdf_pages(interior_pdf, strict=False)
        paper_type = str(cfg.raw.get("papel", "polen_soft_80g"))
        spine_mm = calculate_spine_width_mm(page_count, paper_type, cfg.cover.binding)
        trim_w, _ = cfg.trim_size_mm
        expected_cover_width_mm = round(
            (2.0 * trim_w) + spine_mm + (2.0 * cfg.cover.bleed_mm) + (2.0 * cfg.cover.flap_mm),
            2,
        )

    pdf_reports = []
    for pdf in pdf_files:
        is_print = "digital" not in pdf.stem.lower() and "prova" not in pdf.stem.lower()
        is_cover = pdf.parent == outputs["capas"] or "capa" in pdf.stem.lower()
        rep = validate_pdf(
            pdf,
            require_cmyk=(require_cmyk or cfg.prepress.cmyk) and is_print,
            require_boxes=is_print,
            expected_trim_mm=None if is_cover or not is_print else cfg.trim_size_mm,
            expected_bleed_mm=None if is_cover or not is_print else cfg.layout.bleed_mm,
            expected_cover_width_mm=expected_cover_width_mm if is_cover else None,
            isbn=cfg.isbn or None,
        )
        pdf_reports.append(rep.to_dict())
        if contact_sheet:
            generate_contact_sheets(pdf, outputs["previews"])

    if not pdf_files and cfg.isbn:
        isbn_issue = validate_isbn(cfg.isbn, str(cfg.book_dir / "book_config.yaml"))
        if isbn_issue is not None:
            pdf_reports.append({"path": str(cfg.book_dir), "passed": False, "issues": [isbn_issue.__dict__]})

    epub_reports = [validate_epub(ep).to_dict() for ep in epub_files]
    artifacts = [*pdf_files, *epub_files]

    return build_ship_package(
        cfg.slug,
        outputs["ship"],
        artifacts=artifacts,
        pdf_reports=pdf_reports,
        epub_reports=epub_reports,
        create_zip=create_zip,
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="Ship (Projeto 5): QA Pre-Flight & Empacotamento")
    parser.add_argument("--book-dir", required=True, help="Slug em inputs/ ou caminho do livro")
    parser.add_argument("--require-cmyk", action="store_true", help="Exige CMYK/OutputIntent nos PDFs de impressão")
    parser.add_argument("--contact-sheet", action="store_true", help="Gera provas PNG em outputs/<slug>/previews/")
    parser.add_argument("--no-zip", action="store_true", help="Não empacotar arquivo .zip final")
    parser.add_argument("--include-proofs", action="store_true", help="Inclui arquivos prova_*.pdf na validação")
    parser.add_argument("--pdf", help="Valida um PDF específico em vez de varrer outputs/")
    parser.add_argument("--strict", action="store_true", help="Retorna exit code 2 se o preflight reprovar")
    args = parser.parse_args()

    book_dir = resolve_book_dir(REPO_ROOT, args.book_dir)
    if not book_dir.exists():
        raise SystemExit(f"❌ Livro não encontrado: {book_dir}")

    result = run_ship(
        book_dir,
        require_cmyk=args.require_cmyk,
        contact_sheet=args.contact_sheet,
        create_zip=not args.no_zip,
        include_proofs=args.include_proofs,
        explicit_pdf=Path(args.pdf) if args.pdf else None,
    )
    print(f"📦 [Ship] {result['book']} -> status={result['status'].upper()}")
    print(f"   PDFs: {len(result['pdfs'])} | EPUBs: {len(result['epubs'])}")
    if result.get("zip_package"):
        print(f"   Pacote final: {result['zip_package']}")

    if args.strict and result["status"] != "passed":
        raise SystemExit(2)


if __name__ == "__main__":
    main()
