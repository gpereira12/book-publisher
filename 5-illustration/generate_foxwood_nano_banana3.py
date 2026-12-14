#!/usr/bin/env python3
"""Generate Foxwood-style (100% human) book illustrations using Gemini Nano Banana 3."""

from __future__ import annotations

import argparse
import io
import os
import time
from pathlib import Path
from typing import Any

import yaml
from PIL import Image, ImageDraw, ImageFont, ImageOps

from scene_manifest import require_valid_manifest_for_scene

MODEL_ID = "gemini-nano-banana-3"
DEFAULT_PLAN_PATH = Path(
    "inputs/cronicas_chinesas_para_pequenos_guerreiros/plano_ilustracoes.yaml"
)
DEFAULT_STYLE_REF = Path(
    "outputs/cronicas_chinesas_para_pequenos_guerreiros/style_tests/teste_B_foxwood_humanos.png"
)

TARGET_SIZES: dict[str, tuple[int, int]] = {
    "abertura": (1547, 2197),
    "spread": (3024, 2197),
}
ASPECT_RATIOS: dict[str, str] = {
    "abertura": "3:4",
    "spread": "4:3",
}

FOXWOOD_STYLE_BLOCK = (
    "STYLE & MEDIUM (MANDATORY): Children's picture-book illustration in the exact "
    "ink-and-watercolor style of Foxwood Tales (Cynthia & Brian Paterson), matching the "
    "first reference image's delicate sepia pen-and-ink linework, luminous transparent "
    "watercolor washes on subtly textured warm paper, cozy pastoral palette (honey gold, "
    "sage moss, soft sky blue, warm ochre, dusty terracotta), and intricate botanical "
    "and architectural details (wild grasses, stone lanterns, weathered wood, terracotta "
    "roof tiles). "
    "CRITICAL CHARACTER RULE: Keep all characters 100% realistic/storybook HUMAN beings "
    "(NO anthropomorphic animals, NO animals wearing clothes, NO cartoon animals). "
    "COMPOSITION & PRINT RULES: Full-bleed edge-to-edge artwork. NO text, NO letters, "
    "NO words, NO Chinese calligraphy, NO borders, NO frames, NO split-page seam line."
)

