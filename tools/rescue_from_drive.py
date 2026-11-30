"""Rebuild a recording by reading an exFAT flash drive directly, for when Windows refuses
to read the video files ("The file or directory is corrupted and unreadable").

Run it from a Miniforge Prompt opened with right-click > "Run as administrator"
(reading a drive directly needs admin rights):

    python tools\\rescue_from_drive.py "<session folder on the drive>" "<new session folder on the laptop>" --template "<session.json of another recording with the same cameras>"

It only reads the drive. Nothing on it is changed.

How it works. A file on an exFAT drive is stored in fixed-size pieces called clusters,
and the drive keeps a table (the FAT) saying which cluster comes next. When the drive
dropped off USB, that table was left incomplete, so Windows refuses the whole file. This
script reads the folder entries and the table itself and follows each video's chain of
clusters. It checks every cluster against the frame list in *_frames.csv: wherever a
frame starts inside a cluster, the JPEG start bytes (FF D8 FF) must be at exactly that
spot, and nowhere else. Where the chain breaks, it searches the clusters that follow on
the drive for ones whose JPEG start bytes sit at the expected spots, keeping the order the
drive hands out clusters in. A frame is kept only if every piece was found and checked
and it is a whole JPEG (starts with FF D8 FF, ends with FF D9).

The new folder gets the same layout salvage_recording.py makes: per camera, a .mjpeg of
the good frames and a *_frames.csv that lists only those frames, plus a session.json
built from --template.

For testing on a disk image instead of a drive: --image <file> --csv-dir <folder>.
"""
import argparse
import bisect
import csv
import shutil
import struct
import sys
from array import array
from pathlib import Path, PureWindowsPath

sys.path.insert(0, str(Path(__file__).resolve().parent))
from salvage_recording import build_session_json, ranges  # noqa: E402

SOI = b"\xff\xd8\xff"
EOI = b"\xff\xd9"
VERIFIED, BLIND, BAD = "V", "B", "X"          # result of checking one cluster
UNRESOLVED, GOOD, LOST = 0, 1, 2              # what we know about one piece of a video
VIA_CHAIN, VIA_SEARCH = 1, 2
READ_BYTES = 8 << 20                          # read the drive in pieces of up to 8 MB


# --------------------------------------------------------------------------- the drive

