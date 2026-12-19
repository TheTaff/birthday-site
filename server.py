"""Birthday site: standard-library Python 3.10+ and SQLite."""
import base64, csv, hmac, html, io, json, os, re, sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit
ROOT=Path(__file__).resolve().parent
DB=Path(os.environ.get('DB_PATH', ROOT/'guests.sqlite3'))
ADMIN=os.environ.get('ADMIN_PASSWORD','')
STATIC = {
    '/': ('index.html', 'text/html; charset=utf-8'),
    '/index.html': ('index.html', 'text/html; charset=utf-8'),
    '/assets/loft.jpg': ('assets/loft.jpg', 'image/jpeg'),
    '/assets/dynasty.mp3': ('assets/dynasty.mp3', 'audio/mpeg'),
    '/assets/playlist-cover.png': ('assets/playlist-cover.png', 'image/png'),
}
GUEST_COLUMNS = 'rowid AS id, token, first_name, last_name, status, arrival, updated'
STATUS_NAMES = {'yes': 'Буду', 'maybe': 'Пока не знаю', 'no': 'Не смогу'}
ADMIN_STYLE = '''
body{background:#100b1f;color:#f8f5ff;font:16px Arial;max-width:980px;margin:40px auto;padding:0 20px}
a{color:#d5a5ff}
table{border-collapse:collapse;width:100%;margin-top:24px}
td,th{padding:12px;text-align:left;border-bottom:1px solid #ffffff25}
div{overflow:auto}
.delete-button{font:inherit;color:#ffb5c3;background:transparent;border:1px solid #ffb5c366;
border-radius:8px;padding:8px 12px;min-height:44px;cursor:pointer}
.delete-button:hover{background:#ffb5c31a}
.delete-button:focus-visible{outline:2px solid #ffb5c3;outline-offset:3px}
.delete-actions{display:flex;flex-wrap:wrap;align-items:center;gap:14px}
'''


@contextmanager
def db():
    connection = sqlite3.connect(DB, timeout=10)
    connection.row_factory = sqlite3.Row
    try:
        with connection:
            yield connection
    finally:
        connection.close()


with db() as c:
    c.execute('CREATE TABLE IF NOT EXISTS guests (token TEXT PRIMARY KEY, first_name TEXT NOT NULL, last_name TEXT NOT NULL, status TEXT NOT NULL, arrival TEXT NOT NULL, updated TEXT NOT NULL)')
    c.execute('''
        CREATE TABLE IF NOT EXISTS track_requests (
            id INTEGER PRIMARY KEY,
            track TEXT NOT NULL,
            url TEXT NOT NULL,
            karaoke INTEGER NOT NULL CHECK (karaoke IN (0, 1)),
            created TEXT NOT NULL,
            UNIQUE (track, url, karaoke)
        )
    ''')


def save_track_request(data):
    track = data['track'].strip()
    url = data.get('url', '').strip()
    karaoke = data.get('karaoke', False)
    if not 1 <= len(track) <= 160 or any(ord(char) < 32 for char in track):
        raise ValueError('Invalid track')
    if not isinstance(karaoke, bool) or len(url) > 2048:
        raise ValueError('Invalid track request')
    if url:
        target = urlsplit(url)
        if (
            target.scheme not in ('http', 'https')
            or not target.hostname
            or any(ord(char) < 33 or char.isspace() for char in url)
        ):
            raise ValueError('Invalid track URL')
    created = datetime.now(timezone.utc).isoformat(timespec='seconds')
    with db() as connection:
        connection.execute(
            'INSERT INTO track_requests (track, url, karaoke, created) VALUES (?, ?, ?, ?) '
            'ON CONFLICT(track, url, karaoke) DO NOTHING',
            (track, url, karaoke, created),
        )


def guest_action_signature(guest, step):
    payload = json.dumps(['admin-delete-guest', step, list(guest)]).encode('utf-8')
    return hmac.new(ADMIN.encode('utf-8'), payload, 'sha256').hexdigest()


