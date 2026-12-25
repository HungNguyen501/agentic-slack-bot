import pytest

from domain.mcp.errors import McpError
from domain.mcp.linear.policy import issue_of


def test_the_issue_of_the_answer_is_returned():
    assert issue_of('{"entities": [{"title": "t"}]}') == {"title": "t"}


def test_an_empty_list_means_no_such_issue():
    assert issue_of('{"entities": []}') is None


@pytest.mark.parametrize(
    "answer",
    [
        "",
        "[]",
        "{}",
        '{"entities": null}',
        '{"entities": false}',
        '{"entities": {}}',
        '{"entities": ""}',
        '{"entities": 1}',
        '{"entities": [null]}',
        '{"entities": [{}]}',
        '{"entities": ["x"]}',
        '{"entities": [[["title", "t"]]]}',
    ],
)
def test_any_other_answer_is_refused(answer):
    with pytest.raises(McpError):
        issue_of(answer)


def test_a_deleted_issue_reads_as_no_issue():
    assert issue_of('{"entities": [{"title": "t", "trashed": true}]}') is None
