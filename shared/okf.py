"""Núcleo de domínio OKF-Editorial v1: leitura, validação, montagem e manifesto de assets.

Módulo puro sem acoplamento a CLI, banco de dados ou transporte externo (FTP/HTTP).
"""

from __future__ import annotations

import hashlib
import json
import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final
from urllib.parse import unquote

import yaml

from shared.knowledge_contract import ENTITY_TYPES, KNOWLEDGE_SCHEMA_VERSION, VALUE_KINDS

OKF_SCHEMA_ID: Final[str] = "urn:hub-editorial:okf:v1"
OKF_SCHEMA_PATH: Final[Path] = Path(__file__).resolve().with_name("okf.schema.json")

OKF_DOCUMENT_TYPES: Final[frozenset[str]] = frozenset(
    {
        "book",
        "universe",
        "chapter",
        "character",
        "location",
        "organization",
        "object",
        "concept",
        "guide",
        "marketing",
        "illustrations",
        "index",
    }
)
OKF_ENTITY_TYPES: Final[frozenset[str]] = frozenset(ENTITY_TYPES)
UNIVERSE_ENTITY_SUBDIRS: Final[tuple[str, ...]] = (
    "personagens",
    "lugares",
    "organizacoes",
    "objetos",
    "conceitos",
)

_IGNORED_DIR_NAMES: Final[frozenset[str]] = frozenset(
    {".git", ".obsidian", ".venv", "__pycache__", "_build", "node_modules"}
)
_IGNORED_ASSET_FILES: Final[frozenset[str]] = frozenset({".DS_Store", "Thumbs.db"})

_FRONTMATTER_RE = re.compile(
    r"^(?:\ufeff)?---[ \t]*\r?\n(.*?)\r?\n(?:---|\.\.\.)[ \t]*(?:\r?\n|$)",
    re.DOTALL,
)
_EMPTY_FRONTMATTER_RE = re.compile(
    r"^(?:\ufeff)?---[ \t]*\r?\n(?:---|\.\.\.)[ \t]*(?:\r?\n|$)"
)
_CHAPTER_MARKER_RE = re.compile(r"<!--\s*chapter\s*:", re.IGNORECASE)
_HEADING_LINE_RE = re.compile(r"^(?:#{1,6}[ \t]+|<h[1-6]\b)", re.IGNORECASE)
_FENCED_CODE_RE = re.compile(r"(^```[^\n]*\n.*?^```[ \t]*$|^~~~[^\n]*\n.*?^~~~[ \t]*$)", re.MULTILINE | re.DOTALL)
_INLINE_CODE_RE = re.compile(r"`[^`\n]+`")
_MARKDOWN_LINK_RE = re.compile(r"!?\[[^\]]*\]\(([^)\n]+)\)")
_EXTERNAL_SCHEME_RE = re.compile(r"^[a-zA-Z][a-zA-Z0-9+.-]*:")
_HTML_COMMENT_RE = re.compile(r"<!--.*?-->", re.DOTALL)


@dataclass(frozen=True, slots=True)
class OkfDocument:
    path: Path
    frontmatter: dict[str, Any]
    body: str
    raw_text: str


@dataclass(frozen=True, slots=True)
class OkfValidationIssue:
    severity: str  # "error" | "warning"
    path: str
    message: str


@dataclass(frozen=True, slots=True)
class AssembledManuscript:
    text: str
    source_sha256: str
    relative_path: str
    chapter_files: tuple[Path, ...]
    byte_size: int
    modified_ns: int


def load_okf_schema() -> dict[str, Any]:
    """Carrega o JSON Schema Draft 2020-12 de OKF-Editorial v1."""
    return json.loads(OKF_SCHEMA_PATH.read_text(encoding="utf-8"))


def parse_okf_document(path: str | Path) -> OkfDocument:
    """Lê um documento Markdown OKF e separa frontmatter YAML do corpo."""
    doc_path = Path(path)
    raw_text = doc_path.read_text(encoding="utf-8")

    empty_match = _EMPTY_FRONTMATTER_RE.match(raw_text)
    if empty_match is not None:
        body = raw_text[empty_match.end() :].lstrip("\r\n")
        return OkfDocument(path=doc_path, frontmatter={}, body=body, raw_text=raw_text)

    match = _FRONTMATTER_RE.match(raw_text)
    if match is None:
        clean_body = raw_text.lstrip("\ufeff")
        return OkfDocument(path=doc_path, frontmatter={}, body=clean_body, raw_text=raw_text)

    yaml_source = match.group(1)
    try:
        loaded = yaml.safe_load(yaml_source)
    except yaml.YAMLError as exc:
        raise ValueError(f"Frontmatter YAML inválido em {doc_path}: {exc}") from exc

    if loaded is None:
        frontmatter: dict[str, Any] = {}
    elif isinstance(loaded, dict):
        frontmatter = loaded
    else:
        raise ValueError(
            f"Frontmatter YAML em {doc_path} deve ser um mapeamento (obtido {type(loaded).__name__})"
        )

    body = raw_text[match.end() :].lstrip("\r\n")
    return OkfDocument(path=doc_path, frontmatter=frontmatter, body=body, raw_text=raw_text)


