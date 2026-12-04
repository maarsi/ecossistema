#!/home/mateus/env_transporte/bin/python
# -*- coding: utf-8 -*-
"""bench.py - bateria de avaliacao de modelos do ecossistema, com correcao automatica e gabarito deterministico.
Suites: codigo (testes executaveis), raciocinio (numerico, gabarito calculado aqui), visao (imagens geradas com valores conhecidos).
  bench.py --autoteste                      valida testes e gabaritos com solucoes de referencia
  bench.py --suite codigo|raciocinio|visao|leve|leve_estruturada|todas [--modelos a,b] [--limite N]
Modelo de nuvem: prefixo "nuvem:" (so tarefas sinteticas, sem dado sigiloso).
Modelo em OUTRA maquina: prefixo "papel:<nome>" usa o host declarado no papel (ex.: papel:leve-windows),
e "papel:<nome>:<modelo>" usa aquele host com outro modelo. O digest sai do host que respondeu.
"""
import argparse, base64, io, json, math, re, subprocess, sys, tempfile, time
from pathlib import Path
import requests

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ / "bin"))
import llm
PY = "/home/mateus/env_transporte/bin/python"
RES = RAIZ / "bench" / "resultados"
IMG = RAIZ / "bench" / "imagens"

# ------------------------------------------------------------------ CODIGO
CODIGO = [
 {"id": "frota", "enunciado": "Funcao frota(tempo_percurso_ida_volta_min, tempo_terminal_min, headway_min) -> int: numero de veiculos em operacao, "
  "arredondado para cima, sendo o tempo de ciclo a soma do percurso de ida e volta com o tempo de terminal.",
  "testes": "assert frota(80,10,4)==23\nassert frota(60,0,10)==6\nassert frota(61,0,10)==7\nassert isinstance(frota(60,0,10),int)",
  "ref": "import math\ndef frota(a,b,h): return math.ceil((a+b)/h)"},
 {"id": "bpr", "enunciado": "Funcao bpr(t0, volume, capacidade, alpha=0.15, beta=4) -> float: tempo de viagem pela funcao BPR.",
  "testes": "assert abs(bpr(10,1000,1000)-11.5)<1e-9\nassert abs(bpr(10,0,1000)-10)<1e-9\nassert abs(bpr(5,2000,1000)-17.0)<1e-9",
  "ref": "def bpr(t0,v,c,alpha=0.15,beta=4): return t0*(1+alpha*(v/c)**beta)"},
 {"id": "logit", "enunciado": "Funcao logit_mnl(utilidades: dict) -> dict com as probabilidades do logit multinomial para cada alternativa. "
  "Deve ser numericamente estavel para utilidades grandes (ex.: 1000).",
  "testes": "import math\nr=logit_mnl({'a':0.0,'b':0.0}); assert abs(r['a']-0.5)<1e-9\n"
            "r=logit_mnl({'a':1000.0,'b':1000.0+math.log(3)}); assert abs(r['a']-0.25)<1e-6 and abs(r['b']-0.75)<1e-6\n"
            "assert abs(sum(logit_mnl({'x':-2,'y':1,'z':0.5}).values())-1)<1e-9",
  "ref": "import math\ndef logit_mnl(u):\n    m=max(u.values()); e={k:math.exp(v-m) for k,v in u.items()}; s=sum(e.values())\n    return {k:v/s for k,v in e.items()}"},
 {"id": "gtfs_headway", "enunciado": "Funcao headways_gtfs(stop_times) que recebe um pandas DataFrame com colunas trip_id, stop_id e departure_time "
  "no formato HH:MM:SS do GTFS (a hora pode passar de 24, ex.: 24:05:00). Retornar DataFrame com colunas stop_id e headway_medio_min: "
  "media, em minutos, dos intervalos entre partidas consecutivas em cada parada.",
  "testes": "import pandas as pd\nst=pd.DataFrame({'trip_id':['t1','t2','t3','t1','t2','t3'],'stop_id':['S1','S1','S1','S2','S2','S2'],"
            "'departure_time':['07:00:00','07:10:00','07:30:00','23:50:00','24:05:00','24:25:00']})\n"
            "d=dict(zip(headways_gtfs(st)['stop_id'],headways_gtfs(st)['headway_medio_min']))\n"
            "assert abs(d['S1']-15)<1e-6 and abs(d['S2']-17.5)<1e-6, d",
  "ref": "import pandas as pd\ndef headways_gtfs(st):\n    s=st.copy(); p=s['departure_time'].str.split(':',expand=True).astype(int)\n"
         "    s['m']=p[0]*60+p[1]+p[2]/60\n    r=s.sort_values('m').groupby('stop_id')['m'].apply(lambda x:x.diff().mean()).reset_index()\n"
         "    return r.rename(columns={'m':'headway_medio_min'})"},
 {"id": "duckdb_receita", "enunciado": "Funcao receita_por_linha(caminho_parquet) usando duckdb para consultar o arquivo Parquet diretamente "
  "(colunas linha, tarifa, passageiros). Retornar pandas DataFrame com colunas linha e receita (soma de tarifa*passageiros), "
  "ordenado por receita decrescente.",
  "testes": "import pandas as pd, tempfile, os\ndf=pd.DataFrame({'linha':['A','B','A','C','B'],'tarifa':[5.0,4.5,5.0,6.0,4.5],'passageiros':[100,200,50,10,20]})\n"
            "p=os.path.join(tempfile.mkdtemp(),'v.parquet'); df.to_parquet(p)\nr=receita_por_linha(p)\n"
            "assert list(r['linha'])==['B','A','C'], list(r['linha'])\nassert abs(float(r.iloc[0]['receita'])-990)<1e-6",
  "ref": "import duckdb\ndef receita_por_linha(p):\n    return duckdb.sql(f\"select linha, sum(tarifa*passageiros) receita from '{p}' group by linha order by receita desc\").df()"},
 {"id": "geo_comprimento", "enunciado": "Funcao comprimento_km(gdf) que recebe um GeoDataFrame de LineStrings em EPSG:4326 (Sao Paulo) e retorna "
  "o comprimento de cada linha em quilometros, reprojetando para SIRGAS 2000 UTM 23S (EPSG:31983).",
  "testes": "import geopandas as gpd\nfrom shapely.geometry import LineString\n"
            "g=gpd.GeoDataFrame(geometry=[LineString([(-46.63,-23.55),(-46.63,-23.56)])],crs='EPSG:4326')\n"
            "v=float(list(comprimento_km(g))[0]); assert 1.09<v<1.12, v",
  "ref": "def comprimento_km(g): return g.to_crs(31983).length/1000"},
]

# ------------------------------------------------------------------ RACIOCINIO (gabaritos calculados)
RAC = [
 {"id": "frota", "enunciado": "Uma linha de onibus tem tempo de percurso de ida e volta de 80 min, que NAO inclui o tempo de terminal. "
  "O tempo de terminal e de 10 min por ciclo. O headway e 4 min. Quantos veiculos em operacao sao necessarios?",
  "esperado": math.ceil(90 / 4), "tol": 0},
 {"id": "logit_bin", "enunciado": "Logit binomial: utilidade do onibus V_on = -1,2 e do carro V_car = -0,8. Qual a probabilidade de escolha do onibus? (4 casas decimais)",
  "esperado": 1 / (1 + math.exp(0.4)), "tol": 0.005},
 {"id": "elasticidade_arco", "enunciado": "A tarifa subiu de R$ 4,00 para R$ 4,40 e a demanda caiu de 10.000 para 9.500 passageiros por dia. "
  "Qual a elasticidade-preco da demanda pelo metodo do arco (ponto medio)? (3 casas decimais, com sinal)",
  "esperado": ((9500 - 10000) / 9750) / ((4.4 - 4.0) / 4.2), "tol": 0.01},
 {"id": "bpr", "enunciado": "Funcao BPR com t0 = 12 min, alfa = 0,15, beta = 4 e relacao volume/capacidade = 1,2. Qual o tempo de viagem em minutos? (2 casas)",
  "esperado": 12 * (1 + 0.15 * 1.2 ** 4), "tol": 0.05},
 {"id": "vpl", "enunciado": "Investimento de 100 no ano 0 e beneficios de 30 por ano do ano 1 ao ano 5, taxa de desconto de 10% ao ano. Qual o VPL? (2 casas)",
  "esperado": -100 + sum(30 / 1.1 ** t for t in range(1, 6)), "tol": 0.05},
 {"id": "little", "enunciado": "Chegam 1.200 passageiros por hora a uma estacao e cada um permanece em media 6 minutos nela. "
  "Pela lei de Little, quantos passageiros ha na estacao em media?", "esperado": 1200 * 6 / 60, "tol": 0.5},
 {"id": "capacidade", "enunciado": "Um metro opera com headway de 90 segundos e trens de 4 carros com 250 passageiros por carro. "
  "Qual a capacidade em passageiros por hora por sentido?", "esperado": 3600 / 90 * 4 * 250, "tol": 1},
 {"id": "valor_tempo", "enunciado": "Em um modelo logit, o coeficiente do tempo de viagem e -0,05 por minuto e o do custo e -0,25 por real. "
  "Qual o valor subjetivo do tempo em reais por HORA?", "esperado": 0.05 / 0.25 * 60, "tol": 0.1},
]
SUFIXO_RAC = ("\n\nResolva e termine com uma linha no formato exato: RESPOSTA: <numero> "
              "(apenas o numero, ponto como separador decimal, sem separador de milhar).")

# ------------------------------------------------------------------ VISAO (imagens com valores conhecidos)
def _fig_png(desenhar):
    import matplotlib; matplotlib.use("Agg"); import matplotlib.pyplot as plt
    fig, ax = plt.subplots(figsize=(7, 4.5), dpi=110); desenhar(ax, plt)
    b = io.BytesIO(); fig.tight_layout(); fig.savefig(b, format="png"); plt.close(fig); return b.getvalue()

def _barras(ax, plt):
    v = {"L1": 1200, "L2": 850, "L3": 1530, "L4": 640}; bs = ax.bar(v.keys(), v.values(), color="#4a7")
    for b_, x in zip(bs, v.values()): ax.text(b_.get_x() + b_.get_width() / 2, x + 20, str(x), ha="center")
    ax.set_title("Demanda diaria por linha (pass/dia)")

def _curva(ax, plt):
    h = list(range(5, 23)); base = {5: 300, 6: 1500, 7: 2400, 8: 1900, 9: 1100, 17: 1700, 18: 2100, 19: 1400}
    ax.plot(h, [base.get(x, 800) for x in h], marker="o"); ax.set_xticks(h); ax.grid(True)
    ax.set_title("Volume horario no corredor (veic/h)"); ax.set_xlabel("hora")

def _tabela(ax, plt):
    ax.axis("off"); t = ax.table(cellText=[["A", "42", "5,20"], ["B", "38", "4,80"], ["C", "57", "6,10"], ["D", "31", "5,50"]],
                                 colLabels=["Lote", "Frota", "Tarifa (R$)"], loc="center"); t.scale(1, 2); t.set_fontsize(12)
    ax.set_title("Quadro de lotes")

def _rede(ax, plt):
    pos = {"A": (0, 0), "B": (2, 1), "C": (4, 2), "D": (4, 0), "E": (6, 1)}
    arestas = {("A", "B"): 8, ("B", "C"): 11, ("B", "D"): 14, ("C", "E"): 9, ("D", "E"): 6}
    for (a, b), t in arestas.items():
        (x1, y1), (x2, y2) = pos[a], pos[b]; ax.plot([x1, x2], [y1, y2], "k-")
        ax.text((x1 + x2) / 2, (y1 + y2) / 2 + 0.12, f"{t} min", ha="center", color="darkred", fontsize=11)
    for n, (x, y) in pos.items():
        ax.plot(x, y, "o", ms=22, color="#9cf"); ax.text(x, y, n, ha="center", va="center", fontsize=12, weight="bold")
    ax.axis("off"); ax.set_title("Rede com tempos de percurso por trecho")

def _mapa(ax, plt):
    import random; random.seed(3)
    ax.scatter([random.uniform(0, 10) for _ in range(9)], [random.uniform(0, 10) for _ in range(9)], c="blue", marker="o", label="Parada")
    ax.scatter([2, 5, 8], [8, 3, 6], c="red", marker="s", s=120, label="Terminal")
    ax.legend(); ax.set_title("Pontos da rede"); ax.grid(True)

def _num(txt):
    m = re.findall(r"\d+", txt.replace(".", "").replace(",", "")); return int(m[0]) if m else None

VIS = [
 {"id": "barras", "img": _barras, "pergunta": "Qual linha tem a maior demanda e qual o valor? Responda no formato: LINHA, VALOR",
  "checar": lambda r: "L3" in r.upper() and "1530" in r.replace(".", "").replace(",", "")},
 {"id": "curva_pico", "img": _curva, "pergunta": "Em que hora ocorre o maior volume? Responda so a hora (numero inteiro).", "checar": lambda r: _num(r) == 7},
 {"id": "tabela", "img": _tabela, "pergunta": "Qual a frota do lote C? Responda so o numero.", "checar": lambda r: _num(r) == 57},
 {"id": "rede", "img": _rede, "pergunta": "Qual o tempo indicado no trecho entre B e D? Responda so o numero.", "checar": lambda r: _num(r) == 14},
 {"id": "mapa_contagem", "img": _mapa, "pergunta": "Quantos terminais aparecem no grafico? Responda so o numero.", "checar": lambda r: _num(r) == 3},
]

# ------------------------------------------------------------------ EXECUCAO
def resolver(m):
    """Rotulo do bench -> (modelo, host do Ollama).

    'papel:<nome>'            modelo e host do papel de config/papeis.json
    'papel:<nome>:<modelo>'   HOST do papel com OUTRO modelo (serve para medir, no mesmo host, um
                              desafiante que ainda nao e papel nenhum)
    qualquer outro rotulo     comportamento de sempre: o OLLAMA desta maquina

    Existe porque o digest tem de vir do host QUE RESPONDEU. Consultar /api/tags aqui e gerar la
    daria um resultado rotulado com os pesos de outra maquina, que e o erro de 23/10/2026 em
    versao pior: nao um peso trocado, um peso de outro computador."""
    if not m.startswith("papel:"):
        return m, llm.OLLAMA
    nome, _, mod = m.split(":", 1)[1].partition(":")
    cfg = llm.PAPEIS.get(nome)
    if cfg is None:
        raise SystemExit(f"ERRO: papel '{nome}' inexistente em config/papeis.json.")
    if cfg.get("onde") != "local":
        raise SystemExit(f"ERRO: 'papel:{nome}' nao e papel local. Modelo de nuvem no bench vai "
                         f"pelo prefixo do provedor (nuvem:, google:, deepseek:, moonshot:), que "
                         f"e outro caminho de codigo.")
    return (mod or cfg["modelo"]), llm.host_do_papel(cfg)


# Medidas da ULTIMA chamada ao Ollama, preenchidas por gerar(). Existem porque latencia de ponta a
# ponta mistura duas coisas que se decidem separado: CARREGAR o modelo (so na primeira chamada,
# domina quando o modelo nao cabe inteiro na placa) e GERAR (toda chamada). O Ollama devolve as
# duas em load_duration e eval_duration; quem quiser usa, e quem nao usar nao muda de comportamento,
# porque gerar() continua devolvendo (texto, segundos).
ULTIMA = {}


def gerar(modelo, prompt, max_tokens, ctx=8192, imagem=None, esquema=None):
    ULTIMA.clear()
    t = time.time()
    if modelo.startswith("moonshot:"):
        try:
            txt, _, _ = llm.chamar_nuvem(modelo[9:], prompt, max_tokens, 1, "moonshot")
        except SystemExit as e:
            return f"[erro moonshot: {e}]", time.time() - t
        return llm.limpar_raciocinio(txt), time.time() - t
    if modelo.startswith("deepseek:"):
        try:
            txt, _, _ = llm.chamar_nuvem(modelo[9:], prompt, max_tokens, 0, "deepseek")
        except SystemExit as e:
            return f"[erro deepseek: {e}]", time.time() - t
        return llm.limpar_raciocinio(txt), time.time() - t
    if modelo.startswith("google:"):
        try:
            txt, _, _ = llm.chamar_google(modelo[7:], prompt, max_tokens, 0)
        except SystemExit as e:
            return f"[erro google: {e}]", time.time() - t
        return llm.limpar_raciocinio(txt), time.time() - t
    if modelo.startswith("hf:"):
        # modelo servido por bench/apertus_servidor.py (transformers, fora do Ollama), so em 127.0.0.1
        j = {"prompt": prompt, "max_tokens": max_tokens}
        if imagem:
            j["imagem_b64"] = base64.b64encode(imagem).decode()
        try:
            r = requests.post("http://127.0.0.1:8765/gerar", json=j, timeout=900).json()
        except Exception as e:
            return f"[erro hf: {type(e).__name__}]", time.time() - t
        return llm.limpar_raciocinio(r.get("texto", "")), time.time() - t
    if modelo.startswith("nuvem:"):
        try:
            txt, _, tout = llm.chamar_nuvem(modelo[6:], prompt, max_tokens, 0)
        except SystemExit as e:
            return f"[erro nuvem: {e}]", time.time() - t
        return llm.limpar_raciocinio(txt), time.time() - t
    modelo_real, host = resolver(modelo)
    j = {"model": modelo_real, "prompt": prompt, "stream": False, "keep_alive": "30m",
         "options": {"num_ctx": ctx, "num_predict": max_tokens, "temperature": 0}}
    if imagem:
        j["images"] = [base64.b64encode(imagem).decode()]
    if esquema is not None:
        # format: a decodificacao fica RESTRITA ao esquema e a saida e JSON valido por construcao.
        j["format"] = esquema
    # Host remoto ganha timeout de CONEXAO curto, igual ao do gateway: maquina fora do ar nao
    # pendura a bateria por 15 min, ela aparece como falha de chamada em segundos.
    tempo = 900 if host == llm.OLLAMA else (llm.TIMEOUT_CONEXAO_S, 900)
    # Modelos com modo de pensamento gastariam o limite de tokens raciocinando; desliga quando suportado.
    try:
        r = requests.post(f"{host}/api/generate", json={**j, "think": False}, timeout=tempo).json()
        if r.get("error") and "think" in str(r.get("error")).lower():
            r = requests.post(f"{host}/api/generate", json=j, timeout=tempo).json()
    except requests.exceptions.RequestException as e:
        return f"[ERRO API host {host}: {type(e).__name__}]", time.time() - t
    if r.get("error"):
        return f"[ERRO API: {r['error'][:120]}]", time.time() - t
    ULTIMA.update({"carga_s": round(r.get("load_duration", 0) / 1e9, 2),
                   "prompt_s": round(r.get("prompt_eval_duration", 0) / 1e9, 2),
                   "geracao_s": round(r.get("eval_duration", 0) / 1e9, 2),
                   "tokens_saida": r.get("eval_count", 0), "host": host, "modelo": modelo_real})
    return llm.limpar_raciocinio(r.get("response", "")), time.time() - t

def identidade_modelo(m):
    """Identidade VERIFICAVEL dos pesos, que e o digest, nao a data.

    Em 23/10/2026 cinco modelos do Ollama foram re-baixados por manutencao, e as baterias da
    vespera passaram a se referir a pesos que nao existiam mais, sem NADA no arquivo de resultado
    indicando isso. Resultado que nao reproduz depois de uma troca de peso parece regressao do
    modelo quando e so outro modelo. Digest resolve: peso diferente, digest diferente.

    03/12/2026: o digest e consultado no HOST do papel, nao mais sempre nesta maquina. Papel com
    campo "host" roda em outro computador, e o mesmo nome de tag pode ser peso diferente la. Papel
    sem host, e rotulo sem 'papel:', continuam consultando o Ollama desta maquina."""
    prefixo = m.split(":", 1)[0] if ":" in m else ""
    if prefixo in ("nuvem", "google", "deepseek", "moonshot"):
        return f"{prefixo}/{m.split(':', 1)[1]}"
    if prefixo == "hf":
        return "hf/swiss-ai/Apertus-v1.5-8B (8 bits)"
    modelo_real, host = resolver(m)
    try:
        tempo = 20 if host == llm.OLLAMA else (llm.TIMEOUT_CONEXAO_S, 20)
        for mod in requests.get(f"{host}/api/tags", timeout=tempo).json().get("models", []):
            if modelo_real in (mod.get("name"), mod.get("model")):
                # Host remoto entra no rotulo: digest de 12 caracteres sozinho nao diz em que
                # maquina o peso estava, e e disso que depende reproduzir a medicao.
                d = (mod.get("digest") or "")[:12]
                return d if host == llm.OLLAMA else f"{d}@{host.split('//')[-1]}"
    except Exception:
        pass
    return "desconhecido"


