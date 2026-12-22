import asyncio
import base64
import hmac
import re
from itertools import batched
from pathlib import Path

import httpx

from settings import validate_api_key
from tunnel import is_tunnel_endpoint

API_URL = "https://api.promptfunctions.com/v1/"
MODEL_PROVIDERS = {"openai_key": "OpenAI", "anthropic_key": "Anthropic"}
ROBOT_LABEL = "robot_arm"
ROBOT_TOOLS = (
    "get_robot_state",
    "capture_view",
    "preview_joint_move",
    "move_joint",
    "preview_joint_group",
    "move_joint_group",
    "get_joint_group",
    "stop_motion",
)
COORDINATION_PLAYBOOK = "Robot Arm Team - Task Coordination and Execution"
PLAYBOOKS = {
    COORDINATION_PLAYBOOK: "operations.md",
    "Robot Arm Team - Visual Perception and Feedback": "vision.md",
    "Robot Arm Team - Motion Planning and Control": "motion.md",
    "Robot Arm Team - Python Geometry Reference": "geometry.md",
    "Manipulation and Spatial Perception - Image Measurements": "image_measurements.md",
    "General Manager and Learning - Task Retrospectives": "retrospectives.md",
}
SPECIALTIES = {
    "manipulation": "Manipulation Specialist",
    "perception": "Spatial Perception Specialist",
    "learning": "Learning Specialist",
}
OBSERVATION_TOOLS = ("get_robot_state", "capture_view", "preview_joint_move")
ROLE_TOOLS = {
    "manager": (*OBSERVATION_TOOLS, "get_joint_group", "task_board", "stop_motion"),
    "manipulation": (*ROBOT_TOOLS, "task_board"),
    "perception": (*OBSERVATION_TOOLS, "task_board"),
    "learning": ("task_board",),
}
SPECIALTY_LINE = re.compile(r"^Specialty:[ \t]*(.*?)[ \t]*\r?$", re.MULTILINE)
NOTES = re.compile(r"^## Local findings[ \t]*\r?$", re.MULTILINE | re.IGNORECASE)


def robot_token(robot_key: str, role: str) -> str:
    return hmac.digest(robot_key.encode(), f"robot-arm/{role}".encode(), "sha256").hex()


def robot_credentials(robot_key: str) -> dict[str, str]:
    return {robot_token(robot_key, role): role for role, tools in ROLE_TOOLS.items() if tools}


def role_text(name: str) -> str:
    return (Path(__file__).parent / "roles" / f"{name}.md").read_text(encoding="utf-8").strip()


def _playbook_text(name):
    return (Path(__file__).parent / "playbooks" / PLAYBOOKS[name]).read_text(encoding="utf-8")


def _missing_playbooks(books):
    names = {book["name"] for book in books}
    return [name for name in PLAYBOOKS if name not in names]


def _role_aligned(profile, name):
    return profile["role"].replace("\r\n", "\n").strip() == role_text(name)


def motion_message(text, task_id, simulated):
    label = "\nSimulation only." if simulated else ""
    return f"{text}\n\nAuthorized robot task ID: {task_id}{label}"


def _robot_status(tools, role, mcp_url, robot_key):
    robots = []
    for tool in tools:
        if tool.get("server_label") == ROBOT_LABEL:
            robots.append(tool)
        elif tool.get("type") == "mcp":
            auth = (tool.get("authorization") or "").split()
            if (mcp_url and tool.get("server_url") == mcp_url) or (
                robot_key and auth and auth[-1] in robot_credentials(robot_key)
            ):
                raise ValueError(
                    "Another MCP label uses the robot endpoint or credential. Remove that duplicate in Prompt Functions and verify setup again."
                )
    required = ROLE_TOOLS.get(role, ())
    if not required:
        return "stale" if robots else "ready"
    if not robots:
        return "missing"
    robot = robots[0]
    if (
        len(robots) == 1
        and mcp_url
        and robot_key
        and robot.get("type") == "mcp"
        and robot.get("server_url") == mcp_url
        and robot.get("authorization") == robot_token(robot_key, role)
        and sorted(robot.get("allowed_tools") or []) == sorted(required)
    ):
        return "ready"
    return "stale"


