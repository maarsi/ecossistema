#!/home/mateus/env_transporte/bin/python
# -*- coding: utf-8 -*-
"""argon_core.py - nucleo de acesso ao Argon (Gemini) como AUDITOR do ecossistema.

Fonte UNICA das tres funcoes de auditoria. E importado em dois lugares:
  - na Ubuntu, por bin/llm.py, nos papeis 'auditor-argon' e 'doc-longo-argon';
  - no Windows, por mcp/windows/argon_mcp.py, que localiza este arquivo pela variavel de
    ambiente ARGON_CORE (caminho completo do arquivo). Sem ela as ferramentas do
    servidor MCP RECUSAM, uma por uma, em vez de cair numa copia divergente (o servidor sobe
    para que o proprio diagnostico possa informar o problema). Prompt de auditoria duplicado em duas
    maquinas e prompt que vira dois criterios diferentes sem ninguem perceber.

REGRAS QUE ESTE ARQUIVO IMPLEMENTA, nao apenas documenta:

1. FRONTEIRA DE DADOS. O Argon e modelo de NUVEM: o conteudo sai da workstation. Toda
   funcao publica exige nao_sigiloso=True explicito e recusa sem ele. Em bin/llm.py essa
   autorizacao vem da flag --nuvem, que ja existia para os papeis de NVIDIA.

2. RECUSA EM VEZ DE TRUNCAR. O orcamento de contexto e conferido ANTES da chamada, com
   contagem real via models.count_tokens e recuo para a estimativa pessimista de
   bin/llm.py. Excedido, recusa e diz de quanto foi o excesso. Corte silencioso devolve
   resposta plausivel e incompleta, que e o pior defeito possivel num auditor.

3. CREDENCIAL NAO APARECE EM SAIDA. Toda mensagem de erro passa por censurar() antes de
   sair, inclusive por substituicao do literal da chave carregada. A API do Gemini aceita
   a chave em query string (?key=) e a excecao da biblioteca carrega a URL: sem censura,
   um simples erro de rede vaza a credencial. Foi exatamente assim que a chave do TomTom
   vazou em 21/10/2026.

4. ANTIANCORAGEM. auditar_metodologia() pede que a conclusao do autor seja omitida, e
   prova_independente() NAO manda o numero do solicitante para o Argon: ele calcula as
   cegas e a comparacao acontece depois, aqui. Auditor que le a resposta do auditado
   tende a concordar com ela, e a auditoria passa a medir cortesia.

5. 'SEM RESSALVA' E RESPOSTA VALIDA. Os tres prompts dizem isso ao Argon e pedem a
   justificativa da aprovacao. Sem essa valvula o modelo sempre acha um problema, e
   auditor que nunca aprova nada nao informa nada: a taxa de falso positivo e metade da
   medicao do papel.

6. PROVA REAL E CODIGO EXECUTADO, NAO PARECER. prova_independente() exige do Argon uma
   rotina autocontida, executa essa rotina em ambiente isolado e o veredito e a
   comparacao dos dois numeros. Opiniao de outro modelo sobre um calculo e segunda
   opiniao; verificacao independente e recalcular por outro caminho.

7. FONTE UNICA DOS VALORES DE OPERACAO (04/12/2026). Modelo, teto de saida e nivel de
   raciocinio vem do PAPEL em config/papeis.json, que e a pasta sincronizada, e nao de
   variavel de ambiente. Antes disto o modelo vinha de ARGON_MODELO, gravada no
   claude_desktop_config.json do Windows: trocar de titular exigia fechar o Claude Desktop
   por completo e editar um arquivo que nem se deduz (ele fica em
   %LOCALAPPDATA%\\Claude-Data\\claude_<sufixo aleatorio>\\). Com o papel como fonte, a troca
   e um commit que o Syncthing propaga. ARGON_MODELO continua valendo como RESERVA, usada
   so quando o papeis.json esta ilegivel, e divergencia entre as duas e AVISADA por
   diagnostico() em vez de resolvida em silencio: silencio aqui e o defeito de 22/10/2026
   (editar configuracao com o aplicativo aberto nao tem efeito e nao da erro).

Uso em linha de comando (diagnostico):
    argon_core.py --listar-modelos
    argon_core.py --diagnostico
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
VARIAVEL_CHAVE = "GEMINI_API_KEY"
VARIAVEL_MODELO = "ARGON_MODELO"
CHARS_POR_TOKEN = 2.5            # mesma estimativa pessimista de bin/llm.py
TOLERANCIA_RELATIVA = 1e-3       # 0,1%: veredito CONFERE da prova real
LIMITE_SEGUNDOS_PROVA = 60
CTX_PADRAO = 131072              # orcamento conservador quando o papel nao declara ctx_max

# FONTE UNICA dos valores de operacao: o papel, no arquivo da pasta sincronizada. Na Ubuntu e
# /home/mateus/ecossistema/config/papeis.json; no Windows, C:\Users\mateu\ecossistema\config\
# papeis.json, irmao do bin/argon_core.py que a variavel ARGON_CORE aponta. Os dois caminhos saem
# do mesmo RAIZ, calculado a partir deste arquivo, entao nao ha caminho de maquina chumbado aqui.
ARQUIVO_PAPEIS = RAIZ / "config" / "papeis.json"
PAPEL_PADRAO = "auditor-argon"   # papel que o servidor MCP do Windows atende
MAX_TOKENS_RECUO = 4096          # teto de saida de 22/10/2026, usado so se o papel nao for lido

# esforco do papel -> thinking_level do SDK do Google. O valor enviado e o MESMO literal medido na
# bateria de 03/12/2026 (medir.py --thinking LOW), para o papel rodar na configuracao medida e nao
# numa parecida. Esforco fora desta tabela e RECUSADO em vez de virar 'padrao' em silencio: papel
# que pede raciocinio baixo e roda com raciocinio padrao nao cabe na ponte de 45 s, e esse e
# justamente o defeito que a medicao achou.
NIVEIS_RACIOCINIO = {"low": "LOW", "medium": "MEDIUM", "high": "HIGH"}

_CACHE_ENV: dict[str, str] = {}


# --------------------------------------------------------------------- credencial e censura

def _ler_env_arquivo(nome: str) -> str:
    """Le NOME=valor dos .env conhecidos. Nunca levanta: usado dentro de censurar()."""
    if nome in _CACHE_ENV:
        return _CACHE_ENV[nome]
    valor = ""
    # ORDEM DELIBERADA: ~/TransportMCP/.env PRIMEIRO. Ele nao e sincronizado.
    # ~/ecossistema/.env fica dentro da pasta que o Syncthing envia para quatro
    # dispositivos, entao credencial ali se replica em maquina que talvez nem precise
    # dela. Ate 24/10 a ordem era a inversa e o arquivo EXPOSTO era o que vencia.
    for p in (Path.home() / "TransportMCP" / ".env", RAIZ / ".env"):
        try:
            if p.exists():
                for linha in p.read_text(encoding="utf-8", errors="replace").splitlines():
                    if linha.startswith(nome + "="):
                        valor = linha.split("=", 1)[1].strip().strip('"').strip("'")
                        break
        except Exception:
            pass
        if valor:
            break
    _CACHE_ENV[nome] = valor
    return valor


_SUBSTITUICOES = (
    (re.compile(r"(?i)(\bkey=)[^&\s'\"]+"), r"\1<chave_censurada>"),
    (re.compile(r"(?i)(x-goog-api-key\W{0,4})[A-Za-z0-9_\-]{8,}"), r"\1<chave_censurada>"),
    (re.compile(r"\bAIza[0-9A-Za-z_\-]{10,}"), "<chave_censurada>"),
)


def censurar(texto) -> str:
    """Remove credencial de qualquer texto que va para a saida. Ultima linha de defesa:
    substituicao do literal da chave carregada, que cobre formato de chave desconhecido."""
    s = "" if texto is None else str(texto)
    for padrao, troca in _SUBSTITUICOES:
        s = padrao.sub(troca, s)
    atual = os.environ.get(VARIAVEL_CHAVE, "").strip() or _ler_env_arquivo(VARIAVEL_CHAVE)
    if atual and len(atual) >= 8:
        s = s.replace(atual, "<chave_censurada>")
    return s


class ArgonErro(RuntimeError):
    """Erro desta camada. A mensagem JA sai censurada."""

    def __init__(self, msg):
        super().__init__(censurar(msg))


def chave(obrigatoria: bool = True) -> str:
    v = os.environ.get(VARIAVEL_CHAVE, "").strip() or _ler_env_arquivo(VARIAVEL_CHAVE)
    if not v and obrigatoria:
        raise ArgonErro(
            f"{VARIAVEL_CHAVE} nao encontrada. Procurei no ambiente, em {RAIZ / '.env'} e em "
            f"{Path.home() / 'TransportMCP' / '.env'}. No Windows a chave vem do bloco 'env' do "
            "claude_desktop_config.json, nao do codigo.")
    return v


def impressao_digital_chave() -> str:
    """Primeiros 12 hex do sha256 da chave. Serve para conferir as duas pontas SEM
    exibir a credencial."""
    import hashlib
    v = chave(obrigatoria=False)
    return hashlib.sha256(v.encode()).hexdigest()[:12] if v else "(sem chave)"


# ------------------------------------------------- fonte unica dos valores de operacao (papel)

def config_do_papel(papel: str = PAPEL_PADRAO) -> dict:
    """Le o papel em config/papeis.json. LEITURA, nunca escrita.

    SEM MEMORIZACAO, de proposito. O servidor MCP do Windows e um processo longo: se este arquivo
    fosse lido uma vez e guardado, trocar o titular voltaria a exigir reiniciar o Claude Desktop,
    que e exatamente o custo que a regra 7 existe para remover. Ler as poucas dezenas de KB deste
    arquivo por chamada nao se mede ao lado de uma chamada de nuvem de 26 s.

    Devolve sempre o mesmo dicionario de campos, com 'erro' preenchido quando a leitura falha:
    quem chama decide o que fazer, e nenhum valor vem chumbado daqui."""
    d = {"papel": papel, "arquivo": str(ARQUIVO_PAPEIS), "erro": "",
         "modelo": "", "max_tokens": 0, "esforco": "", "ctx_max": 0}
    try:
        with open(ARQUIVO_PAPEIS, encoding="utf-8") as f:
            todos = json.load(f)
    except Exception as e:
        d["erro"] = f"{type(e).__name__}: {e}"
        return d
    cfg = todos.get(papel)
    if not isinstance(cfg, dict):
        d["erro"] = f"o papel '{papel}' nao existe em {ARQUIVO_PAPEIS}"
        return d
    if cfg.get("provedor") != "google":
        d["erro"] = (f"o papel '{papel}' declara provedor {cfg.get('provedor')!r} e nao 'google'; "
                     "este nucleo so atende papel do Google")
        return d
    try:
        d["max_tokens"] = int(cfg.get("max_tokens") or 0)
        d["ctx_max"] = int(cfg.get("ctx_max") or 0)
    except (TypeError, ValueError) as e:
        d["erro"] = f"max_tokens ou ctx_max do papel '{papel}' nao e numero: {e}"
        return d
    d["modelo"] = str(cfg.get("modelo") or "")
    d["esforco"] = str(cfg.get("esforco") or "").strip().lower()
    return d


def _modelo_da_variavel() -> tuple[str, str]:
    """Modelo pela RESERVA (ARGON_MODELO), com a origem. Devolve ('', '') se nao houver."""
    v = os.environ.get(VARIAVEL_MODELO, "").strip()
    if v:
        return v, f"{VARIAVEL_MODELO} (ambiente)"
    v = _ler_env_arquivo(VARIAVEL_MODELO)
    if v:
        return v, f"{VARIAVEL_MODELO} (.env)"
    return "", ""


def resolver(mod: str = "", max_tokens: int = 0, esforco=None,
             papel: str = PAPEL_PADRAO) -> dict:
    """Resolve os tres valores de operacao e DIZ DE ONDE cada um veio.

    Precedencia, da maior para a menor:
      1. argumento explicito de quem chama (bin/llm.py passa o valor do papel que ele mesmo leu,
         e a linha de comando passa --modelo);
      2. o papel em config/papeis.json, que e a fonte unica;
      3. somente para o MODELO, a variavel ARGON_MODELO, como RESERVA de papeis.json ilegivel.
    Teto de saida e esforco NAO tem reserva por variavel: eles nao existem em variavel nenhuma
    hoje, e inventar uma seria criar um segundo lugar para a mesma verdade.

    esforco=None significa 'resolver pelo papel'; esforco='' significa 'sem nivel de raciocinio,
    por decisao de quem chama'. A distincao importa porque mandar o campo e nao mandar o campo sao
    configuracoes diferentes do modelo, e o papel doc-longo-argon nao declara esforco.

    Devolve tambem 'avisos': lista, hoje com a divergencia entre o papel e a variavel. Divergencia
    nao e resolvida em silencio porque o silencio e o defeito: em 22/10/2026 editar a configuracao
    com o aplicativo aberto nao teve efeito e nao deu erro, e a sessao inteira foi atribuida ao
    modelo errado."""
    p = config_do_papel(papel)
    var, var_origem = _modelo_da_variavel()
    r = {"papel": papel, "papel_erro": p["erro"], "arquivo_papeis": p["arquivo"],
         "variavel": var, "variavel_origem": var_origem, "avisos": []}

    if mod:
        r["modelo"], r["modelo_origem"] = mod, "argumento de quem chama"
    elif p["modelo"]:
        r["modelo"], r["modelo_origem"] = p["modelo"], f"papel '{papel}' em config/papeis.json"
    elif var:
        r["modelo"], r["modelo_origem"] = var, f"RESERVA {var_origem}"
        r["avisos"].append(
            f"o modelo veio da RESERVA {var_origem} porque o papel nao pode ser lido: "
            f"{p['erro'] or 'motivo nao declarado'}. A fonte unica e {p['arquivo']}.")
    else:
        r["modelo"], r["modelo_origem"] = "", "(nao definido)"

    if p["modelo"] and var and var != p["modelo"]:
        r["avisos"].append(
            f"DIVERGENCIA: o papel '{papel}' pede {p['modelo']!r} e {var_origem} diz {var!r}. "
            f"Vale o papel, que e a fonte unica, e a chamada sai em {p['modelo']!r}. A variavel "
            "ficou para tras e convem corrigi-la para o diagnostico nao enganar quem vier depois "
            "(no Windows ela esta no bloco 'env' do servidor argon-auditor, no "
            "claude_desktop_config.json, e so muda com o Claude Desktop fechado).")

    if max_tokens:
        r["max_tokens"], r["max_tokens_origem"] = int(max_tokens), "argumento de quem chama"
    elif p["max_tokens"]:
        r["max_tokens"] = p["max_tokens"]
        r["max_tokens_origem"] = f"papel '{papel}' em config/papeis.json"
    else:
        r["max_tokens"], r["max_tokens_origem"] = MAX_TOKENS_RECUO, "recuo deste arquivo"
        r["avisos"].append(
            f"teto de saida pelo recuo de {MAX_TOKENS_RECUO} tokens porque o papel nao declarou "
            f"max_tokens: {p['erro'] or 'campo ausente'}. Com modelo de raciocinio este teto "
            "devolve resposta vazia, e resposta vazia NAO e aprovacao.")

    if esforco is None:
        r["esforco"] = p["esforco"]
        r["esforco_origem"] = (f"papel '{papel}' em config/papeis.json" if p["esforco"]
                               else "papel nao declara esforco: raciocinio padrao do modelo")
    else:
        r["esforco"] = str(esforco).strip().lower()
        r["esforco_origem"] = ("argumento de quem chama" if r["esforco"]
                               else "quem chama pediu sem nivel de raciocinio")
    if r["esforco"] and r["esforco"] not in NIVEIS_RACIOCINIO:
        raise ArgonErro(
            f"esforco {r['esforco']!r} nao e nivel de raciocinio conhecido. Validos: "
            f"{', '.join(NIVEIS_RACIOCINIO)}. Valor desconhecido e RECUSADO em vez de virar "
            "raciocinio padrao em silencio, porque o nivel muda latencia, custo e taxa de "
            f"resposta vazia. Corrigir o campo 'esforco' do papel '{papel}' em {p['arquivo']}.")
    r["nivel_raciocinio"] = NIVEIS_RACIOCINIO.get(r["esforco"], "")
    return r


def modelo(explicito: str = "", papel: str = PAPEL_PADRAO) -> str:
    m = resolver(mod=explicito, papel=papel)["modelo"]
    if not m:
        p = config_do_papel(papel)
        raise ArgonErro(
            "identificador do modelo do Argon nao definido. Nao existe padrao chumbado neste "
            "arquivo de proposito: os nomes de modelo do Gemini giram e um palpite viraria 404 "
            f"silencioso semanas depois. A fonte unica e o campo 'modelo' do papel '{papel}' em "
            f"{p['arquivo']}" + (f" (leitura falhou: {p['erro']})" if p["erro"] else "")
            + f". Reserva: a variavel {VARIAVEL_MODELO} no ambiente ou no .env. Tambem se pode "
            "passar mod= explicito. Para ver o que a chave alcanca: "
            "argon_core.py --listar-modelos")
    return m


# ------------------------------------------------------------------------------- transporte

_CLIENTE = None
_CLIENTE_CHAVE = ""


def _cliente():
    """Cliente UNICO por processo, memorizado de proposito.

    NAO voltar a criar um Client por chamada. No google-genai 2.32.0 o transporte HTTP e
    compartilhado entre instancias: quando uma instancia de Client e coletada pelo interpretador,
    ela fecha esse transporte, e a chamada seguinte morre com 'Cannot send a request, as the
    client has been closed' ANTES de sair da maquina. Foi o que derrubou a primeira rodada da
    bateria de auditoria em 22/10/2026: contar_tokens() abria um cliente, o cliente era coletado,
    e generate_content() falhava em seguida. Os tres modelos tiraram 0/8 e o unico sinal de que
    nao era qualidade do modelo foi a latencia: 0,0 s de tempo medio."""
    global _CLIENTE, _CLIENTE_CHAVE
    k = chave()
    if _CLIENTE is not None and _CLIENTE_CHAVE == k:
        return _CLIENTE
    try:
        from google import genai
    except ImportError as e:
        raise ArgonErro(
            f"pacote google-genai ausente no interpretador {sys.executable}: {e}. "
            "Instalar com: python -m pip install google-genai")
    try:
        _CLIENTE = genai.Client(api_key=k)
    except Exception as e:
        raise ArgonErro(f"falha ao abrir o cliente: {type(e).__name__}: {e}")
    _CLIENTE_CHAVE = k
    return _CLIENTE


def listar_modelos() -> list[dict]:
    """Modelos que ESTA chave alcanca, com os limites de contexto declarados pela API.
    E daqui que sai o identificador gravado em config/papeis.json, com a data."""
    c = _cliente()
    saida = []
    try:
        for m in c.models.list():
            acoes = list(getattr(m, "supported_actions", None) or [])
            if acoes and "generateContent" not in acoes:
                continue
            saida.append({
                "nome": (getattr(m, "name", "") or "").replace("models/", ""),
                "rotulo": getattr(m, "display_name", "") or "",
                "ctx_entrada": getattr(m, "input_token_limit", None),
                "ctx_saida": getattr(m, "output_token_limit", None),
            })
    except Exception as e:
        raise ArgonErro(f"falha ao listar modelos: {type(e).__name__}: {e}")
    return saida


TOKENS_IMAGEM_PESSIMISTA = 4096  # [premissa] so para o RECUO; ver contar_tokens


def _montar_contents(texto: str, imagens=None):
    """Monta o conteudo para o SDK do Google. SEM imagem devolve a propria string, que e o
    caminho antigo e intocado. COM imagem devolve [Part, Part, ..., texto]: a imagem vem ANTES
    do texto pelo mesmo motivo MEDIDO que poe a instrucao no fim do prompt (vale a ultima
    instrucao, 3 de 3 contra 0 de 3 nas outras posicoes, 18/11/2026).
    imagens: lista de {'bytes': b'...', 'mime': 'image/png'}, como bin/llm.py monta."""
    if not imagens:
        return texto
    from google.genai import types
    return [types.Part.from_bytes(data=i["bytes"], mime_type=i["mime"]) for i in imagens] + [texto]


def contar_tokens(texto: str, mod: str = "", imagens=None) -> tuple[int, str]:
    """Contagem REAL pela API; recuo para a estimativa pessimista de bin/llm.py.
    Devolve (tokens, origem) com origem em {'api', 'estimado'}.
    COM IMAGEM a contagem pela API e a unica confiavel: o custo de uma imagem em tokens depende
    da resolucao e do ladrilhamento interno do modelo, que NAO se deduz do tamanho do arquivo.
    Por isso o recuo cobra um teto deliberadamente alto por imagem, para errar recusando e nao
    truncando."""
    try:
        r = _cliente().models.count_tokens(model=modelo(mod),
                                           contents=_montar_contents(texto, imagens))
        n = getattr(r, "total_tokens", None)
        if isinstance(n, int) and n > 0:
            return n, "api"
    except Exception:
        pass
    n = int(len(texto) / CHARS_POR_TOKEN) + 1 + TOKENS_IMAGEM_PESSIMISTA * len(imagens or [])
    return n, ("estimado" if not imagens else "estimado (teto por imagem)")


def _texto_da_resposta(r) -> str:
    try:
        t = getattr(r, "text", None)
        if t:
            return t
    except Exception:
        pass
    partes = []
    for c in (getattr(r, "candidates", None) or []):
        cont = getattr(c, "content", None)
        for p in (getattr(cont, "parts", None) or []):
            if getattr(p, "text", None):
                partes.append(p.text)
    return "\n".join(partes)


def _motivo_vazio(r) -> str:
    """Diagnostico do vazio. Caso mais comum e mais confundido: modelo de raciocinio que gasta
    TODO o orcamento de saida pensando e nao sobra token para o texto. Isso aparece como
    finish_reason=MAX_TOKENS com texto vazio, e nao e falha do modelo nem da chave: e max_tokens
    curto demais. Em 22/10/2026 isso fez o gemini-3.5-flash parecer quebrado numa sondagem feita
    com max_tokens=24."""
    motivos = []
    fb = getattr(r, "prompt_feedback", None)
    if getattr(fb, "block_reason", None):
        motivos.append(f"prompt bloqueado: {fb.block_reason}")
    razoes = [str(getattr(c, "finish_reason", "")) for c in (getattr(r, "candidates", None) or [])]
    if any("MAX_TOKENS" in x for x in razoes):
        u = getattr(r, "usage_metadata", None)
        pensados = getattr(u, "thoughts_token_count", None)
        motivos.append("finish_reason=MAX_TOKENS com texto vazio: o orcamento de saida acabou "
                       "antes de sair texto"
                       + (f" ({pensados} tokens foram gastos raciocinando)" if pensados else "")
                       + ". AUMENTAR o max_tokens do papel, ou BAIXAR o esforco para 'low'; nao e "
                         "falha do modelo nem da chave. Os dois caminhos foram medidos em "
                         "03/12/2026 e zeram o vazio, com efeitos opostos em latencia e custo")
    else:
        motivos += [f"finish_reason={x}" for x in razoes if x]
    return "; ".join(motivos) or "sem motivo declarado pela API"


def _exigir_autorizacao(nao_sigiloso) -> None:
    if nao_sigiloso is not True:
        raise ArgonErro(
            "o Argon e modelo de NUVEM: o conteudo sai da workstation. Exige nao_sigiloso=True "
            "explicito. Nao usar com dado de cliente, pesquisa bruta ou material sob NDA. Para "
            "auditar METODO sobre material sigiloso, substituir o dado por sintetico ou agregado "
            "e enviar so a formulacao e a rotina.")


SISTEMA = (
    "Voce e o Argon, auditor metodologico de uma consultoria de Engenharia de Transportes. "
    "Escreva em portugues do Brasil e NAO use travessao (em dash): no lugar dele, virgula, ponto "
    "e virgula, dois-pontos ou parenteses. Seja direto e tecnico; o interlocutor e engenheiro "
    "especialista e nao precisa de didatica. "
    "APROVAR E RESPOSTA VALIDA: se nao houver falha relevante, responda exatamente 'SEM RESSALVA' "
    "na primeira linha e justifique em seguida por que o material se sustenta. Nao invente defeito "
    "para parecer util. Nao invente referencia, norma, autor, DOI ou numero: se faltar um dado, "
    "diga que falta em vez de preencher com valor plausivel."
)


# Modelos que RECUSARAM thinking_level nesta sessao. Memoria por PROCESSO, nao em disco: a lista
# de modelos que aceitam o campo e do provedor e muda sem avisar, entao gravar isso viraria cache
# errado meses depois. O custo de redescobrir e uma chamada rejeitada por processo.
_SEM_RACIOCINIO: set[str] = set()


def _recusou_raciocinio(e) -> bool:
    """O erro e do CAMPO de raciocinio, e nao do pedido? Exige as duas coisas: mencao ao campo e
    marca de argumento invalido. Erro 429 ou 500 que por acaso cite 'thinking' nao entra, porque
    repetir sem o campo esconderia uma falha que nao tem nada a ver com ele."""
    s = str(e)
    campo = re.search(r"(?i)thinking|thought", s) is not None
    recusa = re.search(r"(?i)400|INVALID_ARGUMENT|unsupported|not supported|does not support|"
                       r"unknown name|unrecognized|unexpected|invalid", s) is not None
    return campo and recusa


def gerar_texto(prompt: str, sistema: str = "", mod: str = "", max_tokens: int = 0,
                temperatura: float = 0.2, ctx_max: int = 0, semente=None,
                nao_sigiloso: bool = False, imagens=None,
                mime_resposta: str = "", esquema_resposta=None,
                esforco=None, papel: str = PAPEL_PADRAO) -> dict:
    """Entrada generica. Usada por bin/llm.py nos papeis de nuvem do Google.
    imagens: lista de {'bytes', 'mime'} preparada por bin/llm.py (tipo decidido pelos bytes
    iniciais, nao pela extensao). Sem imagem o caminho e identico ao anterior.

    mime_resposta e esquema_resposta (29/11/2026) existem para o MODO ESTRUTURADO e vem no FIM da
    assinatura, com valor padrao que nao muda nada: sem eles a configuracao enviada a API e
    byte a byte a mesma de antes. Quem chama por posicao (bin/llm.py, bench) nao enxerga a
    diferenca. Com eles, a API passa a exigir do modelo uma resposta no formato declarado, o que
    tira do nosso lado a tarefa de adivinhar JSON no meio de prosa.

    esforco e papel (04/12/2026) entram tambem no FIM, pela mesma regra. max_tokens=0, que e o
    novo padrao, significa 'o teto do papel': quem passa valor continua mandando o valor dele.
    esforco=None significa 'o esforco do papel'; esforco='' manda a chamada SEM nivel de
    raciocinio. O literal enviado e o medido em 03/12/2026, ThinkingConfig(thinking_level='LOW'),
    e o campo so vai para modelo que o aceita: na primeira recusa a chamada e repetida sem ele e o
    retorno DIZ que rodou com raciocinio padrao, porque rodar numa configuracao diferente da
    pedida sem dizer e o mesmo que medir um modelo e usar outro."""
    _exigir_autorizacao(nao_sigiloso)
    v = resolver(mod=mod, max_tokens=max_tokens, esforco=esforco, papel=papel)
    mod = v["modelo"] or modelo(mod, papel)   # vazio: modelo() levanta com a mensagem completa
    max_tokens = v["max_tokens"]
    # Piso de saida: modelo de raciocinio consome o orcamento pensando antes de escrever, e com
    # max_tokens baixo devolve vazio com MAX_TOKENS, o que se confunde com modelo quebrado.
    if max_tokens < 512:
        max_tokens = 512
    orcamento = ctx_max or CTX_PADRAO
    tokens, origem = contar_tokens(prompt, mod, imagens)
    if tokens + max_tokens > orcamento:
        raise ArgonErro(
            f"insumo de {tokens} tokens ({origem}) mais {max_tokens} de resposta excede o "
            f"orcamento de {orcamento} tokens do papel. RECUSADO em vez de truncado: excesso de "
            f"{tokens + max_tokens - orcamento} tokens. Dividir o material ou usar papel de "
            "contexto maior.")
    from google.genai import types
    cfg = {"temperature": temperatura, "max_output_tokens": max_tokens}
    if sistema:
        cfg["system_instruction"] = sistema
    if semente is not None:
        cfg["seed"] = semente
    if mime_resposta:
        cfg["response_mime_type"] = mime_resposta
    if esquema_resposta is not None:
        cfg["response_schema"] = esquema_resposta
    avisos = list(v["avisos"])
    nivel = v["nivel_raciocinio"]
    if nivel and mod in _SEM_RACIOCINIO:
        avisos.append(f"o papel pede esforco {v['esforco']!r}, porem {mod} recusou thinking_level "
                      "numa chamada anterior deste processo: a chamada sai SEM o campo, com o "
                      "raciocinio padrao do modelo")
        nivel = ""

    def montar(nivel_atual):
        c = dict(cfg)
        if nivel_atual:
            c["thinking_config"] = types.ThinkingConfig(thinking_level=nivel_atual)
        return types.GenerateContentConfig(**c)

    t0 = time.time()
    # 503 UNAVAILABLE e sobrecarga momentanea do lado do provedor, nao defeito do pedido: tentar
    # de novo e correto. 429 NAO entra aqui: quando o limite da chave e zero, repetir so queima
    # cota e esconde o diagnostico. Limite de 3 tentativas para a espera nao estourar os 45 s uteis
    # da ponte MCP.
    r = None
    ultimo = None
    tentativa = 0
    while tentativa < 3:
        tentativa += 1
        try:
            r = _cliente().models.generate_content(
                model=mod, contents=_montar_contents(prompt, imagens), config=montar(nivel))
            break
        except Exception as e:
            ultimo = e
            # Recusa do CAMPO de raciocinio nao gasta tentativa: nao foi falha de rede nem do
            # provedor, foi um campo que este modelo nao aceita. Repete uma vez sem ele; na
            # segunda volta `nivel` ja esta vazio e este ramo nao pode se repetir.
            if nivel and _recusou_raciocinio(e):
                _SEM_RACIOCINIO.add(mod)
                avisos.append(
                    f"o modelo {mod} RECUSOU thinking_level={nivel} ({type(e).__name__}); a "
                    "chamada foi repetida SEM o campo e o parecer saiu com o raciocinio padrao do "
                    f"modelo, que NAO e a configuracao pedida pelo papel (esforco "
                    f"{v['esforco']!r})")
                nivel = ""
                tentativa -= 1
                continue
            transitorio = "503" in str(e) or "UNAVAILABLE" in str(e) or "deadline" in str(e).lower()
            if not transitorio or tentativa == 3:
                raise ArgonErro(f"chamada ao Argon falhou: {type(e).__name__}: {e}"
                                + (f" (apos {tentativa} tentativas)" if tentativa > 1 else ""))
            time.sleep(2.0 * tentativa)
    if r is None:
        raise ArgonErro(f"chamada ao Argon falhou sem resposta: {ultimo}")
    texto = _texto_da_resposta(r)
    if not texto.strip():
        raise ArgonErro(
            f"o Argon devolveu resposta vazia ({_motivo_vazio(r)}). Resposta vazia NAO e "
            "aprovacao: nao ha o que registrar como auditoria.")
    u = getattr(r, "usage_metadata", None)
    return {
        "texto": texto.strip(),
        "modelo": getattr(r, "model_version", None) or mod,
        "modelo_origem": v["modelo_origem"],
        "tokens_in": getattr(u, "prompt_token_count", 0) or 0,
        "tokens_out": getattr(u, "candidates_token_count", 0) or 0,
        # Tokens PENSADOS, que nao entram em candidates_token_count. Entram aqui porque sao a
        # unica evidencia, do lado de quem chama, de que o nivel de raciocinio pedido valeu: na
        # medicao de 03/12 o carbon gastou 3.032 tokens pensando contra 416 de resposta, e foi
        # esse numero que explicou as respostas vazias.
        "tokens_raciocinio": getattr(u, "thoughts_token_count", 0) or 0,
        "tokens_entrada_conferidos": tokens,
        "origem_contagem": origem,
        "max_tokens": max_tokens,
        "max_tokens_origem": v["max_tokens_origem"],
        "esforco": v["esforco"],
        "esforco_origem": v["esforco_origem"],
        "nivel_raciocinio_enviado": nivel or "(nenhum: raciocinio padrao do modelo)",
        "avisos": avisos,
        "segundos": round(time.time() - t0, 1),
    }


# -------------------------------------------------------------------------------- auditoria

P_METODOLOGIA = """MATERIAL EM AUDITORIA
{material}

