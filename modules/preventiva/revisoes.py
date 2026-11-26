"""Controle de revisões dos planos de manutenção — lista mestra e histórico."""
import json
from datetime import datetime
from flask import request, render_template, redirect, url_for, flash, session
from modules.db import query, execute, now, log_audit
from modules.auth import login_required, role_required


def gerar_snapshot(eq_id, revisao_num):
    """Serializa todos os planos ativos de um equipamento (primário + secundário) em JSON."""
    planos = query("""
        SELECT pp.id, pp.nome, pp.descricao, pp.tipo_gatilho,
               pp.intervalo_dias, pp.intervalo_horas
        FROM planos_preventivos pp
        WHERE pp.ativo=1
          AND (pp.equipamento_id=?
               OR pp.id IN (SELECT plano_id FROM planos_equipamentos WHERE equipamento_id=?))
        ORDER BY pp.tipo_gatilho,
                 COALESCE(pp.intervalo_dias, 99999),
                 COALESCE(pp.intervalo_horas, 99999),
                 pp.nome
    """, (eq_id, eq_id))

    snapshot = {
        'revisao': revisao_num,
        'gerado_em': datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
        'planos': []
    }
    for p in planos:
        checklist = query(
            "SELECT item FROM plano_checklist WHERE plano_id=? ORDER BY ordem",
            (p['id'],)
        )
        snapshot['planos'].append({
            'id':            p['id'],
            'nome':          p['nome'],
            'descricao':     p['descricao'] or '',
            'tipo_gatilho':  p['tipo_gatilho'],
            'intervalo_dias': p['intervalo_dias'],
            'intervalo_horas': p['intervalo_horas'],
            'checklist':     [c['item'] for c in checklist]
        })
    return json.dumps(snapshot, ensure_ascii=False)


def _aplicar_revisao(eq_id, nova_rev, motivo, user_id):
    """
    Aplica revisão a um equipamento.
    - Atualiza revisao_planos sempre.
    - Cria entrada em equipamento_revisoes apenas se ainda não existe para esta revisão.
    Retorna True se criou nova entrada, False se já existia.
    """
    execute("UPDATE equipamentos SET revisao_planos=?, atualizado_em=? WHERE id=?",
            (nova_rev, now(), eq_id))

    existente = query(
        "SELECT id FROM equipamento_revisoes WHERE equipamento_id=? AND revisao=?",
        (eq_id, nova_rev), one=True
    )
    if existente:
        return False

    snapshot = gerar_snapshot(eq_id, nova_rev)
    execute(
        """INSERT INTO equipamento_revisoes
           (equipamento_id, revisao, motivo, usuario_id, criado_em, conteudo_snapshot)
           VALUES (?,?,?,?,?,?)""",
        (eq_id, nova_rev, motivo, user_id, now(), snapshot)
    )
    log_audit('equipamento_revisoes', eq_id, 'definir_revisao',
              campo='revisao', valor_novo=str(nova_rev), usuario_id=user_id)
    return True


