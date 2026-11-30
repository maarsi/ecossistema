import os
import re
import base64
import math
import json
import time
import uuid
import shlex
import asyncio
import concurrent.futures
import requests
import paramiko

try:
    from mcp.server.fastmcp import FastMCP
except ImportError:
    from fastmcp import FastMCP

# Configurações de rede e credenciais (Tailscale / Workstation Ubuntu)
UBUNTU_IP = os.environ.get("UBUNTU_IP", "100.66.93.31")
UBUNTU_USER = os.environ.get("UBUNTU_USER", "mateus")
SSH_KEY_PATH = os.environ.get("SSH_KEY_PATH", r"C:\Users\mateu\.ssh\id_ed25519")

OLLAMA_HOST = os.environ.get("OLLAMA_HOST", f"http://{UBUNTU_IP}:11434").rstrip("/")
# A chave NGC nunca fica no codigo. Vem do bloco "env" do claude_desktop_config.json
# ou de variavel de ambiente do sistema.
NGC_KEY = os.environ.get("NGC_API_KEY") or os.environ.get("NVIDIA_API_KEY") or ""
NGC_ENDPOINT = "https://integrate.api.nvidia.com/v1/chat/completions"
# Repositorio do ecossistema na Ubuntu: fonte unica de papeis, regras e inventario.
ECOSSISTEMA = os.environ.get("UBUNTU_ECOSSISTEMA", f"/home/{UBUNTU_USER}/ecossistema")

mcp = FastMCP("UbuntuWorkstationOrchestrator")

def _ngc_indisponivel() -> str:
    """Retorna mensagem de erro se a chave NGC não estiver configurada no ambiente."""
    if not NGC_KEY:
        return ("Erro: NGC_API_KEY não configurada no ambiente. Defina-a no bloco 'env' do "
                "servidor ollama-remote em claude_desktop_config.json. "
                "Alternativa local sem chave: 'consultar_modelo_local' ou 'analisar_mapa_local_visao'.")
    return ""

# ----------------------------------------------------------------------
# 1. CATÁLOGO, DIRETRIZES OPERACIONAIS E GOVERNANÇA
# ----------------------------------------------------------------------
@mcp.tool()
async def obter_catalogo_e_diretrizes_modelos() -> str:
    """Retorna o ESTADO VIVO do ecossistema (inventario, papeis vigentes) e a regra de decisao.
    Chamar no inicio de tarefa relevante: a fonte e ~/ecossistema na Ubuntu, nao este texto.

    REGRA DE DECISÃO (CONDICIONAL AO TIPO DE TAREFA, NÃO CATEGÓRICA):

    A Workstation serve a quatro finalidades: processamento pesado, confidencialidade de dados,
    tarefas repetitivas e execução empírica de código. Não serve para terceirizar raciocínio
    técnico: um modelo de 12B a 14B produz insumo, não decisão metodológica.

    1. DELEGAR quando a tarefa atender pelo menos um critério:
       a) VOLUME: edital, TR, memorial ou relatorio extenso -> consultar_papel com papel 'doc' (qwen3:14b; acima de ~32K tokens, 'doc-longo' com gemma4:12b)
       b) CONFIDENCIALIDADE: dado de cliente, pesquisa bruta, material sob NDA -> SEMPRE local,
          independentemente do tamanho; devolver apenas agregados e conclusões
       c) PROCESSAMENTO: SIG, ETL, cruzamento de bases, cálculo em lote -> 'qwen2.5-coder:14b-fast'
          + 'executar_python_ubuntu'; roteirização e VRP -> 'otimizar_rotas_ortools'
       d) REPETIÇÃO: mesma operação sobre N arquivos, zonas, linhas ou cenários
       e) EXECUÇÃO E TESTE: sempre -> 'executar_python_ubuntu' no ambiente 'transporte'
          (trabalhos acima de ~2 min: background=True e consultar_job_ubuntu)

    2. NÃO DELEGAR, resolver diretamente, quando o produto da tarefa é o próprio raciocínio:
       - derivação de formulação: Logit, Probit, elasticidades, valor do tempo, teoria do fluxo,
         HCM, curvas BPR, funções de custo
       - escolha metodológica, crítica de premissas, desenho amostral, zoneamento
       - interpretação de resultado, diagnóstico de inconsistência, análise de sensibilidade
       - redação técnica de relatório, nota metodológica, proposta ou parecer
       - código curto (ordem de 50 linhas ou menos)
       Nesses casos o papel 'conferencia' (qwen3:30b-a3b) e 'consultar_papel' (papeis de nuvem) entram como SEGUNDA OPINIÃO,
       para conferir uma derivação já feita, nunca como fonte primária dela.

    3. DESEMPATE: se a tarefa é pensar, resolver aqui; se é processar, delegar.
       Na dúvida, escrever a formulação ou o código aqui e usar o Ubuntu para executar e testar.

    4. VALIDAÇÃO EMPÍRICA, PROPORCIONAL AO RISCO:
       - código que vai para entregável, cliente ou modelo: execução obrigatória no Ubuntu,
         com asserções, conferência de unidades, CRS e totais de controle
       - trecho ilustrativo de poucas linhas em uma explicação: não precisa rodar, mas deve
         vir rotulado como ilustrativo

    5. FRONTEIRA DE DADOS (atenção, ponto crítico):
       As ferramentas de nuvem ('analisar_mapa_kimi_k3' e os papeis '-nuvem' via 'consultar_papel')
       ENVIAM O CONTEÚDO PARA FORA da Workstation, para APIs externas. Elas não atendem ao
       critério (b) de confidencialidade. Para dado sensível, usar apenas modelos locais
       do Ollama, OR-Tools e 'analisar_mapa_local_visao'.
    """
    cmd = (f"{ECOSSISTEMA}/bin/inventario.py --resumo; echo; {ECOSSISTEMA}/bin/llm.py --listar; echo; "
           f"echo 'Via preferencial para modelos: consultar_papel. Regras completas: {ECOSSISTEMA}/CLAUDE.md'")
    return await _executar_async(cmd, timeout=60)


def _caminho_ubuntu(caminho: str) -> str:
    """Converte caminho do Windows em D: para o ponto de montagem na Ubuntu."""
    c = caminho.replace("\\", "/")
    return "/media/mateus/DADOS_01/" + c[3:] if c.lower().startswith("d:/") else caminho


def _comando_llm(args: list, texto: str = "") -> str:
    """Monta o script bash que chama o gateway; texto inline vai por heredoc com marcador unico."""
    linhas = []
    if texto:
        tmp = f"/tmp/llm_in_{uuid.uuid4().hex[:10]}.txt"
        marca = f"__FIM_{uuid.uuid4().hex}__"
        linhas.append(f"cat > {tmp} <<'{marca}'\n{texto}\n{marca}")
        args = list(args) + ["--arquivo", tmp]
    linhas.append(f"{ECOSSISTEMA}/bin/llm.py " + " ".join(shlex.quote(str(a)) for a in args))
    if texto:
        linhas.append(f"rc=$?; rm -f {tmp}; exit $rc")
    return "\n".join(linhas)


@mcp.tool()
async def consultar_papel(papel: str, instrucao: str, caminho_arquivo: str = "", texto: str = "",
                          partes: bool = False, nuvem: bool = False, caminho_saida: str = "",
                          consolidar: str = "concatenar", max_tokens: int = 0, background: bool = False,
                          ocr: bool = False) -> str:
    """VIA PREFERENCIAL para acionar modelos: chama ~/ecossistema/bin/llm.py na Ubuntu pelo PAPEL.
    Papeis vigentes: ver obter_catalogo_e_diretrizes_modelos (ex.: doc, doc-longo, codigo, raciocinio-local, conferencia, visao, embeddings, raciocinio-nuvem, redacao-nuvem). O gateway usa contexto fixo por papel, RECUSA em vez de truncar,
    divide documento longo com partes=True e exige nuvem=True para papel de nuvem
    (o conteudo sai da workstation: nunca com dado sigiloso).
    - caminho_arquivo: PDF, DOCX, PPTX, XLSX, HTML (convertidos via Docling, com cache e marcadores de pagina)
      ou texto (.txt/.md/.csv/.json); caminho D:\\ e convertido. Alternativa: texto inline.
    - ocr=True: PDF digitalizado (OCRmyPDF por 300 DPI antes do Docling). Sem ele, PDF sem texto e recusado.
    - caminho_saida: grava a resposta em arquivo e devolve so estatisticas (economia de contexto).
    - consolidar: concatenar (extracao, padrao) ou llm (sintese) no modo partes.
    - background=True para documento longo com partes; acompanhar com consultar_job_ubuntu.
    """
    args = ["--papel", papel, "--instrucao", instrucao, "--consolidar", consolidar]
    if caminho_arquivo:
        args += ["--arquivo", _caminho_ubuntu(caminho_arquivo)]
    if partes:
        args.append("--partes")
    if nuvem:
        args.append("--nuvem")
    if ocr:
        args.append("--ocr")
    if caminho_saida:
        args += ["--saida", _caminho_ubuntu(caminho_saida)]
    if max_tokens:
        args += ["--max-tokens", int(max_tokens)]
    cmd = _comando_llm(args, "" if caminho_arquivo else texto)
    loop = asyncio.get_running_loop()
    return await loop.run_in_executor(_POOL, _executar_job, cmd, "transporte", "bash",
                                      f"llm_{papel}", "", background, SSH_TIMEOUT_S)

