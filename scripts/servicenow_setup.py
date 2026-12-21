#!/usr/bin/env python3
"""Set a ServiceNow instance up to accept the ticket Logic App's managed identity.

The ticket Logic App calls the ServiceNow Table API with a token Microsoft Entra ID issued to its
managed identity. ServiceNow accepts that token once it holds three records and one role, which
this script creates through the Table API, signed in as an administrator of the instance:

  1. an OIDC provider configuration that points at the tenant's signing keys and maps the token's
     oid claim (the identity's object id) to a user's user ID;
  2. an OIDC entity whose client id is the token's audience: the app registration that stands for
     the instance;
  3. a user whose user ID is the identity's object id, allowed web service access only;
  4. the roles that user needs to raise and update tickets.

It can be run again at any time: each record is looked up first and updated in place, so nothing is
made twice. docs/servicenow.md explains each setting and what a wrong one looks like.

--teardown undoes step 3 for identities that are gone. A ticket identity is made with the SOAR stack
and goes with it, so each build leaves a user behind for an identity that no longer exists. It finds
the users this script made, by the names it gives them, asks Microsoft Entra ID (as whoever the
Azure CLI is signed in as) whether each one's identity is still there, and deactivates each user
whose identity is gone, or with --delete deletes it. A user whose identity is still there, such as
another environment's, is kept, and so is --identity-object-id's. Anything but a clear answer from
Entra ID stops the run before that user is touched. Running setup again makes a deactivated user
active again.

The instance is --instance-url, else SERVICENOW_INSTANCE_URL, else ldo's SNOW_INSTANCE_URL. The
administrator's password is read from SERVICENOW_PASSWORD; else from ldo's SNOW_INSTANCE_PASSWORD,
but only when the instance is the one ldo's SNOW_INSTANCE_URL names, so a password kept for one
instance is never sent to another; else it is asked for without echo. It is sent only to the
instance, over HTTPS, and never printed.

Usage:
  servicenow_setup.py [--instance-url URL] --tenant-id ID --audience-client-id ID \\
      --identity-object-id ID [--role NAME ...] [--username NAME] [--dry-run]
  servicenow_setup.py [--instance-url URL] --show-choices [--table NAME] [--username NAME]
  servicenow_setup.py [--instance-url URL] --show-ticket TICKET [--identity-object-id ID] [--table NAME]
  servicenow_setup.py [--instance-url URL] --teardown [--identity-object-id ID] [--delete] [--dry-run]

`just servicenow-setup`, `just servicenow-choices`, `just servicenow-ticket` and
`just servicenow-teardown` run it with the ids looked up for you. --show-choices and --show-ticket
only read, and so does --teardown with --dry-run.
"""

import argparse
import base64
import getpass
import json
import os
import re
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request

GUID = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")
TABLE_NAME = re.compile(r"^[a-z][a-z0-9_]*$")
# A ticket number as ServiceNow prints them: a prefix such as SIR or INC, then digits.
TICKET_NUMBER = re.compile(r"^[A-Za-z]{2,10}[0-9]{4,}$")
# An instance's name alone, such as dev12345, means https://dev12345.service-now.com, as ldo reads it.
INSTANCE_NAME = re.compile(r"^[a-z0-9][a-z0-9-]*$")
LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}
GRAPH = "https://graph.microsoft.com"
# The last name setup gives every user it makes, which is how --teardown finds them.
IDENTITY_USER = "(managed identity)"


class Refused(Exception):
    """The instance, or an argument, stopped the run. The text is what the operator is told."""


class NoRedirects(urllib.request.HTTPRedirectHandler):
    """Refuse every redirect, so the sign-in is never sent on to another address.

    The Table API does not redirect. A developer instance that is asleep does, to a page that wakes
    it, and following that would hand the administrator's sign-in to wherever it points.
    """

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        target = urllib.parse.urlsplit(newurl).netloc or newurl
        raise Refused(
            f"The instance answered with a redirect to {target}. A developer instance that is asleep "
            "does this: wake it in the ServiceNow developer portal, then run this again."
        )


