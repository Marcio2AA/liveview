# YouTube integration research for LiveView

Date of live probes: **2026-12-20** (America/Sao_Paulo, machine behind IPv6).  
Tooling: `/home/marcio/Opencode/LiveView/.venv/bin/python` (requests 2.34, PySide6, system `yt_dlp` **2026.12.12**), `mpv v0.42.0`.

Companion probe script: [`docs/research/probe_youtube.py`](probe_youtube.py). Run it with:

```bash
/home/marcio/Opencode/LiveView/.venv/bin/python docs/research/probe_youtube.py
# or: --section public|channel|live|playback
```

It performs only **unauthenticated** live calls (plus yt-dlp) and truncates all tokens in its output. No cookie values, visitor data, IPs or personal data are reproduced in this report.

Legend:

- **VERIFIED LIVE** — executed from this machine against YouTube on 2026-12-20 and response inspected.
- **VERIFIED (anonymous only)** — endpoint/behaviour observed without login; the logged-in variant is **NOT VERIFIED**.
- **NOT VERIFIED** — taken from upstream source (yt-dlp 2026.12.12, YouTube.js `main`, Chromium) or public samples; no credentials were used here.

---

## 0. Summary / verification matrix

| Area | Endpoint / method | Status |
|---|---|---|
| Bootstrap ytcfg (API key, WEB client version, STS, visitorData) | `GET https://www.youtube.com/` | **VERIFIED LIVE** |
| Home feed | `POST /youtubei/v1/browse` `browseId: "FEwhat_to_watch"` | **VERIFIED LIVE** (anonymous = empty feed nudge; logged-in feed NOT VERIFIED) |
| Search + pagination + Live filter | `POST /youtubei/v1/search` | **VERIFIED LIVE** |
| Video watch metadata | `POST /youtubei/v1/player` (+ STS) and `/next` | **VERIFIED LIVE** |
| Watch page like state/count | paths inside `/next` | **VERIFIED LIVE** (anonymous = `INDIFFERENT`) |
| Comments (first page) | `POST /next` with continuation token | **VERIFIED LIVE** |
| Channel tabs (Home/Videos/Live/Shorts) | `POST /browse` with `UC…` + tab `params` | **VERIFIED LIVE** |
| Channel About | `POST /browse` with about params | **VERIFIED LIVE** |
| Handle → channelId | `POST /youtubei/v1/navigation/resolve_url` | **VERIFIED LIVE** |
| Subscriptions feed | `browse FEsubscriptions` with auth | **VERIFIED (anonymous only)** |
| Watch Later list + add/remove | `browse VLWL`, `browse/edit_playlist` with auth | **VERIFIED (anonymous only)** + wire format from live renderer |
| Like / dislike mutations | `like/like`, `like/dislike`, `like/removelike` with auth | **NOT VERIFIED** (401 anonymous verified) |
| Logged-in account info | `account/account_menu`, `account/accounts_list` | **NOT VERIFIED** (anonymous responses verified) |
| Live chat bootstrap + polling | `next` → `live_chat/get_live_chat` | **VERIFIED LIVE** |
| Live chat replay | `live_chat/get_live_chat_replay` | **VERIFIED LIVE** |
| Live chat sending | `live_chat/send_message` with auth | **NOT VERIFIED** (401 anonymous verified) |
| Multi-account enumeration | cookies + `POST accounts.google.com/ListAccounts` + `account/account_menu` per `X-Goog-AuthUser` | ListAccounts anonymous shape **VERIFIED LIVE**; multi-account auth **NOT VERIFIED** |
| Playback formats, multi-language audio, speeds, subtitles | yt-dlp Python API + mpv | **VERIFIED LIVE** |

Key surprises vs. older docs:

1. **Channel tab params changed**: current Live tab is `EgdzdHJlYW1z8gYECgJ6AA%3D%3D` (not `EgdsaXZlcw%3D%3D` / `EglzdHJlYW1z…`). Invalid/old params are **silently ignored** and return the channel **Home** tab with HTTP 200.
2. **Current channel About param** is `EgVhYm91dLgBAJIDAPIGBgoCMgBKAA%3D%3D`.
3. **WEB `player` no longer returns direct URLs for VODs** (only `serverAbrStreamingUrl` + SABR formats without `url`). For VOD stream URLs we **must use yt-dlp**. Live `player` responses did include `url` per adaptive format.
4. **WEB `player` requires `playbackContext.contentPlaybackContext.signatureTimestamp`** (STS from ytcfg, currently `20802001`); otherwise playability is `UNPLAYABLE` / "The page needs to be reloaded."
5. **yt-dlp direct URLs are 403 until `format["available_at"]`** (a few seconds in the future). Wait for it before handing URLs to mpv.
6. **yt-dlp generated URLs worked only after `available_at`** and are valid for ~6 h (URL `expire`); re-extract on 403.

---

## 1. Public InnerTube (WEB client)

### 1.1 Bootstrap — values observed live on 2026-12-20

Fetched from `https://www.youtube.com/` HTML (`ytcfg.set({...});` inside a `<script>`):

| ytcfg key | Value observed live |
|---|---|
| `INNERTUBE_API_KEY` | `AIzaSyAO_FJ2SlqU8Q4STEHLGCilw_Y9_11qcW8` |
| `INNERTUBE_CLIENT_NAME` | `WEB` |
| `INNERTUBE_CONTEXT_CLIENT_NAME` | `1` |
| `INNERTUBE_CLIENT_VERSION` / `INNERTUBE_CONTEXT_CLIENT_VERSION` | `2.20261217.11.00` |
| `STS` (signatureTimestamp) | `20802001` |
| `INNERTUBE_API_VERSION` | `v1` |
| `VISITOR_DATA` / `INNERTUBE_CONTEXT.client.visitorData` | opaque token, fetch fresh (not reproduced) |
| `PLAYER_JS_URL` | `/s/player/32ecd6ef/player_es6_tcl.vflset/en_US/base.js` |
| `LIVE_CHAT_BASE_TANGO_CONFIG.apiKey` | `AIzaSyDZNkyC-AtROwMBpLfevIvqYk-Gfi8ZOeo` (used by web live-chat push; **not needed** for `live_chat/get_live_chat`, which accepted the main API key) |
| `LIVE_CHAT_SEND_MESSAGE_ACTION` | `live_chat/watch_page/send` |

> yt-dlp 2026.12.12 hardcodes the WEB fallback client version as `2.20260708.00.00` (older than the live HTML value). Always read `INNERTUBE_CLIENT_VERSION` and `STS` from the HTML `ytcfg` at runtime.

### 1.2 Exact request skeleton

```python
import json, re, time, hashlib, requests

UA = ("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")
s = requests.Session()
s.headers.update({"User-Agent": UA, "Accept-Language": "en-US,en;q=0.9"})

def bootstrap():
    html = s.get("https://www.youtube.com/", timeout=30).text
    cfg = json.loads(re.search(r"ytcfg\.set\((\{.*?\})\);", html).group(1))
    key = cfg["INNERTUBE_API_KEY"]
    cv = cfg["INNERTUBE_CLIENT_VERSION"]
    visitor = cfg.get("VISITOR_DATA") or cfg["INNERTUBE_CONTEXT"]["client"]["visitorData"]
    ctx = {"client": {
        "hl": cfg.get("INNERTUBE_CONTEXT_HL", "en"),
        "gl": cfg.get("INNERTUBE_CONTEXT_GL", "US"),
        "visitorData": visitor,
        "clientName": "WEB",
        "clientVersion": cv,
    }}
    headers = {
        "Content-Type": "application/json",
        "X-YouTube-Client-Name": str(cfg.get("INNERTUBE_CONTEXT_CLIENT_NAME", 1)),  # "1"
        "X-YouTube-Client-Version": cv,
        "X-Goog-Visitor-Id": visitor,
        "Origin": "https://www.youtube.com",
        "Referer": "https://www.youtube.com/",
        "X-Goog-Api-Format-Version": "1",
    }
    return {"key": key, "cv": cv, "ctx": ctx, "headers": headers,
            "sts": int(cfg["STS"]) if cfg.get("STS") else None, "cfg": cfg}

def post(boot, ep, payload, *, referer=None):
    headers = dict(boot["headers"])
    if referer:
        headers["Referer"] = referer
    r = s.post(f"https://www.youtube.com/youtubei/v1/{ep}?key={boot['key']}&prettyPrint=false",
               headers=headers, json={"context": boot["ctx"], **payload}, timeout=30)
    r.raise_for_status()
    return r.json()
```

Exact headers sent by our probes:

```
POST /youtubei/v1/<ep>?key=AIzaSyAO_FJ2SlqU8Q4STEHLGCilw_Y9_11qcW8&prettyPrint=false HTTP/2
Content-Type: application/json
X-YouTube-Client-Name: 1
X-YouTube-Client-Version: 2.20261217.11.00
X-Goog-Visitor-Id: <VISITOR_DATA from ytcfg>
Origin: https://www.youtube.com
Referer: https://www.youtube.com/
X-Goog-Api-Format-Version: 1
User-Agent: Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36
Accept-Language: en-US,en;q=0.9
```

Notes:

- Context: `{"client": {"hl", "gl", "visitorData", "clientName": "WEB", "clientVersion": "<cv>"}}` worked for every endpoint. **Omitting `clientName`/`clientVersion` gave HTTP 400** on `browse` (verify: our first attempt without them returned `{"error": ...}` 400). `remoteHost` is not required; the full `INNERTUBE_CONTEXT` from ytcfg also works.
- `Referer` matters for **`next` on live videos** and **`live_chat/*`**: use `https://www.youtube.com/watch?v=<videoId>`. With a generic `https://www.youtube.com/` referer the `conversationBar` came back empty in one run.
- Params values are URL-safe base64 (may be sent as `%3D`-escaped, e.g. `EgdzdHJlYW1z8gYECgJ6AA%3D%3D`, or with raw `=`; both were accepted).

### 1.3 Ad-hoc normalizers used below

```python
def text_of(node):
    if not node: return ""
    if isinstance(node, str): return node
    if "simpleText" in node: return node["simpleText"]
    if isinstance(node.get("content"), str): return node["content"]
    if "runs" in node: return "".join(r.get("text", "") for r in node["runs"])
    return ""

def best_thumb(thumbs):
    return (thumbs or [{}])[-1].get("url")
```

### 1.4 Home feed — VERIFIED LIVE (anonymous)

```python
d = post(boot, "browse", {"browseId": "FEwhat_to_watch"})
```

- `browseId` is still **`FEwhat_to_watch`** (no params required).
- Anonymous response (logged out): header tab with `richGridRenderer` containing only a `feedNudgeRenderer`:
  - `contents.twoColumnBrowseResultsRenderer.tabs[0].tabRenderer.content.richGridRenderer.contents[0].richSectionRenderer.content.feedNudgeRenderer.title.runs[0].text` = `"Try searching to get started"`.
- Logged-in response is **NOT VERIFIED** here. Expect the same `...richGridRenderer.contents[]` containing `richItemRenderer.content.lockupViewModel` (current web layout) and/or legacy `videoRenderer`; paginate with the trailing `continuationItemRenderer` token (see 1.9). Normalize both:

