# Temperature and humidity controller — schematic and PCB

Create the complete AT89S52 temperature/humidity controller schematic and a routed, manufacturable two-layer PCB in EasyEDA Pro (the Linux LCEDA Pro desktop client is provided). Start from the requirements and pin definitions in `/home/user/input/requirement.md` and `/home/user/input/pin_def.txt`; there is no starter schematic or layout. The board contains the SHT15 sensor, LCD1602 interface, four relay channels, keys, buzzer, and regulated-5-V power entry described in those inputs.

Use the supplied electrical connections, component specifications and PCB constraints. Complete the schematic and layout, check ERC and DRC, and export the manufacturing package. The supplied `024` relay strings identify the package family: the board's actual relay selection must have a 5 V coil for the specified supply. Preserve the documented operating boundaries. Firmware and a fabricated board are not deliverables.

Save these nine files in `/home/user/output/`:

| File | Required content |
|---|---|
| `dht11_sht11_temp_humidity_controller_01.eprj2` | Self-contained native editable EasyEDA Pro project with the schematic and PCB, including all used component/footprint data. It must open in EasyEDA/LCEDA Pro. |
| `Gerber.zip` | Complete Gerber manufacturing set for both copper, solder-mask and silkscreen layers, board outline, and drill files. Use standard layer-identifying filenames; an enclosing directory is allowed. |
| `Netlist_Schematic1.tel` | Native exported text netlist, with package/component records and net-to-pin membership, consistent with the schematic and PCB. |
| `BOM_Board1_Schematic1.xlsx` | Complete mounted-component BOM with exactly the ten columns in the input specification: `No.`, `Quantity`, `Comment`, `Designator`, `Footprint`, `Value`, `Manufacturer Part`, `Manufacturer`, `Supplier Part`, `Supplier`. |
| `pin_def.txt` | Readable pin-level connection table corresponding to the delivered design, using the input's `REFDES | PART | PACKAGE | PIN_NO | PIN_NAME | NET_NAME` fields. |
| `requirement.md` | The requirement specification accompanying the design; retain its requirements and operating limits, and reconcile any design-specific descriptive updates. |
| `Config_DRC_Custom_PCB.json` | Native exported DRC configuration used for the PCB. |
| `ERC.png` | Readable screenshot of the completed schematic's ERC results. |
| `DRC.png` | Readable screenshot of the completed PCB's DRC results. |

BOM rows may group identical parts or list individual parts. Use positive integer quantities and unique designators; the worksheet name and row order are free. Text fields describe the selected part; leave genuinely inapplicable manufacturer/supplier fields blank rather than inventing identifiers. Equivalent engineering-unit notation is acceptable. The pin table and specification are UTF-8 text (LF or CRLF); net aliases may change if they preserve the prescribed electrical connections and the input's protocol-naming constraint. Project identifiers, coordinate origin, routing details, label style, and placement within the supplied constraints are yours to choose. Extra supporting files are optional and do not replace these deliverables.

In the board-outline specification, the four 1.750 mm circular structures are corner mounting cutouts of radius 1.750 mm (diameter 3.500 mm). Ordinary CAD/export rounding of up to 0.02 mm in the board outline is acceptable; this is not permission to reduce electrical clearances.

Use millimeters for PCB geometry and English for documents and silkscreen. The environment provides 4 CPU cores and 8 GiB RAM. Outputs may not contain symbolic links: copy every needed file into the deliverable directory so that it is self-contained.
