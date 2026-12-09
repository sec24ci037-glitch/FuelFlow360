import io
import csv
import math
import uuid
import sqlite3
from pathlib import Path
from functools import wraps
from flask import (
    Flask,
    render_template,
    request,
    redirect,
    url_for,
    session,
    jsonify,
    Response,
    flash
)
from werkzeug.security import check_password_hash
from werkzeug.utils import secure_filename

from database import initialize_database, get_db_connection
from import_engine import validate_import_file


# =====================================================
# CONFIGURATION
# =====================================================

app = Flask(__name__)

app.config["SECRET_KEY"] = (
    "FuelFlow360-Development-Secret-Change-Before-Deployment"
)

app.config["SESSION_COOKIE_HTTPONLY"] = True
app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
app.config["MAX_CONTENT_LENGTH"] = 10 * 1024 * 1024

BASE_DIR = Path(__file__).resolve().parent
UPLOAD_FOLDER = BASE_DIR / "uploads"
UPLOAD_FOLDER.mkdir(exist_ok=True)

app.config["UPLOAD_FOLDER"] = str(UPLOAD_FOLDER)

ALLOWED_EXTENSIONS = {"csv", "xlsx", "xls"}


# =====================================================
# HELPER FUNCTIONS
# =====================================================

def allowed_file(filename):
    return (
        "." in filename
        and filename.rsplit(".", 1)[1].lower()
        in ALLOWED_EXTENSIONS
    )


def record_audit(username, action, details):
    connection = get_db_connection()
    try:
        connection.execute(
            """
            INSERT INTO audit_logs (username, action, details)
            VALUES (?, ?, ?)
            """,
            (username, action, details)
        )
        connection.commit()
    finally:
        connection.close()


def get_product(product_id):
    connection = get_db_connection()
    try:
        return connection.execute(
            "SELECT * FROM products WHERE id = ?",
            (product_id,)
        ).fetchone()
    finally:
        connection.close()


# =====================================================
# AUTHENTICATION
# =====================================================

def login_required(route_function):
    @wraps(route_function)
    def wrapper(*args, **kwargs):
        if "user_id" not in session:
            return redirect(url_for("login"))
        return route_function(*args, **kwargs)
    return wrapper


def role_required(*allowed_roles):
    def decorator(route_function):
        @wraps(route_function)
        def wrapper(*args, **kwargs):
            if "user_id" not in session:
                return redirect(url_for("login"))

            if session.get("role") not in allowed_roles:
                return "Access Denied", 403

            return route_function(*args, **kwargs)
        return wrapper
    return decorator


# =====================================================
# LOGIN
# =====================================================

@app.route("/", methods=["GET", "POST"])
@app.route("/login", methods=["GET", "POST"])
def login():

    if "user_id" in session:
        return redirect(url_for("dashboard"))

    error = None

    if request.method == "POST":

        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")

        if not username or not password:
            error = "Please enter username and password."

        else:
            connection = get_db_connection()
            try:
                user = connection.execute(
                    "SELECT * FROM users WHERE username = ?",
                    (username,)
                ).fetchone()
            finally:
                connection.close()

            if user and check_password_hash(
                user["password_hash"], password
            ):

                session.clear()
                session["user_id"] = user["id"]
                session["username"] = user["username"]
                session["full_name"] = user["full_name"]
                session["role"] = user["role"]

                record_audit(
                    username,
                    "LOGIN",
                    "User logged into FuelFlow360"
                )

                return redirect(url_for("dashboard"))

            error = "Invalid username or password."

    return render_template("login.html", error=error)


# =====================================================
# DASHBOARD
# =====================================================

@app.route("/dashboard")
@login_required
def dashboard():

    connection = get_db_connection()

    try:
        product_count = connection.execute(
            "SELECT COUNT(*) FROM products"
        ).fetchone()[0]

        tank_count = connection.execute(
            "SELECT COUNT(*) FROM tanks"
        ).fetchone()[0]

        total_stock = connection.execute(
            """
            SELECT COALESCE(SUM(current_stock), 0)
            FROM tanks
            """
        ).fetchone()[0]

        low_stock_count = connection.execute(
            """
            SELECT COUNT(*)
            FROM tanks
            WHERE capacity > 0
            AND current_stock >= 0
            AND current_stock * 100.0 / capacity <= 20
            """
        ).fetchone()[0]

        tanks = connection.execute(
            """
            SELECT
                tanks.*,
                products.product_name,
                ROUND(
                    tanks.current_stock * 100.0 /
                    NULLIF(tanks.capacity, 0), 2
                ) AS stock_percentage
            FROM tanks
            LEFT JOIN products
                ON tanks.product_id = products.id
            ORDER BY tanks.tank_code
            """
        ).fetchall()

        recent_activities = connection.execute(
            """
            SELECT username, action, details, created_at
            FROM audit_logs
            ORDER BY id DESC
            LIMIT 8
            """
        ).fetchall()

    finally:
        connection.close()

    return render_template(
        "dashboard.html",
        full_name=session["full_name"],
        role=session["role"],
        product_count=product_count,
        tank_count=tank_count,
        total_stock=total_stock,
        low_stock_count=low_stock_count,
        tanks=tanks,
        recent_activities=recent_activities
    )