class NoGraphRedirects(urllib.request.HTTPRedirectHandler):
    """Refuse every redirect from Microsoft Graph, which never sends one, so the token is never sent on."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise Refused("Microsoft Graph answered with a redirect, which is not followed with a token. Nothing more was changed.")


class Instance:
    """The Table API of one ServiceNow instance, signed in as one administrator."""

    def __init__(self, url, username, password):
        self.base = url.rstrip("/")
        token = base64.b64encode(f"{username}:{password}".encode("utf-8")).decode("ascii")
        self.authorisation = f"Basic {token}"
        self.opener = urllib.request.build_opener(NoRedirects)

    def call(self, method, path, query=None, body=None):
        """Make one Table API call and return its result."""
        url = f"{self.base}{path}"
        if query:
            url += "?" + urllib.parse.urlencode(query)
        data = json.dumps(body).encode("utf-8") if body is not None else None
        request = urllib.request.Request(url, data=data, method=method)
        request.add_header("Authorization", self.authorisation)
        request.add_header("Accept", "application/json")
        if data is not None:
            request.add_header("Content-Type", "application/json")
        try:
            with self.opener.open(request, timeout=60) as response:
                text = response.read().decode("utf-8")
                # A delete answers 204 with no body.
                return json.loads(text).get("result") if text.strip() else None
        except urllib.error.HTTPError as error:
            detail = error.read().decode("utf-8", "replace").strip()[:600]
            hint = ""
            if error.code == 401:
                hint = " The user name or password was not accepted."
            elif error.code == 403:
                hint = " The account is not allowed to do this: it needs the admin role."
            raise Refused(f"{method} {path} was refused with HTTP {error.code}.{hint} {detail}".strip()) from error
        except urllib.error.URLError as error:
            raise Refused(f"The instance could not be reached at {self.base}: {error.reason}") from error
        except json.JSONDecodeError as error:
            raise Refused(
                f"{method} {path} did not answer with JSON. An instance that is asleep, or an address "
                "that is not a ServiceNow instance, does this."
            ) from error

    def find(self, table, query, fields="sys_id"):
        """Return the first record that matches, or None."""
        found = self.call(
            "GET",
            f"/api/now/table/{table}",
            {"sysparm_query": query, "sysparm_fields": fields, "sysparm_limit": "1"},
        )
        return found[0] if found else None

    def ensure(self, table, query, fields, what):
        """Create the record, or update the one that is there, and return its sys_id."""
        found = self.find(table, query)
        if found:
            self.call("PATCH", f"/api/now/table/{table}/{found['sys_id']}", body=fields)
            print(f"updated  {what}")
            return found["sys_id"]
        created = self.call("POST", f"/api/now/table/{table}", body=fields)
        print(f"created  {what}")
        return created["sys_id"]


class Directory:
    """Microsoft Entra ID, read as whoever the Azure CLI is signed in as."""

    def __init__(self, run=subprocess.run, opener=None, base=GRAPH):
        self.run = run
        self.opener = opener or urllib.request.build_opener(NoGraphRedirects)
        self.base = base
        self.token = None

    def access_token(self):
        if self.token is None:
            try:
                done = self.run(
                    ["az", "account", "get-access-token", "--resource", GRAPH, "--query", "accessToken", "--output", "tsv"],
                    capture_output=True, text=True, check=False,
                )
            except FileNotFoundError as error:
                raise Refused("The Azure CLI (az) is not installed, so there is no asking Microsoft Entra ID which identities exist.") from error
            if done.returncode != 0 or not done.stdout.strip():
                raise Refused(f"The Azure CLI gave no token for Microsoft Graph: {done.stderr.strip()[:300]} Sign in with az login.")
            self.token = done.stdout.strip()
        return self.token

    def exists(self, object_id):
        """Whether the tenant has a service principal with this object id. A managed identity is one,
        under its principal id. Only a 200 or a 404 is an answer: anything else stops the run, so a
        user is never taken for orphaned because the question could not be asked."""
        request = urllib.request.Request(f"{self.base}/v1.0/servicePrincipals/{object_id}?$select=id", method="GET")
        request.add_header("Authorization", f"Bearer {self.access_token()}")
        request.add_header("Accept", "application/json")
        try:
            with self.opener.open(request, timeout=60):
                return True
        except urllib.error.HTTPError as error:
            error.close()
            if error.code == 404:
                return False
            raise Refused(
                f"Microsoft Entra ID did not say whether the identity {object_id} exists (HTTP {error.code}), "
                "so nothing more was changed."
            ) from error
        except urllib.error.URLError as error:
            raise Refused(f"Microsoft Graph could not be reached: {error.reason}. Nothing more was changed.") from error


def records(arguments):
    """The records the instance needs, in the order they are written."""
    authority = f"https://login.microsoftonline.com/{arguments.tenant_id}/v2.0"
    return {
        "provider": {
            "name": arguments.provider_name,
            "oidc_url": f"{authority}/.well-known/openid-configuration",
            "issuer_uri": authority,
            # The oid claim is the identity's object id, and the user below carries it as its user ID.
            "user_claim": "oid",
            "user_field": "user_name",
            # A managed identity reuses its token until the token expires, so a check that each
            # token is used once refuses the second call. Entra ID names the claim uti, not jti.
            "enable_jti_verification": "false",
            "jti_claim": "uti",
            "active": "true",
        },
        "entity": {
            "name": arguments.entity_name,
            # A token is accepted when its audience is this value.
            "client_id": arguments.audience_client_id,
            "type": "oauth_provider",
            # Left at its default, opaque, the entity never tries to read the token and every call
            # is answered 401.
            "token_format": "jwt",
            "active": "true",
        },
        "user": {
            "user_name": arguments.identity_object_id,
            "first_name": arguments.user_label,
            "last_name": "(managed identity)",
            "web_service_access_only": "true",
            "active": "true",
        },
    }


def set_up(instance, arguments):
    """Write the trust, the user and its roles."""
    if not instance.find("sys_db_object", f"name={arguments.table}", "name"):
        raise Refused(
            f"The table {arguments.table} does not exist on this instance. For sn_si_incident, install "
            "the Security Incident Response application first (System Definition > Plugins)."
        )

    wanted = records(arguments)
    provider_id = instance.ensure(
        "oidc_provider_configuration",
        f"name={arguments.provider_name}",
        wanted["provider"],
        f"OIDC provider configuration: {arguments.provider_name}",
    )
    instance.ensure(
        "oauth_oidc_entity",
        f"name={arguments.entity_name}",
        {**wanted["entity"], "oidc_provider_configuration": provider_id},
        f"OIDC entity: {arguments.entity_name}",
    )
    user_id = instance.ensure(
        "sys_user",
        f"user_name={arguments.identity_object_id}",
        wanted["user"],
        f"user: {arguments.identity_object_id}",
    )

    for name in arguments.role:
        role = instance.find("sys_user_role", f"name={name}")
        if not role:
            raise Refused(f"The role {name} does not exist on this instance, so it was not granted.")
        if instance.find("sys_user_has_role", f"user={user_id}^role={role['sys_id']}"):
            print(f"held     role: {name}")
        else:
            instance.call("POST", "/api/now/table/sys_user_has_role", body={"user": user_id, "role": role["sys_id"]})
            print(f"granted  role: {name}")


def tear_down(instance, directory, arguments):
    """Deactivate, or delete, the users this script made for identities that are gone."""
    found = instance.call(
        "GET",
        "/api/now/table/sys_user",
        {
            "sysparm_query": f"last_name={IDENTITY_USER}^first_name={arguments.user_label}^web_service_access_only=true^ORDERBYsys_created_on",
            "sysparm_fields": "sys_id,user_name,active,sys_created_on",
            "sysparm_limit": "500",
        },
    ) or []
    # setup gives a user an identity's object id as its user ID, so any other is not one of its users.
    users = [user for user in found if GUID.match(user.get("user_name") or "")]
    if not users:
        print("No user here is one setup made for a ticket identity.")
        return
    ours = (arguments.identity_object_id or "").lower()
    gone = 0
    for user in users:
        object_id, made = user["user_name"], user.get("sys_created_on") or "at a time not given"
        if object_id.lower() == ours:
            print(f"kept     user: {object_id}, this environment's ticket identity")
            continue
        if directory.exists(object_id):
            print(f"kept     user: {object_id}, whose identity Microsoft Entra ID still has")
            continue
        gone += 1
        if arguments.delete:
            if not arguments.dry_run:
                instance.call("DELETE", f"/api/now/table/sys_user/{user['sys_id']}")
            print(f"{'would delete' if arguments.dry_run else 'deleted'} user: {object_id}, made {made}: its identity is gone")
        elif str(user.get("active")).lower() == "false":
            print(f"inactive user: {object_id}, made {made}: its identity is gone, and the user is inactive already")
        else:
            if not arguments.dry_run:
                instance.call("PATCH", f"/api/now/table/sys_user/{user['sys_id']}", body={"active": "false"})
            print(f"{'would deactivate' if arguments.dry_run else 'deactivated'} user: {object_id}, made {made}: its identity is gone")
    kept = len(users) - gone
    print(f"{len(users)} user(s) setup made: {kept} kept, {gone} whose identity is gone.")


def show_choices(instance, table):
    """Print the values the table's state, severity and close code fields take on this instance."""
    for field in ("state", "severity", "close_code"):
        found = instance.call(
            "GET",
            "/api/now/table/sys_choice",
            {
                "sysparm_query": f"name={table}^element={field}^inactive=false^ORDERBYsequence",
                "sysparm_fields": "value,label",
            },
        )
        print(f"{table}.{field}")
        if not found:
            print("  none defined on this table: the field takes its choices from a parent table, such as task")
        for choice in found or []:
            print(f"  {choice.get('value', ''):>6}  {choice.get('label', '')}")


