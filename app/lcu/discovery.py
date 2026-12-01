from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import json
import os
import re
import subprocess
import socket


@dataclass(frozen=True)
class LcuCredentials:
    process_name: str
    pid: int
    port: int
    password: str
    protocol: str
    lockfile_path: Path


class LcuDiscoveryError(RuntimeError):
    pass


def parse_lockfile(path: Path) -> LcuCredentials:
    raw = path.read_text(encoding="utf-8", errors="replace").strip()
    parts = raw.split(":")
    if len(parts) != 5:
        raise LcuDiscoveryError(f"Invalid lockfile format: {path}")

    process_name, pid, port, password, protocol = parts
    try:
        parsed_pid = int(pid)
        parsed_port = int(port)
    except ValueError as exc:
        raise LcuDiscoveryError(f"Invalid lockfile port or pid: {path}") from exc

    return LcuCredentials(
        process_name=process_name,
        pid=parsed_pid,
        port=parsed_port,
        password=password,
        protocol=protocol,
        lockfile_path=path,
    )


def _active_lockfile(path: Path) -> LcuCredentials:
    credentials = parse_lockfile(path)
    try:
        with socket.create_connection(("127.0.0.1", credentials.port), timeout=0.5):
            pass
    except (OSError, OverflowError) as exc:
        raise LcuDiscoveryError("lockfile 对应的客户端端口已失效") from exc
    return credentials


def find_lockfile(lockfile_path: str | Path | None = None) -> LcuCredentials:
    if lockfile_path:
        path = Path(lockfile_path).expanduser()
        if path.is_dir():
            path = path / "lockfile"
        if not path.is_file():
            raise LcuDiscoveryError(f"指定的 lockfile 不存在: {path}")
        try:
            return _active_lockfile(path)
        except LcuDiscoveryError as exc:
            discovered = _discover_credentials_from_process(path)
            if discovered:
                return discovered
            raise LcuDiscoveryError(
                f"指定的 lockfile 无法读取: {path}\n"
                "如果这是国服 WeGame 客户端，请确认客户端已登录到主界面，"
                "或尝试以管理员身份运行本程序。"
            ) from exc

    candidates = _candidate_lockfiles()
    parse_errors: list[str] = []
    for path in candidates:
        if path.is_file():
            try:
                return _active_lockfile(path)
            except LcuDiscoveryError as exc:
                discovered = _discover_credentials_from_process(path)
                if discovered:
                    return discovered
                parse_errors.append(f"{path}: {exc}")

    discovered_credentials = _discover_credentials_from_process()
    if discovered_credentials:
        return discovered_credentials

    discovered_lockfile = _discover_lockfile_from_process()
    if discovered_lockfile and discovered_lockfile.is_file():
        try:
            return _active_lockfile(discovered_lockfile)
        except LcuDiscoveryError as exc:
            parse_errors.append(f"{discovered_lockfile}: {exc}")

    searched = "\n".join(str(path) for path in candidates)
    details = ("\n\n读取失败:\n" + "\n".join(parse_errors)) if parse_errors else ""
    raise LcuDiscoveryError(
        "没有找到可用的 League Client LCU 凭据。请确认英雄联盟客户端已启动并已登录。\n\n已检查:\n"
        + searched
        + details
    )


def _candidate_lockfiles() -> list[Path]:
    paths: list[Path] = []
    env_names = ("LOL_INSTALL_DIR", "LEAGUE_CLIENT_DIR", "RIOT_CLIENT_DIR")
    for env_name in env_names:
        value = os.environ.get(env_name)
        if value:
            paths.append(Path(value) / "lockfile")

    program_data = os.environ.get("ProgramData", r"C:\ProgramData")
    local_app_data = os.environ.get("LOCALAPPDATA")

    common_dirs = [
        r"C:\Riot Games\League of Legends",
        r"D:\Riot Games\League of Legends",
        r"E:\Riot Games\League of Legends",
        r"F:\Riot Games\League of Legends",
        r"H:\wegame\LOL(26)\LeagueClient",
        r"C:\Program Files\Riot Games\League of Legends",
        r"C:\Program Files (x86)\Riot Games\League of Legends",
        Path(program_data) / "Riot Games" / "League of Legends",
    ]
    if local_app_data:
        common_dirs.append(Path(local_app_data) / "Riot Games" / "League of Legends")

    for directory in common_dirs:
        paths.append(Path(directory) / "lockfile")

    for drive in ("C", "D", "E", "F", "G", "H"):
        wegame_root = Path(f"{drive}:\\wegame")
        if not wegame_root.is_dir():
            continue
        for lol_dir in wegame_root.glob("LOL*"):
            paths.append(lol_dir / "LeagueClient" / "lockfile")

    return _unique_paths(paths)