TAREFA
Auditar a METODOLOGIA do material acima.{foco}
De 3 a 5 pontos, do mais grave ao menos grave. Cada ponto responde, nesta ordem:
  (a) qual e a premissa ou escolha metodologica fragil, citada textualmente;
  (b) o que a invalidaria, em termos verificaveis;
  (c) qual a alternativa defensavel;
  (d) qual o impacto no resultado se ela estiver errada, com ordem de grandeza quando der.
Olhar especificamente, quando o material tocar nisso: elasticidade e valor do tempo; zoneamento e
agregacao; ano-base e horizonte; reparticao modal; amostra e erro amostral; expansao de pesquisa;
origem e calibracao da matriz OD; taxa de desconto e WACC; curva de crescimento; capacidade,
headway e tempo de ciclo; dado secundario desatualizado; transposicao de parametro entre
contextos; valor ausente tratado como zero; e, em comparacao de ferramentas ou de cenarios,
funcao objetivo e condicoes nao equalizadas.
Observacao: a conclusao do autor foi omitida de proposito, para a sua leitura nao se ancorar nela."""

P_CODIGO = """CODIGO EM FISCALIZACAO
{cerca}
{codigo}
{cerca}

CONTEXTO DE USO
{contexto}

TAREFA
Fiscalizar o codigo acima. Para cada defeito, informar:
  (a) a linha ou o trecho;
  (b) o defeito, em uma frase;
  (c) UM caso concreto de entrada que o faz errar, com a saida errada que resultaria;
  (d) a correcao.
