import getpass
import warnings
from unittest.mock import patch

import pytest

from domain.mcp.models import McpConnection
from shared.configs import Configs
from domain.mcp.errors import McpError
from worker import mcp_secrets

STORED = McpConnection("eng", "api_key", "bot-1", "org-1", "Eng")


@pytest.fixture
def connections():
    with patch("worker.mcp_secrets.connections", autospec=True) as mock:
        mock.add.return_value = STORED
        yield mock


def test_push_reads_the_secret_from_stdin_and_never_prints_it(connections, capsys):
    with patch("worker.mcp_secrets._read_secret", autospec=True, return_value="lin_api_secret"):
        assert mcp_secrets.main(["push", "--name", "eng", "--bot", "bot-1"]) == 0

    connections.add.assert_called_once_with("eng", "bot-1", "api_key", "lin_api_secret", None, ())
    output = capsys.readouterr()
    assert "lin_api_secret" not in output.out + output.err


def test_the_database_is_named_by_project_without_the_password(connections, capsys, monkeypatch):
    monkeypatch.setattr(Configs, "SUPABASE_DB_URL", "postgresql://postgres.devref:hunter2@pooler.supabase.com:6543/postgres")
    connections.list_all.return_value = []

    mcp_secrets.main(["list"])

    err = capsys.readouterr().err
    assert "postgres.devref@pooler.supabase.com/postgres" in err
    assert "hunter2" not in err


def test_delete_needs_the_name_typed(connections):
    with patch("builtins.input", return_value="no"):
        assert mcp_secrets.main(["delete", "--name", "eng"]) == 0

    connections.delete.assert_not_called()


def test_delete_with_yes(connections):
    mcp_secrets.main(["delete", "--name", "eng", "--yes", "1"])

    connections.delete.assert_called_once_with("eng")


@pytest.mark.parametrize("interrupt", [KeyboardInterrupt, EOFError])
def test_cancelling_a_prompt_deletes_nothing(connections, capsys, interrupt):
    with patch("builtins.input", side_effect=interrupt):
        assert mcp_secrets.main(["delete", "--name", "eng"]) == 1

    assert "Cancelled." in capsys.readouterr().err
    connections.delete.assert_not_called()


def test_a_refused_change_prints_the_reason(connections, capsys):
    connections.list_all.side_effect = McpError("The database request failed (OperationalError).")

    assert mcp_secrets.main(["list"]) == 1

    assert "OperationalError" in capsys.readouterr().err


def test_a_refused_push_never_asks_for_the_secret(connections):
    connections.check_new.side_effect = McpError("No bot has the id bot-1.")

    with patch("worker.mcp_secrets._read_secret", autospec=True) as read_secret:
        assert mcp_secrets.main(["push", "--name", "eng", "--bot", "bot-1"]) == 1

    read_secret.assert_not_called()


def test_a_terminal_that_cannot_hide_input_is_refused_before_reading(connections, capsys):
    typed = []

    def echoing_getpass(prompt):
        # What getpass does without echo control: warn, then read in the clear.
        warnings.warn("Can not control echo on the terminal.", getpass.GetPassWarning, stacklevel=2)
        typed.append(prompt)
        return "lin_api_secret"

    with patch("worker.mcp_secrets.sys.stdin.isatty", return_value=True), patch("worker.mcp_secrets.getpass.getpass", echoing_getpass):
        assert mcp_secrets.main(["update", "--name", "eng"]) == 1

    assert typed == []
    connections.update.assert_not_called()
    assert "can't hide" in capsys.readouterr().err
