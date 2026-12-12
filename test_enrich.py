"""Description sanitizer, pay parsing and visa sponsorship (app/enrich.py) — no network."""
import unittest

from app import enrich


class SanitizeTest(unittest.TestCase):
    def check(self, raw, want, **kw):
        self.assertEqual(enrich.sanitize(raw, **kw), want, raw)

    def test_keeps_the_allowed_structure(self):
        self.check("<p>a &amp; b &lt;c&gt;</p><ul><li>x</li><li><strong>y</strong></li></ul>",
                   "<p>a &amp; b &lt;c&gt;</p><ul><li>x</li><li><strong>y</strong></li></ul>")
        self.check("<ul><li>a<ul><li>b</li></ul></li></ul>", "<ul><li>a<ul><li>b</li></ul></li></ul>")
        self.check("<h1>T</h1><h2>U</h2><h5>s</h5>", "<h3>T</h3><h3>U</h3><h4>s</h4>")
        self.check("loose text<br><br><br><br>more", "<p>loose text<br>more</p>")
        self.check("<table><tr><td>cell</td></tr></table>", "<p>cell</p>")

    def test_drops_scripts_styles_and_embedded_content(self):
        self.check("<p>Hi<script>alert(1)</script></p>", "<p>Hi</p>")
        self.check("<style>p{}</style><iframe src=x></iframe><p>keep</p>", "<p>keep</p>")
        self.check("<svg><script>x</script></svg><p>after</p>", "<p>after</p>")
        self.check("<noscript><p>ns</p></noscript><p>x</p>", "<p>x</p>")
        self.check("<textarea><p>x</p></textarea>ok", "<p>ok</p>")
        self.check("<math><mi>x</mi></math><p>y</p>", "<p>y</p>")
        self.check("<img src=x onerror=alert(1)>text", "<p>text</p>")
        self.check("<!-- comment --><p>c</p>", "<p>c</p>")
        self.check('<p style="color:red" class="x" onclick="x()">styled</p>', "<p>styled</p>")
        self.check("<scr<script>ipt>alert(1)</script>", "<p>ipt&gt;alert(1)</p>")   # text, not markup

    def test_links_are_http_only_and_nofollow(self):
        for href in ("javascript:alert(1)", "jav&#x61;script:alert(1)", " JaVaScRiPt:alert(1)",
                     "java\tscript:alert(1)", "java&#09;script:alert(1)", "//evil.example",
                     "data:text/html;base64,xx", "vbscript:x", "/relative", "mailto:a@b.example"):
            self.check(f'<a href="{href}">x</a>', "<p>x</p>")
        self.check('<a href="https://ok.example/a?b=1&c=2" onclick="x()">ok</a>',
                   '<p><a href="https://ok.example/a?b=1&amp;c=2" rel="nofollow noopener">ok</a></p>')
        out = enrich.sanitize('<a href="https://x.example/&quot;onmouseover=alert(1)">x</a>')
        self.assertNotIn('" onmouseover', out)
        self.assertIn("&quot;onmouseover", out)          # stays inside the attribute value

    def test_unclosed_and_misnested_tags_are_balanced(self):
        self.check("<div><p>unclosed <b>bold <i>it</p></div>", "<p>unclosed <b>bold <i>it</i></b></p>")
        self.check("<ul><li>one<li>two</ul>", "<ul><li>one</li><li>two</li></ul>")
        self.check("</p></li>text", "<p>text</p>")

    def test_empty_and_escaped_input(self):
        self.assertEqual(enrich.sanitize(None), "")
        self.assertEqual(enrich.sanitize(""), "")
        self.check("<p><span>a</span></p><p></p><p> </p>", "<p>a</p>")
        self.check("&lt;p&gt;escaped&lt;/p&gt;", "<p>escaped</p>", unescape=True)   # Greenhouse's content
        self.check("&lt;p&gt;escaped&lt;/p&gt;", "<p>&lt;p&gt;escaped&lt;/p&gt;</p>")

    def test_cap_cuts_on_a_block_boundary(self):
        big = "".join(f"<p>{'word ' * 50}{i}</p>" for i in range(200))
        out = enrich.sanitize(big, limit=2000)
        self.assertLessEqual(len(out), 2000)
        self.assertTrue(out.endswith("</p>"))
        self.assertEqual(out.count("<p>"), out.count("</p>"))
        lists = "<ul>" + "".join(f"<li>{'x' * 100}</li>" for i in range(100)) + "</ul><p>end</p>"
        out = enrich.sanitize(lists, limit=3000)
        self.assertEqual(out.count("<li>"), out.count("</li>"))
        self.assertTrue(out.endswith("</ul>"))

    def test_snippet_and_text(self):
        self.assertEqual(enrich.snippet("<p>Short one.</p>"), "Short one.")
        long = enrich.snippet("<h3>About</h3><p>" + "word " * 100 + "</p>")
        self.assertLessEqual(len(long), 156)
        self.assertTrue(long.startswith("About word"))
        self.assertTrue(long.endswith("…"))
        self.assertEqual(enrich.to_text("<p>a &amp; b</p><ul><li>c</li></ul>").split(), ["a", "&", "b", "c"])


