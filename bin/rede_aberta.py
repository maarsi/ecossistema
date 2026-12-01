#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""rede_aberta.py: rede viaria e de transporte publico coletivo a partir de FONTE ABERTA.

Recorte replicavel: codigo(s) IBGE de municipio ou arquivo de poligono. Fonte de geometria e
atributo: extrato local do Geofabrik recortado com osmium (nunca Overpass em lote). Saida em
GeoPackage no CRS do projeto, com cada atributo acompanhado de <atributo>_fonte, <atributo>_data e,
onde a origem admite grau, <atributo>_conf.

O que esta base NAO guarda, por decisao de Mateus de 01/12/2026: valor por trecho vindo de HERE,
TomTom ou Google. Essas fontes entram apenas como validacao externa (etapa `validacao`, que NAO
roda por padrao) e so a ESTATISTICA agregada de concordancia e gravada, nunca o valor por trecho.

Etapas (as do padrao, em ordem):
  recorte     poligono do recorte, municipios e zonas (setores censitarios do IBGE)
  extrair     osmium extract + tags-filter sobre o .osm.pbf do Geofabrik
  vias        camada de vias com hierarquia, faixas, sentido, velocidade, nome, superficie
  controle    camada de pontos de controle de trafego (semaforo, pare, preferencia, travessia,
              lombada, radar) e relacoes de fiscalizacao
  transporte  rotas e paradas de transporte publico do OSM, ferry e lancha como modo proprio
  gtfs        cobertura do OSM contra o GTFS consolidado, por linha e por parada, em cada sentido
  fontes_municipais  dado publicado por orgao municipal, conforme manifesto JSON passado em
              --fontes-municipais: limite de velocidade oficial por logradouro (sem sobrescrever o
              maxspeed do OSM), camadas de ponto e de poligono, tabelas agregadas e o registro do
              que foi conferido e NAO entrou. Sem o manifesto a etapa nao faz nada.
  completude  % de trechos com cada atributo preenchido, por classe de via e por zona
  mapas       um PNG por camada principal
Etapas sob demanda (pedir por --etapas, nao entram no padrao):
  mapillary   semaforos do Mapillary (exige token; com --mapillary-sintetico testa o caminho
              inteiro com dado sintetico, sem chamar a API)
  validacao   amostra estratificada conferida contra HERE e TomTom. GASTA COTA de API.

Uso tipico:
  rede_aberta.py --recorte salvador_rms --crs 31984 \
      --ibge 2927408,2905701,2919207,2930709,2933208,2929503,2916104,2921005,2906501,2910057,2929206,2925204,2919926 \
      --setores /mnt/nvme_lexar/datasets_sig/ibge_2022/BA_setores_CD2022.gpkg \
      --pbf /mnt/nvme_lexar/scratch_tmp/base2013/e4/nordeste-latest.osm.pbf \
      --gtfs ~/r5_salvador/dir_ssa_corr/ssa_gtfs.zip

Licenca dos dados de saida: ODbL 1.0 (c) colaboradores do OpenStreetMap. Ver ATRIBUICAO abaixo.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sqlite3
import pyogrio
import subprocess
import sys
import zipfile
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

ATRIBUICAO_OSM = (
    "Dados (c) colaboradores do OpenStreetMap, disponibilizados sob a Open Database License "
    "(ODbL) 1.0. Base de dados ODbL; conteudo individual sob Database Contents License (DbCL) 1.0. "
    "https://www.openstreetmap.org/copyright | https://opendatacommons.org/licenses/odbl/1-0/. "
    "Obrigacoes que acompanham esta base: atribuir a fonte, manter a mesma licenca em qualquer "
    "base derivada distribuida (share-alike) e, se a base for alterada, declarar a alteracao."
)
ATRIBUICAO_MAPILLARY = (
    "Camada de semaforo por Mapillary, quando presente: imagens e map features (c) seus "
    "colaboradores, sob CC BY-SA 4.0; os metadados derivados ficam sujeitos aos Termos de Servico "
    "da Mapillary. Exige token de API. Nesta execucao a camada pode estar ausente ou sintetica: "
    "conferir a coluna semaforo_fonte e a tabela `pendencias`."
)
ATRIBUICAO_IBGE = (
    "Limite de municipio, distrito e bairro: malha de setores censitarios do Censo 2022, IBGE, "
    "dado publico. Usada para recorte e para agregacao por zona, nunca como fonte de atributo "
    "viario."
)
AVISO_COMERCIAL = (
    "Esta base NAO contem valor por trecho vindo de HERE, TomTom ou Google Maps. Essas fontes "
    "foram usadas apenas para validacao por amostra, e somente a estatistica agregada de "
    "concordancia foi registrada, em arquivo separado do GeoPackage."
)

# Rede viaria: hierarquia OSM agrupada em classe funcional. A agregacao e nossa, para a tabela de
# completude; a coluna `hierarquia` guarda o valor cru de highway.
CLASSE_FUNCIONAL = {
    "motorway": "estrutural", "motorway_link": "estrutural",
    "trunk": "estrutural", "trunk_link": "estrutural",
    "primary": "arterial", "primary_link": "arterial",
    "secondary": "coletora", "secondary_link": "coletora",
    "tertiary": "coletora", "tertiary_link": "coletora",
    "residential": "local", "unclassified": "local", "living_street": "local", "road": "local",
    "service": "servico", "track": "servico", "busway": "estrutural", "bus_guideway": "estrutural",
    "pedestrian": "nao_motorizada", "footway": "nao_motorizada", "path": "nao_motorizada",
    "cycleway": "nao_motorizada", "steps": "nao_motorizada", "bridleway": "nao_motorizada",
    "corridor": "nao_motorizada", "construction": "outra", "proposed": "outra",
}
MOTORIZADAS = {"estrutural", "arterial", "coletora", "local", "servico"}

# Pontos de controle de trafego: filtro de tag e rotulo. A ordem decide o rotulo quando o no tem
# mais de uma tag (semaforo antes de travessia, porque travessia semaforizada e semaforo).
CONTROLE_REGRAS = [
    ("semaforo", lambda t: t.get("highway") == "traffic_signals"
     or t.get("crossing") == "traffic_signals"
     or t.get("crossing:signals") == "yes"
     or t.get("railway") == "traffic_signals"),
    ("pare", lambda t: t.get("highway") == "stop"),
    ("de_a_preferencia", lambda t: t.get("highway") == "give_way"),
    ("lombada", lambda t: "traffic_calming" in t),
    ("radar", lambda t: t.get("highway") == "speed_camera"
     or t.get("enforcement") == "maxspeed"),
    ("travessia_pedestre", lambda t: t.get("highway") == "crossing"
     or t.get("footway") == "crossing"
     or t.get("cycleway") == "crossing"
     or t.get("railway") == "crossing"),
    ("passagem_de_nivel", lambda t: t.get("railway") == "level_crossing"),
]
CONTROLE_FILTRO_OSMIUM = [
    "n/highway=traffic_signals,stop,give_way,crossing,speed_camera",
    "n/crossing=traffic_signals",
    "n/crossing:signals",
    "n/traffic_calming",
    "n/railway=level_crossing,crossing,traffic_signals",
]

# Transporte publico: modos pedidos na especificacao.
MODOS_TP = {
    "bus": "onibus", "trolleybus": "onibus_eletrico", "train": "trem", "subway": "metro",
    "light_rail": "vlt", "tram": "bonde", "ferry": "ferry", "monorail": "monotrilho",
    "share_taxi": "lotacao",
}
PARADA_FILTRO_OSMIUM = [
    "n/highway=bus_stop", "n/public_transport",
    "n/railway=station,halt,tram_stop,subway_entrance,platform",
    "n/amenity=bus_station,ferry_terminal",
]

RAIOS_PAREAMENTO_M = (15, 30, 50)   # 30 m e a medida principal; 15 e 50 sao a sensibilidade


# ----------------------------------------------------------------------------- utilidades

def agora() -> str:
    return datetime.now().strftime("%H:%M:%S")


def log(msg: str) -> None:
    print(f"[{agora()}] {msg}", flush=True)


def rodar(cmd: list[str], descricao: str) -> None:
    log(f"{descricao}: {' '.join(str(c) for c in cmd[:3])} ...")
    r = subprocess.run([str(c) for c in cmd], capture_output=True, text=True)
    if r.returncode != 0:
        sys.stderr.write(r.stdout[-4000:] + "\n" + r.stderr[-4000:] + "\n")
        raise SystemExit(f"falhou: {descricao} (codigo {r.returncode})")
    if r.stderr.strip():
        log("  aviso: " + r.stderr.strip().splitlines()[-1][:200])


def ts_para_data(v) -> str | None:
    """Carimbo de tempo do OSM (epoch em segundos) para data ISO. E a data do DADO, por feicao."""
    if v is None or (isinstance(v, float) and np.isnan(v)):
        return None
    try:
        return datetime.fromtimestamp(int(v), tz=timezone.utc).date().isoformat()
    except (ValueError, OSError, OverflowError):
        return None


def num_ou_nulo(v):
    try:
        f = float(str(v).strip().replace(",", "."))
        return f if np.isfinite(f) else None
    except (TypeError, ValueError):
        return None


def inteiro_ou_nulo(v):
    f = num_ou_nulo(v)
    if f is None or f < 0 or f > 30:
        return None
    return int(round(f))


def velocidade_kmh(v):
    """Normaliza maxspeed do OSM para km/h. Devolve (valor, observacao)."""
    if v is None:
        return None, None
    s = str(v).strip().lower()
    if s in ("none", "signals", "variable", "unposted", ""):
        return None, s or None
    m = re.match(r"^(\d+(?:\.\d+)?)\s*(km/h|kmh|kph)?$", s)
    if m:
        return int(round(float(m.group(1)))), None
    m = re.match(r"^(\d+(?:\.\d+)?)\s*mph$", s)
    if m:
        return int(round(float(m.group(1)) * 1.609344)), "convertido de mph"
    if s == "walk":
        return None, "walk: sem valor numerico na fonte"
    return None, f"nao numerico: {s[:24]}"


def opl_desescapa(s: str) -> str:
    return re.sub(r"%([0-9A-Fa-f]{2,6})%?", lambda m: chr(int(m.group(1), 16)), s)


def ler_relacoes_opl(pbf: Path, tmp: Path) -> pd.DataFrame:
    """Le relacoes do .osm.pbf em formato OPL: id, versao, carimbo, tags e membros com papel.
    O osmium export nao constroi geometria de relacao que nao e area; a geometria vem do GDAL.
    Aqui se busca o que o GDAL nao da: carimbo de tempo e a lista de membros com o papel."""
    opl = tmp / "relacoes.opl"
    rodar(["osmium", "cat", "--overwrite", "-f", "opl", "-o", opl, pbf], "relacoes para OPL")
    linhas = []
    with open(opl, encoding="utf-8", errors="replace") as fh:
        for ln in fh:
            if not ln.startswith("r"):
                continue
            campos = ln.rstrip("\n").split(" ")
            rid = campos[0][1:]
            tags, membros, versao, carimbo = {}, [], None, None
            for c in campos[1:]:
                if not c:
                    continue
                if c[0] == "v":
                    versao = c[1:]
                elif c[0] == "t":
                    carimbo = c[1:]
                elif c[0] == "T" and len(c) > 1:
                    for par in c[1:].split(","):
                        if "=" in par:
                            k, _, val = par.partition("=")
                            tags[opl_desescapa(k)] = opl_desescapa(val)
                elif c[0] == "M" and len(c) > 1:
                    for mm in c[1:].split(","):
                        tipo, ref = mm[0], mm[1:]
                        ref, _, papel = ref.partition("@")
                        membros.append({"tipo": tipo, "ref": ref, "papel": opl_desescapa(papel)})
            linhas.append({"osm_id": rid, "versao": versao, "carimbo": carimbo,
                           "tags": tags, "membros": membros})
    opl.unlink(missing_ok=True)
    return pd.DataFrame(linhas)


def ler_geojsonseq(caminho: Path, tipo_osm: str) -> pd.DataFrame:
    """Le a saida do `osmium export` (um Feature por linha) e devolve geometria + tags cruas."""
    import shapely.geometry as sgeom
    geoms, props = [], []
    with open(caminho, encoding="utf-8", errors="replace") as fh:
        for ln in fh:
            ln = ln.strip().lstrip("\x1e")
            if not ln:
                continue
            f = json.loads(ln)
            p = f.get("properties") or {}
            if p.get("@type") != tipo_osm:
                continue
            g = f.get("geometry")
            if not g:
                continue
            geoms.append(sgeom.shape(g))
            props.append(p)
    import geopandas as gpd
    return gpd.GeoDataFrame(props, geometry=geoms, crs="EPSG:4326")


def coluna_fonte(df, nome: str, fonte, carimbos, conf=None) -> None:
    """Grava as colunas de procedencia de um atributo, do jeito pedido na especificacao."""
    df[f"{nome}_fonte"] = fonte
    df[f"{nome}_data"] = carimbos
    if conf is not None:
        df[f"{nome}_conf"] = conf


def gravar(gdf, gpkg: Path, camada: str, descricao: str) -> None:
    """Grava camada COM geometria. Tabela sem geometria vai por tabela_simples()."""
    # append=False SUBSTITUI a camada e preserva as demais. O to_file(mode="a") anterior ACRESCENTAVA
    # linhas a camada existente: rodar a mesma etapa duas vezes duplicava registros (achado em
    # 01/12/2026: semaforos_mapillary tinha 784 linhas sinteticas de testes junto das 3.496 reais).
    pyogrio.write_dataframe(gdf, gpkg, layer=camada, driver="GPKG", append=False)
    log(f"  camada {camada}: {len(gdf)} registros")
    descrever_camada(gpkg, camada, descricao)


def descrever_camada(gpkg: Path, camada: str, descricao: str) -> None:
    """Escreve a descricao no gpkg_contents. O GeoPackage e SQLite: isto e o cabecalho que
    qualquer leitor mostra ao abrir a camada."""
    try:
        con = sqlite3.connect(gpkg)
        con.execute("UPDATE gpkg_contents SET description=? WHERE table_name=?",
                    (descricao[:2000], camada))
        con.commit()
        con.close()
    except sqlite3.Error as e:
        log(f"  aviso: nao gravou descricao de {camada}: {e}")


