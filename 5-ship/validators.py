"""Validadores técnicos de pré-impressão (PDF) e publicação digital (EPUB3) do 5-ship."""

from __future__ import annotations

import io
import math
import re
import shutil
import subprocess
import xml.etree.ElementTree as ET
import zipfile
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from PIL import Image
from pypdf import PdfReader
from pypdf.generic import ContentStream


@dataclass(slots=True)
class ValidationIssue:
    severity: str  # "error" | "warning"
    code: str
    message: str
    target: str


@dataclass(slots=True)
class PdfReport:
    path: str
    pages: int
    media_box_pt: List[float]
    trim_box_pt: Optional[List[float]]
    bleed_box_pt: Optional[List[float]]
    fonts: List[Dict[str, str]]
    has_cmyk_hint: bool
    image_count: int = 0
    min_image_px: Optional[int] = None
    min_effective_dpi: Optional[float] = None
    issues: List[ValidationIssue] = field(default_factory=list)

    @property
    def passed(self) -> bool:
        return not any(i.severity == "error" for i in self.issues)

    def to_dict(self) -> Dict[str, Any]:
        d = asdict(self)
        d["passed"] = self.passed
        return d


@dataclass(slots=True)
class EpubReport:
    path: str
    epubcheck_used: bool
    manifest_items: int
    missing_assets: List[str]
    issues: List[ValidationIssue] = field(default_factory=list)

    @property
    def passed(self) -> bool:
        return not any(i.severity == "error" for i in self.issues)

    def to_dict(self) -> Dict[str, Any]:
        d = asdict(self)
        d["passed"] = self.passed
        return d


def validate_isbn13_checksum(isbn: str) -> bool:
    """Valida checksum ISO/EAN-13 (13 dígitos, prefixo 978/979 e dígito verificador)."""
    digits = re.sub(r"[^0-9]", "", str(isbn or ""))
    if len(digits) != 13 or not digits.startswith(("978", "979")):
        return False
    total = sum(int(d) * (1 if idx % 2 == 0 else 3) for idx, d in enumerate(digits[:12]))
    expected_check = (10 - (total % 10)) % 10
    return int(digits[12]) == expected_check


def validate_isbn(isbn: str, target: str = "") -> Optional[ValidationIssue]:
    """Retorna ValidationIssue se o ISBN-13 tiver checksum ou formato inválido."""
    if not str(isbn or "").strip():
        return ValidationIssue("error", "INVALID_ISBN_CHECKSUM", "ISBN ausente ou vazio.", target)
    if not validate_isbn13_checksum(isbn):
        return ValidationIssue(
            "error",
            "INVALID_ISBN_CHECKSUM",
            f"ISBN '{isbn}' reprovado no checksum ISO/EAN-13.",
            target,
        )
    return None


def _mm_to_pt(mm: float) -> float:
    return float(mm) * 72.0 / 25.4


def _pt_to_mm(pt: float) -> float:
    return float(pt) * 25.4 / 72.0


def _mul_ctm(m1: Tuple[float, ...], m2: Tuple[float, ...]) -> Tuple[float, ...]:
    a1, b1, c1, d1, e1, f1 = m1
    a2, b2, c2, d2, e2, f2 = m2
    return (
        a1 * a2 + b1 * c2,
        a1 * b2 + b1 * d2,
        c1 * a2 + d1 * c2,
        c1 * b2 + d1 * d2,
        e1 * a2 + f1 * c2 + e2,
        e1 * b2 + f1 * d2 + f2,
    )


def _extract_image_drawn_sizes_pt(page: Any, reader: PdfReader) -> Dict[str, List[Tuple[float, float]]]:
    """Extrai dimensões renderizadas (em pontos) de XObjects desenhados via `cm` + `Do`."""
    drawn: Dict[str, List[Tuple[float, float]]] = {}
    try:
        contents = page.get_contents()
        if contents is None:
            return drawn
        stream = ContentStream(contents, reader)
    except Exception:
        return drawn

    ctm: Tuple[float, ...] = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)
    stack: List[Tuple[float, ...]] = []
    for operands, operator in stream.operations:
        op = operator.decode("latin1") if isinstance(operator, bytes) else str(operator)
        if op == "q":
            stack.append(ctm)
        elif op == "Q":
            if stack:
                ctm = stack.pop()
        elif op == "cm" and len(operands) == 6:
            try:
                m = tuple(float(x) for x in operands)
                ctm = _mul_ctm(m, ctm)
            except Exception:
                continue
        elif op == "Do" and operands:
            name = str(operands[0]).lstrip("/")
            w_pt = math.hypot(ctm[0], ctm[1])
            h_pt = math.hypot(ctm[2], ctm[3])
            if w_pt > 0 and h_pt > 0:
                drawn.setdefault(name, []).append((w_pt, h_pt))
    return drawn


