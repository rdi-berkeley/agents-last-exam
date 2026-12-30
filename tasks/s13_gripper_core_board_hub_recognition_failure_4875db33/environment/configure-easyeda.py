import sys
from pathlib import Path


def configure_bootstrap(source):
    original = "function wF(t,e){return e?t.slice(1,2):[]}"
    replacement = (
        'function wF(t,e){return [...(e?t.slice(1,2):[]),'
        '"--no-sandbox","--disable-dev-shm-usage"]}'
    )
    if source.count(original) != 1:
        raise ValueError("Pinned EasyEDA owner bootstrap did not match exactly once")
    return source.replace(original, replacement)


def main():
    application = Path(sys.argv[1])
    application.write_text(
        configure_bootstrap(application.read_text(encoding="utf-8")),
        encoding="utf-8",
    )


if __name__ == "__main__":
    main()
