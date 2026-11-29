"""Pontuador da rodada de 28/11/2026 (bracos J e K), com PROVA DO INSTRUMENTO antes de qualquer
numero novo: as metricas dos seis bracos do ADENDO_07 tem de sair exatamente iguais as publicadas.

Nao substitui bat_pontuar.py e nao escreve no arquivo dele. Mesma funcao de metricas, mesmo
gabarito (ADENDO_04, 28 perguntas pontuaveis), mesma granularidade de pagina.
"""
import difflib
import hashlib
import json
import pathlib
import statistics as st
import sys

B = pathlib.Path.home() / "ecossistema/bench"


def metricas(rank, gab):
    pos = []
    for q, pg in gab.items():
        if q not in rank:
            continue
        r = rank[q]
        pos.append(r.index(pg) + 1 if pg in r else len(r) + 1)
    n = len(pos)
    return {"n": n, "acerto1": sum(p == 1 for p in pos) / n, "acerto5": sum(p <= 5 for p in pos) / n,
            "pos_mediana": st.median(pos), "pos_media": round(sum(pos) / n, 2)}


# ---- autoteste do pontuador (as mesmas 4 assercoes de bat_pontuar.py)
g = {"Q1": 3, "Q2": 7}
assert metricas({"Q1": [3, 1, 2], "Q2": [7, 1, 2]}, g)["acerto1"] == 1.0
assert metricas({"Q1": [1, 2, 3], "Q2": [1, 2, 7]}, g)["acerto1"] == 0.0
assert metricas({"Q1": [1, 2, 3], "Q2": [1, 2, 7]}, g)["acerto5"] == 1.0
assert metricas({"Q1": [1, 2, 3], "Q2": [1, 2, 7]}, g)["pos_mediana"] == 3
print("  autoteste do pontuador: PASSOU (4 assercoes)")

a4 = json.loads((B / "suites/recuperacao_anuario_derpr_ADENDO_04.json").read_text())
gab = {r["id"]: r["gabarito_pagina"] for r in a4["respostas"] if r["gabarito_pagina"] is not None}
ausentes = [r["id"] for r in a4["respostas"] if r["gabarito_pagina"] is None]
assert len(gab) == 28, f"esperava 28 pontuaveis, achei {len(gab)}"
print(f"  gabarito: {len(gab)} pontuaveis, ausentes {', '.join(ausentes)}")

NOMES = {"A": "Docling sem OCR", "B": "Docling com OCR", "C": "ColQwen2.5 (interacao tardia)",
         "D": "nemotron embed-vl (denso)", "E": "D + reordenador VL (local)",
         "G": "Nemotron-3.5-Parse (pesos locais)", "H": "nemotron-ocr-v2 (ingles)",
         "I": "OCRmyPDF por+eng -> PyMuPDF",
         "J": "B + rerank-8b da nuvem (top-20)", "K": "nemotron-3.5-parse da nuvem"}


def avaliar(br):
    passadas = []
    for p in (1, 2, 3):
        f = B / f"derpr/rank/{br}_p{p}.json"
        if f.exists():
            passadas.append(json.loads(f.read_text()))
    if not passadas:
        return {"status": "NAO EXECUTADO"}
    ms = [metricas(x["rank"], gab) for x in passadas]
    iguais = len({json.dumps(x["rank"], sort_keys=True) for x in passadas}) == 1
    return {"status": "OK", "nome": NOMES[br], "passadas": len(ms),
            "acerto1": round(100 * st.mean(m["acerto1"] for m in ms), 1),
            "acerto5": round(100 * st.mean(m["acerto5"] for m in ms), 1),
            "acerto1_desvio": round(100 * (st.stdev([m["acerto1"] for m in ms]) if len(ms) > 1 else 0), 1),
            "acerto5_desvio": round(100 * (st.stdev([m["acerto5"] for m in ms]) if len(ms) > 1 else 0), 1),
            "acerto1_por_passada": [round(100 * m["acerto1"], 1) for m in ms],
            "acerto5_por_passada": [round(100 * m["acerto5"], 1) for m in ms],
            "pos_mediana": st.median([m["pos_mediana"] for m in ms]),
            "pos_media": round(st.mean(m["pos_media"] for m in ms), 2),
            "rankings_identicos_entre_passadas": iguais}


# ---- PROVA DO INSTRUMENTO: reproduzir o ADENDO_07
a7 = json.loads((B / "suites/recuperacao_anuario_derpr_ADENDO_07.json").read_text())["resultado"]
divergencias = []
for br, pub in a7.items():
    v = avaliar(br)
    for campo in ("acerto1", "acerto5", "pos_media"):
        if abs(v[campo] - pub[campo]) > 1e-9:
            divergencias.append(f"{br}.{campo}: pontuador {v[campo]} contra ADENDO_07 {pub[campo]}")
if divergencias:
    print("  PROVA DO INSTRUMENTO FALHOU:")
    for d in divergencias:
        print("   ", d)
    sys.exit("rodada invalida: o pontuador nao reproduz o ADENDO_07")
print(f"  prova do instrumento: os {len(a7)} bracos do ADENDO_07 reproduzidos exatamente "
      "(acerto@1, acerto@5 e posicao media)")

# ---- bracos desta rodada e as referencias
res = {br: avaliar(br) for br in ("A", "B", "C", "D", "E", "G", "H", "I", "J", "K")}

