"""
init_db.py — Run this once before starting the app for the first time.
Usage:  python init_db.py
"""

import sqlite3
import os

DB_PATH = os.environ.get('SQLITE_DB_PATH', 'smartcart.db')


def init_db():
    conn = sqlite3.connect(DB_PATH)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    cursor = conn.cursor()

    cursor.executescript("""
        -- ─────────────────────────────────────────
        -- ADMIN TABLE
        -- ─────────────────────────────────────────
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

        -- ─────────────────────────────────────────
        -- USERS TABLE
        -- ─────────────────────────────────────────
        CREATE TABLE IF NOT EXISTS users (
            user_id    INTEGER PRIMARY KEY AUTOINCREMENT,
            name       TEXT    NOT NULL,
            email      TEXT    NOT NULL UNIQUE,
            phone      TEXT,
            password   TEXT    NOT NULL,
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP
        );

        -- ─────────────────────────────────────────
        -- PRODUCTS TABLE
        -- ─────────────────────────────────────────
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

        -- ─────────────────────────────────────────
        -- ORDERS TABLE
        -- ─────────────────────────────────────────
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

        -- ─────────────────────────────────────────
        -- ORDER ITEMS TABLE
        -- ─────────────────────────────────────────
        CREATE TABLE IF NOT EXISTS order_items (
            item_id      INTEGER PRIMARY KEY AUTOINCREMENT,
            order_id     INTEGER NOT NULL,
            product_id   INTEGER,
            product_name TEXT,
            quantity     INTEGER NOT NULL,
            price        REAL    NOT NULL,
            FOREIGN KEY (order_id)   REFERENCES orders(order_id)   ON DELETE CASCADE,
            FOREIGN KEY (product_id) REFERENCES products(product_id) ON DELETE SET NULL
        );

        -- ─────────────────────────────────────────
        -- INDEXES for common query patterns
        -- ─────────────────────────────────────────
        CREATE INDEX IF NOT EXISTS idx_products_admin_id   ON products(admin_id);
        CREATE INDEX IF NOT EXISTS idx_products_category   ON products(category);
        CREATE INDEX IF NOT EXISTS idx_orders_user_id      ON orders(user_id);
        CREATE INDEX IF NOT EXISTS idx_orders_payment_status ON orders(payment_status);
        CREATE INDEX IF NOT EXISTS idx_order_items_order_id  ON order_items(order_id);
        CREATE INDEX IF NOT EXISTS idx_order_items_product_id ON order_items(product_id);
        CREATE INDEX IF NOT EXISTS idx_admin_approval_status ON admin(approval_status);
        CREATE INDEX IF NOT EXISTS idx_admin_approval_token  ON admin(approval_token);
    """)

    conn.commit()
    conn.close()
    print(f"✅ Database initialised at: {os.path.abspath(DB_PATH)}")
    print("   Tables created: admin, users, products, orders, order_items")
    print("   Indexes created for common query patterns.")
    print("\n   Next step: Visit /setup-super-admin to create your Super Admin account.")


if __name__ == '__main__':
    if os.path.exists(DB_PATH):
        confirm = input(f"Database '{DB_PATH}' already exists. Re-initialise? (yes/no): ").strip().lower()
        if confirm != 'yes':
            print("Aborted.")
            exit(0)

    init_db()