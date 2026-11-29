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

Uso:
  pesquisa_problema.py "<pergunta>" [-k 8] [--json] [--subarea a,b] [--sem-rerank]
                       [--sem-decomposicao] [--sem-suficiencia] [--log arquivo.jsonl]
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


def buscar_muitas(consultas, colecoes, k=K_POR_SUBCONSULTA, por_documento=POR_DOCUMENTO, filtro=None):
    """consultas: lista de dicts {"id","texto"}. Devolve {id: [trechos ordenados]}.

    Por que nao chamar bin/consulta_acervo.py uma vez por subconsulta: ele e script de linha de
    comando (executa no import) e, pior, abriria as 22 tabelas LanceDB a cada chamada. Aqui as
    tabelas sao abertas UMA vez e consultadas com todos os vetores, e a lista de consultas vai ao
    embedder numa chamada so. A regra de deduplicacao copiada dele (uma linha por pagina, no
    maximo por_documento trechos do mesmo arquivo) e a licao de 22/09 e 22/11 e nao muda aqui."""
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


def reordenar(pergunta, cands):
    """Reordena pela pergunta ORIGINAL. Devolve (lista_ordenada, info).
    Falha total da nuvem: devolve a ordem local, com aviso explicito no campo info['aviso']."""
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
        aviso = (f"[rerank] NAO APLICADO ({chamadas['falha_geral'] or f'HTTP {st}'}"
                 + (", filtro de conteudo da NVIDIA" if st == 422 else "") +
                 "): resultado na ORDEM LOCAL de similaridade")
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


# ------------------------------------------------------------------------------------ fluxo
def pesquisar(pergunta, k=8, subarea="", filtro=None, usar_rerank=True, decompor_pergunta=True,
              avaliar_suficiencia=True, max_candidatos=MAX_CANDIDATOS, temperatura=0.2):
    t_inicio = time.monotonic()
    tempos = {}
    disp = colecoes_disponiveis()
    alvo = [f"ref40_{s.strip()}" for s in subarea.split(",") if s.strip()] or disp
    falta = [c for c in alvo if c not in disp]
    if falta:
        sys.exit(f"ERRO: colecao inexistente {falta}. Disponiveis: {', '.join(d[6:] for d in disp)}")
    if not alvo:
        sys.exit("ERRO: nenhuma colecao ref40_* indexada.")

    # a) DECOMPOR
    subconsultas, tentativas = [], []
    suficiencia = []
    if decompor_pergunta:
        t0 = time.monotonic()
        d, tentativas = decompor(pergunta, temperatura)
        tempos["decompor"] = round(time.monotonic() - t0, 2)
        subconsultas = d["subconsultas"]
        suficiencia = d["suficiencia"]

    consultas = [{"id": "original", "texto": pergunta, "foco": "pergunta original", "lingua": "pt"}]
    for n, s in enumerate(subconsultas, 1):
        consultas.append({"id": f"s{n}pt", "texto": s["pt"], "foco": s["foco"], "lingua": "pt"})
        consultas.append({"id": f"s{n}en", "texto": s["en"], "foco": s["foco"], "lingua": "en"})

    # b) BUSCAR
    t0 = time.monotonic()
    por_consulta = buscar_muitas(consultas, alvo, filtro=filtro)
    uniao = unir(por_consulta, [c["id"] for c in consultas])
    tempos["buscar"] = round(time.monotonic() - t0, 2)

    # c) LIMPAR
    mantidos, descartados = limpar(uniao)
    taxa = len(descartados) / len(uniao) if uniao else 0.0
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
        cands, rerank_info = reordenar(pergunta, cands)
        tempos["rerank"] = round(time.monotonic() - t0, 2)
    top = cands[:k]

    # e) JULGAR SUFICIENCIA
    veredito = {"veredito": "nao_avaliado", "lacunas": [], "comentario": "nao pedido"}
    if avaliar_suficiencia and top:
        t0 = time.monotonic()
        veredito = julgar_suficiencia(pergunta, suficiencia or [pergunta], top[:8])
        tempos["suficiencia"] = round(time.monotonic() - t0, 2)

    return {"pergunta": pergunta,
            "colecoes": len(alvo),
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
    ap.add_argument("--sem-decomposicao", action="store_true",
                    help="busca so a pergunta original (serve de controle na medicao)")
    ap.add_argument("--sem-suficiencia", action="store_true", help="nao julga a cobertura")
    ap.add_argument("--max-candidatos", type=int, default=MAX_CANDIDATOS)
    ap.add_argument("--temperatura", type=float, default=0.2,
                    help="temperatura da decomposicao (padrao 0.2, a que foi medida em 29/11; "
                         "use 0 quando precisar repetir uma medicao)")
    ap.add_argument("--log", help="acrescenta o resultado completo a este arquivo .jsonl")
    a = ap.parse_args()
    res = pesquisar(a.pergunta, k=a.k, subarea=a.subarea, filtro=a.filtro,
                    usar_rerank=not a.sem_rerank, decompor_pergunta=not a.sem_decomposicao,
                    avaliar_suficiencia=not a.sem_suficiencia, max_candidatos=a.max_candidatos,
                    temperatura=a.temperatura)
    if a.log:
        with open(a.log, "a", encoding="utf-8") as f:
            f.write(json.dumps(res, ensure_ascii=False, default=str) + "\n")
    if a.json:
        print(json.dumps(res, ensure_ascii=False, default=str))
    else:
        imprimir(res)


if __name__ == "__main__":
    main()
