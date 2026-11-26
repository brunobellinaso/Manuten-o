"""MÃ³dulo Preventiva â€” planos, gatilhos (tempo/horÃ­metro), geraÃ§Ã£o sob demanda"""
import os
import uuid
import re
import json
import unicodedata
from urllib.parse import urlencode
from urllib.request import Request as UrlRequest, urlopen
from difflib import SequenceMatcher
from datetime import datetime, timedelta
from flask import Blueprint, render_template, request, redirect, url_for, flash, session, current_app, jsonify, make_response
from werkzeug.utils import secure_filename
from modules.db import query, execute, now, log_audit, get_db
from modules.auth import (login_required, role_required, get_user_filtro,
                          sql_setor_filter, sql_executor_filter, sql_lider_executor_filter)
from modules.horimetro_calc import get_horimetro_info

preventiva_bp = Blueprint('preventiva', __name__)

DATA_ORDEM_PLANILHA_SQL = (
    "COALESCE(NULLIF(TRIM(data_reprogramacao),''), "
    "NULLIF(TRIM(data_programada),''), NULLIF(TRIM(mes_previsto),''))"
)
STATUS_PENDENTE_PLANILHA_SQL = "LOWER(TRIM(status)) IN ('aguardando','em andamento')"


def filtro_setores_ordens_planilha(setor_ids):
    if not setor_ids:
        return '', []
    placeholders = ','.join('?' * len(setor_ids))
    return f"""
        AND TRIM(setor) COLLATE NOCASE IN (
            SELECT TRIM(nome) FROM setores WHERE id IN ({placeholders})
        )
    """, list(setor_ids)

GUT_GRAVIDADE = {
    'BAIXA': 3, 'MÉDIA': 6, 'ALTA': 9,
}
GUT_URGENCIA = {
    'BAIXA': 3, 'MÉDIA': 6, 'ALTA': 9,
}
GUT_TENDENCIA = {
    'BAIXA': 3, 'MÉDIA': 6, 'ALTA': 9,
}
GUT_NOTA_PADRAO = {
    27: ('BAIXA', 'BAIXA', 'BAIXA'),
    54: ('MÉDIA', 'BAIXA', 'BAIXA'),
    81: ('ALTA', 'BAIXA', 'BAIXA'),
    108: ('MÉDIA', 'MÉDIA', 'BAIXA'),
    162: ('ALTA', 'MÉDIA', 'BAIXA'),
    243: ('ALTA', 'ALTA', 'BAIXA'),
    324: ('ALTA', 'MÉDIA', 'MÉDIA'),
    486: ('ALTA', 'ALTA', 'MÉDIA'),
    729: ('ALTA', 'ALTA', 'ALTA'),
}
GUT_LIMITE_PREVENTIVA = 54
ESTOQUE_PREVENTIVA_XLSX = r"C:\Users\bruno.marques\Downloads\Controle de Estoque e Almoxarifado com Login.xlsx"
ALMOX_ESTOQUE_URL = os.environ.get("ALMOX_ESTOQUE_URL", "").strip()
ALMOX_ESTOQUE_TOKEN = os.environ.get("ALMOX_ESTOQUE_TOKEN", "").strip()


def _ensure_gut_table():
    execute("""
        CREATE TABLE IF NOT EXISTS gut_avaliacoes (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            mf TEXT NOT NULL UNIQUE,
            descricao TEXT,
            setor TEXT,
            plano TEXT,
            periodicidade_planejada TEXT,
            gravidade TEXT NOT NULL DEFAULT 'NADA GRAVE',
            urgencia TEXT NOT NULL DEFAULT 'NÃO É URGENTE',
            tendencia TEXT NOT NULL DEFAULT 'ESTÁVEL',
            nota INTEGER NOT NULL DEFAULT 1,
            periodo_ideal TEXT,
            atualizado_em TEXT,
            atualizado_por INTEGER
        )
    """)
    colunas_gut = {row['name'] for row in query("PRAGMA table_info(gut_avaliacoes)")}
    if 'nota_definida' not in colunas_gut:
        execute("ALTER TABLE gut_avaliacoes ADD COLUMN nota_definida INTEGER NOT NULL DEFAULT 1")
    if 'equipamento_id' not in colunas_gut:
        execute("ALTER TABLE gut_avaliacoes ADD COLUMN equipamento_id INTEGER")
    execute("""UPDATE gut_avaliacoes SET
        gravidade = CASE
            WHEN UPPER(TRIM(gravidade)) IN ('NADA GRAVE', 'POUCO GRAVE') THEN 'BAIXA'
            WHEN UPPER(TRIM(gravidade)) = 'GRAVE' THEN 'MÉDIA'
            WHEN UPPER(TRIM(gravidade)) IN ('MEDIA', 'MÉDIA', 'MÃ‰DIA') THEN 'MÉDIA'
            WHEN UPPER(TRIM(gravidade)) IN ('MUITO GRAVE', 'EXTREMAMENTE GRAVE') THEN 'ALTA'
            ELSE gravidade END,
        urgencia = CASE
            WHEN UPPER(TRIM(urgencia)) IN ('NÃO É URGENTE', 'N?O ? URGENTE', 'NÃƒO Ã‰ URGENTE', 'POUCO URGENTE') THEN 'BAIXA'
            WHEN UPPER(TRIM(urgencia)) LIKE 'N%URGENTE' THEN 'BAIXA'
            WHEN UPPER(TRIM(urgencia)) = 'URGENTE' THEN 'MÉDIA'
            WHEN UPPER(TRIM(urgencia)) IN ('MEDIA', 'MÉDIA', 'MÃ‰DIA') THEN 'MÉDIA'
            WHEN UPPER(TRIM(urgencia)) IN ('MUITO URGENTE', 'EXTREMAMENTE URGENTE') THEN 'ALTA'
            ELSE urgencia END,
        tendencia = CASE
            WHEN UPPER(TRIM(tendencia)) IN ('ESTÁVEL', 'EST?VEL', 'ESTÃVEL', 'PODE PIORAR A LONGO PRAZO') THEN 'BAIXA'
            WHEN UPPER(TRIM(tendencia)) LIKE 'EST%VEL' THEN 'BAIXA'
            WHEN UPPER(TRIM(tendencia)) = 'PODE PIORAR A MÉDIO PRAZO' THEN 'MÉDIA'
            WHEN UPPER(TRIM(tendencia)) = 'PODE PIORAR A MÃ‰DIO PRAZO' THEN 'MÉDIA'
            WHEN UPPER(TRIM(tendencia)) IN ('MEDIA', 'MÉDIA', 'MÃ‰DIA') THEN 'MÉDIA'
            WHEN UPPER(TRIM(tendencia)) IN ('PODE PIORAR A CURTO PRAZO', 'PODE PIORAR JÁ', 'PODE PIORAR JÃ') THEN 'ALTA'
            ELSE tendencia END
        WHERE gravidade NOT IN ('BAIXA', 'MÉDIA', 'ALTA')
           OR urgencia NOT IN ('BAIXA', 'MÉDIA', 'ALTA')
           OR tendencia NOT IN ('BAIXA', 'MÉDIA', 'ALTA')""")
    execute("""UPDATE gut_avaliacoes SET nota =
        (CASE gravidade WHEN 'BAIXA' THEN 3 WHEN 'MÉDIA' THEN 6 WHEN 'ALTA' THEN 9 ELSE 0 END) *
        (CASE urgencia WHEN 'BAIXA' THEN 3 WHEN 'MÉDIA' THEN 6 WHEN 'ALTA' THEN 9 ELSE 0 END) *
        (CASE tendencia WHEN 'BAIXA' THEN 3 WHEN 'MÉDIA' THEN 6 WHEN 'ALTA' THEN 9 ELSE 0 END)""")
    execute("""UPDATE gut_avaliacoes
        SET equipamento_id=(
            SELECT e.id FROM equipamentos e
            WHERE UPPER(REPLACE(e.codigo, ' ', '')) LIKE 'MF%'
              AND CAST(REPLACE(REPLACE(UPPER(e.codigo), 'MF', ''), ' ', '') AS INTEGER)=
                  CAST(REPLACE(REPLACE(UPPER(gut_avaliacoes.mf), 'MF', ''), ' ', '') AS INTEGER)
            ORDER BY e.id DESC LIMIT 1
        )
        WHERE equipamento_id IS NULL""")
    execute("""INSERT INTO gut_avaliacoes
        (mf, descricao, setor, gravidade, urgencia, tendencia, nota,
         nota_definida, atualizado_em, equipamento_id)
        SELECT e.codigo, e.nome, s.nome, '', '', '', 0, 0, ?, e.id
        FROM equipamentos e
        LEFT JOIN setores s ON s.id=e.setor_id
        WHERE NOT EXISTS (
              SELECT 1 FROM gut_avaliacoes g WHERE g.equipamento_id=e.id
          )""", (now(),))


def _ensure_ordens_planilha_table():
    execute("""CREATE TABLE IF NOT EXISTS preventiva_ordens_planilha (
        id INTEGER PRIMARY KEY AUTOINCREMENT, origem_linha INTEGER NOT NULL UNIQUE,
        mf TEXT, descricao_maquina TEXT, setor TEXT, plano TEXT,
        servico_mecanico TEXT, servico_eletrico TEXT, nr_eletrica TEXT, nr_mecanica TEXT,
        data_programada TEXT, data_reprogramacao TEXT, tipo_manutencao TEXT, status TEXT,
        data_realizada TEXT, tolerancia_dias INTEGER, mecanico TEXT, eletricista TEXT,
        mes_previsto TEXT, os TEXT, link TEXT, situacao TEXT, os_impressa INTEGER DEFAULT 0,
        familia TEXT, grupo TEXT, importado_em TEXT
    )""")
    existentes = {row['name'] for row in query("PRAGMA table_info(preventiva_ordens_planilha)")}
    for coluna in ('mf_descricao', 'tolerancia_status', 'observacao'):
        if coluna not in existentes:
            execute(f"ALTER TABLE preventiva_ordens_planilha ADD COLUMN {coluna} TEXT")
    execute("CREATE INDEX IF NOT EXISTS idx_prev_ordens_mf ON preventiva_ordens_planilha(UPPER(TRIM(mf)))")
    execute("CREATE INDEX IF NOT EXISTS idx_prev_ordens_setor ON preventiva_ordens_planilha(setor)")
    execute("CREATE INDEX IF NOT EXISTS idx_prev_ordens_status ON preventiva_ordens_planilha(status)")


def _ensure_planos_catalogo_table():
    execute("""CREATE TABLE IF NOT EXISTS preventiva_planos_catalogo (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        origem_linha INTEGER NOT NULL UNIQUE,
        familia TEXT, subgrupo TEXT, tipo_manutencao TEXT, recorrencia TEXT,
        tolerancia INTEGER, plano_mecanico TEXT, plano_eletrico TEXT,
        plano_mecanico_planilha TEXT, plano_eletrico_planilha TEXT,
        nr_eletrica TEXT, nr_mecanica TEXT, codigo_cigam TEXT,
        importado_em TEXT
    )""")
    existentes = {row['name'] for row in query("PRAGMA table_info(preventiva_planos_catalogo)")}
    if 'anexo' not in existentes:
        execute("ALTER TABLE preventiva_planos_catalogo ADD COLUMN anexo TEXT")
    if 'anexo_nome' not in existentes:
        execute("ALTER TABLE preventiva_planos_catalogo ADD COLUMN anexo_nome TEXT")


def _ensure_materiais_indexes():
    colunas = {row['name'] for row in query("PRAGMA table_info(pecas_equipamentos)")}
    if 'quantidade_prev' not in colunas:
        execute("ALTER TABLE pecas_equipamentos ADD COLUMN quantidade_prev REAL DEFAULT 1")
    execute("CREATE INDEX IF NOT EXISTS idx_pecas_codigo_ref ON pecas(codigo_ref)")
    execute("CREATE INDEX IF NOT EXISTS idx_pecas_nome ON pecas(nome)")
    execute("CREATE INDEX IF NOT EXISTS idx_pecas_equip_eq ON pecas_equipamentos(equipamento_id)")
    execute("CREATE INDEX IF NOT EXISTS idx_pecas_equip_peca ON pecas_equipamentos(peca_id)")


def _sincronizar_estoque_planilha():
    """Sincroniza a aba Estoque da planilha externa com o cadastro de pecas."""
    if not os.path.isfile(ESTOQUE_PREVENTIVA_XLSX):
        return {'ok': False, 'motivo': 'arquivo_nao_encontrado', 'total': 0}
    try:
        from openpyxl import load_workbook
    except ImportError:
        return {'ok': False, 'motivo': 'openpyxl_indisponivel', 'total': 0}

    wb = load_workbook(ESTOQUE_PREVENTIVA_XLSX, read_only=True, data_only=True)
    if 'Estoque' not in wb.sheetnames:
        return {'ok': False, 'motivo': 'aba_estoque_nao_encontrada', 'total': 0}

    ws = wb['Estoque']
    db = get_db()
    total = 0
    for row in ws.iter_rows(min_row=2, values_only=True):
        codigo = str(row[0] or '').strip()
        descricao = str(row[1] or '').strip()
        if not codigo or not descricao:
            continue
        try:
            quantidade = float(row[3] or 0)
        except (TypeError, ValueError):
            quantidade = 0.0
        try:
            minimo = float(row[5] or 0)
        except (TypeError, ValueError):
            minimo = 0.0
        localizacao = str(row[4] or '').strip()
        categoria = str(row[2] or '').strip()
        fornecedor = str(row[7] or '').strip()
        observacoes = ' | '.join(x for x in (localizacao and f"Local: {localizacao}", categoria and f"Categoria: {categoria}", fornecedor and f"Fornecedor: {fornecedor}") if x)
        existente = db.execute("SELECT id FROM pecas WHERE codigo_ref=?", (codigo,)).fetchone()
        if existente:
            db.execute("""UPDATE pecas
                          SET nome=?, estoque_atual=?, estoque_minimo=?, observacoes=?, ativo=1
                          WHERE id=?""",
                       (descricao, quantidade, minimo, observacoes or None, existente['id']))
        else:
            db.execute("""INSERT INTO pecas
                          (nome, codigo_ref, unidade, estoque_atual, estoque_minimo, observacoes, ativo, criado_em, criado_por)
                          VALUES (?,?,?,?,?,?,1,?,?)""",
                       (descricao, codigo, 'un', quantidade, minimo, observacoes or None, now(), session.get('user_id')))
        total += 1
    db.commit()
    return {'ok': True, 'total': total}


def _normalizar_item_estoque(item):
    codigo = str(item.get('codigo') or item.get('cod') or item.get('codigo_ref') or '').strip()
    descricao = str(item.get('descricao') or item.get('nome') or '').strip()
    if not codigo or not descricao:
        return None
    try:
        quantidade = float(item.get('quantidade') if item.get('quantidade') is not None else item.get('quantidadeAtual') or 0)
    except (TypeError, ValueError):
        quantidade = 0.0
    try:
        minimo = float(item.get('estoque_minimo') if item.get('estoque_minimo') is not None else item.get('estoqueMinimo') or 0)
    except (TypeError, ValueError):
        minimo = 0.0
    localizacao = str(item.get('localizacao') or '').strip()
    categoria = str(item.get('categoria') or '').strip()
    fornecedor = str(item.get('fornecedor') or '').strip()
    observacoes = ' | '.join(x for x in (
        localizacao and f"Local: {localizacao}",
        categoria and f"Categoria: {categoria}",
        fornecedor and f"Fornecedor: {fornecedor}",
    ) if x)
    return {
        'codigo': codigo,
        'descricao': descricao,
        'quantidade': quantidade,
        'minimo': minimo,
        'observacoes': observacoes or None,
    }


def _user_id_seguro():
    try:
        return session.get('user_id')
    except RuntimeError:
        return None


def _gravar_itens_estoque(itens):
    db = get_db()
    total = 0
    existentes = {
        str(row['codigo_ref']): row
        for row in db.execute("""SELECT id, codigo_ref, nome, estoque_atual,
                                      estoque_minimo, observacoes, ativo
                               FROM pecas WHERE codigo_ref IS NOT NULL""").fetchall()
    }
    for bruto in itens:
        item = _normalizar_item_estoque(bruto if isinstance(bruto, dict) else {})
        if not item:
            continue
        existente = existentes.get(item['codigo'])
        if existente:
            sem_alteracao = (
                str(existente['nome'] or '') == item['descricao']
                and float(existente['estoque_atual'] or 0) == item['quantidade']
                and float(existente['estoque_minimo'] or 0) == item['minimo']
                and (existente['observacoes'] or None) == item['observacoes']
                and int(existente['ativo'] or 0) == 1
            )
            if sem_alteracao:
                continue
            db.execute("""UPDATE pecas
                          SET nome=?, estoque_atual=?, estoque_minimo=?, observacoes=?, ativo=1
                          WHERE id=?""",
                       (item['descricao'], item['quantidade'], item['minimo'], item['observacoes'], existente['id']))
        else:
            db.execute("""INSERT INTO pecas
                          (nome, codigo_ref, unidade, estoque_atual, estoque_minimo, observacoes, ativo, criado_em, criado_por)
                          VALUES (?,?,?,?,?,?,1,?,?)""",
                       (item['descricao'], item['codigo'], 'un', item['quantidade'], item['minimo'],
                        item['observacoes'], now(), _user_id_seguro()))
        total += 1
    if total:
        db.commit()
    return total


def _sincronizar_estoque_apps_script():
    """Sincroniza estoque publicado pelo Apps Script, quando ALMOX_ESTOQUE_URL estiver configurada."""
    config_path = os.path.join(current_app.root_path, 'data', 'almox_estoque_config.json')
    config = {}
    if os.path.isfile(config_path):
        try:
            with open(config_path, 'r', encoding='utf-8') as fh:
                config = json.load(fh) or {}
        except Exception:
            config = {}
    almox_url = (ALMOX_ESTOQUE_URL or str(config.get('url') or '')).strip()
    almox_token = (ALMOX_ESTOQUE_TOKEN or str(config.get('token') or '')).strip()
    if not almox_url:
        return {'ok': False, 'motivo': 'url_apps_script_nao_configurada', 'total': 0}
    params = {'api': 'estoque'}
    if almox_token:
        params['token'] = almox_token
    separador = '&' if '?' in almox_url else '?'
    url = almox_url + separador + urlencode(params)
    try:
        req = UrlRequest(url, headers={'Accept': 'application/json'})
        with urlopen(req, timeout=20) as response:
            payload = json.loads(response.read().decode('utf-8-sig'))
    except Exception as exc:
        return {'ok': False, 'motivo': f'apps_script_indisponivel: {exc}', 'total': 0}
    if isinstance(payload, dict) and payload.get('erro'):
        return {'ok': False, 'motivo': str(payload.get('mensagem') or 'erro_apps_script'), 'total': 0}
    itens = payload.get('itens') if isinstance(payload, dict) else payload
    if not isinstance(itens, list):
        return {'ok': False, 'motivo': 'json_sem_lista_itens', 'total': 0}
    return {'ok': True, 'total': _gravar_itens_estoque(itens), 'origem': 'apps_script'}


def _sincronizar_estoque_externo():
    sync = _sincronizar_estoque_apps_script()
    if sync.get('ok'):
        return sync
    fallback = _sincronizar_estoque_planilha()
    if fallback.get('ok'):
        fallback['origem'] = 'excel'
        fallback['aviso'] = sync.get('motivo')
    return fallback




def _ensure_planos_alterados_table():
    execute("""CREATE TABLE IF NOT EXISTS preventiva_planos_alterados (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        origem TEXT NOT NULL,
        tabela TEXT NOT NULL,
        registro_id INTEGER NOT NULL,
        mf TEXT,
        descricao TEXT,
        campo TEXT NOT NULL,
        valor_anterior TEXT,
        valor_novo TEXT,
        motivo TEXT NOT NULL,
        criado_em TEXT NOT NULL,
        usuario_id INTEGER
    )""")


def _texto_alteracao(valor):
    return str(valor if valor is not None else '').strip()


