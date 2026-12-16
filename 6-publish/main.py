"""CLI da etapa 6-publish: coleta de links e preview de sync de Landing Page."""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any, Dict, List

PUBLISH_DIR = Path(__file__).resolve().parent
PROFILE_DIR = PUBLISH_DIR / ".playwright_profile" / "amazon"
POD_PROFILE_DIR = PUBLISH_DIR / ".playwright_profile" / "pod"
POD_LOGIN_URL = "https://portal.umlivro.com.br/login"
LOCAL_BROWSERS_DIR = PUBLISH_DIR.parent / ".cache" / "playwright"
if str(PUBLISH_DIR) not in sys.path:
    sys.path.insert(0, str(PUBLISH_DIR))


def _configure_playwright_path() -> None:
    if LOCAL_BROWSERS_DIR.is_dir() and "PLAYWRIGHT_BROWSERS_PATH" not in os.environ:
        os.environ["PLAYWRIGHT_BROWSERS_PATH"] = str(LOCAL_BROWSERS_DIR)

from link_collectors import (  # noqa: E402
    LinkCandidate,
    collect_amazon_sitestripe_url,
    collect_ecclesiae_url,
    collect_umlivro_url,
    is_valid_channel_url,
)
from lp_engine import build_book_lp_assets  # noqa: E402
from lp_sync import sync_landing_page_seller_urls  # noqa: E402
from pod_catalog_audit import run_audit  # noqa: E402
from pod_client import inspect_pod_portal  # noqa: E402
from pod_ftp_backup import DEFAULT_LIVROS_ROOT, write_ftp_backup_plan  # noqa: E402
from pod_sync_ops import VALID_SYNC_MODES, run_pod_sync  # noqa: E402
from pod_upload import init_manifest_from_concordia, upload_book_to_pod  # noqa: E402
from publish_verifier import verify_publish  # noqa: E402


def _launch_login_browser(profile_dir: Path, url: str, label: str) -> int:
    _configure_playwright_path()
    from playwright.sync_api import sync_playwright

    profile_dir.mkdir(parents=True, exist_ok=True)
    print(f"🔐 Abrindo Chromium com perfil persistente em: {profile_dir}")
    print(f"   Faça login em {label} e feche o navegador ao concluir.")
    with sync_playwright() as p:
        ctx = p.chromium.launch_persistent_context(str(profile_dir), headless=False)
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        page.goto(url, wait_until="domcontentloaded")
        ctx.wait_for_event("close", timeout=0)
    print(f"✅ Sessão {label} salva.")
    return 0


def cmd_login_amazon() -> int:
    return _launch_login_browser(PROFILE_DIR, "https://www.amazon.com.br", "Amazon Associados")


def cmd_login_pod(url: str = POD_LOGIN_URL) -> int:
    return _launch_login_browser(POD_PROFILE_DIR, url, "Portal PoD (UmLivro)")


def cmd_collect_links(
    input_path: Path,
    output_path: Path,
    channels: List[str],
    limit: int | None,
) -> int:
    products: List[Dict[str, Any]] = json.loads(input_path.read_text(encoding="utf-8"))
    if limit is not None:
        products = products[:limit]

    auto_ok: List[Dict[str, Any]] = []
    review: List[Dict[str, Any]] = []

    use_amazon = "amazon" in channels
    pw_ctx = None
    amazon_page = None
    if use_amazon:
        _configure_playwright_path()
        from playwright.sync_api import sync_playwright

        PROFILE_DIR.mkdir(parents=True, exist_ok=True)
        pw = sync_playwright().start()
        pw_ctx = pw.chromium.launch_persistent_context(
            str(PROFILE_DIR),
            headless=True,
            permissions=["clipboard-read", "clipboard-write"],
        )
        amazon_page = pw_ctx.pages[0] if pw_ctx.pages else pw_ctx.new_page()

    try:
        total = len(products)
        for idx, prod in enumerate(products, start=1):
            print(f"[{idx}/{total}] {prod.get('nome', '')}", flush=True)
            _process_product(prod, channels, amazon_page, auto_ok, review)
            _write_report(output_path, idx, auto_ok, review)
    finally:
        if pw_ctx is not None:
            pw_ctx.close()

    _write_report(output_path, len(products), auto_ok, review)
    print(f"✅ Relatório salvo em {output_path} | AUTO_OK={len(auto_ok)} | REVIEW={len(review)}")
    return 0


def _write_report(
    output_path: Path,
    total_scanned: int,
    auto_ok: List[Dict[str, Any]],
    review: List[Dict[str, Any]],
) -> None:
    report = {"total_scanned": total_scanned, "auto_ok": auto_ok, "review": review}
    output_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")


