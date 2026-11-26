import argparse
import datetime
import json
import re
import sqlite3
import sys
import time
from pathlib import Path

from google.oauth2 import service_account
from googleapiclient.discovery import build


BASE = Path(__file__).resolve().parents[1]
ROOT = BASE.parents[1]
DB = BASE / "manutencao.db"
CONFIG = BASE / "backups_planilhas" / "backup_vivo_google_sheets.json"
CREDS = ROOT / "config" / "google-drive-os.json"
DRIVE_INDEX = BASE / "data" / "drive_os_scans.json"
LOG = BASE / "backups_planilhas" / "backup_vivo_sync.log"
SCOPES = ["https://www.googleapis.com/auth/spreadsheets"]

CHAMADOS_HEADERS = [
    "id", "numero_os", "data_abertura", "status", "equipe", "tecnico_responsavel",
    "solicitante", "mf", "equipamento", "local_setor", "tipo", "prioridade",
    "solicitado", "data_execucao", "inicio_execucao", "concluido_em",
    "descricao_execucao", "custo", "criado_em", "atualizado_em", "criado_por",
    "is_historico", "Abrir no Sistema", "Abrir PDF",
]

HISTORICO_HEADERS = [
    "data_hora", "numero_os", "evento", "status_anterior", "status_novo",
    "campo", "valor_anterior", "valor_novo", "usuario", "detalhes",
    "Abrir no Sistema",
]


CHAMADOS_SQL = """
WITH chamados AS (
SELECT os.id, os.numero AS numero_os, os.data_abertura, os.status, os.equipe, os.tecnico_responsavel,
       COALESCE(os.solicitante_historico, sol.nome) AS solicitante,
       COALESCE(os.mf_historico, eq.codigo) AS mf,
       COALESCE(os.equipamento_historico, eq.nome) AS equipamento,
       COALESCE(os.setor_historico, st.nome, eq.local_setor) AS local_setor,
       os.tipo, os.prioridade, os.descricao AS solicitado,
       os.data_execucao, os.inicio_execucao, os.concluido_em, os.descricao_execucao,
       os.custo, os.criado_em, os.atualizado_em, os.criado_por, os.is_historico
FROM ordens_servico os
LEFT JOIN equipamentos eq ON eq.id=os.equipamento_id
LEFT JOIN setores st ON st.id=COALESCE(os.setor_id, eq.setor_id)
LEFT JOIN colaboradores sol ON sol.id=os.solicitante_id

UNION ALL

SELECT b.os_id AS id, b.numero AS numero_os,
       COALESCE(json_extract(b.dados_json, '$.data_abertura'), b.excluido_em) AS data_abertura,
       'excluido' AS status,
       COALESCE(json_extract(b.dados_json, '$.equipe'), '') AS equipe,
       COALESCE(json_extract(b.dados_json, '$.tecnico_responsavel'), '') AS tecnico_responsavel,
       COALESCE(json_extract(b.dados_json, '$.solicitante'), '') AS solicitante,
       COALESCE(json_extract(b.dados_json, '$.mf'), '') AS mf,
       COALESCE(json_extract(b.dados_json, '$.equipamento'), '') AS equipamento,
       COALESCE(json_extract(b.dados_json, '$.local_setor'), '') AS local_setor,
       COALESCE(json_extract(b.dados_json, '$.tipo'), '') AS tipo,
       COALESCE(json_extract(b.dados_json, '$.prioridade'), '') AS prioridade,
       COALESCE(json_extract(b.dados_json, '$.solicitado'), b.motivo, '') AS solicitado,
       json_extract(b.dados_json, '$.data_execucao') AS data_execucao,
       json_extract(b.dados_json, '$.inicio_execucao') AS inicio_execucao,
       json_extract(b.dados_json, '$.concluido_em') AS concluido_em,
       json_extract(b.dados_json, '$.descricao_execucao') AS descricao_execucao,
       COALESCE(json_extract(b.dados_json, '$.custo'), 0) AS custo,
       COALESCE(json_extract(b.dados_json, '$.criado_em'), b.excluido_em) AS criado_em,
       b.excluido_em AS atualizado_em,
       COALESCE(json_extract(b.dados_json, '$.criado_por'), b.usuario_id) AS criado_por,
       COALESCE(json_extract(b.dados_json, '$.is_historico'), 0) AS is_historico
FROM os_integracao_bloqueios b
)
SELECT * FROM chamados
{where}
ORDER BY CAST(NULLIF(LTRIM(numero_os,'0'),'') AS INTEGER) DESC, id DESC
"""

