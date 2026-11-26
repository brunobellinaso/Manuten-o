"""Acompanhamento de envios, contatos e retornos da manutencao."""
from datetime import datetime

from flask import Blueprint, flash, redirect, render_template, request, session, url_for

from modules.auth import login_required
from modules.db import execute, get_db, now, query


acompanhamento_bp = Blueprint("acompanhamento", __name__)

STATUS = (
    ("aguardando_orcamento", "Aguardando orçamento"),
    ("em_andamento", "Em andamento"),
    ("atrasado", "Atrasados"),
    ("concluido", "Concluídos"),
    ("cancelado", "Cancelados"),
)


def _ensure_table():
    db = get_db()
    db.execute(
        """
        CREATE TABLE IF NOT EXISTS acompanhamentos (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            data TEXT,
            mf TEXT,
            tipo TEXT,
            motivo TEXT,
            destino TEXT,
            contato TEXT,
            nome_contato TEXT,
            previsao TEXT,
            data_retorno TEXT,
            custo REAL DEFAULT 0,
            status TEXT DEFAULT 'aguardando_orcamento',
            observacoes TEXT,
            criado_em TEXT NOT NULL,
            criado_por INTEGER,
            atualizado_em TEXT
        )
        """
    )
    db.commit()


def _status_valido(valor):
    valores = {key for key, _ in STATUS}
    return valor if valor in valores else "aguardando_orcamento"


def _num(valor):
    txt = str(valor or "").strip().replace(".", "").replace(",", ".")
    try:
        return float(txt) if txt else 0
    except ValueError:
        return 0


def _atualizar_atrasados():
    _ensure_table()
    hoje = datetime.now().strftime("%Y-%m-%d")
    execute(
        """
        UPDATE acompanhamentos
           SET status='atrasado', atualizado_em=?
         WHERE previsao IS NOT NULL AND TRIM(previsao)<>''
           AND DATE(previsao) < DATE(?)
           AND status NOT IN ('concluido','cancelado','atrasado')
        """,
        (now(), hoje),
    )


@acompanhamento_bp.route("/")
@login_required
def lista():
    _atualizar_atrasados()
    busca = (request.args.get("busca") or "").strip()
    status = (request.args.get("status") or "").strip()
    args = []
    where = ["1=1"]
    if busca:
        like = f"%{busca}%"
        where.append(
            "(mf LIKE ? OR tipo LIKE ? OR motivo LIKE ? OR destino LIKE ? OR contato LIKE ? OR nome_contato LIKE ? OR observacoes LIKE ?)"
        )
        args.extend([like] * 7)
    if status:
        where.append("status=?")
        args.append(_status_valido(status))
    sql = f"""
        SELECT *
          FROM acompanhamentos
         WHERE {' AND '.join(where)}
         ORDER BY
           CASE status
             WHEN 'atrasado' THEN 1
             WHEN 'aguardando_orcamento' THEN 2
             WHEN 'em_andamento' THEN 3
             WHEN 'concluido' THEN 4
             ELSE 5
           END,
           COALESCE(previsao, data, criado_em) ASC,
           id DESC
    """
    registros = query(sql, args)
    cards = {
        row["status"]: row["total"]
        for row in query("SELECT status, COUNT(*) total FROM acompanhamentos GROUP BY status")
    }
    editar_id = request.args.get("editar", type=int)
    item_edicao = query("SELECT * FROM acompanhamentos WHERE id=?", (editar_id,), one=True) if editar_id else None
    return render_template(
        "acompanhamento/lista.html",
        registros=registros,
        status_options=STATUS,
        cards=cards,
        busca=busca,
        status=status,
        item_edicao=item_edicao,
    )


@acompanhamento_bp.post("/salvar")
@login_required
def salvar():
    _ensure_table()
    item_id = request.form.get("id", type=int)
    dados = {
        "data": request.form.get("data") or None,
        "mf": (request.form.get("mf") or "").strip(),
        "tipo": (request.form.get("tipo") or "").strip(),
        "motivo": (request.form.get("motivo") or "").strip(),
        "destino": (request.form.get("destino") or "").strip(),
        "contato": (request.form.get("contato") or "").strip(),
        "nome_contato": (request.form.get("nome_contato") or "").strip(),
        "previsao": request.form.get("previsao") or None,
        "data_retorno": request.form.get("data_retorno") or None,
        "custo": _num(request.form.get("custo")),
        "status": _status_valido(request.form.get("status")),
        "observacoes": (request.form.get("observacoes") or "").strip(),
    }
    if not dados["data"]:
        dados["data"] = datetime.now().strftime("%Y-%m-%d")
    if not dados["mf"] or not dados["tipo"]:
        flash("Preencha pelo menos Data, MF e Tipo.", "danger")
        return redirect(url_for("acompanhamento.lista", editar=item_id) if item_id else url_for("acompanhamento.lista"))

    if item_id:
        execute(
            """
            UPDATE acompanhamentos
               SET data=?, mf=?, tipo=?, motivo=?, destino=?, contato=?, nome_contato=?,
                   previsao=?, data_retorno=?, custo=?, status=?, observacoes=?, atualizado_em=?
             WHERE id=?
            """,
            (
                dados["data"], dados["mf"], dados["tipo"], dados["motivo"], dados["destino"],
                dados["contato"], dados["nome_contato"], dados["previsao"], dados["data_retorno"],
                dados["custo"], dados["status"], dados["observacoes"], now(), item_id,
            ),
        )
        flash("Acompanhamento atualizado.", "success")
    else:
        execute(
            """
            INSERT INTO acompanhamentos
                (data, mf, tipo, motivo, destino, contato, nome_contato, previsao,
                 data_retorno, custo, status, observacoes, criado_em, criado_por)
            VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            """,
            (
                dados["data"], dados["mf"], dados["tipo"], dados["motivo"], dados["destino"],
                dados["contato"], dados["nome_contato"], dados["previsao"], dados["data_retorno"],
                dados["custo"], dados["status"], dados["observacoes"], now(), session.get("user_id"),
            ),
        )
        flash("Acompanhamento cadastrado.", "success")
    _atualizar_atrasados()
    return redirect(url_for("acompanhamento.lista"))


@acompanhamento_bp.post("/<int:item_id>/excluir")
@login_required
def excluir(item_id):
    _ensure_table()
    execute("DELETE FROM acompanhamentos WHERE id=?", (item_id,))
    flash("Acompanhamento removido.", "success")
    return redirect(url_for("acompanhamento.lista"))
