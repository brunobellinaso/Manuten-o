"""Envio de itens/equipamentos para conserto externo."""
from flask import Blueprint, flash, redirect, render_template, request, session, url_for

from modules.auth import login_required
from modules.db import execute, get_db, log_audit, now, query


conserto_externo_bp = Blueprint("conserto_externo", __name__)

STATUS = (
    ("aguardando_envio", "Aguardando envio"),
    ("enviado", "Enviado"),
    ("em_conserto", "Em conserto"),
    ("aguardando_retorno", "Aguardando retorno"),
    ("retornado", "Retornado"),
    ("cancelado", "Cancelado"),
)
STATUS_LABELS = dict(STATUS)


def _ensure_table():
    db = get_db()
    db.execute(
        """
        CREATE TABLE IF NOT EXISTS envios_conserto_externo (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            mf TEXT NOT NULL,
            destinatario TEXT NOT NULL,
            descricao TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'aguardando_envio',
            criado_em TEXT NOT NULL,
            criado_por INTEGER,
            atualizado_em TEXT
        )
        """
    )
    colunas = {row[1] for row in db.execute("PRAGMA table_info(envios_conserto_externo)").fetchall()}
    if "data_retorno" not in colunas:
        db.execute("ALTER TABLE envios_conserto_externo ADD COLUMN data_retorno TEXT")
    db.commit()


@conserto_externo_bp.route("/")
@login_required
def lista():
    _ensure_table()
    envios = query(
        """
        SELECT c.*, u.nome AS criado_por_nome,
               (SELECT e.nome FROM equipamentos e
                 WHERE UPPER(TRIM(e.codigo))=UPPER(TRIM(c.mf)) ORDER BY e.id LIMIT 1) AS equipamento
          FROM envios_conserto_externo c
          LEFT JOIN usuarios u ON u.id=c.criado_por
         ORDER BY c.id DESC
        """
    )
    mfs = query(
        "SELECT codigo, nome FROM equipamentos WHERE codigo IS NOT NULL AND TRIM(codigo)<>'' "
        "AND COALESCE(status,'ativo') NOT IN ('excluido') ORDER BY codigo"
    )
    return render_template("equipamentos/conserto_externo.html", envios=envios, mfs=mfs,
                           status_opcoes=STATUS, status_labels=STATUS_LABELS)


@conserto_externo_bp.route("/novo", methods=["POST"])
@login_required
def novo():
    _ensure_table()
    mf = (request.form.get("mf") or "").strip().upper()
    destinatario = (request.form.get("destinatario") or "").strip()
    descricao = (request.form.get("descricao") or "").strip()
    status = request.form.get("status") or "aguardando_envio"
    if status not in STATUS_LABELS:
        status = "aguardando_envio"
    if not mf or not destinatario or not descricao:
        flash("Preencha MF, destinatário e descrição do item.", "warning")
        return redirect(url_for("conserto_externo.lista"))
    envio_id = execute(
        "INSERT INTO envios_conserto_externo (mf, destinatario, descricao, status, criado_em, criado_por, atualizado_em, data_retorno) "
        "VALUES (?,?,?,?,?,?,?,?)",
        (mf, destinatario, descricao, status, now(), session.get("user_id"), now(),
         now() if status == "retornado" else None),
    )
    log_audit("envios_conserto_externo", envio_id, "criado", usuario_id=session.get("user_id"))
    flash(f"Envio {envio_id} criado.", "success")
    return redirect(url_for("conserto_externo.lista"))


@conserto_externo_bp.route("/<int:envio_id>/status", methods=["POST"])
@login_required
def alterar_status(envio_id):
    _ensure_table()
    status = request.form.get("status") or ""
    atual = query("SELECT status FROM envios_conserto_externo WHERE id=?", (envio_id,), one=True)
    if not atual or status not in STATUS_LABELS:
        flash("Envio ou status inválido.", "warning")
        return redirect(url_for("conserto_externo.lista"))
    if status != atual["status"]:
        # Data de retorno = momento em que o status passou para "Retornado"; sai se o status deixar de ser.
        execute(
            "UPDATE envios_conserto_externo SET status=?, atualizado_em=?, data_retorno=? WHERE id=?",
            (status, now(), now() if status == "retornado" else None, envio_id),
        )
        log_audit("envios_conserto_externo", envio_id, "status", campo="status",
                  valor_anterior=atual["status"], valor_novo=status, usuario_id=session.get("user_id"))
    return redirect(url_for("conserto_externo.lista"))


@conserto_externo_bp.route("/<int:envio_id>/excluir", methods=["POST"])
@login_required
def excluir(envio_id):
    _ensure_table()
    execute("DELETE FROM envios_conserto_externo WHERE id=?", (envio_id,))
    log_audit("envios_conserto_externo", envio_id, "excluido", usuario_id=session.get("user_id"))
    flash(f"Envio {envio_id} excluído.", "success")
    return redirect(url_for("conserto_externo.lista"))
