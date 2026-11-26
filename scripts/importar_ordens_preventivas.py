import shutil
import sqlite3
import sys
from datetime import date, datetime
from pathlib import Path

from openpyxl import load_workbook


BASE = Path(__file__).resolve().parents[1]
DB = BASE / "manutencao.db"
COLUNAS = (
    "origem_linha", "mf", "descricao_maquina", "setor", "plano",
    "servico_mecanico", "servico_eletrico", "nr_eletrica", "nr_mecanica",
    "data_programada", "data_reprogramacao", "tipo_manutencao", "status",
    "data_realizada", "tolerancia_dias", "eletricista", "mecanico",
    "mes_previsto", "os", "link", "situacao", "os_impressa", "familia",
    "grupo", "mf_descricao", "tolerancia_status", "importado_em",
)


def texto(valor):
    if valor is None:
        return None
    if isinstance(valor, float) and valor.is_integer():
        return str(int(valor))
    valor = str(valor).strip()
    return valor or None


def data_iso(valor):
    if isinstance(valor, (datetime, date)):
        return valor.strftime("%Y-%m-%d")
    return texto(valor)


def inteiro(valor):
    if valor in (None, ""):
        return None
    try:
        return int(float(valor))
    except (TypeError, ValueError):
        return None


def principal(arquivo):
    arquivo = Path(arquivo).resolve()
    if not arquivo.exists():
        raise SystemExit(f"Arquivo não encontrado: {arquivo}")
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    backup = DB.with_name(f"manutencao_backup_antes_importar_preventivas_{stamp}.db")
    shutil.copy2(DB, backup)

    wb = load_workbook(arquivo, read_only=True, data_only=True)
    if "Histórico Manutenção" not in wb.sheetnames:
        raise SystemExit("A aba 'Histórico Manutenção' não foi encontrada.")
    ws = wb["Histórico Manutenção"]
    agora = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    registros = []
    for numero, row in enumerate(ws.iter_rows(min_row=2, max_col=25, values_only=True), 2):
        if not texto(row[0]) or texto(row[0]).upper() == "MF":
            continue
        registros.append((
            numero, texto(row[0]), texto(row[1]), texto(row[2]), texto(row[3]),
            texto(row[4]), texto(row[5]), texto(row[6]), texto(row[7]),
            data_iso(row[8]), data_iso(row[9]), texto(row[10]), texto(row[11]),
            data_iso(row[12]), inteiro(row[13]), texto(row[14]), texto(row[15]),
            data_iso(row[16]), texto(row[17]), texto(row[18]), texto(row[19]),
            1 if row[20] is True or texto(row[20]) in ("1", "TRUE", "True") else 0,
            texto(row[22]), texto(row[23]), texto(row[21]), texto(row[24]), agora,
        ))
    wb.close()
    if not registros:
        raise SystemExit("Nenhuma preventiva válida foi encontrada; banco não alterado.")

    conn = sqlite3.connect(DB, timeout=60)
    try:
        existentes = {row[1] for row in conn.execute("PRAGMA table_info(preventiva_ordens_planilha)")}
        for coluna in ("mf_descricao", "tolerancia_status", "observacao"):
            if coluna not in existentes:
                conn.execute(f"ALTER TABLE preventiva_ordens_planilha ADD COLUMN {coluna} TEXT")
        conn.commit()
        conn.execute("BEGIN IMMEDIATE")
        # Observacao e digitada no sistema (nao vem da planilha): preserva por linha de origem.
        observacoes = conn.execute(
            "SELECT origem_linha, observacao FROM preventiva_ordens_planilha "
            "WHERE COALESCE(TRIM(observacao),'')<>''"
        ).fetchall()
        # Preventivas criadas pelo sistema (botão "Criar preventiva") têm origem_linha negativa
        # e não vêm da planilha: ficam preservadas.
        conn.execute("DELETE FROM preventiva_ordens_planilha WHERE origem_linha > 0")
        marcas = ",".join("?" for _ in COLUNAS)
        conn.executemany(
            f"INSERT INTO preventiva_ordens_planilha ({','.join(COLUNAS)}) VALUES ({marcas})",
            registros,
        )
        conn.executemany(
            "UPDATE preventiva_ordens_planilha SET observacao=? WHERE origem_linha=?",
            [(obs, linha) for linha, obs in observacoes],
        )
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    print(f"IMPORTADOS={len(registros)}")
    print(f"BACKUP={backup}")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("Uso: importar_ordens_preventivas.py arquivo.xlsx")
    principal(sys.argv[1])
