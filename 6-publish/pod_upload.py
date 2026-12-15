"""Gerador de manifesto e uploader seguro para o Portal PoD (portal.umlivro.com.br)."""

from __future__ import annotations

import json
import os
import re
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import yaml

from pod_catalog_audit import (
    API_ENV_PATH,
    POD_REPOS_URL,
    TENANT_ID,
    fetch_concordia_active_catalog,
    norm_isbn,
)
from pod_client import load_pod_credentials, login_pod_session

MAX_FILE_BYTES = 2000 * 1024 * 1024
MAX_TOTAL_BYTES = 4000 * 1024 * 1024

VALID_ACABAMENTOS = {
    "Brochura",
    "Capa dura",
    "Capa Dura Espiral",
    "Capa Dura Wire-O",
    "Costura",
    "Dobra",
    "Espiral",
    "Fresado Pur",
    "Grampo",
    "Grampo Cavalo",
    "Grampo Simples",
    "Wire-o",
}
VALID_PAPEL_CAPA = {"Cartão Triplex", "Cartão Supremo", "Couche Brilho", "Couche Fosco"}
VALID_LAMINACAO = {"Brilho", "Fosco", "Sem laminação"}
VALID_COR_MIOLO = {"1x0", "1x1", "1x4", "4x0", "4x1", "4x4", "1x1e4x4"}
VALID_COR_CAPA = {"1x0", "1x1", "1x4", "4x0", "4x1", "4x4", "1xCPP", "4xCPP"}

REQUIRED_MANIFEST_FIELDS = [
    "isbn",
    "titulo",
    "autor",
    "editora",
    "precoVenda",
    "formatocm",
    "numerodePaginas",
    "numerodepgsPB",
    "numerodePaginasCOR",
    "papelMiolo",
    "gramatura",
    "cor",
    "capPapel",
    "gramatura1",
    "cor1",
    "acabamento",
    "laminacaoFoscaouBrilho",
    "lombada",
    "peso",
]


def _slugify(text: str) -> str:
    s = re.sub(r"[^a-zA-Z0-9]+", "_", text.strip().lower()).strip("_")
    return s or "livro_pod"


def canonical_pod_filename(isbn: str, tipo: str, original_path: Path) -> str:
    """Normaliza nome do arquivo para o padrão oficial do Portal PoD (<ISBN>_miolo.pdf, <ISBN>_capa.pdf)."""
    clean_isbn = norm_isbn(isbn)
    if not clean_isbn:
        return original_path.name
    if tipo == "miolo":
        return f"{clean_isbn}_miolo.pdf"
    if tipo == "capa":
        return f"{clean_isbn}_capa.pdf"
    if tipo == "thumbnail":
        ext = original_path.suffix.lower() if original_path.suffix.lower() in (".jpg", ".jpeg") else ".jpg"
        return f"{clean_isbn}_thumb{ext}"
    return original_path.name


