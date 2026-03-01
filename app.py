from flask import Flask, render_template, request, redirect, session, flash, make_response
from flask_mail import Mail, Message
import sqlite3
import bcrypt
import random
import secrets
import config
from datetime import datetime 
import os
from werkzeug.utils import secure_filename
import razorpay
import traceback
from utils.pdf_generator import generate_pdf
from flask import url_for


app = Flask(__name__)
app.secret_key = config.SECRET_KEY


razorpay_client = razorpay.Client(auth=(config.RAZORPAY_KEY_ID, config.RAZORPAY_KEY_SECRET))

app.config['MAIL_SERVER'] = config.MAIL_SERVER
app.config['MAIL_PORT'] = config.MAIL_PORT
app.config['MAIL_USE_TLS'] = config.MAIL_USE_TLS
app.config['MAIL_USERNAME'] = config.MAIL_USERNAME
app.config['MAIL_PASSWORD'] = config.MAIL_PASSWORD

mail = Mail(app)

UPLOAD_FOLDER = 'static/uploads/product_images'
ADMIN_UPLOAD_FOLDER = 'static/uploads/admin_profiles'
app.config['UPLOAD_FOLDER'] = UPLOAD_FOLDER
app.config['ADMIN_UPLOAD_FOLDER'] = ADMIN_UPLOAD_FOLDER

DB_PATH = os.environ.get('SQLITE_DB_PATH', 'smartcart.db')


# =========================================================
# DATABASE HELPERS
# =========================================================
def get_db_connection():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row   # Enables dict-like column access
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


def ensure_upload_dirs():
    os.makedirs(UPLOAD_FOLDER, exist_ok=True)
    os.makedirs(ADMIN_UPLOAD_FOLDER, exist_ok=True)


def init_db():
    """Create all tables if they do not exist (run once on startup)."""
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.executescript("""
        CREATE TABLE IF NOT EXISTS admin (
            admin_id        INTEGER PRIMARY KEY AUTOINCREMENT,
            name            TEXT    NOT NULL,
            email           TEXT    NOT NULL UNIQUE,
            password        TEXT    NOT NULL,
            is_super_admin  INTEGER NOT NULL DEFAULT 0,
            approval_status TEXT    NOT NULL DEFAULT 'pending',
            approval_token  TEXT,
            profile_image   TEXT,
            created_at      DATETIME DEFAULT CURRENT_TIMESTAMP
        );

        CREATE TABLE IF NOT EXISTS users (
            user_id    INTEGER PRIMARY KEY AUTOINCREMENT,
            name       TEXT    NOT NULL,
            email      TEXT    NOT NULL UNIQUE,
            phone      TEXT,
            password   TEXT    NOT NULL,
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP
        );

        CREATE TABLE IF NOT EXISTS products (
            product_id  INTEGER PRIMARY KEY AUTOINCREMENT,
            name        TEXT    NOT NULL,
            description TEXT,
            category    TEXT,
            price       REAL    NOT NULL,
            stock       INTEGER NOT NULL DEFAULT 100,
            image       TEXT,
            admin_id    INTEGER,
            created_at  DATETIME DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (admin_id) REFERENCES admin(admin_id) ON DELETE SET NULL
        );

        CREATE TABLE IF NOT EXISTS orders (
            order_id            INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id             INTEGER NOT NULL,
            razorpay_order_id   TEXT,
            razorpay_payment_id TEXT,
            amount              REAL    NOT NULL,
            payment_status      TEXT    NOT NULL DEFAULT 'pending',
            delivery_address    TEXT,
            created_at          DATETIME DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (user_id) REFERENCES users(user_id)
        );

        CREATE TABLE IF NOT EXISTS order_items (
            item_id      INTEGER PRIMARY KEY AUTOINCREMENT,
            order_id     INTEGER NOT NULL,
            product_id   INTEGER,
            product_name TEXT,
            quantity     INTEGER NOT NULL,
            price        REAL    NOT NULL,
            FOREIGN KEY (order_id)   REFERENCES orders(order_id)  ON DELETE CASCADE,
            FOREIGN KEY (product_id) REFERENCES products(product_id) ON DELETE SET NULL
        );
    """)
    conn.commit()
    conn.close()


def get_super_admin_email():
    """Fetch super admin email from DB."""
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("SELECT email, name FROM admin WHERE is_super_admin=1 LIMIT 1")
    row = cursor.fetchone()
    conn.close()
    return dict(row) if row else None


# =========================================================
# INITIAL SETUP (RUN ALWAYS)
# =========================================================
ensure_upload_dirs()
init_db()


# =========================================================
# HOME / LANDING PAGE
# =========================================================
@app.route('/')
def home():
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("SELECT DISTINCT category FROM products LIMIT 8")
    categories = cursor.fetchall()
    cursor.execute("SELECT * FROM products ORDER BY product_id DESC LIMIT 8")
    featured = cursor.fetchall()
    cursor.execute("SELECT * FROM products ORDER BY RANDOM() LIMIT 4")
    deals = cursor.fetchall()
    conn.close()
    return render_template("landing.html", categories=categories, featured=featured, deals=deals)


# =========================================================
# SUPER ADMIN SETUP (Run once)
# =========================================================
@app.route('/setup-super-admin', methods=['GET', 'POST'])
def setup_super_admin():
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("SELECT COUNT(*) as cnt FROM admin WHERE is_super_admin=1")
    row = cursor.fetchone()
    if row['cnt'] > 0:
        conn.close()
        flash("Super admin already exists!", "danger")
        return redirect('/admin-login')

    if request.method == 'GET':
        conn.close()
        return render_template("admin/setup_super_admin.html")

    name     = request.form['name']
    email    = request.form['email']
    password = request.form['password']
    hashed   = bcrypt.hashpw(password.encode('utf-8'), bcrypt.gensalt())

    try:
        cursor.execute(
            "INSERT INTO admin (name, email, password, is_super_admin, approval_status) VALUES (?, ?, ?, 1, 'approved')",
            (name, email, hashed)
        )
        conn.commit()

        # ✅ Auto-login the super admin immediately after creation
        new_admin_id = cursor.lastrowid
        session['admin_id']       = new_admin_id
        session['admin_name']     = name
        session['admin_email']    = email
        session['is_super_admin'] = True

        flash("Super Admin created successfully! Welcome.", "success")
        return redirect('/super-admin/dashboard')

    except Exception as e:
        conn.rollback()
        flash(f"Error: {str(e)}", "danger")
        return redirect('/setup-super-admin')
    finally:
        conn.close()


# =========================================================
# ADMIN SIGNUP
# =========================================================
@app.route('/admin-signup', methods=['GET', 'POST'])
def admin_signup():
    if request.method == "GET":
        return render_template("admin/admin_signup.html")

    name  = request.form['name']
    email = request.form['email']

    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("SELECT admin_id FROM admin WHERE email=?", (email,))
    existing = cursor.fetchone()
    conn.close()

    if existing:
        flash("Email already registered. Please login.", "danger")
        return redirect('/admin-signup')

    session['signup_name']  = name
    session['signup_email'] = email
    otp = random.randint(100000, 999999)
    session['otp'] = otp

    msg = Message("SmartCart Admin OTP", sender=config.MAIL_USERNAME, recipients=[email])
    msg.body = f"Your OTP for SmartCart Admin Registration is: {otp}"
    mail.send(msg)

    flash("OTP sent to your email!", "success")
    return redirect('/verify-otp')


