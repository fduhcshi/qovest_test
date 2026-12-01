"""Account resource failures are operational blocks, not answer-quality failures."""

from ..models import EvalError


def message_billing_error(message: dict) -> str | None:
    if message.get("status") not in {"failed", "rejected", "canceled"}:
        return None
    metadata = message.get("metadata")
    metadata = metadata if isinstance(metadata, dict) else {}
    origin = metadata.get("originFailure")
    origin = origin if isinstance(origin, dict) else {}
    code = origin.get("code") or metadata.get("errorCode")
    if code == "billing_insufficient_credits" or code == "billing_account_quota_negative":
        return "credits_exhausted"
    if code == "billing_service_stopped" and origin.get("reason") == "credits_exhausted":
        return "credits_exhausted"
    if isinstance(code, str) and code.startswith("billing_"):
        return "billing_blocked"
    return None


def check_research_access(client) -> dict:
    state = client.request("GET", "/api/billing/access-state")
    balance = client.request("GET", "/api/billing/balance")
    if not isinstance(state, dict) or not isinstance(balance, dict):
        raise EvalError("billing_blocked", "无法核验积分服务状态，保留断点")
    if state.get("reason") == "credits_exhausted" or balance.get("surplusIsZero") is True:
        raise EvalError("credits_exhausted", "账号积分不足，暂停新任务并保留断点")
    if state.get("serviceState") in {"stopped", "suspended", "disabled", "blocked"} or state.get(
        "reason"
    ) in {"account_abnormal", "lifecycle_stopped", "initialization_pending"}:
        raise EvalError("billing_blocked", "积分服务当前不可用，暂停新任务并保留断点")
    return {
        "service_state": state.get("serviceState"),
        "balance_nonzero": balance.get("surplusIsZero") is False,
    }
