"""Opening a script from a file, and putting it in the editor. SPDX-License-Identifier: GPL-3.0-or-later"""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import zipfile

if __name__ != "__main__":
    import pytest

    from studio.rooms import script_files

W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
STRICT = "http://purl.oclc.org/ooxml/wordprocessingml/main"
MC = "http://schemas.openxmlformats.org/markup-compatibility/2006"
MATH = "http://schemas.openxmlformats.org/officeDocument/2006/math"
RELS = ('<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="r1" '
        'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="%s"/></Relationships>')


def pack(path, parts):
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as out:
        for name, data in parts.items():
            out.writestr(name, data)
    return path


def word(path, body, space=W, main="word/document.xml", head="", **more):
    document = f'<?xml version="1.0" encoding="UTF-8"?>{head}<w:document xmlns:w="{space}" xmlns:mc="{MC}" xmlns:m="{MATH}"><w:body>{body}</w:body></w:document>'
    return pack(path, {"_rels/.rels": RELS % main, main: document, **more})


def odt(path, body, manifest="<manifest/>", kind="text", styles=""):
    ns = "urn:oasis:names:tc:opendocument:xmlns:"
    content = (f'<office:document-content xmlns:office="{ns}office:1.0" xmlns:text="{ns}text:1.0" xmlns:draw="{ns}drawing:1.0" '
               f'xmlns:svg="{ns}svg-compatible:1.0" '
               f'xmlns:style="{ns}style:1.0" xmlns:math="http://www.w3.org/1998/Math/MathML">'
               f'<office:automatic-styles>{styles}</office:automatic-styles><office:body><office:{kind}>{body}</office:{kind}></office:body></office:document-content>')
    return pack(path, {"mimetype": "x", "META-INF/manifest.xml": manifest, "content.xml": content})


def p(*runs):
    return "<w:p>" + "".join(r if r.startswith("<") else f'<w:r><w:t xml:space="preserve">{r}</w:t></w:r>' for r in runs) + "</w:p>"


def r(inside):
    return f"<w:r>{inside}</w:r>"


def field(step):
    return r(f'<w:fldChar w:fldCharType="{step}"/>')


def sym(font, code):
    return r(f'<w:sym w:font="{font}" w:char="{code}"/>')


def look(mark, text):
    return r(f"<w:rPr>{mark}</w:rPr><w:t>{text}</w:t>")


BOX = "<w:pict><w:txbxContent>" + "%s" + "</w:txbxContent></w:pict>"
DELETED = '<w:del w:id="1"><w:r><w:delText>old</w:delText></w:r></w:del>'
GONE_MARK = '<w:pPr><w:rPr><w:del w:id="2"/></w:rPr></w:pPr>'

