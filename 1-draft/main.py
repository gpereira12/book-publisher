#!/usr/bin/env python3
"""
1-draft/main.py
-----------------
Inicializador editorial de projetos de livro (Projeto 1 — Escrita).
Suporta duas estruturas:
- okf (padrão na CLI): bundle Open Knowledge Format (OKF-Editorial v1) com index.md,
  manuscrito.md (ou capitulos/*.md), editorial/*.md, entidades/index.md e assets.manifest.yaml
- legacy: estrutura clássica (book_config.yaml, dossie.yaml, texto_original.md)
Também exporta initialize_universe_project() para sagas/universos compartilhados.
"""

from __future__ import annotations

import argparse
import sys
import uuid
from pathlib import Path
from typing import Any

import yaml

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from shared.book_config import (  # noqa: E402
    VALID_TEXT_PRESETS,
    BookConfig,
    CoverSettings,
    LayoutSettings,
    PrepressSettings,
    load_book_config,
    normalize_format_name,
    normalize_theme_name,
    resolve_book_dir,
    save_book_config,
    slugify_book_name,
)
import shared.knowledge_sync as knowledge_sync_mod  # noqa: E402
from shared.knowledge_sync import sync_knowledge_yaml  # noqa: E402
from shared.okf import write_assets_manifest, write_okf_document  # noqa: E402
from shared.sync_engine import sync_book  # noqa: E402

_OKF_UID_NAMESPACE = uuid.UUID("7a4c9f8e-3b2d-4e5a-9c1f-2b6d8e0a4c71")


def _make_okf_uid(prefix: str, seed: str) -> str:
    """Gera UID determinístico com comprimento >= 16 compatível com markdown_scene_parser."""
    hex16 = uuid.uuid5(_OKF_UID_NAMESPACE, f"{prefix}:{seed}").hex[:16]
    return f"{prefix}-{hex16}"


def generate_cutter_code(author_name: str, title: str) -> str:
    """Gera um código Cutter preliminar baseado no sobrenome do autor e primeira letra do título."""
    parts = author_name.strip().split()
    surname = parts[-1] if parts else "Autor"
    initial_letter = surname[0].upper() if surname else "A"
    title_letter = title.strip()[0].lower() if title.strip() else "a"
    hash_num = sum(ord(c) for c in surname) % 900 + 100
    return f"{initial_letter}{hash_num}{title_letter}"


def generate_dossier(config: BookConfig, book_dir: Path) -> Path:
    """Gera dossie.yaml aderente a schema_version: 1 (shared/knowledge_contract.py)."""
    dossier_path = book_dir / "dossie.yaml"
    if dossier_path.exists():
        return dossier_path

    dossier_data: dict[str, Any] = {
        "schema_version": 1,
        "titulo": config.titulo,
        "genero": config.genero,
        "entities": [
            {
                "name": "Protagonista",
                "type": "character",
                "aliases": [],
                "description": f"Personagem principal de {config.titulo}.",
            }
        ],
        "claims": [],
        "relationships": [],
        "worldbuilding": {
            "ambientacao": "Descrição do cenário principal",
            "regras": [],
        },
    }
    dossier_path.write_text(
        yaml.safe_dump(dossier_data, allow_unicode=True, sort_keys=False, indent=2),
        encoding="utf-8",
    )
    return dossier_path


