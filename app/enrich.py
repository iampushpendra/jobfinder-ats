"""Job descriptions, pay ranges and visa sponsorship, from what the boards publish.

sanitize() keeps a small HTML allowlist (stdlib html.parser, no dependencies):
p, br, ul, ol, li, strong, b, em, i, h2-h4, and a with an http(s) href
(rel="nofollow noopener"). Everything else is unwrapped to its text, or dropped
with its content (script, style, iframe...). Output is capped at MAX_DESC chars
on a top-level block boundary.

salary_from_text() reads US pay ranges ("$120,000 - $160,000", "$120K–$150K",
"$60/hr"); salary_from_* read the boards' structured fields. sponsorship() says
whether a description offers visa sponsorship ("yes"), rules it out ("no"), or
says nothing (None).
"""
import html
import re
from html.parser import HTMLParser
from urllib.parse import urlsplit

MAX_DESC = 20000
ALLOWED = {"p", "br", "ul", "ol", "li", "strong", "b", "em", "i", "h2", "h3", "h4", "a"}
RENAME = {"h1": "h3", "h2": "h3", "h3": "h4", "h4": "h4", "h5": "h4", "h6": "h4"}  # page has its own h1/h2
DROP_WITH_CONTENT = {"script", "style", "iframe", "object", "embed", "noscript", "template", "svg", "math",
                     "head", "title", "form", "button", "select", "textarea", "video", "audio", "canvas"}
BLOCKS = {"div", "section", "article", "header", "footer", "main", "aside", "blockquote", "pre", "table",
          "tr", "thead", "tbody", "dl", "dt", "dd", "figure", "figcaption", "address", "hr", "center"}
CONTAINERS = {"p", "li", "h3", "h4"}          # where text may sit
VOID = {"br"}


