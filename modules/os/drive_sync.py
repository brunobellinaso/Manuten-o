"""Sincronização automática das O.S. escaneadas no Google Drive."""
import io
import json
import logging
import os
import re
import sqlite3
import subprocess
import tempfile
import threading
import unicodedata
from datetime import datetime

import fitz
from google.oauth2 import service_account
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError
from googleapiclient.http import MediaIoBaseDownload


FOLDER_ID = '1nHGMq52VgkEkvSfZ9aHgHR-CFEgB7odX'
APP_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..'))
SYSTEM_ROOT = os.path.abspath(os.path.join(APP_ROOT, '..', '..'))
KEY_PATH = os.path.join(SYSTEM_ROOT, 'config', 'google-drive-os.json')
INDEX_PATH = os.path.join(APP_ROOT, 'data', 'drive_os_scans.json')
DB_PATH = os.path.join(APP_ROOT, 'manutencao.db')
LOG = logging.getLogger('drive_os_sync')
_LOCK = threading.Lock()


def _service():
    cred = service_account.Credentials.from_service_account_file(
        KEY_PATH, scopes=['https://www.googleapis.com/auth/drive.readonly'])
    return build('drive', 'v3', credentials=cred, cache_discovery=False)


def _files(service):
    token = None
    while True:
        result = service.files().list(
            q=f"'{FOLDER_ID}' in parents and trashed=false and mimeType='application/pdf'",
            fields='nextPageToken,files(id,name,modifiedTime,size)',
            pageSize=1000, pageToken=token, supportsAllDrives=True,
            includeItemsFromAllDrives=True,
        ).execute()
        yield from result.get('files', [])
        token = result.get('nextPageToken')
        if not token:
            break


def _assert_folder_access(service):
    """Falha explicitamente quando a conta automática não enxerga a pasta."""
    try:
        return service.files().get(
            fileId=FOLDER_ID,
            fields='id,name,mimeType',
            supportsAllDrives=True,
        ).execute()
    except HttpError as exc:
        raise PermissionError(
            'A conta automática do SGM não possui acesso à pasta de O.S. escaneadas.'
        ) from exc


def _download(service, file_id):
    stream = io.BytesIO()
    downloader = MediaIoBaseDownload(stream, service.files().get_media(fileId=file_id), chunksize=2 * 1024 * 1024)
    done = False
    while not done:
        _, done = downloader.next_chunk()
    return stream.getvalue()


def _ticket_numbers():
    with sqlite3.connect(DB_PATH) as db:
        rows = db.execute('SELECT numero FROM ordens_servico').fetchall()
    result = set()
    for (value,) in rows:
        nums = re.findall(r'\d+', str(value or ''))
        if nums:
            result.add(str(int(nums[-1])))
    return result


def _find_number(text, valid):
    normalized = unicodedata.normalize('NFKD', text or '')
    normalized = ''.join(char for char in normalized if not unicodedata.combining(char))
    patterns = (
        r'ORDEM\s+DE\s+SERVI\s*C?\s*O\s*(?:N[O.]*)?\s*[:.-]?\s*0*(\d{4,10})',
        r'\bO\.?\s*S\.?\s*(?:N[O.]*)?\s*[:.-]?\s*0*(\d{4,10})',
    )
    for pattern in patterns:
        for value in re.findall(pattern, normalized, re.I):
            number = str(int(value))
            if number in valid:
                return number
    return None


def _find_valid_digits(text, valid):
    """Aceita na célula do número somente O.S. que realmente existem no SGM."""
    for value in re.findall(r'(?<!\d)0*(\d{4,10})(?!\d)', text or ''):
        number = str(int(value))
        if number in valid:
            return number
    return None


def _tesseract_path():
    candidates = (
        os.environ.get('TESSERACT_CMD'),
        r'C:\Program Files\Tesseract-OCR\tesseract.exe',
        os.path.join(os.environ.get('LOCALAPPDATA', ''), 'Programs', 'Tesseract-OCR', 'tesseract.exe'),
    )
    return next((p for p in candidates if p and os.path.isfile(p)), None)


