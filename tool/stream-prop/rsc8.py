"""Write a loose, uncompressed GTA VI RSC8 resource."""
import struct

MAGIC = 0x38435352
HEADER_SIZE = 16
PAGE_SIZE = 0x10000
SYSTEM_SIZE_MASK = 0x7FFFFFF0
GRAPHICS_SIZE_MASK = 0xFFFFFFF0


def _pad(section, size_mask):
    alignment = PAGE_SIZE if len(section) > PAGE_SIZE else 16
    size = len(section) + (-len(section) % alignment)
    if size > size_mask:
        raise SystemExit('section is too large for the RSC8 size flags')
    return bytes(section) + bytes(size - len(section))


def resource(system, graphics, sys_flags, gfx_flags):
    """Pad each section independently and encode its final length in the header."""
    system = _pad(system, SYSTEM_SIZE_MASK)
    graphics = _pad(graphics, GRAPHICS_SIZE_MASK)
    version = 0x1F00 | (sys_flags & 0xF) << 4 | (gfx_flags & 0xF)
    sys_flags = (sys_flags & 0x8000000F) | len(system)
    gfx_flags = (gfx_flags & 0xF) | len(graphics)
    return struct.pack('<4I', MAGIC, version, sys_flags, gfx_flags) + system + graphics
