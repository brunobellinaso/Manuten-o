"""Módulo Manutenções Rauber — listagem e registro de OK/NOK por equipamento."""
from datetime import datetime, timedelta
from flask import Blueprint, render_template, request, redirect, url_for, flash, session
from modules.db import query, execute, now, log_audit
from modules.auth import role_required

rauber_bp = Blueprint('rauber', __name__)

_PRAZO_PROXIMO = 30  # dias antes da data para mostrar como "Próxima"


def _status_por_ultimo(ultimo, intervalo_dias):
    """Calcula status com base no último registro individual do equipamento."""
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


@rauber_bp.route('/')
@role_required('admin')
def lista():
    # 1. Equipamentos primários dos planos Rauber
    primarios = query("""
        SELECT pp.id as plano_id, pp.nome as plano_nome,
               pp.intervalo_dias, pp.intervalo_horas, pp.tipo_gatilho,
               e.id as equipamento_id, e.codigo, e.nome as eq_nome,
               e.fabrica, s.nome as setor_nome
        FROM planos_preventivos pp
        JOIN equipamentos e ON e.id = pp.equipamento_id
        LEFT JOIN setores s ON s.id = e.setor_id
        WHERE pp.ativo = 1
          AND pp.nome LIKE '%auber%'
          AND e.status = 'ativo'
    """)

    # 2. Equipamentos secundários via planos_equipamentos
    secundarios = query("""
        SELECT pp.id as plano_id, pp.nome as plano_nome,
               pp.intervalo_dias, pp.intervalo_horas, pp.tipo_gatilho,
               e.id as equipamento_id, e.codigo, e.nome as eq_nome,
               e.fabrica, s.nome as setor_nome
        FROM planos_preventivos pp
        JOIN planos_equipamentos pe ON pe.plano_id = pp.id
        JOIN equipamentos e ON e.id = pe.equipamento_id
        LEFT JOIN setores s ON s.id = e.setor_id
        WHERE pp.ativo = 1
          AND pp.nome LIKE '%auber%'
          AND e.status = 'ativo'
          AND pe.equipamento_id != pp.equipamento_id
    """)

    # Combinar evitando duplicatas (chave: plano_id + equipamento_id)
    seen = set()
    todos = []
    for row in list(primarios) + list(secundarios):
        key = (row['plano_id'], row['equipamento_id'])
        if key not in seen:
            seen.add(key)
            todos.append(dict(row))

    # ordem provisória por codigo; reordenação final é feita após calcular status


    # 3. Pré-carregar checklists de todos os planos únicos de uma vez
    plano_ids_unicos = list({r['plano_id'] for r in todos})
    checklist_map = {}
    if plano_ids_unicos:
        ph = ','.join('?' * len(plano_ids_unicos))
        itens = query(
            f"SELECT plano_id, item FROM plano_checklist WHERE plano_id IN ({ph}) ORDER BY ordem",
            plano_ids_unicos
        )
        for item in itens:
            checklist_map.setdefault(item['plano_id'], []).append(item['item'])

    # 4. Para cada linha, buscar último registro DESTE equipamento neste plano
    planos = []
    for row in todos:
        row['checklist'] = checklist_map.get(row['plano_id'], [])
        ultimo = query(
            """SELECT * FROM rauber_registros
               WHERE plano_id=? AND equipamento_id=?
               ORDER BY data_execucao DESC, id DESC LIMIT 1""",
            (row['plano_id'], row['equipamento_id']), one=True
        )
        row['ultimo'] = ultimo
        row['status'], row['proxima_date'], row['dias'] = _status_por_ultimo(
            ultimo, row['intervalo_dias']
        )
        planos.append(row)

    # Ordenar: atrasadas primeiro (mais atrasada no topo), depois próximas,
    # depois ok, depois sem data — dentro de cada grupo por dias crescentes.
    _prio = {'atrasada': 0, 'proxima': 1, 'ok': 2, 'sem_data': 3}

    def _sort_key(r):
        p = _prio.get(r['status'], 3)
        d = r['dias'] if r['dias'] is not None else 9999
        # atrasadas: mais dias de atraso = topo → inverter sinal
        return (p, -d if r['status'] == 'atrasada' else d)

    planos.sort(key=_sort_key)

    hoje = datetime.now().date().isoformat()
    return render_template('rauber/lista.html', planos=planos, hoje=hoje)


@rauber_bp.route('/<int:pid>/registrar', methods=['POST'])
@role_required('admin')
def registrar(pid):
    plano = query("SELECT * FROM planos_preventivos WHERE id=?", (pid,), one=True)
    if not plano:
        flash('Plano não encontrado.', 'danger')
        return redirect(url_for('rauber.lista'))

    # equipamento_id vem do form (pode ser primário ou secundário)
    eq_id      = request.form.get('equipamento_id', type=int) or plano['equipamento_id']
    data_exec  = request.form.get('data_execucao', '').strip()
    resultado  = request.form.get('resultado', '').strip()
    observacao = request.form.get('observacao', '').strip() or None

    if not data_exec or resultado not in ('OK', 'NOK'):
        flash('Preencha a data e o resultado (OK/NOK).', 'danger')
        return redirect(url_for('rauber.lista'))

    if resultado == 'NOK' and not observacao:
        flash('A observação é obrigatória quando o resultado for NOK.', 'danger')
        return redirect(url_for('rauber.lista'))

    execute(
        """INSERT INTO rauber_registros
               (plano_id, equipamento_id, data_execucao, resultado, observacao, criado_em, criado_por)
           VALUES (?,?,?,?,?,?,?)""",
        (pid, eq_id, data_exec, resultado, observacao, now(), session['user_id'])
    )

    # Não atualiza as datas do plano compartilhado — o status é calculado
    # individualmente por equipamento via rauber_registros.

    log_audit('rauber_registros', pid, 'insert', usuario_id=session.get('user_id'))
    flash('Registro salvo com sucesso.', 'success')
    return redirect(url_for('rauber.lista'))
