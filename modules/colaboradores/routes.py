"""Módulo Colaboradores/Setores — cadastro e importação CIGAM via CSV/Excel"""
import io
import re
import csv
import os
from flask import Blueprint, render_template, request, redirect, url_for, flash, session, Response
from modules.db import query, execute, now, log_audit
from modules.auth import login_required, role_required

CIGAM_CSV_PATH = r"W:\Qualidade\funcionario_funcao.csv"


def strip_codigo(s):
    """Remove prefixos numéricos do CIGAM: '4415 - NOME' → 'NOME', '02.12.01 - SETOR' → 'SETOR'."""
    if not s:
        return ''
    s = str(s).strip()
    return re.sub(r'^[\d\.\s]+ - ', '', s).strip()

colaboradores_bp = Blueprint('colaboradores', __name__)

# ── Setores ──────────────────────────────────────────────────────────────────

@colaboradores_bp.route('/setores')
@login_required
def setores():
    lista = query("""
        SELECT s.*,
               (SELECT GROUP_CONCAT(c.nome || ' [' || sr.papel || ']', ', ')
                FROM setor_responsaveis sr JOIN colaboradores c ON c.id=sr.colaborador_id
                WHERE sr.setor_id=s.id ORDER BY sr.papel) as responsaveis_str,
               (SELECT COUNT(*) FROM colaboradores WHERE setor_id=s.id AND ativo=1) as qtd_colaboradores,
               (SELECT COUNT(*) FROM equipamentos WHERE setor_id=s.id AND status='ativo') as qtd_equipamentos
        FROM setores s
        WHERE s.ativo=1
        ORDER BY s.fabrica, s.nome
    """)
    return render_template('colaboradores/setores.html', setores=lista)


@colaboradores_bp.route('/setores/novo', methods=['GET', 'POST'])
@role_required('admin', 'sgq')
def setor_novo():
    colaboradores_lista = query("SELECT * FROM colaboradores WHERE ativo=1 ORDER BY nome")
    if request.method == 'POST':
        nome = request.form['nome'].strip()
        fabrica = request.form['fabrica']
        lider_id = request.form.get('lider_id') or None
        sid = execute(
            "INSERT INTO setores (nome, fabrica, lider_id, ativo, criado_em) VALUES (?,?,?,1,?)",
            (nome, fabrica, lider_id, now())
        )
        if lider_id:
            execute(
                "INSERT OR IGNORE INTO setor_responsaveis (setor_id, colaborador_id, papel, criado_em) VALUES (?,?,'lider',?)",
                (sid, lider_id, now())
            )
        log_audit('setores', sid, 'insert', usuario_id=session.get('user_id'))
        flash('Setor criado com sucesso.', 'success')
        return redirect(url_for('colaboradores.setor_editar', sid=sid))
    return render_template('colaboradores/setor_form.html', setor=None, colaboradores=colaboradores_lista,
                           responsaveis=[])


@colaboradores_bp.route('/setores/<int:sid>/editar', methods=['GET', 'POST'])
@role_required('admin', 'sgq')
def setor_editar(sid):
    setor = query("SELECT * FROM setores WHERE id=?", (sid,), one=True)
    colaboradores_lista = query("SELECT * FROM colaboradores WHERE ativo=1 ORDER BY nome")
    if not setor:
        flash('Setor não encontrado.', 'danger')
        return redirect(url_for('colaboradores.setores'))
    if request.method == 'POST':
        nome = request.form['nome'].strip()
        fabrica = request.form['fabrica']
        ativo = 1 if request.form.get('ativo') else 0
        execute(
            "UPDATE setores SET nome=?,fabrica=?,ativo=? WHERE id=?",
            (nome, fabrica, ativo, sid)
        )
        log_audit('setores', sid, 'update', usuario_id=session.get('user_id'))
        flash('Setor atualizado.', 'success')
        return redirect(url_for('colaboradores.setor_editar', sid=sid))
    responsaveis = query("""
        SELECT sr.id, sr.papel, c.nome as col_nome, c.cargo
        FROM setor_responsaveis sr JOIN colaboradores c ON c.id=sr.colaborador_id
        WHERE sr.setor_id=? ORDER BY sr.papel, c.nome
    """, (sid,))
    return render_template('colaboradores/setor_form.html', setor=setor,
                           colaboradores=colaboradores_lista, responsaveis=responsaveis)


