"""Pure-Python Stremio library + Cinemeta resolver (no Home Assistant imports)."""

from __future__ import annotations

import asyncio
import datetime
import difflib
import logging
import re
import unicodedata
from typing import Any
from urllib.parse import quote

import aiohttp

from .const import CINEMETA_BASE, STREMIO_DATASTORE_API, STREMIO_LOGIN_API

_LOGGER = logging.getLogger(__name__)

_FILLERS = {
    "the", "a", "an", "of", "in", "on", "to", "for", "with", "we", "i", "you", "my", "our",
    "that", "this", "it", "is", "was", "were", "have", "had", "yesterday", "yesterdays",
    "today", "todays", "last", "recent", "recently", "other", "another", "new", "newest",
    "latest", "previous", "next", "movie", "movies", "film", "films", "show", "shows",
    "series", "episode", "episodes", "watch", "watched", "watching", "started", "play",
    "playing", "resume", "continue", "restart", "tv", "stremio", "s",
}


class StremioAuthError(RuntimeError):
    """Raised when Stremio authentication fails."""


class StremioConnectionError(RuntimeError):
    """Raised when api.strem.io cannot be reached."""


def norm_title(s: str) -> str:
    """Lowercase words without accents or punctuation, in any alphabet."""
    plain = "".join(c for c in unicodedata.normalize("NFKD", s or "") if not unicodedata.combining(c))
    return " ".join(re.sub(r"[\W_]+", " ", plain.casefold()).split())


def _same_title_loosely(q: str, n: str) -> bool:
    """True when the asked title is part of the name in whole words, or adds only filler words to it."""
    if len(q) >= 3 and f" {q} " in f" {n} ":
        return True
    return f" {n} " in f" {q} " and set(q.split()) - set(n.split()) <= _FILLERS


def _numbers(s: str) -> list[str]:
    return re.findall(r"\d+", s)


def is_finished(state: dict[str, Any], threshold: float = 0.94) -> bool:
    """Treat as finished only if playback reached the credits (>= threshold),
    or if flaggedWatched is set with no active mid-video timeOffset.
    Stremio sets flaggedWatched=1 early (~70%) and leaves it 1 mid-episode."""
    try:
        dur = float(state.get("duration") or 0)
        off = float(state.get("timeOffset") or 0)
    except (TypeError, ValueError):
        dur, off = 0.0, 0.0
    if dur > 0 and off > 0:
        return (off / dur) >= threshold
    return bool(state.get("flaggedWatched"))


def parse_video_id(video_id: str) -> tuple[str, int, int] | None:
    parts = (video_id or "").strip().split(":")
    if len(parts) != 3:
        return None
    try:
        s_num, e_num = int(parts[1]), int(parts[2])
    except ValueError:
        return None
    if not parts[0] or s_num <= 0 or e_num <= 0:
        return None
    return (parts[0], s_num, e_num)


def _raise_for_stremio_status(status: int, auth_message: str) -> None:
    """Raise StremioAuthError for auth rejections and StremioConnectionError for server/rate-limit errors."""
    if status == 200:
        return
    if status in (401, 403):
        raise StremioAuthError(auth_message)
    raise StremioConnectionError(f"HTTP {status}")


async def login(session: aiohttp.ClientSession, email: str, password: str) -> str:
    """Exchange Stremio email + password for an authKey (password is never stored)."""
    try:
        async with session.post(
            STREMIO_LOGIN_API,
            json={"email": email.strip(), "password": password, "type": "Login", "facebook": False},
            timeout=aiohttp.ClientTimeout(total=10),
        ) as r:
            _raise_for_stremio_status(r.status, f"HTTP {r.status}")
            data = await r.json(content_type=None)
    except (aiohttp.ClientError, asyncio.TimeoutError, ValueError) as err:
        raise StremioConnectionError(str(err)) from err
    if not isinstance(data, dict):
        raise StremioConnectionError("Unexpected response from Stremio")
    if data.get("error"):
        raise StremioAuthError("Stremio login failed")
    res = data.get("result")
    auth_key = str((res or {}).get("authKey") or "").strip() if isinstance(res, dict) else ""
    if not auth_key:
        raise StremioAuthError("Stremio login returned no authKey")
    return auth_key


