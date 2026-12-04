#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
argon_mcp.py - Servidor MCP do Argon (Gemini) como auditor metodologico

Expoe quatro ferramentas para uso ANTES de fechar entregavel tecnico, rodar job critico ou
concluir calculo relevante:

  argon_auditar_metodologia  segunda opiniao sobre premissa e metodo
  argon_fiscalizar_codigo    segunda opiniao sobre rotina, com caso concreto por defeito
  argon_prova_independente   rotina de recalculo escrita pelo Argon, para rodar na Ubuntu
  argon_auditar_estruturado  parecer em JSON por esquema, com lista de verificacao do dominio
                             e a faixa de aceitacao vinda do PACOTE, nunca do prompt (29/11/2026)
  argon_consultar_job        busca o resultado de uma chamada disparada em segundo plano (03/12/2026)

AS TRES PRIMEIRAS NAO MUDARAM em 29/11/2026, nem no nome, nem nos parametros, nem no prompt que
elas carregam: o esquema da ferramenta no Claude Desktop continua o mesmo para elas. A quarta e
acrescimo. Como este servidor roda da copia que o Syncthing mantem, o esquema novo so aparece
depois de REINICIAR o Claude Desktop; nao e preciso nenhum .bat, porque nada foi instalado, so
sincronizado. Enquanto o reinicio nao acontecer, a ferramenta nova nao existe para o aplicativo, e
as tres antigas seguem funcionando.

O CORTE DE ~60 s E DO CLIENTE, NAO DESTE SERVIDOR (03/12/2026). Quem desiste de esperar e o Claude
Desktop, na chamada de ferramenta: medido em 29/10/2026, a resposta corta em ~60 s
INDEPENDENTEMENTE de qualquer timeout do servidor. Aumentar timeout aqui nao resolve nada, porque o
limite nao e nosso. A saida, a mesma que ja funciona no ollama-remote, e o MODO ASSINCRONO: as
quatro ferramentas longas passam a devolver NA HORA um job_id, o trabalho segue numa thread deste
processo e o resultado se busca com argon_consultar_job, que espera no maximo 40 s por consulta e
pode ser repetida. Quem quiser o comportamento antigo passa background=False, com o risco de perder
a saida. O motivo pratico: o gemini-4-carbon, titular a partir de 15/12/2026, gasta mais tempo por
pergunta dificil do que o gemini-4-argon, e passar do corte deixou de ser excecao.

PASTA DE JOBS LOCAL. Os arquivos de job ficam em <temp do sistema>/argon_jobs, FORA da pasta
sincronizada: no Windows a pasta ecossistema e receiveonly no Syncthing, e gravar nela deixa o par
fora de sincronia ou perde o arquivo no primeiro override. Nenhum arquivo de job guarda credencial
nem o material enviado, so estado, horarios, o parecer pronto e o erro ja censurado. Jobs com mais
de 7 dias sao apagados.

FONTE UNICA DA LOGICA. Este arquivo nao reimplementa nada: toda a regra de auditoria (prompts,
censura de credencial, recusa em vez de truncar, exigencia de material nao sigiloso) vive em
~/ecossistema/bin/argon_core.py na Ubuntu, espelhado nesta maquina por Syncthing. O caminho
completo desse arquivo vem da variavel de ambiente ARGON_CORE, declarada no bloco "env" do
servidor argon-auditor em claude_desktop_config.json. Sem ela, as ferramentas RECUSAM e dizem o
que falta: nao existe copia local dos prompts, porque prompt de auditoria duplicado em duas
maquinas vira dois criterios diferentes sem ninguem perceber. O servidor sobe de qualquer forma,
para que a propria ferramenta de diagnostico possa informar o problema; servidor que nao sobe
desaparece da lista e nao explica nada.

POR QUE A PROVA REAL NAO EXECUTA AQUI. Codigo escrito por modelo de linguagem nao roda na estacao
de trabalho. argon_prova_independente devolve a rotina e a instrucao de execucao; quem executa,
em ambiente isolado, e a Ubuntu, por bin/llm.py --papel auditor-argon --prova ou por
executar_python_ubuntu. Enquanto nao executada, a rotina e insumo de conferencia, nao prova, e o
retorno diz isso de forma explicita.

FRONTEIRA DE DADOS. O Argon e modelo de NUVEM: o conteudo sai da workstation e sai desta maquina.
Toda ferramenta exige nao_sigiloso=True explicito. Para auditar metodo sobre material sigiloso,
substituir o dado por sintetico ou agregado e enviar apenas a formulacao e a rotina.

A CHAVE NUNCA FICA NO CODIGO: vem do bloco "env" deste servidor, na variavel GEMINI_API_KEY.
Nenhuma mensagem de erro daqui sai sem passar pela censura de argon_core.censurar().