```python
def normalize_lockup(lv):  # verified against live channel Videos/Live tabs
    md = lv.get("metadata", {}).get("lockupMetadataViewModel", {})
    rows = md.get("metadata", {}).get("contentMetadataViewModel", {}).get("metadataRows", [])
    texts = [p.get("text", {}).get("content", "") for r in rows for p in r.get("metadataParts", [])]
    tv = lv.get("contentImage", {}).get("thumbnailViewModel", {})
    badges = []
    for ov in tv.get("overlays", []):
        b = ov.get("thumbnailBottomOverlayViewModel", {}).get("badges", [])
        badges += [x.get("thumbnailBadgeViewModel", {}) for x in b]
    return {
        "videoId": lv.get("contentId"),
        "contentType": lv.get("contentType"),         # LOCKUP_CONTENT_TYPE_VIDEO
        "title": text_of(md.get("title")),            # title.content
        "metadataTexts": texts,                       # ["4.4M views", "1 day ago"]
        "thumbnail": best_thumb((tv.get("image") or {}).get("sources")),
        "duration": next((b.get("text") for b in badges if b.get("text") not in (None, "LIVE", "UPCOMING")), None),
        "isLive": any(b.get("badgeStyle") == "THUMBNAIL_OVERLAY_BADGE_STYLE_LIVE" for b in badges),
    }
```

`lockupViewModel` field map (verified live):

| Wanted | Path |
|---|---|
| videoId | `lockupViewModel.contentId` (when `contentType == "LOCKUP_CONTENT_TYPE_VIDEO"`) |
| title | `metadata.lockupMetadataViewModel.title.content` |
| thumbnail | `contentImage.thumbnailViewModel.image.sources[-1].url` |
| duration / badges | `contentImage.thumbnailViewModel.overlays[].thumbnailBottomOverlayViewModel.badges[].thumbnailBadgeViewModel.{text,badgeStyle}` (`text` = `"13:41"`, `"LIVE"`; live style `THUMBNAIL_OVERLAY_BADGE_STYLE_LIVE`) |
| views / relative time | `metadata.lockupMetadataViewModel.metadata.contentMetadataViewModel.metadataRows[].metadataParts[].text.content` (e.g. `["4.4M views", "1 day ago"]`) |
| channel id / handle (when present) | metadata part `text.commandRuns[0].onTap.innertubeCommand.browseEndpoint.{browseId,canonicalBaseUrl}` (per yt-dlp `_extract_lockup_view_model`) |
| watch URL | `rendererContext.commandContext.onTap.innertubeCommand.watchEndpoint.videoId` or `commandMetadata.webCommandMetadata.url` (`/watch?v=…`) |

### 1.5 Search — VERIFIED LIVE

```python
d = post(boot, "search", {"query": "multi-language audio youtube"})
# live filter:
d_live = post(boot, "search", {"query": "news", "params": "EgJAAQ%3D%3D"})
# continuation (page 2):
d2 = post(boot, "search", {"continuation": token})
```

- Response path: `contents.twoColumnSearchResultsRenderer.primaryContents.sectionListRenderer.contents[].itemSectionRenderer.contents[]`.
- Video items are `videoRenderer` (also `channelRenderer` for channels; shelves/lockups may appear for other queries).
- `params` filters verified: `EgJAAQ%3D%3D` → **Live** (returned 20 live results, all with `LIVE` badge); `EgIQAQ%3D%3D` → videos (standard type=video filter). Filters are optional.
- Continuation token: last `contents[]` entry of `sectionListRenderer.contents` is a `continuationItemRenderer` (sometimes inside the last `itemSectionRenderer.contents`): `...continuationItemRenderer.continuationEndpoint.continuationCommand.token`.
- Page 2 response: `onResponseReceivedCommands[0].appendContinuationItemsAction.continuationItems[]` (verified, 2 items: items + next continuation).

`videoRenderer` field map (verified live):

| Wanted | Path |
|---|---|
| videoId | `videoRenderer.videoId` |
| title | `videoRenderer.title.runs[0].text` |
| channel name | `videoRenderer.ownerText.runs[0].text` (also `longBylineText`/`shortBylineText`) |
| channel id | `videoRenderer.ownerText.runs[0].navigationEndpoint.browseEndpoint.browseId` |
| channel handle | `...browseEndpoint.canonicalBaseUrl` (`"/@GuideRealmVideos"`) |
| thumbnail | `videoRenderer.thumbnail.thumbnails[-1].url` |
| viewCountText | `videoRenderer.viewCountText.simpleText` (normal VOD) or `viewCountText.runs` (`"512 watching"` for live); `shortViewCountText` also present |
| lengthText | `videoRenderer.lengthText.simpleText` (absent for live) |
| publishedTimeText | `videoRenderer.publishedTimeText.simpleText` (absent for live) |
| isLive | any `videoRenderer.badges[].metadataBadgeRenderer.style == "BADGE_STYLE_TYPE_LIVE_NOW"` (icon `LIVE`, label `"LIVE"`) |
| description snippet | `videoRenderer.detailedMetadataSnippets[0].snippetText.runs` |

### 1.6 Video player metadata — VERIFIED LIVE

```python
def player(boot, video_id):
    return post(boot, "player", {
        "videoId": video_id,
        "contentCheckOk": True,
        "racyCheckOk": True,
        "playbackContext": {"contentPlaybackContext": {"signatureTimestamp": boot["sts"]}},
    }, referer=f"https://www.youtube.com/watch?v={video_id}")
```

- **STS is mandatory** for WEB: with it `playabilityStatus.status == "OK"`; without `playbackContext` the same video returned HTTP 200 with `playabilityStatus.status == "UNPLAYABLE"`, `reason == "The page needs to be reloaded."` (verified). STS is present in the home page ytcfg (`STS = 20802001`) and watch page ytcfg; fallback regex from `PLAYER_JS_URL` base.js: `(?:signatureTimestamp|sts)\s*:\s*(\d{5,8})`.
- Tested VOD `565uU9YEP18` (MKBHD, 820 s, has 6 auto-dubbed tracks + English original):
  - `streamingData.adaptiveFormats` = 58 entries, `streamingData.formats` = 0, **no `url` on any adaptive format**, only `serverAbrStreamingUrl` + `serverAbrStreamingUrl` SABR. So WEB InnerTube `player` is fine for metadata/audio-track discovery, **not for direct VOD stream URLs** — use yt-dlp (section 4).
  - `player` with a live stream (`53SxFKpbKDE`) returned 13 `adaptiveFormats` **with `url`** + `serverAbrStreamingUrl`, `videoDetails.isLive == true`, `isLiveContent == true`, `isLiveDvrEnabled == true`, `microformat.playerMicroformatRenderer.liveBroadcastDetails = {isLiveNow: true, startTimestamp: ...}`, `playabilityStatus.liveStreamability.liveStreamabilityRenderer = {videoId, broadcastId, pollDelayMs: "15000"}`.
- Response field map:

| Wanted | Path |
|---|---|
| playability | `playabilityStatus.status` (`"OK"`, `"UNPLAYABLE"`, `"ERROR"`, …), `playabilityStatus.reason` |
| videoId / title / author / channelId | `videoDetails.videoId`, `.title`, `.author`, `.channelId` |
| length (seconds) | `videoDetails.lengthSeconds` (string; `"0"` for live) |
| view count | `videoDetails.viewCount` (string) |
| isLive / isLiveContent | `videoDetails.isLive`, `videoDetails.isLiveContent` (live: both `true`) |
| thumbnails | `videoDetails.thumbnail.thumbnails[]` (`url,width,height`) |
| publish/upload date | `microformat.playerMicroformatRenderer.publishDate`, `.uploadDate` (ISO 8601) |
| live details | `microformat.playerMicroformatRenderer.liveBroadcastDetails.{isLiveNow,startTimestamp,endTimestamp}` |
| captions | `captions.playerCaptionsTracklistRenderer.captionTracks[].{baseUrl,name.simpleText,languageCode,isTranslatable,vssId}` |
| formats | `streamingData.adaptiveFormats[]`, `streamingData.formats[]` (`itag`, `mimeType`, `bitrate`, `width`, `height`, `fps`, `qualityLabel`, `audioQuality`, `contentLength`, `audioTrack`…) |
| audio track (multi-audio) | `streamingData.adaptiveFormats[].audioTrack = {displayName, id, audioIsDefault}` + opaque `xtags` |
| stream URLs | VOD: `streamingData.serverAbrStreamingUrl` only (SABR); live: per-format `url` present |

Verified audio tracks in WEB `player` for `565uU9YEP18`:

```
ja.3 Japanese default=False
pl.3 Polish default=False
pt.3 Portuguese default=False
ru.3 Russian default=False
tr.3 Turkish default=False
vi.3 Vietnamese default=False
en.4 English original default=True
```

(Captions also offered: `en, en auto-generated, ja, pl, pt, ru, tr, vi`.)

### 1.7 Watch page `next` — VERIFIED LIVE

```python
n = post(boot, "next", {"videoId": video_id},
         referer=f"https://www.youtube.com/watch?v={video_id}")
```

Response root for VOD: `contents.twoColumnWatchNextResults.{results, secondaryResults, autoplay}` (+ `conversationBar` for live/replay). Field map:

| Wanted | Path |
|---|---|
| title | `contents.twoColumnWatchNextResults.results.results.contents[].videoPrimaryInfoRenderer.title.runs[0].text` |
| viewCountText | `...videoPrimaryInfoRenderer.viewCount.videoViewCountRenderer.viewCount.simpleText` (VOD) or `.viewCount.runs` (`"3,255" + " watching now"`, live) |
| isLive (next) | `...videoViewCountRenderer.isLive == true` (live) |
| dateText | `...videoPrimaryInfoRenderer.dateText.simpleText` (`"Dec 18, 2026"`, live: `"Started streaming on …"` / `"Started streaming 10 hours ago"`) |
| relativeDateText | `...videoPrimaryInfoRenderer.relativeDateText.simpleText` (`"1 day ago"`) |
| channel name | `results.contents[].videoSecondaryInfoRenderer.owner.videoOwnerRenderer.title.runs[0].text` |
| channel id | `...owner.videoOwnerRenderer.title.runs[0].navigationEndpoint.browseEndpoint.browseId` |
| channel avatar | `...videoOwnerRenderer.thumbnail.thumbnails[-1].url` |
| subscriberCountText | `...videoOwnerRenderer.subscriberCountText.simpleText` (`"21.5M subscribers"`) |
| description | `videoSecondaryInfoRenderer.attributedDescription.content` |
| like/dislike state | `videoPrimaryInfoRenderer.videoActions.menuRenderer.topLevelButtons[0].segmentedLikeDislikeButtonViewModel.likeButtonViewModel.likeButtonViewModel.likeStatusEntity.likeStatus` (`"INDIFFERENT" | "LIKE" | "DISLIKE"`) |
| like count | `...segmentedLikeDislikeButtonViewModel.likeCountEntity.{likeCountIfIndifferent,expandedLikeCountIfIndifferent,likeCountIfLiked,…}.content` (e.g. `"96,517"`) |
| like/dislike commands | `...segmentedLikeDislikeButtonViewModel.{likeButtonViewModel,dislikeButtonViewModel}.likeButtonViewModel.toggleButtonViewModel.toggleButtonViewModel.{defaultButtonViewModel,toggledButtonViewModel}.buttonViewModel.onTap.serialCommand.commands[].innertubeCommand` |
| related videos | `contents.twoColumnWatchNextResults.secondaryResults.secondaryResults.results[]` → `lockupViewModel` (current) or compactVideoRenderer |
| comments entry | `results.contents[].itemSectionRenderer` with `sectionIdentifier == "comment-item-section"` → `contents[0].continuationItemRenderer.continuationEndpoint.continuationCommand.token` |
| live chat | `contents.twoColumnWatchNextResults.conversationBar.liveChatRenderer` (see 1.10) |

Like command detail observed live (anonymous shows the `signInEndpoint.nextEndpoint` variant, which carries the exact API path/payload):

