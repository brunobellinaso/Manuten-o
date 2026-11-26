# -*- coding: utf-8 -*-
"""
Script de importação da planilha "Cadastro de Máquinas.xlsx"
Executa na ordem: Colaboradores → Setores → Equipamentos → Planos Preventivos
"""
import os
import sys
import sqlite3
from datetime import datetime

# ── Caminho da planilha ────────────────────────────────────────────────────────
PLANILHA = r"F:\Arquivos\Departamento da Qualidade\TREINAMENTOS - CIENCIA DE DADOS E IA\Cadastro de Máquinas.xlsx"

# ── Banco de dados do sistema ──────────────────────────────────────────────────
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATABASE = os.path.join(BASE_DIR, 'manutencao.db')

# ── Mapeamento de fábricas ("1" → "Fab 1") ────────────────────────────────────
MAP_FABRICA = {
    '1': 'Fab 1',
    '2': 'Fab 2',
    '': 'Fab 1',   # padrão quando não informado
}

# ── Normalização de nomes de setores (duplicatas e erros de digitação) ────────
NORM_SETOR = {
    'Jato de granalha':        'Jato de Granalha',
    'Solda Manual fábrica 01': 'Solda Manual Fábrica 1',
    'Solda Manual Fábrica 01': 'Solda Manual Fábrica 1',
    'Solda Manual Fábrica 02': 'Solda Manual Fábrica 2',
    'Solda Manual Fábrica 2':  'Solda Manual Fábrica 2',
    'Solda robô':              'Solda Robô',
    'Serra fábrica 01':        'Serra Fábrica 1',
    'Pintura Fábrica 01':      'Pintura Fábrica 1',
    'Pintura Fábrica 02':      'Pintura Fábrica 2',
    'Sumida':                  'Sumida',  # sem fábrica → Fab 1 por padrão
    'Fábrica 1':               'Geral Fábrica 1',
    'Fábrica 2':               'Geral Fábrica 2',
}

# Fábrica principal de cada setor (para setores que aparecem em ambas)
SETOR_FABRICA_PRINCIPAL = {
    'Laser':                   'Fab 1',
    'Matrizaria':              'Fab 1',
    'Prensas':                 'Fab 1',
    'Serralheria Fábrica 1':   'Fab 1',
    'Serralheria Fábrica 2':   'Fab 2',
    'Solda Manual Fábrica 1':  'Fab 1',
    'Solda Manual Fábrica 2':  'Fab 2',
    'Serra Fábrica 1':         'Fab 1',
    'Pintura Fábrica 1':       'Fab 1',
    'Pintura Fábrica 2':       'Fab 2',
    'Geral Fábrica 1':         'Fab 1',
    'Geral Fábrica 2':         'Fab 2',
    'Sumida':                  'Fab 1',
}

# ── Mapeamento de tipo de manutenção → tipo principal do sistema ──────────────
def mapear_tipo(texto):
    if not texto:
        return 'corretiva'
    t = texto.lower().strip()
    if 'display' in t or 'verificação' in t or 'verificacao' in t:
        return 'verificacao_display'
    if 'preventiva' in t:
        return 'preventiva'
    return 'corretiva'

# ── Meses e índices das colunas JAN-DEZ (índices 14 a 25) ────────────────────
MESES = ['JAN','FEV','MAR','ABR','MAI','JUN','JUL','AGO','SET','OUT','NOV','DEZ']

def meses_marcados(row):
    """Retorna lista de meses com 'X' e o intervalo calculado em dias."""
    marcados = []
    for i, mes in enumerate(MESES):
        val = row[14 + i]
        if val and str(val).strip().upper() == 'X':
            marcados.append(mes)
    if not marcados:
        return [], None
    intervalo_dias = round(365 / len(marcados))
    return marcados, intervalo_dias

# ──────────────────────────────────────────────────────────────────────────────
# Helpers de banco
# ──────────────────────────────────────────────────────────────────────────────
def conectar():
    conn = sqlite3.connect(DATABASE)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn

def agora():
    return datetime.now().strftime('%Y-%m-%d %H:%M:%S')

