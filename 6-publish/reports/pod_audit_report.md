# Auditoria de Catálogo PoD (UmLivro) × Concordia (Ativos)

Gerado em: `2026-12-15T05:38:01.709419+00:00`

## Resumo Executivo

- **Ativos no Concordia (`catalogo` + `situacao='A'`):** 70
- **Registros no Portal PoD:** 70
- **Ativos sincronizados (match por ISBN/SKU):** 70
- **Ativos faltando subir no PoD:** 0
- **No PoD mas fora dos Ativos do Concordia (inativos/legados/SKU divergente):** 0
- **Preços OK (alinhados e >= mínimo PoD):** 41
- **Preços abaixo do mínimo PoD (`BELOW_POD_MIN`):** 0
- **Divergência de preço Concordia × PoD (`CONCORDIA_POD_MISMATCH`):** 27
- **Itens com erro de status no PoD (`POD_ERROR`):** 2

> **Nota sobre Preço de Impressão no PoD:** Na conta da Editora Companhia de Jesus no Portal PoD, 
> os campos `custo` e `tabelaValores` retornam vazios em 70/70 livros 
> (modelo de operação por comissão ~30% sobre preço de capa). Em contrapartida, o PoD expõe `precoSugerido` e o endpoint 
> oficial `/validar-preco-capa` (`precoMinimo`), que garante o piso mínimo de impressão/operação permitido para cada ficha técnica.

## 1. Ativos do Concordia faltando subir no PoD

Nenhum livro ativo faltando.

## 2. Alertas de Preço e Status no PoD (Ativos Matched)

