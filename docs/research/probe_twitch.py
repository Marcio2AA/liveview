#!/usr/bin/env python3
"""Live probes for Twitch public web GQL, playback, and anonymous IRC chat.

Run with:
    /home/marcio/Opencode/LiveView/.venv/bin/python docs/research/probe_twitch.py

No credentials are used. Signed HLS URLs, tokens, chat messages and usernames
are never printed (only redacted/structural information).

Requires: requests, websockets; optional: mpv, ffmpeg/ffprobe for playback test.
"""
from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import random
import re
import shutil
import subprocess
import time
import urllib.parse

import requests

# Current web client id used by Twitch web bundles / yt-dlp 2026.12.12.
# It does NOT trigger "IntegrityCheckFailed" on searchFor/followUser.
CLIENT_ID = "ue6666qo983tsx6so1t0vnawi233wa"
# Classic public web client id (works for most public reads, but searchFor and
# followUser return IntegrityCheckFailed with it as of 2026-12-20).
LEGACY_CLIENT_ID = "kimne78kx3ncx6brgo4mv6wki5h1ko"
GQL_URL = "https://gql.twitch.tv/gql"
UA = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/140.0.0.0 Safari/537.36"
)


def headers(client_id: str = CLIENT_ID, token: str | None = None) -> dict:
    h = {
        "Client-ID": client_id,
        "Content-Type": "application/json",
        "User-Agent": UA,
        "Origin": "https://www.twitch.tv",
        "Referer": "https://www.twitch.tv/",
    }
    if token:
        # Twitch web GQL uses "OAuth <auth-token>", NOT "Bearer".
        h["Authorization"] = f"OAuth {token}"
    return h


def gql(query: str, variables: dict | None = None, *, client_id: str = CLIENT_ID,
        token: str | None = None) -> tuple[int, dict]:
    r = requests.post(
        GQL_URL,
        headers=headers(client_id, token),
        json={"query": query, "variables": variables or {}},
        timeout=25,
    )
    try:
        return r.status_code, r.json()
    except Exception:
        return r.status_code, {"raw": r.text[:300]}


def gql_persisted(operation: str, variables: dict, sha256: str, *,
                  query: str | None = None, client_id: str = CLIENT_ID) -> tuple[int, dict]:
    body: dict = {
        "operationName": operation,
        "variables": variables,
        "extensions": {"persistedQuery": {"version": 1, "sha256Hash": sha256}},
    }
    if query is not None:
        body["query"] = query
    r = requests.post(GQL_URL, headers=headers(client_id), json=body, timeout=25)
    try:
        return r.status_code, r.json()
    except Exception:
        return r.status_code, {"raw": r.text[:300]}


def short_errors(j: dict) -> str:
    if "errors" in j:
        return "; ".join(
            f"{e.get('message')} [{e.get('extensions', {}).get('code', '')}]"
            for e in j["errors"][:3]
        )
    return "ok"


# ---------------------------------------------------------------------------
# GQL snippets (verified live 2026-12-20)
# ---------------------------------------------------------------------------

Q_TOP_STREAMS = """
query TopStreams($first: Int, $cursor: Cursor) {
  streams(first: $first, after: $cursor) {
    edges {
      cursor
      node {
        id
        title
        viewersCount
        previewImageURL(width: 640, height: 360)
        createdAt
        type
        broadcaster { id login displayName profileImageURL(width: 70) }
        game { id name displayName slug boxArtURL(width: 285, height: 380) }
        freeformTags { name }
      }
    }
    pageInfo { hasNextPage }
  }
}
"""

Q_GAME_STREAMS = """
query GameStreams($slug: String!, $first: Int) {
  game(slug: $slug) {
    id
    name
    displayName
    slug
    boxArtURL(width: 285, height: 380)
    streams(first: $first) {
      edges {
        cursor
        node {
          id
          title
          viewersCount
          previewImageURL(width: 640, height: 360)
          createdAt
          type
          broadcaster { id login displayName profileImageURL(width: 70) }
          game { id name displayName slug }
          freeformTags { name }
        }
      }
      pageInfo { hasNextPage }
    }
  }
}
"""

