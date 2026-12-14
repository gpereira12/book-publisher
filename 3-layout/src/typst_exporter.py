#!/usr/bin/env python3
"""
src/typst_exporter.py
---------------------
Compilador e exportador Typst para a Boutique de Livros.
Converte Markdown para sintaxe Typst com baixa complexidade ciclomática e Clean Code/SOLID.
"""

import os
import sys
import argparse
import subprocess
import shutil
from pathlib import Path
from typing import Dict, Tuple, Any, List, Optional
import yaml
import re

_REPO_ROOT = Path(__file__).resolve().parents[2]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from shared.logo_resolver import resolve_publisher_logo  # noqa: E402


def parse_markdown_with_frontmatter(file_path: Path) -> Tuple[Dict[str, Any], str]:
    """Lê um arquivo Markdown e separa o YAML frontmatter do corpo de texto."""
    if not file_path.exists():
        raise FileNotFoundError(f"Arquivo não encontrado: {file_path}")

    content = file_path.read_text(encoding="utf-8")
    if not content.startswith("---"):
        return {}, content

    parts = content.split("---", 2)
    if len(parts) < 3:
        return {}, content

    raw_yaml, markdown_body = parts[1], parts[2].strip()
    try:
        metadata = yaml.safe_load(raw_yaml) or {}
    except yaml.YAMLError as exc:
        print(f"[Aviso] Falha ao processar YAML frontmatter: {exc}", file=sys.stderr)
        metadata = {}

    return metadata, markdown_body


def _clean_raw_html_and_urls(text: str) -> str:
    """Remove tags HTML brutas e converte links/handles para evitar conflitos no Typst."""
    cleaned = re.sub(r'</?(?:div|p|span|section|header|footer|article|strong|em|a|img|br|hr)[^>]*>', '', text, flags=re.IGNORECASE)
    cleaned = re.sub(r'<(https?://[^>]+)>', r'\1', cleaned)
    cleaned = re.sub(r'@([a-zA-Z0-9_\.]+)', r'\\@\1', cleaned)
    return cleaned


def _convert_markdown_fallback(markdown_text: str) -> str:
    """Conversão fallback linha a linha caso o pandoc não esteja disponível."""
    lines = markdown_text.splitlines()
    typst_lines = []
    for line in lines:
        sanitized = _clean_raw_html_and_urls(line)
        stripped = sanitized.strip()
        if stripped.startswith("# "):
            typst_lines.append(f"= {stripped[2:]}\n")
        elif stripped.startswith("## "):
            typst_lines.append(f"== {stripped[3:]}\n")
        elif stripped.startswith("### "):
            typst_lines.append(f"=== {stripped[4:]}\n")
        elif stripped.startswith("> "):
            typst_lines.append(f"#quote[{stripped[2:]}]\n")
        elif stripped.startswith("* "):
            typst_lines.append(line.replace("* ", "- ", 1))
        else:
            typst_lines.append(sanitized)
    return "\n".join(typst_lines)


def convert_markdown_to_typst(markdown_text: str) -> str:
    """Converte texto Markdown em sintaxe Typst via Pandoc (AST nativo) ou fallback."""
    pandoc_path = shutil.which("pandoc")
    if pandoc_path:
        try:
            result = subprocess.run(
                [pandoc_path, "-f", "markdown", "-t", "typst"],
                input=markdown_text,
                text=True,
                capture_output=True,
                check=True
            )
            return result.stdout
        except subprocess.SubprocessError as e:
            print(f"[Aviso] Falha na conversão Pandoc, usando conversor interno: {e}", file=sys.stderr)

    return _convert_markdown_fallback(markdown_text)


def _escape_typst_string(value: Any) -> str:
    """Escapa aspas e barras invertidas para interpolação segura em string Typst."""
    return str(value).replace("\\", "\\\\").replace('"', '\\"')


