"""Painel do Líder — OS do setor, preventivas a vencer, indicadores"""
from datetime import datetime, timedelta
from flask import Blueprint, render_template, redirect, url_for, flash, request
from modules.db import query, execute
from modules.auth import login_required, role_required, get_current_user, get_user_filtro
from modules.horimetro_calc import get_horimetro_info
from modules.preventiva.routes import (
    DATA_ORDEM_PLANILHA_SQL, STATUS_PENDENTE_PLANILHA_SQL, filtro_setores_ordens_planilha,
)

lider_bp = Blueprint('lider', __name__)


@lider_bp.route('/')
@role_required('lider', 'supervisor', 'gerente', 'admin', 'sgq')
def painel():
    user = get_current_user()

    # Determinar setor do líder
    setor_id = user['setor_id']
    setor = None
    if setor_id:
        setor = query("SELECT * FROM setores WHERE id=?", (setor_id,), one=True)

    hoje = datetime.now().strftime('%Y-%m-%d')
    mes_atual = datetime.now().strftime('%Y-%m')
    horizonte = (datetime.now() + timedelta(days=30)).strftime('%Y-%m-%d')

    # OS aguardando validação no setor
    os_validar = query("""
        SELECT os.*, e.codigo as eq_codigo, e.nome as eq_nome,
               c.nome as executor_nome
        FROM ordens_servico os
        JOIN equipamentos e ON e.id=os.equipamento_id
        LEFT JOIN colaboradores c ON c.id=os.executor_id
        WHERE os.status='executada'
          AND (? IS NULL OR e.setor_id=?)
        ORDER BY os.criado_em
    """, (setor_id, setor_id))

    # OS abertas/em andamento
    os_abertas = query("""
        SELECT os.*, e.codigo as eq_codigo, e.nome as eq_nome
        FROM ordens_servico os
        JOIN equipamentos e ON e.id=os.equipamento_id
        WHERE os.status IN ('aberta','em_andamento','reprovada')
          AND (? IS NULL OR e.setor_id=?)
        ORDER BY CASE os.prioridade WHEN 'urgente' THEN 1 WHEN 'alta' THEN 2 ELSE 3 END, os.data_abertura
    """, (setor_id, setor_id))

    # OS atrasadas — prazo: pode ser executada até o último dia do mês sem gerar atraso
    os_atrasadas = query("""
        SELECT os.*, e.codigo as eq_codigo, e.nome as eq_nome
        FROM ordens_servico os
        JOIN equipamentos e ON e.id=os.equipamento_id
        WHERE os.status NOT IN ('validada')
          AND os.prazo IS NOT NULL
          AND DATE(os.prazo,'start of month','+1 month','-1 day') < ?
          AND (? IS NULL OR e.setor_id=?)
        ORDER BY os.prazo
    """, (hoje, setor_id, setor_id))

    _painel_mes = str(datetime.now().month)
    _saz = " AND (pp.meses_ativos IS NULL OR (',' || pp.meses_ativos || ',') LIKE ('%,' || ? || ',%'))"

    # Preventivas a vencer nos próximos 30 dias (exclui as já atrasadas — mês vencido)
    preventivas = query("""
        SELECT pp.*, e.codigo, e.nome as eq_nome
        FROM planos_preventivos pp
        JOIN equipamentos e ON e.id=pp.equipamento_id
        WHERE pp.ativo=1 AND pp.tipo_gatilho IN ('tempo','duplo')
          AND e.status='ativo'
          AND (pp.intervalo_dias IS NULL OR pp.intervalo_dias > 7)
          AND DATE(pp.proxima_execucao_data) <= ?
          AND DATE(pp.proxima_execucao_data,'start of month','+1 month') > DATE('now')
          AND (? IS NULL OR e.setor_id=?)
    """ + _saz + """
        ORDER BY pp.proxima_execucao_data
    """, (horizonte, setor_id, setor_id, _painel_mes))

    # Preventivas atrasadas: mês de execução já passou, sem postergação aprovada vigente
    preventivas_atrasadas = query("""
        SELECT pp.*, e.codigo, e.nome as eq_nome
        FROM planos_preventivos pp
        JOIN equipamentos e ON e.id=pp.equipamento_id
        WHERE pp.ativo=1 AND pp.tipo_gatilho IN ('tempo','duplo')
          AND e.status='ativo'
          AND (pp.intervalo_dias IS NULL OR pp.intervalo_dias > 7)
          AND DATE(pp.proxima_execucao_data,'start of month','+1 month') <= DATE('now')
          AND NOT EXISTS (
              SELECT 1 FROM postergacoes pg
              WHERE pg.plano_id=pp.id
              AND pg.status='aprovada'
              AND pg.novo_prazo >= DATE('now')
          )
          AND (? IS NULL OR e.setor_id=?)
    """ + _saz + """
        ORDER BY pp.proxima_execucao_data
    """, (setor_id, setor_id, _painel_mes))

    # Postergações ativas por plano (para mostrar status nos botões do painel)
    if setor_id:
        pgs = query("""
            SELECT pg.plano_id, pg.id, pg.status, pg.novo_prazo, pg.mes_referencia
            FROM postergacoes pg
            JOIN planos_preventivos pp ON pp.id=pg.plano_id
            JOIN equipamentos e ON e.id=pp.equipamento_id
            WHERE e.setor_id=? AND pg.status IN ('pendente','aprovada')
            ORDER BY pg.criado_em DESC
        """, (setor_id,))
    else:
        pgs = query("""
            SELECT pg.plano_id, pg.id, pg.status, pg.novo_prazo, pg.mes_referencia
            FROM postergacoes pg
            WHERE pg.status IN ('pendente','aprovada')
            ORDER BY pg.criado_em DESC
        """)
    postergacoes_por_plano = {}
    for pg in pgs:
        if pg['plano_id'] not in postergacoes_por_plano:
            postergacoes_por_plano[pg['plano_id']] = pg

    # Execuções preventivas aguardando validação do setor
    exec_validar = query("""
        SELECT ep.*, pp.nome as plano_nome, e.codigo, e.nome as eq_nome,
               c.nome as executor_nome
        FROM execucoes_preventivas ep
        JOIN planos_preventivos pp ON pp.id=ep.plano_id
        JOIN equipamentos e ON e.id=pp.equipamento_id
        LEFT JOIN colaboradores c ON c.id=ep.executor_id
        WHERE ep.status='executada'
          AND (? IS NULL OR e.setor_id=?)
        ORDER BY ep.criado_em
    """, (setor_id, setor_id))

    # KPIs do setor
    kpis = query("""
        SELECT
            COUNT(*) as total,
            SUM(CASE WHEN os.status='validada' THEN 1 ELSE 0 END) as concluidas,
            SUM(CASE WHEN os.status IN ('aberta','em_andamento','reprovada') THEN 1 ELSE 0 END) as abertas,
            SUM(CASE WHEN os.status='executada' THEN 1 ELSE 0 END) as aguard_validacao,
            SUM(CASE WHEN os.status NOT IN ('validada') AND os.prazo IS NOT NULL
                AND DATE(os.prazo,'start of month','+1 month','-1 day') < ? THEN 1 ELSE 0 END) as atrasadas
        FROM ordens_servico os
        JOIN equipamentos e ON e.id=os.equipamento_id
        WHERE (? IS NULL OR e.setor_id=?)
          AND DATE(os.data_abertura) >= DATE('now','-30 days')
    """, (hoje, setor_id, setor_id), one=True)

    return render_template('lider/painel.html',
                           setor=setor, os_validar=os_validar,
                           os_abertas=os_abertas, os_atrasadas=os_atrasadas,
                           preventivas=preventivas, kpis=kpis,
                           exec_validar=exec_validar,
                           preventivas_atrasadas=preventivas_atrasadas,
                           postergacoes_por_plano=postergacoes_por_plano,
                           hoje=hoje, mes_atual=mes_atual)