| ISBN | Título | Concordia | PoD Venda | Piso PoD (Min/Sug) | Dif. Piso | Repasse Est. (30%) | Flags |
|---|---|---:|---:|---:|---:|---:|---|
| `9786599783432` | A arte de Educar as crianças nas virtudes | R$ 70,00 | R$ 69,90 | R$ 46,90 | R$ 23,00 | R$ 20,97 | CONCORDIA_POD_MISMATCH |
| `9786599037894` | A história de Mateus | R$ 59,90 | R$ 59,90 | R$ 49,90 | R$ 10,00 | R$ 17,97 | POD_ERROR, PENDING_PRICING |
| `9786599783401` | As 12 Camadas da Personalidade | R$ 70,00 | R$ 69,90 | R$ 51,90 | R$ 18,00 | R$ 20,97 | CONCORDIA_POD_MISMATCH |
| `9786580303038` | Bíblia Ilustrada - Gravuras | R$ 99,90 | R$ 85,90 | R$ 85,90 | R$ 0,00 | R$ 25,77 | CONCORDIA_POD_MISMATCH |
| `9786580303250` | Bíblia Ilustrada - Novo Testamento | R$ 120,00 | R$ 102,90 | R$ 102,90 | R$ 0,00 | R$ 30,87 | CONCORDIA_POD_MISMATCH |
| `9786599037832` | Catecismo Ilustrado - Gravuras | R$ 99,90 | R$ 70,90 | R$ 70,90 | R$ 0,00 | R$ 21,27 | CONCORDIA_POD_MISMATCH |
| `9786583247063` | Enciclopédia Ilustrada - Animais da Savana | R$ 50,00 | R$ 39,90 | R$ 39,90 | R$ 0,00 | R$ 11,97 | CONCORDIA_POD_MISMATCH |
| `9786583247001` | Enciclopédia Ilustrada - Bebês e seus acessórios | R$ 50,00 | R$ 39,90 | R$ 39,90 | R$ 0,00 | R$ 11,97 | CONCORDIA_POD_MISMATCH |
| `9786583247094` | Enciclopédia Ilustrada - Corpos Celestes | R$ 50,00 | R$ 39,90 | R$ 39,90 | R$ 0,00 | R$ 11,97 | CONCORDIA_POD_MISMATCH |
| `9786583247070` | Enciclopédia Ilustrada - Dinossauros | R$ 50,00 | R$ 39,90 | R$ 39,90 | R$ 0,00 | R$ 11,97 | CONCORDIA_POD_MISMATCH |
| `9786583247100` | Enciclopédia Ilustrada - Emoções | R$ 50,00 | R$ 39,90 | R$ 39,90 | R$ 0,00 | R$ 11,97 | CONCORDIA_POD_MISMATCH |
| `9786583247049` | Enciclopédia Ilustrada - Instrumentos Musicais | R$ 50,00 | R$ 39,90 | R$ 39,90 | R$ 0,00 | R$ 11,97 | CONCORDIA_POD_MISMATCH |
| `9786583247087` | Enciclopédia Ilustrada - Material Escolar | R$ 50,00 | R$ 39,90 | R$ 39,90 | R$ 0,00 | R$ 11,97 | CONCORDIA_POD_MISMATCH |
| `9786583247032` | Enciclopédia Ilustrada - Natal | R$ 50,00 | R$ 39,90 | R$ 39,90 | R$ 0,00 | R$ 11,97 | CONCORDIA_POD_MISMATCH |
| `9786583247056` | Enciclopédia Ilustrada - Números | R$ 50,00 | R$ 39,90 | R$ 39,90 | R$ 0,00 | R$ 11,97 | CONCORDIA_POD_MISMATCH |
| `9786583247025` | Enciclopédia Ilustrada - Pedras Preciosas | R$ 50,00 | R$ 39,90 | R$ 39,90 | R$ 0,00 | R$ 11,97 | CONCORDIA_POD_MISMATCH |
| `9786583247018` | Enciclopédia Ilustrada - Veículos Meios de Transporte | R$ 50,00 | R$ 39,90 | R$ 39,90 | R$ 0,00 | R$ 11,97 | CONCORDIA_POD_MISMATCH |
| `9786583247117` | Enciclopédia Ilustrada - Volume 1 - Animais | R$ 120,00 | R$ 111,90 | R$ 95,90 | R$ 16,00 | R$ 33,57 | CONCORDIA_POD_MISMATCH |
| `9786599037849` | Escritos Pedagógicos de Dom Bosco | R$ 70,00 | R$ 54,90 | R$ 42,90 | R$ 12,00 | R$ 16,47 | CONCORDIA_POD_MISMATCH |
| `9786599864612` | Escritos Pedagógicos de São João Crisóstomo | R$ 70,00 | R$ 54,90 | R$ 41,90 | R$ 13,00 | R$ 16,47 | CONCORDIA_POD_MISMATCH |
| `9786580303120` | Exercícios Espirituais - Esmolas Espirituais | R$ 50,00 | R$ 50,00 | R$ 47,90 | R$ 2,10 | R$ 15,00 | POD_ERROR |
| `9786599037818` | Exercícios Espirituais: 3 Vias | R$ 140,00 | R$ 118,90 | R$ 104,90 | R$ 14,00 | R$ 35,67 | CONCORDIA_POD_MISMATCH |
| `9786580303151` | Exercícios Espirituais: As 7 Dores de Maria | R$ 50,00 | R$ 39,90 | R$ 33,90 | R$ 6,00 | R$ 11,97 | CONCORDIA_POD_MISMATCH |
| `9786580303168` | Exercícios Espirituais: Ladainha de Nossa Senhora | R$ 50,00 | R$ 39,90 | R$ 35,90 | R$ 4,00 | R$ 11,97 | CONCORDIA_POD_MISMATCH |
| `9786580303069` | Exercícios Espirituais: Primeira Comunhão | R$ 60,00 | R$ 49,90 | R$ 37,90 | R$ 12,00 | R$ 14,97 | CONCORDIA_POD_MISMATCH |
| `9786580303175` | Manual da Verdadeira Devoção a Nossa Senhora | R$ 50,00 | R$ 39,90 | R$ 33,90 | R$ 6,00 | R$ 11,97 | CONCORDIA_POD_MISMATCH |
| `9786598531867` | Murilo Frizanco - Mapa das Emoções | R$ 50,00 | R$ 39,90 | R$ 29,90 | R$ 10,00 | R$ 11,97 | CONCORDIA_POD_MISMATCH |
| `9786599783418` | Os Quatro Temperamentos | R$ 70,00 | R$ 69,90 | R$ 43,90 | R$ 26,00 | R$ 20,97 | CONCORDIA_POD_MISMATCH |
| `9786599864681` | Santa Missa Ilustrada | R$ 110,00 | R$ 79,90 | R$ 50,90 | R$ 29,00 | R$ 23,97 | CONCORDIA_POD_MISMATCH |