async def fetch_library(session: aiohttp.ClientSession, auth_key: str) -> list[dict[str, Any]]:
    try:
        async with session.post(
            STREMIO_DATASTORE_API,
            json={"authKey": auth_key, "collection": "libraryItem", "ids": [], "all": True},
            timeout=aiohttp.ClientTimeout(total=10),
        ) as r:
            _raise_for_stremio_status(r.status, "Stremio auth failed")
            data = await r.json(content_type=None)
    except (aiohttp.ClientError, asyncio.TimeoutError, ValueError) as err:
        raise StremioConnectionError(str(err)) from err
    if not isinstance(data, dict):
        raise StremioConnectionError("Unexpected response from Stremio")
    if data.get("error"):
        raise StremioAuthError("Stremio auth failed")
    res = data.get("result")
    if not isinstance(res, list):
        raise StremioAuthError("Stremio auth failed")
    # Keep removed:true / temp:true entries — watched history lives there.
    return [
        it for it in res
        if isinstance(it, dict) and it.get("type") in ("series", "movie") and it.get("_id") and it.get("name")
    ]


def dedupe_library_by_id(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    best: dict[str, dict[str, Any]] = {}
    for it in items or []:
        iid = str(it.get("_id") or "")
        if not iid:
            continue
        lw = str((it.get("state") or {}).get("lastWatched") or "")
        prev = best.get(iid)
        if prev is None or lw > str((prev.get("state") or {}).get("lastWatched") or ""):
            best[iid] = it
    return list(best.values())


def summarize_recent(items: list[dict[str, Any]], limit: int = 8) -> list[dict[str, Any]]:
    """Structured top-N recent watched items for sensor attributes / dashboards."""
    recent = [it for it in dedupe_library_by_id(items) if (it.get("state") or {}).get("lastWatched")]
    recent.sort(key=lambda it: str((it.get("state") or {}).get("lastWatched") or ""), reverse=True)
    out: list[dict[str, Any]] = []
    for it in recent[:limit]:
        st = it.get("state") or {}
        name = str(it.get("name") or "").strip()
        if not name:
            continue
        mtype = str(it.get("type") or "")
        try:
            dur = float(st.get("duration") or 0)
            off = float(st.get("timeOffset") or 0)
        except (TypeError, ValueError):
            dur, off = 0.0, 0.0
        finished = is_finished(st, 0.94)
        pct = 100 if finished else (min(100, int(round(off / dur * 100))) if (dur > 0 and off > 0) else 0)
        imdb_id = str(it.get("_id") or "")
        poster = str(it.get("poster") or "").strip()
        if not poster and imdb_id.startswith("tt"):
            poster = f"https://images.metahub.space/poster/medium/{imdb_id}/img"
        entry: dict[str, Any] = {
            "imdb_id": imdb_id,
            "name": name,
            "type": mtype,
            "progress_pct": pct,
            "finished": finished,
            "last_watched": str(st.get("lastWatched") or ""),
            "poster": poster,
        }
        if mtype == "series":
            parsed = parse_video_id(str(st.get("video_id") or ""))
            if parsed:
                entry["season"] = parsed[1]
                entry["episode"] = parsed[2]
        out.append(entry)
    return out


def format_recent(
    items: list[dict[str, Any]],
    limit: int = 8,
    tz: datetime.tzinfo | None = None,
    now: datetime.datetime | None = None,
) -> str:
    recent = [it for it in (items or []) if isinstance(it, dict) and (it.get("state") or {}).get("lastWatched")]
    recent.sort(key=lambda it: str((it.get("state") or {}).get("lastWatched") or ""), reverse=True)
    if not recent:
        return ""
    tzinfo = tz or datetime.timezone.utc
    now_local = (
        now.astimezone(tzinfo) if (now and now.tzinfo)
        else (now.replace(tzinfo=tzinfo) if now else datetime.datetime.now(tzinfo))
    )
    today = now_local.date()
    parts = []
    for it in recent[:limit]:
        st = it.get("state") or {}
        name = str(it.get("name") or "").strip()
        if not name:
            continue
        mtype = str(it.get("type") or "")
        try:
            dur = float(st.get("duration") or 0)
            off = float(st.get("timeOffset") or 0)
        except (TypeError, ValueError):
            dur, off = 0.0, 0.0
        if dur > 0 and off > 0:
            prog = "done" if is_finished(st, 0.94) else f"{min(100, int(round(off / dur * 100)))}%"
        elif st.get("flaggedWatched"):
            prog = "done"
        else:
            prog = "0%"
        dlabel = ""
        lw = str(st.get("lastWatched") or "")
        if lw:
            try:
                dt = datetime.datetime.fromisoformat(lw.replace("Z", "+00:00"))
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=datetime.timezone.utc)
                d = dt.astimezone(tzinfo).date()
                if d == today:
                    dlabel = "today"
                elif d == today - datetime.timedelta(days=1):
                    dlabel = "yesterday"
                else:
                    dlabel = f"{d.strftime('%b')} {d.day}"
            except ValueError:
                pass
        meta_bits = []
        if mtype == "series":
            parsed = parse_video_id(str(st.get("video_id") or ""))
            meta_bits.append("series")
            if parsed:
                meta_bits.append(f"S{parsed[1]:02d}E{parsed[2]:02d}")
        else:
            meta_bits.append("movie")
        meta_bits.append(prog)
        if dlabel:
            meta_bits.append(dlabel)
        parts.append(f"{name} ({', '.join(meta_bits)})")
    return ("Stremio recent: " + "; ".join(parts)) if parts else ""


