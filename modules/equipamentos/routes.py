"""Módulo Equipamentos — CRUD, histórico, QR e posição na planta"""
import io
import os
import sqlite3
from flask import Blueprint, render_template, request, redirect, url_for, flash, session, send_file, current_app, jsonify
from modules.db import get_db, query, execute, now, log_audit
from modules.auth import login_required, role_required, get_user_filtro, sql_setor_filter, get_current_user

equipamentos_bp = Blueprint('equipamentos', __name__)

TIPOS_MANUTENCAO = ['preventiva', 'corretiva']
STATUS_OPT = ['ativo', 'inativo', 'fora_de_uso', 'sucateado']

AREAS_RESPONSAVEIS_PADRAO = ['Manutenção', 'Produção', 'Qualidade', 'Ferramentaria', 'Engenharia']


def areas_responsaveis_opcoes():
    """Valores já usados em equipamentos.area_responsavel + lista padrão (sem duplicar)."""
    try:
        usados = [r['area'] for r in query(
            "SELECT DISTINCT TRIM(area_responsavel) AS area FROM equipamentos "
            "WHERE TRIM(COALESCE(area_responsavel,''))<>'' ORDER BY 1")]
    except Exception:
        usados = []
    vistos, opcoes = set(), []
    for area in usados + AREAS_RESPONSAVEIS_PADRAO:
        chave = area.casefold()
        if chave not in vistos:
            vistos.add(chave)
            opcoes.append(area)
    return sorted(opcoes, key=str.casefold)


@equipamentos_bp.context_processor
def _ctx_areas_responsaveis():
    if request.endpoint in ('equipamentos.novo', 'equipamentos.editar'):
        return {'areas_responsaveis': areas_responsaveis_opcoes()}
    return {}


def proximo_codigo_mf():
    row = query("""
        SELECT COALESCE(MAX(CAST(REPLACE(REPLACE(UPPER(codigo),'MF',''),' ','') AS INTEGER)), 0) AS ultimo
        FROM equipamentos WHERE UPPER(REPLACE(codigo,' ','')) GLOB 'MF[0-9]*'
    """, one=True)
    return f"MF{(row['ultimo'] or 0) + 1}"


def _valor_monetario(valor):
    texto = str(valor or '').strip().replace('R$', '').replace(' ', '')
    if not texto:
        return None
    if ',' in texto:
        texto = texto.replace('.', '').replace(',', '.')
    try:
        return float(texto)
    except ValueError:
        return None


@equipamentos_bp.route('/')
@login_required
def lista():
    fabrica   = request.args.get('fabrica', '')
    setor_ids = request.args.getlist('setor_id')
    status    = request.args.get('status', 'ativo')
    tipo      = request.args.get('tipo', '')
    busca     = request.args.get('busca', '').strip()
    nomes     = request.args.getlist('nome')
    lider_id  = request.args.get('lider_id', '')
    ordem_mf  = request.args.get('ordem_mf', 'asc')

    sql = """
        SELECT e.*, s.nome as setor_nome, s.fabrica as fab,
               s.lider_id as setor_lider_id,
               c_lider.nome as lider_nome,
               (SELECT COUNT(*) FROM ordens_servico WHERE equipamento_id=e.id AND status NOT IN ('validada','cancelada')) as os_abertas,
               (SELECT MAX(data_leitura) FROM horimetro_leituras WHERE equipamento_id=e.id) as ultima_leitura,
               (SELECT COUNT(*) FROM planos_preventivos WHERE equipamento_id=e.id AND ativo=1) as qtd_planos
        FROM equipamentos e
        LEFT JOIN setores s ON s.id=e.setor_id
        LEFT JOIN setor_responsaveis sr_lider ON sr_lider.setor_id=s.id AND sr_lider.papel='lider'
        LEFT JOIN colaboradores c_lider ON c_lider.id=sr_lider.colaborador_id
        WHERE 1=1
    """
    args = []
    if fabrica:
        sql += " AND e.fabrica=?"
        args.append(fabrica)
    if setor_ids:
        ph = ','.join('?' * len(setor_ids))
        sql += f" AND e.setor_id IN ({ph})"
        args += setor_ids
    if status:
        sql += " AND e.status=?"
        args.append(status)
    if tipo:
        sql += " AND (',' || COALESCE(e.tipo_manutencao,'') || ',') LIKE ?"
        args.append(f'%,{tipo},%')
    if busca:
        sql += " AND (e.codigo LIKE ? OR e.nome LIKE ? OR e.fabricante LIKE ? OR e.modelo LIKE ?)"
        args += [f'%{busca}%'] * 4
    if nomes:
        nome_conds = ' OR '.join('e.nome=?' for _ in nomes)
        sql += f" AND ({nome_conds})"
        args += nomes
    if lider_id:
        sql += " AND EXISTS (SELECT 1 FROM setor_responsaveis WHERE setor_id=s.id AND colaborador_id=? AND papel='lider')"
        args.append(lider_id)

    filtro = get_user_filtro()
    cl, fa = sql_setor_filter(filtro)
    sql  += cl
    args += fa

    direcao = 'DESC' if ordem_mf == 'desc' else 'ASC'
    sql += f" ORDER BY CAST(REPLACE(REPLACE(UPPER(e.codigo),'MF',''),' ','') AS INTEGER) {direcao}"

    equipamentos = query(sql, args)

    if filtro and filtro['tipo'] == 'lider' and filtro['setor_ids']:
        ph = ','.join('?' * len(filtro['setor_ids']))
        setores = query(f"""
            SELECT s.* FROM setores s
            WHERE s.id IN ({ph})
              AND EXISTS (SELECT 1 FROM equipamentos e WHERE e.setor_id=s.id)
            ORDER BY s.fabrica, s.nome
        """, filtro['setor_ids'])
    else:
        setores = query("SELECT s.* FROM setores s WHERE s.ativo=1 ORDER BY s.fabrica, s.nome")

    todos_nomes = query("""
        SELECT e.nome, GROUP_CONCAT(DISTINCT e.setor_id) as setor_ids
        FROM equipamentos e WHERE e.status='ativo'
        GROUP BY e.nome ORDER BY e.nome
    """)

    lideres = query("""
        SELECT DISTINCT c.id, c.nome
        FROM colaboradores c
        JOIN setor_responsaveis sr ON sr.colaborador_id=c.id AND sr.papel='lider'
        JOIN setores s ON s.id=sr.setor_id WHERE s.ativo=1 ORDER BY c.nome
    """)

    return render_template('equipamentos/lista.html',
                           equipamentos=equipamentos, setores=setores,
                           fabrica=fabrica, setor_ids=setor_ids,
                           status=status, tipo=tipo, busca=busca, nomes=nomes,
                           lider_id=lider_id, lideres=lideres,
                           ordem_mf=ordem_mf,
                           proximo_codigo=proximo_codigo_mf(),
                           todos_nomes=todos_nomes,
                           tipos_manutencao=TIPOS_MANUTENCAO, filtro=filtro)


@equipamentos_bp.route('/maquinas-criticas')
@login_required
def maquinas_criticas():
    busca = request.args.get('busca', '').strip()
    args = []
    filtro_busca = ''
    if busca:
        termo = f"%{busca}%"
        filtro_busca = " AND (e.codigo LIKE ? OR e.nome LIKE ? OR s.nome LIKE ? OR e.local_setor LIKE ?)"
        args = [termo, termo, termo, termo]

    criticas = query("""
        SELECT e.id, e.codigo, e.nome, e.fabricante, e.modelo, e.local_setor,
               e.status, s.nome AS setor_nome, s.fabrica AS setor_fabrica
        FROM equipamentos e
        LEFT JOIN setores s ON s.id=e.setor_id
        WHERE COALESCE(e.mf_critica, 0) <> -1
    """ + filtro_busca + " ORDER BY s.nome, e.codigo", args)

    opcoes_busca = query("""
        SELECT e.codigo, e.nome, s.nome AS setor_nome
        FROM equipamentos e
        LEFT JOIN setores s ON s.id=e.setor_id
        WHERE COALESCE(e.mf_critica, 0) <> -1
        ORDER BY e.codigo, e.nome
    """)

    disponiveis = query("""
        SELECT e.id, e.codigo, e.nome, s.nome AS setor_nome
        FROM equipamentos e
        LEFT JOIN setores s ON s.id=e.setor_id
        WHERE COALESCE(e.mf_critica, 0) = -1
        ORDER BY e.codigo, e.nome
    """)

    return render_template('equipamentos/maquinas_criticas.html',
                           criticas=criticas, disponiveis=disponiveis,
                           opcoes_busca=opcoes_busca, busca=busca)


@equipamentos_bp.route('/maquinas-criticas/adicionar', methods=['POST'])
@role_required('admin', 'manutencao', 'sgq')
def maquinas_criticas_adicionar():
    ids = [int(valor) for valor in request.form.getlist('equipamento_ids') if valor.isdigit()]
    if not ids:
        flash('Selecione ao menos uma máquina da Lista Mestra.', 'warning')
        return redirect(url_for('equipamentos.maquinas_criticas'))

    placeholders = ','.join('?' for _ in ids)
    execute(
        f"UPDATE equipamentos SET mf_critica=1, atualizado_em=? WHERE id IN ({placeholders})",
        [now(), *ids]
    )
    for eid in ids:
        log_audit('equipamentos', eid, 'maquina_critica_adicionada',
                  campo='mf_critica', valor_novo='1', usuario_id=session.get('user_id'))
    flash(f'{len(ids)} máquina(s) adicionada(s) à relação de críticas.', 'success')
    return redirect(url_for('equipamentos.maquinas_criticas'))


@equipamentos_bp.route('/maquinas-criticas/<int:eid>/remover', methods=['POST'])
@role_required('admin', 'manutencao', 'sgq')
def maquinas_criticas_remover(eid):
    equipamento = query("SELECT id, codigo FROM equipamentos WHERE id=? AND COALESCE(mf_critica,0)<>-1",
                        (eid,), one=True)
    if not equipamento:
        flash('Máquina crítica não encontrada.', 'warning')
        return redirect(url_for('equipamentos.maquinas_criticas'))

    execute("UPDATE equipamentos SET mf_critica=-1, atualizado_em=? WHERE id=?", (now(), eid))
    log_audit('equipamentos', eid, 'maquina_critica_removida',
              campo='mf_critica', valor_novo='-1', usuario_id=session.get('user_id'))
    flash(f"{equipamento['codigo']} removida da relação de máquinas críticas.", 'success')
    return redirect(url_for('equipamentos.maquinas_criticas'))


