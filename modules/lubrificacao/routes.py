"""Modulo Lubrificacao Prensas — registro semanal por equipamento."""
from datetime import datetime, timedelta
from flask import Blueprint, render_template, request, redirect, url_for, flash, session
from modules.db import query, execute, now, log_audit
from modules.auth import role_required

lubrificacao_bp = Blueprint('lubrificacao', __name__)

OBS_PADRAO = 'Engraxe do rolamento do eixo intermediario'
_PRAZO_PROXIMO = 3  # dias — plano semanal, alertar 3 dias antes


def _status_por_ultimo(ultimo, intervalo_dias):
    hoje = datetime.now().date()
    if not ultimo or not ultimo['data_execucao'] or not intervalo_dias:
        return 'sem_data', None, None
    try:
        ultima_dt = datetime.strptime(ultimo['data_execucao'][:10], '%Y-%m-%d').date()
        proxima   = ultima_dt + timedelta(days=int(intervalo_dias))
        dias      = (proxima - hoje).days
        if dias < 0:
            return 'atrasada', proxima, abs(dias)
        if dias <= _PRAZO_PROXIMO:
            return 'proxima', proxima, dias
        return 'ok', proxima, dias
    except (ValueError, TypeError):
        return 'sem_data', None, None


def _carregar_equipamentos():
    """Retorna todos os (plano, equipamento) com plano de lubrificacao ativo."""
    primarios = query("""
        SELECT pp.id as plano_id, pp.nome as plano_nome,
               pp.intervalo_dias, pp.tipo_gatilho,
               e.id as equipamento_id, e.codigo, e.nome as eq_nome,
               e.fabrica, s.nome as setor_nome
        FROM planos_preventivos pp
        JOIN equipamentos e ON e.id = pp.equipamento_id
        LEFT JOIN setores s ON s.id = e.setor_id
        WHERE pp.ativo = 1 AND pp.nome LIKE '%lubrif%' AND e.status = 'ativo'
    """)
    secundarios = query("""
        SELECT pp.id as plano_id, pp.nome as plano_nome,
               pp.intervalo_dias, pp.tipo_gatilho,
               e.id as equipamento_id, e.codigo, e.nome as eq_nome,
               e.fabrica, s.nome as setor_nome
        FROM planos_preventivos pp
        JOIN planos_equipamentos pe ON pe.plano_id = pp.id
        JOIN equipamentos e ON e.id = pe.equipamento_id
        LEFT JOIN setores s ON s.id = e.setor_id
        WHERE pp.ativo = 1 AND pp.nome LIKE '%lubrif%' AND e.status = 'ativo'
          AND pe.equipamento_id != pp.equipamento_id
    """)
    seen = set()
    todos = []
    for row in list(primarios) + list(secundarios):
        key = (row['plano_id'], row['equipamento_id'])
        if key not in seen:
            seen.add(key)
            todos.append(dict(row))
    return todos


