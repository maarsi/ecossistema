# Apertus 1.5 8B na RTX 3060 12 GB do Windows (duebendorf) - ADENDO_04, 25/12/2026

Pedido de Mateus (ADENDO_04, 25/12/2026 23h04). Responde a pergunta que ficou aberta em 07/12/2026
na secao `apertus_20261207` do `~/ecossistema/CLAUDE.md`: o Apertus serve na RTX 3060 do Windows?
Rodou EM PARALELO ao ADENDO_02, sem tocar nas GPUs da Ubuntu.

Material: todo sintetico (suites do `bench.py`) ou publico (pesos oficiais do Hugging Face, artigo
Transformer). Nenhum dado de cliente, nenhum material sob NDA.

Relatorio fechado. 36 bracos medidos (4 suites x 3 modelos x 3 passadas), todos com os numeros
registrados em `a04_medicoes.json` e copia por braco em `a04_resultados/`.

---

## 1. Resumo para quem tem um minuto

1. **Os pesos nunca sumiram.** Os GGUF foram apagados em 07/12 as 21h04m29s pela propria sessao
   daquela tarefa, **por decisao de Mateus por pop-up**, e os pesos oficiais seguem intactos no cache
   do HF ate hoje. A segunda metade da premissa do ADENDO estava errada, e descobrir isso evitou
   baixar 18,4 GB a toa.
2. **A conversao e reprodutivel bit a bit.** Os tres GGUF sairam byte a byte iguais aos de 07/12
   (tamanho exato e sha256). Perder os GGUF custa 6 minutos de maquina, nao um download.
3. **O bloqueio de 07/12 acabou:** o Ollama 0.40.25 **carrega** o Apertus 1.5, que o 0.40.19
   recusava por causa de `vocab_size_out`. Os dois modelos foram enviados pela rede, sem Mateus, e
   rodam a **100% GPU** na RTX 3060, dentro do corte de VRAM.
4. **E, ainda assim, o Apertus nao ganha o papel: ele perde em RITMO, nao em acerto.** Em acerto
   empata no teto na `leve_estruturada` e o Q4_K_M fica **um item acima** do titular na `leve`, nas
   tres passadas. Mas o p90 e de 1,35x a 5,00x o do titular, contra um limite de 1,50x.
5. **A decisao que sobra para Mateus:** o Q4_K_M atende ou nao depende de uma ambiguidade do meu
   proprio pre-registro, que esta declarada na secao 6.1 em vez de resolvida a meu favor. Pela
   leitura estrita que pre-registrei, **nao atende**; pela leitura literal do ADENDO (em que o p90
   se refere so a `leve_estruturada`), **atende**. `config/papeis.json` nao foi tocado.
6. **Recomendacao:** manter o titular e seguir com o Apertus como CANDIDATO REGISTRADO, agora medido
   na placa certa e no mesmo runtime dos dois lados. Se Mateus quiser trocar mesmo assim, o
   argumento honesto e o do item 4: paga-se de 1,35x a 2,92x de latencia para ganhar um item de 11
   numa suite e nada na outra.

---

## 2. Item 0: os GGUF sumiram, quem apagou e quando

Respondido em 3 minutos, dentro do limite de 10 que o ADENDO deu.

**Quem e quando:** a propria sessao da tarefa `apertus_20261207`, as **21h04m29s de 07/12/2026**,
**por decisao de Mateus por pop-up**. Esta escrito na ultima linha de
`/mnt/nvme_lexar/apertus_20261207/logs/diario.md`:

> `2026-12-07 21:04:29 GGUF (31,8 GB) e modelos apertus do Ollama removidos por decisao de Mateus
> (pop-up). Pesos oficiais seguem no cache do HF.`

**Corroborado por metadado independente do registro escrito**, que e o que impede isto de ser so
"o log diz": o `stat` de `/mnt/nvme_lexar/apertus_20261207` da `Modify` e `Change` em
`2026-12-07 21:04:29`. Remover uma subpasta altera a mtime do pai; como a mtime do pai parou
exatamente naquele segundo, nenhuma entrada foi criada nem removida ali DEPOIS disso. Ou seja nao
foi a limpeza da bateria de 25/12 (ADENDO_01), nao foi o ADENDO_02 e nao foi terceiro: foi o
fechamento da propria tarefa de 07/12, a pedido de Mateus.

