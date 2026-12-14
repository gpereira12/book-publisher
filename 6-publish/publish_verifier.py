"""Verify Gate da etapa 6-publish: LP YAML Schema, Channel HTTP 200 e Reconciliação Concórdia × PoD."""

from __future__ import annotations

import re
import ssl
import sys
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Dict, List, Mapping, Optional

import certifi
import yaml

PUBLISH_DIR = Path(__file__).resolve().parent
REPO_ROOT = PUBLISH_DIR.parent
for _p in (str(REPO_ROOT), str(PUBLISH_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from link_collectors import USER_AGENT  # noqa: E402
from pod_catalog_audit import norm_isbn  # noqa: E402
from shared.book_config import load_book_config, resolve_book_dir  # noqa: E402
from shared.editorial_receipt import (  # noqa: E402
    GateResult,
    build_editorial_receipt,
    write_editorial_receipt,
)

SOFT_404_PATTERNS = (
    "pagina nao encontrada",
    "page not found",
    "produto nao encontrado",
    "erro 404",
    "error 404",
    "404 not found",
    "nao foi encontrado",
)

ACTIVE_STATUSES = {"ativo", "a", "active"}


@dataclass(frozen=True, slots=True)
class HttpResponse:
    """Resposta HTTP normalizada para validação determinística de canais."""

    url: str
    final_url: str
    status_code: int
    body: str = ""


@dataclass(frozen=True, slots=True)
class ConcordiaRecord:
    """Registro do catálogo Concórdia para reconciliação."""

    isbn: str
    status: str
    preco_venda: Optional[float]


@dataclass(frozen=True, slots=True)
class PodRecord:
    """Registro do catálogo PoD (UmLivro) para reconciliação."""

    isbn: str
    preco_venda: Optional[float]
    preco_minimo_pod: Optional[float]


@dataclass(frozen=True, slots=True)
class ReconciliationData:
    """Par de registros Concórdia × PoD para um ISBN."""

    concordia: Optional[ConcordiaRecord]
    pod: Optional[PodRecord]


HttpProvider = Callable[[str], HttpResponse]
ReconciliationProvider = Callable[[str], ReconciliationData]


def _strip_accents(text: str) -> str:
    raw = unicodedata.normalize("NFKD", text or "")
    return "".join(ch for ch in raw if not unicodedata.combining(ch))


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


def _is_valid_http_url(url: Any) -> bool:
    if not isinstance(url, str):
        return False
    clean = url.strip()
    if not clean:
        return False
    parsed = urllib.parse.urlparse(clean)
    return parsed.scheme in {"http", "https"} and bool(parsed.netloc)


def _extract_frontmatter_yaml(raw_text: str) -> tuple[Optional[Dict[str, Any]], Optional[str]]:
    """Extrai e valida frontmatter YAML. Retorna (dict, erro)."""
    if not raw_text or not raw_text.strip():
        return None, "arquivo LP YAML vazio"

    stripped = raw_text.lstrip()
    if not stripped.startswith("---"):
        return None, "frontmatter ausente (esperado delimitador '---')"

    lines = stripped.splitlines(keepends=True)
    yaml_text = stripped
    for idx in range(1, len(lines)):
        if lines[idx].strip() == "---":
            yaml_text = "".join(lines[1:idx])
            break

    try:
        parsed = yaml.safe_load(yaml_text)
    except yaml.YAMLError as exc:
        return None, f"YAML inválido: {exc}"

    if not isinstance(parsed, dict):
        return None, "frontmatter YAML deve ser um mapeamento (dict)"
    return parsed, None


def _extract_lp_title(data: Mapping[str, Any]) -> str:
    title = data.get("title")
    if isinstance(title, str) and title.strip():
        return title.strip()
    hero = data.get("hero-section")
    if isinstance(hero, Mapping):
        hero_title = hero.get("title")
        if isinstance(hero_title, str) and hero_title.strip():
            return hero_title.strip()
    return ""


def _extract_lp_price(data: Mapping[str, Any]) -> Optional[float]:
    for key in ("preco_venda", "preco-venda", "preco", "price"):
        if key in data:
            val = _to_float(data.get(key))
            if val is not None:
                return val
    hero = data.get("hero-section")
    if isinstance(hero, Mapping):
        for key in ("preco_venda", "preco-venda", "preco", "price"):
            if key in hero:
                val = _to_float(hero.get(key))
                if val is not None:
                    return val
    return None


def _extract_seller_urls(data: Mapping[str, Any]) -> tuple[Dict[str, str], List[str]]:
    """Valida e extrai `seller-urls` obrigatórias para os 3 canais."""
    errors: List[str] = []
    seller_urls = data.get("seller-urls")
    if not isinstance(seller_urls, Mapping):
        return {}, ["bloco 'seller-urls' ausente ou inválido"]

    extracted: Dict[str, str] = {}

    amazon_url = seller_urls.get("amazon-book")
    if not _is_valid_http_url(amazon_url):
        errors.append("seller-urls.amazon-book ausente ou inválido")
    else:
        extracted["amazon-book"] = str(amazon_url).strip()

    umlivro_url = seller_urls.get("umlivro-book")
    if not _is_valid_http_url(umlivro_url):
        errors.append("seller-urls.umlivro-book ausente ou inválido")
    else:
        extracted["umlivro-book"] = str(umlivro_url).strip()

    ecclesiae_url = seller_urls.get("ecclesiae-book")
    cedet_url = seller_urls.get("cedet-book")
    if _is_valid_http_url(ecclesiae_url):
        extracted["ecclesiae-book"] = str(ecclesiae_url).strip()
    elif _is_valid_http_url(cedet_url):
        extracted["cedet-book"] = str(cedet_url).strip()
    else:
        errors.append("seller-urls.ecclesiae-book/cedet-book ausente ou inválido")

    return extracted, errors


def validate_lp_yaml_schema(
    lp_text: str,
) -> tuple[GateResult, Optional[Dict[str, Any]]]:
    """Gate 1: valida frontmatter, title, isbn e seller-urls do YAML da Landing Page."""
    started = time.monotonic()
    data, parse_err = _extract_frontmatter_yaml(lp_text)
    if parse_err or data is None:
        return (
            GateResult(
                name="lp-yaml-schema",
                status="fail",
                detail=parse_err or "erro ao ler YAML",
                duration_ms=int((time.monotonic() - started) * 1000),
            ),
            None,
        )

    errors: List[str] = []
    title = _extract_lp_title(data)
    if not title:
        errors.append("campo 'title' ausente ou vazio")

    isbn_norm = norm_isbn(data.get("isbn"))
    if not isbn_norm or len(isbn_norm) not in (10, 13):
        errors.append("campo 'isbn' ausente ou inválido")

    urls, url_errors = _extract_seller_urls(data)
    errors.extend(url_errors)

    duration_ms = int((time.monotonic() - started) * 1000)
    if errors:
        return (
            GateResult(
                name="lp-yaml-schema",
                status="fail",
                detail="; ".join(errors),
                duration_ms=duration_ms,
            ),
            None,
        )

    parsed_info = {
        "title": title,
        "isbn": isbn_norm,
        "seller_urls": urls,
        "preco_lp": _extract_lp_price(data),
    }
    return (
        GateResult(
            name="lp-yaml-schema",
            status="pass",
            detail=f"schema válido para '{title}' (ISBN {isbn_norm}, {len(urls)} canais)",
            duration_ms=duration_ms,
        ),
        parsed_info,
    )


def fetch_url_real(url: str, timeout: int = 15) -> HttpResponse:
    """Client HTTP real com User-Agent válido e rastreamento de URL pós-redirect."""
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": USER_AGENT,
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        },
    )
    ctx = ssl.create_default_context(cafile=certifi.where())
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=ctx) as resp:
            body = resp.read(262144).decode("utf-8", errors="replace")
            return HttpResponse(
                url=url,
                final_url=resp.geturl() or url,
                status_code=int(getattr(resp, "status", 200)),
                body=body,
            )
    except urllib.error.HTTPError as exc:
        body = ""
        try:
            body = exc.read(65536).decode("utf-8", errors="replace")
        except Exception:
            pass
        return HttpResponse(
            url=url,
            final_url=exc.geturl() or url,
            status_code=int(exc.code),
            body=body,
        )
    except (urllib.error.URLError, OSError) as exc:
        return HttpResponse(url=url, final_url=url, status_code=0, body=str(exc))


