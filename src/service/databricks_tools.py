"""The agent's two Databricks tools that need no rules of their own: run a SELECT, and read a job run."""
import logging

from infra.clients import databricks

log = logging.getLogger("service.databricks_tools")


def run_query(sql: str) -> str:
    """Run a read-only statement on the warehouse and return the Slack-formatted rows (capped; see `databricks.run_query`)."""
    log.info("Databricks query: %s", sql)
    return databricks.run_query(sql)


def job_run_details(run_id: str) -> str:
    """Return the details of one Lakeflow job run as text for the agent."""
    log.info("Fetching job run details for run_id=%s", run_id)
    return databricks.get_job_run(run_id)