Q_SEARCH = """
query Search($q: String!) {
  searchFor(userQuery: $q, platform: "web") {
    channels {
      edges {
        item {
          __typename
          ... on User {
            id login displayName description profileImageURL(width: 70)
            followers { totalCount }
            stream { id viewersCount game { name displayName } }
          }
        }
      }
    }
    games {
      edges {
        item {
          __typename
          ... on Game { id name displayName slug boxArtURL(width: 285, height: 380) }
        }
      }
    }
    videos {
      edges {
        item {
          __typename
          ... on Video { id title lengthSeconds viewCount owner { login displayName } game { name } }
        }
      }
    }
    relatedLiveChannels {
      edges {
        item { __typename ... on User { id login displayName } }
      }
    }
  }
}
"""

Q_SUGGESTIONS = """
query SearchSuggestions($q: String!) {
  searchSuggestions(queryFragment: $q) {
    edges {
      node {
        content {
          __typename
          ... on SearchSuggestionChannel { id login isLive isVerified }
        }
        text
      }
    }
  }
}
"""

Q_USER = """
query UserByLogin($login: String!) {
  user(login: $login) {
    id login displayName description createdAt
    profileImageURL(width: 150) bannerImageURL offlineImageURL
    followers { totalCount }
    roles { isPartner isStaff }
    stream {
      id title viewersCount createdAt type
      game { id name displayName slug }
    }
  }
}
"""

Q_VIDEOS = """
query ChannelVideos($login: String!, $first: Int) {
  user(login: $login) {
    id
    videos(first: $first, sort: TIME) {
      edges {
        cursor
        node {
          id title lengthSeconds viewCount publishedAt
          previewThumbnailURL broadcastType
          game { id name }
          owner { login displayName }
        }
      }
      pageInfo { hasNextPage }
    }
  }
}
"""

Q_STREAM_TOKEN = """
query StreamToken($login: String!) {
  streamPlaybackAccessToken(
    channelName: $login,
    params: {platform: "web", playerBackend: "mediaplayer", playerType: "site"}
  ) { value signature authorization { isForbidden forbiddenReasonCode } }
}
"""

Q_VOD_TOKEN = """
query VodToken($vodID: ID!) {
  videoPlaybackAccessToken(
    id: $vodID,
    params: {platform: "web", playerBackend: "mediaplayer", playerType: "site"}
  ) { value signature }
}
"""

Q_CURRENT_USER = """
query CoreAuthCurrentUser {
  currentUser {
    createdAt displayName id login
    roles { isStaff }
    settings { preferredLanguageTag }
  }
}
"""

Q_FOLLOWED_CHANNELS = """
query FollowedChannels($first: Int, $cursor: Cursor) {
  currentUser {
    id login displayName
    follows(first: $first, after: $cursor) {
      edges {
        cursor
        node {
          id login displayName profileImageURL(width: 70)
          stream { id title viewersCount createdAt type game { id name displayName slug } }
        }
      }
      pageInfo { hasNextPage }
    }
  }
}
"""

# yt-dlp 2026.12.12 persisted hashes (verified returning HTTP 200 live).
YTDLP_HASHES = {
    "StreamMetadata": (
        "ad022ca32220d5523d03a23cbcb5beaa1e0999889c1f8f78f9f2520dafb5cae6",
        {"channelLogin": "xqc", "includeIsDJ": True},
    ),
    "FilterableVideoTower_Videos": (
        "67004f7881e65c297936f32c75246470629557a393788fb5a69d6d9a25a8fd5f",
        {"channelOwnerLogin": "xqc", "broadcastType": None, "videoSort": "TIME", "limit": 2},
    ),
    "VideoMetadata": (
        "45111672eea2e507f8ba44d101a61862f9c56b11dee09a15634cb75cb9b9084d",
        {"channelLogin": "xqc", "videoID": "2963322763"},
    ),
}


