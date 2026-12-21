"""Creates tables in Supabase (schema.sql) and loads realistic sample data.
Usage:  python seed.py
"""
import os, random
from datetime import date, timedelta, datetime
import psycopg2
from dotenv import load_dotenv
from werkzeug.security import generate_password_hash

load_dotenv()
random.seed(11)
conn = psycopg2.connect(os.environ["DATABASE_URL"])
cur = conn.cursor()
cur.execute(open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "schema.sql")).read())
cur.execute("SELECT count(*) FROM departments")
if cur.fetchone()[0]:
    conn.commit(); print("Database already has data - nothing seeded."); raise SystemExit

DEPTS = [("IT", "IT Department"), ("Administration", "Main Office"), ("Cane", "Cane Yard"), ("Manufacturing", "Process House"),
         ("Co-generation", "Power Block"), ("Distillery", "Distillery Block"), ("Engineering", "Workshop"),
         ("Accounts", "Main Office")]
dept_id = {}
for n, l in DEPTS:
    cur.execute("INSERT INTO departments(name,location) VALUES(%s,%s) RETURNING id", (n, l)); dept_id[n] = cur.fetchone()[0]

def user(name, uname, role, dept, pw):
    cur.execute("""INSERT INTO users(name,username,password_hash,role,department_id,email,phone) VALUES(%s,%s,%s,%s,%s,%s,%s) RETURNING id""",
                (name, uname, generate_password_hash(pw), role, dept_id[dept], f"{uname}@example.com", f"98{random.randint(10000000,99999999)}"))
    return cur.fetchone()[0]

user("System Administrator", "admin", "admin", "Administration", "admin123")
sup = [user("Arun Kumar", "support", "support", "IT", "support123"),
       user("Meena Devi", "meena", "support", "IT", "support123")]
people = {"Cane": "Ravi Shankar", "Manufacturing": "Karthik R", "Co-generation": "Suresh P", "Distillery": "Lakshmi N",
          "Engineering": "Vignesh S", "Accounts": "Priya M", "Administration": "Anand V"}
emp = {}
for d, nm in people.items():
    uname = {
        "Cane": "cane",
        "Manufacturing": "manufacturing",
        "Co-generation": "cogeneration",
        "Distillery": "distillery",
        "Engineering": "engineering",
        "Accounts": "accounts",
        "Administration": "administration",
    }[d]
    emp[d] = user(nm, uname, "user", d, "user123")

TYPES = [("Desktop Computer", ["Dell OptiPlex 3080", "HP ProDesk 400 G7", "Lenovo ThinkCentre M70"]),
         ("Laptop", ["Dell Latitude 3420", "HP ProBook 450", "Lenovo ThinkPad E14"]),
         ("Printer", ["HP LaserJet Pro M404", "Canon LBP6030", "Epson L3250"]),
         ("Network Switch", ["Cisco SG350-24", "TP-Link TL-SG1024"]), ("UPS", ["APC BX1100", "Luminous 1kVA"]),
         ("Server", ["Dell PowerEdge T40"]), ("Router", ["MikroTik RB4011"])]
SOFT = [("Windows 11 Pro", "23H2"), ("Windows 10 Pro", "22H2"), ("Microsoft Office", "2019"), ("Microsoft Office", "2021"),
        ("Tally Prime", "4.1"), ("AutoCAD", "2022"), ("Quick Heal Antivirus", "23.0"), ("SAP GUI", "7.70"), ("Adobe Reader", "DC")]
