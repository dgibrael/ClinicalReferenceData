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
            labels_by_name[name].add(display if display.strip() else name)
        else:
            # An untyped group token could be a component that must stay as written.
            labels_by_name[name].add(name)

    count = 0
    with (staged / "Part.csv").open("w", encoding="utf-8", newline="") as output:
        writer = csv.writer(output)
        writer.writerow(PART_COLUMNS)
        for (part_type, name), labels in sorted(labels_by_part.items()):
            if len(labels) != 1:
                continue
            (display,) = labels
            if display.strip() and display != name:
                writer.writerow((part_type, name, display))
                count += 1
    print(f"Part.csv: {count:,} translations")
    # Group names don't specify an axis for every token. Expand only agreed labels.
    return {name: next(iter(labels)) for name, labels in labels_by_name.items() if len(labels) == 1}


def export_groups(archive, staged):
    groups = list(table_rows(archive, "AccessoryFiles/GroupFile/Group.csv", GROUP_COLUMNS))
    group_tokens = {token.strip() for _, name, _ in groups for token in name.split("|")}
    group_tokens.discard("")
    labels = export_part_translations(archive, staged, group_tokens)
    labels.update(GROUP_ROLLUP_LABELS)

    with (staged / "Group.csv").open("w", encoding="utf-8", newline="") as output:
        writer = csv.writer(output)
        writer.writerow((*GROUP_COLUMNS, "DisplayName"))
        for group_id, name, status in groups:
            tokens = (token.strip() for token in name.split("|"))
            display_name = " · ".join(labels.get(token, token) for token in tokens)
            writer.writerow((group_id, name, status, display_name))
    print(f"Group.csv: {len(groups):,} rows")


def copy_notice(archive, member, directory):
    if member.file_size == 0:
        raise ValueError(f"{member.filename} is empty.")
    filename = PurePosixPath(member.filename.replace("\\", "/")).name
    with archive.open(member) as source, (directory / filename).open("wb") as target:
        copyfileobj(source, target)


def export(zip_path, output):
    csv.field_size_limit(16 * 1024 * 1024)
    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=output.parent) as temp:
        staged = Path(temp)
        with ZipFile(zip_path) as archive:
            copy_notice(archive, find_member(archive, "LoincLicense*.txt"), staged)
            readme = find_member(archive, "LoincReadMe.txt", required=False)
            if readme is not None:
                copy_notice(archive, readme, staged)
            for source_path, columns in TABLES.items():
                export_table(archive, source_path, columns, staged / PurePosixPath(source_path).name)
            export_groups(archive, staged)

        # A missing license, invalid CSV, or interrupted download leaves the prior export intact.
        output.mkdir(exist_ok=True)
        for file in staged.iterdir():
            file.replace(output / file.name)
        for old_name in OLD_GROUP_FILES:
            (output / old_name).unlink(missing_ok=True)
        if readme is None:
            (output / "LoincReadMe.txt").unlink(missing_ok=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("zip_path", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    try:
        export(args.zip_path, args.output)
    except (BadZipFile, OSError, ValueError, csv.Error) as error:
        parser.exit(1, f"LOINC export failed: {error}\n")
