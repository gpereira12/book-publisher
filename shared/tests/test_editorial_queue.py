"""Unit tests for the Editorial Production Queue."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from shared.editorial_queue_cli import build_markdown_report, main as cli_main
from shared.editorial_queue_db import (
    STAGE_TO_AGENT_ROLE,
    approve_job,
    approve_scene_review,
    claim_next_job,
    complete_job,
    connect_db,
    enqueue_eligible_jobs,
    fail_job,
    get_book_detail,
    init_db,
    list_agent_jobs,
    list_books,
    list_storyboard_scenes,
    record_scene_audit,
    reject_scene_review,
    update_stage,
)
from shared.editorial_queue_sync import match_concordia_product, norm_text, sync_editorial_queue


def _conc_item(
    uid: str,
    nome: str,
    ean: str = "",
    view: str = "catalogo",
    situacao_code: str = "A",
) -> dict:
    return {
        "uuid": uid,
        "codigo": uid,
        "nome": nome,
        "situacao_code": situacao_code,
        "ean": ean,
        "view": view,
        "norm": norm_text(nome),
    }


class EditorialQueueTests(unittest.TestCase):
    def test_init_db_seeds_overrides(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "queue.db"
            init_db(db_path)

            with connect_db(db_path) as conn:
                rows = conn.execute(
                    "SELECT notion_code, force_exclude_concordia, concordia_name_hint FROM book_matches_override"
                ).fetchall()
            by_code = {r["notion_code"]: dict(r) for r in rows}

            self.assertEqual(by_code["217"]["force_exclude_concordia"], 1)
            self.assertEqual(by_code["167"]["force_exclude_concordia"], 1)
            self.assertEqual(by_code["80"]["force_exclude_concordia"], 1)
            self.assertIn("Matias", by_code["228"]["concordia_name_hint"] or "")
            self.assertIn("Pai-Nosso", by_code["63"]["concordia_name_hint"] or "")

    def test_concordia_matching_and_false_positive_guard(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "queue.db"
            init_db(db_path)

            with connect_db(db_path) as conn:
                overrides = {
                    r["notion_code"]: dict(r)
                    for r in conn.execute("SELECT * FROM book_matches_override").fetchall()
                }

            concordia = [
                _conc_item("u1", "A arte de Educar as crianças nas virtudes"),
                _conc_item("u2", "Santa Missa Ilustrada"),
                _conc_item("u3", "Catecismo Ilustrado - Gravuras"),
                _conc_item("u4", "Luto e Fé | A História do Bebê Matias"),
                _conc_item("u5", "Enciclopédia Ilustrada - Emoções", ean="9786583247100", situacao_code="A"),
                _conc_item("u6", "Mitologia - Hércules e a Hidra de Lerna", situacao_code="I"),
            ]

            m_217, _ = match_concordia_product(
                {"title": "As Virtudes do Pai", "isbn": ""}, concordia, overrides["217"]
            )
            self.assertIsNone(m_217)

            m_167, _ = match_concordia_product(
                {"title": "Santa Crisma Ilustrada", "isbn": ""}, concordia, overrides["167"]
            )
            self.assertIsNone(m_167)

            m_80, _ = match_concordia_product(
                {"title": "Catecismo Ilustrado - Credo", "isbn": ""}, concordia, overrides["80"]
            )
            self.assertIsNone(m_80)

            m_228, meth_228 = match_concordia_product(
                {"title": "Livro - Matias - Luciana", "isbn": ""}, concordia, overrides["228"]
            )
            self.assertIsNotNone(m_228)
            assert m_228 is not None
            self.assertEqual(m_228["uuid"], "u4")
            self.assertEqual(meth_228, "override")

            m_169, meth_169 = match_concordia_product(
                {"title": "Enciclopédia Ilustrada - Emoções", "isbn": "978-65-83247-10-0"},
                concordia,
                overrides["169"],
            )
            self.assertIsNotNone(m_169)
            assert m_169 is not None
            self.assertEqual(m_169["uuid"], "u5")
            self.assertEqual(meth_169, "isbn")

            m_208, _ = match_concordia_product(
                {"title": "Mitologia - Hércules e a Hidra de Lerna", "isbn": ""},
                concordia,
                None,
            )
            self.assertIsNotNone(m_208)
            assert m_208 is not None
            self.assertEqual(m_208["situacao_code"], "I")
            self.assertEqual(m_169["situacao_code"], "A")

    def test_offline_sync_and_stage_promotion_to_published(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            db_path = tmp_path / "queue.db"
            ed_dir = tmp_path / "Editora" / "LIVROS"
            (ed_dir / "_ILIOS" / "05. VIRTUDES DO PAI" / "MIOLO").mkdir(parents=True)
            (ed_dir / "_ILIOS" / "05. VIRTUDES DO PAI" / "MIOLO" / "virtudes.indd").write_text(
                "x", encoding="utf-8"
            )

            summary = sync_editorial_queue(db_path=db_path, editora_dir=ed_dir, offline=True)
            self.assertTrue(summary["offline"])
            self.assertEqual(summary["editora_dirs_count"], 1)

            with connect_db(db_path) as conn:
                conn.execute(
                    """
                    INSERT INTO books (
                        slug, title, notion_code, notion_status, pipeline_status, wave,
                        priority_score, created_at, updated_at
                    ) VALUES (
                        '217-virtudes', 'As Virtudes do Pai', '217', '4. Em andamento',
                        'in_progress', 'em_andamento', 35.0, '2026-01-01', '2026-01-01'
                    )
                    """
                )

            active = list_books(status="active", db_path=db_path)
            self.assertTrue(any(b["notion_code"] == "217" for b in active))

            updated = update_stage(
                "217", "7_publish_concordia", "done", owner="Gabriel", db_path=db_path
            )
            self.assertEqual(updated["is_published_concordia"], 1)
            self.assertEqual(updated["pipeline_status"], "published")
            self.assertEqual(updated["wave"], "done_concordia")

            detail = get_book_detail("217", db_path=db_path)
            self.assertIsNotNone(detail)
            assert detail is not None
            self.assertEqual(detail["stages"][0]["stage_key"], "7_publish_concordia")
            self.assertEqual(detail["stages"][0]["owner"], "Gabriel")

            md = build_markdown_report(db_path=db_path)
            self.assertIn("Fila de Produção Editorial", md)

            out_md = tmp_path / "FILA.md"
            rc = cli_main(["--db-path", str(db_path), "export-md", "--out", str(out_md)])
            self.assertEqual(rc, 0)
            self.assertTrue(out_md.is_file())

    def _seed_queue_books(self, db_path: Path) -> None:
        init_db(db_path)
        with connect_db(db_path) as conn:
            conn.executemany(
                """
                INSERT INTO books (
                    slug, title, notion_code, pipeline_status, wave,
                    priority_score, local_editora_path, hub_input_dir, next_action,
                    created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, '2026-01-01', '2026-01-01')
                """,
                [
                    (
                        "101-alpha",
                        "Livro Alpha",
                        "101",
                        "in_progress",
                        "wave_1",
                        90.0,
                        "_ILIOS/01. ALPHA",
                        "/hub/101-alpha",
                        "Revisar miolo",
                    ),
                    (
                        "102-beta",
                        "Livro Beta",
                        "102",
                        "ready_to_publish",
                        "wave_2",
                        50.0,
                        "_ILIOS/02. BETA",
                        "/hub/102-beta",
                        "Publicar no Concordia",
                    ),
                    (
                        "103-paused",
                        "Livro Pausado",
                        "103",
                        "paused",
                        "wave_1",
                        99.0,
                        None,
                        None,
                        None,
                    ),
                ],
            )
            # Book 101 has 1_draft done -> next eligible is 2_edit (book-edit)
            b101 = conn.execute("SELECT id FROM books WHERE notion_code = '101'").fetchone()["id"]
            conn.execute(
                "INSERT INTO book_stages (book_id, stage_key, status, updated_at) VALUES (?, '1_draft', 'done', '2026-01-01')",
                (b101,),
            )
            # Book 102 has stages 1..6 done/skipped -> next eligible is 7_publish_concordia (book-publish)
            b102 = conn.execute("SELECT id FROM books WHERE notion_code = '102'").fetchone()["id"]
            for sk in ("1_draft", "2_edit", "3_illustrate", "4_layout", "5_cover", "6_ship"):
                conn.execute(
                    "INSERT INTO book_stages (book_id, stage_key, status, updated_at) VALUES (?, ?, 'done', '2026-01-01')",
                    (b102, sk),
                )

    def test_enqueue_and_list_agent_jobs(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "queue.db"
            self._seed_queue_books(db_path)

            res = enqueue_eligible_jobs(db_path=db_path)
            self.assertEqual(res["enqueued"], 2)
            self.assertEqual(res["total_queued"], 2)
            self.assertEqual(len(res["jobs"]), 2)

            # Idempotent re-enqueue should insert 0 new jobs
            res_again = enqueue_eligible_jobs(db_path=db_path)
            self.assertEqual(res_again["enqueued"], 0)
            self.assertEqual(res_again["total_queued"], 2)

            active_jobs = list_agent_jobs(db_path=db_path)
            self.assertEqual(len(active_jobs), 2)
            self.assertEqual(active_jobs[0]["notion_code"], "101")
            self.assertEqual(active_jobs[0]["stage_key"], "2_edit")
            self.assertEqual(active_jobs[0]["agent_role"], STAGE_TO_AGENT_ROLE["2_edit"])
            payload = json.loads(active_jobs[0]["input_payload_json"])
            self.assertEqual(payload["title"], "Livro Alpha")
            self.assertEqual(payload["next_action"], "Revisar miolo")

            # Filter by wave and agent_role
            w2 = list_agent_jobs(wave="wave_2", agent_role="book-publish", db_path=db_path)
            self.assertEqual(len(w2), 1)
            self.assertEqual(w2[0]["notion_code"], "102")
            self.assertEqual(w2[0]["stage_key"], "7_publish_concordia")

            # Verify view v_agent_jobs_queue
            with connect_db(db_path) as conn:
                view_rows = conn.execute("SELECT * FROM v_agent_jobs_queue").fetchall()
            self.assertEqual(len(view_rows), 2)

    def test_atomic_claim_and_lease_expiration_reclaim(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "queue.db"
            self._seed_queue_books(db_path)
            enqueue_eligible_jobs(db_path=db_path)

            # Worker 1 claims highest priority job (101)
            j1 = claim_next_job(worker_id="worker-a", db_path=db_path)
            self.assertIsNotNone(j1)
            assert j1 is not None
            self.assertEqual(j1["notion_code"], "101")
            self.assertEqual(j1["status"], "claimed")
            self.assertEqual(j1["claimed_by"], "worker-a")
            self.assertEqual(j1["attempts"], 1)
            self.assertIsNotNone(j1["lease_expires_at"])

            # Worker 2 claims next job (102), cannot claim 101
            j2 = claim_next_job(worker_id="worker-b", db_path=db_path)
            self.assertIsNotNone(j2)
            assert j2 is not None
            self.assertEqual(j2["notion_code"], "102")

            # No more queued jobs
            self.assertIsNone(claim_next_job(worker_id="worker-c", db_path=db_path))

            # Expire j1's lease in the past -> next claim reclaims and re-claims it
            with connect_db(db_path) as conn:
                conn.execute(
                    "UPDATE agent_jobs SET lease_expires_at = '2020-01-01T00:00:00+00:00' WHERE id = ?",
                    (j1["id"],),
                )

            reclaimed = claim_next_job(worker_id="worker-c", db_path=db_path)
            self.assertIsNotNone(reclaimed)
            assert reclaimed is not None
            self.assertEqual(reclaimed["id"], j1["id"])
            self.assertEqual(reclaimed["claimed_by"], "worker-c")
            self.assertEqual(reclaimed["attempts"], 2)

    def test_complete_and_approve_advances_stage_and_promotes_published(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "queue.db"
            self._seed_queue_books(db_path)
            enqueue_eligible_jobs(db_path=db_path)

            with self.assertRaises(LookupError):
                complete_job(999999, db_path=db_path)

            j1 = claim_next_job(worker_id="editor-1", agent_role="book-edit", db_path=db_path)
            assert j1 is not None

            completed = complete_job(
                j1["id"],
                output_artifact_path="2-edit/alpha_rev.docx",
                summary="Revisão concluída",
                require_review=True,
                db_path=db_path,
            )
            self.assertEqual(completed["status"], "awaiting_review")
            self.assertIsNone(completed["lease_expires_at"])
            self.assertEqual(completed["output_artifact_path"], "2-edit/alpha_rev.docx")

            detail_101 = get_book_detail("101", db_path=db_path)
            assert detail_101 is not None
            stages_101 = {s["stage_key"]: s["status"] for s in detail_101["stages"]}
            self.assertEqual(stages_101["2_edit"], "waiting")

            approved = approve_job(j1["id"], db_path=db_path)
            self.assertEqual(approved["status"], "done")

            detail_101_after = get_book_detail("101", db_path=db_path)
            assert detail_101_after is not None
            stages_101_after = {s["stage_key"]: s["status"] for s in detail_101_after["stages"]}
            self.assertEqual(stages_101_after["2_edit"], "done")

            # Next stage 3_illustrate should now be queued automatically
            queued_after = list_agent_jobs(status="queued", db_path=db_path)
            next_101 = [j for j in queued_after if j["notion_code"] == "101"]
            self.assertEqual(len(next_101), 1)
            self.assertEqual(next_101[0]["stage_key"], "3_illustrate")
            self.assertEqual(next_101[0]["agent_role"], "book-production")

            # Approve 7_publish_concordia job -> promotes book 102 to published
            j2 = claim_next_job(worker_id="pub-1", agent_role="book-publish", db_path=db_path)
            assert j2 is not None
            complete_job(j2["id"], summary="Publicado", require_review=True, db_path=db_path)
            approve_job(j2["id"], db_path=db_path)

            detail_102 = get_book_detail("102", db_path=db_path)
            assert detail_102 is not None
            self.assertEqual(detail_102["is_published_concordia"], 1)
            self.assertEqual(detail_102["pipeline_status"], "published")
            self.assertEqual(detail_102["wave"], "done_concordia")

    def test_fail_job_retry_and_terminal_failed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "queue.db"
            self._seed_queue_books(db_path)
            enqueue_eligible_jobs(wave="wave_1", db_path=db_path)

            # Attempt 1 -> fail with retry=True, max_attempts=2 -> requeued
            j = claim_next_job(worker_id="w1", db_path=db_path)
            assert j is not None
            self.assertEqual(j["attempts"], 1)
            f1 = fail_job(j["id"], error_message="timeout 1", retry=True, max_attempts=2, db_path=db_path)
            self.assertEqual(f1["status"], "queued")
            self.assertEqual(f1["last_error"], "timeout 1")
            self.assertIsNone(f1["claimed_by"])
            self.assertIsNone(f1["lease_expires_at"])

            # Attempt 2 -> fail with retry=True, max_attempts=2 -> terminal failed
            j_again = claim_next_job(worker_id="w2", db_path=db_path)
            assert j_again is not None
            self.assertEqual(j_again["attempts"], 2)
            f2 = fail_job(
                j_again["id"],
                error_message="timeout 2",
                retry=True,
                max_attempts=2,
                db_path=db_path,
            )
            self.assertEqual(f2["status"], "failed")
            self.assertEqual(f2["last_error"], "timeout 2")
            self.assertIsNone(f2["claimed_by"])

    def test_scene_audits_storyboard_approval_and_rejection(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "queue.db"
            self._seed_queue_books(db_path)

            # 1. Auto-rejected scene -> status rejected_auto & requeues 3_illustrate
            r1 = record_scene_audit(
                book_slug="101-alpha",
                chapter="conto_01",
                scene_id="c01_s01_abertura",
                image_path="outputs/101-alpha/c01_s01.png",
                text_ref="texto_revisado.md#L10-L20",
                scene_text="Sai Weng na fronteira.",
                text_zone="top-left",
                gutter_safe_pct=10.0,
                sprites=[{"id": "sai_weng", "path": "sprites/sai_weng.png", "sha256": "abc", "status": "approved"}],
                auditor_model="gemini-2.5-pro",
                text_matches_scene=0.70,
                character_consistency=0.72,
                environment_prop_consistency=0.80,
                visual_artifacts=0.78,
                composite_score=0.74,
                passed=False,
                defects=["extra fingers", "wrong robe color"],
                db_path=db_path,
            )
            self.assertEqual(r1["status"], "rejected_auto")
            self.assertEqual(r1["attempts"], 1)

            jobs = list_agent_jobs(status="queued", db_path=db_path)
            ill_jobs = [j for j in jobs if j["stage_key"] == "3_illustrate" and j["book_id"] == r1["book_id"]]
            self.assertEqual(len(ill_jobs), 1)
            payload = json.loads(ill_jobs[0]["input_payload_json"])
            self.assertEqual(payload["defects"], ["extra fingers", "wrong robe color"])

            # 2. Passed scene -> awaiting_review; second scene also awaiting_review
            r1_pass = record_scene_audit(
                book_slug="101-alpha",
                chapter="conto_01",
                scene_id="c01_s01_abertura",
                composite_score=0.92,
                text_matches_scene=0.95,
                character_consistency=0.90,
                environment_prop_consistency=0.92,
                visual_artifacts=0.91,
                passed=True,
                defects=[],
                db_path=db_path,
            )
            self.assertEqual(r1_pass["status"], "awaiting_review")

            r2_pass = record_scene_audit(
                book_slug="101-alpha",
                chapter="conto_01",
                scene_id="c01_s02_fuga",
                composite_score=0.90,
                text_matches_scene=0.90,
                character_consistency=0.90,
                environment_prop_consistency=0.90,
                visual_artifacts=0.90,
                passed=True,
                defects=[],
                db_path=db_path,
            )
            self.assertEqual(r2_pass["status"], "awaiting_review")

            cards = list_storyboard_scenes(book_slug="101-alpha", db_path=db_path)
            self.assertEqual(len(cards), 2)

            # Approve first scene -> 4_layout NOT yet queued
            app1 = approve_scene_review(r1_pass["id"], reviewed_by="gabriel", db_path=db_path)
            self.assertEqual(app1["status"], "approved")
            self.assertFalse(app1["all_scenes_approved"])
            self.assertFalse(app1["layout_enqueued"])

            # Reject second scene -> status rejected_human & requeues 3_illustrate
            rej2 = reject_scene_review(
                r2_pass["id"],
                feedback="Cavalo sem sela",
                promote_to_rule=True,
                reviewed_by="gabriel",
                db_path=db_path,
            )
            self.assertEqual(rej2["status"], "rejected_human")
            self.assertEqual(rej2["promote_to_rule"], 1)
            self.assertEqual(rej2["human_feedback"], "Cavalo sem sela")

            # Now approve second scene -> all scenes approved -> 4_layout queued!
            app2 = approve_scene_review(r2_pass["id"], reviewed_by="gabriel", db_path=db_path)
            self.assertEqual(app2["status"], "approved")
            self.assertTrue(app2["all_scenes_approved"])
            self.assertTrue(app2["layout_enqueued"])

            queued = list_agent_jobs(status="queued", db_path=db_path)
            self.assertTrue(any(j["stage_key"] == "4_layout" and j["book_id"] == r1["book_id"] for j in queued))

    def test_supersede_older_queued_jobs_prevents_duplicates(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "queue.db"
            self._seed_queue_books(db_path)
            with connect_db(db_path) as conn:
                b101 = conn.execute("SELECT id FROM books WHERE notion_code = '101'").fetchone()["id"]
                conn.execute(
                    """
                    INSERT INTO agent_jobs (
                        book_id, stage_key, agent_role, status, priority_score, created_at, updated_at
                    ) VALUES (?, '1_draft', 'book-draft', 'queued', 90.0, '2026-01-01', '2026-01-01')
                    """,
                    (b101,),
                )
            enqueue_eligible_jobs(db_path=db_path)
            queued = list_agent_jobs(status="queued", db_path=db_path)
            b101_jobs = [j for j in queued if j["notion_code"] == "101"]
            self.assertEqual(len(b101_jobs), 1)
            self.assertEqual(b101_jobs[0]["stage_key"], "2_edit")


if __name__ == "__main__":
    unittest.main()
