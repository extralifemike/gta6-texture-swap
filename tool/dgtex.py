"""dgtex: find, read and replace GTA VI textures (texture pools, .ttpf) for the texswap plugin.
Part of gta6-texture-swap. Copyright (C) 2026 extralifemike. GPL-3.0-only (see LICENSE).

    py dgtex.py formats                 how many textures of each size and format the game has
    py dgtex.py info NAME_OR_KEY ...     where a texture is (pool, number), its size, format and pieces
    py dgtex.py make replace NAME_OR_KEY IMAGE OUT.dgtex
                                        a texture file that replaces a game texture everywhere it is used
    py dgtex.py make add NEW_NAME TEMPLATE IMAGE OUT.dgtex
                                        a texture file that adds a new texture, set up like TEMPLATE, under the
                                        key of NEW_NAME (a number is added to the name if its key would not sort last)
    py dgtex.py slots MODEL.zft|.zdr        the texture slots of a model file: texture key, size and format
    py dgtex.py clone MODEL NEW_NAME TYPFILE OUTDIR SEL=IMAGE[@TEMPLATE] ...
                                        a copy of MODEL named NEW_NAME. SEL is a slot number (see slots), a record
                                        (0x3860) or a texture key/name (all its slots). Each gets a new texture made
                                        from IMAGE, sized and formatted like the slot's own texture or TEMPLATE.
                                        Writes OUTDIR/mods/stream/addon/NEW_NAME.<ext>, OUTDIR/mods/stream/<typ>.ztyp
                                        (TYPFILE with the new archetype; an earlier copy there is added to) and
                                        OUTDIR/plugins/texswap/*.dgtex
    py dgtex.py probe MODEL NEW_NAME TYPFILE OUTDIR [SLOT ...]
                                        like clone, but every slot shows its own number and colour, to see which
                                        slot paints which part of the model; with slot numbers, one copy per slot
                                        (NEW_NAME_sN) with only that slot changed
    py dgtex.py models LISTING KEY ...   which archive files are the models with these keys (the picker's model
                                        numbers); LISTING is the output of: vicerpf --json ls levels.rpf -r
    py dgtex.py build [--game DIR] [--vodka DIR] [--vicerpf EXE]
                                        the objects marked in the game (F10) get copies with your pictures; asks
                                        which textures and pictures, then rebuilds every copy and swap (game closed)
    py dgtex.py where MODEL.zft        for each texture a model names: which pool, size and format, how it is stored
                                        (zlib, stored, BCPack) and whether the model file carries it itself
    py dgtex.py show FILE.dgtex OUT.png  decode a texture file's largest level, to check it
    IMAGE: a picture file (resized to the texture's size), or color:R,G,B[,A] for one flat colour
    py dgtex.py check                   compare the tile layout's size with every 2D texture's allocation
    py dgtex.py export OUTDIR NAME_OR_KEY ...   save textures' largest level as PNG

Reads only. The pool layout follows OpenRAGE (crates/rage-formats/src/texture/ttpf.rs, layout.rs).
"""
import os, struct, sys, collections

GAME = os.environ.get('DGTEX_GAME', r'C:\Games\Grand Theft Auto VI\game')
M = (1 << 64) - 1

FORMATS = {2: 'R32G32B32A32_FLOAT', 10: 'R16G16B16A16_FLOAT', 24: 'R10G10B10A2', 28: 'R8G8B8A8_UNORM', 29: 'R8G8B8A8_SRGB',
           61: 'R8_UNORM', 49: 'R8G8_UNORM', 71: 'BC1', 72: 'BC1_SRGB', 74: 'BC2', 75: 'BC2_SRGB', 77: 'BC3', 78: 'BC3_SRGB',
           80: 'BC4', 81: 'BC4_SNORM', 83: 'BC5', 84: 'BC5_SNORM', 87: 'B8G8R8A8_UNORM', 91: 'B8G8R8A8_SRGB', 95: 'BC6H_UF16',
           96: 'BC6H_SF16', 98: 'BC7', 99: 'BC7_SRGB'}


def _lower(s):
    return bytes(c + 32 if 65 <= c <= 90 else c for c in s.encode())


def _rotl(x, r):
    return ((x << r) | (x >> (64 - r))) & M


def _fmix(k):
    k ^= k >> 33; k = (k * 0xFF51AFD7ED558CCD) & M; k ^= k >> 33; k = (k * 0xC4CEB9FE1A85EC53) & M
    return k ^ (k >> 33)


def mm3_64(s):
    """The game's 64-bit name hash (texture keys, model names): MurmurHash3 x64-128 seed 0, low half."""
    data = _lower(s.replace('\\', '/'))
    c1, c2 = 0x87C37B91114253D5, 0x4CF5AD432745937F
    h1 = h2 = 0
    n = len(data) // 16
    for i in range(n):
        k1 = int.from_bytes(data[i * 16:i * 16 + 8], 'little'); k2 = int.from_bytes(data[i * 16 + 8:i * 16 + 16], 'little')
        k1 = (k1 * c1) & M; k1 = _rotl(k1, 31); k1 = (k1 * c2) & M; h1 ^= k1
        h1 = _rotl(h1, 27); h1 = (h1 + h2) & M; h1 = (h1 * 5 + 0x52DCE729) & M
        k2 = (k2 * c2) & M; k2 = _rotl(k2, 33); k2 = (k2 * c1) & M; h2 ^= k2
        h2 = _rotl(h2, 31); h2 = (h2 + h1) & M; h2 = (h2 * 5 + 0x38495AB5) & M
    tail = data[n * 16:]
    k1 = int.from_bytes(tail[:8], 'little') if tail else 0
    k2 = int.from_bytes(tail[8:16], 'little') if len(tail) > 8 else 0
    if len(tail) > 8:
        k2 = (k2 * c2) & M; k2 = _rotl(k2, 33); k2 = (k2 * c1) & M; h2 ^= k2
    if tail:
        k1 = (k1 * c1) & M; k1 = _rotl(k1, 31); k1 = (k1 * c2) & M; h1 ^= k1
    h1 ^= len(data); h2 ^= len(data)
    h1 = (h1 + h2) & M; h2 = (h2 + h1) & M
    return (_fmix(h1) + _fmix(h2)) & M


def joaat(s):
    h = 0
    for c in _lower(s):
        h = (h + c) & 0xFFFFFFFF; h = (h + (h << 10)) & 0xFFFFFFFF; h ^= h >> 6
    h = (h + (h << 3)) & 0xFFFFFFFF; h ^= h >> 11
    return (h + (h << 15)) & 0xFFFFFFFF


