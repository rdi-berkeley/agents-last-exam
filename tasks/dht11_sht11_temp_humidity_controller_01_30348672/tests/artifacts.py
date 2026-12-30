import collections
import io
import math
import re
import zipfile
from xml.etree.ElementTree import ParseError
from pathlib import Path

import openpyxl
from gerbonara import GerberFile, ExcellonFile
from PIL import Image, UnidentifiedImageError

from contracts import BOM_COLUMNS, InvalidCandidate, capacitor_conflicts, frequency_value, is_capacitor, numeric_value, same_value


LAYER_ROLES = {".gtl": "top_copper", ".gbl": "bottom_copper", ".gts": "top_mask",
               ".gbs": "bottom_mask", ".gto": "top_silk", ".gbo": "bottom_silk", ".gko": "outline", '.gml': 'outline', '.gm1': 'outline'}


def read_bom(path):
    try:
        workbook = openpyxl.load_workbook(path, read_only=True, data_only=True)
    except (zipfile.BadZipFile, openpyxl.utils.exceptions.InvalidFileException, ParseError, KeyError, ValueError) as error:
        raise InvalidCandidate("Unreadable XLSX BOM") from error
    selected = None
    for sheet in workbook.worksheets:
        for row in sheet.iter_rows(min_row=1, max_row=20, values_only=True):
            labels = tuple(str(value or "").strip() for value in row)
            if labels[:10] == BOM_COLUMNS and not any(labels[10:]):
                selected = (sheet, row)
                break
        if selected:
            break
    if selected is None:
        workbook.close()
        raise InvalidCandidate("BOM does not contain the ten specified headers")
    sheet, header = selected
    active = False
    items, problems = {}, []
    for row_number, row in enumerate(sheet.iter_rows(values_only=True), 1):
        if not active:
            if row == header:
                active = True
            continue
        if not any(value is not None and str(value).strip() for value in row):
            continue
        item = dict(zip(BOM_COLUMNS, row[:10]))
        refs = re.split(r"[,;\s]+", str(item["Designator"] or "").strip())
        expanded = []
        for refdes in refs:
            match = re.fullmatch(r"([A-Za-z]+)(\d+)-\1(\d+)", refdes)
            if match:
                if int(match[3]) < int(match[2]):
                    raise InvalidCandidate("Reversed BOM designator range")
                expanded.extend(f"{match[1]}{number}" for number in range(int(match[2]), int(match[3]) + 1))
            elif refdes:
                expanded.append(refdes)
        quantity = item["Quantity"]
        if isinstance(quantity, str) and re.fullmatch(r'[1-9]\d*', quantity.strip()):
            quantity = int(quantity.strip())
        if isinstance(quantity, bool) or not isinstance(quantity, (int, float)) or not math.isfinite(quantity) or quantity <= 0 or quantity != len(expanded):
            problems.append(f"row {row_number}: quantity does not equal its designators")
        for refdes in expanded:
            if refdes in items:
                problems.append(f"duplicate {refdes}")
            items[refdes] = item
    workbook.close()
    if not items:
        raise InvalidCandidate("Empty BOM")
    return items, problems


def audit_bom(items, components, initial_problems):
    problems = list(initial_problems)
    for refdes, component in components.items():
        if refdes not in items:
            problems.append(f"missing {refdes}")
            continue
        row = items[refdes]
        props = component["properties"]
        if not row["Comment"]:
            problems.append(f"{refdes}: missing description")
        if str(row["Footprint"] or "").strip() != component["footprint_name"]:
            problems.append(f"{refdes}: BOM footprint differs from native footprint")
        native_value = props.get("Value")
        if is_capacitor(refdes):
            for field in capacitor_conflicts({'Value': row['Value']}, props):
                problems.append(f"{refdes}: capacitor {field} differs from native component or has conflicting quantities")
        else:
            comparable = any(parser(row["Value"]) is not None and parser(native_value) is not None
                             for parser in (numeric_value, frequency_value))
            if native_value and comparable and not same_value(row["Value"], native_value):
                problems.append(f"{refdes}: value differs from native component")
        native_part = props.get("Manufacturer Part")
        if native_part and row['Manufacturer Part'] and re.sub(r'\s+', '', str(row['Manufacturer Part'])).casefold() != re.sub(r'\s+', '', str(native_part)).casefold():
            problems.append(f"{refdes}: manufacturer identifier differs from selected part")
        if props.get("Supplier Part") and str(row["Supplier Part"] or "").strip() != props["Supplier Part"]:
            problems.append(f"{refdes}: supplier identifier differs from selected part")
    for refdes in set(items) - set(components):
        problems.append(f"{refdes}: BOM lists an unmounted component")
    return problems