def probe_gql() -> dict:
    out: dict = {}
    print("== GQL public reads ==")
    st, j = gql(Q_TOP_STREAMS, {"first": 5})
    edges = j.get("data", {}).get("streams", {}).get("edges", []) if isinstance(j, dict) else []
    print(f"top_streams: HTTP {st} {short_errors(j)} count={len(edges)}")
    live_login = None
    if edges:
        n = edges[0]["node"]
        live_login = n["broadcaster"]["login"]
        print("  sample keys:", sorted(n.keys()))
        print("  top live:", live_login, "viewers=", n["viewersCount"], "game=", (n.get("game") or {}).get("name"))
        out["live_login"] = live_login

    st, j = gql(Q_GAME_STREAMS, {"slug": "just-chatting", "first": 3})
    g = j.get("data", {}).get("game") if isinstance(j, dict) else None
    print(f"game_streams: HTTP {st} {short_errors(j)} game={g and g.get('displayName')} count={len((g or {}).get('streams', {}).get('edges', []))}")

    for cid in (CLIENT_ID, LEGACY_CLIENT_ID):
        st, j = gql(Q_SEARCH, {"q": "xqc"}, client_id=cid)
        ch = (((j.get("data") or {}).get("searchFor") or {}).get("channels") or {}).get("edges", []) if isinstance(j, dict) else []
        print(f"searchFor[{cid[:4]}...]: HTTP {st} {short_errors(j)} channels={len(ch)}")

    st, j = gql(Q_SUGGESTIONS, {"q": "xqc"})
    print(f"searchSuggestions: HTTP {st} {short_errors(j)} edges={len((j.get('data') or {}).get('searchSuggestions', {}).get('edges', []))}")

    st, j = gql(Q_USER, {"login": "xqc"})
    u = ((j.get("data") or {}).get("user") or {}) if isinstance(j, dict) else {}
    print(f"user_by_login: HTTP {st} {short_errors(j)} id={u.get('id')} stream_live={bool(u.get('stream'))} followers={(u.get('followers') or {}).get('totalCount')}")

    st, j = gql(Q_VIDEOS, {"login": live_login or "xqc", "first": 3})
    vids = (((j.get("data") or {}).get("user") or {}).get("videos") or {}).get("edges", []) if isinstance(j, dict) else []
    print(f"channel_videos: HTTP {st} {short_errors(j)} count={len(vids)}")
    vod_id = vids[0]["node"]["id"] if vids else "2963322763"
    if vids:
        n = vids[0]["node"]
        print("  sample vod:", n["id"], "len_s=", n["lengthSeconds"], "type=", n["broadcastType"], "thumb_has_placeholder=", "{width}" in (n.get("previewThumbnailURL") or ""))
    out["vod_id"] = vod_id

    for op, (h, v) in YTDLP_HASHES.items():
        if op == "VideoMetadata":
            v = {"channelLogin": "xqc", "videoID": vod_id}
        st, j = gql_persisted(op, v, h)
        print(f"persisted[{op}]: HTTP {st} {short_errors(j)}")

    # APQ: query+hash registers/caches, then hash-only works for that hash.
    probe_q = 'query ProbeApqExample { user(login: "xqc") { id login } }'
    probe_h = hashlib.sha256(probe_q.encode()).hexdigest()
    st1, j1 = gql_persisted("ProbeApqExample", {}, probe_h, query=probe_q)
    st2, j2 = gql_persisted("ProbeApqExample", {}, probe_h)
    print(f"apq_register: HTTP {st1} {short_errors(j1)}; hash_only_after: HTTP {st2} {short_errors(j2)}")
    probe_wrong, jw = gql_persisted("ProbeApqExample", {}, "0" * 64, query=probe_q)
    print(f"apq_wrong_hash: HTTP {probe_wrong} {short_errors(jw)}")

    # Playback tokens
    target = live_login or "kaicenat"
    st, j = gql(Q_STREAM_TOKEN, {"login": target})
    tok = ((j.get("data") or {}).get("streamPlaybackAccessToken") or {}) if isinstance(j, dict) else {}
    if tok:
        val = json.loads(tok["value"])
        keys = sorted(val.keys())
        print(f"stream_token: HTTP {st} ok keys={keys}")
        for k in ("channel", "platform", "player_type", "version", "privileged", "chansub",
                  "authorization", "expires", "adblock", "subscriber", "role", "geoblock_reason",
                  "maximum_resolution", "maximum_video_bitrate_kbps"):
            if k in val:
                print(f"  token.{k} = {val[k]!r}"[:180])
        print("  token has player-backend key:", "player-backend" in val)
        out["stream_token"] = tok
        out["live_login"] = target
    else:
        print(f"stream_token: HTTP {st} {short_errors(j)}")

    st, j = gql(Q_VOD_TOKEN, {"vodID": vod_id})
    tok = ((j.get("data") or {}).get("videoPlaybackAccessToken") or {}) if isinstance(j, dict) else {}
    if tok:
        val = json.loads(tok["value"])
        print(f"vod_token: HTTP {st} ok keys={sorted(val.keys())}vod_id={val.get('vod_id')}privileged={val.get('privileged')}chansub={val.get('chansub')}")
        out["vod_token"] = tok
    else:
        print(f"vod_token: HTTP {st} {short_errors(j)}")
    return out


