output "cluster_name" {
  value = aws_eks_cluster.this.name
}

output "region" {
  value = var.region
}

output "vpc_id" {
  description = "Recorded so the teardown sweep can look for stragglers in the VPC after it is gone."
  value       = aws_vpc.this.id
}

output "app_role_arn" {
  value = aws_iam_role.app.arn
}

output "bucket" {
  value = aws_s3_bucket.files.bucket
}

output "account_id" {
  value = data.aws_caller_identity.current.account_id
}

output "oidc_issuer" {
  description = "Recorded so the sweep can confirm the IAM OIDC provider is gone."
  value       = aws_eks_cluster.this.identity[0].oidc[0].issuer
}