def is_soft_404(body: str, final_url: str = "") -> bool:
    """Detecta páginas de erro soft-404 (ex.: 'Página não encontrada' com HTTP 200)."""
    normalized_url = urllib.parse.urlparse(final_url).path.rstrip("/").lower()
    if normalized_url.endswith("/404") or "/404/" in normalized_url:
        return True
    normalized_body = re.sub(r"\s+", " ", _strip_accents(body).lower())
    return any(pattern in normalized_body for pattern in SOFT_404_PATTERNS)


def validate_channel_http(
    seller_urls: Mapping[str, str],
    http_provider: Optional[HttpProvider] = None,
) -> GateResult:
    """Gate 2: exige HTTP 200 pós-redirect e ausência de soft-404 em todos os canais."""
    started = time.monotonic()
    if not seller_urls:
        return GateResult(
            name="channel-http-200",
            status="fail",
            detail="nenhuma URL de canal disponível (Gate 1 falhou)",
            duration_ms=int((time.monotonic() - started) * 1000),
        )

    fetcher = http_provider or fetch_url_real
    failures: List[str] = []
    for channel, url in seller_urls.items():
        resp = fetcher(url)
        if resp.status_code != 200:
            failures.append(f"{channel}: HTTP {resp.status_code} ({resp.final_url})")
        elif is_soft_404(resp.body, resp.final_url):
            failures.append(f"{channel}: soft-404 detectado em {resp.final_url}")

    duration_ms = int((time.monotonic() - started) * 1000)
    if failures:
        return GateResult(
            name="channel-http-200",
            status="fail",
            detail="; ".join(failures),
            duration_ms=duration_ms,
        )
    return GateResult(
        name="channel-http-200",
        status="pass",
        detail=f"{len(seller_urls)} canais responderam HTTP 200 sem soft-404",
        duration_ms=duration_ms,
    )