def normalizar_setor(nome_bruto):
    """Aplica normalização de nome de setor."""
    if not nome_bruto:
        return None
    nome = str(nome_bruto).strip()
    return NORM_SETOR.get(nome, nome)

def fabrica_do_setor(nome_setor, fab_equip):
    """Determina a fábrica correta para o setor."""
    if nome_setor in SETOR_FABRICA_PRINCIPAL:
        return SETOR_FABRICA_PRINCIPAL[nome_setor]
    return fab_equip

# ──────────────────────────────────────────────────────────────────────────────
# ETAPA 1 — Colaboradores (responsáveis + executante)
# ──────────────────────────────────────────────────────────────────────────────
def importar_colaboradores(conn, dados, rows_listas):
    print("\n── ETAPA 1: Colaboradores ───────────────────────────────────────")
    inseridos = atualizados = 0

    # Coletar todos os nomes únicos (responsáveis + executantes)
    nomes = set()
    for r in dados:
        if r[12] and str(r[12]).strip():   # Responsável do Setor
            nomes.add(str(r[12]).strip())
        if r[13] and str(r[13]).strip():   # Executante Manutenção
            nomes.add(str(r[13]).strip())

    # Também da aba Listas, coluna Funcionário (índice 1)
    for r in rows_listas[1:]:
        if r[1] and str(r[1]).strip():
            nomes.add(str(r[1]).strip())

    cur = conn.cursor()
    for nome in sorted(nomes):
        existente = conn.execute(
            "SELECT id FROM colaboradores WHERE nome=?", (nome,)
        ).fetchone()
        if existente:
            atualizados += 1
        else:
            cur.execute(
                "INSERT INTO colaboradores (nome, ativo, importado_em) VALUES (?,1,?)",
                (nome, agora())
            )
            inseridos += 1

    conn.commit()
    print(f"  Inseridos: {inseridos}  |  Já existiam: {atualizados}  |  Total: {len(nomes)}")
    return inseridos + atualizados

# ──────────────────────────────────────────────────────────────────────────────
# ETAPA 2 — Setores (normalizados, com fábrica e líder)
# ──────────────────────────────────────────────────────────────────────────────
def importar_setores(conn, dados):
    print("\n── ETAPA 2: Setores ─────────────────────────────────────────────")
    inseridos = ja_existiam = 0

    # Levantar setores únicos normalizados com sua fábrica
    setor_info = {}   # nome_norm → (fabrica, nome_lider)
    for r in dados:
        fab_raw = str(r[7]).strip() if r[7] else ''
        fab = MAP_FABRICA.get(fab_raw, 'Fab 1')
        setor_raw = str(r[8]).strip() if r[8] else ''
        if not setor_raw:
            continue
        nome_norm = normalizar_setor(setor_raw)
        fab_final = fabrica_do_setor(nome_norm, fab)
        resp = str(r[12]).strip() if r[12] else None

        if nome_norm not in setor_info:
            setor_info[nome_norm] = (fab_final, resp)
        elif not setor_info[nome_norm][1] and resp:
            setor_info[nome_norm] = (setor_info[nome_norm][0], resp)

    for nome, (fab, nome_lider) in sorted(setor_info.items()):
        existente = conn.execute(
            "SELECT id FROM setores WHERE nome=? AND fabrica=?", (nome, fab)
        ).fetchone()

        # Buscar ID do líder
        lider_id = None
        if nome_lider:
            lider_row = conn.execute(
                "SELECT id FROM colaboradores WHERE nome=?", (nome_lider,)
            ).fetchone()
            if lider_row:
                lider_id = lider_row['id']

        if existente:
            conn.execute(
                "UPDATE setores SET lider_id=COALESCE(lider_id,?) WHERE id=?",
                (lider_id, existente['id'])
            )
            ja_existiam += 1
        else:
            conn.execute(
                "INSERT INTO setores (nome, fabrica, lider_id, ativo, criado_em) VALUES (?,?,?,1,?)",
                (nome, fab, lider_id, agora())
            )
            inseridos += 1

    conn.commit()
    print(f"  Inseridos: {inseridos}  |  Já existiam: {ja_existiam}  |  Total: {len(setor_info)}")
    return setor_info

