# tflint for every stack and module. `tflint --init` installs the two rulesets at the versions pinned
# here, and Renovate moves them. The justfile and CI pass this file by its absolute path, so the same
# rules apply inside each folder.
config {
  # The stacks are made of module calls, so the resources those calls create are linted too. A folder
  # must be initialised first (terraform init -backend=false is enough) for its modules to be read.
  call_module_type = "all"
}

# At least 0.17.0, which supports Terraform 1.17 (variables in required_providers).
plugin "terraform" {
  enabled = true
  preset  = "recommended"
  version = "0.17.0"
  source  = "github.com/terraform-linters/tflint-ruleset-terraform"
}

# At least 0.33.0, which drops the rules for resources version 5 of the azurerm provider removed.
plugin "azurerm" {
  enabled = true
  version = "0.33.0"
  source  = "github.com/terraform-linters/tflint-ruleset-azurerm"
}
