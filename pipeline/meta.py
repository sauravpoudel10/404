"""Publish a card to Instagram and to a Facebook Page.

Instagram publishing is a three-step handshake: create a media container
pointing at a public image URL, wait for Meta to finish fetching it, then
publish the container. The container is where fetch failures surface, so
polling it is not optional — publishing an unfinished container fails with
an error that says nothing about the real cause (usually an unreachable or
non-JPEG image).
"""

import json
import time

import requests

from . import config


def _post(path: str, data: dict) -> dict:
    resp = requests.post(f"{config.GRAPH_API}/{path}", data=data, timeout=60)
    payload = resp.json()
    if resp.status_code != 200 or "error" in payload:
        err = payload.get("error", {})
        raise RuntimeError(
            f"Meta API {path} failed ({resp.status_code}): "
            f"{err.get('message', payload)} [type={err.get('type')} "
            f"code={err.get('code')}]"
        )
    return payload


def _auth(token: str) -> dict:
    """The token as a header. In the URL it would show up in error messages."""
    return {"Authorization": f"Bearer {token}"}


def _wait_for_container(creation_id: str, token: str, timeout: int = 180) -> None:
    """Block until Meta has fetched the image, or explain why it couldn't."""
    started = time.time()
    while time.time() - started < timeout:
        try:
            resp = requests.get(
                f"{config.GRAPH_API}/{creation_id}",
                params={"fields": "status_code,status"},
                headers=_auth(token), timeout=30,
            ).json()
        except requests.RequestException:
            time.sleep(5)       # a dropped connection is not a failed upload
            continue
        status = resp.get("status_code")
        if status == "FINISHED":
            return
        if status == "ERROR":
            raise RuntimeError(f"Instagram could not process the image: {resp.get('status')}")
        time.sleep(5)
    raise RuntimeError(f"Instagram container {creation_id} not ready after {timeout}s")


def post_instagram(image_url: str, caption: str) -> str:
    token = config.META_TOKEN()
    ig_user = config.IG_USER_ID()

    container = _post(f"{ig_user}/media", {
        "image_url": image_url,
        "caption": caption,
        "access_token": token,
    })
    creation_id = container["id"]

    _wait_for_container(creation_id, token)

    published = _post(f"{ig_user}/media_publish", {
        "creation_id": creation_id,
        "access_token": token,
    })
    return published["id"]


_page_token_cache: str | None = None


def _page_token() -> str:
    """Exchange the system-user token for a Page access token.

    Posting to a Page requires a token whose subject is the Page itself.
    A system-user token is a *user* token: Instagram publishing accepts it,
    but /{page-id}/photos does not, and Meta reports the mismatch as
    "(#200) The permission(s) publish_actions are not available" — which
    describes a permission removed in 2018 and has nothing to do with the
    actual problem. Don't chase that message; it just means wrong token type.
    """
    global _page_token_cache
    if _page_token_cache is None:
        resp = requests.get(
            f"{config.GRAPH_API}/{config.FB_PAGE_ID()}",
            params={"fields": "access_token"},
            headers=_auth(config.META_TOKEN()), timeout=30,
        ).json()
        if "access_token" not in resp:
            raise RuntimeError(
                f"Could not derive a Page access token: {resp.get('error', resp)}"
            )
        _page_token_cache = resp["access_token"]
    return _page_token_cache


def post_instagram_reel(video_url: str, caption: str) -> str:
    """Publish a Reel.

    Same three-step handshake as a photo, but media_type=REELS and a video
    URL. Transcoding takes far longer than fetching a JPEG, so the container
    poll gets a much longer budget — a Reel container routinely sits in
    IN_PROGRESS for a minute or more.
    """
    token = config.META_TOKEN()
    ig_user = config.IG_USER_ID()

    container = _post(f"{ig_user}/media", {
        "media_type": "REELS",
        "video_url": video_url,
        "caption": caption,
        "share_to_feed": "true",
        "access_token": token,
    })
    creation_id = container["id"]

    _wait_for_container(creation_id, token, timeout=600)

    published = _post(f"{ig_user}/media_publish", {
        "creation_id": creation_id,
        "access_token": token,
    })
    return published["id"]


