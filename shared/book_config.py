"""Single Source of Truth para configuração editorial de livros (book_config.yaml)."""

from __future__ import annotations

import os
import re
import warnings
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

# Formatos físicos oficiais (largura_mm, altura_mm)
BOOK_FORMATS: dict[str, tuple[float, float]] = {
    "pocket": (125.0, 180.0),
    "a5": (148.0, 210.0),
    "14x21": (140.0, 210.0),
    "16x23": (160.0, 230.0),
    "17x17": (170.0, 170.0),
    "trade": (152.4, 228.6),
    "executive": (170.0, 240.0),
    "a4": (210.0, 297.0),
}

# Paletas editoriais padronizadas
COLOR_PALETTES: dict[str, dict[str, str]] = {
    "creme": {"paper": "#FDF8EE", "ink": "#1C1917", "accent": "#8B5E3C", "muted": "#6B6257"},
    "branco": {"paper": "#FFFFFF", "ink": "#18181B", "accent": "#2563EB", "muted": "#64748B"},
    "nanquim": {"paper": "#0F1115", "ink": "#F3F4F6", "accent": "#D4AF37", "muted": "#9CA3AF"},
    "pergaminho": {"paper": "#F6EEDF", "ink": "#2B2118", "accent": "#7C2D12", "muted": "#6E5A47"},
    "vinho": {"paper": "#4A121D", "ink": "#FAF4EC", "accent": "#D4AF37", "muted": "#D8C2B8"},
    "azul-marinho": {"paper": "#101E36", "ink": "#F8FAFC", "accent": "#C8A96A", "muted": "#94A3B8"},
    "esmeralda": {"paper": "#0F2A22", "ink": "#F4F7F5", "accent": "#C9A25D", "muted": "#93A89F"},
}

VALID_LAYOUT_MODES = ("text", "illustrated", "comic")
VALID_TEXT_PRESETS = ("padrao", "romance", "apostila", "ilios_bolso", "missa_musical", "enciclopedia")

_FORMAT_ALIASES: dict[str, str] = {
    "pocket": "pocket",
    "12.5x18": "pocket",
    "125x180": "pocket",
    "a5": "a5",
    "148x210": "a5",
    "14x21": "14x21",
    "140x210": "14x21",
    "16x23": "16x23",
    "160x230": "16x23",
    "17x17": "17x17",
    "170x170": "17x17",
    "enciclopedia": "17x17",
    "trade": "trade",
    "executive": "executive",
    "17x24": "executive",
    "170x240": "executive",
    "a4": "a4",
    "210x297": "a4",
}

_PRESET_MAP: dict[str, tuple[str, str]] = {
    "padrao": ("text", "padrao"),
    "padrão": ("text", "padrao"),
    "romance": ("text", "romance"),
    "apostila": ("text", "apostila"),
    "missa_musical": ("text", "missa_musical"),
    "enciclopedia": ("text", "enciclopedia"),
    "enciclopédia": ("text", "enciclopedia"),
    "ilustrado": ("illustrated", "padrao"),
    "ilustrado_full_bleed": ("illustrated", "padrao"),
    "illustrated": ("illustrated", "padrao"),
    "comic": ("comic", "padrao"),
    "hq": ("comic", "padrao"),
    "quadrinhos": ("comic", "padrao"),
    "manga": ("comic", "padrao"),
}


def normalize_format_name(raw_format: str | None) -> str:
    """Normaliza nome de formato para chave canônica em BOOK_FORMATS."""
    if not raw_format:
        return "a5"
    key = str(raw_format).strip().lower().replace("cm", "").replace("mm", "").strip()
    key = key.replace("×", "x")
    if key in _FORMAT_ALIASES:
        return _FORMAT_ALIASES[key]
    if key in BOOK_FORMATS:
        return key
    raise ValueError(
        f"Formato inválido '{raw_format}'. Formatos suportados: {', '.join(BOOK_FORMATS.keys())}"
    )


def get_format_dimensions(raw_format: str | None) -> tuple[float, float]:
    """Retorna (largura_mm, altura_mm) para um formato válido."""
    canonical = normalize_format_name(raw_format)
    return BOOK_FORMATS[canonical]


def normalize_theme_name(raw_theme: str | None) -> str:
    """Normaliza nome do tema/paleta para chave canônica em COLOR_PALETTES."""
    if not raw_theme:
        return "creme"
    key = str(raw_theme).strip().lower().replace(" ", "-").replace("_", "-")
    if key in COLOR_PALETTES:
        return key
    return "creme"


