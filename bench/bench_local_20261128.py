#!/home/mateus/env_transporte/bin/python
# -*- coding: utf-8 -*-
"""Parte B da tarefa de 28/11/2026: nemotron-3.5-lightning contra qwen3:30b-a3b nas suites
raciocinio, doc e codigo, com VRAM de pico e tokens/s de geracao e de prefill.

Por que nao bench.py direto: o gerar() do bench.py devolve so o texto e o tempo de parede. A
Parte B exige eval_count, eval_duration, prompt_eval_count e prompt_eval_duration, que estao na
resposta do Ollama e sao descartados ali, mais a VRAM de pico, que nao esta na resposta nenhuma.
Os enunciados, gabaritos e conferidores vem IMPORTADOS de bench.py: a suite medida e a mesma.

Parametros copiados de bench.py item por item, para que a comparacao entre os dois modelos seja
na mesma condicao: temperature 0, think desligado quando o modelo aceita, num_predict e num_ctx
por suite (codigo 4096/8192, raciocinio 4096/8192, doc 300/16384).

Uso: bench_local_20261128.py --modelos a,b [--suites raciocinio,doc,codigo] [--passadas 2]
"""
import argparse
import json
import subprocess
import sys
import threading
import time
from pathlib import Path

import requests

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ / "bin"))
sys.path.insert(0, str(RAIZ / "bench"))
import llm      # noqa: E402
import bench    # noqa: E402

SAIDA = RAIZ / "bench" / "resultados" / "20261128_nvidia_B.jsonl"
# ADENDO 02 ao pre-registro: doc de num_predict 300 para 2048, para os DOIS modelos. Em 0.40.19 o
# qwen3:30b-a3b ignora "think": false e escreve 765 tokens de raciocinio dentro de response; com
# orcamento de 300 a resposta nem comeca, e o conferidor receberia raciocinio cortado. ctx igual.
PARAM = {"codigo": (4096, 8192), "raciocinio": (4096, 8192), "doc": (2048, 16384)}


def versao_ollama():
    return subprocess.run(["ollama", "--version"], capture_output=True,
                          text=True).stdout.strip().split()[-1]


def limpar(txt):
    """ADENDO 02. O llm.limpar_raciocinio() casa <think>.*?</think>, e em 0.40.19 o raciocinio do
    qwen3:30b-a3b sai SEM a etiqueta de abertura e COM a de fechamento: o regex nao limpa nada.
    Aqui, depois do regex, corta-se tudo o que vem antes do ULTIMO </think>, o que cobre os dois
    formatos. Nao se edita bin/llm.py: esta tarefa mede e propoe."""
    t = llm.limpar_raciocinio(txt or "")
    if "</think>" in t:
        t = t[t.rindex("</think>") + len("</think>"):].strip()
    return t


def vram_mb():
    out = subprocess.run(["nvidia-smi", "--query-gpu=memory.used", "--format=csv,noheader,nounits"],
                         capture_output=True, text=True).stdout.strip().splitlines()
    return int(out[0]) if out else 0


class Vigia(threading.Thread):
    """Amostra a VRAM a cada 0,25 s enquanto a geracao roda. O modelo e servido pelo processo do
    Ollama, nao por este: torch.cuda.max_memory_allocated nao enxerga nada aqui, e a unica medida
    disponivel e a da placa inteira. Por isso tambem se registra a linha de base ANTES de carregar."""

    def __init__(self):
        super().__init__(daemon=True)
        self.pico = 0
        self.parar = threading.Event()

    def run(self):
        while not self.parar.is_set():
            self.pico = max(self.pico, vram_mb())
            self.parar.wait(0.25)


