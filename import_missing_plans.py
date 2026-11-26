# -*- coding: utf-8 -*-
"""
import_missing_plans.py — Cria os planos faltantes identificados pela auditoria:

1. Robôs de Solda TAGs 1-11: plano "Quando Necessário" (15 itens cada)
2. Empilhadeiras Elétricas TAGs 8-33: plano "Quando Necessário" (5 itens cada)
3. Robô de Solda TAG 1: corrige plano 810 de 'horimetro 5000h' para 'duplo 730d/5000h'

NÃO altera planos existentes com execuções.
"""
import sqlite3, openpyxl, unicodedata, re, os, sys
from datetime import datetime
from collections import defaultdict

DB = os.path.join(os.path.dirname(__file__), "manutencao.db")
XL = os.path.join(os.path.dirname(__file__), "App Manutenções (Recuperado).xlsx")

def norm(s):
    if not s: return ""
    s = unicodedata.normalize("NFD", str(s).lower())
    s = "".join(c for c in s if unicodedata.category(c) != "Mn")
    return re.sub(r"\s+", " ", s).strip()

def now():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")

# ── Lê planilha ───────────────────────────────────────────────────────────────
wb = openpyxl.load_workbook(XL, data_only=True)
ws = wb.worksheets[1]  # "Manutenções"

# Estrutura: (tag_str, nome_norm, freq_norm) -> [desc_orig, ...]
xl_tarefas = defaultdict(list)
COLS = 15
for row in ws.iter_rows(min_row=2, values_only=True):
    row = list(row) + [None] * COLS
    rev, id_t, tag, eq, desc, freq = row[:6]
    if tag is None or not eq or not desc: continue
    tag_str = str(int(tag)) if isinstance(tag, (int, float)) else str(tag).strip()
    freq_n = norm(str(freq)) if freq else ""
    xl_tarefas[(tag_str, norm(str(eq)), freq_n)].append(str(desc).strip())

# ── Banco ─────────────────────────────────────────────────────────────────────
conn = sqlite3.connect(DB)
conn.row_factory = sqlite3.Row
c = conn.cursor()

def extract_tag(codigo):
    if not codigo: return None
    m = re.match(r"^(\d+)", str(codigo))
    return m.group(1) if m else None

c.execute("""
    SELECT e.id, e.codigo, e.nome, e.fabrica, s.nome as setor
    FROM equipamentos e LEFT JOIN setores s ON s.id=e.setor_id
""")
db_equips = {r["id"]: dict(r) for r in c.fetchall()}

# Índice (tag, nome_norm) -> [eq_id]
from collections import defaultdict as dd2
by_tag_nome = dd2(list)
for eid, eq in db_equips.items():
    t = extract_tag(eq["codigo"])
    if t:
        by_tag_nome[(t, norm(eq["nome"]))].append(eid)

def find_equip(tag_str, nome_norm):
    direct = by_tag_nome.get((tag_str, nome_norm), [])
    if direct: return direct
    hits = []
    for (t, n), ids in by_tag_nome.items():
        if t == tag_str and (nome_norm in n or n in nome_norm):
            hits.extend(ids)
    return hits

# Admin user para criado_por
c.execute("SELECT id FROM usuarios WHERE papel='admin' LIMIT 1")
row_u = c.fetchone()
admin_id = row_u["id"] if row_u else 1

criados = 0
atualizados = 0

