---
name: editorial-hub
description: Orquestração ponta a ponta do Hub Editorial via hub.py e book_mcp.
---

# Hub Editorial — Guia de Orquestração

Use sempre a CLI única `./venv/bin/python hub.py <subcomando>` na raiz do repositório (especificação OKF-Editorial v1 em `docs/OKF_EDITORIAL_SPEC.md`):

1. `doctor` — verifica `fts5`, `numpy-fallback`/`sqlite-vec`, `FastEmbed`, `MCP SDK`, `typst`, `gs`, `pdffonts`, `pandoc` e `epubcheck`.
2. `init --book-dir <slug> [--structure okf|legacy] [--chapters N] [--universe-uid <uid>] [--selo <selo>] --mode text|illustrated|comic --preset padrao|romance|apostila|ilios_bolso|missa_musical|enciclopedia --format A5|16x23|A4|Pocket` — padrão `--structure okf` cria bundle OKF (`index.md`, `manuscrito.md` ou `capitulos/*.md`, `editorial/`, `entidades/`, `assets/`, `assets.manifest.yaml` e `.book_index.db`); `--structure legacy` mantém `book_config.yaml`, `dossie.yaml` (`schema_version: 1`) e `texto_original.md`.
3. `okf <validate|init-universe|migrate|assets-manifest|sync>` — valida bundles OKF, inicializa universos/sagas, migra livros legados de forma não-destrutiva, gera `assets.manifest.yaml` (SHA-256) e sincroniza `.book_index.db`.
4. `ingest --book-dir <slug> (--docx <arquivo.docx> | --from-dir <pasta>)` — importa manuscritos multi-arquivo ou `.docx`.
5. `edit --book-dir <slug> [--chapter <rel_path>] [--apply-safe-fixes]` — revisão editorial segura em `2-edit/` (suporta manuscrito único e capítulos individuais OKF).
6. `illustrate --book-dir <slug> [--apply --confirm-fixes]` — preflight de artes (300 DPI, sangria, perfil ICC).
7. `layout --book-dir <slug> [--cmyk] [--cbz] [--proof]` — auto-roteia `text` (Typst), `illustrated` (300 DPI) ou `comic` (HQ + EPUB3 Fixed-Layout + CBZ), materializando manuscritos OKF multi-capítulo em `outputs/<slug>/_build/`.
8. `cover --book-dir <slug>` — gera capa aberta com cálculo de lombada e `/TrimBox`/`/BleedBox`.
9. `ship --book-dir <slug> [--strict] [--contact-sheet]` — valida PDFs/EPUBs e empacota `.zip` final em `outputs/<slug>/ship/`.
10. `publish <subcomando>` — operações de catálogo e distribuição (ISBN/CBL, links, PoD, `plan-okf-ftp`, `build-lp-from-okf`, `build-lp-assets` e QA de vitrine).
11. `status --book-dir <slug>` — exibe estado consolidado do livro (incluindo `structure`, `universe_uid`, `chapters_count` e `okf_valid`).
