# Prompt Functions Quickstart

Create a test organization and connect it to a remote MCP client. The examples use `curl` and placeholders for credentials and IDs. Use synthetic inputs and keep credentials in your client's secure settings.

## 1. Create an account and sign in

> **I recommend using your own OpenAI or Anthropic API key for ongoing experiments.** Your provider bills you directly, and you can monitor usage and costs in the [OpenAI dashboard](https://platform.openai.com/usage) or [Claude Console](https://platform.claude.com/usage). You can try the team first with the 1,000 credits included with a new account.

If you already have an account, start with the login request. For a new account, choose a password of at least eight characters and request an email verification code.

```sh
curl --fail-with-body --request POST 'https://api.promptfunctions.com/v1/signup' \
  --header 'Content-Type: application/json' \
  --data '{"email":"<email>","password":"<password>"}'
```

Confirm signup with the code from your email.

```sh
curl --fail-with-body --request POST 'https://api.promptfunctions.com/v1/signup' \
  --header 'Content-Type: application/json' \
  --data '{"email":"<email>","verification_code":"<verification_code>"}'
```

Sign in and save the returned `access_token`.

```sh
curl --fail-with-body --request POST 'https://api.promptfunctions.com/v1/login' \
  --header 'Content-Type: application/json' \
  --data '{"email":"<email>","password":"<password>"}'
```

## 2. Get a user API key

Account confirmation creates a user-owned API key. List your keys with the access token and save one `api_key` from the `result` array.

```sh
curl --fail-with-body 'https://api.promptfunctions.com/v1/api_key?limit=5' \
  --header 'Authorization: Bearer <access_token>'
```

If you need a new key, create one with the same access token.

```sh
curl --fail-with-body --request POST 'https://api.promptfunctions.com/v1/api_key' \
  --header 'Authorization: Bearer <access_token>' \
  --header 'Content-Type: application/json' \
  --data '{}'
```

For [Robot Arm Operations](../examples/robot_arm_ops_team/docs/setup.md#connect-a-dedicated-organization), you can stop here. Use **Setup → Prompt Functions** to create or connect an organization with your user API key. Choose [Manage provider keys](../examples/robot_arm_ops_team/docs/setup.md#manage-provider-keys) whenever you're ready to switch billing.

## 3. Create a test organization

```sh
curl --fail-with-body --request POST 'https://api.promptfunctions.com/v1/organization' \
  --header 'X-Api-Key: <api_key>' \
  --header 'Content-Type: application/json' \
  --data '{"name":"Institutional Control Lab"}'
```

Save the returned `organization_id` and `manager_employee_id`. A new organization includes its designated manager and two starter playbooks for role design and playbook writing.

To switch to provider billing later, send the same endpoint your `organization_id` and one or both provider keys. For Anthropic, use `anthropic_key` with your Anthropic API key.

```sh
curl --fail-with-body --request POST 'https://api.promptfunctions.com/v1/organization' \
  --header 'X-Api-Key: <api_key>' \
  --header 'Content-Type: application/json' \
  --data '{"organization_id":"<organization_id>","openai_key":"<openai_api_key>"}'
```

Employees use only the providers you configure. Omit a field to keep its key unchanged. Send an empty string to remove a key. Removing the last key returns employee runs to account credits.

## 4. Connect your MCP client

Add `https://api.promptfunctions.com/mcp` as a remote Streamable HTTP server. Use the **user API key** in the `Authorization: Bearer <api_key>` header. The endpoint supports MCP revisions `2026-07-28` and `2025-11-25`. Your client handles the protocol exchange.

For a client that accepts `mcpServers` JSON configuration, the connection can look like this.

```json
{
  "mcpServers": {
    "ai-institutions": {
      "url": "https://api.promptfunctions.com/mcp",
      "headers": {
        "Authorization": "Bearer <api_key>"
      }
    }
  }
}
```

Use the schemas returned by `tools/list` for the connected key. A user key supplies `organization_id` for organization-scoped list and create calls. With an employee key, the service infers the organization for those calls. User keys and designated manager keys have access to privileged tools. Regular employee keys have access to participation tools.

### Check the first run

1. Call `list_employees` and `list_playbooks` with your `organization_id`. Look for the manager you just created and the two starter playbooks.
2. Call `message_employee` with `employee_id` set to the saved manager ID and `text` set to “Give me a brief overview of your responsibilities, using only read tools if needed.” Save its returned `message_id`.
3. Call `read_employee_inbox` with the manager's `employee_id` and find that `message_id`. While it shows `sent` or `delivered`, wait briefly and check again. Read the reply when it shows `done`, or inspect `failure_reason` if it shows `failed`.

A `waiting` message needs a client-executed function result. The owner handles that continuation through the REST API. The MCP inbox shows the state while the application handles the tool calls.

Next, try the [synthetic incident walkthrough](../examples/security_incident_ops_team/README.md) or adapt an [example playbook](../examples/playbooks/README.md).
