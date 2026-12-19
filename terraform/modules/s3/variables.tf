variable "environment" {
  description = "모델 버킷 이름을 구분하는 실행 환경"
  type        = string
  nullable    = false

  validation {
    condition     = contains(["sandbox", "demo"], var.environment)
    error_message = "sandbox 또는 demo만 사용할 수 있습니다."
  }
}

variable "bucket_suffix" {
  description = "모델 버킷의 전역 고유성을 위해 환경별로 준비한 비개인 식별자"
  type        = string
  nullable    = false

  validation {
    condition     = can(regex("^[a-z0-9]{8,32}$", var.bucket_suffix))
    error_message = "버킷 접미사는 개인정보를 제외한 소문자와 숫자 8~32자로 지정하세요."
  }
}

variable "model_prefixes" {
  description = "모델 식별자별 버전 상위 경로. 예를 들어 seoul은 models/seoul/입니다."
  type        = map(string)
  nullable    = false

  validation {
    condition = length(var.model_prefixes) > 0 && alltrue([for model, prefix in var.model_prefixes : try(
      can(regex("^[a-z0-9]+(-[a-z0-9]+)*$", model)) &&
      can(regex("^models/([a-z0-9]+(-[a-z0-9]+)*/)+$", prefix)) &&
      # ASCII 경로에 최소 한 글자 버전과 manifest 파일명을 붙일 공간을 남긴다.
      length("${prefix}v/manifest.json") <= 1024 &&
      length([for other in values(var.model_prefixes) : other if startswith(prefix, other)]) == 1,
      false
    )])
    error_message = "모델별로 models/ 아래 소문자·숫자·하이픈으로 된 경로를 지정하고 /로 끝내세요. 버전과 manifest.json을 포함할 공간이 있어야 하며 중복·포함 관계는 허용하지 않습니다."
  }
}

variable "abort_incomplete_multipart_upload_days" {
  description = "미완료 멀티파트 업로드만 중단할 경과 일수. 기본값 null은 자동 정리하지 않습니다."
  type        = number
  default     = null

  validation {
    condition = var.abort_incomplete_multipart_upload_days == null ? true : (
      var.abort_incomplete_multipart_upload_days >= 1 &&
      floor(var.abort_incomplete_multipart_upload_days) == var.abort_incomplete_multipart_upload_days
    )
    error_message = "미완료 업로드 정리 일수는 양의 정수여야 합니다."
  }
}
