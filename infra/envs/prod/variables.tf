variable "region" {
  type    = string
  default = "ap-southeast-2"
}

variable "lambda_zip_path" {
  description = "scripts/build_lambda.sh の出力"
  type        = string
  default     = "../../../build/lambda.zip"
}

variable "secrets_kms_key_arn" {
  description = "bootstrap の出力 secrets_kms_key_arn。terraform.tfvars に書く"
  type        = string
}


variable "model_id" {
  type    = string
  default = "claude-opus-5"
}

variable "provider_name" {
  type    = string
  default = "anthropic"
}

variable "monthly_budget_usd" {
  type    = number
  default = 20
}

variable "amplify_existing_app_id" {
  description = <<-EOT
    既存の Amplify アプリ ID。このアカウントでは 2 個目のアプリを作れない
    ため（R-20）、dev のアプリを共有して prod は別ブランチを使う。

    アプリを自前で作れるようになったら null に戻す。
  EOT
  type        = string
  default     = null
}

variable "amplify_branch" {
  description = "prod 用のブランチ名。URL は https://<branch>.<appId>.amplifyapp.com"
  type        = string
  default     = "prod"
}
