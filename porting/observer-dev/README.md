# Independent UEFI observer development

This branch holds only a standalone, read-only, standard UEFI console
application and synthetic tests. It does not build or export Android boot
images, firmware containers, macOS kernels, root filesystems or other
device artifacts. It neither modifies the original acceptance workflow
nor asserts trust, authorization or compatibility for a physical device.

The observer records a fixed snapshot returned by ordinary GetMemoryMap
and pages its descriptors for manual review without writing persistent
storage. Its synthetic host tests do not establish the actual memory map
or macOS boot status on any physical tablet.

The dedicated, one-attempt Actions job validates an exact source whitelist,
compiles the ordinary EFI application with pinned public EDK II headers
and emits only the four named non-deployment evidence files. The manifest
declares its limited scope. Independently verify the GitHub commit, run,
artifact identity and download digest before accepting that output.
