"""Camada de banco de dados â€” SQLite com trilha de auditoria"""
import sqlite3
import os
import time
from datetime import datetime
from flask import g, current_app

DATABASE = os.path.join(os.path.dirname(os.path.dirname(__file__)), 'manutencao.db')


def _open_connection():
    db = sqlite3.connect(
        DATABASE, timeout=60, detect_types=sqlite3.PARSE_DECLTYPES
    )
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA busy_timeout = 60000")
    db.execute("PRAGMA foreign_keys = ON")
    # O modo de journal e uma propriedade global do arquivo. Tentar alterá-lo em
    # cada request exige lock exclusivo e bloqueia a aplicação durante exportações.
    db.execute("PRAGMA synchronous = FULL")
    db.execute("PRAGMA temp_store = MEMORY")
    db.execute("PRAGMA cache_size = -16384")
    return db


def get_db():
    """Retorna conexão com o banco reutilizando a do contexto Flask."""
    if 'db' not in g:
        g.db = _open_connection()
    return g.db


def _reset_db_connection():
    db = g.pop('db', None)
    if db is not None:
        try:
            db.close()
        except Exception:
            pass
    g.db = _open_connection()
    return g.db


def _is_locking_protocol_error(exc):
    return 'locking protocol' in str(exc).lower()


def _with_db_retry(operation):
    last_exc = None
    for attempt in range(4):
        try:
            return operation(get_db())
        except sqlite3.OperationalError as exc:
            last_exc = exc
            if not _is_locking_protocol_error(exc):
                raise
            time.sleep(0.25 * (attempt + 1))
            _reset_db_connection()
    raise last_exc


def close_db(e=None):
    db = g.pop('db', None)
    if db is not None:
        db.close()


BACKUP_VIVO_TABLES = ('ordens_servico', 'os_historico', 'os_fotos', 'os_pecas', 'equipamentos')
def _schedule_backup_vivo(sql):
    """Marca o espelho para exportação agrupada pelo agendador."""
    sql_low = (sql or '').lower()
    if not any(t in sql_low for t in BACKUP_VIVO_TABLES):
        return
    base = os.path.dirname(os.path.dirname(__file__))
    try:
        backup_dir = os.path.join(base, 'backups_planilhas')
        os.makedirs(backup_dir, exist_ok=True)
        pending = os.path.join(backup_dir, '.planilha_chamados.pending')
        with open(pending, 'a', encoding='utf-8'):
            pass
    except Exception:
        pass


def query(sql, args=(), one=False):
    """SELECT â€” retorna lista de Row ou um Ãºnico Row."""
    def _run(db):
        cur = db.execute(sql, args)
        return cur.fetchall()
    rv = _with_db_retry(_run)
    return (rv[0] if rv else None) if one else rv


def execute(sql, args=()):
    """INSERT/UPDATE/DELETE â€” faz commit e retorna lastrowid."""
    def _run(db):
        cur = db.execute(sql, args)
        db.commit()
        return cur.lastrowid
    lastrowid = _with_db_retry(_run)
    _schedule_backup_vivo(sql)
    return lastrowid


def now():
    """Retorna datetime atual no formato ISO."""
    return datetime.now().strftime('%Y-%m-%d %H:%M:%S')


