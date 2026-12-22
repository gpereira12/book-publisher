# Especificação Oficial — OKF-Editorial v1

**Identificador do Schema:** `urn:hub-editorial:okf:v1` (`shared/okf.schema.json`, JSON Schema Draft 2020-12)  
**Escopo:** Hub Editorial (`book-publisher`) — selos *Companhia de Jesus*, *Ílios Editorial*, *Edições Coala* e *Crônicas de Eldoria*  
**Status:** Norma Canônica (Retrocompatível com projetos legados em `inputs/`)

---

## 1. Visão Geral e Arquitetura em Três Camadas

O **OKF-Editorial v1** adota o *Open Knowledge Format* (Markdown legível por humanos com frontmatter YAML tipado e links relativos) como **fonte canônica de texto e conhecimento editorial** do Hub, combinando simplicidade na superfície com profundidade industrial nos bastidores.

### Por que OKF na superfície + Motor `shared/` / `book_mcp` por baixo?

1. **Superfície universal (humanos, FTP, Marketing e qualquer IA):** qualquer pessoa ou modelo de IA consegue abrir um livro em texto puro (`index.md`, `manuscrito.md`, `editorial/marketing.md`, `entidades/*.md`) direto do Git ou do FTP do Concordia, sem precisar subir servidores locais ou bancos de dados.
2. **Motor de continuidade profunda por baixo (`shared/` + `book_mcp`):** quando a obra cresce para um romance multi-capítulo ou uma saga de vários volumes, o motor do Hub indexa o mesmo bundle OKF em `.book_index.db` e `.universe_index.db` (SQLite + FTS5 + busca híbrida + Merkle DAG + auditoria temporal de contradições via `book_mcp`). O banco é sempre **derivado** e descartável — nunca a fonte da verdade.
3. **Saídas compiladas e contratos existentes 100% intactos:**
   - A pré-impressão (`3-layout`, `4-cover`, `5-ship`) continua gerando PDF-X/CMYK com `/TrimBox`/`/BleedBox`, 300 DPI, fontes embutidas e EPUB3/CBZ.
   - O storefront continua consumindo o **exato contrato `.yaml`** de Landing Page gerado pelo Hub (`hub.py publish build-lp-from-okf`), sem nenhuma alteração no site.
   - Todos os projetos legados em `inputs/` (`book_config.yaml`, `dossie.yaml`, `texto_original.md`, `verbetes.yaml`, `comic_script.yaml`) continuam operando normalmente, sem migração forçada.

```mermaid
flowchart TD
    subgraph Camada1["Camada 1 — Fonte Canônica OKF (Git de Conteúdo ~10 MB)"]
        U["universos/<saga>/index.md + cronologia.md + universo/**/*.md"]
        B["livros/<slug>/index.md + manuscrito.md ou capitulos/*.md + editorial/*.md + entidades/*.md"]
        M["assets.manifest.yaml (SHA-256 dos binários)"]
    end

    subgraph Camada2["Camada 2 — Índice Derivado & Continuidade (Local / Fora do Git)"]
        OKF["shared/okf.py + shared/okf.schema.json"]
        SYNC["shared/sync_engine.py + shared/knowledge_sync.py"]
        DB[".book_index.db + .universe_index.db (FTS5 + Merkle DAG)"]
        MCP["book_mcp (Busca Híbrida + Auditoria de Continuidade)"]
    end

    subgraph Camada3["Camada 3 — Saídas Compiladas & Distribuição"]
        PRINT["3-layout + 4-cover + 5-ship (PDF-X/CMYK, Capa, EPUB3)"]
        LP["6-publish/okf_lp_bridge.py -> Storefront .yaml (contrato intacto)"]
        FTP["6-publish/okf_ftp_sync.py -> FTP Concordia (okf/ + imagens/ + grafica/)"]
    end

    U --> OKF
    B --> OKF
    OKF --> SYNC
    SYNC --> DB
    DB --> MCP
    B --> PRINT
    B --> LP
    B --> FTP
    M --> FTP
    PRINT --> FTP
```

