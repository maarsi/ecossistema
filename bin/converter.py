#!/home/mateus/env_transporte/bin/python
# -*- coding: utf-8 -*-
"""converter.py - converte PDF, DOCX, PPTX, XLSX e HTML em Markdown via Docling, com cache por hash.

Receita herdada do lote validado da Linha 20:
  - PDF com texto: Docling sem OCR proprio, TableFormer ACCURATE com cell matching, GPU.
  - PDF digitalizado (--ocr): OCRmyPDF (por, 300 DPI, rotacao limiar 2, deskew) e depois Docling.
Saida com marcadores <!-- pagina N: inicio/fim --> para rastrear a pagina de origem de cada informacao.

  converter.py arquivo.pdf [--ocr] [--forcar] [--saida arquivo.md]
"""
import argparse, hashlib, json, shutil, subprocess, sys, time
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
CACHE = RAIZ / "cache" / "docling"
VERSAO_FORMATO = "v2"  # v2: marcadores de inicio e fim de pagina (v1 gerava citacao deslocada em uma pagina)
FORMATOS = {".pdf", ".docx", ".pptx", ".xlsx", ".html", ".htm"}
MIN_CHARS_PAGINA = 200  # abaixo disso, o PDF provavelmente e imagem sem camada de texto
# por+eng desde 21/11/2026: o acervo e 73% em ingles (1.422 en contra 374 pt no catalogo) e o
# tesseract so com "por" degrada palavra inglesa. Arquivos convertidos antes seguem no cache com o
# metodo antigo registrado no cabecalho do .md, e nada e refeito por causa desta mudanca.
OCR_IDIOMAS = "por+eng"
OCR_CMD = ["ocrmypdf", "-l", OCR_IDIOMAS, "--oversample", "300", "--rotate-pages", "--rotate-pages-threshold", "2",
           "--deskew", "--jobs", "6", "--output-type", "pdf"]


