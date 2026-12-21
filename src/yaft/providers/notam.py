"""Active NOTAMs from the FAA NOTAM API (needs a free client id/secret).

The FAA is migrating to its NOTAM Management Service (NMS). This talks to the
v1 NOTAM API; another backend can be added with the same `fetch()` shape.
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass

from .http import Http


@dataclass
class Notam:
    number: str  # e.g. "12/034"
    text: str
    start: dt.datetime | None
    end: dt.datetime | None  # None = permanent / estimated


def _parse_time(v):
    if not v or v in ("PERM",):
        return None
    try:
        return dt.datetime.fromisoformat(v.replace("Z", "+00:00"))
    except ValueError:
        return None


class FaaNotams:
    def __init__(self, http: Http, url: str, client_id: str, client_secret: str):
        self.http = http
        self.url = url
        self.headers = {"client_id": client_id, "client_secret": client_secret}

    def fetch(self, icao: str, now: dt.datetime | None = None) -> list[Notam]:
        """NOTAMs in effect at `now` (default: the current time)."""
        res = self.http.get(self.url, ttl=1800, headers=self.headers, fixture=f"notams_{icao}",
                            params={"icaoLocation": icao, "pageSize": 100, "sortBy": "effectiveStartDate",
                                    "sortOrder": "Desc"})
        out = []
        now = now or dt.datetime.now(dt.timezone.utc)
        for item in res.data.get("items", []):
            n = item.get("properties", {}).get("coreNOTAMData", {}).get("notam", {})
            text = (n.get("text") or n.get("icaoMessage") or "").strip()
            if not text:
                continue
            start, end = _parse_time(n.get("effectiveStart")), _parse_time(n.get("effectiveEnd"))
            if start and start > now:
                continue  # not active yet
            if end and end < now:
                continue
            out.append(Notam(n.get("number", ""), " ".join(text.split()), start, end))
        return out