---

## 2. Estrutura Progressiva de Pastas

O OKF-Editorial v1 escala de forma progressiva: você só cria os diretórios que a complexidade da obra exige.

### 2.1. Nível 1 — Livro Curto ou Ilustrado

Ideal para livros infantis, devocionais, manuais, coletâneas curtas e obras ilustradas com manuscrito único.

```text
inputs/<slug>/
├── index.md                    # Obrigatório (type: book) — metadados, layout, prepress, cover
├── manuscrito.md               # Texto principal (ou manuscrito_revisado.md após 2-edit)
├── assets.manifest.yaml        # Inventário SHA-256 determinístico de assets/ (versionado no Git)
├── editorial/
│   ├── marketing.md            # (type: marketing) Sinopse comercial, ganchos, público, FAQ, CTAs
│   ├── guia-de-estilo.md       # (type: guide) Tom de voz, ortografia, diretrizes de revisão
│   └── ilustracoes.md          # (type: illustrations) Briefing visual e mapa de pranchas
└── assets/                     # Binários pesados (FORA do Git de conteúdo; espelhados no FTP)
    ├── capa.png
    ├── mockup_vitrine.png
    └── ilustracoes/
        ├── prancha_01.png
        └── prancha_02.png
```

**Ordem de precedência do manuscrito único (`shared/okf.py`):**
1. `manuscrito_revisado.md` *(quando `prefer_revised=True`)*
2. `manuscrito.md`
3. `texto_revisado.md` *(fallback legado)*
4. `texto_original.md` *(fallback legado)*

### 2.2. Nível 2 — Livro Longo Multi-Capítulo

Ideal para romances, biografias extensas, tratados teológicos ou livros técnicos com dezenas de capítulos e fichas de entidades.

```text
inputs/<slug>/
├── index.md                    # (type: book) com lista explícita `chapters: [...]`
├── assets.manifest.yaml
├── capitulos/
│   ├── 01-o-chamado.md         # (type: chapter)
│   ├── 02-a-travessia.md       # (type: chapter)
│   └── 03-o-retorno.md         # (type: chapter)
├── entidades/
│   ├── personagens/
│   │   └── irmao-mateus.md     # (type: character)
│   ├── lugares/
│   │   └── abadia-do-vale.md   # (type: location)
│   ├── organizacoes/
│   │   └── ordem-dos-copistas.md
│   └── objetos/
│       └── manuscrito-selado.md
├── editorial/
│   ├── marketing.md
│   ├── guia-de-estilo.md
│   └── revisao.md
└── assets/
    └── ...
```

**Como o motor monta livros multi-capítulo:**
- A ordem oficial dos capítulos vem **exclusivamente** da lista `chapters:` em `index.md` (nunca de ordenação alfabética implícita).
- `assemble_manuscript()` remove o frontmatter YAML de cada capítulo, injeta `<!-- chapter:<uid> title="<title>" -->` quando `uid` existe e ainda não há âncora no corpo, e calcula um `source_sha256` composto determinístico (mantendo o fast-path de indexação incremental quando nenhum capítulo mudou).
- Para diagramação (`3-layout`), o texto montado é materializado em `outputs/<slug>/_build/assembled_manuscript.md` — o Hub **nunca** escreve arquivos temporários dentro de `inputs/`.

### 2.3. Nível 3 — Saga / Universo Compartilhado

Ideal para trilogias, séries literárias e universos ficcionais ou históricos compartilhados (ex.: *Crônicas de Eldoria*).

