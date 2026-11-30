#!/usr/bin/env python3
"""Claude API キーを Secrets Manager に投入する.

シェルのワンライナーで投入すると事故が起きやすいため、スクリプトにした
（docs/13 §8 R-23 / A-192）。実際に起きた事故:

- `printf '%s' 'sk-ant-...'` と書いて **ヒストリにキーが残った**
- `read -rs` にプロンプトが無く**入力待ちで固まった**。さらにその残留入力が
  次のコマンドに混ざって壊れた
- 貼り付け時に**先頭へ空白が混入**し、HTTP ヘッダが壊れて本文なしの 400 に
  なった

このスクリプトは:

- `getpass` で読むので**画面にもヒストリにも出ない**
- **空白をすべて除去**してから保存する
- 形式を検査し、おかしければ投入前に止める
- 値は一度も表示しない

使い方:
    .venv/bin/python scripts/set_api_key.py
"""

from __future__ import annotations

import argparse
import getpass
import re
import subprocess
import sys
import tempfile
from pathlib import Path

DEFAULT_SECRET = "s-and-p-prod-anthropic-api-key"


def main() -> int:
    parser = argparse.ArgumentParser(description="API キーを Secrets Manager に投入する")
    parser.add_argument("--secret-id", default=DEFAULT_SECRET)
    parser.add_argument("--profile", default="terraform")
    args = parser.parse_args()

    print(f"投入先: {args.secret_id}（プロファイル {args.profile}）")
    print("キーは画面にも履歴にも表示されません。貼り付けて Enter を押してください。")
    raw = getpass.getpass("API キー: ")

    # 貼り付け時に混入する空白・改行をすべて落とす
    key = re.sub(r"\s+", "", raw)
    if not key:
        sys.exit("入力が空です。中止しました")

    removed = len(raw) - len(key)
    print(f"\n長さ: {len(key)} 文字（空白を {removed} 文字除去）")
    print(f"種別: {key[:11]!r}")

    if key.startswith("sk-ant-usr"):
        sys.exit(
            "ユーザースコープのキーです。Lambda には API キー（sk-ant-api...）を"
            "使ってください:\n  https://platform.claude.com/settings/keys"
        )
    if not key.startswith("sk-ant-"):
        sys.exit("接頭辞が sk-ant- ではありません。貼り付けを確認してください")
    if not 95 <= len(key) <= 125:
        sys.exit(f"長さが想定外です（通常 105〜115 文字）: {len(key)}")

    # 一時ファイル経由で渡す。コマンドライン引数にするとプロセス一覧から見える
    tmp = Path(tempfile.mkdtemp(prefix="apikey-")) / "key.txt"
    try:
        tmp.write_text(key, encoding="utf-8")
        tmp.chmod(0o600)
        proc = subprocess.run(  # noqa: S603
            [
                "aws",
                "secretsmanager",
                "put-secret-value",
                "--secret-id",
                args.secret_id,
                "--secret-string",
                f"file://{tmp}",
                "--profile",
                args.profile,
                "--query",
                "VersionId",
                "--output",
                "text",
            ],
            capture_output=True,
            text=True,
            check=False,
        )
    finally:
        # 失敗しても必ず消す
        tmp.unlink(missing_ok=True)
        tmp.parent.rmdir()

    if proc.returncode != 0:
        sys.exit(f"投入に失敗しました:\n{proc.stderr.strip()}")

    print(f"✅ 投入しました（VersionId {proc.stdout.strip()}）")
    print("\n次: .venv/bin/python scripts/diagnose_api_key.py で疎通を確認")
    return 0


if __name__ == "__main__":
    sys.exit(main())
