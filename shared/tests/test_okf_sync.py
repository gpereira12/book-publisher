"""Testes de integração OKF para sync_engine, knowledge_sync, universe_sync e continuidade."""

from __future__ import annotations

import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

from shared.continuity_auditor import audit_book_continuity
from shared.db_engine import connect, verify_integrity
from shared.entity_service import get_entity_dossier
from shared.knowledge_sync import (
    OKF_KNOWLEDGE_SOURCE_KEY,
    main as knowledge_sync_main,
    sync_okf_knowledge,
)
from shared.okf import write_okf_document
from shared.search_service import search_book_context
from shared.sync_engine import sync_book
from shared.universe_sync import sync_universe


class TestOkfMultiChapterSync(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)
        self.book_dir = self.root / "torre_de_bronze"
        write_okf_document(
            self.book_dir / "index.md",
            {
                "type": "book",
                "title": "A Torre de Bronze",
                "author": "Ana Costa",
                "chapters": [
                    "capitulos/01-partida.md",
                    "capitulos/02-travessia.md",
                ],
            },
            "Índice da obra.\n",
        )
        write_okf_document(
            self.book_dir / "capitulos" / "01-partida.md",
            {
                "type": "chapter",
                "title": "A Partida",
                "uid": "chap-torre-00000001",
            },
            (
                '<!-- scene:scene-torre-00000001 title="Portão Sul" -->\n'
                "Helena cruzou o portão sul antes do nascer do sol.\n"
            ),
        )
        write_okf_document(
            self.book_dir / "capitulos" / "02-travessia.md",
            {
                "type": "chapter",
                "title": "A Travessia",
                "uid": "chap-torre-00000002",
            },
            (
                "# A Travessia\n\n"
                '<!-- scene:scene-torre-00000002 title="Rio Turvo" -->\n'
                "A balsa balançou sobre o rio turvo sob a névoa.\n"
            ),
        )

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def test_multi_chapter_sync_fast_path_and_incremental_edit(self) -> None:
        first = sync_book(self.book_dir, passage_target_words=20)
        self.assertFalse(first.skipped)
        self.assertEqual(2, first.chapters)
        self.assertEqual(2, first.inserted_scenes)
        self.assertEqual(0, first.updated_scenes)
        self.assertEqual(0, first.deleted_scenes)
        self.assertTrue(first.manuscript_path.endswith("index.md#chapters"))

        conn = connect(first.database_path)
        try:
            doc = conn.execute(
                "SELECT relative_path, content_sha256, byte_size, modified_ns FROM documents"
            ).fetchone()
            self.assertEqual("index.md#chapters", doc["relative_path"])
            self.assertEqual(first.source_sha256, doc["content_sha256"])
            self.assertGreater(doc["byte_size"], 0)
            self.assertGreater(doc["modified_ns"], 0)

            chapter_uids = [
                row["chapter_uid"]
                for row in conn.execute("SELECT chapter_uid FROM chapters ORDER BY ordinal")
            ]
            self.assertEqual(["chap-torre-00000001", "chap-torre-00000002"], chapter_uids)

            scene_before = conn.execute(
                "SELECT id, scene_uid FROM scenes WHERE scene_uid = 'scene-torre-00000001'"
            ).fetchone()
            self.assertIsNotNone(scene_before)
            verify_integrity(conn)
        finally:
            conn.close()

        # Fast-path skip quando nada mudou
        second = sync_book(self.book_dir, passage_target_words=20)
        self.assertTrue(second.skipped)
        self.assertEqual(first.source_sha256, second.source_sha256)
        self.assertEqual(2, second.unchanged_scenes)
        self.assertEqual(0, second.updated_scenes)
        self.assertEqual(first.content_merkle_root, second.content_merkle_root)
        self.assertEqual(first.structure_merkle_root, second.structure_merkle_root)
        self.assertEqual(first.materialization_merkle_root, second.materialization_merkle_root)

        conn = connect(first.database_path)
        try:
            self.assertEqual(1, conn.execute("SELECT count(*) FROM sync_runs").fetchone()[0])
        finally:
            conn.close()

        # Edição incremental de apenas 1 capítulo
        write_okf_document(
            self.book_dir / "capitulos" / "01-partida.md",
            {
                "type": "chapter",
                "title": "A Partida",
                "uid": "chap-torre-00000001",
            },
            (
                '<!-- scene:scene-torre-00000001 title="Portão Sul" -->\n'
                "Helena e Marcos cruzaram o portão sul antes do nascer do sol.\n"
            ),
        )
        third = sync_book(self.book_dir, passage_target_words=20)
        self.assertFalse(third.skipped)
        self.assertNotEqual(first.source_sha256, third.source_sha256)
        self.assertEqual(0, third.inserted_scenes)
        self.assertEqual(1, third.updated_scenes)
        self.assertEqual(1, third.unchanged_scenes)
        self.assertEqual(0, third.deleted_scenes)
        self.assertNotEqual(first.content_merkle_root, third.content_merkle_root)
        self.assertEqual(first.structure_merkle_root, third.structure_merkle_root)
        self.assertNotEqual(first.materialization_merkle_root, third.materialization_merkle_root)

        conn = connect(third.database_path)
        try:
            scene_after = conn.execute(
                "SELECT id, scene_uid FROM scenes WHERE scene_uid = 'scene-torre-00000001'"
            ).fetchone()
            self.assertEqual(scene_before["id"], scene_after["id"])
            revision = conn.execute(
                "SELECT patch_text FROM scene_revisions WHERE scene_id = ?",
                (scene_after["id"],),
            ).fetchone()
            self.assertIsNotNone(revision)
            self.assertIn("+Helena e Marcos cruzaram", revision["patch_text"])
            verify_integrity(conn)
        finally:
            conn.close()

        # Remoção de 1 capítulo gera tombstone
        write_okf_document(
            self.book_dir / "index.md",
            {
                "type": "book",
                "title": "A Torre de Bronze",
                "author": "Ana Costa",
                "chapters": ["capitulos/01-partida.md"],
            },
            "Índice reduzido.\n",
        )
        fourth = sync_book(self.book_dir, passage_target_words=20)
        self.assertFalse(fourth.skipped)
        self.assertEqual(1, fourth.chapters)
        self.assertEqual(1, fourth.deleted_scenes)
        self.assertEqual(1, fourth.unchanged_scenes)

        conn = connect(fourth.database_path)
        try:
            tombstone = conn.execute(
                "SELECT scene_uid, document_relative_path FROM scene_tombstones"
            ).fetchone()
            self.assertEqual("scene-torre-00000002", tombstone["scene_uid"])
            self.assertEqual("index.md#chapters", tombstone["document_relative_path"])
            verify_integrity(conn)
        finally:
            conn.close()

    def test_single_file_okf_precedence(self) -> None:
        short_dir = self.root / "livro_curto_okf"
        write_okf_document(
            short_dir / "index.md",
            {"type": "book", "title": "Fábula Curta"},
            "Resumo.\n",
        )
        (short_dir / "texto_original.md").write_text("# Cap 1\n\nTexto legado.\n", encoding="utf-8")
        (short_dir / "manuscrito.md").write_text("# Cap 1\n\nManuscrito base.\n", encoding="utf-8")

        first = sync_book(short_dir)
        self.assertTrue(first.manuscript_path.endswith("manuscrito.md"))
        self.assertTrue(sync_book(short_dir).skipped)

        (short_dir / "manuscrito_revisado.md").write_text(
            "# Cap 1\n\nManuscrito revisado final.\n",
            encoding="utf-8",
        )
        second = sync_book(short_dir)
        self.assertFalse(second.skipped)
        self.assertTrue(second.manuscript_path.endswith("manuscrito_revisado.md"))
        hits = search_book_context(second.database_path, "revisado final")
        self.assertEqual(1, len(hits))
        self.assertEqual("manuscrito_revisado.md", hits[0].document_path)


