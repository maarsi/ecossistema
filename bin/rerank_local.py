#!/home/mateus/env_transporte/bin/python
# -*- coding: utf-8 -*-
"""rerank_local.py - reordenador LOCAL da busca do acervo (nvidia/Nemotron-3.5-Rerank-1B-BF16).

Etapa fixa DEPOIS da busca vetorial: a busca traz N candidatos, este modulo reordena os N pela
pergunta e a busca devolve os k primeiros da ordem nova. Adotado por decisao de Mateus em
25/12/2026 (ADENDO_02), pela medicao do ADENDO_01.

  NADA SAI DA MAQUINA. E o contrario do --rerank-nuvem de consulta_acervo.py e do rerank do
  pesquisa_problema.py, que mandam os trechos para a NVIDIA: aqui os pesos sao locais (3,0 GB,
  licenca OpenMDW-1.1) e rodam no env_transporte, que e o ambiente de producao do indice.

REGRA DE FALHA, e ela e o ponto do modulo: fora da GPU, sem os pesos, ou com erro de qualquer
natureza, a busca NAO para e NAO fica em silencio. Devolve a ORDEM VETORIAL com um aviso no campo
`rerank` de cada registro, que os programas de busca imprimem na propria resposta. Quem le a
resposta precisa saber se a ordem que esta vendo foi reordenada ou nao.

Por que o aviso vai no REGISTRO e nao no stderr: a resposta destas buscas atravessa a ponte MCP
(consultar_acervo_referencias, pesquisar_problema_acervo), e nessa ponte o stderr se perde. Mesma
licao de 29/11/2026, que ja vale para o --rerank-nuvem.

Medicao que decidiu a adocao (ADENDO_01, 25/12/2026, gabarito de 24 itens do acervo 40 -
REFERENCIAS, 2 passadas identicas): com os MESMOS candidatos, documento no top 5 de 21/24 para
23/24 e pagina+-1 no top 5 de 21/24 para 23/24, a 0,4-0,5 s por pergunta para 20 pares e 3,11 GB
de VRAM. Em 1o lugar o ganho e de 1 item, que a regra do ecossistema chama de empate tecnico: o
ganho que sustenta a adocao e no TOP 5, que e como o acervo e lido na pratica.
"""
import os
import subprocess
import sys

# Pesos locais. O caminho pode ser trocado por variavel de ambiente sem mexer no codigo.
CAMINHO = os.environ.get("RERANK_LOCAL_CAMINHO",
                         "/mnt/nvme_lexar/ia_models/rerank_nemotron35_1b")
# VRAM livre minima exigida na placa escolhida. Os pesos ocupam ~3.000 MiB; a folga cobre a
# ativacao do par mais longo e evita entrar numa placa que ja esta no limite. E o UNICO criterio de
# admissao: ver a explicacao em placa_livre(), que isso ja foi feito errado uma vez.
# Sobrescrever por RERANK_LOCAL_MIB_MINIMO serve para dois usos: TESTAR a queda para a ordem
# vetorial sem precisar encher a placa de verdade (por um valor absurdo), e apertar a exigencia
# quando o C40 estiver com trabalho pesado nas duas placas.
MIB_MINIMO = int(os.environ.get("RERANK_LOCAL_MIB_MINIMO", "4500"))

_MODELO = None          # (processor, modelo, dispositivo), carregado uma vez por processo
_FALHA = None           # motivo da falha, para nao tentar carregar de novo no mesmo processo


def _smi(consulta, extra=""):
    try:
        return subprocess.run(f"nvidia-smi --query-{consulta} --format=csv,noheader,nounits {extra}",
                              shell=True, capture_output=True, text=True, timeout=30).stdout
    except Exception:
        return ""