@lider_bp.route('/inicio')
@login_required
def inicio():
    user    = get_current_user()
    filtro  = get_user_filtro(user)
    papel   = user['papel']

    setor_ids   = filtro['setor_ids']   if filtro else []
    setor_nomes = filtro.get('setor_nomes', []) if filtro else []

    agora = datetime.now()
    hoje = agora.date()
    hoje_iso = hoje.isoformat()
    inicio_mes = hoje.replace(day=1)
    fim_mes = (inicio_mes + timedelta(days=32)).replace(day=1) - timedelta(days=1)
    hora  = agora.hour
    saudacao = 'Bom dia' if 5 <= hora < 12 else ('Boa tarde' if hora < 18 else 'Boa noite')
    primeiro_nome = user['nome'].split()[0].title()
    _dias_pt = ['Segunda','Terça','Quarta','Quinta','Sexta','Sábado','Domingo']
    hoje_fmt = f"{_dias_pt[agora.weekday()]}, {agora.strftime('%d/%m/%Y')}"

    if setor_ids:
        ph = ','.join('?' * len(setor_ids))
        sf = f' AND e.setor_id IN ({ph})'
        sa = list(setor_ids)
    else:
        sf, sa = '', []

    # ── Postergações pendentes (para diretor/admin — aparecem primeiro) ──────
    postergacoes_pendentes = []
    if papel in ('gerente', 'admin'):
        postergacoes_pendentes = query("""
            SELECT pg.id, pg.motivo, pg.risco_nivel, pg.risco_analise, pg.criado_em,
                   pp.nome as plano_nome,
                   e.codigo as eq_codigo, e.nome as eq_nome,
                   u.nome as solicitante_nome, s.nome as setor_nome
            FROM postergacoes pg
            JOIN planos_preventivos pp ON pp.id=pg.plano_id
            JOIN equipamentos e ON e.id=pp.equipamento_id
            LEFT JOIN setores s ON s.id=e.setor_id
            JOIN usuarios u ON u.id=pg.solicitante_id
            WHERE pg.status='pendente'
            ORDER BY CASE pg.risco_nivel
              WHEN 'critico' THEN 1 WHEN 'alto' THEN 2
              WHEN 'medio' THEN 3 ELSE 4 END,
              pg.criado_em
        """)

    _inicio_mes = str(agora.month)
    _saz_i = " AND (pp.meses_ativos IS NULL OR (',' || pp.meses_ativos || ',') LIKE ('%,' || ? || ',%'))"

    # ── Preventivas atrasadas ────────────────────────────────────────────────
    prev_atrasadas = query(f"""
        SELECT pp.id, pp.nome, pp.proxima_execucao_data, e.codigo, e.nome as eq_nome,
               s.nome as setor_nome
        FROM planos_preventivos pp
        JOIN equipamentos e ON e.id=pp.equipamento_id
        LEFT JOIN setores s ON s.id=e.setor_id
        WHERE pp.ativo=1
          AND e.status='ativo'
          AND pp.tipo_gatilho IN ('tempo','duplo')
          AND (pp.intervalo_dias IS NULL OR pp.intervalo_dias > 7)
          AND DATE(pp.proxima_execucao_data) < ?
          AND NOT EXISTS (
              SELECT 1 FROM postergacoes pg
              WHERE pg.plano_id=pp.id AND pg.status='aprovada'
                AND pg.novo_prazo >= ?
          ) {sf} {_saz_i}
        ORDER BY pp.proxima_execucao_data
    """, [inicio_mes.isoformat(), hoje_iso] + sa + [_inicio_mes])

    # Ordens do calendário têm vencimento próprio, independentemente dos planos.
    ordens_preventivas_atrasadas = []
    ordens_preventivas_mes = []
    if query("SELECT 1 FROM sqlite_master WHERE type='table' AND name='preventiva_ordens_planilha'", one=True):
        filtro_setor, setor_args = filtro_setores_ordens_planilha(setor_ids)
        ordens_preventivas = query(f"""
            SELECT id, mf, descricao_maquina, plano, os, status,
                   DATE({DATA_ORDEM_PLANILHA_SQL}) AS vencimento
            FROM preventiva_ordens_planilha
            WHERE {STATUS_PENDENTE_PLANILHA_SQL} AND DATE({DATA_ORDEM_PLANILHA_SQL}) <= ?
                  {filtro_setor}
            ORDER BY vencimento, id
        """, [fim_mes.isoformat()] + setor_args)
        for ordem in ordens_preventivas:
            if ordem['vencimento'] < hoje_iso:
                ordens_preventivas_atrasadas.append(ordem)
            else:
                ordens_preventivas_mes.append(ordem)

    status_os_pendentes = """('aberta','em_andamento','reprovada',
                              'aguardando_compra_material','aguardando_chegada_material',
                              'recebimento_material')"""

    # ── OS atrasadas ─────────────────────────────────────────────────────────
    os_atrasadas = query(f"""
        SELECT os.id, os.numero, os.prazo, os.prioridade,
               e.codigo as eq_codigo, e.nome as eq_nome
        FROM ordens_servico os
        JOIN equipamentos e ON e.id=os.equipamento_id
        WHERE os.status IN {status_os_pendentes}
          AND DATE(os.prazo,'start of month','+1 month','-1 day') < ?
          {sf}
        ORDER BY os.prazo
    """, [hoje_iso] + sa)

    # ── Preventivas vencem este mês ──────────────────────────────────────────
    prev_mes = query(f"""
        SELECT pp.id, pp.nome, pp.proxima_execucao_data, e.codigo, e.nome as eq_nome
        FROM planos_preventivos pp
        JOIN equipamentos e ON e.id=pp.equipamento_id
        WHERE pp.ativo=1
          AND e.status='ativo'
          AND pp.tipo_gatilho IN ('tempo','duplo')
          AND (pp.intervalo_dias IS NULL OR pp.intervalo_dias > 7)
          AND DATE(pp.proxima_execucao_data) BETWEEN ? AND ?
          {sf} {_saz_i}
        ORDER BY pp.proxima_execucao_data
    """, [inicio_mes.isoformat(), fim_mes.isoformat()] + sa + [_inicio_mes])

    # ── OS abertas / em andamento ────────────────────────────────────────────
    os_abertas = query(f"""
        SELECT os.id, os.numero, os.prazo, os.prioridade, os.tipo, os.status,
               e.codigo as eq_codigo, e.nome as eq_nome, COUNT(*) OVER() as total
        FROM ordens_servico os
        JOIN equipamentos e ON e.id=os.equipamento_id
        WHERE os.status IN {status_os_pendentes} {sf}
        ORDER BY CASE os.prioridade
          WHEN 'urgente' THEN 1 WHEN 'alta' THEN 2 ELSE 3 END,
          os.criado_em DESC, os.id DESC
        LIMIT 10
    """, sa)

    # ── Aguardando validação ─────────────────────────────────────────────────
    prev_validar = query(f"""
        SELECT ep.id, pp.nome as plano_nome, e.codigo, e.nome as eq_nome,
               c.nome as executor_nome, ep.data_execucao, COUNT(*) OVER() as total
        FROM execucoes_preventivas ep
        JOIN planos_preventivos pp ON pp.id=ep.plano_id
        JOIN equipamentos e ON e.id=pp.equipamento_id
        LEFT JOIN colaboradores c ON c.id=ep.executor_id
        WHERE ep.status='executada' {sf}
        ORDER BY ep.data_execucao
        LIMIT 10
    """, sa)

    os_validar = query(f"""
        SELECT os.id, os.numero, e.codigo as eq_codigo, e.nome as eq_nome,
               c.nome as executor_nome, os.data_execucao, COUNT(*) OVER() as total
        FROM ordens_servico os
        JOIN equipamentos e ON e.id=os.equipamento_id
        LEFT JOIN colaboradores c ON c.id=os.executor_id
        WHERE os.status='executada' {sf}
        ORDER BY os.data_execucao
        LIMIT 10
    """, sa)

    # ── Alertas de horímetro (planos por horas vencidos ou próximos) ────────
    planos_h_raw = query(f"""
        SELECT pp.id, pp.nome, pp.tipo_gatilho,
               pp.proxima_execucao_horas, pp.intervalo_horas,
               pp.ultima_execucao_horas, pp.ultima_execucao_data,
               pp.proxima_execucao_data, pp.intervalo_dias,
               e.id as eq_id, e.codigo, e.nome as eq_nome,
               s.nome as setor_nome
        FROM planos_preventivos pp
        JOIN equipamentos e ON e.id=pp.equipamento_id
        LEFT JOIN setores s ON s.id=e.setor_id
        WHERE pp.ativo=1
          AND e.status='ativo'
          AND pp.tipo_gatilho IN ('horimetro','duplo')
          AND pp.proxima_execucao_horas IS NOT NULL
          {sf} {_saz_i}
        ORDER BY pp.proxima_execucao_horas
    """, sa + [_inicio_mes])

    # IDs de planos duplo já marcados como atrasados pelo critério de tempo
    ids_atrasados_tempo = {p['id'] for p in prev_atrasadas}
    ids_mes_tempo = {p['id'] for p in prev_mes}
    hoje_ym = agora.strftime('%Y-%m')

    horimetro_vencidos = []
    horimetro_proximos = []
    h_cache_lider = {}
    for p in planos_h_raw:
        ck = (p['eq_id'], p['proxima_execucao_horas'], p['intervalo_horas'],
              p['ultima_execucao_horas'], p['ultima_execucao_data'])
        if ck not in h_cache_lider:
            h_cache_lider[ck] = get_horimetro_info(
                p['eq_id'],
                plano_ultima_horas=p['ultima_execucao_horas'],
                plano_ultima_data=p['ultima_execucao_data'],
                proxima_horas=p['proxima_execucao_horas'],
                intervalo_horas=p['intervalo_horas'],
            )
        info = h_cache_lider[ck]
        item = {**dict(p), 'h_info': info}

        hora_status = info['status']

        if p['tipo_gatilho'] == 'duplo':
            # Já aparece como atrasado pelo critério de tempo → não duplicar
            if p['id'] in ids_atrasados_tempo:
                continue
            # Verifica se o critério de tempo foi atingido (mesmo com proxima_data nula)
            prox_data = p['proxima_execucao_data'] or ''
            ult_data  = p['ultima_execucao_data']  or ''
            inter_d   = p['intervalo_dias'] or 0
            if prox_data and prox_data[:7] < hoje_ym:
                hora_status = 'vencida'
            elif not prox_data and ult_data and inter_d:
                try:
                    from datetime import timedelta as _td
                    ult_dt  = datetime.strptime(ult_data[:10], '%Y-%m-%d')
                    prox_dt = ult_dt + _td(days=int(inter_d))
                    if prox_dt.strftime('%Y-%m') < hoje_ym:
                        hora_status = 'vencida'
                except Exception:
                    pass

        if hora_status == 'vencida':
            horimetro_vencidos.append(item)
        elif hora_status == 'proxima' and p['id'] not in ids_mes_tempo:
            horimetro_proximos.append(item)

    ids_horimetro_vencidos = {p['id'] for p in horimetro_vencidos}
    prev_mes = [p for p in prev_mes if p['id'] not in ids_horimetro_vencidos]

    # ── Plantas com equipamentos posicionados (filtrados por setor e preferência do usuário) ──
    try:
        _fab_vis_raw = user['fabrica_visualizacao'] or ''
    except (IndexError, KeyError):
        _fab_vis_raw = ''
    _fab_vis = [f.strip() for f in _fab_vis_raw.split(',') if f.strip()]
    if _fab_vis:
        ph_fab = ','.join('?' * len(_fab_vis))
        plantas_raw = query(f"SELECT * FROM plantas WHERE fabrica IN ({ph_fab}) ORDER BY fabrica", _fab_vis)
    else:
        plantas_raw = query("SELECT * FROM plantas ORDER BY fabrica")
    plantas_data = []
    for pt in plantas_raw:
        if setor_ids:
            ph2 = ','.join('?' * len(setor_ids))
            eq_planta = query(f"""
                SELECT e.id, e.codigo, e.nome, e.planta_x, e.planta_y,
                       s.nome as setor_nome,
                       (SELECT COUNT(*) FROM ordens_servico
                        WHERE equipamento_id=e.id
                          AND status IN ('aberta','em_andamento','executada')) as os_abertas,
                       (SELECT MAX(data_abertura) FROM ordens_servico
                        WHERE equipamento_id=e.id AND status='aberta'
                          AND prazo < DATE('now')) as tem_atraso
                FROM equipamentos e
                LEFT JOIN setores s ON s.id=e.setor_id
                WHERE e.fabrica=? AND e.status='ativo'
                  AND e.planta_x IS NOT NULL AND e.planta_y IS NOT NULL
                  AND e.setor_id IN ({ph2})
                ORDER BY e.codigo
            """, [pt['fabrica']] + list(setor_ids))
        else:
            eq_planta = query("""
                SELECT e.id, e.codigo, e.nome, e.planta_x, e.planta_y,
                       s.nome as setor_nome,
                       (SELECT COUNT(*) FROM ordens_servico
                        WHERE equipamento_id=e.id
                          AND status IN ('aberta','em_andamento','executada')) as os_abertas,
                       (SELECT MAX(data_abertura) FROM ordens_servico
                        WHERE equipamento_id=e.id AND status='aberta'
                          AND prazo < DATE('now')) as tem_atraso
                FROM equipamentos e
                LEFT JOIN setores s ON s.id=e.setor_id
                WHERE e.fabrica=? AND e.status='ativo'
                  AND e.planta_x IS NOT NULL AND e.planta_y IS NOT NULL
                ORDER BY e.codigo
            """, (pt['fabrica'],))
        plantas_data.append({'planta': pt, 'equipamentos': eq_planta})

    # ── Totais para badges ───────────────────────────────────────────────────
    if setor_ids:
        ph = ','.join('?' * len(setor_ids))
        r = query(f"SELECT COUNT(*) as n FROM equipamentos WHERE status='ativo' AND setor_id IN ({ph})", sa, one=True)
    else:
        r = query("SELECT COUNT(*) as n FROM equipamentos WHERE status='ativo'", one=True)
    eq_total = r['n'] if r else 0

    # ── Postergações pendentes por plano (para botões da tela inicial) ───────
    if sa:
        ph2 = ','.join('?' * len(sa))
        pgs_raw = query(f"""
            SELECT pg.plano_id, pg.id, pg.status
            FROM postergacoes pg
            JOIN planos_preventivos pp ON pp.id=pg.plano_id
            JOIN equipamentos e ON e.id=pp.equipamento_id
            WHERE e.setor_id IN ({ph2}) AND pg.status='pendente'
            ORDER BY pg.criado_em DESC
        """, sa)
    else:
        pgs_raw = query("""
            SELECT pg.plano_id, pg.id, pg.status
            FROM postergacoes pg
            WHERE pg.status='pendente'
            ORDER BY pg.criado_em DESC
        """)
    postergacoes_por_plano = {}
    for pg in pgs_raw:
        if pg['plano_id'] not in postergacoes_por_plano:
            postergacoes_por_plano[pg['plano_id']] = pg

    return render_template('lider/inicio.html',
        user=user, papel=papel,
        saudacao=saudacao, primeiro_nome=primeiro_nome,
        setor_nomes=setor_nomes, hoje_fmt=hoje_fmt,
        postergacoes_pendentes=postergacoes_pendentes,
        prev_atrasadas=prev_atrasadas, os_atrasadas=os_atrasadas,
        prev_mes=prev_mes, os_abertas=os_abertas,
        ordens_preventivas_atrasadas=ordens_preventivas_atrasadas,
        ordens_preventivas_mes=ordens_preventivas_mes,
        hoje=hoje_iso, fim_mes=fim_mes.isoformat(),
        ontem=(hoje - timedelta(days=1)).isoformat(),
        prev_validar=prev_validar, os_validar=os_validar,
        plantas_data=plantas_data, eq_total=eq_total,
        horimetro_vencidos=horimetro_vencidos,
        horimetro_proximos=horimetro_proximos,
        postergacoes_por_plano=postergacoes_por_plano)


