"""Módulo QR Code — geração e impressão de etiquetas"""
import io
import os
import json
import base64
import subprocess
import tempfile
import urllib.request
import urllib.error
import qrcode
from flask import Blueprint, render_template, request, send_file, current_app, Response, flash, redirect, url_for
from modules.db import query, execute, now
from modules.auth import login_required, get_current_user

qr_bp = Blueprint('qr', __name__)

# Nome local da impressora Zebra instalada neste servidor
ZEBRA_PRINTER = os.environ.get("ZEBRA_PRINTER", "ZDesigner ZT230-200dpi ZPL")

# IP direto da impressora Zebra na rede (porta 9100). Opcional como fallback.
ZEBRA_IP   = os.environ.get("ZEBRA_IP", "")
ZEBRA_PORT = int(os.environ.get("ZEBRA_PORT", "9100"))

# Zebra 200dpi = 203 dpi real
# 75mm × 44mm → 600 × 352 dots
LABEL_W = 600
LABEL_H = 352


def server_url() -> str:
    return current_app.config.get('SERVER_URL', f'http://{request.host}')


def gerar_qr_png(url: str) -> bytes:
    """Gera QR Code PNG em memória e retorna bytes."""
    qr = qrcode.QRCode(
        version=1,
        error_correction=qrcode.constants.ERROR_CORRECT_M,
        box_size=6,
        border=2,
    )
    qr.add_data(url)
    qr.make(fit=True)
    img = qr.make_image(fill_color="black", back_color="white")
    buf = io.BytesIO()
    img.save(buf, format='PNG')
    return buf.getvalue()


def _eq_sql(setor_id='', fabrica='', ids_str=''):
    sql = ("SELECT e.*, s.nome as setor_nome "
           "FROM equipamentos e LEFT JOIN setores s ON s.id=e.setor_id "
           "WHERE e.status='ativo'")
    args = []
    if ids_str:
        ids = [int(i) for i in ids_str.split(',') if i.strip().isdigit()]
        ph = ','.join('?' * len(ids))
        sql += f" AND e.id IN ({ph})"
        args = ids
    else:
        if setor_id:
            sql += " AND e.setor_id=?"; args.append(setor_id)
        if fabrica:
            sql += " AND e.fabrica=?";  args.append(fabrica)
    sql += " ORDER BY e.fabrica, e.codigo"
    return sql, args


def _truncar_zpl(texto, max_chars):
    """Trunca texto para caber na etiqueta."""
    return str(texto)[:max_chars] if texto else ''


def _extrair_tag(codigo):
    """Extrai a parte antes do primeiro traço: '1-solrob-F1' → '1', '303 37-ponteadeira-F1' → '303 37'."""
    c = str(codigo)
    return c.split('-')[0].strip()


def gerar_zpl(equipamentos, base_url: str) -> bytes:
    """
    Gera ZPL para etiquetas 75×44mm (600×352 dots @ 203dpi).

    Layout:
      ┌──────────────────────────────────────────┐
      │  [  QR  ]  │  CODIGO                     │
      │  [  QR  ]  │  Nome Equipamento           │
      │  [  QR  ]  │  Setor                      │
      │  ──────────────────────────────────────  │
      │  SGM Manutencao              Fab X        │
      └──────────────────────────────────────────┘
    QR ocupa ~50% da largura (300 dots), mag 9 ≈ 260 dots
    """
    linhas = []
    for eq in equipamentos:
        url = f"{base_url}/qr/scan/{eq['id']}"
        codigo = _truncar_zpl(_extrair_tag(eq['codigo']), 14)

        x_qr  = 20
        x_txt = 310

        label = (
            f"^XA\n"
            f"^LH0,0\n"
            f"^PW{LABEL_W}\n"
            f"^LL{LABEL_H}\n"
            f"^CI28\n"
            f"^FO{x_qr},20^BQN,2,9^FDQA,{url}^FS\n"
            f"^FO{x_txt},20^A0N,48,40^FD{codigo}^FS\n"
            f"^XZ\n"
        )
        linhas.append(label)

    return ''.join(linhas).encode('utf-8')


