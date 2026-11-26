"""Aplicação principal Flask — Gestão de Manutenção Industrial"""
import os
import sys
import logging
import subprocess
import traceback
import threading
from datetime import datetime, time as dtime
from urllib.parse import quote
from flask import Flask, g, jsonify, redirect, request, session, url_for
from modules.db import init_db, seed_admin, close_db, execute, now, query
from modules.auth import auth_bp, login_required
from modules.central_users import (
    AUTH_COOKIE_NAME,
    central_logout_token,
    central_session_login,
    sync_central_users,
)

SISTEMA_PORTAL_URL = os.environ.get("SISTEMA_PORTAL_URL", "http://192.168.0.247:9000").rstrip("/")
MANUTENCAO_PUBLIC_URL = os.environ.get("MANUTENCAO_PUBLIC_URL", "http://192.168.0.247:8508").rstrip("/")

def _portal_permission_for_path(path):
    clean = str(path or '').strip('/').lower()
    if clean.startswith('notificacoes'): return 'manutencao_acesso'
    if clean == 'os/nova': return 'manutencao_criar_chamado'
    if clean == 'os/concluir': return 'manutencao_concluir_chamados'
    if clean == 'os' and request.args.get('view') == 'historico': return 'manutencao_historico_chamados'
    if clean.startswith('os/acompanhamento'): return 'manutencao_acompanhamento'
    if clean.startswith('os'): return 'manutencao_chamados'
    if clean.startswith('dashboard'): return 'manutencao_dashboard'
    if clean == 'equipamentos/controle-identificacao': return 'manutencao_identificacao'
    if clean.startswith('equipamentos'): return 'manutencao_equipamentos'
    if clean.startswith('horimetro'): return 'manutencao_horimetro'
    if clean.startswith('vazao-gas'): return 'manutencao_vazao_gas'
    if clean.startswith('planta'): return 'manutencao_planta'
    if clean.startswith('qr'): return 'manutencao_qr_code'
    if clean.startswith('pecas'): return 'manutencao_pecas'
    if clean.startswith('preventiva/lista-mestra'): return 'manutencao_lista_mestra'
    if clean.startswith('preventiva/alertas-externos'): return 'manutencao_externas'
    if clean.startswith('preventiva/vencer'): return 'manutencao_preventivas_vencer'
    if clean.startswith('preventiva/relatorio-execucoes'): return 'manutencao_relatorio_execucoes'
    if clean.startswith('preventiva/execucoes') or clean.startswith('preventiva/execucao/'): return 'manutencao_execucoes'
    if clean.startswith('preventiva'): return 'manutencao_planos'
    if clean.startswith('rauber'): return 'manutencao_rauber'
    if clean.startswith('lubrificacao'): return 'manutencao_lubrificacao'
    if clean.startswith('treinamento/matriz'): return 'manutencao_matriz'
    if clean.startswith('treinamento'): return 'manutencao_pdca'
    if clean.startswith('lider/relatorio-executor'): return 'manutencao_relatorio_mes'
    if clean.startswith('lider/relatorio/projecao'): return 'manutencao_projecao'
    if clean == 'lider': return 'manutencao_painel_lider'
    if clean.startswith('lider/inicio'): return 'manutencao_inicio'
    if clean.startswith('colaboradores/sync-cigam'): return 'manutencao_sync_cigam'
    if clean.startswith('colaboradores/setores'): return 'manutencao_setores'
    if clean.startswith('colaboradores'): return 'manutencao_colaboradores'
    if clean.startswith('usuarios'): return 'manutencao_usuarios'
    if clean.startswith('postergacao'): return 'manutencao_postergacoes'
    return 'manutencao_inicio'