```jsonc
// like
"commandMetadata": {"webCommandMetadata": {"sendPost": true, "apiUrl": "/youtubei/v1/like/like"}},
"likeEndpoint": {"status": "LIKE", "target": {"videoId": "565uU9YEP18"},
                 "likeParams": "<opaque, per-request base64 protobuf>"}
// dislike -> apiUrl /youtubei/v1/like/dislike, "status": "DISLIKE", "dislikeParams": "..."
// remove -> apiUrl /youtubei/v1/like/removelike, "status": "INDIFFERENT", "removeLikeParams": "..."
```

For live streams, `conversationBar` is either `{"liveChatRenderer": {...}}`, `{"conversationBarRenderer": {"availabilityMessage": {"messageRenderer": {"text": {"runs": [{"text": "Chat is disabled for this live stream."}]}}}}}` (seen on Sky News, DW, ABC News), or `{}` (seen on some streams). For VODs with chat replay, `liveChatRenderer` has `isReplay: true`.

### 1.8 Channel page — VERIFIED LIVE

Every channel request is `POST /youtubei/v1/browse` with `{"browseId": "UC…", "params": "…"}`.

Current tab params (verified live on `@mkbhd` / `UCBJycsmduvYEL83R_U4JriQ`):

| Tab | `params` | Live browse result |
|---|---|---|
| Home (`/featured`) | omitted, or `EghmZWF0dXJlZPIGBAoCMgA%3D` | selected Home; shelves (`shelfRenderer`, `shortsLockupViewModel`) |
| **Videos** | `EgZ2aWRlb3PyBgQKAjoA` | selected Videos; 30 `lockupViewModel` cards + continuation |
| **Shorts** | `EgZzaG9ydHPyBgUKA5oBAA%3D%3D` | selected Shorts; 48 `shortsLockupViewModel` |
| **Live** | `EgdzdHJlYW1z8gYECgJ6AA%3D%3D` | selected Live; 5 `lockupViewModel` (streams/live) |
| **About** | `EgVhYm91dLgBAJIDAPIGBgoCMgBKAA%3D%3D` | `aboutChannelViewModel` (see below) |
| Playlists | `EglwbGF5bGlzdHPyBgoKCEIGCgIQaCIA` | read from live channel page tab endpoint (not individually browsed) |
| Posts | `EgVwb3N0c_IGBAoCSgA%3D` | read from live channel page tab endpoint |
| Shows | `EgVzaG93c_IGBAoCYgA%3D` | read from live channel page tab endpoint |
| Store | `EgVzdG9yZfIGBAoCGgA%3D` | read from live channel page tab endpoint |
| Search-in-channel | `EgZzZWFyY2jyBgQKAloA` | takes extra `query` field |

**Old params returned Home, not Live** (verified):

```
browse params=EgdsaXZlcw%3D%3D        -> selected tab "Home" (HTTP 200)
browse params=EglzdHJlYW1z8gYECgJ6AA%3D%3D -> selected tab "Home" (HTTP 200)
```

So do not trust HTTP 200 alone — check `selected` tab or expected renderers. (The user examples `EgdsaXZlcw…`/`EglzdHJlYW1z…` are stale; current `Live` is `EgdzdHJlYW1z8gYECgJ6AA%3D%3D`.)

Handle → channelId — **VERIFIED LIVE**:

```python
d = post(boot, "navigation/resolve_url", {"url": "https://www.youtube.com/@mkbhd"})
channel_id = d["endpoint"]["browseEndpoint"]["browseId"]   # "UCBJycsmduvYEL83R_U4JriQ"
# watch URL -> endpoint.watchEndpoint.videoId
# playlist URL -> endpoint.browseEndpoint.browseId == "VL<playlistId>"
```

Channel header (from any channel `browse` response):

```text
metadata.channelMetadataRenderer.title                      -> "Marques Brownlee"
metadata.channelMetadataRenderer.externalId                 -> "UCBJycsmduvYEL83R_U4JriQ"
metadata.channelMetadataRenderer.description / keywords
metadata.channelMetadataRenderer.vanityChannelUrl           -> "http://www.youtube.com/@mkbhd"
metadata.channelMetadataRenderer.avatar.thumbnails[-1].url  -> 900px avatar
header.pageHeaderRenderer.pageTitle                         -> "Marques Brownlee"
header.pageHeaderRenderer.content.pageHeaderViewModel.metadata.contentMetadataViewModel.metadataRows[0].metadataParts[0].text.content -> "@mkbhd"
...metadataRows[1].metadataParts[0].text.content            -> "21.5M subscribers"
...metadataRows[1].metadataParts[1].text.content            -> "1.8K videos"
header.pageHeaderRenderer.content.pageHeaderViewModel.image.decoratedAvatarViewModel.avatar.avatarViewModel.image.sources[-1].url
```

Videos/Live tab items: `contents.twoColumnBrowseResultsRenderer.tabs[].tabRenderer.content.richGridRenderer.contents[]` → `richItemRenderer.content.lockupViewModel`; continuation is the trailing `continuationItemRenderer.continuationEndpoint.continuationCommand.token`; next page request is `browse` with `{"context": ctx, "continuation": token}` and response items are under `onResponseReceivedActions[0].appendContinuationItemsAction.continuationItems[]` (**VERIFIED LIVE**, 31 items returned).

Shorts items: `shortsLockupViewModel` with `entityId` `"shorts-shelf-item-<videoId>"`, `onTap.innertubeCommand.commandMetadata.webCommandMetadata.url` = `"/shorts/<videoId>"` (and `reelWatchEndpoint.videoId`), `overlayMetadata.primaryText.content` (title), `overlayMetadata.secondaryText.content` (views), `accessibilityText` (`"title, 2.1 million views - play Short"`).

Channel About (**VERIFIED LIVE**):

```text
POST /youtubei/v1/browse {"context": ctx, "browseId": channel_id, "params": "EgVhYm91dLgBAJIDAPIGBgoCMgBKAA%3D%3D"}
onResponseReceivedEndpoints[0].showEngagementPanelEndpoint.engagementPanel.engagementPanelSectionListRenderer.content.sectionListRenderer.contents[0].itemSectionRenderer.contents[0].aboutChannelRenderer.metadata.aboutChannelViewModel
  .description, .country, .subscriberCountText, .viewCountText,
  .joinedDateText.content ("Joined Mar 21, 2008"), .videoCountText,
  .canonicalChannelUrl ("http://www.youtube.com/@mkbhd"), .channelId,
  .links[] (channelExternalLinkViewModel)
```

(Same payload is embedded in `GET https://www.youtube.com/@mkbhd/about` HTML `ytInitialData.onResponseReceivedEndpoints[0]…`.)

### 1.9 Pagination / comments — VERIFIED LIVE

- **Search**: `POST /search {"context", "continuation": token}` → `onResponseReceivedCommands[0].appendContinuationItemsAction.continuationItems[]`.
- **Browse (channel/home/playlist)**: `POST /browse {"context", "continuation": token}` → `onResponseReceivedActions[0].appendContinuationItemsAction.continuationItems[]`.
- **Comments**: take `next` continuation (1.7), `POST /next {"context", "continuation": token}` with watch `Referer`:
  - Response 1 (`reloadContinuationItemsCommand`): `onResponseReceivedEndpoints[].reloadContinuationItemsCommand.continuationItems[]` containing `commentThreadRenderer` (20 threads observed). Each thread's `commentViewModel.commentViewModel.commentKey` references a payload:
  - `frameworkUpdates.entityBatchUpdate.mutations[].payload.commentEntityPayload` with matching `key`:
    - `properties.commentId`, `properties.content.content`, `properties.publishedTime`, `author.displayName`, `author.channelId`, `author.avatarThumbnailUrl`, `author.isVerified`, `toolbar.likeCountLiked`, `toolbar.replyCount`, `toolbar.likeCountLiked`.
  - Replies: `commentThreadRenderer.replies.commentRepliesRenderer.contents[0].continuationItemRenderer.continuationEndpoint.continuationCommand.token` → same `next` endpoint.
  - Next page: trailing `continuationItemRenderer` token → `next` → `onResponseReceivedEndpoints[0].appendContinuationItemsAction.continuationItems[]` (verified).

### 1.10 Live chat — VERIFIED LIVE (anonymous read)

Bootstrap from watch `next` (with `Referer: https://www.youtube.com/watch?v=<id>`):

```python
n = post(boot, "next", {"videoId": vid}, referer=f"https://www.youtube.com/watch?v={vid}")
lcr = n["contents"]["twoColumnWatchNextResults"]["conversationBar"]["liveChatRenderer"]
cont = lcr["continuations"][0]["reloadContinuationData"]["continuation"]
```

- `lcr` keys observed: `continuations`, `header`, `trackingParams`, `clientMessages`, `initialDisplayState`, `showButton` (live); for VOD replay it also has `isReplay: true`.
- `header.liveChatHeaderRenderer.viewSelector.sortFilterSubMenuRenderer.subMenuItems[]` has two entries: `"Top chat"` (`selected: true`) and `"Live chat"`; each has `continuation.reloadContinuationData.continuation` to switch filter. The initial `continuations[0]` is the default (Top chat).
- Poll (live):

```python
c = post(boot, "live_chat/get_live_chat", {"continuation": cont},
         referer=f"https://www.youtube.com/watch?v={vid}")
```

Response shape:

```text
responseContext
continuationContents.liveChatContinuation
  .actions[]                                  // 77 actions in first poll
  .continuations[0].invalidationContinuationData = {
       invalidationId: {objectSource: 1056, objectId: "chat~<vid>" base64, topic: "chat~<vid>", subscribeToGcmTopics: true, protoCreationTimestampMs},
       timeoutMs: 10000,
       continuation: "<next token>" }
  .header                                      // only on first response
  .itemList, .ticker, .clientMessages, ...
```

- Next poll: POST `live_chat/get_live_chat` with the new continuation (body `{"context": ctx, "continuation": token}`). We polled after 2 s: HTTP 200, `continuationContents.liveChatContinuation.actions == []`, `header` absent, new continuation returned. Respect `timeoutMs` (10000 ms) between polls; on error back off.
- **VOD chat replay**: `next` gives `liveChatRenderer` with `isReplay: true`; POST `live_chat/get_live_chat_replay` with `{"context", "continuation"}` (plain `get_live_chat` returns HTTP 400 for replay token). Response actions are `replayChatItemAction`:

```text
actions[].replayChatItemAction = {
  videoOffsetTimeMsec: "0",
  actions: [ { addChatItemAction: { item: { liveChatTextMessageRenderer | liveChatViewerEngagementMessageRenderer | … } } } ]
}
continuations[0].liveChatReplayContinuationData = {timeUntilLastMessageMsec: 5000, continuation: "..."}
continuations[1].playerSeekContinuationData     = {continuation: "..."}
```

Action / item kinds seen live:

