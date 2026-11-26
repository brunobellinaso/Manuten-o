"""Gera uma próxima preventiva por MF e tipo usando Mês previsto como referência."""
import argparse
import calendar
import sqlite3
from datetime import date, datetime, timedelta
from pathlib import Path

DB = Path(__file__).resolve().parents[1] / "manutencao.db"
MESES = {"MENSAL": 1, "BIMESTRAL": 2, "TRIMESTRAL": 3, "SEMESTRAL": 6, "ANUAL": 12}


def proxima_referencia(valor, tipo):
    atual = date.fromisoformat(str(valor)[:10])
    if tipo in {"QUINZENAL", "QUINZEMAL"}:
        return (atual + timedelta(days=15)).isoformat()
    meses = MESES.get(tipo)
    if not meses:
        return None
    indice = atual.year * 12 + atual.month - 1 + meses
    ano, mes0 = divmod(indice, 12)
    mes = mes0 + 1
    dia = min(atual.day, calendar.monthrange(ano, mes)[1])
    return date(ano, mes, dia).isoformat()


def gerar(aplicar=False):
    con = sqlite3.connect(DB)
    con.row_factory = sqlite3.Row
    colunas = [r[1] for r in con.execute("PRAGMA table_info(preventiva_ordens_planilha)")]
    copiar = [c for c in colunas if c not in {"id", "origem_linha"}]
    fontes = con.execute("""
        WITH ordenadas AS (
            SELECT p.*, ROW_NUMBER() OVER (
                PARTITION BY UPPER(TRIM(mf)), UPPER(TRIM(tipo_manutencao))
                ORDER BY mes_previsto DESC, id DESC
            ) AS pos
            FROM preventiva_ordens_planilha p
            WHERE LOWER(TRIM(COALESCE(status,'')))='aguardando'
              AND COALESCE(TRIM(mf),'')<>'' AND COALESCE(TRIM(tipo_manutencao),'')<>''
              AND mes_previsto IS NOT NULL
        )
        SELECT * FROM ordenadas WHERE pos=1 ORDER BY mf, tipo_manutencao
    """).fetchall()
    existentes = {
        (str(r[0] or "").strip().upper(), str(r[1] or "").strip().upper(), str(r[2] or "")[:10])
        for r in con.execute("SELECT mf, tipo_manutencao, mes_previsto FROM preventiva_ordens_planilha WHERE mes_previsto IS NOT NULL")
    }
    origem = con.execute("SELECT COALESCE(MAX(origem_linha),0) FROM preventiva_ordens_planilha").fetchone()[0]
    novos, ignorados = [], []
    for fonte in fontes:
        tipo = str(fonte["tipo_manutencao"] or "").strip().upper()
        referencia = proxima_referencia(fonte["mes_previsto"], tipo)
        if not referencia:
            ignorados.append((fonte["mf"], tipo))
            continue
        chave = (str(fonte["mf"]).strip().upper(), tipo, referencia)
        if chave in existentes:
            continue
        origem += 1
        dados = dict(fonte)
        dados.update({"mes_previsto": referencia, "status": "Aguardando",
            "data_programada": None, "data_reprogramacao": None, "data_realizada": None,
            "mecanico": None, "eletricista": None, "os": None, "link": None,
            "situacao": None, "os_impressa": 0,
            "importado_em": datetime.now().isoformat(timespec="seconds")})
        novos.append((origem, *[dados.get(c) for c in copiar]))
    if aplicar and novos:
        marcas = ",".join("?" for _ in range(len(copiar) + 1))
        con.executemany(f"INSERT INTO preventiva_ordens_planilha (origem_linha,{','.join(copiar)}) VALUES ({marcas})", novos)
        con.commit()
    print(f"Novas preventivas: {len(novos)}; tipos não reconhecidos: {len(ignorados)}; aplicado: {aplicar}")
    if ignorados:
        print("Ignorados:", ", ".join(f"{mf}/{tipo or '(vazio)'}" for mf, tipo in ignorados))
    con.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--apply", action="store_true")
    gerar(parser.parse_args().apply)