def fetch_concordia_pod_live(isbn: str) -> ReconciliationData:
    """Provider real que consulta Concórdia (Postgres) e Portal PoD para o ISBN."""
    from pod_catalog_audit import fetch_concordia_active_catalog, fetch_pod_catalog

    target_isbn = norm_isbn(isbn)
    concordia_rec: Optional[ConcordiaRecord] = None
    for prod in fetch_concordia_active_catalog():
        if target_isbn in (norm_isbn(prod.get("isbn")), norm_isbn(prod.get("codigo_norm"))):
            concordia_rec = ConcordiaRecord(
                isbn=norm_isbn(prod.get("isbn") or prod.get("codigo_norm")),
                status="ativo" if str(prod.get("situacao") or "").upper() == "A" else str(prod.get("situacao") or ""),
                preco_venda=_to_float(prod.get("preco_concordia")),
            )
            break

    pod_rec: Optional[PodRecord] = None
    browsers_dir = REPO_ROOT / ".cache" / "playwright"
    for item in fetch_pod_catalog(PUBLISH_DIR / ".env.local", browsers_dir=browsers_dir):
        detail = item.get("detail") or {}
        sku = norm_isbn(item.get("referenciaFornecedor") or detail.get("referenciaFornecedor"))
        item_isbn = norm_isbn(item.get("isbn") or detail.get("isbn"))
        if target_isbn in (sku, item_isbn):
            pod_rec = PodRecord(
                isbn=item_isbn or sku,
                preco_venda=_to_float(detail.get("precoVenda") or item.get("precoVenda") or detail.get("preco")),
                preco_minimo_pod=_to_float(
                    item.get("precoMinimoOficial") or detail.get("precoSugerido") or item.get("precoSugerido")
                ),
            )
            break

    return ReconciliationData(concordia=concordia_rec, pod=pod_rec)


