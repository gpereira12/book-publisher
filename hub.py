#!/usr/bin/env python3
"""
hub.py — CLI única do Hub Editorial (Boutique de Livros).
Orquestra: init | ingest | edit | illustrate | layout | cover | ship | publish | okf | queue | status | doctor
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from pathlib import Path
from typing import List

REPO_ROOT = Path(__file__).resolve().parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from shared.book_config import load_book_config, resolve_book_dir, resolve_book_outputs  # noqa: E402
from shared.db_engine import database_path  # noqa: E402
from shared.editorial_receipt import (  # noqa: E402
    GateResult,
    build_editorial_receipt,
    write_editorial_receipt,
)
from shared.okf import is_okf_book, validate_okf_bundle  # noqa: E402
from shared.stack_diagnostics import (  # noqa: E402
    diagnose_optional_stack,
    diagnose_required_binaries,
    diagnose_required_python_packages,
)


def _run_module_script(script_rel: str, forward_args: List[str]) -> int:
    cmd = [sys.executable, str(REPO_ROOT / script_rel), *forward_args]
    proc = subprocess.run(cmd, cwd=str(REPO_ROOT))
    return proc.returncode


def cmd_doctor(
    *,
    strict: bool = False,
    receipt_out: Path | None = None,
    book_slug: str | None = None,
    stage: str = "doctor",
) -> int:
    started = time.monotonic()
    print("🩺 [Hub Doctor] Diagnóstico de stack Python + binários de sistema:\n")
    stack = diagnose_optional_stack()
    for item in stack:
        mark = "✅" if item.available else "❌"
        print(f"  {mark} {item.component} ({item.version or 'n/a'}): {item.detail}")

    required_python = diagnose_required_python_packages()
    print("\n📦 Pacotes Python obrigatórios:")
    for item in required_python:
        mark = "✅" if item.available else "❌"
        print(f"  {mark} {item.component} ({item.version or 'n/a'}): {item.detail}")

    required_binaries = diagnose_required_binaries()
    print("\n🔧 Binários de sistema:")
    for item in required_binaries:
        mark = "✅" if item.available else ("❌" if strict else "⚠️")
        print(f"  {mark} {item.component}: {item.detail}")

    missing_python = [item.component for item in required_python if not item.available]
    missing_binaries = [item.component for item in required_binaries if not item.available]
    has_missing = bool(missing_python or missing_binaries)
    exit_code = 2 if (strict and has_missing) else 0
    duration_ms = int((time.monotonic() - started) * 1000)

    if receipt_out is not None:
        gates = [
            GateResult(
                name="required-python-packages",
                status="fail" if missing_python else "pass",
                detail="todos presentes" if not missing_python else f"ausentes: {', '.join(missing_python)}",
                duration_ms=duration_ms,
            ),
            GateResult(
                name="required-binaries",
                status="fail" if missing_binaries else "pass",
                detail="todos presentes" if not missing_binaries else f"ausentes: {', '.join(missing_binaries)}",
                duration_ms=duration_ms,
            ),
        ]
        receipt = build_editorial_receipt(
            target_dir=REPO_ROOT,
            strict=strict,
            status="fail" if exit_code != 0 else "pass",
            exit_code=exit_code,
            duration_ms=duration_ms,
            gates=gates,
            book_slug=book_slug,
            stage=stage,
        )
        write_editorial_receipt(receipt, receipt_out)
        print(f"\n📄 Receipt emitido em: {receipt_out}")

    if strict and has_missing:
        print(
            f"\n❌ [--strict] Requisitos ausentes — python: {missing_python or 'ok'}, binários: {missing_binaries or 'ok'}",
            file=sys.stderr,
        )
    return exit_code


def cmd_status(book_arg: str) -> int:
    book_dir = resolve_book_dir(REPO_ROOT, book_arg)
    if not book_dir.exists():
        print(f"❌ Livro não encontrado: {book_dir}", file=sys.stderr)
        return 1

    cfg = load_book_config(book_dir)
    outputs = resolve_book_outputs(REPO_ROOT, cfg.slug)
    db_file = database_path(book_dir)

    has_orig = (book_dir / "texto_original.md").exists()
    has_rev = (book_dir / "texto_revisado.md").exists()
    has_manuscrito = (book_dir / "manuscrito_revisado.md").exists() or (book_dir / "manuscrito.md").exists()
    has_assets_manifest = (book_dir / "assets.manifest.yaml").exists()
    has_comic = (book_dir / "comic_script.yaml").exists()
    has_plano = (book_dir / "plano_ilustracoes.yaml").exists()

    okf_valid: bool | None = None
    if is_okf_book(book_dir):
        okf_issues = validate_okf_bundle(book_dir)
        okf_valid = not any(issue.severity == "error" for issue in okf_issues)

    pdfs = sorted(outputs["pdf"].glob("*.pdf"))
    epubs = sorted(outputs["epub"].glob("*.epub"))
    capas = sorted(outputs["capas"].glob("*.pdf"))
    ships = sorted(outputs["ship"].glob("*.zip"))

    payload = {
        "slug": cfg.slug,
        "titulo": cfg.titulo,
        "autor": cfg.autor,
        "structure": cfg.structure,
        "universe_uid": cfg.universe_uid,
        "chapters_count": len(cfg.chapters),
        "okf_valid": okf_valid,
        "mode": cfg.layout.mode,
        "preset": cfg.layout.preset,
        "format": cfg.layout.format,
        "theme": cfg.layout.theme,
        "sources": {
            "texto_original": has_orig,
            "texto_revisado": has_rev,
            "manuscrito": has_manuscrito,
            "assets_manifest": has_assets_manifest,
            "comic_script": has_comic,
            "plano_ilustracoes": has_plano,
            "book_index_db": db_file.exists(),
        },
        "outputs": {
            "pdfs": [p.name for p in pdfs],
            "epubs": [e.name for e in epubs],
            "capas": [c.name for c in capas],
            "ship_zips": [s.name for s in ships],
        },
        "deprecation_warnings": cfg.deprecation_warnings,
    }
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    return 0


def main(argv: List[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="hub.py",
        description="Hub Editorial — CLI única do pipeline de livros (Escrita -> Ship)",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_doctor = sub.add_parser("doctor", help="Diagnostica dependências Python e binários gráficos/digitais")
    p_doctor.add_argument("--strict", action="store_true", help="Retorna exit 2 se faltar binário ou pacote obrigatório")
    p_doctor.add_argument("--receipt-out", type=Path, default=None, help="Caminho para gravar verification-receipt.json")
    p_doctor.add_argument("--book-slug", default=None, help="Slug do livro para metadados editoriais do receipt")
    p_doctor.add_argument("--stage", default="doctor", help="Estágio editorial para metadados do receipt")

    p_status = sub.add_parser("status", help="Exibe estado consolidado de um livro")
    p_status.add_argument("--book-dir", required=True)

    for name, script in (
        ("init", "1-draft/main.py"),
        ("ingest", "1-draft/ingest.py"),
        ("edit", "2-edit/main.py"),
        ("illustrate", "5-illustration/main.py"),
        ("layout", "3-layout/main.py"),
        ("cover", "4-cover/main.py"),
        ("ship", "5-ship/main.py"),
        ("publish", "6-publish/main.py"),
        ("okf", "1-draft/okf_cli.py"),
        ("queue", "shared/editorial_queue_cli.py"),
    ):
        sp = sub.add_parser(name, help=f"Executa {script}", add_help=False)
        sp.set_defaults(_script=script)

    args, rest = parser.parse_known_args(argv)

    if args.command == "doctor":
        return cmd_doctor(
            strict=args.strict,
            receipt_out=args.receipt_out,
            book_slug=args.book_slug,
            stage=args.stage,
        )
    if args.command == "status":
        return cmd_status(args.book_dir)
    return _run_module_script(args._script, rest)


if __name__ == "__main__":
    raise SystemExit(main())