| Kind | Seen live? | Fields (live-observed) |
|---|---|---|
| `addBannerToLiveChatCommand` | yes | pinned banner (`bannerRenderer.liveChatBannerRenderer`) |
| `addChatItemAction.item.liveChatTextMessageRenderer` | yes | `id`, `timestampUsec`, `authorName.simpleText`, `authorExternalChannelId`, `authorPhoto.thumbnails[]`, `message.runs[]` (`{text}` or `{emoji:{emojiId,shortcuts,image.thumbnails,isCustomEmoji?}}`), `authorBadges[].liveChatAuthorBadgeRenderer.{icon.iconType,tooltip}`, `contextMenuEndpoint.liveChatItemContextMenuEndpoint.params` |
| `addChatItemAction.item.liveChatPlaceholderItemRenderer` | yes | `id`, `timestampUsec` (no content) |
| `addChatItemAction.item.liveChatViewerEngagementMessageRenderer` | yes | `id`, `timestampUsec`, `icon.iconType`, `message.runs`, `actionButton` (e.g. "Subscribers-only mode…") |
| `addChatItemAction.item.giftMessageViewModel` | yes (Lofi Girl live) | `id`, `text.content` ("sent Gold coin"), `authorName.content`, `authorAvatar.avatarViewModel.image.sources` — **new 2026 layout** |
| `removeChatItemAction` | yes | `{targetItemId}` (moderator removal; match against message `id`) |
| `addChatItemAction.item.liveChatPaidMessageRenderer` (Super Chat) | **NOT VERIFIED** | per YouTube.js: `id`, `timestampUsec`, `authorName`, `authorPhoto`, `purchaseAmountText`, `message`, `headerBackgroundColor`, `headerTextColor`, `bodyBackgroundColor`, `bodyTextColor`, `authorNameTextColor`, `contextMenuEndpoint`, `timestampColor`, `headerOverlayImage?`, `lowerBumper?`, `creatorHeartButton?`, `isV2Style`, `replyButton?` |
| `addChatItemAction.item.liveChatMembershipItemRenderer` | **NOT VERIFIED** | per YouTube.js: `id`, `timestampUsec`, `headerPrimaryText?`, `headerSubtext`, `message?`, `authorName`, `authorPhoto`, `authorBadges`, `contextMenuEndpoint` |
| `liveChatPaidStickerRenderer`, `liveChatSponsorshipsGiftPurchaseAnnouncementRenderer`, `liveChatSponsorshipsGiftRedemptionAnnouncementRenderer`, `liveChatAutoModMessageRenderer`, `liveChatModeChangeMessageRenderer` | **NOT VERIFIED** | YouTube.js `livechat/items/*` |
| `markChatItemsByAuthorAsDeletedAction` | **NOT VERIFIED** | YouTube.js: `{externalChannelId, deletedStateMessage}` (delete all messages by author) |
| `markChatItemAsDeletedAction` | **NOT VERIFIED** | YouTube.js: `{targetItemId, deletedStateMessage}` |
| `replaceChatItemAction`, `addLiveChatTickerItemAction`, `removeBannerForLiveChatCommand` | **NOT VERIFIED** | YouTube.js `livechat/*` |
| `showLiveChatActionPanelAction`, `updateLiveChatPollAction`, `closeLiveChatActionPanelAction` | **VERIFIED LIVE** (anônimo) | ver §1.11 |

Renderer ownership on the client: keep a dict `id -> {authorChannelId, ...}` from `addChatItemAction` so `removeChatItemAction.targetItemId` and `markChatItemsByAuthorAsDeletedAction.externalChannelId` can delete the right rows.

Sending a chat message with web cookies — **NOT VERIFIED** (anonymous call returned **HTTP 401** `{"error":{"code":401,"message":"You must be signed in to perform this operation.","status":"UNAUTHENTICATED"}}`, which confirms the endpoint path):

Per YouTube.js `src/parser/youtube/LiveChat.ts` (`sendMessage`) and `protos/misc/params.proto`:

```text
POST /youtubei/v1/live_chat/send_message?key=<KEY>&prettyPrint=false
body:
{
  "context": <WEB ctx with cookies/auth headers>,
  "richMessage": {"textSegments": [{"text": "<message>"}]},
  "clientMessageId": "<uuid4>",
  "params": "<base64(encodeURIComponent(base64(protobuf LiveMessageParams)))>"
}
```

`LiveMessageParams` protobuf (fields): message `Params { Ids ids = 5 }`, `Params { string channel_id = 1; string video_id = 2; }`, outer `params = 1`, `number_0 = 2` (set to **1**), `number_1 = 3` (set to **4** by YouTube.js). Encoding helper:

```python
import base64, urllib.parse, uuid

def varint(n):
    out = b""
    while True:
        b = n & 0x7F; n >>= 7
        out += bytes([b | 0x80]) if n else bytes([b])
        if not n: return out

def pb_field(num, data): return varint((num << 3) | 2) + varint(len(data)) + data
def pb_varint(num, val): return varint((num << 3) | 0) + varint(val)

def live_message_params(video_id, channel_id):
    ids = pb_field(1, channel_id.encode()) + pb_field(2, video_id.encode())
    msg = pb_field(1, pb_field(5, ids)) + pb_varint(2, 1) + pb_varint(3, 4)
    inner = base64.b64encode(msg).decode()
    return base64.b64encode(urllib.parse.quote(inner, safe="").encode()).decode()
```

Response: `actions[]` with `addChatItemAction` (the sent message; note newer web UI may answer with `dimChatItemAction` on refusal, and `runAttestationCommand` if a BotGuard attestation is demanded). Requires signed-in cookies + SAPISIDHASH headers; may fail for subscribers-only / slow mode / blocked users. Treat as best-effort with clear error surfacing.

**Eco da própria mensagem (VERIFIED LIVE, anônimo):** o chat devolve as mensagens do *próprio* usuário como `addChatItemAction.item.liveChatTextMessageRenderer` com `message: {"runs": [...]}` (o mesmo formato das demais). O servidor pode ecoar com um `clientMessageId` diferente do enviado — casar também pelo texto normalizado. Em `send_message` a resposta de sucesso traz `actions[].addChatItemAction.item.liveChatTextMessageRenderer.id`; validar a recusa pelos **dicionários** (`dimChatItemAction`, `runAttestationCommand`, `error`), nunca por `json.dumps` (textos com acento viram `\u00e3`).

### 1.11 Enquetes no chat ao vivo — VERIFIED LIVE (anônimo; leitura)

Observado numa live com enquete (`PQYryideCls`, 2026-12-21). A enquete chega pelo poll de `live_chat/get_live_chat` em **três ações**:

| Ação | Quando | Forma observada |
|---|---|---|
| `showLiveChatActionPanelAction` | enquete aberta | `panelToShow.liveChatActionPanelRenderer.contents.pollRenderer` com `liveChatPollId`, `header.pollHeaderRenderer.{pollQuestion.runs, metadataText.runs ("@autor • há 40 min. • 0 votos"), liveChatPollType: "LIVE_CHAT_POLL_TYPE_CREATOR", thumbnail}` e `choices[].{text.runs (texto + emoji), selected, voteRatio (0..1), votePercentage.simpleText ("57%"), signinEndpoint}` |
| `updateLiveChatPollAction` | a cada ~2 s enquanto há enquete | `pollToUpdate.pollRenderer` com `choices` (percentuais, `voteRatio`, `selected`) e `header` **sem** a pergunta (só `metadataText`); fundir com o estado anterior |
| `closeLiveChatActionPanelAction` | enquete encerrada/substituída | `targetPanelId: "live-chat-action-panel"` (ou o `id` do painel) |
| outro `showLiveChatActionPanelAction` | outro painel ocupou o lugar | `contents` sem `pollRenderer` ⇒ a enquete anterior acabou |

- O `liveChatPollId` (ex.: `ChwKGkNNZl9fZXZBNVpnREZaMlJMUWtkUTVveUx3`) é um base64 de `{field 1: "CMf__evA5ZgDFZ2RLQkdQ5oyLw"}`; não mudar entre abertura/atualização.
- `frameworkUpdates.entityBatchUpdate.mutations[].payload.liveChatPollStateEntity` repete o estado: `metadataText.runs` ("@autor • há 41 min. • 5 votos"), `pollChoiceStates[{key: índice, value: {voteRatio, votePercentage.runs}}]`. Não traz o id da enquete: aplicar só à enquete aberta.
- Emoji das opções: o run do emoji vem como `{"emoji": {"emojiId": "1f534", "shortcuts": [":red_circle:"], "image": {"thumbnails": [...]}}}`; o símbolo visível está em `shortcuts[0]` (ex.: "🔴").
- **Voto (VERIFIED ao vivo com conta logada, leitura; sem enviar voto):** com login, cada `choices[]` traz `selectServiceEndpoint` **no lugar de** `signinEndpoint`:
  ```jsonc
  "selectServiceEndpoint": {
    "clickTrackingParams": "…",
    "commandMetadata": {"webCommandMetadata": {"sendPost": true, "apiUrl": "/youtubei/v1/live_chat/send_live_chat_vote"}},
    "sendLiveChatVoteEndpoint": {"params": "<params gerado pelo YouTube>"}
  }
  ```
  e **não** traz `voteRatio`/`votePercentage` (os percentuais chegam em `frameworkUpdates.liveChatPollStateEntity`). O request é `POST /youtubei/v1/live_chat/send_live_chat_vote` com `{"context": ctx, "params": <o params da opção>}` + cookies/SAPISIDHASH. O `params` é `base64(urlencode(base64(protobuf)))` com: `field 1 = {field 5: {field 1: channel_id, field 2: video_id}}`, `field 2 = base64decode(liveChatPollId)`, `field 4 = {field 1: varint índice}` (índice 0 = mensagem vazia), `field 5 = {field 1: channel_id}`, `field 6 = 1`, `field 7 = 4`, `field 8 = 0`, `field 9 = token opaco da enquete` (27 bytes aleatórios, só vem do servidor). **Usar sempre o `params` que veio na opção**: um params montado localmente (sem o field 9 e com outra estrutura) é recusado com **HTTP 400** — foi o bug da 0.8.6. O `updateLiveChatPollAction` não repete o `selectServiceEndpoint`: guardar o params da abertura junto da opção. Depois de votar, reler `next` → `get_live_chat` para o estado com `selected: true`.
- Existe ainda `pollRenderer` dentro de `/next` (painel "Enquetes" da página de vídeo): mesma forma, `choices[]` com `voteRatio`/`votePercentage` e `header.pollHeaderRenderer.pollQuestion`, `liveChatPollId` no topo.

### 1.12 Registro no histórico (beacon de videostats) — VERIFIED (anônimo; o registro na conta depende de cookies)

O histórico do YouTube (`browse FEhistory`) só recebe vídeos assistidos quando o player manda os sinais de **videostats**; tocar via yt-dlp + mpv não registra nada. O `player` (Web) devolve `playbackTracking`:

```text
videostatsPlaybackUrl  https://s.youtube.com/api/stats/playback?cl=…&docid=<id>&len=<s>&plid=…&of=…
videostatsWatchtimeUrl https://s.youtube.com/api/stats/watchtime?…
atrUrl                 https://s.youtube.com/api/stats/atr?c=WEB&docid=<id>&len=214&plid=…&ver=2&vm=…
```

- Trocar `s.youtube.com` por **`www.youtube.com`** (204 = aceito, anônimo VERIFIED LIVE); o site envia **POST** `application/x-www-form-urlencoded` com `ver=2&c=WEB&cver=<ytcfg>&cpn=<16 chars>&docid&el=detailpage&ns=yt&len&…`, mais `Content-Type`, `Origin`/`Referer: https://www.youtube.com/`.
- Para registrar na **conta**: mesmos headers do InnerTube autenticado (`Cookie` + `Authorization: SAPISIDHASH …` + `X-Goog-AuthUser`/`X-Goog-PageId`). ⚠️ NOT VERIFIED com login real.
- Parâmetros observados no site: `playback` no início (`pbt/bt/et/rt/ve=2/state=playing`), `watchtime` a cada ~15–30 s (`st` = último progresso enviado, `et` = atual, `state=playing|paused`, `final=0`) e `watchtime` final (`final=1, state=ended`) ao fechar/concluir. Em vídeos com `atrUrl`, o `/api/stats/atr` vem junto do `playback`.
- `FEhistory` pode levar alguns segundos para listar o vídeo recém-assistido: recarregar após alguns segundos e manter no topo a entrada otimista local até o servidor devolver.

---

## 2. Auth with browser cookies (no OAuth app)

Everything in this section that mutates state or requires login is **NOT VERIFIED LIVE** (no credentials were used). Request shapes come from yt-dlp 2026.12.12, YouTube.js, and live anonymous responses.

### 2.1 Cookies needed

