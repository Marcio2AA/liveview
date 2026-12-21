#!/usr/bin/env python3
"""Live probes against YouTube InnerTube (public, no credentials) + yt-dlp.

Run with the app venv:
    /home/marcio/Opencode/LiveView/.venv/bin/python docs/research/probe_youtube.py

What it verifies live (2026-12-20):
  * bootstrap ytcfg (API key, WEB client version, STS, visitorData) from youtube.com HTML
  * browse: FEwhat_to_watch (anonymous), FEsubscriptions (anonymous), VLWL (anonymous),
            channel tabs (Home/Videos/Live/Shorts/About), old vs current channel params
  * search (plain + Live filter `EgJAAQ%3D%3D`), continuation
  * player (STS required) + next for a VOD and for a live stream
  * comments (first page) via next continuation
  * live chat bootstrap from next + one get_live_chat poll + replay probe
  * yt-dlp formats: multi-language audio VOD + live stream, format selection,
    available_at wait, mpv readiness check (optional, skipped if no DISPLAY test flag)

It never reads browser cookies or sends credentials. Tokens are truncated in output.
"""
from __future__ import annotations

import argparse
import base64
import json
import sys
import time
import urllib.parse
from collections import Counter

import requests

UA = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0.0.0 Safari/537.36"
)
VOD_MULTI_AUDIO = "565uU9YEP18"  # MKBHD "I'm Sorry for Starting This" (has auto-dubbed tracks)
CHANNEL_HANDLE = "@mkbhd"
CHANNEL_ID_FALLBACK = "UCBJycsmduvYEL83R_U4JriQ"

s = requests.Session()
s.headers.update({"User-Agent": UA, "Accept-Language": "en-US,en;q=0.9"})


def short(value, n=36):
    value = "" if value is None else str(value)
    return value if len(value) <= n else value[:n] + f"…({len(value)} chars)"


# --------------------------------------------------------------------------
# 1. Bootstrap: current API key / client version / STS / visitorData
# --------------------------------------------------------------------------
def bootstrap():
    html = s.get("https://www.youtube.com/", timeout=30).text
    import re

    m = re.search(r"ytcfg\.set\((\{.*?\})\);", html)
    if not m:
        raise RuntimeError("ytcfg not found in youtube.com HTML")
    cfg = json.loads(m.group(1))
    key = cfg["INNERTUBE_API_KEY"]
    cv = cfg["INNERTUBE_CLIENT_VERSION"]
    visitor = cfg.get("VISITOR_DATA") or cfg["INNERTUBE_CONTEXT"]["client"]["visitorData"]
    # Minimal context: hl/gl/visitorData/clientName/clientVersion. Missing
    # clientName/clientVersion => HTTP 400 from browse.
    ctx = {
        "client": {
            "hl": cfg.get("INNERTUBE_CONTEXT_HL", "en"),
            "gl": cfg.get("INNERTUBE_CONTEXT_GL", "US"),
            "visitorData": visitor,
            "clientName": "WEB",
            "clientVersion": cv,
        }
    }
    headers = {
        "Content-Type": "application/json",
        "X-YouTube-Client-Name": str(cfg.get("INNERTUBE_CONTEXT_CLIENT_NAME", 1)),
        "X-YouTube-Client-Version": cv,
        "X-Goog-Visitor-Id": visitor,
        "Origin": "https://www.youtube.com",
        "Referer": "https://www.youtube.com/",
        "X-Goog-Api-Format-Version": "1",
    }
    print("[bootstrap]")
    print("  INNERTUBE_API_KEY           =", key)
    print("  INNERTUBE_CLIENT_NAME       =", cfg.get("INNERTUBE_CLIENT_NAME"))
    print("  INNERTUBE_CLIENT_VERSION    =", cv)
    print("  INNERTUBE_CONTEXT_CLIENT_N  =", cfg.get("INNERTUBE_CONTEXT_CLIENT_NAME"))
    print("  STS (signatureTimestamp)    =", cfg.get("STS"))
    print("  PLAYER_JS_URL               =", short(cfg.get("PLAYER_JS_URL"), 80))
    print("  VISITOR_DATA                =", short(visitor, 24))
    print("  LOGGED_IN                   =", cfg.get("LOGGED_IN"))
    print("  LIVE_CHAT_BASE_TANGO_CONFIG.apiKey =", (cfg.get("LIVE_CHAT_BASE_TANGO_CONFIG") or {}).get("apiKey"))
    return {
        "key": key,
        "cv": cv,
        "visitor": visitor,
        "ctx": ctx,
        "headers": headers,
        "sts": int(cfg["STS"]) if cfg.get("STS") else None,
        "cfg": cfg,
    }


