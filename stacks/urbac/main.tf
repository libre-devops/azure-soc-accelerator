# Microsoft Defender XDR unified RBAC: the custom roles of the role model, each assigned to one
# Microsoft Entra ID security group over the data sources it names. Nothing is deployed until roles
# names some, and a role is refused while anything it needs is unconfirmed in the catalogue.
# Unified RBAC is tenant-wide: apply this stack in one workspace per tenant.

# The identity applying the stack, which owns every group it creates. With only Group.Create, an
# application may manage the groups it owns and no others.
data "azuread_client_config" "current" {}

# A group given by id is read before a role is assigned to it, to check it is a security group and
# that it is that role's group: the model gives each role one group, named SG- and the role's name.
# A map of role names to object ids is easy to get wrong, and an id given to the wrong role would
# hand that role to another role's people; the name is what catches it, at plan.
data "azuread_group" "existing" {
  for_each = local.existing_group_ids

  object_id = each.value

  lifecycle {
    postcondition {
      condition     = self.security_enabled
      error_message = "The group given for ${each.key} in group_object_ids is not a security group. Unified RBAC roles are assigned to security groups."
    }

    postcondition {
      condition     = self.display_name == "SG-${each.key}"
      error_message = "The group given for ${each.key} in group_object_ids is named ${self.display_name}, not SG-${each.key}. Each role has one group, named SG- and the role's name, which is how an id given to the wrong role is caught. Give the object id of SG-${each.key}, or name the group that."
    }
  }
}

# One empty security group for each selected role without one, only with create_groups. Membership
# is left to Microsoft Entra ID (PIM for Groups or access packages), so the groups are created
# without a member list and Terraform never adds or removes a member.
module "groups" {
  source  = "libre-devops/group/azuread"
  version = "~> 4.1"

  groups = {
    for role, group in local.new_group_names : group => {
      description           = "Holds the Defender XDR unified RBAC role ${role}. Membership is managed in Microsoft Entra ID, never by adding people to the role."
      security_enabled      = true
      mail_enabled          = false
      membership_management = "separate"
      owners                = setunion([data.azuread_client_config.current.object_id], var.group_owner_object_ids)
    }
  }
}

# The roles and their assignments. Every permission is a confirmed action string from the catalogue,
# each once; every assignment names its data sources, and never asks for all of them.
module "urbac" {
  # 5.1.0 is the first release that can create a role assignment, and 5.2.0 the first that takes
  # additional_known_permissions.
  source  = "libre-devops/xdr-urbac-role-assignment/msgraph"
  version = "~> 5.2"

  check_principals = var.check_principals

  # The module warns about a permission that is not on its own list, which is how it catches a
  # mistyped one. Every permission here has been read from the tenant and confirmed in the
  # catalogue, a stronger check than the list, so each is named as known.
  additional_known_permissions = distinct(flatten([for definition in values(local.role_definitions) : definition.permissions]))

  role_definitions = local.role_definitions
  role_assignments = local.role_assignments
}
