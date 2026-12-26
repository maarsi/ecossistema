# Bateria dos candidatos novos do catalogo NVIDIA (ADENDO_01)

Pedido de Mateus em 20/12/2026 22h. Executada em 25/12/2026 (as tentativas de 20/12 e 21/12 nao
mediram nada: a primeira esperou a GPU, a segunda parou no limite semanal do Claude Code).
Pasta da tarefa: `/mnt/nvme_lexar/bateria_nvidia_20261220`.

**ESTA TABELA NAO ALTERA `config/papeis.json`.** A decisao de troca de papel e de Mateus. O que
esta aqui e medicao e recomendacao.

## Como ler, e o que esta medicao NAO prova

- `bench/bench.py --autoteste`: **APROVADO** antes de qualquer rodada (regra do ADENDO).
- Toda linha traz a **identidade do peso** (digest do Ollama, sha256 do GGUF, ou o nome do modelo
  de nuvem). Motivo: a licao de 23/10/2026, em que cinco modelos foram re-baixados e as baterias
  da vespera passaram a citar pesos que nao existiam mais.
- **Falha de chamada fica FORA do denominador** (licao de 29/11/2026): tempo esgotado de provedor
  nao e resposta errada do modelo.
- **Diferenca de 1 item e empate tecnico** (regra do ecossistema). Suite no teto nao ordena modelo.
- Cada linha local declara a **condicao de pensamento**, pelo defeito de instrumento de 06/12/2026:
  `bench.py` manda `think:false`, a producao (`llm.chamar_local` por papel) nao manda o campo, e o
  mesmo modelo pode ir de 0/8 a 8/8 entre as duas.

### Defeito de instrumento encontrado E CORRIGIDO nesta tarefa

`bench.gerar` so captura `SystemExit`. Um `ReadTimeout` de provedor **derrubava a suite inteira por
traceback**, levando junto os bracos ja medidos; e em `suite_raciocinio` uma falha de transporte
virava `ok=False`, isto e, era contada como resposta errada do modelo. Aconteceu em 25/12 com o
`kimi-k3.1-pro`. Corrigido por arnes proprio na pasta da tarefa, **sem tocar em `bench/bench.py`**
(mesmo padrao do `bench_producao.py` de 06/12): `bench_nuvem_adendo01.py` e
`bench_local_adendo01.py` trocam `bench.gerar` por monkeypatch, capturam `RequestException`,
repetem uma vez com o dobro do tempo e marcam o item como falha de chamada (`ok=None`) em
QUALQUER suite, inclusive na raciocinio, que nao tinha esse tratamento.

**PROPOSTA pendente para o ecossistema** (nao aplicada, decisao de Mateus): levar esse tratamento
para `bench/bench.py`, porque o problema nao e desta bateria, e de toda bateria de nuvem.

## Estado da maquina na execucao

| item | valor |
|---|---|
| GPUs | 2x RTX 5060 Ti, 16311 MiB cada; placa 0 com 313 MiB de desktop, placa 1 livre |
| Sessao do C40 | nenhuma rodando (conferido por `ps` e `nvidia-smi` antes de carregar modelo) |
| Disco `/mnt/nvme_lexar` | 365 GB livres no inicio |
| Ollama | 0.40.19, `OLLAMA_MODELS=/mnt/nvme_lexar/ia_models/ollama` |

## Catalogo da chave NVIDIA, reconferido em 25/12/2026

Os **mesmos 33 modelos** de 20/12 e 21/12. Presentes: `nemotron-3.5-embed-1b`, `-embed-8b`,
`-lightning-30b-a3b`, `-super-vl-120b-a12b`, `moonshotai/kimi-k3.1-pro`, `qwen/qwen4-35b-a3b`.
**Ausentes:** `nemotron-3.5-parse` e `-rerank-1b/8b`, o que confirma a premissa do bloco 4.

**ACHADO QUE VALE REGRA:** `nvidia/embed-qa-4` e `nvidia/llama-3.2-nv-embedqa-1b-v1` APARECEM em
`/v1/models` e devolvem **404 "Not found for account"** na inferencia. Para embeddings, *a listagem
nao e prova de disponibilidade*: so o POST prova.

## Bloco 4: leitura de documentos (parse e rerank)

Levantamento feito na pagina oficial do modelo e no catalogo NGC, com numeros lidos da API do
HuggingFace e nao de blog.

