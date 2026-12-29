SELECT
    t.name AS technician_name,
    fs.visit_date,
    fs.time_slot,
    fs.status AS schedule_status,
    v.visit_id,
    c.name AS customer_name,
    c.do_not_call
FROM final_schedule fs
JOIN technicians t ON t.technician_id = fs.technician_id
JOIN visits v ON v.visit_id = fs.visit_id
JOIN customers c ON c.customer_id = fs.customer_id
WHERE fs.visit_date = CURRENT_DATE + INTERVAL '1 day'
ORDER BY t.technician_id, fs.time_slot;