def cabecalho_licenca(gpkg: Path, recorte: str, args, extra: dict) -> None:
    """Licenca e atribuicao no cabecalho do GPKG: na extensao gpkg_metadata (padrao OGC) e numa
    tabela `metadados` legivel por qualquer ferramenta, inclusive as que ignoram a extensao."""
    con = sqlite3.connect(gpkg)
    cur = con.cursor()
    cur.execute("""CREATE TABLE IF NOT EXISTS gpkg_metadata (
        id INTEGER CONSTRAINT m_pk PRIMARY KEY AUTOINCREMENT NOT NULL,
        md_scope TEXT NOT NULL DEFAULT 'dataset',
        md_standard_uri TEXT NOT NULL,
        mime_type TEXT NOT NULL DEFAULT 'text/xml',
        metadata TEXT NOT NULL DEFAULT '')""")
    cur.execute("""CREATE TABLE IF NOT EXISTS gpkg_metadata_reference (
        reference_scope TEXT NOT NULL, table_name TEXT, column_name TEXT,
        row_id_value INTEGER, timestamp DATETIME NOT NULL
            DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
        md_file_id INTEGER NOT NULL, md_parent_id INTEGER)""")
    texto = "\n\n".join([
        f"rede_aberta: rede viaria e de transporte publico de fonte aberta. Recorte: {recorte}.",
        f"Gerado em {datetime.now().isoformat(timespec='seconds')} por bin/rede_aberta.py.",
        "LICENCA E ATRIBUICAO OBRIGATORIAS: " + ATRIBUICAO_OSM,
        ATRIBUICAO_MAPILLARY,
        ATRIBUICAO_IBGE,
        AVISO_COMERCIAL,
    ])
    cur.execute("DELETE FROM gpkg_metadata_reference WHERE reference_scope='geopackage'")
    cur.execute("DELETE FROM gpkg_metadata")
    cur.execute("INSERT INTO gpkg_metadata (md_scope, md_standard_uri, mime_type, metadata) "
                "VALUES ('dataset','http://www.opengis.net/doc/geopackage','text/plain',?)",
                (texto,))
    md_id = cur.lastrowid
    cur.execute("INSERT INTO gpkg_metadata_reference (reference_scope, md_file_id) "
                "VALUES ('geopackage', ?)", (md_id,))
    cur.execute("""INSERT OR REPLACE INTO gpkg_extensions
        (table_name, column_name, extension_name, definition, scope)
        VALUES (NULL, NULL, 'gpkg_metadata',
                'http://www.geopackage.org/spec120/#extension_metadata', 'read-write')""")
    con.commit()
    con.close()
    itens = {
        "recorte": recorte,
        "crs_projeto": f"EPSG:{args.crs}",
        "gerado_em": datetime.now().isoformat(timespec="seconds"),
        "gerador": "ecossistema/bin/rede_aberta.py",
        "fonte_osm_arquivo": str(args.pbf),
        "licenca_osm": ATRIBUICAO_OSM,
        "licenca_mapillary": ATRIBUICAO_MAPILLARY,
        "licenca_ibge": ATRIBUICAO_IBGE,
        "aviso_fonte_comercial": AVISO_COMERCIAL,
        "escala_de_confianca": ("alta = valor explicito na fonte; media = valor derivado de regra "
                                "declarada (ex.: sentido implicito de rotatoria); baixa = ausencia "
                                "tratada como valor padrao, nao como medida"),
    }
    itens.update({k: str(v) for k, v in extra.items()})
    df = pd.DataFrame({"chave": list(itens), "valor": [str(v) for v in itens.values()]})
    con = sqlite3.connect(gpkg)
    df.to_sql("metadados", con, if_exists="replace", index=False)
    con.execute("""INSERT OR REPLACE INTO gpkg_contents
        (table_name, data_type, identifier, description, last_change)
        VALUES ('metadados','attributes','metadados',?,
                strftime('%Y-%m-%dT%H:%M:%fZ','now'))""",
                ("Licenca, atribuicao, CRS e procedencia desta base.",))
    con.commit()
    con.close()
    pend = pd.DataFrame({"pendencia": [
        "Token Mapillary: nao existe em ~/TransportMCP/.env. Enquanto nao houver, a camada "
        "semaforos_mapillary so pode ser gerada com dado sintetico, que nao mede nada. "
        "Transferencia pelo procedimento de credencial cifrada do CLAUDE.md, nunca pelo chat.",
        "Tempo de ciclo e fases de semaforo NAO existem em OSM nem em Mapillary. Nao estime: "
        "so levantamento em campo ou base da Transalvador resolve.",
        "Velocidade media por faixa horaria nao entra nesta base: e dado de fonte comercial. "
        "Consulta sob demanda por projeto, pelas ferramentas MCP ja existentes.",
        "Termos de uso da TomTom para API de mapas: texto primario nao obtido. Conferir antes "
        "de qualquer uso alem de validacao por amostra.",
    ]})
    con = sqlite3.connect(gpkg)
    pend.to_sql("pendencias", con, if_exists="replace", index=False)
    con.execute("""INSERT OR REPLACE INTO gpkg_contents
        (table_name, data_type, identifier, description, last_change)
        VALUES ('pendencias','attributes','pendencias',?,
                strftime('%Y-%m-%dT%H:%M:%fZ','now'))""",
                ("O que esta base NAO tem e por que.",))
    con.commit()
    con.close()
    log("  cabecalho de licenca e pendencias gravados")


def tabela_simples(gpkg: Path, nome: str, df: pd.DataFrame, descricao: str) -> None:
    con = sqlite3.connect(gpkg)
    df.to_sql(nome, con, if_exists="replace", index=False)
    con.execute("""INSERT OR REPLACE INTO gpkg_contents
        (table_name, data_type, identifier, description, last_change)
        VALUES (?,'attributes',?,?,strftime('%Y-%m-%dT%H:%M:%fZ','now'))""",
                (nome, nome, descricao[:2000]))
    con.commit()
    con.close()
    log(f"  tabela {nome}: {len(df)} linhas")


# ----------------------------------------------------------------------------- etapas

def etapa_recorte(args, ctx) -> None:
    import geopandas as gpd
    tmp = ctx["tmp"]
    if args.poligono:
        rec = gpd.read_file(args.poligono)
        rec = rec.to_crs(4674) if rec.crs else rec.set_crs(4674)
        setores = mun = None
        log(f"recorte de arquivo: {args.poligono} ({len(rec)} feicoes)")
    else:
        codigos = [c.strip() for c in args.ibge.split(",") if c.strip()]
        if not args.setores:
            raise SystemExit("--ibge exige --setores (malha de setores censitarios do IBGE)")
        onde = "CD_MUN IN ('" + "','".join(codigos) + "')"
        setores = gpd.read_file(args.setores, where=onde, columns=[
            "CD_SETOR", "CD_MUN", "NM_MUN", "CD_DIST", "NM_DIST", "CD_BAIRRO", "NM_BAIRRO"])
        if setores.empty:
            raise SystemExit(f"nenhum setor para {codigos} em {args.setores}")
        faltam = set(codigos) - set(setores.CD_MUN)
        if faltam:
            log(f"  AVISO: codigos sem setor na malha: {sorted(faltam)}")
        mun = setores.dissolve(by="CD_MUN", aggfunc={"NM_MUN": "first"}).reset_index()
        rec = mun.dissolve().reset_index(drop=True)[["geometry"]]
        log(f"recorte por IBGE: {len(codigos)} municipios, {len(setores)} setores censitarios")
    rec["recorte"] = args.recorte
    area = rec.to_crs(args.crs).area.sum() / 1e6
    log(f"  area do recorte: {area:,.1f} km2")

    # folga em METRO, no CRS do projeto, para nao cortar via de borda nem parada do outro lado
    folga = rec.to_crs(args.crs).buffer(args.folga_m).to_frame("geometry").set_crs(args.crs)
    folga.to_crs(4326).to_file(tmp / "recorte_folga.geojson", driver="GeoJSON")

    gpkg = ctx["gpkg"]
    if gpkg.exists():
        gpkg.unlink()
    gravar(rec.to_crs(args.crs), gpkg, "recorte",
           f"Limite do recorte {args.recorte}, dissolvido. {ATRIBUICAO_IBGE}")
    if mun is not None:
        gravar(mun.to_crs(args.crs), gpkg, "municipios",
               f"Municipios do recorte. {ATRIBUICAO_IBGE}")
        zonas = (setores.dissolve(by=["CD_MUN", "CD_BAIRRO"],
                                  aggfunc={"NM_MUN": "first", "NM_BAIRRO": "first"})
                 .reset_index())
        zonas["zona_fonte"] = "IBGE Censo 2022, malha de setores censitarios (agregada por bairro)"
        zonas["zona_data"] = "2022"
        gravar(zonas.to_crs(args.crs), gpkg, "zonas",
               "Zonas de agregacao: bairro do Censo 2022 quando existe, senao o municipio. "
               + ATRIBUICAO_IBGE)
        ctx["setores"] = setores
        ctx["mun"] = mun
    ctx["recorte_geo"] = rec
    ctx["area_km2"] = area


def etapa_extrair(args, ctx) -> None:
    tmp = ctx["tmp"]
    pbf = Path(args.pbf)
    if not pbf.exists():
        raise SystemExit(f"nao achei o .osm.pbf: {pbf}")
    info = subprocess.run(["osmium", "fileinfo", "-e", str(pbf)],
                          capture_output=True, text=True).stdout
    carimbo = re.search(r"osmosis_replication_timestamp=(\S+)", info)
    carimbo = carimbo.group(1) if carimbo else re.search(r"Last: (\S+)", info).group(1)
    idade = (datetime.now(timezone.utc)
             - datetime.fromisoformat(carimbo.replace("Z", "+00:00"))).days
    log(f"fonte OSM: {pbf.name}, {pbf.stat().st_size/1e6:,.0f} MB, "
        f"replicacao {carimbo} ({idade} dias)")
    if idade > args.idade_max_dias:
        raise SystemExit(f"extrato com {idade} dias (limite {args.idade_max_dias}). "
                         f"Baixar novo de https://download.geofabrik.de e repetir.")
    ctx["osm_carimbo"] = carimbo
    ctx["osm_idade_dias"] = idade
    ctx["osm_arquivo"] = str(pbf)

    rec_pbf = tmp / "recorte.osm.pbf"
    rodar(["osmium", "extract", "--overwrite", "-p", tmp / "recorte_folga.geojson",
           "-s", "smart", "-S", "types=any", pbf, "-o", rec_pbf], "recortar o extrato")

    # Cada subconjunto num arquivo. tags-filter SEM -R, porque sem os nos referenciados o
    # osmium export nao tem como montar a geometria da via (erro conferido por execucao).
    rodar(["osmium", "tags-filter", "--overwrite", rec_pbf, "w/highway",
           "-o", tmp / "vias.osm.pbf"], "filtrar vias")
    rodar(["osmium", "tags-filter", "--overwrite", "-R", rec_pbf, *CONTROLE_FILTRO_OSMIUM,
           "-o", tmp / "controle.osm.pbf"], "filtrar controle de trafego")
    rodar(["osmium", "tags-filter", "--overwrite", "-R", rec_pbf, *PARADA_FILTRO_OSMIUM,
           "-o", tmp / "paradas.osm.pbf"], "filtrar paradas")
    rodar(["osmium", "tags-filter", "--overwrite", rec_pbf,
           "r/type=route", "r/type=route_master", "r/type=public_transport",
           "-o", tmp / "rotas.osm.pbf"], "filtrar rotas de transporte")
    rodar(["osmium", "tags-filter", "--overwrite", "-R", rec_pbf, "r/type=enforcement",
           "-o", tmp / "fiscalizacao.osm.pbf"], "filtrar relacoes de fiscalizacao")
    rodar(["osmium", "tags-filter", "--overwrite", rec_pbf,
           "w/route=ferry", "w/route=shuttle", "r/route=ferry",
           "-o", tmp / "ferry.osm.pbf"], "filtrar ferry e lancha")

    cfg = tmp / "export.json"
    cfg.write_text(json.dumps({
        "attributes": {"type": "@type", "id": "@id", "version": "@version",
                       "timestamp": "@timestamp"},
        "linear_tags": True, "area_tags": True,
    }), encoding="utf-8")
    for nome in ("vias", "controle", "paradas", "ferry"):
        rodar(["osmium", "export", "--overwrite", "-c", cfg, "-f", "geojsonseq",
               "-o", tmp / f"{nome}.geojsonseq", tmp / f"{nome}.osm.pbf"],
              f"exportar {nome}")


def _marcar_zona(gdf, ctx, args):
    """Anexa municipio e bairro por localizacao. Fonte declarada em colunas proprias."""
    import geopandas as gpd
    setores = ctx.get("setores")
    if setores is None:
        gdf["municipio"] = None
        gdf["cod_municipio"] = None
        gdf["bairro"] = None
        gdf["zona_fonte"] = "sem base de zonas abertas no recorte"
        gdf["zona_data"] = None
        return gdf
    s = setores.to_crs(args.crs)[["CD_MUN", "NM_MUN", "CD_BAIRRO", "NM_BAIRRO", "geometry"]]
    pontos = gdf.copy()
    pontos["geometry"] = gdf.representative_point() if gdf.geom_type.iloc[0] != "Point" \
        else gdf.geometry
    j = gpd.sjoin(pontos[["geometry"]], s, how="left", predicate="within")
    j = j[~j.index.duplicated(keep="first")].reindex(gdf.index)
    gdf["municipio"] = j["NM_MUN"].values
    gdf["cod_municipio"] = j["CD_MUN"].values
    gdf["bairro"] = j["NM_BAIRRO"].values
    gdf["cod_bairro"] = j["CD_BAIRRO"].values
    gdf["zona"] = np.where(pd.notna(gdf["bairro"]), gdf["bairro"],
                           np.where(pd.notna(gdf["municipio"]),
                                    "(sem bairro) " + gdf["municipio"].astype(str), None))
    gdf["zona_fonte"] = "IBGE Censo 2022, setores censitarios (juncao espacial)"
    gdf["zona_data"] = "2022"
    return gdf


