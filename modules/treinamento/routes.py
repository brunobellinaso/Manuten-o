"""Módulo PDCA de Treinamento — Matriz de Versatilidade"""
from datetime import datetime
from flask import Blueprint, render_template, redirect, url_for, flash, request, session, jsonify
from modules.db import query, execute, now, log_audit
from modules.auth import login_required, role_required, get_current_user, get_user_filtro

treinamento_bp = Blueprint('treinamento', __name__)


def _scope_matriz():
    """Retorna (filtro_col_sql, args_col, filtro_eq_sql, args_eq) para o escopo do usuário.
    Admin/SGQ → cláusulas vazias.
    Líder → equipamentos dos seus setores + todos os executores/treinados nesses equipamentos."""
    filtro = get_user_filtro()
    if not filtro:
        return '', [], '', []

    col_id    = filtro.get('colaborador_id')
    setor_ids = filtro.get('setor_ids') or []

    if not setor_ids:
        return ' AND 1=0', [], ' AND 1=0', []

    ph = ','.join('?' * len(setor_ids))
    sids = list(setor_ids)

    # Equipamentos: apenas os dos setores do líder
    f_eq = f' AND e.setor_id IN ({ph})'
    a_eq = sids

    # Colaboradores: o próprio líder + qualquer executor designado em plano
    # desses setores + qualquer um com PDCA nesses equipamentos
    eq_sub = f'SELECT id FROM equipamentos WHERE setor_id IN ({ph}) AND status=\'ativo\''

    partes = []
    a_col  = []

    if col_id:
        partes.append('c.id = ?')
        a_col.append(col_id)

    partes.append(f"""EXISTS (
            SELECT 1 FROM plano_executores pe2
            JOIN planos_preventivos pp2 ON pp2.id = pe2.plano_id
            WHERE pe2.colaborador_id = c.id
              AND pp2.ativo = 1
              AND pp2.equipamento_id IN ({eq_sub})
        )""")
    a_col += sids  # para o eq_sub dentro do EXISTS de plano_executores

    partes.append(f"""EXISTS (
            SELECT 1 FROM pdca_treinados pt2
            JOIN pdca_equipamentos peq2 ON peq2.pdca_id = pt2.pdca_id
            WHERE pt2.colaborador_id = c.id
              AND peq2.equipamento_id IN ({eq_sub})
        )""")
    a_col += sids  # para o eq_sub dentro do EXISTS de pdca_treinados

    f_col = ' AND (' + ' OR '.join(partes) + ')'

    return f_col, a_col, f_eq, a_eq


def _proximo_numero():
    ano = datetime.now().strftime('%y')
    ultimo = query(
        "SELECT numero FROM pdca_treinamento WHERE numero LIKE ? ORDER BY id DESC LIMIT 1",
        (f'%-{ano}',), one=True
    )
    if ultimo:
        seq = int(ultimo['numero'].split('-')[0]) + 1
    else:
        seq = 1
    return f"{seq:04d}-{ano}"


def _is_treinado(colaborador_id, equipamento_id):
    """Retorna True se o colaborador tem ao menos um PDCA cobrindo esse equipamento."""
    r = query("""
        SELECT 1 FROM pdca_treinados pt
        JOIN pdca_equipamentos pe ON pe.pdca_id=pt.pdca_id
        WHERE pt.colaborador_id=? AND pe.equipamento_id=?
        LIMIT 1
    """, (colaborador_id, equipamento_id), one=True)
    return bool(r)


@treinamento_bp.route('/')
@login_required
def lista():
    pdcas = query("""
        SELECT p.*, c.nome as instrutor_nome,
               COUNT(DISTINCT pt.colaborador_id) as num_treinados,
               COUNT(DISTINCT pe.equipamento_id) as num_equipamentos
        FROM pdca_treinamento p
        JOIN colaboradores c ON c.id=p.instrutor_id
        LEFT JOIN pdca_treinados pt ON pt.pdca_id=p.id
        LEFT JOIN pdca_equipamentos pe ON pe.pdca_id=p.id
        GROUP BY p.id
        ORDER BY p.data_treinamento DESC, p.id DESC
    """)
    return render_template('treinamento/lista.html', pdcas=pdcas)


