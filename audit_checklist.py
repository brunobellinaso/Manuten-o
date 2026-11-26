"""
audit_checklist.py — Auditoria completa: compara itens de checklist de TODOS os planos
no banco contra a planilha. NÃO altera nada no banco.

Saída: audit_checklist_report.txt
Resumo impresso no terminal.
"""
import sqlite3, openpyxl, re, unicodedata, os
from collections import defaultdict

XL  = os.path.join(os.path.dirname(__file__), "App Manutenções (Recuperado).xlsx")
DB  = os.path.join(os.path.dirname(__file__), "manutencao.db")
OUT = os.path.join(os.path.dirname(__file__), "audit_checklist_report.txt")

# ── Utilidades ────────────────────────────────────────────────────────────────
def norm(s):
    if not s: return ""
    s = unicodedata.normalize('NFD', str(s).lower())
    s = ''.join(c for c in s if unicodedata.category(c) != 'Mn')
    return re.sub(r'\s+', ' ', s).strip()

FREQ_MAP = {
    "diaria":                    (1,    None,  False),
    "semanal":                   (7,    None,  False),
    "quinzenal":                 (15,   None,  False),
    "quinzenal (jun, jul, ago, set,out)": (15, None, False),
    "mensal":                    (30,   None,  False),
    "bimestral":                 (60,   None,  False),
    "trimestral":                (90,   None,  False),
    "semestral":                 (180,  None,  False),
    "anual":                     (365,  None,  False),
    "anual ":                    (365,  None,  False),
    "anual externa":             (365,  None,  True),
    "a cada 30 meses":           (900,  None,  False),
    "a cada 4 anos":             (1460, None,  False),
    "a cada 5 anos":             (1825, None,  False),
    "anual/a cada 2000h":        (365,  2000,  False),
    "anual/a cada 300h":         (365,  300,   False),
    "5000h ou a cada 2 anos":    (730,  5000,  False),
    "quando necessario":         (None, None,  False),
    "sempre que necessario":     (None, None,  False),
}

def parse_freq(f):
    if not f: return None
    fs = norm(str(f))
    if fs in FREQ_MAP: return FREQ_MAP[fs]
    m = re.match(r'^(\d+)\s*h$', fs)
    if m: return (None, int(m.group(1)), False)
    return None

def freq_key(freq_str):
    r = parse_freq(freq_str)
    if not r: return None
    dias, horas, ext = r
    if dias is None and horas is None: return ('quando_necessario',)
    if dias and horas: return ('duplo', dias, horas)
    if horas: return ('horimetro', horas)
    if dias: return ('tempo', dias)
    return None

def plano_matches(plano, fkey):
    if not fkey: return False
    if fkey[0] == 'quando_necessario':
        return plano['tipo_gatilho'] == 'quando_necessario'
    if fkey[0] == 'duplo':
        _, dias, horas = fkey
        return (plano['tipo_gatilho'] == 'duplo' and
                abs((plano['intervalo_dias'] or 0) - dias) <= 1 and
                abs((plano['intervalo_horas'] or 0) - horas) < 1)
    if fkey[0] == 'horimetro':
        return plano['tipo_gatilho'] == 'horimetro' and abs((plano['intervalo_horas'] or 0) - fkey[1]) < 1
    if fkey[0] == 'tempo':
        return plano['tipo_gatilho'] == 'tempo' and (plano['intervalo_dias'] or 0) == fkey[1]
    return False

def extract_tag(codigo):
    if not codigo: return None
    m = re.match(r'^(\d+)', str(codigo))
    return m.group(1) if m else None

# ── Banco ─────────────────────────────────────────────────────────────────────
conn = sqlite3.connect(DB)
conn.row_factory = sqlite3.Row
c = conn.cursor()

c.execute("SELECT e.id, e.codigo, e.nome, e.fabrica, s.nome as setor FROM equipamentos e LEFT JOIN setores s ON s.id=e.setor_id")
db_equips = {r['id']: dict(r) for r in c.fetchall()}

c.execute("SELECT id, equipamento_id, nome, tipo_gatilho, intervalo_dias, intervalo_horas, manutencao_externa, ativo FROM planos_preventivos WHERE ativo=1")
db_planos_raw = c.fetchall()
db_planos = defaultdict(list)
for p in db_planos_raw:
    db_planos[p['equipamento_id']].append(dict(p))

