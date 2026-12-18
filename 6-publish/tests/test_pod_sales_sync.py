"""Testes unitários para 6-publish/pod_sales_sync.py (puros, sem DB/Playwright/HTTP)."""

from __future__ import annotations

import sys
from decimal import Decimal
from pathlib import Path

import pytest

PUBLISH_DIR = Path(__file__).resolve().parent.parent
if str(PUBLISH_DIR) not in sys.path:
    sys.path.insert(0, str(PUBLISH_DIR))

import pod_sales_sync as pss  # noqa: E402


def _make_cfg(**overrides) -> pss.PodSyncConfig:
    base = dict(pss.DEFAULT_SEED_SETTINGS)
    base["clientPersonId"] = "00000000-0000-7000-8000-000000000001"
    base.update(overrides)
    return pss.PodSyncConfig.from_settings(base)


def test_config_requires_mandatory_keys() -> None:
    with pytest.raises(ValueError, match="clientPersonId"):
        pss.PodSyncConfig.from_settings({})


def test_compute_cash_month_priority() -> None:
    assert pss.compute_cash_month({"mesPrevisaoDePagamento": "12/2026", "statusPagamento": "Não Pago"}) == "12/2026"
    assert (
        pss.compute_cash_month(
            {"mesPrevisaoDePagamento": "", "statusPagamento": "Pago", "dataDePagamento": "15/11/2026"}
        )
        == "11/2026"
    )
    assert pss.compute_cash_month({"mesPrevisaoDePagamento": "", "statusPagamento": "Não Pago"}) == "UNSCHEDULED"
    assert (
        pss.compute_cash_month({"mesPrevisaoDePagamento": None, "statusPagamento": "Pago", "dataDePagamento": ""})
        == "UNSCHEDULED"
    )


def test_idempotency_key_and_pay_date_fallback() -> None:
    # Com dataDePagamento preenchida
    dt1 = pss.compute_pay_date_iso({"dataDePagamento": "18/12/2026 10:00:00"}, "12/2026", 15, "2099-12-31T12:00:00+00:00")
    assert dt1 == "2026-12-18"
    assert pss.make_idempotency_key("12/2026", dt1) == "pod:12/2026:2026-12-18"

    # Sem dataDePagamento (caso real de 1637 itens pagos no UmLivro) -> usa payoutDueDay do cashMonth
    dt2 = pss.compute_pay_date_iso({"dataDePagamento": ""}, "07/2025", 15, "2099-12-31T12:00:00+00:00")
    assert dt2 == "2025-07-15"
    assert pss.make_idempotency_key("07/2025", dt2) == "pod:07/2025:2025-07-15"


def test_plan_receipt_actions_create_replace_noop_delete() -> None:
    desired = {
        "2026-12-15": Decimal("100.00"),  # create
        "2026-12-20": Decimal("250.50"),  # replace (diff >= 0.01)
        "2026-12-25": Decimal("50.00"),   # noop (diff < 0.01)
    }
    existing = {
        "pod:12/2026:2026-12-20": ("uuid-old-20", Decimal("240.00")),
        "pod:12/2026:2026-12-25": ("uuid-old-25", Decimal("50.00")),
        "pod:12/2026:2026-12-01": ("uuid-old-01", Decimal("10.00")),  # delete
        "pod:11/2026:2026-11-15": ("uuid-other-month", Decimal("99.00")),  # ignored
    }
    actions = {a.idempotency_key: a for a in pss.plan_receipt_actions("12/2026", desired, existing)}
    assert set(actions) == {
        "pod:12/2026:2026-12-15",
        "pod:12/2026:2026-12-20",
        "pod:12/2026:2026-12-25",
        "pod:12/2026:2026-12-01",
    }
    assert actions["pod:12/2026:2026-12-15"].action == "create"
    assert actions["pod:12/2026:2026-12-20"].action == "replace"
    assert actions["pod:12/2026:2026-12-20"].existing_uuid == "uuid-old-20"
    assert actions["pod:12/2026:2026-12-25"].action == "noop"
    assert actions["pod:12/2026:2026-12-01"].action == "delete"
    assert actions["pod:12/2026:2026-12-01"].existing_uuid == "uuid-old-01"


def test_enforce_explicit_views_strips_notas_fiscais() -> None:
    cfg = _make_cfg(preserveExplicitViews=True, orderViews=["vendas"])
    views, meta = pss.enforce_explicit_views(["vendas", "notas-fiscais"], {"foo": "bar"}, cfg)
    assert views == ["vendas"]
    assert "notas-fiscais" not in views
    assert meta["preserveExplicitViews"] is True
    assert meta["foo"] == "bar"


def test_status_transition_mapping() -> None:
    smap = pss.SEED_DEFAULT_STATUS_MAP
    assert pss.map_item_status("Item Entregue", smap) == "delivered"
    assert pss.map_item_status("Item Expedido", smap) == "delivered"
    assert pss.map_item_status("Embalado", smap) == "ready"
    assert pss.map_item_status("Item em Produção", smap) == "preparing"
    assert pss.map_item_status("Item Recebido", smap) == "pending"
    assert pss.map_item_status("Item Cancelado", smap) == "cancelled"

    assert pss.compute_order_status(["Item Cancelado", "Item Cancelado"], smap) == "cancelled"
    assert pss.compute_order_status(["Item Entregue", "Item Cancelado"], smap) == "completed"
    assert pss.compute_order_status(["Item Entregue", "Item em Produção"], smap) == "approved"


