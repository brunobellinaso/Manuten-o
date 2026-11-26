"""Dashboard de indicadores — KPIs, gráficos Chart.js, filtros"""
import json
from datetime import datetime, timedelta
from pathlib import Path
from flask import Blueprint, render_template, request, jsonify
from modules.db import query
from modules.auth import login_required, get_user_filtro, get_current_user, sql_setor_filter
from modules.os.drive_scans import aplicar_links_drive

dashboard_bp = Blueprint('dashboard', __name__)
PURCHASES_FILE = Path(__file__).resolve().parents[4] / 'apps' / 'Sistema_Integrado_Portatil' / 'data' / 'compras' / 'relatorio_compras.json'


def compras_estado():
    if not PURCHASES_FILE.exists():
        return {'uploads': {}, 'records': [], 'updated_at': None}
    try:
        with PURCHASES_FILE.open('r', encoding='utf-8') as fh:
            data = json.load(fh)
    except (OSError, json.JSONDecodeError):
        return {'uploads': {}, 'records': [], 'updated_at': None}
    data.setdefault('uploads', {})
    data.setdefault('records', [])
    return data


def compra_numero(valor):
    if valor is None:
        return 0.0
    if isinstance(valor, (int, float)):
        return float(valor)
    texto = str(valor).strip().replace('R$', '').replace(' ', '')
    if ',' in texto:
        texto = texto.replace('.', '').replace(',', '.')
    try:
        return float(texto)
    except ValueError:
        return 0.0


def compra_data(valor):
    if not valor:
        return ''
    texto = str(valor).strip()
    if 'T' in texto:
        texto = texto.split('T', 1)[0]
    for formato in ('%Y-%m-%d', '%Y-%m-%d %H:%M:%S', '%d/%m/%Y', '%d/%m/%Y %H:%M', '%d/%m/%Y %H:%M:%S'):
        try:
            return datetime.strptime(texto, formato).strftime('%Y-%m-%d')
        except ValueError:
            pass
    if '/' in texto[:10]:
        partes = texto[:10].split('/')
        if len(partes) == 3 and all(p.isdigit() for p in partes):
            dia, mes, ano = partes
            return f'{ano.zfill(4)}-{mes.zfill(2)}-{dia.zfill(2)}'
    return texto[:10]


def compra_valor(row):
    return compra_numero(row.get('valor_item') or row.get('valor_total') or row.get('valor_total_cotado'))


def compra_lista_unica(rows, *campos):
    vistos = set()
    saida = []
    for row in rows:
        valor = next((str(row.get(c) or '').strip() for c in campos if str(row.get(c) or '').strip()), '')
        if valor and valor not in vistos:
            vistos.add(valor)
            saida.append({'valor': valor, 'label': valor})
    return sorted(saida, key=lambda item: item['label'].upper())


def periodo_datas(periodo, fabrica='', setor_id=''):
    hoje = datetime.now()
    if periodo == 'mes':
        inicio = hoje.replace(day=1).strftime('%Y-%m-%d')
    elif periodo == 'trimestre':
        inicio = (hoje - timedelta(days=90)).strftime('%Y-%m-%d')
    elif periodo == 'ano':
        inicio = hoje.replace(month=1, day=1).strftime('%Y-%m-%d')
    elif periodo == 'semestre':
        inicio = (hoje - timedelta(days=180)).strftime('%Y-%m-%d')
    else:
        inicio = (hoje - timedelta(days=365)).strftime('%Y-%m-%d')
    return inicio, hoje.strftime('%Y-%m-%d')


