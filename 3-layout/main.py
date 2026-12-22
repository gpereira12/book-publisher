#!/usr/bin/env python3
"""
3-layout/main.py
----------------
Orquestrador de Diagramação (Projeto 3) com 3 motores (Strategy Pattern):
- text        : Typst (padrao | romance | apostila) + EPUB3 Reflowable
- illustrated : Motor Ilustrado 300 DPI (ou prova 180 DPI) + EPUB3
- comic       : Motor de Quadrinhos (comic_script.yaml) + EPUB3 Fixed-Layout + CBZ
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import List, Optional, Set

LAYOUT_DIR = Path(__file__).resolve().parent
REPO_ROOT = LAYOUT_DIR.parent
for p in (str(REPO_ROOT), str(LAYOUT_DIR)):
    if p not in sys.path:
        sys.path.insert(0, p)

from engines import run_comic_engine, run_illustrated_engine, run_text_engine  # noqa: E402
from shared.book_config import (  # noqa: E402
    BookConfig,
    load_book_config,
    normalize_format_name,
    normalize_theme_name,
    resolve_book_dir,
    resolve_book_outputs,
)
from shared.okf import is_okf_book, materialize_layout_manuscript  # noqa: E402

VALID_TARGETS: Set[str] = {"pdf_print", "pdf_digital", "epub"}
DEFAULT_TARGETS: List[str] = ["pdf_print", "pdf_digital", "epub"]


def parse_target_list(targets_arg: Optional[str]) -> List[str]:
    if not targets_arg:
        return list(DEFAULT_TARGETS)
    raw_targets = [t.strip().lower() for t in targets_arg.split(",") if t.strip()]
    valid = [t for t in raw_targets if t in VALID_TARGETS]
    return valid or list(DEFAULT_TARGETS)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Layout (Projeto 3): Diagramação multi-motor")
    parser.add_argument("--book-dir", required=True, help="Slug em inputs/ ou caminho do livro")
    parser.add_argument("--mode", choices=("text", "illustrated", "comic"), help="Sobrescreve layout.mode")
    parser.add_argument("--preset", choices=("padrao", "romance", "apostila", "ilios_bolso", "missa_musical", "enciclopedia"), help="Sobrescreve layout.preset (modo text)")
    parser.add_argument("--format", help="Formato físico (pocket, a5, 14x21, 16x23, trade, executive, a4)")
    parser.add_argument("--theme", help="Tema/paleta (creme, branco, nanquim, pergaminho, etc.)")
    parser.add_argument("--author", help="Sobrescreve autor")
    parser.add_argument("--title", help="Sobrescreve título")
    parser.add_argument("--cover", help="Caminho da capa para EPUB")
    parser.add_argument("--targets", help="Alvos separados por vírgula: pdf_print,pdf_digital,epub")
    parser.add_argument("--cmyk", action="store_true", help="Converte PDF Print para CMYK/PDF-X via Ghostscript")
    parser.add_argument("--proof", action="store_true", help="Modo prova leve (180 DPI no motor illustrated)")
    parser.add_argument("--chapters", help="Lista de capítulos para o motor illustrated (ex: 1,2,3,4)")
    parser.add_argument("--cbz", action="store_true", help="Exporta também pacote .cbz (modo comic)")
    parser.add_argument("--strict", action="store_true", help="Falha com exit code 2 em qualquer warning: no stderr do Typst")
    # Retrocompatibilidade com --engine typst
    parser.add_argument("--engine", default="auto", help=argparse.SUPPRESS)
    return parser


def resolve_layout_source(
    cfg: BookConfig,
    book_dir: Path,
    *,
    repo_root: Path = REPO_ROOT,
) -> Path:
    """Resolve o arquivo de entrada para diagramação sem gravar temporários em ``book_dir``."""
    if cfg.layout.mode == "text" and cfg.layout.preset == "enciclopedia":
        md_file = book_dir / "verbetes.yaml"
        if not md_file.exists():
            raise FileNotFoundError(f"Arquivo verbetes.yaml não encontrado em {book_dir}")
        return md_file

    if is_okf_book(book_dir):
        outputs = resolve_book_outputs(repo_root, cfg.slug)
        return materialize_layout_manuscript(book_dir, outputs["build"])

    md_file = book_dir / "texto_revisado.md"
    if not md_file.exists():
        md_file = book_dir / "texto_original.md"
    if not md_file.exists():
        raise FileNotFoundError(
            f"Nenhum manuscrito (texto_revisado.md ou texto_original.md) encontrado em {book_dir}"
        )
    return md_file


def main() -> None:
    parser = build_parser()
    args = parser.parse_args()

    book_dir = resolve_book_dir(REPO_ROOT, args.book_dir)
    if not book_dir.exists():
        raise SystemExit(f"❌ Livro não encontrado: {book_dir}")

    cfg = load_book_config(book_dir)
    if args.mode:
        cfg.layout.mode = args.mode
    if args.preset:
        cfg.layout.preset = args.preset
    if args.format:
        cfg.layout.format = normalize_format_name(args.format)
    if args.theme:
        cfg.layout.theme = normalize_theme_name(args.theme)
    if args.author:
        cfg.autor = args.author
    if args.title:
        cfg.titulo = args.title
    if args.cover is not None:
        cfg.cover.cover_image = args.cover

    targets = parse_target_list(args.targets)
    print(f"🎨 [Layout] '{cfg.titulo}' | mode={cfg.layout.mode} | preset={cfg.layout.preset} | format={cfg.layout.format}")

    if cfg.layout.mode == "comic":
        results = run_comic_engine(
            cfg,
            targets,
            repo_root=REPO_ROOT,
            cmyk=args.cmyk,
            cbz=args.cbz,
        )
    else:
        try:
            md_file = resolve_layout_source(cfg, book_dir, repo_root=REPO_ROOT)
        except FileNotFoundError as exc:
            raise SystemExit(f"❌ {exc}") from exc

        if cfg.layout.mode == "illustrated":
            selected_chapters = (
                [int(x.strip()) for x in args.chapters.split(",") if x.strip()]
                if args.chapters
                else None
            )
            results = run_illustrated_engine(
                cfg,
                md_file,
                targets,
                repo_root=REPO_ROOT,
                proof=args.proof,
                cmyk=args.cmyk,
                chapters=selected_chapters,
            )
        else:
            results = run_text_engine(
                cfg,
                md_file,
                targets,
                repo_root=REPO_ROOT,
                cmyk=args.cmyk,
                strict=args.strict,
            )

    print("\n✅ [Layout] Concluído:")
    for item in results:
        print(f"   • {item}")


if __name__ == "__main__":
    main()
