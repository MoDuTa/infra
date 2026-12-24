output "bucket_name" {
  description = "이관 원본 전용 버킷 이름"
  value       = aws_s3_bucket.migration.bucket
}

output "bucket_arn" {
  description = "이관 원본 버킷 ARN"
  value       = aws_s3_bucket.migration.arn
}

output "bucket_region" {
  description = "이관 원본 버킷의 실제 리전"
  value       = aws_s3_bucket.migration.bucket_region
}

output "tenant_prefixes" {
  description = "지자체 번호별 객체 키의 첫 경로. 자료 종류별 하위 경로는 backend #92에서 관리합니다."
  value       = { for id in distinct(compact(var.tenant_ids)) : id => "${id}/" }

  depends_on = [
    aws_s3_bucket_policy.https_only,
    aws_s3_bucket_ownership_controls.migration,
    aws_s3_bucket_server_side_encryption_configuration.migration,
  ]
}