def post(boot, ep, payload, *, referer=None, extra_headers=None):
    headers = dict(boot["headers"])
    if referer:
        headers["Referer"] = referer
    if extra_headers:
        headers.update(extra_headers)
    r = s.post(
        f"https://www.youtube.com/youtubei/v1/{ep}?key={boot['key']}&prettyPrint=false",
        headers=headers,
        json={"context": boot["ctx"], **payload},
        timeout=30,
    )
    try:
        data = r.json()
    except Exception:
        data = {"_raw": r.text[:300]}
    return r.status_code, data


# --------------------------------------------------------------------------
# Normalizers for the renderers we see in 2026-12 WEB responses
# --------------------------------------------------------------------------
def text_of(node):
    if not node:
        return ""
    if isinstance(node, str):
        return node
    if "simpleText" in node:
        return node["simpleText"]
    if "content" in node and isinstance(node["content"], str):
        return node["content"]
    if "runs" in node:
        return "".join(r.get("text", "") for r in node["runs"])
    return ""


def normalize_video_renderer(vr):
    badges = [b.get("metadataBadgeRenderer", {}) for b in vr.get("badges", [])]
    owner = (vr.get("ownerText") or vr.get("longBylineText") or {}).get("runs") or [{}]
    ep = (owner[0].get("navigationEndpoint") or {}).get("browseEndpoint") or {}
    return {
        "videoId": vr.get("videoId"),
        "title": text_of(vr.get("title")),
        "channel": owner[0].get("text"),
        "channelId": ep.get("browseId"),
        "channelHandle": ep.get("canonicalBaseUrl"),
        "thumbnail": ((vr.get("thumbnail") or {}).get("thumbnails") or [{}])[-1].get("url"),
        "viewCountText": text_of(vr.get("viewCountText")) or text_of(vr.get("shortViewCountText")),
        "lengthText": text_of(vr.get("lengthText")) or None,
        "publishedTimeText": text_of(vr.get("publishedTimeText")) or None,
        "isLive": any(b.get("style") == "BADGE_STYLE_TYPE_LIVE_NOW" for b in badges),
    }


def normalize_lockup(lv):
    md = lv.get("metadata", {}).get("lockupMetadataViewModel", {})
    rows = (
        md.get("metadata", {})
        .get("contentMetadataViewModel", {})
        .get("metadataRows", [])
    )
    parts = [p for row in rows for p in row.get("metadataParts", [])]
    texts = [p.get("text", {}).get("content", "") for p in parts]
    tv = lv.get("contentImage", {}).get("thumbnailViewModel", {})
    badges = []
    for ov in tv.get("overlays", []):
        for key in ("thumbnailBottomOverlayViewModel", "thumbnailOverlayBadgeViewModel"):
            node = ov.get(key) or {}
            list_key = "badges" if key == "thumbnailBottomOverlayViewModel" else "thumbnailBadges"
            for b in node.get(list_key, []):
                badges.append(b.get("thumbnailBadgeViewModel", {}))
    return {
        "videoId": lv.get("contentId"),
        "contentType": lv.get("contentType"),
        "title": text_of(md.get("title")),
        "metadataTexts": texts,
        "thumbnail": ((tv.get("image") or {}).get("sources") or [{}])[-1].get("url"),
        "duration": next((b.get("text") for b in badges if b.get("text") not in (None, "LIVE", "UPCOMING")), None),
        "isLive": any(b.get("badgeStyle") == "THUMBNAIL_OVERLAY_BADGE_STYLE_LIVE" for b in badges),
        "badgeStyles": [b.get("badgeStyle") for b in badges],
    }


