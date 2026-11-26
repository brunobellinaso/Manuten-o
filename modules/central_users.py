import hashlib
import hmac
import json
import os
import sqlite3
import uuid
from pathlib import Path

PASSWORD_ITERATIONS = 240000
AUTH_COOKIE_NAME = "saimon_auth_v2"
BASE_DIR = Path(__file__).resolve().parents[1]
DB_PATH = str(BASE_DIR / "manutencao.db")
WORKSPACE_DIR = Path(__file__).resolve().parents[3]
CENTRAL_USERS_FILE = WORKSPACE_DIR / "apps" / "Sistema_Integrado_Portatil" / "data" / "users.json"


def _load_central_data():
    try:
        return json.loads(CENTRAL_USERS_FILE.read_text(encoding="utf-8"))
    except Exception:
        return {"users": [], "sessions": {}}


def _save_central_data(data):
    payload = json.dumps(data, ensure_ascii=False, indent=2)
    tmp = CENTRAL_USERS_FILE.with_name(f".{CENTRAL_USERS_FILE.name}.{uuid.uuid4().hex}.tmp")
    tmp.write_text(payload, encoding="utf-8")
    os.replace(tmp, CENTRAL_USERS_FILE)
    CENTRAL_USERS_FILE.with_name(CENTRAL_USERS_FILE.name + ".bak").write_text(payload, encoding="utf-8")


def _password_hash(password, salt, iterations):
    digest = hashlib.pbkdf2_hmac(
        "sha256",
        str(password or "").encode("utf-8"),
        str(salt or "").encode("utf-8"),
        int(iterations or PASSWORD_ITERATIONS),
    )
    return digest.hex()


def _verify_password(password, user):
    salt = user.get("salt") or ""
    digest = user.get("password_hash") or ""
    if not salt or not digest:
        return False
    candidates = []
    if user.get("password_iterations"):
        candidates.append(int(user.get("password_iterations") or PASSWORD_ITERATIONS))
    candidates.extend([PASSWORD_ITERATIONS, 120000])
    for iterations in dict.fromkeys(candidates):
        if hmac.compare_digest(_password_hash(password, salt, iterations), str(digest)):
            return True
    return False


def _connect():
    con = sqlite3.connect(DB_PATH, timeout=30)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA busy_timeout=30000")
    con.execute("PRAGMA foreign_keys=ON")
    return con


def ensure_central_user_columns(con):
    cols = {row["name"] for row in con.execute("PRAGMA table_info(usuarios)").fetchall()}
    if "sistema_central" not in cols:
        con.execute("ALTER TABLE usuarios ADD COLUMN sistema_central INTEGER DEFAULT 0")
    if "sistema_user_id" not in cols:
        con.execute("ALTER TABLE usuarios ADD COLUMN sistema_user_id TEXT DEFAULT ''")


def central_has_access(user):
    permissions = user.get("permissions") or []
    return bool(user.get("admin")) or "manutencao_acesso" in permissions


def central_role(user, existing_role=None):
    if bool(user.get("admin")):
        return "admin"
    # Preserva qualquer papel atribuído localmente pelo admin.
    # Só aplica o padrão 'operador' para usuários sem papel definido.
    PAPEIS_VALIDOS = ("admin", "sgq", "gerente", "supervisor", "lider", "manutencao", "operador")
    if existing_role and existing_role in PAPEIS_VALIDOS and existing_role != "operador":
        return existing_role
    return "operador"


def sync_central_colaborador(con, user_row, employee_id="", name="", setor_id=None):
    if not user_row:
        return
    row = None
    if employee_id:
        row = con.execute("SELECT * FROM colaboradores WHERE codigo_cigam=? LIMIT 1", (employee_id,)).fetchone()
    if not row and name:
        row = con.execute("SELECT * FROM colaboradores WHERE lower(nome)=lower(?) LIMIT 1", (name,)).fetchone()
    if not row:
        return
    con.execute(
        """
        UPDATE colaboradores
           SET usuario_id=?,
               setor_id=COALESCE(?, setor_id),
               atualizado_em=datetime('now')
         WHERE id=?
        """,
        (user_row["id"], setor_id, row["id"]),
    )


