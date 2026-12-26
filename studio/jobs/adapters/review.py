"""review: review_run.py in two passes (CONTRACT_jobs.md 9.6). Changes nothing in the edit.
SPDX-License-Identifier: GPL-3.0-or-later

params: edit (the edit folder), tier ("text" | "pictures"), reviewers (a list, optional), token_budget,
        and optionally take and shape.

Pass 1 runs with its input closed. The engine puts the facts together, says what it would send, finds nobody
to answer its question and ends "REVIEW nothing sent" (exit 1). That is expected: its figures become the
question. After a yes, pass 2 is the same command with --yes. It picks up pass 1's round folder.
"""
import os
import re

from studio.core import atomic

from .. import protocol
from . import base
from ..studio_review import ROLES, UNFINISHED, left_open

MODELS_FILE = "models.json"
_EXPERT = re.compile(r"^REVIEW (\S+)\s+(ok|FAILED)\b")
_AGAIN = re.compile(r"^REVIEW (\S+) \(full frames\)\s+FAILED\b")
_FOUND = re.compile(r"^REVIEW (\d+) finding\(s\) from (\d+) reviewer\(s\): (\d+) the editor can fix, (\d+) need your yes, "
                    r"(\d+) for a person to look at, (\d+) that software cannot fix")
_OVER = re.compile(r"^REVIEW stopped, nothing was sent: this review would be about (\d+) tokens of reading, which is over the limit "
                   r"you set for one review \((\d+)\)")
GROUPS = (("auto", "editor_can_fix"), ("yes", "need_your_yes"), ("person", "for_a_person"), ("limit", "cannot_fix"),
          ("disagree", "reviewers_disagree"), ("settled", "set_aside"))


