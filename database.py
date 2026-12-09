
import sqlite3
from pathlib import Path
from werkzeug.security import generate_password_hash


# ==========================================
# DATABASE CONFIGURATION
# ==========================================

BASE_DIR = Path(__file__).resolve().parent
DATABASE = BASE_DIR / "fuel_flow.db"


def get_db_connection():
    """Create a connection to the SQLite database."""

    connection = sqlite3.connect(DATABASE)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")

    return connection


# ==========================================
# DATABASE INITIALIZATION
# ==========================================

def initialize_database():
    """Create all FuelFlow360 database tables."""

    connection = get_db_connection()
    cursor = connection.cursor()

    try:

        # 1. USERS

        cursor.execute("""
            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                username TEXT NOT NULL UNIQUE,
                password_hash TEXT NOT NULL,
                full_name TEXT NOT NULL,
                role TEXT NOT NULL DEFAULT 'viewer'
                    CHECK(role IN (
                        'admin',
                        'manager',
                        'quality_officer',
                        'dispatcher',
                        'viewer'
                    )),
                created_at TEXT DEFAULT CURRENT_TIMESTAMP
            )
        """)


        # 2. PETROLEUM PRODUCTS

        cursor.execute("""
            CREATE TABLE IF NOT EXISTS products (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                product_code TEXT NOT NULL UNIQUE,
                product_name TEXT NOT NULL,
                grade TEXT,
                unit TEXT DEFAULT 'Litres',
                description TEXT,
                created_at TEXT DEFAULT CURRENT_TIMESTAMP
            )
        """)


        # 3. STORAGE TANKS

        cursor.execute("""
            CREATE TABLE IF NOT EXISTS tanks (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                tank_code TEXT NOT NULL UNIQUE,
                tank_name TEXT NOT NULL,
                product_id INTEGER NOT NULL,
                capacity REAL NOT NULL CHECK(capacity > 0),
                current_stock REAL NOT NULL DEFAULT 0
                    CHECK(
                        current_stock >= 0
                        AND current_stock <= capacity
                    ),
                location TEXT,
                status TEXT DEFAULT 'Active',
                created_at TEXT DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY(product_id) REFERENCES products(id)
            )
        """)


        # 4. IMPORT RECORDS

        cursor.execute("""
            CREATE TABLE IF NOT EXISTS imports (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                shipment_id TEXT NOT NULL UNIQUE,
                product_id INTEGER NOT NULL,
                tank_id INTEGER NOT NULL,
                quantity REAL NOT NULL CHECK(quantity > 0),
                origin TEXT NOT NULL,
                import_date TEXT NOT NULL,
                document_number TEXT,
                status TEXT DEFAULT 'Received',
                created_at TEXT DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY(product_id) REFERENCES products(id),
                FOREIGN KEY(tank_id) REFERENCES tanks(id)
            )
        """)


        # 5. EXPORT RECORDS

        cursor.execute("""
            CREATE TABLE IF NOT EXISTS exports (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                shipment_id TEXT NOT NULL UNIQUE,
                product_id INTEGER NOT NULL,
                tank_id INTEGER NOT NULL,
                quantity REAL NOT NULL CHECK(quantity > 0),
                destination TEXT NOT NULL,
                export_date TEXT NOT NULL,
                document_number TEXT,
                status TEXT DEFAULT 'Dispatched',
                created_at TEXT DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY(product_id) REFERENCES products(id),
                FOREIGN KEY(tank_id) REFERENCES tanks(id)
            )
        """)


        # 6. DISTRIBUTION RECORDS

        cursor.execute("""
            CREATE TABLE IF NOT EXISTS distributions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                distribution_code TEXT NOT NULL UNIQUE,
                product_id INTEGER NOT NULL,
                quantity REAL NOT NULL CHECK(quantity > 0),
                destination TEXT NOT NULL,
                distribution_date TEXT NOT NULL,
                status TEXT DEFAULT 'Pending',
                created_at TEXT DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY(product_id) REFERENCES products(id)
            )
        """)


        # 7. QUALITY REPORTS

        cursor.execute("""
            CREATE TABLE IF NOT EXISTS quality_reports (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                product_id INTEGER NOT NULL,
                batch_number TEXT NOT NULL,
                density REAL,
                sulfur_content REAL,
                flash_point REAL,
                test_result TEXT DEFAULT 'Pending',
                remarks TEXT,
                tested_at TEXT DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY(product_id) REFERENCES products(id)
            )
        """)


        # 8. SAFETY DOCUMENTS

        cursor.execute("""
            CREATE TABLE IF NOT EXISTS safety_documents (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                document_name TEXT NOT NULL,
                document_type TEXT NOT NULL,
                document_number TEXT,
                issue_date TEXT,
                expiry_date TEXT,
                status TEXT DEFAULT 'Pending',
                created_at TEXT DEFAULT CURRENT_TIMESTAMP
            )
        """)


        # 9. AUDIT LOGS

        cursor.execute("""
            CREATE TABLE IF NOT EXISTS audit_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                username TEXT NOT NULL,
                action TEXT NOT NULL,
                details TEXT,
                created_at TEXT DEFAULT CURRENT_TIMESTAMP
            )
        """)


        # 10. INVENTORY TRANSACTIONS
        # NEW TABLE FOR STEP 7

        cursor.execute("""
            CREATE TABLE IF NOT EXISTS inventory_transactions (

                id INTEGER PRIMARY KEY AUTOINCREMENT,

                transaction_code TEXT NOT NULL UNIQUE,

                tank_id INTEGER NOT NULL,

                product_id INTEGER NOT NULL,

                transaction_type TEXT NOT NULL
                    CHECK(
                        transaction_type IN (
                            'STOCK_IN',
                            'STOCK_OUT'
                        )
                    ),

                quantity REAL NOT NULL CHECK(quantity > 0),

                previous_stock REAL NOT NULL,

                new_stock REAL NOT NULL,

                reference_number TEXT,

                notes TEXT,

                username TEXT NOT NULL,

                created_at TEXT DEFAULT CURRENT_TIMESTAMP,

                FOREIGN KEY(tank_id) REFERENCES tanks(id),

                FOREIGN KEY(product_id) REFERENCES products(id)

            )
        """)


        # INVENTORY SEARCH INDEXES

        cursor.execute("""
            CREATE INDEX IF NOT EXISTS
            idx_inventory_tank
            ON inventory_transactions(tank_id)
        """)

        cursor.execute("""
            CREATE INDEX IF NOT EXISTS
            idx_inventory_date
            ON inventory_transactions(created_at)
        """)

        cursor.execute("""
            CREATE INDEX IF NOT EXISTS
            idx_inventory_type
            ON inventory_transactions(transaction_type)
        """)


        # ==========================================
        # DEFAULT ADMINISTRATOR
        # ==========================================

        cursor.execute("""
            INSERT OR IGNORE INTO users
            (username, password_hash, full_name, role)
            VALUES (?, ?, ?, ?)
        """, (
            "admin",
            generate_password_hash("Admin@123"),
            "System Administrator",
            "admin"
        ))


        # ==========================================
        # SAMPLE PETROLEUM PRODUCTS
        # ==========================================

        sample_products = [

            ("PET001", "Petrol", "Regular"),

            ("DSL001", "Diesel", "Standard"),

            ("KER001", "Kerosene", "Standard"),

            ("JET001", "Aviation Fuel", "Jet A-1")

        ]

        for code, name, grade in sample_products:

            cursor.execute("""
                INSERT OR IGNORE INTO products
                (product_code, product_name, grade)
                VALUES (?, ?, ?)
            """, (code, name, grade))


        # ==========================================
        # SAMPLE STORAGE TANKS
        # ==========================================

        sample_tanks = [

            ("TANK-01", "Petrol Storage Tank",
             "PET001", 20000, 12000),

            ("TANK-02", "Diesel Storage Tank",
             "DSL001", 30000, 18000),

            ("TANK-03", "Kerosene Storage Tank",
             "KER001", 15000, 7500),

            ("TANK-04", "Aviation Fuel Tank",
             "JET001", 25000, 10000)

        ]

        for code, name, product_code, capacity, stock in sample_tanks:

            cursor.execute("""
                INSERT OR IGNORE INTO tanks
                (
                    tank_code,
                    tank_name,
                    product_id,
                    capacity,
                    current_stock,
                    location
                )

                SELECT ?, ?, id, ?, ?, ?

                FROM products

                WHERE product_code = ?

            """, (
                code,
                name,
                capacity,
                stock,
                "Demo Terminal",
                product_code
            ))


        # SAVE DATABASE CHANGES

        connection.commit()

        print("\n====================================")
        print("       FUELFLOW360 DATABASE")
        print("====================================")
        print("Existing tables : Preserved")
        print("Inventory table : Created/Verified")
        print("Sample products : Verified")
        print("Sample tanks    : Verified")
        print("Database        : Connected")
        print("Status          : SUCCESS")
        print("====================================\n")

    except Exception:

        connection.rollback()
        raise

    finally:

        connection.close()


# ==========================================
# APPLICATION ENTRY POINT
# ==========================================

if __name__ == "__main__":

    initialize_database()