@colaboradores_bp.route('/setores/<int:sid>/responsavel/adicionar', methods=['POST'])
@role_required('admin', 'sgq')
def setor_add_responsavel(sid):
    col_id = request.form.get('colaborador_id') or None
    papel = request.form.get('papel', 'lider')
    if not col_id or papel not in ('lider', 'supervisor', 'gerente'):
        flash('Dados inválidos.', 'danger')
        return redirect(url_for('colaboradores.setor_editar', sid=sid))
    try:
        execute(
            "INSERT OR IGNORE INTO setor_responsaveis (setor_id, colaborador_id, papel, criado_em) VALUES (?,?,?,?)",
            (sid, col_id, papel, now())
        )
        flash('Responsável adicionado.', 'success')
    except Exception as e:
        flash(f'Erro: {e}', 'danger')
    return redirect(url_for('colaboradores.setor_editar', sid=sid))


@colaboradores_bp.route('/setores/<int:sid>/responsavel/<int:rid>/remover', methods=['POST'])
@role_required('admin', 'sgq')
def setor_remove_responsavel(sid, rid):
    execute("DELETE FROM setor_responsaveis WHERE id=? AND setor_id=?", (rid, sid))
    flash('Responsável removido.', 'success')
    return redirect(url_for('colaboradores.setor_editar', sid=sid))


# ── Colaboradores ─────────────────────────────────────────────────────────────

@colaboradores_bp.route('/')
@login_required
def lista():
    setor_id = request.args.get('setor_id', '')
    status = request.args.get('status', 'ativo')
    busca = request.args.get('busca', '').strip()

    sql = """
        SELECT c.*, s.nome as setor_nome, s.fabrica
        FROM colaboradores c
        LEFT JOIN setores s ON s.id = c.setor_id
        WHERE 1=1
    """
    args = []
    if setor_id:
        sql += " AND c.setor_id=?"
        args.append(setor_id)
    if status == 'ativo':
        sql += " AND c.ativo=1"
    elif status == 'inativo':
        sql += " AND c.ativo=0"
    if busca:
        sql += " AND (c.nome LIKE ? OR c.codigo_cigam LIKE ? OR c.cargo LIKE ?)"
        args += [f'%{busca}%', f'%{busca}%', f'%{busca}%']
    sql += " ORDER BY c.nome"

    colaboradores_lista = query(sql, args)
    setores = query("SELECT * FROM setores WHERE ativo=1 ORDER BY fabrica, nome")
    return render_template('colaboradores/lista.html',
                           colaboradores=colaboradores_lista,
                           setores=setores,
                           setor_id=setor_id, status=status, busca=busca)


@colaboradores_bp.route('/novo', methods=['GET', 'POST'])
@role_required('admin', 'lider', 'sgq')
def novo():
    setores = query("SELECT * FROM setores WHERE ativo=1 ORDER BY fabrica, nome")
    usuarios = query("SELECT id, username, nome FROM usuarios WHERE ativo=1 ORDER BY nome")
    if request.method == 'POST':
        nome = request.form['nome'].strip()
        codigo_cigam = request.form.get('codigo_cigam', '').strip() or None
        cpf = request.form.get('cpf', '').strip() or None
        cargo = request.form.get('cargo', '').strip() or None
        setor_id = request.form.get('setor_id') or None
        email = request.form.get('email', '').strip() or None
        telefone = request.form.get('telefone', '').strip() or None
        usuario_id = request.form.get('usuario_id') or None
        cid = execute(
            """INSERT INTO colaboradores (codigo_cigam, nome, cpf, cargo, setor_id, email, telefone,
               usuario_id, ativo, importado_em) VALUES (?,?,?,?,?,?,?,?,1,?)""",
            (codigo_cigam, nome, cpf, cargo, setor_id, email, telefone, usuario_id, now())
        )
        log_audit('colaboradores', cid, 'insert', usuario_id=session.get('user_id'))
        flash('Colaborador cadastrado com sucesso.', 'success')
        return redirect(url_for('colaboradores.lista'))
    return render_template('colaboradores/form.html', colaborador=None, setores=setores, usuarios=usuarios)


