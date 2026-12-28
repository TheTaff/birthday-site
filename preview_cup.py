"""Local tournament preview. No wallet, no transfers, temporary database."""
import os
import secrets
import tempfile
import webbrowser
import sys
from pathlib import Path

if __name__ == '__main__':
    with tempfile.TemporaryDirectory() as tmp:
        os.environ['DB_PATH'] = str(Path(tmp) / 'preview.sqlite')
        os.environ['ADMIN_PASSWORD'] = secrets.token_urlsafe(24)
        os.environ.pop('YOOMONEY_SECRET', None)
        os.environ.pop('YOOMONEY_WALLET', None)
        import server
        server.CUP_DEMO = server.CUP_ENABLED = True
        port = int(os.getenv('CUP_PREVIEW_PORT','8765'))
        with server.ThreadingHTTPServer(('127.0.0.1', port), server.Handler) as http:
            url = f'http://127.0.0.1:{port}/?cup=1'
            print(url, flush=True)
            if '--no-browser' not in sys.argv:
                webbrowser.open(url)
            http.serve_forever()
