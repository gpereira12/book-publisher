"""Unit tests for independent VLM Visual Continuity Gate."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any

import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
ILLUST_DIR = REPO_ROOT / "5-illustration"
for p in (REPO_ROOT, ILLUST_DIR):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

from scene_manifest import compute_sha256  # noqa: E402
from shared.editorial_queue_db import connect_db, list_agent_jobs  # noqa: E402
from visual_continuity_gate import (  # noqa: E402
    DEFAULT_AUDITOR_MODEL,
    audit_book_scenes,
    evaluate_audit_payload,
)


class FakeVisualAuditProvider:
    def __init__(self, responses: list[dict[str, Any]], model_name: str = "fake-vlm-auditor") -> None:
        self.responses = list(responses)
        self.model_name = model_name
        self.calls: int = 0

    def evaluate(
        self,
        *,
        scene_id: str,
        scene_text: str,
        location_sprite: Path,
        character_sprites: list[Path],
        prop_sprites: list[Path],
        generated_image: Path,
        text_zone: str,
        gutter_safe_pct: float,
    ) -> dict[str, Any]:
        idx = min(self.calls, len(self.responses) - 1)
        self.calls += 1
        return self.responses[idx]


def _setup_book(root: Path) -> Path:
    book_dir = root / "inputs" / "demo_book"
    scenes_dir = book_dir / "scenes" / "conto_01"
    assets_dir = root / "assets"
    scenes_dir.mkdir(parents=True)
    assets_dir.mkdir(parents=True)

    (book_dir / "texto_revisado.md").write_text(
        "# Conto 1\nSai Weng observa o horizonte.\n",
        encoding="utf-8",
    )
    loc = assets_dir / "loc.png"
    char = assets_dir / "char.png"
    gen = assets_dir / "c01_s01.png"
    loc.write_bytes(b"loc")
    char.write_bytes(b"char")
    gen.write_bytes(b"gen")

    manifest = {
        "book_slug": "demo_book",
        "chapter": "conto_01",
        "scenes": [
            {
                "scene_id": "c01_s01",
                "text_ref": {"file": "texto_revisado.md", "anchor": "# Conto 1", "lines": [1, 2]},
                "location_sprite": {"path": str(loc), "sha256": compute_sha256(loc), "status": "approved"},
                "character_sprites": [
                    {"id": "sai_weng", "path": str(char), "sha256": compute_sha256(char), "status": "approved"}
                ],
                "prop_sprites": [],
                "text_zone": "upper_sky",
                "gutter_safe_pct": 10,
                "image_path": str(gen),
            }
        ],
    }
    (scenes_dir / "scene.yaml").write_text(yaml.safe_dump(manifest, sort_keys=False), encoding="utf-8")
    return book_dir


class VisualContinuityGateTests(unittest.TestCase):
    def test_auditor_model_is_distinct_from_generator(self) -> None:
        self.assertNotEqual(DEFAULT_AUDITOR_MODEL, "gemini-nano-banana-3")

    def test_threshold_rules(self) -> None:
        ok = evaluate_audit_payload(
            "s1",
            {
                "text_matches_scene": 0.90,
                "character_consistency": 0.88,
                "environment_prop_consistency": 0.86,
                "visual_artifacts": 0.85,
                "composite_score": 0.87,
                "defects": [],
            },
        )
        self.assertTrue(ok.passed)

        # visual_artifacts < 0.80 must fail even if composite >= 0.85
        bad_artifacts = evaluate_audit_payload(
            "s1",
            {
                "text_matches_scene": 0.95,
                "character_consistency": 0.95,
                "environment_prop_consistency": 0.95,
                "visual_artifacts": 0.78,
                "composite_score": 0.90,
                "defects": ["extra hand"],
            },
        )
        self.assertFalse(bad_artifacts.passed)

        # critical dimension < 0.75 must fail
        bad_dim = evaluate_audit_payload(
            "s1",
            {
                "text_matches_scene": 0.70,
                "character_consistency": 0.95,
                "environment_prop_consistency": 0.95,
                "visual_artifacts": 0.95,
                "composite_score": 0.89,
                "defects": ["missing horse"],
            },
        )
        self.assertFalse(bad_dim.passed)

    def test_audit_pass_and_auto_reject_retries(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db_path = root / "queue.db"
            book_dir = _setup_book(root)

            reject_payload = {
                "text_matches_scene": 0.80,
                "character_consistency": 0.70,
                "environment_prop_consistency": 0.85,
                "visual_artifacts": 0.82,
                "composite_score": 0.79,
                "defects": ["character robe color mismatch"],
            }
            pass_payload = {
                "text_matches_scene": 0.92,
                "character_consistency": 0.90,
                "environment_prop_consistency": 0.88,
                "visual_artifacts": 0.91,
                "composite_score": 0.90,
                "defects": [],
            }

            # Attempt 1: fail -> rejected_auto & 3_illustrate queued
            provider_fail = FakeVisualAuditProvider([reject_payload])
            out1 = audit_book_scenes(
                book_dir, provider=provider_fail, db_path=db_path, repo_root=root
            )
            self.assertFalse(out1[0]["result"].passed)
            self.assertEqual(out1[0]["db_row"]["status"], "rejected_auto")
            self.assertEqual(out1[0]["db_row"]["attempts"], 1)

            queued = list_agent_jobs(status="queued", db_path=db_path)
            self.assertEqual(len(queued), 1)
            self.assertEqual(queued[0]["stage_key"], "3_illustrate")
            payload_json = json.loads(queued[0]["input_payload_json"])
            self.assertEqual(payload_json["defects"], ["character robe color mismatch"])

            # Attempt 2: fail -> attempts=2, still queued
            out2 = audit_book_scenes(
                book_dir, provider=provider_fail, db_path=db_path, repo_root=root
            )
            self.assertEqual(out2[0]["db_row"]["attempts"], 2)

            # Attempt 3: fail -> hits max_attempts=3, job marked failed
            out3 = audit_book_scenes(
                book_dir, provider=provider_fail, db_path=db_path, repo_root=root
            )
            self.assertEqual(out3[0]["db_row"]["attempts"], 3)
            with connect_db(db_path) as conn:
                job = conn.execute("SELECT status FROM agent_jobs WHERE stage_key = '3_illustrate'").fetchone()
            self.assertEqual(job["status"], "failed")

            # Passing audit promotes to awaiting_review
            provider_pass = FakeVisualAuditProvider([pass_payload])
            out_pass = audit_book_scenes(
                book_dir, provider=provider_pass, db_path=db_path, repo_root=root
            )
            self.assertTrue(out_pass[0]["result"].passed)
            self.assertEqual(out_pass[0]["db_row"]["status"], "awaiting_review")


if __name__ == "__main__":
    unittest.main()
