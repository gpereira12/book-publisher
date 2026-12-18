"""Automação de cotação gráfica no portal PEM2 MetaBrasil (pem2.metabrasil.com.br)."""

from __future__ import annotations

import json
import math
import os
import re
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

PUBLISH_DIR = Path(__file__).resolve().parent
REPO_ROOT = PUBLISH_DIR.parent
PEM_LOGIN_URL = "https://pem2.metabrasil.com.br/login"
PEM_NEW_QUOTE_URL = "https://pem2.metabrasil.com.br/app/orcamentos/novo"
PEM_PROFILE_DIR = PUBLISH_DIR / ".playwright_profile" / "pem"
DEFAULT_ENV_PATH = PUBLISH_DIR / ".env.local"

PEM_STANDARD_SIZES = ("140x210", "160x230", "170x240", "210x280", "210x297", "250x300")
DEFAULT_POD_COMMISSION_RATE = 0.30
DEFAULT_POD_TAX_RATE_PCT = 2.64

POD_TAX_PRESETS: Dict[str, Dict[str, Any]] = {
    "simples_anexo1_livro": {
        "label": "Simples Anexo I · Livro sem ICMS (NF-e)",
        "rate": 2.64,
        "cnae": "5811-5/00",
        "doc": "NF-e (CSOSN 300)",
    },
    "simples_anexo3_royalties": {
        "label": "Simples Anexo III · Royalties sem ISS",
        "rate": 3.99,
        "cnae": "5811-5/00",
        "doc": "Recibo/Fatura Royalties",
    },
    "simples_anexo3_nfse": {
        "label": "Simples Anexo III · NFS-e (com ISS)",
        "rate": 6.00,
        "cnae": "5811-5/00",
        "doc": "NFS-e (Fator R ≥ 28%)",
    },
    "simples_anexo5_nfse": {
        "label": "Simples Anexo V · NFS-e (Fator R < 28%)",
        "rate": 15.50,
        "cnae": "5811-5/00",
        "doc": "NFS-e (Fator R < 28%)",
    },
    "isento": {
        "label": "Sem imposto (0%)",
        "rate": 0.0,
        "cnae": "",
        "doc": "Sem tributação",
    },
}

if str(PUBLISH_DIR) not in sys.path:
    sys.path.insert(0, str(PUBLISH_DIR))
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from cbl_isbn import (  # noqa: E402
    _configure_playwright_path,
    _count_pdf_pages_safe,
    _find_book_pdf_for_pages,
    _format_cm,
    _map_binding,
    is_placeholder_isbn,
    list_workspace_books,
)
from shared.book_config import load_book_config, resolve_book_dir  # noqa: E402


def load_pem_credentials(env_path: Path = DEFAULT_ENV_PATH) -> Optional[Tuple[str, str]]:
    """Lê PEM_USER e PEM_PASSWORD de .env.local (ou ambiente); retorna None se ausente."""
    values: Dict[str, str] = {}
    if env_path.is_file():
        for raw_line in env_path.read_text(encoding="utf-8").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, val = line.split("=", 1)
            values[key.strip()] = val.strip().strip('"').strip("'")

    user = (values.get("PEM_USER") or os.environ.get("PEM_USER", "")).strip()
    pwd = (values.get("PEM_PASSWORD") or os.environ.get("PEM_PASSWORD", "")).strip()
    if not user or not pwd:
        return None
    return user, pwd


def map_pem_paper(papel_miolo: str) -> Tuple[str, str]:
    """Mapeia descrição de papel do miolo para (tipo_de_papel, gramatura_miolo) do PEM2."""
    txt = str(papel_miolo or "").lower()
    gram_match = re.search(r"(\d{2,3})\s*g", txt)
    gram = gram_match.group(1) if gram_match else "80"

    if "offset" in txt or "off_set" in txt:
        return "off_set", gram if gram_match else "75"
    if "brilho" in txt:
        return "couche_brilho", gram if gram_match else "115"
    if "couche" in txt or "couchê" in txt:
        return "couche_fosco", gram if gram_match else "115"
    return "polen_soft", gram


def map_pem_cover(papel_capa: str) -> Tuple[str, str]:
    """Mapeia papel de capa para (tipo_de_capa, gramatura_capa) do PEM2."""
    txt = str(papel_capa or "").lower()
    gram_match = re.search(r"(\d{3})", txt)
    gram = gram_match.group(1) if gram_match else "250"
    if "brilho" in txt:
        return "couche_brilho", gram
    if "fosco" in txt and "triplex" not in txt and "supremo" not in txt:
        return "couche_fosco", gram
    return "cartao_triplex", gram


