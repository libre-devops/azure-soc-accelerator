#!/usr/bin/env bash
# Add Microsoft's UnifiedActions service principal to the tenant the Azure CLI is signed in to, if
# it is not there yet. The Defender portal's newer permission model for running playbooks works
# through it, and the SOAR stacks give it a role on their resource group, so it has to exist first.
#
# Run once per tenant by someone signed in as a Cloud Application Administrator or Application
# Administrator: `just defender-unified-actions`. Safe to run again: when the service principal is
# already there it says so and changes nothing. docs/defender.md explains it.
set -euo pipefail

app_id="58131f34-bef7-4935-999e-0c16b96a1de9"

tenant=$(az account show --query tenantId -o tsv)

# A list, not a show: a missing service principal is an empty answer, and a sign-in or permission
# problem is an error, so one is never taken for the other.
found=$(az ad sp list --filter "appId eq '${app_id}'" --query "[].id" -o tsv)

if [ -n "${found}" ]; then
    echo "UnifiedActions is already in tenant ${tenant} (object id ${found}). Nothing to do."
    exit 0
fi

echo "UnifiedActions is not in tenant ${tenant}. Adding it."
created=$(az ad sp create --id "${app_id}" --query id -o tsv)
echo "Added UnifiedActions to tenant ${tenant} (object id ${created})."
