"""Testes unitários para o workflow CBL ISBN e geração local de código de barras."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest
import yaml

PUBLISH_DIR = Path(__file__).resolve().parents[1]
if str(PUBLISH_DIR) not in sys.path:
    sys.path.insert(0, str(PUBLISH_DIR))

import cbl_isbn  # noqa: E402
from cbl_isbn import (  # noqa: E402
    _format_cm,
    _format_cm_dot,
    apply_isbn_and_generate_barcode,
    build_cbl_manifest_from_book,
    extract_synopsis_from_book,
    init_cbl_manifest,
    is_placeholder_isbn,
    list_workspace_books,
    load_cbl_credentials,
    normalize_selo_label,
    register_book_on_cbl,
    validate_cbl_manifest,
)
from main import build_parser  # noqa: E402
from pem_quote import (  # noqa: E402
    build_pem_quote_spec,
    build_pod_pricing_tiers,
    choose_pem_technology,
    load_pem_credentials,
    map_pem_binding,
    map_pem_cover,
    map_pem_paper,
    parse_tiragens,
    quote_book_on_pem,
)


def _create_sample_book(tmp_path: Path, *, isbn: str = "978-0-00000-000-0") -> tuple[Path, Path]:
    book_dir = tmp_path / "inputs" / "meu_livro_teste"
    book_dir.mkdir(parents=True, exist_ok=True)
    cfg = {
        "titulo": "O Poder das Emoções",
        "subtitulo": "Guia Prático",
        "autor": "Murilo Frizanco",
        "editora": "Ílios Editorial",
        "ano": 2026,
        "idioma": "pt-BR",
        "genero": "Desenvolvimento Pessoal",
        "isbn": isbn,
        "cdd": "158.1",
        "selo": "ilios",
        "formato": "pocket",
        "cover": {"selo": "ilios", "binding": "brochura"},
    }
    (book_dir / "book_config.yaml").write_text(
        yaml.safe_dump(cfg, allow_unicode=True, sort_keys=False),
        encoding="utf-8",
    )
    return tmp_path, book_dir


def test_is_placeholder_isbn() -> None:
    assert is_placeholder_isbn(None) is True
    assert is_placeholder_isbn("") is True
    assert is_placeholder_isbn("978-0-00000-000-0") is True
    assert is_placeholder_isbn("0000000000000") is True
    assert is_placeholder_isbn("978-65-80303-10-6") is False


def test_build_and_init_cbl_manifest(tmp_path: Path) -> None:
    repo_root, book_dir = _create_sample_book(tmp_path)
    manifest = build_cbl_manifest_from_book(book_dir, repo_root=repo_root, pages=144)

    assert manifest["slug"] == "meu_livro_teste"
    assert manifest["titular"] == "Ílios"
    assert manifest["publico_alvo"] == "Adulto"
    assert manifest["cidade"] == "São Paulo"
    assert manifest["uf"] == "SP"
    assert manifest["palavras_chave"] == ["Desenvolvimento Pessoal"]
    assert manifest["idioma"] == "Português"
    assert manifest["participantes"] == [
        {"nome": "Murilo Frizanco", "papel": "Autor", "pais": "Brasil"},
        {"nome": "Gabriel Pereira", "papel": "Diagramador", "pais": "Brasil"},
        {"nome": "Gabriel Pereira", "papel": "Capista", "pais": "Brasil"},
        {"nome": "Felipe Torres", "papel": "Revisor", "pais": "Brasil"},
    ]
    assert _format_cm(125.0) == "12,5"
    assert _format_cm(180.0) == "18"
    assert _format_cm_dot(125.0) == "12.5"
    assert _format_cm_dot(180.0) == "18"
    assert manifest["dimensoes_mm"] == {"largura": 125.0, "altura": 180.0}
    assert manifest["paginas"] == 144
    assert manifest["servicos"] == {
        "isbn": True,
        "codigo_de_barras": False,
        "ficha_catalografica": False,
    }
    assert manifest["isbn_atribuido"] == ""
    assert validate_cbl_manifest(manifest) == []

    out_yaml = tmp_path / "cbl_manifest.yaml"
    written = init_cbl_manifest(book_dir, output_path=out_yaml, repo_root=repo_root, pages=144)
    assert written == out_yaml
    loaded = yaml.safe_load(out_yaml.read_text(encoding="utf-8"))
    assert loaded["titulo"] == "O Poder das Emoções"
    assert loaded["servicos"]["codigo_de_barras"] is False


def test_validate_cbl_manifest_rules(tmp_path: Path) -> None:
    repo_root, book_dir = _create_sample_book(tmp_path)
    base = build_cbl_manifest_from_book(book_dir, repo_root=repo_root, pages=144)

    # Impresso sem paginas exige informação
    no_pages = build_cbl_manifest_from_book(book_dir, repo_root=repo_root)
    assert any("paginas" in e for e in validate_cbl_manifest(no_pages))

    # Bloqueia contratação de código de barras na CBL
    bad_barcode = yaml.safe_load(yaml.safe_dump(base))
    bad_barcode["servicos"]["codigo_de_barras"] = True
    errs = validate_cbl_manifest(bad_barcode)
    assert any("codigo_de_barras" in e for e in errs)

    # Bloqueia contratação de ficha catalográfica
    bad_ficha = yaml.safe_load(yaml.safe_dump(base))
    bad_ficha["servicos"]["ficha_catalografica"] = True
    assert any("ficha_catalografica" in e for e in validate_cbl_manifest(bad_ficha))

    # Coleção exige nome da coleção
    bad_col = yaml.safe_load(yaml.safe_dump(base))
    bad_col["tipo_obra"] = "Coleção"
    assert any("colecao_serie_nome" in e for e in validate_cbl_manifest(bad_col))

    # Título/autor inválidos
    bad_meta = yaml.safe_load(yaml.safe_dump(base))
    bad_meta["titulo"] = "Sem Título"
    bad_meta["participantes"] = [{"nome": "Autor Desconhecido", "papel": "Autor"}]
    meta_errs = validate_cbl_manifest(bad_meta)
    assert len(meta_errs) >= 2

    # Evita duplicidade quando ISBN real já está atribuído
    dup = yaml.safe_load(yaml.safe_dump(base))
    dup["isbn_atribuido"] = "9786580303106"
    assert any("isbn_atribuido" in e for e in validate_cbl_manifest(dup))


def test_register_book_on_cbl_dry_run(tmp_path: Path) -> None:
    repo_root, book_dir = _create_sample_book(tmp_path)
    manifest_path = tmp_path / "manifest.yaml"
    init_cbl_manifest(book_dir, output_path=manifest_path, repo_root=repo_root, pages=144)

    res = register_book_on_cbl(manifest_path, execute=False)
    assert res["mode"] == "dry-run"
    assert res["valid"] is True
    assert res["plan"]["stop_before_payment"] is True
    assert res["plan"]["servicos"] == {
        "isbn": True,
        "codigo_de_barras": False,
        "ficha_catalografica": False,
    }


def test_apply_isbn_and_generate_barcode(tmp_path: Path) -> None:
    repo_root, book_dir = _create_sample_book(tmp_path)
    manifest_path = tmp_path / "manifest.yaml"
    init_cbl_manifest(book_dir, output_path=manifest_path, repo_root=repo_root, pages=144)

    # Rejeita placeholder e dígito verificador inválido
    with pytest.raises(ValueError):
        apply_isbn_and_generate_barcode(book_dir, "978-0-00000-000-0", repo_root=repo_root)
    with pytest.raises(ValueError):
        apply_isbn_and_generate_barcode(book_dir, "9786580303100", repo_root=repo_root)

    res = apply_isbn_and_generate_barcode(
        book_dir,
        "978-65-80303-10-6",
        repo_root=repo_root,
        manifest_path=manifest_path,
        concordia_product_uuid="019-uuid-teste",
    )
    assert res["status"] == "isbn_applied"
    assert res["isbn"] == "9786580303106"
    assert res["manifest_updated"] is True
    assert res["concordia_sync_payload"]["product_uuid"] == "019-uuid-teste"
    assert res["concordia_sync_payload"]["attribute_code"] == "isbn"
    assert res["concordia_sync_payload"]["value"] == "9786580303106"

    updated_cfg = yaml.safe_load((book_dir / "book_config.yaml").read_text(encoding="utf-8"))
    assert updated_cfg["isbn"] == "9786580303106"
    assert updated_cfg["titulo"] == "O Poder das Emoções"

    svg_path = Path(res["barcode_svg"])
    assert svg_path.is_file()
    svg_text = svg_path.read_text(encoding="utf-8")
    assert "<svg" in svg_text
    assert "9786580303106" in svg_text or "<rect" in svg_text

    updated_manifest = yaml.safe_load(manifest_path.read_text(encoding="utf-8"))
    assert updated_manifest["status"] == "isbn_issued"
    assert updated_manifest["isbn_atribuido"] == "9786580303106"
    assert updated_manifest["barcode_svg"] == str(svg_path)


def test_cli_parser_cbl_subcommands() -> None:
    parser = build_parser()

    args_login = parser.parse_args(["login-cbl"])
    assert args_login.action == "login-cbl"

    args_audit = parser.parse_args(["audit-cbl"])
    assert args_audit.action == "audit-cbl"

    args_init = parser.parse_args(["init-cbl-manifest", "--book-dir", "meu_livro", "--media-type", "Impresso"])
    assert args_init.action == "init-cbl-manifest"
    assert args_init.book_dir == "meu_livro"

    args_reg = parser.parse_args(["register-cbl", "--manifest", "m.yaml"])
    assert args_reg.action == "register-cbl"
    assert args_reg.execute is False

    args_apply = parser.parse_args(["apply-isbn", "--book-dir", "meu_livro", "--isbn", "9786580303106"])
    assert args_apply.action == "apply-isbn"
    assert args_apply.isbn == "9786580303106"


def test_load_cbl_credentials(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("CBL_EMAIL", raising=False)
    monkeypatch.delenv("CBL_PASSWORD", raising=False)

    missing_env = tmp_path / "missing.env"
    assert load_cbl_credentials(missing_env) is None

    env_file = tmp_path / ".env.local"
    env_file.write_text('CBL_EMAIL="editora@exemplo.com"\nCBL_PASSWORD=segredo123\n', encoding="utf-8")
    assert load_cbl_credentials(env_file) == ("editora@exemplo.com", "segredo123")


def test_extract_synopsis_from_book_and_list_books(tmp_path: Path) -> None:
    repo_root, book_dir = _create_sample_book(tmp_path)

    txt, src = extract_synopsis_from_book(book_dir, "Sinopse manual.")
    assert txt == "Sinopse manual."
    assert src == "config"

    (book_dir / "capa.html").write_text(
        '<div class="back-copy"><p>Primeiro parágrafo da <strong>contracapa</strong>.</p><p>Segundo parágrafo.</p></div>',
        encoding="utf-8",
    )
    txt_html, src_html = extract_synopsis_from_book(book_dir, "")
    assert "Primeiro parágrafo da contracapa." in txt_html
    assert "Segundo parágrafo." in txt_html
    assert src_html == "contracapa_html"

    (book_dir / "capa.html").unlink()
    (book_dir / "texto_original.md").write_text(
        "# Capítulo 1\n\nEste livro apresenta um método prático e profundo para transformar emoções em ações maduras.\n",
        encoding="utf-8",
    )
    txt_md, src_md = extract_synopsis_from_book(book_dir, "")
    assert "método prático e profundo" in txt_md
    assert src_md == "manuscrito"

    import json as _json

    reports_dir = repo_root / "6-publish" / "reports"
    reports_dir.mkdir(parents=True, exist_ok=True)
    (reports_dir / "pod_audit_report.json").write_text(
        _json.dumps(
            {
                "matched": [
                    {
                        "uuid": "u-cat-1",
                        "nome": "Livro do Catálogo",
                        "isbn": "9786583247018",
                        "selo_editorial": "",
                        "formato": "14.0x21.0",
                        "paginas_pb": 96,
                        "paginas_cor": 0,
                        "papel_miolo": "Pólen",
                        "preco_minimo_oficial_pod": 34.9,
                    }
                ],
                "missing_in_pod": [],
            }
        ),
        encoding="utf-8",
    )

    books = list_workspace_books(repo_root)
    assert len(books) == 2
    assert normalize_selo_label("cia-de-jesus") == "Cia de Jesus"
    assert normalize_selo_label("ilios") == "Ílios"

    ws_book = next(b for b in books if b["source"] == "workspace")
    cat_book = next(b for b in books if b["source"] == "catalog")
    assert ws_book["slug"] == "meu_livro_teste"
    assert ws_book["selo"] == "Ílios"
    assert ws_book["dimensoes_cm"] == "12,5 x 18"
    assert ws_book["has_isbn"] is False

    assert cat_book["slug"] == "catalog:9786583247018"
    assert cat_book["selo"] == "Coala"
    assert cat_book["paginas"] == 96
    assert cat_book["dimensoes_cm"] == "14 x 21"

    cat_spec = build_pem_quote_spec(cat_book["slug"], repo_root=repo_root, tiragem=15)
    assert cat_spec["titulo"] == "Livro do Catálogo"
    assert cat_spec["paginas"] == 96
    assert cat_spec["largura_cm"] == "14"


def test_pem_quote_spec_and_dry_run(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo_root, book_dir = _create_sample_book(tmp_path)
    monkeypatch.delenv("PEM_USER", raising=False)
    monkeypatch.delenv("PEM_PASSWORD", raising=False)

    assert load_pem_credentials(tmp_path / "missing.env") is None
    env_file = tmp_path / ".env.local"
    env_file.write_text("PEM_USER=gabriel\nPEM_PASSWORD=pass\n", encoding="utf-8")
    assert load_pem_credentials(env_file) == ("gabriel", "pass")

    spec = build_pem_quote_spec(book_dir, repo_root=repo_root, tiragem=1000)
    assert spec["tiragem"] == 1000
    assert spec["largura_cm"] == "12,5"
    assert spec["altura_cm"] == "18"
    assert spec["acabamento"] == "Brochura"

    dry = quote_book_on_pem(book_dir, env_path=env_file, execute=False, repo_root=repo_root)
    assert dry["mode"] == "dry-run"
    assert dry["credentials_configured"] is True
    assert dry["spec"]["slug"] == "meu_livro_teste"

    assert map_pem_paper("Pólen Soft 80g") == ("polen_soft", "80")
    assert map_pem_paper("Offset 75g") == ("off_set", "75")
    assert map_pem_cover("Cartão Supremo 250g") == ("cartao_triplex", "250")
    assert map_pem_binding("Brochura") == "2"
    assert map_pem_binding("Grampo") == "4"
    assert parse_tiragens("15, 1, 30, 5, 15") == [1, 5, 15, 30]
    assert parse_tiragens(500) == [500]

    tiers = build_pod_pricing_tiers(26.9, tax_rate_pct=2.64)
    assert [(t["label"], t["preco_capa"], t["repasse_editora"], t["imposto_valor"], t["liquido_editora"]) for t in tiers] == [
        ("Mínimo PoD", 26.9, 8.07, 0.21, 7.86),
        ("Entrada", 29.9, 8.97, 0.24, 8.73),
        ("Equilibrado", 34.9, 10.47, 0.28, 10.19),
        ("Margem alta", 39.9, 11.97, 0.32, 11.65),
        ("Premium", 44.9, 13.47, 0.36, 13.11),
    ]

    tiers_royalties = build_pod_pricing_tiers(26.9, tax_rate_pct=3.99)
    assert tiers_royalties[0]["imposto_valor"] == 0.32
    assert tiers_royalties[0]["liquido_editora"] == 7.75

    tiers_nfse = build_pod_pricing_tiers(26.9, tax_rate_pct=6.0)
    assert tiers_nfse[0]["imposto_valor"] == 0.48
    assert tiers_nfse[0]["liquido_editora"] == 7.59

    tiers_zero = build_pod_pricing_tiers(26.9, tax_rate_pct=0.0)
    assert tiers_zero[0]["imposto_valor"] == 0.0
    assert tiers_zero[0]["liquido_editora"] == 8.07

    tech_4x4, avail_list = choose_pem_technology(
        {"inkjetNormal": True, "inkjetPremium": True, "plana": False},
        "4x4",
        "auto",
    )
    assert tech_4x4 == "Inkjet Premium"
    assert avail_list == ["Inkjet Normal", "Inkjet Premium"]

    tech_fallback, _ = choose_pem_technology(
        {"inkjetNormal": True, "inkjetPremium": True, "plana": False},
        "4x4",
        "Plana",
    )
    assert tech_fallback == "Inkjet Premium"


def test_submission_plan_includes_report_fields_and_stable_hash():
    manifest = {
        "titular": "Ílios",
        "titulo": "O Poder das Emoções",
        "subtitulo": "Um Guia Prático",
        "tipo_obra": "Individual",
        "formato_suporte": "Impresso",
        "veiculacao": "Físico",
        "edicao": 1,
        "ano_publicacao": 2026,
        "idioma": "Português",
        "dimensoes_mm": {"largura": 125.0, "altura": 180.0},
        "paginas": 40,
        "cidade": "Santo André",
        "uf": "SP",
        "publico_alvo": "Adulto",
        "assunto": "Psicologia",
        "cdd": "152.4",
        "palavras_chave": ["Emoções", "Autoconhecimento"],
        "participantes": [{"nome": "Gabriel Pereira", "papel": "Diagramador"}],
        "sinopse": "Sinopse de teste.",
        "sinopse_origem": "contracapa_html",
        "servicos": {"isbn": True, "codigo_de_barras": False, "ficha_catalografica": False},
    }
    plan1 = cbl_isbn.build_cbl_submission_plan(manifest)
    plan2 = cbl_isbn.build_cbl_submission_plan(manifest)
    assert plan1["dimensoes_cm"] == "12,5 x 18 cm"
    assert plan1["paginas"] == 40
    assert plan1["sinopse"] == "Sinopse de teste."
    assert plan1["sinopse_fonte"] == "contracapa_html"
    assert plan1["cidade"] == "Santo André"
    assert plan1["uf"] == "SP"
    assert plan1["publico_alvo"] == "Adulto"
    assert "Gabriel Pereira (Diagramador)" in cbl_isbn.build_cbl_report_markdown(plan1)
    assert len(plan1["manifest_hash"]) == 12
    assert plan1["manifest_hash"] == plan2["manifest_hash"]

    changed = dict(manifest, titulo="Outro Título")
    plan3 = cbl_isbn.build_cbl_submission_plan(changed)
    assert plan3["manifest_hash"] != plan1["manifest_hash"]


def _write_valid_manifest(tmp_path: Path, **overrides) -> Path:
    import yaml

    data = {
        "slug": "livro_teste",
        "titular": "Ílios",
        "titulo": "Livro Teste",
        "tipo_obra": "Individual",
        "formato_suporte": "Impresso",
        "edicao": 1,
        "ano_publicacao": 2026,
        "idioma": "Português",
        "largura_mm": 140.0,
        "altura_mm": 210.0,
        "paginas": 120,
        "participantes": [{"nome": "Autor Teste", "papel": "Autor"}],
        "servicos": {"isbn": True, "codigo_de_barras": False, "ficha_catalografica": False},
    }
    data.update(overrides)
    p = tmp_path / "manifest.yaml"
    p.write_text(yaml.safe_dump(data, allow_unicode=True), encoding="utf-8")
    return p


def test_submit_for_pix_rejects_missing_or_wrong_hash(tmp_path: Path):
    m_path = _write_valid_manifest(tmp_path)
    with pytest.raises(ValueError, match="Hash de aprovação inválido"):
        cbl_isbn.register_book_on_cbl(
            m_path, execute=True, submit_for_pix=True, confirm_hash=None
        )
    with pytest.raises(ValueError, match="Hash de aprovação inválido"):
        cbl_isbn.register_book_on_cbl(
            m_path, execute=True, submit_for_pix=True, confirm_hash="deadbeef0000"
        )


def test_submit_for_pix_rejects_paid_addons(tmp_path: Path):
    m_path = _write_valid_manifest(
        tmp_path,
        servicos={"isbn": True, "codigo_de_barras": True, "ficha_catalografica": False},
    )
    with pytest.raises(ValueError, match="código de barras"):
        cbl_isbn.register_book_on_cbl(
            m_path, execute=True, submit_for_pix=True, confirm_hash="000000000000"
        )


def test_extract_pix_payload_from_text():
    sample_pix = (
        "00020126580014br.gov.bcb.pix0136123e4567-e89b-12d3-a456-426614174000"
        "520400005303986540562.005802BR5913CBL SERVICOS6009SAO PAULO62070503***6304ABCD"
    )
    noisy = f"Pedido #12345\nValor: R$ 62,00\nCopia e cola:\n{sample_pix}\nObrigado!"
    assert cbl_isbn._extract_pix_payload_from_text(noisy) == sample_pix
    assert cbl_isbn._extract_pix_payload_from_text("Nenhum código PIX aqui.") is None
    assert cbl_isbn._ORDER_NUM_RE.search("Pedido #1177404").group(1) == "1177404"
    assert cbl_isbn._extract_brl_amount_from_text("Total R$ 28,60") == "R$ 28,60"


def test_extract_isbn13_from_text():
    assert cbl_isbn._extract_isbn13_from_text("ISBN: 978-65-985318-5-0") == "9786598531850"
    assert cbl_isbn._extract_isbn13_from_text("9786599864636") == "9786599864636"
    assert cbl_isbn._extract_isbn13_from_text("978-0-00000-000-0") is None
    assert cbl_isbn._extract_isbn13_from_text("sem isbn") is None


def test_check_isbn_parser_accepts_flags():
    ns = build_parser().parse_args(["check-isbn", "--book-dir", "livro_x", "--auto-apply"])
    assert ns.action == "check-isbn"
    assert ns.book_dir == "livro_x"
    assert ns.auto_apply is True

