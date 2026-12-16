"""Operações de validação e sincronização Concordia × Portal PoD (dry-run por padrão)."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Set

import psycopg2

from pod_catalog_audit import API_ENV_PATH, POD_REPOS_URL, TENANT_ID, load_pg_url, norm_isbn
from pod_client import load_pod_credentials, login_pod_session

VALID_SYNC_MODES = ("validate", "prices", "synopsis", "paper-bw")


def is_bw_using_plana(row: Dict[str, Any]) -> bool:
    """Retorna True se o livro for 100% P&B mas estiver configurado com Plana no PoD."""
    cor = int(row.get("paginas_cor") or 0)
    pb = int(row.get("paginas_pb") or 0)
    papel = str(row.get("papel_miolo") or "").strip().lower()
    return cor == 0 and pb > 0 and "plana" in papel


def _filter_rows(rows: Iterable[Dict[str, Any]], isbns: Optional[Set[str]]) -> List[Dict[str, Any]]:
    if not isbns:
        return list(rows)
    return [r for r in rows if norm_isbn(r.get("isbn")) in isbns]


def plan_price_sync(
    matched_rows: Iterable[Dict[str, Any]],
    isbns: Optional[Set[str]] = None,
) -> List[Dict[str, Any]]:
    """Planeja ajustes de preço no PoD para livros abaixo do mínimo ou filtrados por ISBN."""
    changes: List[Dict[str, Any]] = []
    for row in _filter_rows(matched_rows, isbns):
        flags = set(row.get("flags") or [])
        if not isbns and "BELOW_POD_MIN" not in flags:
            continue
        conc = float(row.get("preco_concordia") or 0.0)
        pod_min = float(row.get("preco_minimo_oficial_pod") or 0.0)
        pod_cur = float(row.get("preco_pod") or 0.0)
        target = round(max(conc, pod_min), 2)
        if target > 0 and abs(target - pod_cur) >= 0.01:
            changes.append(
                {
                    "idRepositorio": row["idRepositorio"],
                    "isbn": norm_isbn(row.get("isbn")),
                    "titulo": row.get("nome") or "",
                    "field": "precoVenda",
                    "before": pod_cur,
                    "after": target,
                }
            )
    return changes


def plan_bw_paper_sync(
    matched_rows: Iterable[Dict[str, Any]],
    isbns: Optional[Set[str]] = None,
) -> List[Dict[str, Any]]:
    """Planeja migração de livros 100% P&B que usam Plana para Pólen no PoD."""
    changes: List[Dict[str, Any]] = []
    for row in _filter_rows(matched_rows, isbns):
        if not is_bw_using_plana(row):
            continue
        changes.append(
            {
                "idRepositorio": row["idRepositorio"],
                "isbn": norm_isbn(row.get("isbn")),
                "titulo": row.get("nome") or "",
                "field": "papelMiolo",
                "before": row.get("papel_miolo") or "",
                "after": "Pólen",
            }
        )
    return changes


def plan_synopsis_sync(
    matched_rows: Iterable[Dict[str, Any]],
    concordia_descriptions: Dict[str, str],
    pod_synopses: Dict[int, str],
    isbns: Optional[Set[str]] = None,
) -> List[Dict[str, Any]]:
    """Planeja atualização de sinopse no PoD a partir da descrição do Concordia."""
    changes: List[Dict[str, Any]] = []
    for row in _filter_rows(matched_rows, isbns):
        rid = int(row["idRepositorio"])
        uuid = str(row.get("uuid") or "")
        desc = (concordia_descriptions.get(uuid) or "").strip()
        if not desc:
            continue
        current = (pod_synopses.get(rid) or "").strip()
        if desc != current:
            changes.append(
                {
                    "idRepositorio": rid,
                    "isbn": norm_isbn(row.get("isbn")),
                    "titulo": row.get("nome") or "",
                    "field": "sinopse",
                    "before": current[:120],
                    "after": desc[:120],
                    "full_after": desc,
                }
            )
    return changes


def validate_catalog_rules(report: Dict[str, Any]) -> Dict[str, Any]:
    """Valida regras da editora sobre o relatório de auditoria PoD × Concordia."""
    matched = report.get("matched") or []
    below_min = [r for r in matched if "BELOW_POD_MIN" in (r.get("flags") or [])]
    pod_error = [r for r in matched if "POD_ERROR" in (r.get("flags") or [])]
    bw_plana = [r for r in matched if is_bw_using_plana(r)]
    mismatch = [r for r in matched if "CONCORDIA_POD_MISMATCH" in (r.get("flags") or [])]
    return {
        "mode": "validate",
        "execute": False,
        "summary": report.get("summary") or {},
        "counts": {
            "below_pod_min": len(below_min),
            "pod_error": len(pod_error),
            "bw_using_plana": len(bw_plana),
            "price_mismatch": len(mismatch),
        },
        "below_pod_min": [{"idRepositorio": r["idRepositorio"], "isbn": r["isbn"], "nome": r["nome"]} for r in below_min],
        "pod_error": [{"idRepositorio": r["idRepositorio"], "isbn": r["isbn"], "nome": r["nome"]} for r in pod_error],
        "bw_using_plana": [{"idRepositorio": r["idRepositorio"], "isbn": r["isbn"], "nome": r["nome"]} for r in bw_plana],
        "changes": [],
        "applied": [],
        "errors": [],
    }


def _fetch_concordia_descriptions(
    uuids: List[str],
    api_env_path: Path = API_ENV_PATH,
    tenant_id: str = TENANT_ID,
) -> Dict[str, str]:
    if not uuids:
        return {}
    pg = psycopg2.connect(load_pg_url(api_env_path), sslmode="require")
    try:
        cur = pg.cursor()
        cur.execute(
            """
            SELECT uuid::text, COALESCE(descricao, '')
            FROM app.produtos
            WHERE tenant_id = %s::uuid
              AND uuid = ANY(%s::uuid[])
              AND deleted_at IS NULL
            """,
            (tenant_id, uuids),
        )
        return {str(u): str(d or "") for u, d in cur.fetchall()}
    finally:
        pg.close()


def _apply_pod_changes(
    changes: List[Dict[str, Any]],
    env_path: Path,
    browsers_dir: Optional[Path],
    validate_price: bool = False,
) -> Dict[str, Any]:
    if browsers_dir and browsers_dir.is_dir() and "PLAYWRIGHT_BROWSERS_PATH" not in os.environ:
        os.environ["PLAYWRIGHT_BROWSERS_PATH"] = str(browsers_dir)
    from playwright.sync_api import sync_playwright

    username, password = load_pod_credentials(env_path)
    applied: List[Dict[str, Any]] = []
    errors: List[Dict[str, Any]] = []
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        try:
            page = browser.new_page()
            if not login_pod_session(page, username, password):
                raise RuntimeError("Falha no login do Portal PoD.")
            page.goto(POD_REPOS_URL, wait_until="networkidle", timeout=30000)
            for ch in changes:
                rid = int(ch["idRepositorio"])
                res = page.evaluate(
                    """async ({rid, field, value, validatePrice}) => {
                        const g = await fetch(`/app/consulta/repositorios/${rid}`);
                        if (!g.ok) return {ok: false, status: g.status, text: await g.text()};
                        const data = await g.json();
                        if (field === 'precoVenda') {
                            data.precoVenda = value;
                            data.preco = value;
                            if (validatePrice) {
                                const vc = await fetch('/app/consulta/repositorios/validar-preco-capa', {
                                    method: 'POST',
                                    headers: {'Content-Type': 'application/json'},
                                    body: JSON.stringify(data),
                                });
                                if (!vc.ok) return {ok: false, status: vc.status, text: await vc.text()};
                            }
                        } else if (field === 'papelMiolo') {
                            data.papelMiolo = value;
                        } else if (field === 'sinopse') {
                            data.sinopse = value;
                        }
                        const put = await fetch(`/app/consulta/repositorios/${rid}`, {
                            method: 'PUT',
                            headers: {'Content-Type': 'application/json; charset=UTF-8'},
                            body: JSON.stringify(data),
                        });
                        return {ok: put.ok, status: put.status, text: put.ok ? '' : await put.text()};
                    }""",
                    {
                        "rid": rid,
                        "field": ch["field"],
                        "value": ch.get("full_after", ch["after"]),
                        "validatePrice": validate_price,
                    },
                )
                if res.get("ok"):
                    applied.append({"idRepositorio": rid, "isbn": ch["isbn"], "field": ch["field"]})
                else:
                    errors.append({"idRepositorio": rid, "isbn": ch["isbn"], "error": res.get("text") or res.get("status")})
        finally:
            browser.close()
    return {"applied": applied, "errors": errors}


def run_pod_sync(
    mode: str,
    report_path: Path,
    env_path: Path,
    browsers_dir: Optional[Path] = None,
    isbns: Optional[List[str]] = None,
    execute: bool = False,
) -> Dict[str, Any]:
    """Executa validação ou sincronização (dry-run por padrão) entre Concordia e Portal PoD."""
    if mode not in VALID_SYNC_MODES:
        raise ValueError(f"Modo inválido '{mode}'. Use: {', '.join(VALID_SYNC_MODES)}")
    if not report_path.is_file():
        raise FileNotFoundError(f"Relatório de auditoria não encontrado: {report_path}")

    report = json.loads(report_path.read_text(encoding="utf-8"))
    if mode == "validate":
        return validate_catalog_rules(report)

    matched = report.get("matched") or []
    isbn_set = {norm_isbn(x) for x in (isbns or []) if norm_isbn(x)} or None

    if mode == "prices":
        changes = plan_price_sync(matched, isbns=isbn_set)
    elif mode == "paper-bw":
        changes = plan_bw_paper_sync(matched, isbns=isbn_set)
    else:
        target_rows = _filter_rows(matched, isbn_set)
        uuids = [str(r["uuid"]) for r in target_rows if r.get("uuid")]
        conc_desc = _fetch_concordia_descriptions(uuids)
        if browsers_dir and browsers_dir.is_dir() and "PLAYWRIGHT_BROWSERS_PATH" not in os.environ:
            os.environ["PLAYWRIGHT_BROWSERS_PATH"] = str(browsers_dir)
        from playwright.sync_api import sync_playwright

        username, password = load_pod_credentials(env_path)
        pod_synopses: Dict[int, str] = {}
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            try:
                page = browser.new_page()
                if not login_pod_session(page, username, password):
                    raise RuntimeError("Falha no login do Portal PoD.")
                for row in target_rows:
                    rid = int(row["idRepositorio"])
                    txt = page.evaluate(
                        f"async () => {{ const r = await fetch('/app/consulta/repositorios/{rid}'); if (!r.ok) return ''; const d = await r.json(); return d.sinopse || ''; }}"
                    )
                    pod_synopses[rid] = str(txt or "")
            finally:
                browser.close()
        changes = plan_synopsis_sync(target_rows, conc_desc, pod_synopses, isbns=isbn_set)

    if not execute or not changes:
        return {"mode": mode, "execute": execute, "changes": changes, "applied": [], "errors": []}

    outcome = _apply_pod_changes(
        changes=changes,
        env_path=env_path,
        browsers_dir=browsers_dir,
        validate_price=(mode == "prices"),
    )
    return {"mode": mode, "execute": True, "changes": changes, **outcome}
