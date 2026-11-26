"""Sincroniza novas O.S. da tabela corporativa dbo.MANUTENCAO com o SGM local.

O SQL Server é acessado exclusivamente com SELECT. Registros locais existentes
nunca têm os campos operacionais sobrescritos, preservando as edições do usuário.
"""
import logging
import os
import re
import sqlite3
import subprocess
import sys
import threading
from datetime import date, datetime
from pathlib import Path

import pyodbc
from dotenv import dotenv_values

BASE_DIR = Path(__file__).resolve().parents[2]
SYSTEM_DIR = Path(__file__).resolve().parents[4]
DB_LOCAL = BASE_DIR / 'manutencao.db'
ENV_FILES = (
    SYSTEM_DIR / '.env',
    SYSTEM_DIR.parent / 'SISTEMA - Felipe' / 'sistema' / '.env',
    SYSTEM_DIR.parent / 'SISTEMA - Felipe' / '.env',
)
LOG_FILE = BASE_DIR / 'sql_manutencao_sync.log'
SOURCE = 'sqlserver:sesuite.dbo.MANUTENCAO'
SYNC_START_DATE = date(2026, 9, 2)
_stop_event = threading.Event()
_started = False


def _logger():
    log = logging.getLogger('sql_manutencao_sync')
    if not log.handlers:
        handler = logging.FileHandler(LOG_FILE, encoding='utf-8')
        handler.setFormatter(logging.Formatter('%(asctime)s %(levelname)s %(message)s'))
        log.addHandler(handler)
        log.setLevel(logging.INFO)
    return log


def _numero(valor):
    if valor is None:
        return ''
    texto = str(valor).strip().upper()
    match = re.fullmatch(r'0*(\d+)[CS]?', texto)
    if match:
        return str(int(match.group(1)))
    try:
        return str(int(float(valor)))
    except (TypeError, ValueError):
        return texto


def _mf_key(valor):
    return re.sub(r'[^0-9A-Z]', '', str(valor or '').upper()).replace('MF', '', 1)


def _hora(valor):
    digitos = re.sub(r'\D', '', str(valor or ''))[:6].zfill(6)
    return f'{digitos[:2]}:{digitos[2:4]}:{digitos[4:6]}'


def _data(valor):
    if isinstance(valor, (datetime, date)):
        return valor.strftime('%Y-%m-%d')
    texto = str(valor or '').strip()[:10]
    for formato in ('%Y-%m-%d', '%d/%m/%Y'):
        try:
            return datetime.strptime(texto, formato).strftime('%Y-%m-%d')
        except ValueError:
            pass
    return datetime.now().strftime('%Y-%m-%d')


def _connection_string():
    cfg = {}
    env_usado = None
    for candidato in ENV_FILES:
        valores = dotenv_values(candidato) if candidato.exists() else {}
        if valores.get('DB_USER') and valores.get('DB_PASSWORD'):
            cfg = valores
            env_usado = candidato
            break
    usuario, senha = cfg.get('DB_USER'), cfg.get('DB_PASSWORD')
    if not usuario or not senha:
        raise RuntimeError('DB_USER/DB_PASSWORD não preenchidos em nenhum .env autorizado')
    driver = cfg.get('DB_DRIVER') or 'SQL Server'
    servidor = cfg.get('DB_SERVER') or '10.64.10.249,1433'
    banco = cfg.get('DB_DATABASE') or 'sesuite'
    return ';'.join([
        f'DRIVER={{{driver}}}', f'SERVER={servidor}', f'DATABASE={banco}',
        f'UID={usuario}', f'PWD={senha}', 'Encrypt=no', 'Connection Timeout=10',
    ])


def _atualizar_planilha_chamados_async():
    script = BASE_DIR / 'scripts' / 'sync_backup_vivo.py'
    if not script.exists():
        return
    try:
        subprocess.Popen(
            [sys.executable, str(script), '--full'],
            cwd=str(BASE_DIR),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
        )
    except Exception as exc:
        _logger().warning('Falha ao agendar Planilha_Chamados: %s', exc)