Cookie **names** observed locally in the read-only browser DBs (only names inspected, values never printed):

- `~/.config/mozilla/firefox/qlozw4dp.default-release/cookies.sqlite`
- `~/.var/app/app.zen_browser.zen/.zen/i8pbxh8l.Default (release)/cookies.sqlite`

Both profiles are Firefox-schema (`moz_cookies`), and both had the same relevant cookie families:

**`.youtube.com`** (these are the ones `www.youtube.com` actually receives; use these for YouTube InnerTube):

```
LOGIN_INFO, SAPISID, __Secure-1PAPISID, __Secure-3PAPISID,
SID, HSID, SSID, APISID,
__Secure-1PSID, __Secure-3PSID, SIDCC,
__Secure-1PSIDCC, __Secure-3PSIDCC, __Secure-1PSIDTS, __Secure-3PSIDTS,
PREF, CONSISTENCY, VISITOR_INFO1_LIVE, VISITOR_PRIVACY_METADATA,
__Secure-YNID, __Secure-ROLLOUT_TOKEN, ST-* (per-request tokens)
```

**`.google.com`** (for accounts.google.com / ListAccounts; browser sends these to Google origins):

```
SID, HSID, SSID, APISID, SAPISID,
__Secure-1PAPISID, __Secure-3PAPISID,
__Secure-1PSID, __Secure-3PSID, SIDCC,
__Secure-1PSIDCC, __Secure-3PSIDCC, __Secure-1PSIDTS, __Secure-3PSIDTS,
NID, AEC, SEARCH_SAMESITE, SNID, __Secure-BUCKET, __Secure-STRP
```

**`accounts.google.com`**: `LSID`, `ACCOUNT_CHOOSER`, `OTZ`, `__Host-1PLSID`, `__Host-3PLSID`, `__Host-GAPS` (Zen also had `LSOLH`).

Minimum for YouTube InnerTube auth (as used by yt-dlp `_has_auth_cookies`): **`LOGIN_INFO` + (`SAPISID` or `__Secure-3PAPISID`) on `.youtube.com`**. In practice send the whole `.youtube.com` jar: `SID/HSID/SSID/APISID/__Secure-*PSID*` identify the session, and `SAPISID`/`__Secure-1PAPISID`/`__Secure-3PAPISID` sign requests. For `accounts.google.com/ListAccounts`, send the `.google.com` + `accounts.google.com` jar.

Notes:

