from io import BytesIO

from PIL import Image


def visual_fingerprint(content: bytes) -> str:
    with Image.open(BytesIO(content)) as image:
        rgb = image.convert('RGB')
        colors = rgb.resize((4, 4), Image.Resampling.BOX).tobytes()
        gradient = rgb.convert('L').resize((9, 8), Image.Resampling.BOX).tobytes()
    edges = 0
    for row in range(8):
        for col in range(8):
            i = row * 9 + col
            edges = (edges << 1) | (gradient[i] > gradient[i + 1])
    return edges.to_bytes(8, 'big').hex() + colors.hex()


def visual_similarity(query: str, candidate: str) -> float:
    left = bytes.fromhex(query)
    right = bytes.fromhex(candidate)
    hamming = sum((a ^ b).bit_count() for a, b in zip(left[:8], right[:8])) / 64
    color_delta = sum(abs(a - b) for a, b in zip(left[8:], right[8:])) / (48 * 255)
    return max(0.0, 1 - (hamming + color_delta) / 2)
