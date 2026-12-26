# FERRAMENTAS DO ECOSSISTEMA: qual usar para cada tarefa (catalogo curto)

Vale para todo agente do Claude Code nesta workstation (mateus-ryzen). Atualizado em 25/12/2026.
Detalhe e historico: ~/ecossistema/CLAUDE.md (longo; consultar por busca, nao ler inteiro).
Estado real da maquina: `~/ecossistema/bin/inventario.py --resumo`.
Python de trabalho: `~/env_transporte/bin/python` (biogeme, ortools, duckdb, geopandas, r5py, docling, statsmodels, pymc).

## Antes de escrever rotina propria, confira esta tabela

| Tarefa | Use | Como |
|---|---|---|
| Base grande ou sigilosa (CSV/Parquet: matriz OD, bilhetagem, contagens) | DuckDB | `duckdb.sql("select ... from 'arq.parquet'")` direto no arquivo; devolver so agregado, no maximo 15 linhas |
| Modelo de escolha discreta (logit, PD) | Biogeme 3.3 / xlogit | env_transporte |
| Regressao, series, estatistica | statsmodels / PyMC | env_transporte |
| Quatro etapas em Python, matriz, alocacao | AequilibraE | env_transporte ou ~/env_aequilibrae |
| Acessibilidade e tempo por transporte coletivo (GTFS) | r5py / r5r | `bin/calendario_gtfs.py` ANTES de qualquer matriz; r5r (tarifa, Pareto): `~/opt/bin/micromamba run -n r5r Rscript ...` |
| Tempo de viagem rodoviario (t0, com transito) | HERE + TomTom (as duas) | MCP here-network e tomtom-transport; usar a divergencia como faixa de incerteza. Nunca o staticDuration do Google como t0 |
| Geocodificar equipamento de transporte | Google, depois HERE; TomTom por ultimo | MCP google-maps / here-network |
| Rota rodoviaria em lote | OSRM local (Docker, Nordeste) | `bin/rotear.py` |
| Roteirizacao de frota (VRP) | cuOpt (acima de ~200 pontos) e OR-Tools (conferencia) | /mnt/nvme_lexar/envs/cuopt |
| Microssimulacao aberta / conversao OSM | SUMO 1.25, netconvert | ja instalados |
| Recorte e leitura de OSM | osmium, osmnx | |
| Conversao de formato geografico | GDAL ogr2ogr, pyogrio | |
| PDF, DOCX, XLSX para texto com tabelas | Docling | `bin/converter.py`; PDF digitalizado: `--ocr` (OCRmyPDF/Tesseract) |
| Referencia tecnica com citacao de pagina | Indice semantico do acervo | `bin/indice.py buscar <colecao> "pergunta"`; colecoes: `bin/indice.py listar` (ref40_*, acervo_r*). Reordenador local e ETAPA FIXA (ver regra 8) |
| Acervo 40 - REFERENCIAS (as 22 colecoes de uma vez) | `bin/consulta_acervo.py` | `bin/consulta_acervo.py "pergunta" -k 6`; por problema de pesquisa, `bin/pesquisa_problema.py` |
| Leitura/extracao de documento sigiloso por modelo | Modelo local | `bin/llm.py --papel doc --arquivo X` (doc-longo acima de 32K tokens) |
| Imagem, grafico, prancha sigilosa | Modelo local de visao | `bin/llm.py --papel visao --imagem X` |
| Transcricao de audio | Whisper | `bin/transcrever.py` |
| Video: corte, quadros | FFmpeg (e YOLO/OpenCV no env do projeto) | lotes grandes: ver notebooks abaixo |
| Pesquisa de dado ausente, com fontes | Perplexity | MCP perplexity |

## Regras que todo agente segue

1. AUDITORIA ANTES DE ENTREGAVEL: metodologia e rotina critica passam pelo Argon antes de fechar produto.
   `~/env_transporte/bin/python ~/ecossistema/bin/llm.py --papel auditor-argon --nuvem --texto "..."`
   (prova por recalculo: `--prova --referencia <numero>`). So material sintetico ou agregado: nunca microdado,
   nome de cliente ou dado sob NDA. Registrar no entregavel o que foi auditado; se falhar, registrar
   "auditoria independente nao realizada: <motivo>".
