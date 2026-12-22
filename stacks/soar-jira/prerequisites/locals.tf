locals {
  env = terraform.workspace

  # One app registration per environment, since each environment's ticket identity is told to one
  # installation of the Forge app. An audience is never shared between ticket systems.
  display_name = "Jira inbound (${local.env})"
}
