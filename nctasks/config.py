"""Configuration, read from environment variables only (no secrets in files in the repo)."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from zoneinfo import ZoneInfo


def _bool(value: str | None, default: bool) -> bool:
    if value is None or value == "":
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


@dataclass
class Config:
    nc_url: str
    nc_user: str
    nc_password: str
    vault_path: Path
    tasks_dir: str = "Tasks"
    poll_interval: int = 60
    debounce: float = 10.0
    default_list: str | None = None
    tz: ZoneInfo = ZoneInfo("UTC")
    state_db: Path = Path("/data/state.db")
    dry_run: bool = False
    propagate_deletes: bool = True
    verify_tls: bool = True
    log_level: str = "INFO"
    exclude_lists: tuple[str, ...] = ()
    include_deck: bool = False
    max_deletes: int = 10
    allow_mass_delete: bool = False

    @property
    def tasks_path(self) -> Path:
        return self.vault_path / self.tasks_dir

    @property
    def calendar_home(self) -> str:
        return f"{self.nc_url.rstrip('/')}/remote.php/dav/calendars/{self.nc_user}/"

    @classmethod
    def from_env(cls, env: dict[str, str] | None = None) -> "Config":
        env = dict(os.environ if env is None else env)
        missing = [k for k in ("NC_URL", "NC_USER", "NC_APP_PASSWORD", "VAULT_PATH") if not env.get(k)]
        if missing:
            raise SystemExit(f"Missing required environment variables: {', '.join(missing)}")
        return cls(
            nc_url=env["NC_URL"],
            nc_user=env["NC_USER"],
            nc_password=env["NC_APP_PASSWORD"],
            vault_path=Path(env["VAULT_PATH"]),
            tasks_dir=env.get("TASKS_DIR", "Tasks").strip("/"),
            poll_interval=int(env.get("POLL_INTERVAL", "60")),
            debounce=float(env.get("DEBOUNCE_SECONDS", "10")),
            default_list=env.get("DEFAULT_LIST") or None,
            tz=ZoneInfo(env.get("TZ") or "UTC"),
            state_db=Path(env.get("STATE_DB", "/data/state.db")),
            dry_run=_bool(env.get("DRY_RUN"), False),
            propagate_deletes=_bool(env.get("PROPAGATE_DELETES"), True),
            verify_tls=_bool(env.get("VERIFY_TLS"), True),
            log_level=env.get("LOG_LEVEL", "INFO").upper(),
            exclude_lists=tuple(x.strip() for x in env.get("EXCLUDE_LISTS", "").split(",") if x.strip()),
            include_deck=_bool(env.get("INCLUDE_DECK"), False),
            max_deletes=int(env.get("MAX_DELETES", "10")),
            allow_mass_delete=_bool(env.get("ALLOW_MASS_DELETE"), False),
        )
