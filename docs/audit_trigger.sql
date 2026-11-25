-- Defence in depth for the append-only audit trail.
--
-- The app already refuses to update or delete audit rows (SQLAlchemy
-- event listeners in models.py), but that only protects rows from this
-- codebase. This trigger protects them from anything else that can
-- reach the database: a raw SQL client, a migration gone wrong, a
-- different app role. Apply it once, after the tables exist:
--
--   psql "$DATABASE_URL" -f docs/audit_trigger.sql
--
-- It intentionally has no "except for admins" carve-out. If audit rows
-- ever need correcting, that is a new, deliberately designed process —
-- not a quiet UPDATE.

CREATE OR REPLACE FUNCTION forbid_audit_mutation()
RETURNS trigger
LANGUAGE plpgsql
AS $$
BEGIN
    RAISE EXCEPTION 'audit_events is append-only: % is not allowed', TG_OP;
END;
$$;

DROP TRIGGER IF EXISTS audit_events_no_update ON audit_events;
CREATE TRIGGER audit_events_no_update
BEFORE UPDATE ON audit_events
FOR EACH ROW EXECUTE FUNCTION forbid_audit_mutation();

DROP TRIGGER IF EXISTS audit_events_no_delete ON audit_events;
CREATE TRIGGER audit_events_no_delete
BEFORE DELETE ON audit_events
FOR EACH ROW EXECUTE FUNCTION forbid_audit_mutation();
