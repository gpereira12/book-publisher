"""Unit tests for deterministic scene_manifest.py and sprite lock."""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
ILLUST_DIR = REPO_ROOT / "5-illustration"
if str(ILLUST_DIR) not in sys.path:
    sys.path.insert(0, str(ILLUST_DIR))

from scene_manifest import (  # noqa: E402
    compute_sha256,
    require_valid_manifest_for_scene,
    validate_book_manifests,
    validate_manifest_file,
)


def _create_fixture_book(root: Path, *, sprite_status: str = "approved", bad_sha: bool = False) -> tuple[Path, Path]:
    book_dir = root / "inputs" / "demo_book"
    scenes_dir = book_dir / "scenes" / "conto_01"
    sprites_dir = root / "sprites"
    scenes_dir.mkdir(parents=True)
    sprites_dir.mkdir(parents=True)

    (book_dir / "texto_revisado.md").write_text(
        "# Conto 1\nLinha dois da cena.\nLinha tres da cena.\n",
        encoding="utf-8",
    )
    loc_file = sprites_dir / "loc.png"
    char_file = sprites_dir / "char.png"
    prop_file = sprites_dir / "prop.png"
    loc_file.write_bytes(b"loc-bytes")
    char_file.write_bytes(b"char-bytes")
    prop_file.write_bytes(b"prop-bytes")

    loc_sha = "0" * 64 if bad_sha else compute_sha256(loc_file)

    manifest = {
        "scene_id": "c01_s01",
        "text_ref": {"file": "texto_revisado.md", "anchor": "# Conto 1", "lines": [1, 3]},
        "location_sprite": {
            "path": str(loc_file),
            "sha256": loc_sha,
            "status": sprite_status,
        },
        "character_sprites": [
            {"id": "hero", "path": str(char_file), "sha256": compute_sha256(char_file), "status": "approved"}
        ],
        "prop_sprites": [
            {"id": "lantern", "path": str(prop_file), "sha256": compute_sha256(prop_file), "status": "approved"}
        ],
        "text_zone": "upper_sky",
        "gutter_safe_pct": 10,
    }
    manifest_path = scenes_dir / "scene.yaml"
    manifest_path.write_text(yaml.safe_dump(manifest, sort_keys=False), encoding="utf-8")
    return book_dir, manifest_path


class SceneManifestTests(unittest.TestCase):
    def test_valid_manifest_passes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            book_dir, manifest_path = _create_fixture_book(Path(tmp))
            res = validate_manifest_file(manifest_path, book_dir=book_dir)
            self.assertTrue(res.ok, res.errors)
            scene = require_valid_manifest_for_scene(manifest_path, "c01_s01", book_dir=book_dir)
            self.assertEqual(scene["scene_id"], "c01_s01")

    def test_sha_mismatch_aborts_exit_2(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            book_dir, manifest_path = _create_fixture_book(Path(tmp), bad_sha=True)
            res = validate_manifest_file(manifest_path, book_dir=book_dir)
            self.assertFalse(res.ok)
            self.assertTrue(any("sha256 mismatch" in e for e in res.errors))
            with self.assertRaises(SystemExit) as ctx:
                require_valid_manifest_for_scene(manifest_path, "c01_s01", book_dir=book_dir)
            self.assertEqual(ctx.exception.code, 2)

    def test_unapproved_sprite_aborts_exit_2(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            book_dir, manifest_path = _create_fixture_book(Path(tmp), sprite_status="draft")
            with self.assertRaises(SystemExit) as ctx:
                require_valid_manifest_for_scene(manifest_path, "c01_s01", book_dir=book_dir)
            self.assertEqual(ctx.exception.code, 2)

    def test_missing_sprite_and_invalid_gutter_fail(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            book_dir, manifest_path = _create_fixture_book(root)
            (root / "sprites" / "char.png").unlink()
            data = yaml.safe_load(manifest_path.read_text(encoding="utf-8"))
            data["gutter_safe_pct"] = 5
            manifest_path.write_text(yaml.safe_dump(data), encoding="utf-8")

            res = validate_manifest_file(manifest_path, book_dir=book_dir)
            self.assertFalse(res.ok)
            self.assertTrue(any("file not found" in e for e in res.errors))
            self.assertTrue(any("gutter_safe_pct" in e for e in res.errors))

    def test_pilot_cronicas_conto_01_manifest_validates(self) -> None:
        book_dir = REPO_ROOT / "inputs" / "cronicas_chinesas_para_pequenos_guerreiros"
        results = validate_book_manifests(book_dir, chapter=1, repo_root=REPO_ROOT)
        self.assertEqual(len(results), 1)
        self.assertTrue(results[0].ok, results[0].errors)
        self.assertEqual(len(results[0].scenes), 7)


if __name__ == "__main__":
    unittest.main()
