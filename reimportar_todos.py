# -*- coding: utf-8 -*-
"""
Reimportação completa da planilha — garante que TODOS os equipamentos
sejam importados, mesmo com código/TAG duplicado.

Para máquinas com código já usado por outra máquina no banco:
  - A que já está no banco mantém o código original.
  - As novas (sobrescritas) recebem sufixo automático: "1" → "1-B", "1-C"...
  - O código ORIGINAL da planilha é salvo em tag_alternativa.

Execute: python reimportar_todos.py
"""
import os
import re
import sqlite3
import openpyxl
from datetime import datetime

PLANILHA = r"F:\Arquivos\Departamento da Qualidade\TREINAMENTOS - CIENCIA DE DADOS E IA\Cadastro de Máquinas.xlsx"
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATABASE = os.path.join(BASE_DIR, 'manutencao.db')

# Mapeamento de fábricas ("1" → "Fab 1")
MAP_FABRICA = {'1': 'Fab 1', '2': 'Fab 2', '': 'Fab 1'}

# Normalização de setores (mesma do importar_planilha.py)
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
    'Fábrica 1':               'Geral Fábrica 1',
    'Fábrica 2':               'Geral Fábrica 2',
    'Sumida':                  'Sumida',
}
SETOR_FABRICA = {
    'Serralheria Fábrica 1': 'Fab 1', 'Serralheria Fábrica 2': 'Fab 2',
    'Solda Manual Fábrica 1': 'Fab 1', 'Solda Manual Fábrica 2': 'Fab 2',
    'Pintura Fábrica 1': 'Fab 1', 'Pintura Fábrica 2': 'Fab 2',
    'Serra Fábrica 1': 'Fab 1', 'Geral Fábrica 1': 'Fab 1', 'Geral Fábrica 2': 'Fab 2',
}

SUFIXOS = list('BCDEFGHIJKLMNOPQRSTUVWXYZ')  # A fica para o original


def normalizar_setor(s):
    if not s:
        return None
    s = str(s).strip()
    return NORM_SETOR.get(s, s)


def mapear_tipo(texto):
    if not texto:
        return 'corretiva'
    t = str(texto).lower()
    if 'display' in t or 'verificação' in t:
        return 'verificacao_display'
    if 'preventiva' in t:
        return 'preventiva'
    return 'corretiva'


def agora():
    return datetime.now().strftime('%Y-%m-%d %H:%M:%S')


def gerar_codigo_unico(codigo_base, codigos_no_banco):
    """Gera o próximo código único com sufixo (ex: '1' → '1-B', '1-C'...)."""
    for sufixo in SUFIXOS:
        candidato = f"{codigo_base}-{sufixo}"
        if candidato not in codigos_no_banco:
            return candidato
    # Se chegou aqui, usa numérico
    n = 2
    while True:
        candidato = f"{codigo_base}-{n:02d}"
        if candidato not in codigos_no_banco:
            return candidato
        n += 1


