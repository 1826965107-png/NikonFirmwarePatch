# Z5 II QEMU patch

`0001-add-nikon-z5ii-lab.patch` adds the `nikon-z5ii-lab` machine type to a local Z8 QEMU build source and gates Z5 II-specific handling behind that machine type.

Baseline source: `hw/arm/nikon-z8-lab.c` from the local Z8 QEMU build tree with unified Z8 changes. Baseline SHA-256:

```text
f4c148bc821b4a057d82a6e68fe1bcdbf083a130824e95b280db8438d6e999f8
```

The patch touches:

- a new `nikon-z5ii-lab` QEMU machine type;
- Z5 II clock/syscon retention ranges confirmed from the EG disassembly;
- a Z5 II bus-window control register at `0x14088080`;
- the shared 1782/SDHCI control word masks used by the stock Z5 II firmware;
- a `sysbus-sdhci` mapping at `0x17820000` for the Z5 II machine.

It is not a standalone QEMU source tree. A different Z8 QEMU baseline may need context adjustment. A dry-run check is available with:

```sh
patch -p1 --dry-run < 0001-add-nikon-z5ii-lab.patch
```
