"""Load and check static source configuration, then optionally print the registry.

Input is sources.json, or a JSON list at an explicitly supplied path.
Output is a dictionary keyed by source_key. The offline SSC adapter uses it.
URL syntax checks do not make network requests or verify publisher ownership.
"""

import argparse  # Handle the optional enabled-only CLI filter.
import json  # Read the registry without a third-party package.
import re  # Check identifiers and country codes.
from datetime import date  # Validate the recorded verification date.
from ipaddress import IPv6Address  # Distinguish valid IPv6 literals from malformed hosts.
from pathlib import Path  # Locate the registry alongside this module.
from urllib.parse import urlsplit  # Inspect a URL without requesting it.
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError  # Check IANA timezone identifiers.

REGISTRY_PATH = Path(__file__).with_name("sources.json")
SOURCE_TYPES = {"offline_snapshot", "html_listing", "json_feed"}
GOVERNMENT_TYPES = {"central", "state", "local", "public_sector", "other"}
INTERVALS = {24, 48, 72}
VERIFICATION_STATUSES = {"unverified", "official_urls_verified"}
KEY_PATTERN = re.compile(r"[a-z][a-z0-9_-]*")
HOST_LABEL = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", re.IGNORECASE)
OPTIONAL_FIELDS = {"department_name", "region", "verified_on", "notes", "preferred_local_time"}
REQUIRED_FIELDS = {
    "source_key", "publisher_name", "government_type", "country_code", "homepage_url",
    "listing_url", "source_type", "adapter_key", "collection_interval_hours", "timezone",
    "enabled", "verification_status",
}


def require_text(value, field):
    """Reject missing or blank strings with a field-specific message."""
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field} must be nonblank text")


def validate_url(value, field):
    """Require an absolute HTTP(S) URL without credentials or raw whitespace."""
    require_text(value, field)
    if any(character.isspace() or ord(character) < 32 or ord(character) == 127 for character in value):
        raise ValueError(f"{field} must encode spaces and omit control characters")
    if "\\" in value or re.search(r"%(?![0-9A-Fa-f]{2})", value):
        raise ValueError(f"{field} contains an invalid URL escape")
    try:
        parts = urlsplit(value)  # A scheme alone is insufficient. A host must also be present.
        port = parts.port  # Accessing the port rejects invalid or out-of-range values.
    except ValueError as error:
        raise ValueError(f"{field} is not a valid HTTP(S) URL") from error
    if (
        parts.scheme not in {"http", "https"} or not parts.hostname
        or parts.username is not None or parts.password is not None or port == 0
        or "%" in parts.hostname
    ):
        raise ValueError(f"{field} must be an absolute HTTP(S) URL without credentials")
    try:
        if ":" in parts.hostname:
            IPv6Address(parts.hostname)  # Accept bracketed IPv6 when the URL parser recognizes it.
        else:
            host = parts.hostname.encode("idna").decode("ascii").removesuffix(".")
            if len(host) > 253 or not all(HOST_LABEL.fullmatch(label) for label in host.split(".")):
                raise ValueError("invalid DNS host")
    except (UnicodeError, ValueError) as error:
        raise ValueError(f"{field} must contain a valid hostname") from error


def validate_date(value, field):
    """Accept only real calendar dates written as YYYY-MM-DD."""
    require_text(value, field)
    try:
        parsed = date.fromisoformat(value)  # Reject impossible dates.
    except ValueError as error:
        raise ValueError(f"{field} must be a YYYY-MM-DD date") from error
    if parsed.isoformat() != value:  # The parser also supports compact and week-date formats.
        raise ValueError(f"{field} must be a YYYY-MM-DD date")


def validate_source(source):
    """Check one configuration entry and report a readable field error."""
    if not isinstance(source, dict):
        raise ValueError("source entry must be an object")
    missing_fields = REQUIRED_FIELDS - source.keys()
    if missing_fields:
        raise ValueError(f"missing fields: {', '.join(sorted(missing_fields))}")
    unknown_fields = source.keys() - REQUIRED_FIELDS - OPTIONAL_FIELDS
    if unknown_fields:
        raise ValueError(f"unknown fields: {', '.join(sorted(unknown_fields))}")

    for field in ("source_key", "adapter_key"):
        require_text(source[field], field)
        if not KEY_PATTERN.fullmatch(source[field]):
            raise ValueError(f"{field} must be a lowercase identifier")
    for field in ("publisher_name", "timezone"):
        require_text(source[field], field)
    for field in ("department_name", "region", "notes"):
        if source.get(field) is not None:
            require_text(source[field], field)
    for field, choices in (
        ("source_type", SOURCE_TYPES),
        ("government_type", GOVERNMENT_TYPES),
        ("verification_status", VERIFICATION_STATUSES),
    ):
        require_text(source[field], field)
        if source[field] not in choices:
            raise ValueError(f"{field} must be one of {', '.join(sorted(choices))}")

    require_text(source["country_code"], "country_code")
    if not re.fullmatch(r"[A-Z]{2}", source["country_code"]):
        raise ValueError("country_code must use two uppercase letters")
    for field in ("homepage_url", "listing_url"):
        validate_url(source[field], field)
    if type(source["enabled"]) is not bool:
        raise ValueError("enabled must be a JSON boolean")
    hours = source["collection_interval_hours"]
    if hours is not None and (type(hours) is not int or hours not in INTERVALS):
        raise ValueError("collection_interval_hours must be null (manual), 24, 48, or 72")
    preferred_time = source.get("preferred_local_time")
    if preferred_time is not None and (
        not isinstance(preferred_time, str) or not re.fullmatch(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]", preferred_time)
    ):
        raise ValueError("preferred_local_time must be HH:MM in the source timezone")
    try:
        ZoneInfo(source["timezone"])  # Use local timezone data, with no network lookup.
    except (ZoneInfoNotFoundError, ValueError) as error:
        raise ValueError("timezone must be an available IANA zone, e.g. Asia/Kolkata") from error
    if source.get("verified_on") is not None or source["verification_status"] == "official_urls_verified":
        validate_date(source.get("verified_on"), "verified_on")


def load_sources(path=REGISTRY_PATH):
    """Read the registry and return validated entries indexed by source key."""
    with Path(path).open(encoding="utf-8") as config:
        entries = json.load(config)
    if not isinstance(entries, list) or not entries:
        raise ValueError("registry must contain a nonempty list of sources")
    sources = {}
    for position, entry in enumerate(entries, start=1):
        try:
            validate_source(entry)
        except ValueError as error:
            raise ValueError(f"registry entry {position}: {error}") from error
        key = entry["source_key"]
        if key in sources:
            raise ValueError(f"duplicate source_key: {key}")
        sources[key] = entry
    return sources


def enabled_sources(sources):
    """Return sources eligible for future dispatch while retaining disabled entries in the registry."""
    return [source for source in sources.values() if source["enabled"]]


def main():
    """Print the complete or enabled-only configuration as JSON."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--enabled", action="store_true", help="show only enabled sources")
    args = parser.parse_args()
    try:
        sources = load_sources()
    except (OSError, ValueError) as error:
        parser.error(str(error))
    entries = enabled_sources(sources) if args.enabled else list(sources.values())
    print(json.dumps(entries, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()  # Run only when invoked as a module.
