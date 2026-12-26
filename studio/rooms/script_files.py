"""Read the words out of a text, Markdown, Word or OpenDocument file. The file itself is never written.
SPDX-License-Identifier: GPL-3.0-or-later
"""
import html
from pathlib import Path
import posixpath
import re
from xml.etree import ElementTree
import zipfile

KINDS = (".txt", ".md", ".docx", ".odt")
FILE_MAX = 200_000_000          # a Word file can hold many pictures
XML_MAX = 30_000_000            # unpacked, whatever the zip claims
WORDS_MAX = 1_000_000           # characters: about 20 hours of speaking
PIECES_MAX = 500_000            # XML elements and runs of text: a script of 50,000 words, much formatted, has under half
NESTED_MAX = 100                # text boxes in text boxes, fields in fields

OFFICE_KINDS = {".docx": "a Word document", ".odt": "an OpenDocument text file"}
NOT_TEXT = "This file is not plain text. Open it in the program that made it, and save a copy as .docx or .txt."
TOO_BIG = "This file is too large to be a script."
LETTERS = "Some letters may be wrong. If so, save the file as UTF-8 and open it again."
LOCKED = "This file is protected with a password. Save a copy without the password, then open that copy."


class Refused(ValueError):
    """The sentence is already written for the person."""


def read(path):
    """(the words in a script file, sentences about what may be wrong or missing).
    Raises ValueError, with one plain sentence, when it cannot be read."""
    path = Path(path)
    kind = path.suffix.lower()
    if kind not in KINDS:
        raise Refused("The Studio can open .txt, .md, .docx and .odt files. Save a copy as one of those.")
    try:
        if not path.is_file():
            raise Refused("This file is no longer there, or it is not a file the Studio can read.")
        size = path.stat().st_size
        if not size:
            raise Refused("This file is empty.")
        if size > (FILE_MAX if kind in OFFICE_KINDS else 4 * WORDS_MAX):
            raise Refused(TOO_BIG)
        text, notes = _office(path, kind) if kind in OFFICE_KINDS else _decode(path.read_bytes())
    except OSError:
        raise Refused("The Studio could not read this file. Close it in other programs, check that you may open it, "
                      "and try again.") from None
    if len(text) > WORDS_MAX:
        raise Refused(TOO_BIG)
    text = _tidy(_plain_markdown(_lines(text)) if kind == ".md" else text)
    if not text.strip():
        raise Refused("There are no words in this file.")
    return text, notes


def _lines(text):
    return re.sub("\r\n|[\r\v\f\x85\u2028\u2029]", "\n", text)


def _tidy(text):
    text = re.sub("[\x00-\x08\x0e-\x1f\x7f\u00ad\ufeff]", "", _lines(text)).replace("\u00a0", " ")
    text = "\n".join(line.rstrip() for line in text.split("\n"))
    return re.sub(r"\n{3,}", "\n\n", text).strip("\n")


# ---- plain text
def _decode(data):
    if data.startswith((b"PK\x03\x04", b"%PDF", b"{\\rtf", b"\xd0\xcf\x11\xe0")):
        raise Refused(NOT_TEXT)
    sure = True
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        try:
            text = data.decode("utf-16")
        except UnicodeDecodeError:
            raise Refused(NOT_TEXT) from None
    else:
        marked = data.startswith(b"\xef\xbb\xbf")
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError:
            sure = False
            text = data.decode("utf-8", "replace")
            # Other encodings almost never look like UTF-8 by chance, so a few bad bytes are only damage.
            if not marked and len(re.findall("[^\x00-\x7f\ufffd]", text)) <= text.count("\ufffd"):
                text = data.decode("cp1252", "replace")
            if text.count("\ufffd") > 1 + len(text) // 10:
                raise Refused(NOT_TEXT) from None
    # A stray control character is harmless. Many of them, or one zero, mean this was never text.
    if "\x00" in text or len(re.findall("[\x01-\x08\x0e-\x1f\x7f]", text)) > 1 + len(text) // 100:
        raise Refused(NOT_TEXT)
    return text, [] if sure else [LETTERS]


