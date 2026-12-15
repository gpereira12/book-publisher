"""Testes unitários para pod_catalog_audit e pod_upload."""

from __future__ import annotations

import sys
from pathlib import Path

PUBLISH_DIR = Path(__file__).resolve().parents[1]
if str(PUBLISH_DIR) not in sys.path:
    sys.path.insert(0, str(PUBLISH_DIR))

from pod_catalog_audit import norm_isbn, norm_title, reconcile_catalogs  # noqa: E402
from pod_upload import build_pod_payload, canonical_pod_filename, validate_manifest  # noqa: E402


def test_norm_isbn_and_title() -> None:
    assert norm_isbn("978-65-80303-10-6") == "9786580303106"
    assert norm_title("Exercícios Espirituais: Prática da Oração") == "exercicios espirituais pratica da oracao"


def test_reconcile_catalogs_classifications_and_pricing_flags() -> None:
    concordia = [
        {
            "uuid": "u1",
            "codigo": "9786580303106",
            "isbn": "9786580303106",
            "codigo_norm": "9786580303106",
            "nome": "Exercícios Espirituais",
            "preco_concordia": 42.90,
            "preco_custo_concordia": None,
            "autor": "Autor 1",
            "selo_editorial": "Cia de Jesus",
        },
        {
            "uuid": "u2",
            "codigo": "9786598531836",
            "isbn": "9786598531836",
            "codigo_norm": "9786598531836",
            "nome": "Pai Nosso",
            "preco_concordia": 49.90,
            "preco_custo_concordia": None,
            "autor": "Autor 2",
            "selo_editorial": "Cia de Jesus",
        },
        {
            "uuid": "u3",
            "codigo": "9786500000001",
            "isbn": "9786500000001",
            "codigo_norm": "9786500000001",
            "nome": "Livro Faltante no PoD",
            "preco_concordia": 59.90,
            "preco_custo_concordia": None,
            "autor": "Autor 3",
            "selo_editorial": "Ágora",
        },
    ]

    pod_items = [
        {
            "idRepositorio": 101,
            "referenciaFornecedor": "9786580303106",
            "isbn": "9786580303106",
            "titulo": "Exercícios Espirituais",
            "status": "Disponível Repositório",
            "precoMinimoOficial": "48.9",
            "detail": {
                "precoVenda": 42.9,
                "precoSugerido": 48.9,
                "custo": None,
                "royalties": None,
                "tabelaValores": [],
                "precificacaoPendente": False,
                "numerodePaginas": 50,
                "numerodepgsPB": 0,
                "numerodePaginasCOR": 50,
            },
        },
        {
            "idRepositorio": 102,
            "referenciaFornecedor": "9786598531836",
            "isbn": "9786598531836",
            "titulo": "Pai Nosso",
            "status": "Disponível Repositório",
            "precoMinimoOficial": "41.9",
            "detail": {
                "precoVenda": 49.9,
                "precoSugerido": 41.9,
                "custo": None,
                "royalties": None,
                "tabelaValores": [],
                "precificacaoPendente": False,
                "numerodePaginas": 104,
                "numerodepgsPB": 104,
                "numerodePaginasCOR": 0,
            },
        },
        {
            "idRepositorio": 999,
            "referenciaFornecedor": "9786599999999",
            "isbn": "9786599999999",
            "titulo": "Inativo no Concordia",
            "status": "Disponível Repositório",
            "precoVenda": 39.9,
            "precoSugerido": 35.0,
            "detail": {},
        },
    ]

    res = reconcile_catalogs(concordia, pod_items, commission_rate=0.30)
    s = res["summary"]
    assert s["concordia_active_count"] == 3
    assert s["pod_total_count"] == 3
    assert s["matched_count"] == 2
    assert s["missing_in_pod_count"] == 1
    assert s["pod_only_count"] == 1
    assert s["below_pod_min_count"] == 1
    assert s["ok_count"] == 1

    assert res["missing_in_pod"][0]["isbn"] == "9786500000001"
    m1 = next(m for m in res["matched"] if m["isbn"] == "9786580303106")
    assert "BELOW_POD_MIN" in m1["flags"]
    assert m1["margem_sobre_piso_pod"] == -6.0
    m2 = next(m for m in res["matched"] if m["isbn"] == "9786598531836")
    assert m2["flags"] == ["OK"]
    assert m2["repasse_estimado_30pct"] == 14.97


def test_validate_manifest_and_build_payload(tmp_path: Path) -> None:
    thumb = tmp_path / "thumb.jpg"
    thumb.write_bytes(b"fake-jpg")
    miolo = tmp_path / "miolo.pdf"
    miolo.write_bytes(b"%PDF-1.4")
    capa = tmp_path / "capa.pdf"
    capa.write_bytes(b"%PDF-1.4")

    manifest = {
        "isbn": "978-65-80303-10-6",
        "titulo": "Livro Teste",
        "autor": "Autor Teste",
        "editora": "Companhia de Jesus",
        "precoVenda": 59.90,
        "formatocm": "14.0x21.0",
        "numerodePaginas": 120,
        "numerodepgsPB": 120,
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
        "peso": 220,
        "arquivos": {
            "miolo_pdf": str(miolo),
            "capa_pdf": str(capa),
            "thumbnail_jpg": str(thumb),
        },
    }

    assert validate_manifest(manifest, require_files=True, is_creation=True) == []
    payload = build_pod_payload(manifest)
    assert payload["isbn"] == "9786580303106"
    assert payload["referenciaFornecedor"] == "9786580303106"
    assert payload["numerodePaginas"] == "120"
    assert payload["precoVenda"] == 59.90

    # Sem thumbnail na criação deve falhar
    bad = {**manifest, "arquivos": {"miolo_pdf": str(miolo), "capa_pdf": str(capa), "thumbnail_jpg": ""}}
    errs = validate_manifest(bad, require_files=True, is_creation=True)
    assert any("thumbnail_jpg" in e for e in errs)

    # Padrão PoD: _miolo.pdf / _capa.pdf / _thumb.jpg
    assert canonical_pod_filename("9786583247094", "miolo", Path("9786583247094_bookblock.pdf")) == "9786583247094_miolo.pdf"
    assert canonical_pod_filename("9786583247094", "capa", Path("9786583247094_cover.pdf")) == "9786583247094_capa.pdf"
    assert canonical_pod_filename("9786583247094", "thumbnail", Path("capa.jpeg")) == "9786583247094_thumb.jpeg"
