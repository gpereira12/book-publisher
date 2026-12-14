"""Independent VLM Visual Continuity Gate for illustrated scenes."""

from __future__ import annotations

import json
import os
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

from PIL import Image

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from shared.editorial_queue_db import record_scene_audit  # noqa: E402
from scene_manifest import _parse_line_range, _resolve_asset_path, validate_book_manifests  # noqa: E402

DEFAULT_AUDITOR_MODEL = "gemini-2.5-pro"
MIN_VISUAL_ARTIFACTS_SCORE = 0.80
MIN_CRITICAL_DIMENSION_SCORE = 0.75


@dataclass(frozen=True)
class VisualAuditResult:
    """Structured VLM audit verdict for a single illustrated scene."""

    scene_id: str
    text_matches_scene: float
    character_consistency: float
    environment_prop_consistency: float
    visual_artifacts: float
    composite_score: float
    passed: bool
    defects: list[str] = field(default_factory=list)
    auditor_model: str = DEFAULT_AUDITOR_MODEL


class VisualAuditProvider(Protocol):
    """Injectable multimodal VLM auditor interface."""

    model_name: str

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
    ) -> dict[str, Any]: ...


class GeminiVisualAuditProvider:
    """Real VLM auditor using Gemini (distinct model from Nano Banana 3 generator)."""

    def __init__(self, model_name: str = DEFAULT_AUDITOR_MODEL) -> None:
        self.model_name = model_name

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
        if not os.environ.get("GEMINI_API_KEY"):
            raise RuntimeError("GEMINI_API_KEY is required for GeminiVisualAuditProvider")

        from google import genai
        from google.genai import types

        prompt = (
            f"You are an independent multimodal editorial continuity auditor.\n"
            f"Scene ID: {scene_id}\n"
            f"Reserved text_zone: {text_zone} | Gutter safe margin: {gutter_safe_pct}%\n"
            f"Story text:\n{scene_text}\n\n"
            "Compare the FINAL generated illustration against the approved location sprite, "
            "character sprites, prop sprites, and story text. Return STRICT JSON only with keys:\n"
            "- text_matches_scene (float 0..1)\n"
            "- character_consistency (float 0..1)\n"
            "- environment_prop_consistency (float 0..1)\n"
            "- visual_artifacts (float 0..1, 1.0 = no artifacts/extra limbs/text)\n"
            "- composite_score (float 0..1)\n"
            "- defects (array of concise defect strings, empty if none)\n"
        )
        contents: list[Any] = [prompt]
        for img_path in [location_sprite, *character_sprites, *prop_sprites, generated_image]:
            contents.append(Image.open(img_path))

        client = genai.Client()
        response = client.models.generate_content(
            model=self.model_name,
            contents=contents,
            config=types.GenerateContentConfig(
                response_mime_type="application/json",
                temperature=0.1,
            ),
        )
        raw_text = (response.text or "{}").strip()
        return json.loads(raw_text)


def evaluate_audit_payload(
    scene_id: str,
    payload: dict[str, Any],
    *,
    min_score: float = 0.85,
    auditor_model: str = DEFAULT_AUDITOR_MODEL,
) -> VisualAuditResult:
    """Validate VLM JSON payload and enforce continuity thresholds."""
    t_score = float(payload["text_matches_scene"])
    c_score = float(payload["character_consistency"])
    e_score = float(payload["environment_prop_consistency"])
    v_score = float(payload["visual_artifacts"])
    composite = float(payload["composite_score"])
    raw_defects = payload.get("defects", [])
    if not isinstance(raw_defects, list):
        raise ValueError("VLM payload 'defects' must be a list")
    defects = [str(d) for d in raw_defects]

    dims = (t_score, c_score, e_score, v_score)
    passed = (
        composite >= float(min_score)
        and v_score >= MIN_VISUAL_ARTIFACTS_SCORE
        and min(dims) >= MIN_CRITICAL_DIMENSION_SCORE
    )
    return VisualAuditResult(
        scene_id=scene_id,
        text_matches_scene=t_score,
        character_consistency=c_score,
        environment_prop_consistency=e_score,
        visual_artifacts=v_score,
        composite_score=composite,
        passed=passed,
        defects=defects,
        auditor_model=auditor_model,
    )


def _extract_scene_text(
    scene: dict[str, Any],
    *,
    manifest_dir: Path,
    book_dir: Path,
    repo_root: Path,
) -> str:
    text_ref = scene.get("text_ref") or {}
    rel_file = str(text_ref.get("file", ""))
    resolved = _resolve_asset_path(
        rel_file, manifest_dir=manifest_dir, book_dir=book_dir, repo_root=repo_root
    )
    if resolved is None:
        return ""
    lines = resolved.read_text(encoding="utf-8").splitlines()
    parsed = _parse_line_range(text_ref.get("lines"))
    if parsed is not None:
        start, end = parsed
        return "\n".join(lines[max(0, start - 1) : end]).strip()
    return "\n".join(lines[:40]).strip()