@equipamentos_bp.route('/novo', methods=['GET', 'POST'])
@role_required('admin', 'manutencao', 'sgq')
def novo():
    setores = query("SELECT * FROM setores WHERE ativo=1 ORDER BY fabrica, nome")
    if request.method == 'POST':
        valor_mf = request.form.get('valor_mf', '').strip()
        if not valor_mf.isdigit() or int(valor_mf) < 1:
            flash('Informe um valor de MF válido.', 'danger')
            return render_template('equipamentos/form.html', equipamento=None, setores=setores,
                                   proximo_codigo=proximo_codigo_mf(), tipos_manutencao=TIPOS_MANUTENCAO)
        codigo = f'MF{int(valor_mf)}'
        nome = request.form['nome'].strip()
        fabrica = 'Fab 1'
        setor_id = request.form.get('setor_id') or None
        tipos_sel = request.form.getlist('tipo_manutencao')
        tipo_manutencao = ','.join(tipos_sel) if tipos_sel else None
        try:
            eid = execute(
                """INSERT INTO equipamentos
                   (codigo, nome, fabricante, modelo, numero_serie, capacidade, fabrica,
                    setor_id, local_setor, data_instalacao, valor_aquisicao, status, tipo_manutencao,
                    controla_horimetro, controla_vazao_gas, controla_identificacao,
                    observacoes, criado_em, criado_por, familia, grupo, area_responsavel)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (codigo, nome,
                 request.form.get('fabricante', '').strip() or None,
                 request.form.get('modelo', '').strip() or None,
                 request.form.get('numero_serie', '').strip() or None,
                 request.form.get('capacidade', '').strip() or None,
                 fabrica, setor_id,
                 request.form.get('local_setor', '').strip() or None,
                 request.form.get('data_instalacao') or None,
                 _valor_monetario(request.form.get('valor_aquisicao')),
                 request.form.get('status', 'ativo'),
                 tipo_manutencao,
                 1 if request.form.get('controla_horimetro') else 0,
                 1 if request.form.get('controla_vazao_gas') else 0,
                 1 if request.form.get('controla_identificacao') else 0,
                 request.form.get('observacoes', '').strip() or None,
                 now(), session.get('user_id'),
                 request.form.get('familia', '').strip() or None,
                 request.form.get('grupo', '').strip() or None,
                 request.form.get('area_responsavel', '').strip() or None)
            )
        except sqlite3.IntegrityError:
            flash(f'Já existe um equipamento cadastrado com o código "{codigo}". Use um código diferente.', 'danger')
            return render_template('equipamentos/form.html', equipamento=None, setores=setores,
                                   proximo_codigo=proximo_codigo_mf(),
                                   tipos_manutencao=TIPOS_MANUTENCAO)
        log_audit('equipamentos', eid, 'insert', usuario_id=session.get('user_id'))
        flash('Equipamento cadastrado com sucesso.', 'success')
        if request.form.get('return_to') == 'lista':
            return redirect(url_for('equipamentos.lista'))
        return redirect(url_for('equipamentos.detalhe', eid=eid))
    return render_template('equipamentos/form.html', equipamento=None, setores=setores,
                           proximo_codigo=proximo_codigo_mf(),
                           tipos_manutencao=TIPOS_MANUTENCAO)

@equipamentos_bp.route('/setor/novo', methods=['POST'])
@role_required('admin', 'manutencao', 'sgq')
def criar_setor():
    nome = request.form.get('nome', '').strip()
    if not nome:
        return jsonify(ok=False, erro='Informe o nome do setor.'), 400
    existente = query("SELECT id, nome FROM setores WHERE LOWER(nome)=LOWER(?) AND ativo=1", (nome,), one=True)
    if existente:
        return jsonify(ok=True, id=existente['id'], nome=existente['nome'])
    sid = execute(
        "INSERT INTO setores (nome, fabrica, ativo, criado_em) VALUES (?,'Fab 1',1,?)",
        (nome, now())
    )
    log_audit('setores', sid, 'insert', usuario_id=session.get('user_id'))
    return jsonify(ok=True, id=sid, nome=nome)


@equipamentos_bp.route('/<int:eid>')
@login_required
def detalhe(eid):
    eq = query("""
        SELECT e.*, s.nome as setor_nome, s.fabrica as fab,
               u.nome as criado_por_nome
        FROM equipamentos e
        LEFT JOIN setores s ON s.id=e.setor_id
        LEFT JOIN usuarios u ON u.id=e.criado_por
        WHERE e.id=?
    """, (eid,), one=True)
    if not eq:
        flash('Equipamento não encontrado.', 'danger')
        return redirect(url_for('equipamentos.lista'))

    historico_os = query("""
        SELECT os.*, u.nome as executor_nome,
               ul.nome as lider_nome
        FROM ordens_servico os
        LEFT JOIN colaboradores u ON u.id=os.executor_id
        LEFT JOIN colaboradores ul ON ul.id=os.lider_validador_id
        WHERE os.equipamento_id=?
        ORDER BY os.criado_em DESC LIMIT 50
    """, (eid,))

    leituras_manuais = query("""
        SELECT h.data_leitura, h.horas, u.nome as registrado_nome,
               h.observacao, 'manual' as origem, NULL as plano_nome
        FROM horimetro_leituras h
        LEFT JOIN usuarios u ON u.id=h.registrado_por
        WHERE h.equipamento_id=?
        ORDER BY h.data_leitura DESC
    """, (eid,))

    leituras_manut = query("""
        SELECT ep.data_execucao as data_leitura,
               ep.leitura_horimetro as horas,
               c.nome as registrado_nome,
               NULL as observacao,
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

    leituras_plano = query("""
        SELECT pp.ultima_execucao_data as data_leitura,
               pp.ultima_execucao_horas as horas,
               NULL as observacao,
               NULL as registrado_nome,
               'plano' as origem,
               pp.nome as plano_nome
        FROM planos_preventivos pp
        WHERE pp.equipamento_id=?
          AND pp.ultima_execucao_horas IS NOT NULL
          AND pp.ultima_execucao_data IS NOT NULL
          AND pp.tipo_gatilho IN ('horimetro', 'duplo')
    """, (eid,))

    manuais_set = {(dict(r)['data_leitura'], dict(r)['horas']) for r in leituras_manuais}
    manut_set   = {(dict(r)['data_leitura'], dict(r)['horas']) for r in leituras_manut}
    plano_rows  = [dict(r) for r in leituras_plano
                   if (r['data_leitura'], r['horas']) not in manuais_set
                   and (r['data_leitura'], r['horas']) not in manut_set]

    leituras = sorted(
        [dict(r) for r in leituras_manuais] +
        [dict(r) for r in leituras_manut] +
        plano_rows,
        key=lambda r: (r['data_leitura'] or ''), reverse=True
    )[:10]

    tem_horimetro = bool(eq['controla_horimetro']) or any(
        p['tipo_gatilho'] in ('horimetro', 'duplo')
        for p in query("""
            SELECT tipo_gatilho FROM planos_preventivos
            WHERE equipamento_id=? AND ativo=1
        """, (eid,))
    )

    documentos = query("""
        SELECT d.*, u.nome as enviado_nome
        FROM documentos d LEFT JOIN usuarios u ON u.id=d.enviado_por
        WHERE d.equipamento_id=? AND d.status='ativo'
        ORDER BY d.tipo, d.titulo
    """, (eid,))

    planos = query("""
        SELECT * FROM planos_preventivos
        WHERE ativo=1
          AND (equipamento_id=?
               OR id IN (SELECT plano_id FROM planos_equipamentos WHERE equipamento_id=?))
        ORDER BY nome
    """, (eid, eid))

    historico_localizacao = query("""
        SELECT h.*,
               sa.nome as setor_anterior_nome, sn.nome as setor_novo_nome,
               u.nome as usuario_nome
        FROM equipamento_localizacao_historico h
        LEFT JOIN setores sa ON sa.id=h.setor_id_anterior
        LEFT JOIN setores sn ON sn.id=h.setor_id_novo
        LEFT JOIN usuarios u ON u.id=h.usuario_id
        WHERE h.equipamento_id=?
        ORDER BY h.criado_em DESC
    """, (eid,))

    habilitados = query("""
        SELECT c.id, c.nome, c.cargo,
               COUNT(DISTINCT pt.pdca_id) as num_pdcas,
               MAX(p.data_treinamento) as ultima_data,
               MIN(p.numero) as primeiro_pdca
        FROM colaboradores c
        JOIN pdca_treinados pt ON pt.colaborador_id=c.id
        JOIN pdca_treinamento p ON p.id=pt.pdca_id
        JOIN pdca_equipamentos pe ON pe.pdca_id=p.id
        WHERE pe.equipamento_id=? AND c.ativo=1
        GROUP BY c.id
        ORDER BY c.nome
    """, (eid,))

    nr12_status = query(
        "SELECT * FROM nr12_status_eq WHERE equipamento_id=?", (eid,), one=True
    )

    _docs_nr12_raw = query("""
        SELECT tipo, id, titulo, arquivo, nome_original
        FROM documentos
        WHERE equipamento_id=? AND status='ativo'
          AND tipo IN ('laudo','manual','procedimento_trabalho','procedimento_seguranca','medicao_nr10')
        ORDER BY tipo, criado_em DESC
    """, (eid,))
    docs_nr12_por_tipo = {}
    for d in _docs_nr12_raw:
        t = d['tipo']
        if t not in docs_nr12_por_tipo:
            docs_nr12_por_tipo[t] = dict(d)

    nr13_status = query(
        "SELECT * FROM nr13_status_eq WHERE equipamento_id=?", (eid,), one=True
    )
    doc_nr13 = query("""
        SELECT id, titulo, arquivo, nome_original
        FROM documentos
        WHERE equipamento_id=? AND status='ativo' AND tipo='laudo_nr13'
        ORDER BY criado_em DESC
        LIMIT 1
    """, (eid,), one=True)

    historico_nr12_conf = query("""
        SELECT c.*, u.nome as executor_nome, pp.nome as plano_nome
        FROM nr12_conferencias c
        LEFT JOIN usuarios u ON u.id = c.registrado_por
        LEFT JOIN planos_preventivos pp ON pp.id = c.plano_id
        WHERE c.equipamento_id = ?
        ORDER BY c.data_conferencia DESC, c.id DESC
    """, (eid,))

    _cur = query("SELECT nome FROM usuarios WHERE id=?", (session.get('user_id'),), one=True)
    current_user_nome = _cur['nome'] if _cur else ''

    vazao_gas_leituras = []
    if eq['controla_vazao_gas']:
        vazao_gas_leituras = query("""
            SELECT vg.*, u.nome as usuario_nome
            FROM vazao_gas_leituras vg
            LEFT JOIN usuarios u ON u.id=vg.usuario_id
            WHERE vg.equipamento_id=?
            ORDER BY vg.data DESC, vg.criado_em DESC
            LIMIT 10
        """, (eid,))

    return render_template('equipamentos/detalhe.html',
                           eq=eq, historico_os=historico_os,
                           leituras=leituras, documentos=documentos, planos=planos,
                           historico_localizacao=historico_localizacao,
                           habilitados=habilitados, tem_horimetro=tem_horimetro,
                           nr12_status=nr12_status,
                           docs_nr12_por_tipo=docs_nr12_por_tipo,
                           nr13_status=nr13_status,
                           doc_nr13=doc_nr13,
                           historico_nr12_conf=historico_nr12_conf,
                           current_user_nome=current_user_nome,
                           vazao_gas_leituras=vazao_gas_leituras,
                           vazao_gas_ref_min=10, vazao_gas_ref_max=15,
                           hoje=now()[:10])


@equipamentos_bp.route('/<int:eid>/editar', methods=['GET', 'POST'])
@role_required('admin', 'manutencao', 'sgq')
def editar(eid):
    eq = query("SELECT * FROM equipamentos WHERE id=?", (eid,), one=True)
    setores = query("SELECT * FROM setores WHERE ativo=1 ORDER BY fabrica, nome")
    if not eq:
        flash('Equipamento não encontrado.', 'danger')
        return redirect(url_for('equipamentos.lista'))
    if request.method == 'POST':
        tipos_sel = request.form.getlist('tipo_manutencao')
        tipo_manutencao = ','.join(tipos_sel) if tipos_sel else None
        valor_mf = request.form.get('valor_mf', '').strip()
        if not valor_mf.isdigit() or int(valor_mf) < 1:
            flash('Informe um valor de MF válido.', 'danger')
            return render_template('equipamentos/form.html', equipamento=eq, setores=setores,
                                   tipos_manutencao=TIPOS_MANUTENCAO)
        codigo = f'MF{int(valor_mf)}'
        status = request.form.get('status', 'ativo')
        if status not in {'ativo', 'inativo', 'excluido'}:
            status = 'ativo'

        try:
            execute(
                """UPDATE equipamentos SET codigo=?,nome=?,fabricante=?,modelo=?,familia=?,grupo=?,
               area_responsavel=?,numero_serie=NULL,capacidade=NULL,fabrica='Fab 1',setor_id=?,
               local_setor=NULL,data_instalacao=?,valor_aquisicao=?,status=?,
               tipo_manutencao=?,controla_horimetro=0,controla_vazao_gas=0,
               controla_identificacao=?,observacoes=?,atualizado_em=? WHERE id=?""",
                (codigo,
             request.form['nome'].strip(),
             request.form.get('fabricante', '').strip() or None,
             request.form.get('modelo', '').strip() or None,
             request.form.get('familia', '').strip() or None,
             request.form.get('grupo', '').strip() or None,
             request.form.get('area_responsavel', '').strip() or None,
             request.form.get('setor_id') or None,
             request.form.get('data_instalacao') or None,
             _valor_monetario(request.form.get('valor_aquisicao')),
             status,
             tipo_manutencao,
             1 if request.form.get('controla_identificacao') else 0,
             request.form.get('observacoes', '').strip() or None,
                 now(), eid)
            )
        except sqlite3.IntegrityError:
            flash(f'Já existe um equipamento cadastrado com o código "{codigo}".', 'danger')
            return render_template('equipamentos/form.html', equipamento=eq, setores=setores,
                                   tipos_manutencao=TIPOS_MANUTENCAO)
        log_audit('equipamentos', eid, 'update', usuario_id=session.get('user_id'))
        flash('Equipamento atualizado.', 'success')
        return redirect(url_for('equipamentos.detalhe', eid=eid))
    return render_template('equipamentos/form.html', equipamento=eq, setores=setores,
                           tipos_manutencao=TIPOS_MANUTENCAO)


def _excluir_registro_e_dependencias(db, tabela, coluna, valor, visitados):
    """Remove um registro e todos os filhos definidos pelas FKs do banco."""
    tabelas = [row['name'] for row in db.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
    ).fetchall()]
    pk_info = [row for row in db.execute(f'PRAGMA table_info("{tabela}")').fetchall() if row['pk']]
    if len(pk_info) != 1:
        raise RuntimeError(f'Tabela sem chave primária simples: {tabela}')
    pk = pk_info[0]['name']
    ids = [row[pk] for row in db.execute(
        f'SELECT "{pk}" FROM "{tabela}" WHERE "{coluna}"=?', (valor,)
    ).fetchall()]

    for registro_id in ids:
        chave = (tabela, registro_id)
        if chave in visitados:
            continue
        visitados.add(chave)
        for tabela_filha in tabelas:
            for fk in db.execute(f'PRAGMA foreign_key_list("{tabela_filha}")').fetchall():
                if fk['table'] == tabela and fk['to'] == pk:
                    _excluir_registro_e_dependencias(
                        db, tabela_filha, fk['from'], registro_id, visitados
                    )
        db.execute(f'DELETE FROM "{tabela}" WHERE "{pk}"=?', (registro_id,))


