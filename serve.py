"""Servidor — porta 8090"""
import os
from app import create_app

app = create_app()

if __name__ == '__main__':
    port = int(os.environ.get("MANUTENCAO_PORT") or os.environ.get("PORT") or "8508")
    print("=" * 60)
    print("  Sistema de Gestao de Manutencao Industrial")
    print(f"  Servidor iniciado em http://0.0.0.0:{port}")
    print(f"  Acesse: http://localhost:{port}")
    print("=" * 60)
    try:
        from waitress import serve
        serve(app, host='0.0.0.0', port=port)
    except ImportError:
        app.run(host='0.0.0.0', port=port, debug=False)