def _registrar_alteracoes_plano(origem, tabela, registro_id, anterior, novo, campos, motivo):
    _ensure_planos_alterados_table()
    alteracoes = []
    for campo, rotulo in campos:
        antes = _texto_alteracao(anterior.get(campo) if anterior else '')
        depois = _texto_alteracao(novo.get(campo))
        if antes != depois:
            alteracoes.append((rotulo, antes, depois))
    if not alteracoes:
        return 0
    db = get_db()
    mf = _texto_alteracao((anterior or {}).get('mf') or (anterior or {}).get('codigo') or (novo or {}).get('mf'))
    descricao = _texto_alteracao((anterior or {}).get('descricao_maquina') or (anterior or {}).get('subgrupo') or (anterior or {}).get('familia') or (novo or {}).get('descricao_maquina'))
    db.executemany("""INSERT INTO preventiva_planos_alterados
        (origem, tabela, registro_id, mf, descricao, campo, valor_anterior, valor_novo, motivo, criado_em, usuario_id)
        VALUES (?,?,?,?,?,?,?,?,?,?,?)""", [
            (origem, tabela, registro_id, mf, descricao, campo, antes, depois, motivo, now(), session.get('user_id'))
            for campo, antes, depois in alteracoes
        ])
    db.commit()
    return len(alteracoes)

def _normalizar_vinculo(valor):
    texto = unicodedata.normalize('NFD', str(valor or '').lower())
    texto = texto.encode('ascii', 'ignore').decode('ascii')
    return re.sub(r'[^a-z0-9]+', ' ', texto).strip()


def _texto_servico_gut(tipo, texto):
    conteudo = str(texto or '').strip()
    if not conteudo:
        return ''
    if _normalizar_vinculo(conteudo).startswith('plano '):
        return conteudo
    return f"PLANO: {str(tipo or '').strip()}\n{conteudo}"


def _sync_servicos_aguardando_gut():
    """Atualiza somente preventivas aguardando com os textos oficiais do catÃ¡logo GUT."""
    _ensure_planos_catalogo_table()
    catalogo = [dict(row) for row in query("SELECT * FROM preventiva_planos_catalogo")]
    aguardando = [dict(row) for row in query("""SELECT id, mf, descricao_maquina, familia, grupo,
        tipo_manutencao, servico_mecanico, servico_eletrico
        FROM preventiva_ordens_planilha WHERE LOWER(TRIM(COALESCE(status,'')))='aguardando'""")]
    por_familia_tipo = {}
    for plano in catalogo:
        chave = (_normalizar_vinculo(plano.get('familia')), _normalizar_vinculo(plano.get('tipo_manutencao')))
        por_familia_tipo.setdefault(chave, []).append(plano)
    atualizacoes = []
    for ordem in aguardando:
        chave = (_normalizar_vinculo(ordem.get('familia')), _normalizar_vinculo(ordem.get('tipo_manutencao')))
        candidatos = por_familia_tipo.get(chave, [])
        if not candidatos:
            continue
        grupo = _normalizar_vinculo(ordem.get('grupo'))
        mf = _normalizar_vinculo(ordem.get('mf')).replace(' ', '')
        descricao = set(_normalizar_vinculo(ordem.get('descricao_maquina')).split())
        texto_atual = _normalizar_vinculo(f"{ordem.get('servico_mecanico') or ''} {ordem.get('servico_eletrico') or ''}")
        pontuados = []
        for plano in candidatos:
            subgrupo = _normalizar_vinculo(plano.get('subgrupo'))
            score = 0.0
            if grupo and subgrupo:
                if grupo == subgrupo:
                    score += 300
                elif grupo in subgrupo or subgrupo in grupo:
                    score += 180
            if mf and mf in subgrupo.replace(' ', ''):
                score += 250
            score += len(descricao.intersection(subgrupo.split())) * 18
            texto_gut = _normalizar_vinculo(f"{plano.get('plano_mecanico') or ''} {plano.get('plano_eletrico') or ''}")
            if texto_atual and texto_gut:
                score += SequenceMatcher(None, texto_atual, texto_gut).ratio() * 100
            pontuados.append((score, plano))
        pontuados.sort(key=lambda item: item[0], reverse=True)
        if len(pontuados) > 1 and pontuados[0][0] - pontuados[1][0] < 5:
            continue
        escolhido = pontuados[0][1]
        mecanico = _texto_servico_gut(escolhido.get('tipo_manutencao'), escolhido.get('plano_mecanico'))
        eletrico = _texto_servico_gut(escolhido.get('tipo_manutencao'), escolhido.get('plano_eletrico'))
        if mecanico != str(ordem.get('servico_mecanico') or '') or eletrico != str(ordem.get('servico_eletrico') or ''):
            atualizacoes.append((mecanico, eletrico, ordem['id']))
    if atualizacoes:
        db = get_db()
        db.executemany("UPDATE preventiva_ordens_planilha SET servico_mecanico=?, servico_eletrico=? WHERE id=?", atualizacoes)
        db.commit()
    return {'aguardando': len(aguardando), 'atualizados': len(atualizacoes)}


@preventiva_bp.route('/planos-catalogo/<int:plano_id>/anexo', methods=['POST'])
@login_required
def plano_catalogo_anexo(plano_id):
    _ensure_planos_catalogo_table()
    plano = query("SELECT id, anexo FROM preventiva_planos_catalogo WHERE id=?", (plano_id,), one=True)
    if not plano:
        flash('Plano nÃ£o encontrado.', 'danger')
        return redirect(url_for('preventiva.planos_catalogo'))
    arquivo = request.files.get('anexo')
    if not arquivo or not arquivo.filename:
        flash('Selecione um arquivo para anexar.', 'warning')
        return redirect(request.referrer or url_for('preventiva.planos_catalogo'))
    original = secure_filename(arquivo.filename)
    extensao = os.path.splitext(original)[1].lower()
    permitidas = {'.pdf', '.doc', '.docx', '.xls', '.xlsx', '.jpg', '.jpeg', '.png', '.tif', '.tiff', '.txt'}
    if extensao not in permitidas:
        flash('Formato de anexo nÃ£o permitido.', 'danger')
        return redirect(request.referrer or url_for('preventiva.planos_catalogo'))
    pasta = os.path.join(current_app.root_path, 'static', 'uploads', 'planos_catalogo')
    os.makedirs(pasta, exist_ok=True)
    nome = f"plano_{plano_id}_{uuid.uuid4().hex}{extensao}"
    arquivo.save(os.path.join(pasta, nome))
    antigo = str(plano['anexo'] or '')
    execute("UPDATE preventiva_planos_catalogo SET anexo=?, anexo_nome=? WHERE id=?", (nome, original, plano_id))
    if antigo and antigo != nome:
        caminho_antigo = os.path.join(pasta, os.path.basename(antigo))
        if os.path.isfile(caminho_antigo):
            try:
                os.remove(caminho_antigo)
            except OSError:
                pass
    flash('Anexo adicionado ao plano.', 'success')
    return redirect(request.referrer or url_for('preventiva.planos_catalogo'))


@preventiva_bp.route('/planos-catalogo/<int:plano_id>/editar', methods=['POST'])
@login_required
def editar_plano_catalogo(plano_id):
    _ensure_planos_catalogo_table()
    anterior = query("SELECT * FROM preventiva_planos_catalogo WHERE id=?", (plano_id,), one=True)
    if not anterior:
        flash('Plano nao encontrado.', 'danger')
        return redirect(url_for('preventiva.planos_catalogo'))
    anterior = dict(anterior)
    familia = (request.form.get('familia') or '').strip()
    subgrupo = (request.form.get('subgrupo') or '').strip()
    tipo = (request.form.get('tipo_manutencao') or '').strip()
    recorrencia = (request.form.get('recorrencia') or '').strip()
    plano_mecanico = (request.form.get('plano_mecanico') or '').strip()
    plano_eletrico = (request.form.get('plano_eletrico') or '').strip()
    nr_mecanica = (request.form.get('nr_mecanica') or '').strip()
    nr_eletrica = (request.form.get('nr_eletrica') or '').strip()
    tolerancia_raw = (request.form.get('tolerancia') or '').strip()
    try:
        tolerancia = int(tolerancia_raw or 0)
    except ValueError:
        tolerancia = 0
    motivo = (request.form.get('motivo_alteracao') or '').strip()
    novo = {
        'familia': familia,
        'subgrupo': subgrupo,
        'tipo_manutencao': tipo,
        'recorrencia': recorrencia,
        'tolerancia': str(tolerancia),
        'plano_mecanico': plano_mecanico,
        'plano_eletrico': plano_eletrico,
        'nr_mecanica': nr_mecanica,
        'nr_eletrica': nr_eletrica,
    }
    campos_historico = [
        ('subgrupo', 'Plano'),
        ('tipo_manutencao', 'Tipo'),
        ('tolerancia', 'Tolerancia'),
        ('plano_mecanico', 'Servico mecanico'),
        ('plano_eletrico', 'Servico eletrico'),
        ('nr_mecanica', 'NR parte mecanica'),
        ('nr_eletrica', 'NR parte eletrica'),
    ]
    houve_alteracao = any(_texto_alteracao(anterior.get(c)) != _texto_alteracao(novo.get(c)) for c, _ in campos_historico)
    if houve_alteracao and not motivo:
        flash('Informe o motivo da alteracao do plano, tipo, tolerancia, servicos ou NRs.', 'warning')
        return redirect(request.referrer or url_for('preventiva.planos_catalogo'))
    if not familia or not tipo or not recorrencia:
        flash('Preencha Familia, Tipo e Recorrencia.', 'warning')
        return redirect(request.referrer or url_for('preventiva.planos_catalogo'))
    if houve_alteracao:
        _registrar_alteracoes_plano('GUT', 'preventiva_planos_catalogo', plano_id, anterior, novo, campos_historico, motivo)
    execute("""UPDATE preventiva_planos_catalogo
               SET familia=?, subgrupo=?, tipo_manutencao=?, recorrencia=?, tolerancia=?,
                   plano_mecanico=?, plano_eletrico=?, nr_mecanica=?, nr_eletrica=?
               WHERE id=?""", (familia, subgrupo, tipo, recorrencia, tolerancia,
                                plano_mecanico, plano_eletrico, nr_mecanica, nr_eletrica, plano_id))
    flash('Dados do plano atualizados.', 'success')
    return redirect(request.referrer or url_for('preventiva.planos_catalogo'))


