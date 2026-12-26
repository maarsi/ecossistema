#!/home/mateus/env_transporte/bin/python
"""Consulta a base de conhecimento do acervo 40 - REFERENCIAS (colecoes ref40_<subarea>, uma por
subarea, decisao de Mateus em 17/11/2026). Item 6 da fila de 21/11.
  consulta_acervo.py "<pergunta>" [--subarea a,b] [-k 6] [--filtro SQL] [--json] [--sem-rerank]
Sem --subarea, busca em TODAS as colecoes e une por similaridade: a pergunta e embutida UMA vez.
Le os k primeiros: versoes gemeas e trechos do mesmo documento disputam o topo (licao de 22/09),
por isso o resultado limita a 2 trechos por documento.
Desde 25/12/2026 a busca tem ETAPA FIXA de reordenamento LOCAL (Nemotron-3.5-Rerank-1B, via
bin/rerank_local.py) sobre 40 candidatos, antes do corte em k; nada sai da maquina. Fora da GPU ou
com erro, cai na ordem vetorial e AVISA na 2a linha da resposta. --sem-rerank desliga."""
import argparse, json, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent)); import indice as ix
ap = argparse.ArgumentParser(); ap.add_argument("pergunta"); ap.add_argument("--subarea", default="")
ap.add_argument("-k", type=int, default=6); ap.add_argument("--filtro"); ap.add_argument("--json", action="store_true")
ap.add_argument("--por-documento", type=int, default=2, help="maximo de trechos do mesmo arquivo")
ap.add_argument("--rerank-nuvem", action="store_true",
                help="reordena os 20 melhores com nemotron-3.5-rerank-8b (NVIDIA). ENVIA os trechos para fora")
ap.add_argument("--sem-rerank", action="store_true",
                help="desliga o reordenador LOCAL (etapa fixa); fica na ordem vetorial de similaridade")
a = ap.parse_args()
# REORDENADOR LOCAL, etapa fixa desde 25/12/2026 (ADENDO_02, decisao de Mateus): a busca vetorial
# junta N_CAND candidatos das colecoes e o Nemotron-3.5-Rerank-1B LOCAL reordena antes do corte em
# k. NADA SAI DA MAQUINA, ao contrario de --rerank-nuvem. Fora da GPU ou com erro, cai na ordem
# vetorial e AVISA no campo `rerank` de todo registro, nunca em silencio.
USAR_LOCAL = not a.sem_rerank and not a.rerank_nuvem
# --rerank-nuvem (29/11/2026, decisao de Mateus): so acervo PUBLICO. Este script so le colecoes ref40_*
# (acervo 40 - REFERENCIAS, literatura publicada), cuja lista de exclusao Mateus revisou em 22/11 (nenhuma
# exclusao). Medido em 28/11 no Anuario DER-PR: acerto@1 50,0 -> 57,1% e @5 75,0 -> 85,7%, 3 passadas,
# desvio zero, ~3,5 s a mais por consulta. CANDIDATO, desligado por padrao. Falha da nuvem -> ordem local.
# 40 candidatos para o reordenador local: o mesmo numero que o pesquisa_problema.py ja manda ao
# reordenador da NVIDIA (MAX_CANDIDATOS), para os dois caminhos verem conjuntos do mesmo tamanho.
# --rerank-nuvem segue com os 20 de 29/11/2026, intocado, para nao mudar o que ja foi medido la.
N_CAND = 40 if USAR_LOCAL else (20 if a.rerank_nuvem else a.k)
disp = sorted(p.name for p in ix.BASE.glob("ref40_*") if (p / "trechos.lance").exists())
alvo = [f"ref40_{s.strip()}" for s in a.subarea.split(",") if s.strip()] or disp
falta = [c for c in alvo if c not in disp]
if falta: sys.exit(f"ERRO: colecao inexistente {falta}. Disponiveis: {', '.join(d[6:] for d in disp) or 'nenhuma ainda'}")
if not alvo: sys.exit("ERRO: nenhuma colecao ref40_* indexada ainda.")
v = ix.embed([a.pergunta])[0]
res = []
for c in alvo:
    t = ix.abrir(c).open_table("trechos").search(v, vector_column_name="vetor")
    try: t = t.distance_type("cosine")
    except AttributeError: t = t.metric("cosine")
    if a.filtro: t = t.where(a.filtro, prefilter=True)
    for r in t.limit(N_CAND * 3).to_list():
        r.pop("vetor", None); r["colecao"] = c[6:]; r["similaridade"] = round(1 - r.pop("_distance"), 4); res.append(r)
