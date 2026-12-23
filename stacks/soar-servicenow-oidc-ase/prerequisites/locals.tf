locals {
  env = terraform.workspace

  # One app registration per environment. Two SOARs in one tenant can share it: each callee names
  # the identities it lets in, so a token for this audience from any other identity is refused.
  display_name = "SOAR app calls (${local.env})"
}
