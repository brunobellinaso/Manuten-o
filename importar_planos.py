"""
Importação de planos preventivos — App Manutenções (Recuperado).xlsx
Aba: Manutenções

Regras:
- Agrupa tarefas por (equipamento_id, frequência) → 1 plano com checklist
- Frequências duplas ("Anual/a cada 300h") → 2 planos separados
- "Quando necessário" / "Sempre que necessário" → ignorar
- Match fuzzy TAG + nome para equipamentos com nome diferente no banco
"""
import sqlite3, openpyxl, re, sys
from collections import defaultdict
from datetime import datetime, timedelta

sys.stdout.reconfigure(encoding='utf-8', errors='replace')

DB   = r'F:\Arquivos\Departamento da Qualidade\TREINAMENTOS - CIENCIA DE DADOS E IA\manutencao\manutencao.db'
XLSX = r'F:\Arquivos\Departamento da Qualidade\TREINAMENTOS - CIENCIA DE DADOS E IA\manutencao\App Manutenções (Recuperado).xlsx'

NOW = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
HOJE = datetime.now()

# ─── Mapeamento de frequências ────────────────────────────────────────────────
# None = ignorar, lista de (gatilho, dias, horas) para gatilhos duplos
FREQ_MAP = {
    'Diária':                       [('tempo', 1,    None)],
    'Semanal':                      [('tempo', 7,    None)],
    'Quinzenal':                    [('tempo', 15,   None)],
    'Quinzenal (Jun, jul, ago, set,out)': [('tempo', 15, None)],
    'Mensal':                       [('tempo', 30,   None)],
    'Bimestral':                    [('tempo', 60,   None)],
    'Trimestral':                   [('tempo', 90,   None)],
    'Semestral':                    [('tempo', 180,  None)],
    'Anual':                        [('tempo', 365,  None)],
    'Anual Externa':                [('tempo', 365,  None)],
    'A cada 5 anos':                [('tempo', 1825, None)],
    'A cada 4 anos':                [('tempo', 1460, None)],
    'A cada 30 meses':              [('tempo', 900,  None)],
    '100h':                         [('horimetro', None, 100)],
    '240h':                         [('horimetro', None, 240)],
    '360h':                         [('horimetro', None, 360)],
    '500h':                         [('horimetro', None, 500)],
    '720h':                         [('horimetro', None, 720)],
    '1000h':                        [('horimetro', None, 1000)],
    '2000h':                        [('horimetro', None, 2000)],
    '4000h':                        [('horimetro', None, 4000)],
    '5000h':                        [('horimetro', None, 5000)],
    '10000h':                       [('horimetro', None, 10000)],
    # Duplos — "o que vier primeiro" → criar os dois
    'Anual/a cada 300h':            [('tempo', 365,  None), ('horimetro', None, 300)],
    'Anual/a cada 2000h':           [('tempo', 365,  None), ('horimetro', None, 2000)],
    '5000h ou a cada 2 anos':       [('horimetro', None, 5000), ('tempo', 730, None)],
    # Ignorar
    'Quando necessário':            None,
    'Sempre que necessário':        None,
}

# ─── Sobrescritas manuais (TAG_UPPER, NOME_LOWER) → lista de IDs ──────────────
MANUAL_MAP = {
    ('302 41', 'máquina de furar caninhos'): [551],
    ('302 41', 'máquina furar caninhos'):    [551],
}

# ─── Carregar banco ───────────────────────────────────────────────────────────
conn = sqlite3.connect(DB)
conn.row_factory = sqlite3.Row
conn.execute("PRAGMA foreign_keys = ON")

equips = conn.execute(
    'SELECT id, codigo, nome, tag_alternativa FROM equipamentos'
).fetchall()

# Índice por (tag_norm, nome_lower)
db_idx = {}
db_por_tag = defaultdict(list)
for r in equips:
    tag  = (r['tag_alternativa'] or r['codigo']).strip().upper()
    nome = r['nome'].strip().lower()
    db_idx[(tag, nome)] = r['id']
    db_por_tag[tag].append({'id': r['id'], 'nome': r['nome']})

