"""
REPARTO POR FINCA (AGROCACAY): inductores para dividir el gasto entre CIMARRON y MATALARGA
========================================================================================
En la contabilidad casi todo AGROCACAY está como planta "PTO GAITAN" y buena parte del gasto (administrativo,
financiero, activos, infraestructura) no dice a qué finca corresponde. La app de Campo sí sabe, año por año,
cuánto pesa cada finca. Este motor calcula esos pesos ("inductores") y la app los usa en la pestaña Fincas:

  - arboles        -> árboles del censo de cada finca ese año (censo_arboles)
  - horas          -> horas de trabajo registradas en lotes de cada finca (registros_diarios)
  - horas_maquina  -> horas de labores con tractor / implementos (Tractor, Rotospeed, Rastra, Cincel…)
  - siembra        -> árboles sembrados o resembrados en cada finca ese año (siembra_resiembra)

Guarda dos tablas:
  - agrocacay_lote_finca      (lote, finca)               para pasar a finca lo que ya está cargado a un lote
  - agrocacay_inductores_finca (anio, inductor, finca, valor)

Se corre solo al final de motor_costo_unitario.py, o a mano:   python motor_reparto_fincas.py
"""
import glob
import os
import re
import sqlite3
import zipfile

import pandas as pd

import config as C

FINCAS = ["CIMARRON", "MATALARGA"]
MAQUINA = re.compile(r"TRACTOR|ROTOSPEED|RASTRA|CINCEL|PULVERIZ|GUADAÑADORA|ZANJADORA", re.I)


def _leer_csv(z, nombre, **kw):
    n = next((x for x in z.namelist() if x.replace("\\", "/").endswith(nombre)), None)
    if not n:
        return pd.DataFrame()
    with z.open(n) as f:
        return pd.read_csv(f, low_memory=False, **kw)


def leer_campo(carpeta=None):
    carpeta = carpeta or C.CARPETA_RESPALDOS_CAMPO
    zips = sorted(glob.glob(os.path.join(carpeta, "respaldo_*.zip")))
    if not zips:
        return None
    with zipfile.ZipFile(zips[-1]) as z:
        return {
            "fuente": os.path.basename(zips[-1]),
            "lotes": _leer_csv(z, "principal/csv/lotes_estructura.csv"),
            "censo": _leer_csv(z, "principal/csv/censo_arboles.csv"),
            "siembra": _leer_csv(z, "principal/csv/siembra_resiembra.csv"),
            "cat": _leer_csv(z, "principal/csv/cat_act_ubic.csv"),
            "reg": _leer_csv(z, "principal/csv/registros_diarios.csv",
                             usecols=lambda c_: c_ in ("fecha", "hr_total", "cod_act_ubic")),
        }


def calcular(d):
    lotes = d["lotes"].copy()
    lotes["lote"] = lotes["lote"].astype(str).str.strip().str.upper()
    lotes["finca"] = lotes["finca"].astype(str).str.strip().str.upper()
    lotes = lotes[lotes["finca"].isin(FINCAS)]
    fin = dict(zip(lotes["lote"], lotes["finca"]))
    filas = []

    def agregar(inductor, serie):          # serie indexada por (anio, finca)
        for (a, f), v in serie.items():
            if pd.notna(a) and f in FINCAS and v > 0:
                filas.append(dict(anio=int(a), inductor=inductor, finca=f, valor=float(v)))

    # Árboles del censo por finca y año
    ce = d["censo"].copy()
    ce["finca"] = ce["UBICA"].astype(str).str.strip().str.upper().map(fin)
    ce["v"] = pd.to_numeric(ce["ARBOLES"], errors="coerce")
    agregar("arboles", ce.groupby([pd.to_numeric(ce["AÑO"], errors="coerce"), "finca"])["v"].sum())

    # Árboles sembrados / resembrados
    sr = d["siembra"].copy()
    sr["finca"] = sr["ASIGNACION"].astype(str).str.strip().str.upper().map(fin)
    sr["v"] = pd.to_numeric(sr["TAREA"], errors="coerce")
    agregar("siembra", sr.groupby([pd.to_numeric(sr["AÑO"], errors="coerce"), "finca"])["v"].sum())

    # Horas de trabajo en lotes (y las de máquina)
    cat = d["cat"].drop_duplicates("cod_act_ubic")[["cod_act_ubic", "actividad", "ubicacion"]]
    rg = d["reg"].merge(cat, on="cod_act_ubic", how="left")
    rg["finca"] = rg["ubicacion"].astype(str).str.strip().str.upper().map(fin)
    rg["v"] = pd.to_numeric(rg["hr_total"], errors="coerce")
    rg["anio"] = pd.to_numeric(rg["fecha"].astype(str).str[:4], errors="coerce")
    agregar("horas", rg.groupby(["anio", "finca"])["v"].sum())
    mq = rg[rg["actividad"].astype(str).str.contains(MAQUINA)]
    agregar("horas_maquina", mq.groupby(["anio", "finca"])["v"].sum())

    ind = pd.DataFrame(filas, columns=["anio", "inductor", "finca", "valor"])
    ind["fuente"] = d["fuente"]
    return lotes[["lote", "finca"]].drop_duplicates("lote"), ind


def correr():
    d = leer_campo()
    if d is None:
        print("⚠️ Reparto por finca: no encontré respaldos de la app de Campo.")
        return
    lf, ind = calcular(d)
    con = sqlite3.connect(C.BASE_LOCAL)
    lf.to_sql("agrocacay_lote_finca", con, if_exists="replace", index=False)
    ind.to_sql("agrocacay_inductores_finca", con, if_exists="replace", index=False)
    con.close()
    piv = ind.pivot_table(index="inductor", columns="finca", values="anio", aggfunc=lambda s: f"{s.min()}–{s.max()}")
    print(f"Reparto por finca ({d['fuente']}): {len(lf)} lotes · "
          + " · ".join(f"{i} {piv.loc[i].dropna().iloc[0]}" for i in piv.index))


if __name__ == "__main__":
    correr()
    from subir_a_nube import subir_si_esta_configurada
    subir_si_esta_configurada()