# =====================================================
# PRODUCT MANAGEMENT - VIEW AND SEARCH
# =====================================================

@app.route("/products")
@login_required
def products():

    search_query = request.args.get("search", "").strip()

    connection = get_db_connection()

    try:
        products_list = connection.execute(
            """
            SELECT
                products.*,
                COUNT(tanks.id) AS assigned_tanks
            FROM products
            LEFT JOIN tanks
                ON products.id = tanks.product_id
            WHERE products.product_code LIKE ?
               OR products.product_name LIKE ?
            GROUP BY products.id
            ORDER BY products.product_name
            """,
            (f"%{search_query}%", f"%{search_query}%")
        ).fetchall()

        product_count = connection.execute(
            "SELECT COUNT(*) FROM products"
        ).fetchone()[0]

    finally:
        connection.close()

    return render_template(
        "products.html",
        products=products_list,
        product_count=product_count,
        search_query=search_query,
        full_name=session.get("full_name"),
        role=session.get("role")
    )


# =====================================================
# ADD PRODUCT
# =====================================================

@app.route("/products/add", methods=["GET", "POST"])
@login_required
@role_required("admin", "manager")
def add_product():

    error = None

    if request.method == "POST":

        product_code = request.form.get(
            "product_code", ""
        ).strip().upper()

        product_name = request.form.get(
            "product_name", ""
        ).strip()

        if not product_code or not product_name:
            error = "Product code and product name are required."

        else:
            connection = get_db_connection()

            try:
                existing = connection.execute(
                    """
                    SELECT id FROM products
                    WHERE product_code = ?
                    """,
                    (product_code,)
                ).fetchone()

                if existing:
                    error = "This product code already exists."

                else:
                    connection.execute(
                        """
                        INSERT INTO products
                        (product_code, product_name)
                        VALUES (?, ?)
                        """,
                        (product_code, product_name)
                    )
                    connection.commit()

            finally:
                connection.close()

            if not error:
                record_audit(
                    session["username"],
                    "PRODUCT_ADDED",
                    f"Added {product_name} ({product_code})"
                )
                flash("Product added successfully.", "success")
                return redirect(url_for("products"))

    return render_template(
        "product_form.html",
        product=None,
        form_title="Add New Product",
        error=error
    )


# =====================================================
# EDIT PRODUCT
# =====================================================

@app.route(
    "/products/edit/<int:product_id>",
    methods=["GET", "POST"]
)
@login_required
@role_required("admin", "manager")
def edit_product(product_id):

    connection = get_db_connection()

    try:
        product = connection.execute(
            "SELECT * FROM products WHERE id = ?",
            (product_id,)
        ).fetchone()

        if not product:
            return "Product not found", 404

        if request.method == "GET":
            return render_template(
                "product_form.html",
                product=product,
                form_title="Edit Product",
                error=None
            )

        product_code = request.form.get(
            "product_code", ""
        ).strip().upper()

        product_name = request.form.get(
            "product_name", ""
        ).strip()

        error = None

        if not product_code or not product_name:
            error = "Product code and name are required."

        else:
            duplicate = connection.execute(
                """
                SELECT id FROM products
                WHERE product_code = ? AND id != ?
                """,
                (product_code, product_id)
            ).fetchone()

            if duplicate:
                error = "This product code is already in use."

        if error:
            return render_template(
                "product_form.html",
                product=product,
                form_title="Edit Product",
                error=error
            ), 400

        connection.execute(
            """
            UPDATE products
            SET product_code = ?, product_name = ?
            WHERE id = ?
            """,
            (product_code, product_name, product_id)
        )
        connection.commit()

    finally:
        connection.close()

    record_audit(
        session["username"],
        "PRODUCT_UPDATED",
        f"Updated {product_name} ({product_code})"
    )

    flash("Product updated successfully.", "success")
    return redirect(url_for("products"))


# =====================================================
# DELETE PRODUCT
# =====================================================

