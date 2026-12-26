/* The 4 KB that are written back go behind __fin: that is why what is zeroed begins 4 KB later.
 * Internal RAM of the chip. The start over the cable leaves programs at 0xFE020000 and uses its own stack near 0xFE02F398: here nothing goes past 0xFE02E000. */
ENTRY(_start)
MEMORY { RAM (rwx) : ORIGIN = 0xFE020000, LENGTH = 56K }
SECTIONS
{
    .text : { KEEP(*(.text.inicio)) *(.text .text.*) *(.rodata .rodata.*) } > RAM
    .data : ALIGN(8) { *(.data .data.*) . = ALIGN(8); __fin = .; } > RAM
    .bss (NOLOAD) : ALIGN(16) { . += 4096; . = ALIGN(16); __cero = .; *(.bss .bss.*) *(COMMON) . = ALIGN(16); __cero_fin = .; } > RAM
    __pila = 0xFE02E000;
    ASSERT(__cero_fin < 0xFE02C000, "no room for the stack")
    /DISCARD/ : { *(.comment) *(.note.*) *(.eh_frame*) *(.ARM.*) *(.dyn*) *(.hash) *(.gnu*) *(.interp) }
}
