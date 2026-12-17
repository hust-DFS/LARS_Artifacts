"""Read symptoms and log observations for diagnosis. Load labels separately for scoring."""
from __future__ import annotations

import re
from collections import Counter, OrderedDict, defaultdict
from datetime import datetime, timedelta
from hashlib import blake2s
from pathlib import Path
from typing import Iterator

_LOG = re.compile(r"C[0-9]{1,2}\.(?:instance-[0-9]+|host-[A-Za-z]-[0-9a-fA-F]{8,32})\.log")
_STAMP = re.compile(rb"^\d{4}-\d\d-\d\d \d\d:\d\d:\d\d(?:\.\d+)? ")
_REPLAY = re.compile(rb"^\s*-?\d+>\s+")
_THREAD = re.compile(rb"([0-9a-fA-F]{8,16})\s+(?:TRACE|DEBUG|INFO|WARN|ERROR|FATAL)\b")
_SENSITIVE = re.compile(
    r"(?i)\b(?:password|passwd|secret|api[_-]?key|(?:access[_-]?|refresh[_-]?)?token|authorization|bearer|"
    r"cmd_from|cmd|private[_ -]key|cookie|credentials?|access[_-]?key|sessionid)\b|"
    r"https?://|\bsk-[a-z0-9]{8,}|[\w.+-]+@[\w.-]+\.\w+|"
    r"(?:\d{1,3}\.){3}\d{1,3}|(?:[0-9a-f]{0,4}:){3,}[0-9a-f:]+"
)
_OPAQUE = re.compile(
    r"(?i)\b(?:uuid|ip|host|id)-[a-z]-[a-f0-9]{8,}\b|"
    r"\b0x[a-f0-9]{6,}\b|"
    r"\b[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}\b"
    r"|\b[a-f0-9]{12,}\b"
)
_BLOCK = 4 * 1024 * 1024
_MAX_LINE = 32 * 1024
_MAX_OBSERVATIONS = 56
_MAX_SERIES = 16
_EVENTS = {
    "crash": (b"fatal", b"aborted", b"panic", b"segfault"),
    "error": (b" error ", b"failed", b"exception"),
    "startup": (b"global_init", b"restart", b"starting ", b"software version"),
    "lifecycle": (b" version ", b"is_up ", b"shutdown"),
    "timeout": (b"timeout", b"timed out", b"blocked"),
    "scheduling": (b"sleep", b"wakeup", b"queue", b"wait"),
    "progress": (b"speed:", b"throughput", b"bandwidth", b"active:", b"latency"),
    "state": (b"degraded", b"unavailable", b"offline", b"retry"),
    "operation": (b"do_", b"set_", b"handle_", b"before_", b"after_"),
    "transport": (b"route", b"forward", b"connect", b"_ack"),
    "warning": (b" warn ", b" warning "),
}


def _template(text: str) -> str:
    body = text.split(maxsplit=2)[-1]
    body = re.sub(r"^T[0-9a-f]{12} ", "", body)
    return re.sub(r"\b[0-9][0-9a-f.]*\b", "#", body.lower())[:124]


def _inside(parent: Path, name: str) -> Path:
    path = parent / name
    if path.is_symlink() or path.resolve().parent != parent.resolve():
        raise ValueError("Case files must be local children of their original directory")
    return path


def _case(path: Path, case_id: str) -> Path:
    if not re.fullmatch(r"[0-9]+", str(case_id)):
        raise ValueError("Expected a numeric case ID")
    return _inside(Path(path), str(case_id))


def _section(case: Path, title: str) -> str:
    document = _inside(_inside(case, title), title + ".md")
    text = document.read_text(encoding="utf-8-sig")
    return re.sub(r"^#\s+" + re.escape(title) + r"\s*(?:\n|$)", "", text).strip()


def _logs(case: Path) -> list[Path]:
    folder = _inside(case, "Diagnostic evidence")
    return sorted((_inside(folder, p.name) for p in folder.iterdir()
                   if _LOG.fullmatch(p.name) and p.is_file()),
                  key=lambda p: (p.stat().st_size, p.name))


def _blocks(log: Path) -> Iterator[tuple[int, bytes]]:
    """Read newline-aligned blocks. Bound memory even for corrupt long records."""
    with log.open("rb") as stream:
        while True:
            offset = stream.tell()
            chunk = stream.read(_BLOCK)
            if not chunk:
                return
            if not chunk.endswith(b"\n"):
                tail = stream.readline(_MAX_LINE + 1)
                if len(tail) > _MAX_LINE and not tail.endswith(b"\n"):
                    while tail and not tail.endswith(b"\n"):
                        tail = stream.readline(_MAX_LINE)
                    chunk = chunk[:chunk.rfind(b"\n") + 1]
                else:
                    chunk += tail
            yield offset, chunk