### A premissa do ADENDO estava pela metade, e isso mudou o trabalho

O ADENDO_04 afirma que "os GGUF ... e **os pesos no cache do HF** NAO existem mais". A primeira
metade esta certa; a segunda esta **errada**. Os pesos oficiais estao **intactos** em
`~/.cache/huggingface/hub/models--swiss-ai--Apertus-v1.5-8B`, revisao `1519de0ae7f3`: os 6
safetensors (4 do texto, `vision_tokenizer` e `wavtokenizer`) resolvem e somam 18,4 GB.

**O que engana, e vale como licao de instrumento:** `du -sh` na pasta do repositorio devolve
**472K**. Quem olhar esse numero conclui que o cache foi esvaziado. Nao foi: o cache novo do HF
guarda os blobs grandes num armazem compartilhado por conteudo
(`~/.cache/huggingface/hub/blobs/<xx>/<sha256>`, 31 GB no total) e a pasta do repositorio so contem
**simbolicos** para la. `du` nao segue simbolico. Quem mede se o peso esta no cache e resolver cada
um (`stat -L`), nao medir a pasta.

**Consequencia pratica:** nao houve download nenhum a fazer. A conferencia que o item 1 pede foi
feita assim mesmo, e ficou MAIS FORTE do que ficaria com download novo (secao 3).

---

## 3. Item 1: os GGUF refeitos, e a conversao e REPRODUTIVEL bit a bit

### 3.1 Procedencia dos pesos, tres conferencias e nao uma

Script: `a04_conferir_pesos.py`; registro: `a04_conferencia_pesos.json`.

1. **sha256 em disco contra o `oid` que a API do HF declara COM token.** A regra 13 da secao 5 do
   CLAUDE.md nasceu em 07/12 exatamente aqui: em repositorio gated e chamada anonima a API mascara
   `lfs.oid` com asteriscos, entao o programa confere que o declarado **e** um hash (64
   hexadecimais) antes de comparar com ele. Resultado: **os 6 safetensors e o `tokenizer.json` com
   sha256 IGUAL ao declarado**, zero mascarados.
2. **o `oid` de hoje contra o `oid` que a API declarou em 07/12** (`hf_api_tree_autenticado.json`
   daquela tarefa): **11 arquivos iguais, 0 diferentes**. Isto prova que o peso de hoje e o MESMO
   que gerou os GGUF de 07/12, que e o que torna legitima a comparacao de tamanhos que o ADENDO
   manda fazer.
3. **a revisao.** Aqui apareceu a unica divergencia, e ela e inofensiva, mas so se pode dizer isso
   depois de medir: o cache local esta em `1519de0ae7f3` (03/11/2026) e o `main` do repositorio
   hoje e `083031e6026d`. **O repositorio recebeu dois commits HOJE, 25/12/2026**, os dois
   `[gh-mirror] Sync apertus_1.5 from GitHub PR`. O unico arquivo que mudou e o `README.md`
   (22.106 -> 34.336 bytes), que foi o unico "problema" apontado pela conferencia. Os pesos,
   `config.json`, `chat_template.jinja`, `generation_config.json` e `tokenizer_config.json` estao
   todos com ultimo commit em **24/07/2026**, intocados. Logo converter a partir da revisao em
   cache e converter a partir do `main` de hoje dao a mesma entrada.

### 3.2 Conversao e quantizacao, com o MESMO llama.cpp

Mesmo ambiente de 07/12, nao atualizado: `/mnt/nvme_lexar/apertus_20261207/ambiente/llama.cpp`,
commit `5c28615b8266` (07/12/2026), `git status --short` vazio antes de comecar. Comando
recuperado literalmente do historico da sessao de 07/12, nao reconstruido de memoria.

bf16: **324 tensores**, o mesmo numero de 07/12, em 3 min 33 s.

**O resultado principal deste item: os tres GGUF saem BYTE A BYTE IGUAIS aos de 07/12.**