# ---- K contra G: o MESMO modelo, nuvem contra pesos locais
comp = {}
try:
    kt = json.loads((B / "derpr/textos/K_p1.json").read_text())["paginas"]
    gt = json.loads((B / "derpr/textos/G_p1.json").read_text())
    def limpa(s):
        return (s.replace("</s><s><predict_bbox><predict_classes><output_markdown>"
                          "<predict_text_in_pic>", "").replace("</s>", "").strip())
    razoes = []
    for i in range(1, 59):
        a, b = limpa(gt[str(i)]), kt[str(i)]["content"].strip()
        razoes.append(difflib.SequenceMatcher(None, a, b).ratio())
    iguais_k = [hashlib.sha256(json.dumps(
        json.loads((B / f"derpr/textos/K_p{p}.json").read_text())["paginas"],
        sort_keys=True, ensure_ascii=False).encode()).hexdigest() for p in (1, 2, 3)]
    comp = {"similaridade_texto_K_contra_G_por_pagina": {
                "mediana": round(st.median(razoes), 4), "min": round(min(razoes), 4),
                "max": round(max(razoes), 4),
                "paginas_identicas": sum(r == 1.0 for r in razoes)},
            "extracao_K_deterministica_entre_3_passadas": len(set(iguais_k)) == 1,
            "chars_totais_G": sum(len(limpa(gt[str(i)])) for i in range(1, 59)),
            "chars_totais_K": sum(len(kt[str(i)]["content"].strip()) for i in range(1, 59))}
except Exception as e:
    comp = {"erro": f"{type(e).__name__}: {e}"}

# ---- criterios declarados no pre-registro de 28/11
EMPATE = 100 / len(gab)   # 1 pergunta = 3,57 pontos percentuais
vJ, vB, vK = res["J"], res["B"], res["K"]
veredito_J = {
    "criterio": "J supera B no acerto@5 E nao perde para B no acerto@1 (media de 3 passadas); "
                "diferenca de 1 pergunta (3,6 pontos) e empate tecnico e empate nao e vitoria",
    "delta_acerto5": round(vJ["acerto5"] - vB["acerto5"], 1),
    "delta_acerto1": round(vJ["acerto1"] - vB["acerto1"], 1),
    "supera_no_5": vJ["acerto5"] - vB["acerto5"] > EMPATE,
    "nao_perde_no_1": vB["acerto1"] - vJ["acerto1"] <= EMPATE,
}
veredito_J["atendido"] = veredito_J["supera_no_5"] and veredito_J["nao_perde_no_1"]
veredito_K = {
    "criterio": "K supera B no acerto@5 por mais que o empate tecnico (mais de 3,6 pontos)",
    "delta_acerto5": round(vK["acerto5"] - vB["acerto5"], 1),
    "delta_acerto1": round(vK["acerto1"] - vB["acerto1"], 1),
    "atendido": vK["acerto5"] - vB["acerto5"] > EMPATE,
    "contra_G_mesmo_modelo_local": {"delta_acerto1": round(vK["acerto1"] - res["G"]["acerto1"], 1),
                                    "delta_acerto5": round(vK["acerto5"] - res["G"]["acerto5"], 1)},
}

saida = {"gerado_em": __import__("datetime").datetime.now().astimezone().isoformat(timespec="seconds"),
         "corpus_sha256": "c19be5398997a7ae18117ac9cdd48ee866757a293652e5f4b26f7e689368649c",
         "gabarito_sha256": hashlib.sha256(
             (B / "suites/recuperacao_anuario_derpr_ADENDO_04.json").read_bytes()).hexdigest(),
         "perguntas_pontuaveis": len(gab), "ausentes": ausentes,
         "empate_tecnico_pontos": round(EMPATE, 2),
         "prova_do_instrumento": f"os {len(a7)} bracos do ADENDO_07 reproduzidos exatamente",
         "bracos": res, "K_contra_G": comp,
         "veredito_J": veredito_J, "veredito_K": veredito_K}
alvo = B / "derpr/resultados/resultado_20261128.json"
alvo.write_text(json.dumps(saida, ensure_ascii=False, indent=1))

print(f"\n  {'br':<4}{'ferramenta':<34}{'@1':>7}{'@5':>7}{'dp@1':>6}{'dp@5':>6}{'pos.med':>9}{'ident':>7}")
print("  " + "-" * 80)
for br in ("A", "B", "C", "D", "E", "G", "H", "I", "J", "K"):
    v = res[br]
    if v.get("status") != "OK":
        print(f"  {br:<4}{'NAO EXECUTADO':<34}")
        continue
    print(f"  {br:<4}{v['nome']:<34}{v['acerto1']:>6.1f}%{v['acerto5']:>6.1f}%"
          f"{v['acerto1_desvio']:>6.1f}{v['acerto5_desvio']:>6.1f}{v['pos_media']:>9.2f}"
          f"{'sim' if v['rankings_identicos_entre_passadas'] else 'nao':>7}")
print(f"\n  empate tecnico = 1 pergunta = {EMPATE:.2f} pontos percentuais")
print(f"  veredito J: {'ATENDIDO' if veredito_J['atendido'] else 'NAO ATENDIDO'} "
      f"(@5 {veredito_J['delta_acerto5']:+.1f}, @1 {veredito_J['delta_acerto1']:+.1f} contra B)")
print(f"  veredito K: {'ATENDIDO' if veredito_K['atendido'] else 'NAO ATENDIDO'} "
      f"(@5 {veredito_K['delta_acerto5']:+.1f}, @1 {veredito_K['delta_acerto1']:+.1f} contra B; "
      f"contra G local @1 {veredito_K['contra_G_mesmo_modelo_local']['delta_acerto1']:+.1f}, "
      f"@5 {veredito_K['contra_G_mesmo_modelo_local']['delta_acerto5']:+.1f})")
print(f"  K contra G (mesmo modelo, nuvem x local): {json.dumps(comp, ensure_ascii=False)}")
print("  gravado em", alvo)
