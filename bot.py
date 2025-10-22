import os, asyncio, datetime, json, logging, sqlite3, re
from dotenv import load_dotenv
from fastapi import FastAPI, Request
import uvicorn

from telegram import Update
from telegram.ext import (
    ApplicationBuilder, CommandHandler, ContextTypes, ConversationHandler, MessageHandler, filters
)

import db as dbmod

logging.basicConfig(level=logging.INFO)
log = logging.getLogger("casebot")
load_dotenv()

BOT_TOKEN = os.getenv("BOT_TOKEN")
ADMIN_IDS = {int(x) for x in os.getenv("ADMIN_IDS","").split(",") if x.strip().isdigit()}
ALLOWED_USER_IDS = {int(x) for x in os.getenv("ALLOWED_USER_IDS","").split(",") if x.strip().isdigit()}
DB_PATH = os.getenv("DATABASE_URL","sqlite:///casebot.db").replace("sqlite:///","")
WEBHOOK_URL = os.getenv("WEBHOOK_URL","").strip()
HOST = os.getenv("HOST","0.0.0.0")
PORT = int(os.getenv("PORT","8080"))

EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
PNR_RE = re.compile(r"^[A-Z0-9]{5,8}$")

if not BOT_TOKEN: raise SystemExit("BOT_TOKEN missing in .env")

def conn():
    c = sqlite3.connect(DB_PATH); c.row_factory = sqlite3.Row; c.execute("PRAGMA foreign_keys = ON;"); return c
def user_ok(uid:int)->bool: return (uid in ALLOWED_USER_IDS) or (uid in ADMIN_IDS)
def admin_only(uid:int)->bool: return uid in ADMIN_IDS
def valid_pnr(p): return PNR_RE.match(p or "") is not None

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid=update.effective_user.id
    if not user_ok(uid): await update.message.reply_text("Access denied."); return
    await update.message.reply_text("Ready! /newcase /registercase /updatestatus /updatepassport /updatepayment /sendiban /caseview /caselist /ibancheck")

async def help_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text("Use /newcase (wizard), /registercase PNR, /sendiban (wizard), /caseview PNR, /caselist (admin), /ibancheck (admin).")

# ---- NEWCASE WIZARD ----
NC_SRC_DATE, NC_PNR, NC_MAIN_FIRST, NC_MAIN_LAST, NC_PAXCOUNT, NC_REST_LOOP_FIRST, NC_REST_LOOP_LAST, NC_AIRLINE, NC_INCIDENT, NC_COMMENTS, NC_CONFIRM = range(11)