# ──────────────────────────────────────────────────────────────────────────────
# ETAPA 3 — Equipamentos
# ──────────────────────────────────────────────────────────────────────────────
def importar_equipamentos(conn, dados):
    print("\n── ETAPA 3: Equipamentos ────────────────────────────────────────")
    inseridos = atualizados = ignorados = 0

    # Cache de setores e colaboradores
    setores_cache = {}
    for s in conn.execute("SELECT id, nome, fabrica FROM setores"):
        setores_cache[(s['nome'], s['fabrica'])] = s['id']

    for r in dados:
        codigo = str(r[0]).strip() if r[0] else ''
        nome = str(r[1]).strip() if r[1] else ''
        if not codigo or not nome:
            ignorados += 1
            continue

        fab_raw = str(r[7]).strip() if r[7] else ''
        fabrica = MAP_FABRICA.get(fab_raw, 'Fab 1')
        setor_raw = normalizar_setor(str(r[8]).strip() if r[8] else '')
        fab_setor = fabrica_do_setor(setor_raw, fabrica) if setor_raw else fabrica

        setor_id = setores_cache.get((setor_raw, fab_setor)) if setor_raw else None
        # Tentar sem restrição de fábrica se não achou
        if not setor_id and setor_raw:
            for (sn, sf), sid in setores_cache.items():
                if sn == setor_raw:
                    setor_id = sid
                    break

        tipo_manutencao = mapear_tipo(r[11])
        # Coluna HOR tem 'X' ou 'x' quando o equipamento controla horímetro
        controla_hor = 1 if (r[26] and str(r[26]).strip().upper() == 'X') else 0

        # Data de aquisição
        data_inst = None
        if r[6] and str(r[6]).strip() not in ('', ' ', 'None'):
            try:
                if isinstance(r[6], datetime):
                    data_inst = r[6].strftime('%Y-%m-%d')
                else:
                    data_inst = str(r[6]).strip()[:10]
            except Exception:
                pass

        # Nº de série e capacidade
        num_serie = str(r[4]).strip() if r[4] else None
        capacidade = str(r[5]).strip() if r[5] else None
        if num_serie in ('N/A', 'n/a', '', 'None'):
            num_serie = None
        if capacidade in ('N/A', 'n/a', '', 'None'):
            capacidade = None

        marca = str(r[2]).strip() if r[2] else None
        modelo = str(r[3]).strip() if r[3] else None
        local = str(r[9]).strip() if r[9] else None
        if marca in ('N/A', 'n/a'):
            marca = None
        if modelo in ('N/A', 'n/a'):
            modelo = None

        # Status: "Desativada" no tipo → inativo
        status = 'inativo' if (r[11] and 'desativada' in str(r[11]).lower()) else 'ativo'

        existente = conn.execute(
            "SELECT id FROM equipamentos WHERE codigo=?", (codigo,)
        ).fetchone()

        if existente:
            conn.execute(
                """UPDATE equipamentos SET nome=?, fabricante=?, modelo=?, numero_serie=?,
                   capacidade=?, fabrica=?, setor_id=?, local_setor=?, data_instalacao=?,
                   status=?, tipo_manutencao=?,
                   controla_horimetro = CASE WHEN ? = 1 THEN 1 ELSE controla_horimetro END,
                   atualizado_em=?
                   WHERE id=?""",
                (nome, marca, modelo, num_serie, capacidade, fabrica, setor_id, local,
                 data_inst, status, tipo_manutencao, controla_hor, agora(), existente['id'])
            )
            atualizados += 1
        else:
            conn.execute(
                """INSERT INTO equipamentos
                   (codigo, nome, fabricante, modelo, numero_serie, capacidade, fabrica,
                    setor_id, local_setor, data_instalacao, status, tipo_manutencao,
                    controla_horimetro, criado_em)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (codigo, nome, marca, modelo, num_serie, capacidade, fabrica,
                 setor_id, local, data_inst, status, tipo_manutencao, controla_hor, agora())
            )
            inseridos += 1

    conn.commit()
    print(f"  Inseridos: {inseridos}  |  Atualizados: {atualizados}  |  Ignorados: {ignorados}")
    return inseridos + atualizados

# ──────────────────────────────────────────────────────────────────────────────
# ETAPA 4 — Planos Preventivos (das colunas JAN–DEZ)
# ──────────────────────────────────────────────────────────────────────────────
def importar_planos_preventivos(conn, dados):
    print("\n── ETAPA 4: Planos Preventivos (colunas JAN-DEZ) ────────────────")
    criados = ignorados = ja_existe = 0

    for r in dados:
        codigo = str(r[0]).strip() if r[0] else ''
        if not codigo:
            continue

        marcados, intervalo = meses_marcados(r)
        if not marcados or not intervalo:
            ignorados += 1
            continue

        eq = conn.execute(
            "SELECT id FROM equipamentos WHERE codigo=?", (codigo,)
        ).fetchone()
        if not eq:
            ignorados += 1
            continue
        eq_id = eq['id']

        # Verificar se já existe plano preventivo para este equipamento
        plano_existente = conn.execute(
            "SELECT id FROM planos_preventivos WHERE equipamento_id=? AND tipo_gatilho='tempo'",
            (eq_id,)
        ).fetchone()
        if plano_existente:
            ja_existe += 1
            continue

        # Calcular próxima execução (a partir de hoje)
        from datetime import date, timedelta
        proxima = (date.today() + timedelta(days=intervalo)).isoformat()

        descricao = f"Manutenção preventiva nos meses: {', '.join(marcados)}"
        conn.execute(
            """INSERT INTO planos_preventivos
               (equipamento_id, nome, descricao, tipo_gatilho, intervalo_dias,
                proxima_execucao_data, ativo, criado_em)
               VALUES (?,?,?,'tempo',?,?,1,?)""",
            (eq_id, 'Preventiva Programada', descricao, intervalo, proxima, agora())
        )
        criados += 1

    conn.commit()
    print(f"  Planos criados: {criados}  |  Já existiam: {ja_existe}  |  Sem marcação: {ignorados}")
    return criados

# ──────────────────────────────────────────────────────────────────────────────
# MAIN
# ──────────────────────────────────────────────────────────────────────────────
def main():
    print("=" * 65)
    print("  SGM — Importação de Planilha: Cadastro de Máquinas.xlsx")
    print("=" * 65)

    if not os.path.exists(PLANILHA):
        print(f"\n[ERRO] Planilha não encontrada:\n  {PLANILHA}")
        sys.exit(1)
    if not os.path.exists(DATABASE):
        print(f"\n[ERRO] Banco de dados não encontrado:\n  {DATABASE}")
        print("  Execute o servidor pelo menos uma vez antes de importar.")
        sys.exit(1)

    print(f"\n  Planilha : {PLANILHA}")
    print(f"  Banco    : {DATABASE}")
    print(f"  Início   : {agora()}")

    # ── Ler planilha ────────────────────────────────────────────────────────
    print("\n[INFO] Lendo planilha...")
    import openpyxl
    wb = openpyxl.load_workbook(PLANILHA, read_only=True, data_only=True)
    ws_maq = wb[wb.sheetnames[0]]
    ws_lst = wb[wb.sheetnames[1]] if len(wb.sheetnames) > 1 else None

    rows_maq = list(ws_maq.iter_rows(values_only=True))
    rows_lst = list(ws_lst.iter_rows(values_only=True)) if ws_lst else []

    # Apenas linhas com dados reais (ignora linhas completamente vazias)
    dados = [r for r in rows_maq[1:]
             if any(v for v in r[:10] if v and str(v).strip())]
    print(f"  {len(dados)} equipamentos encontrados na planilha.")

    # ── Importar em ordem ───────────────────────────────────────────────────
    conn = conectar()
    try:
        importar_colaboradores(conn, dados, rows_lst)
        importar_setores(conn, dados)
        importar_equipamentos(conn, dados)
        importar_planos_preventivos(conn, dados)
    finally:
        conn.close()

    print("\n" + "=" * 65)
    print("  Importação concluída com sucesso!")
    print(f"  Fim: {agora()}")
    print("=" * 65)

if __name__ == '__main__':
    main()
