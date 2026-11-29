"""Braco K: nemotron-3.5-parse servido pela NUVEM da NVIDIA como extrator, indexado pelo MESMO
embedder dos bracos A, B e G (qwen3-embedding:4b no Ollama).

Pre-registrado em /mnt/nvme_lexar/bench_nvidia_20261128/logs/PRE_REGISTRO.md, 28/11/2026.

K e o par de nuvem do braco G do ADENDO_07, que roda os MESMOS pesos localmente (transformers,
~/env_nemotron_parse). As imagens de pagina sao as MESMAS de derpr/paginas/, renderizadas em
12/11 por bat_render.py: ninguem re-renderiza nada aqui.

Diferenca de forma, declarada: a saida local de G guarda os tokens de tarefa no inicio
(</s><s><predict_bbox>...) e o </s> final, porque foi decodificada com skip_special_tokens=False.
O endpoint devolve o campo content ja sem esse envelope. E um prefixo constante em todas as 58
paginas, igual para todas, e por isso nao desloca a comparacao entre paginas.

Uso: bat_braco_K.py <passada>  (grava textos/K_p<passada>.json e rank/K_p<passada>.json)
"""
import json
import pathlib
import sys
import time

import numpy as np
import requests

B = pathlib.Path.home() / "ecossistema/bench"
sys.path.insert(0, str(B))
import nv_api  # noqa: E402

MAX_TOKENS = 8744          # o mesmo orcamento de saida do braco G local (bat_texto_parse.py)
URL = "http://localhost:11434/api/embed"
MOD = "qwen3-embedding:4b"
passada = sys.argv[1]
f_txt = B / f"derpr/textos/K_p{passada}.json"
f_rank = B / f"derpr/rank/K_p{passada}.json"

# ------------------------------------------------------------------ extracao
if f_txt.exists():
    print(f"  extracao K passada {passada}: ja existe")
    bruto = json.loads(f_txt.read_text())
    paginas = {k: v["content"] for k, v in bruto["paginas"].items()}
    meta = bruto["meta"]
else:
    paginas, registros = {}, []
    t0 = time.time()
    for i in range(1, 59):
        img = B / f"derpr/paginas/p{i:02d}.png"
        st, resp, seg, tent = nv_api.parse(img, max_tokens=MAX_TOKENS)
        reg = {"pagina": i, "http": st, "seg": round(seg, 3), "tentativas": tent}
        if st == 200 and isinstance(resp, dict):
            conteudo = resp.get("content") or ""
            reg.update({"chars": len(conteudo),
                        "finish_reason": resp.get("finish_reason"),
                        "tokens_saida": (resp.get("usage") or {}).get("completion_tokens")})
            paginas[str(i)] = {"content": conteudo}
        else:
            # Pagina que falha entra como texto VAZIO, nao como pagina inexistente: o indice tem
            # de ter 58 posicoes para que o ranking seja comparavel com os outros bracos.
            reg["corpo_censurado"] = resp if isinstance(resp, str) else str(resp)[:300]
            paginas[str(i)] = {"content": ""}
        registros.append(reg)
        print(f"  p{i:02d}: HTTP {st} {seg:.2f}s {reg.get('chars', 0)} chars "
              f"({reg.get('finish_reason')})", flush=True)
    segs = sorted(r["seg"] for r in registros)
    falhas = [r["pagina"] for r in registros if r["http"] != 200]
    vazias = [p for p, v in paginas.items() if not v["content"].strip()]
    meta = {"passada": int(passada), "modelo": "nvidia/nemotron-3.5-parse (nuvem)",
            "endpoint": nv_api.URL_PARSE, "max_output_tokens": MAX_TOKENS,
            "seg_total": round(time.time() - t0, 2),
            "seg_por_pagina_mediana": segs[len(segs) // 2],
            "seg_por_pagina_maxima": segs[-1],
            "seg_por_pagina_media": round(sum(segs) / len(segs), 3),
            "paginas_com_falha_http": falhas, "paginas_vazias": vazias,
            "truncadas": [r["pagina"] for r in registros
                          if r.get("finish_reason") not in (None, "stop", "finished")],
            "chamadas": registros}
    f_txt.write_text(json.dumps({"meta": meta, "paginas": paginas}, ensure_ascii=False))
    paginas = {k: v["content"] for k, v in paginas.items()}
    print(f"  extracao K passada {passada}: {meta['seg_total']:.0f}s, "
          f"mediana {meta['seg_por_pagina_mediana']:.2f}s/pagina, "
          f"{len(falhas)} falha(s) HTTP, {len(vazias)} pagina(s) vazia(s)")

# ------------------------------------------------------------------ indexacao e consulta
if f_rank.exists():
    print(f"  rank K passada {passada}: ja existe")
    raise SystemExit

perg = {p["id"]: p["texto"] for p in
        json.loads((B / "suites/recuperacao_anuario_derpr.json").read_text())["perguntas"]}


def emb(textos, lote=8):
    v = []
    for i in range(0, len(textos), lote):
        r = requests.post(URL, json={"model": MOD,
                                     "input": [t[:8000] if t.strip() else " "
                                               for t in textos[i:i + lote]]}, timeout=600)
        r.raise_for_status()
        v.extend(r.json()["embeddings"])
    a = np.array(v, dtype=np.float32)
    return a / (np.linalg.norm(a, axis=1, keepdims=True) + 1e-9)


t0 = time.time()
Q = emb([perg[k] for k in sorted(perg)])
carga = time.time() - t0
t1 = time.time()
Pv = emb([paginas.get(str(i), "") for i in range(1, 59)])
dt = time.time() - t1
S = Q @ Pv.T
rank = {qid: (np.argsort(-S[i]) + 1).tolist() for i, qid in enumerate(sorted(perg))}
f_rank.write_text(json.dumps({
    "braco": "K", "passada": int(passada),
    "descricao": "nvidia/nemotron-3.5-parse (nuvem) -> qwen3-embedding:4b",
    "rank": rank, "bytes_indice": int(Pv.nbytes), "dim": int(Pv.shape[1]),
    "vetores_por_pagina": 1, "seg_consulta": round(carga, 2), "seg_indexacao": round(dt, 2),
    "extracao": {k: v for k, v in meta.items() if k != "chamadas"}}, ensure_ascii=False))
print(f"  braco K passada {passada}: indice {Pv.nbytes / 1024:.0f} KB, dim {Pv.shape[1]}, {dt:.0f}s")
