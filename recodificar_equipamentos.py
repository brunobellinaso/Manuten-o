# -*- coding: utf-8 -*-
"""
Recodificação de equipamentos — TAG alternativa

PASSO 1 (exportar):  python recodificar_equipamentos.py exportar
PASSO 2 (importar):  python recodificar_equipamentos.py importar

Fluxo:
  1. Execute "exportar" → gera "recodificacao_equipamentos.xlsx"
  2. Preencha a coluna TAG_NOVA para os equipamentos desejados
  3. Execute "importar" → salva a TAG_NOVA na coluna tag_alternativa do banco
     (a coluna TAG original NUNCA é alterada)
"""
import sys
import os
import sqlite3
import openpyxl
from openpyxl.styles import PatternFill, Font, Alignment, Border, Side
from openpyxl.utils import get_column_letter
from datetime import datetime

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATABASE = os.path.join(BASE_DIR, 'manutencao.db')
EXCEL_PATH = os.path.join(BASE_DIR, 'recodificacao_equipamentos.xlsx')


def conectar():
    conn = sqlite3.connect(DATABASE)
    conn.row_factory = sqlite3.Row
    return conn


# ──────────────────────────────────────────────────────────────────────────────
# EXPORTAR
# ──────────────────────────────────────────────────────────────────────────────
def exportar():
    conn = conectar()
    equipamentos = conn.execute("""
        SELECT e.id, e.codigo, e.tag_alternativa,
               e.nome, e.fabricante, e.modelo,
               e.fabrica, COALESCE(s.nome,'—') as setor, e.local_setor,
               e.status, e.tipo_manutencao,
               (SELECT COUNT(*) FROM ordens_servico WHERE equipamento_id=e.id) as qtd_os,
               (SELECT COUNT(*) FROM planos_preventivos WHERE equipamento_id=e.id AND ativo=1) as qtd_planos
        FROM equipamentos e
        LEFT JOIN setores s ON s.id=e.setor_id
        ORDER BY e.fabrica, s.nome, e.codigo
    """).fetchall()
    conn.close()

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = 'Equipamentos'

    # ── Estilos ──────────────────────────────────────────────────────────────
    fill_header    = PatternFill('solid', fgColor='1E3A8A')
    fill_tag_nova  = PatternFill('solid', fgColor='DCFCE7')   # verde claro
    fill_tag_atual = PatternFill('solid', fgColor='FEF9C3')   # amarelo claro
    fill_readonly  = PatternFill('solid', fgColor='F1F5F9')   # cinza claro
    fill_instrucao = PatternFill('solid', fgColor='EFF6FF')   # azul claro
    font_header    = Font(color='FFFFFF', bold=True, size=10)
    font_instrucao = Font(italic=True, color='1E40AF', size=9)
    font_readonly  = Font(color='64748B', size=9)
    borda = Border(
        left=Side(style='thin'), right=Side(style='thin'),
        top=Side(style='thin'),  bottom=Side(style='thin')
    )
    center = Alignment(horizontal='center', vertical='center', wrap_text=False)
    left   = Alignment(horizontal='left',   vertical='center', wrap_text=False)

    # ── Linha 1 — Título ─────────────────────────────────────────────────────
    ws.merge_cells('A1:M1')
    titulo = ws['A1']
    titulo.value = f'SGM — Recodificação de Equipamentos (TAG Alternativa) — gerado em {datetime.now().strftime("%d/%m/%Y %H:%M")}'
    titulo.font = Font(bold=True, size=11, color='1E3A8A')
    titulo.alignment = left

    # ── Linha 2 — Instrução ───────────────────────────────────────────────────
    ws.merge_cells('A2:M2')
    instr = ws['A2']
    instr.value = ('INSTRUÇÃO: Preencha a coluna "TAG_NOVA" (verde) com o novo código para cada equipamento desejado. '
                   'Deixe em branco para manter sem alteração. A coluna "TAG_ATUAL" (amarela) NUNCA será alterada.')
    instr.font = font_instrucao
    instr.fill = fill_instrucao
    instr.alignment = left

    # ── Linha 3 — Cabeçalhos ─────────────────────────────────────────────────
    cabecalhos = [
        ('A', 'ID',            6,   True),
        ('B', 'TAG_ATUAL',     14,  True),   # amarelo — não editar
        ('C', 'TAG_NOVA',      18,  False),  # verde — preencher
        ('D', 'NOME',          35,  True),
        ('E', 'FABRICANTE',    18,  True),
        ('F', 'MODELO',        15,  True),
        ('G', 'FÁBRICA',       10,  True),
        ('H', 'SETOR',         22,  True),
        ('I', 'LOCAL_SETOR',   18,  True),
        ('J', 'STATUS',        10,  True),
        ('K', 'TIPO_MAN.',     16,  True),
        ('L', 'QTD_OS',        9,   True),
        ('M', 'QTD_PLANOS',    11,  True),
    ]

    for col_letter, label, width, readonly in cabecalhos:
        cell = ws[f'{col_letter}3']
        cell.value = label
        cell.font = font_header
        cell.fill = fill_header
        cell.alignment = center
        cell.border = borda
        ws.column_dimensions[col_letter].width = width

    # ── Dados ─────────────────────────────────────────────────────────────────
    for i, eq in enumerate(equipamentos):
        row = i + 4
        dados = [
            eq['id'],
            eq['codigo'],
            eq['tag_alternativa'] or '',   # TAG_NOVA — editável
            eq['nome'],
            eq['fabricante'] or '',
            eq['modelo'] or '',
            eq['fabrica'],
            eq['setor'],
            eq['local_setor'] or '',
            eq['status'],
            (eq['tipo_manutencao'] or '').replace('_', ' '),
            eq['qtd_os'],
            eq['qtd_planos'],
        ]
        for col_idx, (col_letter, label, width, readonly) in enumerate(cabecalhos):
            cell = ws[f'{col_letter}{row}']
            cell.value = dados[col_idx]
            cell.border = borda
            cell.alignment = center if col_idx in (0, 6, 9, 11, 12) else left

            if col_letter == 'C':   # TAG_NOVA — editável
                cell.fill = fill_tag_nova
                cell.font = Font(bold=True, size=9)
            elif col_letter == 'B': # TAG_ATUAL — somente leitura
                cell.fill = fill_tag_atual
                cell.font = Font(bold=True, size=9, color='92400E')
            else:
                cell.fill = fill_readonly
                cell.font = font_readonly

    # ── Congelar painel e filtro automático ──────────────────────────────────
    ws.freeze_panes = 'C4'
    ws.auto_filter.ref = f'A3:M{len(equipamentos)+3}'
    ws.row_dimensions[3].height = 22

    # ── Aba de instruções ─────────────────────────────────────────────────────
    ws2 = wb.create_sheet('Instruções')
    instrucoes = [
        ('Como usar este arquivo:', True),
        ('', False),
        ('1. Na aba "Equipamentos", preencha a coluna TAG_NOVA (verde) com o novo código.', False),
        ('2. Equipamentos sem preenchimento serão ignorados na importação.', False),
        ('3. O novo código (TAG_NOVA) será salvo na coluna "tag_alternativa" do banco.', False),
        ('4. A coluna TAG_ATUAL (amarela) nunca é alterada — é apenas referência.', False),
        ('5. Após preencher, execute: python recodificar_equipamentos.py importar', False),
        ('', False),
        ('Sugestão de convenção de TAG:', True),
        ('', False),
        ('  Robô de Solda       → RS-01, RS-02...', False),
        ('  Robô de Dobra       → RD-01', False),
        ('  Empilhadeira Elét.  → EE-01, EE-02...', False),
        ('  Empilhadeira Motor  → EM-01', False),
        ('  Talha               → TL-01, TL-02...', False),
        ('  Bebedouro           → BB-01, BB-02...', False),
        ('  Transformador       → TR-01, TR-02...', False),
        ('  Serra               → SR-01, SR-02...', False),
        ('  Compressor          → CP-01', False),
        ('  Gerador             → GE-01', False),
        ('  Laser Tubo          → LT-01', False),
        ('', False),
        ('Formato recomendado: [SIGLA]-[NÚMERO com 2 dígitos]', True),
        ('Exemplos: RS-01, EE-14, TL-10, BB-03', False),
    ]
    for linha, (texto, negrito) in enumerate(instrucoes, start=1):
        c = ws2.cell(row=linha, column=1, value=texto)
        c.font = Font(bold=negrito, size=10)
    ws2.column_dimensions['A'].width = 60

    wb.save(EXCEL_PATH)
    total = len(equipamentos)
    print(f'✓ Arquivo gerado: {EXCEL_PATH}')
    print(f'  {total} equipamentos exportados.')
    print(f'  Preencha a coluna TAG_NOVA (verde) e execute:')
    print(f'  python recodificar_equipamentos.py importar')


