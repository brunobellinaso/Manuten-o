"""
Servidor de impressão HTTP para Zebra ZT230 — rodar no agro126.
Recebe ZPL via POST /print e envia direto para a impressora local via win32print.

Instalar:   pip install flask waitress pywin32
Iniciar:    python sgm_print_server.py
            (ou via Agendador de Tarefas — ver iniciar_print_server.bat)
"""
import os, sys, logging
from flask import Flask, request, jsonify

PRINTER_NAME = os.environ.get("ZEBRA_PRINTER", r"ZDesigner ZT230-200dpi ZPL copia1")
PORT         = int(os.environ.get("PRINT_SERVER_PORT", "8765"))
SECRET       = os.environ.get("PRINT_SECRET", "")

_log_dir = os.path.dirname(os.path.abspath(__file__))
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    handlers=[
        logging.FileHandler(os.path.join(_log_dir, "print_server.log"), encoding="utf-8"),
        logging.StreamHandler(sys.stdout),
    ]
)
log = logging.getLogger("print_server")

app = Flask(__name__)


@app.post("/print")
def imprimir():
    if SECRET and request.headers.get("X-Print-Secret") != SECRET:
        return jsonify({"ok": False, "erro": "Não autorizado"}), 403

    zpl = request.get_data()
    if not zpl:
        return jsonify({"ok": False, "erro": "Sem dados ZPL"}), 400

    try:
        import win32print
        h = win32print.OpenPrinter(PRINTER_NAME)
        try:
            win32print.StartDocPrinter(h, 1, ("SGM Etiquetas", None, "RAW"))
            win32print.StartPagePrinter(h)
            win32print.WritePrinter(h, zpl)
            win32print.EndPagePrinter(h)
            win32print.EndDocPrinter(h)
        finally:
            win32print.ClosePrinter(h)
        log.info(f"Impresso: {len(zpl)} bytes → {PRINTER_NAME}")
        return jsonify({"ok": True})
    except Exception as e:
        log.error(f"Erro ao imprimir: {e}")
        return jsonify({"ok": False, "erro": str(e)}), 500


@app.get("/status")
def status():
    try:
        import win32print
        printers = [p[2] for p in win32print.EnumPrinters(6, None, 1)]
        zebra_ok = any(PRINTER_NAME in p for p in printers)
        return jsonify({"ok": True, "zebra": zebra_ok, "impressora_alvo": PRINTER_NAME, "impressoras": printers})
    except Exception as e:
        return jsonify({"ok": False, "erro": str(e)})


if __name__ == "__main__":
    log.info(f"Servidor de impressão iniciando em http://0.0.0.0:{PORT}")
    log.info(f"Impressora alvo: {PRINTER_NAME}")
    try:
        from waitress import serve
        serve(app, host="0.0.0.0", port=PORT, threads=4)
    except ImportError:
        log.warning("waitress não instalado — usando servidor de desenvolvimento Flask")
        app.run(host="0.0.0.0", port=PORT, debug=False)
