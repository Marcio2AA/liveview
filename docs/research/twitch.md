# Twitch integration research for LiveView

Researched live on **2026-12-20** from Linux with plain `requests` (no browser automation, no user credentials) and `yt-dlp 2026.12.12`; chat tested with `websockets`. Playback was tested with `mpv` and `ffmpeg`/`ffprobe` installed in this environment.

No tokens, signed playback URLs, real chat messages or user identities are reproduced here. The companion runnable probe is [`probe_twitch.py`](probe_twitch.py).

**Legend**
- **VERIFIED LIVE** – executed against Twitch on 2026-12-20 and observed working/returning the described shape.
- **SCHEMA-VERIFIED / NOT LIVE-VERIFIED** – request body accepted by GraphQL schema validation, but a real logged-in account is required to observe the success response (no credentials were used).
- **NOT VERIFIED** – documented from Twitch docs/known behavior or secondary sources only.

---

## 0. TL;DR

| Feature | Recommended verified approach | Status |
| --- | --- | --- |
| Home / Explore | GQL raw query `streams(first:)` or `game(slug:).streams(first:)` | **VERIFIED LIVE** |
| Search channels | GQL `searchFor(userQuery:, platform: "web")` with Client-ID `ue6666qo983tsx6so1t0vnawi233wa` | **VERIFIED LIVE** |
| Channel page | GQL `user(login:)` (+ `stream`, `followers`, `roles`, etc.) | **VERIFIED LIVE** |
| VOD list | GQL `user(login:).videos(first:, sort: TIME)` or yt-dlp `FilterableVideoTower_Videos` hash | **VERIFIED LIVE** |
| Playback tokens | GQL `streamPlaybackAccessToken` / `videoPlaybackAccessToken` → `usher.ttvnw.net` master m3u8 | **VERIFIED LIVE** |
| Playback with mpv/ffmpeg | HLS master URL from GQL+usher; or yt-dlp Python API | **VERIFIED LIVE** (mpv rc 0 live+VOD; ffmpeg rc 0) |
| Anonymous chat read | IRC WebSocket `wss://irc-ws.chat.twitch.tv:443`, `NICK justinfanNNNNN` | **VERIFIED LIVE** |
| Twitch + 3rd-party emotes | `static-cdn.jtvnw.net/emoticons/v2/...`; 7TV/BTTV/FFZ global APIs | **VERIFIED LIVE** |
| Login cookie capture | `auth-token` cookie from real browser (`cookies.sqlite` / `Cookies`); validate via GQL `CoreAuthCurrentUser` with `Authorization: OAuth <token>` | Validation **VERIFIED LIVE** with junk token (401); real login cookie capture **NOT LIVE-VERIFIED** |
| Followed channels | GQL `currentUser.follows(first:, after:)` + `Authorization: OAuth <token>` | **SCHEMA-VERIFIED** only |
| Follow / unfollow | GQL `followUser` / `unfollowUser` mutations with Client-ID `ue66…` + `Authorization: OAuth <token>` | **SCHEMA-VERIFIED** only (unauthenticated error observed) |
| Send chat | IRC `PASS oauth:<auth-token>` + `PRIVMSG #channel :text`, or Helix `POST /helix/chat/messages` | **NOT LIVE-VERIFIED** (bad-token error observed; no creds) |

---

## 1. GQL transport, Client-IDs, auth, persisted queries

Endpoint: `POST https://gql.twitch.tv/gql`

### Client-IDs (important change in 2026)

Two Client-IDs were tested and both work for public reads:

| Client-ID | Notes |
| --- | --- |
| `ue6666qo983tsx6so1t0vnawi233wa` | **Recommended.** Default in `yt-dlp 2026.12.12` (`TwitchBaseIE._CLIENT_ID`). Verified: `searchFor` **works** and `followUser` reaches auth check (`unauthenticated`) instead of an integrity block. |
| `kimne78kx3ncx6brgo4mv6wki5h1ko` | Classic web Client-ID. Works for `streams`, `user`, `searchSuggestions`, playback tokens, etc. **VERIFIED LIVE:** `searchFor` and `followUser` return `IntegrityCheckFailed` with this ID; adding a junk `Client-Integrity` header did not help. |

### Headers / request format (VERIFIED LIVE)

```python
import requests, json

GQL_URL = "https://gql.twitch.tv/gql"
CLIENT_ID = "ue6666qo983tsx6so1t0vnawi233wa"
UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/140.0.0.0 Safari/537.36"

def gql(query, variables=None, auth_token=None, client_id=CLIENT_ID):
    headers = {
        "Client-ID": client_id,
        "Content-Type": "application/json",
        "User-Agent": UA,
        "Origin": "https://www.twitch.tv",
        "Referer": "https://www.twitch.tv/",
    }
    if auth_token:
        headers["Authorization"] = f"OAuth {auth_token}"
    r = requests.post(
        GQL_URL,
        headers=headers,
        json={"query": query, "variables": variables or {}},
        timeout=20,
    )
    return r.status_code, r.json()
```

Observed transport details (all **VERIFIED LIVE**):

- `Client-ID` header is mandatory: missing → HTTP 400 `{"error":"Bad Request","status":400,"message":"The \"Client-ID\" header is missing from the request."}`.
- `Origin`, `Referer`, browser `User-Agent` are **not required** (Client-ID + Content-Type alone returned 200; Python-requests UA returned 200). Sending them is harmless and recommended.
- `Content-Type: application/json` or `text/plain;charset=UTF-8` with a JSON string body both work. `GET /gql?query=...` also worked.
- `Authorization: OAuth <auth-token>` is the web scheme. **`Bearer <token>` is ignored** by GQL: `Bearer junk` returned 200 with `currentUser: null`; `OAuth junk` returned **HTTP 401**:
  ```json
  {"error":"Unauthorized","status":401,"message":"The \"Authorization\" token is invalid."}
  ```
- No `Client-Integrity` or `x-device-id` header was needed for any query when using `ue66…`. (Not tested against a valid authenticated session.)

### Raw queries vs persisted queries (all VERIFIED LIVE)

Twitch GQL currently accepts **non-persisted raw GraphQL** in `query` (as used by yt-dlp for playback tokens), and implements Apollo-style automatic persisted queries (APQ):

