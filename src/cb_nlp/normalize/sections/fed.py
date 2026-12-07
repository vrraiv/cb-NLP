"""Section of every segment of a Federal Reserve FOMC minutes document.

    section_of(doc_text, segments_of_doc) -> list[str]            one value per segment, in order
    section_detail(doc_text, segments_of_doc) -> (sections, subs, diag)

Rule-based.  A state machine over paragraphs (``para_idx``); the state changes on the text at
the start of a paragraph, never on ``seg_type`` or the ``heading`` column (several markers are
typed ``attendance`` or ``text`` by the sentence builder).

Vocabulary: front_matter, staff_review, discussion, policy_discussion, decision, annex, other.

Fallbacks (all recorded in ``diag``):
  * no marker at all                     -> every segment stays ``front_matter`` (initial state)
  * no "Participants' Views" heading     -> under "Staff Economic Outlook", the first paragraph
                                            that opens with a participants cue starts
                                            ``discussion`` (diag fallback_discussion_cue); if no
                                            cue either, the text stays ``staff_review``
  * no policy run-in phrase              -> the whole participants' section stays ``discussion``
  * no "Committee Policy Action" heading -> "In their discussion of monetary policy for this
                                            meeting, members" starts ``decision`` (diag
                                            fallback_members_cue); failing that, the directive
                                            sentence does
  * no directive sentence or no statement marker -> a paragraph of the decision part that
                                            opens with a quotation mark starts ``annex`` (diag
                                            fallback_quoted_annex); with no quotation mark the
                                            text stays ``decision``
  * no "Voting for this action" line     -> the statement annex ends at the paragraph that closes
                                            the quotation, else at the next heading
  * unknown title-like heading           -> ``other`` (listed in diag["other_titles"])
  * prose after the attendance list with no heading -> ``other`` (diag unheaded_after_attendance)
  * ALL-CAPS titles, "(As amended ...)", numbered items, names: no change of section, so a
    reprinted authorization stays ``front_matter`` in January and ``other`` in a special topic
"""

from __future__ import annotations

import re

SECTIONS = (
    "front_matter",
    "staff_review",
    "discussion",
    "policy_discussion",
    "decision",
    "annex",
    "other",
)

_TERMINAL = ".!?…"
_CLOSERS = "\"'”’»)]"
_STOP = {"of", "the", "and", "for", "to", "in", "on", "at", "as", "a", "an", "from", "with", "or"}

# ---- whole-line markers (the paragraph is that line alone) --------------------------------
M_FRONT = re.compile(
    r"^(?:PRESENT:|Attendance|Secretary|Notation Votes?"
    r"|(?:Annual )?Organizational Matters"
    r"|Selection of Committee Officers?|Election of Committee Vice Chair(?:man)?"
    r"|(?:Proposed Changes to )?Rules Regarding Availability of Information"
    r"|Action to Adopt Changes to the Committee's Rules Regarding Availability of Information"
    r"|Revisions to Documents Governing Foreign Currency Operations)$"
)
M_MARKETS = re.compile(
    r"^(?:Developments in Financial Markets\b.*|Financial Developments and Open Market Operations"
    r"|Discussion of Financial Markets and Open Market Operations)$"
)
M_STAFF_ECON = re.compile(r"^Staff Review of the Economic Situation$")
M_STAFF_FIN = re.compile(r"^Staff Review of the Financial Situation$")
M_STAFF_OUTLOOK = re.compile(r"^Staff Economic Outlook$")
M_VIEWS = re.compile(
    r"^(?:Participants|Policymakers)['’] (?:Views?|Discussion) (?:on|of) Current\b.*$"
)
M_ACTION = re.compile(r"^Committee Policy Actions?$")
M_POLICY = re.compile(r"^Participants['’] Discussion of Policy Planning$")  # January 2015 only
M_SPECIAL = re.compile(r"^Special Topic: .+$")  # from October 2025
M_ORG_ANNUAL = re.compile(r"^(?:Annual Organizational Matters|Revisions to Documents Governing.*)$")

