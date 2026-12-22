<#
.SYNOPSIS
    Plans, applies or destroys one stack, or all of them in order, through LibreDevOpsHelpers.

.DESCRIPTION
    Runs one Terraform operation over the stacks under stacks/, the way the libre-devops/terraform-azure
    action does it in deploy.yml and destroy.yml: the same checks (format, validate, tflint and trivy
    before a plan, and the Conftest policies against it), the same state keys, and the state
    account's firewall opened to this machine for the run and shut again afterwards. `just plan`,
    `just apply` and `just destroy` call this.

    One check goes beyond the action's: after each plan, every Logic App it creates or changes is
    sent to Azure's own validate endpoint through ldo-go (scripts/validate_plan_workflows.py), from
    the saved plan the apply then carries out. The offline gate cannot see what only Azure enforces,
    so a definition Azure would refuse, or no answer from Azure, stops the run before anything is
    applied.

    Sign in first with the Azure CLI (az login), and say where the state is kept:
    TFSTATE_RESOURCE_GROUP, TFSTATE_STORAGE_ACCOUNT and TFSTATE_BLOB_CONTAINER.

.PARAMETER Operation
    plan, apply or destroy. An apply or a destroy shows its plan and then carries it out without a
    second question.

.PARAMETER Stack
    all, a numbered stack by its name without the number (platform, content, observability), soar for
    the SOAR that -Soar names, prerequisites for what that SOAR needs before its first apply (the
    prerequisites folder inside it, which all never takes), <stack>-prerequisites for the
    prerequisites folder inside any other stack (urbac-prerequisites is stacks/urbac/prerequisites),
    or any other folder under stacks/ by its name.

.PARAMETER Workspace
    The environment, which is the Terraform workspace: dev, tst, uat, ppd or prd.

.PARAMETER Soar
    The SOAR the environment has: a folder stacks/soar-<name>, named without its "soar-".

.PARAMETER StateKeyPrefix
    What every state key starts with. Each stack's key is <prefix>-stacks-<folder>.tfstate, and a
    stack's prerequisites' is <prefix>-<stack folder>-prerequisites.tfstate.

.PARAMETER ConftestPoliciesPath
    A folder of Rego policies to check each plan against. Unset, the LDO_CONFTEST_POLICIES
    environment variable is used, and failing that the policies the action uses are cloned from
    libre-devops/terraform-rego-policies for the run. Conftest is skipped, with a warning, when it is
    not installed.

.PARAMETER LdoGo
    The ldo-go that asks Azure to check each Logic App in a plan. Unset, the LDO_GO environment
    variable is used, and failing that the ldo-go on PATH. It is needed only for a plan that creates
    or changes a Logic App.

.PARAMETER PrintOnly
    Print the stacks in the order they would be taken, and stop. Nothing is signed in to or changed.
    SOC_PRINT_ONLY set to anything in the environment does the same.

.EXAMPLE
    ./scripts/Invoke-SocStack.ps1 -Operation plan -Stack platform

.EXAMPLE
    ./scripts/Invoke-SocStack.ps1 -Operation apply -Stack all -Workspace tst -Soar jira

.EXAMPLE
    ./scripts/Invoke-SocStack.ps1 -Operation apply -Stack prerequisites -Soar servicenow-oidc

.EXAMPLE
    ./scripts/Invoke-SocStack.ps1 -Operation apply -Stack urbac-prerequisites -Workspace prd

.EXAMPLE
    ./scripts/Invoke-SocStack.ps1 -Operation destroy -Stack all -PrintOnly
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory)][ValidateSet('plan', 'apply', 'destroy')][string]$Operation,
    [ValidateNotNullOrEmpty()][string]$Stack = 'all',
    [ValidateNotNullOrEmpty()][string]$Workspace = 'dev',
    [ValidateNotNullOrEmpty()][string]$Soar = 'servicenow-oidc',
    [ValidateNotNullOrEmpty()][string]$StateKeyPrefix = 'azure-soc-accelerator',
    [string]$ConftestPoliciesPath = $env:LDO_CONFTEST_POLICIES,
    [ValidateNotNullOrEmpty()][string]$LdoGo = $(if ($env:LDO_GO) { $env:LDO_GO } else { 'ldo-go' }),
    [switch]$PrintOnly
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

# SOC_PRINT_ONLY in the environment is -PrintOnly, as it is for `just`, so the script run on its own
# with it set prints and stops too, rather than planning and applying.
if ($env:SOC_PRINT_ONLY) {
    $PrintOnly = [switch]::Present
}