def _number_from_pdf(data, valid):
    doc = fitz.open(stream=data, filetype='pdf')
    embedded = '\n'.join(page.get_text() for page in list(doc)[:2])
    number = _find_number(embedded, valid) or _find_valid_digits(embedded, valid)
    if number:
        return number
    tesseract = _tesseract_path()
    if not tesseract:
        return None
    for page in list(doc)[:2]:
        paths = []
        try:
            # O número fica no topo; limitar a área acelera e melhora o OCR.
            clip = fitz.Rect(0, 0, page.rect.width, page.rect.height * .42)
            image = page.get_pixmap(matrix=fitz.Matrix(2.2, 2.2), clip=clip, alpha=False).tobytes('png')
            with tempfile.NamedTemporaryFile(suffix='.png', delete=False) as tmp:
                tmp.write(image)
                path = tmp.name
                paths.append(path)
            proc = subprocess.run(
                [tesseract, path, 'stdout', '-l', 'eng', '--psm', '6'],
                capture_output=True, text=False, timeout=60,
                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
            )
            ocr_text = (proc.stdout or b'').decode('utf-8', errors='ignore')
            if not ocr_text.strip():
                ocr_text = (proc.stdout or b'').decode('cp1252', errors='ignore')
            number = _find_number(ocr_text, valid) or _find_valid_digits(ocr_text, valid)
            if number:
                return number

            # Segunda leitura direcionada à célula do número da O.S.
            # Em PDFs de scanner, as linhas da tabela podem ocultar essa célula
            # durante o OCR da página completa.
            number_clips = (
                fitz.Rect(page.rect.width * .23, page.rect.height * .115,
                          page.rect.width * .47, page.rect.height * .160),
                fitz.Rect(page.rect.width * .20, page.rect.height * .100,
                          page.rect.width * .52, page.rect.height * .190),
                fitz.Rect(page.rect.width * .15, page.rect.height * .090,
                          page.rect.width * .75, page.rect.height * .200),
            )
            for number_clip in number_clips:
                number_image = page.get_pixmap(
                    matrix=fitz.Matrix(6, 6), clip=number_clip,
                    alpha=False, colorspace=fitz.csGRAY
                ).tobytes('png')
                with tempfile.NamedTemporaryFile(suffix='.png', delete=False) as tmp:
                    tmp.write(number_image)
                    number_path = tmp.name
                    paths.append(number_path)
                for psm in ('6', '7', '11'):
                    proc = subprocess.run(
                        [tesseract, number_path, 'stdout', '-l', 'eng', '--psm', psm],
                        capture_output=True, text=False, timeout=60,
                        creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
                    )
                    cell_text = (proc.stdout or b'').decode('utf-8', errors='ignore')
                    if not cell_text.strip():
                        cell_text = (proc.stdout or b'').decode('cp1252', errors='ignore')
                    number = _find_number(cell_text, valid) or _find_valid_digits(cell_text, valid)
                    if number:
                        return number
        finally:
            for path in paths:
                try:
                    os.remove(path)
                except OSError:
                    pass
    return None


def _save_index(index):
    index['folder_id'] = FOLDER_ID
    index['generated_at'] = datetime.now().astimezone().isoformat()
    os.makedirs(os.path.dirname(INDEX_PATH), exist_ok=True)
    temp_path = INDEX_PATH + '.tmp'
    with open(temp_path, 'w', encoding='utf-8') as out:
        json.dump(index, out, ensure_ascii=False, indent=2)
    os.replace(temp_path, INDEX_PATH)


def _numero_local(valor):
    numeros = re.findall(r'\d+', str(valor or ''))
    return str(int(numeros[-1])) if numeros else ''


def _data_conclusao_drive(item):
    valor = str((item or {}).get('updated_at') or '').strip()
    if valor:
        try:
            return datetime.fromisoformat(valor.replace('Z', '+00:00')).astimezone().strftime('%Y-%m-%d %H:%M:%S')
        except ValueError:
            pass
    return datetime.now().strftime('%Y-%m-%d %H:%M:%S')


def concluir_ordens_mapeadas(mapped=None):
    """Encerra O.S. com PDF identificado, preservando os dados já registrados."""
    if mapped is None:
        try:
            with open(INDEX_PATH, encoding='utf-8') as src:
                mapped = json.load(src).get('files', {})
        except (OSError, ValueError):
            mapped = {}
    if not mapped:
        return 0

    db = sqlite3.connect(DB_PATH, timeout=60)
    db.row_factory = sqlite3.Row
    db.execute('PRAGMA busy_timeout=60000')
    usuario = db.execute("""SELECT id FROM usuarios WHERE ativo=1
        ORDER BY CASE WHEN lower(username)='admin' THEN 0 ELSE 1 END, id LIMIT 1""").fetchone()
    usuario_id = usuario['id'] if usuario else None
    atualizadas = 0
    agora = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
    try:
        ordens = db.execute("""SELECT id,numero,status,data_abertura,data_execucao,
            concluido_em,descricao_execucao FROM ordens_servico""").fetchall()
        for ordem in ordens:
            item = mapped.get(_numero_local(ordem['numero']))
            if not item or str(ordem['status'] or '').strip().lower() in ('validada', 'concluída', 'concluida'):
                continue
            concluido_em = str(ordem['concluido_em'] or '').strip()
            descricao_execucao = str(ordem['descricao_execucao'] or '').strip()
            if not concluido_em or not descricao_execucao:
                continue
            data_execucao = ordem['data_execucao'] or str(concluido_em)[:10] or ordem['data_abertura']
            db.execute("""UPDATE ordens_servico
                SET status='concluída', data_execucao=?, concluido_em=?,
                    descricao_execucao=?, atualizado_em=? WHERE id=?""",
                (data_execucao, concluido_em, descricao_execucao, agora, ordem['id']))
            db.execute("""INSERT INTO os_historico
                (os_id,status_anterior,status_novo,usuario_id,observacao,criado_em)
                VALUES (?,?,'concluída',?,'Conclusão confirmada com data, hora e descrição preenchidas.',?)""",
                (ordem['id'], ordem['status'], usuario_id, agora))
            atualizadas += 1
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()
    return atualizadas


