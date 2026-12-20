"""Data quality rule register and issue log.

Each rule has an action:
  reject  - the row cannot be trusted; it goes to quarantine with the reason
  nullify - one value is impossible; it is set to NULL, the rest of the row is kept
  fix     - the value is repaired by a documented, safe rule (trim, recompute)
  warn    - the row is kept but flagged for a data steward to review
"""
from dataclasses import dataclass

import pandas as pd

RULES = {
    # farmers
    "FR01": ("farmer", "farmer_id", "reject", "farmer_id must match F followed by 4 digits"),
    "FR02": ("farmer", "district_id", "fix", "district_id must exist in the district reference; resolved from the district register when possible"),
    "FR03": ("farmer", "age_years", "fix", "age must be between 18 and 100; resolved from the district register, otherwise set to NULL"),
    "FR04": ("farmer", "phone_number", "fix", "phone must be 10 digits starting 07; resolved from the district register, otherwise set to NULL"),
    "FR05": ("farmer", "farmer_name", "fix", "name trimmed and put in title case"),
    "FR06": ("farmer", "sex", "nullify", "sex must be Male or Female"),
    "FR07": ("farmer", "registration_date", "nullify", "registration date must be a valid date not after the run date"),
    "FR08": ("farmer", "farmer_id", "warn", "mobile record and district register disagree on a valid value; newest record kept"),
    # farms
    "FM01": ("farm", "farmer_id", "reject", "farm must belong to a known farmer"),
    "FM02": ("farm", "farm_area_ha", "reject", "farm area must be between 0.01 and 50 ha"),
    "FM03": ("farm", "district_id", "warn", "farm district differs from the farmer's district"),
    # geospatial
    "GS01": ("geospatial", "latitude/longitude", "reject", "coordinates must fall inside Uganda"),
    "GS02": ("geospatial", "latitude/longitude", "warn", "farm more than 30 km from its district centre"),
    "GS03": ("geospatial", "farm_id", "reject", "geospatial record must match a known farm"),
    "GS04": ("geospatial", "elevation_m", "nullify", "elevation must be between 500 and 4500 m"),
    # production
    "PR01": ("production", "crop_id", "reject", "crop_id must exist in the crop reference"),
    "PR02": ("production", "area_planted_ha", "reject", "planted area must be greater than zero"),
    "PR03": ("production", "production_quantity_kg", "reject", "production must be zero or more"),
    "PR04": ("production", "yield_kg_per_ha", "fix", "yield recomputed as production / planted area when off by more than 1%"),
    "PR05": ("production", "farm_id", "reject", "production must match a known farm"),
    "PR06": ("production", "area_planted_ha", "warn", "planted area larger than the farm area"),
    "PR07": ("production", "season", "reject", "season must look like 2025A or 2025B"),
    "PR08": ("production", "harvest_year", "warn", "harvest year is earlier than the season year, or more than one year after it"),
    "PR09": ("production", "area_planted_ha", "warn", "total planted area for the farm and season exceeds farm area (possible intercropping or double counting)"),
    "PR10": ("production", "yield_kg_per_ha", "warn", "yield is an outlier for the crop (robust z-score above 3.5)"),
    "PR11": ("production", "district_id", "warn", "district on the production record differs from the farm's district"),
    # market prices
    "MP01": ("market_price", "price_date", "reject", "price date must be a valid calendar date"),
    "MP02": ("market_price", "price_per_unit", "reject", "price must be positive and below 100,000 UGX/kg"),
    "MP03": ("market_price", "district_id", "reject", "district_id must exist in the district reference"),
    "MP04": ("market_price", "crop_id", "reject", "crop_id must exist in the crop reference"),
    "MP05": ("market_price", "currency/unit", "reject", "currency must be UGX and unit kg"),
    "MP06": ("market_price", "district/crop/date", "warn", "more than one price for the same district, crop and date; latest kept"),
    "MP07": ("market_price", "price_per_unit", "warn", "price moved more than 50% from the previous week"),
    # weather
    "WE01": ("weather", "temperature_c", "nullify", "temperature must be between 5 and 45 C"),
    "WE02": ("weather", "rainfall_mm", "nullify", "rainfall must be between 0 and 400 mm"),
    "WE03": ("weather", "relative_humidity_pct", "nullify", "humidity must be between 0 and 100%"),
    "WE04": ("weather", "wind_speed_kmh", "nullify", "wind speed must be between 0 and 150 km/h"),
    "WE05": ("weather", "observation_date", "reject", "observation date must be a valid date"),
    "WE06": ("weather", "district_id", "reject", "district_id must exist in the district reference"),
}


@dataclass
class IssueLog:
    rows: list

    def __init__(self):
        self.rows = []

    def add(self, rule_id: str, record_id, value=None, note: str = ""):
        entity, column, action, desc = RULES[rule_id]
        self.rows.append({"rule_id": rule_id, "entity": entity, "record_id": record_id,
                          "column": column, "bad_value": "" if value is None else str(value),
                          "action": action, "rule": desc, "note": note})

    def add_many(self, rule_id: str, ids, values=None, note: str = ""):
        values = list(values) if values is not None else [None] * len(ids)
        for i, v in zip(ids, values):
            self.add(rule_id, i, v, note)

    def frame(self) -> pd.DataFrame:
        cols = ["rule_id", "entity", "record_id", "column", "bad_value", "action", "rule", "note"]
        return pd.DataFrame(self.rows, columns=cols)


def rule_register() -> pd.DataFrame:
    return pd.DataFrame([{"rule_id": k, "entity": v[0], "column": v[1], "action": v[2], "rule": v[3]}
                         for k, v in RULES.items()])