def iter_rich_items(node):
    """Yield richItemRenderer.content dicts from a richGridRenderer or sectionListRenderer."""
    if not isinstance(node, dict):
        return
    if "richGridRenderer" in node:
        for it in node["richGridRenderer"].get("contents", []):
            c = it.get("richItemRenderer", {}).get("content")
            if c:
                yield c
    elif "sectionListRenderer" in node:
        for sec in node["sectionListRenderer"].get("contents", []):
            isr = sec.get("itemSectionRenderer")
            if not isr:
                continue
            for it in isr.get("contents", []):
                c = it.get("richItemRenderer", {}).get("content")
                if c:
                    yield c
                elif "lockupViewModel" in it:
                    yield it


# --------------------------------------------------------------------------
# 2. Public endpoints
# --------------------------------------------------------------------------
def probe_search(boot):
    print("\n[search]")
    st, d = post(boot, "search", {"query": "multi-language audio youtube"})
    secs = d["contents"]["twoColumnSearchResultsRenderer"]["primaryContents"]["sectionListRenderer"]["contents"]
    vids = []
    tok = None
    for sec in secs:
        for it in sec.get("itemSectionRenderer", {}).get("contents", []):
            if "videoRenderer" in it:
                vids.append(normalize_video_renderer(it["videoRenderer"]))
            elif "continuationItemRenderer" in it:
                tok = it["continuationItemRenderer"]["continuationEndpoint"]["continuationCommand"]["token"]
        if "continuationItemRenderer" in sec:
            tok = sec["continuationItemRenderer"]["continuationEndpoint"]["continuationCommand"]["token"]
    print(f"  status={st} videos={len(vids)} continuation={bool(tok)}")
    print("  first:", json.dumps(vids[0], ensure_ascii=False))
    if tok:
        st2, d2 = post(boot, "search", {"continuation": tok})
        acts = d2.get("onResponseReceivedCommands", [])
        items = acts[0].get("appendContinuationItemsAction", {}).get("continuationItems", []) if acts else []
        print(f"  page2 status={st2} onResponseReceivedCommands[0].appendContinuationItemsAction.continuationItems={len(items)}")

    # Live filter: sp=EgJAAQ%3D%3D (base64 protobuf {"2": {"8": 1}})
    st, d = post(boot, "search", {"query": "news", "params": "EgJAAQ%3D%3D"})
    items = d["contents"]["twoColumnSearchResultsRenderer"]["primaryContents"]["sectionListRenderer"]["contents"][0]["itemSectionRenderer"]["contents"]
    live = [normalize_video_renderer(it["videoRenderer"]) for it in items if "videoRenderer" in it and
            any(b.get("metadataBadgeRenderer", {}).get("style") == "BADGE_STYLE_TYPE_LIVE_NOW"
                for b in it["videoRenderer"].get("badges", []))]
    print(f"  live-filter params=EgJAAQ%3D%3D -> {len(live)} live results; first: {json.dumps(live[0] if live else None, ensure_ascii=False)}")
    return [v["videoId"] for v in live if v.get("videoId")]


