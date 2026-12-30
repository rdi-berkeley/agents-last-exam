"""Make a labeled browsing sheet, never a submission observation."""
import argparse
from pathlib import Path
from PIL import Image, ImageDraw


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('directory', type=Path)
    p.add_argument('--out', type=Path, required=True)
    p.add_argument('--columns', type=int, default=4)
    p.add_argument('--start', type=int, default=0)
    p.add_argument('--limit', type=int, default=48)
    args = p.parse_args()
    files = sorted(args.directory.glob('*.png'))[args.start:args.start+args.limit]
    if not files or not 1 <= args.columns <= 10 or not 1 <= args.limit <= 200:
        p.error('Choose PNG files, 1-10 columns and a limit of 1-200')
    w, h = 480, 292
    sheet = Image.new('RGB', (w*args.columns, h*((len(files)+args.columns-1)//args.columns)), '#171717')
    draw = ImageDraw.Draw(sheet)
    for i, file in enumerate(files):
        with Image.open(file) as source:
            im = source.convert('RGB')
        im.thumbnail((w, h-22))
        x, y = (i%args.columns)*w, (i//args.columns)*h
        sheet.paste(im, (x,y))
        draw.text((x+4,y+h-19), file.stem, fill='white')
    args.out.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(args.out)
    print(args.out)


if __name__ == '__main__':
    main()
