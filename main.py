import os, re, json, sqlite3, time
from html.parser import HTMLParser
from urllib.parse import urljoin, urlsplit, urlencode
from urllib.request import urlopen, Request
from urllib.error import HTTPError, URLError
from pathlib import Path

ROOT = Path(__file__).resolve().parent

class Topics(HTMLParser):
    def __init__(self, base):
        super().__init__()
        self.base = base
        self.rows = {}
        self.depth = self.title = 0
        self.link = None
        self.empty = False

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        classes = (a.get('class') or '').split()
        if 'structItem--thread' in classes:
            self.author = a.get('data-author') or ''
            self.depth = 1
            self.title = 0
        elif self.depth and tag == 'div':
            self.depth += 1
            if 'structItem-title' in classes:
                self.title = self.depth
        if self.title and tag == 'a':
            url = urljoin(self.base, a.get('href') or '')
            match = re.search(r'/threads/(?:[^/?#]*\.)?(\d+)(?:[/?#]|$)', url)
            if match and urlsplit(url).netloc == urlsplit(self.base).netloc and url.startswith('https://'):
                self.link = (int(match[1]), url)
                self.parts = []

    def handle_data(self, s):
        if self.link:
            self.parts.append(s)
        if re.search('нет тем для отображения|здесь пока нет тем|there are no threads to display', s, re.I):
            self.empty = True

    def handle_endtag(self, tag):
        if tag == 'a' and self.link:
            key, url = self.link
            name = ' '.join(''.join(self.parts).split())
            if name:
                self.rows[key] = (name, self.author, url)
            self.link = None
        if tag == 'div' and self.depth:
            if self.depth == self.title:
                self.title = 0
            self.depth -= 1

def read_forum(url):
    req = Request(url + '?order=post_date&direction=desc', headers={'User-Agent':'TripllcateForumNotifier/1.0'})
    with urlopen(req, timeout=15) as response:
        p = Topics(response.url)
        p.feed(response.read(5000000).decode('utf-8','replace'))
        p.close()
    if not p.rows and not p.empty:
        raise ValueError('Не вижу список тем. Проверьте ссылку и доступ без входа.')
    return p.rows

def sync(db, section, rows, send):
    db.execute('CREATE TABLE IF NOT EXISTS state (section TEXT PRIMARY KEY, last INTEGER)')
    db.execute('CREATE TABLE IF NOT EXISTS queue (section TEXT, id INTEGER, data TEXT, PRIMARY KEY(section,id))')
    old = db.execute('SELECT last FROM state WHERE section=?',(section,)).fetchone()
    with db:
        if old:
            for key in sorted(rows):
                if key > old[0]:
                    db.execute('INSERT OR IGNORE INTO queue VALUES(?,?,?)',(section,key,json.dumps(rows[key])))
        db.execute('INSERT OR REPLACE INTO state VALUES(?,?)',(section,max([old[0] if old else 0,*rows])))
    for key, data in db.execute('SELECT id,data FROM queue WHERE section=? ORDER BY id',(section,)).fetchall():
        name, author, url = json.loads(data)
        send('🔔 Новая тема\n\n' + name[:500] + ('\n👤 ' + author[:120] if author else ''), url)
        with db:
            db.execute('DELETE FROM queue WHERE section=? AND id=?',(section,key))
        time.sleep(1.1)

import hashlib, sys

def vk(method, **params):
    params.update(access_token=TOKEN, v='5.199')
    with urlopen('https://api.vk.com/method/' + method, urlencode(params).encode(), timeout=20) as r:
        result = json.load(r)
    if 'error' in result:
        e = result['error']
        raise ValueError(f"ВК {e['error_code']} — {e['error_msg'].replace(TOKEN, '***')}")
    return result['response']

def list_chats():
    choices = {}
    for item in vk('messages.getConversations',count=200)['items']:
        c = item['conversation']
        if c['peer']['type']=='chat':
            choices[c['peer']['id']] = c.get('chat_settings',{}).get('title','Беседа')
    for peer, title in choices.items():
        print("VK_PEER_ID =", peer, repr(title), flush=True)
    if not choices:
        raise ValueError('Добавьте сообщество в беседу, разрешите доступ к сообщениям и напишите там любое сообщение.')
def send(message, url):
    rid = int(hashlib.sha256(f'{PEER}:{url}'.encode()).hexdigest()[:7],16) or 1
    vk('messages.send',peer_id=PEER,random_id=rid,message=message+'\n\n'+url,dont_parse_links=1)

def load_env():
    path = ROOT / ".env"
    if not path.is_file():
        return
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        key, sep, value = line.partition("=")
        key, value = key.strip(), value.strip()
        if sep and key in {"VK_TOKEN","VK_PEER_ID","INTERVAL","VK_TEST","DATA_DIR"}:
            if len(value)>=2 and value[0] == value[-1] and value[0] in ("'", '"'):
                value = value[1:-1]
            if value and not os.getenv(key, "").strip():
                os.environ[key] = value

def run():
    load_env()
    global TOKEN, PEER
    TOKEN = os.getenv("VK_TOKEN", "").strip()
    if not TOKEN:
        raise ValueError("Добавьте VK_TOKEN в .env или в переменные окружения BotHost и перезапустите бота.")
    raw = os.getenv("VK_PEER_ID", "").strip()
    if not raw:
        print("Режим настройки. Укажите VK_PEER_ID и перезапустите бота. Рассылка отключена.", flush=True)
        while True:
            try:
                list_chats()
            except (OSError, ValueError, KeyError) as e:
                print("Список бесед недоступен:", e, flush=True)
            time.sleep(120)
    if not raw.isdecimal() or int(raw) <= 2000000000:
        raise ValueError("Укажите числовой VK_PEER_ID беседы из логов.")
    PEER = int(raw)
    folder = Path(os.getenv("DATA_DIR") or "/app/data")
    folder.mkdir(parents=True, exist_ok=True)
    print("Arizona SWAG | Раздел 22 | База", folder / "state.db", flush=True)
    url = 'https://forum.arizona-swag.com/forums/22/'
    section = str(PEER)+url
    db = sqlite3.connect(folder / 'state.db')
    interval = max(10,int(os.getenv('INTERVAL','15')))
    wait = interval
    test = os.getenv("VK_TEST", "").strip()
    db.execute("CREATE TABLE IF NOT EXISTS tests (peer INTEGER PRIMARY KEY, code TEXT)")
    while True:
        try:
            if test and test != "0":
                if db.execute("SELECT code FROM tests WHERE peer=?", (PEER,)).fetchone() != (test,):
                    send("✅ Arizona SWAG | Проверка связи с беседой", url + "#test-" + hashlib.sha256(test.encode()).hexdigest()[:10])
                    with db:
                        db.execute("INSERT OR REPLACE INTO tests VALUES(?,?)", (PEER,test))
                    print("ВК принял тестовое сообщение.", flush=True)
                test = ""
            rows = read_forum(url)
            sync(db,section,rows,send)
            print(time.strftime('%H:%M:%S'), 'Проверено тем:', len(rows), flush=True)
            wait = interval
        except (URLError, OSError, ValueError, KeyError) as e:
            wait = max(interval,min(wait*2,600))
            if isinstance(e, HTTPError) and e.code in (403,429):
                wait = max(wait,300)
            print('Ошибка:',e,'Повтор через',wait,'сек.',flush=True)
        time.sleep(wait)

if __name__ == '__main__':
    try:
        run()
    except KeyboardInterrupt:
        pass
    except (ValueError, OSError, KeyError) as e:
        sys.exit(str(e))