def _python_status(tools, role):
    if role not in ("manipulation", "perception"):
        return None
    interpreters = [tool for tool in tools if tool.get("type") == "code_interpreter"]
    if not interpreters:
        return "missing"
    if len(interpreters) != 1:
        return "custom"
    container = interpreters[0].get("container")
    automatic = container is None or (isinstance(container, dict) and container.get("type") == "auto")
    return "ready" if automatic else "custom"


def _tool_changes(profile, role, mcp_url, robot_key):
    changes = {}
    tools = profile.get("employee_tools") or []
    if _python_status(tools, role) == "missing":
        tools = [*tools, {"type": "code_interpreter", "container": {"type": "auto"}}]
        changes["employee_tools"] = tools
    if _robot_status(tools, role, mcp_url, robot_key) != "ready":
        merged = [tool for tool in tools if tool.get("server_label") != ROBOT_LABEL]
        if allowed := ROLE_TOOLS.get(role):
            merged.append(
                {
                    "type": "mcp",
                    "server_label": ROBOT_LABEL,
                    "server_url": mcp_url,
                    "authorization": robot_token(robot_key, role),
                    "allowed_tools": list(allowed),
                }
            )
        changes["employee_tools"] = merged
    return changes


def _employee_view(profile, manager_id, mcp_url, robot_key):
    employee = profile.copy()
    tools = employee.pop("employee_tools", None) or []
    role = "manager" if profile["employee_id"] == manager_id else profile["specialty"]
    employee["role_aligned"] = None
    if role:
        employee["role_aligned"] = _role_aligned(profile, role)
    employee["tools"] = [tool.get("server_label") or tool.get("name") or tool["type"] for tool in tools]
    employee["functions"] = [tool["name"] for tool in tools if tool["type"] == "function"]
    employee["robot"] = _robot_status(tools, role, mcp_url, robot_key)
    employee["python"] = _python_status(tools, role)
    return employee


def _choice(record):
    if not isinstance(record, dict) or any(
        not isinstance(record.get(key), str) or not record[key].strip() for key in ("organization_id", "name")
    ):
        raise RuntimeError("Invalid organization returned by Prompt Functions")
    return {"organization_id": record["organization_id"], "name": record["name"]}


def configured_providers(record):
    return [label for field, label in MODEL_PROVIDERS.items() if record.get(f"has_{field}")]