# ---- Word and OpenDocument
def _office(path, kind):
    name = OFFICE_KINDS[kind]
    renamed = f"This file is not really {name}. Open it in the program that made it, and save a copy as {kind}."
    with path.open("rb") as stream:
        start = stream.read(8)
        if start == b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1":
            # Word puts a password-protected .docx in the same wrapper that an old .doc uses.
            rest = stream.read()
            raise Refused(LOCKED if "EncryptedPackage".encode("utf-16-le") in rest else renamed)
    if start[:2] != b"PK":
        raise Refused(renamed)
    try:
        with zipfile.ZipFile(path) as pack:
            parts = {item.filename.replace("\\", "/").lower(): item for item in pack.infolist()}
            return (_word if kind == ".docx" else _open_document)(pack, parts, renamed)
    except (Refused, OSError):
        raise
    except Exception:
        # A damaged file fails in many ways: zip, inflate, checksum, encoding, XML.
        raise Refused("This file is damaged and cannot be read. Open it in the program that made it, "
                      "and save a new copy.") from None


def _parse(pack, item, reader):
    """Feed one packed XML part to a reader, a little at a time, so that a small file cannot unpack without end."""
    if item.flag_bits & 1:
        raise Refused(LOCKED)
    if item.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
        raise ValueError("unexpected compression")
    parser = ElementTree.XMLParser(target=reader)
    left = XML_MAX
    with pack.open(item) as stream:
        while chunk := stream.read(65536):
            left -= len(chunk)
            if left < 0:
                raise Refused(TOO_BIG)
            parser.feed(chunk)
    parser.close()
    return reader


# The symbol fonts keep pictures where other fonts keep letters. These are the ones people use.
SYMBOLS = {
    "symbol": {**{code: chr(code) for code in b" !#%&()+,./0123456789:;<=>?[]_{|}"},
               **dict(zip(range(0x41, 0x5b), "\u0391\u0392\u03a7\u0394\u0395\u03a6\u0393\u0397\u0399\u03d1\u039a\u039b\u039c"
                                             "\u039d\u039f\u03a0\u0398\u03a1\u03a3\u03a4\u03a5\u03c2\u03a9\u039e\u03a8\u0396")),
               **dict(zip(range(0x61, 0x7b), "\u03b1\u03b2\u03c7\u03b4\u03b5\u03c6\u03b3\u03b7\u03b9\u03d5\u03ba\u03bb\u03bc"
                                             "\u03bd\u03bf\u03c0\u03b8\u03c1\u03c3\u03c4\u03c5\u03d6\u03c9\u03be\u03c8\u03b6")),
               0x2d: "\u2212", 0xa2: "\u2032", 0xa3: "\u2264", 0xa5: "\u221e", 0xab: "\u2194", 0xac: "\u2190", 0xad: "\u2191",
               0xae: "\u2192", 0xaf: "\u2193", 0xb0: "\u00b0", 0xb1: "\u00b1", 0xb2: "\u2033", 0xb3: "\u2265", 0xb4: "\u00d7",
               0xb7: "\u2022", 0xb8: "\u00f7", 0xb9: "\u2260", 0xba: "\u2261", 0xbb: "\u2248", 0xbc: "\u2026", 0xd2: "\u00ae",
               0xd3: "\u00a9", 0xd4: "\u2122", 0xd6: "\u221a", 0xd7: "\u22c5", 0xdb: "\u21d4", 0xdc: "\u21d0", 0xde: "\u21d2",
               0xe2: "\u00ae", 0xe3: "\u00a9", 0xe4: "\u2122", 0xe5: "\u2211", 0xf2: "\u222b"},
    # Word itself puts these arrows and faces in for -->, <-- and :)
    "wingdings": {0x4a: "\u263a", 0x4c: "\u2639", 0x6c: "\u25cf", 0x6e: "\u25a0", 0xa7: "\u25aa", 0xd8: "\u27a2", 0xdf: "\u2190",
                  0xe0: "\u2192", 0xe1: "\u2191", 0xe2: "\u2193", 0xe7: "\u2190", 0xe8: "\u2192", 0xf3: "\u2194", 0xfb: "\u2717",
                  0xfc: "\u2713"},
}