def gerar(modelo, prompt, max_tokens, ctx, think=False, imagem=None):
    j = {"model": modelo, "prompt": prompt, "stream": False, "keep_alive": "30m",
         "options": {"num_ctx": ctx, "num_predict": max_tokens, "temperature": 0}}
    t = time.time()
    r = requests.post(f"{llm.OLLAMA}/api/generate", json={**j, "think": think}, timeout=1800).json()
    if r.get("error") and "think" in str(r.get("error")).lower():
        r = requests.post(f"{llm.OLLAMA}/api/generate", json=j, timeout=1800).json()
    seg = time.time() - t
    if r.get("error"):
        return f"[ERRO API: {r['error'][:120]}]", seg, {}
    bruto = r.get("response", "") or ""
    m = {"tokens_prefill": r.get("prompt_eval_count"),
         "ns_prefill": r.get("prompt_eval_duration"),
         "tokens_geracao": r.get("eval_count"),
         "ns_geracao": r.get("eval_duration"),
         "ns_carga": r.get("load_duration"),
         "done_reason": r.get("done_reason"),
         "think_pedido": think,
         # ADENDO 02: pedimos o raciocinio desligado e veio raciocinio DENTRO de response. Fica
         # contado no arquivo para que "o servidor ignorou" nao dependa da minha leitura.
         "ignorou_think_false": bool(not think and "</think>" in bruto),
         "chars_thinking": len(r.get("thinking") or ""),
         "chars_response_bruto": len(bruto)}
    if m["ns_prefill"]:
        m["tps_prefill"] = round(m["tokens_prefill"] / (m["ns_prefill"] / 1e9), 1)
    if m["ns_geracao"]:
        m["tps_geracao"] = round(m["tokens_geracao"] / (m["ns_geracao"] / 1e9), 1)
    return limpar(bruto), seg, m


# Enunciado do braco B-diag-2 do ADENDO 01: o MESMO item, sem o sufixo de formato da suite, que
# e o que fez o nemotron responder um numero sem fazer a conta. Pede a conta desenvolvida e um
# formato final que o ler_numeros do bench ainda sabe ler, para a nota sair pelo mesmo conferidor.
SUFIXO_DIAG2 = ("\nMostre o calculo passo a passo e, na ultima linha, escreva "
                "RESPOSTA: <numero> (ponto como separador decimal, sem separador de milhar).")


