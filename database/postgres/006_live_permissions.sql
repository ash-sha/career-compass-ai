-- Check current privileges while holding the same row lock used by account changes.
CREATE FUNCTION cc_security.lock_active_owner(expected_admin boolean, expected_career boolean)
RETURNS boolean LANGUAGE plpgsql SECURITY DEFINER SET search_path=cc_security,pg_catalog AS $$
BEGIN
  PERFORM 1 FROM accounts
  WHERE user_id=cc_security.owner_id() AND NOT deleted AND admin=expected_admin
    AND (career_access OR admin)=expected_career
  FOR UPDATE;
  RETURN FOUND;
END $$;
REVOKE ALL ON FUNCTION cc_security.lock_active_owner(boolean,boolean) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION cc_security.lock_active_owner(boolean,boolean) TO compass_app;
DROP FUNCTION cc_security.lock_active_owner();