def extract_year(obj: dict[str, Any]) -> int | None:
    if not isinstance(obj, dict):
        return None
    for key in ("year", "releaseInfo"):
        raw = str(obj.get(key) or "")
        m = re.search(r"\b(19\d{2}|20\d{2})\b", raw)
        if m:
            return int(m.group(1))
    return None


def _format_candidate_label(name: str, mtype: str, year: int | None) -> str:
    bits = []
    if mtype in ("series", "movie"):
        bits.append(mtype)
    if year:
        bits.append(str(year))
    return f"{name} ({', '.join(bits)})" if bits else name


def detail_url(mtype: str, imdb: str, video_id: str | None = None, auto_play: bool = True) -> str:
    suffix = "?autoPlay=true" if auto_play else ""
    if mtype == "movie":
        return f"stremio:///detail/movie/{imdb}/{imdb}{suffix}"
    if video_id:
        return f"stremio:///detail/series/{imdb}/{video_id}{suffix}"
    return f"stremio:///detail/series/{imdb}/"


def match_library_candidates(items: list[dict[str, Any]], title: str, media_type: str = "") -> list[dict[str, Any]]:
    q = norm_title(title)
    if not q:
        return []
    deduped = dedupe_library_by_id(items)
    q_nothe = q[4:] if q.startswith("the ") else q
    q_words = {w for w in q.split() if (len(w) >= 3 or w.isdigit()) and w not in _FILLERS}
    pools = []
    if media_type in ("series", "movie"):
        filtered = [it for it in deduped if it.get("type") == media_type]
        if filtered:
            pools.append(filtered)
    pools.append(deduped)

    def _lw(it: dict[str, Any]) -> str:
        return str((it.get("state") or {}).get("lastWatched") or "")

    for pool in pools:
        exact = []
        substr = []
        fuzzy = []
        keyword = []
        for it in pool:
            n = norm_title(it.get("name", ""))
            if not n:
                continue
            n_nothe = n[4:] if n.startswith("the ") else n
            if n == q or n_nothe == q_nothe:
                exact.append(it)
            elif _same_title_loosely(q, n):
                substr.append(it)
            else:
                ratio = max(
                    difflib.SequenceMatcher(None, q, n).ratio(),
                    difflib.SequenceMatcher(None, q_nothe, n_nothe).ratio(),
                )
                if ratio >= 0.78 and _numbers(q) == _numbers(n):  # "Toy Story 3" is not "Toy Story 4"
                    fuzzy.append((ratio, _lw(it), it))
                elif q_words:
                    n_words = set(n.split())
                    if q_words <= n_words:  # a word that is missing here usually means another title
                        keyword.append((_lw(it), it))
        if exact:
            exact.sort(key=_lw, reverse=True)
            return exact
        if substr:
            substr.sort(key=_lw, reverse=True)
            return [substr[0]]
        if fuzzy:
            fuzzy.sort(key=lambda x: (x[0], x[1]), reverse=True)
            return [fuzzy[0][2]]
        if keyword:
            keyword.sort(key=lambda x: x[0], reverse=True)
            return [keyword[0][1]]
    return []


