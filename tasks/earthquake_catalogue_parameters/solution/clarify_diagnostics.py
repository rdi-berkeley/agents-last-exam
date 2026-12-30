import io
from pathlib import Path
import sys
import zipfile


REPLACEMENTS = (
    (b"dd_final_rms_used_s", b"dd_last_iteration_pre_update_rms_s"),
    (b"S/P ratio above 0.5", b"P support below 0.5 times S support"),
    (b"L += np.log(w)[:, None]", b"L += np.log(np.maximum(w, 1e-15))[:, None]"),
    (b"robust post-assignment refitting is enabled.",
     b"robust post-assignment refitting is used. Log-confidence uses a 1e-15 floor for zero probabilities; "
     b"physical fits retain original confidence weights."),
    (b"The ablation's solved-event counts, shifts and differential RMS expose the coverage ",
     b"The ablation reports the last iteration's pre-update differential RMS (not a final-location RMS), "
     b"alongside solved-event counts and final shifts. These diagnostics expose the coverage "),
)


def clarify_text(content):
    for before, after in REPLACEMENTS:
        content = content.replace(before, after)
    return content


def clarify_content(name, content):
    if name.endswith("source.zip"):
        changed = False
        destination = io.BytesIO()
        with zipfile.ZipFile(io.BytesIO(content)) as archive, zipfile.ZipFile(destination, "w") as revised:
            for member in archive.infolist():
                original = archive.read(member)
                updated = clarify_text(original) if member.filename.endswith((".py", ".json", ".md")) else original
                changed = changed or updated != original
                revised.writestr(member, updated)
        return destination.getvalue() if changed else content
    if name.endswith((".py", ".json", ".md")):
        return clarify_text(content)
    return content


def main(directory):
    for path in sorted(directory.rglob("*")):
        if path.is_file() and path.suffix in {".py", ".json", ".md", ".zip"}:
            original = path.read_bytes()
            updated = clarify_content(path.name, original)
            if updated != original:
                path.write_bytes(updated)


if __name__ == "__main__":
    main(Path(sys.argv[1]))