def write_okf_document(path: str | Path, frontmatter: dict[str, Any], body: str) -> Path:
    """Serializa frontmatter YAML + corpo Markdown em formato OKF determinístico."""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    dumped = yaml.safe_dump(
        frontmatter,
        allow_unicode=True,
        sort_keys=False,
        indent=2,
    )
    if dumped and not dumped.endswith("\n"):
        dumped += "\n"
    clean_body = body.strip("\r\n")
    if clean_body:
        content = f"---\n{dumped}---\n\n{clean_body}\n"
    else:
        content = f"---\n{dumped}---\n"
    target.write_text(content, encoding="utf-8")
    return target


def _safe_index_frontmatter(directory: str | Path) -> dict[str, Any]:
    index_path = Path(directory) / "index.md"
    if not index_path.is_file():
        return {}
    try:
        return parse_okf_document(index_path).frontmatter
    except (OSError, ValueError):
        return {}


def is_okf_book(book_dir: str | Path) -> bool:
    """Retorna True se ``book_dir/index.md`` existir com frontmatter ``type == 'book'``."""
    fm = _safe_index_frontmatter(book_dir)
    return str(fm.get("type", "")).strip().lower() == "book"


def is_okf_universe(path: str | Path) -> bool:
    """Retorna True se ``path/index.md`` existir com frontmatter ``type == 'universe'``."""
    fm = _safe_index_frontmatter(path)
    return str(fm.get("type", "")).strip().lower() == "universe"


def resolve_universe_dir(book_dir: str | Path) -> Path | None:
    """Resolve o diretório do universo OKF associado ao livro, se existir.

    Ordem de resolução:
    1. ``universe_dir`` explícito no frontmatter de ``index.md``;
    2. Diretório pai ou avô contendo ``index.md`` com ``type: universe``
       (ex.: ``universos/<saga>/livros/<vol>``).
    """
    bdir = Path(book_dir).expanduser().resolve()
    fm = _safe_index_frontmatter(bdir)

    explicit = fm.get("universe_dir")
    if isinstance(explicit, str) and explicit.strip():
        raw_target = Path(explicit.strip()).expanduser()
        candidate = raw_target if raw_target.is_absolute() else (bdir / raw_target)
        candidate = candidate.resolve()
        if candidate.is_dir() and is_okf_universe(candidate):
            return candidate

    ancestors: list[Path] = []
    if bdir.parent != bdir:
        ancestors.append(bdir.parent)
        if bdir.parent.parent != bdir.parent:
            ancestors.append(bdir.parent.parent)

    for ancestor in ancestors:
        if is_okf_universe(ancestor):
            return ancestor.resolve()

    return None


def _is_hidden_or_ignored(path: Path, root: Path) -> bool:
    try:
        rel_parts = path.relative_to(root).parts
    except ValueError:
        return True
    for part in rel_parts:
        if part in _IGNORED_DIR_NAMES or part.startswith("."):
            return True
    return False