- `SAPISID` is **not HttpOnly** (YouTube's own JS hashes it), so both Firefox and Chromium expose it. Firefox/Zen store `value` in plaintext; Chromium stores `encrypted_value` (OSCrypt v10/v11, keyring) — LiveView's existing `liveview/browsers.py::find_cookie_hits()` already reads both engines (temporary SQLite copy, never the live DB, includes Zen Flatpak paths, decrypts Chromium via keyring). Reuse it with domains `("youtube.com", "google.com")` and include `accounts.google.com` host-only rows.
- **Cookies rotate**: `__Secure-1PSIDTS`, `__Secure-3PSIDTS`, `SIDCC` and friends rotate every few minutes; yt-dlp warns when exported cookies were rotated/cleared by the browser. Since LiveView reads the browser DB directly, re-read cookies on each validation/login and on HTTP 401/403; do not persist cookie values long-term, never log them.
- The existing app's `auth.LoginDialog` docstring already anticipates YouTube multi-account (`choose_among_multiple=True`).

### 2.2 SAPISIDHASH `Authorization` header — exact formula

From yt-dlp `_base.py` (`_get_sid_cookies`, `_make_sid_authorization`, `_get_sid_authorization_header`):

- Hash cookie selection:
  - `SAPISIDHASH` uses `SAPISID`; **falls back to `__Secure-3PAPISID`** only if `SAPISID` is missing.
  - `SAPISID1PHASH` uses `__Secure-1PAPISID` (if present).
  - `SAPISID3PHASH` uses `__Secure-3PAPISID` (if present).
- Origin is `https://www.youtube.com` (no trailing slash) for YouTube requests.
- Standard form: `SAPISIDHASH <ts>_<sha1("<ts> <SAPISID> https://www.youtube.com")>` (ts = Unix seconds).
- If `user_session_id` is present (secondary/brand channel `DATASYNC_ID` format `delegated||user_session_id`): hash input becomes `"<user_session_id> <ts> <SAPISID> https://www.youtube.com"` and the header token becomes `<ts>_<hash>_<user_session_id>` (yt-dlp `additional_parts={"u": user_session_id}`).
- yt-dlp joins all available schemes with single spaces in one `Authorization` header, e.g.:

```
Authorization: SAPISIDHASH 1797800000_<hex> SAPISID1PHASH 1797800000_<hex> SAPISID3PHASH 1797800000_<hex>
```

```python
import hashlib, time

def sapisid_auth_header(sapisid, papisid_1p=None, papisid_3p=None,
                        origin="https://www.youtube.com", user_session_id=None):
    ts = str(round(time.time()))
    def token(scheme, sid):
        parts = []
        if user_session_id:
            parts.append(user_session_id)
        parts += [ts, sid, origin]
        digest = hashlib.sha1(" ".join(parts).encode()).hexdigest()
        return f"{scheme} {ts}_{digest}" + (f"_{user_session_id}" if user_session_id else "")
    out = []
    if sapisid:      out.append(token("SAPISIDHASH", sapisid))
    if papisid_1p:   out.append(token("SAPISID1PHASH", papisid_1p))
    if papisid_3p:   out.append(token("SAPISID3PHASH", papisid_3p))
    return " ".join(out) if out else None
```

### 2.3 Full authenticated request headers

```
POST /youtubei/v1/<ep>?key=<KEY>&prettyPrint=false
Content-Type: application/json
Cookie: <all .youtube.com cookies, "k=v; k2=v2">
Authorization: SAPISIDHASH <ts>_<hex> [SAPISID1PHASH … SAPISID3PHASH …]
X-Origin: https://www.youtube.com
Origin: https://www.youtube.com
X-Goog-AuthUser: <N>                         # account index (authuser), e.g. 0, 1, 2
X-Goog-Visitor-Id: <VISITOR_DATA>
X-Goog-Api-Format-Version: 1
X-YouTube-Client-Name: 1
X-YouTube-Client-Version: 2.20261217.11.00
X-Goog-PageId: <delegated_session_id>        # ONLY for a brand/secondary channel
X-Youtube-Bootstrap-Logged-In: true          # yt-dlp sends when ytcfg LOGGED_IN is true
User-Agent: <same desktop UA as the HTML fetch>
Accept-Language: en-US,en;q=0.9
```

Also fetch `GET https://www.youtube.com/` with the cookies to get a logged-in `ytcfg`. Useful logged-in ytcfg fields (consumed by yt-dlp; not observed live here): `LOGGED_IN: true`, `SESSION_INDEX` (string/int index of the currently selected account = `X-Goog-AuthUser`), `DELEGATED_SESSION_ID` (brand channel page id), `USER_SESSION_ID`, `DATASYNC_ID` (`"user_session_id||"` for primary channel, `"delegated_session_id||user_session_id"` for brand/secondary). `INNERTUBE_CONTEXT.user` may include `onBehalfOfUser`.

### 2.4 Subscriptions feed (f) — NOT VERIFIED with auth

```text
POST /youtubei/v1/browse
{"context": <auth ctx>, "browseId": "FEsubscriptions"}
(+ optional "params" for filters; none needed for default)
```

- Anonymous response **VERIFIED**: HTTP 200, `contents.twoColumnBrowseResultsRenderer.tabs[0].tabRenderer.content.sectionListRenderer.contents[0].itemSectionRenderer.contents[0].backgroundPromoRenderer` with `title.runs[0].text == "Don’t miss new videos"` and body "Sign in to see updates from your favorite YouTube channels"; `responseContext.serviceTrackingParams` has `logged_in=0`. Use this to detect invalid/expired cookies.
- Signed-in expectation (from yt-dlp `_tab.py` feed handling): `...tabRenderer.content.richGridRenderer.contents[]` with `richItemRenderer.content.{lockupViewModel|videoRenderer}` (same normalizers as Home), plus `continuationItemRenderer` token → `browse {"continuation": token}` → `onResponseReceivedActions[].appendContinuationItemsAction.continuationItems[]`. The `/guide` endpoint (`POST /youtubei/v1/guide {"context"}`) returns the left-nav subscriptions (`items[].guideSectionRenderer.items[]`), also auth-dependent.

### 2.5 Watch Later (g) — list + edit — anonymous verified, mutations NOT VERIFIED

List:

```text
POST /youtubei/v1/browse
{"context": <auth ctx>, "browseId": "VLWL"}
```

- Anonymous **VERIFIED**: HTTP 200, `alerts[0].alertRenderer.{type: "ERROR", text.runs[0].text: "The playlist does not exist."}` (so `VLWL` only exists for the logged-in user).
- Signed-in expectation (from yt-dlp `_tab.py` playlist handling and public samples): playlist header + `contents.twoColumnBrowseResultsRenderer.tabs[0].tabRenderer.content.sectionListRenderer.contents[].itemSectionRenderer.contents[]` → `playlistVideoListRenderer.contents[]` with `playlistVideoRenderer` (fields `videoId`, `title`, `index`, `setVideoId`, `lengthText`, `navigationEndpoint…`), or newer `lockupViewModel`/`richItemRenderer`; continuation token in trailing `continuationItemRenderer` (browse with `continuation`). **Path NOT LIVE VERIFIED for WL.**

Add / remove — exact commands **VERIFIED live from YouTube's own search renderer** (`videoRenderer.thumbnailOverlays[].thumbnailOverlayToggleButtonRenderer.{untoggledServiceEndpoint,toggledServiceEndpoint}.playlistEditEndpoint`):

```jsonc
// ADD to Watch Later  (POST /youtubei/v1/browse/edit_playlist)
{
  "context": { ... },
  "playlistId": "WL",
  "actions": [{"action": "ACTION_ADD_VIDEO", "addedVideoId": "<VIDEO_ID>"}]
}

// REMOVE from Watch Later (current WEB renderer, Dec 2026)
{
  "context": { ... },
  "playlistId": "WL",
  "actions": [{"action": "ACTION_REMOVE_VIDEO_BY_VIDEO_ID", "removedVideoId": "<VIDEO_ID>"}]
}
```

- No `params` field was present in YouTube's own `playlistEditEndpoint` for WL.
- Alternative remove action from YouTube.js `PlaylistManager.removeVideos()`: `{"action": "ACTION_REMOVE_VIDEO", "setVideoId": "<setVideoId>"}` (needs the per-entry `setVideoId` from the WL playlist listing). Prefer the newer `ACTION_REMOVE_VIDEO_BY_VIDEO_ID` seen live in the web client.
- Anonymous call to `browse/edit_playlist` with the add payload **VERIFIED**: HTTP 200, `{"status": "STATUS_FAILED", "actions": [{"openPopupAction": {"popup": {"modalWithTitleAndButtonRenderer": {…"Sign in to add this video to a playlist."…}}}}]}`. Check `status == "STATUS_SUCCEEDED"` on success (expected; success status not live-verified). Success responses include `actions` with playlist edit results and `frameworkUpdates` entity updates.

### 2.6 Like / dislike (h) — state verified, mutations NOT VERIFIED

- Read state from `next` (1.7): `likeStatusEntity.likeStatus` (`INDIFFERENT`/`LIKE`/`DISLIKE`); counts from `likeCountEntity` (`expandedLikeCountIfIndifferent` etc.). Verified on anonymous response (`INDIFFERENT`, `96,517`).
- Mutations — three endpoints (all **401 UNAUTHENTICATED** anonymous, **VERIFIED** error shape; success **NOT VERIFIED**):

```text
POST /youtubei/v1/like/like        body {"context": ctx, "target": {"videoId": "<ID>"}}   # set LIKE
POST /youtubei/v1/like/dislike     body {"context": ctx, "target": {"videoId": "<ID>"}}   # set DISLIKE
POST /youtubei/v1/like/removelike  body {"context": ctx, "target": {"videoId": "<ID>"}}   # clear rating (works for both like and dislike)
```

- The web next response also provides per-request `params` values (`likeParams`, `dislikeParams`, `removeLikeParams`); YouTube's own `likeEndpoint` commands include them as top-level `"params"` in the request body (YouTube.js `LikeEndpoint.buildRequest()`). They are optional in other clients: YouTube.js `InteractionManager.like()/dislike()/removeRating()` calls the same endpoints with only `target` (using the TV client, no params); OpenCLI's `unlike.js` uses WEB + cookies + `target` only (no params). Recommended: use `{context, target}`; if a request fails, retry with the matching `*Params` scraped from a fresh `next` response.
- Response: 200 with actions/framework Updates; confirm by re-reading `likeStatusEntity` from `next` (or entity updates in the action response).

### 2.7 Account info / channel of logged-in user (i) — NOT VERIFIED with auth; anonymous verified

Three related calls:

1. **`account/account_menu`** (selected account/channel for the given `X-Goog-AuthUser`):

```text
POST /youtubei/v1/account/account_menu
{"context": ctx}            # plus auth headers including X-Goog-AuthUser: N
```

- Anonymous response **VERIFIED**: HTTP 200 with `responseContext`, `actions[0].openPopupAction.popup.multiPageMenuRenderer.sections[]` (3 `multiPageMenuSectionRenderer`s of `compactLinkRenderer`/`toggleThemeCompactLinkRenderer`), no `accountItem`/`googleAccountHeaderRenderer`, tracking param `logged_in=0`. Works for any `X-Goog-AuthUser` value when logged out.
- Signed-in response structure (public samples / YouTube.js / BitChord; **NOT LIVE VERIFIED**):
  - `actions[0].openPopupAction.popup.multiPageMenuRenderer.header.googleAccountHeaderRenderer` → `{name, email, …}` (Google account email/name)
  - `actions[0].openPopupAction.popup.multiPageMenuRenderer.sections[].accountSectionListRenderer.contents[].accountItemSectionRenderer.contents[].accountItem`:
    - `accountName.{simpleText|runs}`, `channelHandle.simpleText` (`"@handle"`), `accountByline.simpleText`, `accountPhoto.thumbnails[-1].url`
    - `isSelected`, `isDisabled`, `hasChannel`
    - `serviceEndpoint.selectActiveIdentityEndpoint.supportedTokens[]`:
      - `accountStateToken.{hasChannel,isMerged,obfuscatedGaiaId}`
      - `datasyncIdToken.datasyncIdToken` (`"||<user>"` primary, `"<delegated>||<user>"` brand)
      - `pageIdToken.pageId` (brand channel)
      - `accountSigninToken.signinUrl` (contains `authuser=N` in account switcher)
  - BitChord notes: `account_menu` returns **403** for an expired/not-signed-in index, whereas `accounts_list` may still answer with another login's channels — use `account_menu` to decide whether index N is valid.

2. **`account/accounts_list`** (channels inside ONE Google login: own channel + brand channels):

```text
POST /youtubei/v1/account/accounts_list
{"context": ctx}   # + auth headers; X-Goog-AuthUser: N
# YouTube.js "channel switcher" variant adds:
#   "requestType": "ACCOUNTS_LIST_REQUEST_TYPE_CHANNEL_SWITCHER",
#   "callCircumstance": "SWITCHING_USERS_FULL"
```

- Anonymous response **VERIFIED**: HTTP 200 `{responseContext, selectText}` only (no `contents`).
- Signed-in response (public samples, YouTube.js `AccountManager.getInfo(true)` / OpenTubeX parser; **NOT LIVE VERIFIED**):

```text
contents[].accountSectionListRenderer
  .header.googleAccountHeaderRenderer.{name,email}
  .contents[].accountItemSectionRenderer.contents[].accountItem
     .accountName.{simpleText|runs}, .accountByline.simpleText, .channelHandle.{simpleText|runs},
     .accountPhoto.thumbnails[-1].url, .isSelected, .isDisabled, .hasChannel,
     .serviceEndpoint.selectActiveIdentityEndpoint.supportedTokens[] (pageIdToken.pageId, datasyncIdToken.datasyncIdToken, accountSigninToken.signinUrl)
selectText.simpleText ("OK")
```

3. **`GET https://www.youtube.com/getAccountSwitcherEndpoint`** — UI endpoint used by YouTube account switcher. Anonymous **VERIFIED**: returns Google sign-in HTML (base `https://accounts.google.com/v3/signin/`), not JSON. With cookies (per public sample) it returns JSON with `data.actions[0].getMultiPageMenuAction.menu.multiPageMenuRenderer.sections[0].accountSectionListRenderer.contents[0].accountItemSectionRenderer.contents[]` across Google logins, each `accountItem` + `accountSigninToken.signinUrl` containing `authuser=N`. Not needed if using `account_menu` probing.

4. **Resolve handle → channelId** (works authenticated or not, **VERIFIED LIVE**): see 1.8 (`navigation/resolve_url`).

Also useful: `subscription/subscribe` body `{"context", "channelIds": ["UC…"], "params": "EgIIAhgA"}` and `subscription/unsubscribe` with `params: "CgIIAhgA"` (YouTube.js; not required for the requested scope; NOT VERIFIED).

---

## 3. Multiple Google accounts in one browser

### 3.1 How the browser stores them (verified locally, names only)

- Both the Firefox and Zen profiles contain a **single shared cookie set** on `.google.com` and `.youtube.com`. Suffixed cookie names like `SAPISID_1`, `SID_1` **do not exist** in these DBs (checked by listing all names for `%google.com%`/`%youtube.com%`; only shared names + host-scoped `ST-*`, `VISITOR_INFO1_LIVE`, `__Secure-ROLLOUT_TOKEN`, `__Secure-YNID` duplicates appear).
- This matches Google's multilogin design: one session cookie jar holds all accounts; adding a second account changes the values of `SID`, `LSID`, `SAPISID`, etc., grows `ACCOUNT_CHOOSER`, and adds auxiliary cookies (`LSOLH`, `SMSV` on accounts.google.com). The account is chosen per request/URL with **`authuser=N`** (Google URL `/u/N/`, YouTube `X-Goog-AuthUser: N`). Source: Qiita measurement (2026-09-18) + notebooklm-py issue #359 + BitChord `ytAuth.ts`.
- Index order = sign-in order in that browser profile, 0-based (0 = first/default account). BitChord notes Google allows up to **10 logins per browser** and valid indices need not be contiguous (e.g. 1, 2, 4 valid; 0, 3 expired → `account_menu` 403). The browser's currently-selected account is reflected in `ytcfg.SESSION_INDEX` of `https://www.youtube.com/` (and `accountSigninToken.signinUrl` includes `authuser=N`).
- Cookies for different accounts are **not** separated: `X-Goog-AuthUser: N` is what selects the account; the same `.youtube.com` cookie header + `SAPISIDHASH` is used for every N (the hash is over SAPISID, not over the account index).

### 3.2 `accounts.google.com/ListAccounts` — response shape verified anonymously

- The endpoint **requires POST**; GET returned **HTTP 400** (HTML "Error 400 (Bad Request)") for every query variant tested.
- Working anonymous call (**VERIFIED LIVE**):

```python
r = s.post("https://accounts.google.com/ListAccounts?gpsia=1&source=ChromiumBrowser&json=standard",
           timeout=20)
# 200 application/json, body:
# ["gaia.l.a.r",[]]
```

  (`laf=b64bin` returns `application/binary` protobuf with empty body when no accounts; use `json=standard` for JSON.)
- With cookies, send the browser's `.google.com` + `accounts.google.com` cookies. Shape (Chromium `gaia_auth_util.cc::ParseListAccountsData`, `list_accounts_response.proto`, `fake_gaia.cc`; **NOT LIVE VERIFIED with real accounts**):

```jsonc
["gaia.l.a.r", [
  ["gaia.l.a", 1, "<display name>", "<email>", "<photo url>", /*5..8*/ null, null, null, null,
   /*9 valid_session*/ 1, /*10 obfuscated gaia id*/ "<gaia id>", /*11..13*/ null, null, null,
   /*14 signed_out*/ 0, /*15 is_verified*/ 1]
]]
```

  Array indices used by Chromium: **3 = display email**, **9 = is_email_valid (valid_session)**, **10 = obfuscated Gaia ID**, **14 = signed_out** (proto also documents 2 = display name, 4 = photo URL, 15 = verified). Array order is the account order → **authuser index**; skip entries with `signed_out` truthy.

### 3.3 Recommended algorithm for LiveView

Goal: after reading google/youtube cookies from the browser, list Google accounts, then for each account fetch its YouTube channel(s) (name, handle, avatar, channelId) so the UI can show a picker when >1 account exists; store the chosen `authuser` index.

1. **Open login in the system browser** (section 5) and have the user sign into all desired Google accounts on youtube.com. Re-read cookies from the browser DB (existing `browsers.py`).
2. **Validate a YouTube session**: require `.youtube.com` cookies `LOGIN_INFO` and (`SAPISID` or `__Secure-3PAPISID`). Fetch `https://www.youtube.com/` with cookies; parse ytcfg: if `LOGGED_IN` is false, cookie jar is stale/signed-out → re-read DB / ask user to re-login. Save `INNERTUBE_API_KEY`, client version, `VISITOR_DATA`.
3. **List Google accounts (for labels/emails)**: `POST https://accounts.google.com/ListAccounts?gpsia=1&source=ChromiumBrowser&json=standard` with google cookies. Build ordered list `[{"index": i, "email": acct[3], "name": acct[2], "photo": acct[4], "valid": acct[9], "gaia_id": acct[10], "signed_out": acct[14]}]` (fall back gracefully if indices/format differ: treat response as opaque and log shape on failure; never log email/cookie values).
4. **Authoritative enumeration on YouTube side**: for `N in range(0, 10)` (skip indices already marked signed-out, but still verify): call `POST /youtubei/v1/account/account_menu` with auth headers (`X-Goog-AuthUser: N`, `Authorization: SAPISIDHASH …`, `X-Origin`, `Origin`, `X-Goog-Visitor-Id`, `X-Goog-Api-Format-Version: 1`, `X-YouTube-Client-Name: 1`, client version, cookies, UA). 
   - If HTTP 403/401 or response tracking shows `logged_in=0` / no `accountItem` → index invalid/expired; skip.
   - Else parse `googleAccountHeaderRenderer` (email/name) and the selected `accountItem` (`isSelected: true`): channel name, handle, avatar, `datasyncIdToken` (own channel). This gives the account's default YouTube channel.
5. **List channels per valid login** (brand accounts): call `POST /youtubei/v1/account/accounts_list` with the same headers + `X-Goog-AuthUser: N`; parse every `accountItem` (skip `isDisabled`): `{name, handle, avatar, isSelected, pageId: pageIdToken.pageId, dataSyncId: datasyncIdToken.datasyncIdToken}`. The first item(s) with no `pageId` are the Google account's own channel; items with `pageId` are brand channels. Resolve each `channelHandle` to a `channelId` (`UC…`) with `navigation/resolve_url` (`{"url":"https://www.youtube.com/@handle"}` → `endpoint.browseEndpoint.browseId`) if you need the UCID; or just use the handle.
6. **UI picker**: if exactly one valid account and one channel, auto-select; else show list grouped by Google email (`email — @handle (channel name)`, avatar) and let the user pick. Persist `{browser, profile, authuser: N, pageId: brand or None, dataSyncId, channelId, handle, name, avatar}` (not cookies).
7. **Use the chosen account**: every authenticated InnerTube call adds `X-Goog-AuthUser: N` and `Authorization`/`X-Origin`; for a brand channel also add `X-Goog-PageId: <delegated session id>` where delegated id is the part before `||` in `dataSyncId` (and include the `_<user_session_id>` suffix in `SAPISIDHASH` when the second part is non-empty; see 2.2). The exact brand-channel headers mirror yt-dlp's `_generate_cookie_auth_headers`.
8. **Fallbacks** if `account/accounts_list` is unavailable/changed:
   - Use only the selected `accountItem` from `account_menu` per index (enough to show one channel per Google account).
   - If `account_menu` probing is inconclusive, use the `ListAccounts` order to assign `authuser=i` and show those emails; let the user pick one (and if needed open `https://www.youtube.com/` in the system browser, switch to the account there, then read `SESSION_INDEX` from the logged-in page ytcfg or `X-Goog-AuthUser` from the account menu response).
   - Re-read cookies whenever a request returns 401/403 (`UNAUTHENTICATED`), since Google rotates `*PSIDTS`/SIDCC in the browser.

Caveats:

- "Account" is ambiguous: one Google account login can own multiple YouTube channels (brand accounts). Keep both levels: `authuser` (Google login) and `pageId` (brand channel within it).
- `ListAccounts` order should match `authuser`, but bitChord's warning is important: `accounts_list` answers even for an expired authuser (returning another login's channels), so only `account_menu` (or a direct authenticated call like `FEsubscriptions`) proves an index is live.
- Login state can differ per Google product; always verify against YouTube.

