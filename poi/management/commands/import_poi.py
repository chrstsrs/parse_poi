import csv
import json
import os
from decimal import Decimal, ROUND_HALF_UP, InvalidOperation
import xml.etree.ElementTree as ET

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from poi.models import PoI


BATCH_SIZE = 1000


def _avg_2dp(values):
    total = Decimal("0")
    count = 0
    for v in values:
        if v in (None, ""):
            continue
        try:
            total += Decimal(str(v))
            count += 1
        except (InvalidOperation, ValueError):
            continue
    if count == 0:
        return None
    return ((total / Decimal(count))
            .quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def _flush_batch(batch):
    """
    Try to bulk-insert the current batch;
    on failure, fall back to row-by-row, skipping bad rows.
    """
    if not batch:
        return 0, 0
    imported = 0
    skipped = 0
    try:
        with transaction.atomic():
            PoI.objects.bulk_create(batch, batch_size=BATCH_SIZE)
        imported = len(batch)
    except Exception:
        for obj in batch:
            try:
                obj.save()
                imported += 1
            except Exception:
                skipped += 1
    finally:
        batch.clear()
    return imported, skipped


def _import_csv_stream(path):
    """
    CSV spec:
      poi_id, poi_name, poi_latitude, poi_longitude, poi_category, poi_ratings
    poi_ratings example: "{3.0,4.0,...}"
    """
    imported = 0
    skipped = 0
    batch = []

    with (open(path, "r", encoding="utf-8-sig", newline="") as f):
        reader = csv.reader(f)
        try:
            headers = next(reader)
        except StopIteration:
            return 0, 0

        idx = {h.strip(): i for i, h in enumerate(headers)}
        required = [
            "poi_id",
            "poi_name",
            "poi_latitude",
            "poi_longitude",
            "poi_category",
            "poi_ratings"
        ]
        for key in required:
            if key not in idx:
                raise CommandError(f"CSV missing column: {key}")

        for row in reader:
            try:
                poi_id = row[idx["poi_id"]]
                name = row[idx["poi_name"]]
                lat = row[idx["poi_latitude"]]
                lng = row[idx["poi_longitude"]]
                category = row[idx["poi_category"]]
                ratings_raw = row[idx["poi_ratings"]]
            except Exception:
                skipped += 1
                continue

            if not lat or not lng:
                skipped += 1
                continue

            try:
                s = (ratings_raw or "").strip()
                if s.startswith("{") and s.endswith("}"):
                    s = s[1:-1]
                ratings_vals = [p.strip() for p in s.split(",")
                                if p.strip() != ""]
                avg = _avg_2dp(ratings_vals)

                batch.append(
                    PoI(
                        external_id=str(poi_id or ""),
                        name=name or "",
                        category=category or "",
                        latitude=Decimal(str(lat)),
                        longitude=Decimal(str(lng)),
                        ratings_avg=avg,
                    )
                )
            except Exception:
                skipped += 1
                continue

            if len(batch) >= BATCH_SIZE:
                imp, sk = _flush_batch(batch)
                imported += imp
                skipped += sk

    imp, sk = _flush_batch(batch)
    imported += imp
    skipped += sk
    return imported, skipped


def _iter_json_array_objects(fp):
    """
    Stream a top-level JSON array of objects without loading the whole file.
    Minimal state machine:
      - skip whitespace until '['
      - collect balanced {...} respecting strings/escapes
      - yield each object text then decode
    """
    decoder = json.JSONDecoder(parse_float=Decimal)
    buf = []
    depth = 0
    in_string = False
    escape = False
    started = False
    seen_open_bracket = False

    while True:
        chunk = fp.read(8192)
        if not chunk:
            break
        for ch in chunk:
            if not seen_open_bracket:
                if ch.isspace():
                    continue
                if ch == "[":
                    seen_open_bracket = True
                    continue
                if ch == "{":
                    remainder = chunk[chunk.index(ch) + 1 :] + fp.read()
                    text = "{" + remainder
                    yield decoder.decode(text)
                    return
                else:
                    return

            if not started:
                if ch.isspace() or ch == ",":
                    continue
                if ch == "{":
                    started = True
                    depth = 1
                    buf = ["{"]
                    in_string = False
                    escape = False
                    continue

            if not started:
                continue

            buf.append(ch)

            if in_string:
                if escape:
                    escape = False
                elif ch == "\\":
                    escape = True
                elif ch == '"':
                    in_string = False
                continue

            if ch == '"':
                in_string = True
                continue
            if ch == "{":
                depth += 1
                continue
            if ch == "}":
                depth -= 1
                if depth == 0:
                    text = "".join(buf)
                    yield decoder.decode(text)
                    started = False
                    buf = []
                continue


def _import_json_stream(path):
    """
    JSON spec:
      id, name, coordinates{latitude, longitude}, category, ratings, description
    """
    imported = 0
    skipped = 0
    batch = []

    with open(path, "r", encoding="utf-8") as fp:
        for item in _iter_json_array_objects(fp):
            try:
                coords = item.get("coordinates") or {}
                lat = coords.get("latitude")
                lng = coords.get("longitude")
                if lat in (None, "") or lng in (None, ""):
                    skipped += 1
                    continue
                ratings = item.get("ratings") or []
                avg = _avg_2dp(ratings)

                batch.append(
                    PoI(
                        external_id=str(item.get("id") or ""),
                        name=item.get("name") or "",
                        category=item.get("category") or "",
                        latitude=Decimal(str(lat)),
                        longitude=Decimal(str(lng)),
                        ratings_avg=avg,
                    )
                )
            except Exception:
                skipped += 1
                continue

            if len(batch) >= BATCH_SIZE:
                imp, sk = _flush_batch(batch)
                imported += imp
                skipped += sk

    imp, sk = _flush_batch(batch)
    imported += imp
    skipped += sk
    return imported, skipped


def _import_xml_stream(path):
    """
    XML spec:
      <RECORDS><DATA_RECORD>
        <pid>..</pid><pname>..</pname>
        <pcategory>..</pcategory>
        <platitude>..</platitude><plongitude>..</plongitude>
        <pratings>1,2,3,...</pratings>
      </DATA_RECORD>...</RECORDS>
    """
    imported = 0
    skipped = 0
    batch = []

    for event, elem in ET.iterparse(path, events=("end",)):
        if elem.tag == "DATA_RECORD" or elem.tag.lower() == "data_record":
            try:
                pid = elem.findtext("pid") or ""
                name = elem.findtext("pname") or ""
                category = elem.findtext("pcategory") or ""
                lat = (elem.findtext("platitude") or "").strip()
                lng = (elem.findtext("plongitude") or "").strip()
                ratings_raw = (elem.findtext("pratings") or "").strip()

                if not lat or not lng:
                    skipped += 1
                    elem.clear()
                    continue

                ratings_vals = [p.strip() for p in ratings_raw.split(",")
                                if p.strip() != ""]
                avg = _avg_2dp(ratings_vals)

                batch.append(
                    PoI(
                        external_id=str(pid),
                        name=name,
                        category=category,
                        latitude=Decimal(str(lat)),
                        longitude=Decimal(str(lng)),
                        ratings_avg=avg,
                    )
                )
            except Exception:
                skipped += 1
                elem.clear()
                continue

            if len(batch) >= BATCH_SIZE:
                imp, sk = _flush_batch(batch)
                imported += imp
                skipped += sk

            elem.clear()
            for ancestor in elem.iter():
                ancestor.clear()

    imp, sk = _flush_batch(batch)
    imported += imp
    skipped += sk
    return imported, skipped


class Command(BaseCommand):
    help = "Import PoI data from CSV / JSON / XML (streaming, batch inserts)."

    def add_arguments(self, parser):
        parser.add_argument("paths",
                            nargs="+",
                            help="Path(s) to files to import"
        )

    def handle(self, *args, **options):
        paths = options["paths"]
        if not paths:
            raise CommandError("Provide at least one path")

        total_imported = 0
        total_skipped = 0

        for path in paths:
            if not os.path.exists(path):
                raise CommandError(f"File not found: {path}")

            ext = os.path.splitext(path)[1].lower()
            if ext == ".csv":
                imp, sk = _import_csv_stream(path)
            elif ext == ".json":
                imp, sk = _import_json_stream(path)
            elif ext == ".xml":
                imp, sk = _import_xml_stream(path)
            else:
                raise CommandError(f"Unsupported file type: {ext} ({path})")

            self.stdout.write(
                self.style.SUCCESS(f"{path}: imported={imp} skipped={sk}"))
            total_imported += imp
            total_skipped += sk

        self.stdout.write(self.style.SUCCESS(f"Done. imported={total_imported} "
                                             f"skipped={total_skipped}"))