# ---- run-in markers (start of a paragraph) ------------------------------------------------
# "In their consideration of monetary policy at this meeting, participants ..." and variants.
R_POLICY = re.compile(
    r"^(?:In|During) their (?:discussion|consideration) of [^,.]{0,60}\bmonetary policy\b"
    r"|^In (?:discussing|considering|commenting on) [^,.]{0,60}\bmonetary policy\b"
    r"|^In discussing (?:the policy outlook|potential policy actions)\b"
    r"|^With regard to (?:the |the medium-term )?(?:outlook for )?monetary policy\b"
    # 2015-2016, before the wording settled
    r"|^In their discussion of communications regarding the path of the federal funds rate\b"
    r"|^Participants discussed whether their current assessments of economic conditions and the "
    r"medium-term outlook warranted\b"
    r"|^Against the backdrop of their views of the economic outlook, participants discussed\b"
    r"|^In light of participants' updates to their economic projections, they discussed their "
    r"current assessments of the appropriate trajectory of monetary policy\b"
)
R_DIRECTIVE = re.compile(
    r"\bCommittee (?:voted|completed the vote)(?: unanimously)? to (?:authorize and )?direct the Federal "
    r"Reserve Bank of New York\b"
)
R_STATEMENT = re.compile(
    r"^The vote (?:also )?encompassed approval of (?:the statement below|a statement for release)\b"
)
# Lists of people in the attendance block, as opposed to prose that follows it without a heading.
_ATTENDEE = re.compile(
    r"Division of|Office of|Board of Governors|Economists?\b|Vice Presidents?\b|Alternate Members"
    r"|System Open Market Account|Secretary|General Counsel|^Attended\b|^Elected\b"
)
R_VOTING = re.compile(r"^Voting (?:for|against) this action\b|^Absent and not voting\b")
R_ADJOURN = re.compile(r"^It was agreed that the next meeting of the Committee would be held\b")
R_CUE = re.compile(  # only used when the "Participants' Views" heading is missing
    r"^(?:In (?:their|the) discussion of|In discussing|In conjunction with this FOMC meeting"
    r"|In their (?:consideration|evaluation|assessment) of|With regard to|Regarding"
    r"|(?:Participants|Policymakers|Meeting participants)\b"
    r"|(?:All|Almost all|Most|Many|Several|Some|A few|A couple of|A number of) participants\b)"
)
R_MEMBERS = re.compile(  # only used when the "Committee Policy Action" heading is missing
    r"^In their discussions? of monetary policy for (?:the period ahead|this meeting), members\b"
    r"|^In support of the Committee's (?:dual-mandate )?goals\b[^.]{0,80}\bmembers agreed\b"
)
# The ALL-CAPS title of a document reprinted in the minutes ("PLANS FOR REDUCING THE SIZE OF THE
# FEDERAL RESERVE'S BALANCE SHEET").  Inside the organisational items it changes nothing.
_CAPS_TITLE = re.compile(r"^[A-Z][A-Z',\- ]{14,}$")
_ENUM = re.compile(r"^(?:\d+\.|[A-Z]\.|[ivx]+\.)\s")
_PERSON_POST = re.compile(
    r"^[A-Z][\w.'’-]*(?: [A-Z][\w.'’-]*){1,4},"
)  # "Beth Anne Wilson, Economist"
_DATE_LINE = re.compile(
    r"^(?:January|February|March|April|May|June|July|August|September|October|November|December) \d"
)


def _unterminated(t: str) -> bool:
    s = t.rstrip(_CLOSERS)
    return not s or s[-1] not in _TERMINAL


def _is_prose(p: dict) -> bool:
    """A paragraph of running text: what follows a real section title."""
    return (p["n"] >= 2 or len(p["text"].split()) >= 8) and not _unterminated(p["text"])


