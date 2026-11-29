#!/home/mateus/env_transporte/bin/python
# -*- coding: utf-8 -*-
"""Parte C da tarefa de 28/11/2026: suites raciocinio e auditoria em modelos de nuvem novos do
catalogo da NVIDIA, contra os titulares, na MESMA rodada e nas MESMAS condicoes.

Por que nao bench.py direto: o gerar() do bench.py delega ao llm.chamar_nuvem, que encerra o
processo (sys.exit) no primeiro erro de provedor. Para esta rodada e preciso o contrario: tratar
429 e 503 com espera, registrar recusa de temperatura e recusa por orcamento de saida, e seguir.
O que NAO se reimplementa aqui: os enunciados, os gabaritos e os conferidores, que vem
importados de bench.py para que a suite medida seja a mesma, e nao uma copia que derivou.

Uso: bench_nuvem_20261128.py --modelo <provedor:id> [--suites raciocinio,auditoria] [--passadas 2]
Grava bench/resultados/20261128_nvidia_C.jsonl (uma linha por item e passada, acrescentando).
"""
import argparse
import json
import re
import sys
import time
from pathlib import Path

import requests

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ / "bin"))
sys.path.insert(0, str(RAIZ / "bench"))
import llm      # noqa: E402
import bench    # noqa: E402  (enunciados, gabaritos e conferidores: fonte unica)

SAIDA = RAIZ / "bench" / "resultados" / "20261128_nvidia_C.jsonl"
INTERVALO_S = 2.0          # 40 pedidos/min na conta gratuita da NVIDIA
MAX_TOKENS = 4096          # o mesmo orcamento que bench.py usa nas duas suites
MAX_TOKENS_FOLGA = 16384   # usado SO quando o modelo gastou o orcamento raciocinando
_ultima = [0.0]


def _ritmo():
    espera = INTERVALO_S - (time.monotonic() - _ultima[0])
    if espera > 0:
        time.sleep(espera)
    _ultima[0] = time.monotonic()