def placa_livre():
    """Indice da placa com mais VRAM livre que atenda MIB_MINIMO, ou (None, motivo).

    O CRITERIO E VRAM LIVRE, nao placa vazia, e isso e uma correcao medida em 25/12/2026 e nao
    uma escolha de estilo. A primeira versao descartava toda placa com processo alheio acima de
    MIB_ALHEIO_RELEVANTE, imitando o vigia do bateria_gateway.py. So que ali o alvo e a VALIDADE DA
    MEDICAO (passada que dividiu a maquina nao se cita) e aqui o alvo e CABER. Na primeira medicao
    da tarefa A isso saiu pela culatra: o `llama-server` do papel `embeddings`, que e o embutidor da
    PROPRIA busca, fica residente nas duas placas enquanto a busca roda, logo as duas eram
    descartadas e o reordenador NUNCA entrava, com 12.271 e 10.414 MiB livres. Em producao ele
    nunca teria entrado, e o aviso de queda e que denunciou isso. Agora so a folga decide: 4.500
    MiB para um modelo de ~3.000 MiB. Quem fica com a placa mais vazia continua ganhando, entao o
    reordenador se afasta naturalmente de quem ja esta ocupando a GPU.

    A prioridade do C40 segue respeitada pelo mesmo mecanismo: trabalho pesado dele deixa a placa
    sem os 4.500 MiB, e ai o reordenador nao entra e a busca cai na ordem vetorial com aviso. O que
    este modulo nao faz, em nenhuma hipotese, e matar ou desalojar processo de outra pessoa.
    """
    livre = {}
    for lin in _smi("gpu=index,memory.free").splitlines():
        p = [x.strip() for x in lin.split(",")]
        if len(p) == 2 and p[1].isdigit():
            livre[int(p[0])] = int(p[1])
    if not livre:
        return None, "nvidia-smi nao respondeu ou nao ha placa"
    # CUDA_VISIBLE_DEVICES, quando posto, manda: so as placas listadas entram no sorteio.
    vis = os.environ.get("CUDA_VISIBLE_DEVICES", "").strip()
    if vis:
        permitidas = {int(x) for x in vis.split(",") if x.strip().isdigit()}
        livre = {i: m for i, m in livre.items() if i in permitidas}
        if not livre:
            return None, f"CUDA_VISIBLE_DEVICES={vis} nao deixa nenhuma placa utilizavel"
    candidatas = {i: m for i, m in livre.items() if m >= MIB_MINIMO}
    if not candidatas:
        detalhe = ", ".join(f"placa {i}: {m} MiB livres" for i, m in sorted(livre.items()))
        return None, f"nenhuma placa com {MIB_MINIMO} MiB livres ({detalhe})"
    return max(candidatas, key=candidatas.get), ""


def carregar():
    """(processor, modelo, dispositivo) ou (None, None, motivo). Carrega uma vez por processo."""
    global _MODELO, _FALHA
    if _MODELO is not None:
        return _MODELO
    if _FALHA is not None:
        return None, None, _FALHA
    if not os.path.isdir(CAMINHO):
        _FALHA = f"pesos nao encontrados em {CAMINHO}"
        return None, None, _FALHA
    placa, motivo = placa_livre()
    if placa is None:
        _FALHA = motivo
        return None, None, _FALHA
    try:
        import torch
        from transformers import AutoModelForSequenceClassification, AutoProcessor
        if not torch.cuda.is_available():
            _FALHA = "torch nao enxerga CUDA nesta sessao"
            return None, None, _FALHA
        # Quando CUDA_VISIBLE_DEVICES esta posto, o indice que o torch ve e a POSICAO na lista
        # visivel, nao o indice fisico que o nvidia-smi usa. Sem esta traducao o modulo carregaria
        # numa placa diferente da que foi conferida acima.
        vis = os.environ.get("CUDA_VISIBLE_DEVICES", "").strip()
        if vis:
            ordem = [int(x) for x in vis.split(",") if x.strip().isdigit()]
            dev = f"cuda:{ordem.index(placa)}"
        else:
            dev = f"cuda:{placa}"
        proc = AutoProcessor.from_pretrained(CAMINHO)
        mod = AutoModelForSequenceClassification.from_pretrained(
            CAMINHO, trust_remote_code=True, dtype=torch.bfloat16, device_map={"": dev}).eval()
        _MODELO = (proc, mod, dev)
        return _MODELO
    except Exception as e:                      # falta de VRAM, peso corrompido, versao, qualquer
        _FALHA = f"{type(e).__name__} ao carregar: {str(e)[:200]}"
        return None, None, _FALHA


def notas(pergunta, trechos):
    """Logit do par (pergunta, trecho) para cada trecho, ou (None, motivo).

    Receita do card oficial do nvidia/Nemotron-3.5-Rerank-1B-BF16: apply_chat_template com os
    papeis 'query' e 'document'. Um par por chamada, que e exatamente como foi medido no
    ADENDO_01: manter o metodo identico e o que deixa o numero comparavel.
    """
    proc, mod, dev = carregar()
    if proc is None:
        return None, dev                        # dev carrega o motivo quando proc e None
    import torch
    out = []
    for t in trechos:
        ent = proc.apply_chat_template(
            [{"role": "query", "content": [{"type": "text", "text": pergunta}]},
             {"role": "document", "content": [{"type": "text", "text": t}]}],
            tokenize=True, add_generation_prompt=False, return_dict=True,
            return_tensors="pt").to(dev)
        with torch.inference_mode():
            out.append(float(mod(**ent).logits.squeeze().float()))
    return out, ""