2. NUVEM so com material publico ou sintetico (`--nuvem`). Dado de cliente fica local; devolver agregado.
3. LOTES REPETITIVOS (corte de video, OCR, conversoes, sementes de simulacao) podem ir para os notebooks
   geneve e fedora (Zurich): `tailscale ssh -- mateusaraujoesilva@geneve` com `~/venv_lote/bin/python`.
   Eles NAO tem GPU, chave de API nem dado de cliente bruto. Procedimento: secao "COMO DESPACHAR UM LOTE"
   do ~/ecossistema/CLAUDE.md (enviar script, py_compile antes, nohup setsid, acompanhar pelo tamanho do log).
4. GPU: o C40 tem prioridade. Conferir `nvidia-smi` antes de carregar modelo. Nunca matar processo alheio;
   matar so pelo PID que voce gravou. Nunca `ollama rm qwen2.5-coder:14b-fast`.
5. Credenciais ficam em ~/TransportMCP/.env: nunca imprimir valor; texto de erro de API sai censurado.
6. Rede de transporte: auditoria topologica completa antes de uso ou exportacao; correspondencia entre redes
   so por geometria e sentido, nunca por numero de link.
7. BUSCA NO ACERVO: o reordenamento local e ETAPA FIXA, nao opcao (adotado em 25/12/2026 por decisao de
   Mateus). `bin/indice.py buscar` e `bin/consulta_acervo.py` trazem 40 candidatos da busca vetorial e os
   reordenam com o Nemotron-3.5-Rerank-1B (`bin/rerank_local.py`, pesos em
   /mnt/nvme_lexar/ia_models/rerank_nemotron35_1b). TUDO LOCAL: nada sai da maquina neste passo.
   Medido: no `consulta_acervo.py`, documento certo em 1o lugar de 18/24 para 22/24 e no top 5 de 20/24 para
   23/24 (que e o teto do conjunto de candidatos); ~2 s para 40 pares, mais 5-6 s de carga por processo.
   SEM GPU LIVRE A BUSCA NAO PARA: cai na ordem vetorial e DIZ isso no campo `rerank` de cada trecho; ao ler
   uma resposta do acervo, conferir essa linha antes de confiar na ordem. `--sem-rerank` desliga.
   ATENCAO: o reordenador DA NUVEM (`nemotron-3.5-rerank-8b`, usado por padrao no
   `bin/pesquisa_problema.py`) esta em HTTP 400 DEGRADED e saiu do catalogo da NVIDIA desde 25/12/2026;
   naquele fluxo use `--rerank-local`, que e a queda automatica mas ainda nao e o padrao.
8. Ferramentas MCP (argon-auditor, here-network, tomtom-transport, google-maps, perplexity, kimi-assistant)
   estao declaradas no Claude Code desta maquina. Agente lancado com `--allowedTools` restrito so as usa se a
   lista incluir `mcp__<servidor>__*`; sem isso, use os caminhos por `bin/llm.py` ou peca ao orquestrador.

## Outras IAs com papel no ecossistema

- Kimi Work (no Windows duebendorf), papel registrado em 20/12/2026 por orientacao de Mateus:
  auditora independente COM ferramentas (recalcula, mede e verifica antes de concordar ou discordar),
  manutencao do Windows (drivers, atualizacoes, Veeam, limpeza, automacoes locais, sempre registrando o
  que mediu e alterou) e vigia do ecossistema (relatorio diario as 07h47: GPUs, discos, backups,
  conectividade; alertas primeiro, resumo depois). NAO e troca de orquestrador: formulacao, metodo,
  redacao e agentes longos da Ubuntu seguem com o Claude. Complementa o Argon, nao o substitui.
  Divergencia Claude x Kimi: apresentar os dois lados com a evidencia medida; quem decide e Mateus.
  A Kimi e modelo de NUVEM: na Ubuntu so le agregado e metadado; nunca microdado de cliente, nunca
  ~/TransportMCP/.env, nunca material sob NDA. Mesmas regras de credencial, PID e drop-in.
