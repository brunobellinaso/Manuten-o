import sqlite3
import datetime
import os
import shutil
import tempfile
import time
import traceback
from pathlib import Path

BASE = Path(__file__).resolve().parents[1]
DB = BASE / 'manutencao.db'
OUT = BASE / 'backups_planilhas' / 'Backup_Vivo_Chamados_Lista_Mestra.xlsx'
OUT_PLANILHA_CHAMADOS = BASE / 'backups_planilhas' / 'Planilha_Chamados.xlsx'
LOG = BASE / 'backups_planilhas' / 'planilha_chamados.log'
LOCK = BASE / 'backups_planilhas' / '.planilha_chamados.lock'
PENDING = BASE / 'backups_planilhas' / '.planilha_chamados.pending'


def log(message):
    LOG.parent.mkdir(exist_ok=True)
    with LOG.open('a', encoding='utf-8') as fh:
        fh.write(f'{datetime.datetime.now():%Y-%m-%d %H:%M:%S} {message}\n')


def _replace_with_retry(source, target, attempts=30, delay=2):
    last_error = None
    for _ in range(attempts):
        try:
            os.replace(source, target)
            return
        except PermissionError as exc:
            last_error = exc
            time.sleep(delay)
    raise RuntimeError(
        f'Nao foi possivel atualizar {target.name}. Feche a planilha no Excel e tente novamente.'
    ) from last_error


def _copy_atomic(source, target):
    temp = target.with_name(f'.{target.name}.{os.getpid()}.tmp')
    try:
        shutil.copy2(source, temp)
        _replace_with_retry(temp, target)
    finally:
        temp.unlink(missing_ok=True)