def validate_concordia_reconciliation(
    lp_isbn: str,
    lp_preco: Optional[float],
    reconciliation_provider: Optional[ReconciliationProvider] = None,
) -> GateResult:
    """Gate 3: reconcilia ISBN, status ativo, piso PoD e divergência <= R$ 0,01."""
    started = time.monotonic()
    target_isbn = norm_isbn(lp_isbn)
    if not target_isbn:
        return GateResult(
            name="concordia-reconciliation",
            status="fail",
            detail="ISBN da LP ausente para reconciliação",
            duration_ms=int((time.monotonic() - started) * 1000),
        )

    provider = reconciliation_provider or fetch_concordia_pod_live
    data = provider(target_isbn)
    errors: List[str] = []

    if data.concordia is None:
        errors.append(f"ISBN {target_isbn} não encontrado no Concórdia")
    else:
        c_isbn = norm_isbn(data.concordia.isbn)
        if c_isbn != target_isbn:
            errors.append(f"ISBN divergente no Concórdia: {c_isbn} != {target_isbn}")
        if str(data.concordia.status or "").strip().lower() not in ACTIVE_STATUSES:
            errors.append(f"status no Concórdia não está ativo ({data.concordia.status!r})")
        if data.concordia.preco_venda is None:
            errors.append("preco_venda ausente no Concórdia")

    if data.pod is None:
        errors.append(f"ISBN {target_isbn} não encontrado no PoD")
    else:
        p_isbn = norm_isbn(data.pod.isbn)
        if p_isbn != target_isbn:
            errors.append(f"ISBN divergente no PoD: {p_isbn} != {target_isbn}")
        if data.pod.preco_venda is None:
            errors.append("preco_venda ausente no PoD")
        elif data.pod.preco_minimo_pod is not None and data.pod.preco_venda + 0.0001 < data.pod.preco_minimo_pod:
            errors.append(
                f"preço PoD R$ {data.pod.preco_venda:.2f} abaixo do mínimo PoD R$ {data.pod.preco_minimo_pod:.2f}"
            )

    if data.concordia and data.pod and data.concordia.preco_venda is not None and data.pod.preco_venda is not None:
        if data.pod.preco_minimo_pod is not None and data.concordia.preco_venda + 0.0001 < data.pod.preco_minimo_pod:
            errors.append(
                f"preço Concórdia R$ {data.concordia.preco_venda:.2f} abaixo do mínimo PoD R$ {data.pod.preco_minimo_pod:.2f}"
            )
        diff_cp = abs(data.concordia.preco_venda - data.pod.preco_venda)
        if diff_cp > 0.01 + 1e-9:
            errors.append(
                f"divergência Concórdia (R$ {data.concordia.preco_venda:.2f}) × PoD "
                f"(R$ {data.pod.preco_venda:.2f}) = R$ {diff_cp:.2f} (> R$ 0,01)"
            )
        if lp_preco is not None:
            diff_lc = abs(lp_preco - data.concordia.preco_venda)
            diff_lp = abs(lp_preco - data.pod.preco_venda)
            if diff_lc > 0.01 + 1e-9 or diff_lp > 0.01 + 1e-9:
                errors.append(
                    f"divergência preço LP (R$ {lp_preco:.2f}) × Concórdia/PoD (> R$ 0,01)"
                )

    duration_ms = int((time.monotonic() - started) * 1000)
    if errors:
        return GateResult(
            name="concordia-reconciliation",
            status="fail",
            detail="; ".join(errors),
            duration_ms=duration_ms,
        )

    assert data.concordia is not None and data.pod is not None
    return GateResult(
        name="concordia-reconciliation",
        status="pass",
        detail=(
            f"ISBN {target_isbn} ativo e reconciliado: "
            f"Concórdia R$ {data.concordia.preco_venda:.2f}, PoD R$ {data.pod.preco_venda:.2f}"
        ),
        duration_ms=duration_ms,
    )


