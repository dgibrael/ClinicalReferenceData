"""Export AutoCAC's LOINC terms, their primary component Parts, and release notices."""

import argparse
import csv
from io import TextIOWrapper
from pathlib import Path, PurePosixPath
from shutil import copyfileobj
from tempfile import TemporaryDirectory
from zipfile import BadZipFile, ZipFile


TERM_COLUMNS = ("LOINC_NUM", "LONG_COMMON_NAME", "STATUS")
FILTER_COLUMNS = ("CLASSTYPE", "CLASS", "PanelType", "PROPERTY", "SCALE_TYP", "FORMULA", "SURVEY_QUEST_TEXT")
LINK_COLUMNS = ("LoincNumber", "PartNumber", "PartName", "PartTypeName", "LinkTypeName")
OBSOLETE_FILES = (
    "Group.csv", "GroupLoincTerms.csv", "Part.csv",
    "GroupAttributes.csv", "ParentGroup.csv", "ParentGroupAttributes.csv",
)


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
    normalized = [field.strip().casefold() for field in header]
    indexes = []
    for column in columns:
        matches = [i for i, name in enumerate(normalized) if name == column.casefold()]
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


def is_excluded_term(name, class_type, term_class, panel_type, prop, scale, formula, question):
    class_type = class_type.strip()
    term_class = term_class.strip().upper()
    if class_type == "3" or term_class == "CLIN.VET":
        return True
    if class_type != "4" or not question.strip():
        return False
    if panel_type.strip() or term_class.startswith("PANEL."):
        return False
    # Some instrument results use a quantitative property other than Score.
    if scale.strip().casefold() == "qn" or formula.strip():
        return False
    return "score" not in prop.casefold() and "score" not in name.casefold()


def export_terms(archive, staged):
    retained_codes = set()
    excluded = 0
    source = "LoincTable/Loinc.csv"
    source_columns = TERM_COLUMNS + FILTER_COLUMNS
    with (staged / "LoincTableCore.csv").open("w", encoding="utf-8", newline="") as output:
        writer = csv.writer(output)
        writer.writerow(TERM_COLUMNS)
        for code, name, status, *fields in table_rows(archive, source, source_columns):
            code = code.strip()
            if not code or not name.strip() or is_excluded_term(name, *fields):
                excluded += 1
                continue
            writer.writerow((code, name, status))
            retained_codes.add(code)
    print(f"LoincTableCore.csv: {len(retained_codes):,} codes retained, {excluded:,} terms excluded")
    return retained_codes


def export_components(archive, staged, retained_codes):
    source = "AccessoryFiles/PartFile/LoincPartLink_Primary.csv"
    components = {}
    for code, number, name, part_type, link_type in table_rows(archive, source, LINK_COLUMNS):
        code = code.strip()
        if (code not in retained_codes
                or part_type.strip().upper() != "COMPONENT"
                or link_type.strip().casefold() != "primary"):
            continue
        part = (number.strip(), name.strip())
        if not all(part):
            continue
        if code in components and components[code] != part:
            # A conflicting link cannot identify one component for the lookup.
            components[code] = None
        else:
            components[code] = part

    count = 0
    with (staged / "LoincTermComponent.csv").open("w", encoding="utf-8", newline="") as output:
        writer = csv.writer(output)
        writer.writerow(("LoincCode", "ComponentPartNumber", "ComponentName"))
        for code, part in sorted(components.items()):
            if part is not None:
                writer.writerow((code, *part))
                count += 1
    if not count:
        raise ValueError("No retained terms have a usable primary COMPONENT link.")
    print(f"LoincTermComponent.csv: {count:,} mapped, {len(retained_codes) - count:,} unmapped")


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
            retained_codes = export_terms(archive, staged)
            export_components(archive, staged, retained_codes)

        # A missing license, invalid CSV, or interrupted download leaves the prior export intact.
        output.mkdir(exist_ok=True)
        for file in staged.iterdir():
            file.replace(output / file.name)
        for old_name in OBSOLETE_FILES:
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