@mcp.tool()
async def consultar_acervo_referencias(pergunta: str, subarea: str = "", k: int = 6, filtro: str = "",
                                      por_documento: int = 2, rerank_nuvem: bool = False) -> str:
    """BUSCA na base de conhecimento do acervo 40 - REFERENCIAS (1.945 documentos, uma colecao por
    subarea da taxonomia v2). Devolve trechos com citacao: titulo, ano, veiculo, PAGINA e arquivo.
    Diferente de buscar_similaridade_local, que so REORDENA trechos ja em maos: esta ferramenta busca.
    - subarea: vazio busca em todas; ou chaves separadas por virgula, ex.: "demanda_escolha_discreta,transporte_publico_tpc"
    - filtro: SQL sobre metadado, ex.: "natureza = 'norma_manual' AND ano >= 2015"
    - por_documento: maximo de trechos do mesmo arquivo (padrao 2, para o topo nao ser um documento so)
    Ler os k primeiros: a similaridade e cosseno do embedder qwen3-embedding:4b, nao relevancia julgada.
    - rerank_nuvem (padrao False): reordena os 20 melhores com nemotron-3.5-rerank-8b da NVIDIA.
      ENVIA os trechos para fora da workstation; so existe para este acervo publico (colecoes ref40_*).
      Medido em 29/11/2026 (24 perguntas com gabarito, 3 passadas): documento certo em 1o lugar de 18 para
      22. A 2a linha da resposta diz se foi APLICADO (com a amplitude dos logits; baixa = desconfiar da
      ordem) ou NAO APLICADO (ex.: HTTP 422 do filtro de conteudo da NVIDIA), caso em que vale a ordem local.
    Acrescentada em 22/11/2026 (item 6 da fila). Ubuntu: ~/ecossistema/bin/consulta_acervo.py."""
    args = [pergunta, "-k", int(k), "--por-documento", int(por_documento)]
    if rerank_nuvem:
        args += ["--rerank-nuvem"]
    if subarea:
        args += ["--subarea", subarea]
    if filtro:
        args += ["--filtro", filtro]
    cmd = f"{ECOSSISTEMA}/bin/consulta_acervo.py " + " ".join(shlex.quote(str(x)) for x in args)
    loop = asyncio.get_running_loop()
    return await loop.run_in_executor(_POOL, _executar_job, cmd, "transporte", "bash",
                                      "acervo", "", False, SSH_TIMEOUT_S)


@mcp.tool()
async def pesquisar_problema_acervo(pergunta: str, k: int = 8, subarea: str = "",
                                    responder: bool = True, sem_rerank: bool = False,
                                    pratica: bool = False,
                                    background: bool | None = None) -> str:
    """PROBLEMA DE PESQUISA no acervo 40 - REFERENCIAS: para a pergunta que a busca por termo NAO
    resolve ("qual e o metodo mais adequado para...", "como garantir que...", "como validar...").
    Com responder=True (padrao) devolve a RESPOSTA ao problema, com a pagina citada em cada
    afirmacao; com responder=False devolve so a lista de paginas.

    Diferenca em relacao a consultar_acervo_referencias: aquela embute a SUA frase e procura
    trechos parecidos com ela. Esta decompoe a pergunta em 4 a 6 subconsultas no vocabulario do
    metodo (nome de manual, de norma, termo de literatura), cada uma em portugues E em ingles,
    usa a decomposicao para eleger os DOCUMENTOS, procura dentro deles a PAGINA de conteudo
    (descartando sumario, referencias, capa, titulo solto e tabela sem rotulo pela classificacao
    estrutural do acervo), traz as paginas vizinhas, reordena pela pergunta original com o
    reordenador da NVIDIA e escreve a resposta.

    Por que existe (medicao de 29/11/2026): Mateus julgou as cegas 191 trechos de 13 perguntas
    dele, em duas rodadas. Em 9 das 13 nenhum trecho respondia. A sonda mostrou que o acervo TEM o
    material (Seo et al. 2019 para velocidade de fluxo livre por dado de sonda, Macias para area
    de captacao de pedestre, Cascetta para alocacao de transporte publico): quem falhava era a
    FORMULACAO da consulta. A segunda rodada mostrou o resto: a subconsulta acerta o DOCUMENTO e
    erra a PAGINA, trazendo capa, sumario e lista de referencias. Dai os dois niveis e o filtro
    estrutural. Tres quartos do acervo estao em ingles.

    - k: paginas usadas na resposta (padrao 8).
    - subarea: vazio busca nas 22 colecoes; ou chaves separadas por virgula.
    - responder=False: devolve a lista de paginas sem escrever a resposta (mais rapido).
    - sem_rerank=True: fica na ordem local de similaridade, sem mandar os trechos para a NVIDIA.
    - pratica=True (PROPOSTO em 29/11/2026, ainda a aprovar): abre pela BASE DE PRATICA de
      consultoria e so depois vai a literatura, usando os termos de literatura da pratica achada
      para procurar APOIO ou CONTRADICAO, e responde em quatro secoes (o que fazer, apoio e limites
      na literatura, cuidados, lacunas). Existe porque as 13 respostas com 171 citacoes conferidas
      da versao da tarde nao resolveram os problemas do Mateus: o que resolve e pratica de
      consultoria, que nao esta escrita no acervo. Pratica ainda nao aprovada por ele aparece
      marcada "(a aprovar)". FRONTEIRA DE DADOS deste parametro: so vao a nuvem as entradas
      APROVADAS pelo Mateus e as de MEDICAO do proprio ecossistema; entrada generalizada do acervo
      de projetos fica retida e volta em bloco escrito pelo codigo, sem passar por modelo.
    - background: deixe em branco e a ferramenta decide (com responder=True vai para background,
      porque passa dos 45 s). background=True devolve job_id na hora, para acompanhar com
      consultar_job_ubuntu; background=False forca o primeiro plano, com teto de 170 s.

    A resposta sai em portugues do Brasil com citacao [Titulo, ano, p. N] em cada afirmacao, uma
    secao "Lacunas" com o que o acervo nao cobre e os rotulos [verificado: fonte], [premissa] e
    [estimativa]. TODA citacao e conferida POR CODIGO contra as paginas efetivamente entregues ao
    modelo; citacao que nao casa aparece na saida como ORFA e a resposta vem marcada REPROVADA.

    ENVIA PARA FORA DA WORKSTATION o texto da pergunta, as subconsultas, os trechos candidatos e,
    com responder=True, as paginas escolhidas (papel de nuvem deepseek-flash e reordenador da
    NVIDIA). So existe para este acervo publico: nunca usar com pergunta que contenha dado de
    cliente.
    Tempo medido em 29/11/2026: 35 a 60 s sem resposta e 90 a 150 s com resposta, com a GPU
    compartilhada com outro lote. Ubuntu: ~/ecossistema/bin/pesquisa_problema.py."""
    args = [pergunta, "-k", int(k)]
    if subarea:
        args += ["--subarea", subarea]
    if sem_rerank:
        args.append("--sem-rerank")
    if pratica:
        # --pratica ja implica a busca em dois niveis e a resposta, e dispensa o passo de
        # suficiencia pelo mesmo motivo de --responder.
        args += ["--pratica", "--sem-suficiencia"]
    elif responder:
        # --responder ja implica a busca em dois niveis e dispensa o passo de suficiencia, que em
        # 13 de 13 perguntas devolveu "cobre_em_parte" e nao discriminou nada. O que informa a
        # cobertura agora e a secao "Lacunas" da propria resposta.
        args += ["--responder", "--sem-suficiencia"]
    else:
        args.append("--dois-niveis")
    cmd = f"{ECOSSISTEMA}/bin/pesquisa_problema.py " + " ".join(shlex.quote(str(x)) for x in args)
    loop = asyncio.get_running_loop()
    # Pelo MECANISMO DE JOBS (e nao por comando direto) porque o fluxo tem duas a tres chamadas de
    # nuvem e uma busca em 22 colecoes: passa dos 45 s com folga. Com responder=True a mediana
    # medida fica acima de 100 s, perto do teto de primeiro plano (SSH_TIMEOUT_S, 170 s, abaixo
    # dos 240 s do Claude Desktop), e por isso o padrao vai para background: job_id na hora e
    # resultado inteiro depois, em vez de risco de estouro no meio da escrita da resposta.
    # Com pratica=True tambem vai para background: a mediana medida em 29/11 foi de 50 s por
    # pergunta (minimo 41, maximo 98) e o primeiro plano tem teto de 170 s.
    em_fundo = bool(responder or pratica) if background is None else bool(background)
    return await loop.run_in_executor(_POOL, _executar_job, cmd, "transporte", "bash",
                                      "pesquisa_problema", "", em_fundo, SSH_TIMEOUT_S)


