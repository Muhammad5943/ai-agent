def common_items(a, b):
    """Elemen yang ada di a dan b, tanpa duplikat, urut sesuai kemunculan pertama di a."""
    result = []
    for x in a:
        if x in b and x not in result:
            result.append(x)
    return result
