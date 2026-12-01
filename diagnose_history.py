"""Read-only connection diagnostics; prints schema/counts, never tokens or player IDs."""
import json
import re
import time
import argparse

from app.lcu.discovery import find_lockfile, _league_processes, _command_arg
from app.lcu.client import LcuClient
from app.lcu.sgp import SgpClient
from app.lcu.matches import extract_games
from app.ui.desktop import _normalize_matches, _extract_detail_participants
from urllib.error import HTTPError


def report(label, **values):
    print(json.dumps({"step": label, **values}, ensure_ascii=True), flush=True)


def check(label, operation):
    started = time.monotonic()
    try:
        value = operation()
        report(label, ok=True, seconds=round(time.monotonic()-started, 2),
               kind=type(value).__name__, keys=list(value)[:25] if isinstance(value, dict) else [])
        return value
    except Exception as exc:
        code = re.search(r"HTTP (\d+)", str(exc))
        report(label, ok=False, seconds=round(time.monotonic()-started, 2),
               error=type(exc).__name__, http=code.group(1) if code else None,
               summary=re.sub(r"[A-Za-z0-9_.=-]{20,}", "[redacted]", str(exc))[:800])
        return None


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--sgp", action="store_true", help="Include explicitly authorized official SGP reads")
    parser.add_argument("--application", action="store_true", help="Verify the actual application query and window")
    args = parser.parse_args()
    processes = _league_processes()
    report("process_discovery", count=len(processes), platforms=[
        _command_arg(str(p.get("CommandLine") or ""), "rso_platform_id") for p in processes])
    try:
        credentials = find_lockfile()
    except Exception as exc:
        report("credentials", ok=False, error=type(exc).__name__)
        return 1
    report("credentials", ok=True)
    client = LcuClient(credentials, timeout=5)
    summoner = check("current_summoner", client.current_summoner)
    if not isinstance(summoner, dict) or not summoner.get("puuid"):
        return 1
    puuid = summoner["puuid"]
    if args.application:
        from unittest.mock import patch
        from app.ui.desktop import LolDesktopApp
        data = check("application_history", lambda: client.full_match_history(
            puuid, page_size=3, max_pages=1, enhanced=args.sgp))
        if data is None:
            return 2
        report("application_sources", sources=[
            {key: item.get(key) for key in ("source", "httpStatus", "gameCount", "stopReason")}
            for item in data.get("games", {}).get("sourceResults", [])])
        with patch.object(LolDesktopApp, "refresh_all"):
            app = LolDesktopApp()
        try:
            app.withdraw()
            # Avoid fetching icon assets; exercise actual table and status widgets.
            app._champion_icon = lambda champion_id: None
            app._render_matches(data, puuid)
            count = len(app.match_tree.get_children())
            report("application_window", rows=count,
                   failure_visible=bool(data.get("error") and app.match_status_var.get() == data["error"]))
            return 0 if count else 2
        finally:
            for timer in app.tk.splitlist(app.tk.call("after", "info")):
                app.after_cancel(timer)
            app._icon_pool.shutdown(wait=False)
            app.destroy()
    operations = [
        ("lcu_history", lambda: client.match_history(puuid, 0, 3)),
        ("lcu_current_history", lambda: client.current_summoner_match_history(0, 3)),
        ("lcu_v2_matchlist", lambda: client.match_history_v2_matchlist(0, 3)),
        ("lcu_v1_matchlist", lambda: client.match_history_v1_matchlist(0, 3)),
    ]
    if args.sgp:
        def sgp_check(count=20, tag=None):
            sgp = SgpClient(client)
            original = sgp.opener.open
            def observed(*a, **kw):
                if tag:
                    a[0].full_url += '&tag=' + tag
                try:
                    return original(*a, **kw)
                except HTTPError as exc:
                    body = exc.read().decode('utf-8', errors='replace')
                    safe = re.sub(r"[A-Za-z0-9_.=-]{20,}", "[redacted]", body)
                    report("sgp_http", status=exc.code, server=exc.headers.get('server'),
                           body=safe[:800])
                    raise
            sgp.opener.open = observed
            return sgp.match_history(puuid, 0, count)
        operations.append(("sgp_history", sgp_check))
        operations.append(("sgp_mayhem", lambda: sgp_check(3, 'q_2400')))
        operations.append(("sgp_ranked", lambda: sgp_check(3, 'q_420')))
    usable_history = False
    detail_verified = False
    for label, operation in operations:
        data = check(label, operation)
        if data is None:
            continue
        try:
            games = extract_games(data)
            rows = _normalize_matches(data, puuid)
            usable_history = usable_history or bool(isinstance(rows, list) and rows)
            report(label + "_parsed", games=len(games), rows=len(rows) if isinstance(rows, list) else 0,
                   keys=list(games[0]) if games else [],
                   stats_found=sum(r.get("kda") is not None for r in rows) if isinstance(rows, list) else 0)
            if games:
                detail = check(label + "_detail", lambda: client.game_detail(games[0]["gameId"]))
                report(label + "_detail_parsed", participants=len(_extract_detail_participants(detail)))
                detail_verified = detail_verified or bool(_extract_detail_participants(detail))
        except Exception as exc:
            report(label + "_parse", ok=False, error=type(exc).__name__)
    report("verification", history_verified=usable_history, detail_verified=detail_verified)
    return 0 if usable_history and detail_verified else 2


if __name__ == "__main__":
    raise SystemExit(main())
