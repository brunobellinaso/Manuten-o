"""Módulo Documentos — upload, visualização e download de arquivos por equipamento"""
import os
import uuid
import mimetypes
from flask import (Blueprint, render_template, request, redirect, url_for,
                   flash, session, send_from_directory, send_file, current_app, abort)
from werkzeug.utils import secure_filename
from modules.db import query, execute, now, log_audit
from modules.auth import login_required, role_required

documentos_bp = Blueprint('documentos', __name__)

ALLOWED_EXT = {
    'pdf', 'tif', 'tiff',
    'jpg', 'jpeg', 'png', 'gif', 'bmp', 'webp',
    'doc', 'docx', 'odt', 'rtf',
    'xls', 'xlsx', 'ods', 'csv',
    'txt', 'xml',
}

TIPOS_DOC = [
    ('manutencao_externa', 'Manutenção Externa'),
    ('entrega_tecnica',    'Entrega Técnica'),
    ('nota_fiscal',        'Nota Fiscal'),
    ('diagrama_eletrico',  'Diagrama Elétrico'),
    ('manual',             'Manual do Equipamento'),
    ('certificado',        'Certificado'),
    ('laudo',              'Laudo NR12'),
    ('laudo_nr13',         'Laudo NR13'),
    ('procedimento_trabalho',   'Procedimento de Trabalho'),
    ('procedimento_seguranca',  'Procedimento de Segurança'),
    ('medicao_nr10',            'Medição NR10 Aterramento'),
    ('foto',               'Foto / Registro Visual'),
    ('outro',              'Outro'),
]

TIPO_LABELS = {v: l for v, l in TIPOS_DOC}


def extensao_ok(filename):
    return '.' in filename and filename.rsplit('.', 1)[1].lower() in ALLOWED_EXT


def salvar_arquivo(file, subfolder='equipamentos'):
    ext = file.filename.rsplit('.', 1)[1].lower()
    nome = f"{uuid.uuid4().hex}.{ext}"
    pasta = os.path.join(current_app.config['UPLOAD_FOLDER'], subfolder)
    os.makedirs(pasta, exist_ok=True)
    file.save(os.path.join(pasta, nome))
    return nome


@documentos_bp.route('/equipamento/<int:eid>')
@login_required
def lista(eid):
    return redirect(url_for('documentos.upload', eid=eid))


@documentos_bp.route('/upload/<int:eid>', methods=['GET', 'POST'])
@login_required
def upload(eid):
    eq = query("SELECT * FROM equipamentos WHERE id=?", (eid,), one=True)
    if not eq:
        flash('Equipamento não encontrado.', 'danger')
        return redirect(url_for('equipamentos.lista'))

    papel = session.get('user_papel', 'operador')
    pode_upload = papel in ('admin', 'manutencao', 'lider', 'sgq')

    if request.method == 'POST':
        if not pode_upload:
            flash('Sem permissão para enviar documentos.', 'danger')
            return redirect(request.url)

        tipo          = request.form.get('tipo', 'outro')
        titulo        = request.form.get('titulo', '').strip()
        data_doc      = request.form.get('data_documento') or None
        observacoes   = request.form.get('observacoes', '').strip() or None
        arquivo       = request.files.get('arquivo')

        if not arquivo or arquivo.filename == '':
            flash('Selecione um arquivo.', 'danger')
            return redirect(request.url)
        if not titulo:
            flash('Informe o título do documento.', 'danger')
            return redirect(request.url)
        if not extensao_ok(arquivo.filename):
            flash('Formato de arquivo não suportado.', 'danger')
            return redirect(request.url)

        nome_original = arquivo.filename
        nome_arquivo  = salvar_arquivo(arquivo, 'equipamentos')

        did = execute(
            """INSERT INTO documentos
               (equipamento_id, tipo, titulo, arquivo, nome_original, data_documento,
                observacoes, status, enviado_por, criado_em)
               VALUES (?,?,?,?,?,?,?,?,?,?)""",
            (eid, tipo, titulo, nome_arquivo, nome_original, data_doc,
             observacoes, 'ativo', session['user_id'], now())
        )
        log_audit('documentos', did, 'insert', usuario_id=session.get('user_id'))
        flash('Documento enviado com sucesso.', 'success')
        return redirect(url_for('documentos.upload', eid=eid))

    docs = query("""
        SELECT d.*, u.nome as enviado_nome
        FROM documentos d
        LEFT JOIN usuarios u ON u.id = d.enviado_por
        WHERE d.equipamento_id = ? AND d.status = 'ativo'
        ORDER BY d.tipo, d.criado_em DESC
    """, (eid,))

    # Agrupar por tipo
    grupos = {}
    for d in docs:
        t = d['tipo']
        grupos.setdefault(t, []).append(d)

    return render_template('documentos/upload.html',
                           eq=eq,
                           grupos=grupos,
                           tipos_doc=TIPOS_DOC,
                           tipo_labels=TIPO_LABELS,
                           pode_upload=pode_upload)