def slugify_book_name(name: str) -> str:
    """Gera slug seguro para diretórios de saída."""
    cleaned = re.sub(r"[^\w\s-]", "", name.strip(), flags=re.UNICODE)
    cleaned = re.sub(r"[-\s]+", "_", cleaned)
    return cleaned.strip("_") or "livro"


@dataclass(slots=True)
class LayoutSettings:
    mode: str = "text"  # text | illustrated | comic
    preset: str = "padrao"  # padrao | romance | apostila
    format: str = "a5"
    theme: str = "creme"
    bleed_mm: float = 3.0


@dataclass(slots=True)
class PrepressSettings:
    cmyk: bool = False
    pdfx: bool = False
    icc_profile: str = ""
    min_dpi: int = 300


@dataclass(slots=True)
class CoverSettings:
    selo: str = "ilios"
    binding: str = "brochura"  # brochura | capadura | grampo | espiral
    spine_mm: float = 0.0
    flap_mm: float = 0.0
    bleed_mm: float = 5.0
    cover_image: str = ""
    engine: str = "auto"  # auto | html | typst


@dataclass(slots=True)
class BookConfig:
    slug: str
    book_dir: Path
    titulo: str = "Sem Título"
    subtitulo: str = ""
    autor: str = "Autor Desconhecido"
    editora: str = "Ílios Editorial"
    cidade: str = "São Paulo"
    ano: int = 2026
    idioma: str = "pt-BR"
    genero: str = "Literatura"
    sinopse: str = ""
    isbn: str = ""
    cdd: str = ""
    faixa_etaria: str = ""
    layout: LayoutSettings = field(default_factory=LayoutSettings)
    prepress: PrepressSettings = field(default_factory=PrepressSettings)
    cover: CoverSettings = field(default_factory=CoverSettings)
    revisao: dict[str, Any] = field(default_factory=dict)
    raw: dict[str, Any] = field(default_factory=dict)
    deprecation_warnings: list[str] = field(default_factory=list)
    universe_uid: str = ""
    volume: int | None = None
    chapters: list[str] = field(default_factory=list)
    structure: str = "legacy"

    @property
    def trim_size_mm(self) -> tuple[float, float]:
        return get_format_dimensions(self.layout.format)

    def to_dict(self) -> dict[str, Any]:
        return {
            "titulo": self.titulo,
            "subtitulo": self.subtitulo,
            "autor": self.autor,
            "editora": self.editora,
            "cidade": self.cidade,
            "ano": self.ano,
            "idioma": self.idioma,
            "genero": self.genero,
            "sinopse": self.sinopse,
            "isbn": self.isbn,
            "cdd": self.cdd,
            "faixa_etaria": self.faixa_etaria,
            "selo": self.cover.selo,
            "formato": self.layout.format,
            "tema": self.layout.theme,
            "layout": {
                "mode": self.layout.mode,
                "preset": self.layout.preset,
                "format": self.layout.format,
                "theme": self.layout.theme,
                "bleed_mm": self.layout.bleed_mm,
            },
            "prepress": {
                "cmyk": self.prepress.cmyk,
                "pdfx": self.prepress.pdfx,
                "icc_profile": self.prepress.icc_profile,
                "min_dpi": self.prepress.min_dpi,
            },
            "cover": {
                "selo": self.cover.selo,
                "binding": self.cover.binding,
                "spine_mm": self.cover.spine_mm,
                "flap_mm": self.cover.flap_mm,
                "bleed_mm": self.cover.bleed_mm,
                "cover_image": self.cover.cover_image,
                "engine": self.cover.engine,
            },
            "revisao": self.revisao,
        }


def _extract_frontmatter(md_path: Path) -> dict[str, Any]:
    if not md_path.is_file():
        return {}
    text = md_path.read_text(encoding="utf-8", errors="ignore")
    match = re.match(
        r"^(?:\ufeff)?---[ \t]*\r?\n(.*?)\r?\n(?:---|\.\.\.)[ \t]*(?:\r?\n|$)",
        text,
        flags=re.DOTALL,
    )
    if match is None:
        return {}
    try:
        loaded = yaml.safe_load(match.group(1))
        return loaded if isinstance(loaded, dict) else {}
    except yaml.YAMLError:
        return {}