def build_typst_document(
    metadata: Dict[str, Any],
    typst_body: str,
    build_dir: Path,
    preset: str = "padrao",
    *,
    print_mode: bool = False,
    bleed_mm: float = 3.0,
) -> str:
    """Gera a estrutura do documento Typst injetando o template e metadados."""
    title = _escape_typst_string(metadata.get("title", metadata.get("titulo", "Título do Livro")))
    raw_subtitle = metadata.get("subtitle", metadata.get("subtitulo", None))
    author = _escape_typst_string(metadata.get("author", metadata.get("autor", "Nome do Autor")))
    isbn = _escape_typst_string(metadata.get("isbn", "978-0-00000-000-0"))
    publisher = _escape_typst_string(metadata.get("publisher", metadata.get("editora", "Ílios Editorial")))
    city = _escape_typst_string(metadata.get("city", metadata.get("cidade", "São Paulo")))
    year = _escape_typst_string(metadata.get("year", metadata.get("ano", "2026")))
    fmt = _escape_typst_string(metadata.get("format", metadata.get("formato", "16x23")))
    acabamento = _escape_typst_string(metadata.get("acabamento", "brochura"))
    theme = str(metadata.get("theme", metadata.get("tema", "Branco"))).title()
    paper_hex = "ffffff" if preset == "ilios_bolso" else ("fdf5e6" if theme == "Creme" else "ffffff")
    has_cover = False if print_mode else metadata.get("has_cover", False)
    raw_cover_tag = metadata.get("cover_tag", None)
    has_toc = metadata.get("has_toc", True)
    has_ficha = metadata.get("has_ficha", metadata.get("ficha_catalografica", True))
    genre = _escape_typst_string(metadata.get("genre", metadata.get("genero", "Literatura")))
    cdd = _escape_typst_string(metadata.get("cdd", "808.83"))
    selo_raw = (
        metadata.get("selo")
        or (metadata.get("cover", {}) if isinstance(metadata.get("cover"), dict) else {}).get("selo")
        or "ilios"
    )
    selo = str(selo_raw).strip().lower()

    templates_src = Path(__file__).resolve().parent / "templates_typst"
    if not (templates_src / f"{preset}.typ").exists():
        preset = "padrao"

    # Copia templates para dentro de build_dir/_templates para funcionar com qualquer --root (repo ou /tmp)
    templates_local = build_dir / "_templates"
    templates_local.mkdir(parents=True, exist_ok=True)
    for tpl in templates_src.glob("*.typ"):
        (templates_local / tpl.name).write_text(tpl.read_text(encoding="utf-8"), encoding="utf-8")

    logo_path_code = "none"
    logo_file = resolve_publisher_logo(selo, bg_hex="#FFFFFF")
    if logo_file and logo_file.exists():
        shutil.copy2(logo_file, templates_local / "publisher_logo.svg")
        logo_path_code = '"publisher_logo.svg"'

    rel_template_posix = f"_templates/{preset}.typ"
    theme_fn = f"{preset}-theme"

    subtitle_code = f'"{_escape_typst_string(raw_subtitle)}"' if raw_subtitle else "none"
    cover_tag_code = f'"{_escape_typst_string(raw_cover_tag)}"' if raw_cover_tag else "none"
    has_cover_code = "true" if has_cover else "false"
    has_toc_code = "true" if has_toc else "false"
    has_ficha_code = "true" if has_ficha else "false"
    print_mode_code = "true" if print_mode else "false"
    extra_logo_arg = f"\n  logo-path: {logo_path_code}," if preset == "ilios_bolso" else ""

    return f"""#import "{rel_template_posix}": {theme_fn}

#show: doc => {theme_fn}(
  title: "{title}",
  subtitle: {subtitle_code},
  author: "{author}",
  isbn: "{isbn}",
  publisher: "{publisher}",
  city: "{city}",
  year: "{year}",
  format: "{fmt}",
  acabamento: "{acabamento}",
  bleed: {float(bleed_mm):.2f}mm,
  print-mode: {print_mode_code},
  paper-color: rgb("{paper_hex}"),
  has-cover: {has_cover_code},
  cover-tag: {cover_tag_code},
  has-toc: {has_toc_code},
  has-ficha: {has_ficha_code},
  genre: "{genre}",
  cdd: "{cdd}",{extra_logo_arg}
  doc
)

{typst_body}
"""


# Alias para retrocompatibilidade
generate_typst_document = build_typst_document


def compile_typst(
    typst_file: Path,
    output_pdf: Path,
    root_dir: Optional[Path] = None,
    *,
    strict: bool = False,
) -> bool:
    """Executa o compilador `typst` via subprocess para gerar o PDF final."""
    project_root = (root_dir or typst_file.parent).resolve()
    output_pdf.parent.mkdir(parents=True, exist_ok=True)
    cmd = ["typst", "compile", "--root", str(project_root), str(typst_file), str(output_pdf)]
    try:
        proc = subprocess.run(cmd, check=True, capture_output=True, text=True)
        if proc.stderr:
            print(proc.stderr, file=sys.stderr, end="" if proc.stderr.endswith("\n") else "\n")
            if strict and re.search(r"(?i)\bwarning:", proc.stderr):
                print("[Erro][--strict] Warning(s) emitido(s) pelo Typst no stderr.", file=sys.stderr)
                raise SystemExit(2)
        print(f"[Sucesso] PDF gerado com Typst: {output_pdf}")
        return True
    except FileNotFoundError:
        print("[Erro] O executável `typst` não foi encontrado no PATH do sistema.", file=sys.stderr)
        print("Instale o Typst com `brew install typst` ou via https://github.com/typst/typst", file=sys.stderr)
        return False
    except subprocess.CalledProcessError as err:
        print(f"[Erro] Falha ao compilar com Typst:\n{err.stderr}", file=sys.stderr)
        return False


