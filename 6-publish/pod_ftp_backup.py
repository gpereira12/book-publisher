"""Planejador de backup no FTP do Concordia dividido por selo editorial."""

from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Iterable

DEFAULT_LIVROS_ROOT = Path("/Users/gabrielpereira/Documents/Editora/LIVROS")

SELO_DIRS: dict[str, str] = {
    "_CIA DE JESUS": "CIA DE JESUS",
    "_COALA": "COALA",
    "_ELDORIA": "ELDORIA",
    "_ILIOS": "ILIOS",
    "_TERCEIROS": "TERCEIROS",
}

ISBN_RE = re.compile(r"(97[89]\d{10})")


@dataclass(frozen=True)
class FtpBookPair:
    selo: str
    book_dir: str
    isbn: str
    miolo_local: str
    capa_local: str
    miolo_ftp_path: str
    capa_ftp_path: str
    miolo_size_bytes: int
    capa_size_bytes: int


def _extract_isbn(name: str) -> str | None:
    digits = re.sub(r"\D", "", name)
    m = ISBN_RE.search(digits)
    return m.group(1) if m else None


def _classify_pdf(path: Path) -> str | None:
    low = path.name.lower()
    if any(tok in low for tok in ("_miolo", "miolo", "_bookblock", "bookblock")):
        return "miolo"
    if any(tok in low for tok in ("_capa", "capa", "_cover", "cover")):
        return "capa"
    return None


def scan_selo_pdfs(
    livros_root: Path = DEFAULT_LIVROS_ROOT,
    selos: Iterable[str] | None = None,
) -> dict:
    """Escaneia as pastas de selos e pareia PDFs finais de miolo e capa por ISBN."""
    selected = set(selos) if selos else set(SELO_DIRS.values())
    pairs: list[FtpBookPair] = []
    unpaired: list[dict[str, str]] = []
    seen_isbns: set[str] = set()

    for dir_name, selo in SELO_DIRS.items():
        if selo not in selected:
            continue
        selo_root = livros_root / dir_name
        if not selo_root.exists():
            continue

        by_folder: dict[Path, dict[str, list[Path]]] = {}
        for pdf in sorted(selo_root.rglob("*.pdf")):
            if any(part.lower() == "bookwire" for part in pdf.parts):
                continue
            kind = _classify_pdf(pdf)
            if not kind:
                continue
            bucket = by_folder.setdefault(pdf.parent, {"miolo": [], "capa": []})
            bucket[kind].append(pdf)

        for folder, kinds in sorted(by_folder.items()):
            miolos = kinds["miolo"]
            capas = kinds["capa"]
            if len(miolos) == 1 and len(capas) == 1:
                miolo = miolos[0]
                capa = capas[0]
                isbn = (
                    _extract_isbn(miolo.name)
                    or _extract_isbn(capa.name)
                    or _extract_isbn(folder.as_posix())
                )
                if not isbn:
                    unpaired.append(
                        {
                            "selo": selo,
                            "folder": str(folder),
                            "reason": "missing_isbn",
                        }
                    )
                    continue
                if isbn in seen_isbns:
                    continue
                seen_isbns.add(isbn)
                target_dir = f"/{selo}/{isbn}"
                pairs.append(
                    FtpBookPair(
                        selo=selo,
                        book_dir=str(folder),
                        isbn=isbn,
                        miolo_local=str(miolo),
                        capa_local=str(capa),
                        miolo_ftp_path=f"{target_dir}/{isbn}_miolo.pdf",
                        capa_ftp_path=f"{target_dir}/{isbn}_capa.pdf",
                        miolo_size_bytes=miolo.stat().st_size,
                        capa_size_bytes=capa.stat().st_size,
                    )
                )
            elif miolos or capas:
                unpaired.append(
                    {
                        "selo": selo,
                        "folder": str(folder),
                        "reason": f"miolo={len(miolos)}, capa={len(capas)}",
                    }
                )

    summary_by_selo = {selo: 0 for selo in SELO_DIRS.values() if selo in selected}
    for item in pairs:
        summary_by_selo[item.selo] = summary_by_selo.get(item.selo, 0) + 1

    return {
        "livros_root": str(livros_root),
        "selo_folders": sorted(summary_by_selo.keys()),
        "summary_by_selo": summary_by_selo,
        "total_pairs": len(pairs),
        "total_unpaired": len(unpaired),
        "pairs": [asdict(p) for p in pairs],
        "unpaired": unpaired,
    }


def write_ftp_backup_plan(
    output_path: Path,
    livros_root: Path = DEFAULT_LIVROS_ROOT,
    selos: Iterable[str] | None = None,
) -> dict:
    plan = scan_selo_pdfs(livros_root=livros_root, selos=selos)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(plan, indent=2, ensure_ascii=False), encoding="utf-8")
    return plan
