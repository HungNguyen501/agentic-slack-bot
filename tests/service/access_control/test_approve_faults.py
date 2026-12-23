"""An approval changes Databricks (principal, groups) and GitHub (branch files, pull request) and has no transaction across them. This runs the whole
approval against in-memory versions of both and makes ONE call fail, in turn, at every point (refused before it takes effect, or taking effect and
still raising, as a timeout does), then checks what is left:

- Consistent: an approval that did not finish leaves either everything it grants (rule in an open pull request, principal active in its groups) or
  nothing of it (no rule on the branch, principal inactive, no groups): never the rule without the access, nor the access without the rule.
- Convergent: running the approval again, with no fault, finishes it.

A fault in the clean-up that a first fault called for is a second failure; it can only be logged, so that case is checked for convergence alone.
"""
from contextlib import ExitStack
from unittest.mock import patch

import httpx
import pytest
from tests.service.access_control.test_review import BOT
from tests.support.access_requests import REPO, access_request

from service.access_control import data_platform_repo, review, service_principals

REAL = {
    "find_or_create": service_principals.find_or_create_service_principal,
    "add_to_groups": service_principals.add_to_groups,
    "remove_from_groups": service_principals.remove_from_groups,
    "deactivate": service_principals.deactivate_service_principal,
    "open_pr": data_platform_repo.open_data_access_pr,
    "published": data_platform_repo.rule_in_open_pull_request,
    "merged_publication": data_platform_repo.merged_publication,
    "check_open_pr": data_platform_repo.check_open_pull_request,
}
RULES, SNAPSHOT = REPO.rules_path, REPO.service_principals_path
PR = ("https://github.com/100xteam-ai/data-platform/pull/9", 9, REPO.base_branch)


class World:
    """Databricks, the secret scope, the database and one GitHub branch, with one call that can fail."""

    def __init__(self, fail_at=None, mode="before", then=None):
        """`then`: a second call number that fails (before it takes effect) once the first fault has happened, as a clean-up call can."""
        self.n, self.fail_at, self.mode, self.fired, self.then = 0, fail_at, mode, None, then
        self.sp = None  # {"id", "active", "groups": set of group ids}
        self.files = {RULES: ("rules:\n", "b0"), SNAPSHOT: ("snapshot 0", "b1")}
        self.pr_open = False
        self.merged = False
        self.status = "pending"
        self.provisioned, self.recorded_id = False, None
        self._version = 10

    def call(self, name, effect=lambda: None):
        self.n += 1
        hit = self.n == self.fail_at
        if name == self.fail_named:
            self.fail_named, self.fired = None, name
            raise httpx.ReadTimeout(name)
        if self.then is not None and self.n == self.then and self.fired is not None:
            self.second = name
            raise httpx.ReadTimeout(name)
        if hit and self.mode == "before":
            self.fired = name
            raise httpx.ReadTimeout(name)
        result = effect()
        if hit and self.mode == "after":
            self.fired = name
            raise httpx.ReadTimeout(name)
        return result

    @property
    def in_cleanup(self):
        return bool(self.fired) and self.fired.startswith("cleanup:")

    # Databricks
    def _sp_resource(self):
        return {"id": "sp-1", "displayName": "svc-jane@example.com", "applicationId": "app-1", "active": self.sp["active"],
                "groups": [{"value": g, "display": g} for g in sorted(self.sp["groups"])]}  # fmt: skip

    def find_by_email(self, email):
        return self._sp_resource() if self.sp else None

    def create_sp(self, name):
        def effect():
            self.sp = {"active": True, "groups": set()}
            return self._sp_resource()

        return self.call("create-principal", effect)

    def set_active(self, sp_id, active):
        def effect():
            self.sp["active"] = active

        self.call("cleanup:deactivate" if not active and self.n_in_cleanup() else ("activate" if active else "deactivate"), effect)

    def n_in_cleanup(self):
        return self.cleaning

    cleaning = False
    second = None
    fail_named = None

    def add_member(self, group_id, sp_id):
        self.call("add-group", lambda: self.sp["groups"].add(group_id))

    def remove_member(self, group_id, sp_id):
        self.call("cleanup:remove-group", lambda: self.sp["groups"].discard(group_id))

    def read_sp(self, sp_id):
        return self.call("read-principal", self._sp_resource)

    # GitHub
    def try_get_file(self, repo, path, ref):
        return self.files.get(path)

    def get_file(self, repo, path, ref):
        return self.files[path]

    def _write(self, path, content, message, expected_sha):
        cleanup = "after a failed approval" in message
        current = self.files.get(path)
        if expected_sha is not None and (current is None or current[1] != expected_sha):
            raise httpx.HTTPStatusError("409", request=None, response=None)

        def effect():
            self._version += 1
            if content is None:
                self.files.pop(path, None)
            else:
                self.files[path] = (content, f"b{self._version}")

        self.call(("cleanup:" if cleanup else "") + f"github-write:{path}", effect)

    def update_file(self, repo, path, branch, content, message, expected_sha=None):
        self._write(path, content, message, expected_sha)

    def delete_file(self, repo, path, branch, message, expected_sha=None):
        self._write(path, None, message, expected_sha)

    def find_pr(self, repo, branch):
        return self.call("find-pull-request", lambda: PR if self.pr_open else None)

    def create_pr(self, repo, title, head, body):
        def effect():
            self.pr_open = True
            return PR[0]

        return self.call("create-pull-request", effect)

    # state
    @property
    def published(self):
        return self.pr_open and "user" in self.files[RULES][0] or self.pr_open and "jane@example.com" in self.files[RULES][0]

    @property
    def granted(self):
        return bool(self.sp) and self.sp["active"] and "g-1" in self.sp["groups"]

    @property
    def nothing_granted(self):
        # A principal left active with no group (its creation timed out after it took effect, so nothing could name it to undo) reaches no data.
        return not self.sp or "g-1" not in self.sp["groups"]

    @property
    def rule_on_branch(self):
        return "jane@example.com" in self.files[RULES][0]