def _imprimir_zpl(zpl_bytes: bytes) -> str:
    """
    Envia ZPL para a impressora Zebra ZT230 instalada neste servidor via win32print (RAW).
    Fallback: TCP/9100 se ZEBRA_IP configurado.
    """
    import socket as _socket
    erros = []

    # Método principal: win32print — impressora local Windows (RAW)
    try:
        import win32print
        h = win32print.OpenPrinter(ZEBRA_PRINTER)
        try:
            win32print.StartDocPrinter(h, 1, ("SGM Etiquetas", None, "RAW"))
            win32print.StartPagePrinter(h)
            win32print.WritePrinter(h, zpl_bytes)
            win32print.EndPagePrinter(h)
            win32print.EndDocPrinter(h)
        finally:
            win32print.ClosePrinter(h)
        return f'win32print ({ZEBRA_PRINTER})'
    except ImportError:
        erros.append("win32print não instalado — execute: pip install pywin32")
    except Exception as e:
        erros.append(f"win32print: {e}")

    # Fallback: TCP direto se ZEBRA_IP configurado
    if ZEBRA_IP:
        try:
            with _socket.create_connection((ZEBRA_IP, ZEBRA_PORT), timeout=5) as s:
                s.sendall(zpl_bytes)
            return f'tcp ({ZEBRA_IP}:{ZEBRA_PORT})'
        except Exception as e:
            erros.append(f"TCP {ZEBRA_IP}:{ZEBRA_PORT}: {e}")

    raise RuntimeError(" | ".join(erros))


@qr_bp.route('/equipamento/<int:eid>.png')
def qr_png(eid):
    eq = query("SELECT codigo FROM equipamentos WHERE id=?", (eid,), one=True)
    if not eq:
        return Response('Não encontrado', 404)
    url = f"{server_url()}/qr/scan/{eid}"
    return send_file(io.BytesIO(gerar_qr_png(url)), mimetype='image/png')


@qr_bp.route('/etiquetas')
@login_required
def etiquetas():
    setor_id = request.args.get('setor_id', '')
    fabrica  = request.args.get('fabrica', '')
    ids_str  = request.args.get('ids', '')

    sql, args = _eq_sql(setor_id, fabrica, ids_str)
    equipamentos = query(sql, args)
    setores = query("SELECT * FROM setores WHERE ativo=1 ORDER BY fabrica, nome")

    base = server_url()
    itens = []
    for eq in equipamentos:
        url = f"{base}/qr/scan/{eq['id']}"
        png = gerar_qr_png(url)
        qr_b64 = base64.b64encode(png).decode()
        itens.append({'eq': eq, 'qr_b64': qr_b64, 'url': url})

    return render_template('qr/etiquetas.html',
                           itens=itens, setores=setores,
                           setor_id=setor_id, fabrica=fabrica)


@qr_bp.route('/etiquetas/zpl')
@login_required
def etiquetas_zpl():
    """Download do arquivo ZPL para impressão na Zebra."""
    setor_id = request.args.get('setor_id', '')
    fabrica  = request.args.get('fabrica', '')
    ids_str  = request.args.get('ids', '')

    sql, args = _eq_sql(setor_id, fabrica, ids_str)
    equipamentos = query(sql, args)

    if not equipamentos:
        flash('Nenhum equipamento encontrado para gerar etiquetas.', 'warning')
        return redirect(url_for('qr.etiquetas', setor_id=setor_id, fabrica=fabrica))

    global_row = query("SELECT layout_json FROM qr_layout_global WHERE id=1", one=True)
    if global_row:
        try:
            zpl_bytes = gerar_zpl_layout(equipamentos, server_url(), json.loads(global_row['layout_json']))
        except Exception:
            zpl_bytes = gerar_zpl(equipamentos, server_url())
    else:
        zpl_bytes = gerar_zpl(equipamentos, server_url())

    return send_file(
        io.BytesIO(zpl_bytes),
        mimetype='application/octet-stream',
        as_attachment=True,
        download_name='etiquetas_zebra.zpl'
    )