def post_facebook(image_url: str, caption: str) -> str:
    """Publish to the Page's photo feed.

    Unlike Instagram this is a single call — the Page photos edge accepts a
    URL and publishes immediately, with no container to poll.
    """
    published = _post(f"{config.FB_PAGE_ID()}/photos", {
        "url": image_url,
        "caption": caption,
        "published": "true",
        "access_token": _page_token(),
    })
    return published.get("post_id") or published["id"]


def _upload(url: str, data: bytes, token: str) -> None:
    """Send a video's bytes straight to Meta, so it needs no hosting."""
    resp = requests.post(url, data=data, timeout=180, headers={
        "Authorization": f"OAuth {token}", "offset": "0",
        "file_size": str(len(data))})
    if resp.status_code != 200 or not resp.json().get("success"):
        raise RuntimeError(f"Meta video upload failed ({resp.status_code}): "
                           f"{resp.text[:300]}")


def _carousel_container(items: list, caption: str, token: str) -> str:
    """A CAROUSEL container ready to publish. Items are URLs or MP4 bytes."""
    ig_user = config.IG_USER_ID()
    children = []
    for item in items:
        data = {"is_carousel_item": "true", "access_token": token}
        if isinstance(item, bytes):
            child = _post(f"{ig_user}/media", {
                **data, "media_type": "VIDEO", "upload_type": "resumable"})
            _upload(child["uri"], item, token)
        else:
            child = _post(f"{ig_user}/media", {**data, "image_url": item})
        _wait_for_container(child["id"], token, timeout=300)
        children.append(child["id"])

    parent = _post(f"{ig_user}/media", {
        "media_type": "CAROUSEL",
        "children": ",".join(children),
        "caption": caption,
        "access_token": token,
    })["id"]
    _wait_for_container(parent, token, timeout=300)
    return parent


def post_instagram_carousel(image_urls: list[str], caption: str,
                            videos: list[bytes] | None = None,
                            video_caption: str = "") -> str:
    """Publish 2-10 slides as one carousel post, with music when it can.

    `videos` are the same slides as MP4s. If Instagram will not take them the
    pictures go up instead -- but only while nothing has been published, so a
    failure can never put the same post up twice.
    """
    token = config.META_TOKEN()
    parent = None
    if videos:
        try:
            parent = _carousel_container(videos, video_caption or caption, token)
        except Exception as e:
            print(f"  slides with music failed ({e}); posting them as pictures")
    if parent is None:
        parent = _carousel_container(image_urls, caption, token)

    published = _post(f"{config.IG_USER_ID()}/media_publish", {
        "creation_id": parent,
        "access_token": token,
    })
    return published["id"]


def post_facebook_reel(mp4: bytes, caption: str, image_url: str,
                       image_caption: str) -> str:
    """Publish a Reel to the Page, or the picture if the upload fails.

    Start, send the bytes, finish. Only the finish call publishes, so falling
    back is safe up to that point and not after it.
    """
    page = config.FB_PAGE_ID()
    try:
        token = _page_token()
        start = _post(f"{page}/video_reels",
                      {"upload_phase": "start", "access_token": token})
        _upload(start["upload_url"], mp4, token)
    except Exception as e:
        print(f"  Facebook Reel failed ({e}); posting the picture")
        return post_facebook(image_url, image_caption)
    _post(f"{page}/video_reels", {
        "upload_phase": "finish",
        "video_id": start["video_id"],
        "video_state": "PUBLISHED",
        "description": caption,
        "access_token": token,
    })
    return start["video_id"]


def post_facebook_album(image_urls: list[str], caption: str) -> str:
    """Publish several images as one Page post.

    Each photo is uploaded unpublished, then a single feed post attaches
    them all -- the Page equivalent of an Instagram carousel.
    """
    token = _page_token()
    page = config.FB_PAGE_ID()
    ids = [
        _post(f"{page}/photos", {
            "url": url,
            "published": "false",
            "access_token": token,
        })["id"]
        for url in image_urls
    ]
    data = {"message": caption, "access_token": token}
    for i, media_id in enumerate(ids):
        data[f"attached_media[{i}]"] = json.dumps({"media_fbid": media_id})
    return _post(f"{page}/feed", data)["id"]