class Reader:
    """Shared by the XML readers. No recursion, so deep nesting is harmless."""
    spaces = {}
    told = {}                       # elements to name in the notice, and how

    def __init__(self):
        self.path = []              # short names of the open elements
        self.skipping = 0           # how deep we are inside something left out
        self.pieces = 0
        self.missed = {}            # what was left out, in the order it was met
        self.frames = [Frame()]     # the page, then each open paragraph: a text box nests one in another

    def doctype(self, name, pubid, system):
        # Neither format uses one, and entities are how a tiny file becomes a huge one.
        raise ValueError("unexpected document type")

    def count(self):
        self.pieces += 1
        if self.pieces > PIECES_MAX:
            raise Refused(TOO_BIG)

    def start(self, tag, attrs):
        self.count()
        if self.skipping:
            self.skipping += 1
            return
        space, _, local = tag.lstrip("{").rpartition("}")
        short = self.spaces.get(space, "?") + ":" + local
        if short in self.told:
            self.missed[self.told[short]] = True
        if self.enter(short, {key.rpartition("}")[2]: value for key, value in attrs.items()}) is False:
            self.skipping = 1
            return
        self.path.append(short)

    def end(self, tag):
        if self.skipping:
            self.skipping -= 1
            return
        self.leave(self.path.pop())

    def data(self, text):
        self.count()
        if not self.skipping:
            self.words(text)

    def enter(self, name, attrs):
        """Return False to leave out this element and all that is in it."""

    def leave(self, name):
        pass

    def words(self, text):
        pass

    def add(self, text):
        self.frames[-1].text.append(text)

    def symbol(self, code, font):
        """The real character for a code in a symbol font, or nothing."""
        font = re.sub(r"(?<=\S)[0-9]+$", "", font.strip("'\" ").lower())       # OpenDocument may say Wingdings1
        if code < 0x100 or code >> 8 == 0xf0:
            code &= 0xff
            if font in SYMBOLS or re.search("dings|opensymbol|starsymbol", font):
                code = ord(SYMBOLS.get(font, {}).get(code, "\0"))
        if code == 0x20 or chr(code).isprintable():
            return chr(code)
        self.missed["unknown symbols"] = True
        return ""

    def symbols(self, text, font):
        return re.sub("[\uf020-\uf0ff]", lambda m: self.symbol(ord(m[0]), font), text)

    def open_paragraph(self):
        if len(self.frames) > NESTED_MAX:
            raise ValueError("nested too deep")
        self.frames.append(Frame())

    def close_paragraph(self):
        frame = self.frames.pop()
        outer = self.frames[-1]
        outer.carry += frame.text
        if not frame.joins_next:
            outer.end_line()
        outer.lines += frame.lines

    def result(self):
        page = self.frames[0]
        page.end_line()
        return "\n".join(page.lines), [f"Left out: {', '.join(self.missed)}."] if self.missed else []


class Frame:
    def __init__(self):
        self.text, self.lines, self.carry, self.joins_next = [], [], [], False

    def end_line(self):
        self.lines.append("".join(self.carry))
        self.carry = []


class Relations(Reader):
    main = None

    def enter(self, name, attrs):
        if name == "?:Relationship" and attrs.get("Type", "").endswith("/officeDocument"):
            self.main = attrs.get("Target")