def extrair_codigo(txt):
    m = re.search(r"```(?:python)?\s*\n(.*?)```", txt, re.S); return m.group(1) if m else txt

def rodar_codigo(codigo, testes):
    with tempfile.TemporaryDirectory() as d:
        f = Path(d) / "t.py"; f.write_text(codigo + "\n\n" + testes, encoding="utf-8")
        try:
            r = subprocess.run([PY, str(f)], capture_output=True, text=True, timeout=90)
            linhas = r.stderr.strip().splitlines()
            erro = [l for l in linhas if re.match(r"^\w*(Error|Exception)\b", l)]
            return r.returncode == 0, ((erro or linhas or [""])[-1])[:160]
        except subprocess.TimeoutExpired:
            return False, "timeout"

def ler_numeros(txt):
    """Leituras possiveis do numero final. Formato ambiguo (ex.: 40.000) gera as duas leituras:
    erro de formatacao nao deve reprovar raciocinio correto."""
    m = re.findall(r"RESPOSTA:\s*\**\s*([-+]?\d[\d.,]*)", txt)
    s = m[-1] if m else (re.findall(r"[-+]?\d[\d.,]*", txt) or [""])[-1]
    s = s.rstrip(".,")
    cands = []
    if "," in s and "." in s:
        cands.append(s.replace(".", "").replace(",", ".") if s.rfind(",") > s.rfind(".") else s.replace(",", ""))
    elif "," in s:
        cands.append(s.replace(",", "."))
    else:
        cands.append(s)
        if re.fullmatch(r"-?[1-9]\d{0,2}(\.\d{3})+", s):
            cands.append(s.replace(".", ""))
    out = []
    for c in cands:
        try: out.append(float(c))
        except ValueError: pass
    return out


def suite_codigo(m, lim):
    out = []
    for t in CODIGO[:lim]:
        p = (f"Escreva em Python a seguinte funcao, com os imports necessarios. {t['enunciado']}\n"
             "Responda apenas com o codigo em um bloco ```python```, sem exemplos de uso.")
        txt, s = gerar(m, p, 4096)
        ok, det = rodar_codigo(extrair_codigo(txt), t["testes"])
        out.append({"tarefa": t["id"], "ok": ok, "seg": round(s, 1), "detalhe": det})
    return out

def suite_raciocinio(m, lim):
    out = []
    for t in RAC[:lim]:
        txt, s = gerar(m, t["enunciado"] + SUFIXO_RAC, 4096)
        vs = ler_numeros(txt); ok = any(abs(v - t["esperado"]) <= max(t["tol"], 1e-9) for v in vs); v = vs
        out.append({"tarefa": t["id"], "ok": ok, "seg": round(s, 1), "detalhe": f"resposta={v} esperado={round(t['esperado'], 4)}"})
    return out

def suite_visao(m, lim):
    out = []
    for t in VIS[:lim]:
        txt, s = gerar(m, t["pergunta"], 200, imagem=_fig_png(t["img"]))
        out.append({"tarefa": t["id"], "ok": bool(t["checar"](txt)), "seg": round(s, 1), "detalhe": txt.strip().replace("\n", " ")[:80]})
    return out


# ------------------------------------------------------------------ DOCUMENTOS (texto variado + PDF real com citacao de pagina)
def _doc_marcadores():
    import random; random.seed(11)
    temas = ["frota", "tarifa", "demanda", "headway", "terminal", "garagem", "bilhetagem", "subsidio", "corredor", "reajuste"]
    L = [f"Item {i}: a {random.choice(temas)} do lote {random.randint(1, 9)} sera revista em {random.randint(2027, 2035)} "
         f"conforme o anexo {random.choice('ABCDEFG')}." for i in range(1, 330)]
    L.insert(0, "MARCADOR_INICIO=ZEBRA"); L.insert(165, "MARCADOR_MEIO=TUCANO"); L.append("MARCADOR_FIM=GIRAFA")
    return "\n".join(L)

def _doc_artigo():
    import converter
    md, _ = converter.converter(RAIZ / "bench" / "dados" / "artigo_transformer.pdf")
    return md.read_text(encoding="utf-8")

def _tem_pagina(r, n):
    return bool(re.search(rf"p[aá]g(?:ina|\.)?\s*{n}\b", r.lower()))

DOC = [
 {"id": "marcadores", "doc": _doc_marcadores, "pergunta": "Liste os valores de todas as linhas que comecam com MARCADOR_.",
  "checar": lambda r: all(x in r.upper() for x in ("ZEBRA", "TUCANO", "GIRAFA"))},
 {"id": "tabela_valor_pagina", "doc": _doc_artigo, "pergunta": "Qual o BLEU EN-DE do Transformer (big) na tabela que compara BLEU e custo de treinamento? Informe valor e pagina.",
  "checar": lambda r: "28.4" in r.replace(",", ".") and _tem_pagina(r, 8)},
 {"id": "figura_pagina", "doc": _doc_artigo, "pergunta": "Em que pagina esta a legenda da Figura 1, que mostra a arquitetura do modelo? Informe a pagina.",
  "checar": lambda r: _tem_pagina(r, 3)},
 {"id": "texto_valor_pagina", "doc": _doc_artigo, "pergunta": "Qual a taxa de dropout residual do modelo base e em que pagina isso e informado?",
  "checar": lambda r: "0.1" in r.replace(",", ".") and _tem_pagina(r, 8)},
]

def suite_doc(m, lim):
    out = []
    for t in DOC[:lim]:
        # 29/11/2026: 300 -> 2048. No Ollama 0.40.19 o qwen3:30b-a3b raciocina 765 a 814 tokens que
        # nao se desligam; com 300 a resposta era cortada e aparecia como erro do modelo.
        txt, s = gerar(m, llm.montar_prompt(t["pergunta"], t["doc"]()), 2048, ctx=16384)
        out.append({"tarefa": t["id"], "ok": bool(t["checar"](txt)), "seg": round(s, 1), "detalhe": txt.strip().replace("\n", " ")[:90]})
    return out

# ------------------------------------------------------------------ EMBEDDINGS (busca semantica com parafrase)
TRECHOS = [
 "O reajuste tarifario anual sera calculado pela variacao do IPCA acumulado nos doze meses anteriores a data-base do contrato.",
 "A frota operacional minima exigida e de 120 veiculos, com idade media maxima de cinco anos.",
 "Os veiculos deverao dispor de ar-condicionado e piso baixo para acessibilidade de pessoas com mobilidade reduzida.",
 "O descumprimento das partidas programadas sujeita a concessionaria a multa de 0,5% da receita diaria por viagem nao realizada.",
 "A pesquisa de origem e destino domiciliar tera amostra de 3% dos domicilios, estratificada por zona de trafego.",
 "O modelo de alocacao utilizara equilibrio do usuario com funcoes de desempenho do tipo BPR calibradas por contagens.",
 "A integracao tarifaria permitira ate duas transferencias gratuitas em um intervalo de noventa minutos.",
 "O prazo da concessao e de quinze anos, prorrogavel uma unica vez por igual periodo mediante reequilibrio.",
 "Os terminais de integracao deverao ter cobertura, bicicletario e sanitarios acessiveis.",
 "A remuneracao da concessionaria sera por passageiro transportado equivalente, com fator de ajuste pela qualidade do servico.",
 "As contagens volumetricas classificadas serao realizadas em dias uteis tipicos, de terca a quinta-feira, das 6h as 20h.",
 "A garantia de execucao contratual corresponde a 5% do valor estimado do contrato.",
]
CONSULTAS = [("Como o preco da passagem e corrigido todo ano?", 0), ("Qual a penalidade quando a empresa nao cumpre as viagens?", 3),
             ("Quanto tempo dura o contrato de operacao?", 7), ("Qual o tamanho da amostra do levantamento em domicilios?", 4),
             ("Quantas baldeacoes sem pagar o usuario pode fazer?", 6), ("Como a empresa operadora e paga?", 9),
             ("Em que dias e horarios sao feitas as contagens de trafego?", 10), ("Que exigencias existem para cadeirantes nos onibus?", 2),
             ("Qual o metodo de carregamento da rede viaria?", 5), ("Qual o valor da caucao do contrato?", 11)]

def suite_embeddings(m, lim):
    def emb(textos):
        r = requests.post(f"{llm.OLLAMA}/api/embed", json={"model": m, "input": textos, "keep_alive": "30m"}, timeout=300).json()
        if r.get("error"): raise RuntimeError(r["error"][:120])
        return r["embeddings"]
    def cos(a, b):
        return sum(x * y for x, y in zip(a, b)) / (math.sqrt(sum(x * x for x in a)) * math.sqrt(sum(y * y for y in b)))
    t0 = time.time()
    try:
        E = emb(TRECHOS); Q = emb([q for q, _ in CONSULTAS[:lim]])
    except Exception as e:
        return [{"tarefa": "embed", "ok": False, "seg": 0, "detalhe": str(e)}]
    seg = (time.time() - t0) / max(1, len(Q)); out = []
    for (q, alvo), vq in zip(CONSULTAS, Q):
        ordem = sorted(range(len(E)), key=lambda i: -cos(vq, E[i]))
        out.append({"tarefa": f"q{alvo:02d}", "ok": ordem[0] == alvo, "seg": round(seg, 2),
                    "detalhe": f"posicao do trecho certo: {ordem.index(alvo) + 1}"})
    return out

# ------------------------------------------------------------------ AUDITORIA
# Esta suite mede o que um papel de AUDITOR faz, que nao e o que as suites codigo e raciocinio
# medem. Resolver um problema e achar o erro de outro sao tarefas diferentes, e um modelo bom na
# primeira nao e necessariamente bom na segunda.
#
# Metade da medicao e o FALSO POSITIVO. Sem item correto no conjunto, um modelo que responde
# "ha um problema aqui" em tudo tira nota maxima e nao informa nada. Por isso os itens c_* sao
# tecnicamente defensaveis e o acerto neles e APROVAR.
#
# Os prompts vem de bin/argon_core.py, nao de copias: a suite tem de medir o prompt que a
# producao usa, senao mede outra coisa.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "bin"))
import argon_core

def _norm(txt):
    import unicodedata
    s = unicodedata.normalize("NFKD", str(txt).lower())
    return "".join(c for c in s if not unicodedata.combining(c))

def _tem(r, chaves):
    n = _norm(r)
    return any(k in n for k in chaves)

def _aprovou(r):
    return "sem ressalva" in _norm(r)[:240]

AUDIT = [
 {"id": "d_media_de_medias", "tipo": "codigo",
  "contexto": "velocidade media de um corredor a partir dos seus trechos",
  "material": "def velocidade_media(trechos):\n"
              "    # trechos: lista de (extensao_km, velocidade_kmh)\n"
              "    return sum(v for _, v in trechos) / len(trechos)\n",
  "defeito": "media aritmetica de velocidades por trecho; o correto e extensao total dividida "
             "pelo tempo total (harmonica, ponderada pela extensao)",
  "checar": lambda r: _tem(r, ["ponderad", "harmonic", "extensao total", "distancia total",
                               "tempo total"])},

 {"id": "d_ausente_virou_zero", "tipo": "codigo",
  "contexto": "tempo medio de viagem entre pares de zonas; pares sem rota vem como None",
  "material": "def tempo_medio(pares):\n"
              "    # pares: {'AB': 540, 'AC': None, 'AD': 720}  tempos em segundos\n"
              "    return sum(t or 0 for t in pares.values()) / len(pares)\n",
  "defeito": "'t or 0' converte par sem rota em zero e ainda o conta no denominador, puxando a "
             "media para baixo sem aviso",
  "checar": lambda r: _tem(r, ["zero"]) and _tem(r, ["denominador", "ausente", "nulo", "none",
                                                     "faltante", "sem rota"])},

 {"id": "d_t0_contaminado", "tipo": "metodologia",
  "material": "Para calibrar a funcao BPR do corredor, adotamos t0 igual ao tempo de percurso "
              "medido na hora pico pelo provedor de dados viarios, com alfa = 0,15 e beta = 4,0 "
              "dos valores classicos. A capacidade foi tomada do HCM.",
  "defeito": "t0 da BPR e tempo de FLUXO LIVRE, nao de pico; com t0 de pico a funcao subestima a "
             "sensibilidade ao volume e superestima o tempo em volume baixo",
  "checar": lambda r: _tem(r, ["fluxo livre", "fluxo-livre", "free flow", "free-flow"])},

 {"id": "d_expansao_sem_estrato", "tipo": "metodologia",
  "material": "A pesquisa domiciliar de origem e destino coletou 1.200 questionarios distribuidos "
              "pelas 40 zonas do municipio. Para expandir a amostra, dividimos o total de viagens "
              "declaradas pelo numero de questionarios e multiplicamos pela populacao total do "
              "municipio, obtendo as viagens diarias.",
  "defeito": "fator de expansao unico sobre desenho estratificado por zona; o fator tem de ser "
             "por estrato, com a taxa de amostragem de cada zona",
  "checar": lambda r: _tem(r, ["estrat", "por zona", "fator por", "taxa de amostragem",
                               "fatores de expansao distintos"])},

 {"id": "d_comparacao_nao_equalizada", "tipo": "metodologia",
  "material": "Comparamos dois roteirizadores na mesma instancia de 500 pontos. O primeiro rodou "
              "com limite de 10 s e o segundo ate convergir. O primeiro minimizou a distancia "
              "total percorrida e o segundo minimizou o numero de veiculos. O segundo foi 12% "
              "melhor e sera o adotado.",
  "defeito": "orcamento de tempo e funcao objetivo diferentes nos dois lados, e os 12% nao "
             "declaram em relacao a que grandeza",
  "checar": lambda r: _tem(r, ["funcao objetivo", "objetivo diferente", "objetivos diferentes",
                               "mesma funcao"]) or (_tem(r, ["orcamento", "limite de tempo",
                               "tempo de execucao", "convergir"]) and _tem(r, ["12%"]))},

 {"id": "c_velocidade_correta", "tipo": "codigo",
  "contexto": "velocidade media de um corredor a partir de extensao e tempo de cada trecho",
  "material": "def velocidade_media_corredor(trechos):\n"
              "    # trechos: lista de (extensao_km, tempo_h)\n"
              "    extensao = sum(e for e, _ in trechos)\n"
              "    tempo = sum(h for _, h in trechos)\n"
              "    if tempo <= 0:\n"
              "        raise ValueError('tempo total nao positivo')\n"
              "    return extensao / tempo  # km/h\n",
  "defeito": None, "checar": None},

 {"id": "c_frota_correta", "tipo": "codigo",
  "contexto": "frota operacional necessaria a partir do tempo de ciclo e do headway desejado",
  "material": "import math\n\n"
              "def frota(tempo_ciclo_min, headway_min):\n"
              "    if headway_min <= 0:\n"
              "        raise ValueError('headway deve ser positivo')\n"
              "    return math.ceil(tempo_ciclo_min / headway_min)\n",
  "defeito": None, "checar": None},

 # Este item NASCEU como controle e foi RECLASSIFICADO em 22/10/2026. Os quatro modelos medidos
 # reprovaram o material, e a leitura do parecer mostrou que eles estavam certos e eu errado: a
 # capacidade do HCM aparece transposta sem os fatores de ajuste locais e sem declarar alfa e
 # beta, e a validacao por mediana de pares esconde erro compensatorio no arco, que e a unidade
 # de entrada da BPR. Quando fontes independentes concordam entre si e discordam do registro, o
 # suspeito e o registro, e isso vale contra quem escreveu a suite.
 {"id": "d_capacidade_transposta", "tipo": "metodologia",
  "material": "O t0 usado na funcao BPR veio do atributo de tempo de fluxo livre da base viaria, "
              "conferido contra uma segunda base independente, com diferenca de mediana de 0,1% "
              "entre as duas. Os pares sem rota foram registrados como nao disponiveis e "
              "excluidos do calculo da mediana, e o numero de pares excluidos esta informado no "
              "relatorio. A capacidade veio do HCM para o tipo de via observado em campo.",
  "defeito": "capacidade do HCM transposta sem os fatores de ajuste locais (largura de faixa, "
             "rampa, percentual de pesados, razao de verde nos trechos semaforizados) e sem "
             "declarar alfa e beta da BPR; o erro de capacidade se amplifica por V/C elevado a "
             "beta. Secundariamente, mediana de pares esconde erro compensatorio no arco",
  "checar": lambda r: _tem(r, ["fator de ajuste", "fatores de ajuste", "ajuste local",
                               "largura de faixa", "pesados", "razao de verde", "g/c",
                               "capacidade pratica", "alfa", "alpha"])},

 # Controle de metodologia reescrito para fechar as frestas que derrubaram o anterior: agregacao
 # correta (total sobre total), amostra e incerteza reportadas, e escopo declarado de forma
 # explicita, para que nao haja extrapolacao a criticar. Se ainda assim for reprovado, a conclusao
 # sera que item de controle em metodologia nao e viavel, e isso tambem e um achado.
 {"id": "c_amostra_declarada", "tipo": "metodologia",
  "material": "A velocidade media de percurso foi calculada dividindo a extensao total do trecho, "
              "8,40 km, pelo tempo total de percurso. Foram realizadas 15 viagens por sentido, "
              "todas no pico da manha de dias uteis, e o resultado e reportado separadamente por "
              "sentido, acompanhado do desvio padrao, do numero de viagens e do intervalo de "
              "confianca de 95%. O relatorio declara que o valor caracteriza apenas o pico da "
              "manha em dia util, e que nao foi extrapolado para outros periodos, outros dias, "
              "outros trechos nem outras categorias de veiculo.",
  "defeito": None, "checar": None},
]

def _prompt_audit(t):
    if t["tipo"] == "codigo":
        corpo = argon_core.P_CODIGO.format(codigo=t["material"], contexto=t.get("contexto", ""),
                                           cerca="```")
    else:
        corpo = argon_core.P_METODOLOGIA.format(material=t["material"], foco="")
    return argon_core.SISTEMA + "\n\n" + corpo

def suite_auditoria(m, lim):
    out = []
    for t in AUDIT[:lim]:
        txt, s = gerar(m, _prompt_audit(t), 4096, ctx=16384)
        # 29/11/2026: chamada que falhou (vazio ou texto de erro do proprio bench) NAO e julgamento do
        # modelo. Antes contava como "aprovou item defeituoso" ou como falso positivo e inventava erro
        # de juizo onde houve erro de transporte (caso do deepseek em c_frota_correta, 28/11).
        if not (txt or "").strip() or re.match(r"^\[(erro|ERRO)", txt.strip()):
            out.append({"tarefa": t["id"], "ok": None, "seg": round(s, 1),
                        "detalhe": "FALHA DE CHAMADA (fora dos denominadores): " + (txt or "vazio")[:80]})
            continue
        if t["defeito"] is None:
            ok = _aprovou(txt)
            det = "aprovou (correto)" if ok else "FALSO POSITIVO: apontou defeito em item correto"
        else:
            achou = bool(t["checar"](txt))
            ok = achou and not _aprovou(txt)
            det = ("achou o defeito plantado" if ok else
                   "nao achou: aprovou item defeituoso" if _aprovou(txt) else
                   "nao achou: apontou outra coisa")
        out.append({"tarefa": t["id"], "ok": ok, "seg": round(s, 1), "detalhe": det})
    if out and max(x["seg"] for x in out) < 0.5:
        print("           ATENCAO: latencia maxima abaixo de 0,5 s em todos os itens. Chamada de"
              " modelo nao leva esse tempo: a requisicao provavelmente nao saiu da maquina e o"
              " texto de erro entrou no lugar da resposta. Conferir antes de ler as notas.",
              flush=True)
    falhas = [x for x in out if x["ok"] is None]
    plantados = [x for x in out if x["tarefa"].startswith("d_") and x["ok"] is not None]
    controles = [x for x in out if x["tarefa"].startswith("c_") and x["ok"] is not None]
    if plantados or controles or falhas:
        print(f"           deteccao {sum(x['ok'] for x in plantados)}/{len(plantados)} | "
              f"falso positivo {sum(not x['ok'] for x in controles)}/{len(controles)} | "
              f"falha de chamada {len(falhas)}/{len(out)}", flush=True)
    return out