def exportar():
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
    from openpyxl.utils import get_column_letter
    OUT.parent.mkdir(exist_ok=True)
    con = sqlite3.connect(str(DB), timeout=60)
    con.row_factory = sqlite3.Row
    con.execute('PRAGMA busy_timeout=60000')
    wb = Workbook()
    wb.remove(wb.active)

    def write_sheet(name, sql):
        ws = wb.create_sheet(name)
        rows = con.execute(sql).fetchall()
        headers = list(rows[0].keys()) if rows else []
        ws.append(headers)
        for r in rows:
            ws.append([r[h] for h in headers])
        return ws

    meta = wb.create_sheet('Controle')
    meta.append(['Campo', 'Valor'])
    meta.append(['Gerado em', datetime.datetime.now().strftime('%d/%m/%Y %H:%M:%S')])
    meta.append(['Banco origem', str(DB)])
    meta.append(['Total Chamados', con.execute('select count(*) from ordens_servico').fetchone()[0]])
    meta.append(['Total Lista Mestra', con.execute('select count(*) from equipamentos').fetchone()[0]])
    meta.append(['Planilha principal', str(OUT_PLANILHA_CHAMADOS)])
    meta.append(['Uso', 'Espelho principal dos chamados do sistema. Atualizado automaticamente apos inclusoes, edicoes e importacoes.'])

    write_sheet('Chamados', """
    SELECT os.id, os.numero AS numero_os, os.data_abertura, os.status, os.equipe, os.tecnico_responsavel,
           COALESCE(os.solicitante_historico, sol.nome) AS solicitante,
           COALESCE(os.mf_historico, eq.codigo) AS mf,
           COALESCE(os.equipamento_historico, eq.nome) AS equipamento,
           COALESCE(os.setor_historico, st.nome, eq.local_setor) AS local_setor,
           os.tipo, os.prioridade, os.descricao AS solicitado,
           os.data_execucao, os.inicio_execucao, os.concluido_em, os.descricao_execucao,
           os.custo, os.criado_em, os.atualizado_em, os.criado_por, os.is_historico,
           os.equipamento_id, os.setor_id, os.solicitante_id, os.executor_id,
           os.prazo, os.lider_validador_id, os.data_validacao, os.motivo_reprovacao,
           os.plano_preventivo_id, os.empresa_executante, os.solicitante_historico,
           os.mf_historico, os.equipamento_historico, os.setor_historico,
           os.origem_integracao, os.origem_importado_em
    FROM ordens_servico os
    LEFT JOIN equipamentos eq ON eq.id=os.equipamento_id
    LEFT JOIN setores st ON st.id=COALESCE(os.setor_id, eq.setor_id)
    LEFT JOIN colaboradores sol ON sol.id=os.solicitante_id
    ORDER BY CAST(NULLIF(LTRIM(os.numero,'0'),'') AS INTEGER) DESC, os.id DESC
    """)
    write_sheet('Lista Mestra', """
    SELECT e.id, e.codigo AS mf, e.nome AS equipamento, e.fabricante, e.modelo, e.numero_serie,
           e.fabrica, COALESCE(s.nome,e.local_setor) AS setor, e.local_setor,
           e.status, e.tipo_manutencao, e.controla_horimetro, e.controla_vazao_gas,
           e.controla_nr13, e.controla_identificacao, e.mf_critica,
           e.familia, e.grupo, e.area_responsavel, e.valor_aquisicao,
           e.data_instalacao, e.data_fora_de_uso, e.data_sucateamento,
           e.observacoes, e.criado_em, e.atualizado_em
    FROM equipamentos e
    LEFT JOIN setores s ON s.id=e.setor_id
    ORDER BY e.codigo, e.nome
    """)
    write_sheet('Historico OS', """
    SELECT * FROM (
        SELECT h.id, COALESCE(os.numero, b.numero) AS numero_os, h.os_id,
               h.status_anterior, h.status_novo, h.usuario_id, u.nome AS usuario,
               h.observacao, h.criado_em
        FROM os_historico h
        LEFT JOIN ordens_servico os ON os.id=h.os_id
        LEFT JOIN os_integracao_bloqueios b ON b.os_id=h.os_id
        LEFT JOIN usuarios u ON u.id=h.usuario_id
        UNION ALL
        SELECT h.id, h.numero_os, h.os_id, h.status_anterior, h.status_novo,
               h.usuario_id, u.nome AS usuario, h.observacao, h.criado_em
        FROM os_historico_excluidos h
        LEFT JOIN usuarios u ON u.id=h.usuario_id
    ) ORDER BY criado_em DESC, id DESC
    """)
    write_sheet('Fotos OS', """
    SELECT f.id, os.numero AS numero_os, f.os_id, f.tipo, f.descricao, f.arquivo, f.enviado_por, f.criado_em
    FROM os_fotos f
    LEFT JOIN ordens_servico os ON os.id=f.os_id
    ORDER BY f.id DESC
    """)
    write_sheet('Pecas OS', """
    SELECT p.id, os.numero AS numero_os, p.os_id, p.descricao, p.quantidade, p.unidade,
           p.custo_unitario, p.custo_total
    FROM os_pecas p
    LEFT JOIN ordens_servico os ON os.id=p.os_id
    ORDER BY p.id DESC
    """)
    write_sheet('Auditoria Chamados', """
    SELECT a.id, os.numero AS numero_os, a.tabela, a.registro_id, a.acao, a.campo,
           a.valor_anterior, a.valor_novo, a.usuario_id, u.nome AS usuario, a.criado_em
    FROM audit_trail a
    LEFT JOIN ordens_servico os ON os.id=a.registro_id AND a.tabela='ordens_servico'
    LEFT JOIN usuarios u ON u.id=a.usuario_id
    WHERE a.tabela IN ('ordens_servico','os_historico','os_fotos','os_pecas')
    ORDER BY a.id DESC
    """)
    write_sheet('Bloqueios Integracao', """
    SELECT b.numero AS numero_os, b.excluido_em, b.usuario_id, u.nome AS usuario, b.motivo
    FROM os_integracao_bloqueios b
    LEFT JOIN usuarios u ON u.id=b.usuario_id
    ORDER BY CAST(NULLIF(LTRIM(b.numero,'0'),'') AS INTEGER) DESC
    """)
    write_sheet('Chamados Excluidos', """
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
           json_extract(b.dados_json, '$.descricao_execucao') AS descricao_execucao,
           COALESCE(json_extract(b.dados_json, '$.custo'), 0) AS custo,
           COALESCE(json_extract(b.dados_json, '$.criado_em'), b.excluido_em) AS criado_em,
           b.excluido_em, b.usuario_id AS excluido_por_id, u.nome AS excluido_por, b.motivo
    FROM os_integracao_bloqueios b
    LEFT JOIN usuarios u ON u.id=b.usuario_id
    ORDER BY CAST(NULLIF(LTRIM(b.numero,'0'),'') AS INTEGER) DESC
    """)
    ws = wb.create_sheet('Resumo Status')
    ws.append(['Status', 'Quantidade'])
    for r in con.execute('select status, count(*) quantidade from ordens_servico group by status order by quantidade desc'):
        ws.append([r['status'], r['quantidade']])

    for sh in wb.worksheets:
        sh.freeze_panes = 'A2'
        if sh.max_column:
            for cell in sh[1]:
                cell.font = Font(bold=True, color='FFFFFF')
                cell.fill = PatternFill('solid', fgColor='0B2D5B')
                cell.alignment = Alignment(horizontal='center', vertical='center')
        thin = Side(style='thin', color='D7E2F0')
        for row in sh.iter_rows():
            for cell in row:
                cell.border = Border(top=thin, left=thin, right=thin, bottom=thin)
                cell.alignment = Alignment(vertical='center', wrap_text=True)
        for col in range(1, sh.max_column + 1):
            letter = get_column_letter(col)
            max_len = max((len(str(cell.value or '')) for cell in sh[letter][:min(sh.max_row, 200)]), default=10)
            sh.column_dimensions[letter].width = min(max(max_len + 2, 10), 55)
        if sh.max_row and sh.max_column:
            sh.auto_filter.ref = sh.dimensions
    fd, temp_name = tempfile.mkstemp(prefix='.Planilha_Chamados_', suffix='.xlsx', dir=OUT.parent)
    os.close(fd)
    temp_path = Path(temp_name)
    try:
        wb.save(temp_path)
        _replace_with_retry(temp_path, OUT_PLANILHA_CHAMADOS)
        _copy_atomic(OUT_PLANILHA_CHAMADOS, OUT)
    finally:
        temp_path.unlink(missing_ok=True)
        con.rollback()
        con.close()
    return OUT_PLANILHA_CHAMADOS


def exportar_serializado():
    """Agrupa pedidos simultaneos sem perder alteracoes feitas durante a exportacao."""
    OUT.parent.mkdir(exist_ok=True)
    PENDING.touch()
    deadline = time.time() + 300

    while time.time() < deadline:
        try:
            fd = os.open(LOCK, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            os.write(fd, f'{os.getpid()} {time.time()}'.encode('ascii'))
            os.close(fd)
            break
        except FileExistsError:
            try:
                if time.time() - LOCK.stat().st_mtime > 600:
                    LOCK.unlink(missing_ok=True)
                    continue
            except OSError:
                pass
            time.sleep(1)
    else:
        raise RuntimeError('Tempo excedido aguardando outra exportacao da Planilha_Chamados')

    try:
        while PENDING.exists():
            PENDING.unlink(missing_ok=True)
            exportar()
            log(f'OK atualizada: {OUT_PLANILHA_CHAMADOS}')
        return OUT_PLANILHA_CHAMADOS
    except Exception as exc:
        PENDING.touch()
        log(f'ERRO {exc}\n{traceback.format_exc()}')
        raise
    finally:
        LOCK.unlink(missing_ok=True)

if __name__ == '__main__':
    try:
        print(exportar_serializado())
    except Exception:
        raise
