"""Is a job in the United States? Location parsing for a US-only job board.

classify() takes the job's location strings (the board's location text plus any
office/secondary location names the API sends) and structured country values,
and answers (is_us, reason). A job is kept when any of its locations is in the
US. tags() turns a US location into state codes and metro slugs for the
"where" filter and the location pages.

Signals per location part, strongest first:
  3  an explicit country ("United States", "USA", "US", "Canada", "UK", "IND-...")
  2  a US state ("Austin, TX", "US-CA-San Jose", "California") or a foreign
     province/region ("Ontario", "Toronto, ON", "Karnataka")
  1  a city that exists in only one of the two lists (Seattle vs Bengaluru)
A part is US when its US signal is stronger than its foreign one, or both are
explicit countries ("Remote - US or Canada"). Equal lower signals ("Ontario, CA")
are unknown, and unknown is never kept.

"Paris, TX" is Texas: a state code counts unless the city is a foreign city
whose own country/region uses that code ("Toronto, CA", "Pune, IN", "Perth, WA").
"""
import re
import unicodedata

US_STATES = {
    "AL": "Alabama", "AK": "Alaska", "AZ": "Arizona", "AR": "Arkansas", "CA": "California",
    "CO": "Colorado", "CT": "Connecticut", "DE": "Delaware", "FL": "Florida", "GA": "Georgia",
    "HI": "Hawaii", "ID": "Idaho", "IL": "Illinois", "IN": "Indiana", "IA": "Iowa", "KS": "Kansas",
    "KY": "Kentucky", "LA": "Louisiana", "ME": "Maine", "MD": "Maryland", "MA": "Massachusetts",
    "MI": "Michigan", "MN": "Minnesota", "MS": "Mississippi", "MO": "Missouri", "MT": "Montana",
    "NE": "Nebraska", "NV": "Nevada", "NH": "New Hampshire", "NJ": "New Jersey", "NM": "New Mexico",
    "NY": "New York", "NC": "North Carolina", "ND": "North Dakota", "OH": "Ohio", "OK": "Oklahoma",
    "OR": "Oregon", "PA": "Pennsylvania", "RI": "Rhode Island", "SC": "South Carolina",
    "SD": "South Dakota", "TN": "Tennessee", "TX": "Texas", "UT": "Utah", "VT": "Vermont",
    "VA": "Virginia", "WA": "Washington", "WV": "West Virginia", "WI": "Wisconsin", "WY": "Wyoming",
    "DC": "Washington, D.C.", "PR": "Puerto Rico",
}
STATE_BY_NAME = {name.lower(): code for code, name in US_STATES.items() if code != "DC"}
# Names that are also countries: a weak signal only.
WEAK_STATE_NAMES = {"georgia"}

