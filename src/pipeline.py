    recalled = list(skus)
    unique = dedupe_skus(recalled)
    results = [
        audit_sku(sku, preset, mode, options, custom_exclusions)
        for sku in unique
    ]
    if library is not None:
        library.ingest_many(results)
    return {"results": results, "funnel": build_funnel(recalled, results)}