```text
universos/<universe_slug>/
├── index.md                    # (type: universe) — metadados e visão geral do cânone
├── cronologia.md               # (type: guide) — linha do tempo macro da saga
├── universo/                   # Cânone global herdado automaticamente por todos os volumes
│   ├── personagens/
│   │   ├── index.md            # (type: index)
│   │   └── alaric.md           # (type: character)
│   ├── lugares/
│   │   ├── index.md
│   │   └── cidadela-norte.md   # (type: location)
│   ├── organizacoes/
│   │   └── index.md
│   ├── objetos/
│   │   └── index.md
│   └── conceitos/
│       └── index.md
└── livros/
    ├── vol1-a-aurora/
    │   ├── index.md            # (type: book, universe_uid: ..., volume: 1)
    │   ├── capitulos/
    │   │   ├── 01-prologo.md
    │   │   └── 02-a-vigilia.md
    │   ├── entidades/          # Entidades específicas do vol. 1 (ou sobrescritas locais)
    │   ├── editorial/
    │   └── assets.manifest.yaml
    └── vol2-o-cerco/
        ├── index.md            # (type: book, universe_uid: ..., volume: 2)
        └── ...
```

**Descoberta automática e herança de cânone:**
- `resolve_universe_dir(book_dir)` verifica `universe_dir` explícito no frontmatter de `index.md` ou sobe os diretórios pai/avô buscando um `index.md` com `type: universe`.
- `load_okf_knowledge_payload(book_dir, include_universe=True)` agrega os cards do universo (`universo/{personagens,lugares,organizacoes,objetos,conceitos}/**/*.md`) com os cards locais do livro (`entidades/**/*.md`).
- Em caso de colisão por `uid` ou `name` (case-insensitive), o card local do volume faz merge/sobrescrita limpa sem gerar entidades duplicadas, preservando compatibilidade total com `shared/knowledge_contract.py` (`schema_version: 1`) e `.universe_index.db`.

---

## 3. Contrato de Frontmatter YAML e Âncoras Invisíveis

Todo arquivo `.md` de um bundle OKF inicia com frontmatter YAML delimitado por `---` e é validado contra `shared/okf.schema.json` (`$id: "urn:hub-editorial:okf:v1"`).

### 3.1. Campos Obrigatórios e Extensibilidade

| Campo | Obrigatório | Descrição |
|---|---|---|
| `type` | **Sim** | Classificação semântica do documento (ver tabela 3.2). |
| `title` | **Sim** | Título canônico legível por humanos (em entidades, mapeado para `name` no grafo de conhecimento). |
| *(extensões)* | Não | O schema adota `additionalProperties: true`: campos adicionais editoriais ou de produção são preservados sem erro. |

### 3.2. Valores Oficiais de `type`

| `type` | Onde usar | Papel no Hub |
|---|---|---|
| `book` | `index.md` na raiz do livro | Entrada canônica da obra; substitui ou complementa `book_config.yaml`. |
| `universe` | `index.md` na raiz da saga | Define o cânone raiz de um universo compartilhado. |
| `chapter` | `capitulos/*.md` | Capítulo individual de livro multi-capítulo. |
| `character` | `entidades/` ou `universo/personagens/` | Ficha canônica de personagem (ingerida no SQLite/Merkle). |
| `location` | `entidades/` ou `universo/lugares/` | Ficha canônica de lugar. |
| `organization` | `entidades/` ou `universo/organizacoes/` | Ficha canônica de ordem, instituição, casa ou facção. |
| `object` | `entidades/` ou `universo/objetos/` | Ficha canônica de artefato, relíquia ou item recorrente. |
| `concept` | `entidades/` ou `universo/conceitos/` | Ficha canônica de doutrina, lei, sistema ou conceito. |
| `guide` | `editorial/*.md`, `cronologia.md` | Guia de estilo, cronologia, pesquisa editorial ou manual interno. |
| `marketing` | `editorial/marketing.md` | Fonte de copywriting, público-alvo, FAQ e ganchos (usado pelo Marketing e pela ponte da LP). |
| `illustrations` | `editorial/ilustracoes.md` | Mapa de pranchas, briefings de arte e referências visuais. |
| `index` | `*/index.md` de subpastas | Sumário navegável para humanos e IAs. |

### 3.3. Campos Editoriais Padronizados

