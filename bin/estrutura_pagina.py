#!/home/mateus/env_transporte/bin/python
# -*- coding: utf-8 -*-
"""estrutura_pagina.py - diz se um trecho de pagina do acervo e CONTEUDO ou ESTRUTURA do documento.

Por que este arquivo existe (medicao de 29/11/2026, rodada 2 do julgamento cego):
  O fluxo de decomposicao em subconsultas (bin/pesquisa_problema.py) achou os DOCUMENTOS certos e
  errou a PAGINA. Nas palavras do Mateus depois de julgar 92 trechos as cegas: "a maioria das
  respostas foi a referencia bibliografica, sem que lidasse com a resposta". Lendo os 131 "Nao
  serve" das duas rodadas, o padrao e sempre o mesmo: capa de livro ("Ennio Cascetta
  TRANSPORTATION SYSTEMS ANALYSIS Models and Applications Second Edition", julgada em 10 das 13
  perguntas e "Nao serve" nas 10), titulo de parte ("## PART I ## THEORY AND ESTIMATION OF
  BEHAVIORAL TRAVEL DEMAND MODELS", em 8 e "Nao serve" nas 8; as contagens foram conferidas no
  gabarito consolidado, o relatorio da tarde dizia 9 e 7), sumario com pontilhado, pagina de
  referencias bibliograficas, ficha catalografica e tabela crua de numeros. Trecho curto e tematico tem cosseno alto com
  subconsulta tematica, e por isso sobe.
  O filtro de ruido de OCR que ja existe (pesquisa_problema.e_ruido) nao pega nada disso, porque
  este texto e perfeitamente legivel. Faltava um filtro de ESTRUTURA, que e o que esta aqui.

Classes devolvidas:
  conteudo           - prosa, procedimento, formula com explicacao, tabela com rotulo. E o que se cita.
  sumario            - sumario e lista de figuras/tabelas (pontilhado ou titulo seguido de pagina)
  referencias        - pagina de bibliografia (densidade de autor-ano-periodico, sem prosa)
  capa_titulo        - capa, folha de rosto, ficha catalografica, pagina de direitos, 1a pagina de
                       artigo com so titulo, autores e filiacao
  cabecalho_solto    - titulo de parte ou de capitulo sozinho na pagina, sem frase nenhuma
  tabela_sem_rotulo  - despejo de numeros com rotulo insuficiente para entender ou citar
  indice_remissivo   - indice de assuntos no fim do livro (termo seguido de pagina)

Como as regras foram escolhidas: por MEDICAO contra os 191 trechos que o Mateus julgou as cegas
nas duas rodadas de 29/11/2026 (16 Responde, 44 Ajuda em parte, 131 Nao serve). O alvo dado pelo
Mateus era ZERO "Responde" perdido pelo filtro, e esse alvo manda nos limites: quando um limite
derrubava um "Responde", ele foi afrouxado, e o custo (algum "Nao serve" que escapa) esta medido
no relatorio da tarefa. Nenhum modelo de linguagem participa desta classificacao: sao contagens
sobre o texto, auditaveis uma a uma por quem ler a saida de --explicar.

Nao e filtro de qualidade e nao julga merito: diz apenas se a pagina e corpo do documento ou
aparato. Pagina classificada como estrutura NAO e apagada de lugar nenhum; a classificacao vive
num parquet lateral e a busca a usa como filtro.

Uso:
  estrutura_pagina.py --explicar "texto do trecho"        classifica um texto da linha de comando
  estrutura_pagina.py --gabarito                          mede contra os 191 trechos julgados
  python -c "import estrutura_pagina as e; e.classificar(texto, pagina=4)"
"""
import argparse
import json
import re
import sys
from collections import Counter
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ / "bin"))
import indice as ix  # noqa: E402  reusa _PAL/_VOG, a definicao de "palavra plausivel" de 22/11

CLASSES = ("conteudo", "sumario", "referencias", "capa_titulo", "cabecalho_solto",
           "tabela_sem_rotulo", "indice_remissivo")
ESTRUTURA = tuple(c for c in CLASSES if c != "conteudo")

