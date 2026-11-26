"""Módulo Peças de Reposição — cadastro e controle de estoque (M:M com equipamentos)"""
from flask import Blueprint, render_template, request, redirect, url_for, flash, session
from modules.db import query, execute, now, log_audit
from modules.auth import login_required, role_required

pecas_bp = Blueprint('pecas', __name__)


def _pecas_query(eq_id=None):
    """Retorna lista de peças com equipamentos vinculados via GROUP_CONCAT."""
    sql = """
        SELECT p.*,
               GROUP_CONCAT(e.codigo || ' – ' || e.nome, ' | ') as equip_nomes,
               COUNT(pe.equipamento_id) as qtd_eq
        FROM pecas p
        LEFT JOIN pecas_equipamentos pe ON pe.peca_id = p.id
        LEFT JOIN equipamentos e ON e.id = pe.equipamento_id
        WHERE p.ativo = 1
    """
    args = []
    if eq_id:
        sql += " AND p.id IN (SELECT peca_id FROM pecas_equipamentos WHERE equipamento_id=?)"
        args.append(eq_id)
    sql += " GROUP BY p.id ORDER BY p.nome"
    return query(sql, args)


@pecas_bp.route('/')
@login_required
def lista():
    eq_id = request.args.get('eq_id', '', type=str)
    eq = None
    if eq_id:
        eq = query("""
            SELECT e.*, s.nome as setor_nome FROM equipamentos e
            LEFT JOIN setores s ON s.id=e.setor_id WHERE e.id=?
        """, (eq_id,), one=True)

    pecas = _pecas_query(eq_id or None)
    alertas = [p for p in pecas if p['estoque_minimo'] and p['estoque_atual'] <= p['estoque_minimo']]
    equipamentos = query("SELECT id, codigo, nome FROM equipamentos WHERE status='ativo' ORDER BY codigo")

    return render_template('pecas/lista.html',
                           pecas=pecas, eq=eq, eq_id=eq_id,
                           alertas=alertas, equipamentos=equipamentos)


@pecas_bp.route('/nova', methods=['POST'])
@role_required('admin', 'manutencao', 'sgq')
def nova():
    nome = request.form.get('nome', '').strip()
    if not nome:
        flash('Nome é obrigatório.', 'danger')
        return redirect(request.referrer or url_for('pecas.lista'))

    codigo_ref = request.form.get('codigo_ref', '').strip() or None
    unidade = request.form.get('unidade', 'un').strip() or 'un'
    observacoes = request.form.get('observacoes', '').strip() or None
    eq_ids = request.form.getlist('equipamento_ids[]')

    try:
        estoque_ini = float(request.form.get('estoque_inicial', 0) or 0)
        estoque_min = float(request.form.get('estoque_minimo', 0) or 0)
    except ValueError:
        estoque_ini = 0.0
        estoque_min = 0.0

    pid = execute(
        """INSERT INTO pecas (nome, codigo_ref, unidade, estoque_atual, estoque_minimo,
           observacoes, ativo, criado_em, criado_por)
           VALUES (?,?,?,?,?,?,1,?,?)""",
        (nome, codigo_ref, unidade, estoque_ini, estoque_min,
         observacoes, now(), session.get('user_id'))
    )

    for eq_id in eq_ids:
        if eq_id:
            execute("INSERT OR IGNORE INTO pecas_equipamentos (peca_id, equipamento_id) VALUES (?,?)",
                    (pid, int(eq_id)))

    if estoque_ini > 0:
        execute(
            """INSERT INTO pecas_movimentacoes
               (peca_id, tipo, quantidade, saldo_anterior, saldo_novo, motivo, usuario_id, criado_em)
               VALUES (?,?,?,?,?,?,?,?)""",
            (pid, 'entrada', estoque_ini, 0, estoque_ini,
             'Estoque inicial no cadastro', session.get('user_id'), now())
        )

    log_audit('pecas', pid, 'insert', usuario_id=session.get('user_id'))
    flash(f'Peça "{nome}" cadastrada com sucesso.', 'success')
    redirect_eq = eq_ids[0] if eq_ids else ''
    return redirect(url_for('pecas.lista', eq_id=redirect_eq))