def _record(log: Path, offset: int, text: str, kind: str = "log", *, file_number=None) -> dict:
    case_id = log.parent.parent.name
    source = log.relative_to(log.parents[2]).as_posix()
    if file_number is None:
        file_number = _logs(log.parent.parent).index(log) + 1
    return {"id": f"E{case_id}-{file_number}-{offset}-{kind}",
            "source_component": f"C{int(log.name[1:].split('.')[0])}",
            "timestamp": " ".join(text.split()[:2]) if kind == "log" else "",
            "source": source, "offset": offset, "kind": kind, "text": text}


def _thread(log, raw, start):
    match = _THREAD.match(raw, start)
    if match:
        key = log.name.encode() + b":" + match[1]
        return "T" + blake2s(key, digest_size=6).hexdigest()


def _stack(log, offset):
    frames = []
    with log.open("rb") as stream:
        stream.seek(offset)
        stream.readline(_MAX_LINE + 2)
        for _ in range(24):
            raw = stream.readline(1024)
            if not raw or not raw.endswith(b"\n") or _STAMP.match(raw) or b"begin dump" in raw:
                break
            line = raw.decode("utf8", "replace").strip()
            if _SENSITIVE.search(line):
                continue
            frame = re.match(r"^\d+:\s+\(([\w:~.<>]+)\(", line)
            if frame and not _OPAQUE.search(frame[1]):
                frames.append(frame[1][:80])
    return frames[:10]


def _excerpt(log: Path, offset: int, raw: bytes, focus: bytes, *, file_number=None) -> dict | None:
    raw, replay = _REPLAY.subn(b"", raw)
    stamp = _STAMP.match(raw)
    if len(raw) > _MAX_LINE or not stamp:
        return None
    line = raw.decode("utf-8", errors="replace")
    if _SENSITIVE.search(line):
        return None
    thread = _thread(log, raw, stamp.end())
    if thread:
        line = line[:stamp.end()] + thread + " " + line[stamp.end():].split(maxsplit=1)[1]
    line = _OPAQUE.sub("[redacted]", line)
    if len(line) > 480:
        at = max(0, line.lower().find(focus.decode("ascii").lower()))
        if at > 400:
            line = line[:215] + " … " + line[at - 115:at + 140] + " …"
        else:
            line = line[:480] + " …"
    item = _record(log, offset, line, file_number=file_number)
    if thread:
        item["thread"] = thread
    if replay:
        item["replay"] = True
    elif re.search(rb"caught signal|segfault|panic|fatal error", raw, re.I):
        frames = _stack(log, offset)
        if frames:
            item["text"] += " | stack: " + " > ".join(frames)
    return item


def _event_key(row):
    return row["source"], row["text"].partition(" | stack: ")[0]


_TX = re.compile(rb"(?<![a-z0-9])(tid|tx_?id|transaction[_ -]?id|req(?:uest)?[_ -]?id)"
                 rb"(?:[\s:=#]+|(?=\d))([a-z0-9][a-z0-9._-]{0,63})(?![a-z0-9._-])")
_TYPE = re.compile(rb"\b(?:msg_type|message type|type)\s*[:=]?\s*(\d+)\b")
_VERSION = re.compile(rb"\bv(?:ersion\s*[:=]?\s*)?(\d+)\b")
_SENDER = re.compile(rb"(?:route|forward|send|sent|transmit|dispatch|encode)")
_RECEIVER = re.compile(rb"(?:receiv|recv|decode|deserializ|reply from)")
_CONTEXT = re.compile(rb"\b(client|epoch|session|connection)[_ ]?(?:id)?[\s.:=]+([a-z0-9.-]+)")
_WINDOW = timedelta(seconds=1)
_ROUTE_WINDOW = timedelta(seconds=30)
_FORWARD = re.compile(rb"\bforward_request\s+([1-9]\d{0,63})\b")
_REPLY = re.compile(rb"\broute\(.+(\s+tid\s+([1-9]\d{0,63})\))")
_SOURCE = re.compile(rb"\bmsg_src\s+c(\d{1,2})\.(\d{1,20})\b")


