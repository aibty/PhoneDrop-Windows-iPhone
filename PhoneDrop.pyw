"""PhoneDrop - send files between this PC and an iPhone over the local network.

Double-click to open, or drag files onto this file's icon. Needs only Python 3.
"""
import ctypes
import itertools
import json
import mimetypes
import os
import re
import secrets
import shutil
import socket
import sys
import threading
import time
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, quote, urlsplit

PORT = 8765
CHUNK = 1024 * 1024
SEND_BUFFER = 4 * CHUNK  # keeps data flowing when Wi-Fi latency spikes
for _ext, _type in {".heic": "image/heic", ".heif": "image/heif", ".mov": "video/quicktime",
                    ".mp4": "video/mp4", ".m4v": "video/mp4", ".webp": "image/webp"}.items():
    mimetypes.add_type(_type, _ext)


# ---------------------------------------------------------------- shared state
class Share:
    """The files on offer, plus live transfer progress."""

    def __init__(self):
        self.lock = threading.Lock()
        self.token = secrets.token_hex(5)
        self.files = {}      # id -> (path, display name)
        self.active = {}     # transfer id -> dict(name, sent, total)
        self.total_moved = 0
        self.last_done = ""
        self.inbox = os.path.join(downloads_folder(), "PhoneDrop")
        self.last_seen = 0.0
        self.ids = itertools.count(1)

    def add(self, paths):
        found = []
        for p in map(os.path.abspath, paths):
            if os.path.isdir(p):
                base = os.path.dirname(p)
                for root, _, names in os.walk(p):
                    found += [(os.path.join(root, n), os.path.relpath(os.path.join(root, n), base))
                              for n in sorted(names)]
            elif os.path.isfile(p):
                found.append((p, os.path.basename(p)))
        with self.lock:
            have = {p for p, _ in self.files.values()}
            for path, name in found:
                if path not in have:
                    self.files[next(self.ids)] = (path, name.replace("\\", "/"))
                    have.add(path)

    def remove(self, ids):
        with self.lock:
            for i in ids:
                self.files.pop(i, None)

    def listing(self):
        with self.lock:
            items = list(self.files.items())
        out = []
        for i, (path, name) in items:
            try:
                size = os.path.getsize(path)
            except OSError:
                continue  # moved or deleted since it was added
            out.append({"id": i, "name": name, "size": size, "kind": kind_of(path)})
        return out


def downloads_folder():
    """The real Downloads folder, even if the user has moved it to another drive."""
    try:
        guid = (ctypes.c_ubyte * 16).from_buffer_copy(
            bytes.fromhex("90e24d373f126545916439c4925e467b"))
        out = ctypes.c_wchar_p()
        if ctypes.windll.shell32.SHGetKnownFolderPath(ctypes.byref(guid), 0, None, ctypes.byref(out)) == 0:
            path = out.value
            ctypes.windll.ole32.CoTaskMemFree(out)
            return path
    except (AttributeError, OSError):
        pass
    return os.path.join(os.path.expanduser("~"), "Downloads")


def safe_name(name):
    """A plain Windows file name: no folders, reserved characters or device names."""
    name = re.split(r"[\\/]", name)[-1]
    name = re.sub(r'[<>:"|?*\x00-\x1f\x7f]', "_", name).strip().rstrip(". ")
    stem, ext = os.path.splitext(name)
    name = stem[:150] + ext[:20]
    if re.fullmatch(r"(con|prn|aux|nul|com[0-9\u00b9\u00b2\u00b3]|lpt[0-9\u00b9\u00b2\u00b3])",
                    name.split(".")[0].strip(), re.I):
        name = "_" + name
    return name or "file"


def kind_of(path):
    mime = mimetypes.guess_type(path)[0] or ""
    if mime == "image/svg+xml":
        return ""
    major = mime.split("/")[0]
    return major if major in ("image", "video", "audio") else ""