$repoRoot = Split-Path -Parent $PSScriptRoot
$stacksRoot = Join-Path $repoRoot 'stacks'
$soarStack = "soar-$Soar"

if (-not (Test-Path (Join-Path $stacksRoot $soarStack))) {
    $soarStacks = (Get-ChildItem -Path $stacksRoot -Directory -Filter 'soar-*').Name -join ', '
    throw "There is no stack $soarStack. The SOAR stacks are: $soarStacks."
}

# all is the platform, what raises incidents, the one SOAR, then the dashboard and alerts, last so
# that the dashboard pins the SOAR's resources. A destroy takes them the other way round: the SOAR
# reads the platform, so it has to go before it.
$names = switch ($Stack) {
    'all' {
        if ($Operation -eq 'destroy') { @('observability', $soarStack, 'content', 'platform') }
        else { @('platform', 'content', $soarStack, 'observability') }
    }
    'soar' { @($soarStack) }
    default { @($Stack) }
}

Import-Module LibreDevOpsHelpers -Force
Set-LdoLogFormat -Format Text

# Names in the order given; a numbered folder answers to its name without the number. A stack's
# prerequisites are a folder inside it, applied once before it by someone who may change Microsoft
# Entra ID and destroyed after it, so only their own name takes them, and all never does:
# prerequisites for the SOAR's, <stack>-prerequisites for any other stack's.
if ($Stack -eq 'prerequisites' -or $Stack -match '^(?<owner>[A-Za-z0-9._-]+)-prerequisites$') {
    $owner = if ($Stack -eq 'prerequisites') { $soarStack } else { $Matches.owner }
    $prerequisites = Join-Path $stacksRoot $owner 'prerequisites'
    if (-not (Test-Path -Path (Join-Path $prerequisites '*.tf'))) {
        throw "There is no stacks/$owner/prerequisites folder: nothing has to be applied before $owner."
    }
    $folders = @((Resolve-Path -LiteralPath $prerequisites).Path)
}
else {
    $folders = @(Get-LdoTerraformStackFolders -CodeRoot $stacksRoot -StacksToRun $names)
}

if ($PrintOnly) {
    $order = ($folders | ForEach-Object { [System.IO.Path]::GetRelativePath($stacksRoot, $_) }) -join ', '
    Write-Output "$Operation, workspace ${Workspace}: $order"
    return
}

$resourceGroup = $env:TFSTATE_RESOURCE_GROUP
$storageAccount = $env:TFSTATE_STORAGE_ACCOUNT
$container = $env:TFSTATE_BLOB_CONTAINER
if (-not ($resourceGroup -and $storageAccount -and $container)) {
    throw 'Set TFSTATE_RESOURCE_GROUP, TFSTATE_STORAGE_ACCOUNT and TFSTATE_BLOB_CONTAINER: where the state is kept.'
}

Set-LdoTraceContext -Generate
Clear-LdoFinding