def sync_central_user(con, user):
    if not central_has_access(user):
        return None
    ensure_central_user_columns(con)
    username = str(user.get("username") or "").strip()
    if not username:
        return None
    central_id = str(user.get("id") or "").strip()
    name = str(user.get("employee_name") or user.get("name") or username).strip()
    employee_id = str(user.get("employee_id") or "").strip()
    sector_name = str(user.get("sector") or "").strip()
    active = 1 if bool(user.get("active", True)) else 0
    setor_id = None
    if sector_name:
        sector_row = con.execute(
            "SELECT id FROM setores WHERE ativo=1 AND lower(nome)=lower(?) ORDER BY id LIMIT 1",
            (sector_name,),
        ).fetchone()
        if sector_row:
            setor_id = sector_row["id"]
    row = con.execute(
        "SELECT * FROM usuarios WHERE sistema_user_id=? OR lower(username)=lower(?) LIMIT 1",
        (central_id, username),
    ).fetchone()
    if row:
        papel = central_role(user, row["papel"])
        con.execute(
            """
            UPDATE usuarios
               SET username=?, nome=?, papel=?, setor_id=COALESCE(?, setor_id), ativo=?, sistema_central=1, sistema_user_id=?, atualizado_em=datetime('now')
             WHERE id=?
            """,
            (username, name, papel, setor_id, active, central_id, row["id"]),
        )
        synced = con.execute("SELECT * FROM usuarios WHERE id=?", (row["id"],)).fetchone()
        sync_central_colaborador(con, synced, employee_id, name, setor_id)
        return synced
    senha_hash = "central-disabled-" + uuid.uuid4().hex
    con.execute(
        """
        INSERT INTO usuarios (username,nome,email,senha_hash,papel,setor_id,ativo,primeiro_acesso,criado_em,sistema_central,sistema_user_id)
        VALUES (?,?,?,?,?,?,?,0,datetime('now'),?,?)
        """,
        (username, name, "", senha_hash, central_role(user), setor_id, active, 1, central_id),
    )
    synced = con.execute("SELECT * FROM usuarios WHERE id=last_insert_rowid()").fetchone()
    sync_central_colaborador(con, synced, employee_id, name, setor_id)
    return synced


def sync_central_users():
    data = _load_central_data()
    con = _connect()
    try:
        ensure_central_user_columns(con)
        active_central_ids = set()
        for user in data.get("users", []) or []:
            sync_central_user(con, user)
            if bool(user.get("active", True)) and central_has_access(user):
                central_id = str(user.get("id") or "").strip()
                if central_id:
                    active_central_ids.add(central_id)
        if active_central_ids:
            placeholders = ','.join('?' for _ in active_central_ids)
            con.execute(
                f"UPDATE usuarios SET ativo=0 WHERE sistema_central=1 AND sistema_user_id NOT IN ({placeholders})",
                tuple(active_central_ids),
            )
        else:
            con.execute("UPDATE usuarios SET ativo=0 WHERE sistema_central=1")
        con.commit()
    finally:
        con.close()


def _maintenance_row_for_central_user(user):
    con = _connect()
    try:
        row = sync_central_user(con, user)
        con.commit()
        if not row:
            return None
        result = dict(row)
        result['_portal_permissions'] = list(user.get('permissions') or [])
        result['_portal_admin'] = bool(user.get('admin'))
        return result
    finally:
        con.close()


def central_login(username, password):
    data = _load_central_data()
    username = str(username or "").strip().lower()
    user = next(
        (
            u for u in data.get("users", []) or []
            if str(u.get("username") or "").strip().lower() == username and bool(u.get("active", True))
        ),
        None,
    )
    if not user or not central_has_access(user) or bool(user.get("password_pending")) or not _verify_password(password, user):
        return None
    return _maintenance_row_for_central_user(user)


def central_session_login(token):
    token = str(token or "").strip()
    if not token:
        return None
    data = _load_central_data()
    session = (data.get("sessions") or {}).get(token)
    if not isinstance(session, dict):
        return None
    user_id = str(session.get("user_id") or "")
    user = next(
        (u for u in data.get("users", []) or [] if str(u.get("id") or "") == user_id and bool(u.get("active", True))),
        None,
    )
    if not user or not central_has_access(user):
        return None
    return _maintenance_row_for_central_user(user)


def central_logout_token(token):
    token = str(token or "").strip()
    if not token:
        return
    data = _load_central_data()
    sessions = data.setdefault("sessions", {})
    if token in sessions:
        sessions.pop(token, None)
        _save_central_data(data)
