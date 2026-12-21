# State lives in the same storage account as the other stacks', read and written with Microsoft
# Entra ID and never a storage key. Whoever applies this stack needs Storage Blob Data Contributor on
# its container (prerequisites/ can grant it to the managed identity). urbac.yml and `just apply
# urbac` name the account, container and key at init with -backend-config; to plan without the
# remote state, see backend_override.tf.example.
terraform {
  backend "azurerm" {
    use_azuread_auth = true
  }
}