@qr_bp.route('/etiquetas/imprimir', methods=['POST'])
@login_required
def etiquetas_imprimir():
    """Envia ZPL direto à impressora Zebra. Aceita layout customizado do designer."""
    setor_id   = request.form.get('setor_id', '')
    fabrica    = request.form.get('fabrica', '')
    ids_str    = request.form.get('ids', '')
    layout_raw = request.form.get('layout', '')

    sql, args = _eq_sql(setor_id, fabrica, ids_str)
    equipamentos = query(sql, args)

    if not equipamentos:
        flash('Nenhum equipamento selecionado.', 'warning')
        return redirect(url_for('qr.etiquetas'))

    if layout_raw:
        try:
            layout = json.loads(layout_raw)
            zpl_bytes = gerar_zpl_layout(equipamentos, server_url(), layout)
        except Exception:
            zpl_bytes = gerar_zpl(equipamentos, server_url())
    else:
        global_row = query("SELECT layout_json FROM qr_layout_global WHERE id=1", one=True)
        if global_row:
            try:
                zpl_bytes = gerar_zpl_layout(equipamentos, server_url(), json.loads(global_row['layout_json']))
            except Exception:
                zpl_bytes = gerar_zpl(equipamentos, server_url())
        else:
            zpl_bytes = gerar_zpl(equipamentos, server_url())

    try:
        metodo = _imprimir_zpl(zpl_bytes)
        flash(
            f'{len(equipamentos)} etiqueta(s) enviada(s) para impressão — '
            f'aguarde alguns segundos para a Zebra imprimir. ({metodo})',
            'success'
        )
    except Exception as e:
        flash(f'Falha ao enviar para impressão: {e}', 'danger')

    # Voltar para o designer se veio de lá
    if layout_raw and ids_str:
        ids = [i for i in ids_str.split(',') if i.strip().isdigit()]
        if len(ids) == 1:
            return redirect(url_for('qr.designer', eid=int(ids[0])))
    return redirect(url_for('qr.etiquetas', setor_id=setor_id, fabrica=fabrica))


@qr_bp.route('/diagnostico-impressora')
@login_required
def diagnostico_impressora():
    """Verifica disponibilidade da impressora Zebra via win32print e retorna JSON."""
    import json as _json
    import socket as _socket

    resultado = {
        'impressora': ZEBRA_PRINTER,
        'win32print_disponivel': False,
        'impressora_encontrada': False,
        'ok': False,
        'zebra_ip': ZEBRA_IP or None,
        'zebra_tcp_ok': False,
    }

    try:
        import win32print
        resultado['win32print_disponivel'] = True
        impressoras = [p[2] for p in win32print.EnumPrinters(
            win32print.PRINTER_ENUM_LOCAL | win32print.PRINTER_ENUM_CONNECTIONS
        )]
        resultado['impressoras_disponiveis'] = impressoras
        resultado['impressora_encontrada'] = ZEBRA_PRINTER in impressoras
        resultado['ok'] = resultado['impressora_encontrada']
    except ImportError:
        resultado['erro'] = 'pywin32 não instalado — execute instalar_pywin32.bat no servidor'
    except Exception as e:
        resultado['erro'] = str(e)

    if ZEBRA_IP:
        try:
            with _socket.create_connection((ZEBRA_IP, ZEBRA_PORT), timeout=3):
                resultado['zebra_tcp_ok'] = True
        except Exception as e:
            resultado['zebra_tcp_erro'] = str(e)

    from flask import Response
    return Response(_json.dumps(resultado, ensure_ascii=False, indent=2),
                    content_type='application/json; charset=utf-8')


def _img_para_grf(img) -> str:
    """Converte imagem PIL monocromática (600×352) para hex GRF ZPL."""
    import math
    w, h = img.size
    bpr = math.ceil(w / 8)
    rows = []
    for row_y in range(h):
        b_row = ''
        for bi in range(bpr):
            byte = 0
            for bit in range(8):
                px = bi * 8 + bit
                if px < w:
                    luma = img.getpixel((px, row_y))
                    if luma < 128:
                        byte |= (0x80 >> bit)
            b_row += format(byte, '02X')
        rows.append(b_row)
    total = bpr * h
    hex_data = ''.join(rows)
    return f"^XA^LH0,0^PW{w}^LL{h}^FO0,0^GFA,{total},{total},{bpr},{hex_data}^FS^XZ\n"


def _quebrar_texto(texto: str, fonte, largura_max: int) -> list[str]:
    """Quebra texto em linhas que cabem dentro de largura_max pixels."""
    from PIL import ImageDraw
    palavras = texto.split()
    linhas, linha_atual = [], ''
    tmp_img = __import__('PIL').Image.new('L', (1, 1))
    tmp_draw = ImageDraw.Draw(tmp_img)
    for palavra in palavras:
        candidata = (linha_atual + ' ' + palavra).strip()
        try:
            larg = tmp_draw.textlength(candidata, font=fonte)
        except AttributeError:
            larg = tmp_draw.textsize(candidata, font=fonte)[0]
        if larg <= largura_max:
            linha_atual = candidata
        else:
            if linha_atual:
                linhas.append(linha_atual)
            linha_atual = palavra
    if linha_atual:
        linhas.append(linha_atual)
    return linhas or ['']


