"""Sincronização idempotente e sem hardcoding de vendas, pedidos, AR (caixa) e recebimentos PoD (UmLivro).

Fluxo:
  1. Carrega credenciais/IDs de variáveis de ambiente (ou `--env-file`).
  2. Carrega configuração do tenant em `app.modules_settings` (`app_code='concordia'`, `module_key='pod_sync'`)
     e regras de royalty em `module_key='comissoes'`.
  3. Extrai linhas de `/app/consulta/vendas/datatable` (POST paginado, retry, dedup por `item`)
     ou lê de `--input-json`.
  4. Sincroniza `app.sales_orders` e `app.sales_orders_items` (`POD-*`), preservando
     `metadata.preserveExplicitViews = true` e `views` explícitas (nunca `'notas-fiscais'`),
     e gravando `metadata.pod` em cada item para agregação stateless em modo incremental.
  5. Reconcilia `app.accounts_receivable` (`metadata.source = 'pod_payout_cash'`, agrupado por
     `cashMonth`) e `app.cash_receipts` via API Concordia (`POST` / `DELETE`+`POST`, nunca `PUT`).
  6. Opcionalmente (`--migrate-legacy-ar`), após validar totais, faz soft-delete dos títulos
     legados (`metadata.source = 'pod_payout'`).

Padrão é `--dry-run`; exige `--apply` explícito para qualquer mutação em DB, API ou `--save-backup`.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
import urllib.parse
import uuid
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
from typing import Any, Mapping, Sequence

import psycopg2
from psycopg2.extras import execute_batch, execute_values
import requests

PUBLISH_DIR = Path(__file__).resolve().parent
if str(PUBLISH_DIR) not in sys.path:
    sys.path.insert(0, str(PUBLISH_DIR))

from pod_client import login_pod_session, parse_env_file  # noqa: E402

POD_BASE_URL = "https://portal.umlivro.com.br"
POD_VENDAS_PAGE_URL = f"{POD_BASE_URL}/app/consulta/vendas"
POD_VENDAS_DATATABLE_PATH = "/app/consulta/vendas/datatable"

APP_CODE = "concordia"
MODULE_KEY_POD_SYNC = "pod_sync"
MODULE_KEY_COMISSOES = "comissoes"

AR_SOURCE_CASH = "pod_payout_cash"
AR_SOURCE_LEGACY = "pod_payout"
CASH_MONTH_UNSCHEDULED = "UNSCHEDULED"
CANCELLED_STATUS_LABEL = "Item Cancelado"
PAID_STATUS_LABEL = "Pago"

# Usado apenas em `--seed-config` como template inicial (nunca em runtime sem `modules_settings`).
SEED_DEFAULT_STATUS_MAP: dict[str, dict[str, str]] = {
    "Item Entregue": {"orderStatus": "completed", "itemStatus": "delivered"},
    "Item Expedido": {"orderStatus": "completed", "itemStatus": "delivered"},
    "Embalado": {"orderStatus": "approved", "itemStatus": "ready"},
    "Item em Produção": {"orderStatus": "approved", "itemStatus": "preparing"},
    "Item Recebido": {"orderStatus": "approved", "itemStatus": "pending"},
    "Item Cancelado": {"orderStatus": "cancelled", "itemStatus": "cancelled"},
}

DEFAULT_SEED_SETTINGS: dict[str, Any] = {
    "clientPersonName": "UmLivro (Repasse PoD)",
    "defaultPaymentMethodCode": "pix",
    "payoutDueDay": 15,
    "orderCodePrefix": "POD-",
    "preserveExplicitViews": True,
    "includeCancelledPaid": False,
    "unscheduledTitle": "Repasse PoD UmLivro — Sem previsão",
    "unscheduledDueDate": "2099-12-31T12:00:00+00:00",
    "titleTemplate": "Repasse PoD UmLivro — Caixa {mm}/{yyyy}",
    "orderViews": ["vendas"],
    "arViews": ["contas-a-receber"],
    "receiptViews": ["contas-a-receber"],
    "statusMap": SEED_DEFAULT_STATUS_MAP,
    "authorAliases": {},
}

REQUIRED_CONFIG_KEYS = (
    "clientPersonId",
    "defaultPaymentMethodCode",
    "payoutDueDay",
    "orderCodePrefix",
    "preserveExplicitViews",
    "includeCancelledPaid",
    "unscheduledTitle",
    "titleTemplate",
    "statusMap",
)

MM_YYYY_RE = re.compile(r"^(0[1-9]|1[0-2])/(\d{4})$")
QUANT_2 = Decimal("0.01")


# ---------------------------------------------------------------------------
# Modelos de domínio (puros)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class RuntimeEnv:
    database_url: str
    tenant_id: str
    actor_id: str
    api_url: str | None = None
    api_key: str | None = None
    api_origin: str | None = None
    umlivro_user: str | None = None
    umlivro_password: str | None = None


@dataclass(frozen=True)
class PodSyncConfig:
    client_person_id: str
    client_person_name: str
    default_payment_method_code: str
    payout_due_day: int
    order_code_prefix: str
    preserve_explicit_views: bool
    include_cancelled_paid: bool
    unscheduled_title: str
    unscheduled_due_date: str
    title_template: str
    status_map: dict[str, dict[str, str]]
    author_aliases: dict[str, str]
    order_views: list[str]
    ar_views: list[str]
    receipt_views: list[str]

    @classmethod
    def from_settings(cls, raw: Mapping[str, Any]) -> PodSyncConfig:
        missing = [k for k in REQUIRED_CONFIG_KEYS if k not in raw or raw[k] is None or raw[k] == ""]
        if missing:
            raise ValueError(
                f"Configuração `{MODULE_KEY_POD_SYNC}` incompleta em app.modules_settings. "
                f"Campos ausentes: {', '.join(missing)}"
            )
        due_day = int(raw["payoutDueDay"])
        if not 1 <= due_day <= 28:
            raise ValueError(f"payoutDueDay inválido: {due_day} (esperado 1..28)")
        return cls(
            client_person_id=str(raw["clientPersonId"]).strip(),
            client_person_name=str(raw.get("clientPersonName") or "").strip(),
            default_payment_method_code=str(raw["defaultPaymentMethodCode"]).strip(),
            payout_due_day=due_day,
            order_code_prefix=str(raw["orderCodePrefix"]),
            preserve_explicit_views=bool(raw["preserveExplicitViews"]),
            include_cancelled_paid=bool(raw["includeCancelledPaid"]),
            unscheduled_title=str(raw["unscheduledTitle"]).strip(),
            unscheduled_due_date=str(raw.get("unscheduledDueDate") or "2099-12-31T12:00:00+00:00").strip(),
            title_template=str(raw["titleTemplate"]).strip(),
            status_map={str(k): dict(v) for k, v in dict(raw["statusMap"]).items()},
            author_aliases={str(k).strip().lower(): str(v).strip() for k, v in dict(raw.get("authorAliases") or {}).items()},
            order_views=[str(v) for v in (raw.get("orderViews") or ["vendas"])],
            ar_views=[str(v) for v in (raw.get("arViews") or ["contas-a-receber"])],
            receipt_views=[str(v) for v in (raw.get("receiptViews") or ["contas-a-receber"])],
        )


@dataclass
class CashBucket:
    cash_month: str
    total_amount: Decimal = Decimal("0.00")
    paid_amount: Decimal = Decimal("0.00")
    pending_amount: Decimal = Decimal("0.00")
    items_count: int = 0
    orders: set[str] = field(default_factory=set)
    receipts_by_pay_date: dict[str, Decimal] = field(default_factory=lambda: defaultdict(lambda: Decimal("0.00")))


@dataclass
class AuditSummary:
    cancelled_paid_count: int = 0
    cancelled_paid_brl: Decimal = Decimal("0.00")
    cancelled_paid_items: list[dict[str, Any]] = field(default_factory=list)
    unscheduled_count: int = 0
    unscheduled_brl: Decimal = Decimal("0.00")
    unscheduled_items: list[dict[str, Any]] = field(default_factory=list)


@dataclass(frozen=True)
class ReceiptAction:
    action: str  # "create" | "replace" | "delete" | "noop"
    idempotency_key: str
    cash_month: str
    pay_date_iso: str
    amount: Decimal
    existing_uuid: str | None = None
    existing_amount: Decimal | None = None


# ---------------------------------------------------------------------------
# Helpers puros
# ---------------------------------------------------------------------------


def to_decimal(val: Any, default: Decimal = Decimal("0.00")) -> Decimal:
    if val is None or val == "":
        return default
    if isinstance(val, Decimal):
        return val
    if isinstance(val, (int, float)):
        return Decimal(str(val))
    s = str(val).strip().replace("R$", "").strip()
    if "," in s and "." in s:
        s = s.replace(".", "").replace(",", ".")
    elif "," in s:
        s = s.replace(",", ".")
    try:
        return Decimal(s)
    except Exception:
        return default


def q2(val: Decimal) -> Decimal:
    return val.quantize(QUANT_2, rounding=ROUND_HALF_UP)


def format_brl(val: Decimal) -> str:
    s = f"{q2(val):,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    return f"R$ {s}"


def clean_str(val: Any) -> str | None:
    s = str(val or "").strip()
    return s if s else None


def norm_sku(val: Any) -> str:
    return re.sub(r"[^0-9A-Za-z]", "", str(val or "")).upper()


def parse_pod_datetime(val: Any) -> datetime | None:
    s = str(val or "").strip()
    if not s:
        return None
    for fmt, sl in (
        ("%d/%m/%Y %H:%M:%S", 19),
        ("%d/%m/%Y", 10),
        ("%Y-%m-%d %H:%M:%S", 19),
        ("%Y-%m-%d", 10),
    ):
        try:
            return datetime.strptime(s[:sl].strip(), fmt).replace(tzinfo=timezone.utc)
        except ValueError:
            continue
    return None


def compute_cash_month(pod_meta: Mapping[str, Any]) -> str:
    """Resolve `cashMonth` (`MM/YYYY` ou `UNSCHEDULED`) a partir dos campos PoD do item."""
    prev = clean_str(pod_meta.get("mesPrevisaoDePagamento"))
    if prev and MM_YYYY_RE.match(prev):
        return prev
    status_pag = clean_str(pod_meta.get("statusPagamento"))
    if status_pag == PAID_STATUS_LABEL:
        dt_pag = parse_pod_datetime(pod_meta.get("dataDePagamento"))
        if dt_pag is not None:
            return dt_pag.strftime("%m/%Y")
    return CASH_MONTH_UNSCHEDULED


def compute_ar_due_date(cash_month: str, payout_due_day: int, unscheduled_due_date: str) -> datetime:
    m = MM_YYYY_RE.match(cash_month)
    if m:
        mm, yyyy = int(m.group(1)), int(m.group(2))
        return datetime(yyyy, mm, payout_due_day, 12, 0, 0, tzinfo=timezone.utc)
    iso = unscheduled_due_date.replace("Z", "+00:00")
    dt = datetime.fromisoformat(iso)
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)


def format_ar_description(cash_month: str, cfg: PodSyncConfig) -> str:
    m = MM_YYYY_RE.match(cash_month)
    if m:
        return cfg.title_template.format(mm=m.group(1), yyyy=m.group(2))
    return cfg.unscheduled_title


def compute_pay_date_iso(
    pod_meta: Mapping[str, Any],
    cash_month: str,
    payout_due_day: int,
    unscheduled_due_date: str,
) -> str:
    dt_pag = parse_pod_datetime(pod_meta.get("dataDePagamento"))
    if dt_pag is not None:
        return dt_pag.strftime("%Y-%m-%d")
    return compute_ar_due_date(cash_month, payout_due_day, unscheduled_due_date).strftime("%Y-%m-%d")


def make_idempotency_key(cash_month: str, pay_date_iso: str) -> str:
    return f"pod:{cash_month}:{pay_date_iso}"


def map_item_status(status_do_item: str | None, status_map: Mapping[str, Mapping[str, str]]) -> str:
    key = (status_do_item or "").strip()
    entry = status_map.get(key)
    if entry and entry.get("itemStatus"):
        return str(entry["itemStatus"])
    return "pending"


def compute_order_status(
    statuses_raw: Sequence[str | None],
    status_map: Mapping[str, Mapping[str, str]],
) -> str:
    if not statuses_raw:
        return "pending"
    mapped = []
    for s in statuses_raw:
        key = (s or "").strip()
        entry = status_map.get(key)
        mapped.append(str(entry["orderStatus"]) if entry and entry.get("orderStatus") else "approved")
    if all(st == "cancelled" for st in mapped):
        return "cancelled"
    non_cancelled = [st for st in mapped if st != "cancelled"]
    if all(st == "completed" for st in non_cancelled):
        return "completed"
    return "approved"


def compute_ar_status(total_amount: Decimal, received_amount: Decimal) -> str:
    tot = q2(total_amount)
    rec = q2(received_amount)
    if tot > Decimal("0.00") and rec >= tot:
        return "received"
    if rec > Decimal("0.00"):
        return "partially_received"
    return "pending"


def build_item_pod_meta(row: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "item": str(row.get("item") or "").strip(),
        "pedido": str(row.get("pedido") or "").strip(),
        "comissaoR": str(q2(to_decimal(row.get("comissaoR")))),
        "statusPagamento": clean_str(row.get("statusPagamento")) or "",
        "mesPrevisaoDePagamento": clean_str(row.get("mesPrevisaoDePagamento")) or "",
        "dataDePagamento": clean_str(row.get("dataDePagamento")) or "",
        "statusDoItem": clean_str(row.get("statusDoItem")) or "",
        "dataVenda": clean_str(row.get("dataVenda") or row.get("dataCompra")) or "",
        "canal": clean_str(row.get("canal")) or "",
        "titulo": clean_str(row.get("titulo")) or "",
        "nf": clean_str(row.get("numeroNf") or row.get("nf")),
        "chaveNf": clean_str(row.get("chaveNf")),
        "codigoDeRastreio": clean_str(row.get("codigoDeRastreio")),
    }


def build_order_pod_meta(
    pedido_id: str,
    rows: Sequence[Mapping[str, Any]],
    existing_pod: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    active = [r for r in rows if (clean_str(r.get("statusDoItem")) or "") != CANCELLED_STATUS_LABEL]
    head = active[0] if active else rows[0]
    payout_sum = q2(sum((to_decimal(r.get("comissaoR")) for r in active), Decimal("0.00")))
    if active:
        paid_flags = {(clean_str(r.get("statusPagamento")) or "") == PAID_STATUS_LABEL for r in active}
        if paid_flags == {True}:
            p_status = PAID_STATUS_LABEL
        elif paid_flags == {False}:
            p_status = "Não Pago"
        else:
            p_status = "Parcial"
    else:
        p_status = "Cancelado"

    exp_months = [clean_str(r.get("mesPrevisaoDePagamento")) for r in active if clean_str(r.get("mesPrevisaoDePagamento"))]
    pay_dates = [clean_str(r.get("dataDePagamento")) for r in active if clean_str(r.get("dataDePagamento"))]
    base = dict(existing_pod or {})
    base.update(
        {
            "pedido": pedido_id,
            "canal": clean_str(head.get("canal")) or base.get("canal") or "UMLIVRO",
            "pedidoCanal": clean_str(head.get("pedidoCanal")) or base.get("pedidoCanal"),
            "nf": clean_str(head.get("numeroNf") or head.get("nf")) or base.get("nf"),
            "chaveNf": clean_str(head.get("chaveNf")) or base.get("chaveNf"),
            "codigoDeRastreio": clean_str(head.get("codigoDeRastreio")) or base.get("codigoDeRastreio"),
            "payoutAmount": float(payout_sum),
            "payoutStatus": p_status,
            "payoutExpectedMonth": exp_months[-1] if exp_months else None,
            "payoutDate": pay_dates[-1] if pay_dates else None,
        }
    )
    return base


def enforce_explicit_views(
    existing_views: Sequence[str] | None,
    existing_meta: Mapping[str, Any] | None,
    cfg: PodSyncConfig,
) -> tuple[list[str], dict[str, Any]]:
    """Garante `preserveExplicitViews=true` e remove `'notas-fiscais'` de `views`."""
    meta = dict(existing_meta or {})
    if cfg.preserve_explicit_views:
        meta["preserveExplicitViews"] = True
        views = [v for v in (cfg.order_views or ["vendas"]) if v != "notas-fiscais"]
        return (views or ["vendas"]), meta
    return list(existing_views or cfg.order_views or ["vendas"]), meta


def deduplicate_rows(rows: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    by_item: dict[str, dict[str, Any]] = {}
    fallback_idx = 0
    for r in rows:
        item_key = clean_str(r.get("item"))
        if not item_key:
            item_key = f"__no_item_{r.get('pedido')}_{fallback_idx}"
            fallback_idx += 1
        by_item[item_key] = dict(r)
    return list(by_item.values())


def build_datatable_body(
    start: int,
    length: int,
    periodo_ini: str = "",
    periodo_fim: str = "",
    draw: int = 1,
    id_cliente: str = "",
) -> str:
    params = {
        "arrayStatus": "",
        "idCliente": id_cliente,
        "nomeVendedor": "",
        "idRevendedor": "",
        "periodoIni": periodo_ini,
        "periodoFim": periodo_fim,
        "titulo": "",
        "draw": str(draw),
        "start": str(start),
        "length": str(length),
    }
    return urllib.parse.urlencode(params)


def compute_cash_buckets(
    pod_items: Sequence[Mapping[str, Any]],
    cfg: PodSyncConfig,
) -> tuple[dict[str, CashBucket], AuditSummary]:
    """Agrega itens PoD em buckets por `cashMonth` e produz auditoria de exceções."""
    buckets: dict[str, CashBucket] = {}
    audit = AuditSummary()

    for pod in pod_items:
        status_item = (clean_str(pod.get("statusDoItem")) or "").strip()
        status_pag = (clean_str(pod.get("statusPagamento")) or "").strip()
        comm = q2(to_decimal(pod.get("comissaoR")))
        is_cancelled = status_item == CANCELLED_STATUS_LABEL
        is_paid = status_pag == PAID_STATUS_LABEL

        if is_cancelled:
            if is_paid:
                audit.cancelled_paid_count += 1
                audit.cancelled_paid_brl = q2(audit.cancelled_paid_brl + comm)
                audit.cancelled_paid_items.append(
                    {
                        "item": pod.get("item"),
                        "pedido": pod.get("pedido"),
                        "dataVenda": pod.get("dataVenda"),
                        "comissaoR": str(comm),
                    }
                )
                if not cfg.include_cancelled_paid:
                    continue
            else:
                continue

        cash_month = compute_cash_month(pod)
        bucket = buckets.get(cash_month)
        if bucket is None:
            bucket = CashBucket(cash_month=cash_month)
            buckets[cash_month] = bucket

        bucket.items_count += 1
        bucket.total_amount = q2(bucket.total_amount + comm)
        pedido = clean_str(pod.get("pedido"))
        if pedido:
            bucket.orders.add(pedido)

        if is_paid:
            bucket.paid_amount = q2(bucket.paid_amount + comm)
            pay_date_iso = compute_pay_date_iso(pod, cash_month, cfg.payout_due_day, cfg.unscheduled_due_date)
            bucket.receipts_by_pay_date[pay_date_iso] = q2(bucket.receipts_by_pay_date[pay_date_iso] + comm)
        else:
            bucket.pending_amount = q2(bucket.pending_amount + comm)

        if cash_month == CASH_MONTH_UNSCHEDULED:
            audit.unscheduled_count += 1
            audit.unscheduled_brl = q2(audit.unscheduled_brl + comm)
            audit.unscheduled_items.append(
                {
                    "item": pod.get("item"),
                    "pedido": pod.get("pedido"),
                    "dataVenda": pod.get("dataVenda"),
                    "statusDoItem": status_item,
                    "statusPagamento": status_pag,
                    "comissaoR": str(comm),
                }
            )

    return buckets, audit


def plan_receipt_actions(
    cash_month: str,
    desired_by_pay_date: Mapping[str, Decimal],
    existing_by_idem_key: Mapping[str, tuple[str, Decimal]],
    tolerance: Decimal = Decimal("0.01"),
) -> list[ReceiptAction]:
    """Planeja ações `create` / `replace` (`DELETE`+`POST`, nunca `PUT`) / `delete` / `noop`."""
    actions: list[ReceiptAction] = []
    seen_keys: set[str] = set()

    for pay_date_iso in sorted(desired_by_pay_date):
        amount = q2(desired_by_pay_date[pay_date_iso])
        if amount <= Decimal("0.00"):
            continue
        idem_key = make_idempotency_key(cash_month, pay_date_iso)
        seen_keys.add(idem_key)
        existing = existing_by_idem_key.get(idem_key)
        if existing is None:
            actions.append(ReceiptAction("create", idem_key, cash_month, pay_date_iso, amount))
        else:
            ex_uuid, ex_amt = existing[0], q2(existing[1])
            if abs(ex_amt - amount) >= tolerance:
                actions.append(ReceiptAction("replace", idem_key, cash_month, pay_date_iso, amount, ex_uuid, ex_amt))
            else:
                actions.append(ReceiptAction("noop", idem_key, cash_month, pay_date_iso, amount, ex_uuid, ex_amt))

    prefix = f"pod:{cash_month}:"
    for idem_key, (ex_uuid, ex_amt) in sorted(existing_by_idem_key.items()):
        if idem_key.startswith(prefix) and idem_key not in seen_keys:
            pay_date_iso = idem_key[len(prefix):]
            actions.append(ReceiptAction("delete", idem_key, cash_month, pay_date_iso, Decimal("0.00"), ex_uuid, q2(ex_amt)))

    return actions


def match_existing_order_items(
    incoming_rows: Sequence[Mapping[str, Any]],
    existing_items: Sequence[Mapping[str, Any]],
    sku_to_prod: Mapping[str, str],
) -> dict[int, dict[str, Any] | None]:
    """Casa linhas PoD recebidas com `sales_orders_items` existentes (sem duplicar matches)."""
    matched: dict[int, dict[str, Any] | None] = {}
    used_uuids: set[str] = set()

    # Pass 1: exact metadata.pod.item
    by_pod_item: dict[str, dict[str, Any]] = {}
    for ex in existing_items:
        pod = (ex.get("metadata") or {}).get("pod") or {}
        ik = clean_str(pod.get("item"))
        if ik:
            by_pod_item[ik] = dict(ex)

    for idx, row in enumerate(incoming_rows):
        ik = clean_str(row.get("item"))
        if ik and ik in by_pod_item and by_pod_item[ik]["uuid"] not in used_uuids:
            ex = by_pod_item[ik]
            matched[idx] = ex
            used_uuids.add(ex["uuid"])

    # Pass 2: (sku, qty) or (product_id, qty)
    for idx, row in enumerate(incoming_rows):
        if idx in matched:
            continue
        sku = norm_sku(row.get("sku"))
        prod_id = sku_to_prod.get(sku) if sku else None
        qty = q2(to_decimal(row.get("quantidade"), Decimal("1")))
        found = None
        for ex in existing_items:
            if ex["uuid"] in used_uuids:
                continue
            ex_qty = q2(to_decimal(ex.get("quantity"), Decimal("1")))
            ex_sku = norm_sku((ex.get("metadata") or {}).get("sku"))
            ex_prod = clean_str(ex.get("product_id"))
            if (sku and ex_sku == sku and ex_qty == qty) or (prod_id and ex_prod == prod_id and ex_qty == qty):
                found = dict(ex)
                break
        if found is not None:
            matched[idx] = found
            used_uuids.add(found["uuid"])

    # Pass 3: sku only or product_id only (e.g. qty edited)
    for idx, row in enumerate(incoming_rows):
        if idx in matched:
            continue
        sku = norm_sku(row.get("sku"))
        prod_id = sku_to_prod.get(sku) if sku else None
        found = None
        for ex in existing_items:
            if ex["uuid"] in used_uuids:
                continue
            ex_sku = norm_sku((ex.get("metadata") or {}).get("sku"))
            ex_prod = clean_str(ex.get("product_id"))
            if (sku and ex_sku == sku) or (prod_id and ex_prod == prod_id):
                found = dict(ex)
                break
        if found is not None:
            matched[idx] = found
            used_uuids.add(found["uuid"])

    # Pass 4: single unmatched active row vs single unmatched existing item
    unmatched_in = [i for i in range(len(incoming_rows)) if i not in matched]
    unmatched_ex = [dict(ex) for ex in existing_items if ex["uuid"] not in used_uuids]
    if len(unmatched_in) == 1 and len(unmatched_ex) == 1:
        matched[unmatched_in[0]] = unmatched_ex[0]
        used_uuids.add(unmatched_ex[0]["uuid"])

    for idx in range(len(incoming_rows)):
        matched.setdefault(idx, None)
    return matched


def resolve_royalty_for_product(
    prod_uuid: str | None,
    qty: Decimal,
    prod_autor: Mapping[str, str],
    comissoes_settings: Mapping[str, Any] | None,
    name_to_person: Mapping[str, tuple[str, str]],
    author_aliases: Mapping[str, str],
) -> dict[str, Any] | None:
    """Resolve comissão/royalty a partir da regra ativa em `modules_settings.comissoes`."""
    if not comissoes_settings:
        return None
    rules = comissoes_settings.get("rules") or []
    active_rule = None
    for rule in rules:
        if not isinstance(rule, Mapping) or not rule.get("active"):
            continue
        if rule.get("productId") and prod_uuid and str(rule["productId"]) == prod_uuid:
            active_rule = rule
            break
    if active_rule is None:
        for rule in rules:
            if not isinstance(rule, Mapping) or not rule.get("active"):
                continue
            if rule.get("productId") is None and (
                str(rule.get("roleLabel") or "").strip().lower() == "autor"
                or "royalt" in str(rule.get("name") or "").strip().lower()
            ):
                active_rule = rule
                break
    if active_rule is None:
        return None

    fixed_cents = active_rule.get("fixedAmountCents")
    if fixed_cents is None:
        return None
    per_copy = (Decimal(str(fixed_cents)) / Decimal("100")).quantize(QUANT_2, rounding=ROUND_HALF_UP)
    if per_copy <= Decimal("0.00"):
        return None

    beneficiary_id = clean_str(active_rule.get("beneficiaryPersonId"))
    beneficiary_name = ""
    if beneficiary_id:
        for _, (pid, pname) in name_to_person.items():
            if pid == beneficiary_id:
                beneficiary_name = pname
                break
    else:
        author_raw = (prod_autor.get(prod_uuid, "") if prod_uuid else "").strip()
        if not author_raw:
            return None
        lookup_name = author_aliases.get(author_raw.lower(), author_raw).strip().lower()
        hit = name_to_person.get(lookup_name)
        if not hit:
            return None
        beneficiary_id, beneficiary_name = hit

    amount = q2(per_copy * qty)
    return {
        "peopleId": beneficiary_id,
        "peopleName": beneficiary_name,
        "beneficiaryName": beneficiary_name,
        "type": "fixed",
        "value": float(per_copy),
        "amount": float(amount),
    }


def extract_attr_str(val: Any) -> str:
    if isinstance(val, Mapping):
        return str(val.get("value") or "").strip()
    return str(val or "").strip()


def cash_month_sort_key(cm: str) -> tuple[int, int]:
    m = MM_YYYY_RE.match(cm)
    if m:
        return (int(m.group(2)), int(m.group(1)))
    return (9999, 99)


# ---------------------------------------------------------------------------
# Carregamento de ambiente
# ---------------------------------------------------------------------------


def load_runtime_env(env_file: Path | None = None, *, require_db: bool = True) -> RuntimeEnv:
    file_vals: dict[str, str] = {}
    if env_file is not None:
        file_vals = parse_env_file(env_file.expanduser())

    def get(key: str) -> str | None:
        val = os.environ.get(key)
        if val is None or val.strip() == "":
            val = file_vals.get(key)
        return val.strip() if val and val.strip() else None

    db_url = get("CONCORDIA_DATABASE_URL") or ""
    tenant_id = get("CONCORDIA_TENANT_ID") or ""
    actor_id = get("CONCORDIA_ACTOR_ID") or ""

    if require_db:
        missing = [
            k
            for k, v in (
                ("CONCORDIA_DATABASE_URL", db_url),
                ("CONCORDIA_TENANT_ID", tenant_id),
                ("CONCORDIA_ACTOR_ID", actor_id),
            )
            if not v
        ]
        if missing:
            raise ValueError(f"Variáveis obrigatórias ausentes: {', '.join(missing)}")

    return RuntimeEnv(
        database_url=db_url,
        tenant_id=tenant_id,
        actor_id=actor_id,
        api_url=get("CONCORDIA_API_URL"),
        api_key=get("CONCORDIA_API_KEY"),
        api_origin=get("CONCORDIA_API_ORIGIN"),
        umlivro_user=get("UMLIVRO_PORTAL_USER"),
        umlivro_password=get("UMLIVRO_PORTAL_PASSWORD"),
    )


# ---------------------------------------------------------------------------
# Extrator live (Playwright + pod_client)
# ---------------------------------------------------------------------------


def fetch_pod_sales_live(
    username: str,
    password: str,
    *,
    mode: str = "incremental",
    days: int = 90,
    page_size: int = 250,
    page_timeout_ms: int = 90_000,
    max_retries: int = 3,
    browsers_dir: Path | None = None,
) -> list[dict[str, Any]]:
    """Autentica no Portal UmLivro e extrai vendas via POST paginado em `vendas/datatable`."""
    if not username or not password:
        raise ValueError("UMLIVRO_PORTAL_USER e UMLIVRO_PORTAL_PASSWORD são obrigatórios para extração live.")
    if browsers_dir and browsers_dir.is_dir() and "PLAYWRIGHT_BROWSERS_PATH" not in os.environ:
        os.environ["PLAYWRIGHT_BROWSERS_PATH"] = str(browsers_dir)

    from playwright.sync_api import sync_playwright

    if mode == "incremental":
        now = datetime.now(timezone.utc)
        ini = (now - timedelta(days=days)).strftime("%Y-%m-%d 00:00:00")
        fim = now.strftime("%Y-%m-%d 23:59:59")
    else:
        ini, fim = "", ""

    all_rows: list[dict[str, Any]] = []
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        try:
            page = browser.new_page()
            if not login_pod_session(page, username, password):
                raise RuntimeError("Falha na autenticação no Portal PoD (verifique credenciais ou bloqueio).")

            page.goto(POD_VENDAS_PAGE_URL, wait_until="networkidle", timeout=60_000)
            id_cliente = (
                page.evaluate("() => document.querySelector('#idCliente, [name=\"idCliente\"]')?.value || ''") or ""
            )

            start = 0
            draw = 1
            while True:
                body = build_datatable_body(
                    start=start,
                    length=page_size,
                    periodo_ini=ini,
                    periodo_fim=fim,
                    draw=draw,
                    id_cliente=str(id_cliente),
                )
                payload: dict[str, Any] | None = None
                last_err: str | None = None
                for attempt in range(1, max_retries + 1):
                    res = page.evaluate(
                        """async ({ url, body, timeoutMs }) => {
                            const ctrl = new AbortController();
                            const timer = setTimeout(() => ctrl.abort(), timeoutMs);
                            try {
                                const r = await fetch(url, {
                                    method: 'POST',
                                    headers: {
                                        'Content-Type': 'application/x-www-form-urlencoded; charset=UTF-8',
                                        'X-Requested-With': 'XMLHttpRequest',
                                    },
                                    body,
                                    signal: ctrl.signal,
                                });
                                const text = await r.text();
                                if (!r.ok) return { ok: false, status: r.status, err: text.slice(0, 300) };
                                return { ok: true, status: r.status, data: JSON.parse(text) };
                            } catch (e) {
                                return { ok: false, status: 0, err: String(e) };
                            } finally {
                                clearTimeout(timer);
                            }
                        }""",
                        {"url": POD_VENDAS_DATATABLE_PATH, "body": body, "timeoutMs": page_timeout_ms},
                    )
                    if res.get("ok"):
                        payload = res["data"]
                        break
                    last_err = f"status={res.get('status')} err={res.get('err')}"
                    if attempt < max_retries:
                        time.sleep(2 ** attempt)

                if payload is None:
                    raise RuntimeError(f"Falha ao paginar {POD_VENDAS_DATATABLE_PATH} (start={start}): {last_err}")

                batch = payload.get("data") or []
                all_rows.extend(batch)
                total = int(payload.get("recordsFiltered") or payload.get("recordsTotal") or 0)
                if not batch or len(all_rows) >= total:
                    break
                start += len(batch)
                draw += 1
        finally:
            browser.close()

    return deduplicate_rows(all_rows)


# ---------------------------------------------------------------------------
# Cliente HTTP para `cash_receipts` na API Concordia
# ---------------------------------------------------------------------------


def resolve_api_origin(api_url: str, explicit_origin: str | None = None) -> str:
    """Resolve `Origin` para tokens de API Concordia (`CONCORDIA_API_ORIGIN` ou `scheme://netloc` de `api_url`)."""
    raw = (explicit_origin or "").strip().rstrip("/")
    if raw:
        return raw
    parsed = urllib.parse.urlsplit(api_url.strip())
    if parsed.scheme and parsed.netloc:
        return f"{parsed.scheme}://{parsed.netloc}"
    return api_url.strip().rstrip("/")


class ConcordiaReceiptClient:
    """Wrapper fino para `POST /financeiro/recebimentos` e `DELETE /financeiro/recebimentos/:id`."""

    def __init__(
        self,
        api_url: str,
        api_key: str,
        *,
        origin: str | None = None,
        timeout: float = 30.0,
        max_retries: int = 3,
    ) -> None:
        if not api_url or not api_key:
            raise ValueError("CONCORDIA_API_URL e CONCORDIA_API_KEY são obrigatórios para mutar cash_receipts.")
        self.base_url = api_url.rstrip("/")
        self.origin = resolve_api_origin(self.base_url, origin)
        self.timeout = timeout
        self.max_retries = max_retries
        self.session = requests.Session()
        self.session.headers.update(
            {
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "application/json",
                "Accept": "application/json",
                "Origin": self.origin,
                "Referer": f"{self.origin}/",
            }
        )

    def _request(self, method: str, path: str, *, json_body: dict[str, Any] | None = None) -> requests.Response:
        url = f"{self.base_url}{path}"
        last_exc: Exception | None = None
        for attempt in range(1, self.max_retries + 1):
            try:
                resp = self.session.request(method, url, json=json_body, timeout=self.timeout)
                if resp.status_code in (429, 500, 502, 503, 504) and attempt < self.max_retries:
                    time.sleep(2 ** attempt)
                    continue
                if resp.status_code >= 400:
                    raise RuntimeError(f"Concordia API {method} {path} falhou ({resp.status_code}): {resp.text[:400]}")
                return resp
            except requests.RequestException as exc:
                last_exc = exc
                if attempt < self.max_retries:
                    time.sleep(2 ** attempt)
        raise RuntimeError(f"Concordia API {method} {path} falhou após retries: {last_exc}")

    def create_receipt(self, payload: dict[str, Any]) -> dict[str, Any]:
        resp = self._request("POST", "/financeiro/recebimentos", json_body=payload)
        return resp.json() if resp.text else {}

    def delete_receipt(self, receipt_uuid: str) -> None:
        self._request("DELETE", f"/financeiro/recebimentos/{receipt_uuid}")


# ---------------------------------------------------------------------------
# Operações de banco & orquestração
# ---------------------------------------------------------------------------


def load_module_settings(cur: Any, tenant_id: str, module_key: str) -> dict[str, Any] | None:
    cur.execute(
        """
        SELECT settings
        FROM app.modules_settings
        WHERE tenant_id = %s AND app_code = %s AND module_key = %s AND deleted_at IS NULL
        LIMIT 1
        """,
        (tenant_id, APP_CODE, module_key),
    )
    row = cur.fetchone()
    if not row:
        return None
    return dict(row[0]) if isinstance(row[0], Mapping) else json.loads(row[0])


def seed_pod_sync_config(
    env: RuntimeEnv,
    *,
    apply: bool,
    client_person_id: str | None = None,
    client_person_name: str | None = None,
    overrides: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Inicializa/atualiza `app.modules_settings` (`concordia`/`pod_sync`) sem hardcoding de UUIDs."""
    pg = psycopg2.connect(env.database_url, sslmode="require")
    pg.autocommit = False
    try:
        cur = pg.cursor()
        existing = load_module_settings(cur, env.tenant_id, MODULE_KEY_POD_SYNC) or {}
        settings = dict(DEFAULT_SEED_SETTINGS)
        settings.update(existing)
        if overrides:
            settings.update(dict(overrides))

        target_name = (client_person_name or settings.get("clientPersonName") or "").strip()
        resolved_person_id = clean_str(client_person_id) or clean_str(settings.get("clientPersonId"))

        if not resolved_person_id:
            if not target_name:
                raise ValueError("Informe --client-person-id ou --client-person-name para --seed-config.")
            cur.execute(
                """
                SELECT uuid::text, name
                FROM app.people
                WHERE tenant_id = %s AND deleted_at IS NULL AND LOWER(TRIM(name)) = LOWER(TRIM(%s))
                LIMIT 1
                """,
                (env.tenant_id, target_name),
            )
            hit = cur.fetchone()
            if not hit:
                raise ValueError(
                    f"Pessoa '{target_name}' não encontrada em app.people para tenant {env.tenant_id}."
                )
            resolved_person_id, target_name = hit[0], hit[1]

        settings["clientPersonId"] = resolved_person_id
        settings["clientPersonName"] = target_name

        # Valida contra PodSyncConfig antes de gravar
        PodSyncConfig.from_settings(settings)

        if apply:
            now = datetime.now(timezone.utc)
            cur.execute(
                """
                INSERT INTO app.modules_settings
                  (tenant_id, app_code, module_key, settings, views, created_by, updated_by, created_at, updated_at)
                VALUES (%s, %s, %s, %s::jsonb, %s, %s, %s, %s, %s)
                ON CONFLICT (tenant_id, app_code, module_key)
                DO UPDATE SET
                  settings = EXCLUDED.settings,
                  deleted_at = NULL,
                  updated_by = EXCLUDED.updated_by,
                  updated_at = EXCLUDED.updated_at
                """,
                (
                    env.tenant_id,
                    APP_CODE,
                    MODULE_KEY_POD_SYNC,
                    json.dumps(settings, ensure_ascii=False),
                    ["configuracoes"],
                    env.actor_id,
                    env.actor_id,
                    now,
                    now,
                ),
            )
            pg.commit()
        return settings
    finally:
        pg.close()