# Checklist de todos os planos
c.execute("SELECT plano_id, item, ordem FROM plano_checklist ORDER BY plano_id, ordem")
db_checklist = defaultdict(list)
for row in c.fetchall():
    db_checklist[row['plano_id']].append(norm(row['item']))

conn.close()

# Índice DB por (tag, nome_norm)
db_by_tag_nome = defaultdict(list)
db_by_nome = defaultdict(list)
for eid, eq in db_equips.items():
    tag = extract_tag(eq['codigo'])
    nn = norm(eq['nome'])
    if tag:
        db_by_tag_nome[(tag, nn)].append(eid)
    db_by_nome[nn].append(eid)

def find_db_equip(tag_str, nome_norm):
    direct = db_by_tag_nome.get((tag_str, nome_norm), [])
    if direct: return direct
    hits = []
    for (t, n), ids in db_by_tag_nome.items():
        if t == tag_str and (nome_norm in n or n in nome_norm):
            hits.extend(ids)
    return hits

# ── Planilha ──────────────────────────────────────────────────────────────────
wb = openpyxl.load_workbook(XL, data_only=True)
ws = wb.worksheets[1]  # "Manutenções" (índice 1)

# Estrutura: (tag_str, nome_norm) -> {freq_norm -> [desc_orig, ...]}
xl_data = {}
COLS = 15
for row in ws.iter_rows(min_row=2, values_only=True):
    row = list(row) + [None] * COLS
    rev, id_t, tag, eq, desc, freq, tipo, resp, tempo, ult, prox, parada, mat, instr, ativa = row[:COLS]
    if tag is None or not eq: continue
    tag_str = str(int(tag)) if isinstance(tag, (int, float)) else str(tag).strip()
    nome_n = norm(eq)
    key = (tag_str, nome_n)
    if key not in xl_data:
        xl_data[key] = {'_nome_orig': str(eq).strip(), '_tarefas': defaultdict(list)}
    fn = norm(freq) if freq else None
    if fn and desc:
        xl_data[key]['_tarefas'][fn].append(str(desc).strip())

# ── Auditoria ─────────────────────────────────────────────────────────────────
lines = []
def p(s=""): lines.append(s)

p("=" * 100)
p("AUDITORIA DE CHECKLIST — TODOS OS EQUIPAMENTOS")
p("Compara itens de checklist do banco contra a planilha, plano a plano.")
p("=" * 100)

# Contadores
cnt_planos_ok = 0
cnt_planos_extra = 0
cnt_planos_faltando = 0
cnt_flag_errado = 0
cnt_sem_plano = 0

# Detalhes para resumo final
problemas = []  # (eq_codigo, eq_nome, plano_id, plano_nome, tipo_problema, detalhes)