def _carregar_fonte(tamanho: int):
    """Carrega fonte TrueType ou fallback para fonte padrão do Pillow."""
    from PIL import ImageFont
    fontes = [
        "C:/Windows/Fonts/arialbd.ttf",
        "C:/Windows/Fonts/arial.ttf",
        "C:/Windows/Fonts/DejaVuSans-Bold.ttf",
        "C:/Windows/Fonts/DejaVuSans.ttf",
    ]
    for caminho in fontes:
        if os.path.exists(caminho):
            try:
                return ImageFont.truetype(caminho, tamanho)
            except Exception:
                continue
    return ImageFont.load_default()


def gerar_bitmap_label(eq: dict, base_url: str, layout: dict) -> str:
    """
    Renderiza a etiqueta como bitmap 600×352 usando Pillow e retorna ZPL GRF.
    Usa o mesmo layout do designer (stage 708×416 → label 600×352).
    """
    from PIL import Image, ImageDraw
    sX = LABEL_W / 708
    sY = LABEL_H / 416

    img = Image.new('L', (LABEL_W, LABEL_H), 255)
    draw = ImageDraw.Draw(img)

    url = f"{base_url}/qr/scan/{eq['id']}"

    # QR Code
    cfg = layout.get('qr', {})
    if cfg.get('vis', True):
        x = max(15, round(cfg.get('x', 10) * sX))
        y = round(cfg.get('y', 10) * sY)
        w = max(60, round(cfg.get('w', 200) * sX))
        qr = qrcode.QRCode(error_correction=qrcode.constants.ERROR_CORRECT_M, border=1)
        qr.add_data(url)
        qr.make(fit=True)
        qr_img = qr.make_image(fill_color='black', back_color='white').convert('L')
        qr_img = qr_img.resize((w, w), Image.NEAREST)
        img.paste(qr_img, (x, y))

    # Logo
    cfg = layout.get('logo', {})
    if cfg.get('vis', True):
        try:
            logo_path = os.path.join(current_app.static_folder, 'img', 'logo_screw.png')
            from PIL import Image as _Img
            logo = _Img.open(logo_path).convert('RGBA')
            bg = _Img.new('L', logo.size, 255)
            bg.paste(logo.convert('L'), mask=logo.split()[3])
            lx = round(cfg.get('x', 10) * sX)
            ly = round(cfg.get('y', 330) * sY)
            lw = max(1, round(cfg.get('w', 130) * sX))
            lh = max(1, round(cfg.get('h', 70) * sY))
            bg = bg.resize((lw, lh), Image.LANCZOS)
            img.paste(bg, (lx, ly))
        except Exception:
            pass

    # Código — único texto renderizado
    textos = [
        ('codigo', _extrair_tag(eq['codigo']).upper(), 220, 10, 38),
    ]
    for key, texto, dx, dy, dfs in textos:
        cfg = layout.get(key, {})
        if not cfg.get('vis', True):
            continue
        x  = round(cfg.get('x', dx) * sX)
        y  = round(cfg.get('y', dy) * sY)
        w  = round(cfg.get('w', 460) * sX)
        h  = round(cfg.get('h', 56)  * sY)
        fs = max(8, round(cfg.get('fsize', dfs) * sX))
        fonte = _carregar_fonte(fs)
        clip_img = Image.new('L', (w, h), 255)
        clip_draw = ImageDraw.Draw(clip_img)
        clip_draw.text((0, 0), texto, font=fonte, fill=0)
        img.paste(clip_img, (x, y))

    return _img_para_grf(img)


def gerar_zpl_layout(equipamentos, base_url: str, layout: dict) -> bytes:
    """Gera ZPL bitmap via Pillow para cada equipamento — WYSIWYG com o designer."""
    partes = []
    for eq in equipamentos:
        partes.append(gerar_bitmap_label(eq, base_url, layout))
    return ''.join(partes).encode('utf-8')


@qr_bp.route('/imprimir-bitmap', methods=['POST'])
@login_required
def imprimir_bitmap():
    """Recebe ZPL pronto (gerado pelo canvas do designer) e envia à impressora."""
    from flask import jsonify
    zpl_bytes = request.get_data()
    if not zpl_bytes:
        return jsonify({'ok': False, 'erro': 'Sem dados ZPL'}), 400
    try:
        _imprimir_zpl(zpl_bytes)
        return jsonify({'ok': True})
    except Exception as e:
        return jsonify({'ok': False, 'erro': str(e)}), 500