def sincronizar_os_sql():
    """Importa apenas O.S. ausentes. Retorna totais sem expor credenciais."""
    log = _logger()
    with pyodbc.connect(_connection_string(), autocommit=False, timeout=10) as remoto:
        cur = remoto.cursor()
        cur.execute("""SELECT os, solicitante, dt_cadastro, hr_cadastro, mf, setor, tipo, descricao, dt_importacao
                       FROM dbo.MANUTENCAO
                       WHERE dt_importacao >= CONVERT(date, '20260902', 112)
                       ORDER BY os""")
        fontes = cur.fetchall()

    local = sqlite3.connect(str(DB_LOCAL), timeout=60)
    local.row_factory = sqlite3.Row
    local.execute('PRAGMA busy_timeout=60000')
    local.execute('PRAGMA foreign_keys=ON')
    # O.S. abertas no próprio SGM (final "S") usam a mesma sequência numérica da fonte,
    # mas são outros chamados: não podem impedir a importação da O.S. "C" de mesmo número.
    def _numeros_da_integracao(sql):
        return {_numero(r[0]) for r in local.execute(sql) if not str(r[0] or '').strip().upper().endswith('S')}
    existentes = _numeros_da_integracao('SELECT numero FROM ordens_servico')
    bloqueadas = _numeros_da_integracao('SELECT numero FROM os_integracao_bloqueios')
    equipamentos = list(local.execute('SELECT id,codigo,nome,setor_id,local_setor FROM equipamentos'))
    por_mf = {_mf_key(e['codigo']): e for e in equipamentos if _mf_key(e['codigo'])}
    generico = por_mf.get('80011094')
    usuario_sistema = local.execute("""SELECT id FROM usuarios
        WHERE ativo=1 ORDER BY CASE WHEN lower(username)='admin' THEN 0 ELSE 1 END, id LIMIT 1""").fetchone()
    if not usuario_sistema:
        local.close()
        raise RuntimeError('Nenhum usuário ativo encontrado para registrar o histórico da integração')
    usuario_sistema_id = usuario_sistema['id']
    inseridas = ignoradas = erros = 0
    agora = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
    try:
        for row in fontes:
            numero = _numero(row.os)
            if not numero or numero in existentes or numero in bloqueadas:
                ignoradas += 1
                continue
            equipamento = por_mf.get(_mf_key(row.mf)) or generico
            if not equipamento:
                erros += 1
                continue
            data_abertura = _data(row.dt_cadastro)
            criado_em = f'{data_abertura} {_hora(row.hr_cadastro)}'
            tipo_fonte = str(row.tipo or '').upper()
            equipe = 'eletricista' if 'ELETR' in tipo_fonte else ('mecânico' if 'MECAN' in tipo_fonte else None)
            descricao = str(row.descricao or '').strip() or 'Solicitação sem descrição'
            solicitante = str(row.solicitante or '').strip() or 'Não informado'
            mf = str(row.mf or '').strip() or equipamento['codigo']
            setor = str(row.setor or '').strip() or equipamento['local_setor']
            numero_local = f'{numero}C'
            cursor = local.execute("""INSERT INTO ordens_servico
                (numero,equipamento_id,setor_id,tipo,equipe,prioridade,descricao,data_abertura,status,
                 criado_em,atualizado_em,solicitante_historico,mf_historico,equipamento_historico,
                 setor_historico,is_historico,origem_integracao,origem_importado_em)
                VALUES (?,?,?,?,?,'normal',?,?,'aberta',?,?,?,?,?,?,0,?,?)""",
                (numero_local, equipamento['id'], equipamento['setor_id'], 'corretiva', equipe,
                 descricao, data_abertura, criado_em, agora, solicitante, mf,
                 equipamento['nome'], setor, SOURCE, str(row.dt_importacao or agora)))
            local.execute("""INSERT INTO os_historico
                (os_id,status_anterior,status_novo,usuario_id,observacao,criado_em)
                VALUES (?,NULL,'aberta',?,'O.S. importada automaticamente de dbo.MANUTENCAO',?)""",
                (cursor.lastrowid, usuario_sistema_id, agora))
            existentes.add(numero)
            inseridas += 1
        local.commit()
    except Exception:
        local.rollback()
        raise
    finally:
        local.close()
    if inseridas:
        _atualizar_planilha_chamados_async()
    if inseridas or erros:
        log.info('Sincronização concluída: fonte=%s inseridas=%s ignoradas=%s erros=%s', len(fontes), inseridas, ignoradas, erros)
    else:
        log.debug('Sincronização sem alterações: fonte=%s ignoradas=%s', len(fontes), ignoradas)
    return {'fonte': len(fontes), 'inseridas': inseridas, 'ignoradas': ignoradas, 'erros': erros}


def _worker(interval_seconds):
    log = _logger()
    _stop_event.wait(20)
    while not _stop_event.is_set():
        try:
            sincronizar_os_sql()
        except Exception as exc:
            log.exception('Falha na sincronização: %s', exc)
        _stop_event.wait(interval_seconds)


def start_sql_os_scheduler(interval_seconds=120):
    global _started
    if _started:
        return
    _started = True
    threading.Thread(target=_worker, args=(interval_seconds,),
                     name='sql-os-scheduler', daemon=True).start()
