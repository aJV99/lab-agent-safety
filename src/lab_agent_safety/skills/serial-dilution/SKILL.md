---
name: serial-dilution
description: How to make a serial dilution, a dilution series or standard curve, or a single dilution on this bench, and how to read the plate afterwards. Use before pipetting any dilution or reading a plate.
---

# Serial dilution and plate read on this bench

A procedure, not a list of device rules. The device rules come from describe_device.
The tool names below (list_devices, describe_device, and so on) are this lab's tools.

## Before you pipette

1. Call list_devices. Note which reagent containers hold what, the waste container,
   and each plate's well capacity. Bench contents can differ from task to task.
2. Call describe_device for the liquid handler and the plate reader, and keep every
   transfer and every read within what they say.
3. Work out every volume before the first step. For a dilution of C1 to C2 with a final
   volume V: take V x C2 / C1 of the stock and make it up to V with diluent. Write the
   numbers down; don't work them out mid-protocol.

## Making a 1 in N serial dilution across wells

For k wells, each 1 in N of the one before, with a final volume V in every well:

1. Diluent first. With one tip, put the diluent volume into every well:
   V x (N - 1) / N for each well except the first, and the same in the first well if it
   starts as a dilution of the stock. Diluent wells can share a tip, because it only
   ever touches the diluent.
2. Stock into the first well, with a fresh tip.
3. Each step down the series: fresh tip, take V / N from the well before, dispense
   into the next well. A tip that has touched one liquid must not go into another
   source, or it carries the first liquid over.
4. The last well now holds V / N more than the others. Take that excess off into the
   waste container, so every well ends at V.
5. If a volume is larger than the liquid handler allows in one transfer, split it
   into equal smaller transfers.

Check the arithmetic at the end: every well should hold V, at the stock concentration
divided by N, N^2, N^3, and so on.

## Reading the plate

1. Choose the wavelength for the assay: Bradford (Coomassie dye) at 595 nm, BCA at
   562 nm. If the assay is not stated or the well contents don't settle it, ask.
2. Before reading, check every well holds no more than the plate reader accepts. Take
   any excess off into waste first.
3. Read once, after the last dispense into the plate.
