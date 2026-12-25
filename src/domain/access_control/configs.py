import re

from shared.configs import AgentConfigs


class AccessControlConfigs:
    """Every constant of the data access flow: form and Slack limits, the repo paths and PR template of the access-control PR, and the
    patterns and wording it matches and posts."""

    # Matches a UUID anywhere after the leading approve/reject keyword, so phrasing like
    # "approve data access request ID=<uuid>" or "approve: <uuid>" works, not just the exact
    # `approve <uuid>` form we ask for in the review message.
    REQUEST_ID_RE = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", re.IGNORECASE)

    ACCESS_REQUEST_POSTED_MESSAGE = (
        "Click below to fill out a data access request. "
        f"This link expires in {int(AgentConfigs.ACCESS_REQUEST_BUTTON_TTL_SECONDS / 60)} minutes."
    )

    # Names of the synced_datasets (see service/dataset_sync.py) the form reads.
    LOCATIONS_DATASET = "store_locations"
    TAGS_DATASET = "row_filter_tags"

    # Slack's limits on select menus: 100 options per select and per option group, 100 option groups, 150 characters in an
    # option's value (the part submitted, which identifies the access requested, so it is never shortened) and 75 in a group label.
    SLACK_MAX_OPTIONS = 100
    SLACK_MAX_GROUPS = 100
    SLACK_MAX_VALUE_LENGTH = 150
    SLACK_MAX_LABEL_LENGTH = 75

    # Slack allows 75 characters of option text and of an option group's label.
    OPTION_TEXT_MAX = 75

    # What the data access form accepts as an email: a plain address, so a stray character such as the ")" of a pasted "(name@x.com)" is refused
    # instead of becoming the name of a service principal. The last label may hold digits (service principal emails end in `@svc.100xteam`) but
    # needs a letter, so an all-numeric ending such as an IP address is still refused.
    FORM_EMAIL_PATTERN = re.compile(r"^[A-Za-z0-9._+-]+@(?:[A-Za-z0-9-]+\.)+(?=[A-Za-z0-9]*[A-Za-z])[A-Za-z0-9]{2,}$")

    # A Linear ticket id: a team key (letters and digits, starting with a letter) and a number; spaces around the dash are tolerated.
    TICKET_ID_PATTERN = re.compile(r"^\s*([A-Za-z][A-Za-z0-9]{1,9})\s*-\s*([0-9]{1,9})\s*$")
    TICKET_ID_ERROR = "Enter a Linear ticket id such as CENG-1689."

    # The advisory notes under each request of the review summary (see service/access_control/submission.py). A note never blocks a decision.
    NOTE_CHECK_TIMEOUT_SECONDS = 20.0
    # The submission job has a 120 s limit and records nothing until the lookups are done. All the advisory lookups (the rules, the groups, the
    # synced rows, the review) share this much time from the start of the submission's lookups, principal lookup included; each gets what is left
    # up to its own limit, and one that would get less than the minimum is skipped ("could not check"). The rest is for recording and Slack.
    NOTE_LOOKUPS_DEADLINE_SECONDS = 70.0
    NOTE_LOOKUP_MIN_SECONDS = 2.0
    NOTE_SERVICE_PRINCIPAL_EXISTS = "service principal `{name}` already exists"
    NOTE_SERVICE_PRINCIPAL_INACTIVE = ":warning: service principal `{name}` exists but is inactive (for example after a cancel); approving will reactivate it"
    NOTE_SERVICE_PRINCIPAL_NEW = "service principal `{name}` will be created on approval"
    NOTE_RULE_EXISTING = "already has an access rule on the base branch (the pull request will say Existing)"
    NOTE_RULE_NEW = "no access rule yet (the pull request will say New)"
    NOTE_GROUP_MISSING = ":warning: group `{group}` does not exist in the workspace and will be skipped on approval"
    NOTE_COULD_NOT_CHECK = "could not check {what}"

    # The AI review of a submission's requests (see service/access_control/request_review.py): what to look for is the text of the agent skill
    # named here, which an operator edits and syncs, so the checks change without a deploy. Everything else is a bound on what the model may read
    # and write; the note lines carry the notes' wording.
    REVIEW_SKILL = "access-request-review"
    REVIEW_TIMEOUT_SECONDS = 30.0
    REVIEW_MAX_OUTPUT_TOKENS = 2000
    REVIEW_MAX_NOTES = 6
    REVIEW_NOTE_MAX_CHARS = 300
    REVIEW_PERSON_RULES_MAX = 20
    REVIEW_COMPANY_RULES_MAX = 40
    NOTE_REVIEW = ":mag: {note}"
    NOTE_REVIEW_NONE = ":mag: the automated review found nothing unusual"

    # The Linear ticket of a request. Its text is compared by its own model call, which can only answer with the codes below; the sentences
    # are written here, so nothing written in the ticket can reach the thread.
    TICKET_INSTRUCTIONS_FENCE = re.compile(r"^```ticket-instructions[ \t]*\n(.*?)\n```[ \t]*$", re.DOTALL | re.MULTILINE)
    TICKET_URL_PATTERN = re.compile(r"https://linear\.app/[A-Za-z0-9_-]+/issue/[A-Z][A-Z0-9]{1,9}-[0-9]{1,9}")
    TICKET_TEXT_MAX = 6000
    TICKET_TEXT_CUT = " [cut]"
    TICKET_MISMATCHES = {
        "not_access": "the ticket does not look like a request for data access",
        "no_detail": "the ticket does not say which access is needed",
        "person": "the ticket does not name this person",
        "company": "the ticket names a different company",
        "value": "the ticket names different locations or markets",
        "groups_tags": "the groups or tags differ from what the ticket asks for",
        "principal_type": "the ticket asks for a different principal type (user or service principal)",
        "closed": "the ticket is already closed",
    }
    TICKET_LINK = "Ticket: {link}"
    TICKET_NOT_FOUND = ":warning: ticket `{ticket}` was not found in Linear"
    TICKET_NOT_ADMITTED = "ticket `{ticket}` was not read: you have no Linear access through this bot in this channel"
    TICKET_UNCHECKED = "could not check the Linear ticket"
    NOTE_TICKET_MISMATCH = ":ticket: {mismatch}"
    NOTE_TICKET_MATCH = ":ticket: no mismatch with the ticket found"

    # Cancelling an approved request (RFC-010): the two keywords, and what the preview and the replies say.
    CANCEL_WORD = "cancel"
    CONFIRM_WORD = "confirm"
    CANCEL_NEEDS_ID = "Please include the request id, e.g. `{command} <request_id>`."
    SEVERAL_REQUEST_IDS = "I found multiple request ids in that message — please send one request id at a time."
    CANCEL_NOT_FOUND = "No request found with id `{id}` in this thread."
    CANCEL_STILL_PENDING = "Request `{id}` is still pending, so there is nothing to undo: reply `reject {id}` to close it."
    CANCEL_ALREADY_CLOSED = "Request `{id}` is already {status} and can't be cancelled."
    CANCEL_NOT_REVIEWER = "You are not listed as a reviewer for this request."
    CANCEL_MERGED = (
        "Request `{id}` can't be cancelled: its pull request {pr_url} is already merged, so the change is live. "
        "Ask the data team to revoke it."
    )
    CANCEL_OTHER_PULL_REQUEST = (
        "Request `{id}` can't be cancelled yet: its pull request {pr_url} is not the open one on this ticket's branch, {open_url} is. "
        "Cancelling would edit or delete that pull request's branch. Approve or cancel through the pull request that is open, or ask the data team "
        "to repoint this request at it."
    )
    CANCEL_REPO_CHANGED = (
        "Request `{id}` can't be cancelled here: its pull request {pr_url} is not in `{repo}`, the repository the `data-platform-repo` skill names now. "
        "Restore the skill's `repo` value, or ask the data team to handle it."
    )
    CANCEL_RULE_NOT_REMOVABLE = (
        "Request `{id}` was not cancelled: its rule can't be taken off the branch of {pr_url} safely. The branch holds a rule for this person "
        "or values that the approval did not add (someone edited it), or the rules file the `data-platform-repo` skill names now is not on that branch "
        "(its `rules_path` changed since the approval). Nothing was changed. Fix the pull request by hand, then confirm again."
    )
    APPROVE_PR_BASE_CHANGED = (
        "Can't approve `{id}`: the open pull request {pr_url} of ticket `{ticket}` targets `{base}`, but the `data-platform-repo` skill names "
        "`{expected}` as the base branch now. Nothing was changed. Put the old base branch back, or close that pull request, and approve again."
    )
    APPROVE_BRANCH_BASE_CHANGED = (
        "Cannot approve `{id}`: ticket `{ticket}` has a branch that earlier requests were approved on against the base branch `{old}`, and the "
        "settings now name `{expected}`. A new pull request from that branch would carry the old base's commits along. Delete the ticket's branch on "
        "GitHub (its earlier pull request is merged) or use another ticket id, then approve again. Nothing was changed."
    )
    APPROVE_NOTHING_TO_CHANGE = (
        "Cannot approve `{id}`: everything it asks for is already in the rules file of `{base}` (or on the ticket's branch), so there is nothing to "
        "put in a pull request. Nothing was changed and the request is still pending. Reject it, or ask for something the rules do not hold yet."
    )
    APPROVE_RULES_UNREADABLE = (
        "Cannot approve `{id}`: the rules file `{path}` (on the ticket's branch, or on `{base}` when the ticket has none) has a rule for `{email}` "
        "whose `groups` or `tags` are not a list of texts, so an "
        "approval could not be taken back by a cancel. Fix that rule in the data-platform repository, then approve again. Nothing was changed."
    )
    APPROVE_RULES_NOT_EDITABLE = (
        "Cannot approve `{id}`: the rules file `{path}` (on the ticket's branch, or on `{base}` when the ticket has none) is not in a shape a rule can "
        "be added to or edited in (for example its rules are a flow list such as `rules: []`, or it ends with another key). Fix the file in the "
        "data-platform repository, then approve again. No pull request was opened and the request is still pending."
    )
    APPROVE_NOTHING_TO_CHANGE_PRINCIPAL = (
        "Cannot approve `{id}`: everything it asks for is already in the rules file and the principals snapshot of `{base}` (or on the ticket's branch), "
        "so there is nothing to put in a pull request. Nothing was written to GitHub and the request is still pending; the service principal and "
        "its groups are set up and stay as they are. Reject the request, or ask for something the rules do not hold yet."
    )
    APPROVE_BRANCH_GONE = (
        "Cannot approve `{id}`: request(s) {others} of ticket `{ticket}` were approved on a pull request that was closed without merging, and the "
        "ticket's branch is gone, so their rules are on no branch and a new pull request would not hold them. Cancel them (`cancel <id>`) and "
        "submit them again if the access is still wanted, then approve again. Nothing was changed."
    )
    APPROVE_BRANCH_RULES_MISSING = (
        "Cannot approve `{id}`: the branch of ticket `{ticket}` exists without `{path}`, the rules file the settings name (it was edited by hand, "
        "or the rules path changed since the branch was made). Delete the ticket's branch on GitHub or put the old path back, then approve "
        "again. Nothing was changed."
    )
    APPROVE_TICKET_SETTINGS_CHANGED = (
        "Can't approve `{id}`: request(s) {others} already on ticket `{ticket}` were approved under other `data-platform-repo` settings than the "
        "skill names now, and one ticket is one pull request edited under one set of settings. Nothing was changed. Put the old settings back, "
        "or finish or cancel those requests first, then approve again."
    )
    # Where the secret of a service principal goes (RFC-011): the key is the principal's display name, the value the JSON built from these fields
    # of Databricks's creation reply plus the three the bot adds. The Supabase pointer to the principal is a cache, so a connection to it gives up
    # after this long instead of holding an approval up.
    CREDENTIAL_SCOPE = "service-principal-credentials"
    CREDENTIAL_REPLY_FIELDS = ("id", "secret", "secret_hash", "status", "create_time", "update_time", "expire_time")
    PRINCIPAL_CACHE_CONNECT_TIMEOUT_SECONDS = 5
    # Set for the transaction of each pointer query (`set_config(..., true)`, not a startup option, which Supabase's pooler refuses), so a
    # query or a lock wait that hangs is cancelled and the caller carries on without the pointer.
    PRINCIPAL_CACHE_STATEMENT_TIMEOUT_MS = 5000
    PRINCIPAL_CACHE_LOCK_TIMEOUT_MS = 3000
    APPROVE_CREDENTIALS_NOT_STORED = (
        "Cannot approve `{id}`: the credentials of the service principal could not be stored in the Databricks secret scope `{scope}` ({detail}). "
        "The request is still pending and no pull request was opened. Check that the scope exists and the bot may write to it, then approve again."
    )
    APPROVE_ALREADY_MERGED = (
        "Request `{id}` approved by <@{approver}>. An earlier attempt had already published it and its pull request is merged: {url}\n"
        "Nothing more to merge; the change is on the base branch."
    )
    APPROVE_NOTHING_TO_CHANGE_DEACTIVATED = (
        "\nThe service principal this request had created or reactivated was deactivated again, so nothing stays usable while it is pending."
    )
    APPROVE_NOTHING_TO_CHANGE_KEPT = (
        "\n`{name}` stays active: another approved request uses the same service principal."
    )
    APPROVE_STILL_ACTIVE = (
        "\n:warning: `{name}` may still be active: the bot could not deactivate it after this failure. Deactivate it in Databricks if it should "
        "not be used yet."
    )
    APPROVE_GROUPS_REMOVED = "\nThe groups this attempt had added to `{name}` ({groups}) were taken off again."
    APPROVE_GROUPS_NOT_REMOVED = (
        "\n:warning: `{name}` is still a member of {groups}, which this attempt added and the bot could not take off. Remove it from them in "
        "Databricks if they should not apply while this request is pending."
    )
    APPROVE_GROUPS_ROLLBACK_FAILED = (
        "Request `{id}` stays pending: adding `{name}` to its groups failed part way, and the bot could not take it out of {groups} again. Remove "
        "it from them in Databricks, then approve again."
    )
    APPROVE_REACTIVATED_GROUPS = (
        "\n:warning: `{name}` was inactive and is active again; it is still a member of {kept} from earlier requests (cancelling a request leaves "
        "a principal's groups). Remove it from those in Databricks if they should not apply to this request."
    )
    APPROVE_OWNERSHIP_UNKNOWN = (
        "\n:warning: An earlier attempt to approve this request may have created or reactivated `{name}`, but the bot can't tell whether it was "
        "that attempt or someone else, so it will not count the principal as its own: cancelling this request later will leave it active. "
        "Deactivate it in Databricks by hand then, if it is not needed."
    )
    CANCEL_SETTINGS_UNKNOWN = (
        "Request `{id}` was not cancelled: the repository settings its approval of {pr_url} used were not recorded, so its rule can't be looked for "
        "with certainty. Nothing was changed. Take the rule off the pull request by hand."
    )
    CANCEL_SETTINGS_CHANGED = (
        "Request `{id}` was not cancelled: the `data-platform-repo` skill names another repository, branch or files than the approval of "
        "{pr_url} used, so its rule could be looked for in the wrong place. Nothing was changed. Put the old settings back and confirm again, "
        "or take the rule off the pull request by hand."
    )
    DECISION_BUSY = "Another approval or cancel for ticket `{ticket}` or for `{email}` is running. Nothing was changed; try again in a minute."
    CANCEL_ALREADY_DONE = "Request `{id}` was already cancelled."
    CANCEL_PREVIEW = "Cancelling request `{id}` would:\n{steps}\nNothing has changed yet. Reply `confirm cancel {id}` to do it."
    CANCEL_DONE = "Request `{id}` cancelled by <@{user}>. Steps taken:\n{steps}"
    CANCEL_RULE_REMOVE = "take what it added off the ticket's branch (its tags and groups that nothing else grants, and the whole rule when the rule is new)"
    CANCEL_RULE_KEEP = "leave its rule in place (everything it asked for is also granted by the base branch or by another approved request on the ticket)"
    CANCEL_PR_CLOSE = "close pull request {pr_url} (without merging) and delete its branch"
    CANCEL_PR_REFRESH = "refresh the description of pull request {pr_url} (other approved requests stay on it)"
    CANCEL_PR_CLOSED_ALREADY = "leave pull request {pr_url} as it is (already closed, not merged) and delete its leftover branch"
    CANCEL_PR_CLOSED_KEEP = "leave pull request {pr_url} as it is (already closed, not merged)"
    CANCEL_PR_MERGED_WITHOUT_RULE = (
        "leave pull request {pr_url} as it is (already merged, and what it merged does not hold this rule, so there is nothing to take back)"
    )
    CANCEL_PR_UNKNOWN = "change nothing on GitHub (no pull request is recorded for it)"
    CANCEL_PRINCIPAL_DEACTIVATE = (
        "deactivate service principal `{name}` (the bot created or reactivated it for a request for this email, and no other approved request needs it)"
    )
    CANCEL_PRINCIPAL_KEEP_NOT_PROVISIONED = (
        "keep service principal `{name}` active "
        "(the bot did not create or reactivate it for any request for this email, or those approvals predate cancelling and the record is not kept)"
    )
    CANCEL_PRINCIPAL_KEEP_NO_ID = "keep service principal `{name}` active (no principal id is recorded for this request, so there is nothing to deactivate)"
    CANCEL_PRINCIPAL_KEEP_NEEDED = "keep service principal `{name}` active (approved request(s) {ids} also need it)"

    # Built as explicit lines (rather than one raw triple-quoted block) so the two lines that end
    # in a literal trailing space in the source template don't trip our own trailing-whitespace lint.
    PR_TEMPLATE_LINES = [
        "> ⚠️ **If any part of this PR was written with AI/agent assistance**: review and",
        "> refactor it yourself first — dead code, leftover comments, overly defensive",
        "> error handling, unnecessary abstractions, inconsistent naming — before requesting",
        "> review. Don't push AI-generated slop and make a human clean it up for you.",
        "",
        "## Summary",
        "<!--- Add some bells and whistles for PR template. --->",
        "",
        "### Why",
        "<!--- Clearly define the issue or problem that your changes address. ",
        "Describe what is currently not working as expected or what feature is missing. --->",
        "",
        "### What",
        "<!--- Provide a high-level overview of what has been modified, added, or removed in the codebase. ",
        "This could include new features, bug fixes, refactoring efforts, or performance optimizations. --->",
        "",
        "### Solution",
        "<!--- Describe the architectural or design decisions you made while implementing the changes.",
        "Explain the thought process behind your approach and how it aligns with best practices or existing patterns in the codebase. --->",
        "",
        "## Types of Changes",
        "<!--- What types of changes does your code introduce? Put an `x` in all the boxes that apply --->",
        "- [ ] ❌ Breaking change (fix or feature that would cause existing functionality to not work as expected)",
        "- [ ] \U0001f680 New feature (non-breaking change which adds functionality)",
        "- [ ] \U0001f577 Bug fix (non-breaking change which fixes an issue)",
        "- [ ] \U0001f44f Performance optimization (non-breaking change which addresses a performance issue)",
        "- [ ] \U0001f6e0 Refactor (non-breaking change which does not change existing behavior or add new functionality)",
        "- [ ] \U0001f527 Chore (routine maintenance or tasks not affecting users)",
        "- [ ] \U0001f4d7 Library update (non-breaking change that will update one or more libraries to newer versions)",
        "- [ ] \U0001f4e6 Build (build system or external dependencies changes)",
        "- [ ] ⚙️ CI (CI/CD configuration and scripts)",
        "- [ ] \U0001f3d7 Infrastructure (infrastructure-related changes)",
        "- [ ] \U0001f5c2 Data governance (changes to data access, ownership, classification, or compliance)",
        "- [ ] ✅ Test (non-breaking change related to testing)",
        "- [ ] \U0001f4dd Documentation (non-breaking change that doesn't change code behavior, can skip testing)",
        "- [ ] ⏪ Revert (reverts a previous change)",
        "",
        "## Test Plan",
        "<!--- Please input steps on how to test this PR, including evidence in the form of captured images or videos. If this is not necessary, provide the reason why. --->",  # noqa: E501
        "",
        "## Related Issues",
        "<!---Add a reference section for management tickets, and relevant conversations.--->",
        "",
    ]
    PR_TEMPLATE = "\n".join(PR_TEMPLATE_LINES)

    WHAT_PLACEHOLDER = (
        "### What\n"
        "<!--- Provide a high-level overview of what has been modified, added, or removed in the codebase. \n"
        "This could include new features, bug fixes, refactoring efforts, or performance optimizations. --->"
    )
    GOVERNANCE_CHECKBOX = "- [ ] \U0001f5c2 Data governance (changes to data access, ownership, classification, or compliance)"

    SERVICE_PRINCIPAL_PREFIX = "svc-"  # the display name of a service principal is this and the email, unless the email already starts with it
    # What identifies a rule in rules_v2.yaml (in this order; the email is read ignoring case) and the two lists an approval adds to.
    RULE_KEY_FIELDS = ("display_name", "user_email", "principal", "filter_column", "allowed_value", "scope_column", "scope_value", "principal_type")
    RULE_VALUE_FIELDS = ("groups", "tags")
    RULES_KEY = "rules"  # the top-level key of a rules file whose list holds the rules
    YAML_NULL_TAG = "tag:yaml.org,2002:null"
    YAML_STR_TAG = "tag:yaml.org,2002:str"
    YAML_MERGE_TAG = "tag:yaml.org,2002:merge"
    # What an identity field that is a YAML null (`null`, `NULL`, `~`, or nothing) counts as in a rule's key: not a text any request names, so a
    # request for the text "null" is never the rule of a null, while two null rules (a base rule and its copy on a branch) still match each other.
    NULL_IDENTITY = "\x00null"
    RULE_PARSE_CACHE_SIZE = 4  # parsed rules texts kept (positions only, about 25 MB per MB of file): one cancel reads the same texts several times
    RULES_MAX_NESTING = 200  # a rules file is a flat list of rules; far deeper than this is not one

    # Where the data-platform repo, its base branch and the two files the flow edits are named: the `config` block of this agent skill
    # (`src/resources/skills/18_data_platform_repo.md`), read by code on every approval, cancel and note so a change needs a skill sync, not a deploy.
    REPO_SETTINGS_SKILL = "data-platform-repo"
    REPO_SETTINGS_FENCE = re.compile(r"^```config[ \t]*\n(.*?)\n```[ \t]*$", re.DOTALL | re.MULTILINE)
    REPO_SETTINGS_KEYS = ("repo", "base_branch", "rules_path", "service_principals_path")
    # The values go into GitHub API URLs, so each is checked: a name or a path may not climb out of its place.
    REPO_NAME_PATTERN = re.compile(r"^(?!\.{1,2}$)[A-Za-z0-9_.-]{1,100}$")
    REPO_REF_PATTERN = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_./-]{0,199}$")
    REPO_FILE_PATH_PATTERN = re.compile(r"^[A-Za-z0-9_-][A-Za-z0-9_./-]{0,299}$")
    REPO_SETTINGS_NOT_FOUND = "the `data-platform-repo` skill is not in the skills table (run the skills sync)"
    REPO_SETTINGS_NO_BLOCK = "the `data-platform-repo` skill has no ```config block"
    REPO_SETTINGS_BAD_LINE = "the `config` block of the `data-platform-repo` skill has a line that is not `key: value`: {line}"
    REPO_SETTINGS_UNKNOWN_KEY = "the `config` block of the `data-platform-repo` skill has an unknown key `{key}`"
    REPO_SETTINGS_MISSING_KEY = "the `config` block of the `data-platform-repo` skill has no `{key}`"
    REPO_SETTINGS_BAD_VALUE = "the `{key}` of the `data-platform-repo` skill is not usable: {value}"
    REPO_SETTINGS_SAME_PATH = "the `rules_path` and `service_principals_path` of the `data-platform-repo` skill are the same file: {path}"
    REPO_SETTINGS_UNAVAILABLE = (
        "I can't read the data platform repository settings: {reason}. Nothing was changed. "
        "Ask a bot admin to fix the `data-platform-repo` skill, then try again."
    )