HISTORICO_SQL = """
SELECT h.criado_em AS data_hora, COALESCE(os.numero, bloqueio.numero) AS numero_os,
       'historico_status' AS evento, h.status_anterior, h.status_novo,
       '' AS campo, '' AS valor_anterior, '' AS valor_novo,
       COALESCE(u.nome, '') AS usuario, COALESCE(h.observacao, '') AS detalhes,
       os.id AS os_id
FROM os_historico h
LEFT JOIN ordens_servico os ON os.id=h.os_id
LEFT JOIN os_integracao_bloqueios bloqueio ON bloqueio.os_id=h.os_id
LEFT JOIN usuarios u ON u.id=h.usuario_id

UNION ALL

SELECT h.criado_em AS data_hora, h.numero_os,
       'historico_status' AS evento, h.status_anterior, h.status_novo,
       '' AS campo, '' AS valor_anterior, '' AS valor_novo,
       COALESCE(u.nome, '') AS usuario, COALESCE(h.observacao, '') AS detalhes,
       NULL AS os_id
FROM os_historico_excluidos h
LEFT JOIN usuarios u ON u.id=h.usuario_id

UNION ALL

SELECT a.criado_em AS data_hora,
       CASE a.tabela
         WHEN 'ordens_servico' THEN COALESCE(os.numero, bloqueio.numero)
         WHEN 'os_historico' THEN os_h.numero
         WHEN 'os_fotos' THEN os_f.numero
         WHEN 'os_pecas' THEN os_p.numero
         ELSE ''
       END AS numero_os,
       a.acao AS evento, '' AS status_anterior, '' AS status_novo,
       COALESCE(a.campo, '') AS campo,
       COALESCE(a.valor_anterior, '') AS valor_anterior,
       COALESCE(a.valor_novo, '') AS valor_novo,
       COALESCE(u.nome, '') AS usuario,
       'Registro de auditoria: ' || a.tabela AS detalhes,
       CASE a.tabela
         WHEN 'ordens_servico' THEN os.id
         WHEN 'os_historico' THEN os_h.id
         WHEN 'os_fotos' THEN os_f.id
         WHEN 'os_pecas' THEN os_p.id
       END AS os_id
FROM audit_trail a
LEFT JOIN usuarios u ON u.id=a.usuario_id
LEFT JOIN ordens_servico os ON a.tabela='ordens_servico' AND os.id=a.registro_id
LEFT JOIN os_integracao_bloqueios bloqueio ON a.tabela='ordens_servico' AND bloqueio.os_id=a.registro_id
LEFT JOIN os_historico ah ON a.tabela='os_historico' AND ah.id=a.registro_id
LEFT JOIN ordens_servico os_h ON os_h.id=ah.os_id
LEFT JOIN os_fotos af ON a.tabela='os_fotos' AND af.id=a.registro_id
LEFT JOIN ordens_servico os_f ON os_f.id=af.os_id
LEFT JOIN os_pecas ap ON a.tabela='os_pecas' AND ap.id=a.registro_id
LEFT JOIN ordens_servico os_p ON os_p.id=ap.os_id
WHERE a.tabela IN ('ordens_servico','os_historico','os_fotos','os_pecas')
  AND a.acao NOT IN ('insert','editar','excluir')

UNION ALL

SELECT b.excluido_em AS data_hora, b.numero AS numero_os,
       'excluido' AS evento, '' AS status_anterior, '' AS status_novo,
       '' AS campo, '' AS valor_anterior, '' AS valor_novo,
       COALESCE(u.nome, '') AS usuario, COALESCE(b.motivo, '') AS detalhes,
       NULL AS os_id
FROM os_integracao_bloqueios b
LEFT JOIN usuarios u ON u.id=b.usuario_id

ORDER BY data_hora DESC
"""