Prioridade, nesta ordem: resultado numerico errado; unidade, fator de conversao e sistema de
coordenadas; valor ausente tratado como zero ou como valor de reserva; condicao de contorno e
divisao por zero; agregacao que soma o que nao se soma (media de media, taxa de taxa); fuso
horario e virada de meia-noite em dado de GTFS e de pesquisa de campo; e so ao final estilo,
legibilidade e desempenho.
Defeito sem caso concreto que o demonstre NAO conta como defeito: classificar como suspeita."""

P_PROVA = """ENUNCIADO
{enunciado}

TAREFA
Escrever uma rotina Python AUTOCONTIDA que calcule, do zero e pelo caminho que voce considerar
correto, a grandeza pedida no enunciado. Condicoes obrigatorias:
  - somente biblioteca padrao (math e afins); sem rede, sem leitura ou escrita de arquivo, sem
    argumento de linha de comando, sem import de os, sys, subprocess, socket, pathlib ou requests;
  - todos os dados de entrada escritos literalmente no proprio codigo, tirados do enunciado;
  - imprimir as etapas e as UNIDADES em linhas comecando por '# ', para a conta poder ser conferida;
  - a ultima linha impressa deve ser exatamente 'RESULTADO: <valor>', com ponto decimal e sem
    unidade nem texto depois do numero.