@mcp.tool()
async def consultar_modelo_local(modelo: str, prompt: str, num_ctx: int = 16384) -> str:
    """[LEGADO] Consulta direta a um modelo local pelo nome. Preferir consultar_papel.
    Agora passa pelo gateway llm.py com num_ctx fixo e RECUSA se o prompt nao couber.
    Motivo: sem num_ctx, o Ollama descartava ~metade do contexto e guardava so o final do texto, sem aviso.
    """
    cmd = _comando_llm(["--modelo", modelo, "--ctx", int(num_ctx)], prompt)
    loop = asyncio.get_running_loop()
    return await loop.run_in_executor(_POOL, _executar_job, cmd, "transporte", "bash",
                                      f"llm_{modelo}", "", False, SSH_TIMEOUT_S)

@mcp.tool()
def buscar_similaridade_local(pergunta: str, trechos: list[str]) -> str:
    """Ranqueia trechos documentais por similaridade semântica em relação a uma consulta técnica
    utilizando o modelo qwen3-embedding:4b no Ollama local (100% offline; 10/10 no bench de parafrase em portugues).
    """
    if not trechos:
        return "Erro: Nenhum trecho fornecido para ranqueamento."

    def _obter_vetor_local(texto: str) -> list:
        payload = {"model": "qwen3-embedding:4b", "prompt": texto}
        r = requests.post(f"{OLLAMA_HOST}/api/embeddings", json=payload, timeout=20)
        r.raise_for_status()
        return r.json()["embedding"]

    def _cosseno(v1, v2):
        dot = sum(a * b for a, b in zip(v1, v2))
        norm1 = math.sqrt(sum(a * a for a in v1))
        norm2 = math.sqrt(sum(b * b for b in v2))
        return dot / (norm1 * norm2) if (norm1 and norm2) else 0.0

    try:
        vetor_q = _obter_vetor_local(pergunta)
        ranqueados = []
        for i, t in enumerate(trechos):
            vt = _obter_vetor_local(t)
            score = _cosseno(vetor_q, vt)
            ranqueados.append((score, i + 1, t))

        ranqueados.sort(key=lambda x: x[0], reverse=True)

        linhas = [f"=== RANQUEAMENTO SEMÂNTICO LOCAL RAG (CONSULTA: '{pergunta}') ==="]
        for score, idx, t in ranqueados:
            linhas.append(f"• [Score: {score:.4f}] (Trecho #{idx}):\n  {t}\n")
        return "\n".join(linhas)
    except Exception as e:
        return f"Falha no RAG semântico local: {str(e)}"

@mcp.tool()
async def reranquear_trechos(pergunta: str, trechos: list[str], modelo: str = "Qwen/Qwen3-Reranker-0.6B") -> str:
    """Reordena trechos recuperados por relevancia real para a pergunta (cross-encoder na RTX 5060 Ti
    da Workstation Ubuntu, venv 'transporte'; 100% offline apos o primeiro download do modelo).
    Complemento de buscar_similaridade_local: use quando houver quase-duplicatas (mesmo tema,
    numeros parecidos) ou quando os scores de cosseno estiverem colados no topo.
    Modelo padrao: Qwen3-Reranker-0.6B (0,6B, multilingue, campeao do teste de quase-duplicatas);
    alternativa mais pesada: BAAI/bge-reranker-v2-m3.
    Execucao remota via mecanismo de jobs (~/.claude_jobs), como as demais ferramentas do servidor."""
    if not trechos:
        return "Erro: nenhum trecho fornecido."
    payload = json.dumps({"q": pergunta, "t": trechos, "m": modelo}, ensure_ascii=False)
    codigo = (
        "import json, sys\n"
        "try:\n"
        "    from sentence_transformers import CrossEncoder\n"
        "except ImportError:\n"
        "    print(\"Erro: sentence-transformers nao instalado no venv 'transporte'. \"\n"
        "          \"Instale com: pip install sentence-transformers\"); sys.exit(0)\n"
        f"dados = json.loads({payload!r})\n"
        "try:\n"
        "    ce = CrossEncoder(dados['m'], device='cuda')\n"
        "    scores = ce.predict([(dados['q'], t) for t in dados['t']])\n"
        "    ordenado = sorted(enumerate(scores), key=lambda x: x[1], reverse=True)\n"
        "    linhas = [f\"=== RERANQUEAMENTO ({dados['m']}; consulta: '{dados['q'][:80]}') ===\"]\n"
        "    for rank, (i, s) in enumerate(ordenado, 1):\n"
        "        linhas.append(f\"{rank}o [score {float(s):.4f}] trecho #{i+1}:\\n  {dados['t'][i]}\")\n"
        "    print('\\n\\n'.join(linhas))\n"
        "except Exception as e:\n"
        "    print(f'Falha no reranking: {type(e).__name__}: {e}')\n"
    )
    loop = asyncio.get_running_loop()
    return await loop.run_in_executor(_POOL, _executar_job, codigo, "transporte", "python",
                                      "reranquear_trechos", "", False, SSH_TIMEOUT_S)

# ----------------------------------------------------------------------
# ROTEIRIZACAO (CVRP)
# Medicao de 21/10/2026 com bench/cvrp_cuopt_ortools.py, no desenho declarado
# citavel: frota travada no minimo teorico nas duas pontas e cuOpt em
# so_distancia. 200 pontos, frota 12, 10 s por solver: OR-Tools sem
# metaheuristica 23.192; com GUIDED_LOCAL_SEARCH 22.809 (ganho de 1,7%);
# cuOpt 21.023 (7,8% abaixo do OR-Tools). As tres solucoes passaram na
# verificacao independente. Consolidado da bateria: ate ~50 pontos os dois
# empatam (0,7%) e o OR-Tools basta; de 200 pontos para cima o cuOpt entrega
# de 5% a 10% com a mesma frota.
# Ressalva obrigatoria ao citar esses numeros: o teste e CVRP sintetico de
# deposito unico. Operacao real tem janela de tempo, jornada, frota heterogenea
# e multiplas garagens, e a vantagem pode ser outra.
# As duas ferramentas devolvem verificacao independente da solucao, recalculada
# a partir da matriz, sem usar nada interno do solver.
# ----------------------------------------------------------------------

