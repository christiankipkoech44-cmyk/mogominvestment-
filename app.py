import os
import uuid
from datetime import datetime, date
from decimal import Decimal, InvalidOperation
from functools import wraps

import requests
from flask import (
    Flask, request, redirect, url_for, session, flash,
    render_template_string, abort, send_from_directory
)
from flask_sqlalchemy import SQLAlchemy
from sqlalchemy import text
from werkzeug.security import check_password_hash, generate_password_hash
from werkzeug.utils import secure_filename

# ------------------------------------------------------------
# MOGOM INVESTMENT - single-file Flask loan management system
# ------------------------------------------------------------

app = Flask(__name__)
app.config["SECRET_KEY"] = os.environ.get("SECRET_KEY", "change-this-secret-key")

db_url = os.environ.get("DATABASE_URL", "sqlite:///mogom.db")
if db_url.startswith("postgres://"):
    db_url = db_url.replace("postgres://", "postgresql://", 1)

app.config["SQLALCHEMY_DATABASE_URI"] = db_url
app.config["SQLALCHEMY_TRACK_MODIFICATIONS"] = False
app.config["MAX_CONTENT_LENGTH"] = 10 * 1024 * 1024
app.config["UPLOAD_FOLDER"] = os.environ.get("UPLOAD_FOLDER", "uploads")
os.makedirs(app.config["UPLOAD_FOLDER"], exist_ok=True)

db = SQLAlchemy(app)

# ----------------------------- Models -----------------------------