@colaboradores_bp.route('/<int:cid>/editar', methods=['GET', 'POST'])
@role_required('admin', 'lider', 'sgq')
def editar(cid):
    colaborador = query("SELECT * FROM colaboradores WHERE id=?", (cid,), one=True)
    setores = query("SELECT * FROM setores WHERE ativo=1 ORDER BY fabrica, nome")
    usuarios = query("SELECT id, username, nome FROM usuarios WHERE ativo=1 ORDER BY nome")
    if not colaborador:
        flash('Colaborador não encontrado.', 'danger')
        return redirect(url_for('colaboradores.lista'))
    if request.method == 'POST':
        usuario_id = request.form.get('usuario_id') or None
        execute(
            """UPDATE colaboradores SET nome=?,codigo_cigam=?,cpf=?,cargo=?,setor_id=?,
               email=?,telefone=?,usuario_id=?,ativo=?,atualizado_em=? WHERE id=?""",
            (request.form['nome'].strip(),
             request.form.get('codigo_cigam', '').strip() or None,
             request.form.get('cpf', '').strip() or None,
             request.form.get('cargo', '').strip() or None,
             request.form.get('setor_id') or None,
             request.form.get('email', '').strip() or None,
             request.form.get('telefone', '').strip() or None,
             usuario_id,
             1 if request.form.get('ativo') else 0,
             now(), cid)
        )
        log_audit('colaboradores', cid, 'update', usuario_id=session.get('user_id'))
        flash('Colaborador atualizado.', 'success')
        return redirect(url_for('colaboradores.lista'))
    return render_template('colaboradores/form.html', colaborador=colaborador, setores=setores, usuarios=usuarios)


# ── Importação CIGAM (CSV/Excel) ──────────────────────────────────────────────

CIGAM_MAP = {
    'codigo': ['codigo', 'código', 'cod', 'matricula', 'matrícula', 'id', 'código cigam', 'codigo cigam'],
    'nome': ['nome', 'nome completo', 'funcionario', 'funcionário', 'colaborador', 'employee'],
    'cpf': ['cpf', 'cpf/cnpj', 'documento'],
    'cargo': ['cargo', 'função', 'funcao', 'ocupacao', 'ocupação', 'position', 'job'],
    'setor': ['setor', 'departamento', 'department', 'area', 'área', 'cost center', 'centro de custo'],
    'email': ['email', 'e-mail', 'e mail', 'mail'],
    'telefone': ['telefone', 'fone', 'celular', 'phone'],
}


def mapear_colunas(headers):
    """Mapeia cabeçalhos do CSV para campos internos."""
    mapa = {}
    headers_lower = {h.lower().strip(): h for h in headers}
    for campo, variantes in CIGAM_MAP.items():
        for variante in variantes:
            if variante in headers_lower:
                mapa[campo] = headers_lower[variante]
                break
    return mapa


