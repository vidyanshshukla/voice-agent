CREATE TABLE technicians (
    technician_id SERIAL PRIMARY KEY,
    name VARCHAR(100) NOT NULL,
    specialty VARCHAR(100) NOT NULL,
    active BOOLEAN NOT NULL DEFAULT TRUE
);

CREATE TABLE customers (
    customer_id SERIAL PRIMARY KEY,
    name VARCHAR(100) NOT NULL,
    phone VARCHAR(20) NOT NULL,
    do_not_call BOOLEAN NOT NULL DEFAULT FALSE
);

CREATE TABLE visits (
    visit_id SERIAL PRIMARY KEY,
    customer_id INT NOT NULL REFERENCES customers(customer_id),
    technician_id INT REFERENCES technicians(technician_id),
    visit_date DATE NOT NULL,
    time_slot VARCHAR(32) NOT NULL,
    appliance VARCHAR(100) NOT NULL,
    status VARCHAR(32) NOT NULL DEFAULT 'pending_confirmation'
);

CREATE TABLE waitlist (
    waitlist_id SERIAL PRIMARY KEY,
    customer_id INT NOT NULL REFERENCES customers(customer_id),
    visit_date DATE NOT NULL,
    preferred_slot VARCHAR(32),
    appliance VARCHAR(100) NOT NULL,
    status VARCHAR(32) NOT NULL DEFAULT 'waiting'
);

CREATE TABLE call_responses (
    response_id SERIAL PRIMARY KEY,
    visit_id INT REFERENCES visits(visit_id),
    customer_id INT NOT NULL REFERENCES customers(customer_id),
    attempt_no INT NOT NULL DEFAULT 1,
    answered BOOLEAN NOT NULL,
    dtmf_key VARCHAR(8),
    outcome VARCHAR(40) NOT NULL,
    created_at TIMESTAMP NOT NULL DEFAULT NOW()
);

CREATE TABLE final_schedule (
    schedule_id SERIAL PRIMARY KEY,
    visit_id INT NOT NULL UNIQUE REFERENCES visits(visit_id),
    technician_id INT NOT NULL REFERENCES technicians(technician_id),
    customer_id INT NOT NULL REFERENCES customers(customer_id),
    visit_date DATE NOT NULL,
    time_slot VARCHAR(32) NOT NULL,
    status VARCHAR(32) NOT NULL DEFAULT 'confirmed',
    CONSTRAINT uq_tech_slot UNIQUE (technician_id, visit_date, time_slot)
);

ALTER TABLE visits
    ADD COLUMN IF NOT EXISTS appliance_problem VARCHAR(120),
    ADD COLUMN IF NOT EXISTS address_landmark VARCHAR(255);

CREATE TABLE IF NOT EXISTS scheduling_events (
    call_id TEXT PRIMARY KEY,
    visit_id INT NOT NULL REFERENCES visits(visit_id),
    outcome VARCHAR(40) NOT NULL,
    applied_status VARCHAR(40) NOT NULL,
    created_at TIMESTAMP NOT NULL DEFAULT NOW()
);