# Metro areas: (slug, display name, [(city, state), ...]). The first city is the core.
METROS = [
    ("san-francisco", "San Francisco Bay Area", [
        ("san francisco", "CA"), ("south san francisco", "CA"), ("oakland", "CA"), ("san jose", "CA"),
        ("palo alto", "CA"), ("mountain view", "CA"), ("sunnyvale", "CA"), ("santa clara", "CA"),
        ("menlo park", "CA"), ("redwood city", "CA"), ("redwood shores", "CA"), ("san mateo", "CA"),
        ("foster city", "CA"), ("cupertino", "CA"), ("fremont", "CA"), ("berkeley", "CA"),
        ("emeryville", "CA"), ("san bruno", "CA"), ("burlingame", "CA"), ("milpitas", "CA"),
        ("newark", "CA"), ("pleasanton", "CA"), ("walnut creek", "CA"), ("hayward", "CA"),
        ("los gatos", "CA"), ("campbell", "CA"), ("livermore", "CA"), ("san ramon", "CA"),
        ("daly city", "CA"), ("los altos", "CA"), ("san carlos", "CA"), ("belmont", "CA"),
        ("alameda", "CA"), ("brisbane", "CA"), ("dublin", "CA"), ("richmond", "CA"), ("bay area", "CA"),
        ("silicon valley", "CA"), ("sf", "CA"), ("concord", "CA"), ("santa rosa", "CA"), ("novato", "CA"),
        ("san leandro", "CA"), ("union city", "CA"), ("morgan hill", "CA"), ("gilroy", "CA")]),
    ("new-york", "New York City", [
        ("new york city", "NY"), ("new york", "NY"), ("nyc", "NY"), ("manhattan", "NY"), ("brooklyn", "NY"),
        ("queens", "NY"), ("bronx", "NY"), ("staten island", "NY"), ("long island city", "NY"),
        ("jersey city", "NJ"), ("hoboken", "NJ"), ("newark", "NJ"), ("white plains", "NY"),
        ("stamford", "CT"), ("greenwich", "CT"), ("yonkers", "NY"), ("purchase", "NY"),
        ("parsippany", "NJ"), ("princeton", "NJ"), ("morristown", "NJ"), ("rahway", "NJ"),
        ("new brunswick", "NJ"), ("edison", "NJ"), ("piscataway", "NJ"), ("summit", "NJ"),
        ("east hanover", "NJ"), ("florham park", "NJ"), ("basking ridge", "NJ"), ("tarrytown", "NY"),
        ("armonk", "NY"), ("melville", "NY"), ("iselin", "NJ")]),
    ("seattle", "Seattle", [
        ("seattle", "WA"), ("bellevue", "WA"), ("redmond", "WA"), ("kirkland", "WA"), ("tacoma", "WA"),
        ("everett", "WA"), ("bothell", "WA"), ("issaquah", "WA"), ("renton", "WA"), ("kent", "WA"),
        ("auburn", "WA"), ("woodinville", "WA"), ("tukwila", "WA"), ("lynnwood", "WA")]),
    ("austin", "Austin", [
        ("austin", "TX"), ("round rock", "TX"), ("cedar park", "TX"), ("bastrop", "TX"),
        ("pflugerville", "TX"), ("georgetown", "TX"), ("san marcos", "TX")]),
    ("boston", "Boston", [
        ("boston", "MA"), ("cambridge", "MA"), ("somerville", "MA"), ("waltham", "MA"), ("burlington", "MA"),
        ("lexington", "MA"), ("woburn", "MA"), ("wilmington", "MA"), ("bedford", "MA"), ("quincy", "MA"),
        ("newton", "MA"), ("needham", "MA"), ("framingham", "MA"), ("marlborough", "MA"), ("andover", "MA"),
        ("chelmsford", "MA"), ("watertown", "MA"), ("brookline", "MA"), ("lowell", "MA"),
        ("billerica", "MA"), ("westborough", "MA"), ("natick", "MA"), ("canton", "MA"), ("norwood", "MA"),
        ("worcester", "MA"), ("devens", "MA"), ("andover", "MA"), ("tewksbury", "MA"), ("marlboro", "MA")]),
    ("los-angeles", "Los Angeles", [
        ("los angeles", "CA"), ("santa monica", "CA"), ("culver city", "CA"), ("pasadena", "CA"),
        ("burbank", "CA"), ("glendale", "CA"), ("long beach", "CA"), ("hawthorne", "CA"), ("el segundo", "CA"),
        ("irvine", "CA"), ("costa mesa", "CA"), ("anaheim", "CA"), ("torrance", "CA"), ("playa vista", "CA"),
        ("venice", "CA"), ("beverly hills", "CA"), ("west hollywood", "CA"), ("hollywood", "CA"),
        ("marina del rey", "CA"), ("manhattan beach", "CA"), ("redondo beach", "CA"), ("carson", "CA"),
        ("newport beach", "CA"), ("santa ana", "CA"), ("huntington beach", "CA"), ("fullerton", "CA"),
        ("thousand oaks", "CA"), ("woodland hills", "CA"), ("northridge", "CA"), ("van nuys", "CA"),
        ("lake forest", "CA"), ("tustin", "CA"), ("orange", "CA"), ("aliso viejo", "CA"),
        ("mission viejo", "CA"), ("westlake village", "CA"), ("calabasas", "CA"), ("valencia", "CA"),
        ("ontario", "CA"), ("rancho cucamonga", "CA"), ("city of industry", "CA"), ("downey", "CA"),
        ("inglewood", "CA"), ("gardena", "CA"), ("chatsworth", "CA"), ("sylmar", "CA")]),
    ("chicago", "Chicago", [
        ("chicago", "IL"), ("evanston", "IL"), ("naperville", "IL"), ("schaumburg", "IL"), ("oak brook", "IL"),
        ("deerfield", "IL"), ("northbrook", "IL"), ("rosemont", "IL"), ("itasca", "IL"), ("lisle", "IL"),
        ("downers grove", "IL"), ("arlington heights", "IL"), ("abbott park", "IL"), ("north chicago", "IL"),
        ("lake forest", "IL"), ("vernon hills", "IL"), ("lincolnshire", "IL"), ("hoffman estates", "IL"),
        ("oak park", "IL"), ("skokie", "IL"), ("elk grove village", "IL"), ("glenview", "IL"),
        ("mettawa", "IL"), ("bannockburn", "IL"), ("riverwoods", "IL"), ("aurora", "IL"), ("joliet", "IL")]),
    ("denver", "Denver", [
        ("denver", "CO"), ("boulder", "CO"), ("aurora", "CO"), ("lakewood", "CO"), ("englewood", "CO"),
        ("greenwood village", "CO"), ("broomfield", "CO"), ("westminster", "CO"), ("louisville", "CO"),
        ("littleton", "CO"), ("centennial", "CO"), ("golden", "CO"), ("lone tree", "CO"), ("highlands ranch", "CO")]),
    ("atlanta", "Atlanta", [
        ("atlanta", "GA"), ("alpharetta", "GA"), ("marietta", "GA"), ("sandy springs", "GA"),
        ("duluth", "GA"), ("norcross", "GA"), ("smyrna", "GA"), ("kennesaw", "GA"),
        ("peachtree corners", "GA"), ("decatur", "GA"), ("roswell", "GA"), ("dunwoody", "GA")]),
    ("washington-dc", "Washington, D.C. area", [
        ("washington dc", "DC"), ("washington d.c.", "DC"), ("arlington", "VA"), ("alexandria", "VA"),
        ("reston", "VA"), ("herndon", "VA"), ("mclean", "VA"), ("tysons", "VA"), ("tysons corner", "VA"),
        ("fairfax", "VA"), ("chantilly", "VA"), ("bethesda", "MD"), ("rockville", "MD"),
        ("silver spring", "MD"), ("gaithersburg", "MD"), ("falls church", "VA"), ("vienna", "VA"),
        ("sterling", "VA"), ("ashburn", "VA"), ("columbia", "MD"), ("annapolis junction", "MD"),
        ("fort meade", "MD"), ("springfield", "VA"), ("dulles", "VA"), ("leesburg", "VA"),
        ("crystal city", "VA"), ("college park", "MD"), ("germantown", "MD"), ("frederick", "MD"),
        ("manassas", "VA"), ("hanover", "MD"), ("linthicum", "MD"), ("laurel", "MD"), ("lanham", "MD")]),
    ("dallas", "Dallas-Fort Worth", [
        ("dallas", "TX"), ("fort worth", "TX"), ("plano", "TX"), ("irving", "TX"), ("frisco", "TX"),
        ("richardson", "TX"), ("arlington", "TX"), ("addison", "TX"), ("grand prairie", "TX"),
        ("westlake", "TX"), ("lewisville", "TX"), ("carrollton", "TX"), ("mckinney", "TX"), ("allen", "TX"),
        ("southlake", "TX"), ("coppell", "TX"), ("denton", "TX"), ("garland", "TX"), ("las colinas", "TX")]),
    ("houston", "Houston", [
        ("houston", "TX"), ("the woodlands", "TX"), ("sugar land", "TX"), ("katy", "TX"), ("spring", "TX"),
        ("pasadena", "TX"), ("pearland", "TX"), ("baytown", "TX"), ("league city", "TX")]),
    ("san-diego", "San Diego", [
        ("san diego", "CA"), ("carlsbad", "CA"), ("la jolla", "CA"), ("oceanside", "CA"), ("escondido", "CA"),
        ("chula vista", "CA"), ("poway", "CA"), ("vista", "CA"), ("san marcos", "CA")]),
    ("phoenix", "Phoenix", [
        ("phoenix", "AZ"), ("scottsdale", "AZ"), ("tempe", "AZ"), ("chandler", "AZ"), ("mesa", "AZ"),
        ("gilbert", "AZ"), ("glendale", "AZ"), ("peoria", "AZ"), ("goodyear", "AZ"), ("surprise", "AZ")]),
    ("miami", "Miami", [
        ("miami", "FL"), ("fort lauderdale", "FL"), ("boca raton", "FL"), ("miami beach", "FL"),
        ("west palm beach", "FL"), ("doral", "FL"), ("coral gables", "FL"), ("sunrise", "FL"),
        ("plantation", "FL"), ("weston", "FL"), ("miramar", "FL"), ("hollywood", "FL"), ("palm beach", "FL"),
        ("jupiter", "FL"), ("delray beach", "FL"), ("aventura", "FL")]),
    ("philadelphia", "Philadelphia", [
        ("philadelphia", "PA"), ("king of prussia", "PA"), ("conshohocken", "PA"), ("malvern", "PA"),
        ("wayne", "PA"), ("camden", "NJ"), ("cherry hill", "NJ"), ("wilmington", "DE"), ("horsham", "PA"),
        ("blue bell", "PA"), ("fort washington", "PA"), ("collegeville", "PA"), ("newark", "DE")]),
    ("minneapolis", "Minneapolis-St. Paul", [
        ("minneapolis", "MN"), ("st. paul", "MN"), ("saint paul", "MN"), ("st paul", "MN"),
        ("bloomington", "MN"), ("eden prairie", "MN"), ("plymouth", "MN"), ("maplewood", "MN"),
        ("minnetonka", "MN"), ("eagan", "MN"), ("edina", "MN"), ("st. louis park", "MN"),
        ("arden hills", "MN"), ("shoreview", "MN"), ("mounds view", "MN"), ("fridley", "MN")]),
    ("raleigh", "Raleigh-Durham", [
        ("raleigh", "NC"), ("durham", "NC"), ("cary", "NC"), ("research triangle park", "NC"),
        ("rtp", "NC"), ("chapel hill", "NC"), ("morrisville", "NC"), ("apex", "NC"), ("wake forest", "NC")]),
    ("charlotte", "Charlotte", [("charlotte", "NC"), ("fort mill", "SC"), ("concord", "NC"),
                                ("huntersville", "NC"), ("matthews", "NC")]),
    ("nashville", "Nashville", [("nashville", "TN"), ("franklin", "TN"), ("brentwood", "TN"),
                                ("murfreesboro", "TN")]),
    ("salt-lake-city", "Salt Lake City", [
        ("salt lake city", "UT"), ("lehi", "UT"), ("draper", "UT"), ("south jordan", "UT"), ("provo", "UT"),
        ("sandy", "UT"), ("orem", "UT"), ("west jordan", "UT"), ("murray", "UT"), ("ogden", "UT"),
        ("american fork", "UT"), ("pleasant grove", "UT"), ("bluffdale", "UT")]),
    ("portland", "Portland", [("portland", "OR"), ("beaverton", "OR"), ("hillsboro", "OR"),
                              ("lake oswego", "OR"), ("vancouver", "WA"), ("tigard", "OR")]),
    ("detroit", "Detroit", [("detroit", "MI"), ("warren", "MI"), ("dearborn", "MI"), ("troy", "MI"),
                            ("auburn hills", "MI"), ("southfield", "MI"), ("ann arbor", "MI"), ("novi", "MI"),
                            ("pontiac", "MI"), ("milford", "MI"), ("livonia", "MI")]),
    ("pittsburgh", "Pittsburgh", [("pittsburgh", "PA"), ("canonsburg", "PA"), ("cranberry township", "PA")]),
    ("columbus", "Columbus", [("columbus", "OH"), ("dublin", "OH"), ("westerville", "OH"), ("new albany", "OH")]),
    ("cincinnati", "Cincinnati", [("cincinnati", "OH"), ("evendale", "OH"), ("mason", "OH"),
                                  ("west chester", "OH"), ("blue ash", "OH"), ("covington", "KY")]),
    ("st-louis", "St. Louis", [("st. louis", "MO"), ("saint louis", "MO"), ("st louis", "MO"),
                               ("clayton", "MO"), ("chesterfield", "MO")]),
    ("kansas-city", "Kansas City", [("kansas city", "MO"), ("overland park", "KS"), ("olathe", "KS"),
                                    ("lenexa", "KS"), ("leawood", "KS")]),
    ("indianapolis", "Indianapolis", [("indianapolis", "IN"), ("carmel", "IN"), ("fishers", "IN"),
                                      ("plainfield", "IN"), ("greenfield", "IN"), ("whitestown", "IN"),
                                      ("zionsville", "IN"), ("noblesville", "IN")]),
    ("baltimore", "Baltimore", [("baltimore", "MD"), ("towson", "MD"), ("owings mills", "MD"),
                                ("hunt valley", "MD")]),
    ("tampa", "Tampa", [("tampa", "FL"), ("st. petersburg", "FL"), ("clearwater", "FL"), ("brandon", "FL")]),
    ("orlando", "Orlando", [("orlando", "FL"), ("lake mary", "FL"), ("kissimmee", "FL"), ("sanford", "FL")]),
    ("las-vegas", "Las Vegas", [("las vegas", "NV"), ("henderson", "NV"), ("north las vegas", "NV")]),
    ("sacramento", "Sacramento", [("sacramento", "CA"), ("folsom", "CA"), ("roseville", "CA"),
                                  ("rancho cordova", "CA"), ("el dorado hills", "CA")]),
]