class Record:
    """A texture's 16-byte record in a pool's index."""
    def __init__(self, raw):
        a, b, c, d = struct.unpack('<4I', raw)
        self.raw = raw
        self.width = (a & 0x3FFF) + 1
        self.height = (a >> 14 & 0x3FFF) + 1
        self.mips = (a >> 28) + (b & 7)
        self.format = b >> 3 & 0x7F
        self.depth = (b >> 10 & 0x7FF) + 1
        self.dimension = b >> 21 & 3
        self.mode = b >> 23
        page = c & 0x1FFFFF
        self.address = page * 4096 if page not in (0, 0x1FFFFF) else None

    @property
    def shape(self):
        kind = {1: '2D' if self.depth == 1 else f'2D array x{self.depth}', 2: 'cube', 3: 'volume'}.get(self.dimension, '?')
        return f'{self.width}x{self.height} {FORMATS.get(self.format, self.format)} {self.mips} levels {kind} mode {self.mode}'


class Pool:
    def __init__(self, path, rel):
        self.path, self.rel = path, rel
        with open(path, 'rb') as f:
            head = f.read(16)
            if head[:4] != b'RDS5':
                raise ValueError('no RDS5')
            self.chunk_count = struct.unpack_from('<I', head, 4)[0]
            self.virtual_size = struct.unpack_from('<Q', head, 8)[0] & 0x00FFFFFFFFFFFFFF
            self.chunks = list(struct.unpack(f'<{self.chunk_count}Q', f.read(self.chunk_count * 8)))
            self.etpf = (24 + (self.chunk_count - 1) * 8 + 255) // 256 * 256
            f.seek(self.etpf)
            h = f.read(16)
            if h[:4] != b'ETPF':
                raise ValueError('no ETPF')
            self.count, self.record_bytes = struct.unpack_from('<II', h, 8)
            recs = f.read(self.count * 16)
            self.records = [Record(recs[i * 16:i * 16 + 16]) for i in range(self.count)]
            self.keys = list(struct.unpack(f'<{self.count}Q', f.read(self.count * 8)))
        self.size = os.path.getsize(path)
        self.index_of = {k: i for i, k in enumerate(self.keys)}
        bases = sorted({r.address for r in self.records if r.address is not None})
        self._next = {a: b for a, b in zip(bases, bases[1:] + [self.virtual_size])}

    def span(self, rec):
        """Bytes from a texture's address to the next texture's (its allocation, padding included)."""
        return self._next.get(rec.address, 0) - rec.address if rec.address is not None else 0

    def pieces(self, address, length):
        """The chunks that hold [address, address + length): (file offset, packed bytes, codec, address, size)."""
        out = []
        for w, nxt in zip(self.chunks, self.chunks[1:]):
            off, codec, va, pad = (w & 0x3FFFFFF) * 256, w >> 26 & 15, (w >> 30 & 0x3FFFFF) * 4096, w >> 52
            end_va = (nxt >> 30 & 0x3FFFFF) * 4096
            if end_va > address and va < address + length:
                out.append((off, (nxt & 0x3FFFFFF) * 256 - off - pad, codec, va, end_va - va))
        return out


    def read(self, address, length):
        """The unpacked bytes at [address, address + length)."""
        import zlib
        out = bytearray()
        with open(self.path, 'rb') as f:
            for off, packed, codec, va, size in self.pieces(address, length):
                f.seek(off)
                raw = f.read(packed)
                if codec == 8:
                    try:
                        data = zlib.decompress(raw)
                    except zlib.error:
                        data = zlib.decompressobj(-15).decompress(raw)
                elif codec == 0:
                    data = raw
                else:
                    raise ValueError(f'codec {codec} is not supported')
                if len(data) < size:
                    data += bytes(size - len(data))
                lo, hi = max(address, va), min(address + length, va + size)
                out += data[lo - va:hi - va]
        return bytes(out)


def pools():
    root = os.path.join(GAME, 'data', 'ttdb')
    roots = [root]
    pack = os.path.join(GAME, 'pack')
    if os.path.isdir(pack):
        roots += [os.path.join(pack, p, 'data', 'ttdb') for p in sorted(os.listdir(pack)) if os.path.isdir(os.path.join(pack, p, 'data', 'ttdb'))]
    out = []
    for r in roots:
        for dirpath, _, files in os.walk(r):
            for name in sorted(files):
                if name.lower().endswith('.ttpf'):
                    p = os.path.join(dirpath, name)
                    try:
                        out.append(Pool(p, os.path.relpath(p, GAME)))
                    except (ValueError, OSError, struct.error) as e:
                        print(f'  {p}: not read ({e})')
    return out


def key_of(text):
    t = text.strip()
    if t.lower().startswith('0x'):
        t = t[2:]
    if len(t) == 16 and all(c in '0123456789abcdefABCDEF' for c in t):
        return int(t, 16), None
    return mm3_64(text), text


def pick(ps, n=2):
    """A few keys per (mode, format) pair, for an export test."""
    seen = collections.defaultdict(list)
    for p in ps:
        for i, r in enumerate(p.records):
            if r.address is not None and r.dimension == 1 and r.depth == 1 and r.width >= 128:
                k = (r.mode, r.format)
                if len(seen[k]) < n and i % 97 == 5:
                    seen[k].append(f'{p.keys[i]:016X}')
    return [k for v in seen.values() for k in v]


def cmd_codecs(ps):
    """How many chunks use each codec, and the first bytes of a few that aren't zlib or stored."""
    count, size, shown = collections.Counter(), collections.Counter(), collections.Counter()
    for p in ps:
        with open(p.path, 'rb') as f:
            for w, nxt in zip(p.chunks, p.chunks[1:]):
                off, codec, va, pad = (w & 0x3FFFFFF) * 256, w >> 26 & 15, (w >> 30 & 0x3FFFFF) * 4096, w >> 52
                packed = (nxt & 0x3FFFFFF) * 256 - off - pad
                unpacked = (nxt >> 30 & 0x3FFFFF) * 4096 - va
                count[codec] += 1
                size[codec] += unpacked
                if codec not in (0, 8) and shown[codec] < 6:
                    shown[codec] += 1
                    f.seek(off)
                    head = f.read(min(packed, 32))
                    f.seek(off + max(packed - 16, 0))
                    tail = f.read(16)
                    owners = [f'{p.keys[i]:016X}' for i, r in enumerate(p.records) if r.address is not None and va <= r.address < va + unpacked][:3]
                    print(f'codec {codec}: {p.rel} file {off:#x} packed {packed} unpacked {unpacked} pad {pad}')
                    print(f'   start {head.hex()}\n   end   {tail.hex()}\n   textures {owners}')
    for c in sorted(count):
        print(f'codec {c}: {count[c]} chunks, {size[c] / 2**20:.0f} MiB unpacked')