@preventiva_bp.route('/planos-catalogo/novo', methods=['POST'])
@login_required
def novo_plano_catalogo():
    _ensure_planos_catalogo_table()
    familia = (request.form.get('familia') or '').strip()
    subgrupo = (request.form.get('subgrupo') or '').strip()
    tipo = (request.form.get('tipo_manutencao') or '').strip()
    recorrencia = (request.form.get('recorrencia') or '').strip()
    tolerancia_raw = (request.form.get('tolerancia') or '').strip()
    plano_mecanico = (request.form.get('plano_mecanico') or '').strip()
    plano_eletrico = (request.form.get('plano_eletrico') or '').strip()
    nr_mecanica = (request.form.get('nr_mecanica') or '').strip()
    nr_eletrica = (request.form.get('nr_eletrica') or '').strip()
    try:
        tolerancia = int(tolerancia_raw or 0)
    except ValueError:
        tolerancia = 0
    if not familia or not tipo or not recorrencia:
        flash('Preencha Familia, Tipo e Recorrencia.', 'warning')
        return redirect(request.referrer or url_for('preventiva.planos_catalogo'))
    ultima_linha = query("SELECT COALESCE(MAX(origem_linha), 0) AS n FROM preventiva_planos_catalogo", one=True)
    origem_linha = int(ultima_linha['n'] or 0) + 1
    plano_id = execute("""INSERT INTO preventiva_planos_catalogo
        (origem_linha, familia, subgrupo, tipo_manutencao, recorrencia, tolerancia,
         plano_mecanico, plano_eletrico, nr_mecanica, nr_eletrica, importado_em)
        VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
        (origem_linha, familia, subgrupo, tipo, recorrencia, tolerancia,
         plano_mecanico, plano_eletrico, nr_mecanica, nr_eletrica, now()))
    log_audit('preventiva_planos_catalogo', plano_id, 'insert', usuario_id=session.get('user_id'))
    flash('Plano criado no catalogo.', 'success')
    return redirect(url_for('preventiva.planos_catalogo'))


@preventiva_bp.route('/planos-catalogo/<int:plano_id>/editar-texto', methods=['POST'])
@login_required
def editar_texto_plano_catalogo(plano_id):
    _ensure_planos_catalogo_table()
    anterior = query("SELECT * FROM preventiva_planos_catalogo WHERE id=?", (plano_id,), one=True)
    if not anterior:
        flash('Plano nao encontrado.', 'danger')
        return redirect(url_for('preventiva.planos_catalogo'))
    anterior = dict(anterior)
    plano_mecanico = (request.form.get('plano_mecanico') or '').strip()
    plano_eletrico = (request.form.get('plano_eletrico') or '').strip()
    nr_mecanica = (request.form.get('nr_mecanica') or '').strip()
    nr_eletrica = (request.form.get('nr_eletrica') or '').strip()
    motivo = (request.form.get('motivo_alteracao') or '').strip()
    novo = {
        'plano_mecanico': plano_mecanico,
        'plano_eletrico': plano_eletrico,
        'nr_mecanica': nr_mecanica,
        'nr_eletrica': nr_eletrica,
    }
    campos_historico = [
        ('plano_mecanico', 'Servico mecanico'),
        ('plano_eletrico', 'Servico eletrico'),
        ('nr_mecanica', 'NR parte mecanica'),
        ('nr_eletrica', 'NR parte eletrica'),
    ]
    houve_alteracao = any(_texto_alteracao(anterior.get(c)) != _texto_alteracao(novo.get(c)) for c, _ in campos_historico)
    if houve_alteracao and not motivo:
        flash('Informe o motivo da alteracao dos servicos ou NRs.', 'warning')
        return redirect(request.referrer or url_for('preventiva.planos_catalogo'))
    if houve_alteracao:
        _registrar_alteracoes_plano('GUT', 'preventiva_planos_catalogo', plano_id, anterior, novo, campos_historico, motivo)
    execute("""UPDATE preventiva_planos_catalogo
               SET plano_mecanico=?, plano_eletrico=?, nr_mecanica=?, nr_eletrica=?
               WHERE id=?""", (plano_mecanico, plano_eletrico, nr_mecanica, nr_eletrica, plano_id))
    flash('Texto do plano atualizado.', 'success')
    return redirect(request.referrer or url_for('preventiva.planos_catalogo'))

@preventiva_bp.route('/planos-catalogo')
@login_required
def planos_catalogo():
    _ensure_planos_catalogo_table()
    busca = (request.args.get('busca') or '').strip()
    familias = [x.strip() for x in request.args.getlist('familia') if x.strip()]
    subgrupos = [x.strip() for x in request.args.getlist('subgrupo') if x.strip()]
    tipos = [x.strip() for x in request.args.getlist('tipo') if x.strip()]
    recorrencias = [x.strip() for x in request.args.getlist('recorrencia') if x.strip()]
    sql = "SELECT * FROM preventiva_planos_catalogo WHERE 1=1"
    args = []
    if busca:
        termo = f'%{busca}%'
        sql += """ AND (familia LIKE ? OR subgrupo LIKE ? OR tipo_manutencao LIKE ?
                     OR plano_mecanico LIKE ? OR plano_eletrico LIKE ? OR codigo_cigam LIKE ?)"""
        args.extend([termo] * 6)
    for coluna, valores in [('familia', familias), ('subgrupo', subgrupos),
                            ('tipo_manutencao', tipos), ('recorrencia', recorrencias)]:
        if valores:
            sql += f" AND {coluna} IN ({','.join('?' for _ in valores)})"
            args.extend(valores)
    sql += " ORDER BY familia, subgrupo, tolerancia, tipo_manutencao"
    planos = query(sql, args)

    def opcoes(coluna):
        return query(f"""SELECT DISTINCT {coluna} AS valor FROM preventiva_planos_catalogo
                          WHERE COALESCE({coluna},'')<>'' ORDER BY {coluna}""")

    total = query("SELECT COUNT(*) AS n FROM preventiva_planos_catalogo", one=True)['n']
    familias_total = query("""SELECT COUNT(DISTINCT familia) AS n FROM preventiva_planos_catalogo
                               WHERE COALESCE(familia,'')<>''""", one=True)['n']
    subgrupos_total = query("""SELECT COUNT(DISTINCT subgrupo) AS n FROM preventiva_planos_catalogo
                                 WHERE COALESCE(subgrupo,'')<>''""", one=True)['n']
    response = make_response(render_template(
        'preventiva/planos_catalogo.html', planos=planos, total=total,
        familias_total=familias_total, subgrupos_total=subgrupos_total,
        busca=busca, familias=familias,
        subgrupos=subgrupos, tipos=tipos, recorrencias=recorrencias,
        familias_opcoes=opcoes('familia'), subgrupos_opcoes=opcoes('subgrupo'),
        tipos_opcoes=opcoes('tipo_manutencao'), recorrencias_opcoes=opcoes('recorrencia')))
    response.headers['Cache-Control'] = 'no-store, no-cache, must-revalidate, max-age=0'
    return response


@preventiva_bp.route('/planos-alterados')
@login_required
def planos_alterados():
    _ensure_planos_alterados_table()
    busca = (request.args.get('busca') or '').strip()
    origem = (request.args.get('origem') or '').strip()
    campo = (request.args.get('campo') or '').strip()
    sql = """
        SELECT h.*, u.nome as usuario_nome
        FROM preventiva_planos_alterados h
        LEFT JOIN usuarios u ON u.id = h.usuario_id
        WHERE 1=1
    """
    args = []
    if busca:
        termo = f'%{busca}%'
        sql += """ AND (h.mf LIKE ? OR h.descricao LIKE ? OR h.valor_anterior LIKE ?
                      OR h.valor_novo LIKE ? OR h.motivo LIKE ? OR COALESCE(u.nome,'') LIKE ?)"""
        args.extend([termo] * 6)
    if origem:
        sql += " AND h.origem=?"
        args.append(origem)
    if campo:
        sql += " AND h.campo=?"
        args.append(campo)
    sql += " ORDER BY h.criado_em DESC, h.id DESC LIMIT 600"
    alteracoes = query(sql, args)
    origens = query("SELECT DISTINCT origem AS valor FROM preventiva_planos_alterados ORDER BY origem")
    campos = query("SELECT DISTINCT campo AS valor FROM preventiva_planos_alterados ORDER BY campo")
    return render_template('preventiva/planos_alterados.html', alteracoes=alteracoes,
                           busca=busca, origem=origem, campo=campo, origens=origens, campos=campos)

@preventiva_bp.route('/ordens-planilha')
@login_required
def ordens_planilha():
    _ensure_ordens_planilha_table()
    _sync_servicos_aguardando_gut()
    busca = (request.args.get('busca') or '').strip()
    setor = (request.args.get('setor') or '').strip()
    status = (request.args.get('status') or '').strip()
    tipo = (request.args.get('tipo') or '').strip()
    inicio = (request.args.get('inicio') or '').strip()
    fim = (request.args.get('fim') or '').strip()
    sql = "SELECT * FROM preventiva_ordens_planilha WHERE 1=1"
    args = []
    if busca:
        termo = f'%{busca}%'
        sql += " AND (mf LIKE ? OR descricao_maquina LIKE ? OR plano LIKE ? OR os LIKE ? OR mecanico LIKE ? OR eletricista LIKE ?)"
        args.extend([termo] * 6)
    if status == 'pendentes':
        sql += f" AND {STATUS_PENDENTE_PLANILHA_SQL}"
        filtro = get_user_filtro() or {}
        setor_sql, setor_args = filtro_setores_ordens_planilha(filtro.get('setor_ids', []))
        sql += setor_sql
        args.extend(setor_args)
    elif status:
        sql += " AND status=?"
        args.append(status)
    for coluna, valor in [('setor', setor), ('tipo_manutencao', tipo)]:
        if valor: sql += f" AND {coluna}=?"; args.append(valor)
    if inicio:
        sql += f" AND DATE({DATA_ORDEM_PLANILHA_SQL})>=?"
        args.append(inicio)
    if fim:
        sql += f" AND DATE({DATA_ORDEM_PLANILHA_SQL})<=?"
        args.append(fim)
    count_sql = "SELECT COUNT(*) AS n FROM (" + sql + ")"
    encontrados = query(count_sql, args)[0]['n']
    # O calendário usa a mesma lista de ordens enviada uma única vez para a página.
    sql += " ORDER BY COALESCE(data_reprogramacao,data_programada,mes_previsto) DESC, id DESC"
    ordens = [dict(row) for row in query(sql, args)]
    # Marca as que têm a O.S. escaneada no Drive (botão PDF).
    from modules.preventiva.drive_escaneadas import indice as indice_escaneadas, numero_os
    escaneadas = indice_escaneadas()
    for o in ordens:
        o['tem_escaneada'] = bool(o.get('os')) and numero_os(o.get('os')) in escaneadas
    setores = query("SELECT DISTINCT setor FROM preventiva_ordens_planilha WHERE COALESCE(setor,'')<>'' ORDER BY setor")
    tipos = query("SELECT DISTINCT tipo_manutencao FROM preventiva_ordens_planilha WHERE COALESCE(tipo_manutencao,'')<>'' ORDER BY tipo_manutencao")
    totais = query("SELECT status, COUNT(*) AS n FROM preventiva_ordens_planilha GROUP BY status")
    total = sum(x['n'] for x in totais)
    response = make_response(render_template(
        'preventiva/ordens_planilha.html', ordens=ordens, setores=setores,
        tipos=tipos, totais=totais, total=total, encontrados=encontrados,
        busca=busca, setor=setor, status=status,
        tipo=tipo, inicio=inicio, fim=fim))
    response.headers['Cache-Control'] = 'no-store, no-cache, must-revalidate, max-age=0'
    response.headers['Pragma'] = 'no-cache'
    return response


@preventiva_bp.route('/ordens-planilha/<int:ordem_id>/editar', methods=['POST'])
@login_required
def editar_ordem_planilha(ordem_id):
    _ensure_ordens_planilha_table()
    dados = request.get_json(silent=True) or {}
    campos = (
        'mf', 'descricao_maquina', 'setor', 'plano', 'data_programada',
        'data_reprogramacao', 'tipo_manutencao', 'status', 'data_realizada',
        'mecanico', 'eletricista', 'os', 'servico_mecanico', 'servico_eletrico',
        'nr_mecanica', 'nr_eletrica', 'tolerancia_dias', 'observacao',
    )
    valores = {campo: str(dados.get(campo) or '').strip() for campo in campos if campo in dados}
    if not valores:
        return jsonify({'ok': False, 'erro': 'Nenhum campo informado'}), 400
    anterior = query('SELECT * FROM preventiva_ordens_planilha WHERE id=?', (ordem_id,), one=True)
    if not anterior:
        return jsonify({'ok': False, 'erro': 'Registro nao encontrado'}), 404
    motivo = str(dados.get('motivo_alteracao') or '').strip()
    campos_historico = [
        ('plano', 'Plano'),
        ('tipo_manutencao', 'Tipo'),
        ('tolerancia_dias', 'Tolerancia'),
        ('servico_mecanico', 'Servico mecanico'),
        ('servico_eletrico', 'Servico eletrico'),
        ('nr_mecanica', 'NR parte mecanica'),
        ('nr_eletrica', 'NR parte eletrica'),
    ]
    novo_para_historico = dict(anterior)
    novo_para_historico.update(valores)
    houve_alteracao = any(
        campo in valores and _texto_alteracao(anterior.get(campo)) != _texto_alteracao(novo_para_historico.get(campo))
        for campo, _ in campos_historico
    )
    if houve_alteracao and not motivo:
        return jsonify({'ok': False, 'erro': 'Informe o motivo da alteracao do plano.'}), 400
    if houve_alteracao:
        _registrar_alteracoes_plano('Preventiva', 'preventiva_ordens_planilha', ordem_id, anterior, novo_para_historico, campos_historico, motivo)
    atribuicoes = ', '.join(f'{campo}=?' for campo in valores)
    execute(f'UPDATE preventiva_ordens_planilha SET {atribuicoes} WHERE id=?', (*valores.values(), ordem_id))
    reprogramadas = 0
    antes = dict(anterior)
    mudou_data = any(c in valores and str(antes.get(c) or '') != valores[c]
                     for c in ('data_programada', 'data_reprogramacao'))
    if mudou_data:
        reprogramadas = _reprogramar_seguintes(antes, dict(antes, **valores, id=ordem_id))
    return jsonify({'ok': True, 'reprogramadas': reprogramadas})

@preventiva_bp.route('/ordens-planilha/<int:ordem_id>', methods=['DELETE'])
@login_required
def excluir_ordem_planilha(ordem_id):
    _ensure_ordens_planilha_table()
    ordem = query('SELECT id, mf, plano FROM preventiva_ordens_planilha WHERE id=?', (ordem_id,), one=True)
    if not ordem:
        return jsonify({'ok': False, 'erro': 'Registro nÃ£o encontrado'}), 404
    execute('DELETE FROM preventiva_ordens_planilha WHERE id=?', (ordem_id,))
    log_audit('preventiva_ordens_planilha', ordem_id, 'excluir',
              campo='registro',
              valor_anterior=f"{ordem['mf']} - {ordem['plano']}",
              usuario_id=session.get('user_id'))
    return jsonify({'ok': True})


# ===================== Criar preventiva (no sistema) =====================
# Periodicidade de cada tipo: (meses, dias) e o prefixo do código do plano (MP6M-MF007).
PERIODICIDADES = {
    'QUINZEMAL': (0, 15, 'MP15D'),
    'MENSAL': (1, 0, 'MP1M'),
    'BIMESTRAL': (2, 0, 'MP2M'),
    'TRIMESTRAL': (3, 0, 'MP3M'),
    'SEMESTRAL': (6, 0, 'MP6M'),
    'ANUAL': (12, 0, 'MP1A'),
}
TOLERANCIA_PADRAO = {'QUINZEMAL': 3, 'MENSAL': 7, 'BIMESTRAL': 10, 'TRIMESTRAL': 10, 'SEMESTRAL': 15, 'ANUAL': 30}


def _tipo_normalizado(tipo):
    t = _normalizar_vinculo(tipo).upper().replace(' ', '')
    return 'QUINZEMAL' if t.startswith('QUINZ') else t


def _somar_meses(data, meses):
    ano, mes = divmod(data.month - 1 + meses, 12)
    from calendar import monthrange
    dia = min(data.day, monthrange(data.year + ano, mes + 1)[1])
    return data.replace(year=data.year + ano, month=mes + 1, day=dia)


def _datas_programadas(primeira, tipo, ate):
    """Datas da 1ª e das próximas ocorrências até `ate` (inclusive)."""
    meses, dias, _ = PERIODICIDADES[tipo]
    datas, n = [], 0
    while n < 200:
        d = primeira + timedelta(days=dias * n) if dias else _somar_meses(primeira, meses * n)
        if d > ate:
            break
        datas.append(d)
        n += 1
    return datas


def _mes_previsto(d, tipo):
    # Quinzenal guarda o dia; os demais, o 1º dia do mês (exibido como MM/AAAA).
    return d.strftime('%Y-%m-%d') if tipo == 'QUINZEMAL' else d.strftime('%Y-%m-01')


def _mf_num(mf):
    nums = re.findall(r'\d+', str(mf or ''))
    return int(nums[-1]) if nums else None


def _equipamento_por_mf(mf):
    num = _mf_num(mf)
    if num is None:
        return None
    for e in query("""SELECT e.id, e.codigo, e.nome, e.familia, e.grupo, e.status, s.nome AS setor
                      FROM equipamentos e LEFT JOIN setores s ON s.id=e.setor_id
                      WHERE UPPER(e.codigo) LIKE 'MF%'"""):
        if _mf_num(e['codigo']) == num:
            return dict(e)
    return None


def _planos_catalogo_para(equip, tipo=None):
    """Planos do catálogo GUT da FAMÍLIA e do GRUPO do equipamento (mais específico primeiro).

    Vale o plano cuja família é a do equipamento e cujo subgrupo é o grupo do equipamento
    ou cita o MF. Plano com subgrupo vazio vale para a família inteira.
    """
    _ensure_planos_catalogo_table()
    # Singular/plural não separa família ("Prensa" x "Prensas").
    sem_plural = lambda v: ' '.join(w[:-1] if len(w) > 3 and w.endswith('s') else w
                                    for w in _normalizar_vinculo(v).split())
    familia = sem_plural(equip.get('familia'))
    grupo = _normalizar_vinculo(equip.get('grupo'))
    num = _mf_num(equip.get('codigo'))
    pontuados = []
    for p in query("SELECT * FROM preventiva_planos_catalogo"):
        p = dict(p)
        fam_plano = _normalizar_vinculo(p.get('familia'))
        # Plano cadastrado na GUT com o próprio MF no lugar da família (ex.: "MF2139").
        if num is not None and re.fullmatch(rf'mf\s*0*{num}', fam_plano):
            if not tipo or _tipo_normalizado(p.get('tipo_manutencao')) == tipo:
                pontuados.append((4, p.get('id') or 0, p))
            continue
        if not familia or sem_plural(p.get('familia')) != familia:
            continue
        if tipo and _tipo_normalizado(p.get('tipo_manutencao')) != tipo:
            continue
        linhas = [_normalizar_vinculo(x) for x in re.split(r'[\n;,/|]+', p.get('subgrupo') or '')]
        linhas = [x for x in linhas if x]
        cita_mf = num is not None and any(re.fullmatch(rf'mf\s*0*{num}', x) for x in linhas)
        bate_grupo = bool(grupo) and (grupo in linhas or grupo == _normalizar_vinculo(p.get('subgrupo')))
        if cita_mf:
            score = 3
        elif bate_grupo:
            score = 2
        elif not linhas:
            score = 1  # plano geral da família
        else:
            continue
        pontuados.append((score, p.get('id') or 0, p))
    pontuados.sort(key=lambda x: (-x[0], x[1]))
    return [p for _, _, p in pontuados]


def _dados_plano(p, tipo):
    def texto(planilha, puro):
        return (p.get(planilha) or '').strip() or _texto_servico_gut(tipo, p.get(puro))
    return {
        'catalogo_id': p['id'],
        'subgrupo': (p.get('subgrupo') or '').replace('\n', ' / '),
        'familia': p.get('familia') or '',
        'servico_mecanico': texto('plano_mecanico_planilha', 'plano_mecanico'),
        'servico_eletrico': texto('plano_eletrico_planilha', 'plano_eletrico'),
        'nr_mecanica': p.get('nr_mecanica') or '',
        'nr_eletrica': p.get('nr_eletrica') or '',
        'tolerancia_dias': p.get('tolerancia') or TOLERANCIA_PADRAO.get(tipo),
    }


@preventiva_bp.route('/ordens-planilha/nova/equipamentos')
@login_required
def nova_preventiva_equipamentos():
    linhas = query("""SELECT e.codigo, e.nome, s.nome AS setor FROM equipamentos e
                      LEFT JOIN setores s ON s.id=e.setor_id
                      WHERE UPPER(e.codigo) LIKE 'MF%' AND LOWER(COALESCE(e.status,'ativo')) NOT IN ('sucateado')
                      ORDER BY e.codigo""")
    return jsonify([{'mf': r['codigo'], 'nome': r['nome'] or '', 'setor': r['setor'] or ''} for r in linhas])


@preventiva_bp.route('/ordens-planilha/nova/dados')
@login_required
def nova_preventiva_dados():
    """Dados do MF (setor, máquina, família, grupo) e o plano do catálogo GUT para o tipo escolhido."""
    equip = _equipamento_por_mf(request.args.get('mf'))
    if not equip:
        return jsonify({'ok': False, 'erro': 'MF não encontrado no cadastro de equipamentos.'}), 404
    tipo = _tipo_normalizado(request.args.get('tipo') or '')
    num = _mf_num(equip['codigo'])
    existentes = {}
    for r in query("""SELECT plano, tipo_manutencao, COUNT(*) AS n,
                             SUM(CASE WHEN status='Aguardando' THEN 1 ELSE 0 END) AS aguardando
                      FROM preventiva_ordens_planilha WHERE mf IS NOT NULL GROUP BY plano, mf, tipo_manutencao"""):
        if r['plano'] and _mf_num(r['plano'].split('-')[-1]) == num:
            existentes[r['plano']] = {'tipo': r['tipo_manutencao'], 'total': r['n'], 'aguardando': r['aguardando']}
    tipos_catalogo = [t for t in PERIODICIDADES
                      if t in {_tipo_normalizado(p.get('tipo_manutencao')) for p in _planos_catalogo_para(equip)}]
    resposta = {
        'ok': True,
        'mf': equip['codigo'], 'descricao_maquina': equip['nome'] or '', 'setor': equip['setor'] or '',
        'familia': equip['familia'] or '', 'grupo': equip['grupo'] or '',
        'mf_descricao': f"{equip['codigo']} - {equip['nome'] or ''}".strip(' -'),
        'tipos_catalogo': tipos_catalogo, 'planos_existentes': existentes,
    }
    if tipo in tipos_catalogo:
        plano_gut = _planos_catalogo_para(equip, tipo)[0]
        resposta['plano'] = f"{PERIODICIDADES[tipo][2]}-MF{num}"
        resposta['gut'] = _dados_plano(plano_gut, tipo)
    return jsonify(resposta)


@preventiva_bp.route('/ordens-planilha/nova', methods=['POST'])
@login_required
def nova_preventiva():
    _ensure_ordens_planilha_table()
    d = request.get_json(silent=True) or {}
    equip = _equipamento_por_mf(d.get('mf'))
    tipo = _tipo_normalizado(d.get('tipo_manutencao'))
    if not equip:
        return jsonify({'ok': False, 'erro': 'Escolha um MF cadastrado.'}), 400
    if tipo not in PERIODICIDADES:
        return jsonify({'ok': False, 'erro': 'Escolha o tipo (periodicidade).'}), 400
    planos_gut = _planos_catalogo_para(equip, tipo)
    if not planos_gut:
        return jsonify({'ok': False, 'erro': 'Não há plano na GUT deste tipo para a família/grupo do MF.'}), 400
    # Serviços e NRs vêm sempre do catálogo da GUT (não do que foi digitado na tela).
    d = dict(d, **{k: v for k, v in _dados_plano(planos_gut[0], tipo).items()
                   if k in ('servico_mecanico', 'servico_eletrico', 'nr_mecanica', 'nr_eletrica')})
    d.pop('mecanico', None); d.pop('eletricista', None); d.pop('observacao', None)
    try:
        primeira = datetime.strptime(str(d.get('data_programada') or '')[:10], '%Y-%m-%d')
        ate = datetime.strptime(str(d.get('programar_ate') or '')[:10], '%Y-%m-%d')
    except ValueError:
        return jsonify({'ok': False, 'erro': 'Informe a data da primeira preventiva e até quando programar.'}), 400
    if ate < primeira:
        return jsonify({'ok': False, 'erro': '"Programar até" precisa ser depois da primeira data.'}), 400
    datas = _datas_programadas(primeira, tipo, ate)
    num = _mf_num(equip['codigo'])
    plano = (str(d.get('plano') or '').strip() or f"{PERIODICIDADES[tipo][2]}-MF{num}")[:60]
    try:
        tolerancia = int(d.get('tolerancia_dias') or TOLERANCIA_PADRAO[tipo])
    except (TypeError, ValueError):
        tolerancia = TOLERANCIA_PADRAO[tipo]
    campo = lambda k: (str(d.get(k) or '').strip() or None)
    import sqlite3
    import time as _time
    agora = now()
    db = get_db()
    ultimo_erro = None
    # Transação exclusiva: numeração de O.S./origem e gravação juntas (dois usuários ao mesmo
    # tempo não pegam o mesmo número). Se o banco estiver ocupado pelas sincronizações, tenta de novo.
    for tentativa in range(6):
        try:
            if db.in_transaction:
                db.commit()
            db.execute('BEGIN IMMEDIATE')
            # Linhas criadas no sistema têm origem_linha negativa: a importação da planilha não as apaga.
            menor = db.execute("SELECT MIN(origem_linha) FROM preventiva_ordens_planilha").fetchone()[0] or 0
            proxima_origem = min(0, menor) - 1
            proxima_os = _proxima_os_preventiva(db)
            _inserir_ocorrencias(db, datas, proxima_origem, proxima_os, equip, plano, tipo, tolerancia, campo, agora)
            db.commit()
            ultimo_erro = None
            break
        except sqlite3.OperationalError as exc:
            if db.in_transaction:
                db.rollback()
            ultimo_erro = exc
            if 'locked' not in str(exc).lower() and 'busy' not in str(exc).lower():
                current_app.logger.exception('Falha ao criar preventiva %s', plano)
                return jsonify({'ok': False, 'erro': f'Não foi possível gravar a preventiva: {exc}'}), 500
            _time.sleep(1.5 * (tentativa + 1))
        except Exception as exc:
            if db.in_transaction:
                db.rollback()
            current_app.logger.exception('Falha ao criar preventiva %s', plano)
            return jsonify({'ok': False, 'erro': f'Não foi possível gravar a preventiva: {exc}'}), 500
    if ultimo_erro is not None:
        current_app.logger.warning('Criar preventiva %s: %s', plano, ultimo_erro)
        return jsonify({'ok': False, 'erro': 'O banco de dados está ocupado agora (sincronização em andamento). '
                                             'Nada foi gravado. Clique em "Criar preventiva" de novo em alguns segundos.'}), 503
    try:
        log_audit('preventiva_ordens_planilha', None, 'criar', campo='plano',
                  valor_novo=f"{plano} ({len(datas)} ocorrências)", usuario_id=session.get('user_id'))
    except Exception:  # auditoria não pode desfazer o que já foi gravado
        current_app.logger.exception('Falha ao registrar auditoria da preventiva %s', plano)
    return jsonify({'ok': True, 'plano': plano, 'criadas': len(datas),
                    'meses': [_mes_previsto(x, tipo) for x in datas],
                    'os': [str(proxima_os + n) for n in range(len(datas))]})


def _inserir_ocorrencias(db, datas, proxima_origem, proxima_os, equip, plano, tipo, tolerancia, campo, agora):
    if True:
        for n, data in enumerate(datas):
            db.execute("""INSERT INTO preventiva_ordens_planilha
                (origem_linha, mf, descricao_maquina, setor, plano, servico_mecanico, servico_eletrico,
                 nr_eletrica, nr_mecanica, data_programada, tipo_manutencao, status, tolerancia_dias,
                 mecanico, eletricista, mes_previsto, situacao, os_impressa, familia, grupo,
                 importado_em, mf_descricao, observacao, os)
                VALUES (?,?,?,?,?,?,?,?,?,?,?,'Aguardando',?,?,?,?,'ATIVO',0,?,?,?,?,?,?)""",
                (proxima_origem - n, equip['codigo'], equip['nome'], equip['setor'], plano,
                 campo('servico_mecanico'), campo('servico_eletrico'), campo('nr_eletrica'), campo('nr_mecanica'),
                 data.strftime('%Y-%m-%d') if n == 0 else None, tipo, tolerancia,
                 campo('mecanico'), campo('eletricista'), _mes_previsto(data, tipo),
                 equip['familia'], equip['grupo'], agora,
                 f"{equip['codigo']} - {equip['nome'] or ''}".strip(' -'), campo('observacao'),
                 str(proxima_os + n)))


def _proxima_os_preventiva(db=None):
    """Próximo número de O.S. preventiva: continua a sequência (maior O.S. já usada + 1)."""
    maior = 0
    sql = "SELECT os FROM preventiva_ordens_planilha WHERE COALESCE(TRIM(os),'')<>''"
    linhas = db.execute(sql).fetchall() if db is not None else query(sql)
    for row in linhas:
        nums = re.findall(r'\d+', str(row[0]))
        if nums:
            maior = max(maior, int(nums[-1]))
    return maior + 1


def _reprogramar_seguintes(ordem_antes, ordem_depois):
    """Ao mudar a data de uma preventiva, recalcula o mês previsto dela e das seguintes que estão aguardando."""
    tipo = _tipo_normalizado(ordem_depois.get('tipo_manutencao'))
    base_txt = ordem_depois.get('data_reprogramacao') or ordem_depois.get('data_programada')
    if tipo not in PERIODICIDADES or not ordem_depois.get('plano') or not base_txt:
        return 0
    try:
        base = datetime.strptime(str(base_txt)[:10], '%Y-%m-%d')
    except ValueError:
        return 0
    ref = str(ordem_antes.get('mes_previsto') or ordem_antes.get('data_programada') or '')[:10]
    seguintes = query("""SELECT id FROM preventiva_ordens_planilha
                         WHERE plano=? AND id<>? AND LOWER(TRIM(COALESCE(status,'')))='aguardando'
                           AND COALESCE(mes_previsto,'') > ?
                         ORDER BY mes_previsto, id""", (ordem_depois['plano'], ordem_depois['id'], ref))
    meses, dias, _ = PERIODICIDADES[tipo]
    db = get_db()
    db.execute("UPDATE preventiva_ordens_planilha SET mes_previsto=? WHERE id=?",
               (_mes_previsto(base, tipo), ordem_depois['id']))
    for n, row in enumerate(seguintes, start=1):
        d = base + timedelta(days=dias * n) if dias else _somar_meses(base, meses * n)
        db.execute("UPDATE preventiva_ordens_planilha SET mes_previsto=? WHERE id=?", (_mes_previsto(d, tipo), row['id']))
    db.commit()
    return len(seguintes)


def _itens_checklist(texto):
    """Linhas do plano viram itens de verificação (mesma regra da impressão em lote)."""
    itens = []
    for linha in str(texto or '').splitlines():
        linha = re.sub(r'\(\s*\)', '', linha)
        linha = re.sub(r'^[\s\-•*]+', '', linha)
        linha = re.sub(r'[\s;,.]+$', '', linha).strip()
        if not linha or re.match(r'^plano\s*:', linha, re.I) or re.match(r'^n[ãa]o se aplica$', linha, re.I) or linha.endswith(':'):
            continue
        itens.append(linha)
    return itens


def _data_br(valor):
    m = re.match(r'^(\d{4})-(\d{2})-(\d{2})', str(valor or ''))
    return f'{m.group(3)}/{m.group(2)}/{m.group(1)}' if m else str(valor or '')


def _navegador_pdf():
    for caminho in (
        os.environ.get('SCREW_CHROME_PATH') or '',
        r'C:\Program Files\Google\Chrome\Application\chrome.exe',
        r'C:\Program Files (x86)\Google\Chrome\Application\chrome.exe',
        r'C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe',
        r'C:\Program Files\Microsoft\Edge\Application\msedge.exe',
    ):
        if caminho and os.path.isfile(caminho):
            return caminho
    return None


@preventiva_bp.route('/ordens-planilha/<int:ordem_id>/os.pdf')
@login_required
def imprimir_ordem_planilha(ordem_id):
    """Uma O.S. preventiva em PDF (A4, 2 páginas), no modelo da O.S. em papel."""
    import shutil
    import subprocess
    import tempfile
    from io import BytesIO
    from flask import send_file

    _ensure_ordens_planilha_table()
    linha = query('SELECT * FROM preventiva_ordens_planilha WHERE id=?', (ordem_id,), one=True)
    if not linha:
        return 'Preventiva não encontrada', 404
    o = dict(linha)
    contexto = dict(
        o=o,
        equipamento=o.get('mf_descricao') or ' - '.join(x for x in (o.get('mf'), o.get('descricao_maquina')) if x),
        data_os=_data_br(o.get('data_reprogramacao') or o.get('data_programada') or o.get('mes_previsto')),
        observacao=str(o.get('observacao') or '').strip(),
        partes=[
            {'nome': 'ELÉTRICA', 'quem': 'ELETRICISTA', 'adjetivo': 'elétrico', 'itens': _itens_checklist(o.get('servico_eletrico'))},
            {'nome': 'MECÂNICA', 'quem': 'MECÂNICO', 'adjetivo': 'mecânico', 'itens': _itens_checklist(o.get('servico_mecanico'))},
        ],
    )
    nome = re.sub(r'[^\w.-]+', '_', f"OS_{o.get('os') or ordem_id}_{o.get('mf') or ''}").strip('_') + '.pdf'
    navegador = _navegador_pdf()
    if not navegador:
        # Sem navegador no servidor: devolve a página pronta para imprimir/salvar como PDF.
        return render_template('preventiva/os_impressao.html', auto_print=True, **contexto)

    html = render_template('preventiva/os_impressao.html', auto_print=False, **contexto)
    pasta = tempfile.mkdtemp(prefix='os_pdf_')
    try:
        origem = os.path.join(pasta, 'os.html')
        destino = os.path.join(pasta, 'os.pdf')
        with open(origem, 'w', encoding='utf-8') as fh:
            fh.write(html)
        subprocess.run(
            [navegador, '--headless=new', '--disable-gpu', '--no-pdf-header-footer',
             f'--user-data-dir={os.path.join(pasta, "perfil")}', f'--print-to-pdf={destino}',
             'file:///' + origem.replace('\\', '/')],
            capture_output=True, timeout=90,
        )
        if not os.path.isfile(destino) or os.path.getsize(destino) == 0:
            return render_template('preventiva/os_impressao.html', auto_print=True, **contexto)
        with open(destino, 'rb') as fh:
            conteudo = fh.read()
    except (OSError, subprocess.SubprocessError):
        return render_template('preventiva/os_impressao.html', auto_print=True, **contexto)
    finally:
        shutil.rmtree(pasta, ignore_errors=True)
    resp = send_file(BytesIO(conteudo), mimetype='application/pdf', download_name=nome, as_attachment=False)
    resp.headers['Cache-Control'] = 'no-store'
    return resp


@preventiva_bp.route('/ordens-planilha/escaneadas')
@login_required
def ordens_planilha_escaneadas():
    """Números de O.S. com PDF escaneado no Drive (a tela consulta a cada minuto)."""
    from modules.preventiva.drive_escaneadas import indice, idade_indice, sincronizar_em_segundo_plano
    sincronizar_em_segundo_plano(se_mais_velho_que=60)
    resp = jsonify({'numeros': sorted(indice().keys()), 'idade_segundos': round(idade_indice())})
    resp.headers['Cache-Control'] = 'no-store'
    return resp


@preventiva_bp.route('/ordens-planilha/<int:ordem_id>/escaneada.pdf')
@login_required
def escaneada_ordem_planilha(ordem_id):
    """PDF escaneado da O.S. preventiva, buscado no Google Drive pelo número da O.S."""
    from io import BytesIO
    from flask import send_file
    from modules.preventiva.drive_escaneadas import arquivo_da_os, baixar, numero_os

    linha = query('SELECT os FROM preventiva_ordens_planilha WHERE id=?', (ordem_id,), one=True)
    if not linha or not linha['os']:
        return 'Esta preventiva não tem número de O.S.', 404
    arquivo = arquivo_da_os(linha['os'])
    if not arquivo:
        return f"O.S. {numero_os(linha['os'])} ainda não foi encontrada na pasta de preventivas escaneadas do Drive.", 404
    try:
        conteudo = baixar(arquivo['id'])
    except Exception as exc:  # rede/Drive fora do ar
        current_app.logger.warning('Falha ao baixar preventiva escaneada %s: %s', arquivo['id'], exc)
        return 'Não foi possível buscar o PDF no Google Drive agora. Tente novamente em instantes.', 502
    resp = send_file(BytesIO(conteudo), mimetype='application/pdf', as_attachment=False,
                     download_name=f"OS_{numero_os(linha['os'])}_escaneada.pdf")
    resp.headers['Cache-Control'] = 'private, max-age=600'
    return resp


@preventiva_bp.route('/gut', methods=['GET', 'POST'])
@login_required
def gut():
    _ensure_gut_table()
    _ensure_ordens_planilha_table()
    if request.method == 'POST':
        gut_id = (request.form.get('gut_id') or '').strip()
        mf = (request.form.get('mf') or '').strip()
        gravidade = (request.form.get('gravidade') or '').strip()
        urgencia = (request.form.get('urgencia') or '').strip()
        tendencia = (request.form.get('tendencia') or '').strip()
        if not gut_id or gravidade not in GUT_GRAVIDADE or urgencia not in GUT_URGENCIA or tendencia not in GUT_TENDENCIA:
            flash('AvaliaÃ§Ã£o GUT invÃ¡lida.', 'error')
        else:
            nota = GUT_GRAVIDADE[gravidade] * GUT_URGENCIA[urgencia] * GUT_TENDENCIA[tendencia]
            execute("""UPDATE gut_avaliacoes
                       SET gravidade=?, urgencia=?, tendencia=?, nota=?, nota_definida=1,
                           atualizado_em=?, atualizado_por=?
                       WHERE id=?""",
                    [gravidade, urgencia, tendencia, nota, now(), session.get('user_id'), gut_id])
            flash(f'AvaliaÃ§Ã£o de {mf} atualizada. Nota GUT: {nota}.', 'success')
        retorno = (request.form.get('retorno') or '').strip()
        if retorno.startswith(url_for('preventiva.gut')):
            return redirect(retorno)
        return redirect(url_for('preventiva.gut'))

    busca = (request.args.get('busca') or '').strip()
    setores_selecionados = [x.strip() for x in request.args.getlist('setor') if x.strip()]
    familias_selecionadas = [x.strip() for x in request.args.getlist('familia') if x.strip()]
    subgrupos_selecionados = [x.strip() for x in request.args.getlist('subgrupo') if x.strip()]
    areas_selecionadas = [x.strip() for x in request.args.getlist('area_responsavel') if x.strip()]
    status_selecionados = [x.strip() for x in request.args.getlist('status') if x.strip()]
    tipos_selecionados = [x.strip() for x in request.args.getlist('tipo') if x.strip()]
    notas_selecionadas = []
    for valor in request.args.getlist('nota'):
        try:
            notas_selecionadas.append(int(valor))
        except (TypeError, ValueError):
            pass
    preventiva = (request.args.get('preventiva') or '').strip().lower()
    if preventiva not in ('com', 'nao_cadastrada', 'sem', 'atencao'):
        preventiva = ''
    gut_mestre_cte = f"""
        WITH equipamentos_mf AS (
            SELECT e.id, e.codigo, e.nome, e.familia, e.grupo, e.area_responsavel,
                   e.status, s.nome AS setor_nome,
                   CAST(REPLACE(REPLACE(UPPER(e.codigo), 'MF', ''), ' ', '') AS INTEGER) AS mf_num,
                   1 AS pos
            FROM equipamentos e
            LEFT JOIN setores s ON s.id=e.setor_id
        ),
        prev_mfs AS (
            SELECT CAST(REPLACE(REPLACE(UPPER(TRIM(mf)), 'MF', ''), ' ', '') AS INTEGER) AS mf_num,
                   COUNT(*) AS total_preventivas
            FROM preventiva_ordens_planilha
            WHERE COALESCE(mf, '') <> ''
            GROUP BY CAST(REPLACE(REPLACE(UPPER(TRIM(mf)), 'MF', ''), ' ', '') AS INTEGER)
        ),
        gut_mestre AS (
            SELECT g.id, COALESCE(em.codigo, g.mf) AS mf,
                   COALESCE(NULLIF(em.nome, ''), g.descricao) AS descricao,
                   COALESCE(em.familia, '') AS familia,
                   COALESCE(em.grupo, '') AS subgrupo,
                   COALESCE(em.area_responsavel, '') AS area_responsavel,
                   COALESCE(NULLIF(em.setor_nome, ''), g.setor) AS setor,
                   COALESCE(NULLIF(em.status, ''), 'NÃ£o localizado') AS status,
                   g.gravidade, g.urgencia, g.tendencia, g.nota, g.nota_definida,
                   COALESCE(pm.total_preventivas, 0) AS total_preventivas,
                   CASE
                       WHEN COALESCE(pm.total_preventivas, 0) > 0 AND g.nota_definida=1 AND g.nota >= {GUT_LIMITE_PREVENTIVA} THEN 'Corretiva + Preventiva'
                       WHEN COALESCE(pm.total_preventivas, 0) > 0 THEN 'Preventiva'
                       WHEN g.nota_definida=1 AND g.nota >= {GUT_LIMITE_PREVENTIVA} THEN 'Corretiva + Preventiva'
                       ELSE 'Corretiva'
                   END AS tipo_manutencao_gut,
                   g.atualizado_em, g.atualizado_por
            FROM gut_avaliacoes g
            LEFT JOIN equipamentos_mf em ON em.id=g.equipamento_id
            LEFT JOIN prev_mfs pm ON pm.mf_num=COALESCE(em.mf_num, CAST(REPLACE(REPLACE(UPPER(g.mf), 'MF', ''), ' ', '') AS INTEGER))
        )
    """
    escopo_filtros = " WHERE 1=1"
    escopo_args = []
    if preventiva == 'com':
        escopo_filtros += " AND nota_definida=1 AND nota>=?"
        escopo_args.append(GUT_LIMITE_PREVENTIVA)
    elif preventiva == 'nao_cadastrada':
        # Requer preventiva pela GUT, mas não há nenhuma preventiva cadastrada para o MF.
        escopo_filtros += " AND nota_definida=1 AND nota>=? AND total_preventivas=0 AND area_responsavel LIKE '%Manuten%'"
        escopo_args.append(GUT_LIMITE_PREVENTIVA)
    elif preventiva == 'sem':
        escopo_filtros += " AND nota_definida=1 AND nota<?"
        escopo_args.append(GUT_LIMITE_PREVENTIVA)
    elif preventiva == 'atencao':
        escopo_filtros += " AND nota_definida=0"

    def opcoes_do_escopo(coluna):
        return query(gut_mestre_cte +
                     f" SELECT DISTINCT {coluna} FROM gut_mestre" + escopo_filtros +
                     f" AND COALESCE({coluna},'')<>'' ORDER BY {coluna}", escopo_args)

    sql = gut_mestre_cte + " SELECT * FROM gut_mestre WHERE 1=1"
    args = []
    if busca:
        sql += " AND (mf LIKE ? OR descricao LIKE ? OR setor LIKE ? OR familia LIKE ? OR subgrupo LIKE ? OR area_responsavel LIKE ? OR status LIKE ? OR tipo_manutencao_gut LIKE ?)"
        termo = f'%{busca}%'; args.extend([termo] * 8)
    for coluna, valores in [('setor', setores_selecionados), ('familia', familias_selecionadas),
                            ('subgrupo', subgrupos_selecionados), ('area_responsavel', areas_selecionadas),
                            ('status', status_selecionados), ('tipo_manutencao_gut', tipos_selecionados),
                            ('nota', notas_selecionadas)]:
        if valores:
            marcadores = ','.join('?' for _ in valores)
            sql += f" AND {coluna} IN ({marcadores})"
            args.extend(valores)
    if preventiva == 'com':
        sql += " AND nota_definida=1 AND nota>=?"; args.append(GUT_LIMITE_PREVENTIVA)
    elif preventiva == 'nao_cadastrada':
        # Só equipamentos da área Manutenção (X – Manutenção); Pintura/Laminação ficam de fora.
        sql += " AND nota_definida=1 AND nota>=? AND total_preventivas=0 AND area_responsavel LIKE '%Manuten%'"; args.append(GUT_LIMITE_PREVENTIVA)
    elif preventiva == 'sem':
        sql += " AND nota_definida=1 AND nota<?"; args.append(GUT_LIMITE_PREVENTIVA)
    elif preventiva == 'atencao':
        sql += " AND nota_definida=0"
    sql += " ORDER BY nota_definida ASC, nota DESC, mf"
    avaliacoes = query(sql, args)
    setores = opcoes_do_escopo('setor')
    familias_opcoes = opcoes_do_escopo('familia')
    subgrupos_opcoes = opcoes_do_escopo('subgrupo')
    areas_opcoes = opcoes_do_escopo('area_responsavel')
    status_opcoes = opcoes_do_escopo('status')
    tipos_opcoes = opcoes_do_escopo('tipo_manutencao_gut')
    notas_opcoes = opcoes_do_escopo('nota')
    total = query(gut_mestre_cte + " SELECT COUNT(*) AS n FROM gut_mestre", one=True)['n']
    totais_preventiva = query(gut_mestre_cte + """ SELECT
        SUM(CASE WHEN nota_definida=1 AND nota>=? THEN 1 ELSE 0 END) AS com_preventiva,
        SUM(CASE WHEN nota_definida=1 AND nota>=? AND total_preventivas=0 AND area_responsavel LIKE '%Manuten%' THEN 1 ELSE 0 END) AS nao_cadastrada,
        SUM(CASE WHEN nota_definida=1 AND nota<? THEN 1 ELSE 0 END) AS sem_preventiva,
        SUM(CASE WHEN nota_definida=0 THEN 1 ELSE 0 END) AS atencao
        FROM gut_mestre""",
        (GUT_LIMITE_PREVENTIVA, GUT_LIMITE_PREVENTIVA, GUT_LIMITE_PREVENTIVA), one=True)
    response = make_response(render_template(
        'preventiva/gut.html', avaliacoes=avaliacoes, setores=setores, total=total,
        busca=busca, setores_selecionados=setores_selecionados,
        familias_selecionadas=familias_selecionadas,
        subgrupos_selecionados=subgrupos_selecionados,
        areas_selecionadas=areas_selecionadas,
        status_selecionados=status_selecionados,
        tipos_selecionados=tipos_selecionados,
        notas_selecionadas=notas_selecionadas,
        familias_opcoes=familias_opcoes, subgrupos_opcoes=subgrupos_opcoes,
        areas_opcoes=areas_opcoes, status_opcoes=status_opcoes,
        tipos_opcoes=tipos_opcoes, notas_opcoes=notas_opcoes,
        preventiva=preventiva,
        com_preventiva=totais_preventiva['com_preventiva'] or 0,
        nao_cadastrada=totais_preventiva['nao_cadastrada'] or 0,
        sem_preventiva=totais_preventiva['sem_preventiva'] or 0,
        atencao=totais_preventiva['atencao'] or 0))
    response.headers['Cache-Control'] = 'no-store, no-cache, must-revalidate, max-age=0'
    response.headers['Pragma'] = 'no-cache'
    response.headers['Expires'] = '0'
    return response


def calcular_proxima_data(ultima_data_str, intervalo_dias):
    """Retorna prÃ³xima data como string YYYY-MM-DD."""
    if ultima_data_str:
        try:
            ultima = datetime.strptime(ultima_data_str[:10], '%Y-%m-%d')
        except ValueError:
            ultima = datetime.now()
    else:
        ultima = datetime.now()
    return (ultima + timedelta(days=intervalo_dias)).strftime('%Y-%m-%d')


@preventiva_bp.route('/materiais')
@login_required
def materiais():
    _ensure_ordens_planilha_table()
    _ensure_materiais_indexes()
    busca = request.args.get('q', '').strip()
    setores_selecionados = [x.strip() for x in request.args.getlist('setor') if x.strip()]
    statuses_selecionados = [x.strip() for x in request.args.getlist('status') if x.strip()]
    areas_selecionadas = [x.strip() for x in request.args.getlist('area') if x.strip()]
    sql = """
        WITH prev_mfs AS (
            SELECT UPPER(TRIM(mf)) as mf_key,
                   MIN(TRIM(mf)) as mf,
                   MAX(descricao_maquina) as descricao_maquina,
                   MAX(setor) as setor_planilha,
                   COUNT(DISTINCT plano) as total_planos,
                   SUM(CASE WHEN LOWER(COALESCE(status,'')) IN ('realizado','realizada','concluido','concluida','validada') THEN 0 ELSE 1 END) as pendentes
            FROM preventiva_ordens_planilha
            WHERE COALESCE(mf, '') <> ''
            GROUP BY UPPER(TRIM(mf))
        )
        SELECT e.id,
               COALESCE(e.codigo, p.mf) as codigo,
               COALESCE(e.nome, p.descricao_maquina) as nome,
               COALESCE(e.fabrica, '') as fabrica,
               COALESCE(e.area_responsavel, '') as area_responsavel,
               COALESCE(s.nome, p.setor_planilha) as setor_nome,
               COALESCE(NULLIF(e.status, ''), 'nao_localizado') as status,
               p.total_planos,
               COALESCE(mat.total_materiais, 0) as total_materiais
        FROM prev_mfs p
        LEFT JOIN equipamentos e ON UPPER(TRIM(e.codigo)) = p.mf_key
        LEFT JOIN setores s ON s.id = e.setor_id
        LEFT JOIN (
            SELECT equipamento_id, COUNT(DISTINCT peca_id) as total_materiais
            FROM pecas_equipamentos
            GROUP BY equipamento_id
        ) mat ON mat.equipamento_id = e.id
        WHERE 1=1
    """
    args = []

    filtro = get_user_filtro()
    if filtro and filtro['tipo'] in ('lider', 'lider_executor'):
        cl, fa = sql_setor_filter(filtro, alias='e')
        sql += cl
        args += fa

    if busca:
        like = f"%{busca}%"
        sql += """ AND (
            p.mf LIKE ? OR COALESCE(e.codigo, '') LIKE ? OR COALESCE(e.nome, p.descricao_maquina, '') LIKE ?
            OR COALESCE(p.descricao_maquina, '') LIKE ? OR COALESCE(s.nome, p.setor_planilha, '') LIKE ?
            OR COALESCE(p.setor_planilha, '') LIKE ? OR COALESCE(e.fabrica, '') LIKE ?
            OR COALESCE(e.area_responsavel, '') LIKE ?
        )"""
        args.extend([like, like, like, like, like, like, like, like])
    if setores_selecionados:
        sql += f" AND TRIM(COALESCE(s.nome, p.setor_planilha, '')) IN ({','.join('?' for _ in setores_selecionados)})"
        args.extend(setores_selecionados)
    if statuses_selecionados:
        sql += f" AND TRIM(COALESCE(NULLIF(e.status, ''), 'nao_localizado')) IN ({','.join('?' for _ in statuses_selecionados)})"
        args.extend(statuses_selecionados)
    if areas_selecionadas:
        sql += f" AND TRIM(COALESCE(e.area_responsavel, '')) IN ({','.join('?' for _ in areas_selecionadas)})"
        args.extend(areas_selecionadas)

    sql += """
        ORDER BY COALESCE(e.codigo, p.mf) COLLATE NOCASE
    """
    maquinas = query(sql, args)
    filtros_base = """
        WITH prev_mfs AS (
            SELECT UPPER(TRIM(mf)) as mf_key, MAX(setor) as setor_planilha,
                   SUM(CASE WHEN LOWER(COALESCE(status,'')) IN ('realizado','realizada','concluido','concluida','validada') THEN 0 ELSE 1 END) as pendentes
            FROM preventiva_ordens_planilha
            WHERE COALESCE(mf, '') <> ''
            GROUP BY UPPER(TRIM(mf))
        )
        SELECT DISTINCT TRIM(COALESCE(s.nome, p.setor_planilha, '')) as setor,
               TRIM(COALESCE(e.area_responsavel, '')) as area,
               TRIM(COALESCE(NULLIF(e.status, ''), 'nao_localizado')) as status
        FROM prev_mfs p
        LEFT JOIN equipamentos e ON UPPER(TRIM(e.codigo)) = p.mf_key
        LEFT JOIN setores s ON s.id = e.setor_id
    """
    opcoes = query(filtros_base)
    setores = sorted({x['setor'] for x in opcoes if x['setor']})
    areas = sorted({x['area'] for x in opcoes if x['area']})
    statuses = sorted({x['status'] for x in opcoes if x['status']})
    return render_template('preventiva/materiais.html', maquinas=maquinas, busca=busca,
                           setores_selecionados=setores_selecionados,
                           statuses_selecionados=statuses_selecionados,
                           areas_selecionadas=areas_selecionadas,
                           setores=setores, statuses=statuses, areas=areas)

@preventiva_bp.route('/materiais/<int:eid>', methods=['GET', 'POST'])
@role_required('admin', 'manutencao', 'sgq')
def materiais_selecionar(eid):
    _ensure_materiais_indexes()
    equipamento = query("""
        SELECT e.*, s.nome as setor_nome
        FROM equipamentos e
        LEFT JOIN setores s ON s.id = e.setor_id
        WHERE e.id=?
    """, (eid,), one=True)
    if not equipamento:
        flash('MF nao encontrada.', 'danger')
        return redirect(url_for('preventiva.materiais'))

    if request.method == 'POST':
        peca_ids = [pid for pid in request.form.getlist('peca_ids[]') if str(pid).isdigit()]
        execute("DELETE FROM pecas_equipamentos WHERE equipamento_id=?", (eid,))
        for pid in peca_ids:
            quantidade_raw = (request.form.get(f'quantidade_prev_{pid}') or '1').replace(',', '.').strip()
            try:
                quantidade_prev = float(quantidade_raw or 1)
            except ValueError:
                quantidade_prev = 1
            if quantidade_prev <= 0:
                quantidade_prev = 1
            execute(
                """INSERT OR IGNORE INTO pecas_equipamentos
                   (peca_id, equipamento_id, quantidade_prev) VALUES (?,?,?)""",
                (int(pid), eid, quantidade_prev)
            )
        log_audit('pecas_equipamentos', eid, 'selecionar_materiais_preventiva', usuario_id=session.get('user_id'))
        flash('Materiais da preventiva atualizados.', 'success')
        return redirect(url_for('preventiva.materiais', q=equipamento['codigo']))

    sync = _sincronizar_estoque_externo()
    pecas = query("""
        SELECT p.*,
               CASE WHEN pe.equipamento_id IS NULL THEN 0 ELSE 1 END as selecionada,
               COALESCE(pe.quantidade_prev, 1) as quantidade_prev
        FROM pecas p
        LEFT JOIN pecas_equipamentos pe ON pe.peca_id = p.id AND pe.equipamento_id = ?
        WHERE p.ativo = 1
        ORDER BY p.nome COLLATE NOCASE
    """, (eid,))
    planos = query("""
        SELECT DISTINCT plano as nome,
               tipo_manutencao as tipo_gatilho,
               COALESCE(data_reprogramacao, data_programada) as proxima_execucao_data,
               NULL as proxima_execucao_horas
        FROM preventiva_ordens_planilha
        WHERE UPPER(TRIM(mf)) = UPPER(TRIM(?))
        ORDER BY plano
    """, (equipamento['codigo'],))
    return render_template(
        'preventiva/materiais_selecionar.html',
        equipamento=equipamento,
        pecas=pecas,
        planos=planos,
        sync=sync
    )


@preventiva_bp.route('/materiais/<int:eid>/lista')
@login_required
def materiais_lista_json(eid):
    _ensure_materiais_indexes()
    equipamento = query("""
        SELECT e.id, e.codigo, e.nome, s.nome as setor_nome
        FROM equipamentos e
        LEFT JOIN setores s ON s.id = e.setor_id
        WHERE e.id=?
    """, (eid,), one=True)
    if not equipamento:
        return jsonify({'ok': False, 'erro': 'MF nao encontrada.'}), 404

    pecas = query("""
        SELECT p.codigo_ref, p.nome, p.unidade, p.observacoes,
               COALESCE(pe.quantidade_prev, 1) as quantidade_prev
        FROM pecas_equipamentos pe
        JOIN pecas p ON p.id = pe.peca_id
        WHERE pe.equipamento_id = ? AND p.ativo = 1
        ORDER BY p.nome COLLATE NOCASE
    """, (eid,))

    def _local_da_peca(observacoes):
        match = re.search(r'(?:^|\|)\s*Local:\s*([^|]+)', str(observacoes or ''), re.I)
        return match.group(1).strip() if match else '-'

    return jsonify({
        'ok': True,
        'equipamento': {
            'codigo': equipamento['codigo'],
            'nome': equipamento['nome'],
            'setor': equipamento['setor_nome'] or 'Sem setor',
        },
        'materiais': [{
            'codigo': p['codigo_ref'] or '-',
            'nome': p['nome'],
            'quantidade': p['quantidade_prev'] or 1,
            'unidade': p['unidade'] or 'un',
            'local': _local_da_peca(p['observacoes']),
        } for p in pecas]
    })

@preventiva_bp.route('/')
@login_required
def lista():
    eq_id = request.args.get('eq_id', '')
    fabrica = request.args.get('fabrica', '')

    sql = """
        SELECT pp.*, e.codigo, e.nome as eq_nome, e.fabrica, s.nome as setor_nome,
               c.nome as executor_nome,
               (SELECT MAX(h.horas) FROM horimetro_leituras h WHERE h.equipamento_id=e.id) as horas_atuais,
               (SELECT GROUP_CONCAT(e2.codigo || ' â€“ ' || e2.nome, ' | ')
                FROM planos_equipamentos pe2
                JOIN equipamentos e2 ON e2.id=pe2.equipamento_id
                WHERE pe2.plano_id=pp.id AND pe2.equipamento_id != pp.equipamento_id
               ) as extra_eq_nomes
        FROM planos_preventivos pp
        JOIN equipamentos e ON e.id=pp.equipamento_id
        LEFT JOIN setores s ON s.id=e.setor_id
        LEFT JOIN colaboradores c ON c.id=pp.executor_id
        WHERE pp.ativo=1
    """
    args = []
    if eq_id:
        sql += """ AND (pp.equipamento_id=?
                        OR pp.id IN (SELECT plano_id FROM planos_equipamentos WHERE equipamento_id=?))"""
        args.extend([eq_id, eq_id])
    if fabrica:
        sql += " AND e.fabrica=?"
        args.append(fabrica)

    filtro = get_user_filtro()
    if filtro:
        if filtro['tipo'] == 'lider':
            cl, fa = sql_setor_filter(filtro)
        elif filtro['tipo'] == 'executor':
            cl, fa = sql_executor_filter(filtro)
        elif filtro['tipo'] == 'lider_executor':
            cl, fa = sql_lider_executor_filter(filtro)
        else:
            cl, fa = '', []
        sql += cl; args += fa

    mes_atual_str = str(datetime.now().month)
    sql += """ AND (pp.meses_ativos IS NULL OR (',' || pp.meses_ativos || ',') LIKE ('%,' || ? || ',%'))"""
    args.append(mes_atual_str)

    sql += """ ORDER BY e.fabrica, e.codigo,
        CASE pp.tipo_gatilho WHEN 'tempo' THEN 0 ELSE 1 END,
        COALESCE(pp.intervalo_dias,  99999),
        COALESCE(pp.intervalo_horas, 99999),
        pp.nome"""

    planos = query(sql, args)

    # Agrupar planos por equipamento preservando a ordem
    from collections import OrderedDict
    grupos = OrderedDict()
    for p in planos:
        eid = p['equipamento_id']
        if eid not in grupos:
            grupos[eid] = {
                'equipamento_id': eid,
                'codigo': p['codigo'],
                'eq_nome': p['eq_nome'],
                'fabrica': p['fabrica'],
                'setor_nome': p['setor_nome'],
                'planos': []
            }
        grupos[eid]['planos'].append(p)
    planos_agrupados = list(grupos.values())
    total_planos = len(planos)

    # Enriquecer planos de horÃ­metro/duplo com previsÃ£o de horas
    h_cache = {}
    for grupo in planos_agrupados:
        novos = []
        for p in grupo['planos']:
            pd = dict(p)
            if pd.get('tipo_gatilho') in ('horimetro', 'duplo'):
                cache_key = (pd['equipamento_id'], pd.get('proxima_execucao_horas'))
                if cache_key not in h_cache:
                    h_cache[cache_key] = get_horimetro_info(
                        pd['equipamento_id'],
                        plano_ultima_horas=pd.get('ultima_execucao_horas'),
                        plano_ultima_data=pd.get('ultima_execucao_data'),
                        proxima_horas=pd.get('proxima_execucao_horas'),
                        intervalo_horas=pd.get('intervalo_horas'),
                    )
                pd['h_info'] = h_cache[cache_key]
            novos.append(pd)
        grupo['planos'] = novos

    if filtro and filtro['tipo'] == 'lider' and filtro['setor_ids']:
        ph = ','.join('?' * len(filtro['setor_ids']))
        equipamentos = query(
            f"SELECT * FROM equipamentos WHERE status='ativo' AND setor_id IN ({ph}) ORDER BY fabrica, codigo",
            filtro['setor_ids'])
    else:
        equipamentos = query("SELECT * FROM equipamentos WHERE status='ativo' ORDER BY fabrica, codigo")

    return render_template('preventiva/lista.html',
                           planos_agrupados=planos_agrupados, total_planos=total_planos,
                           equipamentos=equipamentos,
                           eq_id=eq_id, fabrica=fabrica, hoje=datetime.now().strftime('%Y-%m-%d'),
                           filtro=filtro)


@preventiva_bp.route('/novo', methods=['GET', 'POST'])
@role_required('admin', 'manutencao', 'sgq')
def novo():
    equipamentos = query("""
        SELECT e.*, s.nome as setor_nome FROM equipamentos e
        LEFT JOIN setores s ON s.id=e.setor_id
        WHERE e.status='ativo' ORDER BY e.fabrica, e.codigo
    """)
    colaboradores = query("SELECT * FROM colaboradores WHERE ativo=1 ORDER BY nome")
    if request.method == 'POST':
        eq_id = request.form['equipamento_id']
        nome = request.form['nome'].strip()
        tipo_gatilho = request.form['tipo_gatilho']
        intervalo_dias = request.form.get('intervalo_dias') or None
        intervalo_horas = request.form.get('intervalo_horas') or None
        ultima_exec_data = request.form.get('ultima_execucao_data') or None
        ultima_exec_horas = request.form.get('ultima_execucao_horas') or None
        descricao = request.form.get('descricao', '').strip() or None
        executor_ids = request.form.getlist('executor_ids[]')
        executor_id = executor_ids[0] if executor_ids else None  # primeiro como primÃ¡rio

        # Calcular prÃ³xima execuÃ§Ã£o
        proxima_data = None
        if tipo_gatilho in ('tempo', 'duplo') and intervalo_dias:
            proxima_data = calcular_proxima_data(ultima_exec_data, int(intervalo_dias))

        proxima_horas = None
        if tipo_gatilho in ('horimetro', 'duplo') and intervalo_horas:
            if ultima_exec_horas:
                proxima_horas = float(ultima_exec_horas) + float(intervalo_horas)
            else:
                ultima_leitura = query(
                    "SELECT MAX(horas) as h FROM horimetro_leituras WHERE equipamento_id=?",
                    (eq_id,), one=True
                )
                h_atual = ultima_leitura['h'] or 0 if ultima_leitura else 0
                proxima_horas = h_atual + float(intervalo_horas)

        manut_ext = 1 if request.form.get('manutencao_externa') else 0
        fornecedor = request.form.get('fornecedor', '').strip() or None
        sazonal = request.form.get('sazonal') == '1'
        meses_raw = request.form.getlist('meses_ativos[]')
        meses_ativos = ','.join(sorted(meses_raw, key=int)) if sazonal and meses_raw else None

        pid = execute(
            """INSERT INTO planos_preventivos
               (equipamento_id, nome, descricao, tipo_gatilho, intervalo_dias,
                intervalo_horas, ultima_execucao_data, ultima_execucao_horas,
                proxima_execucao_data, proxima_execucao_horas,
                executor_id, manutencao_externa, fornecedor, meses_ativos,
                ativo, criado_em, criado_por)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,1,?,?)""",
            (eq_id, nome, descricao, tipo_gatilho,
             int(intervalo_dias) if intervalo_dias else None,
             float(intervalo_horas) if intervalo_horas else None,
             ultima_exec_data,
             float(ultima_exec_horas) if ultima_exec_horas else None,
             proxima_data, proxima_horas,
             executor_id, manut_ext, fornecedor, meses_ativos, now(), session['user_id'])
        )

        # Salvar executores na tabela junction
        execute("DELETE FROM plano_executores WHERE plano_id=?", (pid,))
        for eid in executor_ids:
            if eid:
                execute("INSERT OR IGNORE INTO plano_executores (plano_id, colaborador_id) VALUES (?,?)",
                        (pid, int(eid)))

        # Salvar equipamentos vinculados (primÃ¡rio + extras)
        execute("DELETE FROM planos_equipamentos WHERE plano_id=?", (pid,))
        execute("INSERT OR IGNORE INTO planos_equipamentos (plano_id, equipamento_id) VALUES (?,?)",
                (pid, int(eq_id)))
        for xid in request.form.getlist('equipamento_ids_extra[]'):
            if xid and int(xid) != int(eq_id):
                execute("INSERT OR IGNORE INTO planos_equipamentos (plano_id, equipamento_id) VALUES (?,?)",
                        (pid, int(xid)))

        # Salvar checklist
        itens = request.form.getlist('checklist[]')
        for ordem, item in enumerate(itens):
            if item.strip():
                execute(
                    "INSERT INTO plano_checklist (plano_id, item, ordem) VALUES (?,?,?)",
                    (pid, item.strip(), ordem)
                )

        # Se o plano usa horÃ­metro, garantir que o equipamento esteja marcado como controla_horimetro
        if tipo_gatilho in ('horimetro', 'duplo'):
            execute("UPDATE equipamentos SET controla_horimetro=1 WHERE id=?", (eq_id,))
            # Registrar leitura de horÃ­metro caso tenha sido informada a Ãºltima execuÃ§Ã£o
            if ultima_exec_horas and ultima_exec_data:
                existente = query(
                    "SELECT id FROM horimetro_leituras WHERE equipamento_id=? AND horas=?",
                    (eq_id, float(ultima_exec_horas)), one=True
                )
                if not existente:
                    lid = execute(
                        """INSERT INTO horimetro_leituras
                           (equipamento_id, data_leitura, horas, registrado_por, observacao, criado_em)
                           VALUES (?,?,?,?,?,?)""",
                        (eq_id, ultima_exec_data, float(ultima_exec_horas),
                         session['user_id'], f'ReferÃªncia do plano: {nome}', now())
                    )
                    log_audit('horimetro_leituras', lid, 'insert', usuario_id=session['user_id'])

        log_audit('planos_preventivos', pid, 'insert', usuario_id=session['user_id'])
        flash('Plano preventivo criado com sucesso.', 'success')
        return redirect(url_for('preventiva.lista'))
    eq_list = [{'id': e['id'],
                'label': (e['codigo'] or '') + ' â€” ' + (e['nome'] or ''),
                'sub': e['setor_nome'] or e['fabrica'] or ''}
               for e in equipamentos]
    return render_template('preventiva/form.html', plano=None, equipamentos=equipamentos,
                           eq_list=eq_list, colaboradores=colaboradores, executor_ids_sel=[],
                           checklist=[], revisoes=[], eq_extras_sel=[],
                           hoje=datetime.now().strftime('%Y-%m-%d'))


@preventiva_bp.route('/<int:pid>/editar', methods=['GET', 'POST'])
@role_required('admin', 'manutencao', 'sgq')
def editar(pid):
    plano = query("SELECT * FROM planos_preventivos WHERE id=?", (pid,), one=True)
    equipamentos = query("SELECT e.*, s.nome as setor_nome FROM equipamentos e LEFT JOIN setores s ON s.id=e.setor_id WHERE e.status='ativo' ORDER BY e.fabrica, e.codigo")
    colaboradores = query("SELECT * FROM colaboradores WHERE ativo=1 ORDER BY nome")
    checklist = query("SELECT * FROM plano_checklist WHERE plano_id=? ORDER BY ordem", (pid,))
    if not plano:
        flash('Plano nÃ£o encontrado.', 'danger')
        return redirect(url_for('preventiva.lista'))

    # Executores jÃ¡ selecionados
    executor_ids_sel = [r['colaborador_id'] for r in
                        query("SELECT colaborador_id FROM plano_executores WHERE plano_id=?", (pid,))]
    # Fallback: se nÃ£o tem na tabela junction mas tem executor_id legado
    if not executor_ids_sel and plano['executor_id']:
        executor_ids_sel = [plano['executor_id']]

    # Equipamentos extras (excluindo o primÃ¡rio)
    eq_extras_sel = [r['equipamento_id'] for r in
                     query("SELECT equipamento_id FROM planos_equipamentos WHERE plano_id=? AND equipamento_id!=?",
                           (pid, plano['equipamento_id']))]

    # RevisÃ£o vigente do equipamento (nÃ­vel de documento)
    eq_info = query(
        "SELECT id, codigo, nome, revisao_planos FROM equipamentos WHERE id=?",
        (plano['equipamento_id'],), one=True
    )
    eq_revisoes = query("""
        SELECT er.*, u.nome as usuario_nome
        FROM equipamento_revisoes er
        LEFT JOIN usuarios u ON u.id=er.usuario_id
        WHERE er.equipamento_id=? ORDER BY er.revisao DESC
    """, (plano['equipamento_id'],))

    if request.method == 'POST':
        tipo_gatilho = request.form['tipo_gatilho']
        intervalo_dias = request.form.get('intervalo_dias') or None
        intervalo_horas = request.form.get('intervalo_horas') or None
        ultima_exec_data = request.form.get('ultima_execucao_data') or None
        ultima_exec_horas = request.form.get('ultima_execucao_horas') or None

        proxima_data = None
        if tipo_gatilho in ('tempo', 'duplo') and intervalo_dias:
            proxima_data = calcular_proxima_data(ultima_exec_data, int(intervalo_dias))

        proxima_horas = None
        if tipo_gatilho in ('horimetro', 'duplo') and intervalo_horas:
            if ultima_exec_horas:
                proxima_horas = float(ultima_exec_horas) + float(intervalo_horas)
            else:
                ultima_leitura = query(
                    "SELECT MAX(horas) as h FROM horimetro_leituras WHERE equipamento_id=?",
                    (plano['equipamento_id'],), one=True
                )
                h_atual = ultima_leitura['h'] or 0 if ultima_leitura else 0
                proxima_horas = h_atual + float(intervalo_horas)

        executor_ids = request.form.getlist('executor_ids[]')
        executor_id = executor_ids[0] if executor_ids else None

        tempo_est = request.form.get('tempo_estimado_min') or None
        manut_ext = 1 if request.form.get('manutencao_externa') else 0
        fornecedor = request.form.get('fornecedor', '').strip() or None
        sazonal_e = request.form.get('sazonal') == '1'
        meses_raw_e = request.form.getlist('meses_ativos[]')
        meses_ativos_e = ','.join(sorted(meses_raw_e, key=int)) if sazonal_e and meses_raw_e else None

        execute(
            """UPDATE planos_preventivos SET nome=?,descricao=?,tipo_gatilho=?,
               intervalo_dias=?,intervalo_horas=?,ultima_execucao_data=?,ultima_execucao_horas=?,
               proxima_execucao_data=?,proxima_execucao_horas=?,executor_id=?,tempo_estimado_min=?,
               manutencao_externa=?,fornecedor=?,meses_ativos=?,atualizado_em=? WHERE id=?""",
            (request.form['nome'].strip(),
             request.form.get('descricao', '').strip() or None,
             tipo_gatilho,
             int(intervalo_dias) if intervalo_dias else None,
             float(intervalo_horas) if intervalo_horas else None,
             ultima_exec_data,
             float(ultima_exec_horas) if ultima_exec_horas else None,
             proxima_data, proxima_horas, executor_id,
             int(tempo_est) if tempo_est else None,
             manut_ext, fornecedor, meses_ativos_e, now(), pid)
        )

        # Capturar intenÃ§Ã£o de revisÃ£o (executada apÃ³s todas as alteraÃ§Ãµes)
        gerar_revisao = request.form.get('nova_revisao') == '1'
        motivo_revisao = request.form.get('motivo_revisao', '').strip() or None

        # Atualizar executores na junction
        execute("DELETE FROM plano_executores WHERE plano_id=?", (pid,))
        for eid_col in executor_ids:
            if eid_col:
                execute("INSERT OR IGNORE INTO plano_executores (plano_id, colaborador_id) VALUES (?,?)",
                        (pid, int(eid_col)))

        # Atualizar equipamentos vinculados â€” captura existentes antes para detectar novos
        eq_existentes_ids = {r['equipamento_id'] for r in
                             query("SELECT equipamento_id FROM planos_equipamentos WHERE plano_id=?", (pid,))}

        execute("DELETE FROM planos_equipamentos WHERE plano_id=?", (pid,))
        execute("INSERT OR IGNORE INTO planos_equipamentos (plano_id, equipamento_id) VALUES (?,?)",
                (pid, plano['equipamento_id']))
        novos_ids = set()
        for xid in request.form.getlist('equipamento_ids_extra[]'):
            if xid and int(xid) != plano['equipamento_id']:
                xid_int = int(xid)
                execute("INSERT OR IGNORE INTO planos_equipamentos (plano_id, equipamento_id) VALUES (?,?)",
                        (pid, xid_int))
                if xid_int not in eq_existentes_ids:
                    novos_ids.add(xid_int)

        # Cascatear revisÃ£o vigente para equipamentos recÃ©m-vinculados ao plano
        if novos_ids and eq_info['revisao_planos']:
            from modules.preventiva.revisoes import _aplicar_revisao
            rev_vigente = eq_info['revisao_planos']
            for eq_novo_id in novos_ids:
                _aplicar_revisao(eq_novo_id, rev_vigente,
                                 f'VinculaÃ§Ã£o ao plano â€” Rev. {rev_vigente:02d} herdada',
                                 session['user_id'])

        # Atualizar checklist
        execute("DELETE FROM plano_checklist WHERE plano_id=?", (pid,))
        for ordem, item in enumerate(request.form.getlist('checklist[]')):
            if item.strip():
                execute("INSERT INTO plano_checklist (plano_id, item, ordem) VALUES (?,?,?)",
                        (pid, item.strip(), ordem))

        # Salvar revisÃ£o apÃ³s todas as alteraÃ§Ãµes â€” snapshot captura estado final
        if gerar_revisao:
            from modules.preventiva.revisoes import gerar_snapshot
            rev_atual = eq_info['revisao_planos'] or 0
            nova_rev = rev_atual + 1
            snapshot = gerar_snapshot(plano['equipamento_id'], nova_rev)
            execute(
                "UPDATE equipamentos SET revisao_planos=?, atualizado_em=? WHERE id=?",
                (nova_rev, now(), plano['equipamento_id'])
            )
            execute(
                """INSERT INTO equipamento_revisoes
                   (equipamento_id, revisao, motivo, usuario_id, criado_em, conteudo_snapshot)
                   VALUES (?,?,?,?,?,?)""",
                (plano['equipamento_id'], nova_rev, motivo_revisao,
                 session['user_id'], now(), snapshot)
            )

        # Se o plano usa horÃ­metro, garantir que o equipamento esteja marcado como controla_horimetro
        if tipo_gatilho in ('horimetro', 'duplo'):
            execute("UPDATE equipamentos SET controla_horimetro=1 WHERE id=?",
                    (plano['equipamento_id'],))
            # Registrar leitura de horÃ­metro caso tenha sido informada/alterada a Ãºltima execuÃ§Ã£o
            if ultima_exec_horas and ultima_exec_data:
                existente = query(
                    "SELECT id FROM horimetro_leituras WHERE equipamento_id=? AND horas=?",
                    (plano['equipamento_id'], float(ultima_exec_horas)), one=True
                )
                if not existente:
                    lid = execute(
                        """INSERT INTO horimetro_leituras
                           (equipamento_id, data_leitura, horas, registrado_por, observacao, criado_em)
                           VALUES (?,?,?,?,?,?)""",
                        (plano['equipamento_id'], ultima_exec_data, float(ultima_exec_horas),
                         session['user_id'],
                         f'ReferÃªncia do plano: {request.form["nome"].strip()}', now())
                    )
                    log_audit('horimetro_leituras', lid, 'insert', usuario_id=session['user_id'])

        rev_atual_eq = (eq_info['revisao_planos'] or 0) + 1 if gerar_revisao else (eq_info['revisao_planos'] or 0)
        msg = f'Plano atualizado â€” revisÃ£o promovida para Rev. {rev_atual_eq:02d}.' if gerar_revisao else 'Plano atualizado.'
        flash(msg, 'success')
        return redirect(url_for('preventiva.lista'))
    return render_template('preventiva/form.html', plano=plano, equipamentos=equipamentos,
                           colaboradores=colaboradores, executor_ids_sel=executor_ids_sel,
                           checklist=checklist, eq_info=eq_info, eq_revisoes=eq_revisoes,
                           eq_extras_sel=eq_extras_sel,
                           hoje=datetime.now().strftime('%Y-%m-%d'))


def _taxa_diaria_horimetro(eq_id):
    """Retorna a mÃ©dia de horas/dia com base nas Ãºltimas leituras do horÃ­metro."""
    leituras = query("""
        SELECT data_leitura, horas FROM horimetro_leituras
        WHERE equipamento_id=? ORDER BY data_leitura DESC LIMIT 20
    """, (eq_id,))
    if len(leituras) < 2:
        return None
    try:
        d_rec  = datetime.strptime(leituras[0]['data_leitura'][:10],  '%Y-%m-%d').date()
        d_ant  = datetime.strptime(leituras[-1]['data_leitura'][:10], '%Y-%m-%d').date()
        dias   = (d_rec - d_ant).days
        if dias <= 0:
            return None
        taxa = (leituras[0]['horas'] - leituras[-1]['horas']) / dias
        return max(taxa, 0) or None
    except Exception:
        return None


@preventiva_bp.route('/alertas-externos')
@login_required
def alertas_externos():
    hoje = datetime.now().date()
    HORIZONTE = 60

    setor_id  = request.args.get('setor_id',  '', type=str).strip()
    eq_id     = request.args.get('eq_id',     '', type=str).strip()

    # filtros opcionais para injetar no WHERE
    filtro_extra = ''
    params_extra: list = []
    if setor_id:
        filtro_extra += ' AND e.setor_id=?'
        params_extra.append(setor_id)
    if eq_id:
        filtro_extra += ' AND e.id=?'
        params_extra.append(eq_id)

    # RestriÃ§Ã£o de escopo por papel (lÃ­deres veem sÃ³ seus equipamentos/planos)
    filtro_usuario = get_user_filtro()
    if filtro_usuario:
        scope_ids  = filtro_usuario.get('setor_ids') or []
        scope_col  = filtro_usuario.get('colaborador_id')
        partes, scope_params = [], []
        if scope_ids:
            ph = ','.join('?' * len(scope_ids))
            partes.append(f'e.setor_id IN ({ph})')
            scope_params.extend(scope_ids)
        if scope_col:
            partes.append('pp.executor_id = ?')
            scope_params.append(scope_col)
        if partes:
            filtro_extra  += ' AND (' + ' OR '.join(partes) + ')'
            params_extra  += scope_params
        else:
            filtro_extra  += ' AND 1=0'

    # listas para os selects
    setores = query("SELECT id, nome FROM setores WHERE ativo=1 ORDER BY nome")
    equipamentos_ext = query("""
        SELECT DISTINCT e.id, e.nome, e.setor_id
        FROM equipamentos e
        JOIN planos_preventivos pp ON pp.equipamento_id=e.id
        WHERE pp.ativo=1 AND pp.manutencao_externa=1 AND e.status='ativo'
        ORDER BY e.nome
    """)

    # â”€â”€ Por tempo â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
    planos_tempo = query("""
        SELECT pp.*, e.id as eq_id, e.codigo, e.nome as eq_nome,
               e.fabricante, e.modelo, e.numero_serie, e.fabrica,
               s.nome as setor_nome
        FROM planos_preventivos pp
        JOIN equipamentos e ON e.id=pp.equipamento_id
        LEFT JOIN setores s ON s.id=e.setor_id
        WHERE pp.ativo=1 AND pp.manutencao_externa=1
          AND pp.tipo_gatilho IN ('tempo','duplo')
    """ + filtro_extra + """
        ORDER BY pp.proxima_execucao_data NULLS FIRST
    """, params_extra)

    alertas_tempo = []
    for p in planos_tempo:
        row = dict(p)
        if p['proxima_execucao_data']:
            prox = datetime.strptime(p['proxima_execucao_data'][:10], '%Y-%m-%d').date()
            row['dias_restantes'] = (prox - hoje).days
            row['data_prevista']  = prox
        else:
            row['dias_restantes'] = None
            row['data_prevista']  = None
        alertas_tempo.append(row)

    alertas_tempo.sort(key=lambda x: x['dias_restantes'] if x['dias_restantes'] is not None else -9999)

    # â”€â”€ Por horÃ­metro â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
    planos_hora = query("""
        SELECT pp.*, e.id as eq_id, e.codigo, e.nome as eq_nome,
               e.fabricante, e.modelo, e.numero_serie, e.fabrica,
               s.nome as setor_nome,
               (SELECT MAX(h.horas) FROM horimetro_leituras h
                WHERE h.equipamento_id=e.id) as horas_atuais
        FROM planos_preventivos pp
        JOIN equipamentos e ON e.id=pp.equipamento_id
        LEFT JOIN setores s ON s.id=e.setor_id
        WHERE pp.ativo=1 AND pp.manutencao_externa=1
          AND pp.tipo_gatilho IN ('horimetro','duplo')
    """ + filtro_extra, params_extra)

    alertas_hora = []
    for p in planos_hora:
        row = dict(p)
        h_atual = p['horas_atuais'] or 0
        h_prox  = p['proxima_execucao_horas'] or 0
        h_rest  = h_prox - h_atual
        taxa    = _taxa_diaria_horimetro(p['eq_id'])

        row['h_restantes']    = h_rest
        row['taxa_diaria']    = round(taxa, 2) if taxa else None
        row['dias_projetados'] = int(h_rest / taxa) if (taxa and taxa > 0 and h_rest > 0) else (0 if h_rest <= 0 else None)
        alertas_hora.append(row)

    alertas_hora.sort(key=lambda x: x['dias_projetados'] if x['dias_projetados'] is not None else 9999)

    return render_template('preventiva/alertas_externos.html',
                           alertas_tempo=alertas_tempo,
                           alertas_hora=alertas_hora,
                           hoje=hoje,
                           horizonte=HORIZONTE,
                           setores=setores,
                           equipamentos_ext=equipamentos_ext,
                           setor_id=setor_id,
                           eq_id=eq_id)


@preventiva_bp.route('/checklist/<int:cid>/foto', methods=['POST'])
@login_required
def checklist_foto(cid):
    item = query("SELECT * FROM plano_checklist WHERE id=?", (cid,), one=True)
    if not item:
        return jsonify({'ok': False, 'erro': 'Item nÃ£o encontrado'}), 404
    foto = request.files.get('foto')
    if not foto or not foto.filename:
        return jsonify({'ok': False, 'erro': 'Nenhum arquivo enviado'}), 400
    ext = foto.filename.rsplit('.', 1)[-1].lower()
    if ext not in {'jpg', 'jpeg', 'png', 'webp', 'heic', 'heif', 'gif'}:
        return jsonify({'ok': False, 'erro': 'Formato nÃ£o suportado'}), 400
    pasta = os.path.join(current_app.root_path, 'static', 'uploads', 'checklist_ref')
    os.makedirs(pasta, exist_ok=True)
    if item['foto_referencia']:
        old = os.path.join(pasta, item['foto_referencia'])
        if os.path.exists(old):
            os.remove(old)
    nome = f"{uuid.uuid4().hex}.{ext}"
    foto.save(os.path.join(pasta, nome))
    execute("UPDATE plano_checklist SET foto_referencia=? WHERE id=?", (nome, cid))
    return jsonify({'ok': True, 'url': f"/static/uploads/checklist_ref/{nome}"})


@preventiva_bp.route('/vencer')
@login_required
def vencer():
    """Tela 'Preventivas a Vencer' â€” lista o que estÃ¡ vencido ou prÃ³ximo."""
    hoje = datetime.now().date()
    horizonte = hoje + timedelta(days=30)

    filtro = get_user_filtro()

    def _build_vencer_sql(base_where, base_args):
        sql, args = base_where, list(base_args)
        if filtro:
            if filtro['tipo'] == 'lider':
                cl, fa = sql_setor_filter(filtro)
            elif filtro['tipo'] == 'executor':
                cl, fa = sql_executor_filter(filtro)
            elif filtro['tipo'] == 'lider_executor':
                cl, fa = sql_lider_executor_filter(filtro)
            else:
                cl, fa = '', []
            sql += cl; args += fa
        return sql, args

    _saz_sql = " AND (pp.meses_ativos IS NULL OR (',' || pp.meses_ativos || ',') LIKE ('%,' || ? || ',%'))"
    _mes_str = str(hoje.month)

    # Por tempo
    sql_t, args_t = _build_vencer_sql(
        """SELECT pp.*, e.codigo, e.nome as eq_nome, e.fabrica, s.nome as setor_nome,
               c.nome as executor_nome
        FROM planos_preventivos pp
        JOIN equipamentos e ON e.id=pp.equipamento_id
        LEFT JOIN setores s ON s.id=e.setor_id
        LEFT JOIN colaboradores c ON c.id=pp.executor_id
        WHERE pp.tipo_gatilho IN ('tempo','duplo') AND pp.ativo=1
          AND e.status='ativo'
          AND (pp.intervalo_dias IS NULL OR pp.intervalo_dias > 7)
          AND (pp.proxima_execucao_data IS NULL
               OR DATE(pp.proxima_execucao_data,'start of month','+1 month','-1 day') <= ?)""" + _saz_sql,
        (horizonte.strftime('%Y-%m-%d'), _mes_str))
    por_tempo = query(sql_t, args_t)

    # Por horÃ­metro
    sql_h, args_h = _build_vencer_sql(
        """SELECT pp.*, e.codigo, e.nome as eq_nome, e.fabrica, s.nome as setor_nome,
               (SELECT MAX(h.horas) FROM horimetro_leituras h WHERE h.equipamento_id=e.id) as horas_atuais
        FROM planos_preventivos pp
        JOIN equipamentos e ON e.id=pp.equipamento_id
        LEFT JOIN setores s ON s.id=e.setor_id
        WHERE pp.tipo_gatilho IN ('horimetro','duplo') AND pp.ativo=1
          AND e.status='ativo'
          AND pp.proxima_execucao_horas IS NOT NULL""" + _saz_sql, (_mes_str,))
    por_horimetro = query(sql_h, args_h)
    alertas_hora = []
    for p in por_horimetro:
        if p['horas_atuais'] is None:
            continue
        h_atual = p['horas_atuais'] or 0
        h_prox  = p['proxima_execucao_horas'] or 0
        h_int   = p['intervalo_horas'] or 0
        if h_atual >= h_prox - h_int * 0.15:
            row = dict(p)
            row['faltam'] = h_prox - h_atual
            alertas_hora.append(row)

    os_abertas = {r['plano_preventivo_id'] for r in
                  query("SELECT DISTINCT plano_preventivo_id FROM ordens_servico WHERE status NOT IN ('validada') AND plano_preventivo_id IS NOT NULL")}

    return render_template('preventiva/vencer.html',
                           por_tempo=por_tempo, alertas_hora=alertas_hora,
                           os_abertas=os_abertas, hoje=hoje.strftime('%Y-%m-%d'),
                           horizonte=horizonte.strftime('%d/%m/%Y'), filtro=filtro)


@preventiva_bp.route('/gerar-os', methods=['POST'])
@role_required('admin', 'manutencao', 'lider', 'supervisor', 'gerente', 'sgq')
def gerar_os():
    """Gera OS pendentes para planos vencidos/a vencer."""
    ids_planos = request.form.getlist('planos[]')
    if not ids_planos:
        flash('Nenhum plano selecionado.', 'warning')
        return redirect(url_for('preventiva.vencer'))

    from modules.os.routes import proximo_numero, registrar_historico
    geradas = 0
    for pid in ids_planos:
        plano = query("""
            SELECT pp.*, e.setor_id,
                   (SELECT id FROM setores WHERE id=e.setor_id) as setor_valido
            FROM planos_preventivos pp
            JOIN equipamentos e ON e.id=pp.equipamento_id
            WHERE pp.id=?
        """, (pid,), one=True)
        if not plano:
            continue

        # Verificar se jÃ¡ existe OS aberta para este plano
        ja_existe = query(
            "SELECT id FROM ordens_servico WHERE plano_preventivo_id=? AND status NOT IN ('validada')",
            (pid,), one=True
        )
        if ja_existe:
            continue

        numero = proximo_numero()
        oid = execute(
            """INSERT INTO ordens_servico
               (numero, equipamento_id, tipo, prioridade, descricao,
                data_abertura, status, plano_preventivo_id, criado_em, criado_por)
               VALUES (?,?,'preventiva','normal',?,?,'aberta',?,?,?)""",
            (numero, plano['equipamento_id'],
             f"ManutenÃ§Ã£o preventiva â€” {plano['nome']}",
             datetime.now().strftime('%Y-%m-%d'),
             int(pid), now(), session['user_id'])
        )
        registrar_historico(oid, None, 'aberta', session['user_id'], 'Gerada automaticamente pelo plano preventivo')
        log_audit('ordens_servico', oid, 'gerar_preventiva', usuario_id=session['user_id'])
        geradas += 1

    flash(f'{geradas} OS(s) preventiva(s) gerada(s) com sucesso.', 'success')
    return redirect(url_for('os.lista', tipo='preventiva'))


@preventiva_bp.route('/<int:pid>/historico-importar', methods=['GET', 'POST'])
@role_required('admin', 'manutencao', 'sgq')
def historico_importar(pid):
    """Registro retroativo em lote de execuÃ§Ãµes feitas via papel."""
    plano = query("""
        SELECT pp.*, e.codigo, e.nome as eq_nome, e.fabrica, e.id as eq_id,
               s.nome as setor_nome
        FROM planos_preventivos pp
        JOIN equipamentos e ON e.id=pp.equipamento_id
        LEFT JOIN setores s ON s.id=e.setor_id
        WHERE pp.id=?
    """, (pid,), one=True)
    if not plano:
        flash('Plano nÃ£o encontrado.', 'danger')
        return redirect(url_for('preventiva.lista'))

    colaboradores = query("SELECT id, nome FROM colaboradores WHERE ativo=1 ORDER BY nome")

    if request.method == 'POST':
        datas       = request.form.getlist('data_execucao[]')
        descricoes  = request.form.getlist('descricao[]')
        executores  = request.form.getlist('executor_id[]')
        leit_horas  = request.form.getlist('leitura_horimetro[]')

        # Montar linhas vÃ¡lidas (pelo menos a data Ã© obrigatÃ³ria)
        linhas = []
        for i, dt in enumerate(datas):
            dt = dt.strip()
            if not dt:
                continue
            try:
                datetime.strptime(dt, '%Y-%m-%d')
            except ValueError:
                continue
            lh = None
            if i < len(leit_horas) and leit_horas[i].strip():
                try:
                    lh = float(leit_horas[i].strip())
                except ValueError:
                    pass
            linhas.append({
                'data':     dt,
                'descricao': (descricoes[i].strip() if i < len(descricoes) else None) or 'Registro histÃ³rico (papel)',
                'executor': (executores[i] if i < len(executores) and executores[i] else None),
                'leitura_h': lh,
            })

        if not linhas:
            flash('Nenhuma data vÃ¡lida informada.', 'danger')
            return redirect(request.url)

        # Inserir em ordem cronolÃ³gica
        linhas.sort(key=lambda x: x['data'])

        inseridos = 0
        for l in linhas:
            execute(
                """INSERT INTO execucoes_preventivas
                   (plano_id, executor_id, data_execucao, descricao,
                    leitura_horimetro, status, criado_em, criado_por)
                   VALUES (?,?,?,?,?,'validada',?,?)""",
                (pid,
                 int(l['executor']) if l['executor'] else None,
                 l['data'], l['descricao'],
                 l['leitura_h'],
                 now(), session['user_id'])
            )
            # Inserir em horimetro_leituras se horÃ­metro e nÃ£o duplicado
            if plano['tipo_gatilho'] in ('horimetro', 'duplo') and l['leitura_h']:
                dup = query(
                    "SELECT id FROM horimetro_leituras WHERE equipamento_id=? AND horas=? AND data_leitura=?",
                    (plano['eq_id'], l['leitura_h'], l['data']), one=True
                )
                if not dup:
                    execute(
                        """INSERT INTO horimetro_leituras
                           (equipamento_id, data_leitura, horas, registrado_por, observacao, criado_em)
                           VALUES (?,?,?,?,?,?)""",
                        (plano['eq_id'], l['data'], l['leitura_h'],
                         session['user_id'], f'ImportaÃ§Ã£o histÃ³rica â€” {plano["nome"]}', now())
                    )
            inseridos += 1

        # Recalcular ultima_execucao e proxima a partir do MAX de todas as execuÃ§Ãµes do plano
        ultima = query("""
            SELECT data_execucao, leitura_horimetro
            FROM execucoes_preventivas
            WHERE plano_id=? AND status='validada'
            ORDER BY data_execucao DESC, id DESC
            LIMIT 1
        """, (pid,), one=True)

        nova_ultima_data  = ultima['data_execucao']  if ultima else plano['ultima_execucao_data']
        nova_ultima_horas = ultima['leitura_horimetro'] if ultima else plano['ultima_execucao_horas']

        nova_proxima_data  = None
        nova_proxima_horas = None
        if nova_ultima_data and plano['tipo_gatilho'] in ('tempo', 'duplo') and plano['intervalo_dias']:
            nova_proxima_data = calcular_proxima_data(nova_ultima_data, plano['intervalo_dias'])
        if plano['tipo_gatilho'] in ('horimetro', 'duplo') and plano['intervalo_horas']:
            max_h = query("""
                SELECT MAX(leitura_horimetro) as h
                FROM execucoes_preventivas
                WHERE plano_id=? AND leitura_horimetro IS NOT NULL AND status='validada'
            """, (pid,), one=True)
            if max_h and max_h['h']:
                nova_ultima_horas  = max_h['h']
                nova_proxima_horas = max_h['h'] + plano['intervalo_horas']

        execute(
            """UPDATE planos_preventivos
               SET ultima_execucao_data=?, ultima_execucao_horas=?,
                   proxima_execucao_data=?, proxima_execucao_horas=?,
                   atualizado_em=?
               WHERE id=?""",
            (nova_ultima_data, nova_ultima_horas,
             nova_proxima_data, nova_proxima_horas,
             now(), pid)
        )

        log_audit('execucoes_preventivas', pid, 'historico_importar', usuario_id=session['user_id'])
        flash(f'{inseridos} execuÃ§Ã£o(Ãµes) histÃ³rica(s) importada(s) com sucesso.', 'success')
        return redirect(url_for('preventiva.execucoes',
                                eq_id=plano['eq_id'], plano_id=pid, status='validada'))

    # ExecuÃ§Ãµes jÃ¡ existentes para referÃªncia
    exec_existentes = query("""
        SELECT ep.id, ep.data_execucao, ep.leitura_horimetro, ep.descricao,
               ep.status, c.nome as executor_nome
        FROM execucoes_preventivas ep
        LEFT JOIN colaboradores c ON c.id=ep.executor_id
        WHERE ep.plano_id=?
        ORDER BY ep.data_execucao DESC
    """, (pid,))

    return render_template('preventiva/historico_importar.html',
                           plano=plano, colaboradores=colaboradores,
                           exec_existentes=exec_existentes,
                           hoje=datetime.now().strftime('%Y-%m-%d'))


@preventiva_bp.route('/<int:pid>/desativar', methods=['POST'])
@role_required('admin', 'manutencao', 'sgq')
def desativar(pid):
    plano = query("SELECT equipamento_id FROM planos_preventivos WHERE id=?", (pid,), one=True)
    execute("UPDATE planos_preventivos SET ativo=0, atualizado_em=? WHERE id=?", (now(), pid))
    log_audit('planos_preventivos', pid, 'desativar', usuario_id=session.get('user_id'))
    flash('Plano desativado.', 'info')
    redir = request.form.get('redir')
    if redir == 'editar':
        return redirect(url_for('preventiva.lista'))
    return redirect(url_for('preventiva.lista'))


@preventiva_bp.route('/<int:pid>/excluir', methods=['POST'])
@role_required('admin', 'sgq')
def excluir(pid):
    plano = query("SELECT * FROM planos_preventivos WHERE id=?", (pid,), one=True)
    if not plano:
        flash('Plano nÃ£o encontrado.', 'danger')
        return redirect(url_for('preventiva.lista'))

    eq_id = plano['equipamento_id']

    exec_count = query(
        "SELECT COUNT(*) as n FROM execucoes_preventivas WHERE plano_id=?", (pid,), one=True
    )['n']
    if exec_count > 0:
        flash(
            f'Este plano possui {exec_count} execuÃ§Ã£o(Ãµes) registrada(s) e nÃ£o pode ser excluÃ­do. '
            'Use "Desativar" para preservar o histÃ³rico.',
            'danger'
        )
        return redirect(url_for('preventiva.editar', pid=pid))

    execute("DELETE FROM plano_checklist WHERE plano_id=?", (pid,))
    execute("DELETE FROM plano_executores WHERE plano_id=?", (pid,))
    execute("DELETE FROM planos_equipamentos WHERE plano_id=?", (pid,))
    execute("DELETE FROM plano_revisoes WHERE plano_id=?", (pid,))
    execute("DELETE FROM postergacoes WHERE plano_id=?", (pid,))
    execute("DELETE FROM planos_preventivos WHERE id=?", (pid,))
    log_audit('planos_preventivos', pid, 'delete', usuario_id=session.get('user_id'))
    flash('Plano excluÃ­do permanentemente.', 'warning')
    return redirect(url_for('equipamentos.detalhe', eid=eq_id))


@preventiva_bp.route('/<int:pid>/registrar-execucao', methods=['GET', 'POST'])
@login_required
def registrar_execucao(pid):
    plano = query("""
        SELECT pp.*, e.codigo, e.nome as eq_nome, e.fabrica, s.nome as setor_nome,
               e.senha_acesso,
               c.nome as executor_nome
        FROM planos_preventivos pp
        JOIN equipamentos e ON e.id=pp.equipamento_id
        LEFT JOIN setores s ON s.id=e.setor_id
        LEFT JOIN colaboradores c ON c.id=pp.executor_id
        WHERE pp.id=? AND pp.ativo=1
    """, (pid,), one=True)
    if not plano:
        flash('Plano nÃ£o encontrado.', 'danger')
        return redirect(url_for('preventiva.lista'))

    eq_status = query("SELECT status FROM equipamentos WHERE id=?", (plano['equipamento_id'],), one=True)
    if not eq_status or eq_status['status'] != 'ativo':
        flash('Este equipamento estÃ¡ inativo, fora de uso ou sucateado. NÃ£o Ã© possÃ­vel registrar manutenÃ§Ã£o.', 'warning')
        return redirect(url_for('lider.inicio'))

    # Verificar se o usuÃ¡rio logado Ã© executor designado deste plano
    from modules.auth import get_current_user
    user = get_current_user()
    col_atual = query("SELECT id, nome FROM colaboradores WHERE usuario_id=?", (user['id'],), one=True)
    col_atual_id = col_atual['id'] if col_atual else None

    if not col_atual_id:
        flash(
            'Seu usuÃ¡rio nÃ£o estÃ¡ vinculado a nenhum colaborador. '
            'PeÃ§a ao administrador para fazer o vÃ­nculo em Colaboradores â†’ editar â†’ campo "UsuÃ¡rio do sistema".',
            'danger'
        )
        return redirect(url_for('preventiva.lista'))

    # Planos diÃ¡rios (intervalo_dias <= 7) e "quando necessÃ¡rio" sÃ£o livres: qualquer colaborador pode registrar
    plano_livre = (
        plano['tipo_gatilho'] == 'quando_necessario' or
        (plano['intervalo_dias'] is not None and plano['intervalo_dias'] <= 7)
    )

    if not plano_livre:
        no_executor_primario = (plano['executor_id'] == col_atual_id)
        no_plano_executores  = bool(query(
            "SELECT 1 FROM plano_executores WHERE plano_id=? AND colaborador_id=?",
            (pid, col_atual_id), one=True
        ))
        is_lider_ou_superior = session.get('user_papel') in ('lider', 'supervisor', 'gerente', 'admin', 'manutencao')

        if not (no_executor_primario or no_plano_executores or is_lider_ou_superior):
            flash(
                f'VocÃª ({col_atual["nome"]}) nÃ£o estÃ¡ designado como executor neste plano. '
                'PeÃ§a ao lÃ­der ou administrador para adicionÃ¡-lo na aba de executores do plano de manutenÃ§Ã£o.',
                'danger'
            )
            return redirect(url_for('preventiva.lista'))

    # Bloquear registro de manutenÃ§Ã£o em atraso sem postergaÃ§Ã£o aprovada
    # Atrasada = mÃªs da manutenÃ§Ã£o jÃ¡ passou (mesmo critÃ©rio do painel)
    proxima = plano['proxima_execucao_data'] or ''
    if proxima and proxima[:7] < now()[:7]:
        mes_ref = proxima[:7]
        posterg_aprov = query(
            "SELECT id FROM postergacoes WHERE plano_id=? AND mes_referencia=? AND status='aprovada' LIMIT 1",
            (pid, mes_ref), one=True
        )
        if not posterg_aprov:
            flash(
                'Esta manutenÃ§Ã£o estÃ¡ em atraso. Solicite a postergaÃ§Ã£o pelo Painel do LÃ­der '
                'e aguarde a aprovaÃ§Ã£o da direÃ§Ã£o antes de registrar a execuÃ§Ã£o.',
                'danger'
            )
            return redirect(url_for('lider.painel'))

    checklist = query("SELECT * FROM plano_checklist WHERE plano_id=? ORDER BY ordem", (pid,))
    colaboradores = query("SELECT * FROM colaboradores WHERE ativo=1 ORDER BY nome")
    # Executores designados para este plano (para prÃ©-selecionar no form)
    executores_plano = query("""
        SELECT c.id, c.nome FROM plano_executores pe
        JOIN colaboradores c ON c.id=pe.colaborador_id
        WHERE pe.plano_id=? ORDER BY c.nome
    """, (pid,))

    if request.method == 'POST':
        data_exec = request.form.get('data_execucao') or now()[:10]
        hora_inicio = request.form.get('hora_inicio') or None
        hora_fim = request.form.get('hora_fim') or None
        descricao = request.form.get('descricao', '').strip() or None
        tipo_executante = request.form.get('tipo_executante', 'interno')
        empresa_executante = None
        executor_id = None
        if tipo_executante == 'externo':
            empresa_executante = request.form.get('empresa_executante', '').strip() or None
        else:
            executor_id = request.form.get('executor_id') or plano['executor_id'] or None

        # Salvar fotos opcionais
        fotos_nomes = []
        pasta = os.path.join(current_app.root_path, 'static', 'uploads', 'preventiva')
        os.makedirs(pasta, exist_ok=True)
        for foto in request.files.getlist('fotos[]'):
            if foto and foto.filename:
                ext = foto.filename.rsplit('.', 1)[-1].lower()
                if ext in {'jpg', 'jpeg', 'png', 'gif', 'webp', 'heic', 'heif'}:
                    nome = f"{uuid.uuid4().hex}.{ext}"
                    foto.save(os.path.join(pasta, nome))
                    fotos_nomes.append(nome)
        fotos_str = ','.join(fotos_nomes) if fotos_nomes else None

        # Leitura do horÃ­metro no momento da execuÃ§Ã£o (obrigatÃ³ria para planos por horÃ­metro)
        leitura_h = request.form.get('leitura_horimetro') or None
        leitura_h = float(leitura_h) if leitura_h else None

        eid = execute(
            """INSERT INTO execucoes_preventivas
               (plano_id, executor_id, empresa_executante, data_execucao, hora_inicio, hora_fim,
                descricao, fotos, leitura_horimetro, status, criado_em, criado_por)
               VALUES (?,?,?,?,?,?,?,?,?,'executada',?,?)""",
            (pid, executor_id, empresa_executante, data_exec, hora_inicio, hora_fim,
             descricao, fotos_str, leitura_h, now(), session['user_id'])
        )
        # Atualizar data/horas da Ãºltima execuÃ§Ã£o no plano
        nova_proxima_data = None
        nova_proxima_horas = None
        if plano['tipo_gatilho'] in ('tempo', 'duplo') and plano['intervalo_dias']:
            # Se existe postergaÃ§Ã£o 'unica' aprovada para este plano, usa a data original
            # como Ã¢ncora para calcular a prÃ³xima (assim o ritmo original Ã© preservado)
            post_unica = query("""
                SELECT id, proxima_data_original FROM postergacoes
                WHERE plano_id=? AND status='aprovada' AND escopo='unica'
                  AND proxima_data_original IS NOT NULL
                ORDER BY data_aprovacao DESC LIMIT 1
            """, (pid,), one=True)
            if post_unica and post_unica['proxima_data_original']:
                nova_proxima_data = calcular_proxima_data(
                    post_unica['proxima_data_original'], plano['intervalo_dias']
                )
                execute(
                    "UPDATE postergacoes SET escopo='unica_consumida' WHERE id=?",
                    (post_unica['id'],)
                )
            else:
                nova_proxima_data = calcular_proxima_data(data_exec, plano['intervalo_dias'])
        if plano['tipo_gatilho'] in ('horimetro', 'duplo') and plano['intervalo_horas']:
            if leitura_h:
                nova_proxima_horas = leitura_h + plano['intervalo_horas']
            else:
                leitura = query("SELECT MAX(horas) as h FROM horimetro_leituras WHERE equipamento_id=?",
                                (plano['equipamento_id'],), one=True)
                h_atual = leitura['h'] or 0 if leitura else 0
                nova_proxima_horas = h_atual + plano['intervalo_horas']
        execute(
            """UPDATE planos_preventivos SET ultima_execucao_data=?, ultima_execucao_horas=?,
               proxima_execucao_data=?, proxima_execucao_horas=?, atualizado_em=? WHERE id=?""",
            (data_exec, leitura_h, nova_proxima_data, nova_proxima_horas, now(), pid)
        )
        # Salvar leitura de horÃ­metro para qualquer plano, quando informada
        if leitura_h:
            existente = query(
                "SELECT id FROM horimetro_leituras WHERE equipamento_id=? AND horas=? AND data_leitura=?",
                (plano['equipamento_id'], leitura_h, data_exec), one=True
            )
            if not existente:
                lid = execute(
                    """INSERT INTO horimetro_leituras
                       (equipamento_id, data_leitura, horas, registrado_por, observacao, criado_em)
                       VALUES (?,?,?,?,?,?)""",
                    (plano['equipamento_id'], data_exec, leitura_h,
                     session['user_id'], f'ExecuÃ§Ã£o preventiva: {plano["nome"]}', now())
                )
                log_audit('horimetro_leituras', lid, 'insert', usuario_id=session['user_id'])

        log_audit('execucoes_preventivas', eid, 'insert', usuario_id=session['user_id'])
        flash('ExecuÃ§Ã£o registrada. Aguardando validaÃ§Ã£o do lÃ­der.', 'success')
        return redirect(url_for('lider.inicio'))

    # Leitura atual do horÃ­metro (referÃªncia para o executor preencher o campo)
    ult = query("SELECT MAX(horas) as h FROM horimetro_leituras WHERE equipamento_id=?",
                (plano['equipamento_id'],), one=True)
    h_atual_ref = ult['h'] if ult else None

    return render_template('preventiva/registrar_execucao.html',
                           plano=plano, checklist=checklist,
                           colaboradores=colaboradores,
                           executores_plano=executores_plano,
                           h_atual=h_atual_ref,
                           hoje=datetime.now().strftime('%Y-%m-%d'))


@preventiva_bp.route('/<int:pid>/nr12-conferencia', methods=['POST'])
@login_required
def nr12_conferencia_registrar(pid):
    """Registra a ConferÃªncia NR12 independentemente da execuÃ§Ã£o do plano."""
    plano = query("SELECT * FROM planos_preventivos WHERE id=? AND ativo=1", (pid,), one=True)
    if not plano:
        flash('Plano nÃ£o encontrado.', 'danger')
        return redirect(url_for('preventiva.lista'))

    _campos = ['sinalizacao', 'sistemas_protecoes', 'placa_nr12',
               'id_botoes', 'proc_seguranca', 'terra']
    _vals = {c: request.form.get(f'nr12_{c}', '').strip() for c in _campos}
    _obs  = {c: request.form.get(f'nr12_{c}_obs', '').strip() for c in _campos}
    data_conf = request.form.get('nr12conf_data', '').strip() or now()[:10]

    if not any(v in ('OK', 'NOK') for v in _vals.values()):
        flash('Nenhum item da ConferÃªncia NR12 foi selecionado.', 'warning')
        return redirect(url_for('preventiva.registrar_execucao', pid=pid))

    _labels = {
        'sinalizacao':       'SinalizaÃ§Ã£o de seguranÃ§a',
        'sistemas_protecoes':'Sistemas e proteÃ§Ãµes de seguranÃ§a',
        'placa_nr12':        'Placa NR12',
        'id_botoes':         'ID BotÃµes',
        'proc_seguranca':    'Proc. de seguranÃ§a',
        'terra':             'Terra',
    }
    erros = [_labels[c] for c in _campos if _vals[c] == 'NOK' and not _obs[c]]
    if erros:
        flash('ConferÃªncia NR12: campo(s) NOK sem observaÃ§Ã£o â€” ' + ', '.join(erros) + '.', 'danger')
        return redirect(url_for('preventiva.registrar_execucao', pid=pid))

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
        VALUES (?,?,NULL,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
    """, (
        plano['equipamento_id'], pid, data_conf,
        _vals['sinalizacao'],        _obs['sinalizacao'] or None,
        _vals['sistemas_protecoes'], _obs['sistemas_protecoes'] or None,
        _vals['placa_nr12'],         _obs['placa_nr12'] or None,
        _vals['id_botoes'],          _obs['id_botoes'] or None,
        _vals['proc_seguranca'],     _obs['proc_seguranca'] or None,
        _vals['terra'],              _obs['terra'] or None,
        session['user_id'], now()
    ))