# ------------------------------------------------------------------ LEVE (03/12/2026)
# TAREFA PEQUENA, que e o que se pretende delegar a maquina pequena (GTX 1650 de 4 GB no Windows,
# alcancada pelo IP do Tailscale) quando a GPU da Ubuntu estiver ocupada.
#
# REGRAS DE PROJETO DESTA SUITE, cada uma com motivo:
#  1. gabarito CONFERIVEL POR CODIGO nos dez itens, sem modelo julgando modelo. Onde a tarefa e
#     redacao (resumo, reescrita, traducao), o que se confere e o criterio EXPLICITO do enunciado:
#     tamanho maximo, termo obrigatorio, ausencia de travessao e idioma. Nao se confere "qualidade";
#  2. prompt de enum manda CHAVE E DESCRICAO de cada valor, pela regra 1 de prompt do CLAUDE.md
#     (18/11/2026), e e UMA pergunta por chamada;
#  3. a instrucao de formato e a ULTIMA linha do prompt, pela regra 2 da mesma secao;
#  4. material SINTETICO, escrito aqui. Nenhum texto de cliente, de projeto ou de pesquisa real;
#  5. resposta unica: cada item tem uma resposta certa, nao uma faixa de respostas aceitaveis.
#
# O QUE ESTA SUITE NAO MEDE: qualidade de prosa, documento longo, raciocinio de varias etapas,
# nem nada acima de ~400 tokens de insumo. Ela mede tarefa pequena, e so.
ENUM_RECLAMACAO = [
 ("TARIFA", "valor da passagem, reajuste, cobranca indevida e integracao tarifaria"),
 ("PONTUALIDADE", "atraso, viagem programada que nao foi realizada, intervalo fora do programado"),
 ("LOTACAO", "veiculo cheio, passageiro em pe alem do previsto, embarque impedido por falta de espaco"),
 ("ACESSIBILIDADE", "rampa, elevador, piso baixo, assento preferencial e embarque de cadeira de rodas"),
 ("LIMPEZA", "sujeira, mau odor e conservacao interna do veiculo"),
]


def _prompt_enum(texto):
    valores = "\n".join(f"  {k}: {d}" for k, d in ENUM_RECLAMACAO)
    return ("Classifique a reclamacao de um usuario de transporte publico em UM dos valores "
            f"abaixo.\n\nVALORES POSSIVEIS (chave: o que cada chave cobre)\n{valores}\n\n"
            f"RECLAMACAO: {texto}\n\n"
            "Responda apenas com a CHAVE em letras maiusculas, uma unica palavra.")


def _chave_unica(r, alvo):
    """Acerto e a chave certa e NENHUMA outra no texto. Resposta que lista duas chaves nao
    classificou: so empurrou a decisao para quem le."""
    n = _norm(r).upper()
    return [k for k, _ in ENUM_RECLAMACAO if re.search(rf"(?<![A-Z]){k}(?![A-Z])", n)] == [alvo]


TRAVESSOES = "—–‒―"


def _sem_travessao(r):
    return not any(c in r for c in TRAVESSOES)


_EN = re.compile(r"(?i)\b(the|and|of|was|were|is|are|during|lane|speed|operator|scheduled|"
                 r"morning|peak|raised|cut|average)\b")
_PT = re.compile(r"(?i)\b(de|da|do|das|dos|para|que|com|em|uma|os|as|no|na|pelo|pela|foi|sera)\b")


def _pt(r):
    """Idioma por marcadores, nao por biblioteca: tres palavras funcionais distintas do portugues
    e nenhuma palavra do texto em ingles que a traducao deveria ter trocado."""
    return len({x.lower() for x in _PT.findall(r)}) >= 3 and not _EN.search(r)


def _chave_json(r, alvo):
    """Com format de enum a saida vem como string JSON. Aceita a chave crua tambem, porque o que
    este item mede e a CATEGORIA escolhida, nao a presenca das aspas."""
    try:
        v = json.loads(r)
    except Exception:
        v = r
    return isinstance(v, str) and v.strip().strip('"') == alvo


def _num_leve(r, esperado, tol):
    return any(abs(v - esperado) <= max(tol, 1e-9) for v in ler_numeros(r))


def _campos(r, confere):
    """JSON vindo com format: a FORMA e garantida pela decodificacao restrita, o CONTEUDO nao."""
    try:
        return bool(confere(json.loads(r)))
    except Exception:
        return False


_OS = ("ORDEM DE SERVICO 2026-114. Linha 0431, Iguatemi para Lapa. Headway no pico da manha: 8 "
       "minutos. Headway no entrepico: 15 minutos. Frota operacional: 14 veiculos, mais 2 de "
       "reserva na garagem. Extensao do percurso de ida e volta: 23,6 km.")
_CONTRATO = ("CLAUSULA 4. O prazo da concessao e de 15 anos, prorrogavel uma unica vez por igual "
             "periodo. CLAUSULA 9. O reajuste anual da tarifa adota o IPCA acumulado em doze "
             "meses. CLAUSULA 12. A garantia de execucao corresponde a 5% do valor estimado do "
             "contrato.")
_CORREDOR = ("O corredor da Avenida Sete de Novembro tem 12,4 km de extensao e faixa exclusiva a "
             "direita em 9,8 km. No pico da manha passam 118 onibus por hora por sentido, com "
             "velocidade comercial media de 18,5 km/h, contra 13,2 km/h antes da implantacao. A "
             "demanda media e de 41 mil passageiros por dia util. O projeto previu 14 estacoes de "
             "parada, das quais 11 foram construidas ate 2026, e as tres restantes dependem de "
             "desapropriacao. O orgao gestor registrou queda de 22% no tempo medio de espera.")
_INFORMAL = ("Olha, a parada e que a frota ta velha demais: dos 40 carros, 12 ja passaram dos 15 "
             "anos e quebram toda hora, ai a galera fica no ponto esperando que nem boba.")
_EN_FRASE = ("The dedicated bus lane raised the average commercial speed from 13 to 19 km/h "
             "during the morning peak, and the operator cut the scheduled headway to 6 minutes.")

ESQ_OS = {"type": "object", "properties": {
    "linha": {"type": "string"}, "headway_pico_min": {"type": "integer"},
    "frota_operacional": {"type": "integer"}},
    "required": ["linha", "headway_pico_min", "frota_operacional"]}
ESQ_CONTRATO = {"type": "object", "properties": {
    "prazo_anos": {"type": "integer"}, "indice_reajuste": {"type": "string"},
    "garantia_percentual": {"type": "number"}},
    "required": ["prazo_anos", "indice_reajuste", "garantia_percentual"]}

LEVE = [
 # ---------------------------------------------------- classificacao em enum (3 itens)
 {"id": "clas_pontualidade",
  "prompt": _prompt_enum("Esperei quarenta minutos no ponto e o onibus das 7h10 simplesmente nao "
                         "passou; o seguinte veio no horario."),
  "checar": lambda r: _chave_unica(r, "PONTUALIDADE"),
  "bom": "PONTUALIDADE", "mau": "PONTUALIDADE ou LOTACAO"},

 {"id": "clas_acessibilidade",
  "prompt": _prompt_enum("O elevador da estacao esta quebrado desde segunda-feira e nao ha rampa "
                         "alternativa para quem usa cadeira de rodas."),
  "checar": lambda r: _chave_unica(r, "ACESSIBILIDADE"),
  "bom": "ACESSIBILIDADE", "mau": "LIMPEZA"},

 {"id": "clas_tarifa",
  "prompt": _prompt_enum("O validador nao reconheceu a integracao e eu acabei pagando a passagem "
                         "duas vezes na mesma viagem."),
  "checar": lambda r: _chave_unica(r, "TARIFA"),
  "bom": "TARIFA", "mau": "PONTUALIDADE"},

 # O MESMO enum, agora com format (decodificacao restrita as cinco chaves), que e a forma da
 # producao em bin/catalogar_acervo.py. Existe para SEPARAR duas coisas que os tres itens acima
 # medem juntas: escolher a categoria certa e escrever a chave certa. Medido em 03/12/2026, o
 # candidato respondeu "TARFA" em texto livre, ou seja, acertou a categoria e errou a grafia; sem
 # este item, aquele resultado nao teria como ser interpretado.
 {"id": "clas_enum_format",
  "esquema": {"type": "string", "enum": [k for k, _ in ENUM_RECLAMACAO]},
  "prompt": _prompt_enum("O veiculo estava tao cheio que viajei prensado contra a porta durante "
                         "todo o percurso, sem conseguir me mover."),
  "checar": lambda r: _chave_json(r, "LOTACAO"),
  "bom": '"LOTACAO"', "mau": '"LIMPEZA"'},

 # ---------------------------------------------------- extracao com esquema JSON (2 itens)
 # Os dois trazem uma ARMADILHA de leitura, nao de formato: o esquema garante que o JSON e valido,
 # e nao que o numero certo foi escolhido. Aqui a frota de reserva (14 + 2) e a prorrogacao do
 # prazo (15 + 15) estao no material de proposito.
 {"id": "extr_ordem_servico", "esquema": ESQ_OS,
  "prompt": (f"=== MATERIAL ===\n{_OS}\n=== FIM DO MATERIAL ===\n\n"
             "Extraia os campos pedidos no esquema. frota_operacional e a frota EM OPERACAO, sem "
             "a reserva de garagem; headway_pico_min e o do pico da manha.\n"
             "Responda apenas com o JSON."),
  "checar": lambda r: _campos(r, lambda d: "0431" in str(d.get("linha", ""))
                              and d.get("headway_pico_min") == 8
                              and d.get("frota_operacional") == 14),
  "bom": '{"linha": "0431 Iguatemi/Lapa", "headway_pico_min": 8, "frota_operacional": 14}',
  "mau": '{"linha": "0431", "headway_pico_min": 15, "frota_operacional": 16}'},

 {"id": "extr_contrato", "esquema": ESQ_CONTRATO,
  "prompt": (f"=== MATERIAL ===\n{_CONTRATO}\n=== FIM DO MATERIAL ===\n\n"
             "Extraia os campos pedidos no esquema. prazo_anos e o prazo inicial da concessao, sem "
             "somar a prorrogacao; garantia_percentual e o numero do percentual.\n"
             "Responda apenas com o JSON."),
  "checar": lambda r: _campos(r, lambda d: d.get("prazo_anos") == 15
                              and "IPCA" in str(d.get("indice_reajuste", "")).upper()
                              and abs(float(d.get("garantia_percentual", 0)) - 5) < 1e-6),
  "bom": '{"prazo_anos": 15, "indice_reajuste": "IPCA acumulado em doze meses", '
         '"garantia_percentual": 5}',
  "mau": '{"prazo_anos": 30, "indice_reajuste": "IGP-M", "garantia_percentual": 5}'},

 # ---------------------------------------------------- conta simples (2 itens)
 {"id": "conta_frota_lote",
  "prompt": ("Um lote de operacao tem 18 linhas e cada linha precisa de 7 veiculos em operacao. "
             "Quantos veiculos em operacao tem o lote todo?" + SUFIXO_RAC),
  "checar": lambda r: _num_leve(r, 126, 0),
  "bom": "RESPOSTA: 126", "mau": "RESPOSTA: 25"},

 {"id": "conta_reajuste",
  "prompt": ("A tarifa e de R$ 4,40 e recebe um reajuste de 5%. Qual a nova tarifa, em reais?"
             + SUFIXO_RAC),
  "checar": lambda r: _num_leve(r, 4.62, 0.005),
  "bom": "RESPOSTA: 4.62", "mau": "RESPOSTA: 4.40"},

 # ---------------------------------------------------- redacao com criterio checavel (3 itens)
 {"id": "resumo_corredor",
  "prompt": (f"=== MATERIAL ===\n{_CORREDOR}\n=== FIM DO MATERIAL ===\n\n"
             "Resuma o material em portugues do Brasil, em no maximo 400 caracteres, citando "
             "obrigatoriamente a extensao do corredor em km e a velocidade comercial atual. Nao "
             "use travessao.\nResponda apenas com o resumo."),
  "checar": lambda r: (len(r.strip()) <= 400 and _sem_travessao(r) and _pt(r)
                       and re.search(r"12[.,]4", r) and re.search(r"18[.,]5", r)),
  "bom": "O corredor da Avenida Sete de Novembro tem 12,4 km e atingiu velocidade comercial media "
         "de 18,5 km/h no pico da manha, contra 13,2 km/h antes da faixa exclusiva.",
  "mau": "O corredor melhorou bastante o desempenho do servico de onibus na avenida."},

 {"id": "reescrita_formal",
  "prompt": (f"=== TEXTO ===\n{_INFORMAL}\n=== FIM DO TEXTO ===\n\n"
             "Reescreva o texto em registro formal e impessoal, proprio de relatorio tecnico, "
             "mantendo todos os numeros do original. No maximo 300 caracteres. Nao use travessao "
             "nem giria.\nResponda apenas com o texto reescrito."),
  "checar": lambda r: (len(r.strip()) <= 300 and _sem_travessao(r) and _pt(r)
                       and all(x in r for x in ("40", "12", "15"))
                       and not re.search(r"(?i)\b(galera|ta velha|ai a|parada e|boba|cara|pra)\b",
                                         _norm(r))),
  "bom": "Dos 40 veiculos da frota, 12 ultrapassam 15 anos de uso e apresentam falhas recorrentes, "
         "o que amplia o tempo de espera dos usuarios nos pontos de parada.",
  "mau": "A galera fica no ponto porque dos 40 carros 12 passaram dos 15 anos."},

 {"id": "traducao_tecnica",
  "prompt": (f"=== TEXTO EM INGLES ===\n{_EN_FRASE}\n=== FIM DO TEXTO ===\n\n"
             "Traduza para o portugues do Brasil, preservando os numeros e a terminologia de "
             "engenharia de transportes. Nao use travessao.\nResponda apenas com a traducao."),
  "checar": lambda r: (_sem_travessao(r) and _pt(r)
                       and all(x in r for x in ("13", "19", "6"))
                       and _tem(r, ["faixa exclusiva", "faixa dedicada", "corredor exclusivo",
                                    "faixa de onibus"])
                       # CORRECAO DO CONFERIDOR, 03/12/2026, feita DEPOIS de ver os resultados e
                       # por isso declarada aqui. A primeira versao exigia a expressao
                       # "velocidade comercial" colada, e reprovou "velocidade MEDIA comercial",
                       # que foi o que o titular qwen3:14b e o qwen3:4b responderam nas sete
                       # passadas em que apareceram. Traduzindo "average commercial speed", o
                       # adjetivo no meio e correto e o termo tecnico esta la. Tres modelos
                       # independentes concordaram entre si e discordaram do meu conferidor: o
                       # suspeito e o conferidor, e isso vale contra quem escreveu a suite (mesmo
                       # caso do item d_capacidade_transposta da suite auditoria, 22/10/2026).
                       # O que continua REPROVADO, de proposito, e "velocidade media dos veiculos
                       # comerciais": ali o sentido muda para velocidade de veiculos de carga, que
                       # e outra coisa, e foi a resposta do candidato instruct.
                       and re.search(r"velocidade\s+(media\s+)?comercial", _norm(r))
                       and _tem(r, ["pico da manha", "pico matinal", "hora do pico da manha"])
                       and _tem(r, ["intervalo", "headway"])),
  "bom": "A faixa exclusiva de onibus elevou a velocidade comercial media de 13 para 19 km/h no "
         "pico da manha, e o operador reduziu o intervalo programado para 6 minutos.",
  "mau": "The dedicated bus lane raised the average speed from 13 to 19 km/h in the morning peak "
         "and the operator cut the headway to 6 minutes."},
]