def cmd_formats(ps):
    c = collections.Counter()
    for p in ps:
        for r in p.records:
            c[(FORMATS.get(r.format, str(r.format)), 'cube' if r.dimension == 2 else ('array' if r.depth > 1 else '2D'))] += 1
    total = sum(c.values())
    print(f'{total} textures in {len(ps)} pools')
    for (fmt, kind), n in c.most_common():
        print(f'  {n:7d} {100 * n / total:5.1f}%  {fmt} {kind}')
    sizes = collections.Counter(f'{r.width}x{r.height}' for p in ps for r in p.records if r.dimension == 1 and r.depth == 1)
    print('most common 2D sizes:', ', '.join(f'{s} {n}' for s, n in sizes.most_common(12)))
    modes = collections.Counter((r.mode, FORMATS.get(r.format, r.format)) for p in ps for r in p.records if r.dimension == 1 and r.depth == 1)
    print('tiling modes of 2D textures:', ', '.join(f'mode {m} {f} {n}' for (m, f), n in modes.most_common(16)))


def cmd_info(ps, args):
    for a in args:
        key, name = key_of(a)
        found = False
        for p in ps:
            i = p.index_of.get(key)
            if i is None:
                continue
            found = True
            r = p.records[i]
            print(f'{a}: key {key:016X} in {p.rel}, texture {i} of {p.count}')
            print(f'  {r.shape}; record {r.raw.hex()}; address {r.address:#x}' if r.address is not None else f'  {r.shape}; no allocation')
            if r.address is not None:
                span = p.span(r)
                print(f'  allocation span {span} bytes')
                for off, packed, codec, va, size in p.pieces(r.address, span):
                    print(f'    piece: file {off:#x}, {packed} bytes packed, codec {codec}, address {va:#x}, {size} bytes')
        if not found:
            print(f'{a}: key {key:016X} is in no pool' + (f' (from the name "{name}")' if name else ''))


def cmd_check(ps):
    import dgtex_layout as L
    good, bad, skipped = collections.Counter(), collections.Counter(), 0
    examples = {}
    for p in ps:
        for i, r in enumerate(p.records):
            if r.address is None or not (r.dimension == 1 and r.depth == 1) or r.format not in L.ELEMENT:
                skipped += 1
                continue
            size = L.layout_for(r).size
            span = p.span(r)
            k = (r.mode, FORMATS.get(r.format, r.format))
            # the allocation can be padded to the next 4 KiB / 64 KiB, so a larger span is fine
            if size == span or (size < span and span - size < (65536 if size >= 65536 else 4096)):
                good[k] += 1
            else:
                bad[k] += 1
                examples.setdefault(k, f'{p.keys[i]:016X} {r.shape} layout {size} span {span}')
    print(f'layout matches {sum(good.values())}, differs {sum(bad.values())}, not checked {skipped}')
    for k in sorted(set(good) | set(bad), key=lambda k: -(good[k] + bad[k])):
        print(f'  mode {k[0]} {k[1]}: {good[k]} match, {bad[k]} differ' + (f'  e.g. {examples[k]}' if k in examples else ''))


def texture_png(ps, key, out, size=256):
    """Saves a game texture's largest level, shrunk to `size`, as a PNG. False if it cannot be read
    (BCPack-compressed textures, unknown formats)."""
    import dgtex_layout as L
    from PIL import Image
    p, i = find(ps, key)
    if p is None:
        return False
    r = p.records[i]
    bcn = {71: 1, 72: 1, 74: 2, 75: 2, 77: 3, 78: 3, 80: 4, 81: 4, 83: 5, 84: 5, 95: 6, 96: 6, 98: 7, 99: 7}
    try:
        lay = L.layout_for(r)
        data = p.read(r.address, lay.size)
        lv = lay.levels[0]
        raw = b''.join(lay.take(lv, data))
        if r.format in bcn:
            n = bcn[r.format]
            im = Image.frombuffer({4: 'L', 5: 'RGB', 6: 'RGB'}.get(n, 'RGBA'), (lv.across * 4, lv.down * 4), raw, 'bcn', n)
        elif r.format in (28, 29, 87, 91):
            im = Image.frombuffer('RGBA', (lv.across, lv.down), raw, 'raw', 'BGRA' if r.format in (87, 91) else 'RGBA', 0, 1)
        else:
            return False
        im = im.crop((0, 0, r.width, r.height)).convert('RGBA')
        im.thumbnail((size, size))
        bg = Image.new('RGBA', im.size, (128, 128, 128, 255))
        bg.alpha_composite(im)
        bg.convert('RGB').save(out)
        return True
    except Exception:
        return False


def cmd_export(ps, outdir, args):
    import dgtex_layout as L
    from PIL import Image
    os.makedirs(outdir, exist_ok=True)
    bcn = {71: 1, 72: 1, 74: 2, 75: 2, 77: 3, 78: 3, 80: 4, 81: 4, 83: 5, 84: 5, 95: 6, 96: 6, 98: 7, 99: 7}
    for a in args:
        key, _ = key_of(a)
        for p in ps:
            i = p.index_of.get(key)
            if i is None:
                continue
            r = p.records[i]
            lay = L.layout_for(r)
            data = p.read(r.address, lay.size)
            lv = lay.levels[0]
            rows = lay.take(lv, data)
            raw = b''.join(rows)
            w, h = lv.across * (4 if r.format in bcn else 1), lv.down * (4 if r.format in bcn else 1)
            if r.format in bcn:
                n = bcn[r.format]
                mode = {4: 'L', 5: 'RGB', 6: 'RGB'}.get(n, 'RGBA')
                im = Image.frombuffer(mode, (w, h), raw, 'bcn', n)
            elif r.format in (28, 29):
                im = Image.frombuffer('RGBA', (w, h), raw, 'raw', 'RGBA', 0, 1)
            elif r.format in (87, 91):
                im = Image.frombuffer('RGBA', (w, h), raw, 'raw', 'BGRA', 0, 1)
            else:
                im = Image.frombuffer('L', (w, h), raw, 'raw', 'L', 0, 1)
            im = im.crop((0, 0, r.width, r.height))
            name = os.path.join(outdir, f'{a if not a.upper().startswith(("0X",)) else a[2:]}_mode{r.mode}_{FORMATS.get(r.format, r.format)}.png')
            im.save(name)
            print(f'{a}: saved {name} ({r.shape})')
            break
        else:
            print(f'{a}: not found')


# ---- texture files (.dgtex) for the texswap plugin --------------------------------------------------
DGTX_HEAD = 512
REPLACE, ADD = 1, 2


