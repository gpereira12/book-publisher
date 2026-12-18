"""Workflow de cadastro de ISBN na CBL (www.cblservicos.org.br) e geração local de código de barras EAN-13."""

from __future__ import annotations

import base64
import hashlib
import html
import importlib.util
import json
import os
import re
import sys
from pathlib import Path
from types import ModuleType
from typing import Any, Dict, List, Optional, Tuple

import yaml

REPO_ROOT = Path(__file__).resolve().parent.parent
PUBLISH_DIR = Path(__file__).resolve().parent
CBL_PORTAL_URL = "https://www.cblservicos.org.br/servicos/"
CBL_SIGNIN_URL = "https://www.cblservicos.org.br/SignIn?ReturnUrl=%2Fservicos%2F"
CBL_ISBN_UNICO_URL = "https://www.cblservicos.org.br/servicos/solicitar-isbn/isbn-unico/"
CBL_CART_URL = "https://www.cblservicos.org.br/servicos/carrinho/"
CBL_MY_BOOKS_URL = "https://www.cblservicos.org.br/servicos/meus-livros/"
DEFAULT_CBL_BILLING_ENTITY = "Editora Companhia de Jesus"
CBL_PROFILE_DIR = PUBLISH_DIR / ".playwright_profile" / "cbl"
CBL_MANIFESTS_DIR = PUBLISH_DIR / "cbl_manifests"
DEFAULT_ENV_PATH = PUBLISH_DIR / ".env.local"

if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from shared.book_config import load_book_config, resolve_book_dir, resolve_book_outputs  # noqa: E402

VALID_PUBLICATION_TYPES = ("Individual", "Coleção", "Série")
VALID_MEDIA_TYPES = ("Impresso", "E-book")
VALID_PARTICIPANT_ROLES = (
    "Autor",
    "Autor(a)",
    "Coautor",
    "Organizador",
    "Organizador(a)",
    "Tradutor",
    "Tradutor(a)",
    "Ilustrador",
    "Ilustrador(a)",
    "Prefaciador",
    "Coordenador",
    "Coordenador(a)",
    "Diagramador",
    "Diagramador(a)",
    "Capista",
    "Revisor",
    "Revisor(a)",
    "Editor",
    "Editor(a)",
)

DEFAULT_EDITORIAL_CREDITS = (
    {"nome": "Gabriel Pereira", "papel": "Diagramador", "pais": "Brasil"},
    {"nome": "Gabriel Pereira", "papel": "Capista", "pais": "Brasil"},
    {"nome": "Felipe Torres", "papel": "Revisor", "pais": "Brasil"},
)

LANGUAGE_MAP: Dict[str, str] = {
    "pt-br": "Português",
    "pt": "Português",
    "portugues": "Português",
    "português": "Português",
    "en": "Inglês",
    "en-us": "Inglês",
    "ingles": "Inglês",
    "inglês": "Inglês",
    "es": "Espanhol",
    "espanhol": "Espanhol",
    "la": "Latim",
    "latim": "Latim",
    "fr": "Francês",
    "frances": "Francês",
    "francês": "Francês",
    "it": "Italiano",
    "italiano": "Italiano",
}

BINDING_MAP: Dict[str, str] = {
    "brochura": "Brochura",
    "capadura": "Capa dura",
    "capa_dura": "Capa dura",
    "capa dura": "Capa dura",
    "grampo": "Grampo",
    "espiral": "Espiral",
}

SELO_TO_CBL_TITULAR: Dict[str, str] = {
    "ilios": "Ílios",
    "coala": "Edições Coala",
    "cia_de_jesus": "Editora Companhia de Jesus",
    "agora": "Editora Companhia de Jesus",
}

SELO_TO_CBL_PUBLICO: Dict[str, str] = {
    "coala": "Infantil",
    "agora": "Infantojuvenil",
    "ilios": "Adulto",
    "cia_de_jesus": "Adulto",
}

ISBN_PREFIX_TO_SELO: Dict[str, str] = {
    "9786580303": "Cia de Jesus",
    "9786599864": "Cia de Jesus",
    "9786599037": "Cia de Jesus",
    "9786583247": "Coala",
    "9786598353": "Coala",
    "9786598810": "Eldoria",
    "9786599783": "Ílios",
    "9786598531": "Terceiros",
}

SELO_DISPLAY_ORDER: Dict[str, int] = {
    "Cia de Jesus": 0,
    "Coala": 1,
    "Ílios": 2,
    "Ágora": 3,
    "Eldoria": 4,
    "Terceiros": 5,
    "Outros": 6,
}


def normalize_selo_label(raw: str | None) -> str:
    """Normaliza nome de selo editorial para rótulo canônico de exibição."""
    txt = str(raw or "").strip()
    if not txt:
        return "Outros"
    key = txt.lower().replace("-", " ").replace("_", " ").strip()
    if key in ("ilios", "ílios", "edicoes ilios", "edições ílios"):
        return "Ílios"
    if key in ("coala", "edicoes coala", "edições coala"):
        return "Coala"
    if key in ("agora", "ágora", "edicoes agora", "edições ágora"):
        return "Ágora"
    if key in ("eldoria", "as cronicas de eldoria", "as crônicas de eldoria"):
        return "Eldoria"
    if key in ("terceiros",):
        return "Terceiros"
    if key in ("cia de jesus", "cia jesus", "companhia de jesus", "editora companhia de jesus"):
        return "Cia de Jesus"
    return txt.title()


def _parse_format_cm_to_mm(raw_fmt: Any) -> Tuple[float, float]:
    """Converte string de formato em cm (ex.: '14.0x21.0' ou '12,5x18') para (largura_mm, altura_mm)."""
    txt = str(raw_fmt or "").lower().replace(",", ".").replace("×", "x")
    m = re.search(r"(\d+(?:\.\d+)?)\s*x\s*(\d+(?:\.\d+)?)", txt)
    if not m:
        return 140.0, 210.0
    w_val = float(m.group(1))
    h_val = float(m.group(2))
    # Se já vier em mm (ex.: 140x210), mantém; se vier em cm (<= 50), multiplica por 10
    if w_val <= 50.0 and h_val <= 50.0:
        return round(w_val * 10.0, 1), round(h_val * 10.0, 1)
    return round(w_val, 1), round(h_val, 1)


def is_placeholder_isbn(isbn: str | None) -> bool:
    """Retorna True se o ISBN for vazio, placeholder 9780000000000 ou apenas zeros."""
    digits = re.sub(r"[^0-9]", "", str(isbn or ""))
    if not digits:
        return True
    if digits == "9780000000000":
        return True
    return set(digits) == {"0"}


