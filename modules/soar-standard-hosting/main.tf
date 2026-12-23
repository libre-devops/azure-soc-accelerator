# The Logic App Standard apps the SOAR runs in on the enterprise tier: one app for each workflow,
# on one plan in an App Service Environment v3, with what each app needs around it (host storage,
# private endpoints, what lets another app call it, its workflow). modules/soar renders the
# workflows and says what each app is (its output standard_apps); this module builds the apps and
# gives their ids and identities back. Blocks are ordered by dependency, top to bottom.

data "azurerm_client_config" "current" {}

locals {
  # The apps another app calls. Each gets a private endpoint, and a DNS zone of its own host name.
  callees = toset(flatten([for app in values(var.apps) : app.callees]))

  # Who calls each callee: the pairs the definitions hold, turned round, in name order.
  callers = { for callee in local.callees : callee => sort([for name, app in var.apps : name if contains(app.callees, callee)]) }

  # How a callee knows its caller (var.app_call_authentication). With entra_id the audience is
  # api://<application id>, and the application id is what App Service authentication is given.
  # A plan with entra_id and no audience stops at the variable's validation. A linter reads no
  # validation, so the null is allowed for here too.
  entra              = var.app_call_authentication == "entra_id"
  app_call_client_id = local.entra && var.app_call_audience != null ? trimprefix(var.app_call_audience, "api://") : null
  token_issuer       = "${var.microsoft_entra_authority}/${data.azurerm_client_config.current.tenant_id}/v2.0"

  # A storage account name is at most 24 lowercase letters and digits, and unique in Azure. An app's
  # name does not fit, and a number for its place in a list would move when a responder is added,
  # which would replace other apps' accounts. So each takes eight characters from a hash of the
  # app's name: the same for as long as the app keeps its name. Each account's title says whose it is.
  host_storage_names   = { for name in keys(var.apps) : name => "${var.storage_account_name_prefix}${substr(sha1(name), 0, 8)}" }
  package_storage_name = "${var.storage_account_name_prefix}pkg"
  package_container    = "packages"

  # Who may reach an app from outside the network: the one service tag its caller comes from, for
  # the two apps something outside calls, any address range the app is given as well, and nobody
  # for the rest. A rule's name holds at most 32 characters, and its description at most 64 with no
  # comma or semicolon. The ranges are sorted so that their order in the input changes nothing.
  ip_restrictions = {
    for name, app in var.apps : name => concat(
      app.inbound_service_tag == null ? [] : [{
        name        = "Allow${app.inbound_service_tag}"
        description = "Lets in the ${app.inbound_service_tag} service tag."
        action      = "Allow"
        priority    = 100
        service_tag = app.inbound_service_tag
        ip_address  = null
      }],
      [
        for index, address in sort(app.inbound_ip_addresses) : {
          name        = substr("Caller ${address}", 0, 32)
          description = "A caller named by its address."
          action      = "Allow"
          priority    = 200 + index
          service_tag = null
          ip_address  = address
        }
      ],
    )
  }

  # A role's name is unique in the tenant, so it carries the resource group's. The name is taken
  # as a name and not read from the resource group's id, which is not known until the group exists.
  callback_role_name = "Logic App Standard callback URL reader (${var.resource_group_name})"
}

# App Service authentication on each app another app calls. With entra_id it accepts a Microsoft
# Entra ID token issued for the audience, and only from the identities of the apps that call this
# one: Microsoft Entra ID gives any identity in the tenant a token for an audience, so the list is
# what keeps everything else out. The app registration has no secret and none is set here, since
# checking a token needs only Microsoft's public signing keys. The list is never empty, because
# a callee is by definition an app something calls. That matters: App Service authentication
# reads an empty list as no restriction at all. With signed_url the settings are written switched
# off, so a stack that goes back from entra_id stops checking tokens. The registration and the list
# stay on the app, unused: seen in Azure, where the app then took its signed URL as before.
#
# It is given to the apps module below, which reads the callers' identities from its own outputs.
# That is not a circle: the module writes these settings after it has created every app.
locals {
  app_authentication = {
    for callee in local.callees : callee => {
      auth_enabled = local.entra
      active_directory_v2 = local.entra ? {
        client_id            = local.app_call_client_id
        tenant_auth_endpoint = local.token_issuer
        allowed_audiences    = [local.app_call_client_id, var.app_call_audience]
        allowed_identities   = [for caller in local.callers[callee] : module.apps.identity_principal_ids[caller].system_assigned]
      } : null
    }
  }

  # signed_url only: each caller holds the callback role on each app it calls and on nothing else,
  # one entry for each pair. The pairs are read from the definitions (an app's callees), so a call
  # added to a template gets its role without a second list to keep.
  callback_reader_assignments = merge([
    for caller, app in var.apps : {
      for callee in app.callees : "${caller}_reads_${callee}" => {
        scope          = module.apps.logic_app_ids[callee]
        principal_ids  = [module.apps.identity_principal_ids[caller].system_assigned]
        role_ids       = [time_sleep.callback_role["callback"].triggers.role_definition_id]
        principal_type = "ServicePrincipal"
      }
    } if !local.entra
  ]...)
}

