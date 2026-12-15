"""Auditoria de catálogo PoD (UmLivro) × Concordia (Ativos) e validação de preços."""

from __future__ import annotations

import json
import os
import re
import unicodedata
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import psycopg2

from pod_client import load_pod_credentials, login_pod_session

API_ENV_PATH = Path("/Users/gabrielpereira/Desktop/Projetos/Nexus/immaculata/api-concordia/.env")
TENANT_ID = "01a17b8a-eecf-7000-8000-55f23c03a820"
POD_REPOS_URL = "https://portal.umlivro.com.br/app/consulta/repositorios"


def norm_isbn(val: Any) -> str:
    """Normaliza ISBN/SKU removendo hifens, espaços e pontuação."""
    return re.sub(r"[^0-9A-Za-z]", "", str(val or "")).upper()


def norm_title(val: Any) -> str:
    """Normaliza título para comparação aproximada (sem acentos, minúsculo, alfanumérico)."""
    raw = unicodedata.normalize("NFKD", str(val or ""))
    ascii_only = "".join(ch for ch in raw if not unicodedata.combining(ch))
    return re.sub(r"[^a-z0-9]+", " ", ascii_only.lower()).strip()


def _extract_attr_str(val: Any) -> str:
    if isinstance(val, dict):
        return str(val.get("value") or "").strip()
    return str(val or "").strip()


def _to_float(val: Any) -> Optional[float]:
    if val is None or val == "":
        return None
    if isinstance(val, (int, float)):
        return float(val)
    txt = str(val).strip().replace("R$", "").strip()
    if "," in txt and "." in txt:
        txt = txt.replace(".", "").replace(",", ".")
    elif "," in txt:
        txt = txt.replace(",", ".")
    try:
        return float(txt)
    except ValueError:
        return None


def load_pg_url(api_env_path: Path = API_ENV_PATH) -> str:
    data = json.loads(api_env_path.read_text(encoding="utf-8"))
    return str(data["neon"]["main"]["url-direct"])


def fetch_concordia_active_catalog(
    api_env_path: Path = API_ENV_PATH,
    tenant_id: str = TENANT_ID,
) -> List[Dict[str, Any]]:
    """Busca somente-leitura todos os produtos Ativos na view `catalogo` do Concordia."""
    pg = psycopg2.connect(load_pg_url(api_env_path), sslmode="require")
    try:
        cur = pg.cursor()
        cur.execute(
            """
            SELECT
                p.uuid::text,
                p.codigo,
                p.nome,
                p.situacao_code,
                pr.preco,
                pr.preco_promocional,
                pr.preco_custo
            FROM app.produtos p
            LEFT JOIN app.produtos_precos pr ON pr.produto_id = p.uuid
            WHERE p.tenant_id = %s
              AND p.deleted_at IS NULL
              AND p.situacao_code = 'A'
              AND 'catalogo' = ANY(p.views)
            ORDER BY p.nome
            """,
            (tenant_id,),
        )
        rows = cur.fetchall()

        cur.execute(
            """
            SELECT produto_id::text, attribute_code, value
            FROM app.produtos_attributes
            WHERE tenant_id = %s
              AND deleted_at IS NULL
              AND attribute_code IN (
                  'isbn', 'autor', 'selo_editorial', 'sincronizado_pod',
                  'paginas', 'dimensoes', 'link_umlivro'
              )
            """,
            (tenant_id,),
        )
        attrs_by_prod: Dict[str, Dict[str, str]] = {}
        for prod_id, code, val in cur.fetchall():
            attrs_by_prod.setdefault(prod_id, {})[code] = _extract_attr_str(val)

        products: List[Dict[str, Any]] = []
        for uuid_str, codigo, nome, situacao, preco, preco_promo, preco_custo in rows:
            attrs = attrs_by_prod.get(uuid_str, {})
            isbn_raw = attrs.get("isbn") or codigo or ""
            products.append(
                {
                    "uuid": uuid_str,
                    "codigo": codigo or "",
                    "isbn": norm_isbn(isbn_raw),
                    "codigo_norm": norm_isbn(codigo),
                    "nome": nome or "",
                    "situacao": situacao,
                    "preco_concordia": _to_float(preco),
                    "preco_promocional_concordia": _to_float(preco_promo),
                    "preco_custo_concordia": _to_float(preco_custo),
                    "autor": attrs.get("autor", ""),
                    "selo_editorial": attrs.get("selo_editorial", ""),
                    "sincronizado_pod_attr": attrs.get("sincronizado_pod", ""),
                    "paginas_concordia": attrs.get("paginas", ""),
                    "dimensoes_concordia": attrs.get("dimensoes", ""),
                    "link_umlivro": attrs.get("link_umlivro", ""),
                }
            )
        return products
    finally:
        pg.close()


