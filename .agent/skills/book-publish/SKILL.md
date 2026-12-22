---
name: book-publish
description: Operações de Catálogo & Distribuição (Catalog & Distribution Ops) pós-5-ship — PoD, links de venda (Amazon Associados, Ecclesiae, UmLivro), Landing Pages no Concordia e QA de vitrine.
---

# Operações de Catálogo & Distribuição (`6-publish/`)

Etapa pós-`5-ship` responsável por configurar a plataforma da editora (Concordia), distribuir no PoD e garantir que cada livro ativo esteja com preço, links e vitrine 100% corretos.

## Portfólio de Selos Editoriais

| Selo | Público / Faixa | Direção Editorial |
|---|---|---|
| **Coala** | 0–5 anos (Kindergarten) | Aconchego, descoberta sensorial, leitura mediada |
| **Ágora** | 6–13 anos (Middle Grade) | Mitologia, jornadas, fábulas, aventura e formação do caráter |
| **Ílios** | Adulto | Humanidades, autoconhecimento, ensaios, clássicos |
| **Cia de Jesus** | Vertical | Espiritualidade, doutrina e formação católica |

## Fontes de Verdade & Ferramentas

- **Arquivos locais dos livros e selos:** `~/Documents/Editora/LIVROS/<SELO>/`
- **Configuração e artefatos de saída:** bundle OKF (`index.md`, `editorial/marketing.md`, `assets.manifest.yaml` — ver `docs/OKF_EDITORIAL_SPEC.md`) ou legado `book_config.yaml`, além de `outputs/<slug>/ship/`
- **Catálogo Concordia:** use sempre o MCP `concordia_concordia` (`concordia_list_products`, `concordia_list_product_attributes`, `concordia_upsert_product_attribute`, `concordia_list_landing_pages`).
  - *Regra:* nunca use o MCP `immaculata` para escrita/mutação de catálogo (ele é dev/infra-only).
- **CLI local:** `./venv/bin/python hub.py publish <subcomando>`

---

## Workflow 0 — Cadastro de ISBN na CBL & Geração Local de Código de Barras

Etapa inicial para obras novas antes de fechar a capa final (`4-cover/`) e subir no PoD/Concordia:

1. **Login único na CBL (`www.cblservicos.org.br`, sessão persistente):**
   ```bash
   ./venv/bin/python hub.py publish login-cbl
   ```
   *(Opcional: `./venv/bin/python hub.py publish audit-cbl` para mapear seletores do portal autenticado.)*
2. **Gerar manifesto YAML da obra (com `codigo_de_barras: false` e `ficha_catalografica: false`):**
   ```bash
   ./venv/bin/python hub.py publish init-cbl-manifest --book-dir <slug>
   ```
3. **Validar (dry-run) e preencher solicitação na CBL (hard stop antes do pagamento):**
   ```bash
   ./venv/bin/python hub.py publish register-cbl --manifest 6-publish/cbl_manifests/<slug>.yaml
   ./venv/bin/python hub.py publish register-cbl --manifest 6-publish/cbl_manifests/<slug>.yaml --execute
   ```
   - **Regra:** contratar **apenas o ISBN** na CBL. Nunca contratar código de barras nem ficha catalográfica.
   - A automação para na revisão/carrinho para conferência e pagamento manual.
4. **Pós-emissão — aplicar ISBN e gerar código de barras EAN-13 local:**
   ```bash
   ./venv/bin/python hub.py publish apply-isbn --book-dir <slug> --isbn <ISBN-13> [--concordia-uuid <uuid>]
   ```
   - Atualiza `inputs/<slug>/book_config.yaml`, gera o SVG vetorial em `outputs/<slug>/capas/isbn_<isbn>.svg` via `4-cover/barcode_generator.py` e emite `concordia_sync_payload` para gravar o atributo `isbn` via `concordia_upsert_product_attribute`.

---

## Workflow 1 — Auditoria & Sync de Links (Ativos)

Atributos alvo no Concordia:
- `Link Amazon` (obrigatório formato associado `https://amzn.to/...` via SiteStripe na conta da Editora)
- `Link Ecclesiae` (`https://livraria.editoracompanhiadejesus.com.br/`)
- `Link UmLivro` (`https://loja.umlivro.com.br/`)
- `Landing Page` → sincronizar o bloco YAML `seller-urls` (`amazon-book`, `umlivro-book`, `ecclesiae-book`/`cedet-book`) sempre que o produto já possuir LP.

### Execução (apenas produtos ativos)
1. **Login único na Amazon Associados (sessão persistente):**
   ```bash
   ./venv/bin/python hub.py publish login-amazon
   ```
2. **Coleta determinística (pula canais já preenchidos):**
   ```bash
   ./venv/bin/python hub.py publish collect-links \
     --input catalog_input.json \
     --output links_report.json
   ```
   - Ecclesiae e UmLivro: busca priorizando **ISBN** (match exato) com fallback para Título + Autor.
   - Amazon: Playwright `persistentContext` + SiteStripe com pausa de 3.5–5.5s entre consultas.