# Other US cities seen on boards (city -> state). Names that are also common abroad
# ("Cambridge", "Dublin", "London", "Paris", "Vancouver") are in AMBIGUOUS instead.
OTHER_US_CITIES = {
    "san antonio": "TX", "el paso": "TX", "starbase": "TX", "mcgregor": "TX", "midland": "TX",
    "lubbock": "TX", "corpus christi": "TX", "boise": "ID", "meridian": "ID", "nampa": "ID",
    "albuquerque": "NM", "santa fe": "NM", "tucson": "AZ", "honolulu": "HI", "anchorage": "AK",
    "omaha": "NE", "lincoln": "NE", "des moines": "IA", "cedar rapids": "IA", "milwaukee": "WI",
    "madison": "WI", "green bay": "WI", "memphis": "TN", "knoxville": "TN", "chattanooga": "TN",
    "louisville": "KY", "lexington": "KY", "new orleans": "LA", "baton rouge": "LA", "jacksonville": "FL",
    "tallahassee": "FL", "gainesville": "FL", "fort myers": "FL", "sarasota": "FL", "melbourne": "FL",
    "birmingham": "AL", "huntsville": "AL", "montgomery": "AL", "mobile": "AL", "little rock": "AR",
    "bentonville": "AR", "rogers": "AR", "fayetteville": "AR", "oklahoma city": "OK", "tulsa": "OK",
    "wichita": "KS", "cleveland": "OH", "akron": "OH", "dayton": "OH", "toledo": "OH",
    "grand rapids": "MI", "lansing": "MI", "kalamazoo": "MI", "buffalo": "NY", "rochester": "NY",
    "syracuse": "NY", "albany": "NY", "ithaca": "NY", "hartford": "CT", "new haven": "CT",
    "providence": "RI", "portsmouth": "NH", "nashua": "NH", "burlington": "VT", "richmond": "VA",
    "norfolk": "VA", "virginia beach": "VA", "charleston": "SC", "greenville": "SC", "columbia": "SC",
    "spartanburg": "SC", "savannah": "GA", "augusta": "GA", "fresno": "CA", "bakersfield": "CA",
    "santa barbara": "CA", "san luis obispo": "CA", "santa cruz": "CA", "riverside": "CA",
    "san bernardino": "CA", "palm springs": "CA", "stockton": "CA", "modesto": "CA", "reno": "NV",
    "spokane": "WA", "olympia": "WA", "vancouver": "WA", "eugene": "OR", "salem": "OR", "bend": "OR",
    "colorado springs": "CO", "fort collins": "CO", "cheyenne": "WY", "billings": "MT",
    "bozeman": "MT", "missoula": "MT", "sioux falls": "SD", "fargo": "ND", "bismarck": "ND",
    "harrisburg": "PA", "allentown": "PA", "lancaster": "PA", "scranton": "PA", "erie": "PA",
    "state college": "PA", "trenton": "NJ", "atlantic city": "NJ", "manchester": "NH",
    "portland": "OR", "rochester": "MN", "duluth": "MN", "st. cloud": "MN", "worcester": "MA",
    "springfield": "MA", "fort wayne": "IN", "evansville": "IN", "south bend": "IN",
    "bloomington": "IN", "kendallville": "IN", "hammond": "IN", "west lafayette": "IN",
    "champaign": "IL", "peoria": "IL", "rockford": "IL", "springfield": "IL", "moline": "IL",
    "jackson": "MS", "gulfport": "MS", "shreveport": "LA", "lafayette": "LA", "amarillo": "TX",
    "waco": "TX", "college station": "TX", "tyler": "TX", "beaumont": "TX", "brownsville": "TX",
    "mcallen": "TX", "laredo": "TX", "killeen": "TX", "abilene": "TX", "provo": "UT",
    "st. george": "UT", "logan": "UT", "boulder city": "NV", "flagstaff": "AZ", "yuma": "AZ",
    "kennedy space center": "FL", "cape canaveral": "FL", "titusville": "FL", "merritt island": "FL",
    "vandenberg": "CA", "mojave": "CA", "palmdale": "CA", "lancaster": "CA", "el dorado": "AR",
    "redstone arsenal": "AL", "oak ridge": "TN", "los alamos": "NM", "white sands": "NM",
    "groton": "CT", "newport news": "VA", "bath": "ME", "pascagoula": "MS", "marion": "IA",
    "wichita falls": "TX", "lake charles": "LA", "racine": "WI", "kenosha": "WI", "appleton": "WI",
    "oshkosh": "WI", "neenah": "WI", "lynn": "MA", "niskayuna": "NY", "loves park": "IL",
    "vandalia": "OH", "beavercreek": "OH", "bohemia": "NY", "schenectady": "NY", "mooresville": "NC",
    "greenville": "SC", "west palm": "FL", "peoria": "AZ", "san juan": "PR", "honolulu": "HI",
}