def etapa_vias(args, ctx) -> None:
    tmp, gpkg = ctx["tmp"], ctx["gpkg"]
    g = ler_geojsonseq(tmp / "vias.geojsonseq", "way")
    log(f"vias lidas do OSM: {len(g)}")
    g = g[g.geom_type.isin(["LineString", "MultiLineString"])].copy()
    rec = ctx["recorte_geo"].to_crs(4326).union_all()
    g = g[g.intersects(rec)].copy()
    log(f"  apos recorte pelo poligono: {len(g)}")

    t = g.drop(columns="geometry")
    data = t["@timestamp"].map(ts_para_data)
    out = g[["geometry"]].copy()
    out["osm_id"] = t["@id"].astype("int64")
    out["osm_versao"] = t["@version"]
    out["osm_data"] = data

    # a) hierarquia
    out["hierarquia"] = t.get("highway")
    out["classe_funcional"] = out["hierarquia"].map(CLASSE_FUNCIONAL).fillna("outra")
    coluna_fonte(out, "hierarquia", "OSM tag highway", data, "alta")

    # a) faixas
    out["faixas"] = t.get("lanes", pd.Series(index=t.index, dtype=object)).map(inteiro_ou_nulo)
    out["faixas_ida"] = t.get("lanes:forward",
                              pd.Series(index=t.index, dtype=object)).map(inteiro_ou_nulo)
    out["faixas_volta"] = t.get("lanes:backward",
                                pd.Series(index=t.index, dtype=object)).map(inteiro_ou_nulo)
    out["faixas_ambos"] = t.get("lanes:both_ways",
                                pd.Series(index=t.index, dtype=object)).map(inteiro_ou_nulo)
    coluna_fonte(out, "faixas", np.where(out["faixas"].notna(), "OSM tag lanes", None),
                 np.where(out["faixas"].notna(), data, None), "alta")
    coluna_fonte(out, "faixas_ida",
                 np.where(out["faixas_ida"].notna(), "OSM tag lanes:forward", None),
                 np.where(out["faixas_ida"].notna(), data, None), "alta")
    coluna_fonte(out, "faixas_volta",
                 np.where(out["faixas_volta"].notna(), "OSM tag lanes:backward", None),
                 np.where(out["faixas_volta"].notna(), data, None), "alta")

    # a) sentido. Regras implicitas DECLARADAS, cada uma com sua confianca.
    ow = t.get("oneway", pd.Series(index=t.index, dtype=object)).astype("object")
    junc = t.get("junction", pd.Series(index=t.index, dtype=object)).astype("object")
    hw = out["hierarquia"].astype("object")
    sentido = pd.Series(index=out.index, dtype=object)
    fonte = pd.Series(index=out.index, dtype=object)
    conf = pd.Series(index=out.index, dtype=object)
    implicito = pd.Series(False, index=out.index)

    mapa_ow = {"yes": "mao_unica", "true": "mao_unica", "1": "mao_unica",
               "-1": "mao_unica_inversa", "reverse": "mao_unica_inversa",
               "no": "mao_dupla", "false": "mao_dupla", "0": "mao_dupla",
               "alternating": "reversivel", "reversible": "reversivel"}
    expl = ow.map(lambda v: mapa_ow.get(str(v).strip().lower()) if pd.notna(v) else None)
    m = expl.notna()
    sentido[m] = expl[m]
    fonte[m] = "OSM tag oneway"
    conf[m] = "alta"

    m2 = (~m) & junc.isin(["roundabout", "circular"])
    sentido[m2] = "mao_unica"
    fonte[m2] = "regra implicita declarada: junction=roundabout/circular implica mao unica"
    conf[m2] = "media"
    implicito[m2] = True

    m3 = (~m) & (~m2) & hw.isin(["motorway", "motorway_link", "busway", "bus_guideway"])
    sentido[m3] = "mao_unica"
    fonte[m3] = ("regra implicita declarada: highway=motorway/motorway_link e via de pista "
                 "separada por sentido na convencao do OSM, logo mao unica")
    conf[m3] = "media"
    implicito[m3] = True

    m4 = (~m) & (~m2) & (~m3)
    sentido[m4] = "mao_dupla"
    fonte[m4] = ("ausencia de oneway tratada como mao dupla (padrao do OSM). Ausencia nao e "
                 "medida: use sentido_conf=baixa para excluir da analise")
    conf[m4] = "baixa"
    implicito[m4] = True

    out["sentido"] = sentido
    out["sentido_implicito"] = implicito
    out["sentido_fonte"] = fonte
    out["sentido_data"] = data
    out["sentido_conf"] = conf
    out["sentido_explicito_na_fonte"] = m.values

    # a) velocidade regulamentada. Valor implicito SO quando a propria fonte o marca como tal.
    ms = t.get("maxspeed", pd.Series(index=t.index, dtype=object))
    vel = ms.map(lambda v: velocidade_kmh(v)[0] if pd.notna(v) else None)
    obs = ms.map(lambda v: velocidade_kmh(v)[1] if pd.notna(v) else None)
    tipo = t.get("maxspeed:type", pd.Series(index=t.index, dtype=object))
    fonte_ms = t.get("source:maxspeed", pd.Series(index=t.index, dtype=object))
    marca = tipo.fillna(fonte_ms) if hasattr(tipo, "fillna") else tipo
    out["velocidade_regulamentada"] = vel
    out["velocidade_observacao"] = obs
    out["velocidade_marcacao_implicita"] = marca
    vf = pd.Series(index=out.index, dtype=object)
    vc = pd.Series(index=out.index, dtype=object)
    mv = out["velocidade_regulamentada"].notna()
    vf[mv] = "OSM tag maxspeed (valor explicito)"
    vc[mv] = "alta"
    mvi = (~mv) & marca.notna()
    vf[mvi] = ("OSM tag maxspeed:type/source:maxspeed presente sem valor numerico: a fonte marca "
               "limite implicito mas nao o quantifica. NAO preenchido por decisao de metodo")
    vc[mvi] = "media"
    out["velocidade_implicita"] = mvi.values
    out["velocidade_regulamentada_fonte"] = vf
    out["velocidade_regulamentada_data"] = np.where(mv, data, None)
    out["velocidade_regulamentada_conf"] = vc

    # a) nome e superficie
    out["nome"] = t.get("name")
    coluna_fonte(out, "nome", np.where(out["nome"].notna(), "OSM tag name", None),
                 np.where(out["nome"].notna(), data, None))
    out["superficie"] = t.get("surface")
    coluna_fonte(out, "superficie",
                 np.where(out["superficie"].notna(), "OSM tag surface", None),
                 np.where(out["superficie"].notna(), data, None), "alta")
    for extra in ("ref", "bridge", "tunnel", "access", "service", "bus", "psv", "cycleway"):
        if extra in t.columns:
            out[f"osm_{extra}"] = t[extra]

    out = out.to_crs(args.crs)
    out["extensao_m"] = out.length.round(2)
    out = _marcar_zona(out, ctx, args)
    gravar(out, gpkg, "vias",
           "Vias do OSM com hierarquia, faixas, sentido, velocidade regulamentada, nome e "
           "superficie. Cada atributo traz _fonte, _data (carimbo da propria feicao no OSM) e "
           "_conf. " + ATRIBUICAO_OSM)
    ctx["vias"] = out
    log(f"  extensao total: {out.extensao_m.sum()/1000:,.1f} km")


def etapa_controle(args, ctx) -> None:
    tmp, gpkg = ctx["tmp"], ctx["gpkg"]
    g = ler_geojsonseq(tmp / "controle.geojsonseq", "node")
    rec = ctx["recorte_geo"].to_crs(4326).union_all()
    g = g[g.within(rec)].copy()
    log(f"pontos de controle de trafego no recorte: {len(g)}")
    t = g.drop(columns="geometry")
    tags = t.drop(columns=[c for c in t.columns if c.startswith("@")], errors="ignore")
    dic = tags.to_dict("records")
    dic = [{k: v for k, v in d.items() if pd.notna(v)} for d in dic]
    tipos = []
    for d in dic:
        rot = None
        for nome, teste in CONTROLE_REGRAS:
            if teste(d):
                rot = nome
                break
        tipos.append(rot or "outro")
    data = t["@timestamp"].map(ts_para_data)
    out = g[["geometry"]].copy()
    out["osm_id"] = t["@id"].astype("int64")
    out["osm_versao"] = t["@version"]
    out["tipo"] = tipos
    out["subtipo"] = [d.get("traffic_signals") or d.get("traffic_calming")
                      or d.get("crossing") or d.get("stop") or None for d in dic]
    out["direcao"] = [d.get("traffic_signals:direction") or d.get("direction") for d in dic]
    out["nome"] = t.get("name")
    out["semaforo_pedestre"] = [d.get("button_operated") or d.get("traffic_signals:sound")
                                for d in dic]
    coluna_fonte(out, "tipo",
                 ["OSM: " + ",".join(f"{k}={v}" for k, v in sorted(d.items())
                                     if k in ("highway", "crossing", "crossing:signals",
                                              "traffic_calming", "railway", "enforcement"))
                  for d in dic], data, "alta")
    out = out.to_crs(args.crs)
    out = _marcar_zona(out, ctx, args)
    gravar(out, gpkg, "controle_trafego",
           "Controle de trafego em PONTO: semaforo, pare, de a preferencia, travessia de pedestre, "
           "lombada, radar e passagem de nivel. Rotulo unico por no, na ordem de prioridade "
           "declarada no script (semaforo antes de travessia). " + ATRIBUICAO_OSM)
    ctx["controle"] = out
    log("  " + "; ".join(f"{k}: {v}" for k, v in out.tipo.value_counts().items()))

    # relacoes de fiscalizacao: existem? quantas, de que tipo
    rel = ler_relacoes_opl(tmp / "fiscalizacao.osm.pbf", tmp)
    if len(rel):
        rel["enforcement"] = rel.tags.map(lambda d: d.get("enforcement"))
        rel["maxspeed"] = rel.tags.map(lambda d: d.get("maxspeed"))
        df = rel[["osm_id", "versao", "carimbo", "enforcement", "maxspeed"]].copy()
        df["n_membros"] = rel.membros.map(len)
        tabela_simples(gpkg, "fiscalizacao_relacoes", df,
                       "Relacoes type=enforcement do OSM no recorte (radar e fiscalizacao com "
                       "geometria de trecho). " + ATRIBUICAO_OSM)
        ctx["fiscalizacao"] = df
    else:
        ctx["fiscalizacao"] = pd.DataFrame()
        log("  nenhuma relacao type=enforcement no recorte")


def etapa_transporte(args, ctx) -> None:
    import geopandas as gpd
    tmp, gpkg = ctx["tmp"], ctx["gpkg"]

    # rotas: geometria pelo driver OSM do GDAL (camada multilinestrings monta relacao de rota);
    # carimbo de tempo e membros com papel pelo OPL. Nenhum dos dois sozinho da os dois.
    rel = ler_relacoes_opl(tmp / "rotas.osm.pbf", tmp)
    log(f"relacoes de rota/route_master/public_transport no recorte: {len(rel)}")
    try:
        geo = gpd.read_file(tmp / "rotas.osm.pbf", layer="multilinestrings")
    except Exception as e:                                    # noqa: BLE001
        log(f"  aviso: camada multilinestrings indisponivel ({e})")
        geo = gpd.GeoDataFrame({"osm_id": [], "geometry": []}, geometry="geometry", crs=4326)
    geo["osm_id"] = geo["osm_id"].astype(str)
    if len(rel):
        rel["tipo_relacao"] = rel.tags.map(lambda d: d.get("type"))
        rel["route"] = rel.tags.map(lambda d: d.get("route") or d.get("route_master"))
        rel["modo"] = rel["route"].map(MODOS_TP)
        rel["ref"] = rel.tags.map(lambda d: d.get("ref"))
        rel["nome"] = rel.tags.map(lambda d: d.get("name"))
        rel["operador"] = rel.tags.map(lambda d: d.get("operator"))
        rel["rede"] = rel.tags.map(lambda d: d.get("network"))
        rel["de"] = rel.tags.map(lambda d: d.get("from"))
        rel["para"] = rel.tags.map(lambda d: d.get("to"))
        rel["n_membros"] = rel.membros.map(len)
        rel["n_paradas_membro"] = rel.membros.map(
            lambda ms: sum(1 for m in ms if m["papel"] in
                           ("stop", "platform", "stop_entry_only", "stop_exit_only",
                            "platform_entry_only", "platform_exit_only")))
        rel["data"] = rel.carimbo.map(lambda s: s[:10] if s else None)
        rotas = rel[rel.tipo_relacao == "route"].copy()
        rotas = rotas[rotas.route.isin(MODOS_TP)].copy()
    else:
        rotas = pd.DataFrame(columns=["osm_id", "modo", "ref", "nome", "data"])

    cols = ["osm_id", "tipo_relacao", "route", "modo", "ref", "nome", "operador", "rede",
            "de", "para", "n_membros", "n_paradas_membro", "versao", "data"]
    if len(rotas):
        rotas_g = geo[["osm_id", "geometry"]].merge(rotas[cols], on="osm_id", how="right")
        rotas_g = gpd.GeoDataFrame(rotas_g, geometry="geometry", crs=4326)
        sem_geom = rotas_g.geometry.isna().sum()
        if sem_geom:
            log(f"  aviso: {sem_geom} rotas sem geometria montada (membro fora do recorte)")
        rotas_g = rotas_g[rotas_g.geometry.notna()].to_crs(args.crs)
        rotas_g["extensao_km"] = (rotas_g.length / 1000).round(3)
        for c in ("modo", "ref", "nome"):
            rotas_g[f"{c}_fonte"] = f"OSM relation type=route, tag {c if c != 'modo' else 'route'}"
            rotas_g[f"{c}_data"] = rotas_g["data"]
        rotas_g["modo_conf"] = "alta"
        gravar(rotas_g, gpkg, "tp_rotas",
               "Rotas de transporte publico do OSM (relation type=route) por modo. Uma relacao por "
               "sentido, como e a pratica do OSM. " + ATRIBUICAO_OSM)
        ctx["tp_rotas"] = rotas_g
        log("  " + "; ".join(f"{k}: {v}" for k, v in rotas_g.modo.value_counts().items()))
    else:
        ctx["tp_rotas"] = gpd.GeoDataFrame({"geometry": []}, crs=args.crs)
        log("  nenhuma relacao de rota de transporte publico utilizavel no recorte")
    if len(rel):
        tabela_simples(gpkg, "tp_relacoes_todas", rel[cols],
                       "Todas as relacoes type=route, route_master e public_transport do recorte, "
                       "inclusive as que nao sao transporte coletivo (route=road, foot). "
                       + ATRIBUICAO_OSM)
        ctx["tp_relacoes"] = rel

    # paradas
    g = ler_geojsonseq(tmp / "paradas.geojsonseq", "node")
    rec = ctx["recorte_geo"].to_crs(4326).union_all()
    g = g[g.within(rec)].copy()
    t = g.drop(columns="geometry")
    data = t["@timestamp"].map(ts_para_data)
    out = g[["geometry"]].copy()
    out["osm_id"] = t["@id"].astype("int64")
    hw = t.get("highway", pd.Series(index=t.index, dtype=object))
    pt = t.get("public_transport", pd.Series(index=t.index, dtype=object))
    rw = t.get("railway", pd.Series(index=t.index, dtype=object))
    am = t.get("amenity", pd.Series(index=t.index, dtype=object))
    tipo = pd.Series("outro", index=out.index, dtype=object)
    tipo[pt == "platform"] = "plataforma"
    tipo[pt == "stop_position"] = "ponto_de_parada"
    tipo[pt == "station"] = "estacao"
    tipo[hw == "bus_stop"] = "parada_onibus"
    tipo[rw.isin(["station", "halt"])] = "estacao_ferroviaria"
    tipo[rw == "tram_stop"] = "parada_bonde_vlt"
    tipo[rw == "subway_entrance"] = "acesso_metro"
    tipo[am == "bus_station"] = "terminal_onibus"
    tipo[am == "ferry_terminal"] = "terminal_aquaviario"
    out["tipo"] = tipo
    out["nome"] = t.get("name")
    out["ref"] = t.get("ref")
    for m, col in (("onibus", "bus"), ("metro", "subway"), ("trem", "train"),
                   ("bonde_vlt", "tram"), ("ferry", "ferry")):
        out[f"modo_{m}"] = t.get(col)
    out["abrigo"] = t.get("shelter")
    out["operador"] = t.get("operator")
    coluna_fonte(out, "tipo",
                 "OSM no com highway/public_transport/railway/amenity de parada", data, "alta")
    coluna_fonte(out, "nome", np.where(out["nome"].notna(), "OSM tag name", None),
                 np.where(out["nome"].notna(), data, None))
    out = out.to_crs(args.crs)
    out = _marcar_zona(out, ctx, args)
    gravar(out, gpkg, "tp_paradas",
           "Paradas, plataformas, estacoes e terminais de transporte publico do OSM. "
           + ATRIBUICAO_OSM)
    ctx["tp_paradas"] = out
    log("  " + "; ".join(f"{k}: {v}" for k, v in out.tipo.value_counts().items()))

    # d) ferry e lancha como MODO PROPRIO
    gf = ler_geojsonseq(tmp / "ferry.geojsonseq", "way")
    gf = gf[gf.geom_type.isin(["LineString", "MultiLineString"])].copy()
    if len(gf):
        tf = gf.drop(columns="geometry")
        df = gf[["geometry"]].copy()
        df["osm_id"] = tf["@id"].astype("int64")
        df["modo"] = np.where(tf.get("route", pd.Series(index=tf.index)).eq("ferry"),
                              "ferry_ou_lancha", "travessia")
        df["nome"] = tf.get("name")
        df["operador"] = tf.get("operator")
        df["duracao"] = tf.get("duration")
        df["motor_veiculo"] = tf.get("motor_vehicle")
        dt = tf["@timestamp"].map(ts_para_data)
        coluna_fonte(df, "modo", "OSM way route=ferry/shuttle", dt, "alta")
        coluna_fonte(df, "nome", np.where(df["nome"].notna(), "OSM tag name", None),
                     np.where(df["nome"].notna(), dt, None))
        df = df.to_crs(args.crs)
        df["extensao_km"] = (df.length / 1000).round(3)
        df = _marcar_zona(df, ctx, args)
        gravar(df, gpkg, "aquaviario",
               "Ferry e lancha como modo proprio: linhas de travessia do OSM (route=ferry). "
               "Em Salvador cobre Salvador-Itaparica (ferry-boat) e as travessias de Mar Grande e "
               "Plataforma-Ribeira. " + ATRIBUICAO_OSM)
        ctx["aquaviario"] = df
        log(f"  aquaviario: {len(df)} trechos, {df.extensao_km.sum():,.1f} km")
    else:
        ctx["aquaviario"] = None
        log("  nenhum trecho route=ferry no recorte")


