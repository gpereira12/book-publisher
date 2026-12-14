#!/usr/bin/env python3
"""CLI do motor visual: diagnóstico por padrão, correção somente por confirmação."""

from __future__ import annotations

import argparse
from pathlib import Path
from typing import Any

import yaml

from flow_prompt_package import json_document, markdown_document, validate_package
from image_preflight import inspect_asset, prepare_asset, report_payload, save_report
from scene_manifest import validate_book_manifests
from visual_continuity_gate import audit_book_scenes


def build_chapter_prompt_package(book_dir: Path, plan: dict[str, Any], chapter_item: dict[str, Any]) -> tuple[Path, Path, Path]:
    """Gera pacote prompts_flow/conto_0N.{yaml,md,json} a partir de plano_ilustracoes.yaml."""
    order = int(chapter_item["ordem"])
    title = str(chapter_item.get("titulo", f"Conto {order}"))
    book_title = str(plan.get("livro", book_dir.name))
    direcao = plan.get("direcao_visual") or {}
    style_desc = str(direcao.get("estilo_ilustracao", "Gouache and watercolor storybook illustration, warm organic textures"))
    color_desc = str(direcao.get("cor_e_luz", "Earthy palette with jade, mineral red and aged gold accents"))
    negative = str(plan.get("prompt_negativo", "text, letters, watermark, deformed hands"))

    # Coleta personagens únicos do capítulo para reference_prompts
    seen_chars: list[str] = []
    for scene in chapter_item.get("cenas", []):
        for ch in scene.get("personagens", []):
            if ch not in seen_chars:
                seen_chars.append(str(ch))

    reference_prompts = [
        {
            "id": "style_master_ref",
            "kind": "style_reference",
            "name": "Book Style Master Reference",
            "flow_name": "Book_Style_Master",
            "aspect_ratio": "3:4",
            "purpose": f"Manter unidade visual de {book_title} com c01_s01_abertura.png.",
            "prompt_en": (
                f"Historical Chinese children's storybook illustration reference sheet. "
                f"Style: {style_desc}. Color & Lighting: {color_desc}. "
                f"No text, no letters, no borders. Negative: {negative}."
            ),
        }
    ]
    for idx, char_name in enumerate(seen_chars[:4], start=1):
        safe_id = "".join(c if c.isalnum() else "_" for c in char_name.lower()).strip("_")
        reference_prompts.append({
            "id": f"char_{idx:02d}_{safe_id}",
            "kind": "character_sheet",
            "name": f"Character Sheet: {char_name}",
            "flow_name": f"Char_{safe_id}",
            "aspect_ratio": "3:4",
            "purpose": f"Fixar fisionomia, trajes e proporções de {char_name}.",
            "prompt_en": (
                f"Character design reference sheet for '{char_name}' in ancient China, "
                f"consistent facial features, historical attire and props. "
                f"Gouache and watercolor storybook style on textured paper, warm natural light, no text."
            ),
        })

    scene_prompts = []
    for scene in chapter_item.get("cenas", []):
        kind = str(scene.get("tipo", "spread"))
        aspect = "2:3" if kind == "abertura" else "4:3"
        cont = ", ".join(scene.get("elementos_continuidade", []))
        scene_prompts.append({
            "id": str(scene["id"]),
            "kind": kind,
            "name": f"{scene['id']} ({kind})",
            "aspect_ratio": aspect,
            "pages": scene.get("paginas", []),
            "purpose": str(scene.get("funcao", "")),
            "layout_notes_pt": f"Zona de texto reservada: {scene.get('zona_texto', 'margem livre')}",
            "prompt_en": (
                f"@Book_Style_Master. Scene for '{title}': {scene.get('descricao', '')}. "
                f"Continuity elements: {cont}. "
                f"Composition: reserve low-detail negative space for typography at ({scene.get('zona_texto', 'bottom')}); "
                f"keep faces and key action away from the center gutter. "
                f"Gouache and watercolor storybook illustration, no text, no letters, no borders."
            ),
        })

    package = {
        "schema_version": "1.0",
        "status": "draft_prompts",
        "provider": "google_flow",
        "prompt_language": "en",
        "illustration_mode": "totalmente_ilustrado",
        "generate_prompts": True,
        "generate_images": False,
        "book": book_title,
        "chapter": {
            "order": order,
            "title": title,
            "pages": chapter_item.get("paginas", []),
        },
        "workflow": [
            "Use c01_s01_abertura.png as @Book_Style_Master in Google Flow.",
            "Generate character reference sheets before scene spreads.",
            "Generate each scene keeping the reserved text zone clean and gutter safe.",
            "Run 'hub.py illustrate --apply --confirm-fixes' after downloading raw images.",
        ],
        "reference_prompts": reference_prompts,
        "scene_prompts": scene_prompts,
    }
    validate_package(package)

    prompts_dir = book_dir / "prompts_flow"
    prompts_dir.mkdir(parents=True, exist_ok=True)
    yaml_path = prompts_dir / f"conto_{order:02d}.yaml"
    md_path = prompts_dir / f"conto_{order:02d}.md"
    json_path = prompts_dir / f"conto_{order:02d}.json"

    yaml_path.write_text(yaml.safe_dump(package, allow_unicode=True, sort_keys=False, indent=2), encoding="utf-8")
    md_path.write_text(markdown_document(package, yaml_path), encoding="utf-8")
    json_path.write_text(json_document(package), encoding="utf-8")
    return yaml_path, md_path, json_path


