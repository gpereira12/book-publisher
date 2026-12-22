from __future__ import annotations

import hashlib
import importlib.util
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from shared.book_config import load_book_config  # noqa: E402
from shared.knowledge_contract import validate_knowledge_payload  # noqa: E402
from shared.okf import (  # noqa: E402
    assemble_manuscript,
    is_okf_book,
    is_okf_universe,
    parse_okf_document,
    validate_okf_bundle,
)


def _load_module(name: str, file_path: Path):
    parent = str(file_path.parent)
    if parent not in sys.path:
        sys.path.insert(0, parent)
    spec = importlib.util.spec_from_file_location(name, file_path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


draft_main = _load_module("okf_test_draft_main", REPO_ROOT / "1-draft" / "main.py")
migrate_mod = _load_module("okf_test_migrate", REPO_ROOT / "1-draft" / "migrate_to_okf.py")
edit_main = _load_module("okf_test_edit_main", REPO_ROOT / "2-edit" / "main.py")
layout_main = _load_module("okf_test_layout_main", REPO_ROOT / "3-layout" / "main.py")


class TestOkfDraftAndPipeline(unittest.TestCase):
    def test_init_okf_short_book_validates_cleanly(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            bdir = Path(tmp) / "conto_breve"
            cfg = draft_main.initialize_book_project(
                bdir,
                title="Conto Breve",
                author="Gabriel",
                structure="okf",
                selo="coala",
                universe_uid="univ-terra-media-0001",
            )
            self.assertEqual(cfg.structure, "okf")
            self.assertEqual(cfg.cover.selo, "coala")
            self.assertEqual(cfg.universe_uid, "univ-terra-media-0001")
            self.assertTrue(is_okf_book(bdir))
            self.assertTrue((bdir / "index.md").is_file())
            self.assertTrue((bdir / "manuscrito.md").is_file())
            self.assertTrue((bdir / "editorial" / "index.md").is_file())
            self.assertTrue((bdir / "editorial" / "guia-estilo.md").is_file())
            self.assertTrue((bdir / "editorial" / "ilustracoes.md").is_file())
            self.assertTrue((bdir / "editorial" / "marketing.md").is_file())
            self.assertTrue((bdir / "entidades" / "index.md").is_file())
            self.assertTrue((bdir / "assets").is_dir())
            self.assertTrue((bdir / "assets.manifest.yaml").is_file())
            self.assertFalse((bdir / "book_config.yaml").exists())

            issues = validate_okf_bundle(bdir)
            errors = [i for i in issues if i.severity == "error"]
            self.assertEqual(errors, [], msg=f"Erros OKF inesperados: {errors}")

    def test_init_okf_multichapter_uids_and_assembly(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            bdir = Path(tmp) / "romance_longo"
            cfg = draft_main.initialize_book_project(
                bdir,
                title="Romance Longo",
                author="Gabriel",
                structure="okf",
                chapters=3,
                sync_index=False,
            )
            self.assertEqual(cfg.structure, "okf")
            self.assertEqual(
                cfg.chapters,
                [
                    "capitulos/01-capitulo.md",
                    "capitulos/02-capitulo.md",
                    "capitulos/03-capitulo.md",
                ],
            )
            self.assertTrue((bdir / "capitulos" / "index.md").is_file())
            self.assertFalse((bdir / "manuscrito.md").exists())

            for rel in cfg.chapters:
                doc = parse_okf_document(bdir / rel)
                uid = str(doc.frontmatter.get("uid", ""))
                self.assertGreaterEqual(len(uid), 16, msg=f"UID curto em {rel}: {uid}")

            issues = validate_okf_bundle(bdir)
            self.assertEqual([i for i in issues if i.severity == "error"], [])

            assembled = assemble_manuscript(bdir)
            self.assertEqual(assembled.relative_path, "index.md#chapters")
            self.assertEqual(len(assembled.chapter_files), 3)
            self.assertIn("# Capítulo 1", assembled.text)
            self.assertIn("# Capítulo 3", assembled.text)

    def test_legacy_dossier_schema_drift_fixed_and_cli_defaults_to_okf(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            legacy_dir = Path(tmp) / "livro_legado"
            proc_leg = subprocess.run(
                [
                    sys.executable,
                    str(REPO_ROOT / "1-draft" / "main.py"),
                    "--book-dir",
                    str(legacy_dir),
                    "--title",
                    "Livro Legado",
                    "--structure",
                    "legacy",
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc_leg.returncode, 0, msg=proc_leg.stdout + proc_leg.stderr)
            self.assertTrue((legacy_dir / "book_config.yaml").is_file())
            self.assertTrue((legacy_dir / "dossie.yaml").is_file())
            self.assertTrue((legacy_dir / "texto_original.md").is_file())

            dossier = yaml.safe_load((legacy_dir / "dossie.yaml").read_text(encoding="utf-8"))
            validate_knowledge_payload(dossier)
            self.assertEqual(dossier["entities"][0]["name"], "Protagonista")
            self.assertEqual(dossier["entities"][0]["type"], "character")
            self.assertNotIn("canonical_name", dossier["entities"][0])
            self.assertNotIn("entity_type", dossier["entities"][0])

            # CLI padrão deve usar --structure okf
            okf_dir = Path(tmp) / "livro_padrao_cli"
            proc_okf = subprocess.run(
                [
                    sys.executable,
                    str(REPO_ROOT / "1-draft" / "main.py"),
                    "--book-dir",
                    str(okf_dir),
                    "--title",
                    "Livro Padrão CLI",
                    "--no-sync",
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc_okf.returncode, 0, msg=proc_okf.stdout + proc_okf.stderr)
            self.assertTrue(is_okf_book(okf_dir))
            self.assertEqual(validate_okf_bundle(okf_dir), [])

    def test_initialize_universe_project(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            udir = Path(tmp) / "universos" / "cronicas_do_sul"
            created = draft_main.initialize_universe_project(
                udir,
                title="Crônicas do Sul",
                universe_uid="univ-cronicas-do-sul-01",
            )
            self.assertEqual(created, udir.resolve())
            self.assertTrue(is_okf_universe(udir))
            for rel in (
                "index.md",
                "cronologia.md",
                "universo/index.md",
                "universo/personagens/index.md",
                "universo/lugares/index.md",
                "universo/organizacoes/index.md",
                "universo/objetos/index.md",
                "universo/regras-do-mundo.md",
            ):
                self.assertTrue((udir / rel).is_file(), msg=f"Ausente: {rel}")
            self.assertTrue((udir / "livros").is_dir())
            self.assertEqual(validate_okf_bundle(udir), [])

    def test_migrate_legacy_book_nondestructive_and_split_chapters(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "src_book"
            (src / "assets").mkdir(parents=True)
            img_bytes = b"\x89PNG\r\n\x1a\nFAKEPNGDATA123456"
            (src / "assets" / "cena1.png").write_bytes(img_bytes)

            (src / "book_config.yaml").write_text(
                yaml.safe_dump(
                    {
                        "titulo": "A Jornada",
                        "subtitulo": "Crônicas Antigas",
                        "autor": "Autor Teste",
                        "selo": "ilios",
                        "layout": {"mode": "text", "preset": "romance", "format": "a5", "theme": "creme"},
                    },
                    allow_unicode=True,
                ),
                encoding="utf-8",
            )
            (src / "texto_original.md").write_text("# Cap 1\nRascunho antigo.\n", encoding="utf-8")
            (src / "texto_revisado.md").write_text(
                "---\ntitle: A Jornada\n---\n\n"
                "# Capítulo 1 — A Partida\n\nTexto revisado.\n\n![Cena 1](assets/cena1.png)\n\n"
                "![Ausente](assets/nao_existe.png)\n\n"
                "# Capítulo 2 — O Retorno\n\nTexto final.\n",
                encoding="utf-8",
            )
            (src / "dossie.yaml").write_text(
                yaml.safe_dump(
                    {
                        "schema_version": 1,
                        "entities": [
                            {
                                "canonical_name": "Aldo",
                                "entity_type": "person",
                                "aliases": ["O Viajante"],
                                "description": "Protagonista da jornada.",
                            },
                            {
                                "canonical_name": "Ordem do Sol",
                                "entity_type": "group",
                                "description": "Confraria antiga.",
                            },
                        ],
                        "worldbuilding": {"ambientacao": "Montanhas do Norte", "regras": ["Sem anacronismos"]},
                    },
                    allow_unicode=True,
                ),
                encoding="utf-8",
            )
            (src / "style_sheet.yaml").write_text(
                yaml.safe_dump(
                    {
                        "grafia_estrita": {"Aldo": ["aldo"]},
                        "termos_anacronicos_proibidos": ["smartphone"],
                    },
                    allow_unicode=True,
                ),
                encoding="utf-8",
            )
            (src / "plano_ilustracoes.yaml").write_text(
                yaml.safe_dump(
                    {
                        "diretriz": "Aquarela clássica",
                        "pranchas": [{"titulo": "Cena 1", "arquivo": "cena1.png", "prompt": "Montanhas ao amanhecer"}],
                    },
                    allow_unicode=True,
                ),
                encoding="utf-8",
            )

            before_hashes = {
                p.relative_to(src).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
                for p in sorted(src.rglob("*"))
                if p.is_file()
            }

            # 1. Dry-run não cria arquivos
            out_dry = Path(tmp) / "out_dry"
            dry_res = migrate_mod.migrate_book_to_okf(src, out_dir=out_dry, dry_run=True, split_chapters=True)
            self.assertTrue(dry_res["dry_run"])
            self.assertFalse(out_dry.exists())
            self.assertEqual(dry_res["chapters_count"], 2)
            self.assertEqual(dry_res["entities_count"], 2)

            # 2. Migração real multi-capítulo sem copiar binários
            out_okf = Path(tmp) / "out_okf"
            res = migrate_mod.migrate_book_to_okf(src, out_dir=out_okf, split_chapters=True, copy_assets=False)
            self.assertTrue(res["valid"], msg=res["validation_errors"])
            self.assertEqual(res["chapters_count"], 2)
            self.assertEqual(res["entities_count"], 2)
            self.assertEqual(res["assets_count"], 1)
            self.assertTrue(any("nao_existe.png" in w for w in res["warnings"]))
            self.assertTrue((out_okf / "editorial" / "dossie.md").is_file())
            self.assertTrue((out_okf / "entidades" / "aldo.md").is_file())
            self.assertTrue((out_okf / "entidades" / "ordem-do-sol.md").is_file())
            self.assertTrue((out_okf / "assets.manifest.yaml").is_file())
            self.assertTrue((out_okf / "assets").is_symlink())
            self.assertEqual(validate_okf_bundle(out_okf), [])

            # Origem 100% intacta (não-destrutivo)
            after_hashes = {
                p.relative_to(src).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
                for p in sorted(src.rglob("*"))
                if p.is_file()
            }
            self.assertEqual(before_hashes, after_hashes)

    def test_migrate_enciclopedia_verbetes_yaml(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "enciclopedia_teste"
            (src / "assets").mkdir(parents=True)
            (src / "assets" / "01_aquario.png").write_bytes(b"PNG1")
            (src / "book_config.yaml").write_text(
                yaml.safe_dump(
                    {
                        "titulo": "Enciclopédia das Estrelas",
                        "autor": "Edições Coala",
                        "selo": "coala",
                        "layout": {"mode": "text", "preset": "enciclopedia", "format": "17x17", "theme": "azul-marinho"},
                    },
                    allow_unicode=True,
                ),
                encoding="utf-8",
            )
            (src / "verbetes.yaml").write_text(
                yaml.safe_dump(
                    {
                        "tema_plural": "Estrelas",
                        "verbetes": [
                            {
                                "palavra": "Aquário",
                                "etimologia": "Do latim aquarius.",
                                "curiosidade": "Constelação tradicional.",
                                "imagem": "01_aquario.png",
                            },
                            {
                                "palavra": "Áries",
                                "etimologia": "Do latim aries.",
                                "curiosidade": "Início do zodíaco.",
                            },
                        ],
                    },
                    allow_unicode=True,
                ),
                encoding="utf-8",
            )

            out_single = Path(tmp) / "enc_single"
            res_single = migrate_mod.migrate_book_to_okf(src, out_dir=out_single, split_chapters=False)
            self.assertTrue(res_single["valid"], msg=res_single["validation_errors"])
            ms_text = (out_single / "manuscrito.md").read_text(encoding="utf-8")
            self.assertIn("# Aquário", ms_text)
            self.assertIn("**Etimologia:** Do latim aquarius.", ms_text)
            self.assertIn("# Áries", ms_text)

            out_split = Path(tmp) / "enc_split"
            res_split = migrate_mod.migrate_book_to_okf(src, out_dir=out_split, split_chapters=True)
            self.assertTrue(res_split["valid"], msg=res_split["validation_errors"])
            self.assertEqual(res_split["chapters_count"], 2)
            self.assertEqual(validate_okf_bundle(out_split), [])

    def test_hub_okf_cli_validate_and_status(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            bdir = Path(tmp) / "okf_cli_book"
            draft_main.initialize_book_project(
                bdir,
                title="Livro CLI OKF",
                author="Autor",
                structure="okf",
                chapters=2,
                universe_uid="univ-cli-0001",
                sync_index=False,
            )

            # hub.py okf validate -> exit 0
            proc_ok = subprocess.run(
                [sys.executable, str(REPO_ROOT / "hub.py"), "okf", "validate", "--book-dir", str(bdir), "--json"],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc_ok.returncode, 0, msg=proc_ok.stdout + proc_ok.stderr)
            val_payload = json.loads(proc_ok.stdout)
            self.assertTrue(val_payload["valid"])

            # hub.py status -> inclui campos OKF + chaves legadas
            proc_status = subprocess.run(
                [sys.executable, str(REPO_ROOT / "hub.py"), "status", "--book-dir", str(bdir)],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc_status.returncode, 0, msg=proc_status.stdout + proc_status.stderr)
            status_payload = json.loads(proc_status.stdout)
            self.assertEqual(status_payload["structure"], "okf")
            self.assertEqual(status_payload["universe_uid"], "univ-cli-0001")
            self.assertEqual(status_payload["chapters_count"], 2)
            self.assertTrue(status_payload["okf_valid"])
            self.assertIn("manuscrito", status_payload["sources"])
            self.assertTrue(status_payload["sources"]["assets_manifest"])
            self.assertIn("texto_original", status_payload["sources"])

            # Quebrar um link e verificar exit code 2
            (bdir / "editorial" / "guia-estilo.md").write_text(
                "---\ntype: guide\ntitle: Guia\n---\n\nVer [link quebrado](nao_existe.md).\n",
                encoding="utf-8",
            )
            proc_bad = subprocess.run(
                [sys.executable, str(REPO_ROOT / "hub.py"), "okf", "validate", "--book-dir", str(bdir)],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc_bad.returncode, 2)

            # hub.py okf init-universe
            udir = Path(tmp) / "univ_cli"
            proc_u = subprocess.run(
                [
                    sys.executable,
                    str(REPO_ROOT / "hub.py"),
                    "okf",
                    "init-universe",
                    "--universe-dir",
                    str(udir),
                    "--title",
                    "Saga CLI",
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc_u.returncode, 0, msg=proc_u.stdout + proc_u.stderr)
            self.assertTrue(is_okf_universe(udir))

    def test_edit_resolve_source_file_okf_and_chapter(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            bdir = Path(tmp) / "livro_edit"
            (bdir / "capitulos").mkdir(parents=True)
            (bdir / "texto_original.md").write_text("orig", encoding="utf-8")
            self.assertEqual(edit_main.resolve_source_file(bdir, "auto"), bdir / "texto_original.md")

            (bdir / "texto_revisado.md").write_text("rev", encoding="utf-8")
            self.assertEqual(edit_main.resolve_source_file(bdir, "auto"), bdir / "texto_revisado.md")

            (bdir / "manuscrito.md").write_text("ms", encoding="utf-8")
            self.assertEqual(edit_main.resolve_source_file(bdir, "auto"), bdir / "manuscrito.md")

            (bdir / "manuscrito_revisado.md").write_text("ms_rev", encoding="utf-8")
            self.assertEqual(edit_main.resolve_source_file(bdir, "auto"), bdir / "manuscrito_revisado.md")

            ch2 = bdir / "capitulos" / "02-capitulo.md"
            ch2.write_text("# Cap 2\n", encoding="utf-8")
            self.assertEqual(
                edit_main.resolve_source_file(bdir, "auto", chapter="capitulos/02-capitulo.md"),
                ch2.resolve(),
            )
            with self.assertRaises(ValueError):
                edit_main.resolve_source_file(bdir, "auto", chapter="../fora.md")

    def test_layout_resolve_multichapter_okf_materializes_only_in_build_dir(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            bdir = root / "inputs" / "saga_layout"
            draft_main.initialize_book_project(
                bdir,
                title="Saga Layout",
                author="Gabriel",
                structure="okf",
                chapters=2,
                sync_index=False,
            )
            before_files = sorted(p.relative_to(bdir).as_posix() for p in bdir.rglob("*"))

            cfg = load_book_config(bdir)
            resolved = layout_main.resolve_layout_source(cfg, bdir, repo_root=root)

            # Materializado apenas em outputs/<slug>/_build/assembled_manuscript.md
            expected_build = (root / "outputs" / cfg.slug / "_build" / "assembled_manuscript.md").resolve()
            self.assertEqual(resolved, expected_build)
            self.assertTrue(resolved.is_file())
            assembled_content = resolved.read_text(encoding="utf-8")
            self.assertIn("# Capítulo 1", assembled_content)
            self.assertIn("# Capítulo 2", assembled_content)

            # Nenhum arquivo escrito dentro de inputs/saga_layout
            after_files = sorted(p.relative_to(bdir).as_posix() for p in bdir.rglob("*"))
            self.assertEqual(before_files, after_files)


if __name__ == "__main__":
    unittest.main()