def etapa_gtfs(args, ctx) -> None:
    """Compara a rede de transporte publico do OSM com o GTFS consolidado, por linha e por parada,
    em cada sentido. O GTFS e a referencia de OFERTA; o OSM e a referencia de GEOMETRIA."""
    import geopandas as gpd
    if not args.gtfs:
        log("etapa gtfs: sem --gtfs, pulando")
        return
    gpkg = ctx["gpkg"]
    alvo = Path(os.path.expanduser(args.gtfs))

    def ler(nome):
        if alvo.is_dir():
            p = alvo / f"{nome}.txt"
            return pd.read_csv(p, dtype=str, low_memory=False) if p.exists() else None
        with zipfile.ZipFile(alvo) as z:
            cand = [n for n in z.namelist()
                    if n.rsplit("/", 1)[-1] == f"{nome}.txt" and not n.startswith("__")]
            return pd.read_csv(z.open(cand[0]), dtype=str, low_memory=False) if cand else None

    routes, trips, stops = ler("routes"), ler("trips"), ler("stops")
    stop_times, agency = ler("stop_times"), ler("agency")
    if routes is None or stops is None:
        raise SystemExit(f"GTFS sem routes.txt ou stops.txt: {alvo}")
    log(f"GTFS {alvo.name}: {len(routes)} linhas, {len(stops)} registros de parada, "
        f"{0 if trips is None else len(trips)} viagens")

    tipos = {"0": "bonde", "1": "metro", "2": "trem", "3": "onibus", "4": "ferry",
             "5": "bonde", "6": "teleferico", "7": "funicular", "11": "trolebus", "12": "monotrilho"}
    routes["modo"] = routes.route_type.map(tipos).fillna("outro")

    # --- cobertura por LINHA, em cada sentido
    # Parear contra TODAS as relacoes de rota do OSM, inclusive as que ficaram sem geometria
    # montada (membro fora do recorte). Usar so as com geometria subcontava a cobertura: foi
    # assim que a linha 1308, que existe nas duas fontes, apareceu como ausente do OSM.
    rotas_osm = ctx.get("tp_relacoes")
    if rotas_osm is None and "tp_relacoes_todas" in _camadas(gpkg):
        con = sqlite3.connect(gpkg)
        rotas_osm = pd.read_sql("SELECT * FROM tp_relacoes_todas", con)
        con.close()
    if rotas_osm is not None and len(rotas_osm):
        rotas_osm = rotas_osm[(rotas_osm.tipo_relacao == "route")
                              & rotas_osm.route.isin(MODOS_TP)]
    if rotas_osm is None or not len(rotas_osm):
        rotas_osm = ctx.get("tp_rotas")

    def norm(s):
        return re.sub(r"[^0-9A-Za-z]", "", str(s)).upper() if pd.notna(s) else ""

    # chave de pareamento: (modo, codigo). O modo entra porque "1" de metro e "1" de onibus sao
    # linhas diferentes. O codigo entra em duas formas: texto normalizado e so os digitos sem
    # zero a esquerda, porque o GTFS escreve "METRO 01" onde o OSM escreve ref=1.
    # A chave de digitos exige 3 digitos no onibus. Com 1 digito ela casava "0001 LEVA E APANHA
    # ROTA 01" com a linha B1 do BRT, que e outra linha: falso positivo achado por leitura da
    # lista de pareados, nao por teste automatico. No modo ferroviario 1 digito vale, porque sao
    # tres linhas e o codigo e inequivoco.
    sobre_trilho = {"metro", "trem", "vlt", "bonde", "monotrilho"}

    def so_digitos(s, modo):
        d = (re.sub(r"\D", "", str(s)) if pd.notna(s) else "").lstrip("0")
        return d if len(d) >= (1 if modo in sobre_trilho else 3) else ""

    refs_osm = {}
    if rotas_osm is not None and len(rotas_osm):
        for _, r in rotas_osm.iterrows():
            modo = r.get("modo")
            for chave in {norm(r.get("ref")), norm(r.get("nome")),
                          so_digitos(r.get("ref"), modo)} - {""}:
                refs_osm.setdefault((modo, chave), []).append(r)
    if trips is not None and "direction_id" in trips.columns:
        sentidos = (trips.groupby("route_id").direction_id
                    .agg(lambda s: sorted(set(s.dropna()))).to_dict())
        tem_direction = True
    else:
        sentidos, tem_direction = {}, False
        log("  AVISO: trips.txt deste feed NAO tem a coluna direction_id. O sentido so existe "
            "no nome de algumas linhas, logo a cobertura por sentido nao e apuravel pelo GTFS")
    linhas = []
    for _, r in routes.iterrows():
        chaves = {norm(r.get("route_short_name")), norm(r.get("route_id")),
                  norm(r.get("route_long_name")),
                  so_digitos(r.get("route_short_name"), r.modo)} - {""}
        achadas = []
        for k in chaves:
            achadas += refs_osm.get((r.modo, k), [])
        vistos, unicas = set(), []
        for a in achadas:
            if a["osm_id"] not in vistos:
                vistos.add(a["osm_id"])
                unicas.append(a)
        sent = sentidos.get(r.route_id, [])
        nome = str(r.get("route_long_name") or "")
        sentido_no_nome = ("IDA" if "(IDA" in nome.upper() else
                           "VOLTA" if "(VOLTA" in nome.upper() else None)
        linhas.append({
            "route_id": r.route_id, "sigla": r.get("route_short_name"),
            "nome_gtfs": r.get("route_long_name"), "modo_gtfs": r.modo,
            "sentidos_no_gtfs": len(sent),
            "sentido_declarado_no_nome": sentido_no_nome,
            "rotas_osm_pareadas": len(unicas),
            "osm_ids": ",".join(str(a["osm_id"]) for a in unicas) or None,
            "cobertura_os_dois_sentidos": (len(unicas) >= max(len(sent), 2)) if tem_direction
            else None,
        })
    lin = pd.DataFrame(linhas)
    tabela_simples(gpkg, "gtfs_cobertura_linha", lin,
                   "Cobertura por linha: cada linha do GTFS consolidado contra as relacoes de rota "
                   "do OSM, pareadas por (modo, codigo), com o codigo em duas formas: texto "
                   "normalizado e so os digitos sem zero a esquerda. "
                   "cobertura_os_dois_sentidos fica nulo quando o feed nao traz direction_id, que "
                   "e o caso do GTFS consolidado da RMS: o sentido nao existe no dado.")
    ctx["gtfs_linha"] = lin
    por_modo = lin.groupby("modo_gtfs").agg(
        linhas=("route_id", "size"),
        com_rota_osm=("rotas_osm_pareadas", lambda s: int((s > 0).sum())),
        relacoes_osm_pareadas=("rotas_osm_pareadas", "sum")).reset_index()
    por_modo["pct_com_rota_osm"] = (100 * por_modo.com_rota_osm / por_modo.linhas).round(1)
    por_modo["sentido_apuravel_no_gtfs"] = tem_direction
    tabela_simples(gpkg, "gtfs_cobertura_linha_resumo", por_modo,
                   "Resumo da cobertura de linha por modo do GTFS.")
    ctx["gtfs_linha_resumo"] = por_modo
    log("  cobertura de linha por modo:\n" + por_modo.to_string(index=False))

    # --- cobertura por PARADA
    st = stops.dropna(subset=["stop_lat", "stop_lon"]).copy()
    st["stop_lat"] = st.stop_lat.astype(float)
    st["stop_lon"] = st.stop_lon.astype(float)
    st = st.drop_duplicates(subset=["stop_id"])
    gst = gpd.GeoDataFrame(st, geometry=gpd.points_from_xy(st.stop_lon, st.stop_lat),
                           crs=4326).to_crs(args.crs)
    rec = ctx["recorte_geo"].to_crs(args.crs).union_all()
    gst = gst[gst.within(rec)].copy()
    paradas_osm = ctx.get("tp_paradas")
    if paradas_osm is None:
        paradas_osm = gpd.read_file(gpkg, layer="tp_paradas")
        ctx["tp_paradas"] = paradas_osm
    osm_par = paradas_osm[paradas_osm.tipo.isin(
        ["parada_onibus", "plataforma", "ponto_de_parada", "estacao", "terminal_onibus",
         "estacao_ferroviaria", "parada_bonde_vlt", "terminal_aquaviario"])].copy()
    res = []
    for raio in RAIOS_PAREAMENTO_M:
        j = gpd.sjoin_nearest(gst[["stop_id", "geometry"]], osm_par[["osm_id", "geometry"]],
                              how="left", max_distance=raio, distance_col="dist_m")
        casadas = j.dropna(subset=["osm_id"]).stop_id.nunique()
        k = gpd.sjoin_nearest(osm_par[["osm_id", "geometry"]], gst[["stop_id", "geometry"]],
                              how="left", max_distance=raio, distance_col="dist_m")
        casadas_osm = k.dropna(subset=["stop_id"]).osm_id.nunique()
        res.append({
            "raio_m": raio,
            "paradas_gtfs": len(gst),
            "paradas_gtfs_com_par_no_osm": casadas,
            "revocacao_do_osm_pct": round(100 * casadas / max(len(gst), 1), 1),
            "paradas_osm": len(osm_par),
            "paradas_osm_com_par_no_gtfs": casadas_osm,
            "precisao_do_osm_pct": round(100 * casadas_osm / max(len(osm_par), 1), 1),
            "principal": raio == 30,
        })
    cob = pd.DataFrame(res)
    tabela_simples(gpkg, "gtfs_cobertura_parada", cob,
                   "Cobertura por parada: pareamento por vizinho mais proximo entre parada do GTFS "
                   "e parada do OSM, com 30 m como medida principal e 15 e 50 m como sensibilidade. "
                   "Revocacao = parada do GTFS que acha par no OSM. Precisao = parada do OSM que "
                   "acha par no GTFS. Pareamento por distancia nao prova identidade.")
    ctx["gtfs_parada"] = cob
    log("  cobertura de parada:\n" + cob.to_string(index=False))

    # --- ressalva de calendario, que vem do CLAUDE.md e tem de sair em qualquer produto
    cal = ler("calendar")
    nota = []
    if agency is not None:
        nota.append(f"agency.txt: {len(agency)} linhas, "
                    f"{agency.agency_id.nunique() if 'agency_id' in agency else 0} agency_id "
                    "distintos")
    if stops is not None:
        nota.append(f"stops.txt: {len(stops)} linhas para {stops.stop_id.nunique()} stop_id")
    if cal is not None:
        nota.append(f"calendar.txt: {len(cal)} services")
    tabela_simples(gpkg, "gtfs_ressalvas", pd.DataFrame({
        "ressalva": [
            "Feed usado: " + str(alvo),
            "; ".join(nota),
            "O OT TRANS nao opera na data de analise do feed consolidado (defeito de calendario "
            "registrado em 13/11/2026): nenhuma data do feed tem a oferta completa.",
            "O agency_id do feed original e compartilhado por tres operadores. O feed corrigido "
            "em ~/r5_salvador/dir_ssa_corr reatribui por sigla de linha: e remendo nosso sobre "
            "dado do gestor e tem de ser declarado assim.",
            "Pareamento de parada por distancia mede proximidade, nao identidade.",
        ]}), "Ressalvas obrigatorias de qualquer produto que use este GTFS.")


def etapa_completude(args, ctx) -> None:
    """O primeiro numero que diz se a base serve: % de trechos com cada atributo preenchido."""
    gpkg = ctx["gpkg"]
    v = ctx.get("vias")
    if v is None:
        import geopandas as gpd
        v = gpd.read_file(gpkg, layer="vias")
        ctx["vias"] = v
    atributos = {
        "hierarquia": v.hierarquia.notna(),
        "faixas": v.faixas.notna(),
        "faixas_por_sentido": v.faixas_ida.notna() | v.faixas_volta.notna(),
        "sentido_explicito": v.sentido_explicito_na_fonte.astype(bool),
        "velocidade_regulamentada": v.velocidade_regulamentada.notna(),
        "nome": v.nome.notna(),
        "superficie": v.superficie.notna(),
    }

    def bloco(df, chave):
        linhas = []
        for k, grupo in df.groupby(chave, dropna=False):
            d = {chave: ("(sem valor)" if pd.isna(k) else k),
                 "trechos": len(grupo), "km": round(grupo.extensao_m.sum() / 1000, 1)}
            for nome, mascara in atributos.items():
                m = mascara.reindex(grupo.index).fillna(False)
                d[f"pct_{nome}"] = round(100 * m.sum() / len(grupo), 1)
                d[f"pct_km_{nome}"] = round(
                    100 * grupo.extensao_m[m].sum() / max(grupo.extensao_m.sum(), 1e-9), 1)
            linhas.append(d)
        return pd.DataFrame(linhas).sort_values("km", ascending=False)

    por_hier = bloco(v, "hierarquia")
    por_classe = bloco(v, "classe_funcional")
    tabela_simples(gpkg, "completude_hierarquia", por_hier,
                   "Completude por valor de highway: % de trechos e % de quilometro com cada "
                   "atributo preenchido. pct_* conta trechos; pct_km_* pondera por extensao.")
    tabela_simples(gpkg, "completude_classe", por_classe,
                   "Completude por classe funcional (agregacao nossa de highway).")
    ctx["completude_hierarquia"] = por_hier
    ctx["completude_classe"] = por_classe
    mot = v[v.classe_funcional.isin(MOTORIZADAS)]
    if "zona" in v.columns and v.zona.notna().any():
        por_zona = bloco(mot, "zona")
        tabela_simples(gpkg, "completude_zona", por_zona,
                       "Completude por zona (bairro do Censo 2022 quando existe), restrita a vias "
                       "motorizadas. " + ATRIBUICAO_IBGE)
        ctx["completude_zona"] = por_zona
    if "municipio" in v.columns and v.municipio.notna().any():
        por_mun = bloco(mot, "municipio")
        tabela_simples(gpkg, "completude_municipio", por_mun,
                       "Completude por municipio, restrita a vias motorizadas.")
        ctx["completude_municipio"] = por_mun
    log("completude por classe funcional:\n" + por_classe[
        ["classe_funcional", "trechos", "km", "pct_faixas", "pct_sentido_explicito",
         "pct_velocidade_regulamentada", "pct_nome", "pct_superficie"]].to_string(index=False))

    # --- semaforo: contagem, distribuicao e densidade. E a prioridade do pedido.
    c = ctx.get("controle")
    if c is None:
        import geopandas as gpd
        c = gpd.read_file(gpkg, layer="controle_trafego")
    sem = c[c.tipo == "semaforo"]
    km_mot = mot.extensao_m.sum() / 1000
    resumo = pd.DataFrame([{
        "fonte": "OpenStreetMap",
        "semaforos": len(sem),
        "pare": int((c.tipo == "pare").sum()),
        "de_a_preferencia": int((c.tipo == "de_a_preferencia").sum()),
        "travessia_pedestre": int((c.tipo == "travessia_pedestre").sum()),
        "lombada": int((c.tipo == "lombada").sum()),
        "radar": int((c.tipo == "radar").sum()),
        "km_via_motorizada": round(km_mot, 1),
        "semaforos_por_100km": round(100 * len(sem) / max(km_mot, 1e-9), 2),
        "data_mais_antiga": sem.tipo_data.min() if len(sem) else None,
        "data_mais_recente": sem.tipo_data.max() if len(sem) else None,
    }])
    tabela_simples(gpkg, "semaforos_resumo", resumo,
                   "Semaforos e demais controles no recorte, com densidade por 100 km de via "
                   "motorizada. Tempo de ciclo e fase NAO existem no OSM nem no Mapillary: nao "
                   "sao estimados aqui.")
    ctx["semaforos_resumo"] = resumo
    if len(sem):
        for chave, nome in (("municipio", "semaforos_por_municipio"),
                            ("zona", "semaforos_por_zona")):
            if chave in sem.columns and sem[chave].notna().any():
                g = (sem.groupby(chave).size().rename("semaforos").reset_index()
                     .sort_values("semaforos", ascending=False))
                kmz = (mot.groupby(chave).extensao_m.sum() / 1000).rename("km_motorizado")
                g = g.merge(kmz, left_on=chave, right_index=True, how="left")
                g["semaforos_por_100km"] = (100 * g.semaforos / g.km_motorizado).round(2)
                tabela_simples(gpkg, nome, g,
                               f"Distribuicao de semaforo do OSM por {chave}, com densidade.")
                ctx[nome] = g
        ano = pd.to_datetime(sem.tipo_data, errors="coerce").dt.year
        g = ano.value_counts().sort_index().rename("semaforos").reset_index()
        g.columns = ["ano_do_ultimo_toque", "semaforos"]
        tabela_simples(gpkg, "semaforos_por_ano", g,
                       "Ano do ultimo toque no no do semaforo no OSM. Mede atualidade do registro, "
                       "nao idade do equipamento.")
        ctx["semaforos_por_ano"] = g
        log(f"semaforos no OSM: {len(sem)}; {resumo.semaforos_por_100km.iloc[0]} por 100 km")