| arquivo | bytes hoje | bytes em 07/12 | sha256 (12) hoje | sha256 (12) em 07/12 |
|---|---|---|---|---|
| Apertus-v1.5-8B-BF16.gguf   | 17.231.232.256 | (nao registrado em bytes) | `3c37808e4ae9` | `3c37808e4ae9` |
| Apertus-v1.5-8B-Q8_0.gguf   | 9.160.473.856 | 9.160.473.856 | `a52b7bef6b25` | `a52b7bef6b25` |
| Apertus-v1.5-8B-Q4_K_M.gguf | 5.375.114.496 | 5.375.114.496 | `5770d6b1892d` | `5770d6b1892d` |

O ADENDO pedia conferir os **tamanhos**; deu para conferir o **hash**, que e prova bem mais forte.
Os sha256 de 07/12 foram recuperados do historico daquela sessao (o `SHA256SUMS.txt` original foi
apagado junto com os GGUF). Como so se tem 12 caracteres de la, a igualdade e de 12 caracteres mais
o tamanho exato em bytes, nos tres arquivos, nas tres quantizacoes.

Isto responde de lado uma pergunta que ninguem fez: **a conversao Apertus -> GGUF e deterministica**
neste ambiente. Perder os GGUF nao e perder nada que nao se refaca identico em menos de 6 minutos,
desde que o llama.cpp seja o mesmo commit.

`SHA256SUMS.txt` gravado em `/mnt/nvme_lexar/apertus_20261207/gguf/`, com as tres linhas (o bf16
inclusive, de proposito: ele e o elo da cadeia, mesmo depois de apagado).

---

## 4. Item 2: envio ao Ollama do Windows pela rede, sem intervencao de Mateus

Script: `a04_enviar_windows.py`; registro: `a04_envio_windows.json`.

### 4.1 O formato do /api/create mudou, e isso foi SONDADO antes de enviar um byte

O ADENDO manda "POST /api/create com o Modelfile". Sondado no proprio host, com um digest falso de
proposito, antes de qualquer envio:

| envio | resposta do Ollama 0.40.25 |
|---|---|
| `{"files": {...}}` | `{"status":"parsing GGUF"}`, parou so por falta do blob |
| `{"modelfile": "FROM sha256:..."}` | `{"error":"neither 'from' or 'files' was specified"}` |

Ou seja **esta versao nao aceita mais o Modelfile como texto**. O conteudo dos Modelfile de 07/12
foi enviado nos campos estruturados que ela aceita. Desvio da letra do ADENDO, registrado aqui.

### 4.2 Envio

| arquivo | bytes | tempo | vazao | HEAD de conferencia no destino |
|---|---|---|---|---|
| Q8_0   | 9.160.473.856 | 217 s | 40,3 MiB/s | HTTP 200 |
| Q4_K_M | 5.375.114.496 | 127 s | 40,2 MiB/s | HTTP 200 |

A conferencia por `HEAD /api/blobs/sha256:<digest>` depois de gravar existe por causa da regra 4 da
secao 5 ("gravacao com sucesso nao prova conteudo"): o Ollama so confirma o blob pelo digest se o
conteudo gravado tiver aquele sha256.

`/api/tags` depois: `apertus15-8b:q4_k_m`, `apertus15-8b:q8_0` e
`qwen3:4b-instruct-2507-q4_K_M`. **O titular do papel leve-windows nao foi tocado**, conferido
antes e depois, com guarda no proprio script que recusa qualquer nome comecado por `qwen3`.

### 4.3 TEMPLATE: a armadilha de 07/12 virou outra coisa nesta versao

Em 07/12 o achado foi que "uma conversao morre em silencio" no template, com tres detalhes:
Deliberation obrigatorio, BOS duplicado e tres tokens de fim. Nesta versao do Ollama o quadro
mudou, e foi preciso medir para descobrir:

