"""O.S. preventivas escaneadas no Google Drive (pasta "OS Preventiva Scanneadas").

Os arquivos seguem o padrão "OS 84104.pdf": o número vem do nome, sem OCR.
O índice número -> arquivo fica em data/drive_preventiva_scans.json e é
refeito a cada 10 minutos. O PDF é baixado pelo servidor (conta automática do
SGM), então o usuário não precisa ter acesso à pasta no Drive.
"""
import io
import json
import logging
import os
import re
import threading
from datetime import datetime

FOLDER_ID = os.environ.get('PREVENTIVA_DRIVE_FOLDER_ID') or '1bDVQREuhwHvn0mH-_VewZbol1fHtPGSw'
APP_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..'))
SYSTEM_ROOT = os.path.abspath(os.path.join(APP_ROOT, '..', '..'))
KEY_PATH = os.path.join(SYSTEM_ROOT, 'config', 'google-drive-os.json')
INDEX_PATH = os.path.join(APP_ROOT, 'data', 'drive_preventiva_scans.json')
LOG = logging.getLogger('drive_preventiva')
_LOCK = threading.Lock()
_cache = {'mtime': None, 'files': {}}


def numero_os(valor):
    """'OS 084104' / '84104' -> '84104' (último grupo de dígitos, sem zeros à esquerda)."""
    nums = re.findall(r'\d+', str(valor or ''))
    return str(int(nums[-1])) if nums else ''


def _service():
    from google.oauth2 import service_account
    from googleapiclient.discovery import build
    cred = service_account.Credentials.from_service_account_file(
        KEY_PATH, scopes=['https://www.googleapis.com/auth/drive.readonly'])
    return build('drive', 'v3', credentials=cred, cache_discovery=False)


def sincronizar():
    """Relê a pasta do Drive e grava o índice. Retorna quantos números foram mapeados."""
    if not _LOCK.acquire(blocking=False):
        return None
    try:
        service = _service()
        files, token = {}, None
        while True:
            res = service.files().list(
                q=f"'{FOLDER_ID}' in parents and trashed=false and mimeType='application/pdf'",
                fields='nextPageToken,files(id,name,modifiedTime,size)', pageSize=1000,
                pageToken=token, supportsAllDrives=True, includeItemsFromAllDrives=True,
            ).execute()
            for f in res.get('files', []):
                m = re.search(r'\d{3,10}', f.get('name', ''))
                if not m:
                    continue
                files.setdefault(str(int(m.group())), []).append({
                    'id': f['id'], 'nome': f['name'], 'modificado': f.get('modifiedTime'),
                    'tamanho': int(f.get('size') or 0),
                })
            token = res.get('nextPageToken')
            if not token:
                break
        # Mais de um PDF para a mesma O.S.: o mais recente primeiro.
        for lista in files.values():
            lista.sort(key=lambda x: x.get('modificado') or '', reverse=True)
        os.makedirs(os.path.dirname(INDEX_PATH), exist_ok=True)
        tmp = INDEX_PATH + '.tmp'
        with open(tmp, 'w', encoding='utf-8') as out:
            json.dump({'folder_id': FOLDER_ID, 'gerado_em': datetime.now().astimezone().isoformat(),
                       'files': files}, out, ensure_ascii=False)
        os.replace(tmp, INDEX_PATH)
        LOG.info('Preventivas escaneadas no Drive: %s O.S.', len(files))
        return len(files)
    finally:
        _LOCK.release()


def indice():
    """{numero: [arquivos]} lido do disco, recarregado só quando o arquivo muda."""
    try:
        mtime = os.path.getmtime(INDEX_PATH)
    except OSError:
        return {}
    if _cache['mtime'] != mtime:
        try:
            with open(INDEX_PATH, encoding='utf-8') as src:
                _cache['files'] = json.load(src).get('files', {})
            _cache['mtime'] = mtime
        except (OSError, ValueError):
            pass
    return _cache['files']


def idade_indice():
    try:
        return max(0.0, datetime.now().timestamp() - os.path.getmtime(INDEX_PATH))
    except OSError:
        return float('inf')


def sincronizar_em_segundo_plano(se_mais_velho_que=60):
    """Dispara uma leitura do Drive sem bloquear a requisição (no máximo 1 por vez)."""
    if idade_indice() < se_mais_velho_que or _LOCK.locked():
        return False

    def run():
        try:
            sincronizar()
        except Exception:
            LOG.exception('Falha ao ler as preventivas escaneadas do Drive')
    threading.Thread(target=run, name='drive-preventiva-sync-now', daemon=True).start()
    return True


def arquivo_da_os(os_valor):
    lista = indice().get(numero_os(os_valor)) or []
    return lista[0] if lista else None


def baixar(file_id):
    from googleapiclient.http import MediaIoBaseDownload
    stream = io.BytesIO()
    downloader = MediaIoBaseDownload(stream, _service().files().get_media(fileId=file_id),
                                     chunksize=4 * 1024 * 1024)
    done = False
    while not done:
        _, done = downloader.next_chunk()
    return stream.getvalue()


def iniciar_agendador(intervalo=600):
    def worker():
        threading.Event().wait(20)
        while True:
            try:
                sincronizar()
            except Exception:
                LOG.exception('Falha ao ler as preventivas escaneadas do Drive')
            threading.Event().wait(intervalo)
    t = threading.Thread(target=worker, name='drive-preventiva-sync', daemon=True)
    t.start()
    return t