def etapa_mapas(args, ctx) -> None:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.lines import Line2D
    import geopandas as gpd

    saida = Path(args.mapas_dir)
    saida.mkdir(parents=True, exist_ok=True)
    gpkg = ctx["gpkg"]
    v = ctx.get("vias")
    if v is None:
        v = gpd.read_file(gpkg, layer="vias")
    mun = gpd.read_file(gpkg, layer="municipios") if "municipios" in _camadas(gpkg) else None
    c = ctx.get("controle")
    if c is None and "controle_trafego" in _camadas(gpkg):
        c = gpd.read_file(gpkg, layer="controle_trafego")

    def base(ax):
        if mun is not None:
            mun.boundary.plot(ax=ax, color="#999999", linewidth=0.5, zorder=1)
        ax.set_axis_off()

    def fecha(fig, ax, titulo, arquivo, nota):
        ax.set_title(titulo, fontsize=13, loc="left")
        fig.text(0.01, 0.015, nota, fontsize=6.5, color="#444444", wrap=True)
        fig.savefig(saida / arquivo, dpi=160, bbox_inches="tight", facecolor="white")
        plt.close(fig)
        log(f"  mapa {arquivo}")

    credito = ("Dados (c) colaboradores do OpenStreetMap, ODbL 1.0. Limites: IBGE, Censo 2022. "
               f"CRS EPSG:{args.crs}. Gerado por bin/rede_aberta.py em "
               f"{datetime.now().strftime('%d/%m/%Y')}.")

    # 1. hierarquia
    cores = {"estrutural": "#b2182b", "arterial": "#ef8a62", "coletora": "#f4a582",
             "local": "#92c5de", "servico": "#d9d9d9", "nao_motorizada": "#66bd63",
             "outra": "#cccccc"}
    larg = {"estrutural": 1.4, "arterial": 1.0, "coletora": 0.7, "local": 0.3,
            "servico": 0.18, "nao_motorizada": 0.18, "outra": 0.18}
    fig, ax = plt.subplots(figsize=(11, 11))
    base(ax)
    for cl in ["servico", "nao_motorizada", "outra", "local", "coletora", "arterial",
               "estrutural"]:
        s = v[v.classe_funcional == cl]
        if len(s):
            s.plot(ax=ax, color=cores[cl], linewidth=larg[cl], zorder=2)
    ax.legend(handles=[Line2D([], [], color=cores[k], lw=2,
                              label=f"{k} ({(v.classe_funcional == k).sum():,})")
                       for k in cores if (v.classe_funcional == k).any()],
              loc="lower right", fontsize=8, frameon=False)
    fecha(fig, ax, f"Hierarquia viaria do OSM, {args.recorte} ({len(v):,} trechos)",
          "vias_hierarquia.png", credito)

    # 2. faixas
    fig, ax = plt.subplots(figsize=(11, 11))
    base(ax)
    sem_f = v[v.faixas.isna()]
    sem_f.plot(ax=ax, color="#e8e8e8", linewidth=0.15, zorder=2)
    com_f = v[v.faixas.notna()].copy()
    if len(com_f):
        com_f["faixas_cl"] = com_f.faixas.clip(upper=6)
        com_f.plot(ax=ax, column="faixas_cl", cmap="viridis", linewidth=1.0, legend=True,
                   zorder=3, legend_kwds={"label": "faixas (lanes), truncado em 6",
                                          "shrink": 0.45})
    fecha(fig, ax,
          f"Numero de faixas: {len(com_f):,} de {len(v):,} trechos preenchidos "
          f"({100*len(com_f)/max(len(v),1):.1f}%)",
          "vias_faixas.png", credito + " Cinza claro: trecho SEM a tag lanes.")

    # 3. velocidade regulamentada
    fig, ax = plt.subplots(figsize=(11, 11))
    base(ax)
    v[v.velocidade_regulamentada.isna()].plot(ax=ax, color="#e8e8e8", linewidth=0.15, zorder=2)
    cv = v[v.velocidade_regulamentada.notna()]
    if len(cv):
        cv.plot(ax=ax, column="velocidade_regulamentada", cmap="plasma", linewidth=1.1,
                legend=True, zorder=3,
                legend_kwds={"label": "maxspeed (km/h)", "shrink": 0.45})
    fecha(fig, ax,
          f"Velocidade regulamentada: {len(cv):,} de {len(v):,} trechos "
          f"({100*len(cv)/max(len(v),1):.1f}%)",
          "vias_velocidade.png",
          credito + " Cinza claro: trecho SEM a tag maxspeed. Valor implicito nao foi preenchido.")

    # 4. semaforos
    if c is not None:
        fig, ax = plt.subplots(figsize=(11, 11))
        base(ax)
        v[v.classe_funcional.isin(MOTORIZADAS)].plot(ax=ax, color="#dddddd", linewidth=0.2,
                                                     zorder=2)
        sem = c[c.tipo == "semaforo"]
        outros = c[c.tipo.isin(["pare", "de_a_preferencia", "radar"])]
        if len(outros):
            outros.plot(ax=ax, color="#4575b4", markersize=2, zorder=3, alpha=0.5)
        if len(sem):
            sem.plot(ax=ax, color="#d73027", markersize=7, zorder=4)
        ax.legend(handles=[
            Line2D([], [], marker="o", color="none", markerfacecolor="#d73027", markersize=7,
                   label=f"semaforo ({len(sem):,})"),
            Line2D([], [], marker="o", color="none", markerfacecolor="#4575b4", markersize=4,
                   label=f"pare, preferencia, radar ({len(outros):,})")],
            loc="lower right", fontsize=8, frameon=False)
        fecha(fig, ax, f"Sinalizacao semaforica no OSM, {args.recorte}", "semaforos.png",
              credito + " Tempo de ciclo e fase nao existem na fonte e nao foram estimados.")

    # 5. transporte publico
    fig, ax = plt.subplots(figsize=(11, 11))
    base(ax)
    v[v.classe_funcional.isin(MOTORIZADAS)].plot(ax=ax, color="#eeeeee", linewidth=0.2, zorder=2)
    leg = []
    par = ctx.get("tp_paradas")
    if par is None and "tp_paradas" in _camadas(gpkg):
        par = gpd.read_file(gpkg, layer="tp_paradas")
    if par is not None and len(par):
        par.plot(ax=ax, color="#1a9850", markersize=2, zorder=3, alpha=0.6)
        leg.append(Line2D([], [], marker="o", color="none", markerfacecolor="#1a9850",
                          markersize=4, label=f"parada do OSM ({len(par):,})"))
    rt = ctx.get("tp_rotas")
    if rt is None and "tp_rotas" in _camadas(gpkg):
        rt = gpd.read_file(gpkg, layer="tp_rotas")
    if rt is not None and len(rt):
        cm = {"onibus": "#2166ac", "metro": "#762a83", "vlt": "#e08214", "bonde": "#e08214",
              "trem": "#000000", "ferry": "#00688b"}
        for m in rt.modo.dropna().unique():
            s = rt[rt.modo == m]
            s.plot(ax=ax, color=cm.get(m, "#333333"), linewidth=1.8, zorder=4)
            leg.append(Line2D([], [], color=cm.get(m, "#333333"), lw=2,
                              label=f"rota {m} ({len(s)})"))
    aq = ctx.get("aquaviario")
    if aq is None and "aquaviario" in _camadas(gpkg):
        aq = gpd.read_file(gpkg, layer="aquaviario")
    if aq is not None and len(aq):
        aq.plot(ax=ax, color="#00688b", linewidth=1.6, linestyle="--", zorder=4)
        leg.append(Line2D([], [], color="#00688b", lw=2, ls="--",
                          label=f"aquaviario ({len(aq)})"))
    if leg:
        ax.legend(handles=leg, loc="lower right", fontsize=8, frameon=False)
    fecha(fig, ax, f"Transporte publico coletivo no OSM, {args.recorte}", "transporte_publico.png",
          credito + " Rota de onibus no OSM e quase inexistente no recorte: ver o relatorio.")


# ------------------------------------------------- mapillary (semaforo por imagem de rua)

# Valores de map feature de semaforo, conferidos na documentacao oficial da Mapillary em
# 01/12/2026 (lista de "points" da API): sao estes sete, e nenhum outro.
MAPILLARY_SEMAFORO = [
    "object--traffic-light--general-single",
    "object--traffic-light--general-upright",
    "object--traffic-light--general-upright-front",
    "object--traffic-light--general-upright-back",
    "object--traffic-light--general-upright-side",
    "object--traffic-light--general-horizontal",
    "object--traffic-light--general-horizontal-front",
    "object--traffic-light--general-horizontal-back",
    "object--traffic-light--general-horizontal-side",
    "object--traffic-light--pedestrians",
    "object--traffic-light--cyclists",
    "object--traffic-light--other",
]
MAPILLARY_URL = "https://graph.mapillary.com/map_features"
MAPILLARY_JANELA_GRAU = 0.02   # medido em 01/12/2026 com a API real: 0,09 e 0,04 grau devolvem HTTP 500
                               # (erro 1, subcodigo 99, apos ~30 s); 0,02 responde 200 em ~23 s. As variantes
                               # -front/-back/-side vieram da resposta real e foram acrescentadas a lista.


def _sem_chave(texto: str) -> str:
    """Censura credencial em texto de erro antes de ele sair. Regra do CLAUDE.md, nascida de um
    vazamento real: a chave viaja na query string e vai junto na mensagem de excecao."""
    t = re.sub(r"(?i)(access_token|apikey|api_key|key|token)=[^&\s\"']+", r"\1=***", str(texto))
    return re.sub(r"\b[A-Za-z0-9_\-]{28,}\b", "***", t)


def mapillary_janelas(bounds, passo=MAPILLARY_JANELA_GRAU):
    minx, miny, maxx, maxy = bounds
    x = minx
    while x < maxx:
        y = miny
        while y < maxy:
            yield (x, y, min(x + passo, maxx), min(y + passo, maxy))
            y += passo
        x += passo


def mapillary_baixar(bounds, token, limite_janelas=None):
    """Baixa map features de semaforo do Mapillary. Devolve lista de dicionarios crus."""
    import urllib.error
    import urllib.parse
    import urllib.request
    saida, erros = [], 0
    janelas = list(mapillary_janelas(bounds))
    if limite_janelas:
        janelas = janelas[:limite_janelas]
    log(f"  Mapillary: {len(janelas)} janelas de {MAPILLARY_JANELA_GRAU} grau")
    for i, bb in enumerate(janelas, 1):
        q = urllib.parse.urlencode({
            "access_token": token,
            "fields": "id,object_value,geometry,first_seen_at,last_seen_at",
            "bbox": ",".join(f"{v:.6f}" for v in bb),
            "object_values": ",".join(MAPILLARY_SEMAFORO),
            "limit": 2000,
        })
        try:
            with urllib.request.urlopen(f"{MAPILLARY_URL}?{q}", timeout=90) as r:
                saida += json.load(r).get("data", [])
        except Exception as e:                                       # noqa: BLE001
            erros += 1
            log(f"  janela {i}: erro {_sem_chave(e)[:160]}")
    log(f"  Mapillary: {len(saida)} feicoes, {erros} janelas com erro")
    return saida


def mapillary_sintetico(gdf_osm, n=400, semente=20261201):
    """Dado sintetico com o MESMO formato da API, para testar o caminho inteiro sem token.
    Gera n pontos: 70% deslocados de um semaforo do OSM (par verdadeiro), 30% em posicao
    aleatoria dentro do recorte (par falso). Serve para provar que o pareamento e as metricas
    funcionam, NAO para medir nada sobre Salvador."""
    rng = np.random.default_rng(semente)
    base = gdf_osm.to_crs(4326)
    if base.empty:
        return []
    idx = rng.integers(0, len(base), size=int(n * 0.7))
    dados = []
    for k, i in enumerate(idx):
        p = base.geometry.iloc[int(i)]
        dx, dy = rng.normal(0, 8e-5, 2)              # ~ 9 m de desvio
        dados.append({"id": f"sintetico-{k}", "object_value": MAPILLARY_SEMAFORO[k % 6],
                      "geometry": {"type": "Point", "coordinates": [p.x + dx, p.y + dy]},
                      "first_seen_at": "2024-01-01T00:00:00+0000",
                      "last_seen_at": "2026-01-01T00:00:00+0000"})
    minx, miny, maxx, maxy = base.total_bounds
    for k in range(int(n * 0.3)):
        dados.append({"id": f"sintetico-falso-{k}", "object_value": MAPILLARY_SEMAFORO[k % 6],
                      "geometry": {"type": "Point",
                                   "coordinates": [float(rng.uniform(minx, maxx)),
                                                   float(rng.uniform(miny, maxy))]},
                      "first_seen_at": "2024-01-01T00:00:00+0000",
                      "last_seen_at": "2026-01-01T00:00:00+0000"})
    return dados


def etapa_mapillary(args, ctx) -> None:
    import geopandas as gpd
    import shapely.geometry as sgeom
    gpkg = ctx["gpkg"]
    c = ctx.get("controle")
    if c is None:
        c = gpd.read_file(gpkg, layer="controle_trafego")
        ctx["controle"] = c
    sem_osm = c[c.tipo == "semaforo"].copy()

    token = os.environ.get("MAPILLARY_TOKEN") or os.environ.get("MAPILLARY_ACCESS_TOKEN")
    sintetico = args.mapillary_sintetico or not token
    if sintetico and not args.mapillary_sintetico:
        log("  sem MAPILLARY_TOKEN no ambiente: rodando o modulo com dado SINTETICO")
    if sintetico:
        crus = mapillary_sintetico(sem_osm)
        origem = "SINTETICO (teste do modulo, sem valor de medicao)"
    else:
        bounds = ctx["recorte_geo"].to_crs(4326).total_bounds
        bb_env = os.environ.get("MAPILLARY_BBOX")   # "minlon,minlat,maxlon,maxlat": restringe a busca
        if bb_env:
            bounds = [float(v) for v in bb_env.split(",")]
            # a comparacao com o OSM passa a valer so dentro do mesmo retangulo, senao o OSM de fora
            # do retangulo entraria como "sem par" e derrubaria a concordancia artificialmente
            caixa = gpd.GeoSeries([sgeom.box(*bounds)], crs=4326).to_crs(sem_osm.crs).iloc[0]
            sem_osm = sem_osm[sem_osm.within(caixa)].copy()
            log(f"  Mapillary restrito ao retangulo {bounds}; semaforos OSM no retangulo: {len(sem_osm)}")
        crus = mapillary_baixar(bounds, token, args.mapillary_max_janelas)
        origem = "Mapillary map_features (API graph.mapillary.com)"
    if not crus:
        log("  nenhuma feicao: nada a gravar")
        return
    geoms = [sgeom.shape(d["geometry"]) for d in crus]
    g = gpd.GeoDataFrame({
        "mapillary_id": [str(d.get("id")) for d in crus],
        "object_value": [d.get("object_value") for d in crus],
        "visto_primeiro": [str(d.get("first_seen_at"))[:10] for d in crus],
        "visto_ultimo": [str(d.get("last_seen_at"))[:10] for d in crus],
    }, geometry=geoms, crs=4326).to_crs(args.crs)
    rec = ctx["recorte_geo"].to_crs(args.crs).union_all()
    g = g[g.within(rec)].copy()
    coluna_fonte(g, "object_value", origem, g["visto_ultimo"],
                 "baixa (sintetico)" if sintetico else "media (deteccao automatica em imagem)")
    g["sintetico"] = sintetico
    g = _marcar_zona(g, ctx, args)
    gravar(g, gpkg, "semaforos_mapillary",
           f"Semaforos do Mapillary. Origem: {origem}. " + ATRIBUICAO_MAPILLARY)

    # concordancia com o OSM nos tres raios. Concordancia NAO e prova: as duas fontes podem
    # errar junto, e a Mapillary so ve o que a camera passou.
    linhas = []
    for raio in RAIOS_PAREAMENTO_M:
        j = gpd.sjoin_nearest(sem_osm[["osm_id", "geometry"]], g[["mapillary_id", "geometry"]],
                              how="left", max_distance=raio, distance_col="d")
        a = j.dropna(subset=["mapillary_id"]).osm_id.nunique()
        k = gpd.sjoin_nearest(g[["mapillary_id", "geometry"]], sem_osm[["osm_id", "geometry"]],
                              how="left", max_distance=raio, distance_col="d")
        b = k.dropna(subset=["osm_id"]).mapillary_id.nunique()
        linhas.append({"raio_m": raio, "semaforos_osm": len(sem_osm),
                       "osm_com_par_mapillary": a,
                       "pct_osm_com_par": round(100 * a / max(len(sem_osm), 1), 1),
                       "semaforos_mapillary": len(g), "mapillary_com_par_osm": b,
                       "pct_mapillary_com_par": round(100 * b / max(len(g), 1), 1),
                       "principal": raio == 30, "origem": origem})
    df = pd.DataFrame(linhas)
    tabela_simples(gpkg, "semaforos_osm_x_mapillary", df,
                   "Concordancia entre OSM e Mapillary por raio. Concordancia entre duas fontes "
                   "nao e prova de existencia: mede co-localizacao, nao identidade.")
    log("\n" + df.drop(columns="origem").to_string(index=False))