def map_pem_binding(acabamento: str) -> str:
    """Mapeia acabamento editorial para o valor de tipo_de_acabamento no PEM2."""
    txt = str(acabamento or "").lower()
    if "grampo" in txt:
        return "4"
    if "espiral" in txt:
        return "5"
    if "wire" in txt:
        return "6"
    return "2"


def choose_pem_technology(
    avail: Dict[str, Any],
    cor_miolo: str,
    requested: str = "auto",
) -> Tuple[str, List[str]]:
    """Escolhe tecnologia de impressão compatível no PEM2 (evita Plana quando indisponível)."""
    available: List[str] = []
    if avail.get("inkjetNormal"):
        available.append("Inkjet Normal")
    if avail.get("inkjetPremium"):
        available.append("Inkjet Premium")
    if avail.get("plana"):
        available.append("Plana")

    req = str(requested or "auto").strip()
    if req.lower() != "auto":
        if not available or req in available:
            return req, available

    is_color = "4x4" in str(cor_miolo or "")
    priority = (
        ("Inkjet Premium", "Plana", "Inkjet Normal")
        if is_color
        else ("Inkjet Normal", "Inkjet Premium", "Plana")
    )
    for cand in priority:
        if cand in available:
            return cand, available
    return priority[0], available


def build_pem_quote_spec(
    book_dir: str | Path,
    *,
    repo_root: Path = REPO_ROOT,
    tiragem: int = 500,
    papel_miolo: str = "Pólen Soft 80g",
    cor_miolo: str = "1x1",
    cor_capa: str = "4x0",
    papel_capa: str = "Cartão Supremo 250g",
    laminacao: str = "Fosca",
    orelha_mm: float = 0.0,
    tecnologia: str = "auto",
    papel_pod: str = "auto",
    acabamento: str | None = None,
    tax_rate_pct: float = DEFAULT_POD_TAX_RATE_PCT,
) -> Dict[str, Any]:
    """Extrai ficha técnica normalizada de um livro (inputs/ ou catalog:<isbn>) para cotação no PEM2."""
    book_key = str(book_dir)
    if book_key.startswith("catalog:"):
        catalog_books = list_workspace_books(repo_root)
        match = next((b for b in catalog_books if b.get("slug") == book_key), None)
        if not match:
            raise FileNotFoundError(f"Livro de catálogo não encontrado: {book_key}")
        dims = match.get("dimensoes_mm") or {}
        w_mm = float(dims.get("largura") or 140.0)
        h_mm = float(dims.get("altura") or 210.0)
        return {
            "slug": match["slug"],
            "titulo": match["titulo"],
            "autor": match.get("autor") or "Catálogo Editora",
            "selo": match.get("selo") or "",
            "isbn": match.get("isbn") or "",
            "formato": match.get("formato") or f"{_format_cm(w_mm)}x{_format_cm(h_mm)}",
            "largura_mm": w_mm,
            "altura_mm": h_mm,
            "largura_cm": _format_cm(w_mm),
            "altura_cm": _format_cm(h_mm),
            "paginas": match.get("paginas"),
            "acabamento": acabamento or match.get("acabamento") or "Brochura",
            "tiragem": int(tiragem),
            "papel_miolo": papel_miolo,
            "cor_miolo": cor_miolo,
            "cor_capa": cor_capa,
            "papel_capa": papel_capa,
            "laminacao": laminacao,
            "orelha_mm": float(orelha_mm),
            "tecnologia": tecnologia,
            "papel_pod": papel_pod,
            "tax_rate_pct": float(tax_rate_pct),
        }

    resolved = resolve_book_dir(repo_root, book_key)
    if not resolved.exists():
        raise FileNotFoundError(f"Diretório do livro não encontrado: {resolved}")

    cfg = load_book_config(resolved)
    w_mm, h_mm = cfg.trim_size_mm
    pdf_candidate = _find_book_pdf_for_pages(repo_root, cfg.slug)
    paginas = _count_pdf_pages_safe(pdf_candidate) if pdf_candidate is not None else None
    isbn_clean = re.sub(r"[^0-9]", "", cfg.isbn or "")

    return {
        "slug": cfg.slug,
        "titulo": cfg.titulo,
        "autor": cfg.autor,
        "selo": cfg.cover.selo,
        "isbn": "" if is_placeholder_isbn(isbn_clean) else isbn_clean,
        "formato": cfg.layout.format,
        "largura_mm": float(w_mm),
        "altura_mm": float(h_mm),
        "largura_cm": _format_cm(w_mm),
        "altura_cm": _format_cm(h_mm),
        "paginas": paginas,
        "acabamento": acabamento or _map_binding(cfg.cover.binding),
        "tiragem": int(tiragem),
        "papel_miolo": papel_miolo,
        "cor_miolo": cor_miolo,
        "cor_capa": cor_capa,
        "papel_capa": papel_capa,
        "laminacao": laminacao,
        "orelha_mm": float(orelha_mm),
        "tecnologia": tecnologia,
        "papel_pod": papel_pod,
        "tax_rate_pct": float(tax_rate_pct),
    }


