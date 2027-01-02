"""Birthday site: standard-library Python 3.10+ and SQLite."""
import base64, csv, hmac, html, io, json, os, re, sqlite3, unicodedata
import hashlib, secrets, tempfile, time, zlib
from math import ceil
from collections import deque
from contextlib import closing, contextmanager
from datetime import datetime, timezone, timedelta
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.request import Request, urlopen
from urllib.parse import parse_qs, urlsplit, urlencode, quote, unquote
from wsgiref.util import FileWrapper
ROOT=Path(__file__).resolve().parent
DB=Path(os.environ.get('DB_PATH', ROOT/'guests.sqlite3'))
ADMIN=os.environ.get('ADMIN_PASSWORD','')
ADMIN_FAILURE_LIMIT = 3
ADMIN_WINDOW = 15 * 60
STATIC = {
    '/': ('index.html', 'text/html; charset=utf-8'),
    '/index.html': ('index.html', 'text/html; charset=utf-8'),
    '/assets/loft.jpg': ('assets/loft.jpg', 'image/jpeg'),
    '/assets/snowman.webp': ('assets/snowman.webp', 'image/webp'),
    '/assets/dynasty.mp3': ('assets/dynasty.mp3', 'audio/mpeg'),
    '/assets/playlist-cover.png': ('assets/playlist-cover.png', 'image/png'),
}
for mp3 in (ROOT / 'assets').glob('[0-9]*_*.mp3'):
    if mp3.is_file() and not mp3.is_symlink():
        STATIC['/assets/' + mp3.name] = ('assets/' + mp3.name, 'audio/mpeg')