_SCRIPT_CVRP_ORTOOLS = r'''
import json
from ortools.constraint_solver import routing_enums_pb2, pywrapcp

matriz = __MATRIZ__
demandas = __DEMANDAS__
capacidades = __CAPACIDADES__
num_veiculos = __NUM_VEICULOS__
deposito = __DEPOSITO__
orcamento = __ORCAMENTO__

# Custos inteiros em centesimos da unidade de entrada: o OR-Tools so trabalha
# com inteiros, e truncar para unidade perderia precisao em matrizes de tempo.
matriz_int = [[int(round(v * 100)) for v in linha] for linha in matriz]
demandas_int = [int(round(d)) for d in demandas]
capacidades_int = [int(round(c)) for c in capacidades]

manager = pywrapcp.RoutingIndexManager(len(matriz_int), num_veiculos, deposito)
routing = pywrapcp.RoutingModel(manager)

def custo_arco(i, j):
    return matriz_int[manager.IndexToNode(i)][manager.IndexToNode(j)]

idx_custo = routing.RegisterTransitCallback(custo_arco)
routing.SetArcCostEvaluatorOfAllVehicles(idx_custo)

def demanda_no(i):
    return demandas_int[manager.IndexToNode(i)]

idx_dem = routing.RegisterUnaryTransitCallback(demanda_no)
routing.AddDimensionWithVehicleCapacity(idx_dem, 0, capacidades_int, True, "Capacidade")

p = pywrapcp.DefaultRoutingSearchParameters()
p.first_solution_strategy = routing_enums_pb2.FirstSolutionStrategy.PATH_CHEAPEST_ARC
# A primeira solucao viavel e apenas o ponto de partida. Sem as duas linhas
# abaixo o solver para nela: em 200 pontos isso custou 1,7% de custo a mais.
p.local_search_metaheuristic = routing_enums_pb2.LocalSearchMetaheuristic.GUIDED_LOCAL_SEARCH
p.time_limit.FromSeconds(orcamento)

sol = routing.SolveWithParameters(p)
if not sol:
    print(json.dumps({"ok": False, "solver": "OR-Tools",
                      "erro": "nenhuma solucao viavel para as restricoes informadas"}))
    raise SystemExit(0)

rotas, custo_total = [], 0.0
for v in range(num_veiculos):
    i = routing.Start(v)
    seq, c, carga = [], 0, 0
    while not routing.IsEnd(i):
        no = manager.IndexToNode(i)
        carga += demandas_int[no]
        seq.append(no)
        ant = i
        i = sol.Value(routing.NextVar(i))
        c += routing.GetArcCostForVehicle(ant, i, v)
    seq.append(manager.IndexToNode(i))
    custo_total += c / 100.0
    if len(seq) > 2:
        rotas.append({"veiculo": v + 1, "sequencia_nos": seq,
                      "custo": round(c / 100.0, 2), "demanda_atendida": carga})

# ---- verificacao independente, recalculada pela matriz original ----
visitas = [n for r in rotas for n in r["sequencia_nos"][1:-1]]
esperados = sorted(set(range(len(matriz))) - {deposito})
dist = 0.0
for r in rotas:
    s = r["sequencia_nos"]
    dist += sum(matriz[a][b] for a, b in zip(s, s[1:]))
tolerancia = max(0.05, 0.001 * dist)

print(json.dumps({
    "ok": True,
    "solver": "OR-Tools",
    "custo_total": round(custo_total, 2),
    "veiculos_usados": len(rotas),
    "orcamento_s": orcamento,
    "metaheuristica": "GUIDED_LOCAL_SEARCH",
    "verificacao_independente": {
        "custo_recalculado": round(dist, 2),
        "confere": abs(dist - custo_total) <= tolerancia,
        "cobertura_ok": sorted(visitas) == esperados,
        "duplicados": len(visitas) - len(set(visitas)),
        "nos_faltando": sorted(set(esperados) - set(visitas))[:10],
        "capacidade_ok": all(r["demanda_atendida"] <= capacidades_int[r["veiculo"] - 1]
                             for r in rotas),
    },
    "rotas": rotas,
}, indent=2))
'''

_SCRIPT_CVRP_CUOPT = r'''
import importlib.util, json, pathlib
import numpy as np

CAMINHO = pathlib.Path("__BENCH__")
if not CAMINHO.exists():
    print(json.dumps({"ok": False, "erro": "bench nao encontrado em %s" % CAMINHO}))
    raise SystemExit(0)

spec = importlib.util.spec_from_file_location("cvrp_bench", CAMINHO)
bench = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bench)

matriz = np.asarray(__MATRIZ__, dtype=float)
demandas = np.asarray(__DEMANDAS__, dtype=float)
capacidade = __CAPACIDADE__
frota = __NUM_VEICULOS__
orcamento = __ORCAMENTO__

# Mesma escala do OR-Tools quando a matriz tem decimais, para que os custos das
# duas ferramentas fiquem na mesma unidade e sejam comparaveis.
escala = 1 if np.allclose(matriz, np.rint(matriz)) else 100
D = np.rint(matriz * escala).astype(np.int64)
dem = np.rint(demandas).astype(np.int64)

inst = dict(n=len(D) - 1, D=D, dem=dem, cap=int(round(capacidade)), frota=int(frota))

# so_distancia=True iguala o objetivo ao do OR-Tools: o cuOpt minimiza numero de
# veiculos ANTES do custo, e a frota travada em set_min_vehicles neutraliza isso.
r = bench.rodar_cuopt(inst, orcamento, so_distancia=True)
if not r.get("ok"):
    print(json.dumps({"ok": False, "solver": "cuOpt", "erro": r.get("erro")}))
    raise SystemExit(0)

v = bench.validar(r["rotas"], inst, r["custo_reportado"])
print(json.dumps({
    "ok": True,
    "solver": "cuOpt",
    "custo_total": round(r["custo_reportado"] / escala, 2),
    "veiculos_usados": v["veiculos_usados"],
    "frota_travada_em": int(frota),
    "orcamento_s": orcamento,
    "escala_aplicada": escala,
    "tempo_preparo_s": r["tempo_preparo_s"],
    "tempo_solve_s": r["tempo_solve_s"],
    "objetivo": r["objetivo"],
    "nota": r["nota"],
    "verificacao_independente": {
        "valida": v["valida"],
        "cobertura_ok": v["cobertura_ok"],
        "duplicados": v["duplicados"],
        "nos_faltando": v["faltando"],
        "capacidade_ok": v["capacidade_ok"],
        "carga_maxima": v["carga_maxima"],
        "custo_recalculado": round(v["distancia_recalculada"] / escala, 2),
        "confere": v["distancia_confere"],
    },
    "rotas": [{"veiculo": i + 1, "sequencia_clientes": rota}
              for i, rota in enumerate(r["rotas"]) if rota],
}, indent=2, default=str))
'''


def _conferir_entrada_cvrp(matriz, demandas, capacidades, num_veiculos, deposito) -> str:
    """Devolve mensagem de erro, ou string vazia se a instancia e coerente."""
    n = len(matriz)
    if n < 2:
        return "Erro: a matriz precisa ter pelo menos dois nos."
    if any(len(linha) != n for linha in matriz):
        return f"Erro: matriz nao quadrada ({n} linhas, larguras {sorted({len(l) for l in matriz})})."
    if len(demandas) != n:
        return f"Erro: {n} nos na matriz e {len(demandas)} demandas. O deposito tambem entra, com demanda zero."
    if not (0 <= deposito < n):
        return f"Erro: deposito {deposito} fora da faixa 0..{n - 1}."
    if demandas[deposito] not in (0, 0.0):
        return f"Erro: o deposito (indice {deposito}) tem demanda {demandas[deposito]}; deveria ser zero."
    if num_veiculos < 1:
        return "Erro: numero de veiculos deve ser ao menos 1."
    if len(capacidades) != num_veiculos:
        return (f"Erro: {num_veiculos} veiculos e {len(capacidades)} capacidades. "
                "Informar uma capacidade por veiculo.")
    if min(capacidades) <= 0:
        return "Erro: capacidade de veiculo deve ser estritamente positiva."
    if sum(demandas) > sum(capacidades):
        return (f"Erro: demanda total {sum(demandas):.0f} excede a capacidade total da frota "
                f"{sum(capacidades):.0f}. Instancia inviavel por construcao.")
    return ""


@mcp.tool()
async def otimizar_rotas_ortools(matriz_distancia: list[list[float]], demandas: list[float],
                                 capacidades_veiculos: list[float], num_veiculos: int,
                                 deposito: int = 0, orcamento_s: int = 10,
                                 background: bool = False) -> str:
    """Resolve CVRP com Google OR-Tools no env_transporte da Ubuntu (CPU).

    Aceita matriz de tempo ou distancia com decimais (convertida internamente
    para centesimos) e capacidade por veiculo, inclusive frota heterogenea.

    orcamento_s: tempo de busca em segundos (padrao 10). Usa PATH_CHEAPEST_ARC
    para a primeira solucao e GUIDED_LOCAL_SEARCH para melhorar dentro do
    orcamento. Orcamento maior melhora pouco e custa tempo de ponte.

    Preferir esta ferramenta ate ~50 pontos e sempre que a frota for
    heterogenea. Acima de ~200 pontos com frota homogenea, otimizar_rotas_cuopt
    costuma ser melhor. Para instancias grandes com orcamento alto, usar
    background=True e acompanhar com consultar_job_ubuntu.

    A saida traz verificacao independente: custo recalculado pela matriz,
    cobertura de todos os nos e respeito a capacidade por veiculo.
    """
    erro = _conferir_entrada_cvrp(matriz_distancia, demandas, capacidades_veiculos,
                                  num_veiculos, deposito)
    if erro:
        return erro

    script = (_SCRIPT_CVRP_ORTOOLS
              .replace("__MATRIZ__", repr(matriz_distancia))
              .replace("__DEMANDAS__", repr(demandas))
              .replace("__CAPACIDADES__", repr(capacidades_veiculos))
              .replace("__NUM_VEICULOS__", repr(int(num_veiculos)))
              .replace("__DEPOSITO__", repr(int(deposito)))
              .replace("__ORCAMENTO__", repr(int(orcamento_s))))

    loop = asyncio.get_running_loop()
    return await loop.run_in_executor(_POOL, _executar_job, script, "transporte", "python",
                                      "cvrp_ortools", "", background, int(orcamento_s) + 60)


