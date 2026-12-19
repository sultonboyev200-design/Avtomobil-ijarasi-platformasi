from __future__ import annotations

from datetime import date, datetime
import sqlite3

DB_PATH = "rental_platform.db"


def parse_iso_date(value: str) -> date:
    return datetime.strptime(value.strip(), "%Y-%m-%d").date()


def get_conn() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    return conn


def init_db() -> None:
    with get_conn() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS vehicles (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                plate_number TEXT NOT NULL UNIQUE,
                model TEXT NOT NULL,
                daily_rate REAL NOT NULL CHECK(daily_rate > 0),
                deposit REAL NOT NULL DEFAULT 0 CHECK(deposit >= 0),
                is_active INTEGER NOT NULL DEFAULT 1
            );

            CREATE TABLE IF NOT EXISTS customers (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                full_name TEXT NOT NULL,
                phone TEXT NOT NULL,
                driver_license TEXT NOT NULL UNIQUE
            );

            CREATE TABLE IF NOT EXISTS rentals (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                vehicle_id INTEGER NOT NULL REFERENCES vehicles(id),
                customer_id INTEGER NOT NULL REFERENCES customers(id),
                start_date TEXT NOT NULL,
                end_date TEXT NOT NULL,
                total_amount REAL NOT NULL CHECK(total_amount >= 0),
                status TEXT NOT NULL DEFAULT 'booked'
                    CHECK(status IN ('booked', 'active', 'completed', 'cancelled')),
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            );
            """
        )
        conn.commit()


def add_vehicle(plate_number: str, model: str, daily_rate: float, deposit: float = 0.0) -> int:
    with get_conn() as conn:
        cur = conn.execute(
            """
            INSERT INTO vehicles (plate_number, model, daily_rate, deposit)
            VALUES (?, ?, ?, ?)
            """,
            (plate_number.upper().strip(), model.strip(), daily_rate, deposit),
        )
        conn.commit()
        return int(cur.lastrowid)


def add_customer(full_name: str, phone: str, driver_license: str) -> int:
    with get_conn() as conn:
        cur = conn.execute(
            """
            INSERT INTO customers (full_name, phone, driver_license)
            VALUES (?, ?, ?)
            """,
            (full_name.strip(), phone.strip(), driver_license.upper().strip()),
        )
        conn.commit()
        return int(cur.lastrowid)


def is_vehicle_available(vehicle_id: int, start: date, end: date) -> bool:
    if end < start:
        raise ValueError("Tugash sanasi boshlanish sanasidan oldin bo‘lishi mumkin emas.")
    with get_conn() as conn:
        row = conn.execute(
            """
            SELECT 1
            FROM rentals
            WHERE vehicle_id = ?
              AND status IN ('booked', 'active')
              AND NOT (date(?) < date(start_date) OR date(?) > date(end_date))
            LIMIT 1
            """,
            (vehicle_id, end.isoformat(), start.isoformat()),
        ).fetchone()
        return row is None


def create_rental(vehicle_id: int, customer_id: int, start_str: str, end_str: str) -> tuple[int, float]:
    start = parse_iso_date(start_str)
    end = parse_iso_date(end_str)
    days = (end - start).days + 1
    if days <= 0:
        raise ValueError("Ijara muddati kamida 1 kun bo‘lishi kerak.")

    with get_conn() as conn:
        conn.execute("BEGIN IMMEDIATE;")
        vehicle = conn.execute(
            "SELECT daily_rate, is_active FROM vehicles WHERE id = ?",
            (vehicle_id,),
        ).fetchone()
        if not vehicle or not vehicle["is_active"]:
            conn.rollback()
            raise ValueError("Avtomobil topilmadi yoki faol emas.")

        conflict = conn.execute(
            """
            SELECT 1
            FROM rentals
            WHERE vehicle_id = ?
              AND status IN ('booked', 'active')
              AND NOT (date(?) < date(start_date) OR date(?) > date(end_date))
            LIMIT 1
            """,
            (vehicle_id, end.isoformat(), start.isoformat()),
        ).fetchone()
        if conflict:
            conn.rollback()
            raise RuntimeError("Tanlangan sanalarda avtomobil allaqachon band.")

        total_amount = round(days * float(vehicle["daily_rate"]), 2)
        cur = conn.execute(
            """
            INSERT INTO rentals (vehicle_id, customer_id, start_date, end_date, total_amount, status)
            VALUES (?, ?, ?, ?, ?, 'booked')
            """,
            (vehicle_id, customer_id, start.isoformat(), end.isoformat(), total_amount),
        )
        conn.commit()
        return int(cur.lastrowid), total_amount


def complete_rental(rental_id: int, late_days: int = 0, penalty_per_day: float = 150_000.0) -> float:
    if late_days < 0:
        raise ValueError("Kechikish kunlari manfiy bo‘lmaydi.")
    with get_conn() as conn:
        row = conn.execute(
            "SELECT total_amount, status FROM rentals WHERE id = ?",
            (rental_id,),
        ).fetchone()
        if not row:
            raise ValueError("Ijara shartnomasi topilmadi.")
        if row["status"] == "completed":
            return float(row["total_amount"])

        final_amount = round(float(row["total_amount"]) + late_days * penalty_per_day, 2)
        conn.execute(
            "UPDATE rentals SET total_amount = ?, status = 'completed' WHERE id = ?",
            (final_amount, rental_id),
        )
        conn.commit()
        return final_amount


def list_available_vehicles(start_str: str, end_str: str) -> list[sqlite3.Row]:
    start = parse_iso_date(start_str)
    end = parse_iso_date(end_str)
    with get_conn() as conn:
        return conn.execute(
            """
            SELECT v.id, v.plate_number, v.model, v.daily_rate, v.deposit
            FROM vehicles v
            WHERE v.is_active = 1
              AND NOT EXISTS (
                  SELECT 1
                  FROM rentals r
                  WHERE r.vehicle_id = v.id
                    AND r.status IN ('booked', 'active')
                    AND NOT (date(?) < date(r.start_date) OR date(?) > date(r.end_date))
              )
            ORDER BY v.daily_rate ASC
            """,
            (end.isoformat(), start.isoformat()),
        ).fetchall()


def demo() -> None:
    init_db()
    try:
        v_id = add_vehicle("01A777AA", "Chevrolet Cobalt", 350_000, 1_000_000)
    except sqlite3.IntegrityError:
        with get_conn() as conn:
            v_id = conn.execute("SELECT id FROM vehicles WHERE plate_number = '01A777AA'").fetchone()["id"]

    try:
        c_id = add_customer("Azizbek Karimov", "+998901234567", "AA1234567")
    except sqlite3.IntegrityError:
        with get_conn() as conn:
            c_id = conn.execute("SELECT id FROM customers WHERE driver_license = 'AA1234567'").fetchone()["id"]

    free = list_available_vehicles("2026-12-22", "2026-12-25")
    print("Bo‘sh mashinalar:", [dict(r) for r in free])

    try:
        rental_id, total = create_rental(v_id, c_id, "2026-12-22", "2026-12-25")
        print(f"Bron yaratildi: ID={rental_id}, Summa={total:,.0f}")
        final_total = complete_rental(rental_id, late_days=1)
        print(f"Yakuniy hisob (1 kun kechikish bilan): {final_total:,.0f}")
    except RuntimeError as exc:
        print("Bandlik xatosi:", exc)


if __name__ == "__main__":
    demo()
