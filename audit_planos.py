"""
audit_planos.py — Compara planilha de manutenção com o banco de dados.
Gera audit_report.txt com discrepâncias (NÃO altera nada no banco).
"""
import sqlite3, openpyxl, re, unicodedata, os

XL   = os.path.join(os.path.dirname(__file__), "App Manutenções (Recuperado).xlsx")
DB   = os.path.join(os.path.dirname(__file__), "manutencao.db")
OUT  = os.path.join(os.path.dirname(__file__), "audit_report.txt")

# ── Mapeamento frequência → (dias, horas, externo) ──────────────────────────
FREQ_MAP = {
    "diária":                   (1,     None,  False),
    "diaria":                   (1,     None,  False),
    "semanal":                  (7,     None,  False),
    "quinzenal":                (15,    None,  False),
    "quinzenal (jun, jul, ago, set,out)": (15, None, False),
    "mensal":                   (30,    None,  False),
    "bimestral":                (60,    None,  False),
    "trimestral":               (90,    None,  False),
    "semestral":                (180,   None,  False),
    "anual":                    (365,   None,  False),
    "anual ":                   (365,   None,  False),
    "anual externa":            (365,   None,  True),
    "a cada 30 meses":          (900,   None,  False),
    "a cada 4 anos":            (1460,  None,  False),
    "a cada 5 anos":            (1825,  None,  False),
    "anual/a cada 2000h":       (365,   2000,  False),
    "anual/a cada 300h":        (365,   300,   False),
    "5000h ou a cada 2 anos":   (730,   5000,  False),
    "quando necessário":        (None,  None,  False),
    "sempre que necessário":    (None,  None,  False),
}
def parse_freq(f):
    if not f:
        return None
    fs = str(f).strip().lower()
    if fs in FREQ_MAP:
        return FREQ_MAP[fs]
    # horas puras: "240h", "360h", etc.
    m = re.match(r'^(\d+)\s*h\s*$', fs)
    if m:
        return (None, int(m.group(1)), False)
    return None  # frequência não reconhecida

def norm(s):
    if not s:
        return ""
    s = unicodedata.normalize('NFD', str(s).lower())
    s = ''.join(c for c in s if unicodedata.category(c) != 'Mn')
    return re.sub(r'\s+', ' ', s).strip()

# ── Lê banco ─────────────────────────────────────────────────────────────────
conn = sqlite3.connect(DB)
conn.row_factory = sqlite3.Row
c = conn.cursor()

c.execute("""
    SELECT e.id, e.codigo, e.nome, e.fabrica, s.nome as setor
    FROM equipamentos e
    LEFT JOIN setores s ON s.id=e.setor_id
""")
db_equips = {r['id']: dict(r) for r in c.fetchall()}

c.execute("""
    SELECT pp.id, pp.equipamento_id, pp.nome, pp.tipo_gatilho,
           pp.intervalo_dias, pp.intervalo_horas, pp.manutencao_externa,
           pp.fornecedor, pp.ativo
    FROM planos_preventivos pp
    WHERE pp.ativo=1
""")
db_planos_raw = c.fetchall()

# Agrupa planos por equipamento
db_planos = {}  # eq_id -> list of plano dicts
for p in db_planos_raw:
    eid = p['equipamento_id']
    db_planos.setdefault(eid, []).append(dict(p))

# Também coleta equipamentos extras (planos_equipamentos)
c.execute("SELECT plano_id, equipamento_id FROM planos_equipamentos")
planos_extras = {}
for row in c.fetchall():
    planos_extras.setdefault(row['plano_id'], []).append(row['equipamento_id'])

conn.close()

# ── Lê planilha ──────────────────────────────────────────────────────────────
wb = openpyxl.load_workbook(XL, data_only=True)

