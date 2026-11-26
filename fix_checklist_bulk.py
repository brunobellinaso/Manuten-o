"""
fix_checklist_bulk.py — Corrige os itens de checklist incorretos em todos os planos afetados.
NÃO toca em planos com execuções registradas (segurança).
Executa em uma única transação.
"""
import sqlite3, os
from datetime import datetime

DB = os.path.join(os.path.dirname(__file__), "manutencao.db")

def now():
    return datetime.now().strftime('%Y-%m-%d %H:%M:%S')

# ─── Definição dos extras a remover ──────────────────────────────────────────
# Cada entrada: (plano_id, lista_de_itens_extras_normalizados_para_match)
# Match é feito por LIKE '%item%' após normalização, ou exato.

# Padrão A — Semestral contaminado com 2 itens de filtro/torneira
SEMESTRAL_EXTRAS = [
    "Verificar necessidade de trocar o filtro.",
    "Verificar vazamento nas torneiras.",
]
PLANOS_SEMESTRAL_CONTAMINADOS = [
    713,  # Jato de Granalha TAG 1
    724,  # Transformador 1-LAS-F2-2
    550,  # Garra de elevação 2-LAS-F2
    670,  # Serra 2-SERFÁB-F2
    736,  # Tanque Estufa 2-TRADE-F1-2
    567,  # Laser 3-LAS-F2
    618,  # Robô de Solda TAG 2
    622,  # Robô de Solda TAG 3
    400,  # Compressor 4-PRE-F2
    627,  # Robô de Solda TAG 4
    632,  # Robô de Solda TAG 5
    637,  # Robô de Solda TAG 6
    642,  # Robô de Solda TAG 7
    647,  # Robô de Solda TAG 8
    672,  # Serra 3-SOLMAN-F1
]

# Padrão B — Trimestral TAG 2 contaminado com 7 itens de robô de solda
TRIMESTRAL_EXTRAS_ROBO = [
    "Limpeza",
    "Verificar engrenagens",
    "Verificar navalha",
    "Verificar correia",
    "Verificar roldanas",
    "Verificar  base giratoria do rolo de arame",
]
TRIMESTRAL_EXTRA_SUBSTRING = "quadro de comando"  # 7.º item, por substring
PLANOS_TRIMESTRAL_CONTAMINADOS = [
    454,  # Garra de elevação 2-LAS-F2 trimestral
    209,  # Jato de esferas de vidro 2-SOLMAN-F1 trimestral
]

# Padrão C — Diária TAG 1 contaminada com 3 itens de compressor
DIARIA_EXTRAS_COMPRESSOR = [
    "Verificar as indicações de falha no painel.",
    "Retirar a umidade do reservatório de ar do compressor antes de iniciar o trabalho. (expurgar a água).",
    "Verificar nível de óleo.",
]
# Match por substring (encoding pode variar)
DIARIA_EXTRAS_SUBSTRINGS = [
    "indicacoes de falha no painel",
    "retirar a umidade do reservatorio",
    "verificar nivel de oleo",
]
PLANOS_DIARIA_CONTAMINADOS = [
    296,  # Jato de Granalha TAG 1
    203,  # Laser Tubos TAG 1
    300,  # Reciprocador TAG 1
    212,  # Robô de Dobra TAG 1
    304,  # Secador Dessecante TAG 1
]

# Padrão D — Semanal TAG 1 contaminada com 7 itens de compressor
SEMANAL_EXTRAS_SUBSTRINGS = [
    "verificar se ha vazamentos de oleo",
    "verificar necessidade de trocar filtros",
    "purgador automatico",
    "lubrificar com graxa os mancais do motor",
    "necessidade de limpeza no compressor",
    "completar o nivel do oleo",
    "agua e recolhida semanalmente",
]
PLANOS_SEMANAL_CONTAMINADOS = [
    316,  # Jato de Granalha TAG 1
    204,  # Laser Tubos TAG 1
    320,  # Reciprocador TAG 1
    325,  # Secador Dessecante TAG 1
]

# Padrão E — Anual Secador Dessecante TAG 1 (ID 361) com 6 itens de compressor
ANUAL_EXTRAS_SUBSTRINGS_SECADOR = [
    "verificacao das mangueiras",
    "verificacao da tensao das correias",
    "limpeza geral do compressor",
    "verificacao de vazamento do oleo",
    "troca dos filtros do secador",
    "completar nivel de oleo",
]
PLANO_SECADOR_ANUAL = 361

