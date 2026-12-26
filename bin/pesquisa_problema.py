#!/home/mateus/env_transporte/bin/python
# -*- coding: utf-8 -*-
"""pesquisa_problema.py - busca por PROBLEMA DE PESQUISA no acervo 40 - REFERENCIAS.

Por que este arquivo existe (medicao de 29/11/2026, registrada no CLAUDE.md):
  Mateus julgou as cegas 99 trechos para 13 perguntas dele. Em 9 das 13 NENHUM trecho respondia e
  em 4 nada servia. A sonda de reformulacao mostrou que o acervo TEM o material: reescrita a
  pergunta no vocabulario tecnico em ingles (75% do acervo esta em ingles), apareceram Seo et al.
  2019, Jenelius, Macias e Cascetta, que a busca direta nao trouxe. Ou seja, quem falhou foi a
  FORMULACAO da consulta, nao o acervo e nem a ordenacao. O rerank so reordena o que a busca
  trouxe; nao recupera o que a busca nao trouxe.
  As perguntas de Mateus sao "problemas de pesquisa" ("qual e o metodo mais adequado para...",
  "como garantir que..."), e nao buscas por termo. Uma pergunta assim nao contem as palavras que
  estao no documento que a responde.

O que este script faz, em ordem:
  a) DECOMPOR a pergunta em 4 a 6 subconsultas, cada uma em portugues e em ingles, no vocabulario
     do metodo (papel raciocinio-nuvem, deepseek-flash). Pede tambem o criterio de suficiencia.
  b) BUSCAR cada subconsulta nas duas linguas, mais a pergunta original, e unir por (arquivo, pagina).
  c) LIMPAR ruido de OCR ("Blank Blank", "l l ll l"), sem derrubar tabela legitima.
  d) REORDENAR os candidatos contra a pergunta ORIGINAL com o nemotron-3.5-rerank-8b (nuvem),
     isolando por bisseccao o trecho que o filtro de conteudo da NVIDIA recusa com HTTP 422.
  e) JULGAR SUFICIENCIA do resultado (cobre | cobre_em_parte | nao_cobre) e listar as lacunas.
     Isso e INFORMACAO para quem le, nao filtro: nenhum trecho e removido por causa do veredito.

Fronteira de dados: este script SO le colecoes ref40_* (acervo 40 - REFERENCIAS, literatura
publicada, lista de exclusao revisada por Mateus em 22/11/2026). Saem da workstation: o texto da
pergunta, as subconsultas e os trechos candidatos. Decisao de Mateus em 29/11/2026. Nao usar este
script com pergunta que contenha dado de cliente.

  f) PRATICA PRIMEIRO (--pratica, acrescentado em 29/11/2026): busca na base de pratica de
     consultoria (~/ecossistema/conhecimento/pratica.jsonl mais as propostas), usa os
     termos_literatura da pratica achada como consultas a literatura, e responde em quatro secoes
     (o que fazer, apoio e limites na literatura, cuidados, lacunas), dizendo quando a literatura
     CONTRADIZ a pratica. A pratica tem prioridade sobre a literatura.
     Fronteira de dados deste modo: so vao a nuvem as entradas aprovadas e as de medicao do
     proprio ecossistema; proposta vinda da analise do acervo de projetos fica retida e aparece em
     bloco escrito por codigo.

Uso:
  pesquisa_problema.py "<pergunta>" [-k 8] [--json] [--subarea a,b] [--sem-rerank] [--rerank-nuvem]
                       [--sem-decomposicao] [--sem-suficiencia] [--log arquivo.jsonl]
  pesquisa_problema.py "<pergunta>" --pratica
  pesquisa_problema.py "<pergunta>" --pratica --pratica-excluir-fonte Mateus   (medicao hold-out)
"""
import argparse
import json
import re
import sys
import time
from collections import Counter
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ / "bin"))
sys.path.insert(0, str(RAIZ / "bench"))
import indice as ix      # noqa: E402  mesma fonte de embed/abrir que bin/consulta_acervo.py
import llm               # noqa: E402  gateway unico de modelos (papeis, censura de credencial)
import nv_api            # noqa: E402  rerank da NVIDIA, com ritmo e novas tentativas
import rerank_local      # noqa: E402  reordenador LOCAL (Nemotron-3.5-Rerank-1B), adotado 25/12/2026
import estrutura_pagina as ep  # noqa: E402  filtro de estrutura (sumario, referencias, capa...)

PAPEL_RACIOCINIO = "raciocinio-nuvem"
MAX_CANDIDATOS = 40      # teto do lote mandado ao reordenador (d)
K_POR_SUBCONSULTA = 8    # quantos trechos cada subconsulta contribui
POR_DOCUMENTO = 2        # maximo de trechos do mesmo arquivo (licao de 22/09, igual ao consulta_acervo)
TRECHO_NO_PROMPT = 700   # corte do trecho dentro dos prompts de nuvem


# ----------------------------------------------------------------------------- nuvem autorizada
def _autorizar_nuvem(cfg, papel):
    """O bin/llm.py exige a flag --nuvem na linha de comando para papel de nuvem, justamente para
    que a saida de dado seja um ato deliberado. Aqui a chamada e por import, entao a autorizacao
    e esta conferencia explicita: o papel tem de ser de nuvem (se alguem o mudar para local, o
    aviso aparece) e o material e publico por construcao (pergunta do usuario + acervo ref40_*)."""
    if cfg.get("onde") != "nuvem":
        sys.exit(f"ERRO: o papel '{papel}' nao e de nuvem (onde={cfg.get('onde')!r}). Este script "
                 f"foi desenhado para o papel de nuvem rapido; conferir config/papeis.json.")
    return cfg


# Orcamento de saida. O deepseek-flash e modelo de RACIOCINIO: na primeira execucao real (29/11)
# gastou 8.186 caracteres pensando e devolveu conteudo vazio com max_tokens 2048, e o llm.py
# diagnosticou certo ("o orcamento de saida acabou antes de sair texto"). O orcamento aqui cobre o
# raciocinio mais o JSON pedido.
TOKENS_DECOMPOR = 6144
TOKENS_SUFICIENCIA = 4096


def _chamar_raciocinio(prompt, max_tokens=TOKENS_DECOMPOR, temperatura=0.2):
    """Devolve (texto_limpo, segundos, modelo). Erro da nuvem sai como SystemExit do llm.py, que
    ja passou pela censura de credencial."""
    cfg = _autorizar_nuvem(llm.PAPEIS[PAPEL_RACIOCINIO], PAPEL_RACIOCINIO)
    t0 = time.monotonic()
    texto, _, _, usado = llm.chamar_papel_nuvem(cfg, prompt, max_tokens, temperatura)
    return llm.limpar_raciocinio(texto), time.monotonic() - t0, usado.get("modelo", "?")


def _json_do_modelo(texto):
    """Extrai o primeiro objeto JSON do texto. Modelo de raciocinio costuma embrulhar em ```json
    ou escrever uma linha antes; recusar por isso seria desperdicar a resposta."""
    t = (texto or "").strip()
    t = re.sub(r"^```(?:json)?\s*|\s*```$", "", t, flags=re.S).strip()
    i, j = t.find("{"), t.rfind("}")
    if i < 0 or j <= i:
        return None
    try:
        return json.loads(t[i:j + 1])
    except ValueError:
        return None


# ------------------------------------------------------------------------- a) DECOMPOR a pergunta
PROMPT_DECOMPOR = """Voce apoia a busca num acervo de 1.945 documentos de engenharia de transportes
(manuais, normas, livros e artigos). Tres quartos do acervo estao em INGLES. A busca e por
similaridade de significado entre a consulta e trechos de pagina, sem palavra-chave.

PERGUNTA DO ENGENHEIRO (um problema de pesquisa, nao uma busca por termo):
{pergunta}

A pergunta dele quase nunca contem as palavras que aparecem no documento que a responde. Sua
tarefa e escrever as consultas que o documento responderia, no vocabulario do metodo: nome de
metodo, de manual, de norma e termo consagrado de literatura. Exemplos do tipo de termo esperado:
ODME (origin-destination matrix estimation), GEH statistic, HCM multilane highway, HCM urban
street, community severance, pedestrian catchment area, transit assignment, probe vehicle data,
free-flow speed, BPR function, screenline validation, turning movement count, fare integration,
discrete choice route choice, stated preference.

Devolva SO um objeto JSON, sem texto antes nem depois, nesta forma exata:
{{
  "subconsultas": [
    {{"foco": "em 4 a 8 palavras, o angulo desta subconsulta",
      "pt": "a consulta em portugues tecnico, 8 a 20 palavras",
      "en": "the same query in English technical vocabulary, 8 to 20 words"}}
  ],
  "suficiencia": ["o que uma resposta COMPLETA precisa trazer, uma linha por item"]
}}

Regras:
- entre 4 e 6 subconsultas, cada uma de um angulo DIFERENTE do problema (nao reescreva a mesma
  ideia com sinonimos);
- cada subconsulta tem de citar metodo, manual, norma ou termo de literatura, nao a pergunta
  parafraseada;
- "pt" e "en" sao a MESMA consulta nas duas linguas;
- entre 2 e 5 itens em "suficiencia";
- nada de pergunta em "pt" ou "en": e consulta de busca, texto afirmativo."""


def validar_decomposicao(d):
    """Devolve (ok, motivo). Validacao estrutural, nao de merito."""
    if not isinstance(d, dict):
        return False, "resposta nao e objeto JSON"
    subs = d.get("subconsultas")
    if not isinstance(subs, list) or not (4 <= len(subs) <= 6):
        quantas = len(subs) if isinstance(subs, list) else "?"
        return False, (f"subconsultas deve ser lista de 4 a 6 itens (veio "
                       f"{type(subs).__name__} com {quantas})")
    for i, s in enumerate(subs, 1):
        if not isinstance(s, dict):
            return False, f"subconsulta {i} nao e objeto"
        for campo in ("pt", "en"):
            v = s.get(campo)
            if not isinstance(v, str) or len(v.split()) < 3:
                return False, f"subconsulta {i}: campo '{campo}' ausente ou curto demais"
    suf = d.get("suficiencia")
    if isinstance(suf, str):
        suf = [suf]
    if not isinstance(suf, list) or not suf or not all(isinstance(x, str) and x.strip() for x in suf):
        return False, "suficiencia deve ser lista de 1 a 5 linhas de texto"
    d["suficiencia"] = [x.strip() for x in suf][:5]
    for s in subs:
        s["foco"] = (s.get("foco") or s["pt"])[:80]
    return True, ""


def decompor(pergunta, temperatura=0.2):
    """Devolve (decomposicao, diagnostico). Uma nova tentativa quando o JSON nao valida; falha
    clara se persistir, porque seguir com uma decomposicao meia-boca esconderia o defeito.

    MEDIDO em 29/11/2026, e a ressalva mais importante deste script: duas execucoes das MESMAS 13
    perguntas, com o mesmo codigo e temperatura 0,2, geraram 144 subconsultas diferentes de 157, e
    o top 5 coincidiu em apenas 30 das 65 posicoes. A busca local e o reordenador sao
    DETERMINISTICOS (3 passadas com desvio zero em 29/11); a decomposicao NAO e. Logo, medicao
    deste fluxo e medicao de UMA amostra da decomposicao. Para repetir uma medicao, usar
    --temperatura 0 e guardar as subconsultas junto do resultado (o --log faz isso)."""
    prompt = PROMPT_DECOMPOR.format(pergunta=pergunta)
    tentativas = []
    for n in (1, 2):
        p = prompt if n == 1 else (
            prompt + "\n\nATENCAO: a tentativa anterior foi recusada porque "
            + tentativas[-1]["motivo"] + ". Devolva SO o objeto JSON, comecando com { e terminando "
            "com }, sem comentario, sem ```, sem texto fora do JSON.")
        texto, seg, modelo = _chamar_raciocinio(p, max_tokens=TOKENS_DECOMPOR,
                                                temperatura=temperatura)
        d = _json_do_modelo(texto)
        ok, motivo = validar_decomposicao(d) if d is not None else (False, "nenhum JSON na resposta")
        tentativas.append({"tentativa": n, "segundos": round(seg, 2), "modelo": modelo,
                           "ok": ok, "motivo": motivo})
        if ok:
            return d, tentativas
    sys.exit("ERRO: a decomposicao da pergunta nao devolveu JSON valido em 2 tentativas "
             f"({tentativas[-1]['motivo']}). Sem subconsultas o fluxo viraria a busca direta, que "
             "e justamente a que falhou na medicao de 29/11; por isso para aqui em vez de seguir.")


