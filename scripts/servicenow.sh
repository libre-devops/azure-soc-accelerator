#!/usr/bin/env bash
# The two steps of connecting ServiceNow that need Azure, with the names and ids looked up rather
# than copied by hand. docs/servicenow.md explains each step.
#
#   servicenow.sh audience <environment>
#       Create the app registration that stands for the instance, or find the one already there,
#       and make sure it issues version 2 tokens and has a service principal. Run before the SOAR
#       stack is applied, by someone signed in to the Azure CLI who may create an app registration.
#       Safe to run again: `just servicenow-audience`.
#
#   servicenow.sh setup <environment> [arguments for servicenow_setup.py]
#       Run scripts/servicenow_setup.py with the tenant, the audience and ServiceNow's ticket
#       identity found in Azure. The identity exists once the SOAR stack is applied. It writes to the
#       instance, signed in as an administrator; --dry-run shows what it would write and calls
#       nothing: `just servicenow-setup`.
set -euo pipefail

operation="${1:-}"
environment="${2:-}"
if [[ ! "${operation}" =~ ^(audience|setup)$ ]] || [[ ! "${environment}" =~ ^[a-z0-9]+$ ]]; then
    echo "Usage: servicenow.sh audience|setup <environment> [arguments]. The environment is the Terraform workspace, such as dev." >&2
    exit 2
fi
shift 2

repo_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

# One app registration per environment, since each environment raises tickets in its own instance.
audience_name="ServiceNow inbound (${environment})"

# A name the estate goes by, from brand.toml: the stacks build the identity's name from the same.
brand() {
    python3 -I - "${repo_root}/brand.toml" "$1" <<'PY'
import sys
import tomllib

with open(sys.argv[1], "rb") as handle:
    print(tomllib.load(handle)[sys.argv[2]])
PY
}

# The app registration's application id, or nothing when there is none. The CLI's own filter also
# matches names that only start with this one, so the exact name is picked out of what it returns.
audience_app_id() {
    local found
    found=$(az ad app list --display-name "${audience_name}" --query "[?displayName=='${audience_name}'].appId" --output tsv)
    if [ -n "${found}" ] && [ "$(printf '%s\n' "${found}" | wc -l)" -gt 1 ]; then
        echo "More than one app registration is named \"${audience_name}\". Delete the extra ones, then run this again." >&2
        exit 1
    fi
    printf '%s' "${found}"
}

audience() {
    local app_id service_principal
    app_id=$(audience_app_id)
    if [ -z "${app_id}" ]; then
        app_id=$(az ad app create --display-name "${audience_name}" --sign-in-audience AzureADMyOrg --query appId --output tsv)
        echo "created  app registration: ${audience_name}"
    else
        echo "found    app registration: ${audience_name}"
    fi

    # Version 2 tokens carry the issuer and the audience ServiceNow is given. A version 1 token
    # carries others, and ServiceNow refuses it.
    az ad app update --id "${app_id}" --identifier-uris "api://${app_id}"
    az rest --method PATCH \
        --uri "https://graph.microsoft.com/v1.0/applications(appId='${app_id}')" \
        --headers "Content-Type=application/json" \
        --body '{"api":{"requestedAccessTokenVersion":2}}'
    echo "set      api://${app_id} as its identifier, and version 2 tokens"

    # Until the service principal exists, Microsoft Entra ID has nothing in the tenant to issue a
    # token for. A list, not a show, so a missing one is an empty answer and a sign-in problem an error.
    service_principal=$(az ad sp list --filter "appId eq '${app_id}'" --query "[].id" --output tsv)
    if [ -n "${service_principal}" ]; then
        echo "found    service principal"
    else
        az ad sp create --id "${app_id}" --query id --output tsv > /dev/null
        echo "created  service principal"
    fi

    echo
    echo "For stacks/soar-servicenow-oidc, in a .tfvars file or as TF_VAR_servicenow_audience:"
    echo "  servicenow_audience = \"api://${app_id}\""
}

setup() {
    local short loc identity_rg identity_name tenant_id app_id object_id
    short=$(brand short)
    loc=$(brand loc)
    identity_rg="rg-${short}-${loc}-${environment}-002"
    identity_name="id-${short}-${loc}-${environment}-001"

    tenant_id=$(az account show --query tenantId --output tsv)
    app_id=$(audience_app_id)
    if [ -z "${app_id}" ]; then
        echo "There is no app registration named \"${audience_name}\": run just servicenow-audience first." >&2
        exit 1
    fi
    object_id=$(az identity list --resource-group "${identity_rg}" --query "[?name=='${identity_name}'].principalId" --output tsv 2> /dev/null || true)
    if [ -z "${object_id}" ]; then
        echo "ServiceNow's ticket identity, ${identity_name} in ${identity_rg}, is not there yet: apply the SOAR stack first, with just apply soar." >&2
        exit 1
    fi

    python3 "${repo_root}/scripts/servicenow_setup.py" \
        --tenant-id "${tenant_id}" \
        --audience-client-id "${app_id}" \
        --identity-object-id "${object_id}" \
        "$@"
}

"${operation}" "$@"
