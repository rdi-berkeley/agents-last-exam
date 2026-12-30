def native_load(loader, path):
    node = loader(str(path))
    if node is None or node is False:
        raise RuntimeError(f'Native reader returned no result without a confirmed content diagnosis: {path}')
    return node
