#!/usr/bin/env python3
"""
4-cover/spine_calculator.py
---------------------------
Calculador matemático da espessura da lombada baseado no PDF gerado no Layout (Projeto 3)
e no tipo de acabamento gráfico (Brochura, Capa Dura, Grampo, Espiral).
"""

import subprocess
import re
import math
from pathlib import Path
from typing import Dict, Any


PAPER_FACTORS_MM = {
    "polen_soft_80g": 0.115,
    "polen_bold_90g": 0.135,
    "offset_75g": 0.095,
    "couche_115g": 0.090
}


def count_pdf_pages(pdf_path: Path, *, strict: bool = False) -> int:
    """Conta o número exato de páginas de um arquivo PDF."""
    if not pdf_path.exists():
        if strict:
            raise FileNotFoundError(f"PDF do miolo não encontrado: {pdf_path}")
        return 100  # Fallback

    try:
        res = subprocess.run(["pdfinfo", str(pdf_path)], capture_output=True, text=True)
        if res.returncode == 0:
            match = re.search(r'Pages:\s+(\d+)', res.stdout)
            if match:
                return int(match.group(1))
    except Exception:
        if strict:
            raise

    try:
        content = pdf_path.read_bytes()
        pages = len(re.findall(rb'/Type\s*/Page\b', content))
        return max(1, pages)
    except Exception as exc:
        if strict:
            raise RuntimeError(f"Não foi possível contar as páginas de {pdf_path}") from exc
        return 100


def calculate_spine_width_mm(
    page_count: int, paper_type: str = "polen_soft_80g", acabamento: str = "brochura"
) -> float:
    """
    Calcula a espessura da lombada em milímetros:
    - Grampo ou Espiral: Lombada = 0mm (não possuem texto na lombada).
    - Brochura ou Capa Dura: Lombada = (Páginas / 2) * Fator_Papel_mm.
    """
    if acabamento in ["grampo", "espiral"]:
        return 0.0

    factor = PAPER_FACTORS_MM.get(paper_type, 0.115)
    # Um miolo ímpar ainda ocupa a última folha física; o preflight pede que a
    # página branca seja confirmada, mas a lombada não pode subestimar o volume.
    sheets = math.ceil(page_count / 2.0)
    spine_mm = sheets * factor
    return round(max(3.0, spine_mm), 2)


def validate_cover_physical_width(
    cover_pdf: Path,
    *,
    page_width_mm: float,
    spine_mm: float,
    bleed_mm: float,
    flap_mm: float = 0.0,
    hinge_mm: float = 0.0,
    tolerance_mm: float = 0.5,
) -> Dict[str, Any]:
    """Valida a largura física do PDF de capa aberta (2*largura + lombada + 2*sangria [+ orelhas/calhas])."""
    from pypdf import PdfReader

    reader = PdfReader(str(cover_pdf))
    if not reader.pages:
        raise ValueError(f"PDF de capa vazio: {cover_pdf}")
    box = reader.pages[0].get("/MediaBox") or reader.pages[0].mediabox
    width_pt = float(box[2]) - float(box[0])
    actual_width_mm = round(width_pt * 25.4 / 72.0, 2)
    expected_width_mm = round(
        (2.0 * page_width_mm) + spine_mm + (2.0 * bleed_mm) + (2.0 * flap_mm) + (2.0 * hinge_mm),
        2,
    )
    diff_mm = round(abs(actual_width_mm - expected_width_mm), 2)
    return {
        "valid": diff_mm <= tolerance_mm,
        "actual_width_mm": actual_width_mm,
        "expected_width_mm": expected_width_mm,
        "diff_mm": diff_mm,
        "tolerance_mm": tolerance_mm,
    }
