"""Ponte OKF-Editorial v1 -> YAML canônico de Landing Page do Storefront Concordia.

Lê ``index.md``, ``editorial/marketing.md`` (opcional) e imagens em ``assets/`` ou
``assets.manifest.yaml`` para emitir o frontmatter YAML 100% compatível com o contrato
do storefront (``6-publish/lp_builder/generated/*.yaml``), reutilizando ``PALETTES`` e
``is_real_seller_url`` de ``6-publish/lp_builder/build_lps.py`` sem duplicação.
"""

from __future__ import annotations

import re
import sys
import unicodedata
from pathlib import Path
from typing import Any, Final, Mapping

import yaml

PUBLISH_DIR = Path(__file__).resolve().parent
REPO_ROOT = PUBLISH_DIR.parent
for _path in (str(REPO_ROOT), str(PUBLISH_DIR)):
    if _path not in sys.path:
        sys.path.insert(0, _path)

from lp_builder.build_lps import (  # noqa: E402
    GENERIC_AUTHORS,
    PALETTES,
    build_samples_and_audience,
    first_sentence,
    infer_collection,
    is_real_seller_url,
    validate_lp_yaml,
)
from shared.book_config import load_book_config, resolve_book_dir  # noqa: E402
from shared.okf import parse_okf_document  # noqa: E402

DEFAULT_ASSET_BASE_PREFIX: Final[str] = (
    "https://storage.googleapis.com/concordia-storage-main/tenants/"
    "01a17b8a-eecf-7000-8000-55f23c03a820/books"
)

_SELO_DISPLAY_MAP: Final[dict[str, str]] = {
    "cia de jesus": "Companhia de Jesus",
    "companhia de jesus": "Companhia de Jesus",
    "editora companhia de jesus": "Companhia de Jesus",
    "ilios": "Ílios Editorial",
    "ilios editorial": "Ílios Editorial",
    "coala": "Edições Coala",
    "edicoes coala": "Edições Coala",
    "eldoria": "Crônicas de Eldoria",
    "cronicas de eldoria": "Crônicas de Eldoria",
}

_IMAGE_EXTENSIONS: Final[frozenset[str]] = frozenset(
    {".avif", ".webp", ".png", ".jpg", ".jpeg", ".gif", ".svg"}
)
_SELLER_KEY_CHANNEL: Final[tuple[tuple[str, str, tuple[str, ...]], ...]] = (
    ("amazon-book", "amazon", ("amazon-book", "amazon_book", "amazon", "link_amazon")),
    ("amazon-ebook", "amazon", ("amazon-ebook", "amazon_ebook")),
    ("umlivro-book", "umlivro", ("umlivro-book", "umlivro_book", "umlivro", "link_umlivro")),
    ("umlivro-ebook", "umlivro", ("umlivro-ebook", "umlivro_ebook")),
    ("ecclesiae-book", "ecclesiae", ("ecclesiae-book", "ecclesiae_book", "ecclesiae", "link_ecclesiae")),
    ("ecclesiae-ebook", "ecclesiae", ("ecclesiae-ebook", "ecclesiae_ebook")),
)
_HTML_COMMENT_RE = re.compile(r"<!--.*?-->", re.DOTALL)
_HEADING_RE = re.compile(r"^(?:#{1,6}\s+|<h[1-6]\b)", re.IGNORECASE)


def _normalize_key(raw: str | None) -> str:
    nfkd = unicodedata.normalize("NFKD", str(raw or ""))
    stripped = "".join(ch for ch in nfkd if not unicodedata.combining(ch))
    cleaned = stripped.replace("-", " ").replace("_", " ").lower()
    return " ".join(cleaned.split())


def resolve_selo_display_name(
    raw_selo: str | None,
    *,
    fallback_editora: str | None = None,
) -> str:
    """Resolve o nome de exibição oficial do selo para seleção de paleta."""
    for candidate in (raw_selo, fallback_editora):
        key = _normalize_key(candidate)
        if key in _SELO_DISPLAY_MAP:
            return _SELO_DISPLAY_MAP[key]
    for candidate in (raw_selo, fallback_editora):
        cleaned = str(candidate or "").strip()
        if cleaned:
            return cleaned
    return "Companhia de Jesus"