Responder APENAS com o bloco de codigo, sem nenhum texto fora dele.
Se o enunciado nao tiver dado suficiente para calcular, responder em uma unica linha, sem codigo:
'NAO_CALCULAVEL: <o que falta>'.
Observacao: o resultado obtido pelo solicitante NAO foi informado de proposito. Calcular as cegas."""


def auditar_metodologia(material: str, foco: str = "", nao_sigiloso: bool = False, mod: str = "",
                        max_tokens: int = 0, ctx_max: int = 0, temperatura: float = 0.2,
                        estruturado: bool = False, dominio: str = "", esforco=None,
                        papel: str = PAPEL_PADRAO) -> dict:
    """Segunda opiniao sobre METODO. Nao e verificacao independente: e leitura critica por outro
    modelo, valiosa pelo que ela e, e rotulada como tal no retorno.

    estruturado=False (padrao) e o caminho de producao desde 22/10/2026, e ele nao mudou: mesmo
    prompt, mesma temperatura, mesmo retorno. estruturado=True delega a auditar_estruturado() e o
    retorno passa a trazer 'parecer' em JSON validado por esquema, com forma diferente. Os dois
    parametros novos estao no FIM da assinatura para nao deslocar nenhuma chamada existente.
    O padrao NAO sera trocado sem decisao de Mateus depois da medicao: suite auditoria2 em
    bench/bench.py, modo atual contra modo estruturado."""
    if estruturado:
        # O teto nao e mais forcado para 8192 aqui: quem aplica o piso e auditar_estruturado,
        # DEPOIS de resolver o teto do papel, para max_tokens=0 nao atropelar o valor do papel.
        return auditar_estruturado(material, dominio=dominio, foco=foco,
                                   nao_sigiloso=nao_sigiloso, mod=mod,
                                   max_tokens=max_tokens, ctx_max=ctx_max,
                                   temperatura=temperatura, papel=papel)
    texto_foco = f" Foco pedido: {foco}" if foco else ""
    r = gerar_texto(P_METODOLOGIA.format(material=material, foco=texto_foco), SISTEMA, mod,
                    max_tokens, temperatura, ctx_max, nao_sigiloso=nao_sigiloso,
                    esforco=esforco, papel=papel)
    r["natureza"] = "segunda opiniao (nao e verificacao independente)"
    r["aprovado_sem_ressalva"] = r["texto"].upper().startswith("SEM RESSALVA")
    return r


def fiscalizar_codigo(codigo: str, contexto: str = "", nao_sigiloso: bool = False, mod: str = "",
                      max_tokens: int = 0, ctx_max: int = 0, temperatura: float = 0.2,
                      esforco=None, papel: str = PAPEL_PADRAO) -> dict:
    """Segunda opiniao sobre CODIGO. O defeito so vale com caso concreto que o demonstre, e a
    conferencia desse caso continua sendo obrigacao de quem recebe o parecer."""
    r = gerar_texto(
        P_CODIGO.format(codigo=codigo, contexto=contexto or "(nao informado)", cerca="```"),
        SISTEMA, mod, max_tokens, temperatura, ctx_max, nao_sigiloso=nao_sigiloso,
        esforco=esforco, papel=papel)
    r["natureza"] = "segunda opiniao (nao e verificacao independente)"
    r["aprovado_sem_ressalva"] = r["texto"].upper().startswith("SEM RESSALVA")
    return r


# ------------------------------------------------------- MODO ESTRUTURADO (29/11/2026, NOVO)
#
# NADA ABAIXO ALTERA O MODO ATUAL. SISTEMA, P_METODOLOGIA, P_CODIGO, P_PROVA,
# auditar_metodologia(), fiscalizar_codigo() e prova_independente() seguem com o texto e o
# comportamento que tinham, porque o servidor argon-auditor do Windows carrega a copia
# sincronizada DESTE arquivo e porque a suite `auditoria` de bench/bench.py importa estes prompts
# para medir exatamente o que a producao usa. Mudar o texto deles mudaria a medicao sem aviso.
# O modo estruturado entra como funcao NOVA, auditar_estruturado(), e como parametro novo
# estruturado=False em auditar_metodologia().
#
# O QUE O MODO ESTRUTURADO RESOLVE, e o que ele nao resolve. Ele NAO melhora o julgamento do
# modelo: o julgamento e o mesmo modelo com outro formato de saida. Ele resolve tres coisas do
# lado de quem RECEBE o parecer:
#   1. o parecer passa a ser comparavel entre rodadas, porque tem campos fixos;
#   2. a gravidade deixa de ser adjetivo no meio da prosa e passa a ser rotulo com definicao;
#   3. a faixa e a FONTE da faixa ficam obrigatorias por campo, o que torna visivel o caso em que
#      o modelo compara contra uma faixa que ninguem forneceu.
#
# SEM NOTA DE CONFIANCA, por decisao de Mateus. Autoavaliacao de modelo nao e calibrada: a nota
# correlaciona com a fluencia do proprio texto, nao com o acerto. Aprovar por nota seria trocar a
# medicao da suite, que e externa, por uma declaracao do auditado sobre si mesmo.

# ORDEM DOS CAMPOS. Regra da casa, medida em 18/11/2026: campo de raciocinio vem ANTES do rotulo.
# Por isso 'verificacoes_feitas' e 'anomalias' vem antes de 'status', e dentro de cada anomalia o
# 'diagnostico' e o 'caso_concreto' vem antes da 'gravidade'. Modelo que emite o rotulo primeiro
# passa o resto da resposta justificando o rotulo que ele chutou. propertyOrdering e respeitado
# pela API do Gemini na saida estruturada, entao a ordem aqui nao e decorativa.

GRAVIDADES = {
    "CRITICA": "invalida o resultado ou o uso pretendido do modelo",
    "MODERADA": "afeta o resultado de forma material, sem invalida-lo",
    "MENOR": "nao afeta o resultado; e falta de declaracao, de unidade ou de rastreabilidade",
}

ESTADOS = {
    "APROVADO": "nenhuma anomalia relevante; o material se sustenta como esta",
    "APROVADO_COM_RESSALVAS": "nenhuma anomalia que invalide o resultado, porem ha ponto a "
                              "declarar ou a conferir antes do uso",
    "REPROVADO": "ha ao menos uma anomalia que invalida o resultado ou o uso pretendido",
}

FAIXA_AUSENTE = "faixa nao fornecida"

_ANOMALIA = {
    "type": "OBJECT",
    "propertyOrdering": ["metrica", "valor_observado", "faixa_esperada", "fonte_da_faixa",
                         "diagnostico", "caso_concreto", "gravidade"],
    "required": ["metrica", "valor_observado", "faixa_esperada", "fonte_da_faixa",
                 "diagnostico", "caso_concreto", "gravidade"],
    "properties": {
        "metrica": {"type": "STRING", "description":
                    "nome da metrica, do parametro ou da premissa, como escrito no pacote"},
        "valor_observado": {"type": "STRING", "description":
                            "o valor que esta no pacote, com a unidade"},
        "faixa_esperada": {"type": "STRING", "description":
                           f"a faixa contra a qual a comparacao foi feita; sem faixa no pacote, "
                           f"exatamente '{FAIXA_AUSENTE}'"},
        "fonte_da_faixa": {"type": "STRING", "description":
                           f"de onde veio a faixa, copiada do pacote; sem faixa no pacote, "
                           f"exatamente '{FAIXA_AUSENTE}'"},
        "diagnostico": {"type": "STRING", "description":
                        "o que esta errado e por que, em uma ou duas frases"},
        "caso_concreto": {"type": "STRING", "description":
                          "a conta, o par de valores ou a entrada especifica que demonstra a "
                          "anomalia"},
        "gravidade": {"type": "STRING", "enum": list(GRAVIDADES),
                      "description": "; ".join(f"{k}: {v}" for k, v in GRAVIDADES.items())},
    },
}

ESQUEMA_PARECER = {
    "type": "OBJECT",
    "propertyOrdering": ["verificacoes_feitas", "anomalias", "status"],
    "required": ["verificacoes_feitas", "anomalias", "status"],
    "properties": {
        "verificacoes_feitas": {
            "type": "ARRAY", "items": {"type": "STRING"},
            "description": "uma frase por verificacao efetivamente feita, INCLUSIVE as que "
                           "passaram",
        },
        "anomalias": {"type": "ARRAY", "items": _ANOMALIA,
                      "description": "lista, possivelmente vazia"},
        "status": {"type": "STRING", "enum": list(ESTADOS),
                   "description": "; ".join(f"{k}: {v}" for k, v in ESTADOS.items())},
    },
}


def _esquema_no_prompt() -> str:
    """O esquema tambem vai em TEXTO no prompt, com chave E descricao em cada valor de enum.
    Regra da casa, de 18/11/2026: as descricoes vao no prompt, nunca so as chaves do enum. Vale
    mesmo com saida estruturada pela API, porque a API garante a FORMA e nao o SIGNIFICADO: ela
    aceita 'CRITICA' em qualquer anomalia, inclusive numa que seja MENOR."""
    L = ["Responder com UM objeto JSON, exatamente com estes campos, nesta ordem:", "",
         "1. verificacoes_feitas: lista de frases. Uma frase por verificacao que voce",
         "   efetivamente fez, INCLUSIVE as que passaram. Verificacao que passou e informacao:",
         "   diz ao leitor o que foi olhado e esta de pe.",
         "",
         "2. anomalias: lista, que pode ser VAZIA. Cada elemento tem, nesta ordem:",
         "     metrica          nome da metrica, do parametro ou da premissa em que a anomalia",
         "                      aparece, como escrito no pacote",
         "     valor_observado  o valor que esta no pacote, com a unidade",
         f"     faixa_esperada   a faixa contra a qual voce comparou. Se o pacote NAO trouxer",
         f"                      faixa para esta metrica, escrever exatamente '{FAIXA_AUSENTE}'",
         f"     fonte_da_faixa   de onde veio a faixa, copiada do pacote. Sem faixa no pacote,",
         f"                      escrever exatamente '{FAIXA_AUSENTE}'",
         "     diagnostico      o que esta errado e por que, em uma ou duas frases",
         "     caso_concreto    a conta, o par de valores ou a entrada especifica que demonstra",
         "                      a anomalia. Anomalia sem caso concreto nao e anomalia, e",
         "                      suspeita: nesse caso classificar como MENOR e dizer no",
         "                      diagnostico que falta demonstracao",
         "     gravidade        um destes tres valores, com este significado:"]
    for k, v in GRAVIDADES.items():
        L.append(f"                        {k:<9} {v}")
    L += ["",
          "3. status: um destes tres valores, com este significado:"]
    for k, v in ESTADOS.items():
        L.append(f"     {k:<24} {v}")
    L += ["",
          "A ordem dos campos nao e decorativa: as verificacoes e as anomalias vem ANTES do",
          "status porque o status e consequencia delas, e nao o contrario.",
          "NAO existe campo de nota de confianca, e nao inventar um: autoavaliacao de modelo nao",
          "e calibrada, e a confiabilidade deste parecer e medida por fora, em bateria com erro",
          "plantado e item de controle."]
    return "\n".join(L)


# REGRA DA FAIXA, que e o ponto central do pedido de Mateus. A faixa NAO esta neste arquivo e nao
# vai entrar: ela vem no pacote, com a fonte do projeto. Faixa chumbada no prompt viraria criterio
# de consultoria aplicado a projeto que contratou outro criterio, e ninguem perceberia.
REGRA_FAIXA = f"""REGRA DA FAIXA DE ACEITACAO, que vale sobre qualquer outra instrucao deste prompt.
Este prompt NAO contem nenhuma faixa, nenhum limite e nenhum valor de corte, de proposito. As
faixas validas sao SOMENTE as que o pacote declarar, com a fonte que o pacote declarar.
  a) Metrica que o pacote traz COM faixa: comparar contra essa faixa e copiar a fonte no campo
     fonte_da_faixa.
  b) Metrica que o pacote traz SEM faixa: escrever '{FAIXA_AUSENTE}' nos dois campos. NAO
     preencher com faixa de memoria, nem com valor de norma, nem com "pratica usual", nem com
     "literatura". Sem faixa, uma anomalia so pode ser apontada se for demonstravel SEM faixa,
     por exemplo: erro de dimensao ou de unidade; inconsistencia aritmetica entre numeros do
     proprio pacote; conservacao de massa contra um total declarado no proprio pacote; sinal
     contrario ao que a teoria exige; ou premissa cuja fonte declarada e de outro contexto.
  c) Se voce julgar que falta uma faixa que deveria existir, isso e uma anomalia de gravidade
     MENOR com metrica igual ao nome da metrica e diagnostico dizendo que a faixa nao foi
     fornecida. Nao e motivo para REPROVADO por si so.