@app.route('/verify-otp', methods=['GET'])
def verify_otp_get():
    return render_template("admin/verify_otp.html")


@app.route('/verify-otp', methods=['POST'])
def verify_otp_post():
    user_otp = request.form['otp']
    password = request.form['password']

    if str(session.get('otp')) != str(user_otp):
        flash("Invalid OTP. Try again!", "danger")
        return redirect('/verify-otp')

    hashed         = bcrypt.hashpw(password.encode('utf-8'), bcrypt.gensalt())
    approval_token = secrets.token_urlsafe(32)
    admin_name     = session.get('signup_name')
    admin_email    = session.get('signup_email')

    conn = get_db_connection()
    cursor = conn.cursor()
    try:
        cursor.execute(
            """INSERT INTO admin (name, email, password, is_super_admin, approval_status, approval_token)
               VALUES (?, ?, ?, 0, 'pending', ?)""",
            (admin_name, admin_email, hashed, approval_token)
        )
        conn.commit()
    except Exception as e:
        conn.rollback()
        flash(f"Error: {str(e)}", "danger")
        return redirect('/admin-signup')
    finally:
        conn.close()

    super_admin = get_super_admin_email()
    if super_admin:
        approve_url = url_for('approve_admin', token=approval_token, _external=True)
        reject_url  = url_for('reject_admin',  token=approval_token, _external=True)
        msg = Message(
            "🔔 New Admin Registration — Approval Required | SmartCart",
            sender=config.MAIL_USERNAME,
            recipients=[super_admin['email']]
        )
        msg.html = f"""
        <div style="font-family:Arial,sans-serif;max-width:620px;margin:auto;border:1px solid #ddd;border-radius:10px;overflow:hidden;">
          <div style="background:linear-gradient(135deg,#1a237e,#283593);color:white;padding:28px 32px;">
            <h2 style="margin:0;font-size:22px;">🛒 SmartCart Admin Panel</h2>
            <p style="margin:6px 0 0;opacity:0.85;font-size:14px;">New Admin Registration — Action Required</p>
          </div>
          <div style="padding:28px 32px;">
            <p style="font-size:15px;color:#333;">Hi <strong>{super_admin['name']}</strong>,</p>
            <p style="font-size:15px;color:#333;">A new admin has registered on SmartCart and is awaiting your approval:</p>
            <table style="width:100%;border-collapse:collapse;margin:20px 0;font-size:14px;">
              <tr style="background:#f5f7ff;">
                <td style="padding:12px 16px;font-weight:700;border:1px solid #e0e0e0;color:#555;width:30%;">Name</td>
                <td style="padding:12px 16px;border:1px solid #e0e0e0;color:#222;"><strong>{admin_name}</strong></td>
              </tr>
              <tr>
                <td style="padding:12px 16px;font-weight:700;border:1px solid #e0e0e0;color:#555;">Email</td>
                <td style="padding:12px 16px;border:1px solid #e0e0e0;color:#222;">{admin_email}</td>
              </tr>
              <tr style="background:#f5f7ff;">
                <td style="padding:12px 16px;font-weight:700;border:1px solid #e0e0e0;color:#555;">Status</td>
                <td style="padding:12px 16px;border:1px solid #e0e0e0;">
                  <span style="background:#fff3cd;color:#856404;padding:4px 12px;border-radius:20px;font-size:13px;font-weight:700;">⏳ Pending Approval</span>
                </td>
              </tr>
            </table>
            <p style="font-size:15px;color:#333;margin-bottom:24px;">Click a button below to approve or reject this request:</p>
            <div style="text-align:center;margin:24px 0;">
              <a href="{approve_url}"
                 style="background:#2e7d32;color:white;padding:14px 36px;border-radius:8px;text-decoration:none;font-size:15px;font-weight:700;display:inline-block;margin-right:16px;">
                 ✅ Approve Admin
              </a>
              <a href="{reject_url}"
                 style="background:#c62828;color:white;padding:14px 36px;border-radius:8px;text-decoration:none;font-size:15px;font-weight:700;display:inline-block;">
                 ❌ Reject Admin
              </a>
            </div>
            <p style="font-size:13px;color:#888;margin-top:24px;">
              You can also manage all pending requests from your
              <a href="{url_for('admin_login', _external=True)}" style="color:#1a237e;">
                Admin Management Panel
              </a>
            </p>
          </div>
          <div style="background:#f5f5f5;padding:14px 32px;font-size:12px;color:#999;text-align:center;">
            SmartCart Super Admin Notification — Do not reply to this email.
          </div>
        </div>
        """
        mail.send(msg)

    msg2 = Message("SmartCart — Registration Received", sender=config.MAIL_USERNAME, recipients=[admin_email])
    msg2.html = f"""
    <div style="font-family:Arial,sans-serif;max-width:520px;margin:auto;border:1px solid #ddd;border-radius:10px;overflow:hidden;">
      <div style="background:#2874f0;color:white;padding:24px 32px;">
        <h2 style="margin:0;">🛒 SmartCart</h2>
      </div>
      <div style="padding:24px 32px;">
        <h3 style="color:#222;">Hi {admin_name}, your registration is received!</h3>
        <p style="color:#444;">Your admin account has been submitted successfully.</p>
        <div style="background:#fff8e1;border-left:4px solid #ffc107;padding:14px 16px;border-radius:4px;margin:20px 0;">
          <strong>⏳ Awaiting Super Admin Approval</strong><br>
          <span style="font-size:14px;color:#555;">You will receive an email once your account is approved or rejected.</span>
        </div>
        <p style="color:#666;font-size:13px;">Thank you for registering with SmartCart!</p>
      </div>
    </div>
    """
    mail.send(msg2)

    session.pop('otp', None)
    session.pop('signup_name', None)
    session.pop('signup_email', None)

    flash("Registration submitted! Awaiting Super Admin approval. You'll receive an email once approved.", "success")
    return redirect('/admin-login')


# =========================================================
# APPROVE / REJECT via email link
# =========================================================
@app.route('/super-admin/approve/<token>')
def approve_admin(token):
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute(
        "SELECT * FROM admin WHERE approval_token=? AND approval_status='pending'", (token,)
    )
    admin = cursor.fetchone()

    if not admin:
        conn.close()
        flash("Invalid or already processed link.", "warning")
        return redirect('/admin-login')

    admin = dict(admin)
    try:
        cursor.execute(
            "UPDATE admin SET approval_status='approved', approval_token=NULL WHERE admin_id=?",
            (admin['admin_id'],)
        )
        conn.commit()
        msg = Message("✅ Your SmartCart Admin Account is Approved!", sender=config.MAIL_USERNAME, recipients=[admin['email']])
        msg.html = f"""
        <div style="font-family:Arial,sans-serif;max-width:520px;margin:auto;border:1px solid #ddd;border-radius:10px;overflow:hidden;">
          <div style="background:#2e7d32;color:white;padding:24px 32px;">
            <h2 style="margin:0;">✅ Account Approved!</h2>
          </div>
          <div style="padding:24px 32px;">
            <h3 style="color:#222;">Hi {admin['name']},</h3>
            <p style="color:#444;">Your SmartCart admin account has been <strong style="color:#2e7d32;">approved</strong> by the Super Admin.</p>
            <p style="color:#444;">You can now login and start managing your products.</p>
            <div style="text-align:center;margin:28px 0;">
              <a href="{url_for('super_admin_admins', _external=True)}"
                 style="background:#2874f0;color:white;padding:14px 36px;border-radius:8px;text-decoration:none;font-size:15px;font-weight:700;display:inline-block;">
                 Login to Admin Panel →
              </a>
            </div>
          </div>
        </div>
        """
        mail.send(msg)
        flash(f"Admin '{admin['name']}' approved and notified by email!", "success")
    except Exception as e:
        conn.rollback()
        flash(f"Error: {str(e)}", "danger")
    finally:
        conn.close()

    return redirect('/super-admin/admins')


