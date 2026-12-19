locals {
  name = "moduta-${var.environment}-kafka"
}

# 활성화한 환경의 승인 ID만 검사한다. AMI가 추가 EBS를 상속시키면 총용량을 보장할 수 없다.
data "aws_ami" "approved" {
  filter {
    name   = "image-id"
    values = [var.ami_id]
  }

  lifecycle {
    postcondition {
      condition = (
        self.state == "available" && self.architecture == "x86_64" &&
        self.platform_details == "Linux/UNIX" && self.virtualization_type == "hvm" &&
        self.ena_support && length(self.product_codes) == 0
      )
      error_message = "T3에 맞는 ENA 지원 Linux/UNIX x86_64 HVM 이미지만 사용하세요. 사용 가능 상태와 별도 제품 코드 유무를 확인하세요."
    }

    postcondition {
      condition = try(
        self.root_device_type == "ebs" && length(self.block_device_mappings) == 1 &&
        length(trimspace(self.root_device_name)) > 0 &&
        one(self.block_device_mappings).device_name == self.root_device_name &&
        tonumber(one(self.block_device_mappings).ebs["volume_size"]) > 0 &&
        tonumber(one(self.block_device_mappings).ebs["volume_size"]) <= var.volume_size,
        false
      )
      error_message = "장치명과 크기를 확인할 수 있는 EBS 루트 하나만 허용합니다. AMI 루트 크기는 0보다 크고 승인 용량 이하여야 합니다."
    }
  }
}

resource "aws_instance" "this" {
  ami                         = data.aws_ami.approved.id
  instance_type               = var.instance_type
  subnet_id                   = var.subnet_id
  vpc_security_group_ids      = [aws_security_group.this.id]
  associate_public_ip_address = false
  monitoring                  = false
  tags                        = { Name = local.name }

  # T3 Unlimited 잉여 크레딧 요금을 피한다.
  credit_specification {
    cpu_credits = "standard"
  }

  metadata_options {
    http_endpoint               = "enabled"
    http_tokens                 = "required"
    http_put_response_hop_limit = 1
    instance_metadata_tags      = "disabled"
  }

  # 재부팅·중지 시 유지한다. 인스턴스 교체·종료 시 로그와 KRaft 메타데이터도 삭제된다.
  root_block_device {
    volume_type           = "gp3"
    volume_size           = var.volume_size
    iops                  = 3000
    throughput            = 125
    encrypted             = true
    delete_on_termination = true
    tags                  = { Name = "${local.name}-root" }
  }
}
