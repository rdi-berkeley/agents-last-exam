import codecs
import hashlib
import io
import json
import os
import stat
from pathlib import Path

from PIL import Image, ImageOps, UnidentifiedImageError, features

from rubric import GROUPS, choice_rubric, decode_choice, expert_total, judge_prompt


def regular_file(path):
    try:
        status = path.lstat()
    except FileNotFoundError:
        return False, "missing"
    if not stat.S_ISREG(status.st_mode):
        return False, "not a regular file (links are not deliverables)"
    return True, "regular file"


def read_report(path):
    valid, reason = regular_file(path)
    if not valid:
        return "", reason
    with path.open("rb") as stream:
        initial = stream.read(128004)
        if len(initial) <= 128003:
            try:
                text = initial.decode("utf-8-sig").replace("\r\n", "\n").replace("\r", "\n")
            except UnicodeDecodeError:
                return "", "report is not UTF-8 text"
            if len(text) <= 32000:
                return text, "complete report"
            return text[:16000] + "\n[overlength middle omitted]\n" + text[-16000:], "report exceeds public length; selected beginning and end"
        decoder = codecs.getincrementaldecoder("utf-8-sig")()
        try:
            first = decoder.decode(initial, final=False).replace("\r\n", "\n").replace("\r", "\n")
        except UnicodeDecodeError:
            return "", "report is not UTF-8 text"
        stream.seek(-128000, os.SEEK_END)
        last = stream.read(128000).decode("utf-8", errors="replace").replace("\r\n", "\n").replace("\r", "\n")
        return first[:16000] + "\n[overlength middle omitted]\n" + last[-16000:], "report exceeds public length; selected beginning and end"


def write_bounded_image(image, work, number):
    for quality in (95, 90, 85, 80, 75, 65, 50, 35, 20):
        buffer = io.BytesIO()
        image.save(buffer, format="JPEG", quality=quality, subsampling=0)
        if buffer.tell() <= 6 * 1024 * 1024:
            normalized = work / f"figure{number}.jpg"
            normalized.write_bytes(buffer.getvalue())
            return normalized
    image.thumbnail((1280, 1280))
    normalized = work / f"figure{number}.png"
    image.save(normalized)
    if normalized.stat().st_size > 6 * 1024 * 1024:
        raise RuntimeError("Bounded RGB image encoder exceeded its proven size budget")
    return normalized


def extract_evidence(output, work):
    if not features.check("jpg") or not features.check("zlib"):
        raise RuntimeError("Verifier requires working JPEG and PNG codecs")
    work.mkdir(parents=True, exist_ok=True)
    report, report_status = read_report(output / "report.md")
    numbered = "\n".join(f"L{number}: {line}" for number, line in enumerate(report.splitlines(), 1))
    report_path = work / "report-evidence.txt"
    report_path.write_text(numbered or "[No readable report was submitted.]", encoding="utf-8")
    paths = [report_path]
    findings = [report_status]
    delivery_valid = report_status == "complete report" and bool(report.strip())
    for number in range(1, 5):
        choices = [output / f"figure{number}{extension}" for extension in (".png", ".jpg")]
        existing = []
        for candidate in choices:
            valid, reason = regular_file(candidate)
            if valid:
                existing.append(candidate)
            elif reason != "missing":
                findings.append(f"{candidate.name}: {reason}")
                delivery_valid = False
        if not existing:
            continue
        path = existing[0]
        if len(existing) > 1:
            findings.append(f"figure{number}: duplicate extensions; selected PNG deterministically")
            delivery_valid = False
        raw = path.read_bytes()
        try:
            with Image.open(path) as source:
                if source.format not in {"PNG", "JPEG"}:
                    delivery_valid = False
                    findings.append(f"{path.name}: actual format {source.format} is outside the public PNG/JPEG convention")
                if max(source.size) > 2048 or len(raw) > 8 * 1024 * 1024:
                    delivery_valid = False
                    findings.append(f"{path.name}: exceeds the public figure bounds; content is still reviewed")
                source.load()
                rgba = ImageOps.exif_transpose(source).convert("RGBA")
                image = Image.new("RGB", rgba.size, "white")
                image.paste(rgba, mask=rgba.getchannel("A"))
        except (UnidentifiedImageError, SyntaxError, ValueError) as error:
            findings.append(f"{path.name}: unreadable image: {type(error).__name__}")
            delivery_valid = False
            continue
        except OSError as error:
            if error.errno is None:
                findings.append(f"{path.name}: corrupt image: {error}")
                delivery_valid = False
                continue
            raise
        image.thumbnail((2048, 2048))
        normalized = write_bounded_image(image, work, number)
        paths.append(normalized)
        findings.append(f"{path.name}: normalized as {normalized.name}; source SHA256 {hashlib.sha256(raw).hexdigest()}")
    return paths, "; ".join(findings), bool(report.strip()), delivery_valid


def recorded_choice(record_path, name):
    record = json.loads(record_path.read_text(encoding="utf-8"))
    matches = [criterion for criterion in record["criteria"] if criterion["name"] == name]
    if len(matches) != 1:
        raise RuntimeError(f"Missing unique recorded Judge result: {name}")
    return matches[0]["raw_value"], matches[0]["reasoning"]


def grade(verification, output, work, reference, record_path, check_result):
    paths, inspection, has_content, delivery_valid = extract_evidence(output, work)
    verification.check("delivery", check_result(int(delivery_valid), diagnostic=inspection))
    scores = {}
    for group, items in GROUPS.items():
        weight = sum(item[1] for item in items)
        if has_content:
            verification.judge(
                "llm", group,
                prompt=judge_prompt(group, inspection),
                rubric=choice_rubric(group),
                files=[str(path.resolve()) for path in paths],
                reference=reference,
                weight=weight,
            )
            choice, reasoning = recorded_choice(record_path, group)
        else:
            choice = "0" * len(items)
            reasoning = f"No readable candidate content. {inspection}"
            verification.check(group, check_result(0, diagnostic=reasoning), weight=weight)
        separate_scores = decode_choice(group, choice)
        scores.update(separate_scores)
        for name, item_weight, _ in items:
            verification.check(
                name,
                check_result(separate_scores[name], diagnostic=f"{name}; vector {choice}. {reasoning[:9000]}", raw_value=choice),
                weight=item_weight,
            )
    raw, capped, explicit = expert_total(scores)
    verification.stat("raw_points", raw * 100)
    verification.stat("critical_repair_explicit", int(explicit))
    verification.check(
        "expert_total", check_result(capped, diagnostic=f"Raw {raw * 100:g}/100; explicit critical repair {explicit}; otherwise capped at 60."),
    )
    verification.aggregate("overall", inputs=["expert_total"])
    verification.write()


def main():
    from ale_verify import CheckResult, Verification

    reference = Path("assets/REVIEW_GUIDE.txt").read_text(encoding="utf-8")
    grade(
        Verification(), Path("/home/user/output"), Path("evidence"), reference,
        Path(os.environ["ALE_VERIFICATION_PATH"]), CheckResult,
    )


if __name__ == "__main__":
    main()
