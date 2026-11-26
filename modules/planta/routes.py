"""Módulo Planta Baixa — upload por fábrica, posicionamento visual de equipamentos"""
import os
import uuid
from flask import (Blueprint, render_template, request, redirect, url_for,
                   flash, session, send_from_directory, current_app, jsonify)
from werkzeug.utils import secure_filename
from modules.db import query, execute, now, log_audit
from modules.auth import login_required, role_required

planta_bp = Blueprint('planta', __name__)

ALLOWED_IMAGES = {'png', 'jpg', 'jpeg', 'webp'}


def extensao_ok(filename):
    return '.' in filename and filename.rsplit('.', 1)[1].lower() in ALLOWED_IMAGES


@planta_bp.route('/')
@role_required('admin', 'manutencao', 'sgq', 'operador')
def index():
    plantas = query("SELECT * FROM plantas ORDER BY fabrica")
    return render_template('planta/index.html', plantas=plantas)


@planta_bp.route('/<fabrica>')
@role_required('admin', 'manutencao', 'sgq', 'operador')
def visualizar(fabrica):
    planta = query("SELECT * FROM plantas WHERE fabrica=?", (fabrica,), one=True)
    if not planta:
        flash(f'Planta da {fabrica} não cadastrada. Faça upload primeiro.', 'warning')
        return redirect(url_for('planta.index'))

    equipamentos = query("""
        SELECT e.*, s.nome as setor_nome,
               (SELECT COUNT(*) FROM ordens_servico WHERE equipamento_id=e.id
                AND status IN ('aberta','em_andamento','executada')) as os_abertas,
               (SELECT MAX(data_abertura) FROM ordens_servico WHERE equipamento_id=e.id
                AND status='aberta' AND prazo < DATE('now')) as tem_atraso
        FROM equipamentos e
        LEFT JOIN setores s ON s.id=e.setor_id
        WHERE e.fabrica=? AND e.status='ativo'
          AND e.planta_x IS NOT NULL AND e.planta_y IS NOT NULL
        ORDER BY e.codigo
    """, (fabrica,))

    return render_template('planta/visualizar.html',
                           planta=planta, equipamentos=equipamentos, fabrica=fabrica)


@planta_bp.route('/<fabrica>/configurar')
@role_required('admin', 'sgq')
def configurar(fabrica):
    planta = query("SELECT * FROM plantas WHERE fabrica=?", (fabrica,), one=True)
    if not planta:
        flash(f'Faça o upload da planta da {fabrica} primeiro.', 'warning')
        return redirect(url_for('planta.upload'))

    todos_equipamentos = query("""
        SELECT e.*, s.nome as setor_nome
        FROM equipamentos e LEFT JOIN setores s ON s.id=e.setor_id
        WHERE e.fabrica=? AND e.status='ativo'
        ORDER BY e.codigo
    """, (fabrica,))

    return render_template('planta/configurar.html',
                           planta=planta, equipamentos=todos_equipamentos, fabrica=fabrica)


@planta_bp.route('/salvar-posicao', methods=['POST'])
@role_required('admin', 'sgq')
def salvar_posicao():
    """Salva coordenadas x,y (em %) do equipamento na planta."""
    eid = request.form.get('equipamento_id')
    x = request.form.get('x')
    y = request.form.get('y')
    if not eid or x is None or y is None:
        return jsonify({'ok': False, 'msg': 'Dados incompletos'}), 400
    execute(
        "UPDATE equipamentos SET planta_x=?, planta_y=?, atualizado_em=? WHERE id=?",
        (float(x), float(y), now(), int(eid))
    )
    return jsonify({'ok': True})


@planta_bp.route('/salvar-posicao-bulk', methods=['POST'])
@role_required('admin', 'sgq')
def salvar_posicao_bulk():
    """Salva posições de múltiplos equipamentos de uma vez (JSON)."""
    data = request.get_json(force=True)
    for item in data.get('posicoes', []):
        execute(
            "UPDATE equipamentos SET planta_x=?, planta_y=?, atualizado_em=? WHERE id=?",
            (item['x'], item['y'], now(), item['id'])
        )
    return jsonify({'ok': True, 'atualizados': len(data.get('posicoes', []))})


@planta_bp.route('/upload', methods=['GET', 'POST'])
@role_required('admin', 'sgq')
def upload():
    if request.method == 'POST':
        fabrica = request.form.get('fabrica')
        arquivo = request.files.get('arquivo')
        if not fabrica or not arquivo or arquivo.filename == '':
            flash('Selecione a fábrica e um arquivo de imagem.', 'danger')
            return redirect(request.url)
        if not extensao_ok(arquivo.filename):
            flash('Apenas imagens PNG, JPG ou WEBP são aceitas.', 'danger')
            return redirect(request.url)

        ext = arquivo.filename.rsplit('.', 1)[1].lower()
        nome = f"planta_{fabrica.lower().replace(' ', '_')}_{uuid.uuid4().hex[:8]}.{ext}"
        pasta = current_app.config['PLANTAS_FOLDER']
        os.makedirs(pasta, exist_ok=True)
        arquivo.save(os.path.join(pasta, nome))

        existente = query("SELECT id FROM plantas WHERE fabrica=?", (fabrica,), one=True)
        if existente:
            execute("UPDATE plantas SET arquivo=?,atualizado_em=?,enviado_por=? WHERE fabrica=?",
                    (nome, now(), session['user_id'], fabrica))
        else:
            execute("INSERT INTO plantas (fabrica, arquivo, enviado_por, criado_em) VALUES (?,?,?,?)",
                    (fabrica, nome, session['user_id'], now()))

        flash(f'Planta da {fabrica} atualizada.', 'success')
        return redirect(url_for('planta.visualizar', fabrica=fabrica))

    plantas = query("SELECT * FROM plantas ORDER BY fabrica")
    return render_template('planta/upload.html', plantas=plantas)


@planta_bp.route('/img/<filename>')
@login_required
def img(filename):
    return send_from_directory(current_app.config['PLANTAS_FOLDER'], filename)