@app.route('/super-admin/reject/<token>')
def reject_admin(token):
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute(
        "SELECT * FROM admin WHERE approval_token=? AND approval_status='pending'", (token,)
    )
    admin = cursor.fetchone()

    if not admin:
        conn.close()
        flash("Invalid or already processed link.", "warning")
        return redirect('/admin-login')

    admin = dict(admin)
    try:
        cursor.execute(
            "UPDATE admin SET approval_status='rejected', approval_token=NULL WHERE admin_id=?",
            (admin['admin_id'],)
        )
        conn.commit()
        msg = Message("❌ SmartCart Admin Account — Not Approved", sender=config.MAIL_USERNAME, recipients=[admin['email']])
        msg.html = f"""
        <div style="font-family:Arial,sans-serif;max-width:520px;margin:auto;border:1px solid #ddd;border-radius:10px;overflow:hidden;">
          <div style="background:#c62828;color:white;padding:24px 32px;">
            <h2 style="margin:0;">❌ Account Not Approved</h2>
          </div>
          <div style="padding:24px 32px;">
            <h3 style="color:#222;">Hi {admin['name']},</h3>
            <p style="color:#444;">Unfortunately your SmartCart admin account request has been <strong style="color:#c62828;">rejected</strong> by the Super Admin.</p>
            <p style="color:#444;">If you believe this is a mistake, please contact the platform administrator.</p>
          </div>
        </div>
        """
        mail.send(msg)
        flash(f"Admin '{admin['name']}' rejected and notified by email.", "success")
    except Exception as e:
        conn.rollback()
        flash(f"Error: {str(e)}", "danger")
    finally:
        conn.close()

    return redirect('/super-admin/admins')


# =========================================================
# APPROVE / REJECT from the web panel
# =========================================================
@app.route('/super-admin/approve-panel/<int:admin_id>')
def approve_admin_panel(admin_id):
    if not session.get('is_super_admin'):
        return redirect('/admin-login')
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM admin WHERE admin_id=? AND is_super_admin=0", (admin_id,))
    admin = cursor.fetchone()
    if not admin:
        conn.close()
        flash("Admin not found.", "danger")
        return redirect('/super-admin/admins')
    admin = dict(admin)
    try:
        cursor.execute(
            "UPDATE admin SET approval_status='approved', approval_token=NULL WHERE admin_id=?", (admin_id,)
        )
        conn.commit()
        msg = Message("✅ Your SmartCart Admin Account is Approved!", sender=config.MAIL_USERNAME, recipients=[admin['email']])
        msg.html = f"""
        <div style="font-family:Arial,sans-serif;max-width:520px;margin:auto;border:1px solid #ddd;border-radius:10px;overflow:hidden;">
          <div style="background:#2e7d32;color:white;padding:24px 32px;"><h2 style="margin:0;">✅ Account Approved!</h2></div>
          <div style="padding:24px 32px;">
            <h3>Hi {admin['name']},</h3>
            <p>Your SmartCart admin account has been <strong style="color:#2e7d32;">approved</strong>!</p>
            <div style="text-align:center;margin:24px 0;">
              <a href="{url_for('admin_login', _external=True)}" style="background:#2874f0;color:white;padding:14px 32px;border-radius:8px;text-decoration:none;font-weight:700;">Login Now →</a>
            </div>
          </div>
        </div>"""
        mail.send(msg)
        flash(f"Admin '{admin['name']}' approved and notified!", "success")
    except Exception as e:
        conn.rollback()
        flash(f"Error: {str(e)}", "danger")
    finally:
        conn.close()
    return redirect('/super-admin/admins')


@app.route('/super-admin/reject-panel/<int:admin_id>')
def reject_admin_panel(admin_id):
    if not session.get('is_super_admin'):
        return redirect('/admin-login')
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM admin WHERE admin_id=? AND is_super_admin=0", (admin_id,))
    admin = cursor.fetchone()
    if not admin:
        conn.close()
        flash("Admin not found.", "danger")
        return redirect('/super-admin/admins')
    admin = dict(admin)
    try:
        cursor.execute(
            "UPDATE admin SET approval_status='rejected', approval_token=NULL WHERE admin_id=?", (admin_id,)
        )
        conn.commit()
        msg = Message("❌ SmartCart Admin Account — Not Approved", sender=config.MAIL_USERNAME, recipients=[admin['email']])
        msg.html = f"""
        <div style="font-family:Arial,sans-serif;max-width:520px;margin:auto;border:1px solid #ddd;border-radius:10px;overflow:hidden;">
          <div style="background:#c62828;color:white;padding:24px 32px;"><h2 style="margin:0;">❌ Account Not Approved</h2></div>
          <div style="padding:24px 32px;">
            <h3>Hi {admin['name']},</h3>
            <p>Your admin account request has been <strong style="color:#c62828;">rejected</strong>.</p>
            <p style="color:#666;">Contact the platform administrator if you believe this is a mistake.</p>
          </div>
        </div>"""
        mail.send(msg)
        flash(f"Admin '{admin['name']}' rejected and notified.", "success")
    except Exception as e:
        conn.rollback()
        flash(f"Error: {str(e)}", "danger")
    finally:
        conn.close()
    return redirect('/super-admin/admins')


# =========================================================
# ADMIN FORGOT PASSWORD
# =========================================================
@app.route('/admin-forgot-password', methods=['GET', 'POST'])
def admin_forgot_password():
    if request.method == 'GET':
        return render_template("admin/admin_forgot_password.html")

    email = request.form['email']
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("SELECT admin_id FROM admin WHERE email=?", (email,))
    admin = cursor.fetchone()
    conn.close()

    if not admin:
        flash("No account found with this email.", "danger")
        return redirect('/admin-forgot-password')

    otp = random.randint(100000, 999999)
    session['reset_otp']   = otp
    session['reset_email'] = email
    session['reset_role']  = 'admin'

    msg = Message("SmartCart Password Reset OTP", sender=config.MAIL_USERNAME, recipients=[email])
    msg.body = f"Your OTP to reset SmartCart Admin password is: {otp}. Valid for 10 minutes."
    mail.send(msg)

    flash("OTP sent to your email!", "success")
    return redirect('/verify-reset-otp')


