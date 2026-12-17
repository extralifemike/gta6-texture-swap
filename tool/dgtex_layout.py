"""How a GTA VI texture's levels lie in its allocation: GPU tiles (AMD Gfx10 "standard" patterns), the shared
tile of the small levels. A line-for-line port of OpenRAGE crates/rage-formats/src/texture/ttpf/layout.rs
(GPL-3.0, Two-Play/openRAGE), 2D textures only."""

PATTERNS_4K = [
    [1, 2, 3, 4, -1, -2, -3, -4, -5, 5, -6, 6],
    [0, 1, 2, 3, -1, -2, -3, 4, -4, 5, -5, 6],
    [0, 0, 1, 2, -1, -2, -3, 3, -4, 4, -5, 5],
    [0, 0, 0, 1, -1, -2, 2, 3, -3, 4, -4, 5],
    [0, 0, 0, 0, -1, -2, 1, 2, -3, 3, -4, 4],
]
PATTERNS_64K = [
    [1, 2, 3, -2, -1, -3, 4, -4, -5, 5, -6, 6, -7, 7, -8, 8],
    [0, 1, 2, 3, -1, -2, -3, 4, -4, 5, -5, 6, -6, 7, -7, 8],
    [0, 0, 1, 2, -1, -2, 3, -3, -4, 4, -5, 5, -6, 6, -7, 7],
    [0, 0, 0, 1, -1, 2, 3, -2, -3, 4, -4, 5, -5, 6, -6, 7],
    [0, 0, 0, 0, 1, -1, 2, -2, -3, 3, -4, 4, -5, 5, -6, 6],
]
TAIL_GRID = [(16, 16), (16, 8), (8, 8), (8, 4), (4, 4)]

ELEMENT = {2: 16, 10: 8, 24: 4, 28: 4, 29: 4, 49: 2, 61: 1, 71: 8, 72: 8, 74: 16, 75: 16, 77: 16, 78: 16, 80: 8, 81: 8,
           83: 16, 84: 16, 87: 4, 91: 4, 95: 16, 96: 16, 98: 16, 99: 16}
BLOCK = {f: 4 for f in (71, 72, 74, 75, 77, 78, 80, 81, 83, 84, 95, 96, 98, 99)}


class Level:
    def __init__(self, i, across, down, stored_across, pixels, offset, region, tile_x=0, tile_y=0):
        self.i, self.across, self.down, self.stored_across = i, across, down, stored_across
        self.pixels, self.offset, self.region, self.tile_x, self.tile_y = pixels, offset, region, tile_x, tile_y


class Layout:
    def __init__(self, width, height, mips, element, block, tile):
        log = element.bit_length() - 1
        assert element in (1, 2, 4, 8, 16) and mips >= 1
        half_bits, max_tail = (6, 8) if tile == 4096 else (8, 12)
        self.tile, self.element, self.log = tile, element, log
        self.tile_across = 1 << (half_bits - log // 2)
        self.tile_down = 1 << (half_bits - (log + 1) // 2)
        across, down = -(-width // block), -(-height // block)
        size_of = lambda i: (max(-(-across // (1 << i)), 1), max(-(-down // (1 << i)), 1))
        pixels = lambda i: (max(width >> i, 1), max(height >> i, 1))
        levels, tail = [], mips
        for i in range(mips):
            w, h = size_of(i)
            if mips > 1 and w <= self.tile_across // 2 and h <= self.tile_down and mips - i <= max_tail:
                tail = i
                break
            sa = -(-w // self.tile_across) * self.tile_across
            sd = -(-h // self.tile_down) * self.tile_down
            levels.append(Level(i, w, h, sa, pixels(i), 0, sa * sd * element))
        offset = tile if tail < mips else 0
        for lv in reversed(levels):  # stored smallest first, after the shared tile if there is one
            lv.offset = offset
            offset += lv.region
        self.size = offset
        gx, gy = TAIL_GRID[log]
        for i in range(tail, mips):
            entry = max_tail - 1 - (i - tail)
            place = (16 << entry) if entry > 6 else (entry << 8)
            x = y = 0
            for bit in range(6):
                x |= (place >> (9 + 2 * bit) & 1) << bit
                y |= (place >> (8 + 2 * bit) & 1) << bit
            w, h = size_of(i)
            levels.append(Level(i, w, h, self.tile_across, pixels(i), 0, tile, x * gx, y * gy))
        self.tail = tail
        self.levels = sorted(levels, key=lambda l: l.i)
        self.pattern = PATTERNS_4K[log] if tile == 4096 else PATTERNS_64K[log]

    def _part(self, v, from_x):
        acc = 0
        for bit, s in enumerate(self.pattern):
            if from_x and s > 0:
                acc |= ((v >> (s - 1)) & 1) << bit
            elif not from_x and s < 0:
                acc |= ((v >> (-s - 1)) & 1) << bit
        return acc

    def address(self, lv, x, y):
        tiles_across = lv.stored_across // self.tile_across
        row = (y // self.tile_down) * tiles_across
        return lv.offset + (((row + x // self.tile_across) * self.tile) | self._part(x + lv.tile_x, True) | self._part(y + lv.tile_y, False))

    def place(self, lv, elements, buf):
        """Write a level's elements (rows of `element`-byte bytes) into `buf` (the allocation)."""
        e = self.element
        xp = [self._part(x + lv.tile_x, True) for x in range(lv.across)]
        tiles_across = lv.stored_across // self.tile_across
        for y in range(lv.down):
            row = (y // self.tile_down) * tiles_across
            yp = self._part(y + lv.tile_y, False)
            src = elements[y]
            for x in range(lv.across):
                at = lv.offset + (((row + x // self.tile_across) * self.tile) | xp[x] | yp)
                buf[at:at + e] = src[x * e:(x + 1) * e]

    def take(self, lv, buf):
        """Read a level's elements back (rows of bytes)."""
        e = self.element
        rows = []
        for y in range(lv.down):
            r = bytearray()
            for x in range(lv.across):
                at = self.address(lv, x, y)
                r += buf[at:at + e]
            rows.append(bytes(r))
        return rows


def layout_for(rec):
    """The layout of a 2D texture record (dgtex.Record)."""
    if rec.format not in ELEMENT:
        raise ValueError(f'format {rec.format} is not supported')
    if not (rec.dimension == 1 and rec.depth == 1):
        raise ValueError('only plain 2D textures are supported')
    tile = 65536 if (rec.mode >> 1 & 0xF) == 0 else 4096
    return Layout(rec.width, rec.height, rec.mips, ELEMENT[rec.format], BLOCK.get(rec.format, 1), tile)