## 3. Itens no PoD fora dos Ativos do Concordia

Nenhum item extra no PoD.

## 4. Tabela Completa de Preços (Todos os Ativos Matched)

| ISBN | Título | Págs (PB/Cor) | Concordia | PoD Venda | Mínimo Oficial | Sugerido | Repasse 30% | Flags |
|---|---|---|---:|---:|---:|---:|---:|---|
| `9786599783432` | A arte de Educar as crianças nas virtudes | 128 (128/0) | R$ 70,00 | R$ 69,90 | R$ 46,90 | R$ 46,90 | R$ 20,97 | CONCORDIA_POD_MISMATCH |
| `9786599037894` | A história de Mateus | 144 (144/0) | R$ 59,90 | R$ 59,90 | R$ 49,90 | — | R$ 17,97 | POD_ERROR, PENDING_PRICING |
| `9786599783401` | As 12 Camadas da Personalidade | 144 (144/0) | R$ 70,00 | R$ 69,90 | R$ 51,90 | R$ 51,90 | R$ 20,97 | CONCORDIA_POD_MISMATCH |
| `9786599783449` | Augusta alegria | 100 (100/0) | R$ 49,90 | R$ 49,90 | R$ 40,90 | R$ 40,90 | R$ 14,97 | OK |
| `9786580303038` | Bíblia Ilustrada - Gravuras | 104 (0/104) | R$ 99,90 | R$ 85,90 | R$ 85,90 | R$ 85,90 | R$ 25,77 | CONCORDIA_POD_MISMATCH |
| `9786580303250` | Bíblia Ilustrada - Novo Testamento | 130 (0/130) | R$ 120,00 | R$ 102,90 | R$ 102,90 | R$ 102,90 | R$ 30,87 | CONCORDIA_POD_MISMATCH |
| `9786599864643` | Bíblia Ilustrada de Dom Bosco (Somente Texto) | 296 (296/0) | R$ 109,90 | R$ 109,90 | R$ 79,90 | R$ 79,90 | R$ 32,97 | OK |
| `9786599037832` | Catecismo Ilustrado - Gravuras | 80 (0/80) | R$ 99,90 | R$ 70,90 | R$ 70,90 | R$ 70,90 | R$ 21,27 | CONCORDIA_POD_MISMATCH |
| `9786599864636` | Catecismo Ilustrado - Texto | 208 (208/0) | R$ 99,90 | R$ 99,90 | R$ 61,90 | R$ 61,90 | R$ 29,97 | OK |
| `9786598810610` | Coisas que só mães fazem (Coleção: As Crônicas de Eldoria, Arco: Ecco, o Príncipe das Piadas) | 42 (42/0) | R$ 50,00 | R$ 50,00 | R$ 27,90 | R$ 27,90 | R$ 15,00 | OK |
| `9786599783494` | Coletânea de Mitos I - Nemeia, Pandora, Midas e Icaro | 130 (28/102) | R$ 120,00 | R$ 120,00 | R$ 105,90 | R$ 105,90 | R$ 36,00 | OK |
| `9786598353797` | Enciclopedia Ilustrada - Cores | 28 (0/28) | R$ 50,00 | R$ 50,00 | R$ 39,90 | R$ 39,90 | R$ 15,00 | OK |
| `9786598353773` | Enciclopédia Ilustrada - Animais Aquáticos | 28 (0/28) | R$ 50,00 | R$ 50,00 | R$ 39,90 | R$ 39,90 | R$ 15,00 | OK |
| `9786598353735` | Enciclopédia Ilustrada - Animais da Fazenda | 28 (0/28) | R$ 50,00 | R$ 50,00 | R$ 39,90 | R$ 39,90 | R$ 15,00 | OK |
| `9786583247063` | Enciclopédia Ilustrada - Animais da Savana | 28 (0/28) | R$ 50,00 | R$ 39,90 | R$ 39,90 | R$ 39,90 | R$ 11,97 | CONCORDIA_POD_MISMATCH |
| `9786583247001` | Enciclopédia Ilustrada - Bebês e seus acessórios | 28 (0/28) | R$ 50,00 | R$ 39,90 | R$ 39,90 | R$ 39,90 | R$ 11,97 | CONCORDIA_POD_MISMATCH |
| `9786583247094` | Enciclopédia Ilustrada - Corpos Celestes | 28 (0/28) | R$ 50,00 | R$ 39,90 | R$ 39,90 | R$ 39,90 | R$ 11,97 | CONCORDIA_POD_MISMATCH |
| `9786583247070` | Enciclopédia Ilustrada - Dinossauros | 28 (0/28) | R$ 50,00 | R$ 39,90 | R$ 39,90 | R$ 39,90 | R$ 11,97 | CONCORDIA_POD_MISMATCH |
| `9786598353704` | Enciclopédia Ilustrada - Elementos da Natureza | 28 (0/28) | R$ 50,00 | R$ 50,00 | R$ 39,90 | R$ 39,90 | R$ 15,00 | OK |
| `9786583247100` | Enciclopédia Ilustrada - Emoções | 28 (0/28) | R$ 50,00 | R$ 39,90 | R$ 39,90 | R$ 39,90 | R$ 11,97 | CONCORDIA_POD_MISMATCH |
| `9786598353728` | Enciclopédia Ilustrada - Frutas | 28 (0/28) | R$ 50,00 | R$ 50,00 | R$ 39,90 | R$ 39,90 | R$ 15,00 | OK |
| `9786598353759` | Enciclopédia Ilustrada - Guerreiros da História | 28 (0/28) | R$ 50,00 | R$ 50,00 | R$ 39,90 | R$ 39,90 | R$ 15,00 | OK |
| `9786598353742` | Enciclopédia Ilustrada - Insetos | 28 (0/28) | R$ 50,00 | R$ 50,00 | R$ 39,90 | R$ 39,90 | R$ 15,00 | OK |
| `9786583247049` | Enciclopédia Ilustrada - Instrumentos Musicais | 28 (0/28) | R$ 50,00 | R$ 39,90 | R$ 39,90 | R$ 39,90 | R$ 11,97 | CONCORDIA_POD_MISMATCH |
| `9786583247087` | Enciclopédia Ilustrada - Material Escolar | 28 (0/28) | R$ 50,00 | R$ 39,90 | R$ 39,90 | R$ 39,90 | R$ 11,97 | CONCORDIA_POD_MISMATCH |
| `9786583247032` | Enciclopédia Ilustrada - Natal | 28 (0/28) | R$ 50,00 | R$ 39,90 | R$ 39,90 | R$ 39,90 | R$ 11,97 | CONCORDIA_POD_MISMATCH |
| `9786583247056` | Enciclopédia Ilustrada - Números | 28 (0/28) | R$ 50,00 | R$ 39,90 | R$ 39,90 | R$ 39,90 | R$ 11,97 | CONCORDIA_POD_MISMATCH |
| `9786598353711` | Enciclopédia Ilustrada - Ofícios | 28 (0/28) | R$ 50,00 | R$ 50,00 | R$ 39,90 | R$ 39,90 | R$ 15,00 | OK |
| `9786583247025` | Enciclopédia Ilustrada - Pedras Preciosas | 28 (0/28) | R$ 50,00 | R$ 39,90 | R$ 39,90 | R$ 39,90 | R$ 11,97 | CONCORDIA_POD_MISMATCH |
| `9786583247018` | Enciclopédia Ilustrada - Veículos Meios de Transporte | 28 (0/28) | R$ 50,00 | R$ 39,90 | R$ 39,90 | R$ 39,90 | R$ 11,97 | CONCORDIA_POD_MISMATCH |
| `9786598353766` | Enciclopédia Ilustrada - Veículos Militares | 28 (0/28) | R$ 50,00 | R$ 50,00 | R$ 39,90 | R$ 39,90 | R$ 15,00 | OK |
| `9786583247117` | Enciclopédia Ilustrada - Volume 1 - Animais | 66 (0/64) | R$ 120,00 | R$ 111,90 | R$ 95,90 | R$ 95,90 | R$ 33,57 | CONCORDIA_POD_MISMATCH |
| `9786598531836` | Entender a oração do Pai-Nosso mudou a minha vida e pode mudar a sua também | 104 (104/0) | R$ 49,90 | R$ 49,90 | R$ 41,90 | R$ 41,90 | R$ 14,97 | OK |
| `9786599037849` | Escritos Pedagógicos de Dom Bosco | 112 (112/0) | R$ 70,00 | R$ 54,90 | R$ 42,90 | R$ 42,90 | R$ 16,47 | CONCORDIA_POD_MISMATCH |
| `9786599864612` | Escritos Pedagógicos de São João Crisóstomo | 104 (104/0) | R$ 70,00 | R$ 54,90 | R$ 41,90 | R$ 41,90 | R$ 16,47 | CONCORDIA_POD_MISMATCH |
| `9786580303106` | Exercícios Espirituais - A Prática da Oração | 50 (0/50) | R$ 50,00 | R$ 50,00 | R$ 48,90 | R$ 48,90 | R$ 15,00 | OK |
| `9786580303137` | Exercícios Espirituais - Esmolas Corporais | 42 (0/42) | R$ 50,00 | R$ 50,00 | R$ 43,90 | R$ 43,90 | R$ 15,00 | OK |
| `9786580303120` | Exercícios Espirituais - Esmolas Espirituais | 48 (0/48) | R$ 50,00 | R$ 50,00 | R$ 47,90 | — | R$ 15,00 | POD_ERROR |
| `9786580303052` | Exercícios Espirituais - Jejum e Mortificação | 52 (0/52) | R$ 50,00 | R$ 50,00 | R$ 49,90 | R$ 49,90 | R$ 15,00 | OK |
| `9786580303243` | Exercícios Espirituais - Meditações Eucarísticas | 102 (43/59) | R$ 69,90 | R$ 69,90 | R$ 66,90 | R$ 66,90 | R$ 20,97 | OK |
| `9786580303144` | Exercícios Espirituais - Quaresma | 172 (131/41) | R$ 106,90 | R$ 106,90 | R$ 106,90 | R$ 106,90 | R$ 32,07 | OK |
| `9786580303113` | Exercícios Espirituais - Via Sacra | 66 (0/66) | R$ 58,90 | R$ 58,90 | R$ 58,90 | R$ 58,90 | R$ 17,67 | OK |
| `9786599037818` | Exercícios Espirituais: 3 Vias | 426 (426/0) | R$ 140,00 | R$ 118,90 | R$ 104,90 | R$ 104,90 | R$ 35,67 | CONCORDIA_POD_MISMATCH |
| `9786580303151` | Exercícios Espirituais: As 7 Dores de Maria | 40 (33/7) | R$ 50,00 | R$ 39,90 | R$ 33,90 | R$ 33,90 | R$ 11,97 | CONCORDIA_POD_MISMATCH |
| `9786580303168` | Exercícios Espirituais: Ladainha de Nossa Senhora | 40 (27/13) | R$ 50,00 | R$ 39,90 | R$ 35,90 | R$ 35,90 | R$ 11,97 | CONCORDIA_POD_MISMATCH |
| `9786580303236` | Exercícios Espirituais: Ladainha do Sagrado Coração de Jesus | 40 (18/22) | R$ 50,00 | R$ 50,00 | R$ 37,90 | R$ 37,90 | R$ 15,00 | OK |
| `9786580303069` | Exercícios Espirituais: Primeira Comunhão | 84 (84/0) | R$ 60,00 | R$ 49,90 | R$ 37,90 | R$ 37,90 | R$ 14,97 | CONCORDIA_POD_MISMATCH |
| `9786580303199` | Exercícios Espirituais: Santo Rosário | 80 (60/20) | R$ 60,00 | R$ 60,00 | R$ 50,90 | R$ 50,90 | R$ 18,00 | OK |
| `9786598531881` | Luto e Fé | A História do Bebê Matias | 156 (156/0) | R$ 59,90 | R$ 59,90 | R$ 51,90 | R$ 51,90 | R$ 17,97 | OK |
| `9786580303045` | Manual da Confissão | 42 (0/42) | R$ 50,00 | R$ 50,00 | R$ 43,90 | R$ 43,90 | R$ 15,00 | OK |
| `9786580303175` | Manual da Verdadeira Devoção a Nossa Senhora | 40 (33/7) | R$ 50,00 | R$ 39,90 | R$ 33,90 | R$ 33,90 | R$ 11,97 | CONCORDIA_POD_MISMATCH |
| `9786580303090` | Manual das 8 Regras da Fé | 51 (0/51) | R$ 50,00 | R$ 50,00 | R$ 49,90 | R$ 49,90 | R$ 15,00 | OK |
| `9786580303229` | Manual do Corpo Místico de Cristo | 40 (21/19) | R$ 50,00 | R$ 50,00 | R$ 36,90 | R$ 36,90 | R$ 15,00 | OK |
| `9786580303083` | Manual dos Dons | 58 (0/58) | R$ 53,90 | R$ 53,90 | R$ 53,90 | R$ 53,90 | R$ 16,17 | OK |
| `9786580303212` | Manual dos Efeitos da Eucaristia | 40 (17/23) | R$ 50,00 | R$ 50,00 | R$ 37,90 | R$ 37,90 | R$ 15,00 | OK |
| `9786580303205` | Manual dos Milagres Eucarísticos | 64 (31/33) | R$ 50,00 | R$ 50,00 | R$ 47,90 | R$ 47,90 | R$ 15,00 | OK |
| `9786580303076` | Manual dos Sacramentos | 58 (0/58) | R$ 53,90 | R$ 53,90 | R$ 53,90 | R$ 53,90 | R$ 16,17 | OK |
| `9786598531843` | Mary Lopes - Espaço entre lugares | 126 (126/0) | R$ 59,90 | R$ 59,90 | R$ 45,90 | R$ 45,90 | R$ 17,97 | OK |
| `9786599864674` | Minhas Primeiras Orações | 58 (0/58) | R$ 53,90 | R$ 53,90 | R$ 53,90 | R$ 53,90 | R$ 16,17 | OK |
| `9786599783456` | Mitologia - Hércules e o Leão de Nemeia | 40 (33/7) | R$ 50,00 | R$ 50,00 | R$ 33,90 | R$ 33,90 | R$ 15,00 | OK |
| `9786599783463` | Mitologia - Midas e o Toque Dourado | 40 (33/7) | R$ 50,00 | R$ 50,00 | R$ 33,90 | R$ 33,90 | R$ 15,00 | OK |
| `9786599783470` | Mitologia - Pandora e a caixa dourada | 44 (37/7) | R$ 50,00 | R$ 50,00 | R$ 35,90 | R$ 35,90 | R$ 15,00 | OK |
| `9786598531812` | Mitologia - Perseu e a Maldição da Medusa | 48 (41/7) | R$ 50,00 | R$ 50,00 | R$ 36,90 | R$ 36,90 | R$ 15,00 | OK |
| `9786599783487` | Mitologia - Ícaro e as Asas de Cera | 46 (33/7) | R$ 50,00 | R$ 50,00 | R$ 33,90 | R$ 33,90 | R$ 15,00 | OK |
| `9786598531867` | Murilo Frizanco - Mapa das Emoções | 56 (56/0) | R$ 50,00 | R$ 39,90 | R$ 29,90 | R$ 29,90 | R$ 11,97 | CONCORDIA_POD_MISMATCH |
| `9786598810603` | O Oásis da Memória Perdida (Coleção: Crônicas de Eldoria, Arco: Samira, a Dançarina das Miragens) | 54 (54/0) | R$ 50,00 | R$ 50,00 | R$ 29,90 | R$ 29,90 | R$ 15,00 | OK |
| `9786599783418` | Os Quatro Temperamentos | 108 (108/0) | R$ 70,00 | R$ 69,90 | R$ 43,90 | R$ 43,90 | R$ 20,97 | CONCORDIA_POD_MISMATCH |
| `9786599864681` | Santa Missa Ilustrada | 96 (0/96) | R$ 110,00 | R$ 79,90 | R$ 50,90 | R$ 50,90 | R$ 23,97 | CONCORDIA_POD_MISMATCH |
| `9786598531898` | Te Encontro no Céu | 280 (280/0) | R$ 79,90 | R$ 79,90 | R$ 79,90 | R$ 79,90 | R$ 23,97 | OK |
| `9786599783425` | Vivendo na Borda | 144 (144/0) | R$ 70,00 | R$ 70,00 | R$ 49,90 | R$ 49,90 | R$ 21,00 | OK |