def generate_comic_script_stub(config: BookConfig, book_dir: Path) -> Path:
    """Gera comic_script.yaml inicial quando o livro é uma HQ (mode=comic)."""
    script_path = book_dir / "comic_script.yaml"
    if script_path.exists():
        return script_path

    w_mm, h_mm = config.trim_size_mm
    stub = {
        "schema_version": 1,
        "titulo": config.titulo,
        "page": {
            "width_mm": w_mm,
            "height_mm": h_mm,
            "bleed_mm": config.layout.bleed_mm,
            "gutter_mm": 4.0,
            "margin_mm": 10.0,
        },
        "pages": [
            {
                "number": 1,
                "panels": [
                    {
                        "id": "p1_q1",
                        "x": 0.0,
                        "y": 0.0,
                        "w": 1.0,
                        "h": 0.5,
                        "image": "",
                        "bleed": False,
                    },
                    {
                        "id": "p1_q2",
                        "x": 0.0,
                        "y": 0.52,
                        "w": 1.0,
                        "h": 0.48,
                        "image": "",
                        "bleed": False,
                    },
                ],
                "overlays": {
                    "captions": [
                        {
                            "x": 0.05,
                            "y": 0.04,
                            "w": 0.45,
                            "h": 0.1,
                            "text": "Cena inicial...",
                        }
                    ],
                    "balloons": [
                        {
                            "type": "speech",
                            "x": 0.2,
                            "y": 0.58,
                            "w": 0.35,
                            "h": 0.14,
                            "tail": [0.45, 0.78],
                            "text": "Olá, mundo!",
                        }
                    ],
                    "sfx": [],
                },
            }
        ],
    }
    script_path.write_text(
        yaml.safe_dump(stub, allow_unicode=True, sort_keys=False, indent=2),
        encoding="utf-8",
    )
    return script_path


def build_yaml_frontmatter(config: BookConfig) -> str:
    """Gera o bloco de YAML Frontmatter com Ficha Catalográfica preliminar."""
    cutter = generate_cutter_code(config.autor, config.titulo)
    meta = {
        "title": config.titulo,
        "subtitle": config.subtitulo,
        "author": config.autor,
        "publisher": config.editora,
        "year": config.ano,
        "city": config.cidade,
        "format": config.layout.format,
        "theme": config.layout.theme,
        "mode": config.layout.mode,
        "preset": config.layout.preset,
        "ficha_catalografica": {
            "cdd": config.cdd or "800.1",
            "cutter": cutter,
            "palavras_chave": [f"1. {config.genero.title()}."],
        },
    }
    return f"---\n{yaml.safe_dump(meta, allow_unicode=True, sort_keys=False)}---\n\n# Capítulo 1\n\n"


def initialize_universe_project(
    universe_dir: Path,
    *,
    title: str,
    universe_uid: str | None = None,
) -> Path:
    """Inicializa diretório canônico de universo/saga OKF-Editorial v1."""
    udir = Path(universe_dir).expanduser().resolve()
    udir.mkdir(parents=True, exist_ok=True)
    (udir / "livros").mkdir(parents=True, exist_ok=True)

    resolved_uid = (universe_uid or "").strip() or _make_okf_uid("univ", udir.name)

    if not (udir / "index.md").exists():
        write_okf_document(
            udir / "index.md",
            {
                "type": "universe",
                "title": title,
                "uid": resolved_uid,
                "universe_uid": resolved_uid,
                "tags": ["universo", "saga"],
            },
            "\n".join(
                [
                    f"# {title}",
                    "",
                    "Índice canônico do universo editorial (OKF-Editorial v1).",
                    "",
                    "## Navegação",
                    "",
                    "- [Cronologia](cronologia.md)",
                    "- [Enciclopédia do Universo](universo/index.md)",
                    "- [Regras do Mundo](universo/regras-do-mundo.md)",
                ]
            ),
        )

    if not (udir / "cronologia.md").exists():
        write_okf_document(
            udir / "cronologia.md",
            {
                "type": "guide",
                "title": f"Cronologia — {title}",
                "uid": _make_okf_uid("guide", f"{resolved_uid}:cronologia"),
                "universe_uid": resolved_uid,
                "tags": ["universo", "cronologia"],
            },
            f"# Cronologia — {title}\n\nLinha do tempo canônica de eventos da saga.",
        )

    universo_root = udir / "universo"
    if not (universo_root / "index.md").exists():
        write_okf_document(
            universo_root / "index.md",
            {
                "type": "index",
                "title": f"Universo — {title}",
                "universe_uid": resolved_uid,
            },
            "\n".join(
                [
                    f"# Universo — {title}",
                    "",
                    "- [Personagens](personagens/index.md)",
                    "- [Lugares](lugares/index.md)",
                    "- [Organizações](organizacoes/index.md)",
                    "- [Objetos](objetos/index.md)",
                    "- [Regras do Mundo](regras-do-mundo.md)",
                ]
            ),
        )

    for subdir, label in (
        ("personagens", "Personagens"),
        ("lugares", "Lugares"),
        ("organizacoes", "Organizações"),
        ("objetos", "Objetos"),
    ):
        idx_file = universo_root / subdir / "index.md"
        if not idx_file.exists():
            write_okf_document(
                idx_file,
                {
                    "type": "index",
                    "title": f"{label} — {title}",
                    "universe_uid": resolved_uid,
                },
                f"# {label} — {title}\n\nCards canônicos de {label.lower()} deste universo.",
            )

    regras_file = universo_root / "regras-do-mundo.md"
    if not regras_file.exists():
        write_okf_document(
            regras_file,
            {
                "type": "guide",
                "title": f"Regras do Mundo — {title}",
                "uid": _make_okf_uid("guide", f"{resolved_uid}:regras"),
                "universe_uid": resolved_uid,
                "tags": ["universo", "worldbuilding"],
            },
            f"# Regras do Mundo — {title}\n\nLeis físicas, históricas, geográficas e culturais do universo.",
        )

    return udir


