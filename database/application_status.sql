-- Compose this SELECT after WITH effective AS (<facts_as_of.sql query>).
-- Run the inner query in strict mode and bind :effective_at_utc to the status instant.
-- Canonical timestamp fields are strings in normalized_json and written after date/zone validation.
-- Stable field codes and scope main keep the original option and fee deadlines separate.
SELECT p.notification_id, p.post_id,
       CASE
           -- A notice-wide cancellation always wins over a post-specific status.
           WHEN json_extract(notice_state.value_json, '$') = 'cancelled'
             OR json_extract(post_state.value_json, '$') = 'cancelled' THEN 'cancelled'
           WHEN notice_state.value_json IS NULL
             OR json_extract(notice_state.value_json, '$') <> 'active'
             OR post_state.value_json IS NULL
             OR json_extract(post_state.value_json, '$') <> 'active' THEN 'unknown'
           WHEN json_type(closes.value_json) <> 'text' OR closes.value_json IS NULL
             THEN 'unknown'
           WHEN json_type(opens.value_json) = 'text'
             AND json_extract(opens.value_json, '$') >= json_extract(closes.value_json, '$')
             THEN 'unknown'
           WHEN :effective_at_utc >= json_extract(closes.value_json, '$') THEN 'closed'
           WHEN opens.value_json IS NULL THEN
             CASE WHEN json_type(confirmed_open.value_json) = 'text'
                        AND :effective_at_utc >= json_extract(confirmed_open.value_json, '$')
                  THEN 'open' ELSE 'unknown' END
           WHEN json_type(opens.value_json) <> 'text' THEN 'unknown'
           WHEN :effective_at_utc < json_extract(opens.value_json, '$') THEN 'upcoming'
           ELSE 'open'
       END AS application_status
FROM advertised_posts AS p
LEFT JOIN effective AS notice_state
  ON notice_state.notification_id = p.notification_id AND notice_state.subject_post_id IS NULL
 AND notice_state.field_code = 'recruitment_state' AND notice_state.scope_key = 'main'
LEFT JOIN effective AS post_state ON post_state.subject_post_id = p.post_id
 AND post_state.field_code = 'recruitment_state' AND post_state.scope_key = 'main'
LEFT JOIN effective AS opens ON opens.subject_post_id = p.post_id
 AND opens.field_code = 'application_opens_utc' AND opens.scope_key = 'main'
-- A reviewed observation establishes a lower bound without inventing an opening hour.
LEFT JOIN effective AS confirmed_open ON confirmed_open.subject_post_id = p.post_id
 AND confirmed_open.field_code = 'application_open_confirmed_utc' AND confirmed_open.scope_key = 'main'
LEFT JOIN effective AS closes ON closes.subject_post_id = p.post_id
 AND closes.field_code = 'application_closes_utc' AND closes.scope_key = 'main'
WHERE :notification_id IS NULL OR p.notification_id = :notification_id
