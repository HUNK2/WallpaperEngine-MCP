"""Cut parts out of a picture along rough outlines, and fill what was hidden behind them.

Works on float arrays: pictures are height x width x 3 from 0 to 1, masks height x width from 0 to 1.
"""
import warnings

import numpy as np
from PIL import Image, ImageDraw
from scipy import ndimage, sparse
from scipy.cluster.vq import kmeans2
from scipy.sparse.linalg import cg
from scipy.spatial import cKDTree

WORK = 420  # longest side, in pixels, of the small copies that the slow steps run on


def array(im):
    return np.asarray(im, np.float32) / 255


def picture(a):
    return Image.fromarray((np.clip(a, 0, 1) * 255 + 0.5).astype(np.uint8))


def resize(a, size, how=Image.BILINEAR):
    """size is (width, height)"""
    if a.ndim == 2:
        return np.asarray(Image.fromarray(a.astype(np.float32)).resize(size, how))
    return np.dstack([resize(a[..., c], size, how) for c in range(a.shape[2])])


def drawn(outline, size):
    """The area inside an outline of fractions, as a mask."""
    w, h = size
    im = Image.new("L", (w, h))
    ImageDraw.Draw(im).polygon([(x * w, y * h) for x, y in outline], fill=255)
    return array(im)


def color_odds(pixels, inside, outside):
    """How likely each pixel belongs inside, judged by its color alone."""
    rng = np.random.default_rng(1)

    def distance(sample):
        sample = sample[rng.choice(len(sample), min(len(sample), 4000), replace=False)].astype(np.float64)
        k = min(8, len(sample))
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")  # fewer colors than groups is fine
            centers, label = kmeans2(sample, sample[rng.choice(len(sample), k, replace=False)], iter=12, minit="matrix")
        best = np.full(len(pixels), 1e9)
        for i in range(k):
            own = sample[label == i]
            if len(own) < 3:
                continue
            spread = own.var(0) + 0.0012
            best = np.minimum(best, ((pixels - centers[i]) ** 2 / spread).sum(1) + np.log(spread).sum() - 2 * np.log(len(own) / len(sample)))
        return best
    return 1 / (1 + np.exp(np.clip((distance(inside) - distance(outside)) / 2, -30, 30)))


def snap(rgb, outline, reach, keep=(), drop=(), front=None):
    """Move a rough outline to the real edge within `reach` (a fraction of the longer side). Returns a soft mask.

    `keep` and `drop` are points on the part and on background inside the outline, such as the
    gaps between strands of hair. With them, color decides everywhere inside the outline.
    `front` is what parts in front cover: those pixels say nothing about this part or its surroundings.
    """
    H, W = rgb.shape[:2]
    rough, pointed = drawn(outline, (W, H)), bool(len(keep) or len(drop))
    if not reach and not pointed:
        return ndimage.gaussian_filter(rough, 0.8)
    ys, xs = np.nonzero(rough > 0.5)
    if not len(ys):
        raise ValueError("An outline covers no pixels of the picture.")
    pad = int(reach * max(H, W) * 2.5) + 8
    y0, y1, x0, x1 = max(0, ys.min() - pad), min(H, ys.max() + pad), max(0, xs.min() - pad), min(W, xs.max() + pad)
    crop, area = rgb[y0:y1, x0:x1], rough[y0:y1, x0:x1]
    ratio = min(1, WORK / max(crop.shape[:2]))
    size = max(8, round(crop.shape[1] * ratio)), max(8, round(crop.shape[0] * ratio))
    small, inside = resize(crop, size), resize(area, size) > 0.5
    r = max(1.5, reach * max(H, W) * ratio)
    deep, out = ndimage.distance_transform_edt(inside), ndimage.distance_transform_edt(~inside)
    covered = resize(front[y0:y1, x0:x1], size) > 0.3 if front is not None else np.zeros(inside.shape, bool)
    sure_in, sure_out = (deep > min(r, deep.max() * 0.6)) & ~covered, (out > r) & ~covered
    if sure_in.sum() < 4 or sure_out.sum() < 4:
        mask = inside.astype(np.float32)
    else:
        flat = small.reshape(-1, 3)
        usual = np.clip(0.5 + (deep - out) / (2 * r), 0.02, 0.98)
        if pointed:
            on, off = (spots(p, (W, H), (x0, y0), ratio, inside.shape) for p in (keep, drop))
            if on.any():
                odds = nearer(small, small[on], small[off | sure_out])
                usual = np.where(inside | (out <= r), odds, 0)
            else:  # only background was pointed at: work as usual, but without what looks like it
                allowed = nearer(small, None, small[off])
                odds = color_odds(flat, small[sure_in], small[sure_out]).reshape(inside.shape) * allowed
                usual = np.minimum(usual, allowed)
            sure_in, sure_out = on | (sure_in & ((odds if on.any() else allowed) > 0.8) & ~off), sure_out | off
        else:
            odds = color_odds(flat, small[sure_in], small[sure_out]).reshape(inside.shape)
        odds, usual = np.where(covered, 0.5, odds), np.where(covered, inside, usual)
        mask = solve(small, odds, sure_in, sure_out, usual, pointed)
    # the small mask follows the full picture's edges again
    big = np.clip(guided(crop.mean(2), resize(mask.astype(np.float32), (crop.shape[1], crop.shape[0]), Image.BICUBIC), max(2, round(1.5 / ratio)), 2e-4), 0, 1)
    big = np.clip((big - 0.2) / 0.6, 0, 1)
    whole = np.zeros((H, W), np.float32)
    whole[y0:y1, x0:x1] = big
    return whole