# ------------------------------------------------------------------ limites, todos medidos
TOKENS_CABECALHO = 45        # acima disto a pagina ja tem texto demais para ser so um titulo
PONTILHADOS_SUMARIO = 3      # tres linhas com ".........." e sumario, nao coincidencia
LINHAS_TITULO_PAGINA = 4     # sumario sem pontilhado: "3.2 Alocacao de trafego   128"
DENSIDADE_CITACAO = 2.2      # citacoes por 100 tokens a partir da qual a pagina e bibliografia
CITACOES_MINIMAS = 4         # e preciso um numero absoluto tambem: 2 citacoes nao fazem pagina
NUMERICO_TABELA = 0.40      # proporcao de tokens que sao so numero
ROTULO_TABELA = 0.30       # proporcao de palavras reais abaixo da qual a tabela nao se entende
ENTRADAS_INDICE = 6          # linhas "termo, 23, 45" para chamar de indice remissivo
PAGINA_ARTIGO = 3            # frente de artigo mora nas tres primeiras paginas do arquivo
TOKENS_CAPA = 140            # pagina de direitos/ficha tem pouco texto
TOKENS_FRENTE = 230          # frente de artigo cabe o resumo, entao e maior que a ficha

_PONT = ".,;:()[]\"'`*|%/+-–—•"
_SENTENCA = re.compile(r"[a-zà-ÿ][^.!?\n]{25,}[.!?](?:\s|$)")
_PONTILHADO = re.compile(r"\.\s?\.\s?\.\s?\.[\s.]*")
_LINHA_TITULO_PAGINA = re.compile(
    r"^\s*\|?\s*(?:[A-ZÀ-Ÿ]?[\d.]{1,8}\s+)?[A-ZÀ-Ÿ][^|]{4,80}?\s+\d{1,4}\s*\|?\s*$")
_ENTRADA_INDICE = re.compile(r"^\s*[A-Za-zÀ-ÿ][A-Za-zÀ-ÿ\s,'\-()]{2,45},?\s+\d{1,4}"
                             r"(?:\s*[,-]\s*\d{1,4})*\s*$")
_REF_NUMERADA = re.compile(r"^\s*\[?\d{1,3}[\].)]\s+[A-ZÀ-Ÿ][A-Za-zÀ-ÿ'\-]+\s*,")

# Marcas de aparato editorial. Cada uma foi vista em pagina que o Mateus marcou "Nao serve".
_MARCAS_CAPA = (
    "all rights reserved", "todos os direitos reservados", "copyright national academy",
    "isbn", "issn", "library of congress", "ficha catalografica", "ficha catalográfica",
    "technical report documentation page", "this is a repository copy",
    "a thesis presented in partial", "a dissertation submitted",
    "dissertacao apresentada", "dissertação apresentada", "tese apresentada",
    "submitted in partial fulfillment", "available online at www.sciencedirect.com",
    "published by elsevier", "open access article under", "printed in the united states",
    "catalogacao na publicacao", "catalogação na publicação",
    "stable url", "this content downloaded from", "jstor is a not-for-profit",
    "all use subject to",
)
_MARCAS_FRENTE_ARTIGO = ("author(s):", "corresponding author", "e-mail address", "doi:",
                         "received ", "accepted ", "keywords:", "palavras-chave:", "abstract",
                         "source:", "peer-review under responsibility")