res.sort(key=lambda r: -r["similaridade"]); vistos, out, paginas = {}, [], set()
for r in res:
    # uma linha por PAGINA: dois trechos da mesma pagina, ou a mesma obra em dois arquivos (copia provavel,
    # nao exata, que o indice nao pulou), ocupavam duas vagas do top-k com a mesma referencia (medido 22/11).
    chave_pag = ((r.get("titulo") or r["arquivo"]).strip().lower(), r["pagina"])
    if chave_pag in paginas: continue
    if vistos.get(r["arquivo"], 0) < a.por_documento:
        vistos[r["arquivo"]] = vistos.get(r["arquivo"], 0) + 1; out.append(r); paginas.add(chave_pag)
    if len(out) == N_CAND: break
if a.rerank_nuvem and out:
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "bench")); import nv_api
    st, resp, seg, tent = nv_api.rerank(a.pergunta, [r["trecho"] for r in out])
    if st == 200 and isinstance(resp, dict) and resp.get("rankings"):
        ordem = [(x["index"], x["logit"]) for x in resp["rankings"]]
        for i, lg in ordem: out[i]["logit_rerank"] = round(lg, 4)
        out = [out[i] for i, _ in sorted(ordem, key=lambda z: -z[1])]
        lg = [x for _, x in ordem]; amp = max(lg) - min(lg)
        # 29/11: a amplitude vai na RESPOSTA (o stderr se perde na ponte MCP). Nas falhas medidas ela
        # ficou abaixo de ~1,0, mas NAO e limiar de decisao: o maior ganho da suite teve 0,90.
        aviso = (f"[rerank-nuvem] APLICADO: {len(ordem)} trechos reordenados em {seg:.1f} s; amplitude dos "
                 f"logits {amp:.2f}" + (" (BAIXA: ordem pouco discriminada, conferir os trechos)" if amp < 1.0 else ""))
    else:
        # 422 = filtro de conteudo da NVIDIA (um trecho reprovado derruba o lote; ex.: pagina de
        # referencias do McFadden em 29/11). 4xx nao se repete.
        aviso = (f"[rerank-nuvem] NAO APLICADO (HTTP {st}"
                 + (", filtro de conteudo da NVIDIA" if st == 422 else "") + "): resultado na ORDEM LOCAL")
    for r in out: r["rerank"] = aviso
if USAR_LOCAL and out:
    sys.path.insert(0, str(Path(__file__).resolve().parent)); import rerank_local
    out, info_rr = rerank_local.reordenar(a.pergunta, out)
    rerank_local.anotar(out, info_rr)
elif a.sem_rerank:
    for r in out: r["rerank"] = "[rerank-local] NAO APLICADO (--sem-rerank): ORDEM VETORIAL"
out = out[:a.k]
if a.json:
    print(json.dumps(out, ensure_ascii=False, default=str)); sys.exit()
print(f"{len(alvo)} colecoes consultadas, {len(out)} trechos")
if out and out[0].get("rerank"): print(out[0]["rerank"])
print()
for i, r in enumerate(out, 1):
    pg = f", p. {r['pagina']}" if r["pagina"] > 0 else ""; ano = f" ({r['ano']})" if r.get("ano") else ""
    vc = f". {r['veiculo']}" if r.get("veiculo") else ""
    print(f"[{i}] {r['similaridade']:.3f} [{r['colecao']} | {r.get('natureza') or '?'}] {r.get('titulo') or r['arquivo']}{ano}{vc}{pg}")
    print(f"    arquivo: {r['arquivo']}\n    {r['trecho'][:400].replace(chr(10), ' ')}\n")