def reordenar(pergunta, registros, campo="trecho"):
    """Reordena `registros` pela pergunta. Devolve (lista_nova, info).

    Falha de qualquer natureza: devolve a lista NA ORDEM QUE ENTROU e info['aplicado'] = False,
    sempre com info['aviso'] preenchido. Nunca levanta excecao para quem chama: uma busca que
    para de funcionar porque o reordenador caiu seria pior que uma busca sem reordenador.
    """
    import time
    if not registros:
        return list(registros), {"aplicado": False, "n": 0,
                                 "aviso": "[rerank-local] nada a reordenar (busca vazia)"}
    # A CARGA dos pesos e cronometrada separada da reordenacao, e por um motivo pratico: ela
    # acontece UMA vez por processo (~2,3 s medidos) e some nas chamadas seguintes, enquanto o
    # tempo de reordenar e o que se paga por consulta. Somar os dois num numero so faria a
    # primeira consulta parecer dez vezes mais cara do que a etapa realmente custa.
    t_carga = time.time()
    ja_estava = _MODELO is not None
    carregar()
    t_carga = 0.0 if ja_estava else time.time() - t_carga
    t0 = time.time()
    lg, motivo = notas(pergunta, [r.get(campo) or "" for r in registros])
    if lg is None:
        return list(registros), {
            "aplicado": False, "n": len(registros), "motivo": motivo,
            "aviso": f"[rerank-local] NAO APLICADO ({motivo}): resultado na ORDEM VETORIAL"}
    seg = time.time() - t0
    nova = []
    for r, x in sorted(zip(registros, lg), key=lambda z: -z[1]):
        r = dict(r)
        r["logit_rerank"] = round(x, 4)
        nova.append(r)
    amp = max(lg) - min(lg)
    aviso = (f"[rerank-local] APLICADO: {len(nova)} trechos reordenados pelo "
             f"Nemotron-3.5-Rerank-1B em {seg:.1f} s"
             + (f" (mais {t_carga:.1f} s de carga dos pesos, uma vez por processo)"
                if t_carga else "")
             + f"; amplitude dos logits {amp:.2f}"
             + (" (BAIXA: ordem pouco discriminada, conferir os trechos)" if amp < 1.0 else ""))
    return nova, {"aplicado": True, "n": len(nova), "segundos": round(seg, 2),
                  "segundos_carga": round(t_carga, 2),
                  "amplitude": round(amp, 4), "aviso": aviso}


def anotar(registros, info):
    """Carimba o aviso em TODO registro, para que ele sobreviva a qualquer corte posterior da
    lista (o chamador costuma devolver so os k primeiros)."""
    for r in registros:
        r["rerank"] = info["aviso"]
    return registros


if __name__ == "__main__":
    # Autoteste: diz se o reordenador esta disponivel e, se estiver, reordena um par de controle
    # cuja ordem certa e obvia. Serve para conferir a instalacao sem rodar a busca inteira.
    print(f"caminho dos pesos: {CAMINHO} ({'existe' if os.path.isdir(CAMINHO) else 'AUSENTE'})")
    placa, motivo = placa_livre()
    print(f"placa escolhida: {placa if placa is not None else 'NENHUMA -> ' + motivo}")
    pergunta = "Qual e a capacidade de passageiros de um onibus padron?"
    regs = [{"trecho": "O calculo do valor presente liquido usa a taxa de desconto social."},
            {"trecho": "O onibus padron tem capacidade de 80 passageiros sentados e em pe."},
            {"trecho": "A NBR 9050 trata de acessibilidade em edificacoes e mobiliario urbano."}]
    nova, info = reordenar(pergunta, regs)
    print(info["aviso"])
    for i, r in enumerate(nova, 1):
        print(f"  [{i}] logit={r.get('logit_rerank')} {r['trecho'][:70]}")
    certo = nova[0]["trecho"].startswith("O onibus padron")
    print("AUTOTESTE: " + ("APROVADO" if (certo or not info["aplicado"]) else "REPROVADO"))
    sys.exit(0 if (certo or not info["aplicado"]) else 1)