def _inspect_fonts_pdffonts(pdf_path: Path) -> List[Dict[str, str]]:
    bin_path = shutil.which("pdffonts")
    if not bin_path:
        return []
    proc = subprocess.run([bin_path, str(pdf_path)], capture_output=True, text=True)
    if proc.returncode != 0:
        return []
    fonts: List[Dict[str, str]] = []
    for line in proc.stdout.splitlines()[2:]:
        parts = line.split()
        if len(parts) < 5:
            continue
        # Localiza 'yes'/'no' para emb (colunas podem variar se nome tiver espaço)
        emb = "no"
        for tok in parts:
            if tok in ("yes", "no"):
                emb = tok
                break
        fonts.append(
            {
                "name": parts[0],
                "type": "Type 3" if "Type 3" in line else parts[1],
                "emb": emb,
                "raw": line.strip(),
            }
        )
    return fonts


def validate_pdf(
    pdf_path: Path,
    *,
    require_cmyk: bool = False,
    require_boxes: bool = True,
    expected_trim_mm: Optional[Tuple[float, float]] = None,
    expected_bleed_mm: Optional[float] = None,
    expected_cover_width_mm: Optional[float] = None,
    cover_tolerance_mm: float = 0.5,
    isbn: Optional[str] = None,
) -> PdfReport:
    """Executa preflight técnico completo em um PDF (100% páginas, boxes, DPI, lombada, ISBN, fontes, CMYK)."""
    src = Path(pdf_path).resolve()
    reader = PdfReader(str(src))
    issues: List[ValidationIssue] = []

    if not reader.pages:
        issues.append(ValidationIssue("error", "PDF_EMPTY", "PDF sem páginas", str(src)))
        return PdfReport(str(src), 0, [], None, None, [], False, issues=issues)

    first = reader.pages[0]
    media_box = [round(float(x), 2) for x in first.mediabox]
    raw_trim = first.get("/TrimBox")
    raw_bleed = first.get("/BleedBox")
    trim_box = [round(float(x), 2) for x in raw_trim] if raw_trim else None
    bleed_box = [round(float(x), 2) for x in raw_bleed] if raw_bleed else None

    if require_boxes:
        for page_idx, page in enumerate(reader.pages, start=1):
            p_media = [float(x) for x in page.mediabox]
            p_raw_trim = page.get("/TrimBox")
            p_raw_bleed = page.get("/BleedBox")
            if not p_raw_trim:
                issues.append(ValidationIssue("error", "MISSING_TRIMBOX", f"Página {page_idx}: PDF não possui /TrimBox definido", str(src)))
            if not p_raw_bleed:
                issues.append(ValidationIssue("error", "MISSING_BLEEDBOX", f"Página {page_idx}: PDF não possui /BleedBox definido", str(src)))
            if p_raw_trim and p_raw_bleed:
                p_trim = [float(x) for x in p_raw_trim]
                p_bleed = [float(x) for x in p_raw_bleed]
                if (
                    p_bleed[0] > p_trim[0] + 1.0
                    or p_bleed[1] > p_trim[1] + 1.0
                    or p_bleed[2] < p_trim[2] - 1.0
                    or p_bleed[3] < p_trim[3] - 1.0
                    or p_bleed[0] < p_media[0] - 1.0
                    or p_bleed[1] < p_media[1] - 1.0
                    or p_bleed[2] > p_media[2] + 1.0
                    or p_bleed[3] > p_media[3] + 1.0
                ):
                    issues.append(
                        ValidationIssue(
                            "error",
                            "INVALID_BOX_GEOMETRY",
                            f"Página {page_idx}: /BleedBox deve conter /TrimBox e caber em /MediaBox (tolerância <= 1pt).",
                            str(src),
                        )
                    )
                if expected_trim_mm is not None:
                    exp_tw = _mm_to_pt(expected_trim_mm[0])
                    exp_th = _mm_to_pt(expected_trim_mm[1])
                    actual_tw = p_trim[2] - p_trim[0]
                    actual_th = p_trim[3] - p_trim[1]
                    if abs(actual_tw - exp_tw) > 1.0 or abs(actual_th - exp_th) > 1.0:
                        issues.append(
                            ValidationIssue(
                                "error",
                                "TRIMBOX_MISMATCH",
                                f"Página {page_idx}: /TrimBox ({actual_tw:.2f}x{actual_th:.2f}pt) diverge do esperado ({exp_tw:.2f}x{exp_th:.2f}pt, tol <= 1pt).",
                                str(src),
                            )
                        )
                    if expected_bleed_mm is not None:
                        exp_bw = _mm_to_pt(expected_trim_mm[0] + 2.0 * expected_bleed_mm)
                        exp_bh = _mm_to_pt(expected_trim_mm[1] + 2.0 * expected_bleed_mm)
                        actual_bw = p_bleed[2] - p_bleed[0]
                        actual_bh = p_bleed[3] - p_bleed[1]
                        if abs(actual_bw - exp_bw) > 1.0 or abs(actual_bh - exp_bh) > 1.0:
                            issues.append(
                                ValidationIssue(
                                    "error",
                                    "BLEEDBOX_MISMATCH",
                                    f"Página {page_idx}: /BleedBox ({actual_bw:.2f}x{actual_bh:.2f}pt) diverge do esperado ({exp_bw:.2f}x{exp_bh:.2f}pt, tol <= 1pt).",
                                    str(src),
                                )
                            )

    if expected_cover_width_mm is not None:
        actual_cover_w_mm = _pt_to_mm(media_box[2] - media_box[0])
        if abs(actual_cover_w_mm - expected_cover_width_mm) > cover_tolerance_mm:
            issues.append(
                ValidationIssue(
                    "error",
                    "SPINE_WIDTH_MISMATCH",
                    (
                        f"Largura física da capa ({actual_cover_w_mm:.2f}mm) diverge da esperada "
                        f"({expected_cover_width_mm:.2f}mm) para a lombada calculada (tolerância {cover_tolerance_mm:.1f}mm)."
                    ),
                    str(src),
                )
            )

    if isbn is not None:
        isbn_issue = validate_isbn(isbn, str(src))
        if isbn_issue is not None:
            issues.append(isbn_issue)

    fonts = _inspect_fonts_pdffonts(src)
    for f in fonts:
        if f["type"] == "Type 3":
            issues.append(ValidationIssue("error", "FONT_TYPE3", f"Fonte Type 3 rejeitada por gráficas: {f['name']}", str(src)))
        if f["emb"] != "yes":
            issues.append(ValidationIssue("error", "FONT_NOT_EMBEDDED", f"Fonte não embutida: {f['name']}", str(src)))

    # Inspeciona 100% das páginas para imagens embutidas e DPI efetivo real
    image_count = 0
    min_img_dim: Optional[int] = None
    min_eff_dpi: Optional[float] = None
    for page_idx, page in enumerate(reader.pages, start=1):
        drawn_sizes = _extract_image_drawn_sizes_pt(page, reader)
        p_box = page.get("/TrimBox") or page.mediabox
        fallback_w_pt = max(1.0, float(p_box[2]) - float(p_box[0]))
        fallback_h_pt = max(1.0, float(p_box[3]) - float(p_box[1]))
        try:
            imgs = page.images
        except Exception:
            imgs = []
        for img_file in imgs:
            try:
                with Image.open(io.BytesIO(img_file.data)) as im:
                    w, h = im.size
                if max(w, h) < 32:
                    continue
                image_count += 1
                short_side = min(w, h)
                if min_img_dim is None or short_side < min_img_dim:
                    min_img_dim = short_side

                img_key = Path(getattr(img_file, "name", "")).stem.lstrip("/")
                placements = drawn_sizes.get(img_key) or [(fallback_w_pt, fallback_h_pt)]
                for drawn_w_pt, drawn_h_pt in placements:
                    dpi_x = w / (drawn_w_pt / 72.0)
                    dpi_y = h / (drawn_h_pt / 72.0)
                    eff_dpi = round(min(dpi_x, dpi_y), 1)
                    if min_eff_dpi is None or eff_dpi < min_eff_dpi:
                        min_eff_dpi = eff_dpi
                    if require_boxes and eff_dpi < 300.0:
                        issues.append(
                            ValidationIssue(
                                "error",
                                "LOW_DPI_PRINT",
                                f"Página {page_idx}: imagem '{img_file.name}' com {eff_dpi:.1f} DPI efetivos (< 300 DPI exigidos para impressão).",
                                str(src),
                            )
                        )
            except Exception:
                continue

    # Verifica presença de DeviceCMYK / OutputIntents no PDF
    raw_bytes = src.read_bytes()
    has_cmyk = (b"DeviceCMYK" in raw_bytes) or (b"OutputIntents" in raw_bytes) or (b"CMYK" in raw_bytes)
    if require_cmyk and not has_cmyk:
        issues.append(
            ValidationIssue(
                "error",
                "NOT_CMYK",
                "PDF não contém espaço de cor CMYK / OutputIntent exigido para gráfica",
                str(src),
            )
        )

    return PdfReport(
        path=str(src),
        pages=len(reader.pages),
        media_box_pt=media_box,
        trim_box_pt=trim_box,
        bleed_box_pt=bleed_box,
        fonts=fonts,
        has_cmyk_hint=has_cmyk,
        image_count=image_count,
        min_image_px=min_img_dim,
        min_effective_dpi=min_eff_dpi,
        issues=issues,
    )


