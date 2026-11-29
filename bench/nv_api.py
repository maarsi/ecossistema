"""Cliente dos endpoints de RECUPERACAO da NVIDIA (ai.api.nvidia.com), com ritmo, novas
tentativas e censura de credencial.

Por que um modulo novo e nao bin/llm.py: o llm.py fala /v1/chat/completions (formato OpenAI).
Parse e rerank vivem em ai.api.nvidia.com/v1/retrieval/..., com corpo multipart (parse) e com
corpo proprio query/passages (rerank). Nao e o mesmo caminho de codigo, e enfiar os dois no
chamar_nuvem mudaria a forma da chamada de quem nao pediu nada.

Regras aplicadas aqui, as da tarefa de 28/11/2026:
  - no minimo 2,0 s entre chamadas (limite gratuito de 40 pedidos/min);
  - 429: espera o Retry-After, ou 30 s, e repete (ate 4 vezes);
  - 503 e 504: repete 3 vezes com espera crescente (5, 15, 45 s) (504 incluido em 29/11/2026: houve
    22 respostas 504 na Parte C de 28/11, nenhuma repetida);
  - mensagens de espera vao para stderr, para nao corromper saida --json de quem chama;
  - 404 e 410: NAO repete, devolve o codigo para o chamador registrar e seguir;
  - nenhum texto de erro sai sem passar por llm._sem_credencial.
"""
import json
import sys
import time
from pathlib import Path

import requests

sys.path.insert(0, str(Path.home() / "ecossistema" / "bin"))
import llm  # noqa: E402  (fonte unica da leitura de credencial e da censura)

BASE = "https://ai.api.nvidia.com/v1/retrieval/nvidia"
URL_PARSE = f"{BASE}/nemotron-3.5-parse/parse"
URL_RERANK = f"{BASE}/nemotron-3.5-rerank-8b/reranking"
INTERVALO_S = 2.0
_ultima = [0.0]


def _ritmo():
    espera = INTERVALO_S - (time.monotonic() - _ultima[0])
    if espera > 0:
        time.sleep(espera)
    _ultima[0] = time.monotonic()


def _censura(texto):
    return llm._sem_credencial(texto)[:400]


def _tentar(fazer_pedido):
    """Devolve (status, corpo_ou_json, segundos, tentativas). Nunca levanta por HTTP."""
    esperas_503 = [5, 15, 45]
    n429 = 0
    tentativa = 0
    while True:
        tentativa += 1
        _ritmo()
        t0 = time.monotonic()
        try:
            r = fazer_pedido()
        except (requests.exceptions.Timeout, requests.exceptions.ConnectionError) as e:
            seg = time.monotonic() - t0
            if tentativa <= 3:
                time.sleep(5 * tentativa)
                continue
            return 0, f"{type(e).__name__}: {_censura(e)}", seg, tentativa
        seg = time.monotonic() - t0
        if r.status_code == 200:
            try:
                return 200, r.json(), seg, tentativa
            except ValueError:
                return 200, r.text[:400], seg, tentativa
        if r.status_code == 429 and n429 < 4:
            n429 += 1
            espera = float(r.headers.get("Retry-After") or 30)
            print(f"    HTTP 429, esperando {espera:.0f}s (tentativa {n429}/4)", file=sys.stderr, flush=True)
            time.sleep(espera)
            continue
        if r.status_code in (503, 504) and esperas_503:
            espera = esperas_503.pop(0)
            print(f"    HTTP {r.status_code}, esperando {espera}s", file=sys.stderr, flush=True)
            time.sleep(espera)
            continue
        return r.status_code, _censura(r.text), seg, tentativa


def _chave():
    return llm.chave_env("NVIDIA_API_KEY")


def rerank(consulta, passagens, timeout=180):
    """passagens: lista de str. Devolve (status, resposta, segundos, tentativas).
    Resposta em 200: {'rankings': [{'index': i, 'logit': x}, ...]}."""
    corpo = {"model": "nvidia/nemotron-3.5-rerank-8b",
             "query": {"text": consulta},
             "passages": [{"text": p} for p in passagens]}
    return _tentar(lambda: requests.post(
        URL_RERANK, timeout=timeout,
        headers={"Authorization": f"Bearer {_chave()}", "Content-Type": "application/json",
                 "Accept": "application/json"},
        json=corpo))


def parse(caminho_png, max_tokens=8192, timeout=300):
    """Uma imagem de pagina. Devolve (status, resposta, segundos, tentativas)."""
    dados = Path(caminho_png).read_bytes()
    opcoes = json.dumps({"decoding": {"max_output_tokens": max_tokens}})

    def pedido():
        return requests.post(
            URL_PARSE, timeout=timeout,
            headers={"Authorization": f"Bearer {_chave()}", "Accept": "application/json"},
            files={"document": (Path(caminho_png).name, dados, "image/png"),
                   "options": (None, opcoes, "application/json")})

    return _tentar(pedido)
