mock_provider "aws" {}

variables {
  environment       = "demo"
  vpc_id            = "vpc-00000001"
  data_subnet_ids   = ["subnet-00000001", "subnet-00000002"]
  engine_version    = "16"
  instance_class    = "db.t4g.medium"
  allocated_storage = 50
}

# 동일한 모의 상태에서 회차만 변경해 DB의 재생성 여부와 최종 이름을 비교한다.
run "snapshot_before_rotation" {
  command = apply

  override_resource {
    target = terraform_data.snapshot_generation
    values = { id = "00000000-0000-0000-0000-000000000001" }
  }

  override_resource {
    target = aws_db_instance.this
    values = { id = "db-test-before-rotation" }
  }

  assert {
    condition = (
      aws_db_instance.this.id == "db-test-before-rotation" &&
      aws_db_instance.this.final_snapshot_identifier == "moduta-demo-postgres-final-00000000-0000-0000-0000-000000000001"
    )
    error_message = "회차 변경 이전의 인스턴스와 스냅샷 이름이 필요합니다."
  }
}

run "snapshot_rotation_preserves_db" {
  command = apply
  variables {
    snapshot_generation = 2
  }

  assert {
    condition = (
      aws_db_instance.this.id == "db-test-before-rotation" &&
      aws_db_instance.this.final_snapshot_identifier != "moduta-demo-postgres-final-00000000-0000-0000-0000-000000000001" &&
      aws_db_instance.this.final_snapshot_identifier == "moduta-demo-postgres-final-${terraform_data.snapshot_generation.id}" &&
      aws_db_instance.this.deletion_protection && !aws_db_instance.this.skip_final_snapshot
    )
    error_message = "회차를 올리면 같은 DB와 보호 설정을 유지하면서 새 최종 스냅샷 이름을 써야 합니다."
  }
}