def parse_range(header, size):
    """Return (start, end) inclusive, None for 'send everything', or False if unsatisfiable."""
    m = re.fullmatch(r"bytes=(\d*)-(\d*)", (header or "").strip())
    if not m or m.groups() == ("", ""):
        return None
    first, last = m.groups()
    if not first:
        n = int(last)
        return (max(0, size - n), size - 1) if n and size else False
    start = int(first)
    end = min(int(last), size - 1) if last else size - 1
    if last and int(last) < start:
        return None
    return (start, end) if start < size else False


# ---------------------------------------------------------------- web server
class Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = False  # on Windows, reuse would let two copies share a port

    def __init__(self, share, port=PORT):
        self.share = share
        try:
            super().__init__(("0.0.0.0", port), Handler)
        except OSError:
            super().__init__(("0.0.0.0", 0), Handler)

    def handle_error(self, request, client_address):
        pass  # the phone closing a connection is normal; pythonw has no console anyway


class ChunkedWriter:
    """Minimal unseekable stream so zipfile can write straight to the phone."""

    def __init__(self, sock, progress):
        self.sock, self.progress = sock, progress

    def write(self, data):
        data = bytes(data)
        if data:
            self.sock.sendall(b"%X\r\n" % len(data) + data + b"\r\n")
            self.progress(len(data))
        return len(data)

    def flush(self):
        pass


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    timeout = 120

    def setup(self):
        super().setup()
        self.connection.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, SEND_BUFFER)

    def log_message(self, *args):
        pass

    def do_HEAD(self):
        self.do_GET()

    def do_GET(self):
        share = self.server.share
        parts = self.path.split("?")[0].split("/")  # /token/action/id/name
        if len(parts) < 3 or not secrets.compare_digest(parts[1].encode(), share.token.encode()):
            return self.reply(404, "text/plain", b"Not found. Scan the QR code on the PC again.")
        share.last_seen = time.time()
        action = parts[2]
        if action == "":
            return self.reply(200, "text/html; charset=utf-8", PAGE.encode())
        if action == "list":
            return self.reply(200, "application/json", json.dumps(share.listing()).encode())
        if action == "zip":
            return self.send_zip()
        if action in ("get", "view") and len(parts) > 3 and parts[3].isdecimal():
            entry = share.files.get(int(parts[3]))
            if entry:
                return self.send_file(*entry, inline=action == "view" and bool(kind_of(entry[0])))
        self.reply(404, "text/plain", b"This file is no longer shared.")

    def do_POST(self):
        share = self.server.share
        url = urlsplit(self.path)
        parts = url.path.split("/")
        self.close_connection = True  # on any error the unread body must not be parsed as a request
        if len(parts) != 3 or parts[2] != "upload" or \
                not secrets.compare_digest(parts[1].encode(), share.token.encode()):
            return self.reply(404, "text/plain", b"Scan the QR code on the PC again.")
        length = self.headers.get("Content-Length", "")
        if not length.isdecimal():
            return self.reply(411, "text/plain", b"Missing file size.")
        share.last_seen = time.time()
        size, name = int(length), safe_name(parse_qs(url.query).get("name", ["file"])[0])
        part = os.path.join(share.inbox, f"{secrets.token_hex(8)}.part")
        try:
            os.makedirs(share.inbox, exist_ok=True)
            if shutil.disk_usage(share.inbox).free < size + 100 * CHUNK:
                return self.reply(507, "text/plain", b"The PC does not have enough free space.")
            with open(part, "xb") as f, Transfer(share, name, size, verb="Receiving") as t:
                buf, left = memoryview(bytearray(CHUNK)), size
                while left:
                    n = self.rfile.readinto(buf[:min(CHUNK, left)])
                    if not n:
                        return  # the phone went away; the partial file is removed below
                    f.write(buf[:n])
                    left -= n
                    t.advance(n)
            stem, ext = os.path.splitext(name)
            for n in itertools.count(2):
                try:
                    os.rename(part, os.path.join(share.inbox, name))  # never overwrites on Windows
                    break
                except FileExistsError:
                    name = f"{stem} ({n}){ext}"
        except ConnectionError:
            return
        except TimeoutError:
            return
        except OSError:
            return self.reply(500, "text/plain", b"The PC could not save this file.")
        finally:
            try:
                os.remove(part)
            except OSError:
                pass
        self.close_connection = False
        self.reply(200, "application/json", json.dumps({"saved": name}).encode())

    def reply(self, code, ctype, body):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def send_file(self, path, name, inline):
        try:
            f = open(path, "rb")
        except OSError:
            return self.reply(404, "text/plain", b"The PC could not open this file.")
        with f:
            st = os.fstat(f.fileno())
            size, etag = st.st_size, f'"{st.st_mtime_ns:x}-{st.st_size:x}"'
            rng = parse_range(self.headers.get("Range"), size)
            if self.headers.get("If-Range", etag) != etag:
                rng = None  # file changed since the download began: start over
            if rng is False:
                self.send_response(416)
                self.send_header("Content-Range", f"bytes */{size}")
                self.send_header("Content-Length", "0")
                return self.end_headers()
            start, end = rng or (0, size - 1)
            length = end - start + 1
            self.send_response(206 if rng else 200)
            if rng:
                self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
            self.send_header("Content-Type", mimetypes.guess_type(path)[0] or "application/octet-stream")
            self.send_header("Content-Length", str(length))
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("ETag", etag)
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Disposition", "%s; filename*=UTF-8''%s" % (
                "inline" if inline else "attachment", quote(os.path.basename(path), safe="")))
            self.end_headers()
            if self.command == "HEAD":
                return
            f.seek(start)
            buf = memoryview(bytearray(CHUNK))
            with Transfer(self.server.share, os.path.basename(path), size, start) as t:
                while length:
                    n = f.readinto(buf[:min(CHUNK, length)])
                    if not n:
                        self.close_connection = True  # file shrank mid-transfer
                        return
                    self.connection.sendall(buf[:n])
                    length -= n
                    t.advance(n)

    def send_zip(self):
        share = self.server.share
        items = share.listing()
        self.send_response(200)
        self.send_header("Content-Type", "application/zip")
        self.send_header("Content-Disposition", 'attachment; filename="PhoneDrop.zip"')
        self.send_header("Transfer-Encoding", "chunked")
        self.end_headers()
        if self.command == "HEAD":
            return
        self.close_connection = True  # an error part-way must look like a failed download
        used = set()
        with Transfer(share, "All files (ZIP)", sum(i["size"] for i in items)) as t:
            # Stored, not compressed: photos and videos don't shrink and this keeps full speed.
            with zipfile.ZipFile(ChunkedWriter(self.connection, t.advance), "w",
                                 zipfile.ZIP_STORED, strict_timestamps=False) as z:
                for item in items:
                    entry = share.files.get(item["id"])
                    if not entry:
                        continue
                    path, name = entry
                    stem, ext = os.path.splitext(name)
                    for n in itertools.count(2):
                        if name.lower() not in used:
                            break
                        name = f"{stem} ({n}){ext}"
                    used.add(name.lower())
                    info = zipfile.ZipInfo.from_file(path, name, strict_timestamps=False)
                    with open(path, "rb") as src, z.open(info, "w", force_zip64=True) as dst:
                        while data := src.read(CHUNK):
                            dst.write(data)
            self.connection.sendall(b"0\r\n\r\n")


