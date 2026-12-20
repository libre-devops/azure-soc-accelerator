locals {
  env = terraform.workspace

  # One app registration per environment, since each environment raises tickets in its own
  # instance. scripts/servicenow.sh finds it by this name, so keep the two the same.
  display_name = "ServiceNow inbound (${local.env})"
}