class WordReader(Reader):
    spaces = {"http://schemas.openxmlformats.org/wordprocessingml/2006/main": "w",
              "http://purl.oclc.org/ooxml/wordprocessingml/main": "w",
              "http://schemas.openxmlformats.org/officeDocument/2006/math": "m",
              "http://purl.oclc.org/ooxml/officeDocument/math": "m",
              "http://schemas.openxmlformats.org/markup-compatibility/2006": "mc"}
    left_out = {"w:delText", "w:delInstrText", "w:instrText", "w:pPrChange", "w:rPrChange", "w:sdtPr", "w:rt"}
    marks = {"w:tab": "\t", "w:ptab": "\t", "w:br": "\n", "w:cr": "\n", "w:noBreakHyphen": "-"}
    told = {"w:footnoteReference": "footnotes", "w:endnoteReference": "endnotes", "w:commentReference": "comments"}
    unseen = {"w:vanish": "hidden text", "w:strike": "struck-out text", "w:dstrike": "struck-out text"}

    def __init__(self, renamed, plain_fields=False):
        super().__init__()
        self.renamed, self.plain_fields = renamed, plain_fields
        self.choices = []           # for each AlternateContent: has one version been read?
        self.fields = []            # for each open field: are we still in its code?
        self.dead_rows = []
        self.runs = [Run()]         # the open runs, as a text box in a run holds more of them

    def enter(self, name, attrs):
        parent = self.path[-1] if self.path else ""
        if not parent and name != "w:document":
            raise Refused(self.renamed)
        if name in self.left_out:
            return False
        if name in ("w:del", "w:moveFrom"):
            if parent == "w:rPr" and self.path[-2] == "w:pPr":
                self.frames[-1].joins_next = True       # the paragraph mark itself was deleted
            elif parent == "w:trPr" and self.dead_rows:
                self.dead_rows[-1] = True
            return False
        if name == "mc:AlternateContent":
            self.choices.append(False)
        elif name in ("mc:Choice", "mc:Fallback") and self.choices:
            if self.choices[-1]:
                return False
            self.choices[-1] = True
        elif name == "w:tr":
            self.dead_rows.append(False)
        elif name == "w:tc" and self.dead_rows and self.dead_rows[-1]:
            return False
        elif name == "w:p":
            self.open_paragraph()
        elif name in ("w:r", "m:r"):
            self.runs.append(Run())
        elif parent == "w:rPr" and self.path[-2] in ("w:r", "m:r"):
            if name in self.unseen and attrs.get("val") not in ("0", "false", "off"):
                self.runs[-1].unseen = self.unseen[name]
            elif name == "w:rFonts":
                self.runs[-1].font = attrs.get("ascii", "symbol")
        elif name == "w:sym":
            code = attrs.get("char", "")
            self.show(self.symbol(int(code, 16) if re.fullmatch("[0-9a-fA-F]{1,4}", code) else 0, attrs.get("font", "")))
        elif name == "w:numId" and parent == "w:numPr" and attrs.get("val") != "0":
            self.missed["list numbers or bullets"] = True
        elif name in ("m:den", "m:sup"):
            self.show("/" if name == "m:den" else "^")      # or a half would read as 12
        elif name == "w:fldChar" and not self.plain_fields:
            step = attrs.get("fldCharType")
            if step == "begin":
                if len(self.fields) > NESTED_MAX:
                    raise ValueError("nested too deep")
                self.fields.append(True)
            elif step == "separate" and self.fields:
                self.fields[-1] = False
            elif step == "end" and self.fields:
                self.fields.pop()
        elif name in self.marks and parent == "w:r":
            self.show(self.marks[name])

    def leave(self, name):
        if name == "w:p":
            self.close_paragraph()
        elif name in ("w:r", "m:r"):
            self.runs.pop()
        elif name == "w:tr":
            self.dead_rows.pop()
        elif name == "mc:AlternateContent":
            self.choices.pop()
        elif name == "w:tc" and self.frames[-1].carry:
            self.frames[-1].end_line()

    def words(self, text):
        if self.path and self.path[-1] in ("w:t", "m:t"):
            self.show(self.symbols(re.sub(r"[\r\n\t]", " ", text), self.runs[-1].font))

    def show(self, text):
        if not text or True in self.fields:
            return
        if not self.runs[-1].unseen:
            self.add(text)
        elif text.strip():
            self.missed[self.runs[-1].unseen] = True


class Run:
    unseen, font = "", "symbol"


def _word(pack, parts, renamed):
    main = "word/document.xml"
    if "_rels/.rels" in parts:
        target = _parse(pack, parts["_rels/.rels"], Relations()).main
        if target:
            main = posixpath.normpath(target.lstrip("/")).lower()
    if main not in parts:
        raise Refused(renamed)
    reader = _parse(pack, parts[main], WordReader(renamed))
    if reader.fields:
        # A field was never closed. Its result may hide the rest of the script, so read past the field marks.
        reader = _parse(pack, parts[main], WordReader(renamed, plain_fields=True))
    return reader.result()