def _stage_assets_and_placeholders(typst_body: str, book_dir: Path, build_dir: Path) -> str:
    """Disponibiliza assets/ em build_dir e converte imagens pendentes em placeholders."""
    src_assets = book_dir / "assets"
    dst_assets = build_dir / "assets"
    if src_assets.exists() and not dst_assets.exists():
        try:
            dst_assets.symlink_to(src_assets.resolve(), target_is_directory=True)
        except OSError:
            shutil.copytree(src_assets, dst_assets, dirs_exist_ok=True)

    def _replace_missing(match: re.Match[str]) -> str:
        rel_img = match.group(1)
        if (book_dir / rel_img).exists() or (build_dir / rel_img).exists():
            return match.group(0)
        safe_name = _escape_typst_string(Path(rel_img).name)
        return f'rect(stroke: 0.5pt + luma(160), inset: 10pt)[_Ilustração pendente: {safe_name}_]'

    return re.sub(r'image\("([^"]+)"[^)]*\)', _replace_missing, typst_body)


def export_typst_from_file(
    input_path: Path,
    output_pdf: Path,
    preset: str = "padrao",
    override_metadata: Optional[Dict[str, Any]] = None,
    *,
    build_dir: Optional[Path] = None,
    print_mode: bool = False,
    bleed_mm: float = 3.0,
    cmyk: bool = False,
    icc_profile: Optional[str] = None,
    strict: bool = False,
) -> bool:
    """Pipeline completo de exportação Typst a partir de um arquivo Markdown."""
    metadata, md_body = parse_markdown_with_frontmatter(input_path)
    if override_metadata:
        metadata.update(override_metadata)

    target_build_dir = (build_dir or output_pdf.parent / "_build").resolve()
    target_build_dir.mkdir(parents=True, exist_ok=True)
    typst_body = convert_markdown_to_typst(md_body)
    typst_body = _stage_assets_and_placeholders(typst_body, input_path.parent, target_build_dir)
    typst_code = build_typst_document(
        metadata,
        typst_body,
        target_build_dir,
        preset=preset,
        print_mode=print_mode,
        bleed_mm=bleed_mm,
    )

    temp_typst_file = target_build_dir / f"{input_path.stem}_{preset}.typ"
    temp_typst_file.write_text(typst_code, encoding="utf-8")
    print(f"--> Código Typst intermediário gerado: {temp_typst_file}")

    ok = compile_typst(temp_typst_file, output_pdf, strict=strict)
    if ok and print_mode:
        repo_root = Path(__file__).resolve().parents[2]
        if str(repo_root) not in sys.path:
            sys.path.insert(0, str(repo_root))
        from shared.book_config import get_format_dimensions
        from shared.pdf_prepress import apply_pdf_boxes, convert_to_cmyk_pdfx

        fmt = str(metadata.get("format", metadata.get("formato", "a5")))
        trim_w, trim_h = get_format_dimensions(fmt)
        apply_pdf_boxes(output_pdf, trim_w, trim_h, bleed_mm, output_pdf)
        if cmyk:
            convert_to_cmyk_pdfx(
                output_pdf,
                output_pdf,
                icc_profile=icc_profile,
                pdfx=True,
                trim_w_mm=trim_w,
                trim_h_mm=trim_h,
                bleed_mm=bleed_mm,
            )
    return ok


def build_parser() -> argparse.ArgumentParser:
    """Cria e configura o leitor de argumentos CLI."""
    parser = argparse.ArgumentParser(description="Boutique de Livros - Typst Exporter")
    parser.add_argument("--input", "-i", required=True, help="Caminho do arquivo Markdown de entrada")
    parser.add_argument("--output", "-o", help="Caminho de saída para o PDF gerado")
    parser.add_argument("--preset", default="padrao", choices=["padrao", "romance", "apostila"], help="Preset de estilo Typst")
    parser.add_argument("--format", help="Formato de página (ex: 16x23, A5)")
    parser.add_argument("--cover-tag", help="Rótulo especial na capa")
    parser.add_argument("--toc", action="store_true", help="Gera sumário outline")
    parser.add_argument("--ficha", action="store_true", help="Gera ficha catalográfica (CIP)")
    parser.add_argument("--no-ficha", action="store_true", help="Oculta ficha catalográfica (CIP)")
    parser.add_argument("--strict", action="store_true", help="Falha com exit code 2 em qualquer warning: do Typst")
    return parser


def main() -> None:
    parser = build_parser()
    args = parser.parse_args()

    input_path = Path(args.input).resolve()
    output_pdf = Path(args.output).resolve() if args.output else input_path.with_suffix(".pdf")

    override_metadata = {}
    if args.format:
        override_metadata["format"] = args.format
    if args.cover_tag:
        override_metadata["cover_tag"] = args.cover_tag
    if args.toc:
        override_metadata["has_toc"] = True
    if args.ficha:
        override_metadata["has_ficha"] = True
    elif args.no_ficha:
        override_metadata["has_ficha"] = False

    print(f"--> Processando {input_path} via Typst Exporter...")
    success = export_typst_from_file(
        input_path,
        output_pdf,
        preset=args.preset,
        override_metadata=override_metadata,
        strict=args.strict,
    )
    if not success:
        sys.exit(1)


if __name__ == "__main__":
    main()
