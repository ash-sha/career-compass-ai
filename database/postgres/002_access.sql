-- The browser never receives this database role's credentials.
DO $$ BEGIN
  IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname='compass_app') THEN
    CREATE ROLE compass_app NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS;
  END IF;
END $$;

REVOKE ALL ON SCHEMA cc_security,cc_catalog,cc_personal,cc_career FROM PUBLIC;
GRANT USAGE ON SCHEMA cc_security,cc_catalog,cc_personal,cc_career TO compass_app;
GRANT SELECT ON ALL TABLES IN SCHEMA cc_catalog TO compass_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA cc_personal TO compass_app;
GRANT SELECT ON cc_career.organisations,cc_career.sources,cc_career.source_runs,cc_career.source_configs,
    cc_career.vacancies,cc_career.official_reference_versions,cc_career.official_reference_entries,
    cc_career.official_reference_aliases,cc_career.watchlists,cc_career.watchlist_subscriptions,
    cc_career.career_notifications,cc_career.career_digests,cc_career.career_monitor_preferences,
    cc_career.career_embeddings,cc_career.monitor_sources TO compass_app;
GRANT INSERT, UPDATE ON cc_career.organisations,cc_career.sources,cc_career.source_configs TO compass_app;
GRANT INSERT, UPDATE, DELETE ON cc_career.watchlists,cc_career.watchlist_subscriptions,
    cc_career.career_monitor_preferences TO compass_app;
GRANT UPDATE (is_read) ON cc_career.career_notifications TO compass_app;
GRANT USAGE ON ALL SEQUENCES IN SCHEMA cc_career TO compass_app;

-- Session bootstrap functions deliberately expose only the authenticated request's result.
CREATE FUNCTION cc_security.start_session(subject text, secret_digest text, expiry timestamptz) RETURNS boolean
LANGUAGE plpgsql SECURITY DEFINER SET search_path=cc_security,pg_catalog AS $$
BEGIN
  IF expiry<=statement_timestamp() OR expiry>statement_timestamp()+interval '1 hour' THEN RETURN false; END IF;
  INSERT INTO accounts(user_id) VALUES(subject) ON CONFLICT DO NOTHING;
  IF EXISTS (SELECT 1 FROM accounts WHERE user_id=subject AND deleted) THEN RETURN false; END IF;
  DELETE FROM sessions WHERE user_id=subject AND expires_at<=statement_timestamp();
  INSERT INTO sessions VALUES(secret_digest,subject,expiry);
  RETURN true;
END $$;
CREATE FUNCTION cc_security.resolve_session(secret_digest text)
RETURNS TABLE(user_id text,admin boolean,career_access boolean) LANGUAGE sql SECURITY DEFINER
SET search_path=cc_security,pg_catalog AS $$
  SELECT a.user_id,a.admin,(a.career_access OR a.admin) FROM sessions s JOIN accounts a USING(user_id)
  WHERE s.digest=secret_digest AND s.expires_at>statement_timestamp() AND NOT a.deleted
$$;
CREATE FUNCTION cc_security.end_session(secret_digest text) RETURNS void LANGUAGE sql SECURITY DEFINER
SET search_path=cc_security,pg_catalog AS $$ DELETE FROM sessions WHERE digest=secret_digest $$;
CREATE FUNCTION cc_security.erase_account() RETURNS void LANGUAGE plpgsql SECURITY DEFINER
SET search_path=cc_security,pg_catalog AS $$
DECLARE subject text := cc_security.owner_id();
BEGIN
  IF subject IS NULL THEN RAISE EXCEPTION 'owner required'; END IF;
  -- Retain only a revocation tombstone until the provider removes its account.
  UPDATE accounts SET deleted=true,admin=false,career_access=false WHERE user_id=subject;
  DELETE FROM sessions WHERE user_id=subject;
  DELETE FROM cc_personal.user_profiles WHERE user_id=subject;
  DELETE FROM cc_career.career_embeddings WHERE kind='watchlist' AND subject_id IN
     (SELECT id FROM cc_career.watchlists WHERE owner=subject);
  DELETE FROM cc_career.watchlists WHERE owner=subject;
END $$;
REVOKE ALL ON ALL FUNCTIONS IN SCHEMA cc_security FROM PUBLIC;
GRANT EXECUTE ON ALL FUNCTIONS IN SCHEMA cc_security TO compass_app;