# -------------------------------------------------------------------------------- b) BUSCAR
def colecoes_disponiveis():
    return sorted(p.name for p in ix.BASE.glob("ref40_*") if (p / "trechos.lance").exists())


COLUNAS = ("arquivo", "pagina", "trecho", "titulo", "ano", "natureza", "veiculo", "_distance")


def buscar_muitas(consultas, colecoes, k=K_POR_SUBCONSULTA, por_documento=POR_DOCUMENTO,
                  filtro=None, vetores=None):
    """consultas: lista de dicts {"id","texto"}. Devolve {id: [trechos ordenados]}.

    Por que nao chamar bin/consulta_acervo.py uma vez por subconsulta: ele e script de linha de
    comando (executa no import) e, pior, abriria as 22 tabelas LanceDB a cada chamada. Aqui as
    tabelas sao abertas UMA vez e consultadas com todos os vetores, e a lista de consultas vai ao
    embedder numa chamada so. A regra de deduplicacao copiada dele (uma linha por pagina, no
    maximo por_documento trechos do mesmo arquivo) e a licao de 22/09 e 22/11 e nao muda aqui.

    vetores: quando vem pronto, nao chama o embedder outra vez. A busca em dois niveis usa os
    MESMOS vetores das consultas no nivel 1 e no nivel 2, e embutir duas vezes seria desperdicio
    e, pior, abriria a porta para os dois niveis divergirem por detalhe de normalizacao."""
    if vetores is None:
        vetores = ix.embed([c["texto"] for c in consultas])
    bruto = {c["id"]: [] for c in consultas}
    for col in colecoes:
        tb = ix.abrir(col).open_table("trechos")
        nomes = {f.name for f in tb.schema} | {"_distance"}
        sel = [c for c in COLUNAS if c in nomes]
        for c, v in zip(consultas, vetores):
            t = tb.search(v, vector_column_name="vetor")
            try:
                t = t.distance_type("cosine")
            except AttributeError:
                t = t.metric("cosine")
            if filtro:
                t = t.where(filtro, prefilter=True)
            for r in t.select(sel).limit(k * 3).to_list():
                r["colecao"] = col[6:]
                r["similaridade"] = round(1 - r.pop("_distance"), 4)
                bruto[c["id"]].append(r)
    saida = {}
    for c in consultas:
        res = sorted(bruto[c["id"]], key=lambda r: -r["similaridade"])
        vistos, paginas, out = {}, set(), []
        for r in res:
            chave_pag = ((r.get("titulo") or r["arquivo"]).strip().lower(), r["pagina"])
            if chave_pag in paginas:
                continue
            if vistos.get(r["arquivo"], 0) < por_documento:
                vistos[r["arquivo"]] = vistos.get(r["arquivo"], 0) + 1
                r["de"] = c["id"]
                out.append(r)
                paginas.add(chave_pag)
            if len(out) == k:
                break
        saida[c["id"]] = out
    return saida


def unir(por_consulta, ordem_ids):
    """Une os resultados das subconsultas e deduplica por (arquivo, pagina), guardando TODAS as
    subconsultas que trouxeram o trecho e a melhor similaridade local."""
    uniao = {}
    for cid in ordem_ids:
        for r in por_consulta.get(cid, []):
            chave = (r["arquivo"], r["pagina"])
            if chave in uniao:
                u = uniao[chave]
                u["de_todas"].append(cid)
                if r["similaridade"] > u["similaridade"]:
                    u["similaridade"] = r["similaridade"]
                    u["de"] = cid
            else:
                r = dict(r)
                r["de_todas"] = [cid]
                uniao[chave] = r
    return sorted(uniao.values(), key=lambda r: (-len(r["de_todas"]), -r["similaridade"]))


# --------------------------------------------------- b2) BUSCA EM DOIS NIVEIS (parte 2 da v2)
# Por que existe (medicao da rodada 2, 29/11/2026): a decomposicao em subconsultas acerta o
# DOCUMENTO e erra a PAGINA. Dos 65 lugares do top 5 do braco sem reordenador, so 5 eram uteis,
# e o que subia era capa, titulo de parte, sumario e lista de referencias, porque trecho curto e
# tematico tem cosseno alto com subconsulta tematica.
# A ideia desta funcao, decidida pelo Mateus: usar a decomposicao para o que ela acerta (escolher
# o documento) e, dentro dos documentos escolhidos, procurar a PAGINA de conteudo, trazendo
# tambem as paginas vizinhas, porque metodo raramente cabe numa pagina so.
ARQUIVO_ESTRUTURA = ix.BASE / "estrutura_pagina.parquet"
DOCUMENTOS_NIVEL2 = 8          # quantos documentos o nivel 1 elege (ordem de grandeza 6 a 10)
PAGINAS_POR_DOCUMENTO = 3      # paginas de conteudo por documento, antes das vizinhas
VIZINHAS = 1                   # p-1 e p+1 do mesmo arquivo
_cache_estrutura = {}


def carregar_estrutura(caminho=None):
    """Le o parquet lateral de classificacao estrutural: {(arquivo, pagina): classe}.

    Arquivo lateral e nao coluna nova no LanceDB: o indice do acervo e usado pela consulta normal,
    pela ferramenta MCP do Windows e pela analise do Manus, e reescrever a tabela por causa de um
    filtro experimental seria mexer em producao. Chave (arquivo, pagina) basta porque a classe
    depende so do texto e do numero da pagina, e um arquivo que apareca em duas colecoes recebe a
    mesma classe nas duas.
    Falta do parquet nao e erro: o fallback classifica o trecho na hora (mesmo codigo)."""
    cam = Path(caminho or ARQUIVO_ESTRUTURA)
    if cam in _cache_estrutura:
        return _cache_estrutura[cam]
    mapa = {}
    if cam.exists():
        import pandas as pd
        df = pd.read_parquet(cam, columns=["arquivo", "pagina", "classe"])
        mapa = {(a, int(p)): str(c) for a, p, c in
                zip(df["arquivo"], df["pagina"], df["classe"])}
    _cache_estrutura[cam] = mapa
    return mapa


def classe_estrutural(r, mapa):
    """Classe do trecho pelo parquet; se nao estiver la, classifica na hora."""
    c = mapa.get((r["arquivo"], int(r.get("pagina") or 0)))
    if c:
        return c
    return ep.classificar(r.get("trecho") or "", r.get("pagina") or 0)[0]


def eleger_documentos(por_consulta, ordem_ids, n=DOCUMENTOS_NIVEL2):
    """NIVEL 1: agrega os resultados das subconsultas por DOCUMENTO.

    Nota deliberada: aqui NAO se filtra estrutura. Uma capa de livro ou um titulo de parte e um
    pessimo trecho para responder, mas e um bom VOTO a favor do documento, e foi exatamente o que
    a medicao mostrou que a decomposicao sabe fazer. O filtro de estrutura entra no nivel 2.
    Pontuacao: soma, por consulta distinta que encontrou o documento, da melhor similaridade
    daquela consulta. Documento achado por varios angulos do problema sobe; documento achado por
    uma subconsulta so precisa de similaridade alta para competir."""
    docs = {}
    for cid in ordem_ids:
        for r in por_consulta.get(cid, []):
            d = docs.setdefault(r["arquivo"], {
                "arquivo": r["arquivo"], "colecao": r["colecao"],
                "titulo": r.get("titulo"), "ano": r.get("ano"),
                "natureza": r.get("natureza"), "veiculo": r.get("veiculo"),
                "por_consulta": {}, "paginas_nivel1": []})
            if r["similaridade"] > d["por_consulta"].get(cid, 0):
                d["por_consulta"][cid] = r["similaridade"]
            d["paginas_nivel1"].append(int(r["pagina"]))
    for d in docs.values():
        d["consultas"] = len(d["por_consulta"])
        d["pontos"] = round(sum(d["por_consulta"].values()), 4)
        d["melhor_similaridade"] = round(max(d["por_consulta"].values()), 4)
        d["paginas_nivel1"] = sorted(set(d["paginas_nivel1"]))
    ordenados = sorted(docs.values(), key=lambda d: (-d["pontos"], -d["melhor_similaridade"]))
    return ordenados[:n], ordenados


def _sql_lista(valores):
    return ", ".join("'" + str(v).replace("'", "''") + "'" for v in valores)


def buscar_dentro_dos_documentos(consultas, vetores, documentos, mapa_estrutura,
                                 paginas_por_doc=PAGINAS_POR_DOCUMENTO, vizinhas=VIZINHAS):
    """NIVEL 2: dentro de cada documento eleito, acha as paginas de CONTEUDO mais proximas da
    pergunta original e das subconsultas, e junta as vizinhas (p-1, p+1) do mesmo arquivo.

    Devolve (candidatos, diagnostico). Cada candidato traz "de_todas" (de quais consultas veio),
    "classe" e "vizinha_de" quando entrou por vizinhanca.
    Por que vizinha: procedimento de manual quase nunca cabe numa pagina; a formula esta numa e a
    tabela de coeficientes na seguinte. A vizinha entra com a nota da pagina que a puxou, e por
    isso nunca passa na frente dela antes do reordenador."""
    por_colecao = {}
    for d in documentos:
        por_colecao.setdefault("ref40_" + d["colecao"], []).append(d)
    achados = {}        # (arquivo, pagina) -> registro
    estrutura_vista = Counter()
    for col, docs in por_colecao.items():
        tb = ix.abrir(col).open_table("trechos")
        nomes = {f.name for f in tb.schema} | {"_distance"}
        sel = [c for c in COLUNAS if c in nomes]
        cond = f"arquivo IN ({_sql_lista(d['arquivo'] for d in docs)})"
        limite = max(30, 12 * len(docs))
        for c, v in zip(consultas, vetores):
            t = tb.search(v, vector_column_name="vetor")
            try:
                t = t.distance_type("cosine")
            except AttributeError:
                t = t.metric("cosine")
            for r in t.where(cond, prefilter=True).select(sel).limit(limite).to_list():
                r["colecao"] = col[6:]
                r["similaridade"] = round(1 - r.pop("_distance"), 4)
                ch = (r["arquivo"], int(r["pagina"]))
                if ch in achados:
                    a = achados[ch]
                    # Uma pagina pode ter mais de um trecho indexado, e a mesma consulta volta com
                    # os dois. Sem este teste a lista "veio de" sai com "original, original".
                    if c["id"] not in a["de_todas"]:
                        a["de_todas"].append(c["id"])
                    if r["similaridade"] > a["similaridade"]:
                        a["similaridade"] = r["similaridade"]
                        a["de"] = c["id"]
                else:
                    r["de"] = c["id"]
                    r["de_todas"] = [c["id"]]
                    r["classe"] = classe_estrutural(r, mapa_estrutura)
                    r["vizinha_de"] = 0
                    achados[ch] = r
                    estrutura_vista[r["classe"]] += 1

    # escolhe por documento: paginas de conteudo, as melhores primeiro
    escolhidas, descartadas_estrutura = [], []
    for d in documentos:
        do_doc = [r for r in achados.values() if r["arquivo"] == d["arquivo"]]
        do_doc.sort(key=lambda r: (-len(r["de_todas"]), -r["similaridade"]))
        conteudo = [r for r in do_doc if r["classe"] == "conteudo"]
        descartadas_estrutura += [r for r in do_doc if r["classe"] != "conteudo"][:3]
        escolhidas += conteudo[:paginas_por_doc]

    # vizinhas: um where por colecao, pegando todas as paginas pedidas de uma vez
    vizinhas_add = []
    if vizinhas:
        pedidas = {}
        for r in escolhidas:
            for dp in range(-vizinhas, vizinhas + 1):
                if dp == 0:
                    continue
                p = int(r["pagina"]) + dp
                if p > 0 and (r["arquivo"], p) not in achados:
                    pedidas.setdefault(r["colecao"], {}).setdefault((r["arquivo"], p), r)
        for sub, alvos in pedidas.items():
            tb = ix.abrir("ref40_" + sub).open_table("trechos")
            nomes = {f.name for f in tb.schema}
            sel = [c for c in COLUNAS if c in nomes]
            arqs = {a for a, _ in alvos}
            pags = {p for _, p in alvos}
            cond = (f"arquivo IN ({_sql_lista(arqs)}) AND pagina IN "
                    f"({', '.join(str(p) for p in sorted(pags))})")
            for r in tb.search().where(cond).select(sel).limit(0).to_list():
                ch = (r["arquivo"], int(r["pagina"]))
                base = alvos.get(ch)
                if base is None:
                    continue
                r["colecao"] = sub
                r["similaridade"] = base["similaridade"]
                r["de"] = base["de"]
                r["de_todas"] = ["vizinha"]
                r["classe"] = classe_estrutural(r, mapa_estrutura)
                r["vizinha_de"] = int(base["pagina"])
                if r["classe"] == "conteudo":
                    vizinhas_add.append(r)
                else:
                    estrutura_vista[r["classe"]] += 1

    cands = escolhidas + vizinhas_add
    cands.sort(key=lambda r: (-len(r["de_todas"]) if r["vizinha_de"] == 0 else 0,
                              -r["similaridade"], r["vizinha_de"] != 0))
    diag = {"documentos": [{"arquivo": d["arquivo"], "titulo": d.get("titulo"), "ano": d.get("ano"),
                            "colecao": d["colecao"], "consultas": d["consultas"],
                            "pontos": d["pontos"],
                            "paginas_nivel1": d["paginas_nivel1"][:8]} for d in documentos],
            "paginas_vistas": len(achados),
            "paginas_escolhidas": len(escolhidas),
            "vizinhas": len(vizinhas_add),
            "por_classe": dict(estrutura_vista),
            "estrutura_descartada": [
                {"arquivo": r["arquivo"], "pagina": int(r["pagina"]), "classe": r["classe"],
                 "inicio": re.sub(r"\s+", " ", r["trecho"])[:100]}
                for r in descartadas_estrutura[:8]]}
    return cands, diag