async def cinemeta_meta(session: aiohttp.ClientSession, media_type: str, imdb_id: str) -> dict[str, Any] | None:
    if media_type not in ("series", "movie") or not imdb_id:
        return None
    try:
        async with session.get(
            f"{CINEMETA_BASE}/meta/{media_type}/{quote(imdb_id, safe='')}.json",
            timeout=aiohttp.ClientTimeout(total=10),
        ) as r:
            if r.status != 200:
                return None
            data = await r.json(content_type=None)
        return data.get("meta") if isinstance(data, dict) else None
    except Exception as err:
        _LOGGER.warning("Cinemeta meta failed for %s/%s: %r", media_type, imdb_id, err)
        return None


def aired_episodes(meta: dict[str, Any] | None, now: datetime.datetime | None = None) -> list[tuple[int, int]]:
    cutoff = (now or datetime.datetime.now(datetime.timezone.utc)) + datetime.timedelta(days=1)
    if cutoff.tzinfo is None:
        cutoff = cutoff.replace(tzinfo=datetime.timezone.utc)
    seen: set[tuple[int, int]] = set()
    for v in (meta or {}).get("videos") or []:
        if not isinstance(v, dict):
            continue
        try:
            s_num = int(v.get("season") or 0)
            e_num = int(v.get("episode") or 0)
        except (TypeError, ValueError):
            continue
        if s_num <= 0 or e_num <= 0:
            continue
        rel = v.get("released")
        if isinstance(rel, str) and rel.strip():
            try:
                rel_dt = datetime.datetime.fromisoformat(rel.strip().replace("Z", "+00:00"))
                if rel_dt.tzinfo is None:
                    rel_dt = rel_dt.replace(tzinfo=datetime.timezone.utc)
                if rel_dt > cutoff:
                    continue
            except ValueError:
                pass
        seen.add((s_num, e_num))
    return sorted(seen)


def next_episode_from_meta(
    meta: dict[str, Any] | None,
    season: int,
    episode: int,
    now: datetime.datetime | None = None,
) -> tuple[int, int] | None:
    cur = (int(season), int(episode))
    for ep in aired_episodes(meta, now=now):
        if ep > cur:
            return ep
    return None


def shift_episode_from_meta(
    meta: dict[str, Any] | None,
    season: int,
    episode: int,
    offset: int,
    now: datetime.datetime | None = None,
) -> tuple[int, int] | None:
    eps = aired_episodes(meta, now=now)
    if not eps:
        return None
    cur = (int(season), int(episode))
    if cur in eps:
        target = eps.index(cur) + offset
    elif offset > 0:
        idx = next((i for i, ep in enumerate(eps) if ep > cur), None)
        if idx is None:
            return None
        target = idx + offset - 1
    elif offset < 0:
        idx = next((i for i in range(len(eps) - 1, -1, -1) if eps[i] < cur), None)
        if idx is None:
            return None
        target = idx + offset + 1
    else:
        return cur
    return eps[target] if 0 <= target < len(eps) else None