class Volume:
    """Read-only access to a raw volume (\\\\.\\D:) or a disk image, at any byte offset."""
    ALIGN = 4096    # raw drives only accept reads on sector boundaries

    def __init__(self, path):
        self.fh = open(path, "rb", buffering=0)
        self.bytes_read = 0

    def read(self, offset, length):
        a = self.ALIGN
        start = offset - offset % a
        end = -(-(offset + length) // a) * a
        self.fh.seek(start)
        buf = bytearray()
        while len(buf) < end - start:
            chunk = self.fh.read(min(end - start - len(buf), READ_BYTES))
            if not chunk:
                break
            buf += chunk
        self.bytes_read += len(buf)
        return bytes(buf[offset - start: offset - start + length])


class Entry:
    def __init__(self, name, is_dir, first_cluster, length, nofatchain):
        self.name, self.is_dir = name, is_dir
        self.first_cluster, self.length, self.nofatchain = first_cluster, length, nofatchain


class ExFat:
    def __init__(self, vol):
        self.vol = vol
        bs = vol.read(0, 512)
        if bs[3:11] != b"EXFAT   ":
            kind = "NTFS" if bs[3:11] == b"NTFS    " else "FAT32" if bs[82:90] == b"FAT32   " else "unknown"
            raise SystemExit(f"This drive is {kind}, not exFAT; this script only reads exFAT drives.")
        fat_off, fat_len, heap_off, count, root = struct.unpack_from("<IIIII", bs, 80)
        flags = struct.unpack_from("<H", bs, 106)[0]
        bps, spc = 1 << bs[108], 1 << bs[109]
        active = (flags & 1) if bs[110] == 2 else 0          # which copy of the table is in use
        self.fat_offset = (fat_off + active * fat_len) * bps
        self.heap = heap_off * bps
        self.cluster_count = count
        self.max_cluster = count + 1
        self.root = root
        self.C = bps * spc
        self.fat_errors = 0
        self._fat = None

    def offset(self, c):
        return self.heap + (c - 2) * self.C

    def valid(self, c):
        return 2 <= c <= self.max_cluster

    @property
    def fat(self):
        if self._fat is None:
            total = (self.cluster_count + 2) * 4
            raw = bytearray()
            for off in range(0, total, READ_BYTES):
                n = min(READ_BYTES, total - off)
                try:
                    raw += self.vol.read(self.fat_offset + off, n)
                except OSError:
                    raw += bytes(n)
                    self.fat_errors += 1
            fat = array("I")
            fat.frombytes(bytes(raw[:total]))
            if sys.byteorder != "little":
                fat.byteswap()
            self._fat = fat
        return self._fat

    def chain(self, first, nofatchain, limit, prefer_table=False):
        """Cluster numbers of a file in order, following the table (or counting up, for a
        file stored in one unbroken run). Stops where the table stops making sense."""
        out = []
        if not self.valid(first):
            return out
        if nofatchain and prefer_table and self.valid(self.fat[first]):
            nofatchain = False      # the table has a chain for it after all; try that
        seen, c = set(), first
        while c is not None and c not in seen and len(out) < limit:
            out.append(c)
            seen.add(c)
            if nofatchain:
                c = c + 1 if self.valid(c + 1) else None
            else:
                v = self.fat[c]
                c = v if self.valid(v) else None
        return out

    def read_chain(self, first, nofatchain, length=None):
        limit = -(-length // self.C) if length else 4096
        return b"".join(self.vol.read(self.offset(c), self.C) for c in self.chain(first, nofatchain, limit))

    def list_dir(self, first, nofatchain=False, length=None):
        data = self.read_chain(first, nofatchain, length)
        entries, i, n = {}, 0, len(data) // 32
        while i < n:
            e = data[i * 32:(i + 1) * 32]
            if e[0] == 0x00:
                break
            if e[0] != 0x85 or i + 1 >= n:
                i += 1
                continue
            secondary = e[1]
            attrs = struct.unpack_from("<H", e, 4)[0]
            stream = data[(i + 1) * 32:(i + 2) * 32]
            if stream[0] != 0xC0:
                i += 1
                continue
            name = ""
            for j in range(i + 2, min(i + 1 + secondary, n)):
                ne = data[j * 32:(j + 1) * 32]
                if ne[0] != 0xC1:
                    break
                name += ne[2:32].decode("utf-16-le", "replace")
            name = name[:stream[3]]
            entries[name.casefold()] = Entry(
                name, bool(attrs & 0x10),
                struct.unpack_from("<I", stream, 20)[0],
                struct.unpack_from("<Q", stream, 24)[0],
                bool(stream[1] & 0x02))
            i += 1 + secondary
        return entries

    def find_folder(self, parts):
        entries, where = self.list_dir(self.root), "the top of the drive"
        for part in parts:
            e = entries.get(part.casefold())
            if e is None or not e.is_dir:
                print(f"  Could not find the folder '{part}' in {where} by reading the drive directly.")
                return None
            entries, where = self.list_dir(e.first_cluster, e.nofatchain, e.length), f"'{part}'"
        return entries


def read_clusters(fs, vol, p0, n):
    """n clusters starting at p0, one bytes object each (None where unreadable)."""
    n = max(0, min(n, fs.max_cluster - p0 + 1))
    C = fs.C
    try:
        blob = vol.read(fs.offset(p0), n * C)
        out = [blob[i * C:(i + 1) * C] for i in range(n)]
    except OSError:
        out = []
        for i in range(n):
            try:
                out.append(vol.read(fs.offset(p0 + i), C))
            except OSError:
                out.append(None)
    return [x if x is not None and len(x) == C else None for x in out]


def soi_offsets(data, end):
    out, i = [], data.find(SOI, 0, end)
    while i != -1:
        out.append(i)
        i = data.find(SOI, i + 1, end)
    return tuple(out)


# --------------------------------------------------------------------------- one camera

class Camera:
    def __init__(self, csv_path, C):
        self.csv_path = csv_path
        self.name = csv_path.name[: -len("_frames.csv")]
        self.video_name = self.name + ".mjpeg"
        with open(csv_path, newline="") as f:
            reader = csv.DictReader(f)
            self.fields = reader.fieldnames
            rows = []
            for r in reader:
                try:
                    s, n = int(r["byte_offset"]), int(r["byte_length"])
                except (KeyError, TypeError, ValueError):
                    continue
                if n > 0:
                    rows.append((r, s, n))
        if not rows:
            raise SystemExit(f"{csv_path.name} lists no frames.")
        self.rows = [r for r, _, _ in rows]
        self.starts = [s for _, s, _ in rows]
        self.lengths = [n for _, _, n in rows]
        self.size = max(s + n for s, n in zip(self.starts, self.lengths))
        self.C = C
        self.K = -(-self.size // C)
        self.state = bytearray(self.K)
        self.how = bytearray(self.K)
        self.phys = [0] * self.K
        self.entry = None
        self.chain = []
        # Where each frame's FF D8 FF start bytes must be, cluster by cluster.
        full = {}
        self.partial = [[] for _ in range(self.K)]
        for s in self.starts:
            k, off = divmod(s, C)
            if off <= C - 3:
                full.setdefault(k, []).append(off)
            else:                                   # start bytes split across two clusters
                here = C - off
                self.partial[k] += [(off + i, SOI[i]) for i in range(here)]
                if k + 1 < self.K:
                    self.partial[k + 1] += [(i, SOI[here + i]) for i in range(3 - here)]
        self.soi = [tuple(sorted(full.get(k, ()))) for k in range(self.K)]
        # Runs of clusters written in one go: a new run starts at cluster k when a frame
        # starts after the first byte of cluster k-1 or right at the first byte of k.
        new_run = bytearray(self.K)
        new_run[0] = 1
        for s in self.starts:
            k, off = divmod(s, C)
            j = k if off == 0 else k + 1
            if j < self.K:
                new_run[j] = 1
        self.runs, a = [], 0
        for k in range(1, self.K + 1):
            if k == self.K or new_run[k]:
                self.runs.append((a, k - 1))
                a = k

    def end(self, k):
        return min(self.C, self.size - k * self.C)

    def check(self, k, data):
        if data is None:
            return BAD
        if soi_offsets(data, self.end(k)) != self.soi[k]:
            return BAD
        for off, b in self.partial[k]:
            if data[off] != b:
                return BAD
        return VERIFIED if self.soi[k] else BLIND

    def anchor(self, k):
        """Physical cluster of the closest placed piece before k (0 if none)."""
        for j in range(k - 1, -1, -1):
            if self.state[j] != UNRESOLVED:
                return self.phys[j]
        return 0


def coalesce(plan, max_span, max_gap=4):
    """Group (cluster, ...) items into nearby runs so the drive is read in big pieces."""
    group = []
    for item in sorted(plan):
        p = item[0]
        if group and (p - group[-1][0] > max_gap or p - group[0][0] >= max_span):
            yield group[0][0], group[-1][0] - group[0][0] + 1, group
            group = []
        group.append(item)
    if group:
        yield group[0][0], group[-1][0] - group[0][0] + 1, group


class Progress:
    def __init__(self, vol, total_bytes, label):
        self.vol, self.total, self.label = vol, max(total_bytes, 1), label
        self.start, self.next = vol.bytes_read, 256 << 20

    def tick(self):
        done = self.vol.bytes_read - self.start
        if done >= self.next:
            print(f"    {self.label}: {done >> 20:,} MB read of about {self.total >> 20:,} MB")
            self.next += 256 << 20


def read_and_place(fs, vol, cams, tmps, plan, label):
    """Read the clusters in plan [(p, cam index, k)], check each against what that piece
    of that camera's video must look like, and copy the ones that pass into the work file.
    Returns {(cam index, k): (physical cluster, check result)}."""
    results = {}
    prog = Progress(vol, len({p for p, _, _ in plan}) * fs.C, label)
    for p0, n, items in coalesce(plan, max(1, READ_BYTES // fs.C)):
        chunks = read_clusters(fs, vol, p0, n)
        for p, ci, k in items:
            i = p - p0
            data = chunks[i] if i < len(chunks) else None
            cam = cams[ci]
            code = cam.check(k, data)
            results[(ci, k)] = (p, code)
            if code != BAD:
                tmps[ci].seek(k * fs.C)
                tmps[ci].write(data[: cam.end(k)])
        prog.tick()
    return results


# --------------------------------------------------------------------------- step 1: the chain

def follow_chains(fs, vol, cams, tmps):
    plan = []
    for ci, cam in enumerate(cams):
        if cam.entry is not None:
            cam.chain = fs.chain(cam.entry.first_cluster, cam.entry.nofatchain, cam.K, prefer_table=True)
            plan += [(p, ci, k) for k, p in enumerate(cam.chain)]
    if not plan:
        return
    results = read_and_place(fs, vol, cams, tmps, plan, "following the cluster chain")
    for ci, cam in enumerate(cams):
        codes = [results[(ci, k)][1] for k in range(len(cam.chain))]
        last_v = max((k for k, c in enumerate(codes) if c == VERIFIED), default=-1)
        # Every cluster on the chain up to the last verified one is in the right place:
        # the chain could not have reached a verified cluster through a wrong one.
        trailing = (last_v >= 0 and len(codes) == cam.K
                    and all(c == BLIND for c in codes[last_v + 1:]))
        keep = cam.K if trailing else last_v + 1
        for k in range(keep):
            cam.phys[k] = cam.chain[k]
            cam.state[k] = GOOD if codes[k] != BAD else LOST
            cam.how[k] = VIA_CHAIN


# --------------------------------------------------------------------------- step 2: the search

def longest_increasing(pairs):
    """Largest set of (r, p) with p increasing as r increases, one p per r."""
    pairs = sorted(pairs, key=lambda t: (t[0], -t[1]))
    tails, tail_idx, prev = [], [], [-1] * len(pairs)
    for i, (_, p) in enumerate(pairs):
        pos = bisect.bisect_left(tails, p)
        if pos == len(tails):
            tails.append(p)
            tail_idx.append(i)
        else:
            tails[pos], tail_idx[pos] = p, i
        prev[i] = tail_idx[pos - 1] if pos else -1
    out, i = [], tail_idx[-1] if tail_idx else -1
    while i != -1:
        out.append(pairs[i])
        i = prev[i]
    return out[::-1]


def search_rest(fs, vol, cams, tmps):
    """Find the pieces the chain did not reach.

    Each frame is written in one go, and the drive hands out the clusters for one write as
    one unbroken run. So a camera's video is a series of runs; inside a run the clusters
    sit side by side on the drive, and the last cluster of a run holds the start of the next
    frame. Runs are found by the exact positions of the frame starts in all their clusters,
    then kept only where they follow the drive's order, and never where two runs claim
    the same cluster."""
    used = {cam.phys[k] for cam in cams for k in range(cam.K) if cam.state[k] != UNRESOLVED}
    plan, need = [], []           # need: (cam index, first k, last k) still to be found
    for ci, cam in enumerate(cams):
        for a, b in cam.runs:
            if all(cam.state[k] != UNRESOLVED for k in range(a, b + 1)):
                continue
            placed = [k for k in range(a, b + 1) if cam.state[k] != UNRESOLVED]
            if placed:            # part of the run is known, so the rest sits next to it
                base = cam.phys[placed[0]] - placed[0]
                plan += [(base + k, ci, k) for k in range(a, b + 1)
                         if cam.state[k] == UNRESOLVED and fs.valid(base + k) and base + k not in used]
            else:
                need.append((ci, a, b))
    if not need:
        if plan:
            place(fs, vol, cams, tmps, plan, "copying the rest of partly found runs")
        return

    lower = {}
    for ci, a, _ in need:
        if ci not in lower:
            lo = cams[ci].anchor(a)
            if lo == 0 and cams[ci].entry is not None and fs.valid(cams[ci].entry.first_cluster):
                lo = cams[ci].entry.first_cluster - 1
            lower[ci] = lo
    p_start = max(2, min(lower.values()) + 1)
    n_need = sum(b - a + 1 for _, a, b in need)
    p_end = min(fs.max_cluster, p_start + 2 * n_need + (1 << 30) // fs.C)

    want, tails = {}, []
    for r, (ci, a, b) in enumerate(need):
        key = cams[ci].soi[b]
        if key and key != (0,):
            want.setdefault(key, []).append(r)
        elif b == cams[ci].K - 1:
            tails.append(r)       # the very end of a video: no next frame start to find it by
    print(f"  Searching the drive from cluster {p_start:,} for {n_need:,} missing pieces in {len(need):,} runs...")

    soi_at, hits, remaining = {}, {}, set(r for rs in want.values() for r in rs)
    prog = Progress(vol, (p_end - p_start + 1) * fs.C, "searching")
    step = max(1, READ_BYTES // fs.C)
    p_scanned = p_start - 1
    for p0 in range(p_start, p_end + 1, step):
        chunks = read_clusters(fs, vol, p0, min(step, p_end + 1 - p0))
        for i, data in enumerate(chunks):
            p = p0 + i
            p_scanned = p
            if data is None or p in used:
                continue
            s = soi_offsets(data, fs.C)
            if s:
                soi_at[p] = s
                for r in want.get(s, ()):
                    if p > lower[need[r][0]]:
                        hits.setdefault(r, []).append(p)
                        remaining.discard(r)
        prog.tick()
        if not remaining and p_scanned > max(p for ps in hits.values() for p in ps) + 64:
            break

    def covered(r, p_last):
        _, a, b = need[r]
        return range(p_last - (b - a), p_last + 1)

    def fits(r, p_last):
        ci, a, b = need[r]
        cam = cams[ci]
        for k, q in zip(range(a, b + 1), covered(r, p_last)):
            if not fs.valid(q) or q in used or q <= lower[ci]:
                return False
            if p_start <= q <= p_scanned and soi_at.get(q, ()) != cam.soi[k]:
                return False
        return True

    cands = {r: [p for p in ps if fits(r, p)] for r, ps in hits.items()}
    cands = {r: ps for r, ps in cands.items() if ps}
    changed = True            # a run with only one possible place keeps it
    while changed:
        changed = False
        sure = {}
        for r, ps in cands.items():
            if len(ps) == 1:
                for q in covered(r, ps[0]):
                    sure.setdefault(q, set()).add(r)
        for r, ps in cands.items():
            if len(ps) > 1:
                keep = [p for p in ps if not any(sure.get(q, set()) - {r} for q in covered(r, p))]
                if keep and len(keep) < len(ps):
                    cands[r], changed = keep, True

    chosen = {}
    for ci in {ci for ci, _, _ in need}:
        pairs = [(r, p) for r, ps in cands.items() if need[r][0] == ci for p in ps]
        chosen.update(dict(longest_increasing(pairs)))
    claims = {}
    for r, p in chosen.items():
        for q in covered(r, p):
            claims[q] = claims.get(q, 0) + 1
    chosen = {r: p for r, p in chosen.items() if all(claims[q] == 1 for q in covered(r, p))}
    taken = set(claims)

    # Last run of a video: the first spot after the run before it where it fits and the
    # final frame's FF D9 end marker is where it should be.
    for r in tails:
        ci, a, b = need[r]
        cam = cams[ci]
        prev = next(((rr, p) for rr, p in chosen.items() if need[rr][0] == ci and need[rr][2] == a - 1), None)
        p_prev = prev[1] if prev else (cam.phys[a - 1] if a and cam.state[a - 1] != UNRESOLVED else None)
        if p_prev is None:
            continue
        e = cam.size - b * fs.C
        for q in range(p_prev + 1, min(fs.max_cluster, p_prev + 4096) + 1):
            p_last = q + (b - a)
            if not fits(r, p_last) or any(x in taken for x in covered(r, p_last)):
                continue
            last = read_clusters(fs, vol, p_last, 1)[0]
            if last is not None and EOI in last[max(0, e - 64):e]:
                chosen[r] = p_last
                taken.update(covered(r, p_last))
                break

    for r, p in chosen.items():
        ci, a, b = need[r]
        plan += [(q, ci, k) for k, q in zip(range(a, b + 1), covered(r, p))]
    found = len(chosen)
    print(f"  Found {found:,} of {len(need):,} runs.")
    place(fs, vol, cams, tmps, plan, "copying what the search found")


def place(fs, vol, cams, tmps, plan, label):
    seen, dedup = set(), []
    for item in plan:          # a cluster can only belong to one camera
        if item[0] not in seen:
            seen.add(item[0])
            dedup.append(item)
    results = read_and_place(fs, vol, cams, tmps, dedup, label)
    for (ci, k), (p, code) in results.items():
        if code != BAD:
            cams[ci].state[k], cams[ci].phys[k], cams[ci].how[k] = GOOD, p, VIA_SEARCH


# --------------------------------------------------------------------------- step 3: write out

def write_camera(cam, tmp_path, out_dir, t0):
    video_dst, csv_dst = out_dir / cam.video_name, out_dir / cam.csv_path.name
    C = cam.C
    bad, reasons, good, by_search = [], {}, 0, 0
    with open(tmp_path, "rb") as src, open(video_dst, "wb") as dst, open(csv_dst, "w", newline="") as fcsv:
        writer = csv.DictWriter(fcsv, fieldnames=cam.fields)
        writer.writeheader()
        offset_out = 0
        for n, (row, s, length) in enumerate(zip(cam.rows, cam.starts, cam.lengths)):
            states = cam.state[s // C:(s + length - 1) // C + 1]
            if any(x != GOOD for x in states):
                why = ("part of it was never found on the drive" if UNRESOLVED in states
                       else "part of it was overwritten or never saved")
                bad.append(n)
                reasons[why] = reasons.get(why, 0) + 1
                continue
            src.seek(s)
            data = src.read(length)
            if len(data) != length or data[:3] != SOI or EOI not in data[-64:]:
                bad.append(n)
                reasons["not a whole JPEG"] = reasons.get("not a whole JPEG", 0) + 1
                continue
            dst.write(data)
            out = dict(row)
            out["byte_offset"], out["byte_length"] = offset_out, length
            writer.writerow(out)
            offset_out += length
            good += 1
            if any(h == VIA_SEARCH for h in cam.how[s // C:(s + length - 1) // C + 1]):
                by_search += 1
    total = len(cam.rows)
    print(f"  {cam.video_name}: kept {good:,} of {total:,} frames ({good / total:.1%})"
          + (f", {by_search:,} of them found by searching" if by_search else ""))
    if bad:
        print(f"    skipped frames: {ranges(bad)}")
        if t0 is not None and cam.rows[bad[0]].get("host_time_ns"):
            print(f"    first skipped frame is {(int(cam.rows[bad[0]]['host_time_ns']) - t0) / 1e9:.1f} s into the recording")
        for why, count in reasons.items():
            print(f"    {count:,} x {why}")
    host = [int(r["host_time_ns"]) for r in cam.rows if r.get("host_time_ns")]
    return {"video": cam.video_name, "csv": cam.csv_path.name, "listed": total, "good": good, "bad": len(bad),
            "start_ns": host[0] if host else None, "end_ns": host[-1] if host else None}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("source", help="the session folder on the damaged drive, e.g. D:\\arat\\2026-11-24_132123_arat-session")
    ap.add_argument("dest", type=Path, help="new session folder on a healthy drive")
    ap.add_argument("--template", type=Path, help="session.json from another recording with the same cameras")
    ap.add_argument("--image", type=Path, help="read this disk image instead of the drive (for testing)")
    ap.add_argument("--csv-dir", type=Path, help="where the *_frames.csv files are (default: the source folder)")
    args = ap.parse_args()

    src = PureWindowsPath(args.source)
    csv_dir = args.csv_dir or Path(args.source)
    csvs = sorted(csv_dir.glob("*_frames.csv"))
    if not csvs:
        raise SystemExit(f"No *_frames.csv files in {csv_dir}")

    if args.image:
        vol = Volume(args.image)
    else:
        if not src.drive or len(src.drive) != 2:
            raise SystemExit("Give the source as a folder on a drive letter, like D:\\folder\\session.")
        try:
            vol = Volume(rf"\\.\{src.drive}")
        except PermissionError:
            raise SystemExit("Windows refused direct access to the drive. Close this window, open the Miniforge "
                             "Prompt with right-click > Run as administrator, and run the same command again.")
    fs = ExFat(vol)
    print(f"Drive: exFAT, {fs.C // 1024} KB clusters, {fs.cluster_count:,} clusters")

    cams = [Camera(p, fs.C) for p in csvs]
    entries = fs.find_folder(src.parts[1:])
    for cam in cams:
        cam.entry = entries.get(cam.video_name.casefold()) if entries else None
        if cam.entry:
            print(f"  {cam.video_name}: starts at cluster {cam.entry.first_cluster:,}, "
                  f"{cam.entry.length / 1e6:,.0f} MB on record, frame list covers {cam.size / 1e6:,.0f} MB")
        else:
            print(f"  {cam.video_name}: no folder entry found; will search the whole drive for it")

    args.dest.mkdir(parents=True, exist_ok=True)
    need = sum(c.size for c in cams) + max(c.size for c in cams) + (500 << 20)
    free = shutil.disk_usage(args.dest).free
    if free < need:
        raise SystemExit(f"Need about {need / 1e9:.1f} GB free where the new folder goes; only {free / 1e9:.1f} GB is free.")

    tmp_paths = [args.dest / (c.video_name + ".partial") for c in cams]
    tmps = [open(p, "w+b") for p in tmp_paths]
    try:
        print("\nStep 1: following the drive's cluster chain")
        follow_chains(fs, vol, cams, tmps)
        for cam in cams:
            if cam.entry is not None:
                good = sum(1 for x in cam.state if x == GOOD)
                print(f"  {cam.video_name}: chain gave {good:,} of {cam.K:,} pieces")
        if any(UNRESOLVED in cam.state for cam in cams):
            print("\nStep 2: searching for the rest")
            search_rest(fs, vol, cams, tmps)
        else:
            print("\nStep 2: not needed, the chain had everything")
    finally:
        for t in tmps:
            t.close()

    print("\nStep 3: writing the rescued recording")
    t0s = [int(c.rows[0]["host_time_ns"]) for c in cams if c.rows[0].get("host_time_ns")]
    t0 = min(t0s) if t0s else None
    results = []
    for cam, tmp_path in zip(cams, tmp_paths):
        results.append(write_camera(cam, tmp_path, args.dest, t0))
        tmp_path.unlink()
    build_session_json(Path(args.source), args.dest, results, args.template)
    print(f"\nDone. Check it with:  python acquisition\\check_session.py \"{args.dest}\"")


if __name__ == "__main__":
    main()