def _install(world_mocks, w, stack):
    """Point the stubbed outside calls of `test_review.world` at `w`, and let the real service code run on top of them."""
    sp = "service.access_control.service_principals"
    for name, fake in {
        "find_service_principal_by_email": w.find_by_email,
        "create_service_principal": w.create_sp,
        "set_service_principal_active": w.set_active,
        "add_group_member": w.add_member,
        "remove_group_member": w.remove_member,
        "get_service_principal": w.read_sp,
        "_find_via_pointer": lambda email: None,
        "_remember": lambda email, resolved: None,
        "_find_group_ids": lambda names: {"gpt-users": "g-1"},
    }.items():
        stack.enter_context(patch(f"{sp}.{name}", side_effect=fake))
    stack.enter_context(patch(f"{sp}.principal_cache.set_credentials_expire_time"))
    gh = stack.enter_context(patch("service.access_control.data_platform_repo.github", autospec=True))
    gh.try_get_file.side_effect = w.try_get_file
    gh.get_file.side_effect = w.get_file
    gh.update_file.side_effect = w.update_file
    gh.delete_file.side_effect = w.delete_file
    gh.find_open_pull_request.side_effect = w.find_pr
    gh.create_pull_request.side_effect = w.create_pr
    gh.ensure_branch.return_value = None
    gh.commits_ahead.side_effect = lambda *a: 0 if w.merged else 1
    gh.find_landed_pull_request.side_effect = lambda repo, branch, since: (PR[0], PR[1]) if w.merged else None
    gh.get_pull_request.side_effect = lambda repo, number: ("open", False)
    gh.result_commit_sha.return_value = "merge-sha"
    gh.update_pull_request.return_value = None

    m = world_mocks
    m.find_or_create.side_effect = REAL["find_or_create"]
    m.add_to_groups.side_effect = REAL["add_to_groups"]
    m.remove_from_groups.side_effect = REAL["remove_from_groups"]
    m.deactivate.side_effect = REAL["deactivate"]
    m.open_pr.side_effect = REAL["open_pr"]
    m.published.side_effect = REAL["published"]
    m.merged_publication.side_effect = REAL["merged_publication"]
    m.check_open_pr.side_effect = REAL["check_open_pr"]
    m.store_credentials.side_effect = lambda *a, **k: w.call("store-credentials")
    m.list_principals.side_effect = lambda: w.call("list-principals", lambda: [])
    m.mark_provisioned.side_effect = lambda row_id: setattr(w, "provisioned", True)
    m.record_principal.side_effect = lambda row_id, sp_id: setattr(w, "recorded_id", sp_id)
    m.set_status.side_effect = lambda *a, **k: w.call("set-status", lambda: setattr(w, "status", "approved"))


def _approve(world_mocks, w, row):
    """One approval attempt against `w`: ("ok", reply) or ("raised", error)."""
    with ExitStack() as stack:
        _install(world_mocks, w, stack)
        original = review._deactivate_again

        def tracking(row_, resolved):
            w.cleaning = True
            try:
                return original(row_, resolved)
            finally:
                w.cleaning = False

        stack.enter_context(patch.object(review, "_deactivate_again", tracking))
        try:
            return "ok", review._approve(BOT, row, "UREV")
        except httpx.HTTPError as exc:
            return "raised", exc


def _row(w):
    return access_request(status="pending", service_principal_provisioned=w.provisioned, service_principal_id=w.recorded_id)


def _fault_points():
    """Every (call number, mode) of a fault-free approval."""
    return [(n, mode) for n in range(1, 11) for mode in ("before", "after")]


