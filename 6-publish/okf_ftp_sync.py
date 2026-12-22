"""Planejador determinístico de sincronização OKF + Imagens + PDFs para o FTP do Concordia.

Executa exclusivamente em modo de planejamento (dry-run por padrão): calcula SHA-256,
classifica arquivos em ``okf/``, ``imagens/``, ``grafica/`` e ``_UNIVERSOS/``, e suporta
detecção incremental idempotente via arquivo de estado JSON anterior.
"""

from __future__ import annotations

import hashlib
import json
import sys
import unicodedata
from pathlib import Path
from typing import Any, Final

import yaml

PUBLISH_DIR = Path(__file__).resolve().parent
REPO_ROOT = PUBLISH_DIR.parent
for _path in (str(REPO_ROOT), str(PUBLISH_DIR)):
    if _path not in sys.path:
        sys.path.insert(0, _path)

from pod_ftp_backup import sanitize_ftp_folder_name  # noqa: E402
from shared.book_config import load_book_config, resolve_book_dir, resolve_book_outputs  # noqa: E402
from shared.okf import parse_okf_document, resolve_universe_dir  # noqa: E402

_SELO_FTP_MAP: Final[dict[str, str]] = {
    "cia de jesus": "CIA DE JESUS",
    "companhia de jesus": "CIA DE JESUS",
    "editora companhia de jesus": "CIA DE JESUS",
    "ilios": "ILIOS",
    "ilios editorial": "ILIOS",
    "coala": "COALA",
    "edicoes coala": "COALA",
    "eldoria": "ELDORIA",
    "cronicas de eldoria": "ELDORIA",
    "terceiros": "TERCEIROS",
}

_EXCLUDED_BOOK_TOP_DIRS: Final[frozenset[str]] = frozenset(
    {"revisions", "assets", "_build", "__pycache__", "node_modules"}
)
_EXCLUDED_DIR_NAMES: Final[frozenset[str]] = frozenset(
    {".git", ".obsidian", ".venv", "__pycache__", "_build", "node_modules"}
)
_IGNORED_FILE_NAMES: Final[frozenset[str]] = frozenset({".DS_Store", "Thumbs.db", ".gitkeep"})


def _normalize_key(raw: str) -> str:
    nfkd = unicodedata.normalize("NFKD", str(raw or ""))
    stripped = "".join(ch for ch in nfkd if not unicodedata.combining(ch))
    cleaned = stripped.replace("-", " ").replace("_", " ").lower()
    return " ".join(cleaned.split())


def normalize_selo_ftp_folder(selo: str) -> str:
    """Normaliza nome ou slug de selo para pasta canônica de topo no FTP do Concordia."""
    key = _normalize_key(selo)
    if key in _SELO_FTP_MAP:
        return _SELO_FTP_MAP[key]
    sanitized = sanitize_ftp_folder_name(str(selo or "")).upper()
    return sanitized or "ILIOS"


def _sha256_and_size(path: Path) -> tuple[str, int]:
    hasher = hashlib.sha256()
    total = 0
    with path.open("rb") as fh:
        while True:
            chunk = fh.read(65536)
            if not chunk:
                break
            hasher.update(chunk)
            total += len(chunk)
    return hasher.hexdigest(), total


def _is_hidden_or_ignored(rel_path: Path, *, extra_excluded_top: frozenset[str] = frozenset()) -> bool:
    if not rel_path.parts:
        return True
    if rel_path.parts[0] in extra_excluded_top:
        return True
    for part in rel_path.parts:
        if part.startswith(".") or part in _EXCLUDED_DIR_NAMES or part in _IGNORED_FILE_NAMES:
            return True
    if rel_path.name.startswith(".book_index.db"):
        return True
    return False


def _load_previous_state(previous_state_path: Path | None) -> dict[str, str]:
    """Lê mapa ``remote_path -> sha256`` a partir de estado/plano JSON anterior."""
    if previous_state_path is None:
        return {}
    state_file = Path(previous_state_path).expanduser()
    if not state_file.is_file():
        return {}
    try:
        data = json.loads(state_file.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}

    state: dict[str, str] = {}
    if isinstance(data, dict):
        files_node = data.get("files")
        if isinstance(files_node, list):
            for entry in files_node:
                if isinstance(entry, dict):
                    rp = str(entry.get("remote_path") or "").strip()
                    digest = str(entry.get("sha256") or "").strip().lower()
                    if rp and digest:
                        state[rp] = digest
            return state
        if isinstance(files_node, dict):
            for rp, meta in files_node.items():
                if isinstance(meta, dict) and meta.get("sha256"):
                    state[str(rp)] = str(meta["sha256"]).strip().lower()
                elif isinstance(meta, str) and meta.strip():
                    state[str(rp)] = meta.strip().lower()
            return state

        synced_node = data.get("synced")
        if isinstance(synced_node, dict):
            for rp, digest in synced_node.items():
                if isinstance(digest, str) and digest.strip():
                    state[str(rp)] = digest.strip().lower()
            return state

        for rp, digest in data.items():
            if isinstance(rp, str) and rp.startswith("/") and isinstance(digest, str) and digest.strip():
                state[rp] = digest.strip().lower()
    return state