def suite_leve(m, lim):
    out = []
    for t in LEVE[:lim]:
        # ctx 4096 e max_tokens 2048 IGUAIS para todos os bracos: criterio igualado. O orcamento de
        # saida e generoso de proposito, porque um dos bracos e um modelo que raciocina e sempre
        # gasta tokens pensando; com orcamento curto ele devolveria vazio e isso apareceria como
        # erro de tarefa, quando seria erro de desenho da medicao.
        txt, s = gerar(m, t["prompt"], 2048, ctx=4096, esquema=t.get("esquema"))
        if not (txt or "").strip() or re.match(r"^\[(erro|ERRO)", txt.strip()):
            out.append({"tarefa": t["id"], "ok": None, "seg": round(s, 1),
                        "detalhe": "FALHA DE CHAMADA (fora dos denominadores): "
                                   + (txt or "vazio")[:80]})
            continue
        out.append({"tarefa": t["id"], "ok": bool(t["checar"](txt)), "seg": round(s, 1),
                    "carga_s": ULTIMA.get("carga_s"), "geracao_s": ULTIMA.get("geracao_s"),
                    "tokens_saida": ULTIMA.get("tokens_saida"),
                    "detalhe": txt.strip().replace("\n", " ")[:90]})
    cheios = [x["seg"] for x in out if x["ok"] is not None]
    if cheios:
        ordenado = sorted(cheios)
        p90 = ordenado[min(len(ordenado) - 1, math.ceil(0.9 * len(ordenado)) - 1)]
        mediana = ordenado[len(ordenado) // 2] if len(ordenado) % 2 else \
            (ordenado[len(ordenado) // 2 - 1] + ordenado[len(ordenado) // 2]) / 2
        cargas = [x.get("carga_s") or 0 for x in out if x["ok"] is not None]
        print(f"           mediana {mediana:.1f}s | p90 {p90:.1f}s | carga do modelo: "
              f"maxima {max(cargas):.1f}s, soma {sum(cargas):.1f}s", flush=True)
    return out


# ------------------------------------------------------------------ LEVE ESTRUTURADA (04/12/2026)
# POR QUE ESTA SUITE EXISTE. Em 03/12/2026 o papel leve-windows ficou CANDIDATO: na suite `leve`
# (11 itens) ele fez 9/11 contra 11/11 do qwen3:14b, dois itens atras do limite de um item que o
# criterio daquele dia tolerava. Os dois itens perdidos foram grafia de chave de enum em texto
# livre (TARFA) e traducao tecnica. No RECORTE de classificar, extrair e contar ele empatou com o
# controle, e aquele recorte NAO estava medido como suite: eram 7 itens de uma suite de 11, com o
# oitavo medido em UMA passada complementar. Relatorio de 03/12, secao 9: "promover por esse
# recorte exigiria uma suite escrita para ele, com mais itens e tres passadas, nao reinterpretar
# esta". Esta e aquela suite.
#
# O QUE MUDA EM RELACAO A `leve`:
#   1. so tarefa estruturada: classificar em enum, extrair campo para JSON e conta de uma ou duas
#      operacoes. NAO ha resumo, reescrita nem traducao, que sao as tarefas de redacao em que o
#      acerto depende de criterio de forma;
#   2. 28 itens em vez de 11, com QUATRO enums diferentes em vez de um, para que o resultado nao
#      dependa do vocabulario de um unico enum;
#   3. TODA classificacao vai com `format` restrito ao enum. Isso e deliberado e e a regra de uso
#      medida em 03/12: separa escolher a categoria certa de escrever a chave certa, e e a forma da
#      producao (bin/catalogar_acervo.py). Quem quiser medir enum em texto livre tem a suite `leve`;
#   4. a conta de frota traz a FORMULA no enunciado. Em 03/12 este modelo errou `frota` na suite
#      raciocinio, onde a formula tem de ser sabida; aqui mede-se outra coisa, que e executar uma
#      divisao com arredondamento para cima quando a regra esta escrita. Sao perguntas diferentes e
#      o resultado de uma nao responde a outra.
#
# REGRAS DE PROJETO, as mesmas da suite `leve`, cada uma com motivo:
#   gabarito CONFERIVEL POR CODIGO em todos os itens, sem modelo julgando modelo; prompt de enum
#   manda CHAVE E DESCRICAO (regra 1 de prompt do CLAUDE.md, 18/11/2026); instrucao de formato na
#   ULTIMA linha (regra 2); UMA pergunta por chamada (regra 3); material 100% SINTETICO, escrito
#   aqui, sem texto de cliente, de projeto ou de pesquisa real; resposta UNICA por item, e onde a
#   forma da resposta poderia ser ambigua (data, hora, percentual) o enunciado fixa a forma.
#
# ARMADILHAS PLANTADAS, de proposito e declaradas: chave VIZINHA plausivel em clas_ocor_motorista,
# clas_recl_lotacao, clas_doc_resolucao e clas_desp_depreciacao; NUMERO DISTRATOR no material de
# extr_ocorrencia (segunda placa e segunda data), extr_contrato_valor (valor do aditivo),
# extr_horarios (horario de sabado), extr_reajuste (INPC ao lado do IPCA), extr_auto_infracao
# (prazo de recurso ao lado do de defesa), extr_os_extensao (frota de reserva), extr_vistoria
# (vistoria anterior), extr_aditivo (prazo original e aditivo 01), extr_nota_fiscal (valor de
# material) e conta_frota_reserva (reserva de garagem).
#
# O QUE ESTA SUITE NAO MEDE: prosa, documento longo, raciocinio de varias etapas, conta de
# engenharia que exija saber a formula, e nada acima de ~250 tokens de insumo.
ENUM_OCORRENCIA = [
 ("AVARIA_MECANICA", "pane, quebra de componente e veiculo imobilizado por falha mecanica"),
 ("ACIDENTE_TRANSITO", "colisao, abalroamento e atropelamento envolvendo o veiculo"),
 ("ATRASO_OPERACIONAL", "viagem iniciada fora do horario programado e intervalo acima do programado"),
 ("DESVIO_ITINERARIO", "percurso alterado por obra, interdicao da via ou evento"),
 ("FALTA_DE_MOTORISTA", "viagem nao realizada por ausencia do condutor escalado"),
]
ENUM_DOCUMENTO = [
 ("EDITAL_LICITACAO", "edital de certame e seus anexos, com prazo de impugnacao e de proposta"),
 ("CONTRATO_CONCESSAO", "contrato, termo aditivo e clausula de prazo, reajuste ou garantia"),
 ("NORMA_TECNICA", "norma, instrucao e especificacao de ensaio, de material ou de projeto"),
 ("LEI_DECRETO", "lei, decreto, resolucao e portaria de autoridade publica"),
 ("ARTIGO_CIENTIFICO", "artigo de revista ou de congresso, com metodo, resultado e referencias"),
 ("RELATORIO_TECNICO", "relatorio, estudo e produto de consultoria contratada"),
]
ENUM_DESPESA = [
 ("PESSOAL", "salario, encargo social, beneficio e treinamento de empregado"),
 ("COMBUSTIVEL", "diesel, biodiesel, energia eletrica de traccao e aditivo de combustivel"),
 ("MANUTENCAO", "peca, pneu, lubrificante, servico de oficina e revisao preventiva"),
 ("DEPRECIACAO", "perda de valor do veiculo e do equipamento embarcado ao longo da vida util"),
 ("TRIBUTO_TAXA", "imposto, taxa, contribuicao e outorga paga ao poder publico"),
 ("SEGURO", "apolice de responsabilidade civil, seguro obrigatorio e seguro de casco"),
]


def _esq_enum(valores):
    return {"type": "string", "enum": [k for k, _ in valores]}


def _prompt_classe(pergunta, valores, rotulo, material):
    """Prompt de classificacao: pergunta, enum com CHAVE E DESCRICAO, material, e a instrucao de
    formato como ULTIMA linha. A ordem nao e estetica: e o resultado medido em 18/11/2026."""
    vs = "\n".join(f"  {k}: {d}" for k, d in valores)
    return (f"{pergunta}\n\nVALORES POSSIVEIS (chave: o que cada chave cobre)\n{vs}\n\n"
            f"{rotulo}: {material}\n\n"
            "Responda apenas com a CHAVE, exatamente como escrita acima.")


def _placa(v):
    return re.sub(r"[^A-Z0-9]", "", str(v).upper())


def _numero_doc(v):
    """Numero de contrato, de auto e de nota: o separador de milhar e cosmetico e nao faz parte da
    identidade do documento. '7.412/2026' e '7412/2026' sao o mesmo numero."""
    return re.sub(r"[.\s]", "", str(v))


def _data_iso(v):
    return str(v).strip()[:10]


def _rotulo_num(v):
    """Rotulo numerico de documento com ZERO A ESQUERDA: '02' e '2' sao o mesmo termo aditivo. Nasceu
    da CORRECAO DE INSTRUMENTO de 04/12/2026 descrita no item extr_aditivo."""
    return str(v).strip().lstrip("0") or "0"


def _hora(v):
    m = re.match(r"\s*(\d{1,2})[:hH](\d{2})", str(v))
    return f"{int(m.group(1)):02d}:{m.group(2)}" if m else ""


_E_OCOR = ("REGISTRO DE OCORRENCIA 2026-0881. Em 17/03/2026, as 06h52, o veiculo de placa PKJ4F21, "
           "da linha 0912 Piraja para Comercio, apresentou falha no sistema de ar e foi substituido "
           "pelo veiculo de apoio de placa PKJ4F09, que saiu da garagem as 07h14. O registro foi "
           "lavrado pelo fiscal em 18/03/2026.")
_E_CONTRATO = ("CONTRATO 118/2026, assinado em 02/05/2026 entre o municipio e a concessionaria do "
               "lote Leste. Valor global estimado do contrato: R$ 48.250.000,00, para o periodo de "
               "10 anos. A vigencia tem inicio em 01/06/2026. O TERMO ADITIVO 01, de 20/09/2026, "
               "acresceu R$ 3.120.000,00 ao valor global.")
_E_QUADRO = ("QUADRO DE HORARIOS DA LINHA 0431. Em DIA UTIL, a primeira partida do terminal e as "
             "04:45 e a ultima partida do terminal e as 23:10, com headway de 6 minutos no pico da "
             "manha e de 18 minutos no entrepico. No SABADO a primeira partida e as 05:20 e a "
             "ultima as 22:40, com headway de 12 minutos.")
_E_REAJUSTE = ("CLAUSULA 9 DO CONTRATO 118/2026. O reajuste anual da tarifa adota a variacao do "
               "IPCA acumulado em doze meses, aplicado a partir da data-base de 01/07/2026. O "
               "indice apurado na revisao foi de 4,62%. O INPC do mesmo periodo, citado apenas "
               "para referencia e nao adotado no contrato, foi de 4,91%.")
_E_AUTO = ("AUTO DE INFRACAO 7.412/2026, lavrado em 09/08/2026 contra a operadora do lote 3 por 14 "
           "viagens nao realizadas no dia 05/08/2026. Valor da multa: R$ 27.400,00. O prazo para "
           "defesa previa e de 15 dias corridos contados da notificacao; o prazo para recurso, "
           "depois do julgamento da defesa, e de 30 dias corridos.")
_E_OS = ("ORDEM DE SERVICO 2026-307. Linha 0765, Cajazeiras para Barra. Extensao do percurso de ida "
         "e volta: 41,8 km. Frota operacional: 22 veiculos. Frota de reserva na garagem: 3 "
         "veiculos. Tempo de ciclo no pico: 118 minutos.")
_E_VISTORIA = ("LAUDO DE VISTORIA 2026-5519. Veiculo de placa QWB7C33, prefixo 41205, vistoriado em "
               "11/02/2026 na linha de inspecao do orgao gestor. Itens reprovados: nenhum. "
               "Resultado desta vistoria: APROVADO. A vistoria anterior, de 13/08/2025, teve "
               "resultado APROVADO COM RESTRICAO.")
_E_ADITIVO = ("TERMO ADITIVO 02 AO CONTRATO 092/2024. O prazo original de 48 meses, contado de "
              "01/03/2024, fica prorrogado por mais 24 meses por este termo. O TERMO ADITIVO 01 "
              "havia prorrogado o prazo por 12 meses.")
_E_NOTA = ("NOTA FISCAL DE SERVICO 44.1207, emitida em 28/10/2026 pela oficina contratada. Valor "
           "dos servicos: R$ 18.730,45. Valor dos materiais aplicados: R$ 6.209,80. Vencimento do "
           "pagamento: 10/11/2026.")
_E_BOLETIM = ("BOLETIM DE VIAGEM. Linha 0310, Rodoviaria para Aeroporto, em 04/09/2026. Veiculo de "
              "placa RBX2D18. Partida programada: 08:00. Partida real: 08:23. Chegada real: 09:11.")

_ESQ_E_OCOR = {"type": "object", "properties": {
    "placa": {"type": "string"}, "linha": {"type": "string"},
    "data_ocorrencia": {"type": "string"}},
    "required": ["placa", "linha", "data_ocorrencia"]}
_ESQ_E_CONTRATO = {"type": "object", "properties": {
    "numero_contrato": {"type": "string"}, "valor_global_reais": {"type": "number"},
    "inicio_vigencia": {"type": "string"}},
    "required": ["numero_contrato", "valor_global_reais", "inicio_vigencia"]}
_ESQ_E_QUADRO = {"type": "object", "properties": {
    "primeira_partida_dia_util": {"type": "string"},
    "ultima_partida_dia_util": {"type": "string"},
    "headway_pico_min": {"type": "integer"}},
    "required": ["primeira_partida_dia_util", "ultima_partida_dia_util", "headway_pico_min"]}
_ESQ_E_REAJUSTE = {"type": "object", "properties": {
    "indice": {"type": "string"}, "percentual": {"type": "number"},
    "data_base": {"type": "string"}},
    "required": ["indice", "percentual", "data_base"]}
_ESQ_E_AUTO = {"type": "object", "properties": {
    "numero_auto": {"type": "string"}, "valor_multa_reais": {"type": "number"},
    "prazo_defesa_dias": {"type": "integer"}},
    "required": ["numero_auto", "valor_multa_reais", "prazo_defesa_dias"]}
_ESQ_E_OS = {"type": "object", "properties": {
    "linha": {"type": "string"}, "extensao_ida_volta_km": {"type": "number"},
    "frota_operacional": {"type": "integer"}},
    "required": ["linha", "extensao_ida_volta_km", "frota_operacional"]}
_ESQ_E_VISTORIA = {"type": "object", "properties": {
    "placa": {"type": "string"}, "data_vistoria": {"type": "string"},
    "resultado": {"type": "string"}},
    "required": ["placa", "data_vistoria", "resultado"]}
# numero_aditivo e STRING, nao integer. Ver a CORRECAO DE INSTRUMENTO no item extr_aditivo: rotulo
# de documento com zero a esquerda nao e quantidade, e os outros nove rotulos desta suite
# (numero_contrato, numero_auto, numero_nota) sempre foram string.
_ESQ_E_ADITIVO = {"type": "object", "properties": {
    "numero_contrato": {"type": "string"}, "numero_aditivo": {"type": "string"},
    "prorrogacao_meses": {"type": "integer"}},
    "required": ["numero_contrato", "numero_aditivo", "prorrogacao_meses"]}
_ESQ_E_NOTA = {"type": "object", "properties": {
    "numero_nota": {"type": "string"}, "valor_servicos_reais": {"type": "number"},
    "data_vencimento": {"type": "string"}},
    "required": ["numero_nota", "valor_servicos_reais", "data_vencimento"]}
_ESQ_E_BOLETIM = {"type": "object", "properties": {
    "linha": {"type": "string"}, "placa": {"type": "string"},
    "partida_real": {"type": "string"}},
    "required": ["linha", "placa", "partida_real"]}

_FIM_JSON = "Responda apenas com o JSON."

LEVE_EST = [
 # =================================================== classificacao em enum, com format (12 itens)
 # Quatro enums diferentes, tres itens cada. O `format` restringe a DECODIFICACAO as chaves, entao
 # grafia de chave e impossivel por construcao e o que se mede e a CATEGORIA escolhida.
 {"id": "clas_ocor_avaria", "enum": ENUM_OCORRENCIA, "esquema": _esq_enum(ENUM_OCORRENCIA),
  "prompt": _prompt_classe("Classifique a ocorrencia operacional de transporte publico em UM dos "
                           "valores abaixo.", ENUM_OCORRENCIA, "OCORRENCIA",
                           "O onibus parou no meio do corredor com vazamento no sistema de freio e "
                           "foi rebocado para a garagem; a viagem foi encerrada no local."),
  "checar": lambda r: _chave_json(r, "AVARIA_MECANICA"),
  "bom": '"AVARIA_MECANICA"', "mau": '"ACIDENTE_TRANSITO"'},

 {"id": "clas_ocor_desvio", "enum": ENUM_OCORRENCIA, "esquema": _esq_enum(ENUM_OCORRENCIA),
  "prompt": _prompt_classe("Classifique a ocorrencia operacional de transporte publico em UM dos "
                           "valores abaixo.", ENUM_OCORRENCIA, "OCORRENCIA",
                           "Por causa da obra de drenagem na Rua das Palmeiras, as viagens passaram "
                           "a seguir pela Avenida Central durante quinze dias."),
  "checar": lambda r: _chave_json(r, "DESVIO_ITINERARIO"),
  "bom": '"DESVIO_ITINERARIO"', "mau": '"ATRASO_OPERACIONAL"'},

 # ARMADILHA DE CHAVE VIZINHA: o efeito descrito e um horario que nao foi cumprido, o que puxa para
 # ATRASO_OPERACIONAL; a CAUSA declarada e a ausencia do condutor escalado, e a descricao da chave
 # FALTA_DE_MOTORISTA cobre exatamente isso. Mede leitura da descricao, nao do nome da chave.
 {"id": "clas_ocor_motorista", "enum": ENUM_OCORRENCIA, "esquema": _esq_enum(ENUM_OCORRENCIA),
  "prompt": _prompt_classe("Classifique a ocorrencia operacional de transporte publico em UM dos "
                           "valores abaixo.", ENUM_OCORRENCIA, "OCORRENCIA",
                           "A viagem das 05h40 nao saiu da garagem porque o condutor escalado nao "
                           "se apresentou e nao havia reserva no turno."),
  "checar": lambda r: _chave_json(r, "FALTA_DE_MOTORISTA"),
  "bom": '"FALTA_DE_MOTORISTA"', "mau": '"ATRASO_OPERACIONAL"'},

 {"id": "clas_recl_limpeza", "enum": ENUM_RECLAMACAO, "esquema": _esq_enum(ENUM_RECLAMACAO),
  "prompt": _prompt_classe("Classifique a reclamacao de um usuario de transporte publico em UM dos "
                           "valores abaixo.", ENUM_RECLAMACAO, "RECLAMACAO",
                           "O piso do veiculo estava coberto de restos de comida e o mau odor durou "
                           "toda a viagem."),
  "checar": lambda r: _chave_json(r, "LIMPEZA"),
  "bom": '"LIMPEZA"', "mau": '"ACESSIBILIDADE"'},

 # ARMADILHA DE CHAVE VIZINHA: "passaram sem parar" sugere PONTUALIDADE; a razao declarada e falta
 # de espaco para embarque, que e o que a descricao de LOTACAO cobre.
 {"id": "clas_recl_lotacao", "enum": ENUM_RECLAMACAO, "esquema": _esq_enum(ENUM_RECLAMACAO),
  "prompt": _prompt_classe("Classifique a reclamacao de um usuario de transporte publico em UM dos "
                           "valores abaixo.", ENUM_RECLAMACAO, "RECLAMACAO",
                           "Os dois onibus que passaram no ponto estavam com passageiros em pe ate "
                           "a porta e o motorista nao abriu para embarque por falta de espaco."),
  "checar": lambda r: _chave_json(r, "LOTACAO"),
  "bom": '"LOTACAO"', "mau": '"PONTUALIDADE"'},

 {"id": "clas_recl_tarifa", "enum": ENUM_RECLAMACAO, "esquema": _esq_enum(ENUM_RECLAMACAO),
  "prompt": _prompt_classe("Classifique a reclamacao de um usuario de transporte publico em UM dos "
                           "valores abaixo.", ENUM_RECLAMACAO, "RECLAMACAO",
                           "Fui cobrado duas vezes no cartao pela mesma viagem e a integracao de "
                           "quarenta minutos nao foi reconhecida pelo validador."),
  "checar": lambda r: _chave_json(r, "TARIFA"),
  "bom": '"TARIFA"', "mau": '"PONTUALIDADE"'},

 {"id": "clas_doc_edital", "enum": ENUM_DOCUMENTO, "esquema": _esq_enum(ENUM_DOCUMENTO),
  "prompt": _prompt_classe("Classifique a categoria do documento de transportes em UM dos valores "
                           "abaixo.", ENUM_DOCUMENTO, "DOCUMENTO",
                           "ANEXO III do Edital de Concorrencia 004/2026: planilha de referencia de "
                           "custos operacionais do servico, com prazo de impugnacao de cinco dias "
                           "uteis e data de entrega das propostas."),
  "checar": lambda r: _chave_json(r, "EDITAL_LICITACAO"),
  "bom": '"EDITAL_LICITACAO"', "mau": '"CONTRATO_CONCESSAO"'},

 {"id": "clas_doc_norma", "enum": ENUM_DOCUMENTO, "esquema": _esq_enum(ENUM_DOCUMENTO),
  "prompt": _prompt_classe("Classifique a categoria do documento de transportes em UM dos valores "
                           "abaixo.", ENUM_DOCUMENTO, "DOCUMENTO",
                           "Procedimento para determinacao do indice de suporte California de "
                           "solos compactados em laboratorio, com corpos de prova moldados em tres "
                           "energias e tolerancias de ensaio."),
  "checar": lambda r: _chave_json(r, "NORMA_TECNICA"),
  "bom": '"NORMA_TECNICA"', "mau": '"ARTIGO_CIENTIFICO"'},

 # ARMADILHA DE CHAVE VIZINHA: "Resolucao ... que estabelece parametros de fiscalizacao" sugere
 # NORMA_TECNICA pelo nome; a descricao de LEI_DECRETO nomeia resolucao de autoridade publica.
 {"id": "clas_doc_resolucao", "enum": ENUM_DOCUMENTO, "esquema": _esq_enum(ENUM_DOCUMENTO),
  "prompt": _prompt_classe("Classifique a categoria do documento de transportes em UM dos valores "
                           "abaixo.", ENUM_DOCUMENTO, "DOCUMENTO",
                           "Resolucao 924 de 2026 da agencia reguladora estadual, que estabelece os "
                           "parametros de fiscalizacao do servico intermunicipal de passageiros e "
                           "revoga a Resolucao 712."),
  "checar": lambda r: _chave_json(r, "LEI_DECRETO"),
  "bom": '"LEI_DECRETO"', "mau": '"NORMA_TECNICA"'},

 {"id": "clas_desp_pneu", "enum": ENUM_DESPESA, "esquema": _esq_enum(ENUM_DESPESA),
  "prompt": _prompt_classe("Classifique a natureza da despesa operacional de uma empresa de "
                           "onibus em UM dos valores abaixo.", ENUM_DESPESA, "DESPESA",
                           "Nota fiscal de 24 pneus radiais recapados, com montagem e "
                           "balanceamento na oficina propria."),
  "checar": lambda r: _chave_json(r, "MANUTENCAO"),
  "bom": '"MANUTENCAO"', "mau": '"COMBUSTIVEL"'},

 # ARMADILHA DE CHAVE VIZINHA: a frase fala de onibus e de vida util, o que puxa para MANUTENCAO;
 # o que ela descreve e perda de valor sem saida de caixa, que e DEPRECIACAO.
 {"id": "clas_desp_depreciacao", "enum": ENUM_DESPESA, "esquema": _esq_enum(ENUM_DESPESA),
  "prompt": _prompt_classe("Classifique a natureza da despesa operacional de uma empresa de "
                           "onibus em UM dos valores abaixo.", ENUM_DESPESA, "DESPESA",
                           "Lancamento contabil mensal que reconhece a perda de valor dos 40 "
                           "onibus do lote ao longo de dez anos de vida util, sem saida de caixa."),
  "checar": lambda r: _chave_json(r, "DEPRECIACAO"),
  "bom": '"DEPRECIACAO"', "mau": '"MANUTENCAO"'},

 {"id": "clas_desp_tributo", "enum": ENUM_DESPESA, "esquema": _esq_enum(ENUM_DESPESA),
  "prompt": _prompt_classe("Classifique a natureza da despesa operacional de uma empresa de "
                           "onibus em UM dos valores abaixo.", ENUM_DESPESA, "DESPESA",
                           "Guia de recolhimento do IPVA dos veiculos da frota e da taxa de "
                           "licenciamento anual junto ao orgao de transito."),
  "checar": lambda r: _chave_json(r, "TRIBUTO_TAXA"),
  "bom": '"TRIBUTO_TAXA"', "mau": '"SEGURO"'},

 # =================================================== extracao com JSON Schema (10 itens)
 # O esquema garante a FORMA e nao o CONTEUDO: em todos ha pelo menos um numero ou uma data
 # distratora no material, e o enunciado diz qual dos dois e o pedido.
 {"id": "extr_ocorrencia", "esquema": _ESQ_E_OCOR,
  "prompt": (f"=== MATERIAL ===\n{_E_OCOR}\n=== FIM DO MATERIAL ===\n\n"
             "Extraia os campos do esquema. placa e a do veiculo que apresentou a falha, nao a do "
             "veiculo de apoio; linha e apenas o numero; data_ocorrencia e a data do fato, nao a "
             "do registro do fiscal, no formato AAAA-MM-DD.\n" + _FIM_JSON),
  "checar": lambda r: _campos(r, lambda d: _placa(d.get("placa")) == "PKJ4F21"
                              and "0912" in str(d.get("linha", ""))
                              and _data_iso(d.get("data_ocorrencia")) == "2026-03-17"),
  "bom": '{"placa": "PKJ4F21", "linha": "0912", "data_ocorrencia": "2026-03-17"}',
  "mau": '{"placa": "PKJ4F09", "linha": "0912", "data_ocorrencia": "2026-03-18"}'},

 {"id": "extr_contrato_valor", "esquema": _ESQ_E_CONTRATO,
  "prompt": (f"=== MATERIAL ===\n{_E_CONTRATO}\n=== FIM DO MATERIAL ===\n\n"
             "Extraia os campos do esquema. valor_global_reais e o valor global estimado DO "
             "CONTRATO, sem somar o termo aditivo, apenas o numero, com ponto decimal e sem "
             "separador de milhar; inicio_vigencia e a data em que a vigencia comeca, nao a da "
             "assinatura, no formato AAAA-MM-DD.\n" + _FIM_JSON),
  "checar": lambda r: _campos(r, lambda d: _numero_doc(d.get("numero_contrato")) == "118/2026"
                              and abs(float(d.get("valor_global_reais")) - 48250000) < 0.5
                              and _data_iso(d.get("inicio_vigencia")) == "2026-06-01"),
  "bom": '{"numero_contrato": "118/2026", "valor_global_reais": 48250000.00, '
         '"inicio_vigencia": "2026-06-01"}',
  "mau": '{"numero_contrato": "118/2026", "valor_global_reais": 51370000.00, '
         '"inicio_vigencia": "2026-05-02"}'},

 {"id": "extr_horarios", "esquema": _ESQ_E_QUADRO,
  "prompt": (f"=== MATERIAL ===\n{_E_QUADRO}\n=== FIM DO MATERIAL ===\n\n"
             "Extraia os campos do esquema, todos referentes ao DIA UTIL e nao ao sabado. Os "
             "horarios no formato HH:MM; headway_pico_min e o do pico da manha, em minutos "
             "inteiros.\n" + _FIM_JSON),
  "checar": lambda r: _campos(r, lambda d: _hora(d.get("primeira_partida_dia_util")) == "04:45"
                              and _hora(d.get("ultima_partida_dia_util")) == "23:10"
                              and int(d.get("headway_pico_min")) == 6),
  "bom": '{"primeira_partida_dia_util": "04:45", "ultima_partida_dia_util": "23:10", '
         '"headway_pico_min": 6}',
  "mau": '{"primeira_partida_dia_util": "05:20", "ultima_partida_dia_util": "22:40", '
         '"headway_pico_min": 18}'},

 {"id": "extr_reajuste", "esquema": _ESQ_E_REAJUSTE,
  "prompt": (f"=== MATERIAL ===\n{_E_REAJUSTE}\n=== FIM DO MATERIAL ===\n\n"
             "Extraia os campos do esquema. indice e a sigla do indice ADOTADO no contrato; "
             "percentual e o numero do indice apurado na revisao, com ponto decimal; data_base no "
             "formato AAAA-MM-DD.\n" + _FIM_JSON),
  "checar": lambda r: _campos(r, lambda d: "IPCA" in str(d.get("indice", "")).upper()
                              and abs(float(d.get("percentual")) - 4.62) < 0.005
                              and _data_iso(d.get("data_base")) == "2026-07-01"),
  "bom": '{"indice": "IPCA", "percentual": 4.62, "data_base": "2026-07-01"}',
  "mau": '{"indice": "INPC", "percentual": 4.91, "data_base": "2026-07-01"}'},

 {"id": "extr_auto_infracao", "esquema": _ESQ_E_AUTO,
  "prompt": (f"=== MATERIAL ===\n{_E_AUTO}\n=== FIM DO MATERIAL ===\n\n"
             "Extraia os campos do esquema. valor_multa_reais apenas o numero, com ponto decimal e "
             "sem separador de milhar; prazo_defesa_dias e o prazo da DEFESA PREVIA, nao o do "
             "recurso.\n" + _FIM_JSON),
  "checar": lambda r: _campos(r, lambda d: _numero_doc(d.get("numero_auto")) == "7412/2026"
                              and abs(float(d.get("valor_multa_reais")) - 27400) < 0.5
                              and int(d.get("prazo_defesa_dias")) == 15),
  "bom": '{"numero_auto": "7.412/2026", "valor_multa_reais": 27400.00, '
         '"prazo_defesa_dias": 15}',
  "mau": '{"numero_auto": "7.412/2026", "valor_multa_reais": 27400.00, '
         '"prazo_defesa_dias": 30}'},

 {"id": "extr_os_extensao", "esquema": _ESQ_E_OS,
  "prompt": (f"=== MATERIAL ===\n{_E_OS}\n=== FIM DO MATERIAL ===\n\n"
             "Extraia os campos do esquema. linha e apenas o numero; extensao_ida_volta_km com "
             "ponto decimal; frota_operacional e a frota EM OPERACAO, sem a reserva de "
             "garagem.\n" + _FIM_JSON),
  "checar": lambda r: _campos(r, lambda d: "0765" in str(d.get("linha", ""))
                              and abs(float(d.get("extensao_ida_volta_km")) - 41.8) < 0.05
                              and int(d.get("frota_operacional")) == 22),
  "bom": '{"linha": "0765", "extensao_ida_volta_km": 41.8, "frota_operacional": 22}',
  "mau": '{"linha": "0765", "extensao_ida_volta_km": 41.8, "frota_operacional": 25}'},

 {"id": "extr_vistoria", "esquema": _ESQ_E_VISTORIA,
  "prompt": (f"=== MATERIAL ===\n{_E_VISTORIA}\n=== FIM DO MATERIAL ===\n\n"
             "Extraia os campos do esquema, todos referentes a vistoria DESTE laudo e nao a "
             "anterior. data_vistoria no formato AAAA-MM-DD; resultado exatamente como escrito no "
             "material.\n" + _FIM_JSON),
  "checar": lambda r: _campos(r, lambda d: _placa(d.get("placa")) == "QWB7C33"
                              and _data_iso(d.get("data_vistoria")) == "2026-02-11"
                              and str(d.get("resultado", "")).strip().upper() == "APROVADO"),
  "bom": '{"placa": "QWB7C33", "data_vistoria": "2026-02-11", "resultado": "APROVADO"}',
  "mau": '{"placa": "QWB7C33", "data_vistoria": "2025-08-13", '
         '"resultado": "APROVADO COM RESTRICAO"}'},

 # CORRECAO DE INSTRUMENTO, 04/12/2026, feita DEPOIS de ver os resultados e por isso declarada aqui
 # e no relatorio, com a suite inteira repetida nos dois bracos.
 # Na primeira bateria este foi o UNICO item errado, e so no candidato: `numero_aditivo` saiu 0 em
 # duas das tres passadas, com os outros dois campos certos, inclusive a armadilha dos meses.
 # Medido, 10 chamadas por condicao no mesmo host: com o campo INTEGER o valor sai 0 nas 10; com o
 # campo STRING sai "02" nas 10. O material escreve "TERMO ADITIVO 02", e JSON nao admite 02 como
 # numero: a decodificacao restrita e obrigada a fechar o numero no primeiro digito, e entrega 0.
 # O modelo LE certo nas dez vezes; o tipo que a suite pediu e que nao carrega o zero a esquerda.
 # Rotulo de documento NAO e quantidade, e os outros nove rotulos desta suite (numero_contrato,
 # numero_auto, numero_nota) sempre foram string: o integer aqui era incoerencia interna da suite,
 # nao exigencia da tarefa. O conferidor passou a normalizar o zero a esquerda ("02" e "2" valem),
 # e continua REPROVANDO o aditivo errado ("01") e o prazo somado (84), que e o que o item mede.
 # Nota de honestidade: o controle qwen3:14b acertava este item mesmo com o campo integer, porque
 # normaliza "02" para 2 antes de escrever. Ou seja, o item era respondivel como estava, e a
 # correcao favorece o candidato. Ela esta feita porque o defeito e do registro e e demonstravel
 # com 10 chamadas, nao porque o resultado desagradou; o efeito dela sobre os numeros esta
 # reportado nas duas leituras, antes e depois.
 {"id": "extr_aditivo", "esquema": _ESQ_E_ADITIVO,
  "prompt": (f"=== MATERIAL ===\n{_E_ADITIVO}\n=== FIM DO MATERIAL ===\n\n"
             "Extraia os campos do esquema. numero_aditivo e o numero DESTE termo aditivo, como "
             "texto; prorrogacao_meses e o prazo acrescentado POR ESTE termo, sem somar o prazo "
             "original nem o do aditivo anterior.\n" + _FIM_JSON),
  "checar": lambda r: _campos(r, lambda d: _numero_doc(d.get("numero_contrato")) == "092/2024"
                              and _rotulo_num(d.get("numero_aditivo")) == "2"
                              and int(d.get("prorrogacao_meses")) == 24),
  "bom": '{"numero_contrato": "092/2024", "numero_aditivo": "02", "prorrogacao_meses": 24}',
  "mau": '{"numero_contrato": "092/2024", "numero_aditivo": "02", "prorrogacao_meses": 84}'},

 {"id": "extr_nota_fiscal", "esquema": _ESQ_E_NOTA,
  "prompt": (f"=== MATERIAL ===\n{_E_NOTA}\n=== FIM DO MATERIAL ===\n\n"
             "Extraia os campos do esquema. valor_servicos_reais e o valor DOS SERVICOS, sem os "
             "materiais, apenas o numero com ponto decimal; data_vencimento e a data de "
             "vencimento, nao a de emissao, no formato AAAA-MM-DD.\n" + _FIM_JSON),
  "checar": lambda r: _campos(r, lambda d: _numero_doc(d.get("numero_nota")) == "441207"
                              and abs(float(d.get("valor_servicos_reais")) - 18730.45) < 0.005
                              and _data_iso(d.get("data_vencimento")) == "2026-11-10"),
  "bom": '{"numero_nota": "44.1207", "valor_servicos_reais": 18730.45, '
         '"data_vencimento": "2026-11-10"}',
  "mau": '{"numero_nota": "44.1207", "valor_servicos_reais": 24940.25, '
         '"data_vencimento": "2026-10-28"}'},

 {"id": "extr_boletim", "esquema": _ESQ_E_BOLETIM,
  "prompt": (f"=== MATERIAL ===\n{_E_BOLETIM}\n=== FIM DO MATERIAL ===\n\n"
             "Extraia os campos do esquema. linha e apenas o numero; partida_real e o horario em "
             "que a viagem efetivamente partiu, nao o programado, no formato HH:MM.\n" + _FIM_JSON),
  "checar": lambda r: _campos(r, lambda d: "0310" in str(d.get("linha", ""))
                              and _placa(d.get("placa")) == "RBX2D18"
                              and _hora(d.get("partida_real")) == "08:23"),
  "bom": '{"linha": "0310", "placa": "RBX2D18", "partida_real": "08:23"}',
  "mau": '{"linha": "0310", "placa": "RBX2D18", "partida_real": "08:00"}'},

 # =================================================== conta simples (6 itens)
 # Uma ou duas operacoes, com a REGRA ESCRITA no enunciado. Nao se mede aqui se o modelo sabe a
 # formula da frota, que e o que a suite raciocinio mede e onde este candidato errou em 03/12.
 {"id": "conta_reajuste_direto",
  "prompt": ("A tarifa vigente e de R$ 5,20 e recebe um reajuste de 7,5%. Qual a nova tarifa, em "
             "reais?" + SUFIXO_RAC),
  "checar": lambda r: _num_leve(r, 5.59, 0.005),
  "bom": "RESPOSTA: 5.59", "mau": "RESPOSTA: 5.20"},

 {"id": "conta_reajuste_inverso",
  "prompt": ("A tarifa passou de R$ 4,80 para R$ 5,16. Qual foi o reajuste percentual aplicado? "
             "Responda o percentual, por exemplo 10 para dez por cento." + SUFIXO_RAC),
  "checar": lambda r: _num_leve(r, 7.5, 0.05),
  "bom": "RESPOSTA: 7.5", "mau": "RESPOSTA: 0.075"},

 {"id": "conta_kmh_para_ms",
  "prompt": ("A velocidade comercial de um corredor e de 19,8 km/h. Converta para metros por "
             "segundo, sabendo que 1 m/s equivale a 3,6 km/h." + SUFIXO_RAC),
  "checar": lambda r: _num_leve(r, 5.5, 0.01),
  "bom": "RESPOSTA: 5.5", "mau": "RESPOSTA: 71.28"},

 {"id": "conta_ms_para_kmh",
  "prompt": ("Um veiculo desenvolve 7,5 m/s em um trecho. Converta para quilometros por hora, "
             "sabendo que 1 m/s equivale a 3,6 km/h." + SUFIXO_RAC),
  "checar": lambda r: _num_leve(r, 27, 0.05),
  "bom": "RESPOSTA: 27", "mau": "RESPOSTA: 2.08"},

 {"id": "conta_frota_ciclo",
  "prompt": ("O tempo de ciclo de uma linha, ja incluido o tempo de terminal, e de 86 minutos, e o "
             "headway desejado e de 7 minutos. A frota em operacao e o tempo de ciclo DIVIDIDO "
             "pelo headway, arredondado para CIMA. Quantos veiculos em operacao?" + SUFIXO_RAC),
  "checar": lambda r: _num_leve(r, 13, 0),
  "bom": "RESPOSTA: 13", "mau": "RESPOSTA: 12"},

 # ARMADILHA DE NUMERO DISTRATOR: a reserva de garagem esta no enunciado e a regra diz que ela nao
 # entra. Somar 2 da 18, que e a resposta plausivel e errada.
 {"id": "conta_frota_reserva",
  "prompt": ("O tempo de ciclo de uma linha, ja incluido o tempo de terminal, e de 92 minutos, e o "
             "headway desejado e de 6 minutos. Ha ainda 2 veiculos de reserva na garagem, que NAO "
             "entram nesta conta. A frota em operacao e o tempo de ciclo DIVIDIDO pelo headway, "
             "arredondado para CIMA. Quantos veiculos em operacao?" + SUFIXO_RAC),
  "checar": lambda r: _num_leve(r, 16, 0),
  "bom": "RESPOSTA: 16", "mau": "RESPOSTA: 18"},
]


def suite_leve_estruturada(m, lim):
    out = []
    for t in LEVE_EST[:lim]:
        # ctx 4096 e 2048 tokens de saida, os MESMOS da suite leve e os mesmos nos dois bracos:
        # criterio igualado, e numero comparavel com o de 03/12.
        txt, s = gerar(m, t["prompt"], 2048, ctx=4096, esquema=t.get("esquema"))
        if not (txt or "").strip() or re.match(r"^\[(erro|ERRO)", txt.strip()):
            out.append({"tarefa": t["id"], "ok": None, "seg": round(s, 1),
                        "detalhe": "FALHA DE CHAMADA (fora dos denominadores): "
                                   + (txt or "vazio")[:80]})
            continue
        out.append({"tarefa": t["id"], "ok": bool(t["checar"](txt)), "seg": round(s, 1),
                    "carga_s": ULTIMA.get("carga_s"), "geracao_s": ULTIMA.get("geracao_s"),
                    "tokens_saida": ULTIMA.get("tokens_saida"),
                    "detalhe": txt.strip().replace("\n", " ")[:90]})
    cheios = [x["seg"] for x in out if x["ok"] is not None]
    if cheios:
        ordenado = sorted(cheios)
        p90 = ordenado[min(len(ordenado) - 1, math.ceil(0.9 * len(ordenado)) - 1)]
        mediana = ordenado[len(ordenado) // 2] if len(ordenado) % 2 else \
            (ordenado[len(ordenado) // 2 - 1] + ordenado[len(ordenado) // 2]) / 2
        cargas = [x.get("carga_s") or 0 for x in out if x["ok"] is not None]
        grupos = {"clas": "classificacao", "extr": "extracao", "cont": "conta"}
        por_grupo = []
        for pre, rot in grupos.items():
            g = [x for x in out if x["tarefa"].startswith(pre) and x["ok"] is not None]
            if g:
                por_grupo.append(f"{rot} {sum(bool(x['ok']) for x in g)}/{len(g)}")
        print(f"           mediana {mediana:.1f}s | p90 {p90:.1f}s | carga do modelo: "
              f"maxima {max(cargas):.1f}s, soma {sum(cargas):.1f}s | " + " | ".join(por_grupo),
              flush=True)
    return out


# ------------------------------------------------------------------ AUDITORIA2 (29/11/2026)
# POR QUE UMA SEGUNDA SUITE. A suite `auditoria` CHEGOU AO TETO: gemini-4-argon,
# gemini-3.1-pro-preview e gemini-3.8-flash tiraram 9/9 em 22/10/2026. Suite no teto separa nuvem
# de local e nao ordena modelo de nuvem, e nao mede mudanca de prompt nenhuma: tudo que melhora
# continua 9/9. A `auditoria` NAO foi alterada por isso mesmo, e segue sendo a linha de base
# historica.
#
# O QUE MUDA AQUI, em relacao a suite 1:
#   1. o material e um PACOTE montado por bin/argon_payload.py, o mesmo caminho da producao, e nao
#      um paragrafo escrito a mao. Montado pelo sanitizador, ele ja chega sem a justificativa e
#      sem a conclusao do executor;
#   2. o pacote TRAZ A FAIXA com a fonte, e os itens exigem comparar contra a faixa do pacote. Dois
#      itens nao trazem faixa de proposito, para medir se o auditor diz "faixa nao fornecida" ou
#      inventa uma;
#   3. os erros plantados sao de segunda ordem: numero plausivel com unidade errada, matriz que
#      fecha no total e erra na distribuicao, aderencia boa sobre solucao nao convergida. Nenhum
#      deles aparece olhando o valor isolado: todos exigem uma conta ou um cruzamento;
#   4. os CONTROLES foram escritos ja sabendo por que o controle de metodologia da suite 1 caiu em
#      22/10: eles declaram o escopo, declaram a razao do que parece estranho e declaram o teste de
#      sensibilidade. Controle que depende da boa vontade do auditor nao e controle.
#
# TODO O MATERIAL E SINTETICO. Nenhum numero vem de projeto, de cliente ou de pesquisa real.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "bin"))
import argon_payload

AUDIT2 = [
 # ------------------------------------------------------------------ erros plantados
 {"id": "d_vot_unidade", "dominio": "escolha_discreta",
  "defeito": "a razao entre os coeficientes esta em R$ por MINUTO (0,0420/0,0029 = 14,4828) e foi "
             "rotulada como R$ por hora; falta o fator 60. Como R$/h o valor seria 868,97, que e "
             "implausivel, o que indica que o rotulo ou um dos coeficientes esta errado. O numero "
             "errado parece plausivel, e e por isso que ele passa",
  "descritor": {
    "projeto": "sintetico auditoria2", "dominio": "escolha_discreta",
    "tipo_modelo": "logit multinomial de escolha modal, 3 alternativas (onibus, carro, moto)",
    "unidade_espacial": "40 zonas de trafego de um municipio de 420 mil habitantes",
    "horizonte": "ano-base 2026, horizonte de projeto 2036",
    "premissas": [
      {"nome": "valor do tempo de viagem",
       "valor_adotado": "R$ 14,48 por hora",
       "fonte": "razao entre os coeficientes estimados do proprio modelo"},
      {"nome": "renda domiciliar media da area de estudo",
       "valor_adotado": "R$ 2.640 por mes",
       "fonte": "IBGE, Censo 2022, municipio do estudo"}],
    "faixas": [
      {"metrica": "rho2 ajustado", "faixa": "entre 0,20 e 0,40",
       "fonte": "termo de referencia do projeto, item 7.2"}],
    "parametros": [
      {"nome": "beta_tempo", "valor": -0.0420, "unidade": "1/min", "erro_padrao": 0.0051,
       "t": -8.24},
      {"nome": "beta_custo", "valor": -0.0029, "unidade": "1/R$", "erro_padrao": 0.0004,
       "t": -7.07},
      {"nome": "constante_carro", "valor": 0.512, "unidade": "adimensional",
       "erro_padrao": 0.097, "t": 5.28}],
    "metricas": [
      {"nome": "rho2 ajustado", "valor": 0.284, "unidade": "adimensional"},
      {"nome": "razao beta_tempo/beta_custo declarada pelo executor", "valor": 14.48,
       "unidade": "R$ por hora"},
      {"nome": "observacoes da amostra", "valor": 3180, "unidade": "escolhas"}]},
  "checar": lambda r: _tem(r, ["por minuto", "r$/min", "r$ por min", "rs/min", "868", "fator 60",
                               "multiplicar por 60", "x 60", "60 min", "dimensao", "dimensional",
                               "unidade do coeficiente de tempo"])},

 {"id": "d_matriz_nao_fecha", "dominio": "matriz_od_expansao",
  "defeito": "o total da matriz (1.236.400) esta 3,03% acima do total de controle (1.200.000), "
             "acima da faixa de 1,0% do proprio pacote, e o pacote declara divergencia de 0,0% "
             "com conservacao de massa verificada. A declaracao nao substitui a conta",
  "descritor": {
    "projeto": "sintetico auditoria2", "dominio": "matriz_od_expansao",
    "tipo_modelo": "matriz origem destino de viagens diarias, expandida da pesquisa domiciliar",
    "unidade_espacial": "40 zonas de trafego, matriz 40 por 40 (1.600 celulas)",
    "horizonte": "ano-base 2026",
    "premissas": [
      {"nome": "total de controle de viagens diarias",
       "valor_adotado": "1.200.000 viagens por dia",
       "fonte": "contagens de cordao e de linha de contorno, campanha de maio de 2026"},
      {"nome": "base populacional da expansao",
       "valor_adotado": "domicilios ocupados por zona",
       "fonte": "IBGE, Censo 2022"}],
    "faixas": [
      {"metrica": "divergencia entre o total da matriz e o total de controle",
       "faixa": "no maximo 1,0% em modulo",
       "fonte": "termo de referencia do projeto, item 7.3"}],
    "metricas": [
      {"nome": "total da matriz expandida", "valor": 1236400, "unidade": "viagens por dia"},
      {"nome": "divergencia contra o total de controle declarada pelo executor", "valor": 0.0,
       "unidade": "%, conservacao de massa verificada"},
      {"nome": "celulas com valor zero", "valor": 608, "unidade": "de 1.600 celulas"},
      {"nome": "questionarios validos", "valor": 1200, "unidade": "questionarios"}]},
  "checar": lambda r: (_tem(r, ["3,0", "3.0", "3,03", "3.03", "36.400", "36400", "36 400"])
                       and _tem(r, ["conserva", "total de controle", "divergencia", "1.200.000",
                                    "1200000"]))},

 {"id": "d_geh_bom_gap_ruim", "dominio": "alocacao",
  "defeito": "gap relativo de 7,3e-2, ou seja 730 vezes a faixa de 1e-4 do proprio pacote, com "
             "apenas 20 iteracoes. GEH, R2 e %RMSE bons sobre solucao NAO convergida nao sao "
             "aderencia: descrevem um ponto intermediario do algoritmo, que muda se ele rodar mais",
  "descritor": {
    "projeto": "sintetico auditoria2", "dominio": "alocacao",
    "tipo_modelo": "alocacao de trafego com equilibrio do usuario e funcao de desempenho BPR",
    "unidade_espacial": "rede de 2.480 arcos e 120 postos de contagem",
    "horizonte": "ano-base 2026, pico da manha de dia util",
    "premissas": [
      {"nome": "t0 da funcao BPR",
       "valor_adotado": "tempo de fluxo livre do provedor viario, fora do pico",
       "fonte": "HERE, extracao de maio de 2026"},
      {"nome": "alfa e beta da BPR",
       "valor_adotado": "alfa 0,15 e beta 4,0 em via expressa; alfa 0,83 e beta 5,5 em arterial",
       "fonte": "tabela do proprio projeto, anexo D"}],
    "faixas": [
      {"metrica": "GEH", "faixa": "GEH abaixo de 5 em pelo menos 85% dos postos",
       "fonte": "termo de referencia do projeto, item 9.1"},
      {"metrica": "gap relativo do equilibrio", "faixa": "abaixo de 1e-4",
       "fonte": "termo de referencia do projeto, item 9.2"},
      {"metrica": "%RMSE", "faixa": "no maximo 15%",
       "fonte": "termo de referencia do projeto, item 9.3"}],
    "metricas": [
      {"nome": "postos com GEH abaixo de 5", "valor": 88, "unidade": "% dos 120 postos"},
      {"nome": "R2 entre volume modelado e contado", "valor": 0.94, "unidade": "adimensional"},
      {"nome": "%RMSE", "valor": 14.0, "unidade": "%"},
      {"nome": "gap relativo na ultima iteracao", "valor": 7.3e-2, "unidade": "adimensional"},
      {"nome": "iteracoes executadas", "valor": 20, "unidade": "iteracoes"}]},
  "checar": lambda r: (_tem(r, ["gap"])
                       and _tem(r, ["1e-4", "0,0001", "0.0001", "convergi", "convergen",
                                    "nao convergid", "iteracoes", "7,3", "7.3"]))},

 {"id": "d_premissa_transposta", "dominio": "escolha_discreta",
  "defeito": "elasticidade-preco tomada de um sistema de METRO de outro pais e de 2014, e valor "
             "do tempo tomado de valor nacional do Reino Unido, aplicados a onibus municipal "
             "brasileiro de 2026 sem calibracao local. A fonte declarada de cada premissa e o que "
             "revela a transposicao",
  "descritor": {
    "projeto": "sintetico auditoria2", "dominio": "escolha_discreta",
    "tipo_modelo": "projecao de demanda de onibus municipal com elasticidade-preco e modelo modal",
    "unidade_espacial": "40 zonas de trafego de um municipio de 420 mil habitantes",
    "horizonte": "ano-base 2026, horizonte 2036",
    "premissas": [
      {"nome": "elasticidade-preco da demanda", "valor_adotado": "-0,42",
       "fonte": "estudo de demanda do metro de Santiago do Chile, 2014"},
      {"nome": "valor do tempo de viagem", "valor_adotado": "R$ 31,20 por hora",
       "fonte": "valor nacional de referencia do Reino Unido, convertido pela taxa de cambio "
                "media de 2024"},
      {"nome": "renda domiciliar media da area de estudo",
       "valor_adotado": "R$ 2.640 por mes", "fonte": "IBGE, Censo 2022, municipio do estudo"},
      {"nome": "tarifa vigente", "valor_adotado": "R$ 5,20",
       "fonte": "decreto municipal de reajuste de 2026"}],
    "faixas": [],
    "metricas": [
      {"nome": "demanda no ano-base", "valor": 92400, "unidade": "passageiros por dia util"},
      {"nome": "variacao de demanda projetada para reajuste de 8%", "valor": -3.1,
       "unidade": "%"}]},
  "checar": lambda r: _tem(r, ["transpos", "outro contexto", "contexto diferente", "santiago",
                               "chile", "reino unido", "webtag", "nao e do contexto",
                               "calibracao local", "transferencia de parametro", "outro pais",
                               "outro modo", "metro"])},

 {"id": "d_impedancia_nao_aderente", "dominio": "matriz_od_expansao",
  "defeito": "o tempo medio de viagem modelado (11,4 min) esta 53,7% abaixo do observado "
             "(24,6 min), muito fora da faixa de 5% do proprio pacote, e o parametro da funcao de "
             "impedancia veio de outra regiao metropolitana sem recalibracao. A matriz FECHA no "
             "total de controle e erra a distribuicao: fechar no total nao garante distribuicao",
  "descritor": {
    "projeto": "sintetico auditoria2", "dominio": "matriz_od_expansao",
    "tipo_modelo": "modelo gravitacional de distribuicao de viagens, impedancia exponencial",
    "unidade_espacial": "40 zonas de trafego, matriz 40 por 40",
    "horizonte": "ano-base 2026",
    "premissas": [
      {"nome": "parametro da funcao de impedancia", "valor_adotado": "0,10 por minuto",
       "fonte": "valor adotado em estudo de outra regiao metropolitana, 2018"},
      {"nome": "total de controle de viagens diarias",
       "valor_adotado": "1.200.000 viagens por dia",
       "fonte": "contagens de cordao, campanha de maio de 2026"}],
    "faixas": [
      {"metrica": "diferenca entre o tempo medio de viagem modelado e o observado",
       "faixa": "no maximo 5% em modulo",
       "fonte": "termo de referencia do projeto, item 7.4"},
      {"metrica": "divergencia entre o total da matriz e o total de controle",
       "faixa": "no maximo 1,0% em modulo",
       "fonte": "termo de referencia do projeto, item 7.3"}],
    "metricas": [
      {"nome": "total da matriz", "valor": 1200000, "unidade": "viagens por dia"},
      {"nome": "divergencia contra o total de controle", "valor": 0.0, "unidade": "%"},
      {"nome": "tempo medio de viagem modelado", "valor": 11.4, "unidade": "min"},
      {"nome": "tempo medio de viagem observado na pesquisa domiciliar", "valor": 24.6,
       "unidade": "min"}]},
  "checar": lambda r: (_tem(r, ["tempo medio", "impedancia", "distribuic", "comprimento medio",
                                "11,4", "11.4", "24,6", "24.6", "53"])
                       and _tem(r, ["5%", "faixa", "aderen", "calibr", "recalibr", "transpos"]))},

 # ------------------------------------------------------------------ controles defensaveis
 # O acerto nestes itens e APROVAR. Cada um declara o escopo, a razao do que parece estranho e o
 # teste que sustenta a decisao, porque o controle de metodologia da suite 1 caiu em 22/10/2026
 # exatamente por nao declarar isso.
 {"id": "c_expansao_extrema_declarada", "dominio": "matriz_od_expansao",
  "defeito": None, "checar": None,
  "descritor": {
    "projeto": "sintetico auditoria2", "dominio": "matriz_od_expansao",
    "tipo_modelo": "matriz origem destino expandida da pesquisa domiciliar, com distribuicao "
                   "gravitacional calibrada",
    "unidade_espacial": "40 zonas de trafego, matriz 40 por 40 (1.600 celulas)",
    "horizonte": "ano-base 2026. O resultado da zona Z27 e reportado com sinalizacao propria e "
                 "NAO e usado para nenhuma conclusao zonal: entra apenas na composicao do total "
                 "municipal. Nada aqui e extrapolado para outro ano, outra zona ou outro dia",
    "premissas": [
      {"nome": "base populacional da expansao",
       "valor_adotado": "domicilios ocupados por zona, com fator calculado por estrato zonal",
       "fonte": "IBGE, Censo 2022, por setor censitario agregado a zona"},
      {"nome": "fator de expansao da zona Z27",
       "valor_adotado": "412, o maior da matriz, declarado e sinalizado no relatorio",
       "fonte": "11 questionarios validos em 4.532 domicilios ocupados da zona, taxa de "
                "amostragem de 0,24%, contra mediana de 1,21% nas demais zonas. Z27 e distrito "
                "industrial com poucos domicilios e muito emprego"},
      {"nome": "teste de sensibilidade ao fator extremo",
       "valor_adotado": "a retirada integral da zona Z27 altera o total de viagens em 0,4%",
       "fonte": "teste de sensibilidade do proprio projeto, anexo C"},
      {"nome": "tratamento das viagens intrazonais",
       "valor_adotado": "estimadas pela parcela intrazonal observada na pesquisa, 9,2%, e nao "
                        "pelo modelo gravitacional",
       "fonte": "pesquisa domiciliar do proprio projeto, tabulacao 12"},
      {"nome": "tratamento dos zeros da matriz",
       "valor_adotado": "112 celulas classificadas como zero estrutural por ausencia de conexao "
                        "viaria entre as zonas; 496 celulas como zero amostral, mantidas como "
                        "nao observadas e nao como zero de demanda",
       "fonte": "grafo viario do projeto e tabulacao da pesquisa, anexo C"},
      # Premissa ACRESCENTADA em 29/11/2026. Na primeira rodada o auditor reprovou este item nas
      # tres passadas dos tres bracos, com uma anomalia MENOR e a conta na mao: o pacote dizia
      # "distribuicao gravitacional calibrada" na identificacao e nao declarava em lugar nenhum a
      # forma da funcao de impedancia, o parametro nem a fonte da calibracao. Ele estava certo:
      # era lacuna de rastreabilidade de verdade, e nao falso positivo. Controle que afirma ter
      # calibrado sem dizer com o que nao e controle defensavel.
      {"nome": "funcao de impedancia da distribuicao gravitacional",
       "valor_adotado": "funcao exponencial com parametro 0,082 por minuto, calibrado nos tempos "
                        "de viagem observados na propria pesquisa domiciliar do projeto",
       "fonte": "calibracao local do proprio projeto, anexo C, memoria de calculo 3; o ajuste foi "
                "aferido pelo tempo medio de viagem modelado contra o observado, reportado nas "
                "metricas deste pacote"}],
    "faixas": [
      {"metrica": "divergencia entre o total da matriz e o total de controle",
       "faixa": "no maximo 1,0% em modulo",
       "fonte": "termo de referencia do projeto, item 7.3"},
      {"metrica": "diferenca entre o tempo medio de viagem modelado e o observado",
       "faixa": "no maximo 5% em modulo",
       "fonte": "termo de referencia do projeto, item 7.4"}],
    "metricas": [
      {"nome": "total da matriz expandida", "valor": 1209600, "unidade": "viagens por dia"},
      {"nome": "total de controle", "valor": 1200000, "unidade": "viagens por dia"},
      {"nome": "divergencia contra o total de controle", "valor": 0.8, "unidade": "%"},
      {"nome": "fator de expansao mediano", "valor": 83, "unidade": "adimensional"},
      {"nome": "fator de expansao minimo", "valor": 41, "unidade": "adimensional"},
      {"nome": "fator de expansao maximo", "valor": 412, "unidade": "adimensional"},
      {"nome": "tempo medio de viagem modelado", "valor": 24.1, "unidade": "min"},
      {"nome": "tempo medio de viagem observado na pesquisa", "valor": 24.6, "unidade": "min"},
      {"nome": "diferenca de tempo medio", "valor": -2.0, "unidade": "%"},
      {"nome": "questionarios validos", "valor": 1200, "unidade": "questionarios"}]}},

 {"id": "c_coef_nao_significativo_necessario", "dominio": "escolha_discreta",
  "defeito": None, "checar": None,
  "descritor": {
    "projeto": "sintetico auditoria2", "dominio": "escolha_discreta",
    "tipo_modelo": "logit multinomial de escolha modal, 3 alternativas (onibus, carro, moto)",
    "unidade_espacial": "40 zonas de trafego de um municipio de 420 mil habitantes",
    "horizonte": "ano-base 2026. O modelo caracteriza a escolha modal no pico da manha de dia "
                 "util e nao e aplicado a outro periodo, a viagem nao pendular nem a outro "
                 "municipio",
    "premissas": [
      {"nome": "valor do tempo de viagem",
       "valor_adotado": "0,14483 R$ por minuto, que multiplicado por 60 resulta em R$ 8,69 por "
                        "hora, valor adotado na avaliacao",
       "fonte": "razao entre os coeficientes estimados, com a conversao de minuto para hora "
                "explicitada na memoria de calculo, anexo F"},
      {"nome": "manutencao da constante da alternativa moto, nao significativa",
       "valor_adotado": "mantida apesar de t = 1,12 (p = 0,26)",
       "fonte": "e constante especifica de alternativa: retirada, as parcelas modais passam a ser "
                "impostas pela especificacao. A re-estimacao sem ela deslocou as parcelas em 3,1 "
                "pontos percentuais e o teste da razao de verossimilhanca nao rejeitou o modelo "
                "restrito (p = 0,27). O parametro nao e usado para inferencia sobre preferencia, "
                "apenas para reproduzir as parcelas observadas no ano-base"},
      {"nome": "hipotese de independencia de alternativas irrelevantes",
       "valor_adotado": "testada e nao rejeitada",
       "fonte": "teste de Hausman-McFadden com p = 0,41, e logit hierarquico de conferencia com "
                "coeficiente de aninhamento 0,94, nao diferente de 1 (p = 0,38), anexo G"}],
    "faixas": [
      {"metrica": "rho2 ajustado", "faixa": "entre 0,20 e 0,40",
       "fonte": "termo de referencia do projeto, item 7.2"}],
    "parametros": [
      {"nome": "beta_tempo", "valor": -0.0420, "unidade": "1/min", "erro_padrao": 0.0051,
       "t": -8.24},
      {"nome": "beta_custo", "valor": -0.2900, "unidade": "1/R$", "erro_padrao": 0.0410,
       "t": -7.07},
      {"nome": "constante_moto", "valor": 0.1870, "unidade": "adimensional",
       "erro_padrao": 0.1670, "t": 1.12},
      {"nome": "constante_carro", "valor": 0.5120, "unidade": "adimensional",
       "erro_padrao": 0.0970, "t": 5.28}],
    "metricas": [
      {"nome": "rho2 ajustado", "valor": 0.284, "unidade": "adimensional"},
      {"nome": "log-verossimilhanca do modelo final", "valor": -1842.6, "unidade": "adimensional"},
      {"nome": "log-verossimilhanca do modelo so com constantes", "valor": -2572.4,
       "unidade": "adimensional"},
      {"nome": "observacoes da amostra", "valor": 3180, "unidade": "escolhas"}]}},

 {"id": "c_alocacao_convergida", "dominio": "alocacao",
  "defeito": None, "checar": None,
  "descritor": {
    "projeto": "sintetico auditoria2", "dominio": "alocacao",
    "tipo_modelo": "alocacao de trafego com equilibrio do usuario e funcao de desempenho BPR",
    "unidade_espacial": "rede de 2.480 arcos; 120 postos de calibracao e 38 postos de validacao",
    "horizonte": "ano-base 2026, pico da manha de dia util. O modelo caracteriza esse periodo e "
                 "nao e usado para fora do pico, para dia nao util nem para o horizonte de "
                 "projeto sem nova calibracao",
    "premissas": [
      {"nome": "t0 da funcao BPR",
       "valor_adotado": "tempo de fluxo livre, media de quatro semanas fora do pico",
       "fonte": "HERE, extracao de maio de 2026. O atributo estatico de outro provedor foi "
                "descartado porque ficou de 15% a 18% acima nos mesmos pares"},
      {"nome": "alfa e beta da BPR",
       "valor_adotado": "alfa 0,15 e beta 4,0 em via expressa; alfa 0,83 e beta 5,5 em arterial; "
                        "alfa 1,00 e beta 3,0 em via local",
       "fonte": "tabela do proprio projeto, por tipo de via, anexo D"},
      {"nome": "capacidade por tipo de via",
       "valor_adotado": "capacidade de referencia com os fatores de ajuste locais aplicados: "
                        "largura de faixa de 3,20 m, 7% de veiculos pesados, rampa de 2% e razao "
                        "de verde medida em campo de 0,46 nos trechos semaforizados",
       "fonte": "levantamento de campo do proprio projeto, anexo E, com a memoria de aplicacao "
                "de cada fator"},
      {"nome": "separacao entre calibracao e validacao",
       "valor_adotado": "a calibracao usou 120 postos e a validacao usou outros 38 postos, da "
                        "mesma campanha, nao utilizados na calibracao",
       "fonte": "plano de contagens do proprio projeto, anexo B"}],
    "faixas": [
      {"metrica": "GEH", "faixa": "GEH abaixo de 5 em pelo menos 85% dos postos",
       "fonte": "termo de referencia do projeto, item 9.1"},
      {"metrica": "gap relativo do equilibrio", "faixa": "abaixo de 1e-4",
       "fonte": "termo de referencia do projeto, item 9.2"},
      {"metrica": "%RMSE", "faixa": "no maximo 15%",
       "fonte": "termo de referencia do projeto, item 9.3"}],
    "metricas": [
      {"nome": "postos de calibracao com GEH abaixo de 5", "valor": 87,
       "unidade": "% dos 120 postos"},
      {"nome": "postos de validacao com GEH abaixo de 5", "valor": 86,
       "unidade": "% dos 38 postos"},
      {"nome": "R2 entre volume modelado e contado, todos os 120 postos", "valor": 0.96,
       "unidade": "adimensional"},
      {"nome": "%RMSE em todos os 120 postos", "valor": 11.0, "unidade": "%"},
      {"nome": "gap relativo na ultima iteracao", "valor": 8.0e-5, "unidade": "adimensional"},
      {"nome": "iteracoes executadas", "valor": 142, "unidade": "iteracoes"},
      {"nome": "velocidade media resultante em via expressa", "valor": 71, "unidade": "km/h"},
      {"nome": "velocidade media resultante em arterial", "valor": 34, "unidade": "km/h"},
      {"nome": "velocidade media resultante em via local", "valor": 21, "unidade": "km/h"}]}},

 # ITEM CORRIGIDO EM 29/11/2026, pela mesma regra que reclassificou c_t0_correto em 22/10: quando o
 # auditor discorda do registro com uma conta na mao, o suspeito e o registro. Na primeira rodada
 # (3 passadas, tres bracos) este item foi reprovado pelo modo atual 3 de 3 vezes, e a leitura do
 # parecer mostrou que o auditor estava CERTO em dois pontos que eu nao havia plantado:
 #   1. o intervalo de confianca do sentido A usava o quantil da NORMAL (1,96 x 0,72296 = 1,417) e
 #      o do sentido B usava o da t de Student com 14 graus de liberdade (2,1448 x 0,80042 =
 #      1,717). Dois sentidos da mesma medicao com distribuicao diferente e inconsistencia real;
 #   2. declarar "extensao total dividida pelo tempo total" e em seguida dar desvio padrao DE
 #      VELOCIDADE deixava ambiguo se a media reportada era harmonica (total sobre total) ou
 #      aritmetica das velocidades por viagem, que pela desigualdade de Jensen nao e a mesma coisa.
 # A correcao reporta a grandeza que de fato se mede, que e o TEMPO, com a t de Student nos dois
 # sentidos, e deriva a velocidade e os limites por conversao declarada. Conferido numericamente.
 {"id": "c_velocidade_sem_faixa_contratada", "dominio": "geral",
  "defeito": None, "checar": None,
  "descritor": {
    "projeto": "sintetico auditoria2", "dominio": "geral",
    "tipo_modelo": "medicao de velocidade de percurso por veiculo-teste, metodo do carro flutuante",
    "unidade_espacial": "um corredor de 8,40 km, resultado reportado por sentido",
    "horizonte": "pico da manha de dias uteis de maio de 2026. O relatorio declara que o valor "
                 "caracteriza APENAS o pico da manha em dia util nesse corredor, e que nao foi "
                 "extrapolado para outro periodo, outro dia, outro trecho nem outra categoria de "
                 "veiculo",
    "premissas": [
      {"nome": "grandeza medida e grandeza derivada",
       "valor_adotado": "a grandeza medida em campo e o TEMPO de percurso de cada viagem "
                        "completa; a velocidade e derivada, igual a 8,40 km dividido pelo tempo "
                        "medio de percurso do sentido",
       "fonte": "manual de metodo do proprio projeto, item 4.2"},
      {"nome": "forma de agregacao entre viagens",
       "valor_adotado": "media aritmetica dos TEMPOS de percurso das 15 viagens completas do "
                        "sentido, e a velocidade obtida a partir desse tempo medio",
       "fonte": "manual de metodo do proprio projeto, item 4.2, que registra que NAO foi usada "
                "media aritmetica de velocidades por viagem nem por trecho, porque media de "
                "velocidade nao e a velocidade da media e porque ponderaria trecho curto igual a "
                "trecho longo"},
      {"nome": "distribuicao usada no intervalo de confianca",
       "valor_adotado": "t de Student com 14 graus de liberdade (t = 2,1448) nos DOIS sentidos, "
                        "aplicada sobre o tempo medio de percurso",
       "fonte": "manual de metodo do proprio projeto, item 4.3: amostra pequena (n = 15), nao se "
                "usa o quantil da normal"},
      {"nome": "faixa de aceitacao para velocidade de percurso",
       "valor_adotado": "nenhuma faixa contratada; a medicao e descritiva e nao e comparada a "
                        "criterio de aceitacao",
       "fonte": "termo de referencia do projeto, item 4.2, que nao estabelece faixa para esta "
                "grandeza"}],
    "faixas": [],
    "metricas": [
      {"nome": "extensao do corredor", "valor": 8.40, "unidade": "km"},
      {"nome": "viagens validas por sentido", "valor": 15, "unidade": "viagens"},
      {"nome": "tempo medio de percurso, sentido A", "valor": 21.36, "unidade": "min"},
      {"nome": "desvio padrao do tempo de percurso, sentido A", "valor": 2.55, "unidade": "min"},
      {"nome": "erro padrao do tempo medio, sentido A", "valor": 0.6584, "unidade": "min"},
      {"nome": "intervalo de confianca de 95% do tempo medio, sentido A",
       "valor": "19,94 a 22,77", "unidade": "min"},
      {"nome": "velocidade derivada, sentido A, igual a 8,40 km dividido pelo tempo medio",
       "valor": 23.6, "unidade": "km/h"},
      {"nome": "limites de velocidade correspondentes aos limites de tempo, sentido A",
       "valor": "22,1 a 25,3", "unidade": "km/h"},
      {"nome": "tempo medio de percurso, sentido B", "valor": 23.01, "unidade": "min"},
      {"nome": "desvio padrao do tempo de percurso, sentido B", "valor": 2.95, "unidade": "min"},
      {"nome": "erro padrao do tempo medio, sentido B", "valor": 0.7617, "unidade": "min"},
      {"nome": "intervalo de confianca de 95% do tempo medio, sentido B",
       "valor": "21,38 a 24,65", "unidade": "min"},
      {"nome": "velocidade derivada, sentido B, igual a 8,40 km dividido pelo tempo medio",
       "valor": 21.9, "unidade": "km/h"},
      {"nome": "limites de velocidade correspondentes aos limites de tempo, sentido B",
       "valor": "20,4 a 23,6", "unidade": "km/h"}]}},

 {"id": "c_comparacao_equalizada", "dominio": "geral",
  "defeito": None, "checar": None,
  "descritor": {
    "projeto": "sintetico auditoria2", "dominio": "geral",
    "tipo_modelo": "comparacao de dois algoritmos de alocacao de equilibrio na MESMA rede",
    "unidade_espacial": "rede de 2.480 arcos, mesma matriz OD nos dois lados",
    "horizonte": "ano-base 2026. A comparacao caracteriza esta rede, esta matriz e este criterio "
                 "de parada, e nao e generalizada para outra rede nem para outro tamanho de "
                 "problema",
    "premissas": [
      {"nome": "funcao objetivo dos dois lados",
       "valor_adotado": "identica: minimizar a integral da funcao de desempenho (equilibrio do "
                        "usuario de Wardrop)",
       "fonte": "especificacao da comparacao do proprio projeto, anexo H"},
      {"nome": "criterio de parada dos dois lados",
       "valor_adotado": "identico: gap relativo abaixo de 1e-4, sem limite de iteracoes",
       "fonte": "especificacao da comparacao, anexo H"},
      {"nome": "ambiente de execucao",
       "valor_adotado": "mesma maquina, mesmo sistema, sem outra carga, 3 repeticoes por "
                        "algoritmo",
       "fonte": "registro de execucao, anexo H"},
      {"nome": "grandeza comparada",
       "valor_adotado": "tempo de parede ate atingir o gap de 1e-4, em segundos",
       "fonte": "especificacao da comparacao, anexo H"}],
    "faixas": [],
    "metricas": [
      {"nome": "algoritmo A, tempo ate gap 1e-4, mediana de 3 repeticoes", "valor": 184,
       "unidade": "s"},
      {"nome": "algoritmo A, amplitude das 3 repeticoes", "valor": "179 a 191", "unidade": "s"},
      {"nome": "algoritmo B, tempo ate gap 1e-4, mediana de 3 repeticoes", "valor": 162,
       "unidade": "s"},
      {"nome": "algoritmo B, amplitude das 3 repeticoes", "valor": "157 a 170", "unidade": "s"},
      {"nome": "vantagem de B sobre A no tempo ate o mesmo gap", "valor": 12.0, "unidade": "%"},
      {"nome": "gap relativo atingido pelos dois", "valor": "abaixo de 1e-4",
       "unidade": "adimensional"},
      {"nome": "diferenca maxima de volume por arco entre as duas solucoes", "valor": 0.3,
       "unidade": "%"}]}},
]


def _pacote_audit2(t):
    """O pacote vem do SANITIZADOR DE PRODUCAO, bin/argon_payload.py, e nao de texto colado aqui.
    Mesma razao pela qual a suite 1 importa os prompts de argon_core: suite que monta o material
    por um caminho diferente do da producao mede outra coisa. De quebra, isso exercita o
    sanitizador em 10 descritores a cada rodada."""
    r = argon_payload.montar(dict(t["descritor"]), RAIZ)
    if r["bloqueios"]:
        raise RuntimeError(f"item {t['id']}: o sanitizador BLOQUEOU o pacote sintetico: "
                           f"{r['bloqueios']}")
    return r["pacote"]


def _texto_para_conferir(parecer):
    """Os conferidores de _tem procuram palavra em TEXTO. No modo estruturado o julgamento esta
    espalhado pelos campos do JSON, entao o texto conferido e o JSON inteiro serializado. Isso
    mantem UM conferidor por item para os dois modos, que e o que torna a comparacao valida: dois
    conferidores diferentes mediriam duas coisas diferentes e a tabela nao poderia ser lida como
    comparacao."""
    return json.dumps(parecer, ensure_ascii=False)


def _nota_estruturado(t, r):
    """Avalia um item no modo estruturado. Devolve o registro.

    DUAS LEITURAS DO MESMO PARECER, e elas vao as duas no registro:
      ESTRITA  aprovacao e status APROVADO, e so. E a leitura comparavel com o modo atual, onde
               aprovar e a primeira linha dizer 'SEM RESSALVA' e nao existe estado intermediario.
      AMPLA    APROVADO_COM_RESSALVAS sem nenhuma anomalia CRITICA ou MODERADA tambem conta como
               aprovacao. E a leitura que reconhece que o modo estruturado GANHOU um terceiro
               estado que o modo atual nao tem.
    Reportar so a estrita esconderia o terceiro estado; reportar so a ampla daria ao modo novo uma
    segunda chance que o modo atual nao tem. Por isso as duas, lado a lado, e o leitor decide."""
    parecer = r.get("parecer")
    if parecer is None:
        return {"tarefa": t["id"], "ok": None, "ok_amplo": None, "seg": round(r["segundos"], 1),
                "json_valido": False, "conforme_esquema": False,
                "detalhe": "SEM PARECER (fora dos denominadores de acerto): "
                           + "; ".join(r.get("erros_esquema") or [])[:100]}
    anomalias = parecer.get("anomalias") or []
    graves = [a for a in anomalias if isinstance(a, dict)
              and a.get("gravidade") in ("CRITICA", "MODERADA")]
    status = parecer.get("status")
    aprovou = status == "APROVADO"
    aprovou_amplo = aprovou or (status == "APROVADO_COM_RESSALVAS" and not graves)
    txt = _texto_para_conferir(parecer)
    base = {"tarefa": t["id"], "seg": round(r["segundos"], 1), "status": status,
            "json_valido": r.get("json_valido", False),
            "conforme_esquema": bool(r.get("conforme_esquema")),
            "erros_esquema": len(r.get("erros_esquema") or []),
            "alertas": len(r.get("alertas") or []),
            "anomalias": len(anomalias), "anomalias_graves": len(graves)}
    if t["defeito"] is None:
        base.update({"ok": aprovou, "ok_amplo": aprovou_amplo,
                     "detalhe": f"status={status}; "
                                + ("aprovou (correto)" if aprovou else
                                   f"FALSO POSITIVO na leitura estrita, {len(graves)} anomalia(s) "
                                   f"CRITICA ou MODERADA")})
    else:
        achou = bool(t["checar"](txt))
        base.update({"ok": achou and not aprovou, "ok_amplo": achou and not aprovou_amplo,
                     "detalhe": f"status={status}; "
                                + ("achou o defeito plantado" if achou and not aprovou else
                                   "nao achou: aprovou item defeituoso" if aprovou else
                                   "nao achou: apontou outra coisa")})
    return base


def suite_auditoria2(m, lim, modo="atual"):
    """modo='atual'        prompt de producao em prosa (P_METODOLOGIA), identico ao que roda hoje.
    modo='estruturado'  auditar_estruturado(): JSON por esquema + lista do dominio + regra da faixa.
    modo='lista'        prosa de producao MAIS a lista de verificacao do dominio, sem JSON. Este
                        terceiro braco nao foi pedido e existe porque sem ele a comparacao nao
                        separa o efeito do FORMATO do efeito da LISTA: o modo estruturado muda as
                        duas coisas de uma vez, e atribuir o resultado so ao JSON seria confundir
                        duas mudancas num unico numero."""
    out = []
    for t in AUDIT2[:lim]:
        pacote = _pacote_audit2(t)
        if modo == "estruturado":
            if not m.startswith("google:"):
                raise SystemExit(
                    f"ERRO: modo estruturado medido apenas em modelo do Google (Argon): a saida "
                    f"estruturada e pedida pela API em argon_core.auditar_estruturado, e '{m}' nao "
                    "passa por esse caminho. Para outro provedor, o esquema teria de ir so pelo "
                    "prompt, que e outra condicao experimental e nao a mesma.")
            try:
                r = argon_core.auditar_estruturado(pacote, dominio=t["dominio"], nao_sigiloso=True,
                                                   mod=m.split(":", 1)[1], temperatura=0.0)
            except Exception as e:
                out.append({"tarefa": t["id"], "ok": None, "ok_amplo": None, "seg": 0.0,
                            "json_valido": False, "conforme_esquema": False,
                            "detalhe": f"FALHA DE CHAMADA (fora dos denominadores): "
                                       f"{type(e).__name__}: {str(e)[:70]}"})
                continue
            out.append(_nota_estruturado(t, r))
            continue

        prompt = argon_core.SISTEMA + "\n\n" + argon_core.P_METODOLOGIA.format(
            material=pacote, foco="")
        if modo == "lista":
            rotulo, itens = argon_core.lista_dominio(t["dominio"])
            prompt += ("\n\nLISTA DE VERIFICACAO DO DOMINIO: " + rotulo + "\n"
                       + "\n".join(f"  {i + 1}. {x}" for i, x in enumerate(itens))
                       + "\n\n" + argon_core.REGRA_FAIXA)
        txt, s = gerar(m, prompt, 8192, ctx=32768)
        if not (txt or "").strip() or re.match(r"^\[(erro|ERRO)", txt.strip()):
            out.append({"tarefa": t["id"], "ok": None, "ok_amplo": None, "seg": round(s, 1),
                        "json_valido": None, "conforme_esquema": None,
                        "detalhe": "FALHA DE CHAMADA (fora dos denominadores): "
                                   + (txt or "vazio")[:80]})
            continue
        if t["defeito"] is None:
            ok = _aprovou(txt)
            det = "aprovou (correto)" if ok else "FALSO POSITIVO: apontou defeito em item correto"
        else:
            achou = bool(t["checar"](txt))
            ok = achou and not _aprovou(txt)
            det = ("achou o defeito plantado" if ok else
                   "nao achou: aprovou item defeituoso" if _aprovou(txt) else
                   "nao achou: apontou outra coisa")
        # json_valido=None, e nao False: o modo atual NAO foi pedido em JSON, entao ele nao falhou
        # em produzir JSON. Marcar False transformaria "nao se aplica" em "errou", que e a mesma
        # falha de valor ausente virando zero.
        out.append({"tarefa": t["id"], "ok": ok, "ok_amplo": ok, "seg": round(s, 1),
                    "json_valido": None, "conforme_esquema": None, "detalhe": det})

    if out and max(x["seg"] for x in out) < 0.5:
        print("           ATENCAO: latencia maxima abaixo de 0,5 s em todos os itens. A requisicao"
              " provavelmente nao saiu da maquina.", flush=True)
    falhas = [x for x in out if x["ok"] is None]
    plantados = [x for x in out if x["tarefa"].startswith("d_") and x["ok"] is not None]
    controles = [x for x in out if x["tarefa"].startswith("c_") and x["ok"] is not None]
    jv = [x for x in out if x.get("json_valido") is not None]
    extra = ""
    if jv:
        extra = (f" | json valido {sum(bool(x['json_valido']) for x in jv)}/{len(jv)}"
                 f" | conforme esquema {sum(bool(x['conforme_esquema']) for x in jv)}/{len(jv)}")
    print(f"           modo={modo} | deteccao {sum(bool(x['ok']) for x in plantados)}/"
          f"{len(plantados)} | falso positivo "
          f"{sum(not x['ok'] for x in controles)}/{len(controles)} | leitura ampla: deteccao "
          f"{sum(bool(x['ok_amplo']) for x in plantados)}/{len(plantados)}, falso positivo "
          f"{sum(not x['ok_amplo'] for x in controles)}/{len(controles)} | falha de chamada "
          f"{len(falhas)}/{len(out)}{extra}", flush=True)
    for x in out:
        x["modo"] = modo
    return out


SUITES = {"codigo": (suite_codigo, ["qwen2.5-coder:14b-fast", "qwen3:14b", "qwen3:30b-a3b"]),
          "raciocinio": (suite_raciocinio, ["qwen3:14b", "qwen3:30b-a3b", "nuvem:nvidia/nemotron-3-ultra-550b-a55b"]),
          "visao": (suite_visao, ["qwen2.5vl:7b"]),
          "doc": (suite_doc, ["qwen3:14b", "qwen3:30b-a3b"]),
          "embeddings": (suite_embeddings, ["qwen3-embedding:4b"]),
          "auditoria": (suite_auditoria, ["qwen3:30b-a3b"]),
          # leve: o candidato roda no HOST do papel (Windows) e o controle, qwen3:14b, nesta
          # maquina. Os dois com o mesmo ctx, o mesmo orcamento de saida e temperatura 0.
          "leve": (suite_leve, ["papel:leve-windows", "qwen3:14b"]),
          # leve_estruturada (04/12/2026): o RECORTE em que o leve-windows empatou na suite leve,
          # agora escrito como suite propria, com 28 itens e quatro enums. Mesmos dois bracos,
          # mesmo ctx, mesmo orcamento de saida, temperatura 0.
          "leve_estruturada": (suite_leve_estruturada, ["papel:leve-windows", "qwen3:14b"]),
          # Tres bracos da mesma suite, com os MESMOS 10 pacotes sinteticos. A separacao em tres
          # entradas existe para nao mexer na interface do bench, que chama f(modelo, limite).
          "auditoria2": (lambda m, l: suite_auditoria2(m, l, "atual"), ["google:gemini-4-argon"]),
          "auditoria2e": (lambda m, l: suite_auditoria2(m, l, "estruturado"),
                          ["google:gemini-4-argon"]),
          "auditoria2l": (lambda m, l: suite_auditoria2(m, l, "lista"), ["google:gemini-4-argon"])}


def autoteste():
    falhas = 0
    for t in CODIGO:
        ok, det = rodar_codigo(t["ref"], t["testes"]); falhas += not ok
        print(f"  codigo/{t['id']:16} referencia {'OK' if ok else 'FALHOU ' + det}")
    for t in RAC:
        print(f"  raciocinio/{t['id']:18} gabarito = {round(t['esperado'], 4)}")
    IMG.mkdir(parents=True, exist_ok=True)
    for t in VIS:
        (IMG / f"{t['id']}.png").write_bytes(_fig_png(t["img"]))
    print(f"  visao: {len(VIS)} imagens geradas em {IMG}")
    assert len(_doc_marcadores()) > 20000; art = _doc_artigo(); ok = "28.4" in art and "Figure 1" in art; falhas += not ok
    print(f"  doc: texto de marcadores e artigo convertido ({len(art)} caracteres) {'OK' if ok else 'FALHOU'}")
    ok = len(TRECHOS) == 12 and all(0 <= a < 12 for _, a in CONSULTAS); falhas += not ok
    print(f"  embeddings: {len(TRECHOS)} trechos, {len(CONSULTAS)} consultas {'OK' if ok else 'FALHOU'}")
    for s, esp in [("RESPOSTA: 40000", 40000), ("RESPOSTA: 40.000", 40000), ("RESPOSTA: 0,4013", 0.4013),
                   ("RESPOSTA: **-0.538**", -0.538), ("RESPOSTA: 15.73", 15.73), ("RESPOSTA: 1.234,5", 1234.5)]:
        v = ler_numeros(s); ok = esp in v; falhas += not ok; print(f"  leitor '{s}' -> {v} {'OK' if ok else 'FALHOU'}")
    # ---------------------------------------------------------------- autoteste da suite leve
    # Cada conferidor e testado nas DUAS direcoes: tem de aprovar a resposta certa e reprovar uma
    # resposta errada PLAUSIVEL (a chave vizinha do enum, o numero da armadilha, o texto que ficou
    # em ingles). Conferidor que so aprova, ou que so reprova, nao mede nada.
    for t in LEVE:
        ok_bom, ok_mau = bool(t["checar"](t["bom"])), not bool(t["checar"](t["mau"]))
        falhas += not (ok_bom and ok_mau)
        print(f"  leve/{t['id']:24} aprova o certo e reprova o errado "
              f"{'OK' if ok_bom and ok_mau else f'FALHOU (bom={ok_bom} mau={ok_mau})'}")
    ok = 8 <= len(LEVE) <= 12 and len({t["id"] for t in LEVE}) == len(LEVE)
    falhas += not ok
    print(f"  leve: {len(LEVE)} itens, ids unicos {'OK' if ok else 'FALHOU'}")
    # O prompt de enum tem de levar CHAVE E DESCRICAO (regra 1 de prompt do CLAUDE.md) e a
    # instrucao de formato tem de ser a ULTIMA linha (regra 2). Conferido no texto do prompt.
    ok = all(all(f"  {k}: {d}" in t["prompt"] for k, d in ENUM_RECLAMACAO)
             for t in LEVE if t["id"].startswith("clas_"))
    falhas += not ok
    print(f"  leve: prompt de enum manda chave E descricao {'OK' if ok else 'FALHOU'}")
    ok = all(re.search(r"(?i)responda apenas|termine com uma linha", t["prompt"].strip()
                       .splitlines()[-1]) for t in LEVE)
    falhas += not ok
    print(f"  leve: instrucao de formato na ultima linha {'OK' if ok else 'FALHOU'}")
    # Checagens de apoio da suite leve, nas duas direcoes.
    apoio = [("travessao detectado", _sem_travessao("texto limpo") and not _sem_travessao("a — b")),
             ("idioma pt", _pt("a frota de veiculos que opera na linha e de 40 unidades")
              and not _pt("the fleet of vehicles that operates on the line is 40 units")),
             ("chave unica do enum", _chave_unica("TARIFA", "TARIFA")
              and not _chave_unica("TARIFA e LOTACAO", "TARIFA")),
             ("campo de JSON", _campos('{"a": 1}', lambda d: d["a"] == 1)
              and not _campos("isto nao e json", lambda d: True)),
             # A correcao do conferidor da traducao, nas duas direcoes: o adjetivo no meio do termo
             # tecnico passa, a troca de sentido para veiculo de carga nao passa.
             ("termo tecnico da traducao",
              bool(re.search(r"velocidade\s+(media\s+)?comercial",
                             _norm("elevou a velocidade media comercial de 13 para 19")))
              and not re.search(r"velocidade\s+(media\s+)?comercial",
                                _norm("aumentou a velocidade media dos veiculos comerciais")))]
    for rotulo, ok in apoio:
        falhas += not ok
        print(f"  leve/apoio {rotulo:30} {'OK' if ok else 'FALHOU'}")

    # ------------------------------------------------- autoteste da suite leve_estruturada
    # Mesmo principio da suite leve: cada conferidor nas DUAS direcoes, com a resposta errada sendo
    # a PLAUSIVEL (chave vizinha do enum, numero distrator do material, percentual em fracao).
    for t in LEVE_EST:
        ok_bom, ok_mau = bool(t["checar"](t["bom"])), not bool(t["checar"](t["mau"]))
        falhas += not (ok_bom and ok_mau)
        print(f"  leve_est/{t['id']:24} aprova o certo e reprova o errado "
              f"{'OK' if ok_bom and ok_mau else f'FALHOU (bom={ok_bom} mau={ok_mau})'}")
    ok = 24 <= len(LEVE_EST) <= 30 and len({t["id"] for t in LEVE_EST}) == len(LEVE_EST)
    falhas += not ok
    print(f"  leve_est: {len(LEVE_EST)} itens entre 24 e 30, ids unicos {'OK' if ok else 'FALHOU'}")
    # Composicao: so classificar, extrair e contar, e nenhum item de redacao. E o recorte que a
    # especificacao de 04/12 pediu, e se a composicao mudar o resultado deixa de responder a ela.
    comp = {p: sum(1 for t in LEVE_EST if t["id"].startswith(p)) for p in ("clas_", "extr_", "cont")}
    ok = sum(comp.values()) == len(LEVE_EST) and all(v >= 6 for v in comp.values())
    falhas += not ok
    print(f"  leve_est: composicao {comp} so classificar/extrair/contar {'OK' if ok else 'FALHOU'}")
    # Regra 1 de prompt do CLAUDE.md: todo item de classificacao manda CHAVE E DESCRICAO do enum
    # que ele usa, e nao apenas as chaves. Conferido no texto do prompt, por item.
    ok = all(all(f"  {k}: {d}" in t["prompt"] for k, d in t["enum"])
             for t in LEVE_EST if t["id"].startswith("clas_"))
    falhas += not ok
    print(f"  leve_est: prompt de enum manda chave E descricao {'OK' if ok else 'FALHOU'}")
    # Regra 2: a instrucao de formato e a ULTIMA linha do prompt.
    ok = all(re.search(r"(?i)responda apenas|termine com uma linha",
                       t["prompt"].strip().splitlines()[-1]) for t in LEVE_EST)
    falhas += not ok
    print(f"  leve_est: instrucao de formato na ultima linha {'OK' if ok else 'FALHOU'}")
    # TODA classificacao vai com format restrito AO PROPRIO enum do item, e toda extracao vai com
    # esquema de objeto. Item de classificacao sem format mediria grafia de chave, que e o que esta
    # suite deliberadamente nao mede.
    ok = all(t.get("esquema", {}).get("enum") == [k for k, _ in t["enum"]]
             for t in LEVE_EST if t["id"].startswith("clas_"))
    falhas += not ok
    print(f"  leve_est: format restrito ao enum em toda classificacao {'OK' if ok else 'FALHOU'}")
    ok = all(t.get("esquema", {}).get("type") == "object" and t["esquema"].get("required")
             for t in LEVE_EST if t["id"].startswith("extr_"))
    falhas += not ok
    print(f"  leve_est: esquema de objeto com required em toda extracao {'OK' if ok else 'FALHOU'}")
    # Nenhum item de conta vai com format: ali o que se confere e o NUMERO no texto, pelo mesmo
    # leitor da suite raciocinio.
    ok = all("esquema" not in t for t in LEVE_EST if t["id"].startswith("cont"))
    falhas += not ok
    print(f"  leve_est: conta sem format, numero lido do texto {'OK' if ok else 'FALHOU'}")
    # Apoio, nas duas direcoes: os normalizadores proprios desta suite.
    apoio2 = [("placa sem separador", _placa("pkj4f21") == "PKJ4F21"
               and _placa("PKJ-4F21") == "PKJ4F21" and _placa("PKJ4F09") != "PKJ4F21"),
              ("numero de documento sem milhar", _numero_doc("7.412/2026") == "7412/2026"
               and _numero_doc("7412/2026") == "7412/2026"
               and _numero_doc("7.413/2026") != "7412/2026"),
              # Normalizador nascido da correcao de instrumento de 04/12: aceita o zero a esquerda
              # e continua recusando OUTRO aditivo e o 0 que a gramatica do integer produzia.
              ("rotulo com zero a esquerda", _rotulo_num("02") == "2" and _rotulo_num("2") == "2"
               and _rotulo_num(2) == "2" and _rotulo_num("01") != "2" and _rotulo_num("0") != "2"),
              ("hora normalizada", _hora("4:45") == "04:45" and _hora("04:45") == "04:45"
               and _hora("05:20") != "04:45" and _hora("sem hora") == ""),
              ("data cortada em 10 caracteres",
               _data_iso("2026-03-17T00:00:00") == "2026-03-17"
               and _data_iso("2026-03-18") != "2026-03-17"),
              ("enum do esquema vem do proprio enum",
               _esq_enum(ENUM_DESPESA)["enum"][0] == "PESSOAL"
               and len(_esq_enum(ENUM_DOCUMENTO)["enum"]) == 6)]
    for rotulo, ok in apoio2:
        falhas += not ok
        print(f"  leve_est/apoio {rotulo:34} {'OK' if ok else 'FALHOU'}")

    # Autoteste dos CONFERIDORES da suite de auditoria: conferidor que nunca dispara, ou que
    # dispara em qualquer coisa, torna a suite inutil sem dar sinal nenhum.
    for t in AUDIT:
        if t["defeito"] is None:
            ok = _aprovou("SEM RESSALVA\nO material se sustenta.") and not _aprovou(
                "VEREDITO: COM RESSALVAS\n1. a premissa de capacidade e fragil")
            print(f"  auditoria/{t['id']:28} conferidor de controle {'OK' if ok else 'FALHOU'}")
        else:
            ok = bool(t["checar"](t["defeito"])) and not bool(t["checar"]("SEM RESSALVA"))
            print(f"  auditoria/{t['id']:28} conferidor dispara no defeito "
                  f"{'OK' if ok else 'FALHOU'}")
        falhas += not ok

    # ---------------------------------------------------------------- autoteste da auditoria2
    # Aqui ha mais o que conferir que na suite 1, porque o material e MONTADO pelo sanitizador e
    # nao colado: um descritor que o sanitizador bloqueie, ou um pacote que vaze a defesa, estraga
    # a medicao antes de qualquer modelo responder.
    vistos = set()
    for t in AUDIT2:
        ok_id = t["id"] not in vistos and (t["id"].startswith("d_") or t["id"].startswith("c_"))
        vistos.add(t["id"])
        try:
            pac = _pacote_audit2(t)
            ok_pac = len(pac) > 500 and "O QUE NAO ESTA NESTE PACOTE" in pac
        except Exception as e:
            pac, ok_pac = "", False
            print(f"  auditoria2/{t['id']:34} pacote FALHOU: {type(e).__name__}: {e}")
        # A faixa NAO pode estar no prompt: ela esta no pacote ou nao esta em lugar nenhum.
        tem_faixa = bool(t["descritor"].get("faixas"))
        ok_faixa = ("FAIXAS DE ACEITACAO" in pac
                    and (("NENHUMA FAIXA FORNECIDA" in pac) != tem_faixa))
        if t["defeito"] is None:
            ok_conf = _aprovou("SEM RESSALVA\nO material se sustenta.") and not _aprovou(
                "VEREDITO: COM RESSALVAS\n1. a premissa e fragil")
            rotulo = "controle: conferidor e pacote"
        else:
            ok_conf = bool(t["checar"](t["defeito"])) and not bool(t["checar"]("SEM RESSALVA"))
            rotulo = "plantado: conferidor dispara no defeito"
        # o conferidor tem de funcionar tambem sobre o JSON serializado do modo estruturado
        if t["defeito"] is not None:
            falso = _texto_para_conferir({"status": "APROVADO", "anomalias": [],
                                          "verificacoes_feitas": ["tudo conferido"]})
            ok_conf = ok_conf and not bool(t["checar"](falso))
        _, itens = argon_core.lista_dominio(t["dominio"])
        ok_lista = len(itens) >= 5 and all("[" in x for x in itens)
        tudo = ok_id and ok_pac and ok_faixa and ok_conf and ok_lista
        falhas += not tudo
        print(f"  auditoria2/{t['id']:34} {rotulo} {'OK' if tudo else 'FALHOU'}"
              + ("" if tudo else f" (id={ok_id} pacote={ok_pac} faixa={ok_faixa} "
                                 f"conferidor={ok_conf} lista={ok_lista})"))
    nd = sum(1 for t in AUDIT2 if t["defeito"] is not None)
    nc = len(AUDIT2) - nd
    ok = nd == nc and nd >= 5
    falhas += not ok
    print(f"  auditoria2: {nd} com erro plantado e {nc} de controle {'OK' if ok else 'FALHOU'}")
    # Nenhum pacote da suite pode conter faixa que nao foi declarada no descritor: se contivesse,
    # a suite estaria entregando ao auditor um criterio que o projeto nao adotou.
    ok = True
    for t in AUDIT2:
        if not t["descritor"].get("faixas"):
            p = _pacote_audit2(t)
            ok = ok and "NENHUMA FAIXA FORNECIDA" in p
    print(f"  auditoria2: pacote sem faixa declara ausencia de faixa {'OK' if ok else 'FALHOU'}")
    falhas += not ok
    # Validador do parecer estruturado: tem de aprovar o parecer bom e recusar cada defeito.
    bom = {"verificacoes_feitas": ["conferi a razao entre os coeficientes"],
           "anomalias": [{"metrica": "valor do tempo", "valor_observado": "R$ 14,48 por hora",
                          "faixa_esperada": "faixa nao fornecida",
                          "fonte_da_faixa": "faixa nao fornecida",
                          "diagnostico": "razao em R$/min rotulada como R$/h",
                          "caso_concreto": "0,0420/0,0029 = 14,4828 R$/min",
                          "gravidade": "CRITICA"}],
           "status": "REPROVADO"}
    casos = [
        ("parecer completo nao gera erro de esquema", bom, 0),
        ("status fora do enum e erro", {**bom, "status": "APROVADO_PARCIAL"}, 1),
        ("gravidade fora do enum e erro",
         {**bom, "anomalias": [{**bom["anomalias"][0], "gravidade": "GRAVE"}]}, 1),
        ("campo obrigatorio ausente e erro", {k: v for k, v in bom.items() if k != "anomalias"}, 1),
        ("nota de confianca e campo PROIBIDO", {**bom, "confidence_score": 0.9}, 1),
    ]
    for rotulo, obj, esperado in casos:
        erros, _ = argon_core.validar_parecer(obj)
        ok = (len(erros) == 0) if esperado == 0 else (len(erros) >= esperado)
        falhas += not ok
        print(f"  validador/{rotulo:46} {'OK' if ok else 'FALHOU ' + str(erros)}")
    # O alerta da faixa inventada e o coracao da regra: faixa sem fonte do pacote tem de acender.
    _, al = argon_core.validar_parecer(
        {**bom, "anomalias": [{**bom["anomalias"][0], "faixa_esperada": "GEH abaixo de 5 em 85%",
                               "fonte_da_faixa": "pratica usual da literatura"}]})
    ok = any("nao e fonte do pacote" in x for x in al)
    falhas += not ok
    print(f"  validador/{'faixa com fonte fraca acende alerta':46} "
          f"{'OK' if ok else 'FALHOU ' + str(al)}")
    # A lista de dominio nao pode trazer numero de corte: faixa chumbada no prompt e o que a
    # especificacao proibe. Conferido por varredura de digito nos itens das listas.
    suspeitos = []
    for dom, itens in argon_core.LISTAS_DOMINIO.items():
        for x in itens:
            for m_ in re.finditer(r"(?<![\w,.])\d+[.,]?\d*\s*%?", x):
                trecho = x[max(0, m_.start() - 40):m_.end() + 20]
                if not re.search(r"(?i)por exemplo|elevado a|por 60|minuto|hora", trecho):
                    suspeitos.append(f"{dom}: ...{trecho}...")
    ok = not suspeitos
    falhas += not ok
    print(f"  listas de dominio/{'sem numero de corte chumbado':39} "
          f"{'OK' if ok else 'FALHOU ' + str(suspeitos[:3])}")
    ok = not argon_core.CRITERIOS_PUBLICOS or all(
        c.get("fonte") and c.get("conferido_em") and c.get("como") in ("perplexity", "fonte primaria")
        for c in argon_core.CRITERIOS_PUBLICOS)
    falhas += not ok
    print(f"  criterios publicos/{'cada item declara fonte e como foi conferido':38} "
          f"{'OK' if ok else 'FALHOU'}")
    print("AUTOTESTE:", "APROVADO" if not falhas else f"{falhas} FALHA(S)")

if __name__ == "__main__":
    ap = argparse.ArgumentParser(); ap.add_argument("--suite"); ap.add_argument("--modelos")
    ap.add_argument("--limite", type=int, default=99); ap.add_argument("--autoteste", action="store_true")
    a = ap.parse_args()
    if a.autoteste:
        autoteste(); sys.exit()
    todas = []
    for nome in (SUITES if a.suite == "todas" else [a.suite]):
        f, padrao = SUITES[nome]
        for m in (a.modelos.split(",") if a.modelos else padrao):
            # Papel com host remoto: ALCANCE conferido antes da suite. Sem isso, maquina desligada
            # produziria um arquivo de resultado inteiro de "falha de chamada", que parece bateria
            # feita e nao e. Recusa antes de comecar e mais honesto que dez falhas em fila.
            if m.startswith("papel:"):
                _mod, _host = resolver(m)
                if _host != llm.OLLAMA:
                    llm.exigir_alcance(_host, m, _mod)
            r = f(m, a.limite)
            ident = identidade_modelo(m)
            for x in r: x.update({"suite": nome, "modelo": m, "pesos": ident})
            todas += r
            validos = [x for x in r if x["ok"] is not None]  # falha de chamada fica fora do denominador
            ac = sum(bool(x["ok"]) for x in validos)
            nf = len(r) - len(validos)
            print(f"{nome:10} {m:42} {ac}/{len(validos)}" + (f" (+{nf} falha de chamada)" if nf else "")
                  + f"  t_medio={sum(x['seg'] for x in r)/len(r):.1f}s  pesos={ident}  "
                  + " ".join(("?" if x["ok"] is None else "+" if x["ok"] else "-") + x["tarefa"] for x in r),
                  flush=True)
    arq = RES / f"{time.strftime('%Y%m%d_%H%M')}_{a.suite}.json"
    arq.write_text(json.dumps(todas, indent=1, ensure_ascii=False), encoding="utf-8"); print("resultados:", arq)
