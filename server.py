"""Birthday site: standard-library Python 3.10+ and SQLite."""
import base64, csv, hmac, html, io, json, os, re, sqlite3, unicodedata
from collections import deque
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
TRACK_COLUMNS = 'id, track, url, karaoke, created'
SCORE_COLUMNS = 'id, first_name, last_name, score, achieved_at'
SCORE_QUERY = f'SELECT {SCORE_COLUMNS} FROM snake_scores ORDER BY score DESC, achieved_at, id'
SCORES_API = '/api/snake/scores'
MAX_SNAKE_MOVES = 60000
MAX_SNAKE_SCORE = 17 * 17 - 6
DELETE_GUEST = '/admin/delete-guest'
DELETE_TRACK = '/admin/delete-track'
DELETE_SCORE = '/admin/delete-score'
DELETE_ID_FIELDS = {DELETE_GUEST: 'guest_id', DELETE_TRACK: 'track_id', DELETE_SCORE: 'score_id'}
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
    c.execute(f'''
        CREATE TABLE IF NOT EXISTS snake_scores (
            id INTEGER PRIMARY KEY,
            first_key TEXT NOT NULL,
            last_key TEXT NOT NULL,
            first_name TEXT NOT NULL,
            last_name TEXT NOT NULL,
            score INTEGER NOT NULL CHECK (score BETWEEN 0 AND {MAX_SNAKE_SCORE}),
            achieved_at TEXT NOT NULL,
            UNIQUE (first_key, last_key)
        )
    ''')


def normalize_name(value):
    return ' '.join(unicodedata.normalize('NFC', value).split())


def snake_name(value):
    if not isinstance(value, str) or len(value) > 100:
        raise ValueError('Invalid player name')
    name = normalize_name(value)
    if not 2 <= len(name) <= 20 or not name[0].isalpha() or not name[-1].isalpha():
        raise ValueError('Invalid player name')
    if any(not char.isalpha() and char not in " -'’" for char in name):
        raise ValueError('Invalid player name')
    return name