def guest_delete_form(guest, step, label):
    signature = guest_action_signature(guest, step)
    return f'''<form method="post" action="/admin/delete-guest">
<input type="hidden" name="guest_id" value="{guest['id']}">
<input type="hidden" name="step" value="{step}">
<input type="hidden" name="signature" value="{signature}">
<button type="submit" class="delete-button">{label}</button>
</form>'''


class SiteRequest:
    def __init__(self, path, headers, body):
        self.path = path
        self.headers = headers
        self.body = body

    def reply(self, code, body, ctype='text/plain; charset=utf-8', headers=None):
        if isinstance(body, str):
            body = body.encode('utf-8')
        response_headers = [
            ('Content-Type', ctype),
            ('Content-Length', str(len(body))),
            ('X-Content-Type-Options', 'nosniff'),
            ('Referrer-Policy', 'no-referrer'),
            ('Cache-Control', 'no-store'),
            ('X-Robots-Tag', 'noindex, nofollow'),
        ]
        response_headers.extend((headers or {}).items())
        return code, response_headers, body

    def dispatch(self, method):
        if method in ('GET', 'HEAD'):
            return self.get()
        if method == 'POST':
            return self.post()
        return self.reply(405, 'Method not allowed', headers={'Allow': 'GET, HEAD, POST'})

    def reply_audio(self, body, kind):
        headers = {'Accept-Ranges': 'bytes'}
        requested = re.fullmatch(r'bytes=([0-9]{0,20})-([0-9]{0,20})', self.headers.get('Range', '').strip())
        if not requested or not any(requested.groups()):
            return self.reply(200, body, kind, headers)

        first, last = requested.groups()
        size = len(body)
        if first:
            start = int(first)
            end = min(int(last), size - 1) if last else size - 1
        else:
            start = max(size - int(last), 0)
            end = size - 1
        if start > end:
            headers['Content-Range'] = f'bytes */{size}'
            return self.reply(416, b'', kind, headers)

        headers['Content-Range'] = f'bytes {start}-{end}/{size}'
        return self.reply(206, body[start:end + 1], kind, headers)

    def admin_error(self):
        if not ADMIN:
            return self.reply(503, 'Set ADMIN_PASSWORD before using admin.')
        expected='Basic '+base64.b64encode(('admin:'+ADMIN).encode()).decode()
        if not hmac.compare_digest(self.headers.get('Authorization','').encode(),expected.encode()):
            return self.reply(401, 'Admin login required.', headers={'WWW-Authenticate': 'Basic realm="Birthday admin"'})
        return None

    def admin_page(self, title, content, status=200):
        body = f'''<!doctype html>
<html lang="ru"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width"><title>{title}</title>
<style>{ADMIN_STYLE}</style></head>
<body>{content}</body></html>'''
        return self.reply(status, body, 'text/html; charset=utf-8', {'X-Frame-Options': 'DENY'})

    def get(self):
        path = self.path
        if path in STATIC:
            file, kind = STATIC[path]
            body = (ROOT / file).read_bytes()
            if kind == 'audio/mpeg':
                return self.reply_audio(body, kind)
            return self.reply(200, body, kind)
        if path in ('/admin','/admin/export.csv'):
            error = self.admin_error()
            if error is not None:
                return error
            with db() as c:
                rows = c.execute(
                    f'SELECT {GUEST_COLUMNS} FROM guests ORDER BY last_name, first_name'
                ).fetchall()
                if path == '/admin':
                    tracks = c.execute(
                        'SELECT track, url, karaoke, created FROM track_requests ORDER BY id DESC'
                    ).fetchall()
            if path.endswith('.csv'):
                s=io.StringIO(); w=csv.writer(s); w.writerow(['Имя','Фамилия','Статус','Прибытие','Обновлено UTC'])
                def safe(v): return "'"+v if v.startswith(('=','+','-','@','\t','\r','\n')) else v
                for r in rows: w.writerow([safe(r['first_name']),safe(r['last_name']),STATUS_NAMES[r['status']],r['arrival'],r['updated']])
                return self.reply(200,s.getvalue().encode('utf-8-sig'),'text/csv; charset=utf-8',{'Content-Disposition':'attachment; filename=guests.csv'})
            esc = html.escape
            counts = ' · '.join(
                f'{name}: {sum(row["status"] == key for row in rows)}' for key, name in STATUS_NAMES.items()
            )
            guest_rows = []
            for row in rows:
                fields = (row['last_name'], row['first_name'], STATUS_NAMES[row['status']],
                          row['arrival'] or '—', row['updated'])
                cells = ''.join(f'<td>{esc(value)}</td>' for value in fields)
                action = guest_delete_form(row, 'confirm', 'Удалить')
                guest_rows.append(f'<tr>{cells}<td>{action}</td></tr>')
            trs = ''.join(guest_rows)
            track_rows = []
            for track in tracks:
                link = (
                    f'<a href="{esc(track["url"])}" target="_blank" rel="noopener noreferrer">Открыть трек</a>'
                    if track['url'] else '—'
                )
                karaoke = 'Да' if track['karaoke'] else '—'
                track_rows.append(
                    f'<tr><td>{esc(track["track"])}</td><td>{link}</td>'
                    f'<td>{karaoke}</td><td>{esc(track["created"])}</td></tr>'
                )
            track_body = ''.join(track_rows) or '<tr><td colspan="4">Пока нет музыкальных заявок.</td></tr>'
            return self.admin_page('Список гостей', f'''<h1>Гостевой список</h1><p>{counts}</p>
<p><a href="/admin/export.csv">Скачать CSV</a> · <a href="/">Сайт</a></p>
<div><table><thead><tr><th>Фамилия</th><th>Имя</th><th>Статус</th><th>Прибытие</th><th>Обновлено (UTC)</th><th>Действие</th></tr></thead><tbody>{trs}</tbody></table></div>
<h2>Музыкальные заявки</h2>
<div><table><thead><tr><th>Трек</th><th>Ссылка</th><th>Караоке</th><th>Добавлено (UTC)</th></tr></thead><tbody>{track_body}</tbody></table></div>''')
        return self.reply(404, 'Not found')

    def delete_guest(self):
        error = self.admin_error()
        if error is not None:
            return error
        if self.headers.get('Content-Type', '').split(';', 1)[0].strip().lower() != 'application/x-www-form-urlencoded':
            return self.reply(415, 'Expected form data')
        try:
            size = int(self.headers.get('Content-Length', 0))
            if not 0 < size <= 512:
                raise ValueError('Invalid request length')
            fields = parse_qs(self.body.read(size).decode('ascii'), strict_parsing=True, max_num_fields=3)
            guest_id, = fields['guest_id']
            step, = fields['step']
            signature, = fields['signature']
            if (not re.fullmatch(r'[1-9][0-9]{0,18}', guest_id)
                    or int(guest_id) > 2**63 - 1
                    or step not in ('confirm', 'delete')
                    or not re.fullmatch(r'[0-9a-f]{64}', signature)):
                raise ValueError('Invalid delete form')
        except (ValueError, KeyError):
            return self.reply(400, 'Invalid delete form')

        try:
            with db() as connection:
                if step == 'delete':
                    connection.execute('BEGIN IMMEDIATE')
                guest = connection.execute(
                    f'SELECT {GUEST_COLUMNS} FROM guests WHERE rowid = ?', (int(guest_id),)
                ).fetchone()
                if guest is None or not hmac.compare_digest(signature, guest_action_signature(guest, step)):
                    return self.admin_page('Ответ изменился', '''<h1>Ответ изменился или уже удалён</h1>
<p>Открой список гостей заново и проверь нужный ответ.</p><p><a href="/admin">Вернуться к списку</a></p>''', 409)
                if step == 'delete':
                    connection.execute('DELETE FROM guests WHERE rowid = ?', (guest['id'],))
                    return self.reply(303, '', headers={'Location': '/admin'})
        except sqlite3.Error:
            return self.admin_page('Не удалось удалить ответ', '''<h1>Не удалось удалить ответ</h1>
<p>Попробуй ещё раз.</p><p><a href="/admin">Вернуться к списку</a></p>''', 503)

        name = html.escape(f"{guest['first_name']} {guest['last_name']}")
        arrival = {'unknown': 'Пока не знаю', '': 'Не указано'}.get(guest['arrival'], guest['arrival'])
        return self.admin_page('Удалить ответ?', f'''<h1>Удалить ответ?</h1>
<p><strong>{name}</strong></p><p>Статус · {STATUS_NAMES[guest['status']]}<br>
Прибытие · {html.escape(arrival)}</p>
<div class="delete-actions">{guest_delete_form(guest, 'delete', 'Подтвердить удаление')}
<a href="/admin">Отмена</a></div>''')

    def post(self):
        path = self.path
        if path == '/admin/delete-guest':
            return self.delete_guest()
        if path not in ('/api/rsvp', '/api/track-requests'): return self.reply(404,'Not found')
        if self.headers.get('Content-Type','').split(';')[0]!='application/json': return self.reply(415,'Expected JSON')
        try:
            n = int(self.headers.get('Content-Length', 0))
            max_size = 16384 if path == '/api/track-requests' else 4096
            if not 0 < n <= max_size:
                raise ValueError('Invalid request length')
            data = json.loads(self.body.read(n))
            if not isinstance(data, dict):
                raise ValueError('Expected JSON object')
            if path == '/api/track-requests':
                save_track_request(data)
                return self.reply(200, '{"ok":true}', 'application/json')
            token=data['token']; first=data['firstName'].strip(); last=data['lastName'].strip(); status=data['status']; arrival=data.get('arrival','')
            if not (2 <= len(first) <= 20 and 2 <= len(last) <= 20):
                raise ValueError('Name length must be between 2 and 20 characters')
            assert re.fullmatch(r'[a-fA-F0-9-]{32,36}',token) and status in ('yes','maybe','no')
            assert not any(ord(ch)<32 for ch in first+last)
            assert arrival in ('','unknown') or re.fullmatch(r'(?:[01][0-9]|2[0-3]):[0-5][0-9]',arrival)
            if status=='yes': assert arrival
            if status=='no': arrival=''
            with db() as c: c.execute('INSERT INTO guests VALUES (?,?,?,?,?,?) ON CONFLICT(token) DO UPDATE SET first_name=excluded.first_name,last_name=excluded.last_name,status=excluded.status,arrival=excluded.arrival,updated=excluded.updated',(token,first,last,status,arrival,datetime.now(timezone.utc).isoformat(timespec='seconds')))
            return self.reply(200, '{"ok":true}', 'application/json')
        except (ValueError, TypeError, KeyError, AttributeError, AssertionError):
            return self.reply(400, '{"ok":false}', 'application/json')
        except sqlite3.Error:
            return self.reply(503, '{"ok":false}', 'application/json')


