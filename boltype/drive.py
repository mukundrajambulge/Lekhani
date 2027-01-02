"""Notes to the user's own Google Drive. The easy way: Google's own Drive app is on this PC, and BolType writes Word documents into a folder there.
The other way: the user signs in at Google in their browser, with a key they made themselves (Google Cloud, "Desktop app").
The permission is drive.file: only files BolType made, nothing else in the Drive.
The key and the sign-in are kept in drive.json, encrypted by Windows for this Windows user."""
import base64
import ctypes
import filecmp
import glob
import hashlib
import html
import html.parser
import http.server
import io
import json
import os
import re
import secrets
import shutil
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
import zipfile
from xml.sax.saxutils import escape

AUTH, TOKEN, API = "https://accounts.google.com/o/oauth2/v2/auth", "https://oauth2.googleapis.com/token", "https://www.googleapis.com"
REVOKE = "https://oauth2.googleapis.com/revoke"
SCOPE = "https://www.googleapis.com/auth/drive.file"
FOLDER, OLD_FOLDER, SOUNDS = "Lekhani notes", "BolType notes", "Meeting sound"
DOC, DIR = "application/vnd.google-apps.document", "application/vnd.google-apps.folder"


class Problem(Exception):
    """With a text for the user."""


class _Blob(ctypes.Structure):
    _fields_ = [("size", ctypes.c_uint32), ("data", ctypes.c_void_p)]


def _windows(name, raw):
    """CryptProtectData or CryptUnprotectData"""
    kept = ctypes.create_string_buffer(raw, len(raw))
    a, b = _Blob(len(raw), ctypes.cast(kept, ctypes.c_void_p)), _Blob()
    if not getattr(ctypes.windll.crypt32, name)(ctypes.byref(a), None, None, None, None, 1, ctypes.byref(b)):
        raise OSError("Windows could not open the saved sign-in")
    try:
        return ctypes.string_at(b.data, b.size)
    finally:
        free = ctypes.windll.kernel32.LocalFree
        free.argtypes = [ctypes.c_void_p]
        free(b.data)


def places():
    """The "My Drive" folders that Google's Drive app shows on this PC, one per account."""
    found, k = [], ctypes.windll.kernel32
    for i in range(26):
        root = f"{chr(65 + i)}:\\"
        if not k.GetLogicalDrives() >> i & 1 or k.GetDriveTypeW(root) not in (2, 3):  # no DVD or network drives, which can take long
            continue
        name = ctypes.create_unicode_buffer(261)
        if k.GetVolumeInformationW(root, name, 261, None, None, None, None, 0) and ("Goog" in name.value or "@" in name.value):  # with two accounts: "me@gmail.com - Goog…"
            found.append(root)
    found.append(os.path.expanduser("~"))  # the app can also keep a full copy there
    if not os.path.isdir(os.path.join(os.environ.get("LOCALAPPDATA", ""), "Google", "DriveFS")):
        found.pop()
    return [os.path.join(r, "My Drive") for r in found if os.path.isdir(os.path.join(r, "My Drive"))]


def drive_app():
    """Google's Drive app, or "" if it isn't installed."""
    return max(glob.glob(os.path.join(os.environ.get("ProgramFiles", "C:\\Program Files"), "Google", "Drive File Stream", "*", "GoogleDriveFS.exe")), key=os.path.getmtime, default="")


class _Word(html.parser.HTMLParser):
    """The simple pages below as the paragraphs of a Word document."""
    def __init__(self):
        super().__init__(); self.out, self.bold = [], False

    def handle_starttag(self, tag, _):
        if tag in ("h1", "h2", "p"):
            self.out.append("<w:p>" + (f'<w:pPr><w:pStyle w:val="Heading{tag[1]}"/></w:pPr>' if tag != "p" else ""))
        elif tag == "br":
            self.out.append("<w:r><w:br/></w:r>")
        elif tag == "b":
            self.bold = True

    def handle_endtag(self, tag):
        if tag in ("h1", "h2", "p"):
            self.out.append("</w:p>")
        elif tag == "b":
            self.bold = False

    def handle_data(self, text):
        text = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff]", "", text)
        if text:
            self.out.append(f"<w:r>{'<w:rPr><w:b/><w:bCs/></w:rPr>' if self.bold else ''}<w:t xml:space=\"preserve\">{escape(text)}</w:t></w:r>")