| Campo | Tipos aplicáveis | Formato e semântica |
|---|---|---|
| `uid` | Todos | Identificador estável e único (ex.: `book:eldoria-v1`, `ch:01-prologo`, `char:alaric`). Nunca muda mesmo se o arquivo for renomeado. |
| `universe_uid` | `universe`, `book`, entidades | Liga a obra ou entidade a um universo compartilhado (ex.: `universe:eldoria`). |
| `isbn` | `book` | ISBN-13 (ex.: `"9786580303045"`). |
| `selo` | `book`, `universe` | Selo editorial (`companhia-de-jesus`, `ilios`, `coala`, `eldoria` ou nome completo do selo). |
| `volume` | `book` | Inteiro indicando a ordem do volume na saga (ex.: `1`, `2`). |
| `chapters` | `book` | Lista ordenada de caminhos relativos para os capítulos (ex.: `["capitulos/01-prologo.md", ...]`). |
| `aliases` | Entidades | Lista de apelidos, títulos e variações de nome usados para detecção de menções no texto. |
| `claims` | Entidades | Lista de fatos estruturados verificáveis no auditor de continuidade (`predicate`, `scene_uid`, exatamente um de `object_entity` ou `value`, mais temporais opcionais `valid_from_scene_uid` e `valid_to_scene_uid`). O campo `subject` é preenchido automaticamente com o `title` do card. |
| `relationships` | Entidades | Lista de relações direcionadas (`target`, `type`/`kind`, `description` opcional). O campo `source` é preenchido automaticamente com o `title` do card. |
| `attributes` / `state_scene_uid` | Entidades | Mapa de estado da entidade em um ponto da narrativa; quando `attributes` existe, `state_scene_uid` é obrigatório (`shared/knowledge_contract.py`). |
| `asset_refs` | `book`, `chapter`, `marketing`, `illustrations`, entidades | Lista de caminhos relativos dentro de `assets/` (ex.: `["assets/capa.png", "assets/ilustracoes/prancha_01.png"]`) validados pelo linter OKF. |
| `description`, `tags` | Todos | Resumo curto e palavras-chave temáticas para busca, curadoria e marketing. |

> **Compatibilidade com `BookConfig`:** no `index.md` de um livro (`type: book`), o Hub aceita tanto chaves em inglês quanto em português (`title`/`titulo`, `subtitle`/`subtitulo`, `author`/`autor`, `publisher`/`editora`, `year`/`ano`, `city`/`cidade`, `description`/`sinopse`), além dos blocos opcionais `layout`, `prepress`, `cover` e `revisao`. Se `book_config.yaml` coexistir, ele mantém precedência e é enriquecido com os campos OKF de `index.md`.

### 3.4. Exemplos Canônicos de Frontmatter

#### Exemplo A — `index.md` de Livro (`type: book`)

```yaml
---
type: book
uid: book:eldoria-vol1
universe_uid: universe:eldoria
volume: 1
title: A Aurora de Eldoria
subtitle: Crônicas da Primeira Vigília
author: Gabriel Pereira
publisher: Crônicas de Eldoria
selo: Crônicas de Eldoria
isbn: "9786599000001"
year: 2026
language: pt-BR
genre: Fantasia Épica
faixa_etaria: "14+"
description: Em uma fronteira esquecida, um jovem escrivão descobre um selo antigo capaz de reacender a guerra dos reinos.
tags: [fantasia, saga, eldoria, livro-1]
chapters:
  - capitulos/01-a-vigilia.md
  - capitulos/02-a-travessia.md
asset_refs:
  - assets/capa.png
  - assets/mockup_vitrine.png
layout:
  mode: text
  preset: romance
  format: 16x23
  theme: creme
  bleed_mm: 3.0
prepress:
  cmyk: true
  pdfx: true
  min_dpi: 300
cover:
  selo: eldoria
  binding: brochura
  cover_image: assets/capa.png
---

# A Aurora de Eldoria

Resumo editorial, links para [Guia de Estilo](editorial/guia-de-estilo.md),
[Marketing](editorial/marketing.md) e [Personagens](entidades/personagens/alaric.md).
```