def _title_like(t: str, strict: bool = False) -> bool:
    """A mixed-case title on a line of its own that is not one of the known markers."""
    if len(t) > 120 or len(t.split()) > 16 or len(t.split()) < 2 or not _unterminated(t):
        return False
    if t[-1] in ":;," or ":" in t or t[0] in '("“' or not t[0].isupper():
        return False
    if _ENUM.match(t) or t.upper() == t or _PERSON_POST.match(t) or _DATE_LINE.match(t):
        return False  # numbered items; ALL-CAPS titles of reprinted documents keep the section
    words = [w for w in re.findall(r"[^\W\d_]+", t) if len(w) > 1 and w.lower() not in _STOP]
    if not words or sum(w[0].isupper() for w in words) / len(words) < 0.6:
        return False
    if strict:
        # Inside the organisational items a person or a bank on its own line ("William Wascher",
        # "Swiss National Bank") can be followed by prose: ask for a longer, phrase-like title.
        return len(t.split()) >= 4 and any(w.lower() in _STOP for w in t.split())
    return True


def _paragraphs(doc_text: str, segs) -> list[dict]:
    """Paragraphs in order, each with the positions of its segments in ``segs``."""
    paras: list[dict] = []
    for pos, (p, a, b) in enumerate(zip(segs["para_idx"], segs["char_start"], segs["char_end"])):
        if not paras or paras[-1]["para_idx"] != p:
            paras.append({"para_idx": p, "pos": [], "first": doc_text[a:b].strip(), "a": a})
        paras[-1]["pos"].append(pos)
        paras[-1]["b"] = b
    for q in paras:
        q["n"] = len(q["pos"])
        q["text"] = doc_text[q["a"] : q["b"]].strip()
    return paras