@qr_bp.route('/designer/<int:eid>')
@login_required
def designer(eid):
    """Designer visual de etiqueta para um equipamento específico."""
    eq = query("""
        SELECT e.*, s.nome as setor_nome
        FROM equipamentos e LEFT JOIN setores s ON s.id=e.setor_id
        WHERE e.id=?
    """, (eid,), one=True)
    if not eq:
        flash('Equipamento não encontrado.', 'danger')
        return redirect(url_for('qr.etiquetas'))

    url = f"{server_url()}/qr/scan/{eid}"
    qr_b64 = base64.b64encode(gerar_qr_png(url)).decode()
    return render_template('qr/designer.html', eq=eq, qr_b64=qr_b64)


@qr_bp.route('/layout-global', methods=['GET'])
@login_required
def get_layout_global():
    from flask import jsonify
    row = query("SELECT layout_json FROM qr_layout_global WHERE id=1", one=True)
    if row:
        return jsonify({'ok': True, 'layout': json.loads(row['layout_json'])})
    return jsonify({'ok': True, 'layout': None})


@qr_bp.route('/layout-global', methods=['POST'])
@login_required
def save_layout_global():
    from flask import jsonify, session
    layout_raw = request.get_data(as_text=True)
    try:
        layout = json.loads(layout_raw)
        layout_str = json.dumps(layout)
    except Exception:
        return jsonify({'ok': False, 'erro': 'JSON inválido'}), 400
    usuario_id = session.get('user_id')
    existing = query("SELECT id FROM qr_layout_global WHERE id=1", one=True)
    if existing:
        execute(
            "UPDATE qr_layout_global SET layout_json=?, atualizado_em=?, atualizado_por=? WHERE id=1",
            (layout_str, now(), usuario_id)
        )
    else:
        execute(
            "INSERT INTO qr_layout_global (id, layout_json, atualizado_em, atualizado_por) VALUES (1,?,?,?)",
            (layout_str, now(), usuario_id)
        )
    return jsonify({'ok': True})


@qr_bp.route('/scan/<int:eid>', methods=['GET', 'POST'])
def scan(eid):
    """Tela de ações exibida ao escanear o QR Code — login inline sem portal SSO."""
    from flask import session as _sess
    from werkzeug.security import check_password_hash
    from modules.central_users import central_login

    erro_login = None

    # Login inline via POST (tablet não consegue resolver hostname 'sistema')
    if request.method == 'POST' and 'username' in request.form:
        username = request.form.get('username', '').strip()
        senha    = request.form.get('senha', '')
        user_row = query("SELECT * FROM usuarios WHERE username=? AND ativo=1", (username,), one=True)
        autenticado = None
        if user_row and check_password_hash(user_row['senha_hash'], senha):
            autenticado = user_row
        if not autenticado:
            central = central_login(username, senha)
            if central:
                autenticado = central
        if autenticado:
            _sess['user_id']    = autenticado['id']
            _sess['user_nome']  = autenticado['nome']
            _sess['user_papel'] = autenticado['papel']
        else:
            erro_login = 'Usuário ou senha inválidos.'

    # Se não está logado, mostra formulário de login na própria página do scan
    user = get_current_user()
    if not user:
        return render_template('qr/scan_login.html', eid=eid, erro=erro_login)

    eq = query("""
        SELECT e.*, s.nome as setor_nome
        FROM equipamentos e
        LEFT JOIN setores s ON s.id = e.setor_id
        WHERE e.id = ?
    """, (eid,), one=True)
    if not eq:
        return render_template('qr/scan_login.html', eid=eid,
                               erro='Equipamento não encontrado.')

    planos = query("""
        SELECT id, nome, tipo_gatilho, intervalo_dias, intervalo_horas
        FROM planos_preventivos
        WHERE equipamento_id = ? AND ativo = 1
        ORDER BY intervalo_dias, nome
    """, (eid,))

    os_abertas = query("""
        SELECT COUNT(*) as n FROM ordens_servico
        WHERE equipamento_id = ? AND status NOT IN ('validada','cancelada')
    """, (eid,), one=True)

    return render_template('qr/scan.html', eq=eq, planos=planos,
                           os_abertas=os_abertas['n'], user=user)
