# prod の設定例。実値を書いた terraform.tfvars は .gitignore 済み（A-145）。
#
#   cp example.tfvars terraform.tfvars  して値を埋める

# bootstrap の出力 `secrets_kms_key_arn`
secrets_kms_key_arn = "arn:aws:kms:ap-southeast-2:000000000000:key/00000000-0000-0000-0000-000000000000"

# `aws sts get-caller-identity --query Arn --output text` の
# assumed-role/<ここ>/<セッション名> の部分（ARN ではなくロール名）
admin_role_name = "AccountFullAccessRole"

# モデル差し替えはこの 1 行（docs/06 §6-1）
model_id      = "claude-opus-5"
provider_name = "anthropic"

monthly_budget_usd = 20

# このアカウントでは 2 個目の Amplify アプリを作れない（R-20）。
# dev のアプリ ID を入れると、prod は別ブランチだけを作る。
# 自前でアプリを作れるようになったらこの行を消す。
amplify_existing_app_id = "d1n0lq42v7heub"
amplify_branch          = "prod"
