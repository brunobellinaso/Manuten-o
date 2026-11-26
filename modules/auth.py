"""Autenticação — login/logout, decorators login_required e role_required"""
from functools import wraps
import os
from urllib.parse import quote
from flask import Blueprint, render_template, request, redirect, url_for, session, flash, g
from werkzeug.security import check_password_hash, generate_password_hash
from modules.db import query, execute, now, log_audit
from modules.central_users import AUTH_COOKIE_NAME, central_login, central_logout_token

SISTEMA_PORTAL_URL = os.environ.get("SISTEMA_PORTAL_URL", "http://192.168.0.247:9000").rstrip("/")
MANUTENCAO_PUBLIC_URL = os.environ.get("MANUTENCAO_PUBLIC_URL", "http://192.168.0.247:8508").rstrip("/")

auth_bp = Blueprint('auth', __name__)


def row_get(row, key, default=None):
    if not row:
        return default
    if hasattr(row, "get"):
        return row.get(key, default)
    try:
        return row[key] if key in row.keys() else default
    except Exception:
        return default


def get_current_user():
    """Retorna o usuário logado ou None."""
    if 'user_id' not in session:
        return None
    if not hasattr(g, 'current_user'):
        g.current_user = query("SELECT * FROM usuarios WHERE id = ?", (session['user_id'],), one=True)
    return g.current_user


def get_responsavel_setor_ids(user):
    """Retorna lista de setor_ids onde o usuário é responsável (lider/supervisor/gerente)."""
    col = query("SELECT id FROM colaboradores WHERE usuario_id=?", (user['id'],), one=True)
    if not col:
        return [user['setor_id']] if row_get(user, 'setor_id') else []
    rows = query(
        "SELECT setor_id FROM setor_responsaveis sr JOIN setores s ON s.id=sr.setor_id WHERE sr.colaborador_id=? AND s.ativo=1",
        (col['id'],)
    )
    ids = [r['setor_id'] for r in rows]
    if not ids and row_get(user, 'setor_id'):
        ids = [user['setor_id']]
    return ids


def get_user_filtro(user=None):
    """
    Retorna dict de filtro baseado no papel do usuário, ou None para admin.

    Tipos retornados:
      'lider'          → filtra por setores do responsável
      'executor'       → filtra por planos atribuídos ao colaborador
      'lider_executor' → OR: setores do responsável OU planos atribuídos
    Admin / sem vínculo → None
    """
    if user is None:
        user = get_current_user()
    if not user or user['papel'] in ('admin', 'sgq'):
        return None

    col = query("SELECT id, nome FROM colaboradores WHERE usuario_id=?", (user['id'],), one=True)
    col_id   = col['id']   if col else None
    col_nome = col['nome'] if col else user['nome']

    if user['papel'] in ('lider', 'supervisor', 'gerente'):
        setor_ids, setor_nomes = [], []
        if col_id:
            setores = query("""
                SELECT s.id, s.nome FROM setores s
                JOIN setor_responsaveis sr ON sr.setor_id=s.id
                WHERE sr.colaborador_id=? AND s.ativo=1
            """, (col_id,))
            setor_ids   = [s['id']   for s in setores]
            setor_nomes = [s['nome'] for s in setores]
        if not setor_ids and row_get(user, 'setor_id'):
            s = query("SELECT id, nome FROM setores WHERE id=?", (user['setor_id'],), one=True)
            if s:
                setor_ids, setor_nomes = [s['id']], [s['nome']]

        tambem_exec = user['tambem_executor'] if 'tambem_executor' in user.keys() else 0
        tipo = 'lider_executor' if (tambem_exec and col_id) else 'lider'

        return {
            'tipo': tipo,
            'colaborador_id': col_id,
            'nome': col_nome,
            'setor_ids': setor_ids,
            'setor_nomes': setor_nomes,
        }

    if user['papel'] in ('manutencao', 'operador'):
        setor_ids = [user['setor_id']] if row_get(user, 'setor_id') else []
        return {
            'tipo': 'executor',
            'colaborador_id': col_id,
            'nome': col_nome,
            'setor_ids': setor_ids,
        }

    return None


