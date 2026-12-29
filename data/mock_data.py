import os
from datetime import date, timedelta
import psycopg2
from dotenv import load_dotenv

load_dotenv()

TECHNICIANS = [
    ("Rohan Verma", "HVAC & Refrigerators", True),
    ("Meera Nair", "Washers & Dryers", True),
    ("Kabir Sharma", "Dishwashers & Ovens", True),
]

# 10 customers for tomorrow's visits (customer #10 is DNC for edge-case testing)
CUSTOMERS = [
    ("Ananya Gupta", "+91-9810010001", False),
    ("Vikram Mehta", "+91-9810010002", False),
    ("Priya Iyer", "+91-9810010003", False),
    ("Siddharth Rao", "+91-9810010004", False),
    ("Neha Kapoor", "+91-9810010005", False),
    ("Arjun Malhotra", "+91-9810010006", False),
    ("Pooja Kulkarni", "+91-9810010007", False),
    ("Devansh Joshi", "+91-9810010008", False),
    ("Kavita Bansal", "+91-9810010009", False),
    ("Raghav Menon", "+91-9810010010", True),
]

# (customer_idx, tech_idx, time_slot, appliance, status, in_final_schedule)
VISITS = [
    (0, 0, "09:00-10:30", "Split AC", "pending_confirmation", True),
    (1, 0, "11:00-12:30", "Refrigerator", "pending_confirmation", True),
    (2, 0, "14:00-15:30", "Window AC", "pending_confirmation", True),
    (3, 0, "16:00-17:30", "Deep Freezer", "pending_confirmation", False),
    (4, 1, "09:00-10:30", "Front-Load Washer", "pending_confirmation", True),
    (5, 1, "11:00-12:30", "Heat-Pump Dryer", "pending_confirmation", True),
    (6, 1, "14:00-15:30", "Top-Load Washer", "pending_confirmation", False),
    (7, 2, "09:00-10:30", "Dishwasher", "pending_confirmation", True),
    (8, 2, "11:30-13:00", "Built-in Oven", "pending_confirmation", True),
    (9, 2, "15:00-16:30", "Microwave Oven", "do_not_call_skip", False),
]

# 4 waitlisted customers: (name, phone, preferred_slot, appliance, status)
WAITLIST = [
    ("Tara Sengupta", "+91-9810020001", "14:00-15:30", "Front-Load Washer", "waiting"),
    ("Nikhil Chawla", "+91-9810020002", "16:00-17:30", "Split AC", "waiting"),
    ("Divya Hegde", "+91-9810020003", "11:00-12:30", "Dishwasher", "waiting"),
    ("Harsh Vardhan", "+91-9810020004", "09:00-10:30", "Refrigerator", "waiting"),
]


def seed():
    tomorrow = date.today() + timedelta(days=1)
    conn = psycopg2.connect(os.environ["POSTGRES_URL"])
    try:
        with conn:
            with conn.cursor() as cur:
                # Technicians
                cur.execute("SELECT COUNT(*) FROM technicians;")
                if cur.fetchone()[0] == 0:
                    cur.executemany(
                        "INSERT INTO technicians (name, specialty, active) VALUES (%s, %s, %s);",
                        TECHNICIANS,
                    )
                cur.execute("SELECT technician_id FROM technicians ORDER BY technician_id;")
                tech_ids = [r[0] for r in cur.fetchall()]

                # Customers
                cur.execute("SELECT COUNT(*) FROM customers;")
                if cur.fetchone()[0] == 0:
                    cur.executemany(
                        "INSERT INTO customers (name, phone, do_not_call) VALUES (%s, %s, %s);",
                        CUSTOMERS,
                    )
                cur.execute("SELECT customer_id FROM customers ORDER BY customer_id;")
                cust_ids = [r[0] for r in cur.fetchall()]

                # Visits for tomorrow
                cur.execute("SELECT COUNT(*) FROM visits WHERE visit_date = %s;", (tomorrow,))
                if cur.fetchone()[0] == 0:
                    for c_idx, t_idx, slot, appliance, status, add_to_schedule in VISITS:
                        cust_id = cust_ids[c_idx]
                        tech_id = tech_ids[t_idx]
                        cur.execute(
                            """
                            INSERT INTO visits
                                (customer_id, technician_id, visit_date, time_slot, appliance, status)
                            VALUES (%s, %s, %s, %s, %s, %s)
                            RETURNING visit_id;
                            """,
                            (cust_id, tech_id, tomorrow, slot, appliance, status),
                        )
                        visit_id = cur.fetchone()[0]
                        if add_to_schedule:
                            cur.execute(
                                """
                                INSERT INTO final_schedule
                                    (visit_id, technician_id, customer_id, visit_date, time_slot, status)
                                VALUES (%s, %s, %s, %s, %s, 'tentative')
                                ON CONFLICT DO NOTHING;
                                """,
                                (visit_id, tech_id, cust_id, tomorrow, slot),
                            )

                # Waitlist
                cur.execute("SELECT COUNT(*) FROM waitlist WHERE visit_date = %s;", (tomorrow,))
                if cur.fetchone()[0] == 0:
                    # Reuse first 4 customer_ids or insert distinct waitlist customers if needed
                    for i, (_, phone, slot, appliance, status) in enumerate(WAITLIST):
                        cur.execute(
                            "SELECT customer_id FROM customers WHERE phone = %s;",
                            (phone,),
                        )
                        row = cur.fetchone()
                        if row is None:
                            cur.execute(
                                """
                                INSERT INTO customers (name, phone, do_not_call)
                                VALUES (%s, %s, FALSE)
                                RETURNING customer_id;
                                """,
                                (WAITLIST[i][0], phone),
                            )
                            w_cust_id = cur.fetchone()[0]
                        else:
                            w_cust_id = row[0]

                        cur.execute(
                            """
                            INSERT INTO waitlist
                                (customer_id, visit_date, preferred_slot, appliance, status)
                            VALUES (%s, %s, %s, %s, %s);
                            """,
                            (w_cust_id, tomorrow, slot, appliance, status),
                        )

                cur.execute("SELECT COUNT(*) FROM technicians;")
                t_cnt = cur.fetchone()[0]
                cur.execute("SELECT COUNT(*) FROM visits WHERE visit_date = %s;", (tomorrow,))
                v_cnt = cur.fetchone()[0]
                cur.execute("SELECT COUNT(*) FROM waitlist WHERE visit_date = %s;", (tomorrow,))
                w_cnt = cur.fetchone()[0]
                cur.execute("SELECT COUNT(*) FROM final_schedule WHERE visit_date = %s;", (tomorrow,))
                s_cnt = cur.fetchone()[0]
                print(
                    f"SEEDED ({tomorrow}): technicians={t_cnt}, visits={v_cnt}, "
                    f"waitlist={w_cnt}, final_schedule={s_cnt}"
                )
    finally:
        conn.close()


if __name__ == "__main__":
    seed()