@mcp.tool()
async def otimizar_rotas_cuopt(matriz_distancia: list[list[float]], demandas: list[float],
                               capacidades_veiculos: list[float], num_veiculos: int,
                               deposito: int = 0, orcamento_s: int = 10,
                               background: bool = False) -> str:
    """Resolve CVRP com NVIDIA cuOpt na GPU, no ambiente /mnt/nvme_lexar/envs/cuopt.

    PADRAO acima de ~200 pontos com frota homogenea. Reaproveita rodar_cuopt e
    validar de bench/cvrp_cuopt_ortools.py, funcoes que passaram pela bateria,
    em vez de reimplementar a chamada ao solver.

    Limites do que a funcao testada modela, recusados aqui com mensagem em vez
    de aproximacao silenciosa: frota homogenea (uma capacidade unica) e deposito
    no indice 0. Frota heterogenea ou deposito em outro indice vao para
    otimizar_rotas_ortools.

    O objetivo e igualado ao do OR-Tools (so distancia, frota travada em
    set_min_vehicles), para que os custos das duas ferramentas sejam
    comparaveis na mesma instancia. Custos nao comparaveis entre as duas
    indicam objetivo nao igualado, e nesse caso o resultado nao vale.

    O cuOpt e estocastico: repeticoes com o mesmo orcamento variam alguns
    decimos de por cento, e uma unica execucao nao e resultado.
    """
    erro = _conferir_entrada_cvrp(matriz_distancia, demandas, capacidades_veiculos,
                                  num_veiculos, deposito)
    if erro:
        return erro

    caps = sorted({int(round(c)) for c in capacidades_veiculos})
    if len(caps) > 1:
        return ("Erro: frota heterogenea. A funcao testada do cuOpt modela capacidade unica "
                f"(add_capacity_dimension), e foram informadas as capacidades {caps}. "
                "Usar otimizar_rotas_ortools, que aceita capacidade por veiculo.")
    if deposito != 0:
        return (f"Erro: deposito informado no indice {deposito}. A instancia do bench supoe o "
                "deposito no indice 0. Reordenar a matriz ou usar otimizar_rotas_ortools.")

    script = (_SCRIPT_CVRP_CUOPT
              .replace("__BENCH__", f"{ECOSSISTEMA}/bench/cvrp_cuopt_ortools.py")
              .replace("__MATRIZ__", repr(matriz_distancia))
              .replace("__DEMANDAS__", repr(demandas))
              .replace("__CAPACIDADE__", repr(caps[0]))
              .replace("__NUM_VEICULOS__", repr(int(num_veiculos)))
              .replace("__ORCAMENTO__", repr(int(orcamento_s))))

    loop = asyncio.get_running_loop()
    # Inicializacao de contexto CUDA mais o orcamento do solver.
    return await loop.run_in_executor(_POOL, _executar_job, script, "cuopt", "python",
                                      "cvrp_cuopt", "", background, int(orcamento_s) + 120)

# ----------------------------------------------------------------------
# 3. APIS DE ALTO DESEMPENHO (NVIDIA NGC)
# ----------------------------------------------------------------------
# APOSENTADA em 22/11/2026 por decisao de Mateus: modelo retirado do catalogo NVIDIA (HTTP 410).
# A funcao fica para historico, sem @mcp.tool(), e nao aparece mais para os clientes.
def raciocinar_ngc_kimi_k3(prompt: str, reasoning_effort: str = "high") -> str:
    """Aciona o modelo Moonshot Kimi-k3 via NVIDIA NGC para raciocínio analítico avançado,
    dedução matemática de sistemas de transporte e planejamento operacional formal.

    ATENÇÃO: envia o conteúdo para API externa. Não usar com dado de cliente, pesquisa bruta
    ou material sob NDA. Uso recomendado: segunda opinião sobre derivação já feita,
    verificação numérica independente ou caso limite. Não é fonte primária de decisão metodológica.
    """
    erro = _ngc_indisponivel()
    if erro:
        return erro
    payload = {
        "model": "moonshotai/kimi-k3",
        "messages": [{"role": "user", "content": prompt}],
        "max_tokens": 4096,
        "temperature": 0.3,
        "reasoning_effort": reasoning_effort,
        "stream": False
    }
    headers = {
        "Authorization": f"Bearer {NGC_KEY}",
        "Content-Type": "application/json",
        "Accept": "application/json"
    }
    try:
        resp = requests.post(NGC_ENDPOINT, headers=headers, json=payload, timeout=240)
        resp.raise_for_status()
        return resp.json()["choices"][0]["message"]["content"]
    except Exception as e:
        return f"Falha na API Moonshot Kimi-k3 (NGC): {str(e)}"

# APOSENTADA em 22/11/2026 por decisao de Mateus: modelo retirado do catalogo NVIDIA (HTTP 410).
# A funcao fica para historico, sem @mcp.tool(), e nao aparece mais para os clientes.
def extrair_tabela_grafico_deplot(caminho_imagem: str, prompt_instrucao: str = "") -> str:
    """Converte gráficos de carregamento, curvas de tráfego, histogramas e diagramas em tabelas estruturadas
    usando o modelo Google DePlot via NVIDIA NGC API.
    Aceita caminhos do Windows (ex: 'D:\\...') ou do Ubuntu (ex: '/media/mateus/DADOS_01/...').

    ATENÇÃO: a imagem é enviada para API externa. Para figura de relatório sob NDA,
    usar 'analisar_mapa_local_visao' ou digitalizar manualmente.
    """
    erro = _ngc_indisponivel()
    if erro:
        return erro
    caminho_limpo = caminho_imagem.replace("\\", "/")
    if caminho_limpo.lower().startswith("d:/"):
        caminho_ubuntu = "/media/mateus/DADOS_01/" + caminho_limpo[3:]
    else:
        caminho_ubuntu = caminho_imagem

    if not prompt_instrucao or not prompt_instrucao.strip():
        prompt_instrucao = "Generate underlying data table of the figure below:"

    script_py = f"""
import base64, io, os, sys, requests
from PIL import Image

caminho = {repr(caminho_ubuntu)}
prompt = {repr(prompt_instrucao)}
ngc_key = {repr(NGC_KEY)}

if not os.path.exists(caminho):
    print(f"Erro: Arquivo '{{caminho}}' não encontrado.")
    sys.exit(1)

with Image.open(caminho) as img:
    img = img.convert("RGB")
    w, h = img.size
    max_dim = 2048
    if max(w, h) > max_dim:
        scale = max_dim / max(w, h)
        img = img.resize((int(w * scale), int(h * scale)), Image.Resampling.LANCZOS)
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=92, optimize=True)
    img_b64 = base64.b64encode(buf.getvalue()).decode("utf-8")

payload = {{
    "model": "google/deplot",
    "messages": [
        {{
            "role": "user",
            "content": [
                {{"type": "text", "text": prompt}},
                {{"type": "image_url", "image_url": {{"url": f"data:image/jpeg;base64,{{img_b64}}"}} }}
            ]
        }}
    ],
    "max_tokens": 4096,
    "temperature": 0.1,
    "stream": False
}}

headers = {{
    "Authorization": f"Bearer {{ngc_key}}",
    "Content-Type": "application/json",
    "Accept": "application/json"
}}

try:
    resp = requests.post("https://integrate.api.nvidia.com/v1/chat/completions", headers=headers, json=payload, timeout=240)
    resp.raise_for_status()
    print(resp.json()["choices"][0]["message"]["content"])
except Exception as e:
    print(f"Falha na extração DePlot: {{str(e)}}")
    if 'resp' in locals() and resp.text:
        print(f"Detalhes: {{resp.text}}")
"""
    b64 = base64.b64encode(script_py.encode("utf-8")).decode("ascii")
    cmd = f"/usr/bin/python3 -c \"import base64; exec(compile(base64.b64decode('{b64}').decode('utf-8'), '<string>', 'exec'))\""
    return _executar_ssh_paramiko(cmd, timeout=200)

