"""Testes unitários para 6-publish OKF: okf_ftp_sync, okf_lp_bridge e CLI em main.py."""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from typing import Any

import pytest
import yaml

PUBLISH_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = PUBLISH_DIR.parent
for _path in (str(REPO_ROOT), str(PUBLISH_DIR)):
    if _path not in sys.path:
        sys.path.insert(0, _path)

import main as publish_main  # noqa: E402
from lp_builder.build_lps import PALETTES, validate_lp_yaml  # noqa: E402
from okf_ftp_sync import normalize_selo_ftp_folder, plan_okf_ftp_sync, write_okf_ftp_plan  # noqa: E402
from okf_lp_bridge import (  # noqa: E402
    build_storefront_lp_data_from_okf,
    build_storefront_lp_yaml_from_okf,
)
from shared.okf import write_assets_manifest, write_okf_document  # noqa: E402


def _parse_frontmatter(yaml_text: str) -> dict[str, Any]:
    match = re.match(r"^---\r?\n([\s\S]*?)\r?\n---\s*$", yaml_text.strip())
    assert match is not None, "YAML deve ser envolto por frontmatter '---'"
    parsed = yaml.safe_load(match.group(1))
    assert isinstance(parsed, dict)
    return parsed


def _create_standalone_okf_book(
    repo_root: Path,
    *,
    slug: str = "manual_oracao_okf",
    selo: str = "cia-de-jesus",
    title: str = "Manual de Oração: Guia Prático",
    with_marketing: bool = True,
) -> Path:
    book_dir = repo_root / "inputs" / slug
    book_dir.mkdir(parents=True, exist_ok=True)

    write_okf_document(
        book_dir / "index.md",
        {
            "type": "book",
            "title": title,
            "subtitle": "Orações clássicas para o cotidiano católico",
            "author": "Padre Antônio Silva",
            "selo": selo,
            "isbn": "978-65-80303-99-1",
            "idioma": "pt-BR",
            "genero": "Espiritualidade",
            "formato": "14x21",
            "tags": ["Oração", "Espiritualidade", "Catolicismo"],
            "chapters": ["capitulos/01-introducao.md"],
        },
        "Sinopse base do livro no index.md para fallback quando não houver marketing.md.",
    )
    write_okf_document(
        book_dir / "capitulos" / "01-introducao.md",
        {
            "type": "chapter",
            "uid": "chap_01_introducao_0001",
            "title": "Introdução à Vida de Oração",
        },
        "Texto do primeiro capítulo.",
    )
    write_okf_document(
        book_dir / "entidades" / "santo_inacio.md",
        {
            "type": "character",
            "uid": "ent_inacio_0001",
            "title": "Santo Inácio",
        },
        "Fundador da Companhia de Jesus.",
    )

    if with_marketing:
        write_okf_document(
            book_dir / "editorial" / "marketing.md",
            {
                "type": "marketing",
                "title": "Marketing e Landing Page",
                "categoria": "Espiritualidade, Oração",
                "colecao": "Manuais Católicos",
                "pages": 128,
                "book_folder": "manual-oracao-okf",
                "seller_urls": {
                    "amazon-book": "https://www.amazon.com.br/dp/6580303991",
                    "umlivro-book": "https://loja.umlivro.com.br/manual-de-oracao-12345/p",
                    "ecclesiae-book": "https://livraria.editoracompanhiadejesus.com.br/manual-de-oracao",
                },
                "hero": {
                    "title": title,
                    "subtitle": "Um roteiro sólido para rezar todos os dias com profundidade.",
                    "button-buy": "Garantir Exemplar",
                    "button-preview": "Ver Páginas",
                },
                "highlights": {
                    "title": "O Que Você Vai Encontrar",
                    "subtitle": "Estrutura prática para o dia a dia",
                    "items": [
                        {
                            "title": "Orações da Manhã",
                            "subtitle": "Oferecimento diário",
                            "description": "Comece o dia em comunhão com Deus.",
                        },
                        {
                            "title": "Exame de Consciência",
                            "subtitle": "Noite serena",
                            "description": "Roteiro objetivo para revisar o dia.",
                        },
                    ],
                },
                "target_audience": [
                    {
                        "title": "Famílias Católicas",
                        "subtitle": "Oração no lar",
                        "description": "Ideal para rezar em conjunto todos os dias.",
                    }
                ],
                "faq": [
                    {
                        "question": "O livro tem formato portátil?",
                        "answer": "Sim, formato 14x21 cm confortável para leitura diária.",
                    }
                ],
                "cta": {
                    "title": "Comece hoje sua rotina de oração",
                    "description": "Adquira seu exemplar pelos canais oficiais.",
                    "button-buy": "Comprar Agora",
                },
            },
            "Este guia reúne as preces tradicionais da Igreja em edição clara e acessível.",
        )

    # Assets locais
    (book_dir / "assets" / "mockups_3d").mkdir(parents=True, exist_ok=True)
    (book_dir / "assets" / "miolo_paginas_imagem").mkdir(parents=True, exist_ok=True)
    (book_dir / "assets" / "mockups_3d" / "mockup_3d_livro.avif").write_bytes(b"fake-avif-hero")
    (book_dir / "assets" / "miolo_paginas_imagem" / "pagina_001.png").write_bytes(b"fake-png-p1")
    (book_dir / "assets" / "miolo_paginas_imagem" / "pagina_002.png").write_bytes(b"fake-png-p2")
    write_assets_manifest(book_dir)

    # Arquivos que DEVEM ser excluídos do sync OKF
    (book_dir / ".book_index.db").write_bytes(b"sqlite-db")
    (book_dir / ".book_index.db-wal").write_bytes(b"sqlite-wal")
    (book_dir / "revisions").mkdir(parents=True, exist_ok=True)
    (book_dir / "revisions" / "old_rev.md").write_text("# antiga revisao\n", encoding="utf-8")
    (book_dir / ".obsidian").mkdir(parents=True, exist_ok=True)
    (book_dir / ".obsidian" / "workspace.md").write_text("# hidden\n", encoding="utf-8")

    # PDFs finais em outputs/<slug>
    pdf_dir = repo_root / "outputs" / slug / "pdf"
    capas_dir = repo_root / "outputs" / slug / "capas"
    pdf_dir.mkdir(parents=True, exist_ok=True)
    capas_dir.mkdir(parents=True, exist_ok=True)
    (pdf_dir / "9786580303991_miolo.pdf").write_bytes(b"%PDF-1.4 miolo")
    (capas_dir / "9786580303991_capa.pdf").write_bytes(b"%PDF-1.4 capa")

    return book_dir