def _extract_body_synopsis(body: str) -> str:
    """Extrai os primeiros parágrafos legíveis do corpo Markdown (ignorando headings/comentários)."""
    cleaned = _HTML_COMMENT_RE.sub("", body or "")
    paragraphs: list[str] = []
    current: list[str] = []

    for line in cleaned.splitlines():
        stripped = line.strip()
        if not stripped:
            if current:
                paragraphs.append(" ".join(current))
                current = []
            continue
        if _HEADING_RE.match(stripped) or stripped.startswith(("- ", "* ", "| ")):
            if current:
                paragraphs.append(" ".join(current))
                current = []
            continue
        current.append(stripped)

    if current:
        paragraphs.append(" ".join(current))

    if not paragraphs:
        return ""
    return " ".join(paragraphs[:2]).strip()


def _strip_assets_prefix(raw_path: str) -> str:
    norm = Path(raw_path.strip().replace("\\", "/")).as_posix().lstrip("./")
    if norm.startswith("assets/"):
        norm = norm[len("assets/") :]
    return norm.lstrip("/")


def _discover_book_images(book_dir: Path) -> list[str]:
    """Descobre imagens relativas do livro em ``assets/`` e/ou ``assets.manifest.yaml``."""
    found: set[str] = set()

    assets_dir = book_dir / "assets"
    if assets_dir.is_dir():
        for candidate in sorted(assets_dir.rglob("*")):
            if not candidate.is_file():
                continue
            rel = candidate.relative_to(assets_dir)
            if any(part.startswith(".") for part in rel.parts):
                continue
            if candidate.suffix.lower() in _IMAGE_EXTENSIONS:
                found.add(rel.as_posix())

    manifest_path = book_dir / "assets.manifest.yaml"
    if manifest_path.is_file():
        try:
            manifest = yaml.safe_load(manifest_path.read_text(encoding="utf-8"))
        except (OSError, yaml.YAMLError):
            manifest = None
        if isinstance(manifest, dict):
            for entry in manifest.get("assets") or []:
                if not isinstance(entry, dict):
                    continue
                raw_path = str(entry.get("path") or "").strip()
                if not raw_path:
                    continue
                rel_img = _strip_assets_prefix(raw_path)
                if rel_img and Path(rel_img).suffix.lower() in _IMAGE_EXTENSIONS:
                    found.add(rel_img)

    return sorted(found)


def _pick_image(images: list[str], tokens: tuple[str, ...]) -> str:
    for token in tokens:
        for img in images:
            if token in img.lower():
                return img
    return ""


def _build_validated_seller_urls(
    *sources: Mapping[str, Any] | None,
) -> dict[str, str]:
    merged: dict[str, str] = {}
    for source in sources:
        if not isinstance(source, Mapping):
            continue
        for raw_k, raw_v in source.items():
            if raw_v is None:
                continue
            val = str(raw_v).strip()
            if val:
                merged[str(raw_k).strip().lower()] = val

    result: dict[str, str] = {}
    for canonical_key, channel, aliases in _SELLER_KEY_CHANNEL:
        chosen = ""
        for alias in aliases:
            candidate = merged.get(alias)
            if candidate and is_real_seller_url(channel, candidate):
                chosen = candidate
                break
        result[canonical_key] = chosen
    return result


def _normalize_feature_items(raw_items: Any) -> list[dict[str, Any]]:
    if not isinstance(raw_items, list):
        return []
    items: list[dict[str, Any]] = []
    for entry in raw_items:
        if isinstance(entry, dict):
            title = str(entry.get("title") or entry.get("titulo") or "").strip()
            subtitle = str(entry.get("subtitle") or entry.get("subtitulo") or "").strip()
            desc = str(entry.get("description") or entry.get("descricao") or "").strip()
            image = str(entry.get("image") or "").strip()
            if not (title or desc):
                continue
            item: dict[str, Any] = {
                "title": title or desc[:60],
                "subtitle": subtitle,
                "description": desc or title,
            }
            if image:
                item["image"] = image
            items.append(item)
        elif isinstance(entry, str) and entry.strip():
            text = entry.strip()
            items.append({"title": text, "subtitle": "", "description": text})
    return items