@equipamentos_bp.route('/<int:eid>/excluir', methods=['POST'])
@role_required('admin', 'manutencao', 'sgq')
def excluir(eid):
    origem_lista_mestra = request.form.get('origem') == 'lista_mestra'
    retorno = str(request.form.get('retorno', '') or '').strip()
    if not (retorno.startswith('/preventiva/lista-mestra')
            and not retorno.startswith('//') and '\\' not in retorno):
        retorno = url_for('preventiva.lista_mestra') if origem_lista_mestra else url_for('equipamentos.lista')
    eq = query("SELECT id, codigo, nome FROM equipamentos WHERE id=?", (eid,), one=True)
    if not eq:
        flash('Equipamento não encontrado.', 'danger')
        return redirect(retorno)

    db = get_db()
    try:
        _excluir_registro_e_dependencias(db, 'equipamentos', 'id', eid, set())
        db.execute(
            """INSERT INTO audit_trail
               (tabela, registro_id, acao, valor_anterior, usuario_id, criado_em)
               VALUES (?, ?, ?, ?, ?, ?)""",
            ('equipamentos', eid, 'delete', f"{eq['codigo']} - {eq['nome']}",
             session.get('user_id'), now())
        )
        db.commit()
    except Exception:
        db.rollback()
        current_app.logger.exception('Falha ao excluir integralmente o equipamento %s', eid)
        flash('Não foi possível excluir a MF e seus vínculos.', 'danger')
        return redirect(retorno)

    flash(f"MF {eq['codigo']} excluída integralmente.", 'success')
    return redirect(retorno)


@equipamentos_bp.route('/<int:eid>/fora-de-uso', methods=['POST'])
@role_required('admin', 'manutencao', 'sgq')
def fora_de_uso(eid):
    data = request.form.get('data_fora_de_uso', '').strip()
    obs  = request.form.get('observacao_fora_de_uso', '').strip() or None
    if not data:
        flash('Informe a data em que o equipamento ficou fora de uso.', 'danger')
        return redirect(request.referrer or url_for('equipamentos.lista'))
    execute(
        """UPDATE equipamentos SET status='fora_de_uso', data_fora_de_uso=?,
           observacao_fora_de_uso=?, atualizado_em=? WHERE id=?""",
        (data, obs, now(), eid)
    )
    log_audit('equipamentos', eid, 'fora_de_uso', usuario_id=session.get('user_id'))
    flash('Equipamento movido para Fora de Uso.', 'info')
    return redirect(request.referrer or url_for('equipamentos.lista'))


@equipamentos_bp.route('/<int:eid>/sucatear', methods=['POST'])
@role_required('admin', 'manutencao', 'sgq')
def sucatear(eid):
    data = request.form.get('data_sucateamento', '').strip()
    just = request.form.get('justificativa_sucateamento', '').strip() or None
    if not data:
        flash('Informe a data de sucateamento.', 'danger')
        return redirect(request.referrer or url_for('equipamentos.lista'))
    execute(
        """UPDATE equipamentos SET status='sucateado', data_sucateamento=?,
           justificativa_sucateamento=?, atualizado_em=? WHERE id=?""",
        (data, just, now(), eid)
    )
    log_audit('equipamentos', eid, 'sucateado', usuario_id=session.get('user_id'))
    flash('Equipamento marcado como Sucateado.', 'warning')
    return redirect(request.referrer or url_for('equipamentos.lista'))


def _proximo_numero_sucateamento():
    from datetime import datetime as _dt
    ano = _dt.now().strftime('%y')
    ultimo = query(
        "SELECT numero_sucateamento FROM equipamentos WHERE numero_sucateamento LIKE ? ORDER BY id DESC LIMIT 1",
        (f'%-{ano}',), one=True
    )
    if ultimo and ultimo['numero_sucateamento']:
        try:
            seq = int(ultimo['numero_sucateamento'].split('-')[0]) + 1
        except (ValueError, IndexError):
            seq = 1
    else:
        seq = 1
    return f"{seq:04d}-{ano}"


@equipamentos_bp.route('/<int:eid>/formulario-sucateamento')
@role_required('admin', 'manutencao', 'sgq')
def formulario_sucateamento(eid):
    eq = query("""
        SELECT e.*, s.nome as setor_nome
        FROM equipamentos e
        LEFT JOIN setores s ON s.id=e.setor_id
        WHERE e.id=?
    """, (eid,), one=True)
    if not eq:
        flash('Equipamento não encontrado.', 'danger')
        return redirect(url_for('equipamentos.lista'))
    if eq['status'] != 'sucateado':
        flash('Este formulário só está disponível para equipamentos sucateados.', 'warning')
        return redirect(url_for('equipamentos.detalhe', eid=eid))
    return render_template('equipamentos/formulario_sucateamento.html', eq=eq)


