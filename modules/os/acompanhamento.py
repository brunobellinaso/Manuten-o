"""Visão de acompanhamento de manutenções por líder de setor e executante."""
from datetime import datetime, timedelta
from flask import render_template, request, send_file
from modules.db import query
from modules.auth import login_required, get_current_user, get_user_filtro
from modules.os.drive_scans import aplicar_links_drive
import io


def _multi_arg(nome):
    return [valor.strip() for valor in request.args.getlist(nome) if valor and valor.strip()]


def _profissionais_da_os(valor):
    return [nome.strip() for nome in (valor or '').split(',') if nome.strip()]


def _data_br(valor):
    """Data como aparece na tela (dd/mm/aaaa HH:MM), para a busca bater com o que o usuário vê."""
    texto = str(valor or '')
    for fmt in ('%Y-%m-%d %H:%M:%S', '%Y-%m-%dT%H:%M:%S', '%Y-%m-%d %H:%M'):
        try:
            return datetime.strptime(texto[:19], fmt).strftime('%d/%m/%Y %H:%M')
        except ValueError:
            continue
    return texto


def _matches_filtros(linha, filtros, ignorar=None):
    ignorar = ignorar or ''
    if ignorar != 'numero' and filtros['numero']:
        valor = str(linha.get('numero') or '').lower()
        if not any(busca.lower() in valor for busca in filtros['numero']):
            return False
    if ignorar != 'responsavel' and filtros['responsaveis']:
        valor = str(linha.get('responsavel') or '').lower()
        if not any(busca.lower() in valor for busca in filtros['responsaveis']):
            return False
    if ignorar != 'setor' and filtros['setores']:
        valor = f"{linha.get('setor_id_key') or ''} {linha.get('setor_nome') or ''} {linha.get('fabrica') or ''}".lower()
        if not any(busca.lower() in valor for busca in filtros['setores']):
            return False
    if ignorar != 'status' and filtros['status']:
        valor = str(linha.get('status') or '').lower()
        if not any(busca.lower() in valor for busca in filtros['status']):
            return False
    if ignorar != 'mf' and filtros['mfs']:
        valor = f"{linha.get('eq_codigo') or ''} {linha.get('eq_nome') or ''}".lower()
        if not any(busca.lower() in valor for busca in filtros['mfs']):
            return False
    if ignorar != 'profissional' and filtros['profissionais']:
        valor = str(linha.get('tecnico_responsavel') or '').lower()
        if not any(busca.lower() in valor for busca in filtros['profissionais']):
            return False
    if ignorar != 'abertura' and filtros['aberturas']:
        valor = _data_br(linha.get('criado_em')).lower()
        if not any(busca.lower() in valor for busca in filtros['aberturas']):
            return False
    if ignorar != 'solicitado' and filtros['solicitados']:
        valor = str(linha.get('descricao') or '').lower()
        if not any(busca.lower() in valor for busca in filtros['solicitados']):
            return False
    if ignorar != 'executado' and filtros['executados']:
        valor = str(linha.get('descricao_execucao') or 'Ainda nao informado').lower()
        if not any(busca.lower() in valor for busca in filtros['executados']):
            return False
    return True


def _filtrar_linhas(linhas, filtros, ignorar=None):
    return [linha for linha in linhas if _matches_filtros(linha, filtros, ignorar)]


def _opcoes_contadas(linhas, valor_fn, rotulo_fn=None):
    contagem = {}
    rotulos = {}
    for linha in linhas:
        valores = valor_fn(linha)
        if not isinstance(valores, list):
            valores = [valores]
        for valor in valores:
            if valor is None or str(valor).strip() == '':
                continue
            chave = str(valor).strip()
            contagem[chave] = contagem.get(chave, 0) + 1
            if chave not in rotulos:
                rotulos[chave] = (rotulo_fn(linha, chave) if rotulo_fn else chave) or chave
    return [{'valor': chave, 'rotulo': rotulos[chave], 'total': contagem[chave]}
            for chave in sorted(contagem, key=lambda item: rotulos[item].lower())]