def init_manifest_from_concordia(
    isbn: str,
    output_path: Optional[Path] = None,
    api_env_path: Path = API_ENV_PATH,
    tenant_id: str = TENANT_ID,
) -> Path:
    """Gera um manifesto YAML pré-preenchido a partir de um produto ativo no Concordia."""
    target = norm_isbn(isbn)
    if not target:
        raise ValueError("Informe um ISBN válido.")

    products = fetch_concordia_active_catalog(api_env_path=api_env_path, tenant_id=tenant_id)
    match = next(
        (p for p in products if target in (p.get("isbn"), p.get("codigo_norm"))),
        None,
    )
    if not match:
        raise LookupError(f"ISBN {target} não encontrado nos produtos ativos do catálogo Concordia.")

    pages_total = 0
    if str(match.get("paginas_concordia") or "").isdigit():
        pages_total = int(match["paginas_concordia"])

    manifest = {
        "isbn": match["isbn"] or match["codigo_norm"],
        "referenciaFornecedor": match["isbn"] or match["codigo_norm"],
        "titulo": match["nome"],
        "autor": match.get("autor") or "Companhia de Jesus",
        "editora": "Companhia de Jesus",
        "edicao": 1,
        "precoVenda": match.get("preco_concordia") or 49.90,
        "preco": match.get("preco_concordia") or 49.90,
        "moeda": "BRL",
        "idioma": "por",
        "formatocm": match.get("dimensoes_concordia") or "14.0x21.0",
        "numerodePaginas": pages_total,
        "numerodepgsPB": pages_total,
        "numerodePaginasCOR": 0,
        "papelMiolo": "Plana Pólen",
        "gramatura": 80,
        "cor": "1x1",
        "capPapel": "Cartão Supremo",
        "gramatura1": 300,
        "cor1": "4x0",
        "acabamento": "Fresado Pur",
        "laminacaoFoscaouBrilho": "Fosco",
        "lombada": 8,
        "orelhasemCMesquerdaedireita": 0,
        "peso": 250,
        "marcador": False,
        "codigoSituacao": "POD",
        "publicarMktPlace": "Sim",
        "categoria1": "RELIGIAO",
        "categoria2": "OUTRAS RELIGIOES",
        "categoria3": "OUTRAS RELIGIOES",
        "departamento": "LIVROS INTERESSE GERAL",
        "bisac1": None,
        "bisac2": None,
        "bisac3": None,
        "sinopse": "",
        "observacoes": "",
        "arquivos": {
            "miolo_pdf": "",
            "capa_pdf": "",
            "thumbnail_jpg": "",
        },
    }

    dest = output_path or Path(f"{_slugify(match['nome'])}_pod_manifest.yaml")
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(
        yaml.safe_dump(manifest, allow_unicode=True, sort_keys=False),
        encoding="utf-8",
    )
    return dest


def load_manifest(manifest_path: Path) -> Dict[str, Any]:
    raw = manifest_path.read_text(encoding="utf-8")
    if manifest_path.suffix.lower() == ".json":
        data = json.loads(raw)
    else:
        data = yaml.safe_load(raw)
    if not isinstance(data, dict):
        raise ValueError("O manifesto deve ser um objeto YAML/JSON.")
    return data


