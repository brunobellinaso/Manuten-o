"""Índice local dos PDFs de O.S. escaneadas armazenados no Google Drive."""
import json
import os
import re

_INDEX_PATH = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..', 'data', 'drive_os_scans.json'))

def _index():
    # O sincronizador troca o arquivo de forma atômica. Ler novamente aqui
    # garante que links novos apareçam sem reiniciar o servidor.
    try:
        with open(_INDEX_PATH, encoding='utf-8') as arquivo:
            return json.load(arquivo).get('files', {})
    except (OSError, ValueError):
        return {}

def numero_os(valor):
    numeros = re.findall(r'\d+', str(valor or ''))
    return str(int(numeros[-1])) if numeros else ''

def aplicar_links_drive(ordens):
    indice = _index()
    resultado = []
    for registro in ordens:
        # sqlite3.Row e somente leitura e nao possui get; converta antes.
        ordem = dict(registro)
        item = indice.get(numero_os(ordem.get('numero')))
        ordem['scan_drive_url'] = item.get('url') if item else None
        ordem['scan_drive_nome'] = item.get('title') if item else None
        resultado.append(ordem)
    return resultado