# â”€â”€ Configurar Executores â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

@preventiva_bp.route('/configurar-executores')
@role_required('admin', 'sgq')
def configurar_executores():
    from collections import OrderedDict

    fabrica_sel  = request.args.get('fabrica',  '')
    setor_id_sel = request.args.get('setor_id', '', type=str)
    eq_id_sel    = request.args.get('eq_id',    '', type=str)

    sql = """
        SELECT pp.id as plano_id, pp.nome as plano_nome,
               pp.descricao as plano_descricao,
               pp.intervalo_dias, pp.intervalo_horas, pp.tipo_gatilho,
               pp.manutencao_externa,
               e.id as eq_id, e.codigo, e.nome as eq_nome,
               e.fabrica, e.setor_id,
               s.nome as setor_nome
        FROM planos_preventivos pp
        JOIN equipamentos e ON e.id = pp.equipamento_id
        LEFT JOIN setores s ON s.id = e.setor_id
        WHERE pp.ativo = 1
    """
    args = []
    filtro = get_user_filtro()
    if filtro and filtro['tipo'] == 'lider':
        cl, fa = sql_setor_filter(filtro)
        sql += cl; args += fa
    if fabrica_sel:
        sql += " AND e.fabrica = ?"
        args.append(fabrica_sel)
    if setor_id_sel:
        sql += " AND e.setor_id = ?"
        args.append(int(setor_id_sel))
    if eq_id_sel:
        sql += " AND e.id = ?"
        args.append(int(eq_id_sel))
    sql += " ORDER BY s.nome NULLS LAST, e.codigo, pp.intervalo_dias NULLS LAST, pp.nome"

    planos = query(sql, args)

    plano_ids = [p['plano_id'] for p in planos]
    exec_por_plano = {}
    if plano_ids:
        ph = ','.join('?' * len(plano_ids))
        rows = query(f"""
            SELECT pe.plano_id, c.id as colab_id, c.nome as colab_nome
            FROM plano_executores pe
            JOIN colaboradores c ON c.id = pe.colaborador_id
            WHERE pe.plano_id IN ({ph})
            ORDER BY c.nome
        """, plano_ids)
        for r in rows:
            exec_por_plano.setdefault(r['plano_id'], []).append(
                {'id': r['colab_id'], 'nome': r['colab_nome']}
            )

    # Agrupar por setor â†’ equipamento
    setores_map = OrderedDict()
    for p in planos:
        s_key = p['setor_id'] or 0
        s_nome = p['setor_nome'] or 'Sem setor'
        eq_key = p['eq_id']

        if s_key not in setores_map:
            setores_map[s_key] = {
                'setor_id': s_key,
                'setor_nome': s_nome,
                'fabrica': p['fabrica'],
                'equipamentos': OrderedDict(),
            }
        eq_map = setores_map[s_key]['equipamentos']
        if eq_key not in eq_map:
            eq_map[eq_key] = {
                'eq_id': eq_key,
                'codigo': p['codigo'],
                'eq_nome': p['eq_nome'],
                'planos': [],
            }
        pd = dict(p)
        pd['executores'] = exec_por_plano.get(p['plano_id'], [])
        eq_map[eq_key]['planos'].append(pd)

    setores_list = []
    for sdata in setores_map.values():
        s = dict(sdata)
        s['equipamentos'] = list(sdata['equipamentos'].values())
        setores_list.append(s)

    # Dropdowns de filtro
    fabricas = query(
        "SELECT DISTINCT fabrica FROM equipamentos WHERE status='ativo' ORDER BY fabrica"
    )
    setores_args = []
    setores_sql = "SELECT id, nome, fabrica FROM setores WHERE ativo=1"
    if fabrica_sel:
        setores_sql += " AND fabrica=?"
        setores_args.append(fabrica_sel)
    setores_sql += " ORDER BY nome"
    setores_dd = query(setores_sql, setores_args)

    eqs_args = []
    eqs_sql = "SELECT id, codigo, nome, setor_id FROM equipamentos WHERE status='ativo'"
    if fabrica_sel:
        eqs_sql += " AND fabrica=?"
        eqs_args.append(fabrica_sel)
    if setor_id_sel:
        eqs_sql += " AND setor_id=?"
        eqs_args.append(int(setor_id_sel))
    eqs_sql += " ORDER BY codigo"
    eqs_dd = query(eqs_sql, eqs_args)

    # Checklist por plano
    checklist_por_plano = {}
    if plano_ids:
        ph = ','.join('?' * len(plano_ids))
        cl_rows = query(
            f"SELECT plano_id, item FROM plano_checklist WHERE plano_id IN ({ph}) ORDER BY plano_id, ordem",
            plano_ids
        )
        for c in cl_rows:
            checklist_por_plano.setdefault(c['plano_id'], []).append(c['item'])

    # Embutir checklist em cada plano e sanitizar descricao
    for sdata in setores_map.values():
        for eq in sdata['equipamentos'].values():
            for p in eq['planos']:
                p['checklist'] = checklist_por_plano.get(p['plano_id'], [])
                desc = p.get('plano_descricao') or ''
                p['plano_descricao'] = '' if str(desc).strip() in ('', 'None') else desc

    colaboradores = query("SELECT id, nome FROM colaboradores WHERE ativo=1 ORDER BY nome")
    sem_executor  = sum(1 for p in planos if not exec_por_plano.get(p['plano_id']))

    return render_template(
        'preventiva/configurar_executores.html',
        setores_list=setores_list,
        colaboradores=colaboradores,
        fabricas=fabricas,
        setores_dd=setores_dd,
        eqs_dd=eqs_dd,
        fabrica_sel=fabrica_sel,
        setor_id_sel=setor_id_sel,
        eq_id_sel=eq_id_sel,
        total_planos=len(planos),
        sem_executor=sem_executor,
        total_setores=len(setores_list),
    )