class Transfer:
    """Tracks one running download and keeps the PC awake while it lasts."""

    def __init__(self, share, name, total, sent=0, verb="Sending"):
        self.share, self.moved, self.began = share, 0, time.time()
        self.row = {"name": name, "sent": sent, "total": total, "verb": verb}

    def __enter__(self):
        with self.share.lock:
            self.share.active[id(self)] = self.row
        if os.name == "nt":
            ctypes.windll.kernel32.SetThreadExecutionState(0x80000001)
        return self

    def advance(self, n):
        with self.share.lock:
            self.row["sent"] += n
            self.moved += n
            self.share.total_moved += n

    def __exit__(self, *exc):
        with self.share.lock:
            self.share.active.pop(id(self), None)
            row, took = self.row, max(time.time() - self.began, 0.001)
            if row["sent"] >= row["total"] and (self.moved >= CHUNK or row["verb"] == "Receiving"):
                self.share.last_done = "%s %s (%s, average %s/s)" % (
                    "Received" if row["verb"] == "Receiving" else "Sent", shorten(row["name"]),
                    human(self.moved), human(self.moved / took))
        if os.name == "nt":
            ctypes.windll.kernel32.SetThreadExecutionState(0x80000000)


def local_ips():
    """This PC's IPv4 addresses, the one used for the default route first."""
    ips = []
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        try:
            s.connect(("192.0.2.1", 9))  # UDP connect sends nothing; it only picks a route
            ips.append(s.getsockname()[0])
        except OSError:
            pass
    try:
        ips += [a[4][0] for a in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET)]
    except OSError:
        pass
    ips = [ip for ip in dict.fromkeys(ips) if not ip.startswith(("127.", "169.254."))]
    return ips or ["127.0.0.1"]


