# prod — 本番（docs/06 §1-1）
#
# dev との差は 3 点（Scheduler 有効 / シークレットあり / 保持 30 日 + Budgets）。
#
# ## apply 後にやる手動作業（2 つとも人間が 1 回だけ）
#
# 1. **API キーの投入**（A-33。Terraform で管理すると state に平文で残る）
#
#    ```bash
#    aws secretsmanager put-secret-value \
#      --secret-id "$(terraform output -raw secret_id)" \
#      --secret-string "file://$HOME/anthropic-key.txt"
#    rm "$HOME/anthropic-key.txt"
#    ```
#
#    **中身は素のキー文字列**（sk-ant-...）。JSON にすると引用符ごとキーに
#    なり 401 になる（A-182）。`~` は AWS CLI が展開しないので $HOME を使う。
#    ```
#
# 2. **通知先の購読登録**（A-143。リポジトリが public なのでアドレスを置かない）
#
#    ```bash
#    aws sns subscribe \
#      --topic-arn "$(terraform output -raw alert_topic_arn)" \
#      --protocol email \
#      --notification-endpoint <あなたのアドレス>
#    ```
#    この後、届いた確認メールのリンクを開く。

data "aws_caller_identity" "current" {}

locals {
  project = "s-and-p"
  env     = "prod"
}

module "site" {
  source = "../../modules/site"

  project    = local.project
  env        = local.env
  account_id = data.aws_caller_identity.current.account_id

  # このアカウントでは 2 個目の Amplify アプリを作れない（R-20）。
  # dev のアプリを共有し、prod は別ブランチを使う
  existing_app_id = var.amplify_existing_app_id
  branch          = var.amplify_branch
}

module "pipeline" {
  source = "../../modules/pipeline"

  project    = local.project
  env        = local.env
  region     = var.region
  account_id = data.aws_caller_identity.current.account_id

  bucket             = module.site.bucket
  bucket_arn         = module.site.bucket_arn
  amplify_app_id     = module.site.amplify_app_id
  amplify_branch     = module.site.amplify_branch
  amplify_branch_arn = module.site.amplify_branch_arn

  lambda_zip_path = var.lambda_zip_path

  secret_arn          = module.secrets.secret_arn
  secrets_kms_key_arn = var.secrets_kms_key_arn

  schedules_enabled  = true
  log_retention_days = 30
  log_level          = "INFO"
  model_id           = var.model_id
  provider_name      = var.provider_name
  # AWS 分の想定は $2.80/月。その約 7 倍で止める（docs/13 §2）
  monthly_budget_usd = var.monthly_budget_usd
}

module "secrets" {
  source = "../../modules/secrets"

  project     = local.project
  env         = local.env
  account_id  = data.aws_caller_identity.current.account_id
  kms_key_arn = var.secrets_kms_key_arn

  # 値を読めるのは Lambda だけ。投入する人間だけが例外（docs/06 §3-1）
  reader_role_arn = module.pipeline.lambda_role_arn
  admin_role_name = var.admin_role_name
}
