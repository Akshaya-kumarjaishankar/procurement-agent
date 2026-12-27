"""Download the clean table that the procurement pipeline published."""

import hashlib
import shutil
import ssl
import urllib.request
from pathlib import Path

import truststore

# One fixed version. A new export gets a new release, a new address and a new fingerprint.
RELEASE = "https://github.com/Akshaya-kumarjaishankar/procurement-pipeline/releases/download"
DATA_URL = f"{RELEASE}/data-2026-12-27/purchase_orders_2026.parquet"
DATA_SHA256 = "a267bbb95b296a2c8e4cf4083bb0afa2149d0eb73433a72b6ede4625eb87fe44"
DATA_FILE = Path("data/raw/purchase_orders_2026.parquet")


def download(url: str, sha256: str, target: Path) -> None:
    """Save the file, but only if its fingerprint is the one we expect."""
    target.parent.mkdir(parents=True, exist_ok=True)
    partial = target.with_suffix(".part")
    # Check the website's certificate with the computer's own trusted list, as browsers do.
    context = truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    with (
        urllib.request.urlopen(url, timeout=600, context=context) as response,
        partial.open("wb") as file,
    ):
        shutil.copyfileobj(response, file)
    with partial.open("rb") as file:
        found = hashlib.file_digest(file, "sha256").hexdigest()
    if found != sha256:
        partial.unlink()
        raise ValueError(f"The downloaded file is not the expected one: {found}")
    partial.replace(target)  # Only a complete and checked file gets the final name.


def main() -> None:
    download(DATA_URL, DATA_SHA256, DATA_FILE)
    print(f"Saved {DATA_FILE} ({DATA_FILE.stat().st_size / 1_000_000:.1f} MB), fingerprint checked")


if __name__ == "__main__":
    main()
