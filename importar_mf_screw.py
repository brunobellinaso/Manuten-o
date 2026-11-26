"""Atualiza o cadastro de equipamentos pela aba principal ``Lista de MF``."""
import argparse
import re
import sqlite3
import unicodedata
from datetime import date, datetime
from pathlib import Path

import openpyxl


def text(value):
    if value is None:
        return None
    value = str(value).strip()
    return None if not value or value.upper() in {'#N/A', 'NONE', 'N/A', '-'} else value


def mf_key(value):
    """Aceita somente códigos MF; números soltos no rodapé não são máquinas."""
    match = re.fullmatch(r'\s*MF\s*0*(\d+)\s*', str(value or ''), re.I)
    return int(match.group(1)) if match else None


def iso_date(value):
    if isinstance(value, (datetime, date)):
        return value.strftime('%Y-%m-%d')
    return text(value)


def money(value):
    if value in (None, ''):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    cleaned = re.sub(r'[^0-9,.-]', '', str(value)).replace('.', '').replace(',', '.')
    try:
        return float(cleaned)
    except ValueError:
        return None


def normalized(value):
    value = unicodedata.normalize('NFKD', str(value or '').strip())
    return ''.join(c for c in value if not unicodedata.combining(c)).upper()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('xlsx', type=Path)
    parser.add_argument('--db', type=Path, default=Path(__file__).with_name('manutencao.db'))
    args = parser.parse_args()

    workbook = openpyxl.load_workbook(args.xlsx, read_only=True, data_only=True)
    sheet = workbook['Lista de MF']
    records = []
    ignored = 0
    for index, row in enumerate(sheet.iter_rows(values_only=True), 1):
        if index == 1:
            continue
        if not row or mf_key(row[0]) is None:
            if row and row[0] not in (None, ''):
                ignored += 1
            continue
        records.append(row)

    connection = sqlite3.connect(args.db, timeout=30)
    connection.row_factory = sqlite3.Row
    connection.execute('PRAGMA busy_timeout=30000')
    cursor = connection.cursor()
    stamp = datetime.now().strftime('%Y-%m-%d %H:%M:%S')

    def any_key(value):
        match = re.search(r'(\d+)', str(value or ''))
        return int(match.group(1)) if match else None

    existing_by_key = {
        any_key(row['codigo']): row for row in cursor.execute('SELECT * FROM equipamentos')
        if any_key(row['codigo']) is not None
    }
    sectors = {}
    for row in cursor.execute('SELECT * FROM setores ORDER BY ativo DESC, id'):
        sectors.setdefault(row['nome'].strip().casefold(), row)

    inserted = updated = sectors_created = 0
    seen = set()
    try:
        for row in records:
            code_raw, name, model, manufacturer, sector_name, acquired, value, cigam, family, group, status_raw, area, _, note = row[:14]
            key = mf_key(code_raw)
            if key in seen:
                ignored += 1
                continue
            seen.add(key)
            code = f'MF{key:03d}'
            name = text(name) or f'Equipamento {code}'
            sector_name = text(sector_name) or 'Sem setor definido'
            sector = sectors.get(sector_name.casefold())
            if not sector:
                cursor.execute(
                    'INSERT INTO setores (nome,fabrica,ativo,criado_em) VALUES (?,?,1,?)',
                    (sector_name, 'Geral', stamp),
                )
                sector = {'id': cursor.lastrowid, 'nome': sector_name, 'fabrica': 'Geral'}
                sectors[sector_name.casefold()] = sector
                sectors_created += 1
            else:
                cursor.execute('UPDATE setores SET ativo=1 WHERE id=?', (sector['id'],))

            raw_status = normalized(text(status_raw) or 'ATIVO')
            status = {'ATIVO': 'ativo', 'INATIVO': 'inativo', 'EXCLUIDO': 'excluido'}.get(raw_status, 'ativo')
            metadata = ' | '.join(item for item in (
                f'Família: {text(family)}' if text(family) else None,
                f'Grupo: {text(group)}' if text(group) else None,
                f'Área responsável: {text(area)}' if text(area) else None,
                f'Observação da planilha: {text(note)}' if text(note) else None,
            ) if item) or None
            existing = existing_by_key.get(key)
            if existing:
                observations = existing['observacoes'] or metadata
                cursor.execute(
                    '''UPDATE equipamentos SET codigo=?,nome=?,fabricante=?,modelo=?,fabrica=?,setor_id=?,
                       local_setor=?,data_instalacao=?,status=?,observacoes=?,tag_alternativa=?,valor_aquisicao=?,
                       familia=?,grupo=?,area_responsavel=?,atualizado_em=? WHERE id=?''',
                    (code, name, text(manufacturer), text(model), sector['fabrica'], sector['id'], sector_name,
                     iso_date(acquired), status, observations, text(cigam), money(value), text(family), text(group),
                     text(area), stamp, existing['id']),
                )
                updated += 1
            else:
                cursor.execute(
                    '''INSERT INTO equipamentos
                       (codigo,nome,fabricante,modelo,fabrica,setor_id,local_setor,data_instalacao,status,
                        observacoes,tag_alternativa,valor_aquisicao,familia,grupo,area_responsavel,criado_em,atualizado_em)
                       VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)''',
                    (code, name, text(manufacturer), text(model), sector['fabrica'], sector['id'], sector_name,
                     iso_date(acquired), status, metadata, text(cigam), money(value), text(family), text(group),
                     text(area), stamp, stamp),
                )
                inserted += 1

        generic = cursor.execute(
            "SELECT id FROM equipamentos WHERE REPLACE(codigo,' ','')='80011094'"
        ).fetchone()
        if generic:
            cursor.execute(
                "UPDATE equipamentos SET nome=?,status='ativo',atualizado_em=? WHERE id=?",
                ('Serviço geral - sem máquina', stamp, generic['id']),
            )
        connection.commit()
    except Exception:
        connection.rollback()
        raise

    total = cursor.execute('SELECT COUNT(*) FROM equipamentos').fetchone()[0]
    active = cursor.execute("SELECT COUNT(*) FROM equipamentos WHERE status='ativo'").fetchone()[0]
    print(
        f'IMPORT_OK inserted={inserted} updated={updated} ignored={ignored} '
        f'sectors_created={sectors_created} total={total} active={active} generic=80011094'
    )


if __name__ == '__main__':
    main()