def create_app():
    app = Flask(__name__)
    app.secret_key = os.environ.get('SECRET_KEY', 'manutencao-sgq-2024-secret-key-change-in-prod')

    # Mantém os tracebacks disponíveis mesmo quando o serviço roda oculto.
    error_log = logging.FileHandler(os.path.join(app.root_path, 'runtime-errors.log'), encoding='utf-8')
    error_log.setLevel(logging.ERROR)
    error_log.setFormatter(logging.Formatter('%(asctime)s %(levelname)s %(message)s'))
    app.logger.addHandler(error_log)
    app.logger.setLevel(logging.INFO)

    @app.errorhandler(Exception)
    def _registrar_erro_nao_tratado(exc):
        from werkzeug.exceptions import HTTPException
        if isinstance(exc, HTTPException) and exc.code != 500:
            return exc
        with open(os.path.join(app.root_path, 'runtime-errors.log'), 'a', encoding='utf-8') as arquivo:
            arquivo.write(f"\n{datetime.now().isoformat()} {request.method} {request.path}\n")
            arquivo.write(traceback.format_exc())
            original = getattr(exc, 'original_exception', None)
            if original is not None:
                arquivo.write(f"Original: {original!r}\n")
        return ('Erro interno no servidor.', 500)

    # Configurações de upload
    app.config['UPLOAD_FOLDER'] = os.path.join(app.root_path, 'static', 'uploads')
    app.config['PLANTAS_FOLDER'] = os.path.join(app.root_path, 'static', 'plantas')
    app.config['MAX_CONTENT_LENGTH'] = 32 * 1024 * 1024  # 32 MB
    app.config['TEMPLATES_AUTO_RELOAD'] = False
    app.config['SEND_FILE_MAX_AGE_DEFAULT'] = 86400
    # URL base acessível pela rede interna (usada nos QR Codes)
    app.config['SERVER_URL'] = os.environ.get('SERVER_URL', MANUTENCAO_PUBLIC_URL)

    @app.after_request
    def _cache_static_assets(response):
        # CSS, JavaScript, fontes e imagens são versionados pelo deploy; o
        # navegador pode reutilizá-los sem baixá-los em toda navegação.
        if request.endpoint == 'static' and response.status_code == 200:
            response.headers['Cache-Control'] = 'public, max-age=86400'
        return response

    # Registrar Blueprints
    app.register_blueprint(auth_bp)

    from modules.colaboradores.routes import colaboradores_bp
    app.register_blueprint(colaboradores_bp, url_prefix='/colaboradores')

    from modules.equipamentos.routes import equipamentos_bp
    app.register_blueprint(equipamentos_bp, url_prefix='/equipamentos')
    from modules.conserto_externo.routes import conserto_externo_bp
    app.register_blueprint(conserto_externo_bp, url_prefix='/equipamentos/conserto-externo')

    from modules.qr.routes import qr_bp
    app.register_blueprint(qr_bp, url_prefix='/qr')

    from modules.planta.routes import planta_bp
    app.register_blueprint(planta_bp, url_prefix='/planta')

    from modules.documentos.routes import documentos_bp
    app.register_blueprint(documentos_bp, url_prefix='/documentos')

    from modules.os.routes import os_bp
    from modules.os.acompanhamento import register as _reg_acomp
    _reg_acomp(os_bp)
    app.register_blueprint(os_bp, url_prefix='/os')

    from modules.horimetro.routes import horimetro_bp
    app.register_blueprint(horimetro_bp, url_prefix='/horimetro')

    from modules.preventiva.routes import preventiva_bp
    from modules.preventiva.importar import register as _reg_prev_import
    from modules.preventiva.revisoes import register as _reg_prev_revisoes
    _reg_prev_import(preventiva_bp)
    _reg_prev_revisoes(preventiva_bp)
    app.register_blueprint(preventiva_bp, url_prefix='/preventiva')

    from modules.lider.routes import lider_bp
    app.register_blueprint(lider_bp, url_prefix='/lider')

    from modules.dashboard.routes import dashboard_bp
    app.register_blueprint(dashboard_bp, url_prefix='/dashboard')

    from modules.postergacao.routes import postergacao_bp
    app.register_blueprint(postergacao_bp, url_prefix='/postergacao')

    from modules.pecas.routes import pecas_bp
    app.register_blueprint(pecas_bp, url_prefix='/pecas')

    from modules.vazao_gas.routes import vazao_gas_bp
    app.register_blueprint(vazao_gas_bp, url_prefix='/vazao-gas')

    from modules.treinamento.routes import treinamento_bp
    app.register_blueprint(treinamento_bp, url_prefix='/treinamento')

    from modules.rauber.routes import rauber_bp
    app.register_blueprint(rauber_bp, url_prefix='/rauber')

    from modules.lubrificacao.routes import lubrificacao_bp
    app.register_blueprint(lubrificacao_bp, url_prefix='/lubrificacao')

    # Registrar fechamento do banco ao final de cada request
    app.teardown_appcontext(close_db)

    # Inicializar banco e seed. Em produção local, o banco já existe; o modo
    # rápido evita travar a subida em migrações quando há outro processo usando o SQLite.
    fast_start = os.environ.get('MANUTENCAO_FAST_START') == '1'
    if not fast_start:
        with app.app_context():
            init_db()
            seed_admin()
            sync_central_users()
        _start_background_schedulers(app)
    else:
        _start_sql_scheduler_only(app)

    def _maintenance_login_session(user):
        session.clear()
        session['user_id'] = user['id']
        session['user_nome'] = user['nome']
        session['user_papel'] = user['papel']
        session['portal_permissions'] = list(user.get('_portal_permissions') or [])
        session['portal_admin'] = bool(user.get('_portal_admin'))
        # auth.load_user runs before this app-level hook and may have cached
        # ``None`` in ``g.current_user``. Keep the current request in sync so
        # login_required does not discard the newly created central session.
        g.current_user = user

    def _central_token_from_request():
        return (
            request.cookies.get(AUTH_COOKIE_NAME)
            or request.cookies.get("saimon_auth")
            or request.headers.get("X-Auth-Token")
            or request.args.get("auth_token")
            or ""
        )

    @app.before_request
    def _central_session_autologin():
        if request.endpoint in ('static',):
            return None
        token = _central_token_from_request()
        # Sessão já aberta com o mesmo login do portal: nada a fazer. Se o portal
        # está logado com outro usuário, troca a sessão para ele.
        if session.get('user_id') and (not token or token == session.get('central_token')):
            return None
        if not token:
            return None
        user = central_session_login(token)
        if not user:
            return None
        if session.get('user_id') == user['id']:
            session['central_token'] = token
            return None
        _maintenance_login_session(user)
        session['central_token'] = token
        if request.endpoint == 'auth.login':
            return redirect(url_for('dashboard.index'))
        return None

    @app.before_request
    def _enforce_portal_content_permission():
        if request.endpoint in ('static', 'auth.login', 'auth.logout'):
            return None
        if session.get('user_papel') == 'operador':
            clean_path = str(request.path or '').strip('/').lower()
            if request.method not in ('GET', 'HEAD', 'OPTIONS') and clean_path != 'os/nova':
                return ('Operador da Manutenção possui acesso somente para leitura.', 403)
            if clean_path not in ('', 'os/nova') and not clean_path.startswith('os/acompanhamento') and not clean_path.startswith('preventiva/lista-mestra'):
                return ('Operador da Manutenção pode apenas criar chamados, Lista Mestra e Acompanhamento.', 403)
            return None
        if 'portal_permissions' not in session:
            return None
        if session.get('portal_admin'):
            return None
        permissions = set(session.get('portal_permissions') or [])
        granular = {key for key in permissions if key.startswith('manutencao_') and key != 'manutencao_acesso'}
        if not granular:
            return None
        clean_path = str(request.path or '').strip('/').lower()
        if clean_path.startswith('preventiva/lista-mestra/') and not permissions.intersection({'manutencao_equipamentos', 'manutencao_planos'}):
            return ('Usuário com acesso somente para consulta da Lista Mestra.', 403)
        required = _portal_permission_for_path(request.path)
        if required in permissions:
            return None
        if required == 'manutencao_chamados' and permissions.intersection({'manutencao_criar_chamado', 'manutencao_historico_chamados'}):
            return None
        return ('Usuário sem permissão para este conteúdo da Manutenção.', 403)

    @app.route('/')
    @login_required
    def index():
        if session.get('user_papel') == 'operador':
            return redirect(url_for('os.nova'))
        return redirect(url_for('lider.inicio'))

    def _notification_is_team():
        permissions = set(session.get('portal_permissions') or [])
        if session.get('portal_admin'):
            return True
        if permissions.intersection({'manutencao_chamados', 'manutencao_concluir_chamados', 'manutencao_dashboard', 'manutencao_planos'}):
            return True
        return 'portal_permissions' not in session and session.get('user_papel') in ('admin', 'manutencao', 'sgq')

    def _notification_preferences():
        user_id = int(session['user_id'])
        pref = query('SELECT * FROM notificacao_preferencias WHERE usuario_id=?', (user_id,), one=True)
        if not pref:
            is_team = _notification_is_team()
            execute(
                '''INSERT INTO notificacao_preferencias
                   (usuario_id, novos_chamados, alteracoes_meus_chamados, criado_em)
                   VALUES (?,?,?,?)''',
                (user_id, 1 if is_team else 0, 0 if is_team else 1, now())
            )
            pref = query('SELECT * FROM notificacao_preferencias WHERE usuario_id=?', (user_id,), one=True)
        return pref

    @app.get('/notificacoes/api')
    @login_required
    def notificacoes_api():
        user_id = int(session['user_id'])
        pref = _notification_preferences()
        events = []
        if pref['novos_chamados']:
            rows = query(
                '''SELECT o.id os_id, o.numero, o.descricao, o.status, o.tipo, o.criado_em,
                          e.codigo mf, e.nome equipamento,
                          ('os_nova:' || o.id) evento_chave,
                          nl.lido_em
                     FROM ordens_servico o
                     JOIN equipamentos e ON e.id=o.equipamento_id
                     LEFT JOIN notificacao_leituras nl
                       ON nl.usuario_id=? AND nl.evento_chave=('os_nova:' || o.id)
                    WHERE o.criado_em>=? AND COALESCE(o.is_historico,0)=0
                    ORDER BY o.criado_em DESC LIMIT 40''',
                (user_id, pref['criado_em'])
            )
            for row in rows:
                events.append({
                    'key': row['evento_chave'], 'os_id': row['os_id'], 'numero': row['numero'],
                    'title': f"Nova O.S. {row['numero']}",
                    'message': f"{row['mf']} — {row['equipamento']}: {row['descricao']}",
                    'created_at': row['criado_em'], 'read': bool(row['lido_em']),
                    'url': f"/os/{row['os_id']}",
                    'sound': True
                })
        if pref['alteracoes_meus_chamados']:
            rows = query(
                '''SELECT h.id historico_id, h.os_id, h.status_anterior, h.status_novo,
                          h.observacao, h.criado_em, o.numero,
                          ('os_status:' || h.id) evento_chave,
                          nl.lido_em
                     FROM os_historico h
                     JOIN ordens_servico o ON o.id=h.os_id
                     LEFT JOIN notificacao_leituras nl
                       ON nl.usuario_id=? AND nl.evento_chave=('os_status:' || h.id)
                    WHERE o.criado_por=? AND h.status_anterior IS NOT NULL AND h.criado_em>=?
                    ORDER BY h.criado_em DESC LIMIT 40''',
                (user_id, user_id, pref['criado_em'])
            )
            labels = {'aberta':'Aberta', 'em_andamento':'Em andamento', 'executada':'Executada', 'validada':'Concluída', 'reprovada':'Reprovada', 'cancelada':'Cancelada'}
            for row in rows:
                status_label = labels.get(row['status_novo'], str(row['status_novo'] or '').replace('_', ' ').title())
                events.append({
                    'key': row['evento_chave'], 'os_id': row['os_id'], 'numero': row['numero'],
                    'title': f"O.S. {row['numero']} atualizada",
                    'message': f"Nova situação: {status_label}" + (f" — {row['observacao']}" if row['observacao'] else ''),
                    'created_at': row['criado_em'], 'read': bool(row['lido_em']),
                    'url': f"/os/{row['os_id']}", 'sound': True
                })
        events.sort(key=lambda item: item['created_at'] or '', reverse=True)
        events = events[:40]
        return jsonify({'ok': True, 'unread': sum(1 for item in events if not item['read']), 'items': events,
                        'preferences': {'novos_chamados': bool(pref['novos_chamados']), 'alteracoes_meus_chamados': bool(pref['alteracoes_meus_chamados'])},
                        'team_profile': _notification_is_team()})

    @app.post('/notificacoes/ler')
    @login_required
    def notificacoes_ler():
        user_id = int(session['user_id'])
        payload = request.get_json(silent=True) or {}
        keys = payload.get('keys') or []
        for key in keys[:100]:
            execute('INSERT OR REPLACE INTO notificacao_leituras (usuario_id,evento_chave,lido_em) VALUES (?,?,?)',
                    (user_id, str(key)[:120], now()))
        return jsonify({'ok': True})

    @app.post('/notificacoes/preferencias')
    @login_required
    def notificacoes_preferencias():
        user_id = int(session['user_id'])
        _notification_preferences()
        payload = request.get_json(silent=True) or {}
        novos = 1 if payload.get('novos_chamados') else 0
        alteracoes = 1 if payload.get('alteracoes_meus_chamados') else 0
        execute('''UPDATE notificacao_preferencias SET novos_chamados=?, alteracoes_meus_chamados=?, atualizado_em=? WHERE usuario_id=?''',
                (novos, alteracoes, now(), user_id))
        return jsonify({'ok': True})

    @app.route('/logout-central')
    def logout_central():
        token = _central_token_from_request()
        if token:
            central_logout_token(token)
        session.clear()
        resp = redirect(SISTEMA_PORTAL_URL + "/")
        resp.delete_cookie(AUTH_COOKIE_NAME)
        resp.delete_cookie("saimon_auth")
        return resp

    @app.route('/central-login')
    def central_login_redirect():
        return redirect(f"{SISTEMA_PORTAL_URL}/?redirect={quote(MANUTENCAO_PUBLIC_URL + '/', safe='')}")

    @app.context_processor
    def inject_portal_url():
        return {'sistema_portal_url': SISTEMA_PORTAL_URL}

    @app.template_filter('cod_curto')
    def cod_curto(value):
        """9-LAS-F1 → 9  |  302 19 → 302 19  |  COMP-01 → COMP-01"""
        import re
        s = str(value or '')
        m = re.match(r'^(\d+)-', s)
        return m.group(1) if m else s

    @app.template_filter('br_date')
    def br_date(value):
        """Converte YYYY-MM-DD para dd/mm/aaaa"""
        if not value:
            return ''
        try:
            from datetime import datetime
            if isinstance(value, str) and len(value) >= 10:
                dt = datetime.strptime(value[:10], '%Y-%m-%d')
                return dt.strftime('%d/%m/%Y')
        except Exception:
            pass
        return value

    @app.template_filter('br_datetime')
    def br_datetime(value):
        """Converte ISO datetime para dd/mm/aaaa HH:MM"""
        if not value:
            return ''
        try:
            from datetime import datetime
            if isinstance(value, str):
                for fmt in ('%Y-%m-%d %H:%M:%S', '%Y-%m-%dT%H:%M:%S', '%Y-%m-%d %H:%M'):
                    try:
                        dt = datetime.strptime(value[:19], fmt)
                        return dt.strftime('%d/%m/%Y %H:%M')
                    except ValueError:
                        continue
        except Exception:
            pass
        return value

    @app.template_filter('br_money')
    def br_money(value):
        """Formata valores monetários no padrão brasileiro: R$ 1.234,56."""
        try:
            number = float(value or 0)
        except (TypeError, ValueError):
            number = 0.0
        formatted = f"{number:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
        return f"R$ {formatted}"

    @app.template_filter('br_number')
    def br_number(value):
        """Formata número decimal no padrão brasileiro: 1.234,56."""
        try:
            number = float(value or 0)
        except (TypeError, ValueError):
            number = 0.0
        return f"{number:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")

    return app


