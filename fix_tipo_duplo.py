# -*- coding: utf-8 -*-
"""
fix_tipo_duplo.py
- Atualiza planos "Anual/a cada Xh" de tipo_gatilho='tempo' para 'duplo'
- Desativa plano 810 (duplicata de 809 para Robo de Solda TAG 1)
"""
import sqlite3, os
from datetime import datetime

DB = os.path.join(os.path.dirname(__file__), "manutencao.db")

COMPRESSOR_2000H = [408, 413, 418, 423, 428, 433, 438, 443, 448]
EMPILHADEIRA_300H = [494, 496, 498, 500, 502, 504, 506, 508, 510,
                     512, 514, 516, 518, 520, 522, 524, 526, 528,
                     530, 532, 534, 536]
EMPILHADEIRA_MOTOR_2000H = [491]
PLANO_DUPLICATA = 810

now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

conn = sqlite3.connect(DB)
c = conn.cursor()

try:
    c.execute("BEGIN")

    # Compressores: tempo/365d → duplo/365d/2000h
    c.execute("""
        UPDATE planos_preventivos
        SET tipo_gatilho='duplo', intervalo_horas=2000
        WHERE id IN ({})
    """.format(",".join(str(i) for i in COMPRESSOR_2000H)))
    n1 = c.rowcount
    print(f"Compressores atualizados para duplo 365d/2000h: {n1} planos")

    # Empilhadeiras Elétricas: tempo/365d → duplo/365d/300h
    c.execute("""
        UPDATE planos_preventivos
        SET tipo_gatilho='duplo', intervalo_horas=300
        WHERE id IN ({})
    """.format(",".join(str(i) for i in EMPILHADEIRA_300H)))
    n2 = c.rowcount
    print(f"Empilhadeiras elétricas atualizadas para duplo 365d/300h: {n2} planos")

    # Empilhadeira Motor: tempo/365d → duplo/365d/2000h
    c.execute("""
        UPDATE planos_preventivos
        SET tipo_gatilho='duplo', intervalo_horas=2000
        WHERE id IN ({})
    """.format(",".join(str(i) for i in EMPILHADEIRA_MOTOR_2000H)))
    n3 = c.rowcount
    print(f"Empilhadeira Motor atualizada para duplo 365d/2000h: {n3} plano")

    # Desativa plano 810 (duplicata sem itens)
    c.execute("UPDATE planos_preventivos SET ativo=0 WHERE id=?", (PLANO_DUPLICATA,))
    n4 = c.rowcount
    print(f"Plano {PLANO_DUPLICATA} desativado: {n4} linha(s)")

    conn.commit()
    total = n1 + n2 + n3
    print(f"\nOK — {total} planos atualizados para tipo duplo, {n4} desativado")

except Exception as e:
    conn.rollback()
    print(f"ERRO — transacao revertida: {e}")
    import traceback; traceback.print_exc()
finally:
    conn.close()