# Foreign cities: city -> ISO code. Only names not also common US cities.
FOREIGN_CITIES = {
    # India
    "bengaluru": "IN", "bangalore": "IN", "mumbai": "IN", "bombay": "IN", "pune": "IN", "hyderabad": "IN",
    "gurugram": "IN", "gurgaon": "IN", "noida": "IN", "new delhi": "IN", "delhi": "IN", "chennai": "IN",
    "kolkata": "IN", "ahmedabad": "IN", "jaipur": "IN", "kochi": "IN", "coimbatore": "IN",
    "thiruvananthapuram": "IN", "trivandrum": "IN", "indore": "IN", "chandigarh": "IN", "mohali": "IN",
    "vadodara": "IN", "nagpur": "IN", "lucknow": "IN", "bhubaneswar": "IN", "visakhapatnam": "IN",
    "mysuru": "IN", "mysore": "IN", "thane": "IN", "navi mumbai": "IN", "ghaziabad": "IN",
    "faridabad": "IN", "electronic city": "IN", "whitefield": "IN", "mumbai metropolitan region": "IN",
    # Canada
    "toronto": "CA", "montreal": "CA", "montréal": "CA", "ottawa": "CA", "calgary": "CA", "edmonton": "CA",
    "mississauga": "CA", "markham": "CA", "winnipeg": "CA", "quebec city": "CA", "halifax": "CA",
    "kitchener": "CA", "burnaby": "CA", "surrey": "CA", "oakville": "CA", "brampton": "CA",
    "saskatoon": "CA", "regina": "CA", "laval": "CA", "gatineau": "CA", "guelph": "CA",
    # UK / Ireland
    "edinburgh": "GB", "glasgow": "GB", "leeds": "GB", "belfast": "GB", "cardiff": "GB",
    "liverpool": "GB", "sheffield": "GB", "nottingham": "GB", "southampton": "GB", "milton keynes": "GB",
    "slough": "GB", "uxbridge": "GB", "maidenhead": "GB", "bracknell": "GB", "guildford": "GB",
    "cork": "IE", "galway": "IE", "limerick": "IE",
    # Europe
    "berlin": "DE", "munich": "DE", "münchen": "DE", "hamburg": "DE", "frankfurt": "DE",
    "cologne": "DE", "köln": "DE", "stuttgart": "DE", "düsseldorf": "DE", "dusseldorf": "DE",
    "amsterdam": "NL", "rotterdam": "NL", "eindhoven": "NL", "the hague": "NL", "utrecht": "NL",
    "brussels": "BE", "antwerp": "BE", "luxembourg": "LU", "zurich": "CH", "zürich": "CH", "geneva": "CH",
    "basel": "CH", "lausanne": "CH", "vienna, austria": "AT", "madrid": "ES", "barcelona": "ES",
    "lisbon": "PT", "porto": "PT", "milan": "IT", "milano": "IT", "turin": "IT", "stockholm": "SE",
    "gothenburg": "SE", "malmö": "SE", "copenhagen": "DK", "oslo": "NO", "helsinki": "FI",
    "warsaw": "PL", "krakow": "PL", "kraków": "PL", "wroclaw": "PL", "wrocław": "PL", "gdansk": "PL",
    "prague": "CZ", "brno": "CZ", "budapest": "HU", "bucharest": "RO", "cluj": "RO", "sofia": "BG",
    "belgrade": "RS", "zagreb": "HR", "vilnius": "LT", "riga": "LV", "tallinn": "EE", "kyiv": "UA",
    "kiev": "UA", "lviv": "UA", "istanbul": "TR", "ankara": "TR", "tel aviv": "IL", "herzliya": "IL",
    "haifa": "IL", "jerusalem": "IL", "petah tikva": "IL", "ra'anana": "IL", "raanana": "IL",
    # Asia / Pacific
    "singapore": "SG", "tokyo": "JP", "osaka": "JP", "yokohama": "JP", "seoul": "KR", "pangyo": "KR",
    "beijing": "CN", "shanghai": "CN", "shenzhen": "CN", "guangzhou": "CN", "hangzhou": "CN",
    "chengdu": "CN", "suzhou": "CN", "nanjing": "CN", "wuhan": "CN", "xi'an": "CN", "dalian": "CN",
    "hong kong": "HK", "taipei": "TW", "hsinchu": "TW", "taichung": "TW", "kaohsiung": "TW",
    "manila": "PH", "taguig": "PH", "makati": "PH", "quezon city": "PH", "cebu": "PH", "pasig": "PH",
    "bangkok": "TH", "jakarta": "ID", "kuala lumpur": "MY", "penang": "MY", "ho chi minh": "VN",
    "hanoi": "VN", "sydney": "AU", "brisbane, australia": "AU", "adelaide": "AU", "canberra": "AU",
    "perth": "AU", "auckland": "NZ", "wellington": "NZ", "christchurch": "NZ", "dubai": "AE", "abu dhabi": "AE",
    "riyadh": "SA", "jeddah": "SA", "doha": "QA", "karachi": "PK", "lahore": "PK", "islamabad": "PK",
    "dhaka": "BD", "colombo": "LK", "tbilisi": "GE", "yerevan": "AM",
    # Americas / Africa
    "mexico city": "MX", "ciudad de mexico": "MX", "guadalajara": "MX", "monterrey": "MX",
    "querétaro": "MX", "queretaro": "MX", "tijuana": "MX", "são paulo": "BR", "sao paulo": "BR",
    "rio de janeiro": "BR", "belo horizonte": "BR", "buenos aires": "AR", "bogota": "CO",
    "bogotá": "CO", "medellin": "CO", "medellín": "CO", "lima, peru": "PE", "santiago, chile": "CL",
    "heredia": "CR", "montevideo": "UY", "cape town": "ZA", "johannesburg": "ZA", "lagos": "NG",
    "nairobi": "KE", "cairo": "EG", "casablanca": "MA",
}

