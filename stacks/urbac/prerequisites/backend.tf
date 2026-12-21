# State lives in the same storage account as the stacks', read and written with Microsoft Entra ID
# and never a storage key. Whoever applies this folder needs Storage Blob Data Contributor on it.
# `just apply urbac-prerequisites` names the account, container and key at init with -backend-config;
# to plan without the remote state, see backend_override.tf.example.
terraform {
  backend "azurerm" {
    use_azuread_auth = true
  }
}