CINEMATIC_ENRICHMENT: dict[str, str] = {
    "c01_s01_abertura": (
        "CINEMATOGRAPHY: Vertical 3:4 medium-wide eye-level opening shot (50mm lens feel). "
        "Elderly wise human master Sai Weng (kind weathered face, grey topknot, short grey beard, "
        "simple warm ochre/sand linen robe tied with a sash) stands serenely beside his dark "
        "muscular wind-horse, gently resting one hand on the horse's neck. Behind them is his "
        "modest stone-and-timber Chinese frontier cottage with terracotta tiles, potted herbs, "
        "stone lanterns, and wild frontier grasses. In the far background, the ancient Great Wall "
        "winds across gentle golden-sage hills toward open desert plains. Warm morning breeze "
        "gently lifts the hem of his robe and the horse's mane. Keep the upper third (soft airy "
        "watercolor sky) and bottom-right ground calm and uncluttered for book typography."
    ),
    "c01_s02_perda_retorno": (
        "CINEMATOGRAPHY: Wide 4:3 panoramic two-page spread (35mm lens feel) reading left-to-right. "
        "On the LEFT page area: Sai Weng's open wooden stable gate and empty dusty trail leading "
        "toward misty frontier hills, with a few wild grasses swaying. On the RIGHT page area: "
        "the exact same dark wind-horse gallops back down the trail kicking up soft sunlit dust, "
        "accompanied by a graceful white mare running beside him; near the right-side village "
        "cottages, amazed human villagers in simple rustic tunics point and react with wonder, "
        "while calm Sai Weng watches from near his cottage porch. "
        "GUTTER SAFETY: Keep the vertical center 10% gutter strip free of faces, heads, hands, "
        "or key focal bodies (bridge left and right with open dusty trail and mist). "
        "TEXT ZONE: Keep the upper sky continuous, airy, and low-detail, and keep outer-edge "
        "margins calm for typography."
    ),
    "c01_s03_queda": (
        "CINEMATOGRAPHY: Wide 4:3 dynamic action spread with strong diagonal motion. "
        "On the LEFT-CENTER/LEFT page: the white mare rears high in panic in a rocky grassy "
        "meadow, throwing Sai Weng's teenage human son (simple moss-green/earth tunic, dark "
        "topknot) onto the ground near scattered stones, clutching his injured leg. "
        "On the RIGHT page: elderly Sai Weng rushes forward with gentle, restrained concern "
        "to help his fallen son, while a small group of shocked human villagers watch from a "
        "respectful distance near wooden fences. Dynamic wind moves tall grasses and robes. "
        "GUTTER SAFETY: Do NOT place any face, head, horse head, or hands inside the middle 10% "
        "vertical gutter strip. "
        "TEXT ZONE: Reserve a soft misty sky wash in the upper left and calm low-detail ground "
        "in the lower right corner for typography."
    ),
    "c01_s04_guerra": (
        "CINEMATOGRAPHY: Wide 4:3 emotional resolution spread, golden late-afternoon light. "
        "In the DISTANT BACKGROUND (left-to-center upper ridge near the Great Wall): a column of "
        "young soldiers marches away under fluttering war banners and war drums along the mountain "
        "road. In the FOREGROUND (right page, warm sunlit terraced field): Sai Weng and his "
        "teenage son (leaning slightly on a simple wooden crutch/staff with a bandaged/limping "
        "leg, wearing the same rustic tunic and dark topknot) work peacefully together tending "
        "golden-green crops in quiet serenity, surrounded by wildflowers and stone walls. "
        "GUTTER SAFETY: Keep the middle 10% vertical gutter clear of faces, heads, and hands. "
        "TEXT ZONE: Keep the expansive watercolor sky above the distant march and the pale "
        "ground near the outer edges calm and uncluttered for typography."
    ),
}


def load_plan(plan_path: Path) -> dict[str, Any]:
    """Load the YAML illustration plan."""
    with plan_path.open("r", encoding="utf-8") as fh:
        return yaml.safe_load(fh)


def get_chapter_scenes(plan: dict[str, Any], chapter_order: int) -> list[dict[str, Any]]:
    """Return scenes for the requested chapter order."""
    for cap in plan.get("capitulos", []):
        if cap.get("ordem") == chapter_order:
            return cap.get("cenas", [])
    raise ValueError(f"Chapter {chapter_order} not found in plan.")


def build_reference_roles(anchor_names: list[str], characters: str) -> str:
    """Build explicit Image 1..N role labels per Nano Banana 3 prompting guide."""
    if not anchor_names:
        return ""
    lines = ["REFERENCE ROLES (follow strictly):"]
    lines.append(
        "- Image 1: Global Foxwood visual style, delicate sepia pen-and-ink linework, "
        "transparent watercolor washes, and warm pastoral palette ONLY "
        "(do NOT copy Image 1's layout, pose, or buildings)."
    )
    if len(anchor_names) >= 2:
        char_note = f" for {characters}" if characters else ""
        lines.append(
            f"- Image 2 ({anchor_names[1]}): Character likeness, face, hairstyle, "
            f"and outfit continuity{char_note}, plus architectural consistency."
        )
    for idx, name in enumerate(anchor_names[2:], start=3):
        lines.append(
            f"- Image {idx} ({name}): Secondary character/prop and environment continuity."
        )
    return "\n".join(lines)


