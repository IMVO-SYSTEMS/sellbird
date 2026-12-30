"""Run a small OpenStreetMap-only discovery batch from the Sellbird repo root."""
import asyncio
import sys

from sellbird.collectors.discover import (
    DiscoveryQuery, PROVIDERS, resolve_coordinates, run_discovery,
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


async def main(city):
    config = load_config()
    state = StateManager()
    await state.init_db()
    if not await state.get_setting("sending_paused"):
        raise SystemExit("Pause email first with sellbird sending pause")
    provider = PROVIDERS["osm"]
    # Local override for this process only. Keep the trained ICP unchanged.
    original = provider.TAG_MAP
    provider.TAG_MAP = CATEGORIES
    try:
        queries = [DiscoveryQuery(term=term, location=city, limit=6)
                   for term in CATEGORIES]
        queries = await resolve_coordinates(state, queries, radius_km=12)
        if any(not q.coordinate for q in queries):
            raise SystemExit("Could not locate the city. Check the spelling or connection.")
        preview = await run_discovery(state, config, "osm", queries,
                                      max_spend=0, dry_run=True)
        if preview.estimated_cost != 0:
            raise SystemExit("Nonzero estimate. No discovery started.")
        print(f"OpenStreetMap | {city} | 5 searches | $0 cap", flush=True)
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
        provider.TAG_MAP = original


if __name__ == "__main__":
    if len(sys.argv) != 2 or not sys.argv[1].strip():
        raise SystemExit('Usage: python scripts/free_places.py "City, Country"')
    asyncio.run(main(sys.argv[1].strip()))
