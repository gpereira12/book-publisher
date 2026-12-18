"""Importação idempotente de pedidos PoD (UmLivro) + vínculo de autores e royalties no Concordia."""

from __future__ import annotations

import argparse
import json
import pathlib
import re
import time
import uuid
from collections import defaultdict
from datetime import datetime, timezone
from typing import Any

import psycopg2
from psycopg2.extras import execute_values

API_ENV_PATH = pathlib.Path("/Users/gabrielpereira/Desktop/Projetos/Nexus/immaculata/api-concordia/.env")
POD_SALES_PATH = pathlib.Path("~/Documents/Editora/BACKUP_POD/pod_sales.json").expanduser()

TENANT_ID = "01a17b8a-eecf-7000-8000-55f23c03a820"
ACTOR_ID = "549559c5-989f-449b-94eb-8eddbd4b8f47"
VIVENDO_NA_BORDA_UUID = "01a18a14-4430-7742-bd66-adfecf30337d"

ELIGIBLE_AUTHORS: dict[str, tuple[str, str]] = {
    "mary lopes": ("c0d2e1ea-05be-4d5a-ac11-bb54240aeeb7", "Mary Lopes Esteves Frizanco"),
    "mariana frizanco": ("c0d2e1ea-05be-4d5a-ac11-bb54240aeeb7", "Mary Lopes Esteves Frizanco"),
    "amanda de magalhães silva vaslin": (
        "40ec5806-2852-4ea0-8b5c-ad7bcdeb1735",
        "Amanda de Magalhães Silva Vaslin",
    ),
    "luciana mota pereira": ("01a26651-d533-7000-8b3c-c3cfb2630bfd", "Luciana Mota"),
    "luciana mota": ("01a26651-d533-7000-8b3c-c3cfb2630bfd", "Luciana Mota"),
}

ROYALTY_PER_COPY = 8.0
BATCH_SIZE = 500


def load_pg_url() -> str:
    data = json.loads(API_ENV_PATH.read_text(encoding="utf-8"))
    return str(data["neon"]["main"]["url-direct"])


def norm_sku(val: Any) -> str:
    return re.sub(r"[^0-9A-Za-z]", "", str(val or "")).upper()


def clean_str(val: Any) -> str | None:
    s = str(val or "").strip()
    return s if s else None


def to_float(val: Any, default: float = 0.0) -> float:
    if val is None or val == "":
        return default
    if isinstance(val, (int, float)):
        return float(val)
    s = str(val).strip().replace(",", ".")
    try:
        return float(s)
    except ValueError:
        return default


def parse_pod_date(val: Any) -> datetime:
    s = str(val or "").strip()
    for fmt in ("%d/%m/%Y %H:%M:%S", "%d/%m/%Y"):
        try:
            dt = datetime.strptime(s[:19], fmt)
            return dt.replace(tzinfo=timezone.utc)
        except ValueError:
            pass
    return datetime.now(timezone.utc)