def read_gerbers(path):
    try:
        archive = zipfile.ZipFile(path)
    except zipfile.BadZipFile as error:
        raise InvalidCandidate("Unreadable Gerber ZIP") from error
    selected = {}
    drill_files = []
    for member in sorted(archive.infolist(), key=lambda item: item.filename.casefold()):
        if member.is_dir():
            continue
        name = Path(member.filename).name
        suffix = Path(name).suffix.lower()
        role = LAYER_ROLES.get(suffix)
        if role:
            selected.setdefault(role, member)
        elif suffix in {".gbr", ".ger", ".pho"}:
            normalized = re.sub(r"[^a-z]", "", name.lower())
            aliases = {"topcopper": "top_copper", "bottomcopper": "bottom_copper", "toplayer": "top_copper",
                       "bottomlayer": "bottom_copper", "topmask": "top_mask", "bottommask": "bottom_mask",
                       "topsoldermask": "top_mask", "bottomsoldermask": "bottom_mask", "topsilkscreen": "top_silk",
                       "bottomsilkscreen": "bottom_silk", "outline": "outline", "edgecuts": "outline"}
            for alias, role in aliases.items():
                if alias in normalized:
                    selected.setdefault(role, member)
                    break
        elif suffix in {".drl", ".xln"} or (suffix == ".txt" and "drill" in name.lower()):
            drill_files.append(member)
    layers, errors = {}, []
    for role in dict.fromkeys(LAYER_ROLES.values()):
        if role not in selected:
            errors.append(f"missing {role} layer")
            continue
        try:
            source = archive.read(selected[role]).decode("utf-8-sig")
            layer = GerberFile.from_string(source)
        except (UnicodeDecodeError, SyntaxError, ValueError) as error:
            errors.append(f"invalid {role} Gerber: {type(error).__name__}")
            continue
        if not layer.objects and role not in {"top_silk", "bottom_silk"}:
            errors.append(f"empty {role} layer")
        layers[role] = layer
    drills = []
    for member in drill_files[:4]:
        try:
            text = archive.read(member).decode("utf-8-sig")
        except UnicodeDecodeError:
            errors.append("nontext drill file")
            continue
        if "M48" not in text or not re.search(r"T\d+C[\d.]+", text) or not re.search(r"X[+-]?[\d.]+Y[+-]?[\d.]+", text):
            errors.append(f"unreadable or empty drill file {Path(member.filename).name}")
        else:
            normalized = re.sub(r'(?m)^(X[+\-\d.]+Y[+\-\d.]+)G85(X[+\-\d.]+Y[+\-\d.]+)$',
                                r'G00\1\nM15\nG01\2\nM16\nG05', text)
            try:
                parsed = ExcellonFile.from_string(normalized)
            except (SyntaxError, ValueError) as error:
                errors.append(f'invalid drill program: {type(error).__name__}')
                continue
            if not parsed.objects:
                errors.append('empty drill program')
            drills.append(parsed)
    if not drills:
        errors.append("missing drill manufacturing data")
    archive.close()
    return {"layers": layers, "drills": drills, "problems": errors,
            "selection": {role: member.filename for role, member in selected.items()},
            "drill_selection": [member.filename for member in drill_files[:4]]}


def read_png(path):
    try:
        image = Image.open(path)
        image.load()
        if image.format != "PNG":
            raise InvalidCandidate("Screenshot is not PNG")
        return image.convert("RGB")
    except (UnidentifiedImageError, SyntaxError) as error:
        raise InvalidCandidate("Unreadable screenshot") from error
    except OSError as error:
        if error.errno is None:
            raise InvalidCandidate("Truncated or undecodable PNG") from error
        raise