def audit_scene(
    scene: dict[str, Any],
    *,
    book_slug: str,
    chapter: str,
    manifest_path: Path,
    book_dir: Path,
    provider: VisualAuditProvider,
    min_score: float = 0.85,
    db_path: Path | None = None,
    repo_root: Path | None = None,
) -> dict[str, Any]:
    """Run VLM audit for a single scene and persist verdict to editorial_queue.db."""
    root = repo_root or book_dir.resolve().parent.parent
    manifest_dir = manifest_path.resolve().parent
    scene_id = str(scene["scene_id"])

    loc_path = _resolve_asset_path(
        str(scene["location_sprite"]["path"]),
        manifest_dir=manifest_dir,
        book_dir=book_dir,
        repo_root=root,
    )
    char_paths = [
        p
        for p in (
            _resolve_asset_path(
                str(c["path"]), manifest_dir=manifest_dir, book_dir=book_dir, repo_root=root
            )
            for c in scene.get("character_sprites", [])
        )
        if p is not None
    ]
    prop_paths = [
        p
        for p in (
            _resolve_asset_path(
                str(pr["path"]), manifest_dir=manifest_dir, book_dir=book_dir, repo_root=root
            )
            for pr in scene.get("prop_sprites", [])
        )
        if p is not None
    ]
    gen_raw = str(scene.get("image_path", ""))
    gen_path = _resolve_asset_path(
        gen_raw, manifest_dir=manifest_dir, book_dir=book_dir, repo_root=root
    )
    if loc_path is None or gen_path is None:
        raise FileNotFoundError(
            f"[{scene_id}] Missing location_sprite ({loc_path}) or image_path ({gen_raw})"
        )

    scene_text = _extract_scene_text(
        scene, manifest_dir=manifest_dir, book_dir=book_dir, repo_root=root
    )
    text_ref_str = f"{scene['text_ref']['file']}#{scene['text_ref'].get('lines', scene['text_ref'].get('anchor', ''))}"

    payload = provider.evaluate(
        scene_id=scene_id,
        scene_text=scene_text,
        location_sprite=loc_path,
        character_sprites=char_paths,
        prop_sprites=prop_paths,
        generated_image=gen_path,
        text_zone=str(scene.get("text_zone", "")),
        gutter_safe_pct=float(scene.get("gutter_safe_pct", 10.0)),
    )
    result = evaluate_audit_payload(
        scene_id,
        payload,
        min_score=min_score,
        auditor_model=getattr(provider, "model_name", DEFAULT_AUDITOR_MODEL),
    )

    sprites_meta = [
        {"role": "location", **scene["location_sprite"]},
        *[{"role": "character", **c} for c in scene.get("character_sprites", [])],
        *[{"role": "prop", **pr} for pr in scene.get("prop_sprites", [])],
    ]
    db_row = record_scene_audit(
        book_slug=book_slug,
        chapter=chapter,
        scene_id=scene_id,
        manifest_path=str(manifest_path),
        image_path=str(gen_raw),
        text_ref=text_ref_str,
        scene_text=scene_text,
        text_zone=str(scene.get("text_zone", "")),
        gutter_safe_pct=float(scene.get("gutter_safe_pct", 10.0)),
        sprites=sprites_meta,
        auditor_model=result.auditor_model,
        text_matches_scene=result.text_matches_scene,
        character_consistency=result.character_consistency,
        environment_prop_consistency=result.environment_prop_consistency,
        visual_artifacts=result.visual_artifacts,
        composite_score=result.composite_score,
        passed=result.passed,
        defects=result.defects,
        db_path=db_path,
    )
    return {"result": result, "db_row": db_row}


def audit_book_scenes(
    book_dir: Path,
    *,
    chapter: int | None = None,
    min_score: float = 0.85,
    provider: VisualAuditProvider | None = None,
    db_path: Path | None = None,
    repo_root: Path | None = None,
) -> list[dict[str, Any]]:
    """Run VLM visual continuity audit for all manifest scenes in a book."""
    active_provider = provider or GeminiVisualAuditProvider()
    results = validate_book_manifests(book_dir, chapter=chapter, repo_root=repo_root)
    outcomes: list[dict[str, Any]] = []
    for res in results:
        if not res.ok:
            raise ValueError(f"Invalid manifest {res.manifest_path}: {res.errors}")
        chap_name = res.manifest_path.parent.name
        for scene in res.scenes:
            outcomes.append(
                audit_scene(
                    scene,
                    book_slug=book_dir.name,
                    chapter=chap_name,
                    manifest_path=res.manifest_path,
                    book_dir=book_dir,
                    provider=active_provider,
                    min_score=min_score,
                    db_path=db_path,
                    repo_root=repo_root,
                )
            )
    return outcomes