@colaboradores_bp.route('/importar', methods=['GET', 'POST'])
@role_required('admin', 'sgq')
def importar():
    resultado = None
    if request.method == 'POST':
        arquivo = request.files.get('arquivo')
        if not arquivo or arquivo.filename == '':
            flash('Selecione um arquivo CSV ou Excel.', 'danger')
            return redirect(request.url)

        nome_arquivo = arquivo.filename.lower()
        rows = []
        headers = []

        try:
            if nome_arquivo.endswith('.csv'):
                conteudo = arquivo.read().decode('utf-8-sig', errors='replace')
                reader = csv.DictReader(io.StringIO(conteudo), delimiter=';')
                if not reader.fieldnames:
                    reader = csv.DictReader(io.StringIO(conteudo), delimiter=',')
                headers = list(reader.fieldnames or [])
                rows = list(reader)
            elif nome_arquivo.endswith(('.xlsx', '.xls')):
                import openpyxl
                wb = openpyxl.load_workbook(arquivo, read_only=True, data_only=True)
                ws = wb.active
                all_rows = list(ws.values)
                if all_rows:
                    headers = [str(h).strip() if h else '' for h in all_rows[0]]
                    for row in all_rows[1:]:
                        rows.append(dict(zip(headers, [str(v).strip() if v is not None else '' for v in row])))
            else:
                flash('Formato não suportado. Use CSV ou XLSX.', 'danger')
                return redirect(request.url)
        except Exception as e:
            flash(f'Erro ao ler arquivo: {e}', 'danger')
            return redirect(request.url)

        mapa = mapear_colunas(headers)
        setores_db = {s['nome'].lower(): s['id'] for s in query("SELECT id, nome FROM setores WHERE ativo=1")}

        inseridos = atualizados = erros = 0
        for row in rows:
            nome = row.get(mapa.get('nome', ''), '').strip()
            if not nome:
                continue
            codigo = row.get(mapa.get('codigo', ''), '').strip() or None
            cpf = row.get(mapa.get('cpf', ''), '').strip() or None
            cargo = row.get(mapa.get('cargo', ''), '').strip() or None
            email = row.get(mapa.get('email', ''), '').strip() or None
            telefone = row.get(mapa.get('telefone', ''), '').strip() or None
            setor_nome = row.get(mapa.get('setor', ''), '').strip().lower()
            setor_id = setores_db.get(setor_nome)

            try:
                existente = None
                if codigo:
                    existente = query("SELECT id FROM colaboradores WHERE codigo_cigam=?", (codigo,), one=True)
                if not existente and cpf:
                    existente = query("SELECT id FROM colaboradores WHERE cpf=?", (cpf,), one=True)
                if existente:
                    execute(
                        """UPDATE colaboradores SET nome=?,cargo=?,setor_id=?,email=?,telefone=?,
                           atualizado_em=? WHERE id=?""",
                        (nome, cargo, setor_id, email, telefone, now(), existente['id'])
                    )
                    atualizados += 1
                else:
                    execute(
                        """INSERT INTO colaboradores (codigo_cigam,nome,cpf,cargo,setor_id,email,
                           telefone,ativo,importado_em) VALUES (?,?,?,?,?,?,?,1,?)""",
                        (codigo, nome, cpf, cargo, setor_id, email, telefone, now())
                    )
                    inseridos += 1
            except Exception:
                erros += 1

        resultado = {'inseridos': inseridos, 'atualizados': atualizados, 'erros': erros}
        flash(f'Importação concluída: {inseridos} inseridos, {atualizados} atualizados, {erros} erros.', 'success')

    return render_template('colaboradores/importar.html', resultado=resultado)


