from __future__ import annotations

from pathlib import Path


def find_champion_icons_dir(lockfile_path: str | Path) -> Path | None:
    install_dir = Path(lockfile_path).expanduser().parent
    for candidate in _champion_icon_candidates(install_dir):
        if candidate.is_dir():
            return candidate
    return None


def champion_icon_path(lockfile_path: str | Path, champion_id: int | str | None) -> Path | None:
    if champion_id is None:
        return None

    icons_dir = find_champion_icons_dir(lockfile_path)
    if icons_dir is None:
        return None

    path = icons_dir / f"{champion_id}.png"
    return path if path.is_file() else None


def _champion_icon_candidates(install_dir: Path) -> list[Path]:
    relative = Path("Plugins") / "rcp-be-lol-game-data" / "global" / "default" / "v1" / "champion-icons"
    candidates = [
        install_dir / relative,
        install_dir / "LeagueClientUx" / relative,
        install_dir.parent / "League of Legends" / relative,
    ]

    plugins_dir = install_dir / "Plugins"
    if plugins_dir.is_dir():
        for plugin_dir in plugins_dir.glob("rcp-be-lol-game-data*"):
            candidates.append(plugin_dir / "global" / "default" / "v1" / "champion-icons")

    return _unique_paths(candidates)


def _unique_paths(paths: list[Path]) -> list[Path]:
    seen: set[str] = set()
    unique: list[Path] = []
    for path in paths:
        key = str(path).lower()
        if key in seen:
            continue
        seen.add(key)
        unique.append(path)
    return unique
