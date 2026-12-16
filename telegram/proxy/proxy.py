"""Bot API front end that streams file downloads instead of storing them.

getFile                      answered here, immediately; nothing is downloaded
/file/bot<token>/<path>      streamed from Telegram in order, held only in RAM
everything else              forwarded unchanged to the real Bot API server
"""
import asyncio
import base64
import hashlib
import json
import logging
import mimetypes
import os
import re
import struct
from collections import OrderedDict
from contextlib import aclosing
from pathlib import Path

from aiohttp import ClientError, ClientSession, ClientTimeout, web
from pyrogram import Client
from pyrogram.errors import BadRequest, FloodWait, RPCError, Unauthorized
from pyrogram.file_id import PHOTO_TYPES, FileId, FileType, ThumbnailSource, rle_encode

UPSTREAM = os.environ.get("UPSTREAM", "http://telegram-bot-api:8081").rstrip("/")
API_ID = int(os.environ["TELEGRAM_API_ID"])
API_HASH = os.environ["TELEGRAM_API_HASH"]
ALLOWED_BOTS = set(filter(None, re.split(r"[,\s]+", os.environ.get("ALLOWED_BOTS", ""))))
MAX_DOWNLOADS = int(os.environ.get("MAX_DOWNLOADS_PER_BOT", "8"))
SESSIONS = Path(os.environ.get("SESSION_DIR", "/data"))
CHUNK = 1024 * 1024  # size of the pieces the library yields

log = logging.getLogger("botapi-proxy")

# Folder names match the real server's; the extension is used when none is known.
FOLDERS = {
    FileType.THUMBNAIL: ("thumbnails", ".jpg"),
    FileType.CHAT_PHOTO: ("profile_photos", ".jpg"),
    FileType.PHOTO: ("photos", ".jpg"),
    FileType.VOICE: ("voice", ".oga"),
    FileType.VIDEO: ("videos", ".mp4"),
    FileType.DOCUMENT: ("documents", ""),
    FileType.DOCUMENT_AS_FILE: ("documents", ""),
    FileType.STICKER: ("stickers", ".webp"),
    FileType.AUDIO: ("music", ".mp3"),
    FileType.ANIMATION: ("animations", ".mp4"),
    FileType.VIDEO_NOTE: ("video_notes", ".mp4"),
}
FILE_PATH = re.compile(r"[a-z_]+/file_(\d+)_([A-Za-z0-9_-]+)(?:\.[A-Za-z0-9]{1,10})?")
HOP_HEADERS = {"host", "connection", "keep-alive", "transfer-encoding", "te", "trailer",
               "upgrade", "expect", "accept-encoding", "proxy-authorization", "proxy-connection"}

http: ClientSession
verified: set[str] = set()
logins: dict[str, asyncio.Task] = {}
seen: OrderedDict[str, tuple[int, str]] = OrderedDict()  # file_unique_id -> (size, extension)


def error(code, description, retry_after=None):
    body = {"ok": False, "error_code": code, "description": description}
    headers = {}
    if retry_after:
        body["parameters"] = {"retry_after": retry_after}
        headers["Retry-After"] = str(retry_after)
    return web.json_response(body, status=code, headers=headers)


class ApiError(Exception):
    def __init__(self, *args):
        self.response = error(*args)


# --- file details ------------------------------------------------------------

def extension(file):
    """Best extension for a file object found in a Bot API reply."""
    ext = Path(file.get("file_name") or "").suffix
    if re.fullmatch(r"\.[A-Za-z0-9]{1,10}", ext):
        return ext
    if file.get("is_video"):
        return ".webm"
    if file.get("is_animated"):
        return ".tgs"
    mime = file.get("mime_type") or ""
    return ".oga" if mime == "audio/ogg" else mimetypes.guess_extension(mime) or ""


def remember_files(node):
    """Note size and extension of every file mentioned in a reply passing through."""
    stack = [node]
    while stack:
        node = stack.pop()
        if isinstance(node, list):
            stack.extend(node)
        elif isinstance(node, dict):
            stack.extend(node.values())
            if "file_unique_id" in node and "file_id" in node:
                size, ext = node.get("file_size") or 0, extension(node)
                old = seen.pop(node["file_unique_id"], (0, ""))
                seen[node["file_unique_id"]] = (size or old[0], ext or old[1])
    while len(seen) > 50_000:
        seen.popitem(last=False)