def _resolve_effective_selo(cfg: Any, selo_override: str | None) -> str:
    if selo_override and selo_override.strip():
        return selo_override.strip()
    raw = cfg.raw if isinstance(cfg.raw, dict) else {}
    cover_raw = raw.get("cover") if isinstance(raw.get("cover"), dict) else {}
    explicit = cover_raw.get("selo") or raw.get("selo") or raw.get("selo-editorial")
    if isinstance(explicit, str) and explicit.strip():
        return explicit.strip()
    if cfg.editora and _normalize_key(cfg.editora) in _SELO_FTP_MAP:
        return cfg.editora
    return cfg.cover.selo or cfg.editora or "ilios"


def _collect_book_okf_files(book_dir: Path) -> list[tuple[str, Path]]:
    items: list[tuple[str, Path]] = []
    for candidate in sorted(book_dir.rglob("*")):
        if not candidate.is_file():
            continue
        rel = candidate.relative_to(book_dir)
        if _is_hidden_or_ignored(rel, extra_excluded_top=_EXCLUDED_BOOK_TOP_DIRS):
            continue
        if candidate.suffix.lower() == ".md" or rel.as_posix() == "assets.manifest.yaml":
            items.append((rel.as_posix(), candidate.resolve()))
    items.sort(key=lambda pair: pair[0])
    return items


def _strip_assets_prefix(raw_rel: str) -> str:
    norm = Path(raw_rel.strip().replace("\\", "/")).as_posix().lstrip("./")
    if norm.startswith("assets/"):
        norm = norm[len("assets/") :]
    return norm.lstrip("/")


def _collect_book_images(book_dir: Path) -> tuple[list[tuple[str, Path]], list[str]]:
    by_rel: dict[str, Path] = {}
    missing: list[str] = []

    assets_dir = book_dir / "assets"
    if assets_dir.is_dir():
        for candidate in sorted(assets_dir.rglob("*")):
            if not candidate.is_file():
                continue
            rel = candidate.relative_to(assets_dir)
            if _is_hidden_or_ignored(rel):
                continue
            by_rel[rel.as_posix()] = candidate.resolve()

    manifest_path = book_dir / "assets.manifest.yaml"
    if manifest_path.is_file():
        try:
            manifest_data = yaml.safe_load(manifest_path.read_text(encoding="utf-8"))
        except (OSError, yaml.YAMLError):
            manifest_data = None
        if isinstance(manifest_data, dict):
            source_root: Path | None = None
            raw_root = manifest_data.get("source_assets_root")
            if isinstance(raw_root, str) and raw_root.strip():
                candidate_root = Path(raw_root.strip()).expanduser()
                if not candidate_root.is_absolute():
                    candidate_root = book_dir / candidate_root
                source_root = candidate_root.resolve()

            for entry in manifest_data.get("assets") or []:
                if not isinstance(entry, dict):
                    continue
                raw_entry_path = str(entry.get("path") or "").strip()
                if not raw_entry_path:
                    continue
                rel_in_assets = _strip_assets_prefix(raw_entry_path)
                if not rel_in_assets or rel_in_assets in by_rel:
                    continue

                candidates = [
                    book_dir / raw_entry_path,
                    book_dir / "assets" / rel_in_assets,
                ]
                if source_root is not None:
                    candidates.append(source_root / rel_in_assets)
                    candidates.append(source_root / raw_entry_path)

                found = next((p.resolve() for p in candidates if p.is_file()), None)
                if found is not None:
                    by_rel[rel_in_assets] = found
                else:
                    missing.append(raw_entry_path)

    return sorted(by_rel.items(), key=lambda pair: pair[0]), sorted(set(missing))


def _collect_book_pdfs(repo_root: Path, slug: str) -> list[tuple[str, Path]]:
    outputs = resolve_book_outputs(repo_root, slug)
    by_name: dict[str, Path] = {}
    for bucket in ("pdf", "capas"):
        folder = outputs[bucket]
        if not folder.is_dir():
            continue
        for pdf_file in sorted(folder.glob("*.pdf")):
            if not pdf_file.is_file() or pdf_file.name.startswith("."):
                continue
            by_name.setdefault(pdf_file.name, pdf_file.resolve())
    return sorted(by_name.items(), key=lambda pair: pair[0])