def log_audit(tabela, registro_id, acao, campo=None, valor_anterior=None, valor_novo=None, usuario_id=None):
    """Registra uma entrada na trilha de auditoria."""
    execute(
        """INSERT INTO audit_trail (tabela, registro_id, acao, campo, valor_anterior, valor_novo, usuario_id, criado_em)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
        (tabela, registro_id, acao, campo, str(valor_anterior) if valor_anterior is not None else None,
         str(valor_novo) if valor_novo is not None else None, usuario_id, now())
    )


def init_db():
    """Cria todas as tabelas se nÃ£o existirem."""
    db = get_db()
    db.executescript("""
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS usuarios (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    nome TEXT NOT NULL,
    username TEXT UNIQUE NOT NULL,
    email TEXT,
    senha_hash TEXT NOT NULL,
    papel TEXT NOT NULL DEFAULT 'operador',
    setor_id INTEGER,
    ativo INTEGER DEFAULT 1,
    primeiro_acesso INTEGER DEFAULT 1,
    criado_em TEXT NOT NULL,
    atualizado_em TEXT
);

CREATE TABLE IF NOT EXISTS setores (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    nome TEXT NOT NULL,
    fabrica TEXT NOT NULL,
    lider_id INTEGER,
    ativo INTEGER DEFAULT 1,
    criado_em TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS colaboradores (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    codigo_cigam TEXT UNIQUE,
    nome TEXT NOT NULL,
    cpf TEXT,
    cargo TEXT,
    setor_id INTEGER,
    email TEXT,
    telefone TEXT,
    ativo INTEGER DEFAULT 1,
    usuario_id INTEGER,
    importado_em TEXT,
    atualizado_em TEXT
);

CREATE TABLE IF NOT EXISTS equipamentos (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    codigo TEXT UNIQUE NOT NULL,
    nome TEXT NOT NULL,
    fabricante TEXT,
    modelo TEXT,
    numero_serie TEXT,
    capacidade TEXT,
    fabrica TEXT NOT NULL,
    setor_id INTEGER,
    local_setor TEXT,
    data_instalacao TEXT,
    valor_aquisicao REAL,
    familia TEXT,
    grupo TEXT,
    area_responsavel TEXT,
    status TEXT DEFAULT 'ativo',
    tipo_manutencao TEXT,
    controla_horimetro INTEGER DEFAULT 0,
    observacoes TEXT,
    planta_x REAL,
    planta_y REAL,
    criado_em TEXT NOT NULL,
    atualizado_em TEXT,
    criado_por INTEGER
);

CREATE TABLE IF NOT EXISTS horimetro_leituras (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    equipamento_id INTEGER NOT NULL,
    data_leitura TEXT NOT NULL,
    horas REAL NOT NULL,
    registrado_por INTEGER NOT NULL,
    observacao TEXT,
    criado_em TEXT NOT NULL,
    FOREIGN KEY (equipamento_id) REFERENCES equipamentos(id)
);

CREATE TABLE IF NOT EXISTS documentos (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    equipamento_id INTEGER NOT NULL,
    tipo TEXT NOT NULL,
    titulo TEXT NOT NULL,
    arquivo TEXT NOT NULL,
    revisao TEXT,
    data_revisao TEXT,
    status TEXT DEFAULT 'ativo',
    versao_anterior_id INTEGER,
    enviado_por INTEGER NOT NULL,
    criado_em TEXT NOT NULL,
    FOREIGN KEY (equipamento_id) REFERENCES equipamentos(id)
);

CREATE TABLE IF NOT EXISTS ordens_servico (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    numero TEXT UNIQUE NOT NULL,
    equipamento_id INTEGER NOT NULL,
    tipo TEXT NOT NULL,
    prioridade TEXT DEFAULT 'normal',
    descricao TEXT NOT NULL,
    solicitante_id INTEGER,
    executor_id INTEGER,
    data_abertura TEXT NOT NULL,
    prazo TEXT,
    status TEXT DEFAULT 'aberta',
    data_execucao TEXT,
    inicio_execucao TEXT,
    descricao_execucao TEXT,
    custo REAL DEFAULT 0,
    lider_validador_id INTEGER,
    data_validacao TEXT,
    motivo_reprovacao TEXT,
    plano_preventivo_id INTEGER,
    criado_em TEXT NOT NULL,
    atualizado_em TEXT,
    criado_por INTEGER,
    solicitante_historico TEXT,
    mf_historico TEXT,
    equipamento_historico TEXT,
    setor_historico TEXT,
    FOREIGN KEY (equipamento_id) REFERENCES equipamentos(id)
);

CREATE TABLE IF NOT EXISTS os_historico (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    os_id INTEGER NOT NULL,
    status_anterior TEXT,
    status_novo TEXT NOT NULL,
    usuario_id INTEGER NOT NULL,
    observacao TEXT,
    criado_em TEXT NOT NULL,
    FOREIGN KEY (os_id) REFERENCES ordens_servico(id)
);

CREATE TABLE IF NOT EXISTS notificacao_preferencias (
    usuario_id INTEGER PRIMARY KEY,
    novos_chamados INTEGER DEFAULT 0,
    alteracoes_meus_chamados INTEGER DEFAULT 1,
    criado_em TEXT NOT NULL,
    atualizado_em TEXT,
    FOREIGN KEY (usuario_id) REFERENCES usuarios(id)
);

CREATE TABLE IF NOT EXISTS notificacao_leituras (
    usuario_id INTEGER NOT NULL,
    evento_chave TEXT NOT NULL,
    lido_em TEXT NOT NULL,
    PRIMARY KEY (usuario_id, evento_chave),
    FOREIGN KEY (usuario_id) REFERENCES usuarios(id)
);

CREATE TABLE IF NOT EXISTS os_fotos (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    os_id INTEGER NOT NULL,
    arquivo TEXT NOT NULL,
    descricao TEXT,
    tipo TEXT DEFAULT 'evidencia',
    enviado_por INTEGER NOT NULL,
    criado_em TEXT NOT NULL,
    FOREIGN KEY (os_id) REFERENCES ordens_servico(id)
);

CREATE TABLE IF NOT EXISTS os_pecas (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    os_id INTEGER NOT NULL,
    descricao TEXT NOT NULL,
    quantidade REAL,
    unidade TEXT,
    custo_unitario REAL DEFAULT 0,
    custo_total REAL DEFAULT 0,
    FOREIGN KEY (os_id) REFERENCES ordens_servico(id)
);

CREATE TABLE IF NOT EXISTS planos_preventivos (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    equipamento_id INTEGER NOT NULL,
    nome TEXT NOT NULL,
    descricao TEXT,
    tipo_gatilho TEXT NOT NULL,
    intervalo_dias INTEGER,
    intervalo_horas REAL,
    ultima_execucao_data TEXT,
    ultima_execucao_horas REAL,
    proxima_execucao_data TEXT,
    proxima_execucao_horas REAL,
    executor_id INTEGER,
    ativo INTEGER DEFAULT 1,
    criado_em TEXT NOT NULL,
    atualizado_em TEXT,
    criado_por INTEGER,
    FOREIGN KEY (equipamento_id) REFERENCES equipamentos(id)
);

CREATE TABLE IF NOT EXISTS plano_checklist (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    plano_id INTEGER NOT NULL,
    item TEXT NOT NULL,
    ordem INTEGER DEFAULT 0,
    FOREIGN KEY (plano_id) REFERENCES planos_preventivos(id)
);

CREATE TABLE IF NOT EXISTS plantas (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    fabrica TEXT UNIQUE NOT NULL,
    arquivo TEXT NOT NULL,
    enviado_por INTEGER,
    criado_em TEXT NOT NULL,
    atualizado_em TEXT
);

CREATE TABLE IF NOT EXISTS cigam_sync_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    arquivo TEXT NOT NULL,
    inseridos INTEGER DEFAULT 0,
    atualizados INTEGER DEFAULT 0,
    ignorados INTEGER DEFAULT 0,
    usuario_id INTEGER,
    criado_em TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS os_historico_excluidos (
    id INTEGER PRIMARY KEY,
    os_id INTEGER NOT NULL,
    numero_os TEXT NOT NULL,
    status_anterior TEXT,
    status_novo TEXT NOT NULL,
    usuario_id INTEGER NOT NULL,
    observacao TEXT,
    criado_em TEXT NOT NULL
);

-- Exclusões feitas no SGM são definitivas localmente. A origem corporativa
-- permanece somente leitura e estes números não devem ser reimportados.
CREATE TABLE IF NOT EXISTS os_integracao_bloqueios (
    numero TEXT PRIMARY KEY,
    os_id INTEGER,
    dados_json TEXT,
    excluido_em TEXT NOT NULL,
    usuario_id INTEGER,
    motivo TEXT,
    FOREIGN KEY (usuario_id) REFERENCES usuarios(id)
);

CREATE TABLE IF NOT EXISTS audit_trail (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tabela TEXT NOT NULL,
    registro_id INTEGER,
    acao TEXT NOT NULL,
    campo TEXT,
    valor_anterior TEXT,
    valor_novo TEXT,
    usuario_id INTEGER,
    criado_em TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS plano_executores (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    plano_id INTEGER NOT NULL,
    colaborador_id INTEGER NOT NULL,
    FOREIGN KEY (plano_id) REFERENCES planos_preventivos(id),
    UNIQUE(plano_id, colaborador_id)
);

CREATE TABLE IF NOT EXISTS planos_equipamentos (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    plano_id INTEGER NOT NULL,
    equipamento_id INTEGER NOT NULL,
    FOREIGN KEY (plano_id) REFERENCES planos_preventivos(id),
    FOREIGN KEY (equipamento_id) REFERENCES equipamentos(id),
    UNIQUE(plano_id, equipamento_id)
);

CREATE TABLE IF NOT EXISTS plano_revisoes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    plano_id INTEGER NOT NULL,
    revisao INTEGER NOT NULL,
    motivo TEXT,
    usuario_id INTEGER,
    criado_em TEXT NOT NULL,
    FOREIGN KEY (plano_id) REFERENCES planos_preventivos(id)
);

CREATE TABLE IF NOT EXISTS equipamento_revisoes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    equipamento_id INTEGER NOT NULL,
    revisao INTEGER NOT NULL,
    motivo TEXT,
    usuario_id INTEGER,
    criado_em TEXT NOT NULL,
    FOREIGN KEY (equipamento_id) REFERENCES equipamentos(id)
);

CREATE TABLE IF NOT EXISTS execucoes_preventivas (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    plano_id INTEGER NOT NULL,
    executor_id INTEGER,
    data_execucao TEXT NOT NULL,
    descricao TEXT,
    status TEXT DEFAULT 'executada',
    lider_validador_id INTEGER,
    data_validacao TEXT,
    motivo_reprovacao TEXT,
    criado_em TEXT NOT NULL,
    criado_por INTEGER,
    FOREIGN KEY (plano_id) REFERENCES planos_preventivos(id)
);

CREATE TABLE IF NOT EXISTS postergacoes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    plano_id INTEGER NOT NULL,
    solicitante_id INTEGER NOT NULL,
    motivo TEXT NOT NULL,
    mes_referencia TEXT NOT NULL,
    status TEXT DEFAULT 'pendente',
    novo_prazo TEXT,
    aprovador_id INTEGER,
    data_aprovacao TEXT,
    obs_aprovador TEXT,
    criado_em TEXT NOT NULL,
    FOREIGN KEY (plano_id) REFERENCES planos_preventivos(id),
    FOREIGN KEY (solicitante_id) REFERENCES usuarios(id)
);

