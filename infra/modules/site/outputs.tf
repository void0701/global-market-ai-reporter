output "bucket" {
  value = aws_s3_bucket.data.id
}

output "bucket_arn" {
  value = aws_s3_bucket.data.arn
}

output "amplify_app_id" {
  value = local.app_id
}

output "amplify_branch_arn" {
  description = "Lambda の IAM をブランチ単位に絞るために使う"
  value       = aws_amplify_branch.main.arn
}

output "amplify_branch" {
  value = aws_amplify_branch.main.branch_name
}

output "site_url" {
  description = "公開 URL（当面は既定ドメイン / A-52）"
  value       = "https://${aws_amplify_branch.main.branch_name}.${local.app_domain}"
}
