"""Módulo Horímetro — registro de leituras, histórico e alertas"""
import io
import sys
from datetime import datetime
from pathlib import Path
from flask import Blueprint, render_template, request, redirect, url_for, flash, session, send_file, jsonify
from modules.db import query, execute, now, log_audit
from modules.auth import login_required, role_required, get_user_filtro, sql_setor_filter
from modules.horimetro_calc import get_horimetro_info

# Caminho do script de sync (um nível acima de modules/)
_SYNC_SCRIPT = Path(__file__).resolve().parents[2] / 'sync_horimetros_robo.py'

horimetro_bp = Blueprint('horimetro', __name__)


@horimetro_bp.route('/')
@login_required
def lista():
    """Lista equipamentos com horímetro e últimas leituras."""
    filtro = get_user_filtro()
    cl, fa = sql_setor_filter(filtro)
    equipamentos = query(f"""
        SELECT e.*, s.nome as setor_nome,
               COALESCE(e.leitura_sgq, 0) as leitura_sgq,
               (SELECT MAX(h.horas) FROM horimetro_leituras h WHERE h.equipamento_id=e.id) as ultima_horas,
               (SELECT MAX(h.data_leitura) FROM horimetro_leituras h WHERE h.equipamento_id=e.id) as ultima_data,
               (SELECT COUNT(*) FROM horimetro_leituras h WHERE h.equipamento_id=e.id) as qtd_leituras
        FROM equipamentos e
        LEFT JOIN setores s ON s.id=e.setor_id
        WHERE e.status='ativo'
          AND (
              e.controla_horimetro=1
              OR EXISTS (
                  SELECT 1 FROM planos_preventivos
                  WHERE equipamento_id=e.id
                    AND tipo_gatilho IN ('horimetro','duplo')
                    AND ativo=1
              )
          ){cl}
        ORDER BY e.fabrica, e.codigo
    """, fa)

    # Alertas de preventiva por horímetro/duplo com previsão
    alertas_raw = query("""
        SELECT pp.*, e.codigo, e.nome as eq_nome
        FROM planos_preventivos pp
        JOIN equipamentos e ON e.id=pp.equipamento_id
        WHERE pp.tipo_gatilho IN ('horimetro','duplo') AND pp.ativo=1
          AND pp.proxima_execucao_horas IS NOT NULL
    """)

    alertas_ativos = []
    for a in alertas_raw:
        info = get_horimetro_info(
            a['equipamento_id'],
            plano_ultima_horas=a['ultima_execucao_horas'],
            plano_ultima_data=a['ultima_execucao_data'],
            proxima_horas=a['proxima_execucao_horas'],
            intervalo_horas=a['intervalo_horas'],
        )
        if info['status'] in ('vencida', 'proxima'):
            alertas_ativos.append({**dict(a), 'h_info': info})

    return render_template('horimetro/lista.html',
                           equipamentos=equipamentos, alertas=alertas_ativos)


