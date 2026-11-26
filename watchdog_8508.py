"""Watchdog simples para manter o SGM Manutenção ativo na porta 8508."""
import os
import socket
import subprocess
import sys
import time
from datetime import datetime

BASE = os.path.dirname(os.path.abspath(__file__))
LOG = os.path.join(BASE, "watchdog_8508.log")
HOST = "127.0.0.1"
PORT = 8508


def log(message):
    try:
        with open(LOG, "a", encoding="utf-8") as fh:
            fh.write(f"{datetime.now().isoformat(timespec='seconds')} {message}\n")
    except Exception:
        pass


def port_open():
    try:
        with socket.create_connection((HOST, PORT), timeout=4):
            return True
    except OSError:
        return False


def start_server():
    subprocess.Popen(
        [sys.executable, "serve.py"],
        cwd=BASE,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    log("Servidor iniciado pelo watchdog.")


def main():
    log("Watchdog iniciado.")
    while True:
        if not port_open():
            log("Porta 8508 fora do ar; tentando reiniciar.")
            start_server()
            time.sleep(12)
        time.sleep(20)


if __name__ == "__main__":
    main()