# ---------------------------------------------------------------- QR code
def qr_matrix(text):
    """QR version 3, error level L, mask 0: 29x29, up to 53 bytes. Enough for our URL."""
    data = text.encode()
    if len(data) > 53:
        raise ValueError("too long for this QR size")
    bits = "0100" + f"{len(data):08b}" + "".join(f"{b:08b}" for b in data) + "0000"
    bits += "0" * (-len(bits) % 8)
    words = [int(bits[i:i + 8], 2) for i in range(0, len(bits), 8)][:55]
    words += [(0xEC, 0x11)[i % 2] for i in range(55 - len(words))]

    exp, x = [], 1  # Reed-Solomon over GF(256)
    for _ in range(255):
        exp.append(x)
        x = x << 1 ^ (0x11D if x & 128 else 0)
    log = {v: i for i, v in enumerate(exp)}

    def mul(a, b):
        return exp[(log[a] + log[b]) % 255] if a and b else 0

    gen = [1]
    for i in range(15):
        gen = [a ^ mul(b, exp[i]) for a, b in zip(gen + [0], [0] + gen)]
    rem = words + [0] * 15
    for i in range(55):
        lead = rem[i]
        for j, g in enumerate(gen):
            rem[i + j] ^= mul(g, lead)
    stream = "".join(f"{w:08b}" for w in words + rem[55:])

    n = 29
    grid = [[None] * n for _ in range(n)]
    for cy, cx in ((3, 3), (3, n - 4), (n - 4, 3)):  # finder patterns with quiet border
        for y in range(max(0, cy - 4), min(n, cy + 5)):
            for x in range(max(0, cx - 4), min(n, cx + 5)):
                grid[y][x] = max(abs(y - cy), abs(x - cx)) not in (2, 4)
    for y in range(20, 25):  # alignment pattern
        for x in range(20, 25):
            grid[y][x] = max(abs(y - 22), abs(x - 22)) != 1
    for i in range(8, n - 8):  # timing patterns
        grid[6][i] = grid[i][6] = i % 2 == 0
    fmt = 0b111011111000100  # level L, mask 0
    first = [(i, 8) for i in range(6)] + [(7, 8), (8, 8), (8, 7)] + [(8, 14 - i) for i in range(9, 15)]
    second = [(8, n - 1 - i) for i in range(8)] + [(n - 15 + i, 8) for i in range(8, 15)]
    for i in range(15):
        for y, x in (first[i], second[i]):
            grid[y][x] = bool(fmt >> i & 1)
    grid[n - 8][8] = True

    it, up = iter(stream), True
    for right in (28, 26, 24, 22, 20, 18, 16, 14, 12, 10, 8, 5, 3, 1):
        for y in (range(n - 1, -1, -1) if up else range(n)):
            for x in (right, right - 1):
                if grid[y][x] is None:
                    grid[y][x] = (next(it, "0") == "1") ^ ((x + y) % 2 == 0)
        up = not up
    return grid