@treinamento_bp.route('/matriz')
@login_required
def matriz():
    from collections import defaultdict

    f_col, a_col, f_eq, a_eq = _scope_matriz()

    # Inclui colaboradores com PDCA OU designados como executores em algum plano
    colaboradores = query(f"""
        SELECT DISTINCT c.id, c.nome, c.cargo
        FROM colaboradores c
        WHERE c.ativo=1
          AND (
            EXISTS (SELECT 1 FROM pdca_treinados pt WHERE pt.colaborador_id=c.id)
            OR EXISTS (SELECT 1 FROM plano_executores pe WHERE pe.colaborador_id=c.id)
          ){f_col}
        ORDER BY c.nome
    """, a_col)

    equipamentos = query(f"""
        SELECT DISTINCT e.id, e.codigo, e.nome, s.nome as setor_nome
        FROM equipamentos e
        LEFT JOIN setores s ON s.id=e.setor_id
        WHERE e.status='ativo'
          AND EXISTS (SELECT 1 FROM planos_preventivos pp WHERE pp.equipamento_id=e.id AND pp.ativo=1)
          {f_eq}
        ORDER BY e.codigo
    """, a_eq)

    celulas = query("""
        SELECT pt.colaborador_id, pe.equipamento_id,
               p.numero as pdca_numero, p.id as pdca_id, pt.assinou
        FROM pdca_treinados pt
        JOIN pdca_treinamento p ON p.id=pt.pdca_id
        JOIN pdca_equipamentos pe ON pe.pdca_id=p.id
    """)

    mapa = {}
    for c in celulas:
        key = (c['colaborador_id'], c['equipamento_id'])
        if key not in mapa:
            mapa[key] = []
        mapa[key].append({'numero': c['pdca_numero'], 'pdca_id': c['pdca_id'], 'assinou': bool(c['assinou'])})

    # Mapa de executores: (colaborador_id, equipamento_id) via plano_executores
    exec_rows = query("""
        SELECT DISTINCT pe.colaborador_id, pp.equipamento_id
        FROM plano_executores pe
        JOIN planos_preventivos pp ON pp.id=pe.plano_id
        WHERE pp.ativo=1
    """)
    executor_set = frozenset((r['colaborador_id'], r['equipamento_id']) for r in exec_rows)
    col_is_executor = frozenset(cid for (cid, _) in executor_set)

    # Stats por equipamento: total de executores e quantos têm PDCA assinado
    execs_per_eq = defaultdict(set)
    for (cid, eid) in executor_set:
        execs_per_eq[eid].add(cid)

    eq_stats = {}
    for eq in equipamentos:
        eid = eq['id']
        execs = execs_per_eq.get(eid, set())
        total = len(execs)
        trained = sum(1 for cid in execs
                      if any(p['assinou'] for p in mapa.get((cid, eid), [])))
        eq_stats[eid] = {'total': total, 'trained': trained}

    # KPIs globais para validação
    total_exec_pairs = len(executor_set)
    trained_exec_pairs = sum(
        1 for (cid, eid) in executor_set
        if any(p['assinou'] for p in mapa.get((cid, eid), []))
    )

    return render_template('treinamento/matriz.html',
                           colaboradores=colaboradores,
                           equipamentos=equipamentos,
                           mapa=mapa,
                           executor_set=executor_set,
                           col_is_executor=col_is_executor,
                           eq_stats=eq_stats,
                           total_exec_pairs=total_exec_pairs,
                           trained_exec_pairs=trained_exec_pairs,
                           n_executors=len(col_is_executor))


@treinamento_bp.route('/novo', methods=['GET', 'POST'])
@role_required('lider', 'admin', 'sgq')
def novo():
    colaboradores = query("SELECT id, nome, cargo FROM colaboradores WHERE ativo=1 ORDER BY nome")
    equipamentos = query("""
        SELECT e.id, e.codigo, e.nome, s.nome as setor_nome
        FROM equipamentos e
        LEFT JOIN setores s ON s.id=e.setor_id
        WHERE e.status='ativo'
        ORDER BY e.codigo
    """)

    if request.method == 'POST':
        instrutor_id = request.form.get('instrutor_id', '').strip()
        data_treinamento = request.form.get('data_treinamento', '').strip()
        observacoes = request.form.get('observacoes', '').strip()
        carga_horaria = request.form.get('carga_horaria', '').strip()
        revisao_doc = request.form.get('revisao_doc', '').strip()
        treinados_ids = request.form.getlist('treinados[]')
        equipamentos_ids = request.form.getlist('equipamentos[]')

        if not instrutor_id or not data_treinamento or not treinados_ids or not equipamentos_ids:
            flash('Preencha instrutor, data, participantes e equipamentos abordados.', 'danger')
        else:
            numero = _proximo_numero()
            pdca_id = execute("""
                INSERT INTO pdca_treinamento
                  (numero, instrutor_id, data_treinamento, observacoes,
                   carga_horaria, revisao_doc, criado_por, criado_em)
                VALUES (?,?,?,?,?,?,?,?)
            """, (numero, int(instrutor_id), data_treinamento,
                  observacoes or None, carga_horaria or None,
                  revisao_doc or None, session.get('user_id'), now()))

            for cid in treinados_ids:
                execute("INSERT OR IGNORE INTO pdca_treinados (pdca_id, colaborador_id) VALUES (?,?)",
                        (pdca_id, int(cid)))
            for eid in equipamentos_ids:
                execute("INSERT OR IGNORE INTO pdca_equipamentos (pdca_id, equipamento_id) VALUES (?,?)",
                        (pdca_id, int(eid)))

            log_audit('pdca_treinamento', pdca_id, 'insert', usuario_id=session.get('user_id'))
            flash(f'PDCA {numero} registrado com sucesso!', 'success')
            return redirect(url_for('treinamento.detalhe', pdca_id=pdca_id))

    return render_template('treinamento/pdca_form.html',
                           colaboradores=colaboradores,
                           equipamentos=equipamentos,
                           hoje=datetime.now().strftime('%Y-%m-%d'))