def log(msg):
    LOG.parent.mkdir(exist_ok=True)
    with LOG.open("a", encoding="utf-8") as f:
        f.write(f"{datetime.datetime.now():%Y-%m-%d %H:%M:%S} {msg}\n")


def cfg():
    return json.loads(CONFIG.read_text(encoding="utf-8-sig"))


def sheets_service():
    creds = service_account.Credentials.from_service_account_file(str(CREDS), scopes=SCOPES)
    return build("sheets", "v4", credentials=creds, cache_discovery=False)


def conn():
    con = sqlite3.connect(str(DB))
    con.row_factory = sqlite3.Row
    return con


def drive_links():
    try:
        return json.loads(DRIVE_INDEX.read_text(encoding="utf-8-sig")).get("files", {})
    except (OSError, ValueError):
        return {}


def chamado_values(row, config, links):
    banco_headers = CHAMADOS_HEADERS[:-2]
    values = [row[h] if row[h] is not None else "" for h in banco_headers]
    sistema_url = str(config.get("sistema_url") or "http://192.168.0.247:8508").rstrip("/")
    match = re.search(r'\d+', str(row["numero_os"] or ''))
    numero_base = str(int(match.group())) if match else ""
    scan = links.get(numero_base, {})
    sistema_link = "" if row["status"] == "excluido" else f'{sistema_url}/os/{row["id"]}'
    return values + [sistema_link, scan.get("url", "")]


def export_local():
    try:
        sys.path.insert(0, str(BASE / "scripts"))
        from export_backup_vivo import exportar_serializado

        exportar_serializado()
    except Exception as exc:
        log(f"ERRO export local: {exc}")


def sync_chamado(numero_os):
    config = cfg()
    sid = config["spreadsheet_id"]
    service = sheets_service()
    sheet = service.spreadsheets().values()
    chamados_sheet_id = get_sheet_id(service, sid, "Chamados")
    ensure_chamados_columns(service, sid, chamados_sheet_id)
    links = drive_links()

    with conn() as con:
        row = con.execute(CHAMADOS_SQL.format(where="WHERE numero_os=?"), (str(numero_os),)).fetchone()
        if not row:
            log(f"OS {numero_os} nao encontrada no banco")
            return False
        values = chamado_values(row, config, links)

    current = sheet.get(spreadsheetId=sid, range="Chamados!A:B").execute().get("values", [])
    target_row = None
    for idx, vals in enumerate(current[1:], start=2):
        if len(vals) >= 2 and str(vals[1]).strip() == str(numero_os).strip():
            target_row = idx
            break

    if target_row:
        sheet.update(
            spreadsheetId=sid,
            range=f"Chamados!A{target_row}:X{target_row}",
            valueInputOption="USER_ENTERED",
            body={"values": [values]},
        ).execute()
    else:
        service.spreadsheets().batchUpdate(
            spreadsheetId=sid,
            body={"requests": [{
                "insertDimension": {
                    "range": {
                        "sheetId": chamados_sheet_id,
                        "dimension": "ROWS",
                        "startIndex": 1,
                        "endIndex": 2,
                    },
                    "inheritFromBefore": False,
                }
            }]},
        ).execute()
        sheet.update(
            spreadsheetId=sid,
            range="Chamados!A2:X2",
            valueInputOption="USER_ENTERED",
            body={"values": [values]},
        ).execute()

    sync_resumo_status(service, sid)
    sync_controle(service, sid)
    sync_historico(service, sid, config)
    log(f"OK OS {numero_os} sincronizada no Google Sheets")
    return True