# Linha que comeca como entrada de bibliografia. A pagina de referencias se reconhece melhor pela
# ESTRUTURA DE LINHA que pela densidade de citacao: uma pagina de introducao de artigo tambem cita
# muito, mas no meio da frase, nao no comeco da linha. Os quatro padroes sao os que aparecem nas
# paginas de referencia que o Mateus marcou "Nao serve" em 29/11/2026.
_LINHA_REFERENCIA = (
    # "33. Persaud, B., C. Lyon" e "6. Merritt, E. Calibration". O sobrenome seguido de inicial e
    # OBRIGATORIO: sem ele, a regra confundia lista numerada de procedimento com bibliografia
    # (medido em 29/11: a pagina 348 do Manual de BRT, "1. Operacao no trafego misto; 2. ...",
    # que o Mateus marcou "Ajuda em parte", caia como referencias).
    re.compile(r"^\s*[\[(]?\d{1,3}[\].)]\s+[A-ZÀ-Ÿ][A-Za-zÀ-ÿ'’\-]{1,25}[,.]\s*"
               r"(?:[A-ZÀ-Ÿ]\.|[A-ZÀ-Ÿ][a-zà-ÿ]+,|[A-ZÀ-Ÿ][a-zà-ÿ]+\s+[A-ZÀ-Ÿ]\.)"),
    # "Persaud, B., C. Lyon" e "Arentze, T. A., Hofman, F." Depois da virgula exige INICIAL com
    # ponto, ou nome inteiro seguido de outra virgula. A versao primeira aceitava "Palavra, Outra "
    # e casava com qualquer linha de prosa que comecasse com adverbio e virgula.
    re.compile(r"^\s*[A-ZÀ-Ÿ][A-Za-zÀ-ÿ'’\-]{1,25},\s*(?:[A-ZÀ-Ÿ]\.(?:\s*[A-ZÀ-Ÿ]\.)*|"
               r"[A-ZÀ-Ÿ][a-zà-ÿ]+,|[A-ZÀ-Ÿ][a-zà-ÿ]+\s+[A-ZÀ-Ÿ]\.)"),
    re.compile(r"^\s*[A-ZÀ-Ÿ][A-Za-zÀ-ÿ\-\s.&]{1,45}\(\s*(?:19|20)\d{2}[a-z]?\s*\)"),
    re.compile(r"^\s*(?:\d{1,3}\.\s*)?[A-Z]{2,}[A-Z\-/]*\s*\(\s*(?:19|20)\d{2}"),
)
LINHAS_REFERENCIA_MINIMAS = 4   # quatro entradas seguidas fazem pagina de bibliografia
DENSIDADE_ALTA = 6.0            # margem medida: o maior valor entre os uteis do gabarito e 4,65
# So o PLURAL. Medido em 29/11: a pagina 1 de "Analise de Capacidade e Nivel de Servico de
# Segmentos Basicos de Rodovias" tem a linha "Referencia:" seguida da fonte (TRB 2000, HCM,
# capitulos 12, 13, 21 e 23) e recebeu nota RESPONDE do Mateus. Com o singular aceito aqui, essa
# pagina caia como bibliografia, e a meta da tarefa e zero "Responde" perdido.
_CABECA_REFERENCIA = re.compile(
    r"^\s*(#+\s*)?(REFER[EÊ]NCIAS(\s+BIBLIOGR[AÁ]FICAS?)?|REFERENCES|BIBLIOGRAFIA|"
    r"BIBLIOGRAPHY|OBRAS\s+CONSULTADAS|LITERATURE\s+CITED)\s*:?\s*$", re.I)
_CABECA_SUMARIO = re.compile(
    r"(SUM[AÁ]RIO|TABLE\s+OF\s+CONTENTS|CONTENTS|[IÍ]NDICE|LISTA\s+DE\s+(FIGURAS|TABELAS|"
    r"QUADROS|ILUSTRA[CÇ][OÕ]ES)|LIST\s+OF\s+(FIGURES|TABLES))", re.I)
_CABECA_INDICE = re.compile(r"^\s*(#+\s*)?([IÍ]NDICE\s+(REMISSIVO|DE\s+ASSUNTOS)|"
                            r"SUBJECT\s+INDEX|AUTHOR\s+INDEX|INDEX)\s*$", re.I | re.M)

# Padroes de citacao bibliografica. Contados, nao casados de uma vez: a pagina de referencias se
# reconhece pela DENSIDADE, e uma pagina de conteudo tambem cita (foi assim que o cabecalho de
# periodico "TRANSPORTES, v. XV, n. 1, p. 24-33, junho 2007" deixou de derrubar um "Responde": ele
# sozinho nao chega perto da densidade exigida).
_CITACAO = (
    re.compile(r"[A-ZÀ-Ÿ][A-Za-zÀ-ÿ'\-]{2,},\s+[A-ZÀ-Ÿ]\.(\s*[A-ZÀ-Ÿ]\.)*"),   # Persaud, B. C.
    re.compile(r"\(\s*(19|20)\d{2}[a-z]?\s*\)"),                                # (2004)
    re.compile(r"\b(19|20)\d{2}[a-z]?\s*[.,;]"),                                # 2004.
    re.compile(r"\bpp?\.\s*\d+\s*[-–]\s*\d+"),                                  # pp. 41-51
    re.compile(r"\bvol\.?\s*\d+|\bno\.?\s*\d+\s*[,(]", re.I),                   # Vol. 17, No. 3
    re.compile(r"\bet\s+al\b", re.I),
    re.compile(r"\b(doi|https?://|www\.)", re.I),
    re.compile(r"\b(Dispon[ií]vel\s+em|Available\s+at|Retrieved\s+from|Acesso\s+em)\b", re.I),
    re.compile(r"\b(Transportation\s+Research|Journal\s+of|Transportation\s+Science|"
               r"Procedia|Research\s+Record|Transport\s+Policy|Transportation\s+Letters)\b"),
)