def _validate_frontmatter_fields(
    rel_path: str,
    fm: dict[str, Any],
    issues: list[OkfValidationIssue],
    *,
    expected_root_types: frozenset[str] | None = None,
) -> None:
    doc_type = fm.get("type")
    if not isinstance(doc_type, str) or not doc_type.strip():
        issues.append(OkfValidationIssue("error", rel_path, "Campo obrigatório 'type' ausente ou vazio"))
        doc_type_norm = ""
    else:
        doc_type_norm = doc_type.strip().lower()
        if doc_type_norm not in OKF_DOCUMENT_TYPES:
            issues.append(
                OkfValidationIssue(
                    "error",
                    rel_path,
                    f"Tipo OKF inválido '{doc_type}'. Esperado um de: {', '.join(sorted(OKF_DOCUMENT_TYPES))}",
                )
            )
        elif expected_root_types is not None and doc_type_norm not in expected_root_types:
            issues.append(
                OkfValidationIssue(
                    "error",
                    rel_path,
                    f"index.md na raiz do bundle deve ter type em {sorted(expected_root_types)}, obtido '{doc_type}'",
                )
            )

    title = fm.get("title")
    if not isinstance(title, str) or not title.strip():
        issues.append(OkfValidationIssue("error", rel_path, "Campo obrigatório 'title' ausente ou vazio"))

    if "tags" in fm and fm["tags"] is not None:
        tags = fm["tags"]
        if not isinstance(tags, list) or any(not isinstance(t, str) or not t.strip() for t in tags):
            issues.append(OkfValidationIssue("error", rel_path, "Campo 'tags' deve ser uma lista de textos"))

    if "aliases" in fm and fm["aliases"] is not None:
        aliases = fm["aliases"]
        if not isinstance(aliases, list) or any(not isinstance(a, str) or not a.strip() for a in aliases):
            issues.append(OkfValidationIssue("error", rel_path, "Campo 'aliases' deve ser uma lista de textos"))

    if "volume" in fm and fm["volume"] is not None:
        vol = fm["volume"]
        if isinstance(vol, bool) or not isinstance(vol, int) or vol < 1:
            issues.append(OkfValidationIssue("error", rel_path, "Campo 'volume' deve ser inteiro >= 1"))

    if "asset_refs" in fm and fm["asset_refs"] is not None:
        refs = fm["asset_refs"]
        if not isinstance(refs, list) or any(not isinstance(r, str) or not r.strip() for r in refs):
            issues.append(OkfValidationIssue("error", rel_path, "Campo 'asset_refs' deve ser uma lista de textos"))

    if "attributes" in fm and fm["attributes"] is not None:
        if not isinstance(fm["attributes"], dict):
            issues.append(OkfValidationIssue("error", rel_path, "Campo 'attributes' deve ser um mapa"))
        elif fm["attributes"] and doc_type_norm in OKF_ENTITY_TYPES and not fm.get("state_scene_uid"):
            issues.append(
                OkfValidationIssue(
                    "warning",
                    rel_path,
                    "Card de entidade define 'attributes' sem 'state_scene_uid' (não será ingerido como estado de cena)",
                )
            )

    if "predicates" in fm and fm["predicates"] is not None:
        preds = fm["predicates"]
        if not isinstance(preds, list):
            issues.append(OkfValidationIssue("error", rel_path, "Campo 'predicates' deve ser uma lista"))
        else:
            for idx, pred in enumerate(preds):
                if not isinstance(pred, dict) or not pred.get("code"):
                    issues.append(
                        OkfValidationIssue("error", rel_path, f"predicates[{idx}] exige 'code'")
                    )
                    continue
                if pred.get("value_kind", "any") not in VALUE_KINDS:
                    issues.append(
                        OkfValidationIssue("error", rel_path, f"predicates[{idx}].value_kind inválido")
                    )

    if "relationships" in fm and fm["relationships"] is not None:
        rels = fm["relationships"]
        if not isinstance(rels, list):
            issues.append(OkfValidationIssue("error", rel_path, "Campo 'relationships' deve ser uma lista"))
        else:
            for idx, rel in enumerate(rels):
                if not isinstance(rel, dict) or not rel.get("target"):
                    issues.append(
                        OkfValidationIssue("error", rel_path, f"relationships[{idx}] exige 'target'")
                    )

    if "claims" in fm and fm["claims"] is not None:
        claims = fm["claims"]
        if not isinstance(claims, list):
            issues.append(OkfValidationIssue("error", rel_path, "Campo 'claims' deve ser uma lista"))
        else:
            for idx, claim in enumerate(claims):
                if not isinstance(claim, dict):
                    issues.append(OkfValidationIssue("error", rel_path, f"claims[{idx}] deve ser um mapa"))
                    continue
                for req in ("predicate", "scene_uid"):
                    if not claim.get(req):
                        issues.append(
                            OkfValidationIssue("error", rel_path, f"claims[{idx}].{req} é obrigatório")
                        )
                has_entity = claim.get("object_entity") is not None
                has_value = "value" in claim
                if has_entity == has_value:
                    issues.append(
                        OkfValidationIssue(
                            "error",
                            rel_path,
                            f"claims[{idx}] deve informar exatamente 'object_entity' ou 'value'",
                        )
                    )
                if claim.get("valid_to_scene_uid") and not claim.get("valid_from_scene_uid"):
                    issues.append(
                        OkfValidationIssue(
                            "error",
                            rel_path,
                            f"claims[{idx}].valid_from_scene_uid é obrigatório quando valid_to_scene_uid existe",
                        )
                    )


def _strip_code_spans(markdown_text: str) -> str:
    without_fences = _FENCED_CODE_RE.sub("", markdown_text)
    return _INLINE_CODE_RE.sub("", without_fences)


def _extract_relative_link_target(raw_target: str) -> str | None:
    target = raw_target.strip()
    if not target:
        return None
    if target.startswith("<"):
        end_idx = target.find(">")
        if end_idx != -1:
            target = target[1:end_idx].strip()
    else:
        # Remove optional Markdown link title: path.md "Title"
        target = target.split()[0].strip()

    if not target or target.startswith("#"):
        return None
    if _EXTERNAL_SCHEME_RE.match(target) or target.startswith("//"):
        return None

    # Remove #fragment and ?query
    target = target.split("#", 1)[0].split("?", 1)[0].strip()
    if not target:
        return None
    return unquote(target)