---

## 4. Playback with yt-dlp (Python API) + mpv

All results below are **VERIFIED LIVE** on 2026-12-20 with `yt_dlp` **2026.12.12** (yt-dlp auto-selected `tv_samsung` + `visionos` web clients and solved JS challenges with `deno` at `/usr/bin/deno`). Use `extract_info(url, download=False)`; do not use the WEB InnerTube `player` URLs for VOD (they have none).

### 4.1 Multi-language audio VOD — verified sample

Test VOD: `https://www.youtube.com/watch?v=565uU9YEP18` ("I'm Sorry for Starting This", MKBHD — auto-dubbed into ja, pl, pt, ru, tr, vi + English original). Search found it with query "multi-language audio youtube".

```python
import yt_dlp
with yt_dlp.YoutubeDL({"quiet": True, "no_warnings": True,
                       "format": "bestvideo[height<=1080]+bestaudio[language=pt]"}) as ydl:
    info = ydl.extract_info("https://www.youtube.com/watch?v=565uU9YEP18", download=False)
```

Observed in `info["formats"]` (95 formats total: 4 storyboards + HLS + DASH + progressive 18):

- **Video-only DASH (`protocol == "https"`, `vcodec != "none"`, `acodec == "none"`)**: 144p→2160p, 30 fps, codecs avc1/vp9/av01, `format_id` 160/278/394, 133/242/395, 134/243/396, 135/244/397, 136/247/398, 137/248/399, 271/400, 313/401. **Height caveat**: this video is 2:1 aspect, so yt-dlp `height` values are 128/214/320/428/640/960/1280/1920 for 144p…2160p; the YouTube quality label is in `format_note` (`"720p"` has `height=640`, `"1080p"` → 960). Use `format_note`/`quality` label for UI, or accept `height <= H` for selectors.
- **Audio-only DASH (`protocol == "https"`, `vcodec == "none"`, `acodec != "none"`)** — one family per language, with `language`, `language_preference`, `format_note`:

| language | `language_preference` | `format_note` examples | `format_id` examples |
|---|---|---|---|
| `en` (original/default) | **10** | `English original (default), low` / `medium`; also `English original (default), medium, DRC` (`140-drc`, `251-drc`, `249-drc`, `250-drc`) | `139-6`, `249-6`, `250-6` (low); `140-6`, `251-6` (medium) |
| `ja` | **-1** | `Japanese, low` / `Japanese, medium` | `139-1`, `249-0`, `250-1`; `140-0`, `251-2` |
| `pl` | -1 | `Polish, low` / `medium` | `139-2`, `249-4`, `250-3`; `140-1`, `251-4` |
| `pt` | -1 | `Portuguese, low` / `medium` | `139-3`, `249-1`, `250-2`; `140-2`, `251-3` |
| `ru` | -1 | `Russian, low` / `medium` | `139-4`, `249-3`, `250-5`; `140-3`, `251-5` |
| `tr` | -1 | `Turkish, low` / `medium` | `139-5`, `249-5`, `250-4`; `140-4`, `251-1` |
| `vi` | -1 | `Vietnamese, low` / `medium` | `139-0`, `249-2`, `250-0`; `140-5`, `251-0` |