def fetch_pod_catalog(
    env_path: Path,
    browsers_dir: Optional[Path] = None,
    fetch_details: bool = True,
    validate_prices: bool = True,
) -> List[Dict[str, Any]]:
    """Autentica no Portal PoD (read-only) e extrai todos os repositórios, detalhes e preço mínimo."""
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

            all_rows: List[Dict[str, Any]] = page.evaluate(
                """async () => {
                    const rows = [];
                    let start = 0;
                    const length = 200;
                    while (true) {
                        const resp = await fetch('/app/consulta/repositorios/datatable', {
                            method: 'POST',
                            headers: { 'Content-Type': 'application/x-www-form-urlencoded; charset=UTF-8' },
                            body: `draw=1&start=${start}&length=${length}`
                        });
                        const data = await resp.json();
                        const batch = data.data || [];
                        rows.push(...batch);
                        const total = Number(data.recordsTotal || data.recordsFiltered || rows.length);
                        if (batch.length === 0 || rows.length >= total) {
                            break;
                        }
                        start += batch.length;
                    }
                    return rows;
                }"""
            )

            if not fetch_details:
                return all_rows

            enriched: List[Dict[str, Any]] = page.evaluate(
                """async ({ rows, validatePrices }) => {
                    const results = new Array(rows.length);
                    let cursor = 0;
                    const concurrency = 5;

                    async function processItem(idx) {
                        const row = rows[idx];
                        const id = row.idRepositorio;
                        let detail = {};
                        try {
                            const r = await fetch(`/app/consulta/repositorios/${id}`);
                            if (r.ok) {
                                detail = await r.json();
                            }
                        } catch (e) {}

                        let precoMinimoOficial = null;
                        let validacaoStatus = null;
                        if (validatePrices && detail && detail.idRepositorio) {
                            try {
                                const probe = { ...detail, preco: 1.0, precoVenda: 1.0 };
                                const vr = await fetch('/app/consulta/repositorios/validar-preco-capa', {
                                    method: 'POST',
                                    headers: { 'Content-Type': 'application/json' },
                                    body: JSON.stringify(probe)
                                });
                                validacaoStatus = vr.status;
                                const vtxt = await vr.text();
                                if (vtxt) {
                                    const vj = JSON.parse(vtxt);
                                    if (vj && vj.precoMinimo != null) {
                                        precoMinimoOficial = vj.precoMinimo;
                                    }
                                }
                            } catch (e) {}
                        }

                        results[idx] = {
                            ...row,
                            detail,
                            precoMinimoOficial,
                            validacaoStatus
                        };
                    }

                    async function worker() {
                        while (cursor < rows.length) {
                            const idx = cursor++;
                            await processItem(idx);
                        }
                    }

                    await Promise.all(Array.from({ length: Math.min(concurrency, rows.length) }, worker));
                    return results;
                }""",
                {"rows": all_rows, "validatePrices": validate_prices},
            )
            return enriched
        finally:
            browser.close()


def _evaluate_pricing_flags(
    preco_concordia: Optional[float],
    preco_pod: Optional[float],
    preco_sugerido: Optional[float],
    preco_minimo_oficial: Optional[float],
    precificacao_pendente: bool,
    pod_status: str,
) -> List[str]:
    flags: List[str] = []
    if pod_status and pod_status != "Disponível Repositório":
        flags.append("POD_ERROR")
    if precificacao_pendente:
        flags.append("PENDING_PRICING")

    piso = preco_minimo_oficial if preco_minimo_oficial is not None else preco_sugerido
    if preco_pod is None:
        flags.append("MISSING_POD_PRICE")
    elif piso is not None and preco_pod + 0.001 < piso:
        flags.append("BELOW_POD_MIN")

    if preco_concordia is not None and preco_pod is not None:
        if abs(preco_concordia - preco_pod) > 0.01:
            flags.append("CONCORDIA_POD_MISMATCH")
    elif preco_concordia is None:
        flags.append("MISSING_CONCORDIA_PRICE")

    if not flags:
        flags.append("OK")
    return flags