def _discover_lockfile_from_process() -> Path | None:
    commands = [
        [
            "powershell",
            "-NoProfile",
            "-Command",
            (
                "Get-CimInstance Win32_Process "
                "-Filter \"name='LeagueClientUx.exe' or name='LeagueClient.exe'\" | "
                "Select-Object -First 1 -ExpandProperty ExecutablePath"
            ),
        ],
        ["wmic", "process", "where", "name='LeagueClientUx.exe'", "get", "ExecutablePath", "/value"],
    ]

    for command in commands:
        try:
            result = subprocess.run(
                command,
                capture_output=True,
                text=True,
                timeout=3,
                check=False,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except (OSError, subprocess.SubprocessError):
            continue

        executable_path = _extract_executable_path(result.stdout)
        if executable_path:
            return executable_path.parent / "lockfile"

    return None


def _discover_credentials_from_process(lockfile_path: Path | None = None) -> LcuCredentials | None:
    for process in _league_processes():
        command_line = str(process.get("CommandLine") or "")
        port = _command_arg(command_line, "app-port")
        password = _command_arg(command_line, "remoting-auth-token")
        if not port or not password:
            continue

        try:
            parsed_port = int(port)
            parsed_pid = int(process.get("ProcessId") or _command_arg(command_line, "app-pid") or 0)
        except ValueError:
            continue

        executable_path = str(process.get("ExecutablePath") or "").strip()
        inferred_lockfile = lockfile_path
        if inferred_lockfile is None and executable_path:
            inferred_lockfile = Path(executable_path).parent / "lockfile"
        if inferred_lockfile is None:
            inferred_lockfile = Path("lockfile")

        return LcuCredentials(
            process_name=str(process.get("Name") or "LeagueClientUx.exe"),
            pid=parsed_pid,
            port=parsed_port,
            password=password,
            protocol="https",
            lockfile_path=inferred_lockfile,
        )

    return None


def _league_processes() -> list[dict[str, object]]:
    commands = [
        [
            "powershell",
            "-NoProfile",
            "-Command",
            (
                "Get-CimInstance Win32_Process "
                "-Filter \"name='LeagueClientUx.exe' or name='LeagueClient.exe'\" | "
                "Select-Object Name,ProcessId,ExecutablePath,CommandLine | "
                "ConvertTo-Json -Compress"
            ),
        ],
        [
            "wmic",
            "process",
            "where",
            "name='LeagueClientUx.exe' or name='LeagueClient.exe'",
            "get",
            "Name,ProcessId,ExecutablePath,CommandLine",
            "/format:list",
        ],
    ]

    for command in commands:
        try:
            result = subprocess.run(
                command,
                capture_output=True,
                text=True,
                timeout=3,
                check=False,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except (OSError, subprocess.SubprocessError):
            continue

        if result.returncode != 0 or not result.stdout.strip():
            continue

        if command[0] == "powershell":
            processes = _parse_powershell_process_json(result.stdout)
        else:
            processes = _parse_wmic_process_list(result.stdout)
        if processes:
            return processes

    return []


def _parse_powershell_process_json(output: str) -> list[dict[str, object]]:
    try:
        raw = json.loads(output)
    except json.JSONDecodeError:
        return []

    if isinstance(raw, dict):
        return [raw]
    if isinstance(raw, list):
        return [item for item in raw if isinstance(item, dict)]
    return []


def _parse_wmic_process_list(output: str) -> list[dict[str, object]]:
    processes: list[dict[str, object]] = []
    current: dict[str, object] = {}
    for raw_line in output.splitlines():
        line = raw_line.strip()
        if not line:
            if current:
                processes.append(current)
                current = {}
            continue
        if "=" not in line:
            continue
        key, value = line.split("=", 1)
        current[key] = value
    if current:
        processes.append(current)
    return processes


def _command_arg(command_line: str, name: str) -> str | None:
    match = re.search(rf"--{re.escape(name)}=([^\s\"]+)", command_line)
    if not match:
        return None
    return match.group(1)


def _extract_executable_path(output: str) -> Path | None:
    for raw_line in output.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if line.lower().startswith("executablepath="):
            line = line.split("=", 1)[1].strip()
        if line.lower().endswith(".exe"):
            return Path(line)
    return None


def _unique_paths(paths: list[Path]) -> list[Path]:
    seen: set[str] = set()
    unique: list[Path] = []
    for path in paths:
        key = str(path).lower()
        if key not in seen:
            seen.add(key)
            unique.append(path)
    return unique