@pecas_bp.route('/<int:pid>/movimentar', methods=['POST'])
@role_required('admin', 'manutencao', 'sgq')
def movimentar(pid):
    peca = query("SELECT * FROM pecas WHERE id=?", (pid,), one=True)
    if not peca:
        flash('Peça não encontrada.', 'danger')
        return redirect(url_for('pecas.lista'))

    tipo = request.form.get('tipo', 'ajuste')
    motivo = request.form.get('motivo', '').strip() or None
    redirect_eq = request.form.get('redirect_eq_id', '')

    try:
        quantidade = float(request.form.get('quantidade', 0) or 0)
    except ValueError:
        flash('Quantidade inválida.', 'danger')
        return redirect(url_for('pecas.lista', eq_id=redirect_eq))

    saldo_ant = peca['estoque_atual'] or 0
    if tipo == 'entrada':
        saldo_novo = saldo_ant + quantidade
    elif tipo == 'saida':
        saldo_novo = saldo_ant - quantidade
    else:
        saldo_novo = quantidade  # ajuste = valor absoluto

    execute("UPDATE pecas SET estoque_atual=? WHERE id=?", (saldo_novo, pid))
    execute(
        """INSERT INTO pecas_movimentacoes
           (peca_id, tipo, quantidade, saldo_anterior, saldo_novo, motivo, usuario_id, criado_em)
           VALUES (?,?,?,?,?,?,?,?)""",
        (pid, tipo, quantidade, saldo_ant, saldo_novo, motivo, session.get('user_id'), now())
    )
    log_audit('pecas', pid, f'mov_{tipo}', usuario_id=session.get('user_id'))

    unidade = peca['unidade'] or ''
    flash(f'Estoque atualizado: {saldo_ant} → {saldo_novo} {unidade}.', 'success')
    return redirect(url_for('pecas.lista', eq_id=redirect_eq))


@pecas_bp.route('/<int:pid>/editar', methods=['GET', 'POST'])
@role_required('admin', 'manutencao', 'sgq')
def editar(pid):
    peca = query("SELECT * FROM pecas WHERE id=?", (pid,), one=True)
    if not peca:
        flash('Peça não encontrada.', 'danger')
        return redirect(url_for('pecas.lista'))

    if request.method == 'POST':
        nome = request.form.get('nome', '').strip()
        if not nome:
            flash('Nome é obrigatório.', 'danger')
            return redirect(request.url)
        try:
            estoque_min = float(request.form.get('estoque_minimo', 0) or 0)
        except ValueError:
            estoque_min = 0.0

        execute(
            """UPDATE pecas SET nome=?, codigo_ref=?, unidade=?,
               estoque_minimo=?, observacoes=? WHERE id=?""",
            (nome,
             request.form.get('codigo_ref', '').strip() or None,
             request.form.get('unidade', 'un').strip() or 'un',
             estoque_min,
             request.form.get('observacoes', '').strip() or None,
             pid)
        )

        # Atualizar vínculos com equipamentos
        eq_ids = request.form.getlist('equipamento_ids[]')
        execute("DELETE FROM pecas_equipamentos WHERE peca_id=?", (pid,))
        for eq_id in eq_ids:
            if eq_id:
                execute("INSERT OR IGNORE INTO pecas_equipamentos (peca_id, equipamento_id) VALUES (?,?)",
                        (pid, int(eq_id)))

        log_audit('pecas', pid, 'update', usuario_id=session.get('user_id'))
        flash('Peça atualizada.', 'success')
        redirect_eq = eq_ids[0] if eq_ids else ''
        return redirect(url_for('pecas.lista', eq_id=redirect_eq))

    # Equipamentos atualmente vinculados
    eq_vinculados = [r['equipamento_id'] for r in
                     query("SELECT equipamento_id FROM pecas_equipamentos WHERE peca_id=?", (pid,))]
    equipamentos = query("SELECT id, codigo, nome FROM equipamentos WHERE status='ativo' ORDER BY codigo")
    movimentacoes = query("""
        SELECT m.*, u.nome as usuario_nome
        FROM pecas_movimentacoes m
        LEFT JOIN usuarios u ON u.id=m.usuario_id
        WHERE m.peca_id=?
        ORDER BY m.criado_em DESC LIMIT 30
    """, (pid,))
    return render_template('pecas/editar.html', peca=peca,
                           eq_vinculados=eq_vinculados, equipamentos=equipamentos,
                           movimentacoes=movimentacoes)


@pecas_bp.route('/<int:pid>/desativar', methods=['POST'])
@role_required('admin', 'manutencao', 'sgq')
def desativar(pid):
    peca = query("SELECT * FROM pecas WHERE id=?", (pid,), one=True)
    if not peca:
        flash('Peça não encontrada.', 'danger')
        return redirect(url_for('pecas.lista'))
    redirect_eq = request.form.get('redirect_eq_id', '')
    execute("UPDATE pecas SET ativo=0 WHERE id=?", (pid,))
    log_audit('pecas', pid, 'desativar', usuario_id=session.get('user_id'))
    flash('Peça desativada.', 'info')
    return redirect(url_for('pecas.lista', eq_id=redirect_eq))