@app.route('/verify-reset-otp', methods=['GET', 'POST'])
def verify_reset_otp():
    if request.method == 'GET':
        return render_template("admin/verify_reset_otp.html")

    user_otp         = request.form['otp']
    new_password     = request.form['new_password']
    confirm_password = request.form['confirm_password']

    if str(session.get('reset_otp')) != str(user_otp):
        flash("Invalid OTP!", "danger")
        return redirect('/verify-reset-otp')

    if new_password != confirm_password:
        flash("Passwords do not match!", "danger")
        return redirect('/verify-reset-otp')

    hashed = bcrypt.hashpw(new_password.encode('utf-8'), bcrypt.gensalt())
    role   = session.get('reset_role', 'admin')
    email  = session.get('reset_email')

    conn = get_db_connection()
    cursor = conn.cursor()
    try:
        if role == 'admin':
            cursor.execute("UPDATE admin SET password=? WHERE email=?", (hashed, email))
        else:
            cursor.execute("UPDATE users SET password=? WHERE email=?", (hashed, email))
        conn.commit()
        flash("Password reset successfully! Please login.", "success")
    except Exception as e:
        conn.rollback()
        flash(f"Error: {str(e)}", "danger")
    finally:
        conn.close()

    session.pop('reset_otp', None)
    session.pop('reset_email', None)
    session.pop('reset_role', None)

    return redirect('/admin-login' if role == 'admin' else '/user-login')


# =========================================================
# ADMIN LOGIN
# =========================================================
@app.route('/admin-login', methods=['GET', 'POST'])
def admin_login():
    if request.method == 'GET':
        return render_template("admin/admin_login.html")

    email    = request.form['email']
    password = request.form['password']

    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM admin WHERE email=?", (email,))
    admin = cursor.fetchone()
    conn.close()

    if not admin:
        flash("Email not found! Please register first.", "danger")
        return redirect('/admin-login')

    admin  = dict(admin)
    stored = admin['password']
    if isinstance(stored, str):
        stored = stored.encode('utf-8')

    if not bcrypt.checkpw(password.encode('utf-8'), stored):
        flash("Incorrect password!", "danger")
        return redirect('/admin-login')

    status = admin.get('approval_status', 'approved')
    if status == 'pending':
        flash("⏳ Your account is pending Super Admin approval. You'll receive an email once approved.", "warning")
        return redirect('/admin-login')
    if status == 'rejected':
        flash("❌ Your admin account has been rejected. Contact the platform administrator.", "danger")
        return redirect('/admin-login')

    session['admin_id']       = admin['admin_id']
    session['admin_name']     = admin['name']
    session['admin_email']    = admin['email']
    session['is_super_admin'] = bool(admin.get('is_super_admin', 0))
    flash("Login Successful!", "success")

    if session['is_super_admin']:
        return redirect('/super-admin/dashboard')
    return redirect('/admin-dashboard')


# =========================================================
# ADMIN DASHBOARD
# =========================================================
@app.route('/admin-dashboard')
def admin_dashboard():
    if 'admin_id' not in session:
        flash("Please login!", "danger")
        return redirect('/admin-login')
    if session.get('is_super_admin'):
        return redirect('/super-admin/dashboard')

    admin_id = session['admin_id']
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("SELECT COUNT(*) as total FROM products WHERE admin_id=?", (admin_id,))
    total_products = cursor.fetchone()['total']
    cursor.execute("SELECT COUNT(*) as total FROM users")
    total_users = cursor.fetchone()['total']
    cursor.execute("""
        SELECT COUNT(DISTINCT o.order_id) as total FROM orders o
        JOIN order_items oi ON o.order_id=oi.order_id
        JOIN products p ON oi.product_id=p.product_id
        WHERE p.admin_id=?
    """, (admin_id,))
    total_orders = cursor.fetchone()['total']
    cursor.execute("""
        SELECT COALESCE(SUM(oi.price * oi.quantity), 0) as revenue
        FROM orders o
        JOIN order_items oi ON o.order_id=oi.order_id
        JOIN products p ON oi.product_id=p.product_id
        WHERE p.admin_id=? AND o.payment_status='paid'
    """, (admin_id,))
    revenue = cursor.fetchone()['revenue'] or 0
    cursor.execute("""
        SELECT DISTINCT o.*, u.name as user_name
        FROM orders o
        JOIN users u ON o.user_id=u.user_id
        JOIN order_items oi ON o.order_id=oi.order_id
        JOIN products p ON oi.product_id=p.product_id
        WHERE p.admin_id=?
        ORDER BY o.created_at DESC LIMIT 5
    """, (admin_id,))
    recent_orders = cursor.fetchall()
    conn.close()

    return render_template("admin/dashboard.html",
        admin_name=session['admin_name'],
        total_products=total_products,
        total_users=total_users,
        total_orders=total_orders,
        revenue=revenue,
        recent_orders=recent_orders,
        is_super_admin=False
    )


@app.route('/admin-logout')
def admin_logout():
    session.pop('admin_id', None)
    session.pop('admin_name', None)
    session.pop('admin_email', None)
    session.pop('is_super_admin', None)
    flash("Logged out.", "success")
    return redirect('/admin-login')


# =========================================================
# SUPER ADMIN DASHBOARD
# =========================================================
@app.route('/super-admin/dashboard')
def super_admin_dashboard():
    if 'admin_id' not in session or not session.get('is_super_admin'):
        flash("Super Admin access required!", "danger")
        return redirect('/admin-login')

    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("SELECT COUNT(*) as total FROM products")
    total_products = cursor.fetchone()['total']
    cursor.execute("SELECT COUNT(*) as total FROM users")
    total_users = cursor.fetchone()['total']
    cursor.execute("SELECT COUNT(*) as total FROM orders")
    total_orders = cursor.fetchone()['total']
    cursor.execute("SELECT SUM(amount) as revenue FROM orders WHERE payment_status='paid'")
    revenue = cursor.fetchone()['revenue'] or 0
    cursor.execute("SELECT COUNT(*) as total FROM admin WHERE is_super_admin=0 AND approval_status='approved'")
    total_admins = cursor.fetchone()['total']
    cursor.execute("SELECT COUNT(*) as total FROM admin WHERE is_super_admin=0 AND approval_status='pending'")
    pending_count = cursor.fetchone()['total']
    cursor.execute("""
        SELECT o.*, u.name as user_name FROM orders o
        JOIN users u ON o.user_id=u.user_id
        ORDER BY o.created_at DESC LIMIT 10
    """)
    recent_orders = cursor.fetchall()
    cursor.execute("""
        SELECT a.admin_id, a.name, a.email, a.approval_status,
               COUNT(p.product_id) as product_count
        FROM admin a
        LEFT JOIN products p ON a.admin_id=p.admin_id
        WHERE a.is_super_admin=0
        GROUP BY a.admin_id
        ORDER BY CASE a.approval_status WHEN 'pending' THEN 0 WHEN 'approved' THEN 1 ELSE 2 END, a.created_at DESC
    """)
    admins = cursor.fetchall()
    conn.close()

    return render_template("admin/super_dashboard.html",
        admin_name=session['admin_name'],
        total_products=total_products,
        total_users=total_users,
        total_orders=total_orders,
        revenue=revenue,
        total_admins=total_admins,
        pending_count=pending_count,
        recent_orders=recent_orders,
        admins=admins,
        is_super_admin=True
    )