def _requires_frontmatter(md_file: Path, root: Path) -> bool:
    rel = md_file.relative_to(root)
    if rel.as_posix() == "index.md":
        return True
    if not rel.parts:
        return False
    top = rel.parts[0]
    if top == "entidades":
        return True
    if top == "universo" and len(rel.parts) >= 2 and rel.parts[1] in UNIVERSE_ENTITY_SUBDIRS:
        return True
    return False


def validate_okf_bundle(root_dir: str | Path) -> list[OkfValidationIssue]:
    """Valida um bundle OKF (livro ou universo) e retorna lista de problemas encontrados."""
    root = Path(root_dir).expanduser().resolve()
    issues: list[OkfValidationIssue] = []

    if not root.exists() or not root.is_dir():
        return [OkfValidationIssue("error", str(root), "Diretório do bundle OKF não encontrado")]

    index_path = root / "index.md"
    if not index_path.is_file():
        issues.append(OkfValidationIssue("error", "index.md", "Arquivo obrigatório 'index.md' não encontrado"))
        return issues

    index_doc: OkfDocument | None = None
    try:
        index_doc = parse_okf_document(index_path)
    except ValueError as exc:
        issues.append(OkfValidationIssue("error", "index.md", str(exc)))

    if index_doc is not None:
        if not index_doc.frontmatter:
            issues.append(
                OkfValidationIssue("error", "index.md", "index.md deve conter frontmatter YAML OKF")
            )
        else:
            _validate_frontmatter_fields(
                "index.md",
                index_doc.frontmatter,
                issues,
                expected_root_types=frozenset({"book", "universe"}),
            )

            chapters = index_doc.frontmatter.get("chapters")
            if chapters is not None:
                if not isinstance(chapters, list):
                    issues.append(
                        OkfValidationIssue("error", "index.md", "Campo 'chapters' deve ser uma lista")
                    )
                else:
                    seen_chapters: set[str] = set()
                    for idx, entry in enumerate(chapters):
                        if not isinstance(entry, str) or not entry.strip():
                            issues.append(
                                OkfValidationIssue(
                                    "error",
                                    "index.md",
                                    f"chapters[{idx}] deve ser um caminho relativo não vazio",
                                )
                            )
                            continue
                        norm_entry = Path(entry.strip()).as_posix()
                        if norm_entry in seen_chapters:
                            issues.append(
                                OkfValidationIssue(
                                    "error",
                                    "index.md",
                                    f"Capítulo duplicado em 'chapters': {entry}",
                                )
                            )
                        seen_chapters.add(norm_entry)

                        chapter_path = (root / entry.strip()).resolve()
                        try:
                            chapter_path.relative_to(root)
                        except ValueError:
                            issues.append(
                                OkfValidationIssue(
                                    "error",
                                    "index.md",
                                    f"Capítulo fora do diretório do livro: {entry}",
                                )
                            )
                            continue
                        if not chapter_path.is_file():
                            issues.append(
                                OkfValidationIssue(
                                    "error",
                                    "index.md",
                                    f"Capítulo declarado em 'chapters' não encontrado: {entry}",
                                )
                            )

            explicit_universe = index_doc.frontmatter.get("universe_dir")
            if isinstance(explicit_universe, str) and explicit_universe.strip():
                raw_target = Path(explicit_universe.strip()).expanduser()
                u_candidate = raw_target if raw_target.is_absolute() else (root / raw_target)
                u_candidate = u_candidate.resolve()
                if not u_candidate.is_dir() or not is_okf_universe(u_candidate):
                    issues.append(
                        OkfValidationIssue(
                            "error",
                            "index.md",
                            f"universe_dir inválido ou sem index.md type=universe: {explicit_universe}",
                        )
                    )

    for md_file in sorted(root.rglob("*.md")):
        if _is_hidden_or_ignored(md_file, root):
            continue
        rel_md = md_file.relative_to(root).as_posix()

        if rel_md == "index.md":
            doc = index_doc
            if doc is None:
                continue
        else:
            try:
                doc = parse_okf_document(md_file)
            except ValueError as exc:
                issues.append(OkfValidationIssue("error", rel_md, str(exc)))
                continue

            if doc.frontmatter:
                _validate_frontmatter_fields(rel_md, doc.frontmatter, issues)
            elif _requires_frontmatter(md_file, root):
                issues.append(
                    OkfValidationIssue(
                        "error",
                        rel_md,
                        "Documento OKF obrigatório sem frontmatter YAML",
                    )
                )

        # Validar asset_refs no frontmatter, se presentes
        asset_refs = doc.frontmatter.get("asset_refs")
        if isinstance(asset_refs, list):
            for ref in asset_refs:
                if not isinstance(ref, str) or not ref.strip():
                    continue
                if _EXTERNAL_SCHEME_RE.match(ref.strip()):
                    continue
                ref_path = (root / ref.strip()).resolve()
                alt_path = (md_file.parent / ref.strip()).resolve()
                if not ref_path.exists() and not alt_path.exists():
                    issues.append(
                        OkfValidationIssue(
                            "error",
                            rel_md,
                            f"Referência em 'asset_refs' não encontrada: {ref}",
                        )
                    )

        # Validar links relativos no corpo Markdown (ignorando blocos/spans de código)
        scannable_body = _strip_code_spans(doc.body)
        for match in _MARKDOWN_LINK_RE.finditer(scannable_body):
            rel_target = _extract_relative_link_target(match.group(1))
            if rel_target is None:
                continue
            resolved_target = (md_file.parent / rel_target).resolve()
            if not resolved_target.exists():
                issues.append(
                    OkfValidationIssue(
                        "error",
                        rel_md,
                        f"Link relativo quebrado: {rel_target}",
                    )
                )

    return issues


