
import sqlite3
from pathlib import Path

import pandas as pd

from database import get_db_connection


# ==========================================
# FUELFLOW360 - IMPORT VALIDATION ENGINE
# ==========================================

REQUIRED_COLUMNS = [
    "shipment_id",
    "product_code",
    "tank_code",
    "quantity",
    "origin",
    "import_date",
    "document_number",
    "density",
    "sulfur_content",
    "flash_point"
]


def clean_value(value):
    """Convert spreadsheet values into clean text."""

    if pd.isna(value):
        return ""

    return str(value).strip()


def read_import_file(file_path):
    """Read CSV or Excel files."""

    path = Path(file_path)

    if not path.exists():
        raise FileNotFoundError("The selected import file does not exist.")

    extension = path.suffix.lower()

    if extension == ".csv":
        dataframe = pd.read_csv(path)

    elif extension in [".xlsx", ".xls"]:
        dataframe = pd.read_excel(path)

    else:
        raise ValueError(
            "Unsupported file format. Upload CSV or Excel."
        )

    # Normalize column names.
    dataframe.columns = [
        str(column).strip().lower()
        for column in dataframe.columns
    ]

    return dataframe


def get_reference_data():
    """Load existing products, tanks and shipment IDs."""

    connection = get_db_connection()

    try:

        products = connection.execute("""
            SELECT id, product_code, product_name
            FROM products
        """).fetchall()

        tanks = connection.execute("""
            SELECT id, tank_code, product_id, tank_name
            FROM tanks
        """).fetchall()

        shipments = connection.execute("""
            SELECT shipment_id
            FROM imports
        """).fetchall()

        product_lookup = {
            row["product_code"]: dict(row)
            for row in products
        }

        tank_lookup = {
            row["tank_code"]: dict(row)
            for row in tanks
        }

        existing_shipments = {
            row["shipment_id"]
            for row in shipments
        }

        return (
            product_lookup,
            tank_lookup,
            existing_shipments
        )

    finally:
        connection.close()


def validate_import_file(file_path):
    """
    Validate an uploaded petroleum import file.

    This function only previews and validates.
    It does not save import records.
    """

    dataframe = read_import_file(file_path)

    missing_columns = [
        column
        for column in REQUIRED_COLUMNS
        if column not in dataframe.columns
    ]

    if missing_columns:
        return {
            "success": False,
            "message": "Required columns are missing.",
            "missing_columns": missing_columns,
            "total_rows": len(dataframe),
            "valid_count": 0,
            "invalid_count": len(dataframe),
            "valid_records": [],
            "invalid_records": []
        }

    (
        products,
        tanks,
        existing_shipments
    ) = get_reference_data()

    valid_records = []
    invalid_records = []

    seen_shipments = set()

    for index, row in dataframe.iterrows():

        row_number = index + 2
        errors = []

        shipment_id = clean_value(row["shipment_id"])
        product_code = clean_value(row["product_code"])
        tank_code = clean_value(row["tank_code"])
        origin = clean_value(row["origin"])
        document_number = clean_value(row["document_number"])

        # ----------------------------------
        # REQUIRED FIELD CHECKS
        # ----------------------------------

        required_values = {
            "shipment_id": shipment_id,
            "product_code": product_code,
            "tank_code": tank_code,
            "origin": origin,
            "import_date": clean_value(row["import_date"]),
            "document_number": document_number
        }

        for field, value in required_values.items():

            if not value:
                errors.append(
                    f"{field} is required."
                )

        # ----------------------------------
        # DUPLICATE SHIPMENT CHECK
        # ----------------------------------

        if shipment_id:

            if shipment_id in existing_shipments:
                errors.append(
                    "Shipment ID already exists in database."
                )

            if shipment_id in seen_shipments:
                errors.append(
                    "Duplicate shipment ID in uploaded file."
                )

            seen_shipments.add(shipment_id)

        # ----------------------------------
        # PRODUCT CHECK
        # ----------------------------------

        product = products.get(product_code)

        if product_code and product is None:
            errors.append(
                "Unknown product code."
            )

        # ----------------------------------
        # TANK CHECK
        # ----------------------------------

        tank = tanks.get(tank_code)

        if tank_code and tank is None:
            errors.append(
                "Unknown tank code."
            )

        if product and tank:

            if product["id"] != tank["product_id"]:
                errors.append(
                    "Selected tank is not assigned to this product."
                )

        # ----------------------------------
        # QUANTITY CHECK
        # ----------------------------------

        try:

            quantity = float(row["quantity"])

            if quantity <= 0:
                errors.append(
                    "Quantity must be greater than zero."
                )

        except (ValueError, TypeError):
            quantity = None

            errors.append(
                "Quantity must be a valid number."
            )

        # ----------------------------------
        # QUALITY MEASUREMENTS
        # ----------------------------------

        quality_values = {}

        for field in [
            "density",
            "sulfur_content",
            "flash_point"
        ]:

            try:

                value = float(row[field])

                if not pd.notna(value):
                    raise ValueError

                quality_values[field] = value

            except (ValueError, TypeError):

                quality_values[field] = None

                errors.append(
                    f"{field} must be a valid number."
                )

        if quality_values["density"] is not None:

            if quality_values["density"] <= 0:
                errors.append(
                    "Density must be greater than zero."
                )

        if quality_values["sulfur_content"] is not None:

            if quality_values["sulfur_content"] < 0:
                errors.append(
                    "Sulfur content cannot be negative."
                )

        # Flash point may be negative, so we only
        # require a valid numeric measurement.

        # ----------------------------------
        # DATE CHECK
        # ----------------------------------

        import_date = None

        try:

            import_date = pd.to_datetime(
                row["import_date"],
                errors="raise"
            ).strftime("%Y-%m-%d")

        except (ValueError, TypeError):

            errors.append(
                "Import date is invalid."
            )

        # ----------------------------------
        # PREPARE RECORD
        # ----------------------------------

        record = {
            "row_number": row_number,
            "shipment_id": shipment_id,
            "product_code": product_code,
            "product_name": (
                product["product_name"]
                if product else ""
            ),
            "tank_code": tank_code,
            "quantity": quantity,
            "origin": origin,
            "import_date": import_date,
            "document_number": document_number,
            "density": quality_values["density"],
            "sulfur_content": quality_values["sulfur_content"],
            "flash_point": quality_values["flash_point"]
        }

        if errors:

            invalid_records.append({
                "record": record,
                "errors": errors
            })

        else:

            valid_records.append(record)

    return {
        "success": True,
        "message": "Import file validation completed.",
        "total_rows": len(dataframe),
        "valid_count": len(valid_records),
        "invalid_count": len(invalid_records),
        "valid_records": valid_records,
        "invalid_records": invalid_records
    }