def _build_scope(filtro):
    """Retorna (sql_clause, args) que restringe ao escopo do usuário.
    Para admin (filtro=None) retorna cláusula vazia."""
    if not filtro:
        return '', []
    setor_ids = filtro.get('setor_ids') or []
    col_id    = filtro.get('colaborador_id')
    partes, args = [], []
    if setor_ids:
        ph = ','.join('?' * len(setor_ids))
        partes.append(f'e.setor_id IN ({ph})')
        args.extend(setor_ids)
    if col_id:
        partes.append('os.executor_id = ?')
        args.append(col_id)
    if not partes:
        return ' AND 1=0', []
    return ' AND (' + ' OR '.join(partes) + ')', args


def register(os_bp):
    @os_bp.route('/acompanhamento')
    @login_required
    def acompanhamento():
        hoje = datetime.now()
        data_inicio = request.args.get('data_inicio', '').strip() or hoje.replace(day=1).strftime('%Y-%m-%d')
        data_fim = request.args.get('data_fim', '').strip() or hoje.strftime('%Y-%m-%d')
        filtros = {
            'numero': _multi_arg('os_busca'),
            'responsaveis': _multi_arg('responsavel_busca'),
            'setores': _multi_arg('setor_busca'),
            'status': _multi_arg('status_busca'),
            'mfs': _multi_arg('mf_busca'),
            'profissionais': _multi_arg('profissional_busca'),
            'aberturas': _multi_arg('abertura_busca'),
            'solicitados': _multi_arg('solicitado_busca'),
            'executados': _multi_arg('executado_busca'),
        }
        # Operador consulta todas as corretivas (somente leitura); sem setor/colaborador
        # vinculado, o filtro por papel não traria nenhuma O.S.
        usuario = get_current_user()
        filtro_usuario = None if usuario and usuario['papel'] == 'operador' else get_user_filtro(usuario)
        scope_sql, scope_args = _build_scope(filtro_usuario)
        sql = """WITH equipamentos_mf AS MATERIALIZED (
                        SELECT MIN(id) AS id,
                               REPLACE(REPLACE(REPLACE(UPPER(TRIM(codigo)),' ',''),'-',''),'MF','') AS mf_norm
                        FROM equipamentos
                        WHERE codigo IS NOT NULL AND TRIM(codigo)<>''
                        GROUP BY REPLACE(REPLACE(REPLACE(UPPER(TRIM(codigo)),' ',''),'-',''),'MF','')
                 )
                 SELECT os.id, os.numero, os.status, os.data_abertura, os.criado_em,
                        os.data_execucao, os.concluido_em, os.descricao, os.descricao_execucao,
                        os.equipe, os.tecnico_responsavel, os.custo,
                        COALESCE(NULLIF(NULLIF(UPPER(TRIM(os.mf_historico)),'1'),''),e.codigo) eq_codigo,
                        COALESCE(e_mf.nome,e.nome) eq_nome, e.fabrica,
                        COALESCE(os.setor_id,e.setor_id) setor_id_key,
                        COALESCE(os.setor_historico,s.nome) setor_nome,
                        COALESCE(os.solicitante_historico,csol.nome,u.nome,'Não informado') responsavel,
                        CASE WHEN os.concluido_em IS NOT NULL THEN
                          CAST((JULIANDAY(os.concluido_em)-JULIANDAY(os.criado_em))*24*60 AS INTEGER)
                        END tempo_minutos,
                        (SELECT f.arquivo FROM os_fotos f WHERE f.os_id=os.id AND f.tipo='os_scaneada' ORDER BY f.id DESC LIMIT 1) AS scan_arquivo
                 FROM ordens_servico os JOIN equipamentos e ON e.id=os.equipamento_id
                 LEFT JOIN equipamentos_mf em ON em.mf_norm =
                   REPLACE(REPLACE(REPLACE(UPPER(COALESCE(os.mf_historico,'')),' ',''),'-',''),'MF','')
                   AND COALESCE(os.mf_historico,'')<>'' AND UPPER(TRIM(os.mf_historico))<>'1'
                 LEFT JOIN equipamentos e_mf ON e_mf.id=em.id
                 LEFT JOIN setores s ON s.id=COALESCE(os.setor_id,e.setor_id)
                 LEFT JOIN colaboradores csol ON csol.id=os.solicitante_id
                 LEFT JOIN usuarios u ON u.id=os.criado_por
                 WHERE os.tipo='corretiva' AND DATE(os.data_abertura) BETWEEN ? AND ?"""
        args = [data_inicio, data_fim]
        sql += scope_sql + " ORDER BY os.criado_em DESC LIMIT 5000"
        base_linhas = [dict(row) for row in query(sql, args + scope_args)]
        status_concluidos = {'validada', 'concluida', 'concluída'}
        total_periodo = len(base_linhas)
        concluidas_periodo = sum(1 for linha in base_linhas if linha.get('status') in status_concluidos)
        acompanhamento_periodo = total_periodo - concluidas_periodo
        linhas_filtradas = _filtrar_linhas(base_linhas, filtros)
        chamados = aplicar_links_drive(linhas_filtradas[:1000])
        status_labels = {'aberta':'Aberta','em_andamento':'Em andamento','executada':'Aguardando validação','validada':'Concluída','reprovada':'Reprovada','concluída':'Concluída','aguardando_compra_material':'Aguardando compra de material','aguardando_chegada_material':'Aguardando chegada de material','recebimento_material':'Recebimento de material'}
        responsaveis = _opcoes_contadas(base_linhas, lambda linha: linha.get('responsavel'))
        setores_rel = _opcoes_contadas(base_linhas, lambda linha: linha.get('setor_id_key'), lambda linha, _valor: linha.get('setor_nome') or linha.get('fabrica'))
        profissionais = _opcoes_contadas(base_linhas, lambda linha: _profissionais_da_os(linha.get('tecnico_responsavel')))
        mfs = _opcoes_contadas(base_linhas, lambda linha: linha.get('eq_codigo'), lambda linha, valor: f"{valor} - {linha.get('eq_nome')}" if linha.get('eq_nome') else valor)
        status_opcoes = [{'valor': item['valor'], 'rotulo': status_labels.get(item['valor'], item['valor']), 'total': item['total']} for item in _opcoes_contadas(base_linhas, lambda linha: linha.get('status'))]
        return render_template('os/acompanhamento.html', chamados=chamados, setores=setores_rel,
                               responsaveis=responsaveis, profissionais=profissionais,
                               status_labels=status_labels, status_opcoes=status_opcoes, mfs=mfs,
                               data_inicio=data_inicio, data_fim=data_fim,
                               filtros=filtros, total_filtrado=len(linhas_filtradas),
                               total_periodo=total_periodo,
                               concluidas_periodo=concluidas_periodo,
                               acompanhamento_periodo=acompanhamento_periodo)

        periodo    = request.args.get('periodo', 'mes')
        fabrica    = request.args.get('fabrica', '')
        setor_id   = request.args.get('setor_id', '')
        lider_id   = request.args.get('lider_id', '')
        executor_id = request.args.get('executor_id', '')

        hoje = datetime.now()
        if periodo == 'mes':
            inicio = hoje.replace(day=1).strftime('%Y-%m-%d')
        elif periodo == 'trimestre':
            inicio = (hoje - timedelta(days=90)).strftime('%Y-%m-%d')
        elif periodo == 'semestre':
            inicio = (hoje - timedelta(days=180)).strftime('%Y-%m-%d')
        else:
            inicio = hoje.replace(month=1, day=1).strftime('%Y-%m-%d')
        fim     = hoje.strftime('%Y-%m-%d')
        hoje_str = hoje.strftime('%Y-%m-%d')

        # Escopo do usuário (vazio para admin)
        scope_sql, scope_args = _build_scope(get_user_filtro(get_current_user()))

        filtro_fab  = " AND e.fabrica=?"      if fabrica     else ""
        filtro_set  = " AND e.setor_id=?"     if setor_id    else ""
        filtro_exec = " AND os.executor_id=?" if executor_id else ""

        # Args por query (só os placeholders de cada cláusula opcional de URL)
        args_lider = ([fabrica] if fabrica else []) + ([setor_id] if setor_id else [])
        args_exec  = args_lider + ([executor_id] if executor_id else [])
        args_det   = args_exec[:]

        # ── Por Líder de Setor ──────────────────────────────────────────────
        por_lider = query(f"""
            SELECT
                COALESCE(s.nome,'Sem setor') as setor_nome,
                COALESCE(cl.nome,'Sem líder') as lider_nome,
                e.fabrica,
                COUNT(*) as total,
                SUM(CASE WHEN os.status='validada' THEN 1 ELSE 0 END) as concluidas,
                SUM(CASE WHEN os.status IN ('aberta','em_andamento','reprovada') THEN 1 ELSE 0 END) as abertas,
                SUM(CASE WHEN os.status='executada' THEN 1 ELSE 0 END) as aguard_valid,
                SUM(CASE WHEN os.status NOT IN ('validada') AND os.prazo IS NOT NULL
                    AND DATE(os.prazo,'start of month','+1 month','-1 day') < ? THEN 1 ELSE 0 END) as atrasadas,
                SUM(CASE WHEN os.tipo='preventiva' THEN 1 ELSE 0 END) as preventivas,
                SUM(CASE WHEN os.tipo='corretiva' THEN 1 ELSE 0 END) as corretivas,
                ROUND(AVG(CASE WHEN os.status='validada' AND os.data_execucao IS NOT NULL
                    THEN JULIANDAY(os.data_execucao) - JULIANDAY(os.data_abertura) END),1) as mttr
            FROM ordens_servico os
            JOIN equipamentos e ON e.id=os.equipamento_id
            LEFT JOIN setores s ON s.id=e.setor_id
            LEFT JOIN colaboradores cl ON cl.id=s.lider_id
            WHERE DATE(os.data_abertura) BETWEEN ? AND ?
              {filtro_fab}{filtro_set}{scope_sql}
            GROUP BY e.setor_id
            ORDER BY e.fabrica, s.nome
        """, [hoje_str, inicio, fim] + args_lider + scope_args)

        # ── Por Executante ──────────────────────────────────────────────────
        por_executor = query(f"""
            SELECT
                COALESCE(c.nome,'Sem executor') as executor_nome,
                COUNT(*) as total,
                SUM(CASE WHEN os.status='validada' THEN 1 ELSE 0 END) as concluidas,
                SUM(CASE WHEN os.status IN ('aberta','em_andamento','reprovada') THEN 1 ELSE 0 END) as abertas,
                SUM(CASE WHEN os.status='executada' THEN 1 ELSE 0 END) as aguard_valid,
                SUM(CASE WHEN os.status NOT IN ('validada') AND os.prazo IS NOT NULL
                    AND DATE(os.prazo,'start of month','+1 month','-1 day') < ? THEN 1 ELSE 0 END) as atrasadas,
                ROUND(AVG(CASE WHEN os.status='validada' AND os.data_execucao IS NOT NULL
                    THEN JULIANDAY(os.data_execucao) - JULIANDAY(os.data_abertura) END),1) as mttr,
                ROUND(SUM(CASE WHEN os.status='validada' THEN 1.0 ELSE 0 END) /
                    MAX(COUNT(*),1) * 100, 1) as perc_concluido
            FROM ordens_servico os
            JOIN equipamentos e ON e.id=os.equipamento_id
            LEFT JOIN colaboradores c ON c.id=os.executor_id
            WHERE DATE(os.data_abertura) BETWEEN ? AND ?
              {filtro_fab}{filtro_set}{filtro_exec}{scope_sql}
            GROUP BY os.executor_id
            ORDER BY total DESC
        """, [hoje_str, inicio, fim] + args_exec + scope_args)

        # ── OS detalhadas ───────────────────────────────────────────────────
        filtro_lider_sql = ""
        if lider_id:
            filtro_lider_sql = " AND s.lider_id=?"
            args_det.append(lider_id)

        os_lista = query(f"""
            SELECT os.numero, os.tipo, os.prioridade, os.status,
                   os.data_abertura, os.prazo, os.data_execucao,
                   e.codigo as eq_codigo, e.nome as eq_nome, e.fabrica,
                   s.nome as setor_nome,
                   cl.nome as lider_nome,
                   ce.nome as executor_nome
            FROM ordens_servico os
            JOIN equipamentos e ON e.id=os.equipamento_id
            LEFT JOIN setores s ON s.id=e.setor_id
            LEFT JOIN colaboradores cl ON cl.id=s.lider_id
            LEFT JOIN colaboradores ce ON ce.id=os.executor_id
            WHERE DATE(os.data_abertura) BETWEEN ? AND ?
              {filtro_fab}{filtro_set}{filtro_exec}{filtro_lider_sql}{scope_sql}
            ORDER BY os.criado_em DESC LIMIT 200
        """, [inicio, fim] + args_det + scope_args)

        setores  = query("SELECT * FROM setores WHERE ativo=1 ORDER BY fabrica, nome")
        lideres  = query("""
            SELECT DISTINCT cl.id, cl.nome FROM colaboradores cl
            JOIN setores s ON s.lider_id=cl.id WHERE cl.ativo=1 ORDER BY cl.nome
        """)
        executores = query("""
            SELECT DISTINCT c.id, c.nome FROM colaboradores c
            JOIN ordens_servico os ON os.executor_id=c.id
            WHERE c.ativo=1 ORDER BY c.nome
        """)

        return render_template('os/acompanhamento.html',
                               por_lider=por_lider, por_executor=por_executor,
                               os_lista=os_lista, setores=setores,
                               lideres=lideres, executores=executores,
                               periodo=periodo, fabrica=fabrica,
                               setor_id=setor_id, lider_id=lider_id,
                               executor_id=executor_id)

    @os_bp.route('/acompanhamento/exportar')
    @login_required
    def acompanhamento_exportar():
        """Exporta a visão de acompanhamento em Excel."""
        import openpyxl
        periodo = request.args.get('periodo', 'mes')
        hoje = datetime.now()
        inicio = hoje.replace(day=1).strftime('%Y-%m-%d') if periodo == 'mes' \
            else (hoje - timedelta(days=90)).strftime('%Y-%m-%d')
        fim = hoje.strftime('%Y-%m-%d')

        scope_sql, scope_args = _build_scope(get_user_filtro(get_current_user()))

        dados = query(f"""
            SELECT os.numero, e.fabrica, s.nome as setor, cl.nome as lider,
                   ce.nome as executor, os.tipo, os.status,
                   os.data_abertura, os.prazo, os.data_execucao,
                   e.codigo, e.nome as eq_nome, os.descricao
            FROM ordens_servico os
            JOIN equipamentos e ON e.id=os.equipamento_id
            LEFT JOIN setores s ON s.id=e.setor_id
            LEFT JOIN colaboradores cl ON cl.id=s.lider_id
            LEFT JOIN colaboradores ce ON ce.id=os.executor_id
            WHERE DATE(os.data_abertura) BETWEEN ? AND ?
              {scope_sql}
            ORDER BY e.fabrica, s.nome, ce.nome, os.criado_em DESC
        """, [inicio, fim] + scope_args)

        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = 'Acompanhamento'
        ws.append(['Número','Fábrica','Setor','Líder','Executor','Tipo','Status',
                   'Abertura','Prazo','Execução','TAG','Equipamento','Descrição'])
        for r in dados:
            ws.append(list(r))

        buf = io.BytesIO()
        wb.save(buf); buf.seek(0)
        return send_file(buf, as_attachment=True,
                         download_name=f'acompanhamento_{periodo}.xlsx',
                         mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