# ── Agendador diário de horímetros dos robôs ─────────────────────────────────

def _horimetro_scheduler():
    """
    Thread daemon que executa a sync de horímetros dos robôs uma vez por dia
    às 06:00 (horário do servidor). Tolerante a falhas — nunca derruba o Flask.
    """
    log = logging.getLogger('horimetro_scheduler')
    HORA_EXEC = dtime(6, 0)   # 06:00

    # Adiciona o diretório do app ao path para importar o script de sync
    app_dir = os.path.dirname(os.path.abspath(__file__))
    if app_dir not in sys.path:
        sys.path.insert(0, app_dir)

    while True:
        agora = datetime.now()
        # Calcular segundos até o próximo disparo às 06:00
        proximo = agora.replace(hour=HORA_EXEC.hour, minute=HORA_EXEC.minute,
                                second=0, microsecond=0)
        if agora >= proximo:
            from datetime import timedelta
            proximo += timedelta(days=1)
        espera = (proximo - agora).total_seconds()
        log.info(f'Próxima sync de horímetros agendada para {proximo.strftime("%d/%m/%Y %H:%M")} ({espera/3600:.1f}h)')
        threading.Event().wait(espera)

        # Executar a sync
        try:
            from sync_horimetros_robo import sync_horimetros
            res = sync_horimetros()
            log.info(
                f'Sync automática concluída — inseridos={res["inseridos"]}, '
                f'ignorados={res["ignorados"]}, erros={res["erros"]}'
            )
        except Exception as exc:
            log.error(f'Erro na sync automática de horímetros: {exc}')


