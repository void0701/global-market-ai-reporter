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


class FakeResponse:
    """httpx.Response の最小スタブ。ストリーミングで未読の状態を再現する."""

    def __init__(self, text: str, *, readable: bool = True):
        self._text = text
        self._read = False
        self._readable = readable
        self.reads = 0

    def read(self) -> None:
        self.reads += 1
        if not self._readable:
            raise RuntimeError("ResponseNotRead")
        self._read = True

    @property
    def text(self) -> str:
        if not self._read and self._readable:
            raise RuntimeError("ResponseNotRead")
        return self._text


class FakeStreamError(Exception):
    """ストリーミング時の APIStatusError。body は None になる."""

    def __init__(self, status_code: int, response: FakeResponse):
        super().__init__(f"Error code: {status_code}")
        self.status_code = status_code
        self.body = None
        self.message = f"Error code: {status_code}"
        self.response = response


def test_streaming_error_reads_the_response_body():
    """body が None でもレスポンスを読んで原因を出す（R-23 の本体）."""
    resp = FakeResponse(
        '{"type":"error","error":{"type":"invalid_request_error",'
        '"message":"Your credit balance is too low to access the API"}}'
    )
    out = str(_with_api_detail(FakeStreamError(400, resp)))
    assert "credit balance is too low" in out
    assert "Billing" in out
    assert resp.reads == 1


def test_non_json_response_body_is_shown_as_text():
    resp = FakeResponse("upstream timeout")
    out = str(_with_api_detail(FakeStreamError(502, resp)))
    assert "upstream timeout" in out


def test_unreadable_response_does_not_raise():
    """読めなくても例外にせず、情報が無いことが分かる形にする."""
    resp = FakeResponse("", readable=False)
    out = str(_with_api_detail(FakeStreamError(400, resp)))
    assert "400" in out
    assert "(本文なし)" in out


def test_error_code_only_message_is_not_echoed_as_detail():
    """`Error code: 400` を本文として出すと原因が分からず紛らわしい."""
    exc = FakeApiError(400, None, message="Error code: 400")
    assert "(本文なし)" in str(_with_api_detail(exc))