TICKET_FIELDS = (
    "number,state,severity,short_description,correlation_id,"
    "sys_created_by,sys_created_on,sys_updated_by,sys_updated_on,closed_at,close_notes"
)


def show_ticket(instance, table, ticket, identity_object_id=None):
    """Print the ticket with this number, or every ticket raised under this correlation id. Changes nothing.

    More than one ticket for a correlation id is a duplicate the ticket Logic App's lookup should
    have stopped, so it is called out.
    """
    field = "correlation_id" if GUID.match(ticket) else "number"
    found = instance.call(
        "GET",
        f"/api/now/table/{table}",
        {
            "sysparm_query": f"{field}={ticket}",
            "sysparm_fields": TICKET_FIELDS,
            "sysparm_display_value": "true",
            "sysparm_limit": "10",
        },
    )
    if not found:
        print(f"No record in {table} has {field} {ticket}.")
        return 1
    for record in found:
        print(f"{record.get('number')}  {record.get('state')}  severity {record.get('severity')}")
        print(f"  {record.get('short_description')}")
        print(f"  correlation id  {record.get('correlation_id')}")
        print(f"  created         {record.get('sys_created_on')} by {record.get('sys_created_by')}")
        print(f"  updated         {record.get('sys_updated_on')} by {record.get('sys_updated_by')}")
        if identity_object_id:
            raised = record.get("sys_created_by", "").lower() == identity_object_id.lower()
            print(f"  raised by the ticket identity: {'yes' if raised else 'no'}")
        if record.get("closed_at"):
            print(f"  closed          {record.get('closed_at')}")
            print(f"  close notes     {record.get('close_notes')}")
    if field == "correlation_id" and len(found) > 1:
        print(f"{len(found)} tickets carry this correlation id: one incident should have one ticket.")
        return 1
    return 0