def reconcile_catalogs(
    concordia_products: List[Dict[str, Any]],
    pod_items: List[Dict[str, Any]],
    commission_rate: float = 0.30,
) -> Dict[str, Any]:
    """Cruza catálogo ativo do Concordia com itens do PoD e valida preços/status."""
    pod_by_sku: Dict[str, Dict[str, Any]] = {}
    pod_by_title: Dict[str, Dict[str, Any]] = {}

    for item in pod_items:
        detail = item.get("detail") or {}
        sku = norm_isbn(item.get("referenciaFornecedor") or detail.get("referenciaFornecedor") or item.get("isbn"))
        isbn = norm_isbn(item.get("isbn") or detail.get("isbn"))
        if sku:
            pod_by_sku[sku] = item
        if isbn and isbn not in pod_by_sku:
            pod_by_sku[isbn] = item
        tnorm = norm_title(item.get("titulo") or detail.get("titulo"))
        if tnorm and tnorm not in pod_by_title:
            pod_by_title[tnorm] = item

    matched: List[Dict[str, Any]] = []
    missing_in_pod: List[Dict[str, Any]] = []
    matched_pod_ids = set()

    for prod in concordia_products:
        candidates = [k for k in (prod.get("isbn"), prod.get("codigo_norm")) if k]
        pod_item = None
        for key in candidates:
            if key in pod_by_sku:
                pod_item = pod_by_sku[key]
                break

        if not pod_item:
            tnorm = norm_title(prod.get("nome"))
            title_hint = pod_by_title.get(tnorm) if tnorm else None
            missing_in_pod.append(
                {
                    "uuid": prod["uuid"],
                    "codigo": prod["codigo"],
                    "isbn": prod["isbn"],
                    "nome": prod["nome"],
                    "autor": prod.get("autor", ""),
                    "selo_editorial": prod.get("selo_editorial", ""),
                    "preco_concordia": prod.get("preco_concordia"),
                    "sincronizado_pod_attr": prod.get("sincronizado_pod_attr", ""),
                    "possible_title_match_in_pod": (
                        {
                            "idRepositorio": title_hint.get("idRepositorio"),
                            "titulo": title_hint.get("titulo"),
                            "referenciaFornecedor": title_hint.get("referenciaFornecedor"),
                        }
                        if title_hint
                        else None
                    ),
                }
            )
            continue

        matched_pod_ids.add(pod_item.get("idRepositorio"))
        detail = pod_item.get("detail") or {}
        preco_pod = _to_float(detail.get("precoVenda") or pod_item.get("precoVenda") or detail.get("preco"))
        preco_sugerido = _to_float(detail.get("precoSugerido") or pod_item.get("precoSugerido"))
        preco_min_oficial = _to_float(pod_item.get("precoMinimoOficial"))
        custo_pod = _to_float(detail.get("custo") or pod_item.get("custo"))
        royalties_pod = _to_float(detail.get("royalties") or pod_item.get("royalties"))
        tabela_valores = detail.get("tabelaValores") or []
        precificacao_pendente = bool(detail.get("precificacaoPendente") or pod_item.get("precificacaoPendente"))
        pod_status = str(pod_item.get("status") or "")

        flags = _evaluate_pricing_flags(
            preco_concordia=prod.get("preco_concordia"),
            preco_pod=preco_pod,
            preco_sugerido=preco_sugerido,
            preco_minimo_oficial=preco_min_oficial,
            precificacao_pendente=precificacao_pendente,
            pod_status=pod_status,
        )

        piso_efetivo = preco_min_oficial if preco_min_oficial is not None else preco_sugerido
        repasse_estimado = round(preco_pod * commission_rate, 2) if preco_pod is not None else None
        margem_sobre_minimo = (
            round(preco_pod - piso_efetivo, 2)
            if (preco_pod is not None and piso_efetivo is not None)
            else None
        )

        matched.append(
            {
                "uuid": prod["uuid"],
                "nome": prod["nome"],
                "isbn": prod["isbn"] or prod["codigo_norm"],
                "selo_editorial": prod.get("selo_editorial", ""),
                "idRepositorio": pod_item.get("idRepositorio"),
                "pod_status": pod_status,
                "precificacao_pendente": precificacao_pendente,
                "preco_concordia": prod.get("preco_concordia"),
                "preco_custo_concordia": prod.get("preco_custo_concordia"),
                "preco_pod": preco_pod,
                "preco_sugerido_pod": preco_sugerido,
                "preco_minimo_oficial_pod": preco_min_oficial,
                "margem_sobre_piso_pod": margem_sobre_minimo,
                "custo_impressao_pod": custo_pod,
                "royalties_pod": royalties_pod,
                "tabela_valores_pod": tabela_valores,
                "repasse_estimado_30pct": repasse_estimado,
                "paginas_total": detail.get("numerodePaginas"),
                "paginas_pb": detail.get("numerodepgsPB"),
                "paginas_cor": detail.get("numerodePaginasCOR"),
                "formato": detail.get("formatocm") or pod_item.get("formatocm"),
                "papel_miolo": detail.get("papelMiolo") or pod_item.get("papelMiolo"),
                "flags": flags,
            }
        )

    pod_only: List[Dict[str, Any]] = []
    for item in pod_items:
        if item.get("idRepositorio") in matched_pod_ids:
            continue
        detail = item.get("detail") or {}
        pod_only.append(
            {
                "idRepositorio": item.get("idRepositorio"),
                "referenciaFornecedor": item.get("referenciaFornecedor"),
                "isbn": item.get("isbn"),
                "titulo": item.get("titulo"),
                "status": item.get("status"),
                "preco_pod": _to_float(detail.get("precoVenda") or item.get("precoVenda")),
                "preco_sugerido_pod": _to_float(detail.get("precoSugerido") or item.get("precoSugerido")),
                "preco_minimo_oficial_pod": _to_float(item.get("precoMinimoOficial")),
            }
        )

    summary = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "concordia_active_count": len(concordia_products),
        "pod_total_count": len(pod_items),
        "matched_count": len(matched),
        "missing_in_pod_count": len(missing_in_pod),
        "pod_only_count": len(pod_only),
        "below_pod_min_count": sum(1 for m in matched if "BELOW_POD_MIN" in m["flags"]),
        "price_mismatch_count": sum(1 for m in matched if "CONCORDIA_POD_MISMATCH" in m["flags"]),
        "pod_error_count": sum(1 for m in matched if "POD_ERROR" in m["flags"]),
        "ok_count": sum(1 for m in matched if m["flags"] == ["OK"]),
        "custo_field_populated_count": sum(1 for m in matched if m["custo_impressao_pod"] is not None),
    }

    return {
        "summary": summary,
        "missing_in_pod": missing_in_pod,
        "matched": matched,
        "pod_only": pod_only,
    }


