"""Bedrock クライアント.

``bedrock-mantle`` エンドポイント（Messages API 互換）を ``AnthropicBedrockMantle``
経由で使う（docs/02 §1）。旧 ``bedrock-runtime`` の ``InvokeModel`` は使わない。

* ``thinking`` は渡さない — Opus 5 は adaptive thinking が既定 ON。
  旧式の ``budget_tokens`` 指定は 400 になる（docs/02）。
* ``temperature`` 等のサンプリングパラメータは使えない（400）。
* ``thinking.display="summarized"`` を指定して推論要約を保存する。
  **課金は display 設定によらず同一**のため追加コストはない（docs/11 §3）。
"""

from __future__ import annotations

import json
import logging
import time
from dataclasses import dataclass
from typing import Any, TypeVar

from pydantic import BaseModel, ValidationError

from ..utils import logging as log
from ..utils.text import sha1

logger = logging.getLogger(__name__)

T = TypeVar("T", bound=BaseModel)

# ファーストパーティの参考単価（USD / 1M トークン）。
# Amazon Bedrock は AWS の別料金体系であり実単価は要確認（docs/03）。
PRICING: dict[str, tuple[float, float]] = {
    # Claude API（ファーストパーティ）
    "claude-opus-5": (5.0, 25.0),
    "claude-opus-4-8": (5.0, 25.0),
    "claude-sonnet-5": (2.0, 10.0),
    "claude-haiku-4-5": (1.0, 5.0),
    "claude-fable-5-1": (10.0, 50.0),
    # Amazon Bedrock（参考値。実単価は AWS の料金体系）
    "anthropic.claude-opus-5": (5.0, 25.0),
    "anthropic.claude-opus-5-5": (5.0, 25.0),
    "anthropic.claude-opus-4-8": (5.0, 25.0),
    "anthropic.claude-sonnet-5": (2.0, 10.0),
    "anthropic.claude-sonnet-5-5": (2.0, 10.0),
    "anthropic.claude-haiku-4-5": (1.0, 5.0),
    "anthropic.claude-fable-5-1": (10.0, 50.0),
}
_DEFAULT_PRICE = (5.0, 25.0)


def estimate_cost(model: str, input_tokens: int, output_tokens: int) -> float:
    inp, out = PRICING.get(model, _DEFAULT_PRICE)
    return round(input_tokens * inp / 1_000_000 + output_tokens * out / 1_000_000, 6)


@dataclass
class LlmResult:
    parsed: BaseModel
    content_raw: str
    thinking_summary: str
    stop_reason: str | None
    input_tokens: int
    output_tokens: int
    latency_ms: int
    cost_usd: float
    schema_hash: str


class BedrockAnalysisError(RuntimeError):
    """解析呼び出しが最終的に失敗した."""


def _detail_from_body(body: object) -> str:
    """``APIStatusError.body`` から人間が読める説明を取り出す."""
    if isinstance(body, dict):
        inner = body.get("error")
        if isinstance(inner, dict):
            return str(inner.get("message") or inner)
        return str(body)
    if isinstance(body, str) and body.strip():
        return body.strip()
    return ""


def _detail_from_response(response: object) -> str:
    """HTTP レスポンス本体を読んで説明を取り出す.

    ストリーミング要求では SDK が本体を読まずに閉じるため、ここで読む。
    読めない / JSON でない場合は素のテキストを返す。
    """
    if response is None:
        return ""
    try:
        reader = getattr(response, "read", None)
        if callable(reader):
            reader()
    except Exception:  # noqa: BLE001 - 読めなければ諦める
        pass
    text = ""
    try:
        text = str(getattr(response, "text", "") or "").strip()
    except Exception:  # noqa: BLE001 - 同上
        return ""
    if not text:
        return ""
    try:
        return _detail_from_body(json.loads(text)) or text[:500]
    except ValueError:
        return text[:500]