@lider_bp.route('/preferencia-fabrica', methods=['POST'])
@login_required
def preferencia_fabrica():
    fabrica = request.form.get('fabrica', '').strip()
    user = get_current_user()
    execute("UPDATE usuarios SET fabrica_visualizacao=? WHERE id=?", (fabrica, user['id']))
    return redirect(url_for('lider.inicio'))


@lider_bp.route('/matinal')
@role_required('lider', 'supervisor', 'gerente', 'admin', 'sgq')
def matinal():
    user    = get_current_user()
    filtro  = get_user_filtro(user)
    setor_ids   = filtro['setor_ids']   if filtro else []
    setor_nomes = filtro['setor_nomes'] if filtro else []

    agora = datetime.now()
    hora  = agora.hour
    if 5 <= hora < 12:
        saudacao = 'Bom dia'
    elif 12 <= hora < 18:
        saudacao = 'Boa tarde'
    else:
        saudacao = 'Boa noite'

    primeiro_nome = user['nome'].split()[0].title()

    _dias_pt = ['Segunda-feira', 'Terça-feira', 'Quarta-feira',
                'Quinta-feira', 'Sexta-feira', 'Sábado', 'Domingo']
    hoje_fmt = f"{_dias_pt[agora.weekday()]}, {agora.strftime('%d/%m/%Y')}"

    # Montagem do filtro de setor para os queries
    if setor_ids:
        ph = ','.join('?' * len(setor_ids))
        sf = f' AND e.setor_id IN ({ph})'
        sa = list(setor_ids)
    else:
        sf, sa = '', []

    # ── Preventivas atrasadas (mês vencido, sem postergação aprovada) ──────────
    prev_atrasadas = query(f"""
        SELECT pp.id, pp.nome, pp.proxima_execucao_data, e.codigo, e.nome as eq_nome
        FROM planos_preventivos pp
        JOIN equipamentos e ON e.id=pp.equipamento_id
        WHERE pp.ativo=1
          AND pp.tipo_gatilho IN ('tempo','duplo')
          AND (pp.intervalo_dias IS NULL OR pp.intervalo_dias > 7)
          AND DATE(pp.proxima_execucao_data,'start of month','+1 month') <= DATE('now')
          AND NOT EXISTS (
              SELECT 1 FROM postergacoes pg
              WHERE pg.plano_id=pp.id AND pg.status='aprovada'
                AND pg.novo_prazo >= DATE('now')
          )
          {sf}
        ORDER BY pp.proxima_execucao_data
    """, sa)

    # ── OS atrasadas (prazo mensal vencido, não validada/cancelada) ──────────
    os_atrasadas = query(f"""
        SELECT os.id, os.numero, os.prazo, e.codigo as eq_codigo, e.nome as eq_nome
        FROM ordens_servico os
        JOIN equipamentos e ON e.id=os.equipamento_id
        WHERE os.status NOT IN ('validada','cancelada')
          AND os.prazo IS NOT NULL
          AND DATE(os.prazo,'start of month','+1 month','-1 day') < DATE('now')
          {sf}
        ORDER BY os.prazo
    """, sa)

    # ── Preventivas que vencem nos próximos 7 dias (mês ainda não venceu) ────
    prev_semana = query(f"""
        SELECT pp.id, pp.nome, pp.proxima_execucao_data, e.codigo, e.nome as eq_nome
        FROM planos_preventivos pp
        JOIN equipamentos e ON e.id=pp.equipamento_id
        WHERE pp.ativo=1
          AND pp.tipo_gatilho IN ('tempo','duplo')
          AND (pp.intervalo_dias IS NULL OR pp.intervalo_dias > 7)
          AND strftime('%Y-%m', pp.proxima_execucao_data) = strftime('%Y-%m', 'now')
          {sf}
        ORDER BY pp.proxima_execucao_data
    """, sa)

    # ── OS que vencem este mês (prazo ainda vigente) ──────────────────────────
    os_semana = query(f"""
        SELECT os.id, os.numero, os.prazo, e.codigo as eq_codigo, e.nome as eq_nome
        FROM ordens_servico os
        JOIN equipamentos e ON e.id=os.equipamento_id
        WHERE os.status NOT IN ('validada','cancelada')
          AND os.prazo IS NOT NULL
          AND strftime('%Y-%m', os.prazo) = strftime('%Y-%m', 'now')
          {sf}
        ORDER BY os.prazo
    """, sa)

    # ── Execuções preventivas aguardando validação ───────────────────────────
    prev_validar = query(f"""
        SELECT ep.id, ep.data_execucao, pp.nome as plano_nome,
               e.codigo, e.nome as eq_nome, c.nome as executor_nome
        FROM execucoes_preventivas ep
        JOIN planos_preventivos pp ON pp.id=ep.plano_id
        JOIN equipamentos e ON e.id=pp.equipamento_id
        LEFT JOIN colaboradores c ON c.id=ep.executor_id
        WHERE ep.status='executada'
          {sf}
        ORDER BY ep.data_execucao, ep.criado_em
    """, sa)

    # ── OS aguardando validação ───────────────────────────────────────────────
    os_validar = query(f"""
        SELECT os.id, os.numero, os.data_execucao,
               e.codigo as eq_codigo, e.nome as eq_nome, c.nome as executor_nome
        FROM ordens_servico os
        JOIN equipamentos e ON e.id=os.equipamento_id
        LEFT JOIN colaboradores c ON c.id=os.executor_id
        WHERE os.status='executada'
          {sf}
        ORDER BY os.data_execucao
    """, sa)

    # ── Equipamentos ativos no(s) setor(es) ──────────────────────────────────
    if setor_ids:
        ph = ','.join('?' * len(setor_ids))
        r = query(f"SELECT COUNT(*) as n FROM equipamentos WHERE status='ativo' AND setor_id IN ({ph})", sa, one=True)
    else:
        r = query("SELECT COUNT(*) as n FROM equipamentos WHERE status='ativo'", one=True)
    eq_total = r['n'] if r else 0

    total_pendentes = (len(prev_atrasadas) + len(os_atrasadas) +
                       len(prev_semana)    + len(os_semana)    +
                       len(prev_validar)   + len(os_validar))

    return render_template('lider/matinal.html',
                           user=user,
                           saudacao=saudacao,
                           primeiro_nome=primeiro_nome,
                           setor_nomes=setor_nomes,
                           hoje_fmt=hoje_fmt,
                           prev_atrasadas=prev_atrasadas,
                           os_atrasadas=os_atrasadas,
                           prev_semana=prev_semana,
                           os_semana=os_semana,
                           prev_validar=prev_validar,
                           os_validar=os_validar,
                           eq_total=eq_total,
                           total_pendentes=total_pendentes)