def _create_two_volume_saga(repo_root: Path) -> tuple[Path, Path, Path]:
    universe_dir = repo_root / "inputs" / "universos" / "cronicas_eldoria"
    write_okf_document(
        universe_dir / "index.md",
        {
            "type": "universe",
            "uid": "univ_eldoria_0001",
            "title": "Crônicas de Eldoria",
            "selo": "eldoria",
        },
        "Cânone oficial do reino de Eldoria.",
    )
    write_okf_document(
        universe_dir / "cronologia.md",
        {"type": "guide", "title": "Cronologia de Eldoria"},
        "Era 1: Fundação do Reino.",
    )
    write_okf_document(
        universe_dir / "universo" / "personagens" / "elena.md",
        {"type": "character", "uid": "char_elena_0001", "title": "Elena"},
        "Guardiã da torre norte.",
    )
    write_okf_document(
        universe_dir / "universo" / "lugares" / "valen.md",
        {"type": "location", "uid": "loc_valen_0001", "title": "Valen"},
        "Capital antiga de Eldoria.",
    )

    vol1 = universe_dir / "livros" / "vol1_torre"
    write_okf_document(
        vol1 / "index.md",
        {
            "type": "book",
            "title": "A Torre de Valen",
            "selo": "eldoria",
            "universe_uid": "univ_eldoria_0001",
            "volume": 1,
        },
        "Volume 1 da saga.",
    )
    write_okf_document(
        vol1 / "manuscrito.md",
        {"type": "chapter", "uid": "chap_vol1_00000001", "title": "Prólogo"},
        "Era uma vez em Valen.",
    )

    vol2 = universe_dir / "livros" / "vol2_sombras"
    write_okf_document(
        vol2 / "index.md",
        {
            "type": "book",
            "title": "As Sombras de Valen",
            "selo": "eldoria",
            "universe_uid": "univ_eldoria_0001",
            "volume": 2,
        },
        "Volume 2 secreto que não deve vazar no plano do Volume 1.",
    )
    write_okf_document(
        vol2 / "manuscrito.md",
        {"type": "chapter", "uid": "chap_vol2_00000001", "title": "Capítulo 1"},
        "Conteúdo exclusivo do volume 2.",
    )

    return universe_dir, vol1, vol2