def sql_setor_filter(filtro, alias='e'):
    """Cláusula AND para filtrar por setor. Vazio se sem restrição."""
    if not filtro or not filtro.get('setor_ids'):
        return '', []
    ids = filtro['setor_ids']
    ph  = ','.join('?' * len(ids))
    return f' AND {alias}.setor_id IN ({ph})', list(ids)


def sql_executor_filter(filtro, alias='pp'):
    """Cláusula AND para filtrar planos pelo executor."""
    if not filtro or not filtro.get('colaborador_id'):
        return '', []
    cid = filtro['colaborador_id']
    return (
        f' AND ({alias}.executor_id=? OR EXISTS ('
        f'SELECT 1 FROM plano_executores pe WHERE pe.plano_id={alias}.id AND pe.colaborador_id=?))',
        [cid, cid]
    )


def sql_lider_executor_filter(filtro, eq_alias='e', pp_alias='pp'):
    """
    Para 'lider_executor': setor do líder OU executor designado.
    Retorna cláusula AND com OR interno.
    """
    if not filtro:
        return '', []
    ids = filtro.get('setor_ids', [])
    cid = filtro.get('colaborador_id')
    if not ids and not cid:
        return '', []

    partes, args = [], []
    if ids:
        ph = ','.join('?' * len(ids))
        partes.append(f'{eq_alias}.setor_id IN ({ph})')
        args += ids
    if cid:
        partes.append(
            f'({pp_alias}.executor_id=? OR EXISTS ('
            f'SELECT 1 FROM plano_executores pe WHERE pe.plano_id={pp_alias}.id AND pe.colaborador_id=?))'
        )
        args += [cid, cid]

    return ' AND (' + ' OR '.join(partes) + ')', args