def build_prompt(scene: dict[str, Any], anchor_names: list[str] | None = None) -> str:
    """Build a narrative Nano Banana 3 prompt following Google Cloud's official guide."""
    scene_id = scene["id"]
    tipo = scene["tipo"]
    desc = scene.get("descricao", "")
    ancora = scene.get("ancora_textual", "")
    zona = scene.get("zona_texto", "")
    personagens = ", ".join(scene.get("personagens", []))
    continuidade = ", ".join(scene.get("elementos_continuidade", []))

    framing = (
        "Vertical 3:4 medium-wide opening shot (50mm natural lens feel)"
        if tipo == "abertura"
        else "Wide 4:3 panoramic two-page spread (35mm lens feel) reading left-to-right"
    )

    narrative_parts = [
        f"Create a full-bleed children's picture-book illustration ({framing}) for scene {scene_id}.",
        f"SCENE & ACTION: {desc}",
    ]
    if personagens:
        narrative_parts.append(
            f"SUBJECTS (100% realistic/storybook HUMAN beings, consistent with references): {personagens}."
        )
    if continuidade:
        narrative_parts.append(f"SETTING & CONTINUITY DETAILS: {continuidade}.")
    if ancora:
        narrative_parts.append(f"EMOTIONAL BEAT (mood only, do not render text): {ancora}")
    if scene_id in CINEMATIC_ENRICHMENT:
        narrative_parts.append(CINEMATIC_ENRICHMENT[scene_id])

    # Positive framing for typography zones & spread center gutter
    if zona:
        narrative_parts.append(
            f"COMPOSITION & TEXT SPACE: Keep an open, airy, low-detail transparent watercolor wash "
            f"across {zona} so book typography sits cleanly."
        )
    if tipo == "spread":
        narrative_parts.append(
            "GUTTER SAFETY: Bridge the middle 10% vertical center strip cleanly with continuous ground, "
            "path, water, or sky only, keeping all faces, heads, hands, and key focal objects well clear "
            "of the center fold."
        )

    roles_block = build_reference_roles(anchor_names or [], personagens)
    if roles_block:
        narrative_parts.append(roles_block)

    narrative_parts.append(FOXWOOD_STYLE_BLOCK)
    narrative_parts.append(
        "TARGETED EXCLUSIONS: Avoid any text, letters, words, Chinese calligraphy, page numbers, "
        "borders, frames, split-page seam lines, or anthropomorphic animals."
    )
    return "\n\n".join(narrative_parts)


def build_edit_prompt(
    change: str,
    target: str,
    details: str,
    keep_clause: str,
) -> str:
    """Build a Nano Banana 3 surgical edit prompt: [Change] + [Target] + [Details] + [Keep clause]."""
    return (
        f"{change} {target} {details}. "
        f"Keep {keep_clause} completely identical. Change nothing else."
    )


def select_anchors(
    scene_id: str,
    chapter_scenes: list[dict[str, Any]],
    out_dir: Path,
    style_ref: Path,
) -> list[Path]:
    """Select ordered reference image paths: global style first, then chapter anchors."""
    anchors: list[Path] = [style_ref]
    custom_map: dict[str, list[str]] = {
        "c01_s01_abertura": [],
        "c01_s02_perda_retorno": ["c01_s01_abertura"],
        "c01_s03_queda": ["c01_s01_abertura", "c01_s02_perda_retorno"],
        "c01_s04_guerra": ["c01_s01_abertura", "c01_s03_queda"],
    }
    if scene_id in custom_map:
        wanted = custom_map[scene_id]
    else:
        ids = [s["id"] for s in chapter_scenes]
        idx = ids.index(scene_id)
        wanted = []
        if idx > 0:
            wanted.append(ids[0])
        if idx > 1:
            wanted.append(ids[idx - 1])

    for ref_id in wanted:
        candidate = out_dir / f"{ref_id}.png"
        if candidate.exists():
            anchors.append(candidate)
    return anchors


