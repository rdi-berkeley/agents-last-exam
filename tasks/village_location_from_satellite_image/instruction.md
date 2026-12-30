# Locate the satellite image

Identify the location shown in `/home/user/input/OSINT_map.png` and save your
answer to `/tmp/approx_coordinates.json`.

Round both latitude and longitude to the nearest multiple of ten degrees.
Use the unsigned whole-number magnitude followed by the hemisphere letter:
`N` or `S` for latitude, and `E` or `W` for longitude. For example, `12S` becomes
`10S`. Round exact halfway cases away from zero.

Submit a UTF-8 JSON object containing exactly two unique keys, `latitude` and
`longitude`, with string values. Keep the file at most 64 KiB. Key order,
indentation, letter case, leading zeros, and whitespace around a value or before
its hemisphere letter do not matter.

For example, an answer for the Statue of Liberty would be:

```json
{
  "latitude": "40N",
  "longitude": "70W"
}
```

This environment uses Linux with the open-source Chromium browser instead of
macOS Maps 3.0. Chromium is available as `chromium`, and Python with Pillow and
Playwright and a desktop image viewer are installed. Internet access is enabled;
you may use any available software or public mapping service. Only the JSON
file is required; no report or description of your research is needed.