def rodar(modelo, suite, passada, cache_doc, think=False, max_tokens=None, sufixo=None,
          rotulo="principal"):
    padrao_tokens, ctx = PARAM[suite]
    max_tokens = padrao_tokens if max_tokens is None else max_tokens
    itens = {"codigo": bench.CODIGO, "raciocinio": bench.RAC, "doc": bench.DOC}[suite]
    linhas = []
    for t in itens:
        if suite == "codigo":
            prompt = (f"Escreva em Python a seguinte funcao, com os imports necessarios. "
                      f"{t['enunciado']}\nResponda apenas com o codigo em um bloco ```python```, "
                      "sem exemplos de uso.")
        elif suite == "raciocinio":
            prompt = t["enunciado"] + (bench.SUFIXO_RAC if sufixo is None else sufixo)
        else:
            if t["id"] not in cache_doc:
                cache_doc[t["id"]] = t["doc"]()      # converte uma vez, serve os dois modelos
            prompt = llm.montar_prompt(t["pergunta"], cache_doc[t["id"]])
        v = Vigia()
        v.start()
        texto, seg, m = gerar(modelo, prompt, max_tokens, ctx, think=think)
        v.parar.set()
        v.join(timeout=2)
        if suite == "codigo":
            ok, det = bench.rodar_codigo(bench.extrair_codigo(texto), t["testes"])
        elif suite == "raciocinio":
            vs = bench.ler_numeros(texto)
            ok = any(abs(x - t["esperado"]) <= max(t["tol"], 1e-9) for x in vs)
            det = f"resposta={vs} esperado={round(t['esperado'], 4)}"
        else:
            ok = bool(t["checar"](texto))
            det = texto.strip().replace("\n", " ")[:90]
        linhas.append({"parte": "B", "braco": rotulo, "suite": suite, "passada": passada,
                       "modelo": modelo,
                       "tarefa": t["id"], "ok": bool(ok), "seg": round(seg, 1),
                       "detalhe": str(det)[:200], "vram_pico_MB": v.pico,
                       "num_ctx": ctx, "num_predict": max_tokens,
                       "sufixo_da_suite": sufixo is None, **m})
    return linhas


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--modelos", required=True)
    ap.add_argument("--suites", default="raciocinio,doc,codigo")
    ap.add_argument("--passadas", type=int, default=2)
    ap.add_argument("--braco", default="principal",
                    choices=("principal", "diag1", "diag2", "diag3"),
                    help="diag1 e diag2 sao os bracos EXPLORATORIOS do ADENDO 01, gravados em "
                         "arquivo separado para nao se misturarem ao resultado da suite")
    a = ap.parse_args()
    cache_doc = {}
    base = vram_mb()
    versao = versao_ollama()
    # diag1: think LIGADO com orcamento de folga. diag2: think desligado e enunciado SEM o sufixo
    # de formato da suite. Os dois so na suite raciocinio, 1 passada, conforme o ADENDO 01.
    # diag3 (ADENDO 03): suite codigo com think ligado e orcamento de folga, para separar "4/6 e o
    # que o modelo sabe" de "4/6 e o que sobrou depois do corte por orcamento".
    extra = {"principal": {},
             "diag1": {"think": True, "max_tokens": 16384},
             "diag2": {"sufixo": SUFIXO_DIAG2},
             "diag3": {"think": True, "max_tokens": 16384}}[a.braco]
    saida = SAIDA if a.braco == "principal" else SAIDA.with_name(SAIDA.stem + "_diag.jsonl")
    print(f"  Ollama {versao}; braco {a.braco}; grava em {saida.name}")
    print(f"  VRAM de linha de base, sem modelo carregado: {base} MB")
    for modelo in a.modelos.split(","):
        digest = bench.identidade_modelo(modelo)
        print(f"\n=== {modelo}  pesos={digest} ===", flush=True)
        for suite in a.suites.split(","):
            for passada in range(1, a.passadas + 1):
                linhas = rodar(modelo, suite, passada, cache_doc, rotulo=a.braco, **extra)
                for x in linhas:
                    x["pesos"] = digest
                    x["vram_base_MB"] = base
                    x["ollama_versao"] = versao
                with saida.open("a", encoding="utf-8") as fh:
                    for x in linhas:
                        fh.write(json.dumps(x, ensure_ascii=False) + "\n")
                ac = sum(x["ok"] for x in linhas)
                tg = [x["tps_geracao"] for x in linhas if x.get("tps_geracao")]
                tp = [x["tps_prefill"] for x in linhas if x.get("tps_prefill")]
                ign = sum(1 for x in linhas if x.get("ignorou_think_false"))
                cort = sum(1 for x in linhas if x.get("done_reason") == "length")
                print(f"  {suite:11} p{passada} {ac}/{len(linhas)}  "
                      f"t_medio={sum(x['seg'] for x in linhas) / len(linhas):.1f}s  "
                      f"geracao={sum(tg) / len(tg) if tg else 0:.1f} tok/s  "
                      f"prefill={sum(tp) / len(tp) if tp else 0:.1f} tok/s  "
                      f"VRAM pico={max(x['vram_pico_MB'] for x in linhas)} MB  "
                      f"think_ignorado={ign}/{len(linhas)} cortes={cort}  "
                      + " ".join(("+" if x["ok"] else "-") + x["tarefa"] for x in linhas),
                      flush=True)
        ps = subprocess.run(["ollama", "ps"], capture_output=True, text=True).stdout.strip()
        print("  ollama ps:\n    " + ps.replace("\n", "\n    "), flush=True)
        requests.post(f"{llm.OLLAMA}/api/generate",
                      json={"model": modelo, "keep_alive": 0}, timeout=120)
        time.sleep(5)


if __name__ == "__main__":
    main()