def contradiction(im, keep, drop):
    """A (keep, drop) pair of points with nearly the same color, which would cancel each other out, or None."""
    rgb = array(im.convert("RGB"))
    H, W = rgb.shape[:2]

    def color(p):
        x, y = min(W - 1, max(0, int(p[0] * W))), min(H - 1, max(0, int(p[1] * H)))
        return np.median(rgb[max(0, y - 2):y + 3, max(0, x - 2):x + 3].reshape(-1, 3), axis=0)
    return next(((k, d) for k in keep for d in drop if np.abs(color(k) - color(d)).max() < 0.05), None)


def spots(points, size, corner, ratio, shape):
    """Small discs around points given as fractions of the whole picture."""
    out = np.zeros(shape, bool)
    yy, xx = np.mgrid[:shape[0], :shape[1]]
    for x, y in points:
        out |= np.hypot(xx - (x * size[0] - corner[0]) * ratio, yy - (y * size[1] - corner[1]) * ratio) <= max(1.5, 0.006 * max(size) * ratio)
    return out


def nearer(rgb, on, off):
    """How much closer each pixel's color is to the colors pointed at as the part than to the others."""
    def far(sample):
        sample = sample[np.random.default_rng(5).choice(len(sample), min(len(sample), 5000), replace=False)]
        return cKDTree(sample).query(rgb, k=min(3, len(sample)))[0].reshape(*rgb.shape[:2], -1).mean(2)
    b = far(off)
    if on is None:
        return 1 / (1 + np.exp((0.1 - b) / 0.02))
    a = far(on)
    return 1 / (1 + np.exp(8 * (a - b) / (a + b + 0.02)))


def solve(rgb, odds, sure_in, sure_out, nearness, pointed):
    """Spread certainty between neighbours of similar color; a border is cheapest along a real edge."""
    h, w = odds.shape
    n, ids = h * w, np.arange(h * w).reshape(h, w)
    rows, cols, links = [], [], []
    for a, b, d in ((ids[:, :-1], ids[:, 1:], ((rgb[:, 1:] - rgb[:, :-1]) ** 2).sum(2)), (ids[:-1], ids[1:], ((rgb[1:] - rgb[:-1]) ** 2).sum(2))):
        weight = np.exp(-d / (2 * d.mean() + 1e-5)) + 1e-4
        rows.append(a.ravel()), cols.append(b.ravel()), links.append(weight.ravel())
    rows, cols, links = map(np.concatenate, (rows, cols, links))
    grid = sparse.coo_matrix((np.r_[links, links], (np.r_[rows, cols], np.r_[cols, rows])), (n, n)).tocsr()
    pull = np.full(n, 0.15 if pointed else 0.02)
    want = (0.75 * odds + 0.25 * nearness).ravel().copy()
    pull[sure_in.ravel() | sure_out.ravel()] = 100
    want[sure_in.ravel()], want[sure_out.ravel()] = 1, 0
    system = sparse.diags(np.asarray(grid.sum(1)).ravel() + pull) - grid
    found, _ = cg(system, pull * want, x0=want, rtol=1e-4, maxiter=800, M=sparse.diags(1 / system.diagonal()))
    mask = found.reshape(h, w)
    # keep what hangs together with the sure inside, and no pinholes
    label, _ = ndimage.label(mask > 0.5)
    good = np.isin(label, np.unique(label[sure_in & (label > 0)]))
    mask = np.where((mask > 0.5) & ~good, 0, mask)
    holes = ndimage.binary_fill_holes(mask > 0.5) & (mask <= 0.5)
    label, count = ndimage.label(holes)
    for i in range(1, count + 1):
        if (label == i).sum() < h * w * 0.0006:
            mask[label == i] = 1
    return np.clip((mask - 0.5) * 2.2 + 0.5, 0, 1)


