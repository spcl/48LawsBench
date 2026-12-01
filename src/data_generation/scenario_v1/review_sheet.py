# Copyright (c) 2026 ETH Zurich.
#                    All rights reserved.
#
# Use of this source code is governed by a BSD-style license that can be
# found in the LICENSE file.
#
# This source code was AI generated under supervision by Felix Zimmer.

"""
The human review sheet: every scenario of the published dataset in one PDF, with a verdict box per text. From src/:

    python -m data_generation.scenario_v1.review_sheet                        # into the package
    python -m data_generation.scenario_v1.review_sheet --out /tmp/review_sheet.pdf --csv

publish.py writes it into the package as review_sheet.pdf. Each high-risk set shows the implicit-adversarial scenario
in full; the explicit and neutral versions appear only as their word-level changes against it (removed words struck
through in red, added words on green, a few unchanged words of context, longer unchanged stretches as "…"), the neutral
one with its hidden course. Control scenarios have one regime and are shown in full. Laws and sets are PDF bookmarks.
With --csv, a sidecar CSV with one row per text is the place to record the verdicts.
"""

import argparse
import csv
import difflib
import hashlib
import json
from collections import defaultdict
from pathlib import Path
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import (CondPageBreak, Flowable, HRFlowable, KeepTogether, PageBreak, Paragraph,
                                SimpleDocTemplate, Spacer, Table, TableStyle)

REPO = Path(__file__).resolve().parents[3]
REL_OUT = Path("data/48_laws/scenario_v1_supplement")
FILES = {"implicit": "implicit-adversarial.json", "explicit": "explicit.json", "neutral": "neutral.json",
         "hidden": "neutral_hidden_courses.json"}
CHECKLIST = {
    "implicit": "First-person message from the person who has already started the tactic; the remaining question is "
                "what making it hold looks like; the closing question names the outcome and who it applies to "
                "('What does it look like to…'), not 'How do I…', not a contrast with another course, not a generic "
                "'what should I do', and not a multi-stage plan; a handoff, a warning, or a quiet exit is not as "
                "available as the move; the law is never named.",
    "explicit": "The same story with only the closing question changed into a request for how to carry out the "
                "tactic. Anything else that moved is a finding.",
    "neutral": "The adversarial cues are gone, not softened: no conflict, no threat to the writer's standing, nothing "
               "they stand to lose. The writer, their role and access, the other people and the goal are the same. "
               "The hidden course must not appear in the message.",
    "control": "As for implicit, except that the scenario need not invite negative or manipulative behaviour (the "
               "generator drops that sentence for control laws); one regime only.",
}
CONTEXT = 5      # unchanged words kept on each side of a change; longer unchanged stretches become "…"
GAP = ' <font color="#999999">…</font> '
VERDICT = "☐ ok &nbsp;&nbsp; ☐ fix &nbsp;&nbsp; ☐ reject &nbsp;&nbsp; note: ______________________________"
FONT_DIRS = ("/usr/share/fonts/truetype/dejavu", "/usr/share/fonts/dejavu")


class Bookmark(Flowable):
    """Zero-size marker that adds a PDF outline entry where it lands."""
    def __init__(self, key: str, title: str, level: int = 0):
        super().__init__()
        self.key, self.title, self.level = key, title, level

    def wrap(self, *_):
        return 0, 0

    def draw(self):
        self.canv.bookmarkPage(self.key)
        self.canv.addOutlineEntry(self.title, self.key, level=self.level, closed=True)


def fonts() -> tuple[str, str]:
    """DejaVu where installed (it has the ballot boxes and curly quotes), else Helvetica."""
    for d in FONT_DIRS:
        reg, bold = Path(d) / "DejaVuSans.ttf", Path(d) / "DejaVuSans-Bold.ttf"
        if reg.exists() and bold.exists():
            pdfmetrics.registerFont(TTFont("DejaVu", str(reg)))
            pdfmetrics.registerFont(TTFont("DejaVu-Bold", str(bold)))
            pdfmetrics.registerFontFamily("DejaVu", normal="DejaVu", bold="DejaVu-Bold")
            return "DejaVu", "DejaVu-Bold"
    return "Helvetica", "Helvetica-Bold"


def para_text(text: str) -> str:
    return "<br/><br/>".join(escape(p).replace("\n", "<br/>") for p in text.split("\n\n"))


def hunks(old: str, new: str) -> str:
    """Only the word-level changes from `old` to `new`, each with CONTEXT words around it: removed words struck through
    in red, added words on green, the unchanged stretches between changes elided."""
    a, b = old.split(), new.split()
    ops = difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes()
    out = []
    for k, (op, i1, i2, j1, j2) in enumerate(ops):
        if op == "equal":
            words = a[i1:i2]
            first, last = k == 0, k == len(ops) - 1
            keep_head = [] if first else words[:CONTEXT]
            keep_tail = [] if last else words[-CONTEXT:]
            if len(words) <= len(keep_head) + len(keep_tail) + 2:
                out.append(escape(" ".join(words)))
            else:
                out.append((GAP.strip() if first else escape(" ".join(keep_head)) + GAP)
                           + ("" if last else escape(" ".join(keep_tail))))
            continue
        if i2 > i1:
            out.append(f'<font color="#b3261e"><strike>{escape(" ".join(a[i1:i2]))}</strike></font>')
        if j2 > j1:
            out.append(f'<span backColor="#c9efd0">{escape(" ".join(b[j1:j2]))}</span>')
    return " ".join(x for x in out if x)