def test_cancelled_paid_excluded_and_audited() -> None:
    cfg = _make_cfg(includeCancelledPaid=False)
    items = [
        {"item": "1", "pedido": "10", "statusDoItem": "Item Entregue", "statusPagamento": "Pago", "mesPrevisaoDePagamento": "11/2026", "comissaoR": "30.00"},
        {"item": "2", "pedido": "11", "statusDoItem": "Item Cancelado", "statusPagamento": "Pago", "mesPrevisaoDePagamento": "11/2026", "comissaoR": "15.50"},
        {"item": "3", "pedido": "12", "statusDoItem": "Item Cancelado", "statusPagamento": "Não Pago", "mesPrevisaoDePagamento": "11/2026", "comissaoR": "20.00"},
        {"item": "4", "pedido": "13", "statusDoItem": "Item em Produção", "statusPagamento": "Não Pago", "mesPrevisaoDePagamento": "", "comissaoR": "336.31"},
    ]
    buckets, audit = pss.compute_cash_buckets(items, cfg)
    assert buckets["11/2026"].total_amount == Decimal("30.00")
    assert buckets["11/2026"].paid_amount == Decimal("30.00")
    assert buckets["UNSCHEDULED"].pending_amount == Decimal("336.31")
    assert audit.cancelled_paid_count == 1
    assert audit.cancelled_paid_brl == Decimal("15.50")
    assert audit.unscheduled_count == 1
    assert audit.unscheduled_brl == Decimal("336.31")


def test_incremental_safety_preserves_older_months() -> None:
    """Simula modo incremental: itens antigos ficam em DB (`metadata.pod`) e apenas recentes entram no overlay."""
    cfg = _make_cfg()
    db_items_old = {
        "u-old": {"item": "100", "pedido": "1", "statusDoItem": "Item Entregue", "statusPagamento": "Pago", "mesPrevisaoDePagamento": "07/2025", "comissaoR": "100.00"},
        "u-cur": {"item": "200", "pedido": "2", "statusDoItem": "Item em Produção", "statusPagamento": "Não Pago", "mesPrevisaoDePagamento": "12/2026", "comissaoR": "50.00"},
    }
    incremental_overlay = {
        "u-cur": {"item": "200", "pedido": "2", "statusDoItem": "Item Entregue", "statusPagamento": "Pago", "mesPrevisaoDePagamento": "12/2026", "dataDePagamento": "15/12/2026", "comissaoR": "50.00"},
    }
    new_items = [
        {"item": "300", "pedido": "3", "statusDoItem": "Item Recebido", "statusPagamento": "Não Pago", "mesPrevisaoDePagamento": "02/2027", "comissaoR": "25.00"},
    ]
    merged = [incremental_overlay.get(k, v) for k, v in db_items_old.items()] + new_items
    buckets, _ = pss.compute_cash_buckets(merged, cfg)
    assert buckets["07/2025"].total_amount == Decimal("100.00")
    assert buckets["07/2025"].paid_amount == Decimal("100.00")
    assert buckets["12/2026"].paid_amount == Decimal("50.00")
    assert buckets["12/2026"].pending_amount == Decimal("0.00")
    assert buckets["02/2027"].pending_amount == Decimal("25.00")


def test_match_existing_order_items_prefers_pod_item_then_sku() -> None:
    existing = [
        {"uuid": "e1", "product_id": "p1", "quantity": 1, "metadata": {"sku": "978111", "pod": {"item": "501"}}},
        {"uuid": "e2", "product_id": "p2", "quantity": 2, "metadata": {"sku": "978222"}},
    ]
    incoming = [
        {"item": "501", "sku": "978-111", "quantidade": "1"},
        {"item": "502", "sku": "978222", "quantidade": "2"},
        {"item": "503", "sku": "978999", "quantidade": "1"},
    ]
    m = pss.match_existing_order_items(incoming, existing, {"978111": "p1", "978222": "p2"})
    assert m[0]["uuid"] == "e1"
    assert m[1]["uuid"] == "e2"
    assert m[2] is None


def test_deduplicate_rows_by_item() -> None:
    rows = [
        {"item": 1, "pedido": 10, "comissaoR": "0"},
        {"item": 2, "pedido": 11, "comissaoR": "10"},
        {"item": 1, "pedido": 10, "comissaoR": "12.50"},
    ]
    out = pss.deduplicate_rows(rows)
    assert len(out) == 2
    by_item = {str(r["item"]): r for r in out}
    assert by_item["1"]["comissaoR"] == "12.50"


def test_receipt_client_sets_origin_and_referer() -> None:
    c1 = pss.ConcordiaReceiptClient("https://api.concordiaerp.com/api", "cnd_live_test", origin="https://example.org/")
    assert c1.session.headers["Origin"] == "https://example.org"
    assert c1.session.headers["Referer"] == "https://example.org/"

    c2 = pss.ConcordiaReceiptClient("https://api.concordiaerp.com/api/v1", "cnd_live_test")
    assert c2.session.headers["Origin"] == "https://api.concordiaerp.com"
    assert c2.session.headers["Referer"] == "https://api.concordiaerp.com/"