def probe_home_and_feeds(boot):
    print("\n[browse: home / subscriptions / watch later, anonymous]")
    st, d = post(boot, "browse", {"browseId": "FEwhat_to_watch"})
    tabs = d.get("contents", {}).get("twoColumnBrowseResultsRenderer", {}).get("tabs", [])
    content = tabs[0]["tabRenderer"]["content"] if tabs else {}
    s_json = json.dumps(content)
    print(f"  FEwhat_to_watch status={st} anonymous_feedNudge={'feedNudgeRenderer' in s_json} richGrid={'richGridRenderer' in content}")
    st, d = post(boot, "browse", {"browseId": "FEsubscriptions"})
    promo = "backgroundPromoRenderer" in json.dumps(d)
    title = ""
    try:
        promo_r = d["contents"]["twoColumnBrowseResultsRenderer"]["tabs"][0]["tabRenderer"]["content"]["sectionListRenderer"]["contents"][0]["itemSectionRenderer"]["contents"][0]["backgroundPromoRenderer"]
        title = text_of(promo_r.get("title"))
    except Exception:
        pass
    print(f"  FEsubscriptions status={st} signed_out_promo={promo} title={title!r}")
    st, d = post(boot, "browse", {"browseId": "VLWL"})
    print(f"  VLWL status={st} alerts={json.dumps(d.get('alerts'))[:160]}")

    # Watch Later toggle command as emitted by YouTube's own search renderer
    st, d = post(boot, "search", {"query": "al jazeera english live"})
    items = d["contents"]["twoColumnSearchResultsRenderer"]["primaryContents"]["sectionListRenderer"]["contents"][0]["itemSectionRenderer"]["contents"]
    vr = next(it["videoRenderer"] for it in items if "videoRenderer" in it)
    for ov in vr.get("thumbnailOverlays", []):
        t = ov.get("thumbnailOverlayToggleButtonRenderer")
        if t and t.get("untoggledTooltip") == "Watch later":
            add = t["untoggledServiceEndpoint"]["playlistEditEndpoint"]
            rem = t["toggledServiceEndpoint"]["playlistEditEndpoint"]
            st2, d2 = post(boot, "browse/edit_playlist", {"playlistId": "WL", "actions": add["actions"]})
            print("  WL add payload from renderer:", json.dumps(add))
            print("  WL remove payload from renderer:", json.dumps(rem))
            print(f"  edit_playlist (anonymous) status={st2} body.status={d2.get('status')} keys={list(d2.keys())}")
            break


def probe_channel(boot):
    print("\n[channel]")
    # Resolve @handle -> UC... via navigation/resolve_url
    st, d = post(boot, "navigation/resolve_url", {"url": f"https://www.youtube.com/{CHANNEL_HANDLE}"})
    ep = d.get("endpoint", {}).get("browseEndpoint", {})
    cid = ep.get("browseId") or CHANNEL_ID_FALLBACK
    print(f"  resolve_url status={st} handle={CHANNEL_HANDLE} channelId={cid}")

    params = {
        "Home": None,
        "Videos": "EgZ2aWRlb3PyBgQKAjoA",
        "Shorts": "EgZzaG9ydHPyBgUKA5oBAA%3D%3D",
        "Live": "EgdzdHJlYW1z8gYECgJ6AA%3D%3D",
        "About": "EgVhYm91dLgBAJIDAPIGBgoCMgBKAA%3D%3D",
    }
    for label, p in params.items():
        payload = {"browseId": cid}
        if p:
            payload["params"] = p
        st, d = post(boot, "browse", payload)
        tabs = d.get("contents", {}).get("twoColumnBrowseResultsRenderer", {}).get("tabs", [])
        selected = next((t["tabRenderer"].get("title") for t in tabs if t.get("tabRenderer", {}).get("selected")), None)
        if label == "About":
            found = "aboutChannelViewModel" in json.dumps(d)
            print(f"  browse params={p} status={st} aboutChannelViewModel={found}")
        else:
            tab = next((t["tabRenderer"] for t in tabs if t.get("tabRenderer", {}).get("selected")), {})
            content = tab.get("content", {})
            cards = [normalize_lockup(c["lockupViewModel"]) for c in iter_rich_items(content) if "lockupViewModel" in c]
            shorts = [c for c in iter_rich_items(content) if "shortsLockupViewModel" in c]
            print(f"  browse tab={label:<6} params={str(p):<42} status={st} selected_tab={selected!r} lockups={len(cards)} shorts={len(shorts)}")
            if cards:
                print("     first:", json.dumps(cards[0], ensure_ascii=False)[:260])
    # Old params silently fall back to Home
    for old in ["EgdsaXZlcw%3D%3D", "EglzdHJlYW1z8gYECgJ6AA%3D%3D"]:
        st, d = post(boot, "browse", {"browseId": cid, "params": old})
        tabs = d.get("contents", {}).get("twoColumnBrowseResultsRenderer", {}).get("tabs", [])
        selected = next((t["tabRenderer"].get("title") for t in tabs if t.get("tabRenderer", {}).get("selected")), None)
        print(f"  old params={old} -> status={st} selected_tab={selected!r} (silently falls back to Home)")

    # Header metadata (name, handle, subscribers, avatar, channelId)
    st, d = post(boot, "browse", {"browseId": cid, "params": params["Videos"]})
    md = d["metadata"]["channelMetadataRenderer"]
    ph = d["header"]["pageHeaderRenderer"]["content"]["pageHeaderViewModel"]
    rows = ph["metadata"]["contentMetadataViewModel"]["metadataRows"]
    print("  header: name=%r handle=%r sub=%r avatar=%s" % (
        md.get("title"),
        rows[0]["metadataParts"][0]["text"]["content"],
        rows[1]["metadataParts"][0]["text"]["content"],
        short(((ph.get("image", {}).get("decoratedAvatarViewModel", {}).get("avatar", {}).get("avatarViewModel", {}).get("image", {}).get("sources") or [{}])[-1]).get("url"), 60),
    ))

    # About payload detail
    st, d = post(boot, "browse", {"browseId": cid, "params": params["About"]})
    def find_key(o, key):
        if isinstance(o, dict):
            for k, v in o.items():
                if k == key:
                    return v
                r = find_key(v, key)
                if r is not None:
                    return r
        elif isinstance(o, list):
            for x in o:
                r = find_key(x, key)
                if r is not None:
                    return r
        return None
    about = find_key(d, "aboutChannelViewModel") or {}
    print("  about:", {k: about.get(k) for k in ("subscriberCountText", "viewCountText", "joinedDateText", "country", "canonicalChannelUrl", "channelId")})
    return cid