@app.route('/super-admin/admins')
def super_admin_admins():
    if not session.get('is_super_admin'):
        return redirect('/admin-login')
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("""
        SELECT a.*, COUNT(p.product_id) as product_count
        FROM admin a
        LEFT JOIN products p ON a.admin_id=p.admin_id
        WHERE a.is_super_admin=0
        GROUP BY a.admin_id
        ORDER BY CASE a.approval_status WHEN 'pending' THEN 0 WHEN 'approved' THEN 1 ELSE 2 END, a.created_at DESC
    """)
    admins = cursor.fetchall()
    conn.close()
    return render_template("admin/manage_admins.html", admins=admins)


@app.route('/super-admin/delete-admin/<int:admin_id>')
def super_delete_admin(admin_id):
    if not session.get('is_super_admin'):
        return redirect('/admin-login')
    conn = get_db_connection()
    cursor = conn.cursor()
    try:
        cursor.execute("DELETE FROM admin WHERE admin_id=? AND is_super_admin=0", (admin_id,))
        conn.commit()
        flash("Admin deleted!", "success")
    except Exception as e:
        conn.rollback()
        flash(f"Error: {str(e)}", "danger")
    finally:
        conn.close()
    return redirect('/super-admin/admins')


@app.route('/super-admin/products')
def super_admin_products():
    if not session.get('is_super_admin'):
        return redirect('/admin-login')
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("""
        SELECT p.*, a.name as admin_name FROM products p
        LEFT JOIN admin a ON p.admin_id=a.admin_id
        ORDER BY p.product_id DESC
    """)
    products = cursor.fetchall()
    conn.close()
    return render_template("admin/super_products.html", products=products)


@app.route('/super-admin/orders')
def super_admin_orders():
    if not session.get('is_super_admin'):
        return redirect('/admin-login')
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("""
        SELECT o.*, u.name as user_name, u.email as user_email
        FROM orders o JOIN users u ON o.user_id=u.user_id
        ORDER BY o.created_at DESC
    """)
    orders = cursor.fetchall()
    conn.close()
    return render_template("admin/admin_orders.html", orders=orders, is_super_admin=True)


@app.route('/super-admin/users')
def super_admin_users():
    if not session.get('is_super_admin'):
        return redirect('/admin-login')

    conn = get_db_connection()
    cursor = conn.cursor()

    cursor.execute("""
        SELECT u.*, COUNT(o.order_id) as order_count
        FROM users u LEFT JOIN orders o ON u.user_id=o.user_id
        GROUP BY u.user_id ORDER BY u.created_at DESC
    """)

    users = cursor.fetchall()
    conn.close()

    # ✅ Convert rows to dict and fix created_at
    users = [dict(u) for u in users]

    for u in users:
        if u.get('created_at'):
            u['created_at'] = datetime.strptime(
                u['created_at'], "%Y-%m-%d %H:%M:%S"
            )

    return render_template("admin/manage_users.html", users=users)


# =========================================================
# ADMIN PRODUCTS
# =========================================================
@app.route('/admin/add-item', methods=['GET'])
def add_item_page():
    if 'admin_id' not in session:
        flash("Please login!", "danger")
        return redirect('/admin-login')
    return render_template("admin/add_item.html")


@app.route('/admin/add-item', methods=['POST'])
def add_item():
    if 'admin_id' not in session:
        flash("Please login!", "danger")
        return redirect('/admin-login')

    ensure_upload_dirs()
    name        = request.form['name']
    description = request.form['description']
    category    = request.form['category']
    price       = request.form['price']
    stock       = request.form.get('stock', 100)
    image_file  = request.files['image']

    if image_file.filename == "":
        flash("Please upload a product image!", "danger")
        return redirect('/admin/add-item')

    filename   = secure_filename(image_file.filename)
    image_path = os.path.join(app.config['UPLOAD_FOLDER'], filename)
    image_file.save(image_path)

    conn = get_db_connection()
    cursor = conn.cursor()
    try:
        cursor.execute(
            "INSERT INTO products (name, description, category, price, stock, image, admin_id) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (name, description, category, price, stock, filename, session['admin_id'])
        )
        conn.commit()
        flash("Product added successfully!", "success")
    except Exception as e:
        conn.rollback()
        flash(f"Error: {str(e)}", "danger")
    finally:
        conn.close()

    return redirect('/admin/add-item')


@app.route('/admin/item-list')
def item_list():
    if 'admin_id' not in session:
        flash("Please login!", "danger")
        return redirect('/admin-login')

    search          = request.args.get('search', '')
    category_filter = request.args.get('category', '')
    admin_id        = session['admin_id']

    conn = get_db_connection()
    cursor = conn.cursor()

    if session.get('is_super_admin'):
        cursor.execute("SELECT DISTINCT category FROM products")
        query  = "SELECT p.*, a.name as admin_name FROM products p LEFT JOIN admin a ON p.admin_id=a.admin_id WHERE 1=1"
        params = []
    else:
        cursor.execute("SELECT DISTINCT category FROM products WHERE admin_id=?", (admin_id,))
        query  = "SELECT p.*, a.name as admin_name FROM products p LEFT JOIN admin a ON p.admin_id=a.admin_id WHERE p.admin_id=?"
        params = [admin_id]

    categories = cursor.fetchall()

    if search:
        query += " AND p.name LIKE ?"
        params.append("%" + search + "%")
    if category_filter:
        query += " AND p.category = ?"
        params.append(category_filter)

    cursor.execute(query, params)
    products = cursor.fetchall()
    conn.close()

    return render_template("admin/item_list.html", products=products, categories=categories)


@app.route('/admin/view-item/<int:item_id>')
def view_item(item_id):
    if 'admin_id' not in session:
        flash("Please login!", "danger")
        return redirect('/admin-login')

    conn = get_db_connection()
    cursor = conn.cursor()
    if session.get('is_super_admin'):
        cursor.execute("SELECT * FROM products WHERE product_id = ?", (item_id,))
    else:
        cursor.execute("SELECT * FROM products WHERE product_id = ? AND admin_id=?",
                       (item_id, session['admin_id']))
    product = cursor.fetchone()
    conn.close()

    if not product:
        flash("Product not found or access denied!", "danger")
        return redirect('/admin/item-list')

    return render_template("admin/view_item.html", product=product)


@app.route('/admin/update-item/<int:item_id>', methods=['GET'])
def update_item_page(item_id):
    if 'admin_id' not in session:
        flash("Please login!", "danger")
        return redirect('/admin-login')

    conn = get_db_connection()
    cursor = conn.cursor()
    if session.get('is_super_admin'):
        cursor.execute("SELECT * FROM products WHERE product_id = ?", (item_id,))
    else:
        cursor.execute("SELECT * FROM products WHERE product_id = ? AND admin_id=?",
                       (item_id, session['admin_id']))
    product = cursor.fetchone()
    conn.close()

    if not product:
        flash("Product not found or access denied!", "danger")
        return redirect('/admin/item-list')

    return render_template("admin/update_item.html", product=product)