def instance_address(value):
    """The instance's address: a name alone becomes https://<name>.service-now.com."""
    value = (value or "").strip()
    return f"https://{value}.service-now.com" if INSTANCE_NAME.match(value) else value


def same_instance(first, second):
    """Whether two addresses name the same instance."""
    hosts = {urllib.parse.urlsplit(instance_address(value).lower()).netloc for value in (first, second)}
    return len(hosts) == 1 and "" not in hosts


def sign_in(arguments, environ=None, ask=None):
    """The administrator's user name and password, and where they were found.

    SERVICENOW_USERNAME and SERVICENOW_PASSWORD come first. ldo's SNOW_INSTANCE_USERNAME and
    SNOW_INSTANCE_PASSWORD come next, and only for the instance ldo's SNOW_INSTANCE_URL names, signed in
    as ldo's user. Anything else is asked for.
    """
    environ = os.environ if environ is None else environ
    ask = ask or getpass.getpass
    if environ.get("SERVICENOW_PASSWORD"):
        username = arguments.username or environ.get("SERVICENOW_USERNAME") or "admin"
        return username, environ["SERVICENOW_PASSWORD"], "SERVICENOW_PASSWORD"
    ldo_username = environ.get("SNOW_INSTANCE_USERNAME") or "admin"
    if (
        environ.get("SNOW_INSTANCE_PASSWORD")
        and same_instance(environ.get("SNOW_INSTANCE_URL", ""), arguments.instance_url)
        and arguments.username in (None, ldo_username)
    ):
        return ldo_username, environ["SNOW_INSTANCE_PASSWORD"], "ldo's SNOW_INSTANCE_PASSWORD"
    username = arguments.username or environ.get("SERVICENOW_USERNAME") or "admin"
    return username, ask(f"Password for {username}: "), "the prompt"


