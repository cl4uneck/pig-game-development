from __future__ import annotations
import sys
sys.dont_write_bytecode = True

SCHEMA_VERSION = 1
PACKAGE_VERSION = "1.0.0"

# Preserve the original tools.dev_analytics public API.
from .build_analytics import (aggregate_costs, classify_link, classify_link_against_manifests,
                              load_records_file, loads_strict_json, parse_utc_timestamp,
                              scan_for_sensitive_data, validate_manifest, validate_manifest_file)