@app.route(
    "/products/delete/<int:product_id>",
    methods=["POST"]
)
@login_required
@role_required("admin", "manager")
def delete_product(product_id):

    connection = get_db_connection()

    try:
        product = connection.execute(
            "SELECT * FROM products WHERE id = ?",
            (product_id,)
        ).fetchone()

        if not product:
            return "Product not found", 404

        assigned_tanks = connection.execute(
            """
            SELECT COUNT(*)
            FROM tanks
            WHERE product_id = ?
            """,
            (product_id,)
        ).fetchone()[0]

        if assigned_tanks > 0:
            flash(
                "Cannot delete this product. It is assigned to a tank.",
                "error"
            )
            return redirect(url_for("products"))

        product_name = product["product_name"]
        product_code = product["product_code"]

        connection.execute(
            "DELETE FROM products WHERE id = ?",
            (product_id,)
        )
        connection.commit()

    finally:
        connection.close()

    record_audit(
        session["username"],
        "PRODUCT_DELETED",
        f"Deleted {product_name} ({product_code})"
    )

    flash("Product deleted successfully.", "success")
    return redirect(url_for("products"))


# =====================================================
# IMPORT CENTRE
# =====================================================

@app.route("/imports")
@login_required
@role_required("admin", "manager", "dispatcher")
def imports():

    return render_template(
        "import.html",
        full_name=session.get("full_name"),
        role=session.get("role"),
        upload_error=None
    )


# =====================================================
# IMPORT PREVIEW
# =====================================================

@app.route("/imports/preview", methods=["POST"])
@login_required
@role_required("admin", "manager", "dispatcher")
def import_preview():

    uploaded_file = request.files.get("file")

    if not uploaded_file or not uploaded_file.filename:
        return render_template(
            "import.html",
            full_name=session.get("full_name"),
            role=session.get("role"),
            upload_error="Please select a file."
        )

    if not allowed_file(uploaded_file.filename):
        return render_template(
            "import.html",
            full_name=session.get("full_name"),
            role=session.get("role"),
            upload_error="Only CSV and Excel files are supported."
        )

    original_filename = secure_filename(uploaded_file.filename)
    extension = original_filename.rsplit(".", 1)[1].lower()

    stored_filename = uuid.uuid4().hex + "." + extension
    file_path = UPLOAD_FOLDER / stored_filename

    try:
        uploaded_file.save(file_path)

        result = validate_import_file(file_path)

        record_audit(
            session["username"],
            "IMPORT_PREVIEW",
            (
                f"File: {original_filename}; "
                f"Total: {result.get('total_rows', 0)}; "
                f"Valid: {result.get('valid_count', 0)}; "
                f"Invalid: {result.get('invalid_count', 0)}"
            )
        )

        return render_template(
            "import_preview.html",
            result=result,
            filename=original_filename
        )

    except Exception:
        app.logger.exception("Import validation failed")

        return render_template(
            "import.html",
            full_name=session.get("full_name"),
            role=session.get("role"),
            upload_error="Unable to process this file."
        ), 400

    finally:
        if file_path.exists():
            file_path.unlink()


# =====================================================
# PRODUCTS API
# =====================================================

@app.route("/api/products")
@login_required
def get_products():

    connection = get_db_connection()

    try:
        products_list = connection.execute(
            """
            SELECT *
            FROM products
            ORDER BY product_code
            """
        ).fetchall()

    finally:
        connection.close()

    return jsonify([dict(p) for p in products_list])


# =====================================================
# TANKS API
# =====================================================

@app.route("/api/tanks")
@login_required
def get_tanks():

    connection = get_db_connection()

    try:
        tanks = connection.execute(
            """
            SELECT
                tanks.*,
                products.product_name,
                ROUND(
                    tanks.current_stock * 100.0 /
                    NULLIF(tanks.capacity, 0), 2
                ) AS stock_percentage
            FROM tanks
            LEFT JOIN products
                ON tanks.product_id = products.id
            ORDER BY tanks.tank_code
            """
        ).fetchall()

    finally:
        connection.close()

    return jsonify([dict(t) for t in tanks])


# =====================================================
# ACTIVITIES API
# =====================================================

@app.route("/api/activities")
@login_required
def get_activities():

    connection = get_db_connection()

    try:
        activities = connection.execute(
            """
            SELECT username, action, details, created_at
            FROM audit_logs
            ORDER BY id DESC
            LIMIT 20
            """
        ).fetchall()

    finally:
        connection.close()

    return jsonify([dict(a) for a in activities])


# =====================================================
# DASHBOARD SUMMARY API
# =====================================================

@app.route("/api/dashboard-summary")
@login_required
def dashboard_summary():

    connection = get_db_connection()

    try:
        product_count = connection.execute(
            "SELECT COUNT(*) FROM products"
        ).fetchone()[0]

        tank_count = connection.execute(
            "SELECT COUNT(*) FROM tanks"
        ).fetchone()[0]

        total_stock = connection.execute(
            """
            SELECT COALESCE(SUM(current_stock), 0)
            FROM tanks
            """
        ).fetchone()[0]

        low_stock_count = connection.execute(
            """
            SELECT COUNT(*)
            FROM tanks
            WHERE capacity > 0
            AND current_stock >= 0
            AND current_stock * 100.0 / capacity <= 20
            """
        ).fetchone()[0]

    finally:
        connection.close()

    return jsonify({
        "product_count": product_count,
        "tank_count": tank_count,
        "total_stock": total_stock,
        "low_stock_count": low_stock_count,
        "status": "Success"
    })