@app.route('/admin/update-item/<int:item_id>', methods=['POST'])
def update_item(item_id):
    if 'admin_id' not in session:
        flash("Please login!", "danger")
        return redirect('/admin-login')

    ensure_upload_dirs()
    name        = request.form['name']
    description = request.form['description']
    category    = request.form['category']
    price       = request.form['price']
    stock       = request.form.get('stock', 100)
    new_image   = request.files['image']

    conn = get_db_connection()
    cursor = conn.cursor()
    if session.get('is_super_admin'):
        cursor.execute("SELECT * FROM products WHERE product_id = ?", (item_id,))
    else:
        cursor.execute("SELECT * FROM products WHERE product_id = ? AND admin_id=?",
                       (item_id, session['admin_id']))
    product = cursor.fetchone()

    if not product:
        conn.close()
        flash("Product not found or access denied!", "danger")
        return redirect('/admin/item-list')

    product        = dict(product)
    old_image_name = product['image']

    if new_image and new_image.filename != "":
        new_filename = secure_filename(new_image.filename)
        new_image.save(os.path.join(app.config['UPLOAD_FOLDER'], new_filename))
        old_path = os.path.join(app.config['UPLOAD_FOLDER'], old_image_name)
        if os.path.exists(old_path):
            os.remove(old_path)
        final_image = new_filename
    else:
        final_image = old_image_name

    try:
        cursor.execute("""
            UPDATE products SET name=?, description=?, category=?, price=?, stock=?, image=?
            WHERE product_id=?
        """, (name, description, category, price, stock, final_image, item_id))
        conn.commit()
        flash("Product updated!", "success")
    except Exception as e:
        conn.rollback()
        flash(f"Error: {str(e)}", "danger")
    finally:
        conn.close()

    return redirect('/admin/item-list')


@app.route('/admin/delete-item/<int:item_id>')
def delete_item(item_id):
    if 'admin_id' not in session:
        flash("Please login!", "danger")
        return redirect('/admin-login')

    conn = get_db_connection()
    cursor = conn.cursor()
    if session.get('is_super_admin'):
        cursor.execute("SELECT image FROM products WHERE product_id=?", (item_id,))
    else:
        cursor.execute("SELECT image FROM products WHERE product_id=? AND admin_id=?",
                       (item_id, session['admin_id']))
    product = cursor.fetchone()

    if not product:
        conn.close()
        flash("Product not found or access denied!", "danger")
        return redirect('/admin/item-list')

    img_path = os.path.join(app.config['UPLOAD_FOLDER'], product['image'])
    if os.path.exists(img_path):
        os.remove(img_path)

    try:
        cursor.execute("DELETE FROM products WHERE product_id=?", (item_id,))
        conn.commit()
        flash("Product deleted!", "success")
    except Exception as e:
        conn.rollback()
        flash(f"Error: {str(e)}", "danger")
    finally:
        conn.close()

    return redirect('/admin/item-list')


# =========================================================
# ADMIN PROFILE
# =========================================================
@app.route('/admin/profile', methods=['GET'])
def admin_profile():
    if 'admin_id' not in session:
        flash("Please login!", "danger")
        return redirect('/admin-login')

    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM admin WHERE admin_id = ?", (session['admin_id'],))
    admin = cursor.fetchone()
    conn.close()
    return render_template("admin/admin_profile.html", admin=admin)


@app.route('/admin/profile', methods=['POST'])
def admin_profile_update():
    if 'admin_id' not in session:
        flash("Please login!", "danger")
        return redirect('/admin-login')

    ensure_upload_dirs()
    admin_id     = session['admin_id']
    name         = request.form['name']
    email        = request.form['email']
    new_password = request.form['password']
    new_image    = request.files['profile_image']

    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM admin WHERE admin_id = ?", (admin_id,))
    admin     = dict(cursor.fetchone())
    old_image = admin.get('profile_image')

    hashed = bcrypt.hashpw(new_password.encode('utf-8'), bcrypt.gensalt()) if new_password else admin['password']

    if new_image and new_image.filename != "":
        new_filename = secure_filename(new_image.filename)
        new_image.save(os.path.join(app.config['ADMIN_UPLOAD_FOLDER'], new_filename))
        if old_image:
            old_path = os.path.join(app.config['ADMIN_UPLOAD_FOLDER'], old_image)
            if os.path.exists(old_path):
                os.remove(old_path)
        final_image = new_filename
    else:
        final_image = old_image

    try:
        cursor.execute("""
            UPDATE admin SET name=?, email=?, password=?, profile_image=? WHERE admin_id=?
        """, (name, email, hashed, final_image, admin_id))
        conn.commit()
        session['admin_name']  = name
        session['admin_email'] = email
        flash("Profile updated!", "success")
    except Exception as e:
        conn.rollback()
        flash(f"Error: {str(e)}", "danger")
    finally:
        conn.close()

    return redirect('/admin/profile')


# =========================================================
# ADMIN — VIEW ORDERS
# =========================================================
@app.route('/admin/orders')
def admin_orders():
    if 'admin_id' not in session:
        flash("Please login!", "danger")
        return redirect('/admin-login')

    if session.get('is_super_admin'):
        return redirect('/super-admin/orders')

    admin_id = session['admin_id']
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("""
        SELECT DISTINCT o.*, u.name as user_name, u.email as user_email
        FROM orders o
        JOIN users u ON o.user_id=u.user_id
        JOIN order_items oi ON o.order_id=oi.order_id
        JOIN products p ON oi.product_id=p.product_id
        WHERE p.admin_id=?
        ORDER BY o.created_at DESC
    """, (admin_id,))
    orders = cursor.fetchall()
    conn.close()
    return render_template("admin/admin_orders.html", orders=orders, is_super_admin=False)


@app.route('/admin/order-details/<int:order_id>')
def admin_order_details(order_id):
    if 'admin_id' not in session:
        flash("Please login!", "danger")
        return redirect('/admin-login')

    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("""
        SELECT o.*, u.name as user_name, u.email as user_email, u.phone as user_phone
        FROM orders o JOIN users u ON o.user_id = u.user_id
        WHERE o.order_id = ?
    """, (order_id,))
    order = cursor.fetchone()

    if session.get('is_super_admin'):
        cursor.execute("SELECT * FROM order_items WHERE order_id=?", (order_id,))
    else:
        cursor.execute("""
            SELECT oi.* FROM order_items oi
            JOIN products p ON oi.product_id=p.product_id
            WHERE oi.order_id=? AND p.admin_id=?
        """, (order_id, session['admin_id']))
    items = cursor.fetchall()
    conn.close()

    if not order:
        flash("Order not found!", "danger")
        return redirect('/admin/orders')

    return render_template("admin/admin_order_details.html", order=order, items=items)


# =========================================================
# USER REGISTRATION
# =========================================================
@app.route('/user-register', methods=['GET', 'POST'])
def user_register():
    if request.method == 'GET':
        return render_template("user/user_register.html")

    name     = request.form['name']
    email    = request.form['email']
    phone    = request.form.get('phone', '')
    password = request.form['password']

    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM users WHERE email=?", (email,))
    existing = cursor.fetchone()

    if existing:
        conn.close()
        flash("Email already registered!", "danger")
        return redirect('/user-register')

    hashed = bcrypt.hashpw(password.encode('utf-8'), bcrypt.gensalt())
    try:
        cursor.execute(
            "INSERT INTO users (name, email, phone, password) VALUES (?, ?, ?, ?)",
            (name, email, phone, hashed)
        )
        conn.commit()
        flash("Registration successful! Please login.", "success")
    except Exception as e:
        conn.rollback()
        flash(f"Error: {str(e)}", "danger")
    finally:
        conn.close()

    return redirect('/user-login')


