---
name: book-draft
description: Criação e planejamento de manuscritos, dossiês e roteiros de HQ com book_mcp.
---

# Escrita Editorial (`1-draft/` + OKF-Editorial v1 + `book_mcp`)

Referência completa do padrão: `docs/OKF_EDITORIAL_SPEC.md`.

1. **Inicializar livro novo (OKF é o padrão na CLI):**
   - Livro curto/ilustrado: `./venv/bin/python hub.py init --book-dir <slug> --structure okf --mode <text|illustrated|comic> --format <formato> [--selo <selo>]`
   - Livro longo multi-capítulo / volume de saga: adicione `--chapters <N>` (gera `capitulos/*.md` ordenados em `index.md`) e `--universe-uid <uid>`.
   - Modo legado preservado: use `--structure legacy` para criar `book_config.yaml`, `dossie.yaml` (`schema_version: 1`) e `texto_original.md`.
2. **Inicializar saga / universo compartilhado:**
   - `./venv/bin/python hub.py okf init-universe --universe-dir <pasta> --title "<Título>" [--universe-uid <uid>]`
3. **Migração não-destrutiva e manutenção OKF (`hub.py okf`):**
   - Migrar projeto legado sem alterar `inputs/`: `./venv/bin/python hub.py okf migrate --book-dir <slug> --out-dir <destino> [--split-chapters] [--copy-assets] [--dry-run]`
   - Validar frontmatter, `chapters:`, links relativos e entidades: `./venv/bin/python hub.py okf validate --book-dir <slug|pasta> [--json]` (retorna exit `2` se houver erros).
   - Atualizar inventário SHA-256 de `assets/`: `./venv/bin/python hub.py okf assets-manifest --book-dir <slug|pasta> [--output <arquivo>]`
   - Sincronizar manuscrito e entidades OKF no `.book_index.db`: `./venv/bin/python hub.py okf sync --book-dir <slug|pasta> [--no-universe]`
4. **Ingestão de manuscrito pronto:** se já houver `.docx` ou múltiplos arquivos soltos, rode `hub.py ingest`.
5. **Continuidade e fonte de verdade:** mantenha `index.md` + `entidades/*.md` + `editorial/*.md` (ou `dossie.yaml` + `book_config.yaml` em livros legados) atualizados e consulte `book_mcp` (`search_book_context`, `get_entity_dossier`, `audit_book_continuity`) durante a escrita.
6. **Higiene de workspace:** nunca grave arquivos temporários ou `.typ`/`.html` dentro de `inputs/<slug>/`.