# Responsáveis (colaboradores)
cols = conn.execute('SELECT id, nome FROM colaboradores WHERE ativo=1').fetchall()
resp_idx = {}
for c in cols:
    resp_idx[c['nome'].lower()] = c['id']

# ─── Fuzzy match equipamento ─────────────────────────────────────────────────
def word_set(s):
    return set(w for w in re.split(r'\W+', s.lower()) if len(w) > 3)

def score_match(nome_xl, nome_db):
    nl, nd = nome_xl.lower(), nome_db.lower()
    if nl == nd:                             return 10
    if nl in nd or nd in nl:                 return 6
    ws_xl, ws_db = word_set(nl), word_set(nd)
    overlap = len(ws_xl & ws_db)
    if overlap >= 2:                         return overlap + 2
    if overlap == 1:                         return 1
    return 0

def find_equip_ids(tag, nome_xl):
    tag_up  = str(tag).strip().upper()
    nome_lo = str(nome_xl).strip().lower()
    key     = (tag_up, nome_lo)

    if key in MANUAL_MAP:
        return MANUAL_MAP[key], 'manual'

    # Exato
    if key in db_idx:
        return [db_idx[key]], 'exato'

    cands = db_por_tag.get(tag_up, [])
    if not cands:
        return [], 'sem_tag'

    if len(cands) == 1:
        return [cands[0]['id']], 'tag_unico'

    # Múltiplos candidatos — pontuar
    scored = sorted(cands, key=lambda c: score_match(nome_xl, c['nome']), reverse=True)
    best   = score_match(nome_xl, scored[0]['nome'])
    if best >= 6:
        top = [c for c in scored if score_match(nome_xl, c['nome']) == best]
        return [c['id'] for c in top], f'fuzzy(score={best})'
    if best >= 1:
        return [scored[0]['id']], f'fuzzy_fraco(score={best})'
    # Fallback: usar todos os candidatos
    return [c['id'] for c in cands], 'todos_tag'

def match_resp(nome_resp):
    if not nome_resp:
        return None
    n = str(nome_resp).strip().lower()
    if n in resp_idx:
        return resp_idx[n]
    # Fuzzy
    for k, rid in resp_idx.items():
        if n in k or k in n:
            return rid
        if len(word_set(n) & word_set(k)) >= 2:
            return rid
    return None

# ─── Ler planilha ─────────────────────────────────────────────────────────────
wb   = openpyxl.load_workbook(XLSX, read_only=True, data_only=True)
ws   = wb['Manutenções']
rows = list(ws.values)
dados = [r for r in rows[1:] if r[1] is not None and str(r[1]).startswith('MAN-')]

print(f'Tarefas lidas: {len(dados)}')

# ─── Agrupar por (equip_id, gatilho, intervalo) ────────────────────────────────
# chave: (equip_id, gatilho, dias_ou_horas) → {tarefas, executor_id, ultima_exec}
grupos = defaultdict(lambda: {'tarefas': [], 'executor_id': None,
                               'ultima_exec': None, 'freq_label': ''})
ignoradas  = 0
sem_match  = 0
match_log  = []

for r in dados:
    tag     = str(r[2]).strip()
    nome_xl = str(r[3]).strip()
    tarefa  = str(r[4]).strip()
    freq    = str(r[5]).strip() if r[5] else ''
    resp    = r[7]
    ultima  = r[9]

    # Frequência desconhecida/ignorada
    if freq not in FREQ_MAP:
        ignoradas += 1
        continue
    gatilhos = FREQ_MAP[freq]
    if gatilhos is None:
        ignoradas += 1
        continue

    # Encontrar equipamento(s)
    ids, motivo = find_equip_ids(tag, nome_xl)
    if not ids:
        sem_match += 1
        match_log.append(f'SEM_MATCH: TAG={tag:10} Nome={nome_xl}')
        continue

    executor_id = match_resp(resp)
    ultima_str  = ultima.strftime('%Y-%m-%d') if isinstance(ultima, datetime) else None

    for equip_id in ids:
        for (gatilho, dias, horas) in gatilhos:
            chave = (equip_id, gatilho, dias or horas)
            grupos[chave]['tarefas'].append(tarefa)
            grupos[chave]['freq_label'] = freq
            grupos[chave]['eq_nome_xl'] = nome_xl
            grupos[chave]['tag_xl']     = tag
            grupos[chave]['gatilho']    = gatilho
            grupos[chave]['dias']       = dias
            grupos[chave]['horas']      = horas
            if executor_id and not grupos[chave]['executor_id']:
                grupos[chave]['executor_id'] = executor_id
            if ultima_str and not grupos[chave]['ultima_exec']:
                grupos[chave]['ultima_exec'] = ultima_str

