# 6-Publish — Operações de Catálogo & Distribuição

Módulo pós-`5-ship` do Hub Editorial responsável por manter o catálogo ativo sincronizado com os canais de venda, Concordia e Portal PoD.

## Pré-requisito no Concordia

O MCP `concordia_concordia` precisa de um token com permissão de leitura e escrita para `/produtos` e `/produtos/attributes` (configure via `concordia_setup_auth`).

## Comandos

```bash
# 0. CBL (Cadastro de ISBN sem código de barras + geração local do barcode)
./venv/bin/python hub.py publish login-cbl
./venv/bin/python hub.py publish init-cbl-manifest --book-dir <slug>
./venv/bin/python hub.py publish register-cbl --manifest 6-publish/cbl_manifests/<slug>.yaml [--execute]
./venv/bin/python hub.py publish apply-isbn --book-dir <slug> --isbn <ISBN-13>

# 1. Login único na conta da Editora na Amazon (salva sessão persistente local)
./venv/bin/python hub.py publish login-amazon

# 2. Coletar links faltantes para produtos ativos
./venv/bin/python hub.py publish collect-links \
  --input catalog_input.json \
  --output links_report.json

# 3. Visualizar diff de sincronização do bloco seller-urls na Landing Page
./venv/bin/python hub.py publish preview-lp-sync --input links_report.json
```

## Formato do `catalog_input.json`

Lista de objetos (apenas produtos ativos exportados do Concordia):

```json
[
  {
    "uuid": "019...",
    "nome": "Te Encontro no Céu",
    "isbn": "9786598531898",
    "autor": "Vários",
    "links": {
      "amazon": "https://amzn.to/4sRbQgS",
      "ecclesiae": "",
      "umlivro": "https://loja.umlivro.com.br/te-encontro-no-ceu-7466635/p"
    },
    "landing_page_yaml": "..."
  }
]
```

## Saída (`links_report.json`)

- `auto_ok`: canais encontrados com **match exato de ISBN** (prontos para aplicar).
- `review`: canais encontrados apenas por título/autor ou não encontrados (exigem revisão HITL).