def test_normalize_selo_ftp_folder() -> None:
    assert normalize_selo_ftp_folder("cia-de-jesus") == "CIA DE JESUS"
    assert normalize_selo_ftp_folder("Companhia de Jesus") == "CIA DE JESUS"
    assert normalize_selo_ftp_folder("ilios") == "ILIOS"
    assert normalize_selo_ftp_folder("Ílios Editorial") == "ILIOS"
    assert normalize_selo_ftp_folder("coala") == "COALA"
    assert normalize_selo_ftp_folder("Edições Coala") == "COALA"
    assert normalize_selo_ftp_folder("eldoria") == "ELDORIA"
    assert normalize_selo_ftp_folder("Crônicas de Eldoria") == "ELDORIA"
    assert normalize_selo_ftp_folder("Selo Novo: Especial") == "SELO NOVO - ESPECIAL"


def test_plan_okf_ftp_sync_standalone_book_and_incremental_state(tmp_path: Path) -> None:
    book_dir = _create_standalone_okf_book(tmp_path)

    plan = plan_okf_ftp_sync(book_dir, repo_root=tmp_path)
    assert plan["dry_run"] is True
    assert plan["selo"] == "CIA DE JESUS"
    assert plan["folder_title"] == "Manual de Oração - Guia Prático"
    assert plan["remote_root"] == "/CIA DE JESUS/Manual de Oração - Guia Prático"
    assert plan["universe_slug"] is None
    assert plan["total_universe_files"] == 0

    remote_paths = {item["remote_path"]: item for item in plan["files"]}

    # OKF files esperados
    assert "/CIA DE JESUS/Manual de Oração - Guia Prático/okf/index.md" in remote_paths
    assert "/CIA DE JESUS/Manual de Oração - Guia Prático/okf/capitulos/01-introducao.md" in remote_paths
    assert "/CIA DE JESUS/Manual de Oração - Guia Prático/okf/entidades/santo_inacio.md" in remote_paths
    assert "/CIA DE JESUS/Manual de Oração - Guia Prático/okf/editorial/marketing.md" in remote_paths
    assert "/CIA DE JESUS/Manual de Oração - Guia Prático/okf/assets.manifest.yaml" in remote_paths

    # Imagens esperadas
    assert "/CIA DE JESUS/Manual de Oração - Guia Prático/imagens/mockups_3d/mockup_3d_livro.avif" in remote_paths
    assert "/CIA DE JESUS/Manual de Oração - Guia Prático/imagens/miolo_paginas_imagem/pagina_001.png" in remote_paths
    assert "/CIA DE JESUS/Manual de Oração - Guia Prático/imagens/miolo_paginas_imagem/pagina_002.png" in remote_paths

    # PDFs finais esperados
    assert "/CIA DE JESUS/Manual de Oração - Guia Prático/grafica/9786580303991_miolo.pdf" in remote_paths
    assert "/CIA DE JESUS/Manual de Oração - Guia Prático/grafica/9786580303991_capa.pdf" in remote_paths

    # Excluídos: .book_index.db*, revisions/, .obsidian/, assets/ dentro de okf/
    for rp in remote_paths:
        assert ".book_index.db" not in rp
        assert "/revisions/" not in rp
        assert "/.obsidian/" not in rp
        assert "/okf/assets/" not in rp

    assert plan["total_okf_files"] == 5
    assert plan["total_images"] == 3
    assert plan["total_pdfs"] == 2
    assert plan["total_upload"] == 10
    assert plan["total_skip_unchanged"] == 0
    assert all(len(item["sha256"]) == 64 and item["size_bytes"] > 0 for item in plan["files"])

    # Sem PDFs
    plan_no_pdf = plan_okf_ftp_sync(book_dir, repo_root=tmp_path, include_pdfs=False)
    assert plan_no_pdf["total_pdfs"] == 0
    assert all(item["category"] != "pdf" for item in plan_no_pdf["files"])

    # Sync incremental com previous_state_path
    state_path = tmp_path / "reports" / "ftp_state.json"
    write_okf_ftp_plan(plan, state_path)

    plan_unchanged = plan_okf_ftp_sync(book_dir, repo_root=tmp_path, previous_state_path=state_path)
    assert plan_unchanged["total_upload"] == 0
    assert plan_unchanged["total_skip_unchanged"] == 10
    assert plan_unchanged["upload_bytes"] == 0

    # Altera 1 arquivo e adiciona 1 novo
    (book_dir / "capitulos" / "01-introducao.md").write_text(
        "---\ntype: chapter\nuid: chap_01_introducao_0001\ntitle: Introdução Atualizada\n---\n\nNovo texto.\n",
        encoding="utf-8",
    )
    (book_dir / "editorial" / "notas.md").write_text(
        "---\ntype: guide\ntitle: Notas\n---\n\nNota extra.\n",
        encoding="utf-8",
    )

    plan_delta = plan_okf_ftp_sync(book_dir, repo_root=tmp_path, previous_state_path=state_path)
    actions = {item["remote_path"]: item["action"] for item in plan_delta["files"]}
    assert plan_delta["total_upload"] == 2
    assert plan_delta["total_skip_unchanged"] == 9
    assert actions["/CIA DE JESUS/Manual de Oração - Guia Prático/okf/capitulos/01-introducao.md"] == "upload"
    assert actions["/CIA DE JESUS/Manual de Oração - Guia Prático/okf/editorial/notas.md"] == "upload"
    assert actions["/CIA DE JESUS/Manual de Oração - Guia Prático/okf/index.md"] == "skip_unchanged"


