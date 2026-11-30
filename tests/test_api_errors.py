"""API エラーの本文が例外メッセージに残るか（docs/13 §8 R-23）.

SDK の ``APIStatusError`` を ``str()`` すると ``Error code: 400`` しか出ず、
**原因（残高不足・モデル未許可・キー無効）が分からない**。実機で詰まった。
"""

from __future__ import annotations

from market_report.analysis.client import BedrockAnalysisError, _with_api_detail


class FakeApiError(Exception):
    """anthropic の APIStatusError の最小スタブ."""

    def __init__(self, status_code: int, body: object, message: str = ""):
        super().__init__(f"Error code: {status_code}")
        self.status_code = status_code
        self.body = body
        self.message = message


def test_credit_shortage_gets_an_actionable_hint():
    exc = FakeApiError(
        400,
        {
            "type": "error",
            "error": {
                "type": "invalid_request_error",
                "message": "Your credit balance is too low to access the API",
            },
        },
    )
    out = _with_api_detail(exc)
    assert isinstance(out, BedrockAnalysisError)
    assert "credit balance is too low" in str(out)
    assert "Billing" in str(out)


def test_invalid_key_points_at_the_keys_page():
    exc = FakeApiError(401, {"error": {"message": "invalid x-api-key"}})
    out = str(_with_api_detail(exc))
    assert "401" in out
    assert "invalid x-api-key" in out
    assert "settings/keys" in out


def test_unknown_model_points_at_the_model_setting():
    exc = FakeApiError(404, {"error": {"message": "model: claude-nope not_found"}})
    out = str(_with_api_detail(exc))
    assert "BEDROCK_MODEL_ID" in out


def test_body_without_error_key_is_still_shown():
    exc = FakeApiError(400, {"something": "else"})
    assert "something" in str(_with_api_detail(exc))


def test_falls_back_to_message_attribute():
    exc = FakeApiError(500, None, message="internal")
    assert "internal" in str(_with_api_detail(exc))


def test_non_api_exception_is_returned_unchanged():
    """ステータスコードを持たない例外は包まない（原因を隠さないため）."""
    exc = ValueError("まったく別のエラー")
    assert _with_api_detail(exc) is exc