# ------------------------------------------------------------------------------- c) LIMPAR ruido
# Criterio calibrado em 29/11/2026 contra 236 trechos candidatos reais das 13 perguntas de Mateus
# mais as 8 reformulacoes da sonda (o calibrar_ruido.py do diretorio da tarefa imprime a taxa, os
# motivos, exemplos dos dois lados e os casos de fronteira; taxa 9,75% ali e 20,6% nos 875
# candidatos da execucao completa das 13 perguntas, que busca 11 a 13 vezes por pergunta).
# As quatro medidas sao do trecho, nao do documento, e reusam a definicao de "palavra plausivel"
# de indice.legibilidade (so letras, 2+ caracteres, com vogal), que ja decidiu em 22/11 quais PDFs
# precisavam de OCR. Tabela legitima (numero com rotulo) e POUPADA de proposito: o acervo esta
# cheio de tabela de capacidade e de nivel de servico, e perder essas paginas seria pior que
# carregar algum ruido.
_PONT = ".,;:()[]\"'`*|%/+-–—•"
LIMITE_PALAVRAS_REAIS = 0.15     # abaixo disto o trecho nao e prosa nem tabela com rotulo
LIMITE_UM_CARACTERE = 0.45       # "l l ll l", "t - , - , = = = = c e r r o r c N v"
LIMITE_REPETICAO = 0.30          # "Blank Blank Blank Blank ..."
LIMITE_PROSA = 0.25              # com tanta palavra real, simbolo solto e formula, nao ruido
LIMITE_NUMERICO = 0.25           # a partir daqui o trecho e tratado como tabela
MINIMO_ROTULOS = 3               # tabela legitima tem rotulo: ao menos 3 palavras reais
MINIMO_TOKENS = 8                # trecho menor que isso nao sustenta citacao
# Por que 0,15 e nao 0,35 em LIMITE_PALAVRAS_REAIS, e por que a regra de 1 caractere exige
# tambem pouca palavra real (medido em 29/11/2026 sobre 236 trechos candidatos reais das 13
# perguntas de Mateus mais as 8 reformulacoes da sonda):
#   com 0,35 cairam quatro paginas LEGITIMAS e das mais pertinentes, entre elas a pagina 35 do
#   HCM 2000 em portugues ("velocidade de fluxo livre de 100 km/h, a capacidade e 2200 cp/h/faixa
#   ...", 20% de palavras reais porque metade da pagina e tabela) e a pagina 40 do capitulo 19 do
#   HCM 2010 sobre travessia de pedestre em intersecao sem semaforo (29% de palavras reais e 58%
#   de tokens de 1 caractere porque a pagina e cheia de formula P(Yi)).
#   Na faixa de 0,15 a 0,35 desta amostra NAO havia um unico trecho de OCR podre: era tudo
#   sumario, tabela ou prosa com formula. O ruido de verdade fica abaixo de 0,10 (0,00 a 0,06 nos
#   nove piores) ou e pego pelas regras de 1 caractere e de repeticao.


def medir_trecho(trecho):
    t = re.sub(r"\s+", " ", (trecho or "")).strip()
    tk = t.split()
    if not tk:
        return {"tokens": 0, "palavras_reais": 0.0, "n_palavras_reais": 0, "um_caractere": 1.0,
                "repeticao": 1.0, "numerico": 0.0}
    limpos = [x.strip(_PONT) for x in tk]
    reais = [x for x in limpos if ix._PAL.match(x) and ix._VOG.search(x)]
    num = sum(1 for x in tk if re.fullmatch(r"[\d.,;:%()\[\]/+–—-]+", x))
    rep = Counter(x.lower() for x in limpos if x)
    # O separador de tabela ("|", "-", "+") NAO conta como token de 1 caractere: a tabela em
    # markdown do acervo e cheia deles, e sem esta ressalva uma tabela de nivel de servico
    # ("uxo de servico | 560 | 880 | ...") chegava a 43% de tokens de 1 caractere, a um passo de
    # ser descartada como ruido de OCR. Medido em 29/11/2026.
    sep = set("|-+=_*:;.,")
    uteis = [x for x in tk if not set(x) <= sep]
    return {"tokens": len(tk),
            "palavras_reais": len(reais) / len(tk),
            "n_palavras_reais": len(reais),
            "um_caractere": (sum(1 for x in uteis if len(x) == 1) / len(uteis)) if uteis else 1.0,
            "repeticao": (rep.most_common(1)[0][1] / len(tk)) if rep else 1.0,
            "numerico": num / len(tk)}


def e_ruido(trecho):
    """Devolve (ruido: bool, motivo, medidas)."""
    m = medir_trecho(trecho)
    if m["tokens"] < MINIMO_TOKENS:
        return True, f"trecho com {m['tokens']} tokens (minimo {MINIMO_TOKENS})", m
    if m["um_caractere"] >= LIMITE_UM_CARACTERE and m["palavras_reais"] < LIMITE_PROSA:
        return True, f"{m['um_caractere']:.0%} dos tokens tem 1 caractere", m
    if m["tokens"] >= 12 and m["repeticao"] >= LIMITE_REPETICAO:
        return True, f"um token ocupa {m['repeticao']:.0%} do trecho (texto repetido)", m
    if m["palavras_reais"] < LIMITE_PALAVRAS_REAIS:
        # Excecao medida: tabela de verdade tem numero COM rotulo. Numero sem rotulo nenhum
        # (n_palavras_reais < MINIMO_ROTULOS) nao se cita e nao se entende.
        if m["numerico"] >= LIMITE_NUMERICO and m["n_palavras_reais"] >= MINIMO_ROTULOS:
            return False, "", m
        return True, f"so {m['palavras_reais']:.0%} de palavras reais", m
    return False, "", m


def limpar(cands):
    """Devolve (mantidos, descartados). Cada descartado leva o motivo, para o relatorio."""
    mantidos, descartados = [], []
    for r in cands:
        ruido, motivo, m = e_ruido(r["trecho"])
        if ruido:
            r = dict(r)
            r["motivo_descarte"] = motivo
            r["medidas"] = m
            descartados.append(r)
        else:
            mantidos.append(r)
    return mantidos, descartados


# ------------------------------------------------------------------------------ d) REORDENAR
def _rerank_recursivo(pergunta, passagens, indices, logits, recusados, chamadas, limite_chamadas=40):
    """Bisseccao do lote recusado com HTTP 422 (filtro de conteudo da NVIDIA). Medido em 29/11:
    UMA passagem reprovada derruba o lote inteiro, e era uma pagina de referencias bibliograficas.
    Aqui o lote e partido ao meio ate achar quem reprova, e so esse trecho sai."""
    if not indices or chamadas["n"] >= limite_chamadas:
        if indices:
            recusados.extend(("limite de chamadas", i) for i in indices)
        return
    chamadas["n"] += 1
    st, resp, seg, _ = nv_api.rerank(pergunta, [passagens[i] for i in indices])
    chamadas["segundos"] += seg
    if st == 200 and isinstance(resp, dict) and resp.get("rankings"):
        for x in resp["rankings"]:
            logits[indices[x["index"]]] = x["logit"]
        return
    if st != 422 or len(indices) == 1:
        if len(indices) == 1:
            if st != 422 and chamadas["n"] < limite_chamadas:
                # Erro que NAO e do filtro de conteudo numa passagem sozinha (medido em 29/11:
                # um HTTP 502 no meio de uma bisseccao) e transitorio do provedor, e o nv_api
                # nao repete 502. Uma segunda tentativa antes de excluir a passagem.
                chamadas["n"] += 1
                st2, resp2, seg2, _ = nv_api.rerank(pergunta, [passagens[indices[0]]])
                chamadas["segundos"] += seg2
                if st2 == 200 and isinstance(resp2, dict) and resp2.get("rankings"):
                    for x in resp2["rankings"]:
                        logits[indices[0]] = x["logit"]
                    return
                st = st2
            recusados.append((f"HTTP {st}", indices[0]))
        else:
            # Falha que nao e do filtro de conteudo (ex.: 503 que persistiu): nao ha o que isolar,
            # mas as passagens deste sublote ficam sem logit e saem do resultado. Entram na conta
            # de excluidos para que o aviso diga QUANTAS sairam, e nao so que houve um erro.
            chamadas["falha_geral"] = f"HTTP {st}"
            recusados.extend((f"HTTP {st}", i) for i in indices)
        return
    meio = len(indices) // 2
    _rerank_recursivo(pergunta, passagens, indices[:meio], logits, recusados, chamadas, limite_chamadas)
    _rerank_recursivo(pergunta, passagens, indices[meio:], logits, recusados, chamadas, limite_chamadas)