@lider_bp.route('/relatorio-setor')
@role_required('lider', 'supervisor', 'gerente', 'admin', 'sgq')
def relatorio_setor():
    user        = get_current_user()
    filtro      = get_user_filtro(user)
    setor_ids   = filtro['setor_ids']   if filtro else []
    setor_nomes = filtro['setor_nomes'] if filtro else []

    agora = datetime.now()
    hoje  = agora.date()
    _dias_pt = ['Segunda-feira', 'Terça-feira', 'Quarta-feira',
                'Quinta-feira', 'Sexta-feira', 'Sábado', 'Domingo']
    hoje_fmt = f"{_dias_pt[agora.weekday()]}, {agora.strftime('%d/%m/%Y')}"

    if setor_ids:
        ph = ','.join('?' * len(setor_ids))
        sf = f' AND e.setor_id IN ({ph})'
        sa = list(setor_ids)
    else:
        sf, sa = '', []

    # ── Manutenções em atraso ─────────────────────────────────────────────────
    prev_atrasadas = query(f"""
        SELECT pp.id, pp.nome, pp.proxima_execucao_data,
               e.codigo, e.nome as eq_nome, s.nome as setor_nome
        FROM planos_preventivos pp
        JOIN equipamentos e ON e.id=pp.equipamento_id
        LEFT JOIN setores s ON s.id=e.setor_id
        WHERE pp.ativo=1
          AND pp.tipo_gatilho IN ('tempo','duplo')
          AND (pp.intervalo_dias IS NULL OR pp.intervalo_dias > 7)
          AND DATE(pp.proxima_execucao_data,'start of month','+1 month') <= DATE('now')
          AND NOT EXISTS (
              SELECT 1 FROM postergacoes pg
              WHERE pg.plano_id=pp.id AND pg.status='aprovada'
                AND pg.novo_prazo >= DATE('now')
          )
          {sf}
        ORDER BY pp.proxima_execucao_data
    """, sa)

    os_atrasadas = query(f"""
        SELECT os.id, os.numero, os.prazo,
               e.codigo as eq_codigo, e.nome as eq_nome, s.nome as setor_nome
        FROM ordens_servico os
        JOIN equipamentos e ON e.id=os.equipamento_id
        LEFT JOIN setores s ON s.id=e.setor_id
        WHERE os.status NOT IN ('validada','cancelada')
          AND os.prazo IS NOT NULL
          AND DATE(os.prazo,'start of month','+1 month','-1 day') < DATE('now')
          {sf}
        ORDER BY os.prazo
    """, sa)

    # ── Pendentes de verificação ───────────────────────────────────────────────
    prev_validar = query(f"""
        SELECT ep.id, ep.data_execucao, pp.nome as plano_nome,
               e.codigo, e.nome as eq_nome,
               c.nome as executor_nome, s.nome as setor_nome
        FROM execucoes_preventivas ep
        JOIN planos_preventivos pp ON pp.id=ep.plano_id
        JOIN equipamentos e ON e.id=pp.equipamento_id
        LEFT JOIN colaboradores c ON c.id=ep.executor_id
        LEFT JOIN setores s ON s.id=e.setor_id
        WHERE ep.status='executada'
          {sf}
        ORDER BY ep.data_execucao, ep.criado_em
    """, sa)

    os_validar = query(f"""
        SELECT os.id, os.numero, os.data_execucao,
               e.codigo as eq_codigo, e.nome as eq_nome,
               c.nome as executor_nome, s.nome as setor_nome
        FROM ordens_servico os
        JOIN equipamentos e ON e.id=os.equipamento_id
        LEFT JOIN colaboradores c ON c.id=os.executor_id
        LEFT JOIN setores s ON s.id=e.setor_id
        WHERE os.status='executada'
          {sf}
        ORDER BY os.data_execucao
    """, sa)

    # ── Manutenções deste mês ─────────────────────────────────────────────────
    prev_mes = query(f"""
        SELECT pp.id, pp.nome, pp.proxima_execucao_data,
               e.codigo, e.nome as eq_nome, s.nome as setor_nome
        FROM planos_preventivos pp
        JOIN equipamentos e ON e.id=pp.equipamento_id
        LEFT JOIN setores s ON s.id=e.setor_id
        WHERE pp.ativo=1
          AND pp.tipo_gatilho IN ('tempo','duplo')
          AND (pp.intervalo_dias IS NULL OR pp.intervalo_dias > 7)
          AND strftime('%Y-%m', pp.proxima_execucao_data) = strftime('%Y-%m', 'now')
          {sf}
        ORDER BY pp.proxima_execucao_data
    """, sa)

    os_mes = query(f"""
        SELECT os.id, os.numero, os.prazo,
               e.codigo as eq_codigo, e.nome as eq_nome, s.nome as setor_nome
        FROM ordens_servico os
        JOIN equipamentos e ON e.id=os.equipamento_id
        LEFT JOIN setores s ON s.id=e.setor_id
        WHERE os.status NOT IN ('validada','cancelada')
          AND os.prazo IS NOT NULL
          AND strftime('%Y-%m', os.prazo) = strftime('%Y-%m', 'now')
          {sf}
        ORDER BY os.prazo
    """, sa)

    # ── Todos os planos ativos do setor (visão geral) ───────────────────────
    todos_planos = query(f"""
        SELECT pp.id, pp.nome, pp.proxima_execucao_data,
               pp.tipo_gatilho, pp.intervalo_dias, pp.intervalo_horas,
               pp.manutencao_externa,
               e.codigo, e.nome as eq_nome, s.nome as setor_nome,
               c.nome as executor_nome
        FROM planos_preventivos pp
        JOIN equipamentos e ON e.id=pp.equipamento_id
        LEFT JOIN setores s ON s.id=e.setor_id
        LEFT JOIN colaboradores c ON c.id=pp.executor_id
        WHERE pp.ativo=1 {sf}
        ORDER BY e.codigo, pp.proxima_execucao_data
    """, sa)

    # ── Próximas manutenções externas ─────────────────────────────────────────
    externas_raw = query(f"""
        SELECT pp.id, pp.nome, pp.proxima_execucao_data,
               pp.intervalo_dias, pp.fornecedor,
               e.codigo, e.nome as eq_nome, s.nome as setor_nome
        FROM planos_preventivos pp
        JOIN equipamentos e ON e.id=pp.equipamento_id
        LEFT JOIN setores s ON s.id=e.setor_id
        WHERE pp.ativo=1 AND pp.manutencao_externa=1
          AND pp.tipo_gatilho IN ('tempo','duplo')
          {sf}
        ORDER BY pp.proxima_execucao_data
    """, sa)

    externas = []
    for p in externas_raw:
        row = dict(p)
        if p['proxima_execucao_data']:
            prox = datetime.strptime(p['proxima_execucao_data'][:10], '%Y-%m-%d').date()
            row['dias_restantes'] = (prox - hoje).days
            row['data_prevista']  = prox
        else:
            row['dias_restantes'] = None
            row['data_prevista']  = None
        externas.append(row)
    externas.sort(key=lambda x: x['dias_restantes'] if x['dias_restantes'] is not None else 9999)

    return render_template('lider/relatorio_setor.html',
        user=user, setor_nomes=setor_nomes, hoje=hoje, hoje_fmt=hoje_fmt,
        prev_atrasadas=prev_atrasadas, os_atrasadas=os_atrasadas,
        prev_validar=prev_validar, os_validar=os_validar,
        prev_mes=prev_mes, os_mes=os_mes,
        externas=externas, todos_planos=todos_planos)