# =====================================================
# ADMIN TEST
# =====================================================

@app.route("/admin-test")
@role_required("admin")
def admin_test():

    return jsonify({
        "status": "Success",
        "message": "Admin authentication successful",
        "username": session.get("username"),
        "role": session.get("role")
    })


# =====================================================
# LOGOUT
# =====================================================

@app.route("/logout")
@login_required
def logout():

    record_audit(
        session.get("username"),
        "LOGOUT",
        "User logged out of FuelFlow360"
    )

    session.clear()
    return redirect(url_for("login"))


# =====================================================
# HEALTH CHECK
# =====================================================

@app.route("/health")
def health():

    connection = get_db_connection()

    try:
        connection.execute("SELECT 1")
    finally:
        connection.close()

    return jsonify({
        "application": "FuelFlow360",
        "backend": "Running",
        "database": "Connected",
        "import_engine": "Connected",
        "status": "Success"
    })


# =====================================================
# ERROR HANDLERS
# =====================================================

@app.errorhandler(413)
def file_too_large(error):
    return jsonify({
        "status": "Error",
        "message": "File too large. Maximum size is 10 MB."
    }), 413


# ==========================================
# INVENTORY MANAGEMENT
# ==========================================

def get_inventory_data():

    connection = get_db_connection()

    try:

        tanks = connection.execute("""
            SELECT
                t.*,
                p.product_name,
                p.product_code,
                p.unit,
                ROUND(
                    (t.current_stock * 100.0) / t.capacity,
                    2
                ) AS stock_percentage
            FROM tanks t
            JOIN products p ON p.id = t.product_id
            ORDER BY t.tank_code
        """).fetchall()

        transactions = connection.execute("""
            SELECT
                i.*,
                t.tank_code,
                t.tank_name,
                p.product_name
            FROM inventory_transactions i
            JOIN tanks t ON t.id = i.tank_id
            JOIN products p ON p.id = i.product_id
            ORDER BY i.id DESC
            LIMIT 100
        """).fetchall()

        summary = connection.execute("""
            SELECT
                COUNT(*) AS tank_count,
                COALESCE(SUM(current_stock), 0) AS total_stock,
                COALESCE(SUM(capacity), 0) AS total_capacity,
                SUM(
                    CASE
                        WHEN current_stock * 100.0 / capacity <= 20
                        THEN 1 ELSE 0
                    END
                ) AS low_stock_count
            FROM tanks
        """).fetchone()

        return tanks, transactions, summary

    finally:
        connection.close()


@app.route("/inventory")
@login_required
@role_required("admin", "manager", "dispatcher")
def inventory():

    tanks, transactions, summary = get_inventory_data()

    return render_template(
        "inventory.html",
        full_name=session.get("full_name"),
        role=session.get("role"),
        tanks=tanks,
        transactions=transactions,
        summary=summary,
        success=request.args.get("success"),
        error=request.args.get("error")
    )


# ==========================================
# ADD OR REMOVE STOCK
# ==========================================