def _body_starts_with_heading(body: str) -> bool:
    for line in body.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        if stripped.startswith("<!--") and stripped.endswith("-->"):
            continue
        return _HEADING_LINE_RE.match(stripped) is not None
    return False


def _format_chapter_block(doc: OkfDocument) -> str:
    body = doc.body.strip()
    fm = doc.frontmatter
    uid = str(fm.get("uid") or "").strip()
    title = str(fm.get("title") or "").strip()

    prefix_lines: list[str] = []
    if uid and not _CHAPTER_MARKER_RE.search(body):
        if title:
            safe_title = title.replace('"', "'")
            prefix_lines.append(f'<!-- chapter:{uid} title="{safe_title}" -->')
        else:
            prefix_lines.append(f"<!-- chapter:{uid} -->")

    if title and not _body_starts_with_heading(body):
        prefix_lines.append(f"# {title}")

    if not prefix_lines:
        return body
    if not body:
        return "\n".join(prefix_lines)
    return "\n".join(prefix_lines) + "\n\n" + body


def assemble_manuscript(book_dir: str | Path, *, prefer_revised: bool = True) -> AssembledManuscript:
    """Monta o manuscrito canônico de um livro (multi-capítulo OKF ou arquivo único).

    - Se ``index.md`` declarar uma lista não-vazia ``chapters``, lê cada capítulo na ordem
      declarada, remove frontmatter YAML, injeta âncora ``<!-- chapter:<uid> title="..." -->``
      (quando ``uid`` existe e ainda não há âncora no corpo) e título ``# <title>`` (se o corpo
      não começar com heading), calcula ``source_sha256`` composto determinístico e retorna
      ``relative_path = "index.md#chapters"``.
    - Caso contrário, resolve o manuscrito único em ordem de precedência:
      ``manuscrito_revisado.md`` -> ``manuscrito.md`` -> ``texto_revisado.md`` -> ``texto_original.md``
      (quando ``prefer_revised=True``; se ``False``, prefere ``manuscrito.md`` -> ``texto_original.md``).
    """
    bdir = Path(book_dir).expanduser().resolve()
    index_path = bdir / "index.md"
    index_fm = _safe_index_frontmatter(bdir)
    raw_chapters = index_fm.get("chapters")

    if isinstance(raw_chapters, list) and len(raw_chapters) > 0:
        chapter_paths: list[Path] = []
        chapter_blocks: list[str] = []
        hasher = hashlib.sha256()
        max_mtime_ns = index_path.stat().st_mtime_ns if index_path.is_file() else 0

        for entry in raw_chapters:
            if not isinstance(entry, str) or not entry.strip():
                raise ValueError("Entrada inválida na lista 'chapters' de index.md")
            chapter_path = (bdir / entry.strip()).resolve()
            try:
                rel_posix = chapter_path.relative_to(bdir).as_posix()
            except ValueError as exc:
                raise ValueError(f"Capítulo fora do diretório do livro: {entry}") from exc
            if not chapter_path.is_file():
                raise FileNotFoundError(f"Capítulo OKF não encontrado: {entry}")

            raw_bytes = chapter_path.read_bytes()
            stat = chapter_path.stat()
            if stat.st_mtime_ns > max_mtime_ns:
                max_mtime_ns = stat.st_mtime_ns

            hasher.update(rel_posix.encode("utf-8"))
            hasher.update(b"\0")
            hasher.update(hashlib.sha256(raw_bytes).digest())
            hasher.update(b"\n")

            doc = parse_okf_document(chapter_path)
            chapter_blocks.append(_format_chapter_block(doc))
            chapter_paths.append(chapter_path)

        assembled_text = "\n\n".join(block for block in chapter_blocks if block)
        if assembled_text and not assembled_text.endswith("\n"):
            assembled_text += "\n"
        encoded = assembled_text.encode("utf-8")
        return AssembledManuscript(
            text=assembled_text,
            source_sha256=hasher.hexdigest(),
            relative_path="index.md#chapters",
            chapter_files=tuple(chapter_paths),
            byte_size=len(encoded),
            modified_ns=max_mtime_ns,
        )

    candidates = (
        ("manuscrito_revisado.md", "manuscrito.md", "texto_revisado.md", "texto_original.md")
        if prefer_revised
        else ("manuscrito.md", "texto_original.md", "manuscrito_revisado.md", "texto_revisado.md")
    )
    chosen: Path | None = None
    for name in candidates:
        candidate = bdir / name
        if candidate.is_file():
            chosen = candidate.resolve()
            break

    if chosen is None:
        raise FileNotFoundError(
            f"Nenhum arquivo de manuscrito encontrado em {bdir} (tentados: {', '.join(candidates)})"
        )

    raw_bytes = chosen.read_bytes()
    stat = chosen.stat()
    text = raw_bytes.decode("utf-8")
    return AssembledManuscript(
        text=text,
        source_sha256=hashlib.sha256(raw_bytes).hexdigest(),
        relative_path=chosen.relative_to(bdir).as_posix(),
        chapter_files=(chosen,),
        byte_size=len(raw_bytes),
        modified_ns=stat.st_mtime_ns,
    )