WORD_CASES = {
    "paragraphs": (p("One.") + p() + p("Two ", "and three."), "One.\n\nTwo and three."),
    "table in order": (p("Before") + "<w:tbl><w:tr><w:tc>" + p("A") + p("B") + "</w:tc><w:tc>" + p("C") + "</w:tc></w:tr></w:tbl>" + p("After"),
                       "Before\nA\nB\nC\nAfter"),
    "tab, breaks and hyphen": (p(r("<w:t>a</w:t><w:tab/><w:t>b</w:t><w:br/><w:t>c</w:t><w:cr/><w:t>d</w:t><w:noBreakHyphen/><w:t>e</w:t>")),
                               "a\tb\nc\nd-e"),
    "tab stops are not tabs": (p('<w:pPr><w:tabs><w:tab w:val="left" w:pos="720"/></w:tabs></w:pPr>', "Text"), "Text"),
    "deletions and insertions": (p("Keep ", DELETED, '<w:ins w:id="3">' + r("<w:t>new</w:t>") + "</w:ins>"), "Keep new"),
    "moved words once": (p('<w:moveFrom w:id="1">' + r("<w:t>moved</w:t>") + "</w:moveFrom>", "x") + p('<w:moveTo w:id="1">' + r("<w:t>moved</w:t>") + "</w:moveTo>"),
                         "x\nmoved"),
    "deleted paragraph mark": (p(GONE_MARK, "Joined ") + p("up."), "Joined up."),
    "deleted paragraph leaves no gap": (p("A") + p(GONE_MARK, DELETED) + p("B"), "A\nB"),
    "deleted table row": ("<w:tbl><w:tr><w:trPr><w:del w:id='1'/></w:trPr><w:tc>" + p("gone") + "</w:tc></w:tr><w:tr><w:tc>" + p("kept") + "</w:tc></w:tr></w:tbl>",
                          "kept"),
    "field code": (p("Page ", field("begin"), r("<w:instrText> PAGE </w:instrText>"), field("separate"), "4", field("end"), "."), "Page 4."),
    "field inside a field code": (p(field("begin"), r("<w:instrText>IF </w:instrText>"), field("begin"), r("<w:instrText>NAME</w:instrText>"),
                                    field("separate"), "hidden", field("end"), field("separate"), "Shown", field("end")), "Shown"),
    "field never closed": (p(field("begin"), r("<w:instrText>PAGE</w:instrText>"), "First.") + p("Second."), "First.\nSecond."),
    "simple field and link": (p('<w:fldSimple w:instr=" DATE ">' + r("<w:t>today</w:t>") + "</w:fldSimple>", "<w:hyperlink>" + r("<w:t> here</w:t>") + "</w:hyperlink>"),
                              "today here"),
    "comments and footnotes": (p("Said", r('<w:footnoteReference w:id="1"/>'), r('<w:commentReference w:id="1"/>'), "."), "Said."),
    "text box once": (p("Out", "<w:r><mc:AlternateContent><mc:Choice Requires='wps'>" + BOX % p("Box") + "</mc:Choice><mc:Fallback>" + BOX % p("Box")
                        + "</mc:Fallback></mc:AlternateContent></w:r>", "side"), "Outside\nBox"),
    "old text box": (p("Side", r(BOX % (p("Box 1") + p("Box 2")))) + p("Next"), "Side\nBox 1\nBox 2\nNext"),
    "content control": ("<w:sdt><w:sdtPr><w:alias w:val='x'/></w:sdtPr><w:sdtContent>" + p("Inside") + "</w:sdtContent></w:sdt>", "Inside"),
    "letters and marks": (p("Caf\u00e9 &amp; \U0001f600 // {smile} [slow]"), "Caf\u00e9 & \U0001f600 // {smile} [slow]"),
    "symbols": (p("20", sym("Symbol", "F0B0"), sym("Wingdings", "F0E0"), sym("Segoe UI Symbol", "2713"), sym("Arial", "F0E9"),
                  look('<w:rFonts w:ascii="Wingdings"/>', "\uf0e0"), sym("Webdings", "F021")), "20\u00b0\u2192\u2713\u00e9\u2192"),
    "equation": (p("Half is ", "<m:oMath><m:f><m:num><m:r><m:t>1</m:t></m:r></m:num><m:den><m:r><m:t>2</m:t></m:r></m:den></m:f></m:oMath>"),
                 "Half is 1/2"),
    "hidden and struck out": (p("A", look("<w:vanish/>", "b"), look("<w:strike/>", "c"), look('<w:dstrike w:val="1"/>', "d"),
                                look('<w:strike w:val="0"/>', "E"), look('<w:vanish w:val="false"/>', "F")), "AEF"),
    "many blank paragraphs": (p() + p("A") + p() * 5 + p("B") + p(), "A\n\nB"),
}