class TestOkfTwoVolumeSagaIntegration(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)
        self.saga_dir = self.root / "universos" / "terra-media"
        self.vol1_dir = self.saga_dir / "livros" / "vol-01"
        self.vol2_dir = self.saga_dir / "livros" / "vol-02"

        # Universo canônico
        write_okf_document(
            self.saga_dir / "index.md",
            {
                "type": "universe",
                "title": "Terra-Média",
                "uid": "univ-terra-media-0001",
                "predicates": [
                    {
                        "code": "cor_olhos",
                        "label": "Cor dos Olhos",
                        "value_kind": "text",
                        "cardinality": "single",
                        "temporal_mode": "timeless",
                    },
                    {
                        "code": "residencia_atual",
                        "label": "Residência Atual",
                        "value_kind": "entity",
                        "cardinality": "single",
                        "temporal_mode": "interval",
                        "allows_entity_object": True,
                        "allows_literal_object": False,
                    },
                ],
            },
            "Cânone compartilhado da Terra-Média.\n",
        )
        write_okf_document(
            self.saga_dir / "universo" / "personagens" / "aragorn.md",
            {
                "type": "character",
                "title": "Aragorn",
                "uid": "ent-aragorn-00000001",
                "aliases": ["Passolargo", "Elessar"],
                "relationships": [
                    {
                        "target": "Valfenda",
                        "type": "aliado_de",
                        "notes": "Criado na casa de Elrond",
                    }
                ],
            },
            "# Aragorn\n\nHerdeiro de Isildur e guardião do Norte.\n",
        )
        write_okf_document(
            self.saga_dir / "universo" / "lugares" / "valfenda.md",
            {
                "type": "location",
                "title": "Valfenda",
                "uid": "ent-valfenda-0000001",
                "aliases": ["Imladris"],
                "description": "Vale oculto dos elfos a leste das Montanhas Sombrias.",
            },
            "Última Casa Amiga.\n",
        )

        # Volume 1: multi-capítulo com conflito deliberado de claim single-cardinality entre cenas
        write_okf_document(
            self.vol1_dir / "index.md",
            {
                "type": "book",
                "title": "A Sociedade do Anel",
                "universe_uid": "univ-terra-media-0001",
                "volume": 1,
                "chapters": [
                    "capitulos/01-estalagem.md",
                    "capitulos/02-conselho.md",
                ],
            },
            "Primeiro volume da saga.\n",
        )
        write_okf_document(
            self.vol1_dir / "capitulos" / "01-estalagem.md",
            {"type": "chapter", "title": "O Pônei Saltitante", "uid": "chap-tm-v1-00000001"},
            (
                '<!-- scene:scn-tm-v1-00000001 title="O Guardião no Canto" -->\n'
                "Passolargo observava o salão de Bri com olhos atentos antes de revelar ser Aragorn.\n"
            ),
        )
        write_okf_document(
            self.vol1_dir / "capitulos" / "02-conselho.md",
            {"type": "chapter", "title": "O Conselho de Elrond", "uid": "chap-tm-v1-00000002"},
            (
                '<!-- scene:scn-tm-v1-00000002 title="Em Imladris" -->\n'
                "Em Valfenda, também chamada Imladris, Elessar jurou proteger o portador.\n"
            ),
        )
        write_okf_document(
            self.vol1_dir / "entidades" / "aragorn.md",
            {
                "type": "character",
                "title": "Aragorn",
                "uid": "ent-aragorn-00000001",
                "aliases": ["Guardião do Norte"],
                "attributes": {"espada_reforjada": False},
                "state_scene_uid": "scn-tm-v1-00000001",
                "claims": [
                    {
                        "predicate": "cor_olhos",
                        "value": "cinza",
                        "scene_uid": "scn-tm-v1-00000001",
                        "excerpt": "olhos cinzentos sob o capuz",
                    },
                    {
                        "predicate": "cor_olhos",
                        "value": "azul",
                        "scene_uid": "scn-tm-v1-00000002",
                        "excerpt": "olhos azuis no conselho (contradição deliberada)",
                    },
                    {
                        "predicate": "residencia_atual",
                        "object_entity": "Valfenda",
                        "scene_uid": "scn-tm-v1-00000002",
                        "valid_from_scene_uid": "scn-tm-v1-00000002",
                    },
                ],
            },
            "Notas do Volume 1.\n",
        )

        # Volume 2: multi-capítulo sem conflito interno
        write_okf_document(
            self.vol2_dir / "index.md",
            {
                "type": "book",
                "title": "As Duas Torres",
                "universe_uid": "univ-terra-media-0001",
                "volume": 2,
                "chapters": [
                    "capitulos/01-rohan.md",
                    "capitulos/02-abismo.md",
                ],
            },
            "Segundo volume da saga.\n",
        )
        write_okf_document(
            self.vol2_dir / "capitulos" / "01-rohan.md",
            {"type": "chapter", "title": "Os Cavaleiros de Rohan", "uid": "chap-tm-v2-00000001"},
            (
                '<!-- scene:scn-tm-v2-00000001 title="Planícies Verdes" -->\n'
                "Aragorn correu pelas planícies de Rohan lembrando os conselhos de Valfenda.\n"
            ),
        )
        write_okf_document(
            self.vol2_dir / "capitulos" / "02-abismo.md",
            {"type": "chapter", "title": "O Abismo de Helm", "uid": "chap-tm-v2-00000002"},
            (
                '<!-- scene:scn-tm-v2-00000002 title="Alvorada" -->\n'
                "Elessar ergueu Andúril nas muralhas ao amanhecer.\n"
            ),
        )
        write_okf_document(
            self.vol2_dir / "entidades" / "aragorn.md",
            {
                "type": "character",
                "title": "Aragorn",
                "uid": "ent-aragorn-00000001",
                "claims": [
                    {
                        "predicate": "cor_olhos",
                        "value": "cinza",
                        "scene_uid": "scn-tm-v2-00000001",
                    }
                ],
            },
            "Notas do Volume 2.\n",
        )

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def test_two_volume_saga_end_to_end_sync_knowledge_universe_and_audit(self) -> None:
        vol1_sync = sync_book(self.vol1_dir)
        vol2_sync = sync_book(self.vol2_dir)
        self.assertEqual(2, vol1_sync.chapters)
        self.assertEqual(2, vol2_sync.chapters)

        vol1_k = sync_okf_knowledge(self.vol1_dir, include_universe=True)
        self.assertEqual(2, vol1_k.entities)
        self.assertEqual(4, vol1_k.aliases)  # Passolargo, Elessar, Guardião do Norte, Imladris
        self.assertEqual(1, vol1_k.relationships)
        self.assertEqual(1, vol1_k.states)
        self.assertEqual(3, vol1_k.claims)
        self.assertEqual(5, vol1_k.mentions)  # Passolargo, Aragorn, Valfenda, Imladris, Elessar

        # Re-sync idempotente não duplica registros
        vol1_k_again = sync_okf_knowledge(self.vol1_dir, include_universe=True)
        self.assertEqual(vol1_k.source_sha256, vol1_k_again.source_sha256)

        conn_v1 = connect(vol1_sync.database_path)
        try:
            self.assertEqual(3, conn_v1.execute("SELECT count(*) FROM entity_claims").fetchone()[0])
            self.assertEqual(5, conn_v1.execute("SELECT count(*) FROM entity_mentions").fetchone()[0])
            run_row = conn_v1.execute(
                "SELECT relative_path, content_sha256, status FROM knowledge_ingestion_runs ORDER BY id DESC LIMIT 1"
            ).fetchone()
            self.assertEqual(OKF_KNOWLEDGE_SOURCE_KEY, run_row["relative_path"])
            self.assertEqual(vol1_k.source_sha256, run_row["content_sha256"])
            self.assertEqual("completed", run_row["status"])
            knowledge_root = conn_v1.execute(
                """SELECT root.root_hash
                   FROM work_merkle_roots AS root
                   JOIN merkle_root_kinds AS kind ON kind.id = root.root_kind_id
                   WHERE kind.code = 'knowledge'"""
            ).fetchone()
            self.assertIsNotNone(knowledge_root)
            self.assertTrue(bool(knowledge_root["root_hash"]))
            verify_integrity(conn_v1)
        finally:
            conn_v1.close()

        vol2_k = sync_okf_knowledge(self.vol2_dir, include_universe=True)
        self.assertEqual(2, vol2_k.entities)
        self.assertEqual(1, vol2_k.claims)
        self.assertEqual(3, vol2_k.mentions)  # Aragorn, Valfenda, Elessar

        # FTS5 search
        v1_hits = search_book_context(vol1_sync.database_path, "Passolargo")
        self.assertEqual(1, len(v1_hits))
        self.assertEqual("scn-tm-v1-00000001", v1_hits[0].scene_uid)
        self.assertEqual("index.md#chapters", v1_hits[0].document_path)

        v2_hits = search_book_context(vol2_sync.database_path, "Andúril")
        self.assertEqual(1, len(v2_hits))
        self.assertEqual("scn-tm-v2-00000002", v2_hits[0].scene_uid)

        # Dossiê de entidade (consultado por alias herdado do universo!)
        dossier = get_entity_dossier(vol1_sync.database_path, "Passolargo")
        self.assertEqual("Aragorn", dossier["canonical_name"])
        self.assertEqual("ent-aragorn-00000001", dossier["entity_uid"])
        self.assertEqual("ent-aragorn-00000001", dossier["universe_entity_uid"])
        self.assertEqual(["Elessar", "Guardião do Norte", "Passolargo"], dossier["aliases"])
        self.assertEqual(
            {"Passolargo", "Aragorn", "Elessar"},
            {m["surface_form"] for m in dossier["mentions"]},
        )
        self.assertEqual(1, len(dossier["relationships"]))
        self.assertEqual("aliado_de", dossier["relationships"][0]["relationship"])
        self.assertEqual(1, len(dossier["state_timeline"]))
        self.assertEqual(3, len(dossier["claims"]))

        # Auditoria de continuidade detecta conflito single-cardinality no Volume 1
        vol1_issues = audit_book_continuity(vol1_sync.database_path)
        self.assertEqual(1, len(vol1_issues))
        self.assertEqual("conflicting_claims", vol1_issues[0].code)
        self.assertEqual("error", vol1_issues[0].severity)
        self.assertIn("cor_olhos", vol1_issues[0].message)
        self.assertEqual(['"azul"', '"cinza"'], vol1_issues[0].evidence["values"])

        # Volume 2 não possui conflito interno
        self.assertEqual([], audit_book_continuity(vol2_sync.database_path))

        # Universe sync agrega ambos os volumes sob identidade compartilhada
        u_report = sync_universe(
            self.saga_dir,
            universe_uid="univ-terra-media-0001",
            book_dirs=[self.vol1_dir, self.vol2_dir],
            name="Terra-Média",
        )
        self.assertEqual(2, u_report.works)
        self.assertEqual(4, u_report.mappings)
        self.assertEqual(2, u_report.relationships)
        self.assertEqual(4, u_report.claims)
        self.assertTrue(bool(u_report.content_merkle_root))
        self.assertTrue(bool(u_report.knowledge_merkle_root))

        u_conn = connect(self.saga_dir / ".universe_index.db", read_only=True)
        try:
            aragorn_rows = u_conn.execute(
                "SELECT id, entity_uid FROM universe_entities WHERE canonical_name = 'Aragorn'"
            ).fetchall()
            self.assertEqual(1, len(aragorn_rows))
            self.assertEqual("ent-aragorn-00000001", aragorn_rows[0]["entity_uid"])
            mapped_works = u_conn.execute(
                """SELECT count(DISTINCT work_id) FROM work_entity_mappings
                   WHERE universe_entity_id = ?""",
                (aragorn_rows[0]["id"],),
            ).fetchone()[0]
            self.assertEqual(2, mapped_works)
        finally:
            u_conn.close()

    def test_knowledge_sync_cli_okf_autodetect_and_flags(self) -> None:
        sync_book(self.vol2_dir)

        # Auto-detecção OKF quando não há --yaml nem knowledge.yaml
        buf = io.StringIO()
        with redirect_stdout(buf):
            knowledge_sync_main([str(self.vol2_dir), "--json"])
        auto_payload = json.loads(buf.getvalue())
        self.assertEqual(2, auto_payload["entities"])
        self.assertEqual(1, auto_payload["claims"])

        # Flag explícita --okf --no-universe ignora entidades do universo pai
        buf = io.StringIO()
        with redirect_stdout(buf):
            knowledge_sync_main([str(self.vol2_dir), "--okf", "--no-universe", "--json"])
        local_only = json.loads(buf.getvalue())
        self.assertEqual(1, local_only["entities"])  # apenas entidades/aragorn.md local

        # Se existir knowledge.yaml e nenhum flag for passado, mantém retrocompatibilidade com YAML
        (self.vol2_dir / "knowledge.yaml").write_text(
            "schema_version: 1\nentities:\n  - name: Théoden\n    type: character\n",
            encoding="utf-8",
        )
        buf = io.StringIO()
        with redirect_stdout(buf):
            knowledge_sync_main([str(self.vol2_dir), "--json"])
        yaml_payload = json.loads(buf.getvalue())
        self.assertEqual(1, yaml_payload["entities"])
        self.assertEqual(0, yaml_payload["claims"])


if __name__ == "__main__":
    unittest.main()
