#!/home/mateus/env_transporte/bin/python
# -*- coding: utf-8 -*-
"""inventario.py - levanta o estado real da workstation e grava config/registro.json.
  inventario.py            atualiza o registro e imprime o resumo
  inventario.py --resumo   so imprime o resumo do ultimo registro (rapido, para inicio de tarefa)
Rodar sempre depois de instalar ou remover modelo, pacote ou servico, e fazer commit.
"""
import json, shlex, shutil, subprocess, sys, time
from pathlib import Path
import requests

RAIZ = Path(__file__).resolve().parent.parent
REG = RAIZ / "config" / "registro.json"
HOME = Path.home()
PACOTES = ["duckdb", "geopandas", "pyogrio", "shapely", "pyproj", "osmnx", "networkx", "biogeme", "ortools",
           "scipy", "statsmodels", "pymc", "docling", "torch", "openai", "pandas", "polars", "r5py", "gtfs-kit",
           "partridge", "aequilibrae", "xlogit", "fastmcp", "cudf", "cuml", "cuopt",
           "cudf-cu12", "cudf-cu13", "cuml-cu12", "cuml-cu13", "cugraph-cu12", "cugraph-cu13",
           "cuopt-cu12", "cuopt-cu13", "cuopt-server-cu12", "cuopt-server-cu13"]
SERVICOS = ["ollama", "docker", "postgresql@18-main", "tailscaled"]


def sh(c, t=30):
    try:
        return subprocess.run(c, shell=True, capture_output=True, text=True, timeout=t).stdout.strip()
    except Exception:
        return ""


def pacotes(py):
    code = ("import importlib.metadata as m,json,sys\no={}\nfor p in sys.argv[1:]:\n"
            "    try: o[p]=m.version(p)\n    except Exception: pass\nprint(json.dumps(o))")
    try:
        return json.loads(sh(f"{py} -c {shlex.quote(code)} {' '.join(PACOTES)}", 90) or "{}")
    except Exception:
        return {}


# Campos por placa. A consulta era de uma linha so e usava split(", ") no resultado inteiro:
# com a SEGUNDA RTX 5060 Ti instalada em 05/12/2026 o nvidia-smi passou a devolver DUAS linhas,
# o split deu 6 campos em vez de 3, o `if len(g) == 3` reprovou e o registro gravava "gpu": {}
# em silencio, caindo no padrao de 16000 MiB para decidir se o modelo cabe. Ou seja: o inventario
# nao errava o numero, ele perdia a GPU inteira e nao avisava. Agora le LINHA POR LINHA.
# `pcie.link.width` entra porque as duas placas nao sao equivalentes: a do encaixe 1 fala x8 com o
# processador e a do encaixe 2 fala x4 pelo chipset, e isso e metade da explicacao de qualquer
# assimetria de tempo de carga entre elas.
CAMPOS_GPU = ("index,name,pci.bus_id,memory.total,memory.used,power.limit,persistence_mode,"
              "pcie.link.width.current,pcie.link.width.max,driver_version")


def _int(v):
    try:
        return int(float(v))
    except Exception:
        return None


def gpus():
    saida = sh(f"nvidia-smi --query-gpu={CAMPOS_GPU} --format=csv,noheader,nounits")
    out = []
    for linha in saida.splitlines():
        c = [x.strip() for x in linha.split(", ")]
        if len(c) != 10:
            continue
        out.append({"indice": _int(c[0]), "nome": c[1], "pci": c[2], "vram_mib": _int(c[3]),
                    "usada_mib": _int(c[4]), "limite_w": _int(c[5]), "persistencia": c[6],
                    "pcie_largura": f"x{c[7]} (maximo x{c[8]})", "driver": c[9]})
    return out