def medir(texto, pagina=0, paginas_doc=0):
    """Todas as contagens que as regras usam. Separado da decisao de proposito: o --explicar
    imprime isto, e assim qualquer classificacao pode ser conferida a mao."""
    t = (texto or "")
    linhas = [x.strip() for x in t.splitlines() if x.strip()]
    tk = re.sub(r"\s+", " ", t).strip().split()
    limpos = [x.strip(_PONT) for x in tk]
    reais = [x for x in limpos if x and ix._PAL.match(x) and ix._VOG.search(x)]
    sep = set("|-+=_*:;.,")
    uteis = [x for x in tk if not set(x) <= sep]
    num = sum(1 for x in tk if re.fullmatch(r"[\d.,;:%()\[\]/+–—-]+", x))
    maiusculas = sum(1 for x in limpos if len(x) > 1 and x.isupper())
    cit = sum(len(p.findall(t)) for p in _CITACAO)
    # Marca de aparato editorial e procurada no texto com os espacos NORMALIZADOS: a quebra de
    # linha do PDF parte frases como "A Thesis\nPresented in Partial Fulfillment" e, sem isto, a
    # capa da tese de matriz OD por APC (que o Mateus marcou "Nao serve" em 4 perguntas) escapava.
    baixo = re.sub(r"\s+", " ", t).lower()
    return {
        "tokens": len(tk),
        "tokens_uteis": len(uteis),
        "linhas": len(linhas),
        "palavras_reais": len(reais) / len(tk) if tk else 0.0,
        "n_palavras_reais": len(reais),
        "numerico": num / len(tk) if tk else 0.0,
        "maiusculas": maiusculas / len(limpos) if limpos else 0.0,
        "linhas_tabela": sum(1 for x in linhas if x.count("|") >= 2),
        "sentencas": len(_SENTENCA.findall(t)),
        "pontilhados": sum(1 for x in linhas if _PONTILHADO.search(x)),
        "linhas_titulo_pagina": sum(1 for x in linhas if _LINHA_TITULO_PAGINA.match(x)),
        "entradas_indice": sum(1 for x in linhas if _ENTRADA_INDICE.match(x)),
        "refs_numeradas": sum(1 for x in linhas if _REF_NUMERADA.match(x)),
        "linhas_referencia": sum(1 for x in linhas if any(p.match(x) for p in _LINHA_REFERENCIA)),
        "citacoes": cit,
        "densidade_citacao": cit / (len(tk) / 100) if tk else 0.0,
        "cabeca_referencia": any(_CABECA_REFERENCIA.match(x) for x in linhas[:4]),
        "titulo_referencia": any(_CABECA_REFERENCIA.match(x) for x in linhas),
        "cabeca_sumario": bool(_CABECA_SUMARIO.search("\n".join(linhas[:4]))),
        "cabeca_indice": bool(_CABECA_INDICE.search("\n".join(linhas[:3]))),
        "marcas_capa": [m for m in _MARCAS_CAPA if m in baixo],
        "marcas_frente": [m for m in _MARCAS_FRENTE_ARTIGO if m in baixo],
        "pagina": int(pagina or 0),
        "paginas_doc": int(paginas_doc or 0),
    }