def sync_todos_chamados():
    config = cfg()
    sid = config["spreadsheet_id"]
    service = sheets_service()
    values_api = service.spreadsheets().values()
    chamados_sheet_id = get_sheet_id(service, sid, "Chamados")
    ensure_chamados_columns(service, sid, chamados_sheet_id)
    links = drive_links()

    with conn() as con:
        rows = con.execute(CHAMADOS_SQL.format(where="")).fetchall()
        values = [chamado_values(row, config, links) for row in rows]

    values_api.clear(spreadsheetId=sid, range="Chamados!A:X").execute()
    values_api.update(
        spreadsheetId=sid,
        range="Chamados!A1:X1",
        valueInputOption="USER_ENTERED",
        body={"values": [CHAMADOS_HEADERS]},
    ).execute()
    chunk_size = 750
    for offset in range(0, len(values), chunk_size):
        chunk = values[offset:offset + chunk_size]
        first_row = offset + 2
        last_row = first_row + len(chunk) - 1
        values_api.update(
            spreadsheetId=sid,
            range=f"Chamados!A{first_row}:X{last_row}",
            valueInputOption="USER_ENTERED",
            body={"values": chunk},
        ).execute()

    sync_resumo_status(service, sid)
    sync_controle(service, sid)
    sync_historico(service, sid, config)
    log(f"OK sincronizacao completa: {len(values)} O.S. no Google Sheets")
    return len(values)


def get_sheet_id(service, sid, title):
    meta = service.spreadsheets().get(spreadsheetId=sid, fields="sheets.properties").execute()
    for sh in meta.get("sheets", []):
        props = sh.get("properties", {})
        if props.get("title") == title:
            return props["sheetId"]
    raise RuntimeError(f"Aba nao encontrada no Google Sheets: {title}")


def ensure_chamados_columns(service, sid, sheet_id):
    metadata = service.spreadsheets().get(
        spreadsheetId=sid,
        fields="sheets.properties(sheetId,gridProperties.columnCount)",
    ).execute()
    current_count = next(
        sheet["properties"].get("gridProperties", {}).get("columnCount", 0)
        for sheet in metadata.get("sheets", [])
        if sheet["properties"].get("sheetId") == sheet_id
    )
    if current_count >= len(CHAMADOS_HEADERS):
        return
    service.spreadsheets().batchUpdate(
        spreadsheetId=sid,
        body={"requests": [{
            "updateSheetProperties": {
                "properties": {
                    "sheetId": sheet_id,
                    "gridProperties": {"columnCount": len(CHAMADOS_HEADERS)},
                },
                "fields": "gridProperties.columnCount",
            }
        }]},
    ).execute()


def ensure_sheet_size(service, sid, sheet_id, min_rows, min_columns):
    metadata = service.spreadsheets().get(
        spreadsheetId=sid,
        fields="sheets.properties(sheetId,gridProperties(rowCount,columnCount))",
    ).execute()
    properties = next(
        sheet["properties"] for sheet in metadata.get("sheets", [])
        if sheet["properties"].get("sheetId") == sheet_id
    )
    grid = properties.get("gridProperties", {})
    row_count = max(grid.get("rowCount", 0), min_rows)
    column_count = max(grid.get("columnCount", 0), min_columns)
    if row_count == grid.get("rowCount", 0) and column_count == grid.get("columnCount", 0):
        return
    service.spreadsheets().batchUpdate(
        spreadsheetId=sid,
        body={"requests": [{
            "updateSheetProperties": {
                "properties": {
                    "sheetId": sheet_id,
                    "gridProperties": {
                        "rowCount": row_count,
                        "columnCount": column_count,
                    },
                },
                "fields": "gridProperties(rowCount,columnCount)",
            }
        }]},
    ).execute()


def sync_historico(service, sid, config):
    sheet_id = get_sheet_id(service, sid, "Historico OS")
    sistema_url = str(config.get("sistema_url") or "http://192.168.0.247:8508").rstrip("/")
    with conn() as con:
        rows = con.execute(HISTORICO_SQL).fetchall()
    values = []
    for row in rows:
        values.append([
            row["data_hora"] or "", row["numero_os"] or "", row["evento"] or "",
            row["status_anterior"] or "", row["status_novo"] or "", row["campo"] or "",
            row["valor_anterior"] or "", row["valor_novo"] or "", row["usuario"] or "",
            row["detalhes"] or "", f'{sistema_url}/os/{row["os_id"]}' if row["os_id"] else "",
        ])
    ensure_sheet_size(service, sid, sheet_id, len(values) + 1, len(HISTORICO_HEADERS))
    values_api = service.spreadsheets().values()
    values_api.clear(spreadsheetId=sid, range="'Historico OS'!A:K").execute()
    values_api.update(
        spreadsheetId=sid,
        range="'Historico OS'!A1:K1",
        valueInputOption="USER_ENTERED",
        body={"values": [HISTORICO_HEADERS]},
    ).execute()
    chunk_size = 750
    for offset in range(0, len(values), chunk_size):
        chunk = values[offset:offset + chunk_size]
        first_row = offset + 2
        last_row = first_row + len(chunk) - 1
        values_api.update(
            spreadsheetId=sid,
            range=f"'Historico OS'!A{first_row}:K{last_row}",
            valueInputOption="USER_ENTERED",
            body={"values": chunk},
        ).execute()


