"""Export current individual RxNorm drug products from a Prescribable Content ZIP."""

import argparse
import csv
import re
from collections import defaultdict
from io import TextIOWrapper
from pathlib import Path, PurePosixPath
from zipfile import ZipFile


PRODUCT_TYPES = {"SCD", "SBD"}
STRENGTH_FIELDS = (
    "RXN_BOSS_STRENGTH_NUM_VALUE",
    "RXN_BOSS_STRENGTH_NUM_UNIT",
    "RXN_BOSS_STRENGTH_DENOM_VALUE",
    "RXN_BOSS_STRENGTH_DENOM_UNIT",
)


def records(archive, filename):
    paths = [p for p in archive.namelist() if PurePosixPath(p).name.upper() == filename]
    if len(paths) != 1:
        raise ValueError(f"Expected one {filename} in {archive.filename}, found {len(paths)}")
    with archive.open(paths[0]) as raw, TextIOWrapper(raw, encoding="utf-8") as stream:
        for line in stream:
            yield line.rstrip("\r\n").split("|")


def read_concepts(archive):
    names = {}
    types = {}
    for row in records(archive, "RXNCONSO.RRF"):
        if row[1] != "ENG" or row[11] != "RXNORM" or row[16] != "N":
            continue
        cui, term_type = row[0], row[12]
        if term_type in PRODUCT_TYPES or term_type in {"IN", "PIN"}:
            names[cui] = row[14]
        elif term_type != "SCDC":
            continue
        types[cui] = term_type
    return names, types


def read_components(archive, types):
    components = defaultdict(set)
    for row in records(archive, "RXNREL.RRF"):
        if row[10] != "RXNORM" or row[14] not in {"", "N"}:
            continue
        # RXNREL says the second concept has this relationship to the first.
        source, relationship, target = row[4], row[7], row[0]
        if (
            relationship == "consists_of"
            and types.get(source) in PRODUCT_TYPES
            and types.get(target) == "SCDC"
        ):
            components[source].add(target)
    return components


def read_attributes(archive, types):
    ndcs = set()
    strengths = defaultdict(set)
    active_ingredients = defaultdict(set)
    for row in records(archive, "RXNSAT.RRF"):
        if row[9] != "RXNORM" or row[11] != "N":
            continue
        cui, attribute, value = row[0], row[8], row[10]
        if types.get(cui) == "SCDC" and attribute in STRENGTH_FIELDS:
            strengths[cui, attribute].add(value)
        elif types.get(cui) in PRODUCT_TYPES:
            if attribute == "NDC" and re.fullmatch(r"[0-9]{11}", value):
                ndcs.add((cui, value))
            elif attribute == "RXN_AI":
                # Each product identifies its active ingredient as "{SCDC RxCUI} ingredientRxCUI".
                match = re.fullmatch(r"\{([0-9]+)\}\s+(\S+)", value.strip())
                if match:
                    component, ingredient = match.groups()
                    active_ingredients[cui, component].add(ingredient)
    return sorted(ndcs), strengths, active_ingredients


def single(values):
    return next(iter(values)) if len(values) == 1 else ""


def ingredient_rows(products, names, types, components, strengths, active_ingredients):
    rows = []
    incomplete_products = []
    incomplete_strengths = 0
    for drug_id in products:
        component_ids = components.get(drug_id, ())
        drug_rows = []
        for component in sorted(component_ids):
            ingredient = single(active_ingredients.get((drug_id, component), ()))
            if types.get(ingredient) not in {"IN", "PIN"}:
                break
            # Use the labeled strength, which RxNorm can express on a different substance basis.
            strength = [single(strengths.get((component, field), ())) for field in STRENGTH_FIELDS]
            drug_rows.append((drug_id, ingredient, names[ingredient], *strength))
        # Keep the drug and NDCs searchable. A partial ingredient list would look complete.
        if not drug_rows or len(drug_rows) != len(component_ids):
            incomplete_products.append(drug_id)
            continue
        rows.extend(drug_rows)
        incomplete_strengths += sum(not all(row[3:]) for row in drug_rows)
    if incomplete_products:
        print("Products with unresolved ingredient lists:", ", ".join(incomplete_products))
    print(f"{incomplete_strengths} ingredient rows have missing strength fields.")
    return sorted(rows)


def write_csv(path, headers, rows):
    with path.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.writer(stream, lineterminator="\n")
        writer.writerow(headers)
        writer.writerows(rows)
    print(f"{path.name}: {len(rows):,} rows")


def export(zip_path, output):
    with ZipFile(zip_path) as archive:
        names, types = read_concepts(archive)
        components = read_components(archive, types)
        ndcs, strengths, active_ingredients = read_attributes(archive, types)
    products = sorted(cui for cui, term_type in types.items() if term_type in PRODUCT_TYPES)
    drugs = [(cui, names[cui]) for cui in products]
    ingredients = ingredient_rows(products, names, types, components, strengths, active_ingredients)
    if not drugs or not ingredients or not ndcs:
        raise ValueError("Expected products, ingredient mappings, and NDCs in the monthly release.")
    output.mkdir(parents=True, exist_ok=True)
    write_csv(output / "Drugs.csv", ["DrugRxCui", "Name"], drugs)
    write_csv(output / "DrugNdcs.csv", ["DrugRxCui", "Ndc"], ndcs)
    write_csv(output / "DrugIngredients.csv", [
        "DrugRxCui", "IngredientRxCui", "IngredientName",
        "Numerator", "NumeratorUnit", "Denominator", "DenominatorUnit",
    ], ingredients)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("zip_path", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    export(args.zip_path, args.output)
