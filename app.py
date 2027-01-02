import os
from datetime import datetime, date, timedelta
from decimal import Decimal, InvalidOperation
from functools import wraps

from flask import Flask, request, redirect, url_for, session, flash, render_template_string, abort
from flask_sqlalchemy import SQLAlchemy
from sqlalchemy import inspect, text
from werkzeug.security import generate_password_hash, check_password_hash

app = Flask(__name__, static_folder=".", static_url_path="/static")
app.config["SECRET_KEY"] = os.environ.get("SECRET_KEY", "change-this-before-launch")
db_url = os.environ.get("DATABASE_URL", "sqlite:///mogom.db")
if db_url.startswith("postgres://"):
    db_url = db_url.replace("postgres://", "postgresql://", 1)
app.config.update(
    SQLALCHEMY_DATABASE_URI=db_url,
    SQLALCHEMY_TRACK_MODIFICATIONS=False,
    MAX_CONTENT_LENGTH=10 * 1024 * 1024,
)
db = SQLAlchemy(app)

# ----------------------------- DATABASE MODELS -----------------------------

class User(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(80), unique=True, nullable=False)
    email = db.Column(db.String(254), unique=True, nullable=True)
    password_hash = db.Column(db.String(255), nullable=False)
    role = db.Column(db.String(40), nullable=False, default="agent")
    active = db.Column(db.Boolean, nullable=False, default=True)
    otp_hash = db.Column(db.String(255))
    otp_expires_at = db.Column(db.DateTime)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    def set_password(self, password):
        self.password_hash = generate_password_hash(password)

    def check_password(self, password):
        return bool(self.password_hash) and check_password_hash(self.password_hash, password)


