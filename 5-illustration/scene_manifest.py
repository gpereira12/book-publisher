"""Deterministic scene manifest (scene.yaml) schema and sprite-lock validator."""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

REQUIRED_GUTTER_SAFE_PCT = 10.0


@dataclass(frozen=True)
class ManifestValidationResult:
    """Result of validating a scene.yaml manifest."""

    ok: bool
    manifest_path: Path
    scenes: list[dict[str, Any]] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)


def compute_sha256(file_path: Path) -> str:
    """Compute lowercase hex SHA-256 digest of a file."""
    digest = hashlib.sha256()
    with file_path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _resolve_asset_path(
    raw_path: str,
    *,
    manifest_dir: Path,
    book_dir: Path | None,
    repo_root: Path | None,
) -> Path | None:
    candidate = Path(raw_path)
    if candidate.is_absolute():
        return candidate if candidate.is_file() else None
    search_roots = [manifest_dir]
    if book_dir is not None:
        search_roots.append(book_dir)
    if repo_root is not None:
        search_roots.append(repo_root)
    search_roots.append(Path.cwd())
    for root in search_roots:
        resolved = (root / candidate).resolve()
        if resolved.is_file():
            return resolved
    return None


def _parse_line_range(raw_lines: Any) -> tuple[int, int] | None:
    if isinstance(raw_lines, list) and len(raw_lines) == 2:
        try:
            start, end = int(raw_lines[0]), int(raw_lines[1])
            return (start, end)
        except (TypeError, ValueError):
            return None
    if isinstance(raw_lines, str):
        m = re.fullmatch(r"L?(\d+)(?:-L?(\d+))?", raw_lines.strip())
        if m:
            start = int(m.group(1))
            end = int(m.group(2) or start)
            return (start, end)
    return None


def _validate_text_ref(
    text_ref: Any,
    *,
    scene_id: str,
    manifest_dir: Path,
    book_dir: Path | None,
    repo_root: Path | None,
) -> list[str]:
    errors: list[str] = []
    if not isinstance(text_ref, dict):
        return [f"[{scene_id}] text_ref must be a mapping with file and lines/anchor"]
    rel_file = str(text_ref.get("file", "")).strip()
    if not rel_file:
        return [f"[{scene_id}] text_ref.file is required"]

    resolved = _resolve_asset_path(
        rel_file, manifest_dir=manifest_dir, book_dir=book_dir, repo_root=repo_root
    )
    if resolved is None:
        return [f"[{scene_id}] text_ref.file not found: {rel_file}"]

    content_lines = resolved.read_text(encoding="utf-8").splitlines()
    anchor = str(text_ref.get("anchor", "")).strip()
    raw_lines = text_ref.get("lines")
    if not anchor and raw_lines is None:
        errors.append(f"[{scene_id}] text_ref requires anchor or lines")
        return errors

    if anchor:
        if not any(anchor in line for line in content_lines):
            errors.append(f"[{scene_id}] text_ref.anchor not found in {rel_file}: {anchor!r}")

    if raw_lines is not None:
        parsed = _parse_line_range(raw_lines)
        if parsed is None:
            errors.append(f"[{scene_id}] text_ref.lines invalid format: {raw_lines!r}")
        else:
            start, end = parsed
            if start < 1 or end < start or end > len(content_lines):
                errors.append(
                    f"[{scene_id}] text_ref.lines out of bounds ({start}-{end} vs {len(content_lines)} lines)"
                )
    return errors


def _validate_sprite_entry(
    entry: Any,
    *,
    scene_id: str,
    role: str,
    require_id: bool,
    manifest_dir: Path,
    book_dir: Path | None,
    repo_root: Path | None,
) -> list[str]:
    errors: list[str] = []
    if not isinstance(entry, dict):
        return [f"[{scene_id}] {role} entry must be a mapping"]

    label = role
    if require_id:
        sprite_id = str(entry.get("id", "")).strip()
        if not sprite_id:
            errors.append(f"[{scene_id}] {role}.id is required")
        else:
            label = f"{role}[{sprite_id}]"

    status = str(entry.get("status", "")).strip()
    if status != "approved":
        errors.append(f"[{scene_id}] {label} status must be 'approved' (got {status!r})")

    raw_path = str(entry.get("path", "")).strip()
    expected_sha = str(entry.get("sha256", "")).strip().lower()
    if not raw_path:
        errors.append(f"[{scene_id}] {label}.path is required")
        return errors
    if not expected_sha or len(expected_sha) != 64:
        errors.append(f"[{scene_id}] {label}.sha256 must be a 64-char hex digest")
        return errors

    resolved = _resolve_asset_path(
        raw_path, manifest_dir=manifest_dir, book_dir=book_dir, repo_root=repo_root
    )
    if resolved is None:
        errors.append(f"[{scene_id}] {label} file not found: {raw_path}")
        return errors

    actual_sha = compute_sha256(resolved)
    if actual_sha != expected_sha:
        errors.append(
            f"[{scene_id}] {label} sha256 mismatch for {raw_path}: "
            f"expected {expected_sha}, got {actual_sha}"
        )
    return errors