def coletar():
    reg = {"gerado_em": time.strftime("%Y-%m-%d %H:%M")}
    reg["gpus"] = gs = gpus()
    # "gpu" continua existindo e e o AGREGADO das placas, porque e o agregado que decide se um
    # modelo cabe: o Ollama 0.40.19 reparte sozinho um modelo entre as placas (medido em 05/12/2026
    # com o qwen3:30b-a3b, 10,4 + 9,5 GB). Quem precisa de placa a placa le "gpus".
    nomes = sorted({g["nome"] for g in gs})
    reg["gpu"] = {"nome": " + ".join(f"{sum(1 for g in gs if g['nome'] == n)}x {n}" for n in nomes),
                  "placas": len(gs),
                  "vram_mib": sum(g["vram_mib"] or 0 for g in gs),
                  "usada_mib": sum(g["usada_mib"] or 0 for g in gs)} if gs else {}
    vram_gb = (reg["gpu"].get("vram_mib") or 16000) / 1024
    maior_gb = (max((g["vram_mib"] or 0) for g in gs) / 1024) if gs else 16000 / 1024
    modelos = []
    try:
        for m in requests.get("http://localhost:11434/api/tags", timeout=10).json().get("models", []):
            gb = m["size"] / 1024**3
            params = requests.post("http://localhost:11434/api/show", json={"model": m["name"]}, timeout=10).json().get("parameters", "")
            ctx = next((l.split()[-1] for l in params.splitlines() if l.startswith("num_ctx")), None)
            # Duas perguntas diferentes, e so a primeira existia quando havia uma placa: cabe
            # SOMANDO as placas (o Ollama reparte) e cabe em UMA placa (o que decide se da para
            # rodar dois papeis ao mesmo tempo, um em cada placa, sem repartir nenhum dos dois).
            modelos.append({"nome": m["name"], "gb": round(gb, 1), "cabe_vram": gb < vram_gb * 0.92,
                            "cabe_em_uma_placa": gb < maior_gb * 0.92, "num_ctx": ctx})
    except Exception as e:
        modelos = [{"erro": f"Ollama inacessivel: {type(e).__name__}"}]
    reg["ollama"] = modelos
    amb = {}
    # /mnt/nvme_lexar/envs guarda o ambiente do cuOpt 26.10, que nao cabia com
    # folga na particao do /home. Sem esta linha o inventario nao enxergava o
    # ambiente usado pela bateria CVRP nem o servidor MCP que o chama
    # (pendencia registrada em 20/10/2026, fechada em 21/10/2026).
    _ambientes = (list(HOME.glob("env_*")) + [HOME / "venv", HOME / "TransportMCP" / ".venv"]
                  + list(Path("/mnt/nvme_lexar/envs").glob("*")))
    for d in sorted(_ambientes):
        py = d / "bin" / "python"
        if py.exists():
            amb[str(d).replace(str(HOME), "~")] = {"python": sh(f"{py} -V").replace("Python ", ""), "pacotes": pacotes(py)}
    reg["ambientes"] = amb
    reg["servicos"] = {s: sh(f"systemctl is-active {s}") for s in SERVICOS}
    reg["docker"] = [l for l in sh("docker ps --format '{{.Names}}'").splitlines() if l]
    reg["discos_livres_gb"] = {p: round(shutil.disk_usage(p).free / 1024**3) for p in
                               ["/mnt/nvme_lexar", "/media/mateus/DADOS_01", "/"] if Path(p).exists()}
    reg["papeis"] = json.loads((RAIZ / "config" / "papeis.json").read_text(encoding="utf-8"))
    return reg


def resumo(reg):
    L = [f"=== REGISTRO DO ECOSSISTEMA ({reg['gerado_em']}) ==="]
    g = reg.get("gpu", {})
    L.append(f"GPU: {g.get('nome')} | VRAM somada {g.get('vram_mib')} MiB, em uso {g.get('usada_mib')} MiB")
    for x in reg.get("gpus", []):
        L.append(f"  placa {x['indice']} {x['pci']} {x['nome']}: VRAM {x['vram_mib']} MiB, em uso "
                 f"{x['usada_mib']} MiB, limite {x['limite_w']} W, {x['pcie_largura']}, "
                 f"persistencia {x['persistencia']}, driver {x['driver']}")
    L.append("PAPEIS (usar via bin/llm.py --papel <nome>):")
    for n, c in reg["papeis"].items():
        L.append(f"  {n:20} {c['onde']:6} {c['modelo']}")
    ms = reg["ollama"]
    def _marca(m):
        if not m.get("cabe_vram", True):
            return " [NAO CABE NA VRAM]"
        # Com duas placas existe o caso intermediario: cabe somando, nao cabe em uma. O Ollama
        # reparte e roda inteiro na VRAM, mas as duas placas ficam ocupadas pelo mesmo modelo.
        if "cabe_em_uma_placa" in m and not m["cabe_em_uma_placa"]:
            return " [SO REPARTIDO NAS DUAS PLACAS]"
        return ""

    L.append(f"OLLAMA ({len(ms)} modelos): " + ", ".join(m.get("nome", "?") + _marca(m) for m in ms))
    for a, v in reg["ambientes"].items():
        p = v["pacotes"]
        L.append(f"AMBIENTE {a} (py {v['python']}): " + (", ".join(f"{k} {x}" for k, x in p.items()) or "nenhum pacote-chave"))
    L.append("SERVICOS: " + " | ".join(f"{k} {v}" for k, v in reg["servicos"].items()))
    L.append("DOCKER: " + (", ".join(reg["docker"]) or "nenhum"))
    L.append("DISCO LIVRE (GB): " + " | ".join(f"{k} {v}" for k, v in reg["discos_livres_gb"].items()))
    return "\n".join(L)


if __name__ == "__main__":
    if "--resumo" in sys.argv and REG.exists():
        print(resumo(json.loads(REG.read_text(encoding="utf-8"))))
    else:
        reg = coletar()
        REG.write_text(json.dumps(reg, indent=2, ensure_ascii=False), encoding="utf-8")
        print(resumo(reg))