#### Exemplo B — Ficha de Entidade (`type: character`) com Claims Temporais

```yaml
---
type: character
uid: char:alaric
universe_uid: universe:eldoria
title: Alaric de Valen
aliases:
  - Alaric
  - O Escrivão do Norte
description: Jovem arquivista da Cidadela Norte encarregado de decifrar o selo perdido.
tags: [protagonista, cidadela-norte]
asset_refs:
  - assets/conceito_alaric.png
state_scene_uid: sc:01-torre
attributes:
  olhos: cinzentos
  ferimento_mao_direita: false
relationships:
  - target: Cidadela Norte
    type: resides_in
  - target: Mestre Corvus
    type: apprentice_of
claims:
  - predicate: possesses_item
    object_entity: Selo de Valen
    scene_uid: sc:01-torre
    valid_from_scene_uid: sc:01-torre
    valid_to_scene_uid: sc:04-emboscada
  - predicate: eye_color
    value: cinzentos
    scene_uid: sc:01-torre
---

## Perfil Narrativo

Alaric cresceu entre pergaminhos e mapas antigos. Evita confrontos diretos, mas
demonstra firmeza moral quando a memória da ordem está ameaçada.
```

#### Exemplo C — `editorial/marketing.md` (`type: marketing`)

```yaml
---
type: marketing
uid: mkt:eldoria-vol1
title: Kit de Marketing — A Aurora de Eldoria
description: Proposta de valor, público-alvo, diferenciais, FAQs e ganchos para redes sociais e Landing Page.
tags: [marketing, lancamento, storefront]
categoria: Fantasia Épica, Ficção Literária
colecao: Crônicas de Eldoria
asset_refs:
  - assets/capa.png
  - assets/mockup_vitrine.png
seller_urls:
  amazon-book: "https://www.amazon.com.br/dp/..."
  umlivro-book: "https://loja.umlivro.com.br/.../p"
  ecclesiae-book: "https://livraria.editoracompanhiadejesus.com.br/..."
highlights:
  - title: Construção de Mundo Imersiva
    subtitle: Mapa, linhagens e história viva
    description: Um universo planejado desde o primeiro volume com rigor de continuidade.
  - title: Edição Colecionável
    subtitle: Papel creme e projeto gráfico dedicado
    description: Tipografia confortável pensada para longas sessões de leitura.
target_audience:
  - title: Leitores de Fantasia Clássica
    subtitle: Aventuras com profundidade moral
    description: Ideal para quem aprecia mundos ricos em tradição, mistério e escolhas reais.
faq:
  - question: Preciso ter lido outro livro antes?
    answer: Não. A Aurora de Eldoria é o volume 1 e serve como porta de entrada completa para a saga.
---

## Ganchos de Divulgação

- **Hook 1 (Mistério):** E se o documento mais perigoso do reino estivesse trancado na biblioteca há trezentos anos?
- **Hook 2 (Visual):** Detalhes da capa e do mapa de Eldoria.

## Citações Prontas para Cards

> "Quem apaga os registros de um povo não precisa vencer nenhuma batalha." — Cap. 1
```

### 3.5. Âncoras Invisíveis de Capítulo e Cena

Para preservar identidade estável de capítulos e cenas ao longo de revisões, reordenações e auditorias de continuidade — sem poluir o livro impresso ou o e-book — o parser (`shared/markdown_scene_parser.py`) reconhece comentários HTML invisíveis em linha própria:

```markdown
<!-- chapter:ch-01-vigilia title="Capítulo 1 — A Vigília" -->
# Capítulo 1 — A Vigília

<!-- scene:sc-01-torre title="Na Torre dos Arquivos" -->
A chuva batia contra os vitrais estreitos da torre enquanto Alaric acendia a lamparina.

<!-- scene:sc-02-mensageiro title="A Chegada do Mensageiro" -->
Três batidas secas ecoaram no portão de carvalho.
```