class Customer(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column("full_name", db.String(160), nullable=False)
    phone = db.Column(db.String(30), unique=True, nullable=False, index=True)
    alternate_phone = db.Column(db.String(30))
    national_id = db.Column(db.String(40))
    location = db.Column(db.String(160))
    business_type = db.Column(db.String(120))
    address = db.Column(db.String(255))
    created_at = db.Column(db.DateTime, default=datetime.utcnow)


class Prospect(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column("full_name", db.String(160), nullable=False)
    phone = db.Column(db.String(30), nullable=False, index=True)
    interest = db.Column(db.String(120))
    location = db.Column(db.String(160))
    notes = db.Column(db.Text)
    status = db.Column(db.String(40), nullable=False, default="New")
    follow_up_date = db.Column(db.Date)
    assigned_to = db.Column(db.Integer, db.ForeignKey("user.id"))
    created_by = db.Column(db.Integer, db.ForeignKey("user.id"))
    sms_consent = db.Column(db.Boolean, default=False)
    welcome_sms_sent = db.Column(db.Boolean, default=False)
    converted_customer_id = db.Column(db.Integer, db.ForeignKey("customer.id"))
    created_at = db.Column(db.DateTime, default=datetime.utcnow)


class Loan(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    customer_id = db.Column(db.Integer, db.ForeignKey("customer.id"), nullable=False)
    loan_type = db.Column(db.String(80), nullable=False)
    principal = db.Column(db.Numeric(12, 2), nullable=False)
    interest_rate = db.Column(db.Numeric(5, 2), nullable=False)
    term_weeks = db.Column(db.Integer, nullable=False)
    purpose = db.Column(db.Text)
    status = db.Column(db.String(40), nullable=False, default="Pending")
    approval_stage = db.Column(db.Integer, nullable=False, default=0)
    applied_at = db.Column(db.DateTime, default=datetime.utcnow)
    approved_by = db.Column(db.Integer, db.ForeignKey("user.id"))
    disbursed_at = db.Column(db.DateTime)
    due_date = db.Column(db.Date)


class Payment(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    loan_id = db.Column(db.Integer, db.ForeignKey("loan.id"), nullable=False)
    amount = db.Column(db.Numeric(12, 2), nullable=False)
    method = db.Column(db.String(40), nullable=False, default="Cash")
    reference = db.Column(db.String(100))
    received_by = db.Column(db.Integer, db.ForeignKey("user.id"))
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    status = db.Column(db.String(30), default="Completed")


class Communication(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    customer_id = db.Column(db.Integer, db.ForeignKey("customer.id"))
    prospect_id = db.Column(db.Integer, db.ForeignKey("prospect.id"))
    channel = db.Column(db.String(40), nullable=False)
    message = db.Column(db.Text)
    outcome = db.Column(db.String(255))
    next_follow_up = db.Column(db.Date)
    employee_id = db.Column(db.Integer, db.ForeignKey("user.id"))
    created_at = db.Column(db.DateTime, default=datetime.utcnow)


class AuditLog(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(80))
    action = db.Column(db.String(160))
    details = db.Column(db.Text)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

# ----------------------------- HELPERS --------------------------------------

def current_username():
    return session.get("username", "")

def current_role():
    return session.get("role", "")

def login_required(fn):
    @wraps(fn)
    def wrapped(*args, **kwargs):
        if not session.get("logged_in"):
            return redirect(url_for("login"))
        return fn(*args, **kwargs)
    return wrapped

def roles_required(*roles):
    def decorator(fn):
        @wraps(fn)
        def wrapped(*args, **kwargs):
            if not session.get("logged_in"):
                return redirect(url_for("login"))
            if current_role() not in roles and current_role() != "admin":
                abort(403)
            return fn(*args, **kwargs)
        return wrapped
    return decorator

def money(value):
    try:
        return Decimal(str(value or "0")).quantize(Decimal("0.01"))
    except (InvalidOperation, ValueError):
        return Decimal("0.00")

def normalize_phone(value):
    digits = "".join(ch for ch in (value or "") if ch.isdigit())
    if digits.startswith("0") and len(digits) == 10:
        return "254" + digits[1:]
    if digits.startswith("254") and len(digits) == 12:
        return digits
    if digits.startswith("7") or digits.startswith("1"):
        if len(digits) == 9:
            return "254" + digits
    return digits

def loan_total(loan):
    return money(loan.principal) + money(loan.principal) * money(loan.interest_rate) / Decimal("100")

def paid_total(loan_id):
    rows = Payment.query.filter_by(loan_id=loan_id, status="Completed").all()
    return sum((money(p.amount) for p in rows), Decimal("0.00"))

def loan_balance(loan):
    return max(Decimal("0.00"), loan_total(loan) - paid_total(loan.id))

def audit(action, details=""):
    db.session.add(AuditLog(username=current_username(), action=action, details=details))

def bootstrap_database():
    """Create missing tables and add safe nullable/defaulted columns to older tables."""
    db.create_all()
    inspector = inspect(db.engine)
    additions = {
    "user": {
        "email": "VARCHAR(254)",
        "otp_hash": "VARCHAR(255)",
        "otp_expires_at": "TIMESTAMP",
        "created_at": "TIMESTAMP"
    },
    "customer": {
            "alternate_phone": "VARCHAR(30)", "national_id": "VARCHAR(40)",
            "location": "VARCHAR(160)", "business_type": "VARCHAR(120)",
            "address": "VARCHAR(255)", "created_at": "TIMESTAMP"
        },
        "prospect": {
            "interest": "VARCHAR(120)", "location": "VARCHAR(160)",
            "notes": "TEXT", "status": "VARCHAR(40) DEFAULT 'New'",
            "follow_up_date": "DATE", "assigned_to": "INTEGER",
            "created_by": "INTEGER", "sms_consent": "BOOLEAN DEFAULT FALSE",
            "welcome_sms_sent": "BOOLEAN DEFAULT FALSE",
            "converted_customer_id": "INTEGER", "created_at": "TIMESTAMP"
        },
        "loan": {
            "loan_type": "VARCHAR(80)", "principal": "NUMERIC(12,2)",
            "interest_rate": "NUMERIC(5,2)", "term_weeks": "INTEGER",
            "purpose": "TEXT", "status": "VARCHAR(40) DEFAULT 'Pending'",
            "approval_stage": "INTEGER DEFAULT 0", "applied_at": "TIMESTAMP",
            "approved_by": "INTEGER", "disbursed_at": "TIMESTAMP", "due_date": "DATE"
        },
        "payment": {
            "method": "VARCHAR(40) DEFAULT 'Cash'", "reference": "VARCHAR(100)",
            "received_by": "INTEGER", "created_at": "TIMESTAMP",
            "status": "VARCHAR(30) DEFAULT 'Completed'"
        },
        "communication": {
            "customer_id": "INTEGER", "prospect_id": "INTEGER",
            "channel": "VARCHAR(40)", "message": "TEXT", "outcome": "VARCHAR(255)",
            "next_follow_up": "DATE", "employee_id": "INTEGER", "created_at": "TIMESTAMP"
        }
    }
    for table, cols in additions.items():
        if table not in inspect(db.engine).get_table_names():
            continue
        existing = {c["name"] for c in inspect(db.engine).get_columns(table)}
        for col, definition in cols.items():
            if col not in existing:
                # Only additive columns are used; existing customer/loan/payment data is not dropped.
                db.session.execute(text(f'ALTER TABLE "{table}" ADD COLUMN "{col}" {definition}'))
    db.session.commit()
# ----------------------------- UI -------------------------------------------

BASE = """
<!doctype html><html><head><meta name="viewport" content="width=device-width, initial-scale=1">
<title>MOGOM INVESTMENT</title><style>
:root{--g:#075b38;--gold:#c9a227}*{box-sizing:border-box}
body{margin:0;background:#f3f6f4;font:15px Arial;color:#18251e}
header{background:var(--g);color:white;padding:16px 4%;display:flex;justify-content:space-between;gap:12px;flex-wrap:wrap}
header b{font-size:20px}header small{display:block;color:#f4d875;margin-top:4px}
nav{background:#06452c;padding:10px 4%;display:flex;gap:14px;flex-wrap:wrap}
nav a{color:white;text-decoration:none;font-weight:bold}
main{max-width:1100px;margin:22px auto;padding:0 14px}
.card{background:white;padding:18px;border-radius:10px;margin:12px 0;box-shadow:0 2px 8px #0001}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(220px,1fr));gap:12px}
input,select,textarea{width:100%;padding:11px;border:1px solid #ccd5cf;border-radius:6px;margin:5px 0 12px}
button,.btn{background:var(--g);color:white;border:0;padding:10px 15px;border-radius:6px;text-decoration:none;cursor:pointer;display:inline-block}
.warn{background:#fff4d7;padding:10px;border-radius:6px}.muted{color:#607067}
table{width:100%;border-collapse:collapse;background:white}th,td{text-align:left;padding:10px;border-bottom:1px solid #e5ebe7}
h2{color:var(--g)}.gold{color:var(--gold)}.right{float:right}
</style></head><body>

<header style="display:flex;flex-direction:column;align-items:center;text-align:center;gap:8px">

    <img src="{{url_for('static', filename='mogom-logo.png')}}"
         alt="MOGOM Logo"
         style="width:65px;height:65px;object-fit:contain;background:white;border-radius:8px;padding:4px">

    <b style="font-size:25px">MOGOM INVESTMENT</b>

    <small><i>Your Financial Partner</i></small>

</header>

{% if session.get('logged_in') %}<nav>
<a href="{{url_for('dashboard')}}">Dashboard</a><a href="{{url_for('customers')}}">Customers</a>
<a href="{{url_for('prospects')}}">Prospects</a><a href="{{url_for('loans')}}">Loans</a>
<a href="{{url_for('communications')}}">Communications</a>
{% if session.get('role') in ['admin','manager'] %}<a href="{{url_for('employees')}}">Employees</a>{% endif %}
<a href="{{url_for('logout')}}">Logout</a></nav>{% endif %}
<main>{% with messages=get_flashed_messages() %}{% for m in messages %}<div class="warn">{{m}}</div>{% endfor %}{% endwith %}
{{body|safe}}</main></body></html>
"""

def page(body, **context):
    return render_template_string(BASE, body=render_template_string(body, **context))

# ----------------------------- AUTH -----------------------------------------

@app.route("/")
def index():
    return redirect(url_for("dashboard") if session.get("logged_in") else url_for("login"))

@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        username = (request.form.get("username") or "").strip()
        password = request.form.get("password") or ""
        admin_user = os.environ.get("ADMIN_USERNAME", "Christian").strip()
        admin_password = os.environ.get("ADMIN_PASSWORD", "")
        if admin_password and username.lower() == admin_user.lower() and password == admin_password:
            session.clear()
            session.update(logged_in=True, username=admin_user, role="admin")
            return redirect(url_for("dashboard"))
        try:
            user = User.query.filter_by(username=username, active=True).first()
            if user and user.check_password(password):
                session.clear()
                session.update(logged_in=True, username=user.username, role=user.role)
                return redirect(url_for("dashboard"))
        except Exception:
            app.logger.exception("Employee login failed")
            db.session.rollback()
        flash("Incorrect username or password. Check ADMIN_USERNAME and ADMIN_PASSWORD in HCode.")
    return page("""
    <div class="card" style="max-width:430px;margin:35px auto"><h2>Sign in</h2>
    <form method="post"><label>Username</label><input name="username" required autocomplete="username">
    <label>Password / PIN</label><input name="password" type="password" required autocomplete="current-password">
    <button type="submit">Login</button></form></div>""")

@app.route("/logout")
def logout():
    session.clear()
    return redirect(url_for("login"))

# ----------------------------- DASHBOARD ------------------------------------

@app.route("/dashboard")
@login_required
def dashboard():
    active_loans = Loan.query.filter(Loan.status.in_(["Approved", "Disbursed", "Active"])).all()
    outstanding = sum((loan_balance(x) for x in active_loans), Decimal("0.00"))
    return page("""
    <h2>Dashboard</h2><div class="grid">
    <div class="card"><div class="muted">Customers</div><h2>{{customers}}</h2></div>
    <div class="card"><div class="muted">Prospects</div><h2>{{prospects}}</h2></div>
    <div class="card"><div class="muted">Loans</div><h2>{{loans}}</h2></div>
    <div class="card"><div class="muted">Outstanding (KES)</div><h2>{{'{:,.2f}'.format(outstanding)}}</h2></div>
    </div><div class="card"><h3>Services</h3>Business Loans | Financial Support</div>
    """, customers=Customer.query.count(), prospects=Prospect.query.count(),
       loans=Loan.query.count(), outstanding=float(outstanding))


# ----------------------------- CUSTOMERS ------------------------------------

@app.route("/customers", methods=["GET", "POST"])
@login_required
def customers():
    if request.method == "POST":
        name = (request.form.get("name") or "").strip()
        phone = normalize_phone(request.form.get("phone"))
        if not name or len(phone) != 12:
            flash("Enter a customer name and valid Kenyan phone number.")
        elif Customer.query.filter_by(phone=phone).first():
            flash("Existing customer: that phone number is already registered.")
        else:
            c = Customer(name=name, phone=phone,
                         alternate_phone=normalize_phone(request.form.get("alternate_phone")),
                         national_id=request.form.get("national_id","").strip(),
                         location=request.form.get("location","").strip(),
                         business_type=request.form.get("business_type","").strip(),
                         address=request.form.get("address","").strip())
            db.session.add(c); audit("Customer created", phone); db.session.commit()
            flash("Customer registered successfully.")
            return redirect(url_for("customers"))
    rows = Customer.query.order_by(Customer.created_at.desc()).all()
    return page("""
    <h2>Customers</h2><div class="card"><h3>Register customer</h3><form method="post" class="grid">
    <div>Name<input name="name" required></div><div>Phone<input name="phone" placeholder="07XXXXXXXX" required></div>
    <div>Alternate phone<input name="alternate_phone"></div><div>National ID<input name="national_id"></div>
    <div>Location / Market<input name="location"></div><div>Business type<input name="business_type"></div>
    <div>Address<input name="address"></div><div style="align-self:end"><button>Save customer</button></div>
    </form></div><div class="card"><h3>Customer register</h3><table><tr><th>Name</th><th>Phone</th><th>Location</th><th>Business</th></tr>
    {% for c in rows %}<tr><td>{{c.name}}</td><td>{{c.phone}}</td><td>{{c.location or '-'}}</td><td>{{c.business_type or '-'}}</td></tr>{% endfor %}</table></div>
    """, rows=rows)

# ----------------------------- PROSPECTS ------------------------------------

@app.route("/prospects", methods=["GET", "POST"])
@login_required
def prospects():
    if request.method == "POST":
        name = (request.form.get("name") or "").strip()
        phone = normalize_phone(request.form.get("phone"))
        if not name or len(phone) != 12:
            flash("Enter the prospect's name and a valid Kenyan phone number.")
        elif Customer.query.filter_by(phone=phone).first() or Prospect.query.filter_by(phone=phone).first():
            flash("EXISTING: this phone number is already registered as a customer or prospect.")
        else:
            p = Prospect(name=name, phone=phone,
                         interest=request.form.get("interest","").strip(),
                         location=request.form.get("location","").strip(),
                         notes=request.form.get("notes","").strip(),
                         status="New", created_by=None,
                         sms_consent=bool(request.form.get("sms_consent")))
            db.session.add(p); audit("Prospect created", phone); db.session.commit()
            flash("Prospect saved successfully.")
            return redirect(url_for("prospects"))
    term = request.args.get("q","").strip()
    query = Prospect.query
    if term:
        like = f"%{term}%"
        query = query.filter(db.or_(Prospect.name.ilike(like), Prospect.phone.ilike(like),
                                    Prospect.interest.ilike(like), Prospect.location.ilike(like)))
    rows = query.order_by(Prospect.created_at.desc()).all()
    return page("""
    <h2>Prospect management</h2><div class="card"><h3>Register prospect</h3>
    <form method="post" class="grid"><div>Name<input name="name" required></div>
    <div>Phone<input name="phone" placeholder="07XXXXXXXX" required></div>
    <div>Type of business / Interest<input name="interest"></div><div>Location<input name="location"></div>
    <div>Feedback / Notes<input name="notes"></div><div><label><input type="checkbox" name="sms_consent" value="1" style="width:auto"> Consents to SMS</label></div>
    <div style="align-self:end"><button>Save prospect</button></div></form></div>
    <div class="card"><form method="get"><input name="q" value="{{term}}" placeholder="Search name, phone, business or location"><button>Search</button></form>
    <table><tr><th>Name</th><th>Phone</th><th>Business</th><th>Location</th><th>Status</th><th></th></tr>
    {% for p in rows %}<tr><td>{{p.name}}</td><td>{{p.phone}}</td><td>{{p.interest or '-'}}</td><td>{{p.location or '-'}}</td><td>{{p.status}}</td>
    <td><a href="{{url_for('prospect_detail', prospect_id=p.id)}}">Open</a></td></tr>{% endfor %}</table></div>
    """, rows=rows, term=term)

@app.route("/prospects/<int:prospect_id>", methods=["GET", "POST"])
@login_required
def prospect_detail(prospect_id):
    p = Prospect.query.get_or_404(prospect_id)
    if request.method == "POST":
        action = request.form.get("action")
        if action == "convert":
            existing = Customer.query.filter_by(phone=p.phone).first()
            if existing:
                customer = existing
            else:
                customer = Customer(name=p.name, phone=p.phone, location=p.location,
                                    business_type=p.interest)
                db.session.add(customer); db.session.flush()
            p.converted_customer_id = customer.id
            p.status = "Converted"
            audit("Prospect converted", f"{p.id} -> customer {customer.id}")
            db.session.commit()
            flash("Prospect converted and linked to customer record.")
            return redirect(url_for("prospect_detail", prospect_id=p.id))
        if action == "update":
            status = request.form.get("status","New")
            if status not in ["New","Contacted","Interested","Not Interested","Converted"]:
                abort(400)
            if status == "Converted" and not p.converted_customer_id:
                flash("Use the Convert button to create/link the customer record.")
            else:
                p.status = status
                p.name = request.form.get("name",p.name).strip() or p.name
                p.interest = request.form.get("interest","").strip()
                p.location = request.form.get("location","").strip()
                p.notes = request.form.get("notes","").strip()
                follow = request.form.get("follow_up_date","")
                p.follow_up_date = date.fromisoformat(follow) if follow else None
                audit("Prospect updated", str(p.id)); db.session.commit()
                flash("Prospect updated.")
            return redirect(url_for("prospect_detail", prospect_id=p.id))
        if action == "communication":
            channel = request.form.get("channel","Call")
            if channel not in ["Call","SMS","WhatsApp","Email","In-person"]:
                abort(400)
            follow = request.form.get("next_follow_up","")
            record = Communication(prospect_id=p.id, channel=channel,
                message=request.form.get("message","").strip(),
                outcome=request.form.get("outcome","").strip(),
                next_follow_up=date.fromisoformat(follow) if follow else None)
            db.session.add(record)
            if follow: p.follow_up_date = date.fromisoformat(follow)
            audit("Prospect communication logged", str(p.id)); db.session.commit()
            flash("Communication history saved.")
            return redirect(url_for("prospect_detail", prospect_id=p.id))
    history = Communication.query.filter_by(prospect_id=p.id).order_by(Communication.created_at.desc()).all()
    return page("""
    <h2>Prospect: {{p.name}}</h2><div class="card"><form method="post"><input type="hidden" name="action" value="update">
    <div class="grid"><div>Name<input name="name" value="{{p.name}}" required></div>
    <div>Phone<input value="{{p.phone}}" disabled></div><div>Business / Interest<input name="interest" value="{{p.interest or ''}}"></div>
    <div>Location<input name="location" value="{{p.location or ''}}"></div>
    <div>Status<select name="status">{% for s in ['New','Contacted','Interested','Not Interested','Converted'] %}<option {% if p.status==s %}selected{% endif %}>{{s}}</option>{% endfor %}</select></div>
    <div>Follow-up date<input type="date" name="follow_up_date" value="{{p.follow_up_date or ''}}"></div></div>
    <label>Feedback / Notes</label><textarea name="notes">{{p.notes or ''}}</textarea><button>Update prospect</button></form>
    {% if not p.converted_customer_id %}<form method="post" style="margin-top:12px"><input type="hidden" name="action" value="convert"><button>Convert to customer</button></form>{% else %}<p>Converted customer ID: {{p.converted_customer_id}}</p>{% endif %}
    </div><div class="card"><h3>Record communication</h3><form method="post"><input type="hidden" name="action" value="communication">
    <div class="grid"><div>Channel<select name="channel">{% for c in ['Call','SMS','WhatsApp','Email','In-person'] %}<option>{{c}}</option>{% endfor %}</select></div>
    <div>Next follow-up<input type="date" name="next_follow_up"></div></div>
    <label>Message</label><textarea name="message"></textarea><label>Outcome</label><input name="outcome"><button>Save communication</button></form></div>
    <div class="card"><h3>Communication history</h3><table><tr><th>Date</th><th>Channel</th><th>Message</th><th>Outcome</th><th>Follow-up</th></tr>
    {% for h in history %}<tr><td>{{h.created_at.strftime('%Y-%m-%d %H:%M')}}</td><td>{{h.channel}}</td><td>{{h.message or '-'}}</td><td>{{h.outcome or '-'}}</td><td>{{h.next_follow_up or '-'}}</td></tr>{% endfor %}</table></div>
    """, p=p, history=history)

# ----------------------------- LOANS ----------------------------------------


@app.route("/loans", methods=["GET", "POST"])
@login_required
def loans():
    role = current_role()

    if request.method == "POST":
        if role not in ["admin", "loan_officer"]:
            abort(403)

        customer_id = request.form.get("customer_id", type=int)
        customer = db.session.get(Customer, customer_id) if customer_id else None
        principal = money(request.form.get("principal"))
        kind = request.form.get("loan_type")
        weeks = request.form.get("term_weeks", type=int)
        rate = Decimal("22.00") if weeks == 4 else Decimal("26.00") if weeks == 8 else None

        if not customer or principal < 5000 or principal > 150000 or weeks not in [4, 8] or not rate:
            flash("Select a customer, enter KES 5,000–150,000 and choose a valid 4- or 8-week term.")
        elif kind not in ["Maziwa loan", "Service loan", "Shops loan"]:
            flash("Select a valid loan product.")
        elif kind == "Shops loan" and weeks != 8:
            flash("Shops loan is an 8-week product.")
        elif kind in ["Maziwa loan", "Service loan"] and weeks != 4:
            flash("Maziwa and Service loans are 4-week products.")
        else:
            due = date.today() + timedelta(weeks=weeks)

            loan = Loan(
                customer_id=customer.id,
                loan_type=kind,
                principal=principal,
                interest_rate=rate,
                term_weeks=weeks,
                purpose=request.form.get("purpose", "").strip(),
                status="First Approval Pending",
                approval_stage=0,
                due_date=due
            )

            db.session.add(loan)
            audit("Loan application submitted", customer.phone)
            db.session.commit()

            flash("Loan application submitted. It is now awaiting Branch Manager approval.")
            return redirect(url_for("loans"))

    rows = Loan.query.order_by(Loan.applied_at.desc()).all()
    customers_list = Customer.query.order_by(Customer.name).all()

    latest_feedback = {}
    for l in rows:
        approval = LoanApproval.query.filter_by(
            loan_id=l.id
        ).order_by(LoanApproval.decided_at.desc(), LoanApproval.id.desc()).first()

        latest_feedback[l.id] = (
            f"{approval.approver_name}: {approval.decision} - {approval.feedback or 'No comment'}"
            if approval else "Awaiting first approval"
        )

    return page("""
    <h2>All Loan Requests</h2>

    {% if session.get('role') in ['admin', 'loan_officer'] %}
    <div class="card">
        <h3>New loan application</h3>
        <form method="post" class="grid">
            <div>Customer
                <select name="customer_id" required>
                    <option value="">Choose customer</option>
                    {% for c in customers_list %}
                    <option value="{{c.id}}">{{c.name}} - {{c.phone}}</option>
                    {% endfor %}
                </select>
            </div>
            <div>Loan product
                <select name="loan_type">
                    <option>Maziwa loan</option>
                    <option>Service loan</option>
                    <option>Shops loan</option>
                </select>
            </div>
            <div>Amount (KES)
                <input name="principal" type="number" min="5000" max="150000" required>
            </div>
            <div>Term
                <select name="term_weeks">
                    <option value="4">4 weeks - 22%</option>
                    <option value="8">8 weeks - 26%</option>
                </select>
            </div>
            <div>Purpose
                <input name="purpose">
            </div>
            <div style="align-self:end">
                <button>Submit application</button>
            </div>
        </form>
    </div>
    {% endif %}

    <div class="card">
        <h3>All Loan Requests</h3>
        <table>
            <tr>
                <th>ID</th>
                <th>Customer</th>
                <th>Product</th>
                <th>Principal</th>
                <th>Status / Stage</th>
                <th>Latest approval feedback</th>
                <th>Balance</th>
                <th>Action</th>
            </tr>
            {% for l in rows %}
            <tr>
                <td>{{l.id}}</td>
                <td>{{customer_names.get(l.customer_id, '-')}}</td>
                <td>{{l.loan_type}}</td>
                <td>{{l.principal}}</td>
                <td>{{l.status}}</td>
                <td>{{latest_feedback.get(l.id, '-')}}</td>
                <td>{{balances[l.id]}}</td>
                <td><a href="{{url_for('loan_detail', loan_id=l.id)}}">Open</a></td>
            </tr>
            {% endfor %}
        </table>
    </div>
    """,
    rows=rows,
    customers_list=customers_list,
    customer_names={c.id: c.name for c in customers_list},
    balances={l.id: float(loan_balance(l)) for l in rows},
    latest_feedback=latest_feedback)


@app.route("/loans/<int:loan_id>", methods=["GET", "POST"])
@login_required
def loan_detail(loan_id):
    loan = Loan.query.get_or_404(loan_id)
    role = current_role()

    approval_roles = {
        0: "branch_manager",
        1: "second_approver",
        2: "final_approver"
    }

    approval_statuses = {
        0: "First Approval Pending",
        1: "Second Approval Pending",
        2: "Final Approval Pending"
    }

    if request.method == "POST":
        action = request.form.get("action")

        if action in ["approve", "reject"]:
            stage = loan.approval_stage
            required_role = approval_roles.get(stage)

            if role != "admin" and role != required_role:
                abort(403)

            if loan.status != approval_statuses.get(stage):
                flash("This loan is not awaiting approval at this stage.")
                return redirect(url_for("loan_detail", loan_id=loan.id))

            actor = User.query.filter_by(
                username=session.get("username", "")
            ).first()

            approver_name = actor.username if actor else (
                "Administrator" if role == "admin" else role.replace("_", " ").title()
            )

            decision = "Approved" if action == "approve" else "Rejected"
            feedback = request.form.get("feedback", "").strip()

            approval = LoanApproval(
                loan_id=loan.id,
                stage=stage + 1,
                approver_role=role,
                approver_name=approver_name,
                decision=decision,
                feedback=feedback
            )

            db.session.add(approval)

            if action == "reject":
                loan.status = "Rejected"
                audit("Loan application rejected", str(loan.id))
                db.session.commit()
                flash("Loan rejected. It will not proceed to another approval stage.")

            else:
                loan.approval_stage = stage + 1

                if stage == 0:
                    loan.status = "Second Approval Pending"
                elif stage == 1:
                    loan.status = "Final Approval Pending"
                elif stage == 2:
                    loan.status = "Approved - Awaiting Disbursement"
                    loan.approved_by = actor.id if actor else None

                audit("Loan approval recorded", str(loan.id))
                db.session.commit()
                flash("Approval recorded. The loan has moved to the next stage.")

        elif action == "disburse":
            if role not in ["admin", "finance"]:
                abort(403)

            if loan.status != "Approved - Awaiting Disbursement":
                flash("The loan must pass all three approval stages before disbursement.")
            else:
                loan.status = "Disbursed"
                loan.disbursed_at = datetime.utcnow()
                audit("Loan disbursed", str(loan.id))
                db.session.commit()
                flash("Loan successfully marked as disbursed.")

        elif action == "payment":
            if role not in ["admin", "finance", "loan_officer"]:
                abort(403)

            amount = money(request.form.get("amount"))

            if loan.status not in ["Disbursed", "Active"] or amount <= 0 or amount > loan_balance(loan):
                flash("Payment must be positive and cannot exceed the outstanding balance.")
            else:
                db.session.add(Payment(
                    loan_id=loan.id,
                    amount=amount,
                    method=request.form.get("method", "Cash"),
                    reference=request.form.get("reference", "").strip()
                ))

                db.session.flush()

                if loan_balance(loan) - amount <= 0:
                    loan.status = "Completed"

                audit("Loan payment received", str(loan.id))
                db.session.commit()
                flash("Payment recorded.")

        return redirect(url_for("loan_detail", loan_id=loan.id))

    customer = db.session.get(Customer, loan.customer_id)

    payments = Payment.query.filter_by(
        loan_id=loan.id,
        status="Completed"
    ).order_by(Payment.created_at.desc()).all()

    approval_history = LoanApproval.query.filter_by(
        loan_id=loan.id
    ).order_by(LoanApproval.stage.asc()).all()

    expected_role = approval_roles.get(loan.approval_stage)

    return page("""
    <h2>Loan #{{loan.id}}</h2>

    <div class="card">
        <p>Customer: {{customer.name if customer else '-'}}</p>
        <p>Product: {{loan.loan_type}} | Principal: KES {{loan.principal}} | Interest: {{loan.interest_rate}}%</p>
        <p>Term: {{loan.term_weeks}} weeks | Total due: KES {{total}} | Paid: KES {{paid}} | Balance: KES {{balance}}</p>
        <p>Status: <b>{{loan.status}}</b></p>
        <p>Approval progress: {{loan.approval_stage}}/3</p>
        <p>Due: {{loan.due_date}}</p>

        {% if loan.status in ['First Approval Pending', 'Second Approval Pending', 'Final Approval Pending'] and (session.get('role') == 'admin' or session.get('role') == expected_role) %}
        <form method="post">
            <h3>Approval feedback</h3>
            <textarea name="feedback" placeholder="Enter approval or rejection comments"></textarea>
            <button name="action" value="approve">Approve this stage</button>
            <button name="action" value="reject" onclick="return confirm('Are you sure you want to reject this loan?')">Reject loan</button>
        </form>
        {% endif %}

        {% if loan.status == 'Approved - Awaiting Disbursement' and session.get('role') in ['admin', 'finance'] %}
        <form method="post">
            <input type="hidden" name="action" value="disburse">
            <button>Confirm disbursement</button>
        </form>
        {% endif %}
    </div>

    <div class="card">
        <h3>Approval history</h3>
        <table>
            <tr>
                <th>Stage</th>
                <th>Approver</th>
                <th>Role</th>
                <th>Decision</th>
                <th>Feedback</th>
                <th>Date and time</th>
            </tr>
            {% for a in approval_history %}
            <tr>
                <td>{{a.stage}}</td>
                <td>{{a.approver_name}}</td>
                <td>{{a.approver_role.replace('_', ' ').title()}}</td>
                <td>{{a.decision}}</td>
                <td>{{a.feedback or '-'}}</td>
                <td>{{a.decided_at}}</td>
            </tr>
            {% else %}
            <tr><td colspan="6">No approval activity recorded yet.</td></tr>
            {% endfor %}
        </table>
    </div>

    {% if loan.status in ['Disbursed', 'Active'] %}
    <div class="card">
        <h3>Record repayment</h3>
        <form method="post" class="grid">
            <input type="hidden" name="action" value="payment">
            <div>Amount
                <input name="amount" type="number" min="1" step="0.01" required>
            </div>
            <div>Method
                <select name="method">
                    <option>M-Pesa</option>
                    <option>Cash</option>
                    <option>Bank</option>
                </select>
            </div>
            <div>Reference
                <input name="reference">
            </div>
            <div style="align-self:end">
                <button>Save payment</button>
            </div>
        </form>
    </div>
    {% endif %}

    <div class="card">
        <h3>Repayment history</h3>
        <table>
            <tr>
                <th>Date</th>
                <th>Amount</th>
                <th>Method</th>
                <th>Reference</th>
            </tr>
            {% for p in payments %}
            <tr>
                <td>{{p.created_at.strftime('%Y-%m-%d')}}</td>
                <td>{{p.amount}}</td>
                <td>{{p.method}}</td>
                <td>{{p.reference or '-'}}</td>
            </tr>
            {% endfor %}
        </table>
    </div>
    """,
    loan=loan,
    customer=customer,
    total=loan_total(loan),
    paid=paid_total(loan.id),
    balance=loan_balance(loan),
    payments=payments,
    approval_history=approval_history,
    expected_role=expected_role)


# ----------------------------- COMMUNICATIONS -------------------------------

@app.route("/communications")
@login_required
def communications():
    rows = Communication.query.order_by(Communication.created_at.desc()).limit(300).all()
    return page("""
    <h2>Communication history</h2><div class="card"><table><tr><th>Date</th><th>Channel</th><th>Customer ID</th><th>Prospect ID</th><th>Message</th><th>Outcome</th></tr>
    {% for x in rows %}<tr><td>{{x.created_at.strftime('%Y-%m-%d %H:%M')}}</td><td>{{x.channel}}</td><td>{{x.customer_id or '-'}}</td><td>{{x.prospect_id or '-'}}</td><td>{{x.message or '-'}}</td><td>{{x.outcome or '-'}}</td></tr>{% endfor %}</table></div>
    """, rows=rows)
# ----------------------------- EMPLOYEES ------------------------------------


@app.route("/employees", methods=["GET", "POST"])
@roles_required("admin")
def employees():
    if request.method == "POST":
        action = request.form.get("action", "")
        user_id = request.form.get("user_id", type=int)
        u = User.query.get(user_id) if user_id else None

        if action == "create":
            username = request.form.get("username", "").strip()
            email = request.form.get("email", "").strip().lower()
            password = request.form.get("password", "")
            role = request.form.get("role", "agent")

            <option value="loan_officer">Loan Officer</option>
<option value="branch_manager">Branch Manager</option>
<option value="second_approver">Second Approver</option>
<option value="final_approver">Final Approver</option>
<option value="finance">Finance</option>

            if not username or len(password) < 4:
                flash("Enter a username and password of at least 4 characters.")

            elif not email or "@" not in email:
                flash("Enter a valid employee email address.")

            elif role not in valid_roles:
                flash("Invalid employee role.")

            elif User.query.filter_by(username=username).first():
                flash("That username already exists.")

            elif User.query.filter_by(email=email).first():
                flash("That email address is already registered.")

            else:
                u = User(
                    username=username,
                    email=email,
                    role=role,
                    active=True
                )
                u.set_password(password)
                db.session.add(u)
                audit("Employee created", username)
                db.session.commit()
                flash("Employee account created successfully.")

        elif not u:
            flash("Employee not found.")

        elif u.role == "admin":
            flash("Admin accounts are protected.")

        elif action == "toggle":
            u.active = not u.active
            audit("Employee status changed", u.username)
            db.session.commit()
            flash("Employee account status updated.")

        elif action == "reset":
            password = request.form.get("new_password", "")
            if len(password) < 4:
                flash("New password must have at least 4 characters.")
            else:
                u.set_password(password)
                audit("Employee password reset", u.username)
                db.session.commit()
                flash("Employee password reset successfully.")

        elif action == "delete":
            username = u.username
            audit("Employee account deleted", username)
            try:
                db.session.delete(u)
                db.session.commit()
                flash("Employee account permanently deleted.")
            except Exception:
                db.session.rollback()
                flash(
                    "Deletion failed. This employee may have linked "
                    "records that must be preserved."
                )

        return redirect(url_for("employees"))

    users = User.query.order_by(User.username).all()
    selected_id = request.args.get("view", type=int)
    selected_user = User.query.get(selected_id) if selected_id else None

    return page("""
    <h2>Employee Management</h2>

    <div class="card">
    <h3>Create Employee</h3>
    <form method="post" class="grid">
    <input type="hidden" name="action" value="create">

    <div>
    Username
    <input name="username" required>
    </div>

    <div>
    Employee Email
    <input name="email" type="email" required>
    </div>

    <div>
    Temporary password / PIN
    <input name="password" type="password" required>
    </div>

    <div>
    Role
    <option value="loan_officer">Loan Officer</option>
<option value="branch_manager">Branch Manager</option>
<option value="second_approver">Second Approver</option>
<option value="final_approver">Final Approver</option>
<option value="finance">Finance</option>
    </select>
    </div>

    <div style="align-self:end">
    <button type="submit">Create employee</button>
    </div>
    </form>
    </div>

    {% if selected_user %}
    <div class="card">
    <h3>Employee Details</h3>
    <p><b>Username:</b> {{selected_user.username}}</p>
    <p><b>Email:</b> {{selected_user.email}}</p>
    <p><b>Role:</b> {{selected_user.role}}</p>
    <p><b>Status:</b>
    {{'Active' if selected_user.active else 'Deactivated'}}
    </p>
    <a href="{{url_for('employees')}}">Close details</a>
    </div>
    {% endif %}

    <div class="card">
    <h3>Employee Accounts</h3>

    <table>
    <tr>
    <th>Username</th>
    <th>Role</th>
    <th>Status</th>
    <th>Management</th>
    </tr>

    {% for u in users %}
    <tr>
    <td>{{u.username}}</td>
    <td>{{u.role}}</td>
    <td>{{'Active' if u.active else 'Deactivated'}}</td>

    <td>
    <a href="{{url_for('employees', view=u.id)}}">View</a>

    {% if u.role != 'admin' %}

    <form method="post" style="margin-top:8px">
    <input type="hidden" name="user_id" value="{{u.id}}">
    <input type="hidden" name="action" value="toggle">
    <button type="submit">
    {{'Deactivate' if u.active else 'Activate'}}
    </button>
    </form>

    <form method="post" style="margin-top:8px">
    <input type="hidden" name="user_id" value="{{u.id}}">
    <input type="hidden" name="action" value="reset">
    <input name="new_password" type="password"
    placeholder="New password / PIN" required>
    <button type="submit">Reset PIN</button>
    </form>

    <form method="post" style="margin-top:8px"
    onsubmit="return confirm('Permanently delete this employee account?');">
    <input type="hidden" name="user_id" value="{{u.id}}">
    <input type="hidden" name="action" value="delete">
    <button type="submit"
    style="background:#b91c1c;color:white">
    Delete Employee
    </button>
    </form>

    {% else %}
    Protected Admin Account
    {% endif %}

    </td>
    </tr>
    {% endfor %}
    </table>
    </div>
    """, users=users, selected_user=selected_user)





# ----------------------------- SYSTEM ---------------------------------------

@app.route("/health")
def health():
    try:
        db.session.execute(text("SELECT 1"))
        return {"status":"ok","database":"connected"}, 200
    except Exception:
        db.session.rollback()
        app.logger.exception("Health check database failure")
        return {"status":"error","database":"unavailable"}, 503

@app.errorhandler(403)
def forbidden(error):
    return page("<div class='card'><h2>Access denied</h2><p>You do not have permission to perform this action.</p></div>"), 403

@app.errorhandler(404)
def not_found(error):
    return page("<div class='card'><h2>Page not found</h2><a href='{{url_for(\"dashboard\")}}'>Return to dashboard</a></div>"), 404

@app.errorhandler(500)
def server_error(error):
    db.session.rollback()
    app.logger.exception("Unhandled application error")
    return page("<div class='card'><h2>Something went wrong</h2><p>The error has been recorded in HCode Logs. Your records have not been intentionally deleted.</p><a href='{{url_for(\"dashboard\")}}'>Return to dashboard</a></div>"), 500

with app.app_context():

    # Safe database migration: audit_log.details
    with db.engine.begin() as connection:
        connection.execute(text("""
            ALTER TABLE audit_log
            ADD COLUMN IF NOT EXISTS details VARCHAR(255)
        """))

    try:
        bootstrap_database()
    except Exception:
        db.session.rollback()
        app.logger.exception("Database initialization/migration failed")

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 3000)))