async def cinemeta_search_candidates(
    session: aiohttp.ClientSession,
    title: str,
    media_type: str = "",
    prefer_series: bool = False,
) -> list[dict[str, Any]]:
    q = norm_title(title)
    if not q:
        return []
    q_nothe = q[4:] if q.startswith("the ") else q
    types = [media_type] if media_type in ("series", "movie") else ["series", "movie"]
    encoded = quote(title.strip())

    async def _fetch(t: str) -> list[dict[str, Any]]:
        try:
            async with session.get(
                f"{CINEMETA_BASE}/catalog/{t}/top/search={encoded}.json",
                timeout=aiohttp.ClientTimeout(total=10),
            ) as r:
                if r.status != 200:
                    return []
                data = await r.json(content_type=None)
            metas = data.get("metas") if isinstance(data, dict) else None
            return [
                {**m, "type": m.get("type") or t}
                for m in (metas or [])
                if isinstance(m, dict) and m.get("id") and m.get("name")
            ]
        except Exception as err:
            _LOGGER.warning("Cinemeta search failed for %s/%s: %r", t, title, err)
            return []

    batches = await asyncio.gather(*(_fetch(t) for t in types))
    seen_ids: set[str] = set()
    candidates = []
    for b in batches:
        for m in b:
            mid = str(m.get("id") or "")
            if mid and mid not in seen_ids:
                seen_ids.add(mid)
                candidates.append(m)
    if not candidates:
        return []

    exact = []
    best = None
    best_score = 0.0
    for idx, m in enumerate(candidates):
        n = norm_title(m.get("name", ""))
        n_nothe = n[4:] if n.startswith("the ") else n
        type_bonus = 0.01 if (prefer_series and m.get("type") == "series") else 0.0
        if n == q or n_nothe == q_nothe:
            exact.append((1 if (prefer_series and m.get("type") == "series") else 0, -idx, m))
            continue
        ratio = max(
            difflib.SequenceMatcher(None, q, n).ratio(),
            difflib.SequenceMatcher(None, q_nothe, n_nothe).ratio(),
        )
        score = ratio + type_bonus
        if ratio >= 0.55 and score > best_score:
            best_score = score
            best = m
    if exact:
        exact.sort(key=lambda x: (x[0], x[1]), reverse=True)
        return [x[2] for x in exact]
    return [best] if best else []


async def enrich_years(session: aiohttp.ClientSession, cands: list[dict[str, Any]]) -> dict[str, int | None]:
    out: dict[str, int | None] = {}
    missing = []
    for c in cands:
        cid = str(c.get("_id") or c.get("id") or "")
        y = extract_year(c)
        out[cid] = y
        if y is None and cid and c.get("type") in ("series", "movie"):
            missing.append((cid, c["type"]))
    if missing:
        metas = await asyncio.gather(*(cinemeta_meta(session, mt, cid) for cid, mt in missing))
        for (cid, _), meta in zip(missing, metas):
            if meta:
                out[cid] = extract_year(meta)
    return out


