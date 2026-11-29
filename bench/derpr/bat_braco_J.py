"""Braco J: ranking do braco B (vencedor do ADENDO_07) com o top-20 reordenado pelo
nemotron-3.5-rerank-8b servido pela nuvem da NVIDIA.

Pre-registrado em /mnt/nvme_lexar/bench_nvidia_20261128/logs/PRE_REGISTRO.md, 28/11/2026.

A unica variavel contra B e a reordenacao: a passagem entregue ao reordenador e o MESMO texto
por pagina que o braco B indexou, e o ranking de partida e o da MESMA passada de B. As paginas
de 21 a 58 ficam na ordem original de B.

Sem corte de passagem: o pior caso medido do top-20 e 35.673 caracteres (~14,3 mil tokens),
contra 32.768 tokens de contexto do modelo. Cortar texto aqui seria mudar duas coisas ao mesmo
tempo e atribuir o efeito a reordenacao.

Uso: bat_braco_J.py <passada>   (grava rank/J_p<passada>.json e um jsonl de chamadas)
"""
import json
import pathlib
import sys
import time

B = pathlib.Path.home() / "ecossistema/bench"
sys.path.insert(0, str(B))
import nv_api  # noqa: E402

K_TOPO = 20
passada = sys.argv[1]
alvo = B / f"derpr/rank/J_p{passada}.json"
if alvo.exists():
    print(f"  braco J passada {passada}: ja existe")
    raise SystemExit

perg = {p["id"]: p["texto"] for p in
        json.loads((B / "suites/recuperacao_anuario_derpr.json").read_text())["perguntas"]}
base = json.loads((B / f"derpr/rank/B_p{passada}.json").read_text())
txt = json.loads((B / f"derpr/textos/B_p{passada}.json").read_text())

rank = {}
chamadas = []
t0 = time.time()
for qid in sorted(perg):
    ordem_B = base["rank"][qid]
    topo = ordem_B[:K_TOPO]
    passagens = [txt[str(p)] for p in topo]
    st, resp, seg, tent = nv_api.rerank(perg[qid], passagens)
    reg = {"pergunta": qid, "http": st, "seg": round(seg, 3), "tentativas": tent,
           "n_passagens": len(passagens),
           "chars_enviados": sum(len(x) for x in passagens)}
    if st == 200:
        reg["prompt_tokens"] = resp.get("usage", {}).get("prompt_tokens")
        notas = {x["index"]: x["logit"] for x in resp["rankings"]}
        nova = [topo[i] for i in sorted(notas, key=lambda i: -notas[i])]
        reg["logit_max"] = round(max(notas.values()), 4)
        reg["logit_min"] = round(min(notas.values()), 4)
        reg["amplitude"] = round(max(notas.values()) - min(notas.values()), 4)
        reg["mudou_o_primeiro"] = nova[0] != topo[0]
        rank[qid] = nova + [p for p in ordem_B if p not in topo]
    else:
        # Falha de uma pergunta NAO invalida as outras, mas tambem nao se finge que reordenou:
        # a ordem de B e preservada e o registro diz que ali nao houve reordenacao.
        reg["corpo_censurado"] = resp if isinstance(resp, str) else str(resp)[:300]
        rank[qid] = list(ordem_B)
    chamadas.append(reg)
    print(f"  {qid}: HTTP {st} {seg:.2f}s" + (f" amplitude {reg.get('amplitude')}" if st == 200 else ""),
          flush=True)

segundos = [c["seg"] for c in chamadas]
segundos_ord = sorted(segundos)
falhas = [c for c in chamadas if c["http"] != 200]
alvo.write_text(json.dumps({
    "braco": "J", "passada": int(passada),
    "descricao": "B (Docling com OCR -> qwen3-embedding:4b) + reordenacao do top-20 por "
                 "nvidia/nemotron-3.5-rerank-8b (nuvem)",
    "rank": rank,
    "bytes_indice": base["bytes_indice"], "dim": base["dim"], "vetores_por_pagina": 1,
    "seg_consulta": base["seg_consulta"], "seg_indexacao": base["seg_indexacao"],
    "k_reordenado": K_TOPO,
    "seg_rerank_total": round(time.time() - t0, 2),
    "seg_rerank_mediana": segundos_ord[len(segundos_ord) // 2],
    "seg_rerank_maxima": max(segundos),
    "perguntas_com_falha": [c["pergunta"] for c in falhas],
    "chamadas": chamadas}, ensure_ascii=False))
print(f"  braco J passada {passada}: {len(rank)} perguntas, {len(falhas)} falha(s), "
      f"latencia mediana {segundos_ord[len(segundos_ord) // 2]:.2f}s maxima {max(segundos):.2f}s, "
      f"total {time.time() - t0:.0f}s")
