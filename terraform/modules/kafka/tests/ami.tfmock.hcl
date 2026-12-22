# 모듈과 두 환경에서 같은 가상 이미지로 검사한다. 실제 AMI를 조회하지 않는다.
mock_data "aws_ami" {
  defaults = {
    id                  = "ami-00000000000000001"
    state               = "available"
    architecture        = "x86_64"
    platform            = ""
    platform_details    = "Linux/UNIX"
    virtualization_type = "hvm"
    ena_support         = true
    product_codes       = []
    root_device_type    = "ebs"
    root_device_name    = "/dev/xvda"
    block_device_mappings = [{
      device_name  = "/dev/xvda"
      ebs          = { volume_size = "8" }
      no_device    = ""
      virtual_name = ""
    }]
  }
}