def probe_watch(boot, video_id=VOD_MULTI_AUDIO):
    print("\n[player + next VOD]", video_id)
    st, p = post(
        boot,
        "player",
        {
            "videoId": video_id,
            "contentCheckOk": True,
            "racyCheckOk": True,
            "playbackContext": {"contentPlaybackContext": {"signatureTimestamp": boot["sts"]}},
        },
        referer=f"https://www.youtube.com/watch?v={video_id}",
    )
    vd = p.get("videoDetails", {})
    print(f"  player status={st} playability={p.get('playabilityStatus', {}).get('status')} title={vd.get('title')!r} author={vd.get('author')!r} channelId={vd.get('channelId')} lengthSeconds={vd.get('lengthSeconds')} viewCount={vd.get('viewCount')} isLiveContent={vd.get('isLiveContent')}")
    sd = p.get("streamingData", {})
    af = sd.get("adaptiveFormats", [])
    tracks = {}
    for f in af:
        at = f.get("audioTrack")
        if at:
            tracks.setdefault((at.get("id"), at.get("displayName"), at.get("audioIsDefault")), 0)
            tracks[(at.get("id"), at.get("displayName"), at.get("audioIsDefault"))] += 1
    print(f"  streamingData: adaptiveFormats={len(af)} formats={len(sd.get('formats', []))} has_any_format_url={any('url' in f for f in af)} serverAbrStreamingUrl={'serverAbrStreamingUrl' in sd}")
    print("  audioTrack (WEB player):", {f"{k[0]}|{k[1]}|default={k[2]}": n for k, n in tracks.items()})
    caps = p.get("captions", {}).get("playerCaptionsTracklistRenderer", {}).get("captionTracks", [])
    print("  captions:", [(c.get("languageCode"), text_of(c.get("name"))) for c in caps[:8]])
    mf = p.get("microformat", {}).get("playerMicroformatRenderer", {})
    print("  microformat: publishDate=%s uploadDate=%s ownerChannelName=%s externalChannelId=%s" % (
        mf.get("publishDate"), mf.get("uploadDate"), mf.get("ownerChannelName"), mf.get("externalChannelId")))

    # Without STS -> UNPLAYABLE
    st0, p0 = post(boot, "player", {"videoId": video_id, "contentCheckOk": True, "racyCheckOk": True},
                   referer=f"https://www.youtube.com/watch?v={video_id}")
    print(f"  player without signatureTimestamp -> status={st0} playability={p0.get('playabilityStatus', {}).get('status')} reason={p0.get('playabilityStatus', {}).get('reason')!r}")

    st, n = post(boot, "next", {"videoId": video_id}, referer=f"https://www.youtube.com/watch?v={video_id}")
    res = n["contents"]["twoColumnWatchNextResults"]["results"]["results"]["contents"]
    prim = next((c["videoPrimaryInfoRenderer"] for c in res if "videoPrimaryInfoRenderer" in c), {})
    sec = next((c["videoSecondaryInfoRenderer"] for c in res if "videoSecondaryInfoRenderer" in c), {})
    owner = sec.get("owner", {}).get("videoOwnerRenderer", {})
    acts = prim.get("videoActions", {}).get("menuRenderer", {}).get("topLevelButtons", [])
    seg = next((a["segmentedLikeDislikeButtonViewModel"] for a in acts if "segmentedLikeDislikeButtonViewModel" in a), {})
    like_vm = seg.get("likeButtonViewModel", {}).get("likeButtonViewModel", {})
    status_entity = like_vm.get("likeStatusEntity")
    count_entity = seg.get("likeCountEntity")
    print(f"  next status={st} title={text_of(prim.get('title'))!r} viewCount={text_of(prim.get('viewCount', {}).get('videoViewCountRenderer', {}).get('viewCount'))!r} dateText={text_of(prim.get('dateText'))!r} relativeDate={text_of(prim.get('relativeDateText'))!r}")
    print("  owner:", {"title": text_of(owner.get("title")), "channelId": owner.get("title", {}).get("runs", [{}])[0].get("navigationEndpoint", {}).get("browseEndpoint", {}).get("browseId"), "subscriberCountText": text_of(owner.get("subscriberCountText"))})
    print("  likeState:", status_entity, "| likeCountEntity.expandedLikeCountIfIndifferent:", (count_entity or {}).get("expandedLikeCountIfIndifferent"))
    print("  primary.badges:", [b.get("metadataBadgeRenderer", {}).get("style") for b in prim.get("badges", [])])
    # comments token
    tok = None
    for c in res:
        isr = c.get("itemSectionRenderer")
        if isr and isr.get("sectionIdentifier") == "comment-item-section":
            tok = isr["contents"][0]["continuationItemRenderer"]["continuationEndpoint"]["continuationCommand"]["token"]
    print("  comments continuation token:", bool(tok))
    rel = n["contents"]["twoColumnWatchNextResults"].get("secondaryResults", {}).get("secondaryResults", {}).get("results", [])
    print("  related items:", len(rel), "first kind:", list(rel[0].keys())[0] if rel else None)
    if tok:
        st, c = post(boot, "next", {"continuation": tok}, referer=f"https://www.youtube.com/watch?v={video_id}")
        eps = c.get("onResponseReceivedEndpoints", [])
        items = []
        for e in eps:
            for k in ("reloadContinuationItemsCommand", "appendContinuationItemsAction"):
                if k in e:
                    items = e[k].get("continuationItems", [])
        threads = [it.get("commentThreadRenderer") for it in items if "commentThreadRenderer" in it]
        payloads = [m.get("payload", {}).get("commentEntityPayload") for m in c.get("frameworkUpdates", {}).get("entityBatchUpdate", {}).get("mutations", [])]
        payloads = [p for p in payloads if p]
        print(f"  comments status={st} threads={len(threads)} commentEntityPayloads={len(payloads)}")
        if payloads:
            pp = payloads[0]
            print("  comment[0]:", {"id": pp.get("properties", {}).get("commentId"), "text": pp.get("properties", {}).get("content", {}).get("content", "")[:60], "author": pp.get("author", {}).get("displayName"), "channelId": pp.get("author", {}).get("channelId"), "published": pp.get("properties", {}).get("publishedTime"), "likes": pp.get("toolbar", {}).get("likeCountLiked"), "replies": pp.get("toolbar", {}).get("replyCount")})
    return n