def materialize_layout_manuscript(
    book_dir: str | Path,
    build_dir: str | Path,
    *,
    prefer_revised: bool = True,
) -> Path:
    """Resolve o manuscrito para diagramação; materializa multi-capítulo apenas em ``build_dir``.

    Nunca grava arquivos dentro de ``book_dir``.
    """
    bdir = Path(book_dir).expanduser().resolve()
    assembled = assemble_manuscript(bdir, prefer_revised=prefer_revised)
    if assembled.relative_path != "index.md#chapters":
        return assembled.chapter_files[0]

    out_dir = Path(build_dir).expanduser().resolve()
    if out_dir == bdir or bdir in out_dir.parents:
        raise ValueError("build_dir não pode estar dentro de book_dir")

    out_dir.mkdir(parents=True, exist_ok=True)
    target = out_dir / "assembled_manuscript.md"
    payload_bytes = assembled.text.encode("utf-8")
    if not target.is_file() or target.read_bytes() != payload_bytes:
        target.write_bytes(payload_bytes)
    return target


def _extract_first_paragraph(body: str) -> str:
    cleaned = _HTML_COMMENT_RE.sub("", body)
    lines = cleaned.splitlines()
    paragraph_lines: list[str] = []
    for line in lines:
        stripped = line.strip()
        if not stripped:
            if paragraph_lines:
                break
            continue
        if _HEADING_LINE_RE.match(stripped):
            if paragraph_lines:
                break
            continue
        paragraph_lines.append(stripped)
    return " ".join(paragraph_lines).strip()


def _dedupe_strings(values: list[str]) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for item in values:
        cleaned = str(item).strip()
        if not cleaned:
            continue
        folded = cleaned.casefold()
        if folded in seen:
            continue
        seen.add(folded)
        result.append(cleaned)
    return result


def _collect_entity_card_files(directory: Path) -> list[Path]:
    if not directory.is_dir():
        return []
    result: list[Path] = []
    for md_file in sorted(directory.rglob("*.md")):
        if _is_hidden_or_ignored(md_file, directory):
            continue
        result.append(md_file.resolve())
    return result


