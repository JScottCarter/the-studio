"""The part of the Music page that finds free music: a mood, a style, a length, words, and "Use this track".
SPDX-License-Identifier: GPL-3.0-or-later

The internet is asked only after a press: for the list, and for a piece that is played or used. The search itself runs here.
"""
import time

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QLineEdit

from studio.shell import widgets as w

from . import free_music as fm

PAGE = 8
OLD = 7 * 86400
MOST_WAIT = 40000                              # ms at quit. A stopped question ends sooner, also when the site has gone silent


class FreeMusicCard(w.Box):
    def __init__(self, page):
        super().__init__("card")
        from .music_page import combo, fill, named
        self.page, self.fill, self.shown, self.library, self.work, self.rows, self.wanted, self.asked, self.using, self.part = page, fill, PAGE, None, None, {}, None, None, {}, {}
        self.intro = w.label("Music by Kevin MacLeod (incompetech.com). You may use it in any video, also one that earns money, as long as "
                             "the maker is credited. The Studio writes the credit line for you.", size="small", tone="dim")
        self.sent = w.label("The Studio asks incompetech.com for its list, about 1 MB. Later it asks for each track you play or use. "
                            "Each request names the Studio's own project page. Nothing about you or your video is sent.", size="small", tone="dim")
        self.get_btn = w.button("Find free music", "primary", on=self.get_list, name="free_get")
        self.mood, self.style, self.length = combo("free_mood", "Mood of the music"), combo("free_style", "Style of the music"), combo("free_length", "Length of the music")
        self.words = named(QLineEdit(), "free_words", "Words to look for in the free music"); self.words.setPlaceholderText("Any words, such as piano or guitar"); self.words.setMaxLength(80)
        for box in (self.mood, self.style, self.length): box.installEventFilter(page.no_wheel); box.currentIndexChanged.connect(self._again)
        self.wait = QTimer(self); self.wait.setSingleShot(True); self.wait.setInterval(250); self.wait.timeout.connect(self._again)
        self.words.textChanged.connect(lambda _: self.wait.start())
        self.moving = QTimer(self); self.moving.setInterval(200); self.moving.timeout.connect(self._labels)          # how far a track is
        self.ideas = w.col(spacing=4)
        self.count, self.list = w.label("", size="small", tone="dim"), w.col(spacing=4)
        self.more = w.button("Show more", small=True, on=self._more, name="free_more")
        self.age, self.renew = w.label("", size="small", tone="dim"), w.button("Update the list", small=True, on=self.get_list, name="free_renew")
        self.search = w.col(w.flow(self.mood, self.style, self.length), self.words, self.count, self.list, self.more, w.row((self.age, 1), self.renew))
        self.message = w.label("", size="small", tone="warn"); self.message.hide()
        self.add(w.label("Find free music", h=2), self.intro, self.sent, self.ideas, self.get_btn, self.message, self.search)
        self.search.hide(); self.ideas.hide()

    def open(self):
        """The page shows a version. Only what is kept on this computer is read."""
        self.stop(); self.say("")
        if self.library is None: self._have(fm.saved())
        else: self._show()

    def _have(self, library):
        self.library = library
        there = library is not None
        self.get_btn.setVisible(not there); self.sent.setVisible(not there); self.search.setVisible(there)
        if not there: return
        self.fill(self.mood, [("Any mood", "")] + [(m, m) for m in library.moods], self.mood.currentData() or "")
        self.fill(self.style, [("Any style", "")] + [(s, s) for s in library.styles], self.style.currentData() or "")
        self.fill(self.length, fm.LENGTHS, self.length.currentData())
        for box in (self.mood, self.style, self.length):
            if box.currentIndex() < 0: box.blockSignals(True); box.setCurrentIndex(0); box.blockSignals(False)
        old = time.time() - library.fetched > OLD
        self.age.setText("%d tracks.%s" % (len(library.pieces), " This list is more than a week old." if old else ""))
        self._show()

    def say(self, text):
        self.message.setText(text); self.message.setVisible(bool(text))

    # ---------------------------------------------------------------- asking the site
    def _run(self, fn, done):
        """One question at a time, away from the window. A newer wish stops the older one."""
        work = w.Work(fn, self).wait_at_quit(MOST_WAIT); self.work = work

        def ended(result, problem):
            if self.work is not work: return
            self.work = None; done(result, problem)
        work.done.connect(ended); work.finished.connect(work.deleteLater); work.start()

    def stop(self):
        self.work, self.wanted, self.asked = None, None, None                    # what still runs finds that nobody wants it, and ends
        for b in (self.get_btn, self.renew): b.setEnabled(True)
        self.get_btn.setText("Find free music"); self._labels()

    def stop_all(self):
        """The Studio closes: a track that is still on its way to the folder is let go too."""
        self.using.clear(); self.stop()

    def get_list(self, then=None):
        self.say(""); self.stop(); wanted = self.asked = object()
        for b in (self.get_btn, self.renew): b.setEnabled(False)
        self.get_btn.setText("Asking for the list…")

        def done(library, problem):
            self.stop()
            if problem: self.say(problem); return
            self._have(library)
            if then: then()
        self._run(lambda: fm.fetch_list(lambda *_: None if self.asked is wanted else False), done)

    def _told(self, piece, still):
        """Called on the download's thread: keeps how far it is, and ends it when nobody wants it any more."""
        self.part.pop(piece.id, None)

        def told(done, total):
            if not still(): return False
            if total: self.part[piece.id] = min(99, int(100 * done / total))
        return told

    def play(self, piece):
        """Heard from the cache. Nothing goes in the person's folder."""
        if self.page.sound.key == ("free", piece.id): self.page.sound.stop(); return
        if self.wanted == piece.id: self.stop(); return
        self.say(""); self.page.sound.stop(); self.stop()
        wanted = self.asked = object(); self.wanted = piece.id

        def got(file, problem):
            self.stop()
            if problem: self.say(problem)
            elif self.isVisible(): self.page.sound.play(("free", piece.id), file)
        self._run(lambda: fm.fetch(piece, self._told(piece, lambda: self.asked is wanted)), got); self._labels()

    def use(self, piece):
        """In the person's folder, with its note. It goes on while other tracks are played, and when the page is left."""
        if piece.id in self.using: return
        self.say("")
        try: folder = self.page.free_folder()
        except (ValueError, OSError) as e:
            self.say(str(e) if isinstance(e, ValueError) else "The music folder could not be made. Choose another folder."); return
        token = self.using[piece.id] = object()

        def fetch(): return fm.use(piece, fm.fetch(piece, self._told(piece, lambda: self.using.get(piece.id) is token)), folder)

        def done(rel, problem):
            if self.using.get(piece.id) is not token: return
            del self.using[piece.id]
            if problem:
                self._labels(); self.say(problem if problem.endswith(".") else "The track could not be put in your music folder. Check that the disk is not full."); return
            self.page.free_used(piece, rel, folder); self._show()
        work = w.Work(fetch, self).wait_at_quit(MOST_WAIT)
        work.done.connect(done); work.finished.connect(work.deleteLater); work.start(); self._labels()

    # ---------------------------------------------------------------- the search
    def _again(self, *_): self.shown = PAGE; self._show()

    def _more(self): self.shown += PAGE * 2; self._show()

    def show_ideas(self, hints):
        """What the person's AI would look for: a press fills in the search."""
        lay = self.ideas.layout(); w.clear_layout(lay); self.ideas.setVisible(bool(hints))
        if hints: lay.addWidget(w.label("Your AI would look for:", size="small"))
        for h in hints:
            name = " and ".join(x for x in (h["mood"], h["words"]) if x)
            b = w.button(name, small=True, on=lambda h=h: self.look_for(h), name="free_idea"); b.setAccessibleName("Search the free music for " + name)
            lay.addWidget(w.row(b, (w.label(h["why"], size="small", tone="dim"), 1)))

    def look_for(self, hint):
        if self.library is None: self.get_list(lambda: self.look_for(hint)); return
        for box, value in ((self.mood, hint["mood"]), (self.style, ""), (self.length, None)):
            box.blockSignals(True); box.setCurrentIndex(max(0, box.findData(value) if value else 0)); box.blockSignals(False)
        self.words.setText(hint["words"]); self.wait.stop(); self._again()

    def _show(self):
        lay = self.list.layout(); w.clear_layout(lay); self.rows = {}
        if self.library is None: return
        found = fm.search(self.library, self.mood.currentData() or "", self.style.currentData() or "", self.length.currentData(), self.words.text(), self.page.info.length if self.page.info else 0)
        self.count.setText("%d track%s found." % (len(found), "" if len(found) == 1 else "s") + (" Those that suit the length of your video come first." if len(found) > 1 else "") if found else "Nothing was found. Try another mood or fewer words.")
        mine, rows = self.page.notes(), found[:self.shown]
        playing = self.library.get(self.page.sound.key[1]) if (self.page.sound.key or ("",))[0] == "free" else None
        if playing and playing not in rows: rows = [playing] + rows              # what sounds keeps its Stop button
        for p in rows:
            play = w.button("Play", small=True, on=lambda p=p: self.play(p), name="free_play"); play.setMinimumWidth(104)
            use = w.button("In your music" if (p.page, p.credit) in mine else "Use this track", small=True, on=lambda p=p: self.use(p), name="free_use")
            use.setEnabled((p.page, p.credit) not in mine); use.setAccessibleName(use.text() + ": " + p.title)
            about = "  ·  ".join(x for x in (", ".join(p.moods[:4]), p.style, p.instruments[:60]) if x)
            name = w.label(p.title); name.setToolTip(w.plain_tip(p.about) if p.about else "")
            lay.addWidget(w.row(play, (w.col(name, w.label(about, size="small", tone="dim"), spacing=0), 1), w.label(w.clock(p.seconds), size="small", tone="dim", wrap=False), use, margins=(0, 2, 0, 2)))
            self.rows[p.id] = (p, play, use)
        self.more.setVisible(len(found) > self.shown)
        self._labels()

    def _labels(self):
        """Which piece sounds, and which one is being fetched."""
        busy = self.wanted is not None or bool(self.using)
        if busy != self.moving.isActive(): self.moving.start() if busy else self.moving.stop()
        for id, (p, play, use) in self.rows.items():
            far = " %d%%" % self.part[id] if self.part.get(id) else "…"
            on, loading = self.page.sound.key == ("free", id), self.wanted == id
            play.setText("Stop" if on else "Loading" + far if loading else "Play"); play.setAccessibleName(("Stop " if on or loading else "Play ") + p.title)
            if (p.page, p.credit) not in self.page.notes(): use.setText("Fetching" + far if id in self.using else "Use this track")
