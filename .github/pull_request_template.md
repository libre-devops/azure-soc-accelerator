## What this changes

<!-- The stack, Logic App or content added, changed or removed, and why. -->

## How it was checked

- [ ] `just ci` passes on my machine: formatting, validate, tflint, trivy, the Logic App definitions, the tests (the Jira app's included) and the secret scan
- [ ] If it was planned against a subscription, what the plan adds, changes and destroys is summarised below, and nothing is replaced that should not be

## For the reviewer

- [ ] Names follow the [Libre DevOps naming convention](https://libredevops.org/docs/documents/azure-naming-convention/)
- [ ] Every value one stack takes from another is read in that stack's `upstream.tf`
- [ ] No secret, subscription id, tenant id or object id anywhere in the change
