#!/usr/bin/env python3
"""
1-draft/okf_cli.py
------------------
CLI operacional do padrão OKF-Editorial v1 (roteado por ``hub.py okf``).
Subcomandos:
- validate         : valida bundle OKF (livro ou universo); exit 2 se houver erros
- init-universe    : inicializa diretório de universo/saga OKF
- migrate          : migra livro legado para OKF de forma não-destrutiva
- assets-manifest  : gera/atualiza assets.manifest.yaml com SHA-256
- sync             : sincroniza .book_index.db (manuscrito + conhecimento OKF)
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import sys
from dataclasses import asdict
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
DRAFT_DIR = Path(__file__).resolve().parent
for p in (str(REPO_ROOT), str(DRAFT_DIR)):
    if p not in sys.path:
        sys.path.insert(0, p)

import shared.knowledge_sync as knowledge_sync_mod  # noqa: E402
from shared.book_config import resolve_book_dir  # noqa: E402
from shared.okf import (  # noqa: E402
    build_assets_manifest,
    validate_okf_bundle,
    write_assets_manifest,
)
from shared.sync_engine import sync_book  # noqa: E402


def _load_draft_sibling(module_name: str, filename: str):
    spec = importlib.util.spec_from_file_location(module_name, DRAFT_DIR / filename)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def cmd_validate(book_arg: str, *, as_json: bool = False) -> int:
    target_dir = resolve_book_dir(REPO_ROOT, book_arg)
    issues = validate_okf_bundle(target_dir)
    errors = [asdict(i) for i in issues if i.severity == "error"]
    warnings = [asdict(i) for i in issues if i.severity == "warning"]
    payload: dict[str, Any] = {
        "target_dir": str(target_dir),
        "valid": len(errors) == 0,
        "error_count": len(errors),
        "warning_count": len(warnings),
        "errors": errors,
        "warnings": warnings,
    }
    if as_json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        mark = "✅" if payload["valid"] else "❌"
        print(
            f"{mark} [OKF Validate] {target_dir} — "
            f"{payload['error_count']} erro(s), {payload['warning_count']} aviso(s)"
        )
        for item in errors:
            print(f"  ❌ [{item['path']}] {item['message']}", file=sys.stderr)
        for item in warnings:
            print(f"  ⚠️ [{item['path']}] {item['message']}")
    return 0 if payload["valid"] else 2


def cmd_init_universe(
    universe_dir: str,
    *,
    title: str,
    universe_uid: str | None = None,
    as_json: bool = False,
) -> int:
    draft_main = _load_draft_sibling("_okf_cli_draft_main", "main.py")
    target = Path(universe_dir).expanduser().resolve()
    created = draft_main.initialize_universe_project(
        target,
        title=title,
        universe_uid=universe_uid,
    )
    payload = {
        "universe_dir": str(created),
        "title": title,
        "index_path": str(created / "index.md"),
    }
    if as_json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        print(f"🌌 [OKF Universe] Universo '{title}' inicializado em: {created}")
    return 0


def cmd_migrate(
    book_arg: str,
    *,
    out_dir: str | None = None,
    split_chapters: bool = False,
    copy_assets: bool = False,
    dry_run: bool = False,
    as_json: bool = False,
) -> int:
    migrator = _load_draft_sibling("_okf_cli_migrator", "migrate_to_okf.py")
    book_dir = resolve_book_dir(REPO_ROOT, book_arg)
    target_out = Path(out_dir).expanduser().resolve() if out_dir else None
    result = migrator.migrate_book_to_okf(
        book_dir,
        out_dir=target_out,
        dry_run=dry_run,
        split_chapters=split_chapters,
        copy_assets=copy_assets,
    )
    if as_json:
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


def cmd_assets_manifest(
    book_arg: str,
    *,
    output: str | None = None,
    as_json: bool = False,
) -> int:
    book_dir = resolve_book_dir(REPO_ROOT, book_arg)
    if not book_dir.is_dir():
        print(f"❌ Diretório não encontrado: {book_dir}", file=sys.stderr)
        return 1
    written = write_assets_manifest(book_dir, output_path=output)
    manifest = build_assets_manifest(book_dir)
    payload = {
        "manifest_path": str(written),
        "total_files": manifest["total_files"],
        "total_bytes": manifest["total_bytes"],
        "manifest_sha256": manifest["manifest_sha256"],
    }
    if as_json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        print(
            f"🗂️ [OKF Assets] Manifesto salvo em: {written} "
            f"({manifest['total_files']} arquivo(s), {manifest['total_bytes']} bytes)"
        )
    return 0


def cmd_sync(
    book_arg: str,
    *,
    include_universe: bool = True,
    as_json: bool = False,
) -> int:
    book_dir = resolve_book_dir(REPO_ROOT, book_arg)
    if not book_dir.is_dir():
        print(f"❌ Diretório não encontrado: {book_dir}", file=sys.stderr)
        return 1

    manuscript_report = None
    try:
        manuscript_report = sync_book(book_dir)
    except FileNotFoundError:
        for fallback in ("manuscrito_revisado.md", "manuscrito.md"):
            cand = book_dir / fallback
            if cand.is_file():
                manuscript_report = sync_book(book_dir, manuscript=cand)
                break
        if manuscript_report is None:
            raise

    knowledge_report = None
    sync_okf_fn = getattr(knowledge_sync_mod, "sync_okf_knowledge", None)
    if callable(sync_okf_fn):
        knowledge_report = sync_okf_fn(book_dir, include_universe=include_universe)

    payload: dict[str, Any] = {
        "book_dir": str(book_dir),
        "manuscript": asdict(manuscript_report) if manuscript_report is not None else None,
        "knowledge": asdict(knowledge_report) if knowledge_report is not None else None,
    }
    if as_json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        print(
            f"🔄 [OKF Sync] {book_dir.name}: "
            f"capítulos={manuscript_report.chapters}, "
            f"skipped={manuscript_report.skipped}"
        )
        if knowledge_report is not None:
            print(
                f"   conhecimento: entidades={knowledge_report.entities}, "
                f"menções={knowledge_report.mentions}, claims={knowledge_report.claims}"
            )
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="hub.py okf",
        description="Ferramentas OKF-Editorial v1 (validate, init-universe, migrate, assets-manifest, sync)",
    )
    sub = parser.add_subparsers(dest="subcommand", required=True)

    p_val = sub.add_parser("validate", help="Valida um bundle OKF (livro ou universo)")
    p_val.add_argument("--book-dir", required=True, help="Slug em inputs/ ou caminho do bundle OKF")
    p_val.add_argument("--json", action="store_true", dest="as_json")

    p_univ = sub.add_parser("init-universe", help="Inicializa estrutura de universo/saga OKF")
    p_univ.add_argument("--universe-dir", required=True, help="Caminho do diretório do universo")
    p_univ.add_argument("--title", required=True, help="Título do universo/saga")
    p_univ.add_argument("--universe-uid", default=None, help="UID explícito do universo")
    p_univ.add_argument("--json", action="store_true", dest="as_json")

    p_mig = sub.add_parser("migrate", help="Migra livro legado para OKF sem modificar originais")
    p_mig.add_argument("--book-dir", required=True, help="Slug em inputs/ ou caminho do livro")
    p_mig.add_argument("--out-dir", default=None, help="Diretório de saída do bundle OKF")
    p_mig.add_argument("--split-chapters", action="store_true")
    p_mig.add_argument("--copy-assets", action="store_true")
    p_mig.add_argument("--dry-run", action="store_true")
    p_mig.add_argument("--json", action="store_true", dest="as_json")

    p_assets = sub.add_parser("assets-manifest", help="Gera assets.manifest.yaml com SHA-256")
    p_assets.add_argument("--book-dir", required=True, help="Slug em inputs/ ou caminho do livro")
    p_assets.add_argument("--output", default=None, help="Caminho opcional de saída do manifesto")
    p_assets.add_argument("--json", action="store_true", dest="as_json")

    p_sync = sub.add_parser("sync", help="Sincroniza manuscrito e conhecimento OKF no SQLite")
    p_sync.add_argument("--book-dir", required=True, help="Slug em inputs/ ou caminho do livro")
    p_sync.add_argument("--no-universe", action="store_true", help="Não mesclar entidades do universo pai")
    p_sync.add_argument("--json", action="store_true", dest="as_json")

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.subcommand == "validate":
        return cmd_validate(args.book_dir, as_json=args.as_json)
    if args.subcommand == "init-universe":
        return cmd_init_universe(
            args.universe_dir,
            title=args.title,
            universe_uid=args.universe_uid,
            as_json=args.as_json,
        )
    if args.subcommand == "migrate":
        return cmd_migrate(
            args.book_dir,
            out_dir=args.out_dir,
            split_chapters=args.split_chapters,
            copy_assets=args.copy_assets,
            dry_run=args.dry_run,
            as_json=args.as_json,
        )
    if args.subcommand == "assets-manifest":
        return cmd_assets_manifest(args.book_dir, output=args.output, as_json=args.as_json)
    if args.subcommand == "sync":
        return cmd_sync(args.book_dir, include_universe=not args.no_universe, as_json=args.as_json)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