def load_image(spec, width, height):
    import numpy as np
    from PIL import Image
    if spec.lower().startswith('color:'):
        v = [float(x) for x in spec[6:].split(',')] + [255.0]
        return np.zeros((height, width, 4)) + np.array((v + [255.0] * 4)[:4])
    im = Image.open(spec).convert('RGBA')
    if im.size != (width, height):
        im = im.resize((width, height), Image.LANCZOS)
    return np.asarray(im).astype(float)


def build_data(rec, rgba):
    import dgtex_layout as L, dgtex_encode as E
    lay = L.layout_for(rec)
    buf = bytearray(lay.size)
    for lv, img in zip(lay.levels, E.mip_chain(rgba, rec.width, rec.height, rec.mips)):
        lay.place(lv, E.encode_level(img, rec.format), buf)
    return lay, bytes(buf)


def pieces_for(pool, rec, lay):
    """Chunk sizes for the new data: the stock texture's own split when its chunks hold only it, otherwise
    its small levels in one piece and each large level in pieces of at most 1 MiB."""
    if rec.address is not None and pool.span(rec) == lay.size:
        ps = pool.pieces(rec.address, lay.size)
        if ps and ps[0][3] == rec.address and sum(p[4] for p in ps) == lay.size and len(ps) <= 32:
            return [p[4] for p in ps]
    out = []
    big = [l for l in lay.levels if l.i < lay.tail]
    small = lay.size - sum(l.region for l in big)
    if small:
        out.append(small)
    for l in sorted(big, key=lambda l: l.offset):
        left = l.region
        while left:
            take = min(left, 1 << 20)
            out.append(take)
            left -= take
    return out


def write_dgtex(path, action, key, pool, rec, lay, data, pieces):
    align = lay.tile
    raw = bytearray(rec.raw)
    c = struct.unpack_from('<I', raw, 8)[0] & ~0x1FFFFF
    struct.pack_into('<I', raw, 8, c)
    rel = pool.rel.replace('/', '\\').encode()
    head = bytearray(DGTX_HEAD)
    head[0:4] = b'DGTX'
    struct.pack_into('<IIIQ', head, 4, 2, action, align, key)
    head[24:40] = raw
    struct.pack_into('<II', head, 40, len(data), len(pieces))
    struct.pack_into(f'<{len(pieces)}I', head, 48, *pieces)
    struct.pack_into('<H', head, 176, len(rel))
    head[178:178 + len(rel)] = rel
    with open(path, 'wb') as f:
        f.write(head)
        f.write(data)


def find(ps, key):
    for p in ps:
        i = p.index_of.get(key)
        if i is not None:
            return p, i
    return None, None


def cmd_make(ps, args):
    if len(args) == 4 and args[0] == 'replace':
        _, target, image, out = args
        key, _ = key_of(target)
        pool, i = find(ps, key)
        if pool is None:
            sys.exit(f'{target}: key {key:016X} is in no pool')
        rec = pool.records[i]
        action, name = REPLACE, target
    elif len(args) == 5 and args[0] == 'add':
        _, name, template, image, out = args
        tkey, _ = key_of(template)
        pool, i = find(ps, tkey)
        if pool is None:
            sys.exit(f'{template}: key {tkey:016X} is in no pool')
        rec = pool.records[i]
        last = pool.keys[-1]
        key = mm3_64(name)
        n = 0
        base = name
        taken = {k for p in ps for k in p.index_of}
        while key <= last or key in taken:
            n += 1
            name = f'{base}_{n}'
            key = mm3_64(name)
        action = ADD
    else:
        print(__doc__); return
    lay = None
    import dgtex_layout as L
    lay = L.layout_for(rec)
    rgba = load_image(image, rec.width, rec.height)
    lay, data = build_data(rec, rgba)
    pieces = pieces_for(pool, rec, lay)
    write_dgtex(out, action, key, pool, rec, lay, data, pieces)
    what = 'replaces' if action == REPLACE else 'adds'
    print(f'{out}: {what} {name} (key {key:016X}) in {pool.rel}: {rec.shape}, {len(data)} bytes in pieces {pieces}')
    if action == ADD:
        print(f'  models must ask for the name {name} (key {key:016X})')


def read_dgtex(path):
    b = open(path, 'rb').read()
    if b[:4] != b'DGTX' or struct.unpack_from('<I', b, 4)[0] != 2:
        raise ValueError(f'{path} is not a version 2 .dgtex file')
    action, align, key = struct.unpack_from('<IIQ', b, 8)
    rec = Record(b[24:40])
    size, npieces = struct.unpack_from('<II', b, 40)
    pieces = list(struct.unpack_from(f'<{npieces}I', b, 48))
    plen = struct.unpack_from('<H', b, 176)[0]
    return dict(action=action, align=align, key=key, record=rec, pieces=pieces, pool=b[178:178 + plen].decode(),
                data=b[DGTX_HEAD:DGTX_HEAD + size])


def cmd_show(path, out):
    import dgtex_layout as L
    from PIL import Image
    d = read_dgtex(path)
    r = d['record']
    lay = L.layout_for(r)
    lv = lay.levels[0]
    raw = b''.join(lay.take(lv, d['data']))
    bcn = {71: 1, 72: 1, 77: 3, 78: 3, 80: 4, 83: 5, 98: 7, 99: 7}
    w, h = (lv.across * 4, lv.down * 4) if r.format in bcn else (lv.across, lv.down)
    if r.format in bcn:
        im = Image.frombuffer({4: 'L', 5: 'RGB'}.get(bcn[r.format], 'RGBA'), (w, h), raw, 'bcn', bcn[r.format])
    else:
        im = Image.frombuffer('RGBA', (w, h), raw, 'raw', 'BGRA' if r.format in (87, 91) else 'RGBA', 0, 1)
    im.crop((0, 0, r.width, r.height)).save(out)
    print(f'{path}: {"replace" if d["action"] == REPLACE else "add"} {d["key"]:016X} in {d["pool"]}: {r.shape}, pieces {d["pieces"]} -> {out}')


# ---- model copies: texture slots and archetypes ----------------------------------------------------
def model_slots(data):
    """Texture slot records in a model file: [u64 6][u32 joaat(texture name)][u32 0][u64 pointer][u64 texture key].
    Returns [(offset of the record, key, check)]."""
    out = []
    for at in range(16, len(data) - 32, 8):
        if struct.unpack_from('<Q', data, at)[0] != 6:
            continue
        check, zero = struct.unpack_from('<II', data, at + 8)
        ptr, key = struct.unpack_from('<QQ', data, at + 16)
        if zero == 0 and check and (ptr >> 28) == 5 and key and key != 6:
            out.append((at, key, check))
    return out