def _process_product(
    prod: Dict[str, Any],
    channels: List[str],
    amazon_page: Any,
    auto_ok: List[Dict[str, Any]],
    review: List[Dict[str, Any]],
) -> None:
    existing = prod.get("links") or {}
    isbn = str(prod.get("isbn") or "")
    title = str(prod.get("nome") or "")
    collected: Dict[str, str] = {}
    review_items: List[Dict[str, Any]] = []

    for ch in channels:
        if is_valid_channel_url(ch, str(existing.get(ch) or "")):
            continue
        cand = _collect_for_channel(ch, isbn, title, amazon_page)
        if cand.confidence == "AUTO_OK":
            collected[ch] = cand.url
        else:
            review_items.append(cand.to_dict())

    if collected:
        updated_lp = sync_landing_page_seller_urls(prod.get("landing_page_yaml"), collected)
        auto_ok.append(
            {
                "uuid": prod.get("uuid"),
                "nome": title,
                "isbn": isbn,
                "updates": collected,
                "landing_page_yaml_updated": updated_lp if prod.get("landing_page_yaml") else None,
            }
        )
    if review_items:
        review.append({"uuid": prod.get("uuid"), "nome": title, "isbn": isbn, "items": review_items})


def _collect_for_channel(ch: str, isbn: str, title: str, amazon_page: Any) -> LinkCandidate:
    if ch == "umlivro":
        return collect_umlivro_url(isbn, title)
    if ch == "ecclesiae":
        return collect_ecclesiae_url(isbn, title)
    if ch == "amazon":
        return collect_amazon_sitestripe_url(amazon_page, isbn, title)
    return LinkCandidate(ch, "", "NOT_FOUND", "none", f"Canal desconhecido: {ch}")


