"""
Worker de impressão Zebra ZT230 — rodar no agro126.
Monitora a pasta de spool em \\sistema\SISTEMA\modules\manutenção\spool\
e imprime cada arquivo .zpl encontrado localmente via win32print.

NÃO precisa de porta aberta no firewall — só faz conexões de saída (SMB).

Instalar:   pip install pywin32
Iniciar:    python sgm_print_worker.py
            (ou via Agendador de Tarefas / iniciar_print_worker.bat)
"""
import os
import sys
import time
import glob
import logging
import shutil

PRINTER_NAME = os.environ.get("ZEBRA_PRINTER", r"ZDesigner ZT230-200dpi ZPL copia1")
SPOOL_DIR    = os.environ.get("ZEBRA_SPOOL_DIR",
                              r"\\sistema\SISTEMA\modules\manutenção\spool")
POLL_INTERVAL = float(os.environ.get("POLL_INTERVAL", "2"))   # segundos
DONE_DIR     = os.path.join(SPOOL_DIR, "done")

_log_dir = os.path.dirname(os.path.abspath(__file__))
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    handlers=[
        logging.FileHandler(os.path.join(_log_dir, "print_worker.log"), encoding="utf-8"),
        logging.StreamHandler(sys.stdout),
    ]
)
log = logging.getLogger("print_worker")


def imprimir_arquivo(zpl_path: str) -> bool:
    try:
        import win32print
        with open(zpl_path, 'rb') as f:
            zpl = f.read()
        h = win32print.OpenPrinter(PRINTER_NAME)
        try:
            win32print.StartDocPrinter(h, 1, ("SGM Etiquetas", None, "RAW"))
            win32print.StartPagePrinter(h)
            win32print.WritePrinter(h, zpl)
            win32print.EndPagePrinter(h)
            win32print.EndDocPrinter(h)
        finally:
            win32print.ClosePrinter(h)
        log.info(f"Impresso: {os.path.basename(zpl_path)} ({len(zpl)} bytes)")
        return True
    except Exception as e:
        log.error(f"Erro ao imprimir {os.path.basename(zpl_path)}: {e}")
        return False


def main():
    log.info(f"Worker iniciado. Spool: {SPOOL_DIR} | Impressora: {PRINTER_NAME}")
    os.makedirs(DONE_DIR, exist_ok=True)

    while True:
        try:
            jobs = sorted(glob.glob(os.path.join(SPOOL_DIR, "*.zpl")))
            for job in jobs:
                ok = imprimir_arquivo(job)
                dest = os.path.join(DONE_DIR, os.path.basename(job))
                try:
                    shutil.move(job, dest)
                except Exception as e:
                    log.warning(f"Não foi possível mover {job} para done: {e}")
                    try: os.remove(job)
                    except: pass

            # Limpa arquivos done com mais de 1 hora
            for f in glob.glob(os.path.join(DONE_DIR, "*.zpl")):
                if time.time() - os.path.getmtime(f) > 3600:
                    try: os.remove(f)
                    except: pass

        except Exception as e:
            log.error(f"Erro no loop principal: {e}")

        time.sleep(POLL_INTERVAL)


if __name__ == "__main__":
    main()
