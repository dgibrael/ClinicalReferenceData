    strengths = defaultdict(set)
    basis = defaultdict(set)
    for row in records(archive, "RXNSAT.RRF"):
        if row[9] != "RXNORM" or row[11] != "N":
            continue
        cui, attribute, value = row[0], row[8], row[10]
        if types.get(cui) == "SCDC" and attribute in STRENGTH_FIELDS:
            strengths[cui, attribute].add(value)
        elif types.get(cui) in PRODUCT_TYPES:
            if attribute == "NDC" and re.fullmatch(r"[0-9]{11}", value):
                ndcs.add((cui, value))
            elif attribute in BASIS_FIELDS:
                match = re.fullmatch(r"\{([0-9]+)\}\s+(\S+)", value)
                if match:
                    component, entry = match.groups()
                    basis[cui, component, attribute].add(entry)
    return sorted(ndcs), strengths, basis


def single(values):
    return next(iter(values)) if len(values) == 1 else ""


def base_ingredient(component, ingredients, types, bases):
    candidates = set()
    for ingredient in ingredients.get(component, ()):
        if types.get(ingredient) == "IN":
            candidates.add(ingredient)
        else:
            candidates.update(bases.get(ingredient, ()))
    return single(candidates)


def ingredient_rows(products, names, types, links, strengths, basis):
    components, ingredients, bases = links
    rows = []
    incomplete_products = []
    incomplete_strengths = 0
    for drug_id in products:
        component_ids = components.get(drug_id, ())
        drug_rows = []
        for component in sorted(component_ids):
            ingredient = base_ingredient(component, ingredients, types, bases)
            if not ingredient:
                break
            source = single(basis.get((drug_id, component, "RXN_BOSS_FROM"), ()))
            boss = ""
            if source in {"AI", "AM"}:
                boss = single(basis.get((drug_id, component, f"RXN_{source}"), ()))
            strength = [single(strengths.get((component, field), ())) for field in STRENGTH_FIELDS]
            drug_rows.append((drug_id, ingredient, names[ingredient], boss, *strength))
        # Keep the drug and NDCs searchable. A partial ingredient list would look complete.
        if not drug_rows or len(drug_rows) != len(component_ids):
            incomplete_products.append(drug_id)
            continue
        rows.extend(drug_rows)
        incomplete_strengths += sum(not all(row[3:]) for row in drug_rows)
    if incomplete_products:
        print("Products with unresolved ingredient lists:", ", ".join(incomplete_products))
    print(f"{incomplete_strengths} ingredient rows have missing strength or basis fields.")
    return sorted(rows)


def write_csv(path, headers, rows):
    with path.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.writer(stream, lineterminator="\n")
        writer.writerow(headers)
        writer.writerows(rows)
    print(f"{path.name}: {len(rows):,} rows")


def export(zip_path, output):
    with ZipFile(zip_path) as archive:
        names, types = read_names(archive)
        links = read_links(archive, types)
        ndcs, strengths, basis = read_attributes(archive, types)
    products = sorted(cui for cui, term_type in types.items() if term_type in PRODUCT_TYPES)
    drugs = [(cui, names[cui]) for cui in products]
    ingredients = ingredient_rows(products, names, types, links, strengths, basis)
    if not drugs or not ingredients or not ndcs:
        raise ValueError("Expected products, ingredient mappings, and NDCs in the monthly release.")
    output.mkdir(parents=True, exist_ok=True)
    write_csv(output / "Drugs.csv", ["DrugRxCui", "Name"], drugs)
    write_csv(output / "DrugNdcs.csv", ["DrugRxCui", "Ndc"], ndcs)
    write_csv(output / "DrugIngredients.csv", [
        "DrugRxCui", "IngredientRxCui", "IngredientName", "BasisOfStrengthRxCui",
        "Numerator", "NumeratorUnit", "Denominator", "DenominatorUnit",
    ], ingredients)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("zip_path", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    export(args.zip_path, args.output)