class Manifest(Reader):
    locked = False

    def enter(self, name, attrs):
        self.locked |= name == "?:encryption-data"


class OpenDocumentReader(Reader):
    spaces = {"urn:oasis:names:tc:opendocument:xmlns:office:1.0": "office",
              "urn:oasis:names:tc:opendocument:xmlns:text:1.0": "text",
              "urn:oasis:names:tc:opendocument:xmlns:drawing:1.0": "draw",
              "urn:oasis:names:tc:opendocument:xmlns:style:1.0": "style",
              "http://www.w3.org/1998/Math/MathML": "math",
              "urn:oasis:names:tc:opendocument:xmlns:svg-compatible:1.0": "svg"}
    left_out = {"text:note", "office:annotation", "text:tracked-changes", "text:ruby-text", "office:forms",
                "office:binary-data", "office:event-listeners", "svg:title", "svg:desc", "math:annotation"}
    told = {"office:annotation": "comments", "text:list-item": "list numbers or bullets"}

    styled = {"text:p", "text:h", "text:span"}

    def __init__(self):
        super().__init__()
        self.found = False
        self.style = None
        self.unseen, self.font_of, self.fonts = {}, {}, ["symbol"]

    def enter(self, name, attrs):
        parent = self.path[-1] if self.path else ""
        if name == "text:note":
            self.missed["endnotes" if attrs.get("note-class") == "endnote" else "footnotes"] = True
        elif name == "draw:object" and "href" in attrs:
            self.missed["equations or charts"] = True       # kept in a part of their own
        if name in self.left_out or parent == "draw:object" and name != "math:math":
            return False
        if name == "style:style":
            self.style = attrs.get("name")
        elif name == "style:text-properties" and parent == "style:style":
            if attrs.get("display") == "none":
                self.unseen[self.style] = "hidden text"
            elif attrs.get("text-line-through-style", "none") != "none":
                self.unseen[self.style] = "struck-out text"
            if font := attrs.get("font-name") or attrs.get("font-family"):
                self.font_of[self.style] = font
        if name in self.styled:
            style = attrs.get("style-name")
            if style in self.unseen:
                self.missed[self.unseen[style]] = True
                return False
            self.fonts.append(self.font_of.get(style, self.fonts[-1]))
        if name == "office:text":
            self.found = True
        elif name in ("text:p", "text:h"):
            self.open_paragraph()
        elif len(self.frames) > 1:
            if name == "text:s":
                count = attrs.get("c", "1")
                self.add(" " * (min(int(count), 100) if re.fullmatch("[0-9]{1,9}", count) else 1))
            elif name == "text:tab":
                self.add("\t")
            elif name == "text:line-break":
                self.add("\n")

    def leave(self, name):
        if name in self.styled:
            self.fonts.pop()
        if name in ("text:p", "text:h"):
            self.close_paragraph()

    def words(self, text):
        if len(self.frames) == 1:
            return
        # The format counts any run of plain white space as one space, and none at the start of a line.
        text = self.symbols(re.sub(r"[ \t\r\n]+", " ", text), self.fonts[-1])
        before = self.frames[-1].text
        if not before or before[-1][-1:] in ("", " ", "\t", "\n"):
            text = text.lstrip(" ")
        if text:
            self.add(text)


def _open_document(pack, parts, renamed):
    if "encrypted-package" in parts:
        raise Refused(LOCKED)
    if "meta-inf/manifest.xml" in parts and _parse(pack, parts["meta-inf/manifest.xml"], Manifest()).locked:
        raise Refused(LOCKED)
    if "content.xml" not in parts:
        raise Refused(renamed)
    reader = _parse(pack, parts["content.xml"], OpenDocumentReader())
    if not reader.found:
        raise Refused(renamed)
    return reader.result()


# ---- Markdown
# Text that must come through untouched is swapped for a numbered marker, and put back at the end.
OPEN, CLOSE = "\ue000", "\ue001"
FENCE = re.compile(r"\s*(`{3,}(?=[^`]*$)|~{3,})")
LITERAL = re.compile(r"(?P<code>(?<!`)(?P<ticks>`{1,3})(?!`)(?P<inside>[^`]+)(?P=ticks)(?!`))"
                     r"|\\(?P<escaped>[!-/:-@\[-`{-~])"
                     r"|(?P<cue>\{[^{}\n]*\})")