def _login_pem_page(page: Any, username: str, password: str) -> bool:
    page.goto(PEM_LOGIN_URL, wait_until="domcontentloaded", timeout=30000)
    page.wait_for_timeout(1200)
    if "/login" not in page.url.lower():
        return True
    page.locator('#username, input[name="username"]').first.fill(username)
    page.locator('input[name="password"]').first.fill(password)
    page.locator('#login-submit, button[type="submit"]').first.click()
    for _ in range(15):
        page.wait_for_timeout(1000)
        if "/login" not in page.url.lower():
            page.wait_for_timeout(1500)
            return True
    return "/login" not in page.url.lower()


def _check_visible_radio(page: Any, name: str, value: str) -> bool:
    """Marca o radio/checkbox com o name e value indicados (preferindo o elemento visível)."""
    try:
        clicked = page.evaluate(
            """([rName, rVal]) => {
                const els = Array.from(document.querySelectorAll(`input[name="${rName}"]`));
                const matches = els.filter(e => String(e.value) === String(rVal));
                if (!matches.length) return false;
                const target = matches.find(e => !!(e.offsetWidth || e.offsetHeight || e.getClientRects().length)) || matches[0];
                const lbl = target.closest('label') || (target.id ? document.querySelector(`label[for="${target.id}"]`) : null);
                if (lbl && (lbl.offsetWidth || lbl.offsetHeight)) {
                    lbl.click();
                } else {
                    target.click();
                }
                target.checked = true;
                target.dispatchEvent(new Event('change', { bubbles: true }));
                return true;
            }""",
            [name, value],
        )
        return bool(clicked)
    except Exception:
        return False


def _click_pem_tab(page: Any, label_substring: str) -> bool:
    try:
        tabs = page.locator("a.tab-orcamento")
        for idx in range(tabs.count()):
            tab = tabs.nth(idx)
            if label_substring.lower() in (tab.inner_text() or "").lower():
                tab.click()
                page.wait_for_timeout(500)
                return True
    except Exception:
        pass
    return False


def audit_pem_portal(
    env_path: Path,
    output_path: Path,
    browsers_dir: Path | None = None,
) -> int:
    """Autentica no PEM2 e mapeia rotas, menus e campos para calibração do orçamento."""
    creds = load_pem_credentials(env_path)
    if creds is None:
        print(
            f"❌ Credenciais PEM2 ausentes. Adicione PEM_USER e PEM_PASSWORD em {env_path} "
            "para auditar e cotar no PEM2."
        )
        return 1

    _configure_playwright_path(browsers_dir)
    from playwright.sync_api import sync_playwright

    PEM_PROFILE_DIR.mkdir(parents=True, exist_ok=True)
    xhr_urls = []
    with sync_playwright() as p:
        ctx = p.chromium.launch_persistent_context(str(PEM_PROFILE_DIR), headless=True)
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        page.on(
            "response",
            lambda r: xhr_urls.append({"status": r.status, "url": r.url})
            if ("api" in r.url.lower() or "json" in (r.headers.get("content-type") or "").lower())
            else None,
        )
        if not _login_pem_page(page, creds[0], creds[1]):
            ctx.close()
            print("❌ Falha no login do PEM2 — verifique PEM_USER e PEM_PASSWORD em .env.local.")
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

    print(f"✅ Portal PEM2 mapeado em {output_path} ({len(links)} links, {len(buttons)} botões)")
    return 0