try:
    c.execute("BEGIN")

    # ── 1. PLANOS QUANDO NECESSÁRIO ───────────────────────────────────────────
    QUANDO_FREQS = {"quando necessario", "sempre que necessario"}

    for (tag_str, nome_n, freq_n), descs in sorted(xl_tarefas.items()):
        if freq_n not in QUANDO_FREQS:
            continue

        eq_ids = find_equip(tag_str, nome_n)
        if not eq_ids:
            continue

        for eid in eq_ids:
            eq = db_equips[eid]

            # Verifica se já existe plano quando_necessario para este equipamento
            c.execute("""
                SELECT id FROM planos_preventivos
                WHERE equipamento_id=? AND tipo_gatilho='quando_necessario' AND ativo=1
            """, (eid,))
            existing = c.fetchone()
            if existing:
                pid = existing["id"]
                # Verifica se checklist está vazio ou diferente
                c.execute("SELECT COUNT(*) FROM plano_checklist WHERE plano_id=?", (pid,))
                n_items = c.fetchone()[0]
                if n_items == 0:
                    for ordem, item in enumerate(descs):
                        c.execute("INSERT INTO plano_checklist (plano_id, item, ordem) VALUES (?,?,?)",
                                  (pid, item, ordem))
                    print(f"  Plano {pid} existente ({eq['codigo']}): {len(descs)} itens adicionados")
                    atualizados += 1
                else:
                    print(f"  Plano {pid} existente ({eq['codigo']}): checklist já preenchido ({n_items} itens) — ignorado")
                continue

            # Busca executor de referência (de outro plano do mesmo equipamento)
            c.execute("SELECT executor_id FROM planos_preventivos WHERE equipamento_id=? AND executor_id IS NOT NULL LIMIT 1", (eid,))
            ref = c.fetchone()
            executor_id = ref["executor_id"] if ref else None

            c.execute("""
                INSERT INTO planos_preventivos
                (equipamento_id, nome, tipo_gatilho, executor_id, ativo, criado_em, criado_por)
                VALUES (?, ?, 'quando_necessario', ?, 1, ?, ?)
            """, (eid, "Manutenção Quando Necessário", executor_id, now(), admin_id))
            pid = c.lastrowid

            for ordem, item in enumerate(descs):
                c.execute("INSERT INTO plano_checklist (plano_id, item, ordem) VALUES (?,?,?)",
                          (pid, item, ordem))

            print(f"  Criado plano ID {pid} ({eq['codigo']} — {eq['nome']}): {len(descs)} itens")
            criados += 1

    # ── 2. PLANO DUPLO: Robô de Solda TAG 1 (5000h ou 2 anos) ────────────────
    DUPLO_FREQ = "5000h ou a cada 2 anos"

    for (tag_str, nome_n, freq_n), descs in sorted(xl_tarefas.items()):
        if freq_n != DUPLO_FREQ:
            continue

        eq_ids = find_equip(tag_str, nome_n)
        if not eq_ids:
            continue

        for eid in eq_ids:
            eq = db_equips[eid]

            # Verifica se já existe plano duplo
            c.execute("""
                SELECT id, tipo_gatilho, intervalo_dias, intervalo_horas
                FROM planos_preventivos
                WHERE equipamento_id=? AND ativo=1
                  AND (tipo_gatilho IN ('duplo','horimetro'))
                  AND (intervalo_horas=5000 OR intervalo_horas IS NULL)
            """, (eid,))
            existing = c.fetchone()

            if existing:
                pid = existing["id"]
                if existing["tipo_gatilho"] != "duplo" or existing["intervalo_dias"] != 730:
                    # Atualiza para duplo com 730 dias
                    c.execute("""
                        UPDATE planos_preventivos
                        SET tipo_gatilho='duplo', intervalo_dias=730,
                            intervalo_horas=5000, atualizado_em=?
                        WHERE id=?
                    """, (now(), pid))
                    print(f"  Plano {pid} ({eq['codigo']}): atualizado para duplo (730d/5000h)")
                    atualizados += 1

                # Garante checklist
                c.execute("SELECT COUNT(*) FROM plano_checklist WHERE plano_id=?", (pid,))
                n_items = c.fetchone()[0]
                if n_items == 0:
                    for ordem, item in enumerate(descs):
                        c.execute("INSERT INTO plano_checklist (plano_id, item, ordem) VALUES (?,?,?)",
                                  (pid, item, ordem))
                    print(f"    {len(descs)} itens adicionados ao plano {pid}")
                else:
                    print(f"    Plano {pid}: checklist já tem {n_items} itens — mantido")
            else:
                # Cria plano duplo novo
                c.execute("SELECT executor_id FROM planos_preventivos WHERE equipamento_id=? AND executor_id IS NOT NULL LIMIT 1", (eid,))
                ref = c.fetchone()
                executor_id = ref["executor_id"] if ref else None

                c.execute("""
                    INSERT INTO planos_preventivos
                    (equipamento_id, nome, tipo_gatilho, intervalo_dias, intervalo_horas,
                     executor_id, ativo, criado_em, criado_por)
                    VALUES (?, '5000h ou 2 anos', 'duplo', 730, 5000, ?, 1, ?, ?)
                """, (eid, executor_id, now(), admin_id))
                pid = c.lastrowid

                for ordem, item in enumerate(descs):
                    c.execute("INSERT INTO plano_checklist (plano_id, item, ordem) VALUES (?,?,?)",
                              (pid, item, ordem))
                print(f"  Criado plano ID {pid} duplo ({eq['codigo']}): {len(descs)} itens")
                criados += 1

    conn.commit()
    print(f"\nOK — Transação confirmada.")
    print(f"  Planos criados:     {criados}")
    print(f"  Planos atualizados: {atualizados}")

except Exception as e:
    conn.rollback()
    print(f"\nERRO — transação revertida: {e}")
    import traceback; traceback.print_exc()
finally:
    conn.close()