LINK_TEXT = r"\[((?:[^\[\]\n]|\n(?![ \t]*\n)|\[[^\[\]\n]*\])*)\]"
LINK = re.compile(r"(!?)" + LINK_TEXT + r"\((?:<[^<>\n]*>|[^()\s<>]*(?:\([^()\s]*\)[^()\s]*)*)"
                  r"(?:[ \t]+(?:\"[^\"\n]*\"|'[^'\n]*'))?[ \t]*\)")
NAMED_LINK = re.compile(r"(!?)" + LINK_TEXT + r"(?:\[([^\[\]\n]*)\])?")
# "[Host]: Welcome" is a line of script. Only an address after the colon makes it a link definition.
DEFINITION = re.compile(r"^ {0,3}\[([^\[\]\n]+)\]:[ \t]*(?=\S*://|[/#<]|\.\.?/|mailto:|\S*[a-z]\.[a-z]{2})\S+"
                        r"(?:[ \t]+(?:\"[^\"\n]*\"|'[^'\n]*'|\([^()\n]*\)))?[ \t]*$", re.M)
ADDRESS = re.compile(r"\b[a-z][a-z0-9+.-]{1,15}://[^\s<>]*[^\s<>*_.,;:!?)\"'\]}`~]", re.I)
TAG = re.compile(r"</?(?:a|abbr|b|big|center|code|dd|del|details|div|dl|dt|em|font|h[1-6]|hr|i|img|ins|kbd|li|mark|ol|p|pre"
                 r"|q|s|small|span|strong|sub|summary|sup|table|tbody|td|th|thead|tr|u|ul)"
                 # "<A long pause>" is a cue. A tag has name=value, or nothing.
                 r"(?:\s+[\w:.-]+\s*=\s*(?:\"[^\"<>]*\"|'[^'<>]*'|[^\s\"'<>=]+))*\s*/?>", re.I)
BULLET = re.compile(r"[-+*][ \t]+(?:\[[ xX]\][ \t]+)?(?=\S)")
SETTINGS = set("title subtitle date author authors tags layout description draft slug category categories lang language "
               "keywords permalink aliases published updated created modified lastmod version".split())
RUN = re.compile(r"\*+|_+|(?<!~)~~(?!~)")


def _plain_markdown(text):
    kept = []

    def keep(words):
        kept.append(words)
        return f"{OPEN}{len(kept) - 1}{CLOSE}"

    def literal(match):
        if match["code"]:
            return keep(" ".join(match["inside"].split())) if "\n\n" not in match["inside"] else match[0]
        return keep(match["escaped"] or match["cue"])

    text = _without_front_matter(text.lstrip("\ufeff").replace(OPEN, "").replace(CLOSE, ""))
    text = _without_comments(_without_fences(text, keep))
    text = LITERAL.sub(literal, text)

    names = set()
    text = DEFINITION.sub(lambda m: names.add(m[1].lower()) or "", text)
    text = re.sub(r"^ {0,3}\[\^[^\[\]\n]+\]:.*$|\[\^[^\[\]\n]+\]", "", text, flags=re.M)
    for _ in range(2):              # twice, for a picture inside a link
        text = LINK.sub(lambda m: "" if m[1] else m[2], text)
    if names:
        text = NAMED_LINK.sub(lambda m: m[0] if (m[3] or m[2]).lower() not in names else "" if m[1] else m[2], text)
    text = ADDRESS.sub(lambda m: keep(m[0]), text)
    text = re.sub(f"<({OPEN}[0-9]+{CLOSE}|[\\w.+-]{{1,64}}@[\\w.-]{{1,255}})>", r"\1", text)
    text = TAG.sub("", re.sub(r"<br\s*/?>", "\n", text, flags=re.I))

    text = _without_block_marks(text)
    text = "\n\n".join(_without_emphasis(part) for part in re.split(r"\n(?:[ \t]*\n)+", text))
    text = re.sub(r"\\$", "", text, flags=re.M)
    text = re.sub(r"&(?:#\d{1,7}|#[xX][0-9a-fA-F]{1,6}|[a-zA-Z][a-zA-Z0-9]{1,31});", lambda m: html.unescape(m[0]), text)
    while OPEN in text:             # a kept piece can hold an earlier one
        text = re.sub(f"{OPEN}([0-9]+){CLOSE}", lambda m: kept[int(m[1])], text)
    return text


