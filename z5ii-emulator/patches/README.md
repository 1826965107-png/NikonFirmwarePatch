# Z5 II QEMU patch

`0001-add-nikon-z5ii-lab.patch` adds the `nikon-z5ii-lab` machine type and the offline display/input support used by the Z5 II C1.20 research profile.

The patch is relative to the local Z8 QEMU source baseline saved under `reference/z8-qemu/*.baseline`. It changes three files:

- `hw/arm/nikon-z8-lab.c`: the Z5 II machine, display/control register models and QOM properties.
- `hw/arm/nikon-z8-stm32.h`: the optional `mcu-pin-shorts` closed-switch model for a row/column key matrix.
- `hw/arm/nikon-z8-mcu.h`: bridge-level realization and the runtime `mcu-pin-shorts` property.

The short model only reflects a configured output pin's level onto a connected input when the output is in output mode. It is inactive by default and does not alter Z8 branches.

This is not a standalone QEMU source tree. Apply it from the directory containing `hw/arm/`:

```sh
patch -p1 --dry-run < 0001-add-nikon-z5ii-lab.patch
patch -p1 < 0001-add-nikon-z5ii-lab.patch
```
