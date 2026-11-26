"""Módulo de Postergação de Manutenções Preventivas"""
from datetime import datetime
from flask import Blueprint, render_template, redirect, url_for, flash, request
from modules.db import query, execute, now
from modules.auth import role_required, get_current_user

postergacao_bp = Blueprint('postergacao', __name__)


@postergacao_bp.route('/solicitar/<int:plano_id>', methods=['GET', 'POST'])
@role_required('lider', 'admin', 'sgq')
def solicitar(plano_id):
    user = get_current_user()
    plano = query("""
        SELECT pp.*, e.codigo, e.nome as eq_nome, e.setor_id,
               s.nome as setor_nome
        FROM planos_preventivos pp
        JOIN equipamentos e ON e.id=pp.equipamento_id
        LEFT JOIN setores s ON s.id=e.setor_id
        WHERE pp.id=?
    """, (plano_id,), one=True)

    if not plano:
        flash('Plano não encontrado.', 'danger')
        return redirect(url_for('lider.painel'))

    mes_ref = plano['proxima_execucao_data'][:7] if plano['proxima_execucao_data'] else datetime.now().strftime('%Y-%m')

    existente = query("""
        SELECT * FROM postergacoes
        WHERE plano_id=? AND mes_referencia=? AND status IN ('pendente','aprovada')
    """, (plano_id, mes_ref), one=True)

    if existente:
        if existente['status'] == 'pendente':
            flash('Já existe uma solicitação pendente de avaliação para este plano neste mês.', 'warning')
        else:
            flash(f'Este plano já possui postergação aprovada (novo prazo: {existente["novo_prazo"]}).', 'warning')
        return redirect(url_for('lider.painel'))

    # Histórico de corretivas do equipamento (últimas 10)
    historico_corretivas = query("""
        SELECT os.numero, os.data_abertura, os.descricao, os.descricao_execucao,
               c.nome as executor_nome, os.status
        FROM ordens_servico os
        LEFT JOIN colaboradores c ON c.id=os.executor_id
        WHERE os.equipamento_id=? AND os.tipo='corretiva'
        ORDER BY os.data_abertura DESC
        LIMIT 10
    """, (plano['equipamento_id'],))

    if request.method == 'POST':
        motivo = request.form.get('motivo', '').strip()
        risco_nivel = request.form.get('risco_nivel', '').strip()
        risco_analise = request.form.get('risco_analise', '').strip()
        if not motivo or not risco_nivel or not risco_analise:
            flash('Preencha o motivo, o nível de risco e a análise de risco.', 'danger')
        else:
            execute("""
                INSERT INTO postergacoes
                  (plano_id, solicitante_id, motivo, mes_referencia, status,
                   risco_nivel, risco_analise, criado_em)
                VALUES (?, ?, ?, ?, 'pendente', ?, ?, ?)
            """, (plano_id, user['id'], motivo, mes_ref,
                  risco_nivel, risco_analise, now()))
            flash('Solicitação de postergação enviada à direção com sucesso!', 'success')
            return redirect(url_for('lider.painel'))

    return render_template('postergacao/solicitar.html',
                           plano=plano, mes_ref=mes_ref,
                           historico_corretivas=historico_corretivas)


@postergacao_bp.route('/')
@role_required('admin', 'sgq', 'gerente')
def lista():
    pendentes = query("""
        SELECT pg.*, pp.nome as plano_nome, e.codigo as eq_codigo, e.nome as eq_nome,
               u.nome as solicitante_nome, s.nome as setor_nome
        FROM postergacoes pg
        JOIN planos_preventivos pp ON pp.id=pg.plano_id
        JOIN equipamentos e ON e.id=pp.equipamento_id
        JOIN usuarios u ON u.id=pg.solicitante_id
        LEFT JOIN setores s ON s.id=e.setor_id
        WHERE pg.status='pendente'
        ORDER BY pg.criado_em
    """)

    historico = query("""
        SELECT pg.*, pp.nome as plano_nome, e.codigo as eq_codigo, e.nome as eq_nome,
               u.nome as solicitante_nome, ua.nome as aprovador_nome
        FROM postergacoes pg
        JOIN planos_preventivos pp ON pp.id=pg.plano_id
        JOIN equipamentos e ON e.id=pp.equipamento_id
        JOIN usuarios u ON u.id=pg.solicitante_id
        LEFT JOIN usuarios ua ON ua.id=pg.aprovador_id
        WHERE pg.status IN ('aprovada','rejeitada')
        ORDER BY pg.data_aprovacao DESC
        LIMIT 50
    """)

    return render_template('postergacao/lista.html', pendentes=pendentes, historico=historico)


@postergacao_bp.route('/<int:pid>/avaliar', methods=['POST'])
@role_required('admin', 'sgq', 'gerente')
def avaliar(pid):
    user = get_current_user()
    acao       = request.form.get('acao', '').strip()
    novo_prazo = request.form.get('novo_prazo', '').strip()
    obs        = request.form.get('obs_aprovador', '').strip()
    escopo     = request.form.get('escopo', 'unica').strip()  # 'unica' | 'todas'

    postergacao = query("SELECT * FROM postergacoes WHERE id=?", (pid,), one=True)
    if not postergacao or postergacao['status'] != 'pendente':
        flash('Solicitação não encontrada ou já avaliada.', 'danger')
        return redirect(url_for('postergacao.lista'))

    if not obs:
        flash('A observação é obrigatória para qualquer decisão sobre a postergação.', 'danger')
        return redirect(url_for('postergacao.lista'))

    if acao == 'aprovar':
        if not novo_prazo:
            flash('Informe o novo prazo para aprovar a postergação.', 'danger')
            return redirect(url_for('postergacao.lista'))

        plano = query(
            "SELECT proxima_execucao_data, intervalo_dias FROM planos_preventivos WHERE id=?",
            (postergacao['plano_id'],), one=True
        )
        proxima_original = plano['proxima_execucao_data'] if plano else None

        execute("""
            UPDATE postergacoes
            SET status='aprovada', novo_prazo=?, aprovador_id=?, data_aprovacao=?,
                obs_aprovador=?, escopo=?, proxima_data_original=?
            WHERE id=?
        """, (novo_prazo, user['id'], now(), obs, escopo, proxima_original, pid))

        execute(
            "UPDATE planos_preventivos SET proxima_execucao_data=?, atualizado_em=? WHERE id=?",
            (novo_prazo, now(), postergacao['plano_id'])
        )

        label = 'somente esta ocorrência' if escopo == 'unica' else 'esta e todas as seguintes'
        flash(f'Postergação aprovada ({label}). Novo prazo: {novo_prazo}.', 'success')

    elif acao == 'rejeitar':
        execute("""
            UPDATE postergacoes
            SET status='rejeitada', aprovador_id=?, data_aprovacao=?, obs_aprovador=?
            WHERE id=?
        """, (user['id'], now(), obs, pid))
        flash('Solicitação de postergação rejeitada.', 'info')
    else:
        flash('Ação inválida.', 'danger')

    return redirect(url_for('postergacao.lista'))
