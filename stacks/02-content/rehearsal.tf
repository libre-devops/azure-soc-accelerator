# Rehearsal rules: a way to run each of the SOAR's responders end to end with an incident Microsoft
# Sentinel itself raised, with alerts and entities on it, in a tenant that has none of the products.
# Nothing here exists unless rehearsal_rules names responders, and every rule is created turned off:
# `just rehearse <responder>` turns one on, follows its incident to a ticket, and turns it off.
#
# A scheduled rule's alerts say they come from Microsoft Sentinel, so the route table would send
# them all to the default responder. Giving an alert a product's name instead is not an option:
# once a workspace is in the Defender portal, Microsoft drops an alert that names one of its own
# products, and no incident is made. So each rule has an automation rule that tags its incidents
# route:<responder>, which is how the dispatcher is told to send an incident to a responder whatever
# raised it. That rule runs before the SOAR's own, so the tag is there when the dispatcher looks.

locals {
  # One entity of each kind the responders' enrichment reads, mapped from the columns the queries
  # in rules/rehearsal give. Sentinel takes at most three identifiers for an entity.
  rehearsal_entities = {
    account = {
      entity_type = "Account"
      field_mappings = [
        { column_name = "AccountName", identifier = "Name" },
        { column_name = "UpnSuffix", identifier = "UPNSuffix" },
        { column_name = "AccountObjectId", identifier = "AadUserId" },
      ]
    }
    application = {
      entity_type    = "CloudApplication"
      field_mappings = [{ column_name = "ApplicationName", identifier = "Name" }]
    }
    domain = {
      entity_type    = "DNS"
      field_mappings = [{ column_name = "DomainName", identifier = "DomainName" }]
    }
    file = {
      entity_type = "File"
      field_mappings = [
        { column_name = "FileName", identifier = "Name" },
        { column_name = "FileDirectory", identifier = "Directory" },
      ]
    }
    filehash = {
      entity_type = "FileHash"
      field_mappings = [
        { column_name = "HashAlgorithm", identifier = "Algorithm" },
        { column_name = "HashValue", identifier = "Value" },
      ]
    }
    host = {
      entity_type = "Host"
      field_mappings = [
        { column_name = "HostName", identifier = "HostName" },
        { column_name = "DnsDomain", identifier = "DnsDomain" },
      ]
    }
    ip = {
      entity_type    = "IP"
      field_mappings = [{ column_name = "IpAddress", identifier = "Address" }]
    }
    mailbox = {
      entity_type    = "Mailbox"
      field_mappings = [{ column_name = "MailboxAddress", identifier = "MailboxPrimaryAddress" }]
    }
    message = {
      entity_type = "MailMessage"
      field_mappings = [
        { column_name = "NetworkMessageId", identifier = "NetworkMessageId" },
        { column_name = "Recipient", identifier = "Recipient" },
        { column_name = "Subject", identifier = "Subject" },
      ]
    }
    process = {
      entity_type = "Process"
      field_mappings = [
        { column_name = "ProcessId", identifier = "ProcessId" },
        { column_name = "CommandLine", identifier = "CommandLine" },
      ]
    }
    resource = {
      entity_type    = "AzureResource"
      field_mappings = [{ column_name = "ResourceId", identifier = "ResourceId" }]
    }
    url = {
      entity_type    = "URL"
      field_mappings = [{ column_name = "Url", identifier = "Url" }]
    }
  }

  # The responders a rehearsal can be kept for, as modules/soar names them: what its alert is about
  # (a column, shown in the alert's name) and the entities it carries, in the order its query gives
  # their columns. A responder of your own needs an entry here and a query beside the others.
  rehearsal_catalogue = {
    cloud    = { about = "ApplicationName", entities = ["resource", "application", "account", "ip"] }
    default  = { about = "AccountName", entities = ["account", "ip", "url"] }
    email    = { about = "Recipient", entities = ["message", "mailbox", "url"] }
    endpoint = { about = "HostName", entities = ["host", "account", "file", "filehash", "process"] }
    identity = { about = "AccountName", entities = ["account", "ip"] }
    purview  = { about = "AccountName", entities = ["account", "file", "host", "mailbox", "message", "url", "application"] }
    xdr      = { about = "HostName", entities = ["account", "host", "ip", "url", "file", "filehash", "domain"] }
  }

  rehearsal_queries = { for key in var.rehearsal_rules : key => file("${path.module}/rules/rehearsal/${key}.kql") }

  # What each rehearsal alert's name starts with. The query counts its own alerts by it, to limit
  # itself, and a check below keeps the two in step.
  rehearsal_alert_prefix = { for key in var.rehearsal_rules : key => "Rehearsal (${key})" }

  rehearsal_rules = {
    for key in var.rehearsal_rules : "rehearsal-${key}" => {
      name         = uuidv5("url", "${local.upstream.workspace_id}/rehearsal-${key}/${time_static.rehearsal_rule[key].rfc3339}")
      display_name = "Rehearsal: the ${key} responder"

      # The tag that starts the description keeps the rule out of Microsoft Defender's correlation.
      # In a workspace that is in the Defender portal, alerts that share an entity are merged into
      # one incident whichever rule raised them, and the rehearsals share their made-up account and
      # device: without it, two rehearsals at once make one incident, which goes to one responder.
      # With it the rule's own grouping, below, is all that places an alert. Microsoft reads the
      # tag only at the very start of the description; it means nothing outside that portal.
      description = "#DONT_CORR# Raises one made-up alert shaped for the ${key} responder, so the ticket automation can be run end to end without the product. Every value in it is invented. It is kept turned off: `just rehearse ${key}` turns it on for a rehearsal and off again, and Terraform turns it off on every apply. It raises no more than four alerts in two hours."
      enabled     = false
      severity    = "Low"
      query       = local.rehearsal_queries[key]

      # Every five minutes, the least Sentinel allows, so a rehearsal's second alert, which shows the
      # ticket being told of an alert that joined, follows the first without a long wait. The two
      # hours are what the query looks back over to count its own alerts.
      query_frequency   = "PT5M"
      query_period      = "PT2H"
      trigger_operator  = "GreaterThan"
      trigger_threshold = 0

      alert_details_override = [
        {
          display_name_format = "${local.rehearsal_alert_prefix[key]}: a made-up alert about {{${local.rehearsal_catalogue[key].about}}}"
          description_format  = "A rehearsal of the ${key} responder. Every value is made up and nothing happened: {{${local.rehearsal_catalogue[key].about}}} is not real."
        },
      ]

      entity_mappings = [for entity in local.rehearsal_catalogue[key].entities : local.rehearsal_entities[entity]]

      # One alert each time the rule runs, and every alert while the incident is open joins it, so a
      # rehearsal is one incident and one ticket however long the rule is left on. A closed
      # incident is never reopened: the next rehearsal starts a new one.
      event_grouping = { aggregation_method = "SingleAlert" }

      incident = {
        create_incident_enabled = true
        grouping = {
          enabled                 = true
          entity_matching_method  = "AnyAlert"
          lookback_duration       = "PT5H"
          reopen_closed_incidents = false
        }
      }
    }
  }
}

