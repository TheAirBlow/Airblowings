#!/usr/bin/env python3
"""Encrypted backups to a Telegram group, streamed from start to finish.

  source -> zstd -> age (public key) -> parts -> Bot API -> one album

  backup.py [job ...] [-f PATH]   back up, see below
  backup.py restore [PATH ...]    restore downloaded archives, see restore -h
  backup.py list                  show which files the files backup contains

Example /etc/cron.d/backup, every day at 04:17:
  17 4 * * * root nice ionice -c3 /opt/docker/backup/backup.py 2>&1 | logger -t backup
"""
import argparse
import fcntl
import getpass
import http.client
import json
import logging
import os
import re
import secrets
import select
import signal
import stat
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
from pathlib import Path
from urllib.parse import urlsplit

HERE = Path(__file__).resolve().parent
BLOCK = 256 * 1024
ALBUM = 10  # Telegram's limit
RETRY_DELAYS = (300, 900, 3600)  # seconds before each new try, then it gives up

# Paths relative to ROOT. Everything that isn't listed is backed up.
EXCLUDE = {
    "databases/data",   # dumped separately
    "grafana/data",     # dashboards and users live in postgres
    "monitoring/data",  # prometheus and pushgateway
    "telegram/data",    # login sessions, recreated on start
    "youtify/logs",
    "nextcloud/html",
    "caddy/html",
    "vaultwarden/data/icon_cache"
}

# The credentials are already in the containers' environment.
DUMPS = {
    "postgres": ("postgres", "sql", 'exec pg_dumpall -U "$POSTGRES_USER"'),
    "mongo": ("mongo", "archive",
              'exec mongodump --archive -u "$MONGO_INITDB_ROOT_USERNAME" '
              '-p "$MONGO_INITDB_ROOT_PASSWORD" --authenticationDatabase admin'),
}
JOBS = ("files", *DUMPS)

log = logging.getLogger("backup")


class Failure(Exception):
    pass


class RateLimit(Failure):
    def __init__(self, text, seconds):
        super().__init__(text)
        self.seconds = seconds


# --- settings ----------------------------------------------------------------

def load_env():
    env, path = {}, HERE / ".env"
    if path.exists():
        for line in path.read_text().splitlines():
            key, sep, value = line.strip().partition("=")
            if sep and not key.startswith("#"):
                env[key.strip()] = value.strip().strip("\"'")
    return {**env, **os.environ}


def parse_units(text, units):
    match = re.fullmatch(r"(\d+)([a-z]?)", text.strip().lower())
    if not match or match[2] not in units or not int(match[1]):
        sys.exit(f"error: can't understand '{text}'")
    return int(match[1]) * units[match[2]]


def need(key):
    return ENV.get(key) or sys.exit(f"error: {key} is not set in {HERE / '.env'}")


ENV = load_env()
ROOT = Path(ENV.get("ROOT") or (HERE.parent if HERE.name == "backup" else "/opt/docker")).resolve()
PART_SIZE = parse_units(ENV.get("PART_SIZE") or "1900m", {"": 1, "k": 1 << 10, "m": 1 << 20, "g": 1 << 30})
EXCLUDE |= {p.strip().strip("/") for p in ENV.get("EXCLUDE", "").split(",") if p.strip()}


# --- telegram ----------------------------------------------------------------

class Refused(Exception):
    pass


def until_refused(blocks, connection):
    """Stop sending as soon as there is a reply, as it would be lost otherwise."""
    for block in blocks:
        if select.select([connection.sock], [], [], 0)[0]:
            raise Refused
        yield block


def request(method, body, content_type):
    url = urlsplit(ENV.get("API_URL") or "http://127.0.0.1:8005")
    secure = url.scheme == "https"
    connection = (http.client.HTTPSConnection if secure else http.client.HTTPConnection)(url.netloc, timeout=900)
    chunked = not isinstance(body, bytes)
    headers = {"Content-Type": content_type}
    if chunked:
        headers["Transfer-Encoding"] = "chunked"
        body = until_refused(body, connection)
    try:
        try:
            connection.request("POST", f"{url.path.rstrip('/')}/bot{need('BOT_TOKEN')}/{method}",
                               body, headers, encode_chunked=chunked)
        except (Refused, BrokenPipeError, ConnectionResetError):
            pass  # the reply says why
        reply = json.loads(connection.getresponse().read())
    except (OSError, http.client.HTTPException, ValueError) as e:
        raise Failure(f"{method}: {type(e).__name__}: {e}") from e
    finally:
        connection.close()
    if not reply.get("ok"):
        text = f"{method}: {reply.get('description')}"
        if wait := reply.get("parameters", {}).get("retry_after"):
            raise RateLimit(text, wait)
        raise Failure(text)
    return reply["result"]