# Names used both in the US and abroad: no signal without a state or country.
AMBIGUOUS = {"cambridge", "dublin", "london", "paris", "birmingham", "manchester", "vancouver",
             "richmond", "hamilton", "kingston", "waterloo", "victoria", "athens", "rome", "valencia",
             "florence", "naples", "melbourne", "newcastle", "alexandria", "burlington", "durham",
             "lancaster", "reading", "bristol", "plymouth", "oxford", "windsor", "aurora", "ontario",
             "york", "worcester", "portsmouth", "lima", "salem", "dover", "leon", "bangor", "toledo",
             "san jose", "santiago", "cordoba", "brisbane", "concord", "georgetown", "vienna", "orange",
             "hanover", "kent", "venice", "lincoln", "bath", "norfolk", "guadalupe", "granada", "sydney",
             "barcelona", "frankfort", "berlin", "moscow", "warsaw", "delhi", "lebanon", "jordan", "panama city"}
# Cities we treat as US even though a namesake exists abroad (the US one is the employer town here).
US_DESPITE_NAMESAKE = {"san jose", "austin", "san francisco", "seattle", "chicago", "boston", "atlanta", "denver",
                       "los angeles", "new york", "houston", "dallas", "phoenix", "miami", "philadelphia",
                       "san diego", "san jose", "santa clara", "palo alto", "mountain view", "sunnyvale",
                       "menlo park", "redwood city", "san mateo", "foster city", "cupertino", "oakland",
                       "pittsburgh", "minneapolis", "nashville", "detroit", "raleigh", "charlotte",
                       "salt lake city", "las vegas", "sacramento", "baltimore", "tampa", "orlando",
                       "indianapolis", "cincinnati", "columbus", "kansas city", "st. louis", "irvine",
                       "costa mesa", "long beach", "hawthorne", "starbase", "bastrop", "evendale",
                       "boise", "nyc", "new york city", "brooklyn", "manhattan", "jersey city",
                       "bay area", "silicon valley", "washington dc", "washington d.c."}

COUNTRY_NAMES = {
    "india": "IN", "canada": "CA", "united kingdom": "GB", "uk": "GB", "u.k.": "GB", "england": "GB",
    "scotland": "GB", "wales": "GB", "northern ireland": "GB", "great britain": "GB", "britain": "GB",
    "ireland": "IE", "germany": "DE", "deutschland": "DE", "france": "FR", "spain": "ES", "portugal": "PT",
    "italy": "IT", "netherlands": "NL", "the netherlands": "NL", "holland": "NL", "belgium": "BE",
    "luxembourg": "LU", "switzerland": "CH", "austria": "AT", "sweden": "SE", "norway": "NO",
    "denmark": "DK", "finland": "FI", "iceland": "IS", "poland": "PL", "czech republic": "CZ",
    "czechia": "CZ", "slovakia": "SK", "hungary": "HU", "romania": "RO", "bulgaria": "BG", "serbia": "RS",
    "croatia": "HR", "slovenia": "SI", "greece": "GR", "cyprus": "CY", "malta": "MT", "estonia": "EE",
    "latvia": "LV", "lithuania": "LT", "ukraine": "UA", "belarus": "BY", "russia": "RU", "turkey": "TR",
    "türkiye": "TR", "israel": "IL", "united arab emirates": "AE", "uae": "AE", "saudi arabia": "SA",
    "ksa": "SA", "qatar": "QA", "kuwait": "KW", "bahrain": "BH", "oman": "OM", "egypt": "EG",
    "morocco": "MA", "nigeria": "NG", "kenya": "KE", "south africa": "ZA", "ghana": "GH",
    "singapore": "SG", "japan": "JP", "south korea": "KR", "korea": "KR", "republic of korea": "KR",
    "china": "CN", "hong kong": "HK", "hong kong sar": "HK", "taiwan": "TW", "philippines": "PH",
    "thailand": "TH", "vietnam": "VN", "viet nam": "VN", "indonesia": "ID", "malaysia": "MY",
    "australia": "AU", "new zealand": "NZ", "pakistan": "PK", "bangladesh": "BD", "sri lanka": "LK",
    "nepal": "NP", "mexico": "MX", "méxico": "MX", "brazil": "BR", "brasil": "BR", "argentina": "AR",
    "chile": "CL", "colombia": "CO", "peru": "PE", "uruguay": "UY", "costa rica": "CR",
    "guatemala": "GT", "panama": "PA", "dominican republic": "DO", "jamaica": "JM", "ecuador": "EC",
    "venezuela": "VE", "bolivia": "BO", "paraguay": "PY", "armenia": "AM", "kazakhstan": "KZ",
    "jordan": "JO", "lebanon": "LB",
    # regions that exclude the US
    "emea": "EU", "europe": "EU", "apac": "AP", "asia": "AP", "asia pacific": "AP", "latam": "LA",
    "latin america": "LA", "south america": "LA", "central america": "LA", "middle east": "ME",
    "africa": "AF", "anz": "AU", "dach": "DE", "nordics": "EU", "benelux": "EU", "uk&i": "GB",
}
# ISO codes written as a leading token by Workday tenants ("IND-Bangalore", "CAN, ON, Mississauga").
FOREIGN_CODES = {"IND": "IN", "CAN": "CA", "GBR": "GB", "UK": "GB", "GB": "GB", "IRL": "IE", "IE": "IE",
                 "DEU": "DE", "FRA": "FR", "FR": "FR", "ESP": "ES", "ES": "ES", "ITA": "IT", "IT": "IT",
                 "NLD": "NL", "NL": "NL", "CHE": "CH", "CH": "CH", "SWE": "SE", "SE": "SE", "POL": "PL",
                 "PL": "PL", "MEX": "MX", "MX": "MX", "BRA": "BR", "BR": "BR", "CHN": "CN", "CN": "CN",
                 "JPN": "JP", "JP": "JP", "KOR": "KR", "KR": "KR", "TWN": "TW", "TW": "TW", "HKG": "HK",
                 "HK": "HK", "SGP": "SG", "SG": "SG", "AUS": "AU", "AU": "AU", "NZL": "NZ", "NZ": "NZ",
                 "PHL": "PH", "PH": "PH", "ISR": "IL", "CRI": "CR", "CR": "CR", "ARE": "AE", "AE": "AE",
                 "PRT": "PT", "PT": "PT", "BEL": "BE", "BE": "BE", "AUT": "AT", "AT": "AT", "DNK": "DK",
                 "DK": "DK", "NOR": "NO", "NO": "NO", "FIN": "FI", "FI": "FI", "CZE": "CZ", "CZ": "CZ",
                 "ROU": "RO", "RO": "RO", "HUN": "HU", "HU": "HU", "MYS": "MY", "MY": "MY", "THA": "TH",
                 "TH": "TH", "VNM": "VN", "VN": "VN", "ZAF": "ZA", "ZA": "ZA", "ARG": "AR", "COL": "CO",
                 "CHL": "CL", "CL": "CL", "PER": "PE", "TUR": "TR", "TR": "TR", "SAU": "SA", "EGY": "EG",
                 "IDN": "ID", "MAR": "MA", "GRC": "GR", "GR": "GR", "UKR": "UA", "UA": "UA", "LTU": "LT",
                 "LT": "LT", "BGR": "BG", "BG": "BG", "SRB": "RS", "RS": "RS", "HRV": "HR", "HR": "HR",
                 "SVK": "SK", "EST": "EE", "EE": "EE", "LVA": "LV", "LV": "LV", "PAK": "PK", "PK": "PK",
                 "LKA": "LK", "LK": "LK", "BGD": "BD", "BD": "BD", "DOM": "DO", "GTM": "GT", "URY": "UY",
                 "UY": "UY", "QAT": "QA", "QA": "QA", "KEN": "KE", "KE": "KE", "NGA": "NG", "NG": "NG",
                 "LUX": "LU", "LU": "LU", "ISL": "IS", "CYP": "CY", "MLT": "MT", "IN": "IN"}