def parse(argv):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument(
        "--instance-url",
        default=os.environ.get("SERVICENOW_INSTANCE_URL") or os.environ.get("SNOW_INSTANCE_URL"),
        help="the instance, such as https://example.service-now.com, or its name alone (default: SERVICENOW_INSTANCE_URL, else ldo's SNOW_INSTANCE_URL)",
    )
    parser.add_argument("--tenant-id", help="the Microsoft Entra tenant id")
    parser.add_argument("--audience-client-id", help="application id of the app registration that stands for the instance")
    parser.add_argument("--identity-object-id", help="object id of ServiceNow's ticket identity: the output ticket_identity_principal_id of stacks/soar-servicenow-oidc")
    parser.add_argument("--role", action="append", help="a role to grant the user; repeat for more (default: sn_si.basic)")
    parser.add_argument("--table", default="sn_si_incident", help="the table tickets are raised in (default: sn_si_incident)")
    parser.add_argument("--user-label", default="Microsoft Sentinel ticket automation", help="the user's display name")
    parser.add_argument("--provider-name", default="Microsoft Entra ID (ticket automation)", help="name of the OIDC provider configuration")
    parser.add_argument("--entity-name", default="Microsoft Sentinel ticket automation", help="name of the OIDC entity")
    parser.add_argument("--username", help="the administrator to sign in as (default: SERVICENOW_USERNAME, else ldo's SNOW_INSTANCE_USERNAME on ldo's instance, else admin)")
    parser.add_argument("--show-choices", action="store_true", help="list the table's state, severity and close code values, and change nothing")
    parser.add_argument("--show-ticket", metavar="TICKET", help="show the ticket with this number, or the tickets raised under this correlation id, and change nothing")
    parser.add_argument("--dry-run", action="store_true", help="print the records that would be written, and call nothing; with --teardown, say what would change, and change nothing")
    parser.add_argument("--teardown", action="store_true", help="deactivate the users setup made for ticket identities Microsoft Entra ID no longer has")
    parser.add_argument("--delete", action="store_true", help="with --teardown, delete those users rather than deactivate them")
    arguments = parser.parse_args(argv)

    if not arguments.instance_url:
        parser.error("--instance-url is needed, or SERVICENOW_INSTANCE_URL, or ldo's SNOW_INSTANCE_URL")
    arguments.instance_url = instance_address(arguments.instance_url)
    url = urllib.parse.urlsplit(arguments.instance_url)
    if url.scheme != "https" and not (url.scheme == "http" and url.hostname in LOCAL_HOSTS):
        parser.error("--instance-url must be an https address: the sign-in is sent to it")
    if not url.hostname or url.path not in ("", "/") or url.query or url.fragment:
        parser.error("--instance-url must be the instance alone, such as https://example.service-now.com")
    if not TABLE_NAME.match(arguments.table):
        parser.error("--table must be a table name, such as sn_si_incident")

    if arguments.delete and not arguments.teardown:
        parser.error("--delete goes with --teardown")
    if arguments.teardown:
        if arguments.show_choices or arguments.show_ticket is not None:
            parser.error("--teardown goes alone, without --show-choices or --show-ticket")
        if arguments.identity_object_id and not GUID.match(arguments.identity_object_id):
            parser.error("--identity-object-id must be a GUID")
        # The label goes into the Table API's encoded query, where ^ would start another condition.
        if "^" in arguments.user_label or "\n" in arguments.user_label:
            parser.error("--user-label cannot hold ^ or a line break")
    elif arguments.show_ticket is not None:
        # Both forms are checked, because the value goes into the Table API's encoded query.
        if not (GUID.match(arguments.show_ticket) or TICKET_NUMBER.match(arguments.show_ticket)):
            parser.error("--show-ticket takes a ticket number, such as SIR0010001, or a correlation id")
        if arguments.identity_object_id and not GUID.match(arguments.identity_object_id):
            parser.error("--identity-object-id must be a GUID")
    elif not arguments.show_choices:
        for flag in ("tenant_id", "audience_client_id", "identity_object_id"):
            value = getattr(arguments, flag)
            if not value or not GUID.match(value):
                parser.error(f"--{flag.replace('_', '-')} is needed, and must be a GUID")
    arguments.role = arguments.role or ["sn_si.basic"]
    return arguments