# === Aba "Manutenções" ===
ws_man = wb['Manutenções']
# Estrutura: (tag, nome_equip) -> {freq_norm -> [tarefas]}
xl_equips = {}  # (tag_str, nome_norm) -> {freq_norm: [desc, ...], '_nome_orig': str, '_tag': int}
for row in ws_man.iter_rows(min_row=2, values_only=True):
    rev, id_t, tag, eq, desc, freq, tipo, resp, tempo, ult, prox, parada, mat, instr, ativa = (list(row)+[None]*15)[:15]
    if tag is None or not eq:
        continue
    tag_str = str(int(tag)) if isinstance(tag, (int, float)) else str(tag).strip()
    nome_n  = norm(eq)
    key = (tag_str, nome_n)
    if key not in xl_equips:
        xl_equips[key] = {'_nome_orig': str(eq).strip(), '_tag': tag_str, '_tarefas': {}}
    fn = norm(freq) if freq else None
    if fn:
        xl_equips[key]['_tarefas'].setdefault(fn, [])
        if desc:
            xl_equips[key]['_tarefas'][fn].append(str(desc).strip())

# === Aba "Manutenções Rauber" ===
ws_rau = wb['Manutenções Rauber']
rauber_equips = {}  # nome_norm -> {freq_norm: [tarefas]}
cur_eq = None
for row in ws_rau.iter_rows(min_row=1, values_only=True):
    eq_name, setor, desc, freq = (list(row)+[None]*4)[:4]
    if eq_name:
        cur_eq = norm(str(eq_name).replace('\n', ' '))
        rauber_equips.setdefault(cur_eq, {'_nome_orig': str(eq_name).strip(), '_tarefas': {}})
    if cur_eq and desc:
        fn = norm(freq) if freq else 'trimestral'  # default trimestral se em branco
        rauber_equips[cur_eq]['_tarefas'].setdefault(fn, [])
        rauber_equips[cur_eq]['_tarefas'][fn].append(str(desc).strip())

# ── Extrai TAG do código do equipamento no banco ──────────────────────────────
def extract_tag(codigo):
    if not codigo:
        return None
    m = re.match(r'^(\d+)', str(codigo))
    return m.group(1) if m else None

# Índice DB por (tag, nome_norm) e por nome_norm
db_by_tag_nome = {}  # (tag_str, nome_norm) -> [eq_id, ...]
db_by_nome     = {}  # nome_norm -> [eq_id, ...]
for eid, eq in db_equips.items():
    tag = extract_tag(eq['codigo'])
    nn  = norm(eq['nome'])
    if tag:
        db_by_tag_nome.setdefault((tag, nn), []).append(eid)
    db_by_nome.setdefault(nn, []).append(eid)

def find_db_equip(tag_str, nome_norm):
    """Retorna lista de IDs de equipamentos no banco que correspondem a (tag, nome)."""
    direct = db_by_tag_nome.get((tag_str, nome_norm), [])
    if direct:
        return direct
    # Tenta match parcial por nome
    hits = []
    for (t, n), ids in db_by_tag_nome.items():
        if t == tag_str and (nome_norm in n or n in nome_norm):
            hits.extend(ids)
    return hits

# ── Classifica frequência esperada em "chave de plano" ────────────────────────
def freq_key(freq_norm):
    """Retorna uma chave comparável com o plano no banco."""
    r = parse_freq(freq_norm)
    if not r:
        return None
    dias, horas, ext = r
    if horas and not dias:
        return ('horimetro', horas)
    if dias:
        return ('tempo', dias, ext)
    return None

def plano_matches_freq(plano, fkey):
    """Verifica se um plano no banco corresponde à freq esperada."""
    if fkey is None:
        return False
    if fkey[0] == 'horimetro':
        return plano['tipo_gatilho'] == 'horimetro' and abs((plano['intervalo_horas'] or 0) - fkey[1]) < 1
    if fkey[0] == 'tempo':
        _, dias, ext = fkey
        if plano['tipo_gatilho'] != 'tempo':
            return False
        if abs((plano['intervalo_dias'] or 0) - dias) > 0:
            return False
        # ext: se esperado externo, verifica; se não, ignora (pode estar marcado como ext erroneamente)
        return True
    return False

# ── Gera relatório ────────────────────────────────────────────────────────────
lines = []
def p(s=""): lines.append(s)

p("=" * 90)
p("RELATÓRIO DE AUDITORIA — PLANOS DE MANUTENÇÃO")
p("Planilha vs Banco de Dados")
p("=" * 90)

