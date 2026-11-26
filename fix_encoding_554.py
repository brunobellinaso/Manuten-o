# -*- coding: utf-8 -*-
import sqlite3, os

DB = os.path.join(os.path.dirname(__file__), "manutencao.db")

FIXES = {
    3028: "Manutenção externa realizada por técnico da Trumpf, conforme manual",
}

conn = sqlite3.connect(DB)
c = conn.cursor()

try:
    c.execute("BEGIN")
    for item_id, texto in FIXES.items():
        c.execute("UPDATE plano_checklist SET item=? WHERE id=?", (texto, item_id))
        print(f"ID {item_id}: {c.rowcount} linha(s) atualizada(s)")
        # Verifica
        c.execute("SELECT item FROM plano_checklist WHERE id=?", (item_id,))
        r = c.fetchone()
        print(f"  Stored: {repr(r[0][:30])}")
    conn.commit()
    print("OK")
except Exception as e:
    conn.rollback()
    print(f"ERRO: {e}")
finally:
    conn.close()