def _collect_universe_okf_files(universe_dir: Path) -> list[tuple[str, Path]]:
    items: list[tuple[str, Path]] = []
    for top_name in ("index.md", "cronologia.md"):
        top_file = universe_dir / top_name
        if top_file.is_file():
            items.append((top_name, top_file.resolve()))

    universo_sub = universe_dir / "universo"
    if universo_sub.is_dir():
        for md_file in sorted(universo_sub.rglob("*.md")):
            if not md_file.is_file():
                continue
            rel = md_file.relative_to(universe_dir)
            if _is_hidden_or_ignored(rel, extra_excluded_top=frozenset({"livros"})):
                continue
            items.append((rel.as_posix(), md_file.resolve()))

    items.sort(key=lambda pair: pair[0])
    return items


def _resolve_universe_slug(universe_dir: Path) -> str:
    index_path = universe_dir / "index.md"
    if index_path.is_file():
        try:
            fm = parse_okf_document(index_path).frontmatter
            slug = str(fm.get("slug") or "").strip()
            if slug:
                return sanitize_ftp_folder_name(slug) or universe_dir.name
        except (OSError, ValueError):
            pass
    return sanitize_ftp_folder_name(universe_dir.name) or universe_dir.name


def plan_okf_ftp_sync(
    book_dir: str | Path,
    *,
    repo_root: Path | None = None,
    selo_override: str | None = None,
    include_universe: bool = True,
    include_pdfs: bool = True,
    previous_state_path: Path | None = None,
) -> dict[str, Any]:
    """Gera plano determinístico de sync FTP (OKF + imagens + PDFs + universo)."""
    effective_repo_root = Path(repo_root).expanduser().resolve() if repo_root is not None else REPO_ROOT
    bdir = resolve_book_dir(effective_repo_root, str(book_dir))
    if not bdir.is_dir():
        raise FileNotFoundError(f"Diretório do livro não encontrado: {bdir}")

    cfg = load_book_config(bdir)
    selo_folder = normalize_selo_ftp_folder(_resolve_effective_selo(cfg, selo_override))
    folder_title = sanitize_ftp_folder_name(cfg.titulo) or sanitize_ftp_folder_name(cfg.slug) or cfg.slug
    remote_root = f"/{selo_folder}/{folder_title}"

    prev_state = _load_previous_state(previous_state_path)
    entries: list[dict[str, Any]] = []

    def _add_entry(local_path: Path, remote_path: str, category: str) -> None:
        digest, size_bytes = _sha256_and_size(local_path)
        action = "skip_unchanged" if prev_state.get(remote_path) == digest else "upload"
        entries.append(
            {
                "local_path": str(local_path),
                "remote_path": remote_path,
                "category": category,
                "size_bytes": size_bytes,
                "sha256": digest,
                "action": action,
            }
        )

    okf_files = _collect_book_okf_files(bdir)
    for rel_posix, path in okf_files:
        _add_entry(path, f"{remote_root}/okf/{rel_posix}", "okf")

    image_files, missing_assets = _collect_book_images(bdir)
    for rel_posix, path in image_files:
        _add_entry(path, f"{remote_root}/imagens/{rel_posix}", "image")

    pdf_files: list[tuple[str, Path]] = []
    if include_pdfs:
        pdf_files = _collect_book_pdfs(effective_repo_root, cfg.slug)
        for filename, path in pdf_files:
            _add_entry(path, f"{remote_root}/grafica/{filename}", "pdf")

    universe_dir: Path | None = resolve_universe_dir(bdir) if include_universe else None
    universe_slug: str | None = None
    universe_files: list[tuple[str, Path]] = []
    if universe_dir is not None:
        universe_slug = _resolve_universe_slug(universe_dir)
        universe_files = _collect_universe_okf_files(universe_dir)
        for rel_posix, path in universe_files:
            _add_entry(path, f"/{selo_folder}/_UNIVERSOS/{universe_slug}/{rel_posix}", "universe")

    total_upload = sum(1 for item in entries if item["action"] == "upload")
    total_skip = sum(1 for item in entries if item["action"] == "skip_unchanged")
    total_bytes = sum(int(item["size_bytes"]) for item in entries)
    upload_bytes = sum(int(item["size_bytes"]) for item in entries if item["action"] == "upload")

    return {
        "schema_version": 1,
        "dry_run": True,
        "book_slug": cfg.slug,
        "book_title": cfg.titulo,
        "book_dir": str(bdir),
        "selo": selo_folder,
        "folder_title": folder_title,
        "remote_root": remote_root,
        "universe_slug": universe_slug,
        "universe_dir": str(universe_dir) if universe_dir is not None else None,
        "total_files": len(entries),
        "total_okf_files": len(okf_files),
        "total_images": len(image_files),
        "total_pdfs": len(pdf_files),
        "total_universe_files": len(universe_files),
        "total_upload": total_upload,
        "total_skip_unchanged": total_skip,
        "total_bytes": total_bytes,
        "upload_bytes": upload_bytes,
        "files": entries,
        "missing_assets": missing_assets,
    }


def write_okf_ftp_plan(plan: dict[str, Any], output_path: Path) -> Path:
    """Grava o plano de sincronização FTP em JSON UTF-8 determinístico."""
    target = Path(output_path).expanduser()
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(plan, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return target
