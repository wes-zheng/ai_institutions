import base64
import json
import unittest
from pathlib import Path
from unittest.mock import patch

import httpx
from markdown_it import MarkdownIt

from organization import (
    COORDINATION_PLAYBOOK,
    PLAYBOOKS,
    ROBOT_TOOLS,
    ROLE_TOOLS,
    SPECIALTIES,
    SPECIALTY_LINE,
    Organization,
    motion_message,
    robot_token,
    role_text,
)

TUNNEL = "https://test-session.trycloudflare.com/mcp"
KEY = "robot-secret"


def robot(role, url=TUNNEL, key=KEY):
    return {
        "type": "mcp",
        "server_label": "robot_arm",
        "server_url": url,
        "authorization": robot_token(key, role),
        "allowed_tools": list(ROLE_TOOLS[role]),
    }


PYTHON = {"type": "code_interpreter", "container": {"type": "auto"}}
EXISTING = [
    {"type": "web_search"},
    {
        "type": "mcp",
        "server_label": "other",
        "server_url": "https://example.org/mcp",
        "authorization": "other-secret",
    },
    {"type": "function", "name": "lookup"},
    PYTHON,
]


def employee(eid, *tools):
    return {
        "employee_id": eid,
        "organization_id": "org",
        "name": eid.capitalize(),
        "title": SPECIALTIES.get(eid, eid.title()),
        "employee_tools": list(tools),
        "role": role_text(eid) if eid in ROLE_TOOLS else "Observe only.",
        "role_version": 1,
        "employee_status": "standby",
    }


class OrganizationTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.org = Organization("owner-secret", "org")
        self.manager = employee("manager", *EXISTING, robot("manager"))
        self.people = {
            "manager": self.manager,
            "manipulation": employee("manipulation", PYTHON, robot("manipulation")),
            "perception": employee("perception", PYTHON, robot("perception")),
            "learning": employee("learning", robot("learning")),
        }
        self.books = [
            {"playbook_id": str(i), "name": name, "content_version": 3, "organization_id": "org"}
            for i, name in enumerate(["Hiring", "Writing", *PLAYBOOKS])
        ]
        self.content = {
            name: (Path(__file__).parents[1] / "playbooks" / filename).read_text(encoding="utf-8")
            for name, filename in PLAYBOOKS.items()
        }
        self.guides = {file: self.content[name] for name, file in PLAYBOOKS.items()}
        self.operating_guides = tuple(self.guides[f] for f in ("operations.md", "vision.md", "motion.md"))
        self.book_reads = []
        self.reads = []
        self.writes = []
        self.provider_flags = {"has_openai_key": False, "has_anthropic_key": True}
        self.failure = None
        self.message_data = {
            "message_id": "id",
            "employee_id": "manager",
            "message_status": "sent",
            "text": "Hello",
        }
        client = httpx.AsyncClient
        self.enterContext(
            patch(
                "organization.httpx.AsyncClient",
                side_effect=lambda **kwargs: client(transport=httpx.MockTransport(self.handle), **kwargs),
            )
        )

    def handle(self, request):
        self.assertEqual(request.headers["X-Api-Key"], "owner-secret")
        self.assertEqual(request.url.host, "api.promptfunctions.com")
        self.assertEqual(request.url.scheme, "https")
        path = request.url.path
        params = request.url.params
        if request.method == "GET":
            self.reads.append(path)
        if self.failure:
            failure = self.failure(request)
            if failure is not None:
                return failure
        if request.method == "POST":
            body = json.loads(request.content)
            self.writes.append((path, body))
            if path == "/v1/organization":
                if "organization_id" in body:
                    for key in ("openai_key", "anthropic_key"):
                        if key in body:
                            self.provider_flags["has_" + key] = bool(body[key])
                    return httpx.Response(200, json={"organization_id": "org", **self.provider_flags})
                return httpx.Response(
                    200, json={"organization_id": "new", "manager_employee_id": "m", **body}
                )
            if path == "/v1/playbook":
                if "playbook_id" in body:
                    book = self.books[int(body["playbook_id"])]
                    self.assertEqual(self.content[book["name"]], body["old_string"])
                    self.content[book["name"]] = body["new_string"]
                    book["content_version"] += 1
                    return httpx.Response(200, json=book)
                self.content[body["name"]] = body["content"]
                self.books.append(
                    {
                        "name": body["name"],
                        "organization_id": body["organization_id"],
                        "content_version": 1,
                        "playbook_id": str(len(self.books)),
                    }
                )
                return httpx.Response(200, json=self.books[-1])
            if path == "/v1/employee":
                profile = self.people[body["employee_id"]]
                if "old_string" in body:
                    self.assertEqual(body["old_string"], profile["role"])
                    profile["role"] = body["new_string"]
                    profile["role_version"] += 1
                if "title" in body:
                    profile["title"] = body["title"]
                if "employee_tools" in body:
                    profile["employee_tools"] = body["employee_tools"]
                return httpx.Response(200, json={k: v for k, v in profile.items() if k != "role"})
            if path == "/v1/message":
                return httpx.Response(200, json={**self.message_data, **body})
            if path == "/v1/attachment":
                return httpx.Response(200, json={"attachment_key": "photo.jpg"})
            self.fail(f"Unexpected write to {path}")

        if path == "/v1/organization":
            if "organization_id" not in params:
                self.assertEqual(params["limit"], "100")
                if "pagination_token" not in params:
                    return httpx.Response(200, json={"result": [], "pagination_token": "more ?&+"})
                self.assertEqual(params["pagination_token"], "more ?&+")
                rows = [
                    {"organization_id": oid, "name": "Robotics", "has_openai_key": False, "private": "secret"}
                    for oid in ("one", "two")
                ]
                return httpx.Response(200, json={"result": rows})
            self.assertEqual(params["organization_id"], "org")
            return httpx.Response(
                200, json={"organization_id": "org", "manager_employee_id": "manager", "name": "Robotics"}
            )
        if path == "/v1/employee" and "employee_id" in params:
            return httpx.Response(200, json=self.people[params["employee_id"]])
        if path == "/v1/playbook" and "playbook_id" in params:
            book = self.books[int(params["playbook_id"])]
            self.book_reads.append(book["name"])
            return httpx.Response(200, json={**book, "content": self.content.get(book["name"], "Revised")})
        if path == "/v1/message":
            if "message_id" in params:
                self.assertEqual(params["message_id"], "id")
                return httpx.Response(200, json={**self.message_data, "message_status": "done"})
            self.assertEqual(params["employee_id"], "manager")
            self.assertEqual(params["pagination_token"], "next ?&+")
            return httpx.Response(200, json={"result": [self.message_data]})
        self.assertIn(path, ("/v1/employee", "/v1/playbook"))
        self.assertEqual(params["organization_id"], "org")
        if "pagination_token" not in params:
            return httpx.Response(200, json={"result": [], "pagination_token": "next ?&+"})
        self.assertEqual(params["pagination_token"], "next ?&+")
        records = (
            self.books
            if path == "/v1/playbook"
            else [{k: v for k, v in row.items() if k != "role"} for row in self.people.values()]
        )
        return httpx.Response(200, json={"result": records})

    async def test_credits_reads_only_the_integer_account_balance(self):
        for balance in (1000, 0, -5):
            self.failure = lambda request, value=balance: httpx.Response(200, json={"credits": value})
            self.assertEqual(await self.org.credits(), balance)
        self.assertEqual(self.reads, ["/v1/user"] * 3)
        for payload in ({"user_id": "private"}, {"credits": "1000"}, {"credits": True}):
            self.failure = lambda request, data=payload: httpx.Response(200, json=data)
            with self.assertRaisesRegex(RuntimeError, "credit balance"):
                await self.org.credits()
        self.assertFalse(self.writes)

    async def test_verification_identifies_configured_providers(self):
        for key, provider in (("has_openai_key", "OpenAI"), ("has_anthropic_key", "Anthropic")):
            details = {"organization_id": "org", "manager_employee_id": "manager", "name": "Lab", key: True}
            with patch.object(self.org, "details", return_value=details):
                self.assertEqual((await self.org.verify(TUNNEL, KEY))["model_providers"], [provider])
        self.assertNotIn("/v1/user", self.reads)

    async def test_update_provider_keys_preserves_blanks_and_only_removes_explicitly(self):
        changes = {"openai_key": "  example  ", "anthropic_key": " ", "name": "Other", "deleted": True}
        self.assertEqual(await self.org.update_provider_keys(changes, KEY), ["OpenAI", "Anthropic"])
        changes = {"remove_anthropic_key": True, "openai_key": "replacement"}
        self.assertEqual(await self.org.update_provider_keys(changes, KEY), ["OpenAI"])
        self.assertEqual(await self.org.update_provider_keys({"remove_openai_key": True}, KEY), [])
        self.assertEqual(
            self.writes,
            [
                ("/v1/organization", {"organization_id": "org", "openai_key": "example"}),
                (
                    "/v1/organization",
                    {"organization_id": "org", "openai_key": "replacement", "anthropic_key": ""},
                ),
                ("/v1/organization", {"organization_id": "org", "openai_key": ""}),
            ],
        )

    async def test_invalid_key_edits_do_not_send_credentials(self):
        for data in (
            {"anthropic_key": " "},
            {"remove_openai_key": "false"},
            {"anthropic_key": "example", "remove_anthropic_key": True},
            {"openai_key": "bad key"},
            {"openai_key": KEY},
            {"anthropic_key": "owner-secret"},
        ):
            with self.assertRaises(ValueError):
                await self.org.update_provider_keys(data, KEY)
        with self.assertRaises(ValueError):
            await Organization("owner-secret").update_provider_keys({"openai_key": "value"}, KEY)
        self.assertFalse(self.writes)

    async def test_provider_updates_check_organization_and_reported_key_presence(self):
        for record in (
            {"organization_id": "other", "has_openai_key": True},
            {"organization_id": "org", "has_openai_key": False},
        ):
            self.failure = lambda request, result=record: httpx.Response(200, json=result)
            with self.assertRaisesRegex(RuntimeError, "Verify setup"):
                await self.org.update_provider_keys({"openai_key": "value"}, KEY)
        self.failure = lambda request: httpx.Response(400, content=request.content)
        with self.assertRaisesRegex(RuntimeError, "HTTP 400") as error:
            await self.org.update_provider_keys({"openai_key": "private-input"}, KEY)
        self.assertNotIn("private-input", str(error.exception))

    async def test_list_organizations_before_and_after_selection(self):
        choices = [{"organization_id": oid, "name": "Robotics"} for oid in ("one", "two")]
        account = Organization("owner-secret")
        self.assertEqual(await account.organizations(), choices)
        self.assertEqual(await self.org.organizations(), choices)
        with self.assertRaisesRegex(ValueError, "Select"):
            await account.details()
        self.failure = lambda request: httpx.Response(200, json={"result": []})
        self.assertEqual(await account.organizations(), [])
        self.assertFalse(self.writes)

    async def test_invalid_organization_list_and_repeated_cursor(self):
        for response in ({"result": {}}, {"result": [{}]}, {"result": [], "pagination_token": "again"}):
            self.failure = lambda request, page=response: httpx.Response(200, json=page)
            with self.assertRaises(RuntimeError):
                await self.org.organizations()
        self.failure = lambda request: httpx.Response(200, json={"organization_id": "other"})
        with self.assertRaisesRegex(RuntimeError, "selected"):
            await self.org.details()

    async def test_create_organization_only_sends_name_once(self):
        account = Organization("owner-secret")
        for name in ("", "   ", None, "é" * 129):
            with self.assertRaises(ValueError):
                await account.create_organization(name)
        name = "é" * 128
        self.assertEqual(
            await account.create_organization(f" {name} "), {"organization_id": "new", "name": name}
        )
        self.assertEqual(self.writes, [("/v1/organization", {"name": name})])

    async def test_invalid_user_key_never_reaches_network(self):
        for key in ("", "owner-secret\r\nX-Api-Key: bad", "owner-secret\0", "é", None):
            with self.assertRaisesRegex(ValueError, "user API key") as error:
                await Organization(key).organizations()
            self.assertNotIn("secret", str(error.exception))

    async def test_read_only_verify_follows_empty_pages_uses_actual_roles_and_hides_secrets(self):
        self.people["perception"]["role"] = role_text("perception").replace("\n", "\r\n") + "\r\n"
        snapshot = await self.org.verify(TUNNEL, KEY)
        self.assertTrue(snapshot["ready"])
        self.assertEqual(snapshot["model_providers"], [])
        self.assertTrue(all(e["role_aligned"] for e in snapshot["employees"]))
        self.assertEqual(len(snapshot["employees"]), 4)
        self.assertEqual(
            snapshot["employees"][0]["tools"],
            ["web_search", "other", "lookup", "code_interpreter", "robot_arm"],
        )
        self.assertEqual([e["functions"] for e in snapshot["employees"]], [["lookup"], [], [], []])
        self.assertEqual([e["specialty"] for e in snapshot["employees"]], [None, *SPECIALTIES])
        for key in (KEY, "other-secret", *(robot_token(KEY, role) for role in ROLE_TOOLS)):
            self.assertNotIn(key, json.dumps(snapshot))
        self.assertFalse(self.writes)

    async def apply_templates(self, reviewed):
        selected = [item["id"] for item in reviewed["template_changes"]]
        return await self.org.update_templates(reviewed, selected, TUNNEL, KEY)

    async def test_guides_preserve_notes_and_detect_local_changes_at_the_same_hosted_version(self):
        for name in PLAYBOOKS:
            self.content[name] = (
                self.content[name].replace("\n", "\r\n") + "\r\n## Local findings\r\nLocal learning."
            )
        first = await self.org.verify(TUNNEL, KEY)
        self.assertTrue(first["ready"])
        self.assertCountEqual(self.book_reads, PLAYBOOKS)
        self.book_reads.clear()
        changed_guide = self.books[-1]["name"]

        def edited(name):
            return self.guides[PLAYBOOKS[name]] + ("New rule" if name == changed_guide else "")

        with patch("organization._playbook_text", side_effect=edited):
            second = await self.org.verify(TUNNEL, KEY)
        self.assertTrue(second["ready"])
        (issue,) = second["template_changes"]
        self.assertEqual(issue["name"], changed_guide)
        self.assertIn("New rule", issue["local"])
        self.assertCountEqual(self.book_reads, PLAYBOOKS)
        self.book_reads.clear()
        self.books[-1]["content_version"] += 1
        self.content[changed_guide] = "Earlier policy\n\n## Local findings\r\nDo not lose this."
        changed = await self.org.verify(TUNNEL, KEY)
        self.assertTrue(changed["ready"])
        self.assertCountEqual(self.book_reads, PLAYBOOKS)
        (issue,) = changed["template_changes"]
        self.assertEqual((issue["name"], issue["kind"]), (changed_guide, "playbook"))
        self.assertEqual(issue["hosted"], self.content[changed_guide])
        self.assertIn("## Local findings\r\nDo not lose this.", issue["local"])
        self.assertFalse(self.writes)
        self.assertEqual(await self.apply_templates(changed), {"updated": 1})
        self.assertEqual(self.content[changed_guide], issue["local"])
        self.assertTrue((await self.org.verify(TUNNEL, KEY))["ready"])

    async def test_custom_roles_and_playbooks_do_not_block_staffing_or_readiness(self):
        self.people.pop("learning")
        self.manager["role"] = "Delegate the work."
        self.content[next(iter(PLAYBOOKS))] = "Custom handoff procedure."
        await self.org.request_staffing(TUNNEL, KEY)
        self.assertEqual([path for path, _ in self.writes], ["/v1/message"])
        self.people["learning"] = employee("learning", robot("learning"))
        self.people["learning"]["role"] = "Specialty: learning\nMy own process."
        team = await self.org.verify(TUNNEL, KEY)
        self.assertTrue(team["ready"])
        self.assertFalse(team["policy_issues"])
        self.assertEqual([item["kind"] for item in team["template_changes"]], ["role", "role", "playbook"])
        self.assertEqual(await self.align("reconnect"), {"updated": 0})
        self.assertEqual(len(self.writes), 1)

    async def test_only_reviewed_selection_can_restore_text_without_touching_tools_or_titles(self):
        self.manager["role"] = "My own manager role"
        self.people["perception"]["role"] = "Specialty: perception\nA custom role"
        guide = next(iter(PLAYBOOKS))
        self.content[guide] = "Custom guide\n\n## Local findings\nFinding to keep"
        team = await self.org.verify("", KEY)
        manager, specialist, book = team["template_changes"]
        self.assertEqual(len({manager["id"], specialist["id"], book["id"]}), 3)
        for invalid in (None, [], [manager["id"], "unknown"], manager["id"], [book["id"]] * 2, [{}]):
            with self.assertRaisesRegex(ValueError, "Select"):
                await self.org.update_templates(team, invalid, "", KEY)
        self.assertFalse(self.writes)
        selected = [manager["id"], book["id"]]
        self.assertEqual(await self.org.update_templates(team, selected, "", KEY), {"updated": 2})
        self.assertEqual(self.manager["role"], role_text("manager"))
        self.assertIn("A custom role", self.people["perception"]["role"])
        self.assertTrue(self.content[guide].endswith("## Local findings\nFinding to keep"))
        self.assertEqual([path for path, _ in self.writes], ["/v1/employee", "/v1/playbook"])
        for path, body in self.writes:
            self.assertEqual(set(body), {path.split("/")[-1] + "_id", "old_string", "new_string"})
        self.assertEqual((await self.org.verify(TUNNEL, KEY))["template_changes"], [specialist])

    async def test_stale_custom_role_blocks_whole_selection_before_writing(self):
        self.manager["role"] = "Custom manager"
        self.content[next(iter(PLAYBOOKS))] = "Custom procedure"
        team = await self.org.verify(TUNNEL, KEY)
        order = [item["id"] for item in reversed(team["template_changes"])]
        self.manager["role"] = "Another revision"
        with self.assertRaisesRegex(ValueError, "review"):
            await self.org.update_templates(team, order, TUNNEL, KEY)
        self.assertFalse(self.writes)

    async def test_role_update_requires_readback(self):
        self.manager["role"] = "My manager"
        team = await self.org.verify(TUNNEL, KEY)

        def not_saved(request):
            if request.method == "POST":
                return httpx.Response(200, json={"employee_id": "manager"})

        self.failure = not_saved
        with self.assertRaisesRegex(RuntimeError, "unconfirmed"):
            await self.apply_templates(team)

    async def test_blank_manager_role_does_not_pass_as_custom(self):
        self.people["former"] = {**employee("former"), "role": None, "employee_status": "terminated"}
        self.assertTrue((await self.org.verify(TUNNEL, KEY))["ready"])
        self.manager["role"] = "  "
        with self.assertRaisesRegex(ValueError, "role"):
            await self.org.verify(TUNNEL, KEY)

    async def test_reviewed_update_checks_all_versions_before_writing(self):
        for name in PLAYBOOKS:
            self.content[name] = "Old policy"
        previous = await self.org.verify(TUNNEL, KEY)
        self.assertTrue(previous["ready"])
        self.assertEqual(await self.org.install_playbooks(), {"installed": []})
        self.books[-1]["content_version"] += 1
        with self.assertRaisesRegex(ValueError, "review"):
            await self.apply_templates(previous)
        self.books[-1]["content_version"] -= 1
        self.content[self.books[-1]["name"]] += " edited"
        with self.assertRaisesRegex(ValueError, "review"):
            await self.apply_templates(previous)
        self.assertFalse(self.writes)

    async def test_guide_repair_reads_back_and_resumes_after_partial_failure(self):
        for name in PLAYBOOKS:
            self.content[name] = "Old policy\n\n## Local findings\nOriginal finding."
        pending = await self.org.verify(TUNNEL, KEY)

        def reject_second(request):
            if self.writes and request.method == "POST":
                return httpx.Response(500)

        self.failure = reject_second
        with self.assertRaisesRegex(RuntimeError, "500"):
            await self.apply_templates(pending)
        self.failure = None
        rest = await self.org.verify(TUNNEL, KEY)
        self.assertEqual(await self.apply_templates(rest), {"updated": len(PLAYBOOKS) - 1})
        self.assertEqual(
            [body["playbook_id"] for _, body in self.writes], [b["playbook_id"] for b in self.books[2:]]
        )
        self.assertTrue(all(content.endswith("Original finding.") for content in self.content.values()))
        self.assertTrue((await self.org.verify(TUNNEL, KEY))["ready"])

    async def test_duplicate_titles_are_ambiguous_even_with_a_previously_verified_copy(self):
        self.assertTrue((await self.org.verify(TUNNEL, KEY))["ready"])
        self.books.extend({**book, "playbook_id": "extra"} for book in self.books[2:])
        self.book_reads.clear()
        duplicate = await self.org.verify(TUNNEL, KEY)
        self.assertEqual(
            duplicate["policy_issues"], [{"name": name, "status": "duplicate"} for name in PLAYBOOKS]
        )
        self.assertFalse(self.book_reads)
        self.books = self.books[: 2 + len(PLAYBOOKS)]
        fixed = await self.org.verify(TUNNEL, KEY)
        self.assertEqual(fixed["policy_issues"], [])
        self.assertCountEqual(self.book_reads, PLAYBOOKS)
        self.assertFalse(self.writes)

    async def test_read_failure_and_malformed_content_are_rechecked_without_hiding_roster(self):
        coordination, _, motion, *_ = PLAYBOOKS

        def deny(request):
            if request.url.params.get("playbook_id") == "2":
                return httpx.Response(403, text="owner-secret")

        self.failure = deny
        with patch.dict(self.content, {motion: None}):
            first = await self.org.verify(TUNNEL, "robot-secret")
        self.assertEqual(
            first["policy_issues"],
            [{"name": name, "status": "unreadable"} for name in (coordination, motion)],
        )
        self.assertFalse(first["ready"])
        self.assertNotIn("secret", json.dumps(first))
        self.failure = None
        self.book_reads.clear()
        fixed = await self.org.verify(TUNNEL, KEY)
        self.assertEqual(fixed["policy_issues"], [])
        self.assertCountEqual(self.book_reads, PLAYBOOKS)
        self.assertFalse(self.writes)

    async def test_policy_requires_matching_list_and_read_versions(self):
        coordination, _, motion, *_ = PLAYBOOKS
        del self.books[2]["content_version"]

        def newer(request):
            if request.url.params.get("playbook_id") == "4":
                return httpx.Response(
                    200, json={**self.books[4], "content_version": 4, "content": self.content[motion]}
                )

        self.failure = newer
        result = await self.org.verify(TUNNEL, "robot-secret")
        self.assertEqual(
            result["policy_issues"],
            [{"name": name, "status": "unreadable"} for name in (coordination, motion)],
        )
        self.assertFalse(self.writes)

    async def align(self, action, url=TUNNEL, key=KEY):
        snapshot = await self.org.verify(url, key)
        return await self.org.align_employees(action, url, key, snapshot, lambda updated: None)

    async def test_malformed_or_duplicate_specialty_does_not_grant_access(self):
        self.people["manipulation"]["role"] = "Specialty: manipulation\r\nSpecialty: unknown"
        self.people["perception"]["role"] = "Specialty: learning"
        self.books.pop()
        team = await self.org.verify(TUNNEL, KEY)
        self.assertFalse(team["ready"])
        self.assertEqual(team["duplicate_roles"], ["learning"])
        self.assertEqual(team["missing_roles"], ["manipulation", "perception"])
        self.assertEqual(team["unassigned_robot"], ["Manipulation"])
        self.assertEqual(team["missing_playbooks"], [list(PLAYBOOKS)[-1]])
        for action in ("configure", "reconnect"):
            with self.assertRaisesRegex(ValueError, "exactly one"):
                await self.align(action)
        self.assertFalse(self.writes)

    async def test_verify_preserves_roster_order_across_batches(self):
        for i in range(12):
            self.people[str(i)] = employee(str(i))
        team = await self.org.verify(TUNNEL, KEY)
        self.assertEqual([person["employee_id"] for person in team["employees"]], list(self.people))
        self.assertIsNone(team["employees"][-1]["role_aligned"])
        self.assertTrue(team["ready"])

    async def test_manager_can_be_aligned_before_staffing_without_changing_other_people(self):
        self.people.pop("learning")
        self.people["manipulation"]["employee_tools"] = []
        self.manager["role"] = "Older manager"
        self.manager["employee_tools"] = [*EXISTING, robot("manipulation")]
        self.assertFalse((await self.org.verify(TUNNEL, KEY))["ready"])
        with self.assertRaisesRegex(ValueError, "Connect the manager"):
            await self.org.request_staffing(TUNNEL, KEY)
        self.assertEqual(await self.align("bind"), {"updated": 1})
        self.assertEqual(self.manager["role"], "Older manager")
        self.assertEqual(self.manager["employee_tools"], [*EXISTING, robot("manager")])
        self.assertEqual(len(self.writes), 1)
        with self.assertRaisesRegex(ValueError, "exactly one"):
            await self.align("configure")

    async def test_custom_title_changes_neither_readiness_nor_robot_access(self):
        self.people["manipulation"]["title"] = "Motion Lead"
        team = await self.org.verify(TUNNEL, KEY)
        self.assertTrue(team["ready"])
        mover = next(e for e in team["employees"] if e["employee_id"] == "manipulation")
        self.assertEqual(mover["title"], "Motion Lead")
        self.assertEqual(mover["specialty"], "manipulation")
        self.assertEqual(await self.align("configure"), {"updated": 0})
        self.assertFalse(self.writes)

    async def test_configure_preserves_identity_custom_title_python_and_other_tools(self):
        self.people.pop("perception")
        old = "\r\nSpecialty: perception\r\nPrevious instructions\r\n"
        person = self.people["replacement"] = {**employee("replacement", *EXISTING), "role": old}
        self.manager["employee_tools"] = []
        self.assertFalse((await self.org.verify(TUNNEL, KEY))["ready"])
        self.assertEqual(await self.align("configure"), {"updated": 1})
        self.assertEqual(len(self.writes), 1)
        self.assertEqual(set(self.writes[0][1]), {"employee_id", "employee_tools"})
        self.assertEqual(person["employee_id"], "replacement")
        self.assertEqual(person["role"], old)
        self.assertNotIn("title", self.writes[0][1])
        self.assertEqual(person["title"], "Replacement")
        self.assertEqual(person["employee_tools"], [*EXISTING, robot("perception")])
        self.assertFalse(self.manager["employee_tools"])

    async def test_staffing_rechecks_for_a_completed_team_before_sending_another_message(self):
        with self.assertRaisesRegex(ValueError, "already assigned"):
            await self.org.request_staffing(TUNNEL, KEY)
        self.assertFalse(self.writes)

    async def test_alignment_adds_missing_python_without_replacing_current_robot_or_other_tools(self):
        tools = [*EXISTING[:-1], {**robot("manipulation"), "require_approval": "never"}]
        self.people["manipulation"]["employee_tools"] = tools
        self.people["perception"]["employee_tools"] = [{"type": "code_interpreter"}, robot("perception")]
        snapshot = await self.org.verify(TUNNEL, KEY)
        self.assertFalse(snapshot["ready"])
        self.assertEqual([e["python"] for e in snapshot["employees"]], [None, "missing", "ready", None])
        self.assertEqual(await self.align("configure"), {"updated": 1})
        self.assertEqual(
            self.writes[0][1], {"employee_id": "manipulation", "employee_tools": [*tools, PYTHON]}
        )
        self.assertTrue((await self.org.verify(TUNNEL, KEY))["ready"])
        self.assertEqual(await self.align("configure"), {"updated": 0})

    async def test_specialist_alignment_preserves_automatic_container_options(self):
        tool = {
            "type": "code_interpreter",
            "container": {"type": "auto", "file_ids": ["private"], "memory_limit": "4g"},
        }
        self.people["perception"]["employee_tools"] = [tool]
        self.assertEqual(await self.align("reconnect"), {"updated": 1})
        self.assertEqual(self.people["perception"]["employee_tools"], [tool, robot("perception")])
        team = await self.org.verify(TUNNEL, KEY)
        self.assertTrue(team["ready"])
        self.assertNotIn("private", json.dumps(team))

    async def test_custom_or_duplicate_interpreters_require_review_before_any_alignment_writes(self):
        self.people["manipulation"]["employee_tools"] = []
        for custom in [[{"type": "code_interpreter", "container": "private"}], [PYTHON, PYTHON]]:
            self.people["perception"]["employee_tools"] = [*custom, robot("perception")]
            team = await self.org.verify(TUNNEL, KEY)
            self.assertFalse(team["ready"])
            self.assertEqual(team["employees"][2]["python"], "custom")
            self.assertNotIn("private", json.dumps(team))
            for action in ("configure", "reconnect"):
                with self.assertRaisesRegex(ValueError, "automatic"):
                    await self.align(action)
        self.assertFalse(self.writes)

    async def test_setup_from_one_manager_to_three_specialists_is_repeatable(self):
        self.people = {"manager": self.manager}
        self.manager["employee_tools"] = EXISTING.copy()
        self.books = self.books[:2]
        await self.org.install_playbooks()
        await self.align("bind")
        await self.org.request_staffing(TUNNEL, KEY)
        # Simulate the manager filling the openings
        for eid, specialty in enumerate(SPECIALTIES, 1):
            self.people[str(eid)] = {**employee(str(eid), *EXISTING), "role": f"Specialty: {specialty}"}
        self.assertFalse((await self.org.verify(TUNNEL, KEY))["ready"])
        self.assertEqual(await self.align("configure"), {"updated": 3})
        self.assertTrue((await self.org.verify(TUNNEL, KEY))["ready"])
        self.assertEqual(sum(path == "/v1/message" for path, _ in self.writes), 1)
        self.assertEqual(await self.align("reconnect"), {"updated": 0})

    async def test_reconnect_removes_excess_access_without_deleting_people_or_unrelated_tools(self):
        self.people["analyst"] = employee("analyst", *EXISTING, robot("manipulation"))
        self.people["learning"]["employee_tools"] = [*EXISTING, robot("perception")]
        self.people["observer"] = employee("observer")
        pending = await self.org.verify(TUNNEL, KEY)
        self.assertFalse(pending["ready"])
        self.assertEqual(pending["unassigned_robot"], ["Analyst"])
        url = "https://camera-1.hostc.app/mcp"
        self.assertEqual(await self.align("reconnect", url, "new"), {"updated": 5})
        self.assertEqual(await self.align("reconnect", url, "new"), {"updated": 0})
        self.assertEqual(self.people["analyst"]["employee_tools"], EXISTING)
        self.assertEqual(self.people["analyst"]["role"], "Observe only.")
        self.assertEqual(self.people["learning"]["employee_tools"][:-1], EXISTING)
        for name in ROLE_TOOLS:
            self.assertEqual(self.people[name]["employee_tools"][-1], robot(name, url, "new"))
        self.assertTrue((await self.org.verify(url, "new"))["ready"])

    async def test_overbroad_missing_duplicate_and_wrong_credentials_are_all_stale(self):
        for override in [
            {"allowed_tools": list(ROBOT_TOOLS)},
            {"allowed_tools": None},
            {"allowed_tools": ["get_robot_state"]},
            {"authorization": robot_token(KEY, "manipulation")},
            {"server_url": "https://old"},
        ]:
            self.people["perception"]["employee_tools"] = [PYTHON, {**robot("perception"), **override}]
            self.assertFalse((await self.org.verify(TUNNEL, KEY))["ready"])
        self.people["perception"]["employee_tools"] = [PYTHON, robot("perception"), robot("perception")]
        self.assertFalse((await self.org.verify(TUNNEL, KEY))["ready"])
        self.assertEqual(await self.align("configure"), {"updated": 1})
        self.assertTrue((await self.org.verify(TUNNEL, KEY))["ready"])

    async def test_unassigned_robot_alias_cannot_hide_access_or_be_silently_removed(self):
        for alias in (
            {"server_url": TUNNEL},
            {"authorization": "Bearer " + robot_token(KEY, "manipulation")},
        ):
            self.people["learning"]["employee_tools"] = [{**EXISTING[1], **alias}]
            with self.assertRaisesRegex(ValueError, "Another MCP label"):
                await self.org.verify(TUNNEL, KEY)
        self.assertFalse(self.writes)

    async def test_empty_tools_and_a_reordered_roster_do_not_block_alignment(self):
        del self.people["learning"]["employee_tools"]
        self.people["perception"]["employee_tools"] = None
        reviewed = await self.org.verify(TUNNEL, KEY)
        self.assertFalse(reviewed["ready"])
        self.people = dict(reversed(self.people.items()))
        result = await self.org.align_employees("configure", TUNNEL, KEY, reviewed, lambda updated: None)
        self.assertEqual(result, {"updated": 2})
        self.assertEqual(self.people["learning"]["employee_tools"], [robot("learning")])
        self.assertEqual(self.people["perception"]["employee_tools"], [PYTHON, robot("perception")])
        self.assertTrue((await self.org.verify(TUNNEL, KEY))["ready"])

    async def test_terminated_manager_cannot_be_aligned(self):
        self.manager["employee_status"] = "terminated"
        with self.assertRaisesRegex(ValueError, "active general manager"):
            await self.align("bind")
        self.assertFalse(self.writes)

    async def test_staffing_rechecks_the_guides_before_messaging(self):
        await self.org.verify(TUNNEL, KEY)
        self.content[next(iter(PLAYBOOKS))] = "## Local findings\nNo operating instructions"
        with self.assertRaisesRegex(ValueError, "playbooks"):
            await self.org.request_staffing(TUNNEL, KEY)
        self.content[next(iter(PLAYBOOKS))] = "Custom handoff procedure."
        self.books.pop()
        with self.assertRaisesRegex(ValueError, "playbooks"):
            await self.org.request_staffing(TUNNEL, KEY)
        self.assertFalse(self.writes)

    async def test_stale_confirmation_cannot_overwrite_a_new_assignment_or_strip_access(self):
        reviewed = await self.org.verify(TUNNEL, KEY)
        self.people["other"] = employee("other", robot("manipulation"))
        with self.assertRaisesRegex(ValueError, "Team changed"):
            await self.org.align_employees("reconnect", TUNNEL, KEY, reviewed, lambda updated: None)
        self.assertFalse(self.writes)

    async def test_failed_specialist_update_can_resume_without_rewriting_current_profiles(self):
        for role in ("manipulation", "perception"):
            self.people[role]["employee_tools"] = []

        def fail_second(request):
            if request.method == "POST" and self.writes:
                return httpx.Response(500)

        self.failure = fail_second
        with self.assertRaises(RuntimeError):
            await self.align("configure")
        self.failure = None
        self.assertEqual(await self.align("configure"), {"updated": 1})
        self.assertEqual([body["employee_id"] for _, body in self.writes], ["manipulation", "perception"])

    async def test_repeat_install_preserves_existing_and_evolved_playbooks(self):
        missing = {
            "Manipulation and Spatial Perception - Image Measurements": "image_measurements.md",
            "General Manager and Learning - Task Retrospectives": "retrospectives.md",
        }
        self.books = [book for book in self.books if book["name"] not in missing]
        self.content[COORDINATION_PLAYBOOK] += "\n## Local findings\nKeep this finding."
        previous = self.content.copy()
        snapshot = await self.org.verify(TUNNEL, KEY)
        self.assertFalse(snapshot["ready"])
        self.assertCountEqual(snapshot["missing_playbooks"], missing)
        await self.org.install_playbooks()
        self.assertEqual(await self.org.install_playbooks(), {"installed": []})
        self.assertEqual(self.content, previous)
        self.assertEqual(
            self.writes,
            [
                ("/v1/playbook", {"organization_id": "org", "name": name, "content": self.guides[filename]})
                for name, filename in missing.items()
            ],
        )
        self.assertTrue((await self.org.verify(TUNNEL, KEY))["ready"])

    async def test_draft_title_does_not_satisfy_setup_or_prevent_installation(self):
        missing = [self.books[-1]["name"]]
        self.books[-1]["name"] += " (draft)"
        snapshot = await self.org.verify(TUNNEL, "robot-secret")
        self.assertFalse(snapshot["ready"])
        self.assertEqual(snapshot["missing_playbooks"], missing)
        self.assertEqual(await self.org.install_playbooks(), {"installed": missing})
        self.assertTrue((await self.org.verify(TUNNEL, "robot-secret"))["ready"])
        self.assertEqual([body["name"] for _, body in self.writes], missing)

    async def test_partial_install_resumes_without_rewriting_existing_book(self):
        self.books = self.books[:2]

        def fail_second(request):
            if request.method == "POST" and self.writes:
                return httpx.Response(500)

        self.failure = fail_second
        with self.assertRaisesRegex(RuntimeError, "500"):
            await self.org.install_playbooks()
        self.failure = None
        await self.org.install_playbooks()
        self.assertEqual([body["name"] for _, body in self.writes], list(PLAYBOOKS))

    def test_roles_and_guides_use_the_same_team_contract(self):
        for role in ROLE_TOOLS:
            text = role_text(role)
            for section in ("Scope", "Decisions", "Authority", "Default guide", "Handoff", "Output"):
                self.assertIn(f"**{section}** · ", text)
            for title, file in PLAYBOOKS.items():
                if file in ("geometry.md", "image_measurements.md"):
                    self.assertEqual(title in text, role in ("manipulation", "perception"))
                    self.assertIn(title, self.guides["motion.md"])
                    self.assertIn(title, self.guides["vision.md"])
                elif file == "retrospectives.md":
                    self.assertEqual(title in text, role in ("manager", "learning"))
                    self.assertIn(title, self.guides["operations.md"])
                else:
                    self.assertIn(title, text)
            self.assertEqual(SPECIALTY_LINE.findall(text), [role] if role in SPECIALTIES else [])
        operations, vision, motion = self.operating_guides
        for marker in (
            "grant_match",
            "task_board",
            "stop_motion",
            "get_joint_group",
            "message_employee",
        ):
            self.assertIn(marker, operations)
        for marker in ("arm_landmarks_mm", "capture_view", "message_employee", "captured_at"):
            self.assertIn(marker, vision)
        for marker in (
            'contact_mode="detect"',
            "group_mode",
            "preview_joint_group",
            "move_joint_group",
            "get_joint_group",
            "move_id",
            "both_tips",
            "shortfall_counts",
            "max_link_displacement_mm",
        ):
            self.assertIn(marker, motion)
        self.assertNotIn("contact_mode", role_text("learning"))
        self.assertEqual(ROLE_TOOLS["learning"], ("task_board",))

    def test_ticket_contract_separates_ownership_grant_and_physical_state(self):
        coordination, vision, motion = self.operating_guides
        for role, tools in ROLE_TOOLS.items():
            self.assertIn("task_board", tools)
            self.assertIn("task_board(task_id)", role_text(role))
            self.assertEqual("stop_motion" in tools, role in ("manager", "manipulation"))
        for guide in self.operating_guides:
            self.assertIn("task_board(task_id)", guide)
            self.assertNotIn("get_robot_state(task_id", guide)
        fields = ("latest_direction", "before_version", "criteria", "limits", "next_action", "review_for")
        for field in fields:
            self.assertIn(f"`{field}`", coordination)
        for action in ("update", "comment", "complete", "block"):
            self.assertIn(f'action="{action}"', coordination)
        self.assertIn("manager must own the decision", coordination)
        self.assertIn("`hold_verified` is false", coordination)
        self.assertIn("`handoff=true`", coordination)
        self.assertIn("`steps`, `last_move`", coordination)
        self.assertIn("`last_move`", vision)
        self.assertIn("paging past comments", coordination)
        self.assertIn("replies and self-messages", coordination)
        self.assertIn("original forecast, first measured result", motion)
        self.assertIn("decisive originals and outcome together", motion)
        self.assertIn("`steps` and `travel`", motion)
        self.assertIn('owner="manipulation"', motion)
        self.assertIn("get_robot_state()", motion)
        self.assertIn("Withhold motion during review", vision)
        self.assertIn("advance `state_revision` without movement", vision)
        for text in (role_text("manager"), coordination):
            self.assertIn("stop_motion()", text)
            self.assertNotIn("stop_motion(task_id", text)

    def test_shared_guides_scope_actions_to_roles_and_active_assignments(self):
        coordination, vision, motion = self.operating_guides
        for guide in self.operating_guides:
            self.assertIn("the manager or Manipulation calls `stop_motion()`", guide)
            self.assertIn("Other witnesses alert both", guide)
        for text in (vision, coordination, role_text("perception")):
            self.assertIn("`review_for`", text)
        self.assertIn("A manager’s review returns to the manager", role_text("perception"))
        self.assertIn("No movement or reassignment", coordination)
        self.assertIn("`grant_end_reason`", coordination)
        self.assertIn("Only Manipulation can use `preview_joint_group`", self.guides["geometry.md"])
        self.assertIn("Learning reviews recorded evidence only", vision)
        self.assertIn("`preview.precision`", motion)
        self.assertIn("`target_reached=false`", motion)
        self.assertIn("unused close limit", motion)
        self.assertIn("`gripper_contact.contact_latched`", motion)

    def test_roles_select_a_guide_by_decision(self):
        titles = {filename: title for title, filename in PLAYBOOKS.items()}
        for role, guide in (
            ("manager", "operations.md"),
            ("manipulation", "motion.md"),
            ("perception", "vision.md"),
            ("learning", "retrospectives.md"),
        ):
            self.assertIn(f"**Default guide** · **{titles[guide]}**", role_text(role))
        self.assertIn("closed ticket", role_text("learning"))
        self.assertIn("comment", role_text("learning"))
        for role in ROLE_TOOLS:
            self.assertIn("list_playbooks", role_text(role))
            self.assertIn("`read_playbook`", role_text(role))

    def test_operating_guides_include_decision_flows(self):
        decisions = {
            "operations.md": (
                "Disputed planning conclusion| Ask",
                "Correction stalls| Compare",
                "Record evidence once · keep ownership",
                "asks Spatial Perception once",
                "whole approach",
                "Mover answers",
                "Manager verifies the deciding reason",
                "Manager requests one retrospective",
                "Deciding assumption unexamined| Ask",
                "Still valid · reuse finding| Reply",
                "Incomplete · return once",
                "Stop immediately",
            ),
            "retrospectives.md": (
                "Learning records what to repeat or change",
                "Manager adopts, holds or drops",
                "next comparable review",
            ),
            "motion.md": (
                "Check grant, pose, sweep and exact preview",
                "Command once",
                "Stop and never replay",
                "Hand off under Coordination",
                "Verify travel",
                "Verify -->|Reassess the same objective| Plan",
                "confirmed no command",
            ),
            "vision.md": (
                "Check both tips and shafts while visible",
                "Recover last clear view",
                "Measure original files in Python",
                "Use the finding",
                "Ambiguous first contact",
                "independent second opinion",
            ),
        }
        for name, labels in decisions.items():
            with self.subTest(guide=name):
                tokens = MarkdownIt().parse(self.guides[name])
                flows = [t.content for t in tokens if t.type == "fence" and t.info == "mermaid"]
                self.assertEqual(len(flows), 1)
                self.assertTrue(flows[0].startswith("flowchart TD"))
                if name == "vision.md":
                    for action in ("Preview", "Command once", "Move -->"):
                        self.assertNotIn(action, flows[0])
                for label in labels:
                    self.assertIn(label, flows[0])

    def test_python_examples_are_available_in_one_guide_per_decision(self):
        _, vision, motion = self.operating_guides
        examples = {
            "geometry.md": ("rank_previews", "geometry", "compare", "opposed"),
            "image_measurements.md": ("attachment_path", "open_frame", "track", "forecast_gap"),
        }
        for filename, methods in examples.items():
            for name in methods:
                owners = [file for file, text in self.guides.items() if f"def {name}(" in text]
                self.assertEqual(owners, [filename], name)
        for file in self.guides.keys() - examples.keys():
            self.assertNotIn("```python", self.guides[file])
        for text in (role_text("manipulation"), motion):
            self.assertIn("Python Geometry Reference", text)
            for method in ("pose searches", "gap forecasts", "uncertain contact ranges"):
                self.assertIn(method, text)
        self.assertIn("use Python directly for arithmetic", motion)
        self.assertIn("when progress stalls", motion)
        self.assertIn("If Python or reliable inputs are missing", motion)
        self.assertIn("grant_match=true", motion)
        self.assertIn("tip_displacements_mm", motion)
        self.assertIn("rejection_reason", motion)
        self.assertIn("motion_warning", motion)
        self.assertIn("contact.position_hold_verified", motion)
        self.assertIn("forecast_gap", vision)
        for text in (vision, motion, role_text("manipulation"), role_text("perception")):
            self.assertIn("Python Geometry Reference", text)
            self.assertIn("Image Measurements", text)
            self.assertIn("pixel measurements", text)
        self.assertIn("within measurement uncertainty", motion)
        for role in ROLE_TOOLS:
            text = role_text(role)
            self.assertNotIn("sampled_zero", text)
            self.assertNotIn("contact_mode=", text)
            self.assertNotIn("```", text)

    def test_owner_limits_and_feedback_govern_open_goals(self):
        coordination, _, motion = self.operating_guides
        self.assertIn("Never add your own move or travel limits", role_text("manager"))
        self.assertIn("use measured feedback", role_text("manipulation"))
        self.assertIn("No additional owner restrictions", coordination)
        self.assertIn("Replace only what the owner changed", coordination)
        self.assertIn("Count prior movement toward task-wide limits", coordination)
        self.assertIn("subtract the recorded baseline", motion)
        self.assertIn("Each settled command counts once, including a group", motion)
        self.assertIn("new evidence or a changed assumption", motion)
        self.assertIn("owner limit prevents further motion", motion)

    def test_route_comparison_tracks_recovery_and_when_to_move_separately(self):
        _, vision, motion = self.operating_guides
        self.assertIn("net progress through the next correction", motion)
        self.assertIn("both pads a path to opposing surfaces", motion)
        self.assertIn("different orders reach the same pose, compare what each reveals or avoids", motion)
        self.assertIn("fails to recover as predicted", motion)
        self.assertIn("intermediate observation", motion)
        self.assertIn("compare a direct move or eligible group with separate moves", motion)
        self.assertIn("largest recent comparable error", motion)
        self.assertIn("view before the sequence", vision)
        self.assertIn("only for the next move", vision)

    def test_corrections_compare_the_whole_sequence_and_keep_reviews_distinct(self):
        coordination, vision, motion = self.operating_guides
        self.assertIn("whole correction against the original obstacle", motion)
        self.assertIn("compare keeping the offset with reversing it", motion)
        self.assertIn("visible condition a setup move should create", motion)
        self.assertIn("two plausible results that would lead to different decisions", motion)
        self.assertIn("same obstacle", self.guides["geometry.md"])
        self.assertIn("photo reply needs no new assignment", role_text("manipulation"))
        self.assertIn("Include the question in any needed contact review", coordination)
        self.assertIn("separate route finding in the same reply", vision)
        self.assertIn("contact verdict and route finding separately in the same reply", role_text("perception"))

    def test_open_goal_survives_corrections_and_photo_self_messages(self):
        coordination, vision, motion = self.operating_guides
        for text in (role_text("manager"), coordination):
            self.assertIn("full authorized outcome and success criteria", text)
        mover = role_text("manipulation")
        self.assertIn("without per-step approval", mover)
        self.assertIn("only the specified step", mover)
        self.assertIn("Continue independently", motion)
        resume = vision.split("**Same assignment.**")[1].split("**Live handoff.**")[0]
        self.assertIn("assigned outcome, forecast and next decision", resume)
        self.assertIn("match the handoff", resume)
        self.assertIn("If still assigned", resume)
        self.assertIn("continue the same objective", resume)
        self.assertIn("handoff version for live assignments", vision)

    def test_recurring_obstacle_is_evidence_until_someone_else_must_decide(self):
        coordination, _, motion = self.operating_guides
        record = coordination.split("**Recurring obstacle.**")[1].split("**Manager check.**")[0]
        self.assertIn('action="comment"', record)
        self.assertNotIn('action="update"', record)
        self.assertNotIn("message_employee", record)
        self.assertIn("Keep ownership", record)
        self.assertIn("Hand off when another employee must decide", record)
        self.assertNotIn("notify the manager once", role_text("manipulation"))
        self.assertNotIn("stall report", motion)

    def test_approach_checks_open_jaws_before_losing_the_deciding_view(self):
        _, vision, motion = self.operating_guides
        sweep = motion.split("## Reason about the next sweep")[1].split("\n## ")[0]
        self.assertIn("Vision’s last clear view check", sweep)
        approach = vision.split("**Last clear view.**")[1].split("\n\n")[0]
        for cue in ("Before a move hides", "fingertip or shaft", "open jaws", "keeps it visible"):
            self.assertIn(cue, approach)
        self.assertIn("projected gap cannot establish depth", approach)
        self.assertIn("Check prediction error against the settled view", vision)

    def test_unknown_depth_allows_observation_without_dismissing_interference(self):
        _, vision, motion = self.operating_guides
        for guide in (motion, vision):
            self.assertIn("target depth", guide)
            self.assertIn("observation", guide)
            self.assertIn("prediction error", guide)
        self.assertIn("observation or recovery step before solving the approach", motion)
        self.assertIn("requires no internal camera view", motion)
        self.assertIn("neither obstruction nor safe passage", motion)
        self.assertIn("Hold the affected step", motion)
        self.assertIn("Never probe by contact", motion)
        self.assertIn("motor current and load", motion)
        self.assertIn("cannot rule out contact", motion)
        for field in (
            "model_link_gaps",
            "sampled_min_mm",
            "sampled_zero",
            "fixed_at_start",
            "changing_at_start",
            "excluded_hinges",
            "model_sweep.bounds_mm",
            "model_sweep.covered_pairs",
            "limiting_pair",
            "lower_bound_mm",
        ):
            self.assertIn(field, motion)

    def test_grasp_plan_survives_a_visual_handoff(self):
        _, vision, motion = self.operating_guides
        self.assertIn("both pads", role_text("manipulation"))
        choice, plan = motion.split("## Plan backward from the finish")
        self.assertIn("as soon as a view suggests a contact surface", plan)
        self.assertIn("which pad could touch first", plan.lower())
        self.assertIn("what would change your choice", choice)
        plan = plan.split("\n## ")[0]
        self.assertIn("another seat or direction", plan)
        self.assertIn("several openings through closure", plan)
        for cue in ("opposing surfaces", "jaw opening", "wrist orientation", "both_tips", "withdraw"):
            self.assertIn(cue, plan.lower())
        for cue in (
            "at the same height",
            "left and right margins separately",
            "only for projected fit",
            "sections or depths cannot be matched",
            "tighter side",
            "height and angle separately",
            "reset comparisons",
        ):
            self.assertIn(cue, vision.lower())
        for cue in ("falls short", "reverse the gain", "change your next decision", "shortfall_counts"):
            self.assertIn(cue, plan)
        handoff = vision.split("## Forward the original evidence")[1].split("\n## ")[0]
        for cue in ("intended contact", "predicted change", "earlier view"):
            self.assertIn(cue, handoff.lower())

    def test_disputed_planning_closure_requires_one_independent_challenge(self):
        coordination, _, motion = self.operating_guides
        manager, mover, reviewer = map(role_text, ("manager", "manipulation", "perception"))
        for text in (manager, coordination, mover):
            self.assertIn("explicit movement assignment", text)
            self.assertIn("Spatial Perception", text)
        for text in (manager, mover, reviewer, coordination):
            self.assertIn("whole approach", text)
        self.assertIn("hypotheses separate from the owner’s objective and restrictions", manager)
        self.assertIn("deciding assumption", manager)
        self.assertIn("which assumption changed", mover)
        self.assertIn("keep them out of `limits`", coordination)
        self.assertIn("same assumption", coordination)
        self.assertIn("new disputed reason", coordination)
        self.assertIn("incomplete search", coordination)
        self.assertIn("only the missing question to Manipulation once", coordination)
        self.assertIn("Never wait for review", manager)
        self.assertIn("Spatial Perception once per disputed assumption", mover)
        self.assertIn("Answer the objection", mover)
        self.assertIn("You cannot choose the route", reviewer)
        self.assertIn("directly to Manipulation", reviewer)
        self.assertIn("planning challenge", motion)
        self.assertIn("neutral question", coordination)
        self.assertIn("A failed handoff", coordination)
        self.assertIn("A reply never resumes motion", coordination)
        self.assertIn("Never loop", coordination)
        self.assertEqual(
            set(ROLE_TOOLS["perception"]),
            {"task_board", "get_robot_state", "capture_view", "preview_joint_move"},
        )

    def test_visual_handoffs_preserve_originals_and_allow_parallel_investigation(self):
        operations, vision, _ = self.operating_guides
        for text in (vision, operations, role_text("perception")):
            self.assertIn("last clear view", text)
        self.assertIn("sender_id", operations)
        for marker in (
            "`read_employee_inbox`",
            "`pagination_token`",
            "earlier tasks",
            "attachment key and capture time",
            "A photo never grants authority",
            "in parallel",
            "observed versus predicted change",
            "self-messages and reviews",
            "earliest informative pair",
            "limiting change",
            "capture_view(include_image=true)",
            "in this turn without a self-message",
            "originals attached to the current message",
            "Match each `filename` to its capture time",
            "context.sha256",
            "send the originals to yourself",
            "send the originals directly to Spatial Perception",
            "once per batch",
            "calculation inputs and deciding question together in the final batch",
            "original descriptors in `attachments`",
            "Never recapture",
            "Only a settled capture",
        ):
            self.assertIn(marker, vision)

    def test_manager_initiates_one_retrospective_per_verdict(self):
        manager = role_text("manager")
        self.assertIn("After every completed or blocked task, initiate one retrospective with Learning in the same turn", manager)
        review = self.guides["retrospectives.md"]
        self.assertNotIn("## Review every closed task", self.guides["operations.md"])
        request, assessment = review.split("## Review decisions in order")
        self.assertIn("without suggesting a cause or singling out a step", request)
        self.assertIn("the owner’s original request", request)
        self.assertIn("manager’s assumptions or added constraints", assessment)
        self.assertIn("Independently identify the earliest decision", assessment)
        for cue in (
            "send Learning one retrospective request via `message_employee`",
            "every `completed` or `blocked` ticket",
            "even if nothing moved",
            "without waiting for Learning",
            "A stop or revocation alone is not a verdict",
            "Never reassign a closed ticket",
            "Never start another retrospective from a review reply",
        ):
            self.assertIn(cue, review)

    def test_learning_review_is_independent_and_cannot_reopen_work(self):
        learning = role_text("learning")
        self.assertIn("after closure", learning.lower())
        self.assertIn("Never reopen", learning)
        self.assertIn("no independent confirmation", self.guides["retrospectives.md"])
        self.assertIn("retrospective is a separate assignment", learning)
        self.assertIn("what to repeat and what to change", learning)
        self.assertIn("exact proposed wording", learning)
        self.assertIn("earliest decision", learning)
        self.assertIn("stopping separately", learning)
        self.assertIn("original task", learning)
        review = self.guides["retrospectives.md"]
        for cue in (
            "original assignment",
            "earliest informative pair",
            "first observation after it",
            "first sign of the obstacle",
            "recover the earlier originals",
            "read_employee_inbox",
            "final evidence",
            "earliest decision",
            "reason for stopping",
            "counterevidence",
            "comparable tickets",
            "complete only missing work",
            "`edit_playbook_content`",
            "`content_version`",
            "verify the saved version",
        ):
            self.assertIn(cue, review)
        self.assertIn("independent attempts", review)
        self.assertIn("## Local findings", review)
        self.assertIn("Mermaid", review)

    def test_manager_can_apply_owner_requests_and_lessons_to_roles_or_playbooks(self):
        manager = role_text("manager")
        self.assertIn("use the owner’s message as the work record", manager)
        self.assertIn("No retrospective or motion grant is required", manager)
        self.assertIn("`get_robot_state()`", manager)
        self.assertIn('`mode="ai"`', manager)
        self.assertIn("Organization Manager - Hiring and Employee Role Design", manager)
        self.assertIn("Organization Manager - Playbook Writing and Maintenance Standard", manager)
        learning = role_text("learning")
        self.assertIn("affected playbook or role", learning)
        self.assertIn("Never reopen a grant, direct live work, change roles or tools, or edit playbooks", learning)
        review = self.guides["retrospectives.md"]
        self.assertIn("Manager updates the playbook or role", review)
        self.assertIn("defer the edit", review)
        for tool in ("edit_employee_role", "read_employee_profile", "role_version"):
            self.assertIn(f"`{tool}`", review)

    def test_retrospective_checks_whether_earlier_findings_helped(self):
        workflow, review = self.guides["operations.md"], self.guides["retrospectives.md"]
        self.assertIn("name the rule and expected effect", workflow)
        for cue in (
            "recorded prediction",
            "If nothing moved",
            "Separate simulation from hardware",
            "Multiple reports of one attempt count once",
            "whether the team used it and whether it helped",
            "Never request a test move",
            "For a lesson specific to this setup, use `## Local findings`",
            "**Adopt**",
            "**Hold**",
            "**Drop**",
            "missing observation",
        ):
            self.assertIn(cue, review)

    def test_planning_review_cannot_qualify_as_independent_grasp_support(self):
        operations, vision, motion = self.operating_guides
        self.assertIn("cannot replace", operations)
        self.assertIn("second opinion", motion)
        self.assertIn("separate second opinion", role_text("manipulation"))
        self.assertIn("cannot approve a grasp", role_text("perception"))
        self.assertIn("Unticketed exercise", vision)
        self.assertIn("proposal and supplied views", vision)
        self.assertIn("No ticket, grant or movement", vision)
        for marker in (
            "A route opinion cannot replace",
            "revision",
            "close limit",
            "originals",
            "`supported`",
            "`unsupported`",
            "`unclear`",
            "Silence never qualifies",
            "independent verification",
            "invalidates the finding",
        ):
            self.assertIn(marker, vision)

    async def test_alignment_rejects_invalid_action_key_and_untrusted_endpoint(self):
        for invalid in ("test.hostc.app.example", "test.hostc.app@evil.example", "hostc.app"):
            with self.assertRaises(ValueError):
                await self.align("bind", f"https://{invalid}/mcp")
        with self.assertRaises(ValueError):
            await self.align("fire")
        with self.assertRaises(ValueError):
            await self.align("configure", TUNNEL, "")
        self.assertFalse(self.writes)

    async def test_only_staffing_messages_the_manager_and_leaves_alignment_to_dashboard(self):
        self.people.pop("learning")
        with self.assertRaises(ValueError):
            await self.org.request_staffing("", "robot-secret")
        await self.org.request_staffing(TUNNEL, "robot-secret")
        self.assertEqual([path for path, _ in self.writes], ["/v1/message"])
        body = self.writes[0][1]
        self.assertEqual(body["employee_id"], "manager")
        text = body["text"]
        self.assertIn("hire only missing", text.lower())
        self.assertIn("Robot Arm Team - Task Coordination and Execution", text)
        for absent in ("secret", "edit_employee_role", "replace_employee_tools"):
            self.assertNotIn(absent, text)
        for instruction in (
            "every roster page",
            "Keep existing titles",
            "Never terminate",
            "unrelated employees",
            "all tools unchanged",
            "no physical movement",
        ):
            self.assertIn(instruction, text)
        self.assertCountEqual(SPECIALTY_LINE.findall(text), SPECIALTIES)
        for role, title in SPECIALTIES.items():
            self.assertIn(title, text)
            self.assertNotIn(role_text(role), text)
        self.assertNotIn("Specialty:", self.guides["operations.md"])

    async def test_read_versions_uses_only_the_requested_version_and_hides_employee_tools(self):
        def history(request):
            if request.url.path == "/v1/employee":
                self.assertEqual(dict(request.url.params), {"employee_id": "manager", "role_version": "2"})
                return httpx.Response(200, json={**self.manager, "role": "Prior role", "role_version": 2})
            self.assertEqual(request.url.path, "/v1/playbook")
            self.assertEqual(dict(request.url.params), {"playbook_id": "0", "content_version": "1"})
            return httpx.Response(200, json={**self.books[0], "content": "Prior text", "content_version": 1})

        self.failure = history
        self.assertEqual(await self.org.role("manager", 2), {"role": "Prior role", "role_version": 2})
        self.assertEqual(
            await self.org.playbook("0", 1), {"name": "Hiring", "content": "Prior text", "content_version": 1}
        )
        self.assertEqual(self.reads, ["/v1/employee", "/v1/playbook"])
        self.assertFalse(self.writes)

    async def test_history_does_not_return_another_organization_item_or_version(self):
        for read, item_id, item, id_key in (
            (self.org.role, "manager", self.manager, "employee_id"),
            (self.org.playbook, "0", self.books[0], "playbook_id"),
        ):
            for mismatch in ({"organization_id": "other"}, {id_key: "other"}):
                with patch.dict(item, mismatch), self.assertRaisesRegex(ValueError, "organization"):
                    await read(item_id)
            with self.assertRaisesRegex(RuntimeError, "version"):
                await read(item_id, 2)
        self.assertFalse(self.writes)

    async def test_upload_message_and_poll(self):
        jpeg = b"\xff\xd8image\xff\xd9"
        key = await self.org.upload(jpeg)
        self.assertEqual(
            self.writes[0],
            (
                "/v1/attachment",
                {
                    "extension": "jpg",
                    "content_base64": base64.b64encode(jpeg).decode(),
                },
            ),
        )
        files = [{"key": key, "name": "workspace", "context": {"source": "phone"}}]
        message = await self.org.send("Inspect the view", files, employee_id="perception")
        self.assertEqual(message["employee_id"], "perception")
        self.assertEqual(self.reads, [])
        self.assertEqual(message["attachments"], files)
        self.assertEqual(message["text"], "Inspect the view")
        self.assertEqual((await self.org.message(message["message_id"]))["message_status"], "done")
        self.assertEqual((await self.org.inbox("manager", "next ?&+"))["result"], [self.message_data])
        self.assertEqual((await self.org.playbook("0"))["content"], "Revised")
        grant = "task_" + "a" * 32
        text = motion_message("Reach", grant, simulated=False)
        task = await self.org.send(text, [], employee_id="manager")
        self.assertEqual(task["employee_id"], "manager")
        self.assertEqual(task["text"], f"Reach\n\nAuthorized robot task ID: {grant}")
        self.assertNotIn("attachments", task)

    async def test_original_frames_keep_order_and_pose_through_review_and_learning(self):
        frames = [
            {
                "name": "workspace",
                "key": f"{second}.jpg",
                "context": {
                    "captured_at": f"2026-01-01T00:00:{second}Z",
                    "source": "phone",
                    "state_revision": revision,
                    "arm_landmarks_mm": {"fixed_tip": {"x": revision, "y": 5, "z": 220}},
                },
            }
            for second, revision in [(10, 1), (12, 1), (20, 3), (22, 5), (24, 7)]
        ]
        for recipient, originals in (
            ("perception", frames[:2]),
            ("manipulation", frames[:3]),
            ("learning", frames),
        ):
            await self.org.send("Compare the original views", originals, employee_id=recipient)
            self.assertEqual(self.writes[-1][1]["attachments"], originals)

    async def test_failures_do_not_retry_writes_or_expose_credentials(self):
        for bad in (b"", b"x" * (5 * 1024 * 1024 + 1)):
            with self.assertRaises(ValueError):
                await self.org.upload(bad)
        for bad in (" ", "多" * 5200):
            with self.assertRaises(ValueError):
                await self.org.send(bad, [], employee_id="manager")
        for failure in (
            httpx.Response(401),
            httpx.Response(502, text="owner-secret"),
            httpx.Response(200, text="invalid"),
        ):
            self.failure = lambda request, response=failure: response
            with self.assertRaises(RuntimeError) as error:
                await self.org.upload(b"pixels")
            self.assertNotIn("secret", str(error.exception))

        def network_error(request):
            self.writes.append(request.url.path)
            raise httpx.ConnectError("owner-secret")

        self.failure = network_error
        with self.assertRaisesRegex(RuntimeError, "Verify its status"):
            await self.org.upload(b"pixels")
        self.assertEqual(self.writes, ["/v1/attachment"])