for (tag_str, nome_n), info in sorted(xl_data.items(),
        key=lambda x: (int(x[0][0]) if x[0][0].isdigit() else 999, x[0][1])):
    nome_orig = info['_nome_orig']
    tarefas   = info['_tarefas']
    db_ids    = find_db_equip(tag_str, nome_n)

    if not db_ids:
        p(f"\n[NAO MAPEADO] TAG {tag_str} | {nome_orig}")
        continue

    for eid in db_ids:
        eq       = db_equips[eid]
        eq_planos = db_planos.get(eid, [])
        eq_header_done = [False]

        def eq_header():
            if not eq_header_done[0]:
                p(f"\nTAG {tag_str} | {nome_orig}  ->  {eq['codigo']} | ID {eid}")
                eq_header_done[0] = True

        for fn, xl_descs in sorted(tarefas.items()):
            fkey   = freq_key(fn)
            parsed = parse_freq(fn)
            if parsed is None:
                continue  # frequência não reconhecida

            dias, horas, e_ext = parsed

            # Plano correspondente no banco — se houver múltiplos com mesmo intervalo,
            # escolhe o que tem menor discrepância de checklist
            xl_norms_pre = [norm(d) for d in xl_descs]
            candidates = [pp for pp in eq_planos if plano_matches(pp, fkey)]
            if len(candidates) > 1:
                def discrepancy(pp):
                    items = set(db_checklist.get(pp['id'], []))
                    expected = set(xl_norms_pre)
                    return len(items - expected) + len(expected - items)
                match = min(candidates, key=discrepancy)
            elif candidates:
                match = candidates[0]
            else:
                match = None

            if not match:
                eq_header()
                p(f"  [SEM PLANO] {fn.upper():30s} — {len(xl_descs)} item(s) na planilha, nenhum plano no banco")
                cnt_sem_plano += 1
                problemas.append((eq['codigo'], eq['nome'], None, None, 'SEM_PLANO', fn))
                continue

            pid = match['id']
            db_items = db_checklist.get(pid, [])  # já normalizados
            xl_norms = xl_norms_pre  # já calculados acima

            # Itens extras no banco (não estão na planilha)
            extras = [db_items[i] for i, item in enumerate(db_items) if item not in xl_norms]
            # Itens faltando no banco (estão na planilha mas não no banco)
            faltando = [d for d, dn in zip(xl_descs, xl_norms) if dn not in db_items]

            # Flag manutencao_externa errado
            flag_errado = e_ext and not match['manutencao_externa']

            if extras or faltando or flag_errado:
                eq_header()
                status_parts = []
                if extras:   status_parts.append(f"+{len(extras)} extra")
                if faltando: status_parts.append(f"-{len(faltando)} faltando")
                if flag_errado: status_parts.append("flag_ext faltando")
                p(f"  [PROBLEMA] {fn.upper():30s} → plano ID {pid} | {', '.join(status_parts)}")

                if extras:
                    cnt_planos_extra += 1
                    p(f"    Itens EXTRAS no banco (remover):")
                    for item in extras:
                        p(f"      - {item}")
                    problemas.append((eq['codigo'], eq['nome'], pid, match['nome'],
                                      'EXTRA', '\n'.join(extras)))

                if faltando:
                    cnt_planos_faltando += 1
                    p(f"    Itens FALTANDO no banco (adicionar):")
                    for item in faltando:
                        p(f"      + {item}")
                    problemas.append((eq['codigo'], eq['nome'], pid, match['nome'],
                                      'FALTANDO', '\n'.join(faltando)))

                if flag_errado:
                    cnt_flag_errado += 1
                    p(f"    Flag manutencao_externa deveria ser 1 (frequência: {fn})")
                    problemas.append((eq['codigo'], eq['nome'], pid, match['nome'],
                                      'FLAG_EXT', fn))
            else:
                cnt_planos_ok += 1
                # Linha silenciosa para planos OK — não polui o relatório

# ── Resumo ────────────────────────────────────────────────────────────────────
p("\n\n" + "=" * 100)
p("RESUMO")
p("=" * 100)
p(f"  Planos com checklist OK (planilha = banco):     {cnt_planos_ok}")
p(f"  Planos com itens EXTRAS no banco:               {cnt_planos_extra}")
p(f"  Planos com itens FALTANDO no banco:             {cnt_planos_faltando}")
p(f"  Planos com flag manutencao_externa errado:      {cnt_flag_errado}")
p(f"  Frequências sem plano no banco:                 {cnt_sem_plano}")

total_prob = cnt_planos_extra + cnt_planos_faltando + cnt_flag_errado + cnt_sem_plano
p(f"\n  TOTAL DE PROBLEMAS ENCONTRADOS:                 {total_prob}")

if total_prob == 0:
    p("\n  Nenhum problema de checklist encontrado. Base de dados consistente com a planilha.")

# Salva relatório completo
report = "\n".join(lines)
with open(OUT, 'w', encoding='utf-8') as f:
    f.write(report)

# Imprime resumo no terminal (evita erro de encoding)
print("\n" + "=" * 70)
print("AUDITORIA DE CHECKLIST — RESUMO")
print("=" * 70)
print(f"  Planos OK:                  {cnt_planos_ok}")
print(f"  Planos com extras:          {cnt_planos_extra}")
print(f"  Planos com faltando:        {cnt_planos_faltando}")
print(f"  Flag externa errado:        {cnt_flag_errado}")
print(f"  Sem plano no banco:         {cnt_sem_plano}")
print(f"  TOTAL PROBLEMAS:            {total_prob}")
print(f"\nRelatorio completo: {OUT}")

if total_prob > 0:
    print("\nEquipamentos com problemas:")
    vistos = set()
    for eq_cod, eq_nom, pid, pnome, tipo, det in problemas:
        key = (eq_cod, tipo if tipo != 'FALTANDO' else 'FALTANDO')
        if key not in vistos:
            pid_str = f"plano ID {pid}" if pid else "sem plano"
            print(f"  [{tipo}] {eq_cod} | {eq_nom[:40]} | {pid_str}")
            vistos.add(key)