def _fmt_brl(val: Optional[float]) -> str:
    if val is None:
        return "—"
    return f"R$ {val:.2f}".replace(".", ",")


def render_markdown_report(report: Dict[str, Any]) -> str:
    """Formata o resultado da reconciliação em Markdown legível."""
    s = report["summary"]
    lines: List[str] = [
        "# Auditoria de Catálogo PoD (UmLivro) × Concordia (Ativos)",
        "",
        f"Gerado em: `{s['generated_at']}`",
        "",
        "## Resumo Executivo",
        "",
        f"- **Ativos no Concordia (`catalogo` + `situacao='A'`):** {s['concordia_active_count']}",
        f"- **Registros no Portal PoD:** {s['pod_total_count']}",
        f"- **Ativos sincronizados (match por ISBN/SKU):** {s['matched_count']}",
        f"- **Ativos faltando subir no PoD:** {s['missing_in_pod_count']}",
        f"- **No PoD mas fora dos Ativos do Concordia (inativos/legados/SKU divergente):** {s['pod_only_count']}",
        f"- **Preços OK (alinhados e >= mínimo PoD):** {s['ok_count']}",
        f"- **Preços abaixo do mínimo PoD (`BELOW_POD_MIN`):** {s['below_pod_min_count']}",
        f"- **Divergência de preço Concordia × PoD (`CONCORDIA_POD_MISMATCH`):** {s['price_mismatch_count']}",
        f"- **Itens com erro de status no PoD (`POD_ERROR`):** {s['pod_error_count']}",
        "",
        "> **Nota sobre Preço de Impressão no PoD:** Na conta da Editora Companhia de Jesus no Portal PoD, ",
        f"> os campos `custo` e `tabelaValores` retornam vazios em {s['matched_count'] - s['custo_field_populated_count']}/{s['matched_count']} livros ",
        "> (modelo de operação por comissão ~30% sobre preço de capa). Em contrapartida, o PoD expõe `precoSugerido` e o endpoint ",
        "> oficial `/validar-preco-capa` (`precoMinimo`), que garante o piso mínimo de impressão/operação permitido para cada ficha técnica.",
        "",
    ]

    lines.append("## 1. Ativos do Concordia faltando subir no PoD")
    lines.append("")
    if not report["missing_in_pod"]:
        lines.append("Nenhum livro ativo faltando.")
    else:
        lines.append("| ISBN / Código | Título | Selo | Preço Concordia | Observação |")
        lines.append("|---|---|---|---|---|")
        for m in report["missing_in_pod"]:
            obs = ""
            if m.get("possible_title_match_in_pod"):
                pm = m["possible_title_match_in_pod"]
                obs = f"Possível match por título no PoD (SKU {pm['referenciaFornecedor']})"
            lines.append(
                f"| `{m['isbn'] or m['codigo']}` | {m['nome']} | {m['selo_editorial'] or '—'} | {_fmt_brl(m['preco_concordia'])} | {obs or 'Não encontrado no PoD'} |"
            )

    lines.extend(["", "## 2. Alertas de Preço e Status no PoD (Ativos Matched)", ""])
    alerts = [m for m in report["matched"] if m["flags"] != ["OK"]]
    if not alerts:
        lines.append("Nenhum alerta encontrado — todos os preços e status estão OK.")
    else:
        lines.append("| ISBN | Título | Concordia | PoD Venda | Piso PoD (Min/Sug) | Dif. Piso | Repasse Est. (30%) | Flags |")
        lines.append("|---|---|---:|---:|---:|---:|---:|---|")
        for m in alerts:
            piso = m["preco_minimo_oficial_pod"] if m["preco_minimo_oficial_pod"] is not None else m["preco_sugerido_pod"]
            lines.append(
                f"| `{m['isbn']}` | {m['nome']} | {_fmt_brl(m['preco_concordia'])} | {_fmt_brl(m['preco_pod'])} | "
                f"{_fmt_brl(piso)} | {_fmt_brl(m['margem_sobre_piso_pod'])} | {_fmt_brl(m['repasse_estimado_30pct'])} | "
                f"{', '.join(m['flags'])} |"
            )

    lines.extend(["", "## 3. Itens no PoD fora dos Ativos do Concordia", ""])
    if not report["pod_only"]:
        lines.append("Nenhum item extra no PoD.")
    else:
        lines.append("| ID PoD | SKU / ISBN | Título | Status PoD | Preço PoD | Sugerido PoD |")
        lines.append("|---|---|---|---|---:|---:|")
        for p in report["pod_only"]:
            lines.append(
                f"| {p['idRepositorio']} | `{p['referenciaFornecedor'] or p['isbn']}` | {p['titulo']} | {p['status']} | "
                f"{_fmt_brl(p['preco_pod'])} | {_fmt_brl(p['preco_sugerido_pod'])} |"
            )

    lines.extend(["", "## 4. Tabela Completa de Preços (Todos os Ativos Matched)", ""])
    lines.append("| ISBN | Título | Págs (PB/Cor) | Concordia | PoD Venda | Mínimo Oficial | Sugerido | Repasse 30% | Flags |")
    lines.append("|---|---|---|---:|---:|---:|---:|---:|---|")
    for m in report["matched"]:
        pags = f"{m['paginas_total'] or '?'} ({m['paginas_pb'] or 0}/{m['paginas_cor'] or 0})"
        lines.append(
            f"| `{m['isbn']}` | {m['nome']} | {pags} | {_fmt_brl(m['preco_concordia'])} | {_fmt_brl(m['preco_pod'])} | "
            f"{_fmt_brl(m['preco_minimo_oficial_pod'])} | {_fmt_brl(m['preco_sugerido_pod'])} | "
            f"{_fmt_brl(m['repasse_estimado_30pct'])} | {', '.join(m['flags'])} |"
        )

    return "\n".join(lines) + "\n"


def run_audit(
    env_path: Path,
    output_dir: Path,
    browsers_dir: Optional[Path] = None,
    fetch_details: bool = True,
    validate_prices: bool = True,
    commission_rate: float = 0.30,
) -> Dict[str, Any]:
    """Executa auditoria completa e salva JSON + Markdown em `output_dir`."""
    concordia_products = fetch_concordia_active_catalog()
    pod_items = fetch_pod_catalog(
        env_path=env_path,
        browsers_dir=browsers_dir,
        fetch_details=fetch_details,
        validate_prices=validate_prices,
    )
    report = reconcile_catalogs(concordia_products, pod_items, commission_rate=commission_rate)

    output_dir.mkdir(parents=True, exist_ok=True)
    json_path = output_dir / "pod_audit_report.json"
    md_path = output_dir / "pod_audit_report.md"
    json_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    md_path.write_text(render_markdown_report(report), encoding="utf-8")
    return {"report": report, "json_path": json_path, "md_path": md_path}
