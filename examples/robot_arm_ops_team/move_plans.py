from contextlib import nullcontext
from uuid import uuid4

from controller import MoveRejected

MAX_PLANS = 128


class MovePlans:
    def __init__(self, controller):
        self.controller = controller
        self._plans = {}

    def review(self, preview, task_id, *, inspector=False):
        if task_id is not None and task_id != self.controller.team_task_id:
            raise ValueError("Check the active team grant before saving a preview.")
        single = "joint" in preview
        targets = {preview["joint"]: preview["target"]} if single else preview["targets"]
        save = (task_id is not None or inspector) and not preview.get("rejection_reason")
        move_id = uuid4().hex if save else None
        plan = {
            "move_id": move_id,
            "targets": targets,
            "state_revision": preview["state_revision"],
            "status": "previewed",
            "simulated": self.controller.simulated,
            "results": None,
            "contact_mode": preview.get("contact_mode"),
        }
        if save:
            if len(self._plans) >= MAX_PLANS:
                # Discard unused previews before measured results and never forget an active move
                idle = (k for k, v in self._plans.items() if v["status"] != "moving")
                key = min(
                    idle,
                    key=lambda k: self._plans[k]["status"] not in ("previewed", "rejected"),
                    default=None,
                )
                if key is None:
                    raise ValueError("Wait for an active move to finish before planning another.")
                del self._plans[key]
            self._plans[task_id, move_id] = {**plan, "start_encoders": preview["start_encoders"]}
        return {"move_id": move_id, **preview} if single else {**plan, "preview": preview}

    def get(self, task_id, move_id):
        try:
            plan = self._plans[task_id, move_id]
        except KeyError:
            raise ValueError("Unknown move. Check the task and move IDs. Never replay a lost move.") from None
        if plan["status"] == "previewed" and (
            plan["state_revision"] != self.controller.state()["state_revision"]
            or (task_id is not None and task_id != self.controller.team_task_id)
        ):
            plan["status"] = "rejected"
        return plan

    async def move(self, plan, task_id, *, group):
        if task_id is not None and task_id != self.controller.team_task_id:
            raise ValueError("Check the active motion authorization before moving.")
        if plan["status"] != "previewed":
            raise ValueError("Only a current, unused preview can move. Check get_joint_group.")
        targets = plan["targets"]
        if group != (len(targets) > 1):
            raise ValueError("Use the move tool matching the reviewed preview.")
        state_revision = plan["state_revision"]
        grant = (
            self.controller.inspector_grant(state_revision)
            if task_id is None
            else nullcontext((task_id, state_revision))
        )
        with grant as (authority, revision):
            start = plan.pop("start_encoders")
            plan["status"] = "moving"
            try:
                if group:
                    result = await self.controller.move_joint_group(
                        targets, revision, authority, start_encoders=start
                    )
                else:
                    ((joint, target),) = targets.items()
                    result = await self.controller.move(
                        joint,
                        target,
                        revision,
                        authority,
                        contact_mode=plan["contact_mode"],
                        start_encoders=start,
                    )
            except MoveRejected:
                plan["status"] = "rejected"
                raise
            except BaseException:
                plan["status"] = "unverified"
                raise
        if task_id is None:
            result["state_revision"] = self.controller.state()["state_revision"]
        results = result["results"] if group else {result["joint"]: result}
        plan.update(status="settled", state_revision=result["state_revision"], results=results)
        return plan if group else result
