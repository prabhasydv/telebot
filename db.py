import os, sqlite3, argparse, datetime, json
from pathlib import Path
from dotenv import load_dotenv
load_dotenv()
DB_URL = os.getenv("DATABASE_URL", "sqlite:///casebot.db")
DB_PATH = DB_URL.replace("sqlite:///", "")
def connect():
    conn = sqlite3.connect(DB_PATH); conn.row_factory = sqlite3.Row; conn.execute("PRAGMA foreign_keys = ON;"); return conn
def init_db():
    with open(Path(__file__).parent/"schema.sql","r",encoding="utf-8") as f: schema_sql=f.read()
    conn=connect(); conn.executescript(schema_sql); conn.commit(); migrate(conn); conn.close(); print("DB ready", DB_PATH)
def table_cols(conn, table): return [r["name"] for r in conn.execute(f"PRAGMA table_info({table});").fetchall()]
def migrate(conn):
    cols = table_cols(conn,"cases")
    for col,sql in {"claim_id":"ALTER TABLE cases ADD COLUMN claim_id TEXT",
                    "date_received":"ALTER TABLE cases ADD COLUMN date_received TEXT",
                    "incident_date":"ALTER TABLE cases ADD COLUMN incident_date TEXT",
                    "comments":"ALTER TABLE cases ADD COLUMN comments TEXT"}.items():
        if col not in cols: conn.execute(sql)
    conn.commit()
def log_action(conn, user_id:int, action:str, pnr:str|None, payload:dict):
    conn.execute("INSERT INTO logs (ts, user_id, action, pnr, payload_json) VALUES (?,?,?,?,?)",
                 (datetime.datetime.utcnow().isoformat(), user_id, action, pnr, json.dumps(payload, ensure_ascii=False)))
if __name__=="__main__":
    import sys
    if "--init" in sys.argv: init_db()