if __name__ != "__main__":
    @pytest.mark.parametrize("case", WORD_CASES)
    @pytest.mark.parametrize("space", [W, STRICT], ids=["usual", "strict"])
    def test_word(tmp_path, case, space):
        body, wanted = WORD_CASES[case]
        file = word(tmp_path / "a.docx", body, space, **{"word/footnotes.xml": "NOTE", "word/comments.xml": "COMMENT"})
        before = file.read_bytes()
        assert script_files.read(file)[0] == wanted
        assert file.read_bytes() == before

    def refused(path):
        started = time.monotonic()
        with pytest.raises(ValueError) as caught:
            script_files.read(path)
        message = str(caught.value)
        assert message.endswith(".") and "\n" not in message and "\u2014" not in message and "Error" not in message
        assert time.monotonic() - started < 20
        return message

    def test_word_main_part_elsewhere(tmp_path):
        assert script_files.read(word(tmp_path / "A.DOCX", p("Hello"), main="word/document2.xml"))[0] == "Hello"

    def test_office_files_that_cannot_be_read(tmp_path):
        good = word(tmp_path / "good.docx", p("Hello there. " * 500)).read_bytes()
        inside = good.index(b"word/document.xml") + 40
        cases = {
            "cut.docx": (good[:len(good) // 2], "damaged"),
            "flipped.docx": (good[:inside] + bytes(20) + good[inside + 20:], "damaged"),
            "text.docx": (b"Just words", "not really a Word"),
            "empty.docx": (b"", "empty"),
            "locked.docx": (b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + bytes(600) + "EncryptedPackage".encode("utf-16-le"), "password"),
            "old.docx": (b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + bytes(600), "not really a Word"),
            "text.odt": (b"Just words", "not really an OpenDocument"),
        }
        for name, (data, wanted) in cases.items():
            file = tmp_path / name
            file.write_bytes(data)
            message = refused(file)
            assert wanted in message, (name, message)
        assert "not really" in refused(pack(tmp_path / "zip.docx", {"a.txt": "x"}))
        assert "not really" in refused(pack(tmp_path / "zip.odt", {"a.txt": "x"}))
        assert "not really" in refused(pack(tmp_path / "other.docx", {"word/document.xml": "<html/>"}))
        assert "damaged" in refused(pack(tmp_path / "broken.docx", {"word/document.xml": "<w:document"}))
        assert "no words" in refused(word(tmp_path / "blank.docx", p() + p(" ")))
        assert "not really" in refused(odt(tmp_path / "sheet.odt", "", kind="spreadsheet"))
        assert "password" in refused(odt(tmp_path / "locked.odt", "", manifest="<m><encryption-data/></m>"))
        assert "password" in refused(pack(tmp_path / "locked2.odt", {"encrypted-package": "x"}))

    def test_office_files_made_to_do_harm(tmp_path):
        entity = '<!DOCTYPE w [<!ENTITY a "aaaaaaaaaa"><!ENTITY b "&a;&a;&a;&a;">]>'
        assert "damaged" in refused(word(tmp_path / "entity.docx", p("&b;"), head=entity))
        outside = '<!DOCTYPE w [<!ENTITY a SYSTEM "file:///etc/hostname">]>'
        assert "damaged" in refused(word(tmp_path / "outside.docx", p("&a;"), head=outside))
        assert "too large" in refused(word(tmp_path / "bomb.docx", p(" " * 40_000_000)))
        assert "too large" in refused(word(tmp_path / "long.docx", p("word " * 500_000)))
        deep = 200_000
        assert script_files.read(word(tmp_path / "deep.docx", "<w:x>" * deep + p("Down") + "</w:x>" * deep))[0] == "Down"
        spaces = '<text:p>a<text:s text:c="999999999"/>b</text:p>'
        assert len(script_files.read(odt(tmp_path / "spaces.odt", spaces))[0]) < 200

    def test_small_files_with_very_much_in_them(tmp_path):
        for name, body, wanted in (
                ("marks", "<w:p><w:pPr><w:rPr><w:del/></w:rPr></w:pPr><w:r><w:t>a</w:t></w:r></w:p>" * 60_000 + p("End"), None),
                ("elements", "<w:p/>" * 3_000_000, "too large"),
                ("lines", "\n" * 29_000_000, "too large"),
                ("nested", "<w:p>" * 200_000 + "</w:p>" * 200_000, "damaged"),
                ("fields", field("begin") * 200_000, "damaged")):
            file = word(tmp_path / (name + ".docx"), body)
            started = time.monotonic()
            if wanted:
                assert wanted in refused(file)
            else:
                assert script_files.read(file)[0] == "a" * 60_000 + "End"
            assert time.monotonic() - started < 8, name

    def test_what_was_left_out_is_said(tmp_path):
        file = word(tmp_path / "a.docx", p('<w:pPr><w:numPr><w:numId w:val="1"/></w:numPr></w:pPr>', "A", r('<w:footnoteReference w:id="1"/>'),
                    r('<w:endnoteReference w:id="1"/>'), r('<w:commentReference w:id="1"/>'), look("<w:vanish/>", "b"), look("<w:strike/>", "c"),
                    sym("Wingdings", "F021")))
        assert script_files.read(file) == ("A", ["Left out: list numbers or bullets, footnotes, endnotes, comments, hidden text, "
                                                 "struck-out text, unknown symbols."])
        assert script_files.read(word(tmp_path / "b.docx", p('<w:pPr><w:numPr><w:numId w:val="0"/></w:numPr></w:pPr>', "A")))[1] == []
        styles = ('<style:style style:name="T1"><style:text-properties style:text-line-through-style="solid"/></style:style>'
                  '<style:style style:name="T2"><style:text-properties text:display="none"/></style:style>'
                  '<style:style style:name="T3"><style:text-properties style:font-name="Wingdings1"/></style:style>')
        body = ('<text:p>20\uf0b0<text:span text:style-name="T3">\uf0e0</text:span><text:span text:style-name="T1">x</text:span>'
                '<text:span text:style-name="T2">y</text:span> <draw:object><math:math><math:mi>z</math:mi><math:annotation>no</math:annotation>'
                '</math:math></draw:object><text:note text:note-class="endnote"/><draw:object draw:href="./Object 1"/></text:p>')
        assert script_files.read(odt(tmp_path / "a.odt", body, styles=styles)) == (
            "20\u00b0\u2192 z", ["Left out: struck-out text, hidden text, endnotes, equations or charts."])

    def test_letters_that_may_be_wrong(tmp_path):
        file = tmp_path / "a.txt"
        file.write_bytes("Caf\u00e9 \u201cone\u201d ".encode() + b"\xff two")
        assert script_files.read(file) == ("Caf\u00e9 \u201cone\u201d \ufffd two", [script_files.LETTERS])
        file.write_bytes(b"\xef\xbb\xbfOne \xff two")
        assert script_files.read(file) == ("One \ufffd two", [script_files.LETTERS])
        for words, encoding in (("\u041f\u0440\u0438\u0432\u0435\u0442", "cp1251"), ("\u017b\u00f3\u0142w", "cp1250"),
                                ("Tr\u00e8s fran\u00e7ais, un tr\u00e8s long script", "mac-roman")):
            file.write_bytes(words.encode(encoding))
            assert script_files.read(file)[1] == [script_files.LETTERS]
        file.write_bytes("Caf\u00e9".encode())
        assert script_files.read(file)[1] == []

    def test_open_document(tmp_path):
        body = ('<text:tracked-changes><text:p>removed</text:p></text:tracked-changes><text:h>Title</text:h>\n'
                '<text:p>One<text:s text:c="3"/>two<text:tab/>three<text:line-break/>four</text:p>'
                '<text:p>\n  Split\n  <text:span>words</text:span> here<text:note><text:note-citation>1</text:note-citation>'
                '<text:note-body><text:p>note</text:p></text:note-body></text:note>.'
                '<office:annotation><text:p>remark</text:p></office:annotation></text:p><text:p/><text:p/><text:p/>'
                '<text:list><text:list-item><text:p>Item</text:p></text:list-item></text:list>'
                '<text:p>Beside<draw:frame><draw:text-box><text:p>Box</text:p></draw:text-box><svg:desc>picture</svg:desc></draw:frame></text:p>')
        assert script_files.read(odt(tmp_path / "a.odt", body))[0] == (
            "Title\nOne   two\tthree\nfour\nSplit words here.\n\nItem\nBeside\nBox")

    def test_plain_text(tmp_path):
        file = tmp_path / "a.txt"
        words = "Caf\u00e9 \u2019 one.\r\n\r\n\r\n\r\nTwo // {cue} *star*\rThree"
        wanted = "Caf\u00e9 \u2019 one.\n\nTwo // {cue} *star*\nThree"
        for data in (words.encode("utf-8"), words.encode("utf-8-sig"), words.encode("utf-16"), words.encode("cp1252"),
                     b"\xfe\xff" + words.encode("utf-16-be")):
            file.write_bytes(data)
            assert script_files.read(file)[0] == wanted
        for data in (bytes(range(256)) * 20, b"\x89PNG\r\n\x1a\n\x00\x00", b"PK\x03\x04abc", b"%PDF-1.7 words", b"{\\rtf1 words}",
                     b"\xff\xfea", b"\xff\xfe\x00\xd8a\x00", "words".encode("utf-16-le"), b"\x81\x8d\x8f"):
            file.write_bytes(data)
            assert "not plain text" in refused(file)
        file.write_bytes(b" \r\n\t ")
        assert "no words" in refused(file)
        file.write_bytes(b"a" * 9_000_000)
        assert "too large" in refused(file)
        assert "no longer there" in refused(tmp_path / "missing.txt")
        (tmp_path / "folder.txt").mkdir()
        assert "not a file" in refused(tmp_path / "folder.txt")
        assert ".docx" in refused(tmp_path / "a.pdf")

    MARKDOWN = {
        "---\ntitle: A video\ntags:\n  - one\n---\n# Hello #\n\nWords": "Hello\n\nWords",
        "---\n\nHost: Hello\n\nGuest: Hi\n\n---\nBye": "Host: Hello\n\nGuest: Hi\n\nBye",
        "---\nHost says hello\n---\nBye": "Host says hello\n\nBye",
        "Title\n=====\nText\n\nSub\n---\nMore": "Title\n\nText\n\nSub\n\nMore",
        "**Bold** and *soft* and __strong__ and _light_ and ***both*** and ~~gone~~.": "Bold and soft and strong and light and both and gone.",
        "**a *b* c** *d **e***": "a b c d e",
        "**Note:**this and un**believ**able": "Note:this and unbelievable",
        "snake_case_name and 2 * 3 * 4 and 2*3*4 and a 5* hotel": "snake_case_name and 2 * 3 * 4 and 2*3*4 and a 5* hotel",
        "See https://example.com/a_b_c*d/_x_ // then stop.": "See https://example.com/a_b_c*d/_x_ // then stop.",
        "One // {smile *now*} two {camera 2} [look up] // *three*": "One // {smile *now*} two {camera 2} [look up] // three",
        "//\n{camera 2}\n[slow]": "//\n{camera 2}\n[slow]",
        "[wait][smile] [Host]: Welcome": "[wait][smile] [Host]: Welcome",
        "[Host]: Welcome\n[Guest]: Thanks.": "[Host]: Welcome\n[Guest]: Thanks.",
        "A [link](https://example.com/x_(y) \"T\") and [pause] (smile) ![pic](p.png)[![i](i.png)](u)end": "A link and [pause] (smile) end",
        "A [named][ref] and [Ref] and [note].\n\n[ref]: https://example.com 'T'": "A named and Ref and [note].",
        "<https://example.com/a_b> and <me@example.com> 1 < 2 > 0": "https://example.com/a_b and me@example.com 1 < 2 > 0",
        "- one\n- [x] two\n  * three\n1. four\n2) five\n+ six": "one\ntwo\nthree\n1. four\n2) five\nsix",
        "3. 2. 1. Go!\n\n42. That is the answer.\n- 7. Seven": "3. 2. 1. Go!\n\n42. That is the answer.\n7. Seven",
        "---\nHost: Hello\nGuest: Hi\n---\nBye": "Host: Hello\nGuest: Hi\n\nBye",
        "---\n# Hello\n---\nBye": "Hello\n\nBye",
        "<A long pause> <I think so> <a href='x' class=b>link</a> <hr/>": "<A long pause> <I think so> link",
        "The answer is\n42. Next": "The answer is\n42. Next",
        "2026. A year.\n-5 degrees": "2026. A year.\n-5 degrees",
        "> Quoted\n> > - deeper\n>\n> end": "Quoted\ndeeper\n\nend",
        "A<!-- hidden\n\nnote -->B <!-- never closed": "AB <!-- never closed",
        "```python\n# not *a* title\n- x\n```\nafter": "# not *a* title\n- x\nafter",
        "~~~\ncode\n```\n~~~\n`x_y_z *q*` ``b``": "code\n```\nx_y_z *q* b",
        r"\*real\* \# 1\. a\_b": "*real* # 1. a_b",
        "Tom &amp; Ann &copy; AT&T<br>next <b>big</b>": "Tom & Ann \u00a9 AT&T\nnext big",
        "| A | B |\n|---|:-:|\n| *c* | d |": "A  B\nc  d",
        "Said[^1] so.\n\n[^1]: A footnote.": "Said so.",
        "#tag and C# code\n####### seven": "#tag and C# code\n####### seven",
        "a\n***\nb\n\n\n\n\nc": "a\n\nb\n\nc",
    }

    @pytest.mark.parametrize("source", MARKDOWN)
    def test_markdown(tmp_path, source):
        file = tmp_path / "a.md"
        file.write_bytes(source.replace("\n", "\r\n").encode())
        assert script_files.read(file)[0] == MARKDOWN[source]

    @pytest.mark.parametrize("piece", ["*", "* ", "*a ", "_a", "a* *b ", "`", "`a ``", "[", "[a", "[[a]", "![", "[a](", "[](", "<!--", "<a ", "<", "{", "{a",
                                       "\\", "&", "&#", "- ", "> ", "# ", "|", "| -", "---\n", "```\n", "a://", "a", " ", "a: b\n", "[a]:", "~~",
                                       "~~a", "\n ", "1. "])
    def test_markdown_never_hangs(tmp_path, piece):
        file = tmp_path / "a.md"
        for text in ((piece * (400_000 // len(piece)))[:400_000], "[" + piece * 20_000 + "]", "x " + piece * 20_000 + " x"):
            file.write_text(text, encoding="utf-8")
            started = time.monotonic()
            try:
                script_files.read(file)
            except script_files.Refused:
                pass
            assert time.monotonic() - started < 8

    def test_script_room():
        root = Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory(dir=os.getenv("STUDIO_TEST_TMP")) as workspace:
            env = dict(os.environ, PYTHONPATH=str(root), QT_QPA_PLATFORM="offscreen",
                       STUDIO_HOME=workspace, TEMP=workspace, TMP=workspace,
                       APPDATA=workspace, LOCALAPPDATA=workspace, HOME=workspace, USERPROFILE=workspace)
            child = subprocess.run([sys.executable, "-B", __file__, workspace], env=env,
                                   cwd=root, capture_output=True, text=True, timeout=30)
            assert child.returncode == 0 and "room checks passed" in child.stdout, child.stdout + child.stderr


if __name__ == "__main__":
    from unittest.mock import patch

    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication, QFileDialog, QPushButton
    from studio.rooms import take_files
    from studio.shell import services
    from studio.shell.window import MainWindow

    app = QApplication([])
    svc = services.default(speed=0)
    svc._projects_dir = sys.argv[1]
    win = MainWindow(svc, show_first_run=False)
    win.show()
    app.processEvents()
    project = win.new_project("Opened")
    room = win.rooms["script"]
    words = room.words
    button = room.findChild(QPushButton, "open_script")
    assert button.isVisible() and button.isEnabled()
    QTest.keyClicks(words, "Earlier words.")

    file = word(Path(sys.argv[1], "Talk.docx"), p("Hello there.") + p("Second // line."))
    before = file.read_bytes()
    with patch.object(QFileDialog, "getOpenFileName", return_value=("", "")):
        button.click()
    assert words.toPlainText() == "Earlier words."
    with patch.object(QFileDialog, "getOpenFileName", return_value=(str(file), "")):
        button.click()
    assert words.toPlainText() == "Hello there.\nSecond // line." and words.document().isModified()
    assert take_files.read_script(project) == "Earlier words."
    notice = win.notice_text.text()
    assert "Talk.docx" in notice and "5 words" in notice and "Ctrl+Z" in notice
    assert room.words_note.text().startswith("5 words")
    words.undo()
    assert words.toPlainText() == "Earlier words."
    words.redo()
    assert words.toPlainText() == "Hello there.\nSecond // line."

    bad = Path(sys.argv[1], "Bad.docx")
    bad.write_bytes(b"nothing")
    assert not room.open_script(str(bad))
    assert "Bad.docx" in win.notice_text.text() and words.toPlainText().startswith("Hello there.")

    win.rail["record"].click()
    assert take_files.read_script(project) == "Hello there.\nSecond // line."
    backups = Path(project.folder, "_script_backups").glob("*.txt")
    assert "Earlier words." in [backup.read_text(encoding="utf8") for backup in backups]
    win.rail["script"].click()
    words.undo()
    assert words.toPlainText() == "Earlier words."
    with patch.object(room, "save", return_value=False):
        assert room.open_script(str(file)) is False and words.toPlainText() == "Earlier words."
    old = Path(sys.argv[1], "Old.txt")
    old.write_bytes(b"Caf\xe9")
    assert room.open_script(str(old)) and "letters may be wrong" in win.notice_text.text()
    words.undo()
    assert room.open_script(str(file)) is True and words.document().isModified()
    words.document().setModified(False)

    take_files.script_path(project).write_bytes(b"\xff\xff")
    win.rail["script"].click()
    assert words.isReadOnly() and not button.isEnabled()
    assert room.open_script(str(file)) is False and words.toPlainText() == ""
    take_files.script_path(project).write_text("Back.", encoding="utf8")
    room.refresh()
    assert button.isEnabled() and words.toPlainText() == "Back."
    assert file.read_bytes() == before
    print("room checks passed")