**(i) O campo `template` do /api/create e IGNORADO para este modelo.** Conferido com um modelo
sonda de nome proprio, criado so para isso e apagado em seguida (`DELETE` HTTP 200): mandei o
template `MARCADOR_SONDA_A04 {{ .Prompt }}` e o `/api/show` devolveu, no lugar dele, um template de
**16.614 bytes** comecando por `{%- macro render_typescript_type(...)`. Isto e o
`chat_template.jinja` OFICIAL do cartao, embutido no GGUF: 16.614 bytes e **exatamente** o tamanho
do `licencas/chat_template.jinja` guardado em 07/12. Ou seja o Ollama 0.40.25 prefere o Jinja
oficial do GGUF ao template do Modelfile.

Isso **nao e perda**: e o template oficial, o mesmo que em 07/12 se provou identico byte a byte ao
que o `/apply-template` do llama-server devolve, e nele `Deliberation` sai `disabled` a menos que
`enable_thinking` seja definido e verdadeiro, que e justamente a condicao desta bateria. O que o
Modelfile de 07/12 fazia a mao, a versao nova faz pelo caminho oficial.

**(ii) `system`, `stop`, `temperature` e `num_ctx` ENTRARAM.** Conferido no `/api/show`: a mensagem
de sistema oficial palavra por palavra, as 5 paradas, `temperature 0`, `num_ctx 8192`. As tres
paradas que importam estao cobertas; o `model_info` confirma `eos_token_id = 2`, `eot = 68`,
`eom = 72`, e `apertus.vocab_size = 266752` contra `apertus.vocab_size_out = 131072`, que e a chave
que o Ollama 0.40.19 nao tinha e por causa da qual ele recusava o modelo em 07/12. **O Ollama
0.40.25 carrega o Apertus 1.5**: o bloqueio de 07/12 acabou.

**(iii) BOS NAO esta duplicado, e isso foi medido, nao suposto.** O Jinja comeca com
`{{ bos_token }}` e o GGUF declara `add_bos_token=true`, que e a receita do BOS em dobro. Medido
pelo `prompt_eval_count` do mesmo pedido por tres caminhos:

| caminho | tokens de prompt |
|---|---|
| A: templated, o caminho que o bench usa | 67 |
| B: `raw`, texto oficial montado a mao SEM `<s>` | 67 |
| C: `raw`, o mesmo texto COM `<s>` na frente | 68 |

A igual a B e C um a mais: o caminho do bench produz **exatamente** a renderizacao oficial, com
**um** BOS. A armadilha de 07/12 nao morde aqui.

### 4.4 Carga e VRAM na RTX 3060

Script: `a04_carregar_e_vram.py`; registro: `a04_carga_vram.json`. Duas chamadas por modelo, porque
o registro de 09/12/2026 (instalacao da placa) diz que "a PRIMEIRA chamada em placa nova leva ~80 s
... compilacao unica dos kernels ... nao medir desempenho na primeira chamada". A 1a sai rotulada
como descartavel e a 2a e a que vale.

| modelo | VRAM (`/api/ps`) | % GPU | cabe no corte de 11.264 MiB | 1a chamada (descartavel) | 2a chamada |
|---|---|---|---|---|---|
| qwen3:4b-instruct (titular) | 3.688 MiB | 100% | sim | 138,5 s (carga 118,2 s) | 0,04 s, 137,7 tok/s |
| apertus15-8b:q8_0 | 8.716 MiB | 100% | sim | 22,2 s (carga 12,0 s) | 1,14 s, 40,1 tok/s |
| apertus15-8b:q4_k_m | 5.701 MiB | 100% | sim | 27,7 s (carga 5,5 s) | 0,82 s, 62,7 tok/s |

Os tres vao **100% para a GPU**, sem offload para CPU. As duas quantizacoes do Apertus cabem com
folga no corte fixado em 07/12, e os numeros batem bem com o que 07/12 previu a partir da 5060 Ti
(8.400 e 5.312 MiB, contra 8.716 e 5.701 medidos aqui).

**Ressalva de instrumento, escrita porque muda o peso da afirmacao:** esta VRAM foi lida no
`/api/ps` do proprio Ollama. A regra 10 da secao 5 diz que quem decide e o `nvidia-smi` por
processo, e nao a lista do proprio gerenciador. Num host Windows sem agente, pela rede, o
`/api/ps` e o unico instrumento que existe, e e o que o proprio ADENDO_04 pede. O numero e do
gerenciador, nao do sistema operacional.

