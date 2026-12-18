# Z5 II QEMU patch

## v21 single-card experiment

`0002-z5ii-sd-v14-to-v21.patch` targets the separate v14 lab board and
QEMU 11.1.1. The v14 board includes the Linux startup, graphics and SD bus
integration used by the experiment. It is not included in this repository.
Applying 0001 alone does not provide that baseline.

Check the three source hashes in [the experiment summary](../docs/status-20261218.json).
In an isolated copy of that tree, run the following from the QEMU source root.

```sh
git apply --check /path/to/0002-z5ii-sd-v14-to-v21.patch
git apply /path/to/0002-z5ii-sd-v14-to-v21.patch
```

This delta preserves the baseline's local NAND diagnostic path. Configure a
private output directory before running. The ACMD22 byte-order correction
affects the shared SD card model in that build. Keep the experiment isolated.
Only the Z5 II single-card configuration was tested.

## Earlier 036 baseline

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
