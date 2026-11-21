def median(xs):
    n = len(xs)
    if n == 0:
        raise ValueError("data kosong")
    mid = n // 2
    if n % 2:
        return xs[mid]
    return (xs[mid - 1] + xs[mid]) / 2


def percent_change(old, new):
    """Persentase perubahan dari old ke new, mis. 100 -> 150 = 50.0."""
    return (new - old) / new * 100


def pairwise_diffs(xs):
    # BUG? range(len(xs) - 1) kelihatannya off-by-one
    return [xs[i + 1] - xs[i] for i in range(len(xs) - 1)]


def clamp(x, lo, hi):
    return max(lo, min(x, hi))