# APOSENTADA em 22/11/2026 por decisao de Mateus: modelo retirado do catalogo NVIDIA (HTTP 410).
# A funcao fica para historico, sem @mcp.tool(), e nao aparece mais para os clientes.
def consultar_ngc_llama33_70b(prompt: str, system_prompt: str = "") -> str:
    """Executa o Llama 3.3 70B Instruct via NVIDIA NGC para redação técnica, relatórios formais
    e síntese de memoriais descritivos extensos.

    ATENÇÃO: envia o conteúdo para API externa. Não usar com dado de cliente ou material sob NDA.
    Uso recomendado: sumarização de texto longo já público. A redação técnica final de
    relatório, proposta ou parecer não deve ser delegada.
    """
    erro = _ngc_indisponivel()
    if erro:
        return erro
    messages = []
    if system_prompt and system_prompt.strip():
        messages.append({"role": "system", "content": system_prompt})
    messages.append({"role": "user", "content": prompt})

    payload = {
        "model": "meta/llama-3.3-70b-instruct",
        "messages": messages,
        "temperature": 0.2,
        "max_tokens": 8192
    }
    headers = {
        "Authorization": f"Bearer {NGC_KEY}",
        "Content-Type": "application/json",
        "Accept": "application/json"
    }
    try:
        r = requests.post(NGC_ENDPOINT, headers=headers, json=payload, timeout=220)
        r.raise_for_status()
        return r.json()["choices"][0]["message"]["content"]
    except Exception as e:
        return f"Falha na API Llama 3.3 70B (NGC): {str(e)}"

@mcp.tool()
def analisar_mapa_kimi_k3(caminho_imagem: str, prompt_analise: str = "", reasoning_effort: str = "high") -> str:
    """Analisa imagens de mapas, plantas e traçados usando o Kimi-k3, chamado DIRETO na Moonshot.
    (28/11/2026: a NVIDIA retirou o kimi-k3 do catalogo, HTTP 410; o nome da ferramenta foi mantido.)
    reasoning_effort: low, high ou max (a API aceita valor invalido em silencio, por isso a checagem e local).

    ATENÇÃO: a imagem é enviada para API externa. Para mapa de projeto sob NDA,
    usar 'analisar_mapa_local_visao' (100% offline).
    """
    if reasoning_effort not in ("low", "high", "max"):
        return "Erro: reasoning_effort deve ser low, high ou max."
    caminho_limpo = caminho_imagem.replace("\\", "/")
    if caminho_limpo.lower().startswith("d:/"):
        caminho_ubuntu = "/media/mateus/DADOS_01/" + caminho_limpo[3:]
    else:
        caminho_ubuntu = caminho_imagem

    if not prompt_analise or not prompt_analise.strip():
        prompt_analise = (
            "Você é um engenheiro especialista em planejamento de transportes e SIG. "
            "Analise detalhadamente esta imagem técnica. Deduza a hierarquia viária, identifique nós críticos "
            "de circulação, examine sobreposições de bacias de captação e apresente deduções técnicas fundamentadas."
        )

    # A chave NAO sai do Windows: o script le MOONSHOT_API_KEY do .env da propria Ubuntu.
    script_py = f"""
import base64, io, os, re, sys, requests
from PIL import Image

caminho = {repr(caminho_ubuntu)}
prompt = {repr(prompt_analise)}
effort = {repr(reasoning_effort)}

chave = ""
for env in (os.path.expanduser("~/TransportMCP/.env"),):
    if os.path.exists(env):
        for linha in open(env, encoding="utf-8"):
            if linha.startswith("MOONSHOT_API_KEY="):
                chave = linha.split("=", 1)[1].strip().strip('"').strip("'")
if not chave:
    print("Erro: MOONSHOT_API_KEY ausente em ~/TransportMCP/.env na Ubuntu.")
    sys.exit(1)

if not os.path.exists(caminho):
    print(f"Erro: Arquivo '{{caminho}}' não encontrado.")
    sys.exit(1)

with Image.open(caminho) as img:
    img = img.convert("RGB")
    w, h = img.size
    max_dim = 2048
    if max(w, h) > max_dim:
        scale = max_dim / max(w, h)
        img = img.resize((int(w * scale), int(h * scale)), Image.Resampling.LANCZOS)
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=88, optimize=True)
    img_b64 = base64.b64encode(buf.getvalue()).decode("utf-8")

# kimi-k3 recusa temperatura diferente de 1: o campo e omitido.
payload = {{
    "model": "kimi-k3",
    "messages": [{{"role": "user", "content": [
        {{"type": "text", "text": prompt}},
        {{"type": "image_url", "image_url": {{"url": f"data:image/jpeg;base64,{{img_b64}}"}} }}
    ]}}],
    "max_tokens": 8192,
    "reasoning_effort": effort,
    "stream": False
}}
try:
    resp = requests.post("https://api.moonshot.ai/v1/chat/completions",
                         headers={{"Authorization": f"Bearer {{chave}}", "Content-Type": "application/json"}},
                         json=payload, timeout=190)
    resp.raise_for_status()
    msg = resp.json()["choices"][0]["message"]
    txt = (msg.get("content") or "").strip()
    if not txt:
        print("Aviso: resposta vazia (orcamento de saida gasto raciocinando). Tente reasoning_effort=low.")
    else:
        print(txt)
except Exception as e:
    corpo = resp.text[:400] if 'resp' in locals() else ""
    print("Falha na API Moonshot (kimi-k3): " + re.sub(r"(Bearer|key=)\\s*\\S+", r"\\1 ***", str(e) + " " + corpo))
"""
    b64 = base64.b64encode(script_py.encode("utf-8")).decode("ascii")
    cmd = f"/usr/bin/python3 -c \"import base64; exec(compile(base64.b64decode('{b64}').decode('utf-8'), '<string>', 'exec'))\""
    return _executar_ssh_paramiko(cmd, timeout=200)

@mcp.tool()
def analisar_mapa_local_visao(caminho_imagem: str, prompt_analise: str = "") -> str:
    """Realiza análise visual de mapas e traçados usando o modelo local qwen2.5vl:7b (100% offline; campeao do bench de visao 5/5)."""
    caminho_limpo = caminho_imagem.replace("\\", "/")
    if caminho_limpo.lower().startswith("d:/"):
        caminho_ubuntu = "/media/mateus/DADOS_01/" + caminho_limpo[3:]
    else:
        caminho_ubuntu = caminho_imagem

    if not prompt_analise or not prompt_analise.strip():
        prompt_analise = (
            "Analise este mapa sob a ótica de engenharia de transportes e SIG. "
            "Identifique a hierarquia da rede viária, bacias de captação pedonal, eixos principais e eventuais gargalos."
        )

    script_py = f"""
import base64, requests, json, sys, os
caminho = {repr(caminho_ubuntu)}
if not os.path.exists(caminho):
    print(f"Erro: Arquivo {{caminho}} não encontrado.")
    sys.exit(1)

with open(caminho, 'rb') as f:
    img_b64 = base64.b64encode(f.read()).decode('utf-8')

payload = {{
    'model': 'qwen2.5vl:7b',
    'prompt': {repr(prompt_analise)},
    'images': [img_b64],
    'stream': False
}}
r = requests.post('http://localhost:11434/api/generate', json=payload, timeout=180)
if r.status_code == 200:
    print(r.json().get('response', 'Sem resposta.'))
else:
    print(f"Erro HTTP {{r.status_code}}: {{r.text}}")
"""
    b64 = base64.b64encode(script_py.encode("utf-8")).decode("ascii")
    cmd = f"/usr/bin/python3 -c \"import base64; exec(compile(base64.b64decode('{b64}').decode('utf-8'), '<string>', 'exec'))\""
    return _executar_ssh_paramiko(cmd, timeout=200)

# APOSENTADA em 22/11/2026 por decisao de Mateus: modelo retirado do catalogo NVIDIA (HTTP 410).
# A funcao fica para historico, sem @mcp.tool(), e nao aparece mais para os clientes.
def analisar_mapa_sig_ngc(caminho_imagem: str, prompt_analise: str = "") -> str:
    """Análise multimodal direta de mapas via Llama 3.2 Vision 11B na API NVIDIA NGC."""
    caminho_limpo = caminho_imagem.replace("\\", "/")
    if caminho_limpo.lower().startswith("d:/"):
        caminho_ubuntu = "/media/mateus/DADOS_01/" + caminho_limpo[3:]
    else:
        caminho_ubuntu = caminho_imagem

    if not prompt_analise or not prompt_analise.strip():
        prompt_analise = (
            "Você é um engenheiro especialista em planejamento de transportes e SIG. "
            "Analise tecnicamente este mapa. Identifique a hierarquia viária, bacias de captação pedonal, "
            "eixos de transporte coletivo, pontos de integração e eventuais restrições físicas."
        )

    codigo_py = f"""
import sys
sys.path.insert(0, '/home/mateus')
from test_vision_ngc import analisar_mapa_ngc

caminho = {repr(caminho_ubuntu)}
prompt = {repr(prompt_analise)}
analisar_mapa_ngc(caminho, prompt)
"""
    b64 = base64.b64encode(codigo_py.encode("utf-8")).decode("ascii")
    cmd = f"/usr/bin/python3 -c \"import base64; exec(compile(base64.b64decode('{b64}').decode('utf-8'), '<string>', 'exec'))\""
    return _executar_ssh_paramiko(cmd, timeout=200)

