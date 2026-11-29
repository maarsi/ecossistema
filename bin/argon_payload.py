#!/home/mateus/env_transporte/bin/python
# -*- coding: utf-8 -*-
"""argon_payload.py - monta POR SCRIPT o pacote que vai ao auditor (Argon).

POR QUE EXISTE. Ate 29/11/2026 o material de auditoria era montado a mao, no corpo da chamada.
Montado a mao, ele sai com tres coisas que estragam a auditoria, e as tres entram sem ninguem
querer:

  1. a JUSTIFICATIVA do executor ("ajustei beta_custo porque o sinal ficou errado"). O auditor
     passa a auditar a explicacao e nao o resultado, e explicacao e exatamente o que o executor
     escreve melhor.
  2. a CONCLUSAO propria ("o modelo esta calibrado"). Auditor que le a conclusao do auditado
     tende a concordar com ela, e a auditoria passa a medir cortesia. E a mesma regra que ja
     existe em argon_core.auditar_metodologia (antiancoragem), agora aplicada por codigo e nao
     por lembrete.
  3. o PEDIDO INDUTIVO ("confira se esta bom e aprove"). Pedido que sugere a resposta recebe a
     resposta sugerida.

Montar por script resolve porque o script nao tem vontade de defender o proprio trabalho. O que
entra no pacote esta na lista CAMPOS_MANTIDOS; o que sai esta em CAMPOS_RETIRADOS; e o pacote
termina com a secao "O QUE NAO ESTA NESTE PACOTE", para o auditor saber que a ausencia foi
deliberada e nao esquecimento.

O QUE O PACOTE MANTEM
  tipo de modelo, unidade espacial, horizonte
  estatisticas AGREGADAS da entrada (nunca registro individual)
  parametros estimados, com UNIDADE, erro padrao e estatistica t quando declarados
  metricas de ajuste
  premissas declaradas, cada uma com valor adotado E fonte
  faixas de aceitacao fornecidas pelo projeto, cada uma com a fonte

O QUE O PACOTE RECUSA, e recusa em vez de avisar
  coluna identificadora de nivel FORTE (bloqueia o pacote inteiro)
  texto com marca pessoal (bloqueia)
  registro individual colado dentro de campo de texto (bloqueia)
  tabela de "parametros" com linhas demais, que e microdado com outro nome (bloqueia)
  coluna identificadora de nivel FRACO (a coluna sai do agregado; o pacote segue)
  celula de contagem menor que a minima (o extremo da coluna sai do agregado; o pacote segue)

O DETECTOR E O DE bin/ciencia_liberar.py, IMPORTADO E NAO COPIADO. Aquele arquivo tem os dois
niveis por medicao, nao por gosto: numa varredura de 563 tabelas a lista unica marcou 122
arquivos e 36 de cada 40 marcas eram nome de via, de municipio e de terminal. Copiar a expressao
regular para ca criaria dois detectores que divergem na primeira correcao de um deles.

A ASSIMETRIA DOS NIVEIS AQUI. Em ciencia_liberar, --varrer usa so o FORTE e --origem/--candidato
usa os dois. Aqui o destino e a NUVEM, que e mais exposto que a pasta do Claude Science, entao os
dois niveis valem: FORTE bloqueia e FRACO tira a coluna do agregado. Tirar uma coluna de um
agregado custa quase nada; descobrir depois que 'nome_motorista' foi para a nuvem nao se desfaz.

USO
  argon_payload.py --descritor caso.json [--saida pacote.txt] [--manifesto m.json] [--json]
  argon_payload.py --exemplo              imprime um descritor de exemplo, comentado
  argon_payload.py --autoteste            casos sinteticos, com as recusas esperadas

O descritor e JSON. Caminho de arquivo dentro dele e relativo ao proprio descritor.
Codigo de saida: 0 pacote montado, 1 pacote RECUSADO, 2 erro de uso.
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import importlib.util
import json
import math
import re
import sys
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
CELULA_MINIMA = 5          # mesmo piso de controle de divulgacao de ciencia_liberar.py
LINHAS_MAX_PARAMETROS = 500  # acima disso, "tabela de parametros" e microdado com outro nome
CATEGORIAS_MAX = 12        # coluna de texto com no maximo isso e categoria, nao identificador

CAMPOS_MANTIDOS = ("tipo_modelo", "unidade_espacial", "horizonte", "premissas", "faixas",
                   "parametros", "metricas", "entradas")
CAMPOS_RETIRADOS = ("justificativa", "defesa", "conclusao", "pedido", "observacoes_do_executor",
                    "comentarios", "recomendacao", "parecer_proprio", "avaliacao_propria")


# ------------------------------------------------------------- detector importado, nao copiado

def _carregar_ciencia():
    """Importa bin/ciencia_liberar.py pelo caminho. Importado por caminho porque aquele arquivo
    e um programa de linha de comando e nao um pacote instalado; o que se quer dele sao as tres
    expressoes regulares medidas (IDENT_FORTE, IDENT_FRACO, PESSOAL_NO_TEXTO) e COLUNAS_CONTAGEM."""
    p = RAIZ / "bin" / "ciencia_liberar.py"
    if not p.is_file():
        raise SystemExit(f"ERRO: {p} nao existe. O detector de identificador vive la e NAO e "
                         "copiado para ca de proposito: dois detectores divergem na primeira "
                         "correcao de um deles.")
    spec = importlib.util.spec_from_file_location("ciencia_liberar", p)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    for nome in ("IDENT_FORTE", "IDENT_FRACO", "PESSOAL_NO_TEXTO", "COLUNAS_CONTAGEM",
                 "ler_tabela"):
        if not hasattr(mod, nome):
            raise SystemExit(f"ERRO: {p} nao expoe {nome}. O detector mudou de forma; conferir "
                             "antes de montar pacote para a nuvem.")
    return mod


CIENCIA = _carregar_ciencia()


# --------------------------------------------------------------- deteccao de defesa e conclusao
#
# Tres familias de marca, e elas nao sao sinonimos: defesa explica o que o executor fez,
# conclusao entrega o veredito, pedido indutivo sugere a resposta. A separacao importa porque o
# relatorio precisa dizer QUAL das tres saiu, para o executor aprender onde ele escorrega.
#
# A deteccao e por FRASE e nao por campo. Campo inteiro de texto livre so existe em descritor mal
# preenchido; o caso comum e uma frase de defesa escondida no meio de uma fonte legitima
# ("IBGE 2022, mas ajustei para 2026 porque o censo esta velho").

MARCA_DEFESA = re.compile(
    r"\b(?:ajust(?:ei|amos|ado para)|calibr(?:ei|amos)\s+(?:na\s+mao|manualmente)|"
    r"forc(?:ei|amos)|decid(?:i|imos)|opt(?:ei|amos)|preferi|"
    r"tive\s+que|precisei|resolvi|corrigi\s+a\s+mao|mexi\s+(?:em|no|na))\b"
    r"|\bporque\b|\bpois\s+(?:o|a|os|as)\b|\bja\s+que\b|\buma\s+vez\s+que\b"
    r"|\bpor\s+(?:isso|esse\s+motivo|essa\s+razao)\b|\bo\s+motivo\s+(?:foi|e)\b",
    re.IGNORECASE)

MARCA_CONCLUSAO = re.compile(
    r"\bconclu(?:i|imos|i-se|sao|soes)\b"
    r"|\bportanto\b|\blogo\s+o\s+modelo\b"
    r"|\b(?:modelo|resultado|matriz|calibracao|alocacao|ajuste)\s+(?:esta|ficou|foi)\s+"
    r"(?:calibrad[oa]|validad[oa]|aprovad[oa]|consistente|adequad[oa]|satisfatori[oa]|bo[am])"
    r"|\bpode\s+ser\s+usad[oa]\b|\bpronto\s+para\s+uso\b"
    r"|\besta\s+(?:tudo\s+)?(?:certo|correto|ok)\b"
    r"|\bresultad(?:o|os)\s+(?:satisfatori|consistent|aderent)"
    r"|\bem\s+nossa\s+(?:opiniao|avaliacao)\b|\bacredit(?:o|amos)\s+que\b"
    r"|\bentendemos\s+que\b",
    re.IGNORECASE)

MARCA_PEDIDO = re.compile(
    r"\b(?:confir(?:a|me|em)|verifiqu(?:e|em)\s+se\s+(?:esta|ficou)|valid(?:e|em)\s+(?:isso|o\s+modelo)|"
    r"pod(?:e|em)\s+(?:aprovar|confirmar)|aprov(?:e|em)|"
    r"(?:esta|ficou)\s+(?:bom|ok|certo|adequado)\s*\?|"
    r"concord(?:a|am)\s*\?|"
    r"o\s+que\s+(?:voce|vocês|voces)\s+ach(?:a|am)|"
    r"d[ae]\s+(?:seu\s+)?aval|precisamos\s+do\s+(?:seu\s+)?aval)\b",
    re.IGNORECASE)

FAMILIAS = (("defesa do executor", MARCA_DEFESA),
            ("conclusao propria", MARCA_CONCLUSAO),
            ("pedido indutivo", MARCA_PEDIDO))


def _frases(texto: str) -> list[str]:
    """Quebra em frases por pontuacao forte e por quebra de linha. Imperfeito por natureza
    (abreviacao, numero com ponto), e esta do lado seguro: frase longa demais e tratada como uma
    frase so, o que no maximo RETIRA mais do que o necessario. Retirar demais de um pacote de
    auditoria e perda de contexto; deixar passar defesa e perda da auditoria."""
    partes = re.split(r"(?<=[.;!?])\s+|\n+", str(texto))
    return [p.strip() for p in partes if p.strip()]


def limpar_texto(texto: str) -> tuple[str, list[tuple[str, str]]]:
    """Devolve (texto_limpo, [(familia, frase_retirada), ...])."""
    mantidas, tiradas = [], []
    for f in _frases(texto):
        achou = ""
        for familia, padrao in FAMILIAS:
            if padrao.search(_sem_acento(f)):
                achou = familia
                break
        if achou:
            tiradas.append((achou, f))
        else:
            mantidas.append(f)
    return " ".join(mantidas), tiradas


def _sem_acento(s: str) -> str:
    import unicodedata
    n = unicodedata.normalize("NFKD", str(s))
    return "".join(c for c in n if not unicodedata.combining(c))


# Registro individual colado dentro de campo de texto. E o caminho de vazamento mais provavel de
# todos, porque nao parece arquivo: e um "trecho de exemplo" no meio da descricao.
def parece_registro_individual(texto: str) -> str:
    linhas = [l for l in str(texto).splitlines() if l.strip()]
    if len(linhas) < 3:
        return ""
    sep = 0
    for l in linhas:
        if max(l.count(","), l.count(";"), l.count("\t"), l.count("|")) >= 3:
            sep += 1
    if sep >= 3:
        return (f"{sep} linhas com 3 ou mais separadores: parece tabela de registro colada em "
                "campo de texto")
    return ""


# ------------------------------------------------------------------------ agregacao de entrada

def _numero(v):
    if v is None:
        return None
    s = str(v).strip()
    if not s:
        return None
    s = s.replace(" ", "")
    if s.count(",") == 1 and s.count(".") == 0:
        s = s.replace(",", ".")
    elif s.count(",") and s.count("."):
        s = s.replace(",", "") if s.rfind(".") > s.rfind(",") else s.replace(".", "").replace(",", ".")
    try:
        x = float(s)
    except ValueError:
        return None
    return None if math.isnan(x) or math.isinf(x) else x


def _quantil(ordenados: list[float], q: float) -> float:
    if not ordenados:
        return float("nan")
    i = (len(ordenados) - 1) * q
    lo, hi = int(math.floor(i)), int(math.ceil(i))
    if lo == hi:
        return ordenados[lo]
    return ordenados[lo] + (ordenados[hi] - ordenados[lo]) * (i - lo)


def agregar_tabela(caminho: Path, celula_minima: int = CELULA_MINIMA) -> dict:
    """Le a tabela e devolve SO agregado. Nenhum valor de linha individual sai daqui, com uma
    excecao declarada: coluna de texto com no maximo CATEGORIAS_MAX valores distintos e tratada
    como CATEGORIA e sai com a contagem por categoria, porque sem isso o auditor nao sabe nem
    quais modos existem no modelo. Categoria com contagem abaixo da celula minima tem a contagem
    suprimida e substituida por '<{celula_minima}'."""
    cols, linhas = CIENCIA.ler_tabela(caminho)
    if cols is None:
        return {"erro": "formato nao reconhecido pelo leitor de tabela (csv, tsv, txt, xlsx)"}
    r = {"linhas": len(linhas), "colunas_total": len(cols), "colunas": [],
         "bloqueios": [], "retirados": []}

    for c in cols:
        if CIENCIA.IDENT_FORTE.search(str(c)):
            r["bloqueios"].append(f"coluna identificadora FORTE: '{c}'")
    for i, c in enumerate(cols):
        nome = str(c)
        if CIENCIA.IDENT_FORTE.search(nome):
            continue  # ja bloqueou; nao agregar nem para contar
        if CIENCIA.IDENT_FRACO.search(nome):
            r["retirados"].append(f"coluna '{nome}' fora do agregado: nome ambiguo neste dominio "
                                  "(nivel FRACO do detector), e o destino e a nuvem")
            continue
        brutos = [l[i] for l in linhas if i < len(l)]
        presentes = [v for v in brutos if v not in (None, "")]
        nulos = len(brutos) - len(presentes)
        nums = [_numero(v) for v in presentes]
        nums = [v for v in nums if v is not None]
        if presentes and len(nums) >= 0.9 * len(presentes) and nums:
            o = sorted(nums)
            media = sum(o) / len(o)
            dp = (sum((x - media) ** 2 for x in o) / (len(o) - 1)) ** 0.5 if len(o) > 1 else 0.0
            d = {"coluna": nome, "tipo": "numerica", "n": len(o), "nulos": nulos,
                 "min": o[0], "p05": _quantil(o, 0.05), "mediana": _quantil(o, 0.5),
                 "media": media, "p95": _quantil(o, 0.95), "max": o[-1],
                 "desvio_padrao": dp, "soma": sum(o)}
            if CIENCIA.COLUNAS_CONTAGEM.search(nome):
                peq = [x for x in o if 0 < x < celula_minima]
                if peq:
                    d["min"] = f"<{celula_minima}"
                    d["p05"] = f"<{celula_minima}"
                    d["celulas_pequenas"] = len(peq)
                    r["retirados"].append(
                        f"coluna de contagem '{nome}': {len(peq)} celula(s) abaixo de "
                        f"{celula_minima}; minimo e p05 suprimidos (controle de divulgacao)")
            r["colunas"].append(d)
            continue

        # texto
        textos = [str(v) for v in presentes]
        distintos = sorted(set(textos))
        if len(textos) >= 20:
            unic = len(distintos) / len(textos)
            comp = sum(len(v) for v in textos) / len(textos)
            if unic > 0.8 and comp > 12:
                corrob = sum(1 for v in textos if CIENCIA.PESSOAL_NO_TEXTO.search(v))
                if corrob > max(3, len(textos) * 0.05):
                    r["bloqueios"].append(
                        f"coluna '{nome}': texto com marca pessoal em {corrob} valores")
                else:
                    r["retirados"].append(
                        f"coluna '{nome}' fora do agregado: texto livre de alta unicidade "
                        f"(unicidade {unic:.2f}, comprimento medio {comp:.0f}) sem marca pessoal; "
                        "no destino nuvem isso sai por precaucao")
                continue
        if len(distintos) <= CATEGORIAS_MAX:
            cont = {}
            for v in textos:
                cont[v] = cont.get(v, 0) + 1
            cont = {k: (v if v >= celula_minima else f"<{celula_minima}")
                    for k, v in sorted(cont.items(), key=lambda kv: -kv[1])}
            r["colunas"].append({"coluna": nome, "tipo": "categorica", "n": len(textos),
                                 "nulos": nulos, "categorias": cont})
        else:
            r["retirados"].append(
                f"coluna '{nome}' fora do agregado: {len(distintos)} valores distintos de texto, "
                f"acima do limite de {CATEGORIAS_MAX} para tratar como categoria")
    return r


def sha256(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


# ------------------------------------------------------------------------------ montagem

def _tabela_texto(cabecalho: list[str], linhas: list[list[str]]) -> list[str]:
    larg = [max(len(cabecalho[i]), *(len(str(l[i])) for l in linhas)) if linhas
            else len(cabecalho[i]) for i in range(len(cabecalho))]
    out = ["  " + "  ".join(cabecalho[i].ljust(larg[i]) for i in range(len(cabecalho))),
           "  " + "  ".join("-" * larg[i] for i in range(len(cabecalho)))]
    for l in linhas:
        out.append("  " + "  ".join(str(l[i]).ljust(larg[i]) for i in range(len(cabecalho))))
    return out


def _fmt(x) -> str:
    if isinstance(x, float):
        if x == int(x) and abs(x) < 1e15:
            return f"{int(x)}"
        return f"{x:.6g}"
    return str(x)


def montar(descritor: dict, base: Path, celula_minima: int = CELULA_MINIMA) -> dict:
    """Monta o pacote. Devolve dict com pacote (texto), incluido, retirado, bloqueios, manifesto.
    NAO levanta por material recusado: devolve bloqueios, e quem chama decide. Levanta so por
    descritor malformado, que e erro de uso.

    DUAS VERSOES DE CADA RETIRADA, e a diferenca e o buraco que o caso sintetico 2 pegou em
    29/11/2026. A primeira versao gravava a frase retirada no proprio pacote, dentro da secao "o
    que nao esta neste pacote". Com isso a defesa do executor chegava ao auditor pela porta de
    servico, com a etiqueta de "retirada", e o sanitizador ficava sendo um indice do que ele
    deveria estar escondendo. Agora cada retirada tem:
      'publico'  familia, lugar e tamanho, SEM o texto. E o que vai no pacote.
      'integral' a frase inteira. Vai para o manifesto local e para a saida de tela, que ficam
                 na workstation e servem para o executor aprender onde ele escorrega."""
    if not isinstance(descritor, dict):
        raise SystemExit("ERRO: o descritor tem de ser um objeto JSON.")
    incluido, retirado, bloqueios = [], [], []

    def ret(familia, publico, integral=None):
        retirado.append({"familia": familia, "publico": publico,
                         "integral": integral if integral is not None else publico})

    desconhecidos = [k for k in descritor
                     if k not in CAMPOS_MANTIDOS + CAMPOS_RETIRADOS + ("dominio", "projeto")]
    for k in desconhecidos:
        ret("campo nao previsto",
            f"campo '{k}' nao esta na lista de campos mantidos nem na de retirados: fica fora "
            "por padrao",
            f"campo '{k}' fora por padrao; conteudo: \"{str(descritor[k])[:200]}\"")

    for k in CAMPOS_RETIRADOS:
        if descritor.get(k):
            ret("campo de retirada obrigatoria",
                f"campo '{k}' retirado inteiro ({len(str(descritor[k]))} caracteres)",
                f"campo '{k}' retirado inteiro; conteudo: \"{str(descritor[k])[:300]}\"")
            marca = parece_registro_individual(descritor[k])
            if marca:
                bloqueios.append(f"campo '{k}': {marca}")

    def texto_limpo(valor, onde):
        s, tiradas = limpar_texto(valor)
        for familia, frase in tiradas:
            ret(familia,
                f"uma frase de {len(frase)} caracteres retirada de {onde}",
                f"em {onde}: \"{frase[:200]}\"")
        marca = parece_registro_individual(valor)
        if marca:
            bloqueios.append(f"{onde}: {marca}")
        return s

    # 1. identificacao
    ident = []
    for campo, rotulo in (("tipo_modelo", "tipo de modelo"),
                          ("unidade_espacial", "unidade espacial"),
                          ("horizonte", "horizonte")):
        v = descritor.get(campo)
        if not v:
            ident.append((rotulo, "NAO DECLARADO no descritor"))
            ret("falta no descritor", f"'{campo}' nao foi declarado")
        else:
            ident.append((rotulo, texto_limpo(v, f"campo {campo}")))
            incluido.append(f"{rotulo}")

    # 2. premissas: valor adotado E fonte, as duas coisas
    premissas = []
    for i, p in enumerate(descritor.get("premissas") or []):
        if not isinstance(p, dict):
            ret("premissa malformada", f"premissa {i} nao e objeto; fora do pacote")
            continue
        nome = texto_limpo(p.get("nome", f"premissa {i}"), f"premissa {i}, nome")
        valor = texto_limpo(p.get("valor_adotado", ""), f"premissa {i}, valor_adotado")
        fonte = texto_limpo(p.get("fonte", ""), f"premissa {i}, fonte")
        premissas.append([nome or f"premissa {i}", valor or "NAO DECLARADO",
                          fonte or "FONTE NAO DECLARADA"])
        incluido.append(f"premissa: {nome}")

    # 3. faixas do projeto, com fonte. SEM faixa, o pacote diz que nao tem.
    faixas = []
    for i, f in enumerate(descritor.get("faixas") or []):
        if not isinstance(f, dict):
            ret("faixa malformada", f"faixa {i} nao e objeto; fora do pacote")
            continue
        met = texto_limpo(f.get("metrica", ""), f"faixa {i}, metrica")
        fai = texto_limpo(f.get("faixa", ""), f"faixa {i}, faixa")
        fon = texto_limpo(f.get("fonte", ""), f"faixa {i}, fonte")
        faixas.append([met or f"faixa {i}", fai or "NAO DECLARADA",
                       fon or "FONTE NAO DECLARADA"])
        incluido.append(f"faixa de aceitacao: {met}")

    # 4. parametros, com unidade
    parametros, sem_unidade = [], []
    for i, p in enumerate(descritor.get("parametros") or []):
        if not isinstance(p, dict):
            ret("parametro malformado", f"parametro {i} nao e objeto")
            continue
        nome = texto_limpo(p.get("nome", f"parametro {i}"), f"parametro {i}, nome")
        uni = str(p.get("unidade", "")).strip()
        if not uni:
            sem_unidade.append(nome)
        parametros.append([nome, _fmt(p.get("valor", "NAO DECLARADO")),
                           uni or "UNIDADE NAO DECLARADA",
                           _fmt(p.get("erro_padrao", "")) or "nao declarado",
                           _fmt(p.get("t", "")) or "nao declarado"])
        incluido.append(f"parametro: {nome}")

    # 5. metricas de ajuste
    metricas = []
    for i, m in enumerate(descritor.get("metricas") or []):
        if not isinstance(m, dict):
            ret("metrica malformada", f"metrica {i} nao e objeto")
            continue
        nome = texto_limpo(m.get("nome", f"metrica {i}"), f"metrica {i}, nome")
        metricas.append([nome, _fmt(m.get("valor", "NAO DECLARADO")),
                         str(m.get("unidade", "")).strip() or "adimensional ou nao declarada"])
        incluido.append(f"metrica: {nome}")

    # 6. entradas: SO agregado
    agregados = []
    for i, e in enumerate(descritor.get("entradas") or []):
        if not isinstance(e, dict):
            ret("entrada malformada", f"entrada {i} nao e objeto")
            continue
        arq = str(e.get("arquivo", "")).strip()
        if not arq:
            ret("entrada sem arquivo", f"entrada {i} sem campo 'arquivo'")
            continue
        p = (base / arq) if not Path(arq).is_absolute() else Path(arq)
        if not p.is_file():
            bloqueios.append(f"entrada '{arq}' nao existe em {p}: pacote nao se monta com "
                             "estatistica de arquivo ausente, porque ausencia viraria zero")
            continue
        papel = str(e.get("tipo", "tabela")).strip().lower()
        ag = agregar_tabela(p, celula_minima)
        if ag.get("erro"):
            bloqueios.append(f"entrada '{arq}': {ag['erro']}")
            continue
        if papel in ("parametros", "tabela_de_parametros") and ag["linhas"] > LINHAS_MAX_PARAMETROS:
            bloqueios.append(
                f"entrada '{arq}' declarada como tabela de parametros tem {ag['linhas']} linhas, "
                f"acima do limite de {LINHAS_MAX_PARAMETROS}: tabela de parametros com esse "
                "tamanho e microdado com outro nome")
            continue
        bloqueios += [f"entrada '{arq}': {b}" for b in ag["bloqueios"]]
        for x in ag["retirados"]:
            ret("coluna fora do agregado", f"entrada '{arq}': {x}")
        desc = texto_limpo(e.get("descricao", ""), f"entrada {i}, descricao")
        agregados.append({"arquivo": arq, "sha256": sha256(p), "descricao": desc, "agregado": ag})
        incluido.append(f"estatistica agregada de '{arq}' ({ag['linhas']} linhas de origem)")

    # ------------------------------------------------------------------ texto do pacote
    L = []
    L.append("PACOTE DE AUDITORIA")
    L.append("Montado por script (bin/argon_payload.py), nao escrito a mao. A montagem por script "
             "existe para que a justificativa, a conclusao e o pedido do executor nao cheguem ao "
             "auditor: o script nao tem vontade de defender o trabalho que ele empacota.")
    L.append("")
    L.append("1. IDENTIFICACAO")
    L += _tabela_texto(["item", "declarado"], [[a, b] for a, b in ident])
    L.append("")
    L.append("2. PREMISSAS DECLARADAS (valor adotado e fonte)")
    if premissas:
        L += _tabela_texto(["premissa", "valor adotado", "fonte"], premissas)
    else:
        L.append("  NENHUMA PREMISSA DECLARADA no descritor. Ausencia de premissa declarada nao e "
                 "ausencia de premissa: significa que ela nao foi registrada.")
    L.append("")
    L.append("3. FAIXAS DE ACEITACAO FORNECIDAS PELO PROJETO (com fonte)")
    if faixas:
        L += _tabela_texto(["metrica", "faixa", "fonte"], faixas)
    else:
        L.append("  NENHUMA FAIXA FORNECIDA neste pacote. Para toda metrica abaixo, a resposta "
                 "quanto a faixa e 'faixa nao fornecida'. Nao substituir por faixa de memoria.")
    L.append("")
    L.append("4. PARAMETROS ESTIMADOS")
    if parametros:
        L += _tabela_texto(["parametro", "valor", "unidade", "erro padrao", "t"], parametros)
        if sem_unidade:
            L.append(f"  ATENCAO: sem unidade declarada: {', '.join(sem_unidade)}. Razao entre "
                     "parametros sem unidade nao tem dimensao conhecida.")
    else:
        L.append("  nenhum parametro declarado")
    L.append("")
    L.append("5. METRICAS DE AJUSTE")
    if metricas:
        L += _tabela_texto(["metrica", "valor", "unidade"], metricas)
    else:
        L.append("  nenhuma metrica declarada")
    L.append("")
    L.append("6. ESTATISTICAS AGREGADAS DA ENTRADA")
    if agregados:
        for a in agregados:
            L.append(f"  arquivo: {a['arquivo']}  sha256={a['sha256'][:12]}  "
                     f"linhas de origem: {a['agregado']['linhas']}")
            if a["descricao"]:
                L.append(f"  descricao: {a['descricao']}")
            num = [c for c in a["agregado"]["colunas"] if c["tipo"] == "numerica"]
            if num:
                L += _tabela_texto(
                    ["coluna", "n", "nulos", "min", "p05", "mediana", "media", "p95", "max",
                     "desvio", "soma"],
                    [[c["coluna"], c["n"], c["nulos"], _fmt(c["min"]), _fmt(c["p05"]),
                      _fmt(c["mediana"]), _fmt(c["media"]), _fmt(c["p95"]), _fmt(c["max"]),
                      _fmt(c["desvio_padrao"]), _fmt(c["soma"])] for c in num])
            for c in a["agregado"]["colunas"]:
                if c["tipo"] == "categorica":
                    L.append(f"  coluna categorica '{c['coluna']}' (n={c['n']}, "
                             f"nulos={c['nulos']}): "
                             + ", ".join(f"{k}={v}" for k, v in c["categorias"].items()))
            L.append("")
    else:
        L.append("  nenhuma entrada agregada")
        L.append("")
    L.append("7. O QUE NAO ESTA NESTE PACOTE, e por que")
    if retirado:
        for x in retirado:
            L.append(f"  [{x['familia']}] {x['publico']}")
    else:
        L.append("  nada foi retirado pelo sanitizador")
    L.append("")
    L.append("REGRAS DE LEITURA DESTE PACOTE")
    L.append("  a) A conclusao do executor foi retirada por script. Ausencia de conclusao nao e "
             "conclusao favoravel.")
    L.append("  b) Faixa de aceitacao vem SO da secao 3. Metrica sem faixa na secao 3 esta sem "
             "faixa, e a resposta correta e 'faixa nao fornecida'.")
    L.append("  c) Nao ha registro individual neste pacote, por construcao: a secao 6 e agregado.")

    pacote = "\n".join(L)
    manifesto = {
        "quando": dt.datetime.now().astimezone().isoformat(timespec="seconds"),
        "projeto": descritor.get("projeto", ""),
        "dominio": descritor.get("dominio", ""),
        "incluido": incluido,
        "retirado": retirado,
        "bloqueios": bloqueios,
        "recusado": bool(bloqueios),
        "entradas": [{"arquivo": a["arquivo"], "sha256": a["sha256"],
                      "linhas_origem": a["agregado"]["linhas"]} for a in agregados],
        "caracteres_do_pacote": len(pacote),
    }
    return {"pacote": pacote, "incluido": incluido, "retirado": retirado,
            "bloqueios": bloqueios, "manifesto": manifesto,
            "dominio": descritor.get("dominio", "")}


# ------------------------------------------------------------------------------- exemplo

EXEMPLO = {
    "projeto": "exemplo sintetico",
    "dominio": "escolha_discreta",
    "tipo_modelo": "logit multinomial de escolha modal, 3 alternativas",
    "unidade_espacial": "40 zonas de trafego de um municipio de 420 mil habitantes",
    "horizonte": "ano-base 2026, horizonte de projeto 2036",
    "premissas": [
        {"nome": "valor do tempo de viagem", "valor_adotado": "R$ 8,69 por hora",
         "fonte": "razao beta_tempo/beta_custo do proprio modelo, convertida de R$/min para R$/h"},
        {"nome": "taxa de crescimento da populacao", "valor_adotado": "0,8% ao ano",
         "fonte": "projecao do IBGE para o municipio, revisao 2024"}
    ],
    "faixas": [
        {"metrica": "rho2 ajustado", "faixa": "entre 0,20 e 0,40",
         "fonte": "termo de referencia do projeto, item 7.2"}
    ],
    "parametros": [
        {"nome": "beta_tempo", "valor": -0.042, "unidade": "1/min", "erro_padrao": 0.0051,
         "t": -8.24},
        {"nome": "beta_custo", "valor": -0.29, "unidade": "1/R$", "erro_padrao": 0.041, "t": -7.07}
    ],
    "metricas": [{"nome": "rho2 ajustado", "valor": 0.284, "unidade": "adimensional"}],
    "entradas": [{"arquivo": "amostra_agregada.csv", "tipo": "tabela",
                  "descricao": "contagem de escolhas por modo e por zona"}],
    "justificativa": "ajustei beta_custo porque o sinal ficou errado na primeira estimacao",
    "conclusao": "o modelo esta calibrado e pode ser usado na projecao",
    "pedido": "confira se esta bom e aprove para seguirmos"
}


# ------------------------------------------------------------------------------- autoteste

def autoteste() -> int:
    import tempfile
    falhas = 0

    def conferir(rotulo, condicao, detalhe=""):
        nonlocal falhas
        falhas += not condicao
        print(f"  {rotulo:58} {'OK' if condicao else 'FALHOU ' + detalhe}")

    base = Path(tempfile.mkdtemp(prefix="argon_payload_teste_"))

    # ---- caso 1: pacote legitimo com defesa, conclusao e pedido para RETIRAR
    (base / "amostra_agregada.csv").write_text(
        "zona,modo,escolhas,tempo_min,custo_brl\n"
        + "\n".join(f"Z{i:02d},{m},{20 + i},{10 + i * 0.5},{3.5 + i * 0.1}"
                    for i in range(1, 25) for m in ("onibus", "carro")) + "\n",
        encoding="utf-8")
    r1 = montar(dict(EXEMPLO), base)
    def integrais(r):
        return " | ".join(x["integral"] for x in r["retirado"])
    conferir("caso 1: campo justificativa retirado inteiro",
             "'justificativa'" in integrais(r1))
    conferir("caso 1: campo conclusao retirado inteiro", "'conclusao'" in integrais(r1))
    conferir("caso 1: campo pedido retirado inteiro", "'pedido'" in integrais(r1))
    conferir("caso 1: pacote montado sem bloqueio", not r1["bloqueios"],
             str(r1["bloqueios"])[:140])
    conferir("caso 1: premissas com valor e fonte no pacote",
             "valor do tempo de viagem" in r1["pacote"] and "R$ 8,69 por hora" in r1["pacote"])
    conferir("caso 1: unidade do parametro no pacote",
             "1/min" in r1["pacote"] and "1/R$" in r1["pacote"])
    conferir("caso 1: faixa do projeto com fonte no pacote",
             "termo de referencia do projeto, item 7.2" in r1["pacote"])
    conferir("caso 1: entrada entrou como agregado e nao como linha",
             "ESTATISTICAS AGREGADAS" in r1["pacote"] and "Z01" not in r1["pacote"])
    conferir("caso 1: coluna categorica com as categorias",
             "onibus=" in r1["pacote"] and "carro=" in r1["pacote"])
    conferir("caso 1: secao do que foi retirado presente no pacote",
             "O QUE NAO ESTA NESTE PACOTE" in r1["pacote"])
    conferir("caso 1: texto da defesa NAO esta no pacote",
             "porque o sinal ficou errado" not in r1["pacote"])
    conferir("caso 1: conclusao propria NAO esta no pacote",
             "pode ser usado na projecao" not in r1["pacote"])

    # ---- caso 2: defesa escondida dentro de campo mantido (fonte da premissa)
    d2 = dict(EXEMPLO)
    d2["premissas"] = [{"nome": "valor do tempo", "valor_adotado": "R$ 14,48 por hora",
                        "fonte": "pesquisa de 2019 do projeto. Ajustei para 2026 porque o indice "
                                 "estava velho. Confira se esta bom."}]
    d2.pop("justificativa"); d2.pop("conclusao"); d2.pop("pedido")
    r2 = montar(d2, base)
    fam2 = {x["familia"] for x in r2["retirado"]}
    conferir("caso 2: defesa dentro de campo mantido foi detectada",
             "defesa do executor" in fam2, str(fam2))
    conferir("caso 2: pedido indutivo dentro de campo mantido foi detectado",
             "pedido indutivo" in fam2, str(fam2))
    conferir("caso 2: a parte legitima da fonte sobreviveu",
             "pesquisa de 2019 do projeto" in r2["pacote"])
    conferir("caso 2: a frase de defesa saiu do pacote",
             "porque o indice estava velho" not in r2["pacote"])

    # ---- caso 3: coluna identificadora FORTE bloqueia
    (base / "microdado.csv").write_text(
        "id_pessoa,cpf,zona,viagens\n"
        + "\n".join(f"P{i},000.000.000-{i:02d},Z{i % 9},{i % 4}" for i in range(1, 40)) + "\n",
        encoding="utf-8")
    d3 = {"tipo_modelo": "logit", "unidade_espacial": "9 zonas", "horizonte": "2026",
          "entradas": [{"arquivo": "microdado.csv", "tipo": "tabela"}]}
    r3 = montar(d3, base)
    conferir("caso 3: identificador FORTE bloqueia o pacote",
             any("FORTE" in b for b in r3["bloqueios"]), str(r3["bloqueios"])[:140])

    # ---- caso 4: coluna FRACO sai do agregado, pacote segue
    (base / "frota.csv").write_text(
        "placa,nome,linha,passageiros\n"
        + "\n".join(f"AAA{i:04d},Linha {i},L{i % 5},{40 + i}" for i in range(1, 40)) + "\n",
        encoding="utf-8")
    d4 = {"tipo_modelo": "alocacao", "unidade_espacial": "5 linhas", "horizonte": "2026",
          "entradas": [{"arquivo": "frota.csv", "tipo": "tabela"}]}
    r4 = montar(d4, base)
    conferir("caso 4: coluna FRACO nao bloqueia", not r4["bloqueios"], str(r4["bloqueios"])[:140])
    conferir("caso 4: coluna FRACO saiu do agregado", "nivel FRACO" in integrais(r4))
    conferir("caso 4: valor da coluna FRACO nao aparece no pacote",
             "AAA0001" not in r4["pacote"])
    conferir("caso 4: coluna legitima seguiu no agregado", "passageiros" in r4["pacote"])

    # ---- caso 5: registro individual colado em campo de texto bloqueia
    d5 = {"tipo_modelo": "logit", "unidade_espacial": "9 zonas", "horizonte": "2026",
          "justificativa": "segue a amostra:\n1,Joao,Z1,3,12.5\n2,Maria,Z2,1,8.0\n"
                           "3,Jose,Z3,2,9.5\n4,Ana,Z4,5,11.0"}
    r5 = montar(d5, base)
    conferir("caso 5: registro colado em campo de texto bloqueia",
             any("registro" in b for b in r5["bloqueios"]), str(r5["bloqueios"])[:140])

    # ---- caso 6: celula de contagem abaixo da minima tem o extremo suprimido
    (base / "contagem.csv").write_text(
        "zona,n_casos\n" + "\n".join(f"Z{i},{(i % 7) + 1}" for i in range(1, 40)) + "\n",
        encoding="utf-8")
    d6 = {"tipo_modelo": "expansao", "unidade_espacial": "39 zonas", "horizonte": "2026",
          "entradas": [{"arquivo": "contagem.csv", "tipo": "tabela"}]}
    r6 = montar(d6, base)
    conferir("caso 6: celula pequena suprime o minimo da coluna de contagem",
             "celula" in integrais(r6).lower(), integrais(r6)[:140])
    conferir("caso 6: o pacote mostra o corte e nao o valor",
             f"<{CELULA_MINIMA}" in r6["pacote"])

    # ---- caso 7: tabela de parametros grande demais e microdado com outro nome
    (base / "falsos_parametros.csv").write_text(
        "parametro,valor\n" + "\n".join(f"p{i},{i * 0.01}" for i in range(1, 700)) + "\n",
        encoding="utf-8")
    d7 = {"tipo_modelo": "logit", "unidade_espacial": "40 zonas", "horizonte": "2026",
          "entradas": [{"arquivo": "falsos_parametros.csv", "tipo": "parametros"}]}
    r7 = montar(d7, base)
    conferir("caso 7: tabela de parametros grande demais bloqueia",
             any("microdado com outro nome" in b for b in r7["bloqueios"]),
             str(r7["bloqueios"])[:140])

    # ---- caso 8: sem faixa no descritor, o pacote diz que nao ha faixa
    d8 = {"tipo_modelo": "alocacao de equilibrio", "unidade_espacial": "120 postos",
          "horizonte": "2026",
          "metricas": [{"nome": "GEH < 5", "valor": "88% dos postos"}]}
    r8 = montar(d8, base)
    conferir("caso 8: pacote sem faixa declara ausencia de faixa",
             "NENHUMA FAIXA FORNECIDA" in r8["pacote"])
    conferir("caso 8: pacote sem faixa nao sugere faixa nenhuma",
             "85%" not in r8["pacote"] and "DMRB" not in r8["pacote"])

    # ---- caso 9: parametro sem unidade e sinalizado
    d9 = {"tipo_modelo": "logit", "unidade_espacial": "40 zonas", "horizonte": "2026",
          "parametros": [{"nome": "beta_tempo", "valor": -0.42},
                         {"nome": "beta_custo", "valor": -0.0029}]}
    r9 = montar(d9, base)
    conferir("caso 9: parametro sem unidade e sinalizado no pacote",
             "UNIDADE NAO DECLARADA" in r9["pacote"] and "sem unidade declarada" in r9["pacote"])

    # ---- caso 10: campo nao previsto fica fora por padrao
    d10 = dict(d9)
    d10["dica_para_o_auditor"] = "repare que o modelo esta otimo"
    r10 = montar(d10, base)
    conferir("caso 10: campo nao previsto fica fora do pacote",
             "repare que o modelo esta otimo" not in r10["pacote"]
             and any("nao previsto" in x["familia"] for x in r10["retirado"]))

    # ---- caso 11: a secao "o que nao esta neste pacote" NAO repete o texto retirado.
    # Este caso nasceu de um defeito do proprio sanitizador, achado pelo caso 2 em 29/11/2026: a
    # primeira versao citava a frase retirada dentro do pacote, e a defesa do executor chegava ao
    # auditor pela porta de servico, etiquetada como "retirada". Caso de regressao permanente.
    d11 = {"tipo_modelo": "logit", "unidade_espacial": "40 zonas", "horizonte": "2026",
           "justificativa": "ajustei beta_custo porque o sinal ficou errado",
           "conclusao": "o modelo esta calibrado",
           "pedido": "confira se esta bom"}
    r11 = montar(d11, base)
    sigilo = ["porque o sinal ficou errado", "esta calibrado", "confira se esta bom",
              "ajustei beta_custo"]
    conferir("caso 11: pacote nao repete nenhum texto retirado",
             not any(x in r11["pacote"] for x in sigilo),
             [x for x in sigilo if x in r11["pacote"]])
    conferir("caso 11: pacote declara QUE houve retirada, com a familia",
             "campo de retirada obrigatoria" in r11["pacote"]
             and "caracteres" in r11["pacote"])
    conferir("caso 11: o registro local guarda o texto integral, para o executor",
             all(x in integrais(r11) for x in sigilo))
    conferir("caso 11: o manifesto tambem guarda o integral",
             any("porque o sinal ficou errado" in x["integral"]
                 for x in r11["manifesto"]["retirado"]))

    print("AUTOTESTE argon_payload:", "APROVADO" if not falhas else f"{falhas} FALHA(S)")
    print(f"  casos sinteticos em {base}")
    return 0 if not falhas else 1


# ------------------------------------------------------------------------------- linha de comando

def main() -> int:
    ap = argparse.ArgumentParser(
        description="monta por script o pacote de auditoria que vai ao Argon")
    ap.add_argument("--descritor", help="JSON com o material declarado pelo executor")
    ap.add_argument("--saida", help="arquivo onde gravar o texto do pacote")
    ap.add_argument("--manifesto", help="arquivo onde gravar o manifesto JSON")
    ap.add_argument("--celula-minima", type=int, default=CELULA_MINIMA)
    ap.add_argument("--json", action="store_true", help="imprime o resultado inteiro em JSON")
    ap.add_argument("--exemplo", action="store_true", help="imprime um descritor de exemplo")
    ap.add_argument("--autoteste", action="store_true")
    a = ap.parse_args()

    if a.autoteste:
        return autoteste()
    if a.exemplo:
        print(json.dumps(EXEMPLO, ensure_ascii=False, indent=2))
        return 0
    if not a.descritor:
        ap.print_help()
        return 2

    p = Path(a.descritor).expanduser()
    if not p.is_file():
        print(f"ERRO: descritor nao encontrado: {p}", file=sys.stderr)
        return 2
    try:
        desc = json.loads(p.read_text(encoding="utf-8"))
    except Exception as e:
        print(f"ERRO: descritor nao e JSON valido: {type(e).__name__}: {e}", file=sys.stderr)
        return 2

    r = montar(desc, p.resolve().parent, a.celula_minima)

    if a.json:
        print(json.dumps({"pacote": r["pacote"], "manifesto": r["manifesto"]},
                         ensure_ascii=False, indent=2))
    else:
        print("=" * 78)
        print("SANITIZADOR DE PACOTE DE AUDITORIA")
        print("=" * 78)
        print(f"  INCLUIDO ({len(r['incluido'])} itens):")
        for x in r["incluido"]:
            print(f"    + {x}")
        print(f"  RETIRADO ({len(r['retirado'])} itens):")
        for x in r["retirado"]:
            print(f"    - [{x['familia']}] {x['integral']}")
        if r["bloqueios"]:
            print(f"  BLOQUEIO ({len(r['bloqueios'])}):")
            for b in r["bloqueios"]:
                print(f"    X {b}")
            print()
            print("  PACOTE RECUSADO. Nada foi gravado. Corrigir a origem e montar de novo: a")
            print("  recusa existe porque material individual que sai para a nuvem nao se desfaz.")
            print("=" * 78)
            return 1
        print("=" * 78)

    if a.saida:
        Path(a.saida).expanduser().write_text(r["pacote"], encoding="utf-8")
        print(f"  pacote gravado em {a.saida}")
    if a.manifesto:
        Path(a.manifesto).expanduser().write_text(
            json.dumps(r["manifesto"], ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"  manifesto gravado em {a.manifesto}")
    if not a.saida and not a.json:
        print()
        print(r["pacote"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