CREATE TABLE IF NOT EXISTS pecas (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    nome TEXT NOT NULL,
    codigo_ref TEXT,
    unidade TEXT DEFAULT 'un',
    estoque_atual REAL DEFAULT 0,
    estoque_minimo REAL DEFAULT 0,
    observacoes TEXT,
    ativo INTEGER DEFAULT 1,
    criado_em TEXT NOT NULL,
    criado_por INTEGER
);

CREATE TABLE IF NOT EXISTS pecas_equipamentos (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    peca_id INTEGER NOT NULL,
    equipamento_id INTEGER NOT NULL,
    FOREIGN KEY (peca_id) REFERENCES pecas(id),
    FOREIGN KEY (equipamento_id) REFERENCES equipamentos(id),
    UNIQUE(peca_id, equipamento_id)
);

CREATE TABLE IF NOT EXISTS pecas_movimentacoes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    peca_id INTEGER NOT NULL,
    tipo TEXT NOT NULL,
    quantidade REAL NOT NULL,
    saldo_anterior REAL NOT NULL,
    saldo_novo REAL NOT NULL,
    motivo TEXT,
    usuario_id INTEGER,
    criado_em TEXT NOT NULL,
    FOREIGN KEY (peca_id) REFERENCES pecas(id)
);

CREATE TABLE IF NOT EXISTS equipamento_localizacao_historico (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    equipamento_id INTEGER NOT NULL,
    setor_id_anterior INTEGER,
    setor_id_novo INTEGER,
    local_setor_anterior TEXT,
    local_setor_novo TEXT,
    motivo TEXT,
    usuario_id INTEGER NOT NULL,
    criado_em TEXT NOT NULL,
    FOREIGN KEY (equipamento_id) REFERENCES equipamentos(id)
);