def _with_api_detail(exc: Exception) -> Exception:
    """API エラーの本文を例外メッセージに畳み込む.

    SDK の ``APIStatusError`` を ``str()`` すると **``Error code: 400`` しか
    出ず、原因（残高不足・モデル未許可・パラメータ不正など）が分からない**
    （docs/13 §8 R-23 で実際に詰まった）。本文を必ず残す。
    """
    status = getattr(exc, "status_code", None)
    if status is None:
        return exc

    detail = _detail_from_body(getattr(exc, "body", None))
    if not detail:
        # > ### ストリーミングでは body が空になる
        # >
        # > SDK の `_make_status_error_from_response` は、レスポンスが
        # > **閉じられていて未消費**の場合に `body = None` とし、
        # > メッセージを `Error code: 400` だけにする。ストリーミング要求では
        # > これに該当するため、**レスポンス本体を自分で読む**必要がある
        # > （docs/13 §8 R-23）。
        detail = _detail_from_response(getattr(exc, "response", None))
    if not detail:
        message = str(getattr(exc, "message", "") or "")
        # "Error code: 400" しか入っていない場合は情報が無いので空扱いにする
        detail = "" if message.startswith("Error code:") else message

    hint = ""
    lowered = detail.lower()
    if "credit balance" in lowered or "insufficient" in lowered:
        hint = (
            "\n→ Claude Console の Billing でクレジットを追加し、"
            "自動リロードを有効にしてください: "
            "https://platform.claude.com/settings/billing"
        )
    elif "not_found" in lowered or "model" in lowered and "not" in lowered:
        hint = (
            "\n→ モデル ID がこのキーで使えるか確認してください（settings.toml / BEDROCK_MODEL_ID）"
        )
    elif status in (401, 403):
        hint = "\n→ API キーが有効か確認してください: https://platform.claude.com/settings/keys"

    return BedrockAnalysisError(f"API エラー {status}: {detail or '(本文なし)'}{hint}")


class CredentialsError(RuntimeError):
    """AWS 認証情報を解決できない（セットアップ未完了）."""


CREDENTIALS_HELP = """認証情報を解決できませんでした。

provider = "anthropic"（Claude API 直接・既定）の場合、次のいずれか:

  1. ant CLI でログイン（推奨）
       brew install anthropics/tap/ant
       ant auth login

  2. API キー
       export ANTHROPIC_API_KEY='sk-ant-...'
       （https://platform.claude.com/settings/keys で発行）

provider = "bedrock"（Amazon Bedrock）の場合:

       export AWS_BEARER_TOKEN_BEDROCK='<Bedrock コンソールで発行したキー>'
       export AWS_REGION=<リージョン>

  ※ Bedrock で Claude を使うにはモデルアクセスの付与が必要です。
     状態確認: .venv/bin/python scripts/probe_bedrock.py

AWS を使わずにパイプラインを検証するには --dry-run を付けてください（無料）:
  market-report run --dry-run"""


def dereference_schema(schema: dict[str, Any]) -> dict[str, Any]:
    """``$defs`` / ``$ref`` を展開する.

    ``messages.parse`` が使えない環境で ``output_config.format`` に
    生スキーマを渡すときのフォールバック用。
    """
    defs = schema.get("$defs", {})

    def walk(node: Any) -> Any:
        if isinstance(node, dict):
            ref = node.get("$ref")
            if isinstance(ref, str) and ref.startswith("#/$defs/"):
                target = defs.get(ref.split("/")[-1], {})
                merged = {k: v for k, v in node.items() if k != "$ref"}
                return walk({**target, **merged})
            return {k: walk(v) for k, v in node.items() if k != "$defs"}
        if isinstance(node, list):
            return [walk(v) for v in node]
        return node

    out = walk(schema)
    out.pop("$defs", None)
    return out