def sort_chamados(service, sid, chamados_sheet_id):
    """Ordena fisicamente a aba por numero_os desc.

    O sortRange do Google pode não mover linhas quando a aba está com filtro/tabela
    presa. Regravar os valores preserva a formatação da área e deixa as O.S. novas
    visíveis no topo, que é o comportamento esperado pelo usuário.
    """
    values_api = service.spreadsheets().values()
    rows = values_api.get(spreadsheetId=sid, range="Chamados!A2:X").execute().get("values", [])
    normalizadas = []
    vistos = set()
    for row in rows:
        row = (row + [""] * len(CHAMADOS_HEADERS))[:len(CHAMADOS_HEADERS)]
        numero = str(row[1]).strip() if len(row) > 1 else ""
        if not numero or numero in vistos:
            continue
        vistos.add(numero)
        normalizadas.append(row)

    def numero_key(row):
        match = re.search(r'\d+', str(row[1] or ''))
        return int(match.group()) if match else -1

    normalizadas.sort(key=numero_key, reverse=True)
    values_api.clear(spreadsheetId=sid, range="Chamados!A2:X").execute()
    if normalizadas:
        values_api.update(
            spreadsheetId=sid,
            range=f"Chamados!A2:X{len(normalizadas) + 1}",
            valueInputOption="USER_ENTERED",
            body={"values": normalizadas},
        ).execute()


def sync_resumo_status(service, sid):
    with conn() as con:
        rows = con.execute(
            """SELECT status, count(*) quantidade FROM (
                   SELECT status FROM ordens_servico
                   UNION ALL SELECT 'excluido' FROM os_integracao_bloqueios
               ) GROUP BY status ORDER BY quantidade DESC"""
        ).fetchall()
    values = [["Status", "Quantidade"]] + [[r["status"], r["quantidade"]] for r in rows]
    service.spreadsheets().values().clear(spreadsheetId=sid, range="Resumo Status!A:B").execute()
    service.spreadsheets().values().update(
        spreadsheetId=sid,
        range="Resumo Status!A1:B" + str(len(values)),
        valueInputOption="USER_ENTERED",
        body={"values": values},
    ).execute()


def sync_controle(service, sid):
    with conn() as con:
        total_os = con.execute("SELECT count(*) FROM ordens_servico").fetchone()[0]
        total_excluidas = con.execute("SELECT count(*) FROM os_integracao_bloqueios").fetchone()[0]
        total_eq = con.execute("SELECT count(*) FROM equipamentos").fetchone()[0]
    values = [
        ["Campo", "Valor"],
        ["Gerado em", datetime.datetime.now().strftime("%d/%m/%Y %H:%M:%S")],
        ["Banco origem", str(DB)],
        ["Chamados ativos", total_os],
        ["Chamados excluídos", total_excluidas],
        ["Total registrado", total_os + total_excluidas],
        ["Total Lista Mestra", total_eq],
        ["Uso", "Backup vivo sincronizado automaticamente pelo sistema."],
    ]
    service.spreadsheets().values().clear(spreadsheetId=sid, range="Controle!A:B").execute()
    service.spreadsheets().values().update(
        spreadsheetId=sid,
        range="Controle!A1:B8",
        valueInputOption="USER_ENTERED",
        body={"values": values},
    ).execute()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--os", dest="numero_os")
    parser.add_argument("--full", action="store_true")
    parser.add_argument("--no-local", action="store_true")
    args = parser.parse_args()

    if args.full:
        sync_todos_chamados()
    elif args.numero_os:
        sync_chamado(args.numero_os)
    if not args.no_local:
        export_local()


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        log(f"ERRO sync: {exc}")
        raise