def test_plan_okf_ftp_sync_external_assets_manifest_root(tmp_path: Path) -> None:
    book_dir = tmp_path / "inputs" / "livro_sem_binarios"
    book_dir.mkdir(parents=True)
    write_okf_document(
        book_dir / "index.md",
        {"type": "book", "title": "Livro Enxuto", "selo": "ilios"},
        "Texto leve.",
    )
    external_assets = tmp_path / "external_binaries"
    (external_assets / "capas").mkdir(parents=True)
    (external_assets / "capas" / "capa.png").write_bytes(b"png-bytes-external")

    (book_dir / "assets.manifest.yaml").write_text(
        yaml.safe_dump(
            {
                "schema_version": 1,
                "source_assets_root": str(external_assets),
                "assets": [{"path": "assets/capas/capa.png"}],
            },
            sort_keys=False,
        ),
        encoding="utf-8",
    )

    plan = plan_okf_ftp_sync(book_dir, repo_root=tmp_path, include_pdfs=False)
    img_paths = [f["remote_path"] for f in plan["files"] if f["category"] == "image"]
    assert img_paths == ["/ILIOS/Livro Enxuto/imagens/capas/capa.png"]


def test_plan_okf_ftp_sync_saga_includes_universe_without_leaking_siblings(tmp_path: Path) -> None:
    _, vol1, _ = _create_two_volume_saga(tmp_path)

    plan = plan_okf_ftp_sync(vol1, repo_root=tmp_path, include_pdfs=False)
    assert plan["selo"] == "ELDORIA"
    assert plan["universe_slug"] == "cronicas_eldoria"
    assert plan["total_universe_files"] == 4

    remote_paths = [item["remote_path"] for item in plan["files"]]
    assert "/ELDORIA/_UNIVERSOS/cronicas_eldoria/index.md" in remote_paths
    assert "/ELDORIA/_UNIVERSOS/cronicas_eldoria/cronologia.md" in remote_paths
    assert "/ELDORIA/_UNIVERSOS/cronicas_eldoria/universo/personagens/elena.md" in remote_paths
    assert "/ELDORIA/_UNIVERSOS/cronicas_eldoria/universo/lugares/valen.md" in remote_paths
    assert "/ELDORIA/A Torre de Valen/okf/index.md" in remote_paths
    assert "/ELDORIA/A Torre de Valen/okf/manuscrito.md" in remote_paths

    # Garante que o volume 2 (irmão em livros/) NUNCA vaza no plano
    assert all("vol2_sombras" not in rp and "/livros/" not in rp for rp in remote_paths)

    # Com include_universe=False não inclui arquivos de _UNIVERSOS
    plan_no_univ = plan_okf_ftp_sync(vol1, repo_root=tmp_path, include_pdfs=False, include_universe=False)
    assert plan_no_univ["total_universe_files"] == 0
    assert all("_UNIVERSOS" not in item["remote_path"] for item in plan_no_univ["files"])