class BedrockAnalyzer:
    """構造化出力で 1 回の解析を行う.

    ``provider`` で呼び出し先を切り替える。どちらも Messages API なので、
    クライアントの生成以外は共通のコードで動く。

    * ``anthropic`` — Claude API を直接呼ぶ（既定）
    * ``bedrock``   — Amazon Bedrock の ``bedrock-mantle`` エンドポイント
    """

    def __init__(
        self,
        model: str,
        region: str,
        max_tokens: int,
        thinking_display: str,
        provider: str = "anthropic",
    ):
        self.model = model
        self.region = region
        self.max_tokens = max_tokens
        self.thinking_display = thinking_display
        self.provider = provider
        self._client: Any | None = None

    @property
    def client(self) -> Any:
        if self._client is None:
            try:
                if self.provider == "bedrock":
                    from anthropic import AnthropicBedrockMantle

                    self._client = AnthropicBedrockMantle(aws_region=self.region)
                else:
                    from anthropic import Anthropic

                    # 認証情報は SDK が解決する（ANTHROPIC_API_KEY → ant CLI の
                    # プロファイル）。ここで環境変数の有無を先読みすると、
                    # `ant auth login` 済みの環境を誤って弾いてしまう。
                    self._client = Anthropic()
            except (RuntimeError, ValueError) as exc:
                raise CredentialsError(CREDENTIALS_HELP) from exc
        return self._client

    def _thinking(self) -> dict[str, str]:
        # type だけ指定し budget_tokens は渡さない（現世代では 400）
        return {"type": "adaptive", "display": self.thinking_display}

    def run(self, system: str, user: str, output_model: type[T]) -> LlmResult:
        schema = output_model.model_json_schema()
        schema_hash = sha1(json.dumps(schema, sort_keys=True, ensure_ascii=False))
        started = time.perf_counter()

        client = self.client
        common = {
            "model": self.model,
            "max_tokens": self.max_tokens,
            "system": system,
            "messages": [{"role": "user", "content": user}],
            "thinking": self._thinking(),
        }
        try:
            # ストリーミングを使う理由: 非ストリーミングは max_tokens が約 21,333 を
            # 超えると SDK が ValueError で拒否する（10 分の HTTP タイムアウト対策）。
            # 日本語レポート + 思考トークンで 15K 前後になりうるため、余裕を持った
            # max_tokens を使えるストリーミングを既定とする。
            with client.messages.stream(output_format=output_model, **common) as stream:
                message = stream.get_final_message()
            parsed = getattr(message, "parsed_output", None)
        except (AttributeError, TypeError) as exc:
            # 構造化出力つきストリーミングが使えない場合のフォールバック（docs/00 E-2）
            log.warn(logger, "stream+output_format が使えないため代替経路", error=str(exc))
            with client.messages.stream(
                output_config={
                    "format": {"type": "json_schema", "schema": dereference_schema(schema)}
                },
                **common,
            ) as stream:
                message = stream.get_final_message()
            parsed = None
        except RuntimeError as exc:
            if "credential" in str(exc).lower():
                raise CredentialsError(CREDENTIALS_HELP) from exc
            raise
        except Exception as exc:  # noqa: BLE001 - API エラーの本文を必ず残す
            raise _with_api_detail(exc) from exc

        latency_ms = int((time.perf_counter() - started) * 1000)
        text_blocks: list[str] = []
        thinking_parts: list[str] = []
        for block in message.content:
            btype = getattr(block, "type", "")
            if btype == "text":
                text_blocks.append(getattr(block, "text", "") or "")
            elif btype == "thinking":
                thinking_parts.append(getattr(block, "thinking", "") or "")
        content_raw = "".join(text_blocks)

        stop_reason = getattr(message, "stop_reason", None)
        if stop_reason == "refusal":
            details = getattr(message, "stop_details", None)
            raise BedrockAnalysisError(f"モデルが応答を拒否しました: {details}")
        if stop_reason == "max_tokens":
            raise BedrockAnalysisError(
                f"max_tokens({self.max_tokens}) に達して出力が途切れました。"
                "settings.toml の bedrock.max_tokens を増やしてください"
            )

        if parsed is None:
            try:
                parsed = output_model.model_validate_json(content_raw)
            except ValidationError as exc:
                raise BedrockAnalysisError(f"構造化出力の検証に失敗: {exc}") from exc

        usage = getattr(message, "usage", None)
        inp = int(getattr(usage, "input_tokens", 0) or 0)
        out = int(getattr(usage, "output_tokens", 0) or 0)
        cost = estimate_cost(self.model, inp, out)

        log.info(
            logger,
            "Bedrock 解析完了",
            model=self.model,
            input_tokens=inp,
            output_tokens=out,
            latency_ms=latency_ms,
            estimated_cost_usd=cost,
            stop_reason=stop_reason,
        )
        return LlmResult(
            parsed=parsed,
            content_raw=content_raw or parsed.model_dump_json(),
            thinking_summary="\n\n".join(p for p in thinking_parts if p),
            stop_reason=stop_reason,
            input_tokens=inp,
            output_tokens=out,
            latency_ms=latency_ms,
            cost_usd=cost,
            schema_hash=schema_hash,
        )