def word(content):
    """A page as the bytes of a Word document, which Google Drive opens like its own."""
    w = _Word(); w.feed(content); w.close()
    head, ns = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>', 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
    kind, rel = "application/vnd.openxmlformats-officedocument.wordprocessingml", "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
    style = "".join(f'<w:style w:type="paragraph" w:styleId="Heading{n}"><w:name w:val="heading {n}"/><w:pPr><w:spacing w:before="240" w:after="80"/><w:outlineLvl w:val="{n - 1}"/></w:pPr>'
                    f'<w:rPr><w:b/><w:bCs/><w:sz w:val="{s}"/><w:szCs w:val="{s}"/></w:rPr></w:style>' for n, s in ((1, 36), (2, 28)))
    made = io.BytesIO()
    with zipfile.ZipFile(made, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", f'{head}<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
                   f'<Default Extension="xml" ContentType="application/xml"/><Override PartName="/word/document.xml" ContentType="{kind}.document.main+xml"/><Override PartName="/word/styles.xml" ContentType="{kind}.styles+xml"/></Types>')
        z.writestr("_rels/.rels", f'{head}<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="r1" Type="{rel}/officeDocument" Target="word/document.xml"/></Relationships>')
        z.writestr("word/_rels/document.xml.rels", f'{head}<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="r1" Type="{rel}/styles" Target="styles.xml"/></Relationships>')
        z.writestr("word/styles.xml", f'{head}<w:styles {ns}><w:docDefaults><w:rPrDefault><w:rPr><w:rFonts w:ascii="Calibri" w:hAnsi="Calibri" w:cs="Nirmala UI"/><w:sz w:val="22"/><w:szCs w:val="22"/></w:rPr></w:rPrDefault>'
                   f'<w:pPrDefault><w:pPr><w:spacing w:after="120"/></w:pPr></w:pPrDefault></w:docDefaults>{style}</w:styles>')
        z.writestr("word/document.xml", f"{head}<w:document {ns}><w:body>{''.join(w.out)}</w:body></w:document>")
    return made.getvalue()


def page(data=None, text=""):
    """A meeting, or a plain text, as the HTML that Google turns into a document."""
    def lines(t):
        return "".join(f"<p>{html.escape(x)}</p>" for x in t.splitlines() if x.strip())
    if not data:
        return f"<html><meta charset='utf-8'><body><h1>Lekhani — Note</h1>{lines(text)}</body></html>"
    from .meeting import transcript
    parts = (("Summary", data["summary"]), ("My notes", data["notes"]), ("Transcript", transcript(data)))
    return (f"<html><meta charset='utf-8'><body><h1>Lekhani — {html.escape(data['title'])}</h1><p>{html.escape(str(data['started']))}</p>"
            + "".join(f"<h2>{n}</h2>{lines(t)}" for n, t in parts if t.strip()) + "</body></html>")


def notes_page(notes):
    """Every note on one page."""
    def one(n):
        title, _, rest = n["text"].strip().partition("\n")
        return f"<h2>{html.escape(title)}</h2><p>{html.escape(n['time'])}</p>" + "".join(f"<p>{html.escape(x)}</p>" for x in rest.splitlines() if x.strip())
    return "<html><meta charset='utf-8'><body><h1>Lekhani — Notes</h1>" + "".join(one(n) for n in notes if n["text"].strip()) + "</body></html>"