```python
import hashlib

def gql_persisted(operation_name, variables, query, sha256=None):
    """APQ / persisted query request. Works with query included; after the
    first query+hash call, hash-only requests for that hash work too."""
    if sha256 is None:
        sha256 = hashlib.sha256(query.encode("utf-8")).hexdigest()
    body = {
        "operationName": operation_name,
        "variables": variables,
        "extensions": {
            "persistedQuery": {"version": 1, "sha256Hash": sha256}
        },
        "query": query,   # optional after registration; required for first APQ call
    }
    return requests.post(
        GQL_URL,
        headers={"Client-ID": CLIENT_ID, "Content-Type": "application/json", "User-Agent": UA},
        json=body,
        timeout=20,
    )
```

Observed behavior:
- First call with `query` + matching `extensions.persistedQuery.sha256Hash` (hash = SHA-256 of the GraphQL-printed document) returns data and registers the hash.
- Following **hash-only** call for the same hash returns data (**VERIFIED LIVE** with a probe query).
- Unknown hash-only → HTTP 200 `{"errors":[{"message":"PersistedQueryNotFound","extensions":{"code":"PERSISTED_QUERY_NOT_FOUND"}}]}`.
- Query + wrong hash → HTTP 400 `{"errors":[{"message":"persistedQuery sha256 hash does not match query body"}]}`.
- Web-style persisted hashes from `yt-dlp 2026.12.12` still work hash-only (**VERIFIED LIVE**, HTTP 200):

| operationName | variables (key fields) | `sha256Hash` |
| --- | --- | --- |
| `StreamMetadata` | `channelLogin`, `includeIsDJ` | `ad022ca32220d5523d03a23cbcb5beaa1e0999889c1f8f78f9f2520dafb5cae6` |
| `FilterableVideoTower_Videos` | `channelOwnerLogin`, `broadcastType`, `videoSort`, `limit`, `cursor` | `67004f7881e65c297936f32c75246470629557a393788fb5a69d6d9a25a8fd5f` |
| `VideoMetadata` | `channelLogin`, `videoID` | `45111672eea2e507f8ba44d101a61862f9c56b11dee09a15634cb75cb9b9084d` |

  (`yt-dlp` also carries hashes for `ClipsCards__User`, `CollectionSideBar`, `ShareClipRenderStatus`, `ChannelCollectionsContent`, `ComscoreStreamingQuery`, `VideoPreviewOverlay`, `VideoPlayer_*`; not tested individually here.)