def reordenar(pergunta, cands, local=True):
    """Reordena pela pergunta ORIGINAL. Devolve (lista_ordenada, info).

    local=True (PADRAO desde 26/12/2026): usa o Nemotron-3.5-Rerank-1B LOCAL e NADA SAI DA MAQUINA
    neste passo. Decisao de Mateus: em empate, modelo local antes de modelo de nuvem; e o rerank-8b
    da NVIDIA saiu do catalogo (HTTP 400 DEGRADED, 25/12). local=False (--rerank-nuvem) usa a nuvem.

    Falha total da nuvem: desde 25/12/2026 cai no reordenador LOCAL antes de cair na ordem
    vetorial crua, porque o local foi MEDIDO melhor que a ordem vetorial no mesmo acervo (top 5 de
    21/24 para 23/24, ADENDO_01). Cair direto na ordem vetorial era jogar fora um reordenador que
    ja esta na maquina. Em qualquer caso o aviso em info['aviso'] diz exatamente o que aconteceu.
    """
    if local:
        nova, inf = rerank_local.reordenar(pergunta, cands)
        return nova, {"aplicado": inf["aplicado"], "aviso": inf["aviso"], "onde": "local",
                      "chamadas": 0, "segundos": inf.get("segundos", 0.0),
                      "amplitude": inf.get("amplitude"), "recusados": 0, "excluidos": []}
    passagens = [r["trecho"] for r in cands]
    logits, recusados = {}, []
    chamadas = {"n": 1, "segundos": 0.0, "falha_geral": ""}
    st, resp, seg, tent = nv_api.rerank(pergunta, passagens)
    chamadas["segundos"] += seg
    if st == 200 and isinstance(resp, dict) and resp.get("rankings"):
        for x in resp["rankings"]:
            logits[x["index"]] = x["logit"]
    elif st == 422:
        _rerank_recursivo(pergunta, passagens, list(range(len(passagens))), logits, recusados, chamadas)
        bons = [i for i in range(len(passagens)) if i in logits]
        if bons and recusados:
            # Uma chamada final com os sobreviventes deixa todos os logits do MESMO lote. O score do
            # cross-encoder e por par (consulta, passagem), entao juntar sublotes seria defensavel,
            # mas um lote so dispensa a discussao. Se esta falhar, ficam os logits dos sublotes.
            chamadas["n"] += 1
            st2, resp2, seg2, _ = nv_api.rerank(pergunta, [passagens[i] for i in bons])
            chamadas["segundos"] += seg2
            if st2 == 200 and isinstance(resp2, dict) and resp2.get("rankings"):
                logits = {bons[x["index"]]: x["logit"] for x in resp2["rankings"]}
    else:
        chamadas["falha_geral"] = f"HTTP {st}"

    if not logits:
        causa = ((chamadas["falha_geral"] or f"HTTP {st}")
                 + (", filtro de conteudo da NVIDIA" if st == 422 else ""))
        nova, inf = rerank_local.reordenar(pergunta, cands)
        if inf["aplicado"]:
            aviso = (f"[rerank] NUVEM NAO APLICADA ({causa}); reordenado pelo reordenador LOCAL "
                     f"em vez da ordem vetorial crua. {inf['aviso']}")
            info = {"aplicado": True, "onde": "local (queda da nuvem)", "aviso": aviso,
                    "chamadas": chamadas["n"], "segundos": round(chamadas["segundos"], 2),
                    "segundos_local": inf.get("segundos"), "amplitude": inf.get("amplitude"),
                    "recusados": len(recusados), "status": st}
            return nova, info
        aviso = (f"[rerank] NAO APLICADO ({causa}): resultado na ORDEM LOCAL de similaridade. "
                 f"O reordenador local tambem nao entrou -> {inf['aviso']}")
        info = {"aplicado": False, "aviso": aviso, "chamadas": chamadas["n"],
                "segundos": round(chamadas["segundos"], 2), "recusados": len(recusados),
                "status": st}
        return list(cands), info

    ordenada = []
    for i, r in enumerate(cands):
        if i in logits:
            r = dict(r)
            r["logit"] = round(logits[i], 4)
            ordenada.append(r)
    ordenada.sort(key=lambda r: -r["logit"])
    lg = [r["logit"] for r in ordenada]
    amp = max(lg) - min(lg)
    aviso = (f"[rerank] APLICADO: {len(ordenada)} trechos reordenados em "
             f"{chamadas['segundos']:.1f} s ({chamadas['n']} chamada(s)); amplitude dos logits "
             f"{amp:.2f}" + (" (BAIXA: ordem pouco discriminada, conferir os trechos)" if amp < 1.0 else ""))
    if recusados:
        n422 = sum(1 for mot, _ in recusados if mot == "HTTP 422")
        outros = len(recusados) - n422
        partes = []
        if n422:
            partes.append(f"{n422} pelo filtro de conteudo da NVIDIA (HTTP 422)")
        if outros:
            partes.append(f"{outros} por outro erro da nuvem ("
                          + ", ".join(sorted({mot for mot, _ in recusados if mot != "HTTP 422"}))
                          + ")")
        aviso += f"; {len(recusados)} trecho(s) EXCLUIDO(s) por bisseccao: " + " e ".join(partes)
    if chamadas["falha_geral"]:
        aviso += f"; houve tambem {chamadas['falha_geral']} em um sublote"
    info = {"aplicado": True, "aviso": aviso, "chamadas": chamadas["n"],
            "segundos": round(chamadas["segundos"], 2), "amplitude": round(amp, 4),
            "recusados": len(recusados),
            "excluidos": [{"arquivo": cands[i]["arquivo"], "pagina": cands[i]["pagina"],
                           "motivo": mot} for mot, i in recusados]}
    return ordenada, info


# ------------------------------------------------------------------------- e) JULGAR SUFICIENCIA
PROMPT_SUFICIENCIA = """Pergunta do engenheiro:
{pergunta}

Uma resposta completa precisaria trazer:
{suficiencia}

Trechos recuperados do acervo (titulo, pagina e texto):
{trechos}

Diga se o conjunto de trechos cobre a pergunta. Nao invente conteudo que nao esteja nos trechos.
Devolva SO um objeto JSON nesta forma:
{{"veredito": "cobre" ou "cobre_em_parte" ou "nao_cobre",
  "lacunas": ["o que falta, uma linha por lacuna"],
  "comentario": "uma frase sobre o que os trechos entregam"}}

Use "cobre" so se os trechos, juntos, bastam para responder; "cobre_em_parte" se dao caminho mas
falta peca; "nao_cobre" se nao respondem. Entre 0 e 4 lacunas, cada uma em uma linha curta."""

VEREDITOS = ("cobre", "cobre_em_parte", "nao_cobre")


def julgar_suficiencia(pergunta, suficiencia, melhores):
    """Informacao para quem le: NENHUM trecho e removido por causa disto."""
    trechos = "\n\n".join(
        f"[{i}] {(r.get('titulo') or r['arquivo'])[:90]}"
        + (f" ({r['ano']})" if r.get("ano") else "")
        + (f", p. {r['pagina']}" if r.get("pagina", 0) > 0 else "")
        + "\n" + re.sub(r"\s+", " ", r["trecho"])[:TRECHO_NO_PROMPT]
        for i, r in enumerate(melhores, 1))
    prompt = PROMPT_SUFICIENCIA.format(
        pergunta=pergunta,
        suficiencia="\n".join(f"- {x}" for x in suficiencia),
        trechos=trechos)
    try:
        texto, seg, modelo = _chamar_raciocinio(prompt, max_tokens=TOKENS_SUFICIENCIA)
    except SystemExit as e:
        return {"veredito": "nao_avaliado", "lacunas": [],
                "comentario": f"julgamento de suficiencia indisponivel: {str(e)[:200]}",
                "segundos": 0.0}
    d = _json_do_modelo(texto) or {}
    v = str(d.get("veredito", "")).strip().lower()
    lac = d.get("lacunas") or []
    if isinstance(lac, str):
        lac = [lac]
    return {"veredito": v if v in VEREDITOS else "nao_avaliado",
            "lacunas": [str(x).strip() for x in lac if str(x).strip()][:4],
            "comentario": str(d.get("comentario") or "").strip()[:400],
            "modelo": modelo, "segundos": round(seg, 2)}


# ----------------------------------------------------------------- f) RESPONDER (parte 3 da v2)
# Decisao do Mateus em 29/11/2026: depois de duas rodadas de julgamento cego, o que ele quer na
# mao nao e uma lista de trechos, e a RESPOSTA ao problema, com a citacao de onde cada afirmacao
# saiu. O trecho continua na saida, mas como prova, nao como produto.
# Orcamento de saida da resposta. MEDIDO em 29/11/2026: com 4096 (o max_tokens que o papel
# declara em config/papeis.json) o deepseek-flash gastou 16.013 caracteres de raciocinio e
# devolveu conteudo VAZIO, e o llm.py diagnosticou certo ("o orcamento de saida acabou antes de
# sair texto"). A resposta em si tem cerca de 1.200 tokens; o resto e raciocinio. O papel nao foi
# alterado (nao se toca em config/papeis.json): o orcamento maior vai na chamada.
TOKENS_RESPOSTA = 16384
TETO_INSUMO = 20000             # teto de insumo quando o papel nao declara ctx_max
TRECHO_NA_RESPOSTA = 3000       # caracteres de cada pagina entregues ao modelo

PROMPT_RESPOSTA = """Voce e assistente de um engenheiro de transportes ESPECIALISTA. Ele conhece
a teoria; o que ele precisa e o procedimento, o metodo e os criterios, com a fonte ao lado.

PROBLEMA DELE:
{pergunta}

MATERIAL DO ACERVO (as unicas fontes que voce pode citar; cada bloco e uma pagina):
{paginas}

Escreva a resposta em portugues do Brasil, assim:

1. RESPOSTA DIRETA ao problema: o procedimento, o metodo e os criterios, na ordem em que o
   engenheiro executaria. Numero, limite e formula que estiverem no material entram no texto.
2. Cada afirmacao tirada do material termina com a citacao exata no formato
   [Titulo, ano, p. N], copiando o titulo e o ano como estao no cabecalho do bloco. Varias
   fontes na mesma frase: [Titulo A, 2010, p. 12] [Titulo B, 2005, p. 7].
3. Rotule o que for preciso: [verificado: fonte] quando a afirmacao esta escrita no material,
   [premissa] quando voce assume algo que o material nao diz, [estimativa] quando voce calcula
   ou interpola.
4. Termine com uma secao "Lacunas" listando o que o material NAO cobre do problema, uma linha
   por lacuna. Se o material cobre tudo, escreva "Lacunas: nenhuma identificada".

PROIBIDO:
- citar qualquer obra, norma, autor ou numero de pagina que NAO esteja nos blocos acima, mesmo
  que voce conheca a fonte. Se o material nao tem, isso vai para "Lacunas";
- usar travessao (o caractere de traco longo) em qualquer lugar do texto;
- encher de teoria geral: o engenheiro ja sabe. Va ao procedimento.

Escreva so a resposta, sem titulo de abertura e sem repetir o enunciado do problema."""

_ROTULOS = ("verificado", "premissa", "estimativa")
_CITACAO_TEXTO = re.compile(r"\[([^\[\]\n]{3,240})\]")
_PAGINA_NA_CITACAO = re.compile(r"\bp+[\s.]*(\d{1,5})")
_ANO = re.compile(r"\b(?:1[89]|20)\d{2}\b")


def _chave_titulo(t):
    """Titulo reduzido a palavras significativas minusculas, para comparar citacao com pagina."""
    t = re.sub(r"[^0-9a-zà-ÿ ]+", " ", (t or "").lower())
    return [p for p in t.split() if len(p) > 2 and not p.isdigit()]


def montar_paginas(cands, teto_chars=TRECHO_NA_RESPOSTA):
    """Blocos numerados para o prompt. Devolve (texto, entregues)."""
    blocos, entregues = [], []
    for i, r in enumerate(cands, 1):
        tit = (r.get("titulo") or Path(r["arquivo"]).stem)[:140]
        ano = r.get("ano") or ""
        pg = int(r.get("pagina") or 0)
        cab = f"[{i}] {tit}" + (f", {ano}" if ano else "") + (f", p. {pg}" if pg else "")
        txt = re.sub(r"\n{3,}", "\n\n", (r.get("trecho") or "").strip())[:teto_chars]
        blocos.append(cab + "\n" + txt)
        entregues.append({"n": i, "titulo": tit, "ano": ano, "pagina": pg,
                          "arquivo": r["arquivo"], "chave": _chave_titulo(tit)})
    return "\n\n".join(blocos), entregues


