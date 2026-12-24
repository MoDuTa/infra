variable "bucket_suffix" {
  description = "전역에서 버킷 이름을 구분하는 비개인 식별자"
  type        = string
  nullable    = false

  validation {
    condition     = can(regex("^[a-z0-9]{8,32}$", var.bucket_suffix))
    error_message = "버킷 접미사에는 영문 소문자와 숫자만 8~32자로 사용하세요."
  }
}

variable "tenant_ids" {
  description = "이관 대상 지자체 번호 목록. 앞자리 0을 유지합니다."
  type        = list(string)
  nullable    = false

  validation {
    condition = (
      length(var.tenant_ids) > 0 &&
      length(distinct(var.tenant_ids)) == length(var.tenant_ids) &&
      alltrue([for id in var.tenant_ids : can(regex("^[0-9]{3}$", id)) && id != "000"])
    )
    error_message = "001부터 999까지 세 자리 지자체 번호를 한 개 이상, 중복 없이 지정하세요."
  }
}