def start_horimetro_scheduler():
    """Inicia o agendador em thread daemon (não bloqueia o Flask)."""
    t = threading.Thread(target=_horimetro_scheduler, name='horimetro-scheduler', daemon=True)
    t.start()

# Iniciar o agendador ao importar o módulo (quando o Waitress/Gunicorn sobe o app)
_almox_estoque_scheduler_started = False
_background_schedulers_started = False
_planilha_scheduler_started = False


def start_almox_estoque_scheduler(app, interval_seconds=60):
    """Sincroniza automaticamente o estoque do almoxarifado com a manutencao."""
    global _almox_estoque_scheduler_started
    if _almox_estoque_scheduler_started:
        return
    _almox_estoque_scheduler_started = True

    def _worker():
        threading.Event().wait(10)
        while True:
            try:
                with app.app_context():
                    from modules.preventiva.routes import _sincronizar_estoque_apps_script
                    resultado = _sincronizar_estoque_apps_script()
                if resultado.get('ok'):
                    app.logger.info(
                        'Sync automatica estoque almox concluida: '
                        f'itens={resultado.get("total", 0)} origem={resultado.get("origem", "")}'
                    )
                else:
                    app.logger.warning(
                        'Sync automatica estoque almox nao executada: '
                        f'{resultado.get("motivo", "motivo_desconhecido")}'
                    )
            except Exception as exc:
                app.logger.error(f'Erro na sync automatica estoque almox: {exc}')
            threading.Event().wait(interval_seconds)

    t = threading.Thread(target=_worker, name='almox-estoque-scheduler', daemon=True)
    t.start()