class Organization:
    def __init__(self, api_key: str, organization_id: str = ""):
        validate_api_key(api_key)
        self.organization_id = organization_id
        self._api_key = api_key

    async def _request(self, resource: str, body: dict | None = None, **params) -> dict:
        if not self.organization_id and resource != "organization":
            raise ValueError("Select a Prompt Functions organization in Setup")
        try:
            async with httpx.AsyncClient(base_url=API_URL, timeout=20) as client:
                response = await client.request(
                    "POST" if body is not None else "GET",
                    resource,
                    params=params,
                    json=body,
                    headers={"X-Api-Key": self._api_key},
                )
        except httpx.HTTPError:
            raise RuntimeError(
                f"Prompt Functions {resource} request failed. Verify its status before retrying"
            ) from None
        if response.status_code == 401:
            raise RuntimeError("Check the Prompt Functions user API key in Setup")
        if response.status_code != 200:
            raise RuntimeError(f"Prompt Functions {resource} request returned HTTP {response.status_code}")
        try:
            data = response.json()
        except ValueError:
            data = None
        if not isinstance(data, dict) or not data:
            raise RuntimeError(f"Invalid response from Prompt Functions for {resource}")
        return data

    async def _list(self, resource: str) -> list:
        records = []
        params = {"limit": 100}
        if resource != "organization":
            params["organization_id"] = self.organization_id
        seen = set()
        while True:
            page = await self._request(resource, **params)
            cursor = page.get("pagination_token")
            if not isinstance(page.get("result"), list) or (
                cursor is not None and not isinstance(cursor, str)
            ):
                raise RuntimeError(f"Invalid {resource} list returned by Prompt Functions")
            records.extend(page["result"])
            if not cursor:
                return records
            if cursor in seen:
                raise RuntimeError(f"Prompt Functions returned a repeated {resource} cursor")
            seen.add(cursor)
            params["pagination_token"] = cursor

    async def credits(self) -> int:
        credits = (await self._request("user")).get("credits")
        if type(credits) is not int:
            raise RuntimeError("Invalid credit balance returned by Prompt Functions")
        return credits

    async def organizations(self) -> list:
        return [_choice(record) for record in await self._list("organization")]

    async def employees(self) -> list:
        return await self._list("employee")

    async def create_organization(self, name: str) -> dict:
        name = name.strip() if isinstance(name, str) else ""
        if not name or len(name.encode()) > 256:
            raise ValueError("Enter an organization name of up to 256 UTF-8 bytes")
        return _choice(await self._request("organization", {"name": name}))

    async def details(self) -> dict:
        if not self.organization_id:
            raise ValueError("Select a Prompt Functions organization in Setup")
        record = await self._request("organization", organization_id=self.organization_id)
        if record.get("organization_id") != self.organization_id:
            raise RuntimeError("Could not confirm the selected Prompt Functions organization")
        return record

    async def update_provider_keys(self, data: dict, robot_key: str) -> list[str]:
        if not self.organization_id:
            raise ValueError("Select a Prompt Functions organization in Setup")
        changes = {}
        for field, provider in MODEL_PROVIDERS.items():
            key = data.get(field, "").strip()
            if data.get(f"remove_{field}") is True:
                if key:
                    raise ValueError(f"Choose either replace or remove for {provider}.")
                changes[field] = ""
            elif key:
                validate_api_key(key, provider)
                if key in (self._api_key, robot_key):
                    raise ValueError(f"Use a separate {provider} API key.")
                changes[field] = key
        if not changes:
            raise ValueError("Enter a new provider key or select a key to remove.")
        record = await self._request("organization", {"organization_id": self.organization_id, **changes})
        if record.get("organization_id") != self.organization_id or any(
            record.get(f"has_{field}") is not bool(key) for field, key in changes.items()
        ):
            raise RuntimeError("Could not confirm the provider changes. Verify setup before trying again.")
        return configured_providers(record)

    async def _read_version(self, resource: str, item_id: str, version: int | None = None) -> dict:
        id_key = f"{resource}_id"
        version_key = "role_version" if resource == "employee" else "content_version"
        params: dict[str, str | int] = {id_key: item_id}
        if version is not None:
            params[version_key] = version
        item = await self._request(resource, **params)
        if item["organization_id"] != self.organization_id or item[id_key] != item_id:
            raise ValueError(f"Could not confirm the selected {resource} in this organization")
        if version is not None and item[version_key] != version:
            raise RuntimeError(f"Prompt Functions returned a different {resource} version")
        return item

    async def _profiles(self, manager_id: str) -> list:
        roster = await self.employees()
        # Lists omit roles and can lag behind the manager's creation
        ids = [manager_id] + [row["employee_id"] for row in roster if row["employee_id"] != manager_id]
        profiles = []
        for batch in batched(ids, 8):
            profiles.extend(await asyncio.gather(*(self._read_version("employee", eid) for eid in batch)))
        if profiles[0].get("employee_status") == "terminated":
            raise ValueError("The organization needs an active general manager.")
        profiles = [p for p in profiles if p.get("employee_status") != "terminated"]
        for profile in profiles:
            if not isinstance(profile.get("role"), str) or not profile["role"].strip():
                raise ValueError("Each employee needs a role. Check the organization in Prompt Functions.")
            assignments = SPECIALTY_LINE.findall(profile["role"])
            profile["specialty"] = None
            if (
                profile["employee_id"] != manager_id
                and len(assignments) == 1
                and assignments[0] in SPECIALTIES
            ):
                profile["specialty"] = assignments[0]
        return profiles

    async def _check_playbook(self, name, books):
        matches = [book for book in books if book["name"] == name]
        if len(matches) > 1:
            return {"name": name, "status": "duplicate"}
        if not matches:
            return None
        book = matches[0]
        version = book.get("content_version")
        try:
            if type(version) is not int or version < 1:
                raise ValueError
            latest = await self.playbook(book["playbook_id"])
            content = latest["content"]
            if latest["name"] != name or latest["content_version"] != version or not isinstance(content, str):
                raise ValueError
            notes = NOTES.search(content)
            body = (content[: notes.start()] if notes else content).replace("\r\n", "\n").strip()
            if not body:
                raise ValueError
        except (KeyError, ValueError, RuntimeError):
            return {"name": name, "status": "unreadable"}
        # Appended findings belong to the team, outside the template comparison
        book["body"] = body
        local = _playbook_text(name).strip()
        if body == local:
            return None
        return {
            "id": "playbook:" + book["playbook_id"],
            "kind": "playbook",
            "name": name,
            "version": version,
            "hosted": content,
            "local": local + ("\n\n" + content[notes.start() :] if notes else "\n"),
        }

    async def _playbooks(self):
        books = await self._list("playbook")
        checks = await asyncio.gather(*(self._check_playbook(name, books) for name in PLAYBOOKS))
        return books, [check for check in checks if check]

    async def verify(self, mcp_url: str, robot_key: str) -> dict:
        org = await self.details()
        manager_id = org["manager_employee_id"]
        profiles, (books, checks) = await asyncio.gather(self._profiles(manager_id), self._playbooks())
        employees = [_employee_view(p, manager_id, mcp_url, robot_key) for p in profiles]
        roles = [employee["specialty"] for employee in employees]
        missing = [role for role in SPECIALTIES if role not in roles]
        duplicates = [role for role in SPECIALTIES if roles.count(role) > 1]
        unassigned = [
            e["name"] for e in employees
            if e["employee_id"] != manager_id and not e["specialty"] and e["robot"] == "stale"
        ]
        missing_books = _missing_playbooks(books)
        issues = [check for check in checks if "status" in check]
        changes = []
        for person in employees:
            if person["role_aligned"] is False:
                role = person["specialty"] or "manager"
                changes.append(
                    {
                        "id": "role:" + person["employee_id"],
                        "kind": "role",
                        "name": f"{person['name']} · {SPECIALTIES.get(role, 'General Manager')}",
                        "version": person["role_version"],
                        "hosted": person["role"],
                        "local": role_text(role),
                    }
                )
        changes.extend(check for check in checks if "status" not in check)
        tools_ready = all(e["robot"] == "ready" and e["python"] in (None, "ready") for e in employees)
        return {
            "name": org["name"],
            "manager_id": manager_id,
            "model_providers": configured_providers(org),
            "employees": employees,
            "playbooks": books,
            "missing_playbooks": missing_books,
            "policy_issues": issues,
            "template_changes": changes,
            "missing_roles": missing,
            "duplicate_roles": duplicates,
            "unassigned_robot": unassigned,
            "ready": tools_ready and not (missing or duplicates or missing_books or issues),
        }

    async def update_templates(self, reviewed, template_ids, mcp_url, robot_key):
        expected = {item["id"]: item for item in reviewed["template_changes"]}
        if (
            not isinstance(template_ids, list)
            or not template_ids
            or any(not isinstance(key, str) or key not in expected for key in template_ids)
            or len(set(template_ids)) != len(template_ids)
        ):
            raise ValueError("Select the templates you reviewed.")
        # Recheck the entire selection before the first write
        team = await self.verify(mcp_url, robot_key)
        current = {item["id"]: item for item in team["template_changes"]}
        if any(current.get(key) != expected[key] for key in template_ids):
            raise ValueError("Templates changed or unavailable. Verify setup and review the changes again.")
        for key in template_ids:
            change = expected[key]
            kind, item_id = key.split(":", 1)
            resource, field = ("employee", "role") if kind == "role" else ("playbook", "content")
            await self._request(
                resource,
                {
                    f"{resource}_id": item_id,
                    "old_string": change["hosted"],
                    "new_string": change["local"],
                },
            )
            saved = await self._read_version(resource, item_id)
            if not isinstance(saved.get(field), str) or saved[field].strip() != change["local"].strip() or (
                resource == "playbook" and saved.get("name") != change["name"]
            ):
                raise RuntimeError("Template update unconfirmed. Verify setup before continuing.")
        return {"updated": len(template_ids)}

    async def install_playbooks(self) -> dict:
        missing = _missing_playbooks(await self._list("playbook"))
        for name in missing:
            await self._request(
                "playbook",
                {"organization_id": self.organization_id, "name": name, "content": _playbook_text(name)},
            )
        return {"installed": missing}

    async def align_employees(
        self, action: str, mcp_url: str, robot_key: str, reviewed: dict, check_tunnel
    ) -> dict:
        if action not in ("bind", "configure", "reconnect"):
            raise ValueError("Unknown team setup action")
        if not is_tunnel_endpoint(mcp_url) or not robot_key:
            raise ValueError("Start the tunnel and set a robot key before aligning employees")
        manager_id = (await self.details())["manager_employee_id"]
        profiles = await self._profiles(manager_id)
        current = {p["employee_id"]: _employee_view(p, manager_id, mcp_url, robot_key) for p in profiles}
        expected = {p["employee_id"]: p for p in reviewed["employees"]}
        if manager_id != reviewed["manager_id"] or current != expected:
            raise ValueError("Team changed. Verify setup and review the assignments again.")
        targets = profiles
        if action == "bind":
            targets = [p for p in profiles if p["employee_id"] == manager_id]
        else:
            specialists = [p for p in profiles if p["specialty"]]
            if sorted(p["specialty"] for p in specialists) != sorted(SPECIALTIES):
                raise ValueError(
                    "Assign exactly one specialist per role. Verify setup and resolve staffing first."
                )
            if action == "configure":
                targets = specialists
            if any(e["python"] == "custom" for e in current.values()):
                raise ValueError("Set one automatic code interpreter per visual specialist in Prompt Functions.")

        updated = 0
        for profile in targets:
            role = "manager" if profile["employee_id"] == manager_id else profile["specialty"]
            changes = _tool_changes(profile, role, mcp_url, robot_key)
            if changes:
                check_tunnel(updated)
                await self._request("employee", {"employee_id": profile["employee_id"], **changes})
                updated += 1
        check_tunnel(updated)
        return {"updated": updated}

    async def request_staffing(self, mcp_url: str, robot_key: str) -> dict:
        team = await self.verify(mcp_url, robot_key)
        manager = team["employees"][0]
        if manager["robot"] != "ready":
            raise ValueError("Connect the manager’s robot tools first")
        if team["policy_issues"] or team["missing_playbooks"]:
            raise ValueError("Resolve missing, duplicate or unreadable robotics playbooks before staffing.")
        if not team["missing_roles"] and not team["duplicate_roles"]:
            raise ValueError("The three specialists are already assigned. Verify setup again.")
        return await self.send(
            f"Robot arm staffing. Read {COORDINATION_PLAYBOOK} and the hiring playbook. "
            "Check every roster page and current role. Keep the manager separate. "
            "Hire only missing specialists. Keep exactly one employee per specialty. "
            "Use the suggested title for new hires. Keep existing titles. Include one standalone specialty line per specialist.\n"
            + "\n".join(f"{title}\nSpecialty: {key}" for key, title in SPECIALTIES.items())
            + "\nFor duplicates retain one owner and remove the extra marker and movement instructions from the other role. Never terminate staff. Leave unrelated employees and all tools unchanged. "
            "Preserve existing role text except for required duplicate repairs. Verify coverage and report any gaps. "
            "This request grants no physical movement.",
            [],
            employee_id=team["manager_id"],
        )

    @staticmethod
    def validate_message(text: str) -> None:
        if not text.strip():
            raise ValueError("Enter a message")
        if len(text.encode()) > 15 * 1024:
            raise ValueError("Shorten your message to fit the 15 KiB limit including task instructions")

    async def send(self, text: str, attachments: list, employee_id: str) -> dict:
        self.validate_message(text)
        body = {"employee_id": employee_id, "text": text}
        if attachments:
            body["attachments"] = attachments
        return await self._request("message", body)

    async def inbox(self, employee_id: str, cursor: str | None = None) -> dict:
        params = {"employee_id": employee_id}
        if cursor:
            params["pagination_token"] = cursor
        return await self._request("message", **params)

    async def message(self, message_id: str) -> dict:
        return await self._request("message", message_id=message_id)

    async def role(self, employee_id: str, version: int | None = None) -> dict:
        profile = await self._read_version("employee", employee_id, version)
        return {key: profile[key] for key in ("role", "role_version")}

    async def playbook(self, playbook_id: str, version: int | None = None) -> dict:
        book = await self._read_version("playbook", playbook_id, version)
        return {key: book[key] for key in ("name", "content", "content_version")}

    async def upload(self, jpeg: bytes) -> str:
        if not jpeg or len(jpeg) > 5 * 1024 * 1024:
            raise ValueError("The camera image must be nonempty and at most 5 MiB")
        photo = await self._request(
            "attachment",
            {
                "extension": "jpg",
                "content_base64": base64.b64encode(jpeg).decode("ascii"),
            },
        )
        return photo["attachment_key"]