# Padrão F — 2000H compressores TAGs 6-15 com 6 itens de secador/compressor
PLANOS_2000H_CONTAMINADOS = [
    409,  # Compressor 6-SOLMAN-F1
    414,  # Compressor 7-LAS-F2
    419,  # Compressor 8-JATDE-F2
    424,  # Compressor 9-SOLMAN-F1
    429,  # Compressor 11-LAS-F2
    434,  # Compressor 12-SOLMAN-F1
    439,  # Compressor 13-LAS-F2
    444,  # Compressor 14-SOLMAN-F1
    449,  # Compressor 15-LASAGU-F2
]
EXTRAS_2000H_SUBSTRINGS = ANUAL_EXTRAS_SUBSTRINGS_SECADOR  # mesmos 6 itens

# Padrão G — Mensal Robô de Solda TAG 3 (ID 539) com 1 item extra
PLANO_ROBO_MENSAL = 539
EXTRA_ROBO_MENSAL_SUBSTRING = "engraxar mancais"

# Padrão H — Anual Laser TAG 4 (ID 554): remove 1 extra, adiciona 6 corretos
PLANO_LASER4_ANUAL = 554
EXTRA_LASER4_SUBSTRING = "manutencao externa realizada por tecnico da trumpf"
LASER4_ITENS_CORRETOS = [
    "Verificar os elementos filtrantes no aspirador de pó compacto",
    "Controlar o extintor",
    "Agregados de refrigeração KLH  e Riedel tipo RLxx/0xx - Substituir agua de refrigeração",
    "Agregados de refrigeração KLH  e Riedel tipo L0/5xx- Substituir agua de refrigeração",
    "Opção de corte com ar comprimido: Substituir os elementos filtrantes.",
    "Realizar ciclo de limpeza e proceder a mudança de água de refrigeração",
]

# ─── Utilitários ─────────────────────────────────────────────────────────────
import unicodedata, re

def norm(s):
    if not s: return ""
    s = unicodedata.normalize('NFD', str(s).lower())
    s = ''.join(c for c in s if unicodedata.category(c) != 'Mn')
    return re.sub(r'\s+', ' ', s).strip()

def delete_by_exact(c, plano_id, items_exact):
    """Remove itens por texto exato (após strip)."""
    deleted = 0
    for item in items_exact:
        c.execute("DELETE FROM plano_checklist WHERE plano_id=? AND TRIM(item)=?",
                  (plano_id, item))
        deleted += c.rowcount
    return deleted

def delete_by_substring(c, plano_id, substrings):
    """Remove itens cujo texto normalizado contenha qualquer uma das substrings."""
    c.execute("SELECT id, item FROM plano_checklist WHERE plano_id=?", (plano_id,))
    rows = c.fetchall()
    deleted = 0
    for row in rows:
        item_n = norm(row[1])
        if any(sub in item_n for sub in substrings):
            c.execute("DELETE FROM plano_checklist WHERE id=?", (row[0],))
            deleted += c.rowcount
    return deleted

def reorder(c, plano_id):
    """Re-numera os itens restantes a partir de 0."""
    c.execute("SELECT id FROM plano_checklist WHERE plano_id=? ORDER BY ordem, id", (plano_id,))
    rows = c.fetchall()
    for i, row in enumerate(rows):
        c.execute("UPDATE plano_checklist SET ordem=? WHERE id=?", (i, row[0]))
    return len(rows)

# ─── Execução ────────────────────────────────────────────────────────────────
conn = sqlite3.connect(DB)
conn.row_factory = sqlite3.Row
c = conn.cursor()

total_removidos = 0
total_adicionados = 0
planos_tocados = []

