#!/usr/bin/env python3
"""
1-draft/migrate_to_okf.py
-------------------------
Migrador não-destrutivo de projetos editoriais legados para OKF-Editorial v1.

Garantias:
- Nunca apaga nem sobrescreve arquivos legados no diretório de origem.
- Quando ``out_dir`` é informado, grava o bundle OKF limpo em ``out_dir`` e gera
  ``assets.manifest.yaml`` referenciando ``assets/`` do livro original (sem copiar
  binários pesados, a menos que ``copy_assets=True``).
- Converte ``book_config.yaml``, ``texto_revisado.md``/``texto_original.md``
  (ou ``verbetes.yaml`` para ``preset == "enciclopedia"``), ``dossie.yaml``,
  ``style_sheet.yaml`` e ``plano_ilustracoes.yaml`` em documentos OKF válidos.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import sys
import unicodedata
import uuid
from dataclasses import asdict
from pathlib import Path
from typing import Any

import yaml

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from shared.book_config import BookConfig, load_book_config, resolve_book_dir  # noqa: E402
from shared.okf import (  # noqa: E402
    OKF_ENTITY_TYPES,
    build_assets_manifest,
    parse_okf_document,
    validate_okf_bundle,
    write_okf_document,
)

_MIGRATE_UID_NAMESPACE = uuid.UUID("9e2f1b4c-6d3a-4c8e-a12f-5c9b7e3d1a40")

_ENTITY_TYPE_MAP: dict[str, str] = {
    "character": "character",
    "person": "character",
    "personagem": "character",
    "protagonista": "character",
    "location": "location",
    "place": "location",
    "lugar": "location",
    "local": "location",
    "organization": "organization",
    "group": "organization",
    "organizacao": "organization",
    "organização": "organization",
    "grupo": "organization",
    "faccao": "organization",
    "facção": "organization",
    "object": "object",
    "item": "object",
    "artifact": "object",
    "objeto": "object",
    "artefato": "object",
    "concept": "concept",
    "conceito": "concept",
}

_MARKDOWN_IMAGE_RE = re.compile(r"!\[([^\]]*)\]\(([^)\n]+)\)")
_EXTERNAL_SCHEME_RE = re.compile(r"^[a-zA-Z][a-zA-Z0-9+.-]*:")
_CHAPTER_H1_RE = re.compile(r"^#[ \t]+(.+?)[ \t]*#*[ \t]*$")
_FENCE_RE = re.compile(r"^[ \t]*(```|~~~)")
_KNOWN_BOOK_CONFIG_KEYS = frozenset(
    {
        "titulo",
        "title",
        "subtitulo",
        "subtitle",
        "autor",
        "author",
        "editora",
        "publisher",
        "cidade",
        "city",
        "ano",
        "year",
        "idioma",
        "language",
        "genero",
        "genre",
        "sinopse",
        "synopsis",
        "description",
        "isbn",
        "cdd",
        "faixa_etaria",
        "selo",
        "formato",
        "format",
        "tema",
        "theme",
        "layout",
        "prepress",
        "cover",
        "revisao",
        "universe_uid",
        "volume",
        "chapters",
    }
)


def _uid(prefix: str, seed: str) -> str:
    hex16 = uuid.uuid5(_MIGRATE_UID_NAMESPACE, f"{prefix}:{seed}").hex[:16]
    return f"{prefix}-{hex16}"


def _slugify_kebab(text: str, fallback: str = "item") -> str:
    normalized = unicodedata.normalize("NFKD", text)
    ascii_text = normalized.encode("ascii", "ignore").decode("ascii").lower()
    cleaned = re.sub(r"[^a-z0-9]+", "-", ascii_text).strip("-")
    return cleaned[:64] or fallback


def _normalize_entity_type(raw_type: Any) -> str:
    key = str(raw_type or "concept").strip().lower()
    mapped = _ENTITY_TYPE_MAP.get(key, "concept")
    return mapped if mapped in OKF_ENTITY_TYPES else "concept"


def _safe_load_yaml(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {}
    loaded = yaml.safe_load(path.read_text(encoding="utf-8"))
    return loaded if isinstance(loaded, dict) else {}


def _index_asset_basenames(book_dir: Path) -> dict[str, str]:
    """Mapeia nome de arquivo em assets/ para caminho relativo único (para reparo automático)."""
    assets_dir = book_dir / "assets"
    if not assets_dir.is_dir():
        return {}
    buckets: dict[str, list[str]] = {}
    for candidate in sorted(assets_dir.rglob("*")):
        if not candidate.is_file() or candidate.name.startswith("."):
            continue
        rel = candidate.relative_to(book_dir).as_posix()
        buckets.setdefault(candidate.name.lower(), []).append(rel)
    return {name: paths[0] for name, paths in buckets.items() if len(paths) == 1}


def _rewrite_markdown_image_links(
    body: str,
    *,
    book_dir: Path,
    in_chapters_subdir: bool,
    asset_index: dict[str, str],
    warnings: list[str],
) -> str:
    """Garante que links de imagem no corpo migrado sejam válidos no bundle OKF."""
    prefix = "../" if in_chapters_subdir else ""

    def _replace(match: re.Match[str]) -> str:
        alt_text = match.group(1).strip()
        raw_target = match.group(2).strip()
        if not raw_target or _EXTERNAL_SCHEME_RE.match(raw_target) or raw_target.startswith("//"):
            return match.group(0)

        target_path = raw_target.split()[0].strip().strip("<>")
        resolved_src = (book_dir / target_path).resolve()
        if resolved_src.exists():
            clean_rel = target_path.lstrip("./")
            return f"![{alt_text}]({prefix}{clean_rel})"

        basename = Path(target_path).name.lower()
        if basename in asset_index:
            repaired_rel = asset_index[basename]
            return f"![{alt_text}]({prefix}{repaired_rel})"

        warnings.append(
            f"Asset referenciado no manuscrito não encontrado em assets/: {target_path}"
        )
        label = alt_text or Path(target_path).stem
        return f"<!-- missing-asset: {target_path} -->\n*[Ilustração pendente: {label} (`{target_path}`)]*"

    return _MARKDOWN_IMAGE_RE.sub(_replace, body)


def _split_markdown_by_h1(body: str) -> list[tuple[str, str]]:
    """Divide Markdown em capítulos por headings nível 1 (# Título), ignorando blocos de código."""
    lines = body.splitlines()
    sections: list[tuple[str, list[str]]] = []
    preamble: list[str] = []
    current_title: str | None = None
    current_lines: list[str] = []
    in_fence = False

    for line in lines:
        if _FENCE_RE.match(line):
            in_fence = not in_fence

        h1_match = None if in_fence else _CHAPTER_H1_RE.match(line)
        if h1_match is not None:
            if current_title is not None:
                sections.append((current_title, current_lines))
            current_title = h1_match.group(1).strip()
            current_lines = [line]
        else:
            if current_title is None:
                preamble.append(line)
            else:
                current_lines.append(line)

    if current_title is not None:
        sections.append((current_title, current_lines))

    result: list[tuple[str, str]] = []
    preamble_text = "\n".join(preamble).strip()
    if preamble_text and sections:
        result.append(("Abertura", preamble_text))
    elif preamble_text and not sections:
        result.append(("Capítulo 1", preamble_text))

    for title, sec_lines in sections:
        sec_text = "\n".join(sec_lines).strip()
        if sec_text:
            result.append((title, sec_text))

    return result


def _render_verbetes_sections(
    verbetes_data: dict[str, Any],
    *,
    book_dir: Path,
    in_chapters_subdir: bool,
    asset_index: dict[str, str],
) -> list[tuple[str, str]]:
    """Converte ``verbetes.yaml`` (preset enciclopedia) em seções Markdown por verbete."""
    entries = verbetes_data.get("verbetes")
    if not isinstance(entries, list):
        return []

    prefix = "../" if in_chapters_subdir else ""
    sections: list[tuple[str, str]] = []
    for idx, item in enumerate(entries, start=1):
        if not isinstance(item, dict):
            continue
        palavra = str(item.get("palavra") or item.get("titulo") or f"Verbete {idx}").strip()
        etimologia = str(item.get("etimologia") or "").strip()
        curiosidade = str(item.get("curiosidade") or item.get("texto") or "").strip()
        imagem = str(item.get("imagem") or "").strip()

        lines: list[str] = [f"# {palavra}", ""]
        if etimologia:
            lines.append(f"**Etimologia:** {etimologia}")
            lines.append("")
        if curiosidade:
            lines.append(curiosidade)
            lines.append("")
        if imagem:
            candidate = book_dir / "assets" / imagem
            if candidate.is_file():
                lines.append(f"![{palavra}]({prefix}assets/{imagem})")
            elif Path(imagem).name.lower() in asset_index:
                lines.append(f"![{palavra}]({prefix}{asset_index[Path(imagem).name.lower()]})")
            else:
                lines.append(f"*[Prancha: `{imagem}`]*")
            lines.append("")
        sections.append((palavra, "\n".join(lines).strip()))
    return sections


def _extract_legacy_entities(dossie: dict[str, Any]) -> list[dict[str, Any]]:
    """Normaliza entidades de dossie.yaml (v1, legado canonical_name/entity_type ou personagens)."""
    normalized: list[dict[str, Any]] = []

    raw_entities = dossie.get("entities")
    if isinstance(raw_entities, list):
        for item in raw_entities:
            if not isinstance(item, dict):
                continue
            name = str(item.get("name") or item.get("canonical_name") or "").strip()
            if not name:
                continue
            ent_type = _normalize_entity_type(item.get("type") or item.get("entity_type"))
            raw_aliases = item.get("aliases")
            aliases = (
                [str(a).strip() for a in raw_aliases if isinstance(a, str) and a.strip()]
                if isinstance(raw_aliases, list)
                else []
            )
            desc = str(item.get("description") or "").strip()
            record: dict[str, Any] = {
                "name": name,
                "type": ent_type,
                "aliases": aliases,
                "description": desc,
            }
            if item.get("uid"):
                record["uid"] = str(item["uid"]).strip()
            if item.get("state_scene_uid") and isinstance(item.get("attributes"), dict):
                record["state_scene_uid"] = str(item["state_scene_uid"]).strip()
                record["attributes"] = dict(item["attributes"])
            elif isinstance(item.get("attributes"), dict) and item["attributes"]:
                record["_notes_attributes"] = dict(item["attributes"])

            if isinstance(item.get("relationships"), list):
                valid_rels = [
                    r for r in item["relationships"] if isinstance(r, dict) and r.get("target")
                ]
                if valid_rels:
                    record["relationships"] = valid_rels

            if isinstance(item.get("claims"), list):
                valid_claims = []
                for c in item["claims"]:
                    if not isinstance(c, dict):
                        continue
                    if not c.get("predicate") or not c.get("scene_uid"):
                        continue
                    has_ent = c.get("object_entity") is not None
                    has_val = "value" in c
                    if has_ent != has_val:
                        valid_claims.append(c)
                if valid_claims:
                    record["claims"] = valid_claims

            normalized.append(record)

    raw_personagens = dossie.get("personagens")
    if isinstance(raw_personagens, list) and not normalized:
        for item in raw_personagens:
            if not isinstance(item, dict):
                continue
            name = str(item.get("nome") or item.get("name") or "").strip()
            if not name:
                continue
            desc = str(item.get("papel") or item.get("description") or "").strip()
            extra_attrs = {
                k: v for k, v in item.items() if k not in {"nome", "name", "papel", "description"}
            }
            rec: dict[str, Any] = {
                "name": name,
                "type": "character",
                "aliases": [],
                "description": desc,
            }
            if extra_attrs:
                rec["_notes_attributes"] = extra_attrs
            normalized.append(rec)

    return normalized


def _format_yaml_section_markdown(data: dict[str, Any]) -> str:
    """Renderiza dados estruturados arbitrários de YAML como Markdown legível."""
    lines: list[str] = []
    for key, value in data.items():
        heading = str(key).replace("_", " ").strip().capitalize()
        lines.append(f"## {heading}")
        lines.append("")
        if isinstance(value, dict):
            for sub_k, sub_v in value.items():
                if isinstance(sub_v, list):
                    lines.append(f"### {sub_k}")
                    for elem in sub_v:
                        lines.append(f"- {elem}")
                    lines.append("")
                else:
                    lines.append(f"- **{sub_k}:** {sub_v}")
            lines.append("")
        elif isinstance(value, list):
            for elem in value:
                if isinstance(elem, dict):
                    summary = ", ".join(f"**{k}:** {v}" for k, v in elem.items() if v not in (None, ""))
                    lines.append(f"- {summary}")
                else:
                    lines.append(f"- {elem}")
            lines.append("")
        else:
            lines.append(str(value))
            lines.append("")
    return "\n".join(lines).strip()


def _build_style_guide_doc(cfg: BookConfig, style_sheet: dict[str, Any]) -> tuple[dict[str, Any], str]:
    fm: dict[str, Any] = {
        "type": "guide",
        "title": f"Guia de Estilo — {cfg.titulo}",
        "tags": ["editorial", "estilo"],
    }
    if style_sheet:
        fm["style_sheet"] = style_sheet

    lines: list[str] = [f"# Guia de Estilo — {cfg.titulo}", ""]
    if not style_sheet:
        lines.append("Regras tipográficas, ortográficas e lexicais do projeto.")
        return fm, "\n".join(lines)

    grafia = style_sheet.get("grafia_estrita")
    if isinstance(grafia, dict) and grafia:
        lines.extend(["## Grafia Estrita", ""])
        for canonical, variants in grafia.items():
            var_list = ", ".join(f"`{v}`" for v in variants) if isinstance(variants, list) else f"`{variants}`"
            lines.append(f"- **{canonical}** (evitar: {var_list})")
        lines.append("")

    for key, heading in (
        ("termos_anacronicos_proibidos", "Termos Anacrônicos Proibidos"),
        ("nomes_proprios_protegidos", "Nomes Próprios Protegidos"),
        ("glossario_protegido", "Glossário Protegido"),
    ):
        items = style_sheet.get(key)
        if isinstance(items, list) and items:
            lines.extend([f"## {heading}", ""])
            for item in items:
                lines.append(f"- `{item}`")
            lines.append("")

    extra = {
        k: v
        for k, v in style_sheet.items()
        if k
        not in {
            "grafia_estrita",
            "termos_anacronicos_proibidos",
            "nomes_proprios_protegidos",
            "glossario_protegido",
        }
    }
    if extra:
        lines.append(_format_yaml_section_markdown(extra))

    return fm, "\n".join(lines).strip()


def _build_illustrations_doc(cfg: BookConfig, plano: dict[str, Any]) -> tuple[dict[str, Any], str]:
    fm: dict[str, Any] = {
        "type": "illustrations",
        "title": f"Plano de Ilustrações — {cfg.titulo}",
        "tags": ["editorial", "ilustracoes"],
    }
    if plano.get("diretriz"):
        fm["diretriz"] = str(plano["diretriz"])

    lines: list[str] = [f"# Plano de Ilustrações — {cfg.titulo}", ""]
    if not plano:
        lines.append("Diretrizes visuais, cenas e especificações de arte do livro.")
        return fm, "\n".join(lines)

    if plano.get("diretriz"):
        lines.extend([f"**Diretriz visual:** {plano['diretriz']}", ""])

    capa = plano.get("capa")
    if isinstance(capa, dict):
        lines.extend(["## Capa", ""])
        for k, v in capa.items():
            val = f"`{v}`" if k == "arquivo" else str(v)
            lines.append(f"- **{k}:** {val}")
        lines.append("")

    for list_key in ("pranchas", "ilustracoes", "cenas", "spreads"):
        items = plano.get(list_key)
        if isinstance(items, list) and items:
            lines.extend([f"## {list_key.capitalize()} ({len(items)})", ""])
            for idx, entry in enumerate(items, start=1):
                if isinstance(entry, dict):
                    label = (
                        entry.get("verbete")
                        or entry.get("titulo")
                        or entry.get("cena")
                        or entry.get("id")
                        or f"Item {idx}"
                    )
                    arquivo = entry.get("arquivo") or entry.get("imagem") or entry.get("file") or ""
                    prompt = entry.get("prompt") or entry.get("descricao") or ""
                    header = f"### {idx}. {label}"
                    lines.append(header)
                    if arquivo:
                        lines.append(f"- **Arquivo:** `{arquivo}`")
                    if entry.get("proporcao"):
                        lines.append(f"- **Proporção:** `{entry['proporcao']}`")
                    if entry.get("resolucao_px"):
                        lines.append(f"- **Resolução:** `{entry['resolucao_px']}`")
                    if prompt:
                        lines.append(f"- **Direção/Prompt:** {prompt}")
                    lines.append("")
                else:
                    lines.append(f"- {entry}")
            lines.append("")

    return fm, "\n".join(lines).strip()


def _build_marketing_doc(cfg: BookConfig) -> tuple[dict[str, Any], str]:
    fm: dict[str, Any] = {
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
    }
    lines: list[str] = [
        f"# Marketing e Storefront — {cfg.titulo}",
        "",
        f"- **Selo:** `{cfg.cover.selo}`",
        f"- **Autor:** {cfg.autor}",
        f"- **Formato:** `{cfg.layout.format}`",
        "",
        "## Sinopse",
        "",
        cfg.sinopse or "Sinopse comercial pendente de preenchimento.",
        "",
        "## Pontos de Destaque",
        "",
        "- Edição cuidada do Hub Editorial.",
        "",
        "## Perguntas Frequentes (FAQ)",
        "",
        "- **Qual a faixa etária recomendada?** " + (cfg.faixa_etaria or "Leitura geral."),
    ]
    return fm, "\n".join(lines).strip()


def _prepare_target_assets(
    book_dir: Path,
    target_dir: Path,
    *,
    copy_assets: bool,
    dry_run: bool,
) -> None:
    """Prepara ``target_dir/assets`` sem duplicar binários quando ``copy_assets=False``."""
    if dry_run or target_dir == book_dir:
        return

    src_assets = book_dir / "assets"
    dst_assets = target_dir / "assets"
    if not src_assets.is_dir():
        dst_assets.mkdir(parents=True, exist_ok=True)
        return

    if copy_assets:
        if dst_assets.is_symlink():
            dst_assets.unlink()
        shutil.copytree(src_assets, dst_assets, dirs_exist_ok=True)
        return

    if dst_assets.exists() or dst_assets.is_symlink():
        return
    try:
        os.symlink(src_assets.resolve(), dst_assets, target_is_directory=True)
    except OSError:
        dst_assets.mkdir(parents=True, exist_ok=True)


def migrate_book_to_okf(
    book_dir: Path,
    *,
    out_dir: Path | None = None,
    dry_run: bool = False,
    split_chapters: bool = False,
    copy_assets: bool = False,
) -> dict[str, Any]:
    """Migra um livro legado para OKF-Editorial v1 de forma 100% não-destrutiva.

    Nunca modifica nem remove arquivos legados de ``book_dir``.
    """
    src_dir = Path(book_dir).expanduser().resolve()
    if not src_dir.is_dir():
        raise FileNotFoundError(f"Diretório do livro não encontrado: {src_dir}")

    target_dir = Path(out_dir).expanduser().resolve() if out_dir else src_dir
    cfg = load_book_config(src_dir)
    raw_book_config = _safe_load_yaml(src_dir / "book_config.yaml")
    dossie = _safe_load_yaml(src_dir / "dossie.yaml")
    style_sheet = _safe_load_yaml(src_dir / "style_sheet.yaml")
    plano_ilustracoes = _safe_load_yaml(src_dir / "plano_ilustracoes.yaml")
    verbetes_data = _safe_load_yaml(src_dir / "verbetes.yaml")

    asset_index = _index_asset_basenames(src_dir)
    warnings: list[str] = []
    planned_docs: list[tuple[Path, dict[str, Any], str]] = []

    # 1. Manuscrito (verbetes.yaml para enciclopedia, ou texto_revisado.md > texto_original.md)
    is_enciclopedia = cfg.layout.preset == "enciclopedia" and bool(verbetes_data.get("verbetes"))
    chapter_rel_paths: list[str] = []
    chapter_links_for_index: list[tuple[str, str]] = []

    if is_enciclopedia:
        sections = _render_verbetes_sections(
            verbetes_data,
            book_dir=src_dir,
            in_chapters_subdir=split_chapters,
            asset_index=asset_index,
        )
        if split_chapters and sections:
            used_names: set[str] = set()
            for idx, (sec_title, sec_body) in enumerate(sections, start=1):
                slug = _slugify_kebab(sec_title, f"verbete-{idx:02d}")
                fname = f"{idx:02d}-{slug}.md"
                while fname in used_names:
                    slug = f"{slug}-{idx}"
                    fname = f"{idx:02d}-{slug}.md"
                used_names.add(fname)

                rel_ch = f"capitulos/{fname}"
                ch_uid = _uid("ch", f"{cfg.slug}:{rel_ch}")
                safe_title = sec_title.replace('"', "'")
                ch_body = f'<!-- chapter:{ch_uid} title="{safe_title}" -->\n{sec_body}'
                planned_docs.append(
                    (
                        target_dir / rel_ch,
                        {
                            "type": "chapter",
                            "title": sec_title,
                            "uid": ch_uid,
                            "order": idx,
                        },
                        ch_body,
                    )
                )
                chapter_rel_paths.append(rel_ch)
                chapter_links_for_index.append((sec_title, fname))
        else:
            joined = "\n\n".join(sec_body for _, sec_body in sections)
            ms_uid = _uid("ch", f"{cfg.slug}:manuscrito")
            planned_docs.append(
                (
                    target_dir / "manuscrito.md",
                    {
                        "type": "chapter",
                        "title": cfg.titulo,
                        "uid": ms_uid,
                    },
                    joined or f"# {cfg.titulo}\n",
                )
            )
    else:
        source_md: Path | None = None
        for candidate_name in ("texto_revisado.md", "texto_original.md", "manuscrito_revisado.md", "manuscrito.md"):
            cand = src_dir / candidate_name
            if cand.is_file():
                source_md = cand
                break

        raw_body = ""
        if source_md is not None:
            try:
                raw_body = parse_okf_document(source_md).body
            except ValueError:
                raw_body = source_md.read_text(encoding="utf-8")
        else:
            warnings.append("Nenhum manuscrito legado encontrado; criado manuscrito.md inicial.")
            raw_body = f"# {cfg.titulo}\n\nTexto inicial.\n"

        if split_chapters:
            sections = _split_markdown_by_h1(raw_body)
            if not sections:
                sections = [(cfg.titulo, raw_body.strip() or f"# {cfg.titulo}\n")]
            used_names = set()
            for idx, (sec_title, sec_body) in enumerate(sections, start=1):
                slug = _slugify_kebab(sec_title, f"capitulo-{idx:02d}")
                fname = f"{idx:02d}-{slug}.md"
                while fname in used_names:
                    slug = f"{slug}-{idx}"
                    fname = f"{idx:02d}-{slug}.md"
                used_names.add(fname)

                rel_ch = f"capitulos/{fname}"
                ch_uid = _uid("ch", f"{cfg.slug}:{rel_ch}")
                clean_body = _rewrite_markdown_image_links(
                    sec_body,
                    book_dir=src_dir,
                    in_chapters_subdir=True,
                    asset_index=asset_index,
                    warnings=warnings,
                )
                safe_title = sec_title.replace('"', "'")
                if "<!-- chapter:" not in clean_body.lower():
                    clean_body = f'<!-- chapter:{ch_uid} title="{safe_title}" -->\n{clean_body}'
                planned_docs.append(
                    (
                        target_dir / rel_ch,
                        {
                            "type": "chapter",
                            "title": sec_title,
                            "uid": ch_uid,
                            "order": idx,
                        },
                        clean_body,
                    )
                )
                chapter_rel_paths.append(rel_ch)
                chapter_links_for_index.append((sec_title, fname))
        else:
            clean_body = _rewrite_markdown_image_links(
                raw_body,
                book_dir=src_dir,
                in_chapters_subdir=False,
                asset_index=asset_index,
                warnings=warnings,
            )
            ms_uid = _uid("ch", f"{cfg.slug}:manuscrito")
            planned_docs.append(
                (
                    target_dir / "manuscrito.md",
                    {
                        "type": "chapter",
                        "title": cfg.titulo,
                        "uid": ms_uid,
                    },
                    clean_body or f"# {cfg.titulo}\n",
                )
            )

    if chapter_rel_paths:
        cap_idx_lines = [f"# Capítulos — {cfg.titulo}", ""]
        for title_label, fname in chapter_links_for_index:
            cap_idx_lines.append(f"- [{title_label}]({fname})")
        planned_docs.append(
            (
                target_dir / "capitulos" / "index.md",
                {"type": "index", "title": f"Capítulos — {cfg.titulo}"},
                "\n".join(cap_idx_lines),
            )
        )

    # 2. Entidades (dossie.yaml -> entidades/*.md + entidades/index.md)
    entities = _extract_legacy_entities(dossie)
    entity_links: list[tuple[str, str]] = []
    used_entity_files: set[str] = set()
    for idx, ent in enumerate(entities, start=1):
        name = ent["name"]
        slug = _slugify_kebab(name, f"entidade-{idx:02d}")
        fname = f"{slug}.md"
        while fname in used_entity_files:
            fname = f"{slug}-{idx}.md"
        used_entity_files.add(fname)

        ent_uid = ent.get("uid") or _uid("ent", f"{cfg.slug}:{ent['type']}:{name}")
        ent_fm: dict[str, Any] = {
            "type": ent["type"],
            "title": name,
            "uid": ent_uid,
        }
        if ent.get("description"):
            ent_fm["description"] = ent["description"]
        if ent.get("aliases"):
            ent_fm["aliases"] = ent["aliases"]
        if ent.get("relationships"):
            ent_fm["relationships"] = ent["relationships"]
        if ent.get("claims"):
            ent_fm["claims"] = ent["claims"]
        if ent.get("attributes") and ent.get("state_scene_uid"):
            ent_fm["state_scene_uid"] = ent["state_scene_uid"]
            ent_fm["attributes"] = ent["attributes"]

        ent_body_lines = [f"# {name}", ""]
        if ent.get("description"):
            ent_body_lines.extend([ent["description"], ""])
        notes_attrs = ent.get("_notes_attributes")
        if isinstance(notes_attrs, dict) and notes_attrs:
            ent_body_lines.append("## Notas")
            ent_body_lines.append("")
            for k, v in notes_attrs.items():
                ent_body_lines.append(f"- **{k}:** {v}")
        planned_docs.append((target_dir / "entidades" / fname, ent_fm, "\n".join(ent_body_lines).strip()))
        entity_links.append((name, fname))

    ent_index_lines = [f"# Entidades — {cfg.titulo}", ""]
    if entity_links:
        for name, fname in entity_links:
            ent_index_lines.append(f"- [{name}]({fname})")
    else:
        ent_index_lines.append("Nenhuma entidade cadastrada ainda.")
    planned_docs.append(
        (
            target_dir / "entidades" / "index.md",
            {"type": "index", "title": f"Entidades — {cfg.titulo}"},
            "\n".join(ent_index_lines),
        )
    )

    # 3. Editorial (guia-estilo.md, ilustracoes.md, marketing.md, opcional dossie.md, index.md)
    editorial_links: list[tuple[str, str]] = [
        ("Guia de Estilo", "guia-estilo.md"),
        ("Plano de Ilustrações", "ilustracoes.md"),
        ("Marketing e Storefront", "marketing.md"),
    ]
    style_fm, style_body = _build_style_guide_doc(cfg, style_sheet)
    planned_docs.append((target_dir / "editorial" / "guia-estilo.md", style_fm, style_body))

    ilus_fm, ilus_body = _build_illustrations_doc(cfg, plano_ilustracoes)
    planned_docs.append((target_dir / "editorial" / "ilustracoes.md", ilus_fm, ilus_body))

    mkt_fm, mkt_body = _build_marketing_doc(cfg)
    planned_docs.append((target_dir / "editorial" / "marketing.md", mkt_fm, mkt_body))

    extra_dossier_notes = {
        k: v
        for k, v in dossie.items()
        if k
        not in {
            "schema_version",
            "titulo",
            "genero",
            "entities",
            "personagens",
            "predicates",
            "relationships",
            "claims",
        }
    }
    if extra_dossier_notes:
        dossie_md_body = f"# Dossiê Editorial — {cfg.titulo}\n\n" + _format_yaml_section_markdown(
            extra_dossier_notes
        )
        planned_docs.append(
            (
                target_dir / "editorial" / "dossie.md",
                {
                    "type": "guide",
                    "title": f"Dossiê Editorial — {cfg.titulo}",
                    "tags": ["editorial", "dossie"],
                },
                dossie_md_body,
            )
        )
        editorial_links.append(("Dossiê Editorial", "dossie.md"))

    ed_index_lines = [f"# Editorial — {cfg.titulo}", ""]
    for label, fname in editorial_links:
        ed_index_lines.append(f"- [{label}]({fname})")
    planned_docs.append(
        (
            target_dir / "editorial" / "index.md",
            {"type": "index", "title": f"Editorial — {cfg.titulo}"},
            "\n".join(ed_index_lines),
        )
    )

    # 4. index.md (type: book)
    book_uid = _uid("book", cfg.slug)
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
    if cfg.volume is not None:
        index_fm["volume"] = cfg.volume
    if cfg.revisao:
        index_fm["revisao"] = cfg.revisao
    if chapter_rel_paths:
        index_fm["chapters"] = chapter_rel_paths
    if isinstance(dossie.get("predicates"), list) and dossie["predicates"]:
        index_fm["predicates"] = dossie["predicates"]

    # Preserva metadados editoriais extras de book_config.yaml (ex.: creditos, tema_plural, cor_capa)
    for k, v in raw_book_config.items():
        if k not in _KNOWN_BOOK_CONFIG_KEYS and k not in index_fm and v not in (None, ""):
            index_fm[k] = v

    index_body_lines = [
        f"# {cfg.titulo}",
        "",
    ]
    if cfg.sinopse:
        index_body_lines.extend([cfg.sinopse, ""])
    index_body_lines.extend(["## Estrutura do Bundle OKF", ""])
    if chapter_rel_paths:
        index_body_lines.append("- [Capítulos](capitulos/index.md)")
    else:
        index_body_lines.append("- [Manuscrito](manuscrito.md)")
    index_body_lines.extend(
        [
            "- [Editorial](editorial/index.md)",
            "- [Entidades](entidades/index.md)",
            "- [Manifesto de Assets](assets.manifest.yaml)",
        ]
    )
    planned_docs.insert(0, (target_dir / "index.md", index_fm, "\n".join(index_body_lines)))

    # 5. Manifesto de assets baseado no diretório original
    manifest = build_assets_manifest(src_dir)
    manifest_path = target_dir / "assets.manifest.yaml"

    files_planned = [
        path.relative_to(target_dir).as_posix() for path, _, _ in planned_docs
    ] + ["assets.manifest.yaml"]

    if dry_run:
        return {
            "source_dir": str(src_dir),
            "target_dir": str(target_dir),
            "dry_run": True,
            "split_chapters": split_chapters,
            "copy_assets": copy_assets,
            "files_planned": files_planned,
            "files_written": [],
            "entities_count": len(entity_links),
            "chapters_count": len(chapter_rel_paths),
            "assets_count": manifest["total_files"],
            "warnings": warnings,
            "validation_errors": [],
            "validation_warnings": [],
            "valid": True,
        }

    target_dir.mkdir(parents=True, exist_ok=True)
    _prepare_target_assets(src_dir, target_dir, copy_assets=copy_assets, dry_run=False)

    files_written: list[str] = []
    for doc_path, fm, body in planned_docs:
        write_okf_document(doc_path, fm, body)
        files_written.append(doc_path.relative_to(target_dir).as_posix())

    manifest_path.write_text(
        yaml.safe_dump(manifest, allow_unicode=True, sort_keys=False, indent=2),
        encoding="utf-8",
    )
    files_written.append("assets.manifest.yaml")

    issues = validate_okf_bundle(target_dir)
    errors = [asdict(i) for i in issues if i.severity == "error"]
    val_warnings = [asdict(i) for i in issues if i.severity == "warning"]

    return {
        "source_dir": str(src_dir),
        "target_dir": str(target_dir),
        "dry_run": False,
        "split_chapters": split_chapters,
        "copy_assets": copy_assets,
        "files_planned": files_planned,
        "files_written": files_written,
        "entities_count": len(entity_links),
        "chapters_count": len(chapter_rel_paths),
        "assets_count": manifest["total_files"],
        "warnings": warnings,
        "validation_errors": errors,
        "validation_warnings": val_warnings,
        "valid": len(errors) == 0,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Migrador não-destrutivo de livro legado para OKF-Editorial v1"
    )
    parser.add_argument("--book-dir", required=True, help="Slug em inputs/ ou caminho do livro")
    parser.add_argument("--out-dir", default=None, help="Diretório de saída para o bundle OKF")
    parser.add_argument(
        "--split-chapters",
        action="store_true",
        help="Divide o manuscrito (ou verbetes) em capitulos/*.md",
    )
    parser.add_argument(
        "--copy-assets",
        action="store_true",
        help="Copia binários de assets/ para out-dir (padrão: apenas referencia/symlink + manifesto)",
    )
    parser.add_argument("--dry-run", action="store_true", help="Simula a migração sem gravar arquivos")
    parser.add_argument("--json", action="store_true", dest="as_json", help="Emite relatório em JSON")
    args = parser.parse_args(argv)

    book_dir = resolve_book_dir(REPO_ROOT, args.book_dir)
    out_dir = Path(args.out_dir).expanduser().resolve() if args.out_dir else None
    result = migrate_book_to_okf(
        book_dir,
        out_dir=out_dir,
        dry_run=args.dry_run,
        split_chapters=args.split_chapters,
        copy_assets=args.copy_assets,
    )

    if args.as_json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        status = "DRY-RUN" if result["dry_run"] else ("OK" if result["valid"] else "ERROS")
        print(f"📦 [OKF Migrate] {status} | {result['source_dir']} -> {result['target_dir']}")
        print(
            f"   arquivos={len(result['files_written'] or result['files_planned'])} | "
            f"capítulos={result['chapters_count']} | entidades={result['entities_count']} | "
            f"assets={result['assets_count']}"
        )
        for warn in result["warnings"]:
            print(f"   ⚠️ {warn}")
        for err in result["validation_errors"]:
            print(f"   ❌ [{err['path']}] {err['message']}", file=sys.stderr)

    return 0 if result["valid"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