@treinamento_bp.route('/<int:pdca_id>')
@login_required
def detalhe(pdca_id):
    pdca = query("""
        SELECT p.*, c.nome as instrutor_nome, c.cargo as instrutor_cargo
        FROM pdca_treinamento p
        JOIN colaboradores c ON c.id=p.instrutor_id
        WHERE p.id=?
    """, (pdca_id,), one=True)
    if not pdca:
        flash('PDCA não encontrado.', 'danger')
        return redirect(url_for('treinamento.lista'))

    treinados = query("""
        SELECT pt.*, c.nome, c.cargo, u.nome as usuario_assinou
        FROM pdca_treinados pt
        JOIN colaboradores c ON c.id=pt.colaborador_id
        LEFT JOIN usuarios u ON u.id=pt.assinado_por_usuario_id
        WHERE pt.pdca_id=?
        ORDER BY c.nome
    """, (pdca_id,))

    equipamentos_pdca = query("""
        SELECT e.id, e.codigo, e.nome, s.nome as setor_nome
        FROM pdca_equipamentos pe
        JOIN equipamentos e ON e.id=pe.equipamento_id
        LEFT JOIN setores s ON s.id=e.setor_id
        WHERE pe.pdca_id=?
        ORDER BY e.codigo
    """, (pdca_id,))

    user = get_current_user()
    col = query("SELECT id FROM colaboradores WHERE usuario_id=?", (user['id'],), one=True)
    minha_assinatura = None
    if col:
        minha_assinatura = query(
            "SELECT * FROM pdca_treinados WHERE pdca_id=? AND colaborador_id=?",
            (pdca_id, col['id']), one=True
        )

    return render_template('treinamento/pdca_detalhe.html',
                           pdca=pdca,
                           treinados=treinados,
                           equipamentos_pdca=equipamentos_pdca,
                           minha_assinatura=minha_assinatura)


@treinamento_bp.route('/<int:pdca_id>/assinar', methods=['POST'])
@login_required
def assinar(pdca_id):
    user = get_current_user()
    col = query("SELECT id FROM colaboradores WHERE usuario_id=?", (user['id'],), one=True)
    if not col:
        flash('Seu usuário não está vinculado a um colaborador.', 'danger')
        return redirect(url_for('treinamento.detalhe', pdca_id=pdca_id))

    registro = query(
        "SELECT * FROM pdca_treinados WHERE pdca_id=? AND colaborador_id=?",
        (pdca_id, col['id']), one=True
    )
    if not registro:
        flash('Você não está listado como participante deste treinamento.', 'danger')
        return redirect(url_for('treinamento.detalhe', pdca_id=pdca_id))
    if registro['assinou']:
        flash('Você já assinou este PDCA.', 'info')
        return redirect(url_for('treinamento.detalhe', pdca_id=pdca_id))

    execute("""
        UPDATE pdca_treinados SET assinou=1, assinado_em=?, assinado_por_usuario_id=?
        WHERE pdca_id=? AND colaborador_id=?
    """, (now(), user['id'], pdca_id, col['id']))
    log_audit('pdca_treinados', registro['id'], 'assinar', usuario_id=user['id'])
    flash('Assinatura digital registrada com sucesso!', 'success')
    return redirect(url_for('treinamento.detalhe', pdca_id=pdca_id))


