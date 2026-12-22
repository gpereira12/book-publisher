"""CLI da etapa 6-publish: coleta de links e preview de sync de Landing Page."""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path
from typing import Any, Dict, List

PUBLISH_DIR = Path(__file__).resolve().parent
PROFILE_DIR = PUBLISH_DIR / ".playwright_profile" / "amazon"
POD_PROFILE_DIR = PUBLISH_DIR / ".playwright_profile" / "pod"
POD_LOGIN_URL = "https://portal.umlivro.com.br/login"
CBL_PROFILE_DIR = PUBLISH_DIR / ".playwright_profile" / "cbl"
CBL_LOGIN_URL = "https://www.cblservicos.org.br/SignIn?ReturnUrl=%2Fservicos%2F"
LOCAL_BROWSERS_DIR = PUBLISH_DIR.parent / ".cache" / "playwright"
if str(PUBLISH_DIR) not in sys.path:
    sys.path.insert(0, str(PUBLISH_DIR))


def _configure_playwright_path() -> None:
    if LOCAL_BROWSERS_DIR.is_dir() and "PLAYWRIGHT_BROWSERS_PATH" not in os.environ:
        os.environ["PLAYWRIGHT_BROWSERS_PATH"] = str(LOCAL_BROWSERS_DIR)

from cbl_isbn import (  # noqa: E402
    apply_isbn_and_generate_barcode,
    check_cbl_isbn_status,
    init_cbl_manifest,
    inspect_cbl_portal,
    list_workspace_books,
    register_book_on_cbl,
)
from pem_quote import audit_pem_portal, quote_book_on_pem  # noqa: E402
from link_collectors import (  # noqa: E402
    LinkCandidate,
    collect_amazon_sitestripe_url,
    collect_ecclesiae_url,
    collect_umlivro_url,
    is_valid_channel_url,
)
from lp_engine import build_book_lp_assets  # noqa: E402
from lp_sync import sync_landing_page_seller_urls  # noqa: E402
from okf_ftp_sync import plan_okf_ftp_sync, write_okf_ftp_plan  # noqa: E402
from okf_lp_bridge import build_storefront_lp_yaml_from_okf  # noqa: E402
from pod_catalog_audit import resolve_tenant_id, run_audit  # noqa: E402
from pod_client import inspect_pod_portal  # noqa: E402
from pod_ftp_backup import DEFAULT_LIVROS_ROOT, parse_selo_dirs_arg, write_ftp_backup_plan  # noqa: E402
from pod_sync_ops import VALID_SYNC_MODES, run_pod_sync  # noqa: E402
from pod_upload import init_manifest_from_concordia, upload_book_to_pod  # noqa: E402
from publish_verifier import verify_publish  # noqa: E402


def resolve_profile_dir(kind: str, profile: str | None = None, account: str | None = None) -> Path:
    """Resolve diretório de perfil Playwright para `amazon`, `pod` ou `cbl`."""
    raw = (profile if profile is not None else account) or "default"
    clean = raw.strip()
    if not clean or clean == "default":
        return PUBLISH_DIR / ".playwright_profile" / kind
    safe = re.sub(r"[^a-zA-Z0-9._-]+", "-", clean).strip("-")
    if not safe or safe == "default":
        return PUBLISH_DIR / ".playwright_profile" / kind
    return PUBLISH_DIR / ".playwright_profile" / f"{kind}-{safe}"


def resolve_env_path(env_file: Path | None) -> Path:
    """Resolve caminho do arquivo .env (padrão: 6-publish/.env.local)."""
    if env_file is not None:
        return env_file.expanduser()
    return PUBLISH_DIR / ".env.local"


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


def cmd_login_amazon(profile_dir: Path = PROFILE_DIR) -> int:
    return _launch_login_browser(profile_dir, "https://www.amazon.com.br", "Amazon Associados")


def cmd_login_pod(url: str = POD_LOGIN_URL, profile_dir: Path = POD_PROFILE_DIR) -> int:
    return _launch_login_browser(profile_dir, url, "Portal PoD (UmLivro)")