def _load_plan(book_dir: Path) -> dict[str, Any]:
    path = book_dir / "plano_ilustracoes.yaml"
    if not path.exists():
        raise SystemExit(f"Plano visual não encontrado: {path}")
    return yaml.safe_load(path.read_text(encoding="utf-8")) or {}


def _support(plan: dict[str, Any], kind: str) -> tuple[tuple[int, int], tuple[float, float]]:
    key = "abertura" if kind == "abertura" else "spread"
    data = plan["composicao"][key]
    return tuple(data["tamanho_recomendado_px"]), tuple(data["tamanho_com_sangria_mm"])


def _scenes(plan: dict[str, Any], chapter: int | None):
    for item in plan.get("capitulos", plan.get("historias", [])):
        if chapter is not None and int(item.get("ordem", -1)) != chapter:
            continue
        for scene in item.get("cenas", []):
            yield scene


def _paths(book_dir: Path, scene: dict[str, Any]) -> tuple[Path, Path]:
    """Resolve o destino final e, enquanto ele não existir, a fonte aprovada."""
    destination = book_dir / scene["arquivo"]
    fallback = (scene.get("preflight") or {}).get("source_file")
    source = book_dir / fallback if not destination.exists() and fallback else destination
    return source, destination


def main() -> None:
    parser = argparse.ArgumentParser(description="Preflight técnico de ilustrações")
    parser.add_argument("--book-dir", required=True, help="Pasta do livro, absoluta ou relativa a inputs/")
    parser.add_argument("--chapter", type=int, help="Limita a conferência a um conto/capítulo")
    parser.add_argument("--apply", action="store_true", help="Aplica as correções indicadas; por padrão apenas avisa")
    parser.add_argument(
        "--confirm-fixes", action="store_true",
        help="Confirma que o relatório foi revisado e autoriza cópias corrigidas",
    )
    parser.add_argument(
        "--build-prompts", action="store_true",
        help="Gera pacotes prompts_flow/conto_0N.{yaml,md,json} a partir de plano_ilustracoes.yaml",
    )
    parser.add_argument(
        "--validate-manifest", action="store_true",
        help="Valida os manifestos deterministicos scenes/*/scene.yaml e hashes SHA-256 dos sprites",
    )
    parser.add_argument(
        "--audit-visual", action="store_true",
        help="Executa a auditoria multimodal independente (VLM Visual Continuity Gate)",
    )
    parser.add_argument(
        "--min-score", type=float, default=0.85,
        help="Score composto minimo para aprovacao no Visual Continuity Gate (padrao: 0.85)",
    )
    parser.add_argument(
        "--strict", action="store_true",
        help="Retorna exit code 2 quando manifestos ou auditoria visual falharem",
    )
    args = parser.parse_args()

    raw = Path(args.book_dir)
    book_dir = raw if raw.exists() else Path("inputs") / raw

    if args.validate_manifest:
        results = validate_book_manifests(book_dir, chapter=args.chapter)
        failed = [r for r in results if not r.ok]
        for res in results:
            status_label = "PASS" if res.ok else "FAIL"
            print(f"[Manifest {status_label}] {res.manifest_path} ({len(res.scenes)} scene(s))")
            for err in res.errors:
                print(f"  - {err}")
        if failed and args.strict:
            raise SystemExit(2)
        if not args.audit_visual and not args.build_prompts:
            return

    if args.audit_visual:
        outcomes = audit_book_scenes(
            book_dir,
            chapter=args.chapter,
            min_score=args.min_score,
        )
        failed_audits = [o for o in outcomes if not o["result"].passed]
        for item in outcomes:
            r = item["result"]
            tag = "PASS" if r.passed else "FAIL"
            print(f"[VisualGate {tag}] {r.scene_id}: composite={r.composite_score:.2f}, artifacts={r.visual_artifacts:.2f}, defects={r.defects}")
        if failed_audits and args.strict:
            raise SystemExit(2)
        return

    plan = _load_plan(book_dir)

    if args.build_prompts:
        caps = plan.get("capitulos", plan.get("historias", []))
        targets = [c for c in caps if args.chapter is None or int(c.get("ordem", -1)) == args.chapter]
        if not targets:
            raise SystemExit("Nenhum capítulo encontrado para gerar prompts.")
        for ch in targets:
            yp, mp, jp = build_chapter_prompt_package(book_dir, plan, ch)
            print(f"✨ [Prompts] Conto {int(ch['ordem']):02d} gerado: {yp.name}, {mp.name}, {jp.name}")
        return
    selected = list(_scenes(plan, args.chapter))
    if not selected:
        raise SystemExit("Nenhuma cena encontrada para o filtro informado")

    reports = []
    for scene in selected:
        path, _ = _paths(book_dir, scene)
        expected_px, expected_mm = _support(plan, scene["tipo"])
        seam = bool((scene.get("preflight") or {}).get("remove_center_seam"))
        reports.append(inspect_asset(scene["id"], path, scene["tipo"], expected_px, expected_mm, seam))

    output = Path("outputs") / book_dir.name / "illustrations" / "preflight.json"
    payload = report_payload(book_dir.name, reports)
    save_report(payload, output)
    summary = payload["summary"]
    print(f"Preflight: {payload['status']} — {summary['errors']} erro(s), {summary['warnings']} aviso(s)")
    for asset in reports:
        print(f"\n{asset.scene_id}: {asset.path}")
        for issue in asset.issues:
            marker = "corrigível" if issue.fixable else "revisão manual"
            print(f"  - {issue.severity.upper()} [{issue.code}] {issue.message} ({marker})")
    print(f"\nRelatório: {output}")

    if not args.apply:
        if any(issue.fixable for report in reports for issue in report.issues):
            print("\nNenhum arquivo foi alterado. Revise os avisos e execute novamente com --apply --confirm-fixes.")
        return
    if not args.confirm_fixes:
        raise SystemExit("Correção recusada: use --confirm-fixes somente depois de revisar o relatório acima.")
    if summary["errors"]:
        raise SystemExit("Correção recusada enquanto houver arquivos ausentes ou ilegíveis.")

    backup_root = book_dir / "assets" / "interior" / "originais" / (f"conto_{args.chapter:02d}" if args.chapter else "preflight")
    for scene, report in zip(selected, reports):
        source = Path(report.path)
        expected_px, _ = _support(plan, scene["tipo"])
        _, destination = _paths(book_dir, scene)
        seam = bool((scene.get("preflight") or {}).get("remove_center_seam"))
        prepare_asset(source, destination, backup_root, expected_px, seam, scene_id=scene["id"])
        print(f"Preparada: {destination}")

    print(f"Originais preservados em: {backup_root}")
    print("Execute o preflight novamente sem --apply para validar os arquivos finais.")


if __name__ == "__main__":
    main()
