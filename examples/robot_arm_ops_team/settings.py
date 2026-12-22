import hashlib
import json
import os
import re
import secrets
from dataclasses import dataclass, field
from pathlib import Path
from shutil import copyfile
from tempfile import TemporaryDirectory
from threading import Lock

from dotenv import dotenv_values, set_key

from tunnel import HOSTS

CONFIG_FILE = Path(__file__).parent / "local" / ".config"
_file_lock = Lock()


def discover_arm():
    try:
        from lerobot.utils.constants import HF_LEROBOT_CALIBRATION, ROBOTS
        from serial.tools.list_ports import comports
    except ImportError:
        raise RuntimeError(
            "For USB control, run python -m pip install -r examples/robot_arm_ops_team/requirements.txt "
            "from the repository root."
        ) from None

    ports = set()
    for device in comports():
        port = Path(device.device)
        if device.vid is None and not re.fullmatch(r"(ttyACM|ttyUSB|COM)[0-9]+", port.name):
            continue
        # Prefer LeRobot's tty path over the cu alias for the same USB adapter
        if port.name.startswith("cu."):
            tty = port.with_name("tty." + port.name[3:])
            if tty.exists():
                port = tty
        ports.add(str(port))
    directory = HF_LEROBOT_CALIBRATION / ROBOTS / "so_follower"
    ids = sorted(path.stem for path in directory.glob("*.json") if path.is_file())
    return {"ports": sorted(ports), "robot_ids": ids}


def validate_api_key(value, provider="Prompt Functions user"):
    if not isinstance(value, str) or not re.fullmatch(r"[!-~]+", value):
        raise ValueError(f"Enter a valid {provider} API key.")


def _update_file(**changes):
    # Publish related settings together, especially the organization and its two keys
    with _file_lock:
        CONFIG_FILE.parent.mkdir(mode=0o700, exist_ok=True)
        with TemporaryDirectory(dir=CONFIG_FILE.parent) as directory:
            draft = Path(directory) / ".config"
            if CONFIG_FILE.exists():
                copyfile(CONFIG_FILE, draft)
            for name, value in changes.items():
                set_key(draft, name, str(value), quote_mode="auto")
            draft.chmod(0o600)
            draft.replace(CONFIG_FILE)


def motor_profile(robot_id, calibration):
    # The USB port can change across restarts. Match the saved calibration instead.
    identity = json.dumps([robot_id, calibration], sort_keys=True)
    return "MOTOR_ORIGINAL_P_" + hashlib.sha256(identity.encode()).hexdigest()[:16]


def load_motor_gains(profile):
    value = dotenv_values(CONFIG_FILE, interpolate=False).get(profile, "{}")
    gains = json.loads(value or "null")
    if not isinstance(gains, dict) or any(type(p) is not int or not 1 <= p <= 254 for p in gains.values()):
        raise ValueError("invalid saved motor gains")
    return gains


def save_motor_gains(profile, gains):
    _update_file(**{profile: json.dumps(gains, separators=(",", ":"))})


def load_arm_reference(key, identity):
    value = dotenv_values(CONFIG_FILE, interpolate=False).get(key)
    if value:
        try:
            saved = json.loads(value)
            if saved["arm"] == identity:
                return saved["reference"]
        except (ValueError, KeyError, TypeError):
            pass
    return {}


def save_arm_reference(key, identity, reference):
    value = json.dumps({"arm": identity, "reference": reference}, separators=(",", ":"))
    _update_file(**{key: value})


