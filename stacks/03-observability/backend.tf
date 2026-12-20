# State lives in an Azure storage account. The deploy workflow names the account, container and
# key at init with -backend-config; to plan from your own machine, see backend_override.tf.example.
terraform {
  backend "azurerm" {}
}
