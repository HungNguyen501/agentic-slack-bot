-- Contract step of RFC-011: the table of Fernet-encrypted service-principal secrets goes. V25 added `service_principals`, a pointer that holds no
-- credential, and the secret of a principal is written to the Databricks secret scope `service-principal-credentials` when its request is approved.
-- Nothing in the current image reads or writes this table (the `generate_service_principal_secret` tool and its link are gone).
--
-- Deploy order: merge this only after the image of RFC-011 runs in every environment, production included, and no worker or receiver of the
-- previous image is left: that image's tool selects from this table, so it would fail on it. It cannot be undone: the encrypted secrets are
-- gone with the table (PRD-003 D11 chose not to migrate them). Secrets already issued stay active in Databricks until they expire; this
-- migration does not revoke them.
--
-- Its trigger, unique constraint and primary key go with the table.

drop table if exists public.service_principal_secrets;
