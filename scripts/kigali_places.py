"""Run a small OpenStreetMap-only discovery batch from the Sellbird repo root."""
import asyncio
from pathlib import Path
import shutil
import urllib.request
import tempfile

from sellbird.collectors.discover import (
    DiscoveryQuery, PROVIDERS, OpenStreetMap, Business, normalize_domain, is_junk, run_discovery,
)
from sellbird.config import load_config
from sellbird.state import StateManager

# These are mapped premises, not evidence of a development project or ownership.
CATEGORIES = {
    "hotel": ["tourism=hotel", "tourism=guest_house"],
    "property office": ["office=estate_agent", "office=property_management"],
    "education": ["amenity=school", "amenity=college", "amenity=university"],
    "contractor": ["office=construction_company", "craft=builder"],
    "restaurant": ["amenity=restaurant"],
}


def places(path):
    import osmium as osm
    import math
    tags = {tuple(tag.split("=")): group for group, values in CATEGORIES.items()
            for tag in values}
    rows = {key: [] for key in CATEGORIES}
    stream = (osm.FileProcessor(str(path), osm.osm.NODE | osm.osm.WAY)
              .with_locations("sparse_mem_array")
              .with_filter(osm.filter.TagFilter(*tags)))
    for obj in stream:
        t = dict(obj.tags)
        name = t.get("name", "").strip()
        if not name:
            continue
        if obj.is_node():
            lat, lon = obj.location.lat, obj.location.lon
            kind = "node"
        else:
            pts = [(n.lat, n.lon) for n in obj.nodes if n.location.valid()]
            if not pts:
                continue
            lat, lon = [sum(v)/len(v) for v in zip(*pts)]
            kind = "way"
        distance = 111.2 * math.hypot(lat + 1.95, (lon - 30.06)*math.cos(math.radians(1.95)))
        if distance > 12:
            continue
        group = next(tags[p] for p in t.items() if p in tags)
        site = (t.get("website") or t.get("contact:website") or "").strip()
        if site and "://" not in site:
            site = "https://" + site
        domain = normalize_domain(site)
        if domain.endswith(".business.site") or domain == "ftyrrdb5d.com":
            site = domain = ""
        if not site.startswith(("http://", "https://")) or is_junk(domain):
            domain = site = ""
        if is_junk(domain, name):
            continue
        phone = t.get("phone") or t.get("contact:phone") or ""
        biz = Business(name=name, category=group, location="Kigali area, Rwanda",
                       website=site, domain=domain, phone=phone, has_website=bool(site),
                       external_id=f"osm:{kind}/{obj.id}", provider="osm",
                       source_url=f"https://www.openstreetmap.org/{kind}/{obj.id}")
        rows[group].append((distance, biz))
    seen = set()
    for group, items in rows.items():
        selected = []
        for dist, b in sorted(items, key=lambda x: (not bool(x[1].domain), not bool(x[1].phone), x[0])):
            if not b.identity() or b.identity() in seen or b.name.casefold() in seen:
                continue
            seen.update([b.identity(), b.name.casefold()])
            selected.append(b)
            if len(selected) == 6:
                break
        rows[group] = selected
    return rows


class LocalMap(OpenStreetMap):
    needs_coordinates = False

    def __init__(self, rows):
        super().__init__()
        self.rows = rows

    async def fetch(self, client, env, query):
        return self.rows[query.term][:query.limit]


async def main():
    city = "Kigali, Rwanda"
    config = load_config()
    state = StateManager()
    await state.init_db()
    if not await state.get_setting("sending_paused"):
        raise SystemExit("Pause email first with sellbird sending pause")
    url = "https://download.geofabrik.de/africa/rwanda/rwanda-latest.osm.pbf"
    print("Downloading Rwanda map from Geofabrik (~67 MB), © OpenStreetMap contributors, ODbL", flush=True)
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "rwanda.osm.pbf"
        with urllib.request.urlopen(url, timeout=120) as src, path.open("wb") as dest:
            shutil.copyfileobj(src, dest)
        rows = places(path)
    for name, group in rows.items():
        print(f"{name}: {len(group)} selected")
    original = PROVIDERS["osm"]
    PROVIDERS["osm"] = LocalMap(rows)
    try:
        queries = [DiscoveryQuery(term=term, location=city, limit=6)
                   for term in CATEGORIES]
        preview = await run_discovery(state, config, "osm", queries,
                                      max_spend=0, dry_run=True)
        if preview.estimated_cost != 0:
            raise SystemExit("Nonzero estimate. No discovery started.")
        print(f"OpenStreetMap | {city} | 5 local categories | $0 cap", flush=True)
        result = await run_discovery(state, config, "osm", queries, max_spend=0)
        print(f"Queries succeeded: {result.queries_succeeded}/5")
        print(f"Found: {result.found} | New companies: {result.new_companies} | "
              f"Known: {result.known_companies} | Cost: ${result.actual_cost:.4f}")
        for error in result.errors:
            print(error)
        if result.stopped:
            print("Stopped:", result.stopped)
        if not result.queries_succeeded or not result.found:
            raise SystemExit(1)
    finally:
        PROVIDERS["osm"] = original


if __name__ == "__main__":
    asyncio.run(main())