def replay_snake(seed, moves, *, ended_early=False):
    """Verify all moves up to a collision, win, move limit or manual exit."""
    if not isinstance(ended_early, bool):
        raise ValueError('Invalid exit flag')
    if type(seed) is not int or not 0 <= seed < 2**32:
        raise ValueError('Invalid seed')
    if not isinstance(moves, str) or len(moves) > MAX_SNAKE_MOVES or not re.fullmatch(r'[0-3]+', moves):
        raise ValueError('Invalid moves')
    size = 17
    snake = deque([8 * size + x for x in (8, 7, 6, 5)] + [9 * size + 5, 10 * size + 5])
    occupied = set(snake)
    food = 8 * size + 12
    directions = ((1, 0), (0, 1), (-1, 0), (0, -1))
    direction = score = 0
    for step, move in enumerate(map(int, moves), 1):
        if abs(move - direction) == 2:
            raise ValueError('Reverse move')
        direction = move
        dx, dy = directions[direction]
        x = snake[0] % size + dx
        y = snake[0] // size + dy
        head = y * size + x
        if head != food:
            occupied.remove(snake.pop())
        if not (0 <= x < size and 0 <= y < size) or head in occupied:
            break
        snake.appendleft(head)
        occupied.add(head)
        if head == food:
            score += 1
            free = [cell for cell in range(size * size) if cell not in occupied]
            if not free:
                break
            # Same unsigned 32-bit generator and row-major order as in index.html.
            seed = (1664525 * seed + 1013904223) % 2**32
            food = free[seed * len(free) // 2**32]
    else:
        if len(moves) < MAX_SNAKE_MOVES:
            if ended_early and score > 0:
                return score
            raise ValueError('Unfinished game')
    if ended_early:
        raise ValueError('Game already finished')
    if step != len(moves):
        raise ValueError('Moves after game over')
    return score


def save_snake_score(data):
    first, last = snake_name(data['firstName']), snake_name(data['lastName'])
    first_key, last_key = first.casefold(), last.casefold()
    score = data['score']
    if type(score) is not int or not 0 <= score <= MAX_SNAKE_SCORE:
        raise ValueError('Invalid score')
    if replay_snake(data['seed'], data['moves'], ended_early=data.get('endedEarly', False)) != score:
        raise ValueError('Score does not match replay')
    token = data.get('token')
    if token is not None and not re.fullmatch(r'[a-fA-F0-9-]{32,36}', token):
        raise ValueError('Invalid guest token')

    with db() as connection:
        # Use the RSVP spelling only when the player selected the registered name.
        if token:
            guest = connection.execute(
                'SELECT first_name, last_name FROM guests WHERE token = ?', (token,)
            ).fetchone()
            if guest:
                guest_first, guest_last = map(normalize_name, guest)
                if (guest_first.casefold(), guest_last.casefold()) == (first_key, last_key):
                    first, last = guest_first, guest_last
        connection.execute('BEGIN IMMEDIATE')
        achieved_at = datetime.now(timezone.utc).isoformat(timespec='microseconds')
        connection.execute('''
            INSERT INTO snake_scores (first_key, last_key, first_name, last_name, score, achieved_at)
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(first_key, last_key) DO UPDATE SET
                score = excluded.score, achieved_at = excluded.achieved_at
            WHERE excluded.score > snake_scores.score
        ''', (first_key, last_key, first, last, score, achieved_at))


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
    # Keep confirmations distinct if an identical track is deleted and resubmitted.
    created = datetime.now(timezone.utc).isoformat(timespec='microseconds')
    with db() as connection:
        connection.execute(
            'INSERT INTO track_requests (track, url, karaoke, created) VALUES (?, ?, ?, ?) '
            'ON CONFLICT(track, url, karaoke) DO NOTHING',
            (track, url, karaoke, created),
        )


def delete_signature(path, row, step):
    action = path.replace('/admin/', 'admin-', 1)
    payload = json.dumps([action, step, list(row)]).encode('utf-8')
    return hmac.new(ADMIN.encode('utf-8'), payload, 'sha256').hexdigest()


def delete_form(path, row, step, label):
    signature = delete_signature(path, row, step)
    id_field = DELETE_ID_FIELDS[path]
    return f'''<form method="post" action="{path}">
<input type="hidden" name="{id_field}" value="{row['id']}">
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
        if path == SCORES_API:
            try:
                with db() as connection:
                    scores = [
                        dict(rank=rank, firstName=row['first_name'], lastName=row['last_name'],
                             score=row['score'])
                        for rank, row in enumerate(connection.execute(SCORE_QUERY), 1)
                    ]
            except sqlite3.Error:
                return self.reply(503, '{"ok":false}', 'application/json')
            return self.reply(200, json.dumps({'scores': scores}, ensure_ascii=False),
                              'application/json; charset=utf-8')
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
                        f'SELECT {TRACK_COLUMNS} FROM track_requests ORDER BY id DESC'
                    ).fetchall()
                    scores = c.execute(SCORE_QUERY).fetchall()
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
                action = delete_form(DELETE_GUEST, row, 'confirm', 'Удалить')
                guest_rows.append(f'<tr>{cells}<td>{action}</td></tr>')
            trs = ''.join(guest_rows)
            track_rows = []
            for track in tracks:
                link = (
                    f'<a href="{esc(track["url"])}" target="_blank" rel="noopener noreferrer">Открыть трек</a>'
                    if track['url'] else '—'
                )
                karaoke = 'Да' if track['karaoke'] else '—'
                created = re.sub(r'\.\d+(?=\+00:00$)', '', track['created'])
                action = delete_form(DELETE_TRACK, track, 'confirm', 'Удалить')
                track_rows.append(
                    f'<tr><td>{esc(track["track"])}</td><td>{link}</td>'
                    f'<td>{karaoke}</td><td>{esc(created)}</td><td>{action}</td></tr>'
                )
            track_body = ''.join(track_rows) or '<tr><td colspan="5">Пока нет музыкальных заявок.</td></tr>'
            score_rows = []
            for rank, row in enumerate(scores, 1):
                action = delete_form(DELETE_SCORE, row, 'confirm', 'Удалить')
                score_rows.append(
                    f'<tr><td>{rank}</td><td>{esc(row["first_name"])} {esc(row["last_name"])}</td>'
                    f'<td>{row["score"]}</td><td>{esc(row["achieved_at"])}</td><td>{action}</td></tr>'
                )
            score_body = ''.join(score_rows) or '<tr><td colspan="5">Пока нет рекордов.</td></tr>'
            return self.admin_page('Список гостей', f'''<h1>Гостевой список</h1><p>{counts}</p>
<p><a href="/admin/export.csv">Скачать CSV</a> · <a href="/">Сайт</a></p>
<div><table><thead><tr><th>Фамилия</th><th>Имя</th><th>Статус</th><th>Прибытие</th><th>Обновлено (UTC)</th><th>Действие</th></tr></thead><tbody>{trs}</tbody></table></div>
<h2>Музыкальные заявки</h2>
<div><table><thead><tr><th>Трек</th><th>Ссылка</th><th>Караоке</th><th>Добавлено (UTC)</th><th>Действие</th></tr></thead><tbody>{track_body}</tbody></table></div>
<h2>Рекорды NEON SNAKE</h2>
<div><table><thead><tr><th>Место</th><th>Игрок</th><th>Очки</th><th>Установлен (UTC)</th><th>Действие</th></tr></thead><tbody>{score_body}</tbody></table></div>''')
        return self.reply(404, 'Not found')

    def delete_record(self):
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
            record_id, = fields[DELETE_ID_FIELDS[self.path]]
            step, = fields['step']
            signature, = fields['signature']
            if (not re.fullmatch(r'[1-9][0-9]{0,18}', record_id)
                    or int(record_id) > 2**63 - 1
                    or step not in ('confirm', 'delete')
                    or not re.fullmatch(r'[0-9a-f]{64}', signature)):
                raise ValueError('Invalid delete form')
        except (ValueError, KeyError):
            return self.reply(400, 'Invalid delete form')

        table, columns, item, conflict = {
            DELETE_TRACK: ('track_requests', TRACK_COLUMNS, 'заявку', 'Заявка изменилась или уже удалена'),
            DELETE_SCORE: ('snake_scores', SCORE_COLUMNS, 'рекорд', 'Рекорд изменился или уже удалён'),
            DELETE_GUEST: ('guests', GUEST_COLUMNS, 'ответ', 'Ответ изменился или уже удалён'),
        }[self.path]
        try:
            with db() as connection:
                if step == 'delete':
                    connection.execute('BEGIN IMMEDIATE')
                row = connection.execute(
                    f'SELECT {columns} FROM {table} WHERE rowid = ?', (int(record_id),)
                ).fetchone()
                if row is None or not hmac.compare_digest(signature, delete_signature(self.path, row, step)):
                    return self.admin_page(conflict, f'''<h1>{conflict}</h1>
<p>Открой список заново и проверь {item}.</p><p><a href="/admin">Вернуться к списку</a></p>''', 409)
                if step == 'delete':
                    connection.execute(f'DELETE FROM {table} WHERE rowid = ?', (row['id'],))
                    return self.reply(303, '', headers={'Location': '/admin'})
        except sqlite3.Error:
            title = f'Не удалось удалить {item}'
            return self.admin_page(title, f'''<h1>{title}</h1>
<p>Попробуй ещё раз.</p><p><a href="/admin">Вернуться к списку</a></p>''', 503)

        if self.path == DELETE_TRACK:
            title = 'Удалить музыкальную заявку?'
            name = html.escape(row['track'])
            karaoke = 'Да' if row['karaoke'] else 'Нет'
            details = f'<p>Караоке · {karaoke}</p>'
            if row['url']:
                details += f'<p><a href="{html.escape(row["url"])}" target="_blank" rel="noopener noreferrer">Открыть трек</a></p>'
        elif self.path == DELETE_SCORE:
            title = 'Удалить рекорд NEON SNAKE?'
            name = html.escape(f"{row['first_name']} {row['last_name']}")
            details = f"<p>Очки · {row['score']}</p>"
        else:
            title = 'Удалить ответ?'
            name = html.escape(f"{row['first_name']} {row['last_name']}")
            arrival = {'unknown': 'Пока не знаю', '': 'Не указано'}.get(row['arrival'], row['arrival'])
            details = f"<p>Статус · {STATUS_NAMES[row['status']]}<br>Прибытие · {html.escape(arrival)}</p>"
        return self.admin_page(title, f'''<h1>{title}</h1>
<p><strong>{name}</strong></p>{details}
<div class="delete-actions">{delete_form(self.path, row, 'delete', 'Подтвердить удаление')}
<a href="/admin">Отмена</a></div>''')

    def post(self):
        path = self.path
        if path in DELETE_ID_FIELDS:
            return self.delete_record()
        if path not in ('/api/rsvp', '/api/track-requests', SCORES_API): return self.reply(404,'Not found')
        if self.headers.get('Content-Type','').split(';')[0]!='application/json': return self.reply(415,'Expected JSON')
        try:
            n = int(self.headers.get('Content-Length', 0))
            max_size = {SCORES_API: 65536, '/api/track-requests': 16384}.get(path, 4096)
            if not 0 < n <= max_size:
                raise ValueError('Invalid request length')
            data = json.loads(self.body.read(n))
            if not isinstance(data, dict):
                raise ValueError('Expected JSON object')
            if path == SCORES_API:
                save_snake_score(data)
                return self.reply(200, '{"ok":true}', 'application/json')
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
        except (ValueError, TypeError, KeyError, AttributeError, AssertionError, RecursionError):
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