class _Sanitizer(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.out = []          # output pieces
        self.stack = []        # open allowed tags (output names)
        self.implicit = False  # an implicit <p> is open (text outside any container)
        self.skip = 0          # depth inside a DROP_WITH_CONTENT element
        self.boundaries = [(0, "")]  # (output length, closing tags) where a cut leaves valid HTML

    # helpers
    def _emit(self, s):
        self.out.append(s)

    def _mark(self):
        if not self.stack:
            self.boundaries.append((len(self.out), ""))
        elif len(self.stack) == 1 and self.stack[0] in ("ul", "ol"):  # between items of a top-level list
            self.boundaries.append((len(self.out), f"</{self.stack[0]}>"))

    def _close_implicit(self):
        if self.implicit:
            self._close_to("p")
            self.implicit = False

    def _close_to(self, tag):
        if tag not in self.stack:
            return
        while self.stack:
            t = self.stack.pop()
            self._emit(f"</{t}>")
            if t == tag:
                break
        self._mark()

    def _in_container(self):
        return any(t in CONTAINERS for t in self.stack)

    def handle_starttag(self, tag, attrs):
        tag = tag.lower()
        if self.skip:
            if tag in DROP_WITH_CONTENT:
                self.skip += 1
            return
        if tag in DROP_WITH_CONTENT:
            self.skip = 1
            return
        if tag in BLOCKS:
            self._close_implicit()
            if "p" in self.stack and "li" not in self.stack:
                self._close_to("p")
            return
        if tag == "td" or tag == "th":
            self.handle_data(" ")
            return
        tag = RENAME.get(tag, tag)
        if tag not in ALLOWED:
            return
        if tag == "br":
            if self._in_container():
                self._emit("<br>")
            return
        if tag == "a":
            href = _safe_href(dict(attrs).get("href"))
            if not href or "a" in self.stack:
                return
            if not self._in_container():
                self._open_implicit()
            self.stack.append("a")
            self._emit(f'<a href="{html.escape(href, quote=True)}" rel="nofollow noopener">')
            return
        if tag in ("strong", "b", "em", "i"):
            if not self._in_container():
                self._open_implicit()
            self.stack.append(tag)
            self._emit(f"<{tag}>")
            return
        # block-level allowed tags: p, ul, ol, li, h3, h4
        if tag in ("p", "h3", "h4"):
            self._close_implicit()
            for t in ("p", "h3", "h4"):
                self._close_to(t)
            # a heading or paragraph inside a list item stays inside it
            self._close_inline()
            self.stack.append(tag)
            self._emit(f"<{tag}>")
        elif tag in ("ul", "ol"):
            self._close_implicit()
            self._close_inline()
            if "p" in self.stack:
                self._close_to("p")
            if self.stack and self.stack[-1] in ("ul", "ol"):  # a list directly in a list: wrap it in an item
                self.stack.append("li")
                self._emit("<li>")
            self.stack.append(tag)
            self._emit(f"<{tag}>")
        elif tag == "li":
            self._close_implicit()
            if "li" in self.stack and self.stack[-1] != "ul" and self.stack[-1] != "ol":
                # close the previous item (and anything open inside it)
                while self.stack and self.stack[-1] not in ("ul", "ol"):
                    self._emit(f"</{self.stack.pop()}>")
            if not self.stack or self.stack[-1] not in ("ul", "ol"):
                self.stack.append("ul")
                self._emit("<ul>")
            self.stack.append("li")
            self._emit("<li>")

    def _close_inline(self):
        while self.stack and self.stack[-1] in ("a", "strong", "b", "em", "i"):
            self._emit(f"</{self.stack.pop()}>")

    def _open_implicit(self):
        if self.stack and self.stack[-1] in ("ul", "ol"):
            self.stack.append("li")
            self._emit("<li>")
            return
        self.stack.append("p")
        self._emit("<p>")
        self.implicit = True

    def handle_endtag(self, tag):
        tag = tag.lower()
        if self.skip:
            if tag in DROP_WITH_CONTENT:
                self.skip -= 1
            return
        if tag in BLOCKS:
            self._close_implicit()
            return
        tag = RENAME.get(tag, tag)
        if tag not in ALLOWED or tag == "br" or tag not in self.stack:
            return
        if tag == "p" and self.implicit and self.stack[-1:] == ["p"]:
            self.implicit = False
        self._close_to(tag)

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag.lower() not in VOID:
            self.handle_endtag(tag)

    def handle_data(self, data):
        if self.skip:
            return
        text = data.replace("\xa0", " ")
        if not text.strip():
            if self.stack and self._in_container():
                self._emit(" ")
            return
        if not self._in_container():
            self._open_implicit()
        self._emit(html.escape(re.sub(r"\s+", " ", text), quote=False))

    def result(self):
        self._close_implicit()
        while self.stack:
            self._emit(f"</{self.stack.pop()}>")
        self._mark()
        return self.out, self.boundaries


def _safe_href(href):
    """An http(s) URL, or None. Whitespace and control characters can't hide another scheme."""
    if not href:
        return None
    clean = re.sub(r"[\x00-\x20\x7f]+", "", href)
    try:
        parts = urlsplit(clean)
    except ValueError:
        return None
    if parts.scheme.lower() not in ("http", "https") or not parts.netloc:
        return None
    return clean


_EMPTY = re.compile(r"<(p|li|h3|h4|strong|b|em|i)>(?:\s|<br>)*</\1>")
_BR_RUN = re.compile(r"(?:<br>\s*){2,}")
_EDGE_BR = re.compile(r"(<(?:p|li|h3|h4)>)\s*(?:<br>\s*)+|(?:\s*<br>)+\s*(</(?:p|li|h3|h4)>)")


def sanitize(raw, unescape=False, limit=MAX_DESC):
    """Allowlisted HTML from a board's description. unescape: the HTML arrives entity-escaped (Greenhouse)."""
    if not raw:
        return ""
    text = html.unescape(raw) if unescape else raw
    parser = _Sanitizer()
    try:
        parser.feed(text)
        parser.close()
    except Exception:  # html.parser is lenient; never let one posting break a sync
        return ""
    out, bounds = parser.result()
    # Cut on a top-level block boundary (or between the items of a top-level list).
    cut = 0
    sizes = [len(x) for x in out]
    prefix = [0]
    for n in sizes:
        prefix.append(prefix[-1] + n)
    if prefix[-1] > limit:
        tail = ""
        for b, close in bounds:
            if prefix[b] + len(close) <= limit:
                cut, tail = b, close
        out = out[:cut] + [tail]
    s = "".join(out)
    s = _BR_RUN.sub("<br>", s)
    s = _EDGE_BR.sub(lambda m: m.group(1) or m.group(2), s)
    for _ in range(3):
        s = _EMPTY.sub("", s)
    s = re.sub(r"<(ul|ol)>\s*</\1>", "", s)
    s = re.sub(r"[ \t]+", " ", s)
    s = re.sub(r"\s*(</?(?:p|ul|ol|li|h3|h4)>)\s*", r"\1", s)
    return s.strip()


def to_text(fragment):
    """Plain text of sanitized HTML (blocks separated by newlines)."""
    s = re.sub(r"</(p|li|h3|h4|ul|ol)>|<br>", "\n", fragment or "")
    s = re.sub(r"<[^>]+>", " ", s)
    s = html.unescape(s)
    return "\n".join(" ".join(line.split()) for line in s.splitlines() if line.strip())


def snippet(fragment, limit=155):
    """The first ~limit characters of the description, cut on a word: a meta description."""
    text = " ".join(to_text(fragment).split())
    if len(text) <= limit:
        return text
    cut = text[:limit + 1].rsplit(" ", 1)[0].rstrip(",;:-–—")
    return cut + "…"


# ── Pay ─────────────────────────────────────────────────────────────

YEAR, HOUR = "YEAR", "HOUR"
MIN_YEAR, MAX_YEAR = 15000, 1500000
MIN_HOUR, MAX_HOUR = 7, 500
HOURS_PER_YEAR = 2080

_NUM = r"(\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?)\s*([kKmM](?![a-z]))?"
_MONEY = r"(?:US\s?)?\$\s?" + _NUM
_RANGE_RX = re.compile(_MONEY + r"\s*(?:USD\s*)?(?:-|–|—|to|and|through|−)\s*(?:US\s?)?\$?\s?" + _NUM, re.I)
_SINGLE_RX = re.compile(_MONEY, re.I)
_HOUR_HINT = re.compile(r"^\s*(?:USD\s*)?(?:/|per|an|a)\s*(?:hour|hr)\b|^\s*(?:USD\s*)?hourly", re.I)
_YEAR_HINT = re.compile(r"^\s*(?:USD\s*)?(?:/|per|a|an)\s*(?:year|yr|annum)\b|^\s*(?:USD\s*)?(?:annually|annual|yearly)", re.I)
_OTHER_PERIOD = re.compile(r"^\s*(?:USD\s*)?(?:/|per|a)\s*(?:month|mo|week|wk|day)\b|^\s*(?:USD\s*)?(?:monthly|weekly|daily)", re.I)
_BEFORE_HOUR = re.compile(r"(hourly|per hour|hour(?:ly)? (?:rate|pay|wage|range))[^$.]{0,40}$", re.I)
_BEFORE_YEAR = re.compile(r"(salary|annual|base pay|base compensation|pay range|compensation range|"
                          r"base salary|on[- ]target earnings|ote)[^$.]{0,80}$", re.I)
_FOREIGN_PAY = re.compile(r"(canad|\bCA\$|\bC\$|\buk\b|united kingdom|europe|\bmexic|\bontario|\bquebec|"
                          r"british columbia|\bindia\b)[^$]{0,40}$", re.I)
_BAD_CONTEXT = re.compile(r"(bonus|sign[- ]?on|guarantee|signing|relocation|stipend|reimburse|allowance|tuition|"
                          r"raised|funding|valuation|revenue|series [a-f]|invest|401\(?k\)?|equity|rsu|stock|"
                          r"grant|budget|assets|customers|arr\b|gmv|million|billion|per month|monthly|"
                          r"wellness|learning|fee|deposit|discount|credit|referral|award|prize|donat|"
                          r"match|loan|cost|spend|sales of|in sales|quota|deal)", re.I)
_AFTER_BAD = re.compile(r"^\s*(?:CAD|C\$|CA\$|EUR|GBP|AUD|NZD|SGD|INR|JPY|CHF|MXN|BRL|ILS|HKD)\b|"
                        r"^\s*(?:USD\s*)?(?:in|of)?\s*(?:equity|rsus?|stock|bonus|annual bonus|sign|"
                        r"relocation|million|billion|per month|a month|/\s*mo|/\s*month|in funding|in revenue|"
                        r"arr|of funding)", re.I)


def _this_sentence(before):
    """The part of the text before an amount that is in the amount's own sentence."""
    return re.split(r"[.!?;]\s|\n", before)[-1]


def _value(num, suffix):
    v = float(num.replace(",", ""))
    if suffix:
        v *= 1000 if suffix.lower() == "k" else 1_000_000
    return v


def _unit(text, start, end, lo, hi):
    after, before = text[end:end + 30], text[max(0, start - 120):start]
    if _OTHER_PERIOD.search(after):
        return None
    if _HOUR_HINT.search(after) or _BEFORE_HOUR.search(before):
        return HOUR
    if _YEAR_HINT.search(after) or _BEFORE_YEAR.search(before):
        return YEAR if hi >= 1000 else HOUR if hi <= MAX_HOUR else YEAR
    if hi >= MIN_YEAR:
        return YEAR
    if hi <= MAX_HOUR and lo >= MIN_HOUR:
        return HOUR
    return None


def _plausible(lo, hi, unit):
    if unit == YEAR:
        return MIN_YEAR <= lo <= hi <= MAX_YEAR and hi <= lo * 4
    if unit == HOUR:
        return MIN_HOUR <= lo <= hi <= MAX_HOUR and hi <= lo * 4
    return False


def salary_from_text(text):
    """(min, max, unit) for US pay stated in a description, or None.

    Several ranges (pay zones, levels) are merged into one span; annual ranges win over
    hourly ones. Bonus, equity, funding and relocation amounts are ignored.
    """
    if not text or "$" not in text:
        return None
    text = text.replace(" ", " ").replace(" ", " ")
    found, used = [], []
    for m in _RANGE_RX.finditer(text):
        lo, hi = _value(m.group(1), m.group(2)), _value(m.group(3), m.group(4))
        if m.group(2) and not m.group(4) and hi < 1000:  # "$120K - 150K" written as "$120K-$150"
            hi *= 1000 if m.group(2).lower() == "k" else 1
        if (m.group(2) or "").lower() == "m" or (m.group(4) or "").lower() == "m":
            continue
        if hi < lo:
            continue
        before = _this_sentence(text[max(0, m.start() - 60):m.start()])
        if _FOREIGN_PAY.search(before):
            continue
        if _BAD_CONTEXT.search(before) and not _BEFORE_YEAR.search(_this_sentence(text[max(0, m.start() - 120):m.start()])):
            continue
        if _AFTER_BAD.search(text[m.end():m.end() + 30]):
            continue
        unit = _unit(text, m.start(), m.end(), lo, hi)
        if unit and _plausible(lo, hi, unit):
            found.append((lo, hi, unit))
        used.append((m.start(), m.end()))
    if not found:
        for m in _SINGLE_RX.finditer(text):
            if any(a <= m.start() < b for a, b in used):
                continue
            if (m.group(2) or "").lower() == "m":
                continue
            v = _value(m.group(1), m.group(2))
            after, before = text[m.end():m.end() + 30], _this_sentence(text[max(0, m.start() - 80):m.start()])
            if _AFTER_BAD.search(after) or _OTHER_PERIOD.search(after):
                continue
            # A single amount needs both a pay word before it and an explicit period after it.
            if not re.search(r"(salary|pay|compensation|rate|wage|earn|starting)", before, re.I):
                continue
            if _BAD_CONTEXT.search(before[-40:]) or _FOREIGN_PAY.search(before) or _AFTER_BAD.search(after):
                continue
            unit = (HOUR if _HOUR_HINT.search(after) or _BEFORE_HOUR.search(before) else
                    YEAR if _YEAR_HINT.search(after) or _BEFORE_YEAR.search(before) else None)
            if unit and _plausible(v, v, unit):
                found.append((v, v, unit))
    if not found:
        return None
    pick = [f for f in found if f[2] == YEAR] or found
    return min(f[0] for f in pick), max(f[1] for f in pick), pick[0][2]


def _normalize(lo, hi, unit):
    if lo is None and hi is None:
        return None
    lo, hi = lo if lo is not None else hi, hi if hi is not None else lo
    lo, hi = float(lo), float(hi)
    if hi < lo:
        lo, hi = hi, lo
    if unit is None:
        unit = HOUR if hi <= MAX_HOUR else YEAR
    if not _plausible(lo, hi, unit):
        return None
    return lo, hi, unit


def salary_from_ashby(comp):
    """Ashby `compensation` (includeCompensation=true): the Salary component in USD."""
    comps = (comp or {}).get("summaryComponents") or []
    for c in comps:
        if c.get("compensationType") != "Salary" or (c.get("currencyCode") or "USD") != "USD":
            continue
        interval = (c.get("interval") or "").upper()
        unit = HOUR if "HOUR" in interval else YEAR if "YEAR" in interval else None
        if unit is None:
            continue
        got = _normalize(c.get("minValue"), c.get("maxValue"), unit)
        if got:
            return got
    return None


def salary_from_greenhouse(ranges):
    """Greenhouse pay_input_ranges (pay_transparency=true): USD ranges merged across zones."""
    found = []
    for r in ranges or []:
        if (r.get("currency_type") or "USD") != "USD":
            continue
        lo, hi = r.get("min_cents"), r.get("max_cents")
        if lo is None and hi is None:
            continue
        lo, hi = (lo or hi) / 100, (hi or lo) / 100
        title = (r.get("title") or "").lower()
        unit = HOUR if "hour" in title else YEAR if any(w in title for w in ("annual", "year", "salary")) else None
        got = _normalize(lo, hi, unit)
        if got:
            found.append(got)
    if not found:
        return None
    pick = [f for f in found if f[2] == YEAR] or found
    return min(f[0] for f in pick), max(f[1] for f in pick), pick[0][2]


def salary_from_lever(sr):
    """Lever salaryRange {min, max, currency, interval}."""
    if not sr or (sr.get("currency") or "USD") != "USD":
        return None
    interval = (sr.get("interval") or "").lower()
    unit = HOUR if "hour" in interval else YEAR if "year" in interval or "annual" in interval else None
    if unit is None and interval:
        return None
    return _normalize(sr.get("min"), sr.get("max"), unit)


def annual(lo, hi, unit):
    """Yearly equivalents (hourly x 2080) for the salary filter."""
    k = HOURS_PER_YEAR if unit == HOUR else 1
    return (lo or 0) * k, (hi or 0) * k


def salary_text(lo, hi, unit):
    """'$120K–$160K a year', '$60–$75 an hour', '$150K a year'; '' without data."""
    if not lo or not unit:
        return ""

    def fmt(v):
        if unit == HOUR:
            return f"${v:,.2f}".replace(".00", "")
        if v >= 1000:
            k = v / 1000
            return f"${k:,.1f}K".replace(".0K", "K")
        return f"${v:,.0f}"
    per = "an hour" if unit == HOUR else "a year"
    if not hi or hi == lo:
        return f"{fmt(lo)} {per}"
    return f"{fmt(lo)}–{fmt(hi)} {per}"


# ── Visa sponsorship ────────────────────────────────────────────────

# Sentence ends, but not after "U.S." / "e.g." / "i.e." ("... certain U.S. visa categories" is one sentence).
_SENT_SPLIT = re.compile(r"(?<![A-Z]\.[A-Z]\.)(?<!e\.g\.)(?<!i\.e\.)(?<=[.!?;])\s+|\n+")
_VISA_CONTEXT = re.compile(r"\b(visa|h-?1b|h1-b|immigration|work authori[sz]ation|authori[sz]ed to work|"
                           r"employment authori[sz]ation|work permit|green card|sponsorship|sponsor)\b", re.I)
_SPONSOR = re.compile(r"\bsponsor(s|ed|ing|ship)?\b", re.I)
_NEG = re.compile(r"\b(not|unable|cannot|can't|cant|won't|will not|no|without|never|neither|nor|"
                  r"doesn't|does not|don't|do not|isn't|is not|aren't|are not|n't|unavailable|ineligible|"
                  r"not eligible|decline|excluded|exclude)\b|n't\b", re.I)
_POS = re.compile(r"\b(will|can|able to|available|offer|offers|offered|provide|provides|support|supports|"
                  r"eligible|open to|willing|happy to|do sponsor|does sponsor|we sponsor|sponsors visas|"
                  r"is possible|considered)\b", re.I)
_CITIZEN_ONLY = re.compile(r"\b(must be a u\.?s\.? citizen|u\.?s\.? citizenship (is )?required|requires? "
                           r"u\.?s\.? citizenship|only u\.?s\.? citizens|must hold u\.?s\.? citizenship|"
                           r"must be u\.?s\.? citizens?)\b", re.I)
_NON_VISA_SPONSOR = re.compile(r"\b(executive|business|project|program|event|team|corporate|clinical|study|"
                               r"trial|fiscal|export licen[cs]e|sponsored by|sponsor of|sponsor obligations|"
                               r"sponsorships? (of|for) (events?|teams?))\b", re.I)
# "We aren't able to sponsor visas for every role": a hedge next to a yes, not a no.
_HEDGE = re.compile(r"\b(every|all roles|all positions|always|certain roles|some roles|each role|"
                    r"every candidate|every role|case[- ]by[- ]case)\b", re.I)


def sponsorship(text):
    """'yes' (offers visa sponsorship), 'no' (rules it out), or None (doesn't say).

    Sentence by sentence: a sentence about sponsoring in a work/visa context with a
    negation ("unable to sponsor", "without sponsorship", "not eligible for visa
    sponsorship") is a no; with a positive cue ("will sponsor", "visa sponsorship is
    available") a yes. Any no wins over a yes. "Must be a U.S. citizen" is a no.
    """
    if not text:
        return None
    verdict = None
    hedged = False
    for sent in _SENT_SPLIT.split(text):
        if not _SPONSOR.search(sent) or sent.rstrip().endswith("?"):  # application questions say nothing
            continue
        low = sent.lower()
        if _NON_VISA_SPONSOR.search(low) and not re.search(r"\b(visa|h-?1b|immigration)\b", low):
            continue
        visa_words = re.search(r"\b(visa|h-?1b|immigration|work authori[sz]ation|authori[sz]ed to work|"
                               r"employment authori[sz]ation|work permit|green card|employment visa|"
                               r"legally|right to work|eligible to work|work in the (u\.?s|united states))", low)
        if not visa_words and not re.search(r"\b(to sponsor|sponsorship)\b", low):
            continue
        if _NEG.search(sent):
            if _HEDGE.search(sent):
                hedged = True
                continue
            return "no"
        if _POS.search(sent):
            verdict = "yes"
    if verdict is None and (hedged or _CITIZEN_ONLY.search(text)):
        return None if hedged and not _CITIZEN_ONLY.search(text) else "no"
    return verdict