def _transaction(line: bytes):
    """Extract a correlation key locally. Reject conflicting identifiers."""
    ids = {(name.startswith(b"req"), value) for name, value in _TX.findall(line)}
    if len(ids) != 1 or next(iter(ids))[1] in {b"0", b"none", b"unknown", b"null", b"missing"}:
        return None
    sending, receiving = bool(_SENDER.search(line)), bool(_RECEIVER.search(line))
    if sending == receiving:
        return None
    types, versions = set(_TYPE.findall(line)), set(_VERSION.findall(line))
    if len(types) > 1 or len(versions) > 1:
        return None
    try:
        stamp = datetime.fromisoformat(line[:_STAMP.match(line).end()].strip().decode())
    except (AttributeError, ValueError):
        return None
    fields = set(_CONTEXT.findall(line))
    tags = dict(fields)
    if len(tags) != len(fields):
        return None
    return (ids.pop(), next(iter(types), None), next(iter(versions), None)), stamp, sending, tags


def _scan(log: Path, number: int, transactions: dict, events: dict, terms, *, series=None):
    """Scan every source for transaction endpoints and sample events within each block."""
    for offset, block in _blocks(log):
        folded = block.lower()
        if series is not None:
            series.add_block(offset, block, folded)
        spans = {}
        for category, markers in _EVENTS.items():
            for term in markers:
                first = folded.find(term)
                if first < 0:
                    continue
                last = folded.rfind(term, first)
                for pos in (first, folded.find(term, (first + last) // 2), last):
                    left = folded.rfind(b"\n", 0, pos) + 1
                    spans.setdefault(left, (category, term))
        for term in terms:
            hit = folded.find(term)
            if hit >= 0:
                for pos in (hit, folded.rfind(term, hit)):
                    spans.setdefault(folded.rfind(b"\n", 0, pos) + 1, ("symptom", term))
                for prefix in (b"do_", b"start_", b"finish_", b"handle_"):
                    token = prefix + term
                    at = folded.find(token)
                    if at >= 0:
                        for pos in (at, folded.rfind(token, at)):
                            spans[folded.rfind(b"\n", 0, pos) + 1] = ("operation", token)
        for left, (category, term) in sorted(spans.items()):
            right = block.find(b"\n", left)
            line = block[left:right if right >= 0 else None].rstrip(b"\r")
            row = _excerpt(log, offset + left, line, term, file_number=number)
            if row:
                row["event_type"] = category
                family = (category, row["source_component"], term)
                bucket = events[family]
                key = (any(t in folded[left:left + len(line)] for t in terms), _template(row["text"]))
                if key in bucket or len(bucket) < 48 or (key[0] and len(bucket) < 96):
                    pair = bucket.setdefault(key, [row, row])
                    if not row.get("replay") or _event_key(row) != _event_key(pair[0]):
                        pair[1] = row

        for marker in (b"tid", b"txid", b"tx_id", b"req", b"transaction"):
            at = folded.find(marker)
            while at >= 0:
                left = folded.rfind(b"\n", 0, at) + 1
                right = folded.find(b"\n", at)
                right = len(block) if right < 0 else right
                at = folded.find(marker, right + 1)
                if right - left > _MAX_LINE + (block[right-1:right] == b"\r") or not _STAMP.match(block[left:left + 40]):
                    continue
                line = folded[left:right]
                # The routed payload and its envelope have distinct IDs, types and versions.
                reply = _REPLY.search(line) if b"route(" in line else None
                tx = _transaction(line[:reply.start(1)] if reply else line)
                if tx is None:
                    continue
                key, stamp, sending, tags = tx
                if reply:
                    tags[b"reply"] = reply[2]
                elif b"forward_request" in line and (forward := _FORWARD.search(line)):
                    tags[b"forward"] = forward[1]
                    if (src := _SOURCE.search(line)) and len(src[1]) <= 3 and len(src[2]) <= 16:
                        tags[b"requester"] = (int(src[1]), int(src[2]))
                elif b"handle_route" in line:
                    tags[b"relay"] = True
                if key not in transactions and len(transactions) >= 100000:
                    continue
                endpoints = transactions.setdefault(key, {})
                if len(endpoints) < 128:
                    endpoints[number, offset + left] = (stamp, sending, b"error" in line or b"fail" in line, tags)


def _read_at(logs, endpoint):
    number, pos = endpoint
    log = logs[number - 1]
    with log.open("rb") as stream:
        stream.seek(pos)
        line = stream.readline(_MAX_LINE + 2).rstrip(b"\r\n")
    match = _TX.search(line.lower())
    return _excerpt(log, pos, line, match[0] if match else b"", file_number=number)


def _correlations(logs, transactions):
    """A close, unique pair is a lead, never a confirmed causal link."""
    matches = []
    components = {i: int(log.name[1:].split(".")[0]) for i, log in enumerate(logs, 1)}
    requests = defaultdict(list)
    for key, endpoints in transactions.items():
        for a, (stamp, _, _, tags) in endpoints.items():
            if b"forward" in tags and len(endpoints) < 128:
                requests[a[0], tags[b"forward"], key[0]].append((a, stamp, tags.get(b"requester")))
    for key, endpoints in transactions.items():
        if len(endpoints) >= 128:
            continue
        outgoing = [(a, ts, tags) for a, (ts, sending, _, tags) in endpoints.items()
                    if sending and b"reply" not in tags]
        replies = [(r, ts, tags[b"reply"]) for r, (ts, _, _, tags) in endpoints.items()
                   if b"reply" in tags]
        for b, (end, sending, error, tags) in endpoints.items():
            if sending:
                continue
            eligible = [(a, end - start) for a, start, origin in outgoing
                        if timedelta(0) <= end - start <= _WINDOW and
                        all(origin[t] == tags[t] for t in tags.keys() & origin.keys()) and
                        logs[a[0] - 1].parent == logs[b[0] - 1].parent and
                        components[a[0]] != components[b[0]]]
            if len(eligible) == 1:
                a, delta = eligible[0]
                prefix = ()
                if b"relay" in endpoints[a][3]:
                    routed = [(r, ts, rid) for r, ts, rid in replies if r[0] == a[0] and r[1] < a[1]
                              and timedelta(0) <= endpoints[a][0] - ts <= _WINDOW]
                    if len(routed) == 1:
                        r, ts, rid = routed[0]
                        sent = [(q, src) for q, start, src in requests.get((a[0], rid, key[0]), ())
                                if q[1] < r[1] and timedelta(0) <= ts - start <= _ROUTE_WINDOW]
                        if len(sent) == 1:
                            q, src = sent[0]
                            instance = re.search(r"\.instance-(\d+)\.", logs[b[0] - 1].name)
                            if src and (src[0] != components[b[0]] or instance and int(instance[1]) != src[1]):
                                continue
                            prefix = (q, r)
                matches.append((not error, not prefix, key[1] is None, key[2] is None, delta, prefix, a, b))
    result = []
    counts = Counter(x for *_, prefix, a, b in matches for x in (*prefix, a))
    for *_, prefix, a, b in sorted(matches):
        if any(counts[x] != 1 for x in (*prefix, a)):
            continue
        left, right = _read_at(logs, a), _read_at(logs, b)
        if not left or not right:
            continue
        left.update(event_type="dispatch", paired_id=right["id"])
        right.update(event_type="receive", paired_id=left["id"])
        if prefix:
            request, reply = (_read_at(logs, ref) for ref in prefix)
            if request and reply:
                request["event_type"], reply["event_type"] = "request", "route_reply"
                for item in (request, reply, left, right):
                    item["chain_id"] = left["id"]
                result.extend([request, reply])
        result.extend([left, right])
        if sum(x["event_type"] == "receive" for x in result) >= 4:
            break
    return result


def _neighbors(logs, linked):
    """Receiver state transitions are context, not transaction endpoints."""
    seen = {row["id"] for row in linked}
    for row in linked:
        if row["event_type"] != "receive":
            continue
        number = int(row["id"].split("-")[1])
        log = logs[number - 1]
        with log.open("rb") as stream:
            stream.seek(row["offset"])
            stream.readline(_MAX_LINE + 2)
            for _ in range(12):
                offset = stream.tell()
                raw = stream.readline(_MAX_LINE + 2).rstrip(b"\r\n")
                if not raw or len(raw) > _MAX_LINE or _TX.search(raw.lower()):
                    break
                if not re.search(rb"reconnect|reopen|reset|mark_down|retry|hunting|timeout|disconnect", raw, re.I):
                    continue
                item = _excerpt(log, offset, raw, b"", file_number=number)
                if not item or item["id"] in seen:
                    continue
                try:
                    delta = datetime.fromisoformat(item["timestamp"]) - datetime.fromisoformat(row["timestamp"])
                except ValueError:
                    continue
                if not timedelta(0) <= delta <= _WINDOW:
                    break
                seen.add(item["id"])
                item["event_type"] = "context"
                yield item


_SIGNALS = (b"do_", b"speed", b"backfill:", b"sleep", b"throughput", b"bandwidth",
            b"failed to ", b"reopen_session", b"blocked", b"wakeup", b"latency", b"ops_active",
            b"can start", b"slept for", b"bucket ", b"requeu")
_ACTIVITY = re.compile(rb"\bdo_[a-z][a-z0-9_]{1,60}\b|\bfailed to (?:decode|encode|dispatch|send|receive|start)\b"
                       rb"|_reopen_session\b|\b(?:blocked|wakeup|requeuing)\b")
_MEASURE = re.compile(
    rb"\b(calc [a-z_]+ speed|(?:[a-z][a-z0-9_]{0,65}_)?(?:speed|backfill(?:_[a-z]\d+)?|ops_active|bucket|sleep(?:_adjust)?|"
    rb"throughput|bandwidth|latency)|can start|slept for)(?:\s*[:=]\s*|\s+)"
    rb"(-?\d{1,10}(?:\.\d{1,10})?)(?![\d.])"
)


class _Series:
    """Count observable events per source. Keep offsets and time ranges, never infer elapsed waits."""

    def __init__(self, log, number, terms):
        self.log, self.number, self.terms = log, number, terms
        self.stats = {}
        self.recent = OrderedDict()
        self.end = ""

    def add_block(self, offset, block, folded):
        if not block:
            return
        last = block[-_MAX_LINE:].rstrip(b"\r\n").rsplit(b"\n", 1)[-1]
        stamp = _STAMP.match(last)
        if stamp:
            self.end = max(self.end, stamp[0].strip().decode())
        positions = set()
        for marker in _SIGNALS:
            at = folded.find(marker)
            while at >= 0:
                positions.add(folded.rfind(b"\n", 0, at) + 1)
                at = folded.find(marker, at + len(marker))
        for left in sorted(positions):
            end = block.find(b"\n", left)
            line = block[left:end if end >= 0 else None].rstrip(b"\r")
            if len(line) > _MAX_LINE:
                continue
            raw, replay = _REPLAY.subn(b"", line)
            stamp = _STAMP.match(raw)
            if not stamp:
                continue
            lower = raw.lower()
            fields = {}
            for action in _ACTIVITY.finditer(lower):
                name = action[0]
                if not name.startswith(b"do_") or (not fields and any(t in name for t in self.terms)):
                    fields[name] = None
            if not fields and not any(k in lower for k in _SIGNALS[1:]):
                continue
            for match in _MEASURE.finditer(lower):
                fields[match[1]] = float(match[2])
            if not fields or _SENSITIVE.search(raw.decode("utf8", "replace")):
                continue
            fingerprint = blake2s(raw, digest_size=12).digest()
            if replay and fingerprint in self.recent:
                continue
            self.recent[fingerprint] = None
            if len(self.recent) > 65536:
                self.recent.popitem(last=False)
            thread = _thread(self.log, raw, stamp.end())
            point = (stamp[0].strip().decode(), offset + left)
            for key, value in fields.items():
                if key not in self.stats and len(self.stats) >= 128:
                    continue
                if key not in self.stats:
                    self.stats[key] = dict(count=0, replay=0, first=point, last=point, thread=thread,
                                           low=value, high=value, start_value=value, end_value=value)
                stat = self.stats[key]
                stat["count"] += 1
                stat["replay"] += replay
                if thread != stat["thread"]:
                    stat["thread"] = None
                if point < stat["first"]:
                    stat.update(first=point, start_value=value)
                if point > stat["last"]:
                    stat.update(last=point, end_value=value)
                if value is not None and stat["low"] is not None:
                    stat["low"] = min(value, stat["low"])
                    stat["high"] = max(value, stat["high"])

    def observations(self):
        for key, stat in self.stats.items():
            start, offset = stat["first"]
            end, last = stat["last"]
            name = key.decode()
            if stat["count"] < 2 or _SENSITIVE.search(name) or _OPAQUE.search(name):
                continue
            text = (f"{name} · log lines={stat['count']} (replay={stat['replay']}) "
                    f"first={start}, last={end}, source observed through {max(end, self.end)}")
            if stat["low"] is not None:
                text += (f", first_value={stat['start_value']}, last_value={stat['end_value']}, "
                         f"min={stat['low']}, max={stat['high']}")
            if stat["thread"]:
                text += ", thread=" + stat["thread"]
            item = _record(self.log, offset, text, "series", file_number=self.number)
            item["id"] += "-" + name.replace(" ", "_")
            item.update(event_type="series", timestamp=start, end_timestamp=end, end_offset=last,
                        series_type="event_count" if stat["low"] is None else "numeric_samples",
                        matching_lines=stat["count"], observed_through=max(end, self.end))
            if stat["thread"]:
                item["thread"] = stat["thread"]
            yield item


def _observations(logs: list[Path], symptoms: str) -> list[dict]:
    events, transactions = defaultdict(dict), {}
    words = re.findall(r"\b[a-z][a-z_-]{4,}\b", symptoms.lower())
    terms = tuple(w.encode() for w in dict.fromkeys(words) if w not in {
        "during", "while", "remained", "affected", "without", "customer", "process"})[:12]
    summaries = []
    for number, log in enumerate(logs, 1):
        series = _Series(log, number, terms)
        _scan(log, number, transactions, events, terms, series=series)
        summaries.extend(series.observations())
    linked = _correlations(logs, transactions)
    result = {row["id"]: row for row in linked}
    for item in _neighbors(logs, linked):
        result[item["id"]] = item
        if len(result) >= len(linked) + 4:
            break

    def series_rank(row):
        name = row["text"].split(" · ")[0].encode()
        return (not any(t in name for t in terms), row["timestamp"], row["id"])

    selected = sorted(summaries, key=series_rank)[:_MAX_SERIES]
    for item in selected:
        result[item["id"]] = item
    operations = [x for x in selected if x["text"].startswith("do_") and "min=" not in x["text"]]
    for item in operations[:2]:
        for pos in (item["offset"], item["end_offset"]):
            row = _read_at(logs, (int(item["id"].split("-")[1]), pos))
            if row:
                row["event_type"] = "operation"
                result.setdefault(row["id"], row)
    pools = defaultdict(list)
    anchors = {item["timestamp"][:16] for item in linked}

    def rank(row):
        text = row["text"].lower().encode()
        relevance = sum(t in text for t in terms)
        severity = b"error" in text or b"warn" in text
        transition = (row["event_type"] == "startup" and b"version " in text or
                      row["event_type"] == "progress" and
                      bool(re.search(rb"(?:speed|active|throughput|bandwidth)[:=]\s*0\b", text)))
        return (" | stack: " in row["text"], not row.get("replay"), transition,
                relevance, row["timestamp"][:16] in anchors, severity, row["timestamp"])

    for (event, component, _), bucket in events.items():
        choices = {x["id"]: x for pair in bucket.values() for x in pair}
        pools[event, component].append(sorted(choices.values(), key=rank, reverse=True))
    # Rotate over sources, event families and distinct markers before adding repeats.
    for key, groups in pools.items():
        pools[key] = [row for n in range(3)
                      for row in sorted((g[n] for g in groups if len(g) > n), key=rank, reverse=True)]
    original = {_event_key(x) for groups in pools.values() for x in groups if not x.get("replay")}
    original.update(_event_key(x) for x in result.values() if not x.get("replay"))
    for n in range(8):
        if len(result) >= _MAX_OBSERVATIONS:
            break
        for key in sorted(pools):
            items = pools[key]
            if n < len(items):
                item = items[n]
                if item.get("replay") and _event_key(item) in original:
                    continue
                result.setdefault(item["id"], item)
            if len(result) >= _MAX_OBSERVATIONS:
                break
    return sorted(result.values(), key=lambda row: (row["timestamp"], row["id"]))


CASE_IDS = ("1", "2")


def load_cases(path: Path) -> list[dict]:
    cases = []
    for case_id in CASE_IDS:
        case = _case(path, case_id)
        symptoms = _section(case, "Failure symptoms")
        if not symptoms or _SENSITIVE.search(symptoms):
            raise ValueError(f"Missing or sensitive symptoms in case {case_id}")
        evidence = _observations(_logs(case), symptoms)
        if not evidence or len({row["id"] for row in evidence}) != len(evidence):
            raise ValueError(f"Missing or duplicate evidence in case {case_id}")
        cases.append({"id": case_id, "symptoms": symptoms, "evidence": evidence,
                      "version": None, "revision": None})
    return cases


def _probe_terms(query: str) -> tuple[bytes, ...]:
    """Parse literal probes, keeping typed identifiers and their values together."""
    query = query[:512].strip(" \t\n\r'\"`")
    if _SENSITIVE.search(query):
        return ()
    ignored = {"this", "that", "from", "with", "between", "logs", "during",
               "show", "find", "time", "after", "before", "check", "records",
               "evidence", "provide", "retrieve", "record", "missing", "messages",
               "for", "the", "and", "log", "any", "all", "search", "around"}
    query = re.sub(r"(?ai:\bmsg_(?=tid|type|req_?id))", "", query)
    tokens = re.findall(r"(?ai:\b\d+\.[a-f0-9]+(?:s\d+)?\b|\b(?:type|errno|error|code|status) *[:=#]? *-?[0-9]+|"
                        r"\b(?:tid|tx_?id|transaction[_ -]?id|req(?:uest)?[_ -]?id)"
                        r"(?:[ :=#]+|(?=\d))[a-z0-9][a-z0-9._-]*)|"
                        r"[A-Za-z_][A-Za-z0-9_]*(?:(?:::|[=:]-?|[.+/-])[A-Za-z0-9_]+)*|-[0-9]+", query)
    words = [t for t in tokens if len(t) <= 64 and (len(t) >= 3 or re.fullmatch(r"[cC]\d|-\d", t))
             and t.lower() not in ignored]
    if not words:
        return tuple(marker for word, marker in (
            ("decode", b"decode"), ("restart", b"restart"), ("sleep", b"sleep"),
            ("recovery", b"recovery"), ("degraded", b"degraded"), ("timeout", b"timeout"))
            if word in query)[:3]
    generic = {"error", "failed", "failure", "warning", "errors", "failures"}

    def priority(t):
        key = t.lower().encode()
        identified = bool(_TX.fullmatch(key) or _COMPONENT.fullmatch(key) or _CODE.fullmatch(key))
        return identified, t.lower() not in generic, not t.isalpha() or t.isupper(), len(t)

    words.sort(key=priority, reverse=True)
    if " " in query and len(words) < 3 and re.fullmatch(r"[-A-Za-z0-9_ .+/:=]{3,96}", query):
        words.insert(0, query)
    return tuple(dict.fromkeys(t.lower().encode("ascii") for t in words))[:3]


_CODE = re.compile(rb"(type|errno|error|code|status) *[:=#]? *(-?\d+)")
_COMPONENT = re.compile(rb"c([1-9]\d?|0[1-9])(\.\d+)?")


def _probe_rule(key):
    """Use fixed syntax for IDs and literal search for all other terms."""
    component = _COMPONENT.fullmatch(key)
    if component:
        number, instance = component.groups(b"")
        number = number.lstrip(b"0")
        variants = (b"c" + number + instance,)
        if len(number) == 1:
            variants += (b"c0" + number + instance,)
        expr = rb"(?<![\w.])(?:" + b"|".join(map(re.escape, variants)) + rb")(?![a-z0-9])"
        return variants, re.compile(expr)
    tx = _TX.fullmatch(key)
    if tx:
        name, value = tx.groups()
        prefix = rb"req(?:uest)?[_ -]?id" if name.startswith(b"req") else rb"(?:tid|tx_?id|transaction[_ -]?id)"
        expr = rb"(?<![a-z0-9])" + prefix + rb"(?:[ \t:=#]+|(?=\d))" + re.escape(value) + rb"(?![\w.-])"
        seeds = (b"req",) if name.startswith(b"req") else (b"tid", b"txid", b"tx_id", b"transaction")
        return seeds, re.compile(expr)
    numeric = _CODE.fullmatch(key)
    if numeric:
        name, value = numeric.groups()
        return (name,), re.compile(rb"(?<![a-z0-9])" + name + rb"[ \t:=#]*" + value + rb"(?![\w.])")
    before = rb"(?<![\w.])" if key[:1].isdigit() else b""
    after = rb"(?![a-z0-9])" if key[-1:].isdigit() or before else b""
    return (key,), re.compile(before + re.escape(key) + after)


def _probe_positions(block, seed, pattern, nearby):
    for start in (0, len(block) // 3, 2 * len(block) // 3, *nearby):
        for reverse in (False, True):
            low, high = (0, start or len(block)) if reverse else (start, len(block))
            found = 0
            while low < high:
                at = block.rfind(seed, low, high) if reverse else block.find(seed, low, high)
                if at < 0:
                    break
                low, high = (low, at) if reverse else (at + len(seed), high)
                match = pattern.match(block, at)
                if not match:
                    continue
                left = block.rfind(b"\n", 0, at) + 1
                right = block.find(b"\n", at)
                if right < 0:
                    right = len(block)
                low, high = (low, left) if reverse else (right + 1, high)
                if right - left <= _MAX_LINE + (block[right-1:right] == b"\r"):
                    yield left, right, match[0]
                    found += 1
                    if found >= (3 if start == 0 else 1):
                        break
            if not start and found < 3:
                return


def _probe_rows(log: Path, file_number: int, keys: tuple[bytes, ...], anchors=()) -> Iterator[dict]:
    """Sample matches throughout each block and around known observations in this source."""
    rules = [(_probe_rule(key), _TX.fullmatch(key)) for key in keys]
    for offset, block in _blocks(log):
        folded = block.lower()
        spans = {}
        nearby = [p - offset for p in anchors if offset <= p < offset + len(block)]
        for (variants, pattern), tx in rules:
            if tx and tx[2] not in folded:
                continue
            for seed in variants:
                for left, right, focus in _probe_positions(folded, seed, pattern, nearby):
                    spans.setdefault(left, (right, focus))
        for left, (right, focus) in spans.items():
            item = _excerpt(log, offset + left, block[left:right].rstrip(b"\r"), focus,
                            file_number=file_number)
            if item:
                yield item


def _probe_matches(item: dict, patterns: dict) -> tuple:
    line = item["text"].lower().encode("utf-8")
    hits = frozenset(term for term, pattern in patterns.items() if pattern.search(line))
    template = (_template(item["text"]), hits)
    return (item.get("source_component"), item.get("source"), template,
            item.get("timestamp", item["text"])[:16]), hits


def _probe_anchor(item):
    tx = {(name.startswith(b"req"), value) for name, value in _TX.findall(item["text"].lower().encode())
          if value not in (b"0", b"none", b"unknown", b"null", b"missing")}
    try:
        stamp = datetime.fromisoformat(item.get("timestamp", ""))
    except (TypeError, ValueError):
        stamp = None
    return stamp, tx, item.get("source"), item.get("thread")


def collect_evidence(path: Path, case_id: str, queries: list[str], *,
                     exclude_ids: set[str], limit: int = 5, observed=()) -> list[dict]:
    """Search local logs for literal terms only. Never execute model-suggested probes."""
    limit = min(limit, 20)
    pools = {terms: {} for query in queries[:8] if (terms := _probe_terms(query))}
    if limit <= 0 or not pools:
        return []
    keys = tuple(dict.fromkeys(key for terms in pools for key in terms))
    patterns = {key: _probe_rule(key)[1] for key in keys}
    required = {k for k in keys if _COMPONENT.fullmatch(k) or _TX.fullmatch(k) or _CODE.fullmatch(k)}
    rows = [row for row in observed if row["kind"] == "log"]
    used = {_probe_matches(row, patterns)[0] for row in rows}
    existing = {_event_key(row) for row in rows}
    anchors = [_probe_anchor(row) for row in rows]

    def proximity(item):
        stamp, tx, source, thread = _probe_anchor(item)
        nearest = (False, False, False, float("-inf"))
        for when, ids, origin, worker in anchors:
            if not stamp or not when:
                continue
            seconds = abs((stamp - when).total_seconds())
            same = source == origin
            nearest = max(nearest, (seconds <= 30 and bool(tx & ids),
                                    seconds <= 30 and same and bool(thread and thread == worker),
                                    seconds <= 30 and same, -seconds))
        return nearest

    best = Counter()
    for number, log in enumerate(_logs(_case(path, case_id)), 1):
        source = log.relative_to(path).as_posix()
        offsets = {r[k] for r in observed if r.get("source") == source
                   for k in ("offset", "end_offset") if k in r}
        for item in _probe_rows(log, number, keys, offsets):
            if item["id"] in exclude_ids or _event_key(item) in existing:
                continue
            bucket, hits = _probe_matches(item, patterns)
            if not hits or bucket in used:
                continue
            for terms, pool in pools.items():
                if not required.intersection(terms) <= hits:
                    continue
                score = len(hits.intersection(terms))
                if not score or score < best[terms]:
                    continue
                if score > best[terms]:
                    best[terms] = score
                    pool.clear()
                priority = proximity(item)
                if bucket not in pool or priority > pool[bucket][0]:
                    pool[bucket] = (priority, item)

    counts = [Counter(b[i] for b in used) for i in range(4)]

    def rank(bucket, priority):
        repeats = [count[value] for count, value in zip(counts, bucket)]
        return priority[:3], repeats.count(0), -sum(repeats), priority[-1], bucket[-1]

    results = []
    while len(results) < limit:
        before = len(results)
        for pool in sorted(pools.values(), key=len):
            choice = max((b for b in pool if b not in used), key=lambda b: rank(b, pool[b][0]), default=None)
            if choice is None:
                continue
            results.append(pool[choice][1])
            used.add(choice)
            for count, value in zip(counts, choice):
                count[value] += 1
            if len(results) == limit:
                break
        if len(results) == before:
            break
    return results


def load_reference(path: Path, case_id: str) -> dict:
    """Call only after predictions have been persisted for offline review."""
    case = _case(path, case_id)
    return {"root_cause": _section(case, "Root causes"),
            "remediation": _section(case, "Remediation actions")}
