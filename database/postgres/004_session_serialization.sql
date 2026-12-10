-- Account erasure and already authenticated mutations serialize on the account row.
CREATE FUNCTION cc_security.lock_active_owner() RETURNS boolean
LANGUAGE plpgsql SECURITY DEFINER SET search_path=cc_security,pg_catalog AS $$
BEGIN
  PERFORM 1 FROM accounts WHERE user_id=cc_security.owner_id() AND NOT deleted FOR UPDATE;
  RETURN FOUND;
END $$;
REVOKE ALL ON FUNCTION cc_security.lock_active_owner() FROM PUBLIC;
GRANT EXECUTE ON FUNCTION cc_security.lock_active_owner() TO compass_app;

CREATE OR REPLACE FUNCTION cc_security.start_session(subject text, secret_digest text, expiry timestamptz) RETURNS boolean
LANGUAGE plpgsql SECURITY DEFINER SET search_path=cc_security,pg_catalog AS $$
BEGIN
  IF expiry<=statement_timestamp() OR expiry>statement_timestamp()+interval '1 hour' THEN RETURN false; END IF;
  INSERT INTO accounts(user_id) VALUES(subject) ON CONFLICT DO NOTHING;
  PERFORM 1 FROM accounts WHERE user_id=subject AND NOT deleted FOR UPDATE;
  IF NOT FOUND THEN RETURN false; END IF;
  DELETE FROM sessions WHERE user_id=subject AND expires_at<=statement_timestamp();
  INSERT INTO sessions VALUES(secret_digest,subject,expiry);
  RETURN true;
END $$;