def cmd_preview_lp_sync(input_path: Path) -> int:
    report = json.loads(input_path.read_text(encoding="utf-8"))
    for entry in report.get("auto_ok", []):
        print(f"📘 {entry['nome']} ({entry['uuid']})")
        for k, v in (entry.get("updates") or {}).items():
            print(f"   - {k}: {v}")
        print(f"   - LP sincronizada: {'sim' if entry.get('landing_page_yaml_updated') else 'sem LP'}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="hub.py publish", description="Operações de Catálogo & Distribuição")
    sub = parser.add_subparsers(dest="action", required=True)

    sub.add_parser("login-amazon", help="Abre navegador persistente para login na Amazon Associados")

    p_pod = sub.add_parser("login-pod", help="Abre navegador persistente para login no Portal PoD (UmLivro)")
    p_pod.add_argument("--url", default=POD_LOGIN_URL)

    p_col = sub.add_parser("collect-links", help="Coleta links faltantes (Amazon, Ecclesiae, UmLivro)")
    p_col.add_argument("--input", required=True, type=Path)
    p_col.add_argument("--output", required=True, type=Path)
    p_col.add_argument("--channels", default="amazon,umlivro,ecclesiae")
    p_col.add_argument("--limit", type=int, default=None)

    p_prev = sub.add_parser("preview-lp-sync", help="Exibe preview de sincronização de seller-urls")
    p_prev.add_argument("--input", required=True, type=Path)

    p_audit_pod = sub.add_parser("audit-pod", help="Autentica headless no Portal PoD e mapeia rotas")
    p_audit_pod.add_argument("--output", type=Path, default=PUBLISH_DIR / "pod_portal_map.json")

    p_audit_cat = sub.add_parser(
        "audit-pod-catalog",
        help="Cruza PoD × Concordia (Ativos) e valida preços mínimos e divergências",
    )
    p_audit_cat.add_argument("--output-dir", type=Path, default=PUBLISH_DIR / "reports")
    p_audit_cat.add_argument("--no-details", action="store_true")
    p_audit_cat.add_argument("--commission-rate", type=float, default=0.30)

    p_init_man = sub.add_parser(
        "init-pod-manifest",
        help="Gera manifesto YAML pré-preenchido do Concordia para subir livro no PoD",
    )
    p_init_man.add_argument("--isbn", required=True)
    p_init_man.add_argument("--output", type=Path, default=None)

    p_upload = sub.add_parser(
        "upload-pod",
        help="Valida manifesto no PoD (dry-run por padrão) e sobe livro com --execute",
    )
    p_upload.add_argument("--manifest", required=True, type=Path)
    p_upload.add_argument("--execute", action="store_true")
    p_upload.add_argument("--allow-overwrite", action="store_true")
    p_upload.add_argument("--update-repo-id", type=int, default=None)

    p_verify = sub.add_parser(
        "verify",
        help="Executa Verify Gate de publicação (LP YAML, HTTP 200 e Concórdia/PoD)",
    )
    p_verify.add_argument("--book-dir", required=True, help="Slug em inputs/ ou caminho do livro")
    p_verify.add_argument("--strict", action="store_true", help="Retorna exit code 2 se algum gate reprovar")
    p_verify.add_argument("--lp-yaml", type=Path, default=None, help="Caminho explícito do YAML da Landing Page")

    p_lp = sub.add_parser("build-lp-assets", help="Extrai páginas internas e capa via engine catalogo-backoffice")
    p_lp.add_argument("--miolo", required=True, type=Path)
    p_lp.add_argument("--cover", type=Path, default=None)
    p_lp.add_argument("--output-dir", required=True, type=Path)

    p_ftp = sub.add_parser(
        "plan-ftp-backup",
        help="Escaneia pastas por selo e gera plano de backup FTP (/<SELO>/<ISBN>/...)",
    )
    p_ftp.add_argument("--livros-root", type=Path, default=DEFAULT_LIVROS_ROOT)
    p_ftp.add_argument("--output", type=Path, default=PUBLISH_DIR / "reports" / "ftp_backup_plan.json")
    p_ftp.add_argument("--selos", default="", help="Lista separada por vírgula (ex: TERCEIROS,COALA)")

    p_sync_pod = sub.add_parser(
        "sync-pod",
        help="Valida ou sincroniza preços, sinopses e papel P&B no Portal PoD (dry-run por padrão)",
    )
    p_sync_pod.add_argument("--mode", required=True, choices=list(VALID_SYNC_MODES))
    p_sync_pod.add_argument("--isbns", default="", help="Lista separada por vírgula")
    p_sync_pod.add_argument("--execute", action="store_true")
    p_sync_pod.add_argument("--report", type=Path, default=PUBLISH_DIR / "reports" / "pod_audit_report.json")
    return parser


def main(argv: List[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.action == "login-amazon":
        return cmd_login_amazon()
    if args.action == "login-pod":
        return cmd_login_pod(args.url)
    if args.action == "collect-links":
        channels = [c.strip().lower() for c in args.channels.split(",") if c.strip()]
        return cmd_collect_links(args.input, args.output, channels, args.limit)
    if args.action == "preview-lp-sync":
        return cmd_preview_lp_sync(args.input)
    if args.action == "audit-pod":
        return inspect_pod_portal(PUBLISH_DIR / ".env.local", args.output, LOCAL_BROWSERS_DIR)
    if args.action == "audit-pod-catalog":
        res = run_audit(
            env_path=PUBLISH_DIR / ".env.local",
            output_dir=args.output_dir,
            browsers_dir=LOCAL_BROWSERS_DIR,
            fetch_details=not args.no_details,
            validate_prices=not args.no_details,
            commission_rate=args.commission_rate,
        )
        s = res["report"]["summary"]
        print(
            f"✅ Auditoria concluída | Ativos Concordia={s['concordia_active_count']} | "
            f"PoD={s['pod_total_count']} | Matched={s['matched_count']} | "
            f"Faltando no PoD={s['missing_in_pod_count']} | "
            f"Abaixo do mínimo={s['below_pod_min_count']} | "
            f"Divergência preço={s['price_mismatch_count']}"
        )
        print(f"   Relatório MD:   {res['md_path']}")
        print(f"   Relatório JSON: {res['json_path']}")
        return 0
    if args.action == "init-pod-manifest":
        out = init_manifest_from_concordia(isbn=args.isbn, output_path=args.output)
        print(f"✅ Manifesto gerado em: {out}")
        return 0
    if args.action == "upload-pod":
        res = upload_book_to_pod(
            manifest_path=args.manifest,
            env_path=PUBLISH_DIR / ".env.local",
            browsers_dir=LOCAL_BROWSERS_DIR,
            execute=args.execute,
            allow_overwrite=args.allow_overwrite,
            update_repo_id=args.update_repo_id,
        )
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0
    if args.action == "verify":
        exit_code, receipt, receipt_path = verify_publish(
            args.book_dir,
            strict=args.strict,
            lp_yaml_path=args.lp_yaml,
        )
        print(f"📋 [Publish Verify] {receipt['editorial']['bookSlug']} -> status={str(receipt['status']).upper()}")
        for gate in receipt["gates"]:
            mark = "✅" if gate["status"] == "pass" else "❌"
            print(f"   {mark} {gate['name']}: {gate['detail']}")
        print(f"   📄 Receipt: {receipt_path}")
        return exit_code
    if args.action == "build-lp-assets":
        return build_book_lp_assets(args.miolo, args.cover, args.output_dir)
    if args.action == "plan-ftp-backup":
        selos = [s.strip().upper() for s in args.selos.split(",") if s.strip()] or None
        plan = write_ftp_backup_plan(
            output_path=args.output,
            livros_root=args.livros_root,
            selos=selos,
        )
        print(
            f"✅ Plano FTP gerado | pares={plan['total_pairs']} | "
            f"não pareados={plan['total_unpaired']} | por selo={plan['summary_by_selo']}"
        )
        print(f"   Arquivo: {args.output}")
        return 0
    if args.action == "sync-pod":
        isbn_list = [s.strip() for s in args.isbns.split(",") if s.strip()] or None
        res = run_pod_sync(
            mode=args.mode,
            report_path=args.report,
            env_path=PUBLISH_DIR / ".env.local",
            browsers_dir=LOCAL_BROWSERS_DIR,
            isbns=isbn_list,
            execute=args.execute,
        )
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