def chamar(provedor, modelo, prompt, max_tokens, temperatura):
    """Devolve dict com texto, seg, http, e as anomalias registradas. Nunca levanta."""
    reg = {"http": None, "seg": None, "tentativas": 0, "recusou_temperatura": False,
           "orcamento_ampliado": False, "erro": None, "tokens_saida": None,
           "chars_raciocinio": None}
    if provedor == "google":
        _ritmo()
        t0 = time.monotonic()
        try:
            txt, _, tout = llm.chamar_google(modelo, prompt, max_tokens, temperatura)
            reg.update({"http": 200, "seg": round(time.monotonic() - t0, 3), "tentativas": 1,
                        "tokens_saida": tout})
            return llm.limpar_raciocinio(txt), reg
        except SystemExit as e:
            reg.update({"http": 0, "seg": round(time.monotonic() - t0, 3), "tentativas": 1,
                        "erro": llm._sem_credencial(e)[:300]})
            return "", reg

    p = llm.PROVEDORES_OPENAI[provedor]
    usar_temp = modelo not in p.get("sem_temperatura", ())
    orcamento = max_tokens
    esperas_503 = [5, 15, 45]
    n429 = 0
    while True:
        reg["tentativas"] += 1
        corpo = {"model": modelo, "messages": [{"role": "user", "content": prompt}],
                 "max_tokens": orcamento}
        if usar_temp:
            corpo["temperature"] = temperatura
        _ritmo()
        t0 = time.monotonic()
        try:
            r = requests.post(p["url"], timeout=600, json=corpo,
                              headers={"Authorization": f"Bearer {llm.chave_env(p['chave'])}"})
        except (requests.exceptions.Timeout, requests.exceptions.ConnectionError) as e:
            reg["seg"] = round(time.monotonic() - t0, 3)
            if reg["tentativas"] <= 3:
                time.sleep(5 * reg["tentativas"])
                continue
            reg.update({"http": 0, "erro": f"{type(e).__name__}"})
            return "", reg
        reg["seg"] = round(time.monotonic() - t0, 3)
        reg["http"] = r.status_code
        if r.status_code == 400 and usar_temp and re.search(r"(?i)temperature", r.text):
            # Recusa de temperatura: a familia de raciocinio puro aceita apenas o padrao.
            # Registra-se a recusa e repete-se SEM o campo, que e o que o llm.py ja faz para o
            # kimi-k3 por tabela. Aqui a descoberta e em tempo de execucao.
            reg["recusou_temperatura"] = True
            reg["corpo_recusa_temperatura"] = llm._sem_credencial(r.text)[:200]
            usar_temp = False
            continue
        if r.status_code == 429 and n429 < 4:
            n429 += 1
            espera = float(r.headers.get("Retry-After") or 30)
            print(f"      HTTP 429, esperando {espera:.0f}s ({n429}/4)", flush=True)
            time.sleep(espera)
            continue
        if r.status_code == 503 and esperas_503:
            espera = esperas_503.pop(0)
            print(f"      HTTP 503, esperando {espera}s", flush=True)
            time.sleep(espera)
            continue
        if r.status_code != 200:
            reg["erro"] = llm._sem_credencial(r.text)[:300]
            return "", reg
        d = r.json()
        msg = d["choices"][0]["message"]
        reg["tokens_saida"] = (d.get("usage") or {}).get("completion_tokens")
        texto = msg.get("content") or ""
        if not texto.strip():
            racio = len(msg.get("reasoning_content") or "")
            reg["chars_raciocinio"] = racio
            if orcamento < MAX_TOKENS_FOLGA:
                # Vazio com raciocinio cheio e ORCAMENTO curto, nao modelo quebrado.
                print(f"      vazio com {racio} chars de raciocinio: repetindo com "
                      f"max_tokens={MAX_TOKENS_FOLGA}", flush=True)
                orcamento = MAX_TOKENS_FOLGA
                reg["orcamento_ampliado"] = True
                continue
            reg["erro"] = f"resposta vazia com {racio} chars de raciocinio e orcamento {orcamento}"
            return "", reg
        return llm.limpar_raciocinio(texto), reg


def item_raciocinio(t, texto):
    vs = bench.ler_numeros(texto)
    ok = any(abs(v - t["esperado"]) <= max(t["tol"], 1e-9) for v in vs)
    return ok, f"resposta={vs} esperado={round(t['esperado'], 4)}"


def item_auditoria(t, texto):
    if t["defeito"] is None:
        ok = bench._aprovou(texto)
        return ok, ("aprovou (correto)" if ok else
                    "FALSO POSITIVO: apontou defeito em item correto")
    achou = bool(t["checar"](texto))
    ok = achou and not bench._aprovou(texto)
    return ok, ("achou o defeito plantado" if ok else
                "nao achou: aprovou item defeituoso" if bench._aprovou(texto) else
                "nao achou: apontou outra coisa")