def validate_manifest(
    manifest: Dict[str, Any],
    require_files: bool = True,
    is_creation: bool = True,
) -> List[str]:
    """Valida campos obrigatórios, enums técnicos e arquivos locais do manifesto."""
    errors: List[str] = []

    for field in REQUIRED_MANIFEST_FIELDS:
        val = manifest.get(field)
        if val is None or (isinstance(val, str) and not val.strip()):
            errors.append(f"Campo obrigatório ausente: '{field}'")

    isbn = norm_isbn(manifest.get("isbn"))
    if isbn and not (isbn.isdigit() and len(isbn) in (10, 13)):
        errors.append(f"ISBN inválido (esperado 10 ou 13 dígitos): {manifest.get('isbn')}")

    total_pags = manifest.get("numerodePaginas")
    pb_pags = manifest.get("numerodepgsPB", 0)
    cor_pags = manifest.get("numerodePaginasCOR", 0)
    try:
        t_int = int(total_pags)
        pb_int = int(pb_pags)
        cor_int = int(cor_pags)
        if t_int <= 0:
            errors.append("numerodePaginas deve ser > 0.")
        elif pb_int + cor_int != t_int:
            errors.append(
                f"Soma de páginas PB ({pb_int}) + COR ({cor_int}) difere de numerodePaginas ({t_int})."
            )
    except (TypeError, ValueError):
        errors.append("numerodePaginas, numerodepgsPB e numerodePaginasCOR devem ser inteiros.")

    if manifest.get("acabamento") and manifest["acabamento"] not in VALID_ACABAMENTOS:
        errors.append(f"acabamento inválido: {manifest['acabamento']}")
    if manifest.get("capPapel") and manifest["capPapel"] not in VALID_PAPEL_CAPA:
        errors.append(f"capPapel inválido: {manifest['capPapel']}")
    if (
        manifest.get("laminacaoFoscaouBrilho")
        and manifest["laminacaoFoscaouBrilho"] not in VALID_LAMINACAO
    ):
        errors.append(f"laminacaoFoscaouBrilho inválido: {manifest['laminacaoFoscaouBrilho']}")
    if manifest.get("cor") and str(manifest["cor"]) not in VALID_COR_MIOLO:
        errors.append(f"cor (miolo) inválida: {manifest['cor']}")
    if manifest.get("cor1") and str(manifest["cor1"]) not in VALID_COR_CAPA:
        errors.append(f"cor1 (capa) inválida: {manifest['cor1']}")

    if require_files:
        arquivos = manifest.get("arquivos") or {}
        capa_path = _resolve_optional_path(arquivos.get("capa_pdf"))
        miolo_path = _resolve_optional_path(arquivos.get("miolo_pdf"))
        thumb_path = _resolve_optional_path(arquivos.get("thumbnail_jpg"))

        if is_creation and not thumb_path:
            errors.append("thumbnail_jpg é obrigatório na criação no Portal PoD (.jpg/.jpeg).")

        total_size = 0
        for label, path, exts in (
            ("capa_pdf", capa_path, (".pdf",)),
            ("miolo_pdf", miolo_path, (".pdf",)),
            ("thumbnail_jpg", thumb_path, (".jpg", ".jpeg")),
        ):
            if not path:
                continue
            if not path.is_file():
                errors.append(f"Arquivo não encontrado ({label}): {path}")
                continue
            size = path.stat().st_size
            if size == 0:
                errors.append(f"Arquivo vazio ({label}): {path}")
            if size > MAX_FILE_BYTES:
                errors.append(f"Arquivo {label} ultrapassa 2000 MB.")
            if path.suffix.lower() not in exts:
                errors.append(f"Extensão inválida para {label}: esperado {exts}, encontrado {path.suffix}")
            total_size += size

        if total_size > MAX_TOTAL_BYTES:
            errors.append("Soma dos arquivos ultrapassa 4000 MB.")

    return errors


def _resolve_optional_path(raw: Any) -> Optional[Path]:
    txt = str(raw or "").strip()
    if not txt:
        return None
    return Path(txt).expanduser()


def build_pod_payload(manifest: Dict[str, Any]) -> Dict[str, Any]:
    """Constrói o objeto `dadosParaSalvar` compatível com o backend do Portal PoD."""
    isbn = norm_isbn(manifest["isbn"])
    ref = norm_isbn(manifest.get("referenciaFornecedor") or isbn)
    preco_venda = float(manifest["precoVenda"])
    preco_capa = float(manifest.get("preco") or preco_venda)
    today_br = datetime.now().strftime("%d/%m/%Y")

    return {
        "editora": str(manifest.get("editora") or "Companhia de Jesus"),
        "autor": str(manifest.get("autor") or ""),
        "moeda": str(manifest.get("moeda") or "BRL"),
        "idioma": str(manifest.get("idioma") or "por"),
        "categoria1": manifest.get("categoria1") or "RELIGIAO",
        "categoria2": manifest.get("categoria2") or "OUTRAS RELIGIOES",
        "categoria3": manifest.get("categoria3") or "OUTRAS RELIGIOES",
        "departamento": manifest.get("departamento") or "LIVROS INTERESSE GERAL",
        "bisac1": manifest.get("bisac1") or "",
        "bisac2": manifest.get("bisac2") or "",
        "bisac3": manifest.get("bisac3") or "",
        "titulo": str(manifest["titulo"]),
        "isbn": isbn,
        "referenciaFornecedor": ref,
        "precoVenda": preco_venda,
        "preco": preco_capa,
        "papelMiolo": str(manifest["papelMiolo"]),
        "capPapel": str(manifest["capPapel"]),
        "formatocm": str(manifest["formatocm"]),
        "edicao": str(manifest.get("edicao") or 1),
        "peso": float(manifest["peso"]),
        "numerodePaginas": str(int(manifest["numerodePaginas"])),
        "numerodepgsPB": int(manifest.get("numerodepgsPB") or 0),
        "numerodePaginasCOR": int(manifest.get("numerodePaginasCOR") or 0),
        "observacoes": str(manifest.get("observacoes") or ""),
        "gramatura": str(manifest["gramatura"]),
        "gramatura1": str(manifest["gramatura1"]),
        "cor1": str(manifest["cor1"]),
        "lombada": float(manifest["lombada"]),
        "acabamento": str(manifest["acabamento"]),
        "laminacaoFoscaouBrilho": str(manifest["laminacaoFoscaouBrilho"]),
        "marcador": bool(manifest.get("marcador", False)),
        "orelhasemCMesquerdaedireita": str(manifest.get("orelhasemCMesquerdaedireita") or 0),
        "cor": str(manifest["cor"]),
        "status": manifest.get("status") or None,
        "codigoSituacao": str(manifest.get("codigoSituacao") or "POD"),
        "dataAlteracao": str(manifest.get("dataAlteracao") or today_br),
        "dataPublicacao": str(manifest.get("dataPublicacao") or today_br),
        "sinopse": str(manifest.get("sinopse") or ""),
        "flagGerarAnunciosAnyMarket": str(manifest.get("flagGerarAnunciosAnyMarket") or "Não"),
        "flagRemoverAnunciosAnyMarket": str(manifest.get("flagRemoverAnunciosAnyMarket") or "Não"),
        "flagEnviarAnyMarket": str(manifest.get("flagEnviarAnyMarket") or "Não"),
        "flagEnviarVtex": str(manifest.get("flagEnviarVtex") or "Não"),
        "publicarMktPlace": str(manifest.get("publicarMktPlace") or "Sim"),
    }