@colaboradores_bp.route('/exportar')
@login_required
def exportar():
    """Exporta lista de colaboradores em Excel."""
    import openpyxl
    from flask import send_file
    import io as io_mod

    dados = query("""
        SELECT c.codigo_cigam, c.nome, c.cpf, c.cargo, s.nome as setor, s.fabrica,
               c.email, c.telefone, CASE c.ativo WHEN 1 THEN 'Ativo' ELSE 'Inativo' END as status
        FROM colaboradores c LEFT JOIN setores s ON s.id=c.setor_id
        ORDER BY c.nome
    """)

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = 'Colaboradores'
    ws.append(['Código CIGAM', 'Nome', 'CPF', 'Cargo', 'Setor', 'Fábrica', 'E-mail', 'Telefone', 'Status'])
    for r in dados:
        ws.append(list(r))

    buf = io_mod.BytesIO()
    wb.save(buf)
    buf.seek(0)
    return send_file(buf, as_attachment=True, download_name='colaboradores.xlsx',
                     mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')


# ── Sincronização automática CIGAM (W:\Qualidade\funcionario_funcao.csv) ──────

@colaboradores_bp.route('/sync-cigam', methods=['GET', 'POST'])
@role_required('admin')
def sync_cigam():
    """Lê o CSV do CIGAM na rede e sincroniza colaboradores."""
    historico = query(
        "SELECT * FROM cigam_sync_log ORDER BY criado_em DESC LIMIT 10"
    )
    resultado = None

    if request.method == 'POST':
        caminho = request.form.get('caminho', CIGAM_CSV_PATH).strip()

        if not os.path.exists(caminho):
            flash(f'Arquivo não encontrado: {caminho}', 'danger')
            return render_template('colaboradores/sync_cigam.html',
                                   historico=historico, resultado=None,
                                   caminho_padrao=CIGAM_CSV_PATH)

        inseridos = atualizados = ignorados = 0
        try:
            # Tentar encodings comuns do CIGAM
            for enc in ('utf-8-sig', 'latin-1', 'cp1252'):
                try:
                    with open(caminho, encoding=enc) as f:
                        content = f.read()
                    break
                except UnicodeDecodeError:
                    continue

            reader = csv.DictReader(io.StringIO(content), delimiter=';')
            # Normalizar cabeçalhos removendo BOM e espaços
            fieldnames = [fn.strip().lstrip('﻿') for fn in (reader.fieldnames or [])]

            # Mapear colunas flexivelmente
            col_nome = next((f for f in fieldnames if 'pessoa' in f.lower() or 'nome' in f.lower()), None)
            col_cargo = next((f for f in fieldnames if 'cargo' in f.lower() or 'fun' in f.lower()), None)
            col_posto = next((f for f in fieldnames if 'posto' in f.lower()), None)
            col_setor = next((f for f in fieldnames if 'setor' in f.lower()), None)

            if not col_nome:
                flash('Coluna de nome não encontrada no CSV. Verifique o arquivo.', 'danger')
                return redirect(request.url)

            setores_db = {s['nome'].lower(): s['id'] for s in
                          query("SELECT id, nome FROM setores WHERE ativo=1")}

            rows_reader = list(reader)
            for row in rows_reader:
                nome_raw = row.get(col_nome, '').strip()
                nome = strip_codigo(nome_raw)
                if not nome or len(nome) < 3:
                    ignorados += 1
                    continue

                cargo_raw = row.get(col_cargo, '') if col_cargo else ''
                posto_raw = row.get(col_posto, '') if col_posto else ''
                setor_raw = row.get(col_setor, '') if col_setor else ''

                cargo = strip_codigo(cargo_raw) or None
                posto = strip_codigo(posto_raw) or None
                setor_nome = strip_codigo(setor_raw).lower()
                setor_id = setores_db.get(setor_nome)

                # Código CIGAM = parte numérica antes do " - " no campo Pessoa
                m = re.match(r'^(\d+)\s+-', nome_raw)
                codigo_cigam = m.group(1) if m else None

                existente = None
                if codigo_cigam:
                    existente = query(
                        "SELECT id FROM colaboradores WHERE codigo_cigam=?",
                        (codigo_cigam,), one=True
                    )
                if not existente:
                    existente = query(
                        "SELECT id FROM colaboradores WHERE nome=?", (nome,), one=True
                    )

                cargo_final = posto or cargo  # usa posto de trabalho preferindo sobre cargo genérico

                if existente:
                    execute(
                        """UPDATE colaboradores SET nome=?, codigo_cigam=COALESCE(?,codigo_cigam),
                           cargo=?, setor_id=COALESCE(?,setor_id), atualizado_em=? WHERE id=?""",
                        (nome, codigo_cigam, cargo_final, setor_id, now(), existente['id'])
                    )
                    atualizados += 1
                else:
                    execute(
                        """INSERT INTO colaboradores
                           (codigo_cigam, nome, cargo, setor_id, ativo, importado_em)
                           VALUES (?,?,?,?,1,?)""",
                        (codigo_cigam, nome, cargo_final, setor_id, now())
                    )
                    inseridos += 1

        except Exception as e:
            flash(f'Erro na sincronização: {e}', 'danger')
            return redirect(request.url)

        # Registrar log
        execute(
            """INSERT INTO cigam_sync_log (arquivo, inseridos, atualizados, ignorados, usuario_id, criado_em)
               VALUES (?,?,?,?,?,?)""",
            (caminho, inseridos, atualizados, ignorados, session.get('user_id'), now())
        )

        resultado = {'inseridos': inseridos, 'atualizados': atualizados, 'ignorados': ignorados}
        flash(f'Sync CIGAM: {inseridos} inseridos, {atualizados} atualizados, {ignorados} ignorados.', 'success')
        historico = query("SELECT * FROM cigam_sync_log ORDER BY criado_em DESC LIMIT 10")

    return render_template('colaboradores/sync_cigam.html',
                           historico=historico, resultado=resultado,
                           caminho_padrao=CIGAM_CSV_PATH)
