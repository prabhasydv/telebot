PRAGMA foreign_keys = ON;
CREATE TABLE IF NOT EXISTS ibans (
  iban_id INTEGER PRIMARY KEY AUTOINCREMENT,
  account_holder TEXT NOT NULL,
  iban TEXT NOT NULL UNIQUE,
  bic TEXT, bank_name TEXT, bank_city TEXT,
  is_active INTEGER DEFAULT 1, first_used_on TEXT, last_used_on TEXT
);
CREATE TABLE IF NOT EXISTS cases (
  pnr TEXT PRIMARY KEY,
  claim_id TEXT, source TEXT, date_received TEXT, incident_date TEXT,
  airline TEXT, airline_email TEXT,
  main_passenger TEXT, pax_count INTEGER DEFAULT 1, rest_passengers TEXT,
  status TEXT DEFAULT 'New', ack_mail_sent INTEGER DEFAULT 0, ack_mail_ts TEXT,
  loa_status TEXT, iban_id INTEGER, iban_sent INTEGER DEFAULT 0, iban_sent_at TEXT,
  initiated_date TEXT, credited_date TEXT, amount REAL, currency TEXT,
  comments TEXT, created_by INTEGER, updated_by INTEGER, updated_at TEXT,
  is_deleted INTEGER DEFAULT 0,
  FOREIGN KEY (iban_id) REFERENCES ibans(iban_id)
);
CREATE TABLE IF NOT EXISTS passengers (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  pnr TEXT NOT NULL, is_main INTEGER DEFAULT 0,
  first_name TEXT, last_name TEXT, dob TEXT, passport_expiry TEXT,
  notes TEXT, is_deleted INTEGER DEFAULT 0,
  FOREIGN KEY (pnr) REFERENCES cases(pnr) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS payments (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  pnr TEXT NOT NULL, initiated_date TEXT, credited_date TEXT, amount REAL, currency TEXT, notes TEXT,
  FOREIGN KEY (pnr) REFERENCES cases(pnr) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS logs (
  id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT NOT NULL, user_id INTEGER, action TEXT, pnr TEXT, payload_json TEXT
);