def load_okf_knowledge_payload(
    book_dir: str | Path,
    *,
    include_universe: bool = True,
) -> tuple[dict[str, Any], str, list[str]]:
    """Agrega cards OKF locais e do universo em um payload compatível com ``knowledge_contract``.

    Retorna ``(payload, composite_sha256, relative_sources)``.
    Cards locais sobrescrevem/mesclam cards do universo por ``uid`` ou ``name`` (casefold)
    sem duplicatas.
    """
    bdir = Path(book_dir).expanduser().resolve()
    universe_dir = resolve_universe_dir(bdir) if include_universe else None

    # Lista ordenada de (path, from_universe, is_index_meta)
    scanned_cards: list[tuple[Path, bool]] = []
    meta_files: list[Path] = []

    if universe_dir is not None:
        u_index = universe_dir / "index.md"
        if u_index.is_file():
            meta_files.append(u_index.resolve())
        for subdir in UNIVERSE_ENTITY_SUBDIRS:
            for card in _collect_entity_card_files(universe_dir / "universo" / subdir):
                scanned_cards.append((card, True))

    book_index = bdir / "index.md"
    if book_index.is_file():
        meta_files.append(book_index.resolve())

    for card in _collect_entity_card_files(bdir / "entidades"):
        scanned_cards.append((card, False))

    editorial_dir = bdir / "editorial"
    if editorial_dir.is_dir():
        for candidate in sorted(editorial_dir.glob("personagens*.md")):
            if candidate.is_file() and not candidate.name.startswith("."):
                scanned_cards.append((candidate.resolve(), False))

    predicates_by_code: dict[str, dict[str, Any]] = {}
    entities_list: list[dict[str, Any]] = []
    entity_index_by_uid: dict[str, int] = {}
    entity_index_by_name: dict[str, int] = {}
    relationships_list: list[dict[str, Any]] = []
    seen_relationships: set[tuple[str, str, str, str]] = set()
    claims_list: list[dict[str, Any]] = []
    seen_claims: set[str] = set()

    source_records: list[tuple[str, bytes]] = []

    def _rel_source(path: Path) -> str:
        rel = os.path.relpath(path, bdir)
        return Path(rel).as_posix()

    def _ingest_predicates(fm: dict[str, Any]) -> bool:
        preds = fm.get("predicates")
        if not isinstance(preds, list) or not preds:
            return False
        added = False
        for pred in preds:
            if isinstance(pred, dict) and pred.get("code"):
                predicates_by_code[str(pred["code"]).strip()] = dict(pred)
                added = True
        return added

    for meta_path in meta_files:
        try:
            doc = parse_okf_document(meta_path)
        except (OSError, ValueError):
            continue
        if _ingest_predicates(doc.frontmatter):
            source_records.append((_rel_source(meta_path), meta_path.read_bytes()))

    for card_path, from_universe in scanned_cards:
        doc = parse_okf_document(card_path)
        fm = doc.frontmatter
        entity_type = str(fm.get("type", "")).strip().lower()
        if entity_type not in OKF_ENTITY_TYPES:
            continue

        raw_name = fm.get("title") or fm.get("name")
        if not isinstance(raw_name, str) or not raw_name.strip():
            continue
        name = raw_name.strip()

        source_records.append((_rel_source(card_path), card_path.read_bytes()))
        _ingest_predicates(fm)

        uid = str(fm.get("uid") or "").strip()
        universe_uid = str(fm.get("universe_uid") or "").strip()
        if from_universe and not universe_uid and uid:
            universe_uid = uid

        description = str(fm.get("description") or "").strip()
        if not description:
            description = _extract_first_paragraph(doc.body)

        raw_aliases = fm.get("aliases")
        aliases = _dedupe_strings(raw_aliases) if isinstance(raw_aliases, list) else []

        raw_attrs = fm.get("attributes")
        attributes = dict(raw_attrs) if isinstance(raw_attrs, dict) else {}
        state_scene_uid = str(fm.get("state_scene_uid") or "").strip()

        # Encontra entidade existente por uid ou name (casefold)
        existing_idx: int | None = None
        if uid and uid in entity_index_by_uid:
            existing_idx = entity_index_by_uid[uid]
        elif name.casefold() in entity_index_by_name:
            existing_idx = entity_index_by_name[name.casefold()]

        if existing_idx is None:
            record: dict[str, Any] = {
                "name": name,
                "type": entity_type,
            }
            if uid:
                record["uid"] = uid
            if universe_uid:
                record["universe_uid"] = universe_uid
            if description:
                record["description"] = description
            if aliases:
                record["aliases"] = aliases
            if attributes:
                record["_pending_attributes"] = attributes
            if state_scene_uid:
                record["state_scene_uid"] = state_scene_uid

            idx = len(entities_list)
            entities_list.append(record)
            if uid:
                entity_index_by_uid[uid] = idx
            entity_index_by_name[name.casefold()] = idx
            canonical_name = name
        else:
            record = entities_list[existing_idx]
            old_name_folded = str(record["name"]).casefold()
            record["name"] = name
            record["type"] = entity_type
            if uid:
                record["uid"] = uid
                entity_index_by_uid[uid] = existing_idx
            if universe_uid:
                record["universe_uid"] = universe_uid
            if description:
                record["description"] = description
            merged_aliases = _dedupe_strings(list(record.get("aliases", [])) + aliases)
            if merged_aliases:
                record["aliases"] = merged_aliases
            merged_attrs = {**record.get("_pending_attributes", {}), **attributes}
            if merged_attrs:
                record["_pending_attributes"] = merged_attrs
            if state_scene_uid:
                record["state_scene_uid"] = state_scene_uid

            if old_name_folded != name.casefold():
                entity_index_by_name.pop(old_name_folded, None)
                for rel_item in relationships_list:
                    if str(rel_item.get("source", "")).casefold() == old_name_folded:
                        rel_item["source"] = name
                    if str(rel_item.get("target", "")).casefold() == old_name_folded:
                        rel_item["target"] = name
                for claim_item in claims_list:
                    if str(claim_item.get("subject", "")).casefold() == old_name_folded:
                        claim_item["subject"] = name
                    if str(claim_item.get("object_entity", "")).casefold() == old_name_folded:
                        claim_item["object_entity"] = name
            entity_index_by_name[name.casefold()] = existing_idx
            canonical_name = name

        raw_rels = fm.get("relationships")
        if isinstance(raw_rels, list):
            for rel in raw_rels:
                if not isinstance(rel, dict):
                    continue
                item = dict(rel)
                item.setdefault("source", canonical_name)
                if not item.get("source") or not item.get("target"):
                    continue
                rel_key = (
                    str(item["source"]).casefold(),
                    str(item["target"]).casefold(),
                    str(item.get("type", "related_to")).casefold(),
                    str(item.get("from_scene_uid") or ""),
                )
                if rel_key in seen_relationships:
                    continue
                seen_relationships.add(rel_key)
                relationships_list.append(item)

        raw_claims = fm.get("claims")
        if isinstance(raw_claims, list):
            for claim in raw_claims:
                if not isinstance(claim, dict):
                    continue
                item = dict(claim)
                item.setdefault("subject", canonical_name)
                claim_key = json.dumps(item, sort_keys=True, ensure_ascii=False, default=str)
                if claim_key in seen_claims:
                    continue
                seen_claims.add(claim_key)
                claims_list.append(item)

    # Finaliza atributos garantindo estrita aderência a knowledge_contract.py
    finalized_entities: list[dict[str, Any]] = []
    for record in entities_list:
        pending_attrs = record.pop("_pending_attributes", None)
        if pending_attrs and record.get("state_scene_uid"):
            record["attributes"] = pending_attrs
        finalized_entities.append(record)

    # Hash composto determinístico sobre todas as fontes lidas
    source_records.sort(key=lambda pair: pair[0])
    hasher = hashlib.sha256()
    relative_sources: list[str] = []
    for rel_src, raw_bytes in source_records:
        relative_sources.append(rel_src)
        hasher.update(rel_src.encode("utf-8"))
        hasher.update(b"\0")
        hasher.update(hashlib.sha256(raw_bytes).digest())
        hasher.update(b"\n")

    payload: dict[str, Any] = {
        "schema_version": KNOWLEDGE_SCHEMA_VERSION,
        "entities": finalized_entities,
        "predicates": list(predicates_by_code.values()),
        "relationships": relationships_list,
        "claims": claims_list,
    }
    return payload, hasher.hexdigest(), relative_sources