# The plan and the apps. An app on an Isolated v2 plan reaches its host storage as an identity the
# module creates for it, with no account key, and each app gets an account of its own, closed to
# the public network.
# How each app sends its telemetry. An app with its own identity is given the role to send it, and
# module.apps then writes the setting that says to sign in. An app that signs in as another identity
# names that identity in the setting, which is written here.
locals {
  app_telemetry = {
    for name, app in var.apps : name => {
      own_identity = app.identity == null
      app_settings = app.identity == null ? {} : {
        APPLICATIONINSIGHTS_AUTHENTICATION_STRING = "Authorization=AAD;ClientId=${app.identity.client_id}"
      }
    }
  }
}

# One Application Insights component for every app, kept in the Log Analytics workspace. It takes
# no instrumentation key (the module's default), so an app sends its telemetry signed in with
# Microsoft Entra ID, and what sends it needs the role Monitoring Metrics Publisher on the component.
# module.apps gives that role to each app's own identity, and module.telemetry_senders to the
# identity of an app that signs in as another.
module "application_insights" {
  source  = "libre-devops/application-insights/azurerm"
  version = "~> 5.1"

  resource_group_id = var.resource_group_id
  location          = var.location
  tags              = var.tags

  workspace_id = var.log_analytics_workspace_id

  application_insights = {
    (var.application_insights_name) = {
      daily_data_cap_in_gb       = var.application_insights_daily_data_cap_gb
      internet_ingestion_enabled = var.application_insights_internet_ingestion_enabled
      tags                       = { "hidden-title" = "Telemetry of the SOAR's Logic App Standard apps" }
    }
  }
}

# An app that signs in as another identity has no identity of its own for module.apps to give the
# role to, so that identity is given it here. It exists before the app does. The role is named and
# not given by id: an id written without its subscription is stored with it, and the assignment
# would then be replaced at every apply.
module "telemetry_senders" {
  source  = "libre-devops/role-assignment/azurerm"
  version = "~> 5.1"

  role_assignments = {
    for name, app in var.apps : "${name}_sends_telemetry" => {
      scope          = module.application_insights.ids[var.application_insights_name]
      principal_ids  = [app.identity.principal_id]
      role_names     = ["Monitoring Metrics Publisher"]
      principal_type = "ServicePrincipal"
    } if app.identity != null
  }
}

module "apps" {
  source  = "libre-devops/logic-app-standard/azapi"
  version = "~> 5.1"

  resource_group_id = var.resource_group_id
  location          = var.location
  tags              = var.tags

  service_plans = {
    (var.plan_name) = {
      sku_name                   = var.plan_sku_name
      app_service_environment_id = var.app_service_environment_id
      tags                       = { "hidden-title" = "Plan the SOAR's Logic App Standard apps share" }
    }
  }

  logic_apps = {
    for name, app in var.apps : name => {
      service_plan_key     = var.plan_name
      private_storage      = true
      storage_account_name = local.host_storage_names[name]

      # Unset, the app has its own (system-assigned) identity. A ticket Logic App signs in as the
      # ticket identity and has none of its own.
      identity = app.identity == null ? null : { type = app.identity.type, identity_ids = app.identity.identity_ids }

      # Telemetry goes to the one Application Insights component, signed in with Microsoft Entra ID.
      app_insights_connection_string       = module.application_insights.connection_strings[var.application_insights_name]
      app_insights_id                      = module.application_insights.ids[var.application_insights_name]
      grant_app_insights_metrics_publisher = local.app_telemetry[name].own_identity
      app_settings                         = local.app_telemetry[name].app_settings

      # The public address stays on, behind a firewall that turns away everything it does not
      # name. This is the form the App Service Environment was proven with: Azure Resource Manager
      # still reaches the app to deploy its workflow and to give out a trigger's callback URL.
      # Traffic through an app's private endpoint does not pass this firewall.
      public_network_access = "Enabled"

      site_config = {
        # Without Always On the host idles and a timer stops firing.
        always_on = true

        # Nothing uses FTP: the workflow arrives through Azure Resource Manager.
        ftps_state    = "Disabled"
        http2_enabled = true

        ip_restriction_default_action = "Deny"
        ip_restrictions               = local.ip_restrictions[name]

        # The deployment site takes no traffic at all.
        scm_ip_restriction_default_action = "Deny"
        scm_use_main_ip_restriction       = false
      }

      tags = { "hidden-title" = app.title }
    }
  }