@lider_bp.route('/relatorio/projecao')
@role_required('gerente', 'admin')
def relatorio_projecao():
    from datetime import date as _date

    user  = get_current_user()
    agora = datetime.now()

    MESES_PT = ['Janeiro','Fevereiro','Março','Abril','Maio','Junho',
                'Julho','Agosto','Setembro','Outubro','Novembro','Dezembro']

    tipo = request.args.get('tipo', 'mensal')
    try:
        ano = int(request.args.get('ano', agora.year))
    except (ValueError, TypeError):
        ano = agora.year
    try:
        mes = int(request.args.get('mes', agora.month))
        if not 1 <= mes <= 12:
            mes = agora.month
    except (ValueError, TypeError):
        mes = agora.month
    custo_hora_str = (request.args.get('custo_hora') or '').replace(',', '.').strip()
    try:
        custo_hora = float(custo_hora_str) if custo_hora_str else None
    except ValueError:
        custo_hora = None

    hoje_fmt = agora.strftime('%d/%m/%Y %H:%M')

    def _project_plans_per_month(plans, target_ano):
        """
        Para cada plano ativo (intervalo_dias > 7), calcula em quais meses
        do ano target_ano ele estará previsto, com base no intervalo_dias
        e na proxima_execucao_data como referência.
        Retorna dict mes(1-12) -> lista de dicts com 'data_prevista' (a data
        calculada dentro do mês, não a proxima_execucao_data armazenada).
        """
        month_plans = {m: [] for m in range(1, 13)}
        for plan in plans:
            interval = plan['intervalo_dias']
            ref_str  = plan['proxima_execucao_data']
            if not ref_str:
                continue
            try:
                ref = _date.fromisoformat(ref_str[:10])
            except (ValueError, TypeError):
                continue

            if interval and interval > 7:
                d = ref
                while d.year >= target_ano:
                    d -= timedelta(days=interval)
                while True:
                    d += timedelta(days=interval)
                    if d.year > target_ano:
                        break
                    if d.year == target_ano:
                        entry = dict(plan)
                        entry['data_prevista'] = d.strftime('%Y-%m-%d')
                        month_plans[d.month].append(entry)
            else:
                if ref.year == target_ano:
                    entry = dict(plan)
                    entry['data_prevista'] = ref.strftime('%Y-%m-%d')
                    month_plans[ref.month].append(entry)
        return month_plans

    if tipo == 'anual':
        periodo_str = f'Ano {ano}'

        # Planos ativos com intervalo > 7 dias (exclui diários e semanais)
        all_plans = query(
            "SELECT pp.id, pp.nome, pp.intervalo_dias, pp.proxima_execucao_data,"
            " pp.tempo_estimado_min, pp.manutencao_externa, pp.fornecedor,"
            " e.codigo, e.nome as eq_nome, s.nome as setor_nome, c.nome as executor_nome"
            " FROM planos_preventivos pp"
            " JOIN equipamentos e ON e.id=pp.equipamento_id"
            " LEFT JOIN setores s ON s.id=e.setor_id"
            " LEFT JOIN colaboradores c ON c.id=pp.executor_id"
            " WHERE pp.ativo=1 AND pp.tipo_gatilho IN ('tempo','duplo')"
            " AND (pp.intervalo_dias IS NULL OR pp.intervalo_dias > 7)"
            " ORDER BY pp.nome")

        month_plans = _project_plans_per_month(all_plans, ano)

        # OS executadas por mês (custos reais)
        rows_os = query(
            "SELECT substr(data_execucao,1,7) as mes_str,"
            " COUNT(*) as total_os,"
            " SUM(COALESCE(custo,0)) as total_custo"
            " FROM ordens_servico"
            " WHERE status IN ('executada','validada')"
            " AND substr(data_execucao,1,4)=?"
            " GROUP BY mes_str ORDER BY mes_str",
            (str(ano),))
        os_by_mes = {r['mes_str']: r for r in rows_os}

        meses_data = []
        for m in range(1, 13):
            m_str  = f'{ano}-{m:02d}'
            planos = month_plans[m]
            o      = os_by_mes.get(m_str)
            tp     = len(planos)
            to     = int(o['total_os'] if o else 0)
            tm     = sum(int(p['tempo_estimado_min']) for p in planos if p['tempo_estimado_min'])
            st     = sum(1 for p in planos if not p['tempo_estimado_min'])
            ex     = sum(1 for p in planos if p['manutencao_externa'])
            th     = round(tm / 60, 2)
            ce     = float(o['total_custo'] if o else 0)
            ci     = round(custo_hora * th, 2) if custo_hora else None
            meses_data.append({
                'mes_str': m_str, 'mes_nome': MESES_PT[m - 1],
                'total_prev': tp, 'total_os': to,
                'total_min': tm, 'total_horas': th,
                'sem_tempo': st, 'externas': ex,
                'custo_externo': ce, 'custo_interno': ci,
            })

        ano_total_prev  = sum(m['total_prev']  for m in meses_data)
        ano_total_os    = sum(m['total_os']    for m in meses_data)
        ano_total_min   = sum(m['total_min']   for m in meses_data)
        ano_total_horas = round(ano_total_min / 60, 2)
        ano_sem_tempo   = sum(m['sem_tempo']   for m in meses_data)
        ano_custo_ext   = sum(m['custo_externo'] for m in meses_data)
        ano_custo_int   = round(custo_hora * ano_total_horas, 2) if custo_hora else None

        # Breakdown por executor — acumula todos os meses do ano
        _exec_map_ano = {}
        for m in range(1, 13):
            for p in month_plans[m]:
                nome_exec = p.get('executor_nome') or 'Não designado'
                if nome_exec not in _exec_map_ano:
                    _exec_map_ano[nome_exec] = {'count': 0, 'total_min': 0, 'sem_tempo': 0}
                _exec_map_ano[nome_exec]['count'] += 1
                if p.get('tempo_estimado_min'):
                    _exec_map_ano[nome_exec]['total_min'] += int(p['tempo_estimado_min'])
                else:
                    _exec_map_ano[nome_exec]['sem_tempo'] += 1
        exec_breakdown = sorted(
            [{'nome': k,
              'count': v['count'],
              'total_min': v['total_min'],
              'total_horas': round(v['total_min'] / 60, 2),
              'sem_tempo': v['sem_tempo'],
              'custo_interno': round(custo_hora * round(v['total_min'] / 60, 2), 2) if custo_hora else None}
             for k, v in _exec_map_ano.items()],
            key=lambda x: (x['nome'] == 'Não designado', x['nome'].lower())
        )

        return render_template('lider/relatorio_projecao.html',
            user=user, tipo='anual', ano=ano, mes=mes, periodo_str=periodo_str,
            hoje_fmt=hoje_fmt, MESES_PT=MESES_PT,
            meses_data=meses_data,
            ano_total_prev=ano_total_prev, ano_total_os=ano_total_os,
            ano_total_min=ano_total_min, ano_total_horas=ano_total_horas,
            ano_sem_tempo=ano_sem_tempo,
            ano_custo_ext=ano_custo_ext, ano_custo_int=ano_custo_int,
            custo_hora=custo_hora,
            exec_breakdown=exec_breakdown,
            proj_min=ano_total_min, proj_sem_tempo=ano_sem_tempo,
            proj_horas=ano_total_horas,
            proj_custo_int=ano_custo_int)

    # ── Visão mensal ─────────────────────────────────────────────────────────
    periodo_str = f'{MESES_PT[mes - 1]} / {ano}'
    mes_str     = f'{ano}-{mes:02d}'

    exec_prev = query(
        "SELECT ep.id, ep.data_execucao, ep.status, ep.empresa_executante,"
        " pp.nome as plano_nome, pp.tempo_estimado_min, pp.manutencao_externa,"
        " e.codigo, e.nome as eq_nome, s.nome as setor_nome, c.nome as executor_nome"
        " FROM execucoes_preventivas ep"
        " JOIN planos_preventivos pp ON pp.id=ep.plano_id"
        " JOIN equipamentos e ON e.id=pp.equipamento_id"
        " LEFT JOIN setores s ON s.id=e.setor_id"
        " LEFT JOIN colaboradores c ON c.id=ep.executor_id"
        " WHERE ep.status IN ('executada','validada')"
        " AND substr(ep.data_execucao,1,7)=?"
        " ORDER BY ep.data_execucao, pp.nome",
        (mes_str,))

    exec_os = query(
        "SELECT os.id, os.numero, os.data_execucao, os.tipo, os.custo, os.status,"
        " e.codigo, e.nome as eq_nome, s.nome as setor_nome, c.nome as executor_nome"
        " FROM ordens_servico os"
        " JOIN equipamentos e ON e.id=os.equipamento_id"
        " LEFT JOIN setores s ON s.id=e.setor_id"
        " LEFT JOIN colaboradores c ON c.id=os.executor_id"
        " WHERE os.status IN ('executada','validada')"
        " AND substr(os.data_execucao,1,7)=?"
        " ORDER BY os.data_execucao, os.numero",
        (mes_str,))

    # Projeção mensal: usa a mesma lógica de intervalo para pegar planos
    # cujo ciclo cai neste mês, não apenas os que têm proxima_execucao_data no mês
    all_plans_mensal = query(
        "SELECT pp.id, pp.nome, pp.intervalo_dias, pp.proxima_execucao_data,"
        " pp.tempo_estimado_min, pp.manutencao_externa, pp.fornecedor,"
        " e.codigo, e.nome as eq_nome, s.nome as setor_nome, c.nome as executor_nome"
        " FROM planos_preventivos pp"
        " JOIN equipamentos e ON e.id=pp.equipamento_id"
        " LEFT JOIN setores s ON s.id=e.setor_id"
        " LEFT JOIN colaboradores c ON c.id=pp.executor_id"
        " WHERE pp.ativo=1 AND pp.tipo_gatilho IN ('tempo','duplo')"
        " AND (pp.intervalo_dias IS NULL OR pp.intervalo_dias > 7)"
        " ORDER BY pp.proxima_execucao_data, pp.nome")

    month_plans_mensal = _project_plans_per_month(all_plans_mensal, ano)
    plan_list = month_plans_mensal[mes]

    prev_list = list(exec_prev)
    os_list   = list(exec_os)

    total_prev = len(prev_list)
    total_os   = len(os_list)

    min_com_tempo = sum(int(r['tempo_estimado_min']) for r in prev_list if r['tempo_estimado_min'])
    sem_tempo     = sum(1 for r in prev_list if not r['tempo_estimado_min'])
    horas_exec    = round(min_com_tempo / 60, 2)
    custo_externo = sum(float(r['custo'] or 0) for r in os_list)
    custo_interno = round(custo_hora * horas_exec, 2) if custo_hora else None

    proj_min       = sum(int(r['tempo_estimado_min']) for r in plan_list if r['tempo_estimado_min'])
    proj_sem_tempo = sum(1 for r in plan_list if not r['tempo_estimado_min'])
    proj_horas     = round(proj_min / 60, 2)
    proj_custo_int = round(custo_hora * proj_horas, 2) if custo_hora else None

    # Tempo projetado por executor
    _exec_map = {}
    for p in plan_list:
        nome_exec = p.get('executor_nome') or 'Não designado'
        if nome_exec not in _exec_map:
            _exec_map[nome_exec] = {'count': 0, 'total_min': 0, 'sem_tempo': 0}
        _exec_map[nome_exec]['count'] += 1
        if p.get('tempo_estimado_min'):
            _exec_map[nome_exec]['total_min'] += int(p['tempo_estimado_min'])
        else:
            _exec_map[nome_exec]['sem_tempo'] += 1
    exec_breakdown = sorted(
        [{'nome': k,
          'count': v['count'],
          'total_min': v['total_min'],
          'total_horas': round(v['total_min'] / 60, 2),
          'sem_tempo': v['sem_tempo'],
          'custo_interno': round(custo_hora * round(v['total_min'] / 60, 2), 2) if custo_hora else None}
         for k, v in _exec_map.items()],
        key=lambda x: (x['nome'] == 'Não designado', x['nome'].lower())
    )

    return render_template('lider/relatorio_projecao.html',
        user=user, tipo='mensal', ano=ano, mes=mes,
        periodo_str=periodo_str, mes_str=mes_str, hoje_fmt=hoje_fmt, MESES_PT=MESES_PT,
        exec_prev=prev_list, exec_os=os_list, plan_prev=plan_list,
        total_prev=total_prev, total_os=total_os,
        min_com_tempo=min_com_tempo, sem_tempo=sem_tempo,
        horas_exec=horas_exec, custo_externo=custo_externo, custo_interno=custo_interno,
        custo_hora=custo_hora,
        proj_min=proj_min, proj_sem_tempo=proj_sem_tempo,
        proj_horas=proj_horas, proj_custo_int=proj_custo_int,
        exec_breakdown=exec_breakdown)