def upload_book_to_pod(
    manifest_path: Path,
    env_path: Path,
    browsers_dir: Optional[Path] = None,
    execute: bool = False,
    allow_overwrite: bool = False,
    update_repo_id: Optional[int] = None,
) -> Dict[str, Any]:
    """Valida manifesto, consulta regras oficiais do PoD e opcionalmente envia os arquivos."""
    manifest = load_manifest(manifest_path)
    is_creation = update_repo_id is None
    errors = validate_manifest(manifest, require_files=execute, is_creation=is_creation)
    if errors:
        raise ValueError("Erros no manifesto:\n- " + "\n- ".join(errors))

    payload = build_pod_payload(manifest)
    arquivos = manifest.get("arquivos") or {}
    capa_path = _resolve_optional_path(arquivos.get("capa_pdf"))
    miolo_path = _resolve_optional_path(arquivos.get("miolo_pdf"))
    thumb_path = _resolve_optional_path(arquivos.get("thumbnail_jpg"))

    if browsers_dir and browsers_dir.is_dir() and "PLAYWRIGHT_BROWSERS_PATH" not in os.environ:
        os.environ["PLAYWRIGHT_BROWSERS_PATH"] = str(browsers_dir)

    from playwright.sync_api import sync_playwright

    username, password = load_pod_credentials(env_path)

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        try:
            page = browser.new_page()
            if not login_pod_session(page, username, password):
                raise RuntimeError("Falha no login do Portal PoD — verifique .env.local.")
            page.goto(POD_REPOS_URL, wait_until="networkidle", timeout=30000)

            price_check = page.evaluate(
                """async (dados) => {
                    const r = await fetch('/app/consulta/repositorios/validar-preco-capa', {
                        method: 'POST',
                        headers: { 'Content-Type': 'application/json' },
                        body: JSON.stringify(dados)
                    });
                    const txt = await r.text();
                    let body = txt;
                    try { body = JSON.parse(txt); } catch (e) {}
                    return { ok: r.ok, status: r.status, body };
                }""",
                payload,
            )

            dup_check = None
            if is_creation:
                dup_check = page.evaluate(
                    """async (dados) => {
                        const r = await fetch('/app/consulta/repositorios/validar-duplicidade', {
                            method: 'POST',
                            headers: { 'Content-Type': 'application/json' },
                            body: JSON.stringify(dados)
                        });
                        const txt = await r.text();
                        let body = txt;
                        try { body = JSON.parse(txt); } catch (e) {}
                        return { ok: r.ok, status: r.status, body };
                    }""",
                    payload,
                )

            result: Dict[str, Any] = {
                "mode": "execute" if execute else "dry-run",
                "is_creation": is_creation,
                "payload": payload,
                "price_check": price_check,
                "duplicity_check": dup_check,
                "uploaded": False,
                "response": None,
            }

            if not price_check.get("ok"):
                raise RuntimeError(
                    f"Preço de capa reprovado pelo PoD ({price_check.get('status')}): {price_check.get('body')}"
                )

            if is_creation and dup_check and isinstance(dup_check.get("body"), dict):
                dup_body = dup_check["body"]
                if dup_body.get("duplicado"):
                    if dup_body.get("acao") == "BLOQUEAR" or not allow_overwrite:
                        raise RuntimeError(
                            f"Duplicidade detectada no PoD ({dup_body.get('acao')}): {dup_body.get('mensagem')}"
                        )
                    payload["idRepositorioDuplicado"] = dup_body.get("idRepositorio")
                    payload["confirmacaoDuplicidade"] = dup_body.get("acao")

            if not execute:
                return result

            req = page.request
            isbn_clean = payload["isbn"]
            if is_creation:
                dados_json = json.dumps(payload, ensure_ascii=False)
                multipart: Dict[str, Any] = {
                    "dados": dados_json,
                    "dados_arquivo": {
                        "name": "dados.json",
                        "mimeType": "application/json",
                        "buffer": dados_json.encode("utf-8"),
                    },
                    "thumbnail": {
                        "name": canonical_pod_filename(isbn_clean, "thumbnail", thumb_path),
                        "mimeType": "image/jpeg",
                        "buffer": thumb_path.read_bytes(),
                    },
                }
                if capa_path:
                    multipart["capa"] = {
                        "name": canonical_pod_filename(isbn_clean, "capa", capa_path),
                        "mimeType": "application/pdf",
                        "buffer": capa_path.read_bytes(),
                    }
                if miolo_path:
                    multipart["miolo"] = {
                        "name": canonical_pod_filename(isbn_clean, "miolo", miolo_path),
                        "mimeType": "application/pdf",
                        "buffer": miolo_path.read_bytes(),
                    }
                resp = req.post(
                    "https://portal.umlivro.com.br/app/consulta/repositorios/com-arquivos",
                    multipart=multipart,
                    timeout=120000,
                )
                resp_text = resp.text()
                if not resp.ok:
                    raise RuntimeError(f"Erro ao criar repositório no PoD ({resp.status}): {resp_text}")
                result["uploaded"] = True
                try:
                    result["response"] = json.loads(resp_text)
                except ValueError:
                    result["response"] = resp_text
            else:
                upload_responses: Dict[str, Any] = {}
                for tipo, path, mime in (
                    ("capa", capa_path, "application/pdf"),
                    ("miolo", miolo_path, "application/pdf"),
                    ("thumbnail", thumb_path, "image/jpeg"),
                ):
                    if not path:
                        continue
                    resp = req.post(
                        f"https://portal.umlivro.com.br/app/consulta/repositorios/{update_repo_id}/upload/{tipo}",
                        multipart={
                            "file": {
                                "name": canonical_pod_filename(isbn_clean, tipo, path),
                                "mimeType": mime,
                                "buffer": path.read_bytes(),
                            }
                        },
                        timeout=120000,
                    )
                    if not resp.ok:
                        raise RuntimeError(
                            f"Erro no upload de {tipo} para repositório {update_repo_id} ({resp.status}): {resp.text()}"
                        )
                    upload_responses[tipo] = resp.text()
                result["uploaded"] = True
                result["response"] = upload_responses

            return result
        finally:
            browser.close()