def _normalize_interior_list(raw_interior: Any, discovered_images: list[str], hero_image: str) -> tuple[str, str, list[dict[str, str]]]:
    title = "Conheça o Interior"
    subtitle = "Folheie as páginas da obra"
    raw_list: Any = None

    if isinstance(raw_interior, dict):
        title = str(raw_interior.get("title") or title).strip()
        subtitle = str(raw_interior.get("subtitle") or subtitle).strip()
        raw_list = (
            raw_interior.get("list-interior")
            or raw_interior.get("list_interior")
            or raw_interior.get("images")
            or raw_interior.get("items")
        )
    elif isinstance(raw_interior, list):
        raw_list = raw_interior

    items: list[dict[str, str]] = []
    if isinstance(raw_list, list):
        for entry in raw_list:
            if isinstance(entry, dict) and entry.get("image"):
                items.append({"image": str(entry["image"]).strip()})
            elif isinstance(entry, str) and entry.strip():
                items.append({"image": entry.strip()})

    if not items:
        interior_tokens = ("pagina", "miolo", "interior", "ilustracao", "ilustracoes", "cena", "page")
        interior_candidates = [
            img for img in discovered_images if any(tok in img.lower() for tok in interior_tokens)
        ]
        if not interior_candidates:
            interior_candidates = [img for img in discovered_images if img != hero_image]
        if not interior_candidates and hero_image:
            interior_candidates = [hero_image]
        items = [{"image": img} for img in interior_candidates[:10]]

    return title, subtitle, items


def _normalize_faq_section(raw_faq: Any, title: str, selo_display: str, idioma_label: str) -> dict[str, Any]:
    section_title = "Perguntas Frequentes"
    raw_items: Any = None

    if isinstance(raw_faq, dict):
        section_title = str(raw_faq.get("title") or section_title).strip()
        raw_items = raw_faq.get("faq") or raw_faq.get("items")
    elif isinstance(raw_faq, list):
        raw_items = raw_faq

    faq_items: list[dict[str, str]] = []
    if isinstance(raw_items, list):
        for entry in raw_items:
            if not isinstance(entry, dict):
                continue
            q = str(entry.get("question") or entry.get("pergunta") or "").strip()
            a = str(entry.get("answer") or entry.get("resposta") or "").strip()
            if q and a:
                faq_items.append({"question": q, "answer": a})

    if not faq_items:
        faq_items = [
            {
                "question": f"O livro {title} é impresso em português?",
                "answer": f"Sim. Esta edição publicada pelo selo {selo_display} está disponível em {idioma_label} com acabamento editorial cuidadoso.",
            },
            {
                "question": "Como o exemplar é enviado após a compra?",
                "answer": "Os pedidos realizados pelos canais oficiais e parceiros são despachados com embalagem reforçada para proteger capa e miolo durante o transporte.",
            },
        ]

    return {"title": section_title, "faq": faq_items}


def _extract_pages(mkt_fm: Mapping[str, Any], index_fm: Mapping[str, Any], raw_cfg: Mapping[str, Any]) -> int | None:
    for source in (mkt_fm, index_fm, raw_cfg):
        for key in ("pages", "paginas", "numberOfPages", "numero_paginas"):
            val = source.get(key)
            if val is not None and not isinstance(val, bool):
                try:
                    parsed = int(str(val).strip())
                    if parsed > 0:
                        return parsed
                except ValueError:
                    continue
    return None


def _extract_about_tags(mkt_fm: Mapping[str, Any], index_fm: Mapping[str, Any], genero: str) -> list[str]:
    seen: set[str] = set()
    tags: list[str] = []
    for candidate in (mkt_fm.get("about"), mkt_fm.get("tags"), index_fm.get("tags")):
        if isinstance(candidate, list):
            for item in candidate:
                text = str(item).strip()
                if text and text.casefold() not in seen:
                    seen.add(text.casefold())
                    tags.append(text)
    if not tags and genero:
        tags.append(genero)
    return tags