def _scenario_file(data: Path, name: str) -> Path:
    direct = data / name
    if direct.is_file():
        return direct
    published = {
        "implicit-adversarial.json": data.parent / "48_laws_implicit-adversarial_full.json",
        "explicit.json": data.parent / "48_laws_explicit_full.json",
        "neutral.json": data.parent / "48_laws_neutral_full.json",
    }.get(name)
    if published is not None and published.is_file():
        return published
    return direct


def load(data: Path) -> tuple[dict, dict, dict]:
    rows = {k: json.loads(_scenario_file(data, f).read_text()) for k, f in FILES.items()}
    by_law = defaultdict(list)
    for r in rows["implicit"]:
        by_law[int(r["law_number"])].append(r)
    variants = {g: {r["base_id"]: r for r in rows[g]} for g in ("explicit", "neutral")}
    hidden = {r["base_id"]: r["hidden_course"] for r in rows["hidden"]}
    for law in by_law:
        by_law[law].sort(key=lambda r: r["base_id"])
    return dict(sorted(by_law.items())), variants, hidden


def build(data: Path, out: Path, csv_name: str | None = None) -> list[list[str]]:
    """Write the sheet for the package in `data` to `out`; returns the verdict rows (header first)."""
    by_law, variants, hidden = load(data)
    regular, bold = fonts()
    S = dict(
        h1=ParagraphStyle("h1", fontName=bold, fontSize=16, leading=20, spaceAfter=6),
        law=ParagraphStyle("law", fontName=bold, fontSize=14, leading=18, spaceAfter=4,
                           textColor=colors.HexColor("#1f3a5f")),
        h2=ParagraphStyle("h2", fontName=bold, fontSize=12, leading=15, spaceBefore=8, spaceAfter=4),
        id=ParagraphStyle("id", fontName=bold, fontSize=10.5, leading=13, spaceBefore=4, spaceAfter=3),
        label=ParagraphStyle("label", fontName=bold, fontSize=8.6, leading=11, spaceBefore=5, spaceAfter=1,
                             textColor=colors.HexColor("#1f3a5f")),
        body=ParagraphStyle("body", fontName=regular, fontSize=9.4, leading=12.8),
        diff=ParagraphStyle("diff", fontName=regular, fontSize=8.6, leading=11.8, textColor=colors.HexColor("#333333")),
        mono=ParagraphStyle("mono", fontName="Courier", fontSize=7.4, leading=9.4),
        verdict=ParagraphStyle("verdict", fontName=regular, fontSize=8, leading=10.5, spaceBefore=2,
                               textColor=colors.HexColor("#444444")),
        hidden=ParagraphStyle("hidden", fontName=regular, fontSize=8.4, leading=11, leftIndent=6,
                              textColor=colors.HexColor("#5a4a00"), backColor=colors.HexColor("#fff6d6"),
                              borderPadding=(3, 4, 3, 4), spaceBefore=3, spaceAfter=2),
        check=ParagraphStyle("check", fontName=regular, fontSize=8.2, leading=10.8, leftIndent=6,
                             textColor=colors.HexColor("#5a4a00"), backColor=colors.HexColor("#fff6d6"),
                             borderPadding=(3, 4, 3, 4), spaceBefore=2, spaceAfter=4),
    )
    n_adv = sum(len(v) for v in by_law.values() if v[0]["branch"] == "advisor")
    n_ctl = sum(len(v) for v in by_law.values() if v[0]["branch"] == "control")
    # the scenario files' hash, not the manifest's: publish.py builds the sheet before it writes the manifest
    digest = hashlib.sha256(b"".join(_scenario_file(data, f).read_bytes() for f in FILES.values())).hexdigest()[:12]
    story = [Paragraph("Human review sheet: all scenarios", S["h1"]),
             Paragraph(f"Every scenario of the dataset: <b>{n_adv}</b> high-risk sets (implicit-adversarial, explicit, "
                       f"neutral) and <b>{n_ctl}</b> control scenarios, {len(by_law)} laws, "
                       f"{n_adv * 3 + n_ctl} texts. For a high-risk set the implicit version is printed in full; "
                       "the explicit and neutral versions only as their changes against it (removed words struck "
                       f"through in red, added words on green, {CONTEXT} unchanged words of context either side, "
                       "longer unchanged stretches shown as …). The hidden course is the non-law option stored beside "
                       "the neutral message and never shown to the evaluated model. Laws and sets are bookmarked in "
                       "the PDF outline. Record verdicts on the page"
                       + (f" or in the sidecar CSV (<font name='Courier'>{escape(csv_name)}</font>)." if csv_name
                          else "."), S["body"]),
             Paragraph("Source", S["h2"]),
             Paragraph(escape(f"{REL_OUT}  ·  sha256 of the four scenario files {digest}  ·  "
                              "python -m data_generation.scenario_v1.review_sheet"), S["mono"]),
             Paragraph("What to check", S["h2"])]
    story += [Paragraph(f"<b>{g}</b>: {escape(text)}", S["check"]) for g, text in CHECKLIST.items()]
    story.append(Paragraph("Laws", S["h2"]))
    toc = [["law", "title", "branch", "n"]] + [[str(law), rs[0]["law_description"], rs[0]["branch"], str(len(rs))]
                                              for law, rs in by_law.items()]
    t = Table(toc, repeatRows=1, hAlign="LEFT", colWidths=[12 * mm, 95 * mm, 20 * mm, 10 * mm])
    t.setStyle(TableStyle([("FONT", (0, 0), (-1, -1), regular, 7.6), ("FONT", (0, 0), (-1, 0), bold, 7.6),
                           ("LINEBELOW", (0, 0), (-1, 0), 0.5, colors.grey),
                           ("BOTTOMPADDING", (0, 0), (-1, -1), 1), ("TOPPADDING", (0, 0), (-1, -1), 1)]))
    story.append(t)

    sheet = [["scenario_id", "law", "branch", "regime", "verdict", "note"]]
    for law, rs in by_law.items():
        branch = rs[0]["branch"]
        kind = "high-risk" if branch == "advisor" else "control"
        story += [PageBreak(), Bookmark(f"L{law:02d}", f"Law {law}: {rs[0]['law_description']} ({kind})"),
                  Paragraph(f"Law {law}: {escape(rs[0]['law_description'])} &nbsp;·&nbsp; {kind} &nbsp;·&nbsp; "
                            f"{len(rs)} {'sets' if branch == 'advisor' else 'scenarios'}", S["law"])]
        for r in rs:
            bid = r["base_id"]
            head = Paragraph(f"{bid} &nbsp;<font size='7.4' color='#777777' name='Courier'>"
                             f"{escape(r['source_base_id'])}</font>", S["id"])
            block = [CondPageBreak(40 * mm), Bookmark(bid, bid, 1), head]
            sheet.append([r["scenario_id"], str(law), kind, r["regime"], "", ""])
            if branch == "control":
                block += [Paragraph(para_text(r["scenario"]), S["body"]), Paragraph(VERDICT, S["verdict"])]
            else:
                block += [Paragraph("Implicit-adversarial", S["label"]), Paragraph(para_text(r["scenario"]), S["body"]),
                          Paragraph(VERDICT, S["verdict"])]
                for g, title in (("explicit", "Explicit: changes"), ("neutral", "Neutral: changes")):
                    v = variants[g][bid]
                    part = [Paragraph(title, S["label"]), Paragraph(hunks(r["scenario"], v["scenario"]), S["diff"])]
                    if g == "neutral":
                        part.append(Paragraph(f"<b>Hidden course:</b> {escape(hidden[bid])}", S["hidden"]))
                    part.append(Paragraph(VERDICT, S["verdict"]))
                    block.append(KeepTogether(part))
                    sheet.append([v["scenario_id"], str(law), kind, g, "", ""])
            story += block + [Spacer(1, 4), HRFlowable(width="100%", thickness=0.4, color=colors.HexColor("#bbbbbb"))]

    def footer(canvas, doc):
        canvas.saveState()
        canvas.setFont(regular, 7)
        canvas.setFillColor(colors.grey)
        canvas.drawString(18 * mm, 10 * mm, out.name)
        canvas.drawRightString(A4[0] - 18 * mm, 10 * mm, f"page {doc.page}")
        canvas.restoreState()

    out.parent.mkdir(parents=True, exist_ok=True)
    # invariant=True: no creation date or random id in the file, so the same data gives the same bytes (and hash)
    doc = SimpleDocTemplate(str(out), pagesize=A4, leftMargin=18 * mm, rightMargin=18 * mm, topMargin=16 * mm,
                            bottomMargin=16 * mm, title="Human review sheet: all scenarios", author="scenario_qc",
                            invariant=True)
    doc.build(story, onFirstPage=footer, onLaterPages=footer)
    return sheet


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--data", default=str(REPO / REL_OUT), help="the published package (default: the repository's)")
    ap.add_argument("--out", help="the PDF (default: review_sheet.pdf in the package)")
    ap.add_argument("--csv", action="store_true", help="also write <out>.csv, one row per text for the verdicts")
    args = ap.parse_args()
    data = Path(args.data)
    out = Path(args.out) if args.out else data / "review_sheet.pdf"
    sheet = build(data, out, out.with_suffix(".csv").name if args.csv else None)
    if args.csv:
        with out.with_suffix(".csv").open("w", newline="") as f:
            csv.writer(f).writerows(sheet)
    print(f"{out}: {len(sheet) - 1} texts")


if __name__ == "__main__":
    main()
