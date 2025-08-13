
import os, sqlite3, re, hashlib, random, threading
from datetime import datetime
from urllib.parse import urlparse
from flask import Flask, render_template, request, abort, Response
import feedparser
from bs4 import BeautifulSoup
from slugify import slugify

APP_TITLE = os.getenv("SITE_NAME", "Daily Pulse")
APP_TAGLINE = os.getenv("SITE_TAGLINE", "Fresh headlines, simplified")
ADMIN_TOKEN = os.getenv("ADMIN_TOKEN", "changeme")
BASE_URL = os.getenv("BASE_URL", "")

DB_NAME = "news.db"
RSS_SOURCES = [("World","https://feeds.bbci.co.uk/news/world/rss.xml")]

app = Flask(__name__)

# --------- DB helpers ---------
def get_db():
    conn = sqlite3.connect(DB_NAME)
    conn.row_factory = sqlite3.Row
    return conn

def init_db():
    conn = get_db()
    c = conn.cursor()
    c.execute("""CREATE TABLE IF NOT EXISTS articles (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        slug TEXT UNIQUE,
        title TEXT,
        category TEXT,
        summary TEXT,
        body TEXT,
        source_url TEXT,
        source_name TEXT,
        published_at TEXT,
        created_at TEXT,
        content_hash TEXT
    )""")
    conn.commit()
    conn.close()

# --------- rewrite helpers ---------
def clean_html(text):
    if not text: return ""
    soup = BeautifulSoup(text,"html.parser")
    return soup.get_text(" ",strip=True)

def normalize_spaces(s):
    return re.sub(r"\s+"," ",s or "").strip()

def split_sentences(s):
    parts = re.split(r"(?<=[.!?])\s+", s)
    return [p.strip() for p in parts if p.strip()]

def synonym_swap(s):
    _SYNONYMS = [(r"\breportedly\b","is said to")]
    out = s
    for pat, rep in _SYNONYMS:
        out = re.sub(pat, rep, out, flags=re.IGNORECASE)
    return out

def light_paraphrase(text):
    sents = split_sentences(text)
    if len(sents)>2:
        middle = sents[1:-1]
        random.shuffle(middle)
        sents = [sents[0], *middle, sents[-1]]
    return " ".join([synonym_swap(x) for x in sents])

def rewrite_text(title, summary):
    summary = normalize_spaces(clean_html(summary)) or title
    return light_paraphrase(summary)

def canonical_hash(title, link):
    base = f"{normalize_spaces(title)}|{urlparse(link).netloc}"
    return hashlib.sha256(base.encode("utf-8")).hexdigest()

def fetch_once():
    conn = get_db(); c = conn.cursor()
    inserted = 0
    for category, feed_url in RSS_SOURCES:
        feed = feedparser.parse(feed_url)
        for e in feed.entries[:5]:
            title = normalize_spaces(getattr(e,"title","").strip())
            link = getattr(e,"link","")
            if not title or not link: continue
            summary = normalize_spaces(clean_html(getattr(e,"summary", "")))
            ch = canonical_hash(title, link)
            c.execute("SELECT id FROM articles WHERE content_hash=?",(ch,))
            if c.fetchone(): continue
            body = rewrite_text(title, summary)
            slug = slugify(title)[:70]
            created = datetime.utcnow().isoformat()
            c.execute("""INSERT INTO articles (slug,title,category,summary,body,source_url,source_name,published_at,created_at,content_hash)
                         VALUES (?,?,?,?,?,?,?,?,?,?)""",
                      (slug,title,category,summary,body,link,urlparse(link).netloc,None,created,ch))
            inserted+=1
    conn.commit(); conn.close()
    return inserted

# --------- once-only init for Flask 3.x ---------
_init_lock = threading.Lock()
_init_done = False

@app.before_request
def _ensure_db_once():
    global _init_done
    if _init_done: return
    with _init_lock:
        if not _init_done:
            init_db()
            _init_done = True

# --------- routes ---------
@app.route("/")
def home():
    conn = get_db(); c = conn.cursor()
    c.execute("SELECT slug,title FROM articles ORDER BY created_at DESC LIMIT 10")
    items = c.fetchall(); conn.close()
    return render_template("index.html", items=items, title=APP_TITLE, tagline=APP_TAGLINE)

@app.route("/article/<slug>")
def article(slug):
    conn = get_db(); c = conn.cursor()
    c.execute("SELECT * FROM articles WHERE slug=?",(slug,))
    row = c.fetchone(); conn.close()
    if not row: abort(404)
    return render_template("article.html", a=row, title=row["title"], tagline=APP_TAGLINE)

@app.route("/cron/fetch")
def cron_fetch():
    token = request.args.get("token")
    if token != ADMIN_TOKEN: abort(403)
    inserted = fetch_once()
    return {"inserted": inserted}