def call(method, **fields):
    """An ordinary request, waiting out rate limits."""
    body = json.dumps({"chat_id": need("CHAT_ID"), **fields}).encode()
    for _ in range(5):
        try:
            return request(method, body, "application/json")
        except RateLimit as e:
            time.sleep(e.seconds)
    raise Failure(f"{method}: still rate limited")


def wait_until_ready():
    """The proxy and the Bot API server need a moment after a start."""
    deadline = time.monotonic() + 60
    while True:
        try:
            return request("getMe", b"{}", "application/json")
        except Failure as e:
            if time.monotonic() > deadline:
                raise
            log.info("waiting for the Bot API: %s", e)
            time.sleep(5)


def upload(name, blocks):
    """Upload a file that is still being produced, without posting it. Returns its file_id."""
    boundary = secrets.token_hex(16)

    def body():
        yield (f'--{boundary}\r\nContent-Disposition: form-data; name="chat_id"\r\n\r\n{need("CHAT_ID")}\r\n'
               f'--{boundary}\r\nContent-Disposition: form-data; name="document"; filename="{name}"\r\n'
               "Content-Type: application/octet-stream\r\n\r\n").encode()
        yield from blocks
        yield f"\r\n--{boundary}--\r\n".encode()

    return request("uploadDocument", body(), f"multipart/form-data; boundary={boundary}")["file_id"]