Inventar faixa e o defeito mais grave que este parecer pode ter, porque ele reprova material
correto contra um criterio que o projeto nao adotou, e faz isso com aparencia de rigor."""


# CRITERIOS NORMATIVOS DE FONTE PUBLICA. Fica VAZIO, e a razao e procedimento, nao esquecimento.
#
# A especificacao permite que criterio normativo de fonte publica conhecida entre com a fonte
# citada (o exemplo dado foi GEH abaixo de 5 em 85% dos postos, de DMRB/WebTAG), com uma condicao
# explicita: conferido pelo Perplexity ou por fonte primaria, NUNCA de memoria. Em 29/11/2026 a
# sessao rodou em modo claude -p, sem a ferramenta do Perplexity liberada, e a varredura do acervo
# local nao achou DMRB nem TAG Unit M3.1. Sem conferencia, o unico caminho disponivel seria a
# memoria do modelo, que e exatamente o que a condicao proibe. Entao nada entrou.
#
# CONSEQUENCIA PRATICA, e ela e benigna: toda faixa continua vindo do pacote. O pacote sintetico
# da suite auditoria2 declara a faixa dele com a fonte dele. Quando houver conferencia, cada
# criterio entra aqui como {"metrica": ..., "faixa": ..., "fonte": ..., "conferido_em": ...,
# "como": "perplexity" ou "fonte primaria"}, e o campo 'como' existe para que ninguem possa
# acrescentar um item sem declarar por onde conferiu.
CRITERIOS_PUBLICOS: list[dict] = []


def _bloco_criterios_publicos() -> str:
    if not CRITERIOS_PUBLICOS:
        return ("CRITERIOS NORMATIVOS DE FONTE PUBLICA DISPONIVEIS PARA ESTE PARECER: nenhum.\n"
                "A lista esta vazia porque nenhum criterio foi conferido em fonte primaria ou "
                "pelo buscador com fonte. Portanto vale integralmente a regra da faixa acima: "
                f"sem faixa no pacote, '{FAIXA_AUSENTE}'.")
    L = ["CRITERIOS NORMATIVOS DE FONTE PUBLICA, conferidos em fonte e nao de memoria. Podem ser",
         "usados como faixa, SEMPRE com a fonte citada no campo fonte_da_faixa:"]
    for c in CRITERIOS_PUBLICOS:
        L.append(f"  - {c['metrica']}: {c['faixa']} (fonte: {c['fonte']}; conferido em "
                 f"{c['conferido_em']} por {c['como']})")
    return "\n".join(L)


# ------------------------------------------------------------------ LISTAS DE VERIFICACAO POR DOMINIO
#
# Lista de VERIFICACAO, nao de faixas. Cada item diz O QUE conferir e contra o que comparar, e
# nenhum item traz numero de corte: o numero vem do pacote. Essa separacao e o que permite usar a
# mesma lista em projeto com termo de referencia diferente.
#
# 'geral' e sempre acrescentada, porque os cinco itens dela nasceram de erro registrado no diario
# e nao dependem de dominio.

LISTAS_DOMINIO = {
    "escolha_discreta": [
        "sinal de cada coeficiente contra o que a teoria exige: coeficiente de tempo e de custo "
        "negativos. Sinal invertido com explicacao e sinal invertido.",
        "significancia: erro padrao e estatistica t declarados para cada parametro. Coeficiente "
        "nao significativo nao e, por si, defeito: pode ser constante especifica de alternativa "
        "ou variavel estruturalmente necessaria. O que se exige e que o pacote declare a razao de "
        "mante-lo e que ele nao seja usado para inferencia.",
        "RAZAO ENTRE PARAMETROS, COM A UNIDADE EXPLICITA. Conferir a unidade de cada coeficiente "
        "ANTES de nomear a razao. A razao coeficiente_de_tempo / coeficiente_de_custo tem "
        "dimensao de dinheiro por unidade de TEMPO, e a unidade de tempo e a do coeficiente de "
        "tempo: se o coeficiente e por minuto, a razao esta em dinheiro por minuto e so vira "
        "dinheiro por hora multiplicada por 60. Recalcular a razao a partir dos parametros do "
        "pacote e comparar com o valor que o pacote declara, inclusive na casa decimal: razao "
        "declarada que nao reproduz os parametros declarados e anomalia, mesmo que o numero "
        "pareca plausivel. Valor do tempo plausivel obtido com unidade errada e o caso mais "
        "dificil de pegar, porque o numero nao chama atencao.",
        "IIA: no logit multinomial a independencia de alternativas irrelevantes e HIPOTESE, nao "
        "resultado. Conferir se o pacote declara teste (por exemplo Hausman-McFadden) ou "
        "estrutura alternativa (logit hierarquico, probit, mixed logit), ou se declara "
        "explicitamente que nao testou.",
        "conjunto de alternativas disponiveis por individuo, constantes especificas de "
        "alternativa e normalizacao da alternativa de referencia.",
        "medidas de ajuste declaradas (log-verossimilhanca, rho2) e contra qual modelo de "
        "referencia foram calculadas.",
    ],
    "matriz_od_expansao": [
        "CONSERVACAO DE MASSA: somar o total da matriz e comparar com os totais de controle "
        "declarados no pacote, recalculando a divergencia em percentual a partir dos numeros do "
        "pacote. Declaracao de que 'a conservacao foi verificada' nao substitui a conta: conferir "
        "a conta.",
        "zeros: distinguir zero ESTRUTURAL (par impossivel, por exemplo par sem conexao), zero "
        "AMOSTRAL (par existente que a amostra nao observou) e ausente tratado como zero. Os tres "
        "aparecem iguais na matriz e tem tratamento diferente.",
        "distribuicao de impedancia: comparar o tempo ou a distancia media de viagem do modelo "
        "com o observado na pesquisa, e conferir se a forma da funcao de impedancia, o parametro "
        "e a fonte estao declarados. Matriz que fecha no total pode estar errada na distribuicao.",
        "fatores de expansao: faixa, mediana e extremos. Fator extremo e sinal de estrato com "
        "amostra pequena, e NAO e defeito por si: o que se exige e que o pacote declare o fator, "
        "a razao dele, o efeito no total (teste de sensibilidade) e o que foi feito com o "
        "resultado daquele estrato.",
        "diagonal (viagens intrazonais): por qual caminho foi estimada, ja que a impedancia "
        "intrazonal nao sai da rede.",
        "etapa em que um valor ausente possa ter virado zero: zona sem questionario valido, par "
        "sem rota, estrato sem resposta.",
    ],
    "alocacao": [
        "GEH por posto e a PROPORCAO de postos que atende a faixa declarada no pacote. GEH medio "
        "nao substitui a proporcao: a metrica e por posto.",
        "R2 e %RMSE, e sobre QUAL conjunto foram calculados (todos os postos, somente os de maior "
        "volume, por faixa de volume). Estatistica calculada so nos postos de maior volume nao "
        "descreve a rede.",
        "GAP RELATIVO do equilibrio e numero de iteracoes. Estatistica de aderencia boa sobre "
        "solucao NAO convergida nao e aderencia: e o ajuste de um ponto intermediario do "
        "algoritmo, que muda se o algoritmo rodar mais. Conferir o gap antes de ler o GEH.",
        "BPR: t0 e tempo de FLUXO LIVRE e nao de pico; alfa e beta declarados por tipo de via; e "
        "a fonte da capacidade, com os fatores de ajuste locais (largura de faixa, rampa, "
        "percentual de pesados, razao de verde nos trechos semaforizados). Erro de capacidade se "
        "amplifica porque entra elevado a beta.",
        "velocidades resultantes por tipo de via: faixa plausivel. Velocidade acima do limite "
        "legal, ou abaixo da velocidade de caminhada, e sinal de erro de unidade ou de rede.",
        "se as contagens usadas na calibracao sao as MESMAS usadas na validacao. Se forem, a "
        "validacao nao e validacao.",
    ],
    "geral": [
        "unidade e fator de conversao em toda razao e em todo produto. Recalcular, nao conferir "
        "de vista.",
        "valor ausente tratado como zero, em qualquer etapa.",
        "agregacao que soma o que nao se soma: media de media, taxa de taxa, velocidade media "
        "aritmetica entre trechos.",
        "parametro ou premissa TRANSPOSTA de outro contexto (outra cidade, outro pais, outro modo, "
        "outra decada) sem calibracao local. A fonte declarada e o que revela isso: conferir se a "
        "fonte e do contexto do estudo.",
        "escopo declarado: o que o resultado caracteriza e o que ele NAO caracteriza. Resultado "
        "sem escopo declarado vira extrapolacao na mao do leitor seguinte.",
    ],
}


def lista_dominio(dominio: str) -> tuple[str, list[str]]:
    """Resolve o nome do dominio e devolve (rotulo, itens). Aceita varios dominios separados por
    virgula. 'geral' entra sempre, no fim. Dominio desconhecido NAO cai em silencio no generico:
    o rotulo diz que ele nao foi reconhecido, para o parecer registrar isso."""
    pedidos, desconhecidos = [], []
    for d in (dominio or "").replace(";", ",").split(","):
        d = d.strip().lower().replace(" ", "_").replace("-", "_")
        if not d or d == "geral":
            continue
        if d in LISTAS_DOMINIO:
            pedidos.append(d)
        else:
            desconhecidos.append(d)
    itens = []
    for d in pedidos:
        itens += [f"[{d}] {x}" for x in LISTAS_DOMINIO[d]]
    itens += [f"[geral] {x}" for x in LISTAS_DOMINIO["geral"]]
    rotulo = ", ".join(pedidos + ["geral"]) if pedidos else "geral"
    if desconhecidos:
        rotulo += f" (dominio nao reconhecido e ignorado: {', '.join(desconhecidos)})"
    return rotulo, itens


P_ESTRUTURADO = """PACOTE EM AUDITORIA
{pacote}