def cmd_login_cbl(url: str = CBL_LOGIN_URL, profile_dir: Path = CBL_PROFILE_DIR) -> int:
    print("💡 Dica: marque a caixa 'Lembrar de mim?' ao entrar na CBL para manter a sessão salva.")
    return _launch_login_browser(profile_dir, url, "Portal CBL (ISBN)")


def cmd_collect_links(
    input_path: Path,
    output_path: Path,
    channels: List[str],
    limit: int | None,
    profile_dir: Path = PROFILE_DIR,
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

        profile_dir.mkdir(parents=True, exist_ok=True)
        pw = sync_playwright().start()
        pw_ctx = pw.chromium.launch_persistent_context(
            str(profile_dir),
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


def _add_multitenant_args(target: argparse.ArgumentParser, *, suppress_defaults: bool = False) -> None:
    kwargs: Dict[str, Any] = {"default": argparse.SUPPRESS} if suppress_defaults else {"default": None}
    target.add_argument("--env-file", type=Path, help="Arquivo .env alternativo (padrão: 6-publish/.env.local)", **kwargs)
    target.add_argument("--profile", help="Nome do perfil Playwright (.playwright_profile/{amazon,pod,cbl}-<profile>)", **kwargs)
    target.add_argument("--tenant-id", help="UUID do tenant no Concordia (sobrescreve CONCORDIA_TENANT_ID)", **kwargs)
    target.add_argument("--account", help="Identificador da conta/tenant editorial (ex: kalia, default)", **kwargs)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="hub.py publish", description="Operações de Catálogo & Distribuição")
    _add_multitenant_args(parser, suppress_defaults=False)
    sub_parent = argparse.ArgumentParser(add_help=False)
    _add_multitenant_args(sub_parent, suppress_defaults=True)

    sub = parser.add_subparsers(dest="action", required=True)

    sub.add_parser("login-amazon", parents=[sub_parent], help="Abre navegador persistente para login na Amazon Associados")

    p_pod = sub.add_parser("login-pod", parents=[sub_parent], help="Abre navegador persistente para login no Portal PoD (UmLivro)")
    p_pod.add_argument("--url", default=POD_LOGIN_URL)

    p_cbl_login = sub.add_parser("login-cbl", parents=[sub_parent], help="Abre navegador persistente para login no Portal CBL (ISBN)")
    p_cbl_login.add_argument("--url", default=CBL_LOGIN_URL)

    p_audit_cbl = sub.add_parser("audit-cbl", parents=[sub_parent], help="Inspeciona o Portal CBL autenticado e mapeia links/campos")
    p_audit_cbl.add_argument("--output", type=Path, default=PUBLISH_DIR / "cbl_portal_map.json")
    p_audit_cbl.add_argument("--headed", action="store_true", help="Abre navegador visível para login manual se necessário")

    p_init_cbl = sub.add_parser(
        "init-cbl-manifest",
        parents=[sub_parent],
        help="Gera manifesto YAML pré-preenchido para solicitar ISBN na CBL (sem código de barras)",
    )
    p_init_cbl.add_argument("--book-dir", required=True, help="Slug em inputs/ ou caminho do livro")
    p_init_cbl.add_argument("--output", type=Path, default=None)
    p_init_cbl.add_argument("--media-type", choices=["Impresso", "E-book"], default="Impresso")
    p_init_cbl.add_argument("--edition", type=int, default=1)
    p_init_cbl.add_argument("--pages", type=int, default=None)
    p_init_cbl.add_argument("--titular", default=None)

    p_reg_cbl = sub.add_parser(
        "register-cbl",
        parents=[sub_parent],
        help="Valida manifesto CBL (dry-run por padrão) e preenche solicitação com --execute (para antes do pagamento)",
    )
    p_reg_cbl.add_argument("--manifest", required=True, type=Path)
    p_reg_cbl.add_argument("--execute", action="store_true")
    p_reg_cbl.add_argument("--headless", action="store_true")
    p_reg_cbl.add_argument(
        "--submit-for-pix",
        action="store_true",
        help="Envia a solicitação na CBL e captura o PIX (exige --execute e --confirm-hash do relatório aprovado)",
    )
    p_reg_cbl.add_argument(
        "--confirm-hash",
        default=None,
        help="Hash manifest_hash retornado no dry-run após revisão do usuário",
    )

    p_apply_isbn = sub.add_parser(
        "apply-isbn",
        parents=[sub_parent],
        help="Grava ISBN emitido pela CBL no book_config.yaml e gera o código de barras EAN-13 SVG local",
    )
    p_apply_isbn.add_argument("--book-dir", required=True, help="Slug em inputs/ ou caminho do livro")
    p_apply_isbn.add_argument("--isbn", required=True, help="ISBN-10 ou ISBN-13 emitido pela CBL")
    p_apply_isbn.add_argument("--barcode-out", type=Path, default=None)
    p_apply_isbn.add_argument("--manifest", type=Path, default=None)
    p_apply_isbn.add_argument("--concordia-uuid", default=None)

    p_check_isbn = sub.add_parser(
        "check-isbn",
        parents=[sub_parent],
        help="Consulta Minhas Publicações na CBL para verificar se o ISBN já foi emitido",
    )
    p_check_isbn.add_argument("--book-dir", required=True, help="Slug em inputs/ ou caminho do livro")
    p_check_isbn.add_argument(
        "--auto-apply",
        action="store_true",
        help="Aplica o ISBN e gera o barcode SVG automaticamente se já estiver emitido",
    )
    p_check_isbn.add_argument("--headed", action="store_true", help="Abre navegador visível")

    sub.add_parser("list-books", parents=[sub_parent], help="Lista livros em inputs/ com metadados prontos para CBL e PEM2")

    p_audit_pem = sub.add_parser("audit-pem", parents=[sub_parent], help="Autentica no PEM2 MetaBrasil e mapeia rotas/campos de cotação")
    p_audit_pem.add_argument("--output", type=Path, default=PUBLISH_DIR / "pem_portal_map.json")

    p_quote_pem = sub.add_parser("quote-pem", parents=[sub_parent], help="Calcula cotação PEM2 (+ estimativa PoD) ou abre navegador com --open-browser")
    p_quote_pem.add_argument("--book-dir", required=True, help="Slug em inputs/ ou caminho do livro")
    p_quote_pem.add_argument("--tiragem", type=int, default=None, help="Tiragem única (opcional; sobrepõe --tiragens)")
    p_quote_pem.add_argument("--tiragens", default="1,5,15,30", help="Lista separada por vírgula (ex: 1,5,15,30)")
    p_quote_pem.add_argument("--papel-miolo", default="Pólen Soft 80g")
    p_quote_pem.add_argument("--cor-miolo", default="1x1")
    p_quote_pem.add_argument("--cor-capa", default="4x0")
    p_quote_pem.add_argument("--papel-capa", default="Cartão Supremo 250g")
    p_quote_pem.add_argument("--laminacao", default="Fosca")
    p_quote_pem.add_argument("--orelha-mm", type=float, default=0.0)
    p_quote_pem.add_argument("--tecnologia", default="auto")
    p_quote_pem.add_argument("--papel-pod", default="auto")
    p_quote_pem.add_argument("--acabamento", default=None)
    p_quote_pem.add_argument("--tax-rate", type=float, default=2.64, help="Alíquota de imposto (%) sobre o repasse PoD")
    p_quote_pem.add_argument("--include-pod", action="store_true", help="Inclui estimativa de preço mínimo oficial no PoD")
    p_quote_pem.add_argument("--open-browser", action="store_true", help="Abre formulário visual no navegador em vez de calcular via API")
    p_quote_pem.add_argument("--execute", action="store_true")

    p_col = sub.add_parser("collect-links", parents=[sub_parent], help="Coleta links faltantes (Amazon, Ecclesiae, UmLivro)")
    p_col.add_argument("--input", required=True, type=Path)
    p_col.add_argument("--output", required=True, type=Path)
    p_col.add_argument("--channels", default="amazon,umlivro,ecclesiae")
    p_col.add_argument("--limit", type=int, default=None)

    p_prev = sub.add_parser("preview-lp-sync", parents=[sub_parent], help="Exibe preview de sincronização de seller-urls")
    p_prev.add_argument("--input", required=True, type=Path)

    p_audit_pod = sub.add_parser("audit-pod", parents=[sub_parent], help="Autentica headless no Portal PoD e mapeia rotas")
    p_audit_pod.add_argument("--output", type=Path, default=PUBLISH_DIR / "pod_portal_map.json")

    p_audit_cat = sub.add_parser(
        "audit-pod-catalog",
        parents=[sub_parent],
        help="Cruza PoD × Concordia (Ativos) e valida preços mínimos e divergências",
    )
    p_audit_cat.add_argument("--output-dir", type=Path, default=PUBLISH_DIR / "reports")
    p_audit_cat.add_argument("--no-details", action="store_true")
    p_audit_cat.add_argument("--commission-rate", type=float, default=0.30)

    p_init_man = sub.add_parser(
        "init-pod-manifest",
        parents=[sub_parent],
        help="Gera manifesto YAML pré-preenchido do Concordia para subir livro no PoD",
    )
    p_init_man.add_argument("--isbn", required=True)
    p_init_man.add_argument("--output", type=Path, default=None)
    p_init_man.add_argument("--publisher", default=None, help="Nome da editora/selo para o manifesto PoD")
    p_init_man.add_argument("--category", default=None, help="Categoria principal no PoD (ex: DIDATICOS, RELIGIAO)")

    p_upload = sub.add_parser(
        "upload-pod",
        parents=[sub_parent],
        help="Valida manifesto no PoD (dry-run por padrão) e sobe livro com --execute",
    )
    p_upload.add_argument("--manifest", required=True, type=Path)
    p_upload.add_argument("--execute", action="store_true")
    p_upload.add_argument("--allow-overwrite", action="store_true")
    p_upload.add_argument("--update-repo-id", type=int, default=None)
    p_upload.add_argument("--publisher", default=None, help="Sobrescreve campo editora do manifesto")
    p_upload.add_argument("--category", default=None, help="Sobrescreve categoria1 do manifesto")

    p_verify = sub.add_parser(
        "verify",
        parents=[sub_parent],
        help="Executa Verify Gate de publicação (LP YAML, HTTP 200 e Concórdia/PoD)",
    )
    p_verify.add_argument("--book-dir", required=True, help="Slug em inputs/ ou caminho do livro")
    p_verify.add_argument("--strict", action="store_true", help="Retorna exit code 2 se algum gate reprovar")
    p_verify.add_argument("--lp-yaml", type=Path, default=None, help="Caminho explícito do YAML da Landing Page")

    p_lp = sub.add_parser("build-lp-assets", parents=[sub_parent], help="Extrai páginas internas e capa via engine catalogo-backoffice")
    p_lp.add_argument("--miolo", required=True, type=Path)
    p_lp.add_argument("--cover", type=Path, default=None)
    p_lp.add_argument("--output-dir", required=True, type=Path)

    p_ftp = sub.add_parser(
        "plan-ftp-backup",
        parents=[sub_parent],
        help="Escaneia pastas por selo/nível ou modo plano e gera plano de backup FTP",
    )
    p_ftp.add_argument("--livros-root", type=Path, default=DEFAULT_LIVROS_ROOT)
    p_ftp.add_argument("--output", type=Path, default=PUBLISH_DIR / "reports" / "ftp_backup_plan.json")
    p_ftp.add_argument("--selos", default="", help="Lista separada por vírgula (ex: TERCEIROS,COALA)")
    p_ftp.add_argument("--selo-dirs", default="", help="Mapeamento pasta=SELO separado por vírgula (ex: Infantil=INFANTIL,Fundamental=FUNDAMENTAL)")
    p_ftp.add_argument("--group-by-level", action="store_true", help="Agrupa dinamicamente pelas subpastas imediatas de --livros-root")
    p_ftp.add_argument("--flat", action="store_true", help="Escaneia --livros-root diretamente em modo plano (/<livro>/<isbn>_*.pdf)")

    p_sync_pod = sub.add_parser(
        "sync-pod",
        parents=[sub_parent],
        help="Valida ou sincroniza preços, sinopses e papel P&B no Portal PoD (dry-run por padrão)",
    )
    p_sync_pod.add_argument("--mode", required=True, choices=list(VALID_SYNC_MODES))
    p_sync_pod.add_argument("--isbns", default="", help="Lista separada por vírgula")
    p_sync_pod.add_argument("--execute", action="store_true")
    p_sync_pod.add_argument("--report", type=Path, default=PUBLISH_DIR / "reports" / "pod_audit_report.json")

    p_okf_ftp = sub.add_parser(
        "plan-okf-ftp",
        parents=[sub_parent],
        help="Gera plano dry-run de sync FTP Concordia para bundle OKF + imagens + PDFs",
    )
    p_okf_ftp.add_argument("--book-dir", required=True, help="Slug em inputs/ ou caminho do livro OKF")
    p_okf_ftp.add_argument("--output", type=Path, default=None, help="Grava plano JSON no arquivo informado")
    p_okf_ftp.add_argument("--selo", default=None, help="Sobrescreve a pasta de selo no FTP")
    p_okf_ftp.add_argument("--no-pdfs", action="store_true", help="Ignora PDFs finais em outputs/<slug>/")
    p_okf_ftp.add_argument("--no-universe", action="store_true", help="Ignora arquivos OKF do universo pai")
    p_okf_ftp.add_argument("--state", type=Path, default=None, help="JSON de estado anterior para sync incremental")

    p_okf_lp = sub.add_parser(
        "build-lp-from-okf",
        parents=[sub_parent],
        help="Gera YAML canônico de Landing Page do storefront a partir de um bundle OKF",
    )
    p_okf_lp.add_argument("--book-dir", required=True, help="Slug em inputs/ ou caminho do livro OKF")
    p_okf_lp.add_argument("--output", type=Path, default=None, help="Grava YAML gerado no caminho informado")
    p_okf_lp.add_argument("--asset-base-url", default=None, help="Sobrescreve asset-base-url no YAML")
    return parser


def main(argv: List[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    env_path = resolve_env_path(getattr(args, "env_file", None))
    profile_arg = getattr(args, "profile", None)
    account_arg = getattr(args, "account", None)
    tenant_id_arg = getattr(args, "tenant_id", None)

    amazon_profile_dir = resolve_profile_dir("amazon", profile_arg, account_arg)
    pod_profile_dir = resolve_profile_dir("pod", profile_arg, account_arg)
    cbl_profile_dir = resolve_profile_dir("cbl", profile_arg, account_arg)

    if args.action == "login-amazon":
        return cmd_login_amazon(amazon_profile_dir)
    if args.action == "login-pod":
        return cmd_login_pod(args.url, pod_profile_dir)
    if args.action == "login-cbl":
        return cmd_login_cbl(args.url, cbl_profile_dir)
    if args.action == "audit-cbl":
        return inspect_cbl_portal(
            cbl_profile_dir,
            args.output,
            LOCAL_BROWSERS_DIR,
            env_path=env_path,
            headless=not args.headed,
        )
    if args.action == "init-cbl-manifest":
        out = init_cbl_manifest(
            args.book_dir,
            output_path=args.output,
            media_type=args.media_type,
            edition=args.edition,
            pages=args.pages,
            titular=args.titular,
        )
        print(f"✅ Manifesto CBL gerado em: {out}")
        return 0
    if args.action == "register-cbl":
        res = register_book_on_cbl(
            manifest_path=args.manifest,
            profile_dir=cbl_profile_dir,
            browsers_dir=LOCAL_BROWSERS_DIR,
            env_path=env_path,
            execute=args.execute,
            headless=args.headless,
            submit_for_pix=args.submit_for_pix,
            confirm_hash=args.confirm_hash,
        )
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0
    if args.action == "apply-isbn":
        res = apply_isbn_and_generate_barcode(
            args.book_dir,
            args.isbn,
            barcode_out=args.barcode_out,
            manifest_path=args.manifest,
            concordia_product_uuid=args.concordia_uuid,
        )
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0
    if args.action == "check-isbn":
        res = check_cbl_isbn_status(
            args.book_dir,
            profile_dir=cbl_profile_dir,
            browsers_dir=LOCAL_BROWSERS_DIR,
            env_path=env_path,
            headless=not args.headed,
            auto_apply=args.auto_apply,
        )
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0
    if args.action == "list-books":
        print(json.dumps(list_workspace_books(), ensure_ascii=False, indent=2))
        return 0
    if args.action == "audit-pem":
        return audit_pem_portal(env_path, args.output, LOCAL_BROWSERS_DIR)
    if args.action == "quote-pem":
        tiragens_arg = args.tiragem if args.tiragem is not None else args.tiragens
        res = quote_book_on_pem(
            args.book_dir,
            env_path=env_path,
            browsers_dir=LOCAL_BROWSERS_DIR,
            execute=args.execute,
            tiragens=tiragens_arg,
            include_pod=args.include_pod,
            open_browser=args.open_browser,
            papel_miolo=args.papel_miolo,
            cor_miolo=args.cor_miolo,
            cor_capa=args.cor_capa,
            papel_capa=args.papel_capa,
            laminacao=args.laminacao,
            orelha_mm=args.orelha_mm,
            tecnologia=args.tecnologia,
            papel_pod=args.papel_pod,
            acabamento=args.acabamento,
            tax_rate_pct=args.tax_rate,
        )
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0
    if args.action == "collect-links":
        channels = [c.strip().lower() for c in args.channels.split(",") if c.strip()]
        return cmd_collect_links(args.input, args.output, channels, args.limit, profile_dir=amazon_profile_dir)
    if args.action == "preview-lp-sync":
        return cmd_preview_lp_sync(args.input)
    if args.action == "audit-pod":
        return inspect_pod_portal(env_path, args.output, LOCAL_BROWSERS_DIR)
    if args.action == "audit-pod-catalog":
        res = run_audit(
            env_path=env_path,
            output_dir=args.output_dir,
            browsers_dir=LOCAL_BROWSERS_DIR,
            fetch_details=not args.no_details,
            validate_prices=not args.no_details,
            commission_rate=args.commission_rate,
            tenant_id=tenant_id_arg,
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
        resolved_tenant = resolve_tenant_id(tenant_id_arg, env_path=env_path)
        out = init_manifest_from_concordia(
            isbn=args.isbn,
            output_path=args.output,
            tenant_id=resolved_tenant,
            publisher=args.publisher,
            category=args.category,
        )
        print(f"✅ Manifesto gerado em: {out}")
        return 0
    if args.action == "upload-pod":
        res = upload_book_to_pod(
            manifest_path=args.manifest,
            env_path=env_path,
            browsers_dir=LOCAL_BROWSERS_DIR,
            execute=args.execute,
            allow_overwrite=args.allow_overwrite,
            update_repo_id=args.update_repo_id,
            publisher=args.publisher,
            category=args.category,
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
        selo_dirs = parse_selo_dirs_arg(args.selo_dirs)
        plan = write_ftp_backup_plan(
            output_path=args.output,
            livros_root=args.livros_root,
            selos=selos,
            selo_dirs=selo_dirs,
            group_by_level=args.group_by_level,
            flat=args.flat,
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
            env_path=env_path,
            browsers_dir=LOCAL_BROWSERS_DIR,
            isbns=isbn_list,
            execute=args.execute,
        )
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0
    if args.action == "plan-okf-ftp":
        plan = plan_okf_ftp_sync(
            args.book_dir,
            repo_root=PUBLISH_DIR.parent,
            selo_override=args.selo,
            include_universe=not args.no_universe,
            include_pdfs=not args.no_pdfs,
            previous_state_path=args.state,
        )
        if args.output is not None:
            out_path = write_okf_ftp_plan(plan, args.output)
            print(
                f"✅ Plano OKF FTP (dry-run) | selo={plan['selo']} | destino={plan['remote_root']} | "
                f"okf={plan['total_okf_files']} | imagens={plan['total_images']} | "
                f"pdfs={plan['total_pdfs']} | universo={plan['total_universe_files']} | "
                f"upload={plan['total_upload']} | skip={plan['total_skip_unchanged']}"
            )
            print(f"   Arquivo: {out_path}")
        else:
            print(json.dumps(plan, ensure_ascii=False, indent=2))
        return 0
    if args.action == "build-lp-from-okf":
        yaml_content = build_storefront_lp_yaml_from_okf(
            args.book_dir,
            asset_base_url=args.asset_base_url,
        )
        if args.output is not None:
            args.output.parent.mkdir(parents=True, exist_ok=True)
            args.output.write_text(yaml_content, encoding="utf-8")
            print(f"✅ Landing Page YAML gerada em: {args.output}")
        else:
            print(yaml_content, end="")
        return 0
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
