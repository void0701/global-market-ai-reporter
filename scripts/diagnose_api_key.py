#!/usr/bin/env python3
"""Secrets Manager の Claude API キーを診断する.

**キーの値は一切表示しません。** 長さ・空白の有無・先頭の種別と、
API が返したステータスと本文だけを出します。

使い方:
    .venv/bin/python scripts/diagnose_api_key.py
    .venv/bin/python scripts/diagnose_api_key.py --secret-id <別のID>

なぜスクリプトにしたか（docs/13 §8 R-23）:
ストリーミング要求では SDK がレスポンス本体を読まずに閉じるため、
`Error code: 400` しか出ず原因が分からない。また複数行のコマンドを
ターミナルに貼ると、入力待ちが残っていた場合に混ざって壊れる。
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import urllib.error
import urllib.request

API_URL = "https://api.anthropic.com/v1/messages"
DEFAULT_SECRET = "s-and-p-prod-anthropic-api-key"


def fetch_secret(secret_id: str, profile: str) -> str:
    proc = subprocess.run(  # noqa: S603
        [
            "aws",
            "secretsmanager",
            "get-secret-value",
            "--secret-id",
            secret_id,
            "--query",
            "SecretString",
            "--output",
            "text",
            "--profile",
            profile,
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        err = proc.stderr.strip()
        if "explicit deny" in err:
            sys.exit(
                "シークレットを読めません（リソースポリシーの Deny）。\n"
                "  → R-21 の修正が未反映です。deploy-prod を再実行してください"
            )
        sys.exit(f"取得に失敗しました:\n{err}")
    return proc.stdout


def report_format(raw: str) -> str:
    """キーの形式を報告し、trim 後の値を返す（値は表示しない）."""
    key = raw.strip()
    lead = raw[: len(raw) - len(raw.lstrip())]
    trail = raw[len(raw.rstrip()) :]

    print("--- 保存されている値の形式 ---")
    print(f"  生の長さ   : {len(raw)}")
    print(f"  trim 後    : {len(key)}")
    print(f"  先頭の空白 : {[hex(ord(c)) for c in lead] or 'なし'}")
    print(f"  末尾の空白 : {[hex(ord(c)) for c in trail] or 'なし（CLI の改行は無害）'}")
    print(f"  種別       : {key[:11]!r}")

    if lead:
        print("  ⚠️ **先頭に空白があります。** 投入時に混入したものです")
    if key.startswith("sk-ant-usr"):
        print("  ⚠️ **ユーザースコープのキーです。** Lambda には API キー")
        print("     （sk-ant-api...）を使ってください")
    elif not key.startswith("sk-ant-api"):
        print("  ⚠️ 想定と異なる接頭辞です")
    if not 95 <= len(key) <= 125:
        print(f"  ⚠️ 長さが想定外です（通常 105〜115 文字）: {len(key)}")
    print()
    return key


def probe(key: str, model: str) -> None:
    payload = {
        "model": model,
        "max_tokens": 16,
        "messages": [{"role": "user", "content": "hi"}],
    }
    request = urllib.request.Request(  # noqa: S310 - 固定の https URL
        API_URL,
        data=json.dumps(payload).encode(),
        headers={
            "x-api-key": key,
            "anthropic-version": "2023-06-01",
            "content-type": "application/json",
        },
    )
    print(f"--- API 疎通（model={model}） ---")
    try:
        with urllib.request.urlopen(request, timeout=30) as resp:  # noqa: S310
            print(f"  HTTP {resp.status}")
            print("  ✅ キーは有効で、残高もあります")
            print("     → Lambda が失敗するなら原因は別（保存値の空白など）")
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", "replace")
        print(f"  HTTP {exc.code}")
        print(f"  本文: {body[:800]}")
        print()
        _advise(exc.code, body)
    except Exception as exc:  # noqa: BLE001 - ネットワーク障害も報告対象
        print(f"  通信エラー: {type(exc).__name__}: {exc}")


def _advise(status: int, body: str) -> None:
    lowered = body.lower()
    print("--- 判定 ---")
    if "credit balance" in lowered or "insufficient" in lowered:
        print("  **残高不足**です。")
        print("  → https://platform.claude.com/settings/billing")
        print("     クレジットを追加し、自動リロードを有効にしてください")
    elif "invalid x-api-key" in lowered or status in (401, 403):
        print("  **キーが無効**です。")
        print("  → https://platform.claude.com/settings/keys で再発行し、")
        print("     投入し直してください")
    elif "not_found" in lowered:
        print("  **そのキーでこのモデルが使えません。**")
        print("  → settings.toml の model_id を見直してください")
    elif not body.strip():
        print("  本文が空です。**ヘッダが壊れている**可能性が高く、")
        print("  保存値に空白や改行が混入していると起こります。")
        print("  → 上の「先頭の空白」を確認し、入れ直してください")
    else:
        print("  上の本文を確認してください。")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--secret-id", default=DEFAULT_SECRET)
    parser.add_argument("--profile", default="terraform")
    parser.add_argument("--model", default="claude-opus-5")
    args = parser.parse_args()

    raw = fetch_secret(args.secret_id, args.profile)
    key = report_format(raw)
    if not key:
        sys.exit("シークレットが空です")
    probe(key, args.model)
    return 0


if __name__ == "__main__":
    sys.exit(main())
