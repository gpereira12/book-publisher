"""Testes unitários do contrato OKF-Editorial v1 (shared/okf.py, okf.schema.json, book_config)."""

from __future__ import annotations

import hashlib
import tempfile
import unittest
from pathlib import Path

import jsonschema
import yaml

from shared.book_config import load_book_config
from shared.knowledge_contract import validate_knowledge_payload
from shared.markdown_scene_parser import parse_markdown
from shared.okf import (
    OKF_SCHEMA_ID,
    assemble_manuscript,
    build_assets_manifest,
    is_okf_book,
    is_okf_universe,
    load_okf_knowledge_payload,
    load_okf_schema,
    materialize_layout_manuscript,
    parse_okf_document,
    resolve_universe_dir,
    validate_okf_bundle,
    write_assets_manifest,
    write_okf_document,
)


class TestOkfSchemaAndDocuments(unittest.TestCase):
    def test_schema_is_valid_draft_2020_12(self) -> None:
        schema = load_okf_schema()
        self.assertEqual(schema["$id"], OKF_SCHEMA_ID)
        jsonschema.Draft202012Validator.check_schema(schema)
        validator = jsonschema.Draft202012Validator(schema)

        valid_book = {
            "type": "book",
            "title": "Crônicas da Alvorada",
            "description": "Um livro de aventuras.",
            "tags": ["fantasia", "juvenil"],
            "uid": "book-alvorada-01",
            "universe_uid": "univ-alvorada",
            "selo": "ilios",
            "volume": 1,
            "chapters": ["capitulos/01-inicio.md"],
            "custom_extension": {"permitido": True},
        }
        validator.validate(valid_book)

        with self.assertRaises(jsonschema.ValidationError):
            validator.validate({"type": "invalid_type", "title": "Sem tipo válido"})

        with self.assertRaises(jsonschema.ValidationError):
            validator.validate({"type": "book"})

    def test_parse_and_write_roundtrip(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            doc_path = Path(tmp) / "editorial" / "guia.md"
            frontmatter = {
                "type": "guide",
                "title": "Guia de Estilo",
                "tags": ["revisao", "estilo"],
            }
            body = "# Guia de Estilo\n\nUse travessão longo em diálogos.\n\n---\n\nFim da seção."
            write_okf_document(doc_path, frontmatter, body)

            parsed = parse_okf_document(doc_path)
            self.assertEqual(parsed.path, doc_path)
            self.assertEqual(parsed.frontmatter, frontmatter)
            self.assertEqual(parsed.body.strip(), body.strip())
            self.assertIn("---", parsed.raw_text)


class TestShortAndMultiChapterOkfBooks(unittest.TestCase):
    def test_short_okf_book_assembly_and_materialization(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            book_dir = root / "livro_curto"
            build_dir = root / "outputs" / "livro_curto" / "_build"
            write_okf_document(
                book_dir / "index.md",
                {
                    "type": "book",
                    "title": "Fábulas da Serra",
                    "author": "Ana Costa",
                    "selo": "ilios",
                    "description": "Coletânea ilustrada.",
                },
                "# Fábulas da Serra\n\nVeja o [manuscrito](manuscrito.md).\n",
            )
            original_text = "# Capítulo 1\n\nEra uma vez na serra.\n"
            revised_text = "# Capítulo 1\n\nEra uma vez na serra alta.\n"
            (book_dir / "manuscrito.md").write_text(original_text, encoding="utf-8")
            (book_dir / "manuscrito_revisado.md").write_text(revised_text, encoding="utf-8")

            self.assertTrue(is_okf_book(book_dir))
            self.assertFalse(is_okf_universe(book_dir))
            self.assertEqual(validate_okf_bundle(book_dir), [])

            assembled_rev = assemble_manuscript(book_dir, prefer_revised=True)
            self.assertEqual(assembled_rev.relative_path, "manuscrito_revisado.md")
            self.assertEqual(assembled_rev.text, revised_text)
            self.assertEqual(
                assembled_rev.source_sha256,
                hashlib.sha256(revised_text.encode("utf-8")).hexdigest(),
            )
            self.assertEqual(assembled_rev.chapter_files, ((book_dir / "manuscrito_revisado.md").resolve(),))

            assembled_orig = assemble_manuscript(book_dir, prefer_revised=False)
            self.assertEqual(assembled_orig.relative_path, "manuscrito.md")
            self.assertEqual(assembled_orig.text, original_text)

            materialized = materialize_layout_manuscript(book_dir, build_dir, prefer_revised=True)
            self.assertEqual(materialized, (book_dir / "manuscrito_revisado.md").resolve())
            self.assertFalse((build_dir / "assembled_manuscript.md").exists())

    def test_multi_chapter_okf_book_deterministic_order_anchors_and_hash(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            book_dir = root / "romance_longo"
            build_dir = root / "outputs" / "romance_longo" / "_build"

            write_okf_document(
                book_dir / "index.md",
                {
                    "type": "book",
                    "title": "A Torre de Bronze",
                    "chapters": [
                        "capitulos/02-travessia.md",
                        "capitulos/01-partida.md",
                    ],
                },
                "Índice da obra.\n",
            )
            write_okf_document(
                book_dir / "capitulos" / "01-partida.md",
                {"type": "chapter", "title": "A Partida", "uid": "chap-torre-000001"},
                "<!-- scene:scene-torre-000001 -->\nEles partiram ao amanhecer.\n",
            )
            write_okf_document(
                book_dir / "capitulos" / "02-travessia.md",
                {"type": "chapter", "title": "A Travessia", "uid": "chap-torre-000002"},
                "# A Travessia\n\n<!-- scene:scene-torre-000002 -->\nO rio estava agitado.\n",
            )

            self.assertEqual(validate_okf_bundle(book_dir), [])
            assembled_1 = assemble_manuscript(book_dir)
            self.assertEqual(assembled_1.relative_path, "index.md#chapters")
            self.assertEqual(
                [p.name for p in assembled_1.chapter_files],
                ["02-travessia.md", "01-partida.md"],
            )
            # Verifica ordem declarada no index.md (02 antes de 01)
            idx_travessia = assembled_1.text.index('<!-- chapter:chap-torre-000002 title="A Travessia" -->')
            idx_partida = assembled_1.text.index('<!-- chapter:chap-torre-000001 title="A Partida" -->')
            self.assertLess(idx_travessia, idx_partida)
            # cap-01 não tinha heading -> deve injetar "# A Partida"
            self.assertIn("# A Partida\n\n<!-- scene:scene-torre-000001 -->", assembled_1.text)
            # cap-02 já tinha "# A Travessia" -> não duplica heading
            self.assertEqual(assembled_1.text.count("# A Travessia"), 1)

            # Materialização grava apenas em build_dir, nunca em book_dir
            out_path = materialize_layout_manuscript(book_dir, build_dir)
            self.assertEqual(out_path, (build_dir / "assembled_manuscript.md").resolve())
            self.assertTrue(out_path.is_file())
            self.assertFalse((book_dir / "assembled_manuscript.md").exists())

            # Compatível com markdown_scene_parser
            parsed = parse_markdown(out_path)
            self.assertEqual(
                [c.declared_uid for c in parsed.chapters],
                ["chap-torre-000002", "chap-torre-000001"],
            )
            self.assertEqual(
                [c.scenes[0].declared_uid for c in parsed.chapters],
                ["scene-torre-000002", "scene-torre-000001"],
            )

            # Alterar ordem muda composite SHA-256
            write_okf_document(
                book_dir / "index.md",
                {
                    "type": "book",
                    "title": "A Torre de Bronze",
                    "chapters": [
                        "capitulos/01-partida.md",
                        "capitulos/02-travessia.md",
                    ],
                },
                "Índice reordenado.\n",
            )
            assembled_2 = assemble_manuscript(book_dir)
            self.assertNotEqual(assembled_1.source_sha256, assembled_2.source_sha256)

            # Proteção contra gravar dentro de book_dir
            with self.assertRaises(ValueError):
                materialize_layout_manuscript(book_dir, book_dir / "_tmp")


class TestSagaUniverseAndKnowledgePayload(unittest.TestCase):
    def _create_two_volume_saga(self, root: Path) -> tuple[Path, Path, Path]:
        saga_dir = root / "universos" / "cronicas_valen"
        write_okf_document(
            saga_dir / "index.md",
            {
                "type": "universe",
                "title": "Crônicas de Valen",
                "uid": "univ-valen-000001",
                "predicates": [
                    {
                        "code": "eye_color",
                        "label": "Cor dos Olhos",
                        "value_kind": "text",
                        "cardinality": "single",
                        "temporal_mode": "timeless",
                    }
                ],
            },
            "Cânone global de Valen.\n",
        )
        write_okf_document(
            saga_dir / "universo" / "personagens" / "elara.md",
            {
                "type": "character",
                "title": "Elara de Valen",
                "uid": "ent-elara-000001",
                "aliases": ["A Guardiã"],
                "claims": [
                    {
                        "predicate": "eye_color",
                        "value": "verde",
                        "scene_uid": "scn-vol1-00000001",
                    }
                ],
                "relationships": [
                    {
                        "target": "Cidadela de Pedra",
                        "type": "protects",
                    }
                ],
            },
            "# Elara de Valen\n\nGuardiã juramentada da fronteira norte.\n",
        )
        write_okf_document(
            saga_dir / "universo" / "lugares" / "cidadela.md",
            {
                "type": "location",
                "title": "Cidadela de Pedra",
                "uid": "ent-cidadela-001",
                "description": "Fortaleza erguida sobre o desfiladeiro.",
            },
            "Detalhes arquitetônicos.\n",
        )

        vol1_dir = saga_dir / "livros" / "vol1_despertar"
        write_okf_document(
            vol1_dir / "index.md",
            {
                "type": "book",
                "title": "O Despertar",
                "universe_uid": "univ-valen-000001",
                "volume": 1,
                "chapters": ["capitulos/01-inicio.md"],
            },
            "Ver [Elara](../../universo/personagens/elara.md).\n",
        )
        write_okf_document(
            vol1_dir / "capitulos" / "01-inicio.md",
            {"type": "chapter", "title": "O Chamado", "uid": "cap-v1-01"},
            "<!-- scene:scn-vol1-00000001 -->\nElara contemplou a Cidadela de Pedra.\n",
        )
        # Override local de Elara no Volume 1: adiciona alias, atributos com state_scene_uid e novo claim
        write_okf_document(
            vol1_dir / "entidades" / "elara.md",
            {
                "type": "character",
                "title": "Elara de Valen",
                "uid": "ent-elara-000001",
                "aliases": ["Elara", "A Guardiã"],
                "description": "Guardiã no início de sua jornada no Vol. 1.",
                "attributes": {"ferida": False},
                "state_scene_uid": "scn-vol1-00000001",
                "claims": [
                    {
                        "predicate": "located_at",
                        "object_entity": "Cidadela de Pedra",
                        "scene_uid": "scn-vol1-00000001",
                    }
                ],
            },
            "Notas específicas do Volume 1.\n",
        )
        # Entidade local extra em editorial/personagens_secundarios.md
        write_okf_document(
            vol1_dir / "editorial" / "personagens_mensageiro.md",
            {
                "type": "character",
                "title": "Tarek",
                "aliases": ["O Mensageiro"],
            },
            "Mensageiro real do conselho.\n",
        )

        vol2_dir = saga_dir / "livros" / "vol2_cerco"
        write_okf_document(
            vol2_dir / "index.md",
            {
                "type": "book",
                "title": "O Cerco",
                "universe_uid": "univ-valen-000001",
                "volume": 2,
            },
            "Segundo volume da saga.\n",
        )
        (vol2_dir / "manuscrito.md").write_text("# Capítulo 1\n\nO cerco começou.\n", encoding="utf-8")

        return saga_dir, vol1_dir, vol2_dir

    def test_two_volume_saga_universe_resolution_and_knowledge_merge(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            saga_dir, vol1_dir, vol2_dir = self._create_two_volume_saga(Path(tmp))

            self.assertTrue(is_okf_universe(saga_dir))
            self.assertTrue(is_okf_book(vol1_dir))
            self.assertTrue(is_okf_book(vol2_dir))
            self.assertEqual(resolve_universe_dir(vol1_dir), saga_dir.resolve())
            self.assertEqual(resolve_universe_dir(vol2_dir), saga_dir.resolve())
            self.assertEqual(validate_okf_bundle(saga_dir), [])
            self.assertEqual(validate_okf_bundle(vol1_dir), [])

            payload, digest, sources = load_okf_knowledge_payload(vol1_dir, include_universe=True)
            validate_knowledge_payload(payload)

            self.assertEqual(payload["schema_version"], 1)
            self.assertEqual(len(digest), 64)
            self.assertTrue(any("universo/personagens/elara.md" in s for s in sources))
            self.assertIn("entidades/elara.md", sources)

            entities_by_name = {e["name"]: e for e in payload["entities"]}
            # Sem duplicatas após override local
            self.assertEqual(len(payload["entities"]), 3)
            self.assertSetEqual(set(entities_by_name.keys()), {"Elara de Valen", "Cidadela de Pedra", "Tarek"})

            elara = entities_by_name["Elara de Valen"]
            self.assertEqual(elara["uid"], "ent-elara-000001")
            self.assertEqual(elara["universe_uid"], "ent-elara-000001")
            self.assertEqual(elara["description"], "Guardiã no início de sua jornada no Vol. 1.")
            self.assertEqual(elara["aliases"], ["A Guardiã", "Elara"])
            self.assertEqual(elara["attributes"], {"ferida": False})
            self.assertEqual(elara["state_scene_uid"], "scn-vol1-00000001")

            # Descrição extraída do primeiro parágrafo do corpo
            self.assertEqual(entities_by_name["Tarek"]["description"], "Mensageiro real do conselho.")

            # Predicates, relationships (source preenchido) e claims (subject preenchido)
            self.assertEqual([p["code"] for p in payload["predicates"]], ["eye_color"])
            self.assertEqual(len(payload["relationships"]), 1)
            self.assertEqual(payload["relationships"][0]["source"], "Elara de Valen")
            self.assertEqual(payload["relationships"][0]["target"], "Cidadela de Pedra")

            self.assertEqual(len(payload["claims"]), 2)
            self.assertTrue(all(c["subject"] == "Elara de Valen" for c in payload["claims"]))

            # Volume 2 sem cards locais ainda herda entidades do universo
            payload_v2, _, _ = load_okf_knowledge_payload(vol2_dir, include_universe=True)
            validate_knowledge_payload(payload_v2)
            self.assertEqual(len(payload_v2["entities"]), 2)

            # Sem include_universe=True, Volume 2 fica sem entidades do universo
            payload_v2_local, _, _ = load_okf_knowledge_payload(vol2_dir, include_universe=False)
            validate_knowledge_payload(payload_v2_local)
            self.assertEqual(payload_v2_local["entities"], [])

    def test_explicit_universe_dir_in_index(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            u_dir = root / "meu_universo"
            book_dir = root / "projetos" / "livro_avulso"
            write_okf_document(u_dir / "index.md", {"type": "universe", "title": "Universo Externo"}, "")
            write_okf_document(
                book_dir / "index.md",
                {"type": "book", "title": "Livro Avulso", "universe_dir": "../../meu_universo"},
                "",
            )
            self.assertEqual(resolve_universe_dir(book_dir), u_dir.resolve())
            self.assertEqual(validate_okf_bundle(book_dir), [])


class TestValidationAndAssetsManifest(unittest.TestCase):
    def test_validate_detects_broken_links_missing_chapters_and_bad_frontmatter(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            book_dir = Path(tmp) / "livro_quebrado"
            write_okf_document(
                book_dir / "index.md",
                {
                    "type": "book",
                    "title": "Livro Quebrado",
                    "chapters": ["capitulos/inexistente.md"],
                },
                (
                    "Link ok para URL: [Site](https://example.com/x) e âncora [topo](#topo).\n"
                    "Link em código ignorado: `[ignorar](nao_existe.md)`.\n"
                    "Link relativo quebrado: [Faltando](editorial/faltando.md).\n"
                    "Imagem relativa quebrada: ![Capa](assets/capa_faltando.png).\n"
                ),
            )
            write_okf_document(
                book_dir / "entidades" / "card_invalido.md",
                {
                    "type": "invalid_entity_type",
                    "title": "",
                },
                "Corpo.\n",
            )

            issues = validate_okf_bundle(book_dir)
            messages = [i.message for i in issues]
            self.assertTrue(any("inexistente.md" in m for m in messages), messages)
            self.assertTrue(any("editorial/faltando.md" in m for m in messages), messages)
            self.assertTrue(any("assets/capa_faltando.png" in m for m in messages), messages)
            self.assertFalse(any("nao_existe.md" in m for m in messages), messages)
            self.assertTrue(any("Tipo OKF inválido" in m for m in messages), messages)
            self.assertTrue(any("'title' ausente ou vazio" in m for m in messages), messages)

    def test_assets_manifest_deterministic_sha256_and_skips_hidden(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            book_dir = Path(tmp) / "livro_assets"
            assets_dir = book_dir / "assets"
            (assets_dir / "ilustracoes").mkdir(parents=True)
            (assets_dir / ".hidden_dir").mkdir(parents=True)

            capa_bytes = b"\x89PNG\r\n\x1a\ncapa-falsa"
            ilust_bytes = b"jpeg-ilustracao-01"
            (assets_dir / "capa.png").write_bytes(capa_bytes)
            (assets_dir / "ilustracoes" / "cena01.jpg").write_bytes(ilust_bytes)
            (assets_dir / ".DS_Store").write_bytes(b"junk")
            (assets_dir / ".hidden_dir" / "secret.png").write_bytes(b"hidden")

            manifest = build_assets_manifest(book_dir)
            self.assertEqual(manifest["schema_version"], 1)
            self.assertEqual(manifest["book_slug"], "livro_assets")
            self.assertEqual(manifest["total_files"], 2)
            self.assertEqual(manifest["total_bytes"], len(capa_bytes) + len(ilust_bytes))
            self.assertEqual(
                [a["path"] for a in manifest["assets"]],
                ["assets/capa.png", "assets/ilustracoes/cena01.jpg"],
            )
            self.assertEqual(
                manifest["assets"][0]["sha256"],
                hashlib.sha256(capa_bytes).hexdigest(),
            )

            written_path = write_assets_manifest(book_dir)
            self.assertEqual(written_path, (book_dir / "assets.manifest.yaml").resolve())
            reloaded = yaml.safe_load(written_path.read_text(encoding="utf-8"))
            self.assertEqual(reloaded, manifest)


class TestBookConfigOkfIntegration(unittest.TestCase):
    def test_load_book_config_from_okf_index_only(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            book_dir = Path(tmp) / "livro_okf_puro"
            write_okf_document(
                book_dir / "index.md",
                {
                    "type": "book",
                    "title": "O Caminho do Norte",
                    "subtitle": "Crônicas Volume 1",
                    "author": "Pedro Lima",
                    "publisher": "Concordia",
                    "city": "Curitiba",
                    "year": 2027,
                    "description": "Uma sinopse em OKF.",
                    "selo": "veritas",
                    "universe_uid": "univ-norte",
                    "volume": 1,
                    "chapters": ["capitulos/01.md", "capitulos/02.md"],
                    "layout": {"mode": "text", "preset": "romance", "format": "16x23", "theme": "pergaminho"},
                },
                "Corpo do índice.\n",
            )
            cfg = load_book_config(book_dir)
            self.assertEqual(cfg.structure, "okf")
            self.assertEqual(cfg.titulo, "O Caminho do Norte")
            self.assertEqual(cfg.subtitulo, "Crônicas Volume 1")
            self.assertEqual(cfg.autor, "Pedro Lima")
            self.assertEqual(cfg.editora, "Concordia")
            self.assertEqual(cfg.cidade, "Curitiba")
            self.assertEqual(cfg.ano, 2027)
            self.assertEqual(cfg.sinopse, "Uma sinopse em OKF.")
            self.assertEqual(cfg.cover.selo, "veritas")
            self.assertEqual(cfg.universe_uid, "univ-norte")
            self.assertEqual(cfg.volume, 1)
            self.assertEqual(cfg.chapters, ["capitulos/01.md", "capitulos/02.md"])
            self.assertEqual(cfg.layout.format, "16x23")
            self.assertEqual(cfg.layout.preset, "romance")

    def test_book_config_yaml_takes_precedence_and_enriches_from_index(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            book_dir = Path(tmp) / "livro_hibrido"
            book_dir.mkdir()
            (book_dir / "book_config.yaml").write_text(
                "titulo: Título do YAML\nautor: Autora Oficial\nlayout:\n  format: 14x21\n",
                encoding="utf-8",
            )
            write_okf_document(
                book_dir / "index.md",
                {
                    "type": "book",
                    "title": "Título do Index (não deve sobrescrever)",
                    "description": "Sinopse enriquecida pelo OKF.",
                    "universe_uid": "univ-hibrido",
                    "volume": 3,
                    "chapters": ["capitulos/01.md"],
                },
                "",
            )
            cfg = load_book_config(book_dir)
            self.assertEqual(cfg.structure, "okf")
            self.assertEqual(cfg.titulo, "Título do YAML")
            self.assertEqual(cfg.autor, "Autora Oficial")
            self.assertEqual(cfg.layout.format, "14x21")
            self.assertEqual(cfg.sinopse, "Sinopse enriquecida pelo OKF.")
            self.assertEqual(cfg.universe_uid, "univ-hibrido")
            self.assertEqual(cfg.volume, 3)
            self.assertEqual(cfg.chapters, ["capitulos/01.md"])

    def test_legacy_book_keeps_structure_legacy_and_fallback_texto_original(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            book_dir = Path(tmp) / "livro_legado"
            book_dir.mkdir()
            (book_dir / "texto_original.md").write_text(
                "---\ntitulo: Livro Legado\nautor: Autor Legado\n---\n\n# Cap 1\n\nTexto.\n",
                encoding="utf-8",
            )
            cfg = load_book_config(book_dir)
            self.assertEqual(cfg.structure, "legacy")
            self.assertEqual(cfg.titulo, "Livro Legado")
            self.assertEqual(cfg.autor, "Autor Legado")
            self.assertEqual(cfg.chapters, [])
            self.assertIsNone(cfg.volume)
            self.assertEqual(cfg.universe_uid, "")


if __name__ == "__main__":
    unittest.main()