@equipamentos_bp.route('/<int:eid>/formulario-sucateamento/salvar', methods=['POST'])
@role_required('admin', 'manutencao', 'sgq')
def formulario_sucateamento_salvar(eid):
    from flask import jsonify
    eq = query("SELECT * FROM equipamentos WHERE id=?", (eid,), one=True)
    if not eq:
        return jsonify({'success': False, 'error': 'Não encontrado'}), 404

    data = request.get_json(silent=True) or {}
    justificativa = data.get('justificativa', '').strip()

    numero = eq['numero_sucateamento']
    if not numero:
        numero = _proximo_numero_sucateamento()
        execute(
            "UPDATE equipamentos SET justificativa_sucateamento=?, numero_sucateamento=?, atualizado_em=? WHERE id=?",
            (justificativa, numero, now(), eid)
        )
    else:
        execute(
            "UPDATE equipamentos SET justificativa_sucateamento=?, atualizado_em=? WHERE id=?",
            (justificativa, now(), eid)
        )

    log_audit('equipamentos', eid, 'formulario_sucateamento_salvo', usuario_id=session.get('user_id'))
    return jsonify({'success': True, 'numero': numero})


@equipamentos_bp.route('/<int:eid>/formulario-sucateamento/imprimir')
@role_required('admin', 'manutencao', 'sgq')
def formulario_sucateamento_imprimir(eid):
    from datetime import date as _date
    eq = query("""
        SELECT e.*, s.nome as setor_nome
        FROM equipamentos e
        LEFT JOIN setores s ON s.id=e.setor_id
        WHERE e.id=?
    """, (eid,), one=True)
    if not eq:
        flash('Equipamento não encontrado.', 'danger')
        return redirect(url_for('equipamentos.lista'))

    if not eq['numero_sucateamento']:
        numero = _proximo_numero_sucateamento()
        execute("UPDATE equipamentos SET numero_sucateamento=?, atualizado_em=? WHERE id=?",
                (numero, now(), eid))
        eq = query("""
            SELECT e.*, s.nome as setor_nome
            FROM equipamentos e LEFT JOIN setores s ON s.id=e.setor_id WHERE e.id=?
        """, (eid,), one=True)

    data_hoje = _date.today().strftime('%d/%m/%Y')
    return render_template('equipamentos/formulario_sucateamento_print.html',
                           eq=eq, data_hoje=data_hoje)


@equipamentos_bp.route('/<int:eid>/alterar-localizacao', methods=['POST'])
@role_required('admin', 'manutencao', 'sgq')
def alterar_localizacao(eid):
    eq = query("SELECT * FROM equipamentos WHERE id=?", (eid,), one=True)
    if not eq:
        flash('Equipamento não encontrado.', 'danger')
        return redirect(url_for('equipamentos.lista'))

    novo_setor_id  = request.form.get('setor_id') or None
    novo_local     = request.form.get('local_setor', '').strip() or None
    motivo         = request.form.get('motivo', '').strip() or None
    redirect_to    = request.form.get('redirect_to', 'lista')

    setor_ant  = eq['setor_id']
    local_ant  = eq['local_setor']

    # Nada mudou
    if str(setor_ant or '') == str(novo_setor_id or '') and (local_ant or '') == (novo_local or ''):
        flash('Nenhuma alteração de localização detectada.', 'info')
        if redirect_to == 'detalhe':
            return redirect(url_for('equipamentos.detalhe', eid=eid))
        return redirect(url_for('equipamentos.lista'))

    execute(
        "UPDATE equipamentos SET setor_id=?, local_setor=?, atualizado_em=? WHERE id=?",
        (novo_setor_id, novo_local, now(), eid)
    )
    execute(
        """INSERT INTO equipamento_localizacao_historico
           (equipamento_id, setor_id_anterior, setor_id_novo,
            local_setor_anterior, local_setor_novo, motivo, usuario_id, criado_em)
           VALUES (?,?,?,?,?,?,?,?)""",
        (eid, setor_ant, novo_setor_id, local_ant, novo_local, motivo,
         session.get('user_id'), now())
    )
    log_audit('equipamentos', eid, 'alterar_localizacao',
              campo='setor_id', valor_anterior=str(setor_ant),
              valor_novo=str(novo_setor_id), usuario_id=session.get('user_id'))

    novo_setor_nome = ''
    if novo_setor_id:
        s = query("SELECT nome FROM setores WHERE id=?", (novo_setor_id,), one=True)
        novo_setor_nome = s['nome'] if s else ''

    flash(f'Localização de {eq["codigo"]} {eq["nome"]} atualizada'
          f'{" → " + novo_setor_nome if novo_setor_nome else ""}'
          f'{" / " + novo_local if novo_local else ""}.', 'success')

    if redirect_to == 'detalhe':
        return redirect(url_for('equipamentos.detalhe', eid=eid))
    return redirect(url_for('equipamentos.lista') + ('?' + request.form.get('qs', '') if request.form.get('qs') else ''))


@equipamentos_bp.route('/<int:eid>/historico-localizacao')
@login_required
def historico_localizacao(eid):
    eq = query("""
        SELECT e.*, s.nome as setor_nome
        FROM equipamentos e LEFT JOIN setores s ON s.id=e.setor_id
        WHERE e.id=?
    """, (eid,), one=True)
    if not eq:
        flash('Equipamento não encontrado.', 'danger')
        return redirect(url_for('equipamentos.lista'))

    historico = query("""
        SELECT h.*,
               sa.nome as setor_ant_nome,
               sn.nome as setor_nov_nome,
               u.nome  as usuario_nome
        FROM equipamento_localizacao_historico h
        LEFT JOIN setores sa ON sa.id = h.setor_id_anterior
        LEFT JOIN setores sn ON sn.id = h.setor_id_novo
        LEFT JOIN usuarios u  ON u.id  = h.usuario_id
        WHERE h.equipamento_id = ?
        ORDER BY h.criado_em DESC
    """, (eid,))

    setores = query("SELECT * FROM setores WHERE ativo=1 ORDER BY fabrica, nome")
    return render_template('equipamentos/historico_localizacao.html',
                           eq=eq, historico=historico, setores=setores)


@equipamentos_bp.route('/importar', methods=['GET', 'POST'])
@role_required('admin', 'sgq')
def importar():
    """Importação de equipamentos via Excel/CSV."""
    resultado = None
    if request.method == 'POST':
        arquivo = request.files.get('arquivo')
        if not arquivo or arquivo.filename == '':
            flash('Selecione um arquivo.', 'danger')
            return redirect(request.url)

        setores_db = {s['nome'].lower(): s['id'] for s in query("SELECT id, nome FROM setores")}
        inseridos = atualizados = erros = 0
        try:
            import openpyxl, csv as csv_mod
            nome_arq = arquivo.filename.lower()
            rows = []
            if nome_arq.endswith('.csv'):
                conteudo = arquivo.read().decode('utf-8-sig', errors='replace')
                reader = csv_mod.DictReader(io.StringIO(conteudo), delimiter=';')
                rows = [{k.lower().strip(): v for k, v in r.items()} for r in reader]
            else:
                wb = openpyxl.load_workbook(arquivo, read_only=True, data_only=True)
                ws = wb.active
                all_rows = list(ws.values)
                if all_rows:
                    headers = [str(h).lower().strip() if h else '' for h in all_rows[0]]
                    for row in all_rows[1:]:
                        rows.append(dict(zip(headers, [str(v).strip() if v is not None else '' for v in row])))

            for r in rows:
                codigo = (r.get('codigo') or r.get('tag') or r.get('código') or '').strip().upper()
                nome = (r.get('nome') or r.get('equipamento') or '').strip()
                if not codigo or not nome:
                    erros += 1
                    continue
                fabrica = r.get('fabrica') or r.get('fábrica') or 'Fab 1'
                setor_nome = (r.get('setor') or '').lower()
                setor_id = setores_db.get(setor_nome)
                existente = query("SELECT id FROM equipamentos WHERE codigo=?", (codigo,), one=True)
                if existente:
                    execute(
                        "UPDATE equipamentos SET nome=?,fabrica=?,setor_id=?,atualizado_em=? WHERE id=?",
                        (nome, fabrica, setor_id, now(), existente['id'])
                    )
                    atualizados += 1
                else:
                    execute(
                        """INSERT INTO equipamentos (codigo,nome,fabricante,modelo,fabrica,setor_id,
                           status,criado_em,criado_por) VALUES (?,?,?,?,?,?,'ativo',?,?)""",
                        (codigo, nome,
                         r.get('fabricante', '').strip() or None,
                         r.get('modelo', '').strip() or None,
                         fabrica, setor_id, now(), session.get('user_id'))
                    )
                    inseridos += 1
        except Exception as e:
            flash(f'Erro na importação: {e}', 'danger')
            return redirect(request.url)

        resultado = {'inseridos': inseridos, 'atualizados': atualizados, 'erros': erros}
        flash(f'Importação: {inseridos} inseridos, {atualizados} atualizados, {erros} erros.', 'success')
    return render_template('equipamentos/importar.html', resultado=resultado)


@equipamentos_bp.route('/<int:eid>/revisao', methods=['POST'])
@role_required('admin', 'manutencao', 'sgq')
def revisao_definir(eid):
    """Define a revisão vigente do documento de planos preventivos do equipamento."""
    eq = query("SELECT id, codigo FROM equipamentos WHERE id=?", (eid,), one=True)
    if not eq:
        flash('Equipamento não encontrado.', 'danger')
        return redirect(url_for('equipamentos.lista'))

    try:
        nova_rev = int(request.form.get('revisao', 0))
    except (ValueError, TypeError):
        flash('Revisão inválida.', 'danger')
        return redirect(url_for('equipamentos.planos_preventivos_pdf', eid=eid))

    motivo = request.form.get('motivo', '').strip() or None

    execute(
        "UPDATE equipamentos SET revisao_planos=?, atualizado_em=? WHERE id=?",
        (nova_rev, now(), eid)
    )
    execute(
        """INSERT INTO equipamento_revisoes (equipamento_id, revisao, motivo, usuario_id, criado_em)
           VALUES (?,?,?,?,?)""",
        (eid, nova_rev, motivo, session.get('user_id'), now())
    )
    log_audit('equipamentos', eid, 'revisao_planos', usuario_id=session.get('user_id'))
    flash(f'Revisão Rev. {nova_rev:02d} registrada com sucesso.', 'success')
    return redirect(url_for('equipamentos.planos_preventivos_pdf', eid=eid))


