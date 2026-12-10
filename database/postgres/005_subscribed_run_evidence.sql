-- A subscriber may resolve provenance timestamps for shared vacancies.
CREATE POLICY subscribed_run_evidence ON cc_career.source_runs FOR SELECT TO compass_app
USING (EXISTS (
  SELECT 1 FROM cc_career.sources s
  JOIN cc_career.watchlist_subscriptions m ON m.organisation_id=s.organisation_id
  WHERE s.id=source_runs.source_id
));