SUFFIXES = ['', '_d', '_n', '_s', '_ab', '_nm', '_ma', '_pal', '_dec', '_logo', '_em', '_ao', '_detail', '_mask', '_dirt',
            '_ab2', '_nm2', '_ma2', '_tint', '_glass', '_decal', '_label', '_screen']


def slot_names(model, keys):
    """Names for the keys a model uses, where they follow its own name (prop_x_ab, prop_x_nm, ...)."""
    out = {}
    for sfx in SUFFIXES:
        for base in (model, model.rstrip('abcdefghijklmnopqrstuvwxyz') if model[-1].isalpha() else model):
            k = mm3_64(base + sfx)
            if k in keys:
                out[k] = base + sfx
    return out


def load_model(path):
    data = bytearray(open(path, 'rb').read())
    if data[:4] != b'RSC8':
        sys.exit(f'{path} is not a model file with an RSC8 header')
    return data


def cmd_slots(ps, path):
    data = load_model(path)
    donor = os.path.splitext(os.path.basename(path))[0].lower()
    slots = model_slots(data)
    names = slot_names(donor, {k for _, k, _ in slots})
    print(f'{path}: {len(slots)} texture slot records')
    for n, (at, key, check) in enumerate(slots):
        p, i = find(ps, key)
        where = f'{p.records[i].shape}' if p else 'not in any pool'
        print(f'  slot {n + 1:2d} (record 0x{at:X}): {key:016X} {names.get(key, "")}  {where}')


def parse_sel(slots, sel):
    """slot N, 0xRECORD or a texture key/name -> the slot records it means."""
    if sel.isdigit():
        n = int(sel)
        if not 1 <= n <= len(slots):
            sys.exit(f'there is no slot {n} (the model has {len(slots)})')
        return [slots[n - 1]]
    if sel.lower().startswith('0x') and len(sel) <= 8:
        at = int(sel, 16)
        hit = [x for x in slots if x[0] == at]
    else:
        key, _ = key_of(sel)
        hit = [x for x in slots if x[1] == key]
    if not hit:
        sys.exit(f'{sel} names no slot of this model (see: dgtex.py slots)')
    return hit


def _typ_tools():
    """VISE's archetype writer (scripts/stream-prop/map_types.py), with a rename that finds the name fields."""
    here = os.path.dirname(os.path.abspath(__file__))
    for d in (os.path.join(here, 'stream-prop'), os.environ.get('VISE_STREAM_PROP', '')):
        if d and os.path.isfile(os.path.join(d, 'map_types.py')):
            sys.path.insert(0, d)
            break
    import map_types as MT
    from rhash import joaat as J, mm3_64 as H

    def rename(m, at, donor, new):
        hits = [off for off in (8, 16, 24, 32, 40) if m.u64(at + off) == H(donor)]
        if not hits:
            raise SystemExit(f'the archetype of {donor} has no 64-bit name field')
        for off in hits:
            struct.pack_into('<Q', m.s, at + off, H(new))
        for f in ('name', 'assetName'):
            o = m.field('CBaseArchetypeDef', f)
            if m.u32(at + o) != J(donor):
                raise SystemExit(f'the archetype of {donor} has an unexpected {f}')
            struct.pack_into('<I', m.s, at + o, J(new))
        g = H('vise-addon:' + new)
        struct.pack_into('<Q', m.s, at + m.field('CBaseArchetypeDef', 'guid'), g)
        struct.pack_into('<Q', m.s, at + m.field('CBaseArchetypeDef', 'id'), g)
    MT._rename = rename
    return MT


TYP_VERSION = (0x0, 0x3)  # RSC8 version nibbles of archetype files (0x1F03), as the game takes them


def write_clone(ps, data, donor, ext, new, typ_path, outdir, plan):
    """plan: [(slot records, image, template key)]. Writes the model, the texture files and the archetype file."""
    stream = os.path.join(outdir, 'mods', 'stream')
    os.makedirs(os.path.join(stream, 'addon'), exist_ok=True)
    os.makedirs(os.path.join(outdir, 'plugins', 'texswap'), exist_ok=True)
    for n, (hit, image, tmpl) in enumerate(plan):
        tex = f'{new}_tex{n + 1}'
        out = os.path.join(outdir, 'plugins', 'texswap', tex + '.dgtex')
        cmd_make(ps, ['add', tex, f'{tmpl:016X}', image, out])
        newkey = read_dgtex(out)['key']
        name, m = tex, 0
        while mm3_64(name) != newkey:
            m += 1
            name = f'{tex}_{m}'
        for at, _, _ in hit:
            struct.pack_into('<I', data, at + 8, joaat(name))
            struct.pack_into('<Q', data, at + 24, newkey)
    model_out = os.path.join(stream, 'addon', new + ext)
    open(model_out, 'wb').write(bytes(data))
    MT = _typ_tools()
    stem = os.path.basename(typ_path).split('.')[0]
    typ_out = os.path.join(stream, stem + '.ztyp')
    if os.path.exists(typ_out):  # add to the copy an earlier clone made
        system = open(typ_out, 'rb').read()[16:]
    else:
        raw = open(typ_path, 'rb').read()
        system = raw[16:] if raw[:4] == b'RSC8' else raw
    typ = MT.add(system, donor, new)
    open(typ_out, 'wb').write(MT.resource(typ, *TYP_VERSION))
    print(f'{model_out}: model {new} (key {mm3_64(new):016X}), a copy of {donor}')
    print(f'{typ_out}: the stock archetype file + {new}')


def cmd_clone(ps, args):
    """clone MODEL NEW_NAME TYPFILE OUTDIR SEL=IMAGE[@TEMPLATE] ..."""
    if len(args) < 5:
        print(__doc__); return
    model_path, new, typ_path, outdir = args[:4]
    data = load_model(model_path)
    donor = os.path.splitext(os.path.basename(model_path))[0].lower()
    slots = model_slots(data)
    plan = []
    for a in args[4:]:
        sel, rest = a.split('=', 1)
        image, _, tmpl = rest.partition('@')
        hit = parse_sel(slots, sel)
        tkey = key_of(tmpl)[0] if tmpl else hit[0][1]
        if find(ps, tkey)[0] is None:
            sys.exit(f'{tkey:016X} is in no pool: give a texture to copy the size and format from (SEL=IMAGE@TEMPLATE)')
        plan.append((hit, image, tkey))
    write_clone(ps, data, donor, os.path.splitext(model_path)[1].lower(), new, typ_path, outdir, plan)


PROBE_COLOURS = [(230, 40, 40), (40, 170, 60), (40, 90, 230), (240, 200, 30), (200, 60, 200), (30, 200, 210),
                 (250, 130, 20), (140, 90, 40), (250, 250, 250), (20, 20, 20), (130, 200, 40), (120, 60, 200)]