def sync_drive_scans():
    if not _LOCK.acquire(blocking=False):
        return {'status': 'already_running'}
    try:
        if not os.path.isfile(KEY_PATH):
            raise FileNotFoundError(KEY_PATH)
        try:
            with open(INDEX_PATH, encoding='utf-8') as src:
                index = json.load(src)
        except (OSError, ValueError):
            index = {'folder_id': FOLDER_ID, 'files': {}}
        mapped = index.setdefault('files', {})
        unidentified_files = index.setdefault('unidentified', {})
        # Nao trave arquivos que ficaram como nao identificados: uma O.S. pode
        # ter sido cadastrada depois, ou o arquivo pode ter sido renomeado no Drive.
        # Somente os PDFs ja mapeados por numero sao ignorados.
        processed_ids = {item.get('id') for item in mapped.values() if item.get('id')}
        known_ids = set(processed_ids)
        valid = _ticket_numbers()
        service = _service()
        _assert_folder_access(service)
        added = unidentified = changed = 0
        current_ids = set()
        for item in _files(service):
            current_ids.add(item['id'])
            if item['id'] in known_ids:
                continue
            # Nomes no padrão "OS 12345" são resolvidos sem OCR. Arquivos com
            # nome automático do scanner continuam sendo abertos e lidos.
            number = _find_number(item.get('name', ''), valid)
            if not number:
                data = _download(service, item['id'])
                number = _number_from_pdf(data, valid)
            if not number:
                unidentified += 1
                unidentified_files[item['id']] = {
                    'title': item.get('name'),
                    'updated_at': item.get('modifiedTime'),
                }
                # Mantem no indice de pendencias, mas sem marcar como processado;
                # assim a sincronizacao tenta novamente na proxima rodada.
                LOG.warning('O.S. não identificada no Drive: %s (%s)', item['name'], item['id'])
                changed += 1
                if changed % 25 == 0:
                    index['processed_ids'] = sorted(processed_ids)
                    _save_index(index)
                continue
            mapped[number] = {
                'id': item['id'], 'title': item['name'],
                'url': f"https://drive.google.com/file/d/{item['id']}/view?usp=drivesdk",
                'updated_at': item.get('modifiedTime'),
            }
            unidentified_files.pop(item['id'], None)
            known_ids.add(item['id'])
            processed_ids.add(item['id'])
            added += 1
            changed += 1
            if changed % 10 == 0:
                index['processed_ids'] = sorted(processed_ids)
                _save_index(index)
        stale_numbers = [number for number, item in mapped.items()
                         if item.get('id') and item['id'] not in current_ids]
        for number in stale_numbers:
            processed_ids.discard(mapped[number].get('id'))
            mapped.pop(number, None)
        index['processed_ids'] = sorted(processed_ids)
        _save_index(index)
        concluded = concluir_ordens_mapeadas(mapped)
        LOG.info('Drive O.S.: adicionadas=%s não identificadas=%s concluídas=%s', added, unidentified, concluded)
        return {'status': 'ok', 'added': added, 'unidentified': unidentified,
                'concluded': concluded, 'total': len(mapped)}
    finally:
        _LOCK.release()


def start_drive_scan_scheduler(interval_seconds=300):
    def worker():
        # Aguarda o portal subir para nao disputar CPU e rede na abertura.
        threading.Event().wait(60)
        # Executa já na inicialização e depois a cada cinco minutos.
        while True:
            try:
                sync_drive_scans()
            except Exception:
                LOG.exception('Falha na sincronização das O.S. do Drive')
            threading.Event().wait(interval_seconds)
    thread = threading.Thread(target=worker, name='drive-os-sync', daemon=True)
    thread.start()
    return thread
