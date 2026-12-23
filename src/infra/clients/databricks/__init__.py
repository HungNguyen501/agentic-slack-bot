"""Databricks client — SQL statements (capped Slack results and full row fetches), job runs, SCIM, service-principal OAuth secrets and secret scopes."""
from .jobs import get_job_run
from .scim import add_group_member, create_service_principal, get_service_principal, list_scim_resources, remove_group_member, set_service_principal_active
from .secrets import put_secret
from .service_principal_secrets import create_secret, delete_secret
from .sql import DatabricksQueryError, RowSet, fetch_rows, run_query

__all__ = [
    "run_query",
    "fetch_rows",
    "RowSet",
    "DatabricksQueryError",
    "get_job_run",
    "list_scim_resources",
    "get_service_principal",
    "create_service_principal",
    "add_group_member",
    "remove_group_member",
    "set_service_principal_active",
    "create_secret",
    "delete_secret",
    "put_secret",
]