def main():
    print("=" * 65)
    print("  SGM — Reimportação Completa de Equipamentos")
    print("=" * 65)

    if not os.path.exists(PLANILHA):
        print(f"\n[ERRO] Planilha não encontrada:\n  {PLANILHA}")
        return
    if not os.path.exists(DATABASE):
        print(f"\n[ERRO] Banco não encontrado:\n  {DATABASE}")
        return

    # ── Ler planilha ────────────────────────────────────────────────────────
    print("\n[INFO] Lendo planilha...")
    wb = openpyxl.load_workbook(PLANILHA, read_only=True, data_only=True)
    ws = wb[wb.sheetnames[0]]
    rows = list(ws.iter_rows(values_only=True))
    dados = [r for r in rows[1:] if any(v for v in r[:10] if v and str(v).strip())]
    print(f"  {len(dados)} linhas com dados.")

    # ── Conectar ao banco ───────────────────────────────────────────────────
    conn = sqlite3.connect(DATABASE)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")

    # Carregar estado atual do banco
    # codigo → (id, nome)
    bd_codigos = {
        str(r['codigo']): (r['id'], r['nome'])
        for r in conn.execute("SELECT id, codigo, nome FROM equipamentos")
    }
    # Conjunto de todos os códigos em uso (original + tag_alternativa)
    codigos_em_uso = set(bd_codigos.keys())
    codigos_em_uso.update(
        str(r['tag_alternativa'])
        for r in conn.execute("SELECT tag_alternativa FROM equipamentos WHERE tag_alternativa IS NOT NULL")
    )

    # Setores
    setores_db = {}
    for s in conn.execute("SELECT id, nome, fabrica FROM setores WHERE ativo=1"):
        setores_db[(s['nome'], s['fabrica'])] = s['id']
        setores_db[(s['nome'], '')] = s['id']

    # ── Processar cada linha ─────────────────────────────────────────────────
    inseridos = 0
    ja_existia = 0
    ignorados = 0
    relatorio = []  # (codigo_original, codigo_usado, nome)

    for r in dados:
        codigo_orig = str(r[0]).strip().upper() if r[0] else ''
        nome = str(r[1]).strip() if r[1] else ''
        if not codigo_orig or not nome:
            ignorados += 1
            continue

        # ── Verificar se esta combinação exata (codigo + nome) já existe ──
        if codigo_orig in bd_codigos:
            _, nome_bd = bd_codigos[codigo_orig]
            if nome_bd.strip().lower() == nome.strip().lower():
                # Exatamente a mesma máquina, já no banco → pula
                ja_existia += 1
                continue

        # ── Determinar código a usar ─────────────────────────────────────
        if codigo_orig not in codigos_em_uso:
            codigo_usar = codigo_orig
        else:
            codigo_usar = gerar_codigo_unico(codigo_orig, codigos_em_uso)

        # Registrar o novo código para evitar reusar nesta mesma execução
        codigos_em_uso.add(codigo_usar)

        # ── Demais campos ────────────────────────────────────────────────
        fab_raw = str(r[7]).strip() if r[7] else ''
        fabrica = MAP_FABRICA.get(fab_raw, 'Fab 1')

        setor_raw = normalizar_setor(str(r[8]).strip() if r[8] else '')
        fab_setor = SETOR_FABRICA.get(setor_raw, fabrica) if setor_raw else fabrica
        setor_id = setores_db.get((setor_raw, fab_setor)) or setores_db.get((setor_raw, ''))

        marca = str(r[2]).strip() if r[2] else None
        modelo = str(r[3]).strip() if r[3] else None
        num_serie = str(r[4]).strip() if r[4] else None
        capacidade = str(r[5]).strip() if r[5] else None
        local = str(r[9]).strip() if r[9] else None

        for val in [marca, modelo, num_serie, capacidade]:
            if val and val.upper() in ('N/A', 'NA', 'NONE', ''):
                val = None

        data_inst = None
        if r[6] and str(r[6]).strip() not in ('', ' ', 'None'):
            try:
                if isinstance(r[6], datetime):
                    data_inst = r[6].strftime('%Y-%m-%d')
                else:
                    data_inst = str(r[6]).strip()[:10]
            except Exception:
                pass

        tipo_manutencao = mapear_tipo(r[11])
        controla_hor = 1 if (r[26] and str(r[26]).strip().upper() == 'X') else 0
        status = 'inativo' if (r[11] and 'desativada' in str(r[11]).lower()) else 'ativo'

        # tag_alternativa = código original da planilha (para referência futura)
        # Se o código não mudou, ainda assim salva para saber a origem
        tag_alternativa = codigo_orig if codigo_usar != codigo_orig else codigo_orig

        conn.execute(
            """INSERT INTO equipamentos
               (codigo, nome, fabricante, modelo, numero_serie, capacidade, fabrica,
                setor_id, local_setor, data_instalacao, status, tipo_manutencao,
                controla_horimetro, tag_alternativa, criado_em)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (codigo_usar, nome,
             marca if marca not in ('N/A','NA','None',None,'') else None,
             modelo if modelo not in ('N/A','NA','None',None,'') else None,
             num_serie if num_serie not in ('N/A','NA','None',None,'') else None,
             capacidade if capacidade not in ('N/A','NA','None',None,'') else None,
             fabrica, setor_id, local, data_inst, status,
             tipo_manutencao, controla_hor, tag_alternativa, agora())
        )
        inseridos += 1

        if codigo_usar != codigo_orig:
            relatorio.append((codigo_orig, codigo_usar, nome))

        # Atualizar cache local
        bd_codigos[codigo_usar] = (0, nome)

    conn.commit()
    conn.close()

    # ── Relatório ────────────────────────────────────────────────────────────
    print(f"\n{'─'*65}")
    print(f"  Inseridos novos  : {inseridos}")
    print(f"  Já existiam      : {ja_existia} (mesmo código e nome → não duplicados)")
    print(f"  Ignorados        : {ignorados} (sem código ou nome)")
    print(f"{'─'*65}")

    if relatorio:
        print(f"\n  {len(relatorio)} equipamentos receberam código temporário:")
        print(f"  {'TAG ORIGINAL':15s}  {'TAG TEMPORÁRIA':15s}  NOME")
        print(f"  {'-'*55}")
        for orig, usado, nome in relatorio:
            print(f"  {orig:15s}  {usado:15s}  {nome[:35]}")

    print(f"\n✓ Concluído! Agora abra 'recodificar.bat' para atribuir TAGs definitivas.")
    print(f"  Os equipamentos novos têm o código original salvo em 'TAG_ATUAL'")
    print(f"  (coluna TAG_NOVA da planilha de recodificação).\n")


if __name__ == '__main__':
    main()