# ------------------------------------------------- validacao contra fonte comercial

# Correspondencia declarada entre a classe funcional do OSM e o functionalClass da HERE (1 = via
# de maior importancia, 5 = menor). E uma convencao nossa para poder comparar; nao e tabela
# publicada pela HERE.
HERE_CLASSE = {"estrutural": 1, "arterial": 2, "coletora": 3, "local": 4, "servico": 5}
# FRC do TomTom: FRC0 = motorway, ... FRC6 = other.
TOMTOM_FRC = {"estrutural": 0, "arterial": 2, "coletora": 3, "local": 5, "servico": 6}


def _http_json(url, timeout=40):
    import urllib.request
    with urllib.request.urlopen(url, timeout=timeout) as r:
        return json.load(r)


def _ler_env(nome, caminho="~/TransportMCP/.env"):
    """Le UMA credencial do .env sem imprimir o valor e sem exportar para o ambiente global."""
    if os.environ.get(nome):
        return os.environ[nome]
    p = Path(os.path.expanduser(caminho))
    if not p.exists():
        return None
    for ln in p.read_text(encoding="utf-8", errors="replace").splitlines():
        ln = ln.strip()
        if ln.startswith(nome + "="):
            return ln.split("=", 1)[1].strip().strip('"').strip("'")
    return None


def _span_predominante(secoes, chave):
    """Valor de span que cobre a maior extensao da rota.
    Conferido no RETORNO REAL da HERE em 01/12/2026, nao suposto: a Routing v8 devolve
    speedLimit (em m/s) e functionalClass (1 a 5) dentro de `spans`, e so devolve spans se o
    pedido incluir `return=polyline` (sem isso, erro E605013 "Spans requested but no polyline
    requested"). Quando `length` e pedido, cada span traz a propria extensao; e o peso certo."""
    soma = {}
    for sec in secoes:
        for sp in sec.get("spans") or []:
            if chave not in sp:
                continue
            soma[sp[chave]] = soma.get(sp[chave], 0) + sp.get("length", 1)
    return max(soma, key=soma.get) if soma else None


def etapa_validacao(args, ctx) -> None:
    """Amostra estratificada de trechos conferida contra HERE e TomTom. NAO grava valor por
    trecho: so a contagem de concordancia, que e o que a decisao de 01/12/2026 permite."""
    import time
    import urllib.parse

    import geopandas as gpd
    gpkg = ctx["gpkg"]
    v = ctx.get("vias")
    if v is None:
        v = gpd.read_file(gpkg, layer="vias")
        ctx["vias"] = v
    chave_here = _ler_env("HERE_API_KEY")
    chave_tt = _ler_env("TOMTOM_API_KEY")
    log(f"  credenciais encontradas: HERE={'sim' if chave_here else 'nao'}, "
        f"TomTom={'sim' if chave_tt else 'nao'} (valor nunca impresso)")
    if not chave_here and not chave_tt:
        log("  nenhuma credencial: etapa abortada sem gastar cota")
        return

    # amostra: por classe funcional, trechos longos o bastante para a rota os seguir
    cota = {"estrutural": 30, "arterial": 30, "coletora": 40, "local": 40, "servico": 10}
    rng = np.random.default_rng(args.semente)
    alvo = v[(v.classe_funcional.isin(cota)) & (v.extensao_m >= args.amostra_min_m)].copy()
    pedacos = []
    for cl, n in cota.items():
        s = alvo[alvo.classe_funcional == cl]
        if s.empty:
            continue
        k = min(n, len(s))
        pedacos.append(s.iloc[rng.choice(len(s), size=k, replace=False)])
    am = pd.concat(pedacos).to_crs(4326)
    # embaralha antes de truncar, senao o corte derruba sempre as ultimas classes da cota
    am = am.iloc[rng.permutation(len(am))].iloc[:args.amostra]
    log(f"  amostra: {len(am)} trechos "
        + "; ".join(f"{k}={int(n)}" for k, n in am.classe_funcional.value_counts().items()))

    reg = []
    for _, r in am.iterrows():
        linha = r.geometry.geoms[0] if r.geometry.geom_type == "MultiLineString" else r.geometry
        (ax, ay), (bx, by) = linha.coords[0], linha.coords[-1]
        d = {"classe": r.classe_funcional, "osm_sentido": r.sentido,
             "osm_sentido_explicito": bool(r.sentido_explicito_na_fonte),
             "osm_vel": r.velocidade_regulamentada, "osm_len": r.extensao_m}
        if chave_here:
            for rotulo, (o, dst) in (("ab", ((ay, ax), (by, bx))), ("ba", ((by, bx), (ay, ax)))):
                q = urllib.parse.urlencode({
                    "transportMode": "car", "origin": f"{o[0]:.6f},{o[1]:.6f}",
                    "destination": f"{dst[0]:.6f},{dst[1]:.6f}",
                    "return": "polyline,summary",   # spans exigem polyline (erro E605013)
                    "spans": "length,speedLimit,functionalClass", "apiKey": chave_here})
                try:
                    j = _http_json(f"https://router.hereapi.com/v8/routes?{q}")
                    secs = (j.get("routes") or [{}])[0].get("sections", [])
                    d[f"here_len_{rotulo}"] = sum(
                        (s.get("summary") or {}).get("length", 0) for s in secs) or None
                    if rotulo == "ab":
                        sl = _span_predominante(secs, "speedLimit")
                        d["here_vel"] = round(sl * 3.6) if sl else None
                        d["here_classe"] = _span_predominante(secs, "functionalClass")
                        d["here_tem_speedlimit"] = sl is not None
                except Exception as e:                                # noqa: BLE001
                    d[f"here_erro_{rotulo}"] = _sem_chave(e)[:120]
                time.sleep(args.pausa_s)
        if chave_tt:
            mx, my = linha.interpolate(0.5, normalized=True).y, \
                linha.interpolate(0.5, normalized=True).x
            q = urllib.parse.urlencode({"point": f"{mx:.6f},{my:.6f}", "unit": "KMPH",
                                        "key": chave_tt})
            try:
                j = _http_json("https://api.tomtom.com/traffic/services/4/flowSegmentData/"
                               f"absolute/10/json?{q}")
                f = j.get("flowSegmentData", {})
                d["tt_frc"] = f.get("frc")
                d["tt_fluxo_livre"] = f.get("freeFlowSpeed")
            except Exception as e:                                    # noqa: BLE001
                d["tt_erro"] = _sem_chave(e)[:120]
            time.sleep(args.pausa_s)
        reg.append(d)
    br = pd.DataFrame(reg)

    # --- criterios, todos declarados
    res = []
    mesma_rota = (br.get("here_len_ab").notna()
                  & (br["here_len_ab"] <= br["osm_len"] * args.tolerancia_rota)) \
        if "here_len_ab" in br else pd.Series(False, index=br.index)
    if "here_len_ab" in br and "here_len_ba" in br:
        ok = br.here_len_ab.notna() & br.here_len_ba.notna() & mesma_rota
        razao = br.here_len_ba / br.here_len_ab
        here_unica = razao > args.razao_desvio
        concorda = ((br.osm_sentido == "mao_unica") & here_unica) | \
                   ((br.osm_sentido == "mao_dupla") & (~here_unica))
        for rotulo, sub in (("todos", ok), ("so sentido explicito no OSM",
                                            ok & br.osm_sentido_explicito)):
            res.append({"fonte": "HERE Routing v8", "atributo": "sentido", "recorte_do_teste": rotulo,
                        "casos_comparaveis": int(sub.sum()),
                        "concordam": int((concorda & sub).sum()),
                        "pct_concordancia": round(100 * (concorda & sub).sum()
                                                  / max(int(sub.sum()), 1), 1)})
    if "here_vel" in br:
        sub = br.here_vel.notna() & br.osm_vel.notna() & mesma_rota
        ig = (br.here_vel == br.osm_vel) & sub
        prox = (br.here_vel - br.osm_vel).abs().le(10) & sub
        res.append({"fonte": "HERE Routing v8", "atributo": "velocidade regulamentada (igual)",
                    "recorte_do_teste": "OSM e HERE com valor",
                    "casos_comparaveis": int(sub.sum()), "concordam": int(ig.sum()),
                    "pct_concordancia": round(100 * ig.sum() / max(int(sub.sum()), 1), 1)})
        res.append({"fonte": "HERE Routing v8",
                    "atributo": "velocidade regulamentada (ate 10 km/h de diferenca)",
                    "recorte_do_teste": "OSM e HERE com valor",
                    "casos_comparaveis": int(sub.sum()), "concordam": int(prox.sum()),
                    "pct_concordancia": round(100 * prox.sum() / max(int(sub.sum()), 1), 1)})
        res.append({"fonte": "HERE Routing v8", "atributo": "a HERE devolveu speedLimit",
                    "recorte_do_teste": "amostra inteira", "casos_comparaveis": len(br),
                    "concordam": int(br.get("here_tem_speedlimit", pd.Series(dtype=bool)).sum()),
                    "pct_concordancia": round(
                        100 * br.get("here_tem_speedlimit", pd.Series(dtype=bool)).sum()
                        / max(len(br), 1), 1)})
    if "here_classe" in br:
        esperado = br.classe.map(HERE_CLASSE)
        sub = br.here_classe.notna() & esperado.notna() & mesma_rota
        ig = (br.here_classe == esperado) & sub
        prox = (br.here_classe - esperado).abs().le(1) & sub
        res.append({"fonte": "HERE Routing v8", "atributo": "classe funcional (exata)",
                    "recorte_do_teste": "correspondencia declarada no script",
                    "casos_comparaveis": int(sub.sum()), "concordam": int(ig.sum()),
                    "pct_concordancia": round(100 * ig.sum() / max(int(sub.sum()), 1), 1)})
        res.append({"fonte": "HERE Routing v8", "atributo": "classe funcional (ate 1 de diferenca)",
                    "recorte_do_teste": "correspondencia declarada no script",
                    "casos_comparaveis": int(sub.sum()), "concordam": int(prox.sum()),
                    "pct_concordancia": round(100 * prox.sum() / max(int(sub.sum()), 1), 1)})
    if "tt_frc" in br:
        frc = br.tt_frc.astype(str).str.extract(r"FRC(\d)")[0].astype(float)
        esperado = br.classe.map(TOMTOM_FRC)
        sub = frc.notna() & esperado.notna()
        prox = (frc - esperado).abs().le(1) & sub
        res.append({"fonte": "TomTom Flow Segment Data", "atributo": "FRC (ate 1 de diferenca)",
                    "recorte_do_teste": "correspondencia declarada no script",
                    "casos_comparaveis": int(sub.sum()), "concordam": int(prox.sum()),
                    "pct_concordancia": round(100 * prox.sum() / max(int(sub.sum()), 1), 1)})
    est = pd.DataFrame(res)
    for c in ("here_erro_ab", "here_erro_ba", "tt_erro"):
        if c in br:
            n = br[c].notna().sum()
            if n:
                log(f"  {c}: {n} casos. Exemplo censurado: {br[c].dropna().iloc[0]}")
    tabela_simples(gpkg, "validacao_comercial", est,
                   "SO A ESTATISTICA de concordancia com HERE e TomTom. Nenhum valor por trecho "
                   "dessas fontes foi gravado, por decisao de 01/12/2026. Criterios no script: "
                   f"rota aceita se a extensao da HERE <= {args.tolerancia_rota} x a do trecho; "
                   f"mao unica se a volta ficar > {args.razao_desvio} x a ida.")
    csv = ctx["destino"] / f"validacao_comercial_{datetime.now():%Y%m%d}.csv"
    est.to_csv(csv, index=False)
    log("\n" + est.to_string(index=False))
    log(f"  estatistica tambem em {csv}")
    ctx["validacao"] = est


# ----------------------------------------------------------------------- fontes municipais
# Etapa generica para dado publicado por orgao MUNICIPAL (prefeitura, autarquia de transito).
# Dirigida por um manifesto JSON, para servir a qualquer municipio sem tocar no codigo. O manifesto
# declara, por fonte: o que e, URL, formato, data, licenca ou termo e o tipo de tratamento. Nenhuma
# licenca aberta e presumida: dado publico de orgao publico e registrado como tal.

FM_TIPOS_LOGRADOURO = {
    "AV": "AVENIDA", "AVE": "AVENIDA", "AVN": "AVENIDA", "AVENIDA": "AVENIDA",
    "R": "RUA", "RUA": "RUA", "TV": "TRAVESSA", "TRAV": "TRAVESSA", "TRAVESSA": "TRAVESSA",
    "PC": "PRACA", "PCA": "PRACA", "PRACA": "PRACA", "LRG": "LARGO", "LARGO": "LARGO",
    "AL": "ALAMEDA", "ALAMEDA": "ALAMEDA", "EST": "ESTRADA", "ESTR": "ESTRADA",
    "ESTRADA": "ESTRADA", "ROD": "RODOVIA", "RODOVIA": "RODOVIA", "LADEIRA": "LADEIRA",
    "LD": "LADEIRA", "VIA": "VIA", "VIADUTO": "VIADUTO", "VD": "VIADUTO",
    "MARGINAL": "MARGINAL", "ROTULA": "ROTULA", "CAMINHO": "CAMINHO", "BECO": "BECO",
    "PARQUE": "PARQUE", "CONJUNTO": "CONJUNTO", "LOTEAMENTO": "LOTEAMENTO", "VILA": "VILA",
}
FM_TITULOS = {
    "PROF": "PROFESSOR", "PROFA": "PROFESSORA", "DR": "DOUTOR", "DRA": "DOUTORA",
    "ENG": "ENGENHEIRO", "ENGO": "ENGENHEIRO", "PRES": "PRESIDENTE", "GEN": "GENERAL",
    "CEL": "CORONEL", "CAP": "CAPITAO", "MAJ": "MAJOR", "SGT": "SARGENTO", "ALM": "ALMIRANTE",
    "MAL": "MARECHAL", "GOV": "GOVERNADOR", "PE": "PADRE", "STA": "SANTA", "STO": "SANTO",
    "SRA": "SENHORA", "JR": "JUNIOR", "VER": "VEREADOR", "DES": "DESEMBARGADOR",
    "MIN": "MINISTRO", "CONS": "CONSELHEIRO", "MONS": "MONSENHOR", "VISC": "VISCONDE",
    "BRG": "BRIGADEIRO", "REIT": "REITOR",
}
FM_PREPOSICOES = {"DE", "DA", "DO", "DAS", "DOS", "E", "D"}