def test_build_storefront_lp_yaml_matches_real_storefront_contract(tmp_path: Path) -> None:
    book_dir = _create_standalone_okf_book(tmp_path)

    # Carrega um template real do storefront para conferir aderência de chaves
    template_path = PUBLISH_DIR / "lp_builder" / "generated" / "9786580303038.yaml"
    template_data = _parse_frontmatter(template_path.read_text(encoding="utf-8"))

    yaml_str = build_storefront_lp_yaml_from_okf(book_dir)
    validate_lp_yaml(yaml_str)
    parsed = _parse_frontmatter(yaml_str)

    # Todas as chaves obrigatórias do template real estão presentes
    for required_key in template_data.keys():
        assert required_key in parsed, f"Chave do storefront ausente: {required_key}"

    # Também inclui highlights-section exigido pelo contrato OKF->LP
    assert "highlights-section" in parsed
    assert len(parsed["highlights-section"]["list-sample"]) == 2
    assert parsed["highlights-section"]["list-sample"][0]["title"] == "Orações da Manhã"

    # Paleta completa (6 cores) do selo Companhia de Jesus
    colors = parsed["identity-colors"]
    assert colors == PALETTES["Companhia de Jesus"]
    for color_key in (
        "primary-emphasis-color",
        "secondary-emphasis-color",
        "primary-text-color",
        "secondary-text-color",
        "primary-background-color",
        "secondary-background-color",
    ):
        assert color_key in colors

    # Seller URLs válidas preservadas
    assert parsed["seller-urls"]["amazon-book"] == "https://www.amazon.com.br/dp/6580303991"
    assert parsed["seller-urls"]["umlivro-book"] == "https://loja.umlivro.com.br/manual-de-oracao-12345/p"
    assert parsed["seller-urls"]["ecclesiae-book"] == "https://livraria.editoracompanhiadejesus.com.br/manual-de-oracao"

    # Interior descoberto de assets/
    interior_imgs = [item["image"] for item in parsed["interior-section"]["list-interior"]]
    assert "miolo_paginas_imagem/pagina_001.png" in interior_imgs
    assert "miolo_paginas_imagem/pagina_002.png" in interior_imgs

    # Schema.org completo
    schema_org = parsed["schema-org"]
    assert schema_org["@context"] == "https://schema.org"
    assert schema_org["@type"] == "Book"
    assert schema_org["name"] == "Manual de Oração: Guia Prático"
    assert schema_org["author"] == {"@type": "Person", "name": "Padre Antônio Silva"}
    assert schema_org["publisher"] == {"@type": "Organization", "name": "Companhia de Jesus"}
    assert schema_org["isbn"] == "9786580303991"
    assert schema_org["inLanguage"] == "pt-BR"
    assert schema_org["bookFormat"] == "https://schema.org/Paperback"
    assert schema_org["numberOfPages"] == 128

    assert parsed["book-folder"] == "manual-oracao-okf"
    assert parsed["asset-base-url"].endswith("/books/manual-oracao-okf")