**Regras das âncoras:**
- Sintaxe aceita: `<!-- chapter:<uid> title="Título opcional" -->` e `<!-- scene:<uid> title="Título opcional" -->` (também aceita `id=<uid>`, ex.: `<!-- scene:id=sc-01-torre -->`).
- Caracteres permitidos no `<uid>`: `[A-Za-z0-9._:-]+`.
- Comentários HTML são ignorados na renderização Markdown/HTML/Typst/EPUB, mantendo o livro final limpo.
- Quando um capítulo OKF não contém `<!-- chapter:... -->` no corpo, mas declara `uid:` no frontmatter, `assemble_manuscript()` injeta a âncora automaticamente na montagem para indexação e auditoria.
- Quando nenhuma âncora existe em textos simples ou legados, o motor mantém o fallback determinístico via UUID5.

---

## 4. Governança: Git de Conteúdo × FTP do Concordia × Storefront

A separação entre **conhecimento textual versionado**, **ativos binários pesados** e **saídas compiladas** evita repositórios inchados (~2 GB de imagens e PDFs) e garante um único fluxo limpo para produção gráfica, loja e marketing.

| Camada | Onde vive | O que guarda | Tamanho típico | Comando oficial |
|---|---|---|---|---|
| **Git de Conteúdo (OKF)** | Repositório Git | Apenas `.md` OKF (`index.md`, `manuscrito.md`, `capitulos/*.md`, `editorial/*.md`, `entidades/*.md`, `universos/**`) + `assets.manifest.yaml` (hashes SHA-256). **Sem** `.png`/`.tif`/`.pdf`/`.db`. | ~10 MB para todo o catálogo | `hub.py okf validate`, `hub.py okf assets-manifest` |
| **Índice Local (Derivado)** | Máquina local (ignorado no Git) | `.book_index.db`, `.universe_index.db`, `outputs/<slug>/_build/` | Reconstruível em segundos | `hub.py okf sync` |
| **FTP do Concordia** | Servidor FTP Concordia | Espelho completo pronto para consumo humano, gráfica e IA: `okf/` + `imagens/` + `grafica/` (+ `_UNIVERSOS/` para sagas) | Binários + OKF espelhado | `hub.py publish plan-okf-ftp --book-dir <slug>` |
| **Storefront (Landing Page)** | Catálogo Web / `6-publish/lp_builder/` | Arquivo `.yaml` no **exato contrato atual do storefront** (`identity-colors`, `hero-section`, `seller-urls`, `presentation-section`, `sample-section`, `target-audience-section`, `technical-section`, `cta-final-section`, etc.) | ~4–15 KB por título | `hub.py publish build-lp-from-okf --book-dir <slug>` |

### 4.1. Estrutura Canônica no FTP do Concordia

O planejador `6-publish/okf_ftp_sync.py` mapeia cada obra para uma árvore previsível no FTP do Concordia:

```text
/<SELO>/
├── _UNIVERSOS/
│   └── <universe_slug>/              # Espelhado automaticamente quando o livro pertence a uma saga
│       ├── index.md
│       ├── cronologia.md
│       └── universo/...
└── <Titulo>/
    ├── okf/                          # Todos os .md do bundle OKF + assets.manifest.yaml
    │   ├── index.md
    │   ├── manuscrito.md (ou capitulos/*.md)
    │   ├── editorial/...
    │   ├── entidades/...
    │   └── assets.manifest.yaml
    ├── imagens/                      # Capa, mockups, pranchas e fotos vindas de assets/
    │   ├── capa.png
    │   ├── mockup_vitrine.png
    │   └── ilustracoes/...
    └── grafica/                      # PDFs finais de outputs/<slug>/pdf e outputs/<slug>/capas
        ├── miolo_cmyk.pdf
        └── capa_aberta.pdf
```

### 4.2. Segurança e Idempotência no Sync