@lider_bp.route('/extrato-manutencao')
@login_required
def extrato_manutencao():
    from datetime import date as _date

    user        = get_current_user()
    filtro      = get_user_filtro(user)
    setor_ids   = filtro['setor_ids']   if filtro else []
    setor_nomes = filtro['setor_nomes'] if filtro else []

    agora = datetime.now()
    MESES_PT = ['Janeiro','Fevereiro','Março','Abril','Maio','Junho',
                'Julho','Agosto','Setembro','Outubro','Novembro','Dezembro']

    tipo = request.args.get('tipo', 'mensal')
    try:
        ano = int(request.args.get('ano', agora.year))
    except (ValueError, TypeError):
        ano = agora.year
    try:
        mes = int(request.args.get('mes', agora.month))
        if not 1 <= mes <= 12:
            mes = agora.month
    except (ValueError, TypeError):
        mes = agora.month

    if setor_ids:
        ph = ','.join('?' * len(setor_ids))
        sf = f' AND e.setor_id IN ({ph})'
        sa = list(setor_ids)
    else:
        sf, sa = '', []

    hoje_fmt     = agora.strftime('%d/%m/%Y %H:%M')
    mes_corrente = agora.strftime('%Y-%m')

    # ── Projeção por intervalo (mesma lógica do relatorio_projecao) ──────────
    def _project_plans_per_month(plans, target_ano):
        month_plans = {m: [] for m in range(1, 13)}
        for plan in plans:
            interval = plan['intervalo_dias']
            ref_str  = plan['proxima_execucao_data']
            if not ref_str:
                continue
            try:
                ref = _date.fromisoformat(ref_str[:10])
            except (ValueError, TypeError):
                continue
            if interval and interval > 7:
                d = ref
                while d.year >= target_ano:
                    d -= timedelta(days=interval)
                while True:
                    d += timedelta(days=interval)
                    if d.year > target_ano:
                        break
                    if d.year == target_ano:
                        entry = dict(plan)
                        entry['data_prevista'] = d.strftime('%Y-%m-%d')
                        month_plans[d.month].append(entry)
            else:
                if ref.year == target_ano:
                    entry = dict(plan)
                    entry['data_prevista'] = ref.strftime('%Y-%m-%d')
                    month_plans[ref.month].append(entry)
        return month_plans

    # ── Busca todos os planos ativos do setor (sem filtro de data) ───────────
    all_plans = query(f"""
        SELECT pp.id, pp.nome, pp.proxima_execucao_data,
               pp.tipo_gatilho, pp.intervalo_dias, pp.manutencao_externa,
               pp.fornecedor, pp.tempo_estimado_min,
               e.id as eq_id, e.codigo, e.nome as eq_nome,
               s.nome as setor_nome, c.nome as executor_nome
        FROM planos_preventivos pp
        JOIN equipamentos e ON e.id=pp.equipamento_id
        LEFT JOIN setores s ON s.id=e.setor_id
        LEFT JOIN colaboradores c ON c.id=pp.executor_id
        WHERE pp.ativo=1
          AND pp.tipo_gatilho IN ('tempo','duplo')
          AND (pp.intervalo_dias IS NULL OR pp.intervalo_dias > 7)
          {sf}
        ORDER BY e.codigo, e.nome, pp.nome
    """, sa)

    # Projeta ocorrências de cada plano nos meses do ano
    month_plans = _project_plans_per_month(all_plans, ano)

    # IDs de todos os planos projetados no ano
    all_plan_ids = list({p['id'] for m_list in month_plans.values() for p in m_list})

    # Execuções registradas no ano (chave: plano_id + mês de execução)
    execs_por_plano_mes = {}
    if all_plan_ids:
        ph_ep = ','.join('?' * len(all_plan_ids))
        for ex in query(f"""
            SELECT ep.plano_id, ep.id, ep.data_execucao, ep.status,
                   substr(ep.data_execucao,1,7) as mes_str,
                   c.nome as executor_real
            FROM execucoes_preventivas ep
            LEFT JOIN colaboradores c ON c.id=ep.executor_id
            WHERE ep.plano_id IN ({ph_ep})
              AND substr(ep.data_execucao,1,4)=?
            ORDER BY ep.data_execucao DESC
        """, all_plan_ids + [str(ano)]):
            key = (ex['plano_id'], ex['mes_str'])
            if key not in execs_por_plano_mes:
                execs_por_plano_mes[key] = ex

    def _build_eq_map(planos_m, m_str):
        eq_map = {}
        for p in planos_m:
            eid = p['eq_id']
            if eid not in eq_map:
                eq_map[eid] = {'eq_id': eid, 'codigo': p['codigo'],
                                'eq_nome': p['eq_nome'], 'setor_nome': p['setor_nome'],
                                'planos': []}
            row = dict(p)
            ex  = execs_por_plano_mes.get((p['id'], m_str))
            row['execucao'] = ex
            if ex:
                row['status_calc'] = ex['status']
            elif m_str < mes_corrente:
                row['status_calc'] = 'atrasado'
            else:
                row['status_calc'] = 'programado'
            eq_map[eid]['planos'].append(row)
        return sorted(eq_map.values(), key=lambda x: x['codigo'])

    # ── Visão mensal ─────────────────────────────────────────────────────────
    if tipo == 'mensal':
        mes_str     = f'{ano}-{mes:02d}'
        periodo_str = f'{MESES_PT[mes - 1]} / {ano}'

        planos_mes       = month_plans[mes]
        equipamentos_list = _build_eq_map(planos_mes, mes_str)
        total_planos      = len(planos_mes)
        total_exec        = sum(1 for p in planos_mes if (p['id'], mes_str) in execs_por_plano_mes)
        total_atraso      = sum(1 for eq in equipamentos_list
                                for p in eq['planos'] if p['status_calc'] == 'atrasado')

        return render_template('lider/extrato_manutencao.html',
            user=user, tipo='mensal', ano=ano, mes=mes,
            periodo_str=periodo_str, mes_str=mes_str, hoje_fmt=hoje_fmt,
            MESES_PT=MESES_PT, setor_nomes=setor_nomes,
            equipamentos_list=equipamentos_list,
            total_planos=total_planos, total_exec=total_exec, total_atraso=total_atraso)

    # ── Visão anual ──────────────────────────────────────────────────────────
    periodo_str = f'Ano {ano}'
    meses_data  = []
    for m in range(1, 13):
        m_str    = f'{ano}-{m:02d}'
        planos_m = month_plans[m]
        if not planos_m:
            continue
        equipamentos  = _build_eq_map(planos_m, m_str)
        total_m_exec  = sum(1 for p in planos_m if (p['id'], m_str) in execs_por_plano_mes)
        meses_data.append({
            'mes': m, 'mes_str': m_str, 'mes_nome': MESES_PT[m - 1],
            'equipamentos': equipamentos,
            'total': len(planos_m),
            'total_exec': total_m_exec,
        })

    total_planos = sum(md['total']      for md in meses_data)
    total_exec   = sum(md['total_exec'] for md in meses_data)

    return render_template('lider/extrato_manutencao.html',
        user=user, tipo='anual', ano=ano, mes=mes,
        periodo_str=periodo_str, hoje_fmt=hoje_fmt,
        MESES_PT=MESES_PT, setor_nomes=setor_nomes,
        meses_data=meses_data,
        total_planos=total_planos, total_exec=total_exec, total_atraso=0)