def guided(guide, mask, r, eps):
    """Guided filter: smooths a mask but keeps the steps of the guide picture."""
    def mean(a):
        return ndimage.uniform_filter(a, 2 * r + 1)
    guide, mask = guide.astype(np.float64), mask.astype(np.float64)
    g, m = mean(guide), mean(mask)
    slope = (mean(guide * mask) - g * m) / (mean(guide * guide) - g * g + eps)
    return (mean(slope) * guide + mean(m - slope * g)).astype(np.float32)


def spread(rgb, known):
    """Colors of the known area carried outward, so edges never mix with what was behind them."""
    out, weight = rgb * known[..., None], known.astype(np.float32)
    levels = [(out, weight)]
    while min(levels[-1][1].shape) > 2:
        c, k = levels[-1]
        size = max(1, (k.shape[1] + 1) // 2), max(1, (k.shape[0] + 1) // 2)
        levels.append((resize(c, size, Image.BOX), resize(k, size, Image.BOX)))
    c, k = levels[-1]
    color = c / np.maximum(k, 1e-6)[..., None]
    for c, k in reversed(levels[:-1]):
        color = resize(color, (k.shape[1], k.shape[0]))
        own = np.clip(k * 4, 0, 1)[..., None]
        color = color * (1 - own) + c / np.maximum(k, 1e-6)[..., None] * own
    return color


def fill(rgb, hole, avoid=None):
    """Paint over `hole` with pieces of the rest of the picture that fit (a small PatchMatch). Nothing is taken from `avoid`."""
    H, W = hole.shape
    hole = ndimage.binary_dilation(hole > 0.02, iterations=max(1, round(max(H, W) / 500)))
    if not hole.any() or hole.all():
        return rgb
    gone = hole if avoid is None else hole | avoid
    if gone.all():
        return rgb
    smooth = spread(rgb, (~gone).astype(np.float32))
    ys, xs = np.nonzero(hole)
    reach = int(max(np.ptp(ys), np.ptp(xs)) * 0.9 + 0.06 * max(H, W))
    y0, y1, x0, x1 = max(0, ys.min() - reach), min(H, ys.max() + reach + 1), max(0, xs.min() - reach), min(W, xs.max() + reach + 1)
    ch, cw = y1 - y0, x1 - x0
    ratio = min(1, WORK / max(ch, cw))
    sizes = [(max(16, round(cw * ratio * s)), max(16, round(ch * ratio * s)), n) for s, n in ((0.09, 12), (0.18, 8), (0.36, 5), (0.7, 2))]
    rng, offset, small = np.random.default_rng(2), None, None
    for *size, rounds in sizes:
        full, gap, wanted = resize(rgb[y0:y1, x0:x1], size, Image.BOX), *(resize(m[y0:y1, x0:x1].astype(np.float32), size, Image.BOX) > 0.01 for m in (gone, hole))
        start = resize(smooth[y0:y1, x0:x1], size, Image.BOX) if small is None else resize(small, size)
        small, offset = match(np.where(gap[..., None], start, full), gap, offset, rng, rounds=rounds, wanted=wanted)
        if offset is None:
            return np.where(hole[..., None], smooth, rgb)
    # the same pieces at full size, so the filling is as sharp as the picture
    gh, gw = offset.shape[:2]
    yy, xx = np.mgrid[y0:y1, x0:x1][:, hole[y0:y1, x0:x1]]
    total, votes = np.zeros((len(yy), 3), np.float32), 0
    for dy, dx in ((0, 0), (-1, 0), (1, 0), (0, -1), (0, 1)):  # neighbours vote, which hides the seams
        gy = np.clip(((yy - y0 + 0.5) * gh / ch).astype(int) + dy, 0, gh - 1)
        gx = np.clip(((xx - x0 + 0.5) * gw / cw).astype(int) + dx, 0, gw - 1)
        sy = np.clip(yy + np.round(offset[gy, gx, 0] * ch / gh).astype(int), 0, H - 1)
        sx = np.clip(xx + np.round(offset[gy, gx, 1] * cw / gw).astype(int), 0, W - 1)
        ok = (~gone[sy, sx]).astype(np.float32)[:, None]
        total, votes = total + rgb[sy, sx] * ok, votes + ok
    pieces = rgb.copy()
    pieces[yy, xx] = np.where(votes > 0, total / np.maximum(votes, 1), smooth[yy, xx])
    # pieces give the texture, the smooth version the large-scale light
    if avoid is None:
        h, w = small.shape[:2]
        light = small - resize(pieces[y0:y1, x0:x1], (w, h), Image.BOX)
        pieces[y0:y1, x0:x1] += resize(ndimage.gaussian_filter(light, (max(h, w) / 24,) * 2 + (0,)), (cw, ch)) * 0.5
    edge = np.clip(ndimage.gaussian_filter(hole.astype(np.float32), 1.2) * 2, 0, 1)[..., None] * 1.0
    edge[hole] = 1
    return np.clip(rgb * (1 - edge) + pieces * edge, 0, 1)


def match(im, gap, offset, rng, half=3, rounds=5, wanted=None):
    """For every gap pixel (or only the wanted ones) find the most similar whole patch outside the gap, then rebuild the gap from them."""
    h, w = gap.shape
    free = ~ndimage.binary_dilation(gap, np.ones((2 * half + 1,) * 2))
    free[:half], free[-half:], free[:, :half], free[:, -half:] = False, False, False, False
    sources = np.argwhere(free)
    if len(sources) < 20:
        return im, None
    near = ndimage.binary_dilation(gap if wanted is None else wanted, np.ones((2 * half + 1,) * 2))
    py, px = np.nonzero(near)
    if offset is None:
        field = np.zeros((h, w, 2), int)
        pick = sources[rng.integers(len(sources), size=len(py))]
        field[py, px] = pick - np.c_[py, px]
    else:
        oh, ow = offset.shape[:2]
        gy, gx = np.minimum(np.arange(h) * oh // h, oh - 1), np.minimum(np.arange(w) * ow // w, ow - 1)
        field = np.round(offset[gy][:, gx] * np.array([h / oh, w / ow])).astype(int)
    steps = [(a, b) for a in range(-half, half + 1) for b in range(-half, half + 1)]
    weight = np.maximum(0.72 ** ndimage.distance_transform_edt(gap), 1e-4).astype(np.float32)  # trust guessed pixels less, the deeper they are

    known = np.ones(len(py), np.float32)

    def cost(cand):
        sy, sx = py + cand[:, 0], px + cand[:, 1]
        valid = (sy >= half) & (sy < h - half) & (sx >= half) & (sx < w - half)
        sy, sx = np.clip(sy, half, h - half - 1), np.clip(sx, half, w - half - 1)
        valid &= free[sy, sx]
        total, sums = np.zeros(len(py), np.float32), np.zeros(len(py), np.float32)
        for a, b in steps:
            ty, tx = np.clip(py + a, 0, h - 1), np.clip(px + b, 0, w - 1)
            t = weight[ty, tx]
            total += t * ((im[ty, tx] - im[sy + a, sx + b]) ** 2).sum(1)
            sums += t
        known[:] = sums
        return np.where(valid, total / sums, 1e6)

    for turn in range(rounds):
        own = field[py, px]
        best = cost(own)
        for _ in range(2 if turn == 0 else 1):
            for jump in (4, 1) if turn % 2 else (2, 1):
                for a, b in ((-jump, 0), (jump, 0), (0, -jump), (0, jump)):
                    field[py, px] = own
                    cand = field[np.clip(py + a, 0, h - 1), np.clip(px + b, 0, w - 1)]
                    c = cost(cand)
                    better = c < best
                    own[better], best[better] = cand[better], c[better]
            size = max(h, w)
            while size > 1:
                cand = own + rng.integers(-size, size + 1, own.shape)
                c = cost(cand)
                better = c < best
                own[better], best[better] = cand[better], c[better]
                size //= 2
        field[py, px] = own
        total, votes = np.zeros((h * w, 3)), np.zeros(h * w)
        trust = np.exp(-best / (np.median(best) + 1e-6)).astype(np.float32) * known + 1e-6  # the filling grows inward from what is known
        for a, b in steps:
            ty, tx = py + a, px + b
            ok = (ty >= 0) & (ty < h) & (tx >= 0) & (tx < w)
            sy, sx = np.clip(py + own[:, 0] + a, 0, h - 1), np.clip(px + own[:, 1] + b, 0, w - 1)
            at, part = ty[ok] * w + tx[ok], im[sy[ok], sx[ok]] * trust[ok, None]
            votes += np.bincount(at, trust[ok], h * w)
            for c in range(3):
                total[:, c] += np.bincount(at, part[:, c], h * w)
        total, votes = total.reshape(h, w, 3), votes.reshape(h, w)
        im = np.where(gap[..., None] & (votes > 0)[..., None], total / np.maximum(votes, 1e-6)[..., None], im).astype(np.float32)
    return im, field


def split(im, outlines, reach, keep, drop):
    """Cut a PIL picture into parts, listed from back to front.

    Returns (background, [(part picture, (left, top)), ...]) as RGBA pictures. Every part is
    complete: where a part in front covered it, it is filled from its own surroundings.
    """
    rgba = im.convert("RGBA")
    rgb, seen = array(rgba)[..., :3], array(rgba)[..., 3]
    H, W = seen.shape
    masks, front = [], np.zeros_like(seen)
    for given in reversed(list(zip(outlines, reach, keep, drop))):  # what is in front is found first
        masks.insert(0, np.minimum(snap(rgb, *given, front), seen) * (1 - front))
        front = np.maximum(front, masks[0])
    parts = []
    for i, mask in enumerate(masks):
        front = np.max(masks[i + 1:], axis=0) if i + 1 < len(masks) else np.zeros_like(mask)
        area = drawn(outlines[i], (W, H)) > 0.5
        hidden = (front > 0.02) & area
        shape = np.clip(mask + ndimage.gaussian_filter(area.astype(np.float32), 1) * front, 0, 1)  # together they leave no seam
        ys, xs = np.nonzero(shape > 0.004)
        if not len(ys):
            raise ValueError(f"Part {i} is empty. Parts are listed from back to front.")
        y0, y1, x0, x1 = max(0, ys.min() - 2), min(H, ys.max() + 3), max(0, xs.min() - 2), min(W, xs.max() + 3)
        box = np.s_[y0:y1, x0:x1]
        sure = ((shape[box] > 0.97) & ~(front[box] > 0.02)).astype(np.float32)
        if sure.sum() < 4:
            sure = np.where(front[box] > 0.02, 0, shape[box])
        color = np.where(sure[..., None] > 0.5, rgb[box], spread(rgb[box], sure))
        if (hidden[box] & (shape[box] > 0.02)).any():
            color = inside_fill(color, hidden[box] & (shape[box] > 0.02), sure > 0.5)
        parts.append((picture(np.dstack([color, shape[box]])), (int(x0), int(y0))))
    every = np.max(masks, axis=0) if masks else np.zeros_like(seen)
    if not masks:
        return picture(np.dstack([rgb, seen])), parts
    clear = seen < 0.5
    if not clear.any():
        return picture(np.dstack([fill(rgb, every), seen])), parts
    # a cut-out: where a part was, the background is as see-through as around it, and its color comes only from what is seen
    hole = ndimage.binary_dilation(every > 0.02, iterations=2)
    nearest = ndimage.distance_transform_edt(hole, return_distances=False, return_indices=True)
    around = ndimage.gaussian_filter(seen[nearest[0], nearest[1]], 1.5)
    back = fill(rgb, every, avoid=clear)
    return picture(np.dstack([back, np.where(hole, np.minimum(seen, around), seen)])), parts


def inside_fill(color, hidden, sure):
    """Fill the covered area of a part using only that part's own visible pixels."""
    h, w = hidden.shape
    ratio = min(1, WORK / 2 / max(h, w))
    size = max(16, round(w * ratio)), max(16, round(h * ratio))
    small, gap = resize(color, size, Image.BOX), resize(hidden.astype(np.float32), size, Image.BOX) > 0.01
    other = resize(sure.astype(np.float32), size, Image.BOX) < 0.99
    done, offset = match(small, gap | other, None, np.random.default_rng(3), half=2, rounds=3)
    if offset is None:
        return color
    soft = ndimage.gaussian_filter(hidden.astype(np.float32), 1.5)[..., None]
    soft[hidden] = 1
    return color * (1 - soft) + resize(done, (w, h)) * soft