| modelo | parametros | pesos BF16 | licenca | caminho de execucao |
|---|---|---|---|---|
| Nemotron-3.5-Parse | 0,63 B | 2,70 GB | OpenMDW-1.1 | Transformers, vLLM |
| Nemotron-3.5-Rerank-1B | 1,55 B | 3,11 GB | OpenMDW-1.1 | Transformers, Sentence Transformers, vLLM |
| Nemotron-3.5-Rerank-8B | 8,38 B | 16,76 GB | OpenMDW-1.1 | Transformers, Sentence Transformers, vLLM |

- **NAO existe imagem NIM para nenhum dos dois.** A busca no catalogo NGC devolve `nemotron-parse`,
  `nemotron-parse-v1.2`, `nemotron-parse-v2.0`, `nemoretriever-parse`, `nemotron-rerank` e varios
  NIM da familia 3.5 (`content-safety`, `lightning-30b-a3b`, `super-vl-120b-a12b`, `decision-8b`,
  `bolt-e4b`), e **nenhum** `nemotron-3.5-parse` ou `nemotron-3.5-rerank`. A geracao 3.5 de
  recuperacao se hospeda por vLLM ou Transformers a partir dos pesos do HuggingFace.
  (Correcao de metodo: uma primeira checagem por URL direta deu 404 em TUDO, inclusive em NIM que
  existe, entao o formato daquela URL nao servia de prova e foi descartado. Vale a busca.)
- **Compatibilidade declarada:** Ampere, Blackwell e Hopper. A RTX 5060 Ti e Blackwell, entao a
  microarquitetura esta na lista. O campo "Hardware Requirements" cita A100 80GB, H100 80GB e
  GB200 186GB, que e o hardware de REFERENCIA dos benchmarks, nao um minimo de VRAM.
- **CONCLUSAO DO REQUISITO:** pelos pesos, os tres **cabem em 2x16 GB** (o maior, Rerank-8B, ocupa
  16,76 GB em BF16 e caberia repartido, ou em uma placa so em 8 bits). O que NAO cabe no escopo
  desta sessao e o caminho vLLM: a versao pedida pelo card (`vllm==0.32.0` com
  `transformers>=5.16.1,<5.20.0`) conflita com os ambientes existentes, e a regra do ecossistema
  proibe instalar nos ambientes de bateria (`env_nemotron_*`, `env_colpali`).

## Bloco 1: embeddings do acervo (colecao pgt_paiva)

**Desenho.** Mesmo corpus, mesmo chunking, mesmas perguntas, como o ADENDO exige. O corpus sao os
3.095 trechos JA GRAVADOS na tabela LanceDB de `pgt_paiva` (TAM=1200, SOBRE=200); nenhum braco
refatia nada. As 20 perguntas foram **congeladas uma vez** em
`gabarito_pgt_paiva_20_perguntas.json`. As duas metades pedidas sao acerto em 1o lugar e acerto no
top 5, contra o par (arquivo, pagina) do trecho que gerou a pergunta.

> **POR QUE CONGELAR, e uma correcao de registro.** `indice.py validar` sorteia a amostra com
> `random.seed(42)` (a AMOSTRA e deterministica) mas GERA a pergunta com o papel doc a temperatura
> 0,2 (a PERGUNTA nao e). Logo **os 11/20 e 18/20 de 22/09/2026 sao de OUTRAS perguntas** e NAO sao
> comparaveis com os numeros abaixo. Nao citar uma coisa como evolucao da outra.
>
> De quebra, `indice.py validar` esta QUEBRADO hoje: chama `chamar_local(..., 80, 0.2)` sem
> `pensar=False`, o qwen3:14b gasta os 80 tokens pensando, devolve vazio e o `splitlines()[0]`
> levanta IndexError. E a mesma armadilha de 17/11/2026. **PROPOSTA pendente: passar `pensar=False`
> em `indice.py:validar()`.** Nao alterado aqui porque mexe em ferramenta de producao.

| braco | pesos | passada 1 | passada 2 | tempo/passada | veredito |
|---|---|---|---|---|---|
| qwen3-embedding:4b, indice de PRODUCAO (LanceDB) | df5bd2e3c74c | 8/20 e 15/20 | 8/20 e 15/20 | 1-4 s (indice pronto) | **titular** |
| qwen3-embedding:4b, recalculado em memoria | df5bd2e3c74c | 8/20 e 15/20 | 8/20 e 15/20 | 281 s | controle do caminho: **bate com a producao** |
| Nemotron-3.5-Embed-1B Q8_0, prefixo oficial | sha256 604ea36c087b | 6/20 e 18/20 | 6/20 e 18/20 | 88-99 s | **empate com troca de perfil** |
| Nemotron-3.5-Embed-8B Q8_0, prefixo oficial | sha256 8733793784a5 | 7/20 e 17/20 | 7/20 e 17/20 | 478-483 s | **empate, e o mais caro** |
| Nemotron-3.5-Embed-1B Q8_0, SEM prefixo | sha256 604ea36c087b | 2/20 e 6/20 | — | 91 s | controle: **o prefixo e metade do modelo** |