# ======================================================================
# NUCLEO DE EXECUCAO REMOTA (revisao 2026-09-18)
#
# Problemas corrigidos em relacao a versao anterior:
#  1. O Claude Desktop abandona a chamada apos ~240 s. O timeout interno era 400 s, entao
#     qualquer comando lento aparecia como "falhou" mesmo quando terminava na Ubuntu.
#     Agora: limite duro de SSH_TIMEOUT_S (padrao 170 s) para execucao em primeiro plano
#     e modo background (nohup + setsid) com consulta posterior do log.
#  2. stdout e stderr eram lidos em sequencia; se o processo remoto escrevesse muito em
#     stderr, o canal paramiko travava (deadlock). Agora os dois fluxos sao drenados juntos.
#  3. Codigo era injetado na linha de comando (base64 + exec). Funciona, mas nao deixa
#     rastro e nao serve para jobs longos. Agora o codigo e gravado via SFTP em
#     ~/.claude_jobs/<job>.py|.sh e executado a partir do arquivo, com log e codigo de saida.
#  4. Ferramentas sincronas bloqueavam o loop de eventos: um comando travado segurava
#     TODAS as chamadas seguintes. Agora a execucao SSH roda em thread e as ferramentas
#     de execucao sao assincronas.
#  5. Saida ilimitada consumia contexto. Agora retorna-se o final da saida (MAX_SAIDA_CHARS).
# ======================================================================
JOBS_DIR = os.environ.get("UBUNTU_JOBS_DIR", f"/home/{UBUNTU_USER}/.claude_jobs")
SSH_TIMEOUT_S = int(os.environ.get("SSH_TIMEOUT_S", "170"))      # < 240 s do Claude Desktop
SSH_TIMEOUT_MAX = 200                                              # teto absoluto em primeiro plano
MAX_SAIDA_CHARS = int(os.environ.get("MAX_SAIDA_CHARS", "12000"))
VENVS = {"transporte": f"/home/{UBUNTU_USER}/env_transporte",
         "trtllm": f"/home/{UBUNTU_USER}/env_trtllm",
         "cuopt": os.environ.get("UBUNTU_CUOPT_ENV", "/mnt/nvme_lexar/envs/cuopt")}
_POOL = concurrent.futures.ThreadPoolExecutor(max_workers=4)


def _venv(ambiente: str) -> str:
    return VENVS.get(ambiente, VENVS["transporte"])


def _cortar(texto: str, limite: int = MAX_SAIDA_CHARS) -> str:
    if len(texto) <= limite:
        return texto
    return f"[... saida truncada: {len(texto)} caracteres no total; exibindo os ultimos {limite} ...]\n" + texto[-limite:]


def _conectar() -> "paramiko.SSHClient":
    client = paramiko.SSHClient()
    client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    chave = paramiko.Ed25519Key.from_private_key_file(SSH_KEY_PATH)
    client.connect(UBUNTU_IP, username=UBUNTU_USER, pkey=chave, timeout=15, banner_timeout=20, auth_timeout=20)
    return client


def _ssh_exec_drenando(client, comando: str, timeout: int) -> tuple[str, str, int]:
    """Executa e drena stdout/stderr simultaneamente. Retorna (out, err, rc). rc=-1 se estourou o tempo."""
    chan = client.get_transport().open_session()
    chan.settimeout(5.0)
    chan.exec_command(comando)
    out, err = bytearray(), bytearray()
    inicio = time.monotonic()
    rc = None
    while True:
        atividade = False
        while chan.recv_ready():
            out += chan.recv(65536); atividade = True
        while chan.recv_stderr_ready():
            err += chan.recv_stderr(65536); atividade = True
        if chan.exit_status_ready() and not chan.recv_ready() and not chan.recv_stderr_ready():
            rc = chan.recv_exit_status()
            break
        if time.monotonic() - inicio > timeout:
            rc = -1
            break
        if not atividade:
            time.sleep(0.05)
    try:
        chan.close()
    except Exception:
        pass
    return out.decode("utf-8", errors="replace"), err.decode("utf-8", errors="replace"), rc


def _executar_bloqueante(comando: str, timeout: int) -> str:
    timeout = max(5, min(int(timeout), SSH_TIMEOUT_MAX))
    client = None
    try:
        client = _conectar()
        out, err, rc = _ssh_exec_drenando(client, comando, timeout)
        partes = []
        if out.strip():
            partes.append(out.strip())
        if err.strip():
            partes.append(f"[stderr]: {err.strip()}")
        if rc == -1:
            partes.append(f"[TIMEOUT] {timeout} s excedidos em primeiro plano. Para trabalhos longos use background=True "
                          f"e acompanhe com consultar_job_ubuntu(job_id).")
        elif rc not in (0, None):
            partes.append(f"[codigo de saida: {rc}]")
        return _cortar("\n".join(partes)) if partes else "Executado com sucesso (sem saida textual)."
    except Exception as e:
        return f"Erro na conexao SSH: {type(e).__name__}: {e}"
    finally:
        if client is not None:
            try:
                client.close()
            except Exception:
                pass


def _executar_ssh_paramiko(comando: str, timeout: int = SSH_TIMEOUT_S) -> str:
    """Compatibilidade com as ferramentas antigas: execucao sincrona com limite duro de tempo."""
    fut = _POOL.submit(_executar_bloqueante, comando, timeout)
    try:
        return fut.result(timeout=min(int(timeout), SSH_TIMEOUT_MAX) + 15)
    except concurrent.futures.TimeoutError:
        return (f"[TIMEOUT] a execucao nao retornou em {timeout} s. O processo remoto pode continuar rodando. "
                f"Use background=True para trabalhos longos.")


async def _executar_async(comando: str, timeout: int = SSH_TIMEOUT_S) -> str:
    loop = asyncio.get_running_loop()
    return await loop.run_in_executor(_POOL, _executar_ssh_paramiko, comando, timeout)


def _gravar_arquivo_remoto(client, caminho: str, conteudo: str) -> None:
    sftp = client.open_sftp()
    try:
        try:
            sftp.stat(JOBS_DIR)
        except IOError:
            sftp.mkdir(JOBS_DIR, mode=0o700)
        with sftp.file(caminho, "w") as f:
            f.write(conteudo.encode("utf-8"))
        sftp.chmod(caminho, 0o700)
    finally:
        sftp.close()


def _novo_job_id(nome_job: str) -> str:
    base = re.sub(r"[^A-Za-z0-9_-]+", "_", nome_job.strip())[:40] if nome_job else "job"
    return f"{time.strftime('%Y%m%d_%H%M%S')}_{base}_{uuid.uuid4().hex[:6]}"


def _preparar_job(conteudo: str, ambiente: str, tipo: str, nome_job: str, diretorio_trabalho: str) -> tuple[str, str]:
    """Grava o script na Ubuntu e devolve (job_id, comando_de_execucao_em_primeiro_plano)."""
    job_id = _novo_job_id(nome_job)
    venv = _venv(ambiente)
    cd = f"cd {shlex.quote(diretorio_trabalho)} && " if diretorio_trabalho else ""
    if tipo == "python":
        arq = f"{JOBS_DIR}/{job_id}.py"
        exec_cmd = f"{cd}export PYTHONUNBUFFERED=1 PYTHONUTF8=1 && {venv}/bin/python {arq}"
        corpo = conteudo
    else:
        arq = f"{JOBS_DIR}/{job_id}.sh"
        exec_cmd = f"{cd}bash {arq}"
        corpo = f"#!/usr/bin/env bash\nset -o pipefail\nsource {venv}/bin/activate\nexport PYTHONUNBUFFERED=1 PYTHONUTF8=1\n{conteudo}\n"
    client = _conectar()
    try:
        _gravar_arquivo_remoto(client, arq, corpo)
    finally:
        client.close()
    return job_id, exec_cmd