@lider_bp.route('/relatorio-executor')
@login_required
def relatorio_executor():
    """Relatório mensal do executor: planos preventivos (mensais ou maiores) dos
    equipamentos onde ele é o executor designado, agrupados por setor e equipamento."""
    MESES_PT = ['Janeiro','Fevereiro','Março','Abril','Maio','Junho',
                'Julho','Agosto','Setembro','Outubro','Novembro','Dezembro']

    user   = get_current_user()
    filtro = get_user_filtro(user)

    col = query("SELECT id, nome FROM colaboradores WHERE usuario_id=?", (user['id'],), one=True)
    executor_id = request.args.get('executor_id', type=int)

    # Admin/SGQ podem escolher qualquer executor via parâmetro; demais usuários
    # só veem o próprio relatório (o colaborador vinculado ao próprio usuário).
    if user['papel'] not in ('admin', 'sgq'):
        executor_id = col['id'] if col else None

    executores = []
    if user['papel'] in ('admin', 'sgq'):
        executores = query("""
            SELECT DISTINCT c.id, c.nome FROM colaboradores c
            WHERE c.ativo=1 AND (
                c.id IN (SELECT executor_id FROM planos_preventivos WHERE executor_id IS NOT NULL)
                OR c.id IN (SELECT colaborador_id FROM plano_executores)
            )
            ORDER BY c.nome
        """)
        if executor_id is None and executores:
            executor_id = executores[0]['id']

    executor_nome = None
    if executor_id:
        c = query("SELECT nome FROM colaboradores WHERE id=?", (executor_id,), one=True)
        executor_nome = c['nome'] if c else None
    elif col:
        executor_nome = col['nome']

    agora = datetime.now()
    try:
        ano = int(request.args.get('ano', agora.year))
    except (ValueError, TypeError):
        ano = agora.year
    try:
        mes = int(request.args.get('mes', agora.month))
        if not 1 <= mes <= 12:
            mes = agora.month
    except (ValueError, TypeError):
        mes = agora.month
    periodo_str = f'{MESES_PT[mes - 1]} / {ano}'
    hoje_fmt    = agora.strftime('%d/%m/%Y %H:%M')

    setores_agrupados = []
    tipos_agrupados = []
    total_planos = 0

    if executor_id:
        from datetime import date as _date
        import re as _re

        planos = query("""
            SELECT pp.id, pp.nome, pp.descricao, pp.tipo_gatilho, pp.intervalo_dias,
                   pp.proxima_execucao_data, pp.manutencao_externa, pp.fornecedor,
                   e.id as eq_id, e.codigo, e.nome as eq_nome,
                   s.id as setor_id, s.nome as setor_nome
            FROM planos_preventivos pp
            JOIN equipamentos e ON e.id=pp.equipamento_id
            LEFT JOIN setores s ON s.id=e.setor_id
            WHERE pp.ativo=1
              AND e.status='ativo'
              AND pp.tipo_gatilho IN ('tempo','duplo')
              AND (pp.intervalo_dias IS NULL OR pp.intervalo_dias > 7)
              AND (pp.executor_id=? OR EXISTS (
                    SELECT 1 FROM plano_executores pe
                    WHERE pe.plano_id=pp.id AND pe.colaborador_id=?))
            ORDER BY s.nome, e.codigo, e.nome, pp.nome
        """, (executor_id, executor_id))

        # Projeta cada plano para o mês/ano selecionado, a partir da próxima
        # execução prevista e do intervalo (mesma lógica de extrato_manutencao).
        planos_do_mes = []
        for p in planos:
            ref_str = p['proxima_execucao_data']
            if not ref_str:
                continue
            try:
                ref = _date.fromisoformat(ref_str[:10])
            except (ValueError, TypeError):
                continue
            interval = p['intervalo_dias']
            if interval:
                d = ref
                while d.year > ano or (d.year == ano and d.month > mes):
                    d -= timedelta(days=interval)
                while d.year < ano or (d.year == ano and d.month < mes):
                    d += timedelta(days=interval)
                if d.year == ano and d.month == mes:
                    planos_do_mes.append(dict(p))
            elif ref.year == ano and ref.month == mes:
                planos_do_mes.append(dict(p))

        # Checklist de cada plano (itens exibidos em fonte menor, sob o nome do plano)
        plan_ids = [p['id'] for p in planos_do_mes]
        checklist_map = {}
        if plan_ids:
            ph = ','.join('?' * len(plan_ids))
            for row in query(
                f"SELECT plano_id, item FROM plano_checklist WHERE plano_id IN ({ph}) ORDER BY plano_id, ordem",
                plan_ids
            ):
                checklist_map.setdefault(row['plano_id'], []).append(row['item'])
        for p in planos_do_mes:
            p['checklist'] = checklist_map.get(p['id'], [])
            if p.get('descricao') in (None, '', 'None'):
                p['descricao'] = None

        # Nome-base do equipamento (sem números/códigos finais), usado para
        # detectar tipos recorrentes que se repetem em vários setores
        # (ex.: Talha, Aparelho de Solda, Exaustor).
        def _tipo_base(nome):
            n = (nome or '').strip()
            n2 = _re.sub(r'[\s\-\.]*[\d]+[\d\s\.\-]*$', '', n).strip()
            return (n2 or n).upper()

        eq_ids_por_tipo = {}
        for p in planos_do_mes:
            tipo = _tipo_base(p['eq_nome'])
            eq_ids_por_tipo.setdefault(tipo, set()).add(p['eq_id'])

        tipos_recorrentes = {t for t, ids in eq_ids_por_tipo.items() if len(ids) > 1}

        from collections import OrderedDict

        # ── Equipamentos únicos: agrupados por setor → equipamento ──────────
        setores_map = OrderedDict()
        # ── Equipamentos recorrentes (talha, solda, exaustor, ...): tipo → setor → equipamento
        tipos_map = OrderedDict()

        for p in planos_do_mes:
            tipo = _tipo_base(p['eq_nome'])
            eid  = p['eq_id']
            sid  = p['setor_id'] or 0
            setor_nome = p['setor_nome'] or 'Sem setor'

            if tipo in tipos_recorrentes:
                if tipo not in tipos_map:
                    tipos_map[tipo] = {'tipo_nome': tipo, 'setores': OrderedDict()}
                t_setores = tipos_map[tipo]['setores']
                if sid not in t_setores:
                    t_setores[sid] = {'setor_nome': setor_nome, 'equipamentos': OrderedDict()}
                eq_map = t_setores[sid]['equipamentos']
            else:
                if sid not in setores_map:
                    setores_map[sid] = {'setor_nome': setor_nome, 'equipamentos': OrderedDict()}
                eq_map = setores_map[sid]['equipamentos']

            if eid not in eq_map:
                eq_map[eid] = {'codigo': p['codigo'], 'eq_nome': p['eq_nome'], 'planos': []}
            eq_map[eid]['planos'].append(p)
            total_planos += 1

        for s in setores_map.values():
            s['equipamentos'] = list(s['equipamentos'].values())
        setores_agrupados = list(setores_map.values())

        for t in tipos_map.values():
            for s in t['setores'].values():
                s['equipamentos'] = list(s['equipamentos'].values())
            t['setores'] = list(t['setores'].values())
        tipos_agrupados = list(tipos_map.values())

    return render_template('lider/relatorio_executor.html',
        user=user, ano=ano, mes=mes, periodo_str=periodo_str, hoje_fmt=hoje_fmt,
        MESES_PT=MESES_PT, executor_id=executor_id, executor_nome=executor_nome,
        executores=executores, setores_agrupados=setores_agrupados,
        tipos_agrupados=tipos_agrupados, total_planos=total_planos)
