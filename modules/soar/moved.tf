# The SOAR's Logic Apps once held their roles through three entries, ledger, incident_rows and
# sentinel, each listing several Logic Apps, and the role assignment module keys an entry's
# assignments by each principal's place in its list. These blocks carry the assignments of a SOAR
# applied that way with the seven responders the module comes with to the keys they have now, one
# entry for each Logic App and role, so they are kept rather than deleted and made again. With other
# responders, an assignment these do not match is deleted and made again on the next apply, and if
# that apply stops on RoleAssignmentExists, apply again. Remove them once every environment has
# applied this version.

moved {
  from = module.role_assignments.azurerm_role_assignment.this["ledger|r0|p0"]
  to   = module.role_assignments.azurerm_role_assignment.this["dispatcher_ledger|r0|p0"]
}

moved {
  from = module.role_assignments.azurerm_role_assignment.this["ledger|r0|p1"]
  to   = module.role_assignments.azurerm_role_assignment.this["sync_ledger|r0|p0"]
}

moved {
  from = module.role_assignments.azurerm_role_assignment.this["ledger|r0|p2"]
  to   = module.role_assignments.azurerm_role_assignment.this["responder_cloud_ledger|r0|p0"]
}

moved {
  from = module.role_assignments.azurerm_role_assignment.this["ledger|r0|p3"]
  to   = module.role_assignments.azurerm_role_assignment.this["responder_default_ledger|r0|p0"]
}

moved {
  from = module.role_assignments.azurerm_role_assignment.this["ledger|r0|p4"]
  to   = module.role_assignments.azurerm_role_assignment.this["responder_email_ledger|r0|p0"]
}

moved {
  from = module.role_assignments.azurerm_role_assignment.this["ledger|r0|p5"]
  to   = module.role_assignments.azurerm_role_assignment.this["responder_endpoint_ledger|r0|p0"]
}

moved {
  from = module.role_assignments.azurerm_role_assignment.this["ledger|r0|p6"]
  to   = module.role_assignments.azurerm_role_assignment.this["responder_identity_ledger|r0|p0"]
}

moved {
  from = module.role_assignments.azurerm_role_assignment.this["ledger|r0|p7"]
  to   = module.role_assignments.azurerm_role_assignment.this["responder_purview_ledger|r0|p0"]
}

moved {
  from = module.role_assignments.azurerm_role_assignment.this["ledger|r0|p8"]
  to   = module.role_assignments.azurerm_role_assignment.this["responder_xdr_ledger|r0|p0"]
}

moved {
  from = module.role_assignments.azurerm_role_assignment.this["incident_rows|r0|p0"]
  to   = module.role_assignments.azurerm_role_assignment.this["dispatcher_incident_rows|r0|p0"]
}

moved {
  from = module.role_assignments.azurerm_role_assignment.this["incident_rows|r0|p1"]
  to   = module.role_assignments.azurerm_role_assignment.this["sync_incident_rows|r0|p0"]
}

moved {
  from = module.role_assignments.azurerm_role_assignment.this["incident_rows|r0|p2"]
  to   = module.role_assignments.azurerm_role_assignment.this["responder_cloud_incident_rows|r0|p0"]
}

moved {
  from = module.role_assignments.azurerm_role_assignment.this["incident_rows|r0|p3"]
  to   = module.role_assignments.azurerm_role_assignment.this["responder_default_incident_rows|r0|p0"]
}

moved {
  from = module.role_assignments.azurerm_role_assignment.this["incident_rows|r0|p4"]
  to   = module.role_assignments.azurerm_role_assignment.this["responder_email_incident_rows|r0|p0"]
}

moved {
  from = module.role_assignments.azurerm_role_assignment.this["incident_rows|r0|p5"]
  to   = module.role_assignments.azurerm_role_assignment.this["responder_endpoint_incident_rows|r0|p0"]
}

moved {
  from = module.role_assignments.azurerm_role_assignment.this["incident_rows|r0|p6"]
  to   = module.role_assignments.azurerm_role_assignment.this["responder_identity_incident_rows|r0|p0"]
}

moved {
  from = module.role_assignments.azurerm_role_assignment.this["incident_rows|r0|p7"]
  to   = module.role_assignments.azurerm_role_assignment.this["responder_purview_incident_rows|r0|p0"]
}

moved {
  from = module.role_assignments.azurerm_role_assignment.this["incident_rows|r0|p8"]
  to   = module.role_assignments.azurerm_role_assignment.this["responder_xdr_incident_rows|r0|p0"]
}

moved {
  from = module.role_assignments.azurerm_role_assignment.this["incident_rows|r0|p9"]
  to   = module.role_assignments.azurerm_role_assignment.this["sweep_incident_rows|r0|p0"]
}

moved {
  from = module.role_assignments.azurerm_role_assignment.this["sentinel|r0|p0"]
  to   = module.role_assignments.azurerm_role_assignment.this["dispatcher_sentinel|r0|p0"]
}

moved {
  from = module.role_assignments.azurerm_role_assignment.this["sentinel|r0|p1"]
  to   = module.role_assignments.azurerm_role_assignment.this["sync_sentinel|r0|p0"]
}

moved {
  from = module.role_assignments.azurerm_role_assignment.this["sentinel|r0|p2"]
  to   = module.role_assignments.azurerm_role_assignment.this["responder_cloud_sentinel|r0|p0"]
}

moved {
  from = module.role_assignments.azurerm_role_assignment.this["sentinel|r0|p3"]
  to   = module.role_assignments.azurerm_role_assignment.this["responder_default_sentinel|r0|p0"]
}

moved {
  from = module.role_assignments.azurerm_role_assignment.this["sentinel|r0|p4"]
  to   = module.role_assignments.azurerm_role_assignment.this["responder_email_sentinel|r0|p0"]
}

moved {
  from = module.role_assignments.azurerm_role_assignment.this["sentinel|r0|p5"]
  to   = module.role_assignments.azurerm_role_assignment.this["responder_endpoint_sentinel|r0|p0"]
}

moved {
  from = module.role_assignments.azurerm_role_assignment.this["sentinel|r0|p6"]
  to   = module.role_assignments.azurerm_role_assignment.this["responder_identity_sentinel|r0|p0"]
}

moved {
  from = module.role_assignments.azurerm_role_assignment.this["sentinel|r0|p7"]
  to   = module.role_assignments.azurerm_role_assignment.this["responder_purview_sentinel|r0|p0"]
}

moved {
  from = module.role_assignments.azurerm_role_assignment.this["sentinel|r0|p8"]
  to   = module.role_assignments.azurerm_role_assignment.this["responder_xdr_sentinel|r0|p0"]
}

moved {
  from = module.role_assignments.azurerm_role_assignment.this["sentinel|r0|p9"]
  to   = module.role_assignments.azurerm_role_assignment.this["sweep_sentinel|r0|p0"]
}

# The Consumption Logic Apps' module call gained a count when the module learned to host the
# workflows on Logic App Standard, where it is not called. This carries a SOAR applied before then
# to the new address, so its Logic Apps are kept and not made again. Remove it once every
# environment has applied this version.
moved {
  from = module.workflows
  to   = module.workflows[0]
}