def _lancar_background(job_id: str, exec_cmd: str) -> str:
    log = f"{JOBS_DIR}/{job_id}.log"
    rc = f"{JOBS_DIR}/{job_id}.rc"
    pid = f"{JOBS_DIR}/{job_id}.pid"
    inner = f"{exec_cmd} > {log} 2>&1; echo $? > {rc}"
    cmd = f"nohup setsid bash -c {shlex.quote(inner)} > /dev/null 2>&1 & echo $! > {pid}; cat {pid}"
    return _executar_ssh_paramiko(cmd, timeout=30)


def _executar_job(conteudo: str, ambiente: str, tipo: str, nome_job: str, diretorio_trabalho: str,
                  background: bool, timeout_s: int) -> str:
    try:
        job_id, exec_cmd = _preparar_job(conteudo, ambiente, tipo, nome_job, diretorio_trabalho)
    except Exception as e:
        return f"Erro ao gravar o script na Ubuntu via SFTP: {type(e).__name__}: {e}"
    if background:
        pid = _lancar_background(job_id, exec_cmd)
        return (f"[JOB EM BACKGROUND] job_id={job_id} pid={pid.strip()}\n"
                f"log: {JOBS_DIR}/{job_id}.log\n"
                f"Acompanhe com consultar_job_ubuntu('{job_id}'). O script fica em {JOBS_DIR}/{job_id}.{ 'py' if tipo=='python' else 'sh'}")
    t = max(5, min(int(timeout_s or SSH_TIMEOUT_S), SSH_TIMEOUT_MAX))
    cmd = f"timeout -k 5 {t}s bash -c {shlex.quote(exec_cmd)}"
    saida = _executar_ssh_paramiko(cmd, timeout=t)
    return f"[job_id={job_id}]\n{saida}"


# ----------------------------------------------------------------------
# 4. EXECUCAO COMPUTACIONAL E TESTES NO UBUNTU
# ----------------------------------------------------------------------
@mcp.tool()
async def executar_python_ubuntu(codigo_python: str, ambiente: str = "transporte", background: bool = False,
                                 nome_job: str = "", diretorio_trabalho: str = "", timeout_s: int = SSH_TIMEOUT_S) -> str:
    """Executa codigo Python na Workstation Ubuntu (o codigo e gravado em ~/.claude_jobs/<job>.py e executado pelo venv).
    Ambientes: 'transporte' (~/env_transporte: GeoPandas, OSMnx, Shapely, PyProj, NetworkX, Biogeme, SciPy, Pandas,
    OR-Tools, pyreadstat) e 'trtllm' (~/env_trtllm: TensorRT-LLM, CUDA).
    - background=False: execucao em primeiro plano, limite de timeout_s (max 200 s). Retorna a saida (final truncado).
    - background=True: lanca com nohup e retorna job_id imediatamente; acompanhe com consultar_job_ubuntu.
      Use SEMPRE background para leitura de bases grandes, geoprocessamento extenso, downloads e modelos.
    - diretorio_trabalho: 'cd' antes de executar (ex.: raiz do projeto), para caminhos relativos.
    Regras: nunca imprimir credenciais; carregar chaves apenas via .env; nao exportar registros individuais de microdados.
    """
    loop = asyncio.get_running_loop()
    return await loop.run_in_executor(_POOL, _executar_job, codigo_python, ambiente, "python", nome_job,
                                      diretorio_trabalho, background, timeout_s)


@mcp.tool()
async def executar_comando_ubuntu(comando_bash: str, ambiente: str = "transporte", background: bool = False,
                                  nome_job: str = "", diretorio_trabalho: str = "", timeout_s: int = SSH_TIMEOUT_S) -> str:
    """Executa comandos bash na Ubuntu dentro do venv indicado (o script e gravado em ~/.claude_jobs/<job>.sh).
    Mesmas opcoes de executar_python_ubuntu: background para trabalhos longos, diretorio_trabalho para 'cd' previo,
    timeout_s (max 200 s) em primeiro plano. Evite 'find' amplo em /media/mateus (disco lento): use o inventario.
    """
    loop = asyncio.get_running_loop()
    return await loop.run_in_executor(_POOL, _executar_job, comando_bash, ambiente, "bash", nome_job,
                                      diretorio_trabalho, background, timeout_s)


@mcp.tool()
async def consultar_job_ubuntu(job_id: str, linhas: int = 80) -> str:
    """Consulta um job lancado em background: situacao (rodando/concluido com codigo de saida) e as ultimas linhas do log."""
    job_id = re.sub(r"[^A-Za-z0-9_-]", "", job_id)
    cmd = (f"J={JOBS_DIR}/{job_id}; "
           f"if [ -f $J.rc ]; then echo \"[CONCLUIDO] codigo de saida: $(cat $J.rc)\"; "
           f"elif [ -f $J.pid ] && kill -0 $(cat $J.pid) 2>/dev/null; then echo \"[RODANDO] pid $(cat $J.pid) desde $(stat -c %y $J.pid | cut -c1-19)\"; "
           f"else echo \"[DESCONHECIDO] sem .rc e sem processo ativo (verifique o log)\"; fi; "
           f"echo \"--- log ($J.log, tamanho $(stat -c %s $J.log 2>/dev/null || echo 0) bytes) ---\"; "
           f"tail -n {int(linhas)} $J.log 2>/dev/null || echo '(log ainda nao criado)'")
    return await _executar_async(cmd, timeout=30)


@mcp.tool()
async def listar_jobs_ubuntu(ultimos: int = 15) -> str:
    """Lista os jobs mais recentes em ~/.claude_jobs com situacao e codigo de saida."""
    cmd = (f"cd {JOBS_DIR} 2>/dev/null || {{ echo 'nenhum job'; exit 0; }}; "
           f"for f in $(ls -t *.log 2>/dev/null | head -n {int(ultimos)}); do j=${{f%.log}}; "
           f"if [ -f $j.rc ]; then s=\"concluido rc=$(cat $j.rc)\"; elif [ -f $j.pid ] && kill -0 $(cat $j.pid) 2>/dev/null; then s=rodando; else s=desconhecido; fi; "
           f"echo \"$j | $s | $(stat -c %s $f) bytes\"; done")
    return await _executar_async(cmd, timeout=30)


@mcp.tool()
async def cancelar_job_ubuntu(job_id: str) -> str:
    """Interrompe um job em background (SIGTERM ao grupo de processos; SIGKILL apos 5 s se persistir)."""
    job_id = re.sub(r"[^A-Za-z0-9_-]", "", job_id)
    cmd = (f"P=$(cat {JOBS_DIR}/{job_id}.pid 2>/dev/null); if [ -z \"$P\" ]; then echo 'pid nao encontrado'; exit 0; fi; "
           f"kill -TERM -- -$P 2>/dev/null || kill -TERM $P 2>/dev/null; sleep 5; "
           f"kill -0 $P 2>/dev/null && {{ kill -KILL -- -$P 2>/dev/null || kill -KILL $P; echo 'encerrado com SIGKILL'; }} || echo 'encerrado'")
    return await _executar_async(cmd, timeout=30)

# ----------------------------------------------------------------------
# 5. TELEMETRIA E GERENCIAMENTO DE RECURSOS
# ----------------------------------------------------------------------
@mcp.tool()
def verificar_gpu_ubuntu() -> str:
    """Consulta em tempo real o estado da GPU NVIDIA RTX 5060 Ti (VRAM alocada, temperatura e processos)."""
    cmd = "nvidia-smi --query-gpu=name,utilization.gpu,memory.used,memory.total,temperature.gpu,power.draw --format=csv,noheader"
    gpu_info = _executar_ssh_paramiko(cmd)
    procs = _executar_ssh_paramiko("nvidia-smi --query-compute-apps=pid,process_name,used_memory --format=csv")
    return f"=== TELEMETRIA DA GPU (RTX 5060 Ti) ===\n{gpu_info}\n\n=== PROCESSOS ALOCADOS ===\n{procs}"

@mcp.tool()
def listar_modelos_ubuntu() -> str:
    """Lista todos os modelos de IA disponíveis no daemon local do Ollama no Ubuntu."""
    try:
        r = requests.get(f"{OLLAMA_HOST}/api/tags", timeout=5)
        if r.status_code == 200:
            modelos = [m["name"] for m in r.json().get("models", [])]
            return "Modelos ativos no Ollama (Ubuntu):\n- " + "\n- ".join(modelos)
        return f"Ollama respondeu com status {r.status_code}."
    except Exception as e:
        return f"Não foi possível contactar o serviço Ollama: {str(e)}"

if __name__ == "__main__":
    mcp.run()