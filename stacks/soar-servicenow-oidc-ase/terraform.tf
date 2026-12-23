terraform {
  required_version = ">= 1.17.0, < 2.0.0"

  required_providers {
    azapi = {
      source = "Azure/azapi"
      # 2.12.0 is the first the ticket identity module accepts.
      version = ">= 2.12.0, < 3.0.0"
    }
    azuread = {
      source  = "hashicorp/azuread"
      version = ">= 3.0.0, < 4.0.0"
    }
    azurerm = {
      source = "hashicorp/azurerm"
      # 5.14.0 is the first the network module accepts.
      version = ">= 5.14.0, < 6.0.0"
    }
    time = {
      source  = "hashicorp/time"
      version = ">= 0.12.0, < 1.0.0"
    }
  }
}