async def resolve_target(
    session: aiohttp.ClientSession,
    args: dict[str, Any],
    auth_key: str,
    tz: datetime.tzinfo | None = None,
) -> tuple[str | None, str, list[dict[str, Any]] | None]:
    """Resolve play args to (deep_link_or_None, human_description, fresh_library_or_None)."""
    title = str(args.get("title") or "").strip()
    media_type = str(args.get("media_type") or "").strip().lower()
    if media_type not in ("series", "movie"):
        media_type = ""

    raw_season = args.get("season")
    try:
        season = int(raw_season) if raw_season not in (None, "", 0) else None
        if season is not None and season <= 0:
            season = None
    except (TypeError, ValueError):
        season = None

    raw_episode = args.get("episode")
    try:
        episode = int(raw_episode) if raw_episode not in (None, "", 0) else None
        if episode is not None and episode <= 0:
            episode = None
    except (TypeError, ValueError):
        episode = None

    raw_offset = args.get("episode_offset")
    try:
        episode_offset = int(raw_offset) if raw_offset not in (None, "", 0) else 0
        if not (-20 <= episode_offset <= 20):
            episode_offset = 0
    except (TypeError, ValueError):
        episode_offset = 0

    raw_year = args.get("year")
    try:
        year = int(raw_year) if raw_year not in (None, "", 0) else None
        if year is not None and not (1900 <= year <= 2100):
            year = None
    except (TypeError, ValueError):
        year = None

    auto_play = args.get("auto_play") is not False
    mode = str(args.get("mode") or "resume").strip().lower()
    if mode not in ("resume", "latest", "first_episode", "info"):
        mode = "resume"

    items: list[dict[str, Any]] = []
    fresh_items: list[dict[str, Any]] | None = None
    library_err: str | None = None
    if auth_key:
        try:
            items = await fetch_library(session, auth_key)
            fresh_items = items
        except StremioAuthError as err:
            library_err = "failed: could not read your Stremio library (auth key may have expired)"
            _LOGGER.warning("Stremio library fetch failed: %s", type(err).__name__)
        except Exception as err:
            library_err = "failed: could not reach Stremio to read your library"
            _LOGGER.warning("Stremio library fetch failed: %s", type(err).__name__)

    def _finish(url: str, desc: str) -> tuple[str, str, list[dict[str, Any]] | None]:
        if not auto_play and "/detail/" in url and not url.endswith("/"):
            desc = f"{desc} (stream list)"
        return (url, desc, fresh_items)

    def _fail(msg: str) -> tuple[None, str, list[dict[str, Any]] | None]:
        return (None, msg, fresh_items)

    if mode == "info":
        if not auth_key:
            return _fail("Stremio auth key is not configured yet.")
        if library_err:
            return _fail(library_err)
        if not title:
            recent = [it for it in dedupe_library_by_id(items) if (it.get("state") or {}).get("lastWatched")]
            recent.sort(key=lambda it: str((it.get("state") or {}).get("lastWatched") or ""), reverse=True)
            pool = [it for it in recent if it.get("type") == media_type] if media_type else recent
            return _fail(format_recent(pool, limit=8, tz=tz) or "No recent items in your Stremio history.")
        cands = match_library_candidates(items, title, media_type)
        if not cands:
            return _fail(f"'{title}' is not in your Stremio watch history.")
        top = cands[:3]
        ymap: dict[str, int | None] = {}
        if len(top) > 1 or year is not None:
            ymap = await enrich_years(session, top)
            if year is not None:
                filtered = [c for c in top if ymap.get(str(c["_id"])) == year]
                if filtered:
                    top = filtered
                else:
                    return _fail(f"'{title}' ({year}) is not in your Stremio watch history.")
        parts = []
        for c in top:
            line = format_recent([c], limit=1, tz=tz).removeprefix("Stremio recent: ").strip()
            cy = ymap.get(str(c["_id"]))
            if cy and line:
                line = f"{line} [{cy}]"
            if line:
                parts.append(line)
        return _fail("; ".join(parts) if parts else f"'{title}' has no watch progress yet.")

    if not title:
        if not auth_key:
            return _fail("Stremio auth key is not configured yet, so I cannot check continue watching. Please name a show or movie.")
        if library_err:
            return _fail(library_err)
        recent = [it for it in dedupe_library_by_id(items) if (it.get("state") or {}).get("lastWatched")]
        recent.sort(key=lambda it: str((it.get("state") or {}).get("lastWatched") or ""), reverse=True)
        if episode_offset != 0:
            for it in recent:
                if it.get("type") != "series":
                    continue
                st = it.get("state") or {}
                parsed = parse_video_id(str(st.get("video_id") or ""))
                if not parsed:
                    continue
                imdb = str(it["_id"])
                name = str(it["name"])
                _, sv, ev = parsed
                meta = await cinemeta_meta(session, "series", imdb)
                shifted = shift_episode_from_meta(meta, sv, ev, episode_offset) if meta else None
                if shifted:
                    ns, ne = shifted
                    return _finish(
                        detail_url("series", imdb, f"{imdb}:{ns}:{ne}", auto_play),
                        f"{name} season {ns} episode {ne}",
                    )
                if episode_offset < 0:
                    return _fail(f"Already on the first episode of {name} (season {sv} episode {ev}).")
                return (
                    f"stremio:///detail/series/{imdb}/",
                    f"{name} (no newer episode after season {sv} episode {ev})",
                    fresh_items,
                )
            return _fail("No recently watched series found in your Stremio history.")
        pool = [it for it in recent if it.get("type") == media_type] if media_type else recent
        if mode in ("latest", "first_episode") and pool:
            top = pool[0]
            imdb = str(top["_id"])
            name = str(top["name"])
            if top.get("type") == "movie":
                return _finish(detail_url("movie", imdb, auto_play=auto_play), name)
            meta = await cinemeta_meta(session, "series", imdb)
            eps = aired_episodes(meta) if meta else []
            if mode == "latest":
                if eps:
                    ls, le = eps[-1]
                    return _finish(
                        detail_url("series", imdb, f"{imdb}:{ls}:{le}", auto_play),
                        f"{name} season {ls} episode {le}",
                    )
                return (f"stremio:///detail/series/{imdb}/", f"{name} show page", fresh_items)
            fs, fe = eps[0] if eps else (1, 1)
            return _finish(
                detail_url("series", imdb, f"{imdb}:{fs}:{fe}", auto_play),
                f"{name} from season {fs} episode {fe}",
            )
        for it in pool[:8]:
            st = it.get("state") or {}
            imdb = str(it["_id"])
            name = str(it["name"])
            if it.get("type") == "movie":
                if is_finished(st, 0.94):
                    continue
                return _finish(detail_url("movie", imdb, auto_play=auto_play), name)
            parsed = parse_video_id(str(st.get("video_id") or ""))
            if not parsed:
                continue
            _, sv, ev = parsed
            if not is_finished(st, 0.94):
                return _finish(
                    detail_url("series", imdb, f"{imdb}:{sv}:{ev}", auto_play),
                    f"{name} season {sv} episode {ev}",
                )
            meta = await cinemeta_meta(session, "series", imdb)
            nxt = next_episode_from_meta(meta, sv, ev) if meta else None
            if nxt:
                ns, ne = nxt
                return _finish(
                    detail_url("series", imdb, f"{imdb}:{ns}:{ne}", auto_play),
                    f"{name} season {ns} episode {ne}",
                )
        return _fail(
            f"No unfinished {media_type} found in your Stremio history." if media_type
            else "No unfinished show or movie found in your Stremio history."
        )

    lib_cands = match_library_candidates(items, title, media_type) if items else []
    matched = None
    if len(lib_cands) == 1:
        if year is not None:
            ymap = await enrich_years(session, lib_cands)
            cy = ymap.get(str(lib_cands[0]["_id"]))
            if cy is None or cy == year:
                matched = lib_cands[0]
        else:
            matched = lib_cands[0]
    elif len(lib_cands) > 1:
        top = lib_cands[:3]
        ymap = await enrich_years(session, top)
        if year is not None:
            yhits = [c for c in top if ymap.get(str(c["_id"])) == year]
            if len(yhits) == 1:
                matched = yhits[0]
            elif len(yhits) > 1:
                opts = [_format_candidate_label(str(c["name"]), str(c["type"]), ymap.get(str(c["_id"]))) for c in yhits]
                return _fail(f"Multiple matches found — ask the user which one before playing: {', '.join(opts)}. Call again with year or media_type.")
        else:
            opts = [_format_candidate_label(str(c["name"]), str(c["type"]), ymap.get(str(c["_id"]))) for c in top]
            return _fail(f"Multiple matches found — ask the user which one before playing: {', '.join(opts)}. Call again with year or media_type.")

    if matched:
        st = matched.get("state") or {}
        imdb = str(matched["_id"])
        name = str(matched["name"])
        if matched.get("type") == "movie":
            return _finish(detail_url("movie", imdb, auto_play=auto_play), name)
        parsed = parse_video_id(str(st.get("video_id") or ""))
        if season and episode:
            return _finish(
                detail_url("series", imdb, f"{imdb}:{season}:{episode}", auto_play),
                f"{name} season {season} episode {episode}",
            )
        if season:
            return _finish(
                detail_url("series", imdb, f"{imdb}:{season}:1", auto_play),
                f"{name} season {season} episode 1",
            )
        if episode:
            s_num = parsed[1] if parsed else 1
            return _finish(
                detail_url("series", imdb, f"{imdb}:{s_num}:{episode}", auto_play),
                f"{name} season {s_num} episode {episode}",
            )
        if mode == "latest":
            meta = await cinemeta_meta(session, "series", imdb)
            eps = aired_episodes(meta) if meta else []
            if eps:
                ls, le = eps[-1]
                return _finish(
                    detail_url("series", imdb, f"{imdb}:{ls}:{le}", auto_play),
                    f"{name} season {ls} episode {le}",
                )
            return (f"stremio:///detail/series/{imdb}/", f"{name} show page", fresh_items)
        if mode == "first_episode":
            meta = await cinemeta_meta(session, "series", imdb)
            eps = aired_episodes(meta) if meta else []
            fs, fe = eps[0] if eps else (1, 1)
            return _finish(
                detail_url("series", imdb, f"{imdb}:{fs}:{fe}", auto_play),
                f"{name} from season {fs} episode {fe}",
            )
        if parsed:
            _, sv, ev = parsed
            if episode_offset != 0:
                meta = await cinemeta_meta(session, "series", imdb)
                shifted = shift_episode_from_meta(meta, sv, ev, episode_offset) if meta else None
                if shifted:
                    ns, ne = shifted
                    return _finish(
                        detail_url("series", imdb, f"{imdb}:{ns}:{ne}", auto_play),
                        f"{name} season {ns} episode {ne}",
                    )
                if episode_offset < 0:
                    return _fail(f"Already on the first episode of {name} (season {sv} episode {ev}).")
                return (
                    f"stremio:///detail/series/{imdb}/",
                    f"{name} (no newer episode after season {sv} episode {ev})",
                    fresh_items,
                )
            if not is_finished(st, 0.94):
                return _finish(
                    detail_url("series", imdb, f"{imdb}:{sv}:{ev}", auto_play),
                    f"{name} season {sv} episode {ev}",
                )
            meta = await cinemeta_meta(session, "series", imdb)
            nxt = next_episode_from_meta(meta, sv, ev) if meta else None
            if nxt:
                ns, ne = nxt
                return _finish(
                    detail_url("series", imdb, f"{imdb}:{ns}:{ne}", auto_play),
                    f"{name} season {ns} episode {ne}",
                )
            return (
                f"stremio:///detail/series/{imdb}/",
                f"{name} (already finished the latest episode, season {sv} episode {ev})",
                fresh_items,
            )
        meta = await cinemeta_meta(session, "series", imdb)
        eps = aired_episodes(meta) if meta else []
        if eps:
            fs, fe = eps[0]
            return _finish(
                detail_url("series", imdb, f"{imdb}:{fs}:{fe}", auto_play),
                f"{name} season {fs} episode {fe}",
            )
        return (f"stremio:///detail/series/{imdb}/", f"{name} show page", fresh_items)

    hits = await cinemeta_search_candidates(session, title, media_type, prefer_series=bool(season or episode))
    if not hits:
        return _fail(f"Could not find '{title}' on Stremio.")
    if year is not None:
        yhits = [h for h in hits if extract_year(h) == year]
        if not yhits:
            return _fail(f"Could not find '{title}' ({year}) on Stremio.")
        hits = yhits
    if len(hits) > 1:
        top = hits[:3]
        opts = [_format_candidate_label(str(h["name"]), str(h.get("type") or ""), extract_year(h)) for h in top]
        return _fail(f"Multiple matches found — ask the user which one before playing: {', '.join(opts)}. Call again with year or media_type.")
    hit = hits[0]
    imdb = str(hit["id"])
    name = str(hit["name"])
    if hit.get("type") == "movie":
        return _finish(detail_url("movie", imdb, auto_play=auto_play), name)
    if season or episode:
        s_num = season or 1
        e_num = episode or 1
        return _finish(
            detail_url("series", imdb, f"{imdb}:{s_num}:{e_num}", auto_play),
            f"{name} season {s_num} episode {e_num}",
        )
    if mode == "latest":
        meta = await cinemeta_meta(session, "series", imdb)
        eps = aired_episodes(meta) if meta else []
        if eps:
            ls, le = eps[-1]
            return _finish(
                detail_url("series", imdb, f"{imdb}:{ls}:{le}", auto_play),
                f"{name} season {ls} episode {le}",
            )
        return (f"stremio:///detail/series/{imdb}/", f"{name} show page", fresh_items)
    if mode == "first_episode" or (auth_key and not library_err):
        meta = await cinemeta_meta(session, "series", imdb)
        eps = aired_episodes(meta) if meta else []
        fs, fe = eps[0] if eps else (1, 1)
        label = f"{name} from season {fs} episode {fe}" if mode == "first_episode" else f"{name} season {fs} episode {fe}"
        return _finish(detail_url("series", imdb, f"{imdb}:{fs}:{fe}", auto_play), label)
    return (
        f"stremio:///detail/series/{imdb}/",
        f"{name} show page (Stremio account not linked, so pick your episode on screen)",
        fresh_items,
    )