# Region names and codes that place a city outside the US.
FOREIGN_REGIONS = {
    "ontario": "CA", "quebec": "CA", "québec": "CA", "british columbia": "CA", "alberta": "CA",
    "manitoba": "CA", "saskatchewan": "CA", "nova scotia": "CA", "new brunswick": "CA",
    "newfoundland": "CA", "prince edward island": "CA", "karnataka": "IN", "maharashtra": "IN",
    "telangana": "IN", "haryana": "IN", "tamil nadu": "IN", "uttar pradesh": "IN", "west bengal": "IN",
    "gujarat": "IN", "kerala": "IN", "andhra pradesh": "IN", "rajasthan": "IN", "punjab": "IN",
    "new south wales": "AU", "queensland": "AU", "bavaria": "DE", "bayern": "DE", "catalonia": "ES",
    "île-de-france": "FR", "ile-de-france": "FR", "lombardy": "IT", "attica": "GR", "metro manila": "PH",
    "national capital region": "PH", "guangdong": "CN", "gyeonggi": "KR", "county dublin": "IE",
    "co. dublin": "IE", "county cork": "IE", "greater london": "GB",
}
REGION_CODES = {"ON": "CA", "QC": "CA", "BC": "CA", "AB": "CA", "MB": "CA", "SK": "CA", "NS": "CA",
                "NB": "CA", "NL": "CA", "PE": "CA", "NSW": "AU", "VIC": "AU", "QLD": "AU", "TAS": "AU",
                "ACT": "AU", "KA": "IN", "MH": "IN", "TS": "IN", "HR": "IN", "UP": "IN", "DL": "IN"}
# State codes a foreign country's own regions also use ("Perth, WA", "Chennai, TN", "Toronto, CA").
CODE_COLLISIONS = {"CA": {"CA"}, "IN": {"IN", "TN", "AP", "WB", "GA"}, "AU": {"WA", "SA", "NT"},
                   "DE": {"DE"}, "IL": {"IL"}, "CO": {"CO"}, "AR": {"AR"}, "PA": {"PA"}, "MA": {"MA"},
                   "ID": {"ID"}, "MT": {"MT"}, "MX": {"MX", "AL"}, "BR": {"SC", "SP", "MG", "PR"}}

REMOTE_WORDS = re.compile(r"\b(remote|remotely|distributed|anywhere|worldwide|global|globally|work from home|"
                          r"wfh|telecommute|virtual|home[- ]based|flexible|nationwide|fully)\b")
FILLER = re.compile(r"\b(hybrid|on[- ]?site|onsite|in[- ]office|office|hq|headquarters|main site|campus|"
                    r"location|locations|multiple|various|other|select|zone|\d+|or|and|in|of|the|based|any|"
                    r"time|timezone|time zones?|est|pst|cst|mst|et|pt|ct|mt|job|requisitions|only|preferred|"
                    r"opportunity|position|not specified|tbd|n/a|na)\b")
_SPLIT = re.compile(r"\s*(?:;|\||•|·|\n|\s/\s|/(?=\s*[A-Z][a-z])|\s+or\s+|\s+&\s+(?=[A-Z]))\s*")


def _fold(text):
    """Lowercase, accents folded ("Karnātaka" -> "karnataka", "Zürich" kept as "zurich")."""
    text = unicodedata.normalize("NFKD", text or "")
    return "".join(c for c in text if not unicodedata.combining(c)).lower()


def _rx(words):
    words = sorted({_fold(w) for w in words}, key=len, reverse=True)
    return re.compile(r"(?<![a-z0-9])(" + "|".join(re.escape(w) for w in words) + r")(?![a-z0-9])")


METRO_CITIES = {}
for _slug, _name, _cities in METROS:
    for _city, _st in _cities:
        METRO_CITIES.setdefault(_fold(_city), []).append((_st, _slug))
US_CITY_STATES = {}
for _city, _pairs in METRO_CITIES.items():
    US_CITY_STATES[_city] = sorted({st for st, _ in _pairs})