def test_lp_bridge_rejects_fallback_seller_urls_and_selects_selo_palettes(tmp_path: Path) -> None:
    cases = [
        ("cia-de-jesus", "Companhia de Jesus"),
        ("ilios", "Ílios Editorial"),
        ("coala", "Edições Coala"),
        ("eldoria", "Crônicas de Eldoria"),
    ]
    for selo_slug, expected_selo_name in cases:
        book_dir = _create_standalone_okf_book(
            tmp_path,
            slug=f"livro_{selo_slug.replace('-', '_')}",
            selo=selo_slug,
            title=f"Livro {expected_selo_name}",
            with_marketing=False,
        )
        data = build_storefront_lp_data_from_okf(
            book_dir,
            asset_base_url="https://cdn.exemplo.com/books/custom/",
            seller_urls={
                "amazon": "https://www.amazon.com.br/s?k=livro+busca",
                "umlivro": "https://loja.umlivro.com.br/pagina-sem-produto",
                "ecclesiae": "https://livraria.editoracompanhiadejesus.com.br/pesquisa?q=teste",
            },
        )
        assert data["selo-editorial"] == expected_selo_name
        assert data["identity-colors"] == PALETTES[expected_selo_name]
        assert data["asset-base-url"] == "https://cdn.exemplo.com/books/custom"
        # Todas as URLs de busca/inválidas devem ser rejeitadas
        assert data["seller-urls"]["amazon-book"] == ""
        assert data["seller-urls"]["umlivro-book"] == ""
        assert data["seller-urls"]["ecclesiae-book"] == ""
        # Sem marketing.md, sinopse cai no fallback do corpo do index.md
        assert "Sinopse base do livro no index.md" in data["presentation-section"]["description"]
        assert len(data["faq-section"]["faq"]) >= 2


def test_cli_plan_okf_ftp_and_build_lp_from_okf(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    book_dir = _create_standalone_okf_book(tmp_path)

    # 1. plan-okf-ftp para stdout (JSON)
    rc = publish_main.main(["plan-okf-ftp", "--book-dir", str(book_dir), "--no-pdfs"])
    assert rc == 0
    stdout_json = json.loads(capsys.readouterr().out)
    assert stdout_json["dry_run"] is True
    assert stdout_json["selo"] == "CIA DE JESUS"
    assert stdout_json["total_okf_files"] == 5
    assert stdout_json["total_images"] == 3

    # 2. plan-okf-ftp com --output e --selo e depois --state
    plan_out = tmp_path / "ftp_plan.json"
    rc = publish_main.main(
        [
            "plan-okf-ftp",
            "--book-dir",
            str(book_dir),
            "--selo",
            "ilios",
            "--no-pdfs",
            "--output",
            str(plan_out),
        ]
    )
    assert rc == 0
    assert plan_out.is_file()
    saved = json.loads(plan_out.read_text(encoding="utf-8"))
    assert saved["selo"] == "ILIOS"
    assert saved["total_upload"] == 8
    capsys.readouterr()

    rc = publish_main.main(
        [
            "plan-okf-ftp",
            "--book-dir",
            str(book_dir),
            "--selo",
            "ilios",
            "--no-pdfs",
            "--state",
            str(plan_out),
        ]
    )
    assert rc == 0
    incremental = json.loads(capsys.readouterr().out)
    assert incremental["total_upload"] == 0
    assert incremental["total_skip_unchanged"] == 8

    # 3. build-lp-from-okf com --output e --asset-base-url
    lp_out = tmp_path / "lp_preview.yaml"
    rc = publish_main.main(
        [
            "build-lp-from-okf",
            "--book-dir",
            str(book_dir),
            "--output",
            str(lp_out),
            "--asset-base-url",
            "https://cdn.concordia.test/books/manual",
        ]
    )
    assert rc == 0
    assert lp_out.is_file()
    lp_text = lp_out.read_text(encoding="utf-8")
    validate_lp_yaml(lp_text)
    parsed_lp = _parse_frontmatter(lp_text)
    assert parsed_lp["asset-base-url"] == "https://cdn.concordia.test/books/manual"
    capsys.readouterr()

    # 4. build-lp-from-okf para stdout
    rc = publish_main.main(["build-lp-from-okf", "--book-dir", str(book_dir)])
    assert rc == 0
    stdout_lp = capsys.readouterr().out
    validate_lp_yaml(stdout_lp)
