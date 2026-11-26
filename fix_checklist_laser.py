"""
fix_checklist_laser.py — Corrige os itens de checklist incorretos do equipamento 525 (Máquina Laser).

Problemas:
1. Trimestral (ID 455): 7 itens extras de outro equipamento (robô de solda) nas posições 0-6
2. Semestral (ID 560): 2 itens extras ("trocar filtro" e "vazamento torneiras") nas posições 3-4
3. Anual (ID 561): manutencao_externa deveria ser 1 (serviço Trumpf)
"""
import sqlite3, os
from datetime import datetime

DB = os.path.join(os.path.dirname(__file__), "manutencao.db")

# Itens extras a remover do trimestral (ID 455) — de outro equipamento (robô de solda)
EXTRAS_TRIMESTRAL = [
    "Limpeza",
    "Verificar engrenagens",
    "Verificar navalha",
    "Verificar correia",
    "Verificar roldanas",
    "Verificar  base giratoria do rolo de arame",
]
# O 7.º item a remover (verificação do quadro) — identificado por substring para não quebrar em variações de acento
EXTRA_TRIMESTRAL_QUADRO = "quadro de comando"

# Itens extras a remover do semestral (ID 560)
EXTRAS_SEMESTRAL = [
    "Verificar necessidade de trocar o filtro.",
    "Verificar vazamento nas torneiras.",
]

conn = sqlite3.connect(DB)
conn.row_factory = sqlite3.Row
c = conn.cursor()

try:
    c.execute("BEGIN")

    # ── 1. Trimestral: remove os 7 itens extras ─────────────────────────────
    c.execute("SELECT id, ordem, item FROM plano_checklist WHERE plano_id=455 ORDER BY ordem")
    rows = c.fetchall()

    to_delete_ids = []
    for row in rows:
        item_lower = row['item'].strip().lower()
        if any(row['item'].strip() == e for e in EXTRAS_TRIMESTRAL):
            to_delete_ids.append(row['id'])
        elif EXTRA_TRIMESTRAL_QUADRO in item_lower:
            to_delete_ids.append(row['id'])

    print(f"Trimestral ID 455 — itens a remover: {len(to_delete_ids)}")

    for rid in to_delete_ids:
        c.execute("DELETE FROM plano_checklist WHERE id=?", (rid,))

    # Re-numera os itens restantes a partir de 0
    c.execute("SELECT id FROM plano_checklist WHERE plano_id=455 ORDER BY ordem")
    restantes = c.fetchall()
    for nova_ordem, row in enumerate(restantes):
        c.execute("UPDATE plano_checklist SET ordem=? WHERE id=?", (nova_ordem, row['id']))
    print(f"  Itens restantes re-numerados: {len(restantes)}")

    # ── 2. Semestral: remove os 2 itens extras ──────────────────────────────
    del_sem = 0
    for extra in EXTRAS_SEMESTRAL:
        c.execute("DELETE FROM plano_checklist WHERE plano_id=560 AND item=?", (extra,))
        del_sem += c.rowcount

    print(f"\nSemestral ID 560 — itens removidos: {del_sem}")

    # Re-numera
    c.execute("SELECT id FROM plano_checklist WHERE plano_id=560 ORDER BY ordem")
    restantes_sem = c.fetchall()
    for nova_ordem, row in enumerate(restantes_sem):
        c.execute("UPDATE plano_checklist SET ordem=? WHERE id=?", (nova_ordem, row['id']))
    print(f"  Itens restantes re-numerados: {len(restantes_sem)}")

    # ── 3. Anual: marca como manutenção externa ──────────────────────────────
    c.execute("""
        UPDATE planos_preventivos
        SET manutencao_externa=1, atualizado_em=?
        WHERE id=561
    """, (datetime.now().strftime('%Y-%m-%d %H:%M:%S'),))
    print(f"\nAnual ID 561 — manutencao_externa atualizado: {c.rowcount} linha(s)")

    conn.commit()
    print("\nOK — Transação confirmada.")

    # ── Verificação final ────────────────────────────────────────────────────
    print("\n=== Estado final ===")
    for pid, nome in [(455, "Trimestral"), (560, "Semestral"), (561, "Anual")]:
        c.execute("SELECT id, nome, manutencao_externa FROM planos_preventivos WHERE id=?", (pid,))
        p = c.fetchone()
        c.execute("SELECT item FROM plano_checklist WHERE plano_id=? ORDER BY ordem", (pid,))
        items = c.fetchall()
        print(f"\n{nome} (ID {pid}) | externa={p['manutencao_externa']} | {len(items)} itens:")
        for i, row in enumerate(items, 1):
            print(f"  {i:>2}. {row['item']}")

except Exception as e:
    conn.rollback()
    print(f"\nERRO — transação revertida: {e}")
    raise
finally:
    conn.close()