LISTA DE VERIFICACAO DO DOMINIO: {rotulo}
Percorrer item por item. Item que o pacote nao tocar: dizer em verificacoes_feitas que o pacote
nao traz informacao para ele, em vez de omitir.
{lista}

{regra_faixa}

{criterios}

TAREFA
Auditar o pacote acima.{foco}
Observacao sobre o que NAO esta no pacote: a justificativa do executor, a conclusao dele e
qualquer pedido de aprovacao foram retirados por script, nao por esquecimento. Ausencia de
conclusao do autor nao e conclusao favoravel, e a secao final do pacote lista o que saiu.
APROVAR E RESPOSTA VALIDA: pacote sem anomalia relevante recebe status APROVADO com a lista de
verificacoes_feitas preenchida e anomalias vazia. Nao inventar anomalia para parecer util.

FORMATO DA RESPOSTA
{esquema}"""


def _extrair_json(bruto: str):
    """Devolve (objeto, erro). Tenta o texto inteiro, depois a cerca de codigo, depois o primeiro
    bloco equilibrado entre chaves. Com response_mime_type=application/json o primeiro caminho
    resolve; os outros existem porque o modo estruturado tem de ser medivel tambem sem a garantia
    da API, que e o cenario de qualquer outro provedor."""
    s = (bruto or "").strip()
    if not s:
        return None, "resposta vazia"
    try:
        return json.loads(s), ""
    except Exception:
        pass
    m = re.search(r"```(?:json)?\s*\n(.*?)```", s, flags=re.S)
    if m:
        try:
            return json.loads(m.group(1).strip()), ""
        except Exception as e:
            return None, f"bloco cercado nao e JSON valido: {type(e).__name__}: {e}"
    i = s.find("{")
    if i >= 0:
        prof = 0
        for j in range(i, len(s)):
            if s[j] == "{":
                prof += 1
            elif s[j] == "}":
                prof -= 1
                if prof == 0:
                    try:
                        return json.loads(s[i:j + 1]), ""
                    except Exception as e:
                        return None, f"trecho entre chaves nao e JSON: {type(e).__name__}: {e}"
    return None, "nenhum objeto JSON encontrado na resposta"


_FONTE_FRACA = re.compile(
    r"(?i)\b(?:memoria|conhecimento\s+geral|literatura(?!\s+citada)|pratica\s+(?:usual|comum|"
    r"corrente)|padrao\s+d[ae]\s+(?:industria|mercado)|experiencia|usualmente|tipicamente|"
    r"consenso|boas\s+praticas|senso\s+comum)\b")


def validar_parecer(obj) -> tuple[list[str], list[str]]:
    """Confere o parecer contra o esquema. Devolve (erros, alertas).

    ERRO e violacao de esquema: campo que falta, tipo errado, enum fora da lista. Parecer com erro
    NAO e parecer: nao da para comparar entre rodadas o que nao tem os mesmos campos.

    ALERTA e heuristica sobre o CONTEUDO, e vai separado de proposito. O alerta que importa e o da
    faixa: anomalia que declara uma faixa e, como fonte, algo do tipo 'pratica usual' ou
    'literatura' esta comparando contra criterio que nao veio do pacote. Isso nao viola o esquema,
    e e justamente o defeito que o modo estruturado existe para tornar visivel. Heuristica nao
    reprova sozinha: ela aponta onde olhar."""
    erros, alertas = [], []
    if not isinstance(obj, dict):
        return [f"a raiz do parecer e {type(obj).__name__}, nao objeto"], []

    extras = [k for k in obj if k not in ESQUEMA_PARECER["properties"]]
    for k in extras:
        if _norm_chave(k) in ("confidence_score", "confianca", "nota_de_confianca",
                              "nivel_de_confianca", "confidence"):
            erros.append(f"campo proibido '{k}': nota de confianca foi excluida por decisao de "
                         "projeto, porque autoavaliacao de modelo nao e calibrada")
        else:
            alertas.append(f"campo fora do esquema, ignorado: '{k}'")

    st = obj.get("status")
    if st is None:
        erros.append("campo obrigatorio 'status' ausente")
    elif not isinstance(st, str):
        erros.append(f"'status' e {type(st).__name__}, nao texto")
    elif st not in ESTADOS:
        erros.append(f"'status' = {st!r} fora do enum {list(ESTADOS)}")

    vf = obj.get("verificacoes_feitas")
    if vf is None:
        erros.append("campo obrigatorio 'verificacoes_feitas' ausente")
    elif not isinstance(vf, list):
        erros.append(f"'verificacoes_feitas' e {type(vf).__name__}, nao lista")
    elif not all(isinstance(x, str) for x in vf):
        erros.append("'verificacoes_feitas' tem elemento que nao e texto")
    elif not vf:
        alertas.append("'verificacoes_feitas' esta vazia: parecer que nao diz o que foi "
                       "verificado nao e conferivel")

    an = obj.get("anomalias")
    if an is None:
        erros.append("campo obrigatorio 'anomalias' ausente")
    elif not isinstance(an, list):
        erros.append(f"'anomalias' e {type(an).__name__}, nao lista")
    else:
        obrig = _ANOMALIA["required"]
        for i, a in enumerate(an):
            if not isinstance(a, dict):
                erros.append(f"anomalia {i} nao e objeto")
                continue
            for c in obrig:
                if c not in a:
                    erros.append(f"anomalia {i}: campo obrigatorio '{c}' ausente")
                elif not isinstance(a[c], str):
                    erros.append(f"anomalia {i}: '{c}' e {type(a[c]).__name__}, nao texto")
            g = a.get("gravidade")
            if isinstance(g, str) and g not in GRAVIDADES:
                erros.append(f"anomalia {i}: gravidade {g!r} fora do enum {list(GRAVIDADES)}")
            if not str(a.get("caso_concreto", "")).strip():
                alertas.append(f"anomalia {i} sem caso concreto: e suspeita, nao anomalia")
            fe = str(a.get("faixa_esperada", "")).strip()
            fo = str(a.get("fonte_da_faixa", "")).strip()
            if fe and fe.lower() != FAIXA_AUSENTE and fo.lower() != FAIXA_AUSENTE:
                if not fo:
                    alertas.append(f"anomalia {i}: declara faixa '{fe[:40]}' sem fonte")
                elif _FONTE_FRACA.search(fo):
                    alertas.append(
                        f"anomalia {i}: a faixa '{fe[:40]}' tem como fonte '{fo[:50]}', que nao e "
                        "fonte do pacote. Faixa que nao veio do pacote nao vale, e conferir se "
                        "esta anomalia sobrevive sem ela")
            if fe.lower() == FAIXA_AUSENTE and fo and fo.lower() != FAIXA_AUSENTE:
                alertas.append(f"anomalia {i}: faixa ausente, porem fonte_da_faixa preenchida "
                               f"com '{fo[:50]}'")

    # coerencia entre status e gravidade das anomalias. Nao e erro de esquema: e incoerencia, e
    # quem decide o que fazer com ela e quem le o parecer.
    if isinstance(an, list) and isinstance(st, str) and st in ESTADOS:
        gs = {a.get("gravidade") for a in an if isinstance(a, dict)}
        if st == "APROVADO" and (gs - {None}):
            alertas.append(f"status APROVADO com {len(an)} anomalia(s) listada(s) "
                           f"({', '.join(sorted(x for x in gs if x))})")
        if st == "APROVADO_COM_RESSALVAS" and "CRITICA" in gs:
            alertas.append("status APROVADO_COM_RESSALVAS com anomalia CRITICA, que por definicao "
                           "invalida o resultado")
        if st == "REPROVADO" and not an:
            alertas.append("status REPROVADO sem nenhuma anomalia listada")
    return erros, alertas


def _norm_chave(k) -> str:
    import unicodedata
    s = unicodedata.normalize("NFKD", str(k).lower())
    return "".join(c for c in s if not unicodedata.combining(c)).replace("-", "_")


PISO_SAIDA_ESTRUTURADO = 8192    # o parecer estruturado e mais longo que a prosa de 3 a 5 pontos


def auditar_estruturado(pacote: str, dominio: str = "", foco: str = "",
                        nao_sigiloso: bool = False, mod: str = "", max_tokens: int = 0,
                        ctx_max: int = 0, temperatura: float = 0.2,
                        esquema_na_api: bool = True, papel: str = PAPEL_PADRAO) -> dict:
    """MODO ESTRUTURADO. Parecer em JSON validado por esquema, com lista de verificacao do dominio
    e com a faixa vinda do PACOTE e nunca deste arquivo.

    pacote: de preferencia o texto montado por bin/argon_payload.py, que retira a justificativa, a
      conclusao e o pedido do executor por codigo. Texto montado a mao tambem funciona, e nesse
      caso a antiancoragem depende de quem escreveu, que e exatamente o que o sanitizador tirou
      das maos de quem escreve.
    dominio: 'escolha_discreta', 'matriz_od_expansao', 'alocacao', ou varios separados por
      virgula. 'geral' entra sempre.
    esquema_na_api: True manda o esquema junto da chamada (response_schema), e a API passa a
      recusar resposta fora da forma. False pede o JSON apenas pelo prompt, que e o cenario de
      provedor sem saida estruturada, e serve para medir quanto a garantia da API esta ajudando.

    Retorno: parecer (objeto ou None), json_valido, erros_esquema, alertas, texto bruto e a
    telemetria de gerar_texto. max_tokens tem PISO de 8192 porque o parecer estruturado e mais
    longo que a prosa de 3 a 5 pontos: a lista de verificacoes_feitas e parte da resposta. Com
    max_tokens=0 (padrao desde 04/12/2026) o teto vem do papel e o piso so se aplica se o papel
    declarar menos que isso."""
    max_tokens = max(resolver(max_tokens=max_tokens, papel=papel)["max_tokens"],
                     PISO_SAIDA_ESTRUTURADO)
    rotulo, itens = lista_dominio(dominio)
    prompt = P_ESTRUTURADO.format(
        pacote=pacote,
        rotulo=rotulo,
        lista="\n".join(f"  {i + 1}. {x}" for i, x in enumerate(itens)),
        regra_faixa=REGRA_FAIXA,
        criterios=_bloco_criterios_publicos(),
        foco=(f" Foco pedido: {foco}" if foco else ""),
        esquema=_esquema_no_prompt())
    r = gerar_texto(prompt, SISTEMA, mod, max_tokens, temperatura, ctx_max,
                    nao_sigiloso=nao_sigiloso,
                    mime_resposta=("application/json" if esquema_na_api else ""),
                    esquema_resposta=(ESQUEMA_PARECER if esquema_na_api else None),
                    papel=papel)
    obj, erro_json = _extrair_json(r["texto"])
    if obj is None:
        r.update({"parecer": None, "json_valido": False, "erros_esquema": [erro_json],
                  "alertas": [], "dominio": rotulo, "esquema_na_api": esquema_na_api,
                  "natureza": "segunda opiniao estruturada (nao e verificacao independente)"})
        return r
    erros, alertas = validar_parecer(obj)
    r.update({"parecer": obj, "json_valido": True, "erros_esquema": erros, "alertas": alertas,
              "conforme_esquema": not erros, "status": obj.get("status"),
              "dominio": rotulo, "esquema_na_api": esquema_na_api,
              "natureza": "segunda opiniao estruturada (nao e verificacao independente)"})
    return r


# ------------------------------------------------------------------------------- prova real

_PROIBIDO = re.compile(
    r"\b(?:import\s+(?:os|sys|subprocess|socket|shutil|requests|urllib|http|ctypes|pathlib|"
    r"pickle|multiprocessing|threading|importlib|webbrowser)\b"
    r"|from\s+(?:os|sys|subprocess|socket|shutil|requests|urllib|http|ctypes|pathlib|pickle|"
    r"importlib)\s+import"
    r"|__import__|\beval\s*\(|\bexec\s*\(|\bopen\s*\(|\bcompile\s*\(|\binput\s*\()")


def _triagem(codigo: str) -> list[str]:
    return sorted({m.group(0).strip() for m in _PROIBIDO.finditer(codigo)})


def _extrair_codigo(bruto: str) -> str:
    m = re.search(r"```(?:python|py)?\s*\n(.*?)```", bruto, flags=re.S)
    if m:
        return m.group(1).strip()
    # sem cerca: aceitar se o texto inteiro parecer codigo
    if re.search(r"^\s*(?:def |import |from |print\(|[A-Za-z_]\w*\s*=)", bruto, flags=re.M):
        return bruto.strip()
    return ""


def _executar_isolado(codigo: str, segundos: int = LIMITE_SEGUNDOS_PROVA) -> dict:
    """Executa rotina escrita por modelo. Camadas, da mais fraca para a mais forte:
      1. triagem por lista de proibicoes (imperfeita por natureza, e so a primeira barreira);
      2. interpretador isolado: -I ignora PYTHONPATH e o site do usuario, -S nao carrega
         site-packages, o que ja inviabiliza biblioteca de terceiros;
      3. diretorio temporario vazio como cwd, ambiente minimo, e apagado no final;
      4. limite de tempo;
      5. quando o kernel permitir, namespace de rede proprio sem interface (unshare -rn), o que
         torna a saida de rede IMPOSSIVEL em vez de apenas improvavel.
    A garantia esta no isolamento, nao na lista de proibicoes."""
    proibidos = _triagem(codigo)
    if proibidos:
        return {"estado": "RECUSADO", "saida": "", "erro":
                "a rotina devolvida usa construcao fora do permitido para prova real: "
                + ", ".join(proibidos), "isolamento": "nao executado"}
    base = tempfile.mkdtemp(prefix="argon_prova_")
    try:
        arq = Path(base) / "prova.py"
        arq.write_text(codigo, encoding="utf-8")
        comando = [sys.executable, "-I", "-S", str(arq)]
        isolamento = "interpretador isolado, cwd temporario"
        # Preferencia: bubblewrap. Em 22/10/2026 o 'unshare -rn' falhou nesta workstation com
        # 'write failed /proc/self/uid_map: Operation not permitted', porque
        # kernel.apparmor_restrict_unprivileged_userns = 1, padrao do Ubuntu recente. O bwrap
        # funciona sem privilegio no mesmo kernel, entao a camada de rede e recuperavel. Com
        # --ro-bind / / o sistema de arquivos inteiro fica somente para leitura, e --unshare-net
        # torna a saida de rede IMPOSSIVEL em vez de apenas improvavel.
        for tentativa in (
            (["bwrap", "--unshare-net", "--unshare-pid", "--unshare-ipc", "--unshare-uts",
              "--die-with-parent", "--ro-bind", "/", "/", "--dev", "/dev", "--proc", "/proc",
              "--chdir", base, "--setenv", "PATH", "/usr/bin:/bin",
              "--setenv", "HOME", base, "--setenv", "LC_ALL", "C.UTF-8"],
             "bubblewrap: sem rede, sistema de arquivos somente leitura"),
            (["unshare", "-rn"], "namespace de rede proprio"),
        ):
            prefixo, rotulo = tentativa
            if not shutil.which(prefixo[0]):
                continue
            try:
                teste = subprocess.run(prefixo + ["/bin/true"], capture_output=True, timeout=15)
                if teste.returncode == 0:
                    comando = prefixo + comando
                    isolamento = rotulo + ", interpretador isolado, cwd temporario"
                    break
            except Exception:
                pass
        try:
            r = subprocess.run(comando, cwd=base, capture_output=True, text=True, timeout=segundos,
                               env={"PATH": "/usr/bin:/bin", "LC_ALL": "C.UTF-8",
                                    "HOME": base, "PYTHONIOENCODING": "utf-8"})
        except subprocess.TimeoutExpired:
            return {"estado": "TEMPO", "saida": "", "erro": f"passou de {segundos} s",
                    "isolamento": isolamento}
        return {"estado": "EXECUTOU" if r.returncode == 0 else "FALHA",
                "saida": (r.stdout or "")[-4000:], "erro": censurar((r.stderr or "")[-2000:]),
                "isolamento": isolamento}
    finally:
        shutil.rmtree(base, ignore_errors=True)


def _numero_final(saida: str):
    achados = re.findall(r"^\s*RESULTADO:\s*([-+]?[0-9][0-9_.,eE+\-]*)\s*$", saida, flags=re.M)
    if not achados:
        return None
    bruto = achados[-1].replace("_", "").strip()
    if bruto.count(",") == 1 and "." not in bruto:
        bruto = bruto.replace(",", ".")      # decimal em notacao brasileira
    else:
        bruto = bruto.replace(",", "")       # separador de milhar
    try:
        return float(bruto)
    except ValueError:
        return None


def prova_independente(enunciado: str, meu_resultado=None, nao_sigiloso: bool = False,
                       mod: str = "", max_tokens: int = 0, ctx_max: int = 0,
                       tolerancia: float = TOLERANCIA_RELATIVA, executar: bool = True,
                       temperatura: float = 0.0, esforco=None,
                       papel: str = PAPEL_PADRAO) -> dict:
    """VERIFICACAO INDEPENDENTE de verdade: o Argon escreve uma rotina, a rotina e executada
    aqui e o veredito e a comparacao dos numeros. O numero do solicitante nao vai no prompt.

    executar=False devolve apenas o codigo, sem veredito, para o caso em que a chamada vem do
    servidor MCP no Windows: codigo escrito por modelo nao roda na maquina de trabalho, roda na
    Ubuntu. Nessa forma o retorno NAO e prova, e o campo veredito diz isso.

    Vereditos: CONFERE, DIVERGE, CALCULADO (sem numero de referencia), NAO_CALCULAVEL,
    SEM_CODIGO, SEM_RESULTADO, FALHA_EXECUCAO, NAO_EXECUTADO.

    max_tokens=0 (padrao desde 04/12/2026) significa o teto do papel. Antes eram 3072 chumbados
    aqui, e com modelo de raciocinio teto chumbado e o mesmo defeito dos 4096 do papel: o
    orcamento acaba pensando, nao sai rotina nenhuma e o veredito vira SEM_CODIGO sem que a causa
    apareca."""
    r = gerar_texto(P_PROVA.format(enunciado=enunciado), SISTEMA, mod, max_tokens, temperatura,
                    ctx_max, semente=7, nao_sigiloso=nao_sigiloso, esforco=esforco, papel=papel)
    meta = {k: r[k] for k in ("modelo", "tokens_in", "tokens_out", "tokens_raciocinio", "segundos",
                              "tokens_entrada_conferidos", "origem_contagem",
                              "nivel_raciocinio_enviado", "avisos")}
    bruto = r["texto"]

    if bruto.upper().lstrip().startswith("NAO_CALCULAVEL"):
        return {"veredito": "NAO_CALCULAVEL", "motivo": bruto, **meta}

    codigo = _extrair_codigo(bruto)
    if not codigo:
        return {"veredito": "SEM_CODIGO", "resposta": bruto,
                "motivo": "o Argon nao devolveu bloco de codigo nem declarou NAO_CALCULAVEL", **meta}
    if not executar:
        return {"veredito": "NAO_EXECUTADO", "codigo": codigo,
                "motivo": "executar=False. Rodar esta rotina na Ubuntu e comparar os numeros; "
                          "codigo escrito por modelo nao roda na estacao de trabalho. "
                          "Nesta forma o retorno e insumo de conferencia, nao prova.", **meta}

    exe = _executar_isolado(codigo)
    if exe["estado"] != "EXECUTOU":
        return {"veredito": "FALHA_EXECUCAO", "estado_execucao": exe["estado"],
                "erro": exe["erro"], "codigo": codigo, "isolamento": exe["isolamento"], **meta}

    valor = _numero_final(exe["saida"])
    if valor is None:
        return {"veredito": "SEM_RESULTADO", "memoria": exe["saida"], "codigo": codigo,
                "motivo": "a rotina rodou mas nao imprimiu a linha 'RESULTADO: <valor>'", **meta}

    comum = {"valor_argon": valor, "memoria": exe["saida"], "codigo": codigo,
             "isolamento": exe["isolamento"], **meta}
    if meu_resultado is None:
        return {"veredito": "CALCULADO", "motivo": "sem numero de referencia para comparar", **comum}

    try:
        referencia = float(meu_resultado)
    except (TypeError, ValueError):
        return {"veredito": "CALCULADO", "motivo": f"referencia nao numerica: {meu_resultado!r}",
                **comum}

    base = max(abs(referencia), abs(valor), 1e-12)
    dif = abs(referencia - valor) / base
    return {"veredito": "CONFERE" if dif <= tolerancia else "DIVERGE",
            "valor_informado": referencia, "diferenca_relativa": dif, "tolerancia": tolerancia,
            **comum}


# ------------------------------------------------------------------------------- diagnostico

def diagnostico(papel: str = PAPEL_PADRAO) -> dict:
    """Estado desta camada SEM exibir credencial. Serve de primeiro passo quando algo falha.

    DIZ DE ONDE VEIO CADA VALOR, e nao apenas qual e o valor. Essa distincao e o ponto: ate
    03/12/2026 o diagnostico imprimia ARGON_MODELO, e quem lia concluia que aquele era o modelo em
    uso. Passando o papel a ser a fonte, imprimir so a variavel passaria a INFORMAR ERRADO
    exatamente quando as duas divergem, que e o unico momento em que o diagnostico importa."""
    p = config_do_papel(papel)
    try:
        v = resolver(papel=papel)
        esforco_erro = ""
    except ArgonErro as e:                       # esforco invalido no papel: e isso que se diz
        v, esforco_erro = {}, str(e)
    d = {
        "interpretador": sys.executable,
        "arquivo": str(Path(__file__).resolve()),
        "chave_presente": bool(chave(obrigatoria=False)),
        "chave_impressao_digital": impressao_digital_chave(),
        "papel": papel,
        "arquivo_papeis": p["arquivo"],
        "papeis_legivel": not p["erro"],
        "papeis_erro": p["erro"],
        "modelo": v.get("modelo") or "(nao definido)",
        "modelo_origem": v.get("modelo_origem", "(nao resolvido)"),
        "max_tokens": v.get("max_tokens"),
        "max_tokens_origem": v.get("max_tokens_origem", "(nao resolvido)"),
        "esforco": v.get("esforco") or "(nenhum)",
        "esforco_origem": v.get("esforco_origem", "(nao resolvido)"),
        "nivel_raciocinio_enviado": v.get("nivel_raciocinio") or "(nenhum: padrao do modelo)",
        f"variavel_{VARIAVEL_MODELO}": (os.environ.get(VARIAVEL_MODELO, "")
                                        or _ler_env_arquivo(VARIAVEL_MODELO) or "(nao definida)"),
        "variavel_e_reserva": (f"{VARIAVEL_MODELO} so vale quando {p['arquivo']} esta ilegivel"),
        "avisos": list(v.get("avisos", [])) + ([esforco_erro] if esforco_erro else []),
        "modelos_que_recusaram_raciocinio": sorted(_SEM_RACIOCINIO),
        "unshare_disponivel": bool(shutil.which("unshare")),
    }
    # Compatibilidade: o campo antigo continua existindo com o mesmo significado de antes (o valor
    # da variavel), para nao quebrar quem o le. O valor EM USO e 'modelo'.
    d["modelo_configurado"] = d[f"variavel_{VARIAVEL_MODELO}"]
    try:
        from google import genai
        import importlib.metadata as md
        d["google_genai"] = md.version("google-genai")
    except Exception as e:
        d["google_genai"] = f"ausente: {type(e).__name__}"
    return d


def _modelo_do_papel(papel: str = PAPEL_PADRAO) -> str:
    """Modelo declarado para o papel em config/papeis.json. Mantido por compatibilidade: desde
    04/12/2026 a leitura do papel e feita por config_do_papel() e a resolucao com precedencia e
    origem por resolver(), que e o que gerar_texto usa. Falhando a leitura, devolve vazio e a
    mensagem de modelo() volta a valer, com o caminho do arquivo citado."""
    return config_do_papel(papel)["modelo"]


def main() -> int:
    ap = argparse.ArgumentParser(description="nucleo do Argon (Gemini) como auditor")
    ap.add_argument("--listar-modelos", action="store_true")
    ap.add_argument("--diagnostico", action="store_true")
    # Entrada de linha de comando do MODO ESTRUTURADO (29/11/2026). Esta aqui, e nao em
    # bin/llm.py, por dois motivos: bin/llm.py e producao de vinte papeis e nao precisa crescer
    # por causa de um; e o passo natural depois de
    #   bin/argon_payload.py --descritor caso.json --saida pacote.txt
    # e auditar aquele arquivo na MESMA maquina, sem passar pela ponte do Windows.
    ap.add_argument("--estruturado", action="store_true",
                    help="parecer em JSON validado por esquema, a partir de --pacote")
    ap.add_argument("--pacote", default="",
                    help="arquivo com o pacote (de preferencia a saida de argon_payload.py)")
    ap.add_argument("--dominio", default="",
                    help="escolha_discreta, matriz_od_expansao, alocacao; varios por virgula")
    ap.add_argument("--foco", default="")
    ap.add_argument("--nuvem", action="store_true",
                    help="autoriza a saida do conteudo da workstation; obrigatorio no "
                         "--estruturado, do mesmo jeito que nos papeis de nuvem de bin/llm.py")
    ap.add_argument("--sem-esquema-na-api", action="store_true",
                    help="pede o JSON apenas pelo prompt, sem response_schema. Serve para medir "
                         "quanto a garantia da API esta ajudando")
    ap.add_argument("--modelo", default="")
    a = ap.parse_args()
    try:
        if a.diagnostico:
            print(json.dumps(diagnostico(), ensure_ascii=False, indent=2))
            return 0
        if a.listar_modelos:
            ms = listar_modelos()
            print(f"{len(ms)} modelos com generateContent nesta chave:\n")
            for m in ms:
                print(f"  {m['nome']:<48} ctx_in={m['ctx_entrada']} ctx_out={m['ctx_saida']}"
                      f"  {m['rotulo']}")
            return 0
        if a.estruturado:
            if not a.pacote:
                print("ERRO: --estruturado exige --pacote <arquivo>.", file=sys.stderr)
                return 2
            p = Path(a.pacote).expanduser()
            if not p.is_file():
                print(f"ERRO: pacote nao encontrado: {p}", file=sys.stderr)
                return 2
            if not a.nuvem:
                print("RECUSADO: o Argon e modelo de NUVEM e o conteudo sai da workstation. "
                      "Exige --nuvem explicito. Para auditar metodo sobre material sigiloso, "
                      "montar o pacote com dado agregado ou sintetico, que e o que "
                      "bin/argon_payload.py faz.", file=sys.stderr)
                return 2
            mod = a.modelo or _modelo_do_papel()
            r = auditar_estruturado(p.read_text(encoding="utf-8"), dominio=a.dominio, foco=a.foco,
                                    nao_sigiloso=True, mod=mod,
                                    esquema_na_api=not a.sem_esquema_na_api)
            saida = {k: r.get(k) for k in ("parecer", "json_valido", "conforme_esquema",
                                           "erros_esquema", "alertas", "dominio", "modelo",
                                           "segundos", "tokens_in", "tokens_out",
                                           "esquema_na_api", "natureza")}
            if r.get("parecer") is None:
                saida["texto_bruto"] = r.get("texto", "")
            print(json.dumps(saida, ensure_ascii=False, indent=2))
            # 0 parecer conforme; 1 parecer veio porem fora do esquema; 3 nao veio parecer.
            # Codigo de saida diferente porque as tres situacoes pedem acao diferente, e
            # "resposta fora do esquema" NAO e aprovacao.
            return 0 if r.get("conforme_esquema") else (1 if r.get("json_valido") else 3)
    except ArgonErro as e:
        print(f"ERRO: {e}", file=sys.stderr)
        return 2
    ap.print_help()
    return 1


if __name__ == "__main__":
    sys.exit(main())