@equipamentos_bp.route('/<int:eid>/planos-preventivos')
@login_required
def planos_preventivos_pdf(eid):
    """
    Tela exportável (A4 paisagem): planos do equipamento com duas colunas por mês
    (Planejado / Executado) e checklist de itens como sub-linhas de cada plano.
    """
    from datetime import date, timedelta

    eq = query("""
        SELECT e.*, s.nome as setor_nome FROM equipamentos e
        LEFT JOIN setores s ON s.id=e.setor_id WHERE e.id=?
    """, (eid,), one=True)
    if not eq:
        flash('Equipamento não encontrado.', 'danger')
        return redirect(url_for('equipamentos.lista'))

    ano = request.args.get('ano', date.today().year, type=int)
    anos_disp = list(range(date.today().year - 2, date.today().year + 2))
    MESES = ['Jan','Fev','Mar','Abr','Mai','Jun','Jul','Ago','Set','Out','Nov','Dez']

    # Ordem de frequência: diário → semanal → quinzenal → mensal → ... → horímetro
    planos = query("""
        SELECT pp.*, c.nome as executor_nome
        FROM planos_preventivos pp
        LEFT JOIN colaboradores c ON c.id=pp.executor_id
        WHERE pp.ativo=1
          AND (pp.equipamento_id=?
               OR pp.id IN (SELECT plano_id FROM planos_equipamentos WHERE equipamento_id=?))
        ORDER BY
            CASE pp.tipo_gatilho WHEN 'tempo' THEN 0 ELSE 1 END,
            COALESCE(pp.intervalo_dias,  99999),
            COALESCE(pp.intervalo_horas, 99999),
            pp.nome
    """, (eid, eid))

    planos_grid = []
    for p in planos:
        # ── Meses planejados (lista de 12 bool) ──────────────────────────
        meses_plan = [False] * 12
        if p['intervalo_dias']:
            intervalo = p['intervalo_dias']
            try:
                # Usa proxima_execucao_data como referência; se nula usa 1º jan do ano
                if p['proxima_execucao_data']:
                    prox = date.fromisoformat(p['proxima_execucao_data'])
                else:
                    prox = date(ano, 1, 1)
                inicio_ano = date(ano, 1, 1)
                # Recuar até antes do início do ano
                while prox > inicio_ano:
                    prox -= timedelta(days=intervalo)
                # Avançar marcando todos os meses do ano
                fim_ano = date(ano, 12, 31)
                while prox <= fim_ano:
                    if prox.year == ano:
                        meses_plan[prox.month - 1] = True
                    prox += timedelta(days=intervalo)
            except Exception:
                pass

        # ── Execuções por mês (executada ou validada — o DD aparece assim que o executor registra) ──
        exec_ano = query("""
            SELECT strftime('%m', data_execucao) as mes_num, data_execucao, status
            FROM execucoes_preventivas
            WHERE plano_id=? AND status IN ('executada','validada')
              AND data_execucao IS NOT NULL
              AND strftime('%Y', data_execucao)=?
            ORDER BY data_execucao
        """, (p['id'], str(ano)))

        # Fallback: OS legadas vinculadas ao plano
        if not exec_ano:
            exec_ano = query("""
                SELECT strftime('%m', data_execucao) as mes_num, data_execucao, status
                FROM ordens_servico
                WHERE plano_preventivo_id=? AND status IN ('executada','validada')
                  AND data_execucao IS NOT NULL
                  AND strftime('%Y', data_execucao)=?
                ORDER BY data_execucao
            """, (p['id'], str(ano)))

        meses_exec = {}
        for row in exec_ano:
            try:
                m = int(row['mes_num'])
                d = row['data_execucao'][:10]
                meses_exec[m] = {'dia': d[8:10], 'status': row['status']}
            except Exception:
                pass

        # ── Última execução geral ─────────────────────────────────────────
        ult_ep = query("""
            SELECT MAX(data_execucao) as ult FROM execucoes_preventivas
            WHERE plano_id=? AND status='validada'
        """, (p['id'],), one=True)
        ult_os = query("""
            SELECT MAX(data_execucao) as ult FROM ordens_servico
            WHERE plano_preventivo_id=? AND status='validada'
        """, (p['id'],), one=True)
        candidatos = [
            (ult_ep['ult'][:10] if ult_ep and ult_ep['ult'] else None),
            (ult_os['ult'][:10] if ult_os and ult_os['ult'] else None),
            p['ultima_execucao_data'],
        ]
        ultima_exec = next((c for c in candidatos if c), None)

        # ── Checklist de itens ────────────────────────────────────────────
        checklist = query(
            "SELECT item FROM plano_checklist WHERE plano_id=? ORDER BY ordem",
            (p['id'],)
        )
        itens = [r['item'] for r in checklist]

        # Frequência descritiva
        tg = p['tipo_gatilho']
        if tg == 'quando_necessario':
            freq_label = 'Quando necessário'
        elif tg == 'horimetro':
            horas = p['intervalo_horas'] or 0
            freq_label = f'Horímetro ({int(horas)}h)'
        elif tg == 'duplo':
            dias  = p['intervalo_dias']  or 0
            horas = p['intervalo_horas'] or 0
            label_d = 'Anual' if dias <= 366 else f'{dias // 365} Anos'
            freq_label = f'{label_d} / {int(horas)}h'
        else:  # tempo
            dias = p['intervalo_dias'] or 0
            if dias == 1:     freq_label = 'Diário'
            elif dias <= 7:   freq_label = 'Semanal'
            elif dias <= 15:  freq_label = 'Quinzenal'
            elif dias <= 31:  freq_label = 'Mensal'
            elif dias <= 62:  freq_label = 'Bimestral'
            elif dias <= 93:  freq_label = 'Trimestral'
            elif dias <= 186: freq_label = 'Semestral'
            elif dias <= 366: freq_label = 'Anual'
            else:             freq_label = f'{dias // 365} Anos'
            freq_label += f' ({dias}d)'

        intervalo = p['intervalo_dias'] or 0
        planos_grid.append({
            'plano': p,
            'meses_plan': meses_plan,
            'meses_exec': meses_exec,
            'checklist': itens,
            'ultima_exec': ultima_exec,
            'freq_label': freq_label,
            'is_horimetro': tg == 'horimetro',
            'is_duplo': tg == 'duplo',
            'is_quando_necessario': tg == 'quando_necessario',
            'is_alta_freq': tg == 'tempo' and intervalo <= 7,
        })

    # Total de colunas: 1(atividade) + 24(12×2) + 1(última exec) = 26
    total_cols = 26

    # Histórico de revisões do documento de planos
    eq_revisoes = query("""
        SELECT er.*, u.nome as usuario_nome
        FROM equipamento_revisoes er
        LEFT JOIN usuarios u ON u.id=er.usuario_id
        WHERE er.equipamento_id=?
        ORDER BY er.revisao DESC
    """, (eid,))

    # Histórico completo de execuções do equipamento
    _hist_raw = query("""
        SELECT ep.id, ep.plano_id, ep.data_execucao, ep.hora_inicio, ep.hora_fim,
               ep.descricao, ep.status,
               ep.empresa_executante, ep.criado_em,
               pp.nome as plano_nome, pp.tipo_gatilho,
               c.nome as executor_nome,
               u.nome as registrado_por_nome, u.username as registrado_por_login,
               cv.nome as validador_nome,
               (SELECT h.horas FROM horimetro_leituras h
                WHERE h.equipamento_id=pp.equipamento_id
                  AND DATE(h.data_leitura) <= DATE(ep.data_execucao)
                ORDER BY h.data_leitura DESC, h.id DESC
                LIMIT 1) as horimetro_na_execucao
        FROM execucoes_preventivas ep
        JOIN planos_preventivos pp ON pp.id=ep.plano_id
        LEFT JOIN colaboradores c ON c.id=ep.executor_id
        LEFT JOIN usuarios u ON u.id=ep.criado_por
        LEFT JOIN colaboradores cv ON cv.id=ep.lider_validador_id
        WHERE (pp.equipamento_id=?
               OR pp.id IN (SELECT plano_id FROM planos_equipamentos WHERE equipamento_id=?))
          AND strftime('%Y', ep.data_execucao) = ?
        ORDER BY ep.data_execucao DESC, ep.criado_em DESC
    """, (eid, eid, str(ano)))

    # Calcular duração formatada para cada execução
    from datetime import datetime as _dt
    historico_exec = []
    for h in _hist_raw:
        row = dict(h)
        row['duracao_fmt'] = None
        row['origem'] = 'preventiva'
        if row.get('hora_inicio') and row.get('hora_fim'):
            try:
                t_ini = _dt.strptime(row['hora_inicio'], '%H:%M')
                t_fim = _dt.strptime(row['hora_fim'], '%H:%M')
                diff_min = int((t_fim - t_ini).total_seconds() / 60)
                if diff_min >= 0:
                    h_dur = diff_min // 60
                    m_dur = diff_min % 60
                    row['duracao_fmt'] = f"{h_dur}h{m_dur:02d}" if h_dur else f"{m_dur}min"
            except Exception:
                pass
        historico_exec.append(row)

    # OS corretivas concluídas do equipamento (incluindo registros históricos)
    os_corretivas = query("""
        SELECT os.id, os.numero, os.data_execucao, os.descricao_execucao as descricao,
               os.empresa_executante, os.tipo, os.is_historico,
               c.nome as executor_nome,
               u.nome as registrado_por_nome, u.username as registrado_por_login,
               (SELECT h.horas FROM horimetro_leituras h
                WHERE h.equipamento_id=os.equipamento_id
                  AND DATE(h.data_leitura) <= DATE(os.data_execucao)
                ORDER BY h.data_leitura DESC, h.id DESC
                LIMIT 1) as horimetro_na_execucao,
               (SELECT f.arquivo FROM os_fotos f
                WHERE f.os_id=os.id AND f.tipo='relatorio'
                ORDER BY f.id DESC LIMIT 1) as relatorio_arquivo,
               (SELECT f.descricao FROM os_fotos f
                WHERE f.os_id=os.id AND f.tipo='relatorio'
                ORDER BY f.id DESC LIMIT 1) as relatorio_nome_original
        FROM ordens_servico os
        LEFT JOIN colaboradores c ON c.id=os.executor_id
        LEFT JOIN usuarios u ON u.id=os.criado_por
        WHERE os.equipamento_id=? AND os.status='concluída' AND os.data_execucao IS NOT NULL
          AND strftime('%Y', os.data_execucao) = ?
        ORDER BY os.data_execucao DESC
    """, (eid, str(ano)))
    for os_row in os_corretivas:
        historico_exec.append({
            'data_execucao': os_row['data_execucao'],
            'hora_inicio': None,
            'hora_fim': None,
            'duracao_fmt': None,
            'descricao': os_row['descricao'],
            'status': 'validada',
            'empresa_executante': os_row['empresa_executante'],
            'executor_nome': os_row['executor_nome'],
            'registrado_por_nome': os_row['registrado_por_nome'],
            'registrado_por_login': os_row['registrado_por_login'],
            'horimetro_na_execucao': os_row['horimetro_na_execucao'],
            'plano_nome': f"OS {os_row['numero']}",
            'origem': 'corretiva',
            'os_tipo': os_row['tipo'],
            'is_historico': os_row['is_historico'],
            'relatorio_arquivo': os_row['relatorio_arquivo'],
            'relatorio_nome_original': os_row['relatorio_nome_original'],
        })

    historico_exec.sort(key=lambda x: x['data_execucao'] or '', reverse=True)

    # Conferências do líder para o ano (apenas planos quinzenal+)
    plano_ids = [item['plano']['id'] for item in planos_grid
                 if not item['is_horimetro'] and (item['plano']['intervalo_dias'] or 0) >= 15]
    conferencias = {}
    if plano_ids:
        ph = ','.join('?' * len(plano_ids))

        # 1. Conferências explícitas registradas manualmente
        confs = query(f"""
            SELECT pc.plano_id, pc.mes, u.username, u.nome as usuario_nome, pc.conferido_em,
                   'manual' as origem
            FROM plano_conferencia_lider pc
            JOIN usuarios u ON u.id=pc.usuario_id
            WHERE pc.plano_id IN ({ph}) AND pc.ano=?
        """, plano_ids + [ano])
        conferencias = {(c['plano_id'], c['mes']): c for c in confs}

        # 2. Execuções já validadas pelo líder = conferência automática
        #    Só preenche meses que ainda não têm conferência explícita
        validadas = query(f"""
            SELECT ep.plano_id,
                   CAST(strftime('%m', ep.data_execucao) AS INTEGER) as mes,
                   u.username, u.nome as usuario_nome, ep.data_validacao as conferido_em,
                   'validacao' as origem
            FROM execucoes_preventivas ep
            JOIN usuarios u ON u.id = (
                SELECT usuario_id FROM colaboradores WHERE id = ep.lider_validador_id LIMIT 1
            )
            WHERE ep.plano_id IN ({ph})
              AND ep.status = 'validada'
              AND ep.lider_validador_id IS NOT NULL
              AND ep.data_execucao IS NOT NULL
              AND strftime('%Y', ep.data_execucao) = ?
        """, plano_ids + [str(ano)])
        for v in validadas:
            key = (v['plano_id'], v['mes'])
            if key not in conferencias:
                conferencias[key] = v

    user = get_current_user()
    can_conferir = user and user['papel'] in ('admin', 'lider', 'supervisor', 'gerente')

    rauber_registros = query("""
        SELECT rr.*, pp.nome as plano_nome
        FROM rauber_registros rr
        JOIN planos_preventivos pp ON pp.id = rr.plano_id
        WHERE rr.equipamento_id = ?
        ORDER BY rr.data_execucao DESC, rr.id DESC
    """, (eid,))

    lubrificacao_registros = query("""
        SELECT lr.*, pp.nome as plano_nome, c.nome as executor_nome
        FROM lubrificacao_registros lr
        JOIN planos_preventivos pp ON pp.id = lr.plano_id
        LEFT JOIN colaboradores c ON c.id = lr.executor_id
        WHERE lr.equipamento_id = ?
        ORDER BY lr.data_execucao DESC, lr.id DESC
    """, (eid,))

    return render_template('equipamentos/planos_pdf.html',
                           eq=eq, planos_grid=planos_grid,
                           MESES=MESES, ano=ano,
                           anos_disp=anos_disp,
                           total_cols=total_cols,
                           historico_exec=historico_exec,
                           eq_revisoes=eq_revisoes,
                           conferencias=conferencias,
                           can_conferir=can_conferir,
                           rauber_registros=rauber_registros,
                           lubrificacao_registros=lubrificacao_registros)