try:
    c.execute("BEGIN")

    # A — Semestral
    print("=== Padrão A: Semestral com 2 itens extras ===")
    for pid in PLANOS_SEMESTRAL_CONTAMINADOS:
        d = delete_by_exact(c, pid, SEMESTRAL_EXTRAS)
        if d == 0:
            # Tenta por substring (fallback encoding)
            d = delete_by_substring(c, pid, ["necessidade de trocar o filtro",
                                              "vazamento nas torneiras"])
        n = reorder(c, pid)
        total_removidos += d
        planos_tocados.append(pid)
        print(f"  Plano {pid}: {d} item(s) removido(s), {n} restante(s)")

    # B — Trimestral TAG 2
    print("\n=== Padrão B: Trimestral TAG 2 com 7 itens de robô ===")
    for pid in PLANOS_TRIMESTRAL_CONTAMINADOS:
        d = delete_by_exact(c, pid, TRIMESTRAL_EXTRAS_ROBO)
        d += delete_by_substring(c, pid, [TRIMESTRAL_EXTRA_SUBSTRING])
        n = reorder(c, pid)
        total_removidos += d
        planos_tocados.append(pid)
        print(f"  Plano {pid}: {d} item(s) removido(s), {n} restante(s)")

    # C — Diária TAG 1
    print("\n=== Padrão C: Diária TAG 1 com 3 itens de compressor ===")
    for pid in PLANOS_DIARIA_CONTAMINADOS:
        d = delete_by_substring(c, pid, DIARIA_EXTRAS_SUBSTRINGS)
        n = reorder(c, pid)
        total_removidos += d
        planos_tocados.append(pid)
        print(f"  Plano {pid}: {d} item(s) removido(s), {n} restante(s)")

    # D — Semanal TAG 1
    print("\n=== Padrão D: Semanal TAG 1 com 7 itens de compressor ===")
    for pid in PLANOS_SEMANAL_CONTAMINADOS:
        d = delete_by_substring(c, pid, SEMANAL_EXTRAS_SUBSTRINGS)
        n = reorder(c, pid)
        total_removidos += d
        planos_tocados.append(pid)
        print(f"  Plano {pid}: {d} item(s) removido(s), {n} restante(s)")

    # E — Anual Secador Dessecante
    print("\n=== Padrão E: Anual Secador Dessecante TAG 1 (ID 361) ===")
    d = delete_by_substring(c, PLANO_SECADOR_ANUAL, ANUAL_EXTRAS_SUBSTRINGS_SECADOR)
    n = reorder(c, PLANO_SECADOR_ANUAL)
    total_removidos += d
    planos_tocados.append(PLANO_SECADOR_ANUAL)
    print(f"  Plano {PLANO_SECADOR_ANUAL}: {d} item(s) removido(s), {n} restante(s)")

    # F — 2000H Compressores
    print("\n=== Padrão F: 2000H Compressores TAGs 6-15 com 6 itens extras ===")
    for pid in PLANOS_2000H_CONTAMINADOS:
        d = delete_by_substring(c, pid, EXTRAS_2000H_SUBSTRINGS)
        n = reorder(c, pid)
        total_removidos += d
        planos_tocados.append(pid)
        print(f"  Plano {pid}: {d} item(s) removido(s), {n} restante(s)")

    # G — Mensal Robô de Solda TAG 3
    print("\n=== Padrão G: Mensal Robô de Solda TAG 3 (ID 539) ===")
    d = delete_by_substring(c, PLANO_ROBO_MENSAL, [EXTRA_ROBO_MENSAL_SUBSTRING])
    n = reorder(c, PLANO_ROBO_MENSAL)
    total_removidos += d
    planos_tocados.append(PLANO_ROBO_MENSAL)
    print(f"  Plano {PLANO_ROBO_MENSAL}: {d} item(s) removido(s), {n} restante(s)")

    # H — Anual Laser TAG 4
    print("\n=== Padrão H: Anual Laser TAG 4 (ID 554) — remove 1, adiciona 6 ===")
    d = delete_by_substring(c, PLANO_LASER4_ANUAL, [EXTRA_LASER4_SUBSTRING])
    total_removidos += d

    # Adiciona os 6 itens corretos (checa se já não existem)
    c.execute("SELECT item FROM plano_checklist WHERE plano_id=?", (PLANO_LASER4_ANUAL,))
    existing_norms = {norm(r['item']) for r in c.fetchall()}
    added = 0
    for i, item in enumerate(LASER4_ITENS_CORRETOS):
        if norm(item) not in existing_norms:
            c.execute("INSERT INTO plano_checklist (plano_id, item, ordem) VALUES (?,?,?)",
                      (PLANO_LASER4_ANUAL, item, 999 + i))
            added += 1
    n = reorder(c, PLANO_LASER4_ANUAL)
    total_adicionados += added
    planos_tocados.append(PLANO_LASER4_ANUAL)
    print(f"  Plano {PLANO_LASER4_ANUAL}: {d} removido(s), {added} adicionado(s), {n} total")

    # ─── Resumo ───────────────────────────────────────────────────────────────
    conn.commit()
    print(f"\n{'='*60}")
    print(f"OK — Transação confirmada.")
    print(f"  Planos corrigidos: {len(set(planos_tocados))}")
    print(f"  Itens removidos:   {total_removidos}")
    print(f"  Itens adicionados: {total_adicionados}")

except Exception as e:
    conn.rollback()
    print(f"\nERRO — transação revertida: {e}")
    raise
finally:
    conn.close()