@preventiva_bp.route('/configurar-executores/api/add', methods=['POST'])
@role_required('admin', 'sgq')
def configurar_executores_add():
    from flask import jsonify
    plano_id = request.form.get('plano_id', type=int)
    colab_id = request.form.get('colaborador_id', type=int)
    if not plano_id or not colab_id:
        return jsonify({'ok': False, 'error': 'Dados invÃ¡lidos'}), 400
    try:
        execute(
            "INSERT OR IGNORE INTO plano_executores (plano_id, colaborador_id) VALUES (?,?)",
            (plano_id, colab_id)
        )
        execute(
            "UPDATE planos_preventivos SET executor_id=? WHERE id=? AND executor_id IS NULL",
            (colab_id, plano_id)
        )
        colab = query("SELECT id, nome FROM colaboradores WHERE id=?", (colab_id,), one=True)
        return jsonify({'ok': True, 'id': colab['id'], 'nome': colab['nome']})
    except Exception as exc:
        return jsonify({'ok': False, 'error': str(exc)}), 500


@preventiva_bp.route('/configurar-executores/api/replicar', methods=['POST'])
@role_required('admin', 'sgq')
def configurar_executores_replicar():
    from flask import jsonify
    eq_origem_id = request.form.get('eq_origem_id', type=int)
    eq_destino_ids = request.form.getlist('eq_destino_ids[]', type=int)
    if not eq_origem_id or not eq_destino_ids:
        return jsonify({'ok': False, 'error': 'Dados invÃ¡lidos'}), 400
    try:
        # Planos origem com seus executores
        planos_origem = query("""
            SELECT pp.id as plano_id, pp.nome,
                   pe.colaborador_id
            FROM planos_preventivos pp
            JOIN plano_executores pe ON pe.plano_id = pp.id
            WHERE pp.equipamento_id = ? AND pp.ativo = 1
        """, (eq_origem_id,))

        if not planos_origem:
            return jsonify({'ok': False, 'error': 'Nenhum executor configurado no equipamento de origem'}), 400

        copiados = 0
        ignorados = 0
        for eq_dest_id in eq_destino_ids:
            # Planos destino indexados por nome
            planos_dest = query("""
                SELECT id as plano_id, nome
                FROM planos_preventivos
                WHERE equipamento_id = ? AND ativo = 1
            """, (eq_dest_id,))
            dest_por_nome = {p['nome']: p['plano_id'] for p in planos_dest}

            for origem in planos_origem:
                plano_dest_id = dest_por_nome.get(origem['nome'])
                if not plano_dest_id:
                    ignorados += 1
                    continue
                colab_id = origem['colaborador_id']
                existing = query(
                    "SELECT 1 FROM plano_executores WHERE plano_id=? AND colaborador_id=?",
                    (plano_dest_id, colab_id), one=True
                )
                if not existing:
                    execute(
                        "INSERT INTO plano_executores (plano_id, colaborador_id) VALUES (?,?)",
                        (plano_dest_id, colab_id)
                    )
                    execute(
                        "UPDATE planos_preventivos SET executor_id=? WHERE id=? AND executor_id IS NULL",
                        (colab_id, plano_dest_id)
                    )
                    copiados += 1

        return jsonify({'ok': True, 'copiados': copiados, 'ignorados': ignorados})
    except Exception as exc:
        return jsonify({'ok': False, 'error': str(exc)}), 500