$tflintConfig = Join-Path $repoRoot '.tflint.hcl'
$firewallOpened = $false
$policiesClone = $null
try {
    # The policies each plan is checked against: a folder given, or the ones the action uses.
    $policies = $null
    if ($Operation -ne 'destroy') {
        if (-not (Get-Command conftest -ErrorAction SilentlyContinue)) {
            Write-LdoLog -Level WARN -Message 'conftest is not installed, so the plans are not checked against the policies the deploy workflow checks them against.'
        }
        elseif ($ConftestPoliciesPath) {
            $policies = (Resolve-Path -LiteralPath $ConftestPoliciesPath).Path
        }
        else {
            $policiesClone = Join-Path ([System.IO.Path]::GetTempPath()) ('ldo-conftest-policies-' + [guid]::NewGuid())
            & git clone --quiet --depth 1 --branch main https://github.com/libre-devops/terraform-rego-policies.git $policiesClone
            if ($LASTEXITCODE -ne 0) { throw 'Could not clone the Conftest policies from libre-devops/terraform-rego-policies.' }
            $policies = Join-Path $policiesClone 'policies'
        }
    }

    # The state account refuses every address but the ones it is told. This adds this machine's for
    # the run, and the finally block takes it away again whatever happens. A new rule takes up to a
    # minute to apply, and until then the account answers 403 AuthorizationFailure, so wait before
    # the first init and let each init try again.
    Add-LdoStorageCurrentIpRule -ResourceGroup $resourceGroup -StorageAccountName $storageAccount
    $firewallOpened = $true
    Write-LdoLog -Level INFO -Message 'Waiting 30 seconds for the state account to apply the new rule.'
    Start-Sleep -Seconds 30

    foreach ($path in $folders) {
        Write-LdoLog -Level INFO -Message "Stack: $([System.IO.Path]::GetRelativePath($stacksRoot, $path))"

        # A plan an earlier run left here would be scanned by trivy as if it were the code, past the
        # waivers, which are scoped to the code's paths. Each stack starts without one, as the
        # action's fresh checkout does.
        Get-ChildItem -LiteralPath $path -File -Filter 'tfplan*' | Remove-Item -Force
        Invoke-LdoTerraformFmtCheck -CodePath $path

        # No -upgrade, so init keeps to the stack's committed lock file. The key is worked out from
        # the prefix and the folder, as the action works it out.
        foreach ($attempt in 1..4) {
            try {
                Invoke-LdoTerraformInit -CodePath $path -CreateBackendKey -BackendKeyPrefix $StateKeyPrefix -InitArgs @(
                    '-reconfigure',
                    "-backend-config=resource_group_name=$resourceGroup",
                    "-backend-config=storage_account_name=$storageAccount",
                    "-backend-config=container_name=$container"
                )
                break
            }
            catch {
                if ($attempt -eq 4) { throw }
                Write-LdoLog -Level WARN -Message "terraform init failed (attempt $attempt of 4): the state account may not have applied the rule yet. Trying again in 30 seconds."
                Start-Sleep -Seconds 30
            }
        }
        Invoke-LdoTerraformWorkspaceSelect -CodePath $path -WorkspaceName $Workspace
        Invoke-LdoTerraformValidate -CodePath $path

        if ($Operation -eq 'destroy') {
            Invoke-LdoTerraformPlanDestroy -CodePath $path
            Invoke-LdoTerraformDestroy -CodePath $path -SkipApprove
            continue
        }

        # tflint reads every folder under the stack's, and the modules each one calls. A stack's
        # prerequisites are a folder inside it with a state of their own, applied once, and often by
        # someone else: on a machine that never initialised them the lint finds no modules there
        # and stops. So they are initialised first, with no backend, since none of their state is
        # read. The deploy workflows do the same before the action lints.
        $nested = Join-Path $path 'prerequisites'
        if (Test-Path -Path (Join-Path $nested '*.tf')) {
            Invoke-LdoTerraformInit -CodePath $nested -InitArgs @('-backend=false', '-input=false')
        }

        # The waivers in .trivyignore.yaml at the top of the repository are found from the stack.
        Invoke-LdoTfLint -CodePath $path -ConfigFile $tflintConfig
        Invoke-LdoTrivy -CodePath $path
        Invoke-LdoTerraformPlan -CodePath $path
        $planJson = Convert-LdoTerraformPlanToJson -CodePath $path -PassThru
        if ($policies) {
            Invoke-LdoConftest -PlanJsonPath $planJson -PolicyPath $policies
        }
        Show-LdoFindingsSummary

        # Azure's own verdict on each Logic App the plan creates or changes, read from the saved plan
        # the apply carries out. A refusal, or no answer, stops the run before anything is applied.
        & python3 (Join-Path $PSScriptRoot 'validate_plan_workflows.py') $planJson --ldo-go $LdoGo
        if ($LASTEXITCODE -ne 0) {
            throw "Azure would refuse a Logic App in the plan for $([System.IO.Path]::GetRelativePath($stacksRoot, $path)), or could not be asked: see above. Nothing was applied."
        }

        if ($Operation -eq 'apply') {
            Invoke-LdoTerraformApply -CodePath $path -SkipApprove
        }
    }
}
finally {
    if ($firewallOpened) {
        Remove-LdoStorageCurrentIpRule -ResourceGroup $resourceGroup -StorageAccountName $storageAccount
    }
    # Each stack folder is left as the offline checks expect it. No plan: a plan's JSON can hold
    # sensitive values in plain text, `just scan` would read it as code, and the output above has
    # shown it. No remote backend settings or selected workspace: `just check` would try to reach the
    # state through the firewall shut above. The state itself is remote, and untouched.
    foreach ($path in $folders) {
        Get-ChildItem -LiteralPath $path -File -Filter 'tfplan*' -ErrorAction SilentlyContinue | Remove-Item -Force
        foreach ($cached in 'terraform.tfstate', 'environment') {
            Remove-Item -LiteralPath (Join-Path $path ".terraform/$cached") -Force -ErrorAction SilentlyContinue
        }
    }
    if ($policiesClone -and (Test-Path $policiesClone)) {
        Remove-Item -LiteralPath $policiesClone -Recurse -Force -ErrorAction SilentlyContinue
    }
}