CREATE TABLE IF NOT EXISTS pdca_treinamento (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    numero TEXT UNIQUE NOT NULL,
    instrutor_id INTEGER NOT NULL,
    data_treinamento TEXT NOT NULL,
    observacoes TEXT,
    criado_por INTEGER,
    criado_em TEXT NOT NULL,
    FOREIGN KEY (instrutor_id) REFERENCES colaboradores(id)
);

CREATE TABLE IF NOT EXISTS pdca_treinados (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    pdca_id INTEGER NOT NULL,
    colaborador_id INTEGER NOT NULL,
    assinou INTEGER DEFAULT 0,
    assinado_em TEXT,
    assinado_por_usuario_id INTEGER,
    FOREIGN KEY (pdca_id) REFERENCES pdca_treinamento(id),
    UNIQUE(pdca_id, colaborador_id)
);

CREATE TABLE IF NOT EXISTS pdca_equipamentos (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    pdca_id INTEGER NOT NULL,
    equipamento_id INTEGER NOT NULL,
    FOREIGN KEY (pdca_id) REFERENCES pdca_treinamento(id),
    UNIQUE(pdca_id, equipamento_id)
);

CREATE TABLE IF NOT EXISTS qr_layout_global (
    id INTEGER PRIMARY KEY,
    layout_json TEXT NOT NULL,
    atualizado_em TEXT NOT NULL,
    atualizado_por INTEGER
);