def main(argv=None, directory=None):
    arguments = parse(sys.argv[1:] if argv is None else argv)

    if arguments.dry_run and not (arguments.show_choices or arguments.show_ticket or arguments.teardown):
        print(f"Nothing is called. These records would be written to {arguments.instance_url.rstrip('/')}:")
        print(json.dumps(records(arguments), indent=2))
        print(f"Roles granted to the user: {', '.join(arguments.role)}")
        return 0

    username, password, source = sign_in(arguments)
    print(f"Signing in to {arguments.instance_url.rstrip('/')} as {username}, with the password from {source}.")
    instance = Instance(arguments.instance_url, username, password)
    try:
        if arguments.show_choices:
            show_choices(instance, arguments.table)
            return 0
        if arguments.show_ticket:
            return show_ticket(instance, arguments.table, arguments.show_ticket, arguments.identity_object_id)
        if arguments.teardown:
            tear_down(instance, directory or Directory(), arguments)
            return 0
        set_up(instance, arguments)
    except Refused as refused:
        print(str(refused), file=sys.stderr)
        return 1

    print()
    print("The instance now accepts the ticket identity. Values for stacks/soar-servicenow-oidc:")
    print(f'  servicenow_instance_url = "{arguments.instance_url.rstrip("/")}"')
    print(f'  servicenow_audience     = "api://{arguments.audience_client_id}"')
    return 0


if __name__ == "__main__":
    sys.exit(main())
