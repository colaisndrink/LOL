"""Rank summaries from fields actually returned by the client.

The seasons map is metadata, not a history of all past seasons. Reward wins
are deliberately not treated as previous-season match wins.
"""
QUEUES = ("RANKED_SOLO_5x5", "RANKED_FLEX_SR", "RANKED_TFT")
TIERS = ("IRON", "BRONZE", "SILVER", "GOLD", "PLATINUM", "EMERALD",
         "DIAMOND", "MASTER", "GRANDMASTER", "CHALLENGER")


def rank_value(tier, division=None):
    tier = str(tier or "").upper()
    if tier not in TIERS:
        return None
    # Apex tiers do not have divisions.
    return {"tier": tier, "division": division if TIERS.index(tier) < 7 else None}


def rank_key(rank):
    return (TIERS.index(rank["tier"]), {"IV": 1, "III": 2, "II": 3, "I": 4}.get(rank.get("division"), 0))


def highest(*ranks):
    valid = [rank for rank in ranks if rank]
    return max(valid, key=rank_key) if valid else None


def count(value):
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else None


def record(wins, losses):
    wins, losses = count(wins), count(losses)
    total = wins + losses if wins is not None and losses is not None else 0
    return (str(wins) if wins is not None else "未提供",
            str(losses) if losses is not None else "未提供",
            f"{wins / total:.1%}" if total else "—")


def rank_summaries(data):
    entries = {}
    if isinstance(data, dict) and not data.get("error"):
        for key in ("queues", "rankedQueues", "entries"):
            for entry in data.get(key, []) if isinstance(data.get(key), list) else []:
                if isinstance(entry, dict):
                    entries[entry.get("queueType") or entry.get("queue")] = entry
        if isinstance(data.get("queueMap"), dict):
            entries.update({key: value for key, value in data["queueMap"].items() if isinstance(value, dict)})
    result = []
    for queue in QUEUES:
        entry = entries.get(queue, {})
        current = rank_value(entry.get("tier"), entry.get("division"))
        peak = highest(current, rank_value(entry.get("highestTier"), entry.get("highestDivision")))
        previous_end = rank_value(entry.get("previousSeasonEndTier"), entry.get("previousSeasonEndDivision"))
        previous_peak = highest(previous_end, rank_value(entry.get("previousSeasonHighestTier"),
                                                         entry.get("previousSeasonHighestDivision")))
        rows = [dict(season="本赛季", rank=current, peak=peak,
                     wins=count(entry.get("wins")), losses=count(entry.get("losses")),
                     note="进行中；段位为当前段位" if entry else "未读取到该队列数据"),
                dict(season="上赛季", rank=previous_end, peak=previous_peak, wins=None, losses=None,
                     note="段位为结算段位；接口未提供胜负场数"),
                dict(season="更早赛季", rank=None, peak=None, wins=None, losses=None,
                     note="当前接口未提供记录，无法确认完整历史最高")]
        result.append(dict(queue=queue, peak=highest(peak, previous_peak), rows=rows,
                           wins=count(entry.get("wins")), losses=count(entry.get("losses"))))
    return result