class User(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(80), unique=True, nullable=False)
    password_hash = db.Column(db.String(255), nullable=False)
    role = db.Column(db.String(20), default="employee", nullable=False)
    active = db.Column(db.Boolean, default=True, nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    def set_password(self, password):
        self.password_hash = generate_password_hash(password)

    def check_password(self, password):
        return check_password_hash(self.password_hash, password)




class Customer(db.Model):
    id = db.Column(db.Integer, primary_key=True)

    # Python uses name; PostgreSQL stores it as full_name.
    name = db.Column("full_name", db.String(160), nullable=False)

    phone = db.Column(db.String(30), nullable=False, index=True)
    national_id = db.Column(db.String(50), index=True)
    address = db.Column(db.String(255))
    occupation = db.Column(db.String(160))
    created_at = db.Column(db.DateTime)

    loans = db.relationship("Loan", backref="customer", lazy=True)


class Prospect(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(160), nullable=False)
    phone = db.Column(db.String(30), nullable=False, index=True)
    interest = db.Column(db.String(100))
    notes = db.Column(db.Text)
    status = db.Column(db.String(40), default="New", nullable=False)
    follow_up_date = db.Column(db.Date)
    assigned_to = db.Column(db.Integer, db.ForeignKey("user.id"))
    sms_consent = db.Column(db.Boolean, default=True, nullable=False)
    welcome_sms_sent = db.Column(db.Boolean, default=False, nullable=False)
    converted_customer_id = db.Column(db.Integer, db.ForeignKey("customer.id"))
    created_by = db.Column(db.Integer, db.ForeignKey("user.id"))
    created_at = db.Column(db.DateTime, default=datetime.utcnow)


class Loan(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    customer_id = db.Column(db.Integer, db.ForeignKey("customer.id"), nullable=False)
    loan_type = db.Column(db.String(80), nullable=False)
    principal = db.Column(db.Numeric(14, 2), nullable=False)
    interest_rate = db.Column(db.Numeric(7, 2), default=0)
    term_months = db.Column(db.Integer, default=1)
    purpose = db.Column(db.Text)
    status = db.Column(db.String(30), default="Pending", nullable=False)
    applied_at = db.Column(db.DateTime, default=datetime.utcnow)
    approved_at = db.Column(db.DateTime)
    approved_by = db.Column(db.Integer, db.ForeignKey("user.id"))
    payments = db.relationship("Payment", backref="loan", lazy=True)


class Payment(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    loan_id = db.Column(db.Integer, db.ForeignKey("loan.id"), nullable=False)
    amount = db.Column(db.Numeric(14, 2), nullable=False)
    method = db.Column(db.String(50), default="Cash")
    reference = db.Column(db.String(100))
    received_by = db.Column(db.Integer, db.ForeignKey("user.id"))
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    status = db.Column(db.String(30), default="Completed", nullable=False)
    void_reason = db.Column(db.Text)
    voided_by = db.Column(db.Integer, db.ForeignKey("user.id"))
    voided_at = db.Column(db.DateTime)


class Communication(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    customer_id = db.Column(db.Integer, db.ForeignKey("customer.id"))
    prospect_id = db.Column(db.Integer, db.ForeignKey("prospect.id"))
    channel = db.Column(db.String(30), nullable=False)
    message = db.Column(db.Text, nullable=False)
    outcome = db.Column(db.String(160))
    next_follow_up = db.Column(db.Date)
    employee_id = db.Column(db.Integer, db.ForeignKey("user.id"))
    created_at = db.Column(db.DateTime, default=datetime.utcnow)


class SMSLog(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    recipient = db.Column(db.String(30), nullable=False)
    category = db.Column(db.String(50), nullable=False)
    message = db.Column(db.Text, nullable=False)
    status = db.Column(db.String(30), default="Pending")
    provider_response = db.Column(db.Text)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)


class Setting(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    key = db.Column(db.String(100), unique=True, nullable=False)
    value = db.Column(db.Text)


class AuditLog(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(80))
    action = db.Column(db.Text, nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)


class Document(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    customer_id = db.Column(db.Integer, db.ForeignKey("customer.id"), nullable=False)
    filename = db.Column(db.String(255), nullable=False)
    stored_name = db.Column(db.String(255), nullable=False)
    uploaded_by = db.Column(db.Integer, db.ForeignKey("user.id"))
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

with app.app_context():
    db.create_all()

    db.session.execute(text("""
        ALTER TABLE prospect
        ADD COLUMN IF NOT EXISTS name VARCHAR(160)
    """))

    db.session.execute(text("""
        ALTER TABLE prospect
        ADD COLUMN IF NOT EXISTS follow_up_date DATE
    """))

    db.session.execute(text("""
        ALTER TABLE prospect
        ADD COLUMN IF NOT EXISTS assigned_to INTEGER
    """))

    db.session.execute(text("""
        ALTER TABLE prospect
        ADD COLUMN IF NOT EXISTS welcome_sms_sent BOOLEAN DEFAULT FALSE
    """))

    db.session.execute(text("""
        ALTER TABLE prospect
        ADD COLUMN IF NOT EXISTS created_by INTEGER
    """))

    db.session.execute(text("""
        UPDATE prospect
        SET name = full_name
        WHERE name IS NULL
    """))

    db.session.execute(text("""
        UPDATE prospect
        SET follow_up_date = next_followup
        WHERE follow_up_date IS NULL
    """))

    db.session.commit()


@app.route("/health")
def health():
    return {"status": "ok"}, 200


# ============================================================
# AUTHENTICATION AND DASHBOARD
# ============================================================

def login_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if not session.get("logged_in"):
            return redirect(url_for("login"))
        return view(*args, **kwargs)
    return wrapped


@app.route("/")
def home():
    if session.get("logged_in"):
        return redirect(url_for("dashboard"))
    return redirect(url_for("login"))


@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")

        admin_username = os.environ.get("ADMIN_USERNAME", "Christian")
        admin_password = os.environ.get("ADMIN_PASSWORD", "")

        # Administrator login
        if username == admin_username and admin_password and password == admin_password:
            session.clear()
            session["logged_in"] = True
            session["username"] = username
            session["role"] = "admin"
            return redirect(url_for("dashboard"))

        # Employee login
        employee = User.query.filter_by(
            username=username,
            active=True
        ).first()

        if employee and employee.check_password(password):
            session.clear()
            session["logged_in"] = True
            session["username"] = employee.username
            session["user_id"] = employee.id
            session["role"] = employee.role
            return redirect(url_for("dashboard"))

        flash("Incorrect username or password.")

    return render_template_string("""
    <!DOCTYPE html>
    <html>
    <head>
        <title>MOGOM INVESTMENT Login</title>
        <meta name="viewport" content="width=device-width, initial-scale=1">
        <style>
            body {
                margin:0;
                font-family:Arial;
                background:#f1f5f2;
                min-height:100vh;
                display:flex;
                justify-content:center;
                align-items:center;
            }
            .box {
                background:white;
                width:85%;
                max-width:380px;
                padding:28px;
                border-radius:12px;
                box-shadow:0 4px 20px #0002;
            }
            h2 {color:#075b35;text-align:center;}
            .tagline {
                text-align:center;
                color:#b18a35;
                font-style:italic;
            }
            input {
                width:100%;
                box-sizing:border-box;
                padding:13px;
                margin:10px 0;
                border:1px solid #ccc;
                border-radius:6px;
            }
            button {
                width:100%;
                padding:13px;
                background:#075b35;
                color:white;
                border:0;
                border-radius:6px;
            }
            .message {color:#b00020;text-align:center;}
        </style>
    </head>
    <body>
        <div class="box">
            <h2>MOGOM INVESTMENT</h2>
            <p class="tagline">Your Financial Partner</p>
            <h3 style="text-align:center">Login</h3>

            {% with messages = get_flashed_messages() %}
                {% for message in messages %}
                    <p class="message">{{ message }}</p>
                {% endfor %}
            {% endwith %}

            <form method="POST">
                <input name="username" placeholder="Username" required>
                <input name="password" type="password"
                       placeholder="Password" required>
                <button type="submit">Login</button>
            </form>
        </div>
    </body>
    </html>
    """)


@app.route("/logout")
def logout():
    session.clear()
    return redirect(url_for("login"))


@app.route("/dashboard")
@login_required
def dashboard():
    customer_count = Customer.query.count()
    prospect_count = Prospect.query.count()
    loan_count = Loan.query.count()

    return render_template_string("""
    <!DOCTYPE html>
    <html>
    <head>
        <title>MOGOM Dashboard</title>
        <meta name="viewport" content="width=device-width, initial-scale=1">
        <style>
            body {margin:0;font-family:Arial;background:#f1f5f2;}
            header {background:#075b35;color:white;padding:20px;}
            nav {background:#064629;padding:14px;}
            nav a {color:white;text-decoration:none;margin:8px;}
            main {padding:20px;}
            .card {
                background:white;padding:20px;margin:12px 0;
                border-radius:9px;
            }
            .number {font-size:25px;color:#075b35;font-weight:bold;}
        </style>
    </head>
    <body>
        <header>
            <h2>MOGOM INVESTMENT</h2>
            <i style="color:#e5c36c">Your Financial Partner</i>
            <p>Loan Management System</p>
        </header>

        <nav>
            <a href="/dashboard">Dashboard</a>
            <a href="/customers">Customers</a>
            <a href="/customers/new">Add Customer</a>
            <a href="/prospects">Prospects</a>
            <a href="/loans">Loans</a>
            <a href="/logout">Logout</a>
        </nav>

        <main>
            <div class="card">
                <h3>Welcome, {{ username }}</h3>
                <p>Responsible lending. Reliable service. Clear records.</p>
            </div>

            <div class="card">
                <h3>Registered Customers</h3>
                <div class="number">{{ customer_count }}</div>
            </div>

            <div class="card">
                <h3>Prospects</h3>
                <div class="number">{{ prospect_count }}</div>
            </div>

            <div class="card">
                <h3>Loan Applications</h3>
                <div class="number">{{ loan_count }}</div>
            </div>
        </main>
    </body>
    </html>
    """,
        username=session.get("username", "Christian"),
    customer_count=customer_count,
    prospect_count=prospect_count,
    loan_count=loan_count
    )
    

# ============================================================
# CUSTOMER MANAGEMENT
# ============================================================

@app.route("/customers")
@login_required
def customers():
    search = request.args.get("search", "").strip()

    query = Customer.query

    if search:
        query = query.filter(
            db.or_(
                Customer.name.ilike(f"%{search}%"),
                Customer.phone.ilike(f"%{search}%"),
                Customer.national_id.ilike(f"%{search}%")
            )
        )

    customer_list = query.order_by(Customer.created_at.desc()).all()

    return render_template_string("""
    <!DOCTYPE html>
    <html>
    <head>
        <title>MOGOM - Customers</title>
        <meta name="viewport" content="width=device-width, initial-scale=1">
        <style>
            body { font-family:Arial; background:#f1f5f2; margin:0; }
            header { background:#075b35; color:white; padding:20px; }
            main { padding:18px; }
            .card { background:white; padding:18px; border-radius:9px;
                    margin-bottom:15px; }
            input { padding:12px; width:100%; box-sizing:border-box;
                    margin:8px 0; border:1px solid #ccc; border-radius:5px; }
            button,.btn { background:#075b35; color:white; padding:11px 16px;
                          border:0; border-radius:5px; text-decoration:none; }
            .customer { background:white; padding:15px; margin:10px 0;
                        border-radius:7px; }
            a { color:#075b35; }
        </style>
    </head>
    <body>
        <header>
            <h2>MOGOM INVESTMENT</h2>
            <p>Customer Management</p>
        </header>
        <main>
            <div class="card">
                <a href="/dashboard">Dashboard</a> |
                <a href="/customers/new">Add Customer</a>
            </div>

            <div class="card">
                <form method="GET">
                    <input name="search" value="{{ search }}"
                           placeholder="Search name, phone or ID">
                    <button type="submit">Search</button>
                </form>
            </div>

            <h3>Registered Customers ({{ customer_list|length }})</h3>

            {% for customer in customer_list %}
            <div class="customer">
                <strong>{{ customer.name }}</strong><br>
                Phone: {{ customer.phone }}<br>
                National ID: {{ customer.national_id or "Not provided" }}<br>
                <a href="/customers/{{ customer.id }}">View Details</a>
            </div>
            {% else %}
            <div class="card">No customers found.</div>
            {% endfor %}
        </main>
    </body>
    </html>
    """, customer_list=customer_list, search=search)


@app.route("/customers/new", methods=["GET", "POST"])
@login_required
def add_customer():
    if request.method == "POST":
        name = request.form.get("name", "").strip()
        phone = request.form.get("phone", "").strip()
        national_id = request.form.get("national_id", "").strip()
        address = request.form.get("address", "").strip()
        occupation = request.form.get("occupation", "").strip()

        if not name or not phone:
            flash("Customer name and phone number are required.")
            return redirect(url_for("add_customer"))

        existing = Customer.query.filter(
            db.or_(
                Customer.phone == phone,
                db.and_(
                    Customer.national_id == national_id,
                    national_id != ""
                )
            )
        ).first()

        if existing:
            flash("This customer already exists in the system.")
            return redirect(url_for("customers"))

        customer = Customer(
            name=name,
            phone=phone,
            national_id=national_id or None,
            address=address,
            occupation=occupation,
            created_at=datetime.utcnow()
        )

        db.session.add(customer)
        db.session.commit()

        db.session.add(AuditLog(
            username=session.get("username"),
            action=f"Registered customer: {name}"
        ))
        db.session.commit()

        flash("Customer registered successfully.")
        return redirect(url_for("customers"))

    return render_template_string("""
    <!DOCTYPE html>
    <html>
    <head>
        <title>Add Customer - MOGOM</title>
        <meta name="viewport" content="width=device-width, initial-scale=1">
        <style>
            body { font-family:Arial; background:#f1f5f2; margin:0; }
            header { background:#075b35; color:white; padding:20px; }
            main { padding:20px; max-width:600px; margin:auto; }
            .card { background:white; padding:20px; border-radius:10px; }
            input { width:100%; padding:12px; margin:8px 0 15px;
                    box-sizing:border-box; border:1px solid #ccc;
                    border-radius:5px; }
            button { width:100%; background:#075b35; color:white; padding:13px;
                     border:0; border-radius:5px; font-size:16px; }
            label { font-weight:bold; }
        </style>
    </head>
    <body>
        <header>
            <h2>MOGOM INVESTMENT</h2>
            <p>New Customer Registration</p>
        </header>
        <main>
            <p><a href="/customers">Back to Customers</a></p>
            <div class="card">
                {% with messages = get_flashed_messages() %}
                    {% for message in messages %}
                        <p>{{ message }}</p>
                    {% endfor %}
                {% endwith %}

                <form method="POST">
                    <label>Full Name *</label>
                    <input name="name" required>

                    <label>Phone Number *</label>
                    <input name="phone" placeholder="07XXXXXXXX or 01XXXXXXXX"
                           required>

                    <label>National ID</label>
                    <input name="national_id">

                    <label>Business / Market Location</label>
                    <input name="address">

                    <label>Occupation / Business Type</label>
                    <input name="occupation">

                    <br><br>
                    <button type="submit">Register Customer</button>
                </form>
            </div>
        </main>
    </body>
    </html>
    """)


@app.route("/customers/<int:customer_id>")
@login_required
def customer_details(customer_id):
    customer = Customer.query.get_or_404(customer_id)
    loans = Loan.query.filter_by(customer_id=customer.id).all()

    return render_template_string("""
    <!DOCTYPE html>
    <html>
    <head>
        <title>Customer Details - MOGOM</title>
        <meta name="viewport" content="width=device-width, initial-scale=1">
        <style>
            body { font-family:Arial; background:#f1f5f2; margin:0; }
            header { background:#075b35; color:white; padding:20px; }
            main { padding:20px; }
            .card { background:white; padding:20px; border-radius:9px;
                    margin-bottom:15px; }
        </style>
    </head>
    <body>
        <header>
            <h2>MOGOM INVESTMENT</h2>
            <p>Customer Profile</p>
        </header>
        <main>
            <p><a href="/customers">Back to Customers</a></p>
            <div class="card">
                <h2>{{ customer.name }}</h2>
                <p><strong>Phone:</strong> {{ customer.phone }}</p>
                <p><strong>National ID:</strong>
                   {{ customer.national_id or "Not provided" }}</p>
                <p><strong>Location:</strong>
                   {{ customer.address or "Not provided" }}</p>
                <p><strong>Occupation:</strong>
                   {{ customer.occupation or "Not provided" }}</p>
                <p><strong>Registered:</strong>
                   {{ customer.created_at.strftime("%d-%m-%Y") if customer.created_at else "Not available" }}</p>
            </div>

            <div class="card">
                <h3>Customer Loans</h3>
                {% for loan in loans %}
                    <p>Loan #{{ loan.id }} -
                       {{ loan.loan_type }} -
                       KES {{ loan.principal }} -
                       {{ loan.status }}</p>
                {% else %}
                    <p>No loans recorded.</p>
                {% endfor %}
            </div>
        </main>
    </body>
    </html>
    """, customer=customer, loans=loans)




# ============================================================
# PROSPECT MANAGEMENT
# ============================================================

@app.route("/prospects")
@login_required
def prospects():
    search = request.args.get("search", "").strip()

    query = Prospect.query

    if search:
        query = query.filter(
            db.or_(
                Prospect.name.ilike(f"%{search}%"),
                Prospect.phone.ilike(f"%{search}%"),
                Prospect.interest.ilike(f"%{search}%")
            )
        )

    prospect_list = query.order_by(
        Prospect.created_at.desc()
    ).all()

    return render_template_string("""
    <html>
    <head>
        <title>MOGOM - Prospects</title>
        <meta name="viewport" content="width=device-width, initial-scale=1">
        <style>
            body {font-family:Arial;background:#f1f5f2;margin:0}
            header {background:#075b35;color:white;padding:18px}
            main {padding:15px}
            .card {background:white;padding:16px;
                   border-radius:9px;margin-bottom:12px}
            input {width:100%;padding:12px;box-sizing:border-box;
                   margin:8px 0;border:1px solid #ccc}
            button,.btn {background:#075b35;color:white;
                         padding:11px;border:0;border-radius:5px;
                         text-decoration:none}
            a {color:#075b35}
        </style>
    </head>
    <body>
        <header>
            <h2>MOGOM INVESTMENT</h2>
            <p>Prospect Management</p>
        </header>
        <main>
            <p><a href="/dashboard">Dashboard</a></p>
            <a class="btn" href="/prospects/new">Add Prospect</a>

            <div class="card">
                <form method="GET">
                    <input name="search" value="{{ search }}"
                    placeholder="Search prospect name or phone">
                    <button>Search</button>
                </form>
            </div>

            <h3>Prospects ({{ prospect_list|length }})</h3>

            {% for p in prospect_list %}
            <div class="card">
                <strong>{{ p.name }}</strong><br>
                Phone: {{ p.phone }}<br>
                Business: {{ p.interest or "Not provided" }}<br>
                Status: {{ p.status }}<br>
                Follow-up: {{ p.follow_up_date or "Not set" }}<br>
                <a href="/prospects/{{ p.id }}">View Details</a>
            </div>
            {% else %}
            <div class="card">No prospects found.</div>
            {% endfor %}
        </main>
    </body>
    </html>
    """, prospect_list=prospect_list, search=search)


@app.route("/prospects/new", methods=["GET", "POST"])
@login_required
def add_prospect():
    if request.method == "POST":
        name = request.form.get("name", "").strip()
        phone = request.form.get("phone", "").strip()
        interest = request.form.get("interest", "").strip()
        notes = request.form.get("notes", "").strip()

        if not name or not phone:
            flash("Name and phone are required.")
            return redirect(url_for("add_prospect"))

        existing_customer = Customer.query.filter_by(
            phone=phone
        ).first()

        existing_prospect = Prospect.query.filter_by(
            phone=phone
        ).first()

        if existing_customer or existing_prospect:
            flash("This phone number already exists.")
            return redirect(url_for("prospects"))

        prospect = Prospect(
            name=name,
            phone=phone,
            interest=interest,
            notes=notes,
            status="New",
            created_by=session.get("user_id"),
            assigned_to=session.get("user_id")
        )

        db.session.add(prospect)
        db.session.commit()

        flash("Prospect registered successfully.")
        return redirect(url_for("prospects"))

    return render_template_string("""
    <html>
    <head>
        <title>Add Prospect</title>
        <meta name="viewport" content="width=device-width, initial-scale=1">
        <style>
            body {font-family:Arial;background:#f1f5f2;padding:15px}
            .card {background:white;padding:20px;border-radius:9px;
                   max-width:500px;margin:auto}
            input,textarea {width:100%;padding:12px;
                   margin:8px 0;box-sizing:border-box}
            button {width:100%;padding:13px;background:#075b35;
                    color:white;border:0;border-radius:5px}
        </style>
    </head>
    <body>
        <div class="card">
            <h2 style="color:#075b35">Add New Prospect</h2>
            <p><a href="/prospects">Back to Prospects</a></p>
            <form method="POST">
                <label>Full Name *</label>
                <input name="name" required>

                <label>Phone Number *</label>
                <input name="phone" placeholder="07XXXXXXXX" required>

                <label>Business Type</label>
                <input name="interest">

                <label>Location / Market</label>
                <input name="location">

                <label>Feedback / Notes</label>
                <textarea name="notes"></textarea>

                <button type="submit">Save Prospect</button>
            </form>
        </div>
    </body>
    </html>
    """)


@app.route("/prospects/<int:prospect_id>", methods=["GET", "POST"])
@login_required
def prospect_details(prospect_id):
    prospect = Prospect.query.get_or_404(prospect_id)

    if request.method == "POST":
        action = request.form.get("action")

        if action == "update":
            prospect.status = request.form.get("status")
            follow_up = request.form.get("follow_up_date")

            prospect.follow_up_date = (
                date.fromisoformat(follow_up) if follow_up else None
            )

            prospect.notes = request.form.get("notes", "").strip()

            db.session.commit()
            flash("Prospect updated successfully.")

        elif action == "convert":
            if prospect.converted_customer_id:
                flash("This prospect has already been converted.")
                return redirect(url_for(
                    "prospect_details", prospect_id=prospect.id
                ))

            existing = Customer.query.filter_by(
                phone=prospect.phone
            ).first()

            if existing:
                prospect.status = "Converted"
                prospect.converted_customer_id = existing.id
                db.session.commit()
                flash("Existing customer linked successfully.")
            else:
                customer = Customer(
                    name=prospect.name,
                    phone=prospect.phone,
                    occupation=prospect.interest,
                    created_at=datetime.utcnow()
                )

                db.session.add(customer)
                db.session.flush()

                prospect.status = "Converted"
                prospect.converted_customer_id = customer.id

                db.session.commit()
                flash("Prospect converted into customer.")

        return redirect(url_for(
            "prospect_details", prospect_id=prospect.id
        ))

    return render_template_string("""
    <html>
    <head>
        <title>Prospect Details</title>
        <meta name="viewport" content="width=device-width, initial-scale=1">
        <style>
            body {font-family:Arial;background:#f1f5f2;padding:15px}
            .card {background:white;padding:18px;border-radius:9px}
            input,select,textarea {width:100%;padding:11px;
                                  margin:8px 0;box-sizing:border-box}
            button {background:#075b35;color:white;padding:12px;
                    border:0;border-radius:5px;width:100%;margin-top:10px}
        </style>
    </head>
    <body>
        <p><a href="/prospects">Back to Prospects</a></p>
        <div class="card">
            <h2>{{ prospect.name }}</h2>
            <p>Phone: {{ prospect.phone }}</p>
            <p>Business: {{ prospect.interest or "Not provided" }}</p>
            <p>Status: {{ prospect.status }}</p>

            <h3>Update Prospect</h3>
            <form method="POST">
                <input type="hidden" name="action" value="update">

                <label>Status</label>
                <select name="status">
                    {% for s in ["New","Contacted","Interested",
                    "Not Interested","Converted"] %}
                    <option value="{{ s }}"
                    {% if prospect.status == s %}selected{% endif %}>
                        {{ s }}
                    </option>
                    {% endfor %}
                </select>

                <label>Follow-up Date</label>
                <input type="date" name="follow_up_date"
                value="{{ prospect.follow_up_date or '' }}">

                <label>Feedback / Notes</label>
                <textarea name="notes">{{ prospect.notes or "" }}</textarea>

                <button type="submit">Update Prospect</button>
            </form>

            {% if prospect.status != "Converted" %}
            <hr>
            <form method="POST"
            onsubmit="return confirm('Convert this prospect into a customer?')">
                <input type="hidden" name="action" value="convert">
                <button type="submit">Convert to Customer</button>
            </form>
            {% else %}
            <p>Customer conversion completed.</p>
            <a href="/customers/{{ prospect.converted_customer_id }}">
                View Customer Profile
            </a>
            {% endif %}
        </div>
    </body>
    </html>
    """, prospect=prospect)