class SalaryTest(unittest.TestCase):
    def test_ranges_from_text(self):
        cases = {
            "The base salary range is $120,000 - $160,000 per year.": (120000, 160000, "YEAR"),
            "Pay: $45 - $60 per hour": (45, 60, "HOUR"),
            "$150K–$200K + equity + bonus": (150000, 200000, "YEAR"),
            "Compensation: $95k - $125k": (95000, 125000, "YEAR"),
            "USD $130,000 - $170,000": (130000, 170000, "YEAR"),
            "Base range $200,000—$250,000 USD": (200000, 250000, "YEAR"),
            "401k match up to $10,000; salary $90,000 to $110,000 annually": (90000, 110000, "YEAR"),
            "Target bonus is 15% of base. Base salary range $150,000 - $180,000.": (150000, 180000, "YEAR"),
            # Pay zones: one span across them.
            "The hiring range is $85,000-$95,000 in Austin and $100,000-$120,000 in New York.": (85000, 120000, "YEAR"),
            "Hourly rate: $18.50 to $22.75": (18.5, 22.75, "HOUR"),
            "The starting salary is $140,000 per year.": (140000, 140000, "YEAR"),
            "Hourly Base Pay: $32.00 Annualized Incentive Target: $7,200. All employees are guaranteed to earn "
            "$20/hour inclusive of base pay and incentives.": (32, 32, "HOUR"),
            "US: $120,000—$150,000 USD Canada: $153,000—$161,500 CAD": (120000, 150000, "YEAR"),
        }
        for text, want in cases.items():
            self.assertEqual(enrich.salary_from_text(text), want, text)

    def test_amounts_that_are_not_pay(self):
        for text in ("We raised $1M seed and $50M series B.", "Signing bonus of $10,000 - $20,000.",
                     "Salary: $1M", "$5,000 per month stipend", "Our customers manage $2 billion in assets.",
                     "$120,000 - $1,200,000", "Benefits: 401(k) with a $6,000 match.", "Relocation up to $15,000.",
                     "$25/hr", "Equity of $50,000 - $80,000 vests over 4 years.", "No dollars here.", "", None,
                     "Up to $3,000 per year learning budget.", "$153,000—$161,500 CAD",
                     "Canada base pay: $100,000 - $130,000"):
            self.assertIsNone(enrich.salary_from_text(text), text)

    def test_structured_pay(self):
        gh = lambda title, lo, hi, cur="USD": [{"min_cents": lo, "max_cents": hi, "currency_type": cur, "title": title}]
        self.assertEqual(enrich.salary_from_greenhouse(gh("Annual Salary:", 15000000, 20000000)),
                         (150000, 200000, "YEAR"))
        self.assertEqual(enrich.salary_from_greenhouse(gh("Hourly Rate:", 4500, 6000)), (45, 60, "HOUR"))
        self.assertIsNone(enrich.salary_from_greenhouse(gh("Annual", 15000000, 20000000, "CAD")))
        self.assertIsNone(enrich.salary_from_greenhouse(None))
        ashby = lambda kind, lo, hi, cur="USD", interval="1 YEAR": {"summaryComponents": [
            {"compensationType": kind, "interval": interval, "currencyCode": cur, "minValue": lo, "maxValue": hi}]}
        self.assertEqual(enrich.salary_from_ashby(ashby("Salary", 90000, 110000)), (90000, 110000, "YEAR"))
        self.assertIsNone(enrich.salary_from_ashby(ashby("EquityPercentage", 0.1, 0.2)))
        self.assertIsNone(enrich.salary_from_ashby(ashby("Salary", 90000, 110000, "EUR")))
        self.assertIsNone(enrich.salary_from_ashby(ashby("Salary", 1, None)))      # implausible
        lever = lambda lo, hi, interval, cur="USD": {"min": lo, "max": hi, "currency": cur, "interval": interval}
        self.assertEqual(enrich.salary_from_lever(lever(100000, 120000, "per-year-salary")), (100000, 120000, "YEAR"))
        self.assertEqual(enrich.salary_from_lever(lever(50, 60, "per-hour-wage")), (50, 60, "HOUR"))
        self.assertIsNone(enrich.salary_from_lever(lever(5000, 6000, "per-month-salary")))
        self.assertIsNone(enrich.salary_from_lever(lever(100000, 120000, "per-year-salary", "EUR")))

    def test_display_text(self):
        self.assertEqual(enrich.salary_text(120000, 160000, "YEAR"), "$120K–$160K a year")
        self.assertEqual(enrich.salary_text(150000, 150000, "YEAR"), "$150K a year")
        self.assertEqual(enrich.salary_text(127500, 150000, "YEAR"), "$127.5K–$150K a year")
        self.assertEqual(enrich.salary_text(45, 60, "HOUR"), "$45–$60 an hour")
        self.assertEqual(enrich.salary_text(18.5, 22.75, "HOUR"), "$18.50–$22.75 an hour")
        self.assertEqual(enrich.salary_text(None, None, None), "")
        self.assertEqual(enrich.annual(45, 60, "HOUR"), (93600, 124800))


