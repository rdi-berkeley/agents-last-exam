# Self-balancing vehicle controller — design release

Reconstruct the main controller board of a two-wheeled self-balancing vehicle from the four baseline files in `/home/user/input`: `requirement.md`, `pin_def.txt`, `Netlist_Schematic1.tel`, and `BOM_Board1_Schematic1.xlsx`. Deliver an electrically sound, routed four-layer board and its release documents. The baseline is subject to engineering calibration; necessary electrical corrections, suitable component substitutions, and legal MCU pin reassignments are allowed if synchronized throughout the release. Do not modify or delete the input files.

Use EasyEDA Pro, installed as `easyeda-pro`, on this Linux desktop instead of the baseline's Windows platform. The native project must open in EasyEDA Pro. Its installed CLI and API documentation is under `/opt/easyeda-pro/docs`. You have 4 CPU cores and 8 GiB RAM. Internet access is available for component libraries and datasheets.

## Scope

Implement only the functions described in the baseline requirements: switched and protected external power; 12 V, 5 V and 3.3 V domains; STM32F405RGT6 LQFP-64 with main/RTC clocks, reset and boot configuration; USB-C/CH340X UART; BMI088 SPI accelerometer and gyroscope; two A4950 motor/encoder channels; user buttons, reset button, UART indicators, transistor-driven buzzer and addressable RGB LED; Bluetooth UART, receiver UART, expansion and SWD connectors. Follow the mechanical, routing and copper constraints in the input requirements. Preserve the intended interfaces, not known mistakes in the baseline documents.

## Deliverables

Place one final release, with all its dependencies, in `/home/user/output`. Outputs may not contain symbolic links: copy in every needed file. Subdirectories are allowed. Exactly the following two files must be at the output root; other exports retain their original tool-generated names.

- `requirement.md`: UTF-8 Markdown, describing the final board overview, functional blocks, power tree, MCU peripheral/pin mapping, connector pinouts and board deliverables. Include net aliases where needed to make the release unambiguous. English or Chinese is acceptable; section ordering is free.
- `pin_def.txt`: UTF-8 plain text, one data row for each of the MCU's 64 physical pins, with six semicolon-separated fields in this order: `PinName;PinNumber;Function;PeripheralType;Direction;Description`. `PinName` is the package pin name; `PinNumber` is its integer physical pin number; `Function` gives the assigned signal/net or `NC`; `PeripheralType` names the actual interface/peripheral or power role; `Direction` describes its electrical direction; `Description` explains its use and any net alias. The textual vocabulary is unrestricted provided its meaning is clear. Physical pin numbers must be unique, while repeated supply pin names are expected. Comment lines beginning with `#` and one header row are optional. LF/CRLF and a UTF-8 BOM are accepted. Do not put semicolons inside fields.

Also provide:

- The complete editable EasyEDA Pro project, including schematic and routed PCB, in `.eprj2`, `.epro2` or directory-based `.eprj3` form. Include any required local libraries; the file format may follow the installed application's native convention.
- A readable schematic PDF containing the complete circuit, and a tool-exported netlist listing every network and its connected component pins. Keep native netlist syntax (such as PADS `.tel`); no custom report schema is required.
- A BOM `.xlsx` spreadsheet, with columns for number, quantity, annotation/description, indicator/designator, footprint, value, manufacturer's part and supplier's part. Tool-native English or Chinese column labels and any sheet name are allowed. Grouped rows are acceptable when designators and quantities agree. Quantity is a positive integer; part identifiers and other fields are text. Optional unavailable catalogue parts may be blank; designator, footprint and value must identify each placed part.
- Full ERC and PCB DRC report logs as UTF-8 text, plus a PNG screenshot of each check's results, showing fatal/error/warning/information counts where applicable. Release with no unresolved errors or warnings. EasyEDA's schematic “Check DRC” is ERC. All check evidence, the native project and all exports must describe the identical final released design.
- A manufacturing ZIP containing top and bottom copper, both inner copper layers, silkscreen, solder mask, top paste, board outline and drill files in the tool's Gerber/Excellon formats. Bottom paste may be omitted as the baseline permits. Retain auxiliary files the exporter produces.

Choose suitable passive values, packages, connectors and component parts within the stated scope. Functional electrical correctness, legal pin multiplexing and consistency across the release take priority over copying baseline mistakes. Merely reporting a clean ERC/DRC does not establish that the hardware works.