# ---------------------------------------------------------------------------
# Playback (GQL token -> usher master m3u8 -> variants)
# ---------------------------------------------------------------------------

def parse_master(text: str) -> list[dict]:
    medias: dict[str, str] = {}
    variants = []
    lines = text.splitlines()
    for i, line in enumerate(lines):
        if line.startswith("#EXT-X-MEDIA:") and "TYPE=VIDEO" in line:
            gid = re.search(r'GROUP-ID="([^"]+)"', line)
            name = re.search(r'NAME="([^"]+)"', line)
            if gid and name:
                medias[gid.group(1)] = name.group(1)
        elif line.startswith("#EXT-X-STREAM-INF:"):
            attrs = line.split(":", 1)[1]
            def attr(key: str):
                m = re.search(rf'(?:^|,){key}=("[^"]*"|[^,]*)', attrs)
                return m.group(1).strip('"') if m else None
            next_line = lines[i + 1] if i + 1 < len(lines) else ""
            gid = attr("VIDEO") or ""
            variants.append({
                "group": gid,
                "name": medias.get(gid, (attr("RESOLUTION") or "?")),
                "resolution": attr("RESOLUTION"),
                "fps": attr("FRAME-RATE"),
                "bandwidth": attr("BANDWIDTH"),
                "codecs": attr("CODECS"),
                "uri": next_line,
            })
    return variants


def build_master_url(kind: str, login_or_vod: str, token: dict) -> str:
    params = {
        "allow_source": "true",
        "allow_audio_only": "true",
        "allow_spectre": "true",
        "p": str(random.randint(1000000, 10000000)),
        "platform": "web",
        "player": "twitchweb",
        "supported_codecs": "av1,h265,h264",
        "playlist_include_framerate": "true",
        "sig": token["signature"],
        "token": token["value"],
    }
    path = f"api/channel/hls/{login_or_vod}.m3u8" if kind == "live" else f"vod/{login_or_vod}.m3u8"
    return f"https://usher.ttvnw.net/{path}?{urllib.parse.urlencode(params)}"