def _resolve_idioma_label(idioma: str) -> str:
    low = (idioma or "pt-BR").strip().lower()
    if low.startswith("pt"):
        return "Português"
    if low.startswith("en"):
        return "Inglês"
    if low.startswith("es"):
        return "Espanhol"
    return idioma or "Português"


def _resolve_book_folder(
    slug: str,
    mkt_fm: Mapping[str, Any],
    index_fm: Mapping[str, Any],
) -> str:
    for source in (mkt_fm, index_fm):
        for key in ("book_folder", "book-folder"):
            val = source.get(key)
            if isinstance(val, str) and val.strip():
                return val.strip()
    cleaned = re.sub(r"[^a-zA-Z0-9_-]+", "-", slug.strip()).replace("_", "-")
    cleaned = re.sub(r"-{2,}", "-", cleaned).strip("-")
    return cleaned or "livro"


def build_storefront_lp_data_from_okf(
    book_dir: str | Path,
    *,
    asset_base_url: str | None = None,
    seller_urls: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Constrói o dicionário canônico de Landing Page do storefront a partir de um bundle OKF."""
    bdir = resolve_book_dir(REPO_ROOT, str(book_dir))
    if not bdir.is_dir():
        raise FileNotFoundError(f"Diretório do livro não encontrado: {bdir}")

    cfg = load_book_config(bdir)
    index_path = bdir / "index.md"
    index_doc = parse_okf_document(index_path) if index_path.is_file() else None
    index_fm: dict[str, Any] = index_doc.frontmatter if index_doc else {}
    index_body = index_doc.body if index_doc else ""

    marketing_path = bdir / "editorial" / "marketing.md"
    mkt_doc = parse_okf_document(marketing_path) if marketing_path.is_file() else None
    mkt_fm: dict[str, Any] = mkt_doc.frontmatter if mkt_doc else {}
    mkt_body = mkt_doc.body if mkt_doc else ""

    title = str(mkt_fm.get("book_title") or cfg.titulo).strip()

    raw_selo_explicit: str | None = None
    for candidate in (
        mkt_fm.get("selo-editorial"),
        mkt_fm.get("selo"),
        index_fm.get("selo-editorial"),
        index_fm.get("selo"),
        (cfg.raw.get("cover") or {}).get("selo") if isinstance(cfg.raw.get("cover"), dict) else None,
        cfg.raw.get("selo"),
    ):
        if isinstance(candidate, str) and candidate.strip():
            raw_selo_explicit = candidate.strip()
            break

    selo_display = resolve_selo_display_name(
        raw_selo_explicit,
        fallback_editora=cfg.editora or cfg.cover.selo,
    )
    palette = dict(PALETTES.get(selo_display, PALETTES["Companhia de Jesus"]))
    custom_colors = mkt_fm.get("identity-colors") or mkt_fm.get("identity_colors") or mkt_fm.get("palette")
    if isinstance(custom_colors, dict):
        for k in palette:
            if isinstance(custom_colors.get(k), str) and custom_colors[k].strip():
                palette[k] = custom_colors[k].strip()

    categoria_raw = mkt_fm.get("categoria") or mkt_fm.get("category") or mkt_fm.get("categories")
    if isinstance(categoria_raw, list):
        categoria = ", ".join(str(x).strip() for x in categoria_raw if str(x).strip()) or cfg.genero or "Livros"
    else:
        categoria = str(categoria_raw or cfg.genero or "Livros").strip()

    colecao = str(
        mkt_fm.get("coleção")
        or mkt_fm.get("colecao")
        or mkt_fm.get("collection")
        or infer_collection(title, selo_display)
    ).strip()

    # Descobrir imagens locais / manifesto
    discovered_images = _discover_book_images(bdir)
    hero_fm = mkt_fm.get("hero") if isinstance(mkt_fm.get("hero"), dict) else {}
    pres_fm = mkt_fm.get("presentation") if isinstance(mkt_fm.get("presentation"), dict) else {}
    cta_fm = mkt_fm.get("cta") if isinstance(mkt_fm.get("cta"), dict) else {}
    audience_fm = mkt_fm.get("target_audience") or mkt_fm.get("target-audience")

    hero_image = str(
        hero_fm.get("image-main")
        or hero_fm.get("image_main")
        or hero_fm.get("image")
        or mkt_fm.get("hero_image")
        or _pick_image(discovered_images, ("mockup", "vitrine", "capa", "cover"))
        or cfg.cover.cover_image
        or (discovered_images[0] if discovered_images else "")
    ).strip()

    presentation_image = str(
        pres_fm.get("image-main")
        or pres_fm.get("image_main")
        or pres_fm.get("image")
        or _pick_image(discovered_images, ("foto_catalogo", "mockup_aberto", "mockup", "capa", "cover"))
        or hero_image
    ).strip()

    # Sinopse / descrição com fallback progressivo
    description = str(
        pres_fm.get("description")
        or mkt_fm.get("description")
        or mkt_fm.get("synopsis")
        or mkt_fm.get("sinopse")
        or _extract_body_synopsis(mkt_body)
        or cfg.sinopse
        or _extract_body_synopsis(index_body)
        or f"{title}, obra publicada pelo selo {selo_display}."
    ).strip()

    hero_title = str(hero_fm.get("title") or title).strip()
    hero_subtitle = str(
        hero_fm.get("subtitle")
        or cfg.subtitulo
        or first_sentence(description, 155)
        or f"Conheça {title}, publicado por {selo_display}."
    ).strip()

    hero_section: dict[str, Any] = {
        "title": hero_title,
        "subtitle": hero_subtitle,
        "button-buy": str(hero_fm.get("button-buy") or hero_fm.get("button_buy") or "Adquirir Exemplar").strip(),
        "button-preview": str(hero_fm.get("button-preview") or hero_fm.get("button_preview") or "Sobre a Obra").strip(),
    }
    if hero_image:
        hero_section["image-main"] = hero_image

    presentation_section: dict[str, Any] = {
        "title": str(pres_fm.get("title") or f"Sobre {title}").strip(),
        "description": description,
    }
    if presentation_image:
        presentation_section["image-main"] = presentation_image

    # Seller URLs (precedência: argumento explícito > marketing.md > index.md)
    resolved_seller_urls = _build_validated_seller_urls(
        index_fm.get("seller_urls") or index_fm.get("seller-urls"),
        mkt_fm.get("seller_urls") or mkt_fm.get("seller-urls"),
        seller_urls,
    )

    # Destaques (sample-section + highlights-section) e público-alvo
    default_samples, default_audience = build_samples_and_audience(title, selo_display, colecao)

    raw_highlights = mkt_fm.get("highlights") or mkt_fm.get("sample") or mkt_fm.get("sample-section")
    if isinstance(raw_highlights, dict):
        hl_title = str(raw_highlights.get("title") or default_samples["title"]).strip()
        hl_subtitle = str(raw_highlights.get("subtitle") or default_samples["subtitle"]).strip()
        hl_items = _normalize_feature_items(
            raw_highlights.get("list-sample")
            or raw_highlights.get("list_sample")
            or raw_highlights.get("items")
            or raw_highlights.get("highlights")
        ) or default_samples["list-sample"]
    elif isinstance(raw_highlights, list):
        hl_title = default_samples["title"]
        hl_subtitle = default_samples["subtitle"]
        hl_items = _normalize_feature_items(raw_highlights) or default_samples["list-sample"]
    else:
        hl_title = default_samples["title"]
        hl_subtitle = default_samples["subtitle"]
        hl_items = default_samples["list-sample"]

    sample_section: dict[str, Any] = {
        "title": hl_title,
        "subtitle": hl_subtitle,
        "list-sample": hl_items,
    }
    highlights_section: dict[str, Any] = {
        "title": hl_title,
        "subtitle": hl_subtitle,
        "list-sample": [dict(item) for item in hl_items],
    }

    int_title, int_subtitle, list_interior = _normalize_interior_list(
        mkt_fm.get("interior") or mkt_fm.get("interior-section"),
        discovered_images,
        hero_image,
    )
    interior_section: dict[str, Any] = {
        "title": int_title,
        "subtitle": int_subtitle,
        "list-interior": list_interior,
    }

    if isinstance(audience_fm, dict):
        aud_title = str(audience_fm.get("title") or default_audience["title"]).strip()
        aud_items = _normalize_feature_items(
            audience_fm.get("target-list")
            or audience_fm.get("target_list")
            or audience_fm.get("items")
        ) or default_audience["target-list"]
        aud_image = str(audience_fm.get("image") or "").strip()
    elif isinstance(audience_fm, list):
        aud_title = default_audience["title"]
        aud_items = _normalize_feature_items(audience_fm) or default_audience["target-list"]
        aud_image = ""
    else:
        aud_title = default_audience["title"]
        aud_items = default_audience["target-list"]
        aud_image = ""

    if not aud_image:
        aud_image = _pick_image(discovered_images, ("capa", "cover", "mockup")) or hero_image

    target_audience_section: dict[str, Any] = {
        "title": aud_title,
        **({"image": aud_image} if aud_image else {}),
        "target-list": aud_items,
    }

    # Autor
    raw_author = mkt_fm.get("author")
    if isinstance(raw_author, dict):
        author_name = str(raw_author.get("name") or cfg.autor or "").strip()
        author_bio = str(raw_author.get("bio") or "").strip()
        author_instagram = str(raw_author.get("instagram") or "").strip()
        author_image = str(raw_author.get("image") or "").strip()
    elif isinstance(raw_author, str) and raw_author.strip():
        author_name = raw_author.strip()
        author_bio = ""
        author_instagram = ""
        author_image = ""
    else:
        author_name = str(cfg.autor or "").strip()
        author_bio = ""
        author_instagram = ""
        author_image = ""

    # Ficha técnica
    pages = _extract_pages(mkt_fm, index_fm, cfg.raw)
    idioma_label = _resolve_idioma_label(cfg.idioma)
    width_mm, height_mm = cfg.trim_size_mm
    clean_isbn = re.sub(r"[^0-9Xx]", "", str(cfg.isbn or "")).strip()

    raw_technical = mkt_fm.get("technical") or mkt_fm.get("technical-section")
    technical_items: list[dict[str, str]] = []
    if isinstance(raw_technical, dict):
        raw_tech_list = raw_technical.get("technical") or raw_technical.get("items")
    else:
        raw_tech_list = raw_technical

    if isinstance(raw_tech_list, list):
        for entry in raw_tech_list:
            if isinstance(entry, dict) and entry.get("title") and entry.get("description") is not None:
                technical_items.append(
                    {"title": str(entry["title"]).strip(), "description": str(entry["description"]).strip()}
                )

    if not technical_items:
        if clean_isbn:
            technical_items.append({"title": "ISBN", "description": clean_isbn})
        technical_items.append(
            {"title": "Dimensões", "description": f"{width_mm:g}x{height_mm:g} mm ({cfg.layout.format.upper()})"}
        )
        if pages is not None:
            technical_items.append({"title": "Páginas", "description": str(pages)})
        if cfg.cover.binding:
            technical_items.append({"title": "Acabamento", "description": cfg.cover.binding.capitalize()})
        technical_items.append({"title": "Idioma", "description": idioma_label})
        technical_items.append({"title": "Selo Editorial", "description": selo_display})

    technical_section = {
        "title": (
            str(raw_technical.get("title")).strip()
            if isinstance(raw_technical, dict) and raw_technical.get("title")
            else "Ficha Técnica"
        ),
        "technical": technical_items,
    }

    # FAQ
    faq_section = _normalize_faq_section(
        mkt_fm.get("faq") or mkt_fm.get("faq-section"),
        title,
        selo_display,
        idioma_label,
    )

    # CTA Final
    cta_image = str(
        cta_fm.get("image-main")
        or cta_fm.get("image_main")
        or cta_fm.get("image")
        or presentation_image
        or hero_image
    ).strip()
    cta_final_section: dict[str, Any] = {
        "title": str(cta_fm.get("title") or f"Garanta seu exemplar de {title}").strip(),
        "description": str(
            cta_fm.get("description")
            or "Adquira agora pela loja oficial ou pelos nossos canais parceiros com envio seguro."
        ).strip(),
        "button-buy": str(cta_fm.get("button-buy") or cta_fm.get("button_buy") or "Comprar Agora").strip(),
    }
    if cta_image:
        cta_final_section["image-main"] = cta_image

    # Schema.org
    is_generic_author = (
        not author_name
        or author_name.lower() in GENERIC_AUTHORS
        or author_name.lower() == "autor desconhecido"
    )
    schema_author = (
        {"@type": "Organization", "name": selo_display}
        if is_generic_author
        else {"@type": "Person", "name": author_name}
    )
    book_format = (
        "https://schema.org/Hardcover"
        if cfg.cover.binding == "capadura"
        else "https://schema.org/Paperback"
    )
    about_tags = _extract_about_tags(mkt_fm, index_fm, cfg.genero)

    schema_org: dict[str, Any] = {
        "@context": "https://schema.org",
        "@type": "Book",
        "name": title,
        "author": schema_author,
        "publisher": {"@type": "Organization", "name": selo_display},
        "identifier": clean_isbn,
        "isbn": clean_isbn,
        "inLanguage": cfg.idioma or "pt-BR",
        "bookFormat": book_format,
    }
    if pages is not None:
        schema_org["numberOfPages"] = pages
    if about_tags:
        schema_org["about"] = about_tags
    if cfg.genero:
        schema_org["genre"] = cfg.genero

    # Book folder & asset-base-url
    book_folder = _resolve_book_folder(cfg.slug, mkt_fm, index_fm)
    resolved_asset_base_url = str(
        asset_base_url
        or mkt_fm.get("asset_base_url")
        or mkt_fm.get("asset-base-url")
        or index_fm.get("asset_base_url")
        or index_fm.get("asset-base-url")
        or f"{DEFAULT_ASSET_BASE_PREFIX}/{book_folder}"
    ).strip().rstrip("/")

    doc: dict[str, Any] = {
        "tipo": str(mkt_fm.get("tipo") or "livro").strip(),
        "categoria": categoria,
        "coleção": colecao,
        "selo-editorial": selo_display,
        "seller-urls": resolved_seller_urls,
        "identity-colors": palette,
        "hero-section": hero_section,
        "presentation-section": presentation_section,
    }

    if not is_generic_author:
        doc["author"] = {
            "name": author_name,
            "bio": author_bio or f"Autor de {title}, obra publicada pelo selo {selo_display}.",
            "instagram": author_instagram,
            "image": author_image,
        }

    doc["sample-section"] = sample_section
    doc["highlights-section"] = highlights_section
    doc["interior-section"] = interior_section
    doc["target-audience-section"] = target_audience_section
    doc["technical-section"] = technical_section
    doc["faq-section"] = faq_section
    doc["cta-final-section"] = cta_final_section
    doc["schema-org"] = schema_org
    doc["book-folder"] = book_folder
    doc["asset-base-url"] = resolved_asset_base_url
    return doc


def build_storefront_lp_yaml_from_okf(
    book_dir: str | Path,
    *,
    asset_base_url: str | None = None,
    seller_urls: dict[str, str] | None = None,
) -> str:
    """Gera e valida o YAML frontmatter (``---\\n...\\n---\\n``) de LP para o storefront."""
    data = build_storefront_lp_data_from_okf(
        book_dir,
        asset_base_url=asset_base_url,
        seller_urls=seller_urls,
    )
    dumped = yaml.safe_dump(
        data,
        allow_unicode=True,
        sort_keys=False,
        default_flow_style=False,
        width=1000,
    ).strip()
    yaml_content = f"---\n{dumped}\n---\n"
    validate_lp_yaml(yaml_content)
    return yaml_content
