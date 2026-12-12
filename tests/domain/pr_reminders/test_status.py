from datetime import UTC, datetime

import pytest

from domain.pr_reminders.pr_links import PrLink, PrRef
from domain.pr_reminders.status import Bucket, build_status, classify

LINK = PrLink(PrRef("org", "repo", 1), "C1", "1.0", "1.0")


def test_classify_marks_a_pr_the_token_cannot_see_as_inaccessible():
    assert classify(None) is Bucket.INACCESSIBLE


@pytest.mark.parametrize(
    "fields, expected",
    [
        ({"state": "MERGED"}, Bucket.MERGED),
        ({"state": "CLOSED"}, Bucket.CLOSED),
        ({"is_draft": True}, Bucket.DRAFT),
        ({"decision": "APPROVED"}, Bucket.APPROVED),
        ({"decision": "CHANGES_REQUESTED"}, Bucket.WAITING_ON_AUTHOR),
        ({"decision": "REVIEW_REQUIRED"}, Bucket.WAITING),
    ],
    ids=["merged", "closed", "draft", "approved", "changes-requested", "review-required"],
)
def test_classify_follows_github_review_decision(pr_node, fields, expected):
    assert classify(pr_node(**fields)) is expected


@pytest.mark.parametrize(
    "reviews, expected",
    [
        ((), Bucket.WAITING),
        (("COMMENTED",), Bucket.WAITING),
        (("APPROVED",), Bucket.APPROVED),
        (("APPROVED", "APPROVED"), Bucket.APPROVED),
        (("CHANGES_REQUESTED",), Bucket.WAITING_ON_AUTHOR),
        (("APPROVED", "CHANGES_REQUESTED"), Bucket.WAITING_ON_AUTHOR),
    ],
    ids=["no-reviews", "comment-only", "one-approval", "two-approvals", "changes-requested", "mixed"],
)
def test_classify_falls_back_to_latest_reviews_when_repo_has_no_required_review_rule(pr_node, reviews, expected):
    assert classify(pr_node(decision=None, reviews=reviews)) is expected


def test_classify_ignores_reviews_when_github_gives_a_decision(pr_node):
    assert classify(pr_node(decision="REVIEW_REQUIRED", reviews=("APPROVED",))) is Bucket.WAITING


def test_build_status_keeps_title_and_creation_time(pr_node):
    status = build_status(LINK, pr_node())

    assert status.title == "Fix it"
    assert status.created_at == datetime(2026, 11, 1, 10, 0, tzinfo=UTC)
    assert status.bucket is Bucket.WAITING


def test_build_status_for_an_inaccessible_pr_keeps_only_the_link():
    status = build_status(LINK, None)

    assert status.bucket is Bucket.INACCESSIBLE
    assert status.title == "org/repo#1"
    assert status.created_at is None


@pytest.mark.parametrize("reviews", [("APPROVED",), ("APPROVED", "APPROVED"), ()], ids=["one-approval", "two-approvals", "none-shown"])
def test_classify_does_not_call_a_pr_approved_when_not_every_review_was_fetched(pr_node, reviews):
    # GitHub reports more reviews than the first page held, so a hidden "changes requested" can't be ruled out.
    assert classify(pr_node(decision=None, reviews=reviews, total_reviews=len(reviews) + 5)) is Bucket.WAITING


def test_classify_trusts_the_fallback_when_every_review_was_fetched(pr_node):
    assert classify(pr_node(decision=None, reviews=("APPROVED",), total_reviews=1)) is Bucket.APPROVED


def test_classify_reports_changes_requested_even_when_not_every_review_was_fetched(pr_node):
    # The visible changes-requested review decides it: the PR waits on the author, not on reviewers, however many more exist.
    pr = pr_node(decision=None, reviews=("APPROVED", "CHANGES_REQUESTED"), total_reviews=30)

    assert classify(pr) is Bucket.WAITING_ON_AUTHOR


def test_classify_reports_changes_requested_when_it_is_the_only_visible_review_of_many(pr_node):
    assert classify(pr_node(decision=None, reviews=("CHANGES_REQUESTED",), total_reviews=21)) is Bucket.WAITING_ON_AUTHOR