def register(preventiva_bp):

    @preventiva_bp.route('/lista-mestra')
    @login_required
    def lista_mestra():
        def valores_filtro(nome):
            valores = []
            for valor in request.args.getlist(nome):
                for parte in str(valor or '').split(','):
                    parte = parte.strip()
                    if parte and parte not in valores:
                        valores.append(parte)
            return valores

        busca   = request.args.get('q', '').strip()
        filtro_mf_lista = valores_filtro('mf')
        filtro_equipamento_lista = valores_filtro('equipamento')
        filtro_setor_lista = valores_filtro('setor')
        filtro_modelo_lista = valores_filtro('modelo')
        filtro_fabricante_lista = valores_filtro('fabricante')
        filtro_status_lista = valores_filtro('status')
        filtro_area_responsavel_lista = valores_filtro('area_responsavel')
        filtro_familia_lista = valores_filtro('familia')
        filtro_grupo_lista = valores_filtro('grupo')
        filtro_mf = filtro_mf_lista[0] if len(filtro_mf_lista) == 1 else ''
        filtro_equipamento = filtro_equipamento_lista[0] if len(filtro_equipamento_lista) == 1 else ''
        filtro_setor = filtro_setor_lista[0] if len(filtro_setor_lista) == 1 else ''
        filtro_modelo = filtro_modelo_lista[0] if len(filtro_modelo_lista) == 1 else ''
        filtro_fabricante = filtro_fabricante_lista[0] if len(filtro_fabricante_lista) == 1 else ''
        filtro_status = filtro_status_lista[0] if len(filtro_status_lista) == 1 else ''
        filtro_area_responsavel = filtro_area_responsavel_lista[0] if len(filtro_area_responsavel_lista) == 1 else ''
        filtro_familia = filtro_familia_lista[0] if len(filtro_familia_lista) == 1 else ''
        filtro_grupo = filtro_grupo_lista[0] if len(filtro_grupo_lista) == 1 else ''
        filtro_revisao = request.args.get('revisao', '').strip()
        filtro_planos = request.args.get('planos', '').strip()
        filtro_promovida = request.args.get('promovida', '').strip()
        ordenar = request.args.get('ordenar', '').strip()
        direcao = request.args.get('direcao', 'asc').strip().lower()
        colunas_ordenacao = {
            'mf': "CAST(REPLACE(REPLACE(REPLACE(UPPER(COALESCE(e.codigo,'')), 'MF', ''), ' ', ''), '-', '') AS INTEGER)",
            'descricao': 'LOWER(COALESCE(e.nome,\'\'))',
            'modelo': 'LOWER(COALESCE(e.modelo,\'\'))',
            'fabricante': 'LOWER(COALESCE(e.fabricante,\'\'))',
            'setor': 'LOWER(COALESCE(s.nome, e.fabrica,\'\'))',
            'data_instalacao': 'COALESCE(e.data_instalacao,\'\')',
            'valor_mf': 'COALESCE(e.valor_aquisicao, 0)',
            'familia': 'LOWER(COALESCE(e.familia,\'\'))',
            'grupo': 'LOWER(COALESCE(e.grupo,\'\'))',
            'status': 'LOWER(COALESCE(e.status,\'\'))',
            'area_responsavel': 'LOWER(COALESCE(e.area_responsavel,\'\'))',
            'revisao': 'COALESCE(e.revisao_planos, 0)',
            'planos': 'qtd_planos',
            'ultima_revisao': 'COALESCE(er.criado_em,\'\')',
        }
        if ordenar not in colunas_ordenacao:
            ordenar = ''
        if direcao not in ('asc', 'desc'):
            direcao = 'asc'

        def aplicar_lista(sql_base, params, expressao, valores, modo='igual'):
            valores = [v for v in valores if str(v or '').strip()]
            if not valores:
                return sql_base, params
            if modo == 'like':
                condicoes = []
                for valor in valores:
                    condicoes.append(f"LOWER({expressao}) LIKE LOWER(?)")
                    params.append(f'%{valor}%')
                sql_base += " AND (" + " OR ".join(condicoes) + ")"
                return sql_base, params
            marcas = ",".join(["?"] * len(valores))
            sql_base += f" AND LOWER({expressao}) IN ({marcas})"
            params.extend([str(v).lower() for v in valores])
            return sql_base, params

        def aplicar_filtros_base(sql_base, params, ignorar=''):
            if busca:
                termo = f'%{busca}%'
                sql_base += """ AND (
                    LOWER(e.nome) LIKE LOWER(?)
                    OR LOWER(e.codigo) LIKE LOWER(?)
                    OR LOWER(COALESCE(s.nome,'')) LIKE LOWER(?)
                    OR LOWER(COALESCE(e.fabrica,'')) LIKE LOWER(?)
                    OR LOWER(COALESCE(e.modelo,'')) LIKE LOWER(?)
                    OR LOWER(COALESCE(e.fabricante,'')) LIKE LOWER(?)
                    OR LOWER(COALESCE(e.familia,'')) LIKE LOWER(?)
                    OR LOWER(COALESCE(e.grupo,'')) LIKE LOWER(?)
                    OR LOWER(COALESCE(e.area_responsavel,'')) LIKE LOWER(?)
                    OR LOWER(COALESCE(e.status,'')) LIKE LOWER(?)
                    OR CAST(COALESCE(e.revisao_planos,0) AS TEXT) LIKE ?
                    OR LOWER(COALESCE(u.nome,'')) LIKE LOWER(?)
                    OR LOWER(COALESCE(er.motivo,'')) LIKE LOWER(?)
                    OR COALESCE(er.criado_em,'') LIKE ?
                )"""
                params.extend([termo] * 14)
            if ignorar != 'mf':
                sql_base, params = aplicar_lista(sql_base, params, "e.codigo", filtro_mf_lista)
            if ignorar != 'equipamento':
                sql_base, params = aplicar_lista(sql_base, params, "e.nome", filtro_equipamento_lista)
            if ignorar != 'setor':
                sql_base, params = aplicar_lista(sql_base, params, "COALESCE(s.nome, e.fabrica,'')", filtro_setor_lista)
            if ignorar != 'modelo':
                sql_base, params = aplicar_lista(sql_base, params, "COALESCE(e.modelo,'')", filtro_modelo_lista)
            if ignorar != 'fabricante':
                sql_base, params = aplicar_lista(sql_base, params, "COALESCE(e.fabricante,'')", filtro_fabricante_lista)
            if ignorar != 'status':
                sql_base, params = aplicar_lista(sql_base, params, "COALESCE(e.status,'')", filtro_status_lista)
            if ignorar != 'area_responsavel':
                sql_base, params = aplicar_lista(sql_base, params, "COALESCE(e.area_responsavel,'')", filtro_area_responsavel_lista)
            if ignorar != 'familia':
                sql_base, params = aplicar_lista(sql_base, params, "COALESCE(e.familia,'')", filtro_familia_lista)
            if ignorar != 'grupo':
                sql_base, params = aplicar_lista(sql_base, params, "COALESCE(e.grupo,'')", filtro_grupo_lista)
            return sql_base, params

        def opcoes_filtro(campo, expressao, limite=2500):
            base = """
                SELECT DISTINCT TRIM(COALESCE({expr}, '')) AS valor
                FROM equipamentos e
                LEFT JOIN setores s ON s.id=e.setor_id
                LEFT JOIN equipamento_revisoes er ON er.id=(
                    SELECT er2.id FROM equipamento_revisoes er2
                    WHERE er2.equipamento_id=e.id
                    ORDER BY er2.revisao DESC LIMIT 1
                )
                LEFT JOIN usuarios u ON u.id=er.usuario_id
                WHERE TRIM(COALESCE({expr}, '')) <> ''
            """.format(expr=expressao)
            params = []
            base, params = aplicar_filtros_base(base, params, ignorar=campo)
            base += " ORDER BY valor COLLATE NOCASE LIMIT ?"
            params.append(limite)
            return [row['valor'] for row in query(base, params)]

        filter_options = {
            'mf': opcoes_filtro('mf', 'e.codigo'),
            'equipamento': opcoes_filtro('equipamento', 'e.nome'),
            'setor': opcoes_filtro('setor', "COALESCE(s.nome, e.fabrica, '')"),
            'modelo': opcoes_filtro('modelo', 'e.modelo'),
            'fabricante': opcoes_filtro('fabricante', 'e.fabricante'),
            'status': opcoes_filtro('status', 'e.status'),
            'area_responsavel': opcoes_filtro('area_responsavel', 'e.area_responsavel'),
            'familia': opcoes_filtro('familia', 'e.familia'),
            'grupo': opcoes_filtro('grupo', 'e.grupo'),
        }

        sql = """
            SELECT e.id, e.codigo, e.nome, e.modelo, e.fabricante, e.fabrica, e.status,
                   e.data_instalacao, e.valor_aquisicao, e.familia, e.grupo, e.area_responsavel,
                   s.nome as setor_nome,
                   e.revisao_planos,
                   er.id IS NOT NULL as tem_revisao,
                   (SELECT COUNT(*) FROM planos_preventivos pp
                    WHERE pp.ativo=1
                      AND (pp.equipamento_id=e.id
                           OR pp.id IN (
                               SELECT plano_id FROM planos_equipamentos WHERE equipamento_id=e.id
                           ))) as qtd_planos,
                   er.id         as ultima_rev_id,
                   er.criado_em  as ultima_rev_em,
                   er.motivo     as ultima_rev_motivo,
                   u.nome        as ultima_rev_por
            FROM equipamentos e
            LEFT JOIN setores s ON s.id=e.setor_id
            LEFT JOIN equipamento_revisoes er ON er.id=(
                SELECT er2.id FROM equipamento_revisoes er2
                WHERE er2.equipamento_id=e.id
                ORDER BY er2.revisao DESC LIMIT 1
            )
            LEFT JOIN usuarios u ON u.id=er.usuario_id
            WHERE 1=1
        """
        args = []
        if busca:
            termo = f'%{busca}%'
            sql += """ AND (
                LOWER(e.nome) LIKE LOWER(?)
                OR LOWER(e.codigo) LIKE LOWER(?)
                OR LOWER(COALESCE(s.nome,'')) LIKE LOWER(?)
                OR LOWER(COALESCE(e.fabrica,'')) LIKE LOWER(?)
                OR LOWER(COALESCE(e.modelo,'')) LIKE LOWER(?)
                OR LOWER(COALESCE(e.fabricante,'')) LIKE LOWER(?)
                OR LOWER(COALESCE(e.familia,'')) LIKE LOWER(?)
                OR LOWER(COALESCE(e.grupo,'')) LIKE LOWER(?)
                OR LOWER(COALESCE(e.area_responsavel,'')) LIKE LOWER(?)
                OR LOWER(COALESCE(e.status,'')) LIKE LOWER(?)
                OR CAST(COALESCE(e.revisao_planos,0) AS TEXT) LIKE ?
                OR CAST((SELECT COUNT(*) FROM planos_preventivos pf
                         WHERE pf.ativo=1 AND
                         (pf.equipamento_id=e.id OR pf.id IN (
                            SELECT plano_id FROM planos_equipamentos
                            WHERE equipamento_id=e.id
                         ))) AS TEXT) LIKE ?
                OR LOWER(COALESCE(u.nome,'')) LIKE LOWER(?)
                OR LOWER(COALESCE(er.motivo,'')) LIKE LOWER(?)
                OR COALESCE(er.criado_em,'') LIKE ?
            )"""
            args.extend([termo] * 15)
        sql, args = aplicar_lista(sql, args, "e.codigo", filtro_mf_lista)
        sql, args = aplicar_lista(sql, args, "e.nome", filtro_equipamento_lista)
        sql, args = aplicar_lista(sql, args, "COALESCE(s.nome, e.fabrica,'')", filtro_setor_lista)
        sql, args = aplicar_lista(sql, args, "COALESCE(e.modelo,'')", filtro_modelo_lista)
        sql, args = aplicar_lista(sql, args, "COALESCE(e.fabricante,'')", filtro_fabricante_lista)
        sql, args = aplicar_lista(sql, args, "COALESCE(e.status,'')", filtro_status_lista)
        sql, args = aplicar_lista(sql, args, "COALESCE(e.area_responsavel,'')", filtro_area_responsavel_lista)
        sql, args = aplicar_lista(sql, args, "COALESCE(e.familia,'')", filtro_familia_lista)
        sql, args = aplicar_lista(sql, args, "COALESCE(e.grupo,'')", filtro_grupo_lista)
        if filtro_revisao:
            sql += " AND CAST(COALESCE(e.revisao_planos,0) AS TEXT) = ?"
            args.append(filtro_revisao)
        if filtro_planos:
            sql += """ AND CAST((SELECT COUNT(*) FROM planos_preventivos pf
                         WHERE pf.ativo=1 AND
                         (pf.equipamento_id=e.id OR pf.id IN (
                            SELECT plano_id FROM planos_equipamentos
                            WHERE equipamento_id=e.id
                         ))) AS TEXT) = ?"""
            args.append(filtro_planos)
        if filtro_promovida:
            sql += " AND LOWER(COALESCE(u.nome,'')) LIKE LOWER(?)"
            args.append(f'%{filtro_promovida}%')
        # Botão "Sem família": MFs que ainda não receberam família.
        filtro_sem_familia = request.args.get('sem_familia', '').strip() == '1'
        sql_sem_familia_base, args_sem_familia_base = sql, list(args)
        if filtro_sem_familia:
            sql += " AND TRIM(COALESCE(e.familia,''))=''"
        if ordenar:
            sql += f" ORDER BY {colunas_ordenacao[ordenar]} {direcao.upper()}, e.codigo"
        else:
            sql += " ORDER BY e.fabrica, e.codigo"

        equipamentos_completos = query(sql, args)
        sem_revisao  = sum(1 for e in equipamentos_completos if not e['tem_revisao'])
        # Contagem respeita os demais filtros (setor, área, status...), com ou sem o botão ativo.
        sem_familia_total = query(
            "SELECT COUNT(*) AS n FROM (" + sql_sem_familia_base + " AND TRIM(COALESCE(e.familia,''))='')",
            args_sem_familia_base, one=True)['n']
        link_args = request.args.to_dict(flat=False)
        link_args.pop('pagina', None)
        if filtro_sem_familia:
            link_args.pop('sem_familia', None)
        else:
            link_args['sem_familia'] = ['1']
        link_sem_familia = url_for('preventiva.lista_mestra', **link_args)
        totais = {
            'ativos': sum(1 for e in equipamentos_completos if e['status'] == 'ativo'),
            'inativos': sum(1 for e in equipamentos_completos if e['status'] == 'inativo'),
            'excluidos': sum(1 for e in equipamentos_completos if e['status'] in ('excluido', 'fora_de_uso', 'sucateado')),
        }
        por_pagina = 100
        pagina = max(1, request.args.get('pagina', 1, type=int))
        total_registros = len(equipamentos_completos)
        total_paginas = max(1, (total_registros + por_pagina - 1) // por_pagina)
        pagina = min(pagina, total_paginas)
        inicio = (pagina - 1) * por_pagina
        equipamentos = equipamentos_completos[inicio:inicio + por_pagina]

        return render_template('preventiva/lista_mestra.html',
                               equipamentos=equipamentos,
                               totais=totais,
                               sem_revisao=sem_revisao,
                               busca=busca,
                               filtro_mf=filtro_mf,
                               filtro_mf_lista=filtro_mf_lista,
                               filtro_equipamento=filtro_equipamento,
                               filtro_equipamento_lista=filtro_equipamento_lista,
                               filtro_setor=filtro_setor,
                               filtro_setor_lista=filtro_setor_lista,
                               filtro_modelo=filtro_modelo,
                               filtro_modelo_lista=filtro_modelo_lista,
                               filtro_fabricante=filtro_fabricante,
                               filtro_fabricante_lista=filtro_fabricante_lista,
                               filtro_status=filtro_status,
                               filtro_status_lista=filtro_status_lista,
                               filtro_area_responsavel=filtro_area_responsavel,
                               filtro_area_responsavel_lista=filtro_area_responsavel_lista,
                               filtro_familia=filtro_familia,
                               filtro_familia_lista=filtro_familia_lista,
                               filtro_grupo=filtro_grupo,
                               filtro_grupo_lista=filtro_grupo_lista,
                               filter_options=filter_options,
                               filtro_revisao=filtro_revisao,
                               filtro_planos=filtro_planos,
                               filtro_promovida=filtro_promovida,
                               filtro_sem_familia=filtro_sem_familia,
                               sem_familia_total=sem_familia_total,
                               link_sem_familia=link_sem_familia,
                               ordenar=ordenar,
                               direcao=direcao,
                               pagina=pagina,
                               total_paginas=total_paginas,
                               total_registros=total_registros)


    @preventiva_bp.route('/lista-mestra/<int:eid>/definir-revisao', methods=['POST'])
    @role_required('admin', 'manutencao', 'sgq')
    def definir_revisao(eid):
        eq = query("SELECT * FROM equipamentos WHERE id=?", (eid,), one=True)
        if not eq:
            flash('Equipamento não encontrado.', 'danger')
            return redirect(url_for('preventiva.lista_mestra'))

        nova_rev_str = request.form.get('revisao', '').strip()
        motivo       = request.form.get('motivo', '').strip() or None

        if not nova_rev_str.isdigit() or int(nova_rev_str) < 0:
            flash('Número de revisão inválido — deve ser um inteiro (0 ou maior).', 'danger')
            return redirect(url_for('preventiva.lista_mestra'))

        nova_rev = int(nova_rev_str)

        _aplicar_revisao(eid, nova_rev, motivo, session['user_id'])

        msg = f'Rev. {nova_rev:02d} registrada — {eq["codigo"]} {eq["nome"]}.'
        flash(msg, 'success')
        return redirect(url_for('preventiva.lista_mestra'))


    @preventiva_bp.route('/lista-mestra/<int:eid>/historico')
    @login_required
    def historico_revisoes(eid):
        eq = query("""
            SELECT e.*, s.nome as setor_nome
            FROM equipamentos e LEFT JOIN setores s ON s.id=e.setor_id
            WHERE e.id=?
        """, (eid,), one=True)
        if not eq:
            flash('Equipamento não encontrado.', 'danger')
            return redirect(url_for('preventiva.lista_mestra'))

        revisoes = query("""
            SELECT er.*,
                   u.nome as usuario_nome,
                   CASE WHEN er.conteudo_snapshot IS NOT NULL THEN 1 ELSE 0 END as tem_snapshot
            FROM equipamento_revisoes er
            LEFT JOIN usuarios u ON u.id=er.usuario_id
            WHERE er.equipamento_id=?
            ORDER BY er.revisao DESC
        """, (eid,))

        # Planos ativos: primários e secundários
        planos_atuais = query("""
            SELECT pp.id, pp.nome, pp.tipo_gatilho,
                   pp.intervalo_dias, pp.intervalo_horas,
                   (SELECT COUNT(*) FROM plano_checklist WHERE plano_id=pp.id) as qtd_checklist
            FROM planos_preventivos pp
            WHERE pp.ativo=1
              AND (pp.equipamento_id=?
                   OR pp.id IN (SELECT plano_id FROM planos_equipamentos WHERE equipamento_id=?))
            ORDER BY pp.tipo_gatilho,
                     COALESCE(pp.intervalo_dias, 99999),
                     COALESCE(pp.intervalo_horas, 99999),
                     pp.nome
        """, (eid, eid))

        return render_template('preventiva/historico_revisoes.html',
                               eq=eq, revisoes=revisoes, planos_atuais=planos_atuais)


    @preventiva_bp.route('/lista-mestra/snapshot/<int:rev_id>')
    @login_required
    def ver_snapshot(rev_id):
        rev = query("""
            SELECT er.*, e.codigo, e.nome as eq_nome, e.id as eq_id,
                   s.nome as setor_nome, u.nome as usuario_nome
            FROM equipamento_revisoes er
            JOIN equipamentos e ON e.id=er.equipamento_id
            LEFT JOIN setores s ON s.id=e.setor_id
            LEFT JOIN usuarios u ON u.id=er.usuario_id
            WHERE er.id=?
        """, (rev_id,), one=True)
        if not rev:
            flash('Revisão não encontrada.', 'danger')
            return redirect(url_for('preventiva.lista_mestra'))

        snapshot = None
        if rev['conteudo_snapshot']:
            try:
                snapshot = json.loads(rev['conteudo_snapshot'])
            except Exception:
                snapshot = None

        return render_template('preventiva/ver_snapshot.html', rev=rev, snapshot=snapshot)