for _city, _st in OTHER_US_CITIES.items():
    US_CITY_STATES.setdefault(_fold(_city), [])
    if _st not in US_CITY_STATES[_fold(_city)]:
        US_CITY_STATES[_fold(_city)].append(_st)
_AMBIG = {_fold(c) for c in AMBIGUOUS} - {_fold(c) for c in US_DESPITE_NAMESAKE}
_FOREIGN_FOLDED = {_fold(k): v for k, v in FOREIGN_CITIES.items() if _fold(k) not in _AMBIG}

_US_CITY_RX = _rx(US_CITY_STATES)
_FOREIGN_CITY_RX = _rx(_FOREIGN_FOLDED)
COUNTRY_NAMES = {_fold(k): v for k, v in COUNTRY_NAMES.items()}
_COUNTRY_RX = _rx(COUNTRY_NAMES)
FOREIGN_REGIONS = {_fold(k): v for k, v in FOREIGN_REGIONS.items()}
_FOREIGN_REGION_RX = _rx(FOREIGN_REGIONS)
_STATE_NAME_RX = _rx(list(STATE_BY_NAME) + ["washington dc", "washington d.c.", "district of columbia"])
_US_WORDS = re.compile(r"(?<![a-z])(united states of america|united states|u\.s\.a\.?|u\.s\.|usa|"
                       r"north america|namer|americas|amer)(?![a-z])")
_US_TOKEN = re.compile(r"(?<![A-Za-z])(US|USA|Us)(?![A-Za-z])|(?<![A-Za-z])US([A-Z]{2})(?![A-Za-z])")
_CODE_RX = re.compile(r"(?:^|[,\-–—(]|\s-\s|\b(?:US|USA)[\s,\-]+)\s*([A-Z]{2,3})(?=\s*(?:$|[,\-–—)(]|\s+\d|\s+[A-Z]|\s+-))")
_TAIL_CODE = re.compile(r"[a-z.]\s+([A-Z]{2})\s*$")       # "Durham NC"
_TAIL_ISO3 = re.compile(r",\s*([A-Z]{3})\s*$")          # "Tainan,TWN"
_LEAD_CODE = re.compile(r"^\s*([A-Z]{2,3})(?:\s*[,\-–]\s*|\s+)(?=\S)")
_ZIP_RX = re.compile(r"\b([A-Z]{2})\s+\d{5}(?:-\d{4})?\b")
_DC_RX = re.compile(r"(?<![a-z])(washington,?\s*d\.?\s*c\.?|d\.c\.|district of columbia)(?![a-z])")


def _part_signals(part):
    """(us_strength, foreign_strength, foreign_codes, us_states, us_cities, remote_only) for one location part."""
    raw = part.strip()
    low = _fold(raw)
    us, foreign, codes, states, cities = 0, 0, set(), set(), []

    # Explicit countries and regions.
    m_country = [m.group(1) for m in _COUNTRY_RX.finditer(low)]
    # "new mexico", "new jersey", "south jordan", "la canada": a US place, not the country.
    m_country = [c for c in m_country if not re.search(r"(new|south|west|la)\s+" + re.escape(c), low)]
    if re.search(r"\b(?:new south wales)\b", low):
        m_country = [c for c in m_country if c != "wales"]
    for c in m_country:
        foreign, codes = 3, codes | {COUNTRY_NAMES[c]}
    if _US_WORDS.search(low.replace("latin america", "").replace("south america", "")
                        .replace("central america", "")):
        us = 3
    for m in _US_TOKEN.finditer(raw):
        if m.group(2):  # "USCA"
            if m.group(2) in US_STATES:
                us, states = 3, states | {m.group(2)}
        else:
            us = 3
    lead = _LEAD_CODE.match(raw)
    if lead and lead.group(1) in FOREIGN_CODES and lead.group(1) not in US_STATES and lead.group(1) != "US":
        foreign, codes = 3, codes | {FOREIGN_CODES[lead.group(1)]}

    # Cities.
    fcities = [m.group(1) for m in _FOREIGN_CITY_RX.finditer(low)]
    fcountries = {_FOREIGN_FOLDED[c] for c in fcities}
    ucities = [m.group(1) for m in _US_CITY_RX.finditer(low)]
    # "New York" is both a city and a state; "Washington" is handled as a state below.
    ucities = [c for c in ucities if c not in _AMBIG]
    # "Rochester, New York": "New York" is the state there, not the city.
    if "new york" in ucities and len(ucities) > 1 and not re.search(r"new york city|^\s*new york\b", low):
        ucities.remove("new york")
    if fcities:
        foreign = max(foreign, 1)
        codes |= fcountries

    # Foreign regions ("Ontario", "Karnataka", "Toronto, ON").
    for m in _FOREIGN_REGION_RX.finditer(low):
        foreign, codes = max(foreign, 2), codes | {FOREIGN_REGIONS.get(m.group(1), "XX")}

    # US states by code: "Austin, TX", "US-CA-San Jose", "Princeton - NJ - US", "IN 46204".
    collisions = set().union(*(CODE_COLLISIONS.get(c, set()) for c in fcountries)) if fcountries else set()
    tail3 = _TAIL_ISO3.search(raw)
    if tail3 and tail3.group(1) in FOREIGN_CODES:
        foreign, codes = 3, codes | {FOREIGN_CODES[tail3.group(1)]}
    for m in list(_CODE_RX.finditer(raw)) + list(_ZIP_RX.finditer(raw)) + list(_TAIL_CODE.finditer(raw)):
        code = m.group(1)
        if code in REGION_CODES and code not in US_STATES:
            foreign, codes = max(foreign, 2), codes | {REGION_CODES[code]}
        elif code in US_STATES and code not in collisions:
            if code == "CA" and ("CA" in codes or re.search(r"\b(canada|ontario|quebec|british columbia|alberta)\b", low)):
                continue
            us, states = max(us, 2), states | {code}
    # US states by name.
    for m in _STATE_NAME_RX.finditer(low):
        name = m.group(1)
        if low[m.end():m.end() + 5] == " city" and name != "new york":  # "Kansas City", "Iowa City"
            continue
        if name in ("washington dc", "washington d.c.", "district of columbia"):
            us, states = max(us, 2), states | {"DC"}
            continue
        if name == "washington" and _DC_RX.search(low):
            continue
        if name == "california" and low[max(0, m.start() - 5):m.start()] == "baja ":  # Mexico's Baja California
            foreign, codes = max(foreign, 3), codes | {"MX"}
            continue
        # A spelled-out state beats a same-strength foreign region: "Ontario, California" is in the US.
        strength = 1 if name in WEAK_STATE_NAMES else 2.5
        if name == "georgia" and ("GE" in codes or "tbilisi" in low):
            continue
        us, states = max(us, strength), states | {STATE_BY_NAME[name]}
    if _DC_RX.search(low):
        us, states = max(us, 2), states | {"DC"}
    if ucities:
        us = max(us, 1)
        cities = ucities

    stripped = _COUNTRY_RX.sub(" ", REMOTE_WORDS.sub(" ", low))
    stripped = re.sub(r"[^a-z]+", " ", FILLER.sub(" ", stripped)).strip()
    remote_only = bool(REMOTE_WORDS.search(low)) and not stripped and not us and not foreign
    return us, foreign, codes, states, cities, remote_only