def post(file_ids):
    """Post uploaded files as one album, or as several if there are too many."""
    thread = {"message_thread_id": ENV["THREAD_ID"]} if ENV.get("THREAD_ID") else {}
    albums = -(-len(file_ids) // ALBUM)
    sent = []
    try:
        for i in range(albums):  # spread evenly, as an album needs at least two files
            group = file_ids[len(file_ids) * i // albums:len(file_ids) * (i + 1) // albums]
            if len(group) == 1:
                sent.append(call("sendDocument", document=group[0], **thread))
            else:
                media = [{"type": "document", "media": file_id} for file_id in group]
                sent += call("sendMediaGroup", media=media, **thread)
    except BaseException:
        for message in sent:
            try:
                call("deleteMessage", message_id=message["message_id"])
            except Failure as e:
                log.warning("leftover message: %s", e)
        raise


# --- files -------------------------------------------------------------------

def walk(path, name):
    """Yield (path, name in the archive), never following symlinks."""
    with os.scandir(path) as entries:
        entries = sorted(entries, key=lambda e: e.name)
    for entry in entries:
        inner = f"{name}/{entry.name}" if name else entry.name
        if inner in EXCLUDE:
            continue
        yield entry.path, inner
        if entry.is_dir(follow_symlinks=False):
            try:
                yield from walk(entry.path, inner)
            except FileNotFoundError:
                pass  # removed meanwhile


class Exactly:
    """Reads exactly as many bytes as the tar header promised, whatever the file does."""

    def __init__(self, file, size, name):
        self.file, self.left, self.name = file, size, name

    def read(self, count):
        count = min(count, self.left)
        data = self.file.read(count)
        if len(data) < count:
            log.warning("%s shrank while being read", self.name)
            data += bytes(count - len(data))
        self.left -= len(data)
        return data


def write_tar(out):
    with tarfile.open(fileobj=out, mode="w|", format=tarfile.PAX_FORMAT, bufsize=BLOCK) as tar:
        for path, name in walk(ROOT, ""):
            try:
                if stat.S_ISREG(os.lstat(path).st_mode):
                    with open(path, "rb") as file:
                        info = tar.gettarinfo(arcname=name, fileobj=file)
                        tar.addfile(info, Exactly(file, info.size, name) if info.isreg() else None)
                elif info := tar.gettarinfo(path, name):  # None for sockets
                    tar.addfile(info)
            except FileNotFoundError:
                log.info("%s disappeared, skipped", name)
            tar.members.clear()  # otherwise it remembers every file


# --- pipeline ----------------------------------------------------------------

class Pipeline:
    """source | zstd | age. Reading stops with an error unless every step succeeded."""

    def __init__(self, job):
        self.steps, self.error, self.thread = {}, None, None
        recipients = [a for r in need("AGE_RECIPIENT").split(",") for a in ("-r", r.strip())]
        source = open(job, "rb") if isinstance(job, Path) else subprocess.PIPE
        if job in DUMPS:
            service, _, command = DUMPS[job]
            source = self.start(job, ["docker", "compose", "exec", "-T", service, "sh", "-c", command],
                                subprocess.DEVNULL, cwd=ROOT / "databases")
        compressed = self.start("zstd", ["zstd", "-q", "-c", "-3", "-T1"], source)
        self.output = self.start("age", ["age", *recipients], compressed)
        if job == "files":
            self.thread = threading.Thread(target=self.feed, args=(self.steps["zstd"].stdin,), daemon=True)
            self.thread.start()

    def start(self, name, command, stdin, **options):
        try:
            process = subprocess.Popen(command, stdin=stdin, stdout=subprocess.PIPE, **options)
        except OSError as e:
            self.close()
            raise Failure(f"can't start {name}: {e}") from e
        finally:
            if hasattr(stdin, "close"):
                stdin.close()  # the child has its own copy
        self.steps[name] = process
        return process.stdout

    def feed(self, pipe):
        try:
            with pipe:
                write_tar(pipe)
        except Exception as e:  # handed over to the reading side
            self.error = e

    def read(self):
        """Next block, or b"" once everything has finished successfully."""
        if block := self.output.read(BLOCK):
            return block
        # age finishes neatly even if its input was cut short, so ask every step.
        if self.thread:
            self.thread.join()
        failed = [f"{name} exited with {p.returncode}" for name, p in self.steps.items() if p.wait()]
        if self.error:
            failed.append(f"reading files: {type(self.error).__name__}: {self.error}")
        if failed:
            raise Failure(", ".join(failed))
        return b""

    def close(self):
        for process in self.steps.values():
            if process.poll() is None:
                process.kill()
            process.wait()
            process.stdout.close()
        if self.thread:
            self.thread.join()


def archive_name(job, stamp):
    if isinstance(job, Path):  # name.tar.gz -> name-<stamp>.tar.gz
        name = re.sub(r'["\\\r\n]', "_", job.name)
        extension = re.search(r"(?<!^)((\.tar)?\.[^.]+)?$", name)[0]
        stem = name.removesuffix(extension)
        if stem in JOBS:
            stem += "_"  # or restoring it would take it for a real one
    else:
        stem, extension = job, "." + (DUMPS[job][1] if job in DUMPS else "tar")
    return f"{stem}-{stamp}{extension}.zst.age"


def backup(job, stamp):
    """Upload one complete backup and return the file_ids of its parts."""
    file_ids, total = [], 0
    pipeline = Pipeline(job)
    try:
        block = pipeline.read()
        while block:
            size = 0

            def part():
                nonlocal block, size
                while block and size < PART_SIZE:
                    now, rest = block[:PART_SIZE - size], block[PART_SIZE - size:]
                    size += len(now)
                    yield now
                    block = rest or pipeline.read()  # raises before the upload is completed

            name = f"{archive_name(job, stamp)}.{len(file_ids) + 1:03}"
            log.info("uploading %s", name)
            file_ids.append(upload(name, part()))
            total += size
    finally:
        pipeline.close()
    log.info("%s uploaded, %d bytes in %d part(s)", job, total, len(file_ids))
    return file_ids


# --- running ------------------------------------------------------------------

def running_services():
    process = stack("ps", "--services", "--status", "running", stdout=subprocess.PIPE, text=True)
    services = process.communicate()[0].split()
    if process.returncode:
        raise Failure(f"docker compose ps exited with {process.returncode}")
    return services


def attempt(jobs):
    """Back up the given jobs and post them together. Returns {job: error}."""
    errors, file_ids = {}, []
    stamp = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
    try:
        wait_until_ready()
    except Failure as e:
        log.error("%s", e)
        return dict.fromkeys(jobs, str(e))
    skipped = []
    for job in jobs:
        try:
            if job in DUMPS and DUMPS[job][0] not in running_services():
                log.warning("%s is not running, skipped", job)
                skipped.append(job)
                continue
            file_ids += backup(job, stamp)
        except (Failure, OSError) as e:
            errors[job] = str(e)
    good = [job for job in jobs if job not in errors and job not in skipped]
    if good:
        try:
            post(file_ids)
            log.info("posted %s", ", ".join(map(str, good)))
        except Failure as e:
            errors |= dict.fromkeys(good, str(e))
    for job, text in errors.items():
        log.error("%s failed: %s", job, text)
    return errors


def run(jobs):
    """Try until every job has succeeded or the retries are used up. Returns {job: error}."""
    errors = attempt(jobs)
    for delay in RETRY_DELAYS:
        if not errors:
            break
        log.info("retrying %s in %d minutes", ", ".join(map(str, errors)), delay // 60)
        time.sleep(delay)
        errors = attempt(list(errors))
    if errors:
        thread = {"message_thread_id": ENV["THREAD_ID"]} if ENV.get("THREAD_ID") else {}
        text = "\n".join(f"{job}: {error[:500]}" for job, error in errors.items())
        try:
            call("sendMessage", text=f"❌ backup failed\n{text}", **thread)
        except Failure as e:
            log.error("couldn't report it: %s", e)
    return errors


def stack(*command, **options):
    """Run docker compose for the databases."""
    return subprocess.Popen(["docker", "compose", *command], cwd=ROOT / "databases", **options)


# --- restoring ---------------------------------------------------------------

ARCHIVE = re.compile(r"(?P<name>.+)-(?P<stamp>\d{8}T\d{6}Z)(?P<ext>\..+)?\.zst\.age(\.(?P<part>\d{3,}))?")
CREATE_DATABASE = re.compile(rb'CREATE DATABASE ("(?:[^"]|"")+"|\S+) ')


class Archive:
    def __init__(self, directory, name, stamp, ext):
        self.directory, self.name, self.stamp, self.ext = directory, name, stamp, ext or ""
        self.parts, self.databases = {}, []

    @property
    def title(self):  # what it was before compression and encryption
        return f"{self.name}-{self.stamp}{self.ext}"

    @property
    def job(self):
        kinds = {"files": ".tar", **{job: f".{kind}" for job, (_, kind, _) in DUMPS.items()}}
        return self.name if kinds.get(self.name) == self.ext else None

    def files(self):
        missing = set(range(1, max(self.parts) + 1)) - set(self.parts)
        if missing:
            raise Failure(f"{self.title}: part {', '.join(f'{n:03}' for n in sorted(missing))} is missing")
        return [self.parts[n] for n in sorted(self.parts)]


def scan(directory):
    found = {}
    for path in directory.iterdir():
        if match := ARCHIVE.fullmatch(path.name):
            key = match["name"], match["stamp"], match["ext"]
            found.setdefault(key, Archive(directory, *key)).parts[int(match["part"] or 1)] = path
    return found


def find_archives(paths):
    """The given archives, or the newest of each kind in a folder."""
    chosen = []
    for path in paths or [Path.cwd()]:
        if path.is_dir():
            newest = {}
            for (name, stamp, ext), archive in sorted(scan(path).items(), key=lambda item: item[0][1]):
                newest[name, ext] = archive
            if not newest:
                raise Failure(f"there are no archives in {path}")
            chosen += newest.values()
        else:
            match = ARCHIVE.fullmatch(path.name)
            archive = match and path.parent.is_dir() and \
                scan(path.parent).get((match["name"], match["stamp"], match["ext"]))
            if not archive:
                raise Failure(f"{path} is not an archive made by this script")
            if archive.title not in [a.title for a in chosen]:  # several parts of one may be given
                chosen.append(archive)
    return sorted(chosen, key=lambda a: JOBS.index(a.job) if a.job else len(JOBS))


def decrypt(archive, key, consume):
    """Pass the original content to consume(pipe), then make sure all of it was good."""
    steps = []
    try:
        pipe = subprocess.DEVNULL
        for command in (["cat", "--", *archive.files()], ["age", "-d", "-i", key], ["zstd", "-dqc"]):
            fds = [int(key.rpartition("/")[2])] if key.startswith("/dev/fd/") else []
            step = subprocess.Popen(command, stdin=pipe, stdout=subprocess.PIPE, pass_fds=fds)
            if steps:
                pipe.close()
            steps.append(step)
            pipe = step.stdout
        consume(pipe)
        if pipe.read(1):
            raise Failure(f"{archive.title}: not everything was used")
        if any([step.wait() for step in steps]):
            raise Failure(f"{archive.title}: wrong key, or damaged or incomplete archive")
    finally:
        for step in steps:
            step.stdout.close()
            if step.poll() is None:
                step.kill()
            step.wait()


def check(archive):
    """Returns a consumer that only reads, noting which databases a Postgres dump replaces."""
    def consume(pipe):
        if archive.job != "postgres":
            while pipe.read(BLOCK):
                pass
            return
        in_data = False
        for line in pipe:
            if in_data:
                in_data = line != b"\\.\n"
            elif line.startswith(b"COPY ") and line.endswith(b" FROM stdin;\n"):
                in_data = True
            elif match := CREATE_DATABASE.match(line):
                archive.databases.append(match[1])
    return consume


def into(process, name, before=b""):
    """Returns a consumer that feeds a process."""
    def consume(pipe):
        try:
            with process.stdin as stdin:
                stdin.write(before)
                while block := pipe.read(BLOCK):
                    stdin.write(block)
        except BrokenPipeError:
            pass  # its exit status says more
        finally:
            if process.wait():
                raise Failure(f"{name} exited with {process.returncode}")
    return consume


def restore_files(archive, key, target):
    target.mkdir(parents=True, exist_ok=True)
    decrypt(archive, key, into(subprocess.Popen(
        ["tar", "-xp", "--numeric-owner", "-C", target], stdin=subprocess.PIPE), "tar"))


def restore_postgres(archive, key):
    # The dump only creates things, so what it contains has to go first. Connected to template1,
    # even the postgres database can be replaced.
    drops = b"".join(b"DROP DATABASE IF EXISTS %s WITH (FORCE);\n" % name for name in [*archive.databases, b"postgres"])
    with tempfile.TemporaryFile() as messages:
        psql = stack("exec", "-T", "postgres", "sh", "-c", 'exec psql -X -q -U "$POSTGRES_USER" -d template1',
                     stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=messages)
        decrypt(archive, key, into(psql, "psql", drops + b"CREATE DATABASE postgres TEMPLATE template0;\n"))
        messages.seek(0)
        errors = [line for line in messages.read().decode(errors="replace").splitlines()
                  if re.search(r"\b(ERROR|FATAL|PANIC):", line)  # existing roles are updated instead
                  and not re.search(r'role ".*" already exists', line)]
    if errors:
        raise Failure(f"psql reported {len(errors)} error(s):\n  " + "\n  ".join(errors[:20]))


def restore_mongo(archive, key):
    decrypt(archive, key, into(stack(
        "exec", "-T", "mongo", "sh", "-c",
        'exec mongorestore --archive --drop -u "$MONGO_INITDB_ROOT_USERNAME" '
        '-p "$MONGO_INITDB_ROOT_PASSWORD" --authenticationDatabase admin', stdin=subprocess.PIPE), "mongorestore"))


def save(archive, key, path):
    def consume(pipe):
        with open(path, "xb") as file:
            while block := pipe.read(BLOCK):
                file.write(block)
    decrypt(archive, key, consume)


def load_key(path):
    """Path of the private key. A typed one is kept in memory only."""
    if path or Path("key.txt").is_file():
        path = Path(path or "key.txt").absolute()
        if not path.is_file():
            raise Failure(f"there is no key at {path}")
        return str(path)
    fd = os.memfd_create("key")
    os.write(fd, getpass.getpass("Private key (AGE-SECRET-KEY-1...): ").strip().encode() + b"\n")
    return f"/dev/fd/{fd}"


def restore(args):
    archives, plan = find_archives(args.paths), []
    for archive in archives:
        if archive.job == "files":
            target = args.output or ROOT
            plan.append((archive, f"unpack into {target}, overwriting files", restore_files, (target,)))
        elif archive.job and not args.output:
            what = "replace its databases in" if archive.job == "postgres" else "replace its collections in"
            plan.append((archive, f"{what} {archive.job}", globals()[f"restore_{archive.job}"], ()))
        else:
            path = (args.output or Path.cwd()) / archive.title
            if path.exists():
                raise Failure(f"{path} already exists")
            plan.append((archive, f"save as {path}", save, (path,)))

    for archive, action, _, _ in plan:
        size = sum(path.stat().st_size for path in archive.files())
        when = time.strftime("%Y-%m-%d %H:%M UTC", time.strptime(archive.stamp, "%Y%m%dT%H%M%SZ"))
        print(f"{archive.name}{archive.ext}, {when}, {size / 1e6:,.1f} MB in {len(archive.parts)} part(s)\n  -> {action}")
    key = load_key(args.key)

    for archive, *_ in plan:
        log.info("checking %s", archive.title)
        decrypt(archive, key, check(archive))
        if archive.databases and not args.output:
            print("databases to replace:", ", ".join(n.decode(errors="replace") for n in [*archive.databases, b"postgres"]))
    if not args.yes:
        if not args.output:
            print("Current data is overwritten. Stop the apps that use it first, but not the databases.")
        if input("Everything is intact. Type yes to restore: ").strip().lower() != "yes":
            raise Failure("nothing was changed")

    for archive, _, action, arguments in plan:
        log.info("restoring %s", archive.title)
        if action in (restore_postgres, restore_mongo) and \
                stack("up", "-d", "--wait", archive.job).wait():
            raise Failure(f"can't start {archive.job}")
        if args.output:
            args.output.mkdir(parents=True, exist_ok=True)
        action(archive, key, *arguments)
    log.info("restored %s", ", ".join(archive.title for archive in archives))


# --- command line ------------------------------------------------------------

def parse_backup(argv):
    def job(text):
        if text not in JOBS:
            raise argparse.ArgumentTypeError(f"'{text}' is not one of {', '.join(JOBS)} (use -f to send a file)")
        return text

    def readable_file(text):
        path = Path(text).absolute()
        if not path.is_file():
            raise argparse.ArgumentTypeError(f"there is no file '{text}'")
        return path

    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("jobs", nargs="*", type=job, metavar="job",
                        help=f"what to back up: {', '.join(JOBS)} (default: all of them)")
    parser.add_argument("-f", "--file", action="append", default=[], type=readable_file, metavar="PATH",
                        help="encrypt and send this file instead, or as well if jobs are given; repeatable")
    return parser.parse_args(argv)


def parse_restore(argv):
    parser = argparse.ArgumentParser(prog="backup.py restore", description="Restore downloaded archives. "
                                     "Everything is checked first, then you are asked before anything changes.")
    parser.add_argument("paths", nargs="*", type=lambda text: Path(text).absolute(), metavar="PATH",
                        help="any part of an archive, or a folder to take the newest of each kind from "
                             "(default: the current folder)")
    parser.add_argument("-k", "--key", metavar="PATH",
                        help="private key (default: key.txt in the current folder, or else you are asked for it)")
    parser.add_argument("-o", "--output", type=lambda text: Path(text).absolute(), metavar="DIR",
                        help="only unpack into this folder, without touching the databases")
    parser.add_argument("-y", "--yes", action="store_true", help="don't ask")
    return parser.parse_args(argv)


def main():
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    command = sys.argv[1] if sys.argv[1:] and sys.argv[1] in ("restore", "list") else "backup"
    if command == "list":
        for path, name in walk(ROOT, ""):
            if not os.path.isdir(path) or os.path.islink(path):
                print(f"{os.lstat(path).st_size:>14,}  {name}")
        return
    args = parse_restore(sys.argv[2:]) if command == "restore" else parse_backup(sys.argv[1:])

    os.environ["PATH"] = os.environ.get("PATH", os.defpath) + ":/usr/local/bin:/usr/bin:/bin"  # cron's is minimal
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(143))  # so that a stop cleans up too
    lock = open(__file__)
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        sys.exit("error: another backup or restore is still running")

    if command == "restore":
        try:
            return restore(args)
        except (Failure, OSError, EOFError) as e:
            sys.exit(f"error: {str(e) or 'no answer, nothing was changed'}")
    for key in ("BOT_TOKEN", "CHAT_ID", "AGE_RECIPIENT"):
        need(key)
    wanted = args.jobs or ([] if args.file else JOBS)
    sys.exit(1 if run([job for job in JOBS if job in wanted] + list(dict.fromkeys(args.file))) else 0)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        sys.exit(130)
