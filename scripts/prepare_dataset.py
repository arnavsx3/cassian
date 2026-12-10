"""Load NYC taxi trip records into S3 as gzip CSV files for trip_aggregation.

Downloads monthly Yellow Taxi Parquet files from the NYC Taxi and Limousine
Commission, keeps the pickup time and fare columns, splits them into files of
--rows-per-file rows, and uploads them under
s3://<bucket>/cassian/input/<dataset>/. Each file becomes one chunk of a job.

Needs pyarrow, which the project does not depend on:
  uv run --with pyarrow python scripts/prepare_dataset.py --months 2024-01
"""

import argparse
import csv
import gzip
import io
import json
import tempfile
import urllib.request
from pathlib import Path

import boto3

SOURCE = "https://d37ci6vzurychx.cloudfront.net/trip-data/yellow_tripdata_{month}.parquet"
COLUMNS = ["tpep_pickup_datetime", "total_amount"]
ROOT = Path(__file__).resolve().parents[1]


def main() -> None:
    from pyarrow import parquet

    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--months", nargs="+", default=["2024-01"])
    parser.add_argument("--dataset", default="nyc-yellow-2024-01")
    parser.add_argument("--rows-per-file", type=int, default=50_000)
    parser.add_argument("--environment", type=Path,
                        default=ROOT / ".cassian-local" / "environment.json")
    args = parser.parse_args()

    environment = json.loads(args.environment.read_text())
    s3 = boto3.client("s3", region_name=environment["region"])
    bucket = environment["checkpoint_bucket"]
    index = 0
    for month in args.months:
        with tempfile.NamedTemporaryFile(suffix=".parquet") as download:
            print(f"Downloading {month}")
            urllib.request.urlretrieve(SOURCE.format(month=month), download.name)
            table = parquet.read_table(download.name, columns=COLUMNS)
        for batch in table.to_batches(max_chunksize=args.rows_per_file):
            rows = batch.to_pydict()
            text = io.StringIO()
            writer = csv.writer(text)
            writer.writerow(COLUMNS)
            writer.writerows(zip(*(rows[column] for column in COLUMNS), strict=True))
            key = f"cassian/input/{args.dataset}/part-{index:05d}.csv.gz"
            s3.put_object(Bucket=bucket, Key=key, Body=gzip.compress(text.getvalue().encode()))
            index += 1
    print(f"Uploaded {index} files to s3://{bucket}/cassian/input/{args.dataset}/")


if __name__ == "__main__":
    main()