def _atomic_write_json(path: Path, data: Any) -> None:
    target = path.expanduser()
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_suffix(target.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(target)


def run_sync(
    env: RuntimeEnv,
    *,
    mode: str = "incremental",
    days: int = 90,
    input_json: Path | None = None,
    save_backup: Path | None = None,
    migrate_legacy_ar: bool = False,
    apply: bool = False,
    browsers_dir: Path | None = None,
) -> dict[str, Any]:
    t0 = time.time()
    now = datetime.now(timezone.utc)
    prefix_like = ""

    # 1. Obter linhas PoD (input JSON ou portal live)
    if input_json is not None:
        raw_rows = json.loads(input_json.expanduser().read_text(encoding="utf-8"))
        sales_rows = deduplicate_rows(raw_rows)
        source_label = f"json:{input_json}"
    else:
        sales_rows = fetch_pod_sales_live(
            env.umlivro_user or "",
            env.umlivro_password or "",
            mode=mode,
            days=days,
            browsers_dir=browsers_dir,
        )
        source_label = f"live:{mode}"

    pg = psycopg2.connect(env.database_url, sslmode="require")
    pg.autocommit = False
    try:
        cur = pg.cursor()
        raw_cfg = load_module_settings(cur, env.tenant_id, MODULE_KEY_POD_SYNC)
        if not raw_cfg:
            raise RuntimeError(
                f"Configuração `{MODULE_KEY_POD_SYNC}` ausente em app.modules_settings. "
                "Execute `--seed-config --apply` primeiro."
            )
        cfg = PodSyncConfig.from_settings(raw_cfg)
        comissoes_settings = load_module_settings(cur, env.tenant_id, MODULE_KEY_COMISSOES)
        prefix_like = f"{cfg.order_code_prefix}%"

        # 2. Carregar catálogos do tenant
        cur.execute(
            "SELECT uuid::text, codigo FROM app.produtos WHERE tenant_id = %s AND deleted_at IS NULL",
            (env.tenant_id,),
        )
        sku_to_prod: dict[str, str] = {}
        for p_uuid, codigo in cur.fetchall():
            c = norm_sku(codigo)
            if c and c not in sku_to_prod:
                sku_to_prod[c] = p_uuid

        cur.execute(
            """
            SELECT produto_id::text, attribute_code, value
            FROM app.produtos_attributes
            WHERE tenant_id = %s AND deleted_at IS NULL AND attribute_code IN ('autor', 'isbn')
            """,
            (env.tenant_id,),
        )
        prod_autor: dict[str, str] = {}
        for p_uuid, code, val in cur.fetchall():
            txt = extract_attr_str(val)
            if code == "autor" and txt:
                prod_autor[p_uuid] = txt
            elif code == "isbn" and txt:
                n = norm_sku(txt)
                if n and n not in sku_to_prod:
                    sku_to_prod[n] = p_uuid

        cur.execute(
            "SELECT uuid::text, name FROM app.people WHERE tenant_id = %s AND deleted_at IS NULL",
            (env.tenant_id,),
        )
        name_to_person: dict[str, tuple[str, str]] = {}
        for uid, pname in cur.fetchall():
            key = (pname or "").strip().lower()
            if key and key not in name_to_person:
                name_to_person[key] = (uid, (pname or "").strip())

        # Carregar pedidos e itens PoD existentes
        cur.execute(
            """
            SELECT uuid::text, order_code, status_code, views, metadata
            FROM app.sales_orders
            WHERE tenant_id = %s AND deleted_at IS NULL AND order_code LIKE %s
            """,
            (env.tenant_id, prefix_like),
        )
        existing_orders: dict[str, dict[str, Any]] = {}
        for o_uuid, o_code, o_status, o_views, o_meta in cur.fetchall():
            existing_orders[o_code] = {
                "uuid": o_uuid,
                "order_code": o_code,
                "status_code": o_status,
                "views": list(o_views or []),
                "metadata": dict(o_meta) if isinstance(o_meta, Mapping) else {},
            }

        cur.execute(
            """
            SELECT soi.uuid::text, soi.sales_order_id::text, soi.product_id::text,
                   soi.status_code, soi.quantity, soi.unit_price, soi.total_price,
                   soi.views, soi.metadata
            FROM app.sales_orders_items soi
            JOIN app.sales_orders so ON so.uuid = soi.sales_order_id AND so.deleted_at IS NULL
            WHERE soi.tenant_id = %s AND soi.deleted_at IS NULL AND so.order_code LIKE %s
            """,
            (env.tenant_id, prefix_like),
        )
        items_by_order_uuid: dict[str, list[dict[str, Any]]] = defaultdict(list)
        all_db_items_by_uuid: dict[str, dict[str, Any]] = {}
        for row in cur.fetchall():
            item_dict = {
                "uuid": row[0],
                "sales_order_id": row[1],
                "product_id": row[2],
                "status_code": row[3],
                "quantity": row[4],
                "unit_price": row[5],
                "total_price": row[6],
                "views": list(row[7] or []),
                "metadata": dict(row[8]) if isinstance(row[8], Mapping) else {},
            }
            items_by_order_uuid[row[1]].append(item_dict)
            all_db_items_by_uuid[row[0]] = item_dict

        # 3. Sincronizar pedidos & itens (também mantém overlay simulado para dry-run)
        grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for r in sales_rows:
            grouped[str(r.get("pedido") or "").strip()].append(r)

        new_people: list[tuple[Any, ...]] = []
        new_contacts: list[tuple[Any, ...]] = []
        new_orders: list[tuple[Any, ...]] = []
        new_items: list[tuple[Any, ...]] = []
        order_updates: list[tuple[Any, ...]] = []
        item_updates: list[tuple[Any, ...]] = []

        orders_touched: set[str] = set()
        skipped_cancelled_only = 0
        batch_cancelled_paid_extra: list[dict[str, Any]] = []
        simulated_pod_by_item_uuid: dict[str, dict[str, Any]] = {}
        simulated_new_pods: list[dict[str, Any]] = []

        for pedido_id, rows in grouped.items():
            if not pedido_id:
                continue
            order_code = f"{cfg.order_code_prefix}{pedido_id}"
            ex_order = existing_orders.get(order_code)
            statuses_raw = [r.get("statusDoItem") for r in rows]
            active_rows = [r for r in rows if (clean_str(r.get("statusDoItem")) or "") != CANCELLED_STATUS_LABEL]

            if ex_order is None:
                if not active_rows:
                    skipped_cancelled_only += 1
                    for r in rows:
                        if (clean_str(r.get("statusPagamento")) or "") == PAID_STATUS_LABEL:
                            batch_cancelled_paid_extra.append(build_item_pod_meta(r))
                    continue

                head = active_rows[0]
                canal = clean_str(head.get("canal")) or "UMLIVRO"
                buyer_name = clean_str(head.get("nomeComprador")) or clean_str(head.get("nomeEntrega")) or f"Marketplace PoD - {canal}"
                b_key = buyer_name.lower()
                person_hit = name_to_person.get(b_key)
                if person_hit:
                    client_uuid = person_hit[0]
                else:
                    client_uuid = str(uuid.uuid4())
                    name_to_person[b_key] = (client_uuid, buyer_name)
                    new_people.append(
                        (client_uuid, env.tenant_id, buyer_name, None, ["vendas"], True, env.actor_id, env.actor_id, now, now)
                    )
                    email = clean_str(head.get("eMail"))
                    phone = clean_str(head.get("telefone"))
                    if email:
                        new_contacts.append(
                            (str(uuid.uuid4()), env.tenant_id, client_uuid, "Principal", email, "email", True, env.actor_id, env.actor_id, now, now)
                        )
                    if phone:
                        new_contacts.append(
                            (str(uuid.uuid4()), env.tenant_id, client_uuid, "Telefone", phone, "phone", not bool(email), env.actor_id, env.actor_id, now, now)
                        )

                order_status = compute_order_status(statuses_raw, cfg.status_map)
                order_date = parse_pod_datetime(head.get("dataVenda") or head.get("dataCompra")) or now
                order_uuid = str(uuid.uuid4())

                subtotal = Decimal("0.00")
                discount_total = Decimal("0.00")
                freight_total = q2(to_decimal(head.get("valorFrete")))
                rep_id: str | None = None
                rep_name: str | None = None

                for r in rows:
                    pod_meta = build_item_pod_meta(r)
                    is_canc = (pod_meta["statusDoItem"] == CANCELLED_STATUS_LABEL)
                    sku_raw = norm_sku(r.get("sku"))
                    prod_uuid = sku_to_prod.get(sku_raw)
                    qty = to_decimal(r.get("quantidade"), Decimal("1"))
                    gross = q2(to_decimal(r.get("valorTotalCapa")))
                    disc = q2(to_decimal(r.get("valorDoDesconto")))
                    net = q2(to_decimal(r.get("valorComDesconto"), max(gross - disc, Decimal("0.00"))))
                    unit_p = q2(net / qty) if qty > 0 else net

                    if not is_canc:
                        subtotal = q2(subtotal + net)
                        discount_total = q2(discount_total + disc)

                    item_status = map_item_status(pod_meta["statusDoItem"], cfg.status_map)
                    item_meta: dict[str, Any] = {
                        "sku": sku_raw,
                        "description": clean_str(r.get("titulo")) or "",
                        "unitCode": "UN",
                        "pod": pod_meta,
                        "status_history": [
                            {
                                "id": str(uuid.uuid4()),
                                "source": "pod_sales_sync",
                                "status": item_status,
                                "timestamp": now.isoformat(),
                                "updated_by": env.actor_id,
                            }
                        ],
                    }
                    if not is_canc:
                        royalty = resolve_royalty_for_product(
                            prod_uuid, qty, prod_autor, comissoes_settings, name_to_person, cfg.author_aliases
                        )
                        if royalty:
                            if not rep_id:
                                rep_id, rep_name = royalty["peopleId"], royalty["peopleName"]
                            item_meta["commissionAmount"] = royalty["amount"]
                            item_meta["commissions"] = [{"id": str(uuid.uuid4()), **royalty}]

                    item_uuid = str(uuid.uuid4())
                    item_views, _ = enforce_explicit_views(None, None, cfg)
                    new_items.append(
                        (
                            item_uuid,
                            env.tenant_id,
                            order_uuid,
                            prod_uuid,
                            item_status,
                            float(qty),
                            float(unit_p),
                            float(net),
                            item_views,
                            json.dumps(item_meta, ensure_ascii=False),
                            env.actor_id,
                            env.actor_id,
                            now,
                            now,
                        )
                    )
                    simulated_new_pods.append(pod_meta)

                order_meta: dict[str, Any] = {
                    "ublVersion": "2.1",
                    "salesChannel": "MARKETPLACE",
                    "tags": ["PoD", "UmLivro", canal],
                    "customerOrderReference": clean_str(head.get("pedidoCanal")) or pedido_id,
                    "notes": f"Importado do Portal PoD (UmLivro) — Canal: {canal} | Pedido PoD: {pedido_id}",
                    "pod": build_order_pod_meta(pedido_id, rows),
                    "delivery": {
                        "incoterm": "CIF",
                        "carrierName": clean_str(head.get("formaDeEnvio")),
                        "trackingCode": clean_str(head.get("codigoDeRastreio")),
                        "deliveryMethod": "CARRIER",
                        "transportCosts": {"freightCost": float(freight_total), "currencyCode": "BRL"},
                    },
                    "payment": {"installments": 1, "paymentMethod": "OUTROS"},
                    "financials": {
                        "currencyCode": "BRL",
                        "subtotalAmount": float(subtotal),
                        "discountAmount": float(discount_total),
                        "freightAmount": float(freight_total),
                    },
                    "status_history": [
                        {
                            "id": str(uuid.uuid4()),
                            "source": "pod_sales_sync",
                            "status": order_status,
                            "timestamp": now.isoformat(),
                            "updated_by": env.actor_id,
                        }
                    ],
                }
                if rep_id:
                    order_meta["salesRepresentativeId"] = rep_id
                    order_meta["salesRepresentativeName"] = rep_name

                order_views, order_meta = enforce_explicit_views(None, order_meta, cfg)
                total_amount = q2(subtotal + freight_total)
                new_orders.append(
                    (
                        order_uuid,
                        env.tenant_id,
                        order_code,
                        client_uuid,
                        order_date,
                        order_status,
                        float(total_amount),
                        order_views,
                        json.dumps(order_meta, ensure_ascii=False),
                        env.actor_id,
                        env.actor_id,
                        now,
                        now,
                    )
                )
            else:
                orders_touched.add(ex_order["uuid"])
                new_status = compute_order_status(statuses_raw, cfg.status_map)
                new_views, new_meta = enforce_explicit_views(ex_order["views"], ex_order["metadata"], cfg)
                new_meta["pod"] = build_order_pod_meta(pedido_id, rows, new_meta.get("pod"))

                delivery = dict(new_meta.get("delivery") or {})
                tracking = new_meta["pod"].get("codigoDeRastreio")
                if tracking:
                    delivery["trackingCode"] = tracking
                new_meta["delivery"] = delivery

                if new_status != ex_order["status_code"]:
                    hist = list(new_meta.get("status_history") or [])
                    hist.append(
                        {
                            "id": str(uuid.uuid4()),
                            "source": "pod_sales_sync",
                            "status": new_status,
                            "timestamp": now.isoformat(),
                            "updated_by": env.actor_id,
                        }
                    )
                    new_meta["status_history"] = hist

                if (
                    new_status != ex_order["status_code"]
                    or new_views != ex_order["views"]
                    or new_meta != ex_order["metadata"]
                ):
                    order_updates.append(
                        (
                            new_status,
                            new_views,
                            json.dumps(new_meta, ensure_ascii=False),
                            now,
                            env.actor_id,
                            ex_order["uuid"],
                        )
                    )

                # Itens do pedido existente
                ex_items = items_by_order_uuid.get(ex_order["uuid"], [])
                matches = match_existing_order_items(rows, ex_items, sku_to_prod)
                for idx, r in enumerate(rows):
                    pod_meta = build_item_pod_meta(r)
                    item_status = map_item_status(pod_meta["statusDoItem"], cfg.status_map)
                    ex_item = matches[idx]
                    if ex_item is not None:
                        simulated_pod_by_item_uuid[ex_item["uuid"]] = pod_meta
                        im = dict(ex_item["metadata"])
                        im["pod"] = pod_meta
                        if item_status != ex_item["status_code"]:
                            ihist = list(im.get("status_history") or [])
                            ihist.append(
                                {
                                    "id": str(uuid.uuid4()),
                                    "source": "pod_sales_sync",
                                    "status": item_status,
                                    "timestamp": now.isoformat(),
                                    "updated_by": env.actor_id,
                                }
                            )
                            im["status_history"] = ihist
                        iv, _ = enforce_explicit_views(ex_item["views"], None, cfg)
                        if (
                            item_status != ex_item["status_code"]
                            or iv != ex_item["views"]
                            or im != ex_item["metadata"]
                        ):
                            item_updates.append(
                                (
                                    item_status,
                                    iv,
                                    json.dumps(im, ensure_ascii=False),
                                    now,
                                    env.actor_id,
                                    ex_item["uuid"],
                                )
                            )
                    else:
                        # Item novo (ou cancelado ainda não presente) em pedido existente
                        if pod_meta["statusDoItem"] == CANCELLED_STATUS_LABEL and pod_meta["statusPagamento"] != PAID_STATUS_LABEL:
                            continue
                        sku_raw = norm_sku(r.get("sku"))
                        prod_uuid = sku_to_prod.get(sku_raw)
                        qty = to_decimal(r.get("quantidade"), Decimal("1"))
                        net = q2(to_decimal(r.get("valorComDesconto") or r.get("valorTotalCapa")))
                        unit_p = q2(net / qty) if qty > 0 else net
                        im = {
                            "sku": sku_raw,
                            "description": clean_str(r.get("titulo")) or "",
                            "unitCode": "UN",
                            "pod": pod_meta,
                            "status_history": [
                                {
                                    "id": str(uuid.uuid4()),
                                    "source": "pod_sales_sync",
                                    "status": item_status,
                                    "timestamp": now.isoformat(),
                                    "updated_by": env.actor_id,
                                }
                            ],
                        }
                        if pod_meta["statusDoItem"] != CANCELLED_STATUS_LABEL:
                            royalty = resolve_royalty_for_product(
                                prod_uuid, qty, prod_autor, comissoes_settings, name_to_person, cfg.author_aliases
                            )
                            if royalty:
                                im["commissionAmount"] = royalty["amount"]
                                im["commissions"] = [{"id": str(uuid.uuid4()), **royalty}]
                        iv, _ = enforce_explicit_views(None, None, cfg)
                        new_items.append(
                            (
                                str(uuid.uuid4()),
                                env.tenant_id,
                                ex_order["uuid"],
                                prod_uuid,
                                item_status,
                                float(qty),
                                float(unit_p),
                                float(net),
                                iv,
                                json.dumps(im, ensure_ascii=False),
                                env.actor_id,
                                env.actor_id,
                                now,
                                now,
                            )
                        )
                        simulated_new_pods.append(pod_meta)

        # Backfill global de preserveExplicitViews / remoção de 'notas-fiscais' em POD-* não tocados
        views_backfill_updates: list[tuple[Any, ...]] = []
        for ex_order in existing_orders.values():
            if ex_order["uuid"] in orders_touched:
                continue
            new_views, new_meta = enforce_explicit_views(ex_order["views"], ex_order["metadata"], cfg)
            if new_views != ex_order["views"] or new_meta != ex_order["metadata"]:
                views_backfill_updates.append(
                    (new_views, json.dumps(new_meta, ensure_ascii=False), now, env.actor_id, ex_order["uuid"])
                )

        if apply:
            if new_people:
                execute_values(
                    cur,
                    """
                    INSERT INTO app.people
                      (uuid, tenant_id, name, cpf_cnpj, views, is_active, created_by, updated_by, created_at, updated_at)
                    VALUES %s
                    """,
                    new_people,
                    page_size=500,
                )
            if new_contacts:
                execute_values(
                    cur,
                    """
                    INSERT INTO app.people_contacts
                      (uuid, tenant_id, people_id, label, contact_value, contact_type, is_default, created_by, updated_by, created_at, updated_at)
                    VALUES %s
                    """,
                    new_contacts,
                    page_size=500,
                )
            if new_orders:
                execute_values(
                    cur,
                    """
                    INSERT INTO app.sales_orders
                      (uuid, tenant_id, order_code, client_id, order_date, status_code, total_amount, views, metadata, created_by, updated_by, created_at, updated_at)
                    VALUES %s
                    """,
                    new_orders,
                    page_size=500,
                )
            if new_items:
                execute_values(
                    cur,
                    """
                    INSERT INTO app.sales_orders_items
                      (uuid, tenant_id, sales_order_id, product_id, status_code, quantity, unit_price, total_price, views, metadata, created_by, updated_by, created_at, updated_at)
                    VALUES %s
                    """,
                    new_items,
                    page_size=500,
                )
            if order_updates:
                execute_batch(
                    cur,
                    """
                    UPDATE app.sales_orders
                    SET status_code = %s, views = %s, metadata = %s::jsonb, updated_at = %s, updated_by = %s
                    WHERE uuid = %s
                    """,
                    order_updates,
                    page_size=500,
                )
            if item_updates:
                execute_batch(
                    cur,
                    """
                    UPDATE app.sales_orders_items
                    SET status_code = %s, views = %s, metadata = %s::jsonb, updated_at = %s, updated_by = %s
                    WHERE uuid = %s
                    """,
                    item_updates,
                    page_size=500,
                )
            if views_backfill_updates:
                execute_batch(
                    cur,
                    """
                    UPDATE app.sales_orders
                    SET views = %s, metadata = %s::jsonb, updated_at = %s, updated_by = %s
                    WHERE uuid = %s
                    """,
                    views_backfill_updates,
                    page_size=500,
                )

        # 4. Agregar AR + cash_receipts statelessly a partir do estado completo (DB + overlay em dry-run)
        if apply:
            cur.execute(
                """
                SELECT soi.metadata->'pod'
                FROM app.sales_orders_items soi
                JOIN app.sales_orders so ON so.uuid = soi.sales_order_id AND so.deleted_at IS NULL
                WHERE soi.tenant_id = %s AND soi.deleted_at IS NULL
                  AND so.order_code LIKE %s
                  AND soi.metadata ? 'pod'
                """,
                (env.tenant_id, prefix_like),
            )
            all_pod_items: list[dict[str, Any]] = [
                dict(r[0]) if isinstance(r[0], Mapping) else json.loads(r[0]) for r in cur.fetchall() if r[0]
            ]
        else:
            all_pod_items = []
            for item_uuid, item_dict in all_db_items_by_uuid.items():
                if item_uuid in simulated_pod_by_item_uuid:
                    all_pod_items.append(simulated_pod_by_item_uuid[item_uuid])
                elif (item_dict.get("metadata") or {}).get("pod"):
                    all_pod_items.append(dict(item_dict["metadata"]["pod"]))
            all_pod_items.extend(simulated_new_pods)

        buckets, audit = compute_cash_buckets(all_pod_items + batch_cancelled_paid_extra, cfg)

        # Carregar ARs `pod_payout_cash` existentes e cash_receipts existentes
        cur.execute(
            """
            SELECT uuid::text, metadata->>'cashMonth', amount, due_date, status_code, description, metadata
            FROM app.accounts_receivable
            WHERE tenant_id = %s AND deleted_at IS NULL AND metadata->>'source' = %s
            """,
            (env.tenant_id, AR_SOURCE_CASH),
        )
        existing_ar: dict[str, dict[str, Any]] = {}
        for r in cur.fetchall():
            cm = str(r[1] or "")
            if cm:
                existing_ar[cm] = {
                    "uuid": r[0],
                    "cash_month": cm,
                    "amount": q2(to_decimal(r[2])),
                    "due_date": r[3],
                    "status_code": r[4],
                    "description": r[5],
                    "metadata": dict(r[6]) if isinstance(r[6], Mapping) else {},
                }

        cur.execute(
            """
            SELECT uuid::text, account_receivable_id::text, amount, metadata->>'idempotencyKey'
            FROM app.cash_receipts
            WHERE tenant_id = %s AND deleted_at IS NULL AND metadata->>'source' = %s
            """,
            (env.tenant_id, AR_SOURCE_CASH),
        )
        existing_receipts_by_key: dict[str, tuple[str, Decimal]] = {}
        for r_uuid, _ar_id, r_amt, idem_key in cur.fetchall():
            if idem_key:
                existing_receipts_by_key[str(idem_key)] = (r_uuid, q2(to_decimal(r_amt)))

        ar_inserts = 0
        ar_updates = 0
        ar_uuid_by_month: dict[str, str] = {}
        all_receipt_actions: list[ReceiptAction] = []

        for cm in sorted(buckets, key=cash_month_sort_key):
            b = buckets[cm]
            due_dt = compute_ar_due_date(cm, cfg.payout_due_day, cfg.unscheduled_due_date)
            desc = format_ar_description(cm, cfg)
            ar_meta = {
                "source": AR_SOURCE_CASH,
                "cashMonth": cm,
                "unscheduled": cm == CASH_MONTH_UNSCHEDULED,
                "payoutBrl": float(b.total_amount),
                "paidBrl": float(b.paid_amount),
                "pendingBrl": float(b.pending_amount),
                "ordersCount": len(b.orders),
                "itemsCount": b.items_count,
                "syncedAt": now.isoformat(),
            }
            ex = existing_ar.get(cm)
            if ex is None:
                ar_uuid = str(uuid.uuid4())
                ar_inserts += 1
                if apply:
                    cur.execute(
                        """
                        INSERT INTO app.accounts_receivable
                          (uuid, tenant_id, client_id, description, amount, due_date, status_code, views, metadata, created_by, updated_by, created_at, updated_at)
                        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s::jsonb, %s, %s, %s, %s)
                        """,
                        (
                            ar_uuid,
                            env.tenant_id,
                            cfg.client_person_id,
                            desc,
                            float(b.total_amount),
                            due_dt,
                            "pending",
                            cfg.ar_views,
                            json.dumps(ar_meta, ensure_ascii=False),
                            env.actor_id,
                            env.actor_id,
                            now,
                            now,
                        ),
                    )
            else:
                ar_uuid = ex["uuid"]
                if (
                    ex["amount"] != b.total_amount
                    or ex["description"] != desc
                    or ex["metadata"].get("itemsCount") != b.items_count
                    or ex["metadata"].get("paidBrl") != float(b.paid_amount)
                ):
                    ar_updates += 1
                    if apply:
                        cur.execute(
                            """
                            UPDATE app.accounts_receivable
                            SET client_id = %s, description = %s, amount = %s, due_date = %s,
                                views = %s, metadata = %s::jsonb, updated_at = %s, updated_by = %s
                            WHERE uuid = %s
                            """,
                            (
                                cfg.client_person_id,
                                desc,
                                float(b.total_amount),
                                due_dt,
                                cfg.ar_views,
                                json.dumps(ar_meta, ensure_ascii=False),
                                now,
                                env.actor_id,
                                ar_uuid,
                            ),
                        )
            ar_uuid_by_month[cm] = ar_uuid
            all_receipt_actions.extend(plan_receipt_actions(cm, b.receipts_by_pay_date, existing_receipts_by_key))

        # Commit pedidos/itens/AR antes de chamar a API Concordia (FK `accountReceivableId`)
        if apply:
            pg.commit()

        mutating_actions = [a for a in all_receipt_actions if a.action in ("create", "replace", "delete")]
        receipts_created = 0
        receipts_replaced = 0
        receipts_deleted = 0

        if apply and mutating_actions:
            client = ConcordiaReceiptClient(env.api_url or "", env.api_key or "", origin=env.api_origin)
            for act in mutating_actions:
                ar_uuid = ar_uuid_by_month[act.cash_month]
                payload = {
                    "accountReceivableId": ar_uuid,
                    "receiptDate": f"{act.pay_date_iso}T12:00:00Z",
                    "amount": float(act.amount),
                    "paymentMethodCode": cfg.default_payment_method_code,
                    "views": cfg.receipt_views,
                    "metadata": {
                        "source": AR_SOURCE_CASH,
                        "idempotencyKey": act.idempotency_key,
                        "cashMonth": act.cash_month,
                        "payDate": act.pay_date_iso,
                    },
                }
                if act.action == "create":
                    client.create_receipt(payload)
                    receipts_created += 1
                elif act.action == "replace":
                    assert act.existing_uuid is not None
                    client.delete_receipt(act.existing_uuid)
                    client.create_receipt(payload)
                    receipts_replaced += 1
                elif act.action == "delete":
                    assert act.existing_uuid is not None
                    client.delete_receipt(act.existing_uuid)
                    receipts_deleted += 1

        # Re-sincronizar status_code de AR cujo amount mudou sem nova mutação de receipt
        if apply:
            for cm, ar_uuid in ar_uuid_by_month.items():
                cur.execute(
                    """
                    SELECT COALESCE(SUM(amount), 0)
                    FROM app.cash_receipts
                    WHERE tenant_id = %s AND deleted_at IS NULL AND account_receivable_id = %s
                    """,
                    (env.tenant_id, ar_uuid),
                )
                rec_sum = q2(to_decimal(cur.fetchone()[0]))
                expected_status = compute_ar_status(buckets[cm].total_amount, rec_sum)
                cur.execute(
                    """
                    UPDATE app.accounts_receivable
                    SET status_code = %s, updated_at = %s, updated_by = %s
                    WHERE uuid = %s AND status_code <> %s
                    """,
                    (expected_status, now, env.actor_id, ar_uuid, expected_status),
                )
            pg.commit()

        # Totais computados
        total_active_brl = q2(sum((b.total_amount for b in buckets.values()), Decimal("0.00")))
        total_paid_brl = q2(sum((b.paid_amount for b in buckets.values()), Decimal("0.00")))
        total_pending_brl = q2(sum((b.pending_amount for b in buckets.values()), Decimal("0.00")))

        # 5. Migração opcional de AR legado (`pod_payout`)
        cur.execute(
            """
            SELECT COUNT(*) FROM app.accounts_receivable
            WHERE tenant_id = %s AND deleted_at IS NULL AND metadata->>'source' = %s
            """,
            (env.tenant_id, AR_SOURCE_LEGACY),
        )
        legacy_ar_count = int(cur.fetchone()[0])
        legacy_ar_deleted = 0

        if migrate_legacy_ar and legacy_ar_count > 0 and apply:
            cur.execute(
                """
                SELECT COALESCE(SUM(amount), 0) FROM app.accounts_receivable
                WHERE tenant_id = %s AND deleted_at IS NULL AND metadata->>'source' = %s
                """,
                (env.tenant_id, AR_SOURCE_CASH),
            )
            db_ar_total = q2(to_decimal(cur.fetchone()[0]))
            cur.execute(
                """
                SELECT COALESCE(SUM(amount), 0) FROM app.cash_receipts
                WHERE tenant_id = %s AND deleted_at IS NULL AND metadata->>'source' = %s
                """,
                (env.tenant_id, AR_SOURCE_CASH),
            )
            db_rcpt_total = q2(to_decimal(cur.fetchone()[0]))
            if abs(db_ar_total - total_active_brl) >= Decimal("0.01"):
                raise RuntimeError(
                    f"Abortando --migrate-legacy-ar: AR DB ({db_ar_total}) != esperado ({total_active_brl})"
                )
            if abs(db_rcpt_total - total_paid_brl) >= Decimal("0.01"):
                raise RuntimeError(
                    f"Abortando --migrate-legacy-ar: Receipts DB ({db_rcpt_total}) != esperado ({total_paid_brl})"
                )
            cur.execute(
                """
                UPDATE app.accounts_receivable
                SET deleted_at = %s, updated_at = %s, updated_by = %s
                WHERE tenant_id = %s AND deleted_at IS NULL AND metadata->>'source' = %s
                """,
                (now, now, env.actor_id, env.tenant_id, AR_SOURCE_LEGACY),
            )
            legacy_ar_deleted = int(cur.rowcount)
            pg.commit()

        # 6. Salvar backup somente com --apply
        backup_saved = False
        if save_backup is not None and apply:
            _atomic_write_json(save_backup, sales_rows)
            backup_saved = True

        summary = {
            "mode": "APPLY" if apply else "DRY-RUN",
            "source": source_label,
            "fetchedRows": len(sales_rows),
            "ordersCreated": len(new_orders),
            "ordersUpdated": len(order_updates),
            "ordersViewsBackfilled": len(views_backfill_updates),
            "itemsCreated": len(new_items),
            "itemsUpdated": len(item_updates),
            "peopleCreated": len(new_people),
            "skippedCancelledOnlyOrders": skipped_cancelled_only,
            "arInserts": ar_inserts,
            "arUpdates": ar_updates,
            "receiptsPlanned": {
                "create": sum(1 for a in all_receipt_actions if a.action == "create"),
                "replace": sum(1 for a in all_receipt_actions if a.action == "replace"),
                "delete": sum(1 for a in all_receipt_actions if a.action == "delete"),
                "noop": sum(1 for a in all_receipt_actions if a.action == "noop"),
            },
            "receiptsExecuted": {
                "created": receipts_created,
                "replaced": receipts_replaced,
                "deleted": receipts_deleted,
            },
            "totals": {
                "activeBrl": str(total_active_brl),
                "paidBrl": str(total_paid_brl),
                "pendingBrl": str(total_pending_brl),
            },
            "buckets": {
                cm: {
                    "items": b.items_count,
                    "orders": len(b.orders),
                    "totalBrl": str(b.total_amount),
                    "paidBrl": str(b.paid_amount),
                    "pendingBrl": str(b.pending_amount),
                }
                for cm, b in sorted(buckets.items(), key=lambda kv: cash_month_sort_key(kv[0]))
            },
            "audit": {
                "cancelledPaidCount": audit.cancelled_paid_count,
                "cancelledPaidBrl": str(audit.cancelled_paid_brl),
                "unscheduledCount": audit.unscheduled_count,
                "unscheduledBrl": str(audit.unscheduled_brl),
            },
            "legacyAr": {
                "activeBefore": legacy_ar_count,
                "softDeleted": legacy_ar_deleted,
            },
            "backupSaved": backup_saved,
            "elapsedSec": round(time.time() - t0, 2),
        }
        return summary
    except Exception:
        pg.rollback()
        raise
    finally:
        pg.close()


def print_summary(summary: Mapping[str, Any]) -> None:
    tot = summary["totals"]
    aud = summary["audit"]
    rp = summary["receiptsPlanned"]
    print(
        f"[{summary['mode']}] source={summary['source']} fetched={summary['fetchedRows']} | "
        f"orders=+{summary['ordersCreated']}/~{summary['ordersUpdated']} (views_backfill={summary['ordersViewsBackfilled']}) | "
        f"items=+{summary['itemsCreated']}/~{summary['itemsUpdated']} | "
        f"ar=+{summary['arInserts']}/~{summary['arUpdates']} | "
        f"receipts(create={rp['create']}, replace={rp['replace']}, delete={rp['delete']}, noop={rp['noop']}) | "
        f"tempo={summary['elapsedSec']}s"
    )
    print(
        f"  Totais ativos: {format_brl(Decimal(tot['activeBrl']))} | "
        f"Pago: {format_brl(Decimal(tot['paidBrl']))} | "
        f"Pendente: {format_brl(Decimal(tot['pendingBrl']))}"
    )
    print("  Buckets por cashMonth:")
    for cm, b in summary["buckets"].items():
        if Decimal(b["pendingBrl"]) > 0 or cm in ("12/2026", "01/2027", "02/2027", CASH_MONTH_UNSCHEDULED):
            print(
                f"    {cm:>11s}: items={b['items']:3d} orders={b['orders']:3d} "
                f"total={format_brl(Decimal(b['totalBrl'])):>12s} "
                f"paid={format_brl(Decimal(b['paidBrl'])):>12s} "
                f"pend={format_brl(Decimal(b['pendingBrl'])):>12s}"
            )
    print(
        f"  Auditoria: cancelados-pagos={aud['cancelledPaidCount']} ({format_brl(Decimal(aud['cancelledPaidBrl']))}) | "
        f"sem-previsao={aud['unscheduledCount']} ({format_brl(Decimal(aud['unscheduledBrl']))})"
    )
    if summary["legacyAr"]["activeBefore"] or summary["legacyAr"]["softDeleted"]:
        print(
            f"  AR legado ({AR_SOURCE_LEGACY}): ativos_antes={summary['legacyAr']['activeBefore']} "
            f"soft_deleted={summary['legacyAr']['softDeleted']}"
        )


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Sync de vendas, AR (caixa) e cash_receipts PoD (UmLivro).")
    parser.add_argument("--env-file", type=Path, default=None, help="Arquivo .env opcional (ex: 6-publish/.env.local)")
    parser.add_argument("--seed-config", action="store_true", help="Inicializa app.modules_settings (pod_sync)")
    parser.add_argument("--client-person-id", default=None, help="UUID da pessoa UmLivro para --seed-config")
    parser.add_argument("--client-person-name", default=None, help="Nome da pessoa UmLivro para lookup em --seed-config")
    parser.add_argument("--config-json", type=Path, default=None, help="JSON opcional com overrides para --seed-config")
    parser.add_argument("--mode", choices=("incremental", "full"), default="incremental")
    parser.add_argument("--days", type=int, default=90, help="Janela em dias no modo incremental")
    parser.add_argument("--input-json", type=Path, default=None, help="Lê vendas de JSON local ao invés do portal live")
    parser.add_argument("--save-backup", type=Path, default=None, help="Salva backup JSON (apenas com --apply)")
    parser.add_argument("--migrate-legacy-ar", action="store_true", help="Soft-delete AR legado (source=pod_payout) após validar totais")
    parser.add_argument("--dry-run", action="store_true", help="Simula sem mutar DB/API (padrão)")
    parser.add_argument("--apply", action="store_true", help="Aplica mutações em DB, API e --save-backup")
    parser.add_argument("--json", action="store_true", help="Imprime resumo completo em JSON")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_arg_parser().parse_args(argv)
    if args.dry_run and args.apply:
        raise SystemExit("Erro: não informe --dry-run e --apply juntos.")
    apply = bool(args.apply)
    env = load_runtime_env(args.env_file)

    if args.seed_config:
        overrides = json.loads(args.config_json.read_text(encoding="utf-8")) if args.config_json else None
        settings = seed_pod_sync_config(
            env,
            apply=apply,
            client_person_id=args.client_person_id,
            client_person_name=args.client_person_name,
            overrides=overrides,
        )
        mode_lbl = "APPLY" if apply else "DRY-RUN"
        print(f"[{mode_lbl}] pod_sync config:\n{json.dumps(settings, ensure_ascii=False, indent=2)}")
        return 0

    browsers_dir = PUBLISH_DIR.parent / ".cache" / "playwright"
    summary = run_sync(
        env,
        mode=args.mode,
        days=args.days,
        input_json=args.input_json,
        save_backup=args.save_backup,
        migrate_legacy_ar=args.migrate_legacy_ar,
        apply=apply,
        browsers_dir=browsers_dir if browsers_dir.is_dir() else None,
    )
    if args.json:
        print(json.dumps(summary, ensure_ascii=False, indent=2))
    else:
        print_summary(summary)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