def test_the_approval_without_a_fault_finishes_with_everything_granted(world):
    w = World()

    kind, reply = _approve(world, w, _row(w))

    assert kind == "ok" and w.status == "approved", reply
    assert w.published and w.granted


@pytest.mark.parametrize(("fail_at", "mode"), _fault_points(), ids=lambda v: str(v))
def test_one_failing_call_leaves_the_approval_consistent_and_a_retry_finishes_it(world, fail_at, mode):
    w = World(fail_at, mode)
    first_kind, first = _approve(world, w, _row(w))
    assert w.fired, "the approval makes fewer calls than this"
    label = f"fault in {w.fired} ({mode}): {first_kind} {first!r}"

    if w.status != "approved" and not w.in_cleanup:
        assert (w.published and w.granted) or (not w.rule_on_branch and w.nothing_granted), f"inconsistent after {label}: {_describe(w)}"
    if w.status == "approved":
        assert w.published and w.granted, f"approved but {label}: {_describe(w)}"

    w.fail_at = None
    second_kind, second = _approve(world, w, _row(w))
    assert w.status == "approved", f"retry did not finish after {label}: {second_kind} {second!r}; {_describe(w)}"
    assert w.published and w.granted, f"retry left it inconsistent after {label}: {_describe(w)}"


def _describe(w):
    return f"sp={w.sp} rule_on_branch={w.rule_on_branch} pr_open={w.pr_open} status={w.status}"


@pytest.mark.parametrize(("fail_at", "mode"), _fault_points(), ids=lambda v: str(v))
def test_a_second_failure_in_the_clean_up_still_lets_a_retry_finish_the_approval(world, fail_at, mode):
    seconds = 0
    for then in range(2, 20):
        w = World(fail_at, mode, then=then)
        _approve(world, w, _row(w))
        if w.second is None:
            continue
        seconds += 1
        label = f"fault in {w.fired} ({mode}), then in {w.second}"

        w.fail_at = w.then = None
        kind, reply = _approve(world, w, _row(w))

        assert w.status == "approved", f"retry did not finish after {label}: {kind} {reply!r}; {_describe(w)}"
        assert w.published and w.granted, f"retry left it inconsistent after {label}: {_describe(w)}"
    assert seconds or fail_at <= 3 or fail_at == 10, "no clean-up call to fail"  # before anything changed, or after everything finished, there is none


def test_a_retry_that_fails_after_an_earlier_attempt_published_the_rule_keeps_what_makes_it_grant(world):
    w = World(fail_at=10)  # the pull request is open and the request is not recorded
    _approve(world, w, _row(w))
    assert w.published and w.status == "pending"

    w.fail_at, w.fail_named = None, "list-principals"
    _approve(world, w, _row(w))

    assert w.published and w.granted, _describe(w)
    w.fail_named = None
    kind, reply = _approve(world, w, _row(w))
    assert w.status == "approved", f"{kind} {reply!r}; {_describe(w)}"


def test_a_retry_after_the_published_pull_request_was_merged_records_it_and_keeps_the_principal(world):
    w = World(fail_at=10)  # the pull request is open and the request is not recorded
    _approve(world, w, _row(w))
    assert w.published and w.status == "pending"
    w.fail_at = None
    w.pr_open, w.merged = False, True  # merged on GitHub: its rules are now the base's, and the branch has nothing ahead

    kind, reply = _approve(world, w, _row(w))

    assert w.status == "approved", f"{kind} {reply!r}; {_describe(w)}"
    assert w.granted, _describe(w)
    assert "already published" in reply


@pytest.mark.parametrize("merged", [False, True], ids=["open", "merged"])
@pytest.mark.parametrize(("fail_at", "mode"), _fault_points(), ids=lambda v: str(v))
def test_a_fault_in_the_retry_of_an_approval_that_was_published_never_takes_its_access_back(world, merged, fail_at, mode):
    w = World(fail_at=10)  # the pull request is open and the request is not recorded
    _approve(world, w, _row(w))
    assert w.published and w.status == "pending"
    if merged:
        w.pr_open, w.merged = False, True
    w.fail_at, w.n, w.fired, w.mode = fail_at, 0, None, mode

    kind, reply = _approve(world, w, _row(w))

    label = f"fault in {w.fired} ({mode}, {'merged' if merged else 'open'}): {kind} {reply!r}"
    assert w.granted, f"the access of a published rule was taken back after {label}: {_describe(w)}"
    assert merged or w.published or w.status == "approved", f"published rule lost after {label}: {_describe(w)}"

    w.fail_at = None
    kind, reply = _approve(world, w, _row(w))
    assert w.status == "approved", f"retry did not finish after {label}: {kind} {reply!r}; {_describe(w)}"
    assert w.granted, _describe(w)