def login_required(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        if 'user_id' not in session:
            return redirect(url_for('auth.login', next=request.url))
        user = get_current_user()
        if not user:
            session.clear()
            return redirect(url_for('auth.login'))
        return f(*args, **kwargs)
    return decorated


def role_required(*roles):
    """Permite acesso apenas a papéis listados. admin sempre tem acesso."""
    def decorator(f):
        @wraps(f)
        def decorated(*args, **kwargs):
            if 'user_id' not in session:
                return redirect(url_for('auth.login'))
            user = get_current_user()
            if not user or (user['papel'] not in roles and user['papel'] != 'admin'):
                flash('Acesso não autorizado para seu perfil.', 'danger')
                return redirect(url_for('dashboard.index'))
            return f(*args, **kwargs)
        return decorated
    return decorator


@auth_bp.before_app_request
def load_user():
    g.current_user = get_current_user()
    if g.current_user:
        # Mantém a sessão alinhada a alterações de perfil feitas no banco,
        # sem exigir que o usuário saia e entre novamente.
        session['user_papel'] = g.current_user['papel']
        session['user_nome'] = g.current_user['nome']
    g.user_filtro  = get_user_filtro(g.current_user)

    # Flags de visibilidade do menu lateral
    if g.current_user:
        filtro = g.user_filtro
        if not filtro:
            # admin/sgq — veem tudo
            g.has_vazao_gas = bool(query(
                "SELECT 1 FROM equipamentos WHERE controla_vazao_gas=1 AND status='ativo' LIMIT 1",
                one=True))
            g.has_pecas = bool(query(
                "SELECT 1 FROM pecas_equipamentos LIMIT 1", one=True))
            g.has_horimetro = bool(query(
                """SELECT 1 FROM equipamentos e WHERE e.status='ativo' AND (
                       e.controla_horimetro=1
                       OR EXISTS (SELECT 1 FROM planos_preventivos
                                  WHERE equipamento_id=e.id
                                    AND tipo_gatilho IN ('horimetro','duplo') AND ativo=1)
                   ) LIMIT 1""",
                one=True))
        else:
            setor_ids = filtro.get('setor_ids') or []
            if setor_ids:
                ph = ','.join('?' * len(setor_ids))
                g.has_vazao_gas = bool(query(
                    f"SELECT 1 FROM equipamentos WHERE controla_vazao_gas=1 AND status='ativo' AND setor_id IN ({ph}) LIMIT 1",
                    setor_ids, one=True))
                g.has_pecas = bool(query(
                    f"SELECT 1 FROM pecas_equipamentos pe JOIN equipamentos e ON e.id=pe.equipamento_id WHERE e.setor_id IN ({ph}) LIMIT 1",
                    setor_ids, one=True))
                g.has_horimetro = bool(query(
                    f"""SELECT 1 FROM equipamentos e WHERE e.status='ativo'
                        AND e.setor_id IN ({ph})
                        AND (
                            e.controla_horimetro=1
                            OR EXISTS (SELECT 1 FROM planos_preventivos
                                       WHERE equipamento_id=e.id
                                         AND tipo_gatilho IN ('horimetro','duplo') AND ativo=1)
                        ) LIMIT 1""",
                    setor_ids, one=True))
            else:
                g.has_vazao_gas = False
                g.has_pecas = False
                g.has_horimetro = False
    else:
        g.has_vazao_gas = False
        g.has_pecas = False
        g.has_horimetro = False


def _home_url(user):
    """URL de destino após login, baseada no papel do usuário."""
    return url_for('lider.inicio')


@auth_bp.route('/login', methods=['GET', 'POST'])
def login():
    if 'user_id' in session:
        return redirect(url_for('dashboard.index'))
    if request.method == 'GET':
        token = (
            request.cookies.get(AUTH_COOKIE_NAME)
            or request.cookies.get("saimon_auth")
            or request.headers.get("X-Auth-Token")
            or request.args.get("auth_token")
            or ""
        )
        if token:
            return "Acesso negado ao modulo de manutencao.", 403
    if request.method == 'POST':
        username = request.form.get('username', '').strip()
        senha = request.form.get('senha', '')
        user = query("SELECT * FROM usuarios WHERE username = ? AND ativo = 1", (username,), one=True)
        if user and check_password_hash(user['senha_hash'], senha):
            session.clear()
            session['user_id'] = user['id']
            session['user_nome'] = user['nome']
            session['user_papel'] = user['papel']
            log_audit('usuarios', user['id'], 'login', usuario_id=user['id'])
            next_page = request.args.get('next')
            return redirect(next_page or _home_url(user))
        user = central_login(username, senha)
        if user:
            session.clear()
            session['user_id'] = user['id']
            session['user_nome'] = user['nome']
            session['user_papel'] = user['papel']
            session['portal_permissions'] = list(user.get('_portal_permissions') or [])
            session['portal_admin'] = bool(user.get('_portal_admin'))
            log_audit('usuarios', user['id'], 'login_central', usuario_id=user['id'])
            next_page = request.args.get('next')
            return redirect(next_page or _home_url(user))
        flash('Usuário ou senha inválidos.', 'danger')
    return redirect(f"{SISTEMA_PORTAL_URL}/?redirect={quote(MANUTENCAO_PUBLIC_URL + '/', safe='')}")


@auth_bp.route('/logout')
def logout():
    uid = session.get('user_id')
    if uid:
        log_audit('usuarios', uid, 'logout', usuario_id=uid)
    token = (
        request.cookies.get(AUTH_COOKIE_NAME)
        or request.cookies.get("saimon_auth")
        or request.headers.get("X-Auth-Token")
        or request.args.get("auth_token")
        or ""
    )
    if token:
        central_logout_token(token)
    session.clear()
    resp = redirect(SISTEMA_PORTAL_URL + "/")
    resp.delete_cookie(AUTH_COOKIE_NAME)
    resp.delete_cookie("saimon_auth")
    return resp


@auth_bp.route('/alterar-senha', methods=['GET', 'POST'])
@login_required
def alterar_senha():
    user = get_current_user()
    if request.method == 'POST':
        senha_atual = request.form.get('senha_atual', '')
        nova_senha = request.form.get('nova_senha', '')
        confirmar = request.form.get('confirmar', '')
        if not check_password_hash(user['senha_hash'], senha_atual):
            flash('Senha atual incorreta.', 'danger')
        elif len(nova_senha) < 6:
            flash('A nova senha deve ter no mínimo 6 caracteres.', 'danger')
        elif nova_senha != confirmar:
            flash('As senhas não coincidem.', 'danger')
        else:
            execute("UPDATE usuarios SET senha_hash=?, primeiro_acesso=0, atualizado_em=? WHERE id=?",
                    (generate_password_hash(nova_senha), now(), user['id']))
            log_audit('usuarios', user['id'], 'alterar_senha', usuario_id=user['id'])
            flash('Senha alterada com sucesso.', 'success')
            return redirect(url_for('dashboard.index'))
    return render_template('alterar_senha.html', user=user)


# ── Gestão de Usuários (admin) ──────────────────────────────────────────────

@auth_bp.route('/usuarios')
@role_required('admin', 'sgq')
def usuarios():
    lista = query("""
        SELECT u.*, s.nome as setor_nome
        FROM usuarios u
        LEFT JOIN setores s ON s.id = u.setor_id
        WHERE u.ativo = 1
        ORDER BY u.nome
    """)
    return render_template('usuarios/lista.html', usuarios=lista)


@auth_bp.route('/usuarios/novo', methods=['GET', 'POST'])
@role_required('admin', 'sgq')
def usuario_novo():
    setores = query("SELECT * FROM setores WHERE ativo=1 ORDER BY fabrica, nome")
    colaboradores = query("SELECT id, nome, cargo FROM colaboradores WHERE ativo=1 ORDER BY nome")
    plantas_all = query("SELECT DISTINCT fabrica FROM plantas ORDER BY fabrica")
    if request.method == 'POST':
        nome = request.form['nome'].strip()
        username = request.form['username'].strip()
        email = request.form.get('email', '').strip()
        papel = request.form['papel']
        setor_ids_raw = request.form.getlist('setor_ids')
        setor_id = int(setor_ids_raw[0]) if setor_ids_raw else None
        senha = request.form.get('senha', 'trocar123')
        tambem_executor = 1 if request.form.get('tambem_executor') else 0
        fabrica_visualizacao = ','.join(request.form.getlist('fabrica_visualizacao'))
        uid = execute(
            """INSERT INTO usuarios (nome, username, email, senha_hash, papel, setor_id,
               tambem_executor, fabrica_visualizacao, ativo, primeiro_acesso, criado_em)
               VALUES (?,?,?,?,?,?,?,?,1,1,?)""",
            (nome, username, email, generate_password_hash(senha), papel, setor_id,
             tambem_executor, fabrica_visualizacao, now())
        )
        col_id = request.form.get('colaborador_id') or None
        if col_id:
            execute("UPDATE colaboradores SET usuario_id=? WHERE id=?", (uid, int(col_id)))
            if papel in ('lider', 'supervisor', 'gerente'):
                execute("DELETE FROM setor_responsaveis WHERE colaborador_id=?", (int(col_id),))
                for sid in setor_ids_raw:
                    execute(
                        "INSERT OR IGNORE INTO setor_responsaveis (setor_id, colaborador_id, papel, criado_em) VALUES (?,?,?,?)",
                        (int(sid), int(col_id), papel, now())
                    )
        log_audit('usuarios', uid, 'insert', usuario_id=session.get('user_id'))
        flash(f'Usuário {nome} criado. Senha inicial: {senha}', 'success')
        return redirect(url_for('auth.usuarios'))
    return render_template('usuarios/form.html', usuario=None, setores=setores,
                           colaboradores=colaboradores, colaborador_vinculado=None,
                           plantas_all=plantas_all, setores_vinculados_ids=[])


@auth_bp.route('/usuarios/<int:uid>/editar', methods=['GET', 'POST'])
@role_required('admin', 'sgq')
def usuario_editar(uid):
    user = query("SELECT * FROM usuarios WHERE id=?", (uid,), one=True)
    setores = query("SELECT * FROM setores WHERE ativo=1 ORDER BY fabrica, nome")
    colaboradores = query("SELECT id, nome, cargo FROM colaboradores WHERE ativo=1 ORDER BY nome")
    colaborador_vinculado = query("SELECT id, nome FROM colaboradores WHERE usuario_id=?", (uid,), one=True)
    plantas_all = query("SELECT DISTINCT fabrica FROM plantas ORDER BY fabrica")
    if not user:
        flash('Usuário não encontrado.', 'danger')
        return redirect(url_for('auth.usuarios'))
    if request.method == 'POST':
        nome = request.form['nome'].strip()
        email = request.form.get('email', '').strip()
        papel = request.form['papel']
        setor_ids_raw = request.form.getlist('setor_ids')
        setor_id = int(setor_ids_raw[0]) if setor_ids_raw else None
        ativo = 1 if request.form.get('ativo') else 0
        tambem_executor = 1 if request.form.get('tambem_executor') else 0
        fabrica_visualizacao = ','.join(request.form.getlist('fabrica_visualizacao'))
        execute(
            "UPDATE usuarios SET nome=?,email=?,papel=?,setor_id=?,ativo=?,tambem_executor=?,fabrica_visualizacao=?,atualizado_em=? WHERE id=?",
            (nome, email, papel, setor_id, ativo, tambem_executor, fabrica_visualizacao, now(), uid)
        )
        col_id = request.form.get('colaborador_id') or None
        execute("UPDATE colaboradores SET usuario_id=NULL WHERE usuario_id=?", (uid,))
        if col_id:
            execute("UPDATE colaboradores SET usuario_id=? WHERE id=?", (uid, int(col_id)))
            if papel in ('lider', 'supervisor', 'gerente'):
                execute("DELETE FROM setor_responsaveis WHERE colaborador_id=?", (int(col_id),))
                for sid in setor_ids_raw:
                    execute(
                        "INSERT OR IGNORE INTO setor_responsaveis (setor_id, colaborador_id, papel, criado_em) VALUES (?,?,?,?)",
                        (int(sid), int(col_id), papel, now())
                    )
        nova_senha = request.form.get('nova_senha', '').strip()
        if nova_senha and len(nova_senha) >= 6:
            execute("UPDATE usuarios SET senha_hash=?,primeiro_acesso=1 WHERE id=?",
                    (generate_password_hash(nova_senha), uid))
        log_audit('usuarios', uid, 'update', usuario_id=session.get('user_id'))
        flash('Usuário atualizado.', 'success')
        return redirect(url_for('auth.usuarios'))
    setores_vinculados_ids = []
    if colaborador_vinculado:
        rows = query("SELECT setor_id FROM setor_responsaveis WHERE colaborador_id=?", (colaborador_vinculado['id'],))
        setores_vinculados_ids = [r['setor_id'] for r in rows]
    if not setores_vinculados_ids and row_get(user, 'setor_id'):
        setores_vinculados_ids = [user['setor_id']]
    return render_template('usuarios/form.html', usuario=user, setores=setores,
                           colaboradores=colaboradores, colaborador_vinculado=colaborador_vinculado,
                           plantas_all=plantas_all, setores_vinculados_ids=setores_vinculados_ids)