def _buscar_nome_original(filename):
    doc = query("SELECT nome_original FROM documentos WHERE arquivo=?", (filename,), one=True)
    if doc and doc['nome_original']:
        return doc['nome_original']
    foto = query("SELECT descricao FROM os_fotos WHERE arquivo=?", (filename,), one=True)
    if foto and foto['descricao']:
        return foto['descricao']
    return filename


@documentos_bp.route('/ver/<subfolder>/<filename>')
@login_required
def ver_arquivo(subfolder, filename):
    """Abre o arquivo em uma página HTML — evita o modo 'Download PDF' do Chrome."""
    pasta   = os.path.join(current_app.config['UPLOAD_FOLDER'], subfolder)
    caminho = os.path.join(pasta, filename)
    if not os.path.isfile(caminho):
        abort(404)
    nome_display = _buscar_nome_original(filename)
    ext = filename.rsplit('.', 1)[-1].lower() if '.' in filename else ''
    url_raw = url_for('documentos.servir_arquivo', subfolder=subfolder, filename=filename)
    url_dl  = url_for('documentos.download_arquivo', subfolder=subfolder, filename=filename)
    imagens = {'jpg', 'jpeg', 'png', 'gif', 'webp', 'bmp'}
    is_imagem = ext in imagens
    is_pdf    = ext == 'pdf'
    return render_template('documentos/ver_arquivo.html',
                           nome=nome_display, url_raw=url_raw, url_dl=url_dl,
                           is_pdf=is_pdf, is_imagem=is_imagem, ext=ext)


@documentos_bp.route('/arquivo/<subfolder>/<filename>')
@login_required
def servir_arquivo(subfolder, filename):
    pasta   = os.path.join(current_app.config['UPLOAD_FOLDER'], subfolder)
    caminho = os.path.join(pasta, filename)
    if not os.path.isfile(caminho):
        abort(404)
    mime, _ = mimetypes.guess_type(filename)
    mime = mime or 'application/octet-stream'
    nome_display = _buscar_nome_original(filename)
    return send_file(caminho, mimetype=mime, as_attachment=False,
                     download_name=nome_display, conditional=False, etag=False)


@documentos_bp.route('/download/<subfolder>/<filename>')
@login_required
def download_arquivo(subfolder, filename):
    pasta   = os.path.join(current_app.config['UPLOAD_FOLDER'], subfolder)
    caminho = os.path.join(pasta, filename)
    if not os.path.isfile(caminho):
        abort(404)
    mime, _ = mimetypes.guess_type(filename)
    mime = mime or 'application/octet-stream'
    nome_display = _buscar_nome_original(filename)
    return send_file(caminho, mimetype=mime, as_attachment=True,
                     download_name=nome_display, conditional=False, etag=False)


@documentos_bp.route('/<int:did>/excluir', methods=['POST'])
@role_required('admin', 'manutencao', 'lider', 'sgq')
def excluir(did):
    doc = query("SELECT * FROM documentos WHERE id=?", (did,), one=True)
    if doc:
        execute("UPDATE documentos SET status='obsoleto' WHERE id=?", (did,))
        log_audit('documentos', did, 'delete', usuario_id=session.get('user_id'))
        flash('Documento removido.', 'info')
    return redirect(request.referrer or url_for('equipamentos.lista'))