# =========================================================
# USER LOGIN
# =========================================================
@app.route('/user-login', methods=['GET', 'POST'])
def user_login():
    if request.method == 'GET':
        return render_template("user/user_login.html")

    email    = request.form['email']
    password = request.form['password']

    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM users WHERE email=?", (email,))
    user = cursor.fetchone()
    conn.close()

    if not user:
        flash("Email not found!", "danger")
        return redirect('/user-login')

    user   = dict(user)
    stored = user['password']
    if isinstance(stored, str):
        stored = stored.encode('utf-8')

    if not bcrypt.checkpw(password.encode('utf-8'), stored):
        flash("Incorrect password!", "danger")
        return redirect('/user-login')

    session['user_id']    = user['user_id']
    session['user_name']  = user['name']
    session['user_email'] = user['email']
    flash("Login successful!", "success")
    return redirect('/user-dashboard')


# =========================================================
# USER FORGOT PASSWORD
# =========================================================
@app.route('/user-forgot-password', methods=['GET', 'POST'])
def user_forgot_password():
    if request.method == 'GET':
        return render_template("user/user_forgot_password.html")

    email = request.form['email']
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("SELECT user_id FROM users WHERE email=?", (email,))
    user = cursor.fetchone()
    conn.close()

    if not user:
        flash("No account found with this email.", "danger")
        return redirect('/user-forgot-password')

    otp = random.randint(100000, 999999)
    session['reset_otp']   = otp
    session['reset_email'] = email
    session['reset_role']  = 'user'

    msg = Message("SmartCart Password Reset OTP", sender=config.MAIL_USERNAME, recipients=[email])
    msg.body = f"Your OTP to reset your SmartCart password is: {otp}. Valid for 10 minutes."
    mail.send(msg)

    flash("OTP sent to your email!", "success")
    return redirect('/verify-reset-otp')


@app.route('/user-dashboard')
def user_dashboard():
    if 'user_id' not in session:
        flash("Please login!", "danger")
        return redirect('/user-login')
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("SELECT DISTINCT category FROM products LIMIT 6")
    categories = cursor.fetchall()
    cursor.execute("SELECT * FROM products ORDER BY RANDOM() LIMIT 8")
    featured = cursor.fetchall()
    conn.close()
    return render_template("user/user_home.html",
        user_name=session['user_name'],
        categories=categories,
        featured=featured
    )


@app.route('/user-logout')
def user_logout():
    session.pop('user_id', None)
    session.pop('user_name', None)
    session.pop('user_email', None)
    flash("Logged out!", "success")
    return redirect('/')


# =========================================================
# USER PRODUCTS
# =========================================================
@app.route('/user/products')
def user_products():
    if 'user_id' not in session:
        flash("Please login!", "danger")
        return redirect('/user-login')

    search          = request.args.get('search', '')
    category_filter = request.args.get('category', '')
    sort            = request.args.get('sort', '')

    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("SELECT DISTINCT category FROM products")
    categories = cursor.fetchall()

    query  = "SELECT * FROM products WHERE 1=1"
    params = []
    if search:
        query += " AND name LIKE ?"
        params.append("%" + search + "%")
    if category_filter:
        query += " AND category = ?"
        params.append(category_filter)
    if sort == 'low':
        query += " ORDER BY price ASC"
    elif sort == 'high':
        query += " ORDER BY price DESC"
    elif sort == 'name':
        query += " ORDER BY name ASC"

    cursor.execute(query, params)
    products = cursor.fetchall()
    conn.close()

    return render_template("user/user_products.html", products=products, categories=categories)


@app.route('/user/product/<int:product_id>')
def user_product_details(product_id):
    if 'user_id' not in session:
        flash("Please login!", "danger")
        return redirect('/user-login')

    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM products WHERE product_id = ?", (product_id,))
    product = cursor.fetchone()

    if not product:
        conn.close()
        flash("Product not found!", "danger")
        return redirect('/user/products')

    product = dict(product)
    cursor.execute("SELECT * FROM products WHERE category=? AND product_id != ? LIMIT 4",
                   (product['category'], product_id))
    related = cursor.fetchall()
    conn.close()

    return render_template("user/product_details.html", product=product, related=related)


# =========================================================
# CART
# =========================================================
@app.route('/user/add-to-cart/<int:product_id>')
def add_to_cart(product_id):
    if 'user_id' not in session:
        flash("Please login!", "danger")
        return redirect('/user-login')

    if 'cart' not in session:
        session['cart'] = {}

    cart = session['cart']

    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM products WHERE product_id=?", (product_id,))
    product = cursor.fetchone()
    conn.close()

    if not product:
        flash("Product not found.", "danger")
        return redirect(request.referrer or '/user/products')

    product = dict(product)
    pid = str(product_id)
    if pid in cart:
        cart[pid]['quantity'] += 1
    else:
        cart[pid] = {
            'name':     product['name'],
            'price':    float(product['price']),
            'image':    product['image'],
            'quantity': 1
        }

    session['cart'] = cart
    flash("Item added to cart!", "success")
    return redirect('/user/cart')


@app.route('/user/cart')
def view_cart():
    if 'user_id' not in session:
        flash("Please login!", "danger")
        return redirect('/user-login')

    cart        = session.get('cart', {})
    grand_total = sum(item['price'] * item['quantity'] for item in cart.values())
    return render_template("user/cart.html", cart=cart, grand_total=grand_total)


@app.route('/user/cart/increase/<pid>')
def increase_quantity(pid):
    cart = session.get('cart', {})
    if pid in cart:
        cart[pid]['quantity'] += 1
    session['cart'] = cart
    return redirect('/user/cart')


@app.route('/user/cart/decrease/<pid>')
def decrease_quantity(pid):
    cart = session.get('cart', {})
    if pid in cart:
        cart[pid]['quantity'] -= 1
        if cart[pid]['quantity'] <= 0:
            cart.pop(pid)
    session['cart'] = cart
    return redirect('/user/cart')


@app.route('/user/cart/remove/<pid>')
def remove_from_cart(pid):
    cart = session.get('cart', {})
    if pid in cart:
        cart.pop(pid)
    session['cart'] = cart
    flash("Item removed!", "success")
    return redirect('/user/cart')


# =========================================================
# PAYMENT
# =========================================================
@app.route('/user/pay')
def user_pay():
    if 'user_id' not in session:
        flash("Please login!", "danger")
        return redirect('/user-login')

    cart = session.get('cart', {})
    if not cart:
        flash("Cart is empty!", "danger")
        return redirect('/user/products')

    total_amount    = sum(item['price'] * item['quantity'] for item in cart.values())
    razorpay_amount = int(total_amount * 100)

    razorpay_order = razorpay_client.order.create({
        "amount":          razorpay_amount,
        "currency":        "INR",
        "payment_capture": "1"
    })
    session['razorpay_order_id'] = razorpay_order['id']

    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM users WHERE user_id=?", (session['user_id'],))
    user = cursor.fetchone()
    conn.close()

    return render_template("user/payment.html",
        amount=total_amount,
        key_id=config.RAZORPAY_KEY_ID,
        order_id=razorpay_order['id'],
        user=user,
        cart=cart
    )