total_ok = 0
planos_a_criar = []
planos_externos_sem_flag = []
planos_nao_mapeados = []
equips_nao_encontrados = []

# === PARTE 1: Aba Manutenções ===
p("\n" + "─" * 90)
p("PARTE 1 — ABA 'Manutenções' (planos internos e horímetro)")
p("─" * 90)

for (tag_str, nome_n), info in sorted(xl_equips.items(), key=lambda x: (int(x[0][0]) if x[0][0].isdigit() else 999, x[0][1])):
    nome_orig = info['_nome_orig']
    tarefas   = info['_tarefas']
    db_ids    = find_db_equip(tag_str, nome_n)

    if not db_ids:
        equips_nao_encontrados.append((tag_str, nome_orig))
        p(f"\n  [NÃO MAPEADO] TAG {tag_str} | {nome_orig}")
        p(f"    → Equipamento não encontrado no banco.")
        continue

    for eid in db_ids:
        eq = db_equips[eid]
        eq_planos = db_planos.get(eid, [])
        p(f"\n  TAG {tag_str} | {nome_orig}  →  ID {eid} [{eq['codigo']}] ({eq['fabrica']})")

        for fn, descs in sorted(tarefas.items()):
            fkey = freq_key(fn)
            parsed = parse_freq(fn)

            if parsed is None:
                p(f"    [{fn.upper():30s}] frequência não reconhecida — ignorado")
                continue

            dias, horas, e_ext = parsed
            is_horimetro = (horas and not dias)

            # Procura plano correspondente no banco
            match = next((pp for pp in eq_planos if plano_matches_freq(pp, fkey)), None)

            if match:
                # Verifica flag externo
                if e_ext and not match['manutencao_externa']:
                    planos_externos_sem_flag.append({
                        'eq_id': eid, 'eq_codigo': eq['codigo'], 'eq_nome': eq['nome'],
                        'plano_id': match['id'], 'plano_nome': match['nome'],
                        'freq': fn
                    })
                    p(f"    [EXTERNO NÃO MARCADO] {fn:30s} → plano ID {match['id']} '{match['nome']}' (falta flag ext)")
                else:
                    total_ok += 1
                    p(f"    [OK] {fn:30s} → plano ID {match['id']} '{match['nome']}'")
            else:
                tipo = 'horimetro' if is_horimetro else 'tempo'
                planos_a_criar.append({
                    'eq_id': eid, 'eq_codigo': eq['codigo'], 'eq_nome': eq['nome'],
                    'freq_orig': fn, 'dias': dias, 'horas': horas, 'externo': e_ext,
                    'tipo': tipo, 'n_tarefas': len(descs)
                })
                p(f"    [FALTA PLANO] {fn:30s} → nenhum plano encontrado no banco")

# Verifica planos no banco sem correspondência na planilha
p("\n\n" + "─" * 90)
p("PARTE 1b — PLANOS NO BANCO SEM CORRESPONDÊNCIA NA PLANILHA")
p("─" * 90)
planos_suspeitos = []
for (tag_str, nome_n), info in xl_equips.items():
    db_ids = find_db_equip(tag_str, nome_n)
    for eid in db_ids:
        eq_planos = db_planos.get(eid, [])
        nome_orig = info['_nome_orig']
        tarefas   = info['_tarefas']

        freqs_esperadas = set()
        for fn in tarefas:
            fk = freq_key(fn)
            if fk:
                freqs_esperadas.add(fk)

        for pp in eq_planos:
            if pp['tipo_gatilho'] == 'horimetro':
                fk = ('horimetro', pp['intervalo_horas'] or 0)
            else:
                fk = ('tempo', pp['intervalo_dias'] or 0, bool(pp['manutencao_externa']))
                # ignora o flag ext na chave de comparação
                fk2 = ('tempo', pp['intervalo_dias'] or 0, False)
                if fk2 in freqs_esperadas or fk in freqs_esperadas:
                    continue
                fk = fk2  # compara sem ext

            if fk not in freqs_esperadas:
                eq = db_equips[eid]
                planos_suspeitos.append({
                    'eq_id': eid, 'eq_codigo': eq['codigo'], 'eq_nome': eq['nome'],
                    'plano_id': pp['id'], 'plano_nome': pp['nome'],
                    'intervalo_dias': pp['intervalo_dias'], 'intervalo_horas': pp['intervalo_horas'],
                    'tipo': pp['tipo_gatilho'], 'tag': tag_str, 'xl_nome': nome_orig
                })