def start_planilha_chamados_scheduler(app):
    """Retoma automaticamente exportacoes pendentes da planilha de chamados."""
    global _planilha_scheduler_started
    if _planilha_scheduler_started:
        return
    _planilha_scheduler_started = True
    base = os.path.dirname(__file__)
    planilha_script = os.path.join(base, 'scripts', 'export_backup_vivo.py')
    planilha_dir = os.path.join(base, 'backups_planilhas')
    planilha_pending = os.path.join(planilha_dir, '.planilha_chamados.pending')
    planilha_lock = os.path.join(planilha_dir, '.planilha_chamados.lock')
    os.makedirs(planilha_dir, exist_ok=True)
    open(planilha_pending, 'a', encoding='utf-8').close()

    def _planilha_worker():
        while True:
            if os.path.exists(planilha_pending) and not os.path.exists(planilha_lock):
                try:
                    subprocess.Popen(
                        [sys.executable, planilha_script], cwd=base,
                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                        creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
                    )
                except Exception as exc:
                    app.logger.error(f'Erro ao iniciar atualizacao da Planilha_Chamados: {exc}')
            threading.Event().wait(60)

    threading.Thread(
        target=_planilha_worker, name='planilha-chamados-scheduler', daemon=True
    ).start()


def _start_background_schedulers(app):
    """Inicia rotinas em segundo plano depois do banco estar pronto."""
    global _background_schedulers_started
    if _background_schedulers_started:
        return
    _background_schedulers_started = True
    start_horimetro_scheduler()
    start_almox_estoque_scheduler(app, interval_seconds=int(os.environ.get('ALMOX_ESTOQUE_SYNC_SECONDS', '60')))
    start_planilha_chamados_scheduler(app)