# ---------------------------------------------------------------- page on the phone
PAGE = """<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<title>PhoneDrop</title>
<style>
:root{color-scheme:light dark;--bg:#f3f5f4;--card:#fff;--ink:#14201b;--dim:#5b6963;--line:#dfe5e2;--go:#0b7a4b;--on:#fff}
@media(prefers-color-scheme:dark){:root{--bg:#0f1513;--card:#19211e;--ink:#eaf1ee;--dim:#9aa9a2;--line:#2a3530;--go:#4fd097;--on:#062216}}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--ink);font:17px/1.4 -apple-system,system-ui,sans-serif;
padding:24px 16px calc(24px + env(safe-area-inset-bottom));max-width:640px;margin:auto}
h1{font-size:28px;margin:0}
#sum{color:var(--dim);margin:0 0 14px}
a{color:var(--go);text-decoration:none;font-weight:600}
.btn{display:block;text-align:center;background:var(--go);color:var(--on);padding:14px;border-radius:12px;margin-bottom:16px}
ul{list-style:none;margin:0;padding:0;background:var(--card);border-radius:14px}
li{display:flex;align-items:center;gap:8px;padding:10px 8px 10px 16px;border-top:1px solid var(--line)}
li:first-child{border:0}
.n{flex:1;min-width:0;overflow-wrap:anywhere}
.n small{display:block;color:var(--dim)}
li a{padding:12px 8px}
[hidden]{display:none!important}
h2{font-size:20px;margin:32px 0 10px}
input[type=file]{position:absolute;width:1px;height:1px;opacity:0}
label.btn{cursor:pointer}input:focus-visible+label{outline:3px solid var(--ink);outline-offset:2px}
progress{width:100%;height:6px;accent-color:var(--go)}
button{font:inherit;font-weight:600;color:var(--go);background:none;border:0;padding:12px 8px}
.tip{color:var(--dim);font-size:15px;margin-top:20px}
</style></head><body>
<h1>PhoneDrop</h1>
<h2>Send to PC</h2>
<input type="file" id="pick" multiple><label class="btn" for="pick">Choose photos or files</label>
<ul id="ups" hidden></ul>
<p class="tip">Keep this page open and the screen on until sending finishes.</p>
<h2>Get from PC</h2><p id="sum" role="status">Loading files…</p>
<a class="btn" id="all" href="zip" hidden>Download all as ZIP</a>
<ul id="list" hidden></ul>
<p class="tip">Downloads go to the Files app, in Downloads. To put a photo or video in Photos,
open it in Files, tap Share, then Save Image or Save Video.</p>
<script>
const $=i=>document.getElementById(i);let last="";
function size(b){const u=["B","KB","MB","GB","TB"];let i=0;while(b>=1024&&i<4){b/=1024;i++}
return (i&&b<10?b.toFixed(1):Math.round(b))+" "+u[i]}
function link(t,h,label){const a=document.createElement("a");a.textContent=t;a.href=h;a.setAttribute("aria-label",label);return a}
async function load(){
 try{
  const r=await fetch("list",{cache:"no-store"});
  if(!r.ok){$("sum").textContent="This link has expired. Scan the QR code on the PC again.";last="";return}
  const t=await r.text();if(t===last)return;last=t;
  const f=JSON.parse(t),ul=$("list");ul.replaceChildren();
  for(const x of f){
   const li=document.createElement("li"),n=document.createElement("div"),s=document.createElement("small");
   n.className="n";n.textContent=x.name;s.textContent=size(x.size);n.append(s);li.append(n);
   if(x.kind)li.append(link("Open","view/"+x.id,"Open "+x.name));
   li.append(link("Download","get/"+x.id,"Download "+x.name));ul.append(li)}
  ul.hidden=!f.length;$("all").hidden=f.length<2;
  $("sum").textContent=f.length?f.length+(f.length>1?" files, ":" file, ")+size(f.reduce((a,x)=>a+x.size,0)):"No files yet. Add some on the PC and they will show up here.";
 }catch(e){$("sum").textContent="Can't reach the PC. Check that PhoneDrop is open and both are on the same network.";last=""}
}
const queue=[];let busy=false;
$("pick").addEventListener("change",e=>{
 for(const f of e.target.files){
  const li=document.createElement("li"),n=document.createElement("div"),s=document.createElement("small"),
   p=document.createElement("progress"),b=document.createElement("button");
  n.className="n";n.textContent=f.name;p.max=1;p.value=0;p.setAttribute("aria-label","Sending "+f.name);
  s.textContent=size(f.size)+", waiting";b.textContent="Retry";b.hidden=true;
  n.append(s,p);li.append(n,b);$("ups").append(li);$("ups").hidden=false;
  const job={f,s,p,b};b.onclick=()=>{b.hidden=true;p.hidden=false;p.value=0;s.textContent=size(f.size)+", waiting";queue.push(job);next()};
  queue.push(job)}
 e.target.value="";next()});
function next(){
 if(busy||!queue.length)return;busy=true;
 const {f,s,p,b}=queue.shift(),x=new XMLHttpRequest(),t0=Date.now();
 const end=(ok,msg)=>{busy=false;p.hidden=true;b.hidden=ok;s.textContent=msg;next()};
 const rate=()=>size(f.size/Math.max((Date.now()-t0)/1000,.001))+"/s";
 x.open("POST","upload?name="+encodeURIComponent(f.name));
 x.upload.onprogress=e=>{p.value=e.total?e.loaded/e.total:0;
  s.textContent=size(e.loaded)+" of "+size(f.size)+", "+size(e.loaded/Math.max((Date.now()-t0)/1000,.001))+"/s"};
 x.onload=()=>x.status===200?end(true,"Saved on the PC, "+size(f.size)+" at "+rate()):end(false,x.responseText||"The PC refused this file.");
 x.onerror=()=>end(false,"Connection lost. Tap Retry.");
 x.setRequestHeader("Content-Type","application/octet-stream");x.send(f)}
addEventListener("beforeunload",e=>{if(busy)e.preventDefault()});
load();setInterval(()=>document.hidden||load(),2000);
document.addEventListener("visibilitychange",()=>document.hidden||load());
</script></body></html>"""


