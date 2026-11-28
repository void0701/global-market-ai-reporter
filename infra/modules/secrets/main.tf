# secrets — Secrets Manager の「容器」だけを作る
#
# > ### ⚠️ 値は Terraform で管理しない（docs/06 §2-3 / A-33）
# >
# > `aws_secretsmanager_secret_version` を書くと **state ファイルに平文で
# > 記録される**。Secrets Manager を選んで強固にしたつもりが state 経由で
# > 漏れる、という本末転倒になる。
# >
# > 値の投入は人間が 1 回だけ AWS CLI から行う:
# >
# > ```bash
# > aws secretsmanager put-secret-value \
# >   --secret-id <このモジュールの出力 secret_id> \
# >   --secret-string "file://$HOME/anthropic-key.txt"
# > rm "$HOME/anthropic-key.txt"   # ← リポジトリ外に作り、投入後すぐ消す
# > ```
# >
# > **中身は素のキー文字列**（`sk-ant-...`）。JSON にすると引用符ごと
# > キーになり 401 になる（A-182）。`~` は AWS CLI が展開しないので
# > `$HOME` を使う。
# > ```
#
# **prod だけが呼ぶ。** dev にはシークレットを作らない（A-28 / A-140）。

terraform {
  required_version = ">= 1.10"
  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 6.0"
    }
  }
}

locals {
  name = "${var.project}-${var.env}-anthropic-api-key"
}

resource "aws_secretsmanager_secret" "anthropic" {
  name        = local.name
  description = "Claude API キー。値は手動投入する（Terraform では管理しない）"
  kms_key_id  = var.kms_key_arn

  # > ### ⚠️ 復旧猶予を 0 にする理由（docs/13 §8 R-19）
  # >
  # > 当初 7 日にしていたが、**セットアップ中にデッドロックを起こした**。
  # >
  # > 1. 作成は成功したが直後の読み戻しで権限不足になり apply が失敗
  # > 2. Terraform は中途半端に作られたリソースを「置き換え」対象にする
  # > 3. 次の apply が destroy → `DeleteSecret`（7 日の削除待機）
  # > 4. その名前は 7 日間再利用できず、create が
  # >    `You can't create this secret because a secret with this name is
  # >    already scheduled for deletion` で失敗
  # >
  # > **7 日の猶予がこの鍵を守るものは少ない。** 中身は再発行できる API
  # > キーであり、失っても Console で作り直して入れ直すだけ。一方で
  # > 名前のロックは**復旧を 7 日間ブロックする**実害がある。
  # >
  # > 誤削除への本当の防御は、CI に `DeleteSecret` を与えないことではなく
  # > **値を読めないこと**（A-175）と `prevent_destroy` 相当の運用規律。
  recovery_window_in_days = var.recovery_window_in_days
}

# > ### ⚠️ 「Lambda 以外を Deny」は条件式では正しく書けない（R-21）
# >
# > 当初は `ArnNotLike` に許可したいプリンシパルを並べて
# > 「どれにも一致しなければ Deny」を表そうとしたが、**IAM は単一値キーに
# > 複数の値を並べると OR で評価する**ため、意図と逆になる。
# >
# >     ArnNotLike: [Lambda, adminRole, adminSession*]
# >
# >     Lambda からの呼び出し
# >       → "adminRole に一致しない" が真 → 条件が真 → **Deny が発動**
# >
# > 実機で、例外に挙げたロール自身が `explicit deny in a resource-based
# > policy` で弾かれることを確認した。**この書き方では Lambda も読めない。**
# >
# > `NotPrincipal` + `Deny` なら表現できるが、AWS 自身が
# > 「Deny と同じ文で NotPrincipal を使うのは避けるよう強く推奨」している。
# > 本番稼働直前に挙動の怪しい構文を入れる判断はしない。
# >
# > ### 代わりに Allow だけを書く
# >
# > このアカウントで値を読みうるプリンシパルは 3 つしかない。
# >
# > | プリンシパル | 読めるか | 根拠 |
# > |---|---|---|
# > | Lambda 実行ロール | ✅ | 下の Allow + 自身の IAM ポリシー |
# > | CI のデプロイロール | ❌ | **ID ベースポリシーで明示的に Deny**（A-167）。条件を使わない単純な Deny なので確実に効く |
# > | 人間（運用者） | ✅ | 値を投入する当人。読めてよい |
# >
# > 4 つ目を作るには IAM ポリシーの付与が必要で、それができるのは運用者だけ。
# > あわせて **CMK を Secrets Manager 経由に限定**（A-175）している。

resource "aws_secretsmanager_secret_policy" "anthropic" {
  secret_arn = aws_secretsmanager_secret.anthropic.arn
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid       = "AllowLambdaRole"
        Effect    = "Allow"
        Principal = { AWS = var.reader_role_arn }
        Action    = "secretsmanager:GetSecretValue"
        Resource  = "*"
      },
    ]
  })
}
