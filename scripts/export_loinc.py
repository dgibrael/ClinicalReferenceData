"""Export the LOINC reference columns used by AutoCAC and preserve the release notices."""

import argparse
import csv
from io import TextIOWrapper
from pathlib import Path, PurePosixPath
from shutil import copyfileobj
from tempfile import TemporaryDirectory
from zipfile import BadZipFile, ZipFile


TABLES = {
    "LoincTableCore/LoincTableCore.csv": ("LOINC_NUM", "LONG_COMMON_NAME", "STATUS"),
    "AccessoryFiles/GroupFile/Group.csv": ("GroupId", "Group", "Status"),
    "AccessoryFiles/GroupFile/GroupLoincTerms.csv": ("GroupId", "LoincNumber"),
    "AccessoryFiles/PartFile/Part.csv": ("PartNumber", "PartTypeName", "PartName", "PartDisplayName"),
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


def export_table(archive, source_path, columns, destination):
    source = find_member(archive, source_path)
    with archive.open(source) as raw, TextIOWrapper(raw, encoding="utf-8-sig", newline="") as text:
        reader = csv.reader(text, strict=True)
        header = next(reader, [])
        indexes = column_indexes(header, columns, destination.name)
        count = 0
        with destination.open("w", encoding="utf-8", newline="") as output:
            writer = csv.writer(output)
            writer.writerow(columns)
            for row in reader:
                if not row:
                    continue
                if len(row) != len(header):
                    raise ValueError(f"{source.filename}, line {reader.line_num}: unexpected field count.")
                writer.writerow(row[i] for i in indexes)
                count += 1
    if count == 0:
        raise ValueError(f"{source.filename} contains no data rows.")
    print(f"{destination.name}: {count:,} rows")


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