def extract_attr_str(val: Any) -> str:
    if isinstance(val, dict):
        return str(val.get("value") or "").strip()
    return str(val or "").strip()


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    if not args.dry_run and not args.apply:
        parser.error("Informe --dry-run ou --apply")

    t0 = time.time()
    sales_rows = json.loads(POD_SALES_PATH.read_text(encoding="utf-8"))

    pg = psycopg2.connect(load_pg_url(), sslmode="require")
    pg.autocommit = False
    cur = pg.cursor()
    now = datetime.now(timezone.utc)

    # 1. Corrigir autor de Vivendo na Borda -> Mary Lopes e garantir views das 3 autoras
    if args.apply:
        cur.execute(
            """
            UPDATE app.produtos_attributes
            SET value = %s::jsonb, updated_at = %s, updated_by = %s
            WHERE tenant_id = %s AND produto_id = %s AND attribute_code = 'autor' AND deleted_at IS NULL
            """,
            (json.dumps({"type": "value", "value": "Mary Lopes"}), now, ACTOR_ID, TENANT_ID, VIVENDO_NA_BORDA_UUID),
        )
        for author_uuid in {u for u, _ in ELIGIBLE_AUTHORS.values()}:
            for view_name in ("vendas", "representantes-comerciais"):
                cur.execute(
                    """
                    UPDATE app.people
                    SET views = array_append(COALESCE(views, '{}'::text[]), %s), updated_at = %s
                    WHERE tenant_id = %s AND uuid = %s AND deleted_at IS NULL
                      AND NOT (%s = ANY(COALESCE(views, '{}'::text[])))
                    """,
                    (view_name, now, TENANT_ID, author_uuid, view_name),
                )
        pg.commit()

    # 2. Carregar produtos, autores, pessoas e pedidos existentes
    cur.execute(
        "SELECT uuid::text, codigo FROM app.produtos WHERE tenant_id = %s AND deleted_at IS NULL",
        (TENANT_ID,),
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
        (TENANT_ID,),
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
        "SELECT uuid::text, LOWER(TRIM(name)) FROM app.people WHERE tenant_id = %s AND deleted_at IS NULL",
        (TENANT_ID,),
    )
    name_to_person: dict[str, str] = {}
    for uid, lname in cur.fetchall():
        if lname and lname not in name_to_person:
            name_to_person[lname] = uid

    cur.execute(
        "SELECT order_code FROM app.sales_orders WHERE tenant_id = %s AND deleted_at IS NULL AND order_code LIKE 'POD-%%'",
        (TENANT_ID,),
    )
    existing_pod_codes = {r[0] for r in cur.fetchall()}

    # 3. Agrupar linhas por pedido
    orders_grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in sales_rows:
        orders_grouped[str(row.get("pedido"))].append(row)

    new_people_rows: list[tuple[Any, ...]] = []
    new_contacts_rows: list[tuple[Any, ...]] = []
    new_orders_rows: list[tuple[Any, ...]] = []
    new_items_rows: list[tuple[Any, ...]] = []

    skipped_existing = 0
    skipped_cancelled_only = 0
    created_orders = 0
    created_items = 0
    royalty_by_author: dict[str, dict[str, Any]] = defaultdict(lambda: {"orders": 0, "copies": 0, "brl": 0.0})

    for pedido_id, rows in orders_grouped.items():
        order_code = f"POD-{pedido_id}"
        if order_code in existing_pod_codes:
            skipped_existing += 1
            continue

        valid_rows = [r for r in rows if str(r.get("statusDoItem") or "").strip() != "Item Cancelado"]
        if not valid_rows:
            skipped_cancelled_only += 1
            continue

        head = valid_rows[0]
        canal = clean_str(head.get("canal")) or "UMLIVRO"
        buyer_name = clean_str(head.get("nomeComprador")) or clean_str(head.get("nomeEntrega"))
        if not buyer_name:
            buyer_name = f"Marketplace PoD - {canal}"

        b_key = buyer_name.lower()
        client_uuid = name_to_person.get(b_key)
        if not client_uuid:
            client_uuid = str(uuid.uuid4())
            name_to_person[b_key] = client_uuid
            new_people_rows.append(
                (client_uuid, TENANT_ID, buyer_name, None, ["vendas"], True, ACTOR_ID, ACTOR_ID, now, now)
            )
            email = clean_str(head.get("eMail"))
            phone = clean_str(head.get("telefone"))
            if email:
                new_contacts_rows.append(
                    (str(uuid.uuid4()), TENANT_ID, client_uuid, "Principal", email, "email", True, ACTOR_ID, ACTOR_ID, now, now)
                )
            if phone:
                new_contacts_rows.append(
                    (str(uuid.uuid4()), TENANT_ID, client_uuid, "Telefone", phone, "phone", not bool(email), ACTOR_ID, ACTOR_ID, now, now)
                )

        all_done = all(
            str(r.get("statusDoItem") or "").strip() in ("Item Entregue", "Item Expedido")
            for r in valid_rows
        )
        order_status = "completed" if all_done else "approved"
        order_date = parse_pod_date(head.get("dataVenda") or head.get("dataCompra"))

        subtotal = 0.0
        discount_total = 0.0
        freight_total = to_float(head.get("valorFrete"))
        rep_id: str | None = None
        rep_name: str | None = None
        order_uuid = str(uuid.uuid4())

        order_items_buf: list[tuple[Any, ...]] = []
        order_royalty_authors_seen: set[str] = set()

        for r in valid_rows:
            sku_raw = norm_sku(r.get("sku"))
            prod_uuid = sku_to_prod.get(sku_raw)
            qty = to_float(r.get("quantidade"), 1.0)
            gross = to_float(r.get("valorTotalCapa"))
            disc = to_float(r.get("valorDoDesconto"))
            net = to_float(r.get("valorComDesconto"), max(gross - disc, 0.0))
            unit_p = round(net / qty, 2) if qty > 0 else round(net, 2)

            subtotal += net
            discount_total += disc

            author_raw = prod_autor.get(prod_uuid, "") if prod_uuid else ""
            if prod_uuid == VIVENDO_NA_BORDA_UUID:
                author_raw = "Mary Lopes"
            eligible = ELIGIBLE_AUTHORS.get(author_raw.strip().lower())

            item_meta: dict[str, Any] = {
                "sku": sku_raw,
                "description": clean_str(r.get("titulo")) or "",
                "unitCode": "UN",
                "status_history": [
                    {
                        "id": str(uuid.uuid4()),
                        "source": "pod_import",
                        "status": "delivered" if order_status == "completed" else "pending",
                        "timestamp": now.isoformat(),
                        "updated_by": ACTOR_ID,
                    }
                ],
            }
            if eligible:
                a_uuid, a_name = eligible
                if not rep_id:
                    rep_id, rep_name = a_uuid, a_name
                royalty = round(ROYALTY_PER_COPY * qty, 2)
                item_meta["commissionAmount"] = royalty
                item_meta["commissions"] = [
                    {
                        "id": str(uuid.uuid4()),
                        "peopleId": a_uuid,
                        "peopleName": a_name,
                        "beneficiaryName": a_name,
                        "type": "fixed",
                        "value": ROYALTY_PER_COPY,
                        "amount": royalty,
                    }
                ]
                royalty_by_author[a_name]["copies"] += int(qty)
                royalty_by_author[a_name]["brl"] = round(royalty_by_author[a_name]["brl"] + royalty, 2)
                if a_name not in order_royalty_authors_seen:
                    royalty_by_author[a_name]["orders"] += 1
                    order_royalty_authors_seen.add(a_name)

            order_items_buf.append(
                (
                    str(uuid.uuid4()),
                    TENANT_ID,
                    order_uuid,
                    prod_uuid,
                    "delivered" if order_status == "completed" else "pending",
                    qty,
                    unit_p,
                    round(net, 2),
                    ["vendas"],  # POD-* já faturado pela MetaBrasil/UmLivro; fora da fila de NF
                    json.dumps(item_meta, ensure_ascii=False),
                    ACTOR_ID,
                    ACTOR_ID,
                    now,
                    now,
                )
            )
            created_items += 1

        total_amount = round(subtotal + freight_total, 2)
        order_meta: dict[str, Any] = {
            "ublVersion": "2.1",
            "salesChannel": "MARKETPLACE",
            "tags": ["PoD", "UmLivro", canal],
            "customerOrderReference": clean_str(head.get("pedidoCanal")) or pedido_id,
            "notes": f"Importado do Portal PoD (UmLivro) — Canal: {canal} | Pedido PoD: {pedido_id}",
            "pod": {
                "pedido": pedido_id,
                "canal": canal,
                "pedidoCanal": clean_str(head.get("pedidoCanal")),
                "nf": clean_str(head.get("numeroNf") or head.get("nf")),
                "chaveNf": clean_str(head.get("chaveNf")),
                "codigoDeRastreio": clean_str(head.get("codigoDeRastreio")),
            },
            "delivery": {
                "incoterm": "CIF",
                "carrierName": clean_str(head.get("formaDeEnvio")),
                "trackingCode": clean_str(head.get("codigoDeRastreio")),
                "deliveryMethod": "CARRIER",
                "transportCosts": {"freightCost": round(freight_total, 2), "currencyCode": "BRL"},
            },
            "payment": {"installments": 1, "paymentMethod": "OUTROS"},
            "financials": {
                "currencyCode": "BRL",
                "subtotalAmount": round(subtotal, 2),
                "discountAmount": round(discount_total, 2),
                "freightAmount": round(freight_total, 2),
            },
            "status_history": [
                {
                    "id": str(uuid.uuid4()),
                    "source": "pod_import",
                    "status": order_status,
                    "timestamp": now.isoformat(),
                    "updated_by": ACTOR_ID,
                }
            ],
        }
        if rep_id:
            order_meta["salesRepresentativeId"] = rep_id
            order_meta["salesRepresentativeName"] = rep_name

        new_orders_rows.append(
            (
                order_uuid,
                TENANT_ID,
                order_code,
                client_uuid,
                order_date,
                order_status,
                total_amount,
                ["vendas"],  # POD-* já faturado pela MetaBrasil/UmLivro; fora da fila de NF
                json.dumps(order_meta, ensure_ascii=False),
                ACTOR_ID,
                ACTOR_ID,
                now,
                now,
            )
        )
        new_items_rows.extend(order_items_buf)
        created_orders += 1

    if args.apply:
        if new_people_rows:
            execute_values(
                cur,
                """
                INSERT INTO app.people
                  (uuid, tenant_id, name, cpf_cnpj, views, is_active, created_by, updated_by, created_at, updated_at)
                VALUES %s
                """,
                new_people_rows,
                page_size=BATCH_SIZE,
            )
        if new_contacts_rows:
            execute_values(
                cur,
                """
                INSERT INTO app.people_contacts
                  (uuid, tenant_id, people_id, label, contact_value, contact_type, is_default, created_by, updated_by, created_at, updated_at)
                VALUES %s
                """,
                new_contacts_rows,
                page_size=BATCH_SIZE,
            )
        if new_orders_rows:
            execute_values(
                cur,
                """
                INSERT INTO app.sales_orders
                  (uuid, tenant_id, order_code, client_id, order_date, status_code, total_amount, views, metadata, created_by, updated_by, created_at, updated_at)
                VALUES %s
                """,
                new_orders_rows,
                page_size=BATCH_SIZE,
            )
        if new_items_rows:
            execute_values(
                cur,
                """
                INSERT INTO app.sales_orders_items
                  (uuid, tenant_id, sales_order_id, product_id, status_code, quantity, unit_price, total_price, views, metadata, created_by, updated_by, created_at, updated_at)
                VALUES %s
                """,
                new_items_rows,
                page_size=BATCH_SIZE,
            )
        pg.commit()

    elapsed = time.time() - t0
    mode = "APPLY" if args.apply else "DRY-RUN"
    print(f"[{mode}] pedidos_criar={created_orders} | itens_criar={created_items} | pessoas_novas={len(new_people_rows)} | pulados_existentes={skipped_existing} | pulados_cancelados={skipped_cancelled_only} | tempo={elapsed:.2f}s")
    for a_name, st in sorted(royalty_by_author.items(), key=lambda kv: -kv[1]["brl"]):
        print(f"  Royalty -> {a_name}: {st['orders']} pedidos | {st['copies']} exemplares | R$ {st['brl']:.2f}")

    pg.close()


if __name__ == "__main__":
    main()
