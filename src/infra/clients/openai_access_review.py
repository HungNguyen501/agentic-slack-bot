"""The review model behind the reviewer notes of a data access request: a plain chat call in JSON mode, given no tools."""
import json
import logging

from openai import OpenAIError

from domain.access_control.configs import AccessControlConfigs
from domain.access_control.errors import CheckUnavailableError
from infra.clients import openai_client
from infra.clients.access_control_lookups import within
from shared.configs import Configs

log = logging.getLogger("infra.clients.openai_access_review")


def review_answer(instructions: str, request_json: str, timeout: float) -> dict:
    """Ask the review model about one submission and return its JSON answer, waiting at most `timeout` seconds in all (the call is not retried).

    The SDK's timeout bounds each wait of the HTTP request, not the call: a response that keeps trickling in could outlast it, and the submission
    job records nothing until its lookups are done. The call therefore also runs under an overall wall-clock deadline (`within`).

    Raises:
        CheckUnavailableError: The call failed or timed out, or the answer was not a JSON object. The note then says it could not check.
    """
    try:
        result = within(
            timeout,
            "review model",
            lambda: openai_client.chat_completion_with_usage(
                [{"role": "system", "content": instructions}, {"role": "user", "content": request_json}],
                model=Configs.REVIEW_MODEL,
                reasoning_effort="low",
                max_completion_tokens=AccessControlConfigs.REVIEW_MAX_OUTPUT_TOKENS,
                json_object=True,
                timeout=timeout,
                # With the SDK's own retries the timeout would apply to each attempt.
                max_retries=0,
            ),
        )
    except OpenAIError as exc:
        raise CheckUnavailableError(f"review model: {exc.__class__.__name__}") from exc
    log.info("access review prompt_tokens=%d completion_tokens=%d", result.prompt_tokens, result.completion_tokens)
    try:
        answer = json.loads(result.text)
    except ValueError as exc:
        raise CheckUnavailableError("review model: the answer was not JSON (it may have been cut off)") from exc
    if not isinstance(answer, dict):
        raise CheckUnavailableError("review model: the answer was not a JSON object")
    return answer
