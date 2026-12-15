# Z5 II QEMU emulator research

This directory collects offline emulator research for a Nikon Z5 II C1.20 machine built on the Z8 QEMU family. It contains original scripts, machine profiles, a research patch and notes. It contains no Nikon firmware, decrypted firmware components, RSA/AES key material, captured images or QEMU binaries.

## Current status (2026-12-15)

- Official Z5 II C1.20 firmware `Z5_2_0120.bin` was decrypted in memory and all 5 component CRC16 values plus the package CRC16 passed.
- The official v1.20 GPL source was used to confirm the Linux 4.14.313 device tree, including the `0xA07800000` memory node and the `0x17830000` SDHCI node.
- A separate QEMU machine type, `nikon-z5ii-lab`, was added to the Z8 QEMU family. Existing Z8 startup output was unchanged in a comparison against the pre-patch Z8 binary.
- The stock Z5 II EG component now runs through graphics image commands, NAND, task1500, USB/PHY and ADC initialization, and reaches a 30-second stable idle state with no unknown accesses or model rejects.
- The stock Z5 II external MCU component `ex2270_010000.bi` runs under the existing STM32F469 model. In a 20-second run, the two sides exchanged 23 main-to-MCU frames and 1,261 MCU-to-main frames with `bad_frames=0`.
- A Z5 II-only SDHCI mapping at `0x17820000` and the observed vendor registers were added. A 60-second run reaches the next unmodeled block by reading `0x1782823c` at `PC=0x40292768`.
- The `engine1548` scanout path is enabled but has not activated yet. Menu input and the Linux side have not been brought up.

All results are offline emulator findings. Real lenses, autofocus, sensor behavior, power, temperature and firmware flashing have not been verified.

## Layout

| Path | Purpose |
|---|---|
| `tools/z5ii_container.py` | RSA unwrap, AES-CTR decryption, directory parsing and CRC16 validation of an official Z5 II package |
| `tools/run_z5ii_boot.py` | Start the decrypted EG component under the Z8 QEMU family and record the first unknown access |
| `tools/wsl_probe_state.py` | Start QEMU in WSL, stop it before a timeout and capture CPU PCs, QOM state and selected memory regions |
| `profiles/z5ii-eg-boot-progress.json` | Minimal stable EG boot-to-idle configuration |
| `profiles/z5ii-eg-display-001.json` | Same, with the engine1548 scanout models enabled |
| `profiles/z5ii-eg-mcu-001.json` | Current main-EG plus external-EX-MCU configuration |
| `patches/0001-add-nikon-z5ii-lab.patch` | Incremental patch for the local Z8 QEMU `hw/arm/nikon-z8-lab.c` |
| `docs/progress-20261215.md` | Detailed evidence, failed paths, hashes and next steps |
| `docs/status-20261215.json` | Machine-readable summary of the current research state |

## Prerequisites

The research starts from supplied local inputs:

1. Official `Z5_2_0120.bin` from the Nikon Download Center.
2. The corresponding RSA-2048 private key in PEM format, supplied by the researcher.
3. A Z8 QEMU build tree with the matching `hw/arm/nikon-z8-lab.c` baseline and the patch applied.

Do not put firmware, keys or decrypted components in this repository. The `.gitignore` keeps common local artifacts out of Git, but it is not a substitute for checking what is staged.

## Reproduction

Create a local input directory under `z5ii-emulator/work/` (ignored by Git):

```powershell
python .\tools\z5ii_container.py `
  --firmware path\to\Z5_2_0120.bin `
  --pem path\to\Z5II-Firmware-RSA-2048.pem `
  --out .\work\z5ii-c120-decrypted
```

Apply the patch to the matching Z8 QEMU build tree, rebuild `qemu-system-aarch64`, then point `Z5II_QEMU` at that binary. The default path in the scripts is `/home/z8lab/z8-qemu/.build/build/qemu-system-aarch64`; override it with the environment variable or `--qemu`.

```bash
export Z5II_QEMU=/path/to/qemu-system-aarch64
python3 /path/to/z5ii-emulator/tools/wsl_probe_state.py \
  --profile profiles/z5ii-eg-boot-progress.json \
  --tag eg-boot \
  --seconds 30
```

For the current main-EG plus external-MCU profile:

```bash
python3 /path/to/z5ii-emulator/tools/wsl_probe_state.py \
  --profile profiles/z5ii-eg-mcu-001.json \
  --tag eg-mcu \
  --seconds 20
```

The `wsl_probe_state.py` script resolves relative `mcu-image=` profile entries against the `z5ii-emulator/` directory before passing them to QEMU. On Windows, `run_z5ii_boot.py` launches the WSL version of QEMU and accepts `--wsl-distro` and `--qemu`.

## Known limits

- No menu, button injection or LiveView path is complete yet.
- The current run stops at the second storage/vendor block around `0x17828000`.
- The SDHCI interrupt number used by the Z5 II machine is an initial Z8-derived hypothesis.
- The Linux kernel, DTB and initramfs inside `li2270_0120i0.bi` have not yet been booted in the machine.
- Decryption, local file paths and QEMU state snapshots described in the research notes are workstation evidence. They are not included in this repository.
