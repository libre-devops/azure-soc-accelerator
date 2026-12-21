#!/usr/bin/env bash
# The step of connecting ServiceNow that needs ids from Azure, with them looked up rather than
# copied by hand. docs/servicenow.md explains each step.
#
#   servicenow.sh setup <environment> [arguments for servicenow_setup.py]
#       Run scripts/servicenow_setup.py with the tenant, the audience and ServiceNow's ticket
#       identity found in Azure. The audience is the app registration the SOAR stack's
#       prerequisites folder makes (`just apply prerequisites`), and the identity exists once the
#       SOAR stack is applied. It writes to the instance, signed in as an administrator; --dry-run
#       shows what it would write and calls nothing: `just servicenow-setup`.
#
#   servicenow.sh ticket <environment> <ticket number or correlation id>
#       Show a ticket, and whether ServiceNow's ticket identity raised it. Reads only:
#       `just servicenow-ticket`.
#
#   servicenow.sh teardown <environment> [--delete] [--dry-run]
#       Deactivate, or delete, the users setup made for ticket identities Microsoft Entra ID no
#       longer has: each build of the SOAR stack makes a new identity, and each destroy leaves its
#       user behind. This environment's identity, while it exists, is always kept:
#       `just servicenow-teardown`.
set -euo pipefail

operation="${1:-}"
environment="${2:-}"
if [[ ! "${operation}" =~ ^(setup|ticket|teardown)$ ]] || [[ ! "${environment}" =~ ^[a-z0-9]+$ ]]; then
    echo "Usage: servicenow.sh setup|ticket|teardown <environment> [arguments]. The environment is the Terraform workspace, such as dev." >&2
    exit 2
fi
shift 2

repo_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

# The app registration stacks/soar-servicenow-oidc/prerequisites makes: one per environment, since
# each environment raises tickets in its own instance.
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

# ServiceNow's ticket identity, which the SOAR stack names from brand.toml and the environment.
identity_rg="rg-$(brand short)-$(brand loc)-${environment}-002"
identity_name="id-$(brand short)-$(brand loc)-${environment}-001"

# The ticket identity's object id, or nothing when the SOAR stack has not made it yet.
identity_object_id() {
    az identity list --resource-group "${identity_rg}" --query "[?name=='${identity_name}'].principalId" --output tsv 2> /dev/null || true
}

ticket() {
    local found object_id
    found="${1:-}"
    if [ -z "${found}" ]; then
        echo "Usage: servicenow.sh ticket <environment> <ticket number or correlation id>" >&2
        exit 2
    fi
    shift
    object_id=$(identity_object_id)
    python3 "${repo_root}/scripts/servicenow_setup.py" --show-ticket "${found}" \
        ${object_id:+--identity-object-id "${object_id}"} "$@"
}

setup() {
    local tenant_id app_id object_id

    tenant_id=$(az account show --query tenantId --output tsv)
    app_id=$(audience_app_id)
    if [ -z "${app_id}" ]; then
        echo "There is no app registration named \"${audience_name}\": apply the SOAR stack's prerequisites first, with just apply prerequisites." >&2
        exit 1
    fi
    object_id=$(identity_object_id)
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

teardown() {
    local object_id
    object_id=$(identity_object_id)
    python3 "${repo_root}/scripts/servicenow_setup.py" --teardown \
        ${object_id:+--identity-object-id "${object_id}"} "$@"
}

"${operation}" "$@"
