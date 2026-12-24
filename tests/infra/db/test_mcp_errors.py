import psycopg

from infra.db.mcp_errors import database_failed


def test_the_error_names_only_the_class_never_the_database_message():
    error = database_failed(psycopg.errors.CheckViolation("Failing row contains (lin_api_abcDEF123456)"))

    assert str(error) == "The database request failed (CheckViolation)."
