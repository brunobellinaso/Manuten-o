"""Módulo Vazão de Gás — medição de fluxo em aparelhos de solda"""
from flask import Blueprint, render_template, request, redirect, url_for, flash, session
from modules.db import query, execute, now
from modules.auth import login_required

vazao_gas_bp = Blueprint('vazao_gas', __name__)

ACOES = {
    1: 'Troca de tocha',
    2: 'Reaperto tocha',
    3: 'Vazamento interno no aparelho',
    4: 'Mangueira do cabeçote',
    5: 'Vazamento externo de mangueira',
    6: 'Manutenção',
    7: 'Fora de uso',
    8: 'Outro (texto livre)',
}

REF_MIN = 10
REF_MAX = 15


def _eq_solda(eid):
    return query("""
        SELECT e.*, s.nome as setor_nome
        FROM equipamentos e LEFT JOIN setores s ON s.id=e.setor_id
        WHERE e.id=? AND e.controla_vazao_gas=1
    """, (eid,), one=True)


@vazao_gas_bp.route('/')
@login_required
def painel():
    """Painel geral — última leitura por equipamento de solda."""
    equipamentos = query("""
        SELECT e.*, s.nome as setor_nome,
               (SELECT vg.id FROM vazao_gas_leituras vg WHERE vg.equipamento_id=e.id ORDER BY vg.data DESC, vg.criado_em DESC LIMIT 1) as ultima_id,
               (SELECT vg.data FROM vazao_gas_leituras vg WHERE vg.equipamento_id=e.id ORDER BY vg.data DESC, vg.criado_em DESC LIMIT 1) as ultima_data,
               (SELECT vg.valor_manometro FROM vazao_gas_leituras vg WHERE vg.equipamento_id=e.id ORDER BY vg.data DESC, vg.criado_em DESC LIMIT 1) as ultimo_m,
               (SELECT vg.valor_tocha FROM vazao_gas_leituras vg WHERE vg.equipamento_id=e.id ORDER BY vg.data DESC, vg.criado_em DESC LIMIT 1) as ultimo_t
        FROM equipamentos e
        LEFT JOIN setores s ON s.id=e.setor_id
        WHERE e.controla_vazao_gas=1 AND e.status='ativo'
        ORDER BY s.nome, COALESCE(e.local_setor,''), e.codigo
    """)
    return render_template('vazao_gas/painel.html',
                           equipamentos=equipamentos,
                           ref_min=REF_MIN, ref_max=REF_MAX, acoes=ACOES)


@vazao_gas_bp.route('/registrar/<int:eid>', methods=['GET', 'POST'])
@login_required
def registrar(eid):
    eq = _eq_solda(eid)
    if not eq:
        flash('Equipamento não encontrado ou não configurado para vazão de gás.', 'danger')
        return redirect(url_for('vazao_gas.painel'))

    if request.method == 'POST':
        data = request.form.get('data') or now()[:10]
        val_m = request.form.get('valor_manometro') or None
        val_t = request.form.get('valor_tocha') or None
        acao  = request.form.get('acao') or None
        acao_obs = request.form.get('acao_obs', '').strip() or None
        obs   = request.form.get('observacoes', '').strip() or None

        execute("""INSERT INTO vazao_gas_leituras
                   (equipamento_id, data, valor_manometro, valor_tocha, acao, acao_obs, observacoes, usuario_id, criado_em)
                   VALUES (?,?,?,?,?,?,?,?,?)""",
                (eid, data,
                 float(val_m) if val_m else None,
                 float(val_t) if val_t else None,
                 int(acao) if acao else None,
                 acao_obs, obs, session.get('user_id'), now()))

        flash('Leitura registrada com sucesso.', 'success')
        return redirect(url_for('vazao_gas.historico', eid=eid))

    hoje = now()[:10]
    return render_template('vazao_gas/registrar.html',
                           eq=eq, hoje=hoje,
                           ref_min=REF_MIN, ref_max=REF_MAX, acoes=ACOES)


