import time
import urllib.robotparser
from dataclasses import dataclass, field, asdict
from urllib.parse import urlparse

import requests

from .. import config


@dataclass
class Listing:
    source: str
    source_id: str
    url: str
    title: str = ""
    property_type: str = ""
    city: str = ""
    lat: float = None
    lon: float = None
    area_m2: float = None      # površina objekta
    land_m2: float = None      # zemljišče
    year_built: int = None
    price: float = None        # oglaševana / izklicna cena
    estimated_price: float = None  # ocenjena vrednost (dražbe)
    seller: str = ""
    description: str = ""
    is_forced_sale: bool = False
    sale_round: int = None     # zaporedna prodaja (2., 3. dražba ...)
    auction_date: str = None
    share: str = None          # solastniški delež, npr. "1/1"
    extra: dict = field(default_factory=dict)

    def as_dict(self):
        return asdict(self)


@dataclass
class CollectResult:
    source: str
    listings: list
    complete: bool          # True = zajeli smo celoten nabor -> lahko označimo umaknjene
    error: str = None


class Collector:
    name = "base"

    def __init__(self, session=None, delay=None):
        self.session = session or requests.Session()
        self.session.headers.setdefault("User-Agent", config.USER_AGENT)
        self.session.headers.setdefault("Accept-Language", "sl-SI,sl;q=0.9,en;q=0.8")
        self.delay = config.REQUEST_DELAY if delay is None else delay
        self._robots = {}
        self._last = 0.0

    def polite_wait(self):
        dt = time.monotonic() - self._last
        if dt < self.delay:
            time.sleep(self.delay - dt)
        self._last = time.monotonic()

    def allowed(self, url):
        """Upošteva robots.txt; če ga ni mogoče prebrati, dovoli."""
        host = "{0.scheme}://{0.netloc}".format(urlparse(url))
        if host not in self._robots:
            rp = urllib.robotparser.RobotFileParser()
            try:
                r = self.session.get(host + "/robots.txt", timeout=20)
                rp.parse(r.text.splitlines() if r.status_code == 200 else [])
            except requests.RequestException:
                rp.parse([])
            self._robots[host] = rp
        return self._robots[host].can_fetch(self.session.headers["User-Agent"], url)

    def collect(self) -> CollectResult:
        raise NotImplementedError


class Blocked(Exception):
    """Portal je zavrnil dostop (403/429) – ustavimo zajem tega vira."""