def section_detail(doc_text: str, segments_of_doc):
    """(sections, sub-labels, diagnostics); ``segments_of_doc`` is ordered by paragraph, sentence."""
    segs = segments_of_doc
    paras = _paragraphs(doc_text, segs)
    n = len(segs)
    sections, subs = ["front_matter"] * n, ["front_start"] * n
    diag = {
        k: 0
        for k in (
            "attendance",
            "organisational",
            "markets",
            "staff_econ",
            "staff_fin",
            "staff_outlook",
            "views",
            "policy_runin",
            "policy_heading",
            "action",
            "directive",
            "statement",
            "voting",
            "adjourn",
            "notation",
            "fallback_discussion_cue",
            "fallback_members_cue",
            "fallback_quoted_annex",
            "annex_closed_by_quote",
            "unheaded_after_attendance",
            "reprint",
        )
    }
    diag["other_titles"] = []
    has_views = any(q["n"] == 1 and M_VIEWS.match(q["text"]) for q in paras)
    has_action = any(q["n"] == 1 and M_ACTION.match(q["text"]) for q in paras)

    state, sub = "front_matter", "front_start"
    annex = None  # None | "directive" | "statement" | "reprint"
    for k, q in enumerate(paras):
        line = q["text"] if q["n"] == 1 else None
        first = q["first"].lstrip('"“')
        nxt = paras[k + 1] if k + 1 < len(paras) else None
        para_state = None  # a label for this paragraph only (marker lines)

        heading = True
        if line is None:
            heading = False
        elif M_FRONT.match(line):
            state = "front_matter"
            if line.startswith("Notation"):
                sub = "front_notation"
            elif line in ("PRESENT:", "Attendance"):
                sub = "front_attendance"
            elif line == "Secretary":
                sub = "front_closing"
            else:
                sub = "front_org_annual" if M_ORG_ANNUAL.match(line) else "front_org"
            key = {
                "front_notation": "notation",
                "front_attendance": "attendance",
                "front_org": "organisational",
                "front_org_annual": "organisational",
            }.get(sub)
            if key:
                diag[key] += 1
        elif M_MARKETS.match(line):
            state, sub = "staff_review", "staff_markets"
            diag["markets"] += 1
        elif M_STAFF_ECON.match(line):
            state, sub = "staff_review", "staff_econ"
            diag["staff_econ"] += 1
        elif M_STAFF_FIN.match(line):
            state, sub = "staff_review", "staff_fin"
            diag["staff_fin"] += 1
        elif M_STAFF_OUTLOOK.match(line):
            state, sub = "staff_review", "staff_outlook"
            diag["staff_outlook"] += 1
        elif M_VIEWS.match(line):
            state, sub = "discussion", "discussion"
            diag["views"] += 1
        elif M_ACTION.match(line):
            state, sub = "decision", "decision_members"
            diag["action"] += 1
        elif M_POLICY.match(line):
            state, sub = "policy_discussion", "policy_discussion"
            diag["policy_heading"] += 1
        elif M_SPECIAL.match(line) or (
            _title_like(line, strict=sub == "front_org_annual")
            and nxt is not None
            and _is_prose(nxt)
        ):
            state, sub = "other", "other"
            diag["other_titles"].append(line)
        else:
            heading = False
        if heading:
            annex = None
        elif (
            line is not None
            and state != "front_matter"
            and _CAPS_TITLE.match(line)
            and len(line.split()) >= 3
        ):
            # Another document reprinted outside the organisational items: annex until the
            # next heading or the directive sentence.
            diag["reprint"] += 1
            annex = "reprint"
            para_state = ("annex", "annex_reprint")
        else:
            # ---- run-in markers and the reprinted documents -------------------------------
            if R_STATEMENT.match(first):
                diag["statement"] += 1
                state, annex = "decision", "statement"
                para_state = ("decision", "decision_intro")
            elif R_VOTING.match(first):
                diag["voting"] += first.startswith("Voting for")
                state, sub, annex = "decision", "decision_vote", None
            elif R_ADJOURN.match(first):
                diag["adjourn"] += 1
                state, sub, annex = "front_matter", "front_closing", None
            elif (
                annex in (None, "reprint")
                and R_DIRECTIVE.search(q["text"])
                and q["text"].rstrip().endswith(":")
            ):
                diag["directive"] += 1
                state, annex = "decision", "directive"
                para_state = ("decision", "decision_intro")
            elif annex is not None:
                para_state = ("annex", "annex_" + annex)
                if annex != "reprint" and q["text"].rstrip().endswith(('"', "”")):  # noqa: SIM102
                    # The quotation closes.  A statement normally runs on to "Voting for";
                    # the directive ends here.
                    if annex == "directive" or not _voting_ahead(paras, k):
                        diag["annex_closed_by_quote"] += annex != "directive"
                        annex, sub = None, "decision_post"
            elif state == "decision" and q["first"][:1] in ('"', "“"):
                # A quotation opens in the decision part with no sentence announcing it (the
                # directive sentence or the statement marker is missing): still a reprint.
                diag["fallback_quoted_annex"] += 1
                annex = "quoted"
                para_state = ("annex", "annex_quoted")
                if q["text"].rstrip().endswith(('"', "”")) and not _voting_ahead(paras, k):
                    annex, sub = None, "decision_post"
            elif state == "discussion" and R_POLICY.match(first):
                diag["policy_runin"] += 1
                state, sub = "policy_discussion", "policy_discussion"
            elif not has_views and sub == "staff_outlook" and R_CUE.match(first):
                diag["fallback_discussion_cue"] += 1
                state, sub = "discussion", "discussion"
            elif (
                not has_action
                and state in ("discussion", "policy_discussion")
                and R_MEMBERS.match(first)
            ):
                diag["fallback_members_cue"] += 1
                state, sub = "decision", "decision_members"
            elif (
                sub in ("front_attendance", "front_start")
                and q["n"] >= 2
                and len(first.split()) >= 12
                and not _unterminated(q["text"])
                and not _ATTENDEE.search(q["text"])
            ):
                # Prose straight after the list of those present, with no heading of its own
                # (opening remarks by the Chair in June 2020).
                diag["unheaded_after_attendance"] += 1
                state, sub = "other", "other"
            elif state == "decision" and sub == "decision_vote":
                sub = "decision_post"  # dissent explanations, the Board's vote on rates

        sec, lab = para_state or (state, sub)
        for pos in q["pos"]:
            sections[pos], subs[pos] = sec, lab
    return sections, subs, diag


def _voting_ahead(paras: list[dict], k: int) -> bool:
    """Whether a "Voting for this action" line follows before the next section heading."""
    for q in paras[k + 1 : k + 12]:
        if R_VOTING.match(q["first"]):
            return True
        if q["n"] == 1 and (M_FRONT.match(q["text"]) or M_ACTION.match(q["text"])):
            return False
    return False


def section_of(doc_text: str, segments_of_doc) -> list[str]:
    """One section per segment, in the order of ``segments_of_doc``."""
    return section_detail(doc_text, segments_of_doc)[0]