def _scaffold_okf_book(
    cfg: BookConfig,
    book_dir: Path,
    *,
    chapters: int = 0,
    output_md: Path | None = None,
) -> BookConfig:
    """Cria estrutura canônica OKF-Editorial v1 dentro de ``book_dir``."""
    chapter_rel_paths: list[str] = []
    chapter_links: list[tuple[str, str]] = []

    if chapters > 0:
        cap_dir = book_dir / "capitulos"
        cap_dir.mkdir(parents=True, exist_ok=True)
        for idx in range(1, chapters + 1):
            fname = f"{idx:02d}-capitulo.md"
            rel_path = f"capitulos/{fname}"
            ch_title = f"Capítulo {idx}"
            ch_uid = _make_okf_uid(f"ch{idx:02d}", f"{cfg.slug}:{rel_path}")
            sc_uid = _make_okf_uid(f"sc{idx:02d}", f"{cfg.slug}:{rel_path}:1")
            chapter_file = cap_dir / fname
            if not chapter_file.exists():
                write_okf_document(
                    chapter_file,
                    {
                        "type": "chapter",
                        "title": ch_title,
                        "uid": ch_uid,
                        "order": idx,
                    },
                    "\n".join(
                        [
                            f'<!-- chapter:{ch_uid} title="{ch_title}" -->',
                            f"# {ch_title}",
                            "",
                            f'<!-- scene:{sc_uid} title="Cena 1" -->',
                            f"Texto inicial do {ch_title}.",
                        ]
                    ),
                )
            chapter_rel_paths.append(rel_path)
            chapter_links.append((ch_title, fname))

        if not (cap_dir / "index.md").exists():
            write_okf_document(
                cap_dir / "index.md",
                {"type": "index", "title": f"Capítulos — {cfg.titulo}"},
                "\n".join(
                    [f"# Capítulos — {cfg.titulo}", ""]
                    + [f"- [{label}]({fname})" for label, fname in chapter_links]
                ),
            )
    else:
        target_md = output_md or (book_dir / "manuscrito.md")
        if not target_md.exists():
            ch_uid = _make_okf_uid("ch01", f"{cfg.slug}:manuscrito")
            sc_uid = _make_okf_uid("sc01", f"{cfg.slug}:manuscrito:1")
            write_okf_document(
                target_md,
                {
                    "type": "chapter",
                    "title": cfg.titulo,
                    "uid": ch_uid,
                },
                "\n".join(
                    [
                        f'<!-- chapter:{ch_uid} title="Capítulo 1" -->',
                        "# Capítulo 1",
                        "",
                        f'<!-- scene:{sc_uid} title="Cena 1" -->',
                        "Texto inicial do manuscrito.",
                    ]
                ),
            )

    cfg.chapters = chapter_rel_paths

    editorial_dir = book_dir / "editorial"
    if not (editorial_dir / "guia-estilo.md").exists():
        write_okf_document(
            editorial_dir / "guia-estilo.md",
            {
                "type": "guide",
                "title": f"Guia de Estilo — {cfg.titulo}",
                "tags": ["editorial", "estilo"],
            },
            f"# Guia de Estilo — {cfg.titulo}\n\nConvenções ortográficas, tipográficas e lexicais da obra.",
        )

    if not (editorial_dir / "ilustracoes.md").exists():
        write_okf_document(
            editorial_dir / "ilustracoes.md",
            {
                "type": "illustrations",
                "title": f"Plano de Ilustrações — {cfg.titulo}",
                "tags": ["editorial", "ilustracoes"],
            },
            f"# Plano de Ilustrações — {cfg.titulo}\n\nDiretrizes visuais, cenas e especificações de arte.",
        )

    if not (editorial_dir / "marketing.md").exists():
        write_okf_document(
            editorial_dir / "marketing.md",
            {
                "type": "marketing",
                "title": f"Marketing e Storefront — {cfg.titulo}",
                "selo": cfg.cover.selo,
                "book_title": cfg.titulo,
                "subtitle": cfg.subtitulo,
                "author": cfg.autor,
                "publisher": cfg.editora,
                "genre": cfg.genero,
                "isbn": cfg.isbn,
                "faixa_etaria": cfg.faixa_etaria,
                "formato": cfg.layout.format,
                "tagline": cfg.subtitulo or cfg.titulo,
                "synopsis": cfg.sinopse,
                "highlights": [],
                "faq": [],
                "tags": ["marketing", "storefront", cfg.cover.selo],
            },
            "\n".join(
                [
                    f"# Marketing e Storefront — {cfg.titulo}",
                    "",
                    f"- **Selo:** `{cfg.cover.selo}`",
                    f"- **Autor:** {cfg.autor}",
                    f"- **Formato:** `{cfg.layout.format}`",
                    "",
                    "## Sinopse",
                    "",
                    cfg.sinopse or "Sinopse comercial em preparação.",
                ]
            ),
        )

    if not (editorial_dir / "index.md").exists():
        write_okf_document(
            editorial_dir / "index.md",
            {"type": "index", "title": f"Editorial — {cfg.titulo}"},
            "\n".join(
                [
                    f"# Editorial — {cfg.titulo}",
                    "",
                    "- [Guia de Estilo](guia-estilo.md)",
                    "- [Plano de Ilustrações](ilustracoes.md)",
                    "- [Marketing e Storefront](marketing.md)",
                ]
            ),
        )

    entidades_dir = book_dir / "entidades"
    if not (entidades_dir / "index.md").exists():
        write_okf_document(
            entidades_dir / "index.md",
            {"type": "index", "title": f"Entidades — {cfg.titulo}"},
            f"# Entidades — {cfg.titulo}\n\nCards canônicos de personagens, lugares, organizações e objetos.",
        )

    write_assets_manifest(book_dir)

    if not (book_dir / "index.md").exists():
        book_uid = _make_okf_uid("book", cfg.slug)
        index_fm: dict[str, Any] = {
            "type": "book",
            "title": cfg.titulo,
            "uid": book_uid,
            "subtitle": cfg.subtitulo,
            "author": cfg.autor,
            "publisher": cfg.editora,
            "city": cfg.cidade,
            "year": cfg.ano,
            "language": cfg.idioma,
            "genre": cfg.genero,
            "synopsis": cfg.sinopse,
            "isbn": cfg.isbn,
            "cdd": cfg.cdd,
            "faixa_etaria": cfg.faixa_etaria,
            "selo": cfg.cover.selo,
            "layout": {
                "mode": cfg.layout.mode,
                "preset": cfg.layout.preset,
                "format": cfg.layout.format,
                "theme": cfg.layout.theme,
                "bleed_mm": cfg.layout.bleed_mm,
            },
            "prepress": {
                "cmyk": cfg.prepress.cmyk,
                "pdfx": cfg.prepress.pdfx,
                "icc_profile": cfg.prepress.icc_profile,
                "min_dpi": cfg.prepress.min_dpi,
            },
            "cover": {
                "selo": cfg.cover.selo,
                "binding": cfg.cover.binding,
                "spine_mm": cfg.cover.spine_mm,
                "flap_mm": cfg.cover.flap_mm,
                "bleed_mm": cfg.cover.bleed_mm,
                "cover_image": cfg.cover.cover_image,
                "engine": cfg.cover.engine,
            },
        }
        if cfg.universe_uid:
            index_fm["universe_uid"] = cfg.universe_uid
        if chapter_rel_paths:
            index_fm["chapters"] = chapter_rel_paths

        nav_lines = [f"# {cfg.titulo}", "", "## Estrutura Editorial (OKF)", ""]
        if chapter_rel_paths:
            nav_lines.append("- [Capítulos](capitulos/index.md)")
        else:
            ms_rel = "manuscrito.md"
            if output_md is not None:
                try:
                    ms_rel = output_md.resolve().relative_to(book_dir).as_posix()
                except ValueError:
                    ms_rel = ""
            if ms_rel:
                nav_lines.append(f"- [Manuscrito]({ms_rel})")
        nav_lines.extend(
            [
                "- [Editorial](editorial/index.md)",
                "- [Entidades](entidades/index.md)",
                "- [Manifesto de Assets](assets.manifest.yaml)",
            ]
        )
        write_okf_document(book_dir / "index.md", index_fm, "\n".join(nav_lines))

    return load_book_config(book_dir)