def build_assets_manifest(book_dir: str | Path) -> dict[str, Any]:
    """Escaneia ``assets/`` recursivamente e gera manifesto determinístico com SHA-256."""
    bdir = Path(book_dir).expanduser().resolve()
    assets_dir = bdir / "assets"

    entries: list[dict[str, Any]] = []
    total_bytes = 0
    manifest_hasher = hashlib.sha256()

    if assets_dir.is_dir():
        candidates: list[tuple[str, Path]] = []
        for candidate in assets_dir.rglob("*"):
            if not candidate.is_file():
                continue
            rel_in_assets = candidate.relative_to(assets_dir)
            if any(
                part.startswith(".") or part in _IGNORED_ASSET_FILES
                for part in rel_in_assets.parts
            ):
                continue
            rel_posix = candidate.relative_to(bdir).as_posix()
            candidates.append((rel_posix, candidate))

        candidates.sort(key=lambda item: item[0])

        for rel_posix, file_path in candidates:
            raw = file_path.read_bytes()
            digest = hashlib.sha256(raw).hexdigest()
            size = len(raw)
            total_bytes += size
            entries.append(
                {
                    "path": rel_posix,
                    "size_bytes": size,
                    "sha256": digest,
                }
            )
            manifest_hasher.update(rel_posix.encode("utf-8"))
            manifest_hasher.update(b"\0")
            manifest_hasher.update(digest.encode("ascii"))
            manifest_hasher.update(b"\n")

    return {
        "schema_version": 1,
        "book_slug": bdir.name,
        "total_files": len(entries),
        "total_bytes": total_bytes,
        "manifest_sha256": manifest_hasher.hexdigest(),
        "assets": entries,
    }


def write_assets_manifest(
    book_dir: str | Path,
    output_path: str | Path | None = None,
) -> Path:
    """Grava ``assets.manifest.yaml`` com inventário determinístico de ``assets/``."""
    bdir = Path(book_dir).expanduser().resolve()
    manifest = build_assets_manifest(bdir)
    target = Path(output_path).expanduser().resolve() if output_path else (bdir / "assets.manifest.yaml")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(
        yaml.safe_dump(manifest, allow_unicode=True, sort_keys=False, indent=2),
        encoding="utf-8",
    )
    return target
