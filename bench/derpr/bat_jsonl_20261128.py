"""Gera bench/resultados/20261128_nvidia_A.jsonl: uma linha por braco, passada e pergunta.

Formato combinado para a entrega de 28/11/2026: cada linha tem o modelo, a identidade dos pesos
(digest do Ollama para o embedder local, id do endpoint para o de nuvem), a pergunta, a pagina do
gabarito, a posicao em que o braco colocou essa pagina, e a latencia da chamada de nuvem do item
quando houver.
"""
import json
import pathlib

import requests

B = pathlib.Path.home() / "ecossistema/bench"
a4 = json.loads((B / "suites/recuperacao_anuario_derpr_ADENDO_04.json").read_text())
gab = {r["id"]: r["gabarito_pagina"] for r in a4["respostas"] if r["gabarito_pagina"] is not None}

# digest do embedder local, que e o mesmo nos bracos A, B, G, J e K
digest = "desconhecido"
try:
    for m in requests.get("http://localhost:11434/api/tags", timeout=20).json().get("models", []):
        if "qwen3-embedding:4b" in (m.get("name"), m.get("model")):
            digest = (m.get("digest") or "")[:12]
except Exception:
    pass

PESOS = {
    "B": {"extrator": "Docling com OCR interno (local)",
          "reordenador": None, "embedder": f"qwen3-embedding:4b digest {digest}"},
    "D": {"extrator": "nvidia/llama-nemotron-embed-vl-1b-v2 (local, imagem de pagina)",
          "reordenador": None, "embedder": "proprio (bi-encoder denso)"},
    "E": {"extrator": "nvidia/llama-nemotron-embed-vl-1b-v2 (local, imagem de pagina)",
          "reordenador": "nvidia/llama-nemotron-rerank-vl-1b-v2 (local, top-10)",
          "embedder": "proprio (bi-encoder denso)"},
    "G": {"extrator": "nvidia/Nemotron-3.5-Parse (pesos locais do Hugging Face)",
          "reordenador": None, "embedder": f"qwen3-embedding:4b digest {digest}"},
    "J": {"extrator": "Docling com OCR interno (local)",
          "reordenador": "nvidia/nemotron-3.5-rerank-8b (nuvem, top-20)",
          "embedder": f"qwen3-embedding:4b digest {digest}"},
    "K": {"extrator": "nvidia/nemotron-3.5-parse (nuvem)",
          "reordenador": None, "embedder": f"qwen3-embedding:4b digest {digest}"},
}
alvo = B / "resultados/20261128_nvidia_A.jsonl"
n = 0
with alvo.open("w", encoding="utf-8") as fh:
    for br in ("B", "D", "E", "G", "J", "K"):
        for p in (1, 2, 3):
            f = B / f"derpr/rank/{br}_p{p}.json"
            if not f.exists():
                continue
            d = json.loads(f.read_text())
            lat = {c["pergunta"]: c for c in d.get("chamadas", [])}
            ext = d.get("extracao", {})
            for q in sorted(gab):
                pos = d["rank"][q].index(gab[q]) + 1 if gab[q] in d["rank"][q] else None
                linha = {"parte": "A", "suite": "recuperacao_anuario_derpr", "braco": br,
                         "passada": p, "pergunta": q, "gabarito_pagina": gab[q],
                         "posicao": pos, "acerto1": pos == 1, "acerto5": pos is not None and pos <= 5,
                         **PESOS[br]}
                if q in lat:
                    linha.update({"http": lat[q]["http"], "seg_rerank": lat[q]["seg"],
                                  "prompt_tokens": lat[q].get("prompt_tokens")})
                if ext:
                    linha["seg_extracao_por_pagina_mediana"] = ext.get("seg_por_pagina_mediana")
                    linha["paginas_com_falha_http"] = ext.get("paginas_com_falha_http")
                fh.write(json.dumps(linha, ensure_ascii=False) + "\n")
                n += 1
print(f"  {alvo}: {n} linhas")