- **Dry-run por padrão:** `hub.py publish plan-okf-ftp --book-dir <slug>` gera apenas o plano JSON determinístico (`total_okf_files`, `total_images`, `total_pdfs`, `total_bytes`, lista de `files` com `local_path`, `remote_path`, `sha256` e `category`), sem enviar nada ao servidor.
- **Upload idempotente:** a execução real (`--execute`, mediante revisão prévia do plano) compara `sha256` para evitar reenvio de arquivos inalterados.
- **Integridade de binários sem Git LFS obrigatório:** `assets.manifest.yaml` versionado no Git garante rastreabilidade criptográfica (SHA-256 + tamanho em bytes) de cada imagem mantida em `assets/` e espelhada no FTP.

### 4.3. Referência Rápida de Comandos (`hub.py`)

```bash
# Criar novo livro já em estrutura OKF (curto ou multi-capítulo)
./venv/bin/python hub.py init --book-dir meu_livro --structure okf --mode text --preset padrao --format 16x23
./venv/bin/python hub.py init --book-dir minha_saga_v1 --structure okf --chapters 12 --mode text --preset romance

# Criar estrutura de saga / universo compartilhado
./venv/bin/python hub.py okf init-universe --universe-dir universos/eldoria --title "Crônicas de Eldoria"

# Migrar livro legado de forma não-destrutiva (nunca altera inputs/)
./venv/bin/python hub.py okf migrate --book-dir cronicas_chinesas_para_pequenos_guerreiros --out-dir outputs/_okf_pilot/cronicas_chinesas_para_pequenos_guerreiros

# Validar bundle OKF (frontmatter, chapters:, links relativos e entidades)
./venv/bin/python hub.py okf validate --book-dir outputs/_okf_pilot/cronicas_chinesas_para_pequenos_guerreiros

# Gerar/atualizar manifesto SHA-256 de assets/
./venv/bin/python hub.py okf assets-manifest --book-dir meu_livro

# Sincronizar índice local (.book_index.db + conhecimento OKF)
./venv/bin/python hub.py okf sync --book-dir meu_livro

# Planejar espelhamento OKF + imagens + PDFs no FTP do Concordia (dry-run)
./venv/bin/python hub.py publish plan-okf-ftp --book-dir meu_livro

# Gerar YAML de Landing Page para o storefront a partir do OKF (contrato intacto)
./venv/bin/python hub.py publish build-lp-from-okf --book-dir meu_livro --output outputs/meu_livro/lp_preview.yaml

# Ver status consolidado (inclui structure, universe_uid, chapters_count e okf_valid)
./venv/bin/python hub.py status --book-dir meu_livro
```

---

## 5. Guia Rápido para Marketing, Murilo e IAs (Direto do FTP)

A grande vantagem do OKF espelhado no FTP do Concordia é que o time de Marketing, o Murilo ou qualquer ferramenta de IA (ChatGPT, Claude, Gemini, automações) pode criar campanhas completas **sem precisar abrir PDFs de gráfica nem instalar o Hub Editorial**.

### 5.1. Onde Encontrar Cada Insumo na Pasta do Livro no FTP

| O que você quer produzir | Arquivos para anexar/ler do FTP |
|---|---|
| **Post único / Legenda de lançamento** | `okf/index.md` + `okf/editorial/marketing.md` + `imagens/mockup_vitrine.*` (ou `capa.*`) |
| **Carrossel educativo / Storytelling (7–10 slides)** | `okf/editorial/marketing.md` + 1 trecho de `okf/manuscrito.md` (ou `okf/capitulos/01-*.md`) + 2–3 artes de `imagens/ilustracoes/` |
| **Roteiro de Reel / TikTok / YouTube Shorts (30–60s)** | `okf/editorial/marketing.md` + `okf/entidades/personagens/*.md` (se ficção) + citações marcantes do manuscrito |
| **Newsletter / E-mail de pré-venda ou lançamento** | `okf/index.md` + `okf/editorial/marketing.md` + links de venda (`seller_urls`) |
| **Artigo de blog / SEO** | `okf/index.md` + `okf/editorial/marketing.md` + capítulos selecionados + `okf/entidades/` (ou `_UNIVERSOS/<saga>/` para contexto amplo) |
| **FAQ de atendimento / SAC / Loja** | `okf/index.md` (ficha técnica, ISBN, formato, faixa etária) + seção `faq` de `okf/editorial/marketing.md` |