def check_master(label: str, url: str, *, run_player: bool = True) -> None:
    u = urllib.parse.urlparse(url)
    print(f"== {label} master ==")
    print("  host:", u.netloc, "path pattern:", re.sub(r'[^/]+\.m3u8$', '{id}.m3u8', u.path))
    r = requests.get(url, headers={"User-Agent": UA}, timeout=25)
    print(f"  HTTP {r.status_code} type={r.headers.get('content-type')} bytes={len(r.text)}")
    if r.status_code != 200:
        print("  redacted body:", re.sub(r'https?://\S+', '<url>', r.text[:200]))
        return
    variants = parse_master(r.text)
    for v in variants:
        print(f"  variant {v['name']!r:22s} group={v['group']:10s} res={v['resolution']} fps={v['fps']} bw={v['bandwidth']} codecs={v['codecs']}")
    if variants and variants[0]["uri"]:
        raw_uri = variants[0]["uri"]
        vu = raw_uri if raw_uri.startswith("http") else urllib.parse.urljoin(f"{u.scheme}://{u.netloc}/{u.path.rsplit('/', 1)[0]}/", raw_uri)
        r2 = requests.get(vu, headers={"User-Agent": UA}, timeout=25)
        print(f"  first variant playlist: HTTP {r2.status_code} bytes={len(r2.text)} segments~={len(re.findall(r'#EXTINF', r2.text))}")
    if run_player:
        if shutil.which("mpv"):
            try:
                p = subprocess.run(
                    ["mpv", "--no-config", "--vo=null", "--ao=null", "--frames=2", "--really-quiet",
                     "--no-resume-playback", "--user-agent=Mozilla/5.0", url],
                    capture_output=True, text=True, timeout=35,
                )
                print(f"  mpv --vo=null --frames=2: rc={p.returncode} stderr={bool(p.stderr.strip())}")
            except Exception as e:
                print("  mpv error:", type(e).__name__)
        if shutil.which("ffmpeg"):
            try:
                p = subprocess.run(
                    ["ffmpeg", "-hide_banner", "-loglevel", "error", "-user_agent", "Mozilla/5.0",
                     "-t", "2", "-i", url, "-f", "null", "-"],
                    capture_output=True, text=True, timeout=40,
                )
                print(f"  ffmpeg -t 2: rc={p.returncode} stderr_lines={len(p.stderr.splitlines())}")
            except Exception as e:
                print("  ffmpeg error:", type(e).__name__)


# ---------------------------------------------------------------------------
# Chat (anonymous IRC over WebSocket)
# ---------------------------------------------------------------------------

def _parse_irc(line: str) -> tuple[dict, str, str]:
    tags: dict[str, str] = {}
    rest = line
    if rest.startswith("@"):
        tagstr, rest = rest[1:].split(" ", 1)
        for kv in tagstr.split(";"):
            if "=" in kv:
                k, v = kv.split("=", 1)
                tags[k] = v
            else:
                tags[kv] = ""
    if rest.startswith(":"):
        rest = rest.split(" ", 1)[1]
    return tags, rest.split(" ", 1)[0], rest


async def probe_chat(channel: str, seconds: float) -> None:
    import websockets

    print(f"== Chat anonymous IRC ({channel}) ==")
    async with websockets.connect("wss://irc-ws.chat.twitch.tv:443", ping_interval=20, close_timeout=4) as ws:
        for frame in (
            "CAP REQ :twitch.tv/tags twitch.tv/commands twitch.tv/membership",
            "PASS SCHMOOPIIE",
            "NICK justinfan42424",
            f"JOIN #{channel}",
        ):
            await ws.send(frame)
        t0 = time.time()
        counts: dict[str, int] = {}
        priv_keys: set[str] = set()
        samples: dict[str, list] = {}
        emote_example = None
        while time.time() - t0 < seconds:
            try:
                msg = await asyncio.wait_for(ws.recv(), timeout=2)
            except asyncio.TimeoutError:
                continue
            for line in msg.split("\r\n"):
                if not line:
                    continue
                tags, cmd, rest = _parse_irc(line)
                counts[cmd] = counts.get(cmd, 0) + 1
                if cmd == "PING":
                    await ws.send("PONG :tmi.twitch.tv")
                elif cmd == "PRIVMSG":
                    priv_keys.update(tags.keys())
                    if tags.get("emotes") and emote_example is None:
                        emote_example = tags["emotes"].split(",")[0].split(":")[0]
                class key(str):
                    pass
                label = cmd if cmd != "USERNOTICE" else f"USERNOTICE:{tags.get('msg-id', '?')}"
                if label not in samples:
                    samples[label] = (sorted(tags.keys()), "/".join(f"{k}={tags.get(k, '')}" for k in ("msg-id", "ban-duration", "target-user-id", "emote-only", "subs-only", "slow", "followers-only") if k in tags))
        print("  commands:", dict(sorted(counts.items())))
        print("  PRIVMSG tag keys:", sorted(priv_keys))
        for label, (keys, summary) in sorted(samples.items()):
            if label == "PRIVMSG":
                print(f"  sample {label}: {len(keys)} tags (see keys above)")
            else:
                print(f"  sample {label}: tags={keys[:12]}{'...' if len(keys) > 12 else ''} {summary}")
        print("  emote id example:", emote_example)
        if emote_example:
            r = requests.get(f"https://static-cdn.jtvnw.net/emoticons/v2/{emote_example}/default/dark/1.0", timeout=15)
            print("  emote CDN for observed id:", r.status_code, r.headers.get("content-type"))
        # Trigger NOTICE with deliberately invalid OAuth token
        await ws.send("PASS oauth:invalidtoken_for_probe")
        await ws.send("NICK invalid_probe_user")
        try:
            while time.time() - t0 < seconds + 3:
                m = await asyncio.wait_for(ws.recv(), timeout=2)
                if "NOTICE" in m or "authentication" in m.lower():
                    print("  bad-token response:", m.strip()[:120])
                    break
        except Exception:
            pass