---

## 5. Item 3: medicao na RTX 3060

Arnes: `a04_medir.py` (nao toca no `bench.py`); registro: `a04_medicoes.json`; copia por braco em
`a04_resultados/`. Rotulo `papel:leve-windows:<modelo>`, que e o caminho do `bench.py` para medir no
HOST do papel um modelo que nao e papel nenhum; o digest sai do host que respondeu
(`f6da1b279fcf@100.119.22.38:11434` para o Q8_0). Temperatura 0, 3 passadas, pensamento desligado,
bracos INTERCALADOS dentro de cada passada para o controle cair na mesma janela.

### 5.1 Defeito de instrumento achado na passada 1, corrigido, e a passada refeita inteira

Declarado porque muda a confianca no resto: a primeira versao do meu arnes identificava o arquivo de
resultado do `bench.py` por "arquivo novo na pasta". O `bench.py` grava em
`resultados/<AAAAMMDD_HHMM>_<suite>.json`, com **minuto** de resolucao. Dois bracos da MESMA suite
que terminam no mesmo minuto caem no MESMO nome e o segundo **sobrescreve** o primeiro. Estrago
duplo: o segundo braco era registrado como **0/0** (zero item valido) quando o bench tinha de fato
medido **9/11**, e o primeiro perdia o detalhe por item.

Corrigido assim: o arquivo passa a ser identificado pelo mais recente com mtime posterior ao inicio
do braco, e **copiado na hora** para um nome unico desta bateria. A passada 1 inteira foi
**descartada e refeita** (arquivo `a04_medicoes_passada1_DESCARTADA_defeito_instrumento.json`),
porque corrigir a mao o que o instrumento errou seria pior que repetir. Nenhum numero desta secao
vem da passada defeituosa.

### 5.2 Suites que DECIDEM

`leve_estruturada`, 28 itens (o recorte em que o papel leve-windows e titular):

| braco | p1 | p2 | p3 | p90 maior | tok/s | carga a frio |
|---|---|---|---|---|---|---|
| titular qwen3:4b-instruct | 28/28 | 28/28 | 28/28 | **2,0 s** | 91,0 | 4,0 s |
| apertus15-8b:q8_0 | 28/28 | 28/28 | 28/28 | **5,3 s** | 37,6 | 10,0 s |
| apertus15-8b:q4_k_m | 28/28 | 28/28 | 28/28 | **2,7 s** | 55,9 | 5,4 s |

`leve`, 11 itens:

| braco | p1 | p2 | p3 | p90 maior | tok/s | carga a frio |
|---|---|---|---|---|---|---|
| titular qwen3:4b-instruct | 9/11 | 9/11 | 9/11 | **1,2 s** | 92,8 | 3,7 s |
| apertus15-8b:q8_0 | 9/11 | 9/11 | 9/11 | **6,0 s** | 38,8 | 9,3 s |
| apertus15-8b:q4_k_m | **10/11** | **10/11** | **10/11** | **3,5 s** | 59,9 | 5,2 s |

VRAM durante os bracos, pelo `/api/ps`: titular 3.028 MiB, Q8_0 8.200 MiB, Q4_K_M 5.111 MiB, os
tres a **100% GPU** em todas as passadas. Sao menores que os da secao 4.4 porque o `bench.py` usa
`num_ctx` 4096 nestas suites e a medicao de carga usou 8192: a diferenca e cache de KV, nao peso.

**Reprodutibilidade, que merece registro proprio:** as 3 passadas de cada braco deram numeros
**identicos**, acerto e p90, nas duas suites e nos tres bracos. Isso contrasta com 04/12, quando o
titular oscilou a temperatura 0, e com a regra 14 da secao 5 (cache de prefixo quebrando
repetibilidade): aqui, pelo Ollama e com prompt diferente a cada item, nao houve oscilacao nenhuma.

### 5.3 Por que cada um errou, item a item e nao por impressao

Os dois modelos **reproduziram exatamente os modos de falha ja registrados**, o que e a melhor
evidencia de que a medicao esta medindo o que diz medir:

