# -*- coding: utf-8 -*-
import sqlite3, os

DB = os.path.join(os.path.dirname(__file__), "manutencao.db")
ITEM_CORRETO = "Retirar a umidade do reservatório de ar do compressor antes de iniciar o trabalho."

conn = sqlite3.connect(DB)
c = conn.cursor()

c.execute("UPDATE plano_checklist SET item=? WHERE id=3027", (ITEM_CORRETO,))
print(f"Atualizado: {c.rowcount} linha(s) | ID 3027")

# Verifica
c.execute("SELECT id, item FROM plano_checklist WHERE id=3027")
r = c.fetchone()
print(f"Resultado: {repr(r[1])}")

conn.commit()
conn.close()