def unique_id(f):
    """file_unique_id, computed the way TDLib does it."""
    if f.file_type not in PHOTO_TYPES:
        raw = struct.pack("<iq", 2, f.media_id)
    else:
        source = f.thumbnail_source
        if source == ThumbnailSource.THUMBNAIL:
            kind = {"a": 0, "c": 1}.get(f.thumbnail_size, ord(f.thumbnail_size) + 5)
            tail = bytes([kind])
        elif source == ThumbnailSource.CHAT_PHOTO_SMALL:
            tail = b"\0"
        elif source == ThumbnailSource.CHAT_PHOTO_BIG:
            tail = b"\1"
        elif source == ThumbnailSource.STICKER_SET_THUMBNAIL_VERSION:
            tail = b"\2" + struct.pack("<qi", f.sticker_set_id, f.sticker_set_version)
        else:
            tail = struct.pack("<qi", f.volume_id or 0, f.local_id or 0)
        raw = struct.pack("<iq", 1, f.media_id) + tail
    return base64.urlsafe_b64encode(rle_encode(raw)).decode().rstrip("=")


def decode(file_id):
    try:
        f = FileId.decode(file_id)
        if f.file_type in FOLDERS:
            return f, unique_id(f)
    except Exception:  # the decoder raises many kinds of error on malformed input
        pass
    raise ApiError(400, "Bad Request: invalid file_id")


# --- Telegram connection -----------------------------------------------------

async def verify(token):
    """Ask the real server once per token, so bad ones get its own error reply."""
    if ALLOWED_BOTS and token.split(":")[0] not in ALLOWED_BOTS:
        raise ApiError(401, "Unauthorized")
    if token in verified:
        return
    async with http.get(f"{UPSTREAM}/bot{token}/getMe") as r:
        reply = await r.json(content_type=None)
    if not reply.get("ok"):
        raise ApiError(reply.get("error_code", 502), reply.get("description", "Bad Gateway"))
    verified.add(token)


async def login(token):
    name = f"{token.split(':')[0]}_{hashlib.sha256(token.encode()).hexdigest()[:16]}"
    client = Client(name, api_id=API_ID, api_hash=API_HASH, bot_token=token, workdir=SESSIONS,
                    no_updates=True, max_concurrent_transmissions=MAX_DOWNLOADS)
    try:
        await client.start()
    except Unauthorized:
        (SESSIONS / f"{name}.session").unlink(missing_ok=True)
        raise
    log.warning("bot %s connected", token.split(":")[0])
    return client


def start_login(token):
    """Begin logging in, or join the login already running for this bot."""
    task = logins.get(token)
    if task is None:
        task = logins[token] = asyncio.create_task(login(token))

        def done(t):
            if t.cancelled() or t.exception():
                logins.pop(token, None)  # try again on the next request
        task.add_done_callback(done)
    return task


async def forget(token):
    """Telegram revoked this login: drop it so the next request starts afresh."""
    verified.discard(token)
    task = logins.pop(token, None)
    if task and task.done() and not task.exception():
        client = task.result()
        try:
            await client.stop()
        except Exception as e:
            log.warning("closing revoked session: %s", type(e).__name__)
        (SESSIONS / f"{client.name}.session").unlink(missing_ok=True)


# --- handlers ----------------------------------------------------------------

async def get_file(request, token):
    await verify(token)
    start_login(token)  # connect in the background, ready for the download
    args = dict(request.query)
    if request.can_read_body:
        if request.content_type == "application/json":
            try:
                body = await request.json()
            except ValueError:
                return error(400, "Bad Request: can't parse JSON object")
            args |= body if isinstance(body, dict) else {}
        else:
            args |= await request.post()
    file_id = str(args.get("file_id") or "")
    if not file_id:
        return error(400, "Bad Request: file_id not specified")

    f, unique = decode(file_id)
    size, ext = seen.get(unique, (0, ""))
    folder, default_ext = FOLDERS[f.file_type]
    result = {"file_id": file_id, "file_unique_id": unique}
    if size:
        result["file_size"] = size
    # The path carries all a download needs, so links survive a restart.
    result["file_path"] = f"{folder}/file_{size}_{file_id}{ext or default_ext}"
    return web.json_response({"ok": True, "result": result})


