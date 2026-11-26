"""MÃ³dulo Chamados de ManutenÃ§Ã£o â€” fluxo completo com dupla checagem"""
import io
import json
import os
import re
import shutil
import subprocess
import tempfile
import unicodedata
import uuid
import zipfile
from html import unescape
from datetime import datetime
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit
from flask import (Blueprint, render_template, request, redirect, url_for,
                   flash, session, send_file, current_app, jsonify, make_response)
from werkzeug.utils import secure_filename
from modules.db import query, execute, now, log_audit, get_db
from modules.auth import login_required, role_required, get_current_user, get_responsavel_setor_ids
from modules.os.drive_scans import aplicar_links_drive
from modules.os.drive_sync import sync_drive_scans

os_bp = Blueprint('os', __name__)

DEFAULT_MECANICOS_EQUIPE = ['Ederson', 'Gabriel', 'Marion', 'Silmar', 'Toni', 'William', 'Mauri', 'Tiago', 'Vitor', 'Terceirizado mec', 'maurizinho']
DEFAULT_ELETRICISTAS_EQUIPE = ['Alex Sandro', 'Jonatan', 'Arno', 'Alan', 'Terceirizado eletrico', 'Lucas', 'Tiago']
OPERADORES_EQUIPE_FILE = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(__file__))), 'data', 'operadores_equipe.json')


def _norm_operador_key(valor):
    valor = unicodedata.normalize('NFD', str(valor or '').strip().lower())
    return ''.join(c for c in valor if unicodedata.category(c) != 'Mn')


def _unique_operator_list(values):
    result = []
    seen = set()
    for value in values or []:
        name = str(value or '').strip()
        if not name:
            continue
        key = _norm_operador_key(name)
        if key in seen:
            continue
        seen.add(key)
        result.append(name)
    return result


def carregar_operadores_equipe():
    data = {}
    try:
        if os.path.exists(OPERADORES_EQUIPE_FILE):
            with open(OPERADORES_EQUIPE_FILE, 'r', encoding='utf-8') as fh:
                data = json.load(fh) or {}
    except Exception:
        data = {}
    removidos = {_norm_operador_key(item) for item in data.get('removidos') or []}
    def ativos(values):
        return [item for item in _unique_operator_list(values) if _norm_operador_key(item) not in removidos]
    return {
        'mecânicos': ativos(DEFAULT_MECANICOS_EQUIPE + list(data.get('mecânicos') or data.get('mecanicos') or [])),
        'eletricistas': ativos(DEFAULT_ELETRICISTAS_EQUIPE + list(data.get('eletricistas') or [])),
        'removidos': list(data.get('removidos') or []),
    }


def salvar_operadores_equipe(data):
    os.makedirs(os.path.dirname(OPERADORES_EQUIPE_FILE), exist_ok=True)
    payload = {
        'mecânicos': _unique_operator_list(data.get('mecânicos') or []),
        'eletricistas': _unique_operator_list(data.get('eletricistas') or []),
        'removidos': _unique_operator_list(data.get('removidos') or []),
    }
    with open(OPERADORES_EQUIPE_FILE, 'w', encoding='utf-8') as fh:
        json.dump(payload, fh, ensure_ascii=False, indent=2)
    return payload


def remover_operador_equipe_global(nome):
    operadores = carregar_operadores_equipe()
    chave = _norm_operador_key(nome)
    for key in ('mecânicos', 'eletricistas'):
        operadores[key] = [item for item in operadores.get(key, []) if _norm_operador_key(item) != chave]
    removidos = _unique_operator_list(list(operadores.get('removidos') or []) + [nome])
    operadores['removidos'] = removidos
    return salvar_operadores_equipe(operadores)