@preventiva_bp.route('/configurar-executores/api/del', methods=['POST'])
@role_required('admin', 'sgq')
def configurar_executores_del():
    from flask import jsonify
    plano_id = request.form.get('plano_id', type=int)
    colab_id = request.form.get('colaborador_id', type=int)
    if not plano_id or not colab_id:
        return jsonify({'ok': False, 'error': 'Dados invÃ¡lidos'}), 400
    try:
        execute(
            "DELETE FROM plano_executores WHERE plano_id=? AND colaborador_id=?",
            (plano_id, colab_id)
        )
        plan = query(
            "SELECT executor_id FROM planos_preventivos WHERE id=?", (plano_id,), one=True
        )
        if plan and plan['executor_id'] == colab_id:
            remaining = query(
                "SELECT colaborador_id FROM plano_executores WHERE plano_id=? LIMIT 1",
                (plano_id,), one=True
            )
            new_exec = remaining['colaborador_id'] if remaining else None
            execute(
                "UPDATE planos_preventivos SET executor_id=? WHERE id=?",
                (new_exec, plano_id)
            )
        return jsonify({'ok': True})
    except Exception as exc:
        return jsonify({'ok': False, 'error': str(exc)}), 500
    log_audit('nr12_conferencias', conf_id, 'insert', usuario_id=session['user_id'])
    flash('ConferÃªncia NR12 registrada com sucesso.', 'success')
    return redirect(url_for('preventiva.lista'))


