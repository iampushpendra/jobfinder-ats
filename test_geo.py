"""US location classification and tags (app/geo.py) — no network."""
import unittest

from app import geo, jobdata

US = [
    "San Francisco, CA", "Paris, TX", "London, KY", "Cambridge, MA", "Dublin, OH", "Birmingham, AL",
    "Vancouver, WA", "Richmond, VA", "Manchester, NH", "Ontario, California", "US-CA-San Jose", "USA - Remote",
    "Remote - North America", "Remote (US)", "Washington, DC", "Durham NC", "Atlanta, Georgia", "New Mexico",
    "Indianapolis, IN", "Kansas City, MO", "Puerto Rico", "Princeton - NJ - US", "USA - Sunnyvale, CA",
    "United States - California - Foster City", "Bengaluru, India; Austin, TX", "Lake Zurich, Illinois",
    "New York City", "Seattle, Washington, United States",
]
FOREIGN = [
    "Paris, France", "Ontario, CA", "CAN ON Mississauga", "Perth, WA", "Remote - Canada", "London, UK",
    "Cambridge, UK", "Vancouver, BC", "Toronto, ON", "Mexico City", "Tbilisi, Georgia", "IND-KA-Bangalore",
    "Tainan,TWN", "Remote, EMEA", "Chennai, TN", "Sydney, NSW", "São Paulo, Brazil", "Zürich, Switzerland",
    "Richmond, BC", "Manchester, United Kingdom", "Tijuana, Baja California", "Bengaluru, Karnataka, India",
]
UNKNOWN = ["London", "Dublin", "3 Locations", "Hybrid", "Location not specified", ""]


class ClassifyTest(unittest.TestCase):
    def test_us_locations_are_kept(self):
        for loc in US:
            self.assertEqual(geo.classify([loc]), (True, "text"), loc)

    def test_foreign_locations_are_dropped(self):
        for loc in FOREIGN:
            self.assertEqual(geo.classify([loc]), (False, "text-foreign"), loc)

    def test_ambiguous_or_empty_locations_are_dropped(self):
        for loc in UNKNOWN:
            self.assertFalse(geo.classify([loc])[0], loc)

    def test_plain_remote_depends_on_the_employer(self):
        self.assertEqual(geo.classify(["Remote"]), (True, "remote-us-employer"))
        self.assertEqual(geo.classify(["Remote"], us_employer=False), (False, "remote-unspecified"))
        self.assertEqual(geo.classify(["Remote", "Remote - Canada"]), (False, "text-foreign"))
        self.assertEqual(geo.classify(["Remote", "Kickstarter General"]), (True, "remote-us-employer"))
        self.assertEqual(geo.classify(["Remote", "London, UK"]), (False, "text-foreign"))

    def test_structured_data_wins(self):
        self.assertEqual(geo.classify(["Hybrid"], countries=["US"]), (True, "structured"))
        self.assertEqual(geo.classify(["Hybrid"], countries=["United States"]), (True, "structured"))
        self.assertEqual(geo.classify(["Remote"], countries=["GB"]), (False, "structured-foreign"))
        self.assertEqual(geo.classify(["Toronto, ON"], search_us=True), (True, "search-filter"))
        # Any US location keeps the job, even next to a foreign one.
        self.assertEqual(geo.classify(["London, UK", "New York, NY"], countries=["GB"])[0], True)

    def test_us_search_filter_does_not_keep_named_countries(self):
        # Amazon's country=USA search still returns some postings abroad.
        self.assertEqual(geo.classify(["Bengaluru, Karnataka, IND"], search_us=True), (False, "text-foreign"))
        self.assertEqual(geo.classify(["Bengaluru, Karnataka, IND"], countries=["IND"], search_us=True)[0], False)
        self.assertEqual(geo.classify(["Vancouver, Canada"], search_us=True)[0], False)
        # US places that look foreign stay when a board searched for US jobs.
        for loc in ("Holland, MI", "Lebanon, PA", "CA-Ontario-Med Prod #4551", "La Canada, CA", "6 Locations"):
            self.assertTrue(geo.classify([loc], search_us=True)[0], loc)

    def test_other_locations_rescue_a_vague_primary(self):
        self.assertEqual(geo.classify(["Hybrid", "Austin, TX"]), (True, "text"))
        self.assertEqual(geo.classify(["3 Locations", "Toronto, ON"]), (False, "text-foreign"))