GUEST_COLUMNS = 'rowid AS id, token, first_name, last_name, status, arrival, updated'
TRACK_COLUMNS = 'id, track, url, karaoke, created'
SCORE_COLUMNS = 'id, first_name, last_name, score, achieved_at'
SCORE_QUERY = f'SELECT {SCORE_COLUMNS} FROM snake_scores ORDER BY score DESC, achieved_at, id'
SCORES_API = '/api/snake/scores'
START_API = '/api/snake/start'
FOOD_API = '/api/snake/food'
RUN_TTL = 24 * 3600
FOOD_BATCH = 4
SNAKE_AUDIT_VERSION = 1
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
.cup{margin:36px 0;padding:20px;border:1px solid #b894ff47;border-radius:20px;background:linear-gradient(130deg,#231637,#151023);font-variant-numeric:tabular-nums}
.cup h2{margin:0}.cup small,.cup p{color:#c7badc;line-height:1.5}
.cup dl{display:grid;grid-template-columns:repeat(4,1fr);gap:8px}
.cup dl div{background:#100b1f99;border-radius:12px;padding:14px;overflow-wrap:anywhere}
.cup dt{color:#c7badc;font-size:14px}.cup dd{margin:8px 0 0;font-size:20px;font-weight:bold}
.cup dd,.cup summary{color:#dbbdff}.cup summary{cursor:pointer;font-weight:bold;padding:14px 0}
.cup details{border-top:1px solid #ffffff24}.cup .alert{color:#ffb5c3}
.cup table{margin:0;font-size:14px;white-space:nowrap}.cup th{color:#cab5eb;background:#241937;position:sticky;top:0}
.cup .scroll{max-height:420px}.cup td,.cup th{padding:10px}
.cup td:first-child{font-weight:bold}.cup code{display:block;color:#bdaed1;white-space:normal;overflow-wrap:anywhere;min-width:145px;max-width:210px}
@media(max-width:720px){.cup dl{grid-template-columns:repeat(2,1fr)}.cup{padding:12px;margin-inline:-8px}.cup dd{font-size:17px}.cup dl div{padding:10px}}
.delete-actions{display:flex;flex-wrap:wrap;align-items:center;gap:14px}
.run,.line{display:flex;align-items:center;justify-content:space-between;gap:8px;flex-wrap:wrap}
.run{border-top:1px solid #ffffff24;margin:14px 0;padding-top:14px;line-height:1.55}
.run h3{margin:4px 0;overflow-wrap:anywhere}
.watch,.replay button,.replay select{font:inherit;border:1px solid #bb8bff75;background:#32214e;
color:#f6eeff;padding:8px 10px;border-radius:9px;cursor:pointer;min-height:40px;box-sizing:border-box}
.watch{text-decoration:none;display:inline-block}
.watch:hover,.replay button:hover{background:#52307c}
.manage h2{overflow-wrap:anywhere}.manage form{display:flex;align-items:end;gap:10px;flex-wrap:wrap}
.manage label{display:grid;gap:6px;max-width:100%;color:#dbbdff;min-width:0}
.manage input{font:inherit;background:#100b1f;border:1px solid #bb8bff75;border-radius:9px;color:white;
padding:10px;min-height:44px;min-width:0;max-width:100%;box-sizing:border-box}
.manage input[type=number]{width:88px}.manage button{min-height:44px}
.manage details{margin-top:14px}.manage details[open]{padding-bottom:10px}
.manage tr:target{background:#463065}
.manage .reason{width:100%;margin:6px 0}.journal article{border-top:1px solid #ffffff24;
padding:18px 0;overflow-wrap:anywhere;line-height:1.45}
.journal h3,.journal p{margin:6px 0}.journal .why{color:#f8f5ff}
.journal .line>*{min-width:0}.journal article form{margin-top:10px}
.journal .next{display:flex;flex-wrap:wrap;gap:14px;align-items:center}
@media(max-width:850px){
  .manage .scroll{max-height:none}.manage table,.manage tbody{display:block}
  .manage thead{display:none}.manage tr{display:grid;grid-template-columns:1fr auto;align-items:center;
    background:#100b1f99;border-radius:12px;padding:12px;gap:12px 6px;margin:10px 0}
  .manage td{white-space:normal;padding:0;border:0}.manage td:nth-child(2n){text-align:right}
  .manage td:first-child:before{content:'№ '}.manage td:nth-child(2):after{content:' МСК'}
  .manage td:nth-child(3):before{content:'Счёт · '}.manage td form{justify-content:end}
  .manage td a{display:inline-flex;align-items:center;min-height:44px}
}
.replay button:disabled{opacity:.45;cursor:default}
.watch-grid{display:grid;grid-template-columns:1.25fr 1fr;gap:24px;align-items:start}
.watch-grid>*{min-width:0}
.replay h2{overflow-wrap:anywhere}
.replay h3{margin:18px 0 8px}
.replay p,.replay ul{margin:8px 0;line-height:1.45}
.cup nav{line-height:2}
.risk{display:inline-block;padding:3px 8px;border-radius:8px;font-size:15px;
background:#bb8bff21;color:#dbbdff;white-space:nowrap;vertical-align:middle}
.risk.medium{background:#ffca681c;color:#ffda8b}.risk.high{background:#ff709b26;color:#ffb5c3}
.audit{background:linear-gradient(145deg,#241839,#110c20);border:1px solid #bb8bff45;
border-radius:16px;padding:14px;min-width:0;overflow-wrap:anywhere;line-height:1.4}
.audit header,.audit section{display:flex;align-items:center;justify-content:space-between;gap:6px;flex-wrap:wrap}
.audit header{font-size:17px;font-weight:bold}.audit header .risk{font-size:20px}
.audit meter{display:block;width:100%;height:12px;margin:6px 0 10px;appearance:none;background:#ffffff12;border:0;border-radius:6px}
.audit meter::-webkit-meter-bar{background:transparent;border:0}
.audit meter::-webkit-meter-optimum-value{background:linear-gradient(90deg,#af8bff,#ff92cc);border-radius:6px}
.audit meter::-moz-meter-bar{background:linear-gradient(90deg,#af8bff,#ff92cc);border-radius:6px}
.audit section{padding:10px 0;border-top:1px solid #ffffff14;font-size:14px}
.audit section small{flex:1 0 100%;font-size:13px}.audit .risk{font-size:12px}
.audit .clear{color:#93e8cb;background:#68ddb518}.audit .unknown{background:#ffffff08;color:#c2b9d1}
.audit footer{font-size:12px;color:#c7badc;margin-top:8px}.queue .audit{max-width:540px}
.audit .signals{margin-top:12px;border:1px solid #bb8bff45;border-radius:12px;
padding:10px 12px;background:#0d091966;font-size:13px;color:#d4cae5}
.signals summary{font-weight:bold;font-size:15px;color:#dbbdff;cursor:pointer;padding:4px 0}
.signals summary .risk{margin:4px 0}.signals b{color:#f8f5ff}
.timing{font-variant-numeric:tabular-nums}
.timing small{display:block;color:#bfaed8;margin-top:4px}
.timing .short{color:#ffda8b;background:#ffca680d}
.timing .delay{color:#b6caff;background:#8eb2ff0d}
.timing button{min-height:44px}
.queue .run>div:first-child{flex:1 1 420px;min-width:0}.queue .run p{margin:6px 0}
.queue-links{display:flex;align-items:center;gap:14px;flex-wrap:wrap}
.backups .run strong,.backups .run small{display:block}
.backups .watch{min-height:44px}.backups form{margin:0}
.backups .line{overflow:visible}.backups h2{overflow-wrap:anywhere}
.backups .recent{color:#b4f1d4}
.podium-admin{padding:18px 0;border-block:1px solid #ffffff24;margin:14px 0}
.podium-admin h3,.podium-admin h4{margin:0}.podium-admin p{margin:8px 0 14px}
.podium-admin form{margin:0}.podium-admin button{min-height:44px}
.podium-admin .hold{color:#ffdc95}.podium-admin .publish{background:#dbbdff;color:#241033;font-weight:bold}
.finalists{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,235px),1fr));gap:12px;margin-top:16px}
.finalists article{display:flex;flex-direction:column;min-width:0;background:#100b1f99;border:1px solid #c8d8ff45;
border-radius:14px;padding:14px;line-height:1.45;overflow-wrap:anywhere;--metal:#dce7ff}
.finalists article:first-child{--metal:#ffdc95;border-color:#ffc76275;background:linear-gradient(145deg,#ffa62b18,#100b1f99)}
.finalists article:nth-child(3){--metal:#ffba94;border-color:#ff99664a}
.finalists article b{color:var(--metal)}.finalists h4{font-size:18px;margin:6px 0}
.finalists .queue-links{margin-top:auto;padding-top:12px}.finalists p{font-size:14px;margin-bottom:0}
.player{font-size:15px}
.player .line{margin:8px 0}
#board{display:block;width:min(100%,max(280px,100vh - 315px));margin:auto;border:1px solid #af78ff99;border-radius:14px;box-sizing:border-box;
background:linear-gradient(#b382ff22 1px,transparent 1px),linear-gradient(90deg,#b382ff22 1px,transparent 1px),#0b0716;
background-size:calc(100% / 17) calc(100% / 17)}
#seek{width:100%;margin:0;accent-color:#c692ff;cursor:pointer;min-height:24px}
#play{flex:1;background:#c895ff;color:#160928;font-weight:bold}
.cup.replay{margin-top:16px}
.replay .watch-grid,.replay .player{overflow:visible}
@media(min-width:741px) and (min-height:600px){.player{position:sticky;top:10px}}
@media(max-width:740px){.watch-grid{grid-template-columns:1fr;gap:8px}.player{font-size:14px}}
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
    c.execute('CREATE TABLE IF NOT EXISTS admin_failures (client TEXT NOT NULL, failed REAL NOT NULL)')
    c.execute('CREATE INDEX IF NOT EXISTS admin_failures_time ON admin_failures(failed)')
    c.execute('CREATE INDEX IF NOT EXISTS admin_failures_client ON admin_failures(client)')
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


    c.execute('''
        CREATE TABLE IF NOT EXISTS snake_runs (
            id TEXT PRIMARY KEY, first_key TEXT NOT NULL, last_key TEXT NOT NULL,
            started REAL NOT NULL, food TEXT NOT NULL, prefix TEXT NOT NULL DEFAULT '',
            receipt BLOB
        )
    ''')
    c.execute('CREATE INDEX IF NOT EXISTS snake_runs_started ON snake_runs(started)')


    c.executescript('''
        CREATE TABLE IF NOT EXISTS cup_entries (
            key_hash TEXT PRIMARY KEY, label TEXT UNIQUE, first TEXT, last TEXT,
            created REAL, paid INTEGER, operation TEXT UNIQUE, score INTEGER, achieved REAL);
        CREATE TABLE IF NOT EXISTS cup_payments (
            op TEXT PRIMARY KEY, label TEXT, gross INTEGER, net INTEGER, accepted INTEGER);
        CREATE TABLE IF NOT EXISTS cup_payment_details (
            op TEXT PRIMARY KEY, recorded REAL NOT NULL, method TEXT NOT NULL, reason TEXT);
        CREATE TABLE IF NOT EXISTS cup_orders (
            label TEXT PRIMARY KEY, entry TEXT NOT NULL, qty INTEGER NOT NULL CHECK(qty BETWEEN 1 AND 100),
            method TEXT NOT NULL, created REAL NOT NULL, provider_id TEXT UNIQUE, op TEXT UNIQUE);
        CREATE INDEX IF NOT EXISTS cup_orders_entry ON cup_orders(entry);
        CREATE TABLE IF NOT EXISTS cup_cash_access (
            entry TEXT PRIMARY KEY, requested REAL NOT NULL,
            status TEXT NOT NULL CHECK(status IN ('pending','approved','denied')));
        CREATE INDEX IF NOT EXISTS cup_cash_requested ON cup_cash_access(requested);
        CREATE TABLE IF NOT EXISTS cup_cash (
            label TEXT PRIMARY KEY REFERENCES cup_orders(label),
            amount INTEGER NOT NULL CHECK(amount > 0),
            settled INTEGER NOT NULL DEFAULT 0 CHECK(settled IN (0,1)));
        CREATE VIEW IF NOT EXISTS cup_funding AS
            SELECT e.key_hash, coalesce(e.paid,0) online,
                   coalesce(sum(d.amount),0) cash,
                   coalesce(sum(d.amount*d.settled),0) settled
            FROM cup_entries e
            LEFT JOIN cup_orders o ON o.entry=e.key_hash AND o.method='cash'
            LEFT JOIN cup_cash d ON d.label=o.label
            GROUP BY e.key_hash;
        CREATE TABLE IF NOT EXISTS cup_rounds (run_id TEXT PRIMARY KEY, entry TEXT NOT NULL);
        CREATE INDEX IF NOT EXISTS cup_rounds_entry ON cup_rounds(entry);
        CREATE TABLE IF NOT EXISTS snake_review (
            run_id TEXT PRIMARY KEY, checked REAL NOT NULL, expires REAL NOT NULL,
            finished INTEGER NOT NULL, score INTEGER NOT NULL, steps INTEGER NOT NULL,
            turns INTEGER NOT NULL, direct INTEGER NOT NULL,
            controls TEXT, flags TEXT NOT NULL, record_at TEXT
        );
        CREATE INDEX IF NOT EXISTS snake_review_expiry ON snake_review(expires);
        CREATE INDEX IF NOT EXISTS snake_review_record ON snake_review(record_at);
        CREATE TABLE IF NOT EXISTS snake_replays (
            id INTEGER PRIMARY KEY AUTOINCREMENT, run_id TEXT NOT NULL UNIQUE,
            moves BLOB NOT NULL, apples TEXT NOT NULL, outcome TEXT NOT NULL,
            analysis TEXT NOT NULL, timeline TEXT NOT NULL
        );
        CREATE TRIGGER IF NOT EXISTS expire_snake_replay AFTER DELETE ON snake_review
        BEGIN
            DELETE FROM snake_replays WHERE run_id=OLD.run_id;
        END;
        CREATE TABLE IF NOT EXISTS cup_controls (
            entry TEXT PRIMARY KEY, blocked INTEGER NOT NULL DEFAULT 0,
            excluded INTEGER NOT NULL DEFAULT 0, adjustment INTEGER NOT NULL DEFAULT 0,
            revision INTEGER NOT NULL DEFAULT 0
        );
        CREATE TABLE IF NOT EXISTS cup_results (
            id INTEGER PRIMARY KEY AUTOINCREMENT, entry TEXT NOT NULL, run_id TEXT UNIQUE,
            started REAL, score INTEGER, achieved REAL, voided INTEGER NOT NULL DEFAULT 0
        );
        CREATE INDEX IF NOT EXISTS cup_results_entry ON cup_results(entry,score DESC,achieved);
        CREATE TABLE IF NOT EXISTS cup_admin_log (
            id INTEGER PRIMARY KEY AUTOINCREMENT, entry TEXT NOT NULL, player_name TEXT NOT NULL,
            created REAL NOT NULL, actor TEXT NOT NULL, action TEXT NOT NULL, category TEXT NOT NULL,
            description TEXT NOT NULL, reason TEXT NOT NULL, inverse TEXT,
            undo_of INTEGER UNIQUE REFERENCES cup_admin_log(id)
        );
        CREATE INDEX IF NOT EXISTS cup_log_player ON cup_admin_log(entry,id);
        CREATE INDEX IF NOT EXISTS cup_log_category ON cup_admin_log(entry,category,id);
        CREATE TABLE IF NOT EXISTS cup_publication (
            id INTEGER PRIMARY KEY, deadline REAL NOT NULL, changed REAL NOT NULL,
            action TEXT NOT NULL CHECK(action IN ('pause','resume','publish'))
        );
    ''')
    # Keep lightweight results when detailed replays expire. Legacy installations
    # may have only a personal best, without enough information to identify a run.
    c.execute('BEGIN IMMEDIATE')
    c.execute('''INSERT INTO cup_results(entry,run_id,started,score,achieved)
        SELECT cr.entry,cr.run_id,r.started,
               CASE WHEN a.finished=1 THEN a.score END, CASE WHEN a.finished=1 THEN a.checked END
        FROM cup_rounds cr LEFT JOIN snake_runs r ON r.id=cr.run_id
        LEFT JOIN snake_review a ON a.run_id=cr.run_id
        WHERE NOT EXISTS (SELECT 1 FROM cup_results x WHERE x.run_id=cr.run_id)
        ORDER BY cr.rowid''')
    c.execute('''INSERT INTO cup_results(entry,score,achieved)
        SELECT e.key_hash,e.score,e.achieved FROM cup_entries e
        WHERE e.score IS NOT NULL AND NOT EXISTS (
            SELECT 1 FROM cup_results x WHERE x.entry=e.key_hash
              AND x.score=e.score AND x.achieved IS e.achieved)''')


CUP_DEMO = False
CUP_API = '/api/snake/cup'
CUP_END = datetime.fromisoformat('2027-01-05T18:00:00+03:00').timestamp()
WALLET = os.getenv('YOOMONEY_WALLET', '')
SECRET = os.getenv('YOOMONEY_SECRET', '')
CARD_ENABLED = bool(re.fullmatch(r'4100[0-9]{7,16}', WALLET) and SECRET)


SHOP = os.getenv('YOOKASSA_SHOP_ID', '')
SHOP_KEY = os.getenv('YOOKASSA_SECRET_KEY', '')
SBP_ENABLED = bool(SHOP and SHOP_KEY)
CUP_ENABLED = os.getenv('SNAKE_CUP') == '1' and (CARD_ENABLED or SBP_ENABLED)
PRICE = 1500
CARD_FEE_PERCENT = 3


def checkout_total(qty, method):
    """Whole order in kopecks, rounded up once to cover the card fee."""
    base = PRICE * qty
    if method not in ('card', 'demo'):
        return base
    retained = 100 - CARD_FEE_PERCENT
    return (base * 100 + retained - 1) // retained


def kassa(path, payload=None, key=None):
    headers = {'Authorization': 'Basic ' + base64.b64encode(f'{SHOP}:{SHOP_KEY}'.encode()).decode()}
    body = None
    if payload is not None:
        headers.update({'Content-Type':'application/json','Idempotence-Key':key})
        body = json.dumps(payload).encode()
    req = Request('https://api.yookassa.ru/v3/payments' + path, body, headers)
    with urlopen(req, timeout=5) as response:
        return json.load(response)


def cents(value):
    if not re.fullmatch(r'[0-9]{1,6}(?:[.][0-9]{1,2})?',value):
        raise ValueError()
    whole, _, part = value.partition('.')
    return int(whole)*100 + int(part.ljust(2,'0'))


def credit(c, op, label, gross, net, method):
    if c.execute('SELECT 1 FROM cup_payments WHERE op=?',(op,)).fetchone():
        return
    order = c.execute('SELECT * FROM cup_orders WHERE label=?', (label,)).fetchone()
    recorded = time.time()
    reason = None
    if not order:
        reason = 'Заказ не найден'
    elif order['method'] != method:
        reason = 'Другой способ оплаты'
    elif order['op'] is not None:
        reason = 'Заказ уже оплачен'
    elif gross != checkout_total(order['qty'], method):
        reason = 'Сумма не совпадает с заказом'
    elif not 0 < net <= gross or (method == 'card' and net < PRICE * order['qty']):
        reason = 'Проверь сумму зачисления'
    elif recorded >= CUP_END:
        reason = 'После окончания турнира'
    else:
        updated = c.execute('''UPDATE cup_entries SET paid=coalesce(paid,0)+?,operation=?
                               WHERE key_hash=?''', (net, op, order['entry']))
        if updated.rowcount == 1:
            c.execute('UPDATE cup_orders SET op=? WHERE label=?', (op, label))
        else:
            reason = 'Профиль не найден'
    c.execute('INSERT INTO cup_payments VALUES(?,?,?,?,?)', (op, label, gross, net, reason is None))
    c.execute('INSERT INTO cup_payment_details VALUES(?,?,?,?)', (op, recorded, method, reason))


def confirm_sbp(pid):
    if not SBP_ENABLED or not re.fullmatch('[a-zA-Z0-9-]{10,64}',pid):
        raise ValueError()
    with db() as c:
        order = c.execute("SELECT * FROM cup_orders WHERE provider_id=? AND method='sbp'",(pid,)).fetchone()
    if not order or order['op']:
        return
    # Never trust a browser redirect or webhook body as proof of payment.
    pay = kassa('/'+pid)
    if pay['status'] != 'succeeded':
        return
    if (pay['id'] != pid or pay['paid'] is not True or pay['test'] is not False
            or pay['payment_method']['type'] != 'sbp' or pay['metadata']['order'] != order['label']
            or pay['amount']['currency'] != 'RUB' or pay['income_amount']['currency'] != 'RUB'
            or cents(pay.get('refunded_amount',{}).get('value','0'))):
        raise ValueError()
    with db() as c:
        c.execute('BEGIN IMMEDIATE')
        credit(c,'sbp:'+pid,order['label'],cents(pay['amount']['value']),cents(pay['income_amount']['value']),'sbp')


def player_controls(c, digest):
    row = c.execute('SELECT blocked,excluded,adjustment,revision FROM cup_controls WHERE entry=?',
                    (digest,)).fetchone()
    return dict(row) if row else dict(blocked=0, excluded=0, adjustment=0, revision=0)


def balance(c, digest, controls=None):
    if controls is None:
        controls = player_controls(c, digest)
    bought = c.execute('SELECT coalesce(sum(qty),0) FROM cup_orders WHERE entry=? AND op IS NOT NULL',
                       (digest,)).fetchone()[0]
    spent = c.execute('SELECT count(*) FROM cup_rounds WHERE entry=?',(digest,)).fetchone()[0]
    return max(0,bought+controls['adjustment']-spent),spent


def recalculate_best(c, entry):
    c.execute('''UPDATE cup_entries SET (score,achieved)=(
        SELECT score,achieved FROM cup_results
        WHERE entry=? AND score IS NOT NULL AND voided=0
        ORDER BY score DESC,achieved,id LIMIT 1
    ) WHERE key_hash=?''', (entry,entry))


CUP_STANDINGS = '''SELECT e.rowid AS id,e.key_hash,e.first,e.last,e.score,e.achieved
    FROM cup_entries e LEFT JOIN cup_controls m ON m.entry=e.key_hash
    WHERE e.score IS NOT NULL AND coalesce(m.excluded,0)=0
    ORDER BY e.score DESC,e.achieved,e.rowid'''


def publication_state(c):
    row = c.execute('''SELECT id,action FROM cup_publication WHERE deadline=?
                       ORDER BY id DESC LIMIT 1''', (CUP_END,)).fetchone()
    return (row['id'], row['action']=='pause') if row else (0, False)


def published_winner(c):
    if time.time() < CUP_END or publication_state(c)[1]:
        return None
    leader = c.execute(CUP_STANDINGS + ' LIMIT 1').fetchone()
    return leader['key_hash'] if leader else None


def cash_access(c, entry):
    row = c.execute('SELECT status FROM cup_cash_access WHERE entry=?', (entry,)).fetchone()
    return row['status'] if row else None


def cash_order(c, order, data):
    # Confirm the cumulative amount under the same lock as the attempt credit.
    # A duplicate order is a no-op, a stale confirmation from another tab fails.
    if cash_access(c, order['entry']) != 'approved':
        raise ValueError()
    if order['op'] is not None:
        return
    amount = PRICE * order['qty']
    existing = c.execute('SELECT cash FROM cup_funding WHERE key_hash=?',
                         (order['entry'],)).fetchone()['cash']
    confirmed = data.get('confirmCash')
    if type(confirmed) is not int or confirmed != existing + amount:
        raise ValueError()
    label = order['label']
    c.execute('INSERT INTO cup_cash(label,amount) VALUES(?,?)', (label, amount))
    # balance() counts fulfilled orders. Never insert an IOU as a provider payment.
    c.execute('UPDATE cup_orders SET op=? WHERE label=?', ('cash:'+label, label))


def rename_cup_player(digest, data):
    if set(data) != {'key','rename','firstName','lastName','previousFirst','previousLast'} or data['rename'] is not True:
        raise ValueError()
    with db() as c:
        c.execute('BEGIN IMMEDIATE')
        now = time.time()
        row = c.execute('SELECT key_hash,first,last FROM cup_entries WHERE key_hash=?', (digest,)).fetchone()
        if not row or now >= CUP_END or player_controls(c, digest)['blocked']:
            raise ValueError()
        if (row['first'], row['last']) != (data['previousFirst'], data['previousLast']):
            raise ValueError()
        changes = c.execute("""SELECT count(*) FROM cup_admin_log
            WHERE entry=? AND category='name' AND actor='player' AND created>?""", (digest,now-60)).fetchone()[0]
        if changes >= 3:
            raise StartLimit()
        fields = dict(action='rename', first=data['firstName'], last=data['lastName'])
        change, query, args, inverse, _ = player_change(c, row, fields)
        c.execute(query, args)
        c.execute('''INSERT INTO cup_admin_log
            (entry,player_name,created,actor,action,category,description,reason,inverse)
            VALUES(?,?,?,'player','rename','name',?,?,?)''',
            (digest, f"{row['first']} {row['last']}", now, change,
             'Игрок самостоятельно исправил имя в профиле.',json.dumps(inverse)))


def cup_status(data):
    key = data.get('key', '')
    if not re.fullmatch('[a-f0-9]{64}', key):
        raise ValueError()
    digest = hashlib.sha256(key.encode()).hexdigest()
    methods = ['demo'] if CUP_DEMO else (['sbp'] if SBP_ENABLED else []) + (['card'] if CARD_ENABLED else [])
    if not CUP_DEMO:
        methods.append('cash')
    result = dict(demo=CUP_DEMO, methods=methods, unitPrice=PRICE, cardFee=CARD_FEE_PERCENT)
    if 'rename' in data:
        rename_cup_player(digest, data)
    elif data.get('requestCash'):
        if CUP_DEMO or data.get('join') or data['requestCash'] is not True:
            raise ValueError()
        first, last = snake_name(data['firstName']), snake_name(data['lastName'])
        with db() as c:
            c.execute('BEGIN IMMEDIATE')
            now = time.time()
            if now >= CUP_END - 600 or player_controls(c, digest)['blocked']:
                raise ValueError()
            if not cash_access(c, digest):
                if c.execute('SELECT count(*) FROM cup_cash_access WHERE requested>?',(now-60,)).fetchone()[0] >= 100:
                    raise StartLimit()
                c.execute('''INSERT INTO cup_entries(key_hash,label,first,last,created)
                             VALUES(?,?,?,?,?) ON CONFLICT(key_hash) DO NOTHING''',
                          (digest,'request_'+digest[:32],first,last,now))
                c.execute("INSERT INTO cup_cash_access VALUES(?,?,'pending')", (digest, now))
    elif data.get('join'):
        first, last = snake_name(data['firstName']), snake_name(data['lastName'])
        qty, method, nonce = data['qty'], data['method'], data['order']
        if type(qty)!=int or not 1<=qty<=100 or method not in methods or not re.fullmatch('[a-f0-9]{32}',nonce):
            raise ValueError()
        label = 'cup_'+hashlib.sha256((digest+nonce).encode()).hexdigest()[:32]
        with db() as c:
            c.execute('BEGIN IMMEDIATE')
            now = time.time()
            if now >= CUP_END - 600 or player_controls(c, digest)['blocked']:
                raise ValueError()
            if c.execute("SELECT count(*) FROM cup_orders WHERE created>?", (now-60,)).fetchone()[0] >= 100:
                raise StartLimit()
            c.execute('''INSERT INTO cup_entries (key_hash,label,first,last,created)
                         VALUES(?,?,?,?,?) ON CONFLICT(key_hash) DO NOTHING''',(digest,label,first,last,now))
            c.execute('''INSERT OR IGNORE INTO cup_orders(label,entry,qty,method,created)
                         VALUES(?,?,?,?,?)''',(label,digest,qty,method,now))
            order = c.execute('SELECT * FROM cup_orders WHERE label=?',(label,)).fetchone()
            if order['qty']!=qty or order['method']!=method or order['entry']!=digest:
                raise ValueError()
            if method == 'cash':
                cash_order(c, order, data)
            elif CUP_DEMO:
                credit(c,'demo:'+label,label,checkout_total(qty,method),qty*PRICE,'demo')
        if not order['op'] and method=='card':
            gross = checkout_total(qty, method)
            result.update(receiver=WALLET,label=label,amount=f'{gross//100}.{gross%100:02d}')
        if not order['op'] and method=='sbp':
            pay = kassa('',dict(amount=dict(value=f'{qty*15}.00',currency='RUB'),capture=True,
                payment_method_data=dict(type='sbp'),metadata=dict(order=label),
                description=f'NEON SNAKE · попыток: {qty}',
                confirmation=dict(type='redirect',return_url='https://thetaf.pythonanywhere.com/?cup=1')),label)
            redirect = pay['confirmation']['confirmation_url']
            if urlsplit(redirect).scheme!='https':
                raise ValueError()
            with db() as c:
                c.execute('UPDATE cup_orders SET provider_id=? WHERE label=? AND provider_id IS NULL',(pay['id'],label))
            result.update(redirect=redirect)
    elif SBP_ENABLED and data.get('check'):
        with db() as c:
            pending = c.execute("""SELECT provider_id FROM cup_orders WHERE entry=? AND op IS NULL
                AND provider_id IS NOT NULL ORDER BY created DESC LIMIT 1""",(digest,)).fetchone()
        if pending:
            confirm_sbp(pending[0])
    with db() as c:
        c.execute('BEGIN')
        now = time.time()
        closed = now >= CUP_END
        pending_review = closed and publication_state(c)[1]
        row = c.execute('SELECT rowid AS id,* FROM cup_entries WHERE key_hash=?',(digest,)).fetchone()
        controls = player_controls(c, digest)
        total, count, deferred, personal, settled = c.execute('''
            SELECT coalesce(sum(online+cash),0),count(CASE WHEN online+cash>0 THEN 1 END),
                   coalesce(sum(cash),0),coalesce(max(CASE WHEN key_hash=? THEN cash END),0),
                   coalesce(max(CASE WHEN key_hash=? THEN settled END),0)
            FROM cup_funding''', (digest,digest)).fetchone()
        scores = []
        if closed and not pending_review:
            scores = [dict(firstName=r['first'], lastName=r['last'], score=r['score'], mine=r['key_hash']==digest)
                      for r in c.execute(CUP_STANDINGS)]
        left, spent = balance(c,digest,controls)
        result.update(total=total,count=count,scores=scores,closed=closed,reviewPending=pending_review,
                      deferred=deferred,cashTotal=personal,cashSettled=settled,
                      cashDue=0 if scores and scores[0]['mine'] else personal-settled,
                      sales=now<CUP_END-600 and not controls['blocked'],
                      blocked=bool(controls['blocked']),disqualified=bool(controls['excluded']),
                      attempts=left,spent=spent,personalBest=row['score'] if row else None,
                      remainingMs=max(0, int((CUP_END-now)*1000)))
        if row:
            result.update(firstName=row['first'],lastName=row['last'],profileId=row['id'],
                          cashAccess=cash_access(c,digest))
        return result


def cup_notify(raw):
    params = parse_qs(raw.decode(), keep_blank_values=True, strict_parsing=True, max_num_fields=40)
    if any(len(v)!=1 for v in params.values()):
        raise ValueError()
    fields = {k:v[0] for k,v in params.items()}
    sign = fields.pop('sign')
    message = urlencode(sorted(fields.items()), quote_via=quote, safe='')
    if not hmac.compare_digest(sign, hmac.new(SECRET.encode(), message.encode(),'sha256').hexdigest()):
        raise ValueError()
    if fields.get('test_notification','false')!='false' or not fields.get('label','').startswith('cup_'):
        return
    op = fields['operation_id']
    if not op or fields['currency']!='643' or fields['codepro']!='false' or fields['unaccepted']!='false':
        raise ValueError()
    if fields['notification_type'] not in ('card-incoming','p2p-incoming'):
        raise ValueError()
    if not CARD_ENABLED or CUP_DEMO:
        raise ValueError()
    with db() as c:
        c.execute('BEGIN IMMEDIATE')
        credit(c,op,fields['label'],cents(fields['withdraw_amount']),cents(fields['amount']),'card')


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


class StartLimit(Exception):
    pass


def extend_food(food, count):
    # Rank among free cells after each apple, in row-major order.
    for i in range(len(food), min(len(food) + count, MAX_SNAKE_SCORE - 1)):
        food.append(secrets.randbelow(MAX_SNAKE_SCORE - 1 - i))


def start_snake(data):
    ticket = data.pop('cupKey', None)
    sequence = data.pop('spent',None)
    # Compatibility check before spending a paid attempt, not proof of human input.
    if ticket is not None and data.pop('audit', None) != SNAKE_AUDIT_VERSION:
        raise ValueError('Refresh the game before starting a tournament round')
    if ticket is not None and (not CUP_ENABLED or not re.fullmatch('[a-f0-9]{64}',ticket)):
        raise ValueError()
    if set(data) != {'firstName', 'lastName'}:
        raise ValueError('Invalid start')
    keys = (snake_name(data['firstName']).casefold(), snake_name(data['lastName']).casefold())
    run_id = secrets.token_urlsafe(32)
    food = []
    extend_food(food, FOOD_BATCH + 2)
    with db() as c:
        c.execute('BEGIN IMMEDIATE')
        now = time.time()
        c.execute('DELETE FROM snake_review WHERE expires < ?', (now,))
        c.execute('DELETE FROM snake_runs WHERE started < ?', (now - RUN_TTL,))
        if ticket:
            digest = hashlib.sha256(ticket.encode()).hexdigest()
            entry = c.execute('SELECT first,last FROM cup_entries WHERE key_hash=?',(digest,)).fetchone()
            controls = player_controls(c, digest)
            if now>=CUP_END or controls['blocked'] or not entry or tuple(entry)!=(data['firstName'],data['lastName']):
                raise ValueError()
            left, spent = balance(c,digest,controls)
            if not left or type(sequence)!=int or sequence!=spent:
                raise ValueError('No attempt available or stale start')
            c.execute('INSERT INTO cup_rounds VALUES(?,?)',(run_id,digest))
            c.execute('INSERT INTO cup_results(entry,run_id,started) VALUES(?,?,?)',(digest,run_id,now))
        total, personal = c.execute('''
            SELECT count(*), count(CASE WHEN first_key=? AND last_key=? THEN 1 END)
            FROM snake_runs WHERE started > ?
        ''', (*keys, now - 60)).fetchone()
        # A profile keeps its start limit across spelling corrections.
        if ticket and c.execute('''SELECT count(*) FROM cup_rounds cr
                JOIN snake_runs r ON r.id=cr.run_id WHERE cr.entry=? AND r.started>?''',
                (digest, now-60)).fetchone()[0] >= 20:
            raise StartLimit()
        if personal >= 20 or total >= 300:
            raise StartLimit()
        c.execute('INSERT INTO snake_runs(id,first_key,last_key,started,food) VALUES (?,?,?,?,?)',
                  (run_id, *keys, now, json.dumps(food)))
    return dict(runId=run_id, food=food, attempts=left-1 if ticket else None,
                audit=SNAKE_AUDIT_VERSION, signals=1)


def has_turn_choice(x, y, dx, dy, fx, fy, occupied, tail, size):
    """Straight is safe but doesn't approach food, and a safe turn does."""
    def open_step(vx, vy):
        cell = (y + vy) * size + x + vx
        return (0 <= x + vx < size and 0 <= y + vy < size
                and (cell not in occupied or cell == tail))

    return (dx * fx + dy * fy <= 0 and open_step(dx, dy)
            and any(vx * fx + vy * fy > 0 and open_step(vx, vy)
                    for vx, vy in ((dy, -dx), (-dy, dx))))


def body_fork(head, forward, food, occupied, tail, size):
    """Relative food sector when the body blocks forward and both turns are legal."""
    dx, dy = forward
    x, y = head % size, head // size
    ahead = head + dx + dy*size
    if not (0 <= x+dx < size and 0 <= y+dy < size) or ahead == tail or ahead not in occupied:
        return None
    for sign in (-1, 1):
        nx, ny = x - sign*dy, y + sign*dx
        cell = ny*size + nx
        if not (0 <= nx < size and 0 <= ny < size) or (cell in occupied and cell != tail):
            return None
    fx, fy = food % size - x, food // size - y
    def sector(value):
        return '+' if value > 0 else '-' if value < 0 else '0'
    return sector(dx*fx + dy*fy) + sector(dx*fy - dy*fx)


def replay_snake(food_order, moves, *, ended_early=False, metrics=None):
    """Verify all moves up to a collision, win, move limit or manual exit."""
    if not isinstance(ended_early, bool):
        raise ValueError('Invalid exit flag')
    if not isinstance(moves, str) or len(moves) > MAX_SNAKE_MOVES or not re.fullmatch(r'[0-3]+', moves):
        raise ValueError('Invalid moves')
    size = 17
    snake = deque([8 * size + x for x in (8, 7, 6, 5)] + [9 * size + 5, 10 * size + 5])
    occupied = set(snake)
    food = 8 * size + 12
    directions = ((1, 0), (0, 1), (-1, 0), (0, -1))
    direction = score = duration = 0
    if metrics is None:
        metrics = {}
    metrics.update(turns=0, direct=0, streak=0, choices=0, immediate=0, long_direct=0, forks={},
                   apples=[food], outcome='limit')
    last_fork = 0
    streak = 0
    can_choose = False
    last_meal, distance = 0, 4
    for step, move in enumerate(map(int, moves), 1):
        duration += max(90, 190 - score * 4)
        if abs(move - direction) == 2:
            raise ValueError('Reverse move')
        metrics['turns'] += move != direction
        # At most one independent observation per apple. Skip forced turns and walls.
        if move != direction and score > last_fork:
            sector = body_fork(snake[0], directions[direction], food, occupied, snake[-1], size)
            if sector is not None:
                counts = metrics['forks'].setdefault(sector, [0, 0])
                counts[(move-direction) % 4 == 1] += 1
                last_fork = score
        direction = move
        dx, dy = directions[direction]
        x = snake[0] % size + dx
        y = snake[0] // size + dy
        head = y * size + x
        if head != food:
            occupied.remove(snake.pop())
        if not (0 <= x < size and 0 <= y < size) or head in occupied:
            metrics['outcome'] = 'self' if 0 <= x < size and 0 <= y < size else 'wall'
            break
        # Count only a genuine choice after a new apple: continuing straight
        # was safe, but a perpendicular turn could reduce the distance.
        if score and step == last_meal + 1 and can_choose:
            metrics['choices'] += 1
            if abs(food % size - x) + abs(food // size - y) < distance:
                metrics['immediate'] += 1
        snake.appendleft(head)
        occupied.add(head)
        if head == food:
            score += 1
            # Only count routes that attain the geometric lower bound.
            if score > 1 and step - last_meal == distance:
                metrics['direct'] += 1
                # The snake starts with six cells. This route started before this apple.
                if len(snake) - 1 >= 30:
                    metrics['long_direct'] += 1
                streak += 1
                metrics['streak'] = max(metrics['streak'], streak)
            else:
                streak = 0
            last_meal = step
            free = [cell for cell in range(size * size) if cell not in occupied]
            if not free:
                metrics['outcome'] = 'win'
                break
            if score > len(food_order):
                raise ValueError('Missing checkpoint')
            food = free[food_order[score - 1]]
            metrics['apples'].append(food)
            fx, fy = food % size - x, food // size - y
            distance = abs(fx) + abs(fy)
            can_choose = has_turn_choice(x, y, dx, dy, fx, fy, occupied, snake[-1], size)
    else:
        if len(moves) < MAX_SNAKE_MOVES:
            if ended_early and score > 0:
                metrics['outcome'] = 'exit'
                return score, duration
            raise ValueError('Unfinished game')
    if ended_early:
        raise ValueError('Game already finished')
    if step != len(moves):
        raise ValueError('Moves after game over')
    return score, duration


def check_controls(stats, turns):
    """Untrusted, cumulative browser counters. Never use them to award points."""
    if not isinstance(stats, dict) or set(stats) != {'turns', 'blocked', 'samples', 'early', 'bins'}:
        return False
    bins = stats['bins']
    if not isinstance(bins, list) or len(bins) != 26:
        return False
    values = [stats[k] for k in ('turns', 'blocked', 'samples', 'early')] + bins
    return (all(type(v) is int and 0 <= v <= 65535 for v in values)
            and turns <= stats['turns'] <= turns + 2
            and sum(bins) == stats['samples'] <= stats['turns']
            and sum(bins[:2]) <= stats['early'] <= sum(bins[:3]))


def valid_signals(value, steps, turns, previous=None):
    """Optional browser observations. Never persist free text or reject a game on this basis."""
    counts = ('holds', 'peakCount', 'hiddenSteps', 'hiddenTurns')
    if not isinstance(value, dict) or set(value) != {*counts, 'peakBin', 'changed', 'webdriver', 'scripts'}:
        return False
    if type(value['changed']) is not bool or type(value['webdriver']) not in (bool, type(None)):
        return False
    scripts = value['scripts']
    if scripts is not None and (type(scripts) is not int or not 0 <= scripts <= 255):
        return False
    if any(type(value[k]) is not int or value[k] < 0 for k in (*counts, 'peakBin')):
        return False
    if (value['hiddenSteps'] > steps or value['hiddenTurns'] > turns + 2
            or not value['peakCount'] <= value['holds'] <= turns + 2
            or value['peakBin'] >= 50 or (not value['peakCount'] and value['peakBin'])):
        return False
    if previous:
        if any(value[k] < previous[k] for k in counts):
            return False
        if (previous['changed'] and not value['changed'] or previous['webdriver'] != value['webdriver']
                or (previous['scripts'] or 0) > (scripts or 0)
                or value['peakCount'] - previous['peakCount'] > value['holds'] - previous['holds']):
            return False
    return True


def uniform_holds(signals):
    return signals['holds'] >= 30 and signals['peakCount'] * 10 >= signals['holds'] * 9


def signal_notes(signals):
    notes = []
    if signals:
        if signals['webdriver']:
            notes.append('Браузер сообщил об управлении через WebDriver')
        if signals['changed']:
            notes.append('Изменились функции игры или браузера')
        if uniform_holds(signals):
            notes.append('Однообразная длительность нажатий')
        if signals['hiddenTurns'] >= 3:
            notes.append('Несколько поворотов в скрытой вкладке')
    return notes


def input_segment(stats, old):
    """Subtract cumulative counters so the same turns never count in two segments."""
    bins = [a-b for a,b in zip(stats['bins'], old['bins'])] if old else stats['bins']
    if min(bins) < 0:
        return None
    n = sum(bins)
    if n < 12:
        return None
    peak = max(range(25), key=lambda i: bins[i]+bins[i+1])
    return [n, peak if (bins[peak]+bins[peak+1])*100 >= 85*n else None]


def behavior_summary(info, score, direct):
    segments = info.get('segments', [])
    peaks = [i for _,i in segments if i is not None]
    stable = max((peaks.count(i) for i in set(peaks)), default=0)
    long_routes = max(0, score-24)
    late = info.get('long_direct', 0)
    groups = [pair for pair in info.get('forks', {}).values() if sum(pair) >= 4]
    decisions = sum(map(sum, groups))
    common = sum(map(max, groups))
    enough = len(groups) >= 3 and decisions >= 24
    return dict(stable=stable, segments=len(segments), long_routes=long_routes,
                groups=len(groups), decisions=decisions, common=common, enough=enough,
                steady=len(segments) >= 3 and stable*100 >= 90*len(segments),
                efficient=long_routes >= 16 and late*100 >= 95*long_routes and direct-late >= 20,
                uniform=enough and common*100 >= 96*decisions)


def review_snake(c, data, metrics, *, checkpoint, cup, now, record_at=None):
    """Persist observations only after replay validation, in the same transaction."""
    previous = c.execute('''SELECT a.flags,a.controls,p.analysis FROM snake_review a
                            LEFT JOIN snake_replays p ON p.run_id=a.run_id WHERE a.run_id=?''',
                         (data['runId'],)).fetchone()
    flags = set(json.loads(previous['flags'])) if previous else set()
    old = json.loads(previous['controls']) if previous and previous['controls'] else None
    stats = data.get('controls')
    prior = json.loads(previous['analysis']) if previous and previous['analysis'] else {}
    segments = prior.get('segments', [])
    signals = prior.get('signals')
    if 'signals' in data or signals is not None:
        if valid_signals(data.get('signals'), len(data['moves']), metrics['turns'], signals):
            signals = data['signals']
        else:
            metrics['signalsIncomplete'] = True
        if signals:
            metrics['signals'] = signals
            flags.difference_update(signal_notes(prior.get('signals')))
            flags.update(signal_notes(signals))
    if not check_controls(stats, metrics['turns']):
        flags.add('Нет статистики ввода' if stats is None else 'Несогласованные данные ввода')
        stats = old
    else:
        segment = input_segment(stats, old)
        if segment:
            segments.append(segment)
        if old and (any(stats[k] < old[k] for k in ('turns','blocked','samples','early'))
                    or any(a < b for a,b in zip(stats['bins'], old['bins']))):
            flags.add('Счётчики уменьшились')
        if stats['blocked']:
            flags.add('Программный ввод заблокирован')
        # Heuristics for manual review only. Queued turns are excluded by the client.
        n = stats['samples']
        if n >= 24:
            if stats['early'] * 100 >= 85 * n:
                flags.add('Повороты сразу после шага')
            if max(stats['bins']) * 100 >= 80 * n:
                flags.add('Однообразный ритм ввода')
            elif max(sum(stats['bins'][i:i+2]) for i in range(25)) * 100 >= 90 * n:
                flags.add('Повороты сосредоточены в одном интервале 20 мс')

    # This signal is derived entirely from the verified replay, even on old clients.
    routes = data['score'] - 1
    if routes >= 24 and metrics['direct'] * 100 >= 95 * routes:
        flags.add('Почти все пути кратчайшие')
    if metrics['streak'] >= 20:
        flags.add('Длинная серия кратчайших путей')
    if metrics['choices'] >= 16 and metrics['immediate'] * 100 >= 90 * metrics['choices']:
        flags.add('Почти всегда поворот к новой еде на первом шаге')
    metrics['segments'] = segments
    behavior = behavior_summary(metrics, data['score'], metrics['direct'])
    if behavior['steady']:
        flags.add('Одинаковый ритм на нескольких отрезках')
    if behavior['efficient']:
        flags.add('Кратчайшие пути при разной длине змейки')
    if behavior['uniform']:
        flags.add('Повторяющийся выбор при обходе тела')
    expires = CUP_END + 14 * 86400 if cup else now + RUN_TTL
    c.execute('''INSERT INTO snake_review
        (run_id,checked,expires,finished,score,steps,turns,direct,controls,flags,record_at)
        VALUES (?,?,?,?,?,?,?,?,?,?,?)
        ON CONFLICT(run_id) DO UPDATE SET checked=excluded.checked, expires=excluded.expires,
            finished=excluded.finished, score=excluded.score, steps=excluded.steps,
            turns=excluded.turns, direct=excluded.direct, controls=excluded.controls,
            flags=excluded.flags, record_at=excluded.record_at''',
        (data['runId'], now, expires, int(not checkpoint), data['score'], len(data['moves']),
         metrics['turns'], metrics['direct'], json.dumps(stats) if stats else None,
         json.dumps(sorted(flags), ensure_ascii=False), record_at))


def save_replay(c, data, metrics, duration, started, checked, checkpoint):
    """One replaceable snapshot per run. Only include apples already shown."""
    previous = c.execute('SELECT timeline FROM snake_replays WHERE run_id=?',
                         (data['runId'],)).fetchone()
    timeline = json.loads(previous['timeline']) if previous else []
    timeline.append([len(data['moves']), data['score'], duration, round((checked - started)*1000)])
    analysis = {key: metrics[key] for key in ('streak', 'choices', 'immediate', 'long_direct', 'forks', 'segments')}
    for key in ('signals', 'signalsIncomplete'):
        if key in metrics:
            analysis[key] = metrics[key]
    c.execute('''INSERT INTO snake_replays(run_id,moves,apples,outcome,analysis,timeline)
                 VALUES(?,?,?,?,?,?)
                 ON CONFLICT(run_id) DO UPDATE SET moves=excluded.moves, apples=excluded.apples,
                    outcome=excluded.outcome, analysis=excluded.analysis, timeline=excluded.timeline''',
              (data['runId'], zlib.compress(data['moves'].encode('ascii'), 1),
               json.dumps(metrics['apples']), 'partial' if checkpoint else metrics['outcome'],
               json.dumps(analysis), json.dumps(timeline)))


def verify_snake(data, *, checkpoint=False):
    if set(data) - {'runId', 'moves', 'firstName', 'lastName', 'score', 'endedEarly', 'token', 'controls', 'signals'}:
        raise ValueError('Unexpected fields')
    first, last = snake_name(data['firstName']), snake_name(data['lastName'])
    first_key, last_key = first.casefold(), last.casefold()
    score, moves, run_id = data['score'], data['moves'], data['runId']
    early = data.get('endedEarly', False)
    if type(score) is not int or not 0 <= score <= MAX_SNAKE_SCORE or type(early) is not bool:
        raise ValueError('Invalid score')
    if not isinstance(moves, str) or not re.fullmatch(r'[A-Za-z0-9_-]{43}', run_id):
        raise ValueError('Invalid round')
    token = data.get('token')
    if token is not None and not re.fullmatch(r'[a-fA-F0-9-]{32,36}', token):
        raise ValueError('Invalid guest token')

    with db() as connection:
        connection.execute('BEGIN IMMEDIATE')
        row = connection.execute('''
            SELECT * FROM snake_runs WHERE id=? AND first_key=? AND last_key=? AND started>=?
        ''', (run_id, first_key, last_key, time.time() - RUN_TTL)).fetchone()
        if not row or not moves.startswith(row['prefix']):
            raise ValueError('Unknown or changed round')
        receipt = hashlib.sha256(f'{score}:{early}:{moves}'.encode()).digest()
        if row['receipt'] is not None:
            if not checkpoint and row['receipt'] == receipt:
                return {'ok': True}  # Lost response. Never restore an admin-deleted score.
            raise ValueError('Already submitted')
        food = json.loads(row['food'])
        if checkpoint:
            if moves == row['prefix'] and moves:
                return {'food': food}
            if score != len(food) - 2 or len(food) >= MAX_SNAKE_SCORE - 1:
                raise ValueError('Unexpected checkpoint')
        cup = connection.execute('SELECT entry FROM cup_rounds WHERE run_id=?',(run_id,)).fetchone()
        if cup and (not CUP_ENABLED or time.time()>=CUP_END):
            raise ValueError()
        metrics = {}
        actual, duration = replay_snake(food, moves, ended_early=checkpoint or early, metrics=metrics)
        if actual != score or (time.time() - row['started']) * 1000 + 50 < duration:
            raise ValueError('Invalid score or timing')
        now = time.time()
        if cup and now >= CUP_END:
            raise ValueError()
        achieved_at = datetime.fromtimestamp(now, timezone.utc).isoformat(timespec='microseconds')
        review_snake(connection, data, metrics, checkpoint=checkpoint, cup=cup, now=now,
                     record_at=None if checkpoint or cup else achieved_at)
        save_replay(connection, data, metrics, duration, row['started'], now, checkpoint)
        if checkpoint:
            extend_food(food, FOOD_BATCH)
            connection.execute('UPDATE snake_runs SET prefix=?, food=? WHERE id=?',
                               (moves, json.dumps(food), run_id))
            return {'food': food}
        connection.execute("UPDATE snake_runs SET receipt=?, prefix='', food='[]' WHERE id=?",
                           (receipt, run_id))
        if cup:
            if time.time() >= CUP_END:
                raise ValueError()
            connection.execute('''UPDATE cup_results SET score=?,achieved=? WHERE run_id=? AND entry=?''',
                               (score,now,run_id,cup['entry']))
            recalculate_best(connection, cup['entry'])
            return {'ok': True}
        # Use the RSVP spelling only when the player selected the registered name.
        if token:
            guest = connection.execute(
                'SELECT first_name, last_name FROM guests WHERE token = ?', (token,)
            ).fetchone()
            if guest:
                guest_first, guest_last = map(normalize_name, guest)
                if (guest_first.casefold(), guest_last.casefold()) == (first_key, last_key):
                    first, last = guest_first, guest_last
        connection.execute('''
            INSERT INTO snake_scores (first_key, last_key, first_name, last_name, score, achieved_at)
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(first_key, last_key) DO UPDATE SET
                score = excluded.score, achieved_at = excluded.achieved_at
            WHERE excluded.score > snake_scores.score
        ''', (first_key, last_key, first, last, score, achieved_at))
        return {"ok": True}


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


def rub(amount):
    whole = f'{amount // 100:,}'.replace(',', ' ')
    return f'{whole},{amount % 100:02d} ₽'



BACKUP_URL = '/admin/backups'
BACKUP_DIR = DB.resolve().parent / ('.' + DB.name + '-backups')
BACKUP_KINDS = {'daily': ('Ежедневная', 7), 'before': ('До изменения', 3), 'manual': ('Ручная', 2)}
BACKUP_LIMIT = 96 * 1024 * 1024
BACKUP_NAME = re.compile(r'([0-9]{8})-([0-9]{6})-([0-9]{6})-(daily|before|manual)-[a-f0-9]{12}\.sqlite3')
MOSCOW = timezone(timedelta(hours=3))
_daily_done = None
_retry_after = 0


class BackupError(Exception):
    pass


def backup_files():
    if BACKUP_DIR.is_symlink():
        raise OSError('Invalid backup directory')
    if not BACKUP_DIR.exists():
        return []
    return sorted((p for p in BACKUP_DIR.iterdir() if BACKUP_NAME.fullmatch(p.name)
                   and not p.is_symlink() and p.is_file()), reverse=True)


def backup_kind(path):
    return BACKUP_NAME.fullmatch(path.name)[4]


def rotate_backups(newest):
    # Only rotate files generated here, after the new copy has passed integrity_check.
    files = backup_files()
    counts = dict.fromkeys(BACKUP_KINDS, 0)
    used = 0
    # Keep today's daily copy ahead of other older versions when space is tight.
    daily = next((p for p in files if backup_kind(p) == 'daily'), None)
    for path in sorted(files, key=lambda p: (p != newest, p != daily)):
        kind = backup_kind(path)
        size = path.stat().st_size
        if counts[kind] >= BACKUP_KINDS[kind][1] or used + size > BACKUP_LIMIT:
            path.unlink()
        else:
            counts[kind] += 1
            used += size


def save_backup(kind):
    """Caller holds BEGIN IMMEDIATE, before writes. Read committed pages through a second connection."""
    now = datetime.now(MOSCOW)
    started = time.monotonic()

    def progress(status, remaining, total):
        if time.monotonic() - started > 15:
            raise BackupError('Копирование заняло слишком много времени. Попробуй ещё раз.')

    try:
        files = backup_files()
        if kind == 'daily' and any(p.name.startswith(now.strftime('%Y%m%d-')) and
                                   backup_kind(p) == 'daily' for p in files):
            return
        BACKUP_DIR.mkdir(mode=0o700, exist_ok=True)
        name = f'{now:%Y%m%d-%H%M%S-%f}-{kind}-{secrets.token_hex(6)}.sqlite3'
        uri = DB.resolve().as_uri() + '?mode=ro'
        with closing(sqlite3.connect(uri, uri=True, timeout=3)) as source:
            size = source.execute('PRAGMA page_count').fetchone()[0] * source.execute('PRAGMA page_size').fetchone()[0]
            if size > BACKUP_LIMIT:
                raise BackupError('База превышает лимит копий 96 МБ. Проверь свободное место и сохрани базу отдельно.')
            fd, tmp = tempfile.mkstemp(prefix='.pending-', dir=BACKUP_DIR)
            os.close(fd)
            try:
                with closing(sqlite3.connect(tmp)) as target:
                    source.backup(target, pages=256, progress=progress, sleep=0.1)
                    if target.execute('PRAGMA integrity_check').fetchall() != [('ok',)]:
                        raise BackupError('Копия не прошла проверку целостности.')
                final = BACKUP_DIR / name
                os.replace(tmp, final)
            finally:
                Path(tmp).unlink(missing_ok=True)
        rotate_backups(final)
    except (OSError, sqlite3.Error) as error:
        raise BackupError('Не удалось сохранить копию. Проверь свободное место и доступ к папке базы.') from error


def daily_backup():
    global _daily_done, _retry_after
    today = datetime.now(MOSCOW).date()
    if _daily_done == today or time.monotonic() < _retry_after:
        return
    try:
        with db() as c:
            c.execute('BEGIN IMMEDIATE')
            save_backup('daily')
        _daily_done = today
        _retry_after = 0
    except (BackupError, sqlite3.Error, OSError):
        # A failed daily job must not prevent a game or payment notification.
        _retry_after = time.monotonic() + 300


def backup_token(files):
    return delete_signature(BACKUP_URL, [p.name for p in files if backup_kind(p)=='manual'], 'create')


def backups_html():
    files = backup_files()
    used = sum(p.stat().st_size for p in files)
    today = datetime.now(MOSCOW).strftime('%Y%m%d-')
    ready = any(p.name.startswith(today) and backup_kind(p)=='daily' for p in files)
    status = ('<strong class="recent">Ежедневная копия за сегодня готова</strong>' if ready else
              '<strong class="alert">Сегодняшней копии нет. Проверь место на диске и создай ручную копию.</strong>')
    cards = []
    for path in files:
        stamp = datetime.strptime(path.name[:15], '%Y%m%d-%H%M%S').strftime('%d.%m.%Y · %H:%M:%S')
        label = BACKUP_KINDS[backup_kind(path)][0]
        cards.append(f'''<article class="run"><div><strong>{label}</strong>
            <small>{stamp} МСК · {path.stat().st_size/1024:.0f} КБ</small></div>
            <a class="watch" href="{BACKUP_URL}/{path.name}" download
               aria-label="Скачать копию за {stamp}">Скачать</a></article>''')
    return f'''<a href="/admin">← Админка</a>
        <section class="cup backups"><div class="line"><h2>Резервные копии</h2>
        <form method="post" action="{BACKUP_URL}">
            <input type="hidden" name="token" value="{backup_token(files)}">
            <button class="watch">Создать копию</button>
        </form></div>
        <p>{status}<br>Всего копий · {len(files)} &nbsp; Занято · {used/1048576:.2f} МБ из 96 МБ</p>
        <p>В копии SQLite есть гости, заявки на музыку, платежи, попытки, результаты, журнал и сохранённые повторы.
        Скачанные файлы содержат личные данные. Храни их в закрытой папке вне хостинга.</p>
        <details><summary>Когда создаются и удаляются копии</summary>
        <p>Первая копия за день создаётся при первом запросе к сайту по московскому времени.
        В дни без обращений копий нет. Дополнительная копия создаётся перед изменением игрока,
        удалением записи или сменой режима публикации итогов.</p>
        <p>Хранятся до 7 ежедневных, 3 перед изменениями и 2 ручных копий. Общий лимит 96 МБ.
        Новая копия проходит проверку целостности, затем удаляются лишние старые версии.</p></details>
        {''.join(cards) or '<p>Копий пока нет.</p>'}</section>'''


REPLAY_JS = r'''
const el = id => document.getElementById(id);
const {moves, apples, collision, outcome} = JSON.parse(el('game').textContent);
const ctx = el('board').getContext('2d');
const seek = el('seek');
const last = moves.length;
const path = [175, 158, 141, 142, 143, 144]; // tail to head
const delta = [1,17,-1,-17];
const scores = [0], clock = [0], meals = [];
// Keep one head position per step. A frame needs only the last 6 + score cells.
for (let i=0; i<last; i++) {
  const head = path[i+5] + delta[moves[i]];
  const ate = head === apples[scores[i]] && !(collision && i+1 === last);
  if (ate) meals.push(i+1);
  path.push(head);
  scores.push(scores[i] + Number(ate));
  clock.push(clock[i] + Math.max(90,190-4*scores[i]));
}
function tile(cell, color, size, angle=0, head=false) {
  ctx.save();
  ctx.translate(cell%17*40+20, Math.floor(cell/17)*40+20);
  ctx.rotate(angle);
  ctx.fillStyle = ctx.shadowColor = color;
  ctx.shadowBlur = 12;
  ctx.beginPath();
  if (ctx.roundRect) ctx.roundRect(-size/2,-size/2,size,size,size*.24);
  else ctx.rect(-size/2,-size/2,size,size);
  ctx.fill();
  if (head) {
    ctx.shadowBlur = 0;
    ctx.fillStyle = '#281034';
    for (const y of [-7,7]) {
      ctx.beginPath(); ctx.arc(8,y,3.8,0,Math.PI*2); ctx.fill();
    }
  }
  ctx.restore();
}
let step = 0, timer = null;
function draw(value) {
  step = Math.max(0,Math.min(last,value));
  const hit = collision && step === last;
  const end = step+5-Number(hit);
  ctx.clearRect(0,0,680,680);
  for (let i=end-5-scores[step];i<end;i++) tile(path[i],'#b877ff',35);
  tile(path[end],hit?'#ff857e':'#f5deff',36,Number(moves[step-1] || 0)*Math.PI/2,true);
  const apple = apples[scores[step]];
  if (apple !== undefined) tile(apple,'#ff59c9',24,Math.PI/4);
  seek.value = step;
  el('points').textContent = 'Счёт ' + scores[step];
  el('position').textContent = 'Ход ' + step + ' / ' + last + ' · ' + (clock[step]/1000).toFixed(1) + ' с';
  el('prev').disabled = step===0;
  el('next').disabled = step===last;
  el('nextFood').disabled = scores[step]>=meals.length;
  el('backFood').disabled = !meals.length || step<=meals[0];
  el('play').textContent = timer!==null ? 'Ⅱ Пауза' : step===last ? '↻ Сначала' : '▶ Смотреть';
}
function pause() {
  clearTimeout(timer);
  timer=null;
  draw(step);
}
function advance() {
  if (step === last) { pause(); return; }
  timer = setTimeout(() => {
    draw(step+1);
    advance();
  },(clock[step+1]-clock[step])/Number(el('speed').value));
}
function jump(target) {
  clearTimeout(timer);
  timer=null;
  draw(target);
}
el('play').onclick = () => {
  if (timer!==null) return pause();
  if (step===last) draw(0);
  advance();
  draw(step);
};
seek.oninput = () => jump(Number(seek.value));
el('next').onclick = () => jump(step+1);
el('prev').onclick = () => jump(step-1);
el('backFood').onclick = () => jump(meals[scores[step-1]-1]);
el('nextFood').onclick = () => jump(meals[scores[step]]);
document.querySelectorAll('[data-step]').forEach(b=>b.onclick=()=>{
  jump(Number(b.dataset.step));
  el('board').scrollIntoView({block:'start'});
});
document.addEventListener('visibilitychange',()=>{if(document.hidden)pause()});
const target = /^#move-([0-9]{1,5})$/.exec(location.hash);
const initialStep = target && Number(target[1]) <= last ? Number(target[1]) : 0;
draw(initialStep);
if (initialStep) el('board').scrollIntoView({block:'start'});
'''

REPLAY_COLUMNS = '''
    SELECT p.id AS replay_id, p.outcome, p.analysis, p.moves, p.timeline, a.*,
           cr.entry, coalesce(e.first,r.first_key) AS first, coalesce(e.last,r.last_key) AS last
'''
REPLAY_JOIN = '''
    FROM snake_replays p JOIN snake_review a ON a.run_id=p.run_id
    LEFT JOIN cup_rounds cr ON p.run_id=cr.run_id
    LEFT JOIN cup_entries e ON e.key_hash=cr.entry
    LEFT JOIN snake_runs r ON r.id=p.run_id
'''
OUTCOMES = {'partial':'До последней проверки', 'exit':'Выход из игры', 'wall':'Столкновение со стеной',
            'self':'Столкновение с собой', 'win':'Поле заполнено', 'limit':'Лимит ходов'}


def replay_name(row):
    return html.escape(' '.join(filter(None, (row['first'], row['last']))) or 'Игрок')


def replay_date(row):
    return datetime.fromtimestamp(row['checked'], timezone(timedelta(hours=3))).strftime('%d.%m · %H:%M')


def route_windows(moves):
    """Index long, exact direction sequences at turns, skipping the common opening."""
    windows = {}
    repeat = None
    for start in range(4, len(moves) - 47):
        if start > 4 and moves[start] == moves[start-1]:
            continue
        block = moves[start:start+48]
        first = windows.setdefault(block, start)
        if repeat is None and start - first >= 48:
            repeat = (first+1, start+1)
    return windows, repeat


def rhythm_window(stats):
    if not stats or stats['samples'] < 24:
        return None
    bins = stats['bins']
    i = max(range(25), key=lambda k: bins[k] + bins[k+1])
    return i if (bins[i]+bins[i+1])*100 >= 90*stats['samples'] else None


def replay_features(row):
    stats = json.loads(row['controls']) if row['controls'] else None
    windows, repeat = route_windows(zlib.decompress(row['moves']))
    return dict(id=row['replay_id'], windows=windows, repeat=repeat, stats=stats,
                peak=rhythm_window(stats), info=json.loads(row['analysis']))


def server_timing(timeline):
    """Compare successive server observations. Network jitter can shorten a gap."""
    intervals = []
    prev_step = prev_score = prev_duration = prev_elapsed = 0
    for step, score, duration, elapsed in timeline:
        # Closing on the checkpoint itself can send the exact same prefix again.
        if step == prev_step and duration == prev_duration and score == prev_score:
            continue
        expected, observed = duration-prev_duration, elapsed-prev_elapsed
        if step <= prev_step or score < prev_score or expected <= 0 or observed < 0:
            return []
        delta = observed-expected
        # Descriptive thresholds only. Never reject a round or add risk points here.
        kind = 'normal'
        if delta >= max(2000, expected * 0.25):
            kind = 'delay'
        elif -delta >= max(500, expected * 0.10):
            kind = 'short'
        intervals.append(dict(start=prev_step, end=step, before=prev_score, score=score,
                              expected=expected, observed=observed, delta=delta,
                              duration=duration, elapsed=elapsed, kind=kind))
        prev_step, prev_score, prev_duration, prev_elapsed = step, score, duration, elapsed
    return intervals


def timing_indicator(intervals):
    if not intervals:
        return 'unknown', 'Нет данных', 'Нет сопоставимых отметок времени.'
    short = sum(i['kind'] == 'short' for i in intervals)
    delays = sum(i['kind'] == 'delay' for i in intervals)
    detail = f'Участков · {len(intervals)}. Короче расчёта · {short}. С задержкой · {delays}.'
    if short or delays:
        return 'medium' if short >= 2 else 'unknown', 'Есть перепады', detail + ' Возможна задержка сети.'
    if len(intervals) == 1:
        return 'unknown', 'Один участок', 'Для сравнения нужен ещё один участок.'
    return 'clear', 'Без перепадов', detail


def risk_assessment(row, features, history):
    """Manual review priority, never an input to game validation or ranking."""
    reasons, indicators = [], []
    flags = json.loads(row['flags'])
    info, stats = features['info'], features['stats']
    routes = max(0, row['score']-1)
    peak = features['peak']

    def indicator(title, detail, points=0, reason=None, *, enough=True):
        if points:
            reasons.append((points, reason))
        indicators.append((title, detail, points, enough))

    samples = stats['samples'] if stats else 0
    behavior = behavior_summary(info, row['score'], row['direct'])
    stable, segments = behavior['stable'], behavior['segments']
    rhythm = f'Замеров · {samples}'
    if segments:
        rhythm += f'. Отрезков с одним и тем же узким интервалом · {stable}/{segments}.'
    # A stable rhythm and a narrow overall peak are correlated. Never add them twice.
    weight, note = 0, None
    if behavior['steady']:
        weight, note = 25, f'Одинаковый узкий интервал ввода на {stable} из {segments} отрезков'
    elif peak is not None:
        weight, note = 25, f'Не менее 90% команд в интервале {peak*10}–{min(250, peak*10+20)} мс'
    elif samples >= 24 and max(stats['bins'])*100 >= 80*samples:
        weight, note = 20, 'Не менее 80% команд в одном интервале 10 мс'
    elif samples >= 24 and stats['early']*100 >= 85*samples:
        weight, note = 15, 'Не менее 85% команд в первые 25 мс после шага'
    indicator('Ритм управления', rhythm, weight, note, enough=samples >= 24)

    weight, note = 0, None
    route_detail = f'Кратчайшие пути · {fraction(row["direct"], routes)}'
    long_routes = behavior['long_routes']
    if 'long_direct' in info and long_routes:
        late = info['long_direct']
        early = row['direct']-late
        route_detail = (f'Кратчайшие пути при длине до 30 клеток · {early}/23. '
                        f'От 30 клеток · {late}/{long_routes}.')
        if behavior['efficient']:
            weight, note = 15, 'Почти все пути остаются кратчайшими и при длинной змейке'
    if routes >= 24 and row['direct']*100 >= 95*routes:
        weight, note = 15, f'Кратчайший путь в {row["direct"]} из {routes} случаев'
    elif not weight and info['streak'] >= 20:
        weight, note = 10, f'Серия кратчайших путей · {info["streak"]}'
    indicator('Маршруты и рост змейки', route_detail, weight, note, enough=routes >= 20)

    choices, immediate = info['choices'], info['immediate']
    quick = choices >= 16 and immediate*100 >= 90*choices
    indicator('Выбор пути к еде', f'Поворот на первом шаге · {fraction(immediate, choices)}',
              15 if quick else 0, f'Поворот к новой еде на первом шаге · {immediate} из {choices}',
              enough=choices >= 16)

    # Compare only recurring situations within this replay, never forced moves.
    groups, decisions = behavior['groups'], behavior['decisions']
    common_turns, uniform = behavior['common'], behavior['uniform']
    detail = (f'Групп похожих ситуаций · {groups}. Выбор преобладающей стороны · '
              f'{common_turns}/{decisions}.' if groups else 'Мало повторяющихся ситуаций с двумя выходами.')
    if 'forks' not in info:
        detail = 'Для этой записи разбивка по ситуациям недоступна.'
    indicator('Обход собственного тела', detail, 10 if uniform else 0,
              f'Повторяется выбор стороны при обходе тела · {common_turns} из {decisions}', enough=behavior['enough'])

    matching = positions = None
    for old in history:
        common = next((block for block in features['windows'] if block in old['windows']), None)
        if common is not None:
            matching = old['id']
            positions = (features['windows'][common]+1, old['windows'][common]+1)
            break
    if not matching and features['repeat']:
        positions = features['repeat']
    if positions:
        note = (f'48 ходов подряд совпали с повтором №{matching}' if matching
                else 'В этой партии повторились 48 ходов подряд')
        indicator('Повтор маршрута', note, 20 if matching else 10, note)
    comparable = [old for old in history if old['stats'] and old['stats']['samples'] >= 24]
    same = sum(old['peak'] == peak for old in comparable) if peak is not None else 0
    comparison = ('Сравнение партий доступно только в турнире.' if not row['entry']
                  else 'Пока нет прошлых партий с достаточным числом замеров.' if not comparable
                  else 'В этой партии меньше 24 замеров.' if samples < 24
                  else f'Совпадений узкого интервала · {same} из {len(comparable)}')
    indicator('Ритм в других партиях', comparison,
              10 if same else 0, f'Такой же узкий интервал ввода в предыдущих партиях · {same}',
              enough=bool(comparable) and samples >= 24)

    if 'Счётчики уменьшились' in flags or 'Несогласованные данные ввода' in flags:
        indicator('Данные ввода', 'Счётчики расходятся.', 15, 'Противоречия в счётчиках ввода')
    elif 'Программный ввод заблокирован' in flags:
        indicator('Данные ввода', 'Браузер отклонил команды.', 10 if stats and stats['blocked'] >= 3 else 5,
                  'Браузер заблокировал программный ввод')
    else:
        missing = not stats or 'Нет статистики ввода' in flags
        indicator('Данные ввода', 'Статистика неполная.' if missing else 'Счётчики согласованы.', enough=not missing)
    timing = server_timing(json.loads(row['timeline'])) if 'timeline' in row.keys() else []
    return dict(points=min(100, sum(weight for weight,_ in reasons)), reasons=reasons, timing=timing,
                signals=info.get('signals'), incomplete=info.get('signalsIncomplete', False),
                notes=signal_notes(info.get('signals')),
                indicators=indicators, matching=matching, positions=positions, compared=len(history))



def previous_replays(c, row, now):
    if not row['entry']:
        return []
    return c.execute('''
        SELECT p.id AS replay_id,p.moves,p.analysis,a.* FROM cup_rounds cr
        JOIN snake_review a ON a.run_id=cr.run_id
        JOIN snake_replays p ON p.run_id=cr.run_id
        WHERE cr.entry=? AND a.expires>? AND a.finished=1 AND (a.checked,p.id)<(?,?)
        ORDER BY a.checked DESC,p.id DESC LIMIT 10''',
        (row['entry'], now, row['checked'], row['replay_id'])).fetchall()


def assess_replay(c, row, now):
    others = previous_replays(c, row, now)
    risk = risk_assessment(row, replay_features(row), [replay_features(old) for old in others])
    return risk, others


def scan_replays(c, now, entry=None, *, tournament_only=False):
    """Scan once for the queue, retaining at most ten finished games per current profile."""
    condition = 'AND cr.entry=?' if entry is not None else ''
    if tournament_only:
        condition += ' AND cr.entry IS NOT NULL'
    params = (now, entry) if entry is not None else (now,)
    history = deque(maxlen=10)
    current = None
    for row in c.execute(REPLAY_COLUMNS + ', e.rowid AS player_id ' + REPLAY_JOIN + f'''
            WHERE a.expires>? {condition} ORDER BY cr.entry,a.checked,p.id''', params):
        if row['entry'] != current:
            history.clear()
            current = row['entry']
        features = replay_features(row)
        yield row, risk_assessment(row, features, history)
        if current and row['finished']:
            history.appendleft(features)


def risk_badge(risk):
    points = risk['points']
    level = 'high' if points >= 50 else 'medium' if points >= 20 else 'low'
    return f'<strong class="risk {level}">{points}/100</strong>'


def signal_card(risk):
    s = risk['signals']
    title = 'Признаки стороннего вмешательства'
    if not s:
        message = ('Сводка не прошла проверку.' if risk['incomplete']
                   else 'Для этой партии браузер не передал сводку.')
        return f'<div class="signals"><b>{title}</b><br>{message}</div>'

    def line(name, status, text, tone='clear'):
        return (f'<section><b>{name}</b><span class="risk {tone}">{status}</span>'
                f'<small>{text}</small></section>')

    rows = []
    if risk['incomplete']:
        rows.append('<p>Последняя сводка недоступна. Показаны данные предыдущей проверки.</p>')
    auto = s['webdriver']
    rows.append(line('Автоматизация браузера',
                     'WebDriver' if auto else 'Нет данных' if auto is None else 'Без отметки',
                     'Браузер сообщил об автоматическом управлении.' if auto else
                     'Браузер не сообщил об автоматическом управлении.',
                     'medium' if auto else 'unknown' if auto is None else 'clear'))
    rows.append(line('Целостность функций', 'Изменения' if s['changed'] else 'Без изменений',
                     'Сравниваем функции управления, запроса данных и таймера с версией при загрузке страницы.',
                     'medium' if s['changed'] else 'clear'))
    scripts = s['scripts']
    rows.append(line('Дополнительные скрипты', 'Нет данных' if scripts is None else
                     '255+' if scripts == 255 else str(scripts),
                     'Считаем дополнительные элементы script на странице. Их могут добавлять расширения и антивирусы.',
                     'unknown' if scripts is None or scripts else 'clear'))
    n, count, low = s['holds'], s['peakCount'], s['peakBin'] * 10
    uniform = uniform_holds(s)
    detail = f'Замеров клавиатуры · {n}. '
    if count:
        detail += f'В диапазоне от {low} до {low+10} мс · {count} из {n}. '
    detail += 'Свайпы и экранные кнопки не учитываем.'
    rows.append(line('Длительность нажатий', 'Мало данных' if n < 30 else
                     'Однообразно' if uniform else 'Без отметки', detail,
                     'unknown' if n < 30 else 'medium' if uniform else 'clear'))
    turns = s['hiddenTurns']
    rows.append(line('Скрытая вкладка', 'Проверить' if turns >= 3 else 'Без отметки',
                     f'Шагов змейки · {s["hiddenSteps"]}. Принято команд поворота · {turns}. '
                     'Змейка может двигаться сама, пока вкладка скрыта.',
                     'medium' if turns >= 3 else 'clear'))
    marked = bool(risk['notes'])
    label = 'Проверить' if marked else 'Неполные данные' if risk['incomplete'] else 'Сводка'
    return f'''<details class="signals" {"open" if marked else ""}>
        <summary>{title} <span class="risk {"medium" if marked else "unknown"}">{label}</span></summary>
        {''.join(rows)}
        <footer>Данные передал браузер. Возможны ошибки и подмена. Эти признаки не добавляют баллы
        и сами по себе не доказывают использование бота.</footer></details>'''


def behavior_card(risk):
    rows = []
    for title, detail, points, enough in risk['indicators']:
        if points:
            tone = 'high' if points >= 20 else 'medium'
            label = f'Проверить · +{points}'
        elif enough:
            tone, label = 'clear', 'Без пометок'
        else:
            tone, label = 'unknown', 'Мало данных'
        rows.append(f'''<section><b>{html.escape(title)}</b>
            <span class="risk {tone}">{label}</span><small>{html.escape(detail)}</small></section>''')
    tone, label, detail = timing_indicator(risk['timing'])
    rows.append(f'''<section><b>Серверное время</b><span class="risk {tone}">{label}</span>
        <small>{detail} На баллы не влияет.</small></section>''')
    return f'''<div class="audit">
        <header>Приоритет проверки {risk_badge(risk)}</header>
        <meter aria-label="Баллы проверки" min="0" max="100" value="{risk['points']}"></meter>
        {''.join(rows)}
        {signal_card(risk)}
        <footer>Баллы помогают выбрать повтор для просмотра. Это не вероятность нарушения.
        Решение принимает организатор.</footer></div>'''


def risk_details(row, risk):
    lines = ''.join(f'<li><b>+{value}</b> · {html.escape(reason)}</li>' for value,reason in risk['reasons'])
    reasons = f'<ul>{lines}</ul>' if lines else '<p>По доступным данным баллы не начислены.</p>'
    match = risk['matching']
    link = ''
    if risk['positions']:
        start, other = risk['positions']
        second = (f'<a href="/admin/replay/{match}#move-{other}">Повтор №{match} · ход {other}</a>'
                  if match else f'<button type="button" data-step="{other}">Ход {other}</button>')
        link = f'<p><b>Сравнить отрезки</b></p><div class="delete-actions"><button type="button" data-step="{start}">Ход {start}</button>{second}</div>'
    compare = (f'Предыдущих партий для сравнения · {risk["compared"]}.'
               if row['entry'] else 'Обычные игры не объединяются по имени.')
    partial = '' if row['finished'] else 'Предварительная оценка по последней проверке. '
    return f'''{behavior_card(risk)}<p><small>{partial}{compare}</small></p>
        <details><summary>Как рассчитана оценка</summary>{reasons}
        <p>Ритм сравниваем по отрезкам от 12 замеров. Время считаем от шага игры.
        Первую еду исключаем из сравнения маршрутов.</p>
        <p>При обходе тела учитываем первый случай на пути к каждой цели, когда прямо мешает тело,
        а слева и справа есть свободная клетка. Сравниваем ситуации с похожим направлением на еду
        относительно головы, если они встретились хотя бы четыре раза.
        Одинаковые решения могут быть привычкой игрока.</p></details>{link}'''


def review_queue():
    groups = {}
    browser_reviews = {}
    free = []
    with db() as c:
        for row, risk in scan_replays(c, time.time()):
            if not risk['points'] and not risk['notes']:
                continue
            player = row['player_id']
            if player and risk['notes']:
                # scan_replays visits the profile's games in chronological order.
                browser_reviews[player] = row['replay_id']
            key = (risk['points'], row['checked'])
            previous = groups.get(player)
            if player and previous and previous['key'] >= key:
                previous['count'] += 1
                continue
            item = dict(key=key, player=player, risk=risk, count=previous['count']+1 if previous else 1,
                        name=replay_name(row), replay=row['replay_id'], date=replay_date(row),
                        score=row['score'], finished=row['finished'])
            if player:
                groups[player] = item
            else:
                free.append(item)
                if len(free) >= 100:
                    free = sorted(free, key=lambda x:x['key'], reverse=True)[:50]

    def card(item):
        player = item['player']
        risk = item['risk']
        title = item['name'] + (f' · №{player}' if player else '')
        manage = f'<a href="/admin/player/{player}">Управление</a>' if player else ''
        other = browser_reviews.get(player)
        if other and other != item['replay']:
            manage += f'<a href="/admin/replay/{other}">Последняя пометка браузера →</a>'
        count = f' · Партий с признаками · {item["count"]}' if player else ''
        state = 'финиш' if item['finished'] else 'промежуточно'
        reasons = sorted(risk['reasons'], key=lambda x:x[0], reverse=True)
        summary = ' · '.join(html.escape(reason) for _,reason in reasons[:2])
        if risk['notes']:
            summary += (' · ' if summary else '') + ' · '.join(risk['notes'])
        return f'''<article class="run"><div><h3>{risk_badge(risk)} {title}</h3>
            <small>{item['date']} МСК · {item['score']} очк. · {state}{count}</small>
            <p>{summary}</p><details><summary>Разбор поведения</summary>{behavior_card(risk)}</details>
            </div><div class="queue-links">
            <a class="watch" href="/admin/replay/{item['replay']}">▶ Повтор</a>{manage}</div></article>'''

    def cards(items):
        return ''.join(card(item) for item in sorted(items, key=lambda x:x['key'], reverse=True)) or '<p>Нет партий для проверки.</p>'

    return f'''<a href="/admin#cup">← Админка</a> · <a href="/admin/replays">Все повторы</a>
        <section class="cup queue"><h2>Античит · приоритет проверки</h2>
        <p>Чем выше оценка, тем больше поводов посмотреть повтор. Это не вероятность нарушения.
        Оценка не меняет счёт, доступ к играм или место в рейтинге.</p>
        <p>В «Разборе поведения» есть раздел «Признаки стороннего вмешательства».
        Пометки браузера могут попасть в список даже при 0/100. Дополнительные скрипты сами по себе пометку не дают.</p>
        <details><summary>Как читать оценку от 0 до 100</summary>
        <p>Учитываются ритм и согласованность ввода, кратчайшие пути, повороты к новой еде
        и совпадения отрезков по 48 ходов. Первые четыре шага пропускаются.
        В новых записях также сравниваются ритм на разных отрезках, пути до и после роста
        до 30 клеток и выбор стороны при обходе собственного тела.
        Для анализа ритма нужно хотя бы 24 замера. Задержка ввода считается от шага игры,
        она не измеряет время реакции на появление еды.</p>
        <p>Для сравнения берём до 10 предыдущих завершённых партий того же профиля, пока доступны повторы.
        Повторяющийся маршрут может быть обычной тактикой. Смотри объяснение баллов в повторе.</p></details>
        <h3>Участники турнира · {len(groups)}</h3>
        <p>Для каждого профиля показана партия с наибольшей оценкой. При равенстве выше более свежая запись.</p>
        {cards(groups.values())}
        <details><summary>Обычные партии · {min(len(free),50)}</summary>
        <p>До 50 партий с наибольшей оценкой. Совпадающие имена не объединяются.</p>
        {cards(sorted(free, key=lambda x:x['key'], reverse=True)[:50])}</details></section>'''

def replay_archive(scope, before):
    condition = {'all':'1', 'cup':'cr.entry IS NOT NULL', 'flagged':"a.flags!='[]'"}[scope]
    with db() as c:
        c.execute('BEGIN')
        now = time.time()
        rows = c.execute(REPLAY_COLUMNS + REPLAY_JOIN + f'''
            WHERE {condition} AND a.expires>? AND p.id<?
            ORDER BY p.id DESC LIMIT 31''', (now, before)).fetchall()
        risks = [assess_replay(c, row, now)[0] for row in rows[:30]]
    links = ' · '.join(f'<b>{label}</b>' if key == scope else f'<a href="/admin/replays/{key}">{label}</a>'
                       for key,label in [('all','Все партии'),('cup','Турнир'),('flagged','С пометками')])
    cards = []
    for row, risk in zip(rows, risks):
        mode = 'Турнир' if row['entry'] else 'Обычная'
        cards.append(f'''<article class="run">
            <div><small>{replay_date(row)} МСК · {mode} · {OUTCOMES[row['outcome']]}</small>
            <h3>{replay_name(row)} · {row['score']} очк. {risk_badge(risk)}</h3>{review_label(row, link=False)}</div>
            <a class="watch" href="/admin/replay/{row['replay_id']}">▶ Повтор</a></article>''')
    more = f'<a href="/admin/replays/{scope}/{rows[29]["replay_id"]}">Следующие 30 →</a>' if len(rows)>30 else ''
    return f'''<a href="/admin#cup">← Админка</a>
        <section class="cup"><h2>Повторы NEON SNAKE</h2>
        <p>Обычные партии доступны 24 часа с проверки, турнирные — до 14 дней после окончания турнира.
        Если игрок не завершил партию, показана последняя подтверждённая часть.</p>
        <nav>{links} · <a href="/admin/anticheat">Приоритет проверки</a></nav>
        <small>Баллы до 100 показывают приоритет ручной проверки. Объяснение есть в повторе.</small>
        {''.join(cards) or '<p>Здесь появятся новые проверенные партии.</p>'}
        <p>{more}</p></section>'''


def fraction(part, total):
    return f'{part} из {total} · {round(100*part/total)}%' if total else 'Нет данных'


def replay_comparison(row, others):
    # Compare only the same tournament account, never a shared display name.
    if not row['entry']:
        return ''
    if not others:
        return '<p>Для сравнения пока нет предыдущих записей этого участника.</p>'
    def line(game, link):
        info = json.loads(game['analysis'])
        inputs = json.loads(game['controls']) if game['controls'] else None
        fast = fraction(inputs['early'],inputs['samples']) if inputs else 'Нет данных'
        return f'''<tr><td>{link}</td><td>{game['score']}</td>
            <td>{fraction(game['direct'], max(0,game['score']-1))}</td>
            <td>{fraction(info['immediate'],info['choices'])}</td><td>{fast}</td></tr>'''
    rows = [line(row, 'Эта партия')]
    for game in others:
        rows.append(line(game, f'<a href="/admin/replay/{game["replay_id"]}">{replay_date(game)}</a>'))
    return f'''<h3>Другие партии этого профиля</h3><div class="scroll"><table>
        <thead><tr><th>Время (МСК)</th><th>Очки</th><th>Кратчайшие пути</th>
        <th>Сразу к еде</th><th>Ввод за 25 мс</th></tr></thead><tbody>{"".join(rows)}</tbody></table></div>'''


def timing_table(intervals):
    if not intervals:
        return '<p>Для этой записи нет сопоставимых отметок времени.</p>'

    def seconds(ms, signed=False):
        prefix = '+' if signed and ms > 0 else ''
        return prefix + f'{ms/1000:.3f}'.replace('.', ',') + ' с'

    labels = {'delay':'Задержка', 'short':'Короче расчёта', 'normal':'Без перепада'}
    rows = []
    for part in intervals:
        start, end = part['start'], part['end']
        kind = part['kind']
        rows.append(f'''<tr class="{kind}">
            <td><button type="button" data-step="{start}" aria-label="Смотреть с хода {start}">▶ {start}–{end}</button>
                <small>Очки · {part['before']} → {part['score']}</small></td>
            <td>{seconds(part['expected'])}<small>Всего · {seconds(part['duration'])}</small></td>
            <td>{seconds(part['observed'])}<small>Всего · {seconds(part['elapsed'])}</small></td>
            <td>{seconds(part['delta'], True)}<small>{labels[kind]}</small></td></tr>''')
    return f'''<p>Нажми на диапазон ходов, чтобы перейти к началу участка. Под временем участка
        указан итог с начала партии.</p>
        <div class="scroll"><table class="timing"><thead><tr><th>Ходы</th><th>По правилам</th>
        <th>На сервере</th><th>Разница</th></tr></thead><tbody>{''.join(rows)}</tbody></table></div>
        <p><small>Задержку отмечаем, когда участок длиннее расчёта минимум на 25% и 2 секунды.
        Сокращение отмечаем при разнице от 10% и 0,5 секунды.</small></p>
        <p><small>Сервер видит время между проверками. Если один запрос задержался, следующий
        участок может выглядеть короче. На время также влияют паузы и повторная отправка.
        Перепады сами по себе не доказывают автоматическое управление.</small></p>'''


def replay_detail(replay_id):
    with db() as c:
        c.execute('BEGIN')
        now = time.time()
        row = c.execute(REPLAY_COLUMNS + ', p.apples, e.rowid AS player_id, x.id AS game_id ' + REPLAY_JOIN +
                        ' LEFT JOIN cup_results x ON x.run_id=p.run_id '
                        ' WHERE p.id=? AND a.expires>?', (replay_id, now)).fetchone()
        if not row:
            return None
        risk, others = assess_replay(c, row, now)
        comparison = replay_comparison(row, others)
    analysis = json.loads(row['analysis'])
    moves = zlib.decompress(row['moves']).decode('ascii')
    payload = json.dumps(dict(moves=moves, apples=json.loads(row['apples']),
                              collision=row['outcome'] in ('wall','self'),
                              outcome=OUTCOMES[row['outcome']])).replace('<', '\\u003c')
    flags = json.loads(row['flags'])
    notices = ''.join(f'<li>{html.escape(label)}</li>' for label in flags)
    summary = f'<h3>Пометки при проверке партии</h3><ul class="alert">{notices}</ul>' if notices else ''
    stats = json.loads(row['controls']) if row['controls'] else None
    rhythm = '<p>Нет измерений времени ввода.</p>'
    if stats and stats['samples']:
        bins = stats['bins']
        peak = max(range(25),key=lambda i:bins[i]+bins[i+1])
        rhythm = f'''<p>В первые 25 мс после шага — {fraction(stats['early'],stats['samples'])}.
            Чаще всего ввод приходился на {peak*10}–{min(250,peak*10+20)} мс
            ({fraction(bins[peak]+bins[peak+1],stats['samples'])}).</p>'''
    if stats:
        rhythm += f'<p>Программных команд заблокировано браузером · {stats["blocked"]}</p>'
    manage = (f' · <a href="/admin/player/{row["player_id"]}#game-{row["game_id"]}">Управление игроком</a>'
              if row['player_id'] and row['game_id'] else '')
    return f'''<a href="/admin#cup">← Админка</a> · <a href="/admin/replays">Все повторы</a>{manage}
        · <a href="/admin/anticheat">Античит</a>
        <section class="cup replay">
        <small>{"Турнир" if row["entry"] else "Обычная игра"} · {replay_date(row)} МСК · № {replay_id}</small>
        <h2>{replay_name(row)} · {row["score"]} очк.</h2>
        <p>{OUTCOMES[row["outcome"]]} · {row["steps"]} ходов · {row["turns"]} поворотов</p>
        <div class="watch-grid">
          <div class="player">
            <canvas id="board" width="680" height="680" aria-label="Запись партии"></canvas>
            <div class="line"><strong id="points"></strong><small id="position"></small></div>
            <input id="seek" aria-label="Перейти к ходу" type="range" min="0" max="{row['steps']}" value="0">
            <div class="line"><button id="prev" aria-label="Ход назад">−1</button>
              <button id="play">▶ Смотреть</button><button id="next" aria-label="Ход вперёд">+1</button>
              <select id="speed" aria-label="Скорость воспроизведения">
                <option value=".5">0,5×</option><option selected value="1">1×</option>
                <option value="2">2×</option><option value="4">4×</option><option value="8">8×</option>
              </select></div>
            <div class="line"><button id="backFood">← Еда</button><button id="nextFood">Еда →</button></div>
            <small>Повтор ходов в игровом темпе. Сетевые паузы и ожидание не воспроизводятся.</small>
          </div>
          <div>{risk_details(row, risk)}{summary}
            <h3>Маршрут по проверенным ходам</h3>
            <p>Кратчайшие пути · {fraction(row['direct'],max(0,row['score']-1))}. Самая длинная серия · {analysis['streak']}.</p>
            <p>Поворот к новой еде на первом шаге · {fraction(analysis['immediate'],analysis['choices'])}.</p>
            <small>Первое яблоко исключено. Для поворотов считаются только случаи, когда прямо было безопасно,
            но приблизиться к еде можно было только поворотом. Команда могла стоять в очереди заранее.</small>
            <h3>Ввод по данным браузера</h3>{rhythm}
            <small>Задержка считается от начала шага. Это не точное время реакции человека.</small>
          </div>
        </div>
        {comparison}
        <h3>Серверное время по участкам</h3>{timing_table(risk['timing'])}</section>
        <script type="application/json" id="game">{payload}</script><script>{REPLAY_JS}</script>'''


def review_label(row, link=True):
    if row is None or row['flags'] is None:
        return 'Нет данных'
    flags = json.loads(row['flags'])
    stats = json.loads(row['controls']) if row['controls'] else None
    title = ('<strong class="alert">Проверить</strong> · ' + html.escape(' · '.join(flags))
             if flags else 'Без базовых пометок')
    details = f'Ходов {row["steps"]}, поворотов {row["turns"]}'
    if row['score'] > 1:
        details += f', кратчайших путей {row["direct"]}/{row["score"]-1}'
    if stats:
        details += f'<br>Заблокировано {stats["blocked"]}, быстрых вводов {stats["early"]}/{stats["samples"]}'
    watch = ''
    if link and row['replay_id'] is not None:
        watch = f'<br><a href="/admin/replay/{row["replay_id"]}">▶ Смотреть повтор</a>'
    return f'{title}<br><small>{details}</small>{watch}'


def cup_player(c, number):
    row = c.execute('''SELECT rowid AS id,key_hash,first,last,score,achieved,paid,created,label,operation
                       FROM cup_entries WHERE rowid=?''', (number,)).fetchone()
    if not row:
        return None
    entry = row['key_hash']
    player = dict(row, **player_controls(c, entry))
    player['cash_access'] = cash_access(c, entry)
    player['cash'], player['settled'] = c.execute(
        'SELECT cash,settled FROM cup_funding WHERE key_hash=?', (entry,)).fetchone()
    player['winner'] = published_winner(c) if player['cash'] else None
    player['left'], player['spent'] = balance(c, entry, player)
    player['finished'] = c.execute('SELECT count(score) FROM cup_results WHERE entry=?',
                                   (entry,)).fetchone()[0]
    player['orders'] = c.execute('SELECT count(*) FROM cup_orders WHERE entry=?', (entry,)).fetchone()[0]
    # Include the guard in the signed state, re-read under BEGIN IMMEDIATE on apply.
    player['deletable'] = not (
        player['paid'] or player['operation'] is not None or player['spent']
        or player['score'] is not None or player['achieved'] is not None
        or c.execute('SELECT 1 FROM cup_results WHERE entry=? LIMIT 1', (entry,)).fetchone()
        or c.execute('SELECT 1 FROM cup_orders WHERE entry=? AND op IS NOT NULL LIMIT 1',
                     (entry,)).fetchone()
        or c.execute('''SELECT 1 FROM cup_payments WHERE label=? OR label IN
                        (SELECT label FROM cup_orders WHERE entry=?) LIMIT 1''',
                     (player['label'], entry)).fetchone()
    )
    return player


LOG_ACTIONS = {
    'cash_access': ('cash_access', 'Разрешение на оплату после турнира'),
    'settle': ('settlement', 'Расчёт с победителем'),
    'delete': ('profile', 'Удаление профиля'),
    'block': ('access', 'Блокировка'), 'unblock': ('access', 'Разблокировка'),
    'exclude': ('ranking', 'Дисквалификация'), 'include': ('ranking', 'Снятие дисквалификации'),
    'add': ('balance', 'Начисление попыток'), 'remove': ('balance', 'Списание попыток'),
    'rename': ('name', 'Изменение имени'), 'reset': ('results', 'Обнуление рекорда'),
    'void': ('results', 'Аннулирование партии'), 'restore': ('results', 'Восстановление партии')
}


def latest_log_id(c, entry, category):
    # Undo in reverse order within each category. Unrelated changes do not interfere.
    return c.execute('''SELECT a.id FROM cup_admin_log a
        WHERE a.entry=? AND a.category=? AND a.undo_of IS NULL
          AND NOT EXISTS (SELECT 1 FROM cup_admin_log u WHERE u.undo_of=a.id)
        ORDER BY a.id DESC LIMIT 1''', (entry, category)).fetchone()


def undo_warning(c, p, event):
    latest = latest_log_id(c, p['key_hash'], event['category'])
    if not latest or latest['id'] != event['id']:
        return 'Сначала отмени более поздние изменения в этой категории.'
    if event['action'] == 'add':
        inverse = json.loads(event['inverse'])
        if p['left'] < int(inverse['qty']) or p['spent'] > inverse['spent_limit']:
            return 'Начисленные попытки уже использованы. Автоматическая отмена недоступна.'
    return ''


def player_change(c, p, fields, undo_of=None):
    """Describe and prepare the same operation for preview and confirmation."""
    entry = p['key_hash']
    action = fields.pop('action')
    inverse = None
    if action == 'undo' and undo_of is None:
        event_id = fields.pop('event')
        if fields or not re.fullmatch('[1-9][0-9]{0,17}', event_id):
            raise ValueError()
        event = c.execute('''SELECT * FROM cup_admin_log WHERE id=? AND entry=? AND undo_of IS NULL''',
                          (event_id, entry)).fetchone()
        if not event or undo_warning(c, p, event):
            raise ValueError()
        original = json.loads(event['inverse'])
        original.pop('spent_limit', None)
        return player_change(c, p, original, event)
    if action == 'delete':
        if undo_of is not None or not p['deletable']:
            raise ValueError()
        change = (f"Профиль №{p['id']} будет удалён. Остаток попыток: {p['left']}. "
                  f"Неоплаченных заказов: {p['orders']}. Попытки сгорят. "
                  "Убедись, что игрок сейчас не оплачивает заказ. Отменить удаление через журнал нельзя.")
        query = 'DELETE FROM cup_entries WHERE key_hash=?'
        args = (entry,)
    elif action == 'cash_access':
        status = fields.pop('status')
        previous = p['cash_access']
        if (not previous or previous == status or
                status not in (CASH_STATUS if undo_of else ('approved','denied'))):
            raise ValueError()
        change = f"Оплата после турнира · {CASH_STATUS[previous]} → {CASH_STATUS[status]}. Уже оформленные взносы и попытки сохранятся."
        query = 'UPDATE cup_cash_access SET status=? WHERE entry=?'
        args = (status, entry)
        inverse = dict(action='cash_access', status=previous)
    elif action == 'settle':
        if not p['cash'] or (not undo_of and (p['settled'] or not p['winner'] or p['winner']==entry)):
            raise ValueError()
        change = ('Снять отметку о передаче' if undo_of else 'Подтвердить передачу') + (
            f" {rub(p['cash'])} победителю. Фонд и попытки не изменятся.")
        query = '''UPDATE cup_cash SET settled=? WHERE label IN
                   (SELECT label FROM cup_orders WHERE entry=? AND method='cash')'''
        args = (int(not undo_of), entry)
        inverse = dict(action='settle')
    elif action in ('add', 'remove'):
        raw = fields.pop('qty')
        if not re.fullmatch(r'[1-9][0-9]{0,2}', raw) or int(raw) > 100:
            raise ValueError()
        delta = int(raw) if action == 'add' else -int(raw)
        if p['left'] + delta < 0:
            raise ValueError()
        change = f"Попытки · {p['left']} → {p['left']+delta} ({delta:+d}). Платежи и фонд без изменений."
        query = 'UPDATE cup_controls SET adjustment=adjustment+? WHERE entry=?'
        args = (delta, entry)
        inverse = dict(action='remove' if delta > 0 else 'add', qty=raw)
        if delta > 0:
            inverse['spent_limit'] = p['spent'] + p['left']
    elif action == 'rename':
        first, last = snake_name(fields.pop('first')), snake_name(fields.pop('last'))
        if (first, last) == (p['first'], p['last']):
            raise ValueError()
        change = f"Имя в турнире · {p['first']} {p['last']} → {first} {last}. Личный код без изменений."
        query = 'UPDATE cup_entries SET first=?,last=? WHERE key_hash=?'
        args = (first, last, entry)
        inverse = dict(action='rename', first=p['first'], last=p['last'])
    elif action == ('unblock' if p['blocked'] else 'block'):
        change = ('Новые покупки и запуск партий · блокировка → доступ открыт. Статус в рейтинге без изменений.'
                  if p['blocked'] else 'Новые покупки и запуск партий · доступ открыт → блокировка. Текущая игра, баланс и место в рейтинге сохраняются.')
        query = 'UPDATE cup_controls SET blocked=1-blocked WHERE entry=?'
        args = (entry,)
        inverse = dict(action='block' if p['blocked'] else 'unblock')
    elif action == ('include' if p['excluded'] else 'exclude'):
        change = ('Участие в рейтинге и розыгрыше фонда · дисквалификация → допуск.'
                  if p['excluded'] else 'Участие в рейтинге и розыгрыше фонда · допуск → дисквалификация. Доступ к покупкам и играм без изменений.')
        query = 'UPDATE cup_controls SET excluded=1-excluded WHERE entry=?'
        args = (entry,)
        inverse = dict(action='exclude' if p['excluded'] else 'include')
    elif action == 'reset' and p['score'] is not None:
        ids = [row[0] for row in c.execute('''SELECT id FROM cup_results
               WHERE entry=? AND score IS NOT NULL AND voided=0 ORDER BY id''', (entry,))]
        change = (f"Рекорд · {p['score']} → нет. Аннулирование всех зачтённых партий ({len(ids)}). "
                  "До нового результата игрок исключён из рейтинга. Без возврата попыток.")
        query = 'UPDATE cup_results SET voided=1 WHERE entry=? AND score IS NOT NULL AND voided=0'
        args = (entry,)
        inverse = dict(action='undo_reset', ids=ids, score=p['score'])
    elif action == 'undo_reset' and undo_of is not None:
        # Restore only results that were valid at reset, leaving subsequent games intact.
        ids = fields.pop('ids')
        old_best = fields.pop('score')
        best = old_best if p['score'] is None else max(old_best, p['score'])
        change = (f"Восстановление партий после обнуления · {len(ids)}. "
                  f"Рекорд · {p['score'] if p['score'] is not None else 'нет'} → {best}. Новые партии сохраняются.")
        query = 'UPDATE cup_results SET voided=0 WHERE entry=? AND id=? AND voided=1'
        args = [(entry, game) for game in ids]
    elif action in ('void', 'restore'):
        game = fields.pop('game')
        if not re.fullmatch('[1-9][0-9]{0,17}', game):
            raise ValueError()
        void = int(action == 'void')
        row = c.execute('''SELECT score,run_id FROM cup_results WHERE id=? AND entry=?
                           AND score IS NOT NULL AND voided<>?''', (game, entry, void)).fetchone()
        if not row:
            raise ValueError()
        best = c.execute('''SELECT max(score) FROM cup_results WHERE entry=?
                            AND (CASE WHEN id=? THEN ? ELSE voided END)=0''', (entry, game, void)).fetchone()[0]
        target = 'Партия' if row['run_id'] else 'Старый рекорд'
        change = (f'{target} №{game} ({row["score"]} очк.). '
                  f'Рекорд · {p["score"] if p["score"] is not None else "нет"} → {best if best is not None else "нет"}. Баланс попыток без изменений.')
        query = 'UPDATE cup_results SET voided=? WHERE id=? AND entry=?'
        args = (void, game, entry)
        inverse = dict(action='restore' if void else 'void', game=game)
    else:
        raise ValueError()
    if fields:
        raise ValueError()
    return change, query, args, inverse, undo_of


def player_form(token, label, fields, inputs='', step='preview', danger=False, target=''):
    data = dict(fields, token=token, step=step)
    hidden = ''.join(f'<input type="hidden" name="{key}" value="{html.escape(str(value))}">'
                     for key,value in data.items())
    style = 'delete-button' if danger else 'watch'
    destination = f' action="{target}"' if target else ''
    return f'<form method="post"{destination}>{hidden}{inputs}<button class="{style}">{label}</button></form>'


def player_heading(p):
    name = html.escape(f"{p['first']} {p['last']}")
    return f'<h2>{name} <small>· №{p["id"]}</small></h2>'


CASH_STATUS = {'pending':'Ждёт одобрения', 'approved':'Разрешено', 'denied':'Отклонено'}


def player_page(c, p, token):
    def button(action, label, danger=False, **fields):
        return player_form(token, label, dict(action=action, **fields), danger=danger)

    block = button('unblock','Разблокировать') if p['blocked'] else button('block','Заблокировать',True)
    cash_panel = ''
    access_status = p['cash_access']
    if access_status:
        actions = ''
        if time.time() < CUP_END - 600:
            if access_status != 'approved':
                actions += button('cash_access','Разрешить оплату после турнира',status='approved')
            if access_status != 'denied':
                actions += button('cash_access','Отозвать разрешение' if access_status=='approved' else 'Отклонить заявку',status='denied')
        if p['winner'] and p['winner'] != p['key_hash'] and p['cash'] > p['settled']:
            actions += button('settle','Подтвердить расчёт с победителем')
        due = 0 if p['winner']==p['key_hash'] else p['cash'] - p['settled']
        note = 'Свой взнос победитель оставляет себе.' if p['winner']==p['key_hash'] else ''
        cash_panel = f'''<h3>Оплата после турнира · {CASH_STATUS[access_status]}</h3>
            <p>В фонд · {rub(p['cash'])} · Передано · {rub(p['settled'])} · Осталось · {rub(due)}. {note}</p>
            <div class="delete-actions">{actions}</div>'''
    exclude = button('include','Снять дисквалификацию') if p['excluded'] else button('exclude','Дисквалифицировать',True)
    reset = button('reset','Обнулить рекорд',True) if p['score'] is not None else ''
    remove_profile = (button('delete', 'Удалить профиль', True) if p['deletable'] else
                      '<small>Удаление недоступно для профилей с платежами или партиями.</small>')
    name_inputs = ''.join(f'<label>{label}<input required minlength="2" maxlength="20" name="{key}" '
                          f'value="{html.escape(p[key] or "")}"></label>'
                          for key,label in [('first','Имя'),('last','Фамилия')])
    rename = player_form(token, 'Изменить имя', dict(action='rename'), name_inputs)
    attempts = ''
    for action,label,limit in [('add','Начислить',100), ('remove','Списать',min(100,p['left']))]:
        if limit:
            field = f'<input aria-label="{label} попыток" type="number" name="qty" value="1" min="1" max="{limit}" required>'
            attempts += player_form(token, label, dict(action=action), field, danger=action=='remove')

    rows = []
    now = time.time()
    risks = {game['replay_id']: risk_badge(risk) for game,risk in scan_replays(c, now, p['key_hash'])}
    for r in c.execute('''SELECT x.*,a.flags,a.expires,p.id AS replay_id FROM cup_results x
                          LEFT JOIN snake_review a ON a.run_id=x.run_id
                          LEFT JOIN snake_replays p ON p.run_id=x.run_id
                          WHERE x.entry=? ORDER BY coalesce(x.started,x.achieved,0) DESC,x.id DESC''',
                       (p['key_hash'],)):
        stamp = r['started'] or r['achieved']
        date = datetime.fromtimestamp(stamp, timezone(timedelta(hours=3))).strftime('%d.%m.%Y %H:%M:%S') if stamp else '—'
        number = r['id']
        score = r['score']
        edit = replay = '—'
        if score is None:
            status = 'Нет результата' if not stamp or now > stamp + RUN_TTL or now >= CUP_END else 'Не завершена'
        elif r['voided']:
            status = '<span class="alert">Аннулирована</span>'
            edit = button('restore','Восстановить',game=number)
        else:
            status = 'Рекорд' if score == p['score'] and r['achieved'] == p['achieved'] else 'Зачтена'
            edit = button('void','Аннулировать',True,game=number)
        if not r['run_id']:
            status = 'Старый рекорд · ' + status
        if r['replay_id'] and r['expires'] > now:
            flag = ' · есть пометки' if r['flags'] != '[]' else ''
            replay = f'{risks[r["replay_id"]]} <a href="/admin/replay/{r["replay_id"]}">▶ Повтор{flag}</a>'
        rows.append(f'<tr id="game-{number}"><td>{number}</td><td>{date}</td><td>{score if score is not None else "—"}</td>'
                    f'<td>{status}</td><td>{replay}</td><td>{edit}</td></tr>')
    history = f'''<div class="scroll"><table><thead><tr><th>№</th><th>Дата (МСК)</th><th>Счёт</th>
        <th>Результат</th><th>Запись</th><th>Действие</th></tr></thead><tbody>{"".join(rows)}</tbody></table></div>''' if rows else '<p>Партий пока нет.</p>'
    access = '<strong class="alert">Заблокирован</strong>' if p['blocked'] else 'Доступ открыт'
    ranking = '<strong class="alert">Дисквалификация</strong>' if p['excluded'] else 'Допущен к рейтингу'
    return f'''<a href="/admin#cup">← Турнир NEON SNAKE</a> ·
    <a href="/admin/journal/player/{p['id']}">Журнал действий с игроком</a>
    <section class="cup manage">{player_heading(p)}<p>{access} · {ranking}</p>
    <dl><div><dt>Рекорд</dt><dd>{p['score'] if p['score'] is not None else '—'}</dd></div>
        <div><dt>Куплено</dt><dd>{p['left']+p['spent']-p['adjustment']}</dd></div>
        <div><dt>Потрачено</dt><dd>{p['spent']}</dd></div>
        <div><dt>Осталось</dt><dd>{p['left']}</dd></div></dl>
    {cash_panel}
    <div class="delete-actions">{block}{exclude}{reset}</div>
    <p>Блокировка запрещает новые покупки и запуск партий. Дисквалификация исключает из рейтинга.
    Каждое изменение нужно подтвердить.</p>
    <details><summary>Начислить или списать попытки</summary>
    <div class="delete-actions">{attempts}</div>
    <p>Сумма ручных изменений · {p['adjustment']:+d}. До 100 за раз. На фонд и платежи это не влияет.</p></details>
    <details><summary>Исправить имя и фамилию</summary>{rename}</details>
    <h3>История партий · {p['spent']}</h3>
    <p>Оценка до 100 рядом с повтором показывает <a href="/admin/anticheat">приоритет проверки</a>.</p>{history}
    <p>Аннулирование сохраняет историю и не возвращает попытку. Старые рекорды без данных партии показаны отдельно.</p>
    {remove_profile}
    </section>'''

PUBLICATION_PATH = '/admin/cup-publication'


def publication_token(revision, action, leaders=()):
    state = [CUP_END, revision, [list(player) for player in leaders]]
    return delete_signature(PUBLICATION_PATH, state, action)


def publication_form(revision, action, leaders=()):
    labels = {'pause':'Приостановить объявление', 'resume':'Вернуть публикацию в 18:00',
              'publish':'Опубликовать результаты', 'confirm':'Подтвердить публикацию'}
    token = publication_token(revision, action, leaders)
    style = 'watch publish' if action in ('confirm','publish') else 'watch'
    return f'''<form method="post" action="{PUBLICATION_PATH}">
        <input type="hidden" name="action" value="{action}">
        <input type="hidden" name="token" value="{token}">
        <button class="{style}">{labels[action]}</button></form>'''


def finalist_cards(c, leaders, now):
    cards = []
    for rank, leader in enumerate(leaders, 1):
        player_id = leader['id']
        record = c.execute(REPLAY_COLUMNS + REPLAY_JOIN + '''
            JOIN cup_results x ON x.run_id=p.run_id
            WHERE x.entry=? AND x.score=? AND x.achieved IS ? AND x.voided=0
              AND a.finished=1 AND a.expires>? ORDER BY x.id LIMIT 1''',
            (leader['key_hash'], leader['score'], leader['achieved'], now)).fetchone()
        replay = ''
        summary = 'Повтор рекорда недоступен. Оценки нет.'
        if record:
            risk, _ = assess_replay(c, record, now)
            reasons = sorted(risk['reasons'], key=lambda item:item[0], reverse=True)
            notes = [label for _,label in reasons] or json.loads(record['flags'])
            text = html.escape(' · '.join(notes[:2])) or 'Нет пометок'
            summary = f'Античит {risk_badge(risk)}<br>{text}'
            replay = f'<a class="watch" href="/admin/replay/{record["replay_id"]}">▶ Повтор</a>'
        stamp = (datetime.fromtimestamp(leader['achieved'], timezone(timedelta(hours=3))).strftime('%d.%m · %H:%M:%S МСК')
                 if leader['achieved'] is not None else 'Дата неизвестна')
        cards.append(f'''<article>
            <div class="line"><b>{rank} место · {leader['score']} очк.</b><small>№{player_id}</small></div>
            <h4>{replay_name(leader)}</h4><small>{stamp}</small><p>{summary}</p>
            <div class="queue-links">{replay}<a href="/admin/player/{player_id}">Управление</a></div>
            </article>''')
    return '<div class="finalists">' + ''.join(cards) + '</div>' if cards else '<p>Зачтённых результатов пока нет.</p>'


def publication_panel(c):
    now = time.time()
    revision, paused = publication_state(c)
    leaders = c.execute(CUP_STANDINGS + ' LIMIT 3').fetchall()
    button = ''
    if now < CUP_END:
        if paused:
            message = ('Публикация на паузе. 5 января в 18:00 МСК турнир завершится, а итоги останутся скрытыми. '
                       'После 18:00 нажми «Обновить», чтобы появилась кнопка публикации.')
            button = publication_form(revision, 'resume')
        else:
            message = 'Автоматическое объявление 5 января в 18:00 МСК. Пауза задержит только публикацию итогов.'
            button = publication_form(revision, 'pause')
    elif paused:
        message = 'Турнир завершён. Участники видят сообщение о проверке. После проверки опубликуй итоги вручную.'
        button = publication_form(revision, 'publish')
    else:
        message = 'Турнир завершён. Итоги открыты участникам.'
    state = 'hold' if paused else ''
    return f'''<section class="podium-admin" id="cup-leaders">
        <h3>Тройка лидеров</h3><p class="{state}">{message}</p>
        <div class="delete-actions">{button}<form method="get" action="/admin#cup-leaders">
            <button class="watch">Обновить</button></form></div>
        {finalist_cards(c, leaders, now)}
        <small>Античит оценивает рекордную партию. Баллы служат подсказкой для ручной проверки.</small>
        </section>'''

def tournament_data(c, now):
    # Count actual starts. Legacy records without a run ID only affect the leaderboard.
    summary = c.execute('''
        SELECT count(*) AS starts, count(DISTINCT r.entry) AS players,
               count(x.score) AS finished,
               count(CASE WHEN x.voided THEN 1 END) AS voided,
               count(CASE WHEN x.voided=0 AND coalesce(m.excluded,0)=0 THEN x.score END) AS valid,
               avg(CASE WHEN x.voided=0 AND coalesce(m.excluded,0)=0 THEN x.score END) AS average
        FROM cup_rounds r LEFT JOIN cup_results x ON x.run_id=r.run_id
        LEFT JOIN cup_controls m ON m.entry=r.entry''').fetchone()
    leader = c.execute(CUP_STANDINGS + ' LIMIT 1').fetchone()
    active = c.execute('''
        SELECT e.rowid AS id, e.first, e.last, count(*) AS starts, count(x.score) AS finished
        FROM cup_rounds r JOIN cup_entries e ON e.key_hash=r.entry
        LEFT JOIN cup_results x ON x.run_id=r.run_id
        GROUP BY e.rowid ORDER BY starts DESC,finished DESC,e.rowid LIMIT 10''').fetchall()

    hours = [0]*24
    by_day = {}
    for row in c.execute('''
        SELECT date(x.started,'unixepoch','+3 hours') AS day,
               cast(strftime('%H',x.started,'unixepoch','+3 hours') AS integer) AS hour,
               count(*) AS n FROM cup_results x JOIN cup_rounds r ON r.run_id=x.run_id
        WHERE x.started IS NOT NULL GROUP BY day,hour ORDER BY day'''):
        if row['day']:
            hours[row['hour']] += row['n']
            by_day.setdefault(row['day'], [0]*24)[row['hour']] = row['n']

    fund, deferred = c.execute('SELECT coalesce(sum(online+cash),0),coalesce(sum(cash),0) FROM cup_funding').fetchone()
    payments = dict(c.execute('''
        SELECT date(stamp,'unixepoch','+3 hours') AS day,sum(amount) FROM (
            SELECT d.recorded stamp,p.net amount
            FROM cup_payments p JOIN cup_payment_details d ON d.op=p.op WHERE p.accepted=1
            UNION ALL
            SELECT o.created,d.amount FROM cup_cash d JOIN cup_orders o ON o.label=d.label
        ) GROUP BY day HAVING day IS NOT NULL ORDER BY day'''))
    # Never invent a date for money received before payment timestamps were recorded.
    undated = fund - sum(payments.values())

    risk_counts = [0,0,0,0]
    partial = 0
    for row, risk in scan_replays(c, now, tournament_only=True):
        if not row['finished']:
            partial += 1
            continue
        points = risk['points']
        risk_counts[3 if points >= 50 else 2 if points >= 20 else 1 if points else 0] += 1
    return dict(summary=summary,leader=leader,active=active,hours=hours,by_day=by_day,
                fund=fund,deferred=deferred,payments=payments,undated=undated,risk_counts=risk_counts,partial=partial)


def fund_chart(data):
    payments = data['payments']
    if not payments:
        return '<p class="empty-chart">График появится после первого зачисления с известной датой.</p>'
    if data['undated'] < 0:
        return '<p class="alert">Сумма операций расходится с фондом. Проверь историю платежей.</p>'
    first = datetime.fromisoformat(min(payments))
    last = datetime.fromisoformat(max(payments))
    days = (last-first).days + 1
    dates = [(first+timedelta(days=i)).date().isoformat() for i in range(days)] if days <= 60 else list(payments)
    total = 0
    scale = max(sum(payments.values()), 1)
    path = 'M0 100'
    targets = []
    rows = []
    for i,day in enumerate(dates):
        amount = payments.get(day, 0)
        total += amount
        percent = total*100/scale
        path += f' H{(i+.5)*1000/len(dates):.2f} V{100-percent:.2f}'
        date = datetime.fromisoformat(day).strftime('%d.%m.%Y')
        label = f'{date} · +{rub(amount)} · Итого {rub(total)}'
        targets.append(f'<button type="button" aria-label="{label}" style="--v:{percent:.2f}%"></button>')
        rows.append(f'<tr><td>{date}</td><td>+{rub(amount)}</td><td>{rub(total)}</td></tr>')
    path += ' H1000'
    notice = (f'<p>Зачисления без даты · {rub(data["undated"])}. Входят в фонд, на графике не показаны.</p>'
              if data['undated'] else '')
    if days > 60:
        notice += '<p>На шкале только дни зачислений.</p>'
    return f'''<div class="plot money-plot">
        <svg viewBox="0 0 1000 100" preserveAspectRatio="none" aria-hidden="true">
        <defs><linearGradient id="gold" x2="0" y2="1"><stop stop-color="#ffbf59" stop-opacity=".35"/>
        <stop offset="1" stop-color="#ffbf59" stop-opacity=".02"/></linearGradient></defs>
        <path d="{path} V100 H0 Z" fill="url(#gold)"/>
        <path d="{path}" fill="none" stroke="#ffd889" stroke-width="2.5" vector-effect="non-scaling-stroke"/>
        </svg>{"".join(targets)}</div>
        <div class="ticks"><span>{first:%d.%m}</span><span>{f'{last:%d.%m}' if days>1 else ''}</span></div>
        <output>{label}</output>{notice}
        <details><summary>Зачисления по дням</summary><div class="scroll"><table>
        <thead><tr><th>Дата</th><th>За день</th><th>Накоплено</th></tr></thead>
        <tbody>{"".join(reversed(rows))}</tbody></table></div></details>'''


def activity_chart(data):
    options = ['<option value="all">Все дни</option>']
    for day in reversed(data['by_day']):
        options.append(f'<option value="{day}">{datetime.fromisoformat(day):%d.%m.%Y}</option>')
    missing = data['summary']['starts'] - sum(data['hours'])
    notice = f'<p>Запуски без времени не показаны · {missing}</p>' if missing else ''
    values = json.dumps(dict(all=data['hours'], **data['by_day']))
    return f'''<section class="stat-card activity"><div class="line"><h3>Активность по часам</h3>
        <select id="stat-day" aria-label="День активности">{"".join(options)}</select></div>
        <small>Запуски партий · МСК</small>
        <div class="plot hour-plot"></div>
        <div class="ticks">{''.join(f'<span>{h:02d}</span>' for h in (0,4,8,12,16,20,23))}</div>
        <output></output>{notice}
        <script id="stat-hours" type="application/json">{values}</script></section>'''


STATS_STYLE = '''
.stats{margin-top:16px}.stats h2,.stats h3{margin:0}.stats h3{font-size:18px}
.stats h2 small{display:block;font-weight:400;font-size:13px;margin-top:5px}
.stats .line{overflow:visible}.stats dl dd{font-size:clamp(20px,4vw,27px);color:#f5eaff}
.stats .metric-note{font-size:14px;display:flex;flex-wrap:wrap;gap:8px 18px}.stats .stat-grid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:14px}
.stats .stat-card{background:#100b20bd;border:1px solid #ffffff15;border-radius:16px;padding:17px;min-width:0}
.stats .stat-card p{font-size:14px}.stat-card .line{min-height:36px}
.stats .fund{font-size:21px;color:#ffda8d}.stats .empty-chart{margin:30px 0}
.stats select{border:1px solid #bb8bff75;background:#32214e;color:inherit;padding:8px;font:inherit;font-size:14px;border-radius:9px}
.stats .plot{position:relative;display:flex;align-items:end;height:116px;margin:24px 0 0;overflow:visible;
background:linear-gradient(to bottom,#ffffff14 1px,transparent 1px) 0 0/100% 25%;border-bottom:1px solid #ffffff36}
.plot svg{position:absolute;inset:0;width:100%;height:100%;overflow:visible;pointer-events:none}
.stats .plot button{position:relative;min-width:0;flex:1;height:100%;background:none;border:0;padding:0;cursor:pointer}
.stats .plot button:hover,.stats .plot button:focus-visible{background:#ffffff0d;outline:1px solid #c297ff80}
.hour-plot button:after{content:'';position:absolute;bottom:0;left:11%;width:78%;height:var(--v);
background:linear-gradient(#d09bff,#7044e1);border-radius:4px 4px 0 0}
.hour-plot button.peak:after{background:linear-gradient(#7ff5eb,#578cff)}
.money-plot button:after{content:'';position:absolute;bottom:var(--v);left:50%;transform:translate(-50%,50%);
background:#ffde96;border-radius:50%;width:7px;height:7px;box-shadow:0 0 8px #f7af5f80}
.stats .plot button.selected:after{background:white;box-shadow:0 0 12px #dfbcff99}
.stats .ticks{display:flex;justify-content:space-between;font-size:12px;color:#b8a7d6;margin:8px 0}
.activity .ticks{display:grid;grid-template-columns:repeat(24,1fr);text-align:center}
.activity .ticks span{grid-column:span 4;text-align:left}.activity .ticks span:nth-child(6){grid-column:span 3}
.activity .ticks span:last-child{grid-column:span 1}
.stats output{display:block;color:#ecd9ff;line-height:1.55;font-size:14px;margin:12px 0}
.stats .active-row{display:flex;align-items:center;gap:12px;border-top:1px solid #ffffff17;padding:12px 0}
.active-row a{flex:1;overflow-wrap:anywhere;line-height:1.4}.active-row small{display:block}
.active-row b{min-width:44px;text-align:right}.stats .risk-strip{height:10px;border-radius:10px;display:flex;margin:16px 0;background:#ffffff0e}
.stats .risk-count{display:flex;align-items:center;gap:10px;padding:8px 0;font-size:14px}
.risk-count b{margin-left:auto}.risk-count i{height:10px;width:10px;border-radius:50%}
@media(max-width:760px){.stats .stat-grid{grid-template-columns:1fr}.stats .stat-card{padding:14px}
.stats .watch,.stats select{min-height:44px}.stats select{font-size:16px}}
'''


STATS_JS = '''
const hours = JSON.parse(document.getElementById('stat-hours').textContent);
const day = document.getElementById('stat-day');
const chart = document.querySelector('.hour-plot');
function highlight(bar) {
  const plot = bar.parentElement;
  plot.querySelector('.selected')?.classList.remove('selected');
  bar.classList.add('selected');
  plot.closest('section').querySelector('output').textContent = bar.getAttribute('aria-label');
}
function drawHours() {
  const values = hours[day.value];
  const peak = Math.max(...values);
  const total = values.reduce((n,value) => n + value, 0);
  chart.replaceChildren();
  values.forEach((value,i) => {
    const bar = document.createElement('button');
    bar.type = 'button';
    bar.style.setProperty('--v', peak ? (value*100/peak)+'%' : '0%');
    const hour = String(i).padStart(2,'0');
    bar.setAttribute('aria-label', hour+':00–'+hour+':59 · Запусков ' + value + ' из ' + total);
    bar.classList.toggle('peak', value===peak && peak>0);
    chart.append(bar);
  });
  const hour = String(values.indexOf(peak)).padStart(2,'0');
  chart.closest('section').querySelector('output').textContent = peak
    ? 'Пик ' + hour + ':00–' + hour + ':59 · Запусков ' + peak + ' из ' + total
    : 'Нет запусков с известным временем.';
}
day.addEventListener('change',drawHours);
drawHours();
for (const plot of document.querySelectorAll('.stats .plot')) {
  for (const event of ['pointerover','focusin','click']) {
    plot.addEventListener(event, e => { if(e.target.matches('button')) highlight(e.target); });
  }
}
'''


def tournament_stats():
    with db() as c:
        c.execute('BEGIN')
        now = time.time()
        data = tournament_data(c, now)
    summary = data['summary']
    disqualified = summary['finished'] - summary['valid'] - summary['voided']
    stamp = datetime.fromtimestamp(now, MOSCOW).strftime('%d.%m.%Y · %H:%M МСК')
    average = f'{summary["average"]:.1f}'.replace('.', ',') if summary['valid'] else '—'
    metrics = [('Запущено партий',summary['starts']), ('Завершено',summary['finished']),
               ('Средний счёт',average), ('Рекорд турнира',data['leader']['score'] if data['leader'] else '—')]
    cards = ''.join(f'<div><dt>{label}</dt><dd>{value}</dd></div>' for label,value in metrics)
    active = ''.join(f'''<div class="active-row"><small>{i}</small>
        <a href="/admin/player/{row['id']}">{replay_name(row)}
        <small>№{row['id']} · Завершено {row['finished']}</small></a>
        <b>{row['starts']}</b></div>''' for i,row in enumerate(data['active'],1))

    counts = data['risk_counts']
    reviewed = sum(counts)
    risk_summary = (f'С баллами для проверки · <b>{sum(counts[1:])} из {reviewed}</b>'
                    if reviewed else 'Нет доступных повторов завершённых партий.')
    categories = [('Без баллов','#635578'),('Низкий · 1–19','#ba91fb'),
                  ('Повышенный · 20–49','#ffcf7e'),('Высокий · 50–100','#ff849e')]
    strip = ''.join(f'<span style="background:{color};flex:{n}"></span>'
                    for (_,color),n in zip(categories,counts) if n)
    lines = ''.join(f'<div class="risk-count"><i style="background:{color}"></i>{label}<b>{n}</b></div>'
                    for (label,color),n in zip(categories,counts))
    return f'''<style>{STATS_STYLE}</style>
        <a href="/admin#cup">← Турнир NEON SNAKE</a>
        <section class="cup stats">
        <div class="line"><h2>Статистика турнира<small>Обновлено {stamp}</small></h2>
        <a class="watch" href="/admin/stats">Обновить</a></div>
        <dl>{cards}</dl>
        <p class="metric-note"><span>Игроков · {summary['players']}</span>
        <span>Без результата · {summary['starts']-summary['finished']}</span>
        <span>Аннулировано · {summary['voided']}</span>
        <span>Вне зачёта из-за дисквалификации · {disqualified}</span>
        <span>Зачтено · {summary['valid']}</span></p>
        <div class="stat-grid">
        <section class="stat-card"><div class="line"><h3>Призовой фонд</h3>
        <strong class="fund">{rub(data['fund'])}</strong></div>
        <small>Онлайн после комиссии · {rub(data['fund']-data['deferred'])}<br>
        Оплата после турнира · {rub(data['deferred'])} · По дням, МСК</small>{fund_chart(data)}</section>
        {activity_chart(data)}
        <section class="stat-card"><h3>Самые активные игроки</h3>
        <p>До 10 профилей по числу запусков. Нажми на имя, чтобы открыть историю партий.</p>
        {active or '<p>Пока никто не начал игру.</p>'}</section>
        <section class="stat-card"><h3>Античит</h3>
        <p>{risk_summary}</p>
        <div class="risk-strip" aria-hidden="true">{strip}</div>{lines}
        <p>Учтены завершённые партии с доступным повтором, включая аннулированные.
        Промежуточных записей · {data['partial']}. Оценка не доказывает нарушение.</p>
        <a class="watch" href="/admin/anticheat">Проверить партии →</a></section>
        </div>
        <details><summary>Как считаются показатели</summary>
        <p>Одна потраченная попытка — один запуск, даже при выходе из игры. В завершённых
        партиях есть итоговый счёт, включая ноль. Средний счёт рассчитан по зачтённым партиям
        без аннулированных результатов и дисквалифицированных игроков. Рекорд берётся из рейтинга.
        Старые рекорды без партии не влияют на среднее.</p>
        <p>График учитывает онлайн-платежи после комиссии и взносы с отсрочкой в день оформления.
        Расчёт с победителем повторно фонд не увеличивает. Нажми на точку или столбец для просмотра значений.
        Бесплатные игры сюда не входят.</p></details>
        </section><script>{STATS_JS}</script>'''


def cup_admin_html():
    with db() as c:
        c.execute('BEGIN')
        publication = publication_panel(c)
        winner = published_winner(c)
        requests = c.execute('''SELECT e.rowid AS id,e.key_hash,e.first,e.last,a.status,a.requested,
                                       f.cash,f.settled
                                FROM cup_cash_access a JOIN cup_entries e ON e.key_hash=a.entry
                                JOIN cup_funding f ON f.key_hash=a.entry
                                ORDER BY a.status='pending' DESC,f.cash-f.settled DESC,a.requested''').fetchall()
        players = c.execute('''
            SELECT e.rowid AS id,e.first,e.last,e.score,e.achieved,e.paid,
                   m.blocked,coalesce(m.excluded,0) AS excluded,coalesce(m.adjustment,0) AS adjustment,
                   a.flags,a.controls,a.steps,a.turns,a.direct,p.id AS replay_id,
                   coalesce(b.qty,0) bought, coalesce(r.n,0) spent, f.cash
            FROM cup_entries e
            JOIN cup_funding f ON f.key_hash=e.key_hash
            LEFT JOIN cup_controls m ON m.entry=e.key_hash
            LEFT JOIN (
                SELECT cr.entry,s.* FROM cup_rounds cr JOIN snake_review s ON s.run_id=cr.run_id
                WHERE s.finished=1 AND s.expires>?
            ) a ON a.entry=e.key_hash AND a.checked=e.achieved
            LEFT JOIN snake_replays p ON p.run_id=a.run_id
            LEFT JOIN (SELECT entry,sum(qty) qty FROM cup_orders
                       WHERE op IS NOT NULL GROUP BY entry) b ON b.entry=e.key_hash
            LEFT JOIN (SELECT entry,count(*) n FROM cup_rounds GROUP BY entry) r ON r.entry=e.key_hash
            ORDER BY coalesce(m.excluded,0),e.score DESC,e.achieved,e.rowid''', (time.time(),)).fetchall()
        flagged = c.execute('''
            SELECT s.*, p.id AS replay_id, cr.entry IS NOT NULL AS cup,
                   coalesce(e.first,r.first_key) AS first, coalesce(e.last,r.last_key) AS last
            FROM snake_review s
            LEFT JOIN snake_replays p ON p.run_id=s.run_id
            LEFT JOIN cup_rounds cr ON s.run_id=cr.run_id
            LEFT JOIN cup_entries e ON e.key_hash=cr.entry
            LEFT JOIN snake_runs r ON r.id=s.run_id
            WHERE s.flags!='[]' AND s.expires>?
            ORDER BY cup DESC,s.checked DESC LIMIT 100''', (time.time(),)).fetchall()
        payments = c.execute('''
            SELECT p.*,d.recorded,d.reason,coalesce(d.method,o.method) method,
                   e.first,e.last,o.qty
            FROM cup_payments p
            LEFT JOIN cup_payment_details d ON d.op=p.op
            LEFT JOIN cup_orders o ON o.label=p.label
            LEFT JOIN cup_entries e ON e.key_hash=o.entry OR (o.entry IS NULL AND e.label=p.label)
            ORDER BY p.rowid DESC''').fetchall()

    def name(row):
        return html.escape(' '.join(filter(None, (row['first'], row['last']))) or 'Неизвестный игрок')

    def stamp(value):
        if value is None:
            return 'Нет даты'
        return datetime.fromtimestamp(value, timezone(timedelta(hours=3))).strftime('%d.%m.%Y %H:%M:%S')

    def table(headers, rows, empty):
        if not rows:
            return f'<p>{empty}</p>'
        headings = ''.join(f'<th>{title}</th>' for title in headers)
        return (f'<div class="scroll"><table><thead><tr>{headings}</tr></thead>'
                f'<tbody>{"".join(rows)}</tbody></table></div>')

    player_rows = []
    for rank, player in enumerate(players, 1):
        score = player['score']
        place = rank if score is not None and not player['excluded'] else '—'
        record = score if score is not None else '—'
        achieved = stamp(player['achieved']) if score is not None else '—'
        bought, spent = player['bought'], player['spent']
        flags = ('<br>Блокировка' if player['blocked'] else '') + ('<br>Дисквалификация' if player['excluded'] else '')
        player_rows.append(f'''<tr><td>{place}</td><td>{name(player)} · №{player['id']}
            <span class="alert">{flags}</span><br><a class="watch" href="/admin/player/{player['id']}">Управление</a></td><td>{record}</td>
            <td>{bought}</td><td>{player['adjustment']:+d}</td><td>{spent}</td><td>{max(0,bought+player['adjustment']-spent)}</td>
            <td>{rub((player['paid'] or 0)+player['cash'])}</td><td>{achieved}</td>
            <td>{review_label(player) if score is not None else '—'}</td></tr>''')
    participants = table(['№','Игрок','Рекорд','Куплено','Вручную','Потрачено','Осталось','В фонд','Рекорд (МСК)','Античит рекорда'],
                         player_rows, 'Пока нет участников.')
    game_rows = [f'''<tr><td>{name(row)}</td><td>{"Турнир" if row["cup"] else "Обычная"}</td>
        <td>{row["score"]} · {"финиш" if row["finished"] else "промежуточно"}</td>
        <td>{review_label(row)}</td><td>{stamp(row["checked"])}</td></tr>''' for row in flagged]
    game_checks = table(['Игрок','Игра','Очки','Наблюдения','Проверка (МСК)'],
                        game_rows, 'Нет партий с пометками.')

    history, review = [], []
    methods = {'card':'ЮMoney', 'sbp':'СБП', 'demo':'Демо'}
    for payment in payments:
        gross, net = payment['gross'], payment['net']
        fee = rub(gross-net) if net <= gross else 'Проверить'
        method = methods.get(payment['method'], '—')
        info = f'''<td>{name(payment)}<code>{html.escape(payment['op'])}</code></td>'''
        date = stamp(payment['recorded'])
        if payment['accepted']:
            status = 'Зачислен'
            qty = payment['qty'] or '—'
        else:
            status = '<span class="alert">Проверить</span>'
            qty = 0
            reason = html.escape(payment['reason'] or 'Причина не записана')
            review.append(f'''<tr>{info}<td>{reason}</td><td>{rub(gross)}</td>
                <td>{rub(net)}</td><td>{method}</td><td>{date}</td></tr>''')
        history.append(f'''<tr>{info}<td>{status}</td><td>{qty}</td><td>{rub(gross)}</td>
            <td>{fee}</td><td>{rub(net)}</td><td>{method}</td><td>{date}</td></tr>''')
    checks = table(['Игрок / операция','Причина','Оплачено','Получено','Способ','Запись (МСК)'],
                   review, 'Нет операций для проверки.')
    transactions = table(['Игрок / операция','Статус','Попытки','Оплачено','Комиссия','Получено','Способ','Запись (МСК)'],
                         history, 'Пока нет платежей.')
    gross_total = sum(p['gross'] for p in payments)
    net_total = sum(p['net'] for p in payments)
    fees = rub(gross_total-net_total) if all(p['net']<=p['gross'] for p in payments) else 'Проверить суммы'
    pending = sum(p['net'] for p in payments if not p['accepted'])
    cash_rows = []
    waiting = due_total = deferred = settled = 0
    for r in requests:
        own = winner == r['key_hash']
        due = 0 if own else r['cash'] - r['settled']
        waiting += r['status']=='pending'
        due_total += due
        deferred += r['cash']
        settled += r['settled']
        due_text = 'Свой взнос победителя' if own and r['cash'] else rub(due)
        cash_rows.append(f'''<tr><td><a href="/admin/player/{r['id']}">{name(r)} · №{r['id']}</a></td>
            <td>{CASH_STATUS[r['status']]}</td><td>{rub(r['cash'])}</td><td>{rub(r['settled'])}</td>
            <td><strong>{due_text}</strong></td><td>{stamp(r['requested'])}</td></tr>''')
    cash_table = table(['Игрок','Отсрочка','В фонд','Передано','Осталось','Заявка (МСК)'],
                       cash_rows, 'Пока нет заявок.')
    metrics = [('Оплачено онлайн', rub(gross_total)), ('Комиссии', fees), ('Получено онлайн', rub(net_total)),
               ('Призовой фонд', rub(sum(p['paid'] or 0 for p in players)+deferred)),
               ('Участников со взносом', sum(bool(p['paid'] or p['cash']) for p in players)),
               ('Куплено попыток', sum(p['bought'] for p in players)),
               ('Потрачено', sum(p['spent'] for p in players)), ('На проверке', rub(pending))]
    cards = ''.join(f'<div><dt>{label}</dt><dd>{value}</dd></div>' for label,value in metrics)
    mode = ' · Демо' if CUP_DEMO else ''
    return f'''<section id="cup" class="cup"><h2>Турнир NEON SNAKE{mode}</h2>
        <p class="delete-actions"><a class="watch" href="/admin/stats">Статистика турнира</a>
        <a class="watch" href="/admin/anticheat">Античит · приоритет проверки</a>
        <a class="watch" href="/admin/journal">Журнал действий администратора</a></p>
        <dl>{cards}</dl>
        <p>Фонд включает зачисленные онлайн-платежи после комиссии и взносы с отсрочкой.
        В «Получено онлайн» также входят операции на проверке.</p>
        <details {"open" if waiting else ""}><summary>Оплата после турнира · Заявок на рассмотрении {waiting} · К передаче {rub(due_total)}</summary>
        <p>Оформлено на {rub(deferred)} · Передано победителю {rub(settled)}.
        Сверь номер профиля с игроком и нажми на его имя, чтобы одобрить заявку или отметить расчёт после объявления итогов.
        Победитель оставляет свой отсроченный взнос себе.</p>{cash_table}</details>
        {publication}
        <details {"open" if review else ""}><summary class="{"alert" if review else ""}">Проверить возврат · {len(review)}</summary>
        {checks}<p>Попытки за эти платежи не начислены. Сверь ID операции и статус возврата у провайдера. Автоматического возврата нет.</p></details>
        <details open><summary>Все профили · {len(players)}</summary>{participants}</details>
        <p><a class="watch" href="/admin/replays/cup">▶ Повторы турнира</a> ·
        <a href="/admin/replays">Все партии</a> · <a href="/admin/replays/flagged">С пометками</a></p>
        <details id="snake-review"><summary class="{"alert" if flagged else ""}">Античит · партии с пометками ({len(flagged)})</summary>
        <p>До 100 партий, сначала турнирные. Быстрый ввод — первая команда поворота за 25 мс от начала шага.
        Кратчайшие пути считаются без первого яблока. Пометка не доказывает нарушение и не меняет рейтинг.
        Перед выдачей приза проверь рекорд лидера в профилях.</p>{game_checks}</details>
        <details><summary>История платежей · {len(history)}</summary>
        <small>Новые операции сверху. Время записи на сервере указано по Москве. Для старых операций дата может отсутствовать.</small>
        {transactions}</details></section>'''


def journal_page(c, number, before):
    base = '/admin/journal'
    profiles = {}
    heading = '<h2>Журнал действий администратора</h2>'
    entry = None
    if number is not None:
        p = cup_player(c, number)
        if not p:
            return None
        profiles[number] = p
        entry = p['key_hash']
        heading = (f'{player_heading(p)}<p>Журнал действий · <a href="/admin/player/{number}">Управление</a>'
                   f' · <a href="{base}">Все игроки</a></p>')
        base += f'/player/{number}'

    where = 'AND a.entry=?' if entry is not None else ''
    params = (before, entry) if entry is not None else (before,)
    rows = c.execute(f'''SELECT a.*,e.rowid AS player_id,u.id AS cancellation
        FROM cup_admin_log a LEFT JOIN cup_entries e ON e.key_hash=a.entry
        LEFT JOIN cup_admin_log u ON u.undo_of=a.id
        WHERE a.id<? {where} ORDER BY a.id DESC LIMIT 26''', params).fetchall()
    items = []
    for row in rows[:25]:
        player_id = row['player_id']
        date = datetime.fromtimestamp(row['created'], timezone(timedelta(hours=3))).strftime('%d.%m.%Y %H:%M:%S')
        name = html.escape(row['player_name'])
        link = f'/admin/player/{player_id}'
        if player_id is not None:
            name = f'<a href="{link}">{name} · №{player_id}</a>'
            if number is None:
                name += f' · <a href="/admin/journal/player/{player_id}">История игрока</a>'
        title = LOG_ACTIONS[row['action']][1]
        control = ''
        if row['undo_of']:
            title = f'Отмена №{row["undo_of"]} · {title}'
        elif row['cancellation']:
            control = f'<small>Отменено действием №{row["cancellation"]}</small>'
        elif player_id is not None:
            if player_id not in profiles:
                profiles[player_id] = cup_player(c, player_id)
            p = profiles[player_id]
            warning = undo_warning(c, p, row)
            if warning:
                control = f'<small>{warning}</small>'
            else:
                token = delete_signature(link, sorted(p.items()), 'preview')
                control = player_form(token, 'Отменить действие', dict(action='undo', event=row['id']), target=link)
        items.append(f'''<article>
            <div class="line"><small>№{row["id"]} · {date} МСК · {"Игрок" if row["actor"]=="player" else html.escape(row["actor"])}</small></div>
            <h3>{title}</h3>{name}
            <p>{html.escape(row["description"])}</p>
            <p class="why"><b>Причина</b> · {html.escape(row["reason"])}</p>{control}</article>''')
    nav = []
    if len(rows) > 25:
        nav.append(f'<a class="watch" href="{base}/before/{rows[24]["id"]}">Следующие 25 →</a>')
    if before < 2**63-1:
        nav.append(f'<a href="{base}">К новым записям</a>')
    return f'''<a href="/admin#cup">← Турнир NEON SNAKE</a>
        <section class="cup manage journal">{heading}
        <p>Здесь видны ручные изменения профилей турнира. В каждой категории можно отменить
        последнее действующее решение. Отмена тоже попадёт в журнал.</p>
        {"".join(items) or "<p>Записей пока нет.</p>"}
        <div class="next">{"".join(nav)}</div></section>'''

class SiteRequest:
    def __init__(self, path, headers, body, client_ip='unknown'):
        self.path = path
        self.headers = headers
        self.body = body
        self.client_ip = client_ip

    def reply(self, code, body, ctype='text/plain; charset=utf-8', headers=None):
        if isinstance(body, str):
            body = body.encode('utf-8')
        response_headers = [
            ('Content-Type', ctype),
            ('Content-Length', str(len(body) if isinstance(body,bytes) else os.fstat(body.fileno()).st_size)),
            ('X-Content-Type-Options', 'nosniff'),
            ('Referrer-Policy', 'no-referrer'),
            ('Cache-Control', 'no-store'),
            ('X-Robots-Tag', 'noindex, nofollow'),
        ]
        response_headers.extend((headers or {}).items())
        return code, response_headers, body

    def backups(self, method):
        error = self.admin_error()
        if error is not None:
            return error
        back = f'<a href="{BACKUP_URL}">Вернуться к копиям</a>'
        try:
            if self.path == BACKUP_URL and method in ('GET','HEAD'):
                return self.admin_page('Резервные копии', backups_html())
            if method == 'POST' and self.path == BACKUP_URL:
                n = int(self.headers.get('Content-Length', 0))
                if (not 0 < n <= 256 or
                        self.headers.get('Content-Type','').split(';')[0] != 'application/x-www-form-urlencoded'):
                    raise ValueError()
                token, = parse_qs(self.body.read(n).decode(), max_num_fields=1, strict_parsing=True)['token']
                with db() as c:
                    c.execute('BEGIN IMMEDIATE')
                    if not hmac.compare_digest(token.encode(), backup_token(backup_files()).encode()):
                        return self.admin_page('Обнови страницу', f'<p>Форма устарела.</p>{back}',409)
                    save_backup('manual')
                return self.reply(303, '', headers={'Location':BACKUP_URL})
            name = self.path[len(BACKUP_URL)+1:]
            if method in ('GET','HEAD') and BACKUP_NAME.fullmatch(name):
                path = BACKUP_DIR / name
                if path in backup_files():
                    stream = path.open('rb')
                    return self.reply(200, stream, 'application/octet-stream',
                                      {'Content-Disposition':f'attachment; filename="{name}"',
                                       'X-Frame-Options':'DENY'})
            return self.reply(404, 'Not found')
        except (ValueError, KeyError):
            return self.reply(400, 'Invalid backup request')
        except (OSError, sqlite3.Error):
            return self.admin_page('Ошибка',f'<p>Не удалось открыть хранилище копий.</p>{back}',503)


    def dispatch(self, method):
        if method not in ('GET','HEAD','POST'):
            return self.reply(405, 'Method not allowed', headers={'Allow': 'GET, HEAD, POST'})
        daily_backup()
        try:
            if self.path == BACKUP_URL or self.path.startswith(BACKUP_URL+'/'):
                return self.backups(method)
            return self.post() if method == 'POST' else self.get()
        except BackupError as error:
            return self.admin_page('Ошибка резервного копирования',
                f'<p>{html.escape(str(error))} Изменения не применены.</p><a href="{BACKUP_URL}">К резервным копиям</a>',503)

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
        auth = self.headers.get('Authorization', '')
        client = hmac.new(ADMIN.encode(), b'admin-ip:' + self.client_ip.encode(), 'sha256').hexdigest()
        try:
            with db() as c:
                # Serialize the check and update across concurrent WSGI workers.
                c.execute('BEGIN IMMEDIATE')
                now = time.time()
                count, last = c.execute(
                    'SELECT count(*), max(failed) FROM admin_failures WHERE client=?', (client,)
                ).fetchone()
                if count >= ADMIN_FAILURE_LIMIT and last + ADMIN_WINDOW > now:
                    return self.admin_locked(ceil(last + ADMIN_WINDOW - now))
                # Keep all three rows of a locked client until the latest failure expires.
                c.execute('DELETE FROM admin_failures WHERE failed<=?', (now - 2 * ADMIN_WINDOW,))
                c.execute('DELETE FROM admin_failures WHERE client=? AND failed<=?',
                          (client, now - ADMIN_WINDOW))
                if auth:
                    expected = b'Basic ' + base64.b64encode(('admin:' + ADMIN).encode())
                    if hmac.compare_digest(auth.encode(), expected):
                        c.execute('DELETE FROM admin_failures WHERE client=?', (client,))
                        return None
                    c.execute('INSERT INTO admin_failures VALUES (?,?)', (client, now))
                    if c.execute('SELECT count(*) FROM admin_failures WHERE client=?',
                                 (client,)).fetchone()[0] >= ADMIN_FAILURE_LIMIT:
                        return self.admin_locked(ADMIN_WINDOW)
        except sqlite3.Error:
            return self.reply(503, 'Вход временно недоступен.', 'text/plain; charset=utf-8')
        return self.reply(401, 'Admin login required.', headers={'WWW-Authenticate': 'Basic realm="Birthday admin"'})

    def admin_locked(self, seconds):
        return self.reply(429, f'Три ошибки входа. Попробуй снова через {ceil(seconds / 60)} мин.',
                          'text/plain; charset=utf-8', {'Retry-After': str(seconds)})

    def admin_page(self, title, content, status=200):
        body = f'''<!doctype html>
<html lang="ru"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width"><title>{title}</title>
<style>{ADMIN_STYLE}</style></head>
<body>{content}</body></html>'''
        return self.reply(status, body, 'text/html; charset=utf-8', {'X-Frame-Options': 'DENY'})

    def manage_player(self, number, post=False):
        error = self.admin_error()
        if error is not None:
            return error
        back = f'<a href="{self.path}">Вернуться к игроку</a>'
        try:
            if post:
                size = int(self.headers.get('Content-Length', 0))
                if (not 0 < size <= 4096 or
                        self.headers.get('Content-Type','').split(';')[0] != 'application/x-www-form-urlencoded'):
                    raise ValueError()
                raw = parse_qs(self.body.read(size).decode(), keep_blank_values=True,
                               max_num_fields=6, strict_parsing=True, errors='strict')
                if any(len(values) != 1 for values in raw.values()):
                    raise ValueError()
                fields = {key: values[0] for key,values in raw.items()}
                step, token = fields.pop('step'), fields.pop('token')
                if step not in ('preview','apply'):
                    raise ValueError()
                if step == 'apply':
                    reason = ' '.join(fields.pop('reason', '').split())
                    if not 1 <= len(reason) <= 240 or not reason.isprintable():
                        return self.admin_page('Укажите причину',
                            f'<p>Укажи причину действия от 1 до 240 символов.</p>{back}',400)
            with db() as c:
                c.execute('BEGIN IMMEDIATE' if post and step == 'apply' else 'BEGIN')
                p = cup_player(c, number)
                if not p:
                    return self.admin_page('Нет профиля','<a href="/admin#cup">Профиль не найден. К турниру</a>',404)
                # The confirmation covers both the exact change and the current player state.
                state = sorted(p.items())
                preview = delete_signature(self.path, state, 'preview')
                if not post:
                    return self.admin_page('Управление игроком', player_page(c, p, preview))
                confirm = delete_signature(self.path, state + sorted(fields.items()), 'apply')
                if not hmac.compare_digest(token.encode(), (preview if step == 'preview' else confirm).encode()):
                    return self.admin_page('Обновите данные',
                        f'<p>Форма устарела или изменена. Действие не выполнено.</p>{back}',409)
                change, query, args, inverse, undo = player_change(c, p, fields.copy())
                action = undo['action'] if undo else fields['action']
                category, title = LOG_ACTIONS[action]
                if undo:
                    title = f'Отмена действия №{undo["id"]} · {title}'
                if step == 'preview':
                    reason_input = '''<label class="reason">Причина для журнала
                        <input required name="reason" maxlength="240" autocomplete="off"
                               placeholder="Видна только в админке"></label>'''
                    label = 'Подтвердить отмену' if undo else 'Подтвердить'
                    if action == 'delete':
                        label = 'Подтвердить удаление профиля'
                    form = player_form(confirm, label, fields, reason_input, step='apply', danger=action=='delete')
                    cancel = f'/admin/journal/player/{number}' if undo else self.path
                    return self.admin_page('Подтверждение', f'''<section class="cup manage">
                        {player_heading(p)}<h3>{title}</h3><p>{html.escape(change)}</p>
                        {form}<p><a href="{cancel}">Вернуться без изменений</a></p></section>''')
                entry = p['key_hash']
                save_backup('before')
                if action == 'delete':
                    # Isolate old orders and undo history if the same browser joins again.
                    archive = 'deleted:' + secrets.token_hex(16)
                    c.execute('UPDATE cup_orders SET entry=? WHERE entry=?', (archive, entry))
                    c.execute('UPDATE cup_admin_log SET entry=? WHERE entry=?', (archive, entry))
                    c.execute('DELETE FROM cup_controls WHERE entry=?', (entry,))
                    c.execute('DELETE FROM cup_cash_access WHERE entry=?', (entry,))
                    change = f"Удалён профиль №{number}. Остаток попыток до удаления: {p['left']}."
                    entry = archive
                else:
                    c.execute('''INSERT INTO cup_controls(entry,revision) VALUES(?,1)
                                 ON CONFLICT(entry) DO UPDATE SET revision=revision+1''', (entry,))
                if undo and action == 'reset':
                    if c.executemany(query, args).rowcount != len(args):
                        raise ValueError()
                elif not c.execute(query, args).rowcount:
                    raise ValueError()
                if category == 'results':
                    recalculate_best(c, entry)
                # The log and player update commit together, including reversals.
                c.execute('''INSERT INTO cup_admin_log
                    (entry,player_name,created,actor,action,category,description,reason,inverse,undo_of)
                    VALUES(?,?,?,'admin',?,?,?,?,?,?)''',
                    (entry, f"{p['first']} {p['last']}", time.time(), action, category, change, reason,
                     None if inverse is None or undo else json.dumps(inverse), undo['id'] if undo else None))
            destination = f'/admin/journal/player/{number}' if undo else self.path
            if action == 'delete':
                destination = '/admin#cup'
            return self.reply(303, '', headers={'Location': destination})
        except (KeyError, ValueError):
            return self.admin_page('Проверьте данные',f'<p>Проверьте действие, имя или число попыток.</p>{back}',400)
        except sqlite3.Error:
            return self.admin_page('Ошибка',f'<p>База временно недоступна. Обновите данные.</p>{back}',503)

    def get(self):
        path = self.path
        if path == '/admin/stats':
            error = self.admin_error()
            if error is not None:
                return error
            return self.admin_page('Статистика турнира', tournament_stats())
        if path == '/admin/anticheat':
            error = self.admin_error()
            if error is not None:
                return error
            return self.admin_page('Античит NEON SNAKE', review_queue())
        journal = re.fullmatch(r'/admin/journal(?:/player/([1-9][0-9]{0,17}))?(?:/before/([1-9][0-9]{0,17}))?', path)
        if journal:
            error = self.admin_error()
            if error is not None:
                return error
            with db() as c:
                c.execute('BEGIN')
                content = journal_page(c, int(journal[1]) if journal[1] else None,
                                       int(journal[2]) if journal[2] else 2**63-1)
            if content is None:
                return self.admin_page('Нет профиля','<a href="/admin#cup">Профиль не найден. К турниру</a>',404)
            return self.admin_page('Журнал действий', content)
        player = re.fullmatch(r'/admin/player/([1-9][0-9]{0,17})', path)
        if player:
            return self.manage_player(int(player[1]))
        archive = re.fullmatch(r'/admin/replays(?:/(all|cup|flagged)(?:/([0-9]{1,18}))?)?', path)
        replay = re.fullmatch(r'/admin/replay/([0-9]{1,18})', path)
        if archive or replay:
            error = self.admin_error()
            if error is not None:
                return error
            if archive:
                content = replay_archive(archive[1] or 'all', int(archive[2]) if archive[2] else 2**63-1)
                return self.admin_page('Повторы NEON SNAKE', content)
            content = replay_detail(int(replay[1]))
            if content is None:
                return self.admin_page('Повтор недоступен',
                    '<p>Запись не найдена или срок хранения истёк.</p><a href="/admin/replays">Все повторы</a>',404)
            return self.admin_page('Повтор NEON SNAKE', content)
        if path == CUP_API:
            return self.reply(200,json.dumps(dict(enabled=CUP_ENABLED)), 'application/json')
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
                    audits = {r['record_at']: r for r in c.execute('''
                        SELECT a.*,p.id AS replay_id FROM snake_review a JOIN snake_scores s
                        ON s.achieved_at=a.record_at LEFT JOIN snake_replays p ON p.run_id=a.run_id
                        WHERE a.expires>?''', (time.time(),))}
            if path.endswith('.csv'):
                s=io.StringIO(); w=csv.writer(s); w.writerow(['Имя','Фамилия','Статус','Прибытие','Обновлено UTC'])
                def safe(v): return "'"+v if v.startswith(('=','+','-','@','\t','\r','\n')) else v
                for r in rows: w.writerow([safe(r['first_name']),safe(r['last_name']),STATUS_NAMES[r['status']],r['arrival'],r['updated']])
                return self.reply(200,s.getvalue().encode('utf-8-sig'),'text/csv; charset=utf-8',{'Content-Disposition':'attachment; filename=guests.csv'})
            esc = html.escape
            counts = ' · '.join(
                f'{name}: {sum(row["status"] == key for row in rows)}' for key, name in STATUS_NAMES.items()
            )
            cup_html = cup_admin_html()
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
                    f'<td>{row["score"]}</td><td>{esc(row["achieved_at"])}</td>'
                    f'<td>{review_label(audits.get(row["achieved_at"]))}</td><td>{action}</td></tr>'
                )
            score_body = ''.join(score_rows) or '<tr><td colspan="6">Пока нет рекордов.</td></tr>'
            return self.admin_page('Список гостей', f'''<h1>Гостевой список</h1><p>{counts}</p>
<p><a href="/admin/export.csv">Скачать CSV</a> · <a href="/">Сайт</a> · <a href="#cup">Турнир NEON SNAKE</a> · <a href="/admin/replays">Повторы игр</a> · <a href="{BACKUP_URL}">Резервные копии</a></p>
{'<p style="color:#ffb5c3">Не удалось создать ежедневную копию. Проверь свободное место.</p>' if _retry_after else ''}
<div><table><thead><tr><th>Фамилия</th><th>Имя</th><th>Статус</th><th>Прибытие</th><th>Обновлено (UTC)</th><th>Действие</th></tr></thead><tbody>{trs}</tbody></table></div>
<h2>Музыкальные заявки</h2>
<div><table><thead><tr><th>Трек</th><th>Ссылка</th><th>Караоке</th><th>Добавлено (UTC)</th><th>Действие</th></tr></thead><tbody>{track_body}</tbody></table></div>
{cup_html}<h2>Рекорды NEON SNAKE</h2>
<div><table><thead><tr><th>Место</th><th>Игрок</th><th>Очки</th><th>Установлен (UTC)</th><th>Античит</th><th>Действие</th></tr></thead><tbody>{score_body}</tbody></table></div>''')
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
                    save_backup('before')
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

    def set_publication(self):
        error = self.admin_error()
        if error is not None:
            return error
        back = '<a href="/admin#cup-leaders">Вернуться к лидерам</a>'
        try:
            n = int(self.headers.get('Content-Length', 0))
            if (not 0 < n <= 512 or
                    self.headers.get('Content-Type','').split(';')[0] != 'application/x-www-form-urlencoded'):
                raise ValueError()
            fields = parse_qs(self.body.read(n).decode(), keep_blank_values=True,
                              strict_parsing=True, errors='strict', max_num_fields=2)
            action, = fields['action']
            token, = fields['token']
            with db() as c:
                c.execute('BEGIN IMMEDIATE')
                revision, paused = publication_state(c)
                now = time.time()
                if now < CUP_END:
                    allowed = ('resume',) if paused else ('pause',)
                else:
                    allowed = ('publish','confirm') if paused else ()
                leaders = c.execute(CUP_STANDINGS + ' LIMIT 3').fetchall() if action in ('publish','confirm') else []
                signed = publication_token(revision, action, leaders if action == 'confirm' else ())
                if action not in allowed or not hmac.compare_digest(token.encode(), signed.encode()):
                    return self.admin_page('Обновите данные',
                        f'<p>Состояние турнира или состав лидеров изменились. Действие не выполнено.</p>{back}',409)
                if action == 'publish':
                    return self.admin_page('Проверка итогов', f'''<section class="cup podium-admin">
                        <h2>Опубликовать итоги турнира?</h2>
                        <p>Победитель и полная таблица станут видны всем. Снова скрыть их будет нельзя.</p>
                        {finalist_cards(c, leaders, now)}
                        <p>Весь фонд получает игрок на первом месте.</p>
                        <div class="delete-actions">{publication_form(revision,'confirm',leaders)}{back}</div>
                        </section>''')
                save_backup('before')
                c.execute('INSERT INTO cup_publication(deadline,changed,action) VALUES(?,?,?)',
                          (CUP_END,now,'publish' if action=='confirm' else action))
            return self.reply(303, '', headers={'Location':'/admin#cup-leaders'})
        except (KeyError, ValueError):
            return self.admin_page('Ошибка формы',f'<p>Проверь данные формы.</p>{back}',400)
        except sqlite3.Error:
            return self.admin_page('Ошибка',f'<p>Не удалось сохранить настройку публикации.</p>{back}',503)

    def post(self):
        path = self.path
        if path == PUBLICATION_PATH:
            return self.set_publication()
        player = re.fullmatch(r'/admin/player/([1-9][0-9]{0,17})', path)
        if player:
            return self.manage_player(int(player[1]), post=True)
        if path in DELETE_ID_FIELDS:
            return self.delete_record()
        if path == '/api/yookassa':
            if not CUP_ENABLED or not SBP_ENABLED or CUP_DEMO: return self.reply(404,'Not found')
            try:
                n = int(self.headers.get('Content-Length',0))
                if not 0<n<=32768: raise ValueError()
                event = json.loads(self.body.read(n))
                if event['event']=='payment.succeeded':
                    confirm_sbp(event['object']['id'])
                return self.reply(200,'OK')
            except (KeyError,ValueError,TypeError,RecursionError):
                return self.reply(400,'Invalid notification')
            except (OSError, sqlite3.Error):
                return self.reply(503,'Retry')
        if path == '/api/yoomoney':
            try:
                n = int(self.headers.get('Content-Length',0))
                # Connectivity probe only. No payment processing or database writes.
                if not CUP_ENABLED and 0 <= n <= 16384:
                    raw = self.body.read(n)
                    fields = parse_qs(raw.decode(), keep_blank_values=True, max_num_fields=40)
                    if not raw or fields.get('test_notification') == ['true']:
                        return self.reply(200, 'Test only')
                    return self.reply(404, 'Not found')
                if not 0<n<=16384 or self.headers.get('Content-Type','').split(';')[0]!='application/x-www-form-urlencoded':
                    raise ValueError()
                cup_notify(self.body.read(n))
                return self.reply(200,'OK')
            except (ValueError,TypeError,KeyError):
                return self.reply(400,'Invalid notification')
            except sqlite3.Error:
                return self.reply(503,'Retry')
        if path == CUP_API and not CUP_ENABLED: return self.reply(404,'Not found')
        if path not in ('/api/rsvp', '/api/track-requests', SCORES_API, START_API, FOOD_API, CUP_API): return self.reply(404,'Not found')
        if self.headers.get('Content-Type','').split(';')[0]!='application/json': return self.reply(415,'Expected JSON')
        try:
            n = int(self.headers.get('Content-Length', 0))
            max_size = {SCORES_API: 65536, FOOD_API: 65536, '/api/track-requests': 16384}.get(path, 4096)
            if not 0 < n <= max_size:
                raise ValueError('Invalid request length')
            data = json.loads(self.body.read(n))
            if not isinstance(data, dict):
                raise ValueError('Expected JSON object')
            if path == CUP_API:
                return self.reply(200,json.dumps(cup_status(data)), 'application/json')
            if path in (START_API, FOOD_API, SCORES_API):
                result = start_snake(data) if path == START_API else verify_snake(data, checkpoint=path == FOOD_API)
                return self.reply(200, json.dumps(result), 'application/json')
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
        except StartLimit:
            return self.reply(429, '{"ok":false}', 'application/json')
        except (ValueError, TypeError, KeyError, AttributeError, AssertionError, RecursionError):
            return self.reply(400, '{"ok":false}', 'application/json')
        except (OSError, sqlite3.Error):
            return self.reply(503, '{"ok":false}', 'application/json')


class Handler(BaseHTTPRequestHandler):
    def respond(self):
        path = urlsplit(self.path).path
        if path.startswith('/assets/'):
            path = unquote(path)
        request = SiteRequest(path, self.headers, self.rfile, self.client_address[0])
        code, headers, body = request.dispatch(self.command)
        self.send_response(code)
        for name, value in headers:
            self.send_header(name, value)
        self.end_headers()
        if hasattr(body, 'read'):
            with body:
                if self.command != 'HEAD':
                    for block in FileWrapper(body, 65536):
                        self.wfile.write(block)
        elif self.command != 'HEAD':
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
    # PythonAnywhere's load balancer sets X-Real-IP. Never use X-Forwarded-For here.
    client_ip = environ.get('HTTP_X_REAL_IP') or environ.get('REMOTE_ADDR') or 'unknown'
    path = environ.get('PATH_INFO', '/')
    if path.startswith('/assets/') and not path.isascii():
        # WSGI represents the URL's UTF-8 bytes as a Latin-1 string.
        try:
            path = path.encode('latin-1').decode('utf-8')
        except UnicodeError:
            pass
    request = SiteRequest(path, headers, environ['wsgi.input'], client_ip)
    code, response_headers, body = request.dispatch(method)
    start_response(f'{code} {HTTPStatus(code).phrase}', response_headers)
    if hasattr(body, 'read'):
        if method == 'HEAD':
            body.close()
            return []
        return FileWrapper(body, 65536)
    return [] if method == 'HEAD' else [body]


if __name__=='__main__':
    port=int(os.environ.get('PORT','8000')); print(f'Birthday site: http://localhost:{port}',flush=True); ThreadingHTTPServer(('0.0.0.0',port),Handler).serve_forever()