def parse_tiragens(raw: str | int | List[int] | None) -> List[int]:
    """Normaliza lista/string de tiragens (ex.: '1, 5, 15, 30') em inteiros únicos ordenados."""
    if raw is None:
        return [1, 5, 15, 30]
    if isinstance(raw, int):
        return [raw] if raw >= 1 else [1, 5, 15, 30]
    tokens = raw if isinstance(raw, list) else re.split(r"[,;\s]+", str(raw).strip())
    parsed: List[int] = []
    for tok in tokens:
        s = str(tok).strip()
        if s.isdigit() and int(s) >= 1:
            parsed.append(int(s))
    unique = sorted(set(parsed))
    return unique or [1, 5, 15, 30]


def calculate_pem_prices(
    spec: Dict[str, Any],
    *,
    tiragens: List[int],
    env_path: Path = DEFAULT_ENV_PATH,
    browsers_dir: Path | None = None,
) -> Dict[str, Any]:
    """Consulta POST /restapi/orcamentos/calcprice no PEM2 para uma ou mais tiragens sem salvar orçamento."""
    creds = load_pem_credentials(env_path)
    if creds is None:
        raise RuntimeError(
            f"Configure PEM_USER e PEM_PASSWORD em {env_path} para calcular preços no PEM2."
        )
    if not spec.get("paginas"):
        raise ValueError("Número de páginas não identificado para o livro.")

    _configure_playwright_path(browsers_dir)
    from playwright.sync_api import sync_playwright

    papel_tipo, papel_gram = map_pem_paper(spec["papel_miolo"])
    capa_tipo, capa_gram = map_pem_cover(spec["papel_capa"])
    size_key = f"{int(round(spec['largura_mm']))}x{int(round(spec['altura_mm']))}"
    pag_str = str(spec["paginas"])
    tiragens_csv = ",".join(str(q) for q in tiragens)

    PEM_PROFILE_DIR.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as p:
        ctx = p.chromium.launch_persistent_context(str(PEM_PROFILE_DIR), headless=True)
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        if not _login_pem_page(page, creds[0], creds[1]):
            ctx.close()
            raise RuntimeError("Falha no login do PEM2 — verifique PEM_USER e PEM_PASSWORD em .env.local.")

        page.goto(PEM_NEW_QUOTE_URL, wait_until="domcontentloaded", timeout=30000)
        page.wait_for_timeout(1200)

        tech_avail_res = page.evaluate(
            """async ([pTipo, pGram]) => {
                const idCliente = $('#idCliente').val() || $('#idClienteLogado').val();
                const r = await fetch(`/restapi/orcamentos/tecnologia-impressao?tipoPapelMiolo=${encodeURIComponent(pTipo)}&gramaturaMiolo=${encodeURIComponent(pGram)}&idCliente=${encodeURIComponent(idCliente)}`);
                return r.ok ? await r.json() : {};
            }""",
            [papel_tipo, papel_gram],
        )
        avail_data = (tech_avail_res or {}).get("data") or {}
        tech_val, available_techs = choose_pem_technology(
            avail_data,
            str(spec.get("cor_miolo") or "1x1"),
            str(spec.get("tecnologia") or "auto"),
        )

        api_res = page.evaluate(
            """async (params) => {
                const $form = $('#frmOrcamentoSimpes');
                const actionPrice = $form.attr('action-price') || '/restapi/orcamentos/calcprice';
                const idCliente = $('#idCliente').val() || $('#idClienteLogado').val();
                const payload = {
                    idCliente,
                    idClienteLogado: $('#idClienteLogado').val(),
                    titulo_livro: params.titulo,
                    rd_tamanho: params.rdTamanho,
                    tamanho: params.sizeKey,
                    tipo_de_capa: params.capaTipo,
                    gramatura_capa: params.capaGram,
                    cores_da_capa: params.corCapa,
                    tipo_de_papel: params.papelTipo,
                    gramatura_miolo: params.papelGram,
                    cores_do_miolo: params.corMiolo,
                    tecnologia_impressao: params.techVal,
                    tecnologia_impressao_opcao: params.techVal,
                    quantidade_de_paginas: 'Outra quantidade',
                    outra_quantidade: params.pagStr,
                    quantidade_de_paginas1x1: params.corMiolo === '4x4' ? '0' : params.pagStr,
                    quantidade_de_paginas4x4: params.corMiolo === '4x4' ? params.pagStr : '0',
                    tiragens: params.tiragensCsv,
                    orelha: params.orelhaLabel,
                    orelha_centimetros: params.orelhaCm,
                    marcador: 'Não',
                    laminacao_da_capa: params.laminacao,
                    tipo_de_acabamento: params.acabamentoCode,
                    embalagem_individual: 'Não',
                    elementosAdicionais: ''
                };
                const r = await fetch(actionPrice, {
                    method: 'POST',
                    headers: { 'Accept': 'application/json', 'Content-Type': 'application/json' },
                    body: JSON.stringify(payload)
                });
                return { status: r.status, json: await r.json() };
            }""",
            {
                "titulo": spec["titulo"],
                "rdTamanho": size_key if size_key in PEM_STANDARD_SIZES else "Outro tamanho",
                "sizeKey": size_key,
                "capaTipo": capa_tipo,
                "capaGram": capa_gram,
                "corCapa": spec["cor_capa"],
                "papelTipo": papel_tipo,
                "papelGram": papel_gram,
                "corMiolo": spec["cor_miolo"],
                "techVal": tech_val,
                "pagStr": pag_str,
                "tiragensCsv": tiragens_csv,
                "orelhaLabel": "Sim" if float(spec.get("orelha_mm") or 0) > 0 else "Não",
                "orelhaCm": _format_cm(float(spec.get("orelha_mm") or 0)) if float(spec.get("orelha_mm") or 0) > 0 else "",
                "laminacao": spec["laminacao"],
                "acabamentoCode": map_pem_binding(spec["acabamento"]),
            },
        )
        ctx.close()

    resp_json = api_res.get("json") or {}
    rows = resp_json.get("data")
    if resp_json.get("status") != "Done" or not isinstance(rows, list) or not rows:
        return {
            "available": False,
            "error": str(rows or resp_json.get("message") or f"PEM2 retornou status={resp_json.get('status')}"),
            "tecnologia_usada": tech_val,
            "tecnologias_disponiveis": available_techs,
            "items": [],
        }

    items = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        q = int(row.get("quantidade_de_tiragens") or 1)
        total = float(row.get("valor_pod") or 0.0)
        items.append(
            {
                "tiragem": q,
                "unitario": round(total / q, 2) if q else 0.0,
                "total": round(total, 2),
                "total_str": str(row.get("valor") or "").replace("\xa0", " ").strip(),
            }
        )
    items.sort(key=lambda x: x["tiragem"])
    first = rows[0]
    return {
        "available": True,
        "tecnologia_usada": tech_val,
        "tecnologias_disponiveis": available_techs,
        "id_cliente": first.get("idCliente"),
        "tabela_preco": first.get("idTabelaPreco"),
        "lombada_mm": first.get("height"),
        "largura_total_mm": float(first["largura_total"]) if first.get("largura_total") else None,
        "items": items,
    }


