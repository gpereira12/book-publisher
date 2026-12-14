"""Diagnóstico sem download do stack local FTS5/sqlite-vec/FastEmbed/MCP."""

from __future__ import annotations

import argparse
import importlib
import importlib.metadata
import json
import shutil
import sqlite3
from dataclasses import asdict, dataclass

REQUIRED_BINARIES: tuple[str, ...] = (
    "typst",
    "pandoc",
    "gs",
    "pdffonts",
    "pdfinfo",
    "epubcheck",
)

REQUIRED_PYTHON_PACKAGES: tuple[tuple[str, str], ...] = (
    ("pypdf", "pypdf"),
    ("PIL", "Pillow"),
    ("yaml", "PyYAML"),
    ("pytest", "pytest"),
)


@dataclass(frozen=True, slots=True)
class ComponentDiagnostic:
    component: str
    available: bool
    version: str | None
    detail: str


def diagnose_optional_stack() -> list[ComponentDiagnostic]:
    diagnostics: list[ComponentDiagnostic] = []
    connection = sqlite3.connect(":memory:")
    try:
        try:
            connection.execute("CREATE VIRTUAL TABLE probe_fts USING fts5(content)")
        except sqlite3.Error as exc:
            diagnostics.append(ComponentDiagnostic("fts5", False, sqlite3.sqlite_version, str(exc)))
        else:
            diagnostics.append(ComponentDiagnostic("fts5", True, sqlite3.sqlite_version, "virtual table criada"))
    finally:
        connection.close()

    for module_name, label in (("sqlite_vec", "sqlite-vec"), ("fastembed", "FastEmbed"), ("mcp", "MCP SDK")):
        try:
            module = importlib.import_module(module_name)
        except ImportError as exc:
            diagnostics.append(ComponentDiagnostic(label, False, None, str(exc)))
            continue
        version = getattr(module, "__version__", None)
        if version is None:
            try:
                version = importlib.metadata.version(module_name.replace("_", "-"))
            except importlib.metadata.PackageNotFoundError:
                version = None
        detail = "importado"
        if module_name == "sqlite_vec":
            probe = sqlite3.connect(":memory:")
            try:
                module.load(probe)
                probe.execute("CREATE VIRTUAL TABLE probe_vec USING vec0(embedding FLOAT[4])")
                detail = "extensão carregada e vec0 criado (vector_backend=sqlite-vec)"
            except Exception as exc:  # diagnóstico, não falha da aplicação
                try:
                    import numpy  # noqa: F401
                    diagnostics.append(
                        ComponentDiagnostic(
                            label,
                            True,
                            version,
                            f"vector_backend=numpy-fallback (sqlite-vec indisponível: {exc})",
                        )
                    )
                except ImportError:
                    diagnostics.append(ComponentDiagnostic(label, False, version, str(exc)))
                continue
            finally:
                probe.close()
        diagnostics.append(ComponentDiagnostic(label, True, version, detail))
    return diagnostics


def _resolve_module_version(module: object, dist_name: str) -> str | None:
    version = getattr(module, "__version__", None)
    if isinstance(version, str) and version:
        return version
    try:
        return importlib.metadata.version(dist_name)
    except importlib.metadata.PackageNotFoundError:
        return None


def diagnose_required_python_packages() -> list[ComponentDiagnostic]:
    """Verifica pacotes Python obrigatórios para o pipeline editorial."""
    diagnostics: list[ComponentDiagnostic] = []
    for module_name, dist_name in REQUIRED_PYTHON_PACKAGES:
        try:
            module = importlib.import_module(module_name)
        except ImportError as exc:
            diagnostics.append(ComponentDiagnostic(module_name, False, None, str(exc)))
            continue
        version = _resolve_module_version(module, dist_name)
        diagnostics.append(ComponentDiagnostic(module_name, True, version, "importado"))
    return diagnostics


def diagnose_required_binaries() -> list[ComponentDiagnostic]:
    """Verifica binários externos obrigatórios no PATH."""
    diagnostics: list[ComponentDiagnostic] = []
    for binary in REQUIRED_BINARIES:
        path = shutil.which(binary)
        diagnostics.append(
            ComponentDiagnostic(
                binary,
                bool(path),
                None,
                path or "não encontrado no PATH",
            )
        )
    return diagnostics


def main() -> None:
    parser = argparse.ArgumentParser(description="Diagnostica dependências locais sem download")
    parser.add_argument("--strict", action="store_true", help="Falha com exit 2 se faltar requisito obrigatório")
    args = parser.parse_args()
    optional = diagnose_optional_stack()
    required_py = diagnose_required_python_packages()
    required_bins = diagnose_required_binaries()
    payload = {
        "optional": [asdict(item) for item in optional],
        "required_python": [asdict(item) for item in required_py],
        "required_binaries": [asdict(item) for item in required_bins],
    }
    print(json.dumps(payload, indent=2))
    if args.strict and any(not item.available for item in (*required_py, *required_bins)):
        raise SystemExit(2)


if __name__ == "__main__":
    main()