-- Profile rows use the verified subject as their stable identifier.
DO $$ DECLARE item text; BEGIN
  FOREACH item IN ARRAY ARRAY['user_profiles','user_qualifications','user_experiences','user_preferences'] LOOP
    EXECUTE format('ALTER TABLE cc_personal.%I ENABLE ROW LEVEL SECURITY',item);
    EXECUTE format('CREATE POLICY owner_scope ON cc_personal.%I FOR ALL TO compass_app USING (user_id=cc_security.owner_id()) WITH CHECK (user_id=cc_security.owner_id())',item);
  END LOOP;
  FOREACH item IN ARRAY ARRAY['local_tracker','local_alerts','local_alert_baselines'] LOOP
    EXECUTE format('ALTER TABLE cc_personal.%I ENABLE ROW LEVEL SECURITY',item);
    EXECUTE format('CREATE POLICY owner_scope ON cc_personal.%I FOR ALL TO compass_app USING (profile_id=cc_security.owner_id()) WITH CHECK (profile_id=cc_security.owner_id())',item);
  END LOOP;
END $$;
ALTER TABLE cc_career.watchlists ENABLE ROW LEVEL SECURITY;
CREATE POLICY owner_scope ON cc_career.watchlists FOR ALL TO compass_app
USING (owner=cc_security.owner_id()) WITH CHECK (owner=cc_security.owner_id());
DO $$ DECLARE item text; BEGIN
  FOREACH item IN ARRAY ARRAY['watchlist_subscriptions','career_notifications','career_digests','career_monitor_preferences'] LOOP
    EXECUTE format('ALTER TABLE cc_career.%I ENABLE ROW LEVEL SECURITY',item);
    EXECUTE format('CREATE POLICY owner_scope ON cc_career.%I FOR ALL TO compass_app USING (EXISTS (SELECT 1 FROM cc_career.watchlists w WHERE w.id=watchlist_id)) WITH CHECK (EXISTS (SELECT 1 FROM cc_career.watchlists w WHERE w.id=watchlist_id))',item);
  END LOOP;
END $$;
ALTER TABLE cc_career.vacancies ENABLE ROW LEVEL SECURITY;
CREATE POLICY subscribed ON cc_career.vacancies FOR SELECT TO compass_app USING (
  EXISTS (SELECT 1 FROM cc_career.sources s JOIN cc_career.watchlist_subscriptions m
          ON m.organisation_id=s.organisation_id WHERE s.id=source_id)
);
ALTER TABLE cc_career.career_embeddings ENABLE ROW LEVEL SECURITY;
CREATE POLICY scoped_vectors ON cc_career.career_embeddings FOR SELECT TO compass_app USING (
  (kind='watchlist' AND EXISTS(SELECT 1 FROM cc_career.watchlists w WHERE w.id=subject_id))
  OR (kind='vacancy' AND EXISTS(SELECT 1 FROM cc_career.vacancies v WHERE v.id=subject_id))
);
DO $$ DECLARE item text; BEGIN
  FOREACH item IN ARRAY ARRAY['organisations','sources','source_configs','source_runs','monitor_sources'] LOOP
    EXECUTE format('ALTER TABLE cc_career.%I ENABLE ROW LEVEL SECURITY',item);
    EXECUTE format('CREATE POLICY administrator ON cc_career.%I FOR ALL TO compass_app USING (cc_security.is_admin()) WITH CHECK (cc_security.is_admin())',item);
  END LOOP;
END $$;
-- Approved employers can be subscribed to, but their configuration is administrator-only.
CREATE POLICY employer_directory ON cc_career.organisations FOR SELECT TO compass_app
USING (cc_security.owner_id() IS NOT NULL);
CREATE POLICY source_mapping ON cc_career.sources FOR SELECT TO compass_app
USING (cc_security.owner_id() IS NOT NULL AND state IN ('approved','enabled','paused','needs_review'));
GRANT SELECT ON cc_career.vacancy_observations TO compass_app;
ALTER TABLE cc_career.vacancy_observations ENABLE ROW LEVEL SECURITY;
CREATE POLICY scoped_observations ON cc_career.vacancy_observations FOR SELECT TO compass_app
USING (EXISTS (SELECT 1 FROM cc_career.vacancies v WHERE v.id=vacancy_id));