def probe_live(boot, live_candidates=None):
    print("\n[live stream + chat]")
    candidates = list(live_candidates or [])
    if not candidates:
        import yt_dlp
        try:
            with yt_dlp.YoutubeDL({"quiet": True, "no_warnings": True, "playlist_items": "1"}) as ydl:
                info = ydl.extract_info("https://www.youtube.com/@AlJazeeraEnglish/live", download=False)
            candidates = [info.get("id")]
        except Exception as e:
            print("  could not resolve live stream via yt-dlp:", str(e)[:120])
            return
    n = None
    for vid in candidates[:8]:
        st, cand = post(boot, "next", {"videoId": vid}, referer=f"https://www.youtube.com/watch?v={vid}")
        tw = cand.get("contents", {}).get("twoColumnWatchNextResults", {})
        if (tw.get("conversationBar") or {}).get("liveChatRenderer"):
            n = cand
            break
        reason = json.dumps(tw.get("conversationBar", {}))[:120]
        print(f"  candidate {vid}: no liveChatRenderer ({reason})")
    if n is None:
        print("  no candidate had live chat enabled")
        return
    tw = n["contents"]["twoColumnWatchNextResults"]
    res = tw["results"]["results"]["contents"]
    prim = next((c["videoPrimaryInfoRenderer"] for c in res if "videoPrimaryInfoRenderer" in c), {})
    vc = prim.get("viewCount", {}).get("videoViewCountRenderer", {})
    print(f"  next live status={st} videoId={vid} viewCount={text_of(vc.get('viewCount'))!r} isLive={vc.get('isLive')} dateText={text_of(prim.get('dateText'))!r}")
    lcr = tw["conversationBar"]["liveChatRenderer"]
    cont = lcr["continuations"][0]["reloadContinuationData"]["continuation"]
    hdr = lcr.get("header", {}).get("liveChatHeaderRenderer", {})
    print("  liveChatRenderer: continuations=1 header_keys=%s isReplay=%s" % (list(hdr.keys()), lcr.get("isReplay")))
    st, c = post(boot, "live_chat/get_live_chat", {"continuation": cont}, referer=f"https://www.youtube.com/watch?v={vid}")
    lcc = c.get("continuationContents", {}).get("liveChatContinuation", {})
    kinds = Counter()
    for a in lcc.get("actions", []):
        for k, v in a.items():
            if k == "clickTrackingParams":
                continue
            if k == "addChatItemAction":
                for ik in v.get("item", {}):
                    kinds["item:" + ik] += 1
            else:
                kinds[k] += 1
    print(f"  get_live_chat status={st} actions={len(lcc.get('actions', []))} kinds={dict(kinds)}")
    conts = lcc.get("continuations", [])
    if conts:
        c0 = conts[0]
        key = next(iter(c0))
        print("  next continuation:", key, "timeoutMs=", c0[key].get("timeoutMs"), "len=", len(c0[key].get("continuation", "")))
    # sample text message fields
    for a in lcc.get("actions", []):
        r = a.get("addChatItemAction", {}).get("item", {}).get("liveChatTextMessageRenderer")
        if r:
            print("  text sample:", {"author": text_of(r.get("authorName")), "authorChannelId": r.get("authorExternalChannelId"), "runs": [list(x.keys())[0] for x in r.get("message", {}).get("runs", [])][:5], "badges": [b.get("liveChatAuthorBadgeRenderer", {}).get("tooltip") for b in r.get("authorBadges", [])]})
            break
    # second poll with invalidation continuation
    if conts and "invalidationContinuationData" in conts[0]:
        inv = conts[0]["invalidationContinuationData"]
        time.sleep(2.0)
        st2, c2 = post(boot, "live_chat/get_live_chat", {"continuation": inv["continuation"]}, referer=f"https://www.youtube.com/watch?v={vid}")
        lcc2 = c2.get("continuationContents", {}).get("liveChatContinuation", {})
        print(f"  poll2 status={st2} actions={len(lcc2.get('actions', []))} header_present={'header' in lcc2}")
    return vid