# A rule deleted and made again needs an id Sentinel has not seen, as the role assignment rule does.
resource "time_static" "rehearsal_rule" {
  for_each = var.rehearsal_rules
}

# Tags each rehearsal incident for its responder, and as a rehearsal, when the incident is created.
# The default responder's rehearsal carries no route tag, so it reaches that responder the way an
# incident from a product nobody listed does: by matching no route at all.
module "rehearsal_automation_rules" {
  source  = "libre-devops/sentinel-automation-rule/azurerm"
  version = "~> 5.0"

  workspace_id = local.upstream.workspace_id

  automation_rules = {
    for key in var.rehearsal_rules : "${var.short}-${var.loc}-${local.env}-rehearsal-${key}" => {
      display_name  = "Rehearsal: send the ${key} rehearsal to its responder"
      order         = var.rehearsal_automation_rule_order
      triggers_on   = "Incidents"
      triggers_when = "Created"

      conditions = [{
        property = "IncidentRelatedAnalyticRuleIds"
        operator = "Contains"
        values   = [module.sentinel_alert_rule.alert_rule_ids["scheduled/rehearsal-${key}"]]
      }]

      action_incident = [{
        order  = 1
        labels = key == "default" ? ["rehearsal"] : ["rehearsal", "route:${key}"]
      }]
    }
  }
}

# A rule and its query are written in two places, and nothing but these checks holds them together.
check "rehearsal_rules_match_their_queries" {
  assert {
    condition = alltrue([
      for key, query in local.rehearsal_queries : strcontains(query, "AlertName startswith \"${local.rehearsal_alert_prefix[key]}\"")
    ])
    error_message = "Each query in rules/rehearsal limits itself by counting the alerts whose name starts \"Rehearsal (<responder>)\", which is what its rule names them. Change the two together."
  }

  assert {
    condition = alltrue(flatten([
      for key, query in local.rehearsal_queries : concat(
        [can(regex("\\b${local.rehearsal_catalogue[key].about}: string", query))],
        [
          for entity in local.rehearsal_catalogue[key].entities : [
            for mapping in local.rehearsal_entities[entity].field_mappings : can(regex("\\b${mapping.column_name}: string", query))
          ]
        ],
      )
    ]))
    error_message = "A rehearsal rule names a column its query in rules/rehearsal does not give. Every column an entity is mapped from, and the one the alert's name shows, has to be a column of that responder's query."
  }
}
