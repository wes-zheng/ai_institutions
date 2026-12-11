# Prompt Functions Quickstart

Create a test organization and connect it to a remote MCP client. The examples use `curl` and placeholders for credentials and IDs. Use synthetic inputs and keep credentials in your client's secure settings.

## 1. Create an account and sign in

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

## 3. Create a test organization

```sh
curl --fail-with-body --request POST 'https://api.promptfunctions.com/v1/organization' \
  --header 'X-Api-Key: <api_key>' \
  --header 'Content-Type: application/json' \
  --data '{"name":"Institutional Control Lab"}'
```

Save the returned `organization_id` and `manager_employee_id`. A new organization includes its designated manager and two starter playbooks for role design and playbook writing.

Provider keys are optional. With the request above, employee messages use the service's model credentials and require positive account credits. To use your own credentials, supply `openai_key`, `anthropic_key`, or both when setting up the organization. Employee messages then use only those configured providers and bypass account credits.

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