@vazao_gas_bp.route('/leitura/<int:lid>/excluir', methods=['POST'])
@login_required
def excluir_leitura(lid):
    leitura = query("SELECT * FROM vazao_gas_leituras WHERE id=?", (lid,), one=True)
    if not leitura:
        flash('Leitura não encontrada.', 'danger')
        return redirect(url_for('vazao_gas.painel'))
    eid = leitura['equipamento_id']
    execute("DELETE FROM vazao_gas_leituras WHERE id=?", (lid,))
    flash('Leitura excluída.', 'success')
    return redirect(url_for('vazao_gas.historico', eid=eid))


@vazao_gas_bp.route('/historico/<int:eid>')
@login_required
def historico(eid):
    eq = query("""SELECT e.*, s.nome as setor_nome FROM equipamentos e
                  LEFT JOIN setores s ON s.id=e.setor_id WHERE e.id=?""", (eid,), one=True)
    if not eq:
        flash('Equipamento não encontrado.', 'danger')
        return redirect(url_for('vazao_gas.painel'))

    leituras = query("""
        SELECT vg.*, u.nome as usuario_nome
        FROM vazao_gas_leituras vg
        LEFT JOIN usuarios u ON u.id=vg.usuario_id
        WHERE vg.equipamento_id=?
        ORDER BY vg.data DESC, vg.criado_em DESC
    """, (eid,))

    return render_template('vazao_gas/historico.html',
                           eq=eq, leituras=leituras,
                           ref_min=REF_MIN, ref_max=REF_MAX, acoes=ACOES)


@vazao_gas_bp.route('/historico/<int:eid>/pdf')
@login_required
def historico_pdf(eid):
    """PDF individual do histórico de vazão de um equipamento."""
    from datetime import date
    eq = query("""SELECT e.*, s.nome as setor_nome FROM equipamentos e
                  LEFT JOIN setores s ON s.id=e.setor_id WHERE e.id=?""", (eid,), one=True)
    if not eq:
        flash('Equipamento não encontrado.', 'danger')
        return redirect(url_for('vazao_gas.painel'))

    leituras = query("""
        SELECT vg.*, u.nome as usuario_nome
        FROM vazao_gas_leituras vg
        LEFT JOIN usuarios u ON u.id=vg.usuario_id
        WHERE vg.equipamento_id=?
        ORDER BY vg.data DESC, vg.criado_em DESC
    """, (eid,))

    return render_template('vazao_gas/historico_pdf.html',
                           eq=eq, leituras=leituras,
                           ref_min=REF_MIN, ref_max=REF_MAX, acoes=ACOES,
                           hoje=date.today().strftime('%d/%m/%Y'))


@vazao_gas_bp.route('/pdf')
@login_required
def painel_pdf():
    """PDF geral — todos equipamentos de solda com última leitura."""
    from datetime import date
    equipamentos = query("""
        SELECT e.*, s.nome as setor_nome,
               (SELECT vg.data FROM vazao_gas_leituras vg WHERE vg.equipamento_id=e.id ORDER BY vg.data DESC, vg.criado_em DESC LIMIT 1) as ultima_data,
               (SELECT vg.valor_manometro FROM vazao_gas_leituras vg WHERE vg.equipamento_id=e.id ORDER BY vg.data DESC, vg.criado_em DESC LIMIT 1) as ultimo_m,
               (SELECT vg.valor_tocha FROM vazao_gas_leituras vg WHERE vg.equipamento_id=e.id ORDER BY vg.data DESC, vg.criado_em DESC LIMIT 1) as ultimo_t,
               (SELECT vg.acao FROM vazao_gas_leituras vg WHERE vg.equipamento_id=e.id ORDER BY vg.data DESC, vg.criado_em DESC LIMIT 1) as ultima_acao,
               (SELECT COUNT(*) FROM vazao_gas_leituras vg WHERE vg.equipamento_id=e.id) as total_leituras
        FROM equipamentos e
        LEFT JOIN setores s ON s.id=e.setor_id
        WHERE e.controla_vazao_gas=1 AND e.status='ativo'
        ORDER BY s.nome, COALESCE(e.local_setor,''), e.codigo
    """)
    return render_template('vazao_gas/painel_pdf.html',
                           equipamentos=equipamentos,
                           ref_min=REF_MIN, ref_max=REF_MAX, acoes=ACOES,
                           hoje=date.today().strftime('%d/%m/%Y'))
