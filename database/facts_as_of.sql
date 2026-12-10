-- Resolve an optional notification's facts to notification and post scopes.
-- Execute with bound :notification_id (NULL for all), :known_at_utc, :effective_at_utc,
-- and :require_known_effective (0 for reviewed display; 1 for strict effective history).
-- A post-level unknown or not-applicable decision blocks inheritance of the same slot.
-- Result payloads are NULL for unknown states. Evidence still joins by fact_id.
WITH ranked AS (
    SELECT c.*,
           row_number() OVER (
               PARTITION BY notification_id, post_id, field_code, scope_key
               ORDER BY selected_at_utc DESC, selection_id DESC
           ) AS priority
    FROM reviewed_fact_candidates AS c
    WHERE (:notification_id IS NULL OR c.notification_id = :notification_id)
      AND c.selected_at_utc <= :known_at_utc
      AND (c.effective_at_utc IS NULL OR c.effective_at_utc <= :effective_at_utc)
),
scoped AS (
    SELECT * FROM ranked WHERE priority = 1
),
resolved AS (
    -- Keep notification-level facts for inspection and explicit notice cancellation checks.
    SELECT s.notification_id, s.post_id AS subject_post_id, s.fact_id,
           s.field_code, s.scope_key, s.review_status, s.normalized_json,
           s.selected_at_utc, s.effective_at_utc, 0 AS inherited
    FROM scoped AS s

    UNION ALL

    -- Inherit each notification-level slot for posts without a decision for that slot.
    SELECT s.notification_id, p.post_id, s.fact_id,
           s.field_code, s.scope_key, s.review_status, s.normalized_json,
           s.selected_at_utc, s.effective_at_utc, 1
    FROM scoped AS s
    JOIN advertised_posts AS p ON p.notification_id = s.notification_id
    WHERE s.post_id IS NULL
      AND NOT EXISTS (
          SELECT 1 FROM scoped AS post_fact
          WHERE post_fact.post_id = p.post_id
            AND post_fact.field_code = s.field_code
            AND post_fact.scope_key = s.scope_key
      )
)
SELECT notification_id, subject_post_id, fact_id, field_code, scope_key,
       review_status, selected_at_utc, effective_at_utc, inherited,
       CASE
           WHEN effective_at_utc IS NULL AND :require_known_effective = 1 THEN 'unknown'
           WHEN review_status = 'verified' THEN 'available'
           ELSE review_status
       END AS availability,
       CASE
           WHEN review_status = 'verified'
            AND (:require_known_effective = 0 OR effective_at_utc IS NOT NULL)
           THEN normalized_json
       END AS value_json
FROM resolved