- Current web client operations extracted from the live JS bundles and reconstructed (`sha256` of printed document, 2026-12-20 build). **Hash-only was NOT accepted for these** (returned `PersistedQueryNotFound`) unless first registered via query+hash; the printed query text and variables are what matter, and the raw queries below are the verified copy-paste path:
  - `PlaybackAccessToken` → `3b30025c5a5598fe5ab7ab15128586db842083db2e39733d6df6f84d632ff2a7` (note: web bundle prints `playerBackend: mediaplayer` unquoted, which the server rejects when sent raw; use quoted `"mediaplayer"` as in the snippets below)
  - `CoreAuthCurrentUser` → `253e3d43dacff3154b8970903c701a3a0e9c966becc98a7fd7cdf9f00f7d42c9`
  - `VideoAccessToken_Clip` → `51bf9d1213b976c9dc20acda76d419ed1b6b287a81202a5d4f6925ac1a6e65c5`
  - `TopNav_CurrentUser` → `276feee43f2f27ef67642043926862cbffecbc39bf1024d791eb4678242c5dbe`
  - `FollowedStreams` (upcoming scheduled streams) → `51eb04035677e24dee3b7b4e7cff0423b5ba53ba8ddeeb59a93e7d3a8a2a36bc`
  - `StreamMetadata` current web doc → `66ef8e613389cc5b16ad165d321c52c588a1755e706071512adae4dc8bc2c182` (**VERIFIED LIVE** hash-only returned 200; differs from yt-dlp's older hash above, both work).

### Response shape

Success: `{"data": {...}, "extensions": {"durationMilliseconds": int, "requestID": str, "operationName": str}}`.
GraphQL-level errors still return HTTP 200 with `{"errors":[{"message": str, "path": [...], "extensions":{"code": "IntegrityCheckFailed" | "Unauthenticated" | ...}}], "data": {...null...}}`. Auth failure with malformed/unknown OAuth token is HTTP 401 as above. Missing user is `{"data":{"user":null}}` (HTTP 200).

---

## 2. GQL queries (copy-paste Python bodies)

All snippets use `gql()` / `gql_persisted()` from section 1.

### 2.1 Home / Explore: top live streams — **VERIFIED LIVE**

```python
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
status, data = gql(Q_TOP_STREAMS, {"first": 20})
```

Shape (`data.streams`): `edges[].cursor`, `edges[].node.{id, title, viewersCount, previewImageURL, createdAt, type, broadcaster{id, login, displayName, profileImageURL}, game{id, name, displayName, slug, boxArtURL}, freeformTags[{name}]}`, `pageInfo.hasNextPage`. Pagination: pass last `edges[-1].cursor` as `cursor` / `after`.

### 2.2 Game (category) streams — **VERIFIED LIVE**

```python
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
status, data = gql(Q_GAME_STREAMS, {"slug": "just-chatting", "first": 20})
```

Shape: `data.game.{id, name, displayName, slug, boxArtURL, streams{edges[], pageInfo}}`. Same stream node fields as 2.1. The web operation name is `DirectoryPage_Game`; its current JS document additionally selects `curatedTags`, `height/width/isDualFormat`, `contentClassificationLabels`, etc., but the raw query above is the minimal verified form.

### 2.3 Search channels / games / videos — **VERIFIED LIVE with `ue66…` Client-ID**

```python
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
status, data = gql(Q_SEARCH, {"q": "xqc"})   # uses CLIENT_ID = ue66...
```

Important notes (verified):
- `searchFor` takes **no `first` argument**; the edge type is `SearchForEdge` with an `item` union (`SearchForItem`), not `node`. `channels` items have `__typename: "User"`; `games` items `"Game"`; `videos` items `"Video"`.
- With `kimne…` Client-ID → `{"errors":[{"message":"failed integrity check","path":["searchFor"],"extensions":{"code":"IntegrityCheckFailed"}}],"data":{"searchFor":null}}`.
- With `ue66…` Client-ID → 200 and full results (10 channel items observed for `"xqc"`).

**Search suggestions fallback (works with either Client-ID, VERIFIED LIVE):**

```python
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
status, data = gql(Q_SUGGESTIONS, {"q": "xqc"})
```

Shape: `data.searchSuggestions.edges[].node.{content{__typename, id, login, isLive, isVerified}, text}`; `content` can be `null` for entries without a channel/category match. Web operation `SearchTray_SearchSuggestions`; categories use `SearchSuggestionCategory { id boxArtURL game { id slug } }`.

### 2.4 Channel / user info by login — **VERIFIED LIVE**

```python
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
status, data = gql(Q_USER, {"login": "xqc"})
```

Shape: `data.user.{id, login, displayName, description, createdAt, profileImageURL, bannerImageURL, offlineImageURL, followers.totalCount, roles.isPartner/isStaff, stream}`; `stream` is `null` when offline, else `{id, title, viewersCount, createdAt, type, game{id, name, displayName, slug}}`. Missing channel login → HTTP 200 `{"data":{"user":null}}`. Note `broadcastSettings` is **not** a field on `Stream` (title is directly on `stream`). yt-dlp's persisted `StreamMetadata` hash (section 1) also works; web operation is `StreamMetadata` with vars `{channelLogin, includeIsDJ}`.

### 2.5 VOD list for a channel — **VERIFIED LIVE**

```python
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
status, data = gql(Q_VIDEOS, {"login": "xqc", "first": 20})
```

Shape: `data.user.videos.edges[].{cursor, node.{id, title, lengthSeconds, viewCount, publishedAt, previewThumbnailURL, broadcastType, game{id,name}, owner{login,displayName}}}`, `pageInfo.hasNextPage`. `id` is the numeric VOD id as a string (e.g. `"2963322763"`). `broadcastType` observed `"ARCHIVE"` and `"HIGHLIGHT"`. `previewThumbnailURL` contains a literal **`{width}x{height}` placeholder** (e.g. `.../thumb/thumb0-{width}x{height}.jpg`) — replace it before use.

Persisted alternative from yt-dlp (hash-only **VERIFIED LIVE**): operation `FilterableVideoTower_Videos`, variables:
```json
{"channelOwnerLogin": "xqc", "broadcastType": "ARCHIVE", "videoSort": "TIME", "limit": 30}
```
(`broadcastType` may be omitted/null for all videos.) Response is `data.user.videos.edges[].node` with `id, title, previewThumbnailURL, lengthSeconds, viewCount, publishedAt, broadcastType, game{...}, owner{...}, animatedPreviewURL...`.

Single VOD metadata via yt-dlp persisted `VideoMetadata` (**VERIFIED LIVE**, HTTP 200): variables `{"channelLogin": "xqc", "videoID": "2963322763"}`. Response shape: `data.user{id, primaryColorHex, isPartner, profileImageURL, lastBroadcast, stream, followers, __typename}`, `data.currentUser`, `data.video{__typename, broadcastType, createdAt, description, game{id, slug, boxArtURL, name, displayName}, id, lengthSeconds, owner{id, login, displayName}, previewThumbnailURL, publishedAt, title, viewCount}`.

### 2.6 Playback access tokens (live + VOD) — **VERIFIED LIVE**

Live stream token:
```python
Q_STREAM_TOKEN = """
query StreamToken($login: String!) {
  streamPlaybackAccessToken(
    channelName: $login,
    params: {platform: "web", playerBackend: "mediaplayer", playerType: "site"}
  ) { value signature authorization { isForbidden forbiddenReasonCode } }
}
"""
status, data = gql(Q_STREAM_TOKEN, {"login": "kaicenat"})
# data.streamPlaybackAccessToken = {"value": "<json string>", "signature": "...", "authorization": {...}}
```

VOD token:
```python
Q_VOD_TOKEN = """
query VodToken($vodID: ID!) {
  videoPlaybackAccessToken(
    id: $vodID,
    params: {platform: "web", playerBackend: "mediaplayer", playerType: "site"}
  ) { value signature }
}
"""
status, data = gql(Q_VOD_TOKEN, {"vodID": "2963322763"})
```

`value` is a **JSON string**; decode with `json.loads(token["value"])`. Observed fields:

- Live token `value` keys (2026-12-20): `adblock, authorization{forbidden, reason}, blackout_enabled, channel, channel_id, chansub{restricted_bitrates, view_until}, ci_gb, device_id, expires, extended_history_allowed, game, geoblock_reason, hide_ads, https_required, mature, maximum_resolution, maximum_resolution_reasons, maximum_video_bitrate_kbps, maximum_video_bitrate_kbps_reasons, notification_id, partner, platform, player_type, private, privileged, role, server_ads, show_ads, subscriber, turbo, user_id, user_ip, version`.
  - Anonymous: `privileged: false`, `chansub: {"restricted_bitrates": [], "view_until": 1924905600}`, `authorization: {"forbidden": false, "reason": ""}`, `platform: "web"`, `player_type: "site"`, `version: 3`, `user_id: null`, `device_id: null`, `geoblock_reason: ""`, `role: ""`, `subscriber: false`, `turbo: false`, `maximum_resolution: "FULL_HD"`, `maximum_video_bitrate_kbps: 12500`.
  - **There is no `player-backend` field in current tokens** (it was present historically); the `playerBackend` value is only a request param to GQL (`"mediaplayer"`). With a subscribed account `chansub.restricted_bitrates` / `authorization` / `privileged` are what gate restricted VODs/qualities; forbidden content is reported by usher HTTP 403 JSON (`vod_manifest_restricted`, `unauthorized_entitlements` — see yt-dlp extractor handling).
- VOD token `value` keys: `authorization{forbidden, reason}, channel_name, chansub{restricted_bitrates}, device_id, expires, https_required, is_dvr, maximum_resolution, maximum_resolution_reasons, maximum_video_bitrate_kbps, maximum_video_bitrate_kbps_reasons, platform, privileged, user_id, version, vod_id`.
- Expiry: live token `expires` was ~20 minutes after issue; VOD token ~20 hours. Re-fetch token/usher URL on expiry/403; do not cache long-term.

yt-dlp uses a combined persisted-free raw query `PlaybackAccessToken` with `streamPlaybackAccessToken(... playerBackend: "mediaplayer" ...)` and/or `videoPlaybackAccessToken`, and accepts `{"value","signature"}`. Equivalent and verified.

### 2.7 Followed channels for the logged-in user — **SCHEMA-VERIFIED, NOT LIVE-VERIFIED**

```python
Q_FOLLOWED_CHANNELS = """
query FollowedChannels($first: Int, $cursor: Cursor) {
  currentUser {
    id login displayName
    follows(first: $first, after: $cursor) {
      edges {
        cursor
        node {
          id login displayName profileImageURL(width: 70)
          stream {
            id title viewersCount createdAt type
            game { id name displayName slug }
          }
        }
      }
      pageInfo { hasNextPage }
    }
  }
}
"""
# Authenticated call: pass Authorization: OAuth <auth-token>
status, data = gql(Q_FOLLOWED_CHANNELS, {"first": 100}, auth_token="<auth-token>")
```

Verified without credentials: returns HTTP 200 `{"data":{"currentUser":null}}` with no schema errors (so `currentUser.follows(first, after)` and the node fields are valid). With a valid token, expected shape: `data.currentUser.{id, login, displayName, follows{edges[].{cursor, node.{id, login, displayName, profileImageURL, stream|null}}, pageInfo{hasNextPage}}}`. `stream` is `null` when the followed channel is offline; otherwise the same live-stream shape as 2.4. Pagination via `after`/`cursor`. **NOT LIVE-VERIFIED** with a real session (no credentials).

Note: the web operation named `FollowedStreams` (yt-dlp/current web) is for *followed upcoming scheduled streams* (`followedUpcomingStreams`), not the followed-channel roster; it is not the right query for the sidebar list.

### 2.8 Current user for login validation — **VERIFIED LIVE (unauthenticated + junk token)**

```python
Q_CURRENT_USER = """
query CoreAuthCurrentUser {
  currentUser {
    createdAt
    displayName
    id
    login
    roles { isStaff }
    settings { preferredLanguageTag }
  }
}
"""
# No token or invalid "Bearer ..." -> HTTP 200 {"data":{"currentUser":null}}
# Valid cookie token -> Authorization: OAuth <auth-token>
status, data = gql(Q_CURRENT_USER, auth_token="<auth-token>")
```

Verified live:
- Without auth (or with `Authorization: Bearer junk`) → HTTP 200, `data.currentUser = null`.
- With `Authorization: OAuth junk-token-for-probe` → **HTTP 401** `{"error":"Unauthorized","status":401,"message":"The \"Authorization\" token is invalid."}`.
- With a valid `auth-token` cookie, expected HTTP 200 with `data.currentUser.{createdAt, displayName, id, login, roles{isStaff}, settings{preferredLanguageTag}}`. **Success path NOT LIVE-VERIFIED** (no credentials).

Richer public variant that also works for display (no auth returns null): `query { currentUser { id login displayName profileImageURL(width: 150) roles { isPartner isStaff } follows(first: 5) { ... } } }` (schema-verified; `verifiedPhone` is not a field on `User`).

### 2.9 Follow / unfollow mutations — **SCHEMA-VERIFIED, NOT LIVE-VERIFIED**

Use Client-ID `ue6666qo983tsx6so1t0vnawi233wa` and `Authorization: OAuth <auth-token>`.

```python
Q_FOLLOW = """
mutation FollowUser($input: FollowUserInput!) {
  followUser(input: $input) {
    follow {
      disableNotifications
      user {
        id login displayName
        self { canFollow follower { disableNotifications followedAt } }
      }
    }
    error { code }
  }
}
"""
# variables:
{"input": {"targetID": "71092938", "disableNotifications": False}}

Q_UNFOLLOW = """
mutation UnfollowUser($input: UnfollowUserInput!) {
  unfollowUser(input: $input) {
    follow {
      disableNotifications
      user {
        id login displayName
        self { canFollow follower { disableNotifications } }
      }
    }
  }
}
"""
# variables:
{"input": {"targetID": "71092938"}}
```

Verified live without credentials:
- With `ue66…` Client-ID: HTTP 200 `{"errors":[{"message":"unauthenticated","path":["followUser"],"extensions":{"code":"Unauthenticated"}}],"data":{"followUser":null}}` (same for `unfollowUser`) → schema accepted, request blocked only by missing login.
- With `kimne…` Client-ID: `IntegrityCheckFailed` before auth; junk `Client-Integrity` does not help.
- `targetID` is the numeric channel/user **id** (string), not login. Follow input supports `disableNotifications`; response `error.code` exists on `FollowUserPayload` (e.g. `UNVERIFIED_EMAIL`, `UNVERIFIED_PHONE`, `UNVERIFIED_PHONE_AND_EMAIL` seen in web code) but **not** on `UnfollowUserPayload` (including it is a schema error).
- Web operation names: `FollowButton_FollowUser` / `FollowButton_UnfollowUser` (current hashes require resolving external fragment modules; not verified). **Actual mutation success NOT LIVE-VERIFIED.**

---

## 3. Playback: HLS URLs + quality variants

### Recommended: GQL playback token → usher master playlist — **VERIFIED LIVE**

```python
import urllib.parse, random, requests

def build_master_url(kind, login_or_vod, token):
    # kind: "live" or "vod"; login_or_vod: channel login or numeric VOD id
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
        "token": token["value"],          # raw JSON string from GQL
    }
    if kind == "live":
        path = f"api/channel/hls/{login_or_vod}.m3u8"
    else:
        path = f"vod/{login_or_vod}.m3u8"
    return "https://usher.ttvnw.net/" + path + "?" + urllib.parse.urlencode(params)
```

- Live master URL: `https://usher.ttvnw.net/api/channel/hls/{login}.m3u8?allow_source=true&allow_audio_only=true&allow_spectre=true&p=<rand>&platform=web&player=twitchweb&supported_codecs=av1,h265,h264&playlist_include_framerate=true&sig=<signature>&token=<value>`
- VOD master URL: `https://usher.ttvnw.net/vod/{video_id}.m3u8?<same query params>`
- (yt-dlp calls the same endpoint; it uses `platform=web`, `player=twitchweb`, `allow_source`, `allow_audio_only`, `allow_spectre`, `playlist_include_framerate`, `supported_codecs`.)

**Master playlist response (VERIFIED LIVE 2026-12-20):**
- HTTP 200, `Content-Type: application/vnd.apple.mpegurl`.
- First line `#EXTM3U`; `#EXT-X-TWITCH-INFO:...` (metadata incl. cluster/node/session info — do not log; contains user IP/country).
- For each quality: `#EXT-X-MEDIA:TYPE=VIDEO,GROUP-ID="...",NAME="..."` followed by `#EXT-X-STREAM-INF:BANDWIDTH=...,RESOLUTION=...,CODECS="...",VIDEO="<GROUP-ID>",FRAME-RATE=...` and then the media-playlist URL (absolute or relative; URL includes signed token/sig — keep in memory only).
- Observed variants for a 50 fps source stream: `1080p50 (source)` (1920x1080, 50 fps, ~6.9 Mbps, avc1.64002A,mp4a.40.2), `720p60`/`720p50` (1280x720, 60 fps nominal, ~3.4 Mbps), `480p30`/`480p` (852x480, 30 fps, ~1.4 Mbps), `360p30`/`360p` (640x360, 30 fps, ~0.63 Mbps), `160p30`/`160p` (284x160, 30 fps, ~0.23 Mbps), `audio_only` (mp4a.40.2, ~0.16 Mbps). For a 60 fps source: `1080p60`, `720p60`, `480p30`, `360p30`, `160p30`, `audio_only` (VOD).
- Parse strategy for LiveView quality selector: read `#EXT-X-MEDIA` NAME by GROUP-ID, then `#EXT-X-STREAM-INF` (BANDWIDTH, RESOLUTION, FRAME-RATE, CODECS, VIDEO group), pair with next line URL. Display label from NAME/GROUP-ID; order by BANDWIDTH descending; always include `audio_only` if `allow_audio_only=true`.
- Variant media playlist (first variant fetched live): HTTP 200; live has `#EXT-X-TWITCH-ELAPSED-SECS` / `#EXT-X-TWITCH-TOTAL-SECS` and rolling segments; VOD is `#EXT-X-PLAYLIST-TYPE:EVENT` with all segments listed (thousands for a 10h VOD).

### Playback validation — **VERIFIED LIVE**

- `mpv --no-config --vo=null --ao=null --frames=2 --user-agent=Mozilla/5.0 <master URL>` → **rc 0, no stderr errors** for live and VOD.
- `ffmpeg -t 2 -i <master URL> -f null -` → **rc 0** for live and VOD; one live run emitted HLS decoder/NAL warnings in stderr while still returning 0 (likely stream-side/HLS discontinuity), VOD run was clean. Passing `-user_agent "Mozilla/5.0"` is recommended as in the Kick mpv args; HLS URLs themselves did not need Origin/Referer.
- `yt-dlp 2026.12.12` Python API works as an alternative/fallback (no extra options needed; its default Client-ID is `ue66…`):
  ```python
  import yt_dlp
  info = yt_dlp.YoutubeDL({"quiet": True, "skip_download": True}).extract_info(
      "https://www.twitch.tv/kaicenat", download=False)          # live
  info = yt_dlp.YoutubeDL({"quiet": True, "skip_download": True}).extract_info(
      "https://www.twitch.tv/videos/2963322763", download=False) # VOD
  ```
  Results observed: live → 6 formats (`audio_only`, `160p30`, `360p30`, `480p30`, `720p60`, `1080p60`), ~0.9 s; VOD → 8 formats (6 media + 2 storyboards `sb0`/`sb1`), duration 38405 s, ~0.9 s. Direct master URL passed to yt-dlp also extracted 6 formats.
- Recommendation: use direct GQL + usher + your own m3u8 parser (fast, no yt-dlp dependency, gives exact variant names/tokens/flags, lets you show `privileged`/`chansub`/forbidden state). Keep yt-dlp as optional fallback for restricted cases. Never persist or log the signed master URL/token.

---

## 4. Chat

### 4.1 Anonymous read (IRC over WebSocket) — **VERIFIED LIVE**

Endpoint: `wss://irc-ws.chat.twitch.tv:443`

Handshake frames (verified; PASS `SCHMOOPIIE` is optional — both with it and `NICK justinfanNNNNN` alone worked):

```text
CAP REQ :twitch.tv/tags twitch.tv/commands twitch.tv/membership
PASS SCHMOOPIIE
NICK justinfan98765
JOIN #kaicenat
```

Server initial frames (exact forms observed):

```text
:tmi.twitch.tv CAP * ACK :twitch.tv/tags twitch.tv/commands twitch.tv/membership
:tmi.twitch.tv 001 justinfan98765 :Welcome, GLHF!
:tmi.twitch.tv 002 justinfan98765 :Your host is tmi.twitch.tv
:tmi.twitch.tv 003 justinfan98765 :This server is rather new
:tmi.twitch.tv 004 justinfan98765 :-
:tmi.twitch.tv 375 justinfan98765 :-
:tmi.twitch.tv 372 justinfan98765 :You are in a maze of twisty passages, all alike.
:tmi.twitch.tv 376 justinfan98765 :>
:justinfan98765!justinfan98765@justinfan98765.tmi.twitch.tv JOIN #xqc
@emote-only=0;followers-only=1440;r9k=0;room-id=71092938;slow=0;subs-only=0 :tmi.twitch.tv ROOMSTATE #xqc
:justinfan98765.tmi.twitch.tv 353 justinfan98765 = #xqc :justinfan98765
:justinfan98765.tmi.twitch.tv 366 justinfan98765 #xqc :End of /NAMES list
```

Ping/pong: server may send `PING :tmi.twitch.tv`; reply `PONG :tmi.twitch.tv`. `RECONNECT` (`:tmi.twitch.tv RECONNECT`) was **NOT observed** in short windows; handle it by closing and reconnecting with backoff + re-JOIN (documented Twitch behavior). `JOIN` multiple channels by sending multiple `JOIN #a,#b` or separate lines; anonymous connection is read-only.

### 4.2 Message tags (PRIVMSG) — **VERIFIED LIVE**

Observed tag keys on PRIVMSG in busy channels (`xqc`, `kaicenat`, `zackrawrr`, `canerkrd`, etc.):
`badge-info`, `badges`, `client-nonce` (present on some messages), `color`, `display-name`, `emotes`, `first-msg` (`0`/`1`), `flags`, `id`, `mod` (`0`/`1`), `reply-parent-display-name`, `reply-parent-msg-body`, `reply-parent-msg-id`, `reply-parent-user-id`, `reply-parent-user-login`, `reply-thread-parent-display-name`, `reply-thread-parent-msg-id`, `reply-thread-parent-user-id`, `reply-thread-parent-user-login`, `returning-chatter` (`0`/`1`), `room-id`, `subscriber` (`0`/`1`), `tmi-sent-ts` (epoch milliseconds), `turbo` (`0`/`1`), `user-id`, `user-type` (`""` or `mod`), `vip` (`1` when present). Also seen in badges/known IRC docs: `bits` (cheer amount; a `bits/1000` badge was observed in live traffic, raw `bits` tag not captured in the sample window).

Synthetic anonymized example (structure identical to observed frames):

```text
@badge-info=subscriber/12;badges=subscriber/12,vip/1;color=#FF0000;display-name=<user>;emotes=25:0-4;first-msg=0;flags=;id=<uuid>;mod=0;reply-parent-display-name=<user>;reply-parent-msg-body=<escaped text>;reply-parent-msg-id=<uuid>;reply-parent-user-id=123;reply-parent-user-login=<login>;reply-thread-parent-display-name=<user>;reply-thread-parent-msg-id=<uuid>;reply-thread-parent-user-id=123;reply-thread-parent-user-login=<login>;returning-chatter=0;room-id=71092938;subscriber=1;tmi-sent-ts=1797808199107;turbo=0;user-id=123;user-type= :<login>!<login>@<login>.tmi.twitch.tv PRIVMSG #<channel> :<message>
```

Parsing notes:
- Tag values escape IRC special chars (`\s` space, `\:` semicolon, `\\`, `\r`, `\n`); unescape before display. `emotes` ranges are inclusive **Unicode code point** offsets (`start-end`), not UTF-16/Python grapheme indices; apply ranges to the unescaped message text.
- `/me` actions are `PRIVMSG` whose text is wrapped in `\x01ACTION ...\x01` (observed in live traffic) — strip `\x01` and render as action.
- `color` can be a hex color or empty (use theme fallback); `display-name` is display capitalization, `<login>` from the prefix is lowercase.
- Replies: render a reply preview using `reply-parent-display-name` / `reply-parent-msg-body`, correlate with `reply-parent-msg-id`; `reply-thread-parent-*` identifies the thread root.

### 4.3 USERNOTICE, CLEARCHAT, CLEARMSG, ROOMSTATE, NOTICE — **VERIFIED LIVE**

- **USERNOTICE** observed `msg-id` values in live traffic: `sub`, `resub`, `sharedchatnotice` (other known msg-ids: `subgift`, `submysterygift`, `giftpaidupgrade`, `raid`, `announcement`, `bits`, `ritual`, `viewermilestone` — not all observed in short windows).
  - Frame form: `@badge-info=...;badges=...;color=...;display-name=...;emotes=...;flags=...;id=<uuid>;login=<login>;mod=0;msg-id=resub;msg-param-cumulative-months=20;msg-param-months=0;msg-param-multimonth-duration=1;msg-param-multimonth-tenure=0;msg-param-should-share-streak=0;msg-param-sub-plan=Prime;msg-param-sub-plan-name=<escaped plan name>;msg-param-was-gifted=false;room-id=...;subscriber=1;system-msg=<escaped text>;tmi-sent-ts=...;user-id=...;user-type=;vip=0 :tmi.twitch.tv USERNOTICE #<channel> :<optional user message>`
  - `msg-param-sub-plan` observed `1000`, `Prime`, etc.; `msg-param-sub-plan-name` includes channel name; `sub`/`resub` include cumulative months and optional goal fields (`msg-param-goal-*`); `system-msg` is a ready-to-display sentence with `\s` escapes.
  - `sharedchatnotice` (shared chat) adds `source-badges`, `source-id`, `source-msg-id`, `source-room-id`, `source-only`, `source-badge-info` and `msg-id=resub` in `source-msg-id` — handle shared chat source tags if rendering.
- **CLEARCHAT**: `@ban-duration=300;room-id=...;target-user-id=...;tmi-sent-ts=... :tmi.twitch.tv CLEARCHAT #<channel> :<username>` for timeouts (`ban-duration` seconds; absent for permanent ban; `target-user-id` also present). Used for moderation notices/timeout list cleanup.
- **CLEARMSG** (single message deleted) was observed in counts (3 events) — Twitch format: `@login=<login>;room-id=...;target-msg-id=<uuid>;tmi-sent-ts=... :tmi.twitch.tv CLEARMSG #<channel> :<message>` (NOT individually inspected live).
- **ROOMSTATE**: observed tags `emote-only`, `followers-only` (minutes; e.g. `1440`, `10`; `-1` means off per Twitch), `r9k`, `room-id`, `slow` (seconds; `0` off), `subs-only`; emitted on join and on setting changes. Use to disable composer when `subs-only=1`/`followers-only` restricts user, and to show slow/emote-only state; a `NOTICE` announces setting changes.
- **NOTICE**: observed `:tmi.twitch.tv NOTICE * :Login authentication failed` after `PASS oauth:invalid...` + NICK. Channel notices appear as `@msg-id=... :tmi.twitch.tv NOTICE #<channel> :<text>` (not captured in the sample window). Handle notices for rate limit, banned, slow mode, etc.
- **RECONNECT**: NOT observed; implement standard reconnect on this frame or socket close.

### 4.4 Emotes — **VERIFIED LIVE**

- Twitch messages provide `emotes=id:start-end,start-end,...` (empty when none). Observed ID formats: numeric (e.g. `25`) and channel emote IDs like `emotesv2_9b42de1e7a144f89911c591cee263f28`. Same ID spans multiple ranges separated by commas; parse each range and replace text slice with image of that emote ID.
- Image URL template:
  - `https://static-cdn.jtvnw.net/emoticons/v2/{emote_id}/default/{theme}/{scale}`
  - `theme` = `dark` or `light` (match app theme); `scale` = `1.0`, `2.0`, `3.0` (choose 2.0/3.0 for HiDPI).
  - **VERIFIED LIVE:** id `25` (Kappa) dark/1.0 → 200 `image/png`; `305954156` → 200 png; `emotesv2_9b42de1e7a144f89911c591cee263f28` → 200 png; id `25` dark/3.0 → 200 png (larger); a random nonexistent ID → 404 (avoid caching 404s; fall back to text). One stale ID (`86`) returned 404 in this environment, so always validate/fallback.
- **Third-party global emotes (optional, public no-auth APIs VERIFIED 200):**
  - 7TV: `GET https://7tv.io/v3/emote-sets/global` (JSON `emotes[]` with `id`, `name`, `data.host.url`/`files`; ~115 KB observed).
  - BTTV: `GET https://api.betterttv.net/3/cached/emotes/global` (array with `id`, `code`, `imageType`, `animated`; ~9 KB observed). Channel-specific: `https://api.betterttv.net/3/cached/users/twitch/{channel_id}` (not tested).
  - FrankerFaceZ: `GET https://api.frankerfacez.com/v1/set/global` (JSON `sets`/`emoticons` with `id`, `name`, `urls`; ~21 KB observed). Channel-specific: `https://api.frankerfacez.com/v1/room/{login}` (not tested).
  - 7TV channel emotes would be `https://7tv.io/v3/users/twitch/{channel_id}` (not tested). Keep these optional and cache-friendly; they require matching emote codes in chat text (Twitch's `emotes` tag only covers native Twitch emotes, so BTTV/FFZ/7TV codes must be matched by text in a second pass).

### 4.5 Sending messages

**IRC path (browser `auth-token` cookie) — NOT LIVE-VERIFIED with a valid token; handshake/error framing VERIFIED LIVE**

```text
CAP REQ :twitch.tv/tags twitch.tv/commands twitch.tv/membership
PASS oauth:<auth-token>
NICK <lowercase_login>
JOIN #<channel>
PRIVMSG #<channel> :<message text>
```

- Auth token is the `auth-token` cookie value (same token used for GQL `OAuth ...`), NOT the `oauth:` prefix included. Bad token → `:tmi.twitch.tv NOTICE * :Login authentication failed` (**VERIFIED LIVE**); Twitch also closes the connection shortly after.
- Anonymous `justinfan` connection: sending `PRIVMSG` was silently ignored in our test (no NOTICE, no echo) — do not use anonymous NICK for sending; restrict composer until logged in.
- Known behavior to test with a real account: the token must have chat permissions (Twitch web session token should; if not, use OAuth Authorization Code/Device Code flow with `chat:read`/`chat:edit` or `user:write:chat` scopes). Echo of your own PRIVMSG should come back with your `user-id`; reconcile optimistic messages by `id`/`client-nonce` when present.
- Message length/rate limits: Twitch docs state chat messages max **500 characters** (documented; not tested live) and regular accounts **20 messages per 30 s**; broadcaster/moderator/VIP **100 messages per 30 s**; verified bots **7500/30 s**; non-privileged users also may send max 1 message/second per channel (Twitch Chat Rate Limits docs fetched 2026-12-20). Token bucket applies per connection/user; handle `NOTICE` rate-limit messages and queue sends (e.g. min interval ~1.5–2 s) instead of firing immediately. For long user text, LiveView-style splitting can be applied at 500 characters *if* desired, but Twitch simply rejects/truncates over-limit messages server-side.

**Helix `POST https://api.twitch.tv/helix/chat/messages` — NOT LIVE-VERIFIED with valid token; 401 with junk token VERIFIED LIVE**

```python
r = requests.post(
    "https://api.twitch.tv/helix/chat/messages",
    headers={
        "Client-Id": "<your app client id>",
        "Authorization": "Bearer <user OAuth token>",
        "Content-Type": "application/json",
    },
    json={
        "broadcaster_id": "<channel numeric id>",
        "sender_id": "<your numeric user id>",
        "message": "hello",
        # optional: "reply_parent_message_id": "...", "for_source_only": false
    },
    timeout=20,
)
# junk token observed: HTTP 401 {"error":"Unauthorized","status":401,"message":"Invalid OAuth token"}
```

- Helix requires a **registered Twitch application Client-ID** and a user OAuth token issued for that Client-Id with scope **`user:write:chat`** (Twitch docs; if using app access token, see docs). The web `auth-token` cookie is a first-party web session token, **not** a Helix app OAuth token; there is no evidence it works on Helix (do not rely on it; use IRC `PASS oauth:<auth-token>` for cookie-based login, or implement Device Code flow with a Twitch app for Helix). Marked **NOT LIVE-VERIFIED**.
- Response includes `Ratelimit-Limit`/`Ratelimit-Remaining`/`Ratelimit-Reset` headers on real requests (none on 401 observed); Twitch docs mention Send Chat Message API bucket may differ from regular rate limit.

---

## 5. Login via the user's real browser

### Page URL & cookies

- Open **`https://www.twitch.tv/login`** in the system default browser (GET returned HTTP 200 in test; login page size ~205 KB).
- Cookies to capture (domain `.twitch.tv` / `twitch.tv`):
  - **`auth-token`** — the important one; OAuth web session token. Known to be `HttpOnly` (not directly observable unauthenticated; login response only set `unique_id`, `unique_id_durable`, `server_session_id`, `twitch.lohp.countryCode`). It may be `Secure` and URL-safe characters; strip surrounding quotes/whitespace. Store only this value.
  - **`twilight-user`** — optional convenience cookie; known to contain URL-encoded JSON with fields such as `authToken`, `displayName`, `id`, `login` (not live-verified without login). Use only for prefilled UI; still validate with GQL.
  - Other cookies (`unique_id`, `unique_id_durable`, `server_session_id`, `persistent`, `api_token`, etc.) are not required for GQL; `unique_id` may optionally be sent as `X-Device-Id`/`Client-Session-Id` but tests show not required.
- Cookie database discovery can reuse `liveview/browsers.py` almost verbatim, changing the filter:
  - Firefox / Zen / LibreWolf / Waterfox / Floorp: `cookies.sqlite` under `~/.config/mozilla/firefox`, `~/.config/zen`, `~/.config/librewolf`, etc. (plus Snap/Flatpak paths already handled in `browsers.py`); filter `host` / `origin` matching `twitch.tv` and `name == "auth-token"`; SQLite `value` is plaintext for Firefox cookies (copy DB while browser running as `browsers.py` does).
  - Chromium / Chrome / Brave / Edge / Vivaldi / Opera: `Default/Cookies` or `Default/Network/Cookies` (and `Profile */Cookies` / `Network/Cookies`); `host_key` domain match; decrypt with OS keyring (`secret-tool`) or Chromium fallback key using existing `_decrypt_chromium` logic in `browsers.py`; on Linux check `v10`/`v11` blobs.
  - GNOME Web (`~/.local/share/epiphany` / `cookies.sqlite`?) — `browsers.py` lists profiles; extend domain/name filters for `twitch.tv` / `auth-token`.

### Validation request (exact) — **VERIFIED LIVE** (junk-token path)

```python
r = requests.post(
    "https://gql.twitch.tv/gql",
    headers={
        "Client-ID": "ue6666qo983tsx6so1t0vnawi233wa",
        "Content-Type": "application/json",
        "User-Agent": UA,
        "Authorization": "OAuth <auth-token>",   # NOT Bearer
    },
    json={
        "operationName": "CoreAuthCurrentUser",
        "query": """query CoreAuthCurrentUser {
          currentUser {
            createdAt displayName id login
            roles { isStaff }
            settings { preferredLanguageTag }
          }
        }""",
        "variables": {},
    },
    timeout=20,
)
```

- Valid token → HTTP 200 `data.currentUser` object with at least `id`, `login`, `displayName` (plus `createdAt`, `roles`, `settings`). **NOT LIVE-VERIFIED** (no credentials), but schema and header format are confirmed.
- Invalid/expired junk token → **HTTP 401** `{"error":"Unauthorized","status":401,"message":"The \"Authorization\" token is invalid."}` (**VERIFIED LIVE**). Treat 401 as invalid session; do not log the token.
- Missing/`Bearer` token → HTTP 200 with `currentUser: null` (so `Bearer` is not a validation failure, just ignored — use `OAuth`).
- Extra headers: only `Client-ID` is mandatory; `Content-Type: application/json`; `Origin`/`Referer`/browser UA optional. `Client-Integrity` / `x-device-id` not required for public/currentUser queries with `ue66…` (verified without them). No WAF block observed from plain `requests` with a junk token.
- A global `query { currentUser { id login displayName } }` also validates (returns object/null), so either is fine; `CoreAuthCurrentUser` is the current web auth operation name.

### Suggested LiveView flow (same UX as Kick)

1. Click "Entrar na Twitch" → open `https://www.twitch.tv/login` in system browser (do not embed QtWebEngine; avoids bot flags).
2. Poll browser cookie DBs every ~1.5 s (copy temp, read-only) for `.twitch.tv` cookie `auth-token`; optionally read `twilight-user` for display prefill.
3. Validate with GQL `CoreAuthCurrentUser` + `Authorization: OAuth <token>`. On 200 with `currentUser.id`, finish login; on 401 keep waiting/show "token invalid/expired"; on network errors show error without discarding composer.
4. Store only `auth-token` in `~/.config/liveview/auth.json` (0600, dir 0700), analogous to Kick's auth.json. Provide manual paste (accept raw token, `auth-token=...`, or a full `Cookie:` header — parse out `auth-token`; also accept `twilight-user` if pasted).
5. Logout deletes stored file and closes chat IRC/WS with auth token.

---

## 6. Anti-bot / throttling notes (verified observations)

- **No WAF/Cloudflare block** from plain `requests` on `gql.twitch.tv` using only `Client-ID` + `Content-Type` (with or without browser UA/Origin/Referer). Dozens of requests across probes all returned normal JSON.
- **Integrity challenge (`IntegrityCheckFailed`)**: Twitch protects certain operations (`searchFor`, `followUser`, `unfollowUser`, likely other mutations) for the `kimne…` client id. Real web bypass uses a `Client-Integrity` token generated by Twitch's JS challenge (`kpsdk` / Kasada script loaded from `k.twitchcdn.net`), which is not feasible from plain `requests`. Switching to Client-ID `ue6666qo983tsx6so1t0vnawi233wa` (the 2026 yt-dlp client id) **removes the integrity requirement** for `searchFor` and reaches the auth check for follow mutations (**VERIFIED LIVE 2026-12-20**). Use `ue66…` everywhere unless it stops working; keep `kimne…` as fallback for public reads.
- **GQL persisted queries**: hash-only requests fail with `PersistedQueryNotFound` until that hash is known/registered; include full `query` alongside `extensions.persistedQuery` (APQ) or just send raw `query`. Wrong hash with query returns HTTP 400. Always inspect HTTP status **and** JSON `errors` (GraphQL errors arrive with HTTP 200).
- **Signed HLS URLs** are credentials: token `sig`/`value` embedded in master and variant URLs; live token expires ~20 min, VOD ~20 h. Do not log URLs or include them in crash reports; refresh token when playback fails with 403 (Twitch may expose forbidden reasons like subscriber-only VOD in `authorization` / usher 403 JSON).
- **Chat/GQL rate limits**: no explicit GQL rate-limit headers observed in small probes; do not burst. Twitch chat limits per docs: regular 20 msgs/30 s; broadcaster/mod/VIP 100/30 s; verified bot 7500/30 s; 1 msg/sec/channel for non-privileged. `searchSuggestions`/public reads are cheap; poll followed channels/live lists at sensible intervals (e.g. 30–60 s) rather than per-second.
- No user credentials were used for any probe; never include `auth-token`, `Authorization`, `sig`, `token`, raw HLS URLs, chat messages or user names in logs.

---

## 7. NOT LIVE-VERIFIED / caveats checklist

1. **Valid logged-in responses** (auth-token from real browser) for `CoreAuthCurrentUser`, richer `CurrentUser`, `FollowedChannels`, `followUser`/`unfollowUser` success payloads — schema/header checks and unauthenticated/junk-token error paths only were exercised.
2. **Actual follow/unfollow mutation success** — with `ue66…` no-auth gave `unauthenticated`; with a real token and `OAuth` header should work but unverified.
3. **Authenticated IRC chat**: `PASS oauth:<auth-token>` + `NICK <login>` + `PRIVMSG #channel :text` with real cookie token — bad-token NOTICE observed; success/echo and whether web `auth-token` has chat scope not verified online. Anonymous send was silently ignored.
4. **Helix `POST /helix/chat/messages`** with real app Client-ID + user OAuth token (`user:write:chat`) — junk token returned 401 `Invalid OAuth token`; success and response headers not verified. Do not assume web `auth-token` works with Helix.
5. **Browser cookie DB details for Twitch**: cookie names/flags for logged-in session (`auth-token` HttpOnly, `twilight-user` JSON shape) are from known Twitch behavior, not observed from a logged-in browser profile here. Reuse `liveview/browsers.py` and verify in real environment.
6. **Chat USERNOTICE variants** not observed in sample windows: gift subs (`subgift`, `submysterygift`, `giftpaidupgrade`), raids (`raid`), announcements, rituals, bits cheer (`bits` tag); expected fields follow Twitch IRC `msg-param-*` conventions but were not captured live. `RECONNECT` frame not seen live. `CLEARMSG` observed only as event count, not inspected field-by-field.
7. **Message length limit 500 chars** and rate limit numbers are from Twitch documentation (docs fetched 2026-12-20), not measured by sending real messages (no credentials). Whispers were not researched.
8. **Current web persisted hashes** for operations with external fragment modules (`BrowsePage_Popular`, `DirectoryPage_Game`, `VideoMetadata` fragments etc.) were not reconstructed completely; raw GraphQL queries are the verified alternative. The three yt-dlp hashes plus computed `StreamMetadata`/self-contained docs are listed in section 1; APQ registration makes any query hash-persisted.
9. **Channel-specific 7TV/BTTV/FFZ emote APIs** and Twitch badge CDN URL were not tested (only global 3rd-party endpoints and Twitch emote CDN were verified).

---

## 8. Probe script

`docs/research/probe_twitch.py` (run with the project venv):

```bash
/home/marcio/Opencode/LiveView/.venv/bin/python docs/research/probe_twitch.py
# options: --chat-seconds 15, --no-player, --skip-chat
```

It prints only structural/redacted output (no signed URLs, tokens, usernames, messages). Output sections: GQL public reads, Client-ID search difference, yt-dlp persisted hashes, APQ, stream/VOD token summary, master playlist variant listing, mpv/ffmpeg exit codes, anonymous IRC command/tag summary, junk-token auth validation, emote CDN + third-party global API statuses.