def fm_sem_acento(t: str) -> str:
    import unicodedata
    return "".join(c for c in unicodedata.normalize("NFKD", str(t))
                   if not unicodedata.combining(c))


def fm_normaliza(nome) -> str:
    """Nome canonico de logradouro: sem acento, maiusculo, sem pontuacao, tipo e titulo expandidos.

    E a chave de casamento entre a fonte oficial, que escreve "Av. Prof. Magalhaes Neto", e o OSM,
    que escreve "Avenida Professor Magalhaes Neto".
    """
    if nome is None or str(nome).strip() == "" or str(nome).lower() == "nan":
        return ""
    t = fm_sem_acento(nome).upper().replace("'", " ").replace("`", " ")
    t = re.sub(r"[^A-Z0-9 ]+", " ", t)
    t = re.sub(r"\s+", " ", t).strip()
    saida = []
    for i, p in enumerate(t.split(" ")):
        if i == 0 and p in FM_TIPOS_LOGRADOURO:
            saida.append(FM_TIPOS_LOGRADOURO[p])
        else:
            saida.append(FM_TITULOS.get(p, p))
    return " ".join(saida)


def fm_nucleo(nome) -> str:
    """Nome sem o tipo de logradouro e sem preposicao. Usado so para SUGERIR candidato ao audito
    manual, nunca para casar automaticamente: "Rua X" e "Avenida X" podem ser vias diferentes."""
    t = fm_normaliza(nome)
    if not t:
        return ""
    ps = t.split(" ")
    if ps[0] in set(FM_TIPOS_LOGRADOURO.values()):
        ps = ps[1:]
    return " ".join(p for p in ps if p not in FM_PREPOSICOES)


def fm_aglomera(gdf, raio_m: float):
    """Rotula os trechos em grupos espacialmente contiguos (uniao com folga de raio_m).
    Serve para detectar homonimo: o mesmo nome em partes distantes da cidade."""
    import geopandas as gpd
    if len(gdf) == 0:
        return pd.Series([], dtype="int64")
    partes = list(gpd.GeoSeries(gdf.geometry.buffer(raio_m), crs=gdf.crs).union_all().geoms) \
        if hasattr(gdf.geometry.buffer(raio_m).union_all(), "geoms") \
        else [gdf.geometry.buffer(raio_m).union_all()]
    grupos = gpd.GeoDataFrame({"grupo": range(len(partes))}, geometry=partes, crs=gdf.crs)
    j = gpd.sjoin(gdf[["geometry"]], grupos, how="left", predicate="intersects")
    return j.groupby(level=0).grupo.min()


def fm_casar_logradouros(vias, tabela, campo_nome, equivalencias=None, raio_homonimo=400.0):
    """Casa cada logradouro de uma tabela oficial com os trechos do OSM, por nome normalizado.

    Duas regras, nesta ordem, e nada alem delas:
      1. casamento EXATO do nome normalizado;
      2. casamento MANUAL AUDITADO, so para os pares escritos no manifesto (lista `equivalencias`),
         cada um com a justificativa que o acompanha.
    O nucleo do nome (sem tipo e sem preposicao) NAO casa automaticamente: so entra no relatorio de
    candidatos, para o audito manual decidir. Devolve (pares, auditoria).
    """
    equivalencias = equivalencias or []
    v = vias.copy()
    v["_norm"] = v.nome.map(fm_normaliza)
    v["_nuc"] = v.nome.map(fm_nucleo)
    por_norm = {k: g for k, g in v[v._norm != ""].groupby("_norm")}
    por_nuc = {k: g for k, g in v[v._nuc != ""].groupby("_nuc")}
    mapa_manual = {}
    for eq in equivalencias:
        mapa_manual[fm_normaliza(eq["oficial"])] = eq

    pares, auditoria = [], []
    for _, r in tabela.iterrows():
        oficial = str(r[campo_nome])
        nn, nuc = fm_normaliza(oficial), fm_nucleo(oficial)
        tipo, alvo, just = None, None, ""
        if nn in por_norm:
            tipo, alvo = "exato", por_norm[nn]
        elif nn in mapa_manual:
            eq = mapa_manual[nn]
            alvo_norm = fm_normaliza(eq["osm"])
            if alvo_norm in por_norm:
                tipo, alvo, just = "manual auditado", por_norm[alvo_norm], eq.get("justificativa", "")
            else:
                just = f"equivalencia declarada para '{eq['osm']}', que nao existe no OSM do recorte"
        cand = sorted(set(por_nuc[nuc].nome.dropna())) if nuc in por_nuc else []
        linha = dict(r)
        linha.update({"nome_normalizado": nn, "casamento": tipo or "nao casado",
                      "justificativa": just,
                      "candidatos_por_nucleo": "; ".join(cand[:6]),
                      "trechos_casados": 0, "km_casados": 0.0, "grupos_espaciais": 0,
                      "bairros": ""})
        if alvo is not None:
            grupos = fm_aglomera(alvo, raio_homonimo)
            ng = int(grupos.nunique())
            linha["trechos_casados"] = len(alvo)
            linha["km_casados"] = round(alvo.extensao_m.sum() / 1000, 3)
            linha["grupos_espaciais"] = ng
            linha["bairros"] = "; ".join(sorted({str(b) for b in alvo.get("bairro", [])
                                                 if b and str(b) != "nan"}))
            for osm_id, ext, gr in zip(alvo.osm_id, alvo.extensao_m,
                                       grupos.reindex(alvo.index).fillna(-1)):
                p = dict(r)
                p.update({"osm_id": int(osm_id), "extensao_m": float(ext),
                          "casamento": tipo, "nome_osm": alvo.nome.iloc[0],
                          "grupo_espacial": int(gr), "grupos_espaciais": ng})
                pares.append(p)
        auditoria.append(linha)
    return pd.DataFrame(pares), pd.DataFrame(auditoria)


def fm_fonte_limite_velocidade(args, ctx, f, base: Path, registro: list) -> None:
    """Fonte do tipo `limite_velocidade_por_logradouro`: lista oficial de limite por logradouro.

    Grava `vias_limite_oficial` (um registro por trecho casado) SEM TOCAR em
    velocidade_regulamentada do OSM, e mede a concordancia entre as duas em trechos e em km.
    """
    import geopandas as gpd
    gpkg = ctx["gpkg"]
    vias = ctx["vias"]
    alvo = f.get("municipio_alvo") or ctx.get("fm_municipio_alvo")
    v = vias[vias.classe_funcional.isin(MOTORIZADAS)]
    if alvo:
        v = v[v.municipio == alvo]
    v = v.copy()
    log(f"  universo de casamento: {len(v)} trechos motorizados"
        + (f" em {alvo}" if alvo else "") + f", {v.extensao_m.sum()/1000:,.1f} km")

    tab = pd.read_csv(base / f["arquivo"])
    campo_obs = f.get("campo_observacao")
    marca_zona = f.get("marca_zona", "zona|entorno")
    e_zona = tab[campo_obs].fillna("").str.contains(marca_zona, case=False) if campo_obs \
        else pd.Series(False, index=tab.index)
    zonas, ruas = tab[e_zona].copy(), tab[~e_zona].copy()

    pares, aud = fm_casar_logradouros(v, ruas, f["campo_logradouro"],
                                      f.get("equivalencias"), f.get("raio_homonimo_m", 400.0))
    lim = f["campo_limite"]
    if len(pares):
        pares = pares.rename(columns={lim: "maxspeed_oficial", f["campo_logradouro"]: "logradouro_oficial"})
        pares["maxspeed_oficial_fonte"] = f["fonte"]
        pares["maxspeed_oficial_data"] = f["data"]
        # conf cai para baixa quando o mesmo nome aparece em partes distantes da cidade: nao se
        # sabe a qual delas o limite oficial se refere, e supor seria inventar.
        pares["maxspeed_oficial_conf"] = pares.casamento.map(
            {"exato": "alta", "manual auditado": "media"}).fillna("baixa")
        pares.loc[pares.grupos_espaciais > 1, "maxspeed_oficial_conf"] = "baixa"
        pares["homonimo_suspeito"] = pares.grupos_espaciais > 1
        osm = vias.set_index("osm_id")
        pares["maxspeed_osm"] = pares.osm_id.map(osm.velocidade_regulamentada)
        pares["hierarquia"] = pares.osm_id.map(osm.hierarquia)
        pares["classe_funcional"] = pares.osm_id.map(osm.classe_funcional)
        pares["diferenca_kmh"] = pares.maxspeed_osm - pares.maxspeed_oficial
        geo = vias.set_index("osm_id").geometry
        g = gpd.GeoDataFrame(pares, geometry=pares.osm_id.map(geo).values, crs=vias.crs)
        gravar(g, gpkg, f.get("camada", "vias_limite_oficial"),
               f"Limite de velocidade OFICIAL por trecho, de {f['fonte']} ({f['data']}). "
               "NAO sobrescreve velocidade_regulamentada do OSM: as duas convivem para que a "
               "divergencia seja mensuravel. maxspeed_oficial_conf: alta = nome casou exato; "
               "media = casamento manual auditado. " + f.get("licenca", ""))
        ctx["fm_limite_oficial"] = g

        com = pares[pares.maxspeed_osm.notna()]
        conc = pd.DataFrame([{
            "trechos_com_limite_oficial": len(pares),
            "km_com_limite_oficial": round(pares.extensao_m.sum() / 1000, 2),
            "trechos_com_maxspeed_no_osm": len(com),
            "km_com_maxspeed_no_osm": round(com.extensao_m.sum() / 1000, 2),
            "cobertura_do_osm_pct": round(100 * len(com) / max(len(pares), 1), 1),
            "cobertura_do_osm_km_pct": round(
                100 * com.extensao_m.sum() / max(pares.extensao_m.sum(), 1e-9), 1),
            "iguais": int((com.diferenca_kmh == 0).sum()),
            "iguais_pct": round(100 * (com.diferenca_kmh == 0).sum() / max(len(com), 1), 1),
            "iguais_km_pct": round(100 * com.extensao_m[com.diferenca_kmh == 0].sum()
                                   / max(com.extensao_m.sum(), 1e-9), 1),
            "ate_10_kmh": int((com.diferenca_kmh.abs() <= 10).sum()),
            "ate_10_kmh_pct": round(100 * (com.diferenca_kmh.abs() <= 10).sum() / max(len(com), 1), 1),
            "osm_acima_do_oficial": int((com.diferenca_kmh > 0).sum()),
            "osm_abaixo_do_oficial": int((com.diferenca_kmh < 0).sum()),
        }])
        tabela_simples(gpkg, "limite_oficial_concordancia", conc,
                       "Concordancia entre a velocidade regulamentada do OSM e o limite oficial do "
                       "orgao municipal, nos trechos em que as duas existem. Em trechos e em km.")
        ctx["fm_concordancia"] = conc
        div = (com[com.diferenca_kmh != 0]
               .groupby(["logradouro_oficial", "maxspeed_oficial", "maxspeed_osm"])
               .agg(trechos=("osm_id", "size"), km=("extensao_m", lambda x: round(x.sum() / 1000, 2)))
               .reset_index().sort_values("km", ascending=False))
        tabela_simples(gpkg, "limite_oficial_divergencias", div,
                       "Divergencias entre OSM e limite oficial, por logradouro e par de valores. "
                       "Divergencia nao e necessariamente erro do OSM: pode ser o OSM guardando o "
                       "limite anterior a readequacao, ou trecho da via fora do trecho readequado.")
        ctx["fm_divergencias"] = div

    tabela_simples(gpkg, "limite_oficial_auditoria", aud,
                   "Auditoria do casamento de nome, uma linha por logradouro da fonte oficial. "
                   "casamento: exato, manual auditado ou nao casado. candidatos_por_nucleo lista o "
                   "que o nucleo do nome sugeriu, para leitura humana; nucleo NAO casa sozinho. "
                   "grupos_espaciais > 1 e suspeita de homonimo em pontos distantes da cidade.")
    ctx["fm_auditoria"] = aud

    if len(zonas):
        z = zonas.copy()
        z["situacao"] = "nao espacializada"
        z["motivo"] = ("zona ou entorno sem poligono publicado pelo orgao. Nao foi atribuida a "
                       "nenhum trecho: atribuir por nome do bairro ou a olho seria inventar dado.")
        z["fonte"] = f["fonte"]
        z["data"] = f["data"]
        tabela_simples(gpkg, "limite_oficial_zonas_nao_espacializadas", z,
                       "Zonas da fonte oficial (zona 30, regiao de transito calmo, entorno de "
                       "equipamento) que NAO entraram na base por falta de poligono publico.")
        ctx["fm_zonas"] = z

    registro.append({
        "id": f["id"], "o_que_e": f["o_que_e"], "url": f.get("url", ""),
        "formato": f.get("formato", ""), "data": f["data"],
        "licenca_ou_termo": f.get("licenca", ""),
        "entrou_na_base": "sim, camada " + f.get("camada", "vias_limite_oficial"),
        "observacao": (f"{len(ruas)} logradouros e {len(zonas)} zonas na fonte; "
                       f"{int((aud.casamento != 'nao casado').sum())} logradouros casados com o OSM"),
    })


def fm_fonte_pontos(args, ctx, f, base: Path, registro: list) -> None:
    """Fonte do tipo `pontos`: camada de ponto do orgao municipal (fiscalizacao eletronica, etc.).

    Grava a camada e, quando pedido, cruza com os tipos de controle_trafego do OSM nos raios
    padrao, medindo precisao e revocacao em cada sentido.
    """
    import geopandas as gpd
    gpkg = ctx["gpkg"]
    arq = base / f["arquivo"]
    if arq.suffix.lower() == ".csv":
        d = pd.read_csv(arq)
        g = gpd.GeoDataFrame(d, geometry=gpd.points_from_xy(d[f.get("campo_lon", "lon")],
                                                            d[f.get("campo_lat", "lat")]),
                             crs="EPSG:4326")
    else:
        g = gpd.read_file(arq)
    g = g.to_crs(args.crs)
    rec = ctx["recorte_geo"].to_crs(args.crs).union_all()
    fora = int((~g.within(rec)).sum())
    g = g[g.within(rec)].copy()
    camada = f.get("camada", "fm_" + f["id"])
    gravar(g, gpkg, camada,
           f"{f['o_que_e']}. Fonte: {f['fonte']} ({f['data']}). {f.get('licenca', '')}")
    ctx.setdefault("fm_pontos", {})[f["id"]] = g

    tipos = f.get("cruzar_com_controle") or []
    if tipos:
        c = ctx.get("controle")
        if c is None:
            c = gpd.read_file(gpkg, layer="controle_trafego")
            ctx["controle"] = c
        linhas = []
        for tipo in tipos:
            osmp = c[c.tipo == tipo]
            if ctx.get("fm_municipio_alvo") and "municipio" in osmp.columns:
                osmp = osmp[osmp.municipio == ctx["fm_municipio_alvo"]]
            for raio in RAIOS_PAREAMENTO_M:
                j = gpd.sjoin_nearest(g[["geometry"]].reset_index(), osmp[["osm_id", "geometry"]],
                                      how="left", max_distance=raio, distance_col="dist_m")
                of = j.dropna(subset=["osm_id"])["index"].nunique()
                k = gpd.sjoin_nearest(osmp[["osm_id", "geometry"]], g[["geometry"]].reset_index(),
                                      how="left", max_distance=raio, distance_col="dist_m")
                om = k.dropna(subset=["index"]).osm_id.nunique()
                linhas.append({
                    "fonte_municipal": f["id"], "tipo_no_osm": tipo, "raio_m": raio,
                    "pontos_oficiais": len(g), "oficiais_com_par_no_osm": of,
                    "revocacao_do_osm_pct": round(100 * of / max(len(g), 1), 1),
                    "pontos_osm": len(osmp), "osm_com_par_no_oficial": om,
                    "precisao_do_osm_pct": round(100 * om / max(len(osmp), 1), 1),
                    "principal": raio == 30,
                })
        cruz = pd.DataFrame(linhas)
        tabela_simples(gpkg, f"fm_{f['id']}_x_osm", cruz,
                       f"Cruzamento de {f['o_que_e']} com o controle de trafego do OSM, por tipo e "
                       "raio, com 30 m como medida principal. Pareamento por distancia mede "
                       "proximidade, nao identidade.")
        ctx.setdefault("fm_cruzamentos", {})[f["id"]] = cruz

    registro.append({
        "id": f["id"], "o_que_e": f["o_que_e"], "url": f.get("url", ""),
        "formato": f.get("formato", ""), "data": f["data"],
        "licenca_ou_termo": f.get("licenca", ""),
        "entrou_na_base": f"sim, camada {camada}",
        "observacao": f"{len(g)} pontos no recorte" + (f"; {fora} fora do recorte" if fora else ""),
    })