today = date.today()
assets = []
n = 0
for d in dept_id:
    for _ in range(random.randint(4, 7)):
        n += 1
        t, models = random.choice(TYPES if d != "Accounts" else TYPES[:3])
        pdate = today - timedelta(days=random.randint(60, 365 * 5))
        status = random.choices(["Active", "In Stock", "Under Repair", "Retired"], [75, 8, 10, 7])[0]
        cur.execute("""INSERT INTO hardware_assets(asset_tag,type,make_model,serial_no,purchase_date,warranty_until,location,department_id,assigned_user_id,status)
                       VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id""",
                    (f"AST-{n:04d}", t, random.choice(models), f"SN{random.randint(10**7,10**8-1)}", pdate,
                     pdate + timedelta(days=365 * random.choice([1, 3, 3, 5])), dict(DEPTS)[d], dept_id[d],
                     emp[d] if t in ("Desktop Computer", "Laptop") else None, status))
        aid = cur.fetchone()[0]; assets.append((aid, d, t, status))
        if t in ("Desktop Computer", "Laptop", "Server"):
            for s, v in random.sample(SOFT, random.randint(2, 4)):
                cur.execute("INSERT INTO software_inventory(name,version,license_details,license_expiry,asset_id) VALUES(%s,%s,%s,%s,%s)",
                            (s, v, random.choice(["Volume licence", "OEM", "Subscription", "Perpetual"]),
                             today + timedelta(days=random.randint(-120, 700)) if random.random() < .6 else None, aid))
        for k in range(random.randint(1, 2)):
            md = today - timedelta(days=random.randint(10, 400))
            rep = random.random() < .35
            cur.execute("INSERT INTO maintenance(asset_id,maint_type,maint_date,work_done,technician,next_due) VALUES(%s,%s,%s,%s,%s,%s)",
                        (aid, "Repair" if rep else "Preventive", md,
                         random.choice(["Replaced faulty part", "Replaced power supply", "Re-imaged system"]) if rep else
                         random.choice(["Cleaned and checked hardware", "Updated OS and antivirus", "Firmware update and cleaning"]),
                         random.choice(["Arun Kumar", "Meena Devi"]),
                         today + timedelta(days=random.randint(-20, 120)) if not rep else None))

ISSUES = [("Computer does not start", "Power light comes on but nothing displays."), ("Printer not working", "Paper jam light blinking, prints blank pages."),
          ("No network connection", "Cannot reach shared drive since morning."), ("Slow system", "Takes 10 minutes to boot."),
          ("Software licence error", "Application says licence expired."), ("UPS beeping continuously", "Battery backup alarm on."),
          ("Cannot send e-mail", "Outlook stuck on 'Disconnected'."), ("Monitor flickering", "Screen flickers every few seconds.")]
usable = [a for a in assets if a[3] != "Retired" and a[2] != "Server"]
for i in range(28):
    aid, d, _, _ = random.choice(usable)
    title, desc = random.choice(ISSUES)
    created = datetime.now() - timedelta(days=random.randint(0, 170), hours=random.randint(0, 20))
    status = random.choices(["Open", "In Progress", "Resolved", "Closed"], [20, 20, 15, 45])[0]
    cur.execute("""INSERT INTO tickets(requester_id,department_id,asset_id,title,description,priority,status,assigned_to,created_at,updated_at)
                   VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id""",
                (emp[d], dept_id[d], aid, title, desc, random.choice(["Low", "Medium", "Medium", "High", "Critical"]), status,
                 None if status == "Open" else random.choice(sup), created, created + timedelta(hours=random.randint(2, 70))))
    tid = cur.fetchone()[0]
    cur.execute("UPDATE tickets SET ticket_no='TKT-'||lpad(id::text,5,'0') WHERE id=%s", (tid,))
    flow = ["Open", "In Progress", "Resolved", "Closed"][: ["Open", "In Progress", "Resolved", "Closed"].index(status) + 1]
    for j, s in enumerate(flow):
        cur.execute("INSERT INTO ticket_history(ticket_id,status,remark,changed_by,changed_at) VALUES(%s,%s,%s,%s,%s)",
                    (tid, s, ["Ticket registered", "Assigned to support staff", "Problem fixed", "Resolution confirmed by requester"][j],
                     emp[d] if j in (0, 3) else sup[0], created + timedelta(hours=j * 6)))
conn.commit()
print("Done. Sign in with  admin/admin123  support/support123  user/user123  (change these passwords!)")