def day_page(day, history):
    """Everything dictated on one day, oldest first."""
    said = [h for h in reversed(history) if h["time"][:10] == day and not h.get("failed")]
    return f"<html><meta charset='utf-8'><body><h1>Lekhani — Dictations {html.escape(day)}</h1>" + "".join(
        f"<p><b>{html.escape(h['time'][11:16])}</b> {'<br>'.join(html.escape(x) for x in h['text'].splitlines())}</p>" for h in said) + "</body></html>"


class Drive:
    def __init__(self, folder):
        self.path = os.path.join(folder, "drive.json")
        self.access, self.until = "", 0
        try:
            with open(self.path, encoding="utf-8") as f:
                self.keys = json.loads(_windows("CryptUnprotectData", base64.b64decode(json.load(f)["sealed"])))
        except (OSError, ValueError, KeyError):
            self.keys = {}

    @property
    def connected(self):
        return bool(self.keys.get("refresh") or self.keys.get("place"))

    @property
    def folder(self):
        """The folder on this PC, when Google's Drive app is used."""
        return self._local_folder(self.keys["place"]) if self.keys.get("place") else ""

    @staticmethod
    def _local_folder(place):
        old = os.path.join(place, OLD_FOLDER)
        return old if os.path.isdir(old) else os.path.join(place, FOLDER)

    def use(self, place):
        """Google's Drive app is on this PC: write into a folder there."""
        try:
            os.makedirs(self._local_folder(place), exist_ok=True)
        except OSError:
            raise Problem("The folder couldn't be made there. Is Google Drive open and signed in?") from None
        self.keys, self.access = {"place": place}, ""
        self._keep()

    def _write(self, name, content, known):
        """-> the file's name, which is known the next time"""
        if not os.path.isdir(self.keys["place"]):
            raise Problem("Google Drive isn't running on this PC. Open the Google Drive app")
        name = re.sub(r'[\x00-\x1f<>:"/\\|?*\s]+', " ", name).strip(" .")[:120] or "Note"
        folder = self.folder
        old = os.path.join(folder, os.path.basename(known)) if known.endswith(".docx") else ""
        try:
            os.makedirs(folder, exist_ok=True)
            here, n = os.path.join(folder, name + ".docx"), 1
            while os.path.exists(here) and os.path.normcase(here) != os.path.normcase(old):  # never over a file of something else
                n += 1; here = os.path.join(folder, f"{name} ({n}).docx")
            old = old if old and os.path.exists(old) else here
            with open(old, "wb") as f:
                f.write(word(content))
            if old != here:
                os.rename(old, here)
        except PermissionError:
            raise Problem("That document is open in Word. Close it first") from None
        except OSError:
            raise Problem("Google Drive on this PC doesn't take the file. Is it full or closed?") from None
        return os.path.basename(here)

    def _keep(self):
        sealed = base64.b64encode(_windows("CryptProtectData", json.dumps(self.keys).encode())).decode()
        with open(self.path + ".new", "w", encoding="utf-8") as f:
            json.dump({"sealed": sealed}, f)
        os.replace(self.path + ".new", self.path)

    @staticmethod
    def read_key(path):
        """The file Google gives for a "Desktop app". -> (id, secret)"""
        try:
            with open(path, encoding="utf-8") as f:
                d = json.load(f)
            return d["installed"]["client_id"], d["installed"].get("client_secret", "")
        except (OSError, ValueError, KeyError, TypeError):
            raise Problem("This is not the right file. In Google, choose \"Desktop app\" and download the JSON file.") from None

    def _form(self, url, fields):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, urllib.parse.urlencode(fields).encode()), timeout=30) as r:
                return json.loads(r.read() or b"{}")
        except urllib.error.HTTPError as e:
            try:
                reason = json.loads(e.read()).get("error", "")
            except ValueError:
                reason = ""
            if reason == "invalid_grant":
                raise Problem("Google Drive: please sign in again") from None
            raise Problem(f"Google said no ({reason or e.code})") from None
        except OSError:
            raise Problem("Google can't be reached. Check the internet") from None

    def connect(self, path, open_browser=webbrowser.open, wait=300, stop=lambda: False):
        """Opens Google's sign-in page and waits for the answer, which comes back to this PC only."""
        client, secret = self.read_key(path)
        verifier, state, answer = secrets.token_urlsafe(64), secrets.token_urlsafe(24), {}

        class Back(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                q = dict(urllib.parse.parse_qsl(urllib.parse.urlparse(self.path).query))
                mine = secrets.compare_digest(q.get("state", "").encode(), state.encode())
                if mine:
                    answer.update(q)
                body = ("You can close this page and go back to Lekhani." if mine else "Nothing here.").encode()
                self.send_response(200 if mine else 404)
                self.send_header("Content-Type", "text/plain; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *a):
                pass

        with http.server.HTTPServer(("127.0.0.1", 0), Back) as server:
            server.timeout = .5
            back = f"http://127.0.0.1:{server.server_port}"
            challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
            open_browser(AUTH + "?" + urllib.parse.urlencode({"client_id": client, "redirect_uri": back, "response_type": "code", "scope": SCOPE, "state": state,
                                                             "code_challenge": challenge, "code_challenge_method": "S256", "access_type": "offline", "prompt": "consent"}))
            end = time.time() + wait
            while not answer and time.time() < end and not stop():
                server.handle_request()
        if "code" not in answer:
            raise Problem("Google sign-in was not finished")
        got = self._form(TOKEN, {"client_id": client, "client_secret": secret, "code": answer["code"], "code_verifier": verifier, "grant_type": "authorization_code", "redirect_uri": back})
        if SCOPE not in got.get("scope", "").split() or not got.get("refresh_token"):
            raise Problem("Google Drive access was not ticked. Connect again and tick it")
        self.keys = {"id": client, "secret": secret, "refresh": got["refresh_token"]}
        self.access, self.until = got["access_token"], time.time() + got.get("expires_in", 3600) - 60
        self._keep()

    def disconnect(self):
        keys, self.keys, self.access = self.keys, {}, ""
        if os.path.exists(self.path):
            os.remove(self.path)
        if keys.get("refresh"):
            try:
                self._form(REVOKE, {"token": keys["refresh"]})
            except Problem:
                pass  # forgotten here in any case

    def keep_sound(self, path, name):
        """Copies a meeting's sound into the Drive. name: one of its own, without an ending. -> how to find it again, see has_sound()"""
        name = re.sub(r'[\x00-\x1f<>:"/\\|?*\s]+', " ", name).strip(" .")[:120] + ".wav"
        if self.keys.get("place"):
            if not os.path.isdir(self.keys["place"]):
                raise Problem("Google Drive isn't running on this PC. Open the Google Drive app")
            there = os.path.join(self.folder, SOUNDS, name)
            try:
                os.makedirs(os.path.dirname(there), exist_ok=True)
                shutil.copyfile(path, there)
                if not filecmp.cmp(path, there, False):
                    raise OSError("the copy is different")
            except OSError:
                raise Problem("Google Drive on this PC doesn't take the file. Is it full or closed?") from None
            return name
        size = os.path.getsize(path)
        about = json.dumps({"name": name, "parents": [self._folder()]}).encode()
        where = self._call("POST", "/upload/drive/v3/files?uploadType=resumable&fields=id", about, answer=lambda r: r.headers["Location"])
        if not (where or "").startswith(API + "/"):
            raise Problem("Google Drive did not take the sound")
        with open(path, "rb") as f:
            return self._call("PUT", where[len(API):], f, "audio/wav", more={"Content-Length": str(size)}, wait=1800)["id"]

    def sound_place(self, known):
        """Where the user can find it: a file on this PC or a web address."""
        return os.path.join(self.folder, SOUNDS, os.path.basename(known)) if self.keys.get("place") else f"https://drive.google.com/file/d/{urllib.parse.quote(known, safe='')}/view"

    def has_sound(self, known, path):
        """Has Google really got the whole file? -> True, False (not yet) or None (it isn't there any more). Only after True may the one here go."""
        if self.keys.get("place"):
            there = self.sound_place(known)
            if not os.path.isdir(self.keys["place"]):
                return False
            if not os.path.exists(there):
                return None
            try:  # Google's app writes the file's number in the Drive beside it; until it is uploaded that begins with "local"
                with open(there + ":user.drive.id", "rb") as f:
                    number = f.read(200)
            except OSError:
                return False
            return len(number) > 10 and not number.startswith(b"local") and filecmp.cmp(path, there, False)
        got = self._call("GET", f"/drive/v3/files/{urllib.parse.quote(known, safe='')}?fields=md5Checksum,trashed")
        if not got or got.get("trashed"):
            return None
        with open(path, "rb") as f:
            return got.get("md5Checksum") == hashlib.file_digest(f, "md5").hexdigest()

    def _call(self, method, path, body=None, kind="application/json", more={}, wait=60, answer=lambda r: json.loads(r.read() or b"{}")):
        if not self.connected:
            raise Problem("Connect Google Drive first")
        if time.time() > self.until or not self.access:
            got = self._form(TOKEN, {"client_id": self.keys["id"], "client_secret": self.keys["secret"], "refresh_token": self.keys["refresh"], "grant_type": "refresh_token"})
            self.access, self.until = got["access_token"], time.time() + got.get("expires_in", 3600) - 60
        q = urllib.request.Request(API + path, body, {"Authorization": f"Bearer {self.access}", "Content-Type": kind, **more}, method=method)
        try:
            with urllib.request.urlopen(q, timeout=wait) as r:
                return answer(r)
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return None
            if e.code == 401:
                self.access = ""
            text = e.read().decode("utf-8", "replace")
            if "accessNotConfigured" in text or "SERVICE_DISABLED" in text:
                raise Problem("Google Drive API is off. Do step 2 of the setup") from None
            if "storageQuotaExceeded" in text:
                raise Problem("Your Google Drive is full") from None
            raise Problem(f"Google Drive said no ({e.code})") from None
        except OSError:
            raise Problem("Google Drive can't be reached. Check the internet") from None

    def _folder(self):
        for name in (OLD_FOLDER, FOLDER):
            q = urllib.parse.urlencode({"q": f"name='{name}' and mimeType='{DIR}' and trashed=false", "fields": "files(id)"})
            found = (self._call("GET", "/drive/v3/files?" + q) or {}).get("files")
            if found:
                return found[0]["id"]
        return self._call("POST", "/drive/v3/files?fields=id", json.dumps({"name": FOLDER, "mimeType": DIR}).encode())["id"]

    def save(self, name, content, known=""):
        """Writes a Google document. known: id of the same document from before, which is then replaced. -> id"""
        if self.keys.get("place"):
            return self._write(name, content, known)
        def send(method, path, about):
            mark = secrets.token_hex(16)
            body = (f"--{mark}\r\nContent-Type: application/json; charset=UTF-8\r\n\r\n{json.dumps(about)}\r\n--{mark}\r\nContent-Type: text/html; charset=UTF-8\r\n\r\n{content}\r\n--{mark}--\r\n").encode()
            return self._call(method, path + "uploadType=multipart&fields=id,trashed", body, f"multipart/related; boundary={mark}")
        if known and re.fullmatch(r"[\w-]+", known):
            old = send("PATCH", f"/upload/drive/v3/files/{known}?", {"name": name})
            if old and not old.get("trashed"):
                return old["id"]
        return send("POST", "/upload/drive/v3/files?", {"name": name, "mimeType": DOC, "parents": [self._folder()]})["id"]