def validate_scene_dict(
    scene: Any,
    *,
    manifest_dir: Path,
    book_dir: Path | None = None,
    repo_root: Path | None = None,
) -> list[str]:
    """Validate a single scene manifest dictionary."""
    if not isinstance(scene, dict):
        return ["Scene entry must be a mapping"]

    scene_id = str(scene.get("scene_id", "")).strip()
    if not scene_id:
        return ["scene_id is required"]

    errors: list[str] = []
    errors.extend(
        _validate_text_ref(
            scene.get("text_ref"),
            scene_id=scene_id,
            manifest_dir=manifest_dir,
            book_dir=book_dir,
            repo_root=repo_root,
        )
    )
    errors.extend(
        _validate_sprite_entry(
            scene.get("location_sprite"),
            scene_id=scene_id,
            role="location_sprite",
            require_id=False,
            manifest_dir=manifest_dir,
            book_dir=book_dir,
            repo_root=repo_root,
        )
    )

    char_sprites = scene.get("character_sprites")
    if not isinstance(char_sprites, list):
        errors.append(f"[{scene_id}] character_sprites must be a list")
    else:
        for item in char_sprites:
            errors.extend(
                _validate_sprite_entry(
                    item,
                    scene_id=scene_id,
                    role="character_sprites",
                    require_id=True,
                    manifest_dir=manifest_dir,
                    book_dir=book_dir,
                    repo_root=repo_root,
                )
            )

    prop_sprites = scene.get("prop_sprites")
    if not isinstance(prop_sprites, list):
        errors.append(f"[{scene_id}] prop_sprites must be a list")
    else:
        for item in prop_sprites:
            errors.extend(
                _validate_sprite_entry(
                    item,
                    scene_id=scene_id,
                    role="prop_sprites",
                    require_id=True,
                    manifest_dir=manifest_dir,
                    book_dir=book_dir,
                    repo_root=repo_root,
                )
            )

    text_zone = scene.get("text_zone")
    if not text_zone or (isinstance(text_zone, str) and not text_zone.strip()):
        errors.append(f"[{scene_id}] text_zone is required")

    gutter = scene.get("gutter_safe_pct")
    try:
        gutter_val = float(gutter)
    except (TypeError, ValueError):
        errors.append(f"[{scene_id}] gutter_safe_pct must be numeric (expected {REQUIRED_GUTTER_SAFE_PCT})")
    else:
        if gutter_val < REQUIRED_GUTTER_SAFE_PCT:
            errors.append(
                f"[{scene_id}] gutter_safe_pct={gutter_val} is below minimum {REQUIRED_GUTTER_SAFE_PCT}"
            )

    return errors


def validate_manifest_file(
    manifest_path: Path,
    *,
    book_dir: Path | None = None,
    repo_root: Path | None = None,
) -> ManifestValidationResult:
    """Load and strictly validate a scene.yaml manifest file."""
    resolved_manifest = manifest_path.resolve()
    if not resolved_manifest.is_file():
        return ManifestValidationResult(
            ok=False,
            manifest_path=resolved_manifest,
            errors=[f"Manifest not found: {resolved_manifest}"],
        )

    data = yaml.safe_load(resolved_manifest.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        return ManifestValidationResult(
            ok=False,
            manifest_path=resolved_manifest,
            errors=["Manifest root must be a YAML mapping"],
        )

    if "scenes" in data:
        raw_scenes = data["scenes"]
        if not isinstance(raw_scenes, list) or not raw_scenes:
            return ManifestValidationResult(
                ok=False,
                manifest_path=resolved_manifest,
                errors=["Manifest 'scenes' must be a non-empty list"],
            )
        scenes = raw_scenes
    else:
        scenes = [data]

    if repo_root is None and book_dir is not None:
        repo_root = book_dir.resolve().parent.parent

    errors: list[str] = []
    for scene in scenes:
        errors.extend(
            validate_scene_dict(
                scene,
                manifest_dir=resolved_manifest.parent,
                book_dir=book_dir,
                repo_root=repo_root,
            )
        )

    return ManifestValidationResult(
        ok=len(errors) == 0,
        manifest_path=resolved_manifest,
        scenes=scenes,
        errors=errors,
    )


def validate_book_manifests(
    book_dir: Path,
    *,
    chapter: int | None = None,
    repo_root: Path | None = None,
) -> list[ManifestValidationResult]:
    """Discover and validate all scene.yaml files under book_dir/scenes/."""
    scenes_root = book_dir / "scenes"
    if not scenes_root.is_dir():
        return [
            ManifestValidationResult(
                ok=False,
                manifest_path=scenes_root / "scene.yaml",
                errors=[f"Scenes directory not found: {scenes_root}"],
            )
        ]

    if chapter is not None:
        manifests = [scenes_root / f"conto_{chapter:02d}" / "scene.yaml"]
    else:
        manifests = sorted(scenes_root.glob("**/scene.yaml"))

    if not manifests:
        return [
            ManifestValidationResult(
                ok=False,
                manifest_path=scenes_root / "scene.yaml",
                errors=[f"No scene.yaml manifests found under {scenes_root}"],
            )
        ]

    return [
        validate_manifest_file(m, book_dir=book_dir, repo_root=repo_root)
        for m in manifests
    ]


def require_valid_manifest_for_scene(
    manifest_path: Path,
    scene_id: str | None = None,
    *,
    book_dir: Path | None = None,
    repo_root: Path | None = None,
) -> dict[str, Any]:
    """Pre-generation sprite lock hook: abort with exit code 2 if invalid."""
    result = validate_manifest_file(manifest_path, book_dir=book_dir, repo_root=repo_root)
    if not result.ok:
        for err in result.errors:
            print(f"[SPRITE LOCK ABORT] {err}")
        raise SystemExit(2)

    if scene_id is not None:
        for scene in result.scenes:
            if scene.get("scene_id") == scene_id:
                return scene
        print(f"[SPRITE LOCK ABORT] scene_id {scene_id!r} not found in {manifest_path}")
        raise SystemExit(2)

    return result.scenes[0]