@horimetro_bp.route('/equipamento/<int:eid>')
@login_required
def historico(eid):
    eq = query("""
        SELECT * FROM equipamentos
        WHERE id=? AND (
            controla_horimetro=1
            OR EXISTS (
                SELECT 1 FROM planos_preventivos
                WHERE equipamento_id=equipamentos.id
                  AND tipo_gatilho IN ('horimetro','duplo')
                  AND ativo=1
            )
        )
    """, (eid,), one=True)
    if not eq:
        flash('Equipamento não encontrado ou não controla horímetro.', 'danger')
        return redirect(url_for('horimetro.lista'))

    leituras_manuais = query("""
        SELECT h.id, h.data_leitura, h.horas, h.observacao,
               u.nome as registrado_nome,
               'manual' as origem, NULL as plano_nome
        FROM horimetro_leituras h
        LEFT JOIN usuarios u ON u.id=h.registrado_por
        WHERE h.equipamento_id=?
        ORDER BY h.data_leitura DESC
    """, (eid,))

    leituras_manut = query("""
        SELECT ep.id, ep.data_execucao as data_leitura,
               ep.leitura_horimetro as horas,
               NULL as observacao,
               c.nome as registrado_nome,
               'manutencao' as origem,
               pp.nome as plano_nome
        FROM execucoes_preventivas ep
        JOIN planos_preventivos pp ON pp.id=ep.plano_id
        LEFT JOIN colaboradores c ON c.id=ep.executor_id
        WHERE pp.equipamento_id=?
          AND ep.leitura_horimetro IS NOT NULL
          AND ep.status IN ('executada', 'validada')
        ORDER BY ep.data_execucao DESC
    """, (eid,))

    # Leituras de referência registradas nos planos preventivos (campo última execução)
    leituras_plano = query("""
        SELECT pp.id, pp.ultima_execucao_data as data_leitura,
               pp.ultima_execucao_horas as horas,
               NULL as observacao,
               u.nome as registrado_nome,
               'plano' as origem,
               pp.nome as plano_nome
        FROM planos_preventivos pp
        LEFT JOIN usuarios u ON u.id=pp.criado_por
        WHERE pp.equipamento_id=?
          AND pp.ultima_execucao_horas IS NOT NULL
          AND pp.ultima_execucao_data IS NOT NULL
          AND pp.tipo_gatilho IN ('horimetro', 'duplo')
    """, (eid,))

    # Mescla todas as fontes; deduplica por (data_leitura, horas) priorizando manual > manutencao > plano
    manuais_set = {(dict(r)['data_leitura'], dict(r)['horas']) for r in leituras_manuais}
    manut_set   = {(dict(r)['data_leitura'], dict(r)['horas']) for r in leituras_manut}

    plano_rows = []
    for r in leituras_plano:
        chave = (r['data_leitura'], r['horas'])
        if chave not in manuais_set and chave not in manut_set:
            plano_rows.append(dict(r))

    todas = sorted(
        [dict(r) for r in leituras_manuais] +
        [dict(r) for r in leituras_manut] +
        plano_rows,
        key=lambda r: (r['data_leitura'] or ''), reverse=True
    )

    planos = query("""
        SELECT * FROM planos_preventivos
        WHERE equipamento_id=? AND tipo_gatilho IN ('horimetro','duplo') AND ativo=1
    """, (eid,))

    # Dados para gráfico: todos os pontos em ordem cronológica
    pontos_grafico = sorted(todas, key=lambda r: (r['data_leitura'] or ''))
    labels = [p['data_leitura'] for p in pontos_grafico]
    valores = [p['horas'] for p in pontos_grafico]
    origens = [p['origem'] for p in pontos_grafico]

    # Média mensal de horas (usa todas as leituras combinadas)
    media_mensal = None
    if len(todas) >= 2:
        try:
            from datetime import date
            ord_asc = sorted(todas, key=lambda x: x['data_leitura'])
            h_min = ord_asc[0]['horas']
            h_max = ord_asc[-1]['horas']
            d_min = date.fromisoformat(ord_asc[0]['data_leitura'][:10])
            d_max = date.fromisoformat(ord_asc[-1]['data_leitura'][:10])
            meses = max(((d_max.year - d_min.year) * 12 + d_max.month - d_min.month), 1)
            media_mensal = round((h_max - h_min) / meses, 1)
        except Exception:
            pass

    return render_template('horimetro/historico.html',
                           eq=eq, leituras=todas, planos=planos,
                           labels=labels, valores=valores, origens=origens,
                           media_mensal=media_mensal)


@horimetro_bp.route('/equipamento/<int:eid>/toggle-sgq', methods=['POST'])
@role_required('admin', 'manutencao', 'sgq')
def toggle_sgq(eid):
    from flask import jsonify
    eq = query("SELECT leitura_sgq FROM equipamentos WHERE id=?", (eid,), one=True)
    if not eq:
        if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
            return jsonify(ok=False), 404
        flash('Equipamento não encontrado.', 'danger')
        return redirect(url_for('horimetro.lista'))
    novo = 0 if eq['leitura_sgq'] else 1
    execute("UPDATE equipamentos SET leitura_sgq=?, atualizado_em=? WHERE id=?", (novo, now(), eid))
    if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
        return jsonify(ok=True, leitura_sgq=novo)
    flash('Indicador SGQ atualizado.', 'success')
    return redirect(url_for('horimetro.lista'))


@horimetro_bp.route('/leitura/<int:lid>/editar', methods=['POST'])
@role_required('admin')
def leitura_editar(lid):
    leitura = query("SELECT * FROM horimetro_leituras WHERE id=?", (lid,), one=True)
    if not leitura:
        flash('Leitura não encontrada.', 'danger')
        return redirect(url_for('horimetro.lista'))
    eid = leitura['equipamento_id']
    horas_str = request.form.get('horas', '').strip()
    data_leitura = request.form.get('data_leitura', '').strip()
    observacao = request.form.get('observacao', '').strip() or None
    try:
        horas_val = float(horas_str)
    except ValueError:
        flash('Valor de horas inválido.', 'danger')
        return redirect(url_for('horimetro.historico', eid=eid))
    execute(
        "UPDATE horimetro_leituras SET data_leitura=?, horas=?, observacao=? WHERE id=?",
        (data_leitura, horas_val, observacao, lid)
    )
    log_audit('horimetro_leituras', lid, 'update', usuario_id=session['user_id'])
    flash('Leitura atualizada com sucesso.', 'success')
    return redirect(url_for('horimetro.historico', eid=eid))