def initialize_book_project(
    book_dir: Path,
    *,
    title: str | None = None,
    author: str | None = None,
    mode: str = "text",
    preset: str = "padrao",
    fmt: str = "a5",
    theme: str = "creme",
    output_md: Path | None = None,
    sync_index: bool = True,
    structure: str = "legacy",
    chapters: int = 0,
    universe_uid: str = "",
    selo: str = "ilios",
) -> BookConfig:
    """Inicializa pasta de projeto editorial completa e sincroniza índice shared/.

    Nota de retrocompatibilidade: a API Python mantém ``structure="legacy"`` por padrão
    para preservar chamadores existentes, enquanto a CLI (``hub.py init``) usa
    ``--structure okf`` como padrão.
    """
    book_dir = book_dir.resolve()
    book_dir.mkdir(parents=True, exist_ok=True)
    (book_dir / "assets").mkdir(parents=True, exist_ok=True)

    norm_structure = structure.strip().lower()
    if norm_structure not in ("okf", "legacy"):
        raise ValueError(f"Estrutura inválida '{structure}'. Use 'okf' ou 'legacy'.")

    if norm_structure == "okf":
        cfg = BookConfig(
            slug=book_dir.name,
            book_dir=book_dir,
            titulo=title or book_dir.name.replace("_", " "),
            autor=author or "Autor Desconhecido",
            layout=LayoutSettings(
                mode=mode,
                preset=preset,
                format=normalize_format_name(fmt),
                theme=normalize_theme_name(theme),
            ),
            prepress=PrepressSettings(),
            cover=CoverSettings(selo=(selo or "ilios").strip().lower()),
            universe_uid=(universe_uid or "").strip(),
            structure="okf",
        )
        cfg = _scaffold_okf_book(cfg, book_dir, chapters=max(0, int(chapters)), output_md=output_md)
        if cfg.layout.mode == "comic":
            generate_comic_script_stub(cfg, book_dir)

        if sync_index:
            try:
                sync_book(book_dir)
            except FileNotFoundError:
                manuscrito = book_dir / "manuscrito.md"
                if manuscrito.is_file():
                    sync_book(book_dir, manuscript=manuscrito)
            sync_okf_fn = getattr(knowledge_sync_mod, "sync_okf_knowledge", None)
            if callable(sync_okf_fn):
                try:
                    sync_okf_fn(book_dir)
                except Exception:
                    pass
        return cfg

    config_path = book_dir / "book_config.yaml"
    if config_path.exists():
        cfg = load_book_config(book_dir)
        if title:
            cfg.titulo = title
        if author:
            cfg.autor = author
    else:
        cfg = BookConfig(
            slug=book_dir.name,
            book_dir=book_dir,
            titulo=title or book_dir.name.replace("_", " "),
            autor=author or "Autor Desconhecido",
            layout=LayoutSettings(
                mode=mode,
                preset=preset,
                format=normalize_format_name(fmt),
                theme=normalize_theme_name(theme),
            ),
            prepress=PrepressSettings(),
            cover=CoverSettings(selo=(selo or "ilios").strip().lower()),
            universe_uid=(universe_uid or "").strip(),
            structure="legacy",
        )
        save_book_config(cfg, config_path)

    generate_dossier(cfg, book_dir)
    if cfg.layout.mode == "comic":
        generate_comic_script_stub(cfg, book_dir)

    target_md = output_md or (book_dir / "texto_original.md")
    if not target_md.exists():
        target_md.write_text(build_yaml_frontmatter(cfg), encoding="utf-8")

    if sync_index:
        sync_book(book_dir)
        dossier_path = book_dir / "dossie.yaml"
        if dossier_path.exists():
            try:
                sync_knowledge_yaml(book_dir, yaml_path=dossier_path)
            except Exception:
                # Mantém inicialização resiliente se o dossiê tiver campos customizados
                pass

    return cfg


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Draft (Projeto 1): Inicializador estruturado de livro"
    )
    parser.add_argument("--book-dir", help="Slug em inputs/ ou caminho do livro")
    parser.add_argument("--config", help="Caminho legado de YAML de configuração")
    parser.add_argument("--output", help="Caminho opcional de saída para o manuscrito")
    parser.add_argument("--title", help="Título do livro")
    parser.add_argument("--author", help="Autor do livro")
    parser.add_argument("--mode", choices=("text", "illustrated", "comic"), default="text")
    parser.add_argument("--preset", choices=VALID_TEXT_PRESETS, default="padrao")
    parser.add_argument("--format", default="a5")
    parser.add_argument("--theme", default="creme")
    parser.add_argument("--structure", choices=("okf", "legacy"), default="okf")
    parser.add_argument(
        "--chapters",
        type=int,
        default=0,
        help="Número de capítulos OKF em capitulos/ (0 = manuscrito.md único)",
    )
    parser.add_argument("--universe-uid", default="", help="UID do universo/saga pai")
    parser.add_argument("--selo", default="ilios", help="Selo editorial (ilios, coala, cia-de-jesus, etc.)")
    parser.add_argument("--no-sync", action="store_true", help="Não sincronizar .book_index.db")
    args = parser.parse_args()

    if args.book_dir:
        book_dir = resolve_book_dir(REPO_ROOT, args.book_dir)
    elif args.config:
        cfg_path = Path(args.config).resolve()
        raw = yaml.safe_load(cfg_path.read_text(encoding="utf-8")) or {}
        slug = slugify_book_name(str(raw.get("titulo") or args.title or "livro"))
        book_dir = (REPO_ROOT / "inputs" / slug).resolve()
        if not args.title and raw.get("titulo"):
            args.title = str(raw["titulo"])
        if not args.author and raw.get("autor"):
            args.author = str(raw["autor"])
    elif args.title:
        book_dir = (REPO_ROOT / "inputs" / slugify_book_name(args.title)).resolve()
    else:
        parser.error("Informe --book-dir, --title ou --config.")

    cfg = initialize_book_project(
        book_dir,
        title=args.title,
        author=args.author,
        mode=args.mode,
        preset=args.preset,
        fmt=args.format,
        theme=args.theme,
        output_md=Path(args.output).resolve() if args.output else None,
        sync_index=not args.no_sync,
        structure=args.structure,
        chapters=args.chapters,
        universe_uid=args.universe_uid,
        selo=args.selo,
    )
    print(f"✨ [Draft] Projeto '{cfg.titulo}' pronto em: {cfg.book_dir}")
    print(
        f"   structure={cfg.structure} | mode={cfg.layout.mode} | "
        f"preset={cfg.layout.preset} | format={cfg.layout.format}"
    )


if __name__ == "__main__":
    main()