class SponsorshipTest(unittest.TestCase):
    def test_yes(self):
        for text in ("We sponsor H-1B visas.", "Visa sponsorship is available for this role.",
                     "Immigration sponsorship is offered.",
                     "Company will consider sponsoring a visa for exceptional candidates.",
                     # A hedge next to a clear yes stays a yes.
                     "Visa sponsorship: We do sponsor visas! However, we aren't able to successfully sponsor "
                     "visas for every role and every candidate."):
            self.assertEqual(enrich.sponsorship(text), "yes", text)

    def test_no(self):
        for text in ("This position is not eligible for visa sponsorship.", "We are unable to sponsor visas.",
                     "We will not sponsor H1B.", "Sponsorship is not available for this position at this time.",
                     "We do not offer visa sponsorship.",
                     "Applicants must be authorized to work in the US without sponsorship now or in the future.",
                     "Must be legally authorized to work in the United States. No sponsorship.",
                     "Candidates must be US citizens due to government contract requirements.",
                     "We sponsor visas for engineers. This role is not eligible for visa sponsorship.",  # no wins
                     "For US based roles only, the Company may not be able to employ candidates who have United "
                     "States work authorization related to certain U.S. visa categories, or support future H-1B "
                     "sponsorship at this time."):
            self.assertEqual(enrich.sponsorship(text), "no", text)

    def test_unknown(self):
        for text in ("Must comply with export laws without sponsorship for an export license.",
                     "Will you now or in the future require sponsorship for employment visa status?",
                     "We are the proud sponsor of local events and teams.",
                     "Executive sponsorship of key projects.", "Benefits include 401(k) match.", "", None):
            self.assertIsNone(enrich.sponsorship(text), text)


if __name__ == "__main__":
    unittest.main()