class TagsTest(unittest.TestCase):
    def test_states_metros_and_remote(self):
        cases = {
            "San Francisco, CA": ["ca", "san-francisco"],
            "Palo Alto, California": ["ca", "san-francisco"],
            "Brooklyn, NY": ["new-york", "ny"],
            "Jersey City, NJ": ["new-york", "nj"],
            "Cambridge, MA": ["boston", "ma"],
            "Kansas City, MO": ["kansas-city", "mo"],
            "Washington, DC": ["dc", "washington-dc"],
            "Arlington, VA": ["va", "washington-dc"],
            "Remote - US": ["remote"],
            "Austin, TX; Seattle, WA": ["austin", "seattle", "tx", "wa"],
            "Marion, North Carolina": ["nc"],          # explicit state beats Marion, IA
            "Bellevue, WA": ["seattle", "wa"],
        }
        for loc, want in cases.items():
            self.assertEqual(geo.tags(loc), want, loc)

    def test_places_for_json_ld(self):
        self.assertEqual(geo.places("Austin, TX; Remote - US"), [("Austin", "TX")])
        self.assertEqual(geo.places("New York, NY (HQ)"), [("New York", "NY")])
        self.assertEqual(geo.places("US-CA-San Jose"), [("San Jose", "CA")])
        self.assertEqual(geo.places("STORE SUPPORT CENTER, ATLANTA - 9090"), [("Atlanta", "GA")])
        self.assertEqual(geo.places("California"), [(None, "CA")])
        self.assertEqual(geo.places("United States"), [])
        self.assertEqual(geo.places("Remote - US"), [])


class WhereBoxTest(unittest.TestCase):
    def test_aliases(self):
        self.assertEqual(jobdata.where_tags("bay area"), ["san-francisco"])
        self.assertEqual(jobdata.where_tags("SF"), ["san-francisco"])
        self.assertEqual(jobdata.where_tags("nyc"), ["new-york"])
        self.assertEqual(jobdata.where_tags("New York"), ["new-york"])        # the city
        self.assertEqual(jobdata.where_tags("new york state"), ["ny"])
        self.assertEqual(jobdata.where_tags("ny"), ["ny"])
        self.assertEqual(jobdata.where_tags("tx"), ["tx"])
        self.assertEqual(jobdata.where_tags("Texas"), ["tx"])
        self.assertEqual(jobdata.where_tags("D.C."), ["washington-dc"])
        self.assertEqual(jobdata.where_tags("remote"), ["remote"])
        self.assertIsNone(jobdata.where_tags("USA"))
        self.assertIsNone(jobdata.where_tags("United States"))
        self.assertEqual(jobdata.where_tags("Palo Alto"), [])                 # plain text match

    def test_location_slugs(self):
        self.assertIn("new-york", jobdata.LOCATION_SLUGS)          # the metro
        self.assertEqual(jobdata.LOCATION_SLUGS["new-york-state"], ("New York", "ny"))
        self.assertEqual(jobdata.LOCATION_SLUGS["texas"], ("Texas", "tx"))
        self.assertEqual(jobdata.LOCATION_SLUGS["remote"], ("Remote (US)", "remote"))
        for gone in ("london", "bengaluru", "dublin", "toronto"):
            self.assertNotIn(gone, jobdata.LOCATION_SLUGS)


if __name__ == "__main__":
    unittest.main()