def build_pod_pricing_tiers(
    preco_minimo: float,
    commission_rate: float = DEFAULT_POD_COMMISSION_RATE,
    tax_rate_pct: float = DEFAULT_POD_TAX_RATE_PCT,
) -> List[Dict[str, Any]]:
    """Gera o piso mínimo do PoD + 4 sugestões de preço (,90) com imposto e ganho líquido da editora."""
    base_min = round(float(preco_minimo), 2)
    pct = int(round(commission_rate * 100))
    tax_pct = round(max(0.0, float(tax_rate_pct)), 2)

    def _entry(label: str, price: float) -> Dict[str, Any]:
        p = round(price, 2)
        ganho = round(p * commission_rate, 2)
        imposto = round(ganho * (tax_pct / 100.0), 2)
        liquido = round(ganho - imposto, 2)
        return {
            "label": label,
            "preco_capa": p,
            "repasse_editora": ganho,
            "repasse_canal": round(p - ganho, 2),
            "comissao_pct": pct,
            "imposto_pct": tax_pct,
            "imposto_valor": imposto,
            "liquido_editora": liquido,
        }

    tiers = [_entry("Mínimo PoD", base_min)]
    first_sug = round(math.ceil((base_min + 0.11) / 5.0) * 5.0 - 0.10, 2)
    if first_sug <= base_min:
        first_sug = round(first_sug + 5.0, 2)

    for idx, label in enumerate(("Entrada", "Equilibrado", "Margem alta", "Premium")):
        tiers.append(_entry(label, first_sug + idx * 5.0))
    return tiers