CREATE TABLE IF NOT EXISTS nr12_status_eq (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    equipamento_id INTEGER NOT NULL UNIQUE,
    maquina_produtiva TEXT,
    laudo_nr12 TEXT,
    proc_seguranca TEXT,
    proc_seguranca_fabrica TEXT,
    manual TEXT,
    manual_fabrica TEXT,
    proc_trabalho TEXT,
    proc_trabalho_fabrica TEXT,
    observacoes TEXT,
    medicao_nr10 TEXT,
    atualizado_em TEXT,
    atualizado_por INTEGER,
    FOREIGN KEY (equipamento_id) REFERENCES equipamentos(id)
);

CREATE TABLE IF NOT EXISTS nr12_fichas (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    equipamento_id INTEGER NOT NULL UNIQUE,
    nome_empresa TEXT,
    posto_trabalho TEXT,
    revisao TEXT,
    data_ficha TEXT,
    nr12_status TEXT DEFAULT 'OK',
    observacoes TEXT,
    foto1 TEXT,
    foto2 TEXT,
    criado_em TEXT NOT NULL,
    atualizado_em TEXT,
    criado_por INTEGER,
    FOREIGN KEY (equipamento_id) REFERENCES equipamentos(id)
);

CREATE TABLE IF NOT EXISTS nr13_status_eq (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    equipamento_id INTEGER NOT NULL UNIQUE,
    maquina_produtiva TEXT,
    laudo_nr13 TEXT,
    atualizado_em TEXT,
    atualizado_por INTEGER,
    FOREIGN KEY (equipamento_id) REFERENCES equipamentos(id)
);

