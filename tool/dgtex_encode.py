"""Encoders for dgtex: an RGBA picture -> a texture's levels in BC1, BC3, BC4, BC5, BC7 or 8-bit RGBA/BGRA.
Colour values are stored as they are in the picture (sRGB formats expect sRGB pictures). numpy only."""
import numpy as np


def mip_chain(rgba, width, height, mips):
    """rgba: HxWx4 float 0-255 at width x height. Levels by 2x2 averaging; colour weighted by alpha."""
    out = [rgba]
    cur = rgba
    for _ in range(1, mips):
        h, w = cur.shape[:2]
        nh, nw = max(h // 2, 1), max(w // 2, 1)
        c = cur[:nh * 2 if h > 1 else 1, :nw * 2 if w > 1 else 1]
        fy, fx = (2 if h > 1 else 1), (2 if w > 1 else 1)
        c = c.reshape(nh, fy, nw, fx, 4)
        a = c[..., 3:4]
        asum = a.sum((1, 3))
        csum = (c[..., :3] * a).sum((1, 3))
        plain = c[..., :3].mean((1, 3))
        col = np.where(asum > 0, csum / np.maximum(asum, 1e-6), plain)
        cur = np.concatenate([col, asum / (fy * fx)], axis=-1)
        out.append(cur)
    return out


def blocks(img, channels):
    """HxWxC -> (rows, cols, 16, C), padding by repeating edges to a multiple of 4."""
    h, w = img.shape[:2]
    p = np.pad(img[..., channels], ((0, (-h) % 4), (0, (-w) % 4), (0, 0)), mode='edge')
    H, W = p.shape[0] // 4, p.shape[1] // 4
    return p.reshape(H, 4, W, 4, len(channels)).transpose(0, 2, 1, 3, 4).reshape(H, W, 16, len(channels))


def _axis(px):
    """Principal axis of each block's points (..., 16, C) by a few power iterations."""
    mean = px.mean(-2, keepdims=True)
    d = px - mean
    cov = np.einsum('...ki,...kj->...ij', d, d)
    v = np.ones(cov.shape[:-1])
    v /= np.linalg.norm(v, axis=-1, keepdims=True)
    for _ in range(8):
        v = np.einsum('...ij,...j->...i', cov, v)
        n = np.linalg.norm(v, axis=-1, keepdims=True)
        v = np.where(n > 1e-9, v / np.maximum(n, 1e-9), 1 / np.sqrt(px.shape[-1]))
    return mean[..., 0, :], v


def _to565(c):
    c = np.clip(np.rint(c), 0, 255).astype(np.int64)
    return ((c[..., 0] * 31 + 127) // 255) << 11 | ((c[..., 1] * 63 + 127) // 255) << 5 | ((c[..., 2] * 31 + 127) // 255)


def _from565(v):
    return np.stack([(v >> 11 & 31) * 255 / 31, (v >> 5 & 63) * 255 / 63, (v & 31) * 255 / 31], -1)


def bc1(rgba, punch=True):
    """(H,W,16,4) blocks -> (H,W) of 8-byte BC1 blocks. With punch, alpha < 128 becomes see-through."""
    px = rgba[..., :3]
    opaque = rgba[..., 3] >= 128 if punch else np.ones(rgba.shape[:-1], bool)
    w = opaque[..., None].astype(float)
    cnt = np.maximum(w.sum(-2, keepdims=True), 1)
    mean = (px * w).sum(-2, keepdims=True) / cnt
    d = (px - mean) * w
    cov = np.einsum('...ki,...kj->...ij', d, d)
    v = np.ones(cov.shape[:-1]) / np.sqrt(3)
    for _ in range(8):
        v2 = np.einsum('...ij,...j->...i', cov, v)
        n = np.linalg.norm(v2, axis=-1, keepdims=True)
        v = np.where(n > 1e-9, v2 / np.maximum(n, 1e-9), v)
    t = np.einsum('...ki,...i->...k', px - mean, v)
    big, small = np.where(opaque, t, -1e9).max(-1), np.where(opaque, t, 1e9).min(-1)
    big, small = np.where(big < -1e8, 0, big), np.where(small > 1e8, 0, small)
    e_hi = mean[..., 0, :] + v * big[..., None]
    e_lo = mean[..., 0, :] + v * small[..., None]
    c_hi, c_lo = _to565(e_hi), _to565(e_lo)
    any_clear = (~opaque).any(-1)
    # 4-colour blocks need c0 > c1; 3-colour (see-through) blocks need c0 <= c1.
    c0 = np.where(any_clear, np.minimum(c_hi, c_lo), np.maximum(c_hi, c_lo))
    c1 = np.where(any_clear, np.maximum(c_hi, c_lo), np.minimum(c_hi, c_lo))
    same = (c0 == c1) & ~any_clear
    p0, p1 = _from565(c0), _from565(c1)
    pal4 = np.stack([p0, p1, (2 * p0 + p1) / 3, (p0 + 2 * p1) / 3], -2)
    pal3 = np.stack([p0, p1, (p0 + p1) / 2, np.full_like(p0, 1e6)], -2)
    pal = np.where(any_clear[..., None, None], pal3, pal4)
    dist = ((px[..., :, None, :] - pal[..., None, :, :]) ** 2).sum(-1)
    idx = dist.argmin(-1)
    idx = np.where(opaque, idx, 3)
    idx = np.where(same[..., None], 0, idx)
    bits = (idx.astype(np.uint64) << (2 * np.arange(16, dtype=np.uint64))).sum(-1)
    out = c0.astype(np.uint64) | (c1.astype(np.uint64) << 16) | (bits << 32)
    return out.astype('<u8')


def bc4(ch):
    """(H,W,16) one channel 0-255 -> (H,W) 8-byte BC4 blocks (8-value mode)."""
    lo, hi = np.rint(ch.min(-1)).astype(np.int64), np.rint(ch.max(-1)).astype(np.int64)
    same = hi == lo
    hi = np.where(same, np.minimum(lo + 1, 255), hi)
    lo = np.where(same & (hi == lo), lo - 1, lo)
    a0, a1 = hi, lo   # a0 > a1: 8 values
    pal = np.stack([a0, a1] + [((7 - k) * a0 + k * a1) / 7 for k in range(1, 7)], -1).astype(float)
    idx = np.abs(ch[..., :, None] - pal[..., None, :]).argmin(-1).astype(np.uint64)
    bits = (idx << (3 * np.arange(16, dtype=np.uint64))).sum(-1)
    out = a0.astype(np.uint64) | (a1.astype(np.uint64) << 8) | (bits << 16)
    return out.astype('<u8')


def bc7_mode6(rgba):
    """(H,W,16,4) -> (H,W,16) bytes of BC7 mode 6 blocks (RGBA, one subset, 4-bit indices)."""
    mean, v = _axis(rgba)
    t = np.einsum('...ki,...i->...k', rgba - mean[..., None, :], v)
    e0 = mean + v * t.min(-1)[..., None]
    e1 = mean + v * t.max(-1)[..., None]
    q = []
    for e in (e0, e1):
        e = np.clip(e, 0, 255)
        best = None
        for p in (0, 1):
            c7 = np.clip(np.rint((e - p) / 2), 0, 127).astype(np.int64)
            err = ((c7 * 2 + p - e) ** 2).sum(-1)
            cand = (c7, np.full(c7.shape[:-1], p), err)
            best = cand if best is None else tuple(np.where((cand[2] < best[2])[..., None] if i == 0 else cand[2] < best[2], cand[i], best[i]) for i in range(3))
        q.append(best)
    (c0, p0, _), (c1, p1, _) = q
    v0, v1 = (c0 * 2 + p0[..., None]).astype(float), (c1 * 2 + p1[..., None]).astype(float)
    w = np.array([0, 4, 9, 13, 17, 21, 26, 30, 34, 38, 43, 47, 51, 55, 60, 64]) / 64
    pal = v0[..., None, :] * (1 - w[:, None]) + v1[..., None, :] * w[:, None]
    idx = ((rgba[..., :, None, :] - pal[..., None, :, :]) ** 2).sum(-1).argmin(-1)
    flip = idx[..., 0] >= 8   # the first index has 3 bits: its top bit must be 0
    c0, c1 = np.where(flip[..., None], c1, c0), np.where(flip[..., None], c0, c1)
    p0, p1 = np.where(flip, p1, p0), np.where(flip, p0, p1)
    idx = np.where(flip[..., None], 15 - idx, idx)
    H, W = idx.shape[:2]
    out = np.zeros((H, W, 16), np.uint8)
    for y in range(H):
        for x in range(W):
            bits, n = 1 << 6, 7   # mode 6: six 0 bits then a 1
            for ch in range(4):
                for c in (c0, c1):
                    bits |= int(c[y, x, ch]) << n; n += 7
            bits |= int(p0[y, x]) << n; n += 1
            bits |= int(p1[y, x]) << n; n += 1
            for k in range(16):
                width = 3 if k == 0 else 4
                bits |= int(idx[y, x, k]) << n; n += width
            out[y, x] = np.frombuffer(bits.to_bytes(16, 'little'), np.uint8)
    return out


def encode_level(img, fmt):
    """img: HxWx4 float 0-255 for one level -> rows of element bytes, as the layout's place() wants."""
    if fmt in (71, 72):
        b = bc1(blocks(img, [0, 1, 2, 3]))
    elif fmt in (77, 78):
        bl = blocks(img, [0, 1, 2, 3])
        b = np.concatenate([bc4(bl[..., 3])[..., None].view(np.uint8).reshape(*bl.shape[:2], 8),
                            bc1(bl, punch=False)[..., None].view(np.uint8).reshape(*bl.shape[:2], 8)], -1)
    elif fmt == 80:
        b = bc4(blocks(img, [0])[..., 0])
    elif fmt == 83:
        bl = blocks(img, [0, 1])
        b = np.concatenate([bc4(bl[..., 0])[..., None].view(np.uint8).reshape(*bl.shape[:2], 8),
                            bc4(bl[..., 1])[..., None].view(np.uint8).reshape(*bl.shape[:2], 8)], -1)
    elif fmt in (98, 99):
        b = bc7_mode6(blocks(img, [0, 1, 2, 3]))
    elif fmt in (28, 29):
        b = np.clip(np.rint(img), 0, 255).astype(np.uint8)
    elif fmt in (87, 91):
        b = np.clip(np.rint(img[..., [2, 1, 0, 3]]), 0, 255).astype(np.uint8)
    else:
        raise ValueError(f'format {fmt} has no encoder yet')
    b = np.ascontiguousarray(b)
    return [bytes(row.tobytes()) for row in b]