@treinamento_bp.route('/matriz/imprimir')
@login_required
def matriz_imprimir():
    from collections import defaultdict

    f_col, a_col, f_eq, a_eq = _scope_matriz()

    colaboradores = query(f"""
        SELECT DISTINCT c.id, c.nome, c.cargo
        FROM colaboradores c
        WHERE c.ativo=1
          AND (
            EXISTS (SELECT 1 FROM pdca_treinados pt WHERE pt.colaborador_id=c.id)
            OR EXISTS (SELECT 1 FROM plano_executores pe WHERE pe.colaborador_id=c.id)
          ){f_col}
        ORDER BY c.nome
    """, a_col)

    equipamentos = query(f"""
        SELECT DISTINCT e.id, e.codigo, e.nome, s.nome as setor_nome
        FROM equipamentos e
        LEFT JOIN setores s ON s.id=e.setor_id
        WHERE e.status='ativo'
          AND EXISTS (SELECT 1 FROM planos_preventivos pp WHERE pp.equipamento_id=e.id AND pp.ativo=1)
          {f_eq}
        ORDER BY e.codigo
    """, a_eq)

    celulas = query("""
        SELECT pt.colaborador_id, pe.equipamento_id,
               p.numero as pdca_numero, p.id as pdca_id, pt.assinou
        FROM pdca_treinados pt
        JOIN pdca_treinamento p ON p.id=pt.pdca_id
        JOIN pdca_equipamentos pe ON pe.pdca_id=p.id
    """)

    mapa = {}
    for c in celulas:
        key = (c['colaborador_id'], c['equipamento_id'])
        if key not in mapa:
            mapa[key] = []
        mapa[key].append({'numero': c['pdca_numero'], 'pdca_id': c['pdca_id'], 'assinou': bool(c['assinou'])})

    exec_rows = query("""
        SELECT DISTINCT pe.colaborador_id, pp.equipamento_id
        FROM plano_executores pe
        JOIN planos_preventivos pp ON pp.id=pe.plano_id
        WHERE pp.ativo=1
    """)
    executor_set = frozenset((r['colaborador_id'], r['equipamento_id']) for r in exec_rows)
    col_is_executor = frozenset(cid for (cid, _) in executor_set)

    execs_per_eq = defaultdict(set)
    for (cid, eid) in executor_set:
        execs_per_eq[eid].add(cid)

    eq_stats = {}
    for eq in equipamentos:
        eid = eq['id']
        execs = execs_per_eq.get(eid, set())
        total = len(execs)
        trained = sum(1 for cid in execs
                      if any(p['assinou'] for p in mapa.get((cid, eid), [])))
        eq_stats[eid] = {'total': total, 'trained': trained}

    return render_template('treinamento/matriz_print.html',
                           colaboradores=colaboradores,
                           equipamentos=equipamentos,
                           mapa=mapa,
                           executor_set=executor_set,
                           col_is_executor=col_is_executor,
                           eq_stats=eq_stats)


@treinamento_bp.route('/check')
@login_required
def check_treinamento():
    """JSON: verifica se colaborador tem PDCA para equipamento."""
    col_id = request.args.get('col', type=int)
    eq_id  = request.args.get('eq', type=int)
    if not col_id or not eq_id:
        return jsonify({'treinado': False})
    r = _is_treinado(col_id, eq_id)
    return jsonify({'treinado': r})


@treinamento_bp.route('/<int:pdca_id>/imprimir')
@login_required
def imprimir(pdca_id):
    pdca = query("""
        SELECT p.*, c.nome as instrutor_nome, c.cargo as instrutor_cargo
        FROM pdca_treinamento p
        JOIN colaboradores c ON c.id=p.instrutor_id
        WHERE p.id=?
    """, (pdca_id,), one=True)
    if not pdca:
        flash('PDCA não encontrado.', 'danger')
        return redirect(url_for('treinamento.lista'))

    treinados = query("""
        SELECT pt.*, c.nome, c.cargo
        FROM pdca_treinados pt
        JOIN colaboradores c ON c.id=pt.colaborador_id
        WHERE pt.pdca_id=?
        ORDER BY c.nome
    """, (pdca_id,))

    equipamentos_pdca = query("""
        SELECT e.id, e.codigo, e.nome, s.nome as setor_nome
        FROM pdca_equipamentos pe
        JOIN equipamentos e ON e.id=pe.equipamento_id
        LEFT JOIN setores s ON s.id=e.setor_id
        WHERE pe.pdca_id=?
        ORDER BY e.codigo
    """, (pdca_id,))

    return render_template('treinamento/pdca_print.html',
                           pdca=pdca,
                           treinados=treinados,
                           equipamentos_pdca=equipamentos_pdca)
