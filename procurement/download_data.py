"""Download one year of San Francisco purchase-order lines from the city's open data site."""

import shutil
import ssl
import urllib.request
from pathlib import Path
from urllib.parse import urlencode

import truststore

DATASET_URL = "https://data.sf.gov/resource/ebsh-uavg.csv"
FISCAL_YEAR = 2026  # July 1, 2025 to June 30, 2026
RAW_FILE = Path(f"data/raw/sf_purchase_orders_{FISCAL_YEAR}.csv")


def download(base_url: str, fiscal_year: int, target: Path) -> None:
    """Save the rows of one fiscal year as a CSV file."""
    query = urlencode({"fiscal_year": fiscal_year, "$limit": 2_000_000})
    request = urllib.request.Request(
        f"{base_url}?{query}", headers={"User-Agent": "procurement-agent (student project)"}
    )
    target.parent.mkdir(parents=True, exist_ok=True)
    partial = target.with_suffix(".part")
    # Check the website's certificate with the computer's own trusted list, as browsers do.
    context = truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    with (
        urllib.request.urlopen(request, timeout=600, context=context) as response,
        partial.open("wb") as file,
    ):
        shutil.copyfileobj(response, file)
    partial.replace(target)  # Only a finished download gets the final name.


def main() -> None:
    print(f"Downloading fiscal year {FISCAL_YEAR}. This can take a few minutes...")
    download(DATASET_URL, FISCAL_YEAR, RAW_FILE)
    print(f"Saved {RAW_FILE} ({RAW_FILE.stat().st_size / 1_000_000:.1f} MB)")


if __name__ == "__main__":
    main()