- **Titular**, os mesmos 2 itens de 03/12/2026: `clas_tarifa` (respondeu `TARFA`, categoria certa e
  grafia errada, em texto livre e sem `format`) e `traducao_tecnica` (traduziu *average commercial
  speed* como "velocidade media dos veiculos comerciais", trocando o sentido para veiculo de carga).
- **Apertus Q8_0**, os mesmos 2 de 07/12: `resumo_corredor` (cai SO por tamanho, com os numeros
  obrigatorios citados) e `reescrita_formal` (omite um numero).
- **Apertus Q4_K_M**, so `resumo_corredor`. Ele **mantem** os numeros na `reescrita_formal` e passa,
  exatamente como em 07/12: a diferenca 10/11 contra 9/11 entre as quantizacoes e **um numero
  esquecido pelo Q8_0**, nao qualidade.
- Os 10/11 do Q4_K_M contra 9/11 do titular vem de ele acertar **justamente os dois** que o titular
  erra (`clas_tarifa` e `traducao_tecnica`), e errar um que o titular acerta.

Observacao de lado, para nao virar lenda: na sonda de carga com orcamento de 32 tokens o Apertus
comecou respostas com "The user asks: ...". **Isso nao apareceu nas suites.** Com o orcamento de
2048 tokens que o bench da, ele responde em portugues e direto, como mostram os detalhes em
`a04_resultados/`. Era corte de orcamento numa sonda, nao modo de falha do modelo.

### 5.4 Suites de INFORMACAO, que nao decidem nada

O papel leve-windows nao abrange raciocinio nem documento, entao estes numeros estao aqui como
contexto e **nao promovem nem reprovam**. Tambem foram 3 passadas, e tambem deram identicas.

`raciocinio`, 8 itens:

| braco | p1 | p2 | p3 | p90 maior |
|---|---|---|---|---|
| titular qwen3:4b-instruct | 5/8 | 5/8 | 5/8 | 51,4 s |
| apertus15-8b:q8_0 | 5/8 | 5/8 | 5/8 | **23,2 s** |
| apertus15-8b:q4_k_m | 3/8 | 3/8 | 3/8 | 12,9 s |

`doc`, 4 itens (PDF real, citacao de pagina):

| braco | p1 | p2 | p3 | p90 maior |
|---|---|---|---|---|
| titular qwen3:4b-instruct | **4/4** | **4/4** | **4/4** | 15,1 s |
| apertus15-8b:q8_0 | 1/4 | 1/4 | 1/4 | 20,8 s |
| apertus15-8b:q4_k_m | 1/4 | 1/4 | 1/4 | 13,2 s |

Tres coisas que valem registro:

1. **O `doc` replica 07/12 e 26/11 exatamente**: 1/4 nas duas quantizacoes, acertando so
   `marcadores` e errando os TRES itens de citacao de pagina em PDF real. Tres caminhos diferentes
   (transformers em 26/11, llama-server em 07/12, Ollama hoje) e o mesmo 1/4. Isso e propriedade do
   modelo, nao do runtime.
2. **O `raciocinio` do Q8_0 tambem replica 07/12** (5/8 sem pensar). E aqui aparece a UNICA inversao
   de ritmo da bateria: no `raciocinio` o Apertus Q8_0 e mais de **duas vezes mais rapido** que o
   titular (p90 23,2 s contra 51,4 s), porque o titular escreve a conta inteira antes de responder.
   Ou seja a desvantagem de ritmo do Apertus nao e universal: ela aparece nas tarefas CURTAS, que sao
   justamente as do papel, e se inverte na tarefa longa, que nao e do papel.
3. **O Q4_K_M perde em raciocinio** (3/8 contra 5/8 do Q8_0): aqui a quantizacao custa acerto, ao
   contrario da `leve`, onde ela ganhou um item. Mais uma razao para nao tratar as duas como
   equivalentes.
4. **Cabimento com ctx grande, conferido e nao suposto:** o `doc` roda com `num_ctx` 16384, que
   sobrepoe os 8192 do Modelfile. Mesmo assim os tres ficaram a **100% GPU**: titular 4.856 MiB,
   Q8_0 **9.748 MiB**, Q4_K_M 6.741 MiB, todos abaixo do corte de 11.264 MiB. Era o cenario em que
   o Q8_0 poderia vazar para a CPU na placa de 12 GB, e nao vazou.

