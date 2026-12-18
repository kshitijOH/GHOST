SELECT
    CASE
        WHEN op = '' THEN 'unreported'
        WHEN match(op, '(?i)^(storage[.:/])?object[.:/][a-z_]{2,48}$') THEN op
        WHEN match(op, '(?i)^(get|download|head)[a-z_]{0,40}$') THEN op
        ELSE 'unrecognized format'
    END AS operation_label,
    CASE
        WHEN op IN ('storage.object.get_authenticated', 'object.get_authenticated')
            THEN 'matches tested operation'
        WHEN op = '' THEN 'unknown'
        ELSE 'different label'
    END AS policy_comparison,
    CASE
        WHEN length(path_owner) != 36 OR actor = '' THEN 'unknown'
        WHEN lower(actor) = path_owner THEN 'match'
        WHEN length(actor) = 36 THEN 'different'
        ELSE 'unrecognized format'
    END AS owner_vs_verified_key,
    count() AS requests
FROM (
    SELECT arrayElement(log_attributes, 'operation') AS op,
           arrayElement(log_attributes, 'owner') AS actor,
           extract(lower(event_message), '([0-9a-f-]{36})/__FIXTURE__/') AS path_owner
    FROM logs
    WHERE source = 'storage_logs'
      AND event_message LIKE '%__FIXTURE__%'
      AND arrayElement(log_attributes, 'req.method') = 'GET'
      AND arrayElement(log_attributes, 'res.statusCode') = '400'
)
GROUP BY operation_label, policy_comparison, owner_vs_verified_key;
