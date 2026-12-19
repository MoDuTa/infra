output "bucket_name" {
  description = "Terraform 상태 버킷과 분리된 모델 전용 버킷 이름"
  value       = aws_s3_bucket.models.bucket
}

output "bucket_arn" {
  description = "모델별 접근 정책을 구성할 때 사용할 버킷 ARN"
  value       = aws_s3_bucket.models.arn
}

output "bucket_region" {
  description = "모델 전용 버킷의 실제 AWS 리전"
  value       = aws_s3_bucket.models.bucket_region
}

output "model_uris" {
  description = "모델별 버전 상위 S3 URI. 실제 버전은 배포 설정에서 선택합니다."
  value       = { for model, prefix in var.model_prefixes : model => "s3://${aws_s3_bucket.models.bucket}/${prefix}" }

  depends_on = [
    aws_s3_bucket_policy.https_only,
    aws_s3_bucket_ownership_controls.models,
    aws_s3_bucket_server_side_encryption_configuration.models,
    aws_s3_bucket_versioning.models,
  ]
}