if planos_suspeitos:
    p(f"\n  Total planos suspeitos (banco tem, planilha não tem): {len(planos_suspeitos)}")
    for s in planos_suspeitos:
        if s['tipo'] == 'horimetro':
            desc = f"{s['intervalo_horas']}h"
        else:
            desc = f"{s['intervalo_dias']} dias"
        p(f"  [SUSPEITO] ID {s['eq_id']} [{s['eq_codigo']}] {s['eq_nome'][:35]:35s}"
          f"  plano ID {s['plano_id']} '{s['plano_nome'][:35]}' ({desc})")
        p(f"           → Planilha TAG {s['tag']} '{s['xl_nome']}' não tem essa frequência")
else:
    p("\n  Nenhum plano suspeito encontrado.")

# === PARTE 2: Aba Rauber ===
p("\n\n" + "─" * 90)
p("PARTE 2 — ABA 'Manutenções Rauber' (equipamentos Rauber — provávelmente externos)")
p("─" * 90)
for nome_n, info in sorted(rauber_equips.items()):
    nome_orig = info['_nome_orig']
    tarefas   = info['_tarefas']

    # Tenta encontrar no banco por nome parcial
    hits = []
    for nn, ids in db_by_nome.items():
        if nome_n[:15] in nn or nn[:15] in nome_n:
            hits.extend(ids)
    # Remove duplicados
    hits = list(dict.fromkeys(hits))

    p(f"\n  '{nome_orig[:60]}'")
    if not hits:
        p(f"    → NÃO ENCONTRADO no banco")
    else:
        for eid in hits[:3]:
            eq = db_equips[eid]
            p(f"    → Match: ID {eid} [{eq['codigo']}] {eq['nome']} ({eq['fabrica']})")
    for fn, descs in tarefas.items():
        p(f"    Freq '{fn}': {len(descs)} tarefa(s)")

# === RESUMO ===
p("\n\n" + "=" * 90)
p("RESUMO EXECUTIVO")
p("=" * 90)
p(f"  Planos OK (planilha = banco):               {total_ok}")
p(f"  Planos a CRIAR no banco:                    {len(planos_a_criar)}")
p(f"  Planos com flag EXTERNO faltando:           {len(planos_externos_sem_flag)}")
p(f"  Planos SUSPEITOS (banco tem, planilha não): {len(planos_suspeitos)}")
p(f"  Equipamentos NÃO MAPEADOS (planilha→banco): {len(equips_nao_encontrados)}")

if planos_a_criar:
    p("\n  ── Planos a criar ──")
    for x in planos_a_criar[:50]:
        ext_tag = " [EXTERNO]" if x['externo'] else ""
        p(f"    {x['eq_codigo']:15s} {x['eq_nome'][:35]:35s} | {x['freq_orig']:25s}{ext_tag}")

if planos_externos_sem_flag:
    p("\n  ── Planos externos sem flag ──")
    for x in planos_externos_sem_flag:
        p(f"    Plano ID {x['plano_id']} | {x['eq_codigo']:15s} {x['eq_nome'][:30]:30s} | {x['freq']}")

if equips_nao_encontrados:
    p("\n  ── Equipamentos não mapeados ──")
    for tag, nome in equips_nao_encontrados[:30]:
        p(f"    TAG {tag} | {nome}")

report = "\n".join(lines)
with open(OUT, 'w', encoding='utf-8') as f:
    f.write(report)
# Imprime apenas o resumo final (evita erro de encoding no terminal)
for line in lines:
    if line.startswith("RESUMO") or line.startswith("  ") or line.startswith("="):
        try:
            print(line)
        except UnicodeEncodeError:
            print(line.encode('ascii', 'replace').decode())
print(f"\nRelatório completo salvo em: {OUT}")