  auth_settings_v2 = local.app_authentication

  # An app's first start needs its storage endpoints and their DNS records in place.
  app_dependency_ids = concat(values(module.storage_private_endpoints.ids), var.dependency_ids)
}

# The account the workflows are uploaded to before an app takes them. It is closed to the public
# network but for the addresses named, which are whatever runs Terraform, and the apps fetch through
# its private endpoint. It is never the account an app keeps its state in.
module "package_storage" {
  source  = "libre-devops/storage-account/azurerm"
  version = "~> 5.4"

  resource_group_id = var.resource_group_id
  location          = var.location
  tags              = var.tags

  storage_accounts = {
    (local.package_storage_name) = {
      public_network_access_enabled = length(var.package_allowed_ip_addresses) > 0

      # A service SAS is signed with the account key, so only that choice turns shared keys on.
      shared_access_key_enabled = var.package_sas_type == "service"

      network_rules = {
        default_action = "Deny"
        bypass         = ["None"]
        ip_rules       = var.package_allowed_ip_addresses
      }

      containers = {
        (local.package_container) = {}
      }
    }
  }
}

# Blob, queue and table endpoints on each app's host storage, and the blob endpoint of the package
# account.
module "storage_private_endpoints" {
  source  = "libre-devops/private-endpoint/azurerm"
  version = "~> 5.1"

  resource_group_id = var.resource_group_id
  location          = var.location
  tags              = var.tags

  private_dns_zone_ids_by_name = var.private_dns_zone_ids

  private_endpoints = merge(
    {
      for key, connection in module.apps.storage_private_endpoint_connections : key => {
        subnet_id                  = var.private_endpoint_subnet_id
        auto_dns_zone_group        = true
        private_service_connection = connection
      }
    },
    {
      "package-blob" = {
        subnet_id           = var.private_endpoint_subnet_id
        auto_dns_zone_group = true
        private_service_connection = {
          private_connection_resource_id = module.package_storage.ids[local.package_storage_name]
          subresource_names              = ["blob"]
        }
      }
    },
  )
}

# A private endpoint on each app another app calls. The firewall above does not apply to traffic
# that arrives through it, so a callee is reached from inside the network and from nowhere else.
module "callee_private_endpoints" {
  source  = "libre-devops/private-endpoint/azurerm"
  version = "~> 5.1"

  resource_group_id = var.resource_group_id
  location          = var.location
  tags              = var.tags

  private_endpoints = {
    for name in local.callees : "${name}-sites" => {
      subnet_id = var.private_endpoint_subnet_id

      # There is no privatelink zone for an app's name in an App Service Environment's domain, so
      # the record is made below, in a zone named after the app's own host name.
      dns_zone_group_mode = "none"

      private_service_connection = {
        private_connection_resource_id = module.apps.logic_app_ids[name]
        subresource_names              = ["sites"]
      }
    }
  }
}

# One zone for each callee, named exactly its host name and linked to the network. Inside the
# network that one name resolves to the callee's private endpoint. Every other name in the App
# Service Environment's domain still resolves publicly, so the two apps that are called from
# outside stay reachable.
module "callee_dns_zones" {
  source  = "libre-devops/private-dns-zone/azurerm"
  version = "~> 5.2"

  resource_group_id = var.resource_group_id
  tags              = var.tags

  private_dns_zones = { for name in local.callees : "${name}.${var.app_host_suffix}" => {} }

  default_vnet_links = {
    (var.virtual_network_name) = { virtual_network_id = var.virtual_network_id }
  }
}

module "callee_dns_records" {
  source   = "libre-devops/private-dns-records/azurerm"
  version  = "~> 5.0"
  for_each = local.callees

  private_dns_zone_id = module.callee_dns_zones.private_dns_zone_ids["${each.key}.${var.app_host_suffix}"]
  tags                = var.tags

  a_records = {
    "@" = { records = [module.callee_private_endpoints.private_ip_addresses["${each.key}-sites"]] }
  }
}

# Every run of every workflow is logged to the Sentinel workspace, as the Consumption Logic Apps
# are, with what each app's firewall let in or turned away.
module "diagnostics" {
  source  = "libre-devops/diagnostic-settings/azurerm"
  version = "~> 5.1"

  log_analytics_workspace_id = var.log_analytics_workspace_id

  diagnostic_settings = {
    for name in keys(var.apps) : name => {
      target_resource_id = module.apps.logic_app_ids[name]
      enable_all_logs    = length(var.diagnostic_log_categories) == 0
      enabled_logs       = [for category in var.diagnostic_log_categories : { category = category }]
      enable_all_metrics = false
    }
  }
}