# ──────────────────────────────────────────────────────────────────────────────
# IMPORTAR
# ──────────────────────────────────────────────────────────────────────────────
def importar():
    if not os.path.exists(EXCEL_PATH):
        print(f'[ERRO] Arquivo não encontrado: {EXCEL_PATH}')
        print('Execute primeiro: python recodificar_equipamentos.py exportar')
        sys.exit(1)

    wb = openpyxl.load_workbook(EXCEL_PATH, read_only=True, data_only=True)
    ws = wb.active
    rows = list(ws.iter_rows(min_row=4, values_only=True))  # pula título, instrução e cabeçalho

    conn = conectar()
    atualizados = ignorados = erros = 0
    conflitos = []

    for row in rows:
        if not row or row[0] is None:
            continue

        eq_id   = row[0]
        tag_atual = str(row[1]).strip() if row[1] else ''
        tag_nova  = str(row[2]).strip() if row[2] else ''

        if not tag_nova:
            ignorados += 1
            continue

        # Verificar conflito: tag_nova já usada como codigo ou tag_alternativa de outro equipamento
        conflito_cod = conn.execute(
            "SELECT id, nome FROM equipamentos WHERE codigo=? AND id!=?",
            (tag_nova, eq_id)
        ).fetchone()
        conflito_alt = conn.execute(
            "SELECT id, nome FROM equipamentos WHERE tag_alternativa=? AND id!=?",
            (tag_nova, eq_id)
        ).fetchone()

        if conflito_cod or conflito_alt:
            outro = conflito_cod or conflito_alt
            conflitos.append(f'  TAG_NOVA "{tag_nova}" já usada pelo equipamento id={outro["id"]} — {outro["nome"]}')
            erros += 1
            continue

        conn.execute(
            "UPDATE equipamentos SET tag_alternativa=? WHERE id=?",
            (tag_nova, eq_id)
        )
        atualizados += 1

    conn.commit()
    conn.close()

    print(f'✓ Importação concluída.')
    print(f'  Atualizados : {atualizados}')
    print(f'  Ignorados   : {ignorados} (TAG_NOVA vazia)')
    print(f'  Erros       : {erros} (conflito de TAG)')
    if conflitos:
        print('  Conflitos encontrados:')
        for c in conflitos:
            print(c)
    if atualizados > 0:
        print(f'\n  Acesse /equipamentos/ no sistema para ver as TAGs alternativas.')


# ──────────────────────────────────────────────────────────────────────────────
# MAIN
# ──────────────────────────────────────────────────────────────────────────────
if __name__ == '__main__':
    if len(sys.argv) < 2 or sys.argv[1] not in ('exportar', 'importar'):
        print(__doc__)
        print('Uso: python recodificar_equipamentos.py [exportar|importar]')
        sys.exit(1)

    print('=' * 60)
    print('  SGM — Recodificação de Equipamentos')
    print('=' * 60)

    if sys.argv[1] == 'exportar':
        exportar()
    else:
        importar()