3. **Revisão Humana (HITL):**
   - Itens em `AUTO_OK` (match por ISBN) seguem para aplicação.
   - Itens em `REVIEW` (match por título ou não encontrado) exigem aprovação explícita antes de gravar no Concordia.
4. **Preview & Sync:**
   ```bash
   ./venv/bin/python hub.py publish preview-lp-sync --input links_report.json
   ```
   Aplique os atributos aprovados via `concordia_upsert_product_attribute` e sincronize `seller-urls` da `Landing Page`.

---

## Workflow 2 — Portal PoD (Playwright `persistentContext`)

Sem API pública no novo PoD, toda operação usa sessão persistente em `6-publish/.playwright_profile/pod`:
1. **Cadastro de novo livro:** após `5-ship` aprovado, subir PDF de miolo, PDF de capa aberta, ISBN, ficha técnica e preço de capa.
2. **Sincronização de preços:** conferir periodicamente preço de custo/capa no PoD vs. preço cadastrado no Concordia (`concordia_set_product_prices`).
3. **Relatórios de vendas:** extrair relatório mensal de vendas do PoD via Playwright e conciliar entradas financeiras/pedidos no Concordia.

---

## Workflow 3 — Landing Page Builder (Engine `catalogo-backoffice`)

Quando um livro ativo ainda não possui o atributo `Landing Page` no Concordia (ou estiver pobre sem imagens internas):
1. Localizar os PDFs/arquivos do livro em `~/Documents/Editora/LIVROS/<SELO>/` (ou `outputs/<slug>/`).
2. Usar a engine visual em `/Users/gabrielpereira/Desktop/Projetos/Nexus/editora/workspace/catalogo-backoffice/` (ou `./venv/bin/python hub.py publish build-lp-assets --miolo <miolo.pdf> --cover <capa.pdf> --output-dir <pasta>`):
   - `scripts/content/extract_book_pages.py`: extrai as páginas reais do miolo (com `TrimBox`) para `miolo_paginas_imagem/pagina_XXX.png`.
   - `scripts/design/process_pdf_cover.py` + `generate_mockups_python.py` + `generate_catalogue_photo.py`: gera capa recortada e mockups 3D.
   - `scripts/design/color_engine.py`: extrai paleta harmônica da capa (ou aplica `identity-colors` do selo, ex.: Ágora `#1C2A3A` / `#B8864B` / `#FAF7F2`).
   - `scripts/content/extract_text.py` + `generate_full_copy.py`: gera copy rica com capítulos reais (`sample-section`), `interior-section` com as páginas extraídas, `faq-section` e `schema-org`.
3. Subir os assets para o bucket do livro (`concordia_upload_media` / storage) e gravar o YAML em `landing_page_md` via `concordia_upsert_product_attribute`.

### Alternativa OKF — Gerar LP YAML e Planejar Sync FTP direto do Bundle OKF

Para livros em formato OKF-Editorial v1 (`docs/OKF_EDITORIAL_SPEC.md`), sem alterar o contrato YAML atual do storefront:

1. **Planejar espelhamento no FTP do Concordia (`okf/` + `imagens/` + `grafica/` + `_UNIVERSOS/` em sagas) — dry-run por padrão:**
   ```bash
   ./venv/bin/python hub.py publish plan-okf-ftp \
     --book-dir <slug|pasta> \
     [--output <plano.json>] [--selo <selo>] [--no-pdfs] [--no-universe] [--state <estado_anterior.json>]
   ```
   - Emite JSON determinístico com hashes SHA-256 e detecção incremental (`upload` vs. `skip_unchanged` quando `--state` é informado).
2. **Gerar o YAML canônico de Landing Page do storefront a partir do OKF (`index.md` + `editorial/marketing.md` + `assets/`):**
   ```bash
   ./venv/bin/python hub.py publish build-lp-from-okf \
     --book-dir <slug|pasta> \
     [--output <lp_preview.yaml>] [--asset-base-url <url>]
   ```
   - Preserva integralmente as chaves esperadas por `6-publish/lp_builder/generated/*.yaml` (`identity-colors`, `hero-section`, `presentation-section`, `seller-urls`, `sample-section`, `highlights-section`, `interior-section`, `target-audience-section`, `technical-section`, `faq-section`, `cta-final-section`, `schema-org`, `book-folder`, `asset-base-url`).

---

## Workflow 4 — QA de Vitrine (Checklist Final)

Antes de marcar um livro como publicado e sincronizado:
- [ ] Produto ativo no Concordia com ISBN, Autor, Dimensão, Idioma e Selo Editorial corretos.
- [ ] Preço sincronizado entre PoD e Concordia.
- [ ] `Link Amazon` (`amzn.to`), `Link Ecclesiae` e `Link UmLivro` respondendo HTTP 200 e apontando para o ISBN certo.
- [ ] `Landing Page` preenchida e `seller-urls` idêntico aos 3 atributos de link.
- [ ] Imagens/mockups da galeria presentes e sem quebra.
- [ ] **Higiene pós-processamento executada:** arquivos temporários/obsoletos removidos em `outputs/<slug>/` e mídias substituídas excluídas do Storage no Concordia.