def classificar(texto, pagina=0, paginas_doc=0, m=None):
    """Devolve (classe, motivo, medidas). Ordem das regras e deliberada: o que e inequivoco
    (pontilhado de sumario, cabecalho de referencias) decide antes do que e estatistico."""
    m = m or medir(texto, pagina, paginas_doc)

    # 1. SUMARIO. Pontilhado de sumario nao aparece em prosa. Tres linhas e o limite: uma linha
    #    com reticencias longas acontece em citacao truncada.
    if m["pontilhados"] >= PONTILHADOS_SUMARIO:
        return "sumario", f"{m['pontilhados']} linhas com pontilhado de sumario", m
    if m["cabeca_sumario"] and (m["pontilhados"] >= 1 or m["linhas_titulo_pagina"] >= 2):
        return "sumario", "titulo de sumario/lista de figuras com linhas de titulo mais pagina", m
    if (m["linhas_titulo_pagina"] >= LINHAS_TITULO_PAGINA and m["sentencas"] == 0
            and m["linhas"] >= LINHAS_TITULO_PAGINA):
        return "sumario", (f"{m['linhas_titulo_pagina']} linhas do tipo 'titulo ... numero de "
                           "pagina' e nenhuma frase completa"), m

    # 2. INDICE REMISSIVO. Termo seguido de pagina, muitas vezes, sem frase.
    if m["entradas_indice"] >= ENTRADAS_INDICE and m["sentencas"] == 0:
        return "indice_remissivo", (f"{m['entradas_indice']} entradas do tipo 'termo, 12, 45' sem "
                                    "frase completa"), m
    if m["cabeca_indice"] and m["entradas_indice"] >= 3:
        return "indice_remissivo", "titulo de indice remissivo com entradas termo-pagina", m

    # 3. REFERENCIAS. Quatro portas, da mais segura para a mais estatistica.
    if m["cabeca_referencia"] and m["citacoes"] >= 2:
        return "referencias", "pagina comeca com titulo de referencias e tem citacoes", m
    if m["refs_numeradas"] >= 3:
        return "referencias", f"{m['refs_numeradas']} linhas numeradas de bibliografia", m
    if m["linhas_referencia"] >= LINHAS_REFERENCIA_MINIMAS:
        return "referencias", (f"{m['linhas_referencia']} linhas comecam como entrada de "
                               "bibliografia (autor, ano, periodico)"), m
    if m["titulo_referencia"] and m["linhas_referencia"] >= 2:
        return "referencias", ("titulo 'Referencias' no meio da pagina seguido de entradas de "
                               "bibliografia"), m
    # Densidade alta de citacao. Limite 6,0 por 100 tokens porque o maior valor entre os 60
    # trechos UTEIS do gabarito e 4,65 (pagina 1 de "Analise de Capacidade e Nivel de Servico",
    # nota Responde). Exige tambem duas linhas em forma de entrada, para nao confundir com
    # introducao de artigo, que cita muito mas no meio da frase.
    if (m["citacoes"] >= 8 and m["densidade_citacao"] >= DENSIDADE_ALTA
            and m["linhas_referencia"] >= 2):
        return "referencias", (f"{m['citacoes']} citacoes em {m['tokens']} tokens "
                               f"({m['densidade_citacao']:.1f} por 100)"), m
    if (m["citacoes"] >= CITACOES_MINIMAS
            and m["densidade_citacao"] >= DENSIDADE_CITACAO
            and m["sentencas"] <= max(1, m["tokens"] // 120)):
        return "referencias", (f"{m['citacoes']} citacoes em {m['tokens']} tokens "
                               f"({m['densidade_citacao']:.1f} por 100) com "
                               f"{m['sentencas']} frase(s) completa(s)"), m

    # 4. CABECALHO SOLTO. Pagina com um titulo e nada mais: nenhuma frase completa e pouco texto.
    #    Pega "## PART I ## THEORY AND ESTIMATION...", capa de livro so com titulo e autor, e
    #    titulo de parte. Nao pega a pagina 1 de "Analise de Capacidade e Nivel de Servico"
    #    (nota Responde do Mateus), que tem 3 frases terminadas.
    #    Excecao medida: trecho com linhas de tabela (dois ou mais "|") NAO e cabecalho solto,
    #    e tabela. A pagina 19 de "Procedimentos praticos para calculo da capacidade viaria",
    #    que o Mateus marcou "Ajuda em parte", tem so o titulo e o cabecalho de uma tabela de
    #    niveis de servico porque o corpo da tabela se perdeu na extracao; sem esta excecao ela
    #    caia como cabecalho. Quem decide sobre tabela e a regra 6, logo abaixo.
    if (m["tokens_uteis"] <= TOKENS_CABECALHO and m["sentencas"] == 0
            and m["linhas_tabela"] < 2):
        return "cabecalho_solto", (f"{m['tokens_uteis']} tokens e nenhuma frase completa: titulo "
                                   "ou cabecalho sozinho na pagina"), m

    # 5. CAPA / FOLHA DE ROSTO / FICHA. Aparato editorial explicito e pouco texto.
    #    A exigencia de no maximo uma frase completa nao e enfeite: varias editoras estampam
    #    "Copyright National Academy of Sciences. All rights reserved." ou "This content
    #    downloaded from ..." em TODA pagina do PDF, e sem ela paginas de conteudo curtas do
    #    Handbook of Transportation Engineering e de A Policy on Geometric Design caiam como capa
    #    (medido em 29/11 sobre a amostra do acervo inteiro).
    if m["marcas_capa"] and m["tokens"] <= TOKENS_CAPA and m["sentencas"] <= 1:
        return "capa_titulo", ("aparato editorial (" + ", ".join(m["marcas_capa"][:3])
                               + f") em pagina de {m['tokens']} tokens"), m
    # Primeira pagina de artigo: titulo, autores, filiacao, resumo e o rodape do periodico. O
    # texto util dessa pagina e o resumo, que repete o titulo; o metodo esta nas paginas de dentro.
    if (m["pagina"] and m["pagina"] <= PAGINA_ARTIGO and m["tokens"] <= TOKENS_FRENTE
            and len(m["marcas_frente"]) >= 2):
        return "capa_titulo", ("primeira pagina de artigo com titulo, autores e filiacao ("
                               + ", ".join(m["marcas_frente"][:3]) + ")"), m

    # 6. TABELA SEM ROTULO. Numero demais e rotulo de menos para entender ou citar.
    #    O limite ficou alto de proposito: tabela de capacidade e de nivel de servico e material
    #    de trabalho do Mateus e nao pode cair (mesma licao do filtro de ruido de 29/11).
    if (m["numerico"] >= NUMERICO_TABELA and m["palavras_reais"] < ROTULO_TABELA
            and m["sentencas"] <= 1):
        return "tabela_sem_rotulo", (f"{m['numerico']:.0%} dos tokens sao numero puro e so "
                                     f"{m['palavras_reais']:.0%} de palavras reais"), m
    return "conteudo", "", m


def e_estrutura(texto, pagina=0, paginas_doc=0):
    c, motivo, _ = classificar(texto, pagina, paginas_doc)
    return c != "conteudo", c, motivo


# --------------------------------------------------------------------------- linha de comando
def _medir_gabarito():
    """Mede o classificador contra os 191 trechos julgados as cegas pelo Mateus."""
    alvo = Path("/mnt/nvme_lexar/pesquisa_problema_20261129/v2/logs/gabarito.json")
    if not alvo.exists():
        sys.exit(f"ERRO: {alvo} nao existe (rode v2/logs/gabarito.py).")
    g = [x for x in json.loads(alvo.read_text(encoding="utf-8")) if x["nota"]]
    tab = Counter()
    perdidos = []
    for x in g:
        c, motivo, _ = classificar(x["trecho"], x["pagina"])
        tab[(x["nota"], c)] += 1
        if c != "conteudo" and x["nota"] in ("Responde", "Ajuda em parte"):
            perdidos.append((x["nota"], c, motivo, x))
    print(f"{len(g)} trechos julgados")
    notas = ("Responde", "Ajuda em parte", "Nao serve")
    print(f"{'nota':16} {'conteudo':>9} " + " ".join(f"{c[:11]:>12}" for c in ESTRUTURA))
    for n in notas:
        tot = sum(v for (nn, _), v in tab.items() if nn == n)
        print(f"{n:16} {tab[(n, 'conteudo')]:9} "
              + " ".join(f"{tab[(n, c)]:12}" for c in ESTRUTURA) + f"   (total {tot})")
    tirados = sum(v for (n, c), v in tab.items() if c != "conteudo" and n == "Nao serve")
    ruins = sum(v for (n, _), v in tab.items() if n == "Nao serve")
    print(f"\n'Nao serve' tirados pelo filtro: {tirados} de {ruins} ({tirados / ruins:.1%})")
    print(f"uteis perdidos: {len(perdidos)} "
          f"(Responde {sum(1 for p in perdidos if p[0] == 'Responde')}, "
          f"Ajuda em parte {sum(1 for p in perdidos if p[0] == 'Ajuda em parte')})")
    for nota, c, motivo, x in perdidos:
        print(f"  [{nota}] -> {c}: {motivo}")
        print(f"      q{x['q']:02d} p{x['pagina']} {str(x['titulo'])[:70]}")
        print("      " + re.sub(r"\s+", " ", x["trecho"])[:160])
    return perdidos


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("texto", nargs="?", default="")
    ap.add_argument("--pagina", type=int, default=0)
    ap.add_argument("--explicar", action="store_true", help="imprime todas as medidas")
    ap.add_argument("--gabarito", action="store_true",
                    help="mede contra os 191 trechos julgados pelo Mateus")
    a = ap.parse_args()
    if a.gabarito:
        _medir_gabarito()
        return
    if not a.texto:
        sys.exit("informe o texto do trecho ou use --gabarito")
    c, motivo, m = classificar(a.texto, a.pagina)
    print(f"classe: {c}" + (f"  ({motivo})" if motivo else ""))
    if a.explicar:
        for k, v in m.items():
            print(f"  {k:22} {v}")


if __name__ == "__main__":
    main()