def extract_image_from_response(response: Any) -> Image.Image:
    """Extract PIL Image from a Gemini generate_content response."""
    candidates = getattr(response, "candidates", None) or []
    for cand in candidates:
        content = getattr(cand, "content", None)
        parts = getattr(content, "parts", None) or []
        for part in parts:
            inline = getattr(part, "inline_data", None)
            if inline is not None and getattr(inline, "data", None):
                return Image.open(io.BytesIO(inline.data)).convert("RGB")
            if hasattr(part, "as_image"):
                try:
                    img = part.as_image()
                    if img is not None:
                        return img.convert("RGB")
                except Exception:
                    pass
    raise RuntimeError("No image part returned in Gemini API response.")


def generate_scene(
    client: Any,
    scene: dict[str, Any],
    chapter_scenes: list[dict[str, Any]],
    out_dir: Path,
    style_ref: Path,
    force: bool = False,
) -> Path:
    """Generate a single scene, saving raw and 300 DPI print-ready PNG."""
    from google.genai import types
    scene_id = scene["id"]
    tipo = scene["tipo"]
    final_path = out_dir / f"{scene_id}.png"
    raw_dir = out_dir / "_raw"
    raw_dir.mkdir(parents=True, exist_ok=True)
    raw_path = raw_dir / f"{scene_id}.png"

    if final_path.exists() and not force:
        print(f"[SKIP] {scene_id} already exists at {final_path}")
        return final_path

    anchor_paths = select_anchors(scene_id, chapter_scenes, out_dir, style_ref)
    prompt = build_prompt(scene, [p.name for p in anchor_paths])
    aspect_ratio = ASPECT_RATIOS[tipo]
    target_size = TARGET_SIZES[tipo]

    print(
        f"[GEN] {scene_id} ({tipo}, {aspect_ratio} -> {target_size[0]}x{target_size[1]}) "
        f"with {len(anchor_paths)} ref(s): {[p.name for p in anchor_paths]}"
    )

    ref_images = [Image.open(p).convert("RGB") for p in anchor_paths]
    contents: list[Any] = [*ref_images, prompt]

    config = types.GenerateContentConfig(
        response_modalities=["IMAGE"],
        image_config=types.ImageConfig(
            aspect_ratio=aspect_ratio,
            image_size="2K",
        ),
    )

    last_err: Exception | None = None
    for attempt in range(1, 4):
        try:
            response = client.models.generate_content(
                model=MODEL_ID,
                contents=contents,
                config=config,
            )
            img = extract_image_from_response(response)
            img.save(raw_path, format="PNG")
            fitted = ImageOps.fit(img, target_size, method=Image.Resampling.LANCZOS)
            fitted.save(final_path, format="PNG", dpi=(300, 300))
            print(f"[OK] Saved {final_path} ({fitted.size[0]}x{fitted.size[1]}, 300 DPI)")
            return final_path
        except Exception as exc:  # noqa: BLE001
            last_err = exc
            if attempt < 3:
                wait_s = 2 ** attempt
                print(f"[RETRY {attempt}/3] {scene_id} failed ({exc}); waiting {wait_s}s...")
                time.sleep(wait_s)

    raise RuntimeError(f"Failed to generate {scene_id} after 3 attempts: {last_err}")