@equipamentos_bp.route('/<int:eid>/planos-preventivos/conferir', methods=['POST'])
@role_required('lider', 'supervisor', 'gerente', 'admin', 'sgq')
def plano_conferir(eid):
    """Marca ou desmarca a conferência mensal do líder para um plano/mês."""
    plano_id = request.form.get('plano_id', type=int)
    ano      = request.form.get('ano', type=int)
    mes      = request.form.get('mes', type=int)
    action   = request.form.get('action', 'marcar')

    if not all([plano_id, ano, mes]):
        flash('Dados inválidos.', 'danger')
        return redirect(url_for('equipamentos.planos_preventivos_pdf', eid=eid, ano=ano))

    if action == 'desmarcar':
        execute("DELETE FROM plano_conferencia_lider WHERE plano_id=? AND ano=? AND mes=?",
                (plano_id, ano, mes))
    else:
        execute("""
            INSERT OR REPLACE INTO plano_conferencia_lider (plano_id, ano, mes, usuario_id, conferido_em)
            VALUES (?,?,?,?,?)
        """, (plano_id, ano, mes, session['user_id'], now()))

    return redirect(url_for('equipamentos.planos_preventivos_pdf', eid=eid, ano=ano))


@equipamentos_bp.route('/exportar')
@login_required
def exportar():
    import openpyxl
    dados = query("""
        SELECT e.codigo, e.nome, e.fabricante, e.modelo, e.numero_serie,
               e.capacidade, e.fabrica, s.nome as setor, e.local_setor,
               e.data_instalacao, e.status, e.tipo_manutencao,
               CASE e.controla_horimetro WHEN 1 THEN 'Sim' ELSE 'Não' END as horimetro,
               e.observacoes
        FROM equipamentos e LEFT JOIN setores s ON s.id=e.setor_id
        ORDER BY e.fabrica, e.codigo
    """)
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = 'Equipamentos'
    ws.append(['TAG/Código', 'Nome', 'Fabricante', 'Modelo', 'Nº Série', 'Capacidade',
               'Fábrica', 'Setor', 'Local no Setor', 'Data Instalação', 'Status',
               'Tipo Manutenção', 'Controla Horímetro', 'Observações'])
    for r in dados:
        ws.append(list(r))
    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    return send_file(buf, as_attachment=True, download_name='equipamentos.xlsx',
                     mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')


@equipamentos_bp.route('/pdf')
@login_required
def lista_pdf():
    """Relatório PDF de equipamentos (browser print, A4 paisagem)."""
    status   = request.args.get('status', 'ativo')
    setor_id = request.args.get('setor_id', '')
    nome_eq  = request.args.get('nome_eq', '')

    sql = """
        SELECT e.*, s.nome as setor_nome, s.fabrica as fab,
               (SELECT MAX(h.horas) FROM horimetro_leituras h WHERE h.equipamento_id=e.id) as ultima_horas,
               (SELECT COUNT(*) FROM planos_preventivos WHERE equipamento_id=e.id AND ativo=1) as qtd_planos
        FROM equipamentos e
        LEFT JOIN setores s ON s.id=e.setor_id
        WHERE 1=1
    """
    args = []
    if status:
        sql += " AND e.status=?"; args.append(status)
    if setor_id:
        sql += " AND e.setor_id=?"; args.append(setor_id)
    if nome_eq:
        sql += " AND e.nome=?"; args.append(nome_eq)

    filtro = get_user_filtro()
    cl, fa = sql_setor_filter(filtro)
    sql  += cl; args += fa
    sql  += " ORDER BY e.fabrica, s.nome, e.codigo"

    equipamentos = query(sql, args)
    setores = query("SELECT * FROM setores WHERE ativo=1 ORDER BY fabrica, nome")
    todos_nomes = query("SELECT DISTINCT nome FROM equipamentos WHERE status='ativo' ORDER BY nome")
    from datetime import date
    return render_template('equipamentos/lista_pdf.html',
                           equipamentos=equipamentos,
                           setores=setores, todos_nomes=todos_nomes,
                           status=status,
                           setor_id=setor_id, nome_eq=nome_eq,
                           hoje=date.today().strftime('%d/%m/%Y'))


@equipamentos_bp.route('/vazao-gas-lote', methods=['GET', 'POST'])
@role_required('admin', 'manutencao', 'sgq')
def vazao_gas_lote():
    """Atribuição em lote do controle de vazão de gás."""
    if request.method == 'POST':
        ids_marcados    = [int(x) for x in request.form.getlist('eq_ids')        if x.isdigit()]
        ids_desmarcados = [int(x) for x in request.form.getlist('eq_ids_off')    if x.isdigit()]

        if ids_marcados:
            ph = ','.join('?' * len(ids_marcados))
            execute(
                f"UPDATE equipamentos SET controla_vazao_gas=1, atualizado_em=? WHERE id IN ({ph})",
                [now()] + ids_marcados
            )
        if ids_desmarcados:
            ph2 = ','.join('?' * len(ids_desmarcados))
            execute(
                f"UPDATE equipamentos SET controla_vazao_gas=0, atualizado_em=? WHERE id IN ({ph2})",
                [now()] + ids_desmarcados
            )

        log_audit('equipamentos', None, 'vazao_gas_lote', usuario_id=session.get('user_id'))
        flash(f'{len(ids_marcados)} equipamento(s) adicionado(s) à Vazão de Gás.', 'success')
        return redirect(url_for('vazao_gas.painel'))

    busca  = request.args.get('busca', '').strip()
    setor_id = request.args.get('setor_id', '')

    sql = """
        SELECT e.id, e.codigo, e.nome, e.fabrica, e.controla_vazao_gas,
               s.nome as setor_nome
        FROM equipamentos e
        LEFT JOIN setores s ON s.id=e.setor_id
        WHERE e.status='ativo'
    """
    args = []
    if busca:
        sql += " AND (e.codigo LIKE ? OR e.nome LIKE ?)"
        args += [f'%{busca}%', f'%{busca}%']
    if setor_id:
        sql += " AND e.setor_id=?"
        args.append(setor_id)
    sql += " ORDER BY e.fabrica, s.nome, e.codigo"

    equipamentos = query(sql, args)
    setores = query("SELECT * FROM setores WHERE ativo=1 ORDER BY fabrica, nome")
    total_ativos = query("SELECT COUNT(*) as n FROM equipamentos WHERE status='ativo'", one=True)['n']
    filtro_ativo = bool(busca or setor_id)
    return render_template('equipamentos/vazao_gas_lote.html',
                           equipamentos=equipamentos, setores=setores,
                           busca=busca, setor_id=setor_id,
                           total_ativos=total_ativos,
                           filtro_ativo=filtro_ativo)


@equipamentos_bp.route('/<int:eid>/nr12-tab', methods=['POST'])
@role_required('admin', 'manutencao', 'sgq')
def nr12_tab_salvar(eid):
    """Salva os campos da aba NR12 do detalhe do equipamento."""
    eq = query("SELECT id FROM equipamentos WHERE id=?", (eid,), one=True)
    if not eq:
        flash('Equipamento não encontrado.', 'danger')
        return redirect(url_for('equipamentos.lista'))

    dados = {
        'maquina_produtiva':      request.form.get('maquina_produtiva', ''),
        'laudo_nr12':             request.form.get('laudo_nr12', ''),
        'identificacao_nr12':     request.form.get('identificacao_nr12', ''),
        'proc_seguranca':         request.form.get('proc_seguranca', ''),
        'proc_seguranca_fabrica': request.form.get('proc_seguranca_fabrica', ''),
        'manual':                 request.form.get('manual', ''),
        'manual_fabrica':         request.form.get('manual_fabrica', ''),
        'proc_trabalho':          request.form.get('proc_trabalho', ''),
        'proc_trabalho_fabrica':  request.form.get('proc_trabalho_fabrica', ''),
        'observacoes':            request.form.get('observacoes', '').strip() or None,
        'medicao_nr10':           request.form.get('medicao_nr10', ''),
    }

    existente = query("SELECT id FROM nr12_status_eq WHERE equipamento_id=?", (eid,), one=True)
    if existente:
        execute(
            """UPDATE nr12_status_eq SET
               maquina_produtiva=?, laudo_nr12=?, identificacao_nr12=?,
               proc_seguranca=?, proc_seguranca_fabrica=?,
               manual=?, manual_fabrica=?, proc_trabalho=?, proc_trabalho_fabrica=?,
               observacoes=?, medicao_nr10=?, atualizado_em=?, atualizado_por=?
               WHERE equipamento_id=?""",
            (dados['maquina_produtiva'], dados['laudo_nr12'], dados['identificacao_nr12'],
             dados['proc_seguranca'], dados['proc_seguranca_fabrica'],
             dados['manual'], dados['manual_fabrica'],
             dados['proc_trabalho'], dados['proc_trabalho_fabrica'],
             dados['observacoes'], dados['medicao_nr10'],
             now(), session.get('user_id'), eid)
        )
    else:
        execute(
            """INSERT INTO nr12_status_eq
               (equipamento_id, maquina_produtiva, laudo_nr12, identificacao_nr12,
                proc_seguranca, proc_seguranca_fabrica,
                manual, manual_fabrica, proc_trabalho, proc_trabalho_fabrica,
                observacoes, medicao_nr10, atualizado_em, atualizado_por)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (eid, dados['maquina_produtiva'], dados['laudo_nr12'], dados['identificacao_nr12'],
             dados['proc_seguranca'], dados['proc_seguranca_fabrica'],
             dados['manual'], dados['manual_fabrica'],
             dados['proc_trabalho'], dados['proc_trabalho_fabrica'],
             dados['observacoes'], dados['medicao_nr10'],
             now(), session.get('user_id'))
        )
    log_audit('nr12_status_eq', eid, 'upsert', usuario_id=session.get('user_id'))
    flash('Dados NR12 salvos com sucesso.', 'success')
    return redirect(url_for('equipamentos.detalhe', eid=eid) + '#tab-nr12')


@equipamentos_bp.route('/<int:eid>/nr12', methods=['GET', 'POST'])
@role_required('admin', 'manutencao', 'sgq')
def nr12_ficha(eid):
    """Ficha das Máquinas — NR12: formulário de edição."""
    import uuid
    from werkzeug.utils import secure_filename

    eq = query("""
        SELECT e.*, s.nome as setor_nome FROM equipamentos e
        LEFT JOIN setores s ON s.id=e.setor_id WHERE e.id=?
    """, (eid,), one=True)
    if not eq:
        flash('Equipamento não encontrado.', 'danger')
        return redirect(url_for('equipamentos.lista'))

    ficha = query("SELECT * FROM nr12_fichas WHERE equipamento_id=?", (eid,), one=True)

    if request.method == 'POST':
        nome_empresa   = request.form.get('nome_empresa', '').strip() or None
        posto_trabalho = request.form.get('posto_trabalho', '').strip() or None
        revisao        = request.form.get('revisao', '').strip() or None
        data_ficha     = request.form.get('data_ficha', '') or None
        nr12_status    = request.form.get('nr12_status', 'OK')
        observacoes    = request.form.get('observacoes', '').strip() or None

        pasta_nr12 = os.path.join(current_app.config['UPLOAD_FOLDER'], 'nr12')
        os.makedirs(pasta_nr12, exist_ok=True)

        foto1 = dict(ficha)['foto1'] if ficha else None
        foto2 = dict(ficha)['foto2'] if ficha else None

        for slot, key in [('foto1', 'foto1'), ('foto2', 'foto2')]:
            f = request.files.get(key)
            if f and f.filename:
                ext = f.filename.rsplit('.', 1)[-1].lower()
                if ext in {'jpg', 'jpeg', 'png', 'webp', 'gif'}:
                    nome_arq = f"{uuid.uuid4().hex}.{ext}"
                    f.save(os.path.join(pasta_nr12, nome_arq))
                    if slot == 'foto1':
                        foto1 = nome_arq
                    else:
                        foto2 = nome_arq

        if ficha:
            execute(
                """UPDATE nr12_fichas
                   SET nome_empresa=?, posto_trabalho=?, revisao=?, data_ficha=?,
                       nr12_status=?, observacoes=?, foto1=?, foto2=?, atualizado_em=?
                   WHERE equipamento_id=?""",
                (nome_empresa, posto_trabalho, revisao, data_ficha,
                 nr12_status, observacoes, foto1, foto2, now(), eid)
            )
        else:
            execute(
                """INSERT INTO nr12_fichas
                   (equipamento_id, nome_empresa, posto_trabalho, revisao, data_ficha,
                    nr12_status, observacoes, foto1, foto2, criado_em, criado_por)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
                (eid, nome_empresa, posto_trabalho, revisao, data_ficha,
                 nr12_status, observacoes, foto1, foto2, now(), session.get('user_id'))
            )
        log_audit('nr12_fichas', eid, 'upsert', usuario_id=session.get('user_id'))
        flash('Ficha NR12 salva com sucesso.', 'success')
        return redirect(url_for('equipamentos.nr12_ficha', eid=eid))

    return render_template('equipamentos/nr12_form.html', eq=eq, ficha=ficha)


@equipamentos_bp.route('/<int:eid>/nr12/pdf')
@login_required
def nr12_pdf(eid):
    """Ficha das Máquinas — NR12: visualização para impressão/PDF."""
    eq = query("""
        SELECT e.*, s.nome as setor_nome FROM equipamentos e
        LEFT JOIN setores s ON s.id=e.setor_id WHERE e.id=?
    """, (eid,), one=True)
    if not eq:
        flash('Equipamento não encontrado.', 'danger')
        return redirect(url_for('equipamentos.lista'))
    ficha = query("SELECT * FROM nr12_fichas WHERE equipamento_id=?", (eid,), one=True)
    return render_template('equipamentos/nr12_pdf.html', eq=eq, ficha=ficha)


@equipamentos_bp.route('/<int:eid>/nr12-conferencia', methods=['POST'])
@login_required
def nr12_conf_registrar(eid):
    """Registra Conferência NR12 diretamente a partir do cadastro do equipamento."""
    eq = query("SELECT id FROM equipamentos WHERE id=?", (eid,), one=True)
    if not eq:
        flash('Equipamento não encontrado.', 'danger')
        return redirect(url_for('equipamentos.lista'))

    _campos = ['sinalizacao', 'sistemas_protecoes', 'placa_nr12',
               'id_botoes', 'proc_seguranca', 'terra']
    _vals = {c: request.form.get(f'nr12_{c}', '').strip() for c in _campos}
    _obs  = {c: request.form.get(f'nr12_{c}_obs', '').strip() for c in _campos}
    data_conf = request.form.get('nr12conf_data', '').strip() or now()[:10]

    if not any(v in ('OK', 'NOK') for v in _vals.values()):
        flash('Nenhum item da Conferência NR12 foi selecionado.', 'warning')
        return redirect(url_for('equipamentos.detalhe', eid=eid) + '#tab-nr12conf')

    _labels = {
        'sinalizacao':        'Sinalização de segurança',
        'sistemas_protecoes': 'Sistemas e proteções de segurança',
        'placa_nr12':         'Placa NR12',
        'id_botoes':          'ID Botões',
        'proc_seguranca':     'Proc. de segurança',
        'terra':              'Terra',
    }
    erros = [_labels[c] for c in _campos if _vals[c] == 'NOK' and not _obs[c]]
    if erros:
        flash('Campo(s) NOK sem observação: ' + ', '.join(erros), 'danger')
        return redirect(url_for('equipamentos.detalhe', eid=eid) + '#tab-nr12conf')

    conf_id = execute("""
        INSERT INTO nr12_conferencias
        (equipamento_id, plano_id, execucao_id, data_conferencia,
         sinalizacao, sinalizacao_obs,
         sistemas_protecoes, sistemas_protecoes_obs,
         placa_nr12, placa_nr12_obs,
         id_botoes, id_botoes_obs,
         proc_seguranca, proc_seguranca_obs,
         terra, terra_obs,
         registrado_por, criado_em)
        VALUES (?,NULL,NULL,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
    """, (
        eid, data_conf,
        _vals['sinalizacao'],        _obs['sinalizacao'] or None,
        _vals['sistemas_protecoes'], _obs['sistemas_protecoes'] or None,
        _vals['placa_nr12'],         _obs['placa_nr12'] or None,
        _vals['id_botoes'],          _obs['id_botoes'] or None,
        _vals['proc_seguranca'],     _obs['proc_seguranca'] or None,
        _vals['terra'],              _obs['terra'] or None,
        session['user_id'], now()
    ))
    log_audit('nr12_conferencias', conf_id, 'insert', usuario_id=session['user_id'])
    flash('Conferência NR12 registrada com sucesso.', 'success')
    return redirect(url_for('equipamentos.detalhe', eid=eid) + '#tab-nr12conf')


@equipamentos_bp.route('/<int:eid>/nr12-conferencia/editar', methods=['POST'])
@role_required('admin')
def nr12_conf_editar(eid):
    """Edita uma Conferência NR12 existente (somente admin)."""
    conf_id = request.form.get('conf_id', type=int)
    conf = query("SELECT id FROM nr12_conferencias WHERE id=? AND equipamento_id=?", (conf_id, eid), one=True)
    if not conf:
        flash('Conferência não encontrada.', 'danger')
        return redirect(url_for('equipamentos.detalhe', eid=eid) + '#tab-nr12conf')

    _campos = ['sinalizacao', 'sistemas_protecoes', 'placa_nr12',
               'id_botoes', 'proc_seguranca', 'terra']
    _vals = {c: request.form.get(f'nr12_{c}', '').strip() for c in _campos}
    _obs  = {c: request.form.get(f'nr12_{c}_obs', '').strip() for c in _campos}
    data_conf = request.form.get('nr12conf_data', '').strip() or now()[:10]

    if not any(v in ('OK', 'NOK') for v in _vals.values()):
        flash('Nenhum item foi selecionado.', 'warning')
        return redirect(url_for('equipamentos.detalhe', eid=eid) + '#tab-nr12conf')

    _labels = {
        'sinalizacao':        'Sinalização de segurança',
        'sistemas_protecoes': 'Sistemas e proteções de segurança',
        'placa_nr12':         'Placa NR12',
        'id_botoes':          'ID Botões',
        'proc_seguranca':     'Proc. de segurança',
        'terra':              'Terra',
    }
    erros = [_labels[c] for c in _campos if _vals[c] == 'NOK' and not _obs[c]]
    if erros:
        flash('Campo(s) NOK sem observação: ' + ', '.join(erros), 'danger')
        return redirect(url_for('equipamentos.detalhe', eid=eid) + '#tab-nr12conf')

    execute("""
        UPDATE nr12_conferencias SET
          data_conferencia=?,
          sinalizacao=?, sinalizacao_obs=?,
          sistemas_protecoes=?, sistemas_protecoes_obs=?,
          placa_nr12=?, placa_nr12_obs=?,
          id_botoes=?, id_botoes_obs=?,
          proc_seguranca=?, proc_seguranca_obs=?,
          terra=?, terra_obs=?
        WHERE id=? AND equipamento_id=?
    """, (
        data_conf,
        _vals['sinalizacao'],        _obs['sinalizacao'] or None,
        _vals['sistemas_protecoes'], _obs['sistemas_protecoes'] or None,
        _vals['placa_nr12'],         _obs['placa_nr12'] or None,
        _vals['id_botoes'],          _obs['id_botoes'] or None,
        _vals['proc_seguranca'],     _obs['proc_seguranca'] or None,
        _vals['terra'],              _obs['terra'] or None,
        conf_id, eid
    ))
    log_audit('nr12_conferencias', conf_id, 'update', usuario_id=session.get('user_id'))
    flash('Conferência NR12 atualizada.', 'success')
    return redirect(url_for('equipamentos.detalhe', eid=eid) + '#tab-nr12conf')


@equipamentos_bp.route('/<int:eid>/nr12-conferencia/<int:conf_id>/excluir', methods=['POST'])
@role_required('admin')
def nr12_conf_excluir(eid, conf_id):
    """Exclui uma Conferência NR12 (somente admin)."""
    conf = query("SELECT id FROM nr12_conferencias WHERE id=? AND equipamento_id=?", (conf_id, eid), one=True)
    if not conf:
        flash('Conferência não encontrada.', 'danger')
        return redirect(url_for('equipamentos.detalhe', eid=eid) + '#tab-nr12conf')
    execute("DELETE FROM nr12_conferencias WHERE id=?", (conf_id,))
    log_audit('nr12_conferencias', conf_id, 'delete', usuario_id=session.get('user_id'))
    flash('Conferência NR12 excluída.', 'info')
    return redirect(url_for('equipamentos.detalhe', eid=eid) + '#tab-nr12conf')


@equipamentos_bp.route('/<int:eid>/senha', methods=['POST'])
@role_required('admin', 'manutencao', 'sgq')
def salvar_senha(eid):
    senha = request.form.get('senha_acesso', '').strip() or None
    execute("UPDATE equipamentos SET senha_acesso=?, atualizado_em=? WHERE id=?",
            (senha, now(), eid))
    log_audit('equipamentos', eid, 'senha_acesso', usuario_id=session.get('user_id'))
    flash('Senha salva com sucesso.', 'success')
    return redirect(url_for('equipamentos.detalhe', eid=eid))


@equipamentos_bp.route('/<int:eid>/nr13-toggle', methods=['POST'])
@role_required('admin', 'manutencao', 'sgq')
def nr13_toggle(eid):
    """Ativa ou desativa a aba NR13 para este equipamento."""
    valor = 1 if request.form.get('valor') == '1' else 0
    execute(
        "UPDATE equipamentos SET controla_nr13=?, atualizado_em=? WHERE id=?",
        (valor, now(), eid)
    )
    log_audit('equipamentos', eid, 'nr13_toggle',
              campo='controla_nr13', valor_novo=str(valor),
              usuario_id=session.get('user_id'))
    dest = url_for('equipamentos.detalhe', eid=eid)
    if valor:
        dest += '#tab-nr13'
    return redirect(dest)


@equipamentos_bp.route('/<int:eid>/nr13-tab', methods=['POST'])
@role_required('admin', 'manutencao', 'sgq')
def nr13_tab_salvar(eid):
    """Salva os campos da aba NR13 do detalhe do equipamento."""
    eq = query("SELECT id FROM equipamentos WHERE id=?", (eid,), one=True)
    if not eq:
        flash('Equipamento não encontrado.', 'danger')
        return redirect(url_for('equipamentos.lista'))

    maquina_produtiva = request.form.get('maquina_produtiva', '')
    laudo_nr13        = request.form.get('laudo_nr13', '')

    existente = query("SELECT id FROM nr13_status_eq WHERE equipamento_id=?", (eid,), one=True)
    if existente:
        execute(
            """UPDATE nr13_status_eq
               SET maquina_produtiva=?, laudo_nr13=?, atualizado_em=?, atualizado_por=?
               WHERE equipamento_id=?""",
            (maquina_produtiva, laudo_nr13, now(), session.get('user_id'), eid)
        )
    else:
        execute(
            """INSERT INTO nr13_status_eq
               (equipamento_id, maquina_produtiva, laudo_nr13, atualizado_em, atualizado_por)
               VALUES (?,?,?,?,?)""",
            (eid, maquina_produtiva, laudo_nr13, now(), session.get('user_id'))
        )
    log_audit('nr13_status_eq', eid, 'upsert', usuario_id=session.get('user_id'))
    flash('Dados NR13 salvos com sucesso.', 'success')
    return redirect(url_for('equipamentos.detalhe', eid=eid) + '#tab-nr13')


@equipamentos_bp.route('/<int:eid>/identificacao-toggle', methods=['POST'])
@role_required('admin')
def identificacao_toggle(eid):
    valor = 1 if request.form.get('valor') == '1' else 0
    execute("UPDATE equipamentos SET controla_identificacao=?, atualizado_em=? WHERE id=?",
            (valor, now(), eid))
    log_audit('equipamentos', eid, 'identificacao_toggle',
              campo='controla_identificacao', valor_novo=str(valor),
              usuario_id=session.get('user_id'))
    return redirect(url_for('equipamentos.detalhe', eid=eid))


@equipamentos_bp.route('/controle-identificacao')
@role_required('admin')
def controle_identificacao():
    """Lista equipamentos identificados e ainda não identificados."""
    fabrica  = request.args.get('fabrica', '')
    setor_id = request.args.get('setor_id', '')
    status   = request.args.get('status', '')

    filtros_comuns = []
    args_comuns    = []
    if fabrica:
        filtros_comuns.append('e.fabrica = ?')
        args_comuns.append(fabrica)
    if setor_id:
        filtros_comuns.append('e.setor_id = ?')
        args_comuns.append(setor_id)
    if status:
        filtros_comuns.append('e.status = ?')
        args_comuns.append(status)

    where_extra = (' AND ' + ' AND '.join(filtros_comuns)) if filtros_comuns else ''

    sql_base = """
        SELECT e.id, e.codigo, e.nome, e.fabrica, e.status,
               e.local_setor, s.nome as setor_nome
        FROM equipamentos e
        LEFT JOIN setores s ON s.id = e.setor_id
        WHERE {cond}{extra}
        ORDER BY s.nome, e.nome
    """
    identificados    = query(sql_base.format(cond='e.controla_identificacao = 1', extra=where_extra), args_comuns)
    nao_identificados = query(sql_base.format(cond='(e.controla_identificacao = 0 OR e.controla_identificacao IS NULL)', extra=where_extra), args_comuns)

    setores = query("SELECT id, nome, fabrica FROM setores WHERE ativo=1 ORDER BY fabrica, nome")
    return render_template('equipamentos/controle_identificacao.html',
                           identificados=identificados, nao_identificados=nao_identificados,
                           setores=setores, fabrica=fabrica, setor_id=setor_id, status=status)