def generate_contact_sheets(pdf_path: Path, out_dir: Path, *, dpi: int = 96, max_pages: int = 12) -> List[Path]:
    """Gera provas PNG leves das primeiras páginas para inspeção visual."""
    gs_bin = shutil.which("gs")
    if not gs_bin:
        return []
    out_dir.mkdir(parents=True, exist_ok=True)
    stem = pdf_path.stem
    pattern = out_dir / f"{stem}_p%03d.png"
    subprocess.run(
        [
            gs_bin,
            "-dBATCH",
            "-dNOPAUSE",
            "-dSAFER",
            f"-dLastPage={max_pages}",
            "-sDEVICE=png16m",
            f"-r{dpi}",
            f"-sOutputFile={pattern}",
            str(pdf_path),
        ],
        check=True,
        capture_output=True,
    )
    return sorted(out_dir.glob(f"{stem}_p*.png"))


def validate_epub(epub_path: Path) -> EpubReport:
    """Valida EPUB3 estruturalmente (manifest, links, XML) e via epubcheck quando disponível."""
    src = Path(epub_path).resolve()
    issues: List[ValidationIssue] = []
    missing_assets: List[str] = []
    manifest_count = 0

    try:
        with zipfile.ZipFile(src, "r") as zf:
            names = set(zf.namelist())
            if "mimetype" not in names or zf.read("mimetype").decode("utf-8", errors="ignore").strip() != "application/epub+zip":
                issues.append(ValidationIssue("error", "EPUB_MIMETYPE", "Arquivo mimetype ausente ou inválido", str(src)))

            if "META-INF/container.xml" not in names:
                issues.append(ValidationIssue("error", "EPUB_NO_CONTAINER", "META-INF/container.xml ausente", str(src)))
            else:
                container_root = ET.fromstring(zf.read("META-INF/container.xml"))
                rootfile_el = container_root.find(".//{urn:oasis:names:tc:opendocument:xmlns:container}rootfile")
                if rootfile_el is None:
                    issues.append(ValidationIssue("error", "EPUB_NO_ROOTFILE", "rootfile ausente em container.xml", str(src)))
                else:
                    opf_path = rootfile_el.attrib.get("full-path", "")
                    if opf_path not in names:
                        issues.append(ValidationIssue("error", "EPUB_MISSING_OPF", f"OPF ausente: {opf_path}", str(src)))
                    else:
                        opf_dir = str(Path(opf_path).parent)
                        opf_root = ET.fromstring(zf.read(opf_path))
                        ns = {"opf": "http://www.idpf.org/2007/opf"}
                        for item in opf_root.findall(".//opf:manifest/opf:item", ns):
                            manifest_count += 1
                            href = item.attrib.get("href", "")
                            full = f"{opf_dir}/{href}" if opf_dir and opf_dir != "." else href
                            if full not in names:
                                missing_assets.append(full)
                                issues.append(
                                    ValidationIssue("error", "EPUB_MISSING_ASSET", f"Recurso do manifest ausente: {full}", str(src))
                                )

            # Checa vazamento de sintaxe Pandoc ::: em XHTMLs
            for name in sorted(names):
                if name.endswith((".xhtml", ".html")):
                    content = zf.read(name).decode("utf-8", errors="ignore")
                    if ":::" in content:
                        issues.append(
                            ValidationIssue("warning", "EPUB_PANDOC_LEAK", f"Sintaxe ':::' encontrada em {name}", str(src))
                        )
    except zipfile.BadZipFile:
        issues.append(ValidationIssue("error", "EPUB_BAD_ZIP", "Arquivo EPUB não é um ZIP válido", str(src)))

    epubcheck_bin = shutil.which("epubcheck")
    epubcheck_used = False
    if epubcheck_bin:
        epubcheck_used = True
        proc = subprocess.run([epubcheck_bin, str(src)], capture_output=True, text=True)
        if proc.returncode != 0:
            issues.append(
                ValidationIssue(
                    "error",
                    "EPUBCHECK_FAILED",
                    (proc.stderr or proc.stdout).strip()[:500],
                    str(src),
                )
            )
    else:
        issues.append(
            ValidationIssue(
                "warning",
                "EPUBCHECK_UNAVAILABLE",
                "Binário 'epubcheck' não instalado; apenas validação estrutural interna foi executada.",
                str(src),
            )
        )

    return EpubReport(
        path=str(src),
        epubcheck_used=epubcheck_used,
        manifest_items=manifest_count,
        missing_assets=missing_assets,
        issues=issues,
    )