# ---------------------------------------------------------------------------
# Auth validation with junk token + emote CDN + third-party APIs
# ---------------------------------------------------------------------------

def probe_misc() -> None:
    print("== Auth validation (junk token) ==")
    st, j = gql(Q_CURRENT_USER)
    print(f"  no auth currentUser: HTTP {st} data.currentUser={(j.get('data') or {}).get('currentUser')}")
    st, j = gql(Q_CURRENT_USER, token="junk-token-for-probe")
    print(f"  OAuth junk: HTTP {st} {j.get('error')} / {j.get('message')}")
    st, j = gql(Q_FOLLOWED_CHANNELS, {"first": 5})
    print(f"  followedChannels no auth: HTTP {st} data.currentUser={(j.get('data') or {}).get('currentUser')}")
    r = requests.post(GQL_URL, headers={**headers(), "Authorization": "Bearer junk-token-for-probe"},
                      json={"query": Q_CURRENT_USER}, timeout=20)
    print("  Bearer junk (ignored):", r.status_code, r.json().get("data"))

    print("== Emote CDN / third-party globals ==")
    for eid, theme, scale in (("25", "dark", "1.0"), ("305954156", "dark", "1.0"),
                              ("emotesv2_9b42de1e7a144f89911c591cee263f28", "dark", "1.0"),
                              ("25", "dark", "3.0")):
        r = requests.get(f"https://static-cdn.jtvnw.net/emoticons/v2/{eid}/default/{theme}/{scale}", timeout=15)
        print(f"  emote {eid} {theme}/{scale}: HTTP {r.status_code} {r.headers.get('content-type')}")
    for name, url in (
        ("7TV global", "https://7tv.io/v3/emote-sets/global"),
        ("BTTV global", "https://api.betterttv.net/3/cached/emotes/global"),
        ("FFZ global", "https://api.frankerfacez.com/v1/set/global"),
    ):
        try:
            r = requests.get(url, timeout=15)
            print(f"  {name}: HTTP {r.status_code} bytes={len(r.content)}")
        except Exception as e:
            print(f"  {name}: error {type(e).__name__}")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--no-player", action="store_true", help="skip mpv/ffmpeg test")
    ap.add_argument("--chat-seconds", type=float, default=15)
    ap.add_argument("--skip-chat", action="store_true")
    args = ap.parse_args()

    info = probe_gql()
    if info.get("stream_token") and info.get("live_login"):
        check_master("live", build_master_url("live", info["live_login"], info["stream_token"]), run_player=not args.no_player)
    if info.get("vod_token") and info.get("vod_id"):
        vod_id = str(info["vod_id"]).lstrip("v")
        check_master("vod", build_master_url("vod", vod_id, info["vod_token"]), run_player=not args.no_player)
    if not args.skip_chat:
        live_login = info.get("live_login") or "xqc"
        asyncio.run(probe_chat(live_login, args.chat_seconds))
    probe_misc()


if __name__ == "__main__":
    main()