---

## 6. Veredito contra o criterio pre-registrado

O criterio esta escrito no `STATUS.md` **antes** de qualquer passada, e esta aplicado por programa
(`a04_quadro.py`) para nao ser reinterpretado depois do numero.

| | Q8_0 | Q4_K_M |
|---|---|---|
| (c) cabimento: 100% GPU e VRAM < 11.264 MiB | 8.716 MiB, 100% GPU -> **PASSA** | 5.701 MiB, 100% GPU -> **PASSA** |
| (a) acerto >= titular nas 3 passadas, `leve_estruturada` | 28/28 x 28/28 -> **PASSA** | 28/28 x 28/28 -> **PASSA** |
| (a) acerto >= titular nas 3 passadas, `leve` | 9/11 x 9/11 -> **PASSA** | 10/11 x 9/11 -> **PASSA** |
| (b) p90 ate 1,50x o do titular, `leve_estruturada` | 5,3 / 2,0 = **2,65x** -> REPROVA | 2,7 / 2,0 = **1,35x** -> **PASSA** |
| (b) p90 ate 1,50x o do titular, `leve` | 6,0 / 1,2 = **5,00x** -> REPROVA | 3,5 / 1,2 = **2,92x** -> REPROVA |
| **veredito** | **NAO ATENDE** | **NAO ATENDE** |

### 6.1 Uma ambiguidade do MEU pre-registro, declarada em vez de resolvida a meu favor

Isto precisa estar escrito, porque e a diferenca entre um criterio honesto e um escolhido depois:

O ADENDO_04 diz "acerto igual ou melhor que o titular na leve_estruturada **E** p90 ate 50% pior".
Ao pre-registrar, escrevi (a) nomeando as duas suites e **(b) sem nomear suite nenhuma**. Isso
admite duas leituras, e o resultado do **Q4_K_M depende de qual se adota**:

- **Leitura estrita** (a que o `a04_quadro.py` aplica, e a que adoto): (b) vale nas duas suites que
  decidem. O Q4_K_M reprova, por 2,92x na `leve`.
- **Leitura literal do ADENDO**, em que o p90 se refere a `leve_estruturada`, a unica suite que a
  frase nomeia: o Q4_K_M **atenderia o criterio inteiro** -- (a) com acerto MAIOR nas tres passadas
  na `leve`, (b) com 1,35x dentro do limite de 1,50x na `leve_estruturada`, e (c) com folga de VRAM.

Nao escolho a leitura conveniente nem escondo a segunda. **Pela leitura que pre-registrei, nao
atende; pela leitura literal do ADENDO, o Q4_K_M atende.** Quem decide e Mateus, e esta e a unica
decisao real que esta bateria devolve.

### 6.2 Ressalva obrigatoria ao citar, tambem pre-registrada

A `leve_estruturada` esta **NO TETO**: 28/28 em 9 bracos, 252 de 252 observacoes certas. Suite no
teto **nao ordena modelo**: o empate em 28/28 satisfaz (a) pela via mais fraca possivel e nao e
vitoria de ninguem. Ela mostra que nao ha diferenca mensuravel de acerto neste recorte, nao que os
modelos sejam equivalentes. Por isso, nesta bateria, quem de fato decide e (b) e (c), e isso estava
dito no `STATUS.md` antes de qualquer resultado. A unica suite que mostrou diferenca de acerto foi a
`leve`, onde o Q4_K_M ficou **um item acima** do titular, de forma estavel nas tres passadas.

### 6.3 O que 07/12 previu e o que a placa real mostrou

07/12 mediu na 5060 Ti e avisou: "o tok/s NAO se transporta para a 3060 (la sera mais lento, logo a
desvantagem aumenta)". **A previsao se confirmou, e por margem maior do que o aviso sugeria**, e
desta vez sem nenhuma das tres ressalvas daquele dia (agora e a placa certa, e os dois lados rodam
no MESMO runtime, o Ollama, e nao llama-server contra Ollama):