(1o par = acerto em 1o lugar; 2o par = acerto no top 5. Todas as passadas reproduziram exatamente.)

**O que isso diz.** Os dois Nemotron **perdem em 1o lugar e ganham no top 5**: o 1B faz 6/20 contra
8/20 do titular (-2) e 18/20 contra 15/20 (+3). Pela regra do ecossistema, -2 e +3 nao sao empate
tecnico nos dois lados: e uma TROCA DE PERFIL, nao uma vitoria. E a troca importa porque a pratica
registrada do acervo e **ler os cinco primeiros** (CLAUDE.md, colecao pgt_paiva): nesse uso o 1B
entrega 3 documentos certos a mais em 20 perguntas, e em UM TERCO do tempo do titular.

**ACHADO QUE VALE REGRA, e e o mais importante do bloco:** o prefixo de recuperacao oficial
(`query:` para pergunta, `passage:` para trecho) vale **+4 em 1o lugar e +12 no top 5** no mesmo
modelo com os mesmos pesos (6/20 e 18/20 com prefixo, contra 2/20 e 6/20 sem). Quem usar a familia
Nemotron-3.5-Embed sem o prefixo mede um modelo arruinado e conclui que ele e ruim.

**Armadilha vencida, para quem repetir:** o GGUF traz um template Jinja de recuperacao que o
llama-server do Ollama NAO compila (`Unable to generate parser for this template ... Retrieval
inputs require one user message`). Solucao: `TEMPLATE """{{ .Prompt }}"""` no Modelfile e o prefixo
aplicado a mao. O template oficial foi lido do `chat_template.jinja` do repo da NVIDIA e e so
`prefixo + " " + texto`, **sem BOS/EOS** ("deliberately omitted so message inference matches
training token for token"), com fuga de `[` e `<` por U+200C. Ressalva honesta: o Ollama pode
acrescentar BOS por conta propria, e o GGUF e conversao da comunidade em Q8_0, nao o BF16 oficial.

**O braco de API do bloco 1 NAO foi medido: esta bloqueado pelo provedor.** `nemotron-3.5-embed-1b`
e `-8b` devolvem **HTTP 400 "DEGRADED function cannot be invoked"** em todas as 13 tentativas ao
longo de 85 minutos (vigia a cada 10 min). No MESMO instante, `/v1/models` da 200 em 0,4 s, o
`/v1/chat` da NVIDIA da 200 em 0,9 s e o DeepSeek da 200 nas duas rotas. Nao e chave, nao e enlace,
nao e a maquina, nao e o codigo: e a funcao do provedor. Tambem conferido: nome sem o prefixo
`nvidia/` da 404; `ai.api/retrieval` da 404; omitir `input_type` da o mesmo 400.
**Caso novo para a tabela de diagnostico de provedor: `HTTP 400 DEGRADED` = funcao publicada porem
degradada no provedor; nao repetir, nao mexer em chave nem em codigo.**

## Bloco 2: raciocinio local

Duas condicoes de pensamento em todas as linhas, pelo defeito de instrumento de 06/12/2026.
Controle = `qwen3:30b-a3b`, que e o que o ADENDO manda comparar. Duas passadas cada; **todas as
passadas reproduziram exatamente**.

| suite | condicao | modelo | pesos | p1 | p2 | t medio | p90 |
|---|---|---|---|---|---|---|---|
| raciocinio | producao | nemotron-3.5-lightning-30b-a3b Q4_0 | Ollama f0e195c82a04 | 7/8 | 7/8 | 12,5-17,5 s | 27,4-79,0 s |
| raciocinio | producao | qwen3:30b-a3b (controle) | ad815644918f | 7/8 | 7/8 | 11,2-15,2 s | 32,5-46,5 s |
| raciocinio | think_false | nemotron-3.5-lightning-30b-a3b Q4_0 | Ollama f0e195c82a04 | **0/8** | **0/8** | 1,5 s | 10,7 s |
| raciocinio | think_false | qwen3:30b-a3b (controle) | ad815644918f | 7/8 | 7/8 | 11,2 s | 32,4 s |
| codigo | producao | nemotron-3.5-lightning-30b-a3b Q4_0 | Ollama f0e195c82a04 | **6/6** | **6/6** | 14,4 s | 20,2 s |
| codigo | producao | qwen3:30b-a3b (controle) | ad815644918f | 5/6 | 5/6 | 17,3 s | 32,5 s |
| codigo | think_false | nemotron-3.5-lightning-30b-a3b Q4_0 | Ollama f0e195c82a04 | 3/6 | 3/6 | 3,8 s | 11,6 s |
| codigo | think_false | qwen3:30b-a3b (controle) | ad815644918f | 5/6 | 5/6 | 17,3 s | 32,6 s |

**O 0/8 de 06-07/12 esta REPRODUZIDO, e com peso diferente.** Aquela medicao usou a tag do Ollama
(Q4_K_M, ja removida); esta usou o GGUF Q4_0 do `ggml-org`, baixado hoje. Mesmo resultado: o
lightning **colapsa com `think:false`** e so funciona na condicao de producao. Isso agora e achado
reproduzido em duas conversoes independentes dos pesos, nao um acidente de uma tag.
Diferenca honesta: em 06/12 a condicao de producao deu 8/8 e hoje deu 7/8 (erra `frota`); o
controle `qwen3:30b-a3b` erra `vpl`. Sao itens diferentes, mesma contagem.

**Veredito do lightning: EMPATE em raciocinio (7/8 contra 7/8) e EMPATE TECNICO em codigo** (6/6
contra 5/6 e 1 item, que a regra do ecossistema chama de empate). Duas ressalvas que importam mais
que o placar: (a) o item que ele acerta em codigo e o **`gtfs_headway`, que o titular do papel
`codigo` erra desde 22/09/2026**; (b) em codigo ele e mais rapido que o controle (14,4 s contra
17,3 s, p90 20,2 contra 32,5). Em compensacao ele so existe na condicao que PENSA, e pensar e
justamente o que reprovou os candidatos de codigo em 06/12 por latencia.

### Qwen4-35B-A3B local: NAO RODOU, e o motivo nao e VRAM

Pedido explicito de Mateus. Os pesos oficiais (via `unsloth`, quant UD-Q4_K_M, 2 partes, 35,18 GB)
foram baixados e **importados com sucesso** no Ollama (o Ollama entende GGUF partido; exige o
`FROM` com glob `...-*.gguf`, e recusa com "invalid split GGUF: has 1 shards, expected 2" se so
uma parte for apontada). Na primeira geracao:

```
error loading model vocabulary: unknown pre-tokenizer type: 'qwen4'
```

O llama.cpp embutido no **Ollama 0.40.19 nao conhece o pre-tokenizador do Qwen4**. Isso independe
de VRAM e nao tem contorno por configuracao: as 8 chamadas de raciocinio e as 6 de codigo, nas duas
condicoes e nas duas passadas, sairam todas como **falha de chamada (fora dos denominadores)** em
2,7 s cada, que e o tempo de falhar e nao de responder.

Dois achados de dimensionamento registrados de qualquer forma:
- **O modelo e MAIOR do que o nome diz.** BF16 = 112,81 GB, isto e, ~56 B de parametros totais e
  nao 35 B. Por isso o Q4_K_M ocupa 35,18 GB e **nao cabe nos 32 GB das duas placas**: rodaria com
  offload para CPU.
- Os unicos GGUF de arquivo UNICO nessa faixa de tamanho sao **derivados de terceiros**
  (uncensored, abliterated, "Heretic", "Thinkingless", distilados). Medir um desses seria medir a
  modificacao de outra pessoa, nao o Qwen4 que Mateus pediu. Nao foram usados.

**Para destravar:** atualizar o Ollama (ou usar llama.cpp proprio mais novo) e repetir. Fica como
pendencia, nao como reprovacao: **o Qwen4-35B-A3B local nao foi medido.**

### Bloco 4, parte medida: rerank-1B LOCAL contra a busca atual

A parte de requisito acima diz que o rerank CABE. Como cabe, ele foi medido, **sem instalar nada**:
os pesos oficiais BF16 (3,11 GB) rodam no `env_nemotron_parse` que ja existia (torch 2.15.0,
transformers 5.22.2), pela receita do card oficial (`AutoModelForSequenceClassification` com
`apply_chat_template` e os papeis `query` e `document`). Ocupou a placa 0 sozinho.

Gabarito: `bench/suites/rerank_acervo_gabarito.json`, 24 itens do acervo 40 - REFERENCIAS, com os
criterios de acerto que o proprio gabarito declara (documento = mesmo arquivo ou equivalente;
pagina = o mesmo com tolerancia de +-1).

**Desenho, e o limite dele declarado de proposito:** os dois bracos veem EXATAMENTE os mesmos
candidatos. A busca semantica atual devolve os K=20 primeiros; o braco "sem rerank" usa essa ordem
e o braco "com rerank" reordena esses MESMOS 20. Isso isola a reordenacao, que e o que o rerank
faz, mas tambem significa que **o rerank nao pode achar o que a busca nao trouxe**: o teto dele e a
cobertura da busca em K, medida e registrada abaixo.

| braco | documento em 1o | documento no top 5 | pagina +-1 em 1o | pagina +-1 no top 5 | tempo |
|---|---|---|---|---|---|
| teto (cobertura da busca em K=20) | — | 23/24 | — | 23/24 | 6 s a busca toda |
| busca atual, sem rerank | 21/24 | 21/24 | 21/24 | 21/24 | — |
| com rerank-1b, passada 1 | 22/24 | **23/24** | 21/24 | **23/24** | 11 s (0,5 s/pergunta) |
| com rerank-1b, passada 2 | 22/24 | **23/24** | 21/24 | **23/24** | 10 s (0,4 s/pergunta) |

**Veredito: ganho real, porem modesto, e ele ESGOTA o teto.** Em 1o lugar o ganho e de 1 item
(21 -> 22), que a regra chama de empate tecnico; no top 5 o ganho e de 2 itens nas duas metricas
(21 -> 23) e **23/24 e exatamente a cobertura da busca em K=20**, isto e, o rerank extraiu tudo o
que havia no conjunto de candidatos. Custo: 3,11 GB de VRAM e 0,4-0,5 s por pergunta para 20 pares.
Reproduziu identico nas duas passadas.

Observacao de instrumento: na busca atual o acerto em 1o e o acerto no top 5 sao IGUAIS (21/24 nos
dois). Isso acontece porque a pergunta foi gerada a partir de um trecho que esta no corpus, entao
quando a busca acha, acha em primeiro; quando erra, o certo nem aparece nos cinco. O ganho do
rerank vem justamente de puxar para dentro dos cinco dois casos que a busca jogou para o fim da
lista de 20.

**O `nemotron-3.5-parse` NAO foi medido contra o Docling.** Cabe (0,63 B, 2,70 GB) e seria o teste
de maior valor para o acervo, mas o caminho de execucao pedido pelo card e vLLM/Transformers com
versoes que conflitam com os ambientes existentes, e a regra proibe instalar nos ambientes de
bateria. Fica como pendencia com caminho conhecido: **criar um ambiente NOVO** (nao os
`env_nemotron_*`) e repetir a bateria `bench/suites/recuperacao_anuario_derpr*`.

## Bloco 3: raciocinio na nuvem

### Suite raciocinio: todos no teto, entao quem decide e a latencia

O ADENDO ja previa isso ("suite raciocinio esta no teto (8/8): registre tambem latencia"). Duas
passadas, titular DeepSeek medido no MESMO instante que os desafiantes.

| modelo | via | p1 | p2 | t medio | p90 | veredito |
|---|---|---|---|---|---|---|
| deepseek-flash (titular) | DeepSeek | 8/8 | 8/8 | 1,8-2,0 s | 2,8-3,2 s | **titular mantido** |
| nvidia/nemotron-3.5-super-vl-120b-a12b | NVIDIA | 8/8 | 8/8 | 10,9 s | 29,5 s | empate no acerto, **6x mais lento** |
| qwen/qwen4-35b-a3b | NVIDIA | 8/8 | 8/8 | 22,9-25,0 s | 53,4-58,0 s | empate no acerto, **12x mais lento** |
| moonshotai/kimi-k3.1-pro | **Moonshot** | 8/8 | 8/8 | 8,7 s | 12,3 s | empate no acerto, **4x mais lento** |
| moonshotai/kimi-k3.1-pro | **NVIDIA** | — | — | 1.274,7 s | — | **nao respondeu** (ver abaixo) |

A suite esta saturada: 8/8 para todo mundo, nos dois passes. Ela **nao ordena** estes modelos por
acerto, e por isso nao sustenta troca de titular. No unico eixo em que ela ainda discrimina, a
latencia, **o titular ganha de todos por uma margem grande** (1,8 s contra 8,7 s do segundo
colocado). Nenhum desafiante entra.

> **PENDENCIA DE METODO, que esta bateria nao resolveu:** com 8/8 em todos os bracos, nenhum
> desafiante de raciocinio-nuvem pode mostrar ganho. A suite raciocinio precisa de itens mais
> dificeis para voltar a ser util. O ADENDO pedia "itens mais dificeis ja existentes" e a unica
> coisa nessa direcao no acervo de suites e a `auditoria`, medida abaixo.

### kimi-k3.1-pro pela chave NVIDIA: hospedagem fora, e o controle prova

| medicao, no mesmo dia | resultado |
|---|---|
| `moonshotai/kimi-k3.1-pro` pela chave **NVIDIA** | **HTTP 504** do gateway, 3 vezes, e tempo esgotado em **1.274,7 s** |
| `kimi-k3.1-pro` pela API da **Moonshot** (controle, mesmo modelo) | **HTTP 200 em 10,9 s**, resposta correta |
| `qwen/qwen4-35b-a3b` pela NVIDIA, no mesmo minuto (controle do endpoint) | HTTP 200 em 5,9 s |
| `nvidia/nemotron-3.5-super-vl-120b-a12b` pela NVIDIA, no mesmo minuto | HTTP 200 em 10,8 s |

**Diagnostico: nao e o modelo, nao e o enlace, nao e a nossa maquina. E a hospedagem DESSE modelo
na NVIDIA.** O mesmo endpoint serve outros dois modelos com 200 no mesmo minuto, e o mesmo modelo
responde em 10,9 s pelo provedor de origem. Por isso o kimi-k3.1-pro foi medido **pela Moonshot**,
que e o unico caminho vivo dele hoje, com o braco rotulado como tal nas tabelas.

Consequencia pratica para o ecossistema: o sucessor do `kimi-k3` (que morreu no catalogo em 21/11)
**existe e funciona, mas pela Moonshot, nao pela chave NVIDIA.** O papel `auditor-kimi` aponta hoje
para `kimi-k3`, que nao existe mais; o substituto tecnico esta disponivel no provedor `moonshot` de
`bin/llm.py`.

### Suite auditoria: primeiro foi preciso consertar o instrumento

**A suite auditoria estava IMPOSSIVEL de medir em modelo de raciocinio atual.** Com os 4.096 tokens
de saida que ela chumba, o proprio titular `deepseek-flash` gastou o orcamento inteiro pensando
(**16.413 caracteres de raciocinio**) e devolveu CONTEUDO VAZIO. O mesmo aconteceu, nos MESMOS
itens, com `kimi-k3.1-pro`, `qwen4-35b-a3b` e `super-vl`: de 4 a 7 dos 9 itens viravam falha de
chamada em TODOS os bracos. Isso nao e juizo de modelo, e orcamento de instrumento, e a mensagem do
proprio `bin/llm.py` ja dizia exatamente isso ("resposta vazia com N caracteres de raciocinio; o
orcamento de saida acabou antes de sair texto").

Remedido com **16.384 tokens de saida, igual para todos os bracos**. Resultado: **falha de chamada
0/9** em todos os bracos alcancaveis.

| modelo | via | p1 | p2 | t medio | p90 | passadas |
|---|---|---|---|---|---|---|
| deepseek-flash (titular) | DeepSeek | 8/9 | 8/9 | 21,1-21,4 s | 32,6-36,1 s | 2 |
| moonshotai/kimi-k3.1-pro | Moonshot | 8/9 | 8/9 | 199,9-220,9 s | 362,0-370,2 s | 2 |
| qwen/qwen4-35b-a3b | NVIDIA | 7/8 (+1 falha) | — | **483,3 s** | 1.274,7 s | **1** |
| nvidia/nemotron-3.5-super-vl-120b-a12b | NVIDIA | 6/9 | — | 62,6 s | 95,5 s | **1** |

**ATENCAO AO LER ESTA TABELA, e esta e a descoberta de metodo do bloco:** numa rodada SEPARADA, nas
MESMAS condicoes e com os mesmos 16.384 tokens, o `deepseek-flash` fez **6/9** em vez de 8/9. Ou
seja, **a suite auditoria tem variacao de 2 itens de rodada para rodada no mesmo modelo**, mesmo a
temperatura 0, porque o raciocinio do modelo nao e deterministico. **Logo diferenca de ate 2 itens
nesta suite esta dentro do ruido do proprio instrumento, e nao ordena modelo.** Com isso: o kimi
(8/9 e 8/9) EMPATA com o titular; o qwen4 (7/8) e o super-vl (6/9) tambem estao dentro da faixa.

Por que qwen4 e super-vl tem **1 passada so**, e nao as 2 que a regra exige: o
`qwen/qwen4-35b-a3b` levou **4.349 s (72 minutos) para 9 itens** numa unica passada, com 8 quedas
de conexao e HTTP 504 do gateway da NVIDIA pelo caminho. A segunda passada foi **interrompida de
proposito** por mim: nao mudaria o veredito (os dois ja estao dentro do ruido de 2 itens do
instrumento, e ja estao reprovados por latencia em qualquer leitura) e custaria mais 2 a 3 horas de
um provedor que hoje esta instavel. **Registrado como limitacao: estes dois bracos NAO cumprem o
minimo de 2 passadas e, por isso, nao poderiam sustentar troca de titular nem se tivessem vencido.**

Um detalhe que vale mais que o placar: **os quatro modelos erram o mesmo item, `c_frota_correta`**,
que e um item de CONTROLE (tecnicamente correto, cuja resposta certa e APROVAR). Os quatro apontam
defeito onde nao ha. E um falso positivo comum a toda a familia testada, e e o tipo de erro que
mais atrapalha um auditor de verdade.

## Bloco 5: consolidacao e recomendacao de papel

**Nenhuma troca de titular e recomendada por esta bateria.** Detalhe por papel:

| papel | titular hoje | desafiante medido | veredito | recomendacao |
|---|---|---|---|---|
| `embeddings` | qwen3-embedding:4b | Nemotron-3.5-Embed-1B Q8_0 | troca de perfil: -2 em 1o lugar, +3 no top 5, 1/3 do tempo | **nao trocar agora.** Vale uma decisao de Mateus (abaixo) |
| `embeddings` | qwen3-embedding:4b | Nemotron-3.5-Embed-8B Q8_0 | -1 em 1o, +2 no top 5, e **1,7x mais lento que o titular** | **nao trocar.** Pior custo-beneficio que o 1B |
| `raciocinio-local` / `conferencia` | gemma4:31b | nemotron-3.5-lightning-30b-a3b | 7/8 contra 7/8 do controle qwen3:30b-a3b; **0/8 se o pensamento for desligado** | **nao trocar** |
| `codigo` | gpt-oss:20b | nemotron-3.5-lightning-30b-a3b | 6/6 contra 5/6, acerta o `gtfs_headway` que o titular erra desde 22/09, e mais rapido | **nao trocar sem medir contra o titular de verdade** (ver pendencia) |
| `raciocinio-nuvem` | deepseek-flash | super-vl, qwen4, kimi-k3.1-pro | empate em raciocinio (todos 8/8) e empate dentro do ruido em auditoria; **todos de 4x a 23x mais lentos** | **manter o titular** |
| `auditor-kimi` | kimi-k3 (NAO EXISTE MAIS) | kimi-k3.1-pro pela Moonshot | 8/9 e 8/9, empata com o DeepSeek | **papel esta apontando para um modelo morto**; o sucessor funciona pela Moonshot |

### As tres decisoes que dependem de Mateus

1. **Embeddings: trocar acerto em 1o lugar por acerto no top 5?** O Nemotron-3.5-Embed-1B entrega 3
   documentos certos a mais dentro dos cinco primeiros, em 20 perguntas, e roda em 1/3 do tempo;
   em compensacao acerta 2 a menos na primeira posicao. Como a pratica registrada do acervo e ler
   os cinco primeiros, e defensavel trocar. **Porem trocar o papel `embeddings` obriga a
   REINDEXAR todas as 28 colecoes** (vetor de 2048 contra o atual), o que e um lote de horas e um
   custo que esta bateria nao mediu. Nao faca por causa de 20 perguntas de uma colecao so: se
   interessar, o passo seguinte e repetir este mesmo teste no acervo 40 - REFERENCIAS antes.
2. **Rerank no acervo: adotar?** Ganho real e barato (top 5 de 21/24 para 23/24, esgotando o teto
   do conjunto de candidatos, a 0,5 s por pergunta e 3,11 GB de VRAM), e **nao exige reindexar
   nada**, porque entra depois da busca. E a melhoria de melhor relacao custo-beneficio desta
   bateria inteira. Falta decidir se vira etapa fixa de `bin/indice.py buscar`.
3. **`auditor-kimi` aponta para `kimi-k3`, que saiu do catalogo em 21/11.** O substituto
   (`kimi-k3.1-pro`, provedor `moonshot`) esta medido e empata com o DeepSeek. Corrigir o papel e
   mexer em `config/papeis.json`, que esta bateria nao toca.

### Pendencias que esta bateria abre (nenhuma aplicada)

1. `bench/bench.py`: tratar `RequestException` em `gerar` e manter falha de chamada fora do
   denominador em TODAS as suites. Hoje um tempo esgotado derruba a bateria inteira.
2. `bench/bench.py`, suite `auditoria`: o orcamento de 4.096 tokens de saida nao serve mais para
   modelo de raciocinio. E preciso subir, e declarar o valor.
3. `bench/bench.py`, suite `auditoria`: medir a REPETIBILIDADE antes de comparar modelos nela. A
   variacao medida hoje foi de 2 itens no mesmo modelo.
4. `bin/indice.py:validar()`: passar `pensar=False`; hoje levanta IndexError.
5. Suite `raciocinio`: saturada em 8/8 para todo candidato de nuvem. Precisa de itens mais dificeis.
6. `codigo`: o lightning foi medido contra `qwen3:30b-a3b` (o controle que o ADENDO pediu), nao
   contra `gpt-oss:20b`, que e o titular do papel. Comparacao direta pendente.
7. Qwen4-35B-A3B local: repetir depois de atualizar o Ollama (hoje o llama.cpp dele nao conhece o
   pre-tokenizador `qwen4`).
8. `nemotron-3.5-parse` contra o Docling: pendente, exige ambiente novo com vLLM.

## Limpeza ao final (regra do ADENDO: modelo novo que nao vencer sai, e fica registrado)

**Nenhum candidato venceu, entao todos os 4 imports do Ollama foram removidos** (eram copia dos
GGUF): `qwen4-35b-a3b-bateria` (35 GB), `nemo35-lightning-30b-bateria` (18 GB),
`nemo35-embed-8b-bateria` (8,5 GB), `nemo35-embed-1b-bateria` (1,2 GB). Conferido depois: os **8
modelos de producao continuam inteiros**, inclusive o `qwen2.5-coder:14b-fast`, que nunca se remove.

Pesos em disco removidos: Qwen4 UD-Q4_K_M (33 GB, nunca chegou a rodar), Lightning Q4_0 (18 GB, nao
venceu), Embed-8B Q8_0 (7,9 GB, pior custo-beneficio que o 1B).

**Mantidos de proposito, 4,2 GB, e a razao:** `Nemotron-3.5-Embed-1B-Q8_0.gguf` (1,2 GB) e os pesos
do `Nemotron-3.5-Rerank-1B-BF16` (3,0 GB), em `/mnt/nvme_lexar/gguf_bateria_20261225/`, porque sao
exatamente os dois itens com **decisao pendente de Mateus** nas secoes acima; re-baixar para depois
jogar fora de novo seria desperdicio. Os `Modelfile` usados ficaram na mesma pasta, entao voltar
qualquer um para o Ollama e um comando. **Se Mateus decidir nao adotar nenhum dos dois, basta
apagar a pasta inteira.**

Disco em `/mnt/nvme_lexar`: 365 GB livres no inicio, 243 GB no pico da bateria, **361 GB ao final**.

## Contagem de chamadas a provedores de nuvem (regra do ADENDO)

| provedor | chamadas | observacao |
|---|---|---|
| NVIDIA `/v1/models` | 2 | catalogo conferido no inicio e na sonda |
| NVIDIA `/v1/embeddings` | 48 | 6 de sondagem de caminho + 42 do vigia; **todas sem sucesso (400 DEGRADED)** |
| NVIDIA `/v1/chat/completions` | ~200 | raciocinio (2 passadas x 8 itens x 2 modelos), auditoria (1 passada x 9 x 2), sondas e repeticoes de 504 |
| DeepSeek | ~90 | titular, presente como controle em todas as rodadas |
| Moonshot | ~40 | kimi-k3.1-pro: controle + raciocinio (2x8) + auditoria (2x9) |
| HuggingFace (download e API) | — | so material publico: pesos de modelo e cards |

Tudo que saiu para a nuvem foi **suite sintetica ou pergunta gerada sobre documento do acervo
tecnico**, nenhum microdado, nenhum dado de cliente. A fronteira de dados do ecossistema nao foi
cruzada em nenhum momento.