@app.route("/inventory/update", methods=["POST"])
@login_required
@role_required("admin", "manager", "dispatcher")
def update_inventory():

    tank_id = request.form.get("tank_id", "").strip()
    transaction_type = request.form.get(
        "transaction_type", ""
    ).strip().upper()

    quantity_input = request.form.get("quantity", "").strip()
    reference_number = request.form.get(
        "reference_number", ""
    ).strip()

    notes = request.form.get("notes", "").strip()

    if not tank_id or not quantity_input:
        return redirect(url_for(
            "inventory",
            error="Please complete all required fields."
        ))

    if transaction_type not in ("STOCK_IN", "STOCK_OUT"):
        return redirect(url_for(
            "inventory",
            error="Invalid stock transaction type."
        ))

    try:

        tank_id = int(tank_id)
        quantity = float(quantity_input)

        if quantity <= 0:
            raise ValueError

        if quantity != quantity or quantity == float("inf"):
            raise ValueError

    except (ValueError, TypeError, OverflowError):

        return redirect(url_for(
            "inventory",
            error="Enter a valid positive quantity."
        ))

    connection = get_db_connection()

    try:

        # Lock the database for a safe stock update.
        connection.execute("BEGIN IMMEDIATE")

        tank = connection.execute("""
            SELECT *
            FROM tanks
            WHERE id = ?
        """, (tank_id,)).fetchone()

        if not tank:
            connection.rollback()

            return redirect(url_for(
                "inventory",
                error="Selected tank does not exist."
            ))

        if tank["status"] != "Active":
            connection.rollback()

            return redirect(url_for(
                "inventory",
                error="Cannot update an inactive tank."
            ))

        previous_stock = float(tank["current_stock"])
        capacity = float(tank["capacity"])

        # Calculate new stock.

        if transaction_type == "STOCK_IN":

            new_stock = previous_stock + quantity

            if new_stock > capacity:
                connection.rollback()

                return redirect(url_for(
                    "inventory",
                    error=(
                        f"Insufficient tank capacity. "
                        f"Available capacity: "
                        f"{capacity - previous_stock:.2f} litres."
                    )
                ))

        else:

            new_stock = previous_stock - quantity

            if new_stock < 0:
                connection.rollback()

                return redirect(url_for(
                    "inventory",
                    error=(
                        f"Insufficient stock. "
                        f"Available stock: "
                        f"{previous_stock:.2f} litres."
                    )
                ))

        # Update tank stock.

        connection.execute("""
            UPDATE tanks
            SET current_stock = ?
            WHERE id = ?
        """, (new_stock, tank_id))

        # Create unique transaction number.

        transaction_code = (
            "INV-" + uuid.uuid4().hex[:12].upper()
        )

        # Save transaction history.

        connection.execute("""
            INSERT INTO inventory_transactions
            (
                transaction_code,
                tank_id,
                product_id,
                transaction_type,
                quantity,
                previous_stock,
                new_stock,
                reference_number,
                notes,
                username
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            transaction_code,
            tank_id,
            tank["product_id"],
            transaction_type,
            quantity,
            previous_stock,
            new_stock,
            reference_number,
            notes,
            session["username"]
        ))

        # Record audit activity.

        connection.execute("""
            INSERT INTO audit_logs
            (username, action, details)
            VALUES (?, ?, ?)
        """, (
            session["username"],
            transaction_type,
            (
                f"Tank: {tank['tank_code']}; "
                f"Quantity: {quantity}; "
                f"Previous: {previous_stock}; "
                f"New: {new_stock}; "
                f"Reference: {reference_number}"
            )
        ))

        connection.commit()

        return redirect(url_for(
            "inventory",
            success=(
                f"Stock updated successfully! "
                f"Transaction: {transaction_code}"
            )
        ))

    except Exception:

        connection.rollback()
        app.logger.exception("Inventory update failed")

        return redirect(url_for(
            "inventory",
            error="Unable to update inventory. Please try again."
        ))

    finally:

        connection.close()


# ==========================================
# INVENTORY CSV EXPORT
# ==========================================

@app.route("/inventory/export")
@login_required
@role_required("admin", "manager", "dispatcher")
def export_inventory():

    connection = get_db_connection()

    try:

        records = connection.execute("""
            SELECT
                t.tank_code,
                t.tank_name,
                p.product_code,
                p.product_name,
                t.capacity,
                t.current_stock,
                ROUND(
                    t.current_stock * 100.0 / t.capacity,
                    2
                ) AS stock_percentage,
                t.location,
                t.status
            FROM tanks t
            JOIN products p ON p.id = t.product_id
            ORDER BY t.tank_code
        """).fetchall()

    finally:

        connection.close()

    output = io.StringIO()
    writer = csv.writer(output)

    writer.writerow([
        "Tank Code",
        "Tank Name",
        "Product Code",
        "Product Name",
        "Capacity (Litres)",
        "Current Stock (Litres)",
        "Stock Percentage",
        "Location",
        "Status"
    ])

    for record in records:

        writer.writerow([
            record["tank_code"],
            record["tank_name"],
            record["product_code"],
            record["product_name"],
            record["capacity"],
            record["current_stock"],
            record["stock_percentage"],
            record["location"],
            record["status"]
        ])

    response = Response(
        output.getvalue(),
        mimetype="text/csv"
    )

    response.headers["Content-Disposition"] = (
        "attachment; filename=FuelFlow360_Inventory.csv"
    )

    return response

# =====================================================
# APPLICATION START
# =====================================================

# ============================================================
# STEP 8 - DISTRIBUTION MANAGEMENT
# ============================================================

@app.route("/distributions")
@login_required
@role_required("admin", "manager", "dispatcher", "viewer")
def distributions():

    connection = get_db_connection()

    products = connection.execute("""
        SELECT id, product_code, product_name
        FROM products
        ORDER BY product_name
    """).fetchall()

    tanks = connection.execute("""
        SELECT
            tanks.id,
            tanks.tank_code,
            tanks.tank_name,
            tanks.product_id,
            tanks.current_stock,
            tanks.capacity,
            products.product_name
        FROM tanks
        JOIN products ON tanks.product_id = products.id
        WHERE tanks.status = 'Active'
        ORDER BY tanks.tank_name
    """).fetchall()

    distribution_records = connection.execute("""
        SELECT
            distributions.id,
            distributions.distribution_code,
            distributions.quantity,
            distributions.destination,
            distributions.distribution_date,
            distributions.status,
            distributions.created_at,
            products.product_name
        FROM distributions
        JOIN products
            ON distributions.product_id = products.id
        ORDER BY distributions.id DESC
    """).fetchall()

    summary = connection.execute("""
        SELECT
            COUNT(*) AS total_distributions,
            COALESCE(SUM(quantity), 0) AS total_quantity,
            SUM(CASE WHEN status = 'Pending' THEN 1 ELSE 0 END)
                AS pending_count,
            SUM(CASE WHEN status = 'Delivered' THEN 1 ELSE 0 END)
                AS delivered_count
        FROM distributions
    """).fetchone()

    connection.close()

    return render_template(
        "distributions.html",
        products=products,
        tanks=tanks,
        distribution_records=distribution_records,
        summary=summary,
        full_name=session.get("full_name"),
        role=session.get("role")
    )


# ------------------------------------------------------------
# CREATE A NEW DISTRIBUTION
# ------------------------------------------------------------

@app.route("/distributions/create", methods=["POST"])
@login_required
@role_required("admin", "manager", "dispatcher")
def create_distribution():

    tank_id = request.form.get("tank_id", type=int)
    product_id = request.form.get("product_id", type=int)
    destination = request.form.get("destination", "").strip()
    distribution_date = request.form.get("distribution_date", "").strip()

    try:
        quantity = float(request.form.get("quantity", "0"))
    except (TypeError, ValueError):
        return redirect(url_for("distributions"))

    if (
        not tank_id
        or not product_id
        or not destination
        or not distribution_date
        or quantity <= 0
        or not math.isfinite(quantity)
    ):
        return redirect(url_for("distributions"))

    connection = get_db_connection()

    try:
        connection.execute("BEGIN IMMEDIATE")

        tank = connection.execute("""
            SELECT *
            FROM tanks
            WHERE id = ?
        """, (tank_id,)).fetchone()

        if not tank:
            raise ValueError("Selected tank does not exist.")

        if tank["product_id"] != product_id:
            raise ValueError("The selected product does not match the tank.")

        if tank["status"] != "Active":
            raise ValueError("Selected tank is not active.")

        previous_stock = float(tank["current_stock"])

        if quantity > previous_stock:
            raise ValueError("Insufficient stock in selected tank.")

        new_stock = previous_stock - quantity

        distribution_code = "DST-" + uuid.uuid4().hex[:10].upper()

        cursor = connection.execute("""
            INSERT INTO distributions (
                distribution_code,
                product_id,
                quantity,
                destination,
                distribution_date,
                status
            )
            VALUES (?, ?, ?, ?, ?, 'Pending')
        """, (
            distribution_code,
            product_id,
            quantity,
            destination,
            distribution_date
        ))

        connection.execute("""
            UPDATE tanks
            SET current_stock = ?
            WHERE id = ?
        """, (new_stock, tank_id))

        transaction_code = "INV-" + uuid.uuid4().hex[:10].upper()

        connection.execute("""
            INSERT INTO inventory_transactions (
                transaction_code,
                tank_id,
                product_id,
                transaction_type,
                quantity,
                previous_stock,
                new_stock,
                reference_number,
                notes,
                username
            )
            VALUES (?, ?, ?, 'STOCK_OUT', ?, ?, ?, ?, ?, ?)
        """, (
            transaction_code,
            tank_id,
            product_id,
            quantity,
            previous_stock,
            new_stock,
            distribution_code,
            "Fuel distributed to " + destination,
            session.get("username", "Unknown")
        ))

        connection.commit()

    except (ValueError, sqlite3.Error) as error:
        connection.rollback()
        print("Distribution error:", error)

    finally:
        connection.close()

    return redirect(url_for("distributions"))


# ------------------------------------------------------------
# UPDATE DISTRIBUTION DELIVERY STATUS
# ------------------------------------------------------------

@app.route("/distributions/update-status", methods=["POST"])
@login_required
@role_required("admin", "manager", "dispatcher")
def update_distribution_status():

    distribution_id = request.form.get("distribution_id", type=int)
    new_status = request.form.get("status", "").strip()

    allowed_statuses = ["Pending", "Dispatched", "Delivered"]

    if not distribution_id or new_status not in allowed_statuses:
        return redirect(url_for("distributions"))

    connection = get_db_connection()

    connection.execute("""
        UPDATE distributions
        SET status = ?
        WHERE id = ?
    """, (new_status, distribution_id))

    connection.commit()
    connection.close()

    return redirect(url_for("distributions"))
    
# ============================================================
# STEP 9 - REPORTS MANAGEMENT
# ============================================================

@app.route("/reports")
@login_required
@role_required("admin", "manager", "dispatcher", "viewer")
def reports():

    start_date = request.args.get("start_date", "").strip()
    end_date = request.args.get("end_date", "").strip()

    # Validate date format
    import re

    date_pattern = r"^\d{4}-\d{2}-\d{2}$"

    if start_date and not re.match(date_pattern, start_date):
        start_date = ""

    if end_date and not re.match(date_pattern, end_date):
        end_date = ""

    connection = get_db_connection()

    try:
        # ----------------------------------------------------
        # INVENTORY REPORT
        # ----------------------------------------------------

        inventory_records = connection.execute("""
            SELECT
                t.tank_code,
                t.tank_name,
                p.product_code,
                p.product_name,
                t.capacity,
                t.current_stock,
                ROUND(
                    t.current_stock * 100.0 /
                    NULLIF(t.capacity, 0), 2
                ) AS stock_percentage,
                t.location,
                t.status
            FROM tanks t
            JOIN products p ON p.id = t.product_id
            ORDER BY t.tank_code
        """).fetchall()

        # ----------------------------------------------------
        # DISTRIBUTION REPORT
        # ----------------------------------------------------

        distribution_conditions = []
        distribution_params = []

        if start_date:
            distribution_conditions.append(
                "DATE(d.distribution_date) >= DATE(?)"
            )
            distribution_params.append(start_date)

        if end_date:
            distribution_conditions.append(
                "DATE(d.distribution_date) <= DATE(?)"
            )
            distribution_params.append(end_date)

        distribution_where = ""

        if distribution_conditions:
            distribution_where = (
                "WHERE " + " AND ".join(distribution_conditions)
            )

        distribution_records = connection.execute(f"""
            SELECT
                d.distribution_code,
                p.product_code,
                p.product_name,
                d.quantity,
                d.destination,
                d.distribution_date,
                d.status
            FROM distributions d
            JOIN products p ON p.id = d.product_id
            {distribution_where}
            ORDER BY d.id DESC
        """, distribution_params).fetchall()

        # ----------------------------------------------------
        # STOCK TRANSACTION REPORT
        # ----------------------------------------------------

        transaction_conditions = []
        transaction_params = []

        if start_date:
            transaction_conditions.append(
                "DATE(i.created_at) >= DATE(?)"
            )
            transaction_params.append(start_date)

        if end_date:
            transaction_conditions.append(
                "DATE(i.created_at) <= DATE(?)"
            )
            transaction_params.append(end_date)

        transaction_where = ""

        if transaction_conditions:
            transaction_where = (
                "WHERE " + " AND ".join(transaction_conditions)
            )

        transaction_records = connection.execute(f"""
            SELECT
                i.transaction_code,
                t.tank_code,
                t.tank_name,
                p.product_name,
                i.transaction_type,
                i.quantity,
                i.previous_stock,
                i.new_stock,
                i.reference_number,
                i.username,
                i.created_at
            FROM inventory_transactions i
            JOIN tanks t ON t.id = i.tank_id
            JOIN products p ON p.id = i.product_id
            {transaction_where}
            ORDER BY i.id DESC
        """, transaction_params).fetchall()

        # ----------------------------------------------------
        # SUMMARY
        # ----------------------------------------------------

        total_stock = connection.execute("""
            SELECT COALESCE(SUM(current_stock), 0)
            FROM tanks
        """).fetchone()[0]

        total_capacity = connection.execute("""
            SELECT COALESCE(SUM(capacity), 0)
            FROM tanks
        """).fetchone()[0]

        total_distributed = connection.execute(f"""
            SELECT COALESCE(SUM(d.quantity), 0)
            FROM distributions d
            {distribution_where}
        """, distribution_params).fetchone()[0]

        total_stock_in = connection.execute(f"""
            SELECT COALESCE(SUM(i.quantity), 0)
            FROM inventory_transactions i
            WHERE i.transaction_type = 'STOCK_IN'
            {"AND " + " AND ".join([
                condition.replace("DATE(i.created_at) ", "DATE(i.created_at) ")
                for condition in transaction_conditions
            ]) if transaction_conditions else ""}
        """, transaction_params).fetchone()[0]

        total_stock_out = connection.execute(f"""
            SELECT COALESCE(SUM(i.quantity), 0)
            FROM inventory_transactions i
            WHERE i.transaction_type = 'STOCK_OUT'
            {"AND " + " AND ".join(transaction_conditions) if transaction_conditions else ""}
        """, transaction_params).fetchone()[0]

    finally:
        connection.close()

    return render_template(
        "reports.html",
        inventory_records=inventory_records,
        distribution_records=distribution_records,
        transaction_records=transaction_records,
        total_stock=total_stock,
        total_capacity=total_capacity,
        total_distributed=total_distributed,
        total_stock_in=total_stock_in,
        total_stock_out=total_stock_out,
        start_date=start_date,
        end_date=end_date,
        full_name=session.get("full_name"),
        role=session.get("role")
    )


# ============================================================
# REPORT CSV DOWNLOAD
# ============================================================

@app.route("/reports/export")
@login_required
@role_required("admin", "manager", "dispatcher", "viewer")
def export_reports():

    report_type = request.args.get("type", "").strip()
    start_date = request.args.get("start_date", "").strip()
    end_date = request.args.get("end_date", "").strip()

    import re

    date_pattern = r"^\d{4}-\d{2}-\d{2}$"

    if start_date and not re.match(date_pattern, start_date):
        start_date = ""

    if end_date and not re.match(date_pattern, end_date):
        end_date = ""

    connection = get_db_connection()

    try:
        output = io.StringIO()
        writer = csv.writer(output)

        if report_type == "inventory":

            records = connection.execute("""
                SELECT
                    t.tank_code,
                    t.tank_name,
                    p.product_code,
                    p.product_name,
                    t.capacity,
                    t.current_stock,
                    ROUND(
                        t.current_stock * 100.0 /
                        NULLIF(t.capacity, 0), 2
                    ),
                    t.location,
                    t.status
                FROM tanks t
                JOIN products p ON p.id = t.product_id
                ORDER BY t.tank_code
            """).fetchall()

            writer.writerow([
                "Tank Code", "Tank Name", "Product Code",
                "Product Name", "Capacity", "Current Stock",
                "Stock Percentage", "Location", "Status"
            ])

            for row in records:
                writer.writerow(list(row))

            filename = "FuelFlow360_Inventory_Report.csv"

        elif report_type == "distributions":

            conditions = []
            params = []

            if start_date:
                conditions.append(
                    "DATE(d.distribution_date) >= DATE(?)"
                )
                params.append(start_date)

            if end_date:
                conditions.append(
                    "DATE(d.distribution_date) <= DATE(?)"
                )
                params.append(end_date)

            where_clause = (
                "WHERE " + " AND ".join(conditions)
                if conditions else ""
            )

            records = connection.execute(f"""
                SELECT
                    d.distribution_code,
                    p.product_name,
                    d.quantity,
                    d.destination,
                    d.distribution_date,
                    d.status
                FROM distributions d
                JOIN products p ON p.id = d.product_id
                {where_clause}
                ORDER BY d.id DESC
            """, params).fetchall()

            writer.writerow([
                "Distribution Code", "Product",
                "Quantity", "Destination",
                "Distribution Date", "Status"
            ])

            for row in records:
                writer.writerow(list(row))

            filename = "FuelFlow360_Distribution_Report.csv"

        elif report_type == "transactions":

            conditions = []
            params = []

            if start_date:
                conditions.append(
                    "DATE(i.created_at) >= DATE(?)"
                )
                params.append(start_date)

            if end_date:
                conditions.append(
                    "DATE(i.created_at) <= DATE(?)"
                )
                params.append(end_date)

            where_clause = (
                "WHERE " + " AND ".join(conditions)
                if conditions else ""
            )

            records = connection.execute(f"""
                SELECT
                    i.transaction_code,
                    t.tank_code,
                    p.product_name,
                    i.transaction_type,
                    i.quantity,
                    i.previous_stock,
                    i.new_stock,
                    i.reference_number,
                    i.username,
                    i.created_at
                FROM inventory_transactions i
                JOIN tanks t ON t.id = i.tank_id
                JOIN products p ON p.id = i.product_id
                {where_clause}
                ORDER BY i.id DESC
            """, params).fetchall()

            writer.writerow([
                "Transaction Code", "Tank Code", "Product",
                "Transaction Type", "Quantity",
                "Previous Stock", "New Stock",
                "Reference", "Username", "Date"
            ])

            for row in records:
                writer.writerow(list(row))

            filename = "FuelFlow360_Stock_Transactions.csv"

        else:
            return "Invalid report type", 400

    finally:
        connection.close()

    response = Response(
        output.getvalue(),
        mimetype="text/csv"
    )

    response.headers["Content-Disposition"] = (
        f"attachment; filename={filename}"
    )

    return response

if __name__ == "__main__":

    initialize_database()

    print("\n====================================")
    print("             FUELFLOW360")
    print("====================================")
    print("Login     : http://127.0.0.1:5000/login")
    print("Dashboard : http://127.0.0.1:5000/dashboard")
    print("Products  : http://127.0.0.1:5000/products")
    print("Imports   : http://127.0.0.1:5000/imports")
    print("Health    : http://127.0.0.1:5000/health")
    print("====================================\n")

    app.run(
        host="127.0.0.1",
        port=5000,
        debug=True
    )