@horimetro_bp.route('/leitura/<int:lid>/excluir', methods=['POST'])
@role_required('admin')
def leitura_excluir(lid):
    leitura = query("SELECT * FROM horimetro_leituras WHERE id=?", (lid,), one=True)
    if not leitura:
        flash('Leitura não encontrada.', 'danger')
        return redirect(url_for('horimetro.lista'))
    eid = leitura['equipamento_id']
    execute("DELETE FROM horimetro_leituras WHERE id=?", (lid,))
    log_audit('horimetro_leituras', lid, 'delete', usuario_id=session['user_id'])
    flash('Leitura excluída.', 'success')
    return redirect(url_for('horimetro.historico', eid=eid))


@horimetro_bp.route('/plano-ref/<int:pid>/excluir', methods=['POST'])
@role_required('admin')
def plano_ref_excluir(pid):
    """Remove a referência de última execução (ultima_execucao_horas/data) de um plano por horímetro."""
    plano = query("SELECT id, equipamento_id FROM planos_preventivos WHERE id=?", (pid,), one=True)
    if not plano:
        flash('Plano não encontrado.', 'danger')
        return redirect(url_for('horimetro.lista'))
    execute(
        "UPDATE planos_preventivos SET ultima_execucao_horas=NULL, ultima_execucao_data=NULL, atualizado_em=? WHERE id=?",
        (now(), pid)
    )
    log_audit('planos_preventivos', pid, 'limpar_ref_horimetro', usuario_id=session['user_id'])
    flash('Referência de horímetro do plano removida.', 'success')
    return redirect(url_for('horimetro.historico', eid=plano['equipamento_id']))


@horimetro_bp.route('/registrar/<int:eid>', methods=['GET', 'POST'])
@role_required('admin', 'manutencao', 'lider', 'operador')
def registrar(eid):
    eq = query("SELECT * FROM equipamentos WHERE id=? AND controla_horimetro=1", (eid,), one=True)
    if not eq:
        flash('Equipamento não encontrado ou não controla horímetro.', 'danger')
        return redirect(url_for('horimetro.lista'))

    ultima = query(
        "SELECT MAX(horas) as h, MAX(data_leitura) as d FROM horimetro_leituras WHERE equipamento_id=?",
        (eid,), one=True
    )

    if request.method == 'POST':
        horas = request.form.get('horas', '')
        data_leitura = request.form.get('data_leitura', '') or now()[:10]
        observacao = request.form.get('observacao', '').strip() or None

        try:
            horas_val = float(horas)
        except ValueError:
            flash('Valor de horas inválido.', 'danger')
            return redirect(request.url)

        if ultima['h'] and horas_val < ultima['h']:
            flash(f'O valor informado ({horas_val}h) é menor que a última leitura ({ultima["h"]}h).', 'danger')
            return redirect(request.url)

        lid = execute(
            """INSERT INTO horimetro_leituras (equipamento_id, data_leitura, horas,
               registrado_por, observacao, criado_em) VALUES (?,?,?,?,?,?)""",
            (eid, data_leitura, horas_val, session['user_id'], observacao, now())
        )
        log_audit('horimetro_leituras', lid, 'insert', usuario_id=session['user_id'])
        flash(f'Leitura de {horas_val}h registrada com sucesso.', 'success')
        return redirect(url_for('horimetro.historico', eid=eid))

    return render_template('horimetro/registrar.html', eq=eq, ultima=ultima,
                           hoje=datetime.now().strftime('%Y-%m-%d'))


# ── Sync automática — Robôs 6–11 ─────────────────────────────────────────────

@horimetro_bp.route('/sync-robo', methods=['POST'])
@role_required('admin', 'manutencao')
def sync_robo():
    """Aciona manualmente a sincronização de horímetros dos robôs via rede."""
    try:
        if str(_SYNC_SCRIPT.parent) not in sys.path:
            sys.path.insert(0, str(_SYNC_SCRIPT.parent))
        from sync_horimetros_robo import sync_horimetros
        resultado = sync_horimetros()
    except Exception as exc:
        return jsonify({'ok': False, 'detalhes': [str(exc)]}), 500

    return jsonify(resultado)


@horimetro_bp.route('/sync-robo/log')
@role_required('admin', 'manutencao')
def sync_robo_log():
    """Retorna as últimas 100 linhas do log de sincronização."""
    log_path = Path(__file__).resolve().parents[4] / 'logs' / 'sync_horimetros_robo.log'
    if not log_path.exists():
        return jsonify({'linhas': [], 'existe': False})
    linhas = log_path.read_text(encoding='utf-8', errors='replace').splitlines()
    return jsonify({'linhas': linhas[-100:], 'existe': True})