def _without_front_matter(text):
    lines = text.split("\n")
    if lines[0].rstrip() != "---":
        return text
    for i, line in enumerate(lines[1:], 1):
        if line.rstrip() in ("---", "..."):
            return "\n".join(lines[i + 1:]) if i > 1 else text
        # A script can also start with a ruled line. Only the usual settings, with no gap, are front matter.
        key = re.match(r"([\w-]+)[ \t]*:", line)
        if key[1].lower() not in SETTINGS if key else i == 1 or not re.match(r"[ \t]+\S|- |#", line):
            break
    return text


def _without_fences(text, keep):
    out, fence, quoted = [], None, False
    for line in text.split("\n"):
        bare = re.sub(r"^\s{0,3}>[ \t]?", "", line)
        if fence is None:
            match = FENCE.match(bare)
            if match:
                fence, quoted = match[1], bare != line
            else:
                out.append(line)
            continue
        if quoted:
            line = bare
        end = line.strip()
        if len(end) >= len(fence) and set(end) == {fence[0]}:
            fence = None
        else:
            out.append(keep(line) if line.strip() else "")
    return "\n".join(out)


def _without_comments(text):
    out, at = [], 0
    while (start := text.find("<!--", at)) >= 0 and (end := text.find("-->", start + 4)) >= 0:
        out.append(text[at:start])
        at = end + 3
    return "".join(out) + text[at:]


def _without_block_marks(text):
    out = []
    before = ""
    for line in text.split("\n"):
        line = line.strip()
        for _ in range(10):         # marks can nest: a quote, holding a list, holding a heading
            shape = "".join(line.split())
            if (len(shape) > 2 and set(shape) in ({"-"}, {"*"}, {"_"})) or (
                    before and len(line) > 1 and set(line) in ({"="}, {"-"})):
                line = ""
            elif line.startswith(">"):
                line = line[1:].lstrip()
            elif heading := re.match(r"#{1,6}(?:[ \t]+|$)", line):
                line = line[heading.end():]
                closed = line.rstrip("#")
                if closed[-1:] in ("", " ", "\t"):
                    line = closed.rstrip()
                break
            elif item := BULLET.match(line):
                line = line[item.end():]
            else:
                break
        if "|" in line and "-" in line and not set(line) - set("|:- \t"):
            continue                # the ruled line under a table's headings
        if len(line) > 1 and line[0] == line[-1] == "|":
            line = "  ".join(cell.strip() for cell in line[1:-1].split("|"))
        out.append(line)
        before = line
    return "\n".join(out)


def _without_emphasis(text):
    """Pair up the marks as Markdown does, and drop the pairs. A mark with no partner is a real character."""
    waiting = {"*": [], "_": [], "~": []}
    drop = set()
    for run in RUN.finditer(text):
        mark, first, last = run[0][0], run.start(), run.end()
        left, right = text[first - 1:first] or " ", text[last:last + 1] or " "
        opens, closes = not right.isspace(), not left.isspace()
        if opens and closes:
            word_left, word_right = (c.isalnum() or c in (OPEN, CLOSE) for c in (left, right))
            if mark == "_" and word_left and word_right or left.isdigit() and right.isdigit():
                continue            # snake_case, 2*3
            if word_left != word_right:
                # Beside a word on one side only. A double mark is clear enough to do either.
                if len(run[0]) == 1 or mark == "_":
                    opens, closes = word_right, word_left
        if closes:
            while first < last and waiting[mark]:
                start, stop = waiting[mark].pop()
                size = min(stop - start, last - first)
                drop.update(range(stop - size, stop))
                drop.update(range(first, first + size))
                first += size
                if stop - size > start:
                    waiting[mark].append((start, stop - size))
        if opens and first < last:
            waiting[mark].append((first, last))
    return "".join(c for i, c in enumerate(text) if i not in drop) if drop else text