print(f'Ignoradas (freq. variavel/desconhecida): {ignoradas}')
print(f'Sem match de equipamento:                {sem_match}')
print(f'Planos a criar:                          {len(grupos)}')

# ─── Relatório de sem match ────────────────────────────────────────────────────
if match_log:
    print('\nEquipamentos sem match (amostras):')
    seen = set()
    for m in match_log:
        k = m[:60]
        if k not in seen:
            print(f'  {m}')
            seen.add(k)

# ─── Dry-run ou inserção ──────────────────────────────────────────────────────
import sys
DRY_RUN = '--dry' in sys.argv or '-n' in sys.argv

def proxima(gatilho, dias, horas, ultima_exec_str):
    if gatilho == 'tempo' and dias:
        base = datetime.strptime(ultima_exec_str, '%Y-%m-%d') if ultima_exec_str else HOJE
        return (base + timedelta(days=dias)).strftime('%Y-%m-%d')
    return None  # horímetro: deixa como None (será baseado em leitura)

inseridos = 0
erros     = []

for (equip_id, gatilho, intervalo), g in grupos.items():
    dias  = g['dias']
    horas = g['horas']
    freq  = g['freq_label']
    nome_plano = f"Manutenção {freq}"
    prox_data  = proxima(gatilho, dias, horas, g['ultima_exec'])
    prox_horas = horas  # horímetro: next = intervalo (start from 0)

    if DRY_RUN:
        tipo_str = f"{dias}d" if gatilho=='tempo' else f"{horas}h"
        print(f"  PLANO equip_id={equip_id:4} [{tipo_str:8}] '{nome_plano}' | "
              f"{len(g['tarefas'])} itens | prox={prox_data or prox_horas}")
        continue

    try:
        plano_id = None
        cur = conn.execute(
            """INSERT INTO planos_preventivos
               (equipamento_id, nome, tipo_gatilho, intervalo_dias, intervalo_horas,
                ultima_execucao_data, proxima_execucao_data, proxima_execucao_horas,
                executor_id, ativo, criado_em, criado_por)
               VALUES (?,?,?,?,?,?,?,?,?,1,?,1)""",
            (equip_id, nome_plano, gatilho,
             dias, horas,
             g['ultima_exec'], prox_data, prox_horas if gatilho == 'horimetro' else None,
             g['executor_id'], NOW)
        )
        plano_id = cur.lastrowid

        tarefas_unicas = list(dict.fromkeys(g['tarefas']))  # dedup, preserva ordem
        for ordem, tarefa in enumerate(tarefas_unicas):
            conn.execute(
                "INSERT INTO plano_checklist (plano_id, item, ordem) VALUES (?,?,?)",
                (plano_id, tarefa, ordem)
            )
        inseridos += 1
    except Exception as e:
        erros.append(f'equip_id={equip_id} freq={freq}: {e}')

if not DRY_RUN:
    conn.commit()

conn.close()

print()
if DRY_RUN:
    print(f'=== DRY RUN — nenhuma alteração feita ===')
else:
    print(f'=== IMPORTAÇÃO CONCLUÍDA ===')
    print(f'Planos inseridos: {inseridos}')
    print(f'Erros:            {len(erros)}')
    for e in erros[:10]:
        print(f'  {e}')
