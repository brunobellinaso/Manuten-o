"""Redireciona porta legada 8090 → 8508 para manter QR codes antigos funcionando."""
from http.server import HTTPServer, BaseHTTPRequestHandler

NEW_PORT = 8508
HOST     = '192.168.0.247'

class _Redir(BaseHTTPRequestHandler):
    def _redirect(self):
        dest = f'http://{HOST}:{NEW_PORT}{self.path}'
        self.send_response(301)
        self.send_header('Location', dest)
        self.send_header('Content-Length', '0')
        self.end_headers()

    do_GET  = _redirect
    do_POST = _redirect
    do_HEAD = _redirect

    def log_message(self, fmt, *args):
        pass  # silencia log

if __name__ == '__main__':
    s = HTTPServer(('0.0.0.0', 8090), _Redir)
    print(f'Redirect 8090 → {HOST}:{NEW_PORT} ativo')
    s.serve_forever()