# O.S. escaneadas: verifica o Drive ao iniciar e novamente a cada 5 minutos.
    from modules.os.drive_sync import start_drive_scan_scheduler
    start_drive_scan_scheduler(interval_seconds=900)

# Preventivas escaneadas (pasta "OS Preventiva Scanneadas"): índice pelo nome do arquivo a cada 2 min
# (com a tela aberta, a consulta da página também dispara a leitura a cada minuto).
    from modules.preventiva.drive_escaneadas import iniciar_agendador as iniciar_preventivas_drive
    iniciar_preventivas_drive(intervalo=120)

# Novos chamados da tabela corporativa dbo.MANUTENCAO: importa ao iniciar e
# verifica novamente a cada 30 segundos. O upload manual continua disponível.
    if os.environ.get('MANUTENCAO_SQL_SYNC_ENABLED', '1').strip().lower() not in ('0', 'false', 'nao', 'não'):
        from modules.os.sql_sync import start_sql_os_scheduler
        start_sql_os_scheduler(interval_seconds=30)


def _start_sql_scheduler_only(app):
    """Mantem a entrada das O.S. do CIGAM ativa no modo rapido."""
    if os.environ.get('MANUTENCAO_SQL_SYNC_ENABLED', '1').strip().lower() not in ('0', 'false', 'nao', 'não'):
        from modules.os.sql_sync import start_sql_os_scheduler
        start_sql_os_scheduler(interval_seconds=30)
    start_planilha_chamados_scheduler(app)