QUAL MODELO ESTE SERVIDOR USA (04/12/2026). Nao e mais a variavel ARGON_MODELO: o modelo, o teto
de saida e o nivel de raciocinio vem do papel "auditor-argon" em config\\papeis.json, lido por
argon_core a cada chamada. ARGON_MODELO virou RESERVA, usada so se aquele arquivo estiver
ilegivel, e a divergencia entre as duas aparece como AVISO em argon_diagnostico e no rodape de
cada parecer. O ganho e concreto: trocar de titular passou a ser um commit que o Syncthing
propaga, sem fechar o Claude Desktop por completo e sem editar o claude_desktop_config.json, que
nem se deduz (ele fica em %LOCALAPPDATA%\\Claude-Data\\claude_<sufixo aleatorio>\\). Mudanca no
CODIGO deste arquivo continua exigindo reiniciar o aplicativo; mudanca no PAPEL, nao.
"""
import datetime
import importlib.util
import json
import os
import re
import sys
import tempfile
import threading
import time
import traceback
import uuid

try:
    from mcp.server.fastmcp import FastMCP
except ImportError:
    from fastmcp import FastMCP

# TLS: verificacao ATIVA. O repositorio de certificados do Windows busca o intermediario que
# falta pela extensao AIA do proprio certificado, o que o conjunto estatico do certifi nao faz.
# Foi o que resolveu, em 21/10/2026, a falha intermitente de 'unable to get local issuer
# certificate' nos nos de CDN que nao enviam a cadeia completa.
_TRUSTSTORE = False
try:
    import truststore
    truststore.inject_into_ssl()
    _TRUSTSTORE = True
except Exception:
    pass

mcp = FastMCP("ArgonAuditorMCP")

AVISO_SIGILO = (
    "RECUSADO: o Argon e modelo de NUVEM e o conteudo sai desta maquina. Exige nao_sigiloso=True "
    "explicito.\nNao usar com dado de cliente, pesquisa bruta ou material sob NDA. Para auditar o "
    "METODO sobre material sigiloso, substituir o dado por sintetico ou agregado e enviar apenas "
    "a formulacao e a rotina."
)

RODAPE_SEGUNDA_OPINIAO = (
    "\n\n---\nNATUREZA DESTE PARECER: segunda opiniao de outro modelo, NAO verificacao "
    "independente. O parecer nao confere nenhum numero: ele le o que foi enviado. Defeito "
    "apontado aqui so vale depois de reproduzido com o caso concreto indicado. Para conferir "
    "numero, usar argon_prova_independente e executar a rotina na Ubuntu."
)


def _carregar_nucleo():
    """Importa bin/argon_core.py pelo caminho declarado em ARGON_CORE. Devolve (modulo, erro)."""
    caminho = os.environ.get("ARGON_CORE", "").strip().strip('"')
    if not caminho:
        return None, (
            "variavel de ambiente ARGON_CORE nao definida. Ela deve conter o caminho COMPLETO de "
            "argon_core.py nesta maquina (a copia que o Syncthing mantem da pasta ecossistema da "
            "Ubuntu), declarada no bloco \"env\" do servidor argon-auditor em "
            "claude_desktop_config.json. Nao existe copia local dos prompts de auditoria de "
            "proposito: a fonte e unica, na Ubuntu.")
    if not os.path.isfile(caminho):
        return None, f"ARGON_CORE aponta para {caminho}, que nao existe nesta maquina."
    try:
        spec = importlib.util.spec_from_file_location("argon_core", caminho)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod, ""
    except Exception as e:
        return None, f"falha ao importar {caminho}: {type(e).__name__}: {e}"


def _censurar_cru(texto):
    """Censura de emergencia, para o caso em que o proprio nucleo nao carregou e portanto a
    funcao boa nao esta disponivel."""
    s = str(texto)
    s = re.sub(r"(?i)(\bkey=)[^&\s'\"]+", r"\1<chave_censurada>", s)
    s = re.sub(r"\bAIza[0-9A-Za-z_\-]{10,}", "<chave_censurada>", s)
    chave = os.environ.get("GEMINI_API_KEY", "")
    if chave and len(chave) >= 8:
        s = s.replace(chave, "<chave_censurada>")
    return s


def _chamar_nucleo(funcao, *args, **kwargs):
    """Chama o nucleo e devolve (texto, erro), sendo exatamente um dos dois None. Toda excecao sai
    censurada, inclusive o traceback. Separada de _executar para que o modo assincrono possa gravar
    o erro no campo proprio do arquivo de job em vez de embutir no texto do resultado."""
    nucleo, erro = _carregar_nucleo()
    if nucleo is None:
        return None, f"ERRO DE INSTALACAO: {erro}"
    try:
        return funcao(nucleo, *args, **kwargs), None
    except Exception as e:
        bruto = f"{type(e).__name__}: {e}\n{traceback.format_exc(limit=3)}"
        try:
            return None, "ERRO: " + nucleo.censurar(bruto)
        except Exception:
            return None, "ERRO: " + _censurar_cru(bruto)


def _executar(funcao, *args, **kwargs):
    """Primeiro plano: devolve texto, com o erro censurado no lugar do texto. Comportamento
    identico ao anterior a 03/12/2026, para quem passar background=False."""
    texto, erro = _chamar_nucleo(funcao, *args, **kwargs)
    return texto if erro is None else erro


# ----------------------------------------------------------------------
# MODO ASSINCRONO (03/12/2026). Ver o cabecalho: o corte e do cliente.
# ----------------------------------------------------------------------
TETO_JOB_S = 1800            # 30 min de duracao maxima por job
TETO_AGUARDO_S = 40          # espera maxima por consulta, para caber no corte de ~60 s da ponte
VALIDADE_JOB_DIAS = 7
_INTERVALO_SONDA_S = 0.4
_TRAVA_JOBS = threading.Lock()
_RAIZ_ESPELHO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _dentro_de(caminho, raiz):
    try:
        raiz = os.path.abspath(raiz)
        return os.path.commonpath([os.path.abspath(caminho), raiz]) == raiz
    except ValueError:
        return False          # unidades diferentes no Windows: nao esta dentro


def _pasta_jobs():
    """Pasta de jobs LOCAL desta maquina. Padrao <temp do sistema>/argon_jobs; ARGON_JOBS_DIR
    substitui. Caminho que caia dentro da arvore sincronizada do ecossistema e RECUSADO e volta ao
    padrao: no Windows aquela pasta e receiveonly no Syncthing, e arquivo gravado lah nao propaga e
    desaparece no primeiro override."""
    padrao = os.path.join(tempfile.gettempdir(), "argon_jobs")
    alvo = os.environ.get("ARGON_JOBS_DIR", "").strip().strip('"') or padrao
    return padrao if _dentro_de(alvo, _RAIZ_ESPELHO) else alvo


JOBS_DIR = _pasta_jobs()


def _caminho_job(job_id):
    return os.path.join(JOBS_DIR, f"{job_id}.json")


def _id_limpo(job_id):
    return re.sub(r"[^A-Za-z0-9_-]", "", str(job_id or ""))[:80]


def _agora():
    return datetime.datetime.now().astimezone().isoformat(timespec="seconds")


def _gravar_job(dados):
    """Gravacao atomica e serializada entre threads. TUDO que vai para o disco passa pela censura:
    e a garantia, por construcao, de que nenhum arquivo de job contem credencial."""
    seguro = {k: (_censurar_cru(v) if isinstance(v, str) else v) for k, v in dados.items()}
    alvo = _caminho_job(seguro["job_id"])
    temp = f"{alvo}.tmp{os.getpid()}"
    with _TRAVA_JOBS:
        os.makedirs(JOBS_DIR, exist_ok=True)
        with open(temp, "w", encoding="utf-8") as f:
            json.dump(seguro, f, ensure_ascii=False, indent=1)
        os.replace(temp, alvo)


def _ler_job(job_id):
    """Devolve o dicionario do job, ou None se nao houver arquivo utilizavel."""
    caminho = _caminho_job(job_id)
    for _ in range(3):
        try:
            with open(caminho, "r", encoding="utf-8") as f:
                return json.load(f)
        except FileNotFoundError:
            return None
        except (ValueError, OSError):
            time.sleep(0.15)
    return None


def _limpar_antigos():
    """Apaga job com mais de VALIDADE_JOB_DIAS dias, e tambem temporario orfao de processo morto.
    Nunca levanta: limpeza que derruba a ferramenta e pior que lixo em pasta temporaria."""
    limite = time.time() - VALIDADE_JOB_DIAS * 86400
    try:
        nomes = os.listdir(JOBS_DIR)
    except OSError:
        return
    for nome in nomes:
        caminho = os.path.join(JOBS_DIR, nome)
        try:
            if os.path.isfile(caminho) and os.path.getmtime(caminho) < limite:
                os.remove(caminho)
        except OSError:
            pass


def _erro_de_teto():
    return (f"ERRO: teto de duracao do job excedido ({TETO_JOB_S} s = {TETO_JOB_S // 60} min). O "
            "resultado foi descartado mesmo que chegue depois. A chamada a nuvem nao pode ser "
            "interrompida por dentro: a thread segue ocupada ate o Argon responder ou falhar, e o "
            "processo do servidor so se livra dela quando o Claude Desktop e reiniciado. Repetir "
            "com material menor, ou dividir a auditoria em partes.")


def _disparar(ferramenta, funcao, *args, **kwargs):
    """Dispara a chamada numa thread, grava o resultado no arquivo de job e devolve NA HORA a
    instrucao de consulta. Duas threads por job, ambas daemon: a que trabalha e a que vigia o teto
    de duracao. A thread de trabalho nao escreve no arquivo; quem escreve e a vigia, e por isso o
    resultado que chega depois do teto nao sobrescreve o erro ja registrado."""
    _limpar_antigos()
    job_id = f"{ferramenta}_{time.strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:4]}"
    inicio = _agora()
    t0 = time.monotonic()
    comum = {"job_id": job_id, "ferramenta": ferramenta, "inicio": inicio, "teto_s": TETO_JOB_S,
             "nota": "arquivo de job: nunca contem credencial nem o material enviado"}
    _gravar_job(dict(comum, estado="rodando", fim=None, resultado=None, erro=None, segundos=None))

    pronto = threading.Event()
    caixa = {}

    def trabalho():
        try:
            caixa["texto"], caixa["erro"] = _chamar_nucleo(funcao, *args, **kwargs)
        except BaseException as e:      # _chamar_nucleo ja trata Exception; aqui e rede de seguranca
            caixa["texto"] = None
            caixa["erro"] = "ERRO: " + _censurar_cru(f"{type(e).__name__}: {e}")
        finally:
            pronto.set()

    def vigia():
        concluiu = pronto.wait(TETO_JOB_S)
        segundos = round(time.monotonic() - t0, 1)
        if not concluiu:
            final = dict(comum, estado="erro", erro=_erro_de_teto(), resultado=None)
        elif caixa.get("erro"):
            final = dict(comum, estado="erro", erro=caixa["erro"], resultado=None)
        else:
            final = dict(comum, estado="concluido", erro=None, resultado=caixa.get("texto") or "")
        try:
            _gravar_job(dict(final, fim=_agora(), segundos=segundos))
        except Exception:
            pass                        # disco cheio ou pasta removida: a consulta dira "rodando"

    threading.Thread(target=trabalho, name=f"argon-trab-{job_id}", daemon=True).start()
    threading.Thread(target=vigia, name=f"argon-vigia-{job_id}", daemon=True).start()

    return (
        f"[ARGON EM SEGUNDO PLANO] job_id={job_id}\n"
        f"A chamada de {ferramenta} foi disparada agora e segue rodando nesta maquina. O corte de "
        f"~60 s e do CLIENTE (Claude Desktop/ponte), nao deste servidor: ele interrompe a espera, "
        f"nunca o trabalho.\n"
        f"CONSULTAR: argon_consultar_job('{job_id}'), que espera ate {TETO_AGUARDO_S} s por "
        f"chamada e pode ser repetida quantas vezes for preciso. Pergunta dificil passa de 60 s com "
        f"frequencia, e mais ainda no gemini-4-carbon: duas ou tres consultas sao o normal, nao "
        f"sinal de falha.\n"
        f"Teto de duracao: {TETO_JOB_S // 60} min. Arquivo do job: {_caminho_job(job_id)} "
        f"(sem credencial e sem o material enviado).\n"
        f"Para a resposta na mesma chamada, repetir com background=False: volta ao primeiro plano e "
        f"perde a saida se passar do corte."
    )


def _despachar(ferramenta, funcao, background):
    """background None (padrao) ou True: assincrono. False: primeiro plano, como antes."""
    if background is not None and not background:
        return _executar(funcao)
    return _disparar(ferramenta, funcao)


def _decorrido_s(dados):
    """Segundos desde o inicio do job, pelo horario gravado; -1 se nao der para saber."""
    try:
        t0 = datetime.datetime.fromisoformat(dados.get("inicio"))
        return max(0, int((datetime.datetime.now().astimezone() - t0).total_seconds()))
    except Exception:
        try:
            return max(0, int(time.time() - os.path.getmtime(_caminho_job(dados["job_id"]))))
        except Exception:
            return -1


def _quantos_jobs():
    """Resumo da pasta de jobs para o diagnostico, sem abrir arquivo nenhum."""
    try:
        arquivos = [n for n in os.listdir(JOBS_DIR) if n.endswith(".json")]
    except OSError:
        return "ainda nao criada"
    return f"{len(arquivos)} job(s) nos ultimos {VALIDADE_JOB_DIAS} dias"


def _rodape_uso(r):
    """Rodape de telemetria. Desde 04/12/2026 ele diz tambem o NIVEL DE RACIOCINIO que saiu na
    chamada e quantos tokens foram gastos pensando, porque o titular provisorio (gemini-4-carbon
    com esforco low) so cabe no corte da ponte nessa configuracao: sem esses dois numeros no
    rodape, um parecer feito com raciocinio padrao e indistinguivel de um feito com raciocinio
    baixo. Os avisos vem depois, e o mais importante deles e a divergencia entre o papel e a
    variavel ARGON_MODELO."""
    base = (f"\n\n[argon] modelo={r.get('modelo')} tokens_in={r.get('tokens_in')} "
            f"tokens_out={r.get('tokens_out')} t={r.get('segundos')}s "
            f"contagem_entrada={r.get('tokens_entrada_conferidos')} ({r.get('origem_contagem')})")
    if r.get("nivel_raciocinio_enviado"):
        base += (f"\n[argon] raciocinio={r.get('nivel_raciocinio_enviado')} "
                 f"(esforco {r.get('esforco') or 'nao declarado'}, origem: "
                 f"{r.get('esforco_origem')}) tokens_pensados={r.get('tokens_raciocinio')}"
                 f"\n[argon] teto de saida={r.get('max_tokens')} "
                 f"(origem: {r.get('max_tokens_origem')}); "
                 f"modelo (origem: {r.get('modelo_origem')})")
    for aviso in (r.get("avisos") or []):
        base += f"\n[argon] AVISO: {aviso}"
    return base


@mcp.tool()
def argon_auditar_metodologia(material: str, nao_sigiloso: bool = False, foco: str = "",
                              background: bool | None = None) -> str:
    """Submete METODO ao Argon para leitura critica: premissa fragil, o que a invalidaria,
    alternativa defensavel e impacto no resultado. De 3 a 5 pontos, do mais grave ao menos grave.

    PADRAO ASSINCRONO (03/12/2026). Esta chamada devolve na hora um job_id e o trabalho segue em
    segundo plano; o parecer se busca com argon_consultar_job(job_id), que espera ate 40 s por
    consulta e pode ser repetida. Motivo: o corte de ~60 s da resposta e do cliente, nao do
    servidor.

    Usar antes de fechar capitulo de metodologia, projecao de demanda, calibracao, dimensionamento
    operacional, avaliacao economico-financeira, desenho de pesquisa ou definicao de cenarios.

    SEM RESSALVA e resposta valida e aparece na primeira linha quando o material se sustenta: o
    prompt diz isso ao Argon de proposito, porque auditor que nunca aprova nada nao informa nada.

    Enviar o material SEM a sua conclusao, para a leitura dele nao se ancorar nela.

    material: formulacao, premissas, metodo e dados de entrada, em texto.
    nao_sigiloso: obrigatoriamente True, declarando que o material pode sair desta maquina.
    foco: opcional, aspecto a priorizar (por exemplo "elasticidade e valor do tempo").
    background: deixar em branco para o padrao assincrono (job_id na hora). False forca o primeiro
      plano, comportamento anterior a 03/12/2026, que perde a saida se passar do corte do cliente.
    """
    if nao_sigiloso is not True:
        return AVISO_SIGILO
    if not material.strip():
        return "ERRO: material vazio. Nao ha o que auditar, e material vazio nao e aprovacao."

    def alvo(nucleo):
        r = nucleo.auditar_metodologia(material, foco=foco, nao_sigiloso=True)
        cabeca = ("VEREDITO: SEM RESSALVA\n\n" if r.get("aprovado_sem_ressalva") else
                  "VEREDITO: COM RESSALVAS\n\n")
        return cabeca + r["texto"] + RODAPE_SEGUNDA_OPINIAO + _rodape_uso(r)

    return _despachar("argon_auditar_metodologia", alvo, background)


@mcp.tool()
def argon_fiscalizar_codigo(codigo: str, nao_sigiloso: bool = False, contexto: str = "",
                            background: bool | None = None) -> str:
    """Submete CODIGO ao Argon para fiscalizacao. Para cada defeito ele deve dar o trecho, o
    defeito em uma frase, UM caso concreto de entrada que o faz errar e a correcao.

    PADRAO ASSINCRONO (03/12/2026): devolve job_id na hora e o parecer sai por
    argon_consultar_job(job_id). background=False volta ao primeiro plano.

    Prioridade do prompt: resultado numerico errado; unidade, fator de conversao e sistema de
    coordenadas; valor ausente tratado como zero; condicao de contorno e divisao por zero;
    agregacao que soma o que nao se soma; fuso e virada de meia-noite em GTFS e em pesquisa de
    campo; e so ao final estilo e desempenho.

    Defeito sem caso concreto e classificado como suspeita, nao como defeito. Reproduzir o caso
    continua sendo obrigacao de quem recebe o parecer: este retorno nao executa nada.

    codigo: a rotina, em texto.
    nao_sigiloso: obrigatoriamente True. Atencao: codigo costuma trazer caminho de projeto,
      nome de cliente e credencial em literal. Limpar antes de enviar.
    contexto: opcional, o que a rotina deve fazer, unidades e sistema de coordenadas esperados.
    background: deixar em branco para o padrao assincrono; False forca o primeiro plano.
    """
    if nao_sigiloso is not True:
        return AVISO_SIGILO
    if not codigo.strip():
        return "ERRO: codigo vazio."

    def alvo(nucleo):
        r = nucleo.fiscalizar_codigo(codigo, contexto=contexto, nao_sigiloso=True)
        cabeca = ("VEREDITO: SEM RESSALVA\n\n" if r.get("aprovado_sem_ressalva") else
                  "VEREDITO: COM RESSALVAS\n\n")
        return cabeca + r["texto"] + RODAPE_SEGUNDA_OPINIAO + _rodape_uso(r)

    return _despachar("argon_fiscalizar_codigo", alvo, background)


@mcp.tool()
def argon_prova_independente(enunciado: str, nao_sigiloso: bool = False,
                             background: bool | None = None) -> str:
    """Pede ao Argon uma rotina Python AUTOCONTIDA que recalcule, do zero e as cegas, a grandeza
    do enunciado. Devolve a rotina para ser EXECUTADA NA UBUNTU, onde a comparacao dos numeros
    produz o veredito.

    PADRAO ASSINCRONO (03/12/2026): devolve job_id na hora e a rotina sai por
    argon_consultar_job(job_id). background=False volta ao primeiro plano.

    Esta ferramenta NAO executa e NAO compara: codigo escrito por modelo de linguagem nao roda na
    estacao de trabalho. Enquanto nao executada, a rotina e insumo de conferencia, nao prova.

    Para obter o veredito em uma unica chamada, usar na Ubuntu:
        bin/llm.py --papel auditor-argon --nuvem --prova --referencia <seu numero> --texto "<enunciado>"
    que gera a rotina, executa em ambiente isolado (interpretador isolado, diretorio temporario e
    namespace de rede proprio) e devolve CONFERE, DIVERGE ou o motivo de nao ter dado veredito.

    NAO informar o seu resultado no enunciado: o calculo do Argon precisa ser as cegas, senao a
    prova mede concordancia, nao correcao.

    enunciado: os dados de entrada, as unidades e a grandeza pedida, sem a sua resposta.
    nao_sigiloso: obrigatoriamente True.
    background: deixar em branco para o padrao assincrono; False forca o primeiro plano.
    """
    if nao_sigiloso is not True:
        return AVISO_SIGILO
    if not enunciado.strip():
        return "ERRO: enunciado vazio."

    def alvo(nucleo):
        r = nucleo.prova_independente(enunciado, meu_resultado=None, nao_sigiloso=True,
                                      executar=False)
        v = r.get("veredito")
        if v == "NAO_CALCULAVEL":
            return ("VEREDITO: NAO_CALCULAVEL (o enunciado nao tem dado suficiente)\n\n"
                    + r.get("motivo", "") + _rodape_uso(r))
        if v == "SEM_CODIGO":
            return ("VEREDITO: SEM_CODIGO (o Argon nao devolveu rotina nem declarou falta de "
                    "dado)\n\nResposta recebida:\n" + r.get("resposta", "") + _rodape_uso(r))
        if v != "NAO_EXECUTADO":
            return f"VEREDITO INESPERADO: {v}\n\n{r}" + _rodape_uso(r)
        return (
            "ROTINA DE RECALCULO RECEBIDA. AINDA NAO E PROVA: falta executar.\n\n"
            "```python\n" + r["codigo"] + "\n```\n\n"
            "Executar na Ubuntu e comparar com o seu numero, por exemplo com "
            "executar_python_ubuntu, ou refazer a chamada por "
            "bin/llm.py --papel auditor-argon --nuvem --prova --referencia <numero>, "
            "que ja executa em ambiente isolado e devolve o veredito.\n"
            "A ultima linha impressa pela rotina e 'RESULTADO: <valor>'; as linhas iniciadas por "
            "'# ' trazem as etapas e as unidades, para a conta poder ser conferida a mao."
            + _rodape_uso(r))

    return _despachar("argon_prova_independente", alvo, background)


@mcp.tool()
def argon_auditar_estruturado(pacote: str, nao_sigiloso: bool = False, dominio: str = "",
                              foco: str = "", background: bool | None = None) -> str:
    """FERRAMENTA NOVA (29/11/2026). Submete um PACOTE ao Argon e recebe o parecer em JSON
    validado por esquema, com lista de verificacao do dominio. As tres ferramentas anteriores
    seguem identicas: esta entra ao lado delas, nao no lugar.

    PADRAO ASSINCRONO (03/12/2026): devolve job_id na hora e o parecer sai por
    argon_consultar_job(job_id). background=False volta ao primeiro plano. Esta e a ferramenta que
    mais passa do corte, porque o parecer estruturado e mais longo.

    O QUE MUDA EM RELACAO A argon_auditar_metodologia
      o parecer vem com campos fixos: verificacoes_feitas, anomalias e status, nesta ordem, com
      raciocinio antes do rotulo. Cada anomalia traz metrica, valor_observado, faixa_esperada,
      fonte_da_faixa, diagnostico, caso_concreto e gravidade (CRITICA, MODERADA ou MENOR). O
      status e APROVADO, APROVADO_COM_RESSALVAS ou REPROVADO.
      NAO existe nota de confianca, e isso e decisao de projeto: autoavaliacao de modelo nao e
      calibrada. A confiabilidade do parecer se le na medicao da suite, nao no parecer.

    A FAIXA VEM DO PACOTE, NUNCA DO PROMPT. Nenhum limite, corte ou faixa esta no prompt desta
    ferramenta. Metrica que o pacote nao acompanhar de faixa recebe, nos dois campos de faixa,
    exatamente 'faixa nao fornecida', e o Argon e instruido a NAO substituir isso por norma, por
    pratica usual ou por memoria. Faixa inventada reprova material correto contra criterio que o
    projeto nao adotou, com aparencia de rigor, e o retorno aqui acende um alerta quando a fonte
    da faixa nao parece vir do pacote.

    COMO MONTAR O PACOTE. De preferencia na Ubuntu, por
        bin/argon_payload.py --descritor caso.json --saida pacote.txt
    que retira por codigo a justificativa do executor, a conclusao propria e o pedido de
    aprovacao, recusa registro individual e coluna identificadora, e termina listando o que saiu.
    Pacote escrito a mao tambem e aceito, e nesse caso a antiancoragem volta a depender de quem
    escreveu, que e justamente o que o sanitizador tirou das maos de quem escreve.

    pacote: o material. Preferir a saida de bin/argon_payload.py.
    nao_sigiloso: obrigatoriamente True, declarando que o material pode sair desta maquina.
    dominio: 'escolha_discreta', 'matriz_od_expansao', 'alocacao', ou varios separados por
      virgula. A lista 'geral' entra sempre. Dominio desconhecido nao e adivinhado: o parecer
      registra que ele nao foi reconhecido.
    foco: opcional, aspecto a priorizar.
    background: deixar em branco para o padrao assincrono; False forca o primeiro plano.
    """
    if nao_sigiloso is not True:
        return AVISO_SIGILO
    if not pacote.strip():
        return "ERRO: pacote vazio. Nao ha o que auditar, e pacote vazio nao e aprovacao."

    def alvo(nucleo):
        if not hasattr(nucleo, "auditar_estruturado"):
            return ("ERRO DE VERSAO: o argon_core.py apontado por ARGON_CORE nao tem "
                    "auditar_estruturado. O modo estruturado entrou em 29/11/2026 na Ubuntu; esta "
                    "maquina esta com uma copia anterior. Conferir o Syncthing e o sha256 do "
                    "arquivo, e nao reescrever o prompt aqui: a fonte e unica, na Ubuntu.")
        r = nucleo.auditar_estruturado(pacote, dominio=dominio, foco=foco, nao_sigiloso=True)
        L = []
        p = r.get("parecer")
        if p is None:
            L.append("PARECER NAO ESTRUTURADO: o Argon nao devolveu JSON utilizavel.")
            L.append("Motivo: " + "; ".join(r.get("erros_esquema") or ["nao declarado"]))
            L.append("")
            L.append("Resposta bruta, para conferencia manual:")
            L.append(r.get("texto", "")[:4000])
            L.append("")
            L.append("Resposta fora do esquema NAO e aprovacao: nao ha parecer a registrar.")
            return "\n".join(L) + _rodape_uso(r)
        L.append(f"STATUS: {p.get('status')}")
        L.append(f"dominio aplicado: {r.get('dominio')}")
        if r.get("erros_esquema"):
            L.append("ATENCAO, o parecer violou o esquema nos pontos abaixo. Parecer que nao tem "
                     "os campos combinados nao e comparavel entre rodadas:")
            for e in r["erros_esquema"]:
                L.append(f"  - {e}")
        if r.get("alertas"):
            L.append("ALERTAS sobre o conteudo do parecer (heuristica, nao reprova sozinha):")
            for x in r["alertas"]:
                L.append(f"  - {x}")
        L.append("")
        anomalias = p.get("anomalias") or []
        L.append(f"ANOMALIAS: {len(anomalias)}")
        for i, a in enumerate(anomalias, 1):
            if not isinstance(a, dict):
                L.append(f"  {i}. (anomalia fora de formato: {a!r})")
                continue
            L.append(f"  {i}. [{a.get('gravidade')}] {a.get('metrica')}")
            L.append(f"     valor observado : {a.get('valor_observado')}")
            L.append(f"     faixa esperada  : {a.get('faixa_esperada')}")
            L.append(f"     fonte da faixa  : {a.get('fonte_da_faixa')}")
            L.append(f"     diagnostico     : {a.get('diagnostico')}")
            L.append(f"     caso concreto   : {a.get('caso_concreto')}")
        L.append("")
        vf = p.get("verificacoes_feitas") or []
        L.append(f"VERIFICACOES FEITAS: {len(vf)}")
        for x in vf:
            L.append(f"  - {x}")
        L.append("")
        L.append("PARECER EM JSON, para registro no entregavel:")
        L.append("```json")
        L.append(json.dumps(p, ensure_ascii=False, indent=1))
        L.append("```")
        return "\n".join(L) + RODAPE_SEGUNDA_OPINIAO + _rodape_uso(r)

    return _despachar("argon_auditar_estruturado", alvo, background)


@mcp.tool()
def argon_consultar_job(job_id: str, aguardar_s: int = 40) -> str:
    """FERRAMENTA NOVA (03/12/2026). Busca o resultado de uma chamada do Argon disparada em segundo
    plano, que e o padrao das quatro ferramentas de auditoria.

    Espera ate aguardar_s por este resultado e devolve o parecer se ele estiver pronto, ou
    "AINDA RODANDO, Xs decorridos" se nao. Nesse caso, CHAMAR DE NOVO: o teto de espera por consulta
    e de 40 s de proposito, para a resposta caber no corte de ~60 s que o cliente aplica a chamada
    de ferramenta. O trabalho nao e interrompido por consulta que volta sem resultado, e o numero de
    consultas nao tem limite.

    Job concluido fica no disco e pode ser consultado outra vez, pelo mesmo job_id, por 7 dias.
    Nenhum arquivo de job contem credencial nem o material enviado: so estado, horarios, o parecer
    pronto e o erro ja censurado. Erro da chamada a nuvem aparece aqui, censurado, e nao e
    aprovacao de nada.

    job_id: o identificador devolvido pela ferramenta de auditoria.
    aguardar_s: segundos de espera nesta consulta, de 0 a 40 (valor maior e reduzido para 40).
    """
    jid = _id_limpo(job_id)
    if not jid:
        return "ERRO: job_id vazio ou invalido."
    try:
        espera = int(aguardar_s)
    except (TypeError, ValueError):
        espera = TETO_AGUARDO_S
    espera = max(0, min(espera, TETO_AGUARDO_S))

    dados = _ler_job(jid)
    if dados is None:
        return (f"JOB DESCONHECIDO: {jid}\nNao existe arquivo utilizavel em {_caminho_job(jid)}. "
                f"Causas possiveis: job_id errado; job com mais de {VALIDADE_JOB_DIAS} dias, ja "
                "apagado pela limpeza; ou Claude Desktop reiniciado antes de o job terminar, o que "
                "mata a thread e deixa o arquivo parado em 'rodando'. A pasta de jobs desta maquina "
                f"e {JOBS_DIR}.")

    limite = time.monotonic() + espera
    while dados.get("estado") == "rodando" and time.monotonic() < limite:
        time.sleep(_INTERVALO_SONDA_S)
        dados = _ler_job(jid) or dados

    estado = dados.get("estado")
    ferramenta = dados.get("ferramenta", "(nao declarada)")
    if estado == "rodando":
        n = _decorrido_s(dados)
        decorrido = f"{n}s decorridos" if n >= 0 else "tempo decorrido indeterminado"
        return (f"AINDA RODANDO, {decorrido} (job_id={jid}, ferramenta={ferramenta}, inicio "
                f"{dados.get('inicio')}, teto {TETO_JOB_S // 60} min).\n"
                f"Esperei {espera} s nesta consulta e o resultado nao ficou pronto. Isso nao e "
                f"falha: chamar argon_consultar_job('{jid}') outra vez. Nada foi perdido.")
    if estado == "concluido":
        return (f"[JOB CONCLUIDO] job_id={jid} ferramenta={ferramenta} "
                f"duracao={dados.get('segundos')}s\n\n" + (dados.get("resultado") or
                "(resultado vazio: o job terminou sem texto, o que NAO e aprovacao)"))
    if estado == "erro":
        return (f"[JOB COM ERRO] job_id={jid} ferramenta={ferramenta} "
                f"duracao={dados.get('segundos')}s\n\n" + (dados.get("erro") or "erro nao "
                "declarado") + "\n\nErro nao e parecer: nao ha nada a registrar no entregavel.")
    return f"ESTADO NAO RECONHECIDO no job {jid}: {estado!r}. Arquivo: {_caminho_job(jid)}"


@mcp.tool()
def argon_diagnostico() -> str:
    """Estado da instalacao do Argon nesta maquina, SEM exibir credencial: presenca da chave e sua
    impressao digital sha256, versao do pacote google-genai, carregamento do nucleo e repositorio
    de certificados em uso. Primeiro passo quando uma ferramenta falha.

    DIZ TAMBEM DE ONDE VEIO CADA VALOR DE OPERACAO (04/12/2026): o modelo, o teto de saida e o
    nivel de raciocinio vem do papel 'auditor-argon' em config\\papeis.json, que o Syncthing
    mantem igual nas duas maquinas, e nao mais da variavel ARGON_MODELO. A variavel continua
    valendo como RESERVA, para o caso de o arquivo de papeis estar ilegivel, e a divergencia entre
    as duas e AVISADA aqui em vez de resolvida em silencio. Consequencia pratica: trocar o titular
    do auditor deixou de exigir fechar o Claude Desktop e editar configuracao do Windows.

    Tambem lista os modelos que a chave alcanca, que e de onde sai o identificador gravado em
    config/papeis.json: nao existe modelo padrao chumbado no codigo, porque os nomes giram e um
    palpite viraria 404 silencioso semanas depois.
    """
    linhas = [
        f"interpretador: {sys.executable}",
        f"servidor: {os.path.abspath(__file__)}",
        f"ARGON_CORE: {os.environ.get('ARGON_CORE', '(nao definida)')}",
        f"GEMINI_API_KEY presente: {'sim' if os.environ.get('GEMINI_API_KEY') else 'NAO'}",
        f"truststore ativo: {'sim' if _TRUSTSTORE else 'nao (verificacao segue ativa pelo certifi)'}",
        f"pasta de jobs: {JOBS_DIR} ({_quantos_jobs()})",
    ]
    nucleo, erro = _carregar_nucleo()
    if nucleo is None:
        linhas.append(f"nucleo: NAO CARREGADO. {erro}")
        linhas.append(f"ARGON_MODELO: {os.environ.get('ARGON_MODELO', '(nao definida)')} "
                      "(reserva; o valor em uso vem do papel e so o nucleo sabe ler)")
        return "\n".join(linhas)
    linhas.append("nucleo: carregado")
    try:
        d = nucleo.diagnostico()
        linhas.append(f"google-genai: {d.get('google_genai')}")
        linhas.append(f"impressao digital da chave: {d.get('chave_impressao_digital')}")
        # DE ONDE VEIO CADA VALOR, e nao apenas qual e o valor. Ate 03/12/2026 esta ferramenta
        # imprimia ARGON_MODELO e so; quem lia concluia que aquele era o modelo em uso, o que
        # passou a ser falso quando a fonte virou o papel.
        linhas.append("")
        linhas.append(f"papel atendido: {d.get('papel')}")
        linhas.append(f"arquivo de papeis: {d.get('arquivo_papeis')} "
                      f"(legivel: {'sim' if d.get('papeis_legivel') else 'NAO'}"
                      + (f"; {d.get('papeis_erro')}" if d.get("papeis_erro") else "") + ")")
        linhas.append(f"modelo EM USO: {d.get('modelo')}   <- {d.get('modelo_origem')}")
        linhas.append(f"teto de saida: {d.get('max_tokens')}   <- "
                      f"{d.get('max_tokens_origem')}")
        linhas.append(f"esforco: {d.get('esforco')}   <- {d.get('esforco_origem')}")
        linhas.append(f"thinking_level que sai na chamada: "
                      f"{d.get('nivel_raciocinio_enviado')}")
        linhas.append(f"ARGON_MODELO: {d.get('variavel_ARGON_MODELO')}   (RESERVA: "
                      f"{d.get('variavel_e_reserva')})")
        for aviso in (d.get("avisos") or []):
            linhas.append(f"AVISO: {aviso}")
        if not d.get("avisos"):
            linhas.append("sem divergencia entre o papel e a variavel.")
    except Exception as e:
        linhas.append(f"diagnostico do nucleo falhou: {nucleo.censurar(e)}")
    try:
        ms = nucleo.listar_modelos()
        linhas.append(f"\nmodelos com generateContent nesta chave: {len(ms)}")
        for m in ms[:40]:
            linhas.append(f"  {m['nome']:<46} ctx_in={m['ctx_entrada']} ctx_out={m['ctx_saida']}")
        if len(ms) > 40:
            linhas.append(f"  (mais {len(ms) - 40} nao listados)")
    except Exception as e:
        linhas.append(f"\nlistagem de modelos falhou: {nucleo.censurar(e)}")
    return "\n".join(linhas)


if __name__ == "__main__":
    mcp.run()