@dashboard_bp.route('/')
@login_required
def index():
    user = get_current_user()
    filtro_usuario = get_user_filtro(user)

    periodo = request.args.get('periodo', 'ano')
    inicio, fim = periodo_datas(periodo)
    inicio_param = request.args.get('inicio', '').strip()
    fim_param = request.args.get('fim', '').strip()
    try:
        if inicio_param and fim_param:
            datetime.strptime(inicio_param, '%Y-%m-%d')
            datetime.strptime(fim_param, '%Y-%m-%d')
            inicio, fim = inicio_param, fim_param
    except ValueError:
        inicio_param = fim_param = ''
    hoje = datetime.now().strftime('%Y-%m-%d')

    # O dashboard não possui mais filtro manual de setor.
    if filtro_usuario:
        fabrica = ''
        setor_id = ''
        filtro_sql, args_base = sql_setor_filter(filtro_usuario)
    else:
        fabrica = ''
        setor_id = ''
        filtro_sql = ''
        args_base = []

    def args_periodo(*extras):
        return [inicio, fim] + args_base + list(extras)

    # ── KPIs ──
    kpis = query(f"""
        SELECT
            COUNT(*) as total_os,
            SUM(CASE WHEN os.status NOT IN ('validada') THEN 1 ELSE 0 END) as abertas,
            SUM(CASE WHEN os.status='validada' THEN 1 ELSE 0 END) as concluidas,
            SUM(CASE WHEN os.status NOT IN ('validada') AND os.prazo IS NOT NULL
                AND DATE(os.prazo,'start of month','+1 month','-1 day') < ? THEN 1 ELSE 0 END) as atrasadas,
            SUM(CASE WHEN os.tipo='preventiva' THEN 1 ELSE 0 END) as preventivas,
            SUM(CASE WHEN os.tipo='corretiva' THEN 1 ELSE 0 END) as corretivas,
            SUM(CASE WHEN os.status='executada' THEN 1 ELSE 0 END) as aguard_validacao,
            COALESCE(SUM(os.custo), 0) as custo_total
        FROM ordens_servico os
        JOIN equipamentos e ON e.id=os.equipamento_id
        WHERE DATE(os.data_abertura) BETWEEN ? AND ?
          {filtro_sql}
    """, [hoje, inicio, fim] + args_base, one=True)

    # MTTR (Mean Time To Repair) — só OS corretivas validadas no período
    mttr = query(f"""
        SELECT AVG(JULIANDAY(os.data_execucao) - JULIANDAY(os.data_abertura)) as mttr
        FROM ordens_servico os
        JOIN equipamentos e ON e.id=os.equipamento_id
        WHERE os.status='validada'
          AND os.tipo='corretiva'
          AND os.data_execucao IS NOT NULL
          AND DATE(os.data_abertura) BETWEEN ? AND ?
          {filtro_sql}
    """, [inicio, fim] + args_base, one=True)

    # MTBF global (histórico completo, equipamentos com ≥ 2 OS corretivas)
    mtbf = query(f"""
        SELECT AVG(mtbf_eq) as mtbf, COUNT(*) as n_eq
        FROM (
            SELECT
                (JULIANDAY(MAX(os.data_abertura)) - JULIANDAY(MIN(os.data_abertura))) /
                CAST(COUNT(*) - 1 AS REAL) as mtbf_eq
            FROM ordens_servico os
            JOIN equipamentos e ON e.id=os.equipamento_id
            WHERE os.tipo='corretiva'
              AND os.data_abertura IS NOT NULL
              {filtro_sql}
            GROUP BY os.equipamento_id
            HAVING COUNT(*) >= 2
        )
    """, args_base, one=True)

    # MTBF por equipamento — top 10 mais críticos (menor intervalo entre falhas)
    mtbf_equip = query(f"""
        SELECT e.codigo, e.nome,
               COUNT(*) as n_corr,
               ROUND(
                   (JULIANDAY(MAX(os.data_abertura)) - JULIANDAY(MIN(os.data_abertura))) /
                   CAST(COUNT(*) - 1 AS REAL)
               , 1) as mtbf_dias,
               MAX(os.data_abertura) as ultima_falha
        FROM ordens_servico os
        JOIN equipamentos e ON e.id=os.equipamento_id
        WHERE os.tipo='corretiva'
          AND os.data_abertura IS NOT NULL
          {filtro_sql}
        GROUP BY os.equipamento_id
        HAVING COUNT(*) >= 2
        ORDER BY mtbf_dias ASC
        LIMIT 10
    """, args_base)

    # Cumprimento preventivo
    prev_total = query(f"""
        SELECT COUNT(*) as t,
               SUM(CASE WHEN os.status='validada' THEN 1 ELSE 0 END) as c
        FROM ordens_servico os
        JOIN equipamentos e ON e.id=os.equipamento_id
        WHERE os.tipo='preventiva'
          AND DATE(os.data_abertura) BETWEEN ? AND ?
          {filtro_sql}
    """, [inicio, fim] + args_base, one=True)

    perc_prev = 0
    if prev_total and prev_total['t']:
        perc_prev = round((prev_total['c'] or 0) / prev_total['t'] * 100, 1)

    # ── Gráfico OS por mês ──
    os_mes = query(f"""
        SELECT strftime('%Y-%m', os.data_abertura) as mes,
               COUNT(*) as total,
               SUM(CASE WHEN os.tipo='preventiva' THEN 1 ELSE 0 END) as prev,
               SUM(CASE WHEN os.tipo='corretiva' THEN 1 ELSE 0 END) as corr
        FROM ordens_servico os
        JOIN equipamentos e ON e.id=os.equipamento_id
        WHERE DATE(os.data_abertura) BETWEEN ? AND ?
          {filtro_sql}
        GROUP BY mes ORDER BY mes
    """, [inicio, fim] + args_base)

    # ── Gráfico OS por equipamento (Pareto) ──
    pareto = query(f"""
        SELECT e.codigo || ' - ' || e.nome as equip, COUNT(*) as total
        FROM ordens_servico os
        JOIN equipamentos e ON e.id=os.equipamento_id
        WHERE DATE(os.data_abertura) BETWEEN ? AND ?
          {filtro_sql}
        GROUP BY os.equipamento_id ORDER BY total DESC LIMIT 10
    """, [inicio, fim] + args_base)

    # ── Gráfico OS por setor ──
    por_setor = query(f"""
        SELECT COALESCE(s.nome,'Sem setor') as setor, COUNT(*) as total
        FROM ordens_servico os
        JOIN equipamentos e ON e.id=os.equipamento_id
        LEFT JOIN setores s ON s.id=e.setor_id
        WHERE DATE(os.data_abertura) BETWEEN ? AND ?
          {filtro_sql}
        GROUP BY e.setor_id ORDER BY total DESC
    """, [inicio, fim] + args_base)

    # ── Custo por mês ──
    custo_mes = query(f"""
        SELECT strftime('%Y-%m', os.data_abertura) as mes,
               COALESCE(SUM(os.custo),0) as custo
        FROM ordens_servico os
        JOIN equipamentos e ON e.id=os.equipamento_id
        WHERE DATE(os.data_abertura) BETWEEN ? AND ?
          {filtro_sql}
        GROUP BY mes ORDER BY mes
    """, [inicio, fim] + args_base)

    # Aba Custos: filtros próprios e agrupamento temporal configurável.
    custo_inicio = request.args.get('custo_inicio', inicio).strip() or inicio
    custo_fim = request.args.get('custo_fim', fim).strip() or fim
    def custo_lista_param(nome):
        valores = []
        for valor in request.args.getlist(nome):
            valores.extend(str(valor or '').split(','))
        return [v.strip() for v in valores if v and v.strip()]

    custo_controles = custo_lista_param('custo_controle')
    custo_usuarios = custo_lista_param('custo_usuario')
    custo_situacoes = custo_lista_param('custo_situacao')
    custo_controle = custo_controles[0] if custo_controles else ''
    custo_usuario = custo_usuarios[0] if custo_usuarios else ''
    custo_situacao = custo_situacoes[0] if custo_situacoes else ''
    custo_agrupamento = request.args.get('custo_agrupamento', 'mes').strip().lower()
    if custo_agrupamento not in ('dia', 'semana', 'mes'):
        custo_agrupamento = 'mes'
    custo_where = ["DATE(os.data_abertura) BETWEEN ? AND ?", "COALESCE(os.custo,0) > 0"]
    custo_args = [custo_inicio, custo_fim]
    def add_in_filter(coluna, valores):
        if not valores:
            return
        marks = ','.join('?' for _ in valores)
        custo_where.append(f"{coluna} IN ({marks})")
        custo_args.extend(valores)

    add_in_filter("os.tipo", custo_controles)
    add_in_filter("CAST(os.executor_id AS TEXT)", custo_usuarios)
    add_in_filter("os.status", custo_situacoes)
    custo_where_sql = ' AND '.join(custo_where)
    custo_base = f"""
        FROM ordens_servico os
        JOIN equipamentos e ON e.id=os.equipamento_id
        LEFT JOIN setores s ON s.id=COALESCE(os.setor_id,e.setor_id)
        LEFT JOIN colaboradores c ON c.id=os.executor_id
        WHERE {custo_where_sql}
    """
    custo_resumo = query(f"SELECT COALESCE(SUM(os.custo),0) total, COUNT(*) quantidade {custo_base}", custo_args, one=True)
    custos_controle = query(f"SELECT UPPER(os.tipo) label, SUM(os.custo) total {custo_base} GROUP BY os.tipo ORDER BY total DESC", custo_args)
    custos_usuario = query(f"SELECT COALESCE(c.nome,'Sem usuário') label, SUM(os.custo) total {custo_base} GROUP BY os.executor_id ORDER BY total DESC", custo_args)
    custos_centro = query(f"SELECT COALESCE(s.nome,'Sem centro de custo') label, SUM(os.custo) total {custo_base} GROUP BY COALESCE(os.setor_id,e.setor_id) ORDER BY total DESC", custo_args)
    grupo_expr = {
        'dia': "strftime('%Y-%m-%d',os.data_abertura)",
        'semana': "strftime('%Y-S%W',os.data_abertura)",
        'mes': "strftime('%Y-%m',os.data_abertura)",
    }[custo_agrupamento]
    custos_periodo = query(f"SELECT {grupo_expr} label, SUM(os.custo) total {custo_base} GROUP BY label ORDER BY label", custo_args)
    if custo_agrupamento == 'semana':
        try:
            limite_inicio = datetime.strptime(custo_inicio, '%Y-%m-%d')
            limite_fim = datetime.strptime(custo_fim, '%Y-%m-%d')
        except ValueError:
            limite_inicio = limite_fim = None
        semanas_formatadas = []
        for row in custos_periodo:
            label_original = str(row['label'] or '')
            try:
                ano, semana = label_original.replace('-S', ' ').split()
                inicio_semana = datetime.strptime(f'{ano}-{semana}-1', '%Y-%W-%w')
                fim_semana = inicio_semana + timedelta(days=6)
                if limite_inicio:
                    inicio_semana = max(inicio_semana, limite_inicio)
                if limite_fim:
                    fim_semana = min(fim_semana, limite_fim)
                label = f"Semana {int(semana)} — {inicio_semana:%d/%m/%Y} a {fim_semana:%d/%m/%Y}"
            except (ValueError, TypeError):
                label = label_original
            semanas_formatadas.append({'label': label, 'total': row['total']})
        custos_periodo = semanas_formatadas
    custos_detalhes = query(f"""
        SELECT os.numero, os.data_abertura, os.descricao, UPPER(os.tipo) controle,
               COALESCE(s.nome,'Sem centro de custo') centro_custo,
               COALESCE(NULLIF(os.descricao_execucao,''),os.descricao) item,
               UPPER(COALESCE(os.status,'-')) situacao, COALESCE(c.nome,'-') usuario,
               COALESCE(os.custo,0) valor_unitario, COALESCE(os.custo,0) valor_total
        {custo_base} ORDER BY DATE(os.data_abertura), os.id
    """, custo_args)
    custo_controles_opcoes = query("SELECT DISTINCT tipo valor FROM ordens_servico WHERE COALESCE(custo,0)>0 ORDER BY tipo")
    custo_usuarios_opcoes = query("""SELECT DISTINCT c.id valor,c.nome label FROM ordens_servico os JOIN colaboradores c ON c.id=os.executor_id WHERE COALESCE(os.custo,0)>0 ORDER BY c.nome""")
    custo_situacoes_opcoes = query("SELECT DISTINCT status valor FROM ordens_servico WHERE COALESCE(custo,0)>0 ORDER BY status")

    compras = compras_estado()
    compras_records = [dict(row) for row in compras.get('records', [])]
    if compras_records:
        def dentro_periodo(row):
            data = compra_data(row.get('data_sof') or row.get('data_item') or row.get('data'))
            return (not data or (custo_inicio <= data <= custo_fim))

        def texto_campo(row, *campos):
            return next((str(row.get(c) or '').strip() for c in campos if str(row.get(c) or '').strip()), '')

        compras_filtradas = []
        for row in compras_records:
            data = compra_data(row.get('data_sof') or row.get('data_item') or row.get('data'))
            controle = texto_campo(row, 'controle')
            usuario = texto_campo(row, 'usuario', 'usuario_autorizado', 'usuario_criacao')
            situacao = texto_campo(row, 'situacao', 'situacao_item', 'situacao_sof', 'status')
            if not dentro_periodo(row):
                continue
            if custo_controles and controle not in custo_controles:
                continue
            if custo_usuarios and usuario not in custo_usuarios:
                continue
            if custo_situacoes and situacao not in custo_situacoes:
                continue
            novo = dict(row)
            novo['_data'] = data
            novo['_controle'] = controle or '-'
            novo['_usuario'] = usuario or '-'
            novo['_situacao'] = situacao or '-'
            novo['_centro'] = texto_campo(row, 'centro_custo', 'conta_gerencial') or '-'
            novo['_sof'] = texto_campo(row, 'requisicao', 'solicitacao', 'pedido') or '-'
            novo['_valor'] = compra_valor(row)
            compras_filtradas.append(novo)

        total_compras = sum(row['_valor'] for row in compras_filtradas)
        sofs = sorted({row['_sof'] for row in compras_filtradas if row['_sof'] and row['_sof'] != '-'})
        custo_resumo = {'total': total_compras, 'quantidade': len(sofs)}

        def agrupar(campo):
            grupos = {}
            for row in compras_filtradas:
                label = row.get(campo) or '-'
                grupos[label] = grupos.get(label, 0.0) + row['_valor']
            return [{'label': label, 'total': round(total, 2)} for label, total in sorted(grupos.items(), key=lambda item: item[1], reverse=True) if total]

        custos_controle = agrupar('_controle')
        custos_usuario = agrupar('_usuario')
        custos_centro = agrupar('_centro')
        periodo_grupos = {}
        for row in compras_filtradas:
            data = row['_data'] or 'Sem data'
            if custo_agrupamento == 'dia':
                label = data
            elif custo_agrupamento == 'semana' and data != 'Sem data':
                dt = datetime.strptime(data, '%Y-%m-%d')
                inicio_semana = dt - timedelta(days=dt.weekday())
                fim_semana = inicio_semana + timedelta(days=6)
                try:
                    inicio_semana = max(inicio_semana, datetime.strptime(custo_inicio, '%Y-%m-%d'))
                    fim_semana = min(fim_semana, datetime.strptime(custo_fim, '%Y-%m-%d'))
                except ValueError:
                    pass
                label = f"Semana {int(dt.strftime('%W'))} — {inicio_semana:%d/%m/%Y} a {fim_semana:%d/%m/%Y}"
            else:
                label = data[:7] if data != 'Sem data' else data
            periodo_grupos[label] = periodo_grupos.get(label, 0.0) + row['_valor']
        custos_periodo = [{'label': label, 'total': round(total, 2)} for label, total in sorted(periodo_grupos.items()) if total]

        grupos_sof = {}
        for row in compras_filtradas:
            grupos_sof.setdefault(row['_sof'], []).append(row)
        custos_detalhes = []
        for sof, rows in sorted(grupos_sof.items(), key=lambda item: max((r['_valor'] for r in item[1]), default=0), reverse=True):
            first = rows[0]
            total_sof = sum(r['_valor'] for r in rows)
            custos_detalhes.append({
                'tipo_linha': 'sof', 'numero': sof, 'data_abertura': first['_data'],
                'descricao': texto_campo(first, 'descricao_sof', 'descricao') or '-',
                'controle': first['_controle'], 'centro_custo': first['_centro'], 'valor_total': total_sof,
            })
            for row in rows:
                custos_detalhes.append({
                    'tipo_linha': 'item', 'numero': sof, 'data_abertura': row['_data'],
                    'descricao': texto_campo(first, 'descricao_sof', 'descricao') or '-',
                    'controle': row['_controle'], 'centro_custo': row['_centro'],
                    'usuario': row['_usuario'],
                    'item': texto_campo(
                        row,
                        'descricao_item_sof',
                        'descricao_item',
                        'descricao',
                        'codigo_screw',
                        'item',
                    ) or '-',
                    'situacao': row['_situacao'], 'um': texto_campo(row, 'unidade', 'um') or 'UN',
                    'qtd': compra_numero(row.get('quantidade')),
                    'valor_unitario': compra_numero(row.get('valor_unitario')),
                    'valor_total': row['_valor'],
                })

        custo_controles_opcoes = compra_lista_unica(compras_filtradas, '_controle', 'controle')
        custo_usuarios_opcoes = compra_lista_unica(compras_filtradas, '_usuario', 'usuario', 'usuario_autorizado', 'usuario_criacao')
        custo_situacoes_opcoes = compra_lista_unica(compras_filtradas, '_situacao', 'situacao', 'situacao_item', 'situacao_sof', 'status')
    compras_itens_resumo = compras_filtradas if compras_records else compras_records
    compras_resumo = {
        'total': float(custo_resumo['total'] or 0),
        'sofs': int(custo_resumo['quantidade'] or 0),
        'itens': len([row for row in compras_itens_resumo if compra_valor(row) or row.get('descricao') or row.get('_valor')]),
        'media': (float(custo_resumo['total'] or 0) / max(1, len([row for row in compras_itens_resumo if compra_valor(row) or row.get('descricao') or row.get('_valor')]))),
        'updated_at': compras.get('updated_at') or max((u.get('uploaded_at', '') for u in compras.get('uploads', {}).values()), default=''),
    }

    calendar_events = query("""
        SELECT data_evento, tipo, SUM(total) total, SUM(pendentes) pendentes FROM (
            SELECT DATE(os.data_abertura) data_evento,
                   CASE WHEN os.tipo='preventiva' THEN 'preventiva' ELSE 'corretiva' END tipo,
                   COUNT(*) total,
                   SUM(CASE WHEN LOWER(COALESCE(os.status,'')) IN ('validada','concluída','concluida') THEN 0 ELSE 1 END) pendentes
            FROM ordens_servico os
            WHERE os.data_abertura IS NOT NULL
              AND LOWER(COALESCE(os.tipo,'')) <> 'preventiva'
              AND CAST(strftime('%Y',os.data_abertura) AS INTEGER) BETWEEN 2000 AND 2100
            GROUP BY DATE(os.data_abertura), tipo
            UNION ALL
            SELECT DATE(pp.proxima_execucao_data) data_evento, 'preventiva' tipo,
                   COUNT(*) total, COUNT(*) pendentes
            FROM planos_preventivos pp
            JOIN equipamentos e ON e.id=pp.equipamento_id
            WHERE pp.ativo=1 AND pp.proxima_execucao_data IS NOT NULL
              AND CAST(strftime('%Y',pp.proxima_execucao_data) AS INTEGER) BETWEEN 2000 AND 2100
            GROUP BY DATE(pp.proxima_execucao_data)
            UNION ALL
            SELECT DATE(COALESCE(NULLIF(po.data_reprogramacao,''),NULLIF(po.data_programada,''),NULLIF(po.mes_previsto,''),NULLIF(po.data_realizada,''))) data_evento,
                   'preventiva' tipo, COUNT(*) total,
                   SUM(CASE WHEN LOWER(TRIM(COALESCE(po.status,''))) IN ('realizado','realizada','concluido','concluída','concluida') THEN 0 ELSE 1 END) pendentes
            FROM preventiva_ordens_planilha po
            WHERE COALESCE(NULLIF(po.data_reprogramacao,''),NULLIF(po.data_programada,''),NULLIF(po.mes_previsto,''),NULLIF(po.data_realizada,'')) IS NOT NULL
              AND CAST(strftime('%Y',COALESCE(NULLIF(po.data_reprogramacao,''),NULLIF(po.data_programada,''),NULLIF(po.mes_previsto,''),NULLIF(po.data_realizada,''))) AS INTEGER) BETWEEN 2000 AND 2100
            GROUP BY data_evento
        ) GROUP BY data_evento,tipo ORDER BY data_evento,tipo
    """)
    calendar_event_details = query("""
        SELECT DATE(os.data_abertura) data_evento,
               CASE WHEN os.tipo='preventiva' THEN 'preventiva' ELSE 'corretiva' END tipo,
               COALESCE(s.nome,'Sem setor') setor, COALESCE(e.codigo,'Sem MF') maquina,
               COALESCE(e.nome,'Sem descrição') equipamento, COALESCE(e.mf_critica,0) critica,
               COALESCE(NULLIF(os.tecnico_responsavel,''),c.nome,'-') responsavel,
               CASE WHEN UPPER(COALESCE(os.equipe,'')) LIKE '%MECAN%' THEN COALESCE(NULLIF(os.tecnico_responsavel,''),c.nome,'-') ELSE '-' END mecanico,
               CASE WHEN UPPER(COALESCE(os.equipe,'')) LIKE '%ELETR%' THEN COALESCE(NULLIF(os.tecnico_responsavel,''),c.nome,'-') ELSE '-' END eletricista,
               COALESCE(NULLIF(os.descricao_execucao,''),NULLIF(os.descricao,''),'-') servico,
               COALESCE(NULLIF(os.status,''),'Pendente') status
        FROM ordens_servico os
        LEFT JOIN equipamentos e ON e.id=os.equipamento_id
        LEFT JOIN setores s ON s.id=e.setor_id
        LEFT JOIN colaboradores c ON c.id=os.executor_id
        WHERE os.data_abertura IS NOT NULL
          AND LOWER(COALESCE(os.tipo,'')) <> 'preventiva'
          AND CAST(strftime('%Y',os.data_abertura) AS INTEGER) BETWEEN 2000 AND 2100
        UNION ALL
        SELECT DATE(pp.proxima_execucao_data), 'preventiva',
               COALESCE(s.nome,'Sem setor'), COALESCE(e.codigo,'Sem MF'),
               COALESCE(e.nome,'Sem descrição'), COALESCE(e.mf_critica,0),
               COALESCE((SELECT GROUP_CONCAT(c2.nome, ', ') FROM plano_executores pe
                         JOIN colaboradores c2 ON c2.id=pe.colaborador_id WHERE pe.plano_id=pp.id),cx.nome,'-'),
               COALESCE((SELECT GROUP_CONCAT(c2.nome, ', ') FROM plano_executores pe JOIN colaboradores c2 ON c2.id=pe.colaborador_id WHERE pe.plano_id=pp.id AND UPPER(COALESCE(c2.cargo,'')) LIKE '%MECAN%'), CASE WHEN UPPER(COALESCE(cx.cargo,'')) LIKE '%MECAN%' THEN cx.nome END, '-'),
               COALESCE((SELECT GROUP_CONCAT(c2.nome, ', ') FROM plano_executores pe JOIN colaboradores c2 ON c2.id=pe.colaborador_id WHERE pe.plano_id=pp.id AND UPPER(COALESCE(c2.cargo,'')) LIKE '%ELETR%'), CASE WHEN UPPER(COALESCE(cx.cargo,'')) LIKE '%ELETR%' THEN cx.nome END, '-'),
               COALESCE(NULLIF(pp.descricao,''),NULLIF(pp.nome,''),'-'),
               CASE WHEN DATE(pp.proxima_execucao_data) < DATE('now') THEN 'Atrasada' ELSE 'Aguardando / Pendente' END
        FROM planos_preventivos pp
        JOIN equipamentos e ON e.id=pp.equipamento_id
        LEFT JOIN setores s ON s.id=e.setor_id
        LEFT JOIN colaboradores cx ON cx.id=pp.executor_id
        WHERE pp.ativo=1 AND pp.proxima_execucao_data IS NOT NULL
          AND CAST(strftime('%Y',pp.proxima_execucao_data) AS INTEGER) BETWEEN 2000 AND 2100
        UNION ALL
        SELECT DATE(COALESCE(NULLIF(po.data_reprogramacao,''),NULLIF(po.data_programada,''),NULLIF(po.mes_previsto,''),NULLIF(po.data_realizada,''))),
               'preventiva', COALESCE(NULLIF(po.setor,''),'Sem setor'),
               COALESCE(NULLIF(po.mf,''),'Sem MF'),
               COALESCE(NULLIF(po.descricao_maquina,''),NULLIF(po.mf_descricao,''),eq.nome,'Sem descrição'),
               COALESCE(eq.mf_critica,0),
               COALESCE(NULLIF(po.mecanico,''),NULLIF(po.eletricista,''),'-'),
               COALESCE(NULLIF(po.mecanico,''),'-'), COALESCE(NULLIF(po.eletricista,''),'-'),
               COALESCE(NULLIF(po.servico_mecanico,''),NULLIF(po.servico_eletrico,''),NULLIF(po.plano,''),'-'),
               COALESCE(NULLIF(po.status,''),'Aguardando')
        FROM preventiva_ordens_planilha po
        LEFT JOIN (
            SELECT UPPER(TRIM(codigo)) codigo_chave, MAX(nome) nome, MAX(COALESCE(mf_critica,0)) mf_critica
            FROM equipamentos
            WHERE NULLIF(TRIM(COALESCE(codigo,'')),'') IS NOT NULL
            GROUP BY UPPER(TRIM(codigo))
        ) eq ON eq.codigo_chave=UPPER(TRIM(po.mf))
        WHERE COALESCE(NULLIF(po.data_reprogramacao,''),NULLIF(po.data_programada,''),NULLIF(po.mes_previsto,''),NULLIF(po.data_realizada,'')) IS NOT NULL
          AND CAST(strftime('%Y',COALESCE(NULLIF(po.data_reprogramacao,''),NULLIF(po.data_programada,''),NULLIF(po.mes_previsto,''),NULLIF(po.data_realizada,''))) AS INTEGER) BETWEEN 2000 AND 2100
        ORDER BY data_evento,tipo,setor,maquina
    """)
    preventiva_anos = query("""
        SELECT CAST(strftime('%Y',COALESCE(NULLIF(data_reprogramacao,''),NULLIF(data_programada,''),NULLIF(mes_previsto,''),NULLIF(data_realizada,''))) AS INTEGER) ano,
               COUNT(*) total,
               SUM(CASE WHEN LOWER(TRIM(COALESCE(status,''))) IN ('realizado','realizada','concluido','concluída','concluida') THEN 1 ELSE 0 END) concluidas,
               SUM(CASE WHEN LOWER(TRIM(COALESCE(status,''))) IN ('realizado','realizada','concluido','concluída','concluida') THEN 0 ELSE 1 END) pendentes
        FROM preventiva_ordens_planilha
        WHERE CAST(strftime('%Y',COALESCE(NULLIF(data_reprogramacao,''),NULLIF(data_programada,''),NULLIF(mes_previsto,''),NULLIF(data_realizada,''))) AS INTEGER) BETWEEN 2000 AND 2100
        GROUP BY ano ORDER BY ano DESC
    """)
    calendar_years = sorted({int(str(row['data_evento'])[:4]) for row in calendar_events if str(row['data_evento'] or '')[:4].isdigit()})
    current_year = datetime.now().year
    if current_year not in calendar_years:
        calendar_years.append(current_year)
        calendar_years.sort()
    calendar_year_summaries = {}
    for row in calendar_events:
        year_text = str(row['data_evento'] or '')[:4]
        if not year_text.isdigit():
            continue
        summary = calendar_year_summaries.setdefault(int(year_text), {'total': 0, 'pendentes': 0, 'concluidas': 0})
        total_row = int(row['total'] or 0)
        pending_row = int(row['pendentes'] or 0)
        summary['total'] += total_row
        summary['pendentes'] += pending_row
        summary['concluidas'] += max(0, total_row - pending_row)

    # Visão gerencial corretiva — estrutura equivalente ao painel corporativo.
    # Mantemos as consultas separadas das demais métricas para que os filtros de
    # fábrica, setor e período continuem sendo respeitados em toda a página.
    gerencial_kpis = query(f"""
        SELECT
            COUNT(*) AS total,
            COALESCE(AVG(
                CASE WHEN os.data_execucao IS NOT NULL
                     THEN (JULIANDAY(os.data_execucao) - JULIANDAY(os.data_abertura)) * 24
                END
            ), 0) AS mttr_h
        FROM ordens_servico os
        JOIN equipamentos e ON e.id=os.equipamento_id
        WHERE os.tipo='corretiva'
          AND DATE(os.data_abertura) BETWEEN ? AND ?
          {filtro_sql}
    """, [inicio, fim] + args_base, one=True)

    gerencial_mtbf = query(f"""
        SELECT COALESCE(AVG(mtbf_h), 0) AS mtbf_h
        FROM (
            SELECT
                (JULIANDAY(MAX(os.data_abertura)) - JULIANDAY(MIN(os.data_abertura)))
                * 24 / CAST(COUNT(*) - 1 AS REAL) AS mtbf_h
            FROM ordens_servico os
            JOIN equipamentos e ON e.id=os.equipamento_id
            WHERE os.tipo='corretiva'
              AND DATE(os.data_abertura) BETWEEN ? AND ?
              {filtro_sql}
            GROUP BY os.equipamento_id
            HAVING COUNT(*) >= 2
        )
    """, [inicio, fim] + args_base, one=True)

    gerencial_setores = query(f"""
        SELECT COALESCE(s.nome, 'Sem setor') AS label, COUNT(*) AS total
        FROM ordens_servico os
        JOIN equipamentos e ON e.id=os.equipamento_id
        LEFT JOIN setores s ON s.id=e.setor_id
        WHERE os.tipo='corretiva'
          AND DATE(os.data_abertura) BETWEEN ? AND ?
          {filtro_sql}
        GROUP BY e.setor_id
        ORDER BY total DESC
    """, [inicio, fim] + args_base)

    gerencial_maquinas = query(f"""
        SELECT e.codigo AS label, COUNT(*) AS total
        FROM ordens_servico os
        JOIN equipamentos e ON e.id=os.equipamento_id
        WHERE os.tipo='corretiva'
          AND DATE(os.data_abertura) BETWEEN ? AND ?
          {filtro_sql}
        GROUP BY os.equipamento_id
        ORDER BY total DESC
        LIMIT 40
    """, [inicio, fim] + args_base)

    # Situação real da O.S., igual à coluna "Situação" da lista de chamados.
    situacao_sql = """
            CASE
                WHEN LOWER(TRIM(COALESCE(os.status, ''))) IN ('validada', 'concluída', 'concluida')
                     OR LOWER(TRIM(COALESCE(os.status, ''))) LIKE 'conclu_da'
                    THEN 'CONCLUÍDO'
                WHEN LOWER(TRIM(COALESCE(os.status, ''))) = 'executada' THEN 'AGUARDANDO VALIDAÇÃO'
                WHEN LOWER(TRIM(COALESCE(os.status, ''))) = 'em_andamento' THEN 'EM ANDAMENTO'
                WHEN LOWER(TRIM(COALESCE(os.status, ''))) = 'aguardando_compra_material' THEN 'AGUARDANDO COMPRA DE MATERIAL'
                WHEN LOWER(TRIM(COALESCE(os.status, ''))) = 'aguardando_chegada_material' THEN 'AGUARDANDO CHEGADA DE MATERIAL'
                WHEN LOWER(TRIM(COALESCE(os.status, ''))) = 'recebimento_material' THEN 'RECEBIMENTO DE MATERIAL'
                WHEN LOWER(TRIM(COALESCE(os.status, ''))) = 'reprovada' THEN 'REPROVADA'
                WHEN LOWER(TRIM(COALESCE(os.status, ''))) IN ('', 'aberta') THEN 'ABERTA'
                ELSE UPPER(REPLACE(os.status, '_', ' '))
            END"""
    gerencial_status = query(f"""
        SELECT {situacao_sql} AS label,
            COUNT(*) AS total
        FROM ordens_servico os
        JOIN equipamentos e ON e.id=os.equipamento_id
        WHERE os.tipo='corretiva'
          AND DATE(os.data_abertura) BETWEEN ? AND ?
          {filtro_sql}
        GROUP BY label
        ORDER BY total DESC
    """, [inicio, fim] + args_base)

    gerencial_equipes = query(f"""
        SELECT
            CASE
                WHEN UPPER(COALESCE(os.equipe, '')) LIKE '%MECAN%'
                 AND UPPER(COALESCE(os.equipe, '')) LIKE '%ELETR%' THEN 'MECÂNICA/ELÉTRICA'
                WHEN UPPER(COALESCE(os.equipe, '')) LIKE '%ELETR%'
                  OR UPPER(COALESCE(c.cargo, '')) LIKE '%ELETR%' THEN 'ELÉTRICA'
                WHEN UPPER(COALESCE(os.equipe, '')) LIKE '%MECAN%'
                  OR UPPER(COALESCE(c.cargo, '')) LIKE '%MECAN%' THEN 'MECÂNICA'
                ELSE 'SEM EQUIPE'
            END AS label,
            COUNT(*) AS total
        FROM ordens_servico os
        JOIN equipamentos e ON e.id=os.equipamento_id
        LEFT JOIN colaboradores c ON c.id=os.executor_id
        WHERE os.tipo='corretiva'
          AND DATE(os.data_abertura) BETWEEN ? AND ?
          {filtro_sql}
        GROUP BY label
        ORDER BY total DESC
    """, [inicio, fim] + args_base)

    gerencial_pendentes = query(f"""
        SELECT os.id, os.numero, e.codigo, COALESCE(s.nome, 'Sem setor') AS setor,
               os.descricao, os.data_abertura,
               LOWER(TRIM(COALESCE(os.equipe, ''))) AS equipe,
               COALESCE(NULLIF(os.tecnico_responsavel, ''), c.nome, '-') AS tecnico,
               CASE
                   WHEN LOWER(TRIM(COALESCE(os.status, ''))) = 'executada' THEN 'REALIZADO'
                   WHEN LOWER(TRIM(COALESCE(os.status, ''))) = 'em_andamento' THEN 'EM ANDAMENTO'
                   ELSE 'AGUARDANDO'
               END AS status_label
        FROM ordens_servico os
        JOIN equipamentos e ON e.id=os.equipamento_id
        LEFT JOIN setores s ON s.id=COALESCE(os.setor_id, e.setor_id)
        LEFT JOIN colaboradores c ON c.id=os.executor_id
        WHERE os.tipo='corretiva'
          AND DATE(os.data_abertura) BETWEEN ? AND ?
          AND LOWER(TRIM(COALESCE(os.status, ''))) NOT IN
              ('validada','concluída','concluida','cancelada')
          {filtro_sql}
        ORDER BY DATE(os.data_abertura), os.id
    """, [inicio, fim] + args_base)

    gerencial_detalhes = query(f"""
        SELECT os.id,
               os.numero,
               os.data_abertura,
               COALESCE(s.nome, 'Sem setor') AS setor,
               e.codigo,
               e.nome AS equipamento,
               os.descricao,
               COALESCE(os.equipe, '') AS equipe,
               COALESCE(c.cargo, '') AS executor_cargo,
               COALESCE(NULLIF(os.tecnico_responsavel, ''), c.nome, '-') AS tecnico,
               {situacao_sql} AS status_label
        FROM ordens_servico os
        JOIN equipamentos e ON e.id=os.equipamento_id
        LEFT JOIN setores s ON s.id=COALESCE(os.setor_id, e.setor_id)
        LEFT JOIN colaboradores c ON c.id=os.executor_id
        WHERE os.tipo='corretiva'
          AND DATE(os.data_abertura) BETWEEN ? AND ?
          {filtro_sql}
        ORDER BY DATE(os.data_abertura) DESC, CAST(os.numero AS INTEGER) DESC, os.id DESC
    """, [inicio, fim] + args_base)
    gerencial_pendentes = aplicar_links_drive(gerencial_pendentes)
    gerencial_detalhes = aplicar_links_drive(gerencial_detalhes)

    preventiva_realizadas = query(f"""
        SELECT COUNT(*) AS total
        FROM execucoes_preventivas ep
        JOIN planos_preventivos pp ON pp.id=ep.plano_id
        JOIN equipamentos e ON e.id=pp.equipamento_id
        WHERE DATE(ep.data_execucao) BETWEEN ? AND ?
          AND LOWER(COALESCE(ep.status,'')) <> 'reprovada'
          {filtro_sql}
    """, [inicio, fim] + args_base, one=True)

    preventiva_pendentes = query(f"""
        SELECT pp.id, e.codigo, e.nome AS equipamento, pp.nome AS plano,
               CASE
                   WHEN pp.intervalo_dias BETWEEN 27 AND 32 THEN 'MENSAL'
                   WHEN pp.intervalo_dias BETWEEN 80 AND 100 THEN 'TRIMESTRAL'
                   WHEN pp.intervalo_dias BETWEEN 170 AND 195 THEN 'SEMESTRAL'
                   WHEN pp.intervalo_dias BETWEEN 350 AND 380 THEN 'ANUAL'
                   WHEN pp.intervalo_dias IS NOT NULL THEN pp.intervalo_dias || ' DIAS'
                   WHEN pp.intervalo_horas IS NOT NULL THEN pp.intervalo_horas || ' HORAS'
                   ELSE UPPER(COALESCE(pp.tipo_gatilho,'-'))
               END AS frequencia,
               pp.proxima_execucao_data AS data_programada,
               COALESCE(e.tipo_manutencao, pp.tipo_gatilho, '-') AS tipo_manutencao,
               COALESCE((
                   SELECT GROUP_CONCAT(c.nome, ', ')
                   FROM plano_executores pe JOIN colaboradores c ON c.id=pe.colaborador_id
                   WHERE pe.plano_id=pp.id AND UPPER(COALESCE(c.cargo,'')) LIKE '%MECAN%'
               ), CASE WHEN UPPER(COALESCE(cx.cargo,'')) LIKE '%MECAN%' THEN cx.nome END, '-') AS mecanico,
               COALESCE((
                   SELECT GROUP_CONCAT(c.nome, ', ')
                   FROM plano_executores pe JOIN colaboradores c ON c.id=pe.colaborador_id
                   WHERE pe.plano_id=pp.id AND UPPER(COALESCE(c.cargo,'')) LIKE '%ELETR%'
               ), CASE WHEN UPPER(COALESCE(cx.cargo,'')) LIKE '%ELETR%' THEN cx.nome END, '-') AS eletricista,
               CASE WHEN DATE(pp.proxima_execucao_data) < DATE(?) THEN 'ATRASADA' ELSE 'AGUARDANDO' END AS situacao
        FROM planos_preventivos pp
        JOIN equipamentos e ON e.id=pp.equipamento_id
        LEFT JOIN colaboradores cx ON cx.id=pp.executor_id
        WHERE pp.ativo=1
          AND pp.proxima_execucao_data IS NOT NULL
          AND DATE(pp.proxima_execucao_data) BETWEEN ? AND ?
          AND NOT EXISTS (
              SELECT 1 FROM execucoes_preventivas ep
              WHERE ep.plano_id=pp.id AND DATE(ep.data_execucao) BETWEEN ? AND ?
                AND LOWER(COALESCE(ep.status,'')) <> 'reprovada'
          )
          {filtro_sql}
        ORDER BY DATE(pp.proxima_execucao_data), e.codigo, pp.nome
    """, [hoje, inicio, fim, inicio, fim] + args_base)

    preventiva_setores = query(f"""
        SELECT setor AS label, COUNT(*) AS total FROM (
            SELECT COALESCE(s.nome,'Sem setor') AS setor
            FROM execucoes_preventivas ep
            JOIN planos_preventivos pp ON pp.id=ep.plano_id
            JOIN equipamentos e ON e.id=pp.equipamento_id
            LEFT JOIN setores s ON s.id=e.setor_id
            WHERE DATE(ep.data_execucao) BETWEEN ? AND ?
              AND LOWER(COALESCE(ep.status,'')) <> 'reprovada' {filtro_sql}
            UNION ALL
            SELECT COALESCE(s.nome,'Sem setor') AS setor
            FROM planos_preventivos pp
            JOIN equipamentos e ON e.id=pp.equipamento_id
            LEFT JOIN setores s ON s.id=e.setor_id
            WHERE pp.ativo=1 AND DATE(pp.proxima_execucao_data) BETWEEN ? AND ?
              AND NOT EXISTS (
                  SELECT 1 FROM execucoes_preventivas ep
                  WHERE ep.plano_id=pp.id AND DATE(ep.data_execucao) BETWEEN ? AND ?
                    AND LOWER(COALESCE(ep.status,'')) <> 'reprovada'
              ) {filtro_sql}
        ) GROUP BY setor ORDER BY total DESC
    """, [inicio, fim] + args_base + [inicio, fim, inicio, fim] + args_base)

    prev_realizadas_total = int(preventiva_realizadas['total'] or 0) if preventiva_realizadas else 0
    prev_pendentes_total = len(preventiva_pendentes or [])
    prev_atrasadas_total = sum(1 for row in (preventiva_pendentes or []) if row['situacao'] == 'ATRASADA')
    planilha_periodo = query("""
        SELECT COUNT(*) total,
               SUM(CASE WHEN LOWER(TRIM(COALESCE(status,''))) IN ('realizado','realizada','concluido','concluída','concluida') THEN 1 ELSE 0 END) realizadas,
               SUM(CASE WHEN LOWER(TRIM(COALESCE(status,''))) NOT IN ('realizado','realizada','concluido','concluída','concluida') THEN 1 ELSE 0 END) pendentes,
               SUM(CASE WHEN LOWER(TRIM(COALESCE(status,''))) NOT IN ('realizado','realizada','concluido','concluída','concluida')
                         AND DATE(COALESCE(NULLIF(data_reprogramacao,''),NULLIF(data_programada,''),NULLIF(mes_previsto,''))) < DATE(?) THEN 1 ELSE 0 END) atrasadas
        FROM preventiva_ordens_planilha
        WHERE DATE(COALESCE(NULLIF(data_reprogramacao,''),NULLIF(data_programada,''),NULLIF(mes_previsto,''),NULLIF(data_realizada,''))) BETWEEN DATE(?) AND DATE(?)
    """, (hoje, inicio, fim), one=True)
    if planilha_periodo:
        prev_realizadas_total += int(planilha_periodo['realizadas'] or 0)
        prev_pendentes_total += int(planilha_periodo['pendentes'] or 0)
        prev_atrasadas_total += int(planilha_periodo['atrasadas'] or 0)
    prev_planejadas_total = prev_realizadas_total + prev_pendentes_total
    prev_aderencia = round((prev_realizadas_total / prev_planejadas_total * 100), 1) if prev_planejadas_total else 0

    setores = query("SELECT * FROM setores WHERE ativo=1 ORDER BY fabrica, nome")

    # Análise individual de MF, sempre respeitando o período selecionado.
    mf_codigo = request.args.get('mf_codigo', '').strip()
    mf_inicio = request.args.get('mf_inicio', '').strip() or inicio
    mf_fim = request.args.get('mf_fim', '').strip() or fim
    mf_equipamento = None
    mf_metricas = {'corretivas': 0, 'preventivas': 0, 'custo': 0, 'mttr_horas': None, 'mtbf_horas': None}
    if mf_codigo:
        mf_equipamento = query("""SELECT e.*, s.nome setor_nome FROM equipamentos e
                                  LEFT JOIN setores s ON s.id=e.setor_id
                                  WHERE UPPER(e.codigo)=UPPER(?) OR UPPER(REPLACE(e.codigo,'MF',''))=UPPER(REPLACE(?,'MF',''))
                                  LIMIT 1""", (mf_codigo, mf_codigo), one=True)
    if mf_equipamento:
        eid = mf_equipamento['id']
        corr = query("""SELECT COUNT(*) total, COALESCE(SUM(custo),0) custo,
                               AVG(CASE WHEN concluido_em IS NOT NULL THEN
                                   (JULIANDAY(concluido_em)-JULIANDAY(criado_em))*24 END) mttr_horas
                        FROM ordens_servico WHERE equipamento_id=? AND tipo='corretiva'
                          AND DATE(data_abertura) BETWEEN ? AND ?""", (eid, mf_inicio, mf_fim), one=True)
        prev = query("""SELECT COUNT(*) total FROM execucoes_preventivas ep
                        JOIN planos_preventivos pp ON pp.id=ep.plano_id
                        WHERE pp.equipamento_id=? AND DATE(ep.data_execucao) BETWEEN ? AND ?""", (eid, mf_inicio, mf_fim), one=True)
        mtbf_row = query("""WITH falhas AS (
                              SELECT JULIANDAY(criado_em) instante,
                                     LAG(JULIANDAY(criado_em)) OVER (ORDER BY criado_em) anterior
                              FROM ordens_servico WHERE equipamento_id=? AND tipo='corretiva'
                                AND DATE(data_abertura) BETWEEN ? AND ?)
                            SELECT AVG((instante-anterior)*24) mtbf_horas FROM falhas WHERE anterior IS NOT NULL""",
                         (eid, mf_inicio, mf_fim), one=True)
        mf_metricas = {'corretivas': int(corr['total'] or 0), 'preventivas': int(prev['total'] or 0),
                       'custo': float(corr['custo'] or 0),
                       'mttr_horas': round(float(corr['mttr_horas']), 1) if corr['mttr_horas'] is not None else None,
                       'mtbf_horas': round(float(mtbf_row['mtbf_horas']), 1) if mtbf_row and mtbf_row['mtbf_horas'] is not None else None}
    mf_opcoes = query("SELECT codigo,nome FROM equipamentos WHERE status='ativo' ORDER BY codigo")

    def to_list(rows):
        return [dict(r) for r in (rows or [])]

    return render_template('dashboard/index.html',
                           kpis=dict(kpis) if kpis else {},
                           mttr=dict(mttr) if mttr else {},
                           mtbf=dict(mtbf) if mtbf else {},
                           mtbf_equip=to_list(mtbf_equip),
                           perc_prev=perc_prev,
                           os_mes=to_list(os_mes),
                           pareto=to_list(pareto),
                           por_setor=to_list(por_setor),
                           custo_mes=to_list(custo_mes),
                           custo_resumo=dict(custo_resumo) if custo_resumo else {'total': 0, 'quantidade': 0},
                           custos_controle=to_list(custos_controle), custos_usuario=to_list(custos_usuario),
                           custos_centro=to_list(custos_centro), custos_periodo=to_list(custos_periodo),
                           custos_detalhes=to_list(custos_detalhes),
                           compras_resumo=compras_resumo,
                           custo_controles_opcoes=to_list(custo_controles_opcoes),
                           custo_usuarios_opcoes=to_list(custo_usuarios_opcoes),
                           custo_situacoes_opcoes=to_list(custo_situacoes_opcoes),
                           custo_inicio=custo_inicio, custo_fim=custo_fim, custo_controle=custo_controle,
                           custo_usuario=custo_usuario, custo_situacao=custo_situacao,
                           custo_controles=custo_controles, custo_usuarios=custo_usuarios,
                           custo_situacoes=custo_situacoes,
                           custo_agrupamento=custo_agrupamento,
                           calendar_events=to_list(calendar_events),
                           calendar_event_details=to_list(calendar_event_details), calendar_years=calendar_years,
                           calendar_current_year=current_year, calendar_year_summaries=calendar_year_summaries,
                           gerencial_kpis=dict(gerencial_kpis) if gerencial_kpis else {},
                           gerencial_mtbf=dict(gerencial_mtbf) if gerencial_mtbf else {},
                           gerencial_setores=to_list(gerencial_setores),
                           gerencial_maquinas=to_list(gerencial_maquinas),
                           gerencial_status=to_list(gerencial_status),
                           gerencial_equipes=to_list(gerencial_equipes),
                           gerencial_pendentes=to_list(gerencial_pendentes),
                           gerencial_detalhes=to_list(gerencial_detalhes),
                           preventiva_kpis={
                               'planejadas': prev_planejadas_total,
                               'realizadas': prev_realizadas_total,
                               'aderencia': prev_aderencia,
                               'atrasadas': prev_atrasadas_total,
                               'pendentes': max(0, prev_pendentes_total - prev_atrasadas_total),
                           },
                           preventiva_setores=to_list(preventiva_setores),
                           preventiva_pendentes=to_list(preventiva_pendentes),
                           preventiva_anos=to_list(preventiva_anos),
                           mf_codigo=mf_codigo, mf_inicio=mf_inicio, mf_fim=mf_fim,
                           mf_equipamento=dict(mf_equipamento) if mf_equipamento else None,
                           mf_metricas=mf_metricas, mf_opcoes=to_list(mf_opcoes),
                           setores=setores,
                           inicio=inicio, fim=fim,
                           periodo=periodo, fabrica=fabrica, setor_id=setor_id,
                           filtro_usuario=filtro_usuario)