# Uploading a package is a write to the storage account's data, signed in with Microsoft Entra ID,
# so whatever runs Terraform needs a blob data role on the package account.
module "package_writer" {
  source  = "libre-devops/role-assignment/azurerm"
  version = "~> 5.1"

  role_assignments = {
    package_writer = {
      scope         = module.package_storage.ids[local.package_storage_name]
      principal_ids = [data.azurerm_client_config.current.object_id]
      role_names    = ["Storage Blob Data Contributor"]
    }
  }
}

# A new role takes a while to reach the storage account's data plane. The uploads read the
# account's id through this, so they wait for the role and for the endpoints.
resource "time_sleep" "package_writer" {
  create_duration = var.package_role_wait

  triggers = {
    storage_account_id = module.package_storage.ids[local.package_storage_name]
  }

  depends_on = [
    module.package_writer,
    module.storage_private_endpoints,
  ]
}

# Creating a diagnostic setting on an app restarts its deployment service, and a workflow deployed
# in that moment fails. Writing its authentication settings changes the app as well. The
# deployments read each app's id through this, so they come after both.
resource "time_sleep" "apps_settled" {
  create_duration = var.app_settle_wait

  triggers = module.apps.logic_app_ids

  depends_on = [module.diagnostics, module.apps]
}

# The dispatcher's connection to Microsoft Sentinel: the trigger an automation rule calls. It signs
# in with the dispatcher app's own identity, which the connection names in an access policy, and
# stores no credential. The connector runs in Microsoft's shared service, which the app reaches on
# the public network.
module "sentinel_connection" {
  source  = "libre-devops/api-connection/azapi"
  version = "~> 5.1"

  resource_group_id = var.resource_group_id
  location          = var.location
  tags              = var.tags

  api_connections = {
    (var.sentinel_connection_name) = {
      managed_api_name     = "azuresentinel"
      display_name         = "Microsoft Sentinel (managed identity)"
      kind                 = "V2"
      use_managed_identity = true

      access_policies = {
        for name, app in var.apps : name => {
          object_id = module.apps.identity_principal_ids[name].system_assigned
        } if contains(app.connections, "azuresentinel")
      }

      tags = { "hidden-title" = "Microsoft Sentinel trigger for the dispatcher" }
    }
  }
}

# signed_url only. What lets one app call another: a role with one action, reading a workflow
# trigger's callback URL through Azure Resource Manager. The nearest built-in role, Logic Apps
# Standard Operator, also allows reading run history, starting and stopping an app and writing to
# it. With entra_id nothing asks for a callback URL, so there is no role and nobody holds it.
module "callback_role" {
  source  = "libre-devops/role-assignment/azurerm"
  version = "~> 5.1"

  role_definitions = {
    for name in local.entra ? [] : [local.callback_role_name] : name => {
      scope       = var.resource_group_id
      description = "Reads a Logic App Standard workflow trigger's callback URL through Azure Resource Manager, and nothing else."
      permissions = {
        actions = ["Microsoft.Web/sites/hostruntime/webhooks/api/workflows/triggers/listCallbackUrl/action"]
      }
    }
  }
}

# A new role takes a moment to become assignable.
resource "time_sleep" "callback_role" {
  for_each = toset(local.entra ? [] : ["callback"])

  create_duration = "60s"

  triggers = {
    role_definition_id = module.callback_role.role_definition_ids[local.callback_role_name]
  }
}

module "callback_readers" {
  source  = "libre-devops/role-assignment/azurerm"
  version = "~> 5.1"

  role_assignments = local.callback_reader_assignments
}

# Each app's one workflow, with its parameters and, for the dispatcher, its connection. The
# definition and the parameters are the ones modules/soar rendered and the offline gate checked.
module "workflows" {
  source   = "libre-devops/logic-app-standard-workflows/azapi"
  version  = "~> 5.4"
  for_each = var.apps

  logic_app_id = time_sleep.apps_settled.triggers[each.key]

  package_storage = {
    storage_account_id = time_sleep.package_writer.triggers.storage_account_id
    container_name     = module.package_storage.containers["${local.package_storage_name}/${local.package_container}"].name
    sas_type           = var.package_sas_type
  }

  # Each app's package under its own name: with one name for all, every app would write the same
  # file on the machine that runs Terraform.
  package_blob_prefix = each.key

  extra_files = { "parameters.json" = each.value.parameters_json }

  # The connection in connections.json, under the name the definition refers to it by, with the
  # audience the designer writes for it.
  managed_api_connections = {
    for connection in each.value.connections : connection => merge(
      module.sentinel_connection.standard_managed_api_connections[var.sentinel_connection_name],
      { target_audience = "https://management.core.windows.net/" },
    )
  }

  workflows = {
    (each.key) = { definition = each.value.workflow_json }
  }
}