def build_contact_sheet(image_paths: list[Path], out_path: Path) -> Path:
    """Create a 2x2 contact sheet with scene IDs for quick visual review."""
    cell_w, cell_h = 900, 680
    label_h = 44
    cols = 2
    rows = max(1, (len(image_paths) + 1) // 2)
    sheet = Image.new("RGB", (cols * cell_w, rows * (cell_h + label_h)), (248, 244, 236))
    draw = ImageDraw.Draw(sheet)
    font = ImageFont.load_default()

    for idx, img_path in enumerate(image_paths):
        r, c = divmod(idx, cols)
        x0 = c * cell_w
        y0 = r * (cell_h + label_h)
        im = Image.open(img_path).convert("RGB")
        thumb = ImageOps.contain(im, (cell_w - 24, cell_h - 24), method=Image.Resampling.LANCZOS)
        px = x0 + (cell_w - thumb.width) // 2
        py = y0 + (cell_h - thumb.height) // 2
        sheet.paste(thumb, (px, py))
        label = f"{img_path.stem} ({im.width}x{im.height})"
        draw.text((x0 + 16, y0 + cell_h + 10), label, fill=(45, 38, 30), font=font)

    sheet.save(out_path, format="PNG")
    print(f"[OK] Contact sheet saved at {out_path}")
    return out_path


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Generate Foxwood-style illustrations with Gemini Nano Banana 3."
    )
    parser.add_argument("--chapter", type=int, default=1, help="Chapter order number (1..7)")
    parser.add_argument("--scene", type=str, default=None, help="Optional single scene ID")
    parser.add_argument(
        "--out-dir",
        type=Path,
        default=Path("outputs/cronicas_chinesas_para_pequenos_guerreiros/foxwood_pilot/conto_01"),
        help="Output directory for generated PNGs",
    )
    parser.add_argument(
        "--style-ref",
        type=Path,
        default=DEFAULT_STYLE_REF,
        help="Path to the global Foxwood style reference image",
    )
    parser.add_argument(
        "--plan",
        type=Path,
        default=DEFAULT_PLAN_PATH,
        help="Path to plano_ilustracoes.yaml",
    )
    parser.add_argument(
        "--manifest",
        type=Path,
        default=None,
        help="Path to scene.yaml manifest (defaults to book_dir/scenes/conto_0N/scene.yaml)",
    )
    parser.add_argument("--force", action="store_true", help="Overwrite existing images")
    parser.add_argument(
        "--print-flow-prompts",
        action="store_true",
        help="Print ready-to-paste Nano Banana 3 prompts for Google Flow without calling the paid API",
    )
    args = parser.parse_args()

    plan = load_plan(args.plan)
    chapter_scenes = get_chapter_scenes(plan, args.chapter)

    targets = (
        [s for s in chapter_scenes if s["id"] == args.scene]
        if args.scene
        else chapter_scenes
    )
    if not targets:
        raise SystemExit(f"Scene '{args.scene}' not found in chapter {args.chapter}.")

    if args.print_flow_prompts:
        ids = [s["id"] for s in chapter_scenes]
        for scene in targets:
            sid = scene["id"]
            idx = ids.index(sid)
            refs = [args.style_ref.name]
            if idx > 0:
                refs.append(f"{ids[0]}.png")
            if idx > 1:
                refs.append(f"{ids[idx - 1]}.png")
            aspect = ASPECT_RATIOS[scene["tipo"]]
            print(f"=== {sid} [{scene['tipo']} | {aspect}] ===")
            print(build_prompt(scene, refs))
            print()
        return

    if not os.environ.get("GEMINI_API_KEY"):
        raise SystemExit("GEMINI_API_KEY is not set in the environment.")
    if not args.style_ref.exists():
        raise SystemExit(f"Style reference image not found: {args.style_ref}")

    book_dir = args.plan.resolve().parent
    manifest_path = args.manifest or (book_dir / "scenes" / f"conto_{args.chapter:02d}" / "scene.yaml")
    for scene in targets:
        require_valid_manifest_for_scene(
            manifest_path,
            scene_id=scene["id"],
            book_dir=book_dir,
        )

    from google import genai

    args.out_dir.mkdir(parents=True, exist_ok=True)

    client = genai.Client()
    generated: list[Path] = []
    for scene in targets:
        out_file = generate_scene(
            client=client,
            scene=scene,
            chapter_scenes=chapter_scenes,
            out_dir=args.out_dir,
            style_ref=args.style_ref,
            force=args.force,
        )
        generated.append(out_file)

    all_chapter_files = [
        args.out_dir / f"{s['id']}.png"
        for s in chapter_scenes
        if (args.out_dir / f"{s['id']}.png").exists()
    ]
    if all_chapter_files:
        contact_name = f"contato_conto_{args.chapter:02d}.png"
        build_contact_sheet(all_chapter_files, args.out_dir / contact_name)


if __name__ == "__main__":
    main()