async def download(request):
    token = request.match_info["token"]
    match = FILE_PATH.fullmatch(request.match_info["path"])
    if not match:
        return error(404, "Not Found")
    size, file_id = int(match[1]), match[2]
    decode(file_id)

    # Strictly sequential: there is no stored copy to jump around in.
    if request.headers.get("Range", "bytes=0-").replace(" ", "") != "bytes=0-":
        response = error(416, "Range Not Satisfiable: file is streamed from the start only")
        response.headers["Accept-Ranges"] = "none"
        response.headers["Content-Range"] = f"bytes */{size or '*'}"
        return response

    await verify(token)
    client = await asyncio.shield(start_login(token))
    response = web.StreamResponse(headers={
        "Content-Type": "application/octet-stream",
        "Accept-Ranges": "none",
        "X-Accel-Buffering": "no",  # stops nginx from spooling the stream to disk
    })
    if size:
        response.content_length = size
    if request.method == "HEAD":
        await response.prepare(request)
        return response

    limit = -(-size // CHUNK)  # 0 means until the end
    sent = 0
    try:
        async with aclosing(client.stream_media(file_id, limit=limit)) as chunks:
            async for chunk in chunks:
                if not response.prepared:  # first piece arrived, so the file exists
                    await response.prepare(request)
                await response.write(chunk)  # waits while the reader is slow
                sent += len(chunk)
    except (RPCError, OSError, TimeoutError) as e:
        if isinstance(e, Unauthorized):
            await forget(token)
        if not response.prepared:
            raise
        log.warning("download stopped after %d bytes: %s", sent, type(e).__name__)
        return abort(request, response)
    if not response.prepared:
        return error(404, "Not Found")
    if size and sent != size:
        log.warning("download ended at %d of %d bytes", sent, size)
        return abort(request, response)
    await response.write_eof()
    return response


def abort(request, response):
    """Cut the connection, so a partial file can't pass for a complete one."""
    if request.transport:
        request.transport.abort()
    return response


async def forward(request):
    headers = {k: v for k, v in request.headers.items() if k.lower() not in HOP_HEADERS}
    headers["Accept-Encoding"] = "identity"
    body = request.content if request.can_read_body else None
    async with http.request(request.method, UPSTREAM + request.raw_path, headers=headers,
                            data=body, allow_redirects=False) as r:
        payload = await r.read()
        try:
            remember_files(json.loads(payload))
        except ValueError:
            pass
        keep = {k: v for k, v in r.headers.items() if k in ("Content-Type", "Retry-After")}
        return web.Response(status=r.status, body=payload, headers=keep)


async def method(request):
    if request.match_info["method"].lower() == "getfile":
        return await get_file(request, request.match_info["token"])
    if ALLOWED_BOTS and request.match_info["token"].split(":")[0] not in ALLOWED_BOTS:
        return error(401, "Unauthorized")
    return await forward(request)


@web.middleware
async def errors(request, handler):
    try:
        return await handler(request)
    except ApiError as e:
        return e.response
    except FloodWait as e:
        return error(429, f"Too Many Requests: retry after {e.value}", int(e.value))
    except Unauthorized:
        return error(401, "Unauthorized")
    except BadRequest as e:
        log.warning("Telegram refused a download: %s", e.ID)
        return error(404, "Not Found")
    except web.HTTPException as e:
        return error(e.status, e.reason)
    except (ClientError, RPCError, OSError, TimeoutError) as e:
        log.warning("gateway error: %s", type(e).__name__)
        return error(502, "Bad Gateway")


async def lifespan(app):
    global http
    http = ClientSession(timeout=ClientTimeout(total=None, sock_connect=15))
    yield
    for task in list(logins.values()):
        if task.done() and not task.cancelled() and not task.exception():
            await task.result().stop()
    await http.close()


def make_app():
    app = web.Application(middlewares=[errors])
    app.cleanup_ctx.append(lifespan)
    app.router.add_get(r"/file/bot{token:\d+:[A-Za-z0-9_-]+}/{path:.+}", download)
    app.router.add_route("*", r"/bot{token:\d+:[A-Za-z0-9_-]+}/{method:.+}", method)
    return app


if __name__ == "__main__":
    logging.basicConfig(level=logging.WARNING, format="%(asctime)s %(name)s %(message)s")
    web.run_app(make_app(), port=8081, access_log=None, handler_cancellation=True)
