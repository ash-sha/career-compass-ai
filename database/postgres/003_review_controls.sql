-- Restrict source suggestions to administrators and keep the published projection visible.
DROP POLICY employer_directory ON cc_career.organisations;
CREATE POLICY employer_directory ON cc_career.organisations FOR SELECT TO compass_app
USING (cc_security.owner_id() IS NOT NULL AND EXISTS (
    SELECT 1 FROM cc_career.sources s WHERE s.organisation_id=organisations.id
    AND s.state IN ('approved','enabled','paused','needs_review')
));

CREATE TABLE cc_catalog.review_audit (
    selection_id bigint PRIMARY KEY REFERENCES cc_catalog.fact_selections,
    reviewer_id text NOT NULL REFERENCES cc_security.accounts(user_id),
    recorded_at timestamptz NOT NULL DEFAULT now()
);
ALTER TABLE cc_catalog.fact_selections ENABLE ROW LEVEL SECURITY;
ALTER TABLE cc_catalog.review_audit ENABLE ROW LEVEL SECURITY;
CREATE POLICY read_selections ON cc_catalog.fact_selections FOR SELECT TO compass_app USING (true);
CREATE POLICY review_selection ON cc_catalog.fact_selections FOR INSERT TO compass_app WITH CHECK (cc_security.is_admin());
CREATE POLICY review_audit ON cc_catalog.review_audit FOR INSERT TO compass_app WITH CHECK (
    cc_security.is_admin() AND reviewer_id=cc_security.owner_id()
);
GRANT INSERT ON cc_catalog.fact_selections,cc_catalog.review_audit TO compass_app;
GRANT USAGE ON SEQUENCE cc_catalog.fact_selections_selection_id_seq TO compass_app;