@app.route('/verify-payment', methods=['POST'])
def verify_payment():
    if 'user_id' not in session:
        flash("Please login!", "danger")
        return redirect('/user-login')

    razorpay_payment_id = request.form.get('razorpay_payment_id')
    razorpay_order_id   = request.form.get('razorpay_order_id')
    razorpay_signature  = request.form.get('razorpay_signature')

    delivery_name    = request.form.get('delivery_name', '')
    delivery_phone   = request.form.get('delivery_phone', '')
    delivery_address = request.form.get('delivery_address', '')
    delivery_city    = request.form.get('delivery_city', '')
    delivery_state   = request.form.get('delivery_state', '')
    delivery_pincode = request.form.get('delivery_pincode', '')

    if not (razorpay_payment_id and razorpay_order_id and razorpay_signature):
        flash("Payment verification failed.", "danger")
        return redirect('/user/cart')

    payload = {
        'razorpay_order_id':   razorpay_order_id,
        'razorpay_payment_id': razorpay_payment_id,
        'razorpay_signature':  razorpay_signature
    }

    try:
        razorpay_client.utility.verify_payment_signature(payload)
    except Exception:
        flash("Payment verification failed. Contact support.", "danger")
        return redirect('/user/cart')

    user_id = session['user_id']
    cart    = session.get('cart', {})

    if not cart:
        flash("Cart is empty!", "danger")
        return redirect('/user/products')

    total_amount = sum(item['price'] * item['quantity'] for item in cart.values())
    full_address = f"{delivery_name}, {delivery_phone}, {delivery_address}, {delivery_city}, {delivery_state} - {delivery_pincode}"

    conn = get_db_connection()
    cursor = conn.cursor()

    try:
        cursor.execute("""
            INSERT INTO orders
            (user_id, razorpay_order_id, razorpay_payment_id, amount, payment_status, delivery_address)
            VALUES (?, ?, ?, ?, ?, ?)
        """, (user_id, razorpay_order_id, razorpay_payment_id, total_amount, 'paid', full_address))

        order_db_id = cursor.lastrowid

        for pid_str, item in cart.items():
            product_id = int(pid_str)
            quantity   = item['quantity']

            cursor.execute("SELECT stock FROM products WHERE product_id=?", (product_id,))
            product = cursor.fetchone()

            if not product or product['stock'] < quantity:
                raise Exception(f"Insufficient stock for product ID {product_id}")

            cursor.execute("""
                INSERT INTO order_items
                (order_id, product_id, product_name, quantity, price)
                VALUES (?, ?, ?, ?, ?)
            """, (order_db_id, product_id, item['name'], quantity, item['price']))

            cursor.execute("""
                UPDATE products SET stock = stock - ? WHERE product_id = ?
            """, (quantity, product_id))

        conn.commit()
        session.pop('cart', None)
        session.pop('razorpay_order_id', None)
        flash("Payment successful! Order placed.", "success")
        return redirect(f"/user/order-success/{order_db_id}")

    except Exception as e:
        conn.rollback()
        app.logger.error("Order failed: %s\n%s", str(e), traceback.format_exc())
        flash(str(e), "danger")
        return redirect('/user/cart')

    finally:
        conn.close()


@app.route('/user/order-success/<int:order_db_id>')
def order_success(order_db_id):
    if 'user_id' not in session:
        flash("Please login!", "danger")
        return redirect('/user-login')

    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("""
        SELECT o.*, u.name as user_name, u.email as user_email, u.phone as user_phone
        FROM orders o JOIN users u ON o.user_id = u.user_id
        WHERE o.order_id=? AND o.user_id=?
    """, (order_db_id, session['user_id']))
    order = cursor.fetchone()
    cursor.execute("SELECT * FROM order_items WHERE order_id=?", (order_db_id,))
    items = cursor.fetchall()
    conn.close()

    if not order:
        flash("Order not found.", "danger")
        return redirect('/user/products')

    return render_template("user/order_success.html", order=order, items=items)


@app.route('/user/my-orders')
def my_orders():
    if 'user_id' not in session:
        flash("Please login!", "danger")
        return redirect('/user-login')

    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM orders WHERE user_id=? ORDER BY created_at DESC", (session['user_id'],))
    orders = cursor.fetchall()
    conn.close()
    return render_template("user/my_orders.html", orders=orders)


@app.route("/user/download-invoice/<int:order_id>")
def download_invoice(order_id):
    if 'user_id' not in session:
        flash("Please login!", "danger")
        return redirect('/user-login')

    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("""
        SELECT o.*, u.name as user_name, u.email as user_email, u.phone as user_phone
        FROM orders o JOIN users u ON o.user_id = u.user_id
        WHERE o.order_id=? AND o.user_id=?
    """, (order_id, session['user_id']))
    order = cursor.fetchone()
    cursor.execute("SELECT * FROM order_items WHERE order_id=?", (order_id,))
    items = cursor.fetchall()
    conn.close()

    if not order:
        flash("Order not found.", "danger")
        return redirect('/user/my-orders')

    html = render_template("user/invoice.html", order=order, items=items)
    pdf  = generate_pdf(html)
    if not pdf:
        flash("Error generating PDF", "danger")
        return redirect('/user/my-orders')

    response = make_response(pdf.getvalue())
    response.headers['Content-Type']        = 'application/pdf'
    response.headers['Content-Disposition'] = f"attachment; filename=invoice_{order_id}.pdf"
    return response


# =========================================================
# USER PROFILE
# =========================================================
@app.route('/user/profile', methods=['GET'])
def user_profile():
    if 'user_id' not in session:
        flash("Please login!", "danger")
        return redirect('/user-login')

    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM users WHERE user_id=?", (session['user_id'],))
    user = cursor.fetchone()
    conn.close()
    return render_template("user/user_profile.html", user=user)


@app.route('/user/profile', methods=['POST'])
def user_profile_update():
    if 'user_id' not in session:
        flash("Please login!", "danger")
        return redirect('/user-login')

    name         = request.form['name']
    email        = request.form['email']
    phone        = request.form.get('phone', '')
    new_password = request.form.get('password', '')

    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM users WHERE user_id=?", (session['user_id'],))
    user   = dict(cursor.fetchone())
    hashed = bcrypt.hashpw(new_password.encode('utf-8'), bcrypt.gensalt()) if new_password else user['password']

    try:
        cursor.execute("""
            UPDATE users SET name=?, email=?, phone=?, password=? WHERE user_id=?
        """, (name, email, phone, hashed, session['user_id']))
        conn.commit()
        session['user_name']  = name
        session['user_email'] = email
        flash("Profile updated!", "success")
    except Exception as e:
        conn.rollback()
        flash(f"Error: {str(e)}", "danger")
    finally:
        conn.close()

    return redirect('/user/profile')


if __name__ == '__main__':
    app.run(debug=True)