def _merge_missing_okf_metadata(raw: dict[str, Any], index_fm: dict[str, Any]) -> dict[str, Any]:
    """Enriquece ``raw`` com metadados OKF de ``index.md`` sem sobrescrever ``book_config.yaml``."""
    merged = dict(raw)
    alias_groups: tuple[tuple[str, ...], ...] = (
        ("titulo", "title"),
        ("subtitulo", "subtitle"),
        ("autor", "author"),
        ("editora", "publisher"),
        ("cidade", "city"),
        ("ano", "year"),
        ("idioma", "language"),
        ("genero", "genre"),
        ("sinopse", "synopsis", "description"),
        ("isbn",),
        ("selo",),
        ("universe_uid",),
        ("volume",),
        ("chapters",),
    )
    for group in alias_groups:
        already_set = any(
            merged.get(key) not in (None, "", [])
            for key in group
        )
        if already_set:
            continue
        for key in group:
            value = index_fm.get(key)
            if value not in (None, "", []):
                merged[key] = value
                break
    return merged


def _resolve_layout_mode_and_preset(raw: dict[str, Any], warns: list[str]) -> tuple[str, str]:
    layout_block = raw.get("layout") if isinstance(raw.get("layout"), dict) else {}
    mode = layout_block.get("mode")
    preset = layout_block.get("preset")

    # Chaves legadas (com retrocompatibilidade + aviso)
    for legacy_key in ("layout_mídias", "layout_midias", "preset_typst", "layout_style"):
        if legacy_key in raw and raw[legacy_key]:
            val = str(raw[legacy_key]).strip().lower()
            warns.append(
                f"Chave legada '{legacy_key}: {raw[legacy_key]}' detectada; prefira 'layout: {{mode, preset}}'."
            )
            mapped_mode, mapped_preset = _PRESET_MAP.get(val, ("text", "padrao"))
            if not mode:
                mode = mapped_mode
            if not preset:
                preset = mapped_preset

    if not mode:
        mode = "text"
    mode_norm = str(mode).strip().lower()
    if mode_norm not in VALID_LAYOUT_MODES:
        mode_norm = _PRESET_MAP.get(mode_norm, ("text", "padrao"))[0]

    if not preset:
        preset = "padrao"
    preset_norm = str(preset).strip().lower()
    if preset_norm not in VALID_TEXT_PRESETS:
        preset_norm = "padrao"

    return mode_norm, preset_norm