def _discover_lp_yaml(book_dir: Path, slug: str, repo_root: Path) -> Optional[Path]:
    candidates = [
        book_dir / "landing_page.yaml",
        book_dir / "lp.yaml",
        book_dir / "landing_page.md",
        repo_root / "outputs" / slug / "publish" / "landing_page.yaml",
        repo_root / "outputs" / slug / "lp.yaml",
    ]
    cfg_path = book_dir / "book_config.yaml"
    if cfg_path.exists():
        try:
            cfg = load_book_config(book_dir)
            isbn = norm_isbn(cfg.isbn)
            if isbn:
                candidates.append(PUBLISH_DIR / "lp_builder" / "generated" / f"{isbn}.yaml")
        except Exception:
            pass
    for cand in candidates:
        if cand.is_file():
            return cand
    return None


def verify_publish(
    book_dir_arg: str | Path,
    *,
    strict: bool = False,
    lp_yaml_path: Optional[Path] = None,
    repo_root: Path = REPO_ROOT,
    http_provider: Optional[HttpProvider] = None,
    reconciliation_provider: Optional[ReconciliationProvider] = None,
) -> tuple[int, Dict[str, Any], Path]:
    """Executa os 3 gates de 6-publish, emite outputs/<slug>/receipts/6_publish.json e retorna (exit_code, receipt, path)."""
    started = time.monotonic()
    book_dir = resolve_book_dir(repo_root, str(book_dir_arg))
    slug = book_dir.name
    if (book_dir / "book_config.yaml").is_file():
        try:
            slug = load_book_config(book_dir).slug
        except Exception:
            pass

    resolved_lp = lp_yaml_path or _discover_lp_yaml(book_dir, slug, repo_root)
    if resolved_lp is not None and resolved_lp.is_file():
        lp_text = resolved_lp.read_text(encoding="utf-8")
        gate1, parsed_lp = validate_lp_yaml_schema(lp_text)
    else:
        gate1 = GateResult(
            name="lp-yaml-schema",
            status="fail",
            detail=f"arquivo LP YAML não encontrado para '{slug}'",
            duration_ms=0,
        )
        parsed_lp = None

    seller_urls = parsed_lp["seller_urls"] if parsed_lp else {}
    gate2 = validate_channel_http(seller_urls, http_provider=http_provider)

    lp_isbn = parsed_lp["isbn"] if parsed_lp else ""
    lp_preco = parsed_lp["preco_lp"] if parsed_lp else None
    gate3 = validate_concordia_reconciliation(
        lp_isbn=lp_isbn,
        lp_preco=lp_preco,
        reconciliation_provider=reconciliation_provider,
    )

    gates = [gate1, gate2, gate3]
    passed = all(g.status == "pass" for g in gates)
    exit_code = 2 if (strict and not passed) else 0
    total_ms = int((time.monotonic() - started) * 1000)

    receipt = build_editorial_receipt(
        target_dir=repo_root,
        strict=strict,
        status="pass" if passed else "fail",
        exit_code=exit_code,
        duration_ms=total_ms,
        gates=gates,
        book_slug=slug,
        stage="6-publish",
    )
    receipt_path = repo_root / "outputs" / slug / "receipts" / "6_publish.json"
    write_editorial_receipt(receipt, receipt_path)
    return exit_code, receipt, receipt_path
