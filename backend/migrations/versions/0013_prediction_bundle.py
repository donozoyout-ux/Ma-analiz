"""Extend the existing ledger with immutable R2-backed V4 bundles."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

revision = "0013_prediction_bundle"
down_revision = "0012_prediction_evidence"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("prediction_publications", sa.Column("snapshot", JSONB(none_as_null=True)))
    op.create_check_constraint("v4_bundle_snapshot", "prediction_publications",
                               "(market = 'V4_BUNDLE') = (snapshot IS NOT NULL)")
    op.execute("CREATE ROLE ma_ledger_result_verifier NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS")
    op.execute("GRANT USAGE ON SCHEMA public TO ma_ledger_result_verifier")
    op.execute("GRANT SELECT ON prediction_publications,prediction_evidence TO ma_ledger_result_verifier")
    op.execute("GRANT INSERT ON prediction_evidence TO ma_ledger_result_verifier")
    op.execute("DROP TRIGGER prediction_publication_clock ON prediction_publications")
    op.execute("""CREATE TRIGGER prediction_publication_clock BEFORE INSERT ON prediction_publications
               FOR EACH ROW WHEN (NEW.market <> 'V4_BUNDLE') EXECUTE FUNCTION prediction_publication_clock()""")
    op.execute("""CREATE FUNCTION prediction_v4_bundle_guard() RETURNS trigger LANGUAGE plpgsql
    SET search_path=pg_catalog,public,pg_temp AS $$
    DECLARE prior public.prediction_publications;
    BEGIN
      NEW.published_at := clock_timestamp(); -- local intent only
      IF NOT pg_has_role(current_user, 'ma_ledger_writer','USAGE')
        OR pg_has_role(current_user, 'ma_ledger_verifier','MEMBER')
        OR pg_has_role(current_user, 'ma_ledger_result_verifier','MEMBER')
        OR NEW.published_at >= NEW.kickoff_at
        OR NEW.snapshot->>'match_id' IS DISTINCT FROM NEW.provider_match_id
        OR NEW.snapshot->>'league' IS DISTINCT FROM NEW.league_id
        OR NEW.snapshot->>'season' IS DISTINCT FROM NEW.season
        OR NEW.snapshot->>'home_team' IS DISTINCT FROM NEW.home_team
        OR NEW.snapshot->>'away_team' IS DISTINCT FROM NEW.away_team
        OR NEW.snapshot->>'model_version' IS DISTINCT FROM NEW.model_version
        OR (NEW.snapshot->>'kickoff_at')::timestamptz IS DISTINCT FROM NEW.kickoff_at
        OR (NEW.snapshot->>'created_at')::timestamptz IS NULL
        OR (NEW.snapshot->>'observation_cutoff')::timestamptz IS NULL
        OR (NEW.snapshot->>'observation_cutoff')::timestamptz > (NEW.snapshot->>'created_at')::timestamptz
        OR (NEW.snapshot->>'created_at')::timestamptz > NEW.published_at
        OR NEW.provider <> 'verified-r2' OR NEW.selection <> 'BUNDLE' OR NEW.probability <> 0
        OR NEW.decimal_odds IS NOT NULL THEN
        RAISE EXCEPTION 'INVALID_V4_PUBLICATION_INTENT';
      END IF;
      PERFORM pg_advisory_xact_lock(hashtextextended('v4-fixture:'||NEW.match_id::text||':'||NEW.model_version,0));
      SELECT * INTO prior FROM public.prediction_publications WHERE match_id=NEW.match_id
        AND model_version=NEW.model_version AND market='V4_BUNDLE' ORDER BY publication_version DESC LIMIT 1;
      IF NEW.publication_version <> COALESCE(prior.publication_version,0)+1
        OR NEW.supersedes_id IS DISTINCT FROM prior.id
        OR (prior.id IS NOT NULL AND
            (prior.provider_match_id, prior.league_id, prior.season, prior.home_team, prior.away_team, prior.kickoff_at)
            IS DISTINCT FROM (NEW.provider_match_id, NEW.league_id, NEW.season, NEW.home_team, NEW.away_team, NEW.kickoff_at))
      THEN RAISE EXCEPTION 'INVALID_V4_PUBLICATION_REVISION'; END IF;
      RETURN NEW;
    END $$""")
    op.execute("""CREATE TRIGGER prediction_v4_bundle_guard BEFORE INSERT ON prediction_publications
               FOR EACH ROW WHEN (NEW.market = 'V4_BUNDLE') EXECUTE FUNCTION prediction_v4_bundle_guard()""")
    op.execute("""CREATE FUNCTION prediction_v4_evidence_roles() RETURNS trigger LANGUAGE plpgsql
    SET search_path=pg_catalog,public,pg_temp AS $$
    DECLARE role_name text; other_name text;
    BEGIN
      IF NOT EXISTS (SELECT 1 FROM public.prediction_publications WHERE id=NEW.publication_id AND market='V4_BUNDLE')
      THEN RETURN NEW; END IF;
      role_name := CASE WHEN NEW.kind='DELIVERY' THEN 'ma_ledger_verifier' ELSE 'ma_ledger_result_verifier' END;
      other_name := CASE WHEN NEW.kind='DELIVERY' THEN 'ma_ledger_result_verifier' ELSE 'ma_ledger_verifier' END;
      IF NOT pg_has_role(current_user,role_name,'USAGE') OR pg_has_role(current_user,other_name,'MEMBER')
        OR pg_has_role(current_user,'ma_ledger_writer','MEMBER') THEN RAISE EXCEPTION 'V4_EVIDENCE_ROLE_REQUIRED'; END IF;
      RETURN NEW;
    END $$""")
    op.execute("""CREATE TRIGGER prediction_v4_evidence_roles BEFORE INSERT ON prediction_evidence
               FOR EACH ROW EXECUTE FUNCTION prediction_v4_evidence_roles()""")


def downgrade():
    bind = op.get_bind()
    op.execute("LOCK TABLE prediction_publications,prediction_evidence IN ACCESS EXCLUSIVE MODE")
    if bind.scalar(sa.text("SELECT EXISTS(SELECT 1 FROM prediction_publications WHERE market='V4_BUNDLE')")):
        raise RuntimeError("V4_LEDGER_NOT_EMPTY")
    if bind.scalar(sa.text("""SELECT EXISTS(SELECT 1 FROM pg_auth_members m JOIN pg_roles r
                   ON r.oid=m.roleid OR r.oid=m.member WHERE r.rolname='ma_ledger_result_verifier')""")):
        raise RuntimeError("V4_LEDGER_ROLE_ASSIGNED")
    op.execute("DROP TRIGGER prediction_v4_evidence_roles ON prediction_evidence")
    op.execute("DROP FUNCTION prediction_v4_evidence_roles()")
    op.execute("DROP TRIGGER prediction_v4_bundle_guard ON prediction_publications")
    op.execute("DROP FUNCTION prediction_v4_bundle_guard()")
    op.execute("DROP TRIGGER prediction_publication_clock ON prediction_publications")
    op.execute("""CREATE TRIGGER prediction_publication_clock BEFORE INSERT ON prediction_publications
               FOR EACH ROW EXECUTE FUNCTION prediction_publication_clock()""")
    op.drop_constraint("v4_bundle_snapshot", "prediction_publications", type_="check")
    op.drop_column("prediction_publications", "snapshot")
    op.execute("REVOKE ALL ON prediction_publications,prediction_evidence FROM ma_ledger_result_verifier")
    op.execute("REVOKE USAGE ON SCHEMA public FROM ma_ledger_result_verifier")
    op.execute("DROP ROLE ma_ledger_result_verifier")