def load_book_config(book_dir: str | Path) -> BookConfig:
    """Carrega e valida book_config.yaml, index.md (OKF) ou frontmatter de texto_original.md."""
    bdir = Path(book_dir).resolve()
    config_path = bdir / "book_config.yaml"
    index_fm = _extract_frontmatter(bdir / "index.md")
    is_okf_index = str(index_fm.get("type", "")).strip().lower() == "book"

    raw: dict[str, Any] = {}
    structure = "legacy"
    if config_path.exists():
        loaded = yaml.safe_load(config_path.read_text(encoding="utf-8"))
        if isinstance(loaded, dict):
            raw = loaded
        if index_fm:
            raw = _merge_missing_okf_metadata(raw, index_fm)
        if is_okf_index:
            structure = "okf"
    elif index_fm:
        raw = dict(index_fm)
        structure = "okf"
    else:
        raw = _extract_frontmatter(bdir / "texto_original.md")

    warns: list[str] = []
    mode, preset = _resolve_layout_mode_and_preset(raw, warns)

    layout_block = raw.get("layout") if isinstance(raw.get("layout"), dict) else {}
    raw_fmt = layout_block.get("format") or raw.get("formato") or raw.get("format") or "a5"
    fmt_norm = normalize_format_name(str(raw_fmt))
    raw_theme = layout_block.get("theme") or raw.get("tema") or raw.get("theme") or "creme"
    theme_norm = normalize_theme_name(str(raw_theme))

    bleed_mm = float(layout_block.get("bleed_mm", raw.get("bleed_mm", 3.0)))

    prepress_block = raw.get("prepress") if isinstance(raw.get("prepress"), dict) else {}
    prepress = PrepressSettings(
        cmyk=bool(prepress_block.get("cmyk", False)),
        pdfx=bool(prepress_block.get("pdfx", False)),
        icc_profile=str(prepress_block.get("icc_profile", "")),
        min_dpi=int(prepress_block.get("min_dpi", 300)),
    )

    cover_block = raw.get("cover") if isinstance(raw.get("cover"), dict) else {}
    cover = CoverSettings(
        selo=str(cover_block.get("selo") or raw.get("selo") or "ilios").strip().lower(),
        binding=str(cover_block.get("binding") or raw.get("encadernacao") or "brochura").strip().lower(),
        spine_mm=float(cover_block.get("spine_mm", raw.get("lombada_mm", 0.0)) or 0.0),
        flap_mm=float(cover_block.get("flap_mm", raw.get("orelha_mm", 0.0)) or 0.0),
        bleed_mm=float(cover_block.get("bleed_mm", 5.0) or 5.0),
        cover_image=str(cover_block.get("cover_image") or raw.get("cover_image") or ""),
        engine=str(cover_block.get("engine") or "auto").strip().lower(),
    )

    revisao = raw.get("revisao") if isinstance(raw.get("revisao"), dict) else {}

    for msg in warns:
        warnings.warn(msg, DeprecationWarning, stacklevel=2)

    raw_volume = raw.get("volume")
    volume: int | None = None
    if raw_volume is not None and not isinstance(raw_volume, bool) and str(raw_volume).strip() != "":
        volume = int(raw_volume)

    raw_chapters = raw.get("chapters")
    chapters = (
        [str(item).strip() for item in raw_chapters if isinstance(item, str) and item.strip()]
        if isinstance(raw_chapters, list)
        else []
    )
    universe_uid = str(raw.get("universe_uid") or "").strip()

    return BookConfig(
        slug=bdir.name,
        book_dir=bdir,
        titulo=str(raw.get("titulo") or raw.get("title") or bdir.name),
        subtitulo=str(raw.get("subtitulo") or raw.get("subtitle") or ""),
        autor=str(raw.get("autor") or raw.get("author") or "Autor Desconhecido"),
        editora=str(raw.get("editora") or raw.get("publisher") or "Ílios Editorial"),
        cidade=str(raw.get("cidade") or raw.get("city") or "São Paulo"),
        ano=int(raw.get("ano") or raw.get("year") or 2026),
        idioma=str(raw.get("idioma") or raw.get("language") or "pt-BR"),
        genero=str(raw.get("genero") or raw.get("genre") or "Literatura"),
        sinopse=str(raw.get("sinopse") or raw.get("synopsis") or raw.get("description") or ""),
        isbn=str(raw.get("isbn") or ""),
        cdd=str(raw.get("cdd") or ""),
        faixa_etaria=str(raw.get("faixa_etaria") or ""),
        layout=LayoutSettings(
            mode=mode,
            preset=preset,
            format=fmt_norm,
            theme=theme_norm,
            bleed_mm=bleed_mm,
        ),
        prepress=prepress,
        cover=cover,
        revisao=revisao,
        raw=raw,
        deprecation_warnings=warns,
        universe_uid=universe_uid,
        volume=volume,
        chapters=chapters,
        structure=structure,
    )


def save_book_config(config: BookConfig, path: str | Path | None = None) -> Path:
    """Salva BookConfig em book_config.yaml com formatação limpa."""
    target = Path(path) if path else (config.book_dir / "book_config.yaml")
    target.parent.mkdir(parents=True, exist_ok=True)
    data = config.to_dict()
    target.write_text(
        yaml.safe_dump(data, allow_unicode=True, sort_keys=False, indent=2),
        encoding="utf-8",
    )
    return target


def resolve_book_outputs(root: str | Path, slug: str) -> dict[str, Path]:
    """Padroniza subdiretórios de saída em outputs/<slug>/... sem sujar inputs/."""
    base = Path(root).resolve() / "outputs" / slug
    paths = {
        "base": base,
        "pdf": base / "pdf",
        "epub": base / "epub",
        "capas": base / "capas",
        "capas_build": base / "capas" / "_build",
        "illustrations": base / "illustrations",
        "relatorios": base / "relatorios",
        "previews": base / "previews",
        "ship": base / "ship",
        "build": base / "_build",
    }
    for p in paths.values():
        p.mkdir(parents=True, exist_ok=True)
    return paths


def resolve_book_dir(root: str | Path, book_arg: str) -> Path:
    """Resolve --book-dir aceitando caminho absoluto, relativo ou slug dentro de inputs/."""
    candidate = Path(book_arg)
    if candidate.is_absolute() or candidate.exists():
        return candidate.resolve()
    in_inputs = Path(root).resolve() / "inputs" / book_arg
    if in_inputs.exists():
        return in_inputs.resolve()
    return in_inputs.resolve()