def probe_ytdlp(video_id=VOD_MULTI_AUDIO, live_id=None):
    print("\n[yt-dlp formats]")
    import yt_dlp

    url = f"https://www.youtube.com/watch?v={video_id}"
    with yt_dlp.YoutubeDL({"quiet": True, "no_warnings": True, "format": "bestvideo[height<=720]+bestaudio"}) as ydl:
        info = ydl.extract_info(url, download=False)
    print(f"  VOD {video_id}: {info.get('title')!r} duration={info.get('duration')} channel={info.get('channel')!r} channel_id={info.get('channel_id')} view_count={info.get('view_count')} live_status={info.get('live_status')}")
    videos = {}
    audios = {}
    for f in info.get("formats", []):
        if f.get("protocol") != "https":
            # HLS variants (dubbed HLS formats 233-*/234-*)
            if f.get("language") and (f.get("vcodec") == "none" or f.get("acodec") == "none"):
                audios.setdefault((f.get("language"), f.get("language_preference"), f.get("format_note")), []).append(f.get("format_id"))
            continue
        if f.get("vcodec") not in (None, "none"):
            if f.get("height"):
                videos.setdefault(f.get("format_note") or f.get("height"), []).append((f.get("format_id"), f.get("height"), f.get("vcodec"), f.get("fps"), f.get("ext")))
        elif f.get("acodec") not in (None, "none"):
            if not (f.get("format_note") or "").endswith("DRC"):
                audios.setdefault((f.get("language"), f.get("language_preference"), f.get("format_note")), []).append(f.get("format_id"))
    print("  video qualities:", sorted(videos))
    print("  720p formats:", videos.get("720p"))
    print("  audio tracks (language, language_preference, format_note):")
    for k in sorted(audios, key=lambda k: (k[0] or "", str(k[2]))):
        print("   ", k, "->", audios[k][:6], ("…" if len(audios[k]) > 6 else ""))
    print("  subtitles:", list((info.get("subtitles") or {}).keys())[:12], "| automatic_captions:", len(info.get("automatic_captions") or {}))

    # Format selection: 1080p video + Portuguese dub (auto-dubbed)
    with yt_dlp.YoutubeDL({"quiet": True, "no_warnings": True, "format": "bestvideo[height<=1080]+bestaudio[language=pt]"}) as ydl:
        sel = ydl.extract_info(url, download=False)
    rf = sel.get("requested_formats") or []
    print(f"  selector bestvideo[height<=1080]+bestaudio[language=pt] -> format_id={sel.get('format_id')} lang={sel.get('language')} video={rf[0].get('format_id') if rf else None} audio={rf[1].get('format_id') if len(rf) > 1 else None}")
    if len(rf) > 1:
        wait = max((rf[0].get("available_at") or 0) - time.time(), 0)
        print(f"  available_at in {wait:.1f}s (URLs 403 before available_at); http_headers UA={rf[0].get('http_headers', {}).get('User-Agent')!r}")

    if live_id is None:
        try:
            with yt_dlp.YoutubeDL({"quiet": True, "no_warnings": True, "playlist_items": "1"}) as ydl:
                linfo = ydl.extract_info("https://www.youtube.com/@SkyNews/live", download=False)
            live_id = linfo.get("id")
        except Exception:
            live_id = None
    if live_id:
        with yt_dlp.YoutubeDL({"quiet": True, "no_warnings": True}) as ydl:
            lv = ydl.extract_info(f"https://www.youtube.com/watch?v={live_id}", download=False)
        print(f"  LIVE {live_id}: {lv.get('title')!r} is_live={lv.get('is_live')} live_status={lv.get('live_status')}")
        print("  live formats:", [(f.get("format_id"), f.get("height"), f.get("fps"), f.get("vcodec"), f.get("acodec"), f.get("protocol"), f.get("format_note")) for f in lv.get("formats", [])])
        print("  live selected:", lv.get("format_id"), lv.get("protocol"), "url prefix:", short(lv.get("url"), 60))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--section", default="all",
                    choices=["all", "public", "channel", "live", "playback"])
    ap.add_argument("--video", default=VOD_MULTI_AUDIO)
    args = ap.parse_args()
    boot = bootstrap()
    live_ids = None
    if args.section in ("all", "public"):
        live_ids = probe_search(boot)
        probe_home_and_feeds(boot)
        probe_watch(boot, args.video)
    if args.section in ("all", "channel"):
        probe_channel(boot)
    if args.section in ("all", "live"):
        probe_live(boot, live_ids)
    if args.section in ("all", "playback"):
        probe_ytdlp(args.video)


if __name__ == "__main__":
    main()