@preventiva_bp.route('/execucao/<int:exec_id>/editar', methods=['POST'])
@role_required('admin')
def execucao_editar(exec_id):
    ep = query("SELECT * FROM execucoes_preventivas WHERE id=?", (exec_id,), one=True)
    if not ep:
        flash('ExecuÃ§Ã£o nÃ£o encontrada.', 'danger')
        return redirect(url_for('preventiva.execucoes'))
    data_exec   = request.form.get('data_execucao', '').strip() or ep['data_execucao']
    status      = request.form.get('status', ep['status'])
    descricao   = request.form.get('descricao', '').strip() or None
    leitura_raw = request.form.get('leitura_horimetro', '').strip()
    leitura_h   = float(leitura_raw) if leitura_raw else None
    if status not in ('executada', 'validada', 'reprovada'):
        status = ep['status']
    execute(
        "UPDATE execucoes_preventivas SET data_execucao=?, status=?, descricao=?, leitura_horimetro=? WHERE id=?",
        (data_exec, status, descricao, leitura_h, exec_id)
    )
    log_audit('execucoes_preventivas', exec_id, 'update', usuario_id=session['user_id'])
    flash('Registro de execuÃ§Ã£o atualizado.', 'success')
    return redirect(request.referrer or url_for('preventiva.execucoes'))