def probe_image(n, size=512):
    """A square of one colour with the number n large in the middle, as a picture file."""
    from PIL import Image, ImageDraw, ImageFont
    c = PROBE_COLOURS[(n - 1) % len(PROBE_COLOURS)]
    im = Image.new('RGBA', (size, size), c + (255,))
    d = ImageDraw.Draw(im)
    try:
        font = ImageFont.truetype('arialbd.ttf', size // 2)
    except OSError:
        font = ImageFont.load_default(size=size // 2) if hasattr(ImageFont, 'load_default') else None
    ink = (0, 0, 0) if sum(c) > 380 else (255, 255, 255)
    for dx in range(0, size, size // 2):
        for dy in range(0, size, size // 2):
            d.text((dx + size // 4, dy + size // 4), str(n), fill=ink + (255,), font=font, anchor='mm')
    return im


def cmd_probe(ps, args):
    """probe MODEL NEW_NAME TYPFILE OUTDIR [SLOT ...]: a copy where every slot shows its own number and colour;
    with slot numbers, one copy per slot (NEW_NAME_sN) where only that slot is changed."""
    if len(args) < 4:
        print(__doc__); return
    model_path, new, typ_path, outdir = args[:4]
    if len(args) > 4:
        base = load_model(model_path)
        slots = model_slots(base)
        donor = os.path.splitext(os.path.basename(model_path))[0].lower()
        tmpdir = os.path.join(outdir, 'probe_pictures')
        os.makedirs(tmpdir, exist_ok=True)
        for sel in args[4:]:
            n = int(sel)
            rec = slots[n - 1]
            pic = os.path.join(tmpdir, f'slot{n}.png')
            probe_image(n).save(pic)
            name = f'{new}_s{n}'
            write_clone(ps, bytearray(base), donor, os.path.splitext(model_path)[1].lower(), name, typ_path, outdir,
                        [([rec], pic, rec[1])])
            print(f'  {name} (key {mm3_64(name):016X}): only slot {n} changed')
        return
    data = load_model(model_path)
    donor = os.path.splitext(os.path.basename(model_path))[0].lower()
    slots = model_slots(data)
    tmpdir = os.path.join(outdir, 'probe_pictures')
    os.makedirs(tmpdir, exist_ok=True)
    plan = []
    for n, rec in enumerate(slots, 1):
        if find(ps, rec[1])[0] is None:
            print(f'  slot {n}: {rec[1]:016X} is in no pool; left as it is')
            continue
        pic = os.path.join(tmpdir, f'slot{n}.png')
        probe_image(n).save(pic)
        plan.append(([rec], pic, rec[1]))
        print(f'  slot {n} (record 0x{rec[0]:X}, was {rec[1]:016X}) -> number {n}, colour {PROBE_COLOURS[(n - 1) % len(PROBE_COLOURS)]}')
    write_clone(ps, data, donor, os.path.splitext(model_path)[1].lower(), new, typ_path, outdir, plan)


MODEL_EXTS = ('.zft', '.zdr', '.ydr', '.yft', '.#ft', '.#dr')


def cmd_models(listing, keys):
    import json
    want = {key_of(k)[0]: k for k in keys}
    found = {}
    typs = {}
    with open(listing, encoding='utf-8', errors='replace') as f:
        for line in f:
            line = line.strip()
            if not line.startswith('{'):
                continue
            try:
                e = json.loads(line)
            except ValueError:
                continue
            path = e.get('path', '')
            base = path.rsplit('/', 1)[-1]
            stem, ext = os.path.splitext(base)
            if ext.lower() == '.ztyp':
                typs.setdefault(path.rsplit('/', 1)[0], []).append(path)
            if ext.lower() in MODEL_EXTS and mm3_64(stem) in want:
                found.setdefault(mm3_64(stem), []).append(path)
    for k, label in want.items():
        paths = found.get(k)
        if not paths:
            print(f'{label}: {k:016X}: no model file of that name in the listing')
            continue
        for p in paths:
            folder = p.rsplit('/', 1)[0]
            rpf = folder.rsplit('/', 1)
            meta = rpf[0] + '/' + rpf[1].replace('.rpf', '_metadata.rpf') if len(rpf) == 2 else ''
            print(f'{label}: {k:016X} = {os.path.splitext(p.rsplit("/", 1)[-1])[0]}')
            print(f'    model file: {p}')
            for t in typs.get(meta, []):
                print(f'    archetype file next to it: {t}')


# ---- build: marked objects -> copies with new textures -> swaps ------------------------------------
import json, shutil, subprocess

HERE = os.path.dirname(os.path.abspath(__file__))
CACHE = os.path.join(HERE, 'cache')


class Archives:
    """The game's archives through vicerpf, with a listing of levels.rpf kept in the cache."""
    def __init__(self, game, vicerpf):
        self.game, self.vr = game, vicerpf
        os.makedirs(CACHE, exist_ok=True)
        self.listing_path = os.path.join(CACHE, 'listing_levels.jsonl')
        if not os.path.exists(self.listing_path):
            print('Listing levels.rpf once (a minute or two)...')
            with open(self.listing_path, 'wb') as f:
                subprocess.run([self.vr, '--json', 'ls', os.path.join(game, 'levels.rpf'), '-r'], stdout=f, check=True)
        self.models, self.typs = {}, {}
        with open(self.listing_path, encoding='utf-8', errors='replace') as f:
            for line in f:
                if not line.startswith('{'):
                    continue
                try:
                    e = json.loads(line)
                except ValueError:
                    continue
                path = e.get('path', '')
                stem, ext = os.path.splitext(path.rsplit('/', 1)[-1])
                if ext.lower() in ('.zft', '.zdr'):
                    self.models.setdefault(mm3_64(stem), []).append(e)
                elif ext.lower() == '.ztyp':
                    self.typs.setdefault(path.rsplit('/', 1)[0], []).append(e)

    def model(self, key):
        es = self.models.get(key)
        return es[0] if es else None

    def typ_for(self, model_entry):
        folder = model_entry['path'].rsplit('/', 1)[0]
        up, rpf = folder.rsplit('/', 1)
        meta = up + '/' + rpf.replace('.rpf', '_metadata.rpf')
        es = self.typs.get(meta, [])
        return es[0] if len(es) == 1 else (es[0] if es else None)

    def extract(self, entry, outdir):
        name = entry['path'].rsplit('/', 1)[-1]
        tmp = os.path.join(CACHE, 'x')
        shutil.rmtree(tmp, ignore_errors=True)
        subprocess.run([self.vr, 'extract', os.path.join(self.game, 'levels.rpf'), '-r', '-p', name, '-o', tmp],
                       check=True, stdout=subprocess.DEVNULL)
        want = os.path.normcase(os.path.join(tmp, *entry['path'].split('/')))
        for dp, _, fs in os.walk(tmp):
            for fn in fs:
                p = os.path.join(dp, fn)
                if os.path.normcase(p) == want:
                    os.makedirs(outdir, exist_ok=True)
                    dst = os.path.join(outdir, fn)
                    shutil.copyfile(p, dst)
                    return dst
        raise SystemExit(f'vicerpf did not extract {entry["path"]}')

    def header(self, entry, body_len):
        """The RSC8 header of a model, from its archive's table of contents (vicerpf leaves it out)."""
        parent = entry['path'].rsplit('/', 1)[0]
        toc = subprocess.run([self.vr, 'toc', os.path.join(self.game, parent.split('/', 1)[0]) + '/' + parent.split('/', 1)[1]],
                             capture_output=True, check=True).stdout
        want = entry['offset'] >> 4
        for i in range(12, len(toc) - 4, 4):
            if struct.unpack_from('<I', toc, i)[0] == want:
                sf, gf = struct.unpack_from('<II', toc, i - 12)
                if (sf & 0x7FFFFFF0) + (gf & 0xFFFFFFF0) == body_len:
                    return struct.pack('<4I', 0x38435352, 0x1F00 | (sf & 0xF) << 4 | (gf & 0xF), sf, gf)
        raise SystemExit(f'could not find the header of {entry["path"]} in its archive\'s table of contents')


def full_model(arch, entry):
    """The model as a loose file (header included), kept in the cache."""
    name = entry['path'].rsplit('/', 1)[-1]
    out = os.path.join(CACHE, 'models', name)
    if not os.path.exists(out):
        raw = open(arch.extract(entry, os.path.join(CACHE, 'raw')), 'rb').read()
        os.makedirs(os.path.dirname(out), exist_ok=True)
        open(out, 'wb').write(arch.header(entry, len(raw)) + raw)
    return out


def stock_typ(arch, entry):
    name = entry['path'].rsplit('/', 1)[-1]
    out = os.path.join(CACHE, 'typ', name)
    if not os.path.exists(out):
        os.makedirs(os.path.dirname(out), exist_ok=True)
        shutil.copyfile(arch.extract(entry, os.path.join(CACHE, 'raw')), out)
    return out


def parse_choice(text):
    """Numbers typed (2,7) or preview pictures dragged in (their names start with the number): the numbers."""
    import re
    nums = []
    for part in re.findall(r'"[^"]+"|\S+', text.replace(',', ' ')):
        part = part.strip('"')
        if part.isdigit():
            nums.append(int(part))
        else:
            m = re.match(r'(\d+)_', re.split(r'[\\/]', part)[-1])
            if m:
                nums.append(int(m.group(1)))
    return nums


def ask(prompt):
    try:
        return input(prompt).strip()
    except EOFError:
        return ''


def cmd_build(ps, args):
    opt = {'--game': GAME, '--vodka': os.environ.get('DGTEX_VODKA', os.path.join(os.path.dirname(GAME), 'Vodka')),
           '--vicerpf': os.path.join(HERE, 'vicerpf.exe')}
    for i in range(0, len(args) - 1, 2):
        opt[args[i]] = args[i + 1]
    vodka, game = opt['--vodka'], opt['--game']
    store_path = os.path.join(vodka, 'scripts', '.data', 'texswap.json')
    state_path = os.path.join(vodka, 'plugins', 'texswap', 'texswap_build.json')
    store = json.load(open(store_path, encoding='utf-8')) if os.path.exists(store_path) else {}
    state = json.load(open(state_path, encoding='utf-8')) if os.path.exists(state_path) else {'copies': [], 'generated': []}
    requests = store.get('requests') or []
    still_marked = []
    print(f'{len(requests)} object(s) marked in the game, {len(state["copies"])} copy/copies made before')
    arch = Archives(game, opt['--vicerpf'])

    # 1. new copies for the marked objects
    for r in requests:
        key = int(str(r['model']), 16)
        entry = arch.model(key)
        if entry is None:
            print(f'\n{r["model"]}: no model of that key in levels.rpf; skipped (the mark is kept)')
            still_marked.append(r)
            continue
        donor = os.path.splitext(entry['path'].rsplit('/', 1)[-1])[0]
        tentry = arch.typ_for(entry)
        if tentry is None:
            print(f'\n{donor}: no archetype file found next to it; skipped (the mark is kept)')
            still_marked.append(r)
            continue
        model_file = full_model(arch, entry)
        data = load_model(model_file)
        slots = model_slots(data)
        names = slot_names(donor, {k for _, k, _ in slots})
        groups = collections.OrderedDict()
        for at, k, _ in slots:
            groups.setdefault(k, []).append(at)
        print(f'\n{donor} at {r["at"][0]:.1f}, {r["at"][1]:.1f}, {r["at"][2]:.1f}: its textures')
        keys = list(groups)
        prev = os.path.join(CACHE, 'preview', donor)
        shutil.rmtree(prev, ignore_errors=True)
        os.makedirs(prev, exist_ok=True)
        shown_any = False
        for n, k in enumerate(keys, 1):
            shown_any |= texture_png(ps, k, os.path.join(prev, f'{n:02d}_{k:016X}.png'))
        if shown_any:
            print(f'  (pictures of them, by number: {prev}; a missing one could not be read)')
            if os.name == 'nt':
                os.startfile(prev)
        colour = []
        for n, k in enumerate(keys, 1):
            p, i = find(ps, k)
            shape = p.records[i].shape if p else 'not in a pool (cannot be changed)'
            nm = names.get(k, '')
            if nm.endswith(('_ab', '_d')) and p:
                colour.append(n)
            print(f'  {n:2d}. {k:016X} {nm:34s} {shape}  ({len(groups[k])} slot(s))')
        sel = ask(f'Which to change? Type numbers (2,7) or drag in their preview pictures (Enter = {",".join(map(str, colour)) or "none"}, s = skip): ')
        if sel.lower() == 's':
            print('  skipped (the mark is kept for next time)')
            still_marked.append(r)
            continue
        nums = parse_choice(sel) if sel else colour
        if sel and not nums:
            print('  (that answer named no texture: type numbers like 2,7 or drag in the preview pictures)')
        picks = []
        for n in nums:
            if not 1 <= n <= len(keys):
                continue
            k = keys[n - 1]
            if find(ps, k)[0] is None:
                print(f'  {n}: not in a pool; left as it is')
                continue
            img = ask(f'  Picture for {n} ({names.get(k, "") or f"{k:016X}"}) - drag the file here, or color:R,G,B: ').strip('"')
            if not img:
                continue
            if not img.lower().startswith('color:'):
                if not os.path.isfile(img):
                    print('  no such file; left as it is')
                    continue
                os.makedirs(os.path.join(CACHE, 'images'), exist_ok=True)
                kept = os.path.join(CACHE, 'images', f'{len(state["copies"]) + 1:03d}_{n}_' + os.path.basename(img))
                shutil.copyfile(img, kept)
                img = kept
            picks.append({'key': f'{k:016X}', 'image': img})
        if not picks:
            print('  nothing chosen; the mark is kept for next time')
            still_marked.append(r)
            continue
        name = f'ts{len(state["copies"]) + 1:03d}_{donor}'[:60]
        state['copies'].append({'name': name, 'donor': donor, 'model_file': model_file, 'typ_entry': tentry,
                                'picks': picks, 'swap': {'model': r['model'], 'at': r['at'], 'rot': r['rot']}})
        print(f'  -> {name}')

    # 2. rebuild everything the tool makes
    for f in state.get('generated', []):
        if os.path.exists(f):
            os.remove(f)
    gen = []
    stream = os.path.join(vodka, 'mods', 'stream')
    bases = state.setdefault('bases', {})
    for c in state['copies']:
        tname = c['typ_entry']['path'].rsplit('/', 1)[-1]
        if tname not in bases:
            live = os.path.join(stream, tname)
            if os.path.exists(live):  # a file made by something else (an earlier test): build on top of it
                keep = os.path.join(CACHE, 'base', tname)
                os.makedirs(os.path.dirname(keep), exist_ok=True)
                shutil.copyfile(live, keep)
                bases[tname] = keep
                print(f'{tname}: an earlier version is in mods\\stream; its archetypes are kept')
            else:
                bases[tname] = stock_typ(arch, c['typ_entry'])
    tmp_out = os.path.join(CACHE, 'out')
    shutil.rmtree(tmp_out, ignore_errors=True)
    for c in state['copies']:
        data = load_model(c['model_file'])
        slots = model_slots(data)
        plan = []
        for p in c['picks']:
            k = int(p['key'], 16)
            hit = [x for x in slots if x[1] == k]
            if hit:
                plan.append((hit, p['image'], k))
        tname = c['typ_entry']['path'].rsplit('/', 1)[-1]
        write_clone(ps, data, c['donor'], os.path.splitext(c['model_file'])[1].lower(), c['name'], bases[tname], tmp_out, plan)
    if os.path.isdir(tmp_out):
        for dp, _, fs in os.walk(tmp_out):
            for fn in fs:
                src = os.path.join(dp, fn)
                dst = os.path.join(vodka, os.path.relpath(src, tmp_out))
                os.makedirs(os.path.dirname(dst), exist_ok=True)
                shutil.copyfile(src, dst)
                gen.append(dst)
    state['generated'] = gen
    os.makedirs(os.path.dirname(state_path), exist_ok=True)
    json.dump(state, open(state_path, 'w', encoding='utf-8'), indent=1)

    # 3. the swaps for the game script; the marks are done with
    store['swaps'] = [dict(c['swap'], copy=c['name']) for c in state['copies']]
    store['requests'] = still_marked
    os.makedirs(os.path.dirname(store_path), exist_ok=True)
    json.dump(store, open(store_path, 'w', encoding='utf-8'))
    print(f'\nDone: {len(state["copies"])} copy/copies, {len(gen)} files written. Start the game.')


CODECS = {0: 'stored', 8: 'zlib', 1: 'BCPack BC1', 2: 'BCPack BC2', 3: 'BCPack BC3', 4: 'BCPack BC4', 5: 'BCPack BC5',
          6: 'BCPack BC6H', 7: 'BCPack BC7'}


def cmd_where(ps, path):
    import dgtex_layout as L
    data = load_model(path)
    donor = os.path.splitext(os.path.basename(path))[0].lower()
    slots = model_slots(data)
    names = slot_names(donor, {k for _, k, _ in slots})
    recs = {at for at, _, _ in slots}
    groups = collections.OrderedDict()
    for at, k, _ in slots:
        groups.setdefault(k, []).append(at)
    print(f'{path}: {len(groups)} textures')
    for n, (k, ats) in enumerate(groups.items(), 1):
        kb = struct.pack('<Q', k)
        inside = [i for i in range(len(data) - 8) if data[i:i + 8] == kb and not any(a <= i < a + 32 for a in recs)]
        p, i = find(ps, k)
        if p:
            r = p.records[i]
            try:
                size = L.layout_for(r).size
            except ValueError:
                size = p.span(r)
            codecs = sorted({CODECS.get(c, str(c)) for _, _, c, _, _ in p.pieces(r.address, size)}) if r.address is not None else ['no data']
            where = f'{p.rel}: {r.shape}, stored as {", ".join(codecs)}'
        else:
            where = 'in no pool'
        extra = f'; the model file also names it at {", ".join(hex(x) for x in inside[:4])}' if inside else ''
        print(f'  {n:2d}. {k:016X} {names.get(k, ""):34s} {where}{extra}')

def main():
    global GAME
    if '--game' in sys.argv[2:-1]:  # build --game DIR: read the pools from that game folder too
        GAME = sys.argv[sys.argv.index('--game', 2) + 1]
    if len(sys.argv) >= 3 and sys.argv[1] == 'models':
        cmd_models(sys.argv[2], sys.argv[3:]); return
    if len(sys.argv) >= 2 and sys.argv[1] == 'show':
        cmd_show(sys.argv[2], sys.argv[3]); return
    if len(sys.argv) < 2 or sys.argv[1] not in ('formats', 'info', 'check', 'export', 'codecs', 'make', 'slots', 'clone', 'probe', 'build', 'where'):
        print(__doc__); return
    ps = pools()
    print(f'read {len(ps)} pools under {GAME}')
    if sys.argv[1] == 'formats':
        cmd_formats(ps)
    elif sys.argv[1] == 'slots':
        cmd_slots(ps, sys.argv[2])
    elif sys.argv[1] == 'where':
        cmd_where(ps, sys.argv[2])
    elif sys.argv[1] == 'build':
        cmd_build(ps, sys.argv[2:])
    elif sys.argv[1] == 'probe':
        cmd_probe(ps, sys.argv[2:])
    elif sys.argv[1] == 'clone':
        cmd_clone(ps, sys.argv[2:])
    elif sys.argv[1] == 'make':
        cmd_make(ps, sys.argv[2:])
    elif sys.argv[1] == 'codecs':
        cmd_codecs(ps)
    elif sys.argv[1] == 'check':
        cmd_check(ps)
    elif sys.argv[1] == 'export':
        cmd_export(ps, sys.argv[2], sys.argv[3:] or pick(ps))
    else:
        cmd_info(ps, sys.argv[2:])


if __name__ == '__main__':
    main()
