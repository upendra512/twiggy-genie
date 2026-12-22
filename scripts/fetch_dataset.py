"""Download the official dataset without checking generated data into Git."""
import argparse
import io
import json
import os
import zipfile
from pathlib import Path
from urllib.request import Request, urlopen

URL = "https://d2ufls9ug2ki79.cloudfront.net/uploaded/1797832421911-twiggy_genie_v1.zip"
MAX_BYTES = 50 * 1024 * 1024

def fetch(destination: Path) -> None:
    destination.mkdir(parents=True, exist_ok=True)
    root = destination.resolve()
    with urlopen(Request(URL, headers={"User-Agent": "TwiggyGenieSeed/1.0"}), timeout=60) as response:
        data = response.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise ValueError("Dataset exceeds download limit")
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        if sum(info.file_size for info in archive.infolist()) > MAX_BYTES:
            raise ValueError("Dataset exceeds extraction limit")
        for info in archive.infolist():
            if info.is_dir():
                continue
            path = (root / info.filename).resolve()
            if not path.is_relative_to(root):
                raise ValueError("Unsafe archive member")
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(archive.read(info))
    print("Dataset downloaded and extracted.")

def inspect(destination: Path) -> None:
    for path in sorted(destination.rglob("*")):
        if not path.is_file():
            continue
        print(path.relative_to(destination), path.stat().st_size, "bytes")
        if path.suffix.lower() == ".json":
            obj = json.loads(path.read_text(encoding="utf-8-sig"))
            if isinstance(obj, dict):
                print(" root keys:", sorted(obj))
                arrays = {key:value for key,value in obj.items() if isinstance(value,list)}
            else:
                arrays = {"root":obj}
            for key, rows in arrays.items():
                if isinstance(rows,list):
                    print(" ",key,"count",len(rows))
                    if rows and isinstance(rows[0],dict):
                        print(" fields:",{k:type(v).__name__ for k,v in rows[0].items()})
                        # Print field types and enum values, not entire records.
                        for k in rows[0]:
                            if k in ("diet","veg_type","city","spice_level","allergens","is_veg","jain_friendly","is_open","status","cuisine"):
                                vals = sorted({str(row[k]) for row in rows if isinstance(row,dict) and k in row})
                                print(" enum", k, vals[:30])
                    if path.name == "intents.json" and rows:
                        print(" profile fields:", sorted({k for row in rows for k in row.get("profile",{})}))
                        print(" expected fields:", sorted({k for row in rows for k in row.get("expect",{})}))
                        print(" example intent:", {k:rows[0][k] for k in ("id","text","expect")})
                    if path.name == "dishes.json" and rows:
                        names=sorted({row["name"] for row in rows})
                        print(" dish name vocabulary:",len(names),names[:85])
                        print(" catalogue price range:",min(row["price"] for row in rows),max(row["price"] for row in rows))
        elif path.suffix.lower() == ".csv":
            print(" columns:",path.read_text(encoding="utf-8-sig").splitlines()[0])

if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--dir", default=os.getenv("DATASET_DIR","data"))
    parser.add_argument("--inspect", action="store_true")
    args = parser.parse_args()
    fetch(Path(args.dir))
    if args.inspect:
        inspect(Path(args.dir))
