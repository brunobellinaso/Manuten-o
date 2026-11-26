"""
fix_planos.py — Remove os 103 planos incorretos e cria o plano faltante.
Executa dentro de uma transação — em caso de erro, NADA é salvo.
"""
import sqlite3, re, os
from datetime import datetime

DB  = os.path.join(os.path.dirname(__file__), "manutencao.db")
OUT = os.path.join(os.path.dirname(__file__), "audit_report.txt")

def now():
    return datetime.now().strftime('%Y-%m-%d %H:%M:%S')

# ── Extrai IDs a deletar do relatório ────────────────────────────────────────
suspicious_ids = set()
ok_ids = set()
with open(OUT, encoding="utf-8") as f:
    for line in f:
        m = re.search(r"\[SUSPEITO\].*plano ID (\d+)", line)
        if m: suspicious_ids.add(int(m.group(1)))
        m2 = re.search(r"\[OK\].*→ plano ID (\d+)", line)
        if m2: ok_ids.add(int(m2.group(1)))

to_delete = sorted(suspicious_ids - ok_ids)
print(f"Planos a excluir: {len(to_delete)}")
print(f"IDs: {to_delete[:20]}{'...' if len(to_delete)>20 else ''}")

# ── Conexão com transação explícita ──────────────────────────────────────────
conn = sqlite3.connect(DB)
conn.row_factory = sqlite3.Row
c = conn.cursor()
c.execute("PRAGMA journal_mode=WAL")

try:
    c.execute("BEGIN")

    ids_ph = ",".join(str(i) for i in to_delete)

    # Verifica execuções (segurança)
    c.execute(f"SELECT COUNT(*) FROM execucoes_preventivas WHERE plano_id IN ({ids_ph})")
    n_exec = c.fetchone()[0]
    if n_exec > 0:
        print(f"AVISO: {n_exec} execuções encontradas — serão excluídas também.")
        # Remove checklist de execução
        c.execute(f"""
            DELETE FROM checklist_execucao
            WHERE execucao_id IN (
                SELECT id FROM execucoes_preventivas WHERE plano_id IN ({ids_ph})
            )
        """)
        # Remove execuções
        c.execute(f"DELETE FROM execucoes_preventivas WHERE plano_id IN ({ids_ph})")

    # Remove checklists dos planos
    c.execute(f"DELETE FROM plano_checklist WHERE plano_id IN ({ids_ph})")
    print(f"  Checklist itens removidos: {c.rowcount}")

    # Remove executores dos planos
    c.execute(f"DELETE FROM plano_executores WHERE plano_id IN ({ids_ph})")
    print(f"  Executores removidos: {c.rowcount}")

    # Remove vínculos de equipamentos secundários
    c.execute(f"DELETE FROM planos_equipamentos WHERE plano_id IN ({ids_ph})")
    print(f"  Vínculos equipamentos removidos: {c.rowcount}")

    # Remove os planos em si
    c.execute(f"DELETE FROM planos_preventivos WHERE id IN ({ids_ph})")
    deleted = c.rowcount
    print(f"  Planos excluídos: {deleted}")

    if deleted != len(to_delete):
        print(f"  AVISO: esperava {len(to_delete)}, excluiu {deleted} (diferença: IDs inexistentes no banco)")

    # ── Cria plano faltante: 5000h para Robô de Solda TAG 1 (ID 561) ─────────
    # Verifica se já existe (pode ter sido criado manualmente)
    c.execute("""
        SELECT id FROM planos_preventivos
        WHERE equipamento_id=561 AND tipo_gatilho='horimetro'
          AND intervalo_horas=5000 AND ativo=1
    """)
    if c.fetchone():
        print("\nPlano 5000h para Robô de Solda TAG 1 já existe — não criado novamente.")
    else:
        # Busca o executor do robô de solda TAG 2 para usar como referência
        c.execute("""
            SELECT executor_id FROM planos_preventivos
            WHERE equipamento_id=562 AND tipo_gatilho='horimetro'
              AND intervalo_horas=5000 AND ativo=1
            LIMIT 1
        """)
        row = c.fetchone()
        executor_ref = row['executor_id'] if row else None

        # Busca checklist do plano equivalente no TAG 2
        c.execute("""
            SELECT item, ordem FROM plano_checklist
            WHERE plano_id IN (
                SELECT id FROM planos_preventivos
                WHERE equipamento_id=562 AND tipo_gatilho='horimetro'
                  AND intervalo_horas=5000 AND ativo=1
            )
            ORDER BY ordem
        """)
        checklist_ref = c.fetchall()

        # Busca admin user para criado_por
        c.execute("SELECT id FROM usuarios WHERE papel='admin' LIMIT 1")
        row_usr = c.fetchone()
        user_id = row_usr['id'] if row_usr else 1

        c.execute("""
            INSERT INTO planos_preventivos
            (equipamento_id, nome, tipo_gatilho, intervalo_horas,
             executor_id, ativo, criado_em, criado_por)
            VALUES (?, ?, 'horimetro', 5000, ?, 1, ?, ?)
        """, (561, 'Manutenção 5000h ou a cada 2 anos', executor_ref, now(), user_id))
        novo_pid = c.lastrowid
        print(f"\nPlano criado: ID {novo_pid} — Manutenção 5000h ou a cada 2 anos para Robô de Solda TAG 1 (eq 561)")

        # Copia checklist do plano de referência
        for item in checklist_ref:
            c.execute(
                "INSERT INTO plano_checklist (plano_id, item, ordem) VALUES (?,?,?)",
                (novo_pid, item['item'], item['ordem'])
            )
        if checklist_ref:
            print(f"  Checklist copiado do robô TAG 2: {len(checklist_ref)} item(s)")
        else:
            print("  Nenhum checklist de referência encontrado — crie manualmente se necessário.")

    conn.commit()
    print("\nOK - Transacao confirmada com sucesso.")

except Exception as e:
    conn.rollback()
    print(f"\nERRO - transacao revertida: {e}")
    raise
finally:
    conn.close()