@preventiva_bp.route('/execucao/<int:exec_id>/excluir', methods=['POST'])
@role_required('admin')
def execucao_excluir(exec_id):
    ep = query("SELECT * FROM execucoes_preventivas WHERE id=?", (exec_id,), one=True)
    if not ep:
        flash('ExecuÃ§Ã£o nÃ£o encontrada.', 'danger')
        return redirect(url_for('preventiva.execucoes'))
    execute("DELETE FROM execucoes_preventivas WHERE id=?", (exec_id,))
    log_audit('execucoes_preventivas', exec_id, 'delete', usuario_id=session['user_id'])
    flash('Registro de execuÃ§Ã£o excluÃ­do.', 'success')
    return redirect(request.referrer or url_for('preventiva.execucoes'))


@preventiva_bp.route('/execucao/<int:exec_id>/validar', methods=['GET', 'POST'])
@role_required('lider', 'supervisor', 'gerente', 'admin', 'sgq')
def validar_execucao(exec_id):
    from modules.auth import get_current_user
    execucao = query("""
        SELECT ep.*, pp.nome as plano_nome, pp.equipamento_id,
               e.codigo, e.nome as eq_nome,
               c.nome as executor_nome
        FROM execucoes_preventivas ep
        JOIN planos_preventivos pp ON pp.id=ep.plano_id
        JOIN equipamentos e ON e.id=pp.equipamento_id
        LEFT JOIN colaboradores c ON c.id=ep.executor_id
        WHERE ep.id=?
    """, (exec_id,), one=True)
    if not execucao:
        flash('ExecuÃ§Ã£o nÃ£o encontrada.', 'danger')
        return redirect(url_for('lider.painel'))
    if execucao['status'] != 'executada':
        flash('Esta execuÃ§Ã£o jÃ¡ foi processada.', 'warning')
        return redirect(url_for('lider.painel'))

    if request.method == 'POST':
        decisao = request.form.get('decisao')
        observacao = request.form.get('observacao', '').strip()
        user = get_current_user()
        lider_col = query("SELECT id FROM colaboradores WHERE usuario_id=?", (user['id'],), one=True)
        lider_id = lider_col['id'] if lider_col else None

        if decisao == 'aprovar':
            execute(
                """UPDATE execucoes_preventivas SET status='validada',
                   lider_validador_id=?, data_validacao=? WHERE id=?""",
                (lider_id, now()[:10], exec_id)
            )
            flash('ExecuÃ§Ã£o validada com sucesso.', 'success')
        elif decisao == 'reprovar':
            if not observacao:
                flash('Informe o motivo da reprovaÃ§Ã£o.', 'danger')
                return redirect(request.url)
            execute(
                """UPDATE execucoes_preventivas SET status='reprovada',
                   motivo_reprovacao=?, lider_validador_id=? WHERE id=?""",
                (observacao, lider_id, exec_id)
            )
            flash('ExecuÃ§Ã£o reprovada. Executor deverÃ¡ refazer.', 'warning')

        log_audit('execucoes_preventivas', exec_id, f'validacao_{decisao}', usuario_id=user['id'])
        return redirect(url_for('lider.painel'))

    return render_template('preventiva/validar_execucao.html', execucao=execucao)


@preventiva_bp.route('/execucoes')
@login_required
def execucoes():
    status_f  = request.args.get('status', '')
    eq_id_f   = request.args.get('eq_id', '')
    plano_id_f = request.args.get('plano_id', '')
    busca_f   = request.args.get('busca', '').strip()
    data_ini_f = request.args.get('data_ini', '')
    data_fim_f = request.args.get('data_fim', '')

    sql = """
        SELECT ep.*, pp.nome as plano_nome, pp.id as pp_id, pp.equipamento_id,
               e.codigo, e.nome as eq_nome, e.fabrica,
               c.nome as executor_nome,
               u.nome as validador_nome
        FROM execucoes_preventivas ep
        JOIN planos_preventivos pp ON pp.id=ep.plano_id
        JOIN equipamentos e ON e.id=pp.equipamento_id
        LEFT JOIN colaboradores c ON c.id=ep.executor_id
        LEFT JOIN colaboradores u ON u.id=ep.lider_validador_id
        WHERE 1=1
    """
    args = []
    if status_f:
        sql += " AND ep.status=?"
        args.append(status_f)
    if eq_id_f:
        sql += " AND pp.equipamento_id=?"
        args.append(eq_id_f)
    if plano_id_f:
        sql += " AND ep.plano_id=?"
        args.append(plano_id_f)
    if busca_f:
        sql += " AND (e.codigo LIKE ? OR e.nome LIKE ? OR pp.nome LIKE ?)"
        like = f'%{busca_f}%'
        args.extend([like, like, like])
    if data_ini_f:
        sql += " AND ep.data_execucao >= ?"
        args.append(data_ini_f)
    if data_fim_f:
        sql += " AND ep.data_execucao <= ?"
        args.append(data_fim_f)

    filtro = get_user_filtro()
    if filtro and filtro.get('setor_ids'):
        ph = ','.join('?' * len(filtro['setor_ids']))
        sql += f" AND e.setor_id IN ({ph})"
        args.extend(filtro['setor_ids'])

    sql += " ORDER BY ep.data_execucao DESC, ep.criado_em DESC"
    execucoes_list = query(sql, args)

    # Para o dropdown de planos (filtrado por eq se selecionado)
    if eq_id_f:
        planos_lista = query(
            "SELECT id, nome FROM planos_preventivos WHERE equipamento_id=? AND ativo=1 ORDER BY nome",
            (eq_id_f,)
        )
    else:
        planos_lista = []

    equipamentos_lista = query(
        "SELECT id, codigo, nome FROM equipamentos WHERE status='ativo' ORDER BY codigo"
    )

    return render_template('preventiva/execucoes.html',
                           execucoes=execucoes_list,
                           status_f=status_f, eq_id_f=eq_id_f,
                           plano_id_f=plano_id_f, busca_f=busca_f,
                           data_ini_f=data_ini_f, data_fim_f=data_fim_f,
                           equipamentos_lista=equipamentos_lista,
                           planos_lista=planos_lista)


@preventiva_bp.route('/relatorio-execucoes')
@role_required('admin', 'sgq')
def relatorio_execucoes():
    from datetime import date
    hoje = date.today()
    default_ini = hoje.replace(day=1).isoformat()
    default_fim = hoje.isoformat()

    data_ini = request.args.get('data_ini', default_ini).strip()
    data_fim = request.args.get('data_fim', default_fim).strip()
    setor_id = request.args.get('setor_id', '').strip()
    fabrica  = request.args.get('fabrica', '').strip()
    status_f = request.args.get('status', '').strip()

    sql = """
        SELECT ep.id, ep.data_execucao, ep.status,
               ep.hora_inicio, ep.hora_fim, ep.descricao as obs_execucao,
               pp.nome as plano_nome, pp.intervalo_dias,
               e.codigo as eq_codigo, e.nome as eq_nome, e.fabrica,
               s.nome as setor_nome,
               c.nome as executor_nome
        FROM execucoes_preventivas ep
        JOIN planos_preventivos pp ON pp.id = ep.plano_id
        JOIN equipamentos e ON e.id = pp.equipamento_id
        LEFT JOIN setores s ON s.id = e.setor_id
        LEFT JOIN colaboradores c ON c.id = ep.executor_id
        WHERE 1=1
    """
    args = []
    if data_ini:
        sql += " AND ep.data_execucao >= ?"
        args.append(data_ini)
    if data_fim:
        sql += " AND ep.data_execucao <= ?"
        args.append(data_fim)
    if setor_id:
        sql += " AND e.setor_id = ?"
        args.append(setor_id)
    if fabrica:
        sql += " AND e.fabrica = ?"
        args.append(fabrica)
    if status_f:
        sql += " AND ep.status = ?"
        args.append(status_f)

    sql += " ORDER BY ep.data_execucao DESC, s.nome, e.codigo"
    execucoes_rel = query(sql, args)

    setores_lista = query("SELECT id, nome FROM setores WHERE ativo=1 ORDER BY nome")
    fabricas_lista = query(
        "SELECT DISTINCT fabrica FROM equipamentos WHERE fabrica IS NOT NULL AND fabrica != '' ORDER BY fabrica"
    )

    return render_template('preventiva/relatorio_execucoes.html',
                           execucoes=execucoes_rel,
                           setores_lista=setores_lista,
                           fabricas_lista=fabricas_lista,
                           data_ini=data_ini, data_fim=data_fim,
                           setor_id=setor_id, fabrica=fabrica,
                           status_f=status_f)