| | 07/12 (5060 Ti, llama-server) | hoje (3060, Ollama, os dois lados) |
|---|---|---|
| p90 Q4_K_M na `leve_estruturada` | 2,2 s contra 0,9 s do e4b | 2,7 s contra 2,0 s do titular |
| VRAM Q8_0 / Q4_K_M | 8.400 / 5.312 MiB | 8.716 / 5.701 MiB |
| bloqueio do Ollama | 0.40.19 RECUSAVA o GGUF | 0.40.25 **carrega** |

---

## 7. Fechamento: o que ficou na maquina e o que foi desfeito

Conforme o item 4 do ADENDO ("se nao vencer, remover os dois do Ollama do Windows e manter os GGUF
na Ubuntu"):

- `DELETE /api/delete` dos dois no Windows: **HTTP 200** nos dois. `/api/tags` depois tem **so** o
  `qwen3:4b-instruct-2507-q4_K_M`, `/api/ps` vazio, e o titular foi testado depois da remocao e
  respondeu certo ("42"). Nada do titular foi tocado em momento nenhum da tarefa.
- **GGUF mantidos na Ubuntu**, em `/mnt/nvme_lexar/apertus_20261207/gguf/`: Q8_0 (9.160.473.856) e
  Q4_K_M (5.375.114.496), mais `SHA256SUMS.txt` com as tres linhas. O ADENDO_03 vai usa-los no
  Ollama novo da Ubuntu.
- **bf16 apagado**, como o item 1 manda: ele so servia para requantizar e sai identico em 3 min 33 s
  a partir dos pesos, que seguem no cache. A linha dele continua no `SHA256SUMS.txt` de proposito,
  porque e o elo da cadeia de procedencia.
- `config/papeis.json` **intocado**.
- Disco em `/mnt/nvme_lexar`: 336 GB livres no inicio, **348 GB no fim** (os 17,2 GB do bf16 saindo,
  menos os 14,5 GB das duas quantizacoes que ficaram).
- **Custo de reverter, se Mateus decidir adotar o Q4_K_M** (secao 6.1): um envio, que levou 127 s
  para o Q4_K_M (40 MiB/s), mais 1 s de `/api/create`. Os GGUF nao precisam ser refeitos.

### Arquivos desta tarefa

Em `/mnt/nvme_lexar/bateria_nvidia_20261220/`:

| arquivo | o que e |
|---|---|
| `a04_conferir_pesos.py` / `a04_conferencia_pesos.json` | procedencia dos pesos, 3 conferencias |
| `a04_enviar_windows.py` / `a04_envio_windows.json` | envio dos GGUF pela rede |
| `a04_carregar_e_vram.py` / `a04_carga_vram.json` | carga, VRAM e 100% GPU |
| `a04_medir.py` / `a04_medicoes.json` / `a04_resultados/` | a bateria e o resultado por braco |
| `a04_quadro.py` | aplica o criterio pre-registrado, por programa |
| `a04_medicoes_passada1_DESCARTADA_defeito_instrumento.json` | a passada refeita, guardada |
| `logs/a04_*.log` | conversao, quantizacao, envio e bateria |

### O que precisaria ser verdade para mudar a recomendacao

Escrito para nao deixar a conclusao solta: o Apertus so faria sentido no papel leve-windows se o
ritmo encostasse no do titular nas tarefas CURTAS, que sao as do papel. Hoje nao encosta, e a causa
esta medida: 37,6 a 59,9 tok/s contra 91,0 a 92,8 do titular na mesma placa, mais carga a frio de
5,2 a 10,0 s contra 3,7 a 4,0 s. E um modelo de 8,6 B contra um de 4 B na mesma GPU: a diferenca e
de tamanho, nao de implementacao, e nenhum ajuste de template ou de parametro a fecha. O que
mudaria o quadro seria outra coisa: um papel NOVO, de tarefa longa no Windows, onde o 5/8 em
raciocinio a p90 de 23,2 s (contra 51,4 s do titular) e o `doc` deixam de ser nota de rodape. Isso
nao esta pedido em lugar nenhum e e decisao de Mateus.
