# Plans and applies the folder against mocked providers: no sign-in, and nothing created. It proves
# the app registration is named for the environment, and that the audience the SOAR stack is given
# is the api:// identifier minted from its application id, which is the id the Forge app is given.

mock_provider "azuread" {}
mock_provider "random" {}
mock_provider "time" {}

override_data {
  target = data.azuread_client_config.current
  values = {
    object_id = "44444444-4444-4444-4444-444444444444"
  }
}

run "the_app_registration_is_named_for_the_environment" {
  command = plan

  assert {
    condition     = output.display_name == "Jira inbound (default)"
    error_message = "The app registration should be named Jira inbound (<workspace>)."
  }
}

run "the_audience_is_the_minted_identifier" {
  # Applied against the mocks, so the application id, and the identifier built from it, are known.
  command = apply

  override_resource {
    target = module.jira_inbound.azuread_application_registration.this
    values = {
      id        = "/applications/66666666-6666-6666-6666-666666666666"
      client_id = "77777777-7777-7777-7777-777777777777"
    }
  }

  assert {
    condition     = output.jira_audience == "api://77777777-7777-7777-7777-777777777777"
    error_message = "jira_audience should be api://<application id>, the identifier the module minted."
  }

  assert {
    condition     = output.application_client_id == "77777777-7777-7777-7777-777777777777"
    error_message = "application_client_id should be the app registration's application id, which the Forge app is given as ENTRA_AUDIENCE."
  }
}

run "an_owner_that_is_not_an_object_id_is_refused" {
  command = plan

  variables {
    owners = ["someone@example.com"]
  }

  expect_failures = [var.owners]
}