def _hash(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for bloco in iter(lambda: f.read(1 << 20), b""):
            h.update(bloco)
    return h.hexdigest()[:24]


def _conversor():
    from docling.datamodel.base_models import InputFormat
    from docling.datamodel.pipeline_options import (PdfPipelineOptions, TableFormerMode,
                                                    AcceleratorOptions, AcceleratorDevice)
    from docling.document_converter import DocumentConverter, PdfFormatOption
    o = PdfPipelineOptions()
    o.do_ocr = False
    o.do_table_structure = True
    o.table_structure_options.mode = TableFormerMode.ACCURATE
    o.table_structure_options.do_cell_matching = True
    o.accelerator_options = AcceleratorOptions(num_threads=8, device=AcceleratorDevice.CUDA)
    return DocumentConverter(format_options={InputFormat.PDF: PdfFormatOption(pipeline_options=o)})


def _chars_por_pagina(pdf):
    """Caracteres que o PDF entrega por pagina. Usado para detectar OCR que saiu vazio."""
    try:
        import pymupdf
        with pymupdf.open(pdf) as d:
            n = d.page_count
            return (sum(len(d[i].get_text().strip()) for i in range(n)) / n) if n else 0.0
    except Exception:
        return 0.0


def _ocr_via_imagem(pdf, destino, dpi=300):
    """OCR pela via da IMAGEM, para a pagina que o OCRmyPDF nao consegue rasterizar sozinho.

    07/12/2026. O 'dr08.pdf' do DER-SP e uma prancha de 1 pagina com 2.410 x 2.551 pt e 42.780
    operacoes de desenho vetorial. O OCRmyPDF falha com codigo 15:
        PIL.Image.DecompressionBombError: Image size (4067853048 pixels) exceeds limit
    Medido: o numero de pixels e IDENTICO com --oversample 300, 150, 100 e 72, isto e, NAO vem do
    --oversample. Nao vem tampouco da imagem embutida, que tem so 1754 x 1240 px (2,2 megapixel).
    Vem da rasterizacao do vetor pelo caminho interno do OCRmyPDF. (No notebook, com OCRmyPDF
    17.14.1, a mesma falha aparece uma camada antes, no pypdfium2: "Failed to fill bitmap
    rectangle". Mesma causa, mensagem de outra biblioteca.)

    A saida: rasterizar a pagina AQUI, com pymupdf, e entregar IMAGEM ao OCRmyPDF, caminho em que
    ele nao precisa rasterizar vetor nenhum. Medido no dr08: 9.823 caracteres em 77 s, contra zero
    e codigo 15. O texto e legivel e pertinente (quilometragem e numeracao de rodovias SP).
    O --oversample sai porque nao se aplica a entrada de imagem; a resolucao vai em --image-dpi.
    """
    import pymupdf
    opcoes = [a for a in OCR_CMD if a not in ("--oversample", "300")]
    with pymupdf.open(pdf) as d, pymupdf.open() as saida:
        for pg in d:
            pm = pg.get_pixmap(dpi=dpi)
            nova = saida.new_page(width=pg.rect.width, height=pg.rect.height)
            nova.insert_image(nova.rect, pixmap=pm)
        raster = Path(str(destino) + ".raster.pdf")
        saida.save(str(raster))
    try:
        r = subprocess.run(opcoes + ["--force-ocr", "--image-dpi", str(dpi),
                                     str(raster), str(destino)], capture_output=True, text=True)
        if r.returncode != 0:
            raise RuntimeError(f"OCR pela via da imagem falhou (codigo {r.returncode}): "
                               f"{r.stderr.strip()[-300:]}")
    finally:
        raster.unlink(missing_ok=True)
    return destino


def _ocr(pdf, destino):
    """Acrescenta camada de texto por OCR. Tres correcoes de 07/12/2026, cada uma com medicao.

    (a) CODIGO 2, Tagged PDF. O OCRmyPDF recusa PDF marcado e aponta ele mesmo o remedio
        ("--force-ocr ... override this error"). O codigo antigo so tentava --force-ocr no
        codigo 6, e levantava excecao no 2: deixava passar um remedio que existe. Medido no
        'Applications Guide.pdf' do HCM 2010: codigo 2 sem --force-ocr, codigo 0 com ele.
        Ja havia aparecido no lote de 22/11/2026, remendado fora do converter.py.
    (b) O --force-ocr PODE DEVOLVER MENOS TEXTO. Ele recomeca a pagina do zero e descarta a
        camada que houvesse. Em pagina quase branca isso e perda: no mesmo documento, 120
        caracteres por pagina no original viraram 46 com OCRmyPDF 16.13.0 (Ubuntu) e ZERO com
        17.14.1 (notebooks de lote). Por isso a saida forcada vai para um arquivo ao lado e so
        substitui a anterior quando tem MAIS texto.
    (c) GUARDA FINAL contra o proprio OCR: se, no fim, a saida tem menos texto por pagina que o
        ORIGINAL, o original e que vai para o destino. O objetivo e ter a melhor versao com
        texto, e ninguem pediu para trocar texto por nada.
    """
    if not shutil.which("ocrmypdf"):
        raise RuntimeError("ocrmypdf nao instalado; necessario para --ocr")
    destino = Path(destino)
    r = subprocess.run(OCR_CMD + [str(pdf), str(destino)], capture_output=True, text=True)
    forcado = False
    if r.returncode in (2, 6):   # 6: pagina ja tinha texto. 2: Tagged PDF. Remedio: --force-ocr
        r = subprocess.run(OCR_CMD + ["--force-ocr", str(pdf), str(destino)],
                           capture_output=True, text=True)
        forcado = True
    if r.returncode == 15 and "pixels" in (r.stderr or "") + (r.stdout or ""):
        # pagina grande demais para o OCRmyPDF rasterizar: tenta pela via da imagem.
        # A condicao exige a palavra "pixels" na mensagem para nao transformar TODO codigo 15 em
        # segunda tentativa: codigo 15 e o erro generico e cobre causas que a imagem nao resolve
        # (a cota de /tmp estourada nos notebooks em 22/11/2026, por exemplo).
        return _ocr_via_imagem(pdf, destino)
    if r.returncode != 0:
        raise RuntimeError(f"OCRmyPDF falhou (codigo {r.returncode}): {r.stderr.strip()[-300:]}")
    # 06/12/2026: PDF de desenho (conteudo vetorial, sem imagem) faz o OCRmyPDF PULAR a pagina e
    # sair com codigo 0 e ZERO texto ("page has no images - skipping all processing on this page").
    # Eram 23 dos 106 documentos do acervo que aguardavam OCR, todos projetos padrao do DER-SP.
    # Medido em 06/12: a mesma pagina com --force-ocr devolve 4.920 caracteres.
    if not forcado and _chars_por_pagina(destino) < MIN_CHARS_PAGINA:
        antes = _chars_por_pagina(destino)
        tentativa = destino.with_name(destino.name + ".forcado.pdf")
        r = subprocess.run(OCR_CMD + ["--force-ocr", str(pdf), str(tentativa)],
                           capture_output=True, text=True)
        try:
            if r.returncode != 0:
                raise RuntimeError(f"OCRmyPDF falhou no --force-ocr (codigo {r.returncode}): "
                                   f"{r.stderr.strip()[-300:]}")
            if _chars_por_pagina(tentativa) > antes:
                shutil.move(str(tentativa), str(destino))
        finally:
            tentativa.unlink(missing_ok=True)
    if _chars_por_pagina(destino) < _chars_por_pagina(pdf):    # guarda (c)
        shutil.copy2(pdf, destino)
    return destino


def _ocr_valido(original, processado):
    try:
        import pymupdf
        with pymupdf.open(original) as a, pymupdf.open(processado) as b:
            return a.page_count == b.page_count and b.page_count > 0
    except Exception:
        return False


def chave_cache(caminho, ocr=False):
    """Mesma chave usada por converter(); exposta para quem pre-processa o cache."""
    return f"{VERSAO_FORMATO}_{_hash(Path(caminho))}" + ("_ocr" if ocr else "")


def converter(caminho, ocr=False, forcar=False):
    """Retorna (caminho_md, info). Usa cache quando o mesmo arquivo ja foi convertido com a mesma opcao."""
    p = Path(caminho)
    suf = p.suffix.lower()
    if suf not in FORMATOS:
        raise ValueError(f"formato {suf} nao suportado pelo conversor")
    CACHE.mkdir(parents=True, exist_ok=True)
    chave = f"{VERSAO_FORMATO}_{_hash(p)}" + ("_ocr" if ocr else "")
    md, meta = CACHE / f"{chave}.md", CACHE / f"{chave}.json"
    if md.exists() and meta.exists() and not forcar:
        info = json.loads(meta.read_text(encoding="utf-8")); info["cache"] = True
        return md, info
    t = time.time()
    # PDF ja processado por OCR no cache e REAPROVEITADO: permite distribuir o OCR em lote entre
    # maquinas (bin/ocr_lote.py) e converter depois sem refazer. Conferencia minima: abre e tem
    # o mesmo numero de paginas do original; senao refaz.
    destino = CACHE / f"{chave}_ocr.pdf"
    if ocr and suf == ".pdf" and destino.exists() and _ocr_valido(p, destino):
        origem = destino
    else:
        origem = _ocr(p, destino) if (ocr and suf == ".pdf") else p
    doc = _conversor().convert(str(origem)).document
    n = len(getattr(doc, "pages", {}) or {})
    if suf == ".pdf" and n:
        texto = "\n\n".join(f"<!-- pagina {i}: inicio -->\n\n{doc.export_to_markdown(page_no=i)}\n\n<!-- pagina {i}: fim -->"
                              for i in range(1, n + 1))
    else:
        texto = doc.export_to_markdown()
    from importlib.metadata import version
    metodo = (f"OCRmyPDF {OCR_IDIOMAS} 300dpi + " if ocr else "") + f"Docling {version('docling')} sem OCR proprio, tabelas accurate"
    md.write_text(f"<!-- origem: {p.name} | sha256 {chave} | {metodo} -->\n\n{texto}", encoding="utf-8")
    uteis = len(texto) - 20 * n
    info = {"arquivo": p.name, "paginas": n, "tabelas": len(doc.tables), "caracteres": len(texto),
            "seg": round(time.time() - t, 1), "ocr": ocr, "cache": False,
            "suspeita_digitalizado": bool(suf == ".pdf" and not ocr and n and uteis / n < MIN_CHARS_PAGINA)}
    meta.write_text(json.dumps(info, ensure_ascii=False), encoding="utf-8")
    return md, info


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="Conversor Docling do ecossistema")
    ap.add_argument("arquivo"); ap.add_argument("--ocr", action="store_true")
    ap.add_argument("--forcar", action="store_true"); ap.add_argument("--saida")
    a = ap.parse_args()
    md, info = converter(a.arquivo, a.ocr, a.forcar)
    if a.saida:
        shutil.copy2(md, a.saida); info["saida"] = a.saida
    info["markdown"] = str(md)
    print(json.dumps(info, ensure_ascii=False))
