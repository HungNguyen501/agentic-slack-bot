from domain.dataset_sync.errors import DatasetFetchError
from domain.dataset_sync.models import FetchedRows
from infra.clients.databricks import DatabricksQueryError, fetch_rows


class DatabricksDatasetFetcher:
    def fetch(self, sql: str, max_rows: int) -> FetchedRows:
        try:
            result = fetch_rows(sql, max_rows=max_rows)
        except DatabricksQueryError as exc:
            raise DatasetFetchError(f"Databricks query failed: {exc}") from exc
        return FetchedRows(result.columns, result.rows)
