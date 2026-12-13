"""Export AutoCAC's LOINC reference tables, group-name translations, and release notices."""

import argparse
import csv
from collections import defaultdict
from io import TextIOWrapper
from pathlib import Path, PurePosixPath
from shutil import copyfileobj
from tempfile import TemporaryDirectory
from zipfile import BadZipFile, ZipFile


TABLES = {
    "LoincTableCore/LoincTableCore.csv": ("LOINC_NUM", "LONG_COMMON_NAME", "STATUS"),
    "AccessoryFiles/GroupFile/GroupLoincTerms.csv": ("GroupId", "LoincNumber"),
}

PART_TYPES = {"PROPERTY", "TIME", "SYSTEM", "SCALE", "METHOD"}
PART_COLUMNS = ("PartTypeName", "PartName", "PartDisplayName")
GROUP_COLUMNS = ("GroupId", "Group", "Status")

# These group labels describe a set of specimens rather than an individual LOINC Part.
GROUP_ROLLUP_LABELS = {
    "ANYBldSerPl": "Blood, serum, or plasma",
    "ANYBldSerPlas": "Blood, serum, or plasma",
}

# Earlier versions of the workflow extracted all GroupFile CSVs into the output directory.
OLD_GROUP_FILES = ("GroupAttributes.csv", "ParentGroup.csv", "ParentGroupAttributes.csv")


def find_member(archive, pattern, *, required=True):
    matches = []
    for member in archive.infolist():
        path = PurePosixPath(member.filename.replace("\\", "/").casefold())
        if not member.is_dir() and "__macosx" not in path.parts and path.match(pattern.casefold()):
            matches.append(member)
    if not matches and not required:
        return None
    if len(matches) != 1:
        raise ValueError(f"Expected one {pattern} in the release ZIP, found {len(matches)}.")
    return matches[0]


def column_indexes(header, columns, filename):
    # The membership file's LOINC number is distinct from the group's archetype.
    aliases = {"Group": ("GroupName",), "LoincNumber": ("LOINC_NUM", "LoincCode", "Loinc")}
    normalized = [field.strip().casefold() for field in header]
    indexes = []
    for column in columns:
        accepted = {name.casefold() for name in (column, *aliases.get(column, ()))}
        matches = [i for i, name in enumerate(normalized) if name in accepted]
        if len(matches) != 1:
            raise ValueError(f"{filename}: expected one '{column}' column. Found headers: {header}")
        indexes.append(matches[0])
    return indexes


def table_rows(archive, source_path, columns):
    source = find_member(archive, source_path)
    with archive.open(source) as raw, TextIOWrapper(raw, encoding="utf-8-sig", newline="") as text:
        reader = csv.reader(text, strict=True)
        header = next(reader, [])
        indexes = column_indexes(header, columns, source.filename)
        has_rows = False
        for row in reader:
            if not row:
                continue
            if len(row) != len(header):
                raise ValueError(f"{source.filename}, line {reader.line_num}: unexpected field count.")
            has_rows = True
            yield tuple(row[i] for i in indexes)
        if not has_rows:
            raise ValueError(f"{source.filename} contains no data rows.")


def export_table(archive, source_path, columns, destination):
    with destination.open("w", encoding="utf-8", newline="") as output:
        writer = csv.writer(output)
        writer.writerow(columns)
        count = 0
        for row in table_rows(archive, source_path, columns):
            writer.writerow(row)
            count += 1
    print(f"{destination.name}: {count:,} rows")


def export_part_translations(archive, staged, group_tokens):
    labels_by_part = defaultdict(set)
    labels_by_name = defaultdict(set)
    source_path = "AccessoryFiles/PartFile/Part.csv"
    for part_type, name, display in table_rows(archive, source_path, PART_COLUMNS):
        if name not in group_tokens:
            continue
        if part_type in PART_TYPES:
            labels_by_part[part_type, name].add(display)