CREATE TABLE IF NOT EXISTS nr12_conferencias (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    equipamento_id INTEGER NOT NULL,
    plano_id INTEGER,
    execucao_id INTEGER,
    data_conferencia TEXT NOT NULL,
    sinalizacao TEXT,
    sinalizacao_obs TEXT,
    sistemas_protecoes TEXT,
    sistemas_protecoes_obs TEXT,
    placa_nr12 TEXT,
    placa_nr12_obs TEXT,
    id_botoes TEXT,
    id_botoes_obs TEXT,
    proc_seguranca TEXT,
    proc_seguranca_obs TEXT,
    terra TEXT,
    terra_obs TEXT,
    registrado_por INTEGER,
    criado_em TEXT NOT NULL,
    FOREIGN KEY (equipamento_id) REFERENCES equipamentos(id),
    FOREIGN KEY (plano_id) REFERENCES planos_preventivos(id)
);
""")
    db.commit()

    # MigraÃ§Ãµes incrementais (colunas adicionadas apÃ³s criaÃ§Ã£o inicial)
    _migrate(db)


def _migrate(db):
    """Aplica migraÃ§Ãµes de schema sem recriar tabelas existentes."""
    migracoes = [
        ("planos_preventivos", "executor_id", "ALTER TABLE planos_preventivos ADD COLUMN executor_id INTEGER"),
        ("equipamentos", "tag_alternativa", "ALTER TABLE equipamentos ADD COLUMN tag_alternativa TEXT"),
        ("equipamentos", "leitura_sgq", "ALTER TABLE equipamentos ADD COLUMN leitura_sgq INTEGER DEFAULT 0"),
        ("execucoes_preventivas", "fotos", "ALTER TABLE execucoes_preventivas ADD COLUMN fotos TEXT"),
        ("usuarios", "tambem_executor", "ALTER TABLE usuarios ADD COLUMN tambem_executor INTEGER DEFAULT 0"),
        ("usuarios", "sistema_central", "ALTER TABLE usuarios ADD COLUMN sistema_central INTEGER DEFAULT 0"),
        ("usuarios", "sistema_user_id", "ALTER TABLE usuarios ADD COLUMN sistema_user_id TEXT DEFAULT ''"),
        ("execucoes_preventivas", "empresa_executante", "ALTER TABLE execucoes_preventivas ADD COLUMN empresa_executante TEXT"),
        ("planos_preventivos", "revisao", "ALTER TABLE planos_preventivos ADD COLUMN revisao INTEGER DEFAULT 0"),
        ("equipamentos", "revisao_planos", "ALTER TABLE equipamentos ADD COLUMN revisao_planos INTEGER DEFAULT 0"),
        ("execucoes_preventivas", "hora_inicio", "ALTER TABLE execucoes_preventivas ADD COLUMN hora_inicio TEXT"),
        ("execucoes_preventivas", "hora_fim", "ALTER TABLE execucoes_preventivas ADD COLUMN hora_fim TEXT"),
        ("documentos", "nome_original", "ALTER TABLE documentos ADD COLUMN nome_original TEXT"),
        ("documentos", "observacoes", "ALTER TABLE documentos ADD COLUMN observacoes TEXT"),
        ("documentos", "data_documento", "ALTER TABLE documentos ADD COLUMN data_documento TEXT"),
        ("equipamento_revisoes", "conteudo_snapshot", "ALTER TABLE equipamento_revisoes ADD COLUMN conteudo_snapshot TEXT"),
        ("planos_preventivos", "manutencao_externa", "ALTER TABLE planos_preventivos ADD COLUMN manutencao_externa INTEGER DEFAULT 0"),
        ("planos_preventivos", "fornecedor", "ALTER TABLE planos_preventivos ADD COLUMN fornecedor TEXT"),
        ("postergacoes", "risco_nivel", "ALTER TABLE postergacoes ADD COLUMN risco_nivel TEXT"),
        ("postergacoes", "risco_analise", "ALTER TABLE postergacoes ADD COLUMN risco_analise TEXT"),
        ("execucoes_preventivas", "leitura_horimetro", "ALTER TABLE execucoes_preventivas ADD COLUMN leitura_horimetro REAL"),
        ("usuarios", "fabrica_visualizacao", "ALTER TABLE usuarios ADD COLUMN fabrica_visualizacao TEXT DEFAULT ''"),
        ("pdca_treinamento", "carga_horaria", "ALTER TABLE pdca_treinamento ADD COLUMN carga_horaria TEXT"),
        ("pdca_treinamento", "revisao_doc", "ALTER TABLE pdca_treinamento ADD COLUMN revisao_doc TEXT"),
        ("ordens_servico", "empresa_executante", "ALTER TABLE ordens_servico ADD COLUMN empresa_executante TEXT"),
        ("ordens_servico", "is_historico", "ALTER TABLE ordens_servico ADD COLUMN is_historico INTEGER DEFAULT 0"),
        ("ordens_servico", "equipe", "ALTER TABLE ordens_servico ADD COLUMN equipe TEXT"),
        ("ordens_servico", "concluido_em", "ALTER TABLE ordens_servico ADD COLUMN concluido_em TEXT"),
        ("ordens_servico", "inicio_execucao", "ALTER TABLE ordens_servico ADD COLUMN inicio_execucao TEXT"),
        ("ordens_servico", "tecnico_responsavel", "ALTER TABLE ordens_servico ADD COLUMN tecnico_responsavel TEXT"),
        ("ordens_servico", "setor_id", "ALTER TABLE ordens_servico ADD COLUMN setor_id INTEGER"),
        ("ordens_servico", "origem_integracao", "ALTER TABLE ordens_servico ADD COLUMN origem_integracao TEXT"),
        ("ordens_servico", "origem_importado_em", "ALTER TABLE ordens_servico ADD COLUMN origem_importado_em TEXT"),
        ("os_integracao_bloqueios", "os_id", "ALTER TABLE os_integracao_bloqueios ADD COLUMN os_id INTEGER"),
        ("os_integracao_bloqueios", "dados_json", "ALTER TABLE os_integracao_bloqueios ADD COLUMN dados_json TEXT"),
        ("nr12_status_eq", "identificacao_nr12", "ALTER TABLE nr12_status_eq ADD COLUMN identificacao_nr12 TEXT"),
        ("equipamentos", "controla_nr13", "ALTER TABLE equipamentos ADD COLUMN controla_nr13 INTEGER DEFAULT 0"),
        ("postergacoes", "escopo", "ALTER TABLE postergacoes ADD COLUMN escopo TEXT DEFAULT 'unica'"),
        ("postergacoes", "proxima_data_original", "ALTER TABLE postergacoes ADD COLUMN proxima_data_original TEXT"),
        ("equipamentos", "justificativa_sucateamento", "ALTER TABLE equipamentos ADD COLUMN justificativa_sucateamento TEXT"),
        ("equipamentos", "numero_sucateamento", "ALTER TABLE equipamentos ADD COLUMN numero_sucateamento TEXT"),
        ("plano_checklist", "foto_referencia", "ALTER TABLE plano_checklist ADD COLUMN foto_referencia TEXT"),
        ("equipamentos", "controla_vazao_gas", "ALTER TABLE equipamentos ADD COLUMN controla_vazao_gas INTEGER DEFAULT 0"),
        ("equipamentos", "data_sucateamento", "ALTER TABLE equipamentos ADD COLUMN data_sucateamento TEXT"),
        ("equipamentos", "data_fora_de_uso", "ALTER TABLE equipamentos ADD COLUMN data_fora_de_uso TEXT"),
        ("equipamentos", "observacao_fora_de_uso", "ALTER TABLE equipamentos ADD COLUMN observacao_fora_de_uso TEXT"),
        ("equipamentos", "senha_acesso", "ALTER TABLE equipamentos ADD COLUMN senha_acesso TEXT"),
        ("equipamentos", "controla_identificacao", "ALTER TABLE equipamentos ADD COLUMN controla_identificacao INTEGER DEFAULT 0"),
        ("equipamentos", "valor_aquisicao", "ALTER TABLE equipamentos ADD COLUMN valor_aquisicao REAL"),
        ("equipamentos", "mf_critica", "ALTER TABLE equipamentos ADD COLUMN mf_critica INTEGER DEFAULT 0"),
        ("equipamentos", "familia", "ALTER TABLE equipamentos ADD COLUMN familia TEXT"),
        ("equipamentos", "grupo", "ALTER TABLE equipamentos ADD COLUMN grupo TEXT"),
        ("equipamentos", "area_responsavel", "ALTER TABLE equipamentos ADD COLUMN area_responsavel TEXT"),
    ]
    cols_cache = {}
    for tabela, coluna, sql in migracoes:
        if tabela not in cols_cache:
            cols_cache[tabela] = {r[1] for r in db.execute(f"PRAGMA table_info({tabela})")}
        if coluna not in cols_cache[tabela]:
            db.execute(sql)
    db.commit()

    # Ãndices das telas mais acessadas. SÃ£o idempotentes e evitam varreduras
    # completas na listagem de chamados e na busca da O.S. digitalizada.
    db.executescript("""
        CREATE INDEX IF NOT EXISTS idx_os_criado_em ON ordens_servico(criado_em DESC);
        CREATE INDEX IF NOT EXISTS idx_os_status_criado ON ordens_servico(status, criado_em DESC);
        CREATE INDEX IF NOT EXISTS idx_os_equipamento ON ordens_servico(equipamento_id);
        CREATE INDEX IF NOT EXISTS idx_os_executor ON ordens_servico(executor_id);
        CREATE INDEX IF NOT EXISTS idx_os_data_abertura ON ordens_servico(data_abertura);
        CREATE INDEX IF NOT EXISTS idx_os_origem_integracao ON ordens_servico(origem_integracao, numero);
        CREATE INDEX IF NOT EXISTS idx_os_fotos_scan ON os_fotos(os_id, tipo, id DESC);
        CREATE INDEX IF NOT EXISTS idx_os_historico_os_data ON os_historico(os_id, criado_em);
        CREATE INDEX IF NOT EXISTS idx_os_pecas_os ON os_pecas(os_id);
        CREATE INDEX IF NOT EXISTS idx_audit_tabela_registro ON audit_trail(tabela, registro_id, criado_em DESC);
        CREATE INDEX IF NOT EXISTS idx_pecas_codigo_ref ON pecas(codigo_ref);
        CREATE INDEX IF NOT EXISTS idx_equipamentos_codigo ON equipamentos(codigo);
        CREATE INDEX IF NOT EXISTS idx_equipamentos_status_codigo ON equipamentos(status, codigo);
    """)
    db.commit()

    # MigraÃ§Ã£o especial: recriar 'pecas' sem equipamento_id (agora Ã© M:M via pecas_equipamentos)
    try:
        pecas_cols = {r[1] for r in db.execute("PRAGMA table_info(pecas)")}
        if 'equipamento_id' in pecas_cols:
            old_links = db.execute(
                "SELECT id, equipamento_id FROM pecas WHERE equipamento_id IS NOT NULL"
            ).fetchall()
            db.executescript("""
                CREATE TABLE pecas__tmp (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    nome TEXT NOT NULL,
                    codigo_ref TEXT,
                    unidade TEXT DEFAULT 'un',
                    estoque_atual REAL DEFAULT 0,
                    estoque_minimo REAL DEFAULT 0,
                    observacoes TEXT,
                    ativo INTEGER DEFAULT 1,
                    criado_em TEXT NOT NULL,
                    criado_por INTEGER
                );
                INSERT INTO pecas__tmp (id, nome, codigo_ref, unidade, estoque_atual,
                    estoque_minimo, observacoes, ativo, criado_em, criado_por)
                SELECT id, nome, codigo_ref, unidade, estoque_atual,
                    estoque_minimo, observacoes, ativo, criado_em, criado_por FROM pecas;
                DROP TABLE pecas;
                ALTER TABLE pecas__tmp RENAME TO pecas;
            """)
            for pid, eq_id in old_links:
                if eq_id:
                    db.execute(
                        "INSERT OR IGNORE INTO pecas_equipamentos (peca_id, equipamento_id) VALUES (?,?)",
                        (pid, eq_id)
                    )
            db.commit()
    except Exception:
        pass

    # MigraÃ§Ã£o: popular planos_equipamentos a partir de planos_preventivos.equipamento_id
    # (garante que planos existentes tambÃ©m apareÃ§am na junction table)
    try:
        count = db.execute("SELECT COUNT(*) FROM planos_equipamentos").fetchone()[0]
        if count == 0:
            db.execute("""
                INSERT OR IGNORE INTO planos_equipamentos (plano_id, equipamento_id)
                SELECT id, equipamento_id FROM planos_preventivos WHERE equipamento_id IS NOT NULL
            """)
            db.commit()
    except Exception:
        pass


def seed_admin():
    """Cria usuÃ¡rio admin inicial se nÃ£o existir."""
    from werkzeug.security import generate_password_hash
    existe = query("SELECT id FROM usuarios WHERE username = 'admin'", one=True)
    if not existe:
        execute(
            """INSERT INTO usuarios (nome, username, email, senha_hash, papel, ativo, primeiro_acesso, criado_em)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            ('Administrador', 'admin', 'admin@manutencao.local',
             generate_password_hash('admin123'), 'admin', 1, 1, now())
        )
        # Criar setores iniciais
        for nome, fab in [('ProduÃ§Ã£o', 'Fab 1'), ('ManutenÃ§Ã£o', 'Fab 1'),
                          ('Utilidades', 'Fab 2'), ('ExpediÃ§Ã£o', 'Fab 2')]:
            execute(
                "INSERT OR IGNORE INTO setores (nome, fabrica, ativo, criado_em) VALUES (?,?,1,?)",
                (nome, fab, now())
            )