# ---------------------------------------------------------------- window on the PC
def human(n):
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024 or unit == "TB":
            return f"{n:.1f} {unit}" if unit not in ("B", "KB") else f"{n:.0f} {unit}"
        n /= 1024


def shorten(name):
    return name if len(name) <= 34 else name[:31] + "..."


def run_window(share, server):
    import tkinter as tk
    from tkinter import filedialog, ttk

    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except (AttributeError, OSError):
        pass
    root = tk.Tk()
    root.title("PhoneDrop")
    px = root.winfo_fpixels("1i") / 96  # display scaling
    root.geometry(f"{int(780 * px)}x{int(470 * px)}")
    root.minsize(int(680 * px), int(430 * px))
    bg, ink, dim = "#f3f5f4", "#14201b", "#5b6963"
    root.configure(bg=bg)
    style = ttk.Style()
    style.configure(".", font=("Segoe UI", 10))
    style.configure("Treeview", rowheight=int(26 * px))
    for name in ("TFrame", "TLabel"):
        style.configure(name, background=bg, foreground=ink)
    style.configure("Dim.TLabel", foreground=dim)
    pad = int(16 * px)

    left = ttk.Frame(root)
    left.pack(side="left", fill="y", padx=(pad, 0), pady=pad)
    ttk.Label(left, text="Scan with the iPhone camera", font=("Segoe UI Semibold", 13)).pack(anchor="w")
    ttk.Label(left, text="iPhone must be on the same Wi-Fi router", style="Dim.TLabel").pack(anchor="w")
    cell = max(4, int(7 * px))
    canvas = tk.Canvas(left, width=37 * cell, height=37 * cell, bg="white", highlightthickness=0)
    canvas.pack(pady=(pad // 2, pad // 2))
    url = tk.StringVar()
    entry = ttk.Entry(left, textvariable=url, state="readonly")
    entry.pack(fill="x")
    ips = local_ips()
    chosen = tk.StringVar(value=ips[0])

    def draw(*_):
        url.set(f"http://{chosen.get()}:{server.server_port}/{share.token}/")
        canvas.delete("all")
        for y, row in enumerate(qr_matrix(url.get())):
            for x, dark in enumerate(row):
                if dark:
                    canvas.create_rectangle((x + 4) * cell, (y + 4) * cell, (x + 5) * cell, (y + 5) * cell,
                                            fill="black", width=0)

    if len(ips) > 1:
        row = ttk.Frame(left)
        row.pack(fill="x", pady=(8, 0))
        ttk.Label(row, text="Not opening? Try:", style="Dim.TLabel").pack(side="left")
        box = ttk.Combobox(row, textvariable=chosen, values=ips, state="readonly", width=15)
        box.pack(side="right")
        box.bind("<<ComboboxSelected>>", draw)
    draw()

    right = ttk.Frame(root)
    right.pack(side="left", fill="both", expand=True, padx=pad, pady=pad)
    bar = ttk.Frame(right)
    bar.pack(fill="x")

    def changed():
        shown = set(tree.get_children())
        now = {str(i["id"]): i for i in share.listing()}
        for gone in shown - now.keys():
            tree.delete(gone)
        for key, item in now.items():
            if key not in shown:
                tree.insert("", "end", iid=key, text=item["name"], values=(human(item["size"]),))

    def add_files():
        share.add(filedialog.askopenfilenames(title="Choose files to send"))
        changed()

    def add_folder():
        folder = filedialog.askdirectory(title="Choose a folder to send")
        if folder:
            share.add([folder])
            changed()

    def remove():
        share.remove([int(i) for i in tree.selection()])
        changed()

    ttk.Button(bar, text="Add files", command=add_files).pack(side="left")
    ttk.Button(bar, text="Add folder", command=add_folder).pack(side="left", padx=8)
    ttk.Button(bar, text="Remove selected", command=remove).pack(side="right")

    def open_inbox():
        os.makedirs(share.inbox, exist_ok=True)
        os.startfile(share.inbox)

    foot = ttk.Frame(right)
    foot.pack(side="bottom", fill="x")
    ttk.Button(foot, text="Open received files", command=open_inbox).pack(side="bottom", anchor="e", pady=(10, 0))
    status = ttk.Label(foot, text="", style="Dim.TLabel")
    status.pack(anchor="w", pady=(0, 6))
    meter = ttk.Progressbar(foot, maximum=1000)
    meter.pack(fill="x")

    holder = ttk.Frame(right)
    holder.pack(fill="both", expand=True, pady=pad // 2)
    tree = ttk.Treeview(holder, columns=("size",), selectmode="extended")
    tree.heading("#0", text="File", anchor="w")
    tree.heading("size", text="Size", anchor="e")
    tree.column("size", width=int(90 * px), stretch=False, anchor="e")
    scroll = ttk.Scrollbar(holder, command=tree.yview)
    tree.configure(yscrollcommand=scroll.set)
    scroll.pack(side="right", fill="y")
    tree.pack(side="left", fill="both", expand=True)
    tree.bind("<Delete>", lambda e: remove())

    history = []

    def tick():
        now = time.time()
        with share.lock:
            rows, total = [dict(r) for r in share.active.values()], share.total_moved
        history.append((now, total))
        while len(history) > 5:
            history.pop(0)
        if rows:
            span = now - history[0][0]
            speed = (total - history[0][1]) / span if span else 0
            sent, size = sum(r["sent"] for r in rows), sum(r["total"] for r in rows)
            what = shorten(rows[0]["name"]) if len(rows) == 1 else f"{len(rows)} files"
            verbs = {r["verb"] for r in rows}
            verb = verbs.pop() if len(verbs) == 1 else "Transferring"
            status["text"] = f"{verb} {what}: {human(sent)} of {human(size)}, {human(speed)}/s"
            meter["value"] = min(1000, 1000 * sent / size) if size else 0
        else:
            meter["value"] = 0
            if share.last_done:
                status["text"] = share.last_done
            elif now - share.last_seen < 6:
                status["text"] = "iPhone connected. Choose what to send on the phone."
            else:
                status["text"] = "Ready. Scan the QR code on the iPhone."
        root.after(500, tick)

    changed()
    tick()
    root.mainloop()


def main():
    share = Share()
    share.add(sys.argv[1:])
    server = Server(share)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    run_window(share, server)


if __name__ == "__main__":
    main()