@dataclass
class Settings:
    organization_id: str = ""
    port: str = ""
    robot_id: str = "so101"
    owner_key: str = field(default="", repr=False)
    robot_key: str = field(default_factory=lambda: secrets.token_urlsafe(32), repr=False)
    dashboard_port: int = 8765
    tunnel_provider: str = "cloudflare"

    @classmethod
    def load(cls, dashboard_port: int | None = None):
        if CONFIG_FILE.is_symlink():
            raise ValueError("Use a regular file for local/.config.")
        config = dotenv_values(CONFIG_FILE, interpolate=False)

        def value(name):
            return (config.get(name, os.getenv(name, "")) or "").strip()

        # Keep both keys out of child processes such as tunnel clients
        owner = value("PROMPT_FUNCTIONS_API_KEY")
        robot = value("ROBOT_MCP_API_KEY")
        os.environ.pop("PROMPT_FUNCTIONS_API_KEY", None)
        os.environ.pop("ROBOT_MCP_API_KEY", None)
        if owner:
            validate_api_key(owner)
        if robot and (not re.fullmatch(r"[!-~]{24,}", robot) or robot == owner):
            raise ValueError("Use a dedicated ROBOT_MCP_API_KEY of at least 24 visible ASCII characters.")

        if dashboard_port is None:
            try:
                dashboard_port = int(value("DASHBOARD_PORT") or cls.dashboard_port)
            except ValueError:
                raise ValueError("DASHBOARD_PORT must be a number between 1 and 65533.") from None
        if not 1 <= dashboard_port <= 65533:
            raise ValueError("The dashboard port must leave two more ports available (1–65533).")
        provider = value("TUNNEL_PROVIDER").lower() or cls.tunnel_provider
        if provider not in HOSTS:
            raise ValueError("Set TUNNEL_PROVIDER to cloudflare or hostc.")

        settings = cls(
            dashboard_port=dashboard_port,
            tunnel_provider=provider,
            port=value("ARM_PORT"),
            robot_id=value("ARM_ID") or cls.robot_id,
            organization_id=value("PROMPT_FUNCTIONS_ORGANIZATION_ID"),
            owner_key=owner,
        )
        # Only derive role credentials from a key marked for scoped access
        unscoped_key = bool(robot) and value("ROBOT_ACCESS") != "scoped"
        if robot and not unscoped_key:
            settings.robot_key = robot
        if not CONFIG_FILE.exists():
            _update_file(
                PROMPT_FUNCTIONS_API_KEY="",
                PROMPT_FUNCTIONS_ORGANIZATION_ID=settings.organization_id,
                ROBOT_MCP_API_KEY=settings.robot_key,
                ROBOT_ACCESS="scoped",
                ARM_PORT=settings.port,
                ARM_ID=settings.robot_id,
                TUNNEL_PROVIDER=provider,
                DASHBOARD_PORT=cls.dashboard_port,
            )
        elif unscoped_key or not config.get("ROBOT_MCP_API_KEY"):
            _update_file(ROBOT_MCP_API_KEY=settings.robot_key, ROBOT_ACCESS="scoped")
        elif os.name == "posix":
            CONFIG_FILE.chmod(0o600)
        return settings

    def public(self):
        return {
            "organization_id": self.organization_id,
            "port": self.port,
            "robot_id": self.robot_id,
            "has_owner_key": bool(self.owner_key),
        }

    @staticmethod
    def arm_selection(data):
        port = data["port"].strip()
        robot_id = data["robot_id"].strip()
        if not port:
            raise ValueError("Select a serial port.")
        if not robot_id or Path(robot_id).name != robot_id or robot_id in (".", ".."):
            raise ValueError("Use a calibration ID such as so101.")
        return port, robot_id

    def save_arm(self, data):
        port, robot_id = self.arm_selection(data)
        _update_file(ARM_PORT=port, ARM_ID=robot_id)
        self.port, self.robot_id = port, robot_id

    def save_organization(self, organization_id: str, owner_key: str):
        # Rotate the signing key to revoke issued credentials when changing teams
        robot_key = self.robot_key
        if not organization_id or (self.organization_id and self.organization_id != organization_id):
            robot_key = secrets.token_urlsafe(32)
        _update_file(
            PROMPT_FUNCTIONS_ORGANIZATION_ID=organization_id,
            PROMPT_FUNCTIONS_API_KEY=owner_key,
            ROBOT_MCP_API_KEY=robot_key,
            ROBOT_ACCESS="scoped",
        )
        self.organization_id = organization_id
        self.owner_key = owner_key
        self.robot_key = robot_key

    def save_dashboard_port(self):
        # Remember --port only after both local listeners have bound successfully
        if dotenv_values(CONFIG_FILE, interpolate=False).get("DASHBOARD_PORT") != str(self.dashboard_port):
            _update_file(DASHBOARD_PORT=self.dashboard_port)

    def save_tunnel_provider(self, provider):
        if provider != self.tunnel_provider:
            _update_file(TUNNEL_PROVIDER=provider)
            self.tunnel_provider = provider