- **Fields** per audio format: `format_id` (suffix `-N` is yt-dlp's audio-track index; **not consistent across itags** — `pt` is `140-2` (m4a) but `251-3` (webm opus); use `language`), `language` (ISO code; **`None`** on single-language videos such as `jNQXAC9IVRw`), `language_preference` (`10` = original/default, `-1` = dub or unknown), `format_note` (display name + quality + optional `original (default)` / `dubbed` / `DRC`), `ext` (`m4a` AAC / `webm` opus), `acodec` (`mp4a.40.2`/`mp4a.40.5`/`opus`), `abr`, `asr`, `filesize`/`filesize_approx`, `protocol`, `http_headers`, `url`, `available_at`. **`audio_track` is `None`** in yt-dlp's format dicts (that field is only in raw InnerTube responses); there is no `is_default`/`is_original` key — derive original via `language_preference == 10` or `"original" in format_note`.
- **HLS formats with dubs**: `233-0..233-6`, `234-0..234-6`, `protocol: "m3u8_native"`, `format_note`: `"Português - dubbed"`, `"日本語 - dubbed"`, `"English - original (original)"`, with `language` set but `acodec`/`vcodec` `None`. Skip HLS variants when building the DASH video+audio picker.
- **Progressive**: `format_id 18` (360p mp4, muxed AAC, `language: "en"`, `language_preference: -1`).
- **Subtitles**: `info["subtitles"]` keys `['en','ja','pl','pt','ru','tr','vi']` (7 entries each; `ext: "json3"`, `url`), `info["automatic_captions"]` 157 languages; normal non-live videos had `['en','de']` etc. Captions are fetched from `https://www.youtube.com/api/timedtext?...` (`player` `captionTracks[].baseUrl` returned 200 XML, 27 KB). `baseUrl` can be requested with `&fmt=json3`/`&fmt=vtt` (timedtext formats).
- **Format selection verified**:
  - `bestvideo[height<=1080]+bestaudio[language=pt]` → `format_id=399+251-3`, `info["language"] == "pt"`, `requested_formats = [video 399 (av01 1080p), audio 251-3 (opus, "Portuguese, medium")]`.
  - `bestvideo[height<=720]+bestaudio[language=pt][acodec=opus]` → `398+251-3`.
  - `bestvideo[height<=1080]+bestaudio[language=en]` → `399+251-6` (English original).
  - Default `bestvideo+bestaudio` → `401+251-6` (2160p + English original).
- **`available_at` / 403 gotcha — VERIFIED**: fresh extracted format URLs return **HTTP 403** (empty `text/plain`) until `format["available_at"]` (typically now + 3–5 s). After sleeping until `available_at` (e.g. `await sleep(max(0, available_at - time.time()) + 0.5)`), the same URLs return **206** (`video/mp4`, `audio/webm`). URLs are IP-bound (`ip=` in query) and expire (`expire=` ≈ +6 h). yt-dlp's own downloader waits internally; if you take URLs from `extract_info(download=False)` and give them to mpv you must wait yourself.
- **mpv verification**: `mpv --no-config --vo=null --ao=null --frames=5 --user-agent="<format http_headers User-Agent>" --audio-file="<audio URL>" "<video URL>"` after `available_at` loaded `● Video --vid=1 (av1 1280x640 29.97 fps)` and `● Audio --aid=1 (external webm/opus)` with `AV: 00:00:00 / 00:13:40`. Note: use mpv's single-value `--audio-file` (or set property `audio-files` to a Python list over IPC as `liveview/player.py` already does); `--audio-files=<url>` on the CLI was parsed oddly in our test (the list option split the URL), so keep using the JSON IPC property path that the app already has. Pass the format's `http_headers["User-Agent"]` to mpv (`player.start(user_agent=...)`); current yt-dlp URLs worked with that UA in mpv.

### 4.2 Live stream formats — verified sample

Live streams used: Sky News `53SxFKpbKDE` ("Watch Sky News live"), Lofi Girl `4t4AQ15yj1M`, Al Jazeera `gCNeDWCI0vo`. All `is_live: True`, `live_status: "is_live"`, `was_live: False`, `duration: None`.

```python
with yt_dlp.YoutubeDL({"quiet": True, "no_warnings": True}) as ydl:
    info = ydl.extract_info("https://www.youtube.com/watch?v=53SxFKpbKDE", download=False)
```

Observed formats for `53SxFKpbKDE` (14 formats, all `protocol: "m3u8_native"`, URL `https://manifest.googlevideo.com/api/manifest/hls_playlist/...`):

```
233  audio-only?  format_note "Default, low"   (vcodec none, acodec None)
234  audio-only?  format_note "Default, high"
269  144p 15fps  video-only (avc1.42C00B)      | 91  144p 15fps muxed (mp4a.40.5)
229  240p 30fps  video-only                     | 92  240p 30fps muxed
230  360p 30fps  video-only                     | 93  360p 30fps muxed (mp4a.40.2)
231  480p 30fps  video-only                     | 94  480p 30fps muxed
311  720p 60fps  video-only                     | 300 720p 60fps muxed
312  1080p 60fps video-only                     | 301 1080p 60fps muxed  (default selection)
```

- Default selection (`format` unset or `"best"`) → **`301`**, muxed HLS 1080p60, single URL (playable directly by mpv; HLS manifest fetch returned 200 `application/vnd.apple.mpegurl` with `#EXTM3U`, segments `.ts`).
- `bestvideo[height<=720]+bestaudio/best[height<=720]` → `311+234` (two HLS URLs: video-only 720p60 + audio-only "Default, high"); for live prefer the muxed `best[height<=1080]` / `best` single URL.
- Live streams usually have **no** subtitle/auto-caption tracks (`subtitles: []`, `automatic_captions: 0` for Sky News) and no audio-language variants; they can still become available later (YouTube auto-dub for live) — check `language` fields defensively.
- Live chat is separate from yt-dlp (section 1.10).

### 4.3 Recipes for the app

**(a) List selectable qualities (VOD):**

```python
def list_qualities(info):
    """VOD: video-only DASH qualities (use format_note label, not raw height)."""
    out, seen = [], set()
    for f in info.get("formats", []):
        if f.get("protocol") != "https":
            continue
        if f.get("vcodec") in (None, "none") or f.get("acodec") not in (None, "none"):
            continue
        label = f.get("format_note") or (f"{f.get('height')}p" if f.get("height") else None)
        if not label or label in seen:
            continue
        seen.add(label)
        out.append({"label": label, "height": f.get("height"), "fps": f.get("fps"),
                    "vcodec": f.get("vcodec"), "format_id": f.get("format_id")})
    # sort by fps/height; "Auto" = bestvideo+bestaudio
    return out

def list_live_qualities(info):
    """Live HLS: prefer muxed variants (vcodec and acodec both set)."""
    return sorted({(f.get("format_note") or f.get("height"), f.get("height"), f.get("fps"), f.get("format_id"))
                   for f in info.get("formats", [])
                   if f.get("vcodec") not in (None, "none") and f.get("acodec") not in (None, "none")},
                  key=lambda x: (x[1] or 0, x[2] or 0), reverse=True)
```

Quality labels for `565uU9YEP18`: `144p, 240p, 360p, 480p, 720p, 1080p, 1440p, 2160p`. Selection: `f"bestvideo[height<={height}][fps<={fps}]+bestaudio[language={lang}]"` or, without language constraint, `f"bestvideo[height<={height}]+bestaudio"`. To switch quality/track, call `extract_info` again with the new selector (yt-dlp does not expose URLs for every track until selected; extraction takes ~3 s and URLs expire, so refresh when the user changes).

**(b) List selectable audio languages/tracks and choose one:**

```python
LANG_NAMES = {"en": "English", "pt": "Português", "es": "Español", "ja": "日本語", "pl": "Polski",
              "ru": "Русский", "tr": "Türkçe", "vi": "Tiếng Việt", "de": "Deutsch", "fr": "Français"}

def list_audio_tracks(info):
    tracks = {}
    for f in info.get("formats", []):
        if f.get("protocol") != "https" or f.get("vcodec") not in (None, "none"):
            continue
        if f.get("acodec") in (None, "none") or "DRC" in (f.get("format_note") or ""):
            continue
        lang = f.get("language") or "und"
        note = f.get("format_note") or ""
        is_original = (f.get("language_preference") == 10) or ("original" in note.lower())
        t = tracks.setdefault(lang, {"language": lang, "original": is_original, "names": set(),
                                     "best_opus": None, "best_m4a": None})
        name = note.split(",")[0]
        name = name.replace(" original (default)", "").replace(" original", "").strip()
        if name and not name.lower().startswith(("low", "medium", "high")):
            t["names"].add(name)
        if f.get("ext") == "webm" and "medium" in note: t["best_opus"] = f
        if f.get("ext") == "m4a" and "medium" in note:   t["best_m4a"] = f
    out = []
    for lang, t in tracks.items():
        display = (next(iter(t["names"]), None) or LANG_NAMES.get(lang, lang))
        out.append({"language": lang, "label": display, "is_original": t["original"],
                    "best_opus_format": (t["best_opus"] or {}).get("format_id"),
                    "best_m4a_format": (t["best_m4a"] or {}).get("format_id")})
    return sorted(out, key=lambda x: (not x["is_original"], x["language"]))
```

For `565uU9YEP18` this yields: `en` (English, `is_original=True`), `ja` (Japanese), `pl` (Polish), `pt` (Portuguese), `ru` (Russian), `tr` (Turkish), `vi` (Vietnamese). Choose one via yt-dlp selector:

```python
selector = f"bestvideo[height<={height}]+bestaudio[language={lang}][acodec=opus]" \
           if opus_ok else f"bestvideo[height<={height}]+bestaudio[language={lang}]"
# e.g. "bestvideo[height<=1080]+bestaudio[language=pt]" -> 399+251-3
```

(YouTube.js's `--audio-multistreams` is not relevant here: yt-dlp's `--audio-multistreams` only combines *multiple selected* audio formats into one container for downloads; it does not expose language tracks in `info["formats"]` beyond `language`/`language_preference`. For LiveView, single-select per language via the selector is simpler.)

**(c) Stream URLs for mpv:**

```python
def resolve_for_mpv(video_id, *, height=None, language=None, is_live=False):
    fmt = ("best[height<=1080]"
           if is_live else
           (f"bestvideo[height<={height}]+bestaudio[language={language}]" if language else
            (f"bestvideo[height<={height}]+bestaudio" if height else "bestvideo+bestaudio")))
    opts = {"quiet": True, "no_warnings": True, "format": fmt}
    # authenticated/age-gated videos: pass cookies, e.g.
    # opts["cookiefile"] = netscape_cookie_file_from_browser_cookies()
    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(f"https://www.youtube.com/watch?v={video_id}", download=False)
    rf = info.get("requested_formats") or []
    if rf:
        video, audio = rf[0], rf[1]
        wait = max((min(video.get("available_at") or 0, audio.get("available_at") or 0)) - time.time(), 0)
        if wait > 0: time.sleep(min(wait + 0.5, 15))
        return {"video_url": video["url"], "audio_url": audio["url"],
                "user_agent": video.get("http_headers", {}).get("User-Agent", UA),
                "language": info.get("language"), "format_id": info.get("format_id")}
    wait = max((info.get("available_at") or 0) - time.time(), 0)
    if wait > 0: time.sleep(min(wait + 0.5, 15))
    return {"video_url": info["url"], "audio_url": "",
            "user_agent": info.get("http_headers", {}).get("User-Agent", UA),
            "language": info.get("language"), "format_id": info.get("format_id")}
```

- VOD: `player.load(res["video_url"], audio_url=res["audio_url"])` (existing `liveview/player.py` sets mpv `audio-files` and loads the video URL; verified mpv behavior with `--audio-file`). Pass `user_agent=res["user_agent"]` when starting mpv.
- Live: `res["audio_url"] == ""`; single muxed HLS URL → `player.load(res["video_url"], is_live=True)`.
- **Playback speed**: purely client-side mpv `speed` property — `player.set_speed(rate)` already exists (mpv supports `--speed` / `speed` property); no YouTube API/yt-dlp argument is needed. (YouTube's own speed menu is 0.25×–2×; mpv accepts 0.25–4.0 in the existing code.)
- **Refresh**: URLs expire (`expire` query param ≈ 6 h; live manifests also expire), are IP-bound, and `available_at`/`n` can change; if mpv fails with HTTP 403 or stops, re-run `resolve_for_mpv` for the same video/quality/language and reload preserving `time-pos`. Don't cache URLs longer than needed.
- **yt-dlp environment**: default clients in 2026.12.12 = `tv_samsung` + `visionos` with JS challenge solved by `deno` (`yt_dlp_ejs` 0.9.0). If `deno` is missing on a user machine, yt-dlp may fail or return fewer formats — keep yt-dlp updated and verify a JS runtime is available (`yt-dlp` supports deno/node/bun/quickjs). Python API must pass the format before `extract_info`; `requested_formats` is only populated when the selector merged video+audio.
- **Subtitles**: `info["subtitles"]` (manual) and `info["automatic_captions"]` (ASR + auto-translated) contain `{ext, url, name}` entries; `json3`/`vtt` are available via `url` params (e.g. add `&fmt=vtt` to timedtext URLs). Existing `liveview/player.py` can add them with mpv `sub-add` after downloading, or use the `player` endpoint's `captions.playerCaptionsTracklistRenderer.captionTracks[].baseUrl` (no auth, verified 200). Live streams typically expose none.

---

## 5. Login page in the system browser and pitfalls

- Open the **system browser** (not an embedded QtWebEngine/CEF view) with `QDesktopServices.openUrl(QUrl(...))` / `xdg-open`, like the existing `liveview/auth.py` does for Kick (`_open_browser`). Google actively blocks/limits sign-in inside embedded/unsafe browsers (`disallowed_useragent`, "This browser or app may not be secure"), and third-party cookie partitioning can break embedded flows. The existing dialog already offers an integrated-browser tab as fallback; for Google prefer the system browser flow.
- URLs to open:
  - `https://www.youtube.com/` — simplest; the user clicks "Sign in" (top-right) and adds accounts in the normal Google flow. After signing in, they must land on/visit `https://www.youtube.com/` so `.youtube.com` cookies (`SAPISID`, `LOGIN_INFO`, …) exist in that browser profile.
  - Direct login URL (as emitted by YouTube's sign-in button):
    `https://accounts.google.com/ServiceLogin?service=youtube&uilel=3&passive=true&continue=https%3A%2F%2Fwww.youtube.com%2Fsignin%3Faction_handle_signin%3Dtrue%26app%3Ddesktop%26hl%3Den&hl=en` (an `&ec=…` tracking parameter follows on the real button; optional).
  - Account switcher/adding account: `https://accounts.google.com/AddSession?service=youtube&continue=https://www.youtube.com/` or from YouTube avatar → "Add account"/"Switch account". Multiple accounts should be added in the same browser profile (`authuser=0,1,2…`).
- Browser profile selection: the live URLs shown in `browsers.py` cover Firefox, Zen, LibreWolf, Floorp, Waterfox, Flatpak/Snap variants and Chromium-family; Zen's cookie DB is Firefox-schema at `~/.var/app/app.zen_browser.zen/.zen/<profile>/cookies.sqlite`. If the user logs in on a different browser/profile than the one LiveView reads, no cookies will appear — let the user choose the browser/profile in the login UI (existing `find_cookie_hits`/`monitored_summary`).
- Reading the DB while the browser is open: copy the SQLite file (plus `-wal`/`-shm` if present) to a temp dir (existing `browsers._TempCopy` does this), open read-only; never write to the browser DB, never log cookie values. Firefox/Zen values are plaintext unless a Primary Password is set; Chromium's `encrypted_value` needs the OS keyring (existing `_decrypt_chromium`).
- Cookies rotate frequently (`__Secure-1PSIDTS`, `__Secure-3PSIDTS`, `SIDCC`, `__Secure-*-PSIDCC`) and Google may clear/mutate them; validate by fetching `https://www.youtube.com/` with cookies and checking `ytcfg.LOGGED_IN == true` / `ytcfg.SESSION_INDEX` and the absence of `logged_in=0` in response contexts. Re-read the DB on each validation and on 401/403. If exporting cookies for yt-dlp, do it right before extraction or use a fresh cookie file/cookiejar, since yt-dlp warns when cookies were rotated/cleared.
- Do not attempt Google password login programmatically or via embedded browser; never store passwords. Store only the chosen `authuser` index and public channel info (name/handle/avatar/channelId); cookies stay in the browser and are read transiently.
- Other pitfalls: YouTube's `INNERTUBE_CLIENT_VERSION` and API key change frequently (always bootstrap from ytcfg; don't hardcode only); anonymous home/search "works" but personalized pages (Home, Subscriptions, Watch Later, likes) require cookies; `browse` may return HTTP 200 with an in-band error/alert/sign-in promo (`STATUS_FAILED`, `backgroundPromoRenderer`, `alertRenderer`) — always inspect the body; invalid/old channel tab `params` silently return the Home tab; `next` for live chat needs the watch-page `Referer`; a valid `SAPISIDHASH` timestamp should be current (seconds, not ms) and origin must be `https://www.youtube.com`.

---

## Appendix — What remains NOT VERIFIED (needs a logged-in cookie jar)

1. Logged-in `FEwhat_to_watch`, `FEsubscriptions`, `VLWL` feed/playlist renderer paths and pagination.
2. `browse/edit_playlist` success response (`STATUS_SUCCEEDED`), and `ACTION_REMOVE_VIDEO_BY_VIDEO_ID` vs `ACTION_REMOVE_VIDEO` with `setVideoId` against a real WL list.
3. `like/like`, `like/dislike`, `like/removelike` success responses and whether `likeParams`/`dislikeParams`/`removeLikeParams` are required for WEB.
4. `account/account_menu` and `account/accounts_list` signed-in payloads for the exact field paths above; multiple-account enumeration via `account_menu` for `X-Goog-AuthUser` 0..9; brand-channel `X-Goog-PageId` + `_u` auth variant.
5. `accounts.google.com/ListAccounts` response with real cookies (index mapping from Chromium sources).
6. `live_chat/send_message` with cookies (params encoding from YouTube.js), plus paid/membership/deleted-by-author renderer shapes (from YouTube.js only).
7. `yt-dlp` with browser cookies for age-restricted/members-only videos (cookiefile/cookiesfrombrowser plumbing).