def _atualizar_backup_vivo_async(numero_os=None):
    """Atualiza a Planilha_Chamados local e a linha da O.S. no Google Sheets."""
    try:
        base = os.path.dirname(os.path.dirname(os.path.dirname(__file__)))
        script = os.path.join(base, 'scripts', 'sync_backup_vivo.py')
        if os.path.exists(script):
            cmd = [os.sys.executable, script]
            if numero_os:
                cmd.extend(['--os', str(numero_os)])
            else:
                cmd.append('--full')
            cmd.append('--no-local')
            subprocess.Popen(cmd, cwd=base,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                             creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    except Exception:
        pass


@os_bp.route('/digitalizadas/sincronizar-drive', methods=['POST'])
@login_required
@role_required('admin', 'manutencao')
def sincronizar_digitalizadas_drive():
    """Atualiza sob demanda os vÃ­nculos entre PDFs do Drive e chamados."""
    try:
        resultado = sync_drive_scans()
        if resultado.get('status') == 'already_running':
            return jsonify(ok=True, running=True,
                           message='A atualizaÃ§Ã£o do Drive jÃ¡ estÃ¡ em andamento.')
        return jsonify(
            ok=True,
            added=resultado.get('added', 0),
            unidentified=resultado.get('unidentified', 0),
            total=resultado.get('total', 0),
            message=f"Links atualizados: {resultado.get('added', 0)} novo(s).",
        )
    except Exception:
        current_app.logger.exception('Falha na atualizaÃ§Ã£o manual das O.S. do Drive')
        return jsonify(ok=False, message='NÃ£o foi possÃ­vel atualizar os links do Drive.'), 500


def _retorno_lista(valor=None):
    """Retorno local seguro, preservando os filtros da listagem."""
    destino = (valor if valor is not None else request.args.get('retorno', '')).strip()
    if destino.startswith('/') and not destino.startswith('//') and '\\' not in destino:
        return destino
    destino = str(session.get('os_lista_retorno', '') or '').strip()
    if destino.startswith('/') and not destino.startswith('//') and '\\' not in destino:
        return destino
    return url_for('os.lista')


def _retorno_lista_para_status(status, valor=None):
    destino = _retorno_lista(valor)
    partes = urlsplit(destino)
    query_params = dict(parse_qsl(partes.query, keep_blank_values=True))
    if _is_status_concluido(status):
        query_params['view'] = 'historico'
        query_params.pop('status', None)
    else:
        if query_params.get('view') == 'historico':
            query_params.pop('view', None)
        if query_params.get('status') in STATUS_CONCLUIDOS_SET:
            query_params.pop('status', None)
    query_params.pop('pagina', None)
    nova_query = urlencode(query_params, doseq=True)
    return urlunsplit((partes.scheme, partes.netloc, partes.path, nova_query, partes.fragment))


def _redirect_back():
    """Volta para a pÃ¡gina/filtro de onde a aÃ§Ã£o foi disparada, em vez de
    sempre reabrir a listagem sem filtro (perderia o perÃ­odo selecionado)."""
    ref = request.referrer
    if ref and request.host_url and ref.startswith(request.host_url):
        return redirect(ref)
    return redirect(_retorno_lista())


def _corrigir_ccittfax_pdf(caminho: str) -> None:
    """Adiciona K -1 no DecodeParms de streams CCITTFaxDecode sem K declarado.
    Alguns apps mÃ³veis omitem K=-1 (Group 4), fazendo o PDF aparecer em branco."""
    with open(caminho, 'rb') as f:
        data = f.read()
    if b'/CCITTFaxDecode' not in data:
        return
    text = data.decode('latin-1', errors='replace')
    if '/K' in re.sub(r'/DecodeParms\s*<<[^>]+>>', '', text):
        return  # algum K jÃ¡ existe globalmente, nÃ£o mexer

    def _inserir_k(m):
        dp = m.group(1)
        if '/K' in dp:
            return m.group(0)
        return f'/DecodeParms <<{dp}/K -1 >>'

    novo = re.sub(r'/DecodeParms\s*<<([^>]+)>>', _inserir_k, text)
    if novo != text:
        with open(caminho, 'wb') as f:
            f.write(novo.encode('latin-1'))

STATUS_LABELS = {
    'aberta': 'Aberta',
    'em_andamento': 'Em Andamento',
    'executada': 'Aguard. Valida??o',
    'validada': 'Validada/Conclu?da',
    'reprovada': 'Reprovada',
    'concluída': 'Conclu?da',
    'aguardando_compra_material': 'Aguardando compra de material',
    'aguardando_chegada_material': 'Aguardando chegada de material',
    'recebimento_material': 'Recebimento de material',
}
STATUS_CONCLUIDOS_SQL = "('validada',CAST(X'636F6E636C75C3AD6461' AS TEXT),'concluida')"
STATUS_CONCLUIDOS_SET = {'validada', 'concluída', 'concluida'}
EDITABLE_STATUS_LABELS = {
    key: STATUS_LABELS[key] for key in (
        'aberta', 'em_andamento', 'concluída',
        'aguardando_compra_material', 'aguardando_chegada_material',
        'recebimento_material',
    )
}
PRIORIDADES = ['baixa', 'normal', 'alta', 'urgente']
TIPOS = ['preventiva', 'corretiva']
MECANICOS = ['Ederson','Gabriel','Marion','Silmar','Toni','William','Mauri','Tiago','Vitor','Terceirizado mec']
ELETRICISTAS = ['Alex Sandro','Jonatan','Arno','Alan','Terceirizado eletrico','Lucas','Tiago']


def _numero_cigam(valor):
    """Normaliza o identificador visual das O.S. originadas no CIGAM."""
    texto = str(valor or '').strip().upper()
    match = re.fullmatch(r'0*(\d+)C?', texto)
    return f'{int(match.group(1))}C' if match else texto


def proximo_numero():
    """Gera prÃ³ximo nÃºmero sequencial de OS."""
    ultimo = query(
        "SELECT MAX(CAST(numero AS INTEGER)) AS seq FROM ordens_servico WHERE numero GLOB '[0-9]*'",
        one=True
    )
    if ultimo and ultimo['seq']:
        return f"{int(ultimo['seq']) + 1}S"
    ano = datetime.now().year
    ultimo_ano = query(
        "SELECT numero FROM ordens_servico WHERE numero LIKE ? ORDER BY id DESC LIMIT 1",
        (f'OS-{ano}-%',), one=True
    )
    seq = int(ultimo_ano['numero'].split('-')[-1]) + 1 if ultimo_ano else 1
    return f"OS-{ano}-{seq:04d}S"


def registrar_historico(os_id, status_anterior, status_novo, usuario_id, observacao=None):
    execute(
        """INSERT INTO os_historico (os_id, status_anterior, status_novo, usuario_id, observacao, criado_em)
           VALUES (?,?,?,?,?,?)""",
        (os_id, status_anterior, status_novo, usuario_id, observacao, now())
    )


def _is_status_concluido(status):
    return str(status or '').strip().lower() in STATUS_CONCLUIDOS_SET


def _parse_datetime_local(valor):
    texto = str(valor or '').strip().replace('T', ' ')
    if not texto:
        return None
    if len(texto) == 16:
        texto += ':00'
    try:
        return datetime.fromisoformat(texto)
    except ValueError:
        return None


def _duracao_chamado(inicio, fim):
    if not inicio or not fim:
        return None
    try:
        dt_inicio = datetime.fromisoformat(str(inicio).replace('T', ' '))
        dt_fim = datetime.fromisoformat(str(fim).replace('T', ' '))
        minutos = max(0, int((dt_fim - dt_inicio).total_seconds() // 60))
        dias, resto = divmod(minutos, 1440)
        horas, mins = divmod(resto, 60)
        partes = ([f'{dias}d'] if dias else []) + ([f'{horas}h'] if horas else [])
        partes.append(f'{mins}min')
        return ' '.join(partes)
    except (TypeError, ValueError):
        return None


@os_bp.get('/api/lista-versao')
@login_required
def lista_versao():
    """Assinatura leve para a tela detectar inclusões/edições sem F5 manual."""
    estado = query("""SELECT COUNT(*) total, COALESCE(MAX(id),0) ultimo_id,
                      COALESCE(MAX(COALESCE(atualizado_em,criado_em)),'') ultima_alteracao
                      FROM ordens_servico""", one=True)
    return jsonify(ok=True, versao=f"{estado['total']}:{estado['ultimo_id']}:{estado['ultima_alteracao']}")


@os_bp.route('/')
@login_required
def lista():
    user = get_current_user()
    view = request.args.get('view', 'todos') or 'todos'
    if view not in ('historico', 'todos'):
        view = ''
    periodo = request.args.get('periodo', '')
    data_inicio = request.args.get('data_inicio', '').strip()
    data_fim = request.args.get('data_fim', '').strip()
    fabrica = request.args.get('fabrica', '')
    setor_id = request.args.get('setor_id', '')
    status = request.args.get('status', '')
    tipo = request.args.get('tipo', '')
    executor_id = request.args.get('executor_id', '')
    equipamento_id = request.args.get('equipamento_id', '')
    busca = request.args.get('busca', '').strip()
    col_filters = {f'f{i}': request.args.get(f'f{i}', '').strip() for i in range(10)}
    pesquisa_numero = bool(col_filters['f0'] or busca)
    filtro_status_explicito = bool(status)

    # Guarda filtros, perÃ­odo, busca, modo e pÃ¡gina para todos os retornos.
    # O token de autenticaÃ§Ã£o nÃ£o deve ser persistido na URL da sessÃ£o.
    argumentos_retorno = {
        chave: valor for chave, valor in request.args.items()
        if chave != 'auth_token' and valor not in (None, '')
    }
    session['os_lista_retorno'] = url_for('os.lista', **argumentos_retorno)

    sql = """
        WITH equipamentos_mf AS MATERIALIZED (
            SELECT MIN(id) AS id,
                   REPLACE(REPLACE(REPLACE(UPPER(TRIM(codigo)),' ',''),'-',''),'MF','') AS mf_norm
            FROM equipamentos
            WHERE codigo IS NOT NULL AND TRIM(codigo)<>''
            GROUP BY REPLACE(REPLACE(REPLACE(UPPER(TRIM(codigo)),' ',''),'-',''),'MF','')
        )
        SELECT os.*, COALESCE(NULLIF(NULLIF(UPPER(TRIM(os.mf_historico)),'1'),''),e.codigo) as eq_codigo,
               COALESCE(e_mf.nome,e.nome) as eq_nome, COALESCE(e_mf.id,e.id) as resolved_equipamento_id, e.fabrica,
               COALESCE(os.setor_historico,s.nome) as setor_nome,
               COALESCE(os.solicitante_historico,c_sol.nome) as solicitante_nome,
               c_exe.nome as executor_nome,
               u_criador.nome as criado_por_nome,
               NULL AS scan_arquivo,
               COUNT(*) OVER() AS total_filtrado,
               SUM(CASE WHEN os.status='aberta' THEN 1 ELSE 0 END) OVER() AS total_abertos,
               SUM(CASE WHEN os.status='em_andamento' THEN 1 ELSE 0 END) OVER() AS total_em_andamento,
               SUM(CASE WHEN os.status IN ('validada','concluída') THEN 1 ELSE 0 END) OVER() AS total_concluidos,
               SUM(CASE WHEN os.status='aguardando_compra_material' THEN 1 ELSE 0 END) OVER() AS total_aguardando_compra,
               SUM(CASE WHEN os.status='aguardando_chegada_material' THEN 1 ELSE 0 END) OVER() AS total_aguardando_chegada,
               SUM(CASE WHEN os.status='recebimento_material' THEN 1 ELSE 0 END) OVER() AS total_recebimento
        FROM ordens_servico os
        JOIN equipamentos e ON e.id=os.equipamento_id
        LEFT JOIN equipamentos_mf em ON em.mf_norm =
          REPLACE(REPLACE(REPLACE(UPPER(COALESCE(os.mf_historico,'')),' ',''),'-',''),'MF','')
          AND COALESCE(os.mf_historico,'')<>'' AND UPPER(TRIM(os.mf_historico))<>'1'
        LEFT JOIN equipamentos e_mf ON e_mf.id=em.id
        LEFT JOIN setores s ON s.id=COALESCE(os.setor_id,e.setor_id)
        LEFT JOIN colaboradores c_sol ON c_sol.id=os.solicitante_id
        LEFT JOIN colaboradores c_exe ON c_exe.id=os.executor_id
        LEFT JOIN usuarios u_criador ON u_criador.id=os.criado_por
        WHERE 1=1
    """
    args = []

    for value_name, value in (('data_inicio', data_inicio), ('data_fim', data_fim)):
        if value:
            try:
                datetime.strptime(value, '%Y-%m-%d')
            except ValueError:
                if value_name == 'data_inicio':
                    data_inicio = ''
                else:
                    data_fim = ''

    # Lider/supervisor/gerente vÃª apenas OS dos seus setores
    if user['papel'] in ('lider', 'supervisor', 'gerente'):
        ids = get_responsavel_setor_ids(user)
        if ids:
            ph = ','.join('?' * len(ids))
            sql += f" AND e.setor_id IN ({ph})"
            args += ids
    # Executor vÃª apenas suas OS
    elif user['papel'] == 'manutencao':
        sql += " AND os.executor_id IN (SELECT id FROM colaboradores WHERE usuario_id=?)"
        args.append(user['id'])

    if periodo:
        from datetime import timedelta
        hoje = datetime.now()
        if periodo == 'mes':
            inicio = hoje.replace(day=1).strftime('%Y-%m-%d')
            sql += " AND DATE(os.data_abertura) >= ?"
            args.append(inicio)
        elif periodo == 'trimestre':
            inicio = (hoje - timedelta(days=90)).strftime('%Y-%m-%d')
            sql += " AND DATE(os.data_abertura) >= ?"
            args.append(inicio)
        elif periodo == 'ano':
            sql += " AND strftime('%Y', os.data_abertura) = ?"
            args.append(str(hoje.year))
    if data_inicio:
        sql += " AND DATE(os.data_abertura) >= ?"
        args.append(data_inicio)
    if data_fim:
        sql += " AND DATE(os.data_abertura) <= ?"
        args.append(data_fim)
    if fabrica:
        sql += " AND e.fabrica=?"
        args.append(fabrica)
    if setor_id:
        sql += " AND e.setor_id=?"
        args.append(setor_id)
    if equipamento_id:
        sql += " AND e.id=?"
        args.append(equipamento_id)
    if executor_id:
        sql += " AND os.executor_id=?"
        args.append(executor_id)
    if not filtro_status_explicito and not pesquisa_numero:
        if view == 'historico':
            sql += f" AND (os.is_historico=1 OR os.status IN {STATUS_CONCLUIDOS_SQL})"
        elif view == 'todos':
            pass
        else:
            sql += f" AND os.is_historico=0 AND os.status NOT IN {STATUS_CONCLUIDOS_SQL}"
    kpi_sql = """
        SELECT COUNT(*) AS total_geral,
               SUM(CASE WHEN os.status='aberta' THEN 1 ELSE 0 END) AS total_abertos,
               SUM(CASE WHEN os.status='em_andamento' THEN 1 ELSE 0 END) AS total_em_andamento,
               SUM(CASE WHEN os.status IN ('validada',CAST(X'636F6E636C75C3AD6461' AS TEXT),'concluida') THEN 1 ELSE 0 END) AS total_concluidos,
               SUM(CASE WHEN os.status='aguardando_compra_material' THEN 1 ELSE 0 END) AS total_aguardando_compra,
               SUM(CASE WHEN os.status='aguardando_chegada_material' THEN 1 ELSE 0 END) AS total_aguardando_chegada,
               SUM(CASE WHEN os.status='recebimento_material' THEN 1 ELSE 0 END) AS total_recebimento
        FROM ordens_servico os
        JOIN equipamentos e ON e.id=os.equipamento_id
        WHERE 1=1
    """
    kpi_args = []
    if user['papel'] in ('lider', 'supervisor', 'gerente'):
        ids = get_responsavel_setor_ids(user)
        if ids:
            ph = ','.join('?' * len(ids))
            kpi_sql += f" AND e.setor_id IN ({ph})"
            kpi_args += ids
    elif user['papel'] == 'manutencao':
        kpi_sql += " AND os.executor_id IN (SELECT id FROM colaboradores WHERE usuario_id=?)"
        kpi_args.append(user['id'])
    if periodo:
        from datetime import timedelta
        hoje = datetime.now()
        if periodo == 'mes':
            inicio = hoje.replace(day=1).strftime('%Y-%m-%d')
            kpi_sql += " AND DATE(os.data_abertura) >= ?"
            kpi_args.append(inicio)
        elif periodo == 'trimestre':
            inicio = (hoje - timedelta(days=90)).strftime('%Y-%m-%d')
            kpi_sql += " AND DATE(os.data_abertura) >= ?"
            kpi_args.append(inicio)
        elif periodo == 'ano':
            kpi_sql += " AND strftime('%Y', os.data_abertura) = ?"
            kpi_args.append(str(hoje.year))
    if data_inicio:
        kpi_sql += " AND DATE(os.data_abertura) >= ?"
        kpi_args.append(data_inicio)
    if data_fim:
        kpi_sql += " AND DATE(os.data_abertura) <= ?"
        kpi_args.append(data_fim)
    if fabrica:
        kpi_sql += " AND e.fabrica=?"
        kpi_args.append(fabrica)
    if setor_id:
        kpi_sql += " AND e.setor_id=?"
        kpi_args.append(setor_id)
    if equipamento_id:
        kpi_sql += " AND e.id=?"
        kpi_args.append(equipamento_id)
    if executor_id:
        kpi_sql += " AND os.executor_id=?"
        kpi_args.append(executor_id)

    if status and not pesquisa_numero:
        sql += " AND os.status=?"
        args.append(status)
    if tipo:
        sql += " AND os.tipo=?"
        args.append(tipo)
    if busca:
        sql += " AND (os.numero LIKE ? OR e.nome LIKE ? OR os.descricao LIKE ?)"
        args += [f'%{busca}%'] * 3
    column_filter_sql = {
        'f0': ("os.numero LIKE ?", lambda v: f'%{v}%'),
        'f1': ("COALESCE(os.solicitante_historico,c_sol.nome,u_criador.nome,'') LIKE ?", lambda v: f'%{v}%'),
        'f2': ("(os.data_abertura LIKE ? OR strftime('%d/%m/%Y', os.data_abertura) LIKE ?)", lambda v: (f'%{v}%', f'%{v}%')),
        'f3': ("substr(COALESCE(os.criado_em,''),12,5) LIKE ?", lambda v: f'%{v}%'),
        'f4': ("COALESCE(os.setor_historico,s.nome,e.fabrica,'') LIKE ?", lambda v: f'%{v}%'),
        'f5': ("COALESCE(NULLIF(NULLIF(UPPER(TRIM(os.mf_historico)),'1'),''),e.codigo,'') LIKE ?", lambda v: f'%{v}%'),
        'f6': ("COALESCE(e_mf.nome,e.nome,'') LIKE ?", lambda v: f'%{v}%'),
        'f7': ("(COALESCE(os.equipe,'') LIKE ? OR COALESCE(os.tecnico_responsavel,'') LIKE ?)", lambda v: (f'%{v}%', f'%{v}%')),
        'f8': ("COALESCE(os.descricao,'') LIKE ?", lambda v: f'%{v}%'),
        'f9': ("os.status LIKE ?", lambda v: f'%{v}%'),
    }
    for key, value in col_filters.items():
        if not value:
            continue
        condition, maker = column_filter_sql[key]
        made = maker(value)
        sql += f" AND {condition}"
        if isinstance(made, tuple):
            args.extend(made)
        else:
            args.append(made)
    try:
        pagina = max(int(request.args.get('pagina', 1)), 1)
    except (TypeError, ValueError):
        pagina = 1
    por_pagina = 100
    offset = (pagina - 1) * por_pagina
    sql += " ORDER BY COALESCE(os.criado_em, os.data_abertura) DESC, CAST(os.numero AS INTEGER) DESC LIMIT ? OFFSET ?"
    ordens = aplicar_links_drive(query(sql, args + [por_pagina, offset]))
    total_registros = int(ordens[0]['total_filtrado']) if ordens else 0
    total_paginas = max((total_registros + por_pagina - 1) // por_pagina, 1)
    kpi_totals = query(kpi_sql, kpi_args, one=True)
    kpis = {
        'total': int(kpi_totals['total_geral'] or 0) if kpi_totals else 0,
        'em_andamento': int(kpi_totals['total_em_andamento'] or 0) if kpi_totals else 0,
        'concluidos': int(kpi_totals['total_concluidos'] or 0) if kpi_totals else 0,
        'aguardando_compra_material': int(kpi_totals['total_aguardando_compra'] or 0) if kpi_totals else 0,
        'aguardando_chegada_material': int(kpi_totals['total_aguardando_chegada'] or 0) if kpi_totals else 0,
        'recebimento_material': int(kpi_totals['total_recebimento'] or 0) if kpi_totals else 0,
    }
    kpis['pendentes'] = int(kpi_totals['total_abertos'] or 0) if kpi_totals else 0
    setores = query("SELECT * FROM setores WHERE ativo=1 ORDER BY fabrica, nome")
    colaboradores = query("SELECT * FROM colaboradores WHERE ativo=1 ORDER BY nome")
    equipamentos_filtro = query("""
        SELECT id, codigo, nome FROM equipamentos
        WHERE status='ativo' ORDER BY codigo, nome
    """)
    operadores_equipe = carregar_operadores_equipe()

    response = make_response(render_template('os/lista.html',
                                             ordens=ordens, setores=setores, colaboradores=colaboradores,
                                             equipamentos_filtro=equipamentos_filtro,
                                             operadores_mecanicos=operadores_equipe['mecânicos'],
                                             operadores_eletricistas=operadores_equipe['eletricistas'],
                                             status_labels=STATUS_LABELS, prioridades=PRIORIDADES,
                                             view=view, periodo=periodo,
                                             data_inicio=data_inicio, data_fim=data_fim,
                                             fabrica=fabrica, setor_id=setor_id,
                                             status=status, tipo=tipo, busca=busca,
                                             executor_id=executor_id, equipamento_id=equipamento_id,
                                             col_filters=col_filters,
                                             pagina=pagina, total_paginas=total_paginas,
                                             total_registros=total_registros, kpis=kpis))
    response.headers['Cache-Control'] = 'no-store, no-cache, must-revalidate, max-age=0'
    response.headers['Pragma'] = 'no-cache'
    response.headers['Expires'] = '0'
    return response


@os_bp.route('/operadores-equipe', methods=['POST'])
@login_required
def operadores_equipe_salvar():
    nome = (request.form.get('nome') or '').strip()
    acao = (request.form.get('acao') or '').strip().lower()
    if acao == 'remover':
        if not nome:
            return jsonify(ok=False, message='Informe o operador para remover.'), 400
        operadores = remover_operador_equipe_global(nome)
        log_audit('configuracao', 0, 'remover_operador_equipe',
                  campo='operador', valor_anterior=nome, usuario_id=session.get('user_id'))
        return jsonify(ok=True, nome=nome, removed=True, operadores=operadores)
    equipe_raw = (request.form.get('equipe') or '').strip().lower()
    equipe_norm = _norm_operador_key(equipe_raw)
    if not nome:
        return jsonify(ok=False, message='Informe o nome do operador.'), 400
    if equipe_norm in ('mecanico', 'mec', 'mecanica'):
        equipe_key = 'mecânicos'
        equipe_label = 'mecânico'
    elif equipe_norm in ('eletricista', 'eletrico', 'eletrica'):
        equipe_key = 'eletricistas'
        equipe_label = 'eletricista'
    else:
        return jsonify(ok=False, message='Escolha Mecânico ou Eletricista.'), 400
    operadores = carregar_operadores_equipe()
    operadores['removidos'] = [item for item in operadores.get('removidos', []) if _norm_operador_key(item) != _norm_operador_key(nome)]
    if not any(_norm_operador_key(item) == _norm_operador_key(nome) for item in operadores[equipe_key]):
        operadores[equipe_key].append(nome)
        log_audit('configuracao', 0, 'adicionar_operador_equipe',
                  campo=equipe_label, valor_novo=nome, usuario_id=session.get('user_id'))
    salvar_operadores_equipe(operadores)
    return jsonify(ok=True, nome=nome, equipe=equipe_label, operadores=operadores)


@os_bp.route('/equipe-relatorio')
@login_required
def equipe_relatorio():
    data_inicio = request.args.get('data_inicio', '').strip()
    data_fim = request.args.get('data_fim', '').strip()
    profissional = request.args.get('profissional', '').strip()
    tipo_equipe = request.args.get('tipo_equipe', '').strip()
    status = request.args.get('status', '').strip()
    sql = """SELECT os.*, e.codigo eq_codigo, e.nome eq_nome, e.fabrica,
                    s.nome setor_nome,
                    COALESCE(os.solicitante_historico, c_sol.nome, u_criador.nome) AS solicitante_nome
             FROM ordens_servico os JOIN equipamentos e ON e.id=os.equipamento_id
             LEFT JOIN setores s ON s.id=COALESCE(os.setor_id,e.setor_id)
             LEFT JOIN colaboradores c_sol ON c_sol.id=os.solicitante_id
             LEFT JOIN usuarios u_criador ON u_criador.id=os.criado_por
             WHERE 1=1"""
    args = []
    if data_inicio: sql += " AND DATE(os.data_abertura)>=?"; args.append(data_inicio)
    if data_fim: sql += " AND DATE(os.data_abertura)<=?"; args.append(data_fim)
    if status: sql += " AND os.status=?"; args.append(status)
    sql += " ORDER BY CAST(NULLIF(LTRIM(os.numero,'0'),'') AS INTEGER) DESC, os.data_abertura DESC"
    ordens = query(sql, args)
    def categoria_equipe(ordem):
        equipe = unicodedata.normalize('NFKD', str(ordem['equipe'] or '')).encode('ascii', 'ignore').decode().lower()
        tem_mecanica = 'mecan' in equipe
        tem_eletrica = 'eletric' in equipe
        if tem_mecanica and tem_eletrica:
            return 'combinada'
        if tem_mecanica:
            return 'mecanica'
        if tem_eletrica:
            return 'eletrica'
        return ''

    categorias = {
        'mecanica': {'chave': 'mecanica', 'nome': 'MecÃ¢nica', 'total': 0},
        'eletrica': {'chave': 'eletrica', 'nome': 'ElÃ©trica', 'total': 0},
        'combinada': {'chave': 'combinada', 'nome': 'MecÃ¢nica / ElÃ©trica', 'total': 0},
    }
    for ordem in ordens:
        categoria = categoria_equipe(ordem)
        if categoria:
            categorias[categoria]['total'] += 1

    grupos = {}
    for ordem in ordens:
        categoria = categoria_equipe(ordem)
        filtro_equipe = unicodedata.normalize('NFKD', tipo_equipe).encode('ascii', 'ignore').decode().lower()
        categoria_filtro = ('combinada' if filtro_equipe.startswith('combin')
                            else 'mecanica' if filtro_equipe.startswith('mecan')
                            else 'eletrica' if filtro_equipe.startswith('eletric') else '')
        if categoria_filtro and categoria != categoria_filtro:
            continue
        nomes = [n.strip() for n in re.split(r'[,/;]+', ordem['tecnico_responsavel'] or '') if n.strip()] or ['Sem profissional definido']
        for nome in nomes:
            if profissional and nome.casefold() != profissional.casefold(): continue
            grupos.setdefault(nome, []).append(ordem)
    cards_equipes = list(categorias.values())
    profissionais = sorted(set(MECANICOS + ELETRICISTAS))
    return render_template('os/equipe_relatorio.html', grupos=grupos, cards_equipes=cards_equipes,
                           profissionais=profissionais, status_labels=STATUS_LABELS,
                           data_inicio=data_inicio, data_fim=data_fim,
                           profissional=profissional, tipo_equipe=tipo_equipe, status=status)


@os_bp.route('/nova', methods=['GET', 'POST'])
@login_required
def nova():
    user = get_current_user()
    equipamentos = query("""
        SELECT e.*, s.nome as setor_nome FROM equipamentos e
        LEFT JOIN setores s ON s.id=e.setor_id
        WHERE e.status='ativo' ORDER BY e.fabrica, e.codigo
    """)
    setores = query("SELECT id, nome, fabrica FROM setores WHERE ativo=1 ORDER BY nome")
    # Solicitante Ã© sempre o usuÃ¡rio logado
    solicitante_col = query("SELECT id FROM colaboradores WHERE usuario_id=?", (user['id'],), one=True)
    solicitante_id = solicitante_col['id'] if solicitante_col else None

    if request.method == 'POST':
        numero = proximo_numero()
        eq_id = int(request.form['equipamento_id'])
        setor_id = request.form.get('setor_id', type=int)
        equipe_recebida = request.form.get('equipe', '').strip()
        equipe_normalizada = _norm_operador_key(equipe_recebida)
        if equipe_normalizada in ('mecanico', 'mecanica'):
            equipe = 'mecânico'
        elif equipe_normalizada in ('eletricista', 'eletrico', 'eletrica'):
            equipe = 'eletricista'
        else:
            flash('Selecione MecÃ¢nico ou ElÃ©trico.', 'warning')
            return redirect(url_for('os.nova'))
        data_abertura = now()[:10]
        oid = execute(
            """INSERT INTO ordens_servico
               (numero, equipamento_id, setor_id, tipo, equipe, prioridade, descricao, solicitante_id,
                executor_id, data_abertura, prazo, status, criado_em, criado_por)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,'aberta',?,?)""",
            (numero, eq_id, setor_id, request.form['tipo'], equipe,
             'normal',
             request.form['descricao'].strip(),
             solicitante_id, None, data_abertura, None,
             now(), session['user_id'])
        )
        registrar_historico(oid, None, 'aberta', session['user_id'], 'Chamado aberto')
        log_audit('ordens_servico', oid, 'insert', usuario_id=session.get('user_id'))
        _atualizar_backup_vivo_async(numero)
        return redirect(url_for('os.nova', os_aberta=numero))
    return render_template('os/form.html', os=None,
                           equipamentos=equipamentos,
                           setores=setores,
                           prioridades=PRIORIDADES, tipos=TIPOS,
                           hoje=datetime.now().strftime('%Y-%m-%d'))


@os_bp.route('/concluir', methods=['GET', 'POST'])
@login_required
def concluir():
    """Registra uma manutenÃ§Ã£o jÃ¡ executada diretamente como concluída."""
    user = get_current_user()
    equipamentos = query("""
        SELECT e.*, s.nome as setor_nome FROM equipamentos e
        LEFT JOIN setores s ON s.id=e.setor_id
        WHERE e.status='ativo' ORDER BY e.fabrica, e.codigo
    """)
    colaboradores = query("SELECT id, nome, cargo FROM colaboradores WHERE ativo=1 ORDER BY nome")
    solicitante_col = query("SELECT id FROM colaboradores WHERE usuario_id=?", (user['id'],), one=True)
    solicitante_id = solicitante_col['id'] if solicitante_col else None

    if request.method == 'POST':
        numero = proximo_numero()
        eq_id = int(request.form['equipamento_id'])
        tipo_exec = request.form.get('tipo_executante_hist', 'interno')
        empresa_executante = None
        executor_id = None

        if tipo_exec == 'externo':
            empresa_executante = request.form.get('empresa_executante', '').strip() or None
        else:
            executor_id = request.form.get('executor_id') or None
            if executor_id:
                executor_id = int(executor_id)

        data_exec = request.form.get('data_execucao_hist') or now()[:10]
        descricao_exec = request.form.get('descricao_execucao', '').strip() or None
        oid = execute(
            """INSERT INTO ordens_servico
               (numero, equipamento_id, tipo, prioridade, descricao, solicitante_id,
                executor_id, empresa_executante, data_abertura, data_execucao,
                descricao_execucao, prazo, status, is_historico, criado_em, criado_por)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,'concluída',1,?,?)""",
            (numero, eq_id, request.form['tipo'],
             request.form.get('prioridade', 'normal'),
             request.form['descricao'].strip(), solicitante_id,
             executor_id, empresa_executante, now()[:10], data_exec,
             descricao_exec, None, now(), session['user_id'])
        )

        relatorio = request.files.get('relatorio')
        if relatorio and relatorio.filename:
            ext = relatorio.filename.rsplit('.', 1)[-1].lower()
            if ext in {'pdf', 'doc', 'docx', 'xls', 'xlsx', 'jpg', 'jpeg', 'png'}:
                nome_rel = f"{uuid.uuid4().hex}.{ext}"
                pasta_os = os.path.join(current_app.config['UPLOAD_FOLDER'], 'os')
                os.makedirs(pasta_os, exist_ok=True)
                caminho_rel = os.path.join(pasta_os, nome_rel)
                relatorio.save(caminho_rel)
                if ext == 'pdf':
                    try:
                        _corrigir_ccittfax_pdf(caminho_rel)
                    except Exception:
                        pass
                execute(
                    """INSERT INTO os_fotos (os_id, arquivo, descricao, tipo, enviado_por, criado_em)
                       VALUES (?,?,?,'relatorio',?,?)""",
                    (oid, nome_rel, relatorio.filename, session['user_id'], now())
                )

        registrar_historico(oid, None, 'concluída', session['user_id'], 'Registro histÃ³rico â€” jÃ¡ executada')
        log_audit('ordens_servico', oid, 'insert', usuario_id=session.get('user_id'))
        flash(f'Chamado {numero} concluÃ­do e salvo no histÃ³rico.', 'success')
        return redirect(url_for('os.concluir'))

    return render_template('os/concluir.html',
                           equipamentos=equipamentos,
                           colaboradores=colaboradores,
                           solicitante_nome=user['nome'],
                           prioridades=PRIORIDADES, tipos=TIPOS,
                           hoje=datetime.now().strftime('%Y-%m-%d'))

@os_bp.route('/concluir-selecionados', methods=['POST'])
@login_required
def concluir_selecionados():
    flash('Conclusão em lote desativada. Abra a O.S. e informe início, conclusão, equipe e serviço executado.', 'warning')
    return _redirect_back()

@os_bp.route('/<int:oid>/equipe', methods=['POST'])
@login_required
def definir_equipe(oid):
    def norm_txt(valor):
        valor = (valor or '').strip().lower()
        valor = valor.replace('mecÃ¢nico', 'mecanico').replace('mecânico', 'mecanico')
        valor = valor.replace('elétrico', 'eletrico').replace('elÃ©trico', 'eletrico')
        valor = unicodedata.normalize('NFD', valor)
        return ''.join(c for c in valor if unicodedata.category(c) != 'Mn')

    def equipe_db(valor):
        valor = norm_txt(valor)
        if valor in ('mecanico', 'mec'):
            return 'mecânico'
        if valor in ('eletricista', 'eletrico', 'eletrica'):
            return 'eletricista'
        if valor in ('mecanico/eletricista', 'mecanico-eletricista', 'mecanico eletricista'):
            return 'mecânico/eletricista'
        return ''

    ordem = query("SELECT id, numero, status FROM ordens_servico WHERE id=?", (oid,), one=True)
    if not ordem:
        flash('Chamado nÃ£o encontrado.', 'danger')
        return _redirect_back()

    if request.form.get('acao') == 'remover':
        novo_status = 'aberta' if ordem['status'] == 'em_andamento' else ordem['status']
        execute("UPDATE ordens_servico SET equipe=NULL, tecnico_responsavel=NULL, status=?, atualizado_em=? WHERE id=?",
                (novo_status, now(), oid))
        if novo_status != ordem['status']:
            registrar_historico(oid, ordem['status'], novo_status, session['user_id'],
                                'Equipe e profissionais removidos')
        log_audit('ordens_servico', oid, 'remover_equipe',
                  campo='equipe', valor_anterior='removida', usuario_id=session['user_id'])
        _atualizar_backup_vivo_async(ordem['numero'])
        flash('Equipe removida.', 'success')
        return _redirect_back()

    equipes = [equipe_db(v) for v in request.form.getlist('equipes') if v.strip()]
    equipes = [v for v in equipes if v]
    tecnicos = [v.strip() for v in request.form.getlist('tecnicos') if v.strip()]
    tecnico_manual = request.form.get('tecnico_responsavel', '').strip()
    if tecnico_manual and not tecnicos:
        tecnicos = [v.strip() for v in tecnico_manual.split(',') if v.strip()]
    equipe = equipe_db(request.form.get('equipe', ''))
    tecnico = tecnico_manual
    if tecnicos and not equipes:
        operadores_equipe = carregar_operadores_equipe()
        mecanicos = {_norm_operador_key(item) for item in operadores_equipe['mecânicos']}
        eletricistas = {_norm_operador_key(item) for item in operadores_equipe['eletricistas']}
        equipes_inferidas = []
        for nome in tecnicos:
            chave_nome = _norm_operador_key(nome)
            if chave_nome in mecanicos:
                equipes_inferidas.append('mecânico')
            if chave_nome in eletricistas:
                equipes_inferidas.append('eletricista')
        equipes = list(dict.fromkeys(equipes_inferidas))
        if not equipes:
            equipes = ['mecânico/eletricista']
    if equipes:
        equipes_unicas = list(dict.fromkeys(equipes))
        if len(equipes_unicas) == 1:
            equipe = equipes_unicas[0]
        else:
            equipe = 'mecânico/eletricista'
        tecnico = ', '.join(dict.fromkeys(tecnicos))
    if not tecnicos and not equipe:
        novo_status = 'aberta' if ordem['status'] == 'em_andamento' else ordem['status']
        execute("UPDATE ordens_servico SET equipe=NULL, tecnico_responsavel=NULL, status=?, atualizado_em=? WHERE id=?",
                (novo_status, now(), oid))
        if novo_status != ordem['status']:
            registrar_historico(oid, ordem['status'], novo_status, session['user_id'],
                                'Equipe e profissionais removidos')
        log_audit('ordens_servico', oid, 'remover_equipe',
                  campo='equipe', valor_anterior='removida', usuario_id=session['user_id'])
        _atualizar_backup_vivo_async(ordem['numero'])
        flash('Equipe atualizada.', 'success')
        return _redirect_back()
    if equipe not in ('eletricista', 'mecânico', 'mecânico/eletricista'):
        flash('Selecione pelo menos um mecÃ¢nico ou eletricista.', 'warning')
        return _redirect_back()
    novo_status = 'em_andamento' if (tecnico or equipe) and ordem['status'] == 'aberta' else ordem['status']
    execute("UPDATE ordens_servico SET equipe=?, tecnico_responsavel=?, status=?, atualizado_em=? WHERE id=?",
            (equipe, tecnico or None, novo_status, now(), oid))
    if novo_status != ordem['status']:
        registrar_historico(oid, ordem['status'], novo_status, session['user_id'],
                            'Equipe e profissionais definidos')
    log_audit('ordens_servico', oid, 'definir_equipe',
              campo='equipe', valor_novo=equipe, usuario_id=session['user_id'])
    _atualizar_backup_vivo_async(ordem['numero'])
    flash('Equipe atualizada.', 'success')
    return _redirect_back()

@os_bp.route('/equipe-selecionados', methods=['POST'])
@login_required
def equipe_selecionados():
    equipe = request.form.get('equipe', '').strip().lower()
    tecnico = request.form.get('tecnico_responsavel', '').strip()
    ids = [int(v) for v in request.form.getlist('ordem_id') if v.isdigit()]
    if equipe not in ('eletricista', 'mecÃ¢nico') or not ids:
        flash('Selecione chamados e escolha Eletricista ou MecÃ¢nico.', 'warning')
        return _redirect_back()
    atualizados = 0
    for oid in ids:
        ordem = query("SELECT id, numero, status FROM ordens_servico WHERE id=?", (oid,), one=True)
        if ordem:
            novo_status = 'em_andamento' if (tecnico or equipe) and ordem['status'] == 'aberta' else ordem['status']
            execute("UPDATE ordens_servico SET equipe=?, tecnico_responsavel=?, status=?, atualizado_em=? WHERE id=?",
                    (equipe, tecnico or None, novo_status, now(), oid))
            if novo_status != ordem['status']:
                registrar_historico(oid, ordem['status'], novo_status, session['user_id'],
                                    'Equipe e profissional definidos em lote')
            _atualizar_backup_vivo_async(ordem['numero'])
            atualizados += 1
    flash(f'Equipe definida em {atualizados} chamado(s).', 'success')
    return _redirect_back()


def _localizar_os_pelo_nome(nome_arquivo):
    """Localiza a O.S. pelo nÃºmero presente no nome do arquivo digitalizado."""
    base = os.path.splitext(secure_filename(nome_arquivo))[0].upper()
    compacto = re.sub(r'[^A-Z0-9]', '', base)
    tokens = {str(int(n)) for n in re.findall(r'\d{3,}', base) if int(n) >= 0}
    for ordem in query("SELECT id, numero, criado_em, data_abertura FROM ordens_servico ORDER BY id DESC"):
        numero = str(ordem['numero']).upper()
        numero_compacto = re.sub(r'[^A-Z0-9]', '', numero)
        partes = re.findall(r'\d+', numero)
        numero_final = str(int(partes[-1])) if partes else ''
        if numero_compacto in compacto or (numero_final and numero_final in tokens):
            return ordem
    return None


def _localizar_os_pelo_texto(texto):
    """Localiza a O.S. pelo nÃºmero impresso no corpo do documento."""
    numero = _extrair_numero_os_rotulado(texto)
    if not numero:
        return None
    return query("""SELECT id, numero, criado_em, data_abertura FROM ordens_servico
                    WHERE LTRIM(RTRIM(UPPER(numero), 'CS'), '0')=LTRIM(?, '0')
                    ORDER BY id DESC LIMIT 1""", (numero,), one=True)


def _extrair_numero_os_rotulado(texto):
    """Extrai somente o nÃºmero associado ao cabeÃ§alho ORDEM DE SERVIÃ‡O NÂº."""
    if not texto:
        return ''
    normalizado = unicodedata.normalize('NFKD', str(texto))
    normalizado = ''.join(c for c in normalizado if not unicodedata.combining(c))
    normalizado = normalizado.upper().replace('\xa0', ' ')
    padrao = (
        r'ORDEM\s+DE\s+SERVI\s*(?:C\s*O|CO|O)?\s*'
        r'N\s*(?:[O0ÂºÂ°.]\s*)*[:.\-]?\s*0*(\d{3,10})(?!\d)'
    )
    candidatos = re.findall(padrao, normalizado, re.I)
    candidatos = [str(int(numero)) for numero in candidatos if numero.isdigit()]
    return candidatos[-1] if candidatos else ''


def _executavel_tesseract():
    candidatos = (
        os.environ.get('TESSERACT_CMD'), shutil.which('tesseract'),
        os.path.join(os.environ.get('LOCALAPPDATA', ''), 'Programs', 'Tesseract-OCR', 'tesseract.exe'),
        r'C:\Program Files\Tesseract-OCR\tesseract.exe',
        r'C:\Program Files (x86)\Tesseract-OCR\tesseract.exe',
    )
    return next((p for p in candidatos if p and os.path.isfile(p)), None)


def _ocr_imagem_windows(imagem):
    """OCR nativo do Windows quando Tesseract nÃ£o estÃ¡ instalado."""
    script = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(__file__))), 'scripts', 'windows_ocr.ps1')
    if not os.path.isfile(script):
        return ''
    caminho = None
    try:
        with tempfile.NamedTemporaryFile(suffix='.png', delete=False) as temp:
            temp.write(imagem)
            caminho = temp.name
        processo = subprocess.run(
            ['powershell', '-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', script, caminho],
            capture_output=True, timeout=60,
            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
        )
        return processo.stdout.decode('utf-8-sig', errors='ignore') if processo.returncode == 0 else ''
    except Exception:
        return ''
    finally:
        if caminho:
            try: os.remove(caminho)
            except OSError: pass


def _imagens_embutidas_rtf(dados):
    """Extrai JPEG/PNG dos blocos pict de documentos RTF gerados pelo scanner."""
    texto = dados.decode('latin-1', errors='ignore')
    imagens = []
    for marcador in re.finditer(r'\\(?:jpegblip|pngblip)\b', texto, re.I):
        trecho = texto[marcador.end():]
        inicio = re.search(r'(?:ffd8ffe|89504e47)', trecho, re.I)
        if not inicio: continue
        restante = trecho[inicio.start():]
        if restante.lower().startswith('ffd8'):
            fim = re.search(r'ffd9', restante, re.I)
            if not fim: continue
            hexadecimal = re.sub(r'\s+', '', restante[:fim.end()])
        else:
            fim = restante.find('}')
            hexadecimal = re.sub(r'\s+', '', restante[:fim if fim >= 0 else None])
        if len(hexadecimal) < 200: continue
        if len(hexadecimal) % 2: hexadecimal = hexadecimal[:-1]
        try:
            imagem = bytes.fromhex(hexadecimal)
            if imagem.startswith((b'\xff\xd8\xff', b'\x89PNG')): imagens.append(imagem)
        except ValueError: pass
    return imagens[:6]


def _texto_ocr_scan(arquivo):
    """Executa OCR nas primeiras pÃ¡ginas de um scan, preservando o upload."""
    tesseract = _executavel_tesseract()
    nome = secure_filename(arquivo.filename or '')
    ext = os.path.splitext(nome)[1].lower()
    dados = arquivo.read()
    arquivo.stream.seek(0)
    imagens = []
    try:
        if ext == '.pdf':
            import fitz
            doc = fitz.open(stream=dados, filetype='pdf')
            for pagina in list(doc)[:3]:
                imagens.append(pagina.get_pixmap(matrix=fitz.Matrix(2.5, 2.5), alpha=False).tobytes('png'))
        elif ext in ('.png', '.jpg', '.jpeg', '.webp'):
            imagens.append(dados)
        elif ext == '.rtf':
            imagens.extend(_imagens_embutidas_rtf(dados))
    except Exception:
        return ''
    textos = []
    for imagem in imagens:
        if not tesseract:
            textos.append(_ocr_imagem_windows(imagem))
            continue
        caminho = None
        try:
            with tempfile.NamedTemporaryFile(suffix='.png', delete=False) as temp:
                temp.write(imagem)
                caminho = temp.name
            processo = subprocess.run(
                [tesseract, caminho, 'stdout', '--psm', '6'],
                capture_output=True, text=True, timeout=45,
                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
            )
            textos.append(processo.stdout or '')
        except Exception:
            continue
        finally:
            if caminho:
                try:
                    os.remove(caminho)
                except OSError:
                    pass
    return '\n'.join(textos)


def _localizar_os_no_scan(arquivo):
    """LÃª o campo rotulado no documento; nunca deduz pelo nome do arquivo."""
    ordem = _localizar_os_pelo_texto(_texto_da_os(arquivo))
    if not ordem:
        ordem = _localizar_os_pelo_texto(_texto_ocr_scan(arquivo))
    return ordem


def _data_documento_scan(arquivo):
    """Retorna a data/hora real impressa no documento digitalizado."""
    dados = _analisar_os_documento(arquivo)
    if dados.get('criado_em'):
        return dados['criado_em']
    if dados.get('data_abertura'):
        return f"{dados['data_abertura']} 00:00:00"
    return ''


def _numero_os_do_documento(arquivo):
    """Extrai o nÃºmero pelo conteÃºdo; o nome do arquivo nÃ£o participa desta leitura."""
    textos = [_texto_da_os(arquivo)]
    textos.append(_texto_ocr_scan(arquivo))
    for texto in textos:
        numero = _extrair_numero_os_rotulado(texto)
        if numero:
            return numero
    return ''


def _nome_scan_padronizado(numero, extensao):
    """Nome previsÃ­vel para o feedback escaneado, sem exigir renomeaÃ§Ã£o."""
    codigo = re.sub(r'[^A-Za-z0-9_-]+', '_', str(numero or '').strip()).strip('_') or 'sem_numero'
    return f'OS_{codigo}_digitalizada{str(extensao or "").lower()}'


def _substituir_scan_da_os(ordem, arquivo, pasta, extensao, nome_original, criado_em=None):
    """Grava a versÃ£o mais recente e mantÃ©m um Ãºnico vÃ­nculo por O.S."""
    existentes = query("SELECT id, arquivo FROM os_fotos WHERE os_id=? AND tipo='os_scaneada' ORDER BY id DESC", (ordem['id'],))
    for existente in existentes:
        antigo = os.path.join(pasta, str(existente['arquivo'] or ''))
        if os.path.isfile(antigo):
            try:
                os.remove(antigo)
            except OSError:
                pass
    if existentes:
        execute("DELETE FROM os_fotos WHERE os_id=? AND tipo='os_scaneada'", (ordem['id'],))
    nome = _nome_scan_padronizado(ordem['numero'], extensao)
    arquivo.stream.seek(0)
    arquivo.save(os.path.join(pasta, nome))
    data_scan = criado_em or ordem.get('criado_em') or ''
    if not data_scan or str(data_scan).startswith(now()[:10]):
        ordem_db = query("SELECT criado_em, data_abertura FROM ordens_servico WHERE id=?", (ordem['id'],), one=True)
        if ordem_db:
            data_scan = ordem_db['criado_em'] or (f"{ordem_db['data_abertura']} 00:00:00" if ordem_db['data_abertura'] else '')
    data_scan = data_scan or now()
    execute("""INSERT INTO os_fotos (os_id,arquivo,descricao,tipo,enviado_por,criado_em)
               VALUES (?,?,?,'os_scaneada',?,?)""",
            (ordem['id'], nome, nome, session.get('user_id'), data_scan))
    _concluir_ordem_digitalizada(ordem['id'])
    return nome, bool(existentes)


def _concluir_ordem_digitalizada(os_id):
    ordem = query("""SELECT id,status,data_abertura,data_execucao,concluido_em,descricao_execucao
                     FROM ordens_servico WHERE id=?""", (os_id,), one=True)
    if not ordem or _is_status_concluido(ordem['status']):
        return False
    concluido_em = str(ordem['concluido_em'] or '').strip()
    descricao_execucao = str(ordem['descricao_execucao'] or '').strip()
    if not concluido_em or not descricao_execucao:
        return False
    data_execucao = ordem['data_execucao'] or str(concluido_em)[:10] or ordem['data_abertura']
    execute("""UPDATE ordens_servico
               SET status='concluída', data_execucao=?, concluido_em=?,
               descricao_execucao=?, atualizado_em=? WHERE id=?""",
            (data_execucao, concluido_em, descricao_execucao, now(), os_id))
    registrar_historico(os_id, ordem['status'], 'concluída', session.get('user_id'),
                        'Conclusão confirmada com data, hora e descrição preenchidas.')
    return True


def _texto_da_os(arquivo):
    """Extrai texto de PDF, DOCX, RTF ou TXT sem gravar o upload."""
    nome = secure_filename(arquivo.filename or '')
    ext = os.path.splitext(nome)[1].lower()
    dados = arquivo.read()
    arquivo.stream.seek(0)
    if ext == '.pdf':
        try:
            import fitz
            doc = fitz.open(stream=dados, filetype='pdf')
            return '\n'.join(pagina.get_text('text') for pagina in doc)
        except Exception:
            return ''
    if ext == '.docx':
        try:
            with zipfile.ZipFile(io.BytesIO(dados)) as pacote:
                xml = pacote.read('word/document.xml').decode('utf-8', errors='ignore')
            xml = re.sub(r'</w:(?:p|tr)>', '\n', xml)
            return unescape(re.sub(r'<[^>]+>', ' ', xml))
        except Exception:
            return ''
    if ext in ('.rtf', '.doc', '.txt'):
        def _decode_text_bytes(raw):
            for enc in ('utf-8-sig', 'cp1252', 'latin-1'):
                try:
                    decoded = raw.decode(enc)
                except UnicodeDecodeError:
                    continue
                if decoded.count('\ufffd') <= 1:
                    return decoded
            return raw.decode('cp1252', errors='replace')

        def _rtf_hex_to_text(match):
            try:
                return bytes.fromhex(match.group(1)).decode('cp1252')
            except Exception:
                return ' '

        texto = _decode_text_bytes(dados)
        if ext == '.rtf':
            # O scanner grava a pagina como um grande grupo \pict hexadecimal.
            # Pixels nao podem participar da identificacao do numero da O.S.
            saida, i = [], 0
            while i < len(texto):
                if texto[i] == '{':
                    cabecalho = texto[i:i + 80].lower()
                    if re.match(r'^\{(?:\\\*\s*)?\\(?:shppict|nonshppict|pict)\b', cabecalho):
                        nivel, i = 1, i + 1
                        while i < len(texto) and nivel:
                            if texto[i] == '{' and texto[i - 1] != '\\':
                                nivel += 1
                            elif texto[i] == '}' and texto[i - 1] != '\\':
                                nivel -= 1
                            i += 1
                        continue
                saida.append(texto[i])
                i += 1
            texto = ''.join(saida)
            # Preserva acentos do RTF antigo: \'e7 -> ?, \'e3 -> ?, etc.
            texto = re.sub(r"\\'([0-9a-fA-F]{2})", _rtf_hex_to_text, texto)
        texto = re.sub(r'\\[a-zA-Z]+-?\d* ?', ' ', texto)
        return re.sub(r'[{}]', ' ', texto)
    return ''


def _primeiro_grupo(texto, padroes, flags=re.I):
    for padrao in padroes:
        achado = re.search(padrao, texto, flags)
        if achado:
            return re.sub(r'\s+', ' ', achado.group(1)).strip(' :-\t\r\n')
    return ''


def _extrair_data_hora_os(texto):
    texto = (texto or '').replace('\xa0', ' ')
    data_rx = r'(\d{1,2}/\d{1,2}/(?:\d{2}|\d{4}))'
    data = _primeiro_grupo(texto, (
        rf'DATA\s+SOLICI(?:T)?ADA\s*:\s*{data_rx}',
        rf'DATA\s+(?:DE\s+)?ABERTURA\s*:\s*{data_rx}',
        rf'DATA\s+(?:DA\s+)?O\.?S\.?\s*:\s*{data_rx}',
        rf'\bDATA\s*:\s*{data_rx}',
    ))
    hora = _primeiro_grupo(texto, (
        r'HORA\s+SOLICITADA\s*:\s*(\d{1,2}:\d{2})',
        r'HORA\s+(?:DA\s+)?O\.?S\.?\s*:\s*(\d{1,2}:\d{2})',
        r'\bHORA\s*:\s*(\d{1,2}:\d{2})',
    ))
    return data, hora


def _extrair_conclusao_os(texto):
    texto = (texto or '').replace('\xa0', ' ')
    data_rx = r'(\d{1,2}/\d{1,2}/(?:\d{2}|\d{4}))'
    data = _primeiro_grupo(texto, (
        rf'DATA\s+CONCLUS(?:A|Ãƒ|ÃƒÆ’|ÃƒO|AO)O\s*:\s*{data_rx}',
        rf'DATA\s+(?:DE\s+)?CONCLUS(?:A|Ãƒ|ÃƒÆ’|ÃƒO|AO)O\s*:\s*{data_rx}',
        rf'CONCLU[IÃ]D[AO]\s+EM\s*:\s*{data_rx}',
    ))
    hora = _primeiro_grupo(texto, (
        r'HORA\s+CONCLUS(?:A|Ãƒ|ÃƒÆ’|ÃƒO|AO)O\s*:\s*(\d{1,2}:\d{2})',
        r'HORA\s+(?:DE\s+)?CONCLUS(?:A|Ãƒ|ÃƒÆ’|ÃƒO|AO)O\s*:\s*(\d{1,2}:\d{2})',
    ))
    return data, hora


def _resolver_nome_por_codigo_pessoa(valor):
    """Converte códigos CIGAM/usuário extraídos da O.S. para nome legível.

    Algumas O.S. digitalizadas trazem somente o código do responsável no campo
    RESPONSÁVEL O.S.; a tela de Chamados deve exibir o nome, nunca o código cru.
    """
    codigo = re.sub(r'\D+', '', str(valor or ''))
    if not codigo:
        return ''
    candidatos = {codigo, codigo.lstrip('0'), codigo.zfill(6)}
    placeholders = ','.join('?' for _ in candidatos)
    args = tuple(candidatos)
    col = query(f"""
        SELECT nome FROM colaboradores
        WHERE REPLACE(REPLACE(COALESCE(codigo_cigam,''),'.',''),' ','') IN ({placeholders})
           OR printf('%06d', CAST(COALESCE(codigo_cigam,'0') AS INTEGER)) IN ({placeholders})
        LIMIT 1
    """, args + args, one=True)
    if col and col.get('nome'):
        return str(col['nome']).strip()
    user = query(f"""
        SELECT nome FROM usuarios
        WHERE REPLACE(REPLACE(COALESCE(sistema_user_id,''),'.',''),' ','') IN ({placeholders})
           OR printf('%06d', CAST(COALESCE(sistema_user_id,'0') AS INTEGER)) IN ({placeholders})
        LIMIT 1
    """, args + args, one=True)
    if user and user.get('nome'):
        return str(user['nome']).strip()
    return ''


def _limpar_nome_extraido_pessoa(valor):
    texto = re.sub(r'\s+', ' ', str(valor or '')).strip(' :-')
    if not texto:
        return ''
    texto = re.sub(r'^\s*\d+\s*-\s*', '', texto).strip(' :-')
    if re.fullmatch(r'\d{3,}', texto):
        return _resolver_nome_por_codigo_pessoa(texto)
    return texto


def _analisar_os_documento(arquivo):
    """LÃª os principais campos da O.S. e devolve dados prontos para o chamado."""
    texto_original = _texto_da_os(arquivo)
    texto = texto_original.replace('\xa0', ' ')
    nome = secure_filename(arquivo.filename or '')
    numero = _extrair_numero_os_rotulado(texto)

    descricao = _primeiro_grupo(texto, (
        r'(?:SOLICITADO|DESCRI(?:C|\u00c7)(?:A|\u00c3)O\s+(?:DA\s+MANUTEN(?:C|\u00c7)(?:A|\u00c3)O|DO\s+PROBLEMA|DO\s+SERVI(?:C|\u00c7)O))\s*:\s*(.+?)(?=\n\s*(?:RESPONS(?:A|\u00c1)VEL|EQUIPE|DATA|HORA|ATIVIDADES|SERVI(?:C|\u00c7)O\s+EXECUTADO)\b|$)',
    ), flags=re.I | re.S)
    codigo_mf = _primeiro_grupo(texto, (
        r'(?:EQUIPAMENTO|M\.?F\.?)\s*:\s*(?:MF\s*)?([A-Z0-9._\-/]{1,20})',
    ))
    setor = _primeiro_grupo(texto, (r'SETOR\s*:\s*([^\n\r]{2,80})',))
    solicitante = _primeiro_grupo(texto, (
        r'SOLICITANTE\s*:\s*([^\n\r]{2,100})',
        r'REQUISITANTE\s*:\s*([^\n\r]{2,100})',
    ))
    responsavel = _primeiro_grupo(texto, (r'RESPONS(?:A|\u00c1)VEL\s+(?:O\.?S\.?)\s*:\s*([^\n\r]{2,100})',))
    equipe_doc = _primeiro_grupo(texto, (r'EQUIPE\s*:\s*([^\n\r]{2,100})',))
    equipe_base = f'{equipe_doc} {texto}'.lower()

    # Leitura especÃ­fica do modelo de O.S. CIGAM: nÃºmero, MF e solicitado.
    numero_os = _extrair_numero_os_rotulado(texto)
    if numero_os:
        numero = numero_os
    solicitado_os = re.search(
        r'(?:\d{1,8}\s*-\s*)?SOLICITADO\s*:\s*(.+?)(?=\s*RESPONS.{0,30}?O\.?S\.?\s*:|\s*EQUIPE\s*:|\s*DATA\s+SOLICITADA\s*:|$)',
        texto, re.I | re.S)
    if solicitado_os:
        descricao = re.sub(r'\s+', ' ', solicitado_os.group(1)).strip(' :-')
    linha_equipamento_os = _primeiro_grupo(texto, (r'EQUIPAMENTO\s*:\s*([^\n\r]{2,180})',))
    mf_os = re.search(r'\b(MF\s*0*\d+[A-Z0-9._\-/]*)\b', linha_equipamento_os, re.I)
    if mf_os:
        codigo_mf = re.sub(r'\s+', '', mf_os.group(1)).upper()
        equipamento_nome = re.sub(r'\s*-?\s*' + re.escape(mf_os.group(1)) + r'\b', '', linha_equipamento_os, flags=re.I)
        equipamento_nome = re.sub(r'^\s*\d+\s*-\s*', '', equipamento_nome).strip(' -')
    else:
        equipamento_nome = ''
    responsavel = _limpar_nome_extraido_pessoa(responsavel)
    if not solicitante:
        solicitante = responsavel
    else:
        solicitante = _limpar_nome_extraido_pessoa(solicitante)

    equipamento_bloco = re.search(
        r'EQUIPAMENTO\s*:\s*(.+?)(?=\s*TIPO\s+DE\s+O\.?S\.?\s*:|\s*SETOR\s*:|$)',
        texto, re.I | re.S)
    if equipamento_bloco:
        equipamento_lido = re.sub(r'\s+', ' ', equipamento_bloco.group(1)).strip()
        mf_lido = re.search(r'\b(MF\s*0*\d+[A-Z0-9._\-/]*)\b', equipamento_lido, re.I)
        if mf_lido:
            codigo_mf = re.sub(r'\s+', '', mf_lido.group(1)).upper()
            equipamento_nome = re.sub(r'\s*-?\s*' + re.escape(mf_lido.group(1)) + r'\b', '', equipamento_lido, flags=re.I)
            equipamento_nome = re.sub(r'^\s*\d+\s*-\s*', '', equipamento_nome).strip(' -')
        else:
            # Modelo CIGAM: "1 - PRODUCAO ... - 80011094". O primeiro
            # nÃºmero Ã© a classificaÃ§Ã£o; a referÃªncia MF Ã© o cÃ³digo longo final.
            referencias = re.findall(r'(?<!\d)(\d{5,})(?!\d)', equipamento_lido)
            if referencias:
                codigo_mf = referencias[-1]
                equipamento_nome = re.sub(r'\s*-\s*' + re.escape(codigo_mf) + r'\s*$', '', equipamento_lido)
                equipamento_nome = re.sub(r'^\s*\d+\s*-\s*', '', equipamento_nome).strip(' -')

    responsavel_bloco = re.search(
        r'RESPONS.{0,40}?O\.?S\.?\s*:\s*(.+?)(?=\s*EQUIPE\s*:|$)',
        texto, re.I | re.S)
    if responsavel_bloco:
        responsavel_lido = re.sub(r'\s+', ' ', responsavel_bloco.group(1)).strip()
        responsavel_lido = _limpar_nome_extraido_pessoa(responsavel_lido)
        if responsavel_lido:
            responsavel = responsavel_lido
            if not solicitante:
                solicitante = responsavel_lido

    if re.fullmatch(r'\d{3,}', str(solicitante or '').strip()):
        solicitante = _resolver_nome_por_codigo_pessoa(solicitante)
    if re.fullmatch(r'\d{3,}', str(responsavel or '').strip()):
        responsavel = _resolver_nome_por_codigo_pessoa(responsavel)

    descricao = re.sub(r'^\s*\d+\s*-\s*SOLICITADO\s*:\s*', '', descricao, flags=re.I).strip()
    descricao = re.split(r'\s*RESPONS.{0,40}?O\.?S\.?\s*:', descricao, flags=re.I)[0].strip()
    equipe = 'eletricista' if 'eletric' in equipe_base else ('mecÃ¢nico' if 'mecan' in equipe_base else '')

    data, hora = _extrair_data_hora_os(texto)
    if not data or not hora:
        texto_ocr = _texto_ocr_scan(arquivo)
        data_ocr, hora_ocr = _extrair_data_hora_os(texto_ocr)
        data = data or data_ocr
        hora = hora or hora_ocr
    data_iso = now()[:10]
    if data:
        try:
            formato_data = '%d/%m/%y' if re.search(r'/\d{2}$', data) else '%d/%m/%Y'
            data_iso = datetime.strptime(data, formato_data).strftime('%Y-%m-%d')
        except ValueError:
            pass
    criado_em = f'{data_iso} {hora}:00' if hora else f'{data_iso} 00:00:00'
    conclusao, hora_conclusao = _extrair_conclusao_os(texto)
    status = 'concluída' if conclusao or re.search(r'\b(?:STATUS|SITUA(?:C|\u00c7)(?:A|\u00c3)O)\s*:\s*(?:CONCLU[IÃ]DA|REALIZADA|VALIDADA)', texto, re.I) else 'aberta'
    concluido_em = ''
    if conclusao:
        try:
            formato_conclusao = '%d/%m/%y' if re.search(r'/\d{2}$', conclusao) else '%d/%m/%Y'
            conclusao_iso = datetime.strptime(conclusao, formato_conclusao).strftime('%Y-%m-%d')
            concluido_em = f'{conclusao_iso} {hora_conclusao}:00' if hora_conclusao else f'{conclusao_iso} 00:00:00'
        except ValueError:
            concluido_em = ''
    if concluido_em:
        status = 'concluída'
    return {
        'numero': str(int(numero)) if numero and numero.isdigit() else numero,
        'descricao': descricao or 'DescriÃ§Ã£o nÃ£o identificada no documento',
        'codigo_mf': codigo_mf.strip().upper(), 'equipamento_nome': equipamento_nome, 'setor': setor,
        'solicitante': solicitante, 'responsavel': responsavel,
        'equipe': equipe, 'data_abertura': data_iso, 'criado_em': criado_em, 'concluido_em': concluido_em,
        'status': status, 'texto_extraido': texto_original,
    }


def _criar_ordem_importada(dados):
    """Recria no cadastro uma O.S. lida do documento digitalizado."""
    numero = _numero_cigam(dados['numero'])
    codigo_limpo = re.sub(r'[^0-9A-Z]', '', dados.get('codigo_mf') or '')
    equipamento = None
    if codigo_limpo:
        equipamento = query("""SELECT * FROM equipamentos
                              WHERE REPLACE(UPPER(REPLACE(REPLACE(codigo,' ',''),'-','')),'MF','')
                                    = REPLACE(?,'MF','')""", (codigo_limpo,), one=True)
    if not equipamento and dados.get('equipamento_nome'):
        equipamento = query("SELECT * FROM equipamentos WHERE UPPER(nome)=UPPER(?) LIMIT 1",
                           (dados['equipamento_nome'],), one=True)
    if not equipamento:
        equipamento = query("""SELECT * FROM equipamentos
                              WHERE REPLACE(UPPER(codigo),'MF','')='80011094'
                                 OR codigo='80011094' LIMIT 1""", one=True)
    if not equipamento:
        raise ValueError('O equipamento genÃ©rico 80011094 nÃ£o foi encontrado no cadastro.')

    oid = execute(
        """INSERT INTO ordens_servico
           (numero,equipamento_id,setor_id,tipo,equipe,prioridade,descricao,data_abertura,status,concluido_em,
            criado_em,criado_por,solicitante_historico,mf_historico,equipamento_historico,
            setor_historico,tecnico_responsavel,is_historico)
           VALUES (?,?,?,?,?,'normal',?,?,?,?,?,?,?,?,?,?,?,?)""",
        (numero, equipamento['id'], equipamento['setor_id'], 'corretiva', dados['equipe'],
         dados['descricao'], dados['data_abertura'], dados['status'], dados.get('concluido_em') or None, dados['criado_em'], session['user_id'],
         dados['solicitante'] or 'NÃ£o informado', dados['codigo_mf'] or equipamento['codigo'],
         dados.get('equipamento_nome') or equipamento['nome'],
         dados['setor'] or equipamento['local_setor'], None, 1)
    )
    registrar_historico(oid, None, dados['status'], session['user_id'],
                        'O.S. recriada por documento digitalizado')
    log_audit('ordens_servico', oid, 'upload_recriado', usuario_id=session.get('user_id'))
    _atualizar_backup_vivo_async(numero)
    return {'id': oid, 'numero': numero}


@os_bp.route('/upload-os', methods=['POST'])
@role_required('manutencao', 'admin')
def upload_os():
    arquivo = request.files.get('arquivo_os')
    if not arquivo or not arquivo.filename:
        flash('Selecione o arquivo da O.S.', 'warning')
        return _redirect_back()
    original = secure_filename(arquivo.filename)
    ext = os.path.splitext(original)[1].lower()
    if ext not in ('.pdf', '.docx', '.doc', '.rtf', '.txt'):
        flash('Formato nÃ£o permitido. Envie PDF, DOCX, DOC, RTF ou TXT.', 'danger')
        return _redirect_back()
    dados = _analisar_os_documento(arquivo)
    if not dados['numero']:
        flash('NÃ£o foi possÃ­vel identificar o nÃºmero da O.S. no documento.', 'danger')
        return _redirect_back()
    existente = query(
        """SELECT id, numero FROM ordens_servico
           WHERE LTRIM(RTRIM(UPPER(COALESCE(numero,'')), 'CS'), '0')=LTRIM(?, '0')
           ORDER BY id DESC LIMIT 1""",
        (str(dados['numero']),), one=True
    )
    if existente:
        flash(f"O sistema jÃ¡ possui a O.S. {existente['numero']}. Nenhum dado foi duplicado.", 'warning')
        return _redirect_back()

    codigo_limpo = re.sub(r'[^0-9A-Z]', '', dados['codigo_mf'])
    equipamento = None
    if codigo_limpo:
        equipamento = query("""SELECT * FROM equipamentos
                              WHERE REPLACE(UPPER(REPLACE(REPLACE(codigo,' ',''),'-','')),'MF','')
                                    = REPLACE(?,'MF','')""", (codigo_limpo,), one=True)
    if not equipamento and dados.get('equipamento_nome'):
        equipamento = query("SELECT * FROM equipamentos WHERE UPPER(nome)=UPPER(?) LIMIT 1",
                           (dados['equipamento_nome'],), one=True)
    if not equipamento:
        equipamento = query("SELECT * FROM equipamentos WHERE REPLACE(UPPER(codigo),'MF','')='80011094' OR codigo='80011094' LIMIT 1", one=True)
    if not equipamento:
        flash('O equipamento genÃ©rico 80011094 nÃ£o foi encontrado no cadastro.', 'danger')
        return _redirect_back()

    numero = _numero_cigam(dados['numero'])
    oid = execute(
        """INSERT INTO ordens_servico
           (numero,equipamento_id,setor_id,tipo,equipe,prioridade,descricao,data_abertura,status,concluido_em,
            criado_em,criado_por,solicitante_historico,mf_historico,equipamento_historico,
            setor_historico,tecnico_responsavel,is_historico)
           VALUES (?,?,?,?,?,'normal',?,?,?,?,?,?,?,?,?,?,?,?)""",
        (numero, equipamento['id'], equipamento['setor_id'], 'corretiva', dados['equipe'],
         dados['descricao'], dados['data_abertura'], dados['status'], dados.get('concluido_em') or None, dados['criado_em'], session['user_id'],
         dados['solicitante'] or 'NÃ£o informado', dados['codigo_mf'] or equipamento['codigo'],
           dados.get('equipamento_nome') or equipamento['nome'], dados['setor'] or equipamento['local_setor'], None, 1)
    )
    pasta = os.path.join(current_app.config['UPLOAD_FOLDER'], 'os_digitalizadas')
    os.makedirs(pasta, exist_ok=True)
    ordem_criada = {'id': oid, 'numero': numero}
    nome, _ = _substituir_scan_da_os(ordem_criada, arquivo, pasta, ext, original, dados.get('criado_em'))
    registrar_historico(oid, None, dados['status'], session['user_id'], 'O.S. importada por documento')
    log_audit('ordens_servico', oid, 'upload_importado', usuario_id=session.get('user_id'))
    _atualizar_backup_vivo_async(numero)
    flash(f"O.S. {numero} lida e adicionada aos chamados com sucesso.", 'success')
    return _redirect_back()


@os_bp.route('/digitalizadas', methods=['GET', 'POST'])
@role_required('manutencao', 'admin')
def digitalizadas():
    if request.method == 'POST':
        arquivos = [a for a in request.files.getlist('arquivos') if a and a.filename]
        if not arquivos:
            flash('Selecione um ou mais arquivos digitalizados.', 'warning')
            return redirect(_retorno_lista())
        pasta = os.path.join(current_app.config['UPLOAD_FOLDER'], 'os_digitalizadas')
        os.makedirs(pasta, exist_ok=True)
        importados, duplicadas, erros = [], [], []
        for arquivo in arquivos:
            original = secure_filename(arquivo.filename)
            ext = os.path.splitext(original)[1].lower()
            ordem = _localizar_os_no_scan(arquivo)
            if not ordem:
                dados = _analisar_os_documento(arquivo)
                if not dados.get('numero'):
                    dados['numero'] = _numero_os_do_documento(arquivo)
                if not dados.get('numero'):
                    erros.append(f'{arquivo.filename}: nÃºmero da O.S. nÃ£o identificado')
                    continue
                ordem = query("""SELECT id, numero, criado_em, data_abertura FROM ordens_servico
                                WHERE LTRIM(RTRIM(UPPER(numero), 'CS'), '0')=?
                                ORDER BY id DESC LIMIT 1""",
                              (str(int(dados['numero'])),), one=True)
                if not ordem:
                    try:
                        ordem = _criar_ordem_importada(dados)
                    except ValueError as erro:
                        erros.append(f'{arquivo.filename}: {erro}')
                        continue
            scan_existente = query(
                "SELECT id FROM os_fotos WHERE os_id=? AND tipo='os_scaneada' LIMIT 1",
                (ordem['id'],), one=True
            )
            if scan_existente:
                duplicadas.append(str(ordem['numero']))
                continue
            data_scan = _data_documento_scan(arquivo) or ordem.get('criado_em')
            nome, substituido = _substituir_scan_da_os(ordem, arquivo, pasta, ext, original, data_scan)
            log_audit('ordens_servico', ordem['id'], 'scan_importado', usuario_id=session.get('user_id'))
            importados.append(f"{ordem['numero']}{' (substituÃ­da)' if substituido else ''}")
        if importados:
            flash(f"DigitalizaÃ§Ãµes importadas: {', '.join(importados)}.", 'success')
        if duplicadas:
            flash(f"O sistema jÃ¡ possui a O.S. {', '.join(duplicadas)}. Nenhum arquivo foi duplicado.", 'warning')
        for erro in erros:
            flash(erro, 'danger')
        return redirect(_retorno_lista())

    busca = request.args.get('busca', '').strip()
    sql = """SELECT f.*, os.numero, u.nome AS enviado_nome
             FROM os_fotos f JOIN ordens_servico os ON os.id=f.os_id
             LEFT JOIN usuarios u ON u.id=f.enviado_por
             WHERE f.tipo='os_scaneada'"""
    args = []
    if busca:
        sql += " AND (os.numero LIKE ? OR f.descricao LIKE ?)"
        args.extend((f'%{busca}%', f'%{busca}%'))
    sql += " ORDER BY CAST(NULLIF(LTRIM(os.numero,'0'),'') AS INTEGER) DESC, f.criado_em DESC"
    scans = query(sql, args)
    return render_template('os/digitalizadas.html', scans=scans, busca=busca)


@os_bp.route('/digitalizadas/<int:fid>/substituir', methods=['POST'])
@role_required('manutencao', 'admin')
def substituir_digitalizada(fid):
    scan = query("SELECT f.*, os.numero FROM os_fotos f JOIN ordens_servico os ON os.id=f.os_id WHERE f.id=? AND f.tipo='os_scaneada'", (fid,), one=True)
    arquivo = request.files.get('arquivo')
    if not scan or not arquivo or not arquivo.filename:
        flash('Selecione o novo arquivo da O.S.', 'warning')
        return redirect(url_for('os.digitalizadas', embedded=request.form.get('embedded', '')))
    pasta = os.path.join(current_app.config['UPLOAD_FOLDER'], 'os_digitalizadas')
    os.makedirs(pasta, exist_ok=True)
    original = secure_filename(arquivo.filename) or 'arquivo'
    ext = os.path.splitext(original)[1].lower()
    data_scan = _data_documento_scan(arquivo) or scan['criado_em']
    _substituir_scan_da_os({'id': scan['os_id'], 'numero': scan['numero']}, arquivo, pasta, ext, original, data_scan)
    log_audit('ordens_servico', scan['os_id'], 'scan_substituido', usuario_id=session.get('user_id'))
    flash(f"Arquivo da O.S. {scan['numero']} atualizado.", 'success')
    return redirect(url_for('os.digitalizadas', embedded=request.form.get('embedded', '')))


@os_bp.route('/digitalizadas/<int:fid>/excluir', methods=['POST'])
@role_required('manutencao', 'admin')
def excluir_digitalizada(fid):
    scan = query("SELECT f.*, os.numero FROM os_fotos f JOIN ordens_servico os ON os.id=f.os_id WHERE f.id=? AND f.tipo='os_scaneada'", (fid,), one=True)
    if not scan:
        flash('DigitalizaÃ§Ã£o nÃ£o encontrada.', 'warning')
        return redirect(url_for('os.digitalizadas', embedded=request.form.get('embedded', '')))
    caminho = os.path.join(current_app.config['UPLOAD_FOLDER'], 'os_digitalizadas', scan['arquivo'])
    if os.path.isfile(caminho):
        try:
            os.remove(caminho)
        except OSError:
            current_app.logger.exception('Falha ao excluir o arquivo digitalizado %s', caminho)
            flash('O arquivo da O.S. estÃ¡ em uso e nÃ£o pÃ´de ser excluÃ­do.', 'danger')
            return redirect(url_for('os.digitalizadas', embedded=request.form.get('embedded', '')))
    execute("DELETE FROM os_fotos WHERE id=?", (fid,))
    log_audit('ordens_servico', scan['os_id'], 'scan_excluido', usuario_id=session.get('user_id'))
    flash(f"DigitalizaÃ§Ã£o da O.S. {scan['numero']} excluÃ­da.", 'success')
    return redirect(url_for('os.digitalizadas', embedded=request.form.get('embedded', '')))


@os_bp.route('/<int:oid>')
@login_required
def detalhe(oid):
    ordem = query("""
        WITH equipamentos_mf AS MATERIALIZED (
            SELECT MIN(id) AS id,
                   REPLACE(REPLACE(REPLACE(UPPER(TRIM(codigo)),' ',''),'-',''),'MF','') AS mf_norm
            FROM equipamentos
            WHERE codigo IS NOT NULL AND TRIM(codigo)<>''
            GROUP BY REPLACE(REPLACE(REPLACE(UPPER(TRIM(codigo)),' ',''),'-',''),'MF','')
        )
        SELECT os.*, COALESCE(NULLIF(NULLIF(UPPER(TRIM(os.mf_historico)),'1'),''),e.codigo) as eq_codigo,
               COALESCE(e_mf.nome,e.nome) as eq_nome, COALESCE(e_mf.id,e.id) as resolved_equipamento_id, e.fabrica,
               COALESCE(os.setor_historico,s.nome) as setor_nome, s.id as setor_id,
               COALESCE(os.solicitante_historico,c_sol.nome) as solicitante_nome,
               u_criador.nome as criado_por_nome,
               c_exe.nome as executor_nome,
               c_lid.nome as lider_nome
        FROM ordens_servico os
        JOIN equipamentos e ON e.id=os.equipamento_id
        LEFT JOIN equipamentos_mf em ON em.mf_norm =
          REPLACE(REPLACE(REPLACE(UPPER(COALESCE(os.mf_historico,'')),' ',''),'-',''),'MF','')
          AND COALESCE(os.mf_historico,'')<>'' AND UPPER(TRIM(os.mf_historico))<>'1'
        LEFT JOIN equipamentos e_mf ON e_mf.id=em.id
        LEFT JOIN setores s ON s.id=COALESCE(os.setor_id,e.setor_id)
        LEFT JOIN colaboradores c_sol ON c_sol.id=os.solicitante_id
        LEFT JOIN usuarios u_criador ON u_criador.id=os.criado_por
        LEFT JOIN colaboradores c_exe ON c_exe.id=os.executor_id
        LEFT JOIN colaboradores c_lid ON c_lid.id=os.lider_validador_id
        WHERE os.id=?
    """, (oid,), one=True)
    if not ordem:
        flash('Chamado nÃ£o encontrado.', 'danger')
        return _redirect_back()

    historico = query("""
        SELECT h.*, u.nome as usuario_nome
        FROM os_historico h JOIN usuarios u ON u.id=h.usuario_id
        WHERE h.os_id=? ORDER BY h.criado_em
    """, (oid,))
    fotos = query("SELECT * FROM os_fotos WHERE os_id=? ORDER BY criado_em", (oid,))
    pecas = query("SELECT * FROM os_pecas WHERE os_id=? ORDER BY id", (oid,))
    concluido_em = ordem['concluido_em']
    if not concluido_em and ordem['status'] in ('validada', 'concluída'):
        fim_hist = query("""
            SELECT criado_em FROM os_historico
            WHERE os_id=? AND status_novo IN ('validada','concluída')
            ORDER BY criado_em DESC LIMIT 1
        """, (oid,), one=True)
        concluido_em = fim_hist['criado_em'] if fim_hist else ordem['atualizado_em']
    duracao_chamado = _duracao_chamado(ordem['criado_em'], concluido_em)
    nomes_equipe = [n.strip() for n in (ordem['tecnico_responsavel'] or '').split(',') if n.strip()]
    operadores_equipe = carregar_operadores_equipe()
    mecanicos_keys = {_norm_operador_key(item) for item in operadores_equipe['mecânicos']}
    eletricistas_keys = {_norm_operador_key(item) for item in operadores_equipe['eletricistas']}
    equipe_ordem = _norm_operador_key(ordem['equipe'])
    mecanicos_selecionados = []
    eletricistas_selecionados = []
    for nome in nomes_equipe:
        chave_nome = _norm_operador_key(nome)
        if chave_nome in eletricistas_keys and equipe_ordem != 'mecanico':
            eletricistas_selecionados.append(nome)
        elif chave_nome in mecanicos_keys and equipe_ordem != 'eletricista':
            mecanicos_selecionados.append(nome)
        elif 'eletric' in equipe_ordem and 'mecanico' not in equipe_ordem:
            eletricistas_selecionados.append(nome)
        else:
            mecanicos_selecionados.append(nome)
    equipamentos = query("""SELECT e.*, s.nome AS setor_nome FROM equipamentos e
                            LEFT JOIN setores s ON s.id=e.setor_id
                            WHERE e.status='ativo' ORDER BY e.codigo, e.nome""")

    return render_template('os/detalhe.html',
                           ordem=ordem, historico=historico, fotos=fotos,
                           pecas=pecas, status_labels=STATUS_LABELS,
                           editable_status_labels=EDITABLE_STATUS_LABELS,
                           concluido_em=concluido_em,
                           duracao_chamado=duracao_chamado,
                           equipamentos=equipamentos,
                           mecanicos_selecionados=mecanicos_selecionados,
                           eletricistas_selecionados=eletricistas_selecionados,
                           retorno=_retorno_lista())


@os_bp.route('/<int:oid>/executar', methods=['GET', 'POST'])
@role_required('manutencao', 'admin')
def executar(oid):
    ordem = query("""
        SELECT os.*, e.nome as eq_nome, e.codigo as eq_codigo
        FROM ordens_servico os JOIN equipamentos e ON e.id=os.equipamento_id
        WHERE os.id=?
    """, (oid,), one=True)
    if not ordem:
        flash('Chamado nÃ£o encontrado.', 'danger')
        return _redirect_back()
    if ordem['status'] == 'validada':
        flash('Chamado jÃ¡ validado. NÃ£o pode ser editado.', 'danger')
        return redirect(url_for('os.detalhe', oid=oid))

    if request.method == 'POST':
        descricao_exec = request.form.get('descricao_execucao', '').strip()
        custo = request.form.get('custo', 0) or 0

        if not descricao_exec:
            flash('Descreva a execuÃ§Ã£o realizada.', 'danger')
            return redirect(request.url)

        # Identificar colaborador do usuÃ¡rio atual e verificar treinamento
        executor_col = query("SELECT id FROM colaboradores WHERE usuario_id=?",
                             (session['user_id'],), one=True)
        executor_col_id = executor_col['id'] if executor_col else None

        if executor_col_id:
            treinado = query("""
                SELECT 1 FROM pdca_treinados pt
                JOIN pdca_equipamentos pe ON pe.pdca_id=pt.pdca_id
                WHERE pt.colaborador_id=? AND pe.equipamento_id=?
                LIMIT 1
            """, (executor_col_id, ordem['equipamento_id']), one=True)
            if not treinado:
                flash('Aviso: vocÃª nÃ£o possui PDCA de treinamento registrado para este equipamento. '
                      'A execuÃ§Ã£o foi registrada, mas recomenda-se realizar o treinamento formal.',
                      'warning')

        status_ant = ordem['status']
        execute(
            """UPDATE ordens_servico SET status='executada', data_execucao=?,
               descricao_execucao=?, custo=?, executor_id=?, atualizado_em=? WHERE id=?""",
            (request.form.get('data_execucao') or now()[:10],
             descricao_exec, float(custo), executor_col_id, now(), oid)
        )

        # Salvar peÃ§as utilizadas
        descricoes = request.form.getlist('peca_descricao[]')
        qtds = request.form.getlist('peca_qtd[]')
        unids = request.form.getlist('peca_unid[]')
        custos_u = request.form.getlist('peca_custo_u[]')
        for i, desc in enumerate(descricoes):
            if desc.strip():
                qty = float(qtds[i] or 0)
                cu = float(custos_u[i] or 0)
                execute(
                    """INSERT INTO os_pecas (os_id, descricao, quantidade, unidade, custo_unitario, custo_total)
                       VALUES (?,?,?,?,?,?)""",
                    (oid, desc.strip(), qty, unids[i] if i < len(unids) else '',
                     cu, qty * cu)
                )

        # Upload de fotos de evidÃªncia
        fotos = request.files.getlist('fotos[]')
        for foto in fotos:
            if foto and foto.filename:
                ext = foto.filename.rsplit('.', 1)[-1].lower()
                if ext in {'jpg', 'jpeg', 'png', 'gif', 'webp'}:
                    nome = f"{uuid.uuid4().hex}.{ext}"
                    pasta = os.path.join(current_app.config['UPLOAD_FOLDER'], 'os')
                    os.makedirs(pasta, exist_ok=True)
                    foto.save(os.path.join(pasta, nome))
                    execute(
                        """INSERT INTO os_fotos (os_id, arquivo, tipo, enviado_por, criado_em)
                           VALUES (?,?,'evidencia',?,?)""",
                        (oid, nome, session['user_id'], now())
                    )

        registrar_historico(oid, status_ant, 'executada', session['user_id'], 'ExecuÃ§Ã£o registrada')
        log_audit('ordens_servico', oid, 'executar', usuario_id=session['user_id'])
        flash('ExecuÃ§Ã£o registrada. Chamado aguardando validaÃ§Ã£o do lÃ­der.', 'success')
        return redirect(url_for('os.detalhe', oid=oid))

    return render_template('os/executar.html', ordem=ordem)


@os_bp.route('/<int:oid>/validar', methods=['GET', 'POST'])
@role_required('lider', 'supervisor', 'gerente', 'admin', 'sgq')
def validar(oid):
    ordem = query("""
        SELECT os.*, e.nome as eq_nome, e.codigo as eq_codigo, e.setor_id,
               s.lider_id, c.nome as executor_nome
        FROM ordens_servico os
        JOIN equipamentos e ON e.id=os.equipamento_id
        LEFT JOIN setores s ON s.id=e.setor_id
        LEFT JOIN colaboradores c ON c.id=os.executor_id
        WHERE os.id=?
    """, (oid,), one=True)
    if not ordem:
        flash('Chamado nÃ£o encontrado.', 'danger')
        return _redirect_back()
    if ordem['status'] != 'executada':
        flash('Chamado nÃ£o estÃ¡ aguardando validaÃ§Ã£o.', 'warning')
        return redirect(url_for('os.detalhe', oid=oid))

    if request.method == 'POST':
        decisao = request.form.get('decisao')
        observacao = request.form.get('observacao', '').strip()
        user = get_current_user()

        # Buscar colaborador vinculado ao usuÃ¡rio lÃ­der
        lider_col = query("SELECT id FROM colaboradores WHERE usuario_id=?", (user['id'],), one=True)
        lider_id = lider_col['id'] if lider_col else None

        if decisao == 'aprovar':
            execute(
                """UPDATE ordens_servico SET status='validada', lider_validador_id=?,
                   data_validacao=?, concluido_em=?, atualizado_em=? WHERE id=?""",
                (lider_id, now()[:10], now(), now(), oid)
            )
            registrar_historico(oid, 'executada', 'validada', user['id'],
                                f'Aprovada pelo lÃ­der. {observacao}')
            # Atualizar plano preventivo se for OS de preventiva
            if ordem['plano_preventivo_id']:
                _atualizar_plano_apos_execucao(ordem['plano_preventivo_id'], ordem)
            flash('Chamado aprovado e concluÃ­do.', 'success')
        elif decisao == 'reprovar':
            if not observacao:
                flash('Informe o motivo da reprovaÃ§Ã£o.', 'danger')
                return redirect(request.url)
            execute(
                """UPDATE ordens_servico SET status='reprovada', motivo_reprovacao=?,
                   atualizado_em=? WHERE id=?""",
                (observacao, now(), oid)
            )
            registrar_historico(oid, 'executada', 'reprovada', user['id'],
                                f'Reprovada: {observacao}')
            flash('Chamado reprovado. Executor deverÃ¡ refazer a execuÃ§Ã£o.', 'warning')

        log_audit('ordens_servico', oid, f'validacao_{decisao}', usuario_id=user['id'])
        return redirect(url_for('os.detalhe', oid=oid))

    fotos = query("SELECT * FROM os_fotos WHERE os_id=?", (oid,))
    pecas = query("SELECT * FROM os_pecas WHERE os_id=?", (oid,))
    return render_template('os/validar.html', ordem=ordem, fotos=fotos, pecas=pecas)


def _atualizar_plano_apos_execucao(plano_id, ordem):
    """Atualiza data/horas da Ãºltima execuÃ§Ã£o e calcula prÃ³xima."""
    from datetime import datetime, timedelta
    plano = query("SELECT * FROM planos_preventivos WHERE id=?", (plano_id,), one=True)
    if not plano:
        return
    data_exec = ordem['data_execucao'] or now()[:10]
    if plano['tipo_gatilho'] == 'tempo':
        proxima = (datetime.strptime(data_exec, '%Y-%m-%d') +
                   timedelta(days=plano['intervalo_dias'])).strftime('%Y-%m-%d')
        execute(
            """UPDATE planos_preventivos SET ultima_execucao_data=?,
               proxima_execucao_data=?, atualizado_em=? WHERE id=?""",
            (data_exec, proxima, now(), plano_id)
        )
    elif plano['tipo_gatilho'] == 'horimetro':
        ultima_leitura = query(
            "SELECT MAX(horas) as h FROM horimetro_leituras WHERE equipamento_id=?",
            (ordem['equipamento_id'],), one=True
        )
        horas_atual = ultima_leitura['h'] if ultima_leitura and ultima_leitura['h'] else 0
        proxima_h = horas_atual + plano['intervalo_horas']
        execute(
            """UPDATE planos_preventivos SET ultima_execucao_data=?,
               ultima_execucao_horas=?, proxima_execucao_horas=?, atualizado_em=? WHERE id=?""",
            (data_exec, horas_atual, proxima_h, now(), plano_id)
        )


@os_bp.route('/<int:oid>/iniciar', methods=['POST'])
@role_required('manutencao', 'admin')
def iniciar(oid):
    """Muda status de aberta para em_andamento."""
    ordem = query("SELECT numero, status FROM ordens_servico WHERE id=?", (oid,), one=True)
    if ordem and ordem['status'] == 'aberta':
        execute("UPDATE ordens_servico SET status='em_andamento', atualizado_em=? WHERE id=?", (now(), oid))
        registrar_historico(oid, 'aberta', 'em_andamento', session['user_id'], 'ExecuÃ§Ã£o iniciada')
        _atualizar_backup_vivo_async(ordem['numero'])
        flash('Chamado em andamento.', 'info')
    return redirect(url_for('os.detalhe', oid=oid))


@os_bp.route('/<int:oid>/editar', methods=['GET', 'POST'])
@role_required('admin', 'manutencao')
def editar(oid):
    ordem = query("""
        SELECT os.*, e.codigo as eq_codigo, e.nome as eq_nome,
               c_exe.nome as executor_nome
        FROM ordens_servico os
        JOIN equipamentos e ON e.id=os.equipamento_id
        LEFT JOIN colaboradores c_exe ON c_exe.id=os.executor_id
        WHERE os.id=?
    """, (oid,), one=True)
    if not ordem:
        flash('Chamado nÃ£o encontrado.', 'danger')
        return _redirect_back()

    equipamentos = query("""
        SELECT e.*, s.nome as setor_nome FROM equipamentos e
        LEFT JOIN setores s ON s.id=e.setor_id
        WHERE e.status='ativo' ORDER BY e.fabrica, e.codigo
    """)
    colaboradores = query("SELECT id, nome, cargo FROM colaboradores WHERE ativo=1 ORDER BY nome")

    if request.method == 'POST':
        tipo       = request.form.get('tipo', '').strip()
        prioridade = request.form.get('prioridade', 'normal').strip()
        descricao  = request.form.get('descricao', '').strip()
        eq_id      = request.form.get('equipamento_id', type=int)
        executor_id = request.form.get('executor_id') or None
        solicitante_id = request.form.get('solicitante_id') or None
        lider_id = request.form.get('lider_validador_id') or None
        executor_id = int(executor_id) if executor_id else None
        solicitante_id = int(solicitante_id) if solicitante_id else None
        lider_id = int(lider_id) if lider_id else None
        data_abertura = request.form.get('data_abertura', '').strip() or None
        prazo         = request.form.get('prazo', '').strip() or None
        status        = request.form.get('status', '').strip()
        numero        = _numero_cigam(request.form.get('numero', ''))
        equipe        = request.form.get('equipe', '').strip() or None
        data_execucao = request.form.get('data_execucao', '').strip() or None
        data_validacao = request.form.get('data_validacao', '').strip() or None
        descricao_execucao = request.form.get('descricao_execucao', '').strip() or None
        motivo_reprovacao = request.form.get('motivo_reprovacao', '').strip() or None
        inicio_execucao = request.form.get('inicio_execucao', '').strip().replace('T', ' ') or None
        concluido_em = request.form.get('concluido_em', '').strip().replace('T', ' ') or None
        custo = float(request.form.get('custo', '0').strip().replace(',', '.') or 0)
        if status not in EDITABLE_STATUS_LABELS:
            flash('SituaÃ§Ã£o invÃ¡lida para atualizaÃ§Ã£o do chamado.', 'danger')
            return redirect(request.url)
        if _is_status_concluido(status):
            inicio_dt = _parse_datetime_local(inicio_execucao)
            concluido_dt = _parse_datetime_local(concluido_em)
            if not descricao_execucao:
                flash('Descreva o serviÃ§o realizado antes de concluir o chamado.', 'warning')
                return redirect(request.url)
            if not inicio_dt:
                flash('Informe a data e a hora de inÃ­cio antes de concluir o chamado.', 'warning')
                return redirect(request.url)
            if not concluido_dt:
                flash('Informe a data e a hora de conclusÃ£o antes de concluir o chamado.', 'warning')
                return redirect(request.url)
            if concluido_dt < inicio_dt:
                flash('A conclusÃ£o nÃ£o pode ser anterior ao inÃ­cio do serviÃ§o.', 'warning')
                return redirect(request.url)
            if not equipe:
                flash('Defina a equipe antes de concluir o chamado.', 'warning')
                return redirect(request.url)
            if not (ordem['tecnico_responsavel'] or '').strip():
                flash('Defina ao menos um mecÃ¢nico ou eletricista antes de concluir o chamado.', 'warning')
                return redirect(request.url)
            inicio_execucao = inicio_dt.strftime('%Y-%m-%d %H:%M:%S')
            concluido_em = concluido_dt.strftime('%Y-%m-%d %H:%M:%S')
            data_execucao = data_execucao or concluido_em[:10]
        elif not _is_status_concluido(status):
            concluido_em = None

        if not numero or not tipo or not descricao or not eq_id:
            flash('Preencha os campos obrigatÃ³rios.', 'danger')
            return redirect(request.url)

        is_historico = 1 if _is_status_concluido(status) else 0
        execute(
            """UPDATE ordens_servico SET numero=?, tipo=?, prioridade=?, descricao=?,
               equipamento_id=?, solicitante_id=?, executor_id=?, data_abertura=?,
               prazo=?, status=?, equipe=?, data_execucao=?, descricao_execucao=?,
               custo=?, lider_validador_id=?, data_validacao=?,
               motivo_reprovacao=?, inicio_execucao=?, concluido_em=?, is_historico=?, atualizado_em=?
               WHERE id=?""",
            (numero, tipo, prioridade, descricao, eq_id, solicitante_id, executor_id,
             data_abertura, prazo, status, equipe, data_execucao,
             descricao_execucao, custo, lider_id, data_validacao,
             motivo_reprovacao, inicio_execucao, concluido_em, is_historico, now(), oid)
        )
        registrar_historico(oid, ordem['status'], status, session['user_id'],
                            'Chamado atualizado e salvo')
        log_audit('ordens_servico', oid, 'editar', usuario_id=session.get('user_id'))
        _atualizar_backup_vivo_async(numero)
        flash('Chamado atualizado com sucesso.', 'success')
        # Depois de salvar, encerra a ediÃ§Ã£o e volta Ã  listagem de origem,
        # preservando perÃ­odo, pÃ¡gina e filtros usados pelo usuÃ¡rio.
        return redirect(_retorno_lista_para_status(status, request.args.get('retorno', '')))

    return render_template('os/editar.html', ordem=ordem,
                           equipamentos=equipamentos, colaboradores=colaboradores,
                           prioridades=PRIORIDADES, tipos=TIPOS,
                           status_labels=EDITABLE_STATUS_LABELS)


@os_bp.route('/<int:oid>/excluir', methods=['POST'])
@role_required('admin', 'manutencao')
def excluir(oid):
    ordem = query("""
        SELECT os.id, os.numero AS numero_os, os.data_abertura, os.status, os.equipe,
               os.tecnico_responsavel,
               COALESCE(os.solicitante_historico, sol.nome) AS solicitante,
               COALESCE(os.mf_historico, eq.codigo) AS mf,
               COALESCE(os.equipamento_historico, eq.nome) AS equipamento,
               COALESCE(os.setor_historico, st.nome, eq.local_setor) AS local_setor,
               os.tipo, os.prioridade, os.descricao AS solicitado, os.data_execucao,
               os.inicio_execucao, os.concluido_em, os.descricao_execucao, os.custo,
               os.criado_em, os.atualizado_em, os.criado_por, os.is_historico
        FROM ordens_servico os
        LEFT JOIN equipamentos eq ON eq.id=os.equipamento_id
        LEFT JOIN setores st ON st.id=COALESCE(os.setor_id, eq.setor_id)
        LEFT JOIN colaboradores sol ON sol.id=os.solicitante_id
        WHERE os.id=?
    """, (oid,), one=True)
    if not ordem:
        flash('Chamado nÃ£o encontrado.', 'danger')
        return _redirect_back()

    fotos = query("SELECT arquivo, tipo FROM os_fotos WHERE os_id=?", (oid,))
    pasta_os = os.path.join(current_app.config['UPLOAD_FOLDER'], 'os')
    for f in fotos:
        pasta_arquivo = (os.path.join(current_app.config['UPLOAD_FOLDER'], 'os_digitalizadas')
                         if f['tipo'] == 'os_scaneada' else pasta_os)
        try:
            os.remove(os.path.join(pasta_arquivo, f['arquivo']))
        except OSError:
            pass

    db = get_db()
    try:
        db.execute("""INSERT OR REPLACE INTO os_integracao_bloqueios
                     (numero, os_id, dados_json, excluido_em, usuario_id, motivo)
                     VALUES (?,?,?,?,?,'Excluída pelo usuário no módulo Chamados')""",
                   (ordem['numero_os'], oid, json.dumps(dict(ordem), ensure_ascii=False),
                    now(), session.get('user_id')))
        db.execute("""INSERT OR REPLACE INTO os_historico_excluidos
                     (id, os_id, numero_os, status_anterior, status_novo,
                      usuario_id, observacao, criado_em)
                     SELECT id, os_id, ?, status_anterior, status_novo,
                            usuario_id, observacao, criado_em
                     FROM os_historico WHERE os_id=?""",
                   (ordem['numero_os'], oid))
        db.execute("DELETE FROM os_historico WHERE os_id=?", (oid,))
        db.execute("DELETE FROM os_fotos WHERE os_id=?", (oid,))
        db.execute("DELETE FROM os_pecas WHERE os_id=?", (oid,))
        db.execute("DELETE FROM ordens_servico WHERE id=?", (oid,))
        db.commit()
    except Exception:
        db.rollback()
        current_app.logger.exception('Falha ao excluir a O.S. %s', ordem['numero_os'])
        flash(f'NÃ£o foi possÃ­vel excluir a O.S. {ordem["numero_os"]}.', 'danger')
        return redirect(_retorno_lista())
    log_audit('ordens_servico', oid, 'excluir', usuario_id=session.get('user_id'))
    _atualizar_backup_vivo_async()
    flash(f'Chamado {ordem["numero_os"]} excluÃ­do com sucesso.', 'info')
    return redirect(_retorno_lista())


@os_bp.route('/exportar')
@login_required
def exportar():
    import openpyxl
    dados = query("""
        SELECT os.numero, e.codigo, e.nome as equipamento, os.tipo, os.prioridade,
               os.status, os.data_abertura, os.prazo, os.data_execucao,
               c_sol.nome as solicitante, c_exe.nome as executor,
               os.descricao, os.custo
        FROM ordens_servico os
        JOIN equipamentos e ON e.id=os.equipamento_id
        LEFT JOIN colaboradores c_sol ON c_sol.id=os.solicitante_id
        LEFT JOIN colaboradores c_exe ON c_exe.id=os.executor_id
        ORDER BY CAST(NULLIF(LTRIM(os.numero,'0'),'') AS INTEGER) DESC, os.criado_em DESC
    """)
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = 'Chamados'
    ws.append(['NÃºmero', 'TAG', 'Equipamento', 'Tipo', 'Prioridade', 'Status',
               'Abertura', 'Prazo', 'ExecuÃ§Ã£o', 'Solicitante', 'Executor',
               'DescriÃ§Ã£o', 'Custo (R$)'])
    for r in dados:
        ws.append(list(r))
    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    return send_file(buf, as_attachment=True, download_name='ordens_servico.xlsx',
                     mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')













