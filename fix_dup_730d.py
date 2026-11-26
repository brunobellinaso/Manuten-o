# -*- coding: utf-8 -*-
"""
fix_dup_730d.py
Desativa planos tempo/730d dos Robos de Solda TAGs 2-11 que ficaram
duplicados apos a criacao dos planos duplo/730d/5000h corretos.
"""
import sqlite3, os

DB = os.path.join(os.path.dirname(__file__), "manutencao.db")

# Planos "Manutencao 5000h ou a cada 2 anos" com tipo_gatilho='tempo' (sem horas)
# que foram substituidos pelos planos duplo/730d/5000h (IDs 844-853)
PLANOS_DUPLICATAS = [620, 624, 629, 634, 639, 644, 649, 654, 659, 664]

conn = sqlite3.connect(DB)
conn.row_factory = sqlite3.Row
c = conn.cursor()

try:
    c.execute("BEGIN")
    for pid in PLANOS_DUPLICATAS:
        c.execute("SELECT id, equipamento_id, nome, tipo_gatilho, intervalo_dias, ativo FROM planos_preventivos WHERE id=?", (pid,))
        r = c.fetchone()
        if r:
            print(f"  Plano {r['id']} | eq {r['equipamento_id']} | {r['tipo_gatilho']}/{r['intervalo_dias']}d | ativo={r['ativo']} | {r['nome']}")
            if r['ativo']:
                c.execute("UPDATE planos_preventivos SET ativo=0 WHERE id=?", (pid,))
                print(f"    -> desativado")
            else:
                print(f"    -> já estava inativo")
        else:
            print(f"  Plano {pid}: nao encontrado")
    conn.commit()
    print(f"\nOK — {len(PLANOS_DUPLICATAS)} planos processados")
except Exception as e:
    conn.rollback()
    print(f"ERRO: {e}")
    import traceback; traceback.print_exc()
finally:
    conn.close()
