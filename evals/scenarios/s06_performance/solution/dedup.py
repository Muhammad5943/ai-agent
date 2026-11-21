def common_items(a, b):
    """Elemen yang ada di a dan b, tanpa duplikat, urut sesuai kemunculan pertama di a."""
    in_b = set(b)
    seen = set()
    result = []
    for x in a:
        if x in in_b and x not in seen:
            seen.add(x)
            result.append(x)
    return result