def cortar_por_orcamento(cands, pergunta, ctx_max=0, max_tokens=TOKENS_RESPOSTA):
    """Tira as paginas de baixo da lista ate o insumo caber no orcamento do papel.

    O gateway bin/llm.py recusa insumo acima do ctx_max do papel, e recusar e o certo (nada de
    truncar em silencio). Aqui o corte e EXPLICITO e por pagina inteira: pagina cortada no meio
    gera citacao de pagina que o modelo viu pela metade. O papel raciocinio-nuvem nao declara
    ctx_max, e por isso ha um teto proprio de {teto} tokens de insumo."""
    teto = (int(ctx_max) - max_tokens - 512) if ctx_max else TETO_INSUMO
    fora = []
    atual = list(cands)
    while atual:
        paginas, _ = montar_paginas(atual)
        est = llm.estimar_tokens(PROMPT_RESPOSTA.format(pergunta=pergunta, paginas=paginas))
        if est <= teto:
            return atual, fora, est
        fora.append(atual.pop())
    return atual, fora, 0


cortar_por_orcamento.__doc__ = cortar_por_orcamento.__doc__.format(teto=TETO_INSUMO)


def verificar_citacoes(texto, entregues):
    """VERIFICACAO POR CODIGO: toda citacao [Titulo, ano, p. N] tem de corresponder a uma pagina
    efetivamente entregue ao modelo. Devolve (aprovada, relatorio).

    Por que por codigo e nao por leitura: a tarefa de hoje e justamente nao confiar na palavra do
    modelo. Citacao orfa e a falha mais perigosa deste fluxo, porque parece verificada.
    Criterio de casamento: o numero de pagina tem de bater exatamente e o titulo citado tem de
    casar com o titulo entregue em pelo menos metade das palavras significativas (as duas direcoes
    sao aceitas, porque o modelo as vezes encurta o titulo)."""
    achadas, orfas = [], []
    for bruto in _CITACAO_TEXTO.findall(texto or ""):
        c = bruto.strip()
        rotulo = c.split(":")[0].strip().lower()
        if rotulo in _ROTULOS:
            # MEDIDO em 29/11/2026 na primeira resposta real: o modelo nao escreve o rotulo e a
            # citacao em colchetes separados, escreve "[verificado: Transporte Publico Urbano,
            # 2004, p. 238]". Com o rotulo descartado inteiro, a conferencia achava ZERO citacao
            # e dizia "nenhuma orfa", que e o pior resultado possivel para uma verificacao.
            c = c.split(":", 1)[1].strip() if ":" in c else ""
            if not c:
                continue                   # [premissa] e [estimativa] sozinhos nao citam nada
        if not re.search(r"\d", c):
            continue                       # [1], [ver acima] sem numero nao e citacao de pagina
        mp = _PAGINA_NA_CITACAO.search(c)
        if not mp and not _ANO.search(c):
            # Sem numero de pagina E sem ano, nao e tentativa de citacao. MEDIDO em 29/11/2026 na
            # pergunta 13: o modelo escreveu a formula do logit entre colchetes
            # ("[e(-0.0578-0.2158xFare) + e(...)]") e a conferencia acusou QUATRO citacoes orfas
            # que nunca foram citacoes. Acusar citacao falsa onde nao ha e tao ruim quanto deixar
            # passar a verdadeira: as duas destroem a confianca no aviso.
            continue
        pag = int(mp.group(1)) if mp else None
        titulo = re.split(r",|\bp+[\s.]*\d", c)[0].strip()
        chave = _chave_titulo(titulo)
        casou = None
        for e in entregues:
            if pag is not None and e["pagina"] != pag:
                continue
            if not chave or not e["chave"]:
                continue
            comuns = len(set(chave) & set(e["chave"]))
            if comuns >= max(1, min(len(chave), len(e["chave"])) // 2):
                casou = e
                break
        if casou:
            achadas.append({"citacao": c, "pagina": pag, "arquivo": casou["arquivo"]})
        else:
            motivo = ("numero de pagina ausente na citacao" if pag is None else
                      f"nenhuma pagina {pag} entregue com titulo parecido")
            orfas.append({"citacao": c, "pagina": pag, "motivo": motivo})
    fora = _citacoes_fora_do_formato(texto, entregues)
    return (not orfas), {"citacoes": len(achadas) + len(orfas), "conferidas": len(achadas),
                         "orfas": orfas, "fora_do_formato": fora}


_CITACAO_PARENTESE = re.compile(r"\(([^()\n]{6,240})\)")


def _citacoes_fora_do_formato(texto, entregues):
    """Referencia a pagina entregue escrita entre PARENTESES em vez de colchetes.

    MEDIDO em 29/11/2026 na versao de producao do modo pratica: numa das 13 respostas o modelo
    escreveu as referencias de literatura entre parenteses ("(Travel Estimation Techniques for
    Urban Planning, p. 161)"). A conferencia, que so le colchetes, achou ZERO citacao e disse
    "nenhuma orfa", que e o pior resultado possivel para uma verificacao, e e o MESMO defeito
    registrado a tarde com o rotulo dentro do colchete.
    Por que isto nao entra como citacao nem como orfa: no modo pratica o parentese e o formato da
    FONTE DA PRATICA ("(MAT02, Mateus, 29/11/2026)"), que nao tem pagina para conferir. Entao o
    que esta funcao faz e contar separadamente o parentese que PARECE citacao de literatura, isto
    e que casa com o titulo e a pagina de um bloco entregue. Isso informa sem acusar falso."""
    achadas = []
    for bruto in _CITACAO_PARENTESE.findall(texto or ""):
        c = bruto.strip()
        mp = _PAGINA_NA_CITACAO.search(c)
        if not mp:
            continue
        pag = int(mp.group(1))
        chave = _chave_titulo(re.split(r",|\bp+[\s.]*\d", c)[0])
        if not chave:
            continue
        for e in entregues:
            if e["pagina"] != pag or not e["chave"]:
                continue
            comuns = len(set(chave) & set(e["chave"]))
            if comuns >= max(1, min(len(chave), len(e["chave"])) // 2):
                achadas.append({"citacao": c, "pagina": pag, "arquivo": e["arquivo"]})
                break
    return achadas


def responder(pergunta, cands, ctx_max=0, temperatura=0.2, tentativas_max=2):
    """Monta o prompt, chama o papel de nuvem e CONFERE as citacoes por codigo.

    Uma segunda tentativa quando aparece citacao orfa, com a lista das orfas no pedido: a falha
    tipica e o modelo citar de memoria uma obra que ele conhece e que nao esta no material. Se a
    segunda tentativa tambem trouxer orfa, a resposta e entregue REPROVADA, com o aviso em cima:
    esconder a resposta esconderia tambem a evidencia do defeito."""
    usados, fora, est = cortar_por_orcamento(cands, pergunta, ctx_max)
    paginas, entregues = montar_paginas(usados)
    prompt = PROMPT_RESPOSTA.format(pergunta=pergunta, paginas=paginas)
    tentativas, texto, ver, ok = [], "", {}, False
    for n in range(1, tentativas_max + 1):
        p = prompt if n == 1 else (
            prompt + "\n\nATENCAO: na tentativa anterior voce citou fonte que NAO esta no "
            "material acima: " + "; ".join(f"[{o['citacao']}]" for o in ver["orfas"][:6])
            + ". Reescreva a resposta usando SOMENTE os blocos numerados acima, com o titulo, o "
              "ano e o numero de pagina exatamente como aparecem no cabecalho de cada bloco. O "
              "que so existe fora do material vai para a secao Lacunas, sem citacao.")
        texto, seg, modelo = _chamar_raciocinio(p, max_tokens=TOKENS_RESPOSTA,
                                                temperatura=temperatura)
        texto = (texto or "").strip()
        ok, ver = verificar_citacoes(texto, entregues)
        tentativas.append({"tentativa": n, "segundos": round(seg, 2), "modelo": modelo,
                           "citacoes": ver["citacoes"], "orfas": len(ver["orfas"]),
                           "aprovada": ok,
                           # a lista, e nao so a contagem: a citacao orfa da tentativa 1 e a
                           # prova do defeito que o passo 2 corrigiu, e sem o texto dela o
                           # relatorio diria apenas "houve duas"
                           "citacoes_orfas": [o["citacao"] for o in ver["orfas"]],
                           "caracteres": len(texto)})
        if ok:
            break
    aviso = ""
    if not ok:
        aviso = ("[verificacao] REPROVADA: " + str(len(ver["orfas"])) + " citacao(oes) sem pagina "
                 "correspondente no material entregue ao modelo ("
                 + "; ".join(f"[{o['citacao']}]" for o in ver["orfas"][:4]) + "). O resto da "
                 "resposta nao foi conferido afirmacao por afirmacao: isto confere CITACAO, "
                 "nao conteudo.")
    return {"texto": texto, "aprovada": ok, "aviso": aviso, "verificacao": ver,
            "tentativas": tentativas, "paginas_entregues": entregues,
            "tokens_insumo_estimados": est,
            "paginas_fora_por_orcamento": [{"titulo": r.get("titulo"), "pagina": r.get("pagina")}
                                           for r in fora],
            "segundos": round(sum(t["segundos"] for t in tentativas), 2)}


# ------------------------------------------------- g) PRATICA primeiro (decisao de 29/11/2026)
# Por que existe este modo. As 13 respostas com 171 citacoes conferidas da versao anterior nao
# resolveram os problemas do Mateus: o ponto central da resposta dele aparecia, no maximo em parte,
# em 4 de 13. O que resolve e saber de PRATICA de consultoria, que nao esta escrita no acervo. Dai a
# ordem deste modo: primeiro a base de pratica, depois a literatura, usando os termos da pratica
# achada para procurar APOIO ou CONTRADICAO. Quando a literatura contradiz a pratica, isso e dito
# com a citacao, porque e o contraditorio que interessa.
#
# FRONTEIRA DE DADOS, que manda neste modo. Entrada de pratica vai para a nuvem SO quando:
#   a) status == "aprovada" (o Mateus aprovou), ou
#   b) a fonte e medicao do proprio ecossistema (material nosso, publico, ja registrado no
#      CLAUDE.md).
# Proposta vinda da analise do acervo de projetos (material de cliente, mesmo generalizado) NAO vai
# a nuvem antes da aprovacao. Ela continua sendo achada, e o resultado a mostra em bloco escrito
# POR CODIGO, nunca pelo modelo. Os termos_literatura dela sao usados na busca, que e local
# (embedder em Ollama nesta maquina) e nao sai da workstation.
ARQUIVOS_PRATICA = (
    Path.home() / "ecossistema" / "conhecimento" / "pratica.jsonl",          # aprovadas
    Path("/mnt/nvme_lexar/base_pratica_20261129/pratica_propostas.jsonl"),   # propostas
)
PRATICAS_NA_RESPOSTA = 3     # quantas entradas de pratica entram na resposta
LIMIAR_PRATICA = 0.45        # cosseno minimo para a pratica ser considerada pertinente
TERMOS_POR_PRATICA = 3       # quantos termos_literatura de cada pratica viram consulta
MAX_CONSULTAS_PRATICA = 13   # teto de consultas a literatura, para custar o mesmo que a v2
FONTE_MEDICAO = "medicao do ecossistema"
_cache_vetores_pratica = {}


def carregar_pratica(arquivos=None, excluir_fonte=""):
    """Le a base de pratica dos arquivos JSONL. Devolve (entradas, diagnostico).

    excluir_fonte: quando preenchido, toda entrada cuja fonte CONTENHA esse texto fica fora. E o
    que torna possivel medir sem vazamento: as 13 respostas do Mateus sao o gabarito, entao a
    medicao roda com --pratica-excluir-fonte "Mateus", sem as entradas que saem delas. Sem isso o
    teste responderia copiando a prova.
    """
    entradas, lidos, faltando = [], [], []
    for cam in (arquivos or ARQUIVOS_PRATICA):
        cam = Path(cam)
        if not cam.exists():
            faltando.append(str(cam))
            continue
        n = 0
        for linha in cam.read_text(encoding="utf-8").splitlines():
            linha = linha.strip()
            if not linha:
                continue
            e = json.loads(linha)
            if excluir_fonte and excluir_fonte.lower() in str(e.get("fonte", "")).lower():
                continue
            entradas.append(e)
            n += 1
        lidos.append({"arquivo": str(cam), "entradas": n})
    diag = {"arquivos": lidos, "faltando": faltando, "excluido": excluir_fonte,
            "total": len(entradas)}
    return entradas, diag


def pode_ir_a_nuvem(e):
    """Regra da fronteira de dados deste modo, em um lugar so (ver o comentario da secao)."""
    return (str(e.get("status", "")).strip().lower() == "aprovada"
            or str(e.get("fonte", "")).strip().lower().startswith(FONTE_MEDICAO))


def _texto_para_embutir(e):
    """O que vai ao embedder, CALIBRADO POR MEDICAO em 29/11/2026.

    A consulta e um problema, entao o campo "problema" entra tres vezes e o "quando_vale" entra,
    porque e ele que diz a situacao de uso. Cinco variantes foram medidas
    (base_pratica_20261129/logs/calibrar_busca_pratica.py) contra as 10 perguntas do Mateus que
    tem entrada correspondente na base de hold-out, com a entrada esperada escolhida a mao antes
    de ver o resultado:
      problema x2 + pratica ............... 3 de 10 no top 3, posicao media 8,7
      problema so ......................... 2 de 10, 8,0
      pratica so .......................... 3 de 10, 19,6
      problema + quando_vale .............. 7 de 10, 6,2 (top 5: 8 de 10)
      problema x3 + quando_vale + pratica . 7 de 10, 5,2 (top 5: 7 de 10)  <- esta
    Criterio declarado antes: top 3, que e o que o modo entrega; empate decidido pela posicao
    media. RESSALVA que anda com este numero: a calibracao usou as MESMAS 13 perguntas da medicao
    e um gabarito meu de 10 itens, logo e escolha entre duas variantes empatadas, nao prova de
    desempenho."""
    p = str(e.get("problema", ""))
    return (p + " " + p + " " + p + " " + str(e.get("quando_vale", "")) + " "
            + str(e.get("pratica", "")))[:2000]


def vetores_da_pratica(base):
    """Embute a base uma vez por execucao. Base pequena (dezenas de entradas), em memoria."""
    chave = tuple(e.get("id") for e in base)
    if chave not in _cache_vetores_pratica:
        _cache_vetores_pratica[chave] = ix.embed([_texto_para_embutir(e) for e in base])
    return _cache_vetores_pratica[chave]


def _cosseno(a, b):
    na = sum(x * x for x in a) ** 0.5
    nb = sum(x * x for x in b) ** 0.5
    return (sum(x * y for x, y in zip(a, b)) / (na * nb)) if na and nb else 0.0


def buscar_pratica(pergunta, base, n=PRATICAS_NA_RESPOSTA, limiar=LIMIAR_PRATICA, vetor=None):
    """Devolve (achadas, todas_ordenadas). Busca em memoria: a base e pequena e nao justifica
    colecao propria no LanceDB, que acrescentaria um indice para manter e um ponto de divergencia
    com o arquivo JSONL que o Mateus aprova."""
    if not base:
        return [], []
    vs = vetores_da_pratica(base)
    v = (vetor if vetor is not None else ix.embed([pergunta])[0])
    marcadas = []
    for e, ve in zip(base, vs):
        e = dict(e)
        e["similaridade"] = round(_cosseno(v, ve), 4)
        marcadas.append(e)
    marcadas.sort(key=lambda e: -e["similaridade"])
    return [e for e in marcadas[:n] if e["similaridade"] >= limiar], marcadas


_PT_MARCA = re.compile(r"(?<![A-Za-z])(de|da|do|das|dos|em|por|com|para|ao|na|no|nao)"
                       r"(?![A-Za-z])", re.I)


def _lingua_do_termo(t):
    """Rotulo informativo (aparece no log e na impressao), nao decide nada no fluxo."""
    return "pt" if (_PT_MARCA.search(t) or any(ord(c) > 127 for c in t)) else "en"


def consultas_da_pratica(pergunta, achadas, por_pratica=TERMOS_POR_PRATICA,
                         teto=MAX_CONSULTAS_PRATICA):
    """Monta as consultas a literatura a partir dos termos_literatura das praticas achadas.

    Substitui a decomposicao por modelo quando ha pratica: os termos ja foram escritos no
    vocabulario do metodo, nas duas linguas, e sao DETERMINISTICOS, o que corrige a ressalva mais
    forte do fluxo anterior (a decomposicao por modelo nao se repete entre execucoes)."""
    consultas = [{"id": "original", "texto": pergunta, "foco": "pergunta original", "lingua": "pt"}]
    vistos = set()
    for e in achadas:
        for i, t in enumerate(list(e.get("termos_literatura") or [])[:por_pratica], 1):
            t = str(t).strip()
            if not t or t.lower() in vistos or len(consultas) >= teto:
                continue
            vistos.add(t.lower())
            consultas.append({"id": f"{e.get('id','p')}t{i}", "texto": t,
                              "foco": f"termo de literatura da pratica {e.get('id')}",
                              "lingua": _lingua_do_termo(t)})
    return consultas


PROMPT_PRATICA = """Voce e assistente de um engenheiro de transportes ESPECIALISTA e consultor. Ele
conhece a teoria. O que vale para ele e a PRATICA de consultoria, e ela vem primeiro.

PROBLEMA DELE:
{pergunta}

PRATICA DA BASE (tem PRIORIDADE sobre a literatura; use o texto como esta, nao o reescreva por
teoria):
{praticas}

MATERIAL DO ACERVO (literatura; as unicas fontes que voce pode citar; cada bloco e uma pagina):
{paginas}

Escreva a resposta em portugues do Brasil, em QUATRO secoes, com estes titulos exatos, entre 250 e
500 palavras no total:

1) O que fazer
   A pratica, em passos curtos, na ordem de execucao, com a fonte dela entre parenteses no fim de
   cada passo ou do bloco. Pratica com status "proposta" leva a marca "(a aprovar)" junto da fonte.
   Se houver mais de uma pratica, diga qual se aplica a este problema e por que.

2) Apoio e limites na literatura
   O que o material do acervo CONFIRMA da pratica e o que ele LIMITA, com citacao
   [Titulo, ano, p. N] em cada afirmacao, copiando titulo e ano do cabecalho do bloco.
   A citacao de literatura vai sempre entre COLCHETES, nunca entre parenteses: o parentese e so
   para a fonte da pratica. Citacao entre parenteses nao e conferida pelo sistema.
   Se a literatura CONTRADIZ a pratica, diga isso de forma direta, com a citacao: comece a frase
   com "CONTRADICAO:". Nao suavize e nao escolha um lado; apresente o conflito.
   Se o material nao trata da pratica, escreva "o material entregue nao trata desta pratica".

3) Cuidados
   Os cuidados da pratica, mais o que a literatura acrescentar, com citacao quando vier dela.

4) Lacunas
   O que nem a pratica nem o material cobrem, uma linha por lacuna.

PROIBIDO:
- citar obra, norma, autor ou numero de pagina que NAO esteja nos blocos de literatura acima,
  mesmo que voce conheca a fonte. O que so existe fora do material vai para "Lacunas";
- contradizer a pratica por conta propria, sem citacao do material entregue;
- usar travessao (o caractere de traco longo) em qualquer lugar do texto;
- repetir o enunciado do problema ou escrever teoria geral."""


def montar_praticas(praticas):
    """Blocos de pratica para o prompt. So entram as que podem ir a nuvem; o chamador filtra."""
    blocos = []
    for e in praticas:
        marca = " (a aprovar)" if str(e.get("status")).lower() != "aprovada" else ""
        blocos.append(
            f"[pratica {e.get('id')}] fonte: {e.get('fonte')}{marca}\n"
            f"problema: {e.get('problema')}\n"
            f"o que fazer: {e.get('pratica')}\n"
            f"quando vale: {e.get('quando_vale')}\n"
            f"quando nao vale: {e.get('quando_nao_vale')}\n"
            f"cuidados: {e.get('cuidados')}")
    if blocos:
        return "\n\n".join(blocos)
    # MEDIDO em 29/11/2026, defeito achado na rodada 2 do hold-out: quando nao havia pratica
    # autorizada, este bloco dizia "nenhuma pratica desta base pode ir a nuvem" e o modelo tratou
    # a FRASE como se fosse a pratica, escrevendo "a orientacao de nuvem e restricao da base" na
    # secao 1 e rotulando passos tirados da literatura como pratica "a aprovar". O texto passou a
    # ser instrucao, e nao conteudo.
    return ("NENHUMA pratica autorizada para este problema. Isto e uma instrucao, nao conteudo: "
            "nao invente pratica, nao chame literatura de pratica e nao comente a restricao. Na "
            "secao 1 escreva exatamente 'A base de pratica nao tem entrada para este problema.' e "
            "siga para a secao 2, que sai so da literatura.")


def bloco_retidas(retidas):
    """Texto escrito POR CODIGO, nunca pelo modelo, das praticas que nao podem ir a nuvem.

    Elas foram achadas pela busca local e sao mostradas aqui porque o destino deste texto e a
    maquina do Mateus, nao a nuvem. Nenhuma palavra deste bloco entrou em prompt de nuvem."""
    if not retidas:
        return ""
    partes = ["[pratica retida da nuvem, a aprovar] " + str(len(retidas))
              + " entrada(s) da base casaram com este problema e NAO foram enviadas ao modelo, "
                "porque sao proposta vinda da analise do acervo de projetos. O texto abaixo foi "
                "escrito pelo codigo, direto da base, e nao passou por modelo nenhum:"]
    for e in retidas:
        partes.append(
            f"  {e.get('id')} (similaridade {e.get('similaridade')}, fonte: {e.get('fonte')})\n"
            f"  problema: {e.get('problema')}\n"
            f"  o que fazer: {e.get('pratica')}\n"
            f"  quando vale: {e.get('quando_vale')}\n"
            f"  quando nao vale: {e.get('quando_nao_vale')}\n"
            f"  cuidados: {e.get('cuidados')}")
    return "\n".join(partes)


def responder_pela_pratica(pergunta, praticas_nuvem, cands, ctx_max=0, temperatura=0.2,
                           tentativas_max=2):
    """Mesma mecanica do responder(), com o prompt da pratica e a MESMA conferencia de citacao.

    A conferencia e a de codigo que ja existia: toda citacao tem de casar com pagina entregue. O
    bloco de pratica nao gera citacao de pagina, e por isso nao atrapalha a conferencia: a fonte da
    pratica e um nome de pessoa ou de medicao, sem numero de pagina nem ano de quatro digitos."""
    usados, fora, _ = cortar_por_orcamento(cands, pergunta, ctx_max)
    paginas, entregues = montar_paginas(usados)
    prompt = PROMPT_PRATICA.format(pergunta=pergunta, praticas=montar_praticas(praticas_nuvem),
                                   paginas=paginas)
    est = llm.estimar_tokens(prompt)
    tentativas, texto, ver, ok = [], "", {}, False
    for n in range(1, tentativas_max + 1):
        p = prompt if n == 1 else (
            prompt + "\n\nATENCAO: na tentativa anterior voce citou fonte que NAO esta no material "
            "de literatura acima: " + "; ".join(f"[{o['citacao']}]" for o in ver["orfas"][:6])
            + ". Reescreva usando SOMENTE os blocos numerados de literatura, com titulo, ano e "
              "pagina exatamente como no cabecalho de cada bloco. O que so existe fora do material "
              "vai para Lacunas, sem citacao.")
        texto, seg, modelo = _chamar_raciocinio(p, max_tokens=TOKENS_RESPOSTA,
                                                temperatura=temperatura)
        texto = (texto or "").strip()
        ok, ver = verificar_citacoes(texto, entregues)
        tentativas.append({"tentativa": n, "segundos": round(seg, 2), "modelo": modelo,
                           "citacoes": ver["citacoes"], "orfas": len(ver["orfas"]),
                           "aprovada": ok,
                           "citacoes_orfas": [o["citacao"] for o in ver["orfas"]],
                           "caracteres": len(texto)})
        if ok:
            break
    aviso = ""
    if not ok:
        aviso = ("[verificacao] REPROVADA: " + str(len(ver["orfas"])) + " citacao(oes) sem pagina "
                 "correspondente no material entregue ao modelo ("
                 + "; ".join(f"[{o['citacao']}]" for o in ver["orfas"][:4]) + "). Isto confere "
                 "CITACAO, nao conteudo.")
    return {"texto": texto, "aprovada": ok, "aviso": aviso, "verificacao": ver,
            "tentativas": tentativas, "paginas_entregues": entregues,
            "tokens_insumo_estimados": est,
            "paginas_fora_por_orcamento": [{"titulo": r.get("titulo"), "pagina": r.get("pagina")}
                                           for r in fora],
            "segundos": round(sum(t["segundos"] for t in tentativas), 2)}


def contradicoes(texto):
    """Lista as frases marcadas com CONTRADICAO: pelo modelo. E o que o Mateus quer ver primeiro."""
    return [re.sub(r"\s+", " ", m.group(1)).strip()
            for m in re.finditer(r"CONTRADICAO:\s*(.+?)(?:\n\n|\n(?=\d\))|$)", texto or "", re.S)]


# ------------------------------------------------------------------------------------ fluxo
def pesquisar(pergunta, k=8, subarea="", filtro=None, usar_rerank=True, rerank_no_local=True,
              decompor_pergunta=True,
              avaliar_suficiencia=True, max_candidatos=MAX_CANDIDATOS, temperatura=0.2,
              dois_niveis=False, filtrar_estrutura=True, documentos=DOCUMENTOS_NIVEL2,
              paginas_por_documento=PAGINAS_POR_DOCUMENTO, vizinhas=VIZINHAS,
              gerar_resposta=False,
              usar_pratica=False, arquivos_pratica=None, excluir_fonte_pratica="",
              n_praticas=PRATICAS_NA_RESPOSTA, limiar_pratica=LIMIAR_PRATICA):
    t_inicio = time.monotonic()
    tempos = {}
    disp = colecoes_disponiveis()
    alvo = [f"ref40_{s.strip()}" for s in subarea.split(",") if s.strip()] or disp
    falta = [c for c in alvo if c not in disp]
    if falta:
        sys.exit(f"ERRO: colecao inexistente {falta}. Disponiveis: {', '.join(d[6:] for d in disp)}")
    if not alvo:
        sys.exit("ERRO: nenhuma colecao ref40_* indexada.")

    # a0) PRATICA PRIMEIRO (modo --pratica). Busca local; nada sai da maquina neste passo.
    pratica = {}
    praticas_nuvem, praticas_retidas, achadas = [], [], []
    if usar_pratica:
        t0 = time.monotonic()
        base, diag_base = carregar_pratica(arquivos_pratica, excluir_fonte_pratica)
        achadas, todas = buscar_pratica(pergunta, base, n=n_praticas, limiar=limiar_pratica)
        praticas_nuvem = [e for e in achadas if pode_ir_a_nuvem(e)]
        praticas_retidas = [e for e in achadas if not pode_ir_a_nuvem(e)]
        pratica = {"base": diag_base, "achadas": [
            {"id": e["id"], "similaridade": e["similaridade"], "status": e["status"],
             "fonte": e["fonte"], "problema": e["problema"], "nuvem": pode_ir_a_nuvem(e)}
            for e in achadas],
            "proximas": [{"id": e["id"], "similaridade": e["similaridade"]} for e in todas[:8]],
            "retidas": len(praticas_retidas),
            "aviso": ""}
        if not achadas:
            pratica["aviso"] = (f"[pratica] NENHUMA entrada da base passou do limiar "
                                f"{limiar_pratica} (melhor "
                                f"{todas[0]['similaridade'] if todas else 0}): a resposta vai sair "
                                f"so da literatura, pelo caminho da decomposicao")
        elif not praticas_nuvem:
            pratica["aviso"] = (f"[pratica] {len(praticas_retidas)} entrada(s) achada(s), NENHUMA "
                                f"podendo ir a nuvem (proposta do acervo de projetos, a aprovar): a "
                                f"resposta do modelo sai so da literatura e a pratica achada vem "
                                f"em bloco escrito pelo codigo, no fim")
        else:
            pratica["aviso"] = (f"[pratica] {len(praticas_nuvem)} entrada(s) na resposta"
                                + (f" e {len(praticas_retidas)} retida(s) da nuvem"
                                   if praticas_retidas else ""))
        tempos["pratica"] = round(time.monotonic() - t0, 2)

    # a) DECOMPOR
    # Com pratica achada, as consultas a literatura vem dos termos_literatura dela, e a chamada de
    # nuvem da decomposicao NAO acontece: os termos ja estao no vocabulario do metodo, nas duas
    # linguas, e sao deterministicos. Sem pratica achada, cai no caminho de antes.
    subconsultas, tentativas = [], []
    suficiencia = []
    if usar_pratica and achadas:
        consultas = consultas_da_pratica(pergunta, achadas)
        suficiencia = [f"a pratica {e['id']} precisa de apoio ou de contradicao na literatura"
                       for e in achadas]
    else:
        if decompor_pergunta:
            t0 = time.monotonic()
            d, tentativas = decompor(pergunta, temperatura)
            tempos["decompor"] = round(time.monotonic() - t0, 2)
            subconsultas = d["subconsultas"]
            suficiencia = d["suficiencia"]
        consultas = [{"id": "original", "texto": pergunta, "foco": "pergunta original",
                      "lingua": "pt"}]
        for n, s in enumerate(subconsultas, 1):
            consultas.append({"id": f"s{n}pt", "texto": s["pt"], "foco": s["foco"], "lingua": "pt"})
            consultas.append({"id": f"s{n}en", "texto": s["en"], "foco": s["foco"], "lingua": "en"})

    # b) BUSCAR (nivel 1)
    t0 = time.monotonic()
    vetores = ix.embed([c["texto"] for c in consultas])
    por_consulta = buscar_muitas(consultas, alvo, filtro=filtro, vetores=vetores)
    uniao = unir(por_consulta, [c["id"] for c in consultas])
    tempos["buscar"] = round(time.monotonic() - t0, 2)

    # b2) DOIS NIVEIS: o nivel 1 acima vira eleicao de DOCUMENTO e a busca da pagina acontece
    # dentro dos eleitos. O criterio de ruido de OCR continua valendo nos dois caminhos.
    nivel2 = {}
    mapa_estrutura = carregar_estrutura() if (dois_niveis or filtrar_estrutura) else {}
    if dois_niveis:
        t0 = time.monotonic()
        eleitos, todos_docs = eleger_documentos(por_consulta, [c["id"] for c in consultas],
                                                n=documentos)
        bruto2, nivel2 = buscar_dentro_dos_documentos(
            consultas, vetores, eleitos, mapa_estrutura,
            paginas_por_doc=paginas_por_documento, vizinhas=vizinhas)
        nivel2["documentos_vistos"] = len(todos_docs)
        tempos["nivel2"] = round(time.monotonic() - t0, 2)
        uniao_base = bruto2
    else:
        uniao_base = uniao

    # c) LIMPAR: ruido de OCR e, quando pedido, estrutura do documento
    mantidos, descartados = limpar(uniao_base)
    taxa = len(descartados) / len(uniao_base) if uniao_base else 0.0
    estrutura_fora = []
    if filtrar_estrutura and not dois_niveis:
        # No caminho de um nivel so, o filtro de estrutura entra aqui. No de dois niveis ele ja
        # agiu DENTRO do documento (buscar_dentro_dos_documentos), que e onde ele decide algo.
        restantes = []
        for r in mantidos:
            classe = classe_estrutural(r, mapa_estrutura)
            r = dict(r)
            r["classe"] = classe
            (restantes if classe == "conteudo" else estrutura_fora).append(r)
        mantidos = restantes
    cands = mantidos[:max_candidatos]

    # d) REORDENAR
    # A ordem LOCAL dos candidatos fica gravada antes do rerank. Nao custa nada e permite depois
    # separar o que o ganho (ou a perda) deve a decomposicao e o que deve ao reordenador, sem ter
    # de rodar o fluxo duas vezes. Licao de 29/11: o rerank reordena, nao recupera.
    # Guarda o REGISTRO inteiro, e nao so a chave: o trecho que o filtro de conteudo da NVIDIA
    # recusa sai da lista reordenada, e sem o texto aqui ele ficaria sem como ser julgado depois.
    ordem_local = [dict(r) for r in cands[:k]]
    rerank_info = {"aplicado": False, "aviso": "[rerank] nao pedido (--sem-rerank): ORDEM LOCAL",
                   "recusados": 0}
    if usar_rerank and cands:
        t0 = time.monotonic()
        cands, rerank_info = reordenar(pergunta, cands, local=rerank_no_local)
        tempos["rerank"] = round(time.monotonic() - t0, 2)
    top = cands[:k]

    # e) JULGAR SUFICIENCIA
    veredito = {"veredito": "nao_avaliado", "lacunas": [], "comentario": "nao pedido"}
    if usar_pratica:
        # No modo pratica o veredito de suficiencia nao entra: ele foi calibrado em 29/11 e acertou
        # 1 de 2 controles (nunca diz "cobre"), e aqui a secao "Lacunas" da resposta faz o papel com
        # mais detalhe. Economiza tambem uma chamada de nuvem por pergunta.
        veredito["comentario"] = "nao pedido no modo pratica (a secao Lacunas faz o papel)"
    elif avaliar_suficiencia and top:
        t0 = time.monotonic()
        veredito = julgar_suficiencia(pergunta, suficiencia or [pergunta], top[:8])
        tempos["suficiencia"] = round(time.monotonic() - t0, 2)

    # f) RESPONDER
    resposta = {}
    if gerar_resposta and top:
        t0 = time.monotonic()
        if usar_pratica and achadas:
            resposta = responder_pela_pratica(
                pergunta, praticas_nuvem, top,
                ctx_max=llm.PAPEIS[PAPEL_RACIOCINIO].get("ctx_max", 0), temperatura=temperatura)
            resposta["contradicoes"] = contradicoes(resposta["texto"])
            resposta["bloco_retidas"] = bloco_retidas(praticas_retidas)
            resposta["praticas_na_nuvem"] = [e["id"] for e in praticas_nuvem]
            resposta["praticas_retidas"] = [e["id"] for e in praticas_retidas]
        else:
            resposta = responder(pergunta, top,
                                 ctx_max=llm.PAPEIS[PAPEL_RACIOCINIO].get("ctx_max", 0),
                                 temperatura=temperatura)
        tempos["responder"] = round(time.monotonic() - t0, 2)

    return {"pergunta": pergunta,
            "colecoes": len(alvo),
            "pratica": pratica,
            "nivel2": nivel2,
            "estrutura_fora": [{"arquivo": r["arquivo"], "pagina": r["pagina"],
                                "classe": r["classe"],
                                "inicio": re.sub(r"\s+", " ", r["trecho"])[:100]}
                               for r in estrutura_fora[:8]],
            "estrutura_fora_total": len(estrutura_fora),
            "resposta": resposta,
            "subconsultas": [{"id": c["id"], "foco": c["foco"], "lingua": c["lingua"],
                              "texto": c["texto"], "trechos": len(por_consulta.get(c["id"], []))}
                             for c in consultas],
            "tentativas_decomposicao": tentativas,
            "suficiencia_pedida": suficiencia,
            "candidatos": {"uniao": len(uniao), "mantidos": len(mantidos),
                           "descartados": len(descartados),
                           "taxa_ruido": round(taxa, 4),
                           "reordenados": len(cands),
                           "exemplos_descartados": [
                               {"arquivo": r["arquivo"], "pagina": r["pagina"],
                                "motivo": r["motivo_descarte"],
                                "inicio": re.sub(r"\s+", " ", r["trecho"])[:120]}
                               for r in descartados[:5]]},
            "ordem_local_top": ordem_local,
            "rerank": rerank_info,
            "veredito": veredito,
            "resultados": top,
            "tempos": tempos,
            "segundos_total": round(time.monotonic() - t_inicio, 2)}


def imprimir(res):
    print(f"PERGUNTA: {res['pergunta']}")
    print(f"{res['colecoes']} colecoes; {len(res['subconsultas'])} consultas; "
          f"{res['candidatos']['uniao']} trechos unidos, {res['candidatos']['descartados']} "
          f"descartados por ruido ({res['candidatos']['taxa_ruido']:.1%}), "
          f"{res['candidatos']['reordenados']} reordenados")
    print(res["rerank"]["aviso"])
    pr = res.get("pratica") or {}
    if pr:
        print("\nBASE DE PRATICA: " + pr["aviso"])
        print(f"  {pr['base']['total']} entrada(s) lida(s)"
              + (f", fonte excluida: '{pr['base']['excluido']}' (hold-out)"
                 if pr["base"].get("excluido") else ""))
        for a in pr["achadas"]:
            print(f"  {a['similaridade']:.3f} [{a['id']}] {a['status']}"
                  + ("" if a["nuvem"] else " RETIDA DA NUVEM")
                  + f" | {a['fonte']}\n        {a['problema'][:100]}")
    n2 = res.get("nivel2") or {}
    if n2:
        print(f"\nDOIS NIVEIS: {n2.get('documentos_vistos', 0)} documentos vistos pelo nivel 1, "
              f"{len(n2['documentos'])} eleitos; {n2['paginas_vistas']} paginas examinadas dentro "
              f"deles, {n2['paginas_escolhidas']} escolhidas e {n2['vizinhas']} vizinhas")
        for d in n2["documentos"]:
            print(f"  {d['pontos']:5.2f} ({d['consultas']} consultas) "
                  f"{(d.get('titulo') or Path(d['arquivo']).stem)[:70]}"
                  + (f" ({d['ano']})" if d.get("ano") else ""))
        if n2.get("por_classe"):
            print("  classes vistas dentro dos documentos: "
                  + ", ".join(f"{k} {v}" for k, v in sorted(n2["por_classe"].items(),
                                                            key=lambda x: -x[1])))
        for r in n2.get("estrutura_descartada", [])[:5]:
            print(f"  fora por estrutura [{r['classe']}] p. {r['pagina']}: {r['inicio'][:80]}")
    if res.get("estrutura_fora_total"):
        print(f"\nFILTRO DE ESTRUTURA: {res['estrutura_fora_total']} trecho(s) fora")
        for r in res["estrutura_fora"][:5]:
            print(f"  [{r['classe']}] {Path(r['arquivo']).name[:55]} p. {r['pagina']}: "
                  f"{r['inicio'][:70]}")
    print()
    print("SUBCONSULTAS GERADAS")
    for c in res["subconsultas"]:
        if c["id"] == "original":
            continue
        print(f"  [{c['id']}] ({c['lingua']}) {c['texto']}   -> {c['trechos']} trechos")
    print()
    print("CRITERIO DE SUFICIENCIA (pedido ao modelo)")
    for x in res["suficiencia_pedida"]:
        print(f"  - {x}")
    print()
    print(f"RESULTADO ({len(res['resultados'])} trechos)")
    for i, r in enumerate(res["resultados"], 1):
        pg = f", p. {r['pagina']}" if r.get("pagina", 0) > 0 else ""
        ano = f" ({r['ano']})" if r.get("ano") else ""
        vc = f". {r['veiculo']}" if r.get("veiculo") else ""
        lg = f"logit {r['logit']:+.2f}" if "logit" in r else f"sim. {r['similaridade']:.3f}"
        print(f"[{i}] {lg} [{r['colecao']} | {r.get('natureza') or '?'}] "
              f"{r.get('titulo') or r['arquivo']}{ano}{vc}{pg}")
        print(f"    veio de: {', '.join(r['de_todas'])}")
        print(f"    arquivo: {r['arquivo']}")
        print(f"    {re.sub(chr(10), ' ', r['trecho'])[:400]}\n")
    rp = res.get("resposta") or {}
    if rp:
        print("=" * 78)
        print("RESPOSTA")
        if rp.get("aviso"):
            print(rp["aviso"])
        print(rp["texto"])
        if rp.get("bloco_retidas"):
            print()
            print(rp["bloco_retidas"])
        if rp.get("contradicoes"):
            print(f"\n[contradicoes apontadas: {len(rp['contradicoes'])}]")
            for c in rp["contradicoes"]:
                print(f"  {c[:300]}")
        v = rp["verificacao"]
        print(f"\n[verificacao de citacoes] {v['conferidas']} de {v['citacoes']} citacoes casam "
              f"com pagina entregue ao modelo; "
              + ("nenhuma orfa" if not v["orfas"] else f"{len(v['orfas'])} ORFA(S)"))
        for o in v["orfas"]:
            print(f"  orfa: [{o['citacao']}] ({o['motivo']})")
        if rp["paginas_fora_por_orcamento"]:
            print(f"  {len(rp['paginas_fora_por_orcamento'])} pagina(s) ficaram fora por "
                  "orcamento de contexto")
        print(f"  tentativas: {len(rp['tentativas'])}; insumo ~{rp['tokens_insumo_estimados']} "
              f"tokens; {rp['segundos']:.1f} s")
        print("=" * 78)
    v = res["veredito"]
    print(f"SUFICIENCIA: {v['veredito'].upper()}")
    if v.get("comentario"):
        print(f"  {v['comentario']}")
    for x in v.get("lacunas", []):
        print(f"  lacuna: {x}")
    if res["candidatos"]["exemplos_descartados"]:
        print("\nTRECHOS DESCARTADOS POR RUIDO (exemplos)")
        for r in res["candidatos"]["exemplos_descartados"]:
            print(f"  - {r['motivo']} | {Path(r['arquivo']).name[:60]} p. {r['pagina']}: {r['inicio']}")
    print(f"\nTEMPO: {res['segundos_total']:.1f} s ({', '.join(f'{k} {v}s' for k, v in res['tempos'].items())})")


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0],
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("pergunta")
    ap.add_argument("-k", type=int, default=8, help="trechos na resposta (padrao 8)")
    ap.add_argument("--subarea", default="", help="colecoes ref40_* separadas por virgula")
    ap.add_argument("--filtro", help="SQL sobre metadado, ex.: \"natureza = 'norma_manual'\"")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--sem-rerank", action="store_true", help="fica na ordem local de similaridade")
    ap.add_argument("--rerank-local", action="store_true",
                    help="mantido por compatibilidade: o reordenador LOCAL (Nemotron-3.5-Rerank-1B) "
                         "ja e o PADRAO desde 26/12/2026 (decisao de Mateus: local antes de nuvem "
                         "em empate). Nada sai da maquina NESTE passo")
    ap.add_argument("--rerank-nuvem", action="store_true",
                    help="usa o rerank-8b da NVIDIA (nuvem) em vez do local; se a nuvem falhar, "
                         "cai no local. So material publico (acervo ref40_*)")
    ap.add_argument("--sem-decomposicao", action="store_true",
                    help="busca so a pergunta original (serve de controle na medicao)")
    ap.add_argument("--sem-suficiencia", action="store_true", help="nao julga a cobertura")
    ap.add_argument("--dois-niveis", action="store_true",
                    help="nivel 1 elege DOCUMENTOS pela decomposicao e nivel 2 busca a PAGINA de "
                         "conteudo dentro deles, com as vizinhas (medido em 29/11, parte 2 da v2)")
    ap.add_argument("--documentos", type=int, default=DOCUMENTOS_NIVEL2,
                    help=f"documentos eleitos pelo nivel 1 (padrao {DOCUMENTOS_NIVEL2})")
    ap.add_argument("--paginas-por-documento", type=int, default=PAGINAS_POR_DOCUMENTO)
    ap.add_argument("--sem-vizinhas", action="store_true",
                    help="nao traz p-1 e p+1 das paginas escolhidas")
    ap.add_argument("--sem-filtro-estrutura", action="store_true",
                    help="nao usa a classificacao estrutural (sumario, referencias, capa...)")
    ap.add_argument("--responder", action="store_true",
                    help="escreve a RESPOSTA ao problema com citacao por afirmacao e confere as "
                         "citacoes por codigo (papel de nuvem; implica --dois-niveis)")
    ap.add_argument("--pratica", action="store_true",
                    help="busca PRIMEIRO na base de pratica e so depois a literatura, usando os "
                         "termos_literatura da pratica achada para procurar apoio ou contradicao "
                         "(implica --dois-niveis e --responder; decisao do Mateus de 29/11/2026)")
    ap.add_argument("--pratica-arquivo", action="append", default=None,
                    help="arquivo JSONL de pratica (pode repetir). Padrao: as aprovadas em "
                         "~/ecossistema/conhecimento/pratica.jsonl mais as propostas")
    ap.add_argument("--pratica-excluir-fonte", default="",
                    help="exclui da base toda entrada cuja fonte contenha este texto. Usar "
                         "--pratica-excluir-fonte Mateus para MEDIR sem vazamento, porque as "
                         "respostas dele sao o gabarito")
    ap.add_argument("--praticas", type=int, default=PRATICAS_NA_RESPOSTA,
                    help=f"entradas de pratica na resposta (padrao {PRATICAS_NA_RESPOSTA})")
    ap.add_argument("--limiar-pratica", type=float, default=LIMIAR_PRATICA,
                    help=f"cosseno minimo da pratica (padrao {LIMIAR_PRATICA})")
    ap.add_argument("--max-candidatos", type=int, default=MAX_CANDIDATOS)
    ap.add_argument("--temperatura", type=float, default=0.2,
                    help="temperatura da decomposicao (padrao 0.2, a que foi medida em 29/11; "
                         "use 0 quando precisar repetir uma medicao)")
    ap.add_argument("--log", help="acrescenta o resultado completo a este arquivo .jsonl")
    a = ap.parse_args()
    res = pesquisar(a.pergunta, k=a.k, subarea=a.subarea, filtro=a.filtro,
                    usar_rerank=not a.sem_rerank, rerank_no_local=not a.rerank_nuvem,
                    decompor_pergunta=not a.sem_decomposicao,
                    avaliar_suficiencia=not a.sem_suficiencia, max_candidatos=a.max_candidatos,
                    temperatura=a.temperatura,
                    dois_niveis=a.dois_niveis or a.responder or a.pratica,
                    filtrar_estrutura=not a.sem_filtro_estrutura,
                    documentos=a.documentos,
                    paginas_por_documento=a.paginas_por_documento,
                    vizinhas=0 if a.sem_vizinhas else VIZINHAS,
                    gerar_resposta=a.responder or a.pratica,
                    usar_pratica=a.pratica, arquivos_pratica=a.pratica_arquivo,
                    excluir_fonte_pratica=a.pratica_excluir_fonte,
                    n_praticas=a.praticas, limiar_pratica=a.limiar_pratica)
    if a.log:
        with open(a.log, "a", encoding="utf-8") as f:
            f.write(json.dumps(res, ensure_ascii=False, default=str) + "\n")
    if a.json:
        print(json.dumps(res, ensure_ascii=False, default=str))
    else:
        imprimir(res)


if __name__ == "__main__":
    main()