def _load_barcode_generator() -> ModuleType:
    """Carrega 4-cover/barcode_generator.py sem poluir sys.path."""
    module_path = REPO_ROOT / "4-cover" / "barcode_generator.py"
    spec = importlib.util.spec_from_file_location("cover_barcode_generator", module_path)
    if spec is None or spec.loader is None:
        raise ImportError(f"Não foi possível carregar {module_path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _map_language(raw_lang: str | None) -> str:
    key = str(raw_lang or "").strip().lower()
    return LANGUAGE_MAP.get(key, str(raw_lang or "Português").strip() or "Português")


def _map_binding(raw_binding: str | None) -> str:
    key = str(raw_binding or "").strip().lower()
    return BINDING_MAP.get(key, "Brochura")


def _count_pdf_pages_safe(pdf_path: Path) -> Optional[int]:
    if not pdf_path.is_file():
        return None
    try:
        from pypdf import PdfReader

        return len(PdfReader(str(pdf_path)).pages)
    except Exception:
        pass
    try:
        import fitz

        with fitz.open(str(pdf_path)) as doc:
            return len(doc)
    except Exception:
        return None


def _find_book_pdf_for_pages(repo_root: Path, slug: str) -> Optional[Path]:
    pdf_dir = repo_root / "outputs" / slug / "pdf"
    if not pdf_dir.is_dir():
        return None
    for candidate_name in (f"{slug}_impressao.pdf", f"{slug}_digital.pdf"):
        candidate = pdf_dir / candidate_name
        if candidate.is_file():
            return candidate
    pdfs = sorted(pdf_dir.glob("*.pdf"))
    return pdfs[0] if pdfs else None


def _strip_html_tags(raw: str) -> str:
    text = re.sub(r"<[^>]+>", " ", raw or "")
    text = html.unescape(text)
    text = re.sub(r"\s+", " ", text).strip()
    return re.sub(r"\s+([,.;:!?])", r"\1", text)


def extract_synopsis_from_book(book_dir: Path, cfg_sinopse: str = "") -> Tuple[str, str]:
    """Extrai sinopse do book_config, da contracapa HTML (.back-copy/.back-cover) ou do manuscrito."""
    direct = str(cfg_sinopse or "").strip()
    if direct:
        return direct, "config"

    for html_path in sorted(book_dir.glob("capa*.html")):
        content = html_path.read_text(encoding="utf-8", errors="ignore")
        block_match = re.search(
            r'class=["\'][^"\']*\bback-copy\b[^"\']*["\'][^>]*>(.*?)</div>',
            content,
            re.IGNORECASE | re.DOTALL,
        )
        if not block_match:
            block_match = re.search(
                r'class=["\'][^"\']*\bback-cover\b[^"\']*["\'][^>]*>(.*?)</section>',
                content,
                re.IGNORECASE | re.DOTALL,
            )
        if block_match:
            block_html = block_match.group(1)
            paragraphs = [
                _strip_html_tags(p)
                for p in re.findall(r"<p[^>]*>(.*?)</p>", block_html, re.IGNORECASE | re.DOTALL)
            ]
            paragraphs = [p for p in paragraphs if len(p) >= 15]
            if paragraphs:
                return "\n\n".join(paragraphs), "contracapa_html"
            cleaned = _strip_html_tags(block_html)
            if len(cleaned) >= 30:
                return cleaned, "contracapa_html"

    for md_name in ("texto_revisado.md", "texto_original.md"):
        md_path = book_dir / md_name
        if not md_path.is_file():
            continue
        raw_md = md_path.read_text(encoding="utf-8", errors="ignore")
        if raw_md.startswith("---"):
            parts = raw_md.split("---", 2)
            if len(parts) >= 3:
                raw_md = parts[2]
        paras: List[str] = []
        for chunk in re.split(r"\n\s*\n", raw_md):
            line = chunk.strip()
            if not line or line.startswith(("#", ">", "-", "*", "1.", "```")):
                continue
            cleaned = re.sub(r"[*_`]+", "", line)
            cleaned = re.sub(r"\s+", " ", cleaned).strip()
            if len(cleaned) >= 40:
                paras.append(cleaned)
            if len(paras) >= 3:
                break
        if paras:
            joined = "\n\n".join(paras)
            if len(joined) > 600:
                cut = joined[:600]
                last_dot = cut.rfind(".")
                joined = cut[: last_dot + 1] if last_dot > 200 else cut.rstrip() + "..."
            return joined, "manuscrito"

    return "", "vazia"


def _build_default_participantes(autor: str) -> List[Dict[str, str]]:
    participantes: List[Dict[str, str]] = [{"nome": autor, "papel": "Autor", "pais": "Brasil"}]
    seen = {(autor.strip().lower(), "autor")}
    for credit in DEFAULT_EDITORIAL_CREDITS:
        key = (credit["nome"].strip().lower(), credit["papel"].strip().lower())
        if key not in seen:
            seen.add(key)
            participantes.append(dict(credit))
    return participantes


def build_cbl_manifest_from_book(
    book_dir: str | Path,
    *,
    repo_root: Path = REPO_ROOT,
    media_type: str = "Impresso",
    edition: int = 1,
    pages: int | None = None,
    titular: str | None = None,
) -> Dict[str, Any]:
    """Monta manifesto YAML estruturado para solicitação de ISBN na CBL (sem código de barras)."""
    resolved_dir = resolve_book_dir(repo_root, str(book_dir))
    if not resolved_dir.exists():
        raise FileNotFoundError(f"Diretório do livro não encontrado: {resolved_dir}")

    cfg = load_book_config(resolved_dir)
    if pages is None:
        pdf_candidate = _find_book_pdf_for_pages(repo_root, cfg.slug)
        if pdf_candidate is not None:
            pages = _count_pdf_pages_safe(pdf_candidate)

    width_mm, height_mm = cfg.trim_size_mm
    isbn_atual = "" if is_placeholder_isbn(cfg.isbn) else re.sub(r"[^0-9Xx]", "", cfg.isbn)

    try:
        book_dir_str = str(resolved_dir.relative_to(repo_root))
    except ValueError:
        book_dir_str = str(resolved_dir)

    selo_key = str(cfg.cover.selo or "").strip().lower().replace("-", "_").replace(" ", "_")
    resolved_titular = (
        titular
        or SELO_TO_CBL_TITULAR.get(selo_key)
        or cfg.editora
        or "Editora Companhia de Jesus"
    ).strip()
    publico_alvo = SELO_TO_CBL_PUBLICO.get(selo_key, "Geral")
    raw_cidade = str(cfg.cidade or "").strip()
    uf_match = re.search(r",\s*([A-Z]{2})\s*$", raw_cidade)
    uf = uf_match.group(1) if uf_match else "SP"
    cidade = re.sub(r",\s*[A-Z]{2}\s*$", "", raw_cidade).strip() or "São Paulo"
    palavras_chave = [cfg.genero.strip()] if str(cfg.genero or "").strip() else []
    sinopse_txt, sinopse_origem = extract_synopsis_from_book(resolved_dir, cfg.sinopse)

    return {
        "status": "draft",
        "slug": cfg.slug,
        "book_dir": book_dir_str,
        "titular": resolved_titular,
        "selo": cfg.cover.selo,
        "titulo": cfg.titulo,
        "subtitulo": cfg.subtitulo,
        "tipo_obra": "Individual",
        "colecao_serie_nome": "",
        "volume": "",
        "edicao": int(edition),
        "ano_publicacao": int(cfg.ano),
        "idioma": _map_language(cfg.idioma),
        "formato_suporte": media_type,
        "acabamento": _map_binding(cfg.cover.binding) if media_type == "Impresso" else "",
        "dimensoes_mm": {"largura": float(width_mm), "altura": float(height_mm)},
        "paginas": int(pages) if pages is not None else None,
        "participantes": _build_default_participantes(cfg.autor),
        "cidade": cidade,
        "uf": uf,
        "publico_alvo": publico_alvo,
        "assunto": cfg.genero,
        "palavras_chave": palavras_chave,
        "cdd": cfg.cdd,
        "faixa_etaria": cfg.faixa_etaria,
        "sinopse": sinopse_txt,
        "sinopse_origem": sinopse_origem,
        "servicos": {
            "isbn": True,
            "codigo_de_barras": False,
            "ficha_catalografica": False,
        },
        "isbn_atribuido": isbn_atual,
        "barcode_svg": "",
    }


def init_cbl_manifest(
    book_dir: str | Path,
    *,
    output_path: Path | None = None,
    repo_root: Path = REPO_ROOT,
    media_type: str = "Impresso",
    edition: int = 1,
    pages: int | None = None,
    titular: str | None = None,
) -> Path:
    """Gera e grava o manifesto YAML da CBL em `cbl_manifests/<slug>.yaml` ou caminho informado."""
    manifest = build_cbl_manifest_from_book(
        book_dir,
        repo_root=repo_root,
        media_type=media_type,
        edition=edition,
        pages=pages,
        titular=titular,
    )
    target = output_path or (CBL_MANIFESTS_DIR / f"{manifest['slug']}.yaml")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(
        yaml.safe_dump(manifest, allow_unicode=True, sort_keys=False, indent=2),
        encoding="utf-8",
    )
    return target


def validate_cbl_manifest(manifest: Dict[str, Any]) -> List[str]:
    """Valida manifesto CBL antes de preencher formulário, bloqueando contratação de barcode."""
    errors: List[str] = []

    for field in ("titular", "titulo", "idioma"):
        if not str(manifest.get(field) or "").strip():
            errors.append(f"Campo obrigatório ausente ou vazio: '{field}'.")

    if str(manifest.get("titulo") or "").strip() == "Sem Título":
        errors.append("Título inválido ('Sem Título'). Preencha o título real da obra.")

    tipo_obra = str(manifest.get("tipo_obra") or "").strip()
    if tipo_obra not in VALID_PUBLICATION_TYPES:
        errors.append(
            f"tipo_obra '{tipo_obra}' inválido. Use um de: {', '.join(VALID_PUBLICATION_TYPES)}."
        )
    elif tipo_obra in ("Coleção", "Série") and not str(manifest.get("colecao_serie_nome") or "").strip():
        errors.append(f"colecao_serie_nome é obrigatório quando tipo_obra é '{tipo_obra}'.")

    formato = str(manifest.get("formato_suporte") or "").strip()
    if formato not in VALID_MEDIA_TYPES:
        errors.append(
            f"formato_suporte '{formato}' inválido. Use um de: {', '.join(VALID_MEDIA_TYPES)}."
        )
    elif formato == "Impresso":
        paginas = manifest.get("paginas")
        if not isinstance(paginas, int) or isinstance(paginas, bool) or paginas < 1:
            errors.append(
                "paginas deve ser um inteiro >= 1 para obras impressas (gere o PDF ou informe --pages no init-cbl-manifest)."
            )

    edicao = manifest.get("edicao")
    if not isinstance(edicao, int) or isinstance(edicao, bool) or edicao < 1:
        errors.append("edicao deve ser um inteiro >= 1.")

    ano = manifest.get("ano_publicacao")
    if not isinstance(ano, int) or isinstance(ano, bool) or not (1900 <= ano <= 2100):
        errors.append("ano_publicacao deve ser um inteiro entre 1900 e 2100.")

    participantes = manifest.get("participantes")
    if not isinstance(participantes, list) or not participantes:
        errors.append("participantes deve conter ao menos 1 autor/colaborador.")
    else:
        for idx, item in enumerate(participantes, start=1):
            if not isinstance(item, dict):
                errors.append(f"participantes[{idx}] deve ser um objeto com 'nome' e 'papel'.")
                continue
            nome = str(item.get("nome") or "").strip()
            papel = str(item.get("papel") or "").strip()
            if not nome or nome == "Autor Desconhecido":
                errors.append(f"participantes[{idx}].nome inválido ou vazio.")
            if papel not in VALID_PARTICIPANT_ROLES:
                errors.append(
                    f"participantes[{idx}].papel '{papel}' inválido. Use um de: {', '.join(VALID_PARTICIPANT_ROLES)}."
                )

    servicos = manifest.get("servicos")
    if not isinstance(servicos, dict):
        errors.append("Bloco 'servicos' ausente no manifesto.")
    else:
        if servicos.get("isbn") is not True:
            errors.append("servicos.isbn deve ser true.")
        if servicos.get("codigo_de_barras") is not False:
            errors.append(
                "servicos.codigo_de_barras deve ser false — o código de barras será gerado localmente via apply-isbn."
            )
        if servicos.get("ficha_catalografica") is not False:
            errors.append("servicos.ficha_catalografica deve ser false.")

    isbn_atribuido = str(manifest.get("isbn_atribuido") or "").strip()
    if isbn_atribuido and not is_placeholder_isbn(isbn_atribuido):
        errors.append(
            f"Obra já possui isbn_atribuido ({isbn_atribuido}). Remova ou use apply-isbn para evitar cadastro duplicado."
        )

    return errors


def compute_cbl_manifest_hash(plan: Dict[str, Any]) -> str:
    """Calcula hash SHA-256 curto (12 hex) determinístico do relatório CBL para aprovação."""
    canonical = {
        "titular": plan.get("titular") or "",
        "titulo": plan.get("titulo") or "",
        "subtitulo": plan.get("subtitulo") or "",
        "tipo_obra": plan.get("tipo_obra") or "",
        "formato_suporte": plan.get("formato_suporte") or "",
        "veiculacao": plan.get("veiculacao") or "",
        "edicao": plan.get("edicao"),
        "ano_publicacao": plan.get("ano_publicacao"),
        "idioma": plan.get("idioma") or "",
        "largura_mm": plan.get("largura_mm"),
        "altura_mm": plan.get("altura_mm"),
        "paginas": plan.get("paginas"),
        "cidade": plan.get("cidade") or "",
        "uf": plan.get("uf") or "",
        "publico_alvo": plan.get("publico_alvo") or "",
        "assunto": plan.get("assunto") or "",
        "cdd": plan.get("cdd") or "",
        "palavras_chave": list(plan.get("palavras_chave") or []),
        "participantes": list(plan.get("participantes") or []),
        "sinopse": plan.get("sinopse") or "",
        "servicos": dict(plan.get("servicos") or {}),
    }
    raw = json.dumps(canonical, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:12]


def _format_dimensoes_cm(largura_mm: Any, altura_mm: Any) -> str:
    try:
        w = float(largura_mm)
        h = float(altura_mm)
        if w > 0 and h > 0:
            return f"{_format_cm(w)} x {_format_cm(h)} cm"
    except (TypeError, ValueError):
        pass
    return ""


def build_cbl_report_markdown(plan: Dict[str, Any], warnings: List[str] | None = None) -> str:
    """Formata relatório legível do registro CBL para conferência antes da aprovação."""
    parts = plan.get("participantes") or []
    parts_txt = ", ".join(
        f"{p.get('nome')} ({p.get('papel') or p.get('funcao') or '—'})" for p in parts
    ) or "—"
    kws = ", ".join(str(k) for k in (plan.get("palavras_chave") or [])) or "—"
    serv = plan.get("servicos") or {}
    lines = [
        f"### Relatório CBL · {plan.get('titulo') or 'Sem título'}",
        f"- **Hash de aprovação:** `{plan.get('manifest_hash')}`",
        f"- **Titular:** {plan.get('titular') or '—'}",
        f"- **Subtítulo:** {plan.get('subtitulo') or '—'}",
        f"- **Tipo / Suporte / Veiculação:** {plan.get('tipo_obra')} / {plan.get('formato_suporte')} / {plan.get('veiculacao')}",
        f"- **Dimensões / Páginas:** {plan.get('dimensoes_cm') or '—'} · {plan.get('paginas') or '—'} págs.",
        f"- **Edição / Ano / Local:** {plan.get('edicao')}ª ed. ({plan.get('ano_publicacao')}) · {plan.get('cidade')}/{plan.get('uf')}",
        f"- **Idioma / Público-alvo:** {plan.get('idioma')} · {plan.get('publico_alvo') or '—'}",
        f"- **Assunto / CDD:** {plan.get('assunto') or '—'} ({plan.get('cdd') or 'sem CDD'})",
        f"- **Palavras-chave:** {kws}",
        f"- **Participantes:** {parts_txt}",
        (
            "- **Serviços:** "
            f"ISBN={'Sim' if serv.get('isbn', True) else 'Não'} | "
            f"Código de Barras={'Sim' if serv.get('codigo_de_barras') else 'Não'} | "
            f"Ficha={'Sim' if serv.get('ficha_catalografica') else 'Não'}"
        ),
        f"- **Sinopse ({plan.get('sinopse_fonte') or 'auto'}):** {plan.get('sinopse') or '—'}",
    ]
    if warnings:
        lines.append("- **Avisos:** " + " | ".join(warnings))
    return "\n".join(lines)


def build_cbl_submission_plan(manifest: Dict[str, Any]) -> Dict[str, Any]:
    """Gera plano estruturado de submissão na CBL com todos os dados para conferência."""
    servicos = manifest.get("servicos") or {}
    dim = manifest.get("dimensoes_mm") if isinstance(manifest.get("dimensoes_mm"), dict) else {}
    largura_mm = dim.get("largura") if dim.get("largura") is not None else manifest.get("largura_mm")
    altura_mm = dim.get("altura") if dim.get("altura") is not None else manifest.get("altura_mm")
    sinopse_fonte = manifest.get("sinopse_origem") or manifest.get("sinopse_fonte") or ""
    plan: Dict[str, Any] = {
        "portal_url": CBL_PORTAL_URL,
        "titular": manifest.get("titular"),
        "titulo": manifest.get("titulo"),
        "subtitulo": manifest.get("subtitulo") or "",
        "tipo_obra": manifest.get("tipo_obra"),
        "formato_suporte": manifest.get("formato_suporte"),
        "veiculacao": manifest.get("veiculacao") or manifest.get("media_type") or "Físico",
        "edicao": manifest.get("edicao"),
        "ano_publicacao": manifest.get("ano_publicacao"),
        "idioma": manifest.get("idioma"),
        "largura_mm": largura_mm,
        "altura_mm": altura_mm,
        "dimensoes_cm": _format_dimensoes_cm(largura_mm, altura_mm),
        "paginas": manifest.get("paginas"),
        "cidade": manifest.get("cidade") or "",
        "uf": manifest.get("uf") or "",
        "publico_alvo": manifest.get("publico_alvo") or "",
        "assunto": manifest.get("assunto") or "",
        "cdd": manifest.get("cdd") or "",
        "palavras_chave": list(manifest.get("palavras_chave") or []),
        "participantes": manifest.get("participantes") or [],
        "sinopse": manifest.get("sinopse") or "",
        "sinopse_fonte": sinopse_fonte,
        "servicos": {
            "isbn": bool(servicos.get("isbn", True)),
            "codigo_de_barras": bool(servicos.get("codigo_de_barras", False)),
            "ficha_catalografica": bool(servicos.get("ficha_catalografica", False)),
        },
        "stop_before_payment": True,
    }
    plan["manifest_hash"] = compute_cbl_manifest_hash(plan)
    return plan


def _configure_playwright_path(browsers_dir: Path | None) -> None:
    if browsers_dir and browsers_dir.is_dir() and "PLAYWRIGHT_BROWSERS_PATH" not in os.environ:
        os.environ["PLAYWRIGHT_BROWSERS_PATH"] = str(browsers_dir)


def _is_cbl_login_screen(page: Any) -> bool:
    url_lower = (page.url or "").lower()
    if any(tok in url_lower for tok in ("/login", "/signin", "entrar")):
        return True
    try:
        if page.locator('input[type="password"], #submit-signin-local').count() > 0:
            return True
    except Exception:
        pass
    return False


def load_cbl_credentials(env_path: Path = DEFAULT_ENV_PATH) -> Optional[Tuple[str, str]]:
    """Lê CBL_EMAIL e CBL_PASSWORD do .env.local (ou ambiente); retorna None se ausente."""
    values: Dict[str, str] = {}
    if env_path.is_file():
        for raw_line in env_path.read_text(encoding="utf-8").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, val = line.split("=", 1)
            values[key.strip()] = val.strip().strip('"').strip("'")

    email = (values.get("CBL_EMAIL") or os.environ.get("CBL_EMAIL", "")).strip()
    pwd = (values.get("CBL_PASSWORD") or os.environ.get("CBL_PASSWORD", "")).strip()
    if not email or not pwd:
        return None
    return email, pwd


def login_cbl_session(page: Any, email: str, password: str) -> bool:
    """Autentica no Portal de Serviços da CBL usando #Email, #PasswordValue e #submit-signin-local."""
    page.goto(CBL_SIGNIN_URL, wait_until="domcontentloaded", timeout=30000)
    page.locator("#Email").fill(email)
    page.locator("#PasswordValue").fill(password)
    try:
        rem = page.locator("#RememberMe")
        if rem.count() > 0 and rem.is_visible() and not rem.is_checked():
            rem.check()
    except Exception:
        pass
    page.locator("#submit-signin-local").click()
    for _ in range(15):
        page.wait_for_timeout(1000)
        if not _is_cbl_login_screen(page):
            page.wait_for_timeout(1500)
            return True
    return not _is_cbl_login_screen(page)


def _ensure_cbl_authenticated(
    page: Any,
    *,
    env_path: Path = DEFAULT_ENV_PATH,
    headless: bool = True,
) -> bool:
    """Garante sessão autenticada na CBL (cookie salvo -> .env.local -> login manual se headed)."""
    page.goto(CBL_PORTAL_URL, wait_until="domcontentloaded", timeout=30000)
    page.wait_for_timeout(2000)
    if not _is_cbl_login_screen(page):
        return True

    creds = load_cbl_credentials(env_path)
    if creds is not None:
        if login_cbl_session(page, creds[0], creds[1]):
            return True

    if not headless:
        print("🔐 Sessão não persistida no navegador; faça login na janela aberta para continuar (aguardando até 5 min)...")
        for _ in range(300):
            page.wait_for_timeout(1000)
            if not _is_cbl_login_screen(page):
                page.wait_for_timeout(1500)
                return True

    return False


def inspect_cbl_portal(
    profile_dir: Path,
    output_path: Path,
    browsers_dir: Path | None = None,
    *,
    env_path: Path = DEFAULT_ENV_PATH,
    headless: bool = True,
) -> int:
    """Abre sessão na CBL e mapeia links, botões e campos do portal autenticado."""
    _configure_playwright_path(browsers_dir)
    from playwright.sync_api import sync_playwright

    profile_dir.mkdir(parents=True, exist_ok=True)
    xhr_urls: List[Dict[str, Any]] = []

    with sync_playwright() as p:
        ctx = p.chromium.launch_persistent_context(str(profile_dir), headless=headless)
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        page.on(
            "response",
            lambda r: xhr_urls.append({"status": r.status, "url": r.url})
            if ("api" in r.url.lower() or "json" in (r.headers.get("content-type") or "").lower())
            else None,
        )
        if not _ensure_cbl_authenticated(page, env_path=env_path, headless=headless):
            ctx.close()
            print(
                "❌ Sessão CBL não autenticada. Adicione CBL_EMAIL e CBL_PASSWORD em 6-publish/.env.local "
                "ou rode: ./venv/bin/python hub.py publish audit-cbl --headed"
            )
            return 1

        links = page.eval_on_selector_all(
            "a[href]",
            'els => els.map(e => ({text: (e.innerText || "").trim(), href: e.getAttribute("href")}))',
        )
        buttons = page.eval_on_selector_all(
            "button",
            'els => els.map(e => ({text: (e.innerText || "").trim(), type: e.getAttribute("type")}))',
        )
        inputs = page.eval_on_selector_all(
            "input, select, textarea",
            'els => els.map(e => ({tag: e.tagName.toLowerCase(), name: e.getAttribute("name"), id: e.getAttribute("id"), placeholder: e.getAttribute("placeholder"), type: e.getAttribute("type")}))',
        )
        payload = {
            "authenticated": True,
            "url": page.url,
            "title": page.title(),
            "links": links,
            "buttons": buttons,
            "inputs": inputs,
            "xhr": xhr_urls,
        }
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        ctx.close()

    print(f"✅ Portal CBL mapeado em {output_path} ({len(links)} links, {len(buttons)} botões)")
    return 0


def _try_fill_first(page: Any, selectors: List[str], value: str) -> bool:
    if not value:
        return False
    for sel in selectors:
        try:
            loc = page.locator(sel).first
            if loc.count() > 0 and loc.is_visible():
                loc.fill(value, timeout=5000)
                return True
        except Exception:
            continue
    return False


def _try_select_by_substring(page: Any, selector: str, target_text: str) -> bool:
    if not target_text:
        return False
    try:
        sel = page.locator(selector).first
        if sel.count() == 0:
            return False
        matched_val = sel.evaluate(
            """(el, needle) => {
                const n = needle.toLowerCase().trim();
                for (const opt of el.options) {
                    if ((opt.text || "").toLowerCase().includes(n) && opt.value) {
                        return opt.value;
                    }
                }
                return null;
            }""",
            target_text,
            timeout=5000,
        )
        if matched_val:
            sel.select_option(matched_val, timeout=5000)
            return True
    except Exception:
        pass
    return False


def _try_fill_react_select(page: Any, input_selector: str, value: str) -> bool:
    if not value:
        return False
    try:
        loc = page.locator(input_selector).first
        if loc.count() > 0 and loc.is_visible():
            loc.click()
            loc.fill(value)
            page.wait_for_timeout(400)
            loc.press("Enter")
            return True
    except Exception:
        pass
    return False


def _try_uncheck_addon(page: Any, keywords: List[str]) -> bool:
    """Garante que checkboxes opcionais (Código de Barras / Ficha Catalográfica) fiquem desmarcados."""
    for kw in keywords:
        try:
            loc = page.get_by_label(re.compile(kw, re.IGNORECASE)).first
            if loc.count() > 0 and loc.is_visible() and loc.is_checked(timeout=3000):
                loc.uncheck(timeout=3000)
                return True
        except Exception:
            continue
    return False


def _click_next_tab(page: Any) -> bool:
    """Avança para a próxima aba do wizard CBL clicando no botão visível 'Próximo'."""
    try:
        buttons = page.locator('button:has-text("Próximo")')
        for idx in range(buttons.count()):
            btn = buttons.nth(idx)
            if btn.is_visible():
                btn.click()
                page.wait_for_timeout(600)
                return True
    except Exception:
        pass
    return False


def _ensure_checkbox_unchecked(page: Any, selector: str) -> bool:
    """Garante que um checkbox específico esteja desmarcado."""
    try:
        loc = page.locator(selector).first
        if loc.count() > 0:
            if loc.is_checked():
                loc.uncheck()
            return not loc.is_checked()
    except Exception:
        pass
    return False


def _format_cm(mm_val: float) -> str:
    """Converte milímetros em centímetros formatados com vírgula (ex.: 125.0 -> '12,5', 180.0 -> '18')."""
    cm = float(mm_val) / 10.0
    text = f"{cm:.2f}".rstrip("0").rstrip(".")
    return text.replace(".", ",")


def _format_cm_dot(mm_val: float) -> str:
    """Converte milímetros em centímetros com ponto decimal para inputs type=number (ex.: 125.0 -> '12.5')."""
    return _format_cm(mm_val).replace(",", ".")


def _fill_cbl_dimensions(page: Any, largura_mm: float, altura_mm: float) -> bool:
    """Preenche largura e altura (em cm) na Aba 2 (Características) da CBL."""
    largura_comma = _format_cm(largura_mm)
    altura_comma = _format_cm(altura_mm)
    largura_dot = _format_cm_dot(largura_mm)
    altura_dot = _format_cm_dot(altura_mm)

    try:
        w_loc = page.locator('#controlled-tab-example-pane-2 input[name*="largura" i]').first
        h_loc = page.locator('#controlled-tab-example-pane-2 input[name*="altura" i]').first
        if w_loc.count() > 0 and h_loc.count() > 0 and w_loc.is_visible() and h_loc.is_visible():
            w_type = (w_loc.get_attribute("type") or "").lower()
            h_type = (h_loc.get_attribute("type") or "").lower()
            w_loc.fill(largura_dot if w_type == "number" else largura_comma)
            h_loc.fill(altura_dot if h_type == "number" else altura_comma)
            return True
    except Exception:
        pass

    try:
        filled = page.evaluate(
            """([wDot, hDot, wComma, hComma]) => {
                const pane = document.querySelector('#controlled-tab-example-pane-2');
                if (!pane) return false;
                const blocks = Array.from(pane.querySelectorAll('div, .form-group, .row'));
                const dimBlock = blocks.find(el => {
                    const txt = (el.innerText || '');
                    return txt.includes('Dimensão') && el.querySelectorAll('input').length === 2;
                });
                if (!dimBlock) return false;
                const inputs = Array.from(dimBlock.querySelectorAll('input'));
                if (inputs.length !== 2) return false;
                const setter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, 'value').set;
                inputs.forEach((inp, idx) => {
                    const isNum = (inp.type || '').toLowerCase() === 'number';
                    const primary = idx === 0 ? (isNum ? wDot : wComma) : (isNum ? hDot : hComma);
                    const alt = idx === 0 ? (isNum ? wComma : wDot) : (isNum ? hComma : hDot);
                    setter.call(inp, primary);
                    if (!inp.value && alt !== primary) {
                        setter.call(inp, alt);
                    }
                    inp.dispatchEvent(new Event('input', { bubbles: true }));
                    inp.dispatchEvent(new Event('change', { bubbles: true }));
                });
                return inputs.every(inp => String(inp.value || '').trim().length > 0);
            }""",
            [largura_dot, altura_dot, largura_comma, altura_comma],
        )
        return bool(filled)
    except Exception:
        return False


_PIX_EMV_RE = re.compile(r"000201[A-Za-z0-9\-\.\*\/\+:@_, \$%&=]{20,}?6304[0-9A-Fa-f]{4}")
_BRL_AMOUNT_RE = re.compile(r"R\$\s*\d{1,3}(?:\.\d{3})*,\d{2}")
_ORDER_NUM_RE = re.compile(r"(?:pedido|solicita[çc][ãa]o|n[º°])\s*[:#]?\s*([A-Z0-9\-]{4,20})", re.I)


def _extract_pix_payload_from_text(text: str) -> Optional[str]:
    """Extrai código PIX Copia e Cola (EMVCo BR Code) de texto ou campos da página."""
    if not text:
        return None
    for candidate in (text, re.sub(r"[\r\n]+", "", text)):
        match = _PIX_EMV_RE.search(candidate)
        if match:
            code = match.group(0).strip()
            if len(code) >= 40:
                return code
    return None


def _extract_brl_amount_from_text(text: str) -> Optional[str]:
    if not text:
        return None
    match = _BRL_AMOUNT_RE.search(text)
    return match.group(0).strip() if match else None


def _has_captcha_on_page(page: Any) -> bool:
    """Detecta desafio CAPTCHA visível e interativo fora do rodapé/newsletter, sem tentar burlar."""
    try:
        found = page.evaluate(
            """() => {
                const sels = 'iframe[src*="recaptcha/api2/anchor"], iframe[src*="recaptcha/api2/bframe"], iframe[src*="hcaptcha.com"], iframe[src*="challenges.cloudflare.com/turnstile"], .g-recaptcha, .h-captcha';
                for (const el of document.querySelectorAll(sels)) {
                    if (el.closest('footer, .footer, #footer, .newsletter')) continue;
                    const src = el.getAttribute('src') || '';
                    if (src.includes('size=invisible')) continue;
                    const cs = getComputedStyle(el);
                    if (cs.display === 'none' || cs.visibility === 'hidden' || parseFloat(cs.opacity || '1') === 0) continue;
                    const r = el.getBoundingClientRect();
                    if (r.width <= 20 || r.height <= 20 || r.bottom < 0 || r.top < -100) continue;
                    return true;
                }
                return false;
            }"""
        )
        if found:
            return True
    except Exception:
        pass
    try:
        body_text = page.evaluate(
            """() => {
                const clone = document.body.cloneNode(true);
                clone.querySelectorAll('footer, .footer, #footer, .newsletter').forEach(n => n.remove());
                return clone.innerText || '';
            }"""
        )
        if re.search(r"não sou um robô|verify you are human|selecione todas as imagens", str(body_text), re.I):
            return True
    except Exception:
        pass
    return False


def _collect_cbl_warnings(manifest: Dict[str, Any]) -> List[str]:
    warnings: List[str] = []
    if not str(manifest.get("sinopse") or "").strip():
        warnings.append("Sinopse vazia.")
    if not str(manifest.get("assunto") or "").strip() and not str(manifest.get("cdd") or "").strip():
        warnings.append("Assunto/CDD não preenchido.")
    if not (manifest.get("palavras_chave") or []):
        warnings.append("Palavras-chave vazias.")
    if not manifest.get("paginas"):
        warnings.append("Número de páginas não identificado.")
    return warnings


def _select_cart_billing_entity(page: Any, billing_entity: str) -> bool:
    """Seleciona 'Faturar pedido para' (Responsável pela Fatura) no carrinho da CBL."""
    if not billing_entity:
        return False
    try:
        placeholder = page.get_by_text("Responsável pela Fatura", exact=False).first
        if placeholder.count() > 0 and placeholder.is_visible():
            placeholder.click(timeout=5000)
            page.wait_for_timeout(400)
            react_inp = page.locator('input[id*="react-select"]:visible').first
            if react_inp.count() > 0:
                react_inp.fill(billing_entity, timeout=3000)
                page.wait_for_timeout(300)
            opt = page.locator('[class*="option"], [role="option"], li').filter(
                has_text=re.compile(re.escape(billing_entity), re.I)
            ).first
            if opt.count() > 0 and opt.is_visible():
                opt.click(timeout=3000)
            elif react_inp.count() > 0:
                react_inp.press("Enter")
            page.wait_for_timeout(300)
    except Exception:
        pass

    try:
        body_txt = page.locator("body").inner_text(timeout=2000)
        if billing_entity.lower() in body_txt.lower():
            return True
    except Exception:
        pass

    if _try_select_by_substring(page, "select", billing_entity):
        try:
            body_txt = page.locator("body").inner_text(timeout=2000)
            return billing_entity.lower() in body_txt.lower()
        except Exception:
            return True
    return False


def _submit_and_capture_pix(
    page: Any,
    reports_dir: Path,
    slug: str,
    billing_entity: str = DEFAULT_CBL_BILLING_ENTITY,
) -> Dict[str, Any]:
    """Aceita o termo, envia uma única vez e tenta capturar o PIX / QR Code na CBL."""
    checkout_shot = reports_dir / f"cbl_pix_checkout_{slug}.png"
    pix_qr_path = reports_dir / f"cbl_pix_qr_{slug}.png"

    _ensure_checkbox_unchecked(page, 'input[name="solicitadoCodigoBarras"]')
    _ensure_checkbox_unchecked(page, 'input[name="solicitadoFicha"]')

    term_checked = False
    for sel in ('input[name="termoAceito"]', 'input[id*="termo" i]', 'input[type="checkbox"]'):
        try:
            loc = page.locator(sel).first
            if loc.count() > 0 and loc.is_visible():
                if not loc.is_checked():
                    loc.check()
                term_checked = loc.is_checked()
                if term_checked:
                    break
        except Exception:
            continue

    if not term_checked:
        page.screenshot(path=str(checkout_shot), full_page=True)
        return {
            "status": "needs_manual_checkout",
            "reason": "Checkbox de termo de responsabilidade não encontrado.",
            "pix_copia_e_cola": None,
            "pix_qr_base64": None,
            "pix_qr_path": None,
            "order_number": None,
            "amount": None,
            "payment_url": page.url,
            "checkout_screenshot": str(checkout_shot),
        }

    if _has_captcha_on_page(page):
        page.screenshot(path=str(checkout_shot), full_page=True)
        return {
            "status": "needs_manual_checkout",
            "reason": "CAPTCHA detectado antes do envio.",
            "pix_copia_e_cola": None,
            "pix_qr_base64": None,
            "pix_qr_path": None,
            "order_number": None,
            "amount": None,
            "payment_url": page.url,
            "checkout_screenshot": str(checkout_shot),
        }

    send_btn = None
    for sel in ('button:has-text("Enviar")', 'button[type="submit"]:has-text("Enviar")'):
        try:
            loc = page.locator(sel).first
            if loc.count() > 0 and loc.is_visible():
                send_btn = loc
                break
        except Exception:
            continue

    if send_btn is None:
        page.screenshot(path=str(checkout_shot), full_page=True)
        return {
            "status": "needs_manual_checkout",
            "reason": "Botão Enviar não localizado na aba final.",
            "pix_copia_e_cola": None,
            "pix_qr_base64": None,
            "pix_qr_path": None,
            "order_number": None,
            "amount": None,
            "payment_url": page.url,
            "checkout_screenshot": str(checkout_shot),
        }

    initial_url = page.url
    send_btn.click()  # Clique único: nunca reenviar para evitar duplicidade na CBL

    # A CBL abre um modal "Confirmação da Solicitação de ISBN" com o botão "Confirmar e enviar"
    confirm_clicked = False
    for _ in range(10):
        page.wait_for_timeout(800)
        try:
            confirm_btn = page.locator(
                'button:has-text("Confirmar e enviar"), .modal button:has-text("Confirmar")'
            ).first
            if confirm_btn.count() > 0 and confirm_btn.is_visible():
                confirm_shot = reports_dir / f"cbl_confirm_modal_{slug}.png"
                page.screenshot(path=str(confirm_shot), full_page=True)
                confirm_btn.click()  # Clique único: nunca reenviar para evitar duplicidade
                confirm_clicked = True
                break
        except Exception:
            continue

    # Aguarda o envio ("Enviando...") concluir por até 60s
    for _ in range(60):
        page.wait_for_timeout(1000)
        if _has_captcha_on_page(page):
            page.screenshot(path=str(checkout_shot), full_page=True)
            return {
                "status": "needs_manual_checkout",
                "reason": "CAPTCHA detectado após confirmar envio.",
                "pix_copia_e_cola": None,
                "pix_qr_base64": None,
                "pix_qr_path": None,
                "order_number": None,
                "amount": None,
                "payment_url": page.url,
                "checkout_screenshot": str(checkout_shot),
            }
        if "/carrinho" in page.url or "/pagamentos" in page.url:
            break
        try:
            sending_vis = page.get_by_text("Enviando...", exact=False).first.is_visible()
        except Exception:
            sending_vis = False
        try:
            modal_vis = page.get_by_text("Confirmação da Solicitação de ISBN", exact=False).first.is_visible()
        except Exception:
            modal_vis = False
        if confirm_clicked and not sending_vis and not modal_vis:
            break

    # Navega para o carrinho se ainda não estiver no carrinho nem no pagamento
    if "/pagamentos/visualizar" not in page.url and "/carrinho" not in page.url:
        page.goto(CBL_CART_URL, wait_until="domcontentloaded", timeout=30000)

    # Tela 1 — Carrinho (/servicos/carrinho/): selecionar Faturar pedido para + Confirmar Pedido
    if "/carrinho" in page.url:
        for _ in range(20):
            page.wait_for_timeout(1000)
            try:
                if "Obtendo carrinho" not in page.locator("body").inner_text(timeout=1500):
                    break
            except Exception:
                pass
        try:
            cookie_btn = page.locator('button:has-text("Aceitar Cookies")').first
            if cookie_btn.count() > 0 and cookie_btn.is_visible():
                cookie_btn.click(timeout=2000)
        except Exception:
            pass

        if not _select_cart_billing_entity(page, billing_entity):
            page.screenshot(path=str(checkout_shot), full_page=True)
            return {
                "status": "needs_manual_checkout",
                "reason": f"Item adicionado ao carrinho, mas não foi possível selecionar 'Faturar pedido para: {billing_entity}'.",
                "pix_copia_e_cola": None,
                "pix_qr_base64": None,
                "pix_qr_path": None,
                "order_number": None,
                "amount": None,
                "payment_url": CBL_CART_URL,
                "checkout_screenshot": str(checkout_shot),
            }

        page.wait_for_timeout(500)
        confirm_order_btn = page.locator('button:has-text("Confirmar Pedido")').first
        if confirm_order_btn.count() == 0 or not confirm_order_btn.is_visible() or not confirm_order_btn.is_enabled():
            page.screenshot(path=str(checkout_shot), full_page=True)
            return {
                "status": "needs_manual_checkout",
                "reason": "Botão 'Confirmar Pedido' não disponível no carrinho.",
                "pix_copia_e_cola": None,
                "pix_qr_base64": None,
                "pix_qr_path": None,
                "order_number": None,
                "amount": None,
                "payment_url": CBL_CART_URL,
                "checkout_screenshot": str(checkout_shot),
            }

        confirm_order_btn.click()  # Clique único para gerar o pedido
        for _ in range(35):
            page.wait_for_timeout(1000)
            if "/pagamentos/visualizar" in page.url:
                break
            try:
                if "Finalizar pagamento" in page.locator("body").inner_text(timeout=1500):
                    break
            except Exception:
                pass

    if _has_captcha_on_page(page):
        page.screenshot(path=str(checkout_shot), full_page=True)
        return {
            "status": "needs_manual_checkout",
            "reason": "CAPTCHA detectado na tela de pagamento.",
            "pix_copia_e_cola": None,
            "pix_qr_base64": None,
            "pix_qr_path": None,
            "order_number": None,
            "amount": None,
            "payment_url": page.url,
            "checkout_screenshot": str(checkout_shot),
        }

    # Tela 2 — Finalizar pagamento: clicar no cartão "Pix" ("Pagamento instantâneo")
    pix_card_clicked = False
    for loc in (
        page.get_by_text("Pagamento instantâneo", exact=False).first,
        page.locator("div, button, label").filter(has_text=re.compile(r"^\s*Pix\s*$", re.I)).first,
    ):
        try:
            if loc.count() > 0 and loc.is_visible():
                loc.click(timeout=5000)
                pix_card_clicked = True
                break
        except Exception:
            continue

    if pix_card_clicked:
        for _ in range(12):
            page.wait_for_timeout(1000)
            try:
                gen_btn = page.locator('button:has-text("Gerar QR Code")').first
                if gen_btn.count() > 0 and gen_btn.is_visible():
                    break
                if _extract_pix_payload_from_text(page.locator("body").inner_text(timeout=1500)):
                    break
            except Exception:
                pass

    # Tela 3 — Clicar em "Gerar QR Code"
    try:
        gen_qr_btn = page.locator('button:has-text("Gerar QR Code")').first
        if gen_qr_btn.count() > 0 and gen_qr_btn.is_visible():
            gen_qr_btn.click(timeout=5000)
            for _ in range(25):
                page.wait_for_timeout(1000)
                try:
                    body_txt = page.locator("body").inner_text(timeout=1500)
                    if _extract_pix_payload_from_text(body_txt) or "PIX Copia e Cola" in body_txt:
                        break
                except Exception:
                    pass
    except Exception:
        pass

    if _has_captcha_on_page(page):
        page.screenshot(path=str(checkout_shot), full_page=True)
        return {
            "status": "needs_manual_checkout",
            "reason": "CAPTCHA detectado na tela de pagamento.",
            "pix_copia_e_cola": None,
            "pix_qr_base64": None,
            "pix_qr_path": None,
            "order_number": None,
            "amount": None,
            "payment_url": page.url,
            "checkout_screenshot": str(checkout_shot),
        }

    # Extrai texto visível + valores de inputs/textareas readonly
    text_sources: List[str] = []
    try:
        text_sources.append(page.locator("body").inner_text(timeout=2000))
    except Exception:
        pass
    try:
        field_vals = page.evaluate(
            """() => Array.from(document.querySelectorAll('input, textarea'))
            .map(el => el.value || '').filter(Boolean)"""
        )
        if isinstance(field_vals, list):
            text_sources.extend(str(v) for v in field_vals)
    except Exception:
        pass

    combined_text = "\n".join(text_sources)
    pix_code = _extract_pix_payload_from_text(combined_text)

    # Captura melhor esforço da imagem/canvas de QR Code (>= 100x100 px)
    pix_qr_b64: Optional[str] = None
    saved_qr_path: Optional[str] = None
    for qr_sel in (
        'img[src*="data:image"]',
        'img[alt*="qr" i]',
        'img[alt*="pix" i]',
        'img[src*="qr" i]',
        "canvas",
    ):
        try:
            qr_loc = page.locator(qr_sel).first
            if qr_loc.count() > 0 and qr_loc.is_visible():
                box = qr_loc.bounding_box()
                if box and box.get("width", 0) >= 100 and box.get("height", 0) >= 100:
                    png_bytes = qr_loc.screenshot()
                    if png_bytes:
                        pix_qr_path.write_bytes(png_bytes)
                        saved_qr_path = str(pix_qr_path)
                        pix_qr_b64 = "data:image/png;base64," + base64.b64encode(png_bytes).decode("ascii")
                        break
        except Exception:
            continue

    page.screenshot(path=str(checkout_shot), full_page=True)
    order_match = _ORDER_NUM_RE.search(combined_text)
    order_number = order_match.group(1) if order_match else None
    amount = _extract_brl_amount_from_text(combined_text)

    if pix_code or pix_qr_b64:
        return {
            "status": "pix_ready",
            "reason": None,
            "pix_copia_e_cola": pix_code,
            "pix_qr_base64": pix_qr_b64,
            "pix_qr_path": saved_qr_path,
            "order_number": order_number,
            "amount": amount,
            "payment_url": page.url,
            "checkout_screenshot": str(checkout_shot),
        }

    return {
        "status": "needs_manual_checkout",
        "reason": (
            "Pedido confirmado na CBL, mas não foi possível localizar automaticamente o código PIX na tela."
            if confirm_clicked
            else "Modal de confirmação não foi clicado ou não apareceu; verifique no portal antes de tentar novamente."
        ),
        "pix_copia_e_cola": None,
        "pix_qr_base64": None,
        "pix_qr_path": None,
        "order_number": order_number,
        "amount": amount,
        "payment_url": page.url,
        "checkout_screenshot": str(checkout_shot),
    }


def register_book_on_cbl(
    manifest_path: Path,
    *,
    profile_dir: Path = CBL_PROFILE_DIR,
    browsers_dir: Path | None = None,
    env_path: Path = DEFAULT_ENV_PATH,
    execute: bool = False,
    headless: bool = False,
    submit_for_pix: bool = False,
    confirm_hash: Optional[str] = None,
) -> Dict[str, Any]:
    """Valida manifesto e (com --execute) preenche o formulário na CBL; opcionalmente envia e captura PIX."""
    if not manifest_path.is_file():
        raise FileNotFoundError(f"Manifesto CBL não encontrado: {manifest_path}")

    manifest = yaml.safe_load(manifest_path.read_text(encoding="utf-8")) or {}
    errors = validate_cbl_manifest(manifest)
    if errors:
        raise ValueError("Manifesto CBL inválido:\n- " + "\n- ".join(errors))

    plan = build_cbl_submission_plan(manifest)
    warnings = _collect_cbl_warnings(manifest)

    if submit_for_pix:
        if plan["servicos"]["codigo_de_barras"] or plan["servicos"]["ficha_catalografica"]:
            raise ValueError("Bloqueado: código de barras e ficha catalográfica devem permanecer desmarcados.")
        if not confirm_hash or confirm_hash.strip() != plan["manifest_hash"]:
            raise ValueError(
                f"Hash de aprovação inválido ou desatualizado (esperado {plan['manifest_hash']}). "
                "Gere e revise o relatório novamente."
            )
        execute = True

    if not execute:
        return {
            "mode": "dry-run",
            "valid": True,
            "manifest": str(manifest_path),
            "manifest_hash": plan["manifest_hash"],
            "plan": plan,
            "report_markdown": build_cbl_report_markdown(plan, warnings),
            "errors": [],
            "warnings": warnings,
            "next_step": "Revise o relatório e aprove com --execute --submit-for-pix --confirm-hash.",
        }

    _configure_playwright_path(browsers_dir)
    from playwright.sync_api import sync_playwright

    profile_dir.mkdir(parents=True, exist_ok=True)
    slug = str(manifest.get("slug") or "livro")
    screenshot_path = PUBLISH_DIR / "reports" / f"cbl_{slug}_review.png"
    screenshot_path.parent.mkdir(parents=True, exist_ok=True)

    filled_fields: List[str] = []
    manual_check_fields: List[str] = []

    with sync_playwright() as p:
        ctx = p.chromium.launch_persistent_context(str(profile_dir), headless=headless)
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        page.set_default_timeout(8000)

        if not _ensure_cbl_authenticated(page, env_path=env_path, headless=headless):
            ctx.close()
            raise RuntimeError(
                "Sessão CBL não autenticada. Preencha CBL_EMAIL e CBL_PASSWORD em 6-publish/.env.local "
                "ou faça login na janela aberta quando headless=False."
            )

        # Navega direto para o formulário real de Solicitar ISBN único e aguarda opções React
        page.goto(CBL_ISBN_UNICO_URL, wait_until="domcontentloaded", timeout=30000)
        try:
            page.wait_for_selector(
                'select[name="titular"] option[value]:not([value=""])',
                state="attached",
                timeout=20000,
            )
            page.wait_for_selector(
                'input[name="tituloObra"], input[name*="titulo" i]',
                state="visible",
                timeout=10000,
            )
        except Exception:
            page.wait_for_timeout(2000)

        # Aba 0: Dados da Obra
        if _try_select_by_substring(page, 'select[name="titular"]', str(manifest.get("titular") or "")):
            filled_fields.append("titular")
        else:
            manual_check_fields.append("titular")

        if _try_fill_first(
            page,
            ['input[name="tituloObra"]', 'input[name*="titulo" i]', 'input[id*="titulo" i]'],
            str(manifest.get("titulo") or ""),
        ):
            filled_fields.append("titulo")
        else:
            manual_check_fields.append("titulo")

        if manifest.get("subtitulo"):
            if _try_fill_first(
                page,
                ['input[name="subtituloObra"]', 'input[name*="subtitulo" i]'],
                str(manifest.get("subtitulo") or ""),
            ):
                filled_fields.append("subtitulo")
            else:
                manual_check_fields.append("subtitulo")

        if _try_select_by_substring(page, 'select[name="tipoObra"]', str(manifest.get("tipo_obra") or "Individual")):
            filled_fields.append("tipo_obra")
        else:
            manual_check_fields.append("tipo_obra")

        idioma_target = str(manifest.get("idioma") or "Português").strip()
        pane0_text = ""
        try:
            pane0_text = (page.locator("#controlled-tab-example-pane-0").inner_text() or "").lower()
        except Exception:
            pass
        if idioma_target.lower() in pane0_text:
            filled_fields.append("idioma")
        elif _try_fill_react_select(page, "#react-select-2-input", idioma_target):
            filled_fields.append("idioma")
        else:
            manual_check_fields.append("idioma")

        # Aba 1: Autoria
        if _click_next_tab(page):
            participantes = manifest.get("participantes") or []
            for p_idx, part in enumerate(participantes):
                nome_autor = str(part.get("nome") or "").strip()
                papel_autor = str(part.get("papel") or "Autor").strip()
                pais_autor = str(part.get("pais") or "Brasil").strip()
                ok_nome = _try_fill_first(page, ['input[name="newAutor.nomeAutoria"]'], nome_autor)
                ok_papel = _try_select_by_substring(page, 'select[name="newAutor.profissional"]', papel_autor)
                _try_select_by_substring(page, 'select[name="newAutor.pais"]', pais_autor)
                if ok_nome and ok_papel:
                    try:
                        add_btn = page.locator('#controlled-tab-example-pane-1 button:has-text("Adicionar")').first
                        if add_btn.count() > 0 and add_btn.is_visible():
                            add_btn.click()
                            page.wait_for_timeout(400)
                            filled_fields.append(f"participantes[{p_idx}]")
                        else:
                            manual_check_fields.append(f"participantes[{p_idx}]")
                    except Exception:
                        manual_check_fields.append(f"participantes[{p_idx}]")
                else:
                    manual_check_fields.append(f"participantes[{p_idx}]")

            # Aba 2: Características
            if _click_next_tab(page):
                media = str(manifest.get("formato_suporte") or "Impresso")
                veic_val = "598340000" if media == "Impresso" else "598340001"
                try:
                    page.locator('select[name="veiculacao"]').first.select_option(veic_val)
                    page.wait_for_timeout(300)
                    filled_fields.append("veiculacao")
                except Exception:
                    manual_check_fields.append("veiculacao")

                formato_obra = (
                    str(manifest.get("acabamento") or "Brochura")
                    if media == "Impresso"
                    else "EPUB"
                )
                if _try_fill_react_select(page, "#react-select-3-input", formato_obra):
                    page.wait_for_timeout(500)
                    filled_fields.append("formato_obra")
                else:
                    manual_check_fields.append("formato_obra")

                if media == "Impresso":
                    dims = manifest.get("dimensoes_mm") or {}
                    if dims.get("largura") and dims.get("altura") and _fill_cbl_dimensions(
                        page, float(dims["largura"]), float(dims["altura"])
                    ):
                        filled_fields.append("dimensoes_cm")
                    else:
                        manual_check_fields.append("dimensoes_cm")

                paginas_val = manifest.get("paginas")
                if paginas_val and _try_fill_first(page, ['input[name="paginas"]'], str(paginas_val)):
                    filled_fields.append("paginas")
                elif media == "Impresso":
                    manual_check_fields.append("paginas")

                if _try_fill_first(page, ['input[name="edicao"]'], str(manifest.get("edicao") or 1)):
                    filled_fields.append("edicao")
                if _try_fill_first(page, ['input[name="ano"]'], str(manifest.get("ano_publicacao") or 2026)):
                    filled_fields.append("ano_publicacao")
                if _try_select_by_substring(page, 'select[name="uf"]', str(manifest.get("uf") or "SP")):
                    filled_fields.append("uf")
                if _try_fill_first(page, ['input[name="cidade"]'], str(manifest.get("cidade") or "São Paulo")):
                    filled_fields.append("cidade")

                # Aba 3: Classificação
                if _click_next_tab(page):
                    if _try_select_by_substring(
                        page, 'select[name="publicoObra"]', str(manifest.get("publico_alvo") or "Adulto")
                    ):
                        filled_fields.append("publico_alvo")
                    else:
                        manual_check_fields.append("publico_alvo")

                    cdd_val = str(manifest.get("cdd") or "").strip()
                    assunto_val = str(manifest.get("assunto") or "").strip()
                    if (cdd_val and _try_select_by_substring(page, 'select[name="assunto"]', cdd_val)) or (
                        assunto_val and _try_select_by_substring(page, 'select[name="assunto"]', assunto_val)
                    ):
                        filled_fields.append("assunto")
                    else:
                        manual_check_fields.append("assunto")

                    kw_list = manifest.get("palavras_chave") or ([assunto_val] if assunto_val else [])
                    kw_ok = False
                    for kw in kw_list[:3]:
                        if _try_fill_react_select(page, "#react-select-5-input", str(kw)):
                            kw_ok = True
                    if kw_ok:
                        filled_fields.append("palavras_chave")
                    else:
                        manual_check_fields.append("palavras_chave")

                    # Aba 4: Código de Barras (guardrail obrigatório: NÃO contratar)
                    if _click_next_tab(page):
                        _ensure_checkbox_unchecked(page, 'input[name="solicitadoCodigoBarras"]')
                        filled_fields.append("codigo_de_barras=false")

                        # Aba 5: Catalogação (guardrail obrigatório: NÃO contratar)
                        if _click_next_tab(page):
                            _ensure_checkbox_unchecked(page, 'input[name="solicitadoFicha"]')
                            filled_fields.append("ficha_catalografica=false")

                            # Aba 6: Arquivos (Hard stop antes de aceitar termo / pagar)
                            if _click_next_tab(page):
                                sinopse_val = str(manifest.get("sinopse") or "").strip()
                                if sinopse_val and _try_fill_first(page, ['textarea[name="sinopse"]'], sinopse_val):
                                    filled_fields.append("sinopse")
                                try:
                                    page.locator('select[name="tipoArquivo"]').first.select_option("0")
                                    filled_fields.append("tipoArquivo=Nao")
                                except Exception:
                                    manual_check_fields.append("tipoArquivo")
        else:
            manual_check_fields.extend(["participantes", "caracteristicas", "classificacao", "arquivos"])

        # Garante que serviços adicionais pagos permaneçam desmarcados
        _ensure_checkbox_unchecked(page, 'input[name="solicitadoCodigoBarras"]')
        _ensure_checkbox_unchecked(page, 'input[name="solicitadoFicha"]')
        _try_uncheck_addon(page, [r"c[óo]digo de barras", r"barcode", r"ean"])
        _try_uncheck_addon(page, [r"ficha catalogr[áa]fica"])

        # Hard stop ou submissão para captura do PIX após aprovação explícita
        page.screenshot(path=str(screenshot_path), full_page=True)
        if submit_for_pix:
            if "titular" in manual_check_fields or "titulo" in manual_check_fields:
                ctx.close()
                return {
                    "mode": "submit_for_pix",
                    "status": "needs_manual_checkout",
                    "reason": "Formulário CBL não carregou ou não preencheu Titular/Título na Aba 0. Nenhum pedido foi enviado.",
                    "manifest": str(manifest_path),
                    "manifest_hash": plan["manifest_hash"],
                    "filled_fields": filled_fields,
                    "manual_check_fields": manual_check_fields,
                    "screenshot": str(screenshot_path),
                    "checkout_screenshot": str(screenshot_path),
                    "payment_url": page.url,
                    "stop_before_payment": True,
                }
            pix_result = _submit_and_capture_pix(
                page,
                screenshot_path.parent,
                slug,
                billing_entity=str(manifest.get("faturar_para") or DEFAULT_CBL_BILLING_ENTITY),
            )
            ctx.close()
            return {
                "mode": "submit_for_pix",
                "manifest": str(manifest_path),
                "manifest_hash": plan["manifest_hash"],
                "filled_fields": filled_fields,
                "manual_check_fields": manual_check_fields,
                "screenshot": str(screenshot_path),
                "stop_before_payment": False,
                **pix_result,
            }

        if not headless:
            print("🛑 Formulário preparado na CBL (hard stop antes do pagamento).")
            print("   Confira os dados, garanta que 'Código de Barras' esteja desmarcado e conclua manualmente.")
            print("   Feche a janela do navegador quando terminar.")
            ctx.wait_for_event("close", timeout=0)
        else:
            ctx.close()

    return {
        "mode": "execute",
        "status": "awaiting_manual_payment",
        "manifest": str(manifest_path),
        "manifest_hash": plan["manifest_hash"],
        "filled_fields": filled_fields,
        "manual_check_fields": manual_check_fields,
        "screenshot": str(screenshot_path),
        "stop_before_payment": True,
    }


_ISBN13_CANDIDATE_RE = re.compile(r"97[89][0-9\-\s]{10,18}")
_CBL_DATE_RE = re.compile(r"^\d{2}/\d{2}/\d{4}")
_CBL_KNOWN_STATUSES = (
    "Registrado",
    "Em Processamento",
    "Confirmação do Pagamento",
    "Atribuição de metadados",
    "Atribuição de Metadados",
    "Rascunho",
    "Cancelado",
)


def _extract_isbn13_from_text(text: str) -> Optional[str]:
    """Extrai o primeiro ISBN-13 válido (não placeholder) de texto livre."""
    if not text:
        return None
    for match in _ISBN13_CANDIDATE_RE.finditer(text):
        digits = re.sub(r"\D", "", match.group(0))
        if len(digits) == 13 and not is_placeholder_isbn(digits):
            return digits
    return None


def check_cbl_isbn_status(
    book_dir: str | Path,
    *,
    repo_root: Path = REPO_ROOT,
    profile_dir: Path = CBL_PROFILE_DIR,
    browsers_dir: Path | None = None,
    env_path: Path = DEFAULT_ENV_PATH,
    headless: bool = True,
    auto_apply: bool = False,
    manifest_path: Path | None = None,
) -> Dict[str, Any]:
    """Consulta Minhas Publicações na CBL para checar se o ISBN já foi emitido."""
    book_path = resolve_book_dir(repo_root, str(book_dir))
    if not book_path.exists():
        raise FileNotFoundError(f"Diretório do livro não encontrado: {book_path}")

    cfg = load_book_config(book_path)
    manifest_file = manifest_path or (CBL_MANIFESTS_DIR / f"{cfg.slug}.yaml")
    manifest_data: Dict[str, Any] = {}
    if manifest_file.is_file():
        manifest_data = yaml.safe_load(manifest_file.read_text(encoding="utf-8")) or {}

    titulo = str(manifest_data.get("titulo") or cfg.titulo or cfg.slug).strip()

    _configure_playwright_path(browsers_dir)
    from playwright.sync_api import sync_playwright

    profile_dir.mkdir(parents=True, exist_ok=True)
    rows: List[List[str]] = []

    with sync_playwright() as p:
        ctx = p.chromium.launch_persistent_context(str(profile_dir), headless=headless)
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        page.set_default_timeout(8000)

        if not _ensure_cbl_authenticated(page, env_path=env_path, headless=headless):
            ctx.close()
            raise RuntimeError(
                "Sessão CBL não autenticada. Preencha CBL_EMAIL e CBL_PASSWORD em 6-publish/.env.local "
                "ou faça login na janela aberta quando headless=False."
            )

        page.goto(CBL_MY_BOOKS_URL, wait_until="domcontentloaded", timeout=30000)
        for _ in range(15):
            page.wait_for_timeout(1000)
            try:
                body_txt = page.locator("body").inner_text(timeout=1500)
                if page.locator("table tbody tr").count() > 0 or re.search(
                    r"registros encontrados|nenhum registro", body_txt, re.I
                ):
                    break
            except Exception:
                pass

        def _read_rows() -> List[List[str]]:
            try:
                data = page.evaluate(
                    """() => Array.from(document.querySelectorAll('table tbody tr'))
                    .map(tr => Array.from(tr.querySelectorAll('td')).map(td => (td.innerText || '').trim()))"""
                )
                return data if isinstance(data, list) else []
            except Exception:
                return []

        rows = _read_rows()
        needle = titulo.lower()
        matched_cells = next(
            (r for r in rows if needle and needle in " ".join(r).lower()),
            None,
        )

        if matched_cells is None and needle:
            filled_search = _try_fill_first(
                page,
                ['input[type="search"]', 'input[placeholder*="Título" i]', 'input[name*="titulo" i]'],
                titulo,
            )
            if filled_search:
                try:
                    filt_btn = page.locator('button:has-text("Filtrar")').first
                    if filt_btn.count() > 0 and filt_btn.is_visible():
                        filt_btn.click(timeout=5000)
                except Exception:
                    pass
                page.wait_for_timeout(4000)
                rows = _read_rows()
                matched_cells = next(
                    (r for r in rows if needle in " ".join(r).lower()),
                    None,
                )

        ctx.close()

    isbn: Optional[str] = None
    cbl_status = ""
    data_criacao = ""
    data_registro = ""

    if matched_cells:
        row_text = " ".join(matched_cells)
        isbn = _extract_isbn13_from_text(row_text)
        for cell in matched_cells:
            cell_l = cell.strip().lower()
            if not cbl_status:
                for known in _CBL_KNOWN_STATUSES:
                    if known.lower() in cell_l:
                        cbl_status = known
                        break
            if _CBL_DATE_RE.match(cell.strip()):
                if not data_criacao:
                    data_criacao = cell.strip()
                elif not data_registro:
                    data_registro = cell.strip()

    if not matched_cells:
        status = "not_found"
    elif isbn:
        status = "isbn_ready"
    else:
        status = "pending"

    if manifest_file.is_file() and cbl_status:
        manifest_data["cbl_portal_status"] = cbl_status
        manifest_file.write_text(
            yaml.safe_dump(manifest_data, allow_unicode=True, sort_keys=False, indent=2),
            encoding="utf-8",
        )

    applied: Optional[Dict[str, Any]] = None
    if auto_apply and isbn:
        applied = apply_isbn_and_generate_barcode(
            book_path,
            isbn,
            repo_root=repo_root,
            manifest_path=manifest_file if manifest_file.is_file() else None,
        )
        status = "isbn_applied"

    return {
        "slug": cfg.slug,
        "titulo": titulo,
        "found": bool(matched_cells),
        "status": status,
        "cbl_status": cbl_status,
        "isbn": isbn,
        "data_criacao": data_criacao,
        "data_registro": data_registro,
        "portal_url": CBL_MY_BOOKS_URL,
        "applied": applied,
        "payable_reminder": {
            "fornecedor": "Câmara Brasileira do Livro (CBL)",
            "cnpj": "60.792.942/0001-81",
            "descricao": f"Registro ISBN Único — {titulo}",
            "valor": 28.60,
            "status": "Pago",
        },
    }


def apply_isbn_and_generate_barcode(
    book_dir: str | Path,
    isbn: str,
    *,
    repo_root: Path = REPO_ROOT,
    barcode_out: Path | None = None,
    manifest_path: Path | None = None,
    concordia_product_uuid: str | None = None,
) -> Dict[str, Any]:
    """Valida ISBN emitido pela CBL, grava em book_config.yaml e gera SVG EAN-13 local."""
    if is_placeholder_isbn(isbn):
        raise ValueError(f"ISBN inválido ou placeholder recusado: {isbn!r}")

    barcode_mod = _load_barcode_generator()
    digits = barcode_mod.clean_digits(isbn)

    book_path = resolve_book_dir(repo_root, str(book_dir))
    if not book_path.exists():
        raise FileNotFoundError(f"Diretório do livro não encontrado: {book_path}")

    config_file = book_path / "book_config.yaml"
    raw_cfg: Dict[str, Any] = {}
    if config_file.is_file():
        raw_cfg = yaml.safe_load(config_file.read_text(encoding="utf-8")) or {}

    raw_cfg["isbn"] = digits
    config_file.write_text(
        yaml.safe_dump(raw_cfg, allow_unicode=True, sort_keys=False, indent=2),
        encoding="utf-8",
    )

    cfg = load_book_config(book_path)
    outputs = resolve_book_outputs(repo_root, cfg.slug)
    target_svg = barcode_out or (outputs["capas"] / f"isbn_{digits}.svg")
    generated_svg = barcode_mod.generate_ean13_svg(digits, target_svg)

    manifest_file = manifest_path or (CBL_MANIFESTS_DIR / f"{cfg.slug}.yaml")
    manifest_updated = False
    if manifest_file.is_file():
        manifest_data = yaml.safe_load(manifest_file.read_text(encoding="utf-8")) or {}
        manifest_data["status"] = "isbn_issued"
        manifest_data["isbn_atribuido"] = digits
        manifest_data["barcode_svg"] = str(generated_svg)
        manifest_file.write_text(
            yaml.safe_dump(manifest_data, allow_unicode=True, sort_keys=False, indent=2),
            encoding="utf-8",
        )
        manifest_updated = True

    concordia_sync_payload = {
        "product_uuid": concordia_product_uuid or "",
        "attribute_code": "isbn",
        "value": digits,
        "slug": cfg.slug,
        "titulo": cfg.titulo,
    }

    return {
        "status": "isbn_applied",
        "slug": cfg.slug,
        "isbn": digits,
        "book_config_yaml": str(config_file),
        "barcode_svg": str(generated_svg),
        "manifest_updated": manifest_updated,
        "manifest_path": str(manifest_file) if manifest_updated else None,
        "concordia_sync_payload": concordia_sync_payload,
    }


def list_workspace_books(repo_root: Path = REPO_ROOT) -> List[Dict[str, Any]]:
    """Lista livros em inputs/ + catálogo Concordia/PoD agrupados por selo."""
    books: List[Dict[str, Any]] = []
    seen_isbns: set[str] = set()
    seen_titles: set[str] = set()

    inputs_dir = repo_root / "inputs"
    if inputs_dir.is_dir():
        for entry in sorted(inputs_dir.iterdir(), key=lambda p: p.name.lower()):
            if entry.is_symlink() or not entry.is_dir():
                continue
            if not (entry / "book_config.yaml").is_file():
                continue
            cfg = load_book_config(entry)
            w_mm, h_mm = cfg.trim_size_mm
            pdf_candidate = _find_book_pdf_for_pages(repo_root, cfg.slug)
            paginas = _count_pdf_pages_safe(pdf_candidate) if pdf_candidate is not None else None
            sinopse_txt, sinopse_origem = extract_synopsis_from_book(entry, cfg.sinopse)
            isbn_clean = re.sub(r"[^0-9Xx]", "", cfg.isbn or "")
            has_isbn = not is_placeholder_isbn(isbn_clean)
            if has_isbn:
                seen_isbns.add(isbn_clean)
            seen_titles.add(cfg.titulo.strip().lower())

            manifest_file = CBL_MANIFESTS_DIR / f"{cfg.slug}.yaml"
            cbl_status = ""
            if manifest_file.is_file():
                try:
                    m_data = yaml.safe_load(manifest_file.read_text(encoding="utf-8")) or {}
                    cbl_status = str(m_data.get("status") or "")
                except Exception:
                    cbl_status = ""

            books.append(
                {
                    "source": "workspace",
                    "slug": cfg.slug,
                    "titulo": cfg.titulo,
                    "autor": cfg.autor,
                    "selo": normalize_selo_label(cfg.cover.selo),
                    "formato": cfg.layout.format,
                    "acabamento": _map_binding(cfg.cover.binding),
                    "dimensoes_mm": {"largura": float(w_mm), "altura": float(h_mm)},
                    "dimensoes_cm": f"{_format_cm(w_mm)} x {_format_cm(h_mm)}",
                    "paginas": paginas,
                    "cor_sugerida": "1x1",
                    "papel_miolo": "Pólen Soft 80g",
                    "isbn": isbn_clean if has_isbn else "",
                    "has_isbn": has_isbn,
                    "sinopse_preview": sinopse_txt[:160] + ("..." if len(sinopse_txt) > 160 else ""),
                    "sinopse_origem": sinopse_origem,
                    "has_cbl_manifest": manifest_file.is_file(),
                    "cbl_status": cbl_status,
                }
            )

    ftp_selo_by_isbn: Dict[str, str] = {}
    ftp_path = repo_root / "6-publish" / "reports" / "ftp_backup_plan.json"
    if ftp_path.is_file():
        try:
            ftp_data = json.loads(ftp_path.read_text(encoding="utf-8"))
            for pair in ftp_data.get("pairs") or []:
                p_isbn = re.sub(r"[^0-9Xx]", "", str(pair.get("isbn") or ""))
                if p_isbn and pair.get("selo"):
                    ftp_selo_by_isbn[p_isbn] = str(pair["selo"])
        except Exception:
            pass

    pod_path = repo_root / "6-publish" / "reports" / "pod_audit_report.json"
    if pod_path.is_file():
        try:
            pod_data = json.loads(pod_path.read_text(encoding="utf-8"))
            catalog_rows = list(pod_data.get("matched") or []) + list(pod_data.get("missing_in_pod") or [])
            for row in catalog_rows:
                isbn_clean = re.sub(r"[^0-9Xx]", "", str(row.get("isbn") or ""))
                titulo = str(row.get("nome") or "").strip()
                if not titulo:
                    continue
                if isbn_clean and isbn_clean in seen_isbns:
                    continue
                if not isbn_clean and titulo.lower() in seen_titles:
                    continue
                if isbn_clean:
                    seen_isbns.add(isbn_clean)
                seen_titles.add(titulo.lower())

                raw_selo = (
                    str(row.get("selo_editorial") or "").strip()
                    or ftp_selo_by_isbn.get(isbn_clean, "")
                    or ISBN_PREFIX_TO_SELO.get(isbn_clean[:10], "")
                )
                selo = normalize_selo_label(raw_selo)
                w_mm, h_mm = _parse_format_cm_to_mm(row.get("formato"))
                pb = int(row.get("paginas_pb") or 0)
                cor = int(row.get("paginas_cor") or 0)
                total_pg = int(row.get("paginas_total") or 0) or (pb + cor) or None

                books.append(
                    {
                        "source": "catalog",
                        "slug": f"catalog:{isbn_clean or row.get('uuid')}",
                        "titulo": titulo,
                        "autor": "Catálogo Editora",
                        "selo": selo,
                        "formato": str(row.get("formato") or f"{_format_cm(w_mm)}x{_format_cm(h_mm)}"),
                        "acabamento": "Brochura",
                        "dimensoes_mm": {"largura": float(w_mm), "altura": float(h_mm)},
                        "dimensoes_cm": f"{_format_cm(w_mm)} x {_format_cm(h_mm)}",
                        "paginas": total_pg,
                        "paginas_pb": pb,
                        "paginas_cor": cor,
                        "cor_sugerida": "4x4" if cor > 0 else "1x1",
                        "papel_miolo": str(row.get("papel_miolo") or "Pólen Soft 80g"),
                        "isbn": isbn_clean,
                        "has_isbn": bool(isbn_clean),
                        "preco_minimo_pod": row.get("preco_minimo_oficial_pod"),
                        "preco_concordia": row.get("preco_concordia"),
                        "sinopse_preview": "",
                        "sinopse_origem": "catalogo",
                        "has_cbl_manifest": False,
                        "cbl_status": "",
                    }
                )
        except Exception:
            pass

    books.sort(key=lambda b: (SELO_DISPLAY_ORDER.get(str(b.get("selo")), 99), str(b.get("titulo") or "").lower()))
    return books