class Review(base.Adapter):
    kind = "review"

    def run(self):
        if (self.ai.get("provider") or "none") == "none" or not self.ai.get("relay_url"):
            self.failed("No AI is chosen, so there is no review. Pick an AI in Settings to use this.")
            return
        p = dict(self.params)
        for key in ("tier", "reviewers", "token_budget"):
            if key in self.ai:
                p[key] = self.ai[key]
        self.plan = ["facts", "review", "sort"]
        self.failed_ones, self.before, self.own = [], [], {}
        self.asked_now, self.live, self.tries = {}, [], {}                       # {expert: what it is doing}, and who has answered: from the STUDIO lines
        self.reasons = []                                        # why each reviewer that failed did
        self.figures, self.passno, self.experts, self.printed, self.notes_file, self.round_folder = {}, 1, [0, 0], None, None, None
        args = [self.abs(p.get("edit") or ""), "--provider", "openai_api", "--api-url", self.ai["relay_url"].rstrip("/") + "/v1",
                "--model", self.ai.get("model") or "default", "--tier", "text" if p.get("tier") == "text" else "pictures"]
        if p.get("reviewers"): args += ["--experts", ",".join(p["reviewers"])]
        if p.get("token_budget"): args += ["--token-budget", int(p["token_budget"])]
        if p.get("take"): args += ["--take", p["take"]]
        if p.get("shape") in (base.WIDE, base.TALL): args += ["--shape", p["shape"]]

        self.own = self.ai.get("expert_prompts") or {}
        if self.own:
            self.prompts_file = self.abs("jobs/%s/expert_prompts.json" % self.job.get("id", "job"))
            try: atomic.write_json(self.prompts_file, self.own, keep_bak=False)
            except OSError: return self.failed("Your own prompts for the experts could not be put ready, so nothing was sent. Check that the disk is not full, then try again.")

        self.preflight_exit = ""
        code = self.io.engine(self.py("review_run.py", *args), self.line)
        if code == 0 and self.before and "tokens" not in self.figures:      # every answer was here already: the app closed before they were put in order
            self.passno, self.lines = 2, []
            code = self.io.engine(self.py("review_run.py", *args, "--merge-only"), self.line)
            if code == 0 and self.notes_file:
                self.mark_open(os.path.dirname(self.abs(self.notes_file)))
                return self.done(self.result())
        if code != 1 or self.preflight_exit != "REVIEW nothing sent" or self.crashed():
            self.artifact("log", self.engine_log())
            return self.failed(self.why(code))
        if "tokens" not in self.figures:
            self.artifact("log", self.engine_log())
            return self.failed("The review could not say how much it would send, so nothing was sent.")
        if self.io.ask(self.question()) != "yes":
            self.note("info", "Nothing was sent.")
            return self.done({"sent": False})

        self.passno, self.lines, self.answered, self.reasons = 2, [], [], []
        try: code = self.io.engine(self.py("review_run.py", *args, "--yes"), self.line)
        except base.Cancelled:
            self.keep_answers(args); raise
        if code != 0 or not self.notes_file:
            self.artifact("log", self.engine_log())
            return self.failed(self.why(code))
        self.keep_models()
        if self.before:                                          # it went on after a stop: is it whole now?
            left = self.mark_open(os.path.dirname(self.abs(self.notes_file)), but=self.tries)
            if left.get("closer"): self.note("warn", "The closer look that the %s asked for was not made, because the review was stopped before." % " and the ".join(map(base.reviewer_words, left["closer"])))
        self.done(self.result())

    def mark_open(self, folder, everyone=(), but=()):
        """Write down what the round still lacks, or take the note away. `but`: asked in this run, so the review itself says what became of them."""
        path = os.path.join(folder, UNFINISHED)
        old = base.read_json(path)
        old = old.get("missing") if isinstance(old, dict) and isinstance(old.get("missing"), list) else []
        left = left_open(folder, [r for r in (*everyone, *map(str, old)) if r not in but], self.failed_ones)
        if left: atomic.write_json(path, left, keep_bak=False)
        elif os.path.exists(path): os.remove(path)
        return left

    def keep_answers(self, args):
        """Stopped: the answers that came were sent and counted, so they become a review that says who is missing. The next review
        of the same video asks only those (`finished` in studio_review.py). Nothing is sent here."""
        if not self.live and not self.before or getattr(self.io, "gone", False): return
        try:
            folder = self.round_dir()
            for r in ROLES:                                      # half a file, cut off by the stop, is no answer
                path = os.path.join(folder, "findings_%s.json" % r)
                if os.path.isfile(path) and not isinstance(base.read_json(path), dict): os.remove(path)
            left = self.mark_open(folder, self.ai.get("asks") or self.ai.get("reviewer_models") or [*self.tries, *self.before])      # before the sorting: a round without the note counts as whole
            code = self.io.engine(self.py("review_run.py", *args, "--merge-only"), self.line, limit=15, after_stop=True)
            if code != 0 or not self.notes_file: raise OSError("not sorted")
            self.keep_models()
            self.io.emit(protocol.result(dict(self.result(), unfinished=left.get("missing", []))))
        except Exception:                                        # a stop is a stop: the answers themselves stay in the folder
            self.note("warn", "The answers that came could not be put in order now. They are kept, and the next review goes on from them.")

    def round_dir(self):
        """The newest round's folder: the one that was being answered."""
        parent = os.path.join(self.abs(self.params["edit"]), "review")
        try: rounds = [int(n[6:]) for n in os.listdir(parent) if n.startswith("round_") and n[6:].isdigit()]
        except OSError: rounds = []
        return os.path.join(parent, "round_%d" % max(rounds)) if rounds else None

    def studio(self, words):
        """The app's own lines, one before and one after each request (`asked` in studio_review.py)."""
        what, who, rest = words[0], words[1], words[2:]
        name = base.reviewer_words(who)
        if what == "asked":
            self.step("review", "Your AI is reviewing")
            again, frames = rest[-1] != "1", rest[0] == "frames"
            if again: self.note("info", "The %s is asked once more: its answer was not in the form the Studio needs. That answer is kept in the review's folder." % name)
            elif frames: self.note("info", "The %s asked for a closer look, so it is asked again with %s full-size frame%s." % (name, rest[1], "" if rest[1] == "1" else "s"))
            self.tries[who] = self.tries.get(who, 0) + (not frames)
            self.asked_now[who] = "%s (%s)" % (name, "once more" if again else "a closer look") if again or frames else name
        else:
            closer = "a closer look" in self.asked_now.pop(who, "") or rest[-1] == "frames"
            if what == "answered" and closer:
                self.note("info", "The %s has seen the full-size frames, after %s s. It kept %s of the points it was unsure of." % (name, rest[0], rest[1] if rest[1] != "0" else "none"))
            elif what == "answered":
                n = int(rest[1])
                self.note("info", "The %s answered after %s s: %s." % (name, rest[0], "%d finding%s" % (n, "" if n == 1 else "s") if n else "found nothing to report"))
                if who not in self.live: self.live.append(who)
                if who not in self.answered: self.answered.append(who)
            elif not closer and (what == "failed" or self.tries.get(who, 0) > 1):          # the engine's own line comes only at the end
                self.no_answer(who, "FAILED: %s  %ss, ? tokens in" % (" ".join(rest[1:]) if what == "failed" else "the reply was not the JSON asked for", rest[0]))
        working = ", ".join(self.asked_now.values())
        self.sub("%d of %d answered%s" % (len(self.live), max(self.experts[1], len(self.live)), ". Working now: " + working if working else ""), len(self.live), max(self.experts[1], len(self.live)))

    def no_answer(self, who, text):
        if who in self.failed_ones: return
        self.failed_ones.append(who)
        self.reasons.append(base.no_answer_reason(text))
        self.note("warn", base.no_answer(who, text, self.ai.get("reviewer_models"), self.own))

    def keep_models(self):
        """`models.json` in the round's folder: which model each reviewer answered with, so results can be compared.
        A reviewer that answered in an earlier try of this round keeps the model it had then."""
        names = self.ai.get("reviewer_models") or {}
        now = {r: names[r] for r in self.answered if r in names}
        if not now: return
        path = os.path.join(os.path.dirname(self.abs(self.notes_file)), MODELS_FILE)
        old = base.read_json(path)
        try: atomic.write_json(path, dict(old if isinstance(old, dict) else {}, **now), keep_bak=False)
        except OSError: self.note("warn", "the list of models used could not be saved")

    def question(self):
        f = self.figures
        what = ["the captions", "the check's measurements, with the video's file name",
                "the places where you said something else than your script, with the script's words"]
        if os.path.isfile(os.path.join(self.project, "house_rules.md")) or os.path.isfile(self.abs(self.params["edit"] + "/house_rules.md")): what.append("your house_rules.md")
        if f.get("pictures"): what.append("%d small still pictures of the video and of your recording for each picture reviewer" % f["pictures"])
        if f.get("full"): what.append("up to %d full-size frames for each of the %d picture reviewer(s), where the small pictures are not enough" % f["full"])
        asked = self.ai.get("reviewer_models") or self.ai.get("reviewers") or self.own
        mine = [base.reviewer_words(r) for r in self.own if r in asked and r not in self.before]
        if mine: what.append("your own prompt for: " + ", ".join(mine))
        ai, left = self.ai, {r: a for r, a in (self.ai.get("asks") or {}).items() if r not in self.before}
        if self.before and left:                     # a review that goes on: only the AIs that still get something are named
            ai = dict(ai, name=" and ".join(dict.fromkeys(a["name"] for a in left.values())), cost_basis=" ".join(dict.fromkeys(a["cost_basis"] for a in left.values())),
                      reviewer_models={r: m for r, m in (ai.get("reviewer_models") or {}).items() if r in left})
        question = base.send_question(ai, what, f["tokens"])
        if self.params.get("shape") in (base.WIDE, base.TALL):
            from studio.project.versions import label
            shape = "wide" if self.params["shape"] == base.WIDE else "tall"
            question["title"] = f"Send review material for {label(self.params['edit'])} ({shape}) to your AI?"
        return question

    # ---- the engine's lines
    def line(self, text, stream):
        self.keep(text)
        if not text.strip(): return
        if stream == "err":
            # sys.exit writes to stderr. The host drains stdout independently,
            # so the estimate and console prompt can arrive after that exit.
            if self.passno == 1:
                self.preflight_exit = text.strip()
            return
        if text.startswith("STUDIO ") and self.passno == 2: return self.studio(text.split()[1:])
        if text.startswith("PACKET "): return self.packet(text[7:])
        if text.startswith("REVIEW "): return self.review(text, text[7:])
        # the check's own lines (QA ...) when the engine checks the video first: in the log, and in the facts it sends

    def packet(self, rest):
        if self.passno != 1: return
        if "checking the video first" in rest:
            self.step("facts", "Checking the video first"); return
        if rest.startswith(("for the ", "all six reviewers together", "wrote ")):
            if not self.figures.get("together"):
                self.figures["together"] = True
                self.current = None                              # the same step, said again with new words
                self.step("facts", "Putting the facts together")
            if rest.startswith("wrote "): self.round_folder = rest[6:].strip()

    def review(self, text, rest):
        if rest.startswith("NOTE: "):
            if self.passno == 1: self.note("warn", rest[6:])
            return
        if rest.startswith("already answered, not sent again: "):
            self.before = rest.partition(": ")[2].split(", ")
            self.note("info", re.sub(r"\bqa\b", base.reviewer_words("qa"), rest), once=True); return
        if rest.startswith("will send to "):
            f = self.figures
            m = re.search(r": (\d+) reviewer\(s\)", rest)
            if m: f["reviewers"] = int(m.group(1)); self.experts = [0, int(m.group(1))]
            m = re.search(r"about (\d+) tokens", rest)
            if m: f["tokens"] = int(m.group(1))
            m = re.search(r"(\d+) pictures each for the picture reviewers", rest)
            f["pictures"] = int(m.group(1)) if m else 0
            return
        if rest.startswith("also: "):
            m = re.search(r"at most (\d+) frames for each of the (\d+) picture reviewer", rest)
            if m: self.figures["full"] = (int(m.group(1)), int(m.group(2)))
            return
        if rest.startswith(("what leaves this PC", "where it goes after that", "nothing sent", "stopped, nothing was sent", "ASK")): return
        if self.passno != 2: return
        m = _EXPERT.match(text)
        if m:
            self.step("review", "Your AI is reviewing")
            if not self.live:
                self.experts[0] += 1
                self.sub(base.reviewer_words(m.group(1)), self.experts[0], max(self.experts[1], self.experts[0]))
            if m.group(2) == "ok" and m.group(1) not in self.answered: self.answered.append(m.group(1))
            if m.group(2) == "FAILED":
                self.no_answer(m.group(1), text)
            return
        m = _AGAIN.match(text)
        if m:
            why = base.no_answer_reason(text)
            self.note("warn", "the %s did not get its second look at full-size frames%s" % (base.reviewer_words(m.group(1)), ": " + why if why else "")); return
        if re.match(r"^\S+\s+(\d+ full-size frame\(s\) sent|asked for \d+ full-size frame)", rest) or rest.startswith("left out "):
            self.note("info", re.sub(r"^qa\b", base.reviewer_words("qa"), re.sub(r"\s+", " ", rest))); return
        m = _FOUND.match(text)
        if m:
            self.printed = [int(x) for x in m.groups()]
            self.step("sort", "Sorting what they found"); return
        if rest.startswith("wrote "):
            self.notes_file = rest[6:].strip()
            self.artifact("review_notes", self.notes_file)

    # ---- the end
    def result(self):
        folder = base.slashes(self.notes_file).rsplit("/", 1)[0]
        out = {"sent": True, "round": self.rel(folder)}
        data = base.read_json(os.path.join(folder, "findings.json"))
        if isinstance(data, dict) and isinstance(data.get("findings"), list):
            found = data["findings"]
            out["findings"] = len(found)
            for group, name in GROUPS:
                n = sum(1 for f in found if isinstance(f, dict) and f.get("group") == group)
                if n or group in ("auto", "yes", "person", "limit"): out[name] = n
            if data.get("no_answer"): out["no_answer"] = list(data["no_answer"])
        elif self.printed:
            out["findings"], _, out["editor_can_fix"], out["need_your_yes"], out["for_a_person"], out["cannot_fix"] = self.printed
        return out

    def why(self, code):
        for text in reversed(self.lines):
            t = text.strip()
            m = _OVER.match(t)
            if m:
                return ("This review would be about %s tokens of reading, which is over the limit of %s for one review. "
                        "Pick fewer reviewers, or text only, and try again. Nothing was sent." % m.groups())
            if t.startswith("REVIEW no reviewer gave a usable answer"):
                same = self.reasons[0] if len(set(self.reasons)) == 1 else ""       # such as a plan that is used up
                mine = [base.reviewer_words(r) for r in self.own if r in self.failed_ones]
                return ("No reviewer gave a usable answer, so there is no review. Nothing in the edit was changed."
                        + (" Your own prompt was used for: %s. You can go back to the original in Settings." % ", ".join(mine) if mine else "")
                        + (" The reason: " + same if same else ""))
        said = self.last_sentence("REVIEW")
        if self.passno == 1 and (said.startswith("REVIEW send it?") or said == "REVIEW nothing sent"):
            return "Studio could not confirm the review was ready. Nothing was sent. Try again."
        if said and code != 0 and not self.crashed() and said != "REVIEW nothing sent": return base.sentence(said)
        return self.fault("reviewing the video")