class Handler(BaseHTTPRequestHandler):
    def respond(self):
        request = SiteRequest(urlsplit(self.path).path, self.headers, self.rfile)
        code, headers, body = request.dispatch(self.command)
        self.send_response(code)
        for name, value in headers:
            self.send_header(name, value)
        self.end_headers()
        if self.command != 'HEAD':
            self.wfile.write(body)

    do_GET = respond
    do_HEAD = respond
    do_POST = respond


def application(environ, start_response):
    """WSGI entry point for PythonAnywhere."""
    method = environ['REQUEST_METHOD']
    headers = {
        'Content-Type': environ.get('CONTENT_TYPE', ''),
        'Content-Length': environ.get('CONTENT_LENGTH') or '0',
        'Authorization': environ.get('HTTP_AUTHORIZATION', ''),
        'Range': environ.get('HTTP_RANGE', ''),
    }
    request = SiteRequest(environ.get('PATH_INFO', '/'), headers, environ['wsgi.input'])
    code, response_headers, body = request.dispatch(method)
    start_response(f'{code} {HTTPStatus(code).phrase}', response_headers)
    return [] if method == 'HEAD' else [body]


if __name__=='__main__':
    port=int(os.environ.get('PORT','8000')); print(f'Birthday site: http://localhost:{port}',flush=True); ThreadingHTTPServer(('0.0.0.0',port),Handler).serve_forever()