### 5.2. Fluxo Prático em 3 Passos

1. **Baixe a pasta `okf/`** (alguns kilobytes em texto puro) e escolha 1 a 4 imagens da pasta `imagens/` no FTP (`/<SELO>/<Titulo>/`).
2. **Envie os arquivos `.md` para a IA de sua preferência** junto com um dos prompts prontos abaixo.
3. **Revise com base no `index.md` e `marketing.md`:** confira se ISBN, título, subtítulo, selo editorial e links de compra batem com o frontmatter canônico (zero invenção de dados técnicos).

### 5.3. Prompts Prontos por Formato

#### Carrossel para Instagram / LinkedIn (8 slides)
```text
Atue como redator editorial do selo indicado em okf/index.md.
Com base EXCLUSIVAMENTE nos arquivos okf/index.md, okf/editorial/marketing.md e nos trechos anexados de okf/manuscrito.md:
1. Crie um carrossel de 8 slides (Slide 1 = gancho forte, Slides 2-6 = desenvolvimento fiel à obra, Slide 7 = prova/diferencial da edição, Slide 8 = CTA com os canais de compra).
2. Sugira qual arquivo da pasta imagens/ combina com cada slide (consulte assets.manifest.yaml).
3. Escreva a legenda final com 3 opções de abertura e hashtags coerentes com o selo.
Não invente dados técnicos que não estejam nos arquivos.
```

#### Roteiro de Reel / Shorts (45 segundos)
```text
Usando okf/index.md, okf/editorial/marketing.md e o trecho anexo do capítulo:
Escreva um roteiro de vídeo vertical de 45 segundos dividido em:
- 0–3s: Gancho visual + frase de impacto
- 3–30s: Desenvolvimento do conflito/ensinamento central (tom fiel ao editorial/guia-de-estilo.md)
- 30–40s: Apresentação física do livro (acabamento, ilustrações, selo)
- 40–45s: CTA direto
Indique cortes visuais usando as imagens listadas em assets.manifest.yaml e texto na tela (máx. 6 palavras por bloco).
```

#### Newsletter + Artigo de Blog + FAQ de Atendimento
```text
Leia okf/index.md e okf/editorial/marketing.md. Produza três entregas consistentes entre si:
1. E-mail de lançamento (assunto + pré-cabeçalho + corpo escaneável + CTA).
2. Artigo de blog de 800 palavras otimizado para SEO sobre o tema central do livro, com 3 subtítulos H2 e chamada natural para a obra ao final.
3. Bloco de 6 perguntas frequentes (FAQ) para o atendimento da loja, usando exatamente o ISBN, formato, faixa etária e canais oficiais presentes em okf/index.md e okf/editorial/marketing.md.
```

---

## 6. Checklist de Qualidade de um Bundle OKF-Editorial v1

Antes de sincronizar um livro para o FTP do Concordia ou gerar sua Landing Page:

- [ ] `index.md` existe na raiz do livro com `type: book`, `title`, `selo` e metadados básicos preenchidos.
- [ ] Em livros multi-capítulo, todos os arquivos listados em `chapters:` existem e estão na ordem exata de leitura.
- [ ] Todos os links Markdown relativos (`[texto](caminho.md)`) e `asset_refs` apontam para arquivos existentes.
- [ ] Fichas em `entidades/` (e `universo/` em sagas) têm `type` válido (`character`, `location`, `organization`, `object`, `concept`), `title`, e claims com `predicate`, `scene_uid` e exatamente `object_entity` ou `value`.
- [ ] `editorial/marketing.md` contém sinopse comercial, destaques, público-alvo e FAQs revisados.
- [ ] `assets.manifest.yaml` está atualizado com os hashes SHA-256 de `assets/`.
- [ ] `./venv/bin/python hub.py okf validate --book-dir <slug>` retorna **0 erros**.