def estimate_pod_min_price(
    spec: Dict[str, Any],
    *,
    env_path: Path = DEFAULT_ENV_PATH,
    browsers_dir: Path | None = None,
) -> Dict[str, Any]:
    """Estima preço mínimo oficial de capa no Portal PoD (UmLivro) sem subir arquivos."""
    report_path = PUBLISH_DIR / "reports" / "pod_audit_report.json"
    if not report_path.is_file():
        return {"available": False, "reason": "Relatório pod_audit_report.json não encontrado."}

    try:
        report = json.loads(report_path.read_text(encoding="utf-8"))
        template = next((m for m in (report.get("matched") or []) if m.get("idRepositorio")), None)
        if not template:
            return {"available": False, "reason": "Nenhum idRepositorio de referência no relatório PoD."}
        template_id = int(template["idRepositorio"])
    except Exception as exc:
        return {"available": False, "reason": f"Falha ao ler template PoD: {exc}"}

    try:
        from pod_client import load_pod_credentials, login_pod_session

        pod_user, pod_pwd = load_pod_credentials(env_path)
    except Exception as exc:
        return {"available": False, "reason": f"Credenciais PoD indisponíveis: {exc}"}

    if not spec.get("paginas"):
        return {"available": False, "reason": "Número de páginas não identificado."}

    _configure_playwright_path(browsers_dir)
    from playwright.sync_api import sync_playwright

    paginas = int(spec["paginas"])
    is_cor = "4x4" in str(spec.get("cor_miolo") or "")
    _, papel_gram = map_pem_paper(spec["papel_miolo"])
    requested_pod_paper = str(spec.get("papel_pod") or "auto").strip()
    if requested_pod_paper.lower() != "auto":
        papel_pod = requested_pod_paper
    else:
        papel_pod = "Offset" if "offset" in str(spec["papel_miolo"]).lower() else (
            "Couchê Fosco" if "couche" in str(spec["papel_miolo"]).lower() or "couchê" in str(spec["papel_miolo"]).lower() else "Pólen Soft"
        )
    formatocm = f"{_format_cm(spec['largura_mm']).replace(',', '.')}x{_format_cm(spec['altura_mm']).replace(',', '.')}"

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        page = browser.new_page()
        if not login_pod_session(page, pod_user, pod_pwd):
            browser.close()
            return {"available": False, "reason": "Falha ao autenticar no Portal PoD."}

        res = page.evaluate(
            """async ([idRepo, patch]) => {
                const r0 = await fetch(`/app/consulta/repositorios/${idRepo}`);
                if (!r0.ok) return { ok: false, status: r0.status };
                const base = await r0.json();
                const r1 = await fetch('/app/consulta/repositorios/validar-preco-capa', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ ...base, ...patch })
                });
                const txt = await r1.text();
                return { ok: true, status: r1.status, body: txt ? JSON.parse(txt) : {} };
            }""",
            [
                template_id,
                {
                    "formatocm": formatocm,
                    "numerodePaginas": paginas,
                    "numerodepgsPB": 0 if is_cor else paginas,
                    "numerodePaginasCOR": paginas if is_cor else 0,
                    "papelMiolo": papel_pod,
                    "gramatura": int(papel_gram),
                    "cor": "4x4" if is_cor else "1x1",
                    "acabamento": spec.get("acabamento") or "Brochura",
                    "laminacaoFoscaouBrilho": "Brilho" if "brilho" in str(spec.get("laminacao") or "").lower() else "Fosco",
                    "preco": 1.0,
                    "precoVenda": 1.0,
                },
            ],
        )
        browser.close()

    body = res.get("body") or {}
    if body.get("precoMinimo") is not None:
        preco_min = round(float(body["precoMinimo"]), 2)
        tax_pct = round(max(0.0, float(spec.get("tax_rate_pct", DEFAULT_POD_TAX_RATE_PCT))), 2)
        repasse_min = round(preco_min * DEFAULT_POD_COMMISSION_RATE, 2)
        imposto_min = round(repasse_min * (tax_pct / 100.0), 2)
        liquido_min = round(repasse_min - imposto_min, 2)
        return {
            "available": True,
            "preco_minimo_pod": preco_min,
            "comissao_pct": int(round(DEFAULT_POD_COMMISSION_RATE * 100)),
            "repasse_minimo": repasse_min,
            "imposto_pct": tax_pct,
            "imposto_minimo": imposto_min,
            "liquido_minimo": liquido_min,
            "sugestoes_preco": build_pod_pricing_tiers(preco_min, tax_rate_pct=tax_pct),
            "formatocm": formatocm,
            "papel_miolo": papel_pod,
            "template_id": template_id,
        }
    return {"available": False, "reason": f"PoD não retornou precoMinimo: {res}"}


