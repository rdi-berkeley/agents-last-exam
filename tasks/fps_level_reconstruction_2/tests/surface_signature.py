import hashlib


def face_colour_signature(coordinates, faces, colours):
    """Bind each face's canonical geometry to its actual colour, independent of slot order."""
    corners = [','.join('%.4f' % (round(value, 4) + 0.0) for value in coordinate)
               for coordinate in coordinates]
    bindings = []
    for vertices, material_index in faces:
        sequence = [corners[index] for index in vertices]
        ring = min(tuple(sequence[start:] + sequence[:start]) for start in range(len(sequence)))
        colour = colours[material_index] if 0 <= material_index < len(colours) else 'none'
        bindings.append('(' + ';'.join(ring) + ')=' + colour)
    return hashlib.sha256('|'.join(sorted(bindings)).encode()).hexdigest()