@lubrificacao_bp.route('/')
@role_required('admin')
def lista():
    equipamentos_raw = _carregar_equipamentos()

    col_atual = query("SELECT id, nome FROM colaboradores WHERE usuario_id=?",
                      (session['user_id'],), one=True)
    executor_id_atual   = col_atual['id']   if col_atual else None
    executor_nome_atual = col_atual['nome'] if col_atual else None

    plano_ids = list({r['plano_id'] for r in equipamentos_raw})
    checklist_map = {}
    if plano_ids:
        ph = ','.join('?' * len(plano_ids))
        itens_chk = query(
            f"SELECT plano_id, item FROM plano_checklist WHERE plano_id IN ({ph}) ORDER BY ordem",
            plano_ids
        )
        for item in itens_chk:
            checklist_map.setdefault(item['plano_id'], []).append(item['item'])

    itens = []
    for row in equipamentos_raw:
        row['checklist'] = checklist_map.get(row['plano_id'], [])
        ultimo = query("""
            SELECT lr.*, c.nome as executor_nome
            FROM lubrificacao_registros lr
            LEFT JOIN colaboradores c ON c.id = lr.executor_id
            WHERE lr.plano_id=? AND lr.equipamento_id=?
            ORDER BY lr.data_execucao DESC, lr.id DESC LIMIT 1
        """, (row['plano_id'], row['equipamento_id']), one=True)
        row['ultimo'] = ultimo
        row['status'], row['proxima_date'], row['dias'] = _status_por_ultimo(
            ultimo, row['intervalo_dias']
        )
        itens.append(row)

    _prio = {'atrasada': 0, 'proxima': 1, 'ok': 2, 'sem_data': 3}

    def _sort_key(r):
        p = _prio.get(r['status'], 3)
        d = r['dias'] if r['dias'] is not None else 9999
        return (p, -d if r['status'] == 'atrasada' else d)

    itens.sort(key=_sort_key)
    hoje = datetime.now().date().isoformat()
    return render_template('lubrificacao/lista.html',
                           itens=itens,
                           hoje=hoje, obs_padrao=OBS_PADRAO,
                           executor_id_atual=executor_id_atual,
                           executor_nome_atual=executor_nome_atual)


@lubrificacao_bp.route('/registrar-todos', methods=['POST'])
@role_required('admin')
def registrar_todos():
    data_exec   = request.form.get('data_execucao', '').strip()
    executor_id = request.form.get('executor_id') or None
    if executor_id:
        executor_id = int(executor_id)
    observacao = request.form.get('observacao', '').strip() or OBS_PADRAO

    if not data_exec:
        flash('Informe a data de execucao.', 'danger')
        return redirect(url_for('lubrificacao.lista'))
    if not executor_id:
        flash('Selecione o executor.', 'danger')
        return redirect(url_for('lubrificacao.lista'))

    pares = _carregar_equipamentos()
    for row in pares:
        execute("""
            INSERT INTO lubrificacao_registros
                (plano_id, equipamento_id, data_execucao, executor_id, observacao, criado_em, criado_por)
            VALUES (?,?,?,?,?,?,?)
        """, (row['plano_id'], row['equipamento_id'], data_exec,
              executor_id, observacao, now(), session['user_id']))
    log_audit('lubrificacao_registros', 0, 'registrar_todos', usuario_id=session.get('user_id'))
    flash(f'{len(pares)} equipamento(s) registrado(s) com sucesso.', 'success')
    return redirect(url_for('lubrificacao.lista'))


@lubrificacao_bp.route('/<int:pid>/registrar', methods=['POST'])
@role_required('admin')
def registrar(pid):
    plano = query("SELECT * FROM planos_preventivos WHERE id=?", (pid,), one=True)
    if not plano:
        flash('Plano nao encontrado.', 'danger')
        return redirect(url_for('lubrificacao.lista'))

    eq_id       = request.form.get('equipamento_id', type=int) or plano['equipamento_id']
    data_exec   = request.form.get('data_execucao', '').strip()
    executor_id = request.form.get('executor_id') or None
    if executor_id:
        executor_id = int(executor_id)
    observacao  = request.form.get('observacao', '').strip() or OBS_PADRAO

    if not data_exec or not executor_id:
        flash('Preencha a data e o executor.', 'danger')
        return redirect(url_for('lubrificacao.lista'))

    execute("""
        INSERT INTO lubrificacao_registros
            (plano_id, equipamento_id, data_execucao, executor_id, observacao, criado_em, criado_por)
        VALUES (?,?,?,?,?,?,?)
    """, (pid, eq_id, data_exec, executor_id, observacao, now(), session['user_id']))
    log_audit('lubrificacao_registros', pid, 'registrar', usuario_id=session.get('user_id'))
    flash('Lubrificacao registrada com sucesso.', 'success')
    return redirect(url_for('lubrificacao.lista'))