def fm_fonte_geometria(args, ctx, f, base: Path, registro: list) -> None:
    """Fonte do tipo `geometria`: qualquer camada vetorial do orgao municipal, gravada como esta."""
    import geopandas as gpd
    gpkg = ctx["gpkg"]
    g = gpd.read_file(base / f["arquivo"]).to_crs(args.crs)
    camada = f.get("camada", "fm_" + f["id"])
    gravar(g, gpkg, camada,
           f"{f['o_que_e']}. Fonte: {f['fonte']} ({f['data']}). {f.get('licenca', '')}")
    ctx.setdefault("fm_geometria", {})[f["id"]] = g
    registro.append({
        "id": f["id"], "o_que_e": f["o_que_e"], "url": f.get("url", ""),
        "formato": f.get("formato", ""), "data": f["data"],
        "licenca_ou_termo": f.get("licenca", ""),
        "entrou_na_base": f"sim, camada {camada}",
        "observacao": f"{len(g)} feicoes",
    })


def fm_fonte_tabela(args, ctx, f, base: Path, registro: list) -> None:
    """Fonte do tipo `tabela`: dado agregado sem geometria (sinistro por logradouro, extensao de
    ciclovia por trecho, boletim de fluidez). Entra como tabela, sem fingir georreferenciamento."""
    gpkg = ctx["gpkg"]
    d = pd.read_csv(base / f["arquivo"])
    nome = f.get("camada", "fm_" + f["id"])
    tabela_simples(gpkg, nome, d,
                   f"{f['o_que_e']}. Fonte: {f['fonte']} ({f['data']}). {f.get('licenca', '')}")
    ctx.setdefault("fm_tabelas", {})[f["id"]] = d
    registro.append({
        "id": f["id"], "o_que_e": f["o_que_e"], "url": f.get("url", ""),
        "formato": f.get("formato", ""), "data": f["data"],
        "licenca_ou_termo": f.get("licenca", ""),
        "entrou_na_base": f"sim, tabela {nome}",
        "observacao": f"{len(d)} linhas, sem geometria",
    })


def fm_fonte_nao_entrou(args, ctx, f, base: Path, registro: list) -> None:
    """Fonte conferida que NAO entra na base. Fica registrada com o motivo, porque a ausencia
    tambem e resultado: quem abrir a base depois precisa saber o que foi procurado e nao existia."""
    registro.append({
        "id": f["id"], "o_que_e": f["o_que_e"], "url": f.get("url", ""),
        "formato": f.get("formato", ""), "data": f.get("data", ""),
        "licenca_ou_termo": f.get("licenca", ""),
        "entrou_na_base": "nao",
        "observacao": f.get("motivo", "sem motivo declarado no manifesto"),
    })


def fm_fonte_atributo_por_logradouro(args, ctx, f, base: Path, registro: list) -> None:
    """Fonte do tipo `atributo_por_logradouro`: qualquer atributo oficial declarado por nome de
    logradouro (area de restricao de circulacao, trecho de obra, regulamentacao de estacionamento).

    Usa o mesmo casamento de nome do limite de velocidade, com a mesma auditoria, e grava uma
    camada de linha com os campos declarados no manifesto. Nao mexe em atributo do OSM.
    """
    import geopandas as gpd
    gpkg = ctx["gpkg"]
    vias = ctx["vias"]
    alvo = f.get("municipio_alvo") or ctx.get("fm_municipio_alvo")
    v = vias[vias.classe_funcional.isin(MOTORIZADAS)] if f.get("so_motorizadas", True) else vias
    if alvo:
        v = v[v.municipio == alvo]
    # filtro_bairro restringe o universo de casamento a um bairro: e o que resolve homonimo quando
    # a propria fonte diz a que bairro a regra se aplica (area de restricao, por exemplo).
    if f.get("filtro_bairro"):
        v = v[v.bairro.isin([f["filtro_bairro"]] if isinstance(f["filtro_bairro"], str)
                            else f["filtro_bairro"])]
    log(f"  universo de casamento: {len(v)} trechos")
    tab = pd.read_csv(base / f["arquivo"])
    pares, aud = fm_casar_logradouros(v.copy(), tab, f["campo_logradouro"],
                                      f.get("equivalencias"), f.get("raio_homonimo_m", 400.0))
    camada = f.get("camada", "fm_" + f["id"])
    if len(pares):
        pares["atributo_fonte"] = f["fonte"]
        pares["atributo_data"] = f["data"]
        geo = vias.set_index("osm_id").geometry
        g = gpd.GeoDataFrame(pares, geometry=pares.osm_id.map(geo).values, crs=vias.crs)
        gravar(g, gpkg, camada,
               f"{f['o_que_e']}. Casamento por nome de logradouro contra o OSM. Fonte: "
               f"{f['fonte']} ({f['data']}). {f.get('licenca', '')}")
        ctx.setdefault("fm_atributos", {})[f["id"]] = g
    tabela_simples(gpkg, camada + "_auditoria", aud,
                   f"Auditoria do casamento de nome de {f['o_que_e']}.")
    registro.append({
        "id": f["id"], "o_que_e": f["o_que_e"], "url": f.get("url", ""),
        "formato": f.get("formato", ""), "data": f["data"],
        "licenca_ou_termo": f.get("licenca", ""),
        "entrou_na_base": (f"sim, camada {camada}" if len(pares) else "nao, nenhum nome casou"),
        "observacao": (f"{len(tab)} logradouros na fonte; "
                       f"{int((aud.casamento != 'nao casado').sum())} casados; "
                       f"{len(pares)} trechos"),
    })


FM_DISPATCH = {
    "limite_velocidade_por_logradouro": fm_fonte_limite_velocidade,
    "atributo_por_logradouro": fm_fonte_atributo_por_logradouro,
    "pontos": fm_fonte_pontos,
    "geometria": fm_fonte_geometria,
    "tabela": fm_fonte_tabela,
    "nao_entrou": fm_fonte_nao_entrou,
}


def etapa_fontes_municipais(args, ctx) -> None:
    """Incorpora dado publicado por orgao municipal, conforme um manifesto JSON.

    Nao roda sem --fontes-municipais: e etapa generica e so faz sentido com o manifesto do
    municipio em questao. O manifesto declara, por fonte, o que e, URL, formato, data, licenca ou
    termo e o tipo. Cada fonte conferida fica na tabela `fontes_municipais`, inclusive as que NAO
    entraram na base, com o motivo.
    """
    import geopandas as gpd
    if not args.fontes_municipais:
        log("  sem --fontes-municipais: etapa ignorada (e generica, precisa do manifesto)")
        return
    man_path = Path(args.fontes_municipais).expanduser()
    man = json.loads(man_path.read_text(encoding="utf-8"))
    base = man_path.parent
    gpkg = ctx["gpkg"]
    ctx["fm_municipio_alvo"] = man.get("municipio_alvo")
    if ctx.get("vias") is None:
        ctx["vias"] = gpd.read_file(gpkg, layer="vias")
    if ctx.get("recorte_geo") is None:
        ctx["recorte_geo"] = gpd.read_file(gpkg, layer="recorte")
    log(f"  manifesto: {man_path} | {len(man['fontes'])} fontes | "
        f"municipio alvo: {ctx['fm_municipio_alvo'] or '(todo o recorte)'}")

    registro = []
    for f in man["fontes"]:
        tipo = f.get("tipo", "nao_entrou")
        if tipo not in FM_DISPATCH:
            log(f"  fonte {f['id']}: tipo desconhecido '{tipo}', ignorada")
            continue
        log(f"  fonte {f['id']} ({tipo})")
        FM_DISPATCH[tipo](args, ctx, f, base, registro)

    reg = pd.DataFrame(registro)
    tabela_simples(gpkg, "fontes_municipais", reg,
                   "Registro das fontes de orgao municipal conferidas nesta base: o que e, URL, "
                   "formato, data, licenca ou termo e se entrou na base. Dado publico de orgao "
                   "publico e registrado como tal: NENHUMA licenca aberta e presumida aqui.")
    ctx["fontes_municipais"] = reg
    log("  fontes municipais:\n" + reg[["id", "entrou_na_base", "observacao"]].to_string(index=False))


def _camadas(gpkg: Path) -> set[str]:
    con = sqlite3.connect(gpkg)
    try:
        return {r[0] for r in con.execute("SELECT table_name FROM gpkg_contents")}
    finally:
        con.close()


# ----------------------------------------------------------------------------- principal

ETAPAS = ["recorte", "extrair", "vias", "controle", "transporte", "gtfs", "fontes_municipais",
          "completude", "mapas", "mapillary", "validacao"]
ETAPAS_PADRAO = ETAPAS[:9]   # mapillary e validacao so entram quando pedidas: dependem de API


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--recorte", required=True, help="nome curto do recorte (vira pasta de saida)")
    p.add_argument("--crs", required=True, type=int,
                   help="EPSG do projeto. Definido por projeto, nunca por estado. "
                        "Salvador e RMS: 31984")
    p.add_argument("--ibge", help="codigos IBGE de municipio, separados por virgula")
    p.add_argument("--poligono", help="arquivo de poligono do recorte (alternativa a --ibge)")
    p.add_argument("--setores", help="malha de setores censitarios do IBGE (GPKG ou SHP) para "
                                     "recorte por codigo e agregacao por zona")
    p.add_argument("--pbf", required=True, help=".osm.pbf do Geofabrik, em disco LOCAL")
    p.add_argument("--gtfs", help="GTFS (zip ou pasta) para a comparacao de transporte publico")
    p.add_argument("--saida", default="/mnt/nvme_lexar/datasets_sig/rede_aberta")
    p.add_argument("--mapas-dir", default=None, help="pasta dos PNG (padrao: <saida>/<recorte>/mapas)")
    p.add_argument("--tmp", default=None, help="pasta de trabalho (padrao: <saida>/<recorte>/tmp)")
    p.add_argument("--folga-m", type=float, default=200.0,
                   help="folga do recorte em metro, para nao cortar via de borda")
    p.add_argument("--idade-max-dias", type=int, default=45,
                   help="recusa o extrato do Geofabrik acima desta idade")
    p.add_argument("--etapas", default=",".join(ETAPAS_PADRAO),
                   help="etapas a rodar, em ordem: " + ",".join(ETAPAS)
                        + " (padrao: todas menos mapillary e validacao)")
    p.add_argument("--fontes-municipais", default=None,
                   help="manifesto JSON das fontes de orgao municipal (etapa fontes_municipais). "
                        "Sem ele a etapa nao faz nada: e generica e depende do manifesto do "
                        "municipio")
    p.add_argument("--mapillary-sintetico", action="store_true",
                   help="roda a etapa mapillary com dado sintetico, sem chamar a API")
    p.add_argument("--mapillary-max-janelas", type=int, default=None,
                   help="limita o numero de janelas de bbox pedidas a Mapillary")
    p.add_argument("--amostra", type=int, default=150,
                   help="tamanho maximo da amostra da etapa validacao (gasta cota de API)")
    p.add_argument("--amostra-min-m", type=float, default=120.0,
                   help="extensao minima do trecho para entrar na amostra de validacao")
    p.add_argument("--semente", type=int, default=20261201, help="semente da amostra")
    p.add_argument("--pausa-s", type=float, default=0.12, help="pausa entre chamadas de API")
    p.add_argument("--tolerancia-rota", type=float, default=1.35,
                   help="rota comercial so e comparavel se couber neste multiplo da extensao "
                        "do trecho do OSM")
    p.add_argument("--razao-desvio", type=float, default=1.5,
                   help="volta/ida acima desta razao e lida como mao unica na fonte comercial")
    args = p.parse_args(argv)

    if not args.ibge and not args.poligono:
        p.error("informe --ibge ou --poligono")
    destino = Path(args.saida) / args.recorte
    destino.mkdir(parents=True, exist_ok=True)
    args.mapas_dir = args.mapas_dir or str(destino / "mapas")
    tmp = Path(args.tmp or destino / "tmp")
    tmp.mkdir(parents=True, exist_ok=True)
    gpkg = destino / f"rede_aberta_{args.recorte}.gpkg"
    ctx = {"tmp": tmp, "gpkg": gpkg, "destino": destino}

    pedidas = [e.strip() for e in args.etapas.split(",") if e.strip()]
    desconhecidas = set(pedidas) - set(ETAPAS)
    if desconhecidas:
        p.error(f"etapa desconhecida: {sorted(desconhecidas)}")
    log(f"rede_aberta: recorte={args.recorte} crs=EPSG:{args.crs} saida={gpkg}")
    log(f"etapas: {', '.join(pedidas)}")

    fn = {"recorte": etapa_recorte, "extrair": etapa_extrair, "vias": etapa_vias,
          "controle": etapa_controle, "transporte": etapa_transporte, "gtfs": etapa_gtfs,
          "fontes_municipais": etapa_fontes_municipais,
          "completude": etapa_completude, "mapas": etapa_mapas,
          "mapillary": etapa_mapillary, "validacao": etapa_validacao}
    # etapas posteriores precisam do recorte em memoria; se nao vier da etapa, le do GPKG
    if "recorte" not in pedidas and gpkg.exists():
        import geopandas as gpd
        ctx["recorte_geo"] = gpd.read_file(gpkg, layer="recorte")
        if "zonas" in _camadas(gpkg) and args.setores:
            onde = None if not args.ibge else \
                "CD_MUN IN ('" + "','".join(c.strip() for c in args.ibge.split(",")) + "')"
            ctx["setores"] = gpd.read_file(args.setores, where=onde, columns=[
                "CD_SETOR", "CD_MUN", "NM_MUN", "CD_BAIRRO", "NM_BAIRRO"])
    for e in ETAPAS:
        if e in pedidas:
            log(f"=== etapa {e}")
            fn[e](args, ctx)

    if gpkg.exists():
        cabecalho_licenca(gpkg, args.recorte, args, {
            "fonte_osm_replicacao": ctx.get("osm_carimbo", "nao conferido nesta execucao"),
            "fonte_osm_idade_dias": ctx.get("osm_idade_dias", ""),
            "gtfs_usado": args.gtfs or "nenhum",
            "area_recorte_km2": round(ctx.get("area_km2", 0), 1),
            "raios_de_pareamento_m": str(RAIOS_PAREAMENTO_M),
        })
    log(f"pronto: {gpkg} ({gpkg.stat().st_size/1e6:,.1f} MB)" if gpkg.exists() else "pronto")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