def parts(location):
    return [p for p in _SPLIT.split(location or "") if p and p.strip()]


def part_is_us(part):
    """'us', 'foreign', 'remote' (no place), or 'unknown' for one location part."""
    us, foreign, _, _, _, remote_only = _part_signals(part)
    if remote_only:
        return "remote"
    if us and (us > foreign or (us == 3 and foreign == 3)):
        return "us"
    if foreign and foreign >= us:
        return "foreign"
    return "unknown"


UNSPECIFIED = re.compile(r"^\s*(\d+\s+locations?|location not specified|multiple locations|various locations|"
                         r"any location|all locations|hybrid|on-?site|in[- ]office|tbd|n/?a|)\s*$", re.I)


def classify(texts, countries=(), search_us=False, us_employer=True):
    """(is_us, reason) for a job.

    texts: location strings (board location, office names, secondary locations).
    countries: structured country values from the source (ISO codes or names).
    search_us: the source was queried for US jobs only (Amazon country=USA, a Workday US facet);
        trusted only when the location text and countries name no other country.
    us_employer: a plain "Remote" with no country is kept only for US employers.
    """
    codes = [_country_code(c) for c in countries if c]
    if "US" in codes:
        return True, "structured"
    verdicts = [part_is_us(p) for t in texts for p in parts(t) if not UNSPECIFIED.match(p)]
    if "us" in verdicts:
        return True, "text"
    if codes:
        return False, "structured-foreign"
    # A US-only search is trusted unless a location part names another country (by name or ISO code) with no US hint
    # at all: Amazon's country=USA filter still returns "Bengaluru, Karnataka, IND", while a
    # Workday US facet's "Holland, MI" or "Lebanon, PA" must stay.
    if search_us:
        clearly_foreign = any(_part_signals(p)[1] >= 3 and not _part_signals(p)[0]
                              for t in texts for p in parts(t) if not UNSPECIFIED.match(p))
        return (False, "text-foreign") if clearly_foreign else (True, "search-filter")
    if "foreign" in verdicts:
        return False, "text-foreign"
    # Remote plus nothing that names a place ("Remote" + an office called "Kickstarter General").
    if "remote" in verdicts:
        return (True, "remote-us-employer") if us_employer else (False, "remote-unspecified")
    return False, "unknown"


def _country_code(value):
    v = str(value).strip()
    if v.upper() in ("US", "USA", "UNITED STATES", "UNITED STATES OF AMERICA", "U.S.", "U.S.A."):
        return "US"
    if len(v) == 2 and v.isalpha():
        return v.upper()
    if v.upper() in FOREIGN_CODES:
        return FOREIGN_CODES[v.upper()]
    return COUNTRY_NAMES.get(_fold(v), "XX")


# ── State and metro tags for US jobs ────────────────────────────────

def tags(location):
    """Sorted state codes and metro slugs a US location names: ["ca", "san-francisco"].

    Parts that name a foreign place are skipped. "remote" is added for remote parts.
    """
    out = set()
    for part in parts(location):
        us, foreign, _, states, cities, remote_only = _part_signals(part)
        if remote_only or REMOTE_WORDS.search(_fold(part)):
            out.add("remote")
        if not us or (foreign > us and not (us == 3 and foreign == 3)):
            continue
        explicit = set(states)
        for city in cities:
            options = METRO_CITIES.get(city, [])
            known = US_CITY_STATES.get(city, [])
            # A city in several states needs the state to pick one ("Arlington, TX" vs "Arlington, VA").
            # An explicit state wins over a town's usual state ("Marion, North Carolina").
            pick = [st for st in known if st in states] if explicit else (known if len(known) == 1 else [])
            for st in pick:
                states = states | {st}
                out.update(slug for s, slug in options if s == st)
        # Ambiguous names resolved by their state ("Cambridge, MA", "Dublin, CA", "Arlington, VA").
        low = _fold(part)
        for name in _AMBIG:
            if re.search(r"(?<![a-z])" + re.escape(name) + r"(?![a-z])", low):
                for st, slug in METRO_CITIES.get(name, []):
                    if st in states:
                        out.add(slug)
        if "DC" in states:
            out.add("washington-dc")
        out.update(s.lower() for s in states)
    return sorted(out)


STATE_SLUGS = {code: re.sub(r"[^a-z]+", "-", name.lower()).strip("-") for code, name in US_STATES.items()}
STATE_SLUGS["DC"] = "washington-dc-state"  # never a page: the metro page covers DC


_NOT_LOCALITY = re.compile(r"^(remote|hybrid|on-?site|in[- ]office|usa?|u\.s\.a?\.?|united states( of america)?|"
                           r"america|north america|\d+|hq|field|virtual|nationwide|anywhere)$", re.I)


def places(location, limit=5):
    """[(locality, state code)] for the US parts of a location, for JobPosting addresses.

    "Austin, TX; Remote - US" -> [("Austin", "TX")]. A part naming only a state gives
    (None, "CA"); a part naming only the country gives nothing.
    """
    out = []
    for part in parts(location):
        us, foreign, _, states, cities, remote_only = _part_signals(part)
        if remote_only or not us or (foreign > us and not (us == 3 and foreign == 3)):
            continue
        state = sorted(states)[0] if len(states) == 1 else None
        if not state and cities:
            known = US_CITY_STATES.get(cities[0], [])
            state = known[0] if len(known) == 1 else None
        segs = [s.strip(" )") for s in re.split(r",|\s+-\s+|\s*\(", part) if s.strip(" )")]
        segs = [s for s in segs if not _NOT_LOCALITY.match(s) and s.upper() not in US_STATES
                and _fold(s) not in STATE_BY_NAME and not re.match(r"^(US|USA)[\s-]", s)]
        locality = segs[0] if segs else None
        if cities and (not locality or _fold(locality) not in (cities[0],)):
            locality = next((s for s in segs if _fold(s) in cities), None) or cities[0].title()
        if locality and _fold(locality) in STATE_BY_NAME and _fold(locality) not in cities:
            locality = None
        if state == "DC" and not locality:
            locality = "Washington"
        if locality and locality.isupper() and len(locality) > 3:
            locality = locality.title()
        if (locality, state) != (None, None) and (locality, state) not in out:
            out.append((locality, state))
        if len(out) >= limit:
            break
    return out