def ja_medido(modelo):
    """(suite, passada) que JA estao completas no jsonl, para a retomada da sessao perdida de
    13h27 nao remedir o que foi medido. Completa = tem o numero de itens da suite. Passada
    incompleta NAO conta, e as linhas parciais dela sao removidas antes de remedir, para nao
    ficarem duas versoes da mesma passada no arquivo."""
    if not SAIDA.exists():
        return set(), []
    linhas = [json.loads(l) for l in SAIDA.read_text(encoding="utf-8").splitlines() if l.strip()]
    tam = {"raciocinio": len(bench.RAC), "auditoria": len(bench.AUDIT)}
    conta = {}
    for x in linhas:
        if x.get("modelo") == modelo:
            conta[(x["suite"], x["passada"])] = conta.get((x["suite"], x["passada"]), 0) + 1
    completas = {k for k, n in conta.items() if n == tam.get(k[0])}
    parciais = {k for k in conta if k not in completas}
    if parciais:
        guardar = [x for x in linhas
                   if not (x.get("modelo") == modelo and (x["suite"], x["passada"]) in parciais)]
        SAIDA.write_text("".join(json.dumps(x, ensure_ascii=False) + "\n" for x in guardar),
                         encoding="utf-8")
        print(f"  retomada: descartei {len(linhas) - len(guardar)} linha(s) de passada incompleta "
              f"{sorted(parciais)} de {modelo}", flush=True)
    return completas, sorted(completas)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--modelo", required=True, help="provedor:id, ex. nvidia:z-ai/glm-5.3-flash")
    ap.add_argument("--suites", default="raciocinio,auditoria")
    ap.add_argument("--passadas", type=int, default=2)
    ap.add_argument("--retomar", action="store_true",
                    help="pula (suite, passada) ja completa no jsonl em vez de remedir")
    a = ap.parse_args()
    provedor, modelo = a.modelo.split(":", 1)
    prontas = set()
    if a.retomar:
        prontas, lista = ja_medido(modelo)
        if lista:
            print(f"  retomada: {modelo} ja tem completas {lista}, nao remedidas", flush=True)

    for suite in a.suites.split(","):
        itens = bench.RAC if suite == "raciocinio" else bench.AUDIT
        for passada in range(1, a.passadas + 1):
            if (suite, passada) in prontas:
                continue
            linhas, acertos = [], 0
            for t in itens:
                if suite == "raciocinio":
                    prompt = t["enunciado"] + bench.SUFIXO_RAC
                else:
                    prompt = bench._prompt_audit(t)
                texto, reg = chamar(provedor, modelo, prompt, MAX_TOKENS, 0)
                if reg["http"] == 200 and texto.strip():
                    ok, det = (item_raciocinio(t, texto) if suite == "raciocinio"
                               else item_auditoria(t, texto))
                else:
                    # Erro de transporte NAO e resposta errada: fica marcado como erro, e o
                    # contador de acertos da suite nao o conta como acerto nem como falha do
                    # modelo em raciocinar.
                    ok, det = False, f"ERRO DE CHAMADA: HTTP {reg['http']} {reg['erro']}"
                acertos += ok
                linha = {"parte": "C", "suite": suite, "passada": passada, "provedor": provedor,
                         "modelo": modelo, "pesos": f"{provedor}/{modelo}", "tarefa": t["id"],
                         "ok": bool(ok), "detalhe": det[:200],
                         "resposta_inicio": texto.strip().replace("\n", " ")[:160], **reg}
                if suite == "auditoria":
                    linha["tipo_item"] = "defeito_plantado" if t["defeito"] is not None else "controle"
                linhas.append(linha)
                print(f"    {t['id']:<28} {'+' if ok else '-'} HTTP {reg['http']} "
                      f"{reg['seg']}s {det[:70]}", flush=True)
            with SAIDA.open("a", encoding="utf-8") as fh:
                for x in linhas:
                    fh.write(json.dumps(x, ensure_ascii=False) + "\n")
            segs = sorted(x["seg"] for x in linhas if x["seg"] is not None)
            extra = ""
            if suite == "auditoria":
                pl = [x for x in linhas if x["tipo_item"] == "defeito_plantado"]
                ct = [x for x in linhas if x["tipo_item"] == "controle"]
                extra = (f" | deteccao {sum(x['ok'] for x in pl)}/{len(pl)}"
                         f" | falso positivo {sum(not x['ok'] for x in ct)}/{len(ct)}")
            if segs and segs[-1] < 0.5:
                print("    ATENCAO: latencia maxima abaixo de 0,5 s. Chamada de modelo nao leva"
                      " esse tempo: suspeitar do instrumento antes de ler as notas.", flush=True)
            print(f"  {suite:11} {modelo:42} p{passada} {acertos}/{len(itens)} "
                  f"mediana {segs[len(segs) // 2] if segs else 0:.1f}s "
                  f"maxima {segs[-1] if segs else 0:.1f}s{extra}", flush=True)


if __name__ == "__main__":
    main()