def quote_book_on_pem(
    book_dir: str | Path,
    *,
    env_path: Path = DEFAULT_ENV_PATH,
    browsers_dir: Path | None = None,
    execute: bool = False,
    tiragens: str | int | List[int] = "1,5,15,30",
    include_pod: bool = False,
    open_browser: bool = False,
    **spec_kwargs: Any,
) -> Dict[str, Any]:
    """Calcula cotação PEM2 (e opcionalmente PoD) via API ou abre formulário com open_browser=True."""
    tiragens_list = parse_tiragens(tiragens)
    spec = build_pem_quote_spec(book_dir, tiragem=tiragens_list[-1], **spec_kwargs)
    creds = load_pem_credentials(env_path)

    if not execute:
        return {
            "mode": "dry-run",
            "portal_url": PEM_NEW_QUOTE_URL,
            "credentials_configured": creds is not None,
            "tiragens": tiragens_list,
            "include_pod": include_pod,
            "spec": spec,
            "next_step": "Rode com --execute para calcular os preços direto no PEM2 (ou --open-browser para abrir o formulário).",
        }

    if not open_browser:
        pem_res = calculate_pem_prices(
            spec,
            tiragens=tiragens_list,
            env_path=env_path,
            browsers_dir=browsers_dir,
        )
        payload: Dict[str, Any] = {
            "mode": "calculated",
            "portal_url": PEM_NEW_QUOTE_URL,
            "spec": spec,
            "pem": pem_res,
        }
        if include_pod:
            payload["pod"] = estimate_pod_min_price(
                spec,
                env_path=env_path,
                browsers_dir=browsers_dir,
            )
        return payload

    if creds is None:
        raise RuntimeError(
            f"Configure PEM_USER e PEM_PASSWORD em {env_path} para cotar automaticamente no PEM2."
        )

    _configure_playwright_path(browsers_dir)
    from playwright.sync_api import sync_playwright

    PEM_PROFILE_DIR.mkdir(parents=True, exist_ok=True)
    screenshot_path = PUBLISH_DIR / "reports" / f"pem_{spec['slug']}_review.png"
    screenshot_path.parent.mkdir(parents=True, exist_ok=True)

    filled_fields: List[str] = []
    manual_check_fields: List[str] = []

    with sync_playwright() as p:
        ctx = p.chromium.launch_persistent_context(str(PEM_PROFILE_DIR), headless=False)
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        if not _login_pem_page(page, creds[0], creds[1]):
            ctx.close()
            raise RuntimeError("Falha no login do PEM2 — verifique PEM_USER e PEM_PASSWORD em .env.local.")

        page.goto(PEM_NEW_QUOTE_URL, wait_until="domcontentloaded", timeout=30000)
        page.wait_for_timeout(2000)

        # Aba 1: Dados básicos e tamanho
        page.locator('input[name="titulo_livro"]').first.fill(spec["titulo"])
        filled_fields.append("titulo_livro")
        if spec["isbn"]:
            page.locator('input[name="isbn"]').first.fill(spec["isbn"])
            filled_fields.append("isbn")

        size_key = f"{int(round(spec['largura_mm']))}x{int(round(spec['altura_mm']))}"
        if size_key in PEM_STANDARD_SIZES:
            if _check_visible_radio(page, "rd_tamanho", size_key):
                filled_fields.append(f"rd_tamanho={size_key}")
            else:
                manual_check_fields.append("rd_tamanho")
        else:
            if _check_visible_radio(page, "rd_tamanho", "Outro tamanho"):
                page.wait_for_timeout(300)
                tam_input = page.locator('input[name="tamanho"]').first
                if tam_input.count() > 0:
                    tam_input.fill(size_key)
                    filled_fields.append(f"tamanho={size_key}")
                else:
                    manual_check_fields.append("tamanho")
            else:
                manual_check_fields.append("rd_tamanho")

        # Aba 2: CAPA
        if _click_pem_tab(page, "CAPA"):
            capa_tipo, capa_gram = map_pem_cover(spec["papel_capa"])
            if _check_visible_radio(page, "tipo_de_capa", capa_tipo):
                page.wait_for_timeout(300)
                filled_fields.append(f"tipo_de_capa={capa_tipo}")
            if _check_visible_radio(page, "gramatura_capa", capa_gram):
                filled_fields.append(f"gramatura_capa={capa_gram}")
            if _check_visible_radio(page, "cores_da_capa", spec["cor_capa"]):
                filled_fields.append(f"cores_da_capa={spec['cor_capa']}")

        # Aba 3: MIOLO
        if _click_pem_tab(page, "MIOLO"):
            papel_tipo, papel_gram = map_pem_paper(spec["papel_miolo"])
            if _check_visible_radio(page, "tipo_de_papel", papel_tipo):
                page.wait_for_timeout(300)
                filled_fields.append(f"tipo_de_papel={papel_tipo}")
            if _check_visible_radio(page, "gramatura_miolo", papel_gram):
                filled_fields.append(f"gramatura_miolo={papel_gram}")
            if _check_visible_radio(page, "cores_do_miolo", spec["cor_miolo"]):
                page.wait_for_timeout(300)
                filled_fields.append(f"cores_do_miolo={spec['cor_miolo']}")

            tech_val = "Plana" if "4x4" in spec["cor_miolo"] else "Inkjet Normal"
            _check_visible_radio(page, "tecnologia_impressao_opcao", tech_val)

            if spec["paginas"]:
                pag_str = str(spec["paginas"])
                if pag_str in ("100", "200", "500"):
                    _check_visible_radio(page, "quantidade_de_paginas", pag_str)
                else:
                    _check_visible_radio(page, "quantidade_de_paginas", "Outra quantidade")
                    page.wait_for_timeout(300)
                    outra_pag = page.locator('input[name="outra_quantidade"]').first
                    if outra_pag.count() > 0:
                        outra_pag.fill(pag_str)
                if spec["cor_miolo"] == "4x4":
                    p4 = page.locator('input[name="quantidade_de_paginas4x4"]').first
                    if p4.count() > 0 and p4.is_visible():
                        p4.fill(pag_str)
                else:
                    p1 = page.locator('input[name="quantidade_de_paginas1x1"]').first
                    if p1.count() > 0 and p1.is_visible():
                        p1.fill(pag_str)
                filled_fields.append(f"paginas={pag_str}")
            else:
                manual_check_fields.append("paginas")

            tir_str = str(spec["tiragem"])
            if tir_str == "30":
                _check_visible_radio(page, "quantidade_de_tiragens", "30")
            else:
                outra_tir = page.locator('input[name="outra_tiragem"]').first
                if outra_tir.count() > 0:
                    outra_tir.fill(tir_str)
            filled_fields.append(f"tiragem={tir_str}")

        # Aba 4: ACABAMENTO
        if _click_pem_tab(page, "ACABAMENTO"):
            if spec["orelha_mm"] > 0:
                _check_visible_radio(page, "orelha", "Sim")
                page.wait_for_timeout(200)
                ocm = page.locator('input[name="orelha_centimetros"]').first
                if ocm.count() > 0:
                    ocm.fill(_format_cm(spec["orelha_mm"]))
            else:
                _check_visible_radio(page, "orelha", "Não")

            _check_visible_radio(page, "marcador", "Não")
            _check_visible_radio(page, "laminacao_da_capa", spec["laminacao"])
            _check_visible_radio(page, "tipo_de_acabamento", map_pem_binding(spec["acabamento"]))
            _check_visible_radio(page, "embalagem_individual", "Não")
            filled_fields.append("acabamento_configurado")

        # Hard stop antes de clicar em SALVAR (#enviarOrcamento)
        page.screenshot(path=str(screenshot_path), full_page=True)
        print("🛑 Orçamento PEM2 preenchido (hard stop antes de SALVAR).")
        print("   Confira os valores calculados, clique em SALVAR se desejar registrar, e feche a janela ao concluir.")
        ctx.wait_for_event("close", timeout=0)

    return {
        "mode": "execute",
        "status": "awaiting_manual_save",
        "portal_url": PEM_NEW_QUOTE_URL,
        "spec": spec,
        "filled_fields": filled_fields,
        "manual_check_fields": manual_check_fields,
        "screenshot": str(screenshot_path),
    }