async def newcase(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not user_ok(update.effective_user.id): await update.message.reply_text("Access denied."); return ConversationHandler.END
    context.user_data["nc"]={"rest": [], "rest_index": 0}
    await update.message.reply_text("Data received date (YYYY-MM-DD)?"); return NC_SRC_DATE

async def nc_src_date(update: Update, context: ContextTypes.DEFAULT_TYPE):
    context.user_data["nc"]["date_received"]=update.message.text.strip()
    await update.message.reply_text("PNR? (5-8 chars A-Z/0-9)"); return NC_PNR

async def nc_pnr(update: Update, context: ContextTypes.DEFAULT_TYPE):
    pnr=update.message.text.strip().upper()
    if not valid_pnr(pnr): await update.message.reply_text("Invalid PNR. Try again:"); return NC_PNR
    with conn() as c:
        if c.execute("SELECT 1 FROM cases WHERE pnr=? AND is_deleted=0",(pnr,)).fetchone():
            await update.message.reply_text("This PNR already exists. Enter another:"); return NC_PNR
    context.user_data["nc"]["pnr"]=pnr
    await update.message.reply_text("Data Source? (e.g., PartnerA / CampaignB / Manual)"); return NC_MAIN_FIRST

async def nc_main_first(update: Update, context: ContextTypes.DEFAULT_TYPE):
    context.user_data["nc"]["source"]=update.message.text.strip()
    await update.message.reply_text("Main passenger FIRST name?"); return NC_MAIN_LAST

async def nc_main_last(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if "main_first" not in context.user_data["nc"]:
        context.user_data["nc"]["main_first"]=update.message.text.strip()
        await update.message.reply_text("Main passenger LAST name?"); return NC_MAIN_LAST
    else:
        context.user_data["nc"]["main_last"]=update.message.text.strip()
        await update.message.reply_text("Total passengers in PNR? (>=1)"); return NC_PAXCOUNT

async def nc_paxcount(update: Update, context: ContextTypes.DEFAULT_TYPE):
    try:
        n=int(update.message.text.strip()); assert n>=1
    except:
        await update.message.reply_text("Enter a valid number (>=1):"); return NC_PAXCOUNT
    context.user_data["nc"]["pax_count"]=n
    if n>1:
        await update.message.reply_text("Rest passenger 1 FIRST name?"); return NC_REST_LOOP_FIRST
    else:
        await update.message.reply_text("Airline code/name? (optional, '-' to skip)"); return NC_AIRLINE

async def nc_rest_first(update: Update, context: ContextTypes.DEFAULT_TYPE):
    idx=context.user_data["nc"]["rest_index"]
    context.user_data["nc"]["_tmp_first"]=update.message.text.strip()
    await update.message.reply_text(f"Rest passenger {idx+1} LAST name?"); return NC_REST_LOOP_LAST

async def nc_rest_last(update: Update, context: ContextTypes.DEFAULT_TYPE):
    idx=context.user_data["nc"]["rest_index"]
    first=context.user_data["nc"].pop("_tmp_first",""); last=update.message.text.strip()
    context.user_data["nc"]["rest"].append((first,last))
    idx+=1; context.user_data["nc"]["rest_index"]=idx
    if idx < (context.user_data["nc"]["pax_count"]-1):
        await update.message.reply_text(f"Rest passenger {idx+1} FIRST name?"); return NC_REST_LOOP_FIRST
    await update.message.reply_text("Airline code/name? (optional, '-' to skip)"); return NC_AIRLINE

async def nc_airline(update: Update, context: ContextTypes.DEFAULT_TYPE):
    txt=update.message.text.strip()
    context.user_data["nc"]["airline"]=None if txt=="-" else txt
    await update.message.reply_text("Incident date (YYYY-MM-DD)? (optional, '-' to skip)"); return NC_INCIDENT

async def nc_incident(update: Update, context: ContextTypes.DEFAULT_TYPE):
    txt=update.message.text.strip()
    context.user_data["nc"]["incident_date"]=None if txt=="-" else txt
    await update.message.reply_text("Any comments/notes? (optional, '-' to skip)"); return NC_COMMENTS

async def nc_comments(update: Update, context: ContextTypes.DEFAULT_TYPE):
    txt=update.message.text.strip()
    context.user_data["nc"]["comments"]="" if txt=="-" else txt
    d=context.user_data["nc"]
    main_full=f"{d.get('main_first','')} {d.get('main_last','')}".strip()
    rest_preview=", ".join([f"{a} {b}".strip() for a,b in d.get("rest",[])])
    preview=(f"Confirm New Case:\\nDate Received: {d.get('date_received')}\\nPNR: {d.get('pnr')}\\n"
             f"Source: {d.get('source')}\\nMain: {main_full}\\nPaxCount: {d.get('pax_count')}\\nRest: {rest_preview or '-'}\\n"
             f"Airline: {d.get('airline') or '-'}\\nIncident: {d.get('incident_date') or '-'}\\nComments: {d.get('comments') or '-'}\\n\\n"
             "Type 'yes' to save or 'no' to cancel.")
    await update.message.reply_text(preview); return NC_CONFIRM

async def nc_confirm(update: Update, context: ContextTypes.DEFAULT_TYPE):
    raw=(update.message.text or "").strip().lower()
    YES={"yes","y","haan","ha","ok","okay","confirm","sure","done"}
    NO={"no","n","na","cancel","stop"}
    if raw in NO: await update.message.reply_text("Cancelled."); return ConversationHandler.END
    if raw not in YES: await update.message.reply_text("Please type 'yes' or 'no'."); return NC_CONFIRM
    uid=update.effective_user.id; d=context.user_data.pop("nc", {})
    main_full=f"{d.get('main_first','')} {d.get('main_last','')}".strip()
    try:
        with conn() as c:
            c.execute("""INSERT INTO cases
                (pnr, source, date_received, incident_date, airline, main_passenger, pax_count, rest_passengers, status, comments, created_by, updated_by, updated_at, is_deleted)
                VALUES (?,?,?,?,?,?,?,?,?, ?,?,?, ?,0)""",
                (d["pnr"], d["source"], d.get("date_received"), d.get("incident_date"), d.get("airline"), main_full, d["pax_count"],
                 ", ".join([f"{a} {b}".strip() for a,b in d.get("rest",[])]),
                 "New", d.get("comments",""), uid, uid, datetime.datetime.utcnow().isoformat()))
            c.execute("INSERT INTO passengers (pnr, is_main, first_name, last_name) VALUES (?,?,?,?)", (d["pnr"],1,d.get("main_first"), d.get("main_last")))
            for first,last in d.get("rest",[]): c.execute("INSERT INTO passengers (pnr, is_main, first_name, last_name) VALUES (?,?,?,?)",(d["pnr"],0,first,last))
            dbmod.log_action(c, uid, "newcase_wizard", d["pnr"], d); c.commit()
        await update.message.reply_text(f"✅ Case created: {d['pnr']}")
    except Exception as e:
        await update.message.reply_text(f"❌ Error saving case: {e}")
    return ConversationHandler.END

# ---- REGISTER (email + claim) ----
REG_EMAIL, REG_CLAIM = range(2)
async def registercase(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not user_ok(update.effective_user.id): await update.message.reply_text("Access denied."); return ConversationHandler.END
    if not context.args: await update.message.reply_text("Usage: /registercase PNR"); return ConversationHandler.END
    pnr=context.args[0].upper()
    with conn() as c:
        row=c.execute("SELECT 1 FROM cases WHERE pnr=? AND is_deleted=0",(pnr,)).fetchone()
        if not row: await update.message.reply_text("Case not found."); return ConversationHandler.END
        now=datetime.datetime.utcnow().isoformat()
        c.execute("UPDATE cases SET status='Registered', ack_mail_sent=1, ack_mail_ts=?, updated_at=? WHERE pnr=?", (now, now, pnr))
        dbmod.log_action(c, update.effective_user.id, "registercase", pnr, {}); c.commit()
    context.user_data["reg_pnr"]=pnr; await update.message.reply_text("Airline email ID (mandatory):"); return REG_EMAIL

async def reg_email(update: Update, context: ContextTypes.DEFAULT_TYPE):
    email=update.message.text.strip()
    if not EMAIL_RE.match(email): await update.message.reply_text("Invalid email. Enter again:"); return REG_EMAIL
    context.user_data["reg_email"]=email; await update.message.reply_text("Claim ID (mandatory):"); return REG_CLAIM

async def reg_claim(update: Update, context: ContextTypes.DEFAULT_TYPE):
    claim=update.message.text.strip()
    if not claim: await update.message.reply_text("Claim ID required. Enter again:"); return REG_CLAIM
    pnr=context.user_data.pop("reg_pnr"); email=context.user_data.pop("reg_email")
    with conn() as c:
        c.execute("UPDATE cases SET airline_email=?, claim_id=? WHERE pnr=?", (email, claim, pnr))
        dbmod.log_action(c, update.effective_user.id, "registercase_email_claim", pnr, {"airline_email":email,"claim_id":claim}); c.commit()
    await update.message.reply_text(f"✅ {pnr} registered. Email: {email} | ClaimID: {claim}"); return ConversationHandler.END

# ---- STATUS update ----
US_PNR, US_STATUS = range(2)
async def updatestatus(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not user_ok(update.effective_user.id): await update.message.reply_text("Access denied."); return ConversationHandler.END
    if len(context.args)>=2:
        pnr=context.args[0].upper(); new_status=" ".join(context.args[1:]); return await _do_status(update, pnr, new_status)
    await update.message.reply_text("PNR?"); return US_PNR
async def us_pnr(update: Update, context: ContextTypes.DEFAULT_TYPE):
    pnr=update.message.text.strip().upper()
    if not valid_pnr(pnr): await update.message.reply_text("Invalid PNR. Try again:"); return US_PNR
    with conn() as c:
        if not c.execute("SELECT 1 FROM cases WHERE pnr=? AND is_deleted=0",(pnr,)).fetchone():
            await update.message.reply_text("Case not found. Enter valid PNR:"); return US_PNR
    context.user_data["us_pnr"]=pnr; await update.message.reply_text("New status?"); return US_STATUS
async def us_status(update: Update, context: ContextTypes.DEFAULT_TYPE):
    pnr=context.user_data.pop("us_pnr"); new_status=update.message.text.strip()
    return await _do_status(update, pnr, new_status)
async def _do_status(update, pnr, new_status):
    with conn() as c:
        now=datetime.datetime.utcnow().isoformat()
        c.execute("UPDATE cases SET status=?, updated_at=? WHERE pnr=?", (new_status, now, pnr))
        dbmod.log_action(c, update.effective_user.id, "updatestatus", pnr, {"status":new_status}); c.commit()
    await update.message.reply_text(f"🔄 {pnr} → {new_status}"); return ConversationHandler.END

# ---- PASSPORT loop ----
PW_PNR, PW_DOB, PW_EXP = range(3)
async def updatepassport(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not user_ok(update.effective_user.id): await update.message.reply_text("Access denied."); return ConversationHandler.END
    await update.message.reply_text("PNR?"); return PW_PNR
async def pw_pnr(update: Update, context: ContextTypes.DEFAULT_TYPE):
    pnr=update.message.text.strip().upper()
    if not valid_pnr(pnr): await update.message.reply_text("Invalid PNR. Try again:"); return PW_PNR
    with conn() as c:
        pax=c.execute("SELECT id,is_main,first_name,last_name FROM passengers WHERE pnr=? AND is_deleted=0 ORDER BY is_main DESC, id ASC",(pnr,)).fetchall()
    if not pax: await update.message.reply_text("No passengers found for this PNR."); return ConversationHandler.END
    context.user_data["pw"]={"pnr":pnr,"pax":[dict(r) for r in pax],"i":0,"data":{}}
    await update.message.reply_text(f"Passenger 1: {pax[0]['first_name'] or ''} {pax[0]['last_name'] or ''}\\nDOB YYYY-MM-DD? (or '-' to skip)"); return PW_DOB
async def pw_dob(update: Update, context: ContextTypes.DEFAULT_TYPE):
    v=update.message.text.strip(); d=context.user_data["pw"]; idx=d["i"]; pax=d["pax"][idx]
    d["data"].setdefault(pax["id"],{})["dob"]=None if v=="-" else v
    await update.message.reply_text("Passport expiry YYYY-MM-DD? (or '-' to skip)"); return PW_EXP
async def pw_exp(update: Update, context: ContextTypes.DEFAULT_TYPE):
    v=update.message.text.strip(); d=context.user_data["pw"]; idx=d["i"]; pax=d["pax"][idx]
    d["data"].setdefault(pax["id"],{})["exp"]=None if v=="-" else v
    with conn() as c:
        vals=d["data"][pax["id"]]
        c.execute("UPDATE passengers SET dob=?, passport_expiry=? WHERE id=?", (vals.get("dob"), vals.get("exp"), pax["id"]))
        dbmod.log_action(c, update.effective_user.id, "passport_update_one", d["pnr"], {"passenger_id":pax["id"], **vals}); c.commit()
    idx+=1
    if idx>=len(d["pax"]): await update.message.reply_text("✅ All passenger passport details updated."); return ConversationHandler.END
    d["i"]=idx; nxt=d["pax"][idx]
    await update.message.reply_text(f"Passenger {idx+1}: {nxt['first_name'] or ''} {nxt['last_name'] or ''}\\nDOB YYYY-MM-DD? (or '-' to skip)"); return PW_DOB

# ---- PAYMENT ----
PY_PNR, PY_INIT, PY_CRED, PY_AMT, PY_CURR, PY_CONFIRM = range(6)
async def updatepayment(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not user_ok(update.effective_user.id): await update.message.reply_text("Access denied."); return ConversationHandler.END
    context.user_data["pay"]={}; await update.message.reply_text("PNR?"); return PY_PNR
async def py_pnr(update: Update, context: ContextTypes.DEFAULT_TYPE):
    pnr=update.message.text.strip().upper()
    if not valid_pnr(pnr): await update.message.reply_text("Invalid PNR. Try again:"); return PY_PNR
    with conn() as c:
        if not c.execute("SELECT 1 FROM cases WHERE pnr=? AND is_deleted=0",(pnr,)).fetchone():
            await update.message.reply_text("Case not found. Enter valid PNR:"); return PY_PNR
    context.user_data["pay"]["pnr"]=pnr; await update.message.reply_text("Initiated date (YYYY-MM-DD) or '-' to skip:"); return PY_INIT
async def py_init(update: Update, context: ContextTypes.DEFAULT_TYPE):
    v=update.message.text.strip(); context.user_data["pay"]["initiated"]=None if v=="-" else v
    await update.message.reply_text("Credited date (YYYY-MM-DD) or '-' to skip:"); return PY_CRED
async def py_cred(update: Update, context: ContextTypes.DEFAULT_TYPE):
    v=update.message.text.strip(); context.user_data["pay"]["credited"]=None if v=="-" else v
    await update.message.reply_text("Amount (e.g., 250). Enter 0 if unknown:"); return PY_AMT
async def py_amt(update: Update, context: ContextTypes.DEFAULT_TYPE):
    try: amt=float(update.message.text.strip())
    except: await update.message.reply_text("Number daalo. e.g., 250"); return PY_AMT
    context.user_data["pay"]["amount"]=amt; await update.message.reply_text("Currency (e.g., EUR). '-' to keep EUR:"); return PY_CURR
async def py_curr(update: Update, context: ContextTypes.DEFAULT_TYPE):
    v=update.message.text.strip(); context.user_data["pay"]["currency"]=None if v=="-" else v
    d=context.user_data["pay"]
    preview=f"Confirm payment:\\nPNR: {d['pnr']}\\nInitiated: {d.get('initiated') or '-'}\\nCredited: {d.get('credited') or '-'}\\nAmount: {d.get('amount')} {d.get('currency') or 'EUR'}\\nType 'yes' to save or 'no' to cancel."
    await update.message.reply_text(preview); return PY_CONFIRM
async def py_confirm(update: Update, context: ContextTypes.DEFAULT_TYPE):
    raw=(update.message.text or "").strip().lower()
    YES={"yes","y","haan","ha","ok","okay","confirm","sure","done"}
    NO={"no","n","na","cancel","stop"}
    if raw in NO: await update.message.reply_text("Cancelled."); return ConversationHandler.END
    if raw not in YES: await update.message.reply_text("Please type 'yes' or 'no'."); return PY_CONFIRM
    uid=update.effective_user.id; d=context.user_data.pop("pay", {})
    try:
        with conn() as c:
            c.execute("INSERT INTO payments (pnr, initiated_date, credited_date, amount, currency) VALUES (?,?,?,?,?)",
                      (d["pnr"], d.get("initiated"), d.get("credited"), d.get("amount"), d.get("currency") or "EUR"))
            if d.get("initiated"): c.execute("UPDATE cases SET initiated_date=? WHERE pnr=?", (d.get("initiated"), d["pnr"]))
            if d.get("credited"):
                now=datetime.datetime.utcnow().isoformat()
                c.execute("UPDATE cases SET credited_date=?, status='Paid', amount=?, currency=?, updated_at=? WHERE pnr=?",
                          (d.get("credited"), d.get("amount"), d.get("currency") or "EUR", now, d["pnr"]))
            dbmod.log_action(c, uid, "updatepayment_wizard", d["pnr"], d); c.commit()
        await update.message.reply_text("💶 Payment saved.")
    except Exception as e:
        await update.message.reply_text(f"❌ Error saving payment: {e}")
    return ConversationHandler.END

# ---- SEND IBAN WIZARD + legacy ----
SI_PNR, SI_IBAN, SI_HOLDER, SI_BIC, SI_BANK, SI_CITY, SI_LOA, SI_CONFIRM, SI_AFTERSTATUS = range(9)
async def sendiban(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not user_ok(update.effective_user.id): await update.message.reply_text("Access denied."); return
    if context.args: return await sendiban_args(update, context)
    context.user_data["si"]={}; await update.message.reply_text("PNR?"); return SI_PNR
async def si_pnr(update: Update, context: ContextTypes.DEFAULT_TYPE):
    pnr=update.message.text.strip().upper()
    if not valid_pnr(pnr): await update.message.reply_text("Invalid PNR. Try again:"); return SI_PNR
    with conn() as c:
        if not c.execute("SELECT 1 FROM cases WHERE pnr=? AND is_deleted=0",(pnr,)).fetchone():
            await update.message.reply_text("Case not found. Enter valid PNR:"); return SI_PNR
    context.user_data["si"]["pnr"]=pnr; await update.message.reply_text("IBAN?"); return SI_IBAN
async def si_iban(update: Update, context: ContextTypes.DEFAULT_TYPE):
    iban=update.message.text.strip().replace(" ",""); context.user_data["si"]["iban"]=iban
    with conn() as c:
        reuse=c.execute("""SELECT c.pnr, c.claim_id FROM cases c JOIN ibans i ON c.iban_id=i.iban_id
                           WHERE i.iban=? AND c.is_deleted=0 AND (c.status NOT IN ('Rejected','Closed'))""",(iban,)).fetchall()
    if reuse and update.effective_user.id not in ADMIN_IDS:
        await update.message.reply_text("🚫 This IBAN appears used in active/recent cases. Try another IBAN."); return SI_IBAN
    elif reuse:
        used_in=", ".join([f"{r['pnr']} (Claim {r['claim_id'] or '-'})" for r in reuse])
        await update.message.reply_text(f"⚠️ Admin notice: Already used in: {used_in}. You may proceed.")
    await update.message.reply_text("Account holder FULL name? (First + Last)"); return SI_HOLDER
async def si_holder(update: Update, context: ContextTypes.DEFAULT_TYPE):
    context.user_data["si"]["holder"]=update.message.text.strip(); await update.message.reply_text("BIC? (optional, '-' to skip)"); return SI_BIC
async def si_bic(update: Update, context: ContextTypes.DEFAULT_TYPE):
    v=update.message.text.strip(); context.user_data["si"]["bic"]=None if v=="-" else v; await update.message.reply_text("Bank name? (optional, '-' to skip)"); return SI_BANK
async def si_bank(update: Update, context: ContextTypes.DEFAULT_TYPE):
    v=update.message.text.strip(); context.user_data["si"]["bank"]=None if v=="-" else v; await update.message.reply_text("Bank city? (optional, '-' to skip)"); return SI_CITY
async def si_city(update: Update, context: ContextTypes.DEFAULT_TYPE):
    v=update.message.text.strip(); context.user_data["si"]["city"]=None if v=="-" else v; await update.message.reply_text("LOA status? (With / Without / Not Required)"); return SI_LOA
async def si_loa(update: Update, context: ContextTypes.DEFAULT_TYPE):
    v=update.message.text.strip(); context.user_data["si"]["loa"]=v
    d=context.user_data["si"]
    preview=(f"Confirm IBAN details:\\nPNR: {d['pnr']}\\nIBAN: {d['iban']}\\nHolder: {d['holder']}\\n"
             f"BIC: {d.get('bic') or '-'} | Bank: {d.get('bank') or '-'} | City: {d.get('city') or '-'}\\n"
             f"LOA: {d.get('loa') or '-'}\\nType 'yes' to save or 'no' to cancel.")
    await update.message.reply_text(preview); return SI_CONFIRM
async def si_confirm(update: Update, context: ContextTypes.DEFAULT_TYPE):
    val=(update.message.text or "").strip().lower()
    YES={"yes","y","haan","ha","ok","okay","confirm","sure","done"}; NO={"no","n","na","cancel","stop"}
    if val in NO: await update.message.reply_text("Cancelled."); return ConversationHandler.END
    if val not in YES: await update.message.reply_text("Please type 'yes' or 'no'."); return SI_CONFIRM
    uid=update.effective_user.id; d=context.user_data["si"]
    try:
        with conn() as c:
            row=c.execute("SELECT iban_id FROM ibans WHERE iban=?", (d["iban"],)).fetchone()
            if row: iban_id=row["iban_id"]
            else:
                c.execute("INSERT INTO ibans (account_holder, iban, bic, bank_name, bank_city, is_active) VALUES (?,?,?,?,?,1)",
                          (d["holder"], d["iban"], d.get("bic"), d.get("bank"), d.get("city")))
                iban_id=c.execute("SELECT last_insert_rowid() AS id").fetchone()["id"]
            now=datetime.datetime.utcnow().isoformat()
            c.execute("UPDATE cases SET iban_id=?, iban_sent=1, iban_sent_at=?, loa_status=?, updated_at=?, status='IBAN Sent' WHERE pnr=?",
                      (iban_id, now, d.get("loa"), now, d["pnr"]))
            c.execute("UPDATE ibans SET last_used_on=? WHERE iban_id=?", (now, iban_id))
            dbmod.log_action(c, uid, "sendiban_wizard", d["pnr"], d); c.commit()
        await update.message.reply_text("🏦 IBAN saved. Ab naya case status batao (e.g., 'IBAN Sent' / 'Waiting Airline' / 'Docs Pending').")
        return SI_AFTERSTATUS
    except Exception as e:
        await update.message.reply_text(f"❌ Error saving IBAN: {e}"); return ConversationHandler.END
async def si_afterstatus(update: Update, context: ContextTypes.DEFAULT_TYPE):
    new_status=update.message.text.strip(); pnr=context.user_data["si"]["pnr"]
    with conn() as c:
        now=datetime.datetime.utcnow().isoformat()
        c.execute("UPDATE cases SET status=?, updated_at=? WHERE pnr=?", (new_status, now, pnr))
        dbmod.log_action(c, update.effective_user.id, "status_after_iban", pnr, {"status":new_status}); c.commit()
    context.user_data.pop("si", None); await update.message.reply_text(f"🔄 Status updated to: {new_status}"); return ConversationHandler.END

async def sendiban_args(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not user_ok(update.effective_user.id): await update.message.reply_text("Access denied."); return
    import shlex
    def parse_kv(s):
        out={}
        for t in shlex.split(s):
            if "=" in t: k,v=t.split("=",1); out[k]=v
        for k in list(out.keys()): out[k]=out[k].replace("_"," ")
        return out
    pnr=context.args[0].upper(); kv=parse_kv(" ".join(context.args[1:]))
    iban=kv.get("iban"); holder=kv.get("holder"); loa=kv.get("loa")
    if not iban or not holder: await update.message.reply_text("iban and holder are required."); return
    with conn() as c:
        if not c.execute("SELECT 1 FROM cases WHERE pnr=? AND is_deleted=0",(pnr,)).fetchone():
            await update.message.reply_text("Case not found."); return
        reuse=c.execute("""SELECT c.pnr FROM cases c JOIN ibans i ON c.iban_id=i.iban_id
                           WHERE i.iban=? AND c.is_deleted=0 AND (c.status NOT IN ('Rejected','Closed'))""",(iban,)).fetchall()
        if reuse and update.effective_user.id not in ADMIN_IDS:
            await update.message.reply_text("🚫 This IBAN is used in active/recent cases. Admin-only override allowed."); return
        row=c.execute("SELECT iban_id FROM ibans WHERE iban=?", (iban,)).fetchone()
        if row: iban_id=row["iban_id"]
        else:
            c.execute("INSERT INTO ibans (account_holder, iban, bic, bank_name, bank_city, is_active) VALUES (?,?,?,?,?,1)",
                      (holder, iban, kv.get("bic"), kv.get("bank"), kv.get("city")))
            iban_id=c.execute("SELECT last_insert_rowid() AS id").fetchone()["id"]
        now=datetime.datetime.utcnow().isoformat()
        c.execute("UPDATE cases SET iban_id=?, iban_sent=1, iban_sent_at=?, loa_status=?, updated_at=?, status='IBAN Sent' WHERE pnr=?",
                  (iban_id, now, loa, now, pnr))
        c.execute("UPDATE ibans SET last_used_on=? WHERE iban_id=?", (now, iban_id))
        dbmod.log_action(c, update.effective_user.id, "sendiban_args", pnr, kv); c.commit()
    await update.message.reply_text(f"🏦 IBAN saved for {pnr}. Ab naya case status batao: use /updatestatus {pnr} <status>")

# ---- CASEVIEW ----
async def caseview(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid = update.effective_user.id
    if not user_ok(uid): 
        await update.message.reply_text("Access denied."); 
        return
    if not context.args: 
        await update.message.reply_text("Usage: /caseview PNR"); 
        return
    pnr = context.args[0].upper()
    with conn() as c:
        case = c.execute("SELECT * FROM cases WHERE pnr=? AND is_deleted=0",(pnr,)).fetchone()
        if not case: 
            await update.message.reply_text("Case not found."); 
            return
        pax = c.execute("SELECT * FROM passengers WHERE pnr=? AND is_deleted=0 ORDER BY is_main DESC, id ASC",(pnr,)).fetchall()
        pay = c.execute("SELECT * FROM payments WHERE pnr=?",(pnr,)).fetchall()
        iban = c.execute("SELECT * FROM ibans WHERE iban_id=?", (case["iban_id"],)).fetchone() if case["iban_id"] else None
    lines = []
    lines.append(f"📁 PNR: {case['pnr']}")
    lines.append(f"🧾 Claim ID: {case['claim_id'] or '-'}")
    lines.append(f"Source: {case['source'] or '-'}")
    lines.append(f"Date Received: {case['date_received'] or '-'}")
    lines.append(f"Incident: {case['incident_date'] or '-'}")
    lines.append(f"Airline: {case['airline'] or '-'}")
    lines.append(f"Airline Email: {case['airline_email'] or '-'}")
    if case['comments']:
        lines.append(f"Notes: {case['comments']}")
    if pax:
        lines.append("👥 Passengers:")
        for r in pax:
            star = "⭐ " if r["is_main"] else ""
            lines.append(f"  - {star}{(r['first_name'] or '').strip()} {(r['last_name'] or '').strip()} | DOB: {r['dob'] or '-'} | Exp: {r['passport_expiry'] or '-'}")
    if iban:
        lines.append(f"🏦 IBAN: {iban['iban']}")
        lines.append(f"    Holder: {iban['account_holder']} | BIC: {iban['bic'] or '-'} | Bank: {iban['bank_name'] or '-'} | City: {iban['bank_city'] or '-'}")
    else:
        lines.append("🏦 IBAN: -")
    if pay:
        lines.append("💶 Payments:")
        for p in pay:
            lines.append(f"  - Initiated: {p['initiated_date'] or '-'} | Credited: {p['credited_date'] or '-'} | Amount: {p['amount'] or '-'} {p['currency'] or ''}")
    lines.append("")
    lines.append(f"🔔 CURRENT STATUS: **{case['status'] or '-'}**")
    await update.message.reply_text("\\n".join(lines))

# ---- CASELIST (admin) ----
async def caselist(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not admin_only(update.effective_user.id): await update.message.reply_text("Admin-only."); return
    with conn() as c:
        rows=c.execute("""SELECT pnr, source, main_passenger, claim_id, status
                          FROM cases WHERE is_deleted=0 AND (status NOT IN ('Closed','Rejected'))
                          ORDER BY updated_at DESC LIMIT 100""").fetchall()
    if not rows: await update.message.reply_text("No active cases."); return
    out=["📋 Active Cases (# | Source | PNR | Main | ClaimID | Stage)"]
    for i,r in enumerate(rows, start=1):
        out.append(f"{i}. {r['source'] or '-'} | {r['pnr']} | {r['main_passenger'] or '-'} | {r['claim_id'] or '-'} | {r['status'] or '-'}")
    await update.message.reply_text("\\n".join(out))

# ---- IBAN CHECK (admin) ----
IC_WAIT = range(1)
async def ibancheck(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not admin_only(update.effective_user.id): await update.message.reply_text("Admin-only."); return ConversationHandler.END
    await update.message.reply_text("IBAN paste karein (spaces allowed):"); return IC_WAIT
async def ibancheck_eval(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not admin_only(update.effective_user.id): await update.message.reply_text("Admin-only."); return ConversationHandler.END
    iban=update.message.text.strip().replace(" ","")
    with conn() as c:
        used=c.execute("""SELECT c.pnr, c.claim_id, c.status 
                          FROM cases c JOIN ibans i ON c.iban_id=i.iban_id
                          WHERE i.iban=?""",(iban,)).fetchall()
    if not used: await update.message.reply_text("✅ Safe: Yeh IBAN abhi tak use nahi hua."); return ConversationHandler.END
    lines=["⚠️ Warning: Yeh IBAN pehle use hua:", f"IBAN: {iban}"]
    for r in used: lines.append(f" - PNR {r['pnr']} | Claim {r['claim_id'] or '-'} | Status {r['status'] or '-'}")
    await update.message.reply_text("\\n".join(lines)); return ConversationHandler.END

# ---- Delete/Restore/Purge (admin) ----
async def deletecase(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not admin_only(update.effective_user.id): await update.message.reply_text("Admin-only."); return
    if not context.args: await update.message.reply_text("Usage: /deletecase PNR"); return
    pnr=context.args[0].upper()
    with conn() as c:
        now=datetime.datetime.utcnow().isoformat()
        c.execute("UPDATE cases SET is_deleted=1, updated_at=? WHERE pnr=?", (now, pnr))
        c.execute("UPDATE passengers SET is_deleted=1 WHERE pnr=?", (pnr,))
        dbmod.log_action(c, update.effective_user.id, "deletecase", pnr, {}); c.commit()
    await update.message.reply_text(f"Archived: {pnr}")

async def restorecase(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not admin_only(update.effective_user.id): await update.message.reply_text("Admin-only."); return
    if not context.args: await update.message.reply_text("Usage: /restorecase PNR"); return
    pnr=context.args[0].upper()
    with conn() as c:
        now=datetime.datetime.utcnow().isoformat()
        c.execute("UPDATE cases SET is_deleted=0, updated_at=? WHERE pnr=?", (now, pnr))
        dbmod.log_action(c, update.effective_user.id, "restorecase", pnr, {}); c.commit()
    await update.message.reply_text(f"Restored: {pnr}")

async def purgecase(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not admin_only(update.effective_user.id): await update.message.reply_text("Admin-only."); return
    if len(context.args)<2 or context.args[1]!="CONFIRM": await update.message.reply_text("Usage: /purgecase PNR CONFIRM"); return
    pnr=context.args[0].upper()
    with conn() as c:
        c.execute("DELETE FROM payments WHERE pnr=?", (pnr,))
        c.execute("DELETE FROM passengers WHERE pnr=?", (pnr,))
        c.execute("DELETE FROM cases WHERE pnr=?", (pnr,))
        dbmod.log_action(c, update.effective_user.id, "purgecase", pnr, {"confirm":"yes"}); c.commit()
    await update.message.reply_text(f"Purged: {pnr}")

# ---- FastAPI / main ----
app = FastAPI()
@app.post("/webhook")
async def telegram_webhook(request: Request):
    data=await request.json(); update=Update.de_json(data, application.bot); await application.process_update(update); return {"ok":True}
@app.get("/health")
async def health(): return {"ok":True}

async def main():
    dbmod.init_db()
    global application
    application = ApplicationBuilder().token(BOT_TOKEN).build()

    application.add_handler(CommandHandler("start", start))
    application.add_handler(CommandHandler("help", help_cmd))

    newcase_conv = ConversationHandler(
        entry_points=[CommandHandler("newcase", newcase)],
        states={
            NC_SRC_DATE: [MessageHandler(filters.TEXT & ~filters.COMMAND, nc_src_date)],
            NC_PNR: [MessageHandler(filters.TEXT & ~filters.COMMAND, nc_pnr)],
            NC_MAIN_FIRST: [MessageHandler(filters.TEXT & ~filters.COMMAND, nc_main_first)],
            NC_MAIN_LAST: [MessageHandler(filters.TEXT & ~filters.COMMAND, nc_main_last)],
            NC_PAXCOUNT: [MessageHandler(filters.TEXT & ~filters.COMMAND, nc_paxcount)],
            NC_REST_LOOP_FIRST: [MessageHandler(filters.TEXT & ~filters.COMMAND, nc_rest_first)],
            NC_REST_LOOP_LAST: [MessageHandler(filters.TEXT & ~filters.COMMAND, nc_rest_last)],
            NC_AIRLINE: [MessageHandler(filters.TEXT & ~filters.COMMAND, nc_airline)],
            NC_INCIDENT: [MessageHandler(filters.TEXT & ~filters.COMMAND, nc_incident)],
            NC_COMMENTS: [MessageHandler(filters.TEXT & ~filters.COMMAND, nc_comments)],
            NC_CONFIRM: [MessageHandler(filters.TEXT & ~filters.COMMAND, nc_confirm)],
        }, fallbacks=[], allow_reentry=True,
    )
    application.add_handler(newcase_conv)

    register_conv = ConversationHandler(
        entry_points=[CommandHandler("registercase", registercase)],
        states={
            REG_EMAIL: [MessageHandler(filters.TEXT & ~filters.COMMAND, reg_email)],
            REG_CLAIM: [MessageHandler(filters.TEXT & ~filters.COMMAND, reg_claim)],
        }, fallbacks=[], allow_reentry=True,
    )
    application.add_handler(register_conv)

    status_conv = ConversationHandler(
        entry_points=[CommandHandler("updatestatus", updatestatus)],
        states={
            US_PNR: [MessageHandler(filters.TEXT & ~filters.COMMAND, us_pnr)],
            US_STATUS: [MessageHandler(filters.TEXT & ~filters.COMMAND, us_status)],
        }, fallbacks=[], allow_reentry=True,
    )
    application.add_handler(status_conv)

    pass_conv = ConversationHandler(
        entry_points=[CommandHandler("updatepassport", updatepassport)],
        states={
            PW_PNR: [MessageHandler(filters.TEXT & ~filters.COMMAND, pw_pnr)],
            PW_DOB: [MessageHandler(filters.TEXT & ~filters.COMMAND, pw_dob)],
            PW_EXP: [MessageHandler(filters.TEXT & ~filters.COMMAND, pw_exp)],
        }, fallbacks=[], allow_reentry=True,
    )
    application.add_handler(pass_conv)

    pay_conv = ConversationHandler(
        entry_points=[CommandHandler("updatepayment", updatepayment)],
        states={
            PY_PNR: [MessageHandler(filters.TEXT & ~filters.COMMAND, py_pnr)],
            PY_INIT: [MessageHandler(filters.TEXT & ~filters.COMMAND, py_init)],
            PY_CRED: [MessageHandler(filters.TEXT & ~filters.COMMAND, py_cred)],
            PY_AMT: [MessageHandler(filters.TEXT & ~filters.COMMAND, py_amt)],
            PY_CURR: [MessageHandler(filters.TEXT & ~filters.COMMAND, py_curr)],
            PY_CONFIRM: [MessageHandler(filters.TEXT & ~filters.COMMAND, py_confirm)],
        }, fallbacks=[], allow_reentry=True,
    )
    application.add_handler(pay_conv)

    sendiban_conv = ConversationHandler(
        entry_points=[CommandHandler("sendiban", sendiban)],
        states={
            SI_PNR: [MessageHandler(filters.TEXT & ~filters.COMMAND, si_pnr)],
            SI_IBAN: [MessageHandler(filters.TEXT & ~filters.COMMAND, si_iban)],
            SI_HOLDER: [MessageHandler(filters.TEXT & ~filters.COMMAND, si_holder)],
            SI_BIC: [MessageHandler(filters.TEXT & ~filters.COMMAND, si_bic)],
            SI_BANK: [MessageHandler(filters.TEXT & ~filters.COMMAND, si_bank)],
            SI_CITY: [MessageHandler(filters.TEXT & ~filters.COMMAND, si_city)],
            SI_LOA: [MessageHandler(filters.TEXT & ~filters.COMMAND, si_loa)],
            SI_CONFIRM: [MessageHandler(filters.TEXT & ~filters.COMMAND, si_confirm)],
            SI_AFTERSTATUS: [MessageHandler(filters.TEXT & ~filters.COMMAND, si_afterstatus)],
        }, fallbacks=[], allow_reentry=True,
    )
    application.add_handler(sendiban_conv)

    iban_conv = ConversationHandler(
        entry_points=[CommandHandler("ibancheck", ibancheck)],
        states={
            IC_WAIT: [MessageHandler(filters.TEXT & ~filters.COMMAND, ibancheck_eval)],
        }, fallbacks=[], allow_reentry=True,
    )
    application.add_handler(iban_conv)

    application.add_handler(CommandHandler("caseview", caseview))
    application.add_handler(CommandHandler("caselist", caselist))
    application.add_handler(CommandHandler("deletecase", deletecase))
    application.add_handler(CommandHandler("restorecase", restorecase))
    application.add_handler(CommandHandler("purgecase", purgecase))

    if WEBHOOK_URL:
        await application.initialize(); await application.bot.set_webhook(url=WEBHOOK_URL)
        config=uvicorn.Config("bot:app", host=HOST, port=PORT, log_level="info"); server=uvicorn.Server(config); await server.serve()
    else:
        await application.run_polling(close_loop=False)

app = FastAPI()
@app.post("/webhook")
async def telegram_webhook(request: Request):
    data=await request.json(); update=Update.de_json(data, application.bot); await application.process_update(update); return {"ok":True}
@app.get("/health")
async def health(): return {"ok":True}

if __name__=="__main__":
    asyncio